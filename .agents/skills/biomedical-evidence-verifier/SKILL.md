---
name: biomedical-evidence-verifier
description: Use when a sleep, wearable, airway or drug claim needs a verified primary citation not in a skill's references, a Tier 5 Oura anomaly persists after triage, or a clinical report needs the citation gate (PubMed, Europe PMC, Crossref, GRADE, retractions). Do not use for Oura statistics, clinical interpretation, or any query with personal data.
license: Apache-2.0
compatibility: Python 3.12+ stdlib only. Network access limited to HTTPS on eutils.ncbi.nlm.nih.gov, www.ebi.ac.uk, clinicaltrials.gov and api.crossref.org. Optional env NCBI_API_KEY, NCBI_EMAIL, CROSSREF_MAILTO (never defaulted).
metadata:
  version: "1.0.0"
  evidence_vintage: "2026-12"
  network: "allowlist-4-hosts"
  invocation: "explicit-only"
allowed-tools: Bash(python3:*) Read Write
---

# Biomedical Evidence Verifier

## Guardrails (read first)
1. **Epistemic firewall on egress.** Send only abstract PICOT queries. Never put personal Oura JSON, clinical-document contents, dates, clinician or place names, device serials or first-person history into a query. `_http.guard` **refuses** such queries (exit 2) instead of stripping them: rewrite the query and retry. Don't open `.oura_cache/`, `sleep_clinical_compilation.json`, OSCAR exports, `SUBJECT_ACTIVE.md` or `context/` while working in this skill.
2. **Zero unverified citations.** A PMID, DOI or NCT can appear in a report only if this session resolved it (`fetch` / `search` / `verify-doi` / `query_ctgov.py`) or it is a `verified-*` registry entry. Never cite from memory, from a paste or from a summary.
3. **Retractions disqualify.** `RETRACTED` (a `Retracted Publication` publication type, or `RetractionIn`) means `usable_as_evidence: false`: don't cite it. An `EXPRESSION_OF_CONCERN` or erratum gets disclosed in the same sentence as the claim.
4. **Numbers come from text you read.** A figure is cited only after `verify-claim` shows it verbatim in the abstract or open full text, and you have read the excerpt and assigned the RtV verdict yourself. Paywalled numbers stay **Not found**.
5. **Explicit invocation only.** Codex: `agents/openai.yaml` sets `allow_implicit_invocation: false`. Claude: run only when routed here by AGENTS.md or another skill, or when the user asks.

## Step 1: PICOT and the paired disconfirmation query
- State the OCEBM question type: Diagnosis/Monitoring, Treatment benefit, Harms, Prognosis or Prevalence.
- Write P, I, C, O and T in de-identified terms (`references/mesh_sleep_vocabulary.md`).
- Build **two** queries:
  1. a neutral primary query
  2. a disconfirmation query aimed at harms, null results, non-response or failure modes. For example: `... AND (non-responder OR "treatment failure" OR worsening OR adverse)`.

## Step 2: Retrieve and screen (run in sequence)
```bash
V=.agents/skills/biomedical-evidence-verifier/scripts
python3 $V/pubmed_rtv.py search --query '"mandibular advancement"[tiab] AND "drug-induced sleep endoscopy"[tiab]' --max 20 --mindate 2015
python3 $V/pubmed_rtv.py search --source europepmc --query '"mandibular advancement" AND "concentric collapse"'
python3 $V/pubmed_rtv.py fetch --pmids 31482830,39965144          # abstracts, pub types, retraction flags; caches
python3 $V/pubmed_rtv.py fulltext --pmid 31482830                 # open-access Methods/Results/tables when the abstract lacks strata
python3 $V/pubmed_rtv.py verify-doi --doi 10.1093/sleepadvances/zpag006 --year 2026
python3 $V/query_ctgov.py --term "oura ring validation polysomnography" --status RECRUITING,COMPLETED
```
- Read `querytranslation`: PubMed may have remapped the terms. Above 9,999 hits, narrow the query or slice by date.
- Order: guidelines and systematic reviews → RCTs and blinded validations → cohorts → mechanism. Watermark preprints and trade press (`references/evidence-grading-rubric.md` §1).
- Syntax and hazards are in `references/api_query_syntax.md`. Re-check the curated registry with `verify_registry.py --write`.
- **Look up the curated registry with `query_registry.py`; never read `references/evidence_registry.json` raw.** `python3 $V/query_registry.py --search "ring"` (key, title, citation, claims), `--key dial2025,khan2025` (exact), `--key dial2025 --json` (full record), `--list` (key, year, metadata and claim status). Offline, stdlib only.

## Step 3: Retrieve-Then-Verify each claim
```bash
python3 $V/pubmed_rtv.py verify-claim --claim "69% MAD non-response with complete concentric collapse" --cache .literature_cache/31482830.json
```
Read the excerpts. Assign **Supported / Contradicted / Not found / Out of scope** (rubric §5):
- Not found: delete the claim, or move it to "Unverified hypotheses (OCEBM 5)".
- Contradicted: report both sources and the moderator.

## Step 4: Appraise per outcome
- **Core GRADE certainty**, with the wearable indirectness downgrade (rubric §3), worded "reduces / probably reduces / may reduce / very uncertain".
- **OCEBM 2011 (v2.1) Level N** for the stated question type.
- Disclose conflicts of interest and funding, especially vendor-funded validations.

## Step 5: Ledger, bundle and citation gate
1. Fill `assets/evidence-ledger-template.md`, one row per claim, including the disconfirmation query and what it found.
2. Save the session bundle as `reports/evidence/<date>-<topic>.json` = `{"records": [...]}`.
   - Each record needs `citation_id`, `verified_via`, `flags`, `usable_as_evidence`, `study_design`, `population`, `quantitative_results` (only verbatim-verified values), `conflicts_and_limitations`, `counter_evidence_check` and `rtv_verdict`.
3. Gate every clinical draft before delivery (offline):
   ```bash
   python3 $V/verify_citation_schema.py --draft draft.md --evidence reports/evidence/<bundle>.json [--red-flag] [--contract clinical|agents]
   ```
   Fix every error and re-run until `"pass": true`. Token grammar is in `references/citation_token_format.md`. Omission and framing checks are in `references/noharm_omission_checklist.md` and `references/fda_cds_framing_rules.md`.
4. Hand back to **sleep-phenotype-clinician** the bundle path and the ledger, not prose.

## Common mistakes
| Mistake | Instead |
|---|---|
| Citing a PMID from memory or from a pasted doc | `fetch` it; check the title, the flags and the numbers |
| "The study found 77.2%" from a company press release | Watermark it "company / trade-press reported, pending peer review", Tier D |
| One query, positive framing only | Always pair it with a disconfirmation query and report what came back |
| Healthy-cohort ring validation applied straight to UARS | Downgrade at least −1 for indirectness and say why |
| Searching `"Retraction of Publication"[pt]` to find retracted papers | That's the notice. Screen the paper's own `Retracted Publication` type and `RetractionIn` links |
| Query "my CPAP centrals since March" | Refused. Write "treatment-emergent central apnea on auto-CPAP, time course" |
