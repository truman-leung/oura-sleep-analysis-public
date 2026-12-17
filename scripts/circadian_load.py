"""Sleep-timing regularity, social jetlag, Sleep Regularity Index and training-load carryover.

Exploratory, observational. Uses clean nights only (not excluded, not a temperature outlier).

    uv run python scripts/circadian_load.py --compact          # default
    uv run python scripts/circadian_load.py --json --window 28

Sections: (1) rolling SD of bedtime / wake / midpoint, (2) social jetlag with bootstrap CI,
(3) Sleep Regularity Index from hypnograms (interval fallback), (4) carryover of load
(EWMA of active calories) and stress/resilience onto next-night outcomes.
Load is expressed only as EWMA levels and their difference; no quotient of loads is computed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

SLOT_MIN = 5
SLOTS_DAY = 288
OUTCOMES = ("ln_rmssd", "lowest_hr", "awake_min")
OUT_SHORT = {"ln_rmssd": "lnRMSSD", "lowest_hr": "lowHR", "awake_min": "awake"}
RESILIENCE = {"limited": 1, "adequate": 2, "solid": 3, "strong": 4, "exceptional": 5}
MIN_FIT_N = 30


# ---------------------------------------------------------------- helpers
def unwrap_hours(h) -> pd.Series | float:
    """Wrap clock hours into (-12, 12] relative to 00:00 (23:00 -> -1, 01:00 -> 1)."""
    s = pd.Series(h, dtype=float) if not np.isscalar(h) else pd.Series([float(h)])
    out = s - 24 * np.ceil((s - 12) / 24)
    return out if not np.isscalar(h) else float(out.iloc[0])


def center_hours(h: pd.Series) -> pd.Series:
    """Re-express clock hours around the series' own circular mean c, as c + ((h - c + 12) mod 24) - 12.
    build_nightly writes any clock time from 12:00 as h - 24 (13:00 -> -11), which suits bedtimes but
    splits a wake time just after noon from the 07:00 cluster; centring keeps each column contiguous."""
    s = pd.Series(h, dtype=float)
    v = s.dropna()
    if v.empty:
        return s
    ang = v.to_numpy() * 2 * np.pi / 24
    c = float(np.arctan2(np.sin(ang).mean(), np.cos(ang).mean()) * 24 / (2 * np.pi))
    return c + ((s - c + 12) % 24) - 12


def clean_nights(nightly: pd.DataFrame) -> pd.DataFrame:
    if nightly is None or nightly.empty:
        return pd.DataFrame()
    df = nightly.copy()
    df.index = pd.to_datetime(df.index).normalize()
    bad = pd.Series(False, index=df.index)
    for c in ("is_excluded", "is_temp_outlier"):
        if c in df.columns:
            bad |= df[c].fillna(0).astype(bool)
    df = df[~bad.values]
    for c in ("bedtime_h", "waketime_h", "midpoint_h"):
        if c in df.columns:
            df[c] = center_hours(unwrap_hours(df[c].astype(float))).values
    if "is_weekend" in df.columns:
        df["is_weekend"] = df["is_weekend"].fillna(0).astype(bool)
    return df.sort_index()


STAB_REF_QUANTILE = 0.90   # limits = this percentile of the clean window's own drift / 3-night range ...
STAB_FLOOR_MIN = 45        # ... but never tighter than this
STAB_MIN_REF = 10          # fewer clean nights than this: fall back to the floor


def circadian_stabilized(nightly: pd.DataFrame, clean_window: tuple, max_drift_min: float | None = None,
                         max_range_min: float | None = None, min_consec: int = 3) -> dict:
    """Data-driven re-entrainment gate (diagnostic only; drops no nights from any baseline).
    Sleep midpoints (midpoint_h) are unwrapped and re-expressed around the clean-window median midpoint
    (circularly, so 23:30 and 00:30 are 60 min apart). Per night: delta_ms_min = |midpoint - clean median| x 60;
    range_ms_3d_min = rolling 3-night (max - min) x 60. Stabilized when each of the last `min_consec` nights
    meets both limits. Limits default to the clean window's own p90 of each quantity (floor 45 min), so a
    naturally irregular sleeper is judged against their own spread; pass both limits to fix them."""
    out = dict(stabilized=False, latest_day=None, delta_ms_min=None, range_ms_3d_min=None, consecutive_ok=0,
               clean_median_h=None, n_clean=0, max_drift_min=max_drift_min, max_range_min=max_range_min,
               min_consec=min_consec, limits_basis=None)
    if nightly is None or nightly.empty or "midpoint_h" not in nightly:
        return out
    mid = unwrap_hours(pd.Series(nightly["midpoint_h"].astype(float).values,
                                 index=pd.to_datetime(nightly.index).normalize())).sort_index().dropna()
    lo, hi = pd.Timestamp(clean_window[0]), pd.Timestamp(clean_window[1])
    ref = mid[(mid.index >= lo) & (mid.index <= hi)]
    if ref.empty or mid.empty:
        return out
    ref_med = float(center_hours(ref).median())
    m = ref_med + ((mid - ref_med + 12) % 24) - 12
    delta = (m - ref_med).abs() * 60
    rng = (m.rolling(3).max() - m.rolling(3).min()) * 60
    inref = (m.index >= lo) & (m.index <= hi)
    if max_drift_min is not None and max_range_min is not None:
        basis = "fixed"
    else:
        dref, rref = delta[inref], rng[inref].dropna()
        enough = len(dref) >= STAB_MIN_REF and len(rref) >= STAB_MIN_REF
        q = lambda x: max(STAB_FLOOR_MIN, float(x.quantile(STAB_REF_QUANTILE))) if enough else STAB_FLOOR_MIN
        max_drift_min = q(dref) if max_drift_min is None else max_drift_min
        max_range_min = q(rref) if max_range_min is None else max_range_min
        basis = f"clean p{STAB_REF_QUANTILE * 100:.0f}" if enough else "floor"
    out.update(max_drift_min=float(max_drift_min), max_range_min=float(max_range_min), limits_basis=basis)
    ok = (delta <= max_drift_min) & (rng <= max_range_min)
    run = 0
    for v in ok.values[::-1]:
        if not v:
            break
        run += 1
    out.update(stabilized=bool(run >= min_consec), latest_day=m.index[-1].strftime("%Y-%m-%d"),
               delta_ms_min=float(delta.iloc[-1]),
               range_ms_3d_min=None if pd.isna(rng.iloc[-1]) else float(rng.iloc[-1]),
               consecutive_ok=int(run), clean_median_h=ref_med, n_clean=int(len(ref)))
    return out


def stabilization_line(st: dict) -> str:
    if st.get("latest_day") is None:
        return "Circadian stabilization: no midpoint data"
    rng = "NA" if st["range_ms_3d_min"] is None else f"{st['range_ms_3d_min']:.0f}"
    return (f"Circadian stabilization: {'yes' if st['stabilized'] else 'no'} ({st['consecutive_ok']}/{st['min_consec']} nights "
            f"in limits); {st['latest_day'][5:]} midpoint {st['delta_ms_min']:.0f} min from clean median, "
            f"3-night range {rng} min (limits {st['max_drift_min']:.0f}/{st['max_range_min']:.0f}"
            + (f", {st['limits_basis']})" if st.get("limits_basis") else ")"))


def _num(x) -> float | None:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if np.isfinite(x) else None


# ---------------------------------------------------------------- 1. regularity SD
def regularity(clean: pd.DataFrame, window: int = 28) -> dict:
    """Calendar-day rolling SD (minutes) of bedtime, wake time, midpoint; 7 d (min 4) and `window` d (min 10)."""
    out: dict = {}
    for col, name in (("bedtime_h", "bedtime"), ("waketime_h", "wake"), ("midpoint_h", "midpoint")):
        if clean.empty or col not in clean.columns or clean[col].notna().sum() == 0:
            out[name] = {"sd7_now": None, "sd7_median": None, "sdw_now": None, "sdw_median": None}
            continue
        cal = clean[col].astype(float).reindex(pd.date_range(clean.index.min(), clean.index.max(), freq="D"))
        s7 = cal.rolling(7, min_periods=4).std() * 60
        sw = cal.rolling(window, min_periods=10).std() * 60
        out[name] = {"sd7_now": _num(s7.iloc[-1]), "sd7_median": _num(s7.median()),
                     "sdw_now": _num(sw.iloc[-1]), "sdw_median": _num(sw.median())}
    return out


# ---------------------------------------------------------------- 2. social jetlag
def social_jetlag(clean: pd.DataFrame, n_boot: int = 2000, seed: int = 20240601) -> dict:
    res = {"hours": None, "ci_lo": None, "ci_hi": None, "n_weekend": 0, "n_weekday": 0, "n_boot": n_boot}
    if clean.empty or "midpoint_h" not in clean.columns or "is_weekend" not in clean.columns:
        return res
    mid = clean["midpoint_h"].astype(float)
    we = mid[clean["is_weekend"]].dropna().to_numpy()
    wd = mid[~clean["is_weekend"]].dropna().to_numpy()
    res["n_weekend"], res["n_weekday"] = len(we), len(wd)
    if len(we) < 2 or len(wd) < 2:
        return res
    rng = np.random.default_rng(seed)
    bw = we[rng.integers(0, len(we), (n_boot, len(we)))].mean(axis=1)
    bd = wd[rng.integers(0, len(wd), (n_boot, len(wd)))].mean(axis=1)
    diff = bw - bd
    res.update(hours=float(we.mean() - wd.mean()),
               ci_lo=float(np.percentile(diff, 2.5)), ci_hi=float(np.percentile(diff, 97.5)))
    return res


# ---------------------------------------------------------------- 3. Sleep Regularity Index
def _wall(ts) -> pd.Timestamp:
    t = pd.Timestamp(ts)
    return t.tz_localize(None) if t.tzinfo is not None else t


def hypnogram_intervals(start, phases) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Sleep runs (phases '1','2','3'; '4' = wake) as wall-clock (start, end) intervals."""
    if not isinstance(phases, str) or not phases:
        return []
    asleep = np.array([c in "123" for c in phases], dtype=np.int8)
    d = np.diff(np.concatenate([[0], asleep, [0]]))
    t0 = _wall(start)
    return [(t0 + pd.Timedelta(minutes=SLOT_MIN * int(a)), t0 + pd.Timedelta(minutes=SLOT_MIN * int(b)))
            for a, b in zip(np.where(d == 1)[0], np.where(d == -1)[0])]


