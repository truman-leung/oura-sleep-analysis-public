import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import mad_trial as T  # noqa: E402


def _nights(start, k, weekend=None, seed=0):
    idx = pd.date_range(start, periods=k, name="day")
    rng = np.random.default_rng(seed)
    tib = rng.uniform(420, 540, k)
    return pd.DataFrame({"tib_min": tib, "active_cal_tminus1": rng.uniform(200, 600, k),
                         "is_weekend": idx.day_of_week >= 5 if weekend is None else weekend,
                         "awake_min": 0.4 * tib + rng.normal(0, 1, k)}, index=idx)


@pytest.mark.filterwarnings("ignore:.*rank-deficient")
def test_adjusted_deviation_with_a_constant_covariate():
    """An all-weekend reference makes the weekend column constant; the intercept must still be fitted."""
    a = T.adjusted_deviation(_nights("2020-01-01", 40, weekend=True), _nights("2020-03-01", 5, weekend=True, seed=1), "awake_min")
    assert a.adj_delta.abs().max() < 5


def test_bdi_reference_stops_at_the_clean_window_end():
    end = T.WINDOWS["clean_pretravel_nasal"][1]
    idx = pd.date_range(T.BDI_STEP, end + pd.Timedelta(days=30))
    n = pd.DataFrame({"mad_mm": np.nan, "is_excluded": False, "is_temp_outlier": False, "bdi": 5.0}, index=idx)
    r = T.bdi_reference(n)
    assert r.index.min() == pd.Timestamp(T.BDI_STEP) and r.index.max() == end


def test_daily_slope_uses_calendar_days_and_skips_missing_values():
    idx = pd.date_range("2020-01-01", periods=30)
    s = pd.Series(2.0 * np.arange(30), index=idx).drop(idx[5:15])
    s.iloc[3] = np.nan
    assert T.daily_slope(s).slope == pytest.approx(2.0)


def test_local_offsets_follow_the_configured_zone():
    assert T.local_offsets(pd.date_range("2020-01-01", "2021-03-04"), "Europe/Berlin") == [1.0, 2.0]
    assert T.local_offsets(pd.date_range("2020-01-01", "2020-01-31"), "Asia/Kolkata") == [5.5]
