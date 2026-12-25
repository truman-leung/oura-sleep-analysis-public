import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import checkin as CI  # noqa: E402
import weekly_shift as WS  # noqa: E402

CLEAN = (pd.Timestamp("2020-12-07"), pd.Timestamp("2021-01-17"))
START = pd.Timestamp("2021-02-11")
TRIAL = pd.Timestamp("2021-02-05")
METRICS = {m: s for d in WS.DOMAINS.values() for m, s in d.items()}


def table(days=14, shift=None, seed=0):
    """Noise nights from 2020-01-01; `shift` = {week number: SD, + = worse} applied to the heart metrics."""
    end = START + pd.Timedelta(days=days - 1)
    idx = pd.date_range("2020-01-01", end, name="day")
    rng = np.random.default_rng(seed)
    n = pd.DataFrame({m: rng.normal(50, 5, len(idx)) for m in METRICS}, index=idx)
    n["mad_mm"] = np.where(idx >= TRIAL, 2.0, np.nan)
    n["is_step_confounded"] = False
    n["is_travel"] = (idx >= "2021-01-22") & (idx < TRIAL)
    n["is_post_travel_washout"] = (idx >= TRIAL) & (idx < START)
    for w, sd in (shift or {}).items():
        a = START + pd.Timedelta(days=7 * w)
        for m, s in WS.DOMAINS["heart"].items():
            n.loc[a:a + pd.Timedelta(days=6), m] += 5 * sd * s
    return n


def run(n):
    return WS.report(n, CLEAN, START, TRIAL)


def test_good_week_then_poor_week_is_not_averaged_away():
    r = run(table(shift={0: -1.5, 1: 1.5}))
    first, second = [w["domains"]["heart"] for w in r["all"]]
    assert first["z"] < -1 and first["verdict"] == "unusually good"
    assert second["z"] > 1 and second["verdict"] == "unusually poor"
    assert all(w["domains"]["frag"]["verdict"] == "ordinary" for w in r["all"])


def test_false_alarm_rate_on_noise_is_low():
    v = [w["domains"][d]["verdict"] for s in range(12) for w in run(table(seed=s))["all"] for d in WS.DOMAINS]
    assert np.mean([x != "ordinary" for x in v]) <= 0.20    # nominal 10% (both tails)


def test_weeks_are_fixed_from_the_start_date_and_short_weeks_wait():
    r = run(table(days=10))
    assert [w["week"] for w in r["all"]] == ["2021-02-11"]           # 3 nights into week 2: not scored yet
    assert [w["week"] for w in run(table(days=11))["all"]] == ["2021-02-11", "2021-02-18"]


def test_flagged_nights_leave_only_the_unflagged_view():
    n = table()
    n.loc["2021-02-18":"2021-02-21", "is_step_confounded"] = True
    r = run(n)
    assert [w["n"] for w in r["all"]] == [7, 7]
    assert [w["week"] for w in r["unflagged"]] == ["2021-02-11"]     # 3 of 7 left in week 2


def test_placebo_weeks_never_use_device_or_excluded_nights():
    n = table()
    base = run(n)["all"][0]
    m = n.copy()
    late = m.index >= "2021-02-18"
    m.loc[late | m.is_travel | m.is_post_travel_washout, list(METRICS)] = 1e6
    assert run(m)["all"][0] == base


def test_share_is_not_reported_below_the_resolution():
    w = dict(z=-2.0, as_good=0.001, verdict="")
    assert WS._share(w, 25) == "<4%" and WS._share({**w, "as_good": 0.4}, 25) == "40%"


def test_picking_the_best_week_is_corrected():
    r = run(table(shift={0: -1.5}))
    floor = 1 / r["all"][0]["independent"]
    assert r["best_week_chance"]["heart"] == pytest.approx(2 * floor, abs=0.01)


def test_no_device_nights_skips():
    n = table()
    n["mad_mm"] = np.nan
    assert WS.weekly_line(run(n)).startswith("weekly: no device nights")


