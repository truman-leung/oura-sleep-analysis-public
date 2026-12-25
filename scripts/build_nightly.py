"""Nightly analysis table: one row per Oura `day` (long_sleep only), with regime labels,
exclusion flags and covariates per AGENTS.md Sections 2.2, 3 and 5.

    from build_nightly import build
    nights = build()          # pandas DataFrame indexed by day (datetime64)
"""
from __future__ import annotations

import re
import sys
import zlib
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from load_cache import load  # noqa: E402
from subject import CFG, TZ as HOME_TZ, window, date as subject_date  # noqa: E402

D = pd.Timestamp

# Regime windows (inclusive, Oura wake-up `day`) come from the subject config (subject.py).
WINDOWS = {k: window(k) for k in CFG["windows"]}
NASAL_SPRAY_START = subject_date("nasal_spray_start")
ADAPTATION_NIGHTS = 7
SLEEP_COLS = ["type", "day", "time_in_bed", "average_hrv", "lowest_heart_rate", "average_heart_rate", "heart_rate",
              "sleep_phase_5_min", "sleep_phase_30_sec", "awake_time", "latency", "efficiency", "total_sleep_duration",
              "deep_sleep_duration", "rem_sleep_duration", "light_sleep_duration", "restless_periods",
              "average_breath", "hrv", "bedtime_start", "bedtime_end", "sleep_algorithm_version"]
LATE_WINDOW_MIN = 180  # "final 2-3 hours" of the sleep period (SUBJECT_ACTIVE §4, user trial brief)
EARLY_WINDOW_MIN = 180  # deep sleep in the first 3 h after sleep onset (deep is front-loaded)

# Night-level flag tags from the subject's MAD tagging schema (SUBJECT_ACTIVE §2), matched
# case-insensitively on custom_name or tag_type_code.
def _names_pattern(names: list[str]) -> str:
    """Regex matching exactly one of `names` (nothing at all when the list is empty)."""
    return "^(?:" + "|".join(re.escape(x.lower()) for x in names) + ")$" if names else r"(?!)"


FLAG_TAGS = {
    "mad_partial": r"^mad\s*partial$",
    "mad_jaw_sore": r"^mad\s*jaw\s*sore$",
    "mad_bite_off": r"^mad\s*bite\s*off$",
    # Device out at some point overnight and put back in (an event, not partial wear)
    "mad_out_overnight": r"^mad\s*(came|fell|popped)\s*out$|^mad\s*out$",
    "mad_teeth_sore": r"^mad\s*(teeth|tooth)\s*sore$",
    "jet_lag": r"^jet\s*lag$",
    "alcohol": r"^(alcohol|tag_sleep_alcohol)$",
    # Names live in the local config, never here; with none listed the flag is always False
    "recreational_drug": _names_pattern(CFG.get("recreational_drug_tags", [])),
    "late_meal": r"^(late\s*meal|tag_sleep_latemeal)$",
    "late_caffeine": r"^late\s*caffeine$",
    "congestion": r"^(congestion|nasal\s*flare|congestion\s*/\s*nasal\s*flare)$",
    # Nightly nasal spray: "nasal spray" or a product name listed in the config's nasal_spray_tags
    "nasal_spray": "^(?:" + "|".join([r"nasal\s*spray"] + [re.escape(x.lower()) for x in CFG.get("nasal_spray_tags", [])]) + ")",
    # Systemic: vaccine or illness (Step 1 Tier 2 triage); also flags the following night (VACCINE_ILLNESS_NIGHTS)
    "vaccine_or_illness": r"^(.*\bvaccin(e|ation)?\b.*|sick|ill|illness|fever|flu|cold|covid)$",
    # Wake reasons, logged on waking for the night just ended (outcomes, not confounders)
    "woke_thirsty": r"^(woke\s*)?thirst(y)?$",
    "woke_to_pee": r"^(woke\s*to\s*)?(pee|urinate|bathroom|nocturia)$",
    "woke_hungry": r"^(woke\s*)?hungry$",
    "woke_sore": r"^woke\s*sore$",
    # Exercise in the evening before the night (Oura's "late workout" tag or a custom one); logged before bed
    "late_workout": r"^(late\s*workout|tag_generic_late_workout)$",
    # Second wearable worn overnight for a cross-device bridge (device_bridge.py); logged on waking
    "second_device": r"^(garmin|second\s*device)(\s*worn)?$",
}
# Tagged reasons for a night wake, shown in the check-in (label -> FLAG_TAGS key); outcomes, never step-excluded.
WAKE_REASON_FLAGS = {"thirst": "woke_thirsty", "pee": "woke_to_pee", "hungry": "woke_hungry"}
# Confounders that drop a night from the per-step "clean" medians (user brief: jet lag, partial wear, major confounders).
STEP_EXCLUDE_FLAGS = ["mad_partial", "jet_lag", "alcohol", "recreational_drug", "late_meal", "late_caffeine", "congestion",
                      "vaccine_or_illness", "missed_dose"]
# Free-text comments on MAD tags (e.g. "MAD <n>mm" with the comment "sore teeth, took it out") also set flags.
# "taken out" alone is the morning removal, so only overnight phrasings count as the device being out.
COMMENT_FLAGS = {
    "mad_teeth_sore": r"\b(?:sore|tender|aching|ache|pain)",
    "mad_out_overnight": r"\b(?:had to take|took|came|fell|popped)\s+(?:it\s+)?out\b",
}
VACCINE_ILLNESS_NIGHTS = 2  # the tagged night and the next
# Flags the user reported in chat for nights that predate the tagging schema: {day: [flags]}.
USER_REPORTED_FLAGS = CFG.get("user_reported_flags", {})
# Daily medications the subject tags every day they take them (names live in the local config, never here).
# Once a name has been tagged, a day without its tag is a missed dose.
DAILY_DOSE_TAGS = CFG.get("daily_dose_tags", [])
# Late workout: a non-light Oura workout ending within this many hours of bedtime (or the late-workout tag).
# Descriptive only: too few such nights in any baseline to estimate an adjustment.
LATE_WORKOUT_HOURS = CFG.get("late_workout_hours", 6)
LIGHT_WORKOUTS = CFG.get("light_workout_activities", ["walking", "yoga"])
WORKOUT_LOOKBACK_H = 24


def _in(day: pd.Series, name: str) -> pd.Series:
    a, b = WINDOWS[name]
    return (day >= a) & (day <= b)


def _local_hours(ts: pd.Series) -> pd.Series:
    """Clock hour in the record's own local offset, unwrapped around midnight (23:00 → -1.0)."""
    h = ts.map(lambda s: pd.Timestamp(s).hour + pd.Timestamp(s).minute / 60 + pd.Timestamp(s).second / 3600)
    return h.where(h < 12, h - 24)