def sleep_regularity(clean: pd.DataFrame, sleep: pd.DataFrame | None, window: int = 28) -> dict:
    """SRI = 200 * P(same asleep/awake state 24 h apart) - 100 on a 5-min local-clock grid.

    Each clean wake day D owns the tile [D-6h, D+18h); anything inside a tile and outside a
    sleep interval is wake, anything outside all tiles is unknown (pairs dropped)."""
    res = {"method": "none", "sri_recent": None, "sri_history": None, "n_pairs_recent": 0, "n_pairs_history": 0,
           "window": window}
    if clean.empty:
        return res
    days = pd.DatetimeIndex(clean.index)
    d0 = days.min()
    nd = (days.max() - d0).days + 1
    origin = d0 - pd.Timedelta(hours=6)
    state = np.full(nd * SLOTS_DAY, np.nan)
    tile = np.full(nd * SLOTS_DAY, -1, dtype=int)
    for d in days:
        k = (d - d0).days
        state[k * SLOTS_DAY:(k + 1) * SLOTS_DAY] = 0.0
        tile[k * SLOTS_DAY:(k + 1) * SLOTS_DAY] = k

    by_day: dict[pd.Timestamp, list] = {}
    if sleep is not None and not sleep.empty and {"bedtime_start", "sleep_phase_5_min"} <= set(sleep.columns):
        sl = sleep.copy()
        if "type" in sl.columns:
            sl = sl[sl["type"].astype(str) != "deleted"]
        if "day" in sl.columns:
            sl["_d"] = pd.to_datetime(sl["day"], errors="coerce").dt.normalize()
        else:
            sl["_d"] = sl["bedtime_end"].map(lambda s: _wall(s).normalize())
        for _, r in sl.iterrows():
            if r["_d"] in days and isinstance(r["sleep_phase_5_min"], str) and r["sleep_phase_5_min"]:
                by_day.setdefault(r["_d"], []).extend(hypnogram_intervals(r["bedtime_start"], r["sleep_phase_5_min"]))
    n_hyp = len(by_day)
    n_int = 0
    for d in days:
        if d in by_day:
            continue
        row = clean.loc[d]
        if {"bedtime_h", "waketime_h"} <= set(clean.columns) and pd.notna(row["bedtime_h"]) and pd.notna(row["waketime_h"]):
            by_day[d] = [(d + pd.Timedelta(hours=float(row["bedtime_h"])), d + pd.Timedelta(hours=float(row["waketime_h"])))]
            n_int += 1
    res["method"] = "hypnogram" if n_int == 0 and n_hyp else ("interval" if n_hyp == 0 else "mixed")

    for ivs in by_day.values():
        for a, b in ivs:
            i = int(round((a - origin) / pd.Timedelta(minutes=SLOT_MIN)))
            j = int(round((b - origin) / pd.Timedelta(minutes=SLOT_MIN)))
            i, j = max(i, 0), min(j, len(state))
            if j > i:
                seg = slice(i, j)
                m = tile[seg] >= 0
                st = state[seg]
                st[m] = 1.0
                state[seg] = st

    a, b = state[:-SLOTS_DAY], state[SLOTS_DAY:]
    later_tile = tile[SLOTS_DAY:]
    valid = ~np.isnan(a) & ~np.isnan(b)
    for key, mask in (("history", valid), ("recent", valid & (later_tile >= nd - window))):
        n = int(mask.sum())
        res[f"n_pairs_{key}"] = n
        if n:
            res[f"sri_{key}"] = float(200 * np.mean(a[mask] == b[mask]) - 100)
    return res


