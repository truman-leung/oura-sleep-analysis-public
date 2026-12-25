"""OSCAR (ResMed) CPAP export + Oura 5-minute epoch alignment.

    from load_oscar import load_daily, load_events, load_epochs, load_sessions, oura_epochs, night, classify_events

Rules (see context/cpap_oscar.md §5 and .claude/skills/oscar-cpap-oura-analysis):
* Nightly join key is `oura_wake_date` (= cpap_date + 1), never `cpap_date`.
* OSCAR epochs are on :00/:05 subject-time-zone wall-clock bins. Oura's 5-min arrays start at each
  period's own start time (rarely on a 5-min boundary), so `oura_epochs()` re-grids every Oura epoch
  to the OSCAR bin containing its midpoint (max 2.5-min misalignment), in absolute time (DST-safe).
* The upstream DST correction can be incomplete. When align_clocks.py shows the device clock stayed
  ~60 min behind true local time after a DST change, CLOCK_FIX adds +60 min to every export timestamp
  with cpap_date >= the config's `cpap_clock_fix_from` (subject.py).
  Set CLOCK_FIX_ENABLED = False (or env OSCAR_CLOCK_FIX=0) to reproduce the original export clock.
* `oscar_session_id` is read as an exact string (CSV floats lose precision).
"""
from __future__ import annotations

import json
from pathlib import Path

import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from subject import CFG, TZ  # noqa: E402

OSCAR_DIR = Path(__file__).resolve().parent.parent / "compiled_OSCAR_for_oura_agent"
STAGES = {"1": "deep", "2": "light", "3": "rem", "4": "awake"}
EPOCH = pd.Timedelta(minutes=5)
CLOCK_FIX_FROM = pd.Timestamp(CFG["dates"]["cpap_clock_fix_from"])     # cpap_date
CLOCK_FIX = pd.Timedelta(minutes=60)
CLOCK_FIX_ENABLED = __import__("os").environ.get("OSCAR_CLOCK_FIX", "1") != "0"


def _fix_clock(df: pd.DataFrame, cols: tuple[str, ...]) -> pd.DataFrame:
    """Add CLOCK_FIX to the given timestamp columns on rows with cpap_date >= CLOCK_FIX_FROM."""
    if not CLOCK_FIX_ENABLED or df.empty:
        return df
    df = df.copy()
    m = pd.to_datetime(df["cpap_date"]) >= CLOCK_FIX_FROM
    for c in cols:
        if c in df:
            df.loc[m, c] = df.loc[m, c] + CLOCK_FIX
    df["clock_fixed"] = m
    return df


def _ts(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, utc=True).dt.tz_convert(TZ)


def load_daily() -> pd.DataFrame:
    d = pd.read_csv(OSCAR_DIR / "oscar_daily_summary.csv")
    for c in ("cpap_date", "oura_wake_date"):
        d[c] = pd.to_datetime(d[c])
    for c in ("first_enabled_start_local", "last_enabled_end_local"):
        d[c] = _ts(d[c])
    return _fix_clock(d, ("first_enabled_start_local", "last_enabled_end_local"))


def load_events() -> pd.DataFrame:
    e = pd.read_csv(OSCAR_DIR / "oscar_events.csv", dtype={"oscar_session_id": str})
    e["oscar_session_id"] = e.oscar_session_id.map(_exact_id)
    for c in ("cpap_date", "oura_wake_date"):
        e[c] = pd.to_datetime(e[c])
    e["timestamp_local"] = _ts(e.timestamp_local)
    return _fix_clock(e, ("timestamp_local",))


def _exact_id(v) -> str | None:
    """CSV may hold ids like '1234567890.0'; return the exact integer string, or None for a missing id."""
    if v is None or pd.isna(v):
        return None
    s = str(v)
    return s[:-2] if s.endswith(".0") else s


def load_epochs() -> pd.DataFrame:
    p = pd.read_csv(OSCAR_DIR / "oscar_5min_epochs.csv")
    for c in ("cpap_date", "oura_wake_date"):
        p[c] = pd.to_datetime(p[c])
    p["epoch_start_local"] = _ts(p.epoch_start_local)
    return _fix_clock(p, ("epoch_start_local",))


def load_sessions() -> pd.DataFrame:
    j = json.loads((OSCAR_DIR / "oscar_full_dataset.json").read_text())
    rows = []
    for n in j["nights"]:
        for s in n.get("sessions", []):
            r = {k: v for k, v in s.items() if k != "event_counts"}
            r.update(cpap_date=n["cpap_date"], oura_wake_date=n["oura_wake_date"])
            r.update({f"n_{k}": v for k, v in (s.get("event_counts") or {}).items()})
            rows.append(r)
    s = pd.DataFrame(rows)
    s["oscar_session_id"] = s.oscar_session_id.map(_exact_id)
    for c in ("cpap_date", "oura_wake_date"):
        s[c] = pd.to_datetime(s[c])
    for c in ("start_local", "end_local"):
        s[c] = _ts(s[c])
    s = _fix_clock(s, ("start_local", "end_local"))
    return s.sort_values("start_local").reset_index(drop=True)


