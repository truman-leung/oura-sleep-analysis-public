"""Subjective-to-objective predictor: which overnight metrics track the morning Groggy / evening Energy ratings.

Associations only, never causal. Targets come from build_nightly ratings (`groggy`: morning 1-5 about the night
that just ended, higher = groggier; `energy`: evening 1-5 about that day).

Per target:
1. Join rated nights with the predictor columns; drop predictors with > 30% missing among rated nights or no
   variance, keep NaNs; ridge imputes with training-fold medians inside each CV fold (counts reported).
2. Sample-size gate:
   - n < 15: descriptive only. Spearman rho per predictor with p and Benjamini-Hochberg q, sorted by |rho|,
     labelled "exploratory (n < 15)", plus how many more rated nights are needed.
   - n >= 15: also a standardized ridge regression (numpy closed form; standardization fitted inside each
     training fold), alpha chosen by CV over a log grid (LOOCV when n <= 30 else 5-fold, fixed seed), CV R^2 and
     MAE, permutation importance (drop in CV R^2 when one column is shuffled, mean over >= 20 shuffles).
     The CV R^2 of the selected alpha is optimistic (alpha is picked on the same folds); treat it as an upper bound.
3. Composite comparison: Oura `readiness_score` alone vs the top raw/shape feature alone (single-predictor CV R^2
   and MAE when n >= 15, |Spearman rho| when n < 15). readiness_score is kept out of the main feature set
   because it is a composite of the other signals.

Usage: uv run python scripts/symptom_model.py [--compact | --json] [--target groggy|energy|both]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from build_nightly import CURVE_COLS
except Exception:  # pragma: no cover - fallback keeps pure functions importable
    CURVE_COLS = ["hr_slope_h1_bpm_per_h", "hr_slope_h2_bpm_per_h", "hrv_slope_h1_ln_per_h",
                  "hrv_slope_h2_ln_per_h", "hr_onset_bpm", "hr_descent_90_min", "hr_rebound_last2h_bpm",
                  "hr_rebound_last2h_slope", "hrv_last2h_minus_mid_ln"]

TARGETS = ("groggy", "energy")
COMPOSITE = "readiness_score"
PREDICTORS = ["ln_rmssd", "average_hrv", "lowest_hr", "awake_min", "late_wake_min", "efficiency", "rem_hr_surge",
              "longest_deep_min", "deep_first3h_min", "rem_bouts", "mean_rem_bout_min", "longest_rem_min",
              "rem_last3h_min", "midpoint_h", "active_cal_tminus1", "snorelab_score", "tst_min", *CURVE_COLS]
MIN_N = 15
MIN_SCREEN_N = 7   # below this, rank correlations of 1-5 ratings are noise (3 points can give rho = +/-1): no screen
MAX_MISSING = 0.30
LOOCV_MAX_N = 30
ALPHAS = np.logspace(-3, 3, 13)
N_REPEATS = 20
SEED = 0
GATE_EXPLORATORY = "exploratory (n < 15)"
GATE_RIDGE = "ridge CV (n >= 15)"


# ---------------------------------------------------------------- data prep

def prepare(nightly: pd.DataFrame, target: str, predictors: list[str] | None = None,
            max_missing: float = MAX_MISSING) -> tuple[pd.DataFrame, pd.Series, list[str]]:
    """Rated nights only; drop predictors with too much missingness or <= 1 distinct non-NaN value.
    Remaining NaNs are kept: the Spearman screen drops them pairwise and ridge imputes them with medians
    from each training fold, so no held-out value leaks into the imputation.

    Returns (X, y, dropped) where dropped lists predictor names removed (absent columns are ignored silently).
    """
    predictors = PREDICTORS if predictors is None else predictors
    rated = nightly[nightly[target].notna()] if target in nightly else nightly.iloc[0:0]
    y = rated[target].astype(float) if target in rated else pd.Series(dtype=float)
    cols = [c for c in predictors if c in rated.columns and c != target]
    X = rated[cols].apply(pd.to_numeric, errors="coerce").astype(float)
    dropped: list[str] = []
    if len(X):
        miss = X.isna().mean()
        dropped = [c for c in cols if miss[c] > max_missing]
        X = X.drop(columns=dropped)
        flat = [c for c in X.columns if X[c].nunique() <= 1]
        dropped += flat
        X = X.drop(columns=flat)
    return X, y, dropped


# ---------------------------------------------------------------- descriptive screen

def spearman_screen(X: pd.DataFrame, y: pd.Series) -> pd.DataFrame:
    """Spearman rho, p and BH q per predictor, sorted by |rho| (descending)."""
    rows = []
    for c in X.columns:
        ok = X[c].notna().to_numpy() & y.notna().to_numpy()
        if ok.sum() < MIN_SCREEN_N:
            continue
        rho, p = stats.spearmanr(X[c].to_numpy()[ok], y.to_numpy()[ok])
        rows.append((c, float(rho), float(p)))
    df = pd.DataFrame(rows, columns=["feature", "rho", "p"]).dropna(subset=["rho", "p"])
    if df.empty:
        return df.assign(q=pd.Series(dtype=float))
    df["q"] = multipletests(df["p"].to_numpy(), method="fdr_bh")[1]
    return df.reindex(df["rho"].abs().sort_values(ascending=False).index).reset_index(drop=True)


# ---------------------------------------------------------------- ridge (numpy)

def ridge_fit(X, y, alpha: float) -> dict:
    """Standardized ridge, closed form, fitted on the rows given (one training fold).
    NaNs are imputed with this fold's column medians, which are stored and reused by ridge_predict."""
    Xa = np.asarray(X, dtype=float)
    ya = np.asarray(y, dtype=float)
    with np.errstate(all="ignore"):
        med = np.nanmedian(Xa, axis=0) if np.isnan(Xa).any() else np.median(Xa, axis=0)
    med = np.where(np.isnan(med), 0.0, med)          # a column all-NaN in this fold
    Xa = np.where(np.isnan(Xa), med, Xa)
    mu = Xa.mean(axis=0)
    sd = Xa.std(axis=0)
    sd[sd == 0] = 1.0
    Z = (Xa - mu) / sd
    ym = ya.mean()
    p = Z.shape[1]
    coef = np.linalg.solve(Z.T @ Z + alpha * np.eye(p), Z.T @ (ya - ym))
    return {"med": med, "mu": mu, "sd": sd, "coef": coef, "intercept": ym, "alpha": alpha}


