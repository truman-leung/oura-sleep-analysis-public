import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import numpy as np
import pandas as pd

import dose_response as dr

WIN = (pd.Timestamp("2020-01-01"), pd.Timestamp("2020-01-31"))


def synth(fn, doses=(0, 1, 2, 3), n=12, seed=1, sd=2.0):
    rng = np.random.default_rng(seed)
    rows = []
    for d in doses:
        for _ in range(n):
            rows.append({"dose": float(d), "m": fn(d) + rng.normal(0, sd),
                         "tib_min": 450 + rng.normal(0, 20), "is_weekend": rng.integers(0, 2)})
    return pd.DataFrame(rows)


def test_monotonic():
    f = synth(lambda d: 50 - 3 * d)
    r = dr.analyse(f, ["m"])
    e = r["metrics"]["m"]
    assert r["status"] == "ok"
    assert e["p"] < 0.05 and e["tau"] < 0
    assert e["quad"]["shape"] == "monotonic"


def test_inverted_u_not_monotonic():
    f = synth(lambda d: 50 + 6 * d - 2 * d * d, doses=(0, 1, 2, 3, 4), sd=1.0)
    q = dr.analyse(f, ["m"])["metrics"]["m"]["quad"]
    assert q["b2"] < 0
    assert q["shape"] == "inverted-U / U"


def test_saturating_not_monotonic():
    f = synth(lambda d: 50 - 8 * d + 1.2 * d * d, doses=(0, 1, 2, 3, 4), sd=0.8)
    q = dr.analyse(f, ["m"])["metrics"]["m"]["quad"]
    assert q["b2"] > 0 and q["b1"] < 0
    assert q["shape"] != "monotonic"


def test_underpowered_two_levels():
    r = dr.analyse(synth(lambda d: d, doses=(0, 1)), ["m"])
    assert r["status"] == "underpowered"
    assert "p" not in r["metrics"]["m"]


def test_underpowered_small_level():
    f = pd.concat([synth(lambda d: d, doses=(0, 1), n=12), synth(lambda d: d, doses=(2,), n=3)])
    r = dr.analyse(f, ["m"])
    assert r["status"] == "underpowered" and "n < 5" in r["reason"]
    assert "p" not in r["metrics"]["m"]


def nightly():
    idx = pd.date_range("2020-01-01", periods=10, name="day")
    df = pd.DataFrame({"ln_rmssd": np.arange(10.0), "mad_mm": np.nan, "is_mad_adaptation": False,
                       "is_post_travel_washout": False, "is_excluded": False, "is_temp_outlier": False}, index=idx)
    df.loc[idx[0], "is_excluded"] = True                      # reference but excluded
    df.loc[idx[1], "is_temp_outlier"] = True                  # reference but outlier
    df.loc[idx[5:], "mad_mm"] = [1.0, 1.0, 2.0, 2.0, 2.0]
    df.loc[idx[5], "is_mad_adaptation"] = True
    df.loc[idx[6], "is_post_travel_washout"] = True
    df.loc[idx[7], "is_excluded"] = True
    return df


def test_assemble():
    w = (pd.Timestamp("2020-01-01"), pd.Timestamp("2020-01-05"))
    a = dr.assemble(nightly(), w, include_adaptation=False)
    days = list(a.index.day)
    assert days == [3, 4, 5, 9, 10]
    assert list(a["is_baseline"]) == [True, True, True, False, False]
    assert a["dose"].isna().sum() == 3 and list(a["dose"].dropna()) == [2, 2]   # baseline is not 0 mm
    b = dr.assemble(nightly(), w, include_adaptation=True)
    assert 6 in list(b.index.day) and 7 not in list(b.index.day) and 8 not in list(b.index.day)


def test_assemble_nan_flags():
    n = nightly()
    n["is_excluded"] = n["is_excluded"].astype(object)
    n.loc[n.index[2], "is_excluded"] = np.nan
    assert len(dr.assemble(n, WIN, False)) > 0


def test_compact_small():
    f = synth(lambda d: 50 - 3 * d)
    f["m2"] = f["m"] * 2
    ms = ["m", "m2"] * 5
    r = dr.analyse(f.assign(**{f"x{i}": f["m"] for i in range(7)}), ["m", "m2"] + [f"x{i}" for i in range(7)])
    assert len(dr.compact(r, False).encode()) < 2000


def test_baseline_is_not_a_dose_level():
    """No-device reference nights stay a comparator: 0 mm device nights are their own level."""
    rng = np.random.default_rng(3)
    dev = pd.DataFrame({"dose": np.repeat([0.0, 1.0, 2.0], 8), "is_baseline": False})
    dev["m"] = 50 - 4 * dev["dose"] + rng.normal(0, 0.5, len(dev))
    base = pd.DataFrame({"dose": np.nan, "is_baseline": True, "m": 80 + rng.normal(0, 0.5, 20)})
    f = pd.concat([dev, base], ignore_index=True)
    f["tib_min"] = 480.0 + rng.normal(0, 20, len(f))
    f["is_weekend"] = (np.arange(len(f)) % 7 >= 5).astype(float)
    r = dr.analyse(f, ["m"])
    assert r["levels"] == {"0.0": 8, "1.0": 8, "2.0": 8} and r["baseline_n"] == 20
    e = r["metrics"]["m"]
    assert e["baseline"]["n"] == 20 and e["baseline"]["median"] > 75
    assert e["table"]["0"]["n"] == 8 and e["table"]["0"]["median"] < 55   # 0 mm is device-only
    assert e["tau"] < 0          # the trend uses device nights only, unaffected by the high baseline
    out = dr.compact(r, False)
    assert "no-device base n20" in out and "base:" in out


def test_only_baseline_is_underpowered_with_no_levels():
    f = pd.DataFrame({"dose": np.nan, "is_baseline": True, "m": np.arange(10.0)})
    r = dr.analyse(f, ["m"])
    assert r["levels"] == {} and r["status"] == "underpowered" and "base:" in dr.compact(r, False)


def test_include_adaptation_with_real_exclusion_flag():
    """build_nightly folds is_mad_adaptation into is_excluded; the switch must still bring those nights back."""
    n = nightly()
    n.loc[n.index[5], "is_excluded"] = True                   # adaptation only
    n["is_rest_mode"] = False
    n.loc[n.index[8], ["is_mad_adaptation", "is_excluded", "is_rest_mode"]] = True   # adaptation and rest mode
    w = (pd.Timestamp("2020-01-01"), pd.Timestamp("2020-01-05"))
    assert list(dr.assemble(n, w, False).index.day) == [3, 4, 5, 10]
    assert list(dr.assemble(n, w, True).index.day) == [3, 4, 5, 6, 10]
