import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import checkin as CI  # noqa: E402

TODAY = pd.Timestamp("2020-03-10")


def nightly():
    idx = pd.date_range("2020-02-01", "2020-03-10", freq="D", name="day")
    rng = np.random.default_rng(0)
    n = pd.DataFrame({c: rng.normal(50, 5, len(idx)) for c in CI.SNAPSHOT_COLS}, index=idx)
    n["regime"] = "baseline"
    n["is_excluded"] = False
    n["mad_night"] = np.where(idx >= "2020-03-05", 1.0, np.nan)
    n["is_mad_adaptation"] = idx < "2020-03-08"
    n["mad_mm"] = np.where(idx >= "2020-03-05", 1.0, np.nan)
    return n


def test_freshness_flags_stale_and_missing():
    f = CI.freshness({"sleep": pd.DataFrame({"day": ["2020-03-09", "2020-03-10"]}),
                      "daily_activity": pd.DataFrame({"day": ["2020-03-01"]}),
                      "enhanced_tag": pd.DataFrame()}, TODAY)
    assert f["sleep"] == {"latest": "2020-03-10", "days_behind": 0, "stale": False}
    assert f["daily_activity"]["stale"] and f["daily_activity"]["days_behind"] == 9
    assert f["enhanced_tag"]["latest"] is None


def test_snapshot_counts_trial_and_baseline():
    n = nightly()
    clean = pd.Series(n.index < "2020-03-01", index=n.index)
    s = CI.snapshot(n, clean)
    assert len(s["nights"]) == CI.SNAPSHOT_NIGHTS and s["nights"][-1]["day"] == "2020-03-10"
    assert s["trial"] == {"exposed": 6, "adaptation": 3, "steady_clean": 3, "steady_total": 3, "current_mm": 1.0}
    assert set(s["clean_median"]) == set(CI.SNAPSHOT_COLS)


def test_schema_flags_compacts_audit():
    audit = {"summary": {"range": ["2020-03-01", "2020-03-10"], "long_sleep_nights": 10,
                         "bedtime_edit_days": ["2020-03-09"], "days_with_multiple_long_sleep": [],
                         "ppg": {"low_validity_nights(<80% bins)": [], "missing_arrays": []},
                         "hypnogram": {"nights_within_tolerance": 9},
                         "changepoints": [{"field": "algo", "day": "2020-03-05", "from": "v1", "to": "v2"}]}}
    f = CI.schema_flags(audit)
    assert f["bedtime_edit_days"] == ["2020-03-09"] and f["hypnogram_ok"] == "9/10"
    assert f["changepoints"] == ["algo 2020-03-05: v1 -> v2"]


def test_run_isolates_failures_and_compact_renders():
    def boom():
        raise RuntimeError("cache unreadable")
    n = nightly()
    src = dict(freshness=boom, tags=lambda: {"missing": {}, "message": "Tags complete for the last week."},
               schema=lambda: CI.schema_flags({"summary": {"range": None, "long_sleep_nights": 0}}),
               context=lambda: {"ok": False, "problems": ["date `x` missing"]},
               snapshot=lambda: CI.snapshot(n, pd.Series(n.index < "2020-03-01", index=n.index)))
    r = CI.run(src, TODAY)
    assert r["freshness"]["error"].startswith("RuntimeError")
    out = CI.compact(r)
    assert "cache: ERROR" in out and "OUT OF SYNC" in out and "Tags complete" in out
    assert "steady_clean 3" in out and "03-10" in out
    assert len(out.encode()) < 2000


def test_power_line_is_one_line_and_optional():
    rep = {"steady_nights_clean": 3, "steady_nights_total": 5, "metrics": {
        "ln_rmssd": {"current": {"n": 3, "mde_sd": 1.9, "more_nights_for_half_sd": 98}},
        "awake_min": {"current": {"n": 3, "mde_sd": None, "more_nights_for_half_sd": 60}}}}
    pw = CI.power_summary(rep)
    n = nightly()
    base = dict(freshness=lambda: {}, tags=lambda: {"missing": {}, "message": "ok"},
                schema=lambda: CI.schema_flags({"summary": {}}), context=lambda: {"ok": True},
                snapshot=lambda: CI.snapshot(n, pd.Series(n.index < "2020-03-01", index=n.index)))
    without = CI.compact(CI.run(base, TODAY))
    with_power = CI.compact(CI.run({**base, "power": lambda: pw}, TODAY))
    assert len(with_power.splitlines()) - len(without.splitlines()) == 1
    assert "power: clean steady n=3" in with_power and "ln_rmssd MDE 1.90 SD, +98" in with_power and "n/a" in with_power


