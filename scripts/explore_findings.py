"""Exploratory longitudinal screen of the Oura data (sleep-phenotype-clinician references/analysis-protocol.md: Domains 2-4, §5).

    uv run python scripts/explore_findings.py

Everything here is exploratory and observational. Clean nights exclude APAP, DISE, travel,
post-travel washout, MAD adaptation and rest mode (build_nightly.is_excluded) plus the APAP
rental tail and MAD nights. Tag and covariate effects are tested on regime-detrended residuals
(metric - regime median) with Benjamini-Hochberg FDR across every test in a section.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_nightly import WINDOWS, build  # noqa: E402
from load_cache import load  # noqa: E402
from subject import CFG  # noqa: E402

pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 30)
RNG = np.random.default_rng(7)

METRICS = [("ln_rmssd", "ln HRV"), ("average_hrv", "HRV ms"), ("lowest_hr", "lowest HR"),
           ("awake_min", "awake min"), ("efficiency", "efficiency"), ("tst_min", "TST min"),
           ("deep_min", "deep min"), ("rem_min", "REM min"), ("late_wake_min", "late wake"),
           ("rem_hr_surge", "REM HR surge")]
REGIMES = ["early_oura", "untreated_pre_cpap", "apap_trial", "nasal_spray", "clean_pretravel_nasal"]
# label: matcher on custom_name or tag_type_code. The subject's own list is config `explore_tags`.
TAGS = CFG.get("explore_tags") or {
    "alcohol": r"^tag_sleep_alcohol$|^alcohol$", "magnesium": r"^tag_generic_magnesium$",
    "hot shower/bath": r"^tag_generic_hot_shower$|^tag_sleep_late_hotbath$",
}


def boot_ci(x, f=np.median, n=2000):
    x = np.asarray(pd.Series(x).dropna())
    if len(x) < 3:
        return (np.nan, np.nan)
    b = [f(RNG.choice(x, len(x))) for _ in range(n)]
    return tuple(np.percentile(b, [2.5, 97.5]))


def hedges_g(a, b):
    a, b = pd.Series(a).dropna(), pd.Series(b).dropna()
    if len(a) < 2 or len(b) < 2:
        return np.nan
    sp = np.sqrt(((len(a) - 1) * a.var() + (len(b) - 1) * b.var()) / (len(a) + len(b) - 2))
    if not sp > 0:
        return np.nan
    j = 1 - 3 / (4 * (len(a) + len(b)) - 9)
    return j * (a.mean() - b.mean()) / sp


def mwu_p(a, b) -> float:
    """Two-sided Mann-Whitney p; NaN when a side has no values."""
    a, b = pd.Series(a).dropna(), pd.Series(b).dropna()
    return stats.mannwhitneyu(a, b).pvalue if len(a) and len(b) else np.nan


def tag_days() -> pd.DataFrame:
    """Behaviour/supplement tags → the Oura day they precede. Logged 05:00 or later on day t →
    Oura day t+1 (oura-biometric-validator references/data-access-and-preprocessing.md, rule 4); logged 00:00-04:59 → still that night, Oura day t."""
    t = load("enhanced_tag")
    if t.empty:
        return pd.DataFrame(False, index=pd.DatetimeIndex([]), columns=list(TAGS))
    t = t.reindex(columns=["custom_name", "tag_type_code", "start_day", "start_time"]).dropna(subset=["start_day"])
    key = t.custom_name.fillna(t.tag_type_code).fillna("").astype(str).str.strip().str.lower()
    hour = pd.to_datetime(t.start_time.astype("string").str.slice(0, 19)).dt.hour
    day = pd.to_datetime(t.start_day) + pd.to_timedelta(np.where(hour >= 5, 1, 0), unit="D")
    out = {}
    for lab, pat in TAGS.items():
        out[lab] = pd.Series(True, index=pd.DatetimeIndex(day[key.str.match(pat)]).unique())
    return pd.DataFrame(out).fillna(False)


def bh_table(rows, cols, pcol="p"):
    df = pd.DataFrame(rows, columns=cols)
    ok = df[pcol].notna()
    df["q"] = np.nan
    if ok.any():
        df.loc[ok, "q"] = multipletests(df.loc[ok, pcol], method="fdr_bh")[1]
    return df


def main() -> None:
    n = build()
    clean = n[~n.is_excluded & ~n.is_apap_rental_tail & n.mad_mm.isna()].copy()
    print(f"# Exploratory screen  nights {len(n)} ({n.index.min().date()} → {n.index.max().date()}), "
          f"clean non-APAP nights {len(clean[clean.regime != 'apap_trial'])}")

    # ---------- A. Regime overview ----------
    print("\n## A. Regime medians [bootstrap 95% CI]")
    reg = n[~n.is_dise_window & ~n.is_travel & ~n.is_post_travel_washout & ~n.is_rest_mode & n.mad_mm.isna()
            & ~n.is_apap_rental_tail]
    rows = []
    for r in REGIMES:
        g = reg[reg.regime == r]
        row = [r, len(g)]
        for col, _ in METRICS[1:]:
            lo, hi = boot_ci(g[col])
            row.append(f"{g[col].median():.1f} [{lo:.1f}, {hi:.1f}]")
        rows.append(row)
    print(pd.DataFrame(rows, columns=["regime", "n"] + [lab for _, lab in METRICS[1:]]).to_string(index=False))

    print("\n### Untreated vs all clean nasal-spray nights, Mann-Whitney + BH")
    un = reg[reg.regime == "untreated_pre_cpap"]
    ns = reg[reg.regime.isin(["nasal_spray", "clean_pretravel_nasal"]) & (reg.index > WINDOWS["apap_rental_tail"][1])
             & (reg.index < WINDOWS["travel"][0])]
    rows = []
    for col, lab in METRICS:
        a, b = un[col].dropna(), ns[col].dropna()
        p = mwu_p(b, a)
        rows.append([lab, len(a), round(a.median(), 1), len(b), round(b.median(), 1), round(hedges_g(b, a), 2), p])
    print(bh_table(rows, ["metric", "n untreated", "median", "n nasal", "median", "g (nasal−untreated)", "p"]).round(3).to_string(index=False))

    # ---------- B. Trend within the nasal-spray era ----------
    print("\n## B. Theil-Sen trend within clean nasal-spray nights (per 30 days)")
    for col, lab in METRICS[1:]:
        y = ns[col].dropna()
        if len(y) < 3:
            continue
        x = (y.index - y.index[0]).days.values
        s = stats.theilslopes(y.values, x)
        tau = stats.kendalltau(x, y.values)
        print(f"  {lab:<13} {s.slope * 30:+.2f}/30d (95% CI {s.low_slope * 30:+.2f}..{s.high_slope * 30:+.2f}), "
              f"Kendall tau {tau.statistic:+.2f} p={tau.pvalue:.3f}, n={len(y)}")

    # ---------- residuals ----------
    base = clean[clean.regime.isin(["early_oura", "untreated_pre_cpap", "nasal_spray", "clean_pretravel_nasal"])].copy()
    base["era"] = base.regime.replace({"clean_pretravel_nasal": "nasal_spray"})
    resid = base[[c for c, _ in METRICS]] - base.groupby("era")[[c for c, _ in METRICS]].transform("median")
    print(f"\nResidual analyses use n={len(base)} clean nights across 3 eras (early Oura, untreated, nasal spray).")

    # ---------- C. Tags ----------
    print("\n## C. Tag associations on regime-detrended residuals (tagged − untagged), BH across all tag × metric tests")
    td = tag_days().reindex(base.index).fillna(False).astype(bool)
    rows = []
    for tag in TAGS:
        k = int(td[tag].sum())
        if k < 5 or k > len(td) - 5:
            continue
        for col, lab in METRICS:
            if col == "average_hrv":
                continue
            a, b = resid.loc[td[tag], col].dropna(), resid.loc[~td[tag], col].dropna()
            p = mwu_p(a, b)
            rows.append([tag, k, lab, round(a.median() - b.median(), 2), round(hedges_g(a, b), 2), p])
    tt = bh_table(rows, ["tag", "n tagged", "metric", "Δ median resid", "g", "p"])
    print(tt[tt.q < 0.10].round(3).to_string(index=False) if (tt.q < 0.10).any() else "  none at q < 0.10")
    print("  strongest unadjusted (exploratory):")
    print(tt.sort_values("p").head(8).round(3).to_string(index=False))
    for tag in TAGS:
        print(f"  {tag}: {int(td[tag].sum())} tagged clean nights")

    # ---------- D. Covariates ----------
    print("\n## D. Covariates vs residuals: Spearman rho [bootstrap 95% CI], BH across section")
    cov = pd.DataFrame({
        "prior-day active kcal": base.active_cal_tminus1,
        "bedtime (h from midnight)": base.bedtime_h,
        "weekend": base.is_weekend.astype(float),
        "temp deviation": base.temp_dev,
    })
    rows = []
    for cname, x in cov.items():
        for col, lab in METRICS:
            if col == "average_hrv":
                continue
            d = pd.concat([x, resid[col]], axis=1).dropna()
            if len(d) < 3 or d.iloc[:, 0].nunique() < 2 or d.iloc[:, 1].nunique() < 2:
                continue
            r = stats.spearmanr(d.iloc[:, 0], d.iloc[:, 1])
            bs = [stats.spearmanr(*d.sample(len(d), replace=True, random_state=int(i)).T.values).statistic for i in range(400)]
            rows.append([cname, lab, len(d), round(r.statistic, 2), f"[{np.nanpercentile(bs, 2.5):+.2f}, {np.nanpercentile(bs, 97.5):+.2f}]", r.pvalue])
    ct = bh_table(rows, ["covariate", "metric", "n", "rho", "95% CI", "p"])
    print(ct[ct.q < 0.05].round(4).to_string(index=False))

    # ---------- E. HRV paradox / coupling ----------
    print("\n## E. Within-night coupling on residuals (and first differences)")
    for a, b in [("ln_rmssd", "lowest_hr"), ("ln_rmssd", "awake_min"), ("ln_rmssd", "late_wake_min"),
                 ("ln_rmssd", "rem_hr_surge"), ("lowest_hr", "awake_min"), ("deep_min", "awake_min"),
                 ("late_wake_min", "rem_min")]:
        d = resid[[a, b]].dropna()
        r = stats.spearmanr(d[a], d[b])
        dd = base[[a, b]].diff().dropna()
        r2 = stats.spearmanr(dd[a], dd[b])
        print(f"  {a} ~ {b}: rho {r.statistic:+.2f} (p={r.pvalue:.1e}, n={len(d)}); first-diff rho {r2.statistic:+.2f}")
    print("  lag-1 ACF of residuals: " + ", ".join(f"{lab} {resid[c].autocorr(1):+.2f}" for c, lab in METRICS if c != "average_hrv"))

    # ---------- F. Timing regularity ----------
    print("\n## F. Sleep timing (clean nasal-spray nights)")
    w = ns.copy()
    print(f"  bedtime median {w.bedtime_h.median():+.2f} h, SD {w.bedtime_h.std():.2f} h; wake median {w.waketime_h.median():.2f} h, SD {w.waketime_h.std():.2f} h")
    sj = w[w.is_weekend].midpoint_h.mean() - w[~w.is_weekend].midpoint_h.mean()
    print(f"  social jetlag (weekend − weekday midpoint): {sj * 60:+.0f} min")
    for col in ["awake_min", "efficiency", "tst_min", "ln_rmssd"]:
        late = w[w.bedtime_h >= 1.5][col]
        early = w[w.bedtime_h < 0.5][col]
        print(f"  {col}: bedtime ≥ 01:30 median {late.median():.2f} (n={late.notna().sum()}) vs < 00:30 {early.median():.2f} (n={early.notna().sum()}); "
              f"MWU p={mwu_p(late, early):.3f}")


if __name__ == "__main__":
    main()