def test_night_features_from_raw_strings():
    k = 960                                                      # 8 h of 30-s epochs
    ph = ["2"] * k
    ph[:20], ph[480:500] = ["4"] * 20, ["4"] * 20                # 10 min latency, one 10-min awakening
    hr = [60.0] * 96
    hr[60] = 70.0
    r = dict(sleep_phase_30_sec="".join(ph), movement_30_sec="1" * k, sleep_phase_5_min="4" * 2 + "2" * 94,
             heart_rate={"items": hr}, hrv={"items": [None] + [40.0] * 95})
    f = WS.night_features(r)
    assert f["awakenings_per_h"] == pytest.approx(1 / (920 / 120))
    assert f["typical_unbroken_run_min"] == pytest.approx(230)
    assert f["wake_pct_after_onset"] == pytest.approx(100 * 20 / 940)
    assert f["move_pct_asleep"] == 0 and f["hrv_asleep_median"] == 40
    assert f["hr_surges_per_h"] == pytest.approx(1 / (94 / 12))
    assert WS.night_features({"sleep_phase_30_sec": None, "heart_rate": None}) == {}


def test_checkin_prints_the_weekly_line():
    out = CI.compact({"today": "2021-02-24", "weekly": run(table())})
    line = next(ln for ln in out.splitlines() if ln.startswith("weekly"))
    assert "02-11 n=7" in line and "02-18 n=7" in line and "season not removed" in line
    assert "weekly: ERROR boom" in CI.compact({"today": "2021-02-24", "weekly": {"error": "boom"}})


def with_watch(n):
    rng = np.random.default_rng(9)
    for m in WS.WATCH:
        if m not in n:
            n[m] = rng.normal(5, 1, len(n))
    return n


def test_low_signal_nights_lose_heart_values_but_keep_sleep_values():
    n = with_watch(table())
    n["ppg_low_validity"] = False
    m = n.copy()
    m.loc["2021-02-22", ["rem_hr_surge", "lowest_hr"]] = -500          # nonsense from a poor signal
    m.loc["2021-02-22", "ppg_low_validity"] = True
    m.loc["2021-02-22", "late_wake_min"] += 70
    a, b = (run(x)["watch"]["2021-02-18"]["metrics"] for x in (n, m))
    want = n.loc["2021-02-18":"2021-02-24", "rem_hr_surge"].drop(pd.Timestamp("2021-02-22")).mean()
    assert b["rem_hr_surge"]["week"] == round(want, 1)
    assert b["late_wake_min"]["week"] == pytest.approx(a["late_wake_min"]["week"] + 10, abs=0.11)


def test_watch_metrics_stay_out_of_the_composites():
    n = with_watch(table())
    m = n.copy()
    extra = [c for c in WS.WATCH if c not in METRICS]
    assert set(extra) == {"rem_bout_surge_mean", "hrv_h2_minus_h1_ln", "hrv_last2h_minus_mid_ln"}
    m.loc[m.index >= START, extra] += 50
    a, b = run(n), run(m)
    assert [w["domains"] for w in a["all"]] == [w["domains"] for w in b["all"]]
    assert b["all"][0]["watch"]["rem_bout_surge_mean"]["z"] > 5 and b["all"][0]["watch"]["hrv_h2_minus_h1_ln"]["z"] < -5


def test_same_month_last_year_is_used_when_it_has_enough_nights():
    n = with_watch(table()).loc["2020-03-01":]  # no nights yet in the same month a year earlier
    w = run(n)["watch"]["2021-02-11"]
    assert w["last_year"] == "2020-02" and w["last_year_n"] == 0 and w["metrics"]["rem_hr_surge"]["last_year"] is None
    prior = with_watch(table()).iloc[:29].copy()
    prior.index = pd.date_range("2020-02-01", periods=29, name="day")
    prior["rem_hr_surge"] = 7.0
    w = run(pd.concat([prior, n]))["watch"]["2021-02-11"]
    assert w["last_year_n"] == 29 and w["metrics"]["rem_hr_surge"]["last_year"] == 7.0
    line = WS.watch_line(run(pd.concat([prior, n])))
    assert line.startswith("weekly watch 02-18 (week/clean/2020-02)") and "/7" in line


