"""OSCAR CPAP × Oura cross-analysis: the five required workflows (context/cpap_oscar.md §5,
skill `.claude/skills/oscar-cpap-oura-analysis`).

    uv run python scripts/cpap_oura_analysis.py            # all five workflows
    uv run python scripts/cpap_oura_analysis.py 2 4        # only workflows 2 and 4

Every night is cited as `oura_wake_date (cpap_date)`. All findings are observations/hypotheses.
Limitation: the Oura API exposes SpO2 only as a nightly average (daily_spo2) and respiratory rate
only per night (average_breath) — per-event SpO2 dips and per-epoch breathing are not observable.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_nightly import build  # noqa: E402
from subject import CFG  # noqa: E402
from load_cache import load  # noqa: E402
from load_oscar import (classify_events, load_daily, load_epochs, load_events,  # noqa: E402
                        load_regimes, load_sessions, oura_epochs)

pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 40)
pd.set_option("display.max_rows", 200)

LEAK_REDLINE = 24.0
FLOW_LIM_SPIKE = 0.2


def label(d: pd.DataFrame) -> pd.Series:
    return d.oura_wake_date.dt.strftime("%Y-%m-%d") + " (" + d.cpap_date.dt.strftime("%m-%d") + ")"


def apap_sleep() -> pd.DataFrame:
    s = load("sleep")
    return s[(s.day >= CFG["dates"]["cpap_window_start"]) & (s.day <= CFG["dates"]["cpap_window_end"])]


def regime_of(daily: pd.DataFrame) -> pd.Series:
    out = pd.Series(np.nan, index=daily.index)
    for _, r in load_regimes().iterrows():
        a, b = [pd.Timestamp(x) for x in r.oura_wake_date_range.split(" to ")]
        out[(daily.oura_wake_date >= a) & (daily.oura_wake_date <= b)] = r.regime_index
    return out


def nightly_join() -> pd.DataFrame:
    d = load_daily()
    d["regime"] = regime_of(d)
    n = build()
    n["deep_pct"] = 100 * n.deep_min / n.tst_min
    n["rem_pct"] = 100 * n.rem_min / n.tst_min
    cols = ["sleep_score", "efficiency", "deep_pct", "rem_pct", "lowest_hr", "average_hrv", "awake_min", "tst_min"]
    return d.merge(n[cols], left_on="oura_wake_date", right_index=True, how="left")


def w1_regimes() -> None:
    print("\n## 1. Regime comparison (Oura metrics by CPAP settings phase; descriptive, tiny n)")
    j = nightly_join()
    used = j[j.cpap_used]
    reg = load_regimes().set_index("regime_index")[["settings_summary"]]
    g = used.groupby("regime")[["sleep_score", "efficiency", "deep_pct", "rem_pct", "lowest_hr", "average_hrv"]].mean().round(1)
    g.insert(0, "n_oura", used.groupby("regime").sleep_score.count())
    g.insert(0, "n_nights", used.groupby("regime").size())
    print(reg.join(g).to_string())
    for key, lab in [("epr_enabled", "EPR on"), ("mask_type", "mask")]:
        print(f"\nby {lab}:\n" + used.groupby(key)[["sleep_score", "efficiency", "deep_pct", "rem_pct", "lowest_hr", "average_hrv",
                                                     "str_cai", "flow_lim_p95"]].agg(["mean", "count"]).round(2).to_string())
    miss = j[j.cpap_used & j.sleep_score.isna()]
    if len(miss):
        print("CPAP nights without an Oura long_sleep summary:", list(label(miss)))


def w2_central() -> None:
    print("\n## 2. Central apnea context (Oura stage at exact event time)")
    ev = load_events()
    oe = oura_epochs(apap_sleep())
    c = classify_events(ev[ev.event_type == "Central Apnea"], oe)
    tab = pd.crosstab(c.event_context, c.oscar_enabled, margins=True)
    print(tab.to_string())
    print("\nOura stage at true-sleep centrals:", c[c.event_context == "true_sleep"].oura_stage.value_counts().to_dict())
    # HR/HRV response: event epoch vs median of 3 preceding epochs in the same Oura period
    oe = oe.sort_values("epoch_start").reset_index(drop=True)
    oe["hr_pre"] = oe.groupby("period_id").hr.transform(lambda x: x.shift(1).rolling(3, min_periods=2).median())
    oe["hrv_pre"] = oe.groupby("period_id").hrv.transform(lambda x: x.shift(1).rolling(3, min_periods=2).median())
    oe["d_hr"], oe["d_hrv"] = oe.hr - oe.hr_pre, oe.hrv - oe.hrv_pre
    hit = c.dropna(subset=["oura_grid_start"]).groupby("oura_grid_start").size()
    oe["n_central"] = oe.grid_start.map(hit).fillna(0) if len(hit) else 0
    asleep = oe[oe.stage.isin(["light", "deep", "rem"])]
    rows = []
    for lab, m in [("0 centrals", asleep.n_central == 0), ("1 central", asleep.n_central == 1),
                   ("≥2 centrals (cluster)", asleep.n_central >= 2)]:
        x = asleep[m]
        rows.append([lab, len(x), round(x.d_hr.mean(), 2), round(x.d_hrv.mean(), 2)])
    print("\nSleep epochs: ΔHR / ΔHRV vs 3-epoch pre-median:")
    print(pd.DataFrame(rows, columns=["epoch type", "n", "mean ΔHR (bpm)", "mean ΔHRV (ms)"]).to_string(index=False))
    print("SpO2: not testable per event (Oura API gives nightly SpO2 only).")


def mask_off_gaps() -> pd.DataFrame:
    """One row per gap ≥ 1 min between overnight sessions on nights with ≥ 5 sessions."""
    d = load_daily()
    frag = d[d.session_count_total >= 5]
    ses, ep = load_sessions(), load_epochs()
    oe = oura_epochs(apap_sleep())
    rows = []
    for _, n in frag.iterrows():
        s = ses[(ses.cpap_date == n.cpap_date) & ~ses.is_daytime_or_early_evening].sort_values("start_local")
        for (_, a), (_, b) in zip(s.iloc[:-1].iterrows(), s.iloc[1:].iterrows()):
            gap = (b.start_local - a.end_local).total_seconds() / 60
            if gap < 1:
                continue
            pre = ep[(ep.epoch_start_local >= a.end_local - pd.Timedelta(minutes=10)) & (ep.epoch_start_local < a.end_local)]
            during = oe[(oe.epoch_end > a.end_local) & (oe.epoch_start < b.start_local)]
            awake_frac = (during.stage == "awake").mean() if len(during) else np.nan
            trig = []
            if pre.leak_max_lpm.max() > LEAK_REDLINE: trig.append("leak")
            if pre.total_events.sum() >= 2: trig.append("events")
            if pre.flow_lim_max.max() > FLOW_LIM_SPIKE: trig.append("flowlim")
            if pre.pressure_max_cmh2o.max() >= n.press_p95_cmh2o: trig.append("pressure")
            strong = [t for t in trig if t != "pressure"]  # APAP routinely reaches its p95: weak alone
            kind = ("cpap_driven_candidate" if strong else "pressure_climb_only" if trig
                    else "brief_break" if gap <= 10 else "unexplained")
            rows.append([f"{n.oura_wake_date:%Y-%m-%d} ({n.cpap_date:%m-%d})", f"{a.end_local:%H:%M}", round(gap, 1),
                         a.oscar_enabled, round(awake_frac, 2) if pd.notna(awake_frac) else None,
                         ",".join(trig) or "-", kind])
    return pd.DataFrame(rows, columns=["night", "mask_off", "gap_min", "session_enabled", "oura_awake_frac",
                                       "pre_off_triggers", "class"])


def w3_mask_off() -> None:
    print("\n## 3. Mask-off fragmentation (nights with session_count_total ≥ 5)")
    t = mask_off_gaps()
    print(t.to_string(index=False))
    scored = t.dropna(subset=["oura_awake_frac"])
    print(f"gaps with Oura coverage: {len(scored)}/{len(t)}; mostly asleep (awake < 25%): "
          f"{(scored.oura_awake_frac < 0.25).sum()}; mostly awake (≥ 75%): {(scored.oura_awake_frac >= 0.75).sum()}")
    print("\nclass counts:", t["class"].value_counts().to_dict())


def w4_partial() -> None:
    print("\n## 4. Partial-night CPAP (str_duration_hr < 4.0 or skipped): CPAP-on vs unassisted")
    d = load_daily()
    part = d[(d.str_duration_hr < 4.0) | ~d.cpap_used]
    sl = apap_sleep()
    oe = oura_epochs(sl)
    ep = load_epochs().groupby("epoch_start_local", as_index=False).active_seconds.max()  # one row per bin
    oe = oe.merge(ep, left_on="grid_start", right_on="epoch_start_local", how="left")
    oe["cpap_on"] = oe.active_seconds.fillna(0) > 0
    rows, pooled = [], []
    for _, n in part.iterrows():
        x = oe[oe.day == n.oura_wake_date.strftime("%Y-%m-%d")]
        pooled.append(x)
        for on, g in x.groupby("cpap_on"):
            sleep = g[g.stage != "awake"]
            rows.append([f"{n.oura_wake_date:%Y-%m-%d} ({n.cpap_date:%m-%d})", round(n.str_duration_hr, 2),
                         "CPAP-on" if on else "unassisted", len(g) * 5,
                         round(100 * (g.stage == "awake").mean(), 1),
                         round(100 * (sleep.stage == "deep").mean(), 1) if len(sleep) else None,
                         round(100 * (sleep.stage == "rem").mean(), 1) if len(sleep) else None,
                         round(g.hr.mean(), 1), round(g.hrv.mean(), 1)])
    print(pd.DataFrame(rows, columns=["night", "cpap_hr", "window", "minutes", "awake %", "deep % of sleep",
                                      "rem % of sleep", "mean HR", "mean HRV"]).to_string(index=False))
    if not rows:
        print("no partial nights with Oura coverage")
        return
    allx = pd.concat(pooled)
    print("\nPooled (all partial nights):")
    for on, g in allx.groupby("cpap_on"):
        sleep = g[g.stage != "awake"]
        print(f"  {'CPAP-on' if on else 'unassisted':<10} {len(g) * 5:>5} min  awake {100 * (g.stage == 'awake').mean():.1f}%  "
              f"deep {100 * (sleep.stage == 'deep').mean():.1f}%  rem {100 * (sleep.stage == 'rem').mean():.1f}%  "
              f"HR {g.hr.mean():.1f}  HRV {g.hrv.mean():.1f}")
    t = pd.DataFrame(rows, columns=["night", "h", "w", "m", "a", "d", "r", "hr", "hrv"]).pivot(index="night", columns="w", values="hrv").dropna()
    if len(t) and {"CPAP-on", "unassisted"} <= set(t.columns):
        diff = t["CPAP-on"] - t["unassisted"]
        print(f"  paired HRV (CPAP-on minus unassisted) per night: median {diff.median():+.1f} ms, "
              f"{(diff > 0).sum()}/{len(diff)} nights higher on CPAP")
    print("Breathing regularity per window: not observable (Oura gives nightly average_breath only).")


def w5_sub_ahi() -> None:
    print("\n## 5. Sub-AHI disruptors (str_ahi < 5 and Oura efficiency < 80)")
    j = nightly_join()
    low = j[j.cpap_used & (j.str_ahi < 5) & (j.efficiency < 80)]
    ep = load_epochs()
    oe = oura_epochs(apap_sleep())
    aw = oe[oe.stage == "awake"].grid_start
    rows = []
    for _, n in low.iterrows():
        x = ep[ep.oura_wake_date == n.oura_wake_date]
        spikes = x[(x.flow_lim_max > FLOW_LIM_SPIKE) | (x.leak_max_lpm > LEAK_REDLINE) | (x.pressure_max_cmh2o >= n.press_p95_cmh2o + 1)]
        woke = sum(((aw > t) & (aw <= t + pd.Timedelta(minutes=10))).any() for t in spikes.epoch_start_local)
        rows.append([f"{n.oura_wake_date:%Y-%m-%d} ({n.cpap_date:%m-%d})", n.str_ahi, n.efficiency, n.flow_lim_max,
                     n.leak_max_lpm, n.press_max_cmh2o, len(spikes), woke])
    print(pd.DataFrame(rows, columns=["night", "AHI", "Oura eff", "flow_lim_max", "leak_max", "press_max",
                                      "spike epochs", "followed by Oura awake ≤10 min"]).to_string(index=False))


WORKFLOWS = {"1": w1_regimes, "2": w2_central, "3": w3_mask_off, "4": w4_partial, "5": w5_sub_ahi}

if __name__ == "__main__":
    print(f"# OSCAR × Oura cross-analysis (APAP trial, Oura days {CFG['windows']['apap_trial'][0]} → {CFG['windows']['apap_trial'][1]})")
    for k in (sys.argv[1:] or list(WORKFLOWS)):
        WORKFLOWS[k]()
