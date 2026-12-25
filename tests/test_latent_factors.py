import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import checkin as CI  # noqa: E402
import latent_factors as LF  # noqa: E402

# three synthetic patterns, four indicators each; sign = the "worse" direction of each variable
TRUE = {
    "frag": {"a1": 0.8, "a2": 0.75, "a3": 0.7, "a4": 0.65},
    "auto": {"b1": 0.8, "b2": -0.75, "b3": 0.7, "b4": 0.6},
    "rem": {"c1": 0.8, "c2": 0.7, "c3": 0.7, "c4": 0.6},
}
SIGNS = {"a1": 1, "a2": 1, "a3": 1, "a4": 1, "b1": 1, "b2": -1, "b3": 1, "b4": 1,
         "c1": -1, "c2": -1, "c3": -1, "c4": 0}
DOMAINS = {"frag": ["a1", "a2", "a3", "a4"], "auto": ["b1", "b2", "b3"]}


def synthetic(n_fit=320, n_dev=6, shift=None, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2020-01-01", periods=n_fit + n_dev, freq="D", name="day")
    k = len(idx)
    f = rng.normal(size=(k, 3))
    df = pd.DataFrame(index=idx)
    for j, (name, items) in enumerate(TRUE.items()):
        for v, lam in items.items():
            df[v] = lam * f[:, j] + np.sqrt(1 - lam ** 2) * rng.normal(size=k)
    dev = idx[n_fit:]
    if shift:
        for v in TRUE["frag"]:
            df.loc[dev, v] += shift
    df["tib_min"] = rng.normal(480, 30, k)
    df["active_cal_tminus1"] = rng.normal(300, 80, k)
    df["is_weekend"] = idx.day_of_week >= 5
    df["mad_mm"] = np.nan
    df.loc[dev, "mad_mm"] = 2.0
    for c in ("is_excluded", "is_step_confounded", "is_mad_adaptation", "is_post_travel_washout"):
        df[c] = False
    df.loc[dev, "is_mad_adaptation"] = True
    return df, idx[n_fit - 1]


def fitted(seed=3, **kw):
    df, last = synthetic(seed=seed, **kw)
    fit = LF.fit_factors(df.loc[:last], SIGNS, domains=DOMAINS, n_boot=20, seed=0)
    return df, fit


def test_parallel_analysis_counts_real_factors_and_not_noise():
    df, last = synthetic()
    z = LF.standardize(df.loc[:last, list(SIGNS)])[0].dropna().to_numpy()
    assert LF.parallel_analysis(z, draws=50, seed=0) == 3
    noise = np.random.default_rng(0).normal(size=(320, 12))
    assert LF.parallel_analysis(noise, draws=50, seed=0) <= 1


def test_fit_recovers_patterns_orients_worse_up_and_is_stable():
    _, fit = fitted()
    assert fit["k"] == 3 and fit["n_fit"] == 320
    L = pd.DataFrame(fit["loadings"], index=fit["variables"])
    # each true pattern maps to one factor with high congruence
    for items in TRUE.values():
        best = max(abs(LF.congruence(L.loc[list(items)].values[:, j], np.array(list(items.values()))))
                   for j in range(3))
        assert best > 0.95
    # oriented so the "worse" direction is positive
    for j in range(3):
        assert sum(SIGNS[v] * L.iloc[i, j] for i, v in enumerate(fit["variables"])) > 0
    assert fit["stable"] == [True, True, True]
    assert min(fit["congruence"]["split_half"]) > 0.85 and min(fit["congruence"]["bootstrap_median"]) > 0.85
    # oblique: implied common covariance is L Phi L'
    phi = np.array(fit["phi"])
    assert np.allclose(np.diag(phi), 1, atol=1e-6)
    assert all(isinstance(nm, str) and nm for nm in fit["names"])


def test_scores_have_unit_scale_on_fit_nights_and_impute_missing():
    df, fit = fitted()
    s = LF.score(df, fit)
    cols = [f"F{j + 1}" for j in range(fit["k"])]
    fitpart = s.loc[: df.index[319], cols]
    assert np.allclose(fitpart.mean(), 0, atol=0.05) and np.allclose(fitpart.std(ddof=0), 1, atol=0.05)
    assert {"dom_frag", "dom_auto", "n_missing"} <= set(s.columns)
    df2 = df.copy()
    df2.loc[df.index[-1], "a1"] = np.nan
    s2 = LF.score(df2, fit)
    assert s2.loc[df.index[-1], "n_missing"] == 1 and np.isfinite(s2.loc[df.index[-1], cols]).all()


def test_freeze_refuses_overwrite_and_round_trips(tmp_path):
    df, fit = fitted()
    p = tmp_path / "frozen.json"
    LF.freeze(fit, p)
    with pytest.raises(FileExistsError):
        LF.freeze(fit, p)
    LF.freeze({**fit, "note": "refit"}, p, refit=True)
    back = LF.load_frozen(p)
    assert back["note"] == "refit"
    pd.testing.assert_frame_equal(LF.score(df, back), LF.score(df, fit))
    assert LF.load_frozen(tmp_path / "missing.json") is None


def test_trial_view_sees_a_shift_on_the_matching_factor_and_domain():
    df, fit = fitted(shift=1.5)
    s = LF.score(df, fit)
    clean = pd.Series(df.index <= df.index[319], index=df.index)
    v = LF.trial_view(df, s, clean)
    assert v["mm"] == 2.0 and v["n"] == 6 and v["steady"] == 0 and v["power"] == "anecdotal"
    frag_f = max(v["scores"], key=lambda c: v["scores"][c]["adj_z"] if c.startswith("F") else -9)
    assert v["scores"][frag_f]["adj_z"] > 1.0
    others = [c for c in v["scores"] if c.startswith("F") and c != frag_f]
    assert all(abs(v["scores"][c]["adj_z"]) < 0.8 for c in others)
    assert v["scores"]["dom_frag"]["adj_z"] > 1.0 and abs(v["scores"]["dom_auto"]["adj_z"]) < 0.8
    assert "treatment" not in v


def test_latent_line_in_checkin_and_compact_budget():
    df, fit = fitted(shift=1.5)
    s = LF.score(df, fit)
    v = LF.trial_view(df, s, pd.Series(df.index <= df.index[319], index=df.index))
    v["stable"] = fit["stable"]
    v["names"] = fit["names"]
    line = LF.latent_line(v)
    assert line.startswith("latent (2 mm, n=6") and "dom frag" in line
    assert "unstable" not in line
    unstable = LF.latent_line({**v, "stable": [False, True, True]})
    assert "unstable" in unstable
    assert LF.latent_line({"skip": "not fitted"}) == "latent: not fitted"
    r = {"today": "2020-03-10", "latent": v}
    assert any(ln.startswith("latent (") for ln in CI.compact(r).splitlines())
    assert CI.COMPACT_MAX_BYTES == 2800
    json.dumps(v, default=str)


def test_trial_view_power_and_model_use_only_main_test_nights():
    df, fit = fitted(n_dev=18)
    df["is_mad_adaptation"] = False
    s, clean = LF.score(df, fit), pd.Series(df.index <= df.index[319], index=df.index)
    v = LF.trial_view(df, s, clean)
    assert v["steady"] == 18 and v["power"] == "adjusted" and "treatment" in v
    v = LF.trial_view(df, s, clean, confirm_start=df.index[-13])      # 13 nights: one short
    assert v["steady"] == 18 and v["power"] == "preliminary" and "treatment" not in v
    assert "treatment" in LF.trial_view(df, s, clean, confirm_start=df.index[-14])


def test_checkin_section_uses_the_given_table_and_names_both_counts(monkeypatch):
    import build_nightly
    df, fit = fitted(n_dev=18)
    df["is_mad_adaptation"] = False
    monkeypatch.setattr(LF, "load_frozen", lambda: fit)
    monkeypatch.setattr(LF, "_clean_mask", lambda n: pd.Series(n.index <= df.index[319], index=n.index))
    monkeypatch.setattr("trial_power.confirm_start", lambda: df.index[-3])
    monkeypatch.setattr(build_nightly, "build", lambda: pytest.fail("built twice"))
    v = LF.checkin_section(df)
    assert v["primary"] == {"n": 3, "target": 14} and v["steady"] == 18
    assert "main test 3/14, steady 18, anecdotal" in LF.latent_line(v)


def test_trial_view_steady_count_drops_excluded_nights():
    df, fit = fitted(n_dev=18)
    df["is_mad_adaptation"] = df["is_excluded"] = False
    df.loc[df.index[-2:], "is_excluded"] = True
    clean = pd.Series(df.index <= df.index[319], index=df.index)
    assert LF.trial_view(df, LF.score(df, fit), clean)["steady"] == 16
