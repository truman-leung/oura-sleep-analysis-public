"""Week-by-week shift of heart-rate/HRV and fragmentation composites on the device, against pre-device weeks.

    uv run python scripts/weekly_shift.py            # weekly table and verdicts
    uv run python scripts/weekly_shift.py --json

Why: step medians and trial-long averages can blur a good week followed by a poor one. This splits the device
period into fixed 7-night weeks, counted from the day after the post-travel washout (never chosen from the data),
and asks how unusual each one is.

Method: each week's mean is compared with the clean baseline block. The same contrast (same block length, same gap
between block and week, same number of nights) is then computed for every pre-device week. A week's composite is
the mean sign-aligned z of its contrasts against those placebo weeks (+ = worse), and `as_good` is the share of
placebo weeks at least that good. Matching the gap lets slow drift widen the comparison; season is NOT removed.
Placebo weeks overlap, so the effective number is about (weeks / 7) and shares below 1 / that number are not
resolved. With several device weeks one can look extreme by chance: see `best_week_chance`.
`WATCH` metrics are reported one by one, outside the composites (which stay fixed), next to the clean mean and the
same calendar month a year earlier. That column is one earlier season: a rough seasonal check, not an adjustment.
Heart-rate and HRV values from low-signal nights (`ppg_low_validity`) are dropped everywhere; their sleep and wake
values stay. Descriptive (Tier 1): an unusual week says that something shifted, not that the device did it.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from masks import _flag, json_sanitize  # noqa: E402

WEEK = 7
MIN_NIGHTS = 4            # nights a week needs (after any flag exclusion) to be scored
MIN_REF_NIGHTS = 25       # nights the baseline block needs
MIN_PLACEBO = 50          # overlapping placebo weeks needed before a share is reported
DRAWS = 5                 # night subsamples per placebo week, to match the device week's night count
UNUSUAL = 0.05            # tail share (never taken as smaller than 1 / independent weeks) that counts as unusual
LINE_WEEKS = 3            # weeks shown in the check-in line
# metric -> "worse" sign. Fixed lists: do not tune them to the device nights.
DOMAINS = {
    "heart": {"hr_asleep_mean": 1, "lowest_hr": 1, "hr_light": 1, "average_hrv": -1, "hrv_asleep_median": -1,
              "hrv_light": -1, "rem_hr_surge": 1, "hr_jumpiness": 1, "hr_surges_per_h": 1, "hr_first3h": 1,
              "hr_h4_to_7": 1},
    "frag": {"awakenings_per_h": 1, "typical_unbroken_run_min": -1, "pct_sleep_in_runs_30min": -1,
             "wake_pct_after_onset": 1, "move_pct_asleep": 1, "stage_shifts_per_h": 1, "awake_min": 1,
             "late_wake_min": 1, "mid_wake_min": 1, "wake_bouts": 1},
}
# metric -> "worse" sign; chosen after seeing device nights, so they never enter a composite
WATCH = {"rem_hr_surge": 1, "rem_bout_surge_mean": 1, "lowest_hr": 1, "hrv_h2_minus_h1_ln": -1,
         "hrv_last2h_minus_mid_ln": -1, "late_wake_min": 1}
WATCH_SHORT = dict(rem_hr_surge="rem_surge", rem_bout_surge_mean="bout_surge", lowest_hr="low_hr",
                   hrv_h2_minus_h1_ln="h2-h1", hrv_last2h_minus_mid_ln="last2h", late_wake_min="late_wake")
SIGNAL_COLS = sorted((set(DOMAINS["heart"]) | set(WATCH)) - {"late_wake_min"})
MIN_PRIOR_NIGHTS = 10     # nights last year's month needs
SHOW = ("hr_asleep_mean", "lowest_hr", "average_hrv", "rem_hr_surge", "awakenings_per_h", "wake_pct_after_onset",
        "typical_unbroken_run_min")
BAD_FLAGS = ("is_apap_trial", "is_apap_rental_tail", "is_dise_window", "is_travel", "is_post_travel_washout",
             "is_rest_mode", "is_temp_outlier")


def _on_epochs(x, bedtime_start, n_epochs: int) -> np.ndarray:
    """Heart-rate or HRV samples placed on the 5-min hypnogram epochs by timestamp (NaN where there is none)."""
    from build_nightly import _hr_epoch_index
    if not isinstance(x, dict) or not x.get("items"):
        return np.full(n_epochs, np.nan)
    idx, v = _hr_epoch_index(x, bedtime_start, n_epochs)
    return pd.Series(v).groupby(idx).mean().reindex(range(n_epochs)).to_numpy(float)


def night_features(r) -> dict:
    """Raw-signal features of one sleep record: 30-s staging and movement, 5-min heart rate and HRV."""
    ph, mv = r.get("sleep_phase_30_sec"), r.get("movement_30_sec")
    out: dict = {}
    if isinstance(ph, str) and isinstance(mv, str):
        a = np.array([int(c) for c in ph])
        idx = np.flatnonzero(a != 4)
        if len(idx) >= 100:
            core = a[idx[0]:idx[-1] + 1]
            asleep = core != 4
            hours = asleep.sum() / 120
            runs = [(v, sum(1 for _ in g)) for v, g in itertools.groupby(asleep)]
            sleep_runs = np.array([k for v, k in runs if v]) / 2
            m = np.array([int(c) for c in mv])[idx[0]:idx[-1] + 1]
            out.update(
                awakenings_per_h=sum(1 for v, _ in runs if not v) / hours,
                typical_unbroken_run_min=(sleep_runs ** 2).sum() / sleep_runs.sum(),   # time-weighted mean run
                pct_sleep_in_runs_30min=100 * sleep_runs[sleep_runs >= 30].sum() / sleep_runs.sum(),
                wake_pct_after_onset=100 * (~asleep).mean(),
                stage_shifts_per_h=(np.diff(core) != 0).sum() / hours)
            if len(m):
                out["move_pct_asleep"] = 100 * (m[asleep[:len(m)]] >= 2).mean()
    ph5 = r.get("sleep_phase_5_min")
    if isinstance(ph5, str) and ph5:
        st = np.array(list(ph5))
        hr, hv = (_on_epochs(r.get(c), r.get("bedtime_start"), len(st)) for c in ("heart_rate", "hrv"))
        asleep, light = st != "4", st == "2"
        if np.isfinite(hr[asleep]).sum() >= 30:
            on = np.flatnonzero(asleep)[0]
            local = pd.Series(hr).rolling(13, center=True, min_periods=5).median().to_numpy()
            mean = lambda x: float(np.mean(x[np.isfinite(x)])) if np.isfinite(x).any() else np.nan
            med = lambda x: float(np.median(x[np.isfinite(x)])) if np.isfinite(x).any() else np.nan
            out.update(
                hr_asleep_mean=mean(hr[asleep]), hr_light=med(hr[light]), hrv_light=med(hv[light]),
                hrv_asleep_median=med(hv[asleep]),
                hr_jumpiness=mean(np.diff(hr)[asleep[1:] & asleep[:-1]] ** 2) ** 0.5,
                hr_surges_per_h=((hr - local >= 5) & asleep).sum() / (np.isfinite(hr[asleep]).sum() / 12),
                hr_first3h=mean(hr[on:on + 36]), hr_h4_to_7=mean(hr[on + 48:on + 84]))
    return out


def add_features(n: pd.DataFrame, sleep: pd.DataFrame) -> pd.DataFrame:
    """Join raw-signal features to the nightly table (same record choice as build_nightly: longest per day)."""
    s = sleep[sleep["type"] == "long_sleep"].sort_values("time_in_bed", na_position="first")
    s = s.drop_duplicates("day", keep="last")
    f = pd.DataFrame([night_features(r) for r in s.to_dict("records")], index=pd.to_datetime(s["day"]))
    return n.drop(columns=[c for c in f if c in n]).join(f.astype(float)).sort_index()


def device_weeks(n: pd.DataFrame, start: pd.Timestamp) -> list[pd.Timestamp]:
    """Fixed 7-night weeks from `start` (or the first device night after it), through the last device night."""
    exp = n.index[n["mad_mm"].notna() & (n.index >= start)] if "mad_mm" in n else []
    return [] if len(exp) == 0 else list(pd.date_range(start, exp.max(), freq=f"{WEEK}D"))


def score_week(f: pd.DataFrame, week: pd.Timestamp, clean: tuple, pre_end: pd.Timestamp, seed: int = 0) -> dict | None:
    """Domain composites of one device week against gap-matched placebo weeks. `f`: usable nights only."""
    day = pd.Timedelta(days=1)
    length, gap = clean[1] - clean[0], week - clean[1]
    block = lambda a, b: f.loc[a:b]
    w, c = block(week, week + (WEEK - 1) * day), block(*clean)
    w = w[w["mad_mm"].notna()]
    if len(w) < MIN_NIGHTS or len(c) < MIN_REF_NIGHTS:
        return None
    ms = [m for m in dict.fromkeys([*DOMAINS["heart"], *DOMAINS["frag"], *WATCH]) if m in f]
    X, days, k = f[ms].astype(float), f.index, len(w)
    rng = np.random.default_rng(seed)
    first = days[0] + length + gap
    rows, starts = [], 0
    for st in pd.date_range(first, pre_end - (WEEK - 1) * day):
        pw, pc = X.loc[st:st + (WEEK - 1) * day], X.loc[st - gap - length:st - gap]
        if len(pw) < k or len(pc) < MIN_REF_NIGHTS:
            continue
        starts += 1
        v, ref = pw.to_numpy(), np.nanmean(pc.to_numpy(), axis=0)
        for _ in range(DRAWS):     # same number for every placebo week, so each weighs the same
            rows.append(np.nanmean(v[rng.choice(len(v), k, replace=False)], axis=0) - ref)
    out = dict(week=week.strftime("%Y-%m-%d"), n=k, placebo_weeks=starts, independent=starts // WEEK, domains={}, watch={})
    if starts < MIN_PLACEBO:
        return out
    P = pd.DataFrame(rows, columns=ms)
    dev = X.loc[w.index].mean() - X.loc[c.index].mean()
    mu, sd = P.mean(), P.std().replace(0, np.nan)
    for name, sg in DOMAINS.items():
        cols = [m for m in sg if m in ms and pd.notna(dev[m])]
        if not cols:
            continue
        s = pd.Series({m: sg[m] for m in cols})
        z = float(((dev[cols] - mu[cols]) / sd[cols] * s).mean())
        pz = ((P[cols] - mu[cols]) / sd[cols] * s).mean(axis=1).dropna()
        good, floor = float((pz <= z).mean()), 1 / max(1, out["independent"])
        out["domains"][name] = dict(z=round(z, 2), as_good=round(good, 3),
                                    verdict="unusually good" if max(good, floor) <= UNUSUAL else
                                            "unusually poor" if max(1 - good, floor) <= UNUSUAL else "ordinary")
    for m, sg in WATCH.items():
        if m in ms and pd.notna(dev[m]) and pd.notna(sd[m]):
            out["watch"][m] = dict(z=round(float((dev[m] - mu[m]) / sd[m] * sg), 2),
                                   as_good=round(float((P[m].dropna() * sg <= dev[m] * sg).mean()), 3))
    return out


def same_month_last_year(f: pd.DataFrame, week: pd.Timestamp) -> tuple[str, pd.DataFrame]:
    """Usable nights in the calendar month of the week's middle day, one year earlier."""
    p = ((week + pd.Timedelta(days=WEEK // 2)) - pd.DateOffset(years=1)).to_period("M")
    return str(p), f[f.index.to_period("M") == p]


def report(n: pd.DataFrame, clean: tuple, start: pd.Timestamp, trial_start: pd.Timestamp) -> dict:
    """All-nights and unflagged views of every device week, plus weekly means. `n` needs `add_features`."""
    n = n.sort_index()
    weeks = device_weeks(n, start)
    if not weeks:
        return {"skip": "no device nights after the washout yet"}
    usable = pd.Series(True, index=n.index)
    for c in BAD_FLAGS:
        usable &= ~_flag(n, c)
    f = n[usable].copy()
    sig = [c for c in SIGNAL_COLS if c in f]
    f[sig] = f[sig].astype(float).mask(_flag(f, "ppg_low_validity"))
    pre_end = min(trial_start, clean[1] + pd.Timedelta(days=1)) - pd.Timedelta(days=1)
    views = {"all": f, "unflagged": f[~_flag(f, "is_step_confounded")]}
    out = {"baseline": [d.strftime("%Y-%m-%d") for d in clean]}
    for v, d in views.items():
        out[v] = [r for w in weeks if (r := score_week(d, w, clean, pre_end)) is not None]
    chance = {}
    for name in DOMAINS:
        p = [max(r["domains"][name]["as_good"], 1 / max(1, r["independent"]))   # each week's own resolution
             for r in out["all"] if name in r["domains"]]
        if p:   # Bonferroni: chance that the best of this many ordinary weeks looks this good
            chance[name] = round(min(1.0, min(p) * len(p)), 3)
    out["best_week_chance"] = chance
    out["watch"] = {}
    worn = f[f["mad_mm"].notna()]      # device-week means use device nights only, like score_week
    for r in out["all"]:
        w = pd.Timestamp(r["week"])
        month, prior = same_month_last_year(f, w)
        prior = prior if len(prior) >= MIN_PRIOR_NIGHTS else prior.iloc[:0]
        rnd = lambda s, m: None if pd.isna(x := s[m].mean()) else round(float(x), 3 if m.endswith("_ln") else 1)
        out["watch"][r["week"]] = dict(last_year=month, last_year_n=len(prior), metrics={
            m: dict(week=rnd(worn.loc[w:w + pd.Timedelta(days=WEEK - 1)], m), clean=rnd(f.loc[clean[0]:clean[1]], m),
                    last_year=rnd(prior, m), **r["watch"][m]) for m in r["watch"]})
    show = [m for m in SHOW if m in n]
    means = {"clean": f.loc[clean[0]:clean[1], show].mean()}
    for w in weeks:
        means[w.strftime("%Y-%m-%d")] = worn.loc[w:w + pd.Timedelta(days=WEEK - 1), show].mean()
    out["means"] = {k: {m: None if pd.isna(x) else round(float(x), 1) for m, x in s.items()} for k, s in means.items()}
    return out


def _share(d: dict, independent: int) -> str:
    floor = 1 / max(1, independent)
    return f"<{floor:.0%}" if d["as_good"] < floor else f"{d['as_good']:.0%}"


def weekly_line(r: dict) -> str:
    if not isinstance(r, dict):
        return ""
    if "error" in r:
        return f"weekly: ERROR {r['error']}"
    if r.get("skip"):
        return f"weekly: {r['skip']}"
    parts = []
    for w in r["all"][-LINE_WEEKS:]:
        ds = ", ".join(f"{k} {d['z']:+.1f} ({_share(d, w['independent'])})" for k, d in w["domains"].items())
        parts.append(f"{w['week'][5:]} n={w['n']} " + (ds or "too few pre-device weeks"))
    if not parts:
        return f"weekly: no device week with {MIN_NIGHTS}+ nights yet"
    return ("weekly z vs pre-device weeks, + = worse (share of them as good; all nights): " + "; ".join(parts)
            + " — descriptive, season not removed")


def watch_line(r: dict) -> str:
    """Latest scored week, metric by metric: week mean / clean mean / same month last year."""
    if not r.get("watch"):
        return ""
    wk, v = list(r["watch"].items())[-1]
    num = lambda x, m: "-" if x is None else f"{x:+.2f}" if m.endswith("_ln") else f"{x:g}"
    ms = ", ".join(f"{WATCH_SHORT[m]} " + "/".join(num(d[k], m) for k in ("week", "clean", "last_year"))
                   for m, d in v["metrics"].items())
    return f"weekly watch {wk[5:]} (week/clean/{v['last_year']}): {ms}" if ms else ""


def weekly_lines(r: dict) -> list[str]:
    return [ln for ln in (weekly_line(r), watch_line(r) if isinstance(r, dict) else "") if ln]


def format_text(r: dict) -> str:
    if r.get("skip"):
        return weekly_line(r)
    L = [f"Device weeks vs clean baseline {r['baseline'][0]}..{r['baseline'][1]}, scored against pre-device weeks",
         "z: + = worse. as good: share of same-size pre-device weeks at least this good.", ""]
    for v in ("all", "unflagged"):
        L.append(f"{v} nights:")
        for w in r[v]:
            ds = "; ".join(f"{k} {d['z']:+.2f}, as good {_share(d, w['independent'])}, {d['verdict']}"
                           for k, d in w["domains"].items())
            L.append(f"  week of {w['week']} n={w['n']} (~{w['independent']} independent pre-device weeks): "
                     + (ds or "too few pre-device weeks"))
    for wk, v in r["watch"].items():
        t = pd.DataFrame(v["metrics"]).T.rename(columns={"z": "z (+ = worse)"})
        L += ["", f"Watched metrics, week of {wk} (last year = {v['last_year']}, n={v['last_year_n']}; chosen after "
                  "seeing device nights, read as leads only):", t.to_string()]
    L += ["", "Weekly means (all nights):", pd.DataFrame(r["means"]).T.to_string(), "",
          "Chance that the best of these weeks looks this good by luck (at most): "
          + ", ".join(f"{k} {p:.0%}" for k, p in r["best_week_chance"].items()),
          "Descriptive (Tier 1): season, travel recovery and activity are not removed; no efficacy claim."]
    return "\n".join(L)


def section(n: pd.DataFrame) -> dict:
    """Entry point for checkin.py, given the nightly table."""
    from load_cache import load
    from subject import date, window
    start = max(date("trial_start"), window("post_travel_washout")[1] + pd.Timedelta(days=1))
    return report(add_features(n, load("sleep")), window("clean_pretravel_nasal"), start, date("trial_start"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    from build_nightly import build
    r = section(build())
    print(json.dumps(json_sanitize(r), indent=1, allow_nan=False) if a.json else format_text(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
