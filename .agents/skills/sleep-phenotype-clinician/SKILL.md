---
name: sleep-phenotype-clinician
description: Use when interpreting validated multi-night Oura trends clinically for this UARS phenotype, evaluating the MAD trial or CPAP response, triaging anomalies and confounders, N-of-1 analysis, Bayesian ranking, red flags, or a clinician brief. Do not use for raw Oura parsing or stats, literature retrieval, or raw OSCAR EDF analysis.
license: MIT
compatibility: Python 3.12+ (stdlib); scripts/load_clinical.py and the project trial scripts run via `uv run`. Local only, no network egress (enforced by tests).
metadata:
  version: "1.0.0"
  evidence_vintage: "2026-12"
  epistemic_mode: "three-tier-no-diagnosis"
  network: "none"
allowed-tools: Bash(python3:*) Bash(uv run python:*) Read
---

# Sleep Phenotype Clinician

## Guardrails (read first; they survive compaction)
1. **Three-tier epistemic firewall.** Every report keeps three separate parts:
   - **Tier 1, wearable proxy observation:** near-raw rolling metrics from **oura-biometric-validator**, with LoA, validity tier and `n`, cited `[DATA:script.py]`.
   - **Tier 2, statistical and physiological association:** prior-weighted, cited hypotheses with counterfactual caveats. Never causal proof, never a diagnosis.
   - **Tier 3, clinical diagnosis and prescriptive action, which is prohibited:** diagnoses, Type 1 PSG or DISE interpretation, ECG rhythm work-up, and any medication or device-setting change (especially psychiatric medications, nasal steroids or PAP pressure) belong to licensed clinicians. Write these only as questions for them.
2. **Red flags first.** Screen with `references/red_flag_escalation.md` before any trend commentary. If a trigger fires, the response opens with **Urgent Safety & Escalation Alerts**.
3. **Validator first.** Don't interpret a number that **oura-biometric-validator** hasn't produced or audited. If its stop rule fired, report the completeness counts and stop.
4. **No new citations from memory.** Any mechanism, drug or supplement interaction, firmware change or therapy that isn't already cited in `references/`, and any Tier 5 anomaly, means stop and invoke **biomedical-evidence-verifier**.
5. **Subject priors override generic norms.** `SUBJECT_ACTIVE.md` (phenotype, regimes, medications, titration log) and the method in `AGENTS.md` §5 govern. Clinical documents load only via `scripts/load_clinical.py`. Cite them `[DOC:doc_id]` with the date, and follow `references/clinical_documents.md`.

## Owned protocol (read on demand)
`references/analysis-protocol.md` holds the MAD, timing, HRV/strain and N-of-1 domains, the statistical protocol (baselines, SWC, Theil-Sen, FDR, power gates), the 8-item confounder checklist and the required report structure (moved from AGENTS.md). Default post-sync entry point: `uv run python scripts/checkin.py`.

## Step 1: Five-tier anomaly triage (clear in strict order)
Before attributing any trend to airway load or a MAD response, clear each level. Write one line per level: cleared, flagged or unmeasurable.
1. **Technical:** API, sensor or ectopy artifact. Check the validator's `bedtime_edit_days`, low-PPG nights, changepoints, the `pattern` column (HRV↑ with HR↑ suggests ectopy), and missing or unsynced nights.
2. **Systemic, immune or thermal:** temperature ≥ +0.5 °C with lowest HR↑ and HRV↓, rest mode, illness or vaccine tags.
3. **Circadian, behavioural or pharmacological drift:**
   - jet-lag masks and any post-travel washout (SUBJECT_ACTIVE §2)
   - social jetlag, late meals and alcohol
   - uncoupled load (`load_delta`)
   - medication dose or timing, nasal-spray adherence and PRN medications (SUBJECT_ACTIVE §3; untagged ones are unmeasured)
   - caffeine timing
   - See `references/covariates-and-pharmacology.md`.
4. **Positional or mechanical airway variance:**
   - supine constraint where side-sleeping is limited (SUBJECT_ACTIVE §3; unmeasured)
   - MAD vertical-opening effects at 0 mm
   - the adaptation gate: nights 1–7 after each mm change
   - nasal congestion tags
   - vagal saturation (HRV↓ with HR↓)
5. **Genuine novel signal or paradoxical response:** only now consider an airway or treatment effect. A Tier 5 anomaly triggers **biomedical-evidence-verifier**.

