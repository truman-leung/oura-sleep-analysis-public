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
        ("tennis", "2020-12-14T20:10:00-05:00", "2020-12-14T21:18:00-05:00"),
        ("walking", "2020-12-14T23:00:00-05:00", "2020-12-14T23:30:00-05:00"),   # light: ignored
        ("tennis", "2020-12-15T20:00:00-05:00", "2020-12-15T21:00:00-05:00"),  # after that bedtime
        ("hiking", "2020-12-10T10:00:00-05:00", "2020-12-10T12:00:00-05:00"),     # > 24 h before 12-12 bed
    ])
    bed = pd.Series(pd.to_datetime(["2020-12-15T00:42:00-05:00", "2020-12-12T23:00:00-05:00"]),
                    index=pd.to_datetime(["2020-12-15", "2020-12-13"]))
    h = B.workout_to_bed_hours(bed, w)
    assert round(h["2020-12-15"], 1) == 3.4
    assert pd.isna(h["2020-12-13"])


def test_workout_to_bed_hours_empty():
    bed = pd.Series(pd.to_datetime(["2020-12-15T00:42:00-05:00"]), index=pd.to_datetime(["2020-12-15"]))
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
    idx = pd.to_datetime(["2020-12-13", "2020-12-14", "2020-12-15"])
    n = pd.DataFrame({"awake_min": [80.0, 85.0, 110.0], "late_workout": [False, False, True],
                      "workout_to_bed_h": [None, 30.0, 3.4]}, index=idx)
    s = CI.snapshot(n)
    assert s["nights"][-1]["late_workout_h"] == 3.4
    assert "late_workout_h" not in s["nights"][0]
    out = CI.compact({"today": "2020-12-15", "snapshot": s})
    assert "late workout (not adjusted): 12-15 3.4 h before bed" in out


def test_compact_late_workout_tag_without_gap():
    idx = pd.to_datetime(["2020-12-15"])
    n = pd.DataFrame({"awake_min": [90.0], "late_workout": [True], "workout_to_bed_h": [None]}, index=idx)
    out = CI.compact({"today": "2020-12-15", "snapshot": CI.snapshot(n)})
    assert "late workout (not adjusted): 12-15 tagged" in out


def test_all_workouts_merges_sources_and_tolerates_missing():
    oura = _workouts([("tennis", "2020-12-14T20:10:00-05:00", "2020-12-14T21:18:00-05:00")])
    ah = _workouts([("tennis", "2020-11-02T20:00:00-05:00", "2020-11-02T21:30:00-05:00")])
    w = B.all_workouts(oura, ah)
    assert len(w) == 2 and set(w.source) == {"oura", "apple_health"}
    assert len(B.all_workouts(oura, None)) == 1
    bed = pd.Series(pd.to_datetime(["2020-11-03T00:30:00-05:00"]), index=pd.to_datetime(["2020-11-03"]))
    assert round(B.workout_to_bed_hours(bed, w)["2020-11-03"], 1) == 3.0