def ridge_predict(model: dict, X) -> np.ndarray:
    Xa = np.asarray(X, dtype=float)
    Xa = np.where(np.isnan(Xa), model["med"], Xa)    # training-fold medians, never the test fold's
    Z = (Xa - model["mu"]) / model["sd"]
    return Z @ model["coef"] + model["intercept"]


def _folds(n: int, seed: int) -> list[np.ndarray]:
    if n <= LOOCV_MAX_N:
        return [np.array([i]) for i in range(n)]
    idx = np.random.default_rng(seed).permutation(n)
    return np.array_split(idx, 5)


def _cv_predict(Xa: np.ndarray, ya: np.ndarray, alpha: float, folds: list[np.ndarray]) -> np.ndarray:
    pred = np.empty_like(ya)
    for test in folds:
        train = np.setdiff1d(np.arange(len(ya)), test)
        pred[test] = ridge_predict(ridge_fit(Xa[train], ya[train], alpha), Xa[test])
    return pred


def _r2(y: np.ndarray, pred: np.ndarray) -> float:
    ss = float(((y - y.mean()) ** 2).sum())
    return float("nan") if ss == 0 else 1.0 - float(((y - pred) ** 2).sum()) / ss


def cv_ridge(X, y, alphas=ALPHAS, seed: int = SEED) -> dict:
    """Pick alpha by CV R^2. Returns alpha, cv_r2, cv_mae, scheme and the CV predictions."""
    Xa = np.asarray(X, dtype=float)
    ya = np.asarray(y, dtype=float)
    folds = _folds(len(ya), seed)
    best = None
    for a in alphas:
        pred = _cv_predict(Xa, ya, float(a), folds)
        r2 = _r2(ya, pred)
        if best is None or (np.isfinite(r2) and (not np.isfinite(best["cv_r2"]) or r2 > best["cv_r2"])):
            best = {"alpha": float(a), "cv_r2": r2, "cv_mae": float(np.abs(ya - pred).mean()), "pred": pred}
    best["scheme"] = "LOOCV" if len(ya) <= LOOCV_MAX_N else "5-fold"
    return best


