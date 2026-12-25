"""Loopholes closed in verify_citation_schema.py, pubmed_rtv.py and verify_registry.py."""
import json

import pytest

from skillpaths import add

add("biomedical-evidence-verifier")
import pubmed_rtv as rtv  # noqa: E402
import verify_citation_schema as vc  # noqa: E402
import verify_registry as vr  # noqa: E402

REG = {"good": {"key": "good", "pmid": "999", "metadata_status": "verified-pubmed", "claim_status": "supported (abstract)"},
       "unread": {"key": "unread", "pmid": "998", "metadata_status": "verified-pubmed",
                  "claim_status": "not checked against full text"},
       "wrong": {"key": "wrong", "pmid": "997", "metadata_status": "verified-pubmed",
                 "claim_status": "contradicted (full text)"}}


def errs(text, evidence=(), contract="agents"):
    skel = "## Data Audit\n{}\n\n## Key Findings\n\n## Confounder\n\n## Trial Status\n"
    if contract == "clinical":
        skel = "## Data Integrity\n{}\n\n## Clinical Synthesis\n\n## Evidence Gaps\n\n## Clinician Discussion\n"
    return vc.audit(skel.format(text), list(evidence), contract, registry=REG, doc_ids=set())["errors"]


# ---- evidence bundle and registry status ----
@pytest.mark.parametrize("verdict", [None, "Contradicted", "Not found", "Out of scope"])
def test_bundle_record_needs_supported_verdict(verdict):
    rec = {"citation_id": "PMID:5", "verified_via": "pubmed-efetch", "rtv_verdict": verdict}
    assert any("rtv_verdict" in e for e in errs("Text [PMID:5].", [rec]))
    assert not errs("Text [PMID:5].", [{**rec, "rtv_verdict": "Supported"}])


@pytest.mark.parametrize("tok", ["[REF:wrong]", "[PMID:997]"])
def test_contradicted_registry_claim_is_rejected(tok):
    assert any("contradicted" in e for e in errs(f"Text {tok} [GRADE:Low]."))


def test_unchecked_registry_claim_needs_a_caveat_and_no_numbers():
    assert any("not checked" in e for e in errs("The device helps [REF:unread]."))
    assert not errs("The device may help [REF:unread] [GRADE:Low].")
    assert not errs("The device may help (claim not checked against the paper) [REF:unread].")
    assert any("number" in e for e in errs("The device cut wake by 12 min [REF:unread] [GRADE:Low]."))
    assert not errs("The device cut wake by 12 min [REF:good].")


def test_real_registry_has_no_contradicted_claims_left():
    assert [k for k, e in vc.load_registry().items() if "contradicted" in e.get("claim_status", "").split(";")[0]] == []


# ---- DATA tokens ----
@pytest.mark.parametrize("name,ok", [
    ("mad_trial.py", True), ("mad_trial", True), ("scripts/mad_trial.py", True), ("compute_autonomic_stats.py", True),
    ("regime_compare.py, stage_check.py", True), ("made_up.py", False), ("x", False),
    ("mad_trial.py, made_up.py", False),
])
def test_data_token_names_a_real_script(name, ok):
    e = errs(f"Wake fell 12 min [DATA:{name}].")
    assert (not e) is ok, e


# ---- sentences and numbers ----
def test_digit_led_sentence_and_numbered_list_are_separate_claims():
    assert any("uncited" in e for e in errs("Wake fell [DATA:mad_trial.py]. 12 min of it came late."))
    assert any("uncited" in e for e in errs("1. Wake fell [DATA:mad_trial.py]\n2. HR rose 3 bpm\n"))


def test_abbreviations_do_not_split_a_cited_sentence():
    assert not errs("HR was 50 vs. 55 bpm, approx. 5 bpm lower [DATA:mad_trial.py].")


