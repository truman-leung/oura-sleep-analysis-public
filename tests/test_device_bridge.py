import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import device_bridge as DB  # noqa: E402


def frame(device, start, nights, hr, asleep=400.0, jitter=0.0, seed=0):
    rng = np.random.default_rng(seed)
    days = pd.date_range(start, periods=nights, freq="D")
    return pd.DataFrame(dict(device=device, night=days, asleep_min=asleep + rng.normal(0, 40, nights),
                             hr5_median=hr + rng.normal(0, jitter, nights), efficiency=90.0,
                             resp_median=16.0, hr5_p10=hr - 3, hr5_min=hr - 5))


def test_overlap_offset_is_bridgeable_and_applied():
    n = pd.concat([frame("oura", "2020-07-01", 10, 68), frame("watch", "2020-06-25", 12, 66, jitter=0.3, seed=1)])
    ag = DB.agreement(n, "watch").set_index("metric")
    assert ag.loc["hr5_median", "n"] == 6
    assert ag.loc["hr5_median", "bridgeable"]
    assert abs(ag.loc["hr5_median", "median_diff"] + 2) < 0.5
    assert not ag.loc["asleep_min", "bridgeable"]           # noisy sleep minutes fail the LoA tolerance
    s = DB.bridge(n, "watch", "hr5_median")
    assert abs(s.median() - 68) < 0.5


def test_no_overlap_refuses_bridge_but_reports_switch_jump():
    n = pd.concat([frame("garmin", "2023-09-01", 60, 70), frame("watch", "2023-10-31", 60, 64)])
    with pytest.raises(ValueError, match="not bridgeable"):
        DB.bridge(n, "garmin", "hr5_median", reference="watch")
    sw = DB.switches(n, devices=("garmin", "watch")).set_index("metric")
    assert sw.loc["hr5_median", "overlap_nights"] == 0
    assert sw.loc["hr5_median", "jump"] == pytest.approx(-6, abs=0.01)


def test_stage_and_hrv_metrics_are_never_bridged():
    n = frame("oura", "2020-07-01", 10, 68)
    with pytest.raises(ValueError, match="never bridged"):
        DB.bridge(n, "watch", "hrv_sdnn_median")


def test_empty_results_keep_their_columns():
    n = frame("oura", "2020-07-01", 10, 68)
    assert "overlap_nights" in DB.switches(n)
    bare = n[["device", "night", "asleep_min"]].rename(columns={"asleep_min": "x"}).assign(asleep_min=400.0)
    assert "metric" in DB.agreement(bare.drop(columns="asleep_min").assign(asleep_min=400.0), "watch")
    with pytest.raises(ValueError, match="not bridgeable"):
        DB.bridge(n, "watch", "hr5_median")


def test_device_worn_only_inside_a_gap_still_gets_a_jump():
    n = pd.concat([frame("garmin", "2023-01-01", 40, 70), frame("garmin", "2023-04-01", 40, 70),
                   frame("watch", "2023-02-20", 20, 64)])
    sw = DB.switches(n, devices=("garmin", "watch")).set_index("metric")
    assert sw.loc["hr5_median", "overlap_nights"] == 0
    assert sw.loc["hr5_median", "jump"] == pytest.approx(-6, abs=0.01)
