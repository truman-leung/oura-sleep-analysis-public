"""Smoke tests on synthetic nights: every workflow runs, and the empty cases don't crash."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import cpap_oura_analysis as C  # noqa: E402
from load_oscar import TZ  # noqa: E402

NIGHTS = pd.to_datetime(["2020-02-27", "2020-02-28"])  # fictional wake days


def _sleep():
    rows = []
    for d in NIGHTS:
        start = (d + pd.Timedelta(minutes=2)).tz_localize(TZ).isoformat()
        ph = "4" + "2" * 20 + "1" * 20 + "3" * 20 + "4" * 3 + "2" * 20
        rows.append(dict(id=f"p{d.day}", day=d.strftime("%Y-%m-%d"), type="long_sleep", bedtime_start=start,
                         sleep_phase_5_min=ph,
                         heart_rate=dict(interval=300, timestamp=start, items=[60.0 + i % 5 for i in range(len(ph))]),
                         hrv=dict(interval=300, timestamp=start, items=[20.0 + i % 3 for i in range(len(ph))])))
    return pd.DataFrame(rows)


@pytest.fixture
def world(monkeypatch):
    at = lambda d, h, m=0: (d + pd.Timedelta(hours=h, minutes=m)).tz_localize(TZ)  # noqa: E731
    daily = pd.DataFrame(dict(cpap_date=NIGHTS - pd.Timedelta(days=1), oura_wake_date=NIGHTS, cpap_used=True,
                              session_count_total=5, str_duration_hr=[2.0, 6.0], str_ahi=2.0, press_p95_cmh2o=9.0,
                              press_max_cmh2o=10.0, flow_lim_max=0.3, flow_lim_p95=0.1, leak_max_lpm=30.0, str_cai=0.5,
                              epr_enabled=True, mask_type="nasal"))
    epochs = pd.concat([pd.DataFrame(dict(epoch_start_local=pd.date_range(at(d, 0), periods=24, freq="5min"),
                                          oura_wake_date=d, active_seconds=300.0, leak_max_lpm=30.0, total_events=1,
                                          flow_lim_max=0.3, pressure_max_cmh2o=9.5)) for d in NIGHTS], ignore_index=True)
    events = pd.DataFrame(dict(event_type="Central Apnea", oscar_enabled=True,
                               timestamp_local=[at(NIGHTS[0], 1), at(NIGHTS[1], 2)]))
    sessions = pd.DataFrame([dict(cpap_date=d - pd.Timedelta(days=1), is_daytime_or_early_evening=False, oscar_enabled=True,
                                  start_local=at(d, h), end_local=at(d, h, 50)) for d in NIGHTS for h in range(5)])
    regimes = pd.DataFrame([dict(regime_index=1, settings_summary="auto",
                                 oura_wake_date_range=f"{NIGHTS[0].date()} to {NIGHTS[1].date()}")])
    nightly = pd.DataFrame(dict(sleep_score=70, efficiency=75.0, deep_min=60.0, rem_min=60.0, tst_min=400.0, lowest_hr=55,
                                average_hrv=20.0, awake_min=60.0), index=NIGHTS)
    for name, v in dict(load_daily=daily, load_epochs=epochs, load_events=events, load_sessions=sessions,
                        load_regimes=regimes, build=nightly).items():
        monkeypatch.setattr(C, name, lambda v=v: v.copy())
    monkeypatch.setattr(C, "apap_sleep", _sleep)
    return monkeypatch


@pytest.mark.parametrize("k", list(C.WORKFLOWS))
def test_workflow_runs(world, capsys, k):
    C.WORKFLOWS[k]()
    assert f"## {k}." in capsys.readouterr().out


@pytest.mark.parametrize("k", ["2", "3", "4", "5"])
def test_workflow_without_oura_sleep(world, k):
    world.setattr(C, "apap_sleep", lambda: pd.DataFrame())
    C.WORKFLOWS[k]()


def test_central_workflow_without_centrals(world, capsys):
    ev = C.load_events().iloc[:0]
    world.setattr(C, "load_events", lambda: ev)
    C.w2_central()
    assert "2 centrals" in capsys.readouterr().out


def test_partial_workflow_without_partial_nights(world, capsys):
    d = C.load_daily().assign(str_duration_hr=7.0)
    world.setattr(C, "load_daily", lambda: d)
    C.w4_partial()
    assert "no partial nights" in capsys.readouterr().out


def test_partial_workflow_with_no_cpap_epochs_skips_pairing(world, capsys):
    world.setattr(C, "load_epochs", lambda e=C.load_epochs(): e.assign(active_seconds=np.nan))
    C.w4_partial()
    assert "paired HRV" not in capsys.readouterr().out


def test_partial_workflow_counts_a_duplicated_bin_once(world, capsys):
    C.w4_partial()
    once = capsys.readouterr().out
    e = C.load_epochs()
    world.setattr(C, "load_epochs", lambda: pd.concat([e, e], ignore_index=True))
    C.w4_partial()
    assert capsys.readouterr().out == once
