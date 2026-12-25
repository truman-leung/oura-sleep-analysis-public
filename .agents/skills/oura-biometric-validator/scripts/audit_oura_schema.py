#!/usr/bin/env python3
"""Deterministic schema / QA audit of Oura API v2 sleep payloads. Stdlib only; prints JSON.

    python3 audit_oura_schema.py                        # project cache (.oura_cache/)
    python3 audit_oura_schema.py --input sleep.json --ring-config ring.json --start YYYY-MM-DD
    python3 audit_oura_schema.py --nights               # include one row per long_sleep night

Checks, per references/data-access-and-preprocessing.md (rule 5):
  * partitions `sleep` into long_sleep (primary) vs naps (sleep, late_nap) vs rest vs deleted;
  * hypnogram encoding: count('1')*300 vs deep_sleep_duration and count('4')*300 vs awake_time
    within --phase-tol seconds (default 300), plus a dataset-level test that 1=deep,2=light,3=REM,4=awake
    fits better than any other permutation;
  * sleep_analysis_reason == "bedtime_edit" (refresh trailing 3-7 days; arrays may be truncated);
  * heart_rate / hrv bins timestamped as timestamp + i*interval, bin offset vs bedtime_start,
    and PPG validity (< 80 % non-null bins = flagged);
  * changepoints: sleep_algorithm_version, ring_id, UTC offset, ring_configuration
    hardware_type / firmware_version across cache snapshots.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from collections import Counter
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _oura_io import bins, companion_source, load_endpoint, parse_ts, utc_offset_h  # noqa: E402

STAGE_FIELDS = {"1": "deep_sleep_duration", "2": "light_sleep_duration", "3": "rem_sleep_duration", "4": "awake_time"}
PPG_MIN_VALID = 0.80
NAP_TYPES = {"sleep", "late_nap"}


def phase_check(r: dict, tol: float) -> dict:
    ph = r.get("sleep_phase_5_min") or ""
    out = {"phase_len": len(ph)}
    for code, field in (("1", "deep_sleep_duration"), ("4", "awake_time")):
        scal = r.get(field)
        if scal is None or not ph:
            out[f"{field}_diff_s"] = None
            continue
        out[f"{field}_diff_s"] = ph.count(code) * 300 - scal
    diffs = [abs(v) for k, v in out.items() if k.endswith("_diff_s") and v is not None]
    out["phase_ok"] = bool(diffs) and max(diffs) <= tol
    return out


def mapping_check(long_sleep: list[dict]) -> dict:
    """Dataset-level: total |count(code)*300 - scalar| summed over stages, for every code permutation."""
    usable = [r for r in long_sleep if r.get("sleep_phase_5_min")
              and any(r.get(f) is not None for f in STAGE_FIELDS.values())]
    if not usable:  # nothing to test: unknown, not confirmed
        return {"documented_1234_mean_abs_err_s": None, "best_permutation": None,
                "best_mean_abs_err_s": None, "encoding_confirmed": None}

    def err(perm):
        tot = 0.0
        for r in usable:
            ph = r["sleep_phase_5_min"]
            for code, field in zip(perm, STAGE_FIELDS.values()):
                if r.get(field) is not None:
                    tot += abs(ph.count(code) * 300 - r[field])
        return tot / len(usable)
    scores = {"".join(p): err(p) for p in itertools.permutations("1234")}
    best = min(scores, key=scores.get)
    return {"documented_1234_mean_abs_err_s": round(scores["1234"], 1), "best_permutation": best,
            "best_mean_abs_err_s": round(scores[best], 1), "encoding_confirmed": best == "1234"}


def ppg(r: dict, key: str) -> dict:
    b = bins(r.get(key))
    if not b:
        return {f"{key}_bins": 0, f"{key}_valid_frac": None, f"{key}_offset_s": None}
    valid = sum(v is not None for _, v in b) / len(b)
    start = parse_ts(r.get("bedtime_start"))
    off = (b[0][0] - start).total_seconds() if start else None
    return {f"{key}_bins": len(b), f"{key}_valid_frac": round(valid, 3), f"{key}_offset_s": off}


def audit(sleep: list[dict], ring_snaps: list[dict] | None = None, start: str | None = None,
          end: str | None = None, tol: float = 300.0, per_night: bool = False) -> dict:
    recs = [r for r in sleep if (not start or r.get("day", "") >= start) and (not end or r.get("day", "") <= end)]
    types = Counter(r.get("type") for r in recs)
    ls = sorted((r for r in recs if r.get("type") == "long_sleep"), key=lambda r: (r["day"], r.get("bedtime_start", "")))
    naps = [r for r in recs if r.get("type") in NAP_TYPES]
    multi = [d for d, c in Counter(r["day"] for r in ls).items() if c > 1]

    nights = []
    for r in ls:
        row = {"day": r["day"], "id": r.get("id"), "reason": r.get("sleep_analysis_reason"),
               "algo": r.get("sleep_algorithm_version"), "ring_id": r.get("ring_id"),
               "utc_offset_h": utc_offset_h(r.get("bedtime_start"))}
        row.update(phase_check(r, tol))
        row.update(ppg(r, "heart_rate"))
        row.update(ppg(r, "hrv"))
        vf = [row[k] for k in ("heart_rate_valid_frac", "hrv_valid_frac") if row[k] is not None]
        row["ppg_low_validity"] = bool(vf) and min(vf) < PPG_MIN_VALID
        row["ppg_missing"] = not vf
        row["bedtime_edit"] = r.get("sleep_analysis_reason") == "bedtime_edit"
        nights.append(row)

    cps = []
    for field in ("algo", "ring_id", "utc_offset_h"):
        prev = None
        for i, n in enumerate(nights):
            if i and n[field] != prev:
                cps.append({"field": field, "day": n["day"], "from": prev, "to": n[field]})
            prev = n[field]
    ring_hist = []
    for s in sorted(ring_snaps or [], key=lambda s: s["fetched_utc"]):
        for row in s["rows"]:
            ring_hist.append({"fetched_utc": s["fetched_utc"], "ring": row.get("id"),
                              "hardware_type": row.get("hardware_type"), "firmware_version": row.get("firmware_version"),
                              "set_up_at": row.get("set_up_at")})
    seen: dict = {}
    first_fetch = ring_hist[0]["fetched_utc"] if ring_hist else None
    for h in ring_hist:
        key = h["ring"]
        cur = (h["hardware_type"], h["firmware_version"])
        # a ring id first seen after the first snapshot is a new physical ring (from = None)
        if seen.get(key) != cur and (key in seen or h["fetched_utc"] != first_fetch):
            cps.append({"field": "ring_configuration", "observed_by_fetch": h["fetched_utc"], "ring": key,
                        "from": seen.get(key), "to": cur})
        seen[key] = cur

    diffs = {f: [abs(n[f"{f}_diff_s"]) for n in nights if n.get(f"{f}_diff_s") is not None]
             for f in ("deep_sleep_duration", "awake_time")}
    summary = {
        "range": [ls[0]["day"], ls[-1]["day"]] if ls else None,
        "records_by_type": dict(types), "long_sleep_nights": len(ls), "nap_records": len(naps),
        "days_with_multiple_long_sleep": multi,
        "hypnogram": {
            "per_night_tolerance_s": tol,
            "nights_within_tolerance": sum(n["phase_ok"] for n in nights),
            "median_abs_diff_s": {f: (median(v) if v else None) for f, v in diffs.items()},
            "dataset_mapping": mapping_check(ls),
            "note": "count('4') includes in-period wake the scalar may omit; a per-night miss with a confirmed "
                    "dataset mapping is a scalar/array aggregation gap, not a mis-encoding.",
        },
        "bedtime_edit_days": [n["day"] for n in nights if n["bedtime_edit"]],
        "action_if_bedtime_edit": "re-fetch the trailing 3-7 days; arrays and scalars may be truncated or shifted",
        "ppg": {"low_validity_nights(<80% bins)": [n["day"] for n in nights if n["ppg_low_validity"]],
                "missing_arrays": [n["day"] for n in nights if n["ppg_missing"]],
                "nonzero_bin_offset_nights": [n["day"] for n in nights if n.get("heart_rate_offset_s") not in (None, 0, 0.0)]},
        "sleep_analysis_reason": dict(Counter(n["reason"] for n in nights)),
        "changepoints": cps,
        "ring_configuration_history": ring_hist[-6:],
    }
    out = {"summary": summary}
    if per_night:
        out["nights"] = nights
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Oura API v2 sleep schema / QA audit (JSON to stdout).")
    ap.add_argument("--input", help="sleep payload JSON file or directory (default: project .oura_cache)")
    ap.add_argument("--ring-config", help="ring_configuration payload file or directory (default: same cache; none for a file)")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--phase-tol", type=float, default=300.0)
    ap.add_argument("--nights", action="store_true", help="include per-night rows")
    a = ap.parse_args(argv)
    sleep, _ = load_endpoint("sleep", a.input)
    try:
        _, ring = load_endpoint("ring_configuration", a.ring_config or companion_source("ring_configuration", a.input))
    except FileNotFoundError:
        ring = []
    print(json.dumps(audit(sleep, ring, a.start, a.end, a.phase_tol, a.nights), indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