def uars_nightly():
    idx = pd.date_range("2020-02-01", "2020-03-10", freq="D", name="day")
    rng = np.random.default_rng(1)
    k = len(idx)
    n = pd.DataFrame({"awake_min": rng.normal(90, 15, k), "late_wake_min": rng.normal(30, 8, k),
                      "efficiency": rng.normal(80, 3, k), "restless_periods": rng.normal(250, 30, k),
                      "brief_wakes_30s": rng.normal(33, 5, k), "lowest_hr": rng.normal(60, 2, k),
                      "rem_hr_surge": rng.normal(9, 2, k), "average_hrv": rng.normal(16, 2, k),
                      "hrv_h2_minus_h1_ln": rng.normal(0.1, 0.1, k), "tib_min": rng.normal(480, 30, k),
                      "active_cal_tminus1": rng.normal(400, 80, k), "is_weekend": idx.day_of_week >= 5}, index=idx)
    dev = idx >= "2020-03-02"
    n["mad_mm"] = np.where(dev, np.where(idx >= "2020-03-06", 2.0, 1.0), np.nan)
    n["mad_night"] = np.where(dev, 1.0, np.nan)
    n["is_mad_adaptation"] = dev
    n["is_post_travel_washout"] = False
    n["is_excluded"] = False
    n.loc[dev, "brief_wakes_30s"] += 20
    for c, v in (("groggy", 3.0), ("energy", 4.0)):
        n[c] = np.where(dev, v, np.nan)
    n["ess"] = np.nan
    n.loc["2020-03-07", "ess"] = 9.0
    n["jaw"] = np.nan
    n.loc["2020-03-09":"2020-03-10", "jaw"] = 2.0
    return n


def test_uars_scorecard_fields_and_rendering():
    n = uars_nightly()
    clean = pd.Series(n.index < "2020-03-01", index=n.index)
    u = CI.uars_scorecard(n, clean, circadian={"stabilized": False})
    g = u["gate"]
    assert g["mm"] == 2.0 and g["steady_clean"] == g["steady_total"] == 0 and g["adaptation"] == 5 and g["power"] == "anecdotal"
    assert u["symptoms"]["ess"] == {"value": 9.0, "day": "2020-03-07"}
    assert u["symptoms"]["jaw"]["latest"] == 2.0 and u["symptoms"]["jaw"]["step_max"] == 2.0
    assert u["symptoms"]["jaw"]["alert"]
    assert u["continuity"]["brief_wakes_30s"]["clean_pct"] > 90
    assert set(u["continuity"]["adj_delta"]) == {"awake_min", "late_wake_min", "efficiency"}
    assert set(u["autonomic"]["adj_delta"]) == {"lowest_hr", "rem_hr_surge"}
    assert u["autonomic"]["hrv_floor_ms"] is not None
    assert "not interpretable yet" in u["direction"]
    r = {"today": "2020-03-10", "uars": u}
    text = CI.compact(r)
    lines = [l for l in text.splitlines() if l.startswith("uars")]
    assert 3 <= len(lines) <= 6 and any("JAW ALERT" in l for l in lines)
    assert json.loads(json.dumps(r, default=str))["uars"]["gate"]["power"] == "anecdotal"


