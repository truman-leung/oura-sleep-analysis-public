# Claims-to-evidence ledger

Question type (OCEBM): <Diagnosis/Monitoring | Treatment benefit | Harms | Prognosis | Prevalence>
PICOT: P <population> · I <intervention/exposure> · C <comparator> · O <outcome> · T <time frame>
Primary query: `<exact PubMed query>` → `querytranslation`: `<…>` · hits n=<…>
Disconfirmation query: `<query targeting harms, null results or failure modes>` → hits n=<…>, relevant: <PMIDs or "none">
Retrieved: <date> · Cache: `.literature_cache/<pmid>.json`

| # | Claim (exact wording used in the report) | Verified ID (PMID / DOI / NCT) | Verified via | Study design & n | Peer review / COI / flags | Core GRADE (outcome) | OCEBM 2011 level (question) | Directness to phenotype | RtV verdict | Excerpt (≤ 25 words, verbatim) |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 |  | PMID: | efetch / esummary / crossref / ctgov |  | peer-reviewed · funding: · flags: none |  |  | direct / indirect (why) | Supported / Contradicted / Not found / Out of scope | "…" |

## Rules
- A row with no verified ID, a `RETRACTED` flag or the verdict **Not found** cannot support a sentence in the report. Delete the claim, or move it to "Unverified hypotheses (OCEBM 5)".
- Report conflicting rows together, each with its moderator (population, device or algorithm, reference standard, funding).
- Preprints and trade-press figures keep their watermark everywhere they're repeated.
- Never put PHI, dates of care, clinician names or raw Oura values in a query or in this ledger's query lines.

## Unverified hypotheses (OCEBM Level 5)
- <claim> — why it's plausible — what evidence would test it
