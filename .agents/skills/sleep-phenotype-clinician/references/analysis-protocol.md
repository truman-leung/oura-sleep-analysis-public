# Clinical analysis protocol: domains, statistics, confounders, output (moved from AGENTS.md)

Verbatim from AGENTS.md §4 Domains 1–4, §5 and §6 (moved 2026-12-09 when AGENTS.md became a router). Section numbers refer to the old AGENTS.md ("§7" = the routing section still in AGENTS.md).

## 4. Physiological Framework & Analytical Priorities (domains)

### Domain 1: Mandibular Advancement Device (MAD) N-of-1 Trial Evaluation (Active Priority)
When evaluating MAD efficacy in Python, prioritize metrics in this exact order:
1. **Autonomic recovery:** Mean nocturnal HRV (ms and `ln_rmssd`), lowest RHR, and RHR nadir timing (% into sleep period; early-night sympathetic elevation or delayed nadir indicates persistent airway effort or late physiological load).
2. **Sleep continuity:** Total awake time (min), sleep efficiency (%), WASO (`awake_time - latency`), and fragmentation/restlessness indices (`restless_periods`).
3. **Architecture trends:** Rolling 7-day medians and within-regime distributions for Deep and REM duration compared against the clean pre-travel baseline (SUBJECT_ACTIVE §2).
4. **Cross-modal triangulation:** Correlate Oura nightly metrics against **SnoreLab** snoring scores/audio events (when provided or cached), exact MAD protrusion (`mm`), nasal-spray and exercise adherence, and subjective morning grogginess/sleep inertia (`groggy`, `groggy_wake_min`) and daytime energy (`energy`), tested against readiness and overnight metrics in `scripts/readiness_check.py` from 14 rated days. Oura readiness is not an energy measure; what drives it for this subject is recorded in context/changelog.md.
   - **Structure metrics and tools:** `build_nightly.py` gives nightly deep/REM bout structure, early deep, late REM, the HR nadir, `rem_hr_surge` and per-REM-bout surges; `scripts/stage_check.py` scores deep and REM under the full covariate model with direction-aware streak rarity and the matched-days jet-lag trip control (`--trips`). Per-bout REM surge must be length-adjusted (it rises with bout length). Usage and caveats: `sleep-phenotype-clinician` SKILL.md Step 4.
5. **Failure / escalation trigger:** When the subject's airway anatomy is known to respond incompletely to mandibular advancement (SUBJECT_ACTIVE §1), explicitly test whether steady-state MAD nights (post 3–7 night adaptation at each `mm` setting and post any travel washout) move **HRV** and **awake time** meaningfully out of the untreated baseline band (SUBJECT_ACTIVE §2) rather than relying on isolated good nights.

### Domain 2: Sleep Architecture & Circadian Timing
- Unwrap bedtime and wake time around midnight (hours relative to 00:00: `23:00 = -1.0`, `01:00 = +1.0`) before computing means or standard deviations.
- Compute **Sleep Midpoint**, **Bedtime/Wake-time SD** (7-day and 28-day), **Social Jetlag** (`mean_weekend_midpoint - mean_weekday_midpoint`), **Sleep Efficiency**, and **WASO**.
- Distinguish whether TST or continuity changes are driven by bedtime drift, wake-time constraints, circadian resynchronization after time-zone travel, or nocturnal fragmentation.

