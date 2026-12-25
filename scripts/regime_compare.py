"""Side-by-side regime comparison: untreated baseline, clean pre-travel baseline, APAP, the trip
and MAD, each night scored against a reference regime's covariate-adjusted prediction.

Adjustment = mad_trial.adjusted_deviation (time in bed, prior-day active kcal, weekend; OLS on the
reference nights). For each group and metric it reports the raw median, the median adjusted Δ and z, and
how many nights sat above their prediction. Descriptive only: no group here has steady-state nights
except the baselines, APAP settings changed every 1–5 nights, and the trip/MAD groups are jet-lag-confounded.

Usage: uv run python scripts/regime_compare.py [--ref untreated|clean|both]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mad_trial as T  # noqa: E402
from build_nightly import WINDOWS, build  # noqa: E402
from masks import _flag, clean_mask  # noqa: E402

# (column, label) in AGENTS.md / SUBJECT_ACTIVE §4 priority order.
METRICS = [
    ("awake_min", "Awake (min)"),
    ("efficiency", "Efficiency (%)"),
    ("late_wake_min", "Late wake, last 3 h (min)"),
    ("mid_wake_min", "Mid-night wake, before last 3 h (min)"),
    ("longest_wake_min", "Longest wake after onset (min)"),
    ("late_wake_bouts", "Late wake bouts"),
    ("lowest_hr", "Lowest HR (bpm)"),
    ("average_hrv", "HRV (ms)"),
    ("hr_nadir_sleep_pct", "HR nadir (% of sleep)"),
    ("rem_hr_surge", "REM HR surge (bpm)"),
    ("longest_deep_min", "Longest deep bout (min)"),
    ("deep_first3h_min", "Deep, first 3 h (min)"),
    ("deep_min", "Deep total (min)"),
    ("longest_rem_min", "Longest REM bout (min)"),
    ("rem_min", "REM total (min)"),
    ("rem_last3h_min", "REM, last 3 h (min)"),
    # TST is left out: with time in bed as a covariate, its adjusted gap mirrors awake time exactly.
]
REFS = {"untreated": "Untreated", "clean": "Clean pre-travel"}  # --ref name -> group it is fitted on
MIN_REF = 10  # reference nights with the metric and covariates needed to fit the adjustment


def groups(n: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """The comparison groups, in display order. Rest-mode nights are dropped from every group, excluded nights
    and temperature outliers from the two baselines (masks.clean_mask)."""
    n = n[~_flag(n, "is_rest_mode")]
    apap = T.window(n, "apap_trial")
    mad = n[n.mad_mm.notna()]
    return {
        "Untreated": n[clean_mask(n, WINDOWS["untreated_pre_cpap"])],
        "Clean pre-travel": n[clean_mask(n, WINDOWS["clean_pretravel_nasal"])],
        "APAP (used)": apap[_flag(apap, "cpap_used")],
        "Trip": T.window(n, "travel"),
        "MAD all": mad,
        "MAD ≥1 mm": mad[mad.mad_mm >= 1],
    }


def compare(ref: pd.DataFrame, grps: dict[str, pd.DataFrame], metrics=METRICS) -> pd.DataFrame:
    """Long table: one row per (metric, group) with n, raw median, median adjusted Δ and z vs `ref`,
    and the count of nights above their prediction. A metric missing from the data is skipped."""
    rows = []
    for col, label in metrics:
        if col not in ref.columns or pd.concat([ref[col], T.covariates(ref)], axis=1).dropna().shape[0] < MIN_REF:
            continue
        for g, d in grps.items():
            dev = T.adjusted_deviation(ref, d, col).dropna()
            if dev.empty:
                continue
            rows.append({"metric": label, "group": g, "n": len(dev),
                         "raw_median": float(d.loc[dev.index, col].median()),
                         "adj_delta": float(dev.adj_delta.median()),
                         "adj_z": float(dev.adj_z.median()),
                         "above": int((dev.adj_delta > 0).sum())})
    return pd.DataFrame(rows, columns=["metric", "group", "n", "raw_median", "adj_delta", "adj_z", "above"])


def wide(long: pd.DataFrame) -> pd.DataFrame:
    """Metric × group grid of 'Δ (z) [k/n above]' cells, plus a raw-median grid."""
    cell = [f"{r.adj_delta:+.1f} ({r.adj_z:+.2f}) [{r.above}/{r.n}]" for r in long.itertuples()]
    order = list(dict.fromkeys(long.group))
    t = long.assign(cell=cell).pivot(index="metric", columns="group", values="cell")
    return t.reindex(index=list(dict.fromkeys(long.metric)), columns=order)


def raw_grid(long: pd.DataFrame) -> pd.DataFrame:
    order = list(dict.fromkeys(long.group))
    t = long.pivot(index="metric", columns="group", values="raw_median").round(1)
    return t.reindex(index=list(dict.fromkeys(long.metric)), columns=order)


def md(t: pd.DataFrame) -> str:
    """Markdown table without the optional tabulate dependency."""
    head = "| " + " | ".join([t.index.name or ""] + [str(c) for c in t.columns]) + " |"
    sep = "|" + "---|" * (len(t.columns) + 1)
    body = ["| " + " | ".join([str(i)] + ["" if pd.isna(v) else str(v) for v in r]) + " |"
            for i, r in zip(t.index, t.itertuples(index=False))]
    return "\n".join([head, sep, *body])


def main(which: str) -> None:
    n = build()
    grps = groups(n)
    print("# Regime comparison (descriptive)\n")
    print("n per group:", {k: len(v) for k, v in grps.items()})
    first = compare(grps["Untreated"], grps)
    print("\n## Raw medians\n")
    print(md(raw_grid(first)))
    for key in (["untreated", "clean"] if which == "both" else [which]):
        ref = grps[REFS[key]]      # rest-mode nights are out of the fit as well as the column
        print(f"\n## Adjusted vs {key} baseline: median Δ (median z) [nights above prediction]\n")
        print("(The reference group's own column is in-sample, so ≈ 0 by construction.)\n")
        print(md(wide(compare(ref, grps))))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", choices=["untreated", "clean", "both"], default="both")
    main(ap.parse_args().ref)
