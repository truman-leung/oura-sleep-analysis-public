import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import math  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

import trial_power as tp  # noqa: E402


def _daily(values, start="2020-01-01"):
    idx = pd.date_range(start, periods=len(values), freq="D")
    return pd.Series(values, index=idx, dtype=float)


def _ar1(n, rho, seed=12345):
    rng = np.random.default_rng(seed)
    x = np.empty(n)
    x[0] = rng.normal()
    eps = rng.normal(size=n) * math.sqrt(1 - rho**2)
    for t in range(1, n):
        x[t] = rho * x[t - 1] + eps[t]
    return x


def test_lag1_recovers_ar1_rho():
    s = _daily(_ar1(400, 0.5))
    assert abs(tp.lag1_contiguous(s) - 0.5) <= 0.1


def test_lag1_ignores_gapped_pairs():
    # Every other calendar day: no contiguous pairs at all, so rho1 must be undefined.
    s = pd.Series(np.arange(10, dtype=float), index=pd.date_range("2020-01-01", periods=10, freq="2D"))
    assert math.isnan(tp.lag1_contiguous(s))


def test_lag1_gap_matches_manual_contiguous_pairs():
    x = _ar1(60, 0.6, seed=7)
    s = _daily(x).drop(pd.Timestamp("2020-01-30"))  # one missing day breaks two pairs
    full = _daily(x)
    got = tp.lag1_contiguous(s)
    # Manual: pairs (t, t+1day) where both days exist, centred on the full-series mean of s.
    vals = s.copy()
    pairs_x, pairs_y = [], []
    for d, v in vals.items():
        nxt = d + pd.Timedelta(days=1)
        if nxt in vals.index:
            pairs_x.append(v)
            pairs_y.append(vals[nxt])
    mu, var = vals.mean(), vals.var(ddof=0)
    manual = np.mean((np.array(pairs_x) - mu) * (np.array(pairs_y) - mu)) / var
    assert got == pytest.approx(manual)
    assert full.size == 60


def test_vif_clamps_high_rho():
    assert tp.clamp_rho(0.95) == pytest.approx(0.9)
    assert tp.vif(0.95) == pytest.approx(tp.vif(0.9)) == pytest.approx(19.0)


def test_vif_negative_rho_is_one():
    assert tp.vif(-0.3) == 1.0
    assert tp.vif(-0.9) == 1.0  # clamped to -0.5, still no inflation
    assert tp.vif(float("nan")) == 1.0


def test_n_per_arm_known_value():
    r = tp.n_per_arm(0.5, alpha=0.05, power=0.80, vif=1.0)
    assert r["naive"] == 63
    assert r["adjusted"] == 63


def test_n_per_arm_inflates_with_vif():
    r = tp.n_per_arm(0.5, vif=3.0)
    assert r["adjusted"] == math.ceil(r["naive"] * 3.0)


def test_mde_decreases_with_n_and_increases_with_vif():
    assert tp.mde(10) > tp.mde(20) > tp.mde(40)
    assert tp.mde(20, vif=3.0) > tp.mde(20, vif=1.0)


def test_mde_at_computed_n_is_close_to_target():
    n = tp.n_per_arm(0.5)["naive"]
    assert tp.mde(n) == pytest.approx(0.5, abs=0.01)


def test_mde_degenerate_n_is_nan():
    assert math.isnan(tp.mde(0))


def test_abab_plan_order_and_minimum_block():
    p = tp.abab_plan(20)  # per block = max(7, ceil(20/2)) = 10
    assert [b["block"] for b in p["blocks"]] == ["A1", "B1", "A2", "B2"]
    assert [b["device"] for b in p["blocks"]] == ["off", "on", "off", "on"]
    assert all(b["nights"] >= tp.MIN_BLOCK_NIGHTS for b in p["blocks"])
    assert p["per_block_nights"] == 10
    assert p["per_arm_nights"] == 20
    # Gaps: A1 washout 3 (start on device), B1 re-adapt 7, A2 washout 3, B2 re-adapt 7.
    assert [b["gap_before"] for b in p["blocks"]] == [3, 7, 3, 7]
    assert p["transition_nights"] == 20
    assert p["total_days"] == 60
    starts = [b["steady_start"] for b in p["blocks"]]
    assert starts == sorted(starts)


def test_abab_plan_minimum_block_when_small_target():
    p = tp.abab_plan(4)
    assert p["per_block_nights"] == tp.MIN_BLOCK_NIGHTS


