"""MAD n-of-1 evaluation per sleep-phenotype-clinician references/analysis-protocol.md (Domain 1, §5, §6).

    uv run python scripts/mad_trial.py [--legacy-mapping]

--legacy-mapping shifts MAD tags +1 day (a superseded mapping) as a sensitivity check.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_nightly import STEP_EXCLUDE_FLAGS, WINDOWS, build  # noqa: E402

pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 40)

METRICS = [  # (column, label, higher_is_better)
    ("average_hrv", "HRV (ms)", True), ("ln_rmssd", "ln RMSSD", True),
    ("lowest_hr", "Lowest HR (bpm)", False), ("hr_nadir_pct", "HR nadir (% into sleep)", False),
    ("hr_nadir_bpm", "HR nadir, 5-min bins (bpm)", False),
    ("hr_nadir_after_onset_min", "HR nadir after sleep onset (min)", False),
    ("hr_nadir_sleep_pct", "HR nadir (% of onset→final sleep)", False),
    ("awake_min", "Awake (min)", False), ("efficiency", "Efficiency (%)", True),
    ("late_wake_min", "Late-night wake (min, last 3 h)", False),
    ("mid_wake_min", "Mid-night wake (min, before last 3 h)", False),
    ("longest_wake_min", "Longest wake after onset (min)", False), ("wake_bouts", "Wake bouts", False),
    ("brief_wakes_30s", "Brief wakes ≤1 min, 30-s staging (exploratory)", False),
    ("hrv_h2_minus_h1_ln", "HRV 2nd − 1st half (ln RMSSD)", True),
    ("hrv_rem_ms", "HRV in REM (ms, Tier 2)", True),
    ("rem_wake_transitions_per_hr", "REM→wake transitions per REM h (Tier 2)", False),
    ("rem_hr_surge", "REM HR surge (bpm, p90 REM − NREM median)", False),
    ("rem_bout_surge_mean", "REM bout surge, mean (bpm, peak − NREM median)", False),
    ("rem_bout_surge_max", "REM bout surge, max (bpm)", False),
    ("rem_bout_surge_last", "REM bout surge, last bout (bpm)", False),
    ("longest_rem_min", "Longest REM bout (min)", True),
    ("mean_rem_bout_min", "Mean REM bout (min, Tier 2)", True), ("rem_bouts", "REM bouts (Tier 2)", None),
    ("rem_latency_min", "REM latency from onset (min, Tier 2)", None),
    ("rem_last3h_min", "REM in last 3 h (min, Tier 2)", True),
    ("longest_deep_min", "Longest deep bout (min, Tier 2)", True),
    ("deep_first3h_min", "Deep in first 3 h (min, Tier 2)", True),
    ("waso_min", "WASO (min)", False), ("restless_periods", "Restless periods", False),
    ("tst_min", "TST (min)", True), ("deep_min", "Deep (min)", True), ("rem_min", "REM (min)", True),
    ("average_breath", "Resp rate (/min)", None), ("temp_dev", "Temp dev (°C)", None),
]
from subject import CFG, TZ, date as subject_date  # noqa: E402
AGENTS_UNTREATED = CFG["untreated_reference"]  # documented untreated means (SUBJECT_ACTIVE §2)


# Covariates that move these metrics independently of the airway (SUBJECT_ACTIVE §3, explore_findings.py):
# time in bed, prior-day active calories and weekend (effect sizes: explore_findings.py).
ADJ_COVARIATES = ["tib_h", "kcal100_tminus1", "weekend"]
ADJ_METRICS = [("awake_min", "Awake (min)"), ("efficiency", "Efficiency (%)"), ("late_wake_min", "Late-night wake (min)"),
               ("mid_wake_min", "Mid-night wake (min)"), ("longest_wake_min", "Longest wake (min)"),
               ("brief_wakes_30s", "Brief wakes ≤1 min (30-s)"), ("lowest_hr", "Lowest HR (bpm)"), ("ln_rmssd", "ln RMSSD"), ("hrv_h2_minus_h1_ln", "HRV 2nd−1st half (ln)"),
               ("hrv_last2h_minus_mid_ln", "HRV last 2 h − middle (ln)"),
               ("hrv_rem_ms", "HRV in REM (ms, Tier 2)"), ("rem_wake_transitions_per_hr", "REM→wake /REM h (Tier 2)"),
               ("rem_hr_surge", "REM HR surge (bpm)"),
               ("longest_deep_min", "Longest deep bout (min)"), ("deep_first3h_min", "Deep first 3 h (min)"),
               ("longest_rem_min", "Longest REM bout (min)"), ("mean_rem_bout_min", "Mean REM bout (min)"),
               ("rem_latency_min", "REM latency (min)"), ("rem_last3h_min", "REM last 3 h (min)"),
               ("hr_nadir_after_onset_min", "HR nadir after onset (min)"),
               ("rem_bout_surge_mean", "REM bout surge mean (bpm)"), ("rem_bout_surge_max", "REM bout surge max (bpm)"),
               ("rem_bout_surge_last", "REM bout surge last (bpm)")]
# Confirmatory endpoints, fixed before the first test night: calmer heart, then late wake and the late HRV dip.
# Every other ADJ_METRICS row is secondary. ESS, ISI and Energy are weekly / daily ratings: read them in the table.
CONFIRM_METRICS = ("lowest_hr", "rem_hr_surge", "late_wake_min", "hrv_h2_minus_h1_ln", "hrv_last2h_minus_mid_ln")
# TST is left out: with time in bed as a covariate, its adjusted gap mirrors awake time exactly.

# Oura's breathing disturbance index (Tier 3, exploratory) can step independently of everything else (bdi_history.py,
# SUBJECT_ACTIVE §6). Baselines that straddle or predate the step would credit it to the device, so BDI is compared
# only with clean nights from the configured step day on.
BDI_STEP = CFG["dates"]["bdi_step"]
REPORT_FROM = subject_date("report_from")
RETURN_DAY1 = subject_date("trip_return_day1")


def bdi_reference(n: pd.DataFrame) -> pd.DataFrame:
    """Post-step BDI reference: clean-window nights from BDI_STEP on, no MAD, no exclusion, no temp outlier."""
    r = n.loc[BDI_STEP:WINDOWS["clean_pretravel_nasal"][1]]
    r = r[r.mad_mm.isna() & ~r.is_excluded & ~r.is_temp_outlier]
    return r[r.bdi.notna()]


def covariates(df: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({"tib_h": df.tib_min / 60, "kcal100_tminus1": df.active_cal_tminus1 / 100,
                         "weekend": df.is_weekend.astype(float)}, index=df.index)


def adjusted_deviation(ref: pd.DataFrame, nights: pd.DataFrame, col: str) -> pd.DataFrame:
    """Fit col ~ time in bed + prior-day kcal + weekend on reference nights; return, for each night,
    the value expected under the reference regime given that night's covariates, observed − expected,
    and that gap in residual-SD units (adjusted z)."""
    X = covariates(ref)
    d = pd.concat([ref[col], X], axis=1).dropna()
    m = sm.OLS(d[col], sm.add_constant(d[ADJ_COVARIATES], has_constant="add")).fit()
    Xn = sm.add_constant(covariates(nights)[ADJ_COVARIATES], has_constant="add")
    exp = m.predict(Xn)
    sd = np.sqrt(m.scale)
    return pd.DataFrame({"observed": nights[col], "expected": exp, "adj_delta": nights[col] - exp,
                         "adj_z": (nights[col] - exp) / sd}, index=nights.index)


def treatment_model(ref: pd.DataFrame, steady: pd.DataFrame, col: str):
    """col ~ MAD (steady-state) + covariates on reference + steady nights, HAC (Newey-West, 3 lags)."""
    both = pd.concat([ref.assign(mad=0.0), steady.assign(mad=1.0)])
    X = covariates(both).assign(mad=both.mad)
    d = pd.concat([both[col], X], axis=1).dropna()
    m = sm.OLS(d[col], sm.add_constant(d[["mad"] + ADJ_COVARIATES])).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
    lo, hi = m.conf_int().loc["mad"]
    return m.params["mad"], lo, hi, m.pvalues["mad"], int(len(d))


def print_treatment_models(ref: pd.DataFrame, sets: dict[str, pd.DataFrame], target: int) -> None:
    """The primary test with its sensitivity checks side by side; Holm p over CONFIRM_METRICS on the primary set."""
    from statsmodels.stats.multitest import multipletests
    n = len(sets["primary"])
    status = "CONFIRMATORY" if n >= target else f"INTERIM {n}/{target}, not the confirmatory result"
    lab = dict(ADJ_METRICS)
    order = [*CONFIRM_METRICS, *(c for c, _ in ADJ_METRICS if c not in CONFIRM_METRICS)]
    fits = {name: {c: treatment_model(ref, d, c) for c in order} for name, d in sets.items()}
    holm = dict(zip(CONFIRM_METRICS, multipletests([fits["primary"][c][3] for c in CONFIRM_METRICS], method="holm")[1]))
    print(f"\n### Adjusted treatment model [{status}] vs clean pre-travel; OLS + HAC")
    titles = dict(primary="PRIMARY (clean steady nights from confirm_start)",
                  all_clean="REQUIRED SENSITIVITY (all clean steady nights, earlier ones included)",
                  with_flagged="SENSITIVITY (flagged steady nights kept)")
    for name, d in sets.items():
        print(f"{titles[name]}: n={len(d)}")
        for c in order:
            b, lo, hi, p, k = fits[name][c]
            tail = f", Holm p={holm[c]:.3f} [endpoint]" if name == "primary" and c in holm else ""
            print(f"  {lab[c]:<28} MAD effect {b:+.2f} (95% CI {lo:+.2f}..{hi:+.2f}), p={p:.3f}, n={k}{tail}")


def per_bout_table(days) -> pd.DataFrame:
    """One row per REM bout for the given Oura days, from the long_sleep record's hypnogram and HR."""
    from build_nightly import _hr_epoch_index, rem_bout_surges
    from load_cache import load
    s = load("sleep")
    s = s[s.type == "long_sleep"].copy()
    s["day"] = pd.to_datetime(s.day)
    s = s.sort_values("time_in_bed", na_position="first").drop_duplicates("day", keep="last").set_index("day")
    rows = []
    for d in days:
        if d not in s.index or not isinstance(s.at[d, "sleep_phase_5_min"], str):
            continue
        ph = np.array(list(s.at[d, "sleep_phase_5_min"]))
        hr = s.at[d, "heart_rate"]
        sl = np.flatnonzero(ph != "4")
        if not len(sl) or not isinstance(hr, dict) or not hr.get("items"):
            continue
        first, last = sl[0], sl[-1]
        idx, h = _hr_epoch_index(hr, s.at[d, "bedtime_start"], len(ph))
        nr = h[np.isin(ph[idx], ["1", "2"]) & ~np.isnan(h)]
        if not len(nr):
            continue
        t0 = pd.Timestamp(s.at[d, "bedtime_start"])
        for i, (a, ln, v) in enumerate(rem_bout_surges(ph[first:last + 1], idx - first, h, float(np.median(nr))), 1):
            rows.append({"date": d, "day": d.strftime("%m-%d"), "bout": i,
                         "start": (t0 + pd.Timedelta(minutes=5 * (first + a))).strftime("%H:%M"),
                         "min_after_onset": 5 * a, "length_min": 5 * ln, "surge_bpm": round(v, 1)})
    return pd.DataFrame(rows)