@pytest.mark.parametrize("claim", ["set at 4 mm", "slept 7.5 h", "slept 7 hours", "took 10 mg", "moved 0.5 SD", "z = -1.2",
                                   "r=0.4", "R² = 0.3", "n = 12 nights", "AHI 14", "ESS of 9", "ISI: 11", "burned 300 kcal"])
def test_numeric_units(claim):
    assert any("uncited" in e for e in errs(f"The subject {claim}."))


# ---- GRADE outside the synthesis section, id spacing, single-record evidence ----
def test_grade_required_in_every_clinical_section():
    assert any("GRADE" in e for e in errs("Rings agree with ECG [REF:good].", contract="clinical"))
    assert not errs("Rings agree with ECG [REF:good] [GRADE:Low].", contract="clinical")


@pytest.mark.parametrize("tok", ["[PMID: 5]", "[pmid:5]", "[PMID :5]"])
def test_id_spacing_and_case_are_normalised(tok):
    rec = {"citation_id": "PMID:5", "verified_via": "x", "rtv_verdict": "Supported"}
    assert not errs(f"Text {tok}.", [rec])
    assert errs(f"Text {tok}.")


def test_cli_accepts_a_single_record_evidence_file(tmp_path, capsys):
    ev, draft = tmp_path / "e.json", tmp_path / "d.md"
    ev.write_text(json.dumps({"citation_id": "PMID:5", "verified_via": "x", "rtv_verdict": "Supported"}))
    draft.write_text("## Data Audit\nText [PMID:5].\n## Key Findings\n## Confounder\n## Trial Status\n")
    assert vc.main(["--draft", str(draft), "--evidence", str(ev), "--contract", "agents"]) == 0, capsys.readouterr().out


# ---- retractions ----
@pytest.mark.parametrize("meta", [{"update_to": ["retraction"]}, {"updated_by": ["retraction"]}, {"update_to": ["withdrawal"]}])
def test_crossref_retraction_blocks(meta):
    rec = {"citation_id": "DOI:10.1000/x", "verified_via": "crossref", "rtv_verdict": "Supported", "crossref": meta}
    assert any("retract" in e for e in errs("Text [DOI:10.1000/x].", [rec]))
    assert vc.unusable({"retrieved": meta})
    assert vc.unusable({"crossref": {"update_to": ["correction"]}}) is None


def test_verify_doi_flags_retracted_work(monkeypatch):
    msg = {"message": {"title": ["T"], "updated-by": [{"type": "retraction"}]}}
    monkeypatch.setattr(rtv, "get", lambda *a, **k: type("R", (), {"status_code": 200, "json": lambda s: msg})())
    r = rtv.verify_doi("10.1000/x")
    assert r["flags"] == ["RETRACTED"] and r["usable_as_evidence"] is False


ART = """<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID><Article><ArticleTitle>T</ArticleTitle>
<Journal><Title>J</Title><JournalIssue><PubDate><MedlineDate>{}</MedlineDate></PubDate></JournalIssue></Journal></Article>
<CommentsCorrectionsList><CommentsCorrections RefType="RetractionIn"/></CommentsCorrectionsList></MedlineCitation>
</PubmedArticle></PubmedArticleSet>"""


def _xml(monkeypatch, text):
    monkeypatch.setattr(rtv, "get", lambda *a, **k: type("R", (), {"text": text, "content": text.encode(), "status_code": 200})())


def test_registry_check_sees_retraction_links(monkeypatch):
    """A RetractionIn link without the 'Retracted Publication' type: esummary alone misses it."""
    _xml(monkeypatch, ART.format("2019 Jan-Feb"))
    assert vr.check({"key": "k", "pmid": "1"})["retrieved"]["flags"] == ["RETRACTED"]


# ---- pubmed_rtv parsing ----
@pytest.mark.parametrize("md,year", [("1998 Dec-1999 Jan", "1998"), ("Winter 2003", "2003"), ("Spring", "")])
def test_medline_date_year(md, year):
    assert rtv.parse_efetch(ART.format(md))[0]["year"] == year


