import ast
import io
import json
import re
import urllib.error
from pathlib import Path

import pytest

from skillpaths import SKILLS, add

add("biomedical-evidence-verifier")
ROOT = Path(__file__).resolve().parent.parent
import _http  # noqa: E402
import pubmed_rtv as rtv  # noqa: E402
import query_ctgov  # noqa: E402
import verify_citation_schema as vc  # noqa: E402


class _Resp:
    def __init__(self, status, body, headers=None):
        self.status, self._b, self.headers = status, body, headers or {}

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def net(monkeypatch):
    """Route urlopen by URL prefix to queued (status, body) responses; record every URL hit."""
    routes: dict[str, list] = {}
    seen: list[str] = []

    def urlopen(req, timeout=None):  # stands in for _http._urlopen (the allowlisted opener)
        url = req.full_url
        seen.append(url)
        for prefix, q in routes.items():
            if url.startswith(prefix):
                status, body, hdr = q.pop(0) if len(q) > 1 else q[0]
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
                if status >= 400:
                    raise urllib.error.HTTPError(url, status, "x", hdr, io.BytesIO(body))
                return _Resp(status, body, hdr)
        raise AssertionError(f"unexpected URL {url}")

    monkeypatch.setattr(_http, "_urlopen", urlopen)
    monkeypatch.setattr(_http.time, "sleep", lambda s: None)

    def add_route(prefix, *responses):
        routes[prefix] = [(r[0], r[1], r[2] if len(r) > 2 else {}) for r in responses]

    add_route.seen = seen
    return add_route


@pytest.mark.parametrize("q", [
    "patient born 1990-04-12 with OSA", "contact a@b.com", "serial 23200000001 AirSense",
    "my CPAP shows centrals", "file /Users/x/oura.json", "call 555-555-0123", "My sleep apnea", "sleep data for ME",
    "seen 2020/01/15", "seen 15-01-2020", "call (555)555-0123", "call +1555 555 0123", "call 555) 555-0123", "seen 2020-15-01", "call (555) 555-0123", "file /users/x/a", r"file c:\x\a",
])
def test_guard_refuses_phi(q):
    with pytest.raises(_http.PHIRefused):
        _http.guard(q)


def test_guard_allows_pico_and_denylist(monkeypatch):
    assert _http.guard("upper airway resistance syndrome AND mandibular advancement AND heart rate variability")
    monkeypatch.setenv("LIT_DENYLIST", "examplesurgeon")
    with pytest.raises(_http.PHIRefused):
        _http.guard("DISE Examplesurgeon palatal collapse")


def test_guard_reads_denylist_file(tmp_path, monkeypatch):
    f = tmp_path / "deny.txt"
    f.write_text("Doe\nExamplehospital\n")
    monkeypatch.setenv("LIT_DENYLIST_FILE", str(f))
    with pytest.raises(_http.PHIRefused):
        _http.guard("UPPP outcomes Doe")
    assert _http.guard("UPPP outcomes after concentric palatal collapse")


@pytest.mark.parametrize("q", [
    "seen Jan 15, 2020", "seen 15 January 2020", "seen 15th of May 2020", "seen Sept. 5 2020", "seen 20200115", "seen 2020.01.15",
    "seen 15.01.2020", "at 2020-01-15T10:00", "seen 2020_01_15", "seen 2020–01–15", "seen 1/15/20",
    "call 555-5550123", "call 555–555–0123", "call 555/555/0123", "call +44 20 7946 0958",
    "/Volumes/x", "/private/tmp/x", "see ../data/x", "data/apple/export.xml", "night.edf", "~/x", "~ann/x",
    "I sleep badly", "phase I trial and my sleep", "serial no. 12", "serial number AB12", "seen 2020-\u200b01-15"])
def test_guard_catches_other_spellings(q):
    with pytest.raises(_http.PHIRefused):
        _http.guard(q)


@pytest.mark.parametrize("term,q", [("Quillfeather", "palate dr_quillfeather"), ("van der Berg", "palate van-der-berg"),
                                    ("O'Neil", "palate O\u2019Neil"), ("M\u00fcller", "palate Mu\u0308ller"),
                                    ("Wei Li", "palate wei  li")])
