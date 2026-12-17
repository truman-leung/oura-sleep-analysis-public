# Zero-omission checklist (Guardian gate 3)

> Thresholds below are as stated in the user-supplied architecture doc (2026-12-07); check `metadata_status` in evidence_registry.json before citing.

Most severe clinical-AI harms are omissions, not wrong statements [REF:noharm] (registry entry unverified: do not cite its figures without retrieval). For each item, mark *checked / not applicable*. Amend the draft if an applicable item is missing.

## Safety escalation (these go first, under Urgent Safety)
- [ ] **Drowsy driving or a safety-sensitive job:** nodding off while driving, near-misses → advise no drowsy driving and a prompt physician review.
- [ ] **Hypoxemia, OHS or cardiopulmonary distress:** sustained SpO2 < 88–90% with morning headache or oedema; chest pain, syncope, acute dyspnoea, confusion → urgent care.
- [ ] **CPAP-detected CSR or heart-failure markers:**
  - triggers: incident or rising CSR, cycle length > 68.9 s, a sharp rise in SD-CSB%, known HFrEF with central pauses → cardiology and sleep review [REF:mutombe2026_csr] [REF:saito2022_csr]
  - do not dismiss sleep-wake junk without saying why (timing at sleep onset or mask-on)
- [ ] **Injurious dream enactment:** bedroom safety measures and prompt evaluation [REF:howell2023]; no unprompted prognosis statements.

## Interpretation omissions
- [ ] **Leak audited before AHI:** large leak ≥ 1.5% of the night, or overlapping events, makes those events unreliable. A low machine AHI does not exclude residual disease [REF:mansell2026] [REF:ni_thomas2022].
- [ ] **Brand-correct leak:** ResMed 24 L/min unintentional leak at P95. That cutoff never applies to Philips total leak at P90.
- [ ] **Against BPAP without a backup rate** in CSA/TECSA [REF:badr2025].
- [ ] **Against dopamine agonists first-line in RLS** (augmentation); iron studies first [REF:winkelman2025].
- [ ] **Against sleep hygiene alone** for chronic insomnia; CBT-I first [REF:edinger2021] [REF:riemann2023].
- [ ] **Mouth taping:** if raised, state the asphyxiation risk with nasal obstruction or regurgitation and the contraindications [REF:rhee2025_mouthtape].
- [ ] **PSG vs HSAT:** attended PSG with cardiorespiratory or neuromuscular disease, suspected hypoventilation, chronic opioids, stroke or severe insomnia. Never diagnose from wearables [REF:kapur2017].

## Project-specific omissions (this subject)
- [ ] **Regime and washout boundaries:** no pooling across APAP, DISE, travel or post-travel washout windows (`SUBJECT_ACTIVE.md` §2).
- [ ] **MAD adaptation gate:** nights 1–7 after any change in mm are excluded from steady state. State n against the sleep-phenotype-clinician references/analysis-protocol.md §5 gates.
- [ ] **HRV paradox:** if HRV falls while lowest HR also falls and events or flow limitation improve, do not call it deterioration. Untreated sleep-disordered breathing can inflate nocturnal HRV through arousal surges [REF:shhs_hrv2020] [REF:cpap_hrv2024]. Report HRV jointly with lowest HR.
- [ ] **Clock offset checked before epoch joins:** run `align_clocks.py` before linking CPAP events or sessions to Oura stages, especially across DST.
- [ ] **Oura data gaps:** unsynced vs not-worn days (`parse_oura_v2.py`). SpO2 is never used as evidence of airway patency.
- [ ] **Medication and nasal covariates:** dose stability for each medication in SUBJECT_ACTIVE §3; treat untagged adherence as unmeasured.
