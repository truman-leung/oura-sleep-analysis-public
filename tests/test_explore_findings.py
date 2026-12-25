import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import explore_findings as X  # noqa: E402


def _nightly():
    rng = np.random.default_rng(0)
    parts = []
    for r in ("early_oura", "untreated_pre_cpap", "apap_trial", "clean_pretravel_nasal"):
        a, b = X.WINDOWS[r]
        idx = pd.date_range(a, b)
        parts.append(pd.DataFrame({"regime": r}, index=idx))
    n = pd.concat(parts).sort_index()
    n = n[~n.index.duplicated()]
    for c, _ in X.METRICS:
        n[c] = rng.normal(50, 5, len(n))
    for c in ("active_cal_tminus1", "bedtime_h", "waketime_h", "midpoint_h", "temp_dev"):
        n[c] = rng.normal(0, 0.1, len(n))       # no late bedtimes: that comparison has an empty side
    n["is_weekend"] = n.index.day_of_week >= 5
    for c in ("is_excluded", "is_apap_rental_tail", "is_dise_window", "is_travel", "is_post_travel_washout", "is_rest_mode"):
        n[c] = False
    n["mad_mm"] = np.nan
    return n


def test_main_runs_with_an_empty_group_a_constant_covariate_and_no_tags(monkeypatch, capsys):
    n = _nightly()
    n["temp_dev"] = 0.0
    monkeypatch.setattr(X, "build", lambda: n)
    monkeypatch.setattr(X, "load", lambda ep: pd.DataFrame())
    X.main()
    out = capsys.readouterr().out
    assert "## F." in out and "p=nan" in out


def test_tag_days_shifts_daytime_tags_to_the_next_oura_day(monkeypatch):
    t = pd.DataFrame({"custom_name": ["Alcohol", "alcohol", None], "tag_type_code": [None, None, None],
                      "start_day": ["2020-01-01", "2020-01-05", None],
                      "start_time": ["2020-01-01T20:00:00-05:00", "2020-01-05T01:00:00-05:00", None]})
    monkeypatch.setattr(X, "load", lambda ep: t)
    d = X.tag_days()
    assert [x.strftime("%m-%d") for x in d.index[d.alcohol]] == ["01-02", "01-05"]


def test_hedges_g_zero_variance_is_nan():
    assert np.isnan(X.hedges_g([1, 1, 1], [1, 1, 1]))
    assert X.hedges_g([2, 3, 4], [1, 2, 3]) > 0