def test_denylist_ignores_punctuation_and_unicode_form(monkeypatch, term, q):
    monkeypatch.setenv("LIT_DENYLIST", term)
    with pytest.raises(_http.PHIRefused):
        _http.guard(q)


@pytest.mark.parametrize("q", [
    "type I error", "Class I malocclusion", "phase I/II trial", "angiotensin I", "types I and II collapse", "stage I",
    "serial polysomnography", "follow-up 3/6/12 months", "AHI 5/15/30 thresholds", "~8 h sleep", '"sleep hrv"[tiab:~3]',
    "2015:2020[dp]", "EXT_ID:20100313 AND SRC:MED", "PMID 20100313", "20100313[uid]", "in May 2020", "may 15 mg help",
    "REM +31.56 min", "RR 0.85 (0.70-1.02)", "10 mm vs 5.5 mm protrusion", "UARS and/or snoring"])
def test_guard_allows_literature_phrasing(q):
    assert _http.guard(q) == q


def test_refusal_does_not_repeat_the_denylisted_term(monkeypatch, capsys):
    monkeypatch.setenv("LIT_DENYLIST", "examplesurgeon")
    assert rtv.main(["search", "--query", "palate Examplesurgeon"]) == 2
    out = capsys.readouterr()
    assert "denylist" in out.out + out.err and "examplesurgeon" not in (out.out + out.err).lower()


@pytest.mark.parametrize("q", ["AHI 5-15 events in 2010-2020", "sleep 2019/2020 cohort", "PMID 38382312", "300-4000 Hz band (n = 96)", "ME/CFS sleep"])
def test_guard_allows_ordinary_numbers(q):
    assert _http.guard(q) == q


@pytest.mark.parametrize("url", ["https://user@api.crossref.org/x", "https://u:p@api.crossref.org/x", "https://@api.crossref.org/x"])
def test_userinfo_urls_are_refused(url):
    with pytest.raises(PermissionError):
        _http._check_url(url)


def test_host_allowlist():
    with pytest.raises(PermissionError):
        _http.get("https://example.com/x")
    with pytest.raises(PermissionError):
        _http.get("http://eutils.ncbi.nlm.nih.gov/x")
    for bad in ("https://eutils.ncbi.nlm.nih.gov:8443/x", "https://eutils.ncbi.nlm.nih.gov:99999/x"):
        with pytest.raises(PermissionError):
            _http._check_url(bad)
    _http._check_url("https://eutils.ncbi.nlm.nih.gov:443/x")