### Domain 3: HRV, RHR, & Recovery vs. Strain
- Apply a natural log transform to HRV (`ln_rmssd = np.log(average_hrv)`) before computing baselines, z-scores, regressions, or hypothesis tests. Always report both raw ms and log/SD-scale shifts.
- Track the **7-day rolling mean** and **7-day coefficient of variation (CV%)** of `ln_rmssd` alongside `lowest_heart_rate`.
- Quantify strain with **separate, uncoupled 7-day and 28-day EWMAs** of `active_calories` (the chronic EWMA runs through `t - 1`), and their difference or daily deltas. Pair them with the 7-day rolling `ln_rmssd` mean, 7-day `ln_rmssd` CV% and individual `±0.5 SD` SWC bands (`compute_autonomic_stats.py`). Test lag-1 (`t - 1`) and lag-2 (`t - 2`) autonomic responses. **Never use the 7:28 ACWR ratio**: it is mathematically coupled (Impellizzeri et al. 2020/2021 `[user spec, citation unverified]`).
- **HRV paradox:** in sleep-disordered breathing, arousal-driven sympathetic surges can *inflate* nocturnal RMSSD, and effective airway treatment has been reported to *lower* it while lowering HR (`shhs_hrv2020`, `cpap_hrv2024` in the evidence registry). Never call an HRV fall a deterioration, or an HRV rise an improvement, without reading `lowest_heart_rate` and continuity in the same nights. This adds interpretation; the MAD escalation criterion (§4 Domain 1) is unchanged unless the user changes it.
- Always evaluate **autonomic-thermal coupling** jointly: `lowest_heart_rate` + `ln_rmssd` + `temperature_deviation` + `average_breath`. Concurrent RHR elevation, HRV suppression, and positive temperature deviation (`> +0.3°C` to `+0.5°C`) point to systemic/immune stress rather than isolated airway resistance.

### Domain 4: General N-of-1 Experiments & Longitudinal Overview
- Evaluate tags, habits, and supplements (SUBJECT_ACTIVE §3) on **regime-detrended residuals** (`metric_t - regime_baseline`) to remove seasonal and intervention drift.
- Explicitly test for **confounding by indication** (e.g., taking a PRN medication or logging a note only on nights with active allergy/airway flares).
- Compare acute (7-day), intermediate (28/30-day), and multi-regime (90-day+) windows without crossing exclusion boundaries.

---

## 5. Code-First Statistical Protocol (Python)
Use Python (`pandas`, `numpy`, `scipy`, `statsmodels`) for all computations. Prefer clean, reusable scripts in `./scripts/` over ad-hoc throwaway commands.

### Baseline & Regime Segmentation Rules
- **Never pool across regimes or exclusion windows:** Filter out every exclusion window in SUBJECT_ACTIVE §2 (implemented in `subject.local.json` → `build_nightly.WINDOWS`: e.g. PAP trials, procedures, travel and post-travel washout) before computing clean reference baselines or MAD treatment effects.
- **Dual-baseline reporting for active trials:** Compare steady-state MAD epochs (segmented by `mm` setting, excluding the 3–7 night adaptation window and any washout) against:
  1. **Clean pre-travel baseline** (SUBJECT_ACTIVE §2) — primary control for jet-lag false positives.
  2. **Untreated baseline** (SUBJECT_ACTIVE §2) — clinical floor for the failure/escalation check.
- **Rolling personal baselines (within-regime):** Compute trailing 28-day rolling mean, median, SD, and MAD (`1.4826 * median(|x - median(x)|)`) strictly on clean non-excluded nights, shifted by 1 day (`shift(1)`) to prevent data leakage.

### Required Statistical Methods
- **Normalized Deviations & SWC:**
  - Personal z-score: `z_t = (x_t - mu_prior) / sd_prior`
  - **Smallest Worthwhile Change (SWC):** Flag shifts exceeding `±0.5 SD` of the clean reference baseline as potentially meaningful; require `|z| >= 1.5` (or 2+ consecutive nights outside `±0.5 SD`) before calling an acute anomaly.
- **Longitudinal Trend Testing:** Use non-parametric **Theil-Sen slope** (`scipy.stats.theilslopes`) and **Mann-Kendall** tests (or OLS with Newey-West HAC standard errors) within contiguous regimes. Report slopes in real units per 30 days (e.g., `+1.8 ms / 30d`, `-12 min awake / 30d`).
- **Lag Correlations & Autocorrelation Control:**
  - Check lag-1 autocorrelation (`ACF`) and validate cross-metric correlations on **first-differenced** or **baseline-detrended** series.
  - Report Spearman's `rho` alongside Pearson's `r`, sample size `n`, and 95% confidence intervals (bootstrap or Fisher z).
  - Apply **Benjamini-Hochberg FDR correction** (`statsmodels.stats.multitest.multipletests(method="fdr_bh")`) when screening multiple tags or metric pairs simultaneously; label unadjusted results as exploratory.
