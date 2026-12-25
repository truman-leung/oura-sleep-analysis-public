"""Check that each curated registry entry points at a real publication (metadata only).

    python3 .agents/skills/biomedical-evidence-verifier/scripts/verify_registry.py [--write]

Reads only the curated evidence registry (no patient data). For each entry, by priority:
PMID -> PubMed efetch; PMCID -> Europe PMC; DOI -> Crossref; NCT -> ClinicalTrials.gov;
title -> PubMed title search (accepted only if title similarity >= 0.85).
Sets metadata_status to verified-<source> or unverified-<reason>, and records the retrieved
title/journal/year. This verifies that the paper EXISTS as cited, not that its numbers match
the claims (claim_status stays "not checked against full text").
"""
from __future__ import annotations

import argparse
import json
import sys
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pubmed_rtv  # noqa: E402
import query_ctgov  # noqa: E402
from _http import get, guard  # noqa: E402

REGISTRY = Path(__file__).resolve().parents[1] / "references" / "evidence_registry.json"


def _sim(a: str, b: str) -> float:
    n = lambda s: " ".join("".join(c for c in (s or "").lower() if c.isalnum() or c == " ").split())  # noqa: E731
    return SequenceMatcher(None, n(a), n(b)).ratio()


def _pubmed_flags(pmid) -> list[str]:
    """Publication-type and CommentsCorrections flags (retraction, expression of concern, erratum) from efetch."""
    return pubmed_rtv.fetch([str(pmid)], cache=False)[0].get("flags", []) if pmid else []


def check(e: dict) -> dict:
    found: dict = {}
    if e.get("pmid"):
        r = pubmed_rtv.fetch([str(e["pmid"])], cache=False)[0]   # efetch: esummary lacks CommentsCorrections links
        if r.get("found", True):
            found = {"source": "pubmed", "title": r["title"], "journal": r["journal"], "year": r["year"],
                     "doi": r.get("doi"), "flags": r.get("flags", [])}
    elif e.get("pmcid"):
        body = get(pubmed_rtv.EPMC + "search", {"query": guard(f"PMCID:{pubmed_rtv._pmcid(e['pmcid'])}"), "format": "json",
                                                "resultType": "core", "pageSize": 1}).json()
        res = (body.get("resultList") or {}).get("result") or []
        if res:
            r = res[0]
            found = {"source": "europepmc", "title": r.get("title"), "journal": (r.get("journalInfo") or {}).get("journal", {}).get("title"),
                     "year": r.get("pubYear"), "pmid": r.get("pmid"), "doi": r.get("doi"),
                     "flags": _pubmed_flags(r.get("pmid"))}
    elif e.get("doi"):
        r = pubmed_rtv.verify_doi(e["doi"])
        if r["verdict"] != "not_found":
            found = {"source": "crossref", **r["crossref"], "flags": r["flags"]}
    elif e.get("nct"):
        r = query_ctgov.study(e["nct"])
        if r.get("found"):
            found = {"source": "clinicaltrials.gov", "title": r["title"], "status": r["status"]}
    elif e.get("title"):
        term = e["title"] + "[ti]"
        if e.get("year"):
            term += f" AND {e['year']}[dp]"
        recs = pubmed_rtv.search(term, retmax=5)["records"]
        best = max(recs, key=lambda r: _sim(r.get("title", ""), e["title"]), default=None)
        if best and _sim(best.get("title", ""), e["title"]) >= 0.85:
            found = {"source": "pubmed-title", "pmid": best["pmid"], "title": best["title"],
                     "journal": best["journal"], "year": best["year"], "doi": best.get("doi"),
                     "flags": sorted({*best.get("flags", []), *_pubmed_flags(best["pmid"])})}
    if found:
        return {"metadata_status": f"verified-{found['source']}", "retrieved": found}
    reason = "no-identifier" if not any(e.get(k) for k in ("pmid", "pmcid", "doi", "nct", "title")) else "not-found"
    return {"metadata_status": f"unverified-{reason}"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    reg = json.loads(REGISTRY.read_text())
    for e in reg:
        try:
            res = check(e)
        except Exception as ex:  # noqa: BLE001 - report and continue
            res = {"metadata_status": "unverified-error", "error": str(ex)[:200]}
        prev = e.get("retrieved") or {}
        e.update(res)
        if prev and res.get("retrieved"):  # keep claim-check fields (fulltext, pmcid, checked) from earlier runs
            e["retrieved"] = {**prev, **res["retrieved"]}
        e.setdefault("claim_status", "not checked against full text")
        if res.get("retrieved", {}).get("pmid") and not e.get("pmid"):
            e["pmid"] = res["retrieved"]["pmid"]
        print(flush=True, *[f"{e['key']:<24} {e['metadata_status']:<28} {(res.get('retrieved') or {}).get('title', '')[:90]}"])
    if a.write:
        REGISTRY.write_text(json.dumps(reg, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