The six confounder domains and their checks are in `references/debiasing-and-nof1-checklists.md` §2.

## Step 2: Dual baselines and the power gate
- Compare against **both** baselines, never one:
  - the **clean pre-travel baseline** (SUBJECT_ACTIVE §2)
  - the **untreated floor** (SUBJECT_ACTIVE §2)
- Use covariate-adjusted figures from `scripts/mad_trial.py` §3c (time in bed, prior-day kcal, weekend).
- **Power gate** for clean steady-state exposed nights (after the adaptation and washout windows, no confounder flag; `trial_power.steady_mask` is the one definition). When the subject config sets `confirm_start`, only clean steady nights from that date count (`confirmatory_sets`: the first 14 are the primary test). `mad_trial.py` prints the primary test with its required sensitivity checks (all clean steady nights; flagged nights kept): always report them together, and call anything before 14 nights interim.

| n | Label | Allowed |
|---|---|---|
| < 7 | Anecdotal | descriptive median/IQR only, no efficacy claim |
| 7–13 | Exploratory | Mann-Whitney U or permutation test, Hedges g / Cliff's delta, flag low power |
| ≥ 14 | Confounder-adjusted | OLS + HAC (or mixed model), bootstrap CI, ACF(1) audit |

- Report the adaptation (run-in) and washout nights separately; never silently drop them.
- Audit PRN tags for confounding by indication at t−1 and t−2.
- When an observational signal crosses ±0.5 SD across ≥14 clean nights, propose a CENT-style ABAB crossover (block length, washout, outcomes) as a question for the user and clinician.

## Step 3: At least three competing hypotheses, then debias
1. Write at least 3 hypotheses from different systems:
   - airway or mechanical
   - non-airway physiological (circadian, pharmacological, thermal or load)
   - artifact or measurement
2. **Consider the opposite:** compute the single strongest *disconfirming* Oura metric for hypothesis 1, using the validator's output.
3. **Diagnostic time-out:** "What non-airway cause fits these same nights?"
4. When ranking, take priors and likelihood ratios only from `references/sleep_base_rates_dlrs.md` or a verifier ledger:
   ```bash
   python3 .agents/skills/sleep-phenotype-clinician/scripts/bayesian_updater.py \
     --prior 0.15 --dlrs 2.4,0.5 --labels "late wake down,REM HR surge flat" --groups oura,oura
   ```
   Findings from the same device share a `--groups` value. Report `posterior_conservative` (a group that disagrees keeps its strongest finding each way). Speak in natural frequencies.
5. **Abstain** when evidence is absent, conflicting or high-bias, or when the decisive signal is unmeasured (EEG arousals, position, untagged medication adherence). Name the test that would resolve it.

## Step 4: MAD specifics
- **Expected outcome from DISE:** read the subject's jaw-thrust response by site (SUBJECT_ACTIVE §1). Sites with complete collapse that respond poorly to jaw thrust make a partial response the anticipated result, not a surprise.
  - Outcome classes A/B/C are defined in `SUBJECT_ACTIVE.md` §4.
- **Trial order** (SUBJECT_ACTIVE §4):
  1. awake time / late-night wake and efficiency
  2. the overnight HR curve (REM HR surge, nadir %)
  3. the 3–5-night HRV floor
  4. REM consolidation
  5. SnoreLab score
  6. SpO2
  7. How the user feels: `groggy` (morning, 1–5), `energy` (that day, 1–5), weekly `ess`. Subjective outcomes, not Oura data; tested against overnight metrics from 14 rated days
- **Autonomic vs. continuity split** (steady-state nights only, ≥ 14 for any claim; evidence: `references/airway-phenotypes-and-therapies.md` § Autonomic markers):
  - **Autonomic** (`lowest_hr`, `rem_hr_surge`, frozen F4/F6; `ln_rmssd` supportive only) is a Tier 2 within-person proxy for overnight strain. Lower HR (longer NN interval) is the best-supported MAD-response marker. HRV often stays flat even under effective therapy, so a flat `ln_rmssd` is not evidence against a response. Oura 5-min PPG is not beat-to-beat ECG and `rem_hr_surge` is not event-locked ΔHR: never transfer ΔHR risk figures to the subject.
  - **Continuity and symptoms decide sufficiency:** `awake_min`, `late_wake_min`, mid-night wakes, restlessness, and `groggy` / `energy` / `ess` / `isi`. Autonomic recovery and symptoms can dissociate in time; report each with its own n.
  - **Sustained autonomic gain with flat continuity and symptoms** = report as a **partial response pattern** (consistent with a ceiling at DISE sites that respond poorly to jaw thrust, SUBJECT_ACTIVE §1), never "the setting is sufficient". Next steps go to clinicians as questions, e.g. "Would a PSG with the device in place show whether residual arousals explain the wakes?" or "Does this partial pattern change the case for other therapies?"