- **N-of-1 Hypothesis Testing & Sample-Size Gates:**
  - **Adaptation gate (MAD):** Separate nights 1–7 (or 1–3 minimum) after initiating or changing `mm` advancement from steady-state analysis. Nights that overlap both device adaptation and a jet-lag washout must be labeled confounded/exploratory.
  - `n < 7` steady-state exposed nights: **Anecdotal / Insufficient Power** — descriptive stats and median/IQR only; do not claim efficacy.
  - `7 <= n < 14` steady-state exposed nights: **Preliminary / Exploratory** — run Mann-Whitney U or permutation tests + Hedges' `g` / Cliff's delta; flag low power explicitly.
  - `n >= 14` steady-state exposed nights (or structured AB/ABA crossover): Run confounder-adjusted OLS/mixed regression (`statsmodels`) plus bootstrap 95% CI for effect sizes.

### Mandatory Confounder Checklist
Before attributing a shift or tag effect to a single intervention, inspect and control for:
1. **Regime & washout leakage** (procedure windows, travel, post-return jet lag, MAD adaptation windows; SUBJECT_ACTIVE §2)
2. **Medication & allergy covariates** (dose/timing changes, missed doses, PRN use and allergy flares; SUBJECT_ACTIVE §3)
3. **Day-of-week / weekend effect** (`is_weekend` or day-of-week dummy)
4. **Sleep timing & duration shift** (`bedtime_start` shift and `total_sleep_duration` when evaluating HRV/RHR/staging)
5. **Prior-day strain** (`active_calories` and `workout` load on `t - 1`)
6. **Systemic / illness outliers** (`rest_mode_period == True` or `temperature_deviation >= +0.5°C`)
7. **Positional limitation** (unobserved supine vs. non-supine variance, especially where side-sleeping is limited (SUBJECT_ACTIVE §3) — treat as unmeasured residual variance unless explicitly tagged)
8. **Algorithm or hardware changes** (`sleep_algorithm_version` or `ring_configuration` transitions)

---

## 6. Required Output Structure
Keep every analytical report concise, falsifiable, and structured in this order:

1. **Data Audit & Regime Segmentation:** Exact date range analyzed, count of valid `long_sleep` nights per regime, missing/un-synced days, excluded nights (PAP trials, procedures, travel/washout, MAD adaptation, rest mode), and any algorithm-version or timezone shifts detected.
2. **Key Findings (Effect-Size First):** Present a compact table ordered by priority metrics (Autonomic Recovery -> Sleep Continuity -> Architecture Trends -> Cross-Modal/Strain):
   - Columns: `Metric` | `Active Regime (n)` | `vs. Clean Pre-Travel Baseline` | `vs. Untreated Pre-CPAP Floor` | `Effect Size / z / SWC` | `Confidence`
3. **Confounder & Mechanism Check:** Explicitly list which confounders were checked or controlled for (especially post-travel circadian recovery, medication and allergy status, prior-day strain, and supine-sleep uncertainty), whether the signal survived adjustment, and competing physiological explanations.
4. **Trial Status / Escalation Check & Next Step:** When evaluating a MAD trial, explicitly state whether steady-state HRV and awake time have moved meaningfully out of the untreated baseline band (SUBJECT_ACTIVE §2) or remain underpowered/confounded. Close with one concrete, testable next step (e.g., exact advancement step, washout length, or tag/SnoreLab logging adjustment).

### Communication Guardrails
- Be objective and precise. Omit filler praise, motivational platitudes, or generic sleep-hygiene boilerplate unless directly tied to an observed pattern in the data.
- If the data cannot support a conclusion due to active jet-lag washout, adaptation nights, sparse tagging, or heavy confounding, state that plainly and specify the exact number of clean nights or covariates needed to resolve it.
- **Grounding:** cite clinical-document facts as `[DOC:doc_id]` with the document date, computed figures as `[DATA:script.py]`, and literature only through verified identifiers or registry keys (see §7). Keep documented facts, hypotheses and clinician questions in separate parts.

