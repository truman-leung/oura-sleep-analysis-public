"""flag_effect: flagged nights vs matched nearby nights, plus an OLS check. Synthetic data only."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import flag_effect as FE  # noqa: E402


def _nights(n=200, effect=3.0, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2020-01-01", periods=n, freq="D")
    flag = pd.Series(False, index=idx)
    flag.iloc[10::15] = True
    d = pd.DataFrame({
        "regime": np.where(np.arange(n) < n // 2, "a", "b"),
        "lowest_hr": 60 + rng.normal(0, 1, n) + effect * flag.values,
        "awake_min": 90 + rng.normal(0, 10, n),
        "tib_min": 480 + rng.normal(0, 30, n),
        "is_weekend": idx.day_of_week >= 5,
        "bedtime_h": 0.5 + rng.normal(0, 0.3, n),
        "active_cal_tminus1": 500 + rng.normal(0, 50, n),
        "flag_x": flag.values,
    }, index=idx)
    return d, flag


def test_matched_deltas_same_regime_window_and_no_flagged_controls():
    d, flag = _nights(effect=0.0)
    d.loc[d.index[5], "lowest_hr"] = 999          # a flagged night must never be a control
    flag.iloc[5] = True
    ok = pd.Series(True, index=d.index)
    m = FE.matched_deltas(d, flag, ok, ["lowest_hr"], window_days=21)
    assert len(m) == flag.sum()
    assert m["n_controls"].max() <= 42
    others = m.drop(index=d.index[5].strftime("%Y-%m-%d"))
    assert others["lowest_hr"].abs().max() < 10    # the 999 night is in no control median
    assert d.index[5] not in FE.controls(d, flag, ok, d.index[10], window_days=21)
    # the last flagged night in regime "a" only draws controls from regime "a"
    first_b = d.index[d.regime == "b"][0]
    day_a = max(t for t in flag[flag].index if t < first_b)
    ctl = FE.controls(d, flag, ok, day_a, window_days=21)
    assert (d.loc[ctl, "regime"] == "a").all()


def test_matched_deltas_skips_ineligible_and_thin_controls():
    d, flag = _nights()
    ok = pd.Series(True, index=d.index)
    ok.iloc[10] = False                           # first flagged night ineligible
    m = FE.matched_deltas(d, flag, ok, ["lowest_hr"], window_days=21)
    assert d.index[10].strftime("%Y-%m-%d") not in m.index
    m2 = FE.matched_deltas(d, flag, ok, ["lowest_hr"], window_days=1, min_controls=5)
    assert m2.empty


def test_next_night_shift():
    d, flag = _nights()
    ok = pd.Series(True, index=d.index)
    m = FE.matched_deltas(d, flag, ok, ["lowest_hr"], shift=1)
    assert set(m.index) == {(t + pd.Timedelta(days=1)).strftime("%Y-%m-%d") for t in flag[flag].index}
    assert abs(m["lowest_hr"].median()) < 1.5     # effect does not carry to the next night


def test_summarize_counts_direction():
    m = pd.DataFrame({"lowest_hr": [2.0, 1.0, -1.0, np.nan]})
    s = FE.summarize(m, ["lowest_hr"])
    assert s.loc["lowest_hr", "median"] == 1.0
    assert s.loc["lowest_hr", "n_higher"] == 2
    assert s.loc["lowest_hr", "n"] == 3


def test_regression_recovers_effect():
    d, flag = _nights(effect=3.0)
    ok = pd.Series(True, index=d.index)
    r = FE.regression(d, flag, ok, ["lowest_hr", "awake_min"])
    lo, hi = r.loc["lowest_hr", "base_lo"], r.loc["lowest_hr", "base_hi"]
    assert lo < 3.0 < hi and lo > 1.5
    assert r.loc["awake_min", "base_lo"] < 0 < r.loc["awake_min", "base_hi"]
    assert {"full_coef", "full_p", "sd"} <= set(r.columns)


def test_resolve_flag_column():
    d, _ = _nights()
    assert FE.flag_series(d, "flag_x").sum() == d.flag_x.sum()
    d["tag_alcohol"] = False
    assert FE.flag_series(d, "alcohol").sum() == 0
    try:
        FE.flag_series(d, "nope")
    except KeyError:
        pass
    else:
        raise AssertionError("unknown flag must raise")


def test_report_lines_compact():
    d, flag = _nights()
    ok = pd.Series(True, index=d.index)
    out = FE.report(d, flag, ok, "flag_x", ["lowest_hr", "awake_min"])
    assert out.splitlines()[0].startswith("flag_x: n=")
    assert "lowest_hr" in out and "next night" in out


def test_confounded_nights_dropped_from_flagged_and_controls():
    d, flag = _nights()
    d["tag_alcohol"] = False
    d.loc[d.index[10], "tag_alcohol"] = True       # a flagged night with another confounder
    d.loc[d.index[12], "tag_alcohol"] = True       # an unflagged night with a confounder
    ok = FE.analysis_mask(d, "flag_x", pd.Series(True, index=d.index))
    assert not ok[d.index[10]] and not ok[d.index[12]]
    assert ok[d.index[25]]
    assert FE.analysis_mask(d, "alcohol", pd.Series(True, index=d.index))[d.index[10]]  # own flag is kept


def test_tib_adjusted_matching_removes_time_in_bed_artifact():
    d, flag = _nights(effect=0.0)
    rng = np.random.default_rng(1)
    d.loc[flag, "tib_min"] += 60                    # flagged nights spend an extra hour in bed
    d["awake_min"] = 0.2 * d.tib_min + rng.normal(0, 2, len(d))   # awake rises with TIB only (+12 min/h)
    ok = pd.Series(True, index=d.index)
    raw = FE.matched_deltas(d, flag, ok, ["awake_min"])
    adj = FE.matched_deltas(FE.tib_adjusted(d, flag, ok, ["awake_min"]), flag, ok, ["awake_min"])
    assert raw["awake_min"].median() > 5
    assert abs(adj["awake_min"].median()) < 1.5


def test_outcomes_include_surge_and_halves():
    assert "rem_hr_surge" in FE.OUTCOMES and "hrv_h2_minus_h1_ln" in FE.OUTCOMES
    assert "tib_min" in FE.OUTCOMES


def test_board_summary_uses_adjusted_and_ols():
    d, flag = _nights(effect=3.0)
    d["flag_x"] = flag
    ok = pd.Series(True, index=d.index)
    s = FE.board_summary("flag_x", d, flag, ok)
    assert "TIB-adj" in s and "OLS" in s
