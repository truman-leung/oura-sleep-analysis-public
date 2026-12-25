# Literature API query syntax → project scripts

All scripts are in `../scripts/` and run as `python3 .agents/skills/biomedical-evidence-verifier/scripts/<script>`. Every request goes through `_http.get`, which:
- allows HTTPS on port 443 only, ignores proxy environment variables, to four hosts: `eutils.ncbi.nlm.nih.gov`, `www.ebi.ac.uk`, `clinicaltrials.gov` and `api.crossref.org`
- spaces requests per host
- retries 429/5xx with backoff, honouring `Retry-After`

## `pubmed_rtv.py`: PubMed E-utilities, Europe PMC, Crossref
| Subcommand | Endpoint | Notes |
|---|---|---|
| `search --query '<q>' [--max 20] [--mindate 2020] [--maxdate Y] [--sort relevance\|pub_date]` | `esearch.fcgi` (json) → `esummary.fcgi` in batches of ≤500 | Prints `querytranslation`. Warns above 9,999 hits (slice by date). Raises on `ERROR` / `error` keys even when HTTP 200. |
| `search --source europepmc --query '<q>'` | Europe PMC `/search` | Raises on `errCode` with HTTP 200. `SRC:PPR` results are labelled **Non-Peer-Reviewed Preprint**. |
| `fetch --pmids a,b` | `efetch.fcgi` (xml) | Returns title, authors, journal, year, DOI, PMCID, a labelled abstract, `publication_types` and `flags`. Caches to `<repo>/.literature_cache/<pmid>.json`. |
| `fulltext --pmcid PMC… \| --pmid …` | Europe PMC `/{PMCID}/fullTextXML` (PMID → PMCID via `EXT_ID:<pmid> AND SRC:MED`) | Methods/Results/Discussion sections and tables. A 404 means no open-access copy. Merges into the cache file. |
| `verify-doi --doi … [--title --year --first-author]` | Crossref `/works/{doi}` | `match` when title similarity ≥ 0.85 and every given field agrees, otherwise `mismatch`; `not_found` on 404. Reports `update_to` (this record is a notice) and `updated_by` (this work was corrected or retracted); a retraction in either sets `usable_as_evidence: false`. |
| `verify-claim --claim '…' --cache .literature_cache/<pmid>.json` | offline | BM25 top excerpts plus a verbatim number check. `verdict_hint` is advisory. |

**Retraction flags** (from efetch): see the table below. Records flagged `RETRACTED` get `usable_as_evidence: false`, and the citation gate blocks them.

| Source | Value | Flag |
|---|---|---|
| `PublicationType` | `Retracted Publication` | `RETRACTED` |
| `PublicationType` | `Expression of Concern` | `EXPRESSION_OF_CONCERN` |
| `PublicationType` | `Published Erratum` | `ERRATUM_NOTICE` |
| `PublicationType` | `Retraction of Publication` | `RETRACTION_NOTICE` (the notice itself) |
| `CommentsCorrections` | `RetractionIn` | `RETRACTED` |
| `CommentsCorrections` | `ExpressionOfConcernIn` | `EXPRESSION_OF_CONCERN` |
| `CommentsCorrections` | `ErratumIn` | `HAS_ERRATUM` |

To search for retracted papers, use `"retracted publication"[pt]`. Never use the notice type as a stand-in for the retracted paper.

**PubMed field tags:**
- `[MeSH]` / `[mh]`, `[majr]`, `[tiab]`, `[ti]`, `[au]`, `[ta]`
- `[dp]`: `2021:2026[dp]`
- `[pt]`: `systematic review[pt]`, `meta-analysis[pt]`, `randomized controlled trial[pt]`, `practice guideline[pt]`
- `[la]`

Booleans are uppercase; group with parentheses.

**Europe PMC syntax:** `OPEN_ACCESS:Y`, `SRC:PPR`, `SRC:MED`, `EXT_ID:<pmid> AND SRC:MED`, `PUB_YEAR:[2021 TO 2026]`.

**Rate limits:** 0.35 s between E-utilities calls; 0.12 s with `NCBI_API_KEY`. The `tool=sleep-evidence-verifier` parameter is always sent. `email` is sent only when `NCBI_EMAIL` is set; the Crossref `mailto` only when `CROSSREF_MAILTO` is set. Neither is defaulted or shared with the other service.

## ClinicalTrials.gov API v2 → `query_ctgov.py`
- `--term "<q>" [--status RECRUITING,COMPLETED] [--page-size 10] [--max-pages 3]`, or `--nct NCT05219591`.
- Endpoint: `/api/v2/studies`. Parameters:
  - `query.term`, `query.cond`, `query.intr` (only `query.term` is wired in the script)
  - `filter.overallStatus`, `pageSize`
  - `pageToken`, taken from the previous response's `nextPageToken`
- Output per study: NCT ID, phase, enrollment, primary outcomes, whether results are posted, linked PMIDs.

## Registry check → `verify_registry.py [--write]`
- Checks each `evidence_registry.json` entry, in this order: PMID, then PMCID, then DOI, then NCT, then title search (similarity ≥ 0.85). Retraction flags come from efetch, so `CommentsCorrections` links count.
- Writes `metadata_status` (`verified-<source>` or `unverified-<reason>`). This confirms the paper exists, not that the claimed numbers are right.

## PHI egress guard (`_http.guard`)
Free-text queries, dates, sort and status values are **refused** (exit 2), never silently stripped, when they contain:
- email addresses or phone numbers
- full dates in any common form (`2020-03-07`, `2020/03/07`, `07.03.2020`, `20200307`, `7 March 2020`). Years, year ranges (`2015:2020[dp]`) and "May 2020" are fine, and so are value lists (`3/6/12 months`, `AHI 5/15/30`)
- numbers with 9 or more digits (serials, MRNs, IDs), or UUIDs
- file paths (`~/`, `/Users/`, `/home/`, `/Volumes/`, `../`, `C:\`) or data file names (`x.csv`, `x.edf`)
- the words SRN, MRN or DOB, or a serial number
- first-person words (`my`, `me`, `I`, `I'm`, `mine`), in any case. Roman numerals after type, class, phase, stage and similar words are allowed ("type I error")
- any term, whatever its case, hyphens or underscores, in the comma-separated `LIT_DENYLIST` env var or in `.oura/lit_denylist.txt` (written by `scripts/load_clinical.py --write-denylist`; clinician and place names)

Rewrite the question as abstract PICO: "adults with sleep-disordered breathing; mandibular advancement vs none; HRV or sleep efficiency". The literature scripts never open patient files.
