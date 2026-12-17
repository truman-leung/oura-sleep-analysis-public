import json

import pytest


def test_fetch_when_not_signed_in_returns_instruction():
    from oura_mcp import server
    out = server.fetch("sleep", "2020-12-01", "2020-12-07")
    assert "error" in out and "uv run oura-mcp auth" in out["error"]


def test_fetch_writes_cache_and_returns_summary(monkeypatch):
    from oura_mcp import server
    monkeypatch.setattr(server.client, "fetch", lambda *a, **k: [{"id": 1}, {"id": 2}])
    out = server.fetch("sleep", "2020-12-01", "2020-12-07")
    assert out["count"] == 2 and out["sample"] == {"id": 1}
    body = json.loads(open(out["cache_path"]).read())
    assert body["data"] == [{"id": 1}, {"id": 2}] and body["meta"]["sandbox"] is False


def test_sandbox_results_cached_separately(monkeypatch):
    from oura_mcp import server
    monkeypatch.setattr(server.client, "fetch", lambda *a, **k: [{"id": 1}])
    out = server.fetch("sleep", "2020-12-01", "2020-12-07", sandbox=True)
    assert "/_sandbox/sleep/" in out["cache_path"]


def test_sync_all_continues_past_failures(monkeypatch):
    from oura_mcp import server, client
    def fake(endpoint, start=None, end=None, sandbox=False):
        if endpoint == "daily_spo2":
            raise client.OuraAPIError(403, "nope")
        return [{"e": endpoint}]
    monkeypatch.setattr(server.client, "fetch", fake)
    out = server.sync_all("2020-12-01", "2020-12-07")
    assert out["results"]["daily_spo2"]["error"] == "nope"
    assert out["results"]["sleep"]["count"] == 1
    assert set(out["results"]) == set(client.ALL_ENDPOINTS)


def test_auth_status_has_no_secrets():
    from oura_mcp import server, config
    config.save_json("token.json", {"access_token": "SECRET", "refresh_token": "SECRET2", "expires_at": 1})
    assert "SECRET" not in json.dumps(server.auth_status())


def test_sync_since_last_rejects_bad_today():
    from oura_mcp import server
    res = server.sync_since_last(today="2026-13-45")
    assert "error" in res and "ISO date" in res["error"]


def test_sync_all_records_network_failure_per_endpoint(monkeypatch):
    from oura_mcp import client, server

    def boom(ep, *a, **k):
        raise client.OuraAPIError(0, "Network error contacting Oura")

    monkeypatch.setattr(client, "fetch", boom)
    res = server.sync_all("2020-12-01", "2020-12-02")
    assert "error" not in res  # did not abort the whole sync
    assert all(r["status"] == 0 for r in res["results"].values())
