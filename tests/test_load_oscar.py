import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
# The OSCAR export is personal data and stays local: tests that read it skip without it.
needs_export = pytest.mark.skipif(not (ROOT / "compiled_OSCAR_for_oura_agent").exists(),
                                  reason="local OSCAR export not present")


def _mod():
    spec = importlib.util.spec_from_file_location("load_oscar", ROOT / "scripts" / "load_oscar.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _period(start, phases, hr=None, typ="long_sleep", day="2020-02-25", pid="p1"):
    n = len(phases)
    hr = hr or [60.0 + i for i in range(n)]
    return {"id": pid, "day": day, "type": typ, "bedtime_start": start,
            "sleep_phase_5_min": phases,
            "heart_rate": {"interval": 300.0, "items": hr, "timestamp": start},
            "hrv": {"interval": 300.0, "items": [15.0] * n, "timestamp": start}}


def test_oura_epochs_regrid_offgrid_bedtime_by_midpoint():
    m = _mod()
    s = pd.DataFrame([_period("2020-02-25T00:28:03.000-05:00", "4211")])
    e = m.oura_epochs(s)
    # epoch 0 = 00:28:03–00:33:03, midpoint 00:30:33 → grid 00:30
    assert e.grid_start.iloc[0] == pd.Timestamp("2020-02-25T00:30:00-05:00")
    assert list(e.stage) == ["awake", "light", "deep", "deep"]
    assert list(e.hr) == [60.0, 61.0, 62.0, 63.0]
    assert e.epoch_start.iloc[1] == pd.Timestamp("2020-02-25T00:33:03-05:00")


def test_oura_epochs_cross_dst_in_absolute_time():
    m = _mod()
    # 01:55 EST on 2020-03-08; 3 epochs → third starts 02:05 EST = 03:05 EDT
    s = pd.DataFrame([_period("2020-03-08T01:55:00.000-05:00", "222", day="2020-03-08")])
    e = m.oura_epochs(s)
    assert e.grid_start.iloc[2] == pd.Timestamp("2020-03-08T03:05:00-04:00")
    assert str(e.grid_start.dt.tz) == "America/New_York"


def test_oura_epochs_skips_deleted_and_rest_periods():
    m = _mod()
    s = pd.DataFrame([_period("2020-02-25T00:00:00-05:00", "2", typ="deleted"),
                      _period("2020-02-25T01:00:00-05:00", "2", typ="rest", pid="p2"),
                      _period("2020-02-25T02:00:00-05:00", "2", typ="sleep", pid="p3")])
    assert list(m.oura_epochs(s).period_type) == ["sleep"]


def test_classify_events_by_oura_stage_at_exact_time():
    m = _mod()
    s = pd.DataFrame([_period("2020-02-25T00:00:00-05:00", "42213")])  # 00:00 awake, 00:05 light, 00:10 light, 00:15 deep, 00:20 rem
    ep = m.oura_epochs(s)
    ev = pd.DataFrame({"timestamp_local": pd.to_datetime([
        "2020-02-25T00:02:00-05:00",   # awake → sleep_onset_or_post_arousal
        "2020-02-25T00:06:00-05:00",   # light right after awake → sleep_onset_or_post_arousal
        "2020-02-25T00:12:00-05:00",   # light after light → true_sleep
        "2020-02-25T00:21:00-05:00",   # REM → true_sleep
        "2020-02-24T22:00:00-05:00"]), # outside any Oura period
        "event_type": ["Central Apnea"] * 5})
    out = m.classify_events(ev, ep)
    assert list(out.oura_stage[:4]) == ["awake", "light", "light", "rem"] and pd.isna(out.oura_stage.iloc[4])
    assert list(out.event_context) == ["sleep_onset_or_post_arousal", "sleep_onset_or_post_arousal",
                                       "true_sleep", "true_sleep", "outside_oura_sleep"]


@needs_export
def test_session_ids_stay_exact_strings():
    m = _mod()
    ev = m.load_events()
    assert ev.oscar_session_id.map(type).eq(str).all()
    assert not ev.oscar_session_id.str.contains("e+").any()


@needs_export
def test_real_files_join_key_and_grid():
    m = _mod()
    d, ev, ep = m.load_daily(), m.load_events(), m.load_epochs()
    assert len(d) and len(ev) and len(ep)
    assert ((d.oura_wake_date - d.cpap_date).dt.days == 1).all()
    assert m.load_sessions().oscar_enabled.dtype == bool
    assert ep.epoch_start_local.dt.minute.mod(5).eq(0).all()
    assert str(ev.timestamp_local.dt.tz) == "America/New_York"


def test_clock_fix_shifts_only_from_configured_date(monkeypatch):
    import load_oscar as lo
    start = lo.CLOCK_FIX_FROM
    days = [start - pd.Timedelta(days=1), start]
    df = pd.DataFrame({"cpap_date": [str(d.date()) for d in days],
                       "t": pd.DatetimeIndex([d + pd.Timedelta(hours=25) for d in days]).tz_localize("America/New_York")})
    out = lo._fix_clock(df.copy(), ("t",))
    assert out.t.iloc[0] == df.t.iloc[0]
    assert out.t.iloc[1] - df.t.iloc[1] == pd.Timedelta(minutes=60)
    monkeypatch.setattr(lo, "CLOCK_FIX_ENABLED", False)
    assert lo._fix_clock(df.copy(), ("t",)).t.equals(df.t)
