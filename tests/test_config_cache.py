import json
import stat


def test_save_and_load_json_roundtrip_with_private_mode():
    from oura_mcp import config
    config.save_json("token.json", {"a": 1})
    assert config.load_json("token.json") == {"a": 1}
    mode = stat.S_IMODE((config.SECRETS_DIR / "token.json").stat().st_mode)
    assert mode == 0o600
    assert stat.S_IMODE(config.SECRETS_DIR.stat().st_mode) == 0o700


def test_load_json_missing_returns_none():
    from oura_mcp import config
    assert config.load_json("nope.json") is None


def test_write_cache_never_overwrites():
    from oura_mcp import cache
    p1 = cache.write_cache("sleep", "2021-02-02", "2021-02-08", [{"x": 1}], {"q": 1})
    p2 = cache.write_cache("sleep", "2021-02-02", "2021-02-08", [{"x": 1}], {"q": 1})
    assert p1 != p2 and p1.exists() and p2.exists()
    body = json.loads(p1.read_text())
    assert set(body) == {"endpoint", "start", "end", "fetched_utc", "count", "meta", "data"}
    assert body["count"] == 1
    assert p1.parent.name == "sleep"


def test_write_cache_snapshot_name():
    from oura_mcp import cache
    p = cache.write_cache("personal_info", None, None, {"id": "x"}, {})
    assert p.name.startswith("snapshot__")
    assert json.loads(p.read_text())["count"] == 1


def test_write_cache_is_private_and_leaves_no_temp_file():
    from oura_mcp import cache, config
    (config.CACHE_DIR / "_sandbox").mkdir(parents=True, mode=0o755)
    p = cache.write_cache("_sandbox/sleep", "2021-02-02", "2021-02-08", [{"x": 1}], {})
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    for d in (config.CACHE_DIR, config.CACHE_DIR / "_sandbox", p.parent):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert [f.name for f in p.parent.iterdir()] == [p.name]


def test_write_cache_failure_leaves_nothing(monkeypatch):
    import pytest
    from oura_mcp import cache, config
    with pytest.raises(TypeError):
        cache.write_cache("sleep", "2021-02-02", "2021-02-08", [{"x": object()}], {})
    assert list((config.CACHE_DIR / "sleep").iterdir()) == []


def test_write_cache_same_instant_gets_a_new_name(monkeypatch):
    from datetime import datetime, timezone
    from oura_mcp import cache

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2021, 2, 9, tzinfo=timezone.utc)

    monkeypatch.setattr(cache, "datetime", Frozen)
    paths = [cache.write_cache("sleep", "2021-02-02", "2021-02-08", [{"x": i}], {}) for i in range(3)]
    assert [json.loads(p.read_text())["data"][0]["x"] for p in paths] == [0, 1, 2]
