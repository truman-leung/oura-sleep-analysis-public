import json

import numpy as np
import pandas as pd

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from masks import _flag, clean_mask, json_sanitize, steady_mask  # noqa: E402


def test_json_sanitize_is_strict_json():
    o = {1: [np.float64("nan"), np.inf, np.int64(3), np.bool_(True)], "t": pd.NaT, "d": pd.Timestamp("2020-01-02"),
         "a": np.array([1.0, np.nan])}
    s = json.loads(json.dumps(json_sanitize(o), allow_nan=False))
    assert s == {"1": [None, None, 3, True], "t": None, "d": "2020-01-02T00:00:00", "a": [1.0, None]}


def test_flag_handles_missing_and_nan():
    df = pd.DataFrame({"f": [True, None, False]})
    assert _flag(df, "f").tolist() == [True, False, False]
    assert not _flag(df, "absent").any()


def test_masks_drop_each_flag():
    idx = pd.date_range("2020-01-01", periods=5)
    n = pd.DataFrame({"mad_mm": [2.0] * 4 + [np.nan], "is_excluded": [False, True, False, False, False],
                      "is_step_confounded": [False, False, True, False, False],
                      "is_temp_outlier": [False, False, False, True, False]}, index=idx)
    assert steady_mask(n).tolist() == [True, False, False, True, False]
    assert steady_mask(n, flagged=True).tolist() == [True, False, True, True, False]
    assert clean_mask(n, ("2020-01-01", "2020-01-04")).tolist() == [True, False, True, False, False]
