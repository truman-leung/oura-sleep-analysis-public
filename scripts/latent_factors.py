"""Frozen latent factors and fixed domain composites for the MAD trial (Tier 1, descriptive).

    uv run python scripts/latent_factors.py --fit        # fit on pre-device nights and freeze (refuses overwrite)
    uv run python scripts/latent_factors.py --refit      # refit and overwrite the frozen file (reported)
    uv run python scripts/latent_factors.py [--json]     # loadings, stability, trial view, recent nights, symptom link

Principal-axis factoring with oblimin rotation on z-scored nightly metrics from pre-device nights that are not
excluded (see `fit_mask`). The number of factors comes from parallel analysis. Stability: Tucker congruence
against the full fit, from a split-half (odd/even nights) and from bootstrap refits; a factor counts as stable
when both are >= STABLE_CONGRUENCE. Every score (factors and domain composites) is oriented so that higher means
worse, in fit-set SD units. Scores go through the trial's covariate adjustment (time in bed, prior-day kcal,
weekend) against the clean pre-travel baseline, and through the treatment model once >= 14 steady nights exist.
The frozen file is derived from personal data: it lives under reports/ (gitignored). Design:
docs/superpowers/specs/2026-12-12-latent-factors-design.md.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from masks import _flag, clean_mask as night_clean_mask, json_sanitize, steady_mask  # noqa: E402
FROZEN_PATH = ROOT / "reports" / "factors" / "frozen.json"

# variable -> "worse" sign (+1 higher is worse, -1 lower is worse, 0 ambiguous; used only to orient factors)
VARIABLES = {
    "awake_min": 1, "late_wake_min": 1, "mid_wake_min": 1, "longest_wake_min": 1, "wake_bouts": 1,
    "brief_wakes_30s": 1, "restless_periods": 1, "rem_wake_transitions_per_hr": 1,   # continuity
    "lowest_hr": 1, "ln_rmssd": -1, "hrv_h2_minus_h1_ln": -1, "rem_hr_surge": 1,
    "rem_bout_surge_mean": 1, "hr_nadir_sleep_pct": 1,                                # autonomic / HR curve
    "longest_rem_min": -1, "mean_rem_bout_min": -1, "rem_bouts": 0, "rem_latency_min": 0, "rem_min": -1,
    "longest_deep_min": -1, "deep_first3h_min": -1, "deep_min": -1,                   # staging (Tier 2)
    "tst_min": -1, "average_breath": 0,
}
# fixed domain composites (approach C): mean of sign-aligned z within each domain
DOMAINS = {
    "frag": ["awake_min", "late_wake_min", "mid_wake_min", "wake_bouts", "brief_wakes_30s", "restless_periods"],
    "auto": ["lowest_hr", "ln_rmssd", "rem_hr_surge", "hrv_h2_minus_h1_ln"],
    "rem": ["longest_rem_min", "mean_rem_bout_min", "rem_wake_transitions_per_hr"],
    "deep": ["longest_deep_min", "deep_first3h_min"],
}
MAX_K = 6
PA_DRAWS = 200
N_BOOT = 50
STABLE_CONGRUENCE = 0.85
STEADY_ADJUSTED = 14
MIN_STEP_NIGHTS = 3
RECENT_FALLBACK = 5
MIN_RATED = 14
EXCLUDE_FLAGS = ("is_excluded", "is_temp_outlier", "is_apap_trial", "is_apap_rental_tail", "is_dise_window",
                 "is_travel", "is_post_travel_washout", "is_rest_mode")


def standardize(df: pd.DataFrame, mean: pd.Series | None = None, sd: pd.Series | None = None):
    mean = df.mean() if mean is None else mean
    sd = df.std(ddof=1) if sd is None else sd
    return (df - mean) / sd.replace(0, np.nan), mean, sd


def congruence(a: np.ndarray, b: np.ndarray) -> float:
    d = np.sqrt(np.sum(a * a) * np.sum(b * b))
    return float(np.sum(a * b) / d) if d > 0 else 0.0


def parallel_analysis(z: np.ndarray, draws: int = PA_DRAWS, seed: int = 0, q: float = 95) -> int:
    """Number of correlation eigenvalues above the q-th percentile of eigenvalues from random normal data."""
    n, p = z.shape
    obs = np.sort(np.linalg.eigvalsh(np.corrcoef(z, rowvar=False)))[::-1]
    rng = np.random.default_rng(seed)
    sims = np.array([np.sort(np.linalg.eigvalsh(np.corrcoef(rng.normal(size=(n, p)), rowvar=False)))[::-1]
                     for _ in range(draws)])
    thr = np.percentile(sims, q, axis=0)
    k = 0
    for o, t in zip(obs, thr):
        if o <= t:
            break
        k += 1
    return k


def _paf(z: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """Principal-axis loadings, oblimin-rotated; returns (loadings p x k, factor correlation k x k)."""
    from statsmodels.multivariate.factor import Factor
    from statsmodels.multivariate.factor_rotation import rotate_factors
    R = np.corrcoef(z, rowvar=False)
    A = Factor(corr=R, n_factor=k, method="pa", smc=True, nobs=len(z)).fit().loadings
    if k == 1:
        return A, np.eye(1)
    L, T = rotate_factors(A, "oblimin", 0, "oblique")
    return L, T.T @ T


def _orient(L: np.ndarray, signs: np.ndarray) -> np.ndarray:
    """Sign vector that makes each factor's sign-weighted loading sum non-negative (higher = worse)."""
    s = np.sign(signs @ L)
    s[s == 0] = np.sign(L.sum(axis=0))[s == 0]
    s[s == 0] = 1
    return s


