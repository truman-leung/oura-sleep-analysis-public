import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import load_clinical as lc  # noqa: E402

SAMPLE = {"patient_profile": {"full_name": "Alex Q Sample", "medications_timeline": [{"date": "2020-01-15", "medications": ["X"]}],
                              "care_team": [{"name": "Dr. Jane Doe, MD"}, {"name": "Dr. Bo Lee"}]},
          "documents": [{"doc_id": "pap_2020_01_01_to_01_30", "facility": "Acme Sleep Centre",
                         "daily_chart_series": {"days": [{"date": "2020-02-24", "used": True, "ahi": 6.9}]}}],
          "cross_document_flags": [{"flag_id": "f1"}]}


def test_mac_roman_decoding_and_accessors(tmp_path):
    p = tmp_path / "c.json"
    p.write_bytes(json.dumps(SAMPLE).replace("Centre", "Centre—x").encode("mac_roman"))
    assert lc.doc_ids(p) == ["pap_2020_01_01_to_01_30"]
    d = lc.pap_daily(p)
    assert str(d.oura_wake_date.iloc[0].date()) == "2020-02-25"
    assert lc.flags(p).flag_id.tolist() == ["f1"]
    terms = lc.denylist_terms(p)
    assert {"Alex", "Sample", "Doe", "Lee"} <= set(terms) and any("Acme" in t for t in terms)


def test_write_denylist_atomic_0600(tmp_path, monkeypatch):
    import stat
    p = tmp_path / "c.json"
    p.write_text(json.dumps(SAMPLE))
    target = tmp_path / ".oura" / "lit_denylist.txt"
    monkeypatch.setattr(lc, "DENYLIST", target)
    target.parent.mkdir(mode=0o700)
    target.write_text("stale\n")
    target.chmod(0o644)
    out = lc.write_denylist(p)
    assert out == target
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert "stale" not in target.read_text() and "Doe" in target.read_text().split()
    assert [f.name for f in target.parent.iterdir()] == ["lit_denylist.txt"]  # no temp left behind


def test_write_denylist_failure_leaves_old_file_and_no_temp(tmp_path, monkeypatch):
    import pytest
    p = tmp_path / "c.json"
    p.write_text(json.dumps(SAMPLE))
    target = tmp_path / ".oura" / "lit_denylist.txt"
    target.parent.mkdir(mode=0o700)
    target.write_text("old\n")
    monkeypatch.setattr(lc, "DENYLIST", target)
    monkeypatch.setattr(lc.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError):
        lc.write_denylist(p)
    assert target.read_text() == "old\n"
    assert [f.name for f in target.parent.iterdir()] == ["lit_denylist.txt"]


def _with(tmp_path, **doc):
    j = json.loads(json.dumps(SAMPLE))
    j["documents"][0].update(doc)
    p = tmp_path / "c.json"
    p.write_text(json.dumps(j))
    return j, p


def test_denylist_covers_document_people_ids_and_places(tmp_path):
    j, p = _with(tmp_path, interpreting_physician="Dr Ann Interp MD", referring_physician="Dr. Bob Refer",
                 surgeon="Dr. Cy O'Knife, MD, FRCSC", consultant="Dee Consul, MD", recording_tech="Tekka (RST 2)",
                 scoring_tech="Skorra", addressee="Dr. Ed Dressee", cc=["Dr. Flo Copyto", "Dr G. Second"],
                 dme_provider="Sleep Zephyr CPAP Care Inc, 1 Example Way", facility="Quartz Sleep Centre / Quartz Sleep Lab",
                 file_number="12-3456-7890A")
    j["patient_profile"].update(dob="1970-03-04", phn="9000 000 001")
    p.write_text(json.dumps(j))
    terms = set(lc.denylist_terms(p))
    assert {"Interp", "Refer", "O'Knife", "Consul", "Tekka", "Skorra", "Dressee", "Copyto", "Second",
            "Zephyr", "Quartz", "Quartz Sleep Centre", "12-3456-7890A", "1234567890A", "9000 000 001", "9000000001",
            "1970-03-04", "March 4, 1970"} <= terms
    # ordinary words would block real literature searches; "MD" is not a name
    assert not {"sleep", "cpap", "centre", "care", "lab", "md", "inc"} & {t.lower() for t in terms}
    # the guard matches \\bterm\\b, so a term edged with punctuation would never match
    assert all(t[0].isalnum() and t[-1].isalnum() for t in terms)


def test_denylist_covers_places_codes_serials_and_referrals(tmp_path):
    j, p = _with(tmp_path, subject_code="12345Q", device={"model": "M", "serial_number": "99900011122"},
                 candidacy_and_plan={"referrals_made": [{"provider": "Dr. Gus Referred"}, {"provider": "Zinc Sleep Clinic"}]})
    j["patient_profile"]["care_team"] = [{"name": "Dr. Jane Doe", "location": "Exampleton, ON"}, {"name": "Bo", "location": None}]
    p.write_text(json.dumps(j))
    assert {"12345Q", "99900011122", "Referred", "Zinc", "Exampleton"} <= set(lc.denylist_terms(p))


def test_ordinary_words_in_a_clinic_name_are_not_denied_alone(tmp_path):
    _, p = _with(tmp_path, facility="Breathe Well Sleep Clinic, 1 Example Way")
    terms = set(lc.denylist_terms(p))
    assert "Breathe Well Sleep Clinic" in terms and not {"breathe", "well"} & {t.lower() for t in terms}


def test_denylist_skips_redacted_placeholders_and_missing_fields(tmp_path):
    j, p = _with(tmp_path, facility=None, cc=None)
    j["patient_profile"].update(dob=None, phn="[REDACTED]")
    p.write_text(json.dumps(j))
    assert not any("REDACT" in t.upper() for t in lc.denylist_terms(p))


def test_load_result_is_not_shared_between_callers(tmp_path):
    _, p = _with(tmp_path)
    lc.load(p)["documents"].clear()
    assert lc.doc_ids(p) == ["pap_2020_01_01_to_01_30"]


def test_pap_daily_without_series_raises_clear_error(tmp_path):
    import pytest
    _, p = _with(tmp_path, doc_id="psg_1")
    with pytest.raises(ValueError, match="daily_chart_series"):
        lc.pap_daily(p)


def test_write_denylist_tightens_an_existing_open_folder(tmp_path, monkeypatch):
    import stat
    _, p = _with(tmp_path)
    monkeypatch.setattr(lc, "DENYLIST", tmp_path / ".oura" / "lit_denylist.txt")
    (tmp_path / ".oura").mkdir(mode=0o755)
    lc.write_denylist(p)
    assert stat.S_IMODE((tmp_path / ".oura").stat().st_mode) == 0o700


def test_short_and_ordinary_surnames_are_covered_by_the_full_name(tmp_path):
    _, p = _with(tmp_path, interpreting_physician="Dr. Wei Li", surgeon="Dr. Jane West", consultant="John Smithe III",
                 addressee="Dr. A. Fennick / Dr. B. Jonesy", facility="sleep centre willowbrook")
    terms = set(lc.denylist_terms(p))
    assert {"Wei Li", "Jane West", "Smithe", "Fennick", "Jonesy", "sleep centre willowbrook"} <= terms
    assert not {"Wei", "III"} & terms
