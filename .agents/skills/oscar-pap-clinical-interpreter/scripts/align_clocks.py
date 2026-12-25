"""Clock-offset detection between a PAP device and Oura (local only, no network).

    uv run python .agents/skills/oscar-pap-clinical-interpreter/scripts/align_clocks.py --source compiled
    uv run python .agents/skills/oscar-pap-clinical-interpreter/scripts/align_clocks.py --source edf --datalog <SD>/DATALOG

Per night, builds two 1-minute masks: PAP mask-on (sessions) and Oura in-bed (every sleep period
except deleted/rest). With correct clocks, mask-on time lies almost entirely inside Oura in-bed
time, so the score is CONTAINMENT: the share of PAP minutes inside Oura periods, evaluated for
lags in [-180, +180] min. Because in-bed is a superset, containment plateaus over a range of
lags; the decision therefore compares lag 0 against the two 1-hour alternatives:
  * ok                 containment at 0 >= 0.85, or no 1-h lag beats it by >= 0.10
  * probable_1h_shift  containment at +60 or -60 beats lag 0 by >= 0.10 and reaches >= 0.85
  * uncertain          anything else (short or fragmented nights, Oura missed a period)
Trust runs of consecutive nights, not single nights. A positive lag means the PAP clock is
BEHIND true local time (add the lag to PAP timestamps).
Oura times are absolute (ISO offsets); PAP EDF times are naive device-clock local time, read in
--tz. The compiled OSCAR export may apply its own DST fix to a few hours only.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
MAX_LAG = 180


def default_tz() -> str:
    """The subject config's `timezone` (subject.local.json, else the example), or UTC."""
    for name in ("subject.local.json", "subject.example.json"):
        f = ROOT / name
        if f.exists():
            return json.loads(f.read_text()).get("timezone", "UTC")
    return "UTC"


