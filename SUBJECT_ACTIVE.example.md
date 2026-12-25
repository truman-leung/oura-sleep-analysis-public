# SUBJECT_ACTIVE.md — current subject state (hot context)

**Fictional example.** Copy to `SUBJECT_ACTIVE.md` (gitignored) and replace with the real subject's state. The dates match `subject.example.json`, so `scripts/check_context_sync.py` passes against the example config.

## Maintenance
- New or changed fact: update the line here (if current) **and** append a dated line to `context/changelog.md`. Tag provenance: `[clinician]`, `[user]`, `[verified YYYY-MM-DD, script]`.
- Corrections: ~~strike~~ the old value in the cold file that holds it; never delete.
- Dates in the tables below must equal the subject config (`scripts/check_context_sync.py`).

## 1. Phenotype (summary; detail: `context/clinical_history.md`)
- Example: adult with upper-airway resistance syndrome; PSG and DISE summaries `[clinician]`.
- Which Oura metrics were checked against PSG on the lab night, and how they differed `[verified YYYY-MM-DD]`.

## 2. Regime windows and trial (Oura wake days)
| Window key | Start | End | Rule |
|---|---|---|---|
| `early_oura` | 2019-08-14 | 2019-11-08 | early baseline |
| `untreated_pre_cpap` | 2019-12-05 | 2020-02-09 | untreated floor |
| `apap_trial` | 2020-02-13 | 2020-04-05 | exclude |
| `apap_rental_tail` | 2020-04-06 | 2020-04-12 | exclude |
| `clean_pretravel_nasal` | 2020-11-26 | 2021-01-10 | clean baseline |
| `dise` | 2020-11-16 | 2020-11-21 | exclude |
| `travel` | 2021-01-19 | 2021-02-03 | exclude |
| `post_travel_washout` | 2021-02-04 | 2021-02-10 | exclude / confounded |

| Date key | Date |
|---|---|
| `nasal_spray_start` | 2020-05-03 |
| `trial_start` | 2021-02-05 |
| `ratings_start` | 2021-02-10 |
| `bdi_step` | 2020-12-20 |
| `bdi_split_from` | 2020-09-14 |
| `stage_ref_start` | 2020-04-13 |
| `stage_ref_end` | 2021-01-10 |
| `trip_out_day1` | 2021-01-20 |
| `trip_return_day1` | 2021-02-04 |
| `report_from` | 2020-11-10 |
| `cpap_window_start` | 2020-02-12 |
| `cpap_window_end` | 2020-04-06 |
| `cpap_clock_fix_from` | 2020-03-08 |
| `jaw_start` | 2021-02-11 |
| `isi_start` | 2021-02-15 |
| `confirm_start` | 2021-03-04 |

Trial: device, titration steps, stop rules and the steady-state gate `[user]`.

## 3. Active confounders and tags
- Daily medications (tag names in the config's `daily_dose_tags`), nasal spray (`nasal_spray_tags`), PRN medications, caffeine timing.
- Required covariates: time in bed, prior-day active kcal, weekend.
- Tag schema: `MAD <n>mm`, `MAD partial`, `Jet lag`, `Alcohol`, `Late meal`, ratings `Groggy 1–5`, `Energy 1–5`, weekly `ESS <n>` / `ISI <n>`, `Jaw 0–3`.

## 4. Trial priorities
1. Awake time / late-night wake and efficiency. 2. Overnight HR curve. 3. HRV floor. 4. REM and deep structure (Tier 2). 5. Snoring app. 6. SpO2. 7. Subjective ratings.

## 6. Open items
- Example: referrals pending; tags still needed.

## On-demand context index
| File | Read when |
|---|---|
| `context/clinical_history.md` | PSG/DISE/consult detail |
| `context/trial_detail.md` | Regime table, confounders, tagging schema |
| `context/changelog.md` | Dated change log |
