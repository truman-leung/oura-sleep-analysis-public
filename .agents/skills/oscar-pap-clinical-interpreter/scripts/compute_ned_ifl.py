"""Breath-by-breath inspiratory shape metrics from ResMed BRP flow (25 Hz), local only.

    uv run python .agents/skills/oscar-pap-clinical-interpreter/scripts/compute_ned_ifl.py \
        --datalog <SD>/DATALOG --date YYYY-MM-DD [--per-breath-csv out.csv]

HYPOTHESIS-GENERATING HEURISTICS, NOT VALIDATED MEASURES. The published cut-offs (Genta 2017,
NED via esophageal pressure + endoscopy; Azarbarzin 2018) came from lab flow signals (pneumotach
or nasal pressure) in diagnostic studies. Here they are applied to the CPAP blower's flow estimate,
under positive pressure, with no sleep/wake staging. Never use the output as a site-of-collapse
diagnosis; compare within-person across nights and discuss with the sleep physician.

Per inspiration (upward to downward zero crossing of baseline-corrected flow):
  * NED %         = (peak flow - flow at mid-inspiration) / peak x 100   (sinusoid ~ 0)
  * flatness      = mean flow / peak flow (half-sine 0.64; square plateau -> 1.0)
  * abrupt_drop   = any single 40-ms sample-to-sample fall > 25 % of peak between the peak and
                    80 % of Ti (25 Hz cannot resolve the 50-ms window exactly)
  * Ti/Ttot (duty cycle) and, per expiration, early truncation (expiratory peak in the first 25 %
    of Te, then a fall to < 50 % of that peak within 200 ms)
Breaths during unintentional leak > 24 L/min (PLD) are excluded.
Classes (heuristic): ned_moderate NED > 34.4; ned_severe NED >= 60.5; epiglottic_like
NED >= 60.5 with an abrupt drop; flat_plateau flatness >= 0.75 (project heuristic) with NED < 34.4.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from edf import read_edf  # noqa: E402
from parse_resmed_edf import LARGE_LEAK_LPM, cpap_date, file_start, session_files  # noqa: E402

FS = 25.0
NED_MOD, NED_SEV = 34.4, 60.5      # Genta 2017 cut-offs (see module docstring caveat)
FLAT = 0.75                        # project heuristic, NOT from the literature: half-sine 0.64,
                                   # trapezoid with a ~55 % plateau ~0.77


def _movavg(x: np.ndarray, n: int) -> np.ndarray:
    if n <= 1:
        return x
    k = np.ones(n) / n
    # Pad with edge values (not zeros) so the first and last n/2 samples are not pulled toward 0.
    padded = np.pad(np.asarray(x, dtype=float), (n // 2, n - 1 - n // 2), mode="edge")
    return np.convolve(padded, k, mode="valid")


def breath_metrics(flow: np.ndarray, fs: float = FS) -> list[dict]:
    """Segment breaths and compute shape metrics. Flow in L/s, inspiration positive."""
    if flow.size < fs * 10:
        return []
    base = _movavg(flow, int(fs * 30)) if flow.size > fs * 60 else np.full_like(flow, flow.mean())
    f = _movavg(flow - base, 3)
    pos = f > 0
    up = np.flatnonzero(~pos[:-1] & pos[1:]) + 1
    down = np.flatnonzero(pos[:-1] & ~pos[1:]) + 1
    out = []
    for i, s in enumerate(up[:-1]):
        e_candidates = down[down > s]
        if not e_candidates.size:
            break
        e = e_candidates[0]
        nxt = up[i + 1]
        if e >= nxt:
            continue
        insp, exp_ = f[s:e], f[e:nxt]
        ti, te = insp.size / fs, exp_.size / fs
        peak = float(insp.max())
        if not (0.4 <= ti <= 4.0 and 0.4 <= te <= 8.0 and peak > 0.05):
            continue
        mid = float(insp[insp.size // 2])
        ned = (peak - mid) / peak * 100
        flat = float(insp.mean() / peak)
        p_idx = int(insp.argmax())
        lim = int(insp.size * 0.8)
        seg = insp[p_idx:lim]
        abrupt = bool(seg.size > 1 and (np.diff(seg) < -0.25 * peak).any())
        ex = -exp_
        ep = int(ex.argmax())
        epk = float(ex.max())
        w = int(0.2 * fs)
        trunc = bool(epk > 0.05 and ep <= 0.25 * ex.size and ex[ep:ep + w + 1].size > w
                     and ex[ep + w] < 0.5 * epk)
        out.append({"start_idx": int(s), "ti_s": round(ti, 2), "te_s": round(te, 2),
                    "duty": round(ti / (ti + te), 3), "peak_lps": round(peak, 3),
                    "ned_pct": round(ned, 1), "flatness": round(flat, 3),
                    "abrupt_drop": abrupt, "exp_truncation": trunc})
    return out


def classify(b: dict) -> dict:
    ned = b["ned_pct"]
    return {"ned_moderate": ned > NED_MOD, "ned_severe": ned >= NED_SEV,
            "epiglottic_like": ned >= NED_SEV and b["abrupt_drop"],
            "flat_plateau": b["flatness"] >= FLAT and ned < NED_MOD}


def summarize(breaths: list[dict]) -> dict:
    if not breaths:
        return {"n_breaths": 0}
    ned = np.array([b["ned_pct"] for b in breaths])
    cls = [classify(b) for b in breaths]
    pct = lambda k: round(100 * np.mean([c[k] for c in cls]), 2)  # noqa: E731
    return {
        "n_breaths": len(breaths),
        "ned_median": round(float(np.median(ned)), 1),
        "ned_iqr": [round(float(np.percentile(ned, 25)), 1), round(float(np.percentile(ned, 75)), 1)],
        "pct_ned_moderate_gt34.4": pct("ned_moderate"),
        "pct_ned_severe_ge60.5": pct("ned_severe"),
        "pct_epiglottic_like": pct("epiglottic_like"),
        "pct_flat_plateau": pct("flat_plateau"),
        "pct_abrupt_drop": round(100 * np.mean([b["abrupt_drop"] for b in breaths]), 2),
        "pct_exp_truncation": round(100 * np.mean([b["exp_truncation"] for b in breaths]), 2),
        "duty_median": round(float(np.median([b["duty"] for b in breaths])), 3),
    }


def csr_cycle_length(minvent: np.ndarray, fs: float = 0.5, lo: float = 30, hi: float = 120) -> float | None:
    """Dominant periodic-breathing cycle (s) from minute ventilation via autocorrelation."""
    ok = np.isfinite(minvent)
    if minvent.size < hi * fs * 3 or ok.mean() < 0.5 or not minvent[ok].std():
        return None
    x = np.where(ok, minvent - minvent[ok].mean(), 0.0)  # gaps sit at the mean, so they add no correlation
    ac = np.correlate(x, x, mode="full")[x.size - 1:]
    ac /= ac[0]
    a, b = int(lo * fs), int(hi * fs)
    k = a + int(np.argmax(ac[a:b]))
    return round(k / fs, 1) if ac[k] > 0.3 else None


def night_breaths(datalog: Path, night: str) -> tuple[list[dict], dict]:
    brp = [p for p in session_files(datalog, "BRP") if cpap_date(file_start(p)) == night]
    pld = {file_start(p): p for p in session_files(datalog, "PLD") if cpap_date(file_start(p)) == night}
    allb, gated = [], 0
    for p in brp:
        e = read_edf(p)
        fl = e.signals.get("Flow.40ms")
        if fl is None:
            continue
        bs = breath_metrics(fl.data, fl.fs)
        leak = None
        near = [t for t in pld if abs((t - e.start).total_seconds()) <= 5]
        if near:
            pe = read_edf(pld[near[0]])
            if "Leak.2s" in pe.signals:
                leak = pe.signals["Leak.2s"].data * 60
                lfs = pe.signals["Leak.2s"].fs
                loff = (pe.start - e.start).total_seconds()
        for b in bs:
            t = b["start_idx"] / fl.fs
            if leak is not None:
                j = int((t - loff) * lfs)
                if 0 <= j < leak.size and leak[j] > LARGE_LEAK_LPM:
                    gated += 1
                    continue
            b["time"] = (e.start + timedelta(seconds=t)).isoformat(timespec="seconds")
            b["hour"] = (e.start + timedelta(seconds=t)).hour
            allb.append(b)
    return allb, {"excluded_for_leak": gated}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--datalog", type=Path, required=True)
    ap.add_argument("--date", required=True, help="cpap_date YYYY-MM-DD")
    ap.add_argument("--per-breath-csv", type=Path)
    a = ap.parse_args(argv)
    breaths, meta = night_breaths(a.datalog.expanduser(), a.date)
    by_hour = {}
    for h in sorted({b["hour"] for b in breaths}):
        s = summarize([b for b in breaths if b["hour"] == h])
        by_hour[f"{h:02d}"] = {k: s[k] for k in ("n_breaths", "ned_median", "pct_ned_moderate_gt34.4",
                                                 "pct_epiglottic_like", "pct_flat_plateau")}
    out = {"cpap_date": a.date, "status": "heuristic, unvalidated on CPAP flow", **meta,
           "night": summarize(breaths), "by_clock_hour": by_hour}
    if a.per_breath_csv:
        import csv
        with open(a.per_breath_csv, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(breaths[0].keys()) if breaths else ["time"])
            w.writeheader()
            w.writerows(breaths)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
