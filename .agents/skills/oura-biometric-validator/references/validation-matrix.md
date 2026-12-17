# Oura validation matrix (ECG / PSG / thermal / SpO2)

**Verification status**, checked 2026-12-07 with `pubmed_rtv.py fetch` / `fulltext` / `verify-claim` (cache in `.literature_cache/`):
- **FT**: every number shown was found verbatim in the open-access full text.
- **AB**: every number shown was found verbatim in the PubMed abstract.
- **EX**: the PMID resolves and the title matches the topic; the numbers were not checked, or were not found.
- **UNV**: user-supplied and not verified. Never quote these as fact.

No record listed here is retracted. Records flagged with an erratum are marked ⚠.

## Tier 1A: nocturnal HR, RMSSD, temperature
| Source | Device / reference / population | Result | Status | Caveats |
|---|---|---|---|---|
| Dial et al., *Physiol Rep* 2025, PMID 40834291 | **Gen 4** vs ECG; 13 healthy adults, 536 nights | RHR CCC 0.98, MAPE 1.94%; RMSSD CCC 0.99, MAPE 5.96%; RMSSD LoA −11.78 to +9.85 ms | **FT** | Healthy, small n: downgrade for indirectness to UARS. Check funding before citing. |
| Cao et al., *JMIR* 2022, PMID 35040799 | Gen 2/3 era ring vs Shimmer3 chest ECG; 35 healthy adults at home | Low mean biases for HR and HRV, for both 5-min and whole-night values | **AB** (wording only) | Full text (PMC8808342, Tables 2–3): HR r 0.993 (5-min) / 0.9997 (per night); RMSSD r 0.915 / 0.962 with a mean bias of about −15 ms. The older 0.992–0.994 / 0.937–0.979 range is not in the paper (contradicted, 2026-12-09). The rule "prefer whole-night RMSSD, don't use PPG LF/HF" is our reading of the design, not a quoted result. |
| *Sensors* 2024, PMID 39686012 (nocturnal HR, rMSSD and frequency-domain derivation) | Ring PPG | The 80% figure is in the abstract | **AB** (number only) | Read the excerpt before stating the ≥80%-valid-segments rule as the paper's. In this project it's a QA threshold (`audit_oura_schema.py`). |
| Mason et al. (TemPredict), *Sci Rep* 2022, PMID 35236896 ⚠ erratum | Gen 2/3 multimodal data; COVID-19 detection | AUC 0.819 | **AB** | This is a COVID-19 detection model. The rule "temperature ≥ +0.5 °C with RHR↑ and HRV↓ means systemic strain" is a project heuristic (**UNV**), not this paper's threshold. The Aug 2026 medRxiv illness preprint is non-peer-reviewed and wasn't retrieved. |

## Tier 1B: TST, timing, wake, efficiency, breathing rate
| Source | Population | Result | Status | Caveats |
|---|---|---|---|---|
| Khan et al., *OTO Open* 2025, PMID 41230431 (meta-analysis vs PSG) | Mostly healthy | TST bias −2.97 min | **FT** | SOL "publication bias p = 0.03" **not found (UNV)** |
| Herberger et al., *Sci Rep* 2025, PMID 40108409 | Sleep-clinic patients | Wake sensitivity 46.19%; 4-stage accuracy 53.18%; sleep/wake kappa 0.43; REM +31.56 min; WASO bias −8.56 min (to −90.5); efficiency bias +3.02% | **FT** | "Up to +30.7%" efficiency **not found (UNV)**. Oura disputes the methods (5-min API data, pre-OSSA 2.0; de Zambotti et al. 2025 comment, **not retrieved**). This project also consumes 5-min API data, so the caveat applies to it too. |
| Lee et al. 2023, PMID 37917155 (11 consumer sleep trackers) | Mixed | — | **EX** | The WASO −8.56 figure is not in this paper's text; it belongs to Herberger. |
| Svensson et al. 2024, PMID 38382312 | **Gen 3 / OSSA 2.0**; 96 healthy Japanese adults, multi-night PSG | Sleep sensitivity 94.4–94.5%; wake specificity 73.0–74.6%; efficiency underestimated 1.1–1.5%; REM underestimated 4.1–5.6 min | **AB** | The "76–79% 4-stage accuracy" figure is **not in the abstract (UNV)** |

Implication: wake is under-called in clinical cohorts. Treat `awake_time` and `efficiency` as conservative lower bounds of fragmentation, and pair them with `restless_periods` and `movement_30_sec`.

