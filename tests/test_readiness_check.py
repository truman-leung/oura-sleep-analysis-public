import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import readiness_check as RC  # noqa: E402


def _ref(n=60):
    rng = np.random.default_rng(3)
    d = pd.DataFrame({c: rng.normal(0, 1, n) for c in RC.MODEL}, index=pd.date_range("2020-01-01", periods=n))
    d["readiness_score"] = 0.6 * d.tst_min + rng.normal(0, 0.3, n)
    return d


def test_contributors_missing_or_empty(monkeypatch):
    monkeypatch.setattr(RC, "load", lambda e: pd.DataFrame())
    out = RC.with_contributors(_ref())
    assert out.rd_hrv_balance.isna().all() and len(out) == 60


def test_drivers_with_too_few_nights_or_a_constant_metric():
    assert RC.drivers(_ref(5)).empty
    d = _ref().assign(temp_dev=0.0)
    out = RC.drivers(d, cols=[("temp_dev", "Temp"), ("tst_min", "TST"), ("absent", "X")])
    assert list(out.metric) == ["TST"] and out.q_bh.notna().all()


def test_standardized_model_drops_constant_metric_and_short_data():
    coef, n, r2 = RC.standardized_model(_ref().assign(temp_dev=0.0))
    assert np.isnan(coef.loc["temp_dev", "beta_sd"]) and coef.loc["tst_min", "beta_sd"] > 0.5 and r2 > 0.5
    coef, n, r2 = RC.standardized_model(_ref(4))
    assert n == 4 and coef.beta_sd.isna().all() and np.isnan(r2)


def test_rating_links_ignores_a_constant_metric():
    d = _ref().assign(groggy=lambda x: x.tst_min.round(), lowest_hr=50.0)
    out = RC.rating_links(d, "groggy", links=[("lowest_hr", "Lowest HR"), ("tst_min", "TST")])
    assert list(out.metric) == ["TST"] and out.q_bh.notna().all()
