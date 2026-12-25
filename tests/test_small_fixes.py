"""Regression tests for small robustness fixes; every name and date is invented."""
import json
import os
import stat
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from skillpaths import add

add("oscar-pap-clinical-interpreter")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import align_clocks as AC  # noqa: E402
import dose_response as DR  # noqa: E402
import load_apple_health as AH  # noqa: E402
import load_cache as LC  # noqa: E402
import load_oscar as LO  # noqa: E402
import mad_trial as MT  # noqa: E402
import stage_check as SC  # noqa: E402
import weekly_shift as WS  # noqa: E402


# align_clocks -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("make", [list, iter])
def test_containment_keeps_spans_shifted_beyond_180_minutes_on_the_grid(make):
    span = [(pd.Timestamp("2020-05-01T00:00Z"), pd.Timestamp("2020-05-01T08:00Z"))]
    c = AC.containment(span, span, make([-300, 0, 300]))
    assert c == {-300: pytest.approx(3 / 8), 0: 1.0, 300: pytest.approx(3 / 8)}


def test_containment_without_lags_is_empty():
    span = [(pd.Timestamp("2020-05-01T00:00Z"), pd.Timestamp("2020-05-01T08:00Z"))]
    assert AC.containment(span, span, []) == {}


# loaders ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["[]", "null", "3"])
def test_load_cache_names_a_file_that_is_not_an_object(text, tmp_path, monkeypatch):
    monkeypatch.setattr(LC.config, "CACHE_DIR", tmp_path)
    (tmp_path / "sleep").mkdir()
    (tmp_path / "sleep" / "odd.json").write_text(text)
    with pytest.raises(ValueError, match="odd.json"):
        LC.load("sleep")


@pytest.mark.parametrize("interval, seconds", [
    ("60", 60), (60, 60), (300.0, 300), (None, 300), ("", 300), ("soon", 300), ([60], 300), ("nan", 300),
    (float("inf"), 300), ("-inf", 300), ("0", 300), (-60, 300)])
def test_oura_sample_interval_is_coerced_or_falls_back(interval, seconds):
    start = pd.Timestamp("2020-05-01T00:00Z")
    assert LO._series({"items": [1], "interval": interval}, 1, start)[2] == pd.Timedelta(seconds=seconds)
    assert LO._series({"items": [1]}, 1, start)[2] == LO.EPOCH


def test_apple_cache_is_private_synced_and_readable(tmp_path, monkeypatch):
    calls, fsync, replace = [], os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: (calls.append(("fsync", os.fstat(fd).st_size)), fsync(fd))[1])
    monkeypatch.setattr(os, "replace", lambda a, b: (calls.append(("replace", os.stat(a).st_size)), replace(a, b))[1])
    cache, df = tmp_path / "records.csv.gz", pd.DataFrame({"kind": ["hr"], "value": ["61"]})
    AH._write_cache(df, cache, {"size": 1, "mtime_ns": 2})
    pd.testing.assert_frame_equal(pd.read_csv(cache, dtype=str), df)
    assert json.loads(AH._stamp_path(cache).read_text()) == {"size": 1, "mtime_ns": 2}
    assert [c[0] for c in calls] == ["fsync", "replace"] * 2
    assert all(a[1] == b[1] > 0 for a, b in zip(calls[::2], calls[1::2]))  # the whole file was there to sync
    assert sorted(tmp_path.iterdir()) == sorted([cache, AH._stamp_path(cache)])
    assert {stat.S_IMODE(p.stat().st_mode) for p in tmp_path.iterdir()} == {0o600}


def test_failed_apple_cache_write_keeps_the_old_file_and_no_temp(tmp_path, monkeypatch):
    cache = tmp_path / "records.csv.gz"
    cache.write_text("old")

    def broken(self, path, **kw):
        Path(path).write_text("half")
        raise OSError("disk full")
    monkeypatch.setattr(pd.DataFrame, "to_csv", broken)
    with pytest.raises(OSError, match="disk full"):
        AH._write_cache(pd.DataFrame({"a": [1]}), cache, {})
    assert cache.read_text() == "old" and list(tmp_path.iterdir()) == [cache]


# longest sleep period per day: one without a time in bed never wins ------------------------------------------
@pytest.fixture
def two_periods():
    """One day with a full night (HR 60 in every epoch) and a record with no time in bed and no HR."""
    full = {"day": "2020-05-01", "type": "long_sleep", "time_in_bed": 28800.0,
            "sleep_phase_5_min": "4" + "2" * 60 + "3" * 12,
            "bedtime_start": "2020-05-01T00:00:00+00:00", "bedtime_end": "2020-05-01T08:00:00+00:00",
            "heart_rate": {"interval": 300.0, "items": [60.0] * 73, "timestamp": "2020-05-01T00:00:00+00:00"},
            "hrv": {"interval": 300.0, "items": [30.0] * 73, "timestamp": "2020-05-01T00:00:00+00:00"}}
    empty = {"time_in_bed": np.nan, "sleep_phase_5_min": None, "heart_rate": None, "hrv": None}
    return pd.DataFrame([full, {**full, **empty}])


def test_weekly_shift_ignores_a_period_without_time_in_bed(two_periods, monkeypatch):
    monkeypatch.setattr(WS, "night_features", lambda r: {"tib": r["time_in_bed"]})
    n = pd.DataFrame(index=pd.to_datetime(["2020-05-01"]))
    assert WS.add_features(n, two_periods)["tib"].tolist() == [28800.0]


def test_stage_check_ignores_a_period_without_time_in_bed(two_periods, monkeypatch):
    monkeypatch.setattr(SC, "load", lambda endpoint: two_periods)
    assert SC.ppg_valid().tolist() == [1.0]


def test_mad_trial_ignores_a_period_without_time_in_bed(two_periods, monkeypatch):
    monkeypatch.setattr(LC, "load", lambda endpoint: two_periods)
    assert len(MT.per_bout_table([pd.Timestamp("2020-05-01")])) == 1


# strict JSON ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("mod", [DR, WS])
def test_json_output_refuses_nan(mod, monkeypatch):
    """If the sanitizer ever misses a NaN, fail instead of printing invalid JSON."""
    import build_nightly
    monkeypatch.setattr(mod, "json_sanitize", lambda o: {"x": float("nan")})
    if mod is DR:
        monkeypatch.setattr(DR, "build", lambda: None)
        monkeypatch.setattr(DR, "assemble", lambda *a: None)
        monkeypatch.setattr(DR, "analyse", lambda f: {})
    else:
        monkeypatch.setattr(build_nightly, "build", lambda: None)
        monkeypatch.setattr(WS, "section", lambda n: {})
    with pytest.raises(ValueError, match="JSON compliant"):
        mod.main(["--json"])
