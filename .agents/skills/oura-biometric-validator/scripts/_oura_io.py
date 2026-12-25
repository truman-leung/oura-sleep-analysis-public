"""Stdlib loaders shared by the validator scripts.

Accepts either an Oura API v2 payload file ({"data": [...]}, a bare list, or one record) or the
project cache directory (<repo>/.oura_cache/<endpoint>/*.json, newest `fetched_utc` wins per `id`,
or per (timestamp, source) for id-less records such as heartrate).
Never writes anything.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_CACHE = ROOT / ".oura_cache"


def _rows(body) -> list[dict]:
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        d = body.get("data", body if "id" in body or "day" in body else None)
        return d if isinstance(d, list) else [d] if isinstance(d, dict) else []
    return []


def load_endpoint(endpoint: str, source: str | Path | None = None) -> tuple[list[dict], list[dict]]:
    """Return (records, snapshots). `snapshots` keeps every file's fetch time + rows, which lets
    callers see how snapshot endpoints (ring_configuration) changed between fetches."""
    src = Path(source) if source else DEFAULT_CACHE
    if src.is_file():
        files = [src]
    elif (src / endpoint).is_dir():
        files = sorted(p for p in (src / endpoint).glob("*.json"))
    elif src.is_dir():
        files = sorted(src.glob("*.json"))
    else:
        raise FileNotFoundError(src)
    best: dict[str, tuple[str, dict]] = {}
    # id-less series (heartrate, ring_battery_level): newest fetch wins per (timestamp, source)
    anon_best: dict[tuple, tuple[str, dict]] = {}
    anon: list[dict] = []
    snaps = []
    for f in files:
        body = json.loads(f.read_text())
        fetched = body.get("fetched_utc", "") if isinstance(body, dict) else ""
        rows = _rows(body)
        snaps.append({"file": f.name, "fetched_utc": fetched, "rows": rows})
        for r in rows:
            if not isinstance(r, dict):
                continue
            if r.get("id"):
                if r["id"] not in best or fetched >= best[r["id"]][0]:
                    best[r["id"]] = (fetched, r)
            elif r.get("timestamp"):
                k = (r["timestamp"], r.get("source"))
                if k not in anon_best or fetched >= anon_best[k][0]:
                    anon_best[k] = (fetched, r)
            else:
                anon.append(r)
    return [v[1] for v in best.values()] + [v[1] for v in anon_best.values()] + anon, snaps


def companion_source(endpoint: str, input_path: str | Path | None) -> Path | None:
    """Where `endpoint` lives beside a --input path. A standalone payload file has no companions, and a
    directory only its own <endpoint>/ folder: never fall back to the project cache, which is someone
    else's data. Raises FileNotFoundError when there is none; None (project cache) without --input."""
    if not input_path:
        return None
    d = Path(input_path) / endpoint
    if not d.is_dir():
        raise FileNotFoundError(d)
    return d


def parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def bins(series: dict | None) -> list[tuple[datetime, float | None]]:
    """Timestamp every item as timestamp + i * interval (never trust array position alone)."""
    if not isinstance(series, dict) or not series.get("items") or not series.get("timestamp"):
        return []
    t0, step = parse_ts(series["timestamp"]), float(series.get("interval") or 300)
    return [(t0 + timedelta(seconds=i * step), v) for i, v in enumerate(series["items"])]


def utc_offset_h(s: str | None) -> float | None:
    t = parse_ts(s)
    return t.utcoffset().total_seconds() / 3600 if t and t.utcoffset() is not None else None


def finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
