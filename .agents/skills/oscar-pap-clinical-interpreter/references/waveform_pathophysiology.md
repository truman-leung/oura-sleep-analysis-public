# PAP waveform pathophysiology

> Numbers below are as stated in the user-supplied architecture doc (2026-12-07). Check the entry's metadata_status in evidence_registry.json before citing; claims were not checked against full text. `[NO-KEY]` marks a claim with no registry entry yet: treat it as unverified and do not cite it until a researcher run adds one.

## Machine AHI is a floor, not a verdict
- PAP-reported AHI underestimated polygraphy AHI (bias 3.6–5.6/h). Sensitivity for AHI ≥7/h was 12% at 3 months and 21% at 6 months; specificity 95–97% [REF:mansell2026].
- Machine flow REI underestimated manual flow scoring by 10.72 ± 8.43 events/h, worst with large leak ≥1.5% of the night [REF:ni_thomas2022]. Pooled imprecision is large [REF:cpap_event_meta2023].
- After leak correction, AHI_flow >10/h occurred in ~7% (19/273): mostly insufficient pressure, some central/CSR or COMISA. Oronasal masks did worse [REF:residual_events2026].
- So: audit leak before events, and never dismiss residual sleepiness because machine AHI <5.

## Leak patterns
- Flat low line: good seal.
- Square zero-to-max jumps: cushion seal break (position, worn cushion, over-tightened straps, wrong size).
- Gradual rise then abrupt drop: **mouth leak**, ending on arousal and mouth closure. Associated with fragmentation [REF:mouth_leak2025]. Mandibular-opening leak and reduced N3 [NO-KEY].
- **Mouth taping:** a selected-user benefit has been reported [REF:mouthtape_cpap2025]. But a review found asphyxiation warnings in 4/10 studies and excluded nasal pathology [REF:rhee2025_mouthtape]. Never suggest it without those caveats. Check nasal patency and any nasal-steroid use first (SUBJECT_ACTIVE §3).

## Inspiratory flow limitation (IFL)
- MESA (AHI <15): +2 SD flow-limited sleep time → OR 2.04 (95% CI 1.17–3.55) for ESS ≥11, robust to AHI and hypoxic-burden adjustment [REF:mesa_ifl].
- Visual IFL: flattening or scooping, with inspiratory duty-cycle prolongation [REF:ifl_noninvasive].
- Prolonged partial obstruction can raise CO2 without desaturations [NO-KEY].
- ResMed FL zones (sustained mean >0.3, P95 >0.5) are screening aids for discussion, not thresholds.

## Breath shape and site of collapse (hypothesis only)
**Caveat:** these cut-offs came from diagnostic-lab flow signals (pneumotach or nasal pressure) with endoscopy, not the CPAP blower's flow estimate under positive pressure. `compute_ned_ifl.py` applies them heuristically.
- NED <34.4% with a flat plateau → tongue-base pattern (100% sens, 92% spec). NED >34.4% scooping → palatal (median 45%) or lateral wall (median 50%). **NED ≥60.5% + abrupt discontinuities** → epiglottic pattern (AUC 0.96) [REF:genta2017].
- Early expiratory truncation (**palatal prolapse**) → isolated inspiratory palatal collapse, ~90% accuracy [REF:azarbarzin2018].
- Subject prior: if DISE findings exist (SUBJECT_ACTIVE §1), breath-shape output can be compared with them, never used to replace them.
- The Glasgow Index (open-source breath-shape score) is **unvalidated and non-diagnostic** [NO-KEY]. Use it for within-person trends only.

## EPR / expiratory relief trade-offs
- Pharyngeal area is smallest at end-expiration [REF:messineo2026]. EPR holds pressure lower through end-expiration.
- RCT: expiratory pressure alleviation on fixed CPAP raised residual events from 1.3 to 3.7/h, with no adherence gain [REF:grad_genta2026] (abstract-level summary).
- Counterpoints: a low arousal threshold may benefit from less expiratory effort; on APAP, low EPAP can trigger pressure escalation [NO-KEY].
- EPR or mask changes that coincide with other changes (for example a nasal-spray start) are confounded; report them as such (SUBJECT_ACTIVE §2).

## Treatment-emergent central apnea (TECSA)
- High loop gain plus pressure support can provoke centrals. Lowering inspiratory relative to expiratory pressure resolved most TECSA in one 2025 study [REF:tecsa_lower_ipap].
- Options per CSA CPG, as questions for the physician [REF:badr2025]. Warn against BPAP without a backup rate.

## Central events: junk vs signal
- **Sleep-wake junk:** centrals in the first 10–20 min, around mask-off, or after a sigh/arousal breath. Label as transitional.
- **Cardiogenic oscillations** on a flat apnea trace: 60% of central vs 0% of obstructive apneas [REF:ayappa1999]. Specific, not sensitive.
- Central hypopneas: smooth crescendo–decrescendo, no flattening or snore [REF:javaheri2023_hypopnea].
- **CPAP-CSR** is a cardiovascular biomarker [REF:mutombe2026_csr]; see the cycle-length (>68.9 s) [REF:saito2022_csr] and SD-CSB% markers in red_flag_escalation.md.

## The nocturnal HRV paradox
- Arousals can **raise** nocturnal HRV in OSA (SHHS: SDNNIDX +0.42 per arousal-index unit, p=0.002) [REF:shhs_hrv2020].
- Effective CPAP has **lowered** nocturnal RMSSD: night-rest rMSSD 39.68 → 30.41 ms (p < 0.05, n = 37; mean BMI 34) [REF:cpap_hrv2024]. The CPAP effect on autonomic markers was larger at night, in men and with hypertension in one cohort [REF:cpap_ans2023].
- So a falling Oura RMSSD **with** falling lowest HR and cleaner PAP data is not, by itself, deterioration. Read HRV jointly with lowest HR, never alone.
