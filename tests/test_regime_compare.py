"""regime_compare: groups shifted by a known amount are reported at that shift, after time-in-bed adjustment."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import regime_compare as R  # noqa: E402


def _nights(n, seed, shift=0.0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2020-01-02", periods=n, freq="D")
    tib = rng.uniform(420, 540, n)
    return pd.DataFrame({"tib_min": tib, "active_cal_tminus1": rng.uniform(200, 600, n),
                         "is_weekend": idx.day_of_week >= 5,
                         # awake rises 0.4 min per min in bed, plus a group shift and small noise
                         "awake_min": 0.4 * tib + shift + rng.normal(0, 1, n)}, index=idx)


def test_compare_recovers_shift_and_counts():
    ref = _nights(60, 0)
    grp = _nights(8, 1, shift=15.0)
    grp["tib_min"] += 60  # longer nights: raw awake rises too, but adjustment must remove it
    grp["awake_min"] = 0.4 * grp.tib_min + 15.0
    out = R.compare(ref, {"ref": ref, "g": grp}, metrics=[("awake_min", "Awake")])
    g = out.set_index("group").loc["g"]
    assert abs(g.adj_delta - 15.0) < 1.0
    assert g.above == g.n == 8
    assert abs(out.set_index("group").loc["ref"].adj_delta) < 1.0


def test_compare_skips_missing_metric_and_empty_group():
    ref = _nights(30, 2)
    out = R.compare(ref, {"ref": ref, "empty": ref.iloc[:0]},
                    metrics=[("awake_min", "Awake"), ("not_a_column", "X")])
    assert set(out.metric) == {"Awake"} and set(out.group) == {"ref"}


def test_md_and_grids_shape():
    ref = _nights(30, 3)
    out = R.compare(ref, {"a": ref, "b": _nights(5, 4, 5.0)}, metrics=[("awake_min", "Awake")])
    w = R.wide(out)
    assert list(w.columns) == ["a", "b"] and "[" in w.loc["Awake", "b"]
    text = R.md(R.raw_grid(out))
    assert text.splitlines()[1] == "|---|---|---|"


def test_bdi_best_split_finds_planted_step():
    import bdi_history as B
    idx = pd.date_range("2020-10-03", periods=60, freq="D")
    s = pd.Series(np.r_[np.full(35, 7.0), np.full(25, 3.0)] + np.random.default_rng(5).normal(0, 0.5, 60), index=idx)
    d, p = B.best_split(s)
    assert d == idx[35] and p < 0.001


def test_readiness_model_recovers_known_drivers():
    import readiness_check as RC
    rng = np.random.default_rng(7)
    n = 300
    d = pd.DataFrame({c: rng.normal(0, 1, n) for c in RC.MODEL})
    d["readiness_score"] = 0.6 * d.tst_min - 0.4 * d.lowest_hr + rng.normal(0, 0.3, n)
    coef, nn, r2 = RC.standardized_model(d)
    assert nn == n and r2 > 0.7
    assert coef.loc["tst_min", "beta_sd"] > 0.5 and coef.loc["lowest_hr", "beta_sd"] < -0.3
    assert abs(coef.loc["longest_deep_min", "beta_sd"]) < 0.1


def test_readiness_drivers_fdr_and_order():
    import readiness_check as RC
    rng = np.random.default_rng(8)
    d = pd.DataFrame({"readiness_score": rng.normal(0, 1, 100)})
    d["tst_min"] = d.readiness_score + rng.normal(0, 0.3, 100)
    d["awake_min"] = rng.normal(0, 1, 100)
    out = RC.drivers(d, cols=[("awake_min", "Awake"), ("tst_min", "TST")])
    assert list(out.metric) == ["TST", "Awake"] and (out.q_bh >= out.p - 1e-12).all()


def test_empty_comparison_renders_empty_tables():
    ref = _nights(30, 2)
    out = R.compare(ref, {"empty": ref.iloc[:0]}, metrics=[("awake_min", "Awake")])
    assert out.empty and R.wide(out).empty and R.raw_grid(out).empty


def test_short_reference_is_skipped():
    out = R.compare(_nights(4, 2), {"g": _nights(8, 1)}, metrics=[("awake_min", "Awake")])
    assert out.empty


def test_groups_work_without_optional_columns():
    n = _nights(30, 2).assign(mad_mm=np.nan)
    g = R.groups(n)
    assert g["APAP (used)"].empty and g["MAD all"].empty


def test_baseline_groups_drop_excluded_nights_and_temperature_outliers():
    a, b = R.WINDOWS["clean_pretravel_nasal"]
    idx = pd.date_range(a, b, name="day")
    n = pd.DataFrame({"mad_mm": np.nan, "is_excluded": False, "is_temp_outlier": False}, index=idx)
    n.iloc[0, 1] = n.iloc[1, 2] = True
    assert list(R.groups(n)["Clean pre-travel"].index) == list(idx[2:])
