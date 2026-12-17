import json
from datetime import date

import pytest


def _seed(endpoint, rows, fetched, start="2020-11-01", end="2020-11-30", sandbox=False):
    from oura_mcp import config
    folder = config.CACHE_DIR / ("_sandbox/" + endpoint if sandbox else endpoint)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{start}_{end}__{fetched.replace(':', '').replace('-', '')}.json"
    path.write_text(json.dumps({"endpoint": endpoint, "start": start, "end": end,
                                "fetched_utc": fetched, "count": len(rows), "meta": {}, "data": rows}))
    return path


def test_newest_cached_day_uses_day_start_day_and_timestamp():
    from oura_mcp import cache
    _seed("sleep", [{"id": "a", "day": "2020-11-20"}, {"id": "b", "day": "2020-12-03"}], "2020-12-04T00:00:00+00:00")
    _seed("enhanced_tag", [{"id": "t", "start_day": "2020-12-01"}], "2020-12-04T00:00:00+00:00")
    _seed("heartrate", [{"timestamp": "2020-12-05T10:00:00+00:00", "bpm": 60, "source": "awake"}], "2020-12-06T00:00:00+00:00")
    assert cache.newest_cached_day("sleep") == date(2020, 12, 3)
    assert cache.newest_cached_day("enhanced_tag") == date(2020, 12, 1)
    assert cache.newest_cached_day("heartrate") == date(2020, 12, 5)


def test_newest_cached_day_ignores_sandbox_and_returns_none_without_cache():
    from oura_mcp import cache
    _seed("sleep", [{"id": "x", "day": "2021-01-01"}], "2020-12-04T00:00:00+00:00", sandbox=True)
    assert cache.newest_cached_day("sleep") is None


def test_incremental_range_applies_lookback():
    from oura_mcp import server
    _seed("sleep", [{"id": "b", "day": "2020-12-03"}], "2020-12-04T00:00:00+00:00")
    assert server.incremental_range("sleep", 3, date(2020, 12, 7)) == ("2020-11-30", "2020-12-07")
    assert server.incremental_range("sleep", 0, date(2020, 12, 7)) == ("2020-12-03", "2020-12-07")


def test_incremental_range_falls_back_without_cache():
    from oura_mcp import server
    assert server.incremental_range("daily_sleep", 3, date(2020, 12, 7)) == ("2019-10-02", "2020-12-07")


def test_incremental_range_never_starts_after_today():
    from oura_mcp import server
    _seed("sleep", [{"id": "b", "day": "2020-12-20"}], "2020-12-04T00:00:00+00:00")
    assert server.incremental_range("sleep", 3, date(2020, 12, 7)) == ("2020-12-07", "2020-12-07")


def test_sync_since_last_fetches_ranges_and_refetches_snapshots(monkeypatch):
    from oura_mcp import server, client
    _seed("sleep", [{"id": "b", "day": "2020-12-03"}], "2020-12-04T00:00:00+00:00")
    calls = {}
    def fake(endpoint, start=None, end=None, sandbox=False):
        calls[endpoint] = (start, end)
        return {"id": "p"} if endpoint == "personal_info" else []
    monkeypatch.setattr(server.client, "fetch", fake)
    out = server.sync_since_last(lookback_days=3, today="2020-12-07")
    assert calls["sleep"] == ("2020-11-30", "2020-12-07")
    assert calls["daily_sleep"] == ("2019-10-02", "2020-12-07")
    assert calls["personal_info"] == (None, None) and calls["ring_configuration"] == (None, None)
    assert out["results"]["sleep"]["range"] == ["2020-11-30", "2020-12-07"]
    assert set(out["results"]) == set(client.ALL_ENDPOINTS)


def test_sync_since_last_is_append_only(monkeypatch):
    from oura_mcp import server, config
    old = _seed("sleep", [{"id": "b", "day": "2020-12-03"}], "2020-12-04T00:00:00+00:00")
    before = old.read_text()
    monkeypatch.setattr(server.client, "fetch", lambda *a, **k: [{"id": "b", "day": "2020-12-03"}])
    server.sync_since_last(lookback_days=3, today="2020-12-07")
    assert old.read_text() == before
    assert len(list((config.CACHE_DIR / "sleep").glob("*.json"))) == 2


def test_newest_cached_day_skips_corrupt_files():
    from oura_mcp import cache, config
    _seed("sleep", [{"id": "a", "day": "2020-11-20"}], "2020-12-04T00:00:00+00:00")
    bad = config.CACHE_DIR / "sleep" / "2020-12-01_2020-12-02__corrupt.json"
    bad.write_text("{not json")
    (config.CACHE_DIR / "sleep" / "2020-12-03_2020-12-04__list.json").write_text("[1, 2]")
    assert cache.newest_cached_day("sleep") == date(2020, 11, 20)
