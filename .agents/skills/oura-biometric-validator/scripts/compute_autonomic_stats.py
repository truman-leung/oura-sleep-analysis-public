#!/usr/bin/env python3
"""Autonomic, load and timing statistics from Oura API v2 data (stdlib only, read-only).

Per long_sleep night:
  ln_rmssd, lnRMSSD_7d (+ valid-night count and an insufficiency flag), 7-day CV% of ln_rmssd,
  a trailing 28-day clean baseline shifted by one day (no leakage), SWC band (+/-0.5 SD),
  an acute alert (< -1.5 SD), ln(RMSSD)/RR ratio, a saturation/strain pattern flag that reads
  HRV together with lowest HR, and HR nadir position (% of the period, from timestamped bins).
Per day: uncoupled EWMA7 / EWMA28 of active_calories and their difference (never a ratio).
Whole window: Sleep Regularity Index (SRI) and social jetlag (SJL).
Time zones: jet-lag masks after UTC-offset changes (heuristic, labelled as such).
Staging: expected Oura-minus-PSG bias for Deep and REM from Altini & Kinnunen 2021 (flag when |bias| > 15 min).

Usage:
  python3 compute_autonomic_stats.py [--input DIR_OR_FILE] [--start D] [--end D]
         [--exclude START:END ...] [--nights 14] [--csv out.csv]

Thresholds not anchored to a verified source are labelled "heuristic" in the output.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics as st
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _oura_io import bins, companion_source, finite, load_endpoint, parse_ts, utc_offset_h  # noqa: E402

LAMBDA = lambda n: 2.0 / (n + 1)  # noqa: E731  EWMA decay for an n-day span
NADIR_EARLY, NADIR_LATE = 0.33, 0.66  # heuristic thirds of the sleep period
# Altini & Kinnunen 2021 (PMID 34201861, Table 3, full-text-verified): Bland-Altman bias = a - b*ref (min),
# Gen2 ring, healthy adults -> indirect for Gen4 and for UARS.
STAGE_BIAS = {"deep": (26.85, 0.32), "rem": (42.83, 0.45)}
BIAS_FLAG_MIN = 15.0


def stage_bias(oura_min: float | None, stage: str) -> float | None:
    """Expected Oura-minus-PSG bias at this Oura value: solve O = ref + a - b*ref for ref."""
    if oura_min is None:
        return None
    a, b = STAGE_BIAS[stage]
    ref = max((oura_min - a) / (1 - b), 0.0)  # PSG minutes can't be negative
    return a - b * ref


def _d(s: str) -> date:
    return date.fromisoformat(s)


def parse_excludes(specs: list[str]) -> list[tuple[date, date]]:
    out = []
    for s in specs or []:
        a, _, b = s.partition(":")
        out.append((_d(a), _d(b or a)))
    return out


def excluded(day: date, ranges) -> bool:
    return any(a <= day <= b for a, b in ranges)


def sd(xs):
    return st.stdev(xs) if len(xs) >= 2 else None


def hr_nadir(rec: dict) -> dict:
    """Nadir position from timestamped 5-min HR bins (never from array index alone)."""
    b = [(t, v) for t, v in bins(rec.get("heart_rate")) if finite(v) and v > 0]
    t0, t1 = parse_ts(rec.get("bedtime_start")), parse_ts(rec.get("bedtime_end"))
    if not b or not t0 or not t1 or t1 <= t0:
        return {"hr_nadir_pct": None, "nadir_shape": None}
    tmin, vmin = min(b, key=lambda x: (x[1], x[0]))
    pct = (tmin - t0).total_seconds() / (t1 - t0).total_seconds()
    shape = "early" if pct < NADIR_EARLY else "late" if pct > NADIR_LATE else "mid"
    return {"hr_nadir_pct": round(100 * pct, 1), "hr_nadir_bpm": vmin, "nadir_shape": shape}


def nightly(sleep: list[dict], ranges) -> list[dict]:
    rows = []
    for r in sleep:
        if r.get("type") != "long_sleep":
            continue
        day = _d(r["day"])
        hrv, ahr = r.get("average_hrv"), r.get("average_heart_rate")
        row = {
            "day": day,
            "rmssd": hrv if finite(hrv) and hrv > 0 else None,
            "lowest_hr": r.get("lowest_heart_rate") if finite(r.get("lowest_heart_rate")) else None,
            "avg_hr": ahr if finite(ahr) and ahr > 0 else None,
            "excluded": excluded(day, ranges),
            "utc_offset_h": utc_offset_h(r.get("bedtime_start")),
            "bedtime_start": r.get("bedtime_start"),
            "bedtime_end": r.get("bedtime_end"),
        }
        row["ln_rmssd"] = math.log(row["rmssd"]) if row["rmssd"] else None
        row["rr_ms"] = 60000.0 / row["avg_hr"] if row["avg_hr"] else None
        row["ln_rmssd_rr_ratio"] = (row["ln_rmssd"] / row["rr_ms"] * 1000) if row["ln_rmssd"] and row["rr_ms"] else None
        row.update(hr_nadir(r))
        for st_, key in (("deep", "deep_sleep_duration"), ("rem", "rem_sleep_duration")):
            v = r.get(key)
            bias = stage_bias(v / 60, st_) if finite(v) else None
            row[f"{st_}_min"] = v / 60 if finite(v) else None
            row[f"{st_}_expected_bias_min"] = bias
            row[f"{st_}_bias_flag"] = bias is not None and abs(bias) > BIAS_FLAG_MIN
        rows.append(row)
    # one long_sleep per day: keep the longest period
    by = {}
    for row, r in zip(rows, [x for x in sleep if x.get("type") == "long_sleep"]):
        dur = r.get("time_in_bed") or 0
        if row["day"] not in by or dur > by[row["day"]][1]:
            by[row["day"]] = (row, dur)
    return [v[0] for _, v in sorted(by.items())]


def rolling(rows: list[dict]) -> None:
    idx = {r["day"]: r for r in rows}
    for r in rows:
        d = r["day"]
        win = [idx[d - timedelta(days=k)] for k in range(7) if (d - timedelta(days=k)) in idx]
        ln7 = [w["ln_rmssd"] for w in win if w["ln_rmssd"] is not None and not w["excluded"]]
        hr7 = [w["lowest_hr"] for w in win if w["lowest_hr"] is not None and not w["excluded"]]
        r["ln7_n"] = len(ln7)
        r["ln7"] = st.mean(ln7) if ln7 else None
        r["ln7_cv_pct"] = (100 * sd(ln7) / st.mean(ln7)) if len(ln7) >= 2 and st.mean(ln7) else None
        r["hr7"] = st.mean(hr7) if hr7 else None
        # trailing 28-day clean baseline ending the day before (shift 1)
        base = [idx[d - timedelta(days=k)] for k in range(1, 29) if (d - timedelta(days=k)) in idx]
        bl = [b["ln_rmssd"] for b in base if b["ln_rmssd"] is not None and not b["excluded"]]
        bh = [b["lowest_hr"] for b in base if b["lowest_hr"] is not None and not b["excluded"]]
        mu, s = (st.mean(bl), sd(bl)) if len(bl) >= 7 else (None, None)
        r["base_n"], r["base_ln_mu"], r["base_ln_sd"] = len(bl), mu, s
        base_cv = (100 * s / mu) if mu and s else None
        need = 5 if (base_cv or 0) > 10 else 3
        r["ln7_insufficient"] = r["ln7_n"] < need
        hmu, hs = (st.mean(bh), sd(bh)) if len(bh) >= 7 else (None, None)
        r["z_ln7"] = (r["ln7"] - mu) / s if r["ln7"] is not None and mu is not None and s else None
        r["z_ln_today"] = (r["ln_rmssd"] - mu) / s if r["ln_rmssd"] is not None and mu is not None and s else None
        r["z_hr7"] = (r["hr7"] - hmu) / hs if r["hr7"] is not None and hmu is not None and hs else None
        z = r["z_ln7"]
        r["swc"] = None if z is None else "below" if z < -0.5 else "above" if z > 0.5 else "within"
        r["acute_alert"] = r["z_ln_today"] is not None and r["z_ln_today"] < -1.5
        zh = r["z_hr7"]
        if z is None or zh is None:
            r["pattern"] = None
        elif z < -0.5 and zh < -0.5:
            r["pattern"] = "hrv_down_hr_down (possible vagal saturation; heuristic)"
        elif z < -0.5 and zh > 0.5:
            r["pattern"] = "hrv_down_hr_up (load / sympathetic shift)"
        elif z > 0.5 and zh > 0.5:
            r["pattern"] = "hrv_up_hr_up (check arousal-driven RMSSD; see HRV paradox)"
        else:
            r["pattern"] = "neutral"


def ewma_load(activity: list[dict]) -> list[dict]:
    """Uncoupled EWMA: the chronic EWMA is updated through t-1 only; report the difference.
    The decay follows calendar days: after k-1 missing days the old value keeps weight (1 - lambda)^k."""
    days = sorted({_d(a["day"]): a.get("active_calories") for a in activity if a.get("day")}.items())
    out, a7, c28, last = [], None, None, None
    for d, kcal in days:
        prev_c = c28
        gap = (d - last).days if last else 1
        w = lambda n: LAMBDA(n) if gap == 1 else 1 - (1 - LAMBDA(n)) ** gap  # noqa: E731
        if finite(kcal):
            a7 = kcal if a7 is None else a7 + w(7) * (kcal - a7)
        out.append({"day": d, "active_calories": kcal, "ewma7": a7, "ewma28_prior": prev_c,
                    "load_delta": (a7 - prev_c) if a7 is not None and prev_c is not None else None})
        if finite(kcal):
            c28 = kcal if c28 is None else c28 + w(28) * (kcal - c28)
            last = d
    return out


def sleep_regularity(sleep: list[dict], start: date, end: date) -> dict:
    """SRI = 200 * P(same sleep/wake state at t and t+24h) - 100 on a 5-min grid.
    The grid is each night's own local wall clock (UTC + that record's bedtime_start offset), so
    the result does not depend on the host's time zone and t+24h means the same clock time across
    DST changes and travel. Only pairs where both times are covered count: before noon by that day's record,
    from noon on by the next day's (Oura files an evening under the wake-up day)."""
    asleep: set[int] = set()
    covered: set[date] = set()
    epoch = date(1970, 1, 1)
    for r in sleep:
        if r.get("type") in ("deleted", "rest") or not r.get("sleep_phase_5_min"):
            continue
        t0 = parse_ts(r.get("bedtime_start"))
        if not t0 or t0.utcoffset() is None:
            continue
        covered.add(_d(r["day"]))
        local0 = t0.timestamp() + t0.utcoffset().total_seconds()
        for i, c in enumerate(r["sleep_phase_5_min"]):
            if c in "123":
                asleep.add(int((local0 + 300 * i) // 300))
    if not covered:
        return {"sri": None, "pairs": 0}
    lo, hi = (start - epoch).days * 288, (end - epoch).days * 288
    same = pairs = 0
    for b in range(lo, hi - 288):
        d1 = epoch + timedelta(days=(b + 144) // 288)  # wake-up day whose record covers this bin
        if d1 in covered and (d1 + timedelta(days=1)) in covered:
            pairs += 1
            same += (b in asleep) == ((b + 288) in asleep)
    return {"sri": round(200 * same / pairs - 100, 1) if pairs else None, "pairs_5min": pairs,
            "note": "covered = wake-up days with any non-deleted sleep record; uncovered days are skipped, not scored as wake"}


def _local_h(ts: str) -> float | None:
    t = parse_ts(ts)
    if not t:
        return None
    h = t.hour + t.minute / 60
    return h - 24 if h >= 12 else h  # unwrap: 23:00 -> -1.0, 01:00 -> +1.0


def social_jetlag(rows: list[dict]) -> dict:
    wk, we = [], []
    for r in rows:
        if r["excluded"]:
            continue
        a, b = _local_h(r["bedtime_start"]), parse_ts(r["bedtime_end"])
        if a is None or b is None:
            continue
        mid = a + (parse_ts(r["bedtime_end"]) - parse_ts(r["bedtime_start"])).total_seconds() / 7200
        (we if r["day"].weekday() >= 5 else wk).append(mid)
    if not wk or not we:
        return {"sjl_min": None}
    return {"sjl_min": round(60 * (st.mean(we) - st.mean(wk)), 1), "n_weekend": len(we), "n_weekday": len(wk),
            "definition": "mean weekend (Sat/Sun wake-up) midpoint - mean weekday midpoint, local clock"}


def jetlag_masks(rows: list[dict]) -> list[dict]:
    out, prev = [], None
    for r in rows:
        off = r["utc_offset_h"]
        if off is None:
            continue
        if prev is not None and off != prev[1]:
            delta = (off - prev[1] + 12) % 24 - 12  # shortest way round: +9 to -8 is 7 h east, not 17 h west
            east = delta > 0
            # skip 1-h DST transitions (same zone, no travel)
            if abs(delta) > 1:
                n = math.ceil(abs(delta) / (1.0 if east else 1.5)) + 2
                out.append({"change_day": r["day"].isoformat(), "delta_h": delta,
                            "direction": "east" if east else "west", "mask_days": n,
                            "mask_through": (r["day"] + timedelta(days=n - 1)).isoformat(),
                            "rule": "ceil(|d|/1.0)+2 east, ceil(|d|/1.5)+2 west (heuristic, not from a verified source)"})
        prev = (r["day"], off)
    return out


def _fmt(v):
    if isinstance(v, float):
        return round(v, 4)
    if isinstance(v, date):
        return v.isoformat()
    return v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", help="cache dir (default <repo>/.oura_cache) or a sleep payload file")
    ap.add_argument("--activity", help="daily_activity payload file (default: same cache; none for a file)")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--exclude", action="append", default=[], help="START:END Oura days to drop from baselines")
    ap.add_argument("--nights", type=int, default=14, help="per-night rows to print (tail)")
    ap.add_argument("--csv", help="write every night to this CSV")
    a = ap.parse_args(argv)

    sleep, _ = load_endpoint("sleep", a.input)
    try:
        activity, _ = load_endpoint("daily_activity", a.activity or companion_source("daily_activity", a.input))
    except FileNotFoundError:
        activity = []
    lo, hi = (_d(a.start) if a.start else date.min), (_d(a.end) if a.end else date.max)
    ranges = parse_excludes(a.exclude)
    rows = nightly(sleep, ranges)
    rolling(rows)
    rows = [r for r in rows if lo <= r["day"] <= hi]
    load = [x for x in ewma_load(activity) if lo <= x["day"] <= hi]
    if not rows:
        print(json.dumps({"error": "no long_sleep nights in range"}))
        return 1
    start, end = rows[0]["day"], rows[-1]["day"]
    summary = {
        "range": [start.isoformat(), end.isoformat()],
        "nights": len(rows),
        "excluded_nights": sum(r["excluded"] for r in rows),
        "ln7_insufficient_nights": sum(r["ln7_insufficient"] for r in rows),
        "acute_alerts": [r["day"].isoformat() for r in rows if r["acute_alert"] and not r["excluded"]],
        "sleep_regularity": sleep_regularity([s for s in sleep if lo <= _d(s["day"]) <= hi], start, end + timedelta(days=1)),
        "social_jetlag": social_jetlag(rows),
        "jetlag_masks": jetlag_masks(rows),
        "load_latest": {k: _fmt(v) for k, v in load[-1].items()} if load else None,
        "nadir_thresholds": {"early_lt": NADIR_EARLY, "late_gt": NADIR_LATE, "status": "heuristic"},
        "stage_bias": {"source": "PMID 34201861 Table 3 (Gen2, healthy adults; indirect for Gen4/UARS)",
                       "flag_if_abs_bias_gt_min": BIAS_FLAG_MIN,
                       "deep_flagged_nights": sum(bool(r.get("deep_bias_flag")) for r in rows),
                       "rem_flagged_nights": sum(bool(r.get("rem_bias_flag")) for r in rows)},
    }
    keys = ["day", "rmssd", "ln_rmssd", "ln7", "ln7_n", "ln7_insufficient", "ln7_cv_pct", "base_n", "z_ln7",
            "z_ln_today", "swc", "acute_alert", "lowest_hr", "z_hr7", "pattern", "ln_rmssd_rr_ratio",
            "hr_nadir_pct", "nadir_shape", "deep_min", "deep_expected_bias_min", "deep_bias_flag",
            "rem_min", "rem_expected_bias_min", "rem_bias_flag", "excluded"]
    if a.csv:
        with open(a.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            for r in rows:
                w.writerow({k: _fmt(r.get(k)) for k in keys})
        summary["csv"] = a.csv
    summary["nights_tail"] = [{k: _fmt(r.get(k)) for k in keys} for r in rows[-a.nights:]]
    print(json.dumps(summary, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
