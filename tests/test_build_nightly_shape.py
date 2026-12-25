"""Night-shape metrics and MAD tag parsing in scripts/build_nightly.py."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_nightly as B  # noqa: E402


def test_night_shape_counts_wake_and_rem():
    # 4=awake 2=light 3=REM 1=deep; leading/trailing awake are outside the WASO span
    phases = "44" + "2222" + "4" + "3333" + "2" + "44" + "33" + "4"
    hr = {"interval": 300, "items": [70, 70] + [60] * 4 + [75] + [72, 72, 80, 72] + [60] + [70, 70] + [74, 74] + [70]}
    m = B.night_shape(phases, hr)
    assert m["wake_bouts"] == 2           # one single-epoch bout, one two-epoch bout
    assert m["longest_rem_min"] == 20     # four REM epochs
    assert m["late_wake_min"] == 15       # whole core span is < 3 h, so every WASO epoch counts
    assert m["nrem_hr_median"] == 60
    assert m["rem_hr_surge"] == pytest.approx(np.percentile([72, 72, 80, 72, 74, 74], 90) - 60)


def test_night_shape_late_window_only_counts_last_3h():
    phases = "2" + "4" * 3 + "2" * 40 + "4" * 2 + "2"   # early wake 15 min, late wake 10 min
    m = B.night_shape(phases, None)
    assert m["late_wake_min"] == 10 and m["late_wake_bouts"] == 1 and m["wake_bouts"] == 2
    assert np.isnan(m["rem_hr_surge"])


def test_night_shape_handles_missing():
    assert np.isnan(B.night_shape(None, None)["wake_bouts"])
    assert np.isnan(B.night_shape("4444", None)["wake_bouts"])


@pytest.mark.parametrize("text,expected", [("SnoreLab 12", 12), ("SL: 3", 3), ("snore score 0", 0),
                                           ("Sore bottom teeth", np.nan), (None, np.nan)])
def test_snorelab_score(text, expected):
    got = B.snorelab_score(text)
    assert (np.isnan(got) and np.isnan(expected)) or got == expected


def test_flag_tags_day_mapping(monkeypatch):
    tags = pd.DataFrame([
        dict(custom_name="MAD partial", tag_type_code="custom", start_day="2021-02-11", start_time="2021-02-11T07:50:00-05:00"),
        dict(custom_name=None, tag_type_code="tag_sleep_alcohol", start_day="2021-02-11", start_time="2021-02-11T20:00:00-05:00"),
        dict(custom_name="Jet lag", tag_type_code="custom", start_day="2021-02-12", start_time="2021-02-12T08:00:00-05:00"),
        dict(custom_name="Vitamin C 500 mg", tag_type_code="custom", start_day="2021-02-12", start_time="2021-02-12T08:30:00-05:00"),
    ])
    monkeypatch.setattr(B, "load", lambda ep: tags)
    monkeypatch.setattr(B, "USER_REPORTED_FLAGS", {})
    f = B.flag_tags()
    assert f.loc[pd.Timestamp("2021-02-11"), "mad_partial"]
    assert f.loc[pd.Timestamp("2021-02-12"), "alcohol"]      # evening tag → next night's Oura day
    assert f.loc[pd.Timestamp("2021-02-12"), "jet_lag"]      # morning tag → the night just ended
    assert not f.values[:, list(f.columns).index("congestion")].any()


def test_wake_reason_tags_map_to_the_night_just_ended(monkeypatch):
    tags = pd.DataFrame([
        dict(custom_name="Woke thirsty", tag_type_code="custom", start_day="2021-02-12", start_time="2021-02-12T07:40:00-05:00"),
        dict(custom_name="woke sore", tag_type_code="custom", start_day="2021-02-13", start_time="2021-02-13T08:05:00-05:00"),
    ])
    monkeypatch.setattr(B, "load", lambda ep: tags)
    monkeypatch.setattr(B, "USER_REPORTED_FLAGS", {})
    f = B.flag_tags()
    assert f.loc[pd.Timestamp("2021-02-12"), "woke_thirsty"] and not f.loc[pd.Timestamp("2021-02-12"), "woke_sore"]
    assert f.loc[pd.Timestamp("2021-02-13"), "woke_sore"]
    assert "woke_thirsty" not in B.STEP_EXCLUDE_FLAGS and "woke_sore" not in B.STEP_EXCLUDE_FLAGS  # outcomes, not confounders


def test_adjusted_deviation_removes_time_in_bed_effect():
    import mad_trial as T
    rng = np.random.default_rng(0)
    idx = pd.date_range("2020-01-02", periods=60)
    tib = rng.uniform(400, 560, 60)
    ref = pd.DataFrame({"tib_min": tib, "active_cal_tminus1": rng.uniform(100, 500, 60),
                        "is_weekend": idx.day_of_week >= 5}, index=idx)
    ref["awake_min"] = 0.4 * ref.tib_min - 100 + rng.normal(0, 5, 60)    # awake rises linearly with time in bed
    night = pd.DataFrame({"tib_min": [600.0], "active_cal_tminus1": [300.0], "is_weekend": [False],
                          "awake_min": [0.4 * 600 - 100]}, index=[pd.Timestamp("2020-03-01")])
    a = T.adjusted_deviation(ref, night, "awake_min")
    assert abs(a.adj_delta.iloc[0]) < 5            # a long night in bed isn't read as worse sleep
    assert night.awake_min.iloc[0] - ref.awake_min.mean() > 40   # whereas the raw comparison would be


def test_treatment_model_recovers_shift():
    import mad_trial as T
    rng = np.random.default_rng(1)
    idx = pd.date_range("2020-01-02", periods=80)
    df = pd.DataFrame({"tib_min": rng.uniform(400, 560, 80), "active_cal_tminus1": rng.uniform(100, 500, 80),
                       "is_weekend": idx.day_of_week >= 5}, index=idx)
    df["lowest_hr"] = 60 + 0.004 * df.active_cal_tminus1 + rng.normal(0, 0.5, 80)
    df.loc[idx[60:], "lowest_hr"] -= 2.0
    b, lo, hi, p, k = T.treatment_model(df.iloc[:60], df.iloc[60:], "lowest_hr")
    assert abs(b + 2.0) < 0.5 and hi < 0 and p < 0.001 and k == 80


def test_night_shape_aligns_hr_by_timestamp_not_index():
    # HR series starts 10 min (2 epochs) after bedtime_start: index slicing would misplace REM HR.
    phases = "2222" + "3333" + "2222"
    hr = {"timestamp": "2021-02-11T23:10:00-05:00", "interval": 300,
          "items": [60, 60, 80, 80, 80, 80, 60, 60, 60, 60]}
    m = B.night_shape(phases, hr, bedtime_start="2021-02-11T23:00:00-05:00")
    assert m["rem_hr_mean"] == 80 and m["nrem_hr_median"] == 60
    naive = B.night_shape(phases, hr)  # no bedtime_start: shared start assumed (legacy callers)
    assert naive["rem_hr_mean"] != 80


def test_night_shape_handles_non_300s_interval():
    phases = "22" + "33"
    hr = {"timestamp": "2021-02-11T23:00:00-05:00", "interval": 60, "items": [55] * 10 + [70] * 10}
    m = B.night_shape(phases, hr, bedtime_start="2021-02-11T23:00:00-05:00")
    assert m["rem_hr_mean"] == 70 and m["nrem_hr_median"] == 55


def test_mad_tags_strips_whitespace(monkeypatch):
    tags = pd.DataFrame([dict(custom_name="  MAD 2mm ", start_day="2021-02-11",
                              start_time="2021-02-11T07:50:00-05:00", comment="SnoreLab 4")])
    monkeypatch.setattr(B, "load", lambda ep: tags)
    t = B.mad_tags()
    assert list(t.mad_mm) == [2.0]


def test_evening_mad_tags_count_toward_the_next_morning(monkeypatch):
    # Logged on waking (07:50) or just after midnight (00:58): that day's night. Logged at bedtime
    # (23:30, from MAD_EVENING_HOUR on): the night ending the next morning.
    tags = pd.DataFrame([
        dict(custom_name="MAD 2mm", tag_type_code="custom", start_day="2021-02-11",
             start_time="2021-02-11T07:50:00-05:00", comment=""),
        dict(custom_name="MAD 3mm", tag_type_code="custom", start_day="2021-02-12",
             start_time="2021-02-12T00:58:00-05:00", comment=""),
        dict(custom_name="MAD 3mm", tag_type_code="custom", start_day="2021-02-12",
             start_time="2021-02-12T23:30:00-05:00", comment="teeth sore"),
        dict(custom_name="MAD partial", tag_type_code="custom", start_day="2021-02-13",
             start_time="2021-02-13T22:10:00-05:00", comment=""),
    ])
    monkeypatch.setattr(B, "load", lambda ep: tags)
    monkeypatch.setattr(B, "USER_REPORTED_FLAGS", {})
    t = B.mad_tags()
    assert list(t.day.dt.strftime("%m-%d")) == ["02-11", "02-12", "02-13"]
    f = B.flag_tags()
    assert f.loc[pd.Timestamp("2021-02-13"), "mad_teeth_sore"]   # comment on the evening tag
    assert f.loc[pd.Timestamp("2021-02-14"), "mad_partial"]
    assert not f.loc[pd.Timestamp("2021-02-13"), "mad_partial"]


def test_tag_parsers_and_build_handle_empty_cache(monkeypatch):
    monkeypatch.setattr(B, "load", lambda ep: pd.DataFrame())
    monkeypatch.setattr(B, "USER_REPORTED_FLAGS", {})
    assert B.mad_tags().empty
    assert B.flag_tags().empty
    assert B.build().empty


def test_build_survives_empty_secondary_endpoints(monkeypatch):
    night = dict(type="long_sleep", day="2021-02-11", time_in_bed=28800, average_hrv=20, lowest_heart_rate=58,
                 average_heart_rate=62, heart_rate=None, sleep_phase_5_min="2" * 96, awake_time=1800,
                 latency=600, efficiency=85, total_sleep_duration=27000, deep_sleep_duration=3600,
                 rem_sleep_duration=5400, light_sleep_duration=18000, restless_periods=100,
                 average_breath=14.0, bedtime_start="2021-02-10T23:00:00-05:00",
                 bedtime_end="2021-02-11T07:00:00-05:00", sleep_algorithm_version="v2")
    monkeypatch.setattr(B, "load", lambda ep: pd.DataFrame([night]) if ep == "sleep" else pd.DataFrame())
    n = B.build()
    assert len(n) == 1 and np.isnan(n.temp_dev.iloc[0]) and not n.is_rest_mode.iloc[0]


def test_build_joins_spo2_and_bdi_on_wake_day(monkeypatch):
    night = dict(type="long_sleep", day="2021-02-11", time_in_bed=28800, average_hrv=20, lowest_heart_rate=58,
                 average_heart_rate=62, heart_rate=None, sleep_phase_5_min="2" * 96, awake_time=1800,
                 latency=600, efficiency=85, total_sleep_duration=27000, deep_sleep_duration=3600,
                 rem_sleep_duration=5400, light_sleep_duration=18000, restless_periods=100,
                 average_breath=14.0, bedtime_start="2021-02-10T23:00:00-05:00",
                 bedtime_end="2021-02-11T07:00:00-05:00", sleep_algorithm_version="v2")
    spo2 = pd.DataFrame([
        {"day": "2021-02-10", "spo2_percentage": {"average": 95.0}, "breathing_disturbance_index": 9},
        {"day": "2021-02-11", "spo2_percentage": {"average": 96.5}, "breathing_disturbance_index": 2},
    ])
    monkeypatch.setattr(B, "load", lambda ep: pd.DataFrame([night]) if ep == "sleep"
                        else spo2 if ep == "daily_spo2" else pd.DataFrame())
    n = B.build()
    assert n.bdi.iloc[0] == 2.0 and n.spo2_avg.iloc[0] == 96.5  # same day, no lag


def test_build_bdi_missing_or_null(monkeypatch):
    night = dict(type="long_sleep", day="2021-02-11", time_in_bed=28800, sleep_phase_5_min="2" * 96,
                 bedtime_start="2021-02-10T23:00:00-05:00", bedtime_end="2021-02-11T07:00:00-05:00")
    spo2 = pd.DataFrame([{"day": "2021-02-11", "spo2_percentage": None, "breathing_disturbance_index": None}])
    monkeypatch.setattr(B, "load", lambda ep: pd.DataFrame([night]) if ep == "sleep"
                        else spo2 if ep == "daily_spo2" else pd.DataFrame())
    n = B.build()
    assert np.isnan(n.bdi.iloc[0]) and np.isnan(n.spo2_avg.iloc[0])


def test_bdi_reference_starts_at_step_and_drops_excluded_and_mad():
    import mad_trial as T
    idx = pd.date_range("2020-12-14", "2021-02-09", freq="D", name="day")
    n = pd.DataFrame({"bdi": 5.0, "mad_mm": np.nan, "is_excluded": False, "is_temp_outlier": False}, index=idx)
    n.loc["2021-01-22":"2021-02-04", "is_excluded"] = True          # travel + washout
    n.loc["2021-02-05":, "mad_mm"] = 1.0                            # MAD nights
    n.loc["2021-01-07", "is_temp_outlier"] = True
    n.loc["2021-01-08", "bdi"] = np.nan
    r = T.bdi_reference(n)
    assert r.index.min() == pd.Timestamp(T.BDI_STEP)               # nothing from before the step
    assert r.index.max() == B.WINDOWS["clean_pretravel_nasal"][1]  # nor from after the clean window
    assert pd.Timestamp("2021-01-07") not in r.index and pd.Timestamp("2021-01-08") not in r.index
    assert len(r) == 20
    assert "bdi" not in [c for c, *_ in T.METRICS] and "bdi" not in [c for c, _ in T.ADJ_METRICS]


def test_night_shape_deep_bout_and_first_3h():
    # 2 awake epochs before onset are outside the window; onset at the first sleep epoch.
    phases = "44" + "2" + "111" + "2" + "11111" + "2" * 30 + "1111111" + "2"
    m = B.night_shape(phases, None)
    assert m["longest_deep_min"] == 35            # the 7-epoch bout, even though it starts after 3 h
    # first 36 epochs from onset: 3 + 5 deep = 8 epochs; the late 7-epoch bout begins at epoch 40
    assert m["deep_first3h_min"] == 40


def test_night_shape_no_deep():
    m = B.night_shape("4" + "2" * 20 + "3" * 5, None)
    assert m["longest_deep_min"] == 0 and m["deep_first3h_min"] == 0
    assert np.isnan(B.night_shape(None, None)["longest_deep_min"])


def test_night_shape_rem_bouts_latency_and_late_rem():
    # onset after 1 awake epoch; REM bouts of 2 and 4 epochs; second bout sits in the last 3 h
    phases = "4" + "2" * 10 + "33" + "2" * 30 + "3333" + "2" * 5 + "4"
    m = B.night_shape(phases, None)
    assert m["rem_bouts"] == 2
    assert m["mean_rem_bout_min"] == 15          # (10 + 20) / 2
    assert m["longest_rem_min"] == 20
    assert m["rem_latency_min"] == 50            # 10 light epochs after onset
    # core = 51 epochs; last 36 start at epoch 15 -> only the 4-epoch bout is late
    assert m["rem_last3h_min"] == 20


def test_night_shape_no_rem():
    m = B.night_shape("2" * 20 + "1" * 5, None)
    assert m["rem_bouts"] == 0 and m["rem_last3h_min"] == 0
    assert np.isnan(m["mean_rem_bout_min"]) and np.isnan(m["rem_latency_min"])


def test_night_shape_hr_nadir_from_sleep_onset():
    phases = "44" + "2" * 10 + "1" * 6 + "2" * 10 + "44"
    hr = {"interval": 300, "items": [50, 50] + [62] * 10 + [60, 60, 55, 60, 60, 60] + [62] * 10 + [49, 49]}
    m = B.night_shape(phases, hr)
    # awake 50/49 bpm bins before onset and after final sleep are outside the span
    assert m["hr_nadir_bpm"] == 55
    assert m["hr_nadir_after_onset_min"] == 60      # epoch 14 - onset epoch 2 = 12 epochs
    assert m["hr_nadir_sleep_pct"] == pytest.approx(100 * 12 / 25)


def test_night_shape_rem_bout_surges_per_bout():
    # NREM HR 60; REM bout 1 peaks 66, bout 2 peaks 75, bout 3 has no HR
    phases = "2" * 6 + "333" + "2" * 6 + "33" + "2" * 4 + "33" + "2"
    hr = ([60] * 6 + [63, 66, 64] + [60] * 6 + [70, 75] + [60] * 4 + [None, None] + [60])
    m = B.night_shape(phases, {"interval": 300, "items": hr})
    assert m["rem_bouts"] == 3 and m["rem_bouts_with_hr"] == 2
    assert m["rem_bout_surge_mean"] == pytest.approx(10.5)   # (6 + 15) / 2
    assert m["rem_bout_surge_max"] == 15 and m["rem_bout_surge_last"] == 15


def test_rem_bout_surges_aligns_by_timestamp():
    core = np.array(list("2222" + "33" + "22"))
    # HR bins are 1 min apart starting 10 min after onset: epochs 2,2,2,2,2,3,3,3,3,3,4,...
    idx = np.floor((600 + 60 * np.arange(30)) / 300).astype(int)
    h = np.full(30, 60.0)
    h[(idx == 4)] = [61, 62, 70, 63, 61]
    out = B.rem_bout_surges(core, idx, h, 60.0)
    assert out == [(4, 2, 10.0)]
    assert B.rem_bout_surges(core, idx, h, float("nan")) == []


def _bouts(lengths, surges):
    return pd.DataFrame({"length_min": lengths, "surge_bpm": surges})


def test_length_adjusted_surge_recovers_known_fit():
    import mad_trial as T
    rng = np.random.default_rng(0)
    L = rng.choice([5, 10, 15, 20, 30, 45], 200).astype(float)
    ref = _bouts(L, 2.0 + 3.0 * np.log(L) + rng.normal(0, 1.0, 200))
    new = _bouts([5.0, 45.0, 20.0], [2.0 + 3 * np.log(5), 2.0 + 3 * np.log(45) + 4.0, 2.0 + 3 * np.log(20) - 2.0])
    out = T.length_adjusted_surges(ref, new)
    # A long bout is expected to surge more: the same raw surge reads lower after adjustment.
    assert out.expected.iloc[1] > out.expected.iloc[0]
    assert out.len_adj_delta.tolist() == pytest.approx([0.0, 4.0, -2.0], abs=0.4)
    assert out.len_adj_z.iloc[1] == pytest.approx(4.0, abs=0.6)       # residual SD ≈ 1
    assert list(new.columns) == ["length_min", "surge_bpm"]           # input not mutated


def test_length_adjusted_surge_removes_length_artifact():
    # Reference where surge rises purely with length; exposed bouts on the same curve read ~0 after
    # adjustment even though their raw surges are far above the reference median.
    import mad_trial as T
    L = np.tile([5.0, 10.0, 20.0, 40.0], 10)
    ref = _bouts(L, 1.0 + 2.5 * np.log(L) + np.tile([0.3] * 4 + [-0.3] * 4, 5))  # each length gets ±0.3
    new = _bouts([40.0, 40.0], [1.0 + 2.5 * np.log(40)] * 2)
    out = T.length_adjusted_surges(ref, new)
    assert (new.surge_bpm > ref.surge_bpm.median()).all()
    assert out.len_adj_delta.abs().max() < 0.2


def test_length_adjusted_surge_guards():
    import mad_trial as T
    small = _bouts([5.0, 10.0] * 5, [3.0, 5.0] * 5)                    # 10 < MIN_REF_BOUTS
    assert T.length_adjusted_surges(small, _bouts([10.0], [5.0])) is None
    one_len = _bouts([15.0] * 30, np.linspace(0, 10, 30))               # no length variation to fit
    assert T.length_adjusted_surges(one_len, _bouts([10.0], [5.0])) is None
    ref = _bouts([5.0, 10.0, 20.0] * 10, [3.0, 5.0, 7.0] * 10)
    assert T.length_adjusted_surges(ref, pd.DataFrame()) is None
    assert T.length_adjusted_surges(pd.DataFrame(), _bouts([10.0], [5.0])) is None
    out = T.length_adjusted_surges(ref, _bouts([0.0, 10.0], [4.0, np.nan]))
    assert out.expected.isna().iloc[0] and np.isnan(out.len_adj_delta.iloc[1])


def test_night_shape_deep_hr_dip():
    phases = "2" * 6 + "1" * 4 + "2" * 4
    hr = {"interval": 300, "items": [62, 61, 63, 62, 60, 64] + [55, 56, None, 54] + [62, 62, 63, 61]}
    m = B.night_shape(phases, hr)
    assert m["deep_hr_median"] == 55 and m["light_hr_median"] == 62
    assert m["deep_hr_dip"] == -7
    assert np.isnan(B.night_shape("2" * 10, {"interval": 300, "items": [60] * 10})["deep_hr_dip"])


def test_snorelab_reports_join_on_oura_day_and_override_tag_comment(monkeypatch, tmp_path):
    csv = tmp_path / "snorelab.csv"
    csv.write_text("day,start,stop,snore_score,loud_min,loud_pct,breathflow_pct,partial\n"
                   "2021-02-11,23:30,07:40,7,2,0.5,96,0\n")
    monkeypatch.setattr(B, "SNORELAB_CSV", csv)
    r = B.snorelab_reports()
    assert r.loc[pd.Timestamp("2021-02-11"), "snore_score"] == 7
    assert r.loc[pd.Timestamp("2021-02-11"), "breathflow_pct"] == 96
    monkeypatch.setattr(B, "SNORELAB_CSV", tmp_path / "missing.csv")
    assert B.snorelab_reports().empty


def test_brief_wakes_count_short_runs_inside_sleep_only():
    # onset wake (444) and final wake (44) are excluded; inside: 4 (brief), 44 (brief), 444 (not brief)
    m = B.brief_wakes("444" + "2224222" + "3443" + "22244422" + "44")
    assert m["brief_wakes_30s"] == 2 and m["wake_runs_30s"] == 3
    assert np.isnan(B.brief_wakes(None)["brief_wakes_30s"])
    assert np.isnan(B.brief_wakes("4444")["wake_runs_30s"])


# --- curve_shape: overnight HR / HRV curve metrics -----------------------------------------------
def _night(hr_vals, hrv_vals=None, phases=None):
    n = len(hr_vals)
    phases = phases or "2" * n
    hr = {"interval": 300, "items": list(hr_vals)}
    hrv = {"interval": 300, "items": list(hrv_vals)} if hrv_vals is not None else None
    return B.curve_shape(phases, hr, hrv)


def test_curve_v_shape_night():
    # 8 h: HR falls 70 -> 52 over the first 4 h, rises back to 66 over the last 4 h; HRV mirrors it
    down, up = np.linspace(70, 52, 48), np.linspace(52, 66, 48)
    hr = np.r_[down, up]
    hrv = np.exp(np.r_[np.linspace(3.0, 3.6, 48), np.linspace(3.6, 3.1, 48)])
    m = _night(hr, hrv)
    assert m["hr_slope_h1_bpm_per_h"] < -3 and m["hr_slope_h2_bpm_per_h"] > 2.5
    assert m["hrv_slope_h1_ln_per_h"] > 0 and m["hrv_slope_h2_ln_per_h"] < 0
    assert m["hr_onset_bpm"] == pytest.approx(np.median(hr[:6]))
    thr = m["hr_onset_bpm"] - 0.9 * (m["hr_onset_bpm"] - 52)
    assert m["hr_descent_90_min"] == pytest.approx(5 * np.flatnonzero(hr <= thr)[0])
    assert m["hr_rebound_last2h_bpm"] == pytest.approx(np.median(hr[-24:]) - 52)
    assert m["hr_rebound_last2h_slope"] > 2.5
    assert m["hrv_last2h_minus_mid_ln"] < 0


def test_curve_flat_night_with_late_drift():
    hr = np.r_[np.full(72, 58.0), np.linspace(58, 64, 24)]   # flat 6 h, then a 2-h rise
    m = _night(hr)
    assert abs(m["hr_slope_h1_bpm_per_h"]) < 1e-9
    assert np.isnan(m["hr_descent_90_min"])                    # onset == nadir: no descent to time
    assert m["hr_rebound_last2h_slope"] == pytest.approx(3.0, abs=0.2)
    assert np.isnan(m["hrv_slope_h1_ln_per_h"])                # no HRV series


def test_curve_low_ppg_gives_nan():
    hr = [None] * 80 + [60.0] * 16                             # 17% valid and only 16 points
    m = _night(hr)
    assert all(np.isnan(v) for v in m.values())


def test_curve_short_sleep_drops_late_window_metrics():
    hr = np.linspace(66, 56, 36)                               # 3 h: halves work, final 2 h needs >= 4 h
    m = _night(hr)
    assert m["hr_slope_h1_bpm_per_h"] < 0
    assert np.isnan(m["hr_rebound_last2h_bpm"]) and np.isnan(m["hrv_last2h_minus_mid_ln"])


def test_curve_uses_sleep_onset_and_timestamps():
    # 2 epochs awake before sleep; HR series starts 10 min after bedtime_start
    phases = "44" + "2" * 60
    hr = {"interval": 300, "timestamp": "2020-01-01T23:10:00+00:00", "items": [80.0] * 2 + [60.0] * 58}
    m = B.curve_shape(phases, hr, None, bedtime_start="2020-01-01T23:00:00+00:00")
    # sleep onset is 10 min after bedtime, which is where the HR series starts: onset median = 80/60 mix
    assert m["hr_onset_bpm"] == pytest.approx(np.median([80, 80, 60, 60, 60, 60]))


def test_mid_night_wake_is_counted_outside_the_late_window():
    # onset, 4 h sleep, 50-min wake (10 epochs), then 4 h sleep: the wake sits before the last 3 h
    phases = "44" + "2" * 48 + "4" * 10 + "2" * 48
    m = B.night_shape(phases, None)
    assert m["late_wake_min"] == 0                       # last-3-h window misses it
    assert m["mid_wake_min"] == 50
    assert m["longest_wake_min"] == 50
    assert 40 < m["longest_wake_start_pct"] < 55         # about halfway through the sleep span
    waso = (np.array(list(phases[2:])) == "4").sum() * 5
    assert m["mid_wake_min"] + m["late_wake_min"] == waso


def test_mid_night_wake_none_and_missing():
    m = B.night_shape("2" * 60, None)
    assert m["mid_wake_min"] == 0 and m["longest_wake_min"] == 0 and np.isnan(m["longest_wake_start_pct"])
    assert np.isnan(B.night_shape(None, None)["mid_wake_min"])


def test_thirst_and_pee_tags_are_wake_reasons(monkeypatch):
    tags = pd.DataFrame([
        dict(custom_name="Thirst", tag_type_code="custom", start_day="2021-02-12", start_time="2021-02-12T03:34:00-05:00"),
        dict(custom_name="Pee", tag_type_code="custom", start_day="2021-02-12", start_time="2021-02-12T03:34:00-05:00"),
    ])
    monkeypatch.setattr(B, "load", lambda ep: tags)
    monkeypatch.setattr(B, "USER_REPORTED_FLAGS", {})
    f = B.flag_tags()
    d = pd.Timestamp("2021-02-12")                       # 03:34 belongs to the night just ending
    assert f.loc[d, "woke_thirsty"] and f.loc[d, "woke_to_pee"]
    assert "woke_to_pee" not in B.STEP_EXCLUDE_FLAGS


def _hrv(values, start="2020-01-01T23:00:00+00:00"):
    return {"interval": 300, "items": values, "timestamp": start}


def test_hrv_half_difference_and_rem_hrv():
    # 24 epochs, all asleep: first half light at HRV 10, second half REM at HRV 20
    phases = "2" * 12 + "3" * 12
    m = B.night_shape(phases, None, "2020-01-01T23:00:00+00:00", _hrv([10] * 12 + [20] * 12))
    assert m["hrv_h2_minus_h1_ln"] == pytest.approx(np.log(20) - np.log(10))
    assert m["hrv_rem_ms"] == 20


def test_hrv_metrics_use_timestamps_not_index():
    # HRV series starts 30 min (6 epochs) after bedtime: its first 6 values land on epochs 6-11, not 0-5
    phases = "2" * 12 + "3" * 12
    hrv = _hrv([10] * 6 + [20] * 12, start="2020-01-01T23:30:00+00:00")
    m = B.night_shape(phases, None, "2020-01-01T23:00:00+00:00", hrv)
    assert m["hrv_rem_ms"] == 20                       # only the 20s sit on REM epochs 12-23
    assert m["hrv_h2_minus_h1_ln"] == pytest.approx(np.log(20) - np.log(10))


def test_hrv_metrics_nan_on_low_ppg():
    phases = "2" * 12 + "3" * 12
    vals = [10] * 12 + [20] * 12
    vals[:6] = [None] * 6                              # 75% valid < 80%
    m = B.night_shape(phases, None, "2020-01-01T23:00:00+00:00", _hrv(vals))
    assert np.isnan(m["hrv_h2_minus_h1_ln"]) and np.isnan(m["hrv_rem_ms"])
    assert np.isnan(B.night_shape(phases, None)["hrv_rem_ms"])          # no HRV series at all


def test_rem_wake_transitions_per_hr():
    # 60 min REM in two bouts; each ends in an awake epoch -> 2 transitions / 1 h
    phases = "2" * 6 + "3" * 6 + "4" + "2" * 6 + "3" * 6 + "4" + "2" * 6
    m = B.night_shape(phases, None)
    assert m["rem_wake_transitions_per_hr"] == pytest.approx(2.0)
    short = "2" * 6 + "33" + "4" + "2" * 10              # 10 min REM < 15 -> NaN
    assert np.isnan(B.night_shape(short, None)["rem_wake_transitions_per_hr"])


def test_mad_out_soreness_comments_and_vaccine_flags(monkeypatch):
    tags = pd.DataFrame([
        dict(custom_name="MAD 2mm", tag_type_code="custom", start_day="2021-02-11", start_time="2021-02-11T00:26:00-05:00",
             comment=""),
        dict(custom_name="MAD came out", tag_type_code="custom", start_day="2021-02-11", start_time="2021-02-11T02:57:00-05:00",
             comment=None),
        dict(custom_name="MAD 1mm", tag_type_code="custom", start_day="2021-02-09", start_time="2021-02-09T07:58:00-05:00",
             comment="Sore bottom teeth, had to take it out for water once when I woke up, wore it back"),
        dict(custom_name="MAD 2mm", tag_type_code="custom", start_day="2021-02-10", start_time="2021-02-10T08:25:00-05:00",
             comment="Only sore when taken out and goes away"),
        dict(custom_name="rabies vaccine", tag_type_code="custom", start_day="2021-02-05", start_time="2021-02-05T00:30:00-05:00",
             comment=""),
    ])
    monkeypatch.setattr(B, "load", lambda ep: tags)
    monkeypatch.setattr(B, "USER_REPORTED_FLAGS", {})
    f = B.flag_tags()
    d = pd.Timestamp
    assert f.loc[d("2021-02-11"), "mad_out_overnight"] and not f.loc[d("2021-02-11"), "mad_partial"]
    assert f.loc[d("2021-02-09"), "mad_out_overnight"] and f.loc[d("2021-02-09"), "mad_teeth_sore"]
    assert f.loc[d("2021-02-10"), "mad_teeth_sore"] and not f.loc[d("2021-02-10"), "mad_out_overnight"]  # "when taken out" is morning removal
    assert f.loc[d("2021-02-05"), "vaccine_or_illness"] and f.loc[d("2021-02-06"), "vaccine_or_illness"]  # night of + next night
    assert "vaccine_or_illness" in B.STEP_EXCLUDE_FLAGS
    assert "mad_out_overnight" not in B.STEP_EXCLUDE_FLAGS and "mad_teeth_sore" not in B.STEP_EXCLUDE_FLAGS


def test_low_signal_uses_the_worse_of_heart_rate_and_hrv():
    s = lambda ok: {"items": [60.0] * ok + [None] * (10 - ok)}
    assert not B.low_signal(s(8), s(10)) and B.low_signal(s(10), s(7)) and B.low_signal(s(7), None)
    assert not B.low_signal(None, None)


def _record(**kw):
    return {"id": "a", "type": "long_sleep", "day": "2021-02-11", "bedtime_start": "2021-02-10T23:00:00-05:00",
            "bedtime_end": "2021-02-11T07:00:00-05:00", "time_in_bed": 28800, "average_hrv": 20, **kw}


def _loader(monkeypatch, **frames):
    monkeypatch.setattr(B, "load", lambda ep: pd.DataFrame(frames.get(ep, [])))
    monkeypatch.setattr(B, "USER_REPORTED_FLAGS", {})
    monkeypatch.setattr(B, "_apple_health_workouts", lambda: None)


def test_missing_bedtime_start_falls_back_to_a_shared_start():
    hr = {"interval": 300, "timestamp": "2021-02-10T23:00:00-05:00", "items": [60, 61, 62]}
    for bed in (None, float("nan"), pd.NaT):
        idx, v = B._hr_epoch_index(hr, bed, 3)
        assert idx.tolist() == [0, 1, 2] and v.tolist() == [60, 61, 62]
        assert B._series_minutes(hr, bed, 0.0)[0].tolist() == [0, 5, 10]


def test_duplicate_daily_rows_do_not_duplicate_nights(monkeypatch):
    day = [{"day": "2021-02-11", "score": 50, "temperature_deviation": 0.1}, {"day": "2021-02-11", "score": 60, "temperature_deviation": 0.2}]
    act = [{"day": "2021-02-10", "active_calories": 100}, {"day": "2021-02-10", "active_calories": 200}]
    _loader(monkeypatch, sleep=[_record()], daily_readiness=day, daily_sleep=day, daily_activity=act)
    n = B.build()
    assert len(n) == 1
    assert n.iloc[0][["readiness_score", "sleep_score", "active_cal_tminus1"]].tolist() == [60, 60, 200]


def test_record_without_time_in_bed_never_wins_and_zero_hrv_is_missing(monkeypatch):
    _loader(monkeypatch, sleep=[_record(average_hrv=0), _record(id="b", time_in_bed=None, average_hrv=99)])
    n = B.build()
    assert n.average_hrv.tolist() == [0] and n.ln_rmssd.isna().all()


def test_utc_offset_handles_missing_and_naive_times():
    s = B._utc_offset_h(pd.Series(["2021-02-10T23:00:00-05:00", None, pd.NaT, "2021-02-10T23:00:00"], dtype=object))
    assert s.iloc[0] == -5 and s.iloc[1:].isna().all()


@pytest.mark.parametrize("end", ["", None])
def test_open_rest_mode_period_runs_to_the_last_record(monkeypatch, end):
    _loader(monkeypatch, sleep=[_record()], rest_mode_period=[{"start_day": "2021-02-09", "end_day": end}])
    assert B.build().is_rest_mode.all()


def test_corrupt_local_files_are_skipped(monkeypatch, tmp_path, capsys):
    import types
    csv = tmp_path / "snorelab.csv"
    csv.write_text("")
    monkeypatch.setattr(B, "SNORELAB_CSV", csv)
    assert B.snorelab_reports().empty

    def bad():
        raise EOFError("Compressed file ended early")
    monkeypatch.setitem(sys.modules, "load_apple_health", types.SimpleNamespace(load_workouts=bad))
    assert B._apple_health_workouts() is None
    assert "unreadable" in capsys.readouterr().err


def test_unknown_user_reported_flag_is_an_error(monkeypatch):
    _loader(monkeypatch)
    monkeypatch.setattr(B, "USER_REPORTED_FLAGS", {"2021-02-11": ["jetlag"]})
    with pytest.raises(ValueError, match="jetlag"):
        B.flag_tags()


def test_build_reads_the_tag_cache_once(monkeypatch):
    seen = []
    _loader(monkeypatch)
    monkeypatch.setattr(B, "load", lambda ep: seen.append(ep) or pd.DataFrame([_record()] if ep == "sleep" else []))
    B.build()
    assert seen.count("enhanced_tag") == 1


def test_substance_tags_come_from_the_config_and_match_whole_names_only():
    import re
    import build_nightly as B
    pat = B._names_pattern(["Alpha", "b+c"])
    assert [bool(re.match(pat, x)) for x in ("alpha", "b+c", "alphabet", "bbc", "")] == [True, True, False, False, False]
    assert not any(re.match(B._names_pattern([]), x) for x in ("", "alpha"))
    t = pd.DataFrame([{"custom_name": "ExampleSubstance", "tag_type_code": "custom", "start_day": "2020-05-01",
                       "start_time": "2020-05-01T21:00:00-04:00", "comment": None}])
    assert B.flag_tags(t)["recreational_drug"].to_dict() == {pd.Timestamp("2020-05-02"): True}
