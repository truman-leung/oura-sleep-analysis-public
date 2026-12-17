import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

TOKEN_URL = "https://api.ouraring.com/oauth/token"


def _creds():
    from oura_mcp import config
    config.save_json("credentials.json", {"client_id": "cid", "client_secret": "sec"})


def test_authorize_url_has_pkce_and_exact_redirect_no_scope():
    from oura_mcp import auth
    url = auth.authorize_url("cid", "st", "chal")
    u = urlparse(url)
    assert f"{u.scheme}://{u.netloc}{u.path}" == "https://cloud.ouraring.com/oauth/authorize"
    q = parse_qs(u.query)
    assert q["response_type"] == ["code"]
    assert q["redirect_uri"] == ["http://localhost:8765/callback"]
    assert q["code_challenge_method"] == ["S256"]
    assert q["code_challenge"] == ["chal"] and q["state"] == ["st"]
    assert "scope" not in q


def test_pkce_pair_is_s256():
    import base64, hashlib
    from oura_mcp import auth
    verifier, challenge = auth.pkce_pair()
    assert 43 <= len(verifier) <= 128
    expect = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == expect


@respx.mock
def test_exchange_code_posts_verifier_and_user_agent_and_stores_expiry():
    from oura_mcp import auth, config
    _creds()
    route = respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={
        "access_token": "A1", "refresh_token": "R1", "expires_in": 100, "token_type": "bearer"}))
    auth.exchange_code("CODE", "VERIFIER")
    req = route.calls.last.request
    body = parse_qs(req.content.decode())
    assert body["code_verifier"] == ["VERIFIER"] and body["grant_type"] == ["authorization_code"]
    assert body["redirect_uri"] == ["http://localhost:8765/callback"]
    assert req.headers["user-agent"] == "oura-mcp-local/0.1"
    tok = config.load_json("token.json")
    assert tok["access_token"] == "A1" and tok["expires_at"] > time.time()


@respx.mock
def test_refresh_persists_rotated_refresh_token():
    from oura_mcp import auth, config
    _creds()
    config.save_json("token.json", {"access_token": "A1", "refresh_token": "R1", "expires_at": 0})
    route = respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={
        "access_token": "A2", "refresh_token": "R2", "expires_in": 100}))
    auth.refresh("A1")
    assert parse_qs(route.calls.last.request.content.decode())["refresh_token"] == ["R1"]
    tok = config.load_json("token.json")
    assert tok["refresh_token"] == "R2" and tok["access_token"] == "A2"


@respx.mock
def test_refresh_skips_network_when_another_process_already_refreshed():
    from oura_mcp import auth, config
    _creds()
    config.save_json("token.json", {"access_token": "NEW", "refresh_token": "R2", "expires_at": time.time() + 999})
    route = respx.post(TOKEN_URL)
    tok = auth.refresh("OLD")
    assert route.call_count == 0 and tok["access_token"] == "NEW"


@respx.mock
def test_access_token_refreshes_once_when_expired():
    from oura_mcp import auth, config
    _creds()
    config.save_json("token.json", {"access_token": "A1", "refresh_token": "R1", "expires_at": time.time() + 10})
    route = respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={
        "access_token": "A2", "refresh_token": "R2", "expires_in": 100000}))
    assert auth.access_token() == "A2"
    assert auth.access_token() == "A2"
    assert route.call_count == 1


def test_access_token_without_token_raises():
    from oura_mcp import auth
    _creds()
    with pytest.raises(auth.NotAuthenticated):
        auth.access_token()


@respx.mock
def test_failed_refresh_raises_not_authenticated():
    from oura_mcp import auth, config
    _creds()
    config.save_json("token.json", {"access_token": "A1", "refresh_token": "R1", "expires_at": 0})
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(400, json={"error": "invalid_grant"}))
    with pytest.raises(auth.NotAuthenticated):
        auth.refresh("A1")


def test_status_reveals_no_secrets():
    from oura_mcp import auth, config
    _creds()
    config.save_json("token.json", {"access_token": "SECRET_A", "refresh_token": "SECRET_R", "expires_at": time.time() + 50})
    s = auth.status()
    assert s["signed_in"] is True and s["has_credentials"] is True
    assert "SECRET" not in repr(s) and "sec" not in repr(s.values())


def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("localhost", 0))
        return s.getsockname()[1]


def _run_flow_with_redirect(monkeypatch, query_for_state):
    """Drive run_login_flow; the fake browser hits the callback with query_for_state(state)."""
    import threading
    import urllib.request
    from oura_mcp import auth, config
    config.save_json("credentials.json", {"client_id": "cid", "client_secret": "sec"})
    port = _free_port()
    monkeypatch.setattr(auth, "CALLBACK_PORT", port)
    page = {}
    threads = []

    def browser(url):
        state = parse_qs(urlparse(url).query)["state"][0]

        def hit():
            import time as _t
            _t.sleep(0.2)
            with urllib.request.urlopen(f"http://localhost:{port}/callback?{query_for_state(state)}") as r:
                page["html"] = r.read().decode()
        th = threading.Thread(target=hit, daemon=True)
        threads.append(th)
        th.start()

    monkeypatch.setattr(auth.webbrowser, "open", browser)
    with pytest.raises(SystemExit) as e:
        auth.run_login_flow()
    for th in threads:
        th.join(timeout=5)
    return str(e.value), page.get("html", "")


def test_callback_escapes_error_html(monkeypatch):
    msg, html_page = _run_flow_with_redirect(monkeypatch, lambda s: "error=%3Cscript%3Ealert(1)%3C%2Fscript%3E")
    assert "<script>" not in html_page and "&lt;script&gt;" in html_page
    assert "not completed" in msg


def test_callback_without_code_fails_cleanly(monkeypatch):
    msg, _ = _run_flow_with_redirect(monkeypatch, lambda s: f"state={s}")
    assert "no authorization code" in msg


def test_wait_for_callback_times_out():
    import http.server
    import time as _t
    from oura_mcp import auth
    srv = http.server.HTTPServer(("localhost", _free_port()), http.server.BaseHTTPRequestHandler)
    t0 = _t.monotonic()
    auth.wait_for_callback(srv, 0.3)
    assert _t.monotonic() - t0 < 5


def test_token_lock_is_private():
    import stat
    from oura_mcp import auth, config
    with auth._token_lock():
        pass
    mode = stat.S_IMODE((config.SECRETS_DIR / "token.lock").stat().st_mode)
    assert mode == 0o600


def test_login_hint_uses_project_root_not_a_hardcoded_home():
    from oura_mcp import auth, config
    assert str(config.ROOT) in auth.LOGIN_HINT and str(Path.home()) not in auth.LOGIN_HINT.replace(str(config.ROOT), "")
