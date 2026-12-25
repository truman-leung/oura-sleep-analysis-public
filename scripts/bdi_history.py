"""BDI step check: is a step in Oura's breathing disturbance index specific to BDI?

Compares the clean pre-travel window's part before the configured BDI step with its part from the step
on for BDI and for the other nightly metrics (Mann-Whitney U), and finds each metric's best single split
(lowest Mann-Whitney p, ≥ MIN_SIDE nights a side) among non-excluded nights from SPLIT_FROM to the window's end.
Descriptive; Tier 3 for BDI (SUBJECT_ACTIVE §6).

Usage: uv run python scripts/bdi_history.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_nightly import build  # noqa: E402

from subject import CFG, date as subject_date  # noqa: E402
_CLEAN = CFG["windows"]["clean_pretravel_nasal"]
_STEP = CFG["dates"]["bdi_step"]
BEFORE = (_CLEAN[0], str((subject_date("bdi_step") - pd.Timedelta(days=1)).date()))  # clean window before the step
AFTER = (_STEP, _CLEAN[1])                                                             # and from the step on
SPLIT_FROM = CFG["dates"]["bdi_split_from"]
MIN_SIDE = 10
OTHERS = ["awake_min", "efficiency", "average_hrv", "lowest_hr", "temp_dev", "restless_periods",
          "tib_min", "spo2_avg", "average_breath"]


def mwu(a: pd.Series, b: pd.Series) -> float:
    a, b = a.dropna(), b.dropna()
    return float(stats.mannwhitneyu(a, b).pvalue) if len(a) and len(b) else float("nan")


def best_split(s: pd.Series, min_side: int = MIN_SIDE) -> tuple[pd.Timestamp | None, float]:
    """Split date (first day of the 'after' part) with the lowest Mann-Whitney p."""
    s = s.dropna()
    best, best_p = None, 1.0
    for i in range(min_side, len(s) - min_side + 1):
        p = mwu(s.iloc[:i], s.iloc[i:])
        if p < best_p:
            best, best_p = s.index[i], p
    return best, best_p


def main() -> None:
    n = build()
    o, v = n.loc[BEFORE[0]:BEFORE[1]], n.loc[AFTER[0]:AFTER[1]]
    print(f"# BDI step check\n\nbefore n={len(o)}, after n={len(v)}\n")
    print("| metric | before median | after median | MWU p | best split | split p |")
    print("|---|---|---|---|---|---|")
    pool = n.loc[SPLIT_FROM:AFTER[1]]
    pool = pool[~pool.is_excluded]
    for col in ["bdi", *OTHERS]:
        if col not in n.columns:
            continue
        d, p = best_split(pool[col])
        print(f"| {col} | {o[col].median():.2f} | {v[col].median():.2f} | {mwu(o[col], v[col]):.3g} | "
              f"{d.date() if d is not None else '—'} | {p:.3g} |")


if __name__ == "__main__":
    main()