def _match(ref: np.ndarray, other: np.ndarray) -> list[float]:
    """|Tucker congruence| of each reference factor with its Hungarian-matched counterpart."""
    k = ref.shape[1]
    C = np.array([[abs(congruence(ref[:, i], other[:, j])) for j in range(other.shape[1])] for i in range(k)])
    r, c = linear_sum_assignment(-C)
    out = [0.0] * k
    for i, j in zip(r, c):
        out[i] = float(C[i, j])
    return out


def _name(L: np.ndarray, variables: list[str], j: int, top: int = 3) -> str:
    order = np.argsort(-np.abs(L[:, j]))[:top]
    return " ".join(f"{variables[i]}{'+' if L[i, j] > 0 else '-'}" for i in order)


def fit_factors(fit_df: pd.DataFrame, signs: dict[str, int] = VARIABLES, domains: dict = DOMAINS,
                k: int | None = None, n_boot: int = N_BOOT, seed: int = 0) -> dict:
    variables = [v for v in signs if v in fit_df.columns]
    Z, mean, sd = standardize(fit_df[variables].astype(float))
    zc = Z.dropna()
    z = zc.to_numpy()
    if k is None:
        k = max(1, min(MAX_K, parallel_analysis(z, seed=seed)))
    L, phi = _paf(z, k)
    sv = np.array([signs[v] for v in variables], dtype=float)
    o = _orient(L, sv)
    L, phi = L * o, phi * np.outer(o, o)
    R = np.corrcoef(z, rowvar=False)
    W = np.linalg.solve(R, L @ phi)                       # regression (Thurstone) weights, oblique
    raw = z @ W
    score_mean, score_sd = raw.mean(axis=0), raw.std(axis=0)
    # stability
    halves = [_paf(z[0::2], k)[0], _paf(z[1::2], k)[0]]
    split = [min(a, b) for a, b in zip(_match(L, halves[0]), _match(L, halves[1]))]
    rng = np.random.default_rng(seed)
    boots = []
    for _ in range(n_boot):
        try:
            boots.append(_match(L, _paf(z[rng.integers(0, len(z), len(z))], k)[0]))
        except Exception:  # a degenerate resample: skip it
            continue
    bmed = list(np.median(np.array(boots), axis=0)) if boots else [0.0] * k
    stable = [bool(s >= STABLE_CONGRUENCE and b >= STABLE_CONGRUENCE) for s, b in zip(split, bmed)]
    return dict(
        created_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        n_fit=int(len(zc)), fit_from=zc.index.min().strftime("%Y-%m-%d"), fit_through=zc.index.max().strftime("%Y-%m-%d"),
        variables=variables, signs=[int(signs[v]) for v in variables],
        mean=[float(mean[v]) for v in variables], sd=[float(sd[v]) for v in variables],
        k=int(k), loadings=L.tolist(), phi=phi.tolist(), weights=W.tolist(),
        score_mean=score_mean.tolist(), score_sd=score_sd.tolist(),
        names=[_name(L, variables, j) for j in range(k)],
        congruence=dict(split_half=[round(x, 3) for x in split], bootstrap_median=[round(float(x), 3) for x in bmed],
                        n_boot=len(boots)),
        stable=stable,
        domains={d: [v for v in vs if v in variables] for d, vs in domains.items()},
    )