def permutation_importance(X: pd.DataFrame, y, alpha: float, seed: int = SEED,
                           n_repeats: int = N_REPEATS) -> pd.Series:
    """Mean drop in CV R^2 when one column is shuffled (same folds, same alpha), sorted descending."""
    Xa = np.asarray(X, dtype=float)
    ya = np.asarray(y, dtype=float)
    folds = _folds(len(ya), seed)
    base = _r2(ya, _cv_predict(Xa, ya, alpha, folds))
    rng = np.random.default_rng(seed)
    imp = {}
    for j, c in enumerate(X.columns):
        drops = []
        for _ in range(n_repeats):
            Xp = Xa.copy()
            Xp[:, j] = rng.permutation(Xp[:, j])
            drops.append(base - _r2(ya, _cv_predict(Xp, ya, alpha, folds)))
        imp[c] = float(np.mean(drops))
    return pd.Series(imp, dtype=float).sort_values(ascending=False)


# ---------------------------------------------------------------- analysis

def _single(nightly: pd.DataFrame, target: str, feature: str, ridge: bool, seed: int) -> dict | None:
    """Single-predictor metric for one feature on the target's rated nights (own missingness handling)."""
    X, y, dropped = prepare(nightly, target, [feature])
    if feature not in X.columns or len(y) < MIN_SCREEN_N:
        return None
    if ridge:
        cv = cv_ridge(X[[feature]], y, ALPHAS, seed)
        return {"feature": feature, "cv_r2": cv["cv_r2"], "cv_mae": cv["cv_mae"]}
    ok = X[feature].notna() & y.notna()
    if ok.sum() < MIN_SCREEN_N:
        return None
    rho, p = stats.spearmanr(X.loc[ok, feature], y[ok])
    return {"feature": feature, "abs_rho": abs(float(rho)), "rho": float(rho), "p": float(p)}


def analyze(nightly: pd.DataFrame, target: str, predictors: list[str] | None = None,
            seed: int = SEED, n_repeats: int = N_REPEATS) -> dict:
    X, y, dropped = prepare(nightly, target, predictors)
    n = int(len(y))
    out: dict = {"target": target, "n": n, "n_predictors": int(X.shape[1]), "dropped": dropped,
                 "gate": GATE_EXPLORATORY if n < MIN_N else GATE_RIDGE}
    if n < MIN_SCREEN_N or X.shape[1] == 0:
        out["note"] = (f"too few rated nights for correlation (n < {MIN_SCREEN_N})" if n < MIN_SCREEN_N
                       else "no usable predictors")
        out["ratings"] = {d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d): float(v) for d, v in y.items()}
        out["nights_needed"] = max(0, MIN_N - n)
        return out
    screen = spearman_screen(X, y)
    out["spearman"] = screen.to_dict(orient="records")
    if n < MIN_N:
        out["nights_needed"] = MIN_N - n
        top = screen["feature"].iloc[0] if len(screen) else None
        ridge = False
    else:
        cv = cv_ridge(X, y, ALPHAS, seed)
        full = ridge_fit(X, y, cv["alpha"])
        coefs = pd.Series(full["coef"], index=X.columns)
        imp = permutation_importance(X, y, cv["alpha"], seed, n_repeats)
        out["ridge"] = {"alpha": cv["alpha"], "cv_r2": cv["cv_r2"], "cv_mae": cv["cv_mae"], "cv": cv["scheme"],
                        "seed": seed, "n_repeats": n_repeats}
        out["importance"] = [{"feature": f, "importance": float(v), "coef": float(coefs[f])} for f, v in imp.items()]
        top = imp.index[0] if len(imp) else None
        ridge = True
    comp = {"readiness": _single(nightly, target, COMPOSITE, ridge, seed),
            "top": _single(nightly, target, top, ridge, seed) if top else None,
            "metric": "cv_r2" if ridge else "abs_rho"}
    out["composite"] = comp
    return out


