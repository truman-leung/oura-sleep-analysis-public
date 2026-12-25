"""Autocorrelation-adjusted power and minimum detectable effect (MDE) for the device trial.

For each metric, on clean baseline nights (inside the `clean_pretravel_nasal` window, not excluded,
not a temperature outlier), it estimates the median, SD, robust MAD and the lag-1 autocorrelation rho1
(contiguous calendar-day pairs only; clamped to [-0.5, 0.9]). Serial correlation inflates the variance
of a mean by roughly VIF = (1 + rho1) / (1 - rho1) (AR(1) large-n approximation; 1.0 when rho1 <= 0).

  naive nights per arm   n = 2 * ((z_{1-alpha/2} + z_power) / d)^2   (two-sample, equal arms, d in SD)
  adjusted nights per arm      ceil(naive * VIF)
  MDE (SD units) at n          (z_{1-alpha/2} + z_power) * sqrt(2 * VIF / n)

Current status counts steady-state exposed nights (device worn, past adaptation and washout, not in an
exclusion window, no confounder flag; the count with flagged nights is reported beside it) and reports the MDE at that n, both against an equal-sized arm and against the actual
baseline n. `--plan-abab` sketches a CENT-style A1 (off) / B1 (on) / A2 / B2 schedule with washout and
re-adaptation gaps. Planning arithmetic only, for discussion with the user and clinician; not a
prescription and not a test result.

Usage: uv run python scripts/trial_power.py [--compact | --json] [--alpha 0.05] [--power 0.80]
       [--n-per-arm 7,14,21] [--metric ln_rmssd,lowest_hr] [--plan-abab]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parent))
from masks import _flag, clean_mask, json_sanitize, steady_mask  # noqa: E402,F401  (re-exported)

PRIMARY_METRICS = ["ln_rmssd", "lowest_hr", "awake_min", "efficiency", "late_wake_min"]
RHO_MIN, RHO_MAX = -0.5, 0.9
SWC_D = 0.5            # smallest worthwhile change, SD units
LARGE_D = 1.0
MIN_BLOCK_NIGHTS = 7
WASHOUT_OFF_NIGHTS = 3     # nights dropped after removing the device (carry-over washout)
READAPT_ON_NIGHTS = 7      # nights dropped after re-starting at the target setting (re-adaptation)
ADAPTATION_NIGHTS = {"off": WASHOUT_OFF_NIGHTS, "on": READAPT_ON_NIGHTS}
CLEAN_WINDOW = "clean_pretravel_nasal"
CONFIRM_NIGHTS = 14        # clean steady nights in the primary (confirmatory) test


def confirm_start():
    """First night that can count toward the primary test (`dates.confirm_start` in the subject config), or None."""
    from subject import CFG
    v = CFG["dates"].get("confirm_start")
    return None if v is None else pd.Timestamp(v)


def confirmatory_sets(nightly: pd.DataFrame, start, target: int = CONFIRM_NIGHTS) -> dict[str, pd.DataFrame]:
    """Night sets for the primary test and its required sensitivity checks, all at one device setting.

    primary      the first `target` clean steady nights on or after `start`; later nights never change it
    all_clean    every clean steady night through the last primary night, including those before `start`
    with_flagged the same span with confounder-flagged nights kept
    """
    n = nightly.sort_index()
    worn = n[n["mad_mm"].notna()] if "mad_mm" in n else n.iloc[:0]
    if worn.empty:
        return dict(primary=worn, all_clean=worn, with_flagged=worn)
    after = worn[worn.index >= start]
    mm = (after if len(after) else worn.iloc[-1:])["mad_mm"].iloc[0]
    at_mm = n["mad_mm"] == mm
    clean = n[steady_mask(n) & at_mm]
    primary = clean[clean.index >= start].head(target)
    end = primary.index[-1] if len(primary) == target else n.index[-1]
    return dict(primary=primary, all_clean=clean.loc[:end],
                with_flagged=n[steady_mask(n, flagged=True) & at_mm].loc[:end])


def lag1_contiguous(series: pd.Series) -> float:
    """Lag-1 autocorrelation using only (t, t+1 day) pairs where both days are present and finite."""
    s = series.dropna()
    s = s[np.isfinite(s.astype(float))]
    if len(s) < 3:
        return float("nan")
    s.index = pd.DatetimeIndex(s.index).normalize()
    s = s[~s.index.duplicated()].sort_index()
    nxt = s.reindex(s.index + pd.Timedelta(days=1))
    ok = nxt.notna().to_numpy()
    if ok.sum() < 3:
        return float("nan")
    x, y = s.to_numpy(float)[ok], nxt.to_numpy(float)[ok]
    mu, var = s.mean(), s.var(ddof=0)
    if var <= 0:
        return float("nan")
    return float(np.mean((x - mu) * (y - mu)) / var)


def clamp_rho(rho1: float) -> float:
    if not np.isfinite(rho1):
        return 0.0
    return float(min(max(rho1, RHO_MIN), RHO_MAX))


def vif(rho1: float) -> float:
    r = clamp_rho(rho1)
    return (1 + r) / (1 - r) if r > 0 else 1.0


def _zsum(alpha: float, power: float) -> float:
    return float(norm.ppf(1 - alpha / 2) + norm.ppf(power))


def n_per_arm(d: float, alpha: float = 0.05, power: float = 0.80, vif: float = 1.0) -> dict:
    naive = math.ceil(2 * (_zsum(alpha, power) / d) ** 2)
    return {"d": d, "naive": naive, "adjusted": math.ceil(naive * vif)}


def mde(n: float, alpha: float = 0.05, power: float = 0.80, vif: float = 1.0) -> float:
    """MDE in SD units for two equal arms of n nights each."""
    if not n or n <= 0:
        return float("nan")
    return _zsum(alpha, power) * math.sqrt(2 * vif / n)


def mde_unequal(n1: float, n2: float, alpha: float = 0.05, power: float = 0.80, vif: float = 1.0) -> float:
    if not n1 or not n2 or n1 <= 0 or n2 <= 0:
        return float("nan")
    return _zsum(alpha, power) * math.sqrt(vif * (1 / n1 + 1 / n2))


def baseline_stats(series: pd.Series) -> dict:
    s = series.dropna().astype(float)
    rho_raw = lag1_contiguous(s)
    r = clamp_rho(rho_raw)
    med = float(s.median()) if len(s) else float("nan")
    return {
        "n": int(len(s)),
        "median": med,
        "sd": float(s.std(ddof=1)) if len(s) > 1 else float("nan"),
        "mad": float(1.4826 * np.median(np.abs(s - med))) if len(s) else float("nan"),
        "rho1_raw": rho_raw,
        "rho1": r,
        "vif": vif(r),
    }


def abab_plan(n_adj_half_sd: int, washout_off: int = WASHOUT_OFF_NIGHTS,
              readapt_on: int = READAPT_ON_NIGHTS, start_on_device: bool = True) -> dict:
    """A1 (off) / B1 (on) / A2 / B2; each arm gets two blocks of steady nights.

    Gap before each block: `washout_off` before an A block if the device was on, `readapt_on` before a
    B block. If `start_on_device`, A1 is also preceded by a washout.
    """
    per_block = max(MIN_BLOCK_NIGHTS, math.ceil(n_adj_half_sd / 2))
    blocks, day, transitions = [], 0, 0
    for i, (name, arm) in enumerate([("A1", "off"), ("B1", "on"), ("A2", "off"), ("B2", "on")]):
        gap = (washout_off if (arm == "off" and (i > 0 or start_on_device)) else
               readapt_on if arm == "on" else 0)
        transitions += gap
        start = day + gap
        blocks.append({"block": name, "device": arm, "gap_before": gap,
                       "steady_start": start, "steady_end": start + per_block - 1, "nights": per_block})
        day = start + per_block
    return {"per_block_nights": per_block, "per_arm_nights": 2 * per_block, "transition_nights": transitions,
            "total_days": day, "blocks": blocks, "washout_off": washout_off, "readapt_on": readapt_on,
            "note": "plan for discussion with the user and clinician, not a prescription"}


def report(nightly: pd.DataFrame, clean_window: tuple, metrics: list[str] | None = None,
           alpha: float = 0.05, power: float = 0.80, n_list: list[int] | None = None,
           plan: bool = False, start: pd.Timestamp | None = None) -> dict:
    """`start`: count the current status on the primary-test nights only (confirmatory_sets from that night)."""
    metrics = metrics or PRIMARY_METRICS
    n_list = n_list or [7, 14, 21]
    base = nightly[clean_mask(nightly, clean_window)]
    steady = nightly[steady_mask(nightly)]
    counted = steady if start is None else confirmatory_sets(nightly, start)["primary"]
    out = {"alpha": alpha, "power": power, "n_per_arm": n_list, "baseline_nights": int(len(base)),
           "steady_nights_clean": int(len(steady)),
           "steady_nights_total": int(steady_mask(nightly, flagged=True).sum()), "metrics": {}}
    for m in metrics:
        if m not in nightly:
            out["metrics"][m] = {"error": "missing column"}
            continue
        st = baseline_stats(base[m])
        v = st["vif"]
        n_cur = int(counted[m].notna().sum())
        half, full = n_per_arm(SWC_D, alpha, power, v), n_per_arm(LARGE_D, alpha, power, v)
        cur_sd = mde(n_cur, alpha, power, v)
        cur_vs_base = mde_unequal(n_cur, st["n"], alpha, power, v)
        out["metrics"][m] = {
            "baseline": st,
            "n_half_sd": half, "n_one_sd": full,
            "mde": {str(n): {"sd": mde(n, alpha, power, v), "units": mde(n, alpha, power, v) * st["sd"]}
                    for n in n_list},
            "current": {"n": n_cur,
                        "mde_sd": None if n_cur == 0 else cur_sd,
                        "mde_units": None if n_cur == 0 else cur_sd * st["sd"],
                        "mde_sd_vs_baseline": None if n_cur == 0 else cur_vs_base,
                        "more_nights_for_half_sd": max(0, half["adjusted"] - n_cur)},
        }
    if start is not None:
        out["primary"] = dict(n=int(len(counted)), target=CONFIRM_NIGHTS)
    if plan:
        ok = {m: r["n_half_sd"]["adjusted"] for m, r in out["metrics"].items() if "n_half_sd" in r}
        if ok:
            driver = max(ok, key=ok.get)
            p = abab_plan(ok[driver])
            p["driving_metric"] = driver
            p["covers"] = sorted(m for m, n in ok.items() if n <= p["per_arm_nights"])
            out["abab_plan"] = p
    return out


def _f(x, fmt=".2f") -> str:
    return "n/a" if x is None or (isinstance(x, float) and not np.isfinite(x)) else format(x, fmt)


def render_compact(r: dict) -> str:
    lines = [f"trial_power alpha={r['alpha']} power={r['power']} baseline_n={r['baseline_nights']} "
             f"steady_n={r['steady_nights_clean']} clean/{r['steady_nights_total']} total (MDE: SD units / real units)"]
    for m, d in r["metrics"].items():
        if "error" in d:
            lines.append(f"{m}: {d['error']}")
            continue
        b = d["baseline"]
        mdes = " ".join(f"n{n}={_f(x['sd'])}/{_f(x['units'], '.3g')}" for n, x in d["mde"].items())
        lines.append(f"{m}: sd={_f(b['sd'], '.3g')} rho1={_f(b['rho1'])} VIF={_f(b['vif'])} "
                     f"n_adj(.5sd)={d['n_half_sd']['adjusted']} n_adj(1sd)={d['n_one_sd']['adjusted']} | {mdes}")
    cur = [f"{m} n={d['current']['n']} mde={_f(d['current']['mde_sd'])}"
           + ("sd" if d["current"]["mde_sd"] is not None else "")
           + f" (vs base {_f(d['current']['mde_sd_vs_baseline'])}) +{d['current']['more_nights_for_half_sd']}"
           for m, d in r["metrics"].items() if "current" in d]
    lines.append("current: " + "; ".join(cur))
    p = r.get("abab_plan")
    if p:
        lines.append(f"ABAB plan (for discussion with user/clinician, not a prescription): driver={p['driving_metric']} "
                     f"{p['per_block_nights']} steady nights/block, gaps off={p['washout_off']} on={p['readapt_on']}, "
                     f"total {p['total_days']} days; covers {','.join(p['covers'])}")
        lines.append("  " + " ".join(f"{b['block']}({b['device']}) d{b['steady_start']}-{b['steady_end']}"
                                     for b in p["blocks"]))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--compact", action="store_true", help="short text (default)")
    g.add_argument("--json", action="store_true")
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--power", type=float, default=0.80)
    ap.add_argument("--n-per-arm", default="7,14,21")
    ap.add_argument("--metric", default=",".join(PRIMARY_METRICS))
    ap.add_argument("--plan-abab", action="store_true")
    a = ap.parse_args(argv)

    from build_nightly import build
    from subject import window

    r = report(build(), window(CLEAN_WINDOW), [m.strip() for m in a.metric.split(",") if m.strip()],
               a.alpha, a.power, [int(x) for x in a.n_per_arm.split(",") if x.strip()], a.plan_abab)
    print(json.dumps(json_sanitize(r), indent=1, allow_nan=False) if a.json else render_compact(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