def test_fulltext_does_not_repeat_nested_sections(monkeypatch):
    _xml(monkeypatch, "<article><body><sec><title>Results</title><p>Outer.</p>"
         "<sec><title>Primary outcome</title><p>Inner.</p></sec><sec><title>Sleep</title><p>Other.</p></sec></sec>"
         "<sec><title>Results</title><p>Second.</p></sec></body></article>")
    s = rtv.fulltext("PMC1", cache=False)["sections"]
    assert s == {"Results": "Outer. Other. Second.", "Primary outcome": "Inner."}


@pytest.mark.parametrize("claim,text,ok", [("12", "a rise of 12.5 ms", False), ("12", "a rise of 12.", True),
                                           ("0.5", "a rise of 0.55 ms", False), ("12.5", "a rise of 12.5 ms", True)])
def test_number_match_is_whole_number(claim, text, ok):
    assert rtv._number_in(claim, text) is ok


# ---- identifiers are validated before a URL or cache path is built ----
@pytest.mark.parametrize("call", [
    lambda: rtv.fetch(["1/../2"]), lambda: rtv.fetch(["12&db=x"]), lambda: rtv.esummary(["abc"]),
    lambda: rtv.fulltext("PMC1/../x"), lambda: rtv.fulltext(pmid="../../x"), lambda: rtv.fulltext("PMC1", pmid="../x"),
    lambda: rtv.verify_doi("10.1000/../../works"), lambda: rtv.verify_doi("not-a-doi"), lambda: rtv.verify_doi("10.1000/a b"),
    lambda: rtv.fetch(["1\n"]),
])
def test_bad_identifiers_never_reach_the_network(call, monkeypatch):
    monkeypatch.setattr(rtv, "get", lambda *a, **k: pytest.fail("network call"))
    with pytest.raises(ValueError):
        call()


def test_cli_reports_bad_identifier(capsys):
    assert rtv.main(["fetch", "--pmids", "abc"]) == 1
    assert "error" in json.loads(capsys.readouterr().err)


# ---- shared brackets ----
@pytest.mark.parametrize("tok", ["[GRADE:Low; PMID:99999999]", "[CEBM:2; PMID:99999999]", "[see PMID:99999999]",
                                 "[REF:good; GRADE:Low; pmid:99999999]"])
def test_fabricated_pmid_cannot_hide_in_a_shared_bracket(tok):
    assert any("99999999" in e for e in errs(f"Text {tok}."))


@pytest.mark.parametrize("tok", ["[PMID:999; GRADE:Low]", "[GRADE:Very low; REF:good]", "[PMID:999; CEBM:2] [GRADE:Low]",
                                 "[REF:unread; GRADE:Low]"])
def test_shared_bracket_carries_citation_and_grade(tok):
    assert not errs(f"Text {tok}.", contract="clinical")


@pytest.mark.parametrize("tok", ["[PMID:999; GRADE:Great]", "[PMID:999; trust me]", "[PMID:999; CEBM:9]"])
def test_unknown_text_in_a_citation_bracket_is_rejected(tok):
    assert any("unrecognized" in e for e in errs(f"Text {tok}."))


# ---- sentence starts and numeric forms ----
@pytest.mark.parametrize("second", ["p < 0.01 for wake.", "z = -1.8 for wake.", "ln(RMSSD) rose 4 ms.", "ln RMSSD rose 4 ms.",
                                    '"Wake" fell 12 min.', "“Wake” fell 12 min.", "ρ = 0.4 overall."])
def test_symbol_and_quote_led_sentences_stand_alone(second):
    assert any("uncited" in e for e in errs(f"Wake fell by 3 [DATA:mad_trial.py]. {second}"))


def test_abbreviation_case_and_lowercase_no():
    assert not errs("HR differed. Approx. 5 bpm lower, Vs. 9 bpm before [DATA:mad_trial.py].")
    assert any("uncited" in e for e in errs("Was it flat [DATA:mad_trial.py]? The answer was no. 12 min of wake went."))