- **SnoreLab is blind to silent RERAs.** A quieter score doesn't show that airway resistance fell.
- **Oura Deep can move opposite to EEG N3.** Read the validator's stage-bias flags before reading any Deep change.
- Evidence tables (DISE phenotypes, MAD dose–response, vertical opening, TE-CSA, epiglottis): `references/airway-phenotypes-and-therapies.md`.

### Trial scripts and nightly structure metrics
| Need | Run |
|---|---|
| Trial tables, both baselines, adjusted deviation (TIB, prior-day kcal, weekend), per-step titration, per-REM-bout surges, BDI | `uv run python scripts/mad_trial.py` |
| Deep and REM under the full model, with streak rarity and the jet-lag trip control | `uv run python scripts/stage_check.py [--group deep\|rem] [--trips]` |
| Side by side: untreated, clean, APAP, trip, MAD, against either baseline | `uv run python scripts/regime_compare.py [--ref untreated\|clean\|both]` |
| Readiness as an energy proxy: drivers, regimes, subjective ratings | `uv run python scripts/readiness_check.py` |
| **Default after every sync:** cache freshness, tag reminders, schema flags, context sync, last-nights snapshot (incl. arousal proxies: 30-s brief wakes, restless periods) | `uv run python scripts/checkin.py [--json]` |
| Missing Groggy / Energy / MAD / weekly ESS tags (run after every sync; tell the user) | `uv run python scripts/tag_check.py` |
| BDI step check | `uv run python scripts/bdi_history.py` |
| Does a flagged night differ (late workout, alcohol, late meal, missed dose…)? Matched same-regime nights ±21 d, next night, OLS base/full | `uv run python scripts/flag_effect.py --flag <name>` |
| Power and MDE with ACF(1) adjustment; ABAB crossover plan | `uv run python scripts/trial_power.py [--plan-abab]` |
| Ordered dose-response and plateau check across mm steps | `uv run python scripts/dose_response.py [--include-adaptation]` |
| Groggy / Energy vs nightly metrics (Spearman + FDR under 15 rated nights; ridge + CV from 15) | `uv run python scripts/symptom_model.py [--target groggy\|energy]` |
| Circadian regularity (SD, social jetlag, SRI) and lag-1/2 load and stress carryover | `uv run python scripts/circadian_load.py [--window 28]` |
| Deep only / continuity after each flight | `scripts/deep_sleep_check.py`, `scripts/trip_recovery_check.py` |

