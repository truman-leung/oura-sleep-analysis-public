"""Late-workout flag: workout end -> bedtime gap, the late-workout tag, and the check-in line."""
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_nightly as B  # noqa: E402
import checkin as CI  # noqa: E402


def _workouts(rows):
    return pd.DataFrame(rows, columns=["activity", "start_datetime", "end_datetime"])


def test_workout_to_bed_hours_uses_latest_hard_workout_before_bed():
    w = _workouts([
        ("tennis", "2021-02-15T20:10:00-05:00", "2021-02-15T21:18:00-05:00"),
        ("walking", "2021-02-15T23:00:00-05:00", "2021-02-15T23:30:00-05:00"),   # light: ignored
        ("tennis", "2021-02-16T20:00:00-05:00", "2021-02-16T21:00:00-05:00"),  # after that bedtime
        ("hiking", "2021-02-11T10:00:00-05:00", "2021-02-11T12:00:00-05:00"),     # > 24 h before 02-13 bed
    ])
    bed = pd.Series(pd.to_datetime(["2021-02-16T00:42:00-05:00", "2021-02-13T23:00:00-05:00"]),
                    index=pd.to_datetime(["2021-02-16", "2021-02-14"]))
    h = B.workout_to_bed_hours(bed, w)
    assert round(h["2021-02-16"], 1) == 3.4
    assert pd.isna(h["2021-02-14"])


def test_workout_to_bed_hours_empty():
    bed = pd.Series(pd.to_datetime(["2021-02-16T00:42:00-05:00"]), index=pd.to_datetime(["2021-02-16"]))
    assert B.workout_to_bed_hours(bed, _workouts([])).isna().all()


def test_late_workout_tag_pattern_and_defaults():
    pat = B.FLAG_TAGS["late_workout"]
    for s in ["late workout", "late_workout".replace("_", " "), "tag_generic_late_workout"]:
        assert re.match(pat, s)
    assert not re.match(pat, "workout")
    assert "late_workout" not in B.STEP_EXCLUDE_FLAGS   # ordinary life, not a confounder that drops the night
    assert B.LATE_WORKOUT_HOURS == 6
    assert "walking" in B.LIGHT_WORKOUTS


def test_snapshot_and_compact_show_late_workout():
    idx = pd.to_datetime(["2021-02-14", "2021-02-15", "2021-02-16"])
    n = pd.DataFrame({"awake_min": [80.0, 85.0, 110.0], "late_workout": [False, False, True],
                      "workout_to_bed_h": [None, 30.0, 3.4]}, index=idx)
    s = CI.snapshot(n)
    assert s["nights"][-1]["late_workout_h"] == 3.4
    assert "late_workout_h" not in s["nights"][0]
    out = CI.compact({"today": "2021-02-16", "snapshot": s})
    assert "late workout (not adjusted): 02-16 3.4 h before bed" in out


def test_compact_late_workout_tag_without_gap():
    idx = pd.to_datetime(["2021-02-16"])
    n = pd.DataFrame({"awake_min": [90.0], "late_workout": [True], "workout_to_bed_h": [None]}, index=idx)
    out = CI.compact({"today": "2021-02-16", "snapshot": CI.snapshot(n)})
    assert "late workout (not adjusted): 02-16 tagged" in out


def test_all_workouts_merges_sources_and_tolerates_missing():
    oura = _workouts([("tennis", "2021-02-15T20:10:00-05:00", "2021-02-15T21:18:00-05:00")])
    ah = _workouts([("tennis", "2021-01-04T20:00:00-05:00", "2021-01-04T21:30:00-05:00")])
    w = B.all_workouts(oura, ah)
    assert len(w) == 2 and set(w.source) == {"oura", "apple_health"}
    assert len(B.all_workouts(oura, None)) == 1
    bed = pd.Series(pd.to_datetime(["2021-01-05T00:30:00-05:00"]), index=pd.to_datetime(["2021-01-05"]))
    assert round(B.workout_to_bed_hours(bed, w)["2021-01-05"], 1) == 3.0
