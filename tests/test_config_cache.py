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
    p1 = cache.write_cache("sleep", "2020-12-01", "2020-12-07", [{"x": 1}], {"q": 1})
    p2 = cache.write_cache("sleep", "2020-12-01", "2020-12-07", [{"x": 1}], {"q": 1})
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
