"""OAuth2 authorization-code + PKCE flow and single-use refresh-token handling.

Oura refresh tokens are single-use, so every refresh happens under an exclusive
file lock and the rotated pair is written to disk before it is returned.
"""
from __future__ import annotations

import base64
import contextlib
import fcntl
import getpass
import hashlib
import html
import http.server
import os
import secrets
import threading
import time
import webbrowser
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from . import config

AUTHORIZE_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"
REDIRECT_URI = "http://localhost:8765/callback"
CALLBACK_PORT = 8765
EXPIRY_MARGIN_S = 300
CALLBACK_TIMEOUT_S = 300
LOGIN_HINT = f"Run `uv run oura-mcp auth` in {config.ROOT} (the project folder) to sign in to Oura."


class NotAuthenticated(Exception):
    pass


class OuraAPIError(Exception):
    """An Oura request failed for a reason other than sign-in (status 0 = network error)."""
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_url(client_id: str, state: str, code_challenge: str) -> str:
    # No `scope`: Oura then requests every scope the app is registered for.
    return AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    })


def _credentials() -> dict:
    creds = config.load_json("credentials.json")
    if not creds or not creds.get("client_id") or not creds.get("client_secret"):
        raise NotAuthenticated("No Oura client credentials saved. " + LOGIN_HINT)
    return creds


@contextlib.contextmanager
def _token_lock():
    config._ensure_secrets_dir()
    path = config.SECRETS_DIR / "token.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    os.fchmod(fd, 0o600)  # also tighten a lock file left by an older version
    with os.fdopen(fd, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _post_token(form: dict) -> dict:
    creds = _credentials()
    form = {**form, "client_id": creds["client_id"], "client_secret": creds["client_secret"]}
    try:
        resp = httpx.post(TOKEN_URL, data=form, headers={"User-Agent": config.USER_AGENT}, timeout=30)
    except httpx.RequestError as e:
        raise OuraAPIError(0, f"Network error contacting Oura's sign-in server: {type(e).__name__}: {e}") from e
    if resp.status_code != 200:
        try:
            err = resp.json()
            detail = err.get("error_description") or err.get("error") or err.get("detail")
        except (ValueError, AttributeError):
            detail = resp.text[:200]
        raise NotAuthenticated(f"Oura token request failed ({resp.status_code}: {detail}). " + LOGIN_HINT)
    try:
        tok = resp.json()
    except ValueError:
        tok = None
    if not isinstance(tok, dict) or not isinstance(tok.get("access_token"), str) or not tok["access_token"]:
        # Never quote the body: it may hold a token. The saved pair is left as it was.
        raise OuraAPIError(200, "Oura's sign-in server replied without an access token. Try again; if it repeats: "
                           + LOGIN_HINT)
    try:
        lifetime = int(tok.get("expires_in", 0))
    except (TypeError, ValueError):
        lifetime = 0
    tok["expires_at"] = time.time() + lifetime
    tok["obtained_at"] = time.time()
    config.save_json("token.json", tok)
    return tok


def exchange_code(code: str, code_verifier: str) -> dict:
    with _token_lock():
        return _post_token({
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "code_verifier": code_verifier,
        })


def refresh(stale_access_token: str | None = None) -> dict:
    """Refresh the token pair. If another process already rotated it, reuse that."""
    with _token_lock():
        tok = config.load_json("token.json")
        if not tok or not tok.get("refresh_token"):
            raise NotAuthenticated("Not signed in to Oura. " + LOGIN_HINT)
        if stale_access_token is not None and tok.get("access_token") != stale_access_token:
            return tok
        return _post_token({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})


def access_token() -> str:
    tok = config.load_json("token.json")
    if not tok or not tok.get("access_token"):
        raise NotAuthenticated("Not signed in to Oura. " + LOGIN_HINT)
    if tok.get("expires_at", 0) - EXPIRY_MARGIN_S <= time.time():
        tok = refresh(tok["access_token"])
    return tok["access_token"]


def status() -> dict:
    creds = config.load_json("credentials.json") or {}
    tok = config.load_json("token.json") or {}
    exp = tok.get("expires_at")
    return {
        "has_credentials": bool(creds.get("client_id") and creds.get("client_secret")),
        "signed_in": bool(tok.get("access_token")),
        "expires_at": datetime.fromtimestamp(exp, timezone.utc).isoformat() if exp else None,
        "access_token_expired": bool(exp and exp <= time.time()),
        "granted_scope": tok.get("scope"),
    }


def wait_for_callback(server: http.server.HTTPServer, timeout_s: float) -> None:
    """Serve until the handler shuts the server down or `timeout_s` elapses, then close it."""
    timer = threading.Timer(timeout_s, server.shutdown)
    timer.daemon = True
    timer.start()
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        timer.cancel()
        server.server_close()


def run_login_flow() -> None:
    """Interactive sign-in. Prompts for client id/secret on first run."""
    creds = config.load_json("credentials.json") or {}
    if not creds.get("client_id") or not creds.get("client_secret"):
        print("Oura application credentials (cloud.ouraring.com → My Applications).")
        cid = creds.get("client_id") or input("Client ID: ").strip()
        if creds.get("client_id"):
            print(f"Client ID: {cid} (saved)")
        csec = creds.get("client_secret") or getpass.getpass("Client Secret (input hidden): ").strip()
        if not cid or not csec:
            raise SystemExit("Client ID and secret are both required.")
        creds = {"client_id": cid, "client_secret": csec}
        config.save_json("credentials.json", creds)

    state = secrets.token_urlsafe(24)
    verifier, challenge = pkce_pair()
    result: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 10  # an idle connection must not block the single-threaded server

        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            if u.path != "/callback":
                self.send_response(404); self.end_headers(); return
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            # A stray or forged request must not end the login: answer it and keep waiting for the real one.
            genuine = q.get("state") == state
            error = q.get("error") or ("state mismatch" if not genuine else
                                       None if "code" in q else "no authorization code in the redirect")
            self.send_response(200 if genuine else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "Signed in to Oura. You can close this tab." if error is None else \
                f"Oura sign-in failed: {html.escape(error)}. You can close this tab."
            self.wfile.write(f"<html><body style='font-family:sans-serif'><p>{msg}</p></body></html>".encode())
            if genuine:
                result.update(q)
                threading.Thread(target=self.server.shutdown, daemon=True).start()

        def log_message(self, *a):
            pass

    # Loopback only; HTTPServer already sets allow_reuse_address.
    server = http.server.HTTPServer(("127.0.0.1", CALLBACK_PORT), Handler)
    url = authorize_url(creds["client_id"], state, challenge)
    print("Opening your browser to sign in to Oura. If it doesn't open, visit:\n" + url)
    webbrowser.open(url)
    wait_for_callback(server, CALLBACK_TIMEOUT_S)
    if not result:
        raise SystemExit(f"Sign-in timed out after {CALLBACK_TIMEOUT_S} s with no valid reply from the browser. "
                         "Run `uv run oura-mcp auth` again.")

    if result.get("error"):
        raise SystemExit(f"Oura sign-in was not completed: {result.get('error')} {result.get('error_description', '')}")
    if "code" not in result:
        raise SystemExit("Sign-in failed: Oura's redirect carried no authorization code. Try again.")
    try:
        tok = exchange_code(result["code"], verifier)
    except (NotAuthenticated, OuraAPIError) as e:
        raise SystemExit(str(e)) from e
    print(f"Signed in. Access token valid until {datetime.fromtimestamp(tok['expires_at']).isoformat(timespec='minutes')}.")