@pytest.mark.parametrize("claim", ["aOR 2.1", "aHR = 1.4", "d = 0.4", "g = −0.4", "rho = 0.3", "ρ = −0.3", "MD −5",
                                   "n ≥ 14", "p ≤ 0.05", "r ≤ 0.2", "OR ≥ 2"])
def test_more_numeric_forms(claim):
    assert any("uncited" in e for e in errs(f"We saw {claim}."))


def test_decades_are_not_seconds():
    assert not errs("Work from the 1990s and 2010s agrees.")
    assert errs("It took 30 s.") and errs("It took 1990 s.")


# ---- DATA tokens and mixed sentences ----
@pytest.mark.parametrize("val,ok", [("mad_trial fake_script", False), ("mad_trial.py extra words", False),
                                    ("scripts/mad_trial", True), ("scripts/mad_trial.py", True), ("scripts/fake", False)])
def test_every_word_in_a_data_token_is_a_script(val, ok):
    assert (not errs(f"Wake fell 12 min [DATA:{val}].")) is ok


@pytest.mark.parametrize("own", ["[DATA:mad_trial.py]", "[DATA:mad_trial.py; REF:unread]"])
def test_own_data_does_not_excuse_an_unchecked_registry_number(own):
    assert any("not checked" in e for e in errs(f"Wake fell 12 min {own} [REF:unread] [GRADE:Low]."))
    assert not errs("Wake fell 12 min [DATA:mad_trial.py]. This may be typical [REF:unread] [GRADE:Low].")


# ---- directives and evidence files ----
@pytest.mark.parametrize("text,bad", [("start baseline", False), ("start routine", False), ("stop machine", False),
                                      ("stop online", False), ("start one", False), ("stop phone", False),
                                      ("stop fluoxetine", True), ("start loratadine", True), ("stop prednisone", True),
                                      ("stop taking your medicine", True)])
def test_directive_needs_a_drug_not_any_ine_word(text, bad):
    assert any("medication directive" in e for e in errs(f"We {text} now.")) is bad


def test_null_records_is_an_empty_bundle(tmp_path, capsys):
    ev, draft = tmp_path / "e.json", tmp_path / "d.md"
    ev.write_text('{"records": null}')
    draft.write_text("## Data Audit\nText.\n## Key Findings\n## Confounder\n## Trial Status\n")
    assert vc.main(["--draft", str(draft), "--evidence", str(ev), "--contract", "agents"]) == 0, capsys.readouterr().out


# ---- Crossref and registry identifiers ----
def _crossref(monkeypatch, **msg):
    seen = []
    monkeypatch.setattr(rtv, "get", lambda url, *a, **k: seen.append(url) or type(
        "R", (), {"status_code": 200, "json": lambda s: {"message": {"title": ["T"], **msg}}})())
    return seen


@pytest.mark.parametrize("msg,flags,usable", [
    ({"updated-by": [{"type": "partial_retraction"}]}, ["RETRACTED"], False),
    ({"relation": {"is-retracted-by": [{"id": "10.1000/y"}]}}, ["RETRACTED"], False),
    ({"updated-by": [{"type": "expression_of_concern"}]}, ["EXPRESSION_OF_CONCERN"], True),   # as in the PubMed path
    ({"updated-by": [{"type": "correction"}]}, [], True)])
def test_crossref_update_types(monkeypatch, msg, flags, usable):
    _crossref(monkeypatch, **msg)
    r = rtv.verify_doi("10.1000/x")
    assert (r["flags"], r["usable_as_evidence"]) == (flags, usable)
    assert (vc.unusable(r) is None) is usable


@pytest.mark.parametrize("prefix", ["", "doi:", "DOI:", "DOI: ", "http://doi.org/", "https://DOI.org/", "https://dx.doi.org/"])
def test_doi_prefixes(prefix):
    assert rtv._doi(prefix + "10.1000/x") == "10.1000/x"


