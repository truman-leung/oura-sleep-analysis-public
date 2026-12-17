"""Does a flagged night (late workout, alcohol, late meal, missed dose, ...) look different?

Nights carrying another major confounder (build_nightly.STEP_EXCLUDE_FLAGS: alcohol, recreational drug,
late meal, illness, missed dose, ...) are dropped from both sides. Two descriptive checks on one flag:
  1. matched: each flagged night minus the median of unflagged eligible nights in the same regime
     within +/- window_days (also for the next night, shift=1), on values adjusted for time in bed and
     weekend (fitted on unflagged nights), so a longer night is not read as the flag's effect;
  2. OLS with HAC SE across all eligible nights: outcome ~ flag + TIB + weekend + regime ("base"),
     then + bedtime + prior-day kcal ("full"). Prior-day kcal partly IS the exposure for workouts,
     so "full" can over-adjust; read both.
Associations only, small n, many outcomes: treat single hits as noise.

    uv run python scripts/flag_effect.py --flag late_workout [--window 21] [--no-post]
"""
from __future__ import annotations

import argparse
import os
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

OUTCOMES = ["tib_min", "awake_min", "latency_min", "late_wake_min", "efficiency", "brief_wakes_30s",
            "restless_periods", "tst_min", "deep_min", "rem_min", "lowest_hr", "average_hr", "ln_rmssd",
            "hrv_h2_minus_h1_ln", "hr_nadir_pct", "rem_hr_surge"]
NOT_ADJUSTED = {"tib_min"}  # shown raw: it is the covariate
WINDOW_DAYS = 21
MIN_CONTROLS = 5


def _b(n: pd.DataFrame, col: str) -> pd.Series:
    return n[col].fillna(False).astype(bool) if col in n else pd.Series(False, index=n.index)


def eligible(n: pd.DataFrame) -> pd.Series:
    """Nights usable for comparison: not excluded (trial/adaptation/travel/rest), no fever-range temperature."""
    ok = ~_b(n, "is_excluded") & ~_b(n, "is_temp_outlier") & ~_b(n, "is_travel")
    if "regime" in n:
        ok &= n.regime.ne("other")
    return ok


def analysis_mask(n: pd.DataFrame, name: str, ok: pd.Series) -> pd.Series:
    """ok minus nights carrying any other step-excluding confounder tag (the analysed flag itself is kept)."""
    from build_nightly import STEP_EXCLUDE_FLAGS
    other = [f"tag_{f}" for f in STEP_EXCLUDE_FLAGS if f != name and f"tag_{f}" != name and f"tag_{f}" in n]
    return ok & ~n[other].fillna(False).astype(bool).any(axis=1) if other else ok


def tib_adjusted(n: pd.DataFrame, flag: pd.Series, ok: pd.Series, outcomes: list[str]) -> pd.DataFrame:
    """Copy of n with each outcome minus its time-in-bed and weekend component (OLS on eligible unflagged nights)."""
    out = n.copy()
    fit_on = ok & ~flag & n.tib_min.notna()
    X = pd.DataFrame({"c": 1.0, "tib_h": n.tib_min / 60, "wknd": _b(n, "is_weekend").astype(float)})
    for o in outcomes:
        if o not in n or o in NOT_ADJUSTED:
            continue
        m = fit_on & n[o].notna()
        if m.sum() < 10:
            continue
        beta, *_ = np.linalg.lstsq(X[m].values, n.loc[m, o].astype(float).values, rcond=None)
        centre = X[m].mean()
        out[o] = n[o] - ((X[["tib_h", "wknd"]] - centre[["tib_h", "wknd"]]) * beta[1:]).sum(axis=1)
    return out


def flag_series(n: pd.DataFrame, name: str) -> pd.Series:
    """Boolean flag by column name, or `tag_<name>`."""
    for col in (name, f"tag_{name}"):
        if col in n:
            return _b(n, col)
    raise KeyError(f"no flag column {name!r} or 'tag_{name}'")


def controls(n: pd.DataFrame, flag: pd.Series, ok: pd.Series, day: pd.Timestamp,
             window_days: int = WINDOW_DAYS, shift: int = 0) -> pd.DatetimeIndex:
    """Unflagged eligible nights in day's regime within +/- window_days (for shift > 0, also not
    the night after a flagged one)."""
    bad = flag.copy()
    if shift:
        bad = bad | flag.shift(shift, freq="D").reindex(n.index, fill_value=False)
    m = ok & ~bad & (abs((n.index - day).days) <= window_days) & (n.index != day)
    if "regime" in n:
        m &= n.regime.eq(n.regime.get(day))
    return n.index[m]


def matched_deltas(n: pd.DataFrame, flag: pd.Series, ok: pd.Series, outcomes: list[str],
                   window_days: int = WINDOW_DAYS, min_controls: int = MIN_CONTROLS, shift: int = 0) -> pd.DataFrame:
    rows = []
    for day in flag[flag].index:
        t = day + pd.Timedelta(days=shift)
        if t not in n.index or not ok.get(t, False):
            continue
        c = controls(n, flag, ok, t, window_days, shift)
        if len(c) < min_controls:
            continue
        r = {"day": t.strftime("%Y-%m-%d"), "n_controls": len(c)}
        r.update({o: n.at[t, o] - n.loc[c, o].median() for o in outcomes if o in n})
        rows.append(r)
    return pd.DataFrame(rows).set_index("day") if rows else pd.DataFrame(columns=["n_controls", *outcomes])


