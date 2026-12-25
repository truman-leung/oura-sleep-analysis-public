"""Stage model reference with earlier regimes: regime selection, own month level, pre-nasal-spray term."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import stage_check as S  # noqa: E402
from subject import CFG  # noqa: E402

W = CFG["windows"]


def _nights(seed=0, trial_month=0.0, pre_nasal=0.0, effect=0.0):
    idx = pd.date_range(W["early_oura"][0], "2021-02-09", freq="D", name="day")
    rng = np.random.default_rng(seed)
    k = len(idx)
    n = pd.DataFrame({
        "tib_min": rng.normal(480, 40, k), "bedtime_h": rng.normal(0.5, 1.0, k),
        "active_cal_tminus1": rng.normal(280, 100, k), "is_weekend": idx.day_of_week >= 5,
        "temp_dev": rng.normal(0, 0.1, k), "ppg_valid": rng.uniform(0.85, 1.0, k),
        "tag_alcohol": 0.0, "tst_min": rng.normal(380, 40, k),
        "is_excluded": False, "mad_mm": np.nan, "regime": "other"}, index=idx)
    for key in ("early_oura", "untreated_pre_cpap"):
        n.loc[W[key][0]:W[key][1], "regime"] = key
    n["metric"] = 20 + 0.1 * (n.tib_min - 480) + rng.normal(0, 1, k)
    n.loc[n.index.month == 2, "metric"] += trial_month
    n.loc[n.index < pd.Timestamp(S.NASAL_START), "metric"] += pre_nasal
    tx = n.index >= "2021-02-05"
    n.loc[tx, "mad_mm"] = 1.0
    n.loc[tx, "metric"] += effect
    return n


def test_reference_adds_earlier_regimes_only_when_asked():
    n = _nights()
    n.loc["2019-11-01":"2019-11-05", "is_excluded"] = True
    on, off = S.reference_mask(n), S.reference_mask(n, prior=False)
    assert on[n.regime == "early_oura"].sum() > 60 and on[n.regime == "untreated_pre_cpap"].all()
    assert not off[n.index < pd.Timestamp(S.REF[0])].any()
    assert not on.loc["2019-11-01":"2019-11-05"].any()
    assert not on[n.mad_mm.notna()].any()
    gap = (n.index > pd.Timestamp(W["early_oura"][1])) & (n.index < pd.Timestamp(W["untreated_pre_cpap"][0]))
    assert not on[gap].any()


def test_trial_month_uses_its_own_level_when_an_earlier_one_is_in_the_reference():
    n = _nights(trial_month=10.0)
    days = n.index[n.mad_mm.notna()]
    on = S.fit_and_score(n, "metric", days)["scored"].delta.mean()
    off = S.fit_and_score(n, "metric", days, prior=False)["scored"].delta.mean()
    assert abs(on) < 2
    assert off == pytest.approx(10, abs=2)


def test_pre_nasal_term_absorbs_an_era_offset():
    n = _nights(pre_nasal=8.0)
    r = S.fit_and_score(n, "metric", n.index[n.mad_mm.notna()])
    assert abs(r["scored"].delta.mean()) < 2
    assert "pre_nasal" in r["model"].params  # shares the step with the trend, so its size is not pinned


def test_month_column_falls_back_to_the_nearest_earlier_month():
    assert S.month_column(12, ["m_3", "m_11"]) == "m_11"
    assert S.month_column(12, ["m_10", "m_12"]) == "m_12"
    assert S.month_column(2, ["m_10", "m_11"]) == "m_11"
