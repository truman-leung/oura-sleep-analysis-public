"""Oura API v2 HTTP client: pagination, datetime chunking, refresh-on-401, 429 backoff,
bounded retries on transient 5xx / network errors (wrapped as OuraAPIError status 0)."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import httpx

from . import auth, config

API_BASE = "https://api.ouraring.com/v2/usercollection/"
SANDBOX_BASE = "https://api.ouraring.com/v2/sandbox/usercollection/"

DATE_ENDPOINTS = [
    "daily_activity", "daily_cardiovascular_age", "daily_readiness", "daily_resilience",
    "daily_sleep", "daily_spo2", "daily_stress", "enhanced_tag", "rest_mode_period",
    "session", "sleep", "sleep_time", "tag", "vO2_max", "workout",
]
DATETIME_ENDPOINTS = ["heartrate", "ring_battery_level"]
SNAPSHOT_ENDPOINTS = ["personal_info", "ring_configuration"]
UTC_FILTERED_ENDPOINTS = {"enhanced_tag", "tag"}
ALL_ENDPOINTS = DATE_ENDPOINTS + DATETIME_ENDPOINTS + SNAPSHOT_ENDPOINTS

CHUNK_DAYS = 30
MAX_429_RETRIES = 3
MAX_TRANSIENT_RETRIES = 3
TRANSIENT_STATUS = {500, 502, 503, 504}
DEFAULT_RETRY_AFTER = 5
MAX_RETRY_AFTER = 60
BACKOFF_BASE_S = 1.0


OuraAPIError = auth.OuraAPIError


def _detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict):
            return str(body.get("detail") or body.get("message") or body)
        return str(body)
    except ValueError:
        return resp.text[:300]


def retry_after_seconds(value: str | None, default: float = DEFAULT_RETRY_AFTER,
                        cap: float = MAX_RETRY_AFTER) -> float:
    """Retry-After as seconds (integer, float or HTTP-date), clamped to [0, cap]."""
    if value is None:
        return min(default, cap)
    try:
        wait = float(value)
    except (TypeError, ValueError):
        try:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            wait = (when - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, IndexError, OverflowError):
            wait = default
    if wait != wait:  # NaN
        wait = default
    return max(0.0, min(wait, cap))


def _get(url: str, params: dict, http: httpx.Client | None = None) -> dict:
    token = auth.access_token()
    refreshed = False
    retries = 0
    transient = 0
    own = http is None
    http = http or httpx.Client(timeout=60)
    try:
        while True:
            try:
                resp = http.get(url, params=params, headers={
                    "Authorization": f"Bearer {token}", "User-Agent": config.USER_AGENT})
            except httpx.RequestError as e:
                if transient < MAX_TRANSIENT_RETRIES:
                    time.sleep(BACKOFF_BASE_S * 2 ** transient)
                    transient += 1
                    continue
                raise OuraAPIError(0, f"Network error contacting Oura after {MAX_TRANSIENT_RETRIES} retries: "
                                      f"{type(e).__name__}: {e}") from e
            if resp.status_code in TRANSIENT_STATUS and transient < MAX_TRANSIENT_RETRIES:
                time.sleep(BACKOFF_BASE_S * 2 ** transient)
                transient += 1
                continue
            result = _handle(resp, token, refreshed, retries)
            if isinstance(result, tuple):
                token, refreshed, retries = result
                continue
            return result
    finally:
        if own:
            http.close()


def _handle(resp: httpx.Response, token: str, refreshed: bool, retries: int):
    """Return the JSON body, a (token, refreshed, retries) tuple to retry, or raise."""
    if resp.status_code == 200:
        try:
            body = resp.json()
        except ValueError as e:
            raise OuraAPIError(200, f"Oura returned 200 with a body that is not JSON: {resp.text[:100]!r}") from e
        if not isinstance(body, dict):
            raise OuraAPIError(200, f"Oura returned 200 with an unexpected JSON {type(body).__name__}")
        return body
    if resp.status_code == 401 and not refreshed:
        return auth.refresh(token)["access_token"], True, retries
    if resp.status_code == 429 and retries < MAX_429_RETRIES:
        time.sleep(retry_after_seconds(resp.headers.get("Retry-After")))
        return token, refreshed, retries + 1
    detail = _detail(resp)
    if resp.status_code == 401:
        raise auth.NotAuthenticated(f"Oura rejected the access token after a refresh ({detail}). " + auth.LOGIN_HINT)
    if resp.status_code == 403:
        raise OuraAPIError(403, f"Oura returned 403 Forbidden ({detail}). Either the Oura membership has "
                                "expired or this data scope was not granted at sign-in "
                                "(re-run `uv run oura-mcp auth` and approve all scopes).")
    if resp.status_code == 429:
        tier = resp.headers.get("X-RateLimit-Tier", "?")
        raise OuraAPIError(429, f"Oura rate limit still exceeded after {MAX_429_RETRIES} retries (tier {tier}).")
    raise OuraAPIError(resp.status_code, f"Oura returned {resp.status_code}: {detail}")


def _paginate(url: str, params: dict, http: httpx.Client | None = None) -> list[dict]:
    out: list[dict] = []
    params = dict(params)
    while True:
        body = _get(url, params, http)
        out.extend(body.get("data", []))
        nxt = body.get("next_token")
        if not nxt:
            return out
        params["next_token"] = nxt


def _parse_day(s: str) -> date:
    return date.fromisoformat(s[:10])


def _datetime_windows(start: str, end: str):
    """Yield (start_datetime, end_datetime) windows of at most CHUNK_DAYS covering [start, end]."""
    lo = datetime.combine(_parse_day(start), datetime.min.time())
    hi = datetime.combine(_parse_day(end) + timedelta(days=1), datetime.min.time())  # end day inclusive
    while lo < hi:
        nxt = min(lo + timedelta(days=CHUNK_DAYS), hi)
        yield lo.isoformat(timespec="seconds"), nxt.isoformat(timespec="seconds")
        lo = nxt


def fetch(endpoint: str, start: str | None = None, end: str | None = None,
          sandbox: bool = False) -> list[dict] | dict:
    if endpoint not in ALL_ENDPOINTS:
        raise ValueError(f"Unknown Oura endpoint {endpoint!r}. Known: {', '.join(ALL_ENDPOINTS)}")
    url = (SANDBOX_BASE if sandbox else API_BASE) + endpoint
    if endpoint not in SNAPSHOT_ENDPOINTS:
        if not start or not end:
            raise ValueError(f"{endpoint} needs start and end dates (YYYY-MM-DD).")
        if _parse_day(start) > _parse_day(end):
            raise ValueError(f"start {start} is after end {end}.")
    with httpx.Client(timeout=60) as http:  # one connection pool for every page and chunk
        if endpoint == "personal_info":
            return _get(url, {}, http)
        if endpoint == "ring_configuration":
            return _paginate(url, {}, http)
        if endpoint in DATETIME_ENDPOINTS:
            out: list[dict] = []
            for s, e in _datetime_windows(start, end):
                out.extend(_paginate(url, {"start_datetime": s, "end_datetime": e}, http))
            return out
        # Oura is inconsistent: end_date is inclusive for daily_sleep/daily_readiness but exclusive
        # for sleep/daily_activity (verified live 2026-12-07). Over-request one day, then trim.
        # Tags are filtered by UTC date, so a tag logged in the evening west of UTC on the end day falls on
        # the next UTC day: over-request two days for them.
        last = _parse_day(end)
        pad = 2 if endpoint in UTC_FILTERED_ENDPOINTS else 1
        rows = _paginate(url, {"start_date": start[:10], "end_date": (last + timedelta(days=pad)).isoformat()}, http)
        return [r for r in rows if not _record_day(r) or _parse_day(_record_day(r)) <= last]


def _record_day(rec: dict) -> str | None:
    return rec.get("day") or rec.get("start_day")
