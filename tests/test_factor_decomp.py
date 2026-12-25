import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import checkin as CI  # noqa: E402
import factor_decomp as FD  # noqa: E402


def synthetic_nightly(n_base: int = 80) -> pd.DataFrame:
    """Synthetic nightly DataFrame with known linear relationships + MAD residual shift."""
    idx = pd.date_range("2020-01-01", periods=n_base + 20, freq="D", name="day")
    rng = np.random.default_rng(42)
    k = len(idx)
    tib = rng.normal(470.0, 35.0, k)
    bed = rng.normal(1.2, 0.8, k)
    kcal1 = rng.normal(300.0, 90.0, k)
    kcal2 = pd.Series(kcal1, index=idx).shift(1).fillna(300.0).to_numpy()
    wknd = (idx.day_of_week >= 5).astype(float)

    df = pd.DataFrame(
        dict(
            tib_min=tib,
            bedtime_h=bed,
            active_cal_tminus1=kcal1,
            is_weekend=wknd.astype(bool),
            is_excluded=False,
            is_temp_outlier=False,
            mad_mm=np.nan,
        ),
        index=idx,
    )
    # Known data-generating process on baseline:
    # awake_min depends strongly on tib_min (+0.40/min), near-zero on bedtime_h
    df["awake_min"] = -80.0 + 0.40 * tib + 0.0 * bed - 0.01 * kcal1 + rng.normal(0, 2.0, k)
    df["efficiency"] = 95.0 - 0.035 * tib + rng.normal(0, 0.5, k)
    df["lowest_hr"] = 60.0 + 0.004 * kcal1 + 0.002 * kcal2 + rng.normal(0, 0.5, k)
    df["average_hrv"] = 15.0 + rng.normal(0, 1.0, k)
    df["restless_periods"] = 100.0 + 0.35 * tib + rng.normal(0, 5.0, k)

    # Outbound jet-lag window (no MAD): days n_base .. n_base+9 (trip_out_day1 = idx[n_base])
    # Push awake UP (+15 min) on outbound jet-lag nights
    out_slice = idx[n_base : n_base + 10]
    df.loc[out_slice, "awake_min"] += 15.0
    df.loc[out_slice, "lowest_hr"] += 1.0

    # Return + MAD window: days n_base+10 .. n_base+19 (trip_return_day1 = idx[n_base+10])
    # Put 2 mm MAD on offsets 7, 8, 9 (Days 8-10 post-return) with longer TIB (+40), earlier bed (-1.2h),
    # and a true negative awake residual (-20 min) + lower HR (-2 bpm)
    mad_days = idx[n_base + 17 : n_base + 20]
    df.loc[mad_days, "mad_mm"] = 2.0
    df.loc[mad_days, "tib_min"] = 510.0
    df.loc[mad_days, "bedtime_h"] = 0.0
    df.loc[mad_days, "awake_min"] = (
        -80.0
        + 0.40 * df.loc[mad_days, "tib_min"]
        - 0.01 * df.loc[mad_days, "active_cal_tminus1"]
        - 20.0
    )
    df.loc[mad_days, "lowest_hr"] -= 2.0
    return df


def test_additive_identity_and_signal_recovery():
    df = synthetic_nightly()
    ref_mask = pd.Series(df.index < df.index[80], index=df.index)
    tgt_mask = df["mad_mm"] == 2.0
    res, _ = FD.decompose(df, ref_mask, tgt_mask)
    assert set(res) == set(FD.METRICS)
    for m, d in res.items():
        parts = d["tib"] + d["bedtime"] + d["activity"] + d["weekend"] + d["residual"]
        assert parts == pytest.approx(d["total_shift"], abs=0.03), f"additive mismatch on {m}"
    # Verify TIB (+40 * 0.40 ≈ +16) and residual (≈ -20) are cleanly separated on awake_min
    aw = res["awake_min"]
    assert aw["r2"] > 0.9
    assert aw["tib"] > 10.0
    assert abs(aw["bedtime"]) < 2.0
    assert aw["residual"] == pytest.approx(-20.0, abs=2.5)


