"""ClinicalTrials.gov API v2 search with nextPageToken pagination.

    python3 .agents/skills/biomedical-evidence-verifier/scripts/query_ctgov.py --term "obstructive sleep apnea AND tirzepatide" --status RECRUITING,COMPLETED --page-size 10
    python3 .agents/skills/biomedical-evidence-verifier/scripts/query_ctgov.py --nct NCT05219591
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _http import PHIRefused, get, guard  # noqa: E402

BASE = "https://clinicaltrials.gov/api/v2/studies"


def _rec(s: dict) -> dict:
    ps = s.get("protocolSection", {})
    idm, st, des = ps.get("identificationModule", {}), ps.get("statusModule", {}), ps.get("designModule", {})
    out = ps.get("outcomesModule", {})
    refs = ps.get("referencesModule", {}).get("references", [])
    return {
        "citation_id": idm.get("nctId"), "title": idm.get("briefTitle"),
        "status": st.get("overallStatus"), "phases": des.get("phases"),
        "enrollment": (des.get("enrollmentInfo") or {}).get("count"),
        "start": (st.get("startDateStruct") or {}).get("date"),
        "completion": (st.get("completionDateStruct") or {}).get("date"),
        "primary_outcomes": [o.get("measure") for o in out.get("primaryOutcomes", [])],
        "has_results": s.get("hasResults", False),
        "linked_pmids": [r.get("pmid") for r in refs if r.get("pmid")],
        "verified_via": "clinicaltrials.gov-v2",
    }


def search(term: str, status: str | None, page_size: int = 10, max_pages: int = 3) -> list[dict]:
    params = {"query.term": guard(term), "pageSize": page_size, "format": "json"}
    if status:
        params["filter.overallStatus"] = guard(status)
    recs, token = [], None
    for _ in range(max_pages):
        if token:
            params["pageToken"] = token
        body = get(BASE, params).json()
        recs += [_rec(s) for s in body.get("studies", [])]
        token = body.get("nextPageToken")
        if not token:
            break
    return recs


NCT_RE = re.compile(r"^NCT\d{8}$", re.I)


def normalize_nct(nct: str) -> str:
    """'nct01234567' -> 'NCT01234567'; anything else raises ValueError before a URL is built."""
    s = str(nct or "").strip()
    if not NCT_RE.match(s):
        raise ValueError(f"invalid NCT id {nct!r}: expected NCT followed by 8 digits")
    return s.upper()


def study(nct: str) -> dict:
    nct = normalize_nct(nct)
    r = get(f"{BASE}/{nct}", {"format": "json"}, accept_404=True)
    return {"citation_id": nct, "found": False} if r.status_code == 404 else {"found": True, **_rec(r.json())}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--term")
    g.add_argument("--nct")
    ap.add_argument("--status")
    ap.add_argument("--page-size", type=int, default=10)
    ap.add_argument("--max-pages", type=int, default=3)
    a = ap.parse_args(argv)
    try:
        res = study(a.nct) if a.nct else {"records": search(a.term, a.status, a.page_size, a.max_pages)}
    except PHIRefused as e:
        print(json.dumps({"refused": str(e)}), file=sys.stderr)
        return 2
    except ValueError as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 1
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
