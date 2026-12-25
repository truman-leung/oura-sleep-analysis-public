"""Load the raw Oura cache (.oura_cache/) into pandas.

    from scripts.load_cache import load      # or: python scripts/load_cache.py sleep
    df = load("sleep")

Merges every cached file for an endpoint (ignoring .oura_cache/_sandbox/), and de-duplicates
records keeping the copy from the most recently fetched file (by `fetched_utc`):
  * records with an `id`   -> unique by id
  * records without an id  -> unique by (timestamp, source) where those columns exist
Files without a `fetched_utc` count as the oldest. A file that is not a valid JSON object raises
ValueError naming it.
Tags deleted in the Oura app: for the tag endpoints, a record whose day lies inside the date
range of a newer fetch (from the file name `<start>_<end>__<ts>.json`, end day excluded) but is
missing from that fetch is dropped, because the app no longer has it (an empty fetch counts: every
older tag in its range is gone). The end day is excluded
because Oura filters tags by UTC date, so older fetches can lack that day's evening tags.
The raw cache is read-only here: nothing is modified or deleted.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from oura_mcp import config  # noqa: E402


DELETABLE = {"enhanced_tag": "start_day", "tag": "day"}
_OLDEST = pd.Timestamp("1970-01-01", tz="UTC")
_RANGE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})__")


def _drop_deleted(df: pd.DataFrame, day_col: str, fetches: list[tuple]) -> pd.DataFrame:
    """Drop records a newer fetch covering their day no longer returns. `fetches` holds (file name, fetched_utc,
    ids returned) for every cached file, empty fetches included."""
    if day_col not in df.columns or "id" not in df.columns:
        return df
    keep = pd.Series(True, index=df.index)
    fetched = df["_fetched_utc"].fillna(_OLDEST)
    for name, when, ids in fetches:
        m = _RANGE.match(name)
        if not m or pd.isna(when):
            continue
        lo, end = m.groups()
        hi = (pd.Timestamp(end) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        stale = (fetched < when) & df[day_col].between(lo, hi) & ~df["id"].isin(ids)
        keep &= ~stale
    return df[keep]


def load(endpoint: str) -> pd.DataFrame:
    folder = config.CACHE_DIR / endpoint
    files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    frames, fetches = [], []
    for path in files:
        try:
            body = json.loads(path.read_text())
        except ValueError as e:  # JSONDecodeError or bad encoding
            raise ValueError(f"corrupt cache file {path}: {e}") from e
        if not isinstance(body, dict):
            raise ValueError(f"corrupt cache file {path}: expected a JSON object, got {type(body).__name__}")
        data = body.get("data")
        rows = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
        when = pd.to_datetime(body.get("fetched_utc"), utc=True)
        if isinstance(data, list):
            fetches.append((path.name, when, {r.get("id") for r in rows}))
        if not rows:
            continue
        df = pd.DataFrame(rows)
        df["_fetched_utc"] = when
        df["_cache_file"] = path.name
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df = df.sort_values("_fetched_utc", kind="stable", na_position="first")
    if endpoint in DELETABLE:
        df = _drop_deleted(df, DELETABLE[endpoint], fetches)
    has_id = df["id"].notna() if "id" in df.columns else pd.Series(False, index=df.index)
    key = [c for c in ("timestamp", "source") if c in df.columns]
    dup = has_id & df.duplicated("id", keep="last") if has_id.any() else pd.Series(False, index=df.index)
    if key and not has_id.all():
        dup |= ~has_id & df[key].notna().any(axis=1) & df[~has_id].duplicated(key, keep="last").reindex(df.index, fill_value=False)
    df = df[~dup]
    sort_cols = [c for c in ("day", "start_day", "timestamp", "bedtime_start") if c in df.columns]
    if sort_cols:
        df = df.sort_values(sort_cols, kind="stable")
    return df.reset_index(drop=True)


if __name__ == "__main__":
    for ep in sys.argv[1:] or ["sleep"]:
        d = load(ep)
        print(f"{ep}: {len(d)} rows, {len(d.columns)} columns")
