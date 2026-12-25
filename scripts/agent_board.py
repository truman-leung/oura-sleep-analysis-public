"""Agent board: a shared, append-only message log for every agent working in this repo (stdlib only).

    python3 scripts/agent_board.py brief                       # startup read (<= 1.5 KB); marks what it shows read
    python3 scripts/agent_board.py read [--peek] [--all] [--n 20]
    python3 scripts/agent_board.py post --kind decision --summary "..." [--files a.py b.py] [--ref <commit|path>]
    python3 scripts/agent_board.py claim --files scripts/x.py --summary "what I'm doing" [--ttl-h 4] [--force]
    python3 scripts/agent_board.py release [--files scripts/x.py]

Agent name: --agent, else $AGENT_NAME, else "agent". Kinds: checkin, report, code, decision, claim, release,
note, question. The log lives in context/ (gitignored: check-in and report summaries carry personal results);
$AGENT_BOARD_DIR overrides it. Writes are serialized with flock. A claim another agent holds on the same file
makes `claim` exit 3 unless --force. Design: docs/superpowers/specs/2026-12-12-agent-board-design.md.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KINDS = ("checkin", "report", "code", "decision", "claim", "release", "note", "question")
SUMMARY_MAX = 240
LINE_MAX = 170
STATUS_LINE_MAX = 130      # check-in, report and commit lines in `brief`
BRIEF_MAX_BYTES = 1500
DEFAULT_TTL_H = 4.0
NOTICE_KINDS = ("decision", "note", "question")   # `brief` never marks one read without showing it


class ClaimConflict(Exception):
    pass


def _dir() -> Path:
    return Path(os.environ.get("AGENT_BOARD_DIR") or ROOT / "context")


def _log() -> Path:
    return _dir() / "agent_board.jsonl"


def _cursors() -> Path:
    return _dir() / "agent_board_cursors.json"


def _agent(agent: str | None) -> str:
    return agent or os.environ.get("AGENT_NAME") or "agent"


def _norm(path: str) -> str:
    """Repo-relative form of a file path, so ./scripts/x.py, scripts/x.py and /abs/repo/scripts/x.py collide."""
    p = os.path.normpath(str(path))
    if os.path.isabs(p):
        rel = os.path.relpath(os.path.realpath(p), ROOT)
        return p if rel.startswith("..") else rel
    return p


def _now(now: datetime | None = None) -> datetime:
    return now or datetime.now(timezone.utc)


@contextmanager
def _locked():
    d = _dir()
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "agent_board.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def messages() -> list[dict]:
    p = _log()
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:  # a torn line from a crash: skip it
            continue
    return out


def _last_id() -> int:
    p = _log()
    if not p.exists() or p.stat().st_size == 0:
        return 0
    with open(p, "rb") as fh:
        fh.seek(max(0, p.stat().st_size - 4096))
        tail = fh.read().decode(errors="ignore").splitlines()
    for line in reversed(tail):
        try:
            return int(json.loads(line)["id"])
        except (json.JSONDecodeError, KeyError, ValueError):
            continue
    return max((m["id"] for m in messages()), default=0)


def _append(kind: str, summary: str, agent: str | None = None, files: list[str] | None = None,
            ref: str | None = None, until: datetime | None = None, now: datetime | None = None) -> dict:
    """Write one message. The caller holds `_locked()` (flock is per handle: taking it twice would deadlock)."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    s = " ".join(str(summary).split())
    m = dict(ts=_now(now).isoformat(timespec="seconds"), agent=_agent(agent), kind=kind,
             summary=s[: SUMMARY_MAX - 1] + "…" if len(s) > SUMMARY_MAX else s, files=list(files or []))
    if ref:
        m["ref"] = ref
    if until:
        m["until"] = until.isoformat(timespec="seconds")
    m = {"id": _last_id() + 1, **m}
    with open(_log(), "ab+") as fh:
        torn = False
        if fh.tell():                      # a crash can leave a last line with no newline: start a fresh one
            fh.seek(-1, os.SEEK_END)
            torn = fh.read(1) != b"\n"
        fh.write((("\n" if torn else "") + json.dumps(m, ensure_ascii=False) + "\n").encode())
    return m


def post(kind: str, summary: str, **kw) -> dict:
    """Append one message; keywords: agent, files, ref, until, now."""
    with _locked():
        return _append(kind, summary, **kw)