def test_uars_per_night_autonomic_deltas():
    n = uars_nightly()
    clean = pd.Series(n.index < "2020-03-01", index=n.index)
    u = CI.uars_scorecard(n, clean, circadian={"stabilized": False})
    pn = u["autonomic"]["per_night"]
    assert list(pn) == ["2020-03-08", "2020-03-09", "2020-03-10"]
    assert set(pn["2020-03-10"]) == {"lowest_hr", "rem_hr_surge", "average_hrv", "hrv_h2_minus_h1_ln"}
    from mad_trial import adjusted_deviation
    ref, sel = n[clean], n.loc[["2020-03-10"]]
    want = adjusted_deviation(ref, sel, "rem_hr_surge").adj_delta.iloc[0]
    assert pn["2020-03-10"]["rem_hr_surge"] == round(float(want), 1)
    line = [l for l in CI.uars_lines(u) if l.startswith("uars per-night")]
    assert len(line) == 1 and "03-08" in line[0] and "03-10" in line[0] and "low_hr/rem_surge/hrv/h2-h1" in line[0]
    n2 = n.drop(columns=["hrv_h2_minus_h1_ln"])
    pn2 = CI.uars_scorecard(n2, clean, None)["autonomic"]["per_night"]
    assert "hrv_h2_minus_h1_ln" not in pn2["2020-03-10"]
    assert "-" in [l for l in CI.uars_lines(CI.uars_scorecard(n2, clean, None)) if l.startswith("uars per-night")][0]


def test_uars_scorecard_without_device_nights_or_ratings():
    n = uars_nightly().drop(columns=["groggy", "energy", "ess", "jaw"])
    n["mad_mm"] = np.nan
    u = CI.uars_scorecard(n, pd.Series(True, index=n.index), circadian=None)
    assert u == {"skip": "no device nights yet"}
    assert CI.compact({"today": "2020-03-10", "uars": u}).splitlines()[-1].startswith("uars: no device nights")
    u2 = CI.uars_scorecard(uars_nightly().drop(columns=["groggy", "energy", "ess", "jaw"]),
                           pd.Series(uars_nightly().index < "2020-03-01", index=uars_nightly().index), None)
    assert u2["symptoms"]["groggy"] is None and u2["symptoms"]["jaw"]["latest"] is None
    assert "uars" in CI.compact({"today": "2020-03-10", "uars": u2})


def test_compact_stays_under_size_cap():
    n = uars_nightly()
    clean = pd.Series(n.index < "2020-03-01", index=n.index)
    r = {"today": "2020-03-10", "freshness": {}, "tags": {"message": "Tags complete for the last week."},
         "schema": {}, "context": {"ok": True}, "snapshot": CI.snapshot(nightly(), clean),
         "uars": CI.uars_scorecard(n, clean, {"stabilized": False})}
    assert len(CI.compact(r).encode()) <= CI.COMPACT_MAX_BYTES


def scorecard(n, **kw):
    return CI.uars_scorecard(n, pd.Series(n.index < "2020-03-01", index=n.index), {"stabilized": True}, **kw)


def test_hrv_floor_ignores_flagged_and_low_signal_nights():
    n = uars_nightly()
    n["average_hrv"] = 16.0
    n["is_step_confounded"] = n["ppg_low_validity"] = False
    n.loc["2020-03-07", "average_hrv"] = 4.0
    assert scorecard(n)["autonomic"]["hrv_floor_ms"] == 12.0           # an ordinary low night still counts
    for flag in ("is_step_confounded", "ppg_low_validity"):
        m = n.copy()
        m.loc["2020-03-07", flag] = True
        u = scorecard(m)
        assert u["autonomic"]["hrv_floor_ms"] == 16.0 and "hrv_floor" not in u["direction"]


def test_power_gate_counts_only_clean_steady_nights():
    n = uars_nightly()
    n.loc["2020-02-28":, "mad_mm"] = 2.0                               # 12 nights on one setting
    n["is_mad_adaptation"] = False
    n["is_step_confounded"] = False
    g = scorecard(n)["gate"]
    assert (g["steady_clean"], g["steady_total"], g["power"]) == (12, 12, "preliminary")
    n.loc["2020-03-01":"2020-03-06", "is_step_confounded"] = True
    u = scorecard(n)
    assert (u["gate"]["steady_clean"], u["gate"]["steady_total"], u["gate"]["power"]) == (6, 12, "anecdotal")
    assert "not interpretable yet" in u["direction"] and "steady 6 clean (12 total)" in CI.uars_lines(u)[0]


