"""Exploratory dose-response of device advancement (mm) against nightly metrics.

    uv run python scripts/dose_response.py              # compact (default)
    uv run python scripts/dose_response.py --json
    uv run python scripts/dose_response.py --include-adaptation

Device nights carry their mm (0 mm = device worn at 0 mm). Reference nights (clean window, not excluded,
not temp outlier, no device) are a separate no-device comparator row ("base"), never a dose level: the
trend tests and dose levels use device nights only.
Washout / excluded nights are always dropped; adaptation nights only with --include-adaptation.

Per metric and dose: n, median, IQR. If < 3 distinct doses or any level has n < 5: "underpowered", table only.
Otherwise: Jonckheere-Terpstra (permutation p, 2000 shuffles of dose labels, seed 0, two-sided; ties = 0.5),
Kendall tau(dose, value), and OLS value ~ mm + mm^2 + tib_min + is_weekend with Newey-West HAC (maxlags 1).
Shape rule (b1 linear, b2 quadratic, vertex = -b1/(2 b2)):
  monotonic                  p(b1) < 0.05 and p(b2) >= 0.10
  inverted-U / U             p(b2) < 0.10 and vertex strictly inside the observed dose range
  plateau / diminishing ret. p(b2) < 0.10, sign(b2) opposite sign(b1), vertex outside the observed range
  no clear trend             otherwise
BH-FDR q is applied across metrics to the JT p-values. Everything is exploratory; n-of-1, autocorrelated nights.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_nightly import build, CURVE_COLS  # noqa: E402
from masks import _flag, json_sanitize  # noqa: E402
from subject import window  # noqa: E402

METRICS = ["ln_rmssd", "lowest_hr", "awake_min", "efficiency", "late_wake_min", "snorelab_score",
           "hr_slope_h2_bpm_per_h", "hr_rebound_last2h_bpm", "hrv_last2h_minus_mid_ln"]
assert all(m in CURVE_COLS for m in METRICS if m.startswith(("hr_", "hrv_")))
SHORT = {"ln_rmssd": "lnRMSSD", "lowest_hr": "lowHR", "awake_min": "awake", "efficiency": "eff",
         "late_wake_min": "lateWake", "snorelab_score": "snore", "hr_slope_h2_bpm_per_h": "hrSlopeH2",
         "hr_rebound_last2h_bpm": "hrRebound", "hrv_last2h_minus_mid_ln": "hrvLate"}
OTHER_EXCLUSIONS = ("is_apap_trial", "is_dise_window", "is_travel", "is_post_travel_washout", "is_rest_mode")
MIN_LEVELS, MIN_N, N_PERM, SEED = 3, 5, 2000, 0


def assemble(nightly: pd.DataFrame, clean_window: tuple, include_adaptation: bool = False) -> pd.DataFrame:
    """One row per night: device nights with `dose` = mm, plus no-device reference nights with dose NaN and
    `is_baseline` True (shown as a comparator, kept out of the dose levels and trend tests)."""
    df = nightly.copy()
    lo, hi = clean_window
    day = pd.to_datetime(df.index)
    excluded = _flag(df, "is_excluded")
    if include_adaptation:             # is_excluded covers adaptation too: keep nights excluded for that alone
        other = pd.concat([_flag(df, c) for c in OTHER_EXCLUSIONS], axis=1).any(axis=1)
        excluded &= ~_flag(df, "is_mad_adaptation") | other
    bad = excluded | _flag(df, "is_post_travel_washout")
    ref = pd.Series((day >= lo) & (day <= hi), index=df.index) & ~bad & ~_flag(df, "is_temp_outlier")
    mad = df["mad_mm"] if "mad_mm" in df else pd.Series(np.nan, index=df.index)
    device = mad.notna() & ~bad
    if not include_adaptation:
        device &= ~_flag(df, "is_mad_adaptation")
    base = ref & ~mad.notna()          # a worn-device night inside the window is not a reference night
    keep = base | device
    out = df.loc[keep].copy()
    out["dose"] = mad[keep].where(device[keep]).astype(float)
    out["is_baseline"] = base[keep].astype(bool)
    return out


def _split(frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(device nights, no-device baseline nights). Frames without `is_baseline` are all device nights."""
    isb = frame["is_baseline"].astype(bool) if "is_baseline" in frame else pd.Series(False, index=frame.index)
    return frame[~isb & frame["dose"].notna()], frame[isb]


