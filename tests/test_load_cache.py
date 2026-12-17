import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _loader():
    spec = importlib.util.spec_from_file_location("load_cache", ROOT / "scripts" / "load_cache.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _seed(endpoint, rows, fetched, name, sandbox=False):
    from oura_mcp import config
    folder = config.CACHE_DIR / ("_sandbox/" + endpoint if sandbox else endpoint)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps({"endpoint": endpoint, "fetched_utc": fetched,
                                           "count": len(rows), "meta": {}, "data": rows}))


def test_newest_file_wins_by_fetched_utc_not_filename():
    # filename order deliberately disagrees with fetched_utc order
    _seed("sleep", [{"id": "a", "day": "2020-12-03", "average_hrv": 20}], "2020-12-07T00:00:00+00:00", "a.json")
    _seed("sleep", [{"id": "a", "day": "2020-12-03", "average_hrv": 15},
                    {"id": "b", "day": "2020-12-04", "average_hrv": 18}], "2020-12-04T00:00:00+00:00", "z.json")
    df = _loader().load("sleep")
    assert len(df) == 2
    assert df.set_index("id").loc["a", "average_hrv"] == 20


def test_ignores_sandbox():
    _seed("sleep", [{"id": "a", "day": "2020-12-03"}], "2020-12-04T00:00:00+00:00", "real.json")
    _seed("sleep", [{"id": "fake", "day": "2020-12-03"}], "2020-12-09T00:00:00+00:00", "s.json", sandbox=True)
    assert list(_loader().load("sleep")["id"]) == ["a"]


def test_heartrate_dedupes_on_timestamp_and_source():
    rows_old = [{"timestamp": "2020-12-05T10:00:00+00:00", "source": "awake", "bpm": 60},
                {"timestamp": "2020-12-05T10:00:00+00:00", "source": "workout", "bpm": 120}]
    rows_new = [{"timestamp": "2020-12-05T10:00:00+00:00", "source": "awake", "bpm": 61}]
    _seed("heartrate", rows_old, "2020-12-05T00:00:00+00:00", "1.json")
    _seed("heartrate", rows_new, "2020-12-06T00:00:00+00:00", "2.json")
    df = _loader().load("heartrate")
    assert len(df) == 2
    assert df[df.source == "awake"].bpm.item() == 61


def test_battery_without_source_dedupes_on_timestamp():
    _seed("ring_battery_level", [{"timestamp": "t1", "level": 50}], "2020-12-05T00:00:00+00:00", "1.json")
    _seed("ring_battery_level", [{"timestamp": "t1", "level": 49}], "2020-12-06T00:00:00+00:00", "2.json")
    df = _loader().load("ring_battery_level")
    assert len(df) == 1 and df.level.item() == 49


def test_snapshot_dict_payload_and_missing_endpoint():
    _seed("personal_info", {"id": "u", "age": 30}, "2020-12-05T00:00:00+00:00", "1.json")
    _seed("personal_info", {"id": "u", "age": 31}, "2020-12-06T00:00:00+00:00", "2.json")
    mod = _loader()
    df = mod.load("personal_info")
    assert len(df) == 1 and df.age.item() == 31
    assert mod.load("session").empty


def test_tag_deleted_in_app_is_dropped_when_newer_fetch_covers_its_day():
    old = [{"id": "keep", "start_day": "2020-12-01", "custom_name": "groggy 2"},
           {"id": "gone", "start_day": "2020-12-03", "custom_name": "groggy 4"},
           {"id": "fix", "start_day": "2020-12-03", "custom_name": "groggy 3"}]
    new = [{"id": "fix", "start_day": "2020-12-03", "custom_name": "groggy 3"}]
    _seed("enhanced_tag", old, "2020-12-03T10:00:00+00:00", "2020-12-01_2020-12-03__20201203T100000Z.json")
    _seed("enhanced_tag", new, "2020-12-03T12:00:00+00:00", "2020-12-02_2020-12-04__20201204T120000Z.json")
    df = _loader().load("enhanced_tag")
    # "gone" was deleted in the app: the newer fetch covers its day and lacks it
    assert sorted(df.id) == ["fix", "keep"]


def test_deletion_rule_ignores_files_without_a_date_range_and_other_endpoints():
    _seed("enhanced_tag", [{"id": "a", "start_day": "2020-12-03"}], "2020-12-03T10:00:00+00:00", "a.json")
    _seed("enhanced_tag", [{"id": "b", "start_day": "2020-12-03"}], "2020-12-03T12:00:00+00:00", "b.json")
    assert sorted(_loader().load("enhanced_tag").id) == ["a", "b"]
    _seed("sleep", [{"id": "s1", "day": "2020-12-03"}], "2020-12-03T10:00:00+00:00", "2020-12-03_2020-12-03__1.json")
    _seed("sleep", [{"id": "s2", "day": "2020-12-03"}], "2020-12-03T12:00:00+00:00", "2020-12-03_2020-12-03__2.json")
    assert sorted(_loader().load("sleep").id) == ["s1", "s2"]


def test_end_day_of_a_fetch_is_not_authoritative_for_deletions():
    # evening tags on a fetch's end day can be missing from it (Oura filters tags by UTC date), so a newer
    # fetch ending on that day must not drop a tag an older, wider fetch returned
    _seed("enhanced_tag", [{"id": "eve", "start_day": "2020-12-03", "custom_name": "Energy 4"}],
          "2020-12-04T03:50:00+00:00", "2020-12-03_2020-12-04__20201204T035000Z.json")
    _seed("enhanced_tag", [], "2020-12-04T04:00:00+00:00", "2020-12-01_2020-12-03__20201204T040000Z.json")
    _seed("enhanced_tag", [{"id": "x", "start_day": "2020-12-02"}], "2020-12-04T04:00:00+00:00",
          "2020-12-01_2020-12-03__20201204T040001Z.json")
    assert sorted(_loader().load("enhanced_tag").id) == ["eve", "x"]