def load_regimes() -> pd.DataFrame:
    j = json.loads((OSCAR_DIR / "oscar_full_dataset.json").read_text())
    return pd.DataFrame(j["settings_regimes"])


def _series(sample, n: int, start: pd.Timestamp) -> tuple[list, pd.Timestamp, pd.Timedelta]:
    """Items, first-item time and sampling interval of an Oura sample object (`interval` is in seconds)."""
    if not isinstance(sample, dict) or not sample.get("items"):
        return [np.nan] * n, start, EPOCH
    items = [np.nan if v is None else float(v) for v in sample["items"]]
    t0 = pd.Timestamp(sample.get("timestamp") or start)
    try:
        step = float(sample.get("interval"))  # may arrive as a string
    except (TypeError, ValueError):
        step = np.nan
    return items, t0, pd.Timedelta(seconds=step) if np.isfinite(step) and step > 0 else EPOCH


EPOCH_COLS = ["period_id", "period_type", "day", "epoch_idx", "epoch_start", "epoch_end", "stage", "hr", "hrv"]


def oura_epochs(sleep: pd.DataFrame) -> pd.DataFrame:
    """Expand Oura sleep periods (all types except deleted/rest) into 5-min rows on the OSCAR grid.

    Columns: period_id, period_type, day, epoch_idx, epoch_start, epoch_end, grid_start (local),
    stage, hr, hrv.
    """
    rows = []
    for _, p in sleep.iterrows():
        if p.get("type") in ("deleted", "rest") or not isinstance(p.get("sleep_phase_5_min"), str):
            continue
        start = pd.Timestamp(p.bedtime_start)
        if pd.isna(start):
            continue
        phases = p.sleep_phase_5_min
        hr, hr0, hr_step = _series(p.get("heart_rate"), len(phases), start)
        hrv, hrv0, hrv_step = _series(p.get("hrv"), len(phases), start)
        for i, ch in enumerate(phases):
            t = start + i * EPOCH
            hi = int(round((t - hr0) / hr_step))
            vi = int(round((t - hrv0) / hrv_step))
            rows.append({
                "period_id": p.get("id"), "period_type": p.get("type"), "day": p.get("day"),
                "epoch_idx": i, "epoch_start": t, "epoch_end": t + EPOCH,
                "stage": STAGES.get(ch),
                "hr": hr[hi] if 0 <= hi < len(hr) else np.nan,
                "hrv": hrv[vi] if 0 <= vi < len(hrv) else np.nan,
            })
    e = pd.DataFrame(rows, columns=EPOCH_COLS)  # an empty result keeps its columns
    for c in ("epoch_start", "epoch_end"):
        e[c] = pd.to_datetime(e[c], utc=True).dt.tz_convert(TZ)
    mid = e.epoch_start + EPOCH / 2
    e["grid_start"] = mid.dt.tz_convert("UTC").dt.floor("5min").dt.tz_convert(TZ)
    return e.sort_values("epoch_start").reset_index(drop=True)


def classify_events(events: pd.DataFrame, oura_ep: pd.DataFrame) -> pd.DataFrame:
    """Attach the Oura stage at each event's exact timestamp and an event_context label:
    `sleep_onset_or_post_arousal` (Oura awake, or first sleep epoch after awake),
    `true_sleep` (sustained light/deep/REM), or `outside_oura_sleep` (no Oura period covers it)."""
    ep = oura_ep.sort_values("epoch_start").reset_index(drop=True)
    prev = ep.groupby("period_id").stage.shift(1)
    out = events.copy()
    stages, ctx, grids = [], [], []
    for t in out.timestamp_local:
        idx = ep.index[(ep.epoch_start <= t) & (ep.epoch_end > t)]
        if len(idx) == 0:
            stages.append(None); ctx.append("outside_oura_sleep"); grids.append(pd.NaT)
            continue
        i = idx[0]
        st, pv = ep.stage[i], prev[i]
        stages.append(st)
        grids.append(ep.grid_start[i])
        ctx.append("sleep_onset_or_post_arousal" if st == "awake" or pv == "awake" else "true_sleep")
    out["oura_stage"] = stages
    out["event_context"] = ctx
    out["oura_grid_start"] = grids
    return out


def night(oura_wake_date: str, sleep: pd.DataFrame) -> pd.DataFrame:
    """OSCAR epochs outer-joined to re-gridded Oura epochs for one night (noon→noon window)."""
    wake = pd.Timestamp(oura_wake_date)
    lo = (wake - pd.Timedelta(hours=12)).tz_localize(TZ)  # wall-clock noon: add hours before localizing (DST)
    hi = (wake + pd.Timedelta(hours=12)).tz_localize(TZ)
    ox = load_epochs()
    ox = ox[(ox.epoch_start_local >= lo) & (ox.epoch_start_local < hi)]
    oe = oura_epochs(sleep)
    oe = oe[(oe.grid_start >= lo) & (oe.grid_start < hi)].drop_duplicates("grid_start", keep="last")
    m = ox.merge(oe, left_on="epoch_start_local", right_on="grid_start", how="outer")
    m["t"] = m.epoch_start_local.fillna(m.grid_start)
    m["cpap_on"] = m.active_seconds.fillna(0) > 0
    return m.sort_values("t").reset_index(drop=True)