def _summary(v: pd.Series) -> dict:
    return {"n": int(len(v)), "median": float(v.median()), "q25": float(v.quantile(.25)), "q75": float(v.quantile(.75))}


def level_table(frame: pd.DataFrame, metric: str) -> dict:
    sub = frame[["dose", metric]].dropna()
    rows = {}
    for d, g in sub.groupby("dose"):
        rows[float(d)] = _summary(g[metric])
    return rows


def jt_statistic(dose: np.ndarray, x: np.ndarray) -> float:
    m = 0.5 * (1.0 + np.sign(x[None, :] - x[:, None]))   # m[i,j] = 1 if x_j > x_i, 0.5 tie
    return float((m * (dose[:, None] < dose[None, :])).sum())


def jonckheere_terpstra(dose, x, n_perm: int = N_PERM, seed: int = SEED) -> dict:
    dose, x = np.asarray(dose, float), np.asarray(x, float)
    m = 0.5 * (1.0 + np.sign(x[None, :] - x[:, None]))
    obs = float((m * (dose[:, None] < dose[None, :])).sum())
    rng = np.random.default_rng(seed)
    perm = np.empty(n_perm)
    for k in range(n_perm):
        d = rng.permutation(dose)
        perm[k] = (m * (d[:, None] < d[None, :])).sum()
    mu = perm.mean()
    p = (1 + np.sum(np.abs(perm - mu) >= abs(obs - mu) - 1e-9)) / (n_perm + 1)
    return {"jt": obs, "p": float(p)}


def shape_label(b1: float, p1: float, b2: float, p2: float, lo: float, hi: float) -> str:
    vertex = -b1 / (2 * b2) if b2 != 0 else np.inf
    if p2 < 0.10:
        if lo < vertex < hi:
            return "inverted-U / U"
        if np.sign(b2) != np.sign(b1):
            return "plateau / diminishing returns"
    if p1 < 0.05 and p2 >= 0.10:
        return "monotonic"
    return "no clear trend"


def quad_fit(frame: pd.DataFrame, metric: str) -> dict | None:
    import statsmodels.api as sm
    cols = ["dose", metric, "tib_min", "is_weekend"]
    d = frame.reindex(columns=cols).copy()
    d["is_weekend"] = d["is_weekend"].fillna(0).astype(float)
    d = d.dropna().astype(float)
    if len(d) < 8:
        return None
    X = pd.DataFrame({"mm": d["dose"], "mm2": d["dose"] ** 2, "tib_min": d["tib_min"],
                      "is_weekend": d["is_weekend"]})
    try:
        r = sm.OLS(d[metric], sm.add_constant(X)).fit(cov_type="HAC", cov_kwds={"maxlags": 1})
    except Exception:
        return None
    b1, b2 = float(r.params["mm"]), float(r.params["mm2"])
    p1, p2 = float(r.pvalues["mm"]), float(r.pvalues["mm2"])
    lo, hi = float(d["dose"].min()), float(d["dose"].max())
    vertex = -b1 / (2 * b2) if b2 != 0 else None
    return {"b1": b1, "p1": p1, "b2": b2, "p2": p2, "vertex": vertex,
            "shape": shape_label(b1, p1, b2, p2, lo, hi)}


