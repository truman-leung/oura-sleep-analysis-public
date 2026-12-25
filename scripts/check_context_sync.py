"""Check that the window and date tables in SUBJECT_ACTIVE.md match the subject config.

    python3 scripts/check_context_sync.py            # stdlib only; exit 1 and list mismatches if out of sync
    python3 scripts/check_context_sync.py --example  # the tracked fictional pair instead of the local one

SUBJECT_ACTIVE.md holds two tables whose first cell is a backticked config key:
    | `baseline` | 2020-01-01 | 2020-02-01 | ... |      (window: start, end)
    | `trial_start` | 2020-03-01 |                                (date)
Every `windows` and `dates` key in the config must appear with the same dates, and every key in the
tables must exist in the config.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from subject import EXAMPLE, ROOT, load  # noqa: E402

ACTIVE = ROOT / "SUBJECT_ACTIVE.md"
ACTIVE_EXAMPLE = ROOT / "SUBJECT_ACTIVE.example.md"
DATE = r"(\d{4}-\d{2}-\d{2})"
ROW = re.compile(rf"^\|\s*`([A-Za-z0-9_]+)`\s*\|\s*{DATE}\s*\|(?:\s*{DATE}\s*\|)?")


def parse(md: str) -> tuple[dict, dict]:
    windows, dates = {}, {}
    for line in md.splitlines():
        m = ROW.match(line.strip())
        if not m:
            continue
        key, a, b = m.groups()
        if b:
            windows[key] = [a, b]
        else:
            dates[key] = a
    return windows, dates


def check(cfg: dict, md: str) -> list[str]:
    """Mismatches between the config's windows/dates and the markdown tables (empty = in sync)."""
    windows, dates = parse(md)
    problems = []
    for kind, want, got in (("window", cfg.get("windows", {}), windows), ("date", cfg.get("dates", {}), dates)):
        for k, v in want.items():
            if k not in got:
                problems.append(f"{kind} `{k}` missing from SUBJECT_ACTIVE.md")
            elif list(got[k]) != list(v) if kind == "window" else got[k] != v:
                problems.append(f"{kind} `{k}`: SUBJECT_ACTIVE.md {got[k]} != config {v}")
        for k in got.keys() - want.keys():
            problems.append(f"{kind} `{k}` in SUBJECT_ACTIVE.md but not in config")
    return problems


def status(cfg: dict | None = None, path: Path = ACTIVE) -> dict:
    if not path.exists():
        return dict(ok=False, problems=[f"{path.name} not found"])
    p = check(cfg or load(), path.read_text())
    return dict(ok=not p, problems=p)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv not in ([], ["--example"]):
        print(f"usage: check_context_sync.py [--example] (got {argv})", file=sys.stderr)
        return 2
    s = status(load(EXAMPLE), ACTIVE_EXAMPLE) if argv else status()
    print("context sync: OK" if s["ok"] else "context sync: OUT OF SYNC\n  " + "\n  ".join(s["problems"]))
    return 0 if s["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
