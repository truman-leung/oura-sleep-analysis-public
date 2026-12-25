import json
import math

import numpy as np
import pandas as pd
import pytest

from skillpaths import add

add("sleep-phenotype-clinician")
add("oura-biometric-validator")
import bayesian_updater as bu  # noqa: E402
import parse_oura_v2 as po  # noqa: E402


def test_bayes_independent_and_natural_frequency():
    r = bu.update(0.10, [4.0, 2.0])
    odds = 0.1 / 0.9 * 8
    assert r["posterior_independent"] == round(odds / (1 + odds), 4)
    assert "in 100" in r["natural_frequency"]


def test_bayes_correlated_group_keeps_strongest_only():
    r = bu.update(0.2, [3.0, 2.0, 0.5], ["a", "b", "c"], ["oura", "oura", "oscar"])
    assert r["warnings"] and "oura" in r["warnings"][0]
    odds = 0.25 * 3.0 * 0.5
    assert r["posterior_conservative"] == round(odds / (1 + odds), 4)
    assert r["posterior_conservative"] < r["posterior_independent"]


@pytest.mark.parametrize("prior,dlrs", [(0, [2]), (1, [2]), (0.5, [0]), (0.5, [-1]), (0.5, [math.inf]), (0.5, [])])
def test_bayes_rejects_invalid(prior, dlrs):
    with pytest.raises(ValueError):
        bu.update(prior, dlrs)


def _night(day, tst_h=7.0, phases=None, hrv=20, rhr=55, kind="long_sleep", reason="foreground_sleep_analysis"):
    phases = phases or ("2" * 40 + "1" * 12 + "3" * 18 + "4" * 14)
    c = {k: phases.count(k) * 300 for k in "1234"}
    return {"day": day, "type": kind, "sleep_phase_5_min": phases, "deep_sleep_duration": c["1"],
            "light_sleep_duration": c["2"], "rem_sleep_duration": c["3"], "awake_time": c["4"],
            "total_sleep_duration": tst_h * 3600, "average_hrv": hrv, "lowest_heart_rate": rhr,
            "sleep_algorithm_version": "v2", "sleep_analysis_reason": reason,
            "readiness": {"temperature_deviation": 0.0}}


def test_oura_audit_statuses_and_flags(tmp_path):
    rows = [_night(f"2020-01-{d:02d}") for d in range(1, 29)]
    rows.append(_night("2020-01-30", reason="bedtime_edit"))
    rows.append(_night("2020-01-31", kind="late_nap", tst_h=0.5))
    rows.append(_night("2020-02-01", kind="rest"))
    rows.append(_night("2020-02-02", tst_h=2.5))
    p = tmp_path / "sleep.json"
    p.write_text(json.dumps({"data": rows}))
    out = po.audit(po.load_input(p), pd.Timestamp("2020-02-04").date(), 10, hardware="gen4",
                   today=pd.Timestamp("2020-02-04").date())
    st = {d["day"]: d["status"] for d in out["days"]}
    assert st["2020-01-31"] == "naps_only"
    assert st["2020-02-01"] == "missing"          # rest record is dropped
    assert st["2020-02-03"] == "not_yet_synced"
    assert out["summary"]["bedtime_edit_days"] == ["2020-01-30"]
    assert "2020-02-02" in out["summary"]["spo2_unreadable_days"]  # TST < 3 h
    assert out["summary"]["phase_code_mapping"]["mapping_ok"] is True


def test_oura_mapping_check_catches_inverted_codes():
    rows = []
    for i in range(20):
        r = _night(f"2020-01-{i + 1:02d}", phases="2" * 40 + "1" * (5 + i % 3) + "3" * 18 + "4" * (25 + i % 4))
        r["sleep_phase_5_min"] = r["sleep_phase_5_min"].translate(str.maketrans("14", "41"))
        rows.append(r)
    res = po.mapping_check(pd.DataFrame(rows))
    assert res["mapping_ok"] is False and res["best_mapping"]["1"] == "awake"


def test_zscore_uses_only_prior_days():
    idx = pd.date_range("2020-01-02", periods=40)
    s = pd.Series(np.r_[np.full(39, 60.0) + np.tile([0, 1], 20)[:39], 70.0], index=idx)
    z = po.zscores(s, 30)
    assert z.iloc[-1] > 10  # the spike is not part of its own baseline


def test_duplicate_long_sleep_keeps_longest_time_in_bed(tmp_path):
    # Two long_sleep records on one day: the longer in-bed period wins even with less sleep.
    a = _night("2020-01-11", tst_h=6.0, hrv=30)
    a["time_in_bed"] = 9 * 3600
    b = _night("2020-01-11", tst_h=6.5, hrv=15)
    b["time_in_bed"] = 7 * 3600
    for order in ([a, b], [b, a]):
        p = tmp_path / "sleep.json"
        p.write_text(json.dumps({"data": order}))
        out = po.audit(po.load_input(p), pd.Timestamp("2020-01-11").date(), 1, hardware="gen4",
                       today=pd.Timestamp("2020-02-02").date())
        row = out["days"][0]
        assert row["status"] == "long_sleep" and row["tst_h"] == 6.0


def test_duplicate_long_sleep_falls_back_without_time_in_bed(tmp_path):
    rows = [_night("2020-01-11", tst_h=5.0), _night("2020-01-11", tst_h=7.0)]
    p = tmp_path / "sleep.json"
    p.write_text(json.dumps({"data": rows}))
    out = po.audit(po.load_input(p), pd.Timestamp("2020-01-11").date(), 1, hardware="gen4",
                   today=pd.Timestamp("2020-02-02").date())
    assert out["days"][0]["tst_h"] == 7.0


def test_audit_survives_missing_values(tmp_path):
    rows = [_night("2020-01-10"), _night("2020-01-11"), _night("2020-01-12")]
    rows[0]["total_sleep_duration"] = None
    rows[1]["sleep_phase_5_min"] = None
    rows[1]["sleep_algorithm_version"] = None
    p = tmp_path / "sleep.json"
    p.write_text(json.dumps({"data": rows}))
    act = pd.DataFrame({"day": ["2020-01-08", "2020-01-09"], "non_wear_time": [np.nan, 20 * 3600.0]})
    d = pd.Timestamp("2020-01-12").date()
    out = po.audit(po.load_input(p), d, 5, hardware="gen4", activity=act, today=pd.Timestamp("2020-02-01").date())
    days = {r["day"]: r for r in out["days"]}
    assert days["2020-01-08"]["status"] == "missing" and "non_wear_h" not in days["2020-01-08"]
    assert days["2020-01-09"]["status"] == "not_worn"
    assert days["2020-01-10"]["tst_h"] is None and days["2020-01-10"]["spo2_readable"] is False
    assert days["2020-01-11"]["phase_ok"] is None
    json.dumps(out, default=str, allow_nan=False)