def analyse(frame: pd.DataFrame, metrics=METRICS) -> dict:
    frame, base = _split(frame)
    levels = frame["dose"].value_counts().sort_index()
    out = {"levels": {str(k): int(v) for k, v in levels.items()}, "baseline_n": int(len(base)),
           "metrics": {}, "status": "ok", "reason": None, "exploratory": True}
    reasons = []
    if len(levels) < MIN_LEVELS:
        reasons.append(f"only {len(levels)} distinct dose level(s), need >= {MIN_LEVELS}")
    if (levels < MIN_N).any():
        reasons.append("level n < %d at %s" % (MIN_N, ",".join(f"{k:g}mm(n={v})" for k, v in levels.items() if v < MIN_N)))
    if reasons:
        out["status"], out["reason"] = "underpowered", "; ".join(reasons)
    for m in metrics:
        if m not in frame or (frame[m].notna().sum() == 0 and (m not in base or base[m].notna().sum() == 0)):
            continue
        tab = level_table(frame, m)
        entry = {"table": {f"{k:g}": v for k, v in tab.items()}}
        if m in base and base[m].notna().any():
            entry["baseline"] = _summary(base[m].dropna())
        ok = len(tab) >= MIN_LEVELS and all(v["n"] >= MIN_N for v in tab.values())
        if out["status"] == "ok" and not ok:
            entry["note"] = "underpowered for this metric"
        if out["status"] == "ok" and ok:
            sub = frame[["dose", m]].dropna()
            entry.update(jonckheere_terpstra(sub["dose"], sub[m]))
            entry["tau"] = float(stats.kendalltau(sub["dose"], sub[m])[0])
            entry["quad"] = quad_fit(frame, m)
        out["metrics"][m] = entry
    ps = [(m, e["p"]) for m, e in out["metrics"].items() if "p" in e]
    if ps:
        q = stats.false_discovery_control([p for _, p in ps], method="bh")
        for (m, _), qq in zip(ps, q):
            out["metrics"][m]["q"] = float(qq)
    return out


def compact(res: dict, include_adaptation: bool) -> str:
    lv = " ".join(f"{k}mm:n{v}" for k, v in res["levels"].items()) or "none"
    lines = [f"Dose-response (exploratory) | adaptation {'included' if include_adaptation else 'excluded'} "
             f"| device levels {lv} | no-device base n{res.get('baseline_n', 0)}"]
    if res["status"] != "ok":
        lines.append(f"UNDERPOWERED: {res['reason']} (table only, no p-values)")
    for m, e in res["metrics"].items():
        cells = ([("base", e["baseline"])] if "baseline" in e else []) + list(e["table"].items())
        med = " ".join(f"{k}:{v['median']:.3g}[{v['q25']:.3g},{v['q75']:.3g}]" for k, v in cells)
        s = f"{SHORT.get(m, m)} {med}"
        if "p" in e:
            qd = e.get("quad")
            sh = qd["shape"] if qd else "n/a"
            s += f" | JT p={e['p']:.3f} q={e['q']:.3f} tau={e['tau']:+.2f} | {sh}"
        elif "note" in e:
            s += f" | {e['note']}"
        lines.append(s)
    if len(lines) == 1:
        lines.append("no metrics with data")
    lines.append("medians [IQR]: base = no device, then per device mm; trend tests on device nights only; HAC OLS mm+mm2+tib+weekend; BH-FDR across metrics; exploratory, not causal.")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--compact", action="store_true", help="compact text (default)")
    g.add_argument("--json", action="store_true", help="full JSON")
    ap.add_argument("--include-adaptation", action="store_true", default=False)
    a = ap.parse_args(argv)
    frame = assemble(build(), window("clean_pretravel_nasal"), a.include_adaptation)
    res = analyse(frame)
    res["include_adaptation"] = a.include_adaptation
    print(json.dumps(json_sanitize(res), indent=1, allow_nan=False) if a.json else compact(res, a.include_adaptation))
    return 0


if __name__ == "__main__":
    sys.exit(main())