def test_verify_doi_is_guarded_but_real_doi_shapes_pass(monkeypatch):
    seen = _crossref(monkeypatch)
    monkeypatch.setenv("LIT_DENYLIST", "examplesurgeon")
    for bad in ("10.1000/examplesurgeon", "10.1000/a@b.com", "10.1000/2020-01-15"):
        with pytest.raises(rtv.PHIRefused):
            rtv.verify_doi(bad)
    assert not seen
    for real in ("10.1177/0194599811426257", "10.1093/sleep/22.5.667", "10.1016/0002-8703(93)90000-I"):
        assert rtv.verify_doi(real)["verdict"] == "match"


@pytest.mark.parametrize("kw,want", [({"maxdate": "2020"}, ("1800", "2020")), ({"mindate": "2019"}, ("2019", "3000")), ({}, None)])
def test_search_never_drops_a_lone_date(monkeypatch, kw, want):
    seen = []
    monkeypatch.setattr(rtv, "esummary", lambda ids: [])
    monkeypatch.setattr(rtv, "get", lambda url, p: seen.append(p) or type(
        "R", (), {"json": lambda s: {"esearchresult": {"count": "0", "idlist": []}}})())
    rtv.search("sleep", **kw)
    assert (seen[0].get("mindate"), seen[0].get("maxdate")) == (want or (None, None))


def test_registry_pmcid_is_validated_before_any_request(monkeypatch):
    monkeypatch.setattr(vr, "get", lambda *a, **k: pytest.fail("request sent"))
    with pytest.raises(ValueError):
        vr.check({"key": "k", "pmcid": "PMC1 OR SRC:MED"})


# ---- identifiers outside citation brackets, retraction overrides, tokens that must keep passing ----
@pytest.mark.parametrize("text", ["(PMID: 99999999)", "PMID 99999999", "[PMID:99999999 [abstract]]", "[pmid 99999999]",
                                  "NCT09999999", "doi:10.9999/fake", "[Smith 2020](https://doi.org/10.9999/fake)", "PMC9999999",
                                  "https://pubmed.ncbi.nlm.nih.gov/99999999/", "[DOI:10.9999/fake[93]1-I]"])
def test_fabricated_identifier_is_found_wherever_it_stands(text):
    assert any("memory-only" in e for e in errs(f"Trials show benefit {text}."))


def test_resolved_identifiers_in_prose_pass():
    rec = {"citation_id": "PMID:5", "pmcid": "PMC7", "doi": "10.1000/ok", "verified_via": "x", "rtv_verdict": "Supported"}
    assert not errs("As in PMID 5 (PMC7, https://doi.org/10.1000/ok) and PMID: 999.", [rec])


def test_a_retracted_record_cannot_be_cleared():
    good = {"citation_id": "PMID:5", "doi": "10.1000/z", "verified_via": "x", "rtv_verdict": "Supported"}
    bad = {**good, "flags": ["Retracted"]}
    for ev in ([bad, good], [good, bad]):
        assert any("retract" in e.lower() for e in errs("Text [PMID:5].", ev))
    assert any("retract" in e.lower() for e in errs("Text [DOI:10.1000/z].", [bad, {**good, "citation_id": "DOI:10.1000/z"}]))
    assert vc.unusable({"pub_types": ["Retracted Publication"]}) and vc.unusable({"flags": ["HAS_ERRATUM"]}) is None
    reg = {"r": {"key": "r", "pmid": "5", "metadata_status": "verified-pubmed", "claim_status": "supported",
                 "retrieved": {"flags": ["RETRACTED"]}}}
    r = vc.audit("## Data Audit\nText [PMID:5].\n## Key Findings\n## Confounder\n## Trial Status\n", [good], "agents",
                 registry=reg, doc_ids=set())
    assert not r["pass"]


def test_retraction_marked_only_in_the_title(monkeypatch):
    _crossref(monkeypatch, title=["RETRACTED: Sleep and x"])
    assert rtv.verify_doi("10.1000/x")["usable_as_evidence"] is False


