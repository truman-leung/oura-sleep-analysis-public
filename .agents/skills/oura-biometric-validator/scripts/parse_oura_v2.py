"""Deterministic Oura API v2 ingestion + quality audit (local only, no network).

    uv run python .agents/skills/oura-biometric-validator/scripts/parse_oura_v2.py --cache --window-days 30
    uv run python .agents/skills/oura-biometric-validator/scripts/parse_oura_v2.py --input sleep.json --window-days 30 --end-date YYYY-MM-DD

Input: either the project cache (--cache, via scripts/load_cache.py, newest-fetch-wins dedup)
or a raw API export of /v2/usercollection/sleep (--input: a JSON list or {"data": [...]}).

What it reports (never composite scores as endpoints):
  * per-day sync/wear status: long_sleep | naps_only | not_yet_synced | missing (likely not worn
    or never synced; with --cache, daily_activity.non_wear_time >= 18 h upgrades it to not_worn)
  * record filtering: long_sleep is primary; rest/deleted dropped; sleep/late_nap kept as naps
  * sleep_algorithm_version mix, ring hardware (cache only), bedtime_edit flags
  * sleep_phase_5_min verification (1=deep 2=light 3=REM 4=awake) against scalar durations
  * SpO2 guard: readable only when the night's TST > 3 h and hardware is gen3+
  * trailing 30- and 90-day personal z-scores (shift(1), no leakage) for lowest HR,
    ln(RMSSD) and temperature deviation

Exit status is 0 even when nights fail checks: failures are data, reported in the output.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

PHASE_CODES = {"1": "deep", "2": "light", "3": "rem", "4": "awake"}
SCALAR = {"deep": "deep_sleep_duration", "light": "light_sleep_duration",
          "rem": "rem_sleep_duration", "awake": "awake_time"}
# Scalars come from 30-s staging; the 5-min string is a coarser summary, and per-stage gaps of
# 10-30 min are common. So the check that matters is the code mapping (an inverted 1/4 mapping gives gaps
# of hours); the size tolerance only flags gross disagreement.
PHASE_TOLERANCE_S = 1800
SPO2_MIN_TST_S = 3 * 3600
GEN3_PLUS = {"gen3", "gen4", "gen5", "oura_ring_4", "oura_ring_5"}
NAP_TYPES = {"sleep", "late_nap"}
DROP_TYPES = {"rest", "deleted"}


def load_input(path: str | Path) -> pd.DataFrame:
    body = json.loads(Path(path).read_text())
    rows = body.get("data", body) if isinstance(body, dict) else body
    return pd.DataFrame(rows)


def phase_check(rec: pd.Series) -> dict:
    """Seconds per stage from sleep_phase_5_min vs the scalar durations.

    phase_mapping_ok: the canonical 1=deep 2=light 3=REM 4=awake mapping fits the scalars better
    than every other permutation of the four codes (catches inverted community mappings).
    """
    from itertools import permutations
    s = rec.get("sleep_phase_5_min")
    s = s if isinstance(s, str) else ""
    out = {"phase_string_len": len(s), "phase_ok": None, "phase_max_abs_diff_s": None}
    if not s:
        return out
    diffs = {}
    for code, stage in PHASE_CODES.items():
        from_string = s.count(code) * 300
        scalar = rec.get(SCALAR[stage])
        if scalar is None or (isinstance(scalar, float) and np.isnan(scalar)):
            continue
        diffs[stage] = from_string - scalar
    if len(diffs) == 4:
        counts = {c: s.count(c) * 300 for c in PHASE_CODES}
        stages = list(PHASE_CODES.values())
        scal = {st: float(rec.get(SCALAR[st])) for st in stages}
        def err(mapping):
            return sum(abs(counts[c] - scal[st]) for c, st in zip(PHASE_CODES, mapping))
        best = min(permutations(stages), key=err)
        # fail only when another mapping fits clearly better (ties happen when two stages are similar)
        out["phase_mapping_ok"] = bool(err(tuple(stages)) - err(best) <= PHASE_TOLERANCE_S)
    if diffs:
        worst = max(diffs.values(), key=abs)
        out["phase_max_abs_diff_s"] = int(worst)
        out["phase_ok"] = bool(abs(worst) <= PHASE_TOLERANCE_S and out.get("phase_mapping_ok", True))
        out.update({f"phase_diff_{k}_s": int(v) for k, v in diffs.items()})
    return out


def mapping_check(long_sleep: pd.DataFrame) -> dict:
    """Dataset-level code-mapping test: summed |string - scalar| error over all nights for every
    permutation of the four codes. Single nights can tie (e.g. deep ~ awake minutes); across many
    nights an inverted mapping is unmistakable."""
    from itertools import permutations
    stages = list(PHASE_CODES.values())
    tot: dict[tuple, float] = {}
    for _, r in long_sleep.iterrows():
        s = r.get("sleep_phase_5_min")
        if not isinstance(s, str) or not s or any(pd.isna(r.get(SCALAR[st])) for st in stages):
            continue
        counts = [s.count(c) * 300 for c in PHASE_CODES]
        for perm in permutations(stages):
            tot[perm] = tot.get(perm, 0.0) + sum(abs(n - float(r[SCALAR[st]])) for n, st in zip(counts, perm))
    if not tot:
        return {"mapping_ok": None}
    best = min(tot, key=tot.get)
    return {"mapping_ok": best == tuple(stages), "best_mapping": dict(zip(PHASE_CODES, best)),
            "canonical_error_h": round(tot[tuple(stages)] / 3600, 1), "best_error_h": round(tot[best] / 3600, 1)}


def zscores(series: pd.Series, window: int) -> pd.Series:
    """Trailing personal z-score against the previous `window` calendar days (shift(1))."""
    s = series.astype(float)
    prior = s.shift(1).rolling(f"{window}D", min_periods=max(7, window // 4))
    return (s - prior.mean()) / prior.std()


def audit(sleep: pd.DataFrame, end: date, window_days: int,
          hardware: str | None = None, activity: pd.DataFrame | None = None,
          today: date | None = None) -> dict:
    today = today or date.today()
    start = end - timedelta(days=window_days - 1)
    sleep = sleep.copy()
    sleep["day"] = pd.to_datetime(sleep["day"]).dt.date
    types = sleep["type"].value_counts().to_dict()
    kept = sleep[~sleep["type"].isin(DROP_TYPES)]
    long_ = kept[kept["type"] == "long_sleep"].copy()
    naps = kept[kept["type"].isin(NAP_TYPES)]

    # one long_sleep per day: keep the longest in-bed period if Oura returned two
    # (time_in_bed first, total_sleep_duration breaks ties / fills a missing time_in_bed)
    keys = [k for k in ("time_in_bed", "total_sleep_duration") if k in long_.columns]
    long_ = (long_.sort_values(keys, na_position="first", kind="mergesort")
                  .drop_duplicates("day", keep="last").set_index("day").sort_index())

    # ---- full-history metrics for baselines ------------------------------------
    m = pd.DataFrame(index=pd.to_datetime(long_.index))
    m["lowest_hr"] = long_["lowest_heart_rate"].to_numpy(dtype=float)
    hrv = long_["average_hrv"].to_numpy(dtype=float)
    m["ln_rmssd"] = np.log(np.where(hrv > 0, hrv, np.nan))
    if "readiness" in long_:
        m["temp_dev"] = [(r or {}).get("temperature_deviation") if isinstance(r, dict) else np.nan
                         for r in long_["readiness"]]
    for col in ("lowest_hr", "ln_rmssd", "temp_dev"):
        if col in m:
            m[f"{col}_z30"] = zscores(m[col], 30)
            m[f"{col}_z90"] = zscores(m[col], 90)

    # ---- per-day audit within the window --------------------------------------
    nonwear = {}
    if activity is not None and len(activity):
        a = activity.copy()
        a["day"] = pd.to_datetime(a["day"]).dt.date
        nonwear = dict(zip(a["day"], a.get("non_wear_time", pd.Series(dtype=float))))
    hw_ok = (hardware or "").lower() in GEN3_PLUS if hardware else None
    days = []
    for i in range(window_days):
        d = start + timedelta(days=i)
        row: dict = {"day": d.isoformat()}
        if d in long_.index:
            r = long_.loc[d]
            row["status"] = "long_sleep"
            tst = r.get("total_sleep_duration")
            tst = None if pd.isna(tst) else float(tst)
            row["tst_h"] = None if tst is None else round(tst / 3600, 2)
            algo = r.get("sleep_algorithm_version")
            row["algorithm"] = None if pd.isna(algo) else algo
            row["bedtime_edit"] = r.get("sleep_analysis_reason") == "bedtime_edit"
            row.update(phase_check(r))
            row["spo2_readable"] = bool(tst is not None and tst > SPO2_MIN_TST_S and hw_ok is not False)
            if hw_ok is None:
                row["spo2_note"] = "hardware unknown (no ring_configuration): verify gen3+"
            ts = pd.Timestamp(d)
            if ts in m.index:
                for c in m.columns:
                    v = m.at[ts, c]
                    row[c] = None if pd.isna(v) else round(float(v), 3)
        elif d in set(naps["day"]):
            row["status"] = "naps_only"
        elif d >= today - timedelta(days=1):
            row["status"] = "not_yet_synced"
        else:
            nw = nonwear.get(d)
            nw = None if pd.isna(nw) else nw
            if nw is not None and nw >= 18 * 3600:
                row["status"] = "not_worn"
            elif nw is not None:
                row["status"] = "worn_no_sleep_record"   # ring worn: check app sync / edit in app
            else:
                row["status"] = "missing"
            if nw is not None:
                row["non_wear_h"] = round(nw / 3600, 1)
        days.append(row)

    win = [r for r in days if r["status"] == "long_sleep"]
    summary = {
        "window": [start.isoformat(), end.isoformat()],
        "record_types_all_history": types,
        "hardware": hardware,
        "status_counts": pd.Series([r["status"] for r in days]).value_counts().to_dict(),
        "algorithm_versions": sorted({r.get("algorithm") for r in win if r.get("algorithm")}),
        "bedtime_edit_days": [r["day"] for r in win if r.get("bedtime_edit")],
        "phase_code_mapping": mapping_check(long_[[c for c in long_.columns]].loc[
            [d for d in long_.index if start <= d <= end]]),
        "phase_check_failures": [r["day"] for r in win if r.get("phase_ok") is False],
        "spo2_unreadable_days": [r["day"] for r in win if not r.get("spo2_readable")],
        "acute_flags_|z|>=1.5": [
            {"day": r["day"], **{k: r[k] for k in r if k.endswith("_z30") and r[k] is not None and abs(r[k]) >= 1.5}}
            for r in win if any(k.endswith("_z30") and r[k] is not None and abs(r[k]) >= 1.5 for k in r)
        ],
    }
    if len(summary["algorithm_versions"]) > 1:
        summary["warning"] = "sleep_algorithm_version changes inside the window: do not pool"
    return {"summary": summary, "days": days}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--input", help="raw /v2/usercollection/sleep JSON export")
    src.add_argument("--cache", action="store_true", help="use the project .oura_cache via scripts/load_cache.py")
    ap.add_argument("--window-days", type=int, default=30)
    ap.add_argument("--end-date", help="YYYY-MM-DD (default: latest day in the data)")
    ap.add_argument("--hardware", help="ring hardware_type if not using --cache (e.g. gen3, gen4)")
    ap.add_argument("--today", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)

    activity, hardware = None, a.hardware
    if a.cache:
        root = Path(__file__).resolve().parents[4]
        sys.path.insert(0, str(root / "scripts"))
        from load_cache import load  # noqa: E402
        sleep = load("sleep")
        try:
            activity = load("daily_activity")
            rc = load("ring_configuration")
            hardware = hardware or (rc["hardware_type"].dropna().iloc[-1] if len(rc) else None)
        except Exception:  # noqa: BLE001 - optional covariates
            pass
    else:
        sleep = load_input(a.input)
    if sleep.empty:
        print(json.dumps({"error": "no sleep records"}))
        return 1
    end = date.fromisoformat(a.end_date) if a.end_date else pd.to_datetime(sleep["day"]).max().date()
    today = date.fromisoformat(a.today) if a.today else None
    print(json.dumps(audit(sleep, end, a.window_days, hardware, activity, today), indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
