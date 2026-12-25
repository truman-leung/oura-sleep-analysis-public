# Evidence grading rubric: Core GRADE (2025) + OCEBM 2011 v2.1 + RtV verdicts

Verification of the frameworks themselves:
- **Core GRADE** (Guyatt et al., *BMJ* 2025, series): no PMID has been checked in-session. Before citing the series as a source, verify it with `pubmed_rtv.py search --query 'Core GRADE[ti] AND Guyatt[au]'`. The rubric below follows the standard GRADE domains.
- **Retrieve-Then-Verify** (Liang et al., *JMIR AI* 2026, PMID 42748453): existence-verified 2026-12-07; numbers not checked.

## 1. Source tiers (label every source)
| Tier | Includes | Mandatory label |
|---|---|---|
| A / 1 | AASM, AADSM and WSS clinical practice guidelines; Cochrane / PRISMA systematic reviews and meta-analyses | strength of recommendation, stated separately from certainty |
| B / 2 | RCTs; blinded validation against PSG or ECG | population (healthy vs clinical) |
| C / 3 | Observational cohorts; crossover and n-of-1 trials | confounding caveat |
| D / 4 | Case series; **preprints** (watermark "Non-Peer-Reviewed Preprint"); **vendor white papers and trade press** (watermark "company / trade-press reported, COI") | the watermark goes in the same sentence as the claim |

## 2. OCEBM 2011 (v2.1): question-specific level
Write it as: `OCEBM 2011 (v2.1) Level N for <question type>`.

| Level | Diagnosis / monitoring accuracy | Treatment benefit | Harms (common) | Prognosis | Prevalence |
|---|---|---|---|---|---|
| 1 | SR of cross-sectional studies with a consistent reference standard and blinding | SR of RCTs or **n-of-1 trials** | SR of RCTs / nested case-control / n-of-1 | SR of inception cohorts | Local, current random-sample survey |
| 2 | Individual cross-sectional study with a consistent reference standard and blinding | RCT or dramatic-effect observational study | RCT or dramatic-effect observational study | Inception cohort | SR of surveys matching the local setting |
| 3 | Non-consecutive studies, or no consistent reference standard | Non-randomized controlled cohort / follow-up | Non-randomized cohort / post-marketing surveillance | Cohort, or the control arm of an RCT | Local non-random sample |
| 4 | Case-control, or a poor / non-independent reference standard | Case series, case-control, historical controls | Case series, case-control | Case series / poor cohort | Case series |
| 5 | Mechanism-based reasoning | Mechanism-based reasoning | Mechanism-based reasoning | — | — |

Move down a level for poor quality, imprecision, indirectness or inconsistency. Move up for a large effect.

## 3. Core GRADE certainty (per outcome, never per paper)
- **Start:** a body of randomized evidence starts **High**; observational evidence starts **Low**.
- **Downgrade** each domain by −1 (serious) or −2 (very serious):
  1. **Risk of bias:** randomization, blinding, missing data, selective reporting.
  2. **Inconsistency:** unexplained heterogeneity, effects in opposite directions.
  3. **Indirectness, mandatory for wearables.** Downgrade at least −1 when:
     - a healthy or young-adult wearable validation is applied to the subject's phenotype (SUBJECT_ACTIVE §1);
     - Gen 3 / OSSA 2.0 staging is applied to the unvalidated Gen 4 ring;
     - a trial in one body-size, severity or collapse-site phenotype is applied to a subject with a different one;
     - a pulse-oximetry study is used as a proxy for ring PPG.
  4. **Imprecision:** a wide CI, or a small n or few events.
  5. **Publication bias:** small-study effects, or industry-only evidence.
- **Upgrade** (observational evidence only, with no downgrades): a large effect, a dose–response gradient, or plausible confounding that would bias towards the null.
- **Wording:**

| Certainty | Phrase |
|---|---|
| High | "X reduces Y" |
| Moderate | "X probably reduces Y" |
| Low | "X may reduce Y" |
| Very low | "the evidence is very uncertain about the effect of X on Y" |

- Tag inline as `[GRADE:High|Moderate|Low|Very low]`. **Certainty is not recommendation strength:** write "AASM conditional recommendation, low-certainty evidence", never "AASM mandates".
- **Personal `[DATA:script]` figures** are observational, single-subject and unblinded, so they're **Low** at best. They drop to **Very low** in confounded windows (washout, adaptation, regime overlap) or below the sleep-phenotype-clinician references/analysis-protocol.md §5 power gates.

## 4. Unvalidated / non-diagnostic tags
Always tag these "Unvalidated / Non-Diagnostic":
- Oura Readiness and Sleep Score, Oura SpO2 and Breathing Regularity
- community indices (Glasgow Index)
- project heuristics (NED and flatness from `compute_ned_ifl.py`; the jet-lag mask rule)

## 5. RtV verdict schema (assigned by the agent after reading the excerpts)
| Verdict | Meaning | Action |
|---|---|---|
| Supported | The excerpt states the claim; every number appears verbatim, in context | Cite with GRADE / OCEBM |
| Contradicted | The source states otherwise | Remove the claim, or report the conflict with both sources |
| Not found | Nothing in the abstract or open full text supports it | Delete it, or label it "unverified mechanistic hypothesis (OCEBM Level 5)" |
| Out of scope | The source exists but studies another population, device or outcome | Drop it, or restate the claim for the population the source did study and re-verify that (the gate accepts only `Supported`) |

`verify-claim`'s `verdict_hint` only shows whether the numbers were found. The verdict itself is the agent's, after reading the excerpts. Numbers that appear only in a paywalled full text stay **Not found** until someone reads them.

## 6. Conflicting evidence
Put conflicting studies side by side, naming the moderators: population (clinical vs healthy), device generation and algorithm, reference standard (PSG scoring rules AASM 2007 vs 2012 / v3), epoch resolution (30 s vs 5 min API) and funding.
