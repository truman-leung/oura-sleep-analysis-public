import sys
import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import numpy as np
import pandas as pd

import circadian_load as cl


def nightly_frame(bed, wake, start="2020-03-02", weekend_shift=0.0):
    days = pd.date_range(start, periods=len(bed), freq="D")
    bed, wake = np.asarray(bed, float), np.asarray(wake, float)
    df = pd.DataFrame({"bedtime_h": bed, "waketime_h": wake}, index=days)
    df["midpoint_h"] = (df.bedtime_h + df.waketime_h) / 2
    df["is_weekend"] = days.day_of_week >= 5
    df["is_excluded"] = False
    df["is_temp_outlier"] = np.nan
    return df


def sleep_frame(df):
    rows = []
    for d, r in df.iterrows():
        s = d + pd.Timedelta(hours=float(r.bedtime_h))
        n = int(round((r.waketime_h - r.bedtime_h) * 12))
        rows.append({"type": "long_sleep", "day": d.strftime("%Y-%m-%d"),
                     "bedtime_start": s.strftime("%Y-%m-%dT%H:%M:%S-05:00"),
                     "bedtime_end": (s + pd.Timedelta(minutes=5 * n)).strftime("%Y-%m-%dT%H:%M:%S-05:00"),
                     "sleep_phase_5_min": "2" * n})
    return pd.DataFrame(rows)


def fixed(n=40):
    return nightly_frame(np.full(n, -1.0), np.full(n, 7.0))


def jetlagged(n=40, seed=3):
    rng = np.random.default_rng(seed)
    bed = -1.0 + rng.uniform(-2, 2, n)
    bed[14:21] += 6
    return nightly_frame(bed, bed + 8)


def test_unwrap_midnight_average():
    u = cl.unwrap_hours(pd.Series([23.5, 0.5]))
    assert abs(u.mean()) < 1e-9
    assert cl.unwrap_hours(23.0) == -1.0


def test_regularity_fixed_vs_jetlag():
    f = cl.regularity(cl.clean_nights(fixed()))
    j = cl.regularity(cl.clean_nights(jetlagged()))
    assert f["bedtime"]["sd7_now"] < 1e-6 and f["midpoint"]["sdw_now"] < 1e-6
    assert j["bedtime"]["sdw_now"] > 60


def test_sri_fixed_vs_jetlag():
    f, j = fixed(), jetlagged()
    sf = cl.sleep_regularity(cl.clean_nights(f), sleep_frame(f))
    sj = cl.sleep_regularity(cl.clean_nights(j), sleep_frame(j))
    assert sf["method"] == "hypnogram" and sf["sri_recent"] > 99.9
    assert sj["sri_recent"] < sf["sri_recent"] - 20
    fb = cl.sleep_regularity(cl.clean_nights(f), None)
    assert fb["method"] == "interval" and fb["sri_history"] > 99.9


def test_social_jetlag_planted():
    rng = np.random.default_rng(1)
    n = 120
    days = pd.date_range("2020-03-02", periods=n)
    mid = 3.0 + rng.normal(0, 0.3, n) + np.where(days.day_of_week >= 5, 1.5, 0.0)
    df = nightly_frame(mid - 4, mid + 4)
    sj = cl.social_jetlag(cl.clean_nights(df))
    assert abs(sj["hours"] - 1.5) < 0.25
    assert sj["ci_lo"] <= 1.5 <= sj["ci_hi"] and sj["n_boot"] >= 2000


def _planted(n=200, seed=7):
    rng = np.random.default_rng(seed)
    days = pd.date_range("2020-01-01", periods=n)
    kcal = pd.Series(400 + 150 * rng.standard_normal(n), index=days)
    diff = kcal.ewm(span=7, adjust=False, min_periods=7).mean() - kcal.ewm(span=28, adjust=False, min_periods=14).mean()
    hr = 55 + 0.01 * diff.shift(1) + 0.3 * rng.standard_normal(n)
    df = nightly_frame(np.full(n, -1.0), np.full(n, 7.0), start="2020-01-01")
    df["lowest_hr"] = hr.to_numpy()
    df["ln_rmssd"] = rng.standard_normal(n)
    df["awake_min"] = rng.standard_normal(n)
    act = pd.DataFrame({"day": days.strftime("%Y-%m-%d"), "active_calories": kcal.to_numpy()})
    return df, act