# ---------------------------------------------------------------- 4. carryover
def _daily(df: pd.DataFrame | None, col: str, scale: float = 1.0) -> pd.Series | None:
    if df is None or df.empty or col not in df.columns or "day" not in df.columns:
        return None
    s = pd.Series(pd.to_numeric(df[col], errors="coerce").to_numpy() * scale,
                  index=pd.to_datetime(df["day"]).dt.normalize())
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s if s.notna().any() else None


def load_features(activity: pd.DataFrame | None) -> pd.DataFrame | None:
    """EWMA of active calories on calendar days: 28-day level and (7-day minus 28-day) difference."""
    a = _daily(activity, "active_calories")
    if a is None:
        return None
    a = a.reindex(pd.date_range(a.index.min(), a.index.max(), freq="D"))
    e7 = a.ewm(span=7, adjust=False, min_periods=7).mean()
    e28 = a.ewm(span=28, adjust=False, min_periods=14).mean()
    return pd.DataFrame({"ewma28": e28, "ewma_diff": e7 - e28})


def stress_features(stress: pd.DataFrame | None, resilience: pd.DataFrame | None) -> pd.DataFrame:
    cols = {}
    for src, name, scale in (("stress_high", "stress_min", 1 / 60), ("recovery_high", "recov_min", 1 / 60)):
        s = _daily(stress, src, scale)
        if s is not None:
            cols[name] = s
    if resilience is not None and not resilience.empty and {"day", "level"} <= set(resilience.columns):
        lv = resilience["level"].astype(str).str.lower().map(RESILIENCE)
        r = pd.Series(lv.to_numpy(dtype=float), index=pd.to_datetime(resilience["day"]).dt.normalize())
        r = r[~r.index.duplicated(keep="last")].dropna()
        if len(r):
            cols["resil"] = r.sort_index()
    return pd.DataFrame(cols)