def _utc_offset_h(ts: pd.Series) -> pd.Series:
    """UTC offset in hours of each recorded time; NaN when it is missing or has no offset."""
    def off(s):
        o = None if pd.isna(s) else pd.Timestamp(s).utcoffset()
        return np.nan if o is None else o.total_seconds() / 3600
    return ts.map(off).astype(float)


def _with_cols(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Return df with every column in `cols` present (NaN-filled). load() returns a bare empty
    DataFrame for an endpoint with no cached rows, so callers must not assume columns exist."""
    df = df.copy()
    for c in cols:
        if c not in df.columns:
            df[c] = pd.Series(dtype=object) if df.empty else np.nan
    return df


def _hr_epoch_index(hr: dict, bedtime_start, n_epochs: int) -> tuple[np.ndarray, np.ndarray]:
    """Map each HR bin to a hypnogram epoch by absolute time (oura-biometric-validator references/data-access-and-preprocessing.md, rule 5):
    bin time = hr.timestamp + i * interval; epoch = floor((bin time - bedtime_start) / 300 s).
    Without bedtime_start (or an HR timestamp) both series are assumed to start together."""
    vals = np.array([np.nan if v is None else v for v in hr["items"]], dtype=float)
    step = float(hr.get("interval") or 300)
    offset = 0.0
    if pd.notna(bedtime_start) and hr.get("timestamp"):
        try:
            offset = (pd.Timestamp(hr["timestamp"]) - pd.Timestamp(bedtime_start)).total_seconds()
        except (ValueError, TypeError):
            offset = 0.0
    secs = offset + step * np.arange(len(vals))
    idx = np.floor(secs / 300.0).astype(int)
    ok = (idx >= 0) & (idx < n_epochs)
    return idx[ok], vals[ok]


def _nadir_pct(hr: dict | None) -> float:
    if not isinstance(hr, dict) or not hr.get("items"):
        return np.nan
    a = np.array([np.nan if v is None else v for v in hr["items"]], dtype=float)
    if np.all(np.isnan(a)):
        return np.nan
    return 100.0 * np.nanargmin(a) / max(len(a) - 1, 1)


MIN_REM_FOR_TRANSITIONS_MIN = 15
HRV_MIN_VALID_FRAC = 0.8
HRV_MIN_BINS = 3


def _hrv_within_night(hrv: dict | None, bedtime_start, ph: np.ndarray, first: int, last: int) -> dict:
    """hrv_h2_minus_h1_ln (Tier 1): median ln(RMSSD) in the second half of the sleep span (first -> last sleep
    epoch, split at its midpoint) minus the first half. hrv_rem_ms (Tier 2): median RMSSD over bins on Oura REM
    epochs. Bins are placed by timestamp + i * interval (_hr_epoch_index). NaN unless >= 80% of the HRV bins are
    valid (non-null, > 0) and each part has >= 3 bins."""
    out = dict(hrv_h2_minus_h1_ln=np.nan, hrv_rem_ms=np.nan)
    if not isinstance(hrv, dict) or not hrv.get("items"):
        return out
    raw = np.array([np.nan if v is None else v for v in hrv["items"]], dtype=float)
    if np.mean(np.isfinite(raw) & (raw > 0)) < HRV_MIN_VALID_FRAC:
        return out
    idx, v = _hr_epoch_index(hrv, bedtime_start, len(ph))
    ok = np.isfinite(v) & (v > 0)
    idx, v = idx[ok], v[ok]
    span = (idx >= first) & (idx <= last)
    mid = (first + last) / 2.0
    h1, h2 = v[span & (idx < mid)], v[span & (idx >= mid)]
    if len(h1) >= HRV_MIN_BINS and len(h2) >= HRV_MIN_BINS:
        out["hrv_h2_minus_h1_ln"] = float(np.median(np.log(h2)) - np.median(np.log(h1)))
    rem = v[ph[idx] == "3"]
    if len(rem) >= HRV_MIN_BINS:
        out["hrv_rem_ms"] = float(np.median(rem))
    return out


def night_shape(phases: str | None, hr: dict | None, bedtime_start=None, hrv: dict | None = None) -> dict:
    """Within-night continuity and REM heart-rate metrics from Oura's 5-min hypnogram
    ('1' deep, '2' light, '3' REM, '4' awake, starting at bedtime_start) and the HR series.
    HR bins are placed on hypnogram epochs by timestamp + i * interval relative to bedtime_start,
    never by array index (oura-biometric-validator references/data-access-and-preprocessing.md, rule 5); bedtime_start=None assumes a shared start.
    REM labels are Oura staging (Tier 2): use for within-subject trends only."""
    out = dict(late_wake_min=np.nan, wake_bouts=np.nan, late_wake_bouts=np.nan, longest_rem_min=np.nan,
               mid_wake_min=np.nan, longest_wake_min=np.nan, longest_wake_start_pct=np.nan,
               hrv_h2_minus_h1_ln=np.nan, hrv_rem_ms=np.nan, rem_wake_transitions_per_hr=np.nan,
               longest_deep_min=np.nan, deep_first3h_min=np.nan,
               rem_bouts=np.nan, mean_rem_bout_min=np.nan, rem_latency_min=np.nan, rem_last3h_min=np.nan,
               rem_hr_mean=np.nan, nrem_hr_median=np.nan, rem_hr_surge=np.nan,
               hr_nadir_bpm=np.nan, hr_nadir_after_onset_min=np.nan, hr_nadir_sleep_pct=np.nan,
               rem_bout_surge_mean=np.nan, rem_bout_surge_max=np.nan, rem_bout_surge_last=np.nan,
               rem_bouts_with_hr=np.nan, deep_hr_median=np.nan, light_hr_median=np.nan, deep_hr_dip=np.nan)
    if not isinstance(phases, str) or not phases:
        return out
    ph = np.array(list(phases))
    sleep_idx = np.flatnonzero(ph != "4")
    if not len(sleep_idx):
        return out
    first, last = sleep_idx[0], sleep_idx[-1]
    core = ph[first:last + 1]                      # sleep onset → final sleep epoch (WASO span)
    awake = core == "4"
    starts = np.flatnonzero(awake & ~np.r_[False, awake[:-1]])
    out["wake_bouts"] = float(len(starts))
    late0 = max(0, len(core) - LATE_WINDOW_MIN // 5)
    out["late_wake_min"] = float(awake[late0:].sum() * 5)
    out["late_wake_bouts"] = float((starts >= late0).sum())
    # Mid-night wake: WASO before the late window (late_wake_min + mid_wake_min = WASO epochs x 5), so a
    # long wake at 03:00 on an early night is not missed by the last-3-h window. Longest wake bout after
    # onset and where it starts, as % of the onset -> final-sleep span (0 = onset, 100 = final sleep epoch).
    out["mid_wake_min"] = float(awake[:late0].sum() * 5)
    # REM -> awake transitions per hour of REM (Tier 2, Oura staging), over the whole hypnogram
    rem_min = float((ph == "3").sum() * 5)
    if rem_min >= MIN_REM_FOR_TRANSITIONS_MIN:
        trans = int(((ph[:-1] == "3") & (ph[1:] == "4")).sum())
        out["rem_wake_transitions_per_hr"] = trans / (rem_min / 60.0)
    out.update(_hrv_within_night(hrv, bedtime_start, ph, first, last))
    a = np.r_[False, awake, False].astype(int)
    wedges = np.flatnonzero(np.diff(a))
    if len(wedges):
        wl = wedges[1::2] - wedges[::2]
        k = int(np.argmax(wl))
        out["longest_wake_min"] = float(wl[k] * 5)
        out["longest_wake_start_pct"] = float(100.0 * wedges[::2][k] / max(len(core) - 1, 1))
    else:
        out["longest_wake_min"] = 0.0
    rem = np.r_[False, core == "3", False].astype(int)
    edges = np.flatnonzero(np.diff(rem))
    out["longest_rem_min"] = float((edges[1::2] - edges[::2]).max() * 5) if len(edges) else 0.0
    # REM structure (Tier 2): bouts, mean bout length, latency from sleep onset (SNRIs can lengthen it),
    # and REM in the final 3 h (late waking truncates it).
    lens = (edges[1::2] - edges[::2]) * 5
    out["rem_bouts"] = float(len(lens))
    out["mean_rem_bout_min"] = float(lens.mean()) if len(lens) else np.nan
    out["rem_latency_min"] = float(edges[0] * 5) if len(edges) else np.nan
    out["rem_last3h_min"] = float((core[late0:] == "3").sum() * 5)
    # Deep (Tier 2, not PSG N3): longest unbroken bout, and minutes in the first 3 h after sleep onset.
    # Neither can be inflated just by a longer time in bed the way total deep minutes can.
    deep = np.r_[False, core == "1", False].astype(int)
    edges = np.flatnonzero(np.diff(deep))
    out["longest_deep_min"] = float((edges[1::2] - edges[::2]).max() * 5) if len(edges) else 0.0
    out["deep_first3h_min"] = float((core[:EARLY_WINDOW_MIN // 5] == "1").sum() * 5)
    if isinstance(hr, dict) and hr.get("items"):
        idx, h = _hr_epoch_index(hr, bedtime_start, len(ph))
        p = ph[idx]
        r, nr = h[p == "3"], h[np.isin(p, ["1", "2"])]
        r, nr = r[~np.isnan(r)], nr[~np.isnan(nr)]
        if len(nr):
            out["nrem_hr_median"] = float(np.median(nr))
        if len(r) and len(nr):
            out["rem_hr_mean"] = float(r.mean())
            out["rem_hr_surge"] = float(np.percentile(r, 90) - np.median(nr))  # REM HR peaks above NREM level
        # Deep-sleep HR dip: median HR in deep minus median HR in light (more negative = deeper vagal settling).
        dh, lh = h[p == "1"], h[p == "2"]
        dh, lh = dh[~np.isnan(dh)], lh[~np.isnan(lh)]
        if len(dh):
            out["deep_hr_median"] = float(np.median(dh))
        if len(lh):
            out["light_hr_median"] = float(np.median(lh))
        if len(dh) and len(lh):
            out["deep_hr_dip"] = float(np.median(dh) - np.median(lh))
        # HR nadir inside the sleep span (onset → final sleep epoch), timed from sleep onset.
        span = (idx >= first) & (idx <= last) & ~np.isnan(h)
        if span.any():
            k = int(np.argmin(np.where(span, h, np.inf)))
            out["hr_nadir_bpm"] = float(h[k])
            out["hr_nadir_after_onset_min"] = float((idx[k] - first) * 5)
            out["hr_nadir_sleep_pct"] = float(100.0 * (idx[k] - first) / max(last - first, 1))
        # Per-REM-bout surge: peak HR within each REM bout minus the night's NREM median.
        surges = rem_bout_surges(core, idx - first, h, out["nrem_hr_median"])
        out["rem_bouts_with_hr"] = float(len(surges))
        if surges:
            vals = [v for _, _, v in surges]
            out["rem_bout_surge_mean"] = float(np.mean(vals))
            out["rem_bout_surge_max"] = float(np.max(vals))
            out["rem_bout_surge_last"] = float(vals[-1])
    return out


CURVE_COLS = ["hr_slope_h1_bpm_per_h", "hr_slope_h2_bpm_per_h", "hrv_slope_h1_ln_per_h", "hrv_slope_h2_ln_per_h",
              "hr_onset_bpm", "hr_descent_90_min", "hr_rebound_last2h_bpm", "hr_rebound_last2h_slope",
              "hrv_last2h_minus_mid_ln"]
CURVE_MIN_VALID_FRAC = 0.8   # a series is usable with >= 80% valid bins in the sleep span ...
CURVE_MIN_POINTS = 24        # ... or >= 24 valid bins (2 h of 5-min data)
LAST_WINDOW_MIN = 120        # "final 2 h" for the late-night rebound
ONSET_WINDOW_MIN = 30        # "first 30 min" for the onset HR


def _series_minutes(series: dict | None, bedtime_start, onset_min: float) -> tuple[np.ndarray, np.ndarray]:
    """(minutes after sleep onset, value) for a 5-min Oura series, timed by timestamp + i * interval relative
    to bedtime_start (never by array index); None bins dropped."""
    if not isinstance(series, dict) or not series.get("items"):
        return np.array([]), np.array([])
    vals = np.array([np.nan if v is None else v for v in series["items"]], dtype=float)
    step = float(series.get("interval") or 300)
    offset = 0.0
    if pd.notna(bedtime_start) and series.get("timestamp"):
        try:
            offset = (pd.Timestamp(series["timestamp"]) - pd.Timestamp(bedtime_start)).total_seconds()
        except (ValueError, TypeError):
            offset = 0.0
    t = (offset + step * np.arange(len(vals))) / 60.0 - onset_min
    return t, vals


def _slope_per_h(t: np.ndarray, y: np.ndarray) -> float:
    ok = ~np.isnan(y)
    if ok.sum() < 3 or np.ptp(t[ok]) == 0:
        return np.nan
    return float(np.polyfit(t[ok] / 60.0, y[ok], 1)[0])


def curve_shape(phases: str | None, hr: dict | None, hrv: dict | None, bedtime_start=None) -> dict:
    """Overnight HR / HRV curve shape inside the sleep span (onset → final sleep epoch of the 5-min hypnogram;
    the whole series if there is no hypnogram). Halves, the 30-min onset window and the final 2 h are cut by
    time after sleep onset. A series with < 80% valid bins and < 24 valid bins gives NaN; a sleep span shorter
    than 4 h gives NaN for the final-2-h and middle-50% metrics. HRV is analysed as ln(RMSSD)."""
    out = {c: np.nan for c in CURVE_COLS}
    first, span = 0.0, None
    if isinstance(phases, str) and phases:
        ph = np.array(list(phases))
        sl = np.flatnonzero(ph != "4")
        if not len(sl):
            return out
        first, span = sl[0] * 5.0, (sl[-1] - sl[0] + 1) * 5.0

    def prep(series, log=False):
        t, v = _series_minutes(series, bedtime_start, first)
        if not len(t):
            return None
        end = span if span is not None else (t.max() + 5.0)
        keep = (t >= 0) & (t < end)
        t, v = t[keep], v[keep]
        if log:
            v = np.where(v > 0, np.log(np.where(v > 0, v, 1.0)), np.nan)
        n_ok = int((~np.isnan(v)).sum())
        if not len(v) or (n_ok / len(v) < CURVE_MIN_VALID_FRAC and n_ok < CURVE_MIN_POINTS):
            return None
        return t, v, end

    h = prep(hr)
    if h is not None:
        t, v, end = h
        half = end / 2.0
        out["hr_slope_h1_bpm_per_h"] = _slope_per_h(t[t < half], v[t < half])
        out["hr_slope_h2_bpm_per_h"] = _slope_per_h(t[t >= half], v[t >= half])
        onset = v[(t < ONSET_WINDOW_MIN) & ~np.isnan(v)]
        nadir = np.nanmin(v)
        if len(onset):
            out["hr_onset_bpm"] = float(np.median(onset))
            if out["hr_onset_bpm"] > nadir:
                thr = out["hr_onset_bpm"] - 0.9 * (out["hr_onset_bpm"] - nadir)
                hit = np.flatnonzero(v <= thr)
                if len(hit):
                    out["hr_descent_90_min"] = float(t[hit[0]])
        if end >= 2 * LAST_WINDOW_MIN:
            late = t >= end - LAST_WINDOW_MIN
            lv = v[late & ~np.isnan(v)]
            if len(lv) >= 3:
                out["hr_rebound_last2h_bpm"] = float(np.median(lv) - nadir)
                out["hr_rebound_last2h_slope"] = _slope_per_h(t[late], v[late])
    r = prep(hrv, log=True)
    if r is not None:
        t, v, end = r
        half = end / 2.0
        out["hrv_slope_h1_ln_per_h"] = _slope_per_h(t[t < half], v[t < half])
        out["hrv_slope_h2_ln_per_h"] = _slope_per_h(t[t >= half], v[t >= half])
        if end >= 2 * LAST_WINDOW_MIN:
            late = v[(t >= end - LAST_WINDOW_MIN) & ~np.isnan(v)]
            mid = v[(t >= 0.25 * end) & (t < 0.75 * end) & ~np.isnan(v)]
            if len(late) >= 3 and len(mid) >= 3:
                out["hrv_last2h_minus_mid_ln"] = float(np.median(late) - np.median(mid))
    return out


def rem_bout_surges(core: np.ndarray, epoch_idx: np.ndarray, hr: np.ndarray,
                    nrem_median: float) -> list[tuple[int, int, float]]:
    """(start epoch from sleep onset, length in epochs, peak HR − NREM median) for each REM bout that
    has at least one valid HR bin. epoch_idx are HR-bin epochs already relative to sleep onset."""
    if not np.isfinite(nrem_median):
        return []
    rem = np.r_[False, core == "3", False].astype(int)
    edges = np.flatnonzero(np.diff(rem))
    out = []
    for a, b in zip(edges[::2], edges[1::2]):
        v = hr[(epoch_idx >= a) & (epoch_idx < b)]
        v = v[~np.isnan(v)]
        if len(v):
            out.append((int(a), int(b - a), float(v.max() - nrem_median)))
    return out


MAD_EVENING_HOUR = 18  # a MAD tag logged from 18:00 on was logged at bedtime: it describes the next night
# Caffeine or coffee tags (Oura's generic ones or custom names) at or after this local hour flag the next night
# as late_caffeine, as does a custom "Late caffeine" tag. Morning coffee is the subject's routine, not a flag.
LATE_CAFFEINE_HOUR = 14
CAFFEINE_TAGS = r"^(tag_generic_caffeine|tag_generic_coffee|caffeine|coffee)$"
# A repeating daily coffee tag keeps its home clock time, so while away it shows at a shifted local hour
# (07:30 at home reads 14:30 at +02:00). The most common home-clock time among caffeine tags, if it repeats on at
# least ROUTINE_CAFFEINE_MIN days and is before LATE_CAFFEINE_HOUR, is the morning routine: never late.
ROUTINE_CAFFEINE_MIN = 7


def _home_clock(start_time) -> str | None:
    """HH:MM of a tag's recorded instant on the subject's home clock (config timezone)."""
    if start_time is None or pd.isna(start_time) or not str(start_time).strip():
        return None
    ts = pd.Timestamp(start_time)
    if ts.tzinfo is None:
        return ts.strftime("%H:%M")
    return ts.tz_convert(HOME_TZ).strftime("%H:%M")


def routine_caffeine_clock(times) -> str | None:
    """The daily routine's home-clock time (see ROUTINE_CAFFEINE_MIN), or None."""
    clocks = pd.Series([_home_clock(t) for t in times], dtype=object).dropna()
    if clocks.empty:
        return None
    top, n = clocks.value_counts().index[0], int(clocks.value_counts().iloc[0])
    return top if n >= ROUTINE_CAFFEINE_MIN and int(top[:2]) < LATE_CAFFEINE_HOUR else None


def tag_time(start_day, start_time) -> tuple[pd.Timestamp, float | None]:
    """(local calendar day, local hour) of a tag from its recorded time: Oura's start_time, the time saved on
    the tag (what the user set in the app), read in its own UTC offset, never converted to UTC. start_day is
    only the fallback when a tag has no start_time."""
    if start_time is not None and pd.notna(start_time) and str(start_time).strip():
        ts = pd.Timestamp(start_time)
        local = ts.tz_localize(None) if ts.tzinfo is None else ts.replace(tzinfo=None)
        return local.normalize(), local.hour + local.minute / 60
    return pd.to_datetime(start_day).normalize(), None


def all_workouts(oura: pd.DataFrame | None, apple_health: pd.DataFrame | None) -> pd.DataFrame:
    """Oura workouts plus Apple Health ones (watch workouts often never reach Oura). Duplicates
    across sources are harmless: only the latest end before each bedtime is used."""
    parts = [df[["activity", "end_datetime"]].assign(source=src)
             for src, df in (("oura", oura), ("apple_health", apple_health)) if df is not None and len(df)]
    if not parts:
        return pd.DataFrame(columns=["activity", "end_datetime", "source"])
    out = pd.concat(parts, ignore_index=True)
    out["end_datetime"] = pd.to_datetime(out.end_datetime, utc=True)
    return out


def _apple_health_workouts() -> pd.DataFrame | None:
    try:
        from load_apple_health import load_workouts
        return load_workouts()
    except (FileNotFoundError, ImportError):
        return None
    except (OSError, EOFError, ValueError, zlib.error) as e:  # truncated or corrupt cache (pandas parse errors are ValueErrors)
        print(f"warning: Apple Health workouts unreadable, using Oura workouts only ({type(e).__name__}: {e})", file=sys.stderr)
        return None


def workout_to_bed_hours(bedtimes: pd.Series, workouts: pd.DataFrame) -> pd.Series:
    """Hours from the end of the latest non-light workout (activity not in LIGHT_WORKOUTS) to each bedtime.
    bedtimes: tz-aware bedtime_start indexed by night; NaN when none ended in the WORKOUT_LOOKBACK_H before bed."""
    out = pd.Series(float("nan"), index=bedtimes.index, dtype=float)
    if workouts is None or workouts.empty or "end_datetime" not in workouts:
        return out
    w = workouts[~workouts.activity.astype(str).str.lower().isin([a.lower() for a in LIGHT_WORKOUTS])]
    ends = pd.to_datetime(w.end_datetime, utc=True).dropna().sort_values().dt.tz_convert(None).to_numpy()
    if not len(ends):
        return out
    for day, bed in bedtimes.items():
        if pd.isna(bed):
            continue
        b = pd.Timestamp(bed).tz_convert("UTC").tz_localize(None).to_datetime64()
        prev = ends[ends <= b]
        if len(prev):
            h = (b - prev[-1]) / pd.Timedelta(hours=1)
            out[day] = h if h <= WORKOUT_LOOKBACK_H else float("nan")
    return out


def mad_tag_day(start_day, start_time) -> pd.Timestamp:
    """Oura day of the night a MAD tag describes. MAD tags are logged on waking or just after midnight
    (start_day = that night's Oura day); one logged in the evening, from MAD_EVENING_HOUR on, was logged at
    bedtime and describes the night ending the next morning."""
    day, hour = tag_time(start_day, start_time)
    if hour is not None and hour >= MAD_EVENING_HOUR:
        day += pd.Timedelta(days=1)
    return day


def flag_tags(t: pd.DataFrame | None = None) -> pd.DataFrame:
    """Night-level flags (FLAG_TAGS) → one row per Oura day with boolean columns.
    MAD* flags map through mad_tag_day (waking or after-midnight tags = that day, bedtime tags = next day). Other tags logged before 14:00
    describe the night just ended (same day); tags from 14:00 on precede the next night (day + 1). Day and hour
    come from each tag's recorded time (tag_time). Caffeine or coffee from LATE_CAFFEINE_HOUR on → late_caffeine."""
    unknown = {f for fl in USER_REPORTED_FLAGS.values() for f in fl} - set(FLAG_TAGS)
    if unknown:  # a misspelt flag would otherwise be dropped silently
        raise ValueError(f"user_reported_flags in the subject config: unknown flag(s) {sorted(unknown)}")
    t = _with_cols(load("enhanced_tag") if t is None else t,
                   ["custom_name", "tag_type_code", "start_day", "start_time", "comment"])
    key = t.custom_name.fillna(t.tag_type_code.fillna("")).astype(str).str.strip().str.lower()
    rows = []
    for flag, pat in FLAG_TAGS.items():
        hit = t[key.str.match(pat) | t.tag_type_code.fillna("").astype(str).str.lower().str.match(pat)]
        for _, r in hit.iterrows():
            day, hour = tag_time(r.start_day, r.start_time)
            hour = 8 if hour is None else hour
            if flag.startswith("mad_"):
                day = mad_tag_day(r.start_day, r.start_time)
            elif hour >= 14:
                day += pd.Timedelta(days=1)
            rows.append((day, flag))
            if flag == "vaccine_or_illness":
                rows += [(day + pd.Timedelta(days=k), flag) for k in range(1, VACCINE_ILLNESS_NIGHTS)]
    code = t.tag_type_code.fillna("").astype(str).str.strip().str.lower()
    caf = t[key.str.match(CAFFEINE_TAGS) | code.str.match(CAFFEINE_TAGS)]
    routine = routine_caffeine_clock(caf.start_time)
    for _, r in caf.iterrows():
        day, hour = tag_time(r.start_day, r.start_time)
        if routine is not None and _home_clock(r.start_time) == routine:
            continue  # the repeating morning coffee, wherever its local clock landed
        if hour is not None and hour >= LATE_CAFFEINE_HOUR:
            rows.append((day + pd.Timedelta(days=1), "late_caffeine"))
    mad = t[key.str.match(r"^mad\b")]
    note = mad.comment.astype(object).fillna("").astype(str).str.lower()
    for flag, pat in COMMENT_FLAGS.items():
        for _, r in mad[note.str.contains(pat, regex=True)].iterrows():
            rows.append((mad_tag_day(r.start_day, r.start_time), flag))
    for d, fl in USER_REPORTED_FLAGS.items():
        rows += [(pd.Timestamp(d), f) for f in fl]
    f = pd.DataFrame(rows, columns=["day", "flag"]).drop_duplicates()
    return pd.crosstab(f.day, f.flag).gt(0).reindex(columns=list(FLAG_TAGS), fill_value=False) if len(f) else \
        pd.DataFrame(columns=list(FLAG_TAGS), dtype=bool)


# Subjective rating tags (SUBJECT_ACTIVE §6): one tap each in the Oura app.
#   Groggy 1-5  morning, about the night just ended (1 = clear-headed); optional comment = minutes until fully awake
#   Energy 1-5  evening, about the day just ended (1 = drained); logged before 04:00 = the previous day's rating
#   ESS 0-24    weekly Epworth Sleepiness Scale total
#   ISI 0-28    weekly Insomnia Severity Index total (7 items, 0-4 each)
#   Jaw 0-3     morning, about the night just ended, with the device: 0 none, 1 mild (< 30 min),
#               2 moderate ache or bite shift (30-60 min), 3 sharp TMJ/tooth pain, clicking or bite shift > 60 min
RATING_TAGS = {"groggy": r"(?i)^groggy\s*([1-5])$", "energy": r"(?i)^energy\s*([1-5])$",
               "ess": r"(?i)^ess\s*(\d{1,2})$", "isi": r"(?i)^isi\s*(\d{1,2})$",
               "jaw": r"(?i)^jaw\s*([0-3])$"}
RATING_MAX = {"ess": 24, "isi": 28}
RATING_COLS = ["groggy", "groggy_wake_min", "energy", "ess", "isi", "jaw"]
RATINGS_START = CFG["dates"]["ratings_start"]
JAW_ALERT_SCORE = 3       # one morning at this score
JAW_ALERT_RUN = (2, 2)    # or this score or more on this many consecutive mornings


def jaw_alert(series: pd.Series) -> dict:
    """Informational stop-rule check on Jaw 0-3 ratings (index = Oura day). Alert when the latest rating is
    JAW_ALERT_SCORE, or the latest JAW_ALERT_RUN[1]+ consecutive mornings are all >= JAW_ALERT_RUN[0].
    A morning without a rating breaks the run. Factual only: it matches the trial stop rule, it prescribes nothing."""
    s = pd.Series(series, dtype=float).dropna().sort_index()
    out = dict(alert=False, latest=None, day=None, reason=None)
    if s.empty:
        return out
    day = pd.Timestamp(s.index[-1])
    out.update(latest=float(s.iloc[-1]), day=day.strftime("%Y-%m-%d"))
    if s.iloc[-1] >= JAW_ALERT_SCORE:
        out.update(alert=True, reason=f"Jaw {s.iloc[-1]:.0f} on {day:%m-%d}")
        return out
    lvl, need = JAW_ALERT_RUN
    run, expect = 0, day
    for d, v in s[::-1].items():
        if pd.Timestamp(d) != expect or v < lvl:
            break
        run, expect = run + 1, expect - pd.Timedelta(days=1)
    if run >= need:
        out.update(alert=True, reason=f"Jaw >= {lvl} on {run} consecutive mornings to {day:%m-%d}")
    return out
ENERGY_DAY_ROLLOVER_HOUR = 4


def parse_ratings(t: pd.DataFrame) -> pd.DataFrame:
    """Enhanced-tag rows → one row per Oura day with groggy, groggy_wake_min, energy, ess, jaw (last log wins).
    Each rating's start_day is the Oura day it describes: Groggy describes the night ending that morning, and
    Energy describes the day whose morning ended that night's sleep. An Energy tag logged after midnight
    (before ENERGY_DAY_ROLLOVER_HOUR, local) belongs to the previous day."""
    cols = RATING_COLS
    if t is None or t.empty:
        return pd.DataFrame(columns=cols, index=pd.DatetimeIndex([], name="day"), dtype=float)
    name = t.custom_name.fillna("").astype(str).str.strip()
    rows = []
    for kind, pat in RATING_TAGS.items():
        hit = name.str.extract(pat)[0]
        for i in hit.dropna().index:
            val = float(hit[i])
            if kind in RATING_MAX and val > RATING_MAX[kind]:
                continue
            st = t.at[i, "start_time"] if "start_time" in t else None
            day, hour = tag_time(t.at[i, "start_day"], st)
            hour = 12 if hour is None else hour
            if kind == "energy" and hour < ENERGY_DAY_ROLLOVER_HOUR:
                day -= pd.Timedelta(days=1)
            rec = {"day": day, "order": str(st), kind: val}
            if kind == "groggy":
                import re
                m = re.search(r"(\d+(?:\.\d+)?)", str(t.at[i, "comment"]) if "comment" in t and pd.notna(t.at[i, "comment"]) else "")
                rec["groggy_wake_min"] = float(m.group(1)) if m else np.nan
            rows.append(rec)
    if not rows:
        return pd.DataFrame(columns=cols, index=pd.DatetimeIndex([], name="day"), dtype=float)
    r = pd.DataFrame(rows).sort_values("order")
    out = r.groupby("day")[[c for c in cols if c in r]].agg("last")
    return out.reindex(columns=cols).astype(float)


def rating_tags(t: pd.DataFrame | None = None) -> pd.DataFrame:
    t = _with_cols(load("enhanced_tag") if t is None else t, ["custom_name", "start_day", "start_time", "comment"])
    return parse_ratings(t)


def snorelab_score(comment) -> float:
    """SnoreLab score from a tag comment, e.g. 'SnoreLab 12', 'SL: 3', 'snore score 0'."""
    import re
    m = re.search(r"(?i)(?:snore\s*lab|snore\s*score|\bSL)\s*[:=]?\s*(\d+(?:\.\d+)?)", str(comment or ""))
    return float(m.group(1)) if m else np.nan


# SnoreLab report values transcribed from the user's emailed reports, one row per Oura wake day.
# Local only (data/ is gitignored). SnoreLab labels a session by its evening, so map by stop time.
SNORELAB_CSV = Path(__file__).resolve().parent.parent / "data" / "snorelab.csv"
SNORELAB_COLS = ["snore_score", "loud_min", "loud_pct", "breathflow_pct", "partial"]


def snorelab_reports() -> pd.DataFrame:
    """SnoreLab report table indexed by Oura day; empty if the file doesn't exist."""
    if not Path(SNORELAB_CSV).exists():
        return pd.DataFrame(columns=SNORELAB_COLS, index=pd.DatetimeIndex([], name="day"))
    try:
        r = pd.read_csv(SNORELAB_CSV, parse_dates=["day"]).drop_duplicates("day", keep="last")
    except pd.errors.EmptyDataError:  # 0-byte file
        return pd.DataFrame(columns=SNORELAB_COLS, index=pd.DatetimeIndex([], name="day"))
    return r.set_index("day")


def dose_tags(names=None, t: pd.DataFrame | None = None) -> dict[str, pd.DatetimeIndex]:
    """Days each daily-dose tag was logged (its recorded time's local day; a dose tag names the day the dose was taken)."""
    names = DAILY_DOSE_TAGS if names is None else names
    t = _with_cols(load("enhanced_tag") if t is None else t, ["custom_name", "start_day", "start_time", "comment"])
    key = t.custom_name.fillna("").astype(str).str.strip().str.lower() if len(t) else pd.Series(dtype=str)
    out = {}
    for name in names:
        hit = t[key.str.match(rf"^{re.escape(name.lower())}\b")] if len(t) else t
        days = [tag_time(d, st)[0] for d, st in zip(hit.start_day, hit.get("start_time", [None] * len(hit)))]
        out[name] = pd.DatetimeIndex(pd.DatetimeIndex(days).unique()).sort_values() \
            if len(hit) else pd.DatetimeIndex([])
    return out


def missed_dose_nights(doses: dict[str, pd.DatetimeIndex], nights) -> pd.Series:
    """True for each Oura day whose preceding day had no tag for a daily dose, from that dose's first tagged
    day on: a morning dose on day D covers the night ending D + 1."""
    nights = pd.DatetimeIndex(nights)
    flag = pd.Series(False, index=nights)
    for days in doses.values():
        if not len(days):
            continue
        prev = nights - pd.Timedelta(days=1)
        flag |= pd.Series((prev >= days.min()) & ~prev.isin(days), index=nights)
    return flag


def mad_tags(t: pd.DataFrame | None = None) -> pd.DataFrame:
    """MAD tags → per-day mm setting. A tag logged on waking (e.g. 08:20) or just after midnight describes
    that day's night; one logged at bedtime (from MAD_EVENING_HOUR on) describes the next (mad_tag_day)."""
    t = _with_cols(load("enhanced_tag") if t is None else t, ["custom_name", "start_day", "start_time", "comment"])
    name = t.custom_name.fillna("").astype(str).str.strip()
    m = t[name.str.match(r"(?i)^MAD\s*\d+(\.\d+)?\s*mm$")].copy()
    m["mad_mm"] = name[m.index].str.extract(r"(\d+(?:\.\d+)?)")[0].astype(float)
    m["day"] = [mad_tag_day(d, st) for d, st in zip(m.start_day, m.start_time)]
    m["day"] = pd.to_datetime(m["day"])
    return m[["day", "mad_mm", "start_time", "comment"]].sort_values("day")


BRIEF_WAKE_EPOCHS = 2  # a "brief wake" is 1-2 consecutive 30-s wake epochs (<= 1 min)


def brief_wakes(phases_30s: str | None) -> dict:
    """Wake runs in Oura's 30-s hypnogram (4 = awake), counted only between the first and last sleep
    epoch so sleep-onset latency and the final wake are left out. brief_wakes_30s counts runs of
    <= BRIEF_WAKE_EPOCHS epochs; wake_runs_30s counts all runs. Exploratory: a ring is weakest at
    very short wake, so this is a rough arousal proxy, not an arousal index (Apple Health shows these)."""
    out = dict(brief_wakes_30s=np.nan, wake_runs_30s=np.nan)
    if not isinstance(phases_30s, str) or not phases_30s.strip("4"):
        return out
    core = phases_30s.strip("4")  # first sleep epoch .. last sleep epoch
    runs = [len(r) for r in re.findall("4+", core)]
    out["brief_wakes_30s"] = float(sum(r <= BRIEF_WAKE_EPOCHS for r in runs))
    out["wake_runs_30s"] = float(len(runs))
    return out


def low_signal(heart_rate, hrv) -> bool:
    """True when the heart-rate or HRV series has < 80% usable 5-min bins (same rule as audit_oura_schema)."""
    fr = [np.mean([v is not None for v in x["items"]]) for x in (heart_rate, hrv)
          if isinstance(x, dict) and x.get("items")]
    return bool(fr) and min(fr) < HRV_MIN_VALID_FRAC


def build(mad_day_shift: int = 0) -> pd.DataFrame:
    """mad_day_shift=+1 reproduces the superseded mapping (tag date → next Oura day); 0 is correct."""
    s = _with_cols(load("sleep"), SLEEP_COLS)
    ls = s[s.type == "long_sleep"].copy()
    if ls.empty:
        return pd.DataFrame(index=pd.DatetimeIndex([], name="day"))
    ls["tib"] = ls.time_in_bed
    # longest long_sleep per day; a record without a time in bed never wins over one that has it
    ls = ls.sort_values("tib", na_position="first").drop_duplicates("day", keep="last")
    multi = s[s.type == "long_sleep"].day.value_counts()

    n = pd.DataFrame({"day": pd.to_datetime(ls.day)})
    n["average_hrv"] = ls.average_hrv.astype(float).values
    n["ln_rmssd"] = np.log(n.average_hrv.where(n.average_hrv > 0))
    n["lowest_hr"] = ls.lowest_heart_rate.astype(float).values
    n["average_hr"] = ls.average_heart_rate.astype(float).values
    n["hr_nadir_pct"] = ls.heart_rate.map(_nadir_pct).values
    n["ppg_low_validity"] = [low_signal(h, v) for h, v in zip(ls.heart_rate, ls.hrv)]
    shape = pd.DataFrame([night_shape(p, h, b, v) for p, h, b, v in
                          zip(ls.sleep_phase_5_min, ls.heart_rate, ls.bedtime_start, ls.hrv)])
    curve = pd.DataFrame([curve_shape(p, h, v, b) for p, h, v, b in
                          zip(ls.sleep_phase_5_min, ls.heart_rate, ls.hrv, ls.bedtime_start)], columns=CURVE_COLS)
    bw = pd.DataFrame([brief_wakes(p) for p in ls.sleep_phase_30_sec])
    # one concat instead of column-by-column inserts (keeps the frame unfragmented)
    extra = pd.concat([shape, curve, bw], axis=1).set_axis(n.index)
    n = pd.concat([n.drop(columns=[c for c in extra if c in n]), extra], axis=1)
    n["awake_min"] = ls.awake_time.values / 60
    n["latency_min"] = ls.latency.values / 60
    n["waso_min"] = n.awake_min - n.latency_min
    n["efficiency"] = ls.efficiency.astype(float).values
    n["tst_min"] = ls.total_sleep_duration.values / 60
    n["tib_min"] = ls.time_in_bed.values / 60
    n["deep_min"] = ls.deep_sleep_duration.values / 60
    n["rem_min"] = ls.rem_sleep_duration.values / 60
    n["light_min"] = ls.light_sleep_duration.values / 60
    n["restless_periods"] = ls.restless_periods.astype(float).values
    n["average_breath"] = ls.average_breath.astype(float).values
    n["bedtime_h"] = _local_hours(ls.bedtime_start).values
    n["waketime_h"] = _local_hours(ls.bedtime_end).values
    n["midpoint_h"] = n.bedtime_h + n.tib_min / 120
    n["utc_offset_h"] = _utc_offset_h(ls.bedtime_start).values
    n["algo"] = ls.sleep_algorithm_version.values
    bed = pd.Series(pd.to_datetime(ls.bedtime_start.values, utc=True), index=pd.to_datetime(ls.day.values))
    n["workout_to_bed_h"] = workout_to_bed_hours(
        bed, all_workouts(_with_cols(load("workout"), ["activity", "start_datetime", "end_datetime"]),
                          _apple_health_workouts())).values
    n["multi_long_sleep"] = n.day.dt.strftime("%Y-%m-%d").map(multi).fillna(1).gt(1).values
    n = n.set_index("day").sort_index()

    r = _with_cols(load("daily_readiness"), ["day", "temperature_deviation", "temperature_trend_deviation", "score"])
    r = r.assign(day=pd.to_datetime(r.day)).drop_duplicates("day", keep="last").set_index("day")
    n = n.join(r[["temperature_deviation", "temperature_trend_deviation"]].rename(
        columns={"temperature_deviation": "temp_dev", "temperature_trend_deviation": "temp_trend"}))
    n = n.join(r[["score"]].rename(columns={"score": "readiness_score"}))
    ds = _with_cols(load("daily_sleep"), ["day", "score"])
    ds = ds.assign(day=pd.to_datetime(ds.day)).drop_duplicates("day", keep="last").set_index("day")
    n = n.join(ds[["score"]].rename(columns={"score": "sleep_score"}))
    # daily_spo2: nightly average SpO2 and Oura's breathing disturbance index (BDI). Both are Tier 3:
    # one value per night, algorithm undisclosed, not validated against PSG RDI/RERAs. BDI is exploratory only.
    sp = _with_cols(load("daily_spo2"), ["day", "spo2_percentage", "breathing_disturbance_index"])
    sp = sp.assign(day=pd.to_datetime(sp.day),
                   spo2_avg=sp.spo2_percentage.map(lambda x: x.get("average") if isinstance(x, dict) else np.nan),
                   bdi=pd.to_numeric(sp.breathing_disturbance_index, errors="coerce"))
    n = n.join(sp.drop_duplicates("day", keep="last").set_index("day")[["spo2_avg", "bdi"]].astype(float))

    a = _with_cols(load("daily_activity"), ["day", "active_calories", "non_wear_time"])
    a = a.assign(day=pd.to_datetime(a.day)).drop_duplicates("day", keep="last").set_index("day")[["active_calories", "non_wear_time"]]
    prior = a.copy()
    prior.index = prior.index + pd.Timedelta(days=1)  # day t-1 behaviour → night on day t
    n = n.join(prior.rename(columns={"active_calories": "active_cal_tminus1", "non_wear_time": "nonwear_s_tminus1"}))

    rm = _with_cols(load("rest_mode_period"), ["start_day", "end_day"])
    n["is_rest_mode"] = False
    for _, p in rm.iterrows():
        end = pd.to_datetime(p.end_day or None)  # missing or "" = still running
        end = n.index.max() if pd.isna(end) else end
        n.loc[(n.index >= pd.to_datetime(p.start_day)) & (n.index <= end), "is_rest_mode"] = True

    day = n.index.to_series()
    n["is_apap_trial"] = _in(day, "apap_trial")
    n["is_apap_rental_tail"] = _in(day, "apap_rental_tail")
    n["is_dise_window"] = _in(day, "dise")
    n["is_travel"] = _in(day, "travel")
    n["is_post_travel_washout"] = _in(day, "post_travel_washout")
    n["is_temp_outlier"] = n.temp_dev >= 0.5
    n["is_weekend"] = day.dt.day_of_week >= 5  # Sat/Sun wake-up days

    raw_tags = load("enhanced_tag")
    tags = mad_tags(raw_tags)
    tags["day"] = tags.day + pd.Timedelta(days=mad_day_shift)
    last = tags.drop_duplicates("day", keep="last").set_index("day")
    n["mad_mm"] = last.mad_mm
    n["mad_comment"] = last.comment
    n["snorelab_score"] = last.comment.map(snorelab_score)
    sl = snorelab_reports()
    if not sl.empty:  # report values win over the tag comment
        n["snorelab_score"] = sl.snore_score.reindex(n.index).combine_first(n.snorelab_score)
    for c in ["loud_min", "loud_pct", "breathflow_pct", "partial"]:
        n[f"snorelab_{c}"] = sl[c].reindex(n.index) if c in sl else np.nan
    ratings = rating_tags(raw_tags)
    for c in RATING_COLS:
        n[c] = ratings[c].reindex(n.index) if c in ratings else np.nan
    flags = flag_tags(raw_tags)
    for c in FLAG_TAGS:
        n[f"tag_{c}"] = flags[c].reindex(n.index).fillna(False).astype(bool) if c in flags else False
    n["late_workout"] = n.tag_late_workout | (n.workout_to_bed_h <= LATE_WORKOUT_HOURS)
    n["tag_missed_dose"] = missed_dose_nights(dose_tags(t=raw_tags), n.index).values if len(n) else False
    n["is_step_confounded"] = n[[f"tag_{c}" for c in STEP_EXCLUDE_FLAGS]].any(axis=1) | n.is_travel | n.is_post_travel_washout
    n["mad_night"] = np.nan
    n["is_mad_adaptation"] = False
    for mm, grp in tags.groupby("mad_mm"):
        first = grp.day.min()
        nights = n.index[(n.mad_mm == mm) & (n.index >= first)]
        for i, d in enumerate(nights, 1):
            n.loc[d, "mad_night"] = i
            n.loc[d, "is_mad_adaptation"] = i <= ADAPTATION_NIGHTS

    n["regime"] = "other"
    n.loc[_in(day, "early_oura"), "regime"] = "early_oura"
    n.loc[_in(day, "untreated_pre_cpap"), "regime"] = "untreated_pre_cpap"
    n.loc[n.index >= NASAL_SPRAY_START, "regime"] = "nasal_spray"
    n.loc[_in(day, "clean_pretravel_nasal"), "regime"] = "clean_pretravel_nasal"
    for flag, label in [("is_apap_trial", "apap_trial"), ("is_dise_window", "dise"),
                        ("is_travel", "travel"), ("is_post_travel_washout", "post_travel_washout")]:
        n.loc[n[flag], "regime"] = label
    mm = n.mad_mm.dropna()
    if len(mm):
        n.loc[mm.index, "regime"] = "mad_" + mm.map(lambda x: f"{x:g}mm")
    try:  # OSCAR CPAP nightly covariates, joined on oura_wake_date (never cpap_date)
        from load_oscar import load_daily
        ox = load_daily().set_index("oura_wake_date")
        n["cpap_used"] = ox.cpap_used.reindex(n.index)
        n["cpap_hours"] = ox.str_duration_hr.reindex(n.index)
        n["cpap_ahi"] = ox.str_ahi.reindex(n.index)
        n["cpap_cai"] = ox.str_cai.reindex(n.index)
    except FileNotFoundError:
        pass
    n["is_excluded"] = n[["is_apap_trial", "is_dise_window", "is_travel", "is_post_travel_washout",
                          "is_mad_adaptation", "is_rest_mode"]].any(axis=1)
    return n


if __name__ == "__main__":
    t = build()
    print(t.regime.value_counts().to_string())