def test_carryover_planted_lag1():
    df, act = _planted()
    res = cl.carryover(cl.clean_nights(df), act, pd.DataFrame(), pd.DataFrame())
    fits = {(r["outcome"], r["lag"]): r for r in res["fits"]}
    l1, l2 = fits[("lowest_hr", 1)], fits[("lowest_hr", 2)]
    assert l1["load_r2"] > l2["load_r2"]
    assert l1["coefs"]["ewma_diff"]["coef"] > 0
    assert l1["coefs"]["ewma_diff"]["q"] < 0.05
    assert l1["stress_r2"] is None and res["stress_block"] is False


def test_compact_clean_and_small():
    df, act = _planted()
    res = cl.analyse(df, sleep_frame(df), act, pd.DataFrame(), pd.DataFrame())
    txt = cl.compact(res)
    low = txt.lower()
    assert "acwr" not in low and "ratio" not in low and "stress block absent" in low
    assert len(txt.encode()) < 2000
    assert cl.compact(cl.analyse(pd.DataFrame())).startswith("Circadian")


def test_stress_block_present():
    df, act = _planted()
    rng = np.random.default_rng(2)
    st = pd.DataFrame({"day": act.day, "stress_high": rng.uniform(0, 7200, len(act)),
                       "recovery_high": rng.uniform(0, 7200, len(act))})
    res = cl.carryover(cl.clean_nights(df), act, st, pd.DataFrame())
    assert res["stress_block"] and res["fits"][0]["stress_r2"] is not None


def test_center_hours_keeps_late_wakes_contiguous():
    # build_nightly encodes a 12:30 wake as -11.5; centring around the 07:00 cluster restores 12.5
    s = pd.Series([7.0, 7.5, 6.5, -11.5])
    out = cl.center_hours(s)
    assert out.iloc[-1] == pytest.approx(12.5)
    assert out.std() < 3.0
    # bedtimes around midnight are unchanged
    b = cl.center_hours(pd.Series([-1.0, -0.5, 0.5]))
    assert list(b.round(6)) == [-1.0, -0.5, 0.5]


def test_carryover_fdr_is_one_family_across_all_fits():
    from statsmodels.stats.multitest import multipletests
    df, act = _planted()
    res = cl.carryover(cl.clean_nights(df), act, pd.DataFrame(), pd.DataFrame())
    entries = [(r, t) for r in res["fits"] for t in (r.get("coefs") or {})]
    assert len({(r["outcome"], r["lag"]) for r, _ in entries}) == 6     # 3 outcomes x 2 lags
    ps = [r["coefs"][t]["p"] for r, t in entries]
    pooled = multipletests(ps, method="fdr_bh")[1]
    assert res["fdr_family_size"] == len(ps)
    for (r, t), q in zip(entries, pooled):
        assert r["coefs"][t]["q"] == pytest.approx(q)
    # and it differs from a per-fit correction for at least one term
    r0 = entries[0][0]
    per_fit = multipletests([r0["coefs"][t]["p"] for t in r0["coefs"]], method="fdr_bh")[1]
    assert not np.allclose(per_fit, [r0["coefs"][t]["q"] for t in r0["coefs"]])


def _mid_frame(mids, start="2020-01-01"):
    idx = pd.date_range(start, periods=len(mids), name="day")
    return pd.DataFrame({"midpoint_h": mids}, index=idx)


CLEAN_W = (pd.Timestamp("2020-01-01"), pd.Timestamp("2020-01-20"))


def test_stabilized_after_return_to_clean_midpoint():
    # drifted after travel, then back near 03:30; each night's 3-night window must also be settled
    mids = [3.5] * 20 + [8.0, 6.0, 4.5, 3.6, 3.4, 3.6, 3.5, 3.7]
    st = cl.circadian_stabilized(_mid_frame(mids), CLEAN_W)
    assert st["stabilized"] and st["consecutive_ok"] == 3      # 3.4's window still holds 4.5
    assert st["delta_ms_min"] == pytest.approx(12, abs=0.5)
    assert st["range_ms_3d_min"] == pytest.approx(12, abs=0.5)