def test_jetlag_matched_days_and_gate_skip():
    df = synthetic_nightly()
    ref_mask = pd.Series(df.index < df.index[80], index=df.index)
    trip_out = df.index[80]
    trip_ret = df.index[90]
    travel_end = df.index[89]
    today_in = df.index[99]  # 10 days after travel_end -> inside 14d gate

    rep = FD.factor_summary(
        df, ref_mask, travel_end=travel_end, trip_out_day1=trip_out,
        trip_return_day1=trip_ret, today=today_in,
    )
    assert rep["basis"] == "2 mm" and rep["n_target"] == 3
    jl = rep["jetlag"]
    assert not jl.get("skip")
    assert jl["day_range"] == "d8-10"
    assert jl["metrics"]["awake_min"]["outbound_resid"] > 10.0
    assert jl["metrics"]["awake_min"]["return_resid"] < -15.0

    # Outside TRAVEL_GATE_DAYS -> jetlag skipped unless force_jetlag=True
    today_late = travel_end + pd.Timedelta(days=FD.TRAVEL_GATE_DAYS + 5)
    rep_late = FD.factor_summary(
        df, ref_mask, travel_end=travel_end, trip_out_day1=trip_out,
        trip_return_day1=trip_ret, today=today_late,
    )
    assert rep_late["jetlag"] == {"skip": True}
    rep_forced = FD.factor_summary(
        df, ref_mask, travel_end=travel_end, trip_out_day1=trip_out,
        trip_return_day1=trip_ret, today=today_late, force_jetlag=True,
    )
    assert rep_forced["jetlag"]["day_range"] == "d8-10"


def test_checkin_integration_and_compact_budget():
    df = synthetic_nightly()
    ref_mask = pd.Series(df.index < df.index[80], index=df.index)
    rep = FD.factor_summary(
        df, ref_mask, travel_end=df.index[89], trip_out_day1=df.index[80],
        trip_return_day1=df.index[90], today=df.index[99],
    )
    # Optional when absent, isolated on error
    base = dict(
        freshness=lambda: {},
        tags=lambda: {"missing": {}, "message": "Tags complete for the last week."},
        schema=lambda: CI.schema_flags({"summary": {}}),
        context=lambda: {"ok": True},
        snapshot=lambda: {"nights": [], "clean_median": {}, "trial": {}},
    )
    r_no = CI.run(base, df.index[99])
    assert "factors" not in r_no
    r_err = CI.run({**base, "factors": lambda: (_ for _ in ()).throw(ValueError("bad"))}, df.index[99])
    assert "factors: ERROR ValueError" in CI.compact(r_err)

    r_ok = CI.run({**base, "factors": lambda: rep}, df.index[99])
    txt = CI.compact(r_ok)
    assert "factors (2 mm, n=3" in txt
    assert "factors jetlag d8-10 resid" in txt
    assert len(txt.encode()) <= CI.COMPACT_MAX_BYTES
    assert json.loads(json.dumps(r_ok, default=str))["factors"]["basis"] == "2 mm"


def test_full_nasal_baseline_drops_excluded_and_temp_outlier_nights():
    idx = pd.date_range("2020-03-01", "2020-04-30", freq="D", name="day")
    n = pd.DataFrame({"mad_mm": np.nan, "is_excluded": False, "is_temp_outlier": False}, index=idx)
    n.loc["2020-03-20", "is_excluded"] = True
    n.loc["2020-03-21", "is_temp_outlier"] = True
    cfg = {"dates": {"nasal_spray_start": "2020-03-01"},
           "windows": {"clean_pretravel_nasal": ["2020-04-01", "2020-04-30"]}}
    m = FD.baseline_mask(n, "full_nasal", cfg)
    assert m.loc["2020-03-19"] and not m.loc["2020-03-20"] and not m.loc["2020-03-21"]


def test_jetlag_outbound_days_stop_before_the_return():
    # 12 return-side offsets but the outbound stay lasted only 10 days: offsets 10-11 would land on
    # return-side nights and must not count as outbound
    df = synthetic_nightly()
    df.loc[df.index[90:100], "mad_mm"] = 2.0
    ref_mask = pd.Series(df.index < df.index[80], index=df.index)
    _, models = FD.decompose(df, ref_mask, df["mad_mm"] == 2.0)
    tgt = df.index[90:100]
    jl = FD.jetlag_comparison(df, tgt, df.index[80], df.index[88], models)
    assert all(d < df.index[88].strftime("%Y-%m-%d") for d in jl["outbound_days"])
    assert jl["day_range"] == "d3-8"          # only offsets 2-7 have an outbound partner before the return
    late = df.index[[98, 99]]
    assert FD.jetlag_comparison(df, late, df.index[80], df.index[88], models).get("skip")


def test_residual_se_reported_in_payload_and_cli_text():
    df = synthetic_nightly()
    ref_mask = pd.Series(df.index < df.index[80], index=df.index)
    res, _ = FD.decompose(df, ref_mask, df["mad_mm"] == 2.0)
    aw = res["awake_min"]
    assert 0 < aw["resid_se"] < 5
    rep = FD.factor_summary(df, ref_mask)
    assert "±" in FD.format_text(rep)
