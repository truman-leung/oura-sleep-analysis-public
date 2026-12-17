"""Load the raw Oura cache (.oura_cache/) into pandas.

    from scripts.load_cache import load      # or: python scripts/load_cache.py sleep
    df = load("sleep")

Merges every cached file for an endpoint (ignoring .oura_cache/_sandbox/), and de-duplicates
records keeping the copy from the most recently fetched file (by `fetched_utc`):
  * records with an `id`   -> unique by id
  * records without an id  -> unique by (timestamp, source) where those columns exist
Tags deleted in the Oura app: for the tag endpoints, a record whose day lies inside the date
range of a newer fetch (from the file name `<start>_<end>__<ts>.json`, end day excluded) but is
missing from that fetch is dropped, because the app no longer has it. The end day is excluded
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
_RANGE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})__")


def _drop_deleted(df: pd.DataFrame, day_col: str) -> pd.DataFrame:
    """Drop records a newer fetch covering their day no longer returns."""
    if day_col not in df.columns or "id" not in df.columns:
        return df
    keep = pd.Series(True, index=df.index)
    for name, part in df.groupby("_cache_file", sort=False):
        m = _RANGE.match(name)
        if not m:
            continue
        lo, end = m.groups()
        hi = (pd.Timestamp(end) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        when = part["_fetched_utc"].iloc[0]
        stale = (df["_fetched_utc"] < when) & df[day_col].between(lo, hi) & ~df["id"].isin(part["id"])
        keep &= ~stale
    return df[keep]


def load(endpoint: str) -> pd.DataFrame:
    folder = config.CACHE_DIR / endpoint
    files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    frames = []
    for path in files:
        body = json.loads(path.read_text())
        data = body.get("data")
        rows = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
        if not rows:
            continue
        df = pd.DataFrame(rows)
        df["_fetched_utc"] = pd.to_datetime(body.get("fetched_utc"), utc=True)
        df["_cache_file"] = path.name
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df = df.sort_values("_fetched_utc", kind="stable")
    if endpoint in DELETABLE:
        df = _drop_deleted(df, DELETABLE[endpoint])
    if "id" in df.columns and df["id"].notna().all():
        key = ["id"]
    else:
        key = [c for c in ("timestamp", "source") if c in df.columns]
    if key:
        df = df.drop_duplicates(subset=key, keep="last")
    sort_cols = [c for c in ("day", "start_day", "timestamp", "bedtime_start") if c in df.columns]
    if sort_cols:
        df = df.sort_values(sort_cols, kind="stable")
    return df.reset_index(drop=True)


if __name__ == "__main__":
    for ep in sys.argv[1:] or ["sleep"]:
        d = load(ep)
        print(f"{ep}: {len(d)} rows, {len(d.columns)} columns")
