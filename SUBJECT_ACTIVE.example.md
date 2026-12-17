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
| `early_oura` | 2019-10-02 | 2020-01-01 | early baseline |
| `untreated_pre_cpap` | 2020-01-11 | 2020-02-21 | untreated floor |
| `apap_trial` | 2020-02-26 | 2020-03-15 | exclude |
| `apap_rental_tail` | 2020-03-16 | 2020-03-18 | exclude |
| `clean_pretravel_nasal` | 2020-10-05 | 2020-11-15 | clean baseline |
| `dise` | 2020-09-28 | 2020-10-01 | exclude |
| `travel` | 2020-11-20 | 2020-12-02 | exclude |
| `post_travel_washout` | 2020-12-03 | 2020-12-09 | exclude / confounded |

| Date key | Date |
|---|---|
| `nasal_spray_start` | 2020-03-10 |
| `trial_start` | 2020-12-04 |
| `ratings_start` | 2020-12-09 |
| `bdi_step` | 2020-11-01 |
| `bdi_split_from` | 2020-08-01 |
| `stage_ref_start` | 2020-03-19 |
| `stage_ref_end` | 2020-11-15 |
| `trip_out_day1` | 2020-11-21 |
| `trip_return_day1` | 2020-12-03 |
| `report_from` | 2020-10-01 |
| `cpap_window_start` | 2020-02-25 |
| `cpap_window_end` | 2020-03-16 |
| `cpap_clock_fix_from` | 2020-03-08 |
| `jaw_start` | 2020-12-10 |
| `isi_start` | 2020-12-14 |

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
