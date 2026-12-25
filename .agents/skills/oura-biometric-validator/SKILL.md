---
name: oura-biometric-validator
description: Use when ingesting or auditing Oura API v2 data before interpretation, computing ln(RMSSD) rolling stats, SWC bands, HR nadir, timing or load EWMAs, checking schema, PPG dropout or changepoints, or bridging Apple Health, Garmin or Watch data to Oura. Do not use for clinical interpretation, literature searches or OSCAR data.
license: MIT
compatibility: Python 3.12+. Core scripts are stdlib-only (python3); parse_oura_v2.py needs pandas/numpy via `uv run`. Local only, no network egress (enforced by tests/test_skill_literature_auditor.py).
metadata:
  version: "1.0.0"
  evidence_vintage: "2026-12"
  domain: wearable-data-validation
  network: "none"
allowed-tools: Bash(python3:*) Bash(uv run python:*) Read
---

# Oura Biometric Validator

## Guardrails (read first)
1. **Scripts before numbers.** Run `audit_oura_schema.py`, then `compute_autonomic_stats.py`, before quoting any mean, z-score, slope or trend. Never compute statistics in prose.
2. **Stop rule.** If the window is underpowered, report the exact completeness counts and stop. Underpowered means any of:
   - fewer than 3 valid nights in the 7-day window (5 when the baseline CV is above 10%)
   - a single-night staging shift that sits inside the LoA
   - more than 20% PPG bins missing
   - an active jet-lag or adaptation window

   Don't hand off to interpretation or to a literature search, and don't speculate about airway failure.
3. **Local only.** These scripts never open a network connection. Never paste personal Oura JSON, dates or identifiers into a literature query.
4. **Caching.** Write to `./.oura_cache/` only from direct REST API v2 (OAuth2) pulls; this project's `oura_mcp` is such a client. Keep payloads returned by the Oura-hosted MCP Server in memory only, never on disk (`references/api-v2-schema-gotchas.md` §7).
5. **Wellness instrument.** Oura is a general-wellness trend device. Its output never diagnoses, rules out or stages a sleep disorder (`references/validation-matrix.md` §Regulatory).

## Owned rules (read on demand)
- `references/data-access-and-preprocessing.md`: Oura endpoints, cache and sync rules, `long_sleep` filtering, day-lag alignment, schema hygiene, data-quality audit, sensor validity tiers (moved from AGENTS.md).
- `references/multi-device-bridging.md`: Apple Health loader, `device_bridge.py` and `history_timeline.py` rules.

## Step 1: Schema audit (always)
```bash
python3 .agents/skills/oura-biometric-validator/scripts/audit_oura_schema.py                # project cache
python3 .agents/skills/oura-biometric-validator/scripts/audit_oura_schema.py --input sleep.json --start YYYY-MM-DD --end YYYY-MM-DD
```
Read from the JSON `summary`:

| Field | Action |
|---|---|
| `records_by_type` | Baselines use `long_sleep` only. Treat `sleep` and `late_nap` as naps (a covariate). Drop `rest` and `deleted`. |
| `days_with_multiple_long_sleep` | Keep the longer period; note it. |
| `hypnogram.dataset_mapping.encoding_confirmed` | Must be `true` (`null` = no hypnograms to test): 1=deep, 2=light, 3=REM, 4=awake. A per-night miss of the ±300 s check is normal, because the 5-min string doesn't reproduce the 30-s scalars. Only a window-level permutation win would mean mis-encoding. |
| `bedtime_edit_days` | Re-fetch the trailing 3–7 days. Re-align arrays by `timestamp + i * interval`, never by index. |
| `ppg.low_validity_nights(<80% bins)` | Don't use those nights' HRV or HR nadir for trends. |
| `changepoints` | `sleep_algorithm_version`, ring id or firmware, and UTC offset. Never pool across an algorithm or hardware change. A ±1 h offset change is DST; a larger one is travel. |

