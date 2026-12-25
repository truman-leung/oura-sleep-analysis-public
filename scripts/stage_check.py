"""Deep and REM sleep on MAD, controlled for everything measurable, plus a jet-lag control from both trips.

    uv run python scripts/stage_check.py                 # deep + REM groups, MAD nights
    uv run python scripts/stage_check.py --group rem     # one group
    uv run python scripts/stage_check.py --trips         # also score days 1-7 after each flight

Reference = every non-excluded, non-device night of the nasal-spray era up to the trip (config stage_ref_start → stage_ref_end),
plus the earlier regimes in PRIOR_REGIMES, so months outside that span can have their own level; a pre_nasal indicator
absorbs the era difference. --no-prior leaves those earlier nights out.
Each metric is modelled on: time in bed, bedtime (clock h), prior-day active kcal, weekend, skin-temp deviation,
valid-PPG fraction, alcohol tag, previous night's value (carry-over), previous night's total sleep (sleep debt),
month (season) and a linear trend. A night is scored as observed − expected and z = Δ / residual SD.
Streak rarity: the share of consecutive reference night-pairs at least as extreme as the latest two consecutive device
nights at the current setting, in the direction they moved (above expected: both z >= the pair's minimum; below: both
z <= the pair's maximum).

REM HR surge per bout is length-adjusted against reference bouts (surge ~ log length, mad_trial), then averaged
per night (`rem_surge_lenadj`). Missing previous-night values take the reference mean. A month with no reference
nights takes the nearest earlier month's level. Oura stages are Tier 2 (deep is not PSG N3). Jet-lag recovery and
device adaptation can't be modelled from one trip; --trips shows them descriptively.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_nightly import build  # noqa: E402
from load_cache import load  # noqa: E402

from subject import CFG, date as subject_date  # noqa: E402
REF = (CFG["dates"]["stage_ref_start"], CFG["dates"]["stage_ref_end"])
NASAL_START = subject_date("nasal_spray_start")
PRIOR_REGIMES = ("early_oura", "untreated_pre_cpap")  # regimes before nasal spray and CPAP
OUT_DAY1, RET_DAY1 = subject_date("trip_out_day1"), subject_date("trip_return_day1")  # first night after each flight
# (column, label, higher_is_better or None when direction is not a target)
GROUPS = {
    "deep": [("deep_min", "Deep (min)", True), ("deep_pct", "Deep (% of TST)", True),
             ("longest_deep_min", "Longest deep bout (min)", True),
             ("deep_first3h_min", "Deep in first 3 h (min)", True),
             ("deep_hr_dip", "Deep HR dip (bpm, deep − light median)", False)],
    "rem": [("rem_min", "REM (min)", True), ("rem_pct", "REM (% of TST)", True),
            ("longest_rem_min", "Longest REM bout (min)", True), ("mean_rem_bout_min", "Mean REM bout (min)", True),
            ("rem_last3h_min", "REM in last 3 h (min)", True), ("rem_latency_min", "REM latency (min)", None),
            ("rem_hr_surge", "REM HR surge, night (bpm)", False),
            ("rem_surge_lenadj", "REM HR surge per bout, length-adjusted (bpm)", False),
            ("rem_bout_surge_max", "REM HR surge, largest bout (bpm)", False)],
}
COVS = ["tib_h", "bedtime_h", "kcal100_tminus1", "weekend", "temp_dev", "ppg_valid", "alcohol", "lag1",
        "prev_tst_h", "t_days", "pre_nasal"]
FILL = ["lag1", "prev_tst_h", "temp_dev", "ppg_valid", "kcal100_tminus1", "bedtime_h"]


def ppg_valid() -> pd.Series:
    s = load("sleep")
    s = s[s.type == "long_sleep"].copy()
    s["day"] = pd.to_datetime(s.day)
    s = s.sort_values("time_in_bed", na_position="first").drop_duplicates("day", keep="last").set_index("day")

    def frac(hr):
        if not isinstance(hr, dict) or not hr.get("items"):
            return np.nan
        a = np.array([np.nan if v is None else v for v in hr["items"]], dtype=float)
        return float(np.mean(~np.isnan(a)))
    return s.heart_rate.map(frac)


def reference_mask(n: pd.DataFrame, prior: bool = True) -> pd.Series:
    ref = (n.index >= REF[0]) & (n.index <= REF[1])
    if prior and "regime" in n:
        ref = ref | n.regime.isin(PRIOR_REGIMES).to_numpy()
    return pd.Series(ref, index=n.index) & ~n.is_excluded.astype(bool) & n.mad_mm.isna()


def month_column(month: int, present: list[str]) -> str | None:
    """The month dummy to use for a scored night: its own month if the reference has it, else the nearest earlier one."""
    have = {int(c[2:]) for c in present}
    for k in range(12):
        m = (month - 1 - k) % 12 + 1
        if m in have:
            return f"m_{m}"
    return None


def rem_surge_lenadj(n: pd.DataFrame, ref_mask) -> pd.Series:
    """Per-night mean of the length-adjusted REM bout surge (fit on reference-period bouts)."""
    from mad_trial import length_adjusted_surges, per_bout_table
    bouts = per_bout_table(n.index)
    if bouts.empty:
        return pd.Series(np.nan, index=n.index)
    ref_days = set(n.index[ref_mask])
    adj = length_adjusted_surges(bouts[bouts.date.isin(ref_days)], bouts)
    if adj is None:
        return pd.Series(np.nan, index=n.index)
    return adj.groupby("date").len_adj_delta.mean().reindex(n.index)


def prepare(n: pd.DataFrame | None = None, prior: bool = True) -> pd.DataFrame:
    n = build() if n is None else n
    n = n.copy()
    n["ppg_valid"] = ppg_valid().reindex(n.index)
    n["deep_pct"] = n.deep_min / n.tst_min * 100
    n["rem_pct"] = n.rem_min / n.tst_min * 100
    n["rem_surge_lenadj"] = rem_surge_lenadj(n, reference_mask(n, prior))
    return n


def design(n: pd.DataFrame, col: str) -> pd.DataFrame:
    consecutive = n.index.to_series().diff().dt.days.eq(1)
    X = pd.DataFrame(index=n.index)
    X["tib_h"] = n.tib_min / 60
    X["bedtime_h"] = n.bedtime_h
    X["kcal100_tminus1"] = n.active_cal_tminus1 / 100
    X["weekend"] = n.is_weekend.astype(float)
    X["temp_dev"] = n.temp_dev
    X["ppg_valid"] = n.ppg_valid
    X["alcohol"] = n.get("tag_alcohol", pd.Series(0, index=n.index)).fillna(0).astype(float)
    X["lag1"] = n[col].shift(1).where(consecutive)
    X["prev_tst_h"] = (n.tst_min / 60).shift(1).where(consecutive)
    X["t_days"] = (n.index - pd.Timestamp(REF[0])).days.astype(float)
    X["pre_nasal"] = (n.index < pd.Timestamp(NASAL_START)).astype(float)
    month = pd.get_dummies(n.index.month, prefix="m", dtype=float)
    month.index = n.index
    return pd.concat([X, month], axis=1)


def fit_and_score(n: pd.DataFrame, col: str, score_days, prior: bool = True) -> dict:
    """Fit col on reference nights; return the model, residual SD, reference residual z and scored nights."""
    ref = reference_mask(n, prior)
    X = design(n, col)
    d = pd.concat([n[col], X], axis=1)[ref].dropna()
    present = [c for c in X.columns if c.startswith("m_") and d[c].sum() > 0]  # months left after dropping gaps
    months = present[1:]  # drop baseline month
    cols = [c for c in COVS + months if d[c].nunique() > 1]  # a covariate that never varies can't be estimated
    d = d[[col] + cols]
    m = sm.OLS(d[col], sm.add_constant(d[cols])).fit()
    sd = float(np.sqrt(m.scale))
    days = [x for x in score_days if x in n.index]
    Xt = X.loc[days, cols].copy()
    for c in months:
        Xt[c] = 0.0
    for day in days:
        mc = month_column(pd.Timestamp(day).month, present)
        if mc in months:
            Xt.loc[day, mc] = 1.0
    for c in [c for c in FILL if c in cols]:
        Xt[c] = Xt[c].fillna(d[c].mean())
    exp = m.predict(sm.add_constant(Xt, has_constant="add"))
    obs = n.loc[days, col]
    return {"model": m, "sd": sd, "ref_z": (m.resid / sd).sort_index(), "n_ref": int(m.nobs),
            "scored": pd.DataFrame({"observed": obs, "expected": exp, "delta": obs - exp, "z": (obs - exp) / sd})}


def streak_share(ref_z: pd.Series, pair_z: pd.Series) -> float:
    """Share of consecutive reference pairs at least as extreme as the given pair, in the direction the pair moved
    (above expected: both reference z >= the pair's minimum; below: both <= the pair's maximum)."""
    if len(pair_z) != 2 or pair_z.isna().any():
        return np.nan
    up = pair_z.mean() >= 0
    thr = pair_z.min() if up else pair_z.max()
    pairs = [(a, b) for a, b in zip(ref_z.index[:-1], ref_z.index[1:]) if (b - a).days == 1]
    if not pairs:
        return np.nan
    hit = [(ref_z[a] >= thr and ref_z[b] >= thr) if up else (ref_z[a] <= thr and ref_z[b] <= thr) for a, b in pairs]
    return float(np.mean(hit) * 100)


def latest_pair(z: pd.Series) -> pd.Series:
    """The latest two scored nights on consecutive days, or an empty series."""
    z = z.dropna().sort_index()
    for i in range(len(z) - 1, 0, -1):
        if (z.index[i] - z.index[i - 1]).days == 1:
            return z.iloc[i - 1:i + 1]
    return z.iloc[:0]


def step_summary(scored: pd.DataFrame, mm: pd.Series) -> dict:
    """Mean Δ and mean z of the scored nights at each device setting."""
    out = {}
    for step, g in scored.groupby(mm.reindex(scored.index)):
        out[f"{step:g} mm mean Δ"], out[f"{step:g} mm mean z"] = round(g.delta.mean(), 1), round(g.z.mean(), 2)
    return out


def trip_days() -> pd.DataFrame:
    out = pd.date_range(OUT_DAY1, periods=7)
    ret = pd.date_range(RET_DAY1, periods=7)
    return pd.DataFrame({"trip": ["out"] * 7 + ["back"] * 7,
                         "day_n": list(range(1, 8)) * 2}, index=out.append(ret))


def run(groups: list[str], trips: bool, prior: bool = True) -> None:
    n = prepare(prior=prior)
    tx = n[n.mad_mm.notna()]
    extra = " + earlier regimes (" + ", ".join(PRIOR_REGIMES) + ")" if prior else ""
    print(f"# Stage metrics, fully adjusted   reference {REF[0]} → {REF[1]}{extra} non-excluded nights\n")
    print("covariates: " + ", ".join(COVS) + ", month\n")
    for g in groups:
        rows, per_night = [], {}
        for col, lab, hib in GROUPS[g]:
            r = fit_and_score(n, col, tx.index, prior)
            sc = r["scored"]
            now = sc.z[tx.mad_mm == tx.mad_mm.iloc[-1]] if len(tx) else sc.z
            rows.append({"metric": lab, "n_ref": r["n_ref"], "R²": round(r["model"].rsquared, 2),
                         "resid SD": round(r["sd"], 1), **step_summary(sc, tx.mad_mm),
                         "% ref pairs as extreme": round(streak_share(r["ref_z"], latest_pair(now)), 1)})
            per_night[lab] = sc.z.round(2)
        print(f"## {g.upper()}")
        print(pd.DataFrame(rows).to_string(index=False))
        t = pd.DataFrame(per_night)
        t.insert(0, "mm", tx.mad_mm.reindex(t.index))
        t.index = t.index.strftime("%m-%d")
        print("\nper-night z:\n" + t.T.to_string() + "\n")
        if trips:
            td = trip_days()
            z = {lab: fit_and_score(n, col, td.index, prior)["scored"].z for col, lab, _ in GROUPS[g]}
            tt = td.join(pd.DataFrame(z)).dropna(how="all", subset=list(z))
            tt.insert(2, "device", n.mad_mm.reindex(tt.index).map(lambda v: "" if pd.isna(v) else f"{v:g}mm"))
            tt.index = tt.index.strftime("%m-%d")
            print(f"### {g.upper()} — days after each flight (z vs model)")
            print(tt.round(2).to_string() + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--group", choices=[*GROUPS, "all"], default="all")
    ap.add_argument("--trips", action="store_true")
    ap.add_argument("--no-prior", action="store_true", help="reference without the earlier regimes")
    a = ap.parse_args(argv)
    run(list(GROUPS) if a.group == "all" else [a.group], a.trips, not a.no_prior)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
