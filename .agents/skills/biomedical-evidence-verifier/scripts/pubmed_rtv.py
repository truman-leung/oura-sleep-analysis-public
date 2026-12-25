#!/usr/bin/env python3
"""Retrieve-Then-Verify literature CLI: PubMed E-utilities, Europe PMC full text, Crossref. Stdlib only.

    python3 pubmed_rtv.py search --query '"mandibular advancement"[tiab] AND snoring[tiab]' --max 20 --mindate 2020
    python3 pubmed_rtv.py fetch --pmids 40834291,9500320
    python3 pubmed_rtv.py fulltext --pmcid PMC6707059          (or --pmid 31482830)
    python3 pubmed_rtv.py verify-doi --doi 10.1093/sleepadvances/zpag006 [--title ... --year ...]
    python3 pubmed_rtv.py verify-claim --claim "RMSSD CCC 0.99" --cache .literature_cache/40834291.json

Every query string passes the PHI guard (_http.guard). Nothing personal is sent: no patient data,
no dates, no first person. Set NCBI_API_KEY for faster E-utilities; NCBI_EMAIL / CROSSREF_MAILTO
only if you choose to identify yourself (never defaulted).
Verified records are cached to <repo>/.literature_cache/<pmid>.json (gitignored).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _http import DOI_SHAPES, ROOT, TOOL, PHIRefused, contact, get, guard  # noqa: E402

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/"
CACHE = ROOT / ".literature_cache"
FLAG_PUBTYPES = {"Retracted Publication": "RETRACTED", "Expression of Concern": "EXPRESSION_OF_CONCERN",
                 "Published Erratum": "ERRATUM_NOTICE", "Retraction of Publication": "RETRACTION_NOTICE"}
FLAG_REFTYPES = {"RetractionIn": "RETRACTED", "ExpressionOfConcernIn": "EXPRESSION_OF_CONCERN",
                 "ErratumIn": "HAS_ERRATUM"}
ESEARCH_CAP = 9999


def _eparams(**kw) -> dict:
    p = {"tool": TOOL, **kw}
    if email := contact("eutils.ncbi.nlm.nih.gov"):
        p["email"] = email
    import os
    if os.environ.get("NCBI_API_KEY"):
        p["api_key"] = os.environ["NCBI_API_KEY"]
    return p


def _check_error(body: dict, where: str) -> None:
    """E-utilities report many failures with HTTP 200 and an ERROR/error key."""
    for k in ("ERROR", "error"):
        if body.get(k):
            raise RuntimeError(f"{where}: {body[k]}")
    inner = body.get("esearchresult") or {}
    if inner.get("ERROR") or inner.get("errorlist", {}).get("phrasesnotfound"):
        if inner.get("ERROR"):
            raise RuntimeError(f"{where}: {inner['ERROR']}")


# ---------------- identifiers (checked before any URL or cache path is built) ----------------
def _ident(value, rx: str, what: str) -> str:
    s = str(value if value is not None else "").strip(" ")
    if not re.fullmatch(rx, s) or ".." in s:
        raise ValueError(f"invalid {what}: {value!r}")
    return s


def _pmid(v) -> str:
    return _ident(v, r"[0-9]+", "PMID")


def _pmcid(v) -> str:
    return _ident(v, r"PMC[0-9]+", "PMCID")


def _doi(v) -> str:
    s = re.sub(r"^(?:(?:https?://)?(?:dx\.|www\.)?doi\.org/|doi:\s*)", "", str(v or "").strip(" "), flags=re.I)
    return _ident(s, r"10\.[0-9]{4,9}(?:\.[0-9]+)*/\S+", "DOI")


def _year(s: str | None) -> str:
    """First 4-digit year in a PubMed date ('1998 Dec-1999 Jan', 'Winter 2003'), or ''."""
    m = re.search(r"\b(?:1[6-9]|20)\d{2}\b", s or "")
    return m.group(0) if m else ""


# ---------------- search ----------------
def esummary(pmids: list[str]) -> list[dict]:
    out, pmids = [], [_pmid(p) for p in pmids]
    for i in range(0, len(pmids), 500):  # E-utilities batch limit for esummary
        chunk = pmids[i:i + 500]
        body = get(EUTILS + "esummary.fcgi", _eparams(db="pubmed", id=",".join(chunk), retmode="json")).json()
        _check_error(body, "esummary")
        res = body.get("result", {})
        for pid in chunk:
            d = res.get(pid)
            if not d or "error" in d:
                out.append({"citation_id": f"PMID:{pid}", "found": False})
                continue
            ids = {a["idtype"]: a["value"] for a in d.get("articleids", [])}
            pts = d.get("pubtype", [])
            out.append({"citation_id": f"PMID:{pid}", "found": True, "pmid": pid, "pmcid": ids.get("pmc"),
                        "doi": ids.get("doi"), "title": d.get("title"),
                        "journal": d.get("fulljournalname") or d.get("source"), "year": _year(d.get("pubdate")),
                        "authors": [a["name"] for a in d.get("authors", [])][:6], "pub_types": pts,
                        "flags": sorted({FLAG_PUBTYPES[p] for p in pts if p in FLAG_PUBTYPES}),
                        "verified_via": "pubmed-esummary"})
    return out


def search(query: str, retmax: int = 20, mindate: str | None = None, maxdate: str | None = None,
           sort: str = "relevance") -> dict:
    p = _eparams(db="pubmed", term=guard(query), retmax=min(retmax, ESEARCH_CAP), retmode="json", sort=guard(sort))
    if mindate or maxdate:   # E-utilities ignores one date without the other
        p.update(datetype="pdat", mindate=guard(mindate or "1800"), maxdate=guard(maxdate or "3000"))
    body = get(EUTILS + "esearch.fcgi", p).json()
    _check_error(body, "esearch")
    r = body.get("esearchresult", {})
    count = int(r.get("count", 0))
    warnings = []
    if count > ESEARCH_CAP:
        warnings.append(f"{count} hits exceed the {ESEARCH_CAP} esearch cap; narrow the query or slice by date.")
    if r.get("errorlist", {}).get("phrasesnotfound"):
        warnings.append(f"phrases not found: {r['errorlist']['phrasesnotfound']}")
    ids = r.get("idlist", [])
    return {"query": query, "querytranslation": r.get("querytranslation"), "count": count,
            "warnings": warnings, "records": esummary(ids)}


def epmc_search(query: str, page_size: int = 20) -> dict:
    """Europe PMC search. Errors arrive with HTTP 200 (errCode); preprints are labelled."""
    body = get(EPMC + "search", {"query": guard(query), "format": "json", "resultType": "lite",
                                 "pageSize": min(page_size, 100)}).json()
    if body.get("errCode") or body.get("errMsg"):
        raise RuntimeError(f"europepmc: {body.get('errCode')} {body.get('errMsg')}")
    recs = []
    for r in (body.get("resultList") or {}).get("result") or []:
        pre = r.get("source") == "PPR" or "preprint" in (r.get("pubType") or "").lower()
        recs.append({"citation_id": f"PMID:{r['pmid']}" if r.get("pmid") else f"EPMC:{r.get('id')}",
                     "pmcid": r.get("pmcid"), "doi": r.get("doi"), "title": r.get("title"),
                     "journal": r.get("journalTitle"), "year": r.get("pubYear"),
                     "peer_review": "Non-Peer-Reviewed Preprint" if pre else "peer-reviewed (per index)",
                     "verified_via": "europepmc-search"})
    return {"query": query, "querytranslation": (body.get("request") or {}).get("queryString"),
            "count": body.get("hitCount", 0), "records": recs}


# ---------------- fetch ----------------
def _text(el) -> str:
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def parse_efetch(xml_text: str) -> list[dict]:
    out = []
    for art in ET.fromstring(xml_text).iter("PubmedArticle"):
        pid = art.findtext(".//MedlineCitation/PMID")
        a = art.find(".//Article")
        abstract = []
        for t in art.iter("AbstractText"):
            lab = t.get("Label")
            abstract.append((f"{lab}: " if lab else "") + _text(t))
        pts = [_text(p) for p in art.iter("PublicationType")]
        refs = [c.get("RefType") for c in art.iter("CommentsCorrections")]
        # Only the article's own IDs: PubmedData/ReferenceList also holds ArticleId elements (cited papers).
        ids = {i.get("IdType"): (i.text or "").strip() for i in art.findall("PubmedData/ArticleIdList/ArticleId")}
        authors = []
        for au in art.iter("Author"):
            name = " ".join(x for x in [au.findtext("LastName"), au.findtext("Initials")] if x) or au.findtext("CollectiveName")
            if name:
                authors.append(name)
        year = art.findtext(".//JournalIssue/PubDate/Year") or _year(art.findtext(".//JournalIssue/PubDate/MedlineDate"))
        flags = sorted({FLAG_PUBTYPES[p] for p in pts if p in FLAG_PUBTYPES} |
                       {FLAG_REFTYPES[r] for r in refs if r in FLAG_REFTYPES})
        out.append({"citation_id": f"PMID:{pid}", "pmid": pid, "title": _text(a.find("ArticleTitle")) if a is not None else "",
                    "authors": authors, "journal": art.findtext(".//Journal/Title"), "year": year,
                    "doi": ids.get("doi"), "pmcid": ids.get("pmc"), "abstract": "\n".join(abstract),
                    "publication_types": pts, "flags": flags,
                    "usable_as_evidence": not ({"RETRACTED", "RETRACTION_NOTICE"} & set(flags)),
                    "verified_via": "pubmed-efetch"})
    return out


def fetch(pmids: list[str], cache: bool = True) -> list[dict]:
    recs, pmids = [], [_pmid(p) for p in pmids]
    for i in range(0, len(pmids), 200):
        x = get(EUTILS + "efetch.fcgi", _eparams(db="pubmed", id=",".join(pmids[i:i + 200]), retmode="xml")).text
        recs += parse_efetch(x)
    got = {r["pmid"] for r in recs}
    recs += [{"citation_id": f"PMID:{p}", "pmid": p, "found": False} for p in pmids if p not in got]
    if cache:
        CACHE.mkdir(exist_ok=True)
        for r in recs:
            if r.get("title"):
                (CACHE / f"{_pmid(r['pmid'])}.json").write_text(json.dumps(r, indent=1))
    return recs


# ---------------- fulltext ----------------
SECTION_KEEP = re.compile(r"method|result|participant|statistic|outcome|discussion", re.I)


def _own_text(sec) -> str:
    """Paragraphs of a section, without subsections that are kept under their own title."""
    out = []
    for el in sec:
        if el.tag == "p":
            out.append(_text(el))
        elif not (el.tag == "sec" and SECTION_KEEP.search(_text(el.find("title")))):
            out.append(_own_text(el))
    return " ".join(x for x in out if x)


def fulltext(pmcid: str | None = None, pmid: str | None = None, cache: bool = True) -> dict:
    pmid = _pmid(pmid) if pmid else None
    if not pmcid and pmid:
        body = get(EPMC + "search", {"query": guard(f"EXT_ID:{pmid} AND SRC:MED"), "format": "json",
                                     "resultType": "core", "pageSize": 1}).json()
        res = (body.get("resultList") or {}).get("result") or []
        pmcid = res[0].get("pmcid") if res else None
        if not pmcid:
            return {"pmid": pmid, "found": False, "reason": "no PMC open-access copy"}
    pmcid = _pmcid(pmcid)
    r = get(f"{EPMC}{pmcid}/fullTextXML", accept_404=True)
    if r.status_code == 404 or not r.content.strip():
        return {"pmcid": pmcid, "found": False, "reason": "no open-access full text"}
    root = ET.fromstring(r.content)
    sections = {}
    for sec in root.iter("sec"):
        title = _text(sec.find("title"))
        if title and SECTION_KEEP.search(title):
            sections[title] = " ".join(x for x in (sections.get(title), _own_text(sec)) if x)
    tables = [_text(t) for t in root.iter("table-wrap")]
    out = {"pmcid": pmcid, "pmid": pmid, "found": True, "sections": sections, "tables": tables,
           "verified_via": "europepmc-fulltext"}
    if cache and pmid:
        CACHE.mkdir(exist_ok=True)
        p = CACHE / f"{pmid}.json"
        rec = json.loads(p.read_text()) if p.exists() else {"pmid": pmid}
        rec["fulltext"] = out
        p.write_text(json.dumps(rec, indent=1))
    return out


# ---------------- verify-doi ----------------
RETRACTING = {"retraction", "partial_retraction", "withdrawal", "removal"}
BLOCKING = {"RETRACTED", "RETRACTION_NOTICE"}   # an expression of concern is flagged but not blocked, as for PubMed


def crossref_flags(meta: dict) -> list[str]:
    """`updated-by` a retraction = the work is retracted; `update-to` = this record is the notice itself."""
    types = {k: {str(t).lower() for t in meta.get(k) or []} for k in ("updated_by", "update_to")}
    flags = [flag for key, flag in (("updated_by", "RETRACTED"), ("update_to", "RETRACTION_NOTICE"))
             if RETRACTING & types[key]]
    if "RETRACTED" not in flags and re.match(r"\W*(?:retracted|withdrawn)\b\s*(?:article)?\s*:", meta.get("title") or "", re.I):
        flags.append("RETRACTED")   # publishers often mark only the title
    return flags + (["EXPRESSION_OF_CONCERN"] if "expression_of_concern" in types["updated_by"] | types["update_to"] else [])


def _norm(s: str | None) -> str:
    return " ".join((s or "").lower().replace("‐", "-").split())


def verify_doi(doi: str, title: str | None = None, year: str | None = None, first_author: str | None = None) -> dict:
    doi = guard(_doi(doi), allow=DOI_SHAPES)
    r = get(f"https://api.crossref.org/works/{quote(doi, safe='/')}", accept_404=True)
    if r.status_code == 404:
        return {"citation_id": f"DOI:{doi}", "verdict": "not_found"}
    m = r.json()["message"]
    cr = {"title": (m.get("title") or [""])[0], "journal": (m.get("container-title") or [""])[0],
          "year": str(((m.get("issued") or {}).get("date-parts") or [[None]])[0][0]),
          "authors": [a.get("family", "") for a in (m.get("author") or [])][:6],
          "type": m.get("type"), "update_to": [u.get("type") for u in (m.get("update-to") or [])],
          "updated_by": [u.get("type") for u in (m.get("updated-by") or [])]}
    if (m.get("relation") or {}).get("is-retracted-by"):
        cr["updated_by"].append("retraction")
    flags = crossref_flags(cr)
    checks = {}
    if title:
        checks["title_similarity"] = round(SequenceMatcher(None, _norm(title), _norm(cr["title"])).ratio(), 2)
    if year:
        checks["year_ok"] = str(year) == cr["year"]
    if first_author:
        checks["first_author_ok"] = bool(cr["authors"]) and _norm(first_author) == _norm(cr["authors"][0])
    ok = all(v for k, v in checks.items() if k.endswith("_ok")) and checks.get("title_similarity", 1) >= 0.85
    return {"citation_id": f"DOI:{doi}", "verdict": "match" if ok else "mismatch", "crossref": cr,
            "checks": checks, "flags": flags, "usable_as_evidence": not BLOCKING & set(flags), "verified_via": "crossref"}


# ---------------- verify-claim (local, no network) ----------------
TOKEN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
NUM = re.compile(r"(?<![\w.])[-−]?\d+(?:\.\d+)?(?![\d])")


def _sentences(rec: dict) -> list[str]:
    parts = [rec.get("abstract", "")]
    ft = rec.get("fulltext") or {}
    parts += list((ft.get("sections") or {}).values()) + list(ft.get("tables") or [])
    text = "\n".join(p for p in parts if p)
    return [s.strip() for s in re.split(r"(?<=[.;])\s+(?=[A-Z(])|\n", text) if len(s.strip()) > 20]


def bm25(query: str, docs: list[str], k1: float = 1.5, b: float = 0.75) -> list[float]:
    toks = [TOKEN.findall(d.lower()) for d in docs]
    avg = sum(map(len, toks)) / max(len(toks), 1)
    df = Counter(t for d in toks for t in set(d))
    q = TOKEN.findall(query.lower())
    scores = []
    for d in toks:
        tf = Counter(d)
        s = 0.0
        for t in q:
            if t in tf:
                idf = math.log(1 + (len(docs) - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * len(d) / avg))
        scores.append(s)
    return scores


def _number_in(n: str, corpus: str) -> bool:
    """Verbatim presence that keeps the sign. A minus is ASCII '-' or Unicode '−' (optionally
    followed by one space) that is not itself preceded by a digit; '73.0-74.6' is a range, so
    its '74.6' counts as positive. '-12' needs a minus; '12' / '+12' must not have one."""
    neg = n.startswith("-")
    mag = n.lstrip("+-")
    for m in re.finditer(r"(?<![\d.])" + re.escape(mag) + r"(?!\d|\.\d)", corpus):
        i = m.start()
        j = i - 1
        if j >= 0 and corpus[j] == " ":
            j -= 1
        has_minus = j >= 0 and corpus[j] in "-−" and not (j > 0 and corpus[j - 1].isdigit())
        if has_minus == neg:
            return True
    return False


def verify_claim(claim: str, rec: dict, top: int = 5) -> dict:
    sents = _sentences(rec)
    if not sents:
        nums = [n.replace("−", "-") for n in NUM.findall(claim)]
        return {"claim": claim, "source": rec.get("citation_id") or rec.get("pmid"), "searched": "nothing cached",
                "numbers_in_claim": nums, "numbers_found_verbatim": [], "numbers_missing": nums,
                "verdict_hint": "Not found", "reason": "no cached abstract/full text", "excerpts": []}
    sc = bm25(claim, sents)
    order = sorted(range(len(sents)), key=lambda i: -sc[i])[:top]
    corpus = " ".join(sents)
    nums = [n.replace("−", "-") for n in NUM.findall(claim)]
    found = [n for n in nums if _number_in(n, corpus)]
    missing = [n for n in nums if n not in found]
    hint = "Supported?" if nums and not missing else ("Not found" if nums else "Needs reading")
    return {"claim": claim, "source": rec.get("citation_id") or rec.get("pmid"),
            "searched": "abstract+fulltext" if rec.get("fulltext", {}).get("found") else "abstract only",
            "numbers_in_claim": nums, "numbers_found_verbatim": found, "numbers_missing": missing,
            "verdict_hint": hint,
            "note": "Hint only. Read the excerpts and assign Supported / Contradicted / Not found / Out of scope yourself.",
            "excerpts": [{"score": round(sc[i], 2), "text": sents[i][:600]} for i in order if sc[i] > 0]}


# ---------------- CLI ----------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Retrieve-Then-Verify literature CLI (PubMed, Europe PMC, Crossref).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search", help="esearch + esummary")
    s.add_argument("--query", required=True)
    s.add_argument("--max", type=int, default=20)
    s.add_argument("--mindate")
    s.add_argument("--maxdate")
    s.add_argument("--sort", default="relevance")
    s.add_argument("--source", choices=["pubmed", "europepmc"], default="pubmed",
                   help="europepmc also indexes preprints (labelled Non-Peer-Reviewed Preprint)")
    f = sub.add_parser("fetch", help="efetch XML: abstract, publication types, retraction/EoC/erratum flags; caches")
    f.add_argument("--pmids", required=True)
    f.add_argument("--no-cache", action="store_true")
    t = sub.add_parser("fulltext", help="Europe PMC open-access Methods/Results/tables")
    g = t.add_mutually_exclusive_group(required=True)
    g.add_argument("--pmcid")
    g.add_argument("--pmid")
    d = sub.add_parser("verify-doi", help="Crossref DOI resolution and metadata match")
    d.add_argument("--doi", required=True)
    d.add_argument("--title")
    d.add_argument("--year")
    d.add_argument("--first-author")
    c = sub.add_parser("verify-claim", help="BM25 excerpts + verbatim number check against a cached record (offline)")
    c.add_argument("--claim", required=True)
    c.add_argument("--cache", required=True)
    c.add_argument("--top", type=int, default=5)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "search":
            out = (epmc_search(a.query, a.max) if a.source == "europepmc"
                   else search(a.query, a.max, a.mindate, a.maxdate, a.sort))
        elif a.cmd == "fetch":
            out = fetch([p.strip() for p in a.pmids.split(",") if p.strip()], cache=not a.no_cache)
        elif a.cmd == "fulltext":
            out = fulltext(pmcid=a.pmcid, pmid=a.pmid)
            if out.get("found"):
                out = {**out, "sections": {k: v[:1500] for k, v in out["sections"].items()},
                       "tables": [x[:800] for x in out["tables"][:6]]}
        elif a.cmd == "verify-doi":
            out = verify_doi(a.doi, a.title, a.year, a.first_author)
        else:
            out = verify_claim(a.claim, json.loads(Path(a.cache).read_text()), a.top)
    except PHIRefused as e:
        print(json.dumps({"refused": str(e)}), file=sys.stderr)
        return 2
    except ValueError as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 1
    print(json.dumps(out, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