MIN_REF_BOUTS = 20


def length_adjusted_surges(ref_bouts: pd.DataFrame, bouts: pd.DataFrame) -> pd.DataFrame | None:
    """Per-bout REM HR surge relative to what a reference bout of the same length shows.
    Fits surge_bpm ~ log(length_min) on reference bouts (longer bouts hold more 5-min HR bins, so higher
    peaks) and adds expected, len_adj_delta and len_adj_z (delta / residual SD) to a copy of `bouts`.
    Returns None when there are fewer than MIN_REF_BOUTS usable reference bouts or nothing to adjust."""
    need = {"length_min", "surge_bpm"}
    if not need <= set(ref_bouts.columns) or not need <= set(bouts.columns):
        return None
    ok = lambda d: d[(d.length_min > 0) & d.surge_bpm.notna()]  # noqa: E731
    ref = ok(ref_bouts)
    if len(ref) < MIN_REF_BOUTS or not len(bouts) or ref.length_min.nunique() < 2:
        return None
    fit = sm.OLS(ref.surge_bpm, sm.add_constant(np.log(ref.length_min))).fit()
    out = bouts.copy()
    good = (out.length_min > 0) & out.surge_bpm.notna()
    out["expected"] = np.nan
    out.loc[good, "expected"] = fit.predict(
        sm.add_constant(np.log(out.loc[good, "length_min"]), has_constant="add")).round(1)
    out["len_adj_delta"] = (out.surge_bpm - out.expected).round(1)
    out["len_adj_z"] = (out.len_adj_delta / np.sqrt(fit.scale)).round(2)
    return out