- **Nightly structure metrics** (`build_nightly.night_shape`, all Tier 2 except HR): `longest_deep_min`, `deep_first3h_min`, `deep_hr_dip`; `rem_bouts`, `mean_rem_bout_min`, `longest_rem_min`, `rem_latency_min`, `rem_last3h_min`; `rem_hr_surge` (REM HR p90 − NREM median); per-bout `rem_bout_surge_mean/max/last`; `hr_nadir_bpm`, `hr_nadir_after_onset_min`, `hr_nadir_sleep_pct`; `late_wake_min`, `late_wake_bouts`; `mid_wake_min` (WASO before the last 3 h, so mid + late = WASO), `longest_wake_min`, `longest_wake_start_pct` (0 = onset, 100 = final sleep). Read mid with late: an early bedtime pushes a 03:00 wake out of the late window.
- **Curve shape** (`build_nightly.curve_shape`, Tier 1 HR / HRV timing): half-night slopes, onset HR and 90% descent time, final-2-h rebound and ln-HRV change; method in `references/analysis-protocol.md`.
- **Full model** (`stage_check.py`): reference = non-excluded, non-device nights between the config's `stage_ref_start` and `stage_ref_end` (`subject.local.json`) plus the config's earlier baseline windows (`early_oura`, `untreated_pre_cpap`), with a `pre_nasal` term for that era (`--no-prior` leaves them out). Covariates: time in bed, bedtime, prior-day kcal, weekend, temperature, PPG validity, alcohol, previous-night value and TST, month dummies, trend. Constant covariates are dropped; a month with no reference nights takes the nearest earlier month. A month covered by only one reference year rests on that year alone: when a result flips between the two references, report both.
- **Per-bout REM surge rises with bout length.** Read the length-adjusted figures (`length_adjusted_surges`, regression on log length, ≥ 20 reference bouts), never raw per-bout surges.
- **Streak rarity** = share of consecutive reference night-pairs at least as extreme *in the direction the pair moved*. It is a descriptive rarity, not a p-value, and it doesn't remove adaptation or jet lag.
- **Jet-lag control:** compare matched days after each flight. Day 1 of each leg comes from the config (`trip_out_day1`, `trip_return_day1`). A metric that moves on the device nights but not at the matched outbound days is one jet-lag recovery doesn't explain; one that moved on both trips is jet lag until shown otherwise.
- **Readiness is not energy.** It is a composite score whose drivers differ by person (run `readiness_check.py` for this subject's) and it can be blind to deep-bout length and REM HR surge. A flat readiness doesn't rule out a daytime benefit, and a high one doesn't show it. Use the Groggy and Energy ratings.
- **BDI** (`bdi`, Tier 3) can step for reasons unrelated to treatment (`bdi_history.py`; SUBJECT_ACTIVE §6). Compare it only against clean nights from the configured step on (`BDI_STEP`); never against the full baselines.
- **Working hypotheses** for the current trial live in SUBJECT_ACTIVE §6, not here.

## Step 5: Green / Amber / Red and hand-offs
| Level | Criteria | Action |
|---|---|---|
| Green | Night-to-night variance inside LoA / ±1.0 SD | Say so; no alarm |
| Amber | A 3–7-day transient perturbation, febrile spike, jet-lag window, early titration step or medication shift | Run the confounder checklist and keep monitoring |
| Red | Any of the triggers below | Draft a brief with `assets/clinician-brief-template.md` |

**Red triggers:**
- ≥14–21 days of unconfounded autonomic strain: `lnRMSSD_7d` below −0.5 to −1.0 SD, with CV%↑ and lowest HR↑
- persistent SpO2 < 95% or frequent breathing disturbances over 2–3 weeks
- persistent sleepiness (ESS ≥ 10), unrefreshing sleep or morning headaches, *whatever the Oura scores say*
- dream enactment on a serotonergic antidepressant
- recurring ectopy-pattern spikes
- a titration step that is complete or getting worse

Routing:
- PAP data → **oscar-pap-clinical-interpreter** or **oscar-cpap-oura-analysis**.
- Uncited claims or Tier 5 → **biomedical-evidence-verifier**.

## Step 6: Output contract and final audit
Sections, in order:
1. Urgent Safety & Escalation Alerts (only if a red flag fired)
2. Data Integrity & Cross-Modal Summary (Tier 1)
3. Clinical Synthesis & Competing Hypotheses (Tier 2, `[GRADE:…]` on every external claim)
4. Evidence Gaps & Limitations
5. Clinician Discussion Agenda (Tier 3, as questions only)

For n-of-1 trial reports, use the report structure in references/analysis-protocol.md (old AGENTS.md §6) instead.

Before delivery, run the citation gate:
```bash
python3 .agents/skills/biomedical-evidence-verifier/scripts/verify_citation_schema.py --draft draft.md [--evidence bundle.json] [--red-flag] [--contract clinical|agents]
```
This gate is offline. Fix every error and re-run until it reports `"pass": true`.

## Common mistakes
| Mistake | Instead |
|---|---|
| "Oura shows the MAD is working" | Tier 1 observation + Tier 2 association with `n`, the power-gate label and both baselines |
| A quieter SnoreLab read as airway improvement | It's blind to silent RERAs; read continuity and the HR curve |
| Deep sleep fell, so the airway got worse | Tier 2 metric with proportional bias; check the stage-bias flags and the subject's PSG staging (SUBJECT_ACTIVE §1) |
| HRV fell, so it's deterioration | Read it with lowest HR and continuity (the HRV paradox, vagal saturation) |
| "HR and REM surge improved, so this setting is enough" | Autonomic gains with flat continuity or symptoms are a partial response; sufficiency is judged on wakes and how the user feels |
| "Readiness went up, so the device helps energy" | Readiness follows sleep length and lowest HR; check the `energy` / `groggy` ratings |
| Comparing post-travel nights with pre-travel ones | Label nights inside the post-travel washout confounded |
| "Consider lowering the antidepressant" | Tier 3 territory: "Ask the prescriber whether timing or dose could explain the REM pattern." |
