import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import load_apple_health as A  # noqa: E402

T = lambda s: pd.Timestamp(s, tz="America/New_York").tz_convert("UTC")


def seg(device, start, end, value="AsleepCore"):
    return dict(kind="sleep", device=device, start=T(start), end=T(end), value=value)


def test_union_minutes_merges_overlaps():
    d = pd.DataFrame([seg("watch", "2024-01-01 23:00", "2024-01-02 01:00"),
                      seg("watch", "2024-01-02 00:30", "2024-01-02 02:00"),
                      seg("watch", "2024-01-02 03:00", "2024-01-02 03:30")])
    assert A.union_minutes(d) == 210


def test_main_session_keys_to_wake_day_and_drops_naps():
    rows = [seg("garmin", "2024-01-01 23:30", "2024-01-02 03:00"),
            seg("garmin", "2024-01-02 03:10", "2024-01-02 07:00", "AsleepDeep"),
            seg("garmin", "2024-01-02 15:00", "2024-01-02 15:40")]          # afternoon nap
    hr = [dict(kind="hr", device="garmin", start=T("2024-01-02 02:00"), end=T("2024-01-02 02:00"), value="52"),
          dict(kind="hr", device="garmin", start=T("2024-01-02 15:20"), end=T("2024-01-02 15:20"), value="40")]
    n = A.nightly(pd.DataFrame(rows + hr))
    row = n[n.night == pd.Timestamp("2024-01-02")].iloc[0]
    assert row.asleep_min == 440 and row.deep_min == 230
    assert row.hr_min == 52                     # nap HR sample is outside the main span
    assert (n.night == pd.Timestamp("2024-01-03")).sum() == 0 or n[n.night == pd.Timestamp("2024-01-03")].asleep_min.iloc[0] == 40


def test_device_labels():
    assert A.device_of("Someone’s Apple Watch", "") == "watch"
    assert A.device_of("Connect", "") == "garmin"
    assert A.device_of("Oura", "") == "oura"


def test_parse_workouts_from_xml(tmp_path):
    x = tmp_path / "export.xml"
    x.write_text(
        '<?xml version="1.0"?><HealthData>'
        '<Record type="HKQuantityTypeIdentifierHeartRate" sourceName="w" startDate="2020-01-01 10:00:00 -0500" '
        'endDate="2020-01-01 10:00:00 -0500" value="60"/>'
        '<Workout workoutActivityType="HKWorkoutActivityTypeTennis" duration="60" durationUnit="min" '
        'sourceName="Someone’s Apple Watch" startDate="2020-01-01 20:10:00 -0500" endDate="2020-01-01 21:15:00 -0500">'
        '<MetadataEntry key="k" value="v"/></Workout>'
        '<Workout workoutActivityType="HKWorkoutActivityTypeTraditionalStrengthTraining" duration="30" '
        'durationUnit="min" sourceName="Connect" startDate="2020-01-02 18:00:00 -0500" endDate="2020-01-02 18:30:00 -0500"/>'
        '</HealthData>')
    w = A.parse_workouts(x)
    assert list(w.activity) == ["tennis", "traditional_strength_training"]
    assert list(w.device) == ["watch", "garmin"]
    assert pd.Timestamp(w.end_datetime.iloc[0]) == pd.Timestamp("2020-01-01 21:15:00-05:00")


def test_activity_name():
    assert A.activity_name("HKWorkoutActivityTypeTennis") == "tennis"
    assert A.activity_name("HKWorkoutActivityTypeHighIntensityIntervalTraining") == "high_intensity_interval_training"