def test_symptom_changes_replace_the_no_baseline_text():
    n = uars_nightly().drop(columns=["jaw"])
    assert "no ESS/ISI change to show yet" in scorecard(n)["direction"]
    n["isi"] = np.nan
    n.loc["2020-03-09", "ess"] = 6.0
    n.loc[["2020-03-02", "2020-03-09"], "isi"] = [15.0, 11.0]
    u = scorecard(n, baselines={"isi": {"value": 12, "when": "2019-08"}})
    assert u["symptoms"]["ess"]["vs_last"] == -3 and "vs_pre_device" not in u["symptoms"]["ess"]
    assert u["symptoms"]["isi"]["vs_last"] == -4 and u["symptoms"]["isi"]["vs_pre_device"] == -1
    assert "symptoms ESS -3, ISI -4 vs last, ISI -1 vs pre-device" in u["direction"]


def test_shown_only_metrics_never_move_the_direction():
    n = uars_nightly().drop(columns=["jaw"])
    before = scorecard(n)["direction"]
    rng = np.random.default_rng(4)
    dev = n.index >= "2020-03-02"
    for c in ("mid_wake_min", "tst_min", "rem_bout_surge_mean"):
        n[c] = rng.normal(50, 5, len(n)) + 100 * dev
    n["hrv_last2h_minus_mid_ln"] = 0.05
    u = scorecard(n)
    assert u["direction"] == before
    assert u["continuity"]["adj_delta"]["mid_wake_min"] > 50 and u["autonomic"]["adj_delta"]["rem_bout_surge_mean"] > 50
    text = "\n".join(CI.uars_lines(u))
    assert "mid_wake +" in text and "tst +" in text and "bout_surge +" in text and "last2h +0.05" in text


def test_section_error_is_printed_without_reimporting_the_module(monkeypatch):
    for mod in ("latent_factors", "weekly_shift"):
        monkeypatch.setitem(sys.modules, mod, None)                    # importing it now raises ImportError
    out = CI.compact({"today": "2020-03-10", "latent": {"error": "ImportError: x"}, "weekly": {"error": "ImportError: y"}})
    assert "latent: ERROR ImportError: x" in out and "weekly: ERROR ImportError: y" in out


def test_every_steady_count_uses_the_same_clean_definition():
    from trial_power import steady_mask
    n = uars_nightly()
    n["is_mad_adaptation"] = n["is_step_confounded"] = False
    n.loc["2020-03-07":"2020-03-08", "is_step_confounded"] = True      # 5 nights at 2 mm, 4 at 1 mm
    trial = CI.snapshot(n)["trial"]
    assert (trial["steady_clean"], trial["steady_total"]) == (7, 9)
    assert (steady_mask(n).sum(), steady_mask(n, flagged=True).sum()) == (7, 9)
    g = scorecard(n)["gate"]                                            # the scorecard gate is per setting
    assert (g["steady_clean"], g["steady_total"]) == (3, 5)


def test_gate_counts_only_main_test_nights_when_a_start_is_set():
    n = uars_nightly()
    n.loc["2020-02-28":, "mad_mm"] = 2.0
    n["is_mad_adaptation"] = n["is_step_confounded"] = False
    assert scorecard(n)["gate"]["power"] == "preliminary"              # 12 steady nights, no start configured
    u = scorecard(n, confirm_start=pd.Timestamp("2020-03-08"))
    assert u["gate"]["primary"] == {"n": 3, "target": 14, "start": "2020-03-08"} and u["gate"]["steady_clean"] == 12
    assert u["gate"]["power"] == "anecdotal" and "not interpretable yet" in u["direction"]
    assert "main test 3/14 from 03-08" in CI.uars_lines(u)[0]


def test_scorecard_steady_count_drops_excluded_nights():
    n = uars_nightly()
    n["is_mad_adaptation"] = False
    n.loc["2020-03-10", "is_excluded"] = True
    g = scorecard(n)["gate"]
    assert (g["steady_clean"], g["steady_total"]) == (4, 4)


