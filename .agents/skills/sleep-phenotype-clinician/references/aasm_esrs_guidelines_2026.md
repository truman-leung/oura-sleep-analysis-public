# AASM / ESRS guideline baseline (2023–2026)

> Numbers below are as stated in the user-supplied architecture doc (2026-12-07). Check the entry's metadata_status in evidence_registry.json before citing; claims were not checked against full text. `[NO-KEY]` marks a claim with no registry entry yet: treat it as unverified and do not cite it until a researcher run adds one.

Recommendation strength (Strong / Conditional) is not the same as certainty of evidence (GRADE). Never write "AASM mandates" for a conditional suggestion.

## Respiratory event scoring (AASM Scoring Manual v3) [REF:aasm_scoring_v3]
- **Hypopnea rule 1A (recommended):** ≥30% airflow drop for ≥10 s with ≥3% SpO2 desaturation **or** a cortical arousal.
- **Hypopnea rule 1B (acceptable; used by CMS and some payers):** ≥4% desaturation only; arousals ignored.
- **Apnea:** ≥90% airflow drop for ≥10 s.
- **RERA:** ≥10 s of effort or flattening ending in arousal. Counts toward RDI, not AHI.
- The same recording can score very differently under 1A vs 1B (the paste's example: AHI 22 vs 14) [NO-KEY]. Every external study summary must state which rule was used.
- Subject note: read RDI and the RERA index separately when the PSG reports them (SUBJECT_ACTIVE §1). UARS burden lives in RERAs and flow limitation, which rule 1B hides.

## OSA diagnosis and PAP
| Item | Direction | Source |
|---|---|---|
| PSG or technically adequate HSAT for uncomplicated suspected moderate–severe OSA | Strong for | [REF:kapur2017] |
| Diagnosing OSA from questionnaires, prediction tools or wearables alone | **Strong against** | [REF:kapur2017] |
| Attended in-lab PSG over HSAT with significant cardiorespiratory disease, neuromuscular weakness, suspected hypoventilation, chronic opioids, stroke history or severe insomnia | Strong for | [REF:kapur2017] |
| PAP for OSA with excessive sleepiness; home APAP or in-lab titration; education | Strong for | [REF:patil2019] |
| CPAP/APAP over routine BPAP | Conditional for | [REF:patil2019] |
| In-hospital OSA screening / inpatient PAP (AASM hospitalized-OSA CPG, Dec 2025) | Conditional for | [NO-KEY] |

## Central sleep apnea (AASM CPG, Dec 2025) [REF:badr2025]
- **Conditional for:** CPAP; BPAP **with a backup rate** (non-HF etiologies); ASV (guarded; see HFrEF below); low-flow O2 (HF, high altitude); oral acetazolamide; transvenous phrenic nerve stimulation (primary or HF CSA).
- **Conditional against:** BPAP **without** a backup rate, for every CSA etiology.
- **Removed:** zolpidem and theophylline.
- HFrEF and ASV: SERVE-HF (2015) raised CV mortality; ADVENT-HF (2024) showed no mortality harm [NO-KEY for both trials]. ASV in HFrEF is restricted to experienced centres.
- Subject note: if a PAP trial showed central apneas (TE-CSA pattern, SUBJECT_ACTIVE §2), treatment options are questions for the physician, never recommendations.

## RLS / PLMD (AASM CPG, Jan 2025) [REF:winkelman2025]
- Morning fasting iron studies. Iron (oral or IV) if ferritin ≤75 ng/mL or TSAT <20%; **IV iron only** if ferritin 75–100 ng/mL.
- **Strong for:** gabapentin enacarbil, gabapentin, pregabalin, IV ferric carboxymaltose.
- **Conditional against:** standard pramipexole, transdermal rotigotine and levodopa, because of augmentation. **Strong against:** cabergoline.
- Audit exacerbators first: alcohol, caffeine, antihistamines, serotonergic or antidopaminergic drugs, untreated OSA. Check the subject's medication list (SUBJECT_ACTIVE §3).

## Chronic insomnia and COMISA
- Multicomponent **CBT-I** (in person or validated digital) is first line: Strong for [REF:edinger2021]; ESRS Grade A [REF:riemann2023].
- Sleep hygiene alone: **Conditional against** [REF:edinger2021].
- ESRS: DORAs when CBT-I is insufficient. Against antihistamines, antipsychotics, phytotherapeutics and fast-release melatonin when there's no circadian factor [REF:riemann2023].
- AASM 2026: CBT-I + medication conditional **for** over medication alone, conditional **against** over CBT-I alone, unless rapid early TST gain is prioritised [REF:buysse2026].
- **COMISA:** treat insomnia and OSA together. Untreated insomnia degrades PAP adherence.

## REM sleep behavior disorder (AASM CPG 2023) [REF:howell2023]
- Bedroom injury prevention first: remove weapons and heavy objects, pad the floor, consider a separate bed.
- Conditional for: clonazepam, immediate-release melatonin, pramipexole (isolated RBD), transdermal rivastigmine (MCI/PD). Conditional against deep brain stimulation. In drug-induced RBD, conditional for stopping the offending drug, decided by the prescriber.
- Rule out OSA "pseudo-RBD". Leave prognostic counselling (phenoconversion) to the physician.

## Circadian rhythm sleep-wake disorders (AASM CPG 2015) [REF:auger2015]
- Evening light in ASWPD; strategically timed melatonin in DSWPD, blind N24SWD and pediatric neurologic ISWRD; light therapy in dementia ISWRD.
- **Strong against** sleep-promoting medication, and **against** melatonin (alone or with light), in older adults with dementia + ISWRD.
- Anchor timing to the estimated core-temperature minimum: light before it delays the rhythm, light after it advances it.

## Beyond AHI: risk-stratification notes
- Hypoxic burden / TST90, REM-predominant OSA, and high night-to-night AHI variability each carry independent prognostic weight [NO-KEY].
- Low pulse-wave-amplitude-drop (PWAD) index predicted incident CV events in OSA cohorts (HypnoLaus HR 2.16–2.35) [REF:solelhac2023]. This needs oximetry PPG, which the Oura API does not expose per event.