def summarize(m: pd.DataFrame, outcomes: list[str]) -> pd.DataFrame:
    cols = [o for o in outcomes if o in m]
    x = m[cols].astype(float)
    return pd.DataFrame({"median": x.median(), "n_higher": (x > 0).sum(), "n": x.notna().sum()})


def regression(n: pd.DataFrame, flag: pd.Series, ok: pd.Series, outcomes: list[str]) -> pd.DataFrame:
    import statsmodels.formula.api as smf
    e = n[ok].copy()
    e["flag"] = flag[ok].astype(int)
    e["tib_h"] = e.tib_min / 60
    e["wknd"] = _b(e, "is_weekend").astype(int)
    e["kcal100"] = e.active_cal_tminus1 / 100
    reg = " + C(regime)" if "regime" in e and e.regime.nunique() > 1 else ""
    rows = {}
    for o in outcomes:
        if o not in e:
            continue
        sub = e.dropna(subset=[o, "tib_h", "bedtime_h", "kcal100"])
        if sub.flag.sum() < 2:
            continue
        r = {"sd": float(sub[o].std())}
        for key, rhs in (("base", "flag + tib_h + wknd"), ("full", "flag + tib_h + wknd + bedtime_h + kcal100")):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                fit = smf.ols(f"{o} ~ {rhs}{reg}", sub).fit(cov_type="HAC", cov_kwds={"maxlags": 2})
            lo, hi = fit.conf_int().loc["flag"]
            r.update({f"{key}_coef": fit.params["flag"], f"{key}_lo": lo, f"{key}_hi": hi,
                      f"{key}_p": fit.pvalues["flag"]})
        rows[o] = r
    return pd.DataFrame.from_dict(rows, orient="index")


def report(n: pd.DataFrame, flag: pd.Series, ok: pd.Series, name: str, outcomes: list[str] = OUTCOMES,
           window_days: int = WINDOW_DAYS) -> str:
    outcomes = [o for o in outcomes if o in n]
    adj = tib_adjusted(n, flag, ok, outcomes)
    m0 = matched_deltas(adj, flag, ok, outcomes, window_days)
    m1 = matched_deltas(adj, flag, ok, outcomes, window_days, shift=1)
    s0, s1 = summarize(m0, outcomes), summarize(m1, outcomes)
    rg = regression(n, flag, ok, [o for o in outcomes if o not in NOT_ADJUSTED])
    L = [f"{name}: n={len(m0)} matched nights (same regime, +/-{window_days} d), "
         f"{int((flag & ok).sum())} eligible flagged / {int(ok.sum())} eligible (other confounders dropped); descriptive",
         f"days: {', '.join(m0.index) or '-'}",
         f"{'outcome':16s} {'night Δmed':>10s} {'higher':>7s} {'next Δmed':>10s}   OLS base [95% CI] p   | full p  (SD)"]
    for o in outcomes:
        a = s0.loc[o] if o in s0.index else None
        b = s1.loc[o] if o in s1.index else None
        cell = lambda s: "-" if s is None or not s["n"] else f"{s['median']:+.2f}"
        hi = "-" if a is None or not a["n"] else f"{int(a['n_higher'])}/{int(a['n'])}"
        if o in rg.index:
            r = rg.loc[o]
            ols = (f"{r.base_coef:+.2f} [{r.base_lo:+.2f},{r.base_hi:+.2f}] p={r.base_p:.2f} | "
                   f"{r.full_coef:+.2f} p={r.full_p:.2f}  ({r.sd:.2f})")
        else:
            ols = "-"
        L.append(f"{o:16s} {cell(a):>10s} {hi:>7s} {cell(b):>10s}   {ols}")
    L.append("night/next night = flagged (or following) night minus matched median, TIB/weekend-adjusted (tib_min raw); "
             "full OLS adds bedtime + prior-day kcal (may over-adjust). Many outcomes, small n: single hits are noise.")
    return "\n".join(L)


def board_summary(name: str, n: pd.DataFrame, flag: pd.Series, ok: pd.Series) -> str:
    keys = [o for o in ("lowest_hr", "ln_rmssd", "awake_min", "latency_min") if o in n]
    m = matched_deltas(tib_adjusted(n, flag, ok, keys), flag, ok, keys)
    s = summarize(m, keys)
    rg = regression(n, flag, ok, keys)
    parts = []
    for o in keys:
        if not s.loc[o, "n"]:
            continue
        p = f"{o} {s.loc[o, 'median']:+.2f} ({int(s.loc[o, 'n_higher'])}/{int(s.loc[o, 'n'])} up"
        if o in rg.index:
            p += f"; OLS {rg.loc[o, 'base_coef']:+.2f} p={rg.loc[o, 'base_p']:.2f}, full p={rg.loc[o, 'full_p']:.2f}"
        parts.append(p + ")")
    return f"flag_effect {name}: n={len(m)} matched, TIB-adj; " + ", ".join(parts) + "; descriptive"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--flag", required=True, help="build_nightly column, or tag name (tag_<name>)")
    ap.add_argument("--window", type=int, default=WINDOW_DAYS)
    ap.add_argument("--no-post", action="store_true", help="don't post a summary to the agent board")
    a = ap.parse_args(argv)
    warnings.filterwarnings("ignore")
    from build_nightly import build
    n = build()
    flag = flag_series(n, a.flag)
    ok = analysis_mask(n, a.flag, eligible(n))
    print(report(n, flag, ok, a.flag, window_days=a.window))
    if not a.no_post:
        from agent_board import post_safe
        post_safe("report", board_summary(a.flag, n, flag, ok), agent=os.environ.get("AGENT_NAME") or "flag_effect")
    return 0


if __name__ == "__main__":
    sys.exit(main())