def post_safe(kind: str, summary: str, **kw) -> dict | None:
    """post(), but never raises: a board problem must not break a check-in, report or commit."""
    try:
        return post(kind, summary, **kw)
    except Exception:
        return None


def open_claims(now: datetime | None = None, msgs: list[dict] | None = None) -> list[dict]:
    now = _now(now)
    live: dict[int, dict] = {}
    for m in msgs if msgs is not None else messages():
        if m["kind"] == "claim":
            live[m["id"]] = {**m, "files": [_norm(f) for f in m["files"]]}
        elif m["kind"] == "release":
            freed = {_norm(f) for f in m["files"]}
            for c in live.values():
                if c["agent"] == m["agent"]:
                    c["files"] = [f for f in c["files"] if freed and f not in freed]
    return [c for c in live.values()
            if c["files"] and datetime.fromisoformat(c["until"]) > now]


def claim(files: list[str], summary: str, agent: str | None = None, ttl_h: float = DEFAULT_TTL_H,
          force: bool = False, now: datetime | None = None) -> dict:
    me = _agent(agent)
    files = list(dict.fromkeys(_norm(f) for f in files))
    with _locked():                        # check and write under one lock, or two agents can both win
        clash = [c for c in open_claims(now) if c["agent"] != me and set(c["files"]) & set(files)]
        if clash and not force:
            raise ClaimConflict("; ".join(f"{c['agent']} holds {', '.join(sorted(set(c['files']) & set(files)))}"
                                          f" until {c['until'][11:16]}Z: {c['summary']}" for c in clash))
        return _append("claim", summary, agent=me, files=files, now=now,
                       until=_now(now) + timedelta(hours=ttl_h))


def release(files: list[str] | None = None, agent: str | None = None) -> dict:
    files = [_norm(f) for f in files] if files else None
    return post("release", "released " + (", ".join(files) if files else "all claims"), agent=agent, files=files)


def _line(m: dict, width: int = LINE_MAX) -> str:
    f = f" [{', '.join(m['files'][:3])}{'…' if len(m['files']) > 3 else ''}]" if m.get("files") else ""
    s = f"#{m['id']} {m['ts'][5:16].replace('T', ' ')} {m['agent']} {m['kind']}: {m['summary']}{f}"
    return s if len(s) <= width else s[: width - 1] + "…"


def _read_cursors() -> dict:
    p = _cursors()
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except json.JSONDecodeError:
        return {}


def _set_cursor(agent: str, last: int) -> None:
    with _locked():
        c = _read_cursors()
        c[agent] = max(int(c.get(agent, 0)), last)
        fd, tmp = tempfile.mkstemp(dir=_dir(), prefix=".agent_board_cursors.", suffix=".tmp")
        try:                               # replace, never rewrite in place: readers take no lock
            with os.fdopen(fd, "w") as fh:
                json.dump(c, fh)
            os.replace(tmp, _cursors())
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def read(agent: str | None = None, peek: bool = False, all_: bool = False, n: int = 20) -> list[str]:
    """Unread messages from other agents (newest n), one line each; advances the cursor unless peek."""
    me = _agent(agent)
    msgs = messages()
    seen = 0 if all_ else int(_read_cursors().get(me, 0))
    new = [m for m in msgs if m["id"] > seen and m["agent"] != me]
    if msgs and not peek:
        _set_cursor(me, msgs[-1]["id"])
    older = len(new) - n
    return ([f"({older} older unread not shown: read --all --n <count>)"] if older > 0 else []) + \
        [_line(m) for m in new[-n:]]


