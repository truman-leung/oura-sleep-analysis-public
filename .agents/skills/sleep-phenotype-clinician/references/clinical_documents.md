# Clinical documents: how to use `sleep_clinical_compilation.json`

Facts and boundaries live in SUBJECT_ACTIVE §1 (summary) and context/clinical_history.md §1, §8 (detail). This page is the procedure.

## Load
```python
import sys; sys.path.insert(0, "scripts")
from load_clinical import load, doc, pap_daily, flags, meds
flags()                       # read cross_document_flags before any synthesis
doc("<doc_id>")                # one document; ids are listed in context/clinical_history.md §8
pap_daily()                   # ResMed report daily series; CPAP dates + oura_wake_date
```

## Rules
1. **One document, one date per metric.** Write "<Mon DD, YYYY> PSG: RDI x, AHI y" with `[DOC:<doc_id>]`. Never average or blend across studies.
2. **RDI ≠ AHI.** Check each document's label: a later sheet may quote an earlier study's RDI under an "AHI" heading (see `cross_document_flags`).
3. **Scoring vintage.** Note which AASM rules each PSG used. Comparisons with AASM v3 (rule 1A) thresholds must say so.
4. **REM latency** may be measured from sleep onset rather than lights-off; check and convert before comparing.
5. **Traces vs tables.** Stage totals come from `sleep_architecture`. Digitized traces give only timing, position and clusters; read their limits in the compilation before using them.
6. **Missing raw data.** Where a PSG has no hypnogram or a PAP report holds only daily aggregates, ask for, or use, the OSCAR/EDF data (oscar-pap-clinical-interpreter) for central-apnea phenotype, settings and timing.
7. **Medications.** Documents can list different regimens (flag `medication_discrepancy_*`). Confirm the current regimen and dose timing with the user before any medication-dependent inference (REM latency, REM %, N3, arousals, bruxism).
8. **Treatment-planning questions** are tied to the DISE jaw-thrust response by site (SUBJECT_ACTIVE §1). Use it for realistic oral-appliance expectations, surgical odds by collapse pattern (e.g. UPPP with concentric collapse), the MMA rationale and HGNS eligibility, all as questions for the subject's treating clinicians (named in context/clinical_history.md §1).

## Output shape
Three labelled parts:
1. **Documented clinical facts:** `[DOC:...]` + date.
2. **Physiological / clinical hypotheses:** cited to guidelines or literature, with `[GRADE:...]`.
3. **Follow-up questions and consult prep:** for the treating clinicians, or OSCAR/Oura review.

The auditor's clinical contract maps onto these parts: facts go in Data Integrity, hypotheses in Clinical Synthesis, questions in the Clinician Discussion Agenda.
