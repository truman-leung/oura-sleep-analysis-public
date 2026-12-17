---
name: oscar-pap-clinical-interpreter
description: Use when reading raw PAP data or OSCAR charts (ResMed SD-card EDF, Philips, Lowenstein), machine AHI, leak, pressure, EPR, flow limitation, breath shape or NED, central apneas, Cheyne-Stokes, PAP clock or DST offsets. Do not use for the fixed APAP x Oura workflows (use oscar-cpap-oura-analysis).
license: Apache-2.0
compatibility: Python 3.12+ via `uv run`; numpy-only EDF reader (no pyedflib). Local only, no network egress.
metadata:
  domain: pap-telemetry-sleep-physiology
  oscar-version-compat: "1.7.x-2.1.x"
  regulatory-posture: non-diagnostic-educational
allowed-tools: Read, Bash(uv run python .agents/skills/oscar-pap-clinical-interpreter/scripts/parse_resmed_edf.py:*), Bash(uv run python .agents/skills/oscar-pap-clinical-interpreter/scripts/compute_ned_ifl.py:*), Bash(uv run python .agents/skills/oscar-pap-clinical-interpreter/scripts/align_clocks.py:*)
---

# OSCAR / PAP Telemetry & Waveform Interpreter

OSCAR reads data; it doesn't diagnose. Never tell the user to enter a clinician menu or change pressure, mode, EPR or backup rate. Turn every observation into evidence and questions for the sleep physician or RT.

**This project:** the raw SD card lives at `~/Documents/OSCAR_Data/Profiles/<profile>/ResMed_<serial>/Backup/DATALOG` (device and trial dates in context/cpap_oscar.md §5). The compiled export and its join rules are in context/cpap_oscar.md §5. **Clock offset:** if the device clock ran behind after DST (see `references/oximetry_reconciliation.md`), `scripts/load_oscar.py` corrects it from the config's `cpap_clock_fix_from` (+60 min, `CLOCK_FIX`), so `align_clocks.py --source compiled` should show lag 0; raw EDF (`--source edf`, `parse_resmed_edf.py`) is still in device time, so add the offset yourself before joining raw EDF timestamps to Oura for those nights.

A clinician-facing ResMed report (via `scripts/load_clinical.py pap_daily()`) holds daily aggregates only. Cross-check it against STR.edf: a report's settings line can show only the end-of-window setting.

## Rules
- **Manufacturer first** (`references/manufacturer_algorithms.md`). ResMed reports *unintentional* leak (24 L/min large-leak cut-off, P95). Philips reports *total* leak and P90: never apply 24 L/min there.
- **Leak before events.** Machine AHI under-detects residual events, worse with leak.
- Percentiles from raw 2-s PLD samples can differ from device STR / OSCAR values by several L/min. Say which you used.

## 7-step protocol (in order; never skip Step 3)
1. **Ingest and align clocks**
   ```bash
   uv run python .agents/skills/oscar-pap-clinical-interpreter/scripts/parse_resmed_edf.py --datalog <DATALOG> --date <cpap_date> [--with-events]
   uv run python .agents/skills/oscar-pap-clinical-interpreter/scripts/align_clocks.py --source edf --datalog <DATALOG>   # or --source compiled
   ```
   Trust `runs` of consecutive `probable_1h_shift` nights, not single nights. A positive lag means PAP time is behind.
2. **Adherence and fragmentation:** `usage_h`, `session_count`, `mask_breaks` over 14–30 nights; mask type.
3. **Leak gate:** `leak_lpm.p95`, `pct_time_over_24`. If `large_leak_confounds_events` is true (≥ 1.5 % of time), call the overlapping events unreliable. Patterns: square jumps mean a seal break; a gradual rise ending abruptly means mouth leak. Mouth taping is never suggested without its asphyxiation and nasal-obstruction caveats.
4. **Events:** OA / CA / H / UA / RERA (`Arousal`) per hour.
   - Filter sleep–wake junk: centrals in the first 10–20 min, around mask-off, or after a sigh/arousal.
   - Cardiogenic oscillations on flat flow favour a central apnea; their absence doesn't exclude one.
   - CSR screen: `csr.pct_of_usage`, CSR-positive night burden, cycle length (`compute_ned_ifl.csr_cycle_length`). Rising CSR or a cycle > 68.9 s escalates to Urgent Safety (cardiology plus sleep review).
   - TECSA beyond adaptation (CAI ≥ 5/h): note the 2025 AASM CSA options and against BPAP without a backup rate.
5. **Pressure and EPR:** P50/P95 vs max (ceiling contact), sawtooth hunting, and EPR level vs residual OA/H/FL. Weigh both sides: end-expiratory collapse vs a low arousal threshold vs loop gain.
6. **Breath shape (heuristic)**
   ```bash
   uv run python .agents/skills/oscar-pap-clinical-interpreter/scripts/compute_ned_ifl.py --datalog <DATALOG> --date <cpap_date> [--per-breath-csv f.csv]
   ```
   NED, flatness, abrupt drops and expiratory truncation per breath, with breaths during large leak excluded. Published cut-offs (NED 34.4 / 60.5 %) came from lab signals, **not CPAP blower flow**: report within-person patterns and never a site-of-collapse conclusion. Here, DISE already established the anatomy (palatal plus epiglottic), so use NED trends as corroboration only.
7. **Cross-modal reconciliation** (`references/waveform_pathophysiology.md`, `references/oximetry_reconciliation.md`):
   - Oximetry: compare ODI and TST90 with AHI (no CPAP oximeter here: SAD is all −1).
   - **HRV paradox:** if events fall *and* Oura lowest HR falls, a drop in nocturnal RMSSD is not deterioration.
   - Persistent symptoms with clean data → **sleep-phenotype-clinician** (Step 3, competing hypotheses).

For the five fixed APAP × Oura workflows on the compiled export, use **oscar-cpap-oura-analysis**. Audit the output with the citation gate in **biomedical-evidence-verifier** (`verify_citation_schema.py`, offline).

## Common mistakes
| Mistake | Instead |
|---|---|
| Trusting AHI < 5 as "treated" | Check leak, FL, symptoms; device AHI under-detects |
| Reading STR `S.EPR.Level` as active | Effective level is 0 when `S.EPR.EPREnable` = 0 (script handles it) |
| Counting `" 2.edf"` files | Byte-identical OSCAR copies; skipped |
| Joining epochs across a clock offset | Run align_clocks first |
| NED ≥ 60.5 % ⇒ "epiglottic collapse" | Heuristic pattern on CPAP flow; physician decides |