def minute_mask(spans: list[tuple[pd.Timestamp, pd.Timestamp]], t0: pd.Timestamp, n: int) -> np.ndarray:
    m = np.zeros(n, dtype=bool)
    for a, b in spans:
        i = int((a - t0).total_seconds() // 60)
        j = int(np.ceil((b - t0).total_seconds() / 60))
        m[max(i, 0):max(min(j, n), 0)] = True
    return m


def _valid(spans: list[tuple]) -> list[tuple]:
    return [(a, b) for a, b in spans if pd.notna(a) and pd.notna(b) and b > a]


def containment(pap: list[tuple], oura: list[tuple], lags) -> dict[int, float]:
    # pad by the largest lag so no shifted span leaves the grid
    lags = list(lags)
    pad = pd.Timedelta(minutes=max((abs(lag) for lag in lags), default=0))
    t0 = min(min(a for a, _ in pap), min(a for a, _ in oura)) - pad
    t1 = max(max(b for _, b in pap), max(b for _, b in oura)) + pad
    n = int((t1 - t0).total_seconds() // 60) + 1
    o = minute_mask(oura, t0, n)
    out = {}
    for lag in lags:
        sh = pd.Timedelta(minutes=lag)
        p = minute_mask([(a + sh, b + sh) for a, b in pap], t0, n)
        out[lag] = float((p & o).sum() / p.sum()) if p.sum() else 0.0
    return out


def best_lag(pap: list[tuple], oura: list[tuple], max_lag: int = MAX_LAG) -> dict:
    """Containment of PAP minutes inside Oura in-bed at lag 0 and +-60, plus the best lag."""
    pap, oura = _valid(pap), _valid(oura)
    if not pap or not oura:
        return {"lag_min": None, "flag": "no_data"}
    c = containment(pap, oura, sorted({*range(-max_lag, max_lag + 1, 5), -60, 0, 60}))
    best = max(c, key=lambda k: (round(c[k], 2), -abs(k)))
    r = {"c_at_0": round(c[0], 2), "c_at_plus60": round(c[60], 2), "c_at_minus60": round(c[-60], 2),
         "best_lag_min": best, "c_at_best": round(c[best], 2)}
    r["flag"] = classify(c[0], c[60], c[-60])
    r["lag_min"] = {"ok": 0, "probable_1h_shift": 60 if c[60] >= c[-60] else -60}.get(r["flag"])
    return r


def classify(c0: float, cp: float, cm: float) -> str:
    alt = max(cp, cm)
    if alt - c0 >= 0.10 and alt >= 0.85:
        return "probable_1h_shift"
    if c0 >= 0.85 or (alt - c0 < 0.10 and c0 >= 0.6):
        return "ok"
    return "uncertain"


def runs(rows: list[dict]) -> list[dict]:
    """Collapse successive PAP nights with the same flag and lag (ignoring 'uncertain'/'no_data') into runs.
    A skipped night doesn't end a run (the clock error persists); +60 and -60 are different runs."""
    out: list[dict] = []
    for r in rows:
        f = r["flag"]
        if f in ("uncertain", "no_data"):
            continue
        if out and out[-1]["flag"] == f and out[-1]["lag_min"] == r.get("lag_min"):
            out[-1]["to"] = r["cpap_date"]
            out[-1]["nights"] += 1
        else:
            out.append({"flag": f, "lag_min": r.get("lag_min"), "from": r["cpap_date"], "to": r["cpap_date"], "nights": 1})
    return out


def oura_spans(tz: str) -> dict[pd.Timestamp, list[tuple]]:
    sys.path.insert(0, str(ROOT / "scripts"))
    from load_cache import load
    s = load("sleep")
    s = s[~s["type"].isin(["deleted", "rest"])]
    out: dict = {}
    for _, r in s.dropna(subset=["bedtime_start", "bedtime_end"]).iterrows():
        a = pd.Timestamp(r["bedtime_start"]).tz_convert(tz)
        b = pd.Timestamp(r["bedtime_end"]).tz_convert(tz)
        night = (a - pd.Timedelta(hours=12)).normalize().tz_localize(None)  # noon-to-noon cpap_date
        out.setdefault(night, []).append((a, b))
    return out


def localize_wall(start, end, tz: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Both ends of a session as wall-clock times: tz-aware values are converted, naive ones localized.
    A naive time in the repeated fall-back hour is its first (DST) occurrence, unless that puts the end
    before the start; one in the spring-forward gap shifts forward."""
    def one(t, dst=True):
        t = pd.Timestamp(t)
        return t.tz_convert(tz) if t.tzinfo else t.tz_localize(tz, ambiguous=dst, nonexistent="shift_forward")
    a, b = one(start), one(end)
    return a, one(end, dst=False) if b < a else b


def pap_spans_compiled(tz: str) -> dict:
    sys.path.insert(0, str(ROOT / "scripts"))
    from load_oscar import load_sessions
    ses = load_sessions()
    out: dict = {}
    for _, r in ses.iterrows():
        a, b = localize_wall(r["start_local"], r["end_local"], tz)
        out.setdefault(pd.Timestamp(r["cpap_date"]).normalize(), []).append((a, b))
    return out


def localize_span(start, end, tz: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Localize a device-clock session. The end is start + elapsed time (EDF records), so a session
    crossing the fall-back hour keeps its true length. A start inside the repeated hour is taken
    as its first (DST) occurrence rather than dropped; a start in the spring-forward gap shifts forward."""
    a = pd.Timestamp(start).tz_localize(tz, ambiguous=True, nonexistent="shift_forward")
    return a, a + (pd.Timestamp(end) - pd.Timestamp(start))


def pap_spans_edf(datalog: Path, tz: str) -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from parse_resmed_edf import session_files, read_header_span
    out: dict = {}
    for f in session_files(datalog, "BRP"):
        a_naive, b_naive = read_header_span(f)
        a, b = localize_span(a_naive, b_naive, tz)
        out.setdefault((a - pd.Timedelta(hours=12)).normalize().tz_localize(None), []).append((a, b))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", choices=["compiled", "edf"], default="compiled")
    ap.add_argument("--datalog", type=Path, help="ResMed SD card DATALOG folder (for --source edf)")
    ap.add_argument("--tz", default=default_tz(), help="IANA zone of the PAP clock (default: the subject config's timezone)")
    a = ap.parse_args(argv)
    if a.source == "edf" and a.datalog is None:
        ap.error("--datalog is required with --source edf")
    pap = pap_spans_compiled(a.tz) if a.source == "compiled" else pap_spans_edf(a.datalog, a.tz)
    oura = oura_spans(a.tz)
    rows = []
    for night in sorted(pap):
        r = best_lag(pap[night], oura.get(night, []))
        rows.append({"cpap_date": night.date().isoformat(),
                     "oura_wake_date": (night + pd.Timedelta(days=1)).date().isoformat(), **r})
    flags = pd.Series([r["flag"] for r in rows]).value_counts().to_dict()
    print(json.dumps({"source": a.source, "nights": len(rows), "flag_counts": flags,
                      "runs": runs(rows), "per_night": rows}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
