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


def _xml(path, n=1, unit="kg", value="80"):
    rec = (f'<Record type="HKQuantityTypeIdentifierBodyMass" sourceName="Scale" unit="{unit}" '
           'startDate="2020-01-{d:02d} 08:00:00 -0500" endDate="2020-01-{d:02d} 08:00:00 -0500" value="' + value + '">'
           '<MetadataEntry key="k" value="v"/></Record>')
    path.write_text('<?xml version="1.0"?><HealthData locale="en">'
                    + "".join(rec.format(d=i % 28 + 1) for i in range(n)) + "</HealthData>")


def _point_at(monkeypatch, tmp_path):
    monkeypatch.setattr(A, "XML", tmp_path / "export.xml")
    monkeypatch.setattr(A, "CACHE", tmp_path / "records.csv.gz")
    monkeypatch.setattr(A, "WORKOUT_CACHE", tmp_path / "workouts.csv.gz")


def test_parser_drops_finished_records_from_the_root(tmp_path):
    _xml(tmp_path / "e.xml", n=5000)
    import xml.etree.ElementTree as ET
    roots, real = [], ET.iterparse

    def spy(*a, **k):
        for ev, el in real(*a, **k):
            if el.tag == "HealthData":
                roots.append(el)
            if roots:
                spy.most = max(spy.most, len(roots[0]))
            yield ev, el
    spy.most = 0
    old, A.iterparse = A.iterparse, spy
    try:
        for _ in A._elements(tmp_path / "e.xml"):
            pass
    finally:
        A.iterparse = old
    assert roots and spy.most < 500                           # iterparse reads ahead one chunk, not the whole file


def test_weight_converts_kg_and_keeps_lb(tmp_path, monkeypatch):
    _point_at(monkeypatch, tmp_path)
    _xml(A.XML, unit="kg", value="80")
    assert abs(A.weight(A.load()).lb.iloc[0] - 176.37) < 0.01
    legacy = A.load().drop(columns="unit")                      # a cache written before units were kept
    assert A.weight(legacy).lb.iloc[0] == 80


def test_cache_rebuilds_when_the_export_changes(tmp_path, monkeypatch):
    import os
    _point_at(monkeypatch, tmp_path)
    _xml(A.XML, value="80")
    assert A.load().value.tolist() == ["80"]
    st = A.XML.stat()
    _xml(A.XML, value="81.5")
    os.utime(A.XML, ns=(st.st_atime_ns, st.st_mtime_ns))         # same mtime, new size
    assert A.load().value.tolist() == ["81.5"]
    A.XML.unlink()
    assert A.load().value.tolist() == ["81.5"]                  # the cache outlives a removed export
    assert not list(tmp_path.glob(".*tmp"))


def test_unstamped_cache_is_kept_unless_the_export_is_newer(tmp_path, monkeypatch):
    import os
    _point_at(monkeypatch, tmp_path)
    _xml(A.XML)
    A.load()
    A._stamp_path(A.CACHE).unlink()
    t = A.CACHE.stat().st_mtime
    os.utime(A.XML, (t - 100, t - 100))
    assert not A._stale(A.CACHE, A.XML)
    os.utime(A.XML, (t + 100, t + 100))
    assert A._stale(A.CACHE, A.XML)


def test_garmin_watch_is_garmin():
    assert A.device_of("Garmin Watch", "") == "garmin"
    assert A.device_of("Connect", "name:Garmin watch") == "garmin"


def test_nightly_without_sleep_records_is_empty_with_columns():
    hr = pd.DataFrame([dict(kind="hr", device="watch", start=T("2024-01-02 02:00"), end=T("2024-01-02 02:00"), value="52")])
    assert list(A.nightly(hr).columns) == A.NIGHTLY_COLS and A.nightly(hr).empty
    in_bed = pd.DataFrame([seg("watch", "2024-01-01 23:00", "2024-01-02 07:00", "InBed")])
    assert A.nightly(in_bed).empty


def test_nightly_columns_match_the_empty_frame():
    d = pd.DataFrame([seg("watch", "2024-01-01 23:00", "2024-01-02 06:00")])
    assert sorted(A.nightly(d).columns) == sorted(A.NIGHTLY_COLS)


def test_tied_sessions_keep_one():
    d = pd.DataFrame([seg("watch", "2024-01-01 21:00", "2024-01-01 23:00"),
                      seg("watch", "2024-01-02 03:00", "2024-01-02 05:00")])
    n = A.nightly(d)
    assert n.asleep_min.tolist() == [120] and n.span_h.tolist() == [2]