@pytest.mark.parametrize("text", ["Wake fell 12 min from Dec. 4 on [DATA:mad_trial.py].", "Wake fell 12 min (Tab. 2) [DATA:mad_trial.py].",
                                  "It fell 5 ms (adj. p = 0.04) [DATA:mad_trial.py].", "It fell at 3 a.m. 5 bpm lower [DATA:mad_trial.py].",
                                  "n = 4 [DATA:trial_power.confirmatory_sets].", "n = 4 [DATA:mad_trial.py, n=4].",
                                  "n = 4 [DATA:mad_trial.py --since x].", "n = 4 [DATA:mad_trial.py and stage_check.py].",
                                  "n = 4 [DATA:`mad_trial.py`].", "See [data: raw] and [Doc: overview](x.md) and [ref: section 2]."])
def test_ordinary_drafts_keep_passing(text):
    assert not errs(text)


def test_old_sici_doi_and_url_form_resolve():
    sici = "10.1002/(SICI)1097-4652(199901)178:1<1::AID-JCP1>3.0.CO;2-J"
    rec = lambda d: {"citation_id": f"DOI:{d}", "verified_via": "x", "rtv_verdict": "Supported"}
    assert not errs(f"Text [DOI:{sici}; CEBM:2].", [rec(sici)])
    assert not errs("Text [DOI:https://doi.org/10.1000/good].", [rec("10.1000/good")])


def test_durations_in_seconds_are_not_decades():
    assert errs("The window was 1800s long.") and not errs("Common in the 1800s and the 2000s.")


# ---- numbers and sentence starts that used to slip through ----
@pytest.mark.parametrize("claim", [
    "a 12-min drop", "a 12-hour gap", "fell 30 percent", "took 12 seconds", "took 12 sec", "rose 12 msec", "3 beats per minute",
    "ran at 12 cm H2O", "8 events per hour", "AHI fell to 14", "AHI (14)", "ISI score of 11", "SpO2 nadir 88", "ODI was 6",
    "OR of 2.1", "hazard ratio of 1.4", "odds ratio 2.0", "HR was 55", "r > 0.4", "β = 0.3", "t = 2.4", "p=1e-4",
    "p-value of 0.03", "Cohen's d of 0.4", "fell thirty percent", "fell twelve minutes", "fell twenty-five minutes"])
def test_more_uncited_numbers_are_caught(claim):
    assert any("uncited" in e for e in errs(f"We saw {claim}."))


@pytest.mark.parametrize("second", ["wake rose 12 min.", "~12 min more wake.", "≥ 12 min more wake.", "Δ was 12 min.", "`x` rose 12 min.",
                                    "_Wake_ rose 12 min.", "± 12 min around it."])
@pytest.mark.parametrize("end", [" [DATA:mad_trial.py].", " (see [DATA:mad_trial.py])."])
def test_nothing_after_a_cited_sentence_borrows_its_citation(second, end):
    assert any("uncited" in e for e in errs(f"Wake fell{end} {second}"))


@pytest.mark.parametrize("end", ['."', ".)", ".**"])
def test_sentence_ends_inside_closing_marks(end):
    assert any("uncited" in e for e in errs(f"(Wake fell [DATA:mad_trial.py]{end} Wake rose 12 min."))


@pytest.mark.parametrize("text", ["Rate ESS and ISI every week.", "Three or 5 people agreed.", 
                                  "Hold the setting, then compare two baselines.", "The HR curve and AHI are described in section 2.",
                                  "We start prone sleep and start borderline cases later.", "See version 2 or 3."])
def test_plain_text_is_not_a_numeric_claim(text):
    assert not errs(text)


def test_gate_is_fast_on_long_blank_runs():
    import time
    t0 = time.monotonic()
    for text in ("HR" + " " * 20000 + "x", "AHI" + " " * 20000 + "x", "\n " * 10000):
        errs(text)
    assert time.monotonic() - t0 < 2
