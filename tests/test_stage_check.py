import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import stage_check as S  # noqa: E402


def _nights(start="2020-03-19", end="2021-02-09", seed=0, effect=0.0):
    idx = pd.date_range(start, end, freq="D", name="day")
    rng = np.random.default_rng(seed)
    k = len(idx)
    n = pd.DataFrame({
        "tib_min": rng.normal(480, 40, k), "bedtime_h": rng.normal(0.5, 1.0, k),
        "active_cal_tminus1": rng.normal(280, 100, k), "is_weekend": idx.day_of_week >= 5,
        "temp_dev": rng.normal(0, 0.1, k), "ppg_valid": rng.uniform(0.85, 1.0, k),
        "tag_alcohol": 0.0, "tst_min": rng.normal(380, 40, k),
        "is_excluded": False, "mad_mm": np.nan}, index=idx)
    noise = rng.normal(0, 5, k)
    n["metric"] = 20 + 0.1 * (n.tib_min - 480) + 3 * n.bedtime_h + noise
    tx = idx >= "2021-02-05"
    n.loc[tx, "mad_mm"] = 1.0
    n.loc[tx, "metric"] += effect
    return n


def test_fit_and_score_recovers_known_effect_after_covariates():
    n = _nights(effect=15.0)
    r = S.fit_and_score(n, "metric", n.index[n.mad_mm.notna()])
    assert r["n_ref"] > 200
    assert r["sd"] == pytest.approx(5, abs=0.8)
    assert r["scored"].delta.mean() == pytest.approx(15, abs=4)
    n0 = _nights(effect=0.0)
    r0 = S.fit_and_score(n0, "metric", n0.index[n0.mad_mm.notna()])
    assert abs(r0["scored"].delta.mean()) < 4


def test_reference_excludes_mad_excluded_and_out_of_window():
    n = _nights(start="2020-03-01")
    n.loc["2020-06-01":"2020-06-10", "is_excluded"] = True
    ref = S.reference_mask(n)
    assert not ref[n.index < pd.Timestamp(S.REF[0])].any()
    assert not ref[n.index > pd.Timestamp(S.REF[1])].any()
    assert not ref.loc["2020-06-01":"2020-06-10"].any()
    assert not ref[n.mad_mm.notna()].any()


def test_design_lags_only_across_consecutive_nights():
    n = _nights(start="2021-01-03", end="2021-01-08").drop(pd.Timestamp("2021-01-06"))
    X = S.design(n, "metric")
    assert np.isnan(X.loc["2021-01-03", "lag1"])
    assert X.loc["2021-01-05", "lag1"] == n.loc["2021-01-04", "metric"]
    assert np.isnan(X.loc["2021-01-07", "lag1"]) and np.isnan(X.loc["2021-01-07", "prev_tst_h"])
    assert X.loc["2021-01-08", "prev_tst_h"] == pytest.approx(n.loc["2021-01-07", "tst_min"] / 60)


def test_streak_share_follows_direction_of_the_pair():
    idx = pd.date_range("2020-01-02", periods=11)
    ref_z = pd.Series([2, 2, 0, 0, -2, -2, 0, 0, 0, 0, 0], index=idx, dtype=float)   # 10 consecutive pairs
    up = pd.Series([1.5, 1.8])
    down = pd.Series([-1.5, -1.8])
    assert S.streak_share(ref_z, up) == pytest.approx(10.0)      # only (1,2) reaches both >= 1.5
    assert S.streak_share(ref_z, down) == pytest.approx(10.0)    # only (5,6) reaches both <= -1.5
    assert S.streak_share(ref_z.drop(idx[1]), up) == pytest.approx(0.0)  # gap breaks the pair
    assert np.isnan(S.streak_share(ref_z, pd.Series([1.0])))
    assert np.isnan(S.streak_share(ref_z, pd.Series([1.0, np.nan])))


def test_trip_days_line_up_matched_days():
    t = S.trip_days()
    d5 = pd.Timedelta(days=4)
    assert t.loc[S.OUT_DAY1 + d5, "day_n"] == 5 and t.loc[S.RET_DAY1 + d5, "day_n"] == 5
    assert t.loc[S.RET_DAY1 + pd.Timedelta(days=5), "trip"] == "back" and len(t) == 14


def test_constant_covariate_is_dropped_not_singular(recwarn):
    n = _nights()
    assert n.tag_alcohol.nunique() == 1
    r = S.fit_and_score(n, "metric", n.index[n.mad_mm.notna()])
    assert "alcohol" not in r["model"].params.index
    assert not [w for w in recwarn if "rank-deficient" in str(w.message)]


def test_month_and_fill_columns_lost_to_missing_values_do_not_break_scoring():
    n = _nights(effect=15.0)
    n.loc[n.index.month == 7, "metric"] = np.nan              # month in the window, gone after dropna
    n["temp_dev"] = 0.0                                       # constant: dropped from the fit, still in FILL
    r = S.fit_and_score(n, "metric", n.index[n.mad_mm.notna()])
    assert "temp_dev" not in r["model"].params and "m_7" not in r["model"].params
    assert r["scored"].delta.mean() == pytest.approx(15, abs=4)


def test_step_summary_covers_every_setting():
    idx = pd.date_range("2021-02-05", periods=4)
    sc = pd.DataFrame({"delta": [1.0, 3.0, 5.0, 7.0], "z": [0.1, 0.3, 0.5, 0.7]}, index=idx)
    s = S.step_summary(sc, pd.Series([0.5, 0.5, 3.0, 3.0], index=idx))
    assert s == {"0.5 mm mean Δ": 2.0, "0.5 mm mean z": 0.2, "3 mm mean Δ": 6.0, "3 mm mean z": 0.6}


def test_latest_pair_needs_consecutive_nights():
    z = pd.Series([1.0, 2.0, 3.0], index=pd.to_datetime(["2021-02-05", "2021-02-06", "2021-02-08"]))
    assert S.latest_pair(z).tolist() == [1.0, 2.0]
    assert S.latest_pair(z.iloc[1:]).empty
