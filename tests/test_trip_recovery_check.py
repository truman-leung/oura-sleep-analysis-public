import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import trip_recovery_check as R  # noqa: E402


def test_main_scores_trip_days(monkeypatch, capsys):
    import mad_trial as T
    rng = np.random.default_rng(0)
    a, b = T.WINDOWS["clean_pretravel_nasal"]
    td = R.trip_days()
    idx = pd.date_range(a, b).union(td.index[:-1])               # one trip day without a night
    n = pd.DataFrame({c: rng.normal(50, 5, len(idx)) for c, _ in R.CONTINUITY}, index=idx)
    n["tib_min"], n["active_cal_tminus1"] = rng.normal(480, 30, len(idx)), rng.normal(400, 80, len(idx))
    n["is_weekend"] = idx.day_of_week >= 5
    n["is_excluded"], n["is_temp_outlier"], n["mad_mm"] = idx > b, False, np.nan
    monkeypatch.setattr(R, "prepare", lambda: n)
    monkeypatch.setattr(R, "fit_and_score",
                        lambda n, col, days: {"scored": pd.DataFrame({"z": 0.0}, index=pd.DatetimeIndex(days))})
    R.main()
    out = capsys.readouterr().out
    assert "days 5-6 after arrival" in out and "late wake" in out


def test_deep_sleep_wrapper_runs_the_deep_group_only(monkeypatch):
    import runpy
    import stage_check
    calls = []
    monkeypatch.setattr(stage_check, "run", lambda groups, trips: calls.append((groups, trips)))
    ns = runpy.run_path(str(Path(R.__file__).with_name("deep_sleep_check.py")), run_name="__main__")
    assert calls == [(["deep"], False)]
    assert [c for c, _ in ns["METRICS"]] == [c for c, *_ in stage_check.GROUPS["deep"]]
