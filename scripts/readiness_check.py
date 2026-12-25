"""Readiness score as a rough energy proxy: how it compares across regimes, and what drives it night to night.

Oura's readiness score (0-100, Tier 3) is built by Oura from overnight and recent-day signals (contributors:
HRV balance, resting HR, body temperature, previous night, sleep balance, sleep regularity, recovery index,
previous-day activity, activity balance). So its links with HRV, lowest HR and sleep are partly by construction.

1. Regime comparison (regime_compare.compare): readiness and its contributors vs each baseline's prediction
   given time in bed, prior-day kcal and weekend.
2. Drivers: on the stage_check reference nights (non-excluded, non-device, config stage_ref_start -> stage_ref_end), Spearman rho
   of readiness with each overnight metric (BH-FDR across metrics), and a standardized multivariable OLS (HAC)
   to see whether deep-bout length adds anything once HRV, lowest HR, TST and awake time are in.
3. Night list for the trip, the return and the MAD nights.

Usage: uv run python scripts/readiness_check.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats
from statsmodels.stats.multitest import multipletests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import regime_compare as R  # noqa: E402
from build_nightly import build  # noqa: E402
from load_cache import load  # noqa: E402

CONTRIB = ["hrv_balance", "resting_heart_rate", "body_temperature", "previous_night", "sleep_balance",
           "sleep_regularity", "recovery_index", "previous_day_activity", "activity_balance"]
DRIVERS = [("average_hrv", "HRV"), ("lowest_hr", "Lowest HR"), ("temp_dev", "Temp deviation"),
           ("tst_min", "Total sleep"), ("awake_min", "Awake"), ("efficiency", "Efficiency"),
           ("late_wake_min", "Late wake"), ("longest_deep_min", "Longest deep bout"),
           ("deep_first3h_min", "Deep first 3 h"), ("deep_min", "Deep total"), ("rem_min", "REM total"),
           ("rem_last3h_min", "REM last 3 h"), ("rem_hr_surge", "REM HR surge"),
           ("active_cal_tminus1", "Prior-day active kcal")]
MODEL = ["average_hrv", "lowest_hr", "tst_min", "awake_min", "longest_deep_min", "rem_hr_surge", "temp_dev"]
from subject import CFG  # noqa: E402
REF = (CFG["dates"]["stage_ref_start"], CFG["dates"]["stage_ref_end"])
MIN_RATED = 14  # rated days needed before testing ratings against readiness and overnight metrics
RATING_LINKS = [("readiness_score", "Readiness"), ("tst_min", "Total sleep"), ("lowest_hr", "Lowest HR"),
                ("awake_min", "Awake"), ("late_wake_min", "Late wake"), ("longest_deep_min", "Longest deep bout"),
                ("rem_hr_surge", "REM HR surge"), ("average_hrv", "HRV")]


def with_contributors(n: pd.DataFrame) -> pd.DataFrame:
    r = load("daily_readiness")
    if r.empty or "contributors" not in r:
        return n.assign(**{f"rd_{c}": np.nan for c in CONTRIB})
    r = r.assign(day=pd.to_datetime(r.day)).drop_duplicates("day", keep="last").set_index("day")
    c = pd.DataFrame(list(r.contributors.apply(lambda d: d if isinstance(d, dict) else {})), index=r.index)
    c = c.reindex(columns=CONTRIB).add_prefix("rd_")
    return n.join(c)


def reference(n: pd.DataFrame) -> pd.DataFrame:
    r = n.loc[REF[0]:REF[1]]
    return r[~r.is_excluded & r.mad_mm.isna() & r.readiness_score.notna()]


def drivers(ref: pd.DataFrame, cols=DRIVERS) -> pd.DataFrame:
    rows = []
    for c, lab in cols:
        if c not in ref:
            continue
        d = ref[["readiness_score", c]].dropna()
        if len(d) < 10 or d.nunique().min() < 2:          # a constant metric has no rank correlation
            continue
        rho, p = stats.spearmanr(d.readiness_score, d[c])
        rows.append({"metric": lab, "n": len(d), "rho": rho, "p": p})
    if not rows:
        return pd.DataFrame(columns=["metric", "n", "rho", "p", "q_bh"])
    out = pd.DataFrame(rows)
    out["q_bh"] = multipletests(out.p, method="fdr_bh")[1]
    return out.sort_values("rho", key=np.abs, ascending=False)


def standardized_model(ref: pd.DataFrame, cols=MODEL):
    d = ref[["readiness_score", *cols]].dropna()
    use = [c for c in cols if d[c].std() > 0]                  # a constant metric has no standardized slope
    if len(d) < len(use) + 3 or not use or not d.readiness_score.std() > 0:
        return pd.DataFrame(np.nan, index=list(cols), columns=["beta_sd", "lo", "hi", "p"]), len(d), np.nan
    d = d[["readiness_score", *use]]
    z = (d - d.mean()) / d.std()
    m = sm.OLS(z.readiness_score, sm.add_constant(z[use])).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
    ci = m.conf_int()
    return pd.DataFrame({"beta_sd": m.params[use], "lo": ci.loc[use, 0], "hi": ci.loc[use, 1],
                         "p": m.pvalues[use]}).reindex(list(cols)), len(d), m.rsquared


def rating_links(n: pd.DataFrame, rating: str, links=RATING_LINKS, min_n: int = MIN_RATED) -> pd.DataFrame | None:
    """Spearman of a subjective rating with readiness and overnight metrics (BH-FDR), or None below min_n."""
    d = n[n[rating].notna()]
    if len(d) < min_n:
        return None
    rows = []
    for c, lab in links:
        x = d[[rating, c]].dropna()
        if len(x) >= min_n and x.nunique().min() > 1:
            rho, p = stats.spearmanr(x[rating], x[c])
            rows.append({"metric": lab, "n": len(x), "rho": rho, "p": p})
    if not rows:
        return None
    out = pd.DataFrame(rows)
    out["q_bh"] = multipletests(out.p, method="fdr_bh")[1]
    return out


def main() -> None:
    n = with_contributors(build())
    print("# Readiness check (Tier 3)\n")
    metrics = [("readiness_score", "Readiness score")] + [(f"rd_{c}", c.replace("_", " ")) for c in CONTRIB]
    grps = R.groups(n)
    print("## 1. Raw medians\n")
    print(R.md(R.raw_grid(R.compare(grps["Untreated"], grps, metrics))))
    for key in ("untreated", "clean"):
        ref = grps[R.REFS[key]]
        print(f"\n## 1. Adjusted vs {key}: median Δ (z) [nights above]\n")
        print(R.md(R.wide(R.compare(ref, grps, metrics))))

    ref = reference(n)
    print(f"\n## 2. What tracks readiness (reference nights {REF[0]} → {REF[1]}, n={len(ref)})\n")
    dr = drivers(ref).round({"rho": 2, "p": 4, "q_bh": 4})
    print(R.md(dr.set_index("metric")))
    coef, nn, r2 = standardized_model(ref)
    print(f"\nStandardized OLS (HAC 3 lags), n={nn}, R² = {r2:.2f}; β in SD of readiness per SD of metric\n")
    print(R.md(coef.round(3)))

    print("\n## 4. Subjective ratings vs readiness and overnight metrics\n")
    for rating, lab in [("groggy", "Groggy (1 = clear, 5 = very groggy)"), ("energy", "Energy (1 = drained, 5 = high)")]:
        out = rating_links(n, rating)
        k = int(n[rating].notna().sum())
        if out is None:
            print(f"{lab}: {k} rated days; needs {MIN_RATED} before testing")
        else:
            print(f"{lab}: n={k}, descriptive (includes jet-lag and adaptation days)\n")
            print(R.md(out.round({"rho": 2, "p": 4, "q_bh": 4}).set_index("metric")))
    print("\n## 3. Nights\n")
    cols = ["readiness_score", "rd_hrv_balance", "rd_resting_heart_rate", "rd_previous_night", "rd_sleep_balance",
            "rd_recovery_index", "mad_mm", "longest_deep_min", "average_hrv", "lowest_hr", "groggy", "energy"]
    print(R.md(n.loc[CFG["windows"]["travel"][0]:, cols].rename(index=lambda d: d.strftime("%m-%d"))))


if __name__ == "__main__":
    main()
