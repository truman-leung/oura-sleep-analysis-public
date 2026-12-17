"""Additive OLS factor decomposition for MAD trial nights against the clean nasal-spray baseline.

    uv run python scripts/factor_decomp.py                  # full clean nasal-spray baseline (default)
    uv run python scripts/factor_decomp.py --mm 2           # decompose a specific MAD setting
    uv run python scripts/factor_decomp.py --baseline clean_pretravel
    uv run python scripts/factor_decomp.py --jetlag --json  # include matched-day jet-lag comparison

Fits y ~ 1 + tib_min + bedtime_h + active_cal_tminus1 + active_cal_tminus2 + is_weekend on the
reference baseline and decomposes each metric's mean shift (target - baseline) into exact additive
contributions from time in bed, bedtime, 2-day prior activity, weekend, and an unexplained residual
(which bundles any MAD effect with unmeasured seasonal, recovery, and noise variance — descriptive
Tier 1 only, never an efficacy claim).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

METRICS = ("awake_min", "efficiency", "lowest_hr", "average_hrv", "restless_periods")
FEATURES = ("tib_min", "bedtime_h", "active_cal_tminus1", "active_cal_tminus2", "is_weekend")
MIN_REF_NIGHTS = 15
MIN_STEP_NIGHTS = 3
TRAVEL_GATE_DAYS = 14
RESIDUAL_NOTE = "residual bundles MAD + unmeasured confounders (season, recovery, noise); descriptive only"


def _flag(df: pd.DataFrame, col: str) -> pd.Series:
    return df[col].fillna(False).astype(bool) if col in df else pd.Series(False, index=df.index)


def ensure_lag2(n: pd.DataFrame, activity: pd.DataFrame | None = None) -> pd.DataFrame:
    """Return a copy of `n` with `active_cal_tminus2` (day t-2 active calories) populated.

    Uses `activity` (daily_activity DataFrame with `day` and `active_calories`) when provided so gaps
    in sleep days do not drop lag-2 values; otherwise shifts `active_cal_tminus1` by 1 calendar day.
    """
    if "active_cal_tminus2" in n:
        return n
    out = n.copy()
    cal_shift = (
        out["active_cal_tminus1"].reindex(out.index - pd.Timedelta(days=1)).values
        if "active_cal_tminus1" in out
        else np.nan
    )
    out["active_cal_tminus2"] = cal_shift
    if activity is not None and not activity.empty and {"day", "active_calories"} <= set(activity.columns):
        a = activity.assign(day=pd.to_datetime(activity["day"])).drop_duplicates("day", keep="last").set_index("day")
        lag2 = a["active_calories"].copy()
        lag2.index = lag2.index + pd.Timedelta(days=2)
        out["active_cal_tminus2"] = lag2.reindex(out.index).combine_first(out["active_cal_tminus2"])
    return out


def baseline_mask(n: pd.DataFrame, mode: str = "full_nasal", cfg: dict | None = None) -> pd.Series:
    """Reference baseline mask from subject config windows.

    - `full_nasal` (default): post-APAP nasal-spray era through the end of `clean_pretravel_nasal`,
      excluding APAP trial/tail, DISE, travel, post-travel washout, rest mode, excluded and
      temperature-outlier nights, and MAD nights.
    - `clean_pretravel`: the `clean_pretravel_nasal` window excluding excluded/temp-outlier nights.
    """
    from subject import date as subject_date, window

    idx = n.index
    _, clean_end = window("clean_pretravel_nasal", cfg)
    if mode == "clean_pretravel":
        clean_start, _ = window("clean_pretravel_nasal", cfg)
        mask = (idx >= clean_start) & (idx <= clean_end) & ~_flag(n, "is_excluded") & ~_flag(n, "is_temp_outlier")
    elif mode == "full_nasal":
        start = subject_date("nasal_spray_start", cfg)
        if "apap_rental_tail" in (cfg or {}).get("windows", {}) or cfg is None:
            try:
                _, tail_end = window("apap_rental_tail", cfg)
                start = max(start, tail_end + pd.Timedelta(days=1))
            except KeyError:
                pass
        excl = (
            _flag(n, "is_apap_trial")
            | _flag(n, "is_apap_rental_tail")
            | _flag(n, "is_dise_window")
            | _flag(n, "is_travel")
            | _flag(n, "is_post_travel_washout")
            | _flag(n, "is_rest_mode")
            | _flag(n, "is_excluded")
            | _flag(n, "is_temp_outlier")
        )
        mad = n["mad_mm"].notna() if "mad_mm" in n else pd.Series(False, index=idx)
        mask = (idx >= start) & (idx <= clean_end) & ~excl & ~mad
    else:
        raise ValueError(f"unknown baseline mode: {mode!r}")
    return pd.Series(mask, index=idx, dtype=bool)


def fit_ols(ref: pd.DataFrame, y_col: str, features: tuple[str, ...] = FEATURES) -> dict | None:
    """Fit OLS on complete rows of `ref`; return coefficients, R², and baseline means."""
    cols = [y_col, *features]
    if any(c not in ref.columns for c in cols):
        return None
    sub = ref[cols].astype(float).dropna()
    if len(sub) < max(MIN_REF_NIGHTS, len(features) + 2):
        return None
    X = np.column_stack([np.ones(len(sub)), sub[list(features)].to_numpy(dtype=float)])
    y = sub[y_col].to_numpy(dtype=float)
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    yhat = X @ beta
    dof = max(len(y) - X.shape[1], 1)
    s2 = float(np.sum((y - yhat) ** 2)) / dof
    cov = s2 * np.linalg.pinv(X.T @ X)
    ss_res = float(np.sum((y - yhat) ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = 0.0 if ss_tot == 0 else max(0.0, 1.0 - ss_res / ss_tot)
    return dict(
        n_ref=int(len(sub)),
        r2=round(r2, 4),
        intercept=float(beta[0]),
        coefs={f: float(b) for f, b in zip(features, beta[1:])},
        base_mean=float(y.mean()),
        feature_means={f: float(sub[f].mean()) for f in features},
        s2=s2,
        cov=cov.tolist(),
    )


def residual_se(model: dict, target: pd.DataFrame, features: tuple[str, ...] = FEATURES) -> float:
    """SE of the mean residual over `target` rows: night-level noise (s2 / n) plus the uncertainty of the
    baseline prediction at the target's mean covariates. Nights are treated as independent (a lower bound
    under autocorrelation)."""
    xbar = np.concatenate([[1.0], target[list(features)].astype(float).mean().to_numpy()])
    var = model["s2"] / len(target) + float(xbar @ np.asarray(model["cov"]) @ xbar)
    return float(np.sqrt(max(var, 0.0)))


def predict(model: dict, df: pd.DataFrame, features: tuple[str, ...] = FEATURES) -> pd.Series:
    """Predict expected values for rows of `df` with complete features."""
    if any(f not in df.columns for f in features):
        return pd.Series(np.nan, index=df.index, dtype=float)
    X = df[list(features)].astype(float)
    yhat = pd.Series(model["intercept"], index=df.index, dtype=float)
    for f in features:
        yhat = yhat + model["coefs"][f] * X[f]
    return yhat.where(X.notna().all(axis=1))


def decompose(
    n: pd.DataFrame,
    ref_mask: pd.Series,
    target_mask: pd.Series,
    metrics: tuple[str, ...] = METRICS,
) -> tuple[dict[str, dict], dict[str, dict]]:
    """Decompose mean shift (target - ref) into exact additive covariate contributions + residual."""
    df = ensure_lag2(n)
    ref = df[ref_mask.reindex(df.index, fill_value=False).astype(bool)]
    tgt = df[target_mask.reindex(df.index, fill_value=False).astype(bool)]
    out: dict[str, dict] = {}
    models: dict[str, dict] = {}
    for m in metrics:
        mod = fit_ols(ref, m)
        if mod is None or m not in tgt.columns:
            continue
        sub = tgt[[m, *FEATURES]].astype(float).dropna()
        if sub.empty:
            continue
        models[m] = mod
        t_mean = float(sub[m].mean())
        total = t_mean - mod["base_mean"]
        c = mod["coefs"]
        fm = mod["feature_means"]
        tib = c["tib_min"] * (float(sub["tib_min"].mean()) - fm["tib_min"])
        bed = c["bedtime_h"] * (float(sub["bedtime_h"].mean()) - fm["bedtime_h"])
        act = (
            c["active_cal_tminus1"] * (float(sub["active_cal_tminus1"].mean()) - fm["active_cal_tminus1"])
            + c["active_cal_tminus2"] * (float(sub["active_cal_tminus2"].mean()) - fm["active_cal_tminus2"])
        )
        wknd = c["is_weekend"] * (float(sub["is_weekend"].mean()) - fm["is_weekend"])
        explained = tib + bed + act + wknd
        resid = total - explained
        out[m] = dict(
            n_ref=mod["n_ref"],
            n_target=int(len(sub)),
            r2=round(mod["r2"], 3),
            base_mean=round(mod["base_mean"], 2),
            target_mean=round(t_mean, 2),
            total_shift=round(total, 2),
            tib=round(tib, 2),
            bedtime=round(bed, 2),
            activity=round(act, 2),
            weekend=round(wknd, 2),
            explained=round(explained, 2),
            residual=round(resid, 2),
            resid_se=round(residual_se(mod, sub), 2),
        )
    return out, models


def jetlag_comparison(
    n: pd.DataFrame,
    target_index: pd.DatetimeIndex,
    trip_out_day1: pd.Timestamp,
    trip_return_day1: pd.Timestamp,
    models: dict[str, dict],
    metrics: tuple[str, ...] = METRICS,
) -> dict:
    """Compare baseline-model residuals on matched post-flight days (outbound no-MAD vs return target)."""
    df = ensure_lag2(n)
    t_days = sorted(pd.Timestamp(d) for d in target_index)
    offsets = [(d - pd.Timestamp(trip_return_day1)).days for d in t_days]
    offsets = [o for o in offsets if o >= 0]
    if not offsets:
        return {"skip": "no post-return offsets"}
    # an outbound partner exists only while the outbound stay lasted (before the return day 1)
    offsets = [o for o in offsets if pd.Timestamp(trip_out_day1) + pd.Timedelta(days=o) < pd.Timestamp(trip_return_day1)]
    if not offsets:
        return {"skip": "no overlapping post-flight days"}
    out_days = [pd.Timestamp(trip_out_day1) + pd.Timedelta(days=o) for o in offsets]
    ret_days = [pd.Timestamp(trip_return_day1) + pd.Timedelta(days=o) for o in offsets]
    out_df = df.reindex(out_days)
    ret_df = df.reindex(ret_days)
    if "mad_mm" in out_df.columns:
        out_df = out_df[out_df["mad_mm"].isna()]
    per_metric = {}
    for m in metrics:
        mod = models.get(m)
        if mod is None or m not in df.columns:
            continue
        o_res = (out_df[m].astype(float) - predict(mod, out_df)).dropna()
        r_res = (ret_df[m].astype(float) - predict(mod, ret_df)).dropna()
        if o_res.empty or r_res.empty:
            continue
        per_metric[m] = dict(
            outbound_resid=round(float(o_res.mean()), 2),
            return_resid=round(float(r_res.mean()), 2),
            n_outbound=int(len(o_res)),
            n_return=int(len(r_res)),
        )
    if not per_metric:
        return {"skip": "no matched outbound days"}
    # Post-flight day numbers are 1-indexed (day1 = offset 0 -> Day 1)
    d_lo, d_hi = min(offsets) + 1, max(offsets) + 1
    return dict(
        day_range=f"d{d_lo}" if d_lo == d_hi else f"d{d_lo}-{d_hi}",
        outbound_days=[d.strftime("%Y-%m-%d") for d in out_days if d in out_df.index],
        return_days=[d.strftime("%Y-%m-%d") for d in ret_days if d in ret_df.index],
        metrics=per_metric,
    )


def select_target(n: pd.DataFrame, mm: float | None = None) -> tuple[pd.Series, str]:
    """Select exposed target slice: explicit `mm`, else latest setting if >= MIN_STEP_NIGHTS, else >= 1 mm."""
    if "mad_mm" not in n.columns or not n["mad_mm"].notna().any():
        return pd.Series(False, index=n.index, dtype=bool), "none"
    if mm is not None:
        return (n["mad_mm"] == float(mm)), f"{mm:g} mm"
    exp = n[n["mad_mm"].notna()].sort_index()
    latest_mm = float(exp["mad_mm"].iloc[-1])
    cur_mask = n["mad_mm"] == latest_mm
    if int(cur_mask.sum()) >= MIN_STEP_NIGHTS:
        return cur_mask, f"{latest_mm:g} mm"
    ge1 = n["mad_mm"] >= 1.0
    if ge1.any():
        return ge1, ">=1 mm"
    return n["mad_mm"].notna(), "exposed"


def factor_summary(
    n: pd.DataFrame,
    ref_mask: pd.Series,
    travel_end: pd.Timestamp | None = None,
    trip_out_day1: pd.Timestamp | None = None,
    trip_return_day1: pd.Timestamp | None = None,
    today: pd.Timestamp | None = None,
    mm: float | None = None,
    baseline_name: str = "full_nasal",
    force_jetlag: bool = False,
    travel_gate_days: int = TRAVEL_GATE_DAYS,
    activity: pd.DataFrame | None = None,
) -> dict:
    """Structured factor-decomposition payload for CLI and `checkin.py`."""
    if n is None or n.empty or "mad_mm" not in n.columns or not n["mad_mm"].notna().any():
        return {"skip": "no device nights yet"}
    df = ensure_lag2(n.sort_index(), activity=activity)
    target_mask, basis = select_target(df, mm=mm)
    if not target_mask.any():
        return {"skip": f"no nights for {basis}"}
    metrics, models = decompose(df, ref_mask, target_mask)
    if not metrics:
        return {"skip": "insufficient reference or target nights"}
    any_m = next(iter(metrics.values()))
    jl: dict = {"skip": True}
    in_gate = (
        travel_end is not None
        and today is not None
        and 0 <= (pd.Timestamp(today) - pd.Timestamp(travel_end)).days <= travel_gate_days
    )
    if (force_jetlag or in_gate) and trip_out_day1 is not None and trip_return_day1 is not None:
        jl = jetlag_comparison(df, df.index[target_mask], trip_out_day1, trip_return_day1, models)
    return dict(
        basis=basis,
        baseline=baseline_name,
        n_ref=any_m["n_ref"],
        n_target=any_m["n_target"],
        target_days=[pd.Timestamp(d).strftime("%Y-%m-%d") for d in df.index[target_mask]],
        metrics=metrics,
        jetlag=jl,
        note=RESIDUAL_NOTE,
    )


def format_text(rep: dict) -> str:
    if rep.get("skip"):
        return f"factor_decomp: {rep['skip']}"
    L = [f"Factor decomposition: {rep['basis']} (n={rep['n_target']}) vs {rep['baseline']} (n={rep['n_ref']})"]
    L.append(f"{'metric':<17} {'total':>7} {'tib':>7} {'bed':>7} {'act':>7} {'wknd':>7} {'resid':>7} {'±SE':>6} {'R2':>6}")
    for m, d in rep["metrics"].items():
        L.append(
            f"{m:<17} {d['total_shift']:+7.2f} {d['tib']:+7.2f} {d['bedtime']:+7.2f} "
            f"{d['activity']:+7.2f} {d['weekend']:+7.2f} {d['residual']:+7.2f} ±{d['resid_se']:5.2f} {d['r2']:6.2f}"
        )
    jl = rep.get("jetlag") or {}
    if isinstance(jl, dict) and not jl.get("skip") and jl.get("metrics"):
        L.append(f"\nMatched-day jet-lag residuals ({jl['day_range']}: outbound no-MAD vs return):")
        for m, v in jl["metrics"].items():
            L.append(f"  {m:<17} out {v['outbound_resid']:+7.2f} (n={v['n_outbound']}) | ret {v['return_resid']:+7.2f} (n={v['n_return']})")
    L.append(f"\nNote: {rep['note']}")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Additive OLS factor decomposition for MAD nights")
    ap.add_argument("--mm", type=float, default=None, help="specific MAD setting (mm); default: current step")
    ap.add_argument("--baseline", choices=("full_nasal", "clean_pretravel"), default="full_nasal")
    ap.add_argument("--jetlag", action="store_true", help="always include matched-day jet-lag comparison")
    ap.add_argument("--json", action="store_true", help="emit JSON payload")
    ap.add_argument("--today", help="YYYY-MM-DD (default: today in the subject time zone)")
    a = ap.parse_args(argv)

    from build_nightly import build
    from load_cache import load
    from subject import date as subject_date, window

    today = pd.Timestamp(a.today) if a.today else pd.Timestamp.now(tz=__import__("subject").TZ).tz_localize(None).normalize()
    n = build()
    act = load("daily_activity")
    ref = baseline_mask(n, mode=a.baseline)
    _, travel_end = window("travel")
    rep = factor_summary(
        n,
        ref,
        travel_end=travel_end,
        trip_out_day1=subject_date("trip_out_day1"),
        trip_return_day1=subject_date("trip_return_day1"),
        today=today,
        mm=a.mm,
        baseline_name=a.baseline,
        force_jetlag=a.jetlag,
        activity=act,
    )
    print(json.dumps(rep, indent=1, default=str) if a.json else format_text(rep))
    import os
    from agent_board import post_safe
    if rep.get("skip"):
        msg = f"factor_decomp: {rep['skip']}"
    else:
        ms = rep["metrics"]
        msg = f"factor_decomp {rep['basis']} n={rep['n_target']} vs {rep['baseline']}: " + "; ".join(
            f"{k} total {d['total_shift']:+.1f} resid {d['residual']:+.1f}±{d['resid_se']:.1f}"
            for k, d in ms.items() if k in ("awake_min", "lowest_hr", "restless_periods"))
    post_safe("report", msg, agent=os.environ.get("AGENT_NAME") or "factor_decomp", ref="scripts/factor_decomp.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
