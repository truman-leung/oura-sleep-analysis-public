# Covariates and pharmacology: quantitative priors

Status legend as in `airway-phenotypes-and-therapies.md`:
- **FT**: numbers verbatim in the full text.
- **AB**: numbers verbatim in the abstract.
- **EX**: the PMID exists; numbers not found or not checked.
- **UNV**: unverified.

Subject medication facts (which drugs, doses, timing, tag coverage) live only in `SUBJECT_ACTIVE.md` §3. This page holds drug-class evidence for common covariates, not the subject's regimen: a class listed here says nothing about what the subject takes.

## Antidepressants (SSRIs, SNRIs, tricyclics)
| Effect | Source | Status | Note |
|---|---|---|---|
| ln RMSSD −0.312 with SNRI use; −0.101 per DDD | NESDA, PMID 31622521 (PMC6916630) | FT | The "HR +3.17 bpm" figure was **not found (UNV)** |
| REM latency 58.5 → 193.6 min | Kluge et al. 2007, PMID 17337164 | AB | "REM −45.7%" **not found (UNV)**. Single-drug study: read the title and population before applying it to another agent |
| REM sleep without atonia with antidepressants, RR 9.98 | Lee et al. 2016, PMID 26446247 | EX (9.98 not found) | Prevalence context for dream enactment on antidepressants (a red flag) |
| Pharmacokinetics (half-life, morning vs evening dosing) | the drug's label | **UNV** (not retrieved) | Timing is a prescriber question |

Interpretation: a chronically lower ln RMSSD and long REM latency can be drug effects (the rows above cover SNRIs and one single-drug study, not every class). Don't read them as airway effects unless they change while the dose stays fixed.

## Nasal and inhaled corticosteroids
| Effect | Source | Status | Note |
|---|---|---|---|
| Improves sleep and flow-limitation measures in allergic rhinitis (p = 0.02) | Meltzer et al. 2010, PMID 20642206 | EX (0.02 not found) | |
| Nasal resistance predicts oral-appliance failure | Zeng et al. 2008, PMID 18457242 | EX | Lapses could reduce the MAD response; check whether adherence is tagged |
| Inhaled corticosteroids (asthma) and OSA risk | PMID 39194421 (PMC11352062) | EX | Different route; don't extrapolate to nasal sprays |

## Antihistamines
| Effect | Source | Status | Note |
|---|---|---|---|
| Sedation OR 3.53 vs loratadine | Cited to PMC1118461 = PMID 11023307 | **UNV**: that PMID is a 2000 *BMJ* letter, "All antihistamines cross blood-brain barrier", with no abstract | Don't quote the OR |
| Confounding by indication | method | — | As-needed doses cluster on symptomatic nights; compare t−1 and t−2 first |

## Caffeine and over-the-counter supplements (examples)
| Effect | Source | Status | Note |
|---|---|---|---|
| Caffeine 107 mg should be taken ≥ 8.8 h before bed | Gardiner et al. 2023, PMID 36870101 | AB | Flag doses inside this window (`Late caffeine` tags) |
| L-theanine and sleep | Cotter et al. 2026, PMID 41176609 | EX | The tobacco-industry R&D COI flag is **UNV**; check funding before citing |
| Magnesium: small subjective ISI effect, d = 0.2 | Schuster et al. 2025, PMID 40918053 | AB | |
| Magnesium: insufficient evidence overall | Lopresti et al. 2026, PMID 42661485 | EX | |

## Other classes with no curated source yet
Beta-blockers, stimulants, sedative-hypnotics, opioids, alcohol, melatonin, thyroid hormone and decongestants are common covariates in sleep and HRV work, but nothing here covers them. Get a verified source from **biomedical-evidence-verifier** before stating an effect.

Test the subject's own tags with `explore_findings.py` (results go in SUBJECT_ACTIVE §3).

## Position
| Item | Source | Status |
|---|---|---|
| Supine-related OSA, mechanisms and therapy | Joosten et al. 2014, PMID 23669094 | EX |

The subject's positional figures, if any, are in SUBJECT_ACTIVE §1. Position is unmeasured in the Oura data.

## Circadian: time-zone travel
- The washout for each trip is set in SUBJECT_ACTIVE §2 and the config's `post_travel_washout` window.
- The validator's heuristic mask is `ceil(hours shifted / 1.5) + 2` days. Report it as a heuristic and compare it with the configured washout.
- Social jetlag (`compute_autonomic_stats.py`, `explore_findings.py`) is a weekly confounder: keep `weekend` as a covariate.

## Load and timing
- Time in bed and prior-day active calories both move nightly metrics; the subject's effect sizes come from `explore_findings.py` and are recorded in SUBJECT_ACTIVE §3.
- Load enters models as `kcal100_tminus1` and `load_delta`, never as an ACWR ratio.