## Step 2: Autonomic, load and timing statistics
```bash
python3 .agents/skills/oura-biometric-validator/scripts/compute_autonomic_stats.py \
  --start YYYY-MM-DD --end YYYY-MM-DD --exclude START:END --nights 14 [--csv out.csv]
```
- `--exclude` takes the regime and washout windows from `SUBJECT_ACTIVE.md` §2. Excluded nights stay in the output, but never enter a baseline.
- **Per night:**
  - `ln_rmssd`
  - `ln7` with `ln7_n` and `ln7_insufficient`
  - `ln7_cv_pct`
  - the trailing 28-day baseline (shifted by one day, so there's no leakage)
  - `z_ln7`, and `swc` (±0.5 SD)
  - `acute_alert` (today's z < −1.5)
  - `ln_rmssd_rr_ratio`
  - `pattern`: HRV read together with the lowest-HR z (below)
  - `hr_nadir_pct` from timestamped bins (whole period). The project's `scripts/build_nightly.py` also gives the nadir within the sleep span (`hr_nadir_sleep_pct`) and stage-structure metrics (deep/REM bouts, REM HR surge); those are Tier 2/derived, and their interpretation belongs to sleep-phenotype-clinician Step 4
  - the Deep/REM expected-bias flags
- **Load:** `ewma7` and `ewma28_prior` (the chronic EWMA runs through t−1, so the two are uncoupled) and `load_delta`. Never compute or report a 7:28 ACWR ratio: it is mathematically coupled.
- **Timing:** `sleep_regularity.sri`, `social_jetlag.sjl_min` (signed; the absolute value is |MSF − MSW|), and `jetlag_masks`. The mask length rule is a heuristic; label it so.

### Reading `pattern` (failure-mode guards)
| Pattern | Most likely reading before any airway inference |
|---|---|
| HRV↓ with lowest HR↓ (and ln RMSSD/RR↓) | Possible vagal saturation in a well-recovered state. Not strain. |
| HRV↓ with HR↑ | Load, illness or sympathetic shift. Check temperature (≥ +0.5 °C) and prior-day kcal. |
| An isolated ln RMSSD spike with **rising** HR | Possible ectopy (PAC/PVC) or motion artifact. Don't call it recovery. |
| HRV↑ with HR↑ | Arousal-driven RMSSD inflation in sleep-disordered breathing (the HRV paradox, references/analysis-protocol.md in sleep-phenotype-clinician, Domain 3). |
| Many null PPG bins | Vasoconstriction, cold fingers or poor fit. Exclude the night. |

These are screening heuristics. Verification status for each source is in `references/validation-matrix.md` §Failure modes.

## Step 3: Weight every metric by its validity tier
Load `references/validation-matrix.md` for numbers, n, LoA, conflicts of interest and verification status.

| Tier | Metrics | Use |
|---|---|---|
| 1A | `average_hrv` (RMSSD), `lowest_heart_rate`, `average_heart_rate`, `temperature_deviation` | Personal baselines and z-scores. Use whole-night RMSSD, not single 5-min bins. Never use PPG LF/HF. |
| 1B | `total_sleep_duration`, `bedtime_start/end`, `awake_time`, `efficiency`, `average_breath` | Good group-level TST. In clinical cohorts wake is under-called, so treat `awake_time` and `efficiency` as conservative lower bounds of fragmentation, read alongside `restless_periods` and `movement_30_sec`. |
| 2 | `deep_sleep_duration`, `rem_sleep_duration`, `light_sleep_duration`, `latency` | Within-subject trends over ≥14 nights, within one algorithm version. Never equate Deep with N3: Oura can show Deep on a night a PSG scores little or none (subject calibration: SUBJECT_ACTIVE §1). Read the `*_bias_flag` columns. |
| 3 | `daily_sleep.score`, `daily_readiness.score`, `daily_stress`, `daily_resilience`, `daily_spo2`, Breathing Regularity | Context only. SpO2 is blind to non-hypoxic UARS. `scripts/readiness_check.py` shows which nightly metrics drive this subject's readiness score; it doesn't measure daytime energy. |

## Step 4: Report (Tier 1 of the epistemic firewall)
Hand off to **sleep-phenotype-clinician** with a compact block:
- **Window:** dates and `n` per regime, excluded nights by reason, and the `ln7_insufficient` count.
- **Data quality:** low-PPG nights, bedtime edits and changepoints.
- **Metrics:** each metric with n, median or mean, and its LoA or validity tier.
- **Flags:** `swc`, `acute_alert`, `pattern`, nadir shape, and stage-bias flags.

No causal language and no clinical labels at this stage.

## Legacy daily parser
`parse_oura_v2.py` (pandas) gives a per-day status table (`long_sleep`, `naps_only`, `not_yet_synced`, `worn_no_sleep_record`, `not_worn`) and trailing z-scores:
```bash
uv run python .agents/skills/oura-biometric-validator/scripts/parse_oura_v2.py --cache --window-days 30
```

## Common mistakes
| Mistake | Instead |
|---|---|
| Joining HR bins to stages by array index | `timestamp + i * interval` from each series' own `timestamp` |
| Treating a missing day as not worn | Check `non_wear_time` and the battery log: a dead battery leaves a worn night unrecorded |
| Reporting a 7:28 ACWR | Report `ewma7`, `ewma28_prior` and `load_delta` separately |
| Calling a ±300 s phase miss mis-encoding | Use the window-level `dataset_mapping` |
| Normal SpO2 read as airway patency | Tier 3; SpO2 is insensitive in lean UARS |
| Using a single high-HRV night as "improved" | One night is noise until 2+ consecutive nights sit outside ±0.5 SD, or `|z|` ≥ 1.5 |
