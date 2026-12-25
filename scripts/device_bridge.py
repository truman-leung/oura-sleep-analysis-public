"""Cross-device bridge: which nightly metrics can be carried from one wearable onto another's scale.

    uv run python scripts/device_bridge.py            # agreement table, verdicts, device switches

A bridge needs nights worn with BOTH devices. For each device pair and metric it reports the overlap n,
the median and mean difference (device − reference), the SD of the differences and the 95% limits of
agreement (mean ± 1.96 SD). A metric is "bridgeable" only when n >= MIN_OVERLAP and the LoA half-width
is within the metric's tolerance; the offset applied is then the median difference.

Where one device ends and the next begins with no overlap (a "switch"), nothing is bridged. The jump in
each metric across the switch is still reported, so a device change can't be read as a physiological one.

Never bridged, whatever the overlap: stage minutes and HRV (Apple Watch SDNN vs Oura RMSSD are different
statistics). Data come from load_apple_health.nightly(); devices are never pooled.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

REFERENCE = "oura"
MIN_OVERLAP = 5
SWITCH_WINDOW = 30  # nights each side of a device switch
MIN_ASLEEP_MIN = 180
# metric -> (label, LoA half-width tolerance in the metric's units)
METRICS = {
    "hr5_median": ("Median sleeping HR, 5-min bins (bpm)", 3.0),
    "hr5_p10": ("10th-percentile sleeping HR, 5-min bins (bpm)", 3.0),
    "hr5_min": ("Lowest 5-min sleeping HR (bpm)", 3.0),
    "resp_median": ("Respiratory rate (/min)", 1.0),
    "asleep_min": ("Total sleep (min)", 30.0),
    "efficiency": ("Efficiency of the sleep span (%)", 3.0),
}
NEVER_BRIDGE = {"deep_min", "rem_min", "core_min", "awake_min", "hrv_sdnn_median"}


def _clean(nightly: pd.DataFrame) -> pd.DataFrame:
    return nightly[nightly.asleep_min >= MIN_ASLEEP_MIN]


AGREEMENT_COLS = ["device", "reference", "metric", "label", "n", "median_diff", "mean_diff", "sd_diff", "loa_low",
                  "loa_high", "tolerance", "bridgeable", "reason"]
SWITCH_COLS = ["from_device", "to_device", "last_night", "first_night", "overlap_nights", "metric", "before_median",
               "after_median", "jump", "n_before", "n_after"]


def agreement(nightly: pd.DataFrame, device: str, reference: str = REFERENCE) -> pd.DataFrame:
    """One row per metric: overlap agreement of `device` against `reference` on shared nights."""
    n = _clean(nightly)
    a = n[n.device == device].set_index("night")
    b = n[n.device == reference].set_index("night")
    shared = a.index.intersection(b.index)
    rows = []
    for col, (label, tol) in METRICS.items():
        if col not in a or col not in b:
            continue
        d = (a.loc[shared, col] - b.loc[shared, col]).dropna()
        k = len(d)
        mean, sd = (d.mean(), d.std(ddof=1)) if k > 1 else (np.nan, np.nan)
        half = 1.96 * sd if k > 1 else np.nan
        ok = bool(k >= MIN_OVERLAP and np.isfinite(half) and half <= tol)
        rows.append(dict(device=device, reference=reference, metric=col, label=label, n=k,
                         median_diff=d.median() if k else np.nan, mean_diff=mean, sd_diff=sd,
                         loa_low=mean - half if k > 1 else np.nan, loa_high=mean + half if k > 1 else np.nan,
                         tolerance=tol, bridgeable=ok,
                         reason=("ok" if ok else f"n={k} < {MIN_OVERLAP}" if k < MIN_OVERLAP
                                 else f"LoA ±{half:.1f} > ±{tol:g}")))
    return pd.DataFrame(rows, columns=AGREEMENT_COLS)


def bridge(nightly: pd.DataFrame, device: str, metric: str, reference: str = REFERENCE) -> pd.Series:
    """`device`'s nightly `metric` shifted onto `reference`'s scale (value − median difference).
    Raises ValueError if the metric is not bridgeable for that pair."""
    if metric in NEVER_BRIDGE:
        raise ValueError(f"{metric} is never bridged across devices")
    if device == reference:
        return _clean(nightly)[lambda x: x.device == device].set_index("night")[metric]
    ag = agreement(nightly, device, reference).set_index("metric")
    if metric not in ag.index or not ag.loc[metric, "bridgeable"]:
        why = ag.loc[metric, "reason"] if metric in ag.index else "metric unavailable"
        raise ValueError(f"{device}→{reference} {metric} not bridgeable ({why})")
    s = _clean(nightly)[lambda x: x.device == device].set_index("night")[metric]
    return s - ag.loc[metric, "median_diff"]


def switches(nightly: pd.DataFrame, devices=("garmin", "watch", REFERENCE),
             window: int = SWITCH_WINDOW) -> pd.DataFrame:
    """Hand-overs between consecutive devices (ordered by first night). For each, the overlap nights and,
    per metric, the median of the last `window` nights of the earlier device vs the first `window` nights
    of the next. With no overlap the jump mixes device offset and real change and can't be split."""
    n = _clean(nightly)
    spans = (n[n.device.isin(devices)].groupby("device").night.agg(["min", "max"]).sort_values("min"))
    rows = []
    order = list(spans.index)
    for prev, nxt in zip(order, order[1:]):
        p = n[n.device == prev].set_index("night").sort_index()
        q = n[n.device == nxt].set_index("night").sort_index()
        overlap = len(p.index.intersection(q.index))
        before = p[p.index < q.index.min()].tail(window)
        after = q[q.index > p.index.max()].head(window) if overlap == 0 else q.head(window)
        if after.empty:  # the next device was worn only inside a gap of the earlier one
            after = q.head(window)
        for col in METRICS:
            if col in p and col in q:
                rows.append(dict(from_device=prev, to_device=nxt, last_night=p.index.max().date(),
                                 first_night=q.index.min().date(), overlap_nights=overlap, metric=col,
                                 before_median=before[col].median(), after_median=after[col].median(),
                                 jump=after[col].median() - before[col].median(),
                                 n_before=before[col].notna().sum(), n_after=after[col].notna().sum()))
    return pd.DataFrame(rows, columns=SWITCH_COLS)


def main() -> None:
    from load_apple_health import nightly as load_nightly
    n = load_nightly()
    pd.set_option("display.width", 200)
    print("# Device bridge (reference = Oura)\n")
    for dev in ("watch", "garmin"):
        ag = agreement(n, dev)
        shared = int(ag.n.max()) if len(ag) else 0
        print(f"## {dev} vs {REFERENCE}: {shared} shared nights")
        if shared == 0:
            print("no nights worn with both: nothing from this device can be put on the reference scale")
        else:
            print(ag[["metric", "n", "median_diff", "mean_diff", "loa_low", "loa_high", "tolerance", "bridgeable",
                      "reason"]].round(2).to_string(index=False))
        print()
    sw = switches(n)
    sw = sw[sw.overlap_nights == 0]  # pairs with overlap are covered by the agreement tables above
    print("## Device switches without overlap (jump = after − before; no overlap means device offset and real change are mixed)")
    if len(sw):
        print(sw[["from_device", "to_device", "last_night", "first_night", "overlap_nights", "metric",
                  "before_median", "after_median", "jump"]].round(2).to_string(index=False))
    print(f"\nNever bridged: {', '.join(sorted(NEVER_BRIDGE))}.")


if __name__ == "__main__":
    main()