def score(n: pd.DataFrame, frozen: dict) -> pd.DataFrame:
    """Factor scores (F1..Fk) and domain composites (dom_<name>) per night; higher = worse, fit-set SD units.
    A missing variable is set to its fit mean (z = 0) and counted in n_missing."""
    variables = frozen["variables"]
    X = n.reindex(columns=variables).astype(float)
    Z = (X - pd.Series(frozen["mean"], index=variables)) / pd.Series(frozen["sd"], index=variables)
    miss = Z.isna().sum(axis=1)
    raw = Z.fillna(0.0).to_numpy() @ np.array(frozen["weights"])
    F = (raw - np.array(frozen["score_mean"])) / np.array(frozen["score_sd"])
    out = pd.DataFrame(F, index=n.index, columns=[f"F{j + 1}" for j in range(frozen["k"])])
    sign = pd.Series(frozen["signs"], index=variables).replace(0, 1)
    for d, vs in frozen["domains"].items():
        out[f"dom_{d}"] = (Z[vs] * sign[vs]).mean(axis=1)
    out["n_missing"] = miss.astype(int)
    out.loc[miss == len(variables)] = np.nan
    return out


def freeze(payload: dict, path: Path = FROZEN_PATH, refit: bool = False) -> Path:
    path = Path(path)
    if path.exists() and not refit:
        raise FileExistsError(f"{path} exists; pass refit=True (--refit) to overwrite")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1))
    return path


def load_frozen(path: Path = FROZEN_PATH) -> dict | None:
    path = Path(path)
    return json.loads(path.read_text()) if path.exists() else None


def fit_mask(n: pd.DataFrame, trial_start: pd.Timestamp) -> pd.Series:
    bad = pd.Series(False, index=n.index)
    for c in EXCLUDE_FLAGS:
        bad |= _flag(n, c)
    dev = n["mad_mm"].notna() if "mad_mm" in n else pd.Series(False, index=n.index)
    return (n.index < trial_start) & ~bad & ~dev


def _power(steady: int) -> str:
    return "anecdotal" if steady < 7 else "preliminary" if steady < STEADY_ADJUSTED else "adjusted"


