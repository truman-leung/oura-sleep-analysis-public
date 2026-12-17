"""Deterministic Bayesian odds updating with natural-frequency output (local only, no network).

    python3 .agents/skills/sleep-phenotype-clinician/scripts/bayesian_updater.py \
        --prior 0.10 --dlrs 4.0,0.5,2.2 --labels "scooped FL,normal SpO2,EDS" --groups oscar,oura,symptom

Posterior odds = prior odds x DLR1 x DLR2 x ...   (valid only if the findings are conditionally
independent given the hypothesis). Findings sharing a --groups value are treated as correlated:
the script warns, and the "conservative" posterior keeps only the most extreme DLR per group
(furthest from 1 in log terms) instead of multiplying them.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict


def _odds(p: float) -> float:
    return p / (1 - p)


def _prob(o: float) -> float:
    return o / (1 + o)


def update(prior: float, dlrs: list[float], labels: list[str] | None = None,
           groups: list[str] | None = None, denominator: int = 100) -> dict:
    if not 0 < prior < 1:
        raise ValueError("prior must be strictly between 0 and 1")
    if not dlrs:
        raise ValueError("give at least one likelihood ratio")
    if any((not math.isfinite(d)) or d <= 0 for d in dlrs):
        raise ValueError("likelihood ratios must be finite and > 0")
    n = len(dlrs)
    labels = labels or [f"finding_{i + 1}" for i in range(n)]
    groups = groups or [f"g{i}" for i in range(n)]
    if len(labels) != n or len(groups) != n:
        raise ValueError("--labels and --groups must match the number of DLRs")

    steps, odds = [], _odds(prior)
    for lab, d in zip(labels, dlrs):
        odds *= d
        steps.append({"finding": lab, "dlr": d, "posterior": round(_prob(odds), 4)})
    naive = _prob(odds)

    by_group: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for lab, d, g in zip(labels, dlrs, groups):
        by_group[g].append((lab, d))
    warnings, kept = [], []
    for g, items in by_group.items():
        if len(items) > 1:
            warnings.append(f"group '{g}' has {len(items)} findings ({', '.join(l for l, _ in items)}): "
                            "likely correlated; multiplying them overstates certainty")
        kept.append(max(items, key=lambda x: abs(math.log(x[1]))))
    cons_odds = _odds(prior)
    for _, d in kept:
        cons_odds *= d
    conservative = _prob(cons_odds)

    def freq(p: float) -> str:
        return f"about {round(p * denominator)} in {denominator} similar people"

    return {
        "prior": prior,
        "posterior_independent": round(naive, 4),
        "posterior_conservative": round(conservative, 4),
        "steps": steps,
        "kept_per_group": [{"finding": l, "dlr": d} for l, d in kept],
        "warnings": warnings,
        "natural_frequency": (f"Before these findings: {freq(prior)}. After (conservative, one finding "
                              f"per correlated group): {freq(conservative)}."),
        "caveat": "A wearable/device-derived posterior prioritizes which confirmatory test to discuss; "
                  "it is never a diagnosis.",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--prior", type=float, required=True)
    ap.add_argument("--dlrs", required=True, help="comma-separated likelihood ratios")
    ap.add_argument("--labels")
    ap.add_argument("--groups", help="comma-separated source groups; same group = correlated")
    ap.add_argument("--denominator", type=int, default=100)
    a = ap.parse_args(argv)
    try:
        out = update(a.prior, [float(x) for x in a.dlrs.split(",")],
                     a.labels.split(",") if a.labels else None,
                     a.groups.split(",") if a.groups else None, a.denominator)
    except ValueError as e:
        print(json.dumps({"error": str(e)}))
        return 2
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
