"""Append-only raw JSON cache under .oura_cache/."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import config


def write_cache(endpoint: str, start: str | None, end: str | None,
                data: list | dict, meta: dict) -> Path:
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%S") + f"{now.microsecond:06d}Z"
    span = "snapshot" if start is None and end is None else f"{start}_{end}"
    folder = config.CACHE_DIR / endpoint
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{span}__{stamp}.json"
    n = 1
    while path.exists():  # never overwrite
        path = folder / f"{span}__{stamp}-{n}.json"
        n += 1
    body = {
        "endpoint": endpoint,
        "start": start,
        "end": end,
        "fetched_utc": now.isoformat(),
        "count": len(data) if isinstance(data, list) else 1,
        "meta": meta,
        "data": data,
    }
    path.write_text(json.dumps(body, indent=1))
    return path


def cache_files(endpoint: str) -> list[Path]:
    """All real (non-sandbox) cached files for an endpoint."""
    folder = config.CACHE_DIR / endpoint
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def record_day(rec: dict) -> str | None:
    """The calendar day a record belongs to: `day`, else `start_day`, else the date of `timestamp`."""
    d = rec.get("day") or rec.get("start_day")
    if d:
        return str(d)[:10]
    ts = rec.get("timestamp")
    return str(ts)[:10] if ts else None


def newest_cached_day(endpoint: str):
    """Newest record day across every cached file for the endpoint, or None if nothing cached."""
    from datetime import date
    newest = None
    for path in cache_files(endpoint):
        try:
            body = json.loads(path.read_text())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue  # unreadable or corrupt cache file: skip it, never block a sync
        data = body.get("data") if isinstance(body, dict) else None
        rows = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
        for r in rows:
            d = record_day(r)
            if d:
                try:
                    dd = date.fromisoformat(d)
                except ValueError:
                    continue
                if newest is None or dd > newest:
                    newest = dd
    return newest