def trial_view(n: pd.DataFrame, scores: pd.DataFrame, clean_mask: pd.Series,
               confirm_start: pd.Timestamp | None = None) -> dict:
    """Median covariate-adjusted z of each score on the current MAD step (same pool rule as the uars
    scorecard), the steady-state count, and the treatment model once >= 14 steady nights exist. With
    `confirm_start` the power label and the model use only the primary-test nights (trial_power.confirmatory_sets)."""
    from mad_trial import adjusted_deviation, treatment_model
    if "mad_mm" not in n or not n["mad_mm"].notna().any():
        return {"skip": "no device nights yet"}
    n = n.sort_index()
    d = n.drop(columns=[c for c in scores if c in n]).join(scores)
    exp = d[d.mad_mm.notna()]
    mm = float(exp.mad_mm.iloc[-1])
    cur = exp[exp.mad_mm == mm]
    steady = cur[steady_mask(cur)]
    n_steady, primary = len(steady), None
    pool, basis = cur[~_flag(cur, "is_step_confounded")], f"{mm:g} mm"
    if len(pool) < MIN_STEP_NIGHTS:
        pool, basis = exp[~_flag(exp, "is_step_confounded")].tail(RECENT_FALLBACK), "recent exposed"
    ref = d[clean_mask.reindex(d.index, fill_value=False).astype(bool)]
    cols = [c for c in scores.columns if c != "n_missing"]
    if confirm_start is not None:
        from trial_power import CONFIRM_NIGHTS, confirmatory_sets
        steady = confirmatory_sets(d, confirm_start)["primary"]
        primary = dict(n=len(steady), target=CONFIRM_NIGHTS)
    out = dict(mm=mm, basis=basis, n=int(len(pool)), steady=n_steady, power=_power(len(steady)), scores={})
    if primary:
        out["primary"] = primary
    for c in cols:
        if ref[c].notna().sum() < 10 or pool[c].isna().all():
            continue
        a = adjusted_deviation(ref, pool, c)
        out["scores"][c] = dict(adj_delta=round(float(a.adj_delta.median()), 2), adj_z=round(float(a.adj_z.median()), 2),
                                last=round(float(a.adj_z.iloc[-1]), 2))
    if len(steady) >= STEADY_ADJUSTED:
        out["treatment"] = {}
        for c in out["scores"]:
            b, lo, hi, p, nn = treatment_model(ref, steady, c)
            out["treatment"][c] = dict(effect=round(float(b), 2), ci=[round(float(lo), 2), round(float(hi), 2)],
                                       p=round(float(p), 4), n=int(nn))
    return out


def latent_line(v: dict) -> str:
    if not isinstance(v, dict):
        return ""
    if "error" in v:
        return f"latent: ERROR {v['error']}"
    if v.get("skip"):
        return f"latent: {v['skip']}"
    st = v.get("stable") or []
    fz = []
    for c, s in v["scores"].items():
        if not c.startswith("F"):
            continue
        j = int(c[1:]) - 1
        flag = "?" if j < len(st) and not st[j] else ""
        fz.append(f"{c}{flag} {s['adj_z']:+.1f}")
    dz = [f"{c[4:]} {s['adj_z']:+.1f}" for c, s in v["scores"].items() if c.startswith("dom_")]
    p = v.get("primary")
    test = f"main test {p['n']}/{p['target']}, " if p else ""
    line = (f"latent ({v['basis']}, n={v['n']}, {test}steady {v['steady']}, {v['power']}) adj z, + = worse: "
            + ", ".join(fz) + "; dom " + ", ".join(dz))
    if st and not all(st):
        line += " (? = unstable factor; read the domains)"
    return line


def _symptoms(n: pd.DataFrame, scores: pd.DataFrame) -> dict:
    from scipy.stats import spearmanr
    out = {}
    d = n.drop(columns=[c for c in scores if c in n]).join(scores)
    for r in ("groggy", "energy"):
        if r not in d:
            continue
        sub = d[d[r].notna()]
        if len(sub) < MIN_RATED:
            out[r] = {"skip": f"{len(sub)} rated days (< {MIN_RATED})"}
            continue
        out[r] = {c: dict(zip(("rho", "p"), [round(float(x), 3) for x in spearmanr(sub[c], sub[r], nan_policy="omit")]))
                  for c in scores.columns if c != "n_missing"}
    return out


def report(n: pd.DataFrame, frozen: dict, clean_mask: pd.Series, recent: int = 10) -> dict:
    from trial_power import confirm_start
    s = score(n, frozen)
    v = trial_view(n, s, clean_mask, confirm_start())
    if isinstance(v, dict) and not v.get("skip"):
        v.update(stable=frozen["stable"], names=frozen["names"])
    return dict(frozen=dict(k=frozen["k"], n_fit=frozen["n_fit"], fit_from=frozen["fit_from"],
                            fit_through=frozen["fit_through"], created_utc=frozen["created_utc"],
                            names=frozen["names"], stable=frozen["stable"], congruence=frozen["congruence"]),
                trial=v, recent=s.tail(recent).round(2).reset_index().astype({"day": str}).to_dict("records"),
                symptoms=_symptoms(n, s))