def mad(x):
    x = pd.Series(x).dropna()
    return 1.4826 * np.median(np.abs(x - x.median())) if len(x) else np.nan


def window(n, name):
    a, b = WINDOWS[name]
    return n.loc[a:b]


TRUNCATION_MIN_N = 7
TRUNCATION_RHO = -0.40


def truncation_bias_check(exposed: pd.DataFrame, min_n: int = TRUNCATION_MIN_N, rho_flag: float = TRUNCATION_RHO) -> dict:
    """Diagnostic: on exposed nights, Spearman rho(average_hrv, REM min) and rho(average_hrv, TST min).
    REM_TRUNCATION_RISK when rho(HRV, REM) <= -0.40: nights with higher HRV having less REM suggests the HRV gain
    comes from early waking cutting off late REM (when HR rises), not from calmer sleep."""
    from scipy import stats
    d = exposed[["average_hrv", "rem_min", "tst_min"]].astype(float).dropna() if len(exposed) else exposed
    n = int(len(d))
    if n < min_n:
        return {"n": n, "skipped": True, "flag": None, "line": f"truncation check: skipped (n < {min_n})"}
    r_rem = float(stats.spearmanr(d.average_hrv, d.rem_min)[0])
    r_tst = float(stats.spearmanr(d.average_hrv, d.tst_min)[0])
    flag = "REM_TRUNCATION_RISK" if r_rem <= rho_flag else None
    return {"n": n, "skipped": False, "rho_hrv_rem": r_rem, "rho_hrv_tst": r_tst, "flag": flag,
            "line": f"truncation check (n={n}): rho(HRV, REM) {r_rem:+.2f}, rho(HRV, TST) {r_tst:+.2f}"
                    + (f" -> {flag}" if flag else "")}


