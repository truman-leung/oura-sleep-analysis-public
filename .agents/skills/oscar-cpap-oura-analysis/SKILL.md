---
name: oscar-cpap-oura-analysis
description: Use when analyzing the APAP/CPAP trial on the compiled OSCAR export, central apneas or TE-CSA, mask-off or leak awakenings, EPR or pressure phases, partial-night use, or joining CPAP events or epochs to Oura stages, HR or HRV. Do not use for raw ResMed EDF files (use oscar-pap-clinical-interpreter).
---

# OSCAR CPAP × Oura cross-analysis

## Overview
OSCAR (CPAP) and Oura describe the same nights on different clocks and keys. Every analysis goes through the project loaders, which already handle the join key, Oura's off-grid epochs, DST and precision. Rules live in context/cpap_oscar.md §5 and regime windows in SUBJECT_ACTIVE §2; this skill is the procedure.

## Quick reference

| Need | Use |
|---|---|
| Nightly CPAP × Oura table | `load_oscar.load_daily()` joined on `oura_wake_date`; or `build_nightly.build()` (has `cpap_used/hours/ahi/cai`) |
| Oura 5-min epochs on the OSCAR grid | `load_oscar.oura_epochs(sleep_df)` → `grid_start` |
| One night, OSCAR + Oura side by side | `load_oscar.night("YYYY-MM-DD", sleep_df)` (Oura wake date) |
| Oura stage at each respiratory event | `load_oscar.classify_events(events, oura_epochs)` |
| Mask on/off spans | `load_oscar.load_sessions()` (exact string `oscar_session_id`) |
| Settings phases | `load_oscar.load_regimes()` |
| All five workflows | `uv run python scripts/cpap_oura_analysis.py [1-5 ...]` |

`sleep_df` = `load_cache.load("sleep")` filtered to the window; keep every period type except `deleted`/`rest`.

## The five required workflows
Run the script, then interpret each section against these definitions:

1. **Regime comparison:** Oura Sleep Score, efficiency, Deep %, REM %, lowest HR and HRV per settings phase, plus EPR off vs. on and Nasal vs. Pillows. Phases hold 1–5 nights: report as descriptive only. EPR and mask changes are confounded with time-on-therapy and any co-occurring covariate start (e.g. a nasal spray; SUBJECT_ACTIVE §2).
2. **Central apnea context:** classifies each central by the Oura stage at its exact timestamp:
   - `sleep_onset_or_post_arousal`: the Oura stage is awake, or this is the first sleep epoch after an awake one.
   - `true_sleep`: sustained light, deep or REM sleep.
   - `outside_oura_sleep`: no Oura sleep period covers that time.

   It also compares HR and HRV in epochs containing centrals against the median of the 3 epochs before. Oura's 5-minute resolution can hide brief responses, so a null result here is not a negative result.
3. **Mask-off fragmentation:** covers nights with `session_count_total ≥ 5`. For each gap between sessions, the script shows the Oura awake fraction during the gap and anything in the 10 minutes before mask-off: leak above 24 L/min, ≥2 events, or flow limitation above 0.2. Each gap gets one class:
   - `cpap_driven_candidate`: one of those triggers fired.
   - `pressure_climb_only`: only the pressure condition fired. This is weak, because auto-CPAP routinely reaches its 95th-percentile pressure.
   - `brief_break`: gap of 10 minutes or less with no trigger.
   - `unexplained`: longer gap with no trigger.
4. **Partial nights:** covers nights with `str_duration_hr < 4` and any skipped night. It splits Oura epochs into CPAP-on (OSCAR `active_seconds > 0`) and unassisted windows. Unassisted time falls mostly late in the night, when REM is naturally richer, so REM % differences are confounded by time of night.
5. **Sub-AHI disruptors:** covers nights with AHI below 5 and Oura efficiency below 80%. It counts flow-limitation, leak and pressure spike epochs, and how many are followed by Oura-awake within 10 minutes.

## Report contract
Present findings in this order:
1. A **night list** with each night as `oura_wake_date (cpap_date)`, flags (`<4 h`, disabled sessions, settings change) and n.
2. **Findings per workflow**, as observations with counts. State what is not observable: per-event SpO2 dips and per-window breathing regularity (the Oura API only has nightly values).
3. **Competing explanations**, especially time on therapy, the nasal-spray start and time-of-night effects.
4. **Questions for the sleep physician**, for example whether centrals cluster after arousals or at a particular pressure or EPR setting. Frame these as hypotheses, never as pressure or EPR recommendations.

## Common mistakes
| Mistake | Correct |
|---|---|
| Joining Oura `day` to `cpap_date` | Join on `oura_wake_date` (= cpap_date + 1) |
| Indexing Oura arrays as if epoch 0 starts at :00/:05 | Use `oura_epochs()`; Oura epochs start at `bedtime_start` |
| Using only `long_sleep` for epoch work | CPAP nights span several Oura periods; some days have no long_sleep |
| Re-applying the upstream DST shift, or adding the +60 min clock fix again | Both are handled: upstream `dst_clock_corrected`, plus `load_oscar` `CLOCK_FIX` (+60 min from the config's `cpap_clock_fix_from`; `clock_fixed` column) |
| Reading `oscar_session_id` as float | Loaders keep it as an exact string |
| Claiming SpO2 dips during central clusters | Not observable from the Oura API; say so |
| Counting pressure-only mask-offs as CPAP-driven | Classify them as `pressure_climb_only` (weak) |
| Treating Oura Deep as N3 | Tier 2 relative trend only (SUBJECT_ACTIVE §1; validator data-access-and-preprocessing.md, sensor tiers) |