## Tier 2: staging (within-subject trends only, ≥14 nights)
| Source | Population | Result | Status | Caveats |
|---|---|---|---|---|
| Altini & Kinnunen, *Sensors* 2021, PMID 34201861 | Earlier ring generation; healthy | 4-stage accuracy 79%. Proportional bias: **Deep = 26.85 − 0.32 × ref (LoA ± 52.63 min)**; **REM = 42.83 − 0.45 × ref** | **FT** (Table 3) | Encoded in `compute_autonomic_stats.py` (`*_expected_bias_min`, flag at \|bias\| > 15 min). Indirect for Gen 4 and UARS. |
| Robbins et al., *Sensors* 2024, PMID 39460013 | Gen 3; 35 healthy adults, one PSG night | Stage sensitivity 76.0–79.5%; no difference from PSG in stage durations | **AB** | Healthy cohort; a single night |
| Herberger 2025 (above) | Clinic patients | 53.18% (4-stage); kappa 0.43 (sleep/wake) | **FT** | |
| Searles et al., *SLEEP Advances* 2026, DOI 10.1093/sleepadvances/zpag006 | Healthy young and older adults | Deep overestimated by +71.5 min (p = 0.001) in reduced-SWS cohorts | DOI **verified (Crossref)**; number **UNV** | Read the full text before quoting |
| Oura Gen 4 PSG validation, NCT07908199 | n = 60 | Recruiting, 2026-08-28 → 2027-01-31 | **verified (ClinicalTrials.gov)** | No independent peer-reviewed Gen 4 staging validation was found as of 2026-12 |

**Subject calibration:** compare Oura Deep with N3 on any night that has a PSG (SUBJECT_ACTIVE §1). Never equate Deep with N3.

## Tier 3: composites and SpO2
Composite scores, `daily_stress`, `daily_resilience`, `daily_spo2` and Breathing Regularity have no independent Gen 4 clinical validation or clearance identified (**UNV**; no source retrieved). SpO2 is insensitive to non-hypoxic UARS, where saturation stays ≥ 92% (SUBJECT_ACTIVE §1 shows normal SpO2 on PSG).

## Failure modes (PPG)
| Pattern | Source | Status | Note |
|---|---|---|---|
| PRV diverges from ECG HRV during obstructive breathing | Khandoker et al. 2011, PMID 20980188 | **EX** | Concept only |
| Ectopy and RR editing distort HRV (isolated RMSSD spikes) | Peltola 2012, PMID 22654764 | **EX** | "Spike with rising RHR = possible ectopy" is a project heuristic |
| ln RMSSD falls with falling HR = saturation, not fatigue | Buchheit 2014, PMID 24578692 (PMC3936188) | **EX** | Concept; no thresholds quoted |
| Poor perfusion / Raynaud's degrade optical readings | Poorzargar 2022, PMID 35119597; Ramos 2025, PMID 41076468 | **EX** | Both are **pulse-oximetry** studies: indirect for ring PPG null ratios |
| Late HR nadir phenotype | LEMURS, PMID 39015512 (Gen 3, ~600 students) | **AB** | Two curve shapes; a later nadir goes with shorter Deep and REM. The **64.9% / 35.1% cut-offs were not found (UNV)**, so the script uses heuristic thirds. |

## Load, HRV monitoring, timing
| Item | Source | Status | Note |
|---|---|---|---|
| 7-day rolling ln RMSSD, minimum valid days | Plews et al. 2014, PMID 24334285 | **AB** (the "3" only) | The "≥ 5 nights when CV > 10%" rule is **UNV** |
| ACWR is mathematically coupled; use uncoupled loads | Impellizzeri et al. 2020/2021 | **UNV** (not retrieved) | The script reports EWMAs, never a ratio |
| Sleep Regularity Index | Windred et al., *Sleep* 2024, PMID 37738616 | **EX** | SRI is a stronger mortality predictor than duration (title) |
| Social jetlag | Wittmann et al. 2006, PMID 16687322 | **EX** | |
| Jet-lag mask `ceil(Δ/1.0)+2` east, `ceil(Δ/1.5)+2` west | — | **heuristic** | Eastman 2005 (PMID 15700719) is about pre-flight advancing; it isn't the source of this rule |

## Regulatory scope
Oura is a general-wellness trend instrument.
- AASM consumer sleep technology position statement: Khosla et al. 2018, PMID 29734997 (**EX**).
- World Sleep Society recommendations on consumer trackers: Chee et al. 2025, PMID 40300398 (**EX**).
- FDA General Wellness policy, Jan 2026 update: **UNV** (not retrieved).
