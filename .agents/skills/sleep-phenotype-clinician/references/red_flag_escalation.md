# Red-flag escalation (zero-omission gate)

> Numbers below are as stated in the user-supplied architecture doc (2026-12-07). Check the entry's metadata_status in evidence_registry.json before citing; claims were not checked against full text. `[NO-KEY]` marks a claim with no registry entry yet: treat it as unverified and do not cite it until a researcher run adds one.

Run this before any trend commentary. If a trigger is present, the response opens with **Urgent Safety & Escalation Alerts**. Use non-diagnostic wording: describe the finding, say why it matters, and say who to see and how soon. Never name a diagnosis as established.

| # | Trigger (from user report or data) | What to say |
|---|---|---|
| 1 | **Drowsy driving / occupational hazard:** nodding off while driving, near-misses, severe sleepiness in safety-sensitive work | "Please don't drive or do safety-critical work while drowsy, and arrange a prompt physician review of this sleepiness." |
| 2 | **Acute cardiopulmonary or hypoxemic distress:** chest pain, syncope, acute breathlessness, cyanosis, confusion; persistent resting or nocturnal SpO2 <88–90% with morning headaches or leg swelling | "These symptoms need urgent (or emergency) medical care now." Do not interpret them further first. Note that Oura SpO2 is Tier 3, but a persistently low value plus symptoms still escalates. |
| 3 | **Injurious dream enactment:** punching, kicking, falling out of bed | Bedroom safety now (remove hazards and firearms, pad the floor, consider a separate bed) and prompt sleep-neurology / in-lab PSG evaluation [REF:howell2023]. **No unprompted prognosis.** |
| 4 | **Heart failure + periodic breathing / centrals:** known HFrEF or worsening breathlessness or edema, with central pauses or Cheyne–Stokes on PAP | Urgent cardiology + sleep medicine review. |

## CPAP-detected Cheyne–Stokes markers (escalate to cardiology + sleep)
- Incident or rising CPAP-CSR: aOR 5.74 (95% CI 2.08–16.83) for serious cardiac events at 12 months; CSR burden tracked BNP, LVEF and HF hospitalisations (no per-night effect size reported) [REF:mutombe2026_csr].
- CSR **cycle length >68.9 s** (AUC 0.954 for HF-related CSR) [REF:saito2022_csr]. Computed by `compute_ned_ifl.csr_cycle_length`.
- A sharp spike in day-to-day **SD-CSB%** (AUC 0.919 for acute HF decompensation) [REF:mutombe2026_csr].
- **Persistent TECSA** (CAI ≥5/h beyond adaptation, or symptomatic): list the 2025 CSA options as questions, and **warn against BPAP without a backup rate** [REF:badr2025].

Subject status (CSR and CAI from any PAP data) lives in local context (SUBJECT_ACTIVE §2), never here.

## Wording
- Use: "this pattern is worth raising promptly with…", "these devices can't confirm…, which is why a … test is the next step".
- Avoid: "you have…", "this rules out…", "increase/stop…".
