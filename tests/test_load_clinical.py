import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import load_clinical as lc  # noqa: E402

SAMPLE = {"patient_profile": {"full_name": "Alex Q Sample", "medications_timeline": [{"date": "2023-10-13", "medications": ["X"]}],
                              "care_team": [{"name": "Dr. Jane Doe, MD"}, {"name": "Dr. Bo Lee"}]},
          "documents": [{"doc_id": "pap_2020_01_01_to_01_30", "facility": "Acme Sleep Centre",
                         "daily_chart_series": {"days": [{"date": "2020-02-24", "used": True, "ahi": 6.9}]}}],
          "cross_document_flags": [{"flag_id": "f1"}]}


def test_mac_roman_decoding_and_accessors(tmp_path):
    p = tmp_path / "c.json"
    p.write_bytes(json.dumps(SAMPLE).replace("Centre", "Centre—x").encode("mac_roman"))
    lc.load.cache_clear()
    assert lc.doc_ids(p) == ["pap_2020_01_01_to_01_30"]
    d = lc.pap_daily(p)
    assert str(d.oura_wake_date.iloc[0].date()) == "2020-02-25"
    assert lc.flags(p).flag_id.tolist() == ["f1"]
    terms = lc.denylist_terms(p)
    assert {"Alex", "Sample", "Doe", "Lee"} <= set(terms) and any("Acme" in t for t in terms)
    lc.load.cache_clear()


def test_write_denylist_atomic_0600(tmp_path, monkeypatch):
    import stat
    p = tmp_path / "c.json"
    p.write_text(json.dumps(SAMPLE))
    target = tmp_path / ".oura" / "lit_denylist.txt"
    monkeypatch.setattr(lc, "DENYLIST", target)
    lc.load.cache_clear()
    target.parent.mkdir(mode=0o700)
    target.write_text("stale\n")
    target.chmod(0o644)
    out = lc.write_denylist(p)
    assert out == target
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert "stale" not in target.read_text() and "Doe" in target.read_text().split()
    assert [f.name for f in target.parent.iterdir()] == ["lit_denylist.txt"]  # no temp left behind
    lc.load.cache_clear()


def test_write_denylist_failure_leaves_old_file_and_no_temp(tmp_path, monkeypatch):
    import pytest
    p = tmp_path / "c.json"
    p.write_text(json.dumps(SAMPLE))
    target = tmp_path / ".oura" / "lit_denylist.txt"
    target.parent.mkdir(mode=0o700)
    target.write_text("old\n")
    monkeypatch.setattr(lc, "DENYLIST", target)
    monkeypatch.setattr(lc.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("boom")))
    lc.load.cache_clear()
    with pytest.raises(OSError):
        lc.write_denylist(p)
    assert target.read_text() == "old\n"
    assert [f.name for f in target.parent.iterdir()] == ["lit_denylist.txt"]
    lc.load.cache_clear()
