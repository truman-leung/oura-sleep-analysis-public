"""Tag → night mapping uses the tag's recorded time (start_time, local offset), and caffeine logged late in
the day flags the next night as late_caffeine (scripts/build_nightly.py)."""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_nightly as B  # noqa: E402


def _flags(monkeypatch, rows):
    tags = pd.DataFrame(rows)
    for c in ["custom_name", "tag_type_code", "start_day", "start_time", "comment"]:
        if c not in tags:
            tags[c] = None
    monkeypatch.setattr(B, "load", lambda ep: tags)
    monkeypatch.setattr(B, "USER_REPORTED_FLAGS", {})
    return B.flag_tags()


def _has(f, day, flag):
    d = pd.Timestamp(day)
    return d in f.index and bool(f.loc[d, flag])


def test_evening_caffeine_tag_flags_next_night(monkeypatch):
    f = _flags(monkeypatch, [dict(tag_type_code="tag_generic_caffeine", start_day="2020-03-05",
                                  start_time="2020-03-05T21:10:37-05:00")])
    assert _has(f, "2020-03-06", "late_caffeine")
    assert not _has(f, "2020-03-05", "late_caffeine")


@pytest.mark.parametrize("code,name", [("tag_generic_coffee", None), ("custom", "Coffee"), ("custom", "caffeine")])
def test_afternoon_coffee_or_caffeine_is_late(monkeypatch, code, name):
    f = _flags(monkeypatch, [dict(tag_type_code=code, custom_name=name, start_day="2020-07-01",
                                  start_time="2020-07-01T15:05:00-04:00")])
    assert _has(f, "2020-07-02", "late_caffeine")


def test_morning_coffee_is_not_late(monkeypatch):
    f = _flags(monkeypatch, [dict(tag_type_code="tag_generic_coffee", start_day="2020-03-05",
                                  start_time="2020-03-05T07:30:00-05:00")])
    assert not f.get("late_caffeine", pd.Series(dtype=bool)).any()


def test_just_before_cutoff_is_not_late(monkeypatch):
    f = _flags(monkeypatch, [dict(tag_type_code="tag_generic_caffeine", start_day="2020-03-05",
                                  start_time="2020-03-05T13:59:00-05:00")])
    assert not f.get("late_caffeine", pd.Series(dtype=bool)).any()


def test_recorded_time_wins_over_start_day(monkeypatch):
    # The tag's own time is the evening of 02-11 even though start_day says 02-12: the night is 02-12.
    # A morning tag recorded at 07:00 on 02-14 describes the night ending 02-14 whatever start_day says.
    f = _flags(monkeypatch, [
        dict(tag_type_code="tag_sleep_alcohol", start_day="2021-02-12", start_time="2021-02-11T21:00:00-05:00"),
        dict(custom_name="Woke thirsty", tag_type_code="custom", start_day="2021-02-13",
             start_time="2021-02-14T07:00:00-05:00"),
    ])
    assert _has(f, "2021-02-12", "alcohol") and not _has(f, "2021-02-13", "alcohol")
    assert _has(f, "2021-02-14", "woke_thirsty") and not _has(f, "2021-02-13", "woke_thirsty")


def test_local_offset_not_utc(monkeypatch):
    # 21:00 at -05:00 is 02:00 UTC the next day; the local evening time is what counts.
    f = _flags(monkeypatch, [dict(tag_type_code="tag_generic_caffeine", start_day="2020-03-05",
                                  start_time="2020-03-05T21:00:00-05:00")])
    assert _has(f, "2020-03-06", "late_caffeine") and not _has(f, "2020-03-07", "late_caffeine")


def test_mad_tag_day_uses_recorded_time():
    assert B.mad_tag_day("2021-02-12", "2021-02-11T22:00:00-05:00") == pd.Timestamp("2021-02-12")
    assert B.mad_tag_day("2021-02-12", "2021-02-12T08:00:00-05:00") == pd.Timestamp("2021-02-12")
    assert B.mad_tag_day("2021-02-12", None) == pd.Timestamp("2021-02-12")


def test_late_caffeine_still_step_excluded():
    assert "late_caffeine" in B.STEP_EXCLUDE_FLAGS


def _daily_coffee(days, time="07:30:00", offset="-05:00"):
    return [dict(tag_type_code="tag_generic_coffee", start_day=d, start_time=f"{d}T{time}{offset}") for d in days]


def test_routine_coffee_shifted_by_travel_is_not_late(monkeypatch):
    # A repeating 07:30 coffee tag shows as 14:30 at +02:00 while away: still the morning routine.
    monkeypatch.setattr(B, "HOME_TZ", "America/New_York")
    home = _daily_coffee([f"2020-11-{d:02d}" for d in range(1, 11)])
    away = _daily_coffee(["2021-01-24", "2021-01-25"], time="14:30:00", offset="+02:00")
    f = _flags(monkeypatch, home + away)
    assert not f.get("late_caffeine", pd.Series(dtype=bool)).any()


def test_off_routine_afternoon_coffee_still_late(monkeypatch):
    monkeypatch.setattr(B, "HOME_TZ", "America/New_York")
    home = _daily_coffee([f"2020-11-{d:02d}" for d in range(1, 11)])
    extra = [dict(tag_type_code="tag_generic_coffee", start_day="2021-01-22", start_time="2021-01-22T16:40:00-05:00"),
             dict(tag_type_code="tag_generic_caffeine", start_day="2021-01-23", start_time="2021-01-23T21:10:37-05:00")]
    f = _flags(monkeypatch, home + extra)
    assert _has(f, "2021-01-23", "late_caffeine") and _has(f, "2021-01-24", "late_caffeine")


def test_routine_needs_enough_repeats(monkeypatch):
    # Two afternoon coffees at the same time are not a routine: both still count as late.
    monkeypatch.setattr(B, "HOME_TZ", "America/New_York")
    f = _flags(monkeypatch, _daily_coffee(["2021-01-03", "2021-01-04"], time="15:30:00"))
    assert _has(f, "2021-01-04", "late_caffeine") and _has(f, "2021-01-05", "late_caffeine")