def test_no_circadian_gate_is_not_called_unstabilized():
    n = uars_nightly()
    n.loc["2020-02-28":, "mad_mm"] = 2.0
    n["is_mad_adaptation"] = False
    clean = pd.Series(n.index < "2020-02-28", index=n.index)
    for gate in (None, {"skip": True}):
        assert "not interpretable" not in CI.uars_scorecard(n, clean, gate)["direction"]
    assert "not interpretable" in CI.uars_scorecard(n, clean, {"stabilized": False})["direction"]


def test_power_and_circadian_errors_are_printed():
    out = CI.compact({"today": "2020-03-10", "power": {"error": "KeyError: x"}, "circadian": {"error": "ValueError: y"}})
    assert "power: ERROR KeyError: x" in out and "circadian: ERROR ValueError: y" in out


def test_power_line_shows_the_main_test_count():
    pw = CI.power_summary({"steady_nights_clean": 9, "primary": {"n": 2, "target": 14},
                           "metrics": {"lowest_hr": {"current": {"mde_sd": 2.0, "more_nights_for_half_sd": 60}}}})
    out = CI.compact({"today": "2020-03-10", "power": pw})
    assert "power: main test n=2/14" in out and "n=9" not in out and "low_hr MDE 2.00 SD, +60" in out


def test_main_posts_only_live_runs_and_fails_on_context_errors(monkeypatch, capsys):
    import agent_board
    posts = []
    monkeypatch.setattr(agent_board, "post_safe", lambda *a, **k: posts.append(a))
    monkeypatch.setattr(CI, "default_sources", lambda today: {})
    result = {"today": "2020-03-10", "context": {"ok": True}, "x": float("nan")}
    monkeypatch.setattr(CI, "run", lambda s, t: result)
    assert CI.main([]) == 0 and len(posts) == 1
    capsys.readouterr()
    assert CI.main(["--json"]) == 0 and CI.main(["--today", "2020-03-10"]) == 0 and len(posts) == 1
    assert json.loads(capsys.readouterr().out.split("check-in")[0])["x"] is None
    CI.main(["--today", "2020-03-10", "--post"])
    assert len(posts) == 2
    result["context"] = {"error": "ValueError: bad"}
    assert CI.main(["--json"]) == 1


def test_default_sources_share_one_build_and_pass_ring_snapshots(monkeypatch):
    import build_nightly
    builds, rings = [], []
    monkeypatch.setattr(build_nightly, "build", lambda: builds.append(1) or uars_nightly())
    monkeypatch.setattr("latent_factors.load_frozen", lambda: None)
    src = CI.default_sources(TODAY)
    for k in ("snapshot", "power", "latent"):
        src[k]()
    assert len(builds) == 1
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / ".agents/skills/oura-biometric-validator/scripts"))
    import _oura_io
    import audit_oura_schema
    monkeypatch.setattr(_oura_io, "load_endpoint", lambda ep, src=None: ([], [ep]))
    monkeypatch.setattr(audit_oura_schema, "audit", lambda sleep, ring, start: rings.append(ring) or {})
    src["schema"]()
    assert rings == [["ring_configuration"]]


def test_snapshot_steady_counts_match_the_shared_mask_and_missing_wake_flags_are_ignored():
    from masks import steady_mask
    n = nightly().assign(tag_woke_thirsty=np.nan, is_step_confounded=np.nan, is_post_travel_washout=False)
    n.loc[n.index[-1], ["tag_woke_thirsty", "is_step_confounded"]] = 1.0
    n.loc[n.index[-2], "is_post_travel_washout"] = True
    s = CI.snapshot(n)
    assert (s["trial"]["steady_clean"], s["trial"]["steady_total"]) == (1, 2)
    assert s["trial"]["steady_clean"] == steady_mask(n).sum()
    assert [r.get("wake_reasons") for r in s["nights"][-2:]] == [None, ["thirst"]]


@pytest.mark.parametrize("ctx,text", [({"error": "ValueError: x"}, "CONTEXT CHECK FAILED"),
                                      ({"ok": False}, "CONTEXT OUT OF SYNC"), ({"ok": True}, "")])
def test_board_summary_names_a_failed_context_check(ctx, text):
    s = CI.board_summary({"today": "2020-03-10", "context": ctx})
    assert (text in s) if text else "CONTEXT" not in s