def local_offsets(days: pd.DatetimeIndex, tz: str = TZ) -> list[float]:
    """UTC offsets (h) the home time zone takes on the given days."""
    noon = pd.DatetimeIndex(days).tz_localize(None).normalize() + pd.Timedelta(hours=12)
    return sorted({t.utcoffset().total_seconds() / 3600 for t in noon.tz_localize(tz)})


def daily_slope(s: pd.Series):
    """Theil-Sen slope per calendar day; missing nights are dropped, not closed up."""
    s = s.dropna()
    return stats.theilslopes(s.to_numpy(float), (s.index - s.index[0]).days.to_numpy(float))


def main(shift: int) -> None:
    n = build(mad_day_shift=shift)
    print(f"# MAD trial analysis  (tag→day shift = {shift:+d})\n")

    # ---------- 1. Data audit ----------
    print("## 1. Data audit")
    print(f"long_sleep nights: {len(n)}  range {n.index.min().date()} → {n.index.max().date()}")
    cal = pd.date_range(n.index.min(), n.index.max())
    missing = cal.difference(n.index)
    print(f"calendar days without a long_sleep: {len(missing)}; since {REPORT_FROM.date()}: "
          f"{[d.strftime('%m-%d') for d in missing if d >= REPORT_FROM]}")
    print("nights per regime:\n" + n.regime.value_counts().to_string())
    print("sleep_algorithm_version:", n.algo.value_counts().to_dict())
    print("multi-long_sleep days:", list(n.index[n.multi_long_sleep].strftime("%Y-%m-%d")))
    offs = n.utc_offset_h.value_counts().sort_index()
    print("UTC offsets (h → nights):", offs.to_dict())
    odd = n[~n.utc_offset_h.isin(local_offsets(n.index))]
    print("non-local-offset nights:", odd.index.min().date() if len(odd) else None, "→",
          odd.index.max().date() if len(odd) else None, f"(n={len(odd)})")
    print("rest-mode nights:", list(n.index[n.is_rest_mode].strftime("%Y-%m-%d")))
    print(f"temp_dev ≥ +0.5 nights since {REPORT_FROM.date()}:",
          list(n.loc[REPORT_FROM:].index[n.loc[REPORT_FROM:].is_temp_outlier].strftime("%Y-%m-%d")))
    tail = window(n, "apap_rental_tail")
    print(f"APAP rental tail (no OSCAR usage): n={len(tail)}; HRV {tail.average_hrv.tolist()}; awake {tail.awake_min.round(0).tolist()}")

    # ---------- 1b. Reference baseline verification ----------
    print("\n## 1b. Untreated pre-CPAP baseline: recomputed vs AGENTS.md")
    u = window(n, "untreated_pre_cpap")
    rows = [(k, AGENTS_UNTREATED[k], round(u[k].mean(), 1)) for k in AGENTS_UNTREATED]
    print(pd.DataFrame(rows, columns=["metric", "AGENTS.md", f"recomputed (n={len(u)})"]).to_string(index=False))

    # ---------- 2. Baselines ----------
    clean = window(n, "clean_pretravel_nasal")
    clean = clean[~clean.is_excluded & ~clean.is_temp_outlier]
    print(f"\n## 2. Reference baselines  clean pre-travel n={len(clean)}, untreated n={len(u)}")
    base = []
    for col, lab, _ in METRICS:
        c, uu = clean[col].dropna(), u[col].dropna()
        base.append([lab, round(c.mean(), 2), round(c.std(), 2), round(c.median(), 2), round(mad(c), 2),
                     round(uu.mean(), 2), round(uu.std(), 2)])
    print(pd.DataFrame(base, columns=["metric", "clean mean", "clean SD", "clean median", "clean MAD",
                                      "untreated mean", "untreated SD"]).to_string(index=False))
    sl = daily_slope(clean.average_hrv)
    print(f"clean-baseline HRV Theil-Sen slope: {sl.slope*30:+.2f} ms/30d (95% CI {sl.low_slope*30:+.2f}..{sl.high_slope*30:+.2f})")
    sl = daily_slope(clean.awake_min)
    print(f"clean-baseline awake Theil-Sen slope: {sl.slope*30:+.1f} min/30d (95% CI {sl.low_slope*30:+.1f}..{sl.high_slope*30:+.1f})")

    # ---------- 3. MAD nights ----------
    tx = n[n.mad_mm.notna()]
    from trial_power import CONFIRM_NIGHTS, confirm_start, confirmatory_sets
    c_start = confirm_start()
    sets = confirmatory_sets(n, c_start if c_start is not None else n.index[0])
    steady = sets["primary"]
    print(f"\n## 3. MAD nights  exposed n={len(tx)}, primary-test n={len(steady)}/{CONFIRM_NIGHTS}"
          f"{'' if c_start is None else f' from {c_start.date()}'}; steady-state n={len(sets['all_clean'])} clean "
          f"({len(sets['with_flagged'])} with flagged) "
          f"→ gate: {'Anecdotal / Insufficient Power' if len(steady) < 7 else 'Preliminary' if len(steady) < 14 else 'Adjusted'}")
    cols = ["mad_mm", "mad_night", "is_post_travel_washout", "average_hrv", "lowest_hr", "hr_nadir_pct",
            "awake_min", "efficiency", "waso_min", "tst_min", "deep_min", "rem_min", "temp_dev",
            "bedtime_h", "active_cal_tminus1", "is_weekend"]
    print(tx[cols].round(2).to_string())
    print(truncation_bias_check(tx)["line"])

    print("\n### Titration steps (descriptive; every night is inside the adaptation gate)")
    print("Per-step 'clean' nights drop tags: " + ", ".join(f.replace("_", " ") for f in STEP_EXCLUDE_FLAGS)
          + "; and travel or post-travel washout.")
    step_cols = [("average_hrv", "HRV"), ("lowest_hr", "lowest HR"), ("awake_min", "awake"), ("efficiency", "eff"),
                 ("late_wake_min", "late wake"), ("mid_wake_min", "mid wake"), ("rem_hr_surge", "REM HR surge"), ("longest_rem_min", "longest REM"),
                 ("longest_deep_min", "longest deep"), ("deep_first3h_min", "deep 0-3h"),
                 ("snorelab_score", "SnoreLab")]
    shown = {f"tag_{f}" for f in (*STEP_EXCLUDE_FLAGS, "woke_thirsty", "woke_sore", "woke_to_pee")}
    flagcols = [c for c in tx.columns if c.startswith("tag_mad_") or c in shown]
    print("flags per exposed night:\n" + tx[flagcols].astype(int).rename(columns=lambda c: c[4:]).to_string())
    srows = []
    for mm, g in tx.groupby("mad_mm"):
        c = g[~g.is_step_confounded]
        row = [f"{mm:g} mm", len(g), len(c), int(g.tag_mad_jaw_sore.sum() + g.tag_mad_bite_off.sum())]
        for col, _ in step_cols:
            v = c[col].dropna()
            row.append(f"{v.median():.0f} / {v.min():.0f}" if len(v) else "—")
        srows.append(row)
    print(pd.DataFrame(srows, columns=["step", "nights", "clean", "sore/bite flags"] +
                       [f"{lab} med/min" for _, lab in step_cols]).to_string(index=False))
    print(f"clean-baseline reference (median): " + ", ".join(
        f"{lab} {clean[col].median():.0f}" for col, lab in step_cols if col in clean and clean[col].notna().any()))
    print(f"untreated reference (median): " + ", ".join(
        f"{lab} {u[col].median():.0f}" for col, lab in step_cols if col in u and u[col].notna().any()))

    print("\n### Per-night z vs clean pre-travel baseline (SWC = ±0.5 SD; anomaly |z| ≥ 1.5)")
    zrows = []
    for col, lab, hib in METRICS:
        mu, sd = clean[col].mean(), clean[col].std()
        umu, usd = u[col].mean(), u[col].std()
        for d, v in tx[col].items():
            z, zu = (v - mu) / sd, (v - umu) / usd
            zrows.append([d.strftime("%m-%d"), lab, round(v, 2), round(z, 2), round(zu, 2),
                          "SWC+" if abs(z) >= 0.5 else "", "ANOM" if abs(z) >= 1.5 else ""])
    z = pd.DataFrame(zrows, columns=["day", "metric", "value", "z_clean", "z_untreated", "swc", "anomaly"])
    print(z.pivot_table(index="metric", columns="day", values="z_clean", sort=False).round(2).to_string())

    print("\n### Exposed-night median vs baselines (descriptive only)")
    desc = []
    for col, lab, _ in METRICS:
        v = tx[col].dropna()
        desc.append([lab, len(v), round(v.median(), 2), f"{v.min():.1f}–{v.max():.1f}",
                     round(v.median() - clean[col].median(), 2), round((v.median() - clean[col].mean()) / clean[col].std(), 2),
                     round(v.median() - u[col].mean(), 2)])
    print(pd.DataFrame(desc, columns=["metric", "n", "median", "range", "Δ vs clean median", "z (median vs clean)",
                                      "Δ vs untreated mean"]).to_string(index=False))

    # ---------- 3c. Covariate-adjusted comparison ----------
    print("\n### Covariate-adjusted: observed vs value expected from each baseline given the night's time in bed, "
          "prior-day active kcal and weekend")
    print(f"tonight's covariates:\n" + covariates(tx).round(2).to_string())
    for ref, name in [(clean, "clean pre-travel"), (u, "untreated pre-CPAP")]:
        rows = []
        for col, lab in ADJ_METRICS:
            a = adjusted_deviation(ref, tx, col)
            for d, r in a.iterrows():
                rows.append([d.strftime("%m-%d"), lab, r.observed, r.expected, r.adj_delta, r.adj_z])
        a = pd.DataFrame(rows, columns=["day", "metric", "obs", "expected", "Δ adj", "z adj"])
        print(f"\nvs {name} (n={len(ref)}): adjusted Δ (adjusted z)")
        a["cell"] = a.apply(lambda r: f"{r['Δ adj']:+.1f} ({r['z adj']:+.2f})" if pd.notna(r["Δ adj"]) else "—", axis=1)
        print(a.pivot_table(index="metric", columns="day", values="cell", aggfunc="first", sort=False).to_string())
        med = a.groupby("metric", sort=False)[["Δ adj", "z adj"]].median().round(2)
        print("median across exposed nights:\n" + med.to_string())
    if len(steady) >= 7:
        print_treatment_models(clean, sets, CONFIRM_NIGHTS)
    else:
        print(f"\nAdjusted treatment model: needs ≥ 7 primary-test nights (have {len(steady)}).")

    # ---------- 3c2. Per-REM-bout HR surge detail ----------
    print("\n### REM HR surge per REM bout (peak HR in bout − night's NREM median; Tier 2 staging)")
    print("Longer bouts have more HR bins and so higher peaks: surge is also shown against the clean-baseline "
          "bout-length fit (surge ~ log length).")
    ref_b, tx_b = per_bout_table(clean.index), per_bout_table(tx.index)
    adj = length_adjusted_surges(ref_b, tx_b)
    if adj is not None:
        tx_b = adj
        print(tx_b.drop(columns="date").to_string(index=False))
        print(f"clean reference: {len(ref_b)} bouts, median length {ref_b.length_min.median():.0f} min, "
              f"median surge {ref_b.surge_bpm.median():.1f} bpm, length~surge Spearman rho "
              f"{stats.spearmanr(ref_b.length_min, ref_b.surge_bpm).statistic:.2f}")
        print(f"exposed bouts: n={len(tx_b)}, median length-adjusted Δ {tx_b.len_adj_delta.median():+.1f} bpm "
              f"(z {tx_b.len_adj_z.median():+.2f}); above expected {int((tx_b.len_adj_delta > 0).sum())}/{len(tx_b)}")
    else:
        print(tx_b.drop(columns="date", errors="ignore").to_string(index=False))

    # ---------- 3c'. Overnight curve shape ----------
    print("\n### Overnight HR / HRV curve shape (descriptive; per night vs clean-baseline median and SD)")
    print("halves = first/second 50% of the sleep span; descent = minutes to 90% of onset→nadir; "
          "rebound = final-2-h median HR − nadir; HRV in ln(RMSSD). NaN = < 80% valid bins and < 24 bins, or span < 4 h.")
    from build_nightly import CURVE_COLS
    cur = []
    for col in CURVE_COLS:
        c = clean[col].dropna()
        if not len(c):
            continue
        row = [col, len(c), round(c.median(), 2), round(c.std(), 2)]
        row += [None if pd.isna(tx.at[d, col]) else round(tx.at[d, col], 2) for d in tx.index]
        cur.append(row)
    if cur:
        print(pd.DataFrame(cur, columns=["metric", "clean n", "clean median", "clean SD"]
                           + [d.strftime("%m-%d") for d in tx.index]).to_string(index=False))

    # ---------- 3d. BDI vs post-step reference ----------
    ref_bdi = bdi_reference(n)
    print(f"\n### Oura breathing disturbance index (Tier 3, exploratory) vs post-step reference "
          f"(clean nights from {BDI_STEP}, n={len(ref_bdi)}; earlier baselines predate a BDI step and are not used)")
    if len(ref_bdi) >= 5:
        rb = ref_bdi.bdi
        print(f"reference: median {rb.median():.1f} (IQR {rb.quantile(.25):.1f}–{rb.quantile(.75):.1f}), "
              f"mean {rb.mean():.2f}, SD {rb.std():.2f}, {ref_bdi.index.min().date()} → {ref_bdi.index.max().date()}")
        a = adjusted_deviation(ref_bdi, tx, "bdi")
        a["pct_rank_in_ref"] = tx.bdi.map(lambda v: (rb <= v).mean() * 100 if pd.notna(v) else np.nan)
        a.index = a.index.strftime("%m-%d")
        print(a.round(2).to_string())
        print(f"exposed median {tx.bdi.median():.1f} vs reference median {rb.median():.1f}; "
              f"median adjusted Δ {a.adj_delta.median():+.2f} (z {a.adj_z.median():+.2f})")
        if len(steady) >= 7:
            b_, lo, hi, p_, k = treatment_model(ref_bdi, steady, "bdi")
            print(f"  BDI MAD effect {b_:+.2f} (95% CI {lo:+.2f}..{hi:+.2f}), p={p_:.3f}, n={k}")
    else:
        print("too few post-step reference nights (< 5)")

    # ---------- 4. Confounders ----------
    print("\n## 4. Confounders")
    print(f"clean baseline bedtime_h mean {clean.bedtime_h.mean():.2f} SD {clean.bedtime_h.std():.2f}; "
          f"exposed {tx.bedtime_h.round(2).tolist()}")
    print(f"clean baseline prior-day active kcal mean {clean.active_cal_tminus1.mean():.0f} SD {clean.active_cal_tminus1.std():.0f}; "
          f"exposed {tx.active_cal_tminus1.tolist()}")
    r_hrv_tst = stats.spearmanr(clean.tst_min, clean.average_hrv, nan_policy="omit")
    print(f"clean baseline Spearman HRV~TST rho={r_hrv_tst.statistic:.2f} p={r_hrv_tst.pvalue:.3f} n={clean.average_hrv.notna().sum()}")
    r = stats.spearmanr(clean.tst_min, clean.deep_min, nan_policy="omit")
    print(f"clean baseline Spearman Deep~TST rho={r.statistic:.2f} p={r.pvalue:.3f}")
    wk = clean.groupby("is_weekend")[["average_hrv", "awake_min"]].mean().round(1)
    print("clean baseline weekday/weekend means:\n" + wk.to_string())
    pre = n.loc[RETURN_DAY1:RETURN_DAY1]
    print("immediate pre-trial (post-travel, no device) nights:\n" +
          pre[["average_hrv", "lowest_hr", "awake_min", "efficiency", "tst_min", "bedtime_h"]].round(1).to_string())
    # within-regime stability of HRV: share of clean nights at or above the exposed max
    for col in ["average_hrv", "awake_min"]:
        print(f"share of clean-baseline nights with {col} ≥ {tx[col].max():.1f}: {(clean[col] >= tx[col].max()).mean():.0%}; "
              f"≤ {tx[col].min():.1f}: {(clean[col] <= tx[col].min()).mean():.0%}")

    # ---------- 5. Subjective ratings (Groggy / Energy / ESS / ISI tags, from RATINGS_START) ----------
    from build_nightly import RATINGS_START
    from tag_check import message, missing_tags, mad_tags as _mad
    print(f"\n## 5. Subjective ratings (tags from {RATINGS_START}; Groggy = morning after that night, "
          "Energy = that day)")
    rated = n.loc[RATINGS_START:, ["mad_mm", "groggy", "groggy_wake_min", "energy", "ess", "isi"]]
    rated = rated[rated[["groggy", "energy", "ess", "isi"]].notna().any(axis=1)]
    print(rated.to_string() if len(rated) else "no ratings logged yet")
    print(f"rated days: groggy {int(n.groggy.notna().sum())}, energy {int(n.energy.notna().sum())}; "
          "rating-vs-metric tests run in readiness_check.py from 14 rated days")
    from build_nightly import rating_tags
    today = pd.Timestamp.now(tz=TZ).tz_localize(None)
    print("\n" + message(missing_tags(n.index, rating_tags(), _mad().day, today)))


if __name__ == "__main__":
    main(shift=1 if "--legacy-mapping" in sys.argv else 0)
    import os
    from agent_board import post_safe
    post_safe("report", "mad_trial.py run (full trial tables; rerun locally to read them)",
              agent=os.environ.get("AGENT_NAME") or "mad_trial", ref="scripts/mad_trial.py")