# ---------------------------------------------------------------- rendering

def _fmt(v, d=2) -> str:
    return "nan" if v is None or not np.isfinite(v) else f"{v:.{d}f}"


def _comp_line(comp: dict) -> str:
    r, t, m = comp["readiness"], comp["top"], comp["metric"]
    if m == "cv_r2":
        rs = f"readiness R2 {_fmt(r['cv_r2'])} MAE {_fmt(r['cv_mae'])}" if r else "readiness n/a"
        ts = f"top feature {t['feature']} R2 {_fmt(t['cv_r2'])} MAE {_fmt(t['cv_mae'])}" if t else "top n/a"
    else:
        rs = f"readiness |rho| {_fmt(r['abs_rho'])}" if r else "readiness n/a"
        ts = f"top feature {t['feature']} |rho| {_fmt(t['abs_rho'])}" if t else "top n/a"
    return f"  composite: {rs} vs {ts} (single-predictor)"


def render_compact(results: list[dict]) -> str:
    lines = ["Symptom model: associations of ratings with overnight metrics (not causal)"]
    for r in results:
        drop = f", {len(r['dropped'])} dropped" if r["dropped"] else ""
        head = f"{r['target']}: n={r['n']} rated, {r['n_predictors']} predictors{drop} | {r['gate']}"
        if r["n"] < MIN_N:
            head += f"; {r.get('nights_needed', 0)} more rated nights to reach {MIN_N}"
        lines.append(head)
        if "note" in r:
            vals = r.get("ratings") or {}
            raw = ("; ratings " + " ".join(f"{str(k)[5:]}:{v:g}" for k, v in vals.items())) if vals else ""
            lines.append(f"  {r['note']}{raw}")
            continue
        if "ridge" in r:
            rg = r["ridge"]
            lines.append(f"  ridge {rg['cv']} alpha={rg['alpha']:.3g}: CV R2 {_fmt(rg['cv_r2'])} "
                         f"MAE {_fmt(rg['cv_mae'])} (alpha tuned on same folds: optimistic)")
            for i, f in enumerate(r["importance"][:5], 1):
                sign = "+" if f["coef"] > 0 else "-"
                lines.append(f"  {i}. {f['feature']} imp {f['importance']:+.3f} coef {sign}")
        else:
            for i, f in enumerate(r["spearman"][:5], 1):
                lines.append(f"  {i}. {f['feature']} rho {f['rho']:+.2f} p {f['p']:.3f} q {f['q']:.2f}")
        lines.append(_comp_line(r["composite"]))
    return "\n".join(lines)


def _jsonable(o):
    if isinstance(o, dict):
        return {k: _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if not np.isfinite(o) else float(o)
    if isinstance(o, np.integer):
        return int(o)
    return o


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    fmt = ap.add_mutually_exclusive_group()
    fmt.add_argument("--compact", action="store_true", help="short text summary (default)")
    fmt.add_argument("--json", action="store_true", help="full JSON")
    ap.add_argument("--target", choices=["groggy", "energy", "both"], default="both")
    args = ap.parse_args(argv)

    from build_nightly import build
    nightly = build()
    targets = TARGETS if args.target == "both" else (args.target,)
    results = [analyze(nightly, t) for t in targets]
    if args.json:
        print(json.dumps(_jsonable(results), indent=1))
    else:
        print(render_compact(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