def format_text(r: dict, frozen: dict) -> str:
    f = r["frozen"]
    L = [f"Latent factors: k={f['k']} fit on {f['n_fit']} pre-device nights {f['fit_from']}..{f['fit_through']} "
         f"(frozen {f['created_utc'][:10]})"]
    for j, nm in enumerate(f["names"]):
        L.append(f"  F{j + 1} [{'stable' if f['stable'][j] else 'UNSTABLE'}; split {f['congruence']['split_half'][j]}, "
                 f"boot {f['congruence']['bootstrap_median'][j]}]: {nm}")
    Ld = pd.DataFrame(frozen["loadings"], index=frozen["variables"], columns=[f"F{j + 1}" for j in range(f["k"])])
    L.append("\nLoadings (|>=0.30| shown):")
    L.append(Ld.round(2).astype(object).where(Ld.abs() >= 0.30, "").to_string())
    L.append("\nDomains: " + "; ".join(f"{d}: {', '.join(vs)}" for d, vs in frozen["domains"].items()))
    L.append("\n" + latent_line(r["trial"]))
    if isinstance(r["trial"], dict) and r["trial"].get("treatment"):
        L.append("treatment model (steady nights, HAC): " + "; ".join(
            f"{c} {t['effect']:+.2f} [{t['ci'][0]:+.2f}, {t['ci'][1]:+.2f}]" for c, t in r["trial"]["treatment"].items()))
    L.append("\nRecent nights (scores, + = worse):")
    L.append(pd.DataFrame(r["recent"]).set_index("day").to_string())
    for k, v in r["symptoms"].items():
        L.append(f"\nsymptom link {k}: " + (v["skip"] if "skip" in v else
                                           ", ".join(f"{c} rho {x['rho']:+.2f}" for c, x in v.items())))
    L.append("\nDescriptive (Tier 1). Factor names are top-loading labels, not constructs; no efficacy claim.")
    return "\n".join(L)


def _clean_mask(n: pd.DataFrame) -> pd.Series:
    from subject import window
    return night_clean_mask(n, window("clean_pretravel_nasal"))


def checkin_section(nightly: pd.DataFrame | None = None) -> dict:
    """Entry point for checkin.py: the latent trial view from the frozen file, or a skip. `nightly`: an already
    built table, so the check-in does not build it twice."""
    frozen = load_frozen()
    if frozen is None:
        return {"skip": "not fitted (run scripts/latent_factors.py --fit)"}
    from trial_power import confirm_start
    if nightly is None:
        from build_nightly import build
        nightly = build()
    n = nightly
    v = trial_view(n, score(n, frozen), _clean_mask(n), confirm_start())
    if isinstance(v, dict) and not v.get("skip"):
        v.update(stable=frozen["stable"], names=frozen["names"])
    return v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fit", action="store_true", help="fit on pre-device nights and freeze (refuses overwrite)")
    ap.add_argument("--refit", action="store_true", help="refit and overwrite the frozen file")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    from build_nightly import build
    from subject import date
    n = build().sort_index()
    if a.fit or a.refit:
        fit = fit_factors(n[fit_mask(n, date("trial_start"))])
        old = load_frozen()
        p = freeze(fit, refit=a.refit)
        print(f"froze k={fit['k']} on {fit['n_fit']} nights -> {p.relative_to(ROOT)}"
              + (f" (replaced fit from {old['created_utc'][:10]})" if old and a.refit else ""))
    frozen = load_frozen()
    if frozen is None:
        print("latent: not fitted (run with --fit)")
        return 1
    r = report(n, frozen, _clean_mask(n))
    print(json.dumps(json_sanitize(r), indent=1, default=str, allow_nan=False) if a.json else format_text(r, frozen))
    from agent_board import post_safe
    import os
    post_safe("report", f"latent_factors: k={frozen['k']} frozen {frozen['created_utc'][:10]}; "
              + latent_line(r["trial"]), agent=os.environ.get("AGENT_NAME") or "latent_factors",
              ref="scripts/latent_factors.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
