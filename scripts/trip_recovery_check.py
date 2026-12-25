"""Jet-lag control: score days 1-7 after each flight (outbound and return first nights from the subject config) on deep and REM metrics (stage_check model) and on continuity/autonomic metrics (covariate-adjusted vs the
clean pre-travel baseline, mad_trial.adjusted_deviation). Return days may overlap device nights.

    uv run python scripts/trip_recovery_check.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mad_trial as T  # noqa: E402
from stage_check import GROUPS, fit_and_score, prepare, trip_days  # noqa: E402

CONTINUITY = [("awake_min", "awake"), ("efficiency", "eff"), ("late_wake_min", "late wake"),
              ("ln_rmssd", "ln HRV"), ("lowest_hr", "lowest HR")]


def main() -> None:
    n = prepare()
    td = trip_days()
    days = [d for d in td.index if d in n.index]
    clean = T.window(n, "clean_pretravel_nasal")
    clean = clean[~clean.is_excluded & ~clean.is_temp_outlier]
    z = {}
    for g in GROUPS.values():
        for col, lab, _ in g:
            z[lab] = fit_and_score(n, col, days)["scored"].z
    for col, lab in CONTINUITY:
        z[lab] = T.adjusted_deviation(clean, n.loc[days], col).adj_z
    t = td.loc[days].join(pd.DataFrame(z))
    t.insert(2, "device", n.mad_mm.reindex(t.index).map(lambda v: "" if pd.isna(v) else f"{v:g}mm"))
    show = t.copy()
    show.index = show.index.strftime("%m-%d")
    print(show.round(2).T.to_string())
    t["phase"] = np.where(t.day_n.isin([5, 6]), "days 5-6", "other")
    print("\nmean z, days 5-6 after arrival:")
    print(t[t.phase == "days 5-6"].groupby("trip")[list(z)].mean().round(2).T.to_string())


if __name__ == "__main__":
    main()