def _rss(y: np.ndarray, X: np.ndarray) -> float:
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    r = y - X @ beta
    return float(r @ r)


def carryover(clean: pd.DataFrame, activity, stress, resilience, lags=(1, 2), maxlags: int = 3) -> dict:
    import statsmodels.api as sm
    from statsmodels.stats.multitest import multipletests

    out: dict = {"available": False, "fits": [], "stress_block": False}
    lf = load_features(activity)
    if clean.empty or lf is None:
        return out
    sf = stress_features(stress, resilience)
    out["available"] = True
    out["stress_block"] = sf.shape[1] > 0
    out["load_terms"] = list(lf.columns)
    out["stress_terms"] = list(sf.columns)
    for outcome in OUTCOMES:
        if outcome not in clean.columns:
            continue
        for lag in lags:
            shifted = clean.index - pd.Timedelta(days=lag)
            X = pd.DataFrame(index=clean.index)
            X["weekend"] = clean["is_weekend"].astype(float).to_numpy() if "is_weekend" in clean.columns else 0.0
            for c in lf.columns:
                X[c] = lf[c].reindex(shifted).to_numpy()
            for c in sf.columns:
                X[c] = sf[c].reindex(shifted).to_numpy()
            X["y"] = clean[outcome].astype(float).to_numpy()
            X = X.dropna()
            rec = {"outcome": outcome, "lag": lag, "n": int(len(X)), "load_r2": None, "stress_r2": None, "coefs": {}}
            if len(X) < MIN_FIT_N:
                rec["note"] = f"n<{MIN_FIT_N}"
                out["fits"].append(rec)
                continue
            y = X.pop("y").to_numpy()
            keep = [c for c in X.columns if X[c].std() > 0]
            load_t = [c for c in lf.columns if c in keep]
            stress_t = [c for c in sf.columns if c in keep]
            base_t = [c for c in ("weekend",) if c in keep]
            ones = np.ones((len(X), 1))

            def design(terms):
                return np.hstack([ones, X[terms].to_numpy()]) if terms else ones

            rss0 = _rss(y, design(base_t))
            if load_t and rss0 > 0:
                rec["load_r2"] = float(1 - _rss(y, design(base_t + load_t)) / rss0)
            if stress_t and rss0 > 0:
                rec["stress_r2"] = float(1 - _rss(y, design(base_t + stress_t)) / rss0)
            block = load_t + stress_t
            if block:
                fit = sm.OLS(y, design(base_t + block)).fit(cov_type="HAC", cov_kwds={"maxlags": maxlags})
                names = ["const"] + base_t + block
                coef = dict(zip(names, fit.params))
                pv = dict(zip(names, fit.pvalues))
                rec["coefs"] = {c: {"coef": float(coef[c]), "p": float(pv[c]), "q": None} for c in block}
            out["fits"].append(rec)
    # One BH-FDR family across every (outcome, lag, term) p-value from all fits, not per fit.
    family = [(rec, t) for rec in out["fits"] for t in (rec.get("coefs") or {})
              if np.isfinite(rec["coefs"][t]["p"])]
    if family:
        q = multipletests([rec["coefs"][t]["p"] for rec, t in family], method="fdr_bh")[1]
        for (rec, t), qq in zip(family, q):
            rec["coefs"][t]["q"] = float(qq)
    out["fdr_family_size"] = len(family)
    return out


