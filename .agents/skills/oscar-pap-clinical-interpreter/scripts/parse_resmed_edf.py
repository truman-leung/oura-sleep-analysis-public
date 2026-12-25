"""ResMed SD-card (AirSense 10/11, AirCurve) night summaries from raw EDF (local only, no network).

    uv run python .agents/skills/oscar-pap-clinical-interpreter/scripts/parse_resmed_edf.py \
        --datalog ~/Documents/OSCAR_Data/Profiles/<name>/ResMed_<serial>/Backup/DATALOG --date YYYY-MM-DD

Groups session files by the noon-to-noon cpap_date (evening start) and reports, per night:
  * manufacturer, sessions (start/end on the DEVICE clock, naive local time), usage hours
  * settings from STR.edf (mode, pressure min/max, EPR level, mask) when the STR file is given
  * unintentional leak (ResMed reports it with the vent flow already subtracted): P50/P95 in L/min,
    % of time > 24 L/min (the ResMed large-leak working cutoff — never apply it to Philips TOTAL leak)
  * pressure P50/P95 and % of time within 0.5 cmH2O of the max setting (ceiling contact)
  * flow limitation (0-1): mean, P95, % of time > 0.3 and > 0.5 (screening zones, not thresholds)
  * EVE events by type (OA, CA, H, UA? as ResMed labels them) and per-hour indices, RERA as "Arousal"
  * CSL Cheyne-Stokes windows: count, total minutes, % of usage
  * SAD oximetry presence (all -1 = no oximeter attached)
" 2" files are byte-identical OSCAR backup copies and are skipped when the original exists.
EDF times are the device clock: DST and drift are NOT corrected here (use align_clocks.py).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from edf import read_edf  # noqa: E402

LARGE_LEAK_LPM = 24.0
CEILING_TOL_CMH2O = 0.5
EPOCH = date(1970, 1, 1)  # STR.edf "Date" signal = days since 1970-01-01
NAME = re.compile(r"^(\d{8})_(\d{6})_([A-Z]{3})( 2)?\.edf$")
EVENT_KEYS = {"Obstructive Apnea": "OA", "Central Apnea": "CA", "Hypopnea": "H",
              "Apnea": "UA", "Arousal": "RERA"}
MODES = {0: "CPAP", 1: "APAP"}
MASKS = {0: "Pillows", 1: "Full Face", 2: "Nasal"}  # ResMed STR S.Mask codes (AirSense 10)


def file_start(p: Path) -> datetime:
    m = NAME.match(p.name)
    return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")


def cpap_date(t: datetime) -> str:
    return (t - timedelta(hours=12)).date().isoformat()


def session_files(datalog: Path, kind: str) -> list[Path]:
    """All <kind> EDF files under DATALOG (recursing into year folders), skipping ' 2' duplicates."""
    found: dict[str, Path] = {}
    for p in sorted(Path(datalog).expanduser().rglob(f"*_{kind}*.edf")):
        m = NAME.match(p.name)
        if not m or m.group(3) != kind:
            continue
        key = str(p.parent / f"{m.group(1)}_{m.group(2)}_{kind}.edf")
        if m.group(4) and key in found:
            continue
        found.setdefault(key, p) if m.group(4) else found.__setitem__(key, p)
    return sorted(found.values())


def read_header_span(p: Path) -> tuple[datetime, datetime]:
    raw = Path(p).read_bytes()
    h = raw[:256].decode("latin-1")
    dd, mm, yy = (int(x) for x in h[168:176].strip().split("."))
    hh, mi, ss = (int(x) for x in h[176:184].strip().split("."))
    start = datetime(2000 + yy if yy < 85 else 1900 + yy, mm, dd, hh, mi, ss)  # EDF century rule (edf.py)
    n, dur = int(h[236:244].strip()), float(h[244:252].strip())
    if n < 0:  # -1 = file never closed: infer the record count from the file size, as edf.read_edf does
        size, ns = int(h[184:192].strip()), int(h[252:256].strip())
        o = 256 + ns * 216
        rec_len = 2 * sum(int(raw[o + i * 8: o + (i + 1) * 8].decode("latin-1").strip()) for i in range(ns))
        n = (len(raw) - size) // rec_len if rec_len else 0
    return start, start + timedelta(seconds=max(n, 0) * dur)


def _pct(x: np.ndarray, q: float) -> float | None:
    return round(float(np.percentile(x, q)), 2) if x.size else None


def str_record_index(s, night: str) -> int | None:
    """Row of STR.edf for this cpap_date. Uses the per-record "Date" signal when present, so a gap
    in STR never shifts settings onto the wrong night; falls back to start date + i otherwise."""
    want = datetime.fromisoformat(night).date()
    if "Date" in s.signals:
        days = np.asarray(s.signals["Date"].data[: s.n_records], dtype=float)
        hit = np.flatnonzero(days == (want - EPOCH).days)
        return int(hit[0]) if hit.size else None
    i = (want - s.start.date()).days
    return i if 0 <= i < s.n_records else None


def pct_near_max(pressure: np.ndarray, pressure_max: float | None, tol: float = CEILING_TOL_CMH2O) -> float | None:
    """% of pressure samples within `tol` cmH2O of the max setting (ceiling contact)."""
    if pressure_max is None or not pressure.size or pressure_max != pressure_max:
        return None
    return round(float((pressure >= pressure_max - tol).mean() * 100), 2)


def str_settings(str_path: Path, night: str) -> dict:
    """Settings for one cpap_date from STR.edf (one record per day, starting at noon)."""
    s = read_edf(str_path)
    i = str_record_index(s, night)
    if i is None:
        return {}

    def g(k):  # None when the signal is absent, too short or NaN
        x = s.signals[k].data if k in s.signals else ()
        return float(x[i]) if i < len(x) and np.isfinite(x[i]) else None

    out = {"mode": MODES.get(int(g("Mode")), g("Mode")) if g("Mode") is not None else None,
           "pressure_min": g("S.AS.MinPress"), "pressure_max": g("S.AS.MaxPress"),
           "cpap_pressure": g("S.C.Press"),
           "epr_enabled": bool(g("S.EPR.EPREnable")) if g("S.EPR.EPREnable") is not None else None,
           # STR keeps the last EPR level even when EPR is switched off: report the effective level
           # (None when the enable flag is missing: the effective level is then unknown)
           "epr_level": (None if g("S.EPR.Level") is None or g("S.EPR.EPREnable") is None
                         else g("S.EPR.Level") if g("S.EPR.EPREnable") else 0.0),
           "mask": MASKS.get(int(g("S.Mask")), g("S.Mask")) if g("S.Mask") is not None else None,
           "str_ahi": g("AHI"), "str_cai": g("CAI"), "str_leak95_lpm": None}
    if g("Leak.95") is not None:
        out["str_leak95_lpm"] = round(g("Leak.95") * 60, 1)
    return out


def summarize_night(datalog: Path, night: str, str_path: Path | None = None) -> dict:
    by_kind = {k: [p for p in session_files(datalog, k) if cpap_date(file_start(p)) == night]
               for k in ("BRP", "PLD", "EVE", "CSL", "SAD")}
    out: dict = {"cpap_date": night,
                 "oura_wake_date": (datetime.fromisoformat(night) + timedelta(days=1)).date().isoformat(),
                 "manufacturer": "ResMed", "clock": "device (not DST/drift corrected)"}
    sessions, usage_s = [], 0.0
    for p in by_kind["BRP"]:
        a, b = read_header_span(p)
        sessions.append({"start": a.isoformat(), "end": b.isoformat(), "minutes": round((b - a).total_seconds() / 60, 1)})
        usage_s += (b - a).total_seconds()
    out["sessions"] = sessions
    out["usage_h"] = round(usage_s / 3600, 2)
    real = [x for x in sessions if x["minutes"] >= 1.0]   # 0-min files are blower blips, not sessions
    out["session_count"] = len(real)
    out["mask_breaks"] = max(len(real) - 1, 0)

    leak, press, fl = [], [], []
    for p in by_kind["PLD"]:
        e = read_edf(p)
        if "Leak.2s" in e.signals:
            leak.append(e.signals["Leak.2s"].data * 60.0)  # L/s -> L/min
        if "Press.2s" in e.signals:
            press.append(e.signals["Press.2s"].data)
        if "FlowLim.2s" in e.signals:
            fl.append(e.signals["FlowLim.2s"].data)
    L = np.concatenate(leak) if leak else np.array([])
    P = np.concatenate(press) if press else np.array([])
    F = np.concatenate(fl) if fl else np.array([])
    # Percentiles here come from raw 2-s PLD samples; the device's own STR Leak.95 (in "settings")
    # and OSCAR's figures use their own aggregation and can differ by several L/min.
    out["leak_lpm"] = {"p50": _pct(L, 50), "p95": _pct(L, 95), "max": _pct(L, 100),
                       "pct_time_over_24": round(float((L > LARGE_LEAK_LPM).mean() * 100), 2) if L.size else None}
    out["leak_lpm"]["large_leak_confounds_events"] = bool(L.size and (L > LARGE_LEAK_LPM).mean() >= 0.015)
    out["pressure_cmh2o"] = {"p50": _pct(P, 50), "p95": _pct(P, 95), "max": _pct(P, 100)}
    out["flow_limitation"] = {"mean": round(float(F.mean()), 3) if F.size else None, "p95": _pct(F, 95),
                              "pct_time_over_0.3": round(float((F > 0.3).mean() * 100), 2) if F.size else None,
                              "pct_time_over_0.5": round(float((F > 0.5).mean() * 100), 2) if F.size else None}

    events: Counter = Counter()
    ev_list = []
    for p in by_kind["EVE"]:
        e = read_edf(p)
        for onset, dur, text in e.annotations:
            if text == "Recording starts":
                continue
            events[EVENT_KEYS.get(text, text)] += 1
            ev_list.append({"time": (e.start + timedelta(seconds=onset)).isoformat(), "type": EVENT_KEYS.get(text, text),
                            "duration_s": dur})
    hours = usage_s / 3600 or np.nan
    out["events"] = dict(events)
    out["indices_per_h"] = {k: round(v / hours, 2) for k, v in events.items()} if usage_s else {}
    ahi_n = sum(events.get(k, 0) for k in ("OA", "CA", "H", "UA"))
    out["ahi_from_eve"] = round(ahi_n / hours, 2) if usage_s else None

    csr = []
    for p in by_kind["CSL"]:
        e = read_edf(p)
        csr += [(e.start + timedelta(seconds=o), d) for o, d, t in e.annotations if t != "Recording starts" and d > 0]
    csr_min = sum(d for _, d in csr) / 60
    out["csr"] = {"windows": len(csr), "minutes": round(csr_min, 1),
                  "pct_of_usage": round(csr_min * 60 / usage_s * 100, 2) if usage_s else None}

    ox = False
    for p in by_kind["SAD"]:
        e = read_edf(p)
        s = e.signals.get("SpO2.1s")
        if s is not None and (s.data > 0).any():
            ox = True
    out["oximetry_attached"] = ox
    if str_path:
        out["settings"] = str_settings(str_path, night)
        pmax = out["settings"].get("pressure_max")
        if out["settings"].get("mode") == "CPAP" and out["settings"].get("cpap_pressure") is not None:
            pmax = out["settings"]["cpap_pressure"]
        out["pressure_cmh2o"]["pct_time_near_max"] = pct_near_max(P, pmax)
        out["pressure_cmh2o"]["near_max_tol_cmh2o"] = CEILING_TOL_CMH2O
    else:
        out["pressure_cmh2o"]["pct_time_near_max"] = None  # needs --str for the max setting
    out["_events"] = ev_list
    return out


def nights(datalog: Path) -> list[str]:
    return sorted({cpap_date(file_start(p)) for p in session_files(datalog, "BRP")})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--datalog", type=Path, required=True)
    ap.add_argument("--str", dest="str_path", type=Path, help="STR.edf (default: DATALOG/../STR.edf if present)")
    ap.add_argument("--date", help="cpap_date YYYY-MM-DD (evening start); default: all nights")
    ap.add_argument("--with-events", action="store_true", help="include the per-event list")
    a = ap.parse_args(argv)
    str_path = a.str_path or (a.datalog.expanduser().parent / "STR.edf")
    str_path = str_path if str_path.exists() else None
    todo = [a.date] if a.date else nights(a.datalog)
    res = []
    for n in todo:
        r = summarize_night(a.datalog, n, str_path)
        if not a.with_events:
            r.pop("_events")
        res.append(r)
    print(json.dumps(res if len(res) != 1 else res[0], indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
