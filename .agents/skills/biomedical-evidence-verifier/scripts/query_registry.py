#!/usr/bin/env python3
"""Look up entries in references/evidence_registry.json without reading the whole file (stdlib, offline).

    python3 query_registry.py --list                       # key, year, metadata_status, claim_status
    python3 query_registry.py --key dial2025,khan2025      # compact view of exact keys
    python3 query_registry.py --key dial2025 --json        # full JSON for exact keys
    python3 query_registry.py --search "ring"              # case-insensitive in key, title, citation, claims
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REGISTRY = Path(__file__).resolve().parent.parent / "references" / "evidence_registry.json"


def load(path: Path = REGISTRY) -> list[dict]:
    data = json.loads(Path(path).read_text())
    return data["entries"] if isinstance(data, dict) else data


def by_keys(entries: list[dict], keys: str) -> tuple[list[dict], list[str]]:
    want = [k.strip() for k in keys.split(",") if k.strip()]
    idx = {e.get("key"): e for e in entries}
    return [idx[k] for k in want if k in idx], [k for k in want if k not in idx]


def search(entries: list[dict], term: str) -> list[dict]:
    t = term.lower()
    def hay(e):
        return " ".join([str(e.get("key", "")), str(e.get("title", "")), str(e.get("citation", "")),
                         " ".join(map(str, e.get("claims") or []))]).lower()
    return [e for e in entries if t in hay(e)]


def ident(e: dict) -> str:
    for k in ("pmid", "pmcid", "doi", "nct"):
        if e.get(k):
            return f"{k.upper()}:{e[k]}"
    r = e.get("retrieved") or {}
    return f"PMID:{r['pmid']}" if r.get("pmid") else (f"DOI:{r['doi']}" if r.get("doi") else "-")


def row(e: dict) -> str:
    year = e.get("year") or (e.get("retrieved") or {}).get("year") or "-"
    return f"{e.get('key', '?'):<24} {str(year):<5} {e.get('metadata_status', '-'):<24} {e.get('claim_status', '-')}"


def compact(e: dict) -> str:
    lines = [row(e), f"  {ident(e)}  {e.get('title') or e.get('citation', '')}"]
    lines += [f"  claim: {c}" for c in e.get("claims") or []]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--key", help="exact key(s), comma-separated")
    g.add_argument("--search", help="case-insensitive term")
    g.add_argument("--list", action="store_true")
    ap.add_argument("--json", action="store_true", help="full JSON output")
    ap.add_argument("--registry", type=Path, default=REGISTRY)
    a = ap.parse_args(argv)
    entries = load(a.registry)
    missing: list[str] = []
    if a.list:
        hits = entries
    elif a.key:
        hits, missing = by_keys(entries, a.key)
    else:
        hits = search(entries, a.search)
    if a.json:
        print(json.dumps(hits, indent=2, ensure_ascii=False))
    elif a.list:
        print("\n".join(row(e) for e in hits))
    else:
        print("\n".join(compact(e) for e in hits) or "no match")
    for k in missing:
        print(f"not in registry: {k}", file=sys.stderr)
    return 1 if missing or not hits else 0


if __name__ == "__main__":
    sys.exit(main())
