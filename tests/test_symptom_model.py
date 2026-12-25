import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import numpy as np
import pandas as pd
import pytest

import symptom_model as sm

NOISE = [f"noise{i}" for i in range(10)]


def _frame(n, seed=1, planted="awake_min", target="groggy", noise_sd=0.15, npred=10):
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({"day": pd.date_range("2020-03-01", periods=n)})
    for c in NOISE[:npred]:
        df[c] = rng.normal(size=n)
    z = rng.normal(size=n)
    df[planted] = 400 + 30 * z
    df[target] = 3 - 0.8 * z + rng.normal(scale=noise_sd, size=n)
    df["readiness_score"] = rng.normal(75, 8, size=n)
    return df


def _preds():
    return ["awake_min", *NOISE]


def test_exploratory_small_n():
    df = _frame(12)
    res = sm.analyze(df, "groggy", predictors=_preds())
    assert res["gate"] == sm.GATE_EXPLORATORY
    assert res["n"] == 12 and res["nights_needed"] == 3
    assert "ridge" not in res and "importance" not in res
    assert res["spearman"][0]["feature"] == "awake_min"
    assert all(r["q"] >= r["p"] - 1e-12 for r in res["spearman"])
    assert res["composite"]["metric"] == "abs_rho"
    assert "exploratory" in sm.render_compact([res])


def test_ridge_path_planted_feature():
    df = _frame(40)
    res = sm.analyze(df, "groggy", predictors=_preds())
    assert res["gate"] == sm.GATE_RIDGE
    assert res["ridge"]["cv"] == "5-fold"
    assert res["ridge"]["cv_r2"] > 0.3
    top = res["importance"][0]
    assert top["feature"] == "awake_min" and top["coef"] < 0
    assert res["ridge"]["n_repeats"] >= 20


def test_loocv_scheme_at_n20():
    res = sm.analyze(_frame(20), "groggy", predictors=_preds())
    assert res["ridge"]["cv"] == "LOOCV"


def test_top_feature_beats_noise_readiness():
    df = _frame(40)
    res = sm.analyze(df, "groggy", predictors=_preds())
    c = res["composite"]
    assert c["metric"] == "cv_r2"
    assert c["top"]["cv_r2"] > c["readiness"]["cv_r2"]
    small = sm.analyze(_frame(12), "groggy", predictors=_preds())["composite"]
    assert small["top"]["abs_rho"] > small["readiness"]["abs_rho"]


def test_missing_predictor_dropped_and_reported():
    df = _frame(40)
    df.loc[df.index[:16], "noise0"] = np.nan  # 40% missing
    df.loc[df.index[:5], "noise1"] = np.nan  # 12.5%: kept, imputed
    X, y, dropped = sm.prepare(df, "groggy", _preds())
    assert "noise0" in dropped and "noise0" not in X.columns
    # kept with its NaNs: ridge imputes them per training fold, the screen drops them pairwise
    assert "noise1" in X.columns and X["noise1"].isna().sum() == 5 and X.drop(columns="noise1").notna().all().all()
    res = sm.analyze(df, "groggy", predictors=_preds())
    assert "noise0" in res["dropped"]
    assert "dropped" in sm.render_compact([res])


def test_compact_size():
    df = _frame(40)
    df["energy"] = df["groggy"]
    out = sm.render_compact([sm.analyze(df, t, predictors=_preds()) for t in sm.TARGETS])
    assert len(out.encode()) < 2000


def test_ridge_imputes_with_training_fold_medians_only():
    import symptom_model as sm
    X = np.array([[1.0], [2.0], [np.nan], [3.0]])
    y = np.array([1.0, 2.0, 2.0, 3.0])
    model = sm.ridge_fit(X[:3], y[:3], alpha=1e-6)          # training fold: rows 0-2
    assert model["med"][0] == 1.5                            # median of the fold's non-NaN values only
    # A test-fold NaN gets the training median (1.5), not anything from the test fold itself
    assert sm.ridge_predict(model, np.array([[np.nan]]))[0] == pytest.approx(
        sm.ridge_predict(model, np.array([[1.5]]))[0])
    # Changing a held-out value must not change what the training fold imputes
    other = sm.ridge_fit(X[:3], y[:3], alpha=1e-6)
    assert other["med"][0] == model["med"][0]


def test_cv_ridge_runs_with_nans_and_prepare_keeps_them():
    import symptom_model as sm
    rng = np.random.default_rng(1)
    n = 30
    idx = pd.date_range("2020-01-01", periods=n, freq="D", name="day")
    a = rng.normal(size=n)
    df = pd.DataFrame({"awake_min": a, "lowest_hr": rng.normal(size=n)}, index=idx)
    df["groggy"] = 3 - 0.8 * a + rng.normal(scale=0.1, size=n)
    df.loc[idx[[2, 7, 11]], "awake_min"] = np.nan           # 10% missing: kept, not pre-imputed
    X, y, dropped = sm.prepare(df, "groggy", ["awake_min", "lowest_hr"])
    assert "awake_min" in X.columns and X["awake_min"].isna().sum() == 3 and not dropped
    cv = sm.cv_ridge(X, y)
    assert np.isfinite(cv["pred"]).all() and cv["cv_r2"] > 0.5
    scr = sm.spearman_screen(X, y)
    assert scr.iloc[0]["feature"] == "awake_min"


def test_no_correlations_below_seven_ratings():
    df = _frame(6)
    res = sm.analyze(df, "groggy", predictors=_preds())
    assert "spearman" not in res and "composite" not in res
    assert res["note"] == "too few rated nights for correlation (n < 7)" and res["nights_needed"] == 9
    assert len(res["ratings"]) == 6
    out = sm.render_compact([res])
    assert "rho" not in out and "(n < 7)" in out and "ratings " in out
    assert len(sm.spearman_screen(*sm.prepare(df, "groggy", _preds())[:2])) == 0


def test_three_integer_ratings_never_give_rho_one():
    df = _frame(3)
    df["groggy"] = [2.0, 4.0, 3.0]
    df["hr_slope_h2_bpm_per_h"] = [0.1, 0.9, 0.5]          # perfectly rank-aligned with the 3 ratings
    res = sm.analyze(df, "groggy", predictors=_preds() + ["hr_slope_h2_bpm_per_h"])
    assert "spearman" not in res and "rho" not in sm.render_compact([res])


def test_correlations_from_seven_ratings():
    res = sm.analyze(_frame(7), "groggy", predictors=_preds())
    assert "spearman" in res and len(res["spearman"]) > 0


def test_truncation_bias_check():
    import mad_trial as st
    small = pd.DataFrame({"average_hrv": [15, 16, 17, 18, 19, 20], "rem_min": [90, 80, 70, 60, 50, 40],
                          "tst_min": [400] * 6})
    r = st.truncation_bias_check(small)
    assert r["skipped"] and r["line"] == "truncation check: skipped (n < 7)"
    rng = np.random.default_rng(4)
    hrv = np.arange(10, 20, dtype=float)
    planted = pd.DataFrame({"average_hrv": hrv, "rem_min": 120 - 6 * hrv + rng.normal(0, 2, 10),
                            "tst_min": 400 + rng.normal(0, 20, 10)})
    r = st.truncation_bias_check(planted)
    assert not r["skipped"] and r["rho_hrv_rem"] <= -0.4 and r["flag"] == "REM_TRUNCATION_RISK"
    ok = planted.assign(rem_min=60 + 3 * hrv)
    assert st.truncation_bias_check(ok)["flag"] is None