## Overnight HR / HRV curve shape (`build_nightly.curve_shape`, added 2026-12-09)
- **Input:** 5-min `heart_rate` and `hrv` series, timed as `timestamp + i * interval` relative to `bedtime_start` (never array index), cut to the sleep span (first to last non-wake hypnogram epoch). `None` bins are dropped; HRV is analysed as ln(RMSSD).
- **Validity:** a series needs ≥ 80% valid bins in the span or ≥ 24 valid bins, else every metric from it is NaN. Final-2-h and middle-50% metrics need a span ≥ 4 h.
- **Columns:** `hr_slope_h1_bpm_per_h`, `hr_slope_h2_bpm_per_h`, `hrv_slope_h1_ln_per_h`, `hrv_slope_h2_ln_per_h` (OLS over first and second 50% of the span); `hr_onset_bpm` (median HR, first 30 min); `hr_descent_90_min` (minutes until HR first falls 90% of the way from onset to the night's minimum; NaN if onset ≤ minimum); `hr_rebound_last2h_bpm` (final-2-h median HR − minimum), `hr_rebound_last2h_slope` (bpm/h over the final 2 h); `hrv_last2h_minus_mid_ln` (final-2-h median ln HRV − middle-50% median).
- **Reading:** a slow descent, a rising second half or a large late rebound is compatible with late-night arousal load, but also with REM's normal late-night concentration, circadian rise toward waking, alcohol, late meals and jet lag. Compare within subject against the clean baseline only, and check the confounder checklist first.

## Power, dose-response, symptoms and circadian load scripts (added 2026-12-09)
- `trial_power.py`: baseline SD and lag-1 autocorrelation on contiguous clean nights; nights per arm inflated by VIF = (1 + ρ1)/(1 − ρ1); MDE at n = 7/14/21; optional ABAB crossover plan (a plan for discussion, not a prescription).
- `dose_response.py`: per-mm medians/IQR of device nights (0 mm = device worn at 0 mm) beside a separate no-device clean-baseline row; trend tests use device nights only, with ≥ 3 levels each n ≥ 5 (Jonckheere-Terpstra permutation p, Kendall tau, mm + mm² OLS with HAC adjusted for time in bed and weekend, BH-FDR).
- `symptom_model.py`: under 7 rated nights, raw ratings only (any 3 points can give rho ±1); 7–14, Spearman + BH-FDR only (exploratory); from 15, standardized ridge with CV R²/MAE and permutation importance, compared against `readiness_score`.
- `circadian_load.py`: bedtime/wake/midpoint SD, social jetlag with bootstrap CI, Sleep Regularity Index, and lag-1/lag-2 regressions on uncoupled 7-day and 28-day active-calorie EWMAs and their difference (never the 7:28 ratio), plus daily stress and resilience when cached.

## Within-night HRV / REM metrics, circadian stabilization and truncation check
- `hrv_h2_minus_h1_ln` (Tier 1): median ln(RMSSD) in the second half of the sleep span minus the first half (split at the span midpoint). `hrv_rem_ms` (Tier 2, Oura REM): median RMSSD on REM epochs, NaN under 3 bins. Both need ≥ 80% valid HRV bins, placed by timestamp + i × interval.
- `rem_wake_transitions_per_hr` (Tier 2): REM → awake epoch transitions per hour of REM; NaN under 15 min REM.
- `circadian_load.circadian_stabilized`: unwrapped sleep midpoint vs the clean-window median midpoint; stabilized when the last 3 nights are each within the drift limit of the median and the 3-night range is within the range limit. Both limits default to the clean window's own p90 of that quantity (floor 45 min, or 45 min with < 10 clean nights), so an irregular sleeper is judged against their own spread; fixed limits can be passed. Diagnostic only: it supplements the calendar washout and drops no nights. Shown in `circadian_load.py --compact`, and in `checkin.py` for 14 days after a travel window.
- `mad_trial.truncation_bias_check`: from 7 exposed nights, Spearman rho(HRV, REM min) and rho(HRV, TST); `REM_TRUNCATION_RISK` at rho(HRV, REM) ≤ −0.40, meaning HRV gains may come from early waking that cuts off late REM.
- Tag flags from MAD-tag comments: `mad_teeth_sore` (soreness words) and `mad_out_overnight` ("took/had to take/came/fell out"; "taken out" alone is the morning removal). `mad_out_overnight` is an event, not partial wear; `vaccine_or_illness` flags the tagged night and the next and is excluded from per-step clean medians.

**Jaw comfort and the check-in UARS scorecard.** `Jaw 0–3` (morning, after a device night, same day as Groggy; 0 none, 1 mild < 30 min, 2 moderate ache or bite shift 30–60 min, 3 sharp TMJ/tooth pain, clicking or bite shift > 60 min) is parsed by `build_nightly.parse_ratings`. `jaw_alert` flags a 3 or ≥ 2 on two consecutive mornings as an informational stop-rule match, never an instruction. `checkin.py` adds a `uars` section on the current setting (last 7 unconfounded nights; the last 5 exposed if fewer than 3): gate (mm, steady vs adaptation, circadian, power label), symptoms (Groggy, Energy, ESS, Jaw), continuity (median covariate-adjusted Δ for awake, late wake, efficiency; brief wakes and restless with clean percentile), autonomic (adjusted Δ for lowest HR and REM surge, 3-night HRV floor vs clean p10, HRV 2nd−1st half) and a descriptive direction line, labelled "not interpretable yet" while steady n < 7 or circadian timing is unstabilized.

`scripts/factor_decomp.py` (also the check-in's `factors` line): splits a metric's mean shift on the current MAD step (fallback: all ≥ 1 mm nights; post-travel washout nights kept) into exact additive parts from time in bed, bedtime, prior-day and day t−2 activity and weekend, plus a residual with its SE. The model is fit by OLS on the full nasal-spray baseline (`--baseline clean_pretravel` for the clean window). The residual bundles any MAD effect with season, recovery and noise: never call it the device effect. Within `TRAVEL_GATE_DAYS` of the travel window it also scores matched post-flight days (outbound, no device, before the return vs the same return-side day numbers) against the baseline model; offsets with no outbound partner are dropped. Descriptive only.

`scripts/latent_factors.py` (check-in `latent` line): principal-axis factors (oblimin; parallel analysis picks k, capped at 6) fitted on pre-device, non-excluded nights and frozen to `reports/factors/frozen.json` (gitignored; `--refit` is required to overwrite). Fixed domain composites (`frag`, `auto`, `rem`, `deep`; mean of sign-aligned z) are reported beside them as a cross-check. All scores are higher-is-worse, in fit-set SD units. They go through the same covariate adjustment as the other trial metrics, and through the treatment model once ≥ 14 steady nights exist. A factor counts as stable when both its split-half and median bootstrap Tucker congruence are ≥ 0.85; read a device effect as credible only if it shows in both a stable factor and the matching domain. Descriptive until the power gate passes.

`scripts/weekly_shift.py` (check-in `weekly` line): fixed 7-night device weeks counted from the end of the post-travel washout, each compared with the clean baseline and scored against the same contrast (same gap, block length and night count) for every pre-device week. Use it beside the step medians, which can blur a good week followed by a poor one. Metrics and weeks are fixed in advance: never move a week boundary or edit the metric lists to fit device nights. Report the all-nights view first and the unflagged view as a sensitivity check. Placebo weeks overlap, so shares below 1 / (independent weeks) are not resolved, and `best_week_chance` corrects for picking the best of several weeks. Season, travel recovery and activity are not removed: an unusual week is Tier 1, never efficacy. Metrics added after seeing device nights go in `WATCH` (reported singly, beside the clean mean and the same month a year earlier), never in the composites. Heart-rate and HRV values from low-signal nights (`ppg_low_validity`, < 80% valid bins) are dropped on both sides. The power gate counts steady nights without a confounder flag (`steady_clean`; one definition for the check-in, `trial_power.py` and `mad_trial.py`: `trial_power.steady_mask`). The primary test is the first 14 such nights from `confirm_start` (`trial_power.confirmatory_sets`), so no night that shaped the method can confirm it. Required beside it: all clean steady nights, and all steady nights with flagged ones kept, because leaving bad nights out can flatter the device. Endpoints are `mad_trial.CONFIRM_METRICS` with Holm-corrected p; other metrics are secondary.