def test_env_proxy_is_ignored():
    import subprocess
    import sys
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import _http; "
            "assert not any(getattr(h, 'proxies', None) for h in _http._OPENER.handlers)")
    subprocess.run([sys.executable, "-c", code, str(SKILLS / "biomedical-evidence-verifier" / "scripts")], check=True,
                   env={"https_proxy": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9"})


def test_contacts_are_not_shared_between_services(net, monkeypatch):
    monkeypatch.setenv("NCBI_EMAIL", "ncbi@example.org")
    monkeypatch.delenv("CROSSREF_MAILTO", raising=False)
    assert _http.contact("api.crossref.org") is None
    monkeypatch.delenv("NCBI_EMAIL")
    monkeypatch.setenv("CROSSREF_MAILTO", "crossref@example.org")
    net("https://eutils.ncbi.nlm.nih.gov/", (200, {"esearchresult": {"idlist": [], "count": "0"}}))
    rtv.search("flow limitation")
    assert "email=" not in net.seen[-1] and _http.contact("api.crossref.org") == "crossref@example.org"


def test_guard_covers_dates_sort_and_status(net):
    for kw in ({"mindate": "2020-01-09"}, {"mindate": "2020", "maxdate": "2020-01-09"}, {"sort": "my order"}):
        with pytest.raises(_http.PHIRefused):
            rtv.search("flow limitation", **kw)
    with pytest.raises(_http.PHIRefused):
        query_ctgov.search("osa", "my status")
    assert net.seen == []


def test_contact_never_defaulted(net, monkeypatch):
    monkeypatch.delenv("NCBI_EMAIL", raising=False)
    monkeypatch.delenv("CROSSREF_MAILTO", raising=False)
    net("https://eutils.ncbi.nlm.nih.gov/", (200, {"esearchresult": {"idlist": [], "count": "0"}}))
    rtv.search("flow limitation")
    assert "email=" not in net.seen[-1]


def test_pubmed_search_summary_and_querytranslation(net):
    net("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch",
        (200, {"esearchresult": {"idlist": ["111"], "count": "1", "querytranslation": "flow[All Fields]"}}))
    net("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary", (200, {"result": {"111": {
        "title": "T", "source": "J", "pubdate": "2024 Jan", "authors": [{"name": "A B"}],
        "articleids": [{"idtype": "doi", "value": "10.1000/x"}], "pubtype": ["Journal Article"]}}}))
    out = rtv.search("flow limitation")
    r = out["records"][0]
    assert out["querytranslation"] == "flow[All Fields]"
    assert r["citation_id"] == "PMID:111" and r["doi"] == "10.1000/x" and r["year"] == "2024"


def test_pubmed_retries_429(net):
    net("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch",
        (429, b"", {"Retry-After": "0"}), (200, {"esearchresult": {"idlist": [], "count": "0"}}))
    assert rtv.search("x")["records"] == []


def test_esearch_error_on_http_200(net):
    net("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch", (200, {"esearchresult": {"ERROR": "bad query"}}))
    with pytest.raises(RuntimeError):
        rtv.search("x")


EFETCH = b"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>9500320</PMID><Article>
<ArticleTitle>Ileal-lymphoid-nodular hyperplasia.</ArticleTitle><Abstract><AbstractText Label="RESULTS">
Onset was 6.3 days on average.</AbstractText></Abstract>
<PublicationTypeList><PublicationType>Journal Article</PublicationType>
<PublicationType>Retracted Publication</PublicationType></PublicationTypeList></Article>
<CommentsCorrectionsList><CommentsCorrections RefType="RetractionIn"/></CommentsCorrectionsList>
</MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType="doi">10.1/w</ArticleId></ArticleIdList>
</PubmedData></PubmedArticle></PubmedArticleSet>"""


def test_efetch_flags_retraction_and_blocks_use(net):
    net("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch", (200, EFETCH))
    rec = rtv.fetch(["9500320"], cache=False)[0]
    assert "RETRACTED" in rec["flags"] and rec["usable_as_evidence"] is False
    assert "6.3" in rec["abstract"]


def test_europepmc_200_errcode_is_error_and_preprints_flagged(net):
    net("https://www.ebi.ac.uk/europepmc/webservices/rest/search", (200, {"errCode": 400, "errMsg": "bad"}))
    with pytest.raises(RuntimeError):
        rtv.epmc_search("x")
    net("https://www.ebi.ac.uk/europepmc/webservices/rest/search", (200, {
        "hitCount": 1, "request": {"queryString": "x"},
        "resultList": {"result": [{"id": "PPR1", "source": "PPR", "title": "p", "pubYear": "2026"}]}}))
    assert rtv.epmc_search("x")["records"][0]["peer_review"] == "Non-Peer-Reviewed Preprint"


def test_europepmc_fulltext_404(net):
    net("https://www.ebi.ac.uk/europepmc/webservices/rest/PMC1/fullTextXML", (404, b""))
    assert rtv.fulltext("PMC1", cache=False)["found"] is False


def test_ctgov_paginates(net):
    st = lambda n: {"protocolSection": {"identificationModule": {"nctId": n}}}  # noqa: E731
    net("https://clinicaltrials.gov/api/v2/studies",
        (200, {"studies": [st("NCT1")], "nextPageToken": "t"}), (200, {"studies": [st("NCT2")]}))
    assert [r["citation_id"] for r in query_ctgov.search("osa", None)] == ["NCT1", "NCT2"]


def test_crossref_match_mismatch_and_404(net):
    net("https://api.crossref.org/works/10.1000/x", (200, {"message": {
        "title": ["Airflow shape is associated with the pharyngeal structure"],
        "container-title": ["Chest"], "issued": {"date-parts": [[2017]]}, "author": [{"family": "Genta"}]}}))
    ok = rtv.verify_doi("10.1000/x", "Airflow shape is associated with the pharyngeal structure", "2017", "Genta")
    bad = rtv.verify_doi("10.1000/x", "Something else entirely", "2019")
    assert ok["verdict"] == "match" and bad["verdict"] == "mismatch"
    net("https://api.crossref.org/works/10.1000/none", (404, b""))
    assert rtv.verify_doi("10.1000/none")["verdict"] == "not_found"


def test_verify_claim_numbers_and_excerpts():
    rec = {"pmid": "1", "abstract": "Oura Gen 4 agreed with ECG (CCC = 0.99, MAPE = 5.96%). Sample was small."}
    hit = rtv.verify_claim("RMSSD CCC 0.99 MAPE 5.96", rec)
    miss = rtv.verify_claim("RMSSD CCC 0.95", rec)
    assert hit["verdict_hint"] == "Supported?" and hit["excerpts"]
    assert miss["numbers_missing"] == ["0.95"] and miss["verdict_hint"] == "Not found"


def test_cli_refuses_phi_with_exit_2(capsys):
    assert rtv.main(["search", "--query", "my apnea since 2020-01-09"]) == 2


LOCAL_SKILLS = ("oura-biometric-validator", "sleep-phenotype-clinician", "oscar-pap-clinical-interpreter",
                "oscar-cpap-oura-analysis")


BANNED_NET = {"httpx", "requests", "urllib", "urllib3", "socket", "http", "aiohttp", "_http", "subprocess", "ssl",
              "ftplib", "smtplib", "asyncio", "xmlrpc"}


def _local_scripts(skill):
    """A skill's own scripts plus the project scripts its SKILL.md runs (oscar-cpap-oura-analysis has only those)."""
    named = re.findall(r"(?<![\w/])scripts/(\w+\.py)", (SKILLS / skill / "SKILL.md").read_text())
    project = [ROOT / "scripts" / n for n in named] if skill == "oscar-cpap-oura-analysis" else []
    return list((SKILLS / skill / "scripts").glob("*.py")) + [p for p in project if p.exists()]


@pytest.mark.parametrize("skill", LOCAL_SKILLS)
def test_local_skills_have_no_network_imports(skill):
    files = _local_scripts(skill)
    assert files, skill
    for f in files:
        tree = ast.parse(f.read_text())
        names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        bad = {n for n in names if n.split(".")[0] in BANNED_NET}
        assert not bad, f"{f} imports {bad}"


def test_network_scripts_never_read_patient_files():
    """Any script that can reach the network (imports _http) must not touch patient data.
    verify_citation_schema.py is offline and may read doc_ids from the compilation."""
    for f in (SKILLS / "biomedical-evidence-verifier" / "scripts").glob("*.py"):
        src = f.read_text()
        if "_http" not in src and f.name != "_http.py":
            continue
        # "SUBJECT_CONTEXT" is the retired monolith's name, kept deliberately: a stale copy may still sit
        # in a clone, and the network-facing helpers must never reference it either.
        for bad in (".oura_cache", "sleep_clinical_compilation", "SUBJECT_ACTIVE", "context/", "SUBJECT_CONTEXT",
                    "compiled_OSCAR", "subject.local.json", "data/", "reports/", "snorelab"):
            assert bad not in src, f"{f.name} references {bad}"


REG = {"dial2025": {"key": "dial2025", "pmid": "999", "metadata_status": "verified-pubmed"},
       "rumor": {"key": "rumor", "metadata_status": "unverified"}}
GOOD = """## Data Integrity & Cross-Modal Summary
Lowest HR fell 4.0 bpm on the device [DATA:mad_trial.py].

## Clinical Synthesis & Competing Hypotheses
Ring RMSSD agreed closely with ECG in healthy adults [REF:dial2025] [GRADE:Low].

## Evidence Gaps & Limitations
No EEG arousals are available.

## Clinician Discussion Agenda
Would an attended titration study help separate the hypotheses?
"""


def test_auditor_passes_good_draft():
    r = vc.audit(GOOD, [], registry=REG)
    assert r["pass"], r["errors"]


@pytest.mark.parametrize("bad,needle", [
    (GOOD.replace("[DATA:mad_trial.py]", ""), "uncited numeric"),
    (GOOD.replace("[REF:dial2025]", "[PMID:12345]"), "memory-only"),
    (GOOD.replace("[REF:dial2025]", "[REF:rumor]"), "unverified"),
    (GOOD.replace(" [GRADE:Low]", ""), "GRADE"),
    (GOOD + "\nYou should increase your pressure to 9.\n", "therapy directive"),
    (GOOD + "\nYou have UARS.\n", "diagnostic"),
    (GOOD.replace("## Evidence Gaps & Limitations", "## Misc"), "missing section"),
])
def test_auditor_blocks(bad, needle):
    r = vc.audit(bad, [], registry=REG)
    assert not r["pass"] and any(needle in e for e in r["errors"]), r["errors"]


def test_auditor_red_flag_must_lead_and_bundle_citations_resolve():
    r = vc.audit(GOOD, [], red_flag=True, registry=REG)
    assert any("Urgent Safety" in e for e in r["errors"])
    led = "## Urgent Safety & Escalation Alerts\nSee a clinician promptly.\n\n" + GOOD.replace("[REF:dial2025]", "[PMID:12345]")
    ok = vc.audit(led, [{"citation_id": "PMID:12345", "verified_via": "pubmed-esummary", "rtv_verdict": "Supported"}], red_flag=True, registry=REG)
    assert ok["pass"], ok["errors"]


def test_auditor_doc_token():
    ok = GOOD.replace("[DATA:mad_trial.py]", "[DOC:psg_2020_06_01]")
    assert vc.audit(ok, [], registry=REG, doc_ids={"psg_2020_06_01"})["pass"]
    bad = vc.audit(GOOD.replace("[DATA:mad_trial.py]", "[DOC:psg_1999]"), [], registry=REG, doc_ids={"psg_2020_06_01"})
    assert any("not a doc_id" in e for e in bad["errors"])


def test_auditor_blocks_retracted_bundle_record():
    led = GOOD.replace("[REF:dial2025]", "[PMID:9500320]")
    r = vc.audit(led, [{"citation_id": "PMID:9500320", "verified_via": "pubmed-efetch",
                        "flags": ["RETRACTED"], "usable_as_evidence": False}], registry=REG)
    assert not r["pass"] and any("retract" in e.lower() or "not usable" in e for e in r["errors"]), r["errors"]


def test_verify_claim_with_no_text_keeps_schema():
    v = rtv.verify_claim("OR 3.53", {"pmid": "1", "abstract": ""})
    assert v["numbers_missing"] == ["3.53"] and v["verdict_hint"] == "Not found"


# ---- hardening regressions ----

def test_redirect_to_disallowed_host_is_refused():
    import email.message
    import urllib.request
    h = _http._AllowlistRedirect()
    req = urllib.request.Request("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi")
    hdrs = email.message.Message()
    for bad in ("https://evil.example.com/x", "http://eutils.ncbi.nlm.nih.gov/x"):
        with pytest.raises(PermissionError):
            h.redirect_request(req, None, 302, "Found", hdrs, bad)
    ok = h.redirect_request(req, None, 302, "Found", hdrs, "https://www.ebi.ac.uk/europepmc/x")
    assert ok.full_url.startswith("https://www.ebi.ac.uk/")


def test_opener_uses_allowlist_redirect_handler():
    assert any(isinstance(h, _http._AllowlistRedirect) for h in _http._OPENER.handlers)


@pytest.mark.parametrize("value,expected", [
    ("3", 3.0), ("1e9", 60.0), ("-5", 0.0), ("garbage", 4.0), (None, 4.0),
    ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0),
])
def test_retry_after_parsing(value, expected):
    assert _http.retry_after_seconds(value, default=4) == pytest.approx(expected)


def test_429_with_http_date_retry_after(net):
    net("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch",
        (429, b"", {"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}),
        (200, {"esearchresult": {"idlist": [], "count": "0"}}))
    assert rtv.search("x")["records"] == []


def test_ctgov_cli_refusal_matches_pubmed_rtv(capsys):
    assert query_ctgov.main(["--term", "my apnea since 2020-01-09"]) == 2
    err = capsys.readouterr().err
    assert json.loads(err)["refused"]


@pytest.mark.parametrize("bad", ["NCT123", "NCT0123456789", "12345678", "NCT01234567/../x", ""])
def test_ctgov_rejects_invalid_nct_before_any_request(bad, net):
    with pytest.raises(ValueError):
        query_ctgov.study(bad)
    assert net.seen == []


def test_ctgov_normalizes_nct_case(net):
    net("https://clinicaltrials.gov/api/v2/studies/NCT07908199",
        (200, {"protocolSection": {"identificationModule": {"nctId": "NCT07908199"}}}))
    assert query_ctgov.study("nct07908199")["citation_id"] == "NCT07908199"


@pytest.mark.parametrize("claim,text,ok", [
    ("bias -12 ms", "bias was +12 ms", False),
    ("bias -12 ms", "bias was 12 ms", False),
    ("bias -12 ms", "bias was −12 ms", True),
    ("bias -12 ms", "bias was - 12 ms", True),
    ("bias 12 ms", "bias was -12 ms", False),
    ("bias 12 ms", "bias was +12 ms", True),
    ("specificity 74.6", "specificity 73.0-74.6%", True),
    ("specificity -74.6", "specificity 73.0-74.6%", False),
])
def test_verify_claim_preserves_sign(claim, text, ok):
    v = rtv.verify_claim(claim, {"pmid": "1", "abstract": "The measured " + text + " across all nights in the study."})
    assert (v["numbers_missing"] == []) is ok, v


def test_auditor_blocks_retracted_registry_ref():
    reg = dict(REG, bad={"key": "bad", "pmid": "9500320", "metadata_status": "verified-pubmed",
                         "retrieved": {"flags": ["RETRACTED"]}})
    r = vc.audit(GOOD.replace("[REF:dial2025]", "[REF:bad]"), [], registry=reg)
    assert not r["pass"] and any("retracted" in e for e in r["errors"]), r["errors"]
    reg["bad"]["retrieved"] = {"usable_as_evidence": False}
    assert not vc.audit(GOOD.replace("[REF:dial2025]", "[REF:bad]"), [], registry=reg)["pass"]


@pytest.mark.parametrize("token", ["[NCT07908199]", "[NCT:07908199]", "[nct:07908199]"])
def test_auditor_nct_forms_resolve_identically(token):
    bundle = [{"citation_id": "NCT07908199", "verified_via": "clinicaltrials.gov-v2", "rtv_verdict": "Supported"}]
    r = vc.audit(GOOD.replace("[REF:dial2025]", token), bundle, registry=REG)
    assert r["pass"], r["errors"]
    reg = dict(REG, trial={"key": "trial", "nct": "NCT07908199", "metadata_status": "verified-ctgov"})
    assert vc.audit(GOOD.replace("[REF:dial2025]", token), [], registry=reg)["pass"]


# --- query_registry.py: offline lookup CLI -------------------------------------------------------
import query_registry as qr  # noqa: E402

FAKE_REG = [
    {"key": "alpha2024", "year": "2024", "title": "Ring sleep staging vs PSG", "citation": "Alpha A. Sleep 2024",
     "claims": ["kappa 0.6"], "metadata_status": "verified-pubmed", "claim_status": "checked", "pmid": "1"},
    {"key": "beta2025", "year": "2025", "title": "Wrist HRV", "citation": "Beta B.", "claims": ["SDNN bias"],
     "metadata_status": "unverified", "claim_status": "not checked"},
]


@pytest.fixture
def reg(tmp_path):
    p = tmp_path / "reg.json"
    p.write_text(json.dumps(FAKE_REG))
    return p


def test_query_registry_is_stdlib_and_offline():
    src = (SKILLS / "biomedical-evidence-verifier" / "scripts" / "query_registry.py").read_text()
    tree = ast.parse(src)
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods <= {"__future__", "argparse", "json", "sys", "pathlib"}, mods
    assert "_http" not in src and "urllib" not in src


def test_query_registry_key_search_list_json(reg, capsys):
    assert qr.main(["--key", "alpha2024,beta2025", "--registry", str(reg)]) == 0
    out = capsys.readouterr().out
    assert "alpha2024" in out and "PMID:1" in out and "beta2025" in out
    assert qr.main(["--search", "WRIST", "--registry", str(reg)]) == 0
    out = capsys.readouterr().out
    assert "beta2025" in out and "alpha2024" not in out
    assert qr.main(["--list", "--registry", str(reg)]) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == 2
    assert qr.main(["--key", "alpha2024", "--json", "--registry", str(reg)]) == 0
    assert json.loads(capsys.readouterr().out)[0]["key"] == "alpha2024"


def test_query_registry_missing_key_fails(reg, capsys):
    assert qr.main(["--key", "nope", "--registry", str(reg)]) == 1
    assert "not in registry: nope" in capsys.readouterr().err


def test_query_registry_reads_real_registry():
    assert len(qr.load()) >= 40
