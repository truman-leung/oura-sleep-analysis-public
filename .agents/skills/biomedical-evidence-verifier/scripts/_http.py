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
import unicodedata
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

_D, _M = r"(?:0?[1-9]|[12]\d|3[01])", r"(?:0[1-9]|1[0-2])"
_MON = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?"
        r"|nov(?:ember)?|dec(?:ember)?)\.?")
# A roman numeral, not the pronoun: "type I error", "phase I/II", "types I and II".
_ROMAN = "".join(rf"(?<!\b{w}[ -])" for w in ("type", "types", "class", "phase", "stage", "grade", "level", "group", "complex",
                                              "angiotensin", "mallampati", "bipolar"))
# "3/6/12 months" and "AHI 5/15/30" are lists of values, not dates.
_LIST = r"(?!\s*-?\s*(?:months?|weeks?|days?|years?|hours?|minutes?|events?|mo|wks?|mg|cm|mm|h|%)(?!\w))"
PHI_PATTERNS = {   # matched against _plain(text)
    "email": re.compile(r"[\w.+-]{1,64}@[\w-]+\.[\w.]+"),
    "phone": re.compile(r"(?:\(?\d{3}\)[\s.-]?|\b(?:\+?\d{1,2}[\s.-]?)?\d{3}[\s./-])\d{3}[\s./-]\d{4}\b"
                        r"|(?:\(\d{3}\)\s?|\b\d{3}[.-])\d{7}\b|(?<!\d)\+\d(?:[\s().-]?\d){8,14}\b"),
    "iso_date": re.compile(rf"(?<!\d)(?:19|20)\d{{2}}([-/_]){_D}\1{_D}(?!\d)"),   # year first, then either order
    "day_first_date": re.compile(r"(?<!\d)\d{1,2}([-._])\d{1,2}\1(?:19|20)\d{2}(?!\d)"),
    "dotted_date": re.compile(rf"(?<![\d.])(?:19|20)\d{{2}}\.{_D}\.{_D}(?![\d.]*\d)"),
    "compact_date": re.compile(rf"(?<!\d)(?<!EXT_ID:)(?<!PMID:)(?<!PMID )(?<!PMID: )(?:19|20)\d{{2}}{_M}(?:0[1-9]|[12]\d|3[01])"
                               r"(?!\d)(?!\[(?:uid|pmid)\])", re.I),
    "written_date": re.compile(rf"(?<!\d)\d{{1,2}}(?:st|nd|rd|th)?[\s-]+(?:of\s+)?{_MON}[\s,-]+(?:19|20)\d{{2}}(?!\d)"
                               rf"|\b{_MON}[\s-]+\d{{1,2}}(?:st|nd|rd|th)?[\s,-]+(?:19|20)\d{{2}}(?!\d)", re.I),
    "slash_date": re.compile(rf"(?<!AHI )(?<!RDI )(?<!ODI )\b\d{{1,2}}/\d{{1,2}}/(?:\d{{4}}|\d{{2,3}}(?!\d){_LIST})", re.I),
    "long_number(serial/MRN/ID)": re.compile(r"\b\d{9,}\b"),
    "uuid": re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I),
    "file_path": re.compile(r"~(?:[a-z_][\w.-]*)?/|/(?:users|home|volumes|private|tmp|var)/|\b[a-z]:\\|(?:^|\s)\.{1,2}/"
                            r"|\b[\w-]{1,80}\.(?:json|csv|xml|edf|xlsx?|gz|zip|pdf)\b", re.I),
    "device_serial_tag": re.compile(r"\b(?:SRN|MRN|DOB)\b|\bserial\b\W{0,3}(?:(?:no|num|number|id)\b|#|\d)", re.I),
    "personal_pronoun_history": re.compile(rf"\b(?:my|me(?!/CFS)|I'm|mine)\b|{_ROMAN}\bI\b", re.I),
}


def _plain(text: str) -> str:
    """The text as the patterns see it: one Unicode form, plain quotes and dashes, no invisible characters."""
    text = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    text = re.sub("[\u2018\u2019\u02bc`\u00b4]", "'", re.sub("[\u2010-\u2015\u2212]", "-", text))
    return re.sub(r"\s+", " ", text)


def _words(text: str) -> str:
    """Lower case, with "_" and "-" read as spaces, so "dr_name" and "van-der-x" match their denylist terms."""
    return re.sub(r"[\s_-]+", " ", _plain(text).lower()).strip()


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


# Shapes that real DOIs contain (long article numbers, vol/issue/page, a trailing "-I"), so not personal there.
DOI_SHAPES = ("phone", "slash_date", "day_first_date", "dotted_date", "compact_date", "long_number(serial/MRN/ID)", "personal_pronoun_history")


def guard(text: str, allow: tuple[str, ...] = ()) -> str:
    """Return text unchanged if it looks de-identified; raise PHIRefused otherwise. `allow` skips named patterns
    (never the denylist). The message names the kind of match, not the matched term."""
    plain, words = _plain(text), _words(text)
    hits = [name for name, rx in PHI_PATTERNS.items() if name not in allow and rx.search(plain)]
    if any(re.search(rf"\b{re.escape(w)}\b", words) for w in map(_words, _denylist()) if w):
        hits.append("denylist")
    if hits:
        raise PHIRefused(f"query refused, looks like personal data ({', '.join(hits)}). "
                         "Rewrite it as an abstract PICO question with no dates, IDs or first person.")
    return text


CONTACT_ENV = {"eutils.ncbi.nlm.nih.gov": "NCBI_EMAIL", "api.crossref.org": "CROSSREF_MAILTO"}


def contact(host: str) -> str | None:
    """Contact address for one service (NCBI `email` or Crossref polite pool), from its own env variable only.
    Never defaulted, and never sent to the other service."""
    return os.environ.get(CONTACT_ENV.get(host, "")) or None


MAX_RETRY_AFTER = 60.0


def _check_url(url: str) -> None:
    u = urlparse(url)
    if u.username is not None or u.password is not None:
        raise PermissionError("URL carries a user name or password")
    if u.hostname not in ALLOWED_HOSTS or u.scheme != "https":
        raise PermissionError(f"host not allowlisted: {u.scheme}://{u.hostname}")
    try:
        port = u.port
    except ValueError as e:
        raise PermissionError(f"invalid port for {u.hostname}") from e
    if port not in (None, 443):
        raise PermissionError(f"port not allowed: {u.hostname}:{port}")


class _AllowlistRedirect(urllib.request.HTTPRedirectHandler):
    """Re-check every redirect target against the allowlist (https + one of ALLOWED_HOSTS)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


# An empty ProxyHandler replaces the default one, so http(s)_proxy variables cannot reroute the traffic.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _AllowlistRedirect)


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
    mailto = contact(u.hostname) if u.hostname == "api.crossref.org" else None
    ua = f"{TOOL}/1.0" + (f" (mailto:{mailto})" if mailto else "")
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
