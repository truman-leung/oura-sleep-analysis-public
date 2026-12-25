"""Deterministic Bayesian odds updating with natural-frequency output (local only, no network).

    python3 .agents/skills/sleep-phenotype-clinician/scripts/bayesian_updater.py \
        --prior 0.10 --dlrs 4.0,0.5,2.2 --labels "scooped FL,normal SpO2,EDS" --groups oscar,oura,symptom

Posterior odds = prior odds x DLR1 x DLR2 x ...   (valid only if the findings are conditionally
independent given the hypothesis). Findings sharing a --groups value are treated as correlated:
the script warns, and the "conservative" posterior keeps only the strongest DLR per group (furthest from 1
in log terms) instead of multiplying them. When a group disagrees with itself, the strongest finding in
each direction is kept, and the group never moves the odds further than all its findings together would.
All arithmetic is in log odds.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict


def _logit(p: float) -> float:
    return math.log(p) - math.log1p(-p)


def _prob(lo: float) -> float:
    return 1 / (1 + math.exp(-lo)) if lo >= 0 else math.exp(lo) / (1 + math.exp(lo))


def _group_shift(logs: list[float]) -> float:
    """Log-odds shift of one correlated group: strongest finding each way, capped by the group's full sum."""
    pair, total = max(max(logs), 0) + min(min(logs), 0), sum(logs)
    if pair * total <= 0:
        return 0.0
    return math.copysign(min(abs(pair), abs(total)), total)


def update(prior: float, dlrs: list[float], labels: list[str] | None = None,
           groups: list[str] | None = None, denominator: int = 100) -> dict:
    if not 0 < prior < 1:
        raise ValueError("prior must be strictly between 0 and 1")
    if not dlrs:
        raise ValueError("give at least one likelihood ratio")
    if any((not math.isfinite(d)) or d <= 0 for d in dlrs):
        raise ValueError("likelihood ratios must be finite and > 0")
    if not denominator > 0:
        raise ValueError("denominator must be > 0")
    n = len(dlrs)
    labels = labels or [f"finding_{i + 1}" for i in range(n)]
    groups = groups or [f"g{i}" for i in range(n)]
    if len(labels) != n or len(groups) != n:
        raise ValueError("--labels and --groups must match the number of DLRs")

    steps, lo = [], _logit(prior)
    for lab, d in zip(labels, dlrs):
        lo += math.log(d)
        steps.append({"finding": lab, "dlr": d, "posterior": round(_prob(lo), 4)})
    naive = _prob(lo)

    by_group: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for lab, d, g in zip(labels, dlrs, groups):
        by_group[g].append((lab, d))
    warnings, kept, cons = [], [], _logit(prior)
    for g, items in by_group.items():
        if len(items) > 1:
            warnings.append(f"group '{g}' has {len(items)} findings ({', '.join(l for l, _ in items)}): "
                            "likely correlated; multiplying them overstates certainty")
        shift = _group_shift([math.log(d) for _, d in items])
        up, down = max(items, key=lambda x: x[1]), min(items, key=lambda x: x[1])
        if up[1] > 1 > down[1]:
            warnings.append(f"group '{g}' has opposing findings: the strongest each way is kept")
            kept += [up, down]
            if not math.isclose(shift, math.log(up[1]) + math.log(down[1]), abs_tol=1e-9):
                warnings.append(f"group '{g}': that pair is capped at the group's full sum (combined DLR "
                                f"{math.exp(shift):.3g}), so kept_per_group does not reproduce posterior_conservative")
        else:
            kept.append(max(items, key=lambda x: abs(math.log(x[1]))))
        cons += shift
    conservative = _prob(cons)

    def freq(p: float) -> str:
        return f"about {round(p * denominator)} in {denominator} similar people"

    return {
        "prior": prior,
        "posterior_independent": round(naive, 4),
        "posterior_conservative": round(conservative, 4),
        "steps": steps,
        "kept_per_group": [{"finding": l, "dlr": d} for l, d in kept],
        "warnings": warnings,
        "natural_frequency": (f"Before these findings: {freq(prior)}. After (conservative, correlated "
                              f"findings not multiplied): {freq(conservative)}."),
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
                     [x.strip() for x in a.labels.split(",")] if a.labels else None,
                     [x.strip() for x in a.groups.split(",")] if a.groups else None, a.denominator)
    except ValueError as e:
        print(json.dumps({"error": str(e)}))
        return 2
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
