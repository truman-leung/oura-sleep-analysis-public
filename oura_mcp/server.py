"""MCP server exposing Oura API v2 pulls that land in .oura_cache/."""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from . import auth, cache, client, config

mcp = MCPServer("oura", instructions="Pull Oura Ring API v2 data into .oura_cache/ (raw JSON). "
                   "Use sync_since_last for routine updates, fetch for one endpoint, sync_all to backfill a date range.")

NOT_SIGNED_IN = "not_signed_in"


def _err(e: Exception) -> dict:
    out = {"error": str(e), "status": getattr(e, "status", None)}
    if isinstance(e, auth.NotAuthenticated):
        out["code"] = NOT_SIGNED_IN
    return out


@mcp.tool()
def auth_status() -> dict:
    """Whether Oura credentials and a sign-in token exist, and when the token expires. Never returns secrets."""
    return auth.status()


@mcp.tool()
def list_endpoints() -> dict:
    """Oura endpoints, grouped by how they are queried."""
    return {
        "date_range": client.DATE_ENDPOINTS,
        "datetime_range (chunked by 30 days)": client.DATETIME_ENDPOINTS,
        "snapshot (no dates)": client.SNAPSHOT_ENDPOINTS,
    }


@mcp.tool()
def fetch(endpoint: str, start_date: str | None = None, end_date: str | None = None,
          sandbox: bool = False) -> dict:
    """Fetch one Oura endpoint (all pages) for start_date..end_date (YYYY-MM-DD) and cache the raw JSON.

    Returns the record count, the cache file path, and the first record as a sample.
    personal_info and ring_configuration take no dates. sandbox=True uses Oura's fake demo data
    (cached under .oura_cache/_sandbox/).
    """
    try:
        data = client.fetch(endpoint, start_date, end_date, sandbox=sandbox)
    except (auth.NotAuthenticated, client.OuraAPIError, ValueError) as e:
        return _err(e)
    folder = f"_sandbox/{endpoint}" if sandbox else endpoint
    path = cache.write_cache(folder, start_date, end_date, data,
                             {"sandbox": sandbox, "api_endpoint": endpoint})
    count = len(data) if isinstance(data, list) else 1
    sample = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else None)
    return {"endpoint": endpoint, "count": count, "cache_path": str(path), "sample": sample}


@mcp.tool()
def sync_all(start_date: str, end_date: str) -> dict:
    """Pull every Oura endpoint for start_date..end_date (YYYY-MM-DD) into the cache.

    Continues past per-endpoint failures and reports each endpoint's count/cache_path or error.
    """
    started = datetime.now(timezone.utc).isoformat()
    results = {}
    for ep in client.ALL_ENDPOINTS:
        res = fetch(ep, None if ep in client.SNAPSHOT_ENDPOINTS else start_date,
                    None if ep in client.SNAPSHOT_ENDPOINTS else end_date)
        res.pop("sample", None)
        results[ep] = res
        if res.get("code") == NOT_SIGNED_IN:
            # Not signed in: every other endpoint would fail identically.
            return {"started_utc": started, "error": res["error"], "results": results}
    return {"started_utc": started, "results": results}


def fallback_start() -> date:
    """First day to pull for an endpoint with no cache: start of the subject's `early_oura` window
    (SUBJECT_CONFIG, else subject.local.json, else the fictional subject.example.json)."""
    env = os.environ.get("SUBJECT_CONFIG")
    example = Path(__file__).resolve().parent.parent / "subject.example.json"  # tracked, so always there
    path = Path(env) if env else next((p for p in (config.ROOT / "subject.local.json",
                                                   config.ROOT / "subject.example.json") if p.exists()), example)
    return date.fromisoformat(json.loads(path.read_text())["windows"]["early_oura"][0])


def incremental_range(endpoint: str, lookback_days: int, today: date) -> tuple[str, str]:
    """(start, end) for an incremental pull: newest cached day minus lookback, through today."""
    newest = cache.newest_cached_day(endpoint)
    start = fallback_start() if newest is None else newest - timedelta(days=max(0, lookback_days))
    start = min(start, today)
    return start.isoformat(), today.isoformat()


@mcp.tool()
def sync_since_last(lookback_days: int = 3, today: str | None = None) -> dict:
    """Incremental pull of every Oura endpoint.

    For each endpoint, re-fetches from (newest cached day - lookback_days) through today, because
    Oura revises recent sleep/readiness after the app syncs. Endpoints with no cache start at
    the subject config's `early_oura` start. personal_info and ring_configuration are always re-fetched. New files are added;
    existing cache files are never modified (load with scripts/load_cache.py, newest file wins).
    """
    try:
        day = date.fromisoformat(today) if today else date.today()
    except (ValueError, TypeError) as e:
        return _err(ValueError(f"today must be an ISO date (YYYY-MM-DD), got {today!r}: {e}"))
    started = datetime.now(timezone.utc).isoformat()
    results = {}
    for ep in client.ALL_ENDPOINTS:
        if ep in client.SNAPSHOT_ENDPOINTS:
            res = fetch(ep)
        else:
            start, end = incremental_range(ep, lookback_days, day)
            res = fetch(ep, start, end)
            res["range"] = [start, end]
        res.pop("sample", None)
        results[ep] = res
        if res.get("code") == NOT_SIGNED_IN:
            return {"started_utc": started, "error": res["error"], "results": results}
    return {"started_utc": started, "lookback_days": lookback_days, "results": results}
