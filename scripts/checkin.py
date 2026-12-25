"""Daily / weekly check-in: one call after every sync.

    uv run python scripts/checkin.py              # compact summary (default)
    uv run python scripts/checkin.py --json       # full structured payload
    uv run python scripts/checkin.py --today 2020-01-31

Runs, each section independently (a failure in one is reported, not fatal):
  1. cache freshness: latest synced day per key endpoint and days behind today
  2. tag reminders (tag_check.missing_tags)
  3. schema audit flags over the recent window (audit_oura_schema.audit)
  4. context sync: SUBJECT_ACTIVE.md tables vs subject config (check_context_sync)
  5. snapshot: last nights of the nightly table with the clean-baseline median, trial night counts
  6. uars: UARS response scorecard on the current MAD setting (gate, symptoms, continuity, autonomic, direction;
     covariate-adjusted against the clean baseline; descriptive Tier 1, never an efficacy claim)
  7. factors: additive OLS covariate attribution (TIB, bedtime, 2-day activity, weekend vs unexplained residual)
     against the full clean nasal-spray baseline, plus matched-day jet-lag residuals within TRAVEL_GATE_DAYS
  8. latent: frozen latent factors + domain composites (scripts/latent_factors.py), median adjusted z on the
     current step; "not fitted" until the frozen file exists
  9. weekly: each fixed 7-night device week vs same-size pre-device weeks (scripts/weekly_shift.py), heart and
     fragmentation composites, so a good week followed by a poor one is not averaged away
Exit code is 0 unless the context is out of sync or its check fails (1). A live run posts one line to the agent
board; a replay (--today) or --json run posts only with --post.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Callable

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from masks import _flag, clean_mask as night_clean_mask, json_sanitize, steady_mask  # noqa: E402

ENDPOINTS = ("sleep", "daily_sleep", "daily_readiness", "daily_activity", "enhanced_tag")
# brief_wakes_30s and restless_periods: the ring's arousal proxies (30-s brief wakes, movement); not EEG arousals
SNAPSHOT_COLS = ("awake_min", "efficiency", "mid_wake_min", "late_wake_min", "brief_wakes_30s", "restless_periods",
                 "average_hrv", "lowest_hr", "rem_hr_surge")
SHORT = dict(awake_min="awake", efficiency="eff", mid_wake_min="mid_wake", late_wake_min="late_wake",
             brief_wakes_30s="brief_wk", restless_periods="restless", average_hrv="hrv", lowest_hr="low_hr",
             rem_hr_surge="rem_surge", rem_bout_surge_mean="bout_surge", tst_min="tst",
             hrv_h2_minus_h1_ln="h2-h1", hrv_last2h_minus_mid_ln="last2h")
SNAPSHOT_NIGHTS = 5
COMPACT_NIGHTS = 3       # nights shown in --compact (the JSON keeps SNAPSHOT_NIGHTS)
AUDIT_DAYS = 14
STALE_DAYS = 2
TRAVEL_GATE_DAYS = 14   # show the circadian stabilization line this long after a travel window ends
COMPACT_MAX_BYTES = 2800
UARS_NIGHTS = 7          # latest nights at the current setting the scorecard summarises
UARS_MIN_NIGHTS = 3      # fewer at the current setting: fall back to the last UARS_FALLBACK exposed nights
UARS_FALLBACK = 5
UARS_CONT = {"awake_min": False, "late_wake_min": False, "efficiency": True}   # metric: higher is better
UARS_AUTO = {"lowest_hr": False, "rem_hr_surge": False}
# shown next to the metrics above but never counted in the direction: they largely repeat them
UARS_CONT_SHOW = ("mid_wake_min", "tst_min")
UARS_AUTO_SHOW = ("rem_bout_surge_mean",)
UARS_PER_NIGHT = 3        # nights shown in the per-night autonomic line
UARS_PER_NIGHT_COLS = {"lowest_hr": 1, "rem_hr_surge": 1, "average_hrv": 1, "hrv_h2_minus_h1_ln": 2}  # col: decimals
UARS_FRAG = ("brief_wakes_30s", "restless_periods")                          # lower is better
DIRECTION_SD = 0.5       # |median adjusted z| beyond this counts as a move
FRAG_PCT = (25, 75)      # clean-baseline percentile band counted as flat
MIN_REF_NIGHTS = 10


def freshness(frames: dict[str, pd.DataFrame], today: pd.Timestamp) -> dict:
    out = {}
    for ep, df in frames.items():
        col = "day" if "day" in df else "start_day" if "start_day" in df else None
        if df is None or df.empty or col is None:
            out[ep] = dict(latest=None, days_behind=None, stale=True)
            continue
        latest = pd.to_datetime(df[col]).max().normalize()
        behind = int((today.normalize() - latest).days)
        out[ep] = dict(latest=latest.strftime("%Y-%m-%d"), days_behind=behind, stale=behind > STALE_DAYS)
    return out


def schema_flags(summary: dict) -> dict:
    """Compact the audit summary to what needs action."""
    s = summary.get("summary", summary)
    hyp = s.get("hypnogram", {})
    return dict(range=s.get("range"), long_sleep_nights=s.get("long_sleep_nights"),
                bedtime_edit_days=s.get("bedtime_edit_days", []),
                ppg_low_validity=s.get("ppg", {}).get("low_validity_nights(<80% bins)", []),
                ppg_missing=s.get("ppg", {}).get("missing_arrays", []),
                multi_long_sleep=s.get("days_with_multiple_long_sleep", []),
                changepoints=[f"{c.get('field')} {c.get('day', c.get('observed_by_fetch', ''))}: {c.get('from')} -> {c.get('to')}"
                              for c in s.get("changepoints", [])],
                hypnogram_ok=f"{hyp.get('nights_within_tolerance')}/{s.get('long_sleep_nights')}")


def snapshot(nightly: pd.DataFrame, clean_mask: pd.Series | None = None, nights: int = SNAPSHOT_NIGHTS) -> dict:
    cols = [c for c in SNAPSHOT_COLS if c in nightly]
    last = nightly.sort_index().tail(nights)
    rows = []
    for day, r in last.iterrows():
        row = {"day": pd.Timestamp(day).strftime("%Y-%m-%d")}
        for c in ("regime", "mad_mm", "groggy", "energy"):
            if c in r and pd.notna(r[c]):
                row[c] = r[c] if not isinstance(r[c], float) else round(float(r[c]), 1)
        row.update({c: (None if pd.isna(r[c]) else round(float(r[c]), 1)) for c in cols})
        if "late_workout" in r and pd.notna(r["late_workout"]) and bool(r["late_workout"]):
            gap = r.get("workout_to_bed_h")
            row["late_workout_h"] = None if pd.isna(gap) else round(float(gap), 1)
        from build_nightly import WAKE_REASON_FLAGS
        wake = [k for k, f in WAKE_REASON_FLAGS.items() if f"tag_{f}" in r and pd.notna(r[f"tag_{f}"]) and bool(r[f"tag_{f}"])]
        if wake:
            row["wake_reasons"] = wake
        rows.append(row)
    base = {}
    if clean_mask is not None and clean_mask.any():
        ref = nightly[clean_mask.reindex(nightly.index, fill_value=False)]
        base = {c: round(float(ref[c].median()), 1) for c in cols if ref[c].notna().any()}
    trial = {}
    if "mad_night" in nightly:
        exp = _flag(nightly, "mad_night")
        trial = dict(exposed=int(exp.sum()), adaptation=int((exp & _flag(nightly, "is_mad_adaptation")).sum()),
                     steady_clean=int(steady_mask(nightly).sum()), steady_total=int(steady_mask(nightly, flagged=True).sum()))
        mm = nightly.loc[exp, "mad_mm"].dropna() if "mad_mm" in nightly else pd.Series(dtype=float)
        if len(mm):
            trial["current_mm"] = float(mm.iloc[-1])
    return dict(nights=rows, clean_median=base, trial=trial)


def power_summary(rep: dict) -> dict:
    """Steady-state nights so far and nights still needed for a +/-0.5 SD (ACF-adjusted) comparison. With a
    confirm_start the counts are primary-test nights, as in the uars gate."""
    out = {"steady_n": rep.get("steady_nights_clean")}
    if rep.get("primary"):
        out["primary"] = rep["primary"]
    for m, d in (rep.get("metrics") or {}).items():
        cur = d.get("current") or {}
        out[m] = dict(mde_sd=cur.get("mde_sd"), more_for_half_sd=cur.get("more_nights_for_half_sd"))
    return out


def circadian_summary(nightly, clean_window, travel_end, today, stabilized_fn, days: int = TRAVEL_GATE_DAYS) -> dict:
    """Stabilization gate only within `days` of the end of a travel window; otherwise {'skip': True}."""
    if travel_end is None or not (0 <= (pd.Timestamp(today) - pd.Timestamp(travel_end)).days <= days):
        return {"skip": True}
    return stabilized_fn(nightly, clean_window)


def _r(x, nd: int = 2):
    return None if x is None or pd.isna(x) else round(float(x), nd)


def _power_label(steady: int) -> str:
    return "anecdotal" if steady < 7 else "preliminary" if steady < 14 else "adjusted"


def uars_scorecard(n: pd.DataFrame, clean_mask: pd.Series, circadian: dict | None = None,
                   nights: int = UARS_NIGHTS, baselines: dict | None = None,
                   confirm_start: pd.Timestamp | None = None) -> dict:
    """UARS response layers on the current MAD setting: gate, daytime symptoms, continuity/fragmentation and
    autonomic/HR curve, each against the clean baseline (time in bed, prior-day kcal and weekend adjusted
    where a model applies), plus a one-line descriptive direction. Tier 1 only: no efficacy claim.
    The power gate counts primary-test nights (clean steady nights from `confirm_start`), or `steady_clean` when no
    start is configured; `steady_total` also counts flagged nights.
    `baselines`: pre-device symptom totals from the subject config, {"isi": {"value": 12, "when": "2020-06"}}."""
    from build_nightly import jaw_alert
    if n is None or n.empty or "mad_mm" not in n or not n["mad_mm"].notna().any():
        return {"skip": "no device nights yet"}
    n = n.sort_index()
    exp = n[n.mad_mm.notna()]
    mm = float(exp.mad_mm.iloc[-1])
    cur = exp[exp.mad_mm == mm]
    adapt = _flag(cur, "is_mad_adaptation")
    steady_total, steady = int(steady_mask(cur, flagged=True).sum()), int(steady_mask(cur).sum())
    from trial_power import CONFIRM_NIGHTS, confirmatory_sets
    confirm = None if confirm_start is None else len(confirmatory_sets(n, confirm_start)["primary"])
    gated = steady if confirm is None else confirm
    pool, basis = cur[~_flag(cur, "is_step_confounded")], f"{mm:g} mm"
    if len(pool) < UARS_MIN_NIGHTS:
        pool, basis = exp[~_flag(exp, "is_step_confounded")].tail(UARS_FALLBACK), "recent exposed"
    sel = pool.tail(nights)
    ref = n[clean_mask.reindex(n.index, fill_value=False).astype(bool)]
    stab = None if not isinstance(circadian, dict) or "stabilized" not in circadian else bool(circadian["stabilized"])
    gate = dict(mm=mm, nights=len(sel), basis=basis, steady_clean=steady, steady_total=steady_total, adaptation=int(adapt.sum()),
                circadian_stabilized=stab, power=_power_label(gated))
    if confirm is not None:
        gate["primary"] = dict(n=confirm, target=CONFIRM_NIGHTS, start=pd.Timestamp(confirm_start).strftime("%Y-%m-%d"))

    empty = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    since = n.index.max() - pd.Timedelta(days=6)
    sym = {}
    for c in ("groggy", "energy"):
        s = n[c].dropna() if c in n else empty
        wk = s[s.index >= since]
        sym[c] = None if s.empty else dict(latest=_r(s.iloc[-1]), median_7d=_r(wk.median()) if len(wk) else None)
    for c in ("ess", "isi"):
        s = n[c].dropna() if c in n else empty
        sym[c] = None if s.empty else dict(value=float(s.iloc[-1]), day=pd.Timestamp(s.index[-1]).strftime("%Y-%m-%d"))
        if len(s) > 1:
            sym[c].update(vs_last=float(s.iloc[-1] - s.iloc[-2]))
        base = (baselines or {}).get(c)
        if len(s) and base:
            sym[c].update(vs_pre_device=float(s.iloc[-1] - base["value"]), pre_device_when=base.get("when"))
    jaw = n["jaw"] if "jaw" in n else empty
    ja = jaw_alert(jaw)
    sym["jaw"] = dict(latest=ja["latest"], step_max=_r(jaw.reindex(cur.index).max()) if len(jaw) else None,
                      alert=ja["alert"], reason=ja["reason"])

    def adjusted(cols):
        from mad_trial import adjusted_deviation
        delta, z = {}, {}
        for c in cols:
            if c in n and ref[c].notna().sum() >= MIN_REF_NIGHTS and sel[c].notna().any():
                d = adjusted_deviation(ref, sel, c)
                delta[c], z[c] = _r(d.adj_delta.median(), 1), _r(d.adj_z.median())
        return delta, z

    cd, cz = adjusted([*UARS_CONT, *UARS_CONT_SHOW])
    cont = dict(adj_delta=cd, adj_z=cz)
    for c in UARS_FRAG:
        s, r = (sel[c].dropna(), ref[c].dropna()) if c in n else (empty, empty)
        med = s.median() if len(s) else None
        pct = None if med is None or r.empty else round(float(((r < med).mean() + 0.5 * (r == med).mean()) * 100))
        cont[c] = dict(latest=_r(s.iloc[-1], 1) if len(s) else None, median=_r(med, 1), clean_pct=pct)

    ad, az = adjusted([*UARS_AUTO, *UARS_AUTO_SHOW])
    auto = dict(adj_delta=ad, adj_z=az, hrv_floor_ms=None, hrv_floor_clean_p10=None,
                hrv_h2_minus_h1_ln=None, hrv_h2_minus_h1_ln_clean=None,
                hrv_last2h_minus_mid_ln=None, hrv_last2h_minus_mid_ln_clean=None)
    if "average_hrv" in n:
        # three consecutive usable nights: one flagged or low-signal night must not drag its neighbours' floor
        usable = ~_flag(n, "is_step_confounded") & ~_flag(n, "ppg_low_validity")
        roll = n["average_hrv"].where(usable).rolling(3, min_periods=3).mean()
        last5 = roll.reindex(sel.index).tail(5).dropna()
        auto["hrv_floor_ms"] = _r(last5.min(), 1) if len(last5) else None
        auto["hrv_floor_clean_p10"] = _r(roll.reindex(ref.index).dropna().quantile(0.10), 1) if len(ref) else None
    for c in ("hrv_h2_minus_h1_ln", "hrv_last2h_minus_mid_ln"):
        if c in n:
            auto[c], auto[f"{c}_clean"] = _r(sel[c].median(), 3), _r(ref[c].median(), 3)
    auto["per_night"] = per_night_autonomic(ref, sel.tail(UARS_PER_NIGHT))

    def layer(zs: dict, hib: dict, extra=()):
        up, down = [], []
        for c, z in zs.items():
            if z is None or c not in hib:
                continue
            signed = z if hib[c] else -z
            (up if signed > DIRECTION_SD else down if signed < -DIRECTION_SD else []).append(SHORT.get(c, c))
        for name, good in extra:
            (up if good else down).append(name)
        return ("better" if up and not down else "worse" if down and not up else "mixed" if up else "flat"), up, down

    frag = [(SHORT.get(c, c), cont[c]["clean_pct"] < FRAG_PCT[0]) for c in UARS_FRAG
            if cont[c]["clean_pct"] is not None and not FRAG_PCT[0] <= cont[c]["clean_pct"] <= FRAG_PCT[1]]
    hrv = []
    if auto["hrv_floor_ms"] is not None and auto["hrv_floor_clean_p10"] is not None \
            and auto["hrv_floor_ms"] < auto["hrv_floor_clean_p10"]:
        hrv = [("hrv_floor", False)]
    parts = []
    for name, (v, up, down) in (("continuity", layer(cz, UARS_CONT, frag)), ("autonomic", layer(az, UARS_AUTO, hrv))):
        det = ", ".join([f"+{x}" for x in up] + [f"-{x}" for x in down])
        parts.append(f"{name} {v}" + (f" ({det})" if det else ""))
    parts.append("symptoms " + ("JAW ALERT" if ja["alert"] else _symptom_change(sym)))
    caveat = gated < 7 or stab is False  # None: no travel gate applies
    direction = "; ".join(parts) + (" — still adapting / unstabilized — not interpretable yet" if caveat else "")
    return dict(gate=gate, symptoms=sym, continuity=cont, autonomic=auto, direction=direction)


def _symptom_change(sym: dict) -> str:
    """ESS / ISI change (- = better) since the last rating, and against a pre-device total where one is on file."""
    diff = lambda k: ", ".join(f"{c.upper()} {sym[c][k]:+g}" for c in ("ess", "isi") if sym.get(c) and k in sym[c])
    parts = [f"{diff(k)} vs {label}" for k, label in (("vs_last", "last"), ("vs_pre_device", "pre-device")) if diff(k)]
    return ", ".join(parts) if parts else "no ESS/ISI change to show yet"


def per_night_autonomic(ref: pd.DataFrame, sel: pd.DataFrame) -> dict:
    """Adjusted deviation (observed - expected from the clean-baseline model) for each selected night,
    per autonomic metric. Single nights are noise-level: descriptive only."""
    from mad_trial import adjusted_deviation
    out = {pd.Timestamp(d).strftime("%Y-%m-%d"): {} for d in sel.index}
    for c, dp in UARS_PER_NIGHT_COLS.items():
        if c not in sel or c not in ref or ref[c].notna().sum() < MIN_REF_NIGHTS:
            continue
        d = adjusted_deviation(ref, sel, c).adj_delta
        for day, v in d.items():
            if pd.notna(v):
                out[pd.Timestamp(day).strftime("%Y-%m-%d")][c] = round(float(v), dp)
    return out


def uars_lines(u: dict) -> list[str]:
    if not isinstance(u, dict):
        return []
    if "error" in u:
        return [f"uars: ERROR {u['error']}"]
    if u.get("skip"):
        return [f"uars: {u['skip']}"]
    g, s, c, a = u["gate"], u["symptoms"], u["continuity"], u["autonomic"]
    circ = {True: "stabilized", False: "not stabilized", None: "n/a"}[g["circadian_stabilized"]]
    p = g.get("primary")
    test = "" if p is None else f"main test {p['n']}/{p['target']} from {p['start'][5:]}; "
    L = [f"uars gate: {test}{g['mm']:g} mm ({g['nights']} nights, {g['basis']}); steady {g['steady_clean']} clean ({g['steady_total']} total), "
         f"adapting {g['adaptation']}; circadian {circ}; {g['power']}"]
    rate = lambda k: "-" if s[k] is None else f"{s[k]['latest']:g} (7d {s[k]['median_7d']})"
    j = s["jaw"]
    jaw = "-" if j["latest"] is None else f"{j['latest']:g} (step max {j['step_max']})"
    if j["alert"]:
        jaw += f" JAW ALERT, stop-rule criterion met: {j['reason']}"
    total = lambda k: "-" if s.get(k) is None else f"{s[k]['value']:g} ({s[k]['day'][5:]})"
    L.append(f"uars symptoms: groggy {rate('groggy')}, energy {rate('energy')}, ESS {total('ess')}, ISI {total('isi')}, jaw {jaw}")
    sg = lambda v: "-" if v is None else f"{v:+g}"
    frag = ", ".join(f"{SHORT.get(k, k)} {c[k]['latest']}/{c[k]['median']} (clean p{c[k]['clean_pct']})"
                     for k in UARS_FRAG if c[k]["median"] is not None)
    L.append("uars continuity adjΔ: " + ", ".join(f"{SHORT.get(k, k)} {sg(v)}" for k, v in c["adj_delta"].items())
             + (f"; last/med {frag}" if frag else ""))
    h = "-" if a["hrv_floor_ms"] is None else f"{a['hrv_floor_ms']} ms (clean p10 {a['hrv_floor_clean_p10']})"
    L.append("uars autonomic adjΔ: " + ", ".join(f"{SHORT.get(k, k)} {sg(v)}" for k, v in a["adj_delta"].items())
             + f"; HRV 3n floor {h}; h2-h1 ln {sg(a['hrv_h2_minus_h1_ln'])} (clean {sg(a['hrv_h2_minus_h1_ln_clean'])}), "
             f"last2h {sg(a['hrv_last2h_minus_mid_ln'])} (clean {sg(a['hrv_last2h_minus_mid_ln_clean'])})")
    pn = a.get("per_night") or {}
    if pn:
        cols = list(UARS_PER_NIGHT_COLS)
        heads = "/".join(SHORT.get(k, k) for k in cols)
        L.append(f"uars per-night adjΔ ({heads}): " + "; ".join(
            f"{d[5:]} " + "/".join(sg(v.get(k)) for k in cols) for d, v in pn.items()))
    L.append(f"uars direction: {u['direction']}")
    return L


def factors_lines(f: dict) -> list[str]:
    if not isinstance(f, dict):
        return []
    if "error" in f:
        return [f"factors: ERROR {f['error']}"]
    if f.get("skip"):
        return [f"factors: {f['skip']}"]
    ms = f.get("metrics") or {}
    parts = []
    for k, label, unit in (("awake_min", "awake", "m"), ("lowest_hr", "low_hr", "")):
        d = ms.get(k)
        if not d:
            continue
        parts.append(
            f"{label} {d['total_shift']:+.1f}{unit} "
            f"(tib {d['tib']:+.1f}, bed {d['bedtime']:+.1f}, act {d['activity']:+.1f}, "
            f"resid {d['residual']:+.1f}; R2={d['r2']:.2f})"
        )
    L = [f"factors ({f['basis']}, n={f['n_target']} vs {f['n_ref']}n): " + "; ".join(parts)] if parts else []
    jl = f.get("jetlag") or {}
    if isinstance(jl, dict) and not jl.get("skip") and jl.get("metrics"):
        jm = jl["metrics"]
        jparts = []
        for k, label, unit in (("awake_min", "awake", "m"), ("lowest_hr", "low_hr", "")):
            if k in jm:
                jparts.append(f"{label} {jm[k]['outbound_resid']:+.1f} vs {jm[k]['return_resid']:+.1f}{unit}")
        if jparts:
            L.append(f"factors jetlag {jl['day_range']} resid (out no-MAD vs ret): " + "; ".join(jparts))
    return L


def board_summary(r: dict) -> str:
    """One-line check-in digest for the agent board (<= agent_board.SUMMARY_MAX)."""
    parts = [r.get("today", "?")]
    t = r.get("tags")
    if isinstance(t, dict) and t.get("message"):
        parts.append("tags complete" if t["message"].startswith("Tags complete") else "tags missing")
    c = r.get("context")
    if isinstance(c, dict) and "error" in c:
        parts.append("CONTEXT CHECK FAILED")
    elif isinstance(c, dict) and c.get("ok") is False:
        parts.append("CONTEXT OUT OF SYNC")
    u = r.get("uars")
    if isinstance(u, dict) and "gate" in u:
        g = u["gate"]
        parts.append(f"{g['mm']:g} mm steady {g['steady_clean']}/adapt {g['adaptation']} {g['power']}")
        if u.get("symptoms", {}).get("jaw", {}).get("alert"):
            parts.append("JAW ALERT")
        parts.append(u.get("direction", "").split(" — ")[0])
    lt = r.get("latent")
    if isinstance(lt, dict) and lt.get("scores"):
        parts.append("latent z " + " ".join(f"{k.replace('dom_', '')}{v['adj_z']:+.1f}"
                                            for k, v in lt["scores"].items()))
    s = "; ".join(p for p in parts if p)
    return s if len(s) <= 240 else s[:239] + "…"


def _section(fn: Callable[[], object]) -> object:
    try:
        return fn()
    except Exception as e:  # report and carry on: the check-in must always print something
        return {"error": f"{type(e).__name__}: {e}"}


def default_sources(today: pd.Timestamp) -> dict[str, Callable[[], object]]:
    """Real data sources. Tests pass their own instead."""
    from load_cache import load

    def nightly():
        from build_nightly import build
        return build()

    cache: dict = {}

    def get_nightly():
        if "n" not in cache:
            cache["n"] = nightly()
        return cache["n"]

    def tags():
        from build_nightly import dose_tags, rating_tags, mad_tags
        from tag_check import message, missing_tags
        t = load("enhanced_tag")
        miss = missing_tags(get_nightly().index, rating_tags(t), mad_tags(t).day, today, doses=dose_tags(t=t))
        fmt = lambda d: (f"{d[0]} {d[1]:%Y-%m-%d}" if isinstance(d, tuple) else d.strftime("%Y-%m-%d"))
        return dict(missing={k: [fmt(d) for d in v] for k, v in miss.items()}, message=message(miss))

    def schema():
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / ".agents/skills/oura-biometric-validator/scripts"))
        from _oura_io import load_endpoint
        from audit_oura_schema import audit
        sleep, _ = load_endpoint("sleep", None)
        start = (today - pd.Timedelta(days=AUDIT_DAYS)).strftime("%Y-%m-%d")
        _, rings = load_endpoint("ring_configuration", None)
        return schema_flags(audit(sleep, rings, start=start))

    def context():
        from check_context_sync import status
        return status()

    def snap():
        from subject import window
        n = get_nightly()
        return snapshot(n, night_clean_mask(n, window("clean_pretravel_nasal")))

    def power():
        from subject import window
        from mad_trial import CONFIRM_METRICS
        from trial_power import confirm_start, report
        return power_summary(report(get_nightly(), window("clean_pretravel_nasal"), list(CONFIRM_METRICS),
                                    start=confirm_start()))

    def circadian():
        from circadian_load import circadian_stabilized
        from subject import window
        return circadian_summary(get_nightly(), window("clean_pretravel_nasal"), window("travel")[1], today,
                                 circadian_stabilized)

    def uars():
        from circadian_load import circadian_stabilized
        from subject import CFG, window
        from trial_power import confirm_start
        n = get_nightly()
        clean = window("clean_pretravel_nasal")
        gate = circadian_summary(n, clean, window("travel")[1], today, circadian_stabilized)
        return uars_scorecard(n, night_clean_mask(n, clean), gate,
                              baselines=CFG.get("symptom_baselines"), confirm_start=confirm_start())

    def factors():
        from factor_decomp import baseline_mask, factor_summary
        from subject import date as subject_date, window
        n = get_nightly()
        ref = baseline_mask(n, mode="full_nasal")
        _, travel_end = window("travel")
        return factor_summary(
            n, ref, travel_end=travel_end,
            trip_out_day1=subject_date("trip_out_day1"),
            trip_return_day1=subject_date("trip_return_day1"),
            today=today, baseline_name="full_nasal",
            travel_gate_days=TRAVEL_GATE_DAYS, activity=load("daily_activity"),
        )

    def weekly():
        from weekly_shift import section
        return section(get_nightly())

    return dict(freshness=lambda: freshness({ep: load(ep) for ep in ENDPOINTS}, today), tags=tags,
                schema=schema, context=context, snapshot=snap, power=power, circadian=circadian,
                uars=uars, factors=factors, latent=lambda: __import__("latent_factors").checkin_section(get_nightly()),
                weekly=weekly)


def run(sources: dict[str, Callable[[], object]], today: pd.Timestamp) -> dict:
    out = {"today": today.strftime("%Y-%m-%d")}
    for name in ("freshness", "tags", "schema", "context", "snapshot", "power", "circadian", "uars", "factors",
                 "latent", "weekly"):
        if name in sources:
            out[name] = _section(sources[name])
        elif name not in ("power", "circadian", "uars", "factors", "latent", "weekly"):  # optional one-line sections
            out[name] = {"error": "not run"}
    return out


def compact(r: dict) -> str:
    L = [f"check-in {r['today']}"]
    f = r.get("freshness", {})
    if "error" in f:
        L.append(f"cache: ERROR {f['error']}")
    else:
        stale = [f"{k} {v['latest'] or 'none'}" for k, v in f.items() if v.get("stale")]
        latest = f.get("sleep", {}).get("latest")
        L.append(f"cache: sleep through {latest}" + (f"; stale: {', '.join(stale)}" if stale else "; all fresh"))
    t = r.get("tags", {})
    L.append("tags: " + (f"ERROR {t['error']}" if "error" in t else t.get("message", "").replace("\n", "\n  ")))
    s = r.get("schema", {})
    if "error" in s:
        L.append(f"schema: ERROR {s['error']}")
    else:
        flags = [f"{k}={v}" for k, v in s.items() if k in ("bedtime_edit_days", "ppg_low_validity", "ppg_missing",
                                                            "multi_long_sleep", "changepoints") and v]
        L.append(f"schema {s.get('range')}: " + ("; ".join(flags) or "no flags")
                 + f" (hypnogram match {s.get('hypnogram_ok')}; misses = aggregation gaps)")
    c = r.get("context", {})
    L.append("context sync: " + ("ERROR " + c["error"] if "error" in c else "OK" if c.get("ok")
                                 else "OUT OF SYNC: " + "; ".join(c.get("problems", []))))
    sn = r.get("snapshot", {})
    if "error" in sn:
        L.append(f"snapshot: ERROR {sn['error']}")
    elif sn.get("nights"):
        tr = sn.get("trial") or {}
        if tr:
            L.append("trial: " + ", ".join(f"{k} {v:g}" if isinstance(v, float) else f"{k} {v}" for k, v in tr.items()))
        cols = [c for c in SNAPSHOT_COLS if c in sn["nights"][-1]]
        L.append("night " + " ".join(f"{SHORT.get(c, c):>9}" for c in cols) + "   mm regime")
        for n in sn["nights"][-COMPACT_NIGHTS:]:
            vals = " ".join(f"{'-' if n.get(c) is None else n[c]:>9}" for c in cols)
            L.append(f"{n['day'][5:]:<5} {vals} {n.get('mad_mm', '-')!s:>4} {n.get('regime', '')}")
        if sn.get("clean_median"):
            L.append("clean " + " ".join(f"{sn['clean_median'].get(c, '-'):>9}" for c in cols) + "  (baseline median)")
        late = [n for n in sn["nights"][-COMPACT_NIGHTS:] if "late_workout_h" in n]
        if late:
            L.append("late workout (not adjusted): " + ", ".join(
                f"{n['day'][5:]} " + ("tagged" if n["late_workout_h"] is None else f"{n['late_workout_h']:g} h before bed")
                for n in late))
        wakes = [n for n in sn["nights"][-COMPACT_NIGHTS:] if n.get("wake_reasons")]
        if wakes:
            L.append("night wakes (tagged): " + ", ".join(f"{n['day'][5:]} " + "+".join(n["wake_reasons"]) for n in wakes))
    pw = r.get("power")
    if isinstance(pw, dict) and "error" in pw:
        L.append(f"power: ERROR {pw['error']}")
    elif isinstance(pw, dict):
        parts = []
        for m, v in pw.items():
            if isinstance(v, dict) and "mde_sd" in v:
                mde = "n/a" if v.get("mde_sd") is None else f"{v['mde_sd']:.2f} SD"
                parts.append(f"{SHORT.get(m, m)} MDE {mde}, +{v.get('more_for_half_sd')}")
        p = pw.get("primary")
        head = f"main test n={p['n']}/{p['target']}" if p else f"clean steady n={pw.get('steady_n')}"
        L.append(f"power: {head} (+ = nights for 0.5 SD); " + "; ".join(parts))
    cz = r.get("circadian")
    if isinstance(cz, dict) and "error" in cz:
        L.append(f"circadian: ERROR {cz['error']}")
    elif isinstance(cz, dict) and not cz.get("skip") and cz.get("latest_day"):
        rng = "NA" if cz.get("range_ms_3d_min") is None else f"{cz['range_ms_3d_min']:.0f}"
        L.append(f"circadian: {'stabilized' if cz['stabilized'] else 'not yet stabilized'} "
                 f"({cz['consecutive_ok']}/{cz['min_consec']}); midpoint {cz['delta_ms_min']:.0f} min off clean, "
                 f"3-night range {rng} min"
                 + (f" (limits {cz['max_drift_min']:.0f}/{cz['max_range_min']:.0f})" if cz.get("max_range_min") else ""))
    L.extend(uars_lines(r.get("uars")))
    L.extend(factors_lines(r.get("factors")))
    # a section that failed to import must not be imported again here, or the whole check-in would crash
    for name in ("latent", "weekly"):
        sec = r.get(name)
        if isinstance(sec, dict) and "error" in sec:
            L.append(f"{name}: ERROR {sec['error']}")
        elif sec is not None and name == "latent":
            from latent_factors import latent_line
            L.append(latent_line(sec))
        elif sec is not None:
            from weekly_shift import weekly_lines
            L.extend(weekly_lines(sec))
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Post-sync check-in")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--compact", action="store_true", help="concise summary (default)")
    g.add_argument("--json", action="store_true", help="full structured payload")
    ap.add_argument("--today", help="YYYY-MM-DD (default: today in the subject time zone)")
    ap.add_argument("--post", action="store_true", help="post to the agent board even with --today or --json")
    a = ap.parse_args(argv)
    today = pd.Timestamp(a.today) if a.today else pd.Timestamp.now(tz=__import__("subject").TZ).tz_localize(None).normalize()
    r = run(default_sources(today), today)
    print(json.dumps(json_sanitize(r), indent=1, default=str, allow_nan=False) if a.json else compact(r))
    if a.post or not (a.today or a.json):
        from agent_board import post_safe
        post_safe("checkin", board_summary(r), agent=os.environ.get("AGENT_NAME") or "checkin")
    ctx = r.get("context", {})
    return 1 if ctx.get("ok") is False or "error" in ctx else 0


if __name__ == "__main__":
    sys.exit(main())
