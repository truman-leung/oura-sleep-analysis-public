# Sleep base rates and diagnostic likelihood ratios

> Numbers below are as stated in the user-supplied architecture doc (2026-12-07); check `metadata_status` in `biomedical-evidence-verifier/references/evidence_registry.json` before citing.

Rules
- Never invent a prior or an LR. A cell with no source says **needs retrieval via biomedical-evidence-verifier**.
- LR+ = sens / (1 − spec). LR− = (1 − sens) / spec. Show the arithmetic.
- LRs come from the study's population and reference standard. If that differs from the person (healthy cohort vs. UARS, PSG vs. CPAP flow), say so and treat the LR as indirect.
- Findings from one device or one signal are correlated: give them the same `--groups` value in `bayesian_updater.py`.

## Derived likelihood ratios

| Finding → target | Sens | Spec | LR+ | LR− | Source | Caveat |
|---|---|---|---|---|---|---|
| Cardiogenic oscillations on flat-flow apnea → central (vs obstructive) apnea | 60% | 100% | undefined (spec 100%; treat as very large, not infinite) | 0.40/1.00 = **0.40** | [REF:ayappa1999] | N=52, 1999 CPAP flow; absence does not rule out a central apnea |
| NED < 34.4% (flat plateau) → tongue-base collapse | 100% | 92% | 1.00/0.08 = **12.5** | 0/0.92 = **0** (treat as "very small", n=31) | [REF:genta2017] | Diagnostic lab flow + endoscopy, N=31; CPAP blower flow is not validated |
| NED ≥ 60.5% → epiglottic collapse | — | — | needs retrieval (only AUC 0.96 stated) | needs retrieval | [REF:genta2017] | An AUC is not an LR |
| Expiratory truncation → isolated palatal collapse | — | — | needs retrieval (~90% accuracy stated) | needs retrieval | [REF:azarbarzin2018] | Accuracy depends on prevalence; it is not an LR |
| Device AHI ≥ 7/h → inadequately controlled OSA (vs polygraphy) | 12% (3 mo) – 21% (6 mo) | 95–97% | 0.12/0.05 = 2.4 … 0.21/0.03 = 7.0 → **~2.4–7** | 0.88/0.95 = 0.93 … 0.79/0.97 = 0.81 → **~0.81–0.93** | [REF:mansell2026] | Löwenstein devices; a "low device AHI" barely lowers the probability of residual disease |
| Oura "asleep" epoch → PSG sleep | 94.4–94.5% | wake spec 73.0–74.6% | 0.945/0.27 ≈ **3.5** (0.944/0.270 = 3.50; 0.945/0.254 = 3.72) | 0.055/0.73 ≈ **0.075** | [REF:svensson2024] | Epoch-level, healthy-leaning cohort (N=96), Gen3 OSSA 2.0; clinical cohorts worse [REF:clinical_cohort_oura] |
| Oura 4-stage label → PSG stage | — | — | not derivable (53.18% 4-stage accuracy; REM +31.56 min) | — | [REF:clinical_cohort_oura] | Use stages only as Tier 2/3 relative trends |
| CPAP-detected CSR → serious cardiac event | — | — | needs retrieval (aOR 5.74 stated; an OR is not an LR) | — | [REF:mutombe2026_csr] | Escalation flag, not an LR input |
| CSR cycle length > 68.9 s → HF-related CSR | — | — | needs retrieval (AUC 0.954 only) | — | [REF:saito2022_csr] | Registry metadata unverified |
| Flow-limited sleep time +2 SD → ESS ≥ 11 | — | — | not an LR (OR 2.04) | — | [REF:mesa_ifl] | Association in MESA, AHI < 15 |
| Questionnaires / wearables alone → OSA diagnosis | — | — | not applicable | — | [REF:kapur2017] | Guideline: never diagnostic |

## Base rates (priors)
No population prevalence figures appear in the source document. Every prior **needs retrieval via biomedical-evidence-verifier**: a de-identified PICO query for the prevalence in a matching population (age band, sex, BMI band, clinic vs community). Record the retrieved PMID with the prior. If none is found, run `bayesian_updater.py` with a stated range of priors (sensitivity analysis) rather than one point.

## This subject
The subject's priors are not population base rates. Their phenotype, confirmed by PSG and DISE, is in `SUBJECT_ACTIVE.md` §1, regimes in §2 and confounders in §3. Read them there and treat them as conditioning facts, not as hypotheses to re-test. Do not restate them in outputs beyond pointing to the file.