def _record(start="2021-02-11T23:00:00+00:00", hr_start=None, n=96, hr=None):
    k = n * 10
    items = hr if hr is not None else [60.0] * n
    ts = hr_start or start
    return dict(sleep_phase_30_sec="2" * k, movement_30_sec="1" * k, sleep_phase_5_min="2" * n, bedtime_start=start,
                heart_rate={"items": items, "interval": 300, "timestamp": ts},
                hrv={"items": [40.0] * len(items), "interval": 300, "timestamp": ts})


def test_heart_rate_is_placed_by_timestamp_not_by_position():
    """HR starting 30 min after bedtime: the light-sleep epochs must pick up their own bins."""
    r = _record(hr_start="2021-02-11T23:30:00+00:00", hr=[70.0] * 42 + [50.0] * 6 + [70.0] * 42)
    r["sleep_phase_5_min"] = "1" * 48 + "2" * 6 + "1" * 42     # light sleep 4 h after bedtime, 3.5 h into the HR series
    assert WS.night_features(r)["hr_light"] == 50.0


def test_surge_rate_uses_bins_with_a_heart_rate():
    hr = [60.0] * 96
    hr[60], hr[:40] = 70.0, [None] * 40
    assert WS.night_features(_record(hr=hr))["hr_surges_per_h"] == pytest.approx(1 / (56 / 12))


def test_weekly_means_and_watch_use_device_nights_only():
    n = with_watch(table())
    off = pd.Timestamp("2021-02-21")
    n.loc[off, "mad_mm"] = np.nan
    n.loc[off, ["lowest_hr", "rem_hr_surge"]] = 5000.0
    r = run(n)
    assert r["means"]["2021-02-18"]["lowest_hr"] < 100
    assert r["watch"]["2021-02-18"]["metrics"]["lowest_hr"]["week"] < 100


def test_rest_mode_and_fever_nights_are_not_scored():
    n = table()
    n["is_rest_mode"] = n.index == "2021-02-12"
    n["is_temp_outlier"] = n.index == "2021-02-13"
    assert [w["n"] for w in run(n)["all"]] == [5, 7]


def test_every_placebo_week_weighs_the_same(monkeypatch):
    """A share must not depend on how many night subsamples a placebo week happened to get."""
    n = table(shift={0: 0.5})
    n = n.drop(pd.date_range("2020-03-01", "2020-04-30", freq="3D"))    # weeks with 4-5 nights
    n.loc["2021-02-15":"2021-02-17", "mad_mm"] = np.nan                 # device week 1 keeps 4 nights
    n.loc["2020-03-01":"2020-04-30", list(METRICS)] = 1000.0            # those weeks are always the extreme ones
    f = n[~n.is_travel & ~n.is_post_travel_washout]
    seen = {}
    real = pd.DataFrame

    class Spy(real):
        def __init__(self, data=None, *a, **k):
            super().__init__(data, *a, **k)
            if isinstance(data, list) and data and isinstance(data[0], np.ndarray):
                seen["rows"] = len(data)

    monkeypatch.setattr(WS.pd, "DataFrame", Spy)
    out = WS.score_week(f, START, CLEAN, TRIAL - pd.Timedelta(days=1))
    assert seen["rows"] == WS.DRAWS * out["placebo_weeks"]


def test_best_week_uses_that_weeks_own_resolution(monkeypatch):
    fake = iter([dict(week="2021-02-11", independent=10, as_good=0.5), dict(week="2021-02-18", independent=40, as_good=0.0)] * 2)

    def score(*a, **k):
        x = next(fake)
        return dict(week=x["week"], n=7, placebo_weeks=99, independent=x["independent"], watch={},
                    domains={d: dict(z=0.0, as_good=x["as_good"], verdict="") for d in WS.DOMAINS})
    monkeypatch.setattr(WS, "score_week", score)
    assert run(table())["best_week_chance"]["heart"] == pytest.approx(2 / 40)