def brief(agent: str | None = None, now: datetime | None = None) -> str:
    """Startup digest within BRIEF_MAX_BYTES, newest first. Every section gets its newest line before any section
    gets a second one. The cursor stops before the oldest unread decision, note or question that did not fit, so
    those stay unread until `read`."""
    me = _agent(agent)
    msgs = messages()
    seen = int(_read_cursors().get(me, 0))
    last = lambda k: next((m for m in reversed(msgs) if m["kind"] == k), None)
    unread = [m for m in msgs if m["id"] > seen and m["agent"] != me]
    notices = [m for m in unread if m["kind"] in NOTICE_KINDS]
    answered = {str(m["ref"]).lstrip("#") for m in msgs if m.get("ref")}
    decisions = [m for m in msgs if m["kind"] == "decision"][-5:][::-1]
    questions = [m for m in msgs if m["kind"] == "question" and str(m["id"]) not in answered][-3:][::-1]
    listed = {m["id"] for m in decisions + questions}
    # (heading, [(message id, line)]), in display order
    sections: list[tuple[str, list[tuple[int, str]]]] = [
        ("Claims (open):", [(c["id"], _line(c) + f" until {c['until'][11:16]}Z") for c in open_claims(now, msgs)[::-1]]),
        (f"unread: {len(unread)}", [(m["id"], _line(m)) for m in notices[::-1] if m["id"] not in listed]),
        ("Current:", [(m["id"], f"latest {k}: " + _line(m, STATUS_LINE_MAX))
                      for k in ("checkin", "report") if (m := last(k))]),
        ("Decisions:", [(m["id"], _line(m)) for m in decisions]),
        ("Open questions:", [(m["id"], _line(m)) for m in questions]),
        ("Code:", [(m["id"], _line(m, STATUS_LINE_MAX)) for m in msgs if m["kind"] == "code"][-3:][::-1]),
    ]
    title = f"Agent board ({len(msgs)} msgs; you are {me})"
    more = "… {} more not shown (see them: agent_board.py read{}); {} still unread"
    size = sum(len(x.encode()) + 1 for x in (title, more.format(len(msgs), " --all", len(msgs)), sections[1][0]))
    taken = [0] * len(sections)
    first = [k for k, (_, lines) in enumerate(sections) if lines]
    rest = [k for k in first for _ in sections[k][1][1:]]
    full: set[int] = set()
    for k in first + rest:
        if k in full:
            continue
        head, lines = sections[k]
        cost = len(lines[taken[k]][1].encode()) + 3
        if not taken[k] and k != 1:
            cost += len(head.encode()) + 1
        if size + cost > BRIEF_MAX_BYTES:
            full.add(k)
            continue
        size += cost
        taken[k] += 1
    out, shown = [title], set()
    for (head, lines), t in zip(sections, taken):
        if t or head.startswith("unread"):             # empty sections cost tokens and say nothing
            out += [head] + [f"  {ln}" for _, ln in lines[:t]]
            shown |= {i for i, _ in lines[:t]}
    hidden = [m["id"] for m in notices if m["id"] not in shown]
    dropped = sum(len(lines) - t for (_, lines), t in zip(sections, taken))
    if dropped:
        out.append(more.format(dropped, "" if hidden else " --all", len(hidden)))
    if msgs:
        _set_cursor(me, min(hidden) - 1 if hidden else msgs[-1]["id"])
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Shared message board for agents in this repo")
    ap.add_argument("--agent", help="your agent name (default $AGENT_NAME)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("brief")
    r = sub.add_parser("read")
    r.add_argument("--peek", action="store_true")
    r.add_argument("--all", action="store_true")
    r.add_argument("--n", type=int, default=20)
    p = sub.add_parser("post")
    p.add_argument("--kind", required=True, choices=KINDS)
    p.add_argument("--summary", required=True)
    p.add_argument("--files", nargs="*", default=[])
    p.add_argument("--ref")
    c = sub.add_parser("claim")
    c.add_argument("--files", nargs="+", required=True)
    c.add_argument("--summary", required=True)
    c.add_argument("--ttl-h", type=float, default=DEFAULT_TTL_H)
    c.add_argument("--force", action="store_true")
    rl = sub.add_parser("release")
    rl.add_argument("--files", nargs="*")
    a = ap.parse_args(argv)
    if a.cmd == "brief":
        print(brief(a.agent))
    elif a.cmd == "read":
        lines = read(a.agent, peek=a.peek, all_=a.all, n=a.n)
        print("\n".join(lines) if lines else "no unread messages")
    elif a.cmd == "post":
        print(_line(post(a.kind, a.summary, agent=a.agent, files=a.files, ref=a.ref)))
    elif a.cmd == "claim":
        try:
            print(_line(claim(a.files, a.summary, agent=a.agent, ttl_h=a.ttl_h, force=a.force)))
        except ClaimConflict as e:
            print(f"claim refused: {e}", file=sys.stderr)
            return 3
    elif a.cmd == "release":
        print(_line(release(a.files or None, agent=a.agent)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
