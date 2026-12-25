# Citation token grammar and evidence bundle (read by `verify_citation_schema.py`)

## Tokens
Put tokens in square brackets in the same sentence as the claim. Several can share one bracket, separated by `;`, e.g. `[PMID:38382312; REF:svensson2024]` or `[PMID:38382312; GRADE:Low]`. Every part must be a token from this table: any other text in a citation bracket is an error.

| Token | Meaning | Resolves when |
|---|---|---|
| `[PMID:n]` | PubMed record | present in a session evidence bundle (`--evidence`) with `verified_via` and `rtv_verdict: "Supported"`, or in the registry with a `verified-*` `metadata_status` (matched by pmid) |
| `[DOI:x]` | DOI | same; Crossref `verdict` must not be `not_found` or `mismatch` |
| `[NCTnnnnnnnn]` | ClinicalTrials.gov ID (no colon) | same, matched by `nct` |
| `[REF:<key>]` | curated registry entry (`evidence_registry.json`) | the key exists **and** `metadata_status` starts with `verified`; otherwise a hard error. The entry's `claim_status` counts too (below) |
| `[DATA:script]` | figure computed from the user's own data | every word names a script in `scripts/` or a skill's `scripts/` (folder and `.py` optional; separate several with a comma) |
| `[GRADE:High\|Moderate\|Low\|Very low]` | certainty tag | required on every externally cited sentence, in any section (`--contract clinical`) |
| `[CEBM:1-5]` | OCEBM level | optional, recommended |

## Other checks the script runs
- **Uncited numbers:** each of these must carry a citation token in its own sentence. Headings are ignored.
  - a number with a unit, spelled out or not: %, percent, ms, s, min, h, bpm, beats per minute, /h, events/h, cmH2O, L/min, mmHg, ng/mL, mm, mg, SD, kcal, °C ("12-min", "thirty percent")
  - a value for AHI, RDI, ODI, ESS, ISI, SpO2, OR, HR, RR, aOR, aHR, AUC, CCC, ICC, κ, MD, MAPE, a hazard or odds ratio, or Cohen's d ("AHI fell to 14", "OR of 2.1")
  - `z`, `r`, `n`, `d`, `g`, `t`, `β`, `ρ`, `τ`, `χ²` or `R²` with a comparison sign, a p-value, or `95% CI`
  - A sentence ends at a citation followed by a full stop, whatever comes next.
- **Registry claims (`claim_status`):** `contradicted` is a hard error. Anything not starting with `supported` is unchecked: no number may stand in its sentence, not even your own `[DATA:]` figure (use a separate sentence), and the sentence must say so ("unverified", "not checked", "indirect") or carry `[GRADE:Low]` / `[GRADE:Very low]`.
- **Sections in order:**
  - `--contract clinical` (default): Urgent Safety, Data Integrity, Clinical Synthesis, Evidence Gaps, Clinician Discussion. Urgent Safety is required only with `--red-flag`, and then it must come first.
  - `--contract agents`: sleep-phenotype-clinician references/analysis-protocol.md §6 sections (Data Audit, Key Findings, Confounder, Trial Status).
- **Red-flag terms:** if the draft mentions red-flag terms (Cheyne-Stokes, cycle length, drowsy driving, SpO2 < 88/90, dream enactment, syncope, chest pain, heart failure) without an Urgent section, the script warns.
- **Directive and diagnostic language:** see fda_cds_framing_rules.md.
- **Exit status:** 0 = pass (warnings allowed), 1 = hard errors. The output is JSON.

## Evidence bundle JSON (from biomedical-evidence-verifier)
The bundle is a list, `{"records": [...]}` or one bare record, shaped like this:
```json
{
 "citation_id": "PMID:38382312",
 "verified_via": "pubmed-esummary",
 "study_design": "Prospective Cohort",
 "population": "N=96 adults, mostly healthy; Gen3 ring",
 "reference_standard": "attended PSG",
 "quantitative_results": "sleep sensitivity 94.4-94.5%; wake specificity 73.0-74.6%",
 "conflicts_and_limitations": "industry co-authors; healthy-leaning cohort",
 "counter_evidence_check": "PMID:... (clinical cohort, REM +31.56 min)",
 "flags": [],
 "rtv_verdict": "Supported"
}
```
The checker reads only `citation_id`, `verified_via`, `rtv_verdict`, `found`, `verdict`, `flags`, `usable_as_evidence` and Crossref `update_to` / `updated_by`. The other fields are for human and Guardian review, and Gate 1's fidelity checks (direction, magnitude, population transferability).
