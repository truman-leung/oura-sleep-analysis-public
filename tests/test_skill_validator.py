import json
from datetime import date, datetime, timedelta, timezone

import pytest

from skillpaths import add

add("oura-biometric-validator")
import audit_oura_schema as aud  # noqa: E402
import compute_autonomic_stats as cas  # noqa: E402

TZ = timezone(timedelta(hours=-5))


def night(day: date, hrv=20.0, low=58, nadir_bin=30, offset=-5, reason="foreground_sleep_analysis",
          typ="long_sleep", n=96):
    tz = timezone(timedelta(hours=offset))
    start = datetime.combine(day - timedelta(days=1), datetime.min.time(), tz) + timedelta(hours=23)
    end = start + timedelta(minutes=5 * n)
    hr = [65.0] * n
    hr[nadir_bin] = low
    phases = ("4" + "2" * 20 + "1" * 10 + "3" * 10) * (n // 41) + "2" * (n % 41)
    c = {k: phases.count(v) * 300 for k, v in (("deep_sleep_duration", "1"), ("light_sleep_duration", "2"),
                                                ("rem_sleep_duration", "3"), ("awake_time", "4"))}
    return {"id": f"{typ}-{day}", "day": day.isoformat(), "type": typ, "bedtime_start": start.isoformat(),
            "bedtime_end": end.isoformat(), "time_in_bed": n * 300, "average_hrv": hrv,
            "lowest_heart_rate": low, "average_heart_rate": 62.0, "sleep_phase_5_min": phases,
            "sleep_analysis_reason": reason, "sleep_algorithm_version": "v2",
            "heart_rate": {"timestamp": start.isoformat(), "interval": 300, "items": hr},
            "hrv": {"timestamp": start.isoformat(), "interval": 300, "items": [hrv] * n}, **c}


@pytest.fixture
def payload(tmp_path):
    d0 = date(2020, 1, 2)
    recs = [night(d0 + timedelta(days=i), hrv=20 + (i % 3)) for i in range(40)]
    recs[-1]["average_hrv"] = 8.0  # acute drop on the last night
    recs[-2]["sleep_analysis_reason"] = "bedtime_edit"
    recs[35]["heart_rate"]["items"] = [None] * 96  # PPG dropout
    for i in range(30, 34):
        recs[i] = night(d0 + timedelta(days=i), offset=3)  # travel east +8 h
    recs.append(night(d0 + timedelta(days=5), typ="late_nap", n=12, nadir_bin=3))
    p = tmp_path / "sleep.json"
    p.write_text(json.dumps({"data": recs}))
    act = tmp_path / "act.json"
    act.write_text(json.dumps({"data": [{"id": f"a{i}", "day": (d0 + timedelta(days=i)).isoformat(),
                                         "active_calories": 300 + 100 * (i >= 35)} for i in range(40)]}))
    return p, act


def test_audit_flags_bedtime_edit_ppg_and_timezone(payload, capsys):
    p, _ = payload
    assert aud.main(["--input", str(p)]) == 0
    out = json.loads(capsys.readouterr().out)["summary"]
    assert out["records_by_type"]["late_nap"] == 1 and out["long_sleep_nights"] == 40
    assert out["bedtime_edit_days"] == ["2020-02-09"]
    assert "2020-02-06" in out["ppg"]["low_validity_nights(<80% bins)"]
    assert out["hypnogram"]["dataset_mapping"]["encoding_confirmed"] is True
    assert {c["day"] for c in out["changepoints"] if c["field"] == "utc_offset_h"} == {"2020-02-01", "2020-02-05"}


def test_stats_baseline_swc_alert_nadir_and_load(payload, capsys):
    p, act = payload
    assert cas.main(["--input", str(p), "--activity", str(act), "--nights", "40"]) == 0
    out = json.loads(capsys.readouterr().out)
    rows = {r["day"]: r for r in out["nights_tail"]}
    last = rows["2020-02-10"]
    assert last["acute_alert"] is True and last["z_ln_today"] < -1.5
    assert rows["2020-01-03"]["base_n"] == 1 and rows["2020-01-03"]["z_ln7"] is None  # no leakage, no baseline yet
    assert rows["2020-01-21"]["hr_nadir_pct"] == pytest.approx(100 * 30 / 96, abs=0.2)
    assert rows["2020-01-21"]["nadir_shape"] == "early"
    mask = out["jetlag_masks"]
    assert mask[0]["direction"] == "east" and mask[0]["mask_days"] == 10
    assert mask[1]["direction"] == "west" and mask[1]["mask_days"] == 8
    assert out["load_latest"]["load_delta"] > 0  # recent load above the prior chronic EWMA
    assert -100 <= out["sleep_regularity"]["sri"] <= 100


def test_baseline_excludes_ranges(payload, capsys):
    p, act = payload
    cas.main(["--input", str(p), "--activity", str(act), "--nights", "40", "--exclude", "2020-02-01:2020-02-04"])
    rows = {r["day"]: r for r in json.loads(capsys.readouterr().out)["nights_tail"]}
    assert rows["2020-02-02"]["excluded"] is True
    assert rows["2020-02-10"]["base_n"] == 24  # 28 prior days minus 4 excluded


def test_ewma_is_uncoupled():
    load = cas.ewma_load([{"day": f"2020-01-0{i}", "active_calories": v} for i, v in enumerate([100, 100, 500], 1)])
    assert load[2]["ewma28_prior"] == pytest.approx(100.0)  # chronic does not include today's 500
    assert load[2]["ewma7"] == pytest.approx(100 + 0.25 * 400)


def test_stage_bias_matches_altini_table():
    # Deep: bias = 26.85 - 0.32*ref. At ref 60 min Oura reads 60 + 7.65 = 67.65 -> bias 7.65
    assert cas.stage_bias(67.65, "deep") == pytest.approx(7.65, abs=0.01)
    # REM: at ref 30 min Oura reads 30 + 42.83 - 13.5 = 59.33 -> bias 29.33 (flagged)
    assert cas.stage_bias(59.33, "rem") == pytest.approx(29.33, abs=0.01)


# --- regression tests for the 2021-02-08 fixes ---------------------------------------------
import _oura_io as oio  # noqa: E402


def test_stage_bias_clamps_negative_reference():
    # Oura deep below the intercept would imply negative PSG minutes; clamp ref at 0 -> bias = a.
    assert cas.stage_bias(10.0, "deep") == pytest.approx(26.85)
    assert cas.stage_bias(0.0, "rem") == pytest.approx(42.83)
    assert cas.stage_bias(None, "deep") is None


def test_idless_records_dedupe_by_timestamp_and_source(tmp_path):
    d = tmp_path / "heartrate"
    d.mkdir()
    old = {"fetched_utc": "2021-02-02T00:00:00Z", "data": [
        {"timestamp": "2021-02-01T03:00:00+00:00", "source": "sleep", "bpm": 60},
        {"timestamp": "2021-02-01T03:00:00+00:00", "source": "awake", "bpm": 70}]}
    new = {"fetched_utc": "2021-02-03T00:00:00Z", "data": [
        {"timestamp": "2021-02-01T03:00:00+00:00", "source": "sleep", "bpm": 58}]}
    # newer file sorts first by name, so "newest fetch wins" must not depend on file order
    (d / "a.json").write_text(json.dumps(new))
    (d / "b.json").write_text(json.dumps(old))
    recs, _ = oio.load_endpoint("heartrate", tmp_path)
    got = {(r["timestamp"], r["source"]): r["bpm"] for r in recs}
    assert len(recs) == 2
    assert got[("2021-02-01T03:00:00+00:00", "sleep")] == 58
    assert got[("2021-02-01T03:00:00+00:00", "awake")] == 70


def _sri_nights(offsets):
    """Identical local 23:00-07:00 nights; offsets[i] is night i's UTC offset in hours."""
    out = []
    d0 = date(2020, 3, 1)
    for i, off in enumerate(offsets):
        day = d0 + timedelta(days=i)
        r = night(day, offset=off, n=96)
        r["sleep_phase_5_min"] = "2" * 96
        out.append(r)
    return out, d0, d0 + timedelta(days=len(offsets))


def test_sleep_regularity_independent_of_host_tz(monkeypatch):
    import time
    recs, a, b = _sri_nights([-5] * 6)
    res = []
    for tz in ("UTC", "Asia/Tokyo", "America/Los_Angeles"):
        monkeypatch.setenv("TZ", tz)
        time.tzset()
        res.append(cas.sleep_regularity(recs, a, b))
    monkeypatch.delenv("TZ")
    time.tzset()
    assert res[0] == res[1] == res[2]
    # 5 mornings + 4 evenings: an evening belongs to the next day's record, so the last one is unknown, not wake
    assert res[0]["sri"] == 100.0 and res[0]["pairs_5min"] == 9 * 144


def test_sleep_regularity_dst_shift_keeps_same_clock_schedule_regular():
    # Same 23:00 local bedtime across the spring-forward change (-5 -> -4) scores exactly like a
    # schedule with no DST change; a UTC grid would count the 1-h shift as irregular.
    const, a, b = _sri_nights([-5] * 6)
    dst, _, _ = _sri_nights([-5, -5, -5, -4, -4, -4])
    assert cas.sleep_regularity(dst, a, b) == cas.sleep_regularity(const, a, b)


# --- edge cases: standalone files, empty data, travel across the date line, gaps ------------
def test_standalone_file_never_reads_the_project_cache(payload, tmp_path, monkeypatch, capsys):
    p, _ = payload
    cache = tmp_path / "personal_cache"
    for ep, row in (("daily_activity", {"id": "x", "day": "2020-02-10", "active_calories": 999}),
                    ("ring_configuration", {"id": "personal-ring", "hardware_type": "gen4", "firmware_version": "9"})):
        (cache / ep).mkdir(parents=True)
        (cache / ep / "a.json").write_text(json.dumps({"fetched_utc": "2020-01-01", "data": [row]}))
    monkeypatch.setattr(oio, "DEFAULT_CACHE", cache)
    assert cas.main(["--input", str(p)]) == 0
    assert json.loads(capsys.readouterr().out)["load_latest"] is None
    assert aud.main(["--input", str(p)]) == 0
    assert json.loads(capsys.readouterr().out)["summary"]["ring_configuration_history"] == []
    # a cache directory passed as --input still supplies its own ring_configuration
    (cache / "sleep").mkdir()
    (cache / "sleep" / "s.json").write_text(p.read_text())
    assert aud.main(["--input", str(cache)]) == 0
    hist = json.loads(capsys.readouterr().out)["summary"]["ring_configuration_history"]
    assert [h["ring"] for h in hist] == ["personal-ring"]


def test_encoding_not_confirmed_without_hypnograms():
    assert aud.mapping_check([])["encoding_confirmed"] is None
    r = night(date(2020, 1, 2))
    r["sleep_phase_5_min"] = None
    assert aud.mapping_check([r])["encoding_confirmed"] is None
    assert aud.audit([])["summary"]["hypnogram"]["dataset_mapping"]["best_permutation"] is None


def test_new_physical_ring_is_a_changepoint():
    row = lambda i, fw: {"id": i, "hardware_type": "gen4", "firmware_version": fw}  # noqa: E731
    snaps = [{"fetched_utc": "2020-01-01", "rows": [row("a", "1"), row("b", "1")]},
             {"fetched_utc": "2020-01-02", "rows": [row("a", "1"), row("b", "1"), row("c", "1")]},
             {"fetched_utc": "2020-01-03", "rows": [row("a", "1"), row("b", "1"), row("c", "2")]}]
    cps = [c for c in aud.audit([], snaps)["summary"]["changepoints"] if c["field"] == "ring_configuration"]
    assert [(c["ring"], c["observed_by_fetch"], c["from"]) for c in cps] == [
        ("c", "2020-01-02", None), ("c", "2020-01-03", ("gen4", "1"))]


def test_finite_rejects_bool_and_inf():
    assert oio.finite(1) and oio.finite(0.5)
    assert not any(oio.finite(x) for x in (True, float("inf"), float("-inf"), float("nan"), None, "1"))


def test_jetlag_delta_wraps_across_the_date_line():
    rows = [{"day": date(2020, 1, 1), "utc_offset_h": 9.0}, {"day": date(2020, 1, 2), "utc_offset_h": -8.0}]
    m = cas.jetlag_masks(rows)[0]
    assert m["delta_h"] == 7 and m["direction"] == "east" and m["mask_days"] == 9


def test_ewma_decays_over_calendar_gaps():
    act = lambda d, v: {"day": f"2020-01-{d:02d}", "active_calories": v}  # noqa: E731
    load = cas.ewma_load([act(1, 100), act(11, 500)])
    assert load[-1]["ewma7"] == pytest.approx(500 - 400 * 0.75 ** 10)
    # an unworn day (null kcal) and an absent day are the same gap
    assert cas.ewma_load([act(1, 100), act(2, None), act(3, 500)])[-1]["ewma7"] == \
        pytest.approx(cas.ewma_load([act(1, 100), act(3, 500)])[-1]["ewma7"])


def test_sri_counts_no_bin_past_the_range():
    recs, a, b = _sri_nights([-5] * 6)
    late = night(b, typ="late_nap", n=12, nadir_bin=3)  # record on the end day itself
    r = cas.sleep_regularity(recs + [late], a, b)
    assert r["pairs_5min"] == 5 * 288