def test_not_stabilized_while_drifting():
    mids = [3.5] * 20 + [9.0, 8.0, 7.0, 6.0, 5.2]            # still 100+ min off and moving
    st = cl.circadian_stabilized(_mid_frame(mids), CLEAN_W)
    assert not st["stabilized"] and st["consecutive_ok"] == 0 and st["delta_ms_min"] > 45
    assert "Circadian stabilization: no" in cl.stabilization_line(st)


def test_stabilization_wraps_around_midnight():
    # clean midpoints straddle midnight (23:40-00:20, stored as -0.33..0.33 by build_nightly);
    # recent nights at 23:50 and 00:10 written as 23.83 / 0.17 must count as ~10 min off, not ~24 h
    clean = [-0.33, 0.33, -0.2, 0.2, 0.0] * 4
    st = cl.circadian_stabilized(_mid_frame(clean + [23.83, 0.17, 23.9]), CLEAN_W)
    assert st["stabilized"] and st["delta_ms_min"] < 15 and st["range_ms_3d_min"] < 25


def test_stabilization_requires_min_consec_nights():
    st = cl.circadian_stabilized(_mid_frame([3.5] * 20 + [8.0, 3.5, 3.6]), CLEAN_W)
    assert not st["stabilized"] and st["consecutive_ok"] == 0          # 3-night range still spans the 8.0 night


def test_stabilization_limits_follow_the_clean_baseline_spread():
    # an irregular sleeper: clean midpoints swing ±90 min, so a 60-min-off, 100-min-range stretch is normal for them
    clean = [3.5, 5.0, 2.0, 4.5, 3.0] * 4
    st = cl.circadian_stabilized(_mid_frame(clean + [8.5, 4.5, 3.0, 4.0, 4.5, 3.0]), CLEAN_W)
    assert st["max_drift_min"] > 60 and st["max_range_min"] > 100 and st["limits_basis"] == "clean p90"
    assert st["stabilized"] and st["consecutive_ok"] == 3
    # explicit limits still win
    st2 = cl.circadian_stabilized(_mid_frame(clean + [8.5, 4.5, 3.0, 4.0, 4.5, 3.0]), CLEAN_W, max_drift_min=45, max_range_min=45)
    assert not st2["stabilized"] and st2["limits_basis"] == "fixed"
    assert "(limits " in cl.stabilization_line(st) and "clean p90" in cl.stabilization_line(st)


def test_stabilization_limits_never_below_floor():
    st = cl.circadian_stabilized(_mid_frame([3.5] * 20 + [3.6, 3.5, 3.4]), CLEAN_W)
    assert st["max_drift_min"] == 45 and st["max_range_min"] == 45 and st["stabilized"]


def test_compact_top_term_prefers_q_of_exactly_zero():
    f = fixed()
    res = cl.analyse(f)
    coefs = {"load_a": {"coef": 1.0, "p": 0.4, "q": 0.5}, "load_b": {"coef": 2.0, "p": 0.0, "q": 0.0}}
    res["carryover"] = {"available": True, "stress_block": False, "fits": [
        {"outcome": next(iter(cl.OUT_SHORT)), "lag": 1, "n": 30, "load_r2": 0.5, "stress_r2": None, "coefs": coefs}]}
    assert "top load_b" in cl.compact(res)


def test_stabilization_reference_skips_flagged_nights_but_still_judges_them():
    mids = [3.5] * 15 + [9.0] * 5 + [8.0, 8.0, 8.0]
    n = _mid_frame(mids).assign(is_excluded=False, is_temp_outlier=False)
    n.iloc[15:18, n.columns.get_loc("is_excluded")] = True
    n.iloc[18:20, n.columns.get_loc("is_temp_outlier")] = True
    n.iloc[20:, n.columns.get_loc("is_excluded")] = True          # the trip being judged: excluded, never skipped
    st = cl.circadian_stabilized(n, CLEAN_W)
    assert st["n_clean"] == 15 and st["max_drift_min"] == cl.STAB_FLOOR_MIN
    assert st["latest_day"] == "2020-01-23" and not st["stabilized"]


def test_clean_nights_treats_missing_flags_as_unflagged():
    n = _mid_frame([3.5] * 4).assign(is_excluded=[np.nan, True, False, False], is_temp_outlier=[False, False, np.nan, 1.0])
    assert [d.day for d in cl.clean_nights(n).index] == [1, 3]
