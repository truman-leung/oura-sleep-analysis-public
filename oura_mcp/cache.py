"""Append-only raw JSON cache under .oura_cache/."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import config


def _private_dir(folder: Path) -> None:
    """Create `folder` under CACHE_DIR with every level 0700 (also tightens dirs left by an older version)."""
    folder.mkdir(parents=True, exist_ok=True)
    for d in (folder, *folder.parents):
        if d == config.CACHE_DIR or config.CACHE_DIR in d.parents:
            os.chmod(d, 0o700)


def write_cache(endpoint: str, start: str | None, end: str | None,
                data: list | dict, meta: dict) -> Path:
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%S") + f"{now.microsecond:06d}Z"
    span = "snapshot" if start is None and end is None else f"{start}_{end}"
    folder = config.CACHE_DIR / endpoint
    _private_dir(folder)
    path = folder / f"{span}__{stamp}.json"
    body = {
        "endpoint": endpoint,
        "start": start,
        "end": end,
        "fetched_utc": now.isoformat(),
        "count": len(data) if isinstance(data, list) else 1,
        "meta": meta,
        "data": data,
    }
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".write.", suffix=".tmp")  # mkstemp files are 0600
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(body, fh, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        n = 1
        while True:
            try:
                os.link(tmp, path)  # appears whole or not at all, and never overwrites (os.replace would)
                return path
            except FileExistsError:
                path = folder / f"{span}__{stamp}-{n}.json"
                n += 1
    finally:
        os.unlink(tmp)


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
