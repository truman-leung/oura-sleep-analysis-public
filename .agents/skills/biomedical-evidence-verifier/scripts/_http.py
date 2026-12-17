"""Egress guard for the evidence scripts: allowlisted HTTPS hosts, PHI refusal, rate limits. Stdlib only.

The verifier never reads patient files. Every outbound query string passes `guard()`, which
REFUSES (does not silently strip) text that looks like personal data, so the caller must rewrite
the question as an abstract PICO query.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse

ALLOWED_HOSTS = {"eutils.ncbi.nlm.nih.gov", "www.ebi.ac.uk", "clinicaltrials.gov", "api.crossref.org"}
TOOL = "sleep-evidence-verifier"
MIN_INTERVAL = {"eutils.ncbi.nlm.nih.gov": 0.35, "www.ebi.ac.uk": 0.2,
                "clinicaltrials.gov": 0.2, "api.crossref.org": 0.1}
_last: dict[str, float] = {}

PHI_PATTERNS = {
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    "phone": re.compile(r"\b(?:\+?\d{1,2}[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b"),
    "iso_date": re.compile(r"\b(19|20)\d{2}-\d{2}-\d{2}\b"),
    "slash_date": re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b"),
    "long_number(serial/MRN/ID)": re.compile(r"\b\d{9,}\b"),
    "uuid": re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I),
    "file_path": re.compile(r"(?:~|/Users/|/home/|[A-Z]:\\)"),
    "device_serial_tag": re.compile(r"\b(SRN|serial|MRN|DOB)\b", re.I),
    "personal_pronoun_history": re.compile(r"\b(my|me|I|I'm|mine)\b"),
}


class PHIRefused(ValueError):
    pass


ROOT = Path(__file__).resolve().parents[4]
DENYLIST_FILE = ROOT / ".oura" / "lit_denylist.txt"


def _denylist() -> list[str]:
    """Env LIT_DENYLIST (comma-separated) + .oura/lit_denylist.txt (one term per line, written by
    scripts/load_clinical.py --write-denylist). Only the term list is read, never patient records."""
    terms = [w.strip().lower() for w in os.environ.get("LIT_DENYLIST", "").split(",") if w.strip()]
    path = Path(os.environ.get("LIT_DENYLIST_FILE", DENYLIST_FILE))
    if path.exists():
        terms += [w.strip().lower() for w in path.read_text().splitlines() if w.strip()]
    return terms


def guard(text: str) -> str:
    """Return text unchanged if it looks de-identified; raise PHIRefused otherwise."""
    hits = [name for name, rx in PHI_PATTERNS.items() if rx.search(text)]
    hits += [f"denylist:{w}" for w in _denylist() if re.search(rf"\b{re.escape(w)}\b", text.lower())]
    if hits:
        raise PHIRefused(f"query refused, looks like personal data ({', '.join(hits)}). "
                         "Rewrite it as an abstract PICO question with no dates, IDs or first person.")
    return text


def contact() -> str | None:
    """Contact address for NCBI `email` / Crossref polite pool, from the environment only.
    Never defaulted: the user's personal address is not sent unless they set it themselves."""
    return os.environ.get("NCBI_EMAIL") or os.environ.get("CROSSREF_MAILTO") or None


MAX_RETRY_AFTER = 60.0


def _check_url(url: str) -> None:
    u = urlparse(url)
    if u.hostname not in ALLOWED_HOSTS or u.scheme != "https":
        raise PermissionError(f"host not allowlisted: {u.scheme}://{u.hostname}")


class _AllowlistRedirect(urllib.request.HTTPRedirectHandler):
    """Re-check every redirect target against the allowlist (https + one of ALLOWED_HOSTS)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_AllowlistRedirect)


def _urlopen(req, timeout):
    return _OPENER.open(req, timeout=timeout)


def retry_after_seconds(value, default: float, cap: float = MAX_RETRY_AFTER) -> float:
    """Retry-After as seconds (number or HTTP-date), clamped to [0, cap]; never raises."""
    if value is None:
        return max(0.0, min(float(default), cap))
    try:
        wait = float(value)
    except (TypeError, ValueError):
        try:
            when = parsedate_to_datetime(str(value))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            wait = (when - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, IndexError, OverflowError):
            wait = float(default)
    if wait != wait:
        wait = float(default)
    return max(0.0, min(wait, cap))


class Response:
    def __init__(self, status: int, body: bytes, headers: dict):
        self.status_code, self.content, self.headers = status, body, headers

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.text)


def get(url: str, params: dict | None = None, *, retries: int = 3, accept_404: bool = False,
        timeout: float = 20) -> Response:
    _check_url(url)
    u = urlparse(url)
    full = url + ("?" + urlencode(params, doseq=True) if params else "")
    ua = f"{TOOL}/1.0" + (f" (mailto:{contact()})" if contact() and u.hostname == "api.crossref.org" else "")
    for attempt in range(retries + 1):
        wait = MIN_INTERVAL.get(u.hostname, 0.35)
        if u.hostname.startswith("eutils") and os.environ.get("NCBI_API_KEY"):
            wait = 0.12
        dt = time.monotonic() - _last.get(u.hostname, 0.0)
        if dt < wait:
            time.sleep(wait - dt)
        _last[u.hostname] = time.monotonic()
        try:
            with _urlopen(urllib.request.Request(full, headers={"User-Agent": ua}), timeout) as r:
                return Response(r.status, r.read(), dict(r.headers))
        except urllib.error.HTTPError as e:
            if e.code == 404 and accept_404:
                return Response(404, e.read() or b"", dict(e.headers or {}))
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(retry_after_seconds((e.headers or {}).get("Retry-After"), 2 ** attempt))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries:
                time.sleep(2 ** attempt)
                continue
            raise
    raise RuntimeError("unreachable")
