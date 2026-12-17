# Citation token grammar and evidence bundle (read by `verify_citation_schema.py`)

## Tokens
Put tokens in square brackets in the same sentence as the claim. Several can share one bracket, separated by `;`, e.g. `[PMID:38382312; REF:svensson2024]`.

| Token | Meaning | Resolves when |
|---|---|---|
| `[PMID:n]` | PubMed record | present in a session evidence bundle (`--evidence`) with `verified_via`, or in the registry with a `verified-*` `metadata_status` (matched by pmid) |
| `[DOI:x]` | DOI | same; Crossref `verdict` must not be `not_found` or `mismatch` |
| `[NCTnnnnnnnn]` | ClinicalTrials.gov ID (no colon) | same, matched by `nct` |
| `[REF:<key>]` | curated registry entry (`evidence_registry.json`) | the key exists **and** `metadata_status` starts with `verified`; otherwise a hard error |
| `[DATA:script]` | figure computed from the user's own data | the script name is non-empty (name the script that produced it) |
| `[GRADE:High\|Moderate\|Low\|Very low]` | certainty tag | required on every externally cited sentence in the Clinical Synthesis section |
| `[CEBM:1-5]` | OCEBM level | optional, recommended |

## Other checks the script runs
- **Uncited numbers:** any sentence with a number and a unit (%, ms, bpm, /h, events/h, cmH2O, L/min, mmHg, ng/mL, min, s, °C), or with an OR/HR/RR/AUC/CCC/ICC/κ/MD/MAPE value, `p <`, or `95% CI`, must carry a citation token. Headings are ignored.
- **Sections in order:**
  - `--contract clinical` (default): Urgent Safety, Data Integrity, Clinical Synthesis, Evidence Gaps, Clinician Discussion. Urgent Safety is required only with `--red-flag`, and then it must come first.
  - `--contract agents`: sleep-phenotype-clinician references/analysis-protocol.md §6 sections (Data Audit, Key Findings, Confounder, Trial Status).
- **Red-flag terms:** if the draft mentions red-flag terms (Cheyne-Stokes, cycle length, drowsy driving, SpO2 < 88/90, dream enactment, syncope, chest pain, heart failure) without an Urgent section, the script warns.
- **Directive and diagnostic language:** see fda_cds_framing_rules.md.
- **Exit status:** 0 = pass (warnings allowed), 1 = hard errors. The output is JSON.

## Evidence bundle JSON (from biomedical-evidence-verifier)
The bundle is a list, or `{"records": [...]}`, of records shaped like this:
```json
{
 "citation_id": "PMID:38382312",
 "verified_via": "pubmed-esummary",
 "study_design": "Prospective Cohort",
 "population": "N=96 adults, mostly healthy; Gen3 ring",
 "reference_standard": "attended PSG",
 "quantitative_results": "sleep sensitivity 94.4-94.5%; wake specificity 73.0-74.6%",
 "conflicts_and_limitations": "industry co-authors; healthy-leaning cohort",
 "counter_evidence_check": "PMID:... (clinical cohort, REM +31.56 min)"
}
```
The checker reads only `citation_id`, `verified_via`, `found` and `verdict`. The other fields are for human and Guardian review, and Gate 1's fidelity checks (direction, magnitude, population transferability).
