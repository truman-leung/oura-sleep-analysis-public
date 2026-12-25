"""Night masks and JSON cleaning shared by the analysis scripts: one definition each, so gates cannot drift apart.

    from masks import _flag, clean_mask, steady_mask, json_sanitize
"""
from __future__ import annotations

import datetime as _dt

import numpy as np
import pandas as pd


def _flag(df: pd.DataFrame, col: str) -> pd.Series:
    """Boolean flag column; missing column or missing value counts as False."""
    if col not in df:
        return pd.Series(False, index=df.index)
    s = df[col]
    return s.where(s.notna(), False).astype(bool)


def clean_mask(nightly: pd.DataFrame, clean_window: tuple) -> pd.Series:
    """Clean baseline nights: inside the window, not excluded, not a temperature outlier."""
    a, b = pd.Timestamp(clean_window[0]), pd.Timestamp(clean_window[1])
    idx = pd.DatetimeIndex(nightly.index)
    inside = pd.Series((idx >= a) & (idx <= b), index=nightly.index)
    return inside & ~_flag(nightly, "is_excluded") & ~_flag(nightly, "is_temp_outlier")


def steady_mask(nightly: pd.DataFrame, flagged: bool = False) -> pd.Series:
    """Steady-state device nights: the one definition behind every gate. `flagged=True` keeps nights with a
    confounder flag (alcohol, late caffeine, ...), for sensitivity checks only."""
    worn = nightly["mad_mm"].notna() if "mad_mm" in nightly else pd.Series(False, index=nightly.index)
    steady = (worn & ~_flag(nightly, "is_mad_adaptation") & ~_flag(nightly, "is_post_travel_washout")
              & ~_flag(nightly, "is_excluded"))
    return steady if flagged else steady & ~_flag(nightly, "is_step_confounded")


def json_sanitize(o):
    """Strict-JSON copy of `o`: NaN, inf and NaT become None; numpy scalars, arrays and dates become plain types."""
    if isinstance(o, dict):
        return {k if isinstance(k, str) else str(k): json_sanitize(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [json_sanitize(v) for v in o]
    if isinstance(o, np.ndarray):
        return json_sanitize(o.tolist())
    if isinstance(o, pd.Series):
        return json_sanitize(o.to_dict())
    if o is None or o is pd.NaT or o is pd.NA:
        return None
    if isinstance(o, np.generic):
        o = o.item()
    if isinstance(o, float):
        return o if np.isfinite(o) else None
    if isinstance(o, (_dt.datetime, _dt.date)):
        return o.isoformat()
    return o
