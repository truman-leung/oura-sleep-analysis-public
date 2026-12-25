"""Check git commits for personal data before they leave this machine (stdlib only, no network).

    python3 scripts/scan_personal_data.py [<commit or tag> ...]   # default HEAD; whole tree, paths, message, author
    python3 scripts/scan_personal_data.py --pre-push              # .githooks/pre-push: reads the refs git is pushing

What counts as personal comes only from gitignored local files (found from a linked worktree too): the literature
denylist (.oura/lit_denylist.txt), the dates in subject.local.json, SUBJECT_ACTIVE.md and sleep_clinical_compilation.json
in any common format, the medication and substance tag names and `private_terms` in subject.local.json, and any author
address that is not a GitHub no-reply one. A fictional date in subject.example.json may not reuse a real month and day
either. Findings name the file, line and kind, never the value. Exit 1 on a finding, 2 when there is nothing local to
check against. A clean scan is not proof: free-text findings (results, symptoms) still need a read.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unicodedata
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FULL_DATE = re.compile(r"(?<!\d)(?:19|20)\d{2}-\d{2}-\d{2}(?!\d)")
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
YMD = re.compile(r"(?<!\d)((?:19|20)\d{2})([-/._]?)(\d{1,2})\2(\d{1,2})(?!\d)")
XXY = re.compile(r"(?<!\d)(\d{1,2})([-/._])(\d{1,2})\2((?:19|20)\d{2})(?!\d)")
DMY = re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?[\s-]+(?:of\s+)?{_MON}[\s,-]+((?:19|20)\d{{2}})(?!\d)", re.I)
MDY = re.compile(rf"\b{_MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{{2}})(?!\d)", re.I)
# Dates of work on the repo itself (literature checks, design docs), which can fall on a subject date.
WORK_FILES = re.compile(r"^(?:docs/superpowers/|\.agents/skills/[^/]+/references/|oura_mcp/)")
WORK_LINE = re.compile(r"\b(?:check(?:ed|s)?|verif\w+|architecture doc|full ?text|moved|added|approved|specs?|plans|"
                       r"fetch(?:ed)?)\b|_checked\b|\"claim_source\"", re.I)
NOREPLY = re.compile(r"^(?:\d+\+)?([\w-]+)@users\.noreply\.github\.com$")
TAG_KEYS = ("recreational_drug_tags", "daily_dose_tags", "nasal_spray_tags", "private_terms")
EXAMPLE = "subject.example.json"
LOCKFILE = "uv.lock"          # package upload times and hashes, not subject dates


def _git(*args: str) -> bytes:
    # Without NO_REPLACE a `git replace` ref would show the scan a different object from the one being pushed.
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True,
                          env={**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"}).stdout


def _read(p: Path) -> str:
    raw = p.read_bytes()
    try:
        return raw.decode()
    except UnicodeDecodeError:
        return raw.decode("mac_roman")


def dates_in(text: str) -> set[str]:
    """Every full date in the text, as ISO. A numeric day/month pair is read both ways."""
    found = [(y, m, d) for y, _, m, d in YMD.findall(text)]
    found += [t for a, _, b, y in XXY.findall(text) for t in ((y, a, b), (y, b, a))]
    found += [(y, MONTHS[m.lower()], d) for d, m, y in DMY.findall(text)]
    found += [(y, MONTHS[m.lower()], d) for m, d, y in MDY.findall(text)]
    out = set()
    for y, m, d in found:
        try:
            out.add(date(int(y), int(m), int(d)).isoformat())
        except ValueError:
            pass
    return out


def main_checkout() -> Path:
    """The checkout holding the gitignored files: this one, or the main one when run from a linked worktree."""
    common = Path(_git("rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip())
    return common.parent if common.name == ".git" else ROOT


def local_facts(root: Path | None = None) -> dict | None:
    """Terms and dates to look for, or None when there is no denylist or no subject file to compare against."""
    root = root or main_checkout()
    deny, cfg, clin = root / ".oura/lit_denylist.txt", root / "subject.local.json", root / "sleep_clinical_compilation.json"
    active = root / "SUBJECT_ACTIVE.md"
    terms = [t.strip() for t in _read(deny).splitlines() if t.strip()] if deny.exists() else []
    if not terms or not cfg.exists():
        return None
    c = json.loads(_read(cfg))
    terms += [t for k in TAG_KEYS for t in c.get(k) or []]
    own = set(FULL_DATE.findall(_read(cfg)))
    dates = own.union(*(FULL_DATE.findall(_read(p)) for p in (clin, active) if p.exists()))
    # Letters and digits bound a term, not "_": dr_name must match.
    return dict(terms=[re.compile(rf"(?<![^\W_]){re.escape(unicodedata.normalize('NFC', t))}(?![^\W_])", re.I) for t in terms],
                dates=dates, month_days={d[5:] for d in own})


def scan_text(path: str, text: str, facts: dict, where: str | None = None) -> list[str]:
    """`where` replaces "path:line" in the findings, for text whose own name must not be printed."""
    out = []
    for i, line in enumerate(unicodedata.normalize("NFC", text).splitlines(), 1):
        at = where or f"{path}:{i}"
        if any(t.search(line) for t in facts["terms"]):
            out.append(f"{at}: denylisted name, place, medication or identifier")
        found = dates_in(line)
        if found & facts["dates"] and path != LOCKFILE and not (WORK_FILES.match(path) and WORK_LINE.search(line)):
            out.append(f"{at}: a real subject date")
        if path == EXAMPLE and {d[5:] for d in found} & facts["month_days"]:
            out.append(f"{at}: example date on a real month and day")
    return out


def scan_person(who: str, name: str, email: str, facts: dict) -> list[str]:
    m = NOREPLY.match(email.strip())
    out = [] if m else [f"{who} email is not a GitHub no-reply address"]
    # The words of the public GitHub login may stand in the name; anything else is checked.
    login = {w.lower() for w in m.group(1).split("-")} if m else set()
    rest = " ".join(w for w in name.split() if w.lower() not in login)
    return out + scan_text(who, rest, facts, where=f"{who} name")


def scan_commit(sha: str, facts: dict, seen: dict | None = None) -> list[str]:
    seen = {} if seen is None else seen
    an, ae, cn, ce, message = _git("show", "-s", "--format=%an%x00%ae%x00%cn%x00%ce%x00%B", sha).decode(
        errors="replace").split("\0", 4)
    out = scan_person("author", an, ae, facts) + scan_person("committer", cn, ce, facts)
    out += scan_text("commit message", message, facts)
    for n, row in enumerate(r for r in _git("ls-tree", "-rz", sha).decode(errors="replace").split("\0") if r):
        meta, path = row.split("\t", 1)
        _, kind, blob = meta.split()
        if (path, blob) not in seen:
            found = scan_text(path, path, facts, where=f"file name of tree entry {n + 1}")
            if kind == "blob":
                raw = _git("cat-file", "blob", blob)
                try:
                    text = raw.decode()
                except UnicodeDecodeError:
                    text = None
                if text is None or "\0" in text:
                    found.append(f"{'a file' if found else path}: binary or not UTF-8, so it cannot be scanned")
                else:
                    found += scan_text(path, text, facts, where="a file with a personal name" if found else None)
            seen[path, blob] = found
        out += seen[path, blob]
    return [f"{sha[:7]} {x}" for x in out]


def peel(sha: str, facts: dict) -> tuple[str | None, list[str]]:
    """(commit, findings) behind an object: each tag on the way is scanned; anything but a commit is refused."""
    out: list[str] = []
    while (kind := _git("cat-file", "-t", sha).decode().strip()) == "tag":
        head, _, message = _git("cat-file", "tag", sha).decode(errors="replace").partition("\n\n")
        fields = dict(ln.split(" ", 1) for ln in head.splitlines() if " " in ln)
        m = re.match(r"(.*?)\s*<([^>]*)>", fields.get("tagger", ""))
        found = scan_person("tagger", m.group(1), m.group(2), facts) if m else []
        found += scan_text("tag name", fields.get("tag", ""), facts, where="tag name") + scan_text("tag message", message, facts)
        out += [f"{sha[:7]} {x}" for x in found]
        sha = fields["object"]
    if kind != "commit":
        return None, out + [f"{sha[:7]} points at a {kind}, not a commit, so it cannot be scanned"]
    return sha, out


def pushed(lines: list[str], facts: dict) -> tuple[list[str], list[str]]:
    """(commits a push would send, findings on its refs and tags). The remote's own old tip is trusted."""
    commits: list[str] = []
    out: list[str] = []
    for ln in lines:
        _, local, ref, remote = ln.rsplit(" ", 3)
        if set(local) == {"0"}:                 # deleting a remote branch sends nothing
            continue
        out += scan_text("ref", ref, facts, where="name of a pushed branch or tag")
        tip, found = peel(local, facts)
        out += found
        if tip is None:
            continue
        known = [f"^{remote}"] if set(remote) != {"0"} and \
            subprocess.run(["git", "cat-file", "-e", remote], cwd=ROOT, capture_output=True).returncode == 0 else []
        commits += _git("rev-list", tip, *known).decode().split()
    return list(dict.fromkeys(commits)), out


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    facts = local_facts()
    if facts is None:
        print("personal-data scan: no denylist or subject.local.json here, so nothing can be checked", file=sys.stderr)
        return 2
    if argv == ["--pre-push"]:
        shas, found = pushed(sys.stdin.read().splitlines(), facts)
    else:
        shas, found = [], []
        for a in argv or ["HEAD"]:
            tip, extra = peel(_git("rev-parse", "--verify", a).decode().strip(), facts)
            shas += [tip] if tip else []
            found += extra
    seen: dict = {}
    found += [x for s in shas for x in scan_commit(s, facts, seen)]
    for x in found[:40]:
        print(x)
    if len(found) > 40:
        print(f"... {len(found) - 40} more")
    print(f"personal-data scan: {len(shas)} commit(s), {len(found)} finding(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