# ---------------------------------------------------------------- assembly / output
def analyse(nightly: pd.DataFrame, sleep=None, activity=None, stress=None, resilience=None, window: int = 28,
            clean_window: tuple | None = None) -> dict:
    clean = clean_nights(nightly)
    return {"label": "exploratory, observational", "n_clean": int(len(clean)), "window": window,
            "regularity": regularity(clean, window), "social_jetlag": social_jetlag(clean),
            "sri": sleep_regularity(clean, sleep, window), "carryover": carryover(clean, activity, stress, resilience),
            "stabilization": circadian_stabilized(nightly, clean_window) if clean_window else None}


def _f(x, spec=".0f", na="NA") -> str:
    return na if x is None else format(x, spec)


def compact(res: dict) -> str:
    w = res["window"]
    L = [f"Circadian regularity and load carryover (exploratory; clean n={res['n_clean']})"]
    for k, lab in (("bedtime", "bed"), ("wake", "wake"), ("midpoint", "mid")):
        r = res["regularity"][k]
        L.append(f"SD min {lab}: 7d {_f(r['sd7_now'])} (med {_f(r['sd7_median'])}); "
                 f"{w}d {_f(r['sdw_now'])} (med {_f(r['sdw_median'])})")
    sj = res["social_jetlag"]
    L.append(f"Social jetlag {_f(sj['hours'], '+.2f')} h [{_f(sj['ci_lo'], '+.2f')}, {_f(sj['ci_hi'], '+.2f')}] "
             f"(wkend n={sj['n_weekend']}, wkday n={sj['n_weekday']})")
    s = res["sri"]
    L.append(f"SRI {w}d {_f(s['sri_recent'], '.1f')} (pairs {s['n_pairs_recent']}), history {_f(s['sri_history'], '.1f')}; "
             f"method {s['method']}")
    c = res["carryover"]
    if not c["available"]:
        L.append("Carryover: no activity data")
    else:
        L.append("Carryover (OLS HAC, BH q; load = EWMA28 + acute-minus-chronic kcal; "
                 + ("stress block present)" if c["stress_block"] else "stress block absent)"))
        for r in c["fits"]:
            head = f"{OUT_SHORT[r['outcome']]} L{r['lag']} n={r['n']}"
            if not r["coefs"]:
                L.append(f"{head} {r.get('note', 'no fit')}")
                continue
            top = min(r["coefs"], key=lambda k: (r["coefs"][k]["q"] is None, r["coefs"][k]["q"] or 1.0))
            t = r["coefs"][top]
            L.append(f"{head} R2 load {_f(r['load_r2'], '.2f')} stress {_f(r['stress_r2'], '.2f')}; "
                     f"top {top} {t['coef']:+.3g} q={_f(t['q'], '.3f')}")
    if res.get("stabilization"):
        L.append(stabilization_line(res["stabilization"]))
    return "\n".join(L) + "\n"


def _jsonable(o):
    if isinstance(o, dict):
        return {k: _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, (float, np.floating)):
        return float(o) if np.isfinite(o) else None
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--compact", action="store_true", help="short text (default)")
    g.add_argument("--json", action="store_true", help="full JSON")
    ap.add_argument("--window", type=int, default=28, help="calendar-day window (default 28)")
    args = ap.parse_args(argv)

    from build_nightly import build
    from load_cache import load

    def safe(ep):
        try:
            return load(ep)
        except Exception:
            return pd.DataFrame()

    from subject import window as subject_window
    nightly = build()
    res = analyse(nightly, safe("sleep"), safe("daily_activity"), safe("daily_stress"), safe("daily_resilience"),
                  window=args.window, clean_window=subject_window("clean_pretravel_nasal"))
    print(json.dumps(_jsonable(res), indent=1) if args.json else compact(res), end="" if not args.json else "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