def _synthetic_nightly(n_days=120, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2020-01-01", periods=n_days, freq="D")
    df = pd.DataFrame(index=idx)
    df["ln_rmssd"] = 3.5 + 0.1 * rng.standard_normal(n_days)
    df["lowest_hr"] = 50 + 2 * rng.standard_normal(n_days)
    df["awake_min"] = 40 + 10 * rng.standard_normal(n_days)
    df["efficiency"] = 85 + 3 * rng.standard_normal(n_days)
    df["late_wake_min"] = 20 + 5 * rng.standard_normal(n_days)
    df["mad_mm"] = np.where(np.arange(n_days) >= 90, 2.0, np.nan)
    df["is_excluded"] = False
    df["is_temp_outlier"] = False
    df["is_mad_adaptation"] = False
    df["is_post_travel_washout"] = False
    return df


def test_report_compact_output_is_small_and_complete():
    nightly = _synthetic_nightly()
    r = tp.report(nightly, ("2020-01-01", "2020-03-15"), plan=True)
    assert r["baseline_nights"] == 75
    assert r["steady_nights_clean"] == r["steady_nights_total"] == 30
    text = tp.render_compact(r)
    assert len(text.encode()) < 2000
    assert "ln_rmssd" in text and "ABAB plan" in text


def test_report_handles_missing_metric_column():
    nightly = _synthetic_nightly().drop(columns=["efficiency"])
    r = tp.report(nightly, ("2020-01-01", "2020-03-15"))
    assert r["metrics"]["efficiency"] == {"error": "missing column"}
    assert "efficiency: missing column" in tp.render_compact(r)


def test_main_json_mode_is_valid_json(monkeypatch, capsys):
    import json as _json

    import build_nightly
    import subject

    nightly = _synthetic_nightly()
    monkeypatch.setattr(build_nightly, "build", lambda: nightly)
    monkeypatch.setattr(subject, "window", lambda name: (pd.Timestamp("2020-01-01"), pd.Timestamp("2020-03-15")))
    assert tp.main(["--json", "--metric", "ln_rmssd"]) == 0
    out = _json.loads(capsys.readouterr().out)
    assert "ln_rmssd" in out["metrics"]


def test_compact_and_json_are_mutually_exclusive():
    with pytest.raises(SystemExit):
        tp.main(["--compact", "--json"])


def test_compact_flag_is_false_when_json_requested(monkeypatch):
    import argparse
    import trial_power as tp
    seen = {}
    real = argparse.ArgumentParser.parse_args

    def spy(self, args=None, namespace=None):
        ns = real(self, args, namespace)
        seen.update(vars(ns))
        raise SystemExit(0)
    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", spy)
    with pytest.raises(SystemExit):
        tp.main(["--json"])
    assert seen["json"] is True and seen["compact"] is False
    with pytest.raises(SystemExit):
        tp.main([])
    assert seen["compact"] is False and seen["json"] is False   # neither flag: compact text by default


def test_confirmatory_sets_split_nights_at_the_start_date():
    n = _synthetic_nightly()                                     # device nights from day 90, all steady
    n["is_step_confounded"] = False
    start = n.index[94]                                          # 4 steady nights came before it
    n.loc[n.index[[92, 96]], "is_step_confounded"] = True
    s = tp.confirmatory_sets(n, start)
    assert len(s["primary"]) == tp.CONFIRM_NIGHTS and s["primary"].index[0] == start
    assert s["primary"].index[-1] == n.index[108]                # one flagged night pushed the end back a day
    assert len(s["all_clean"]) == 17 and len(s["with_flagged"]) == 19
    assert s["all_clean"].index[-1] == s["with_flagged"].index[-1] == s["primary"].index[-1]


def test_later_nights_never_change_the_primary_test():
    n = _synthetic_nightly()
    start = n.index[94]
    a, b = tp.confirmatory_sets(n.iloc[:108], start), tp.confirmatory_sets(n, start)
    assert len(a["primary"]) == 14
    for k in a:
        assert list(a[k].index) == list(b[k].index)


def test_primary_test_is_empty_before_the_start_and_ignores_other_settings():
    n = _synthetic_nightly()
    s = tp.confirmatory_sets(n, n.index[-1] + pd.Timedelta(days=1))
    assert len(s["primary"]) == 0 and len(s["all_clean"]) == 30
    n.loc[n.index[-5:], "mad_mm"] = 3.0                          # a change of setting mid-test
    assert set(tp.confirmatory_sets(n, n.index[100])["primary"]["mad_mm"]) == {2.0}


def test_treatment_report_shows_every_set_and_labels_interim(capsys):
    import mad_trial as MT
    n = _synthetic_nightly()
    rng = np.random.default_rng(3)
    for c, _ in MT.ADJ_METRICS:
        if c not in n:
            n[c] = rng.normal(10, 2, len(n))
    n["tib_min"], n["active_cal_tminus1"] = rng.normal(480, 30, len(n)), rng.normal(300, 80, len(n))
    n["is_weekend"] = n.index.day_of_week >= 5
    assert set(MT.CONFIRM_METRICS) <= {c for c, _ in MT.ADJ_METRICS}
    for upto, label in ((103, "INTERIM 9/14"), (120, "CONFIRMATORY")):
        MT.print_treatment_models(n.iloc[:75], tp.confirmatory_sets(n.iloc[:upto], n.index[94]), 14)
        out = capsys.readouterr().out
        assert label in out and "REQUIRED SENSITIVITY" in out and "flagged steady nights kept" in out
        assert out.count("Holm p=") == len(MT.CONFIRM_METRICS)


def test_report_counts_only_main_test_nights_when_a_start_is_given():
    idx = pd.date_range("2020-01-01", periods=60)
    rng = np.random.default_rng(3)
    n = pd.DataFrame({"lowest_hr": rng.normal(60, 2, 60), "mad_mm": np.where(np.arange(60) >= 40, 2.0, np.nan)}, index=idx)
    w = ("2020-01-01", "2020-02-09")
    assert tp.report(n, w, ["lowest_hr"])["metrics"]["lowest_hr"]["current"]["n"] == 20
    r = tp.report(n, w, ["lowest_hr"], start=idx[-3])
    assert r["primary"] == {"n": 3, "target": 14} and r["metrics"]["lowest_hr"]["current"]["n"] == 3
