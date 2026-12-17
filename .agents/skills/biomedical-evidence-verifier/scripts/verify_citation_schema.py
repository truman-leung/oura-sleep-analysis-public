"""Guardian gate: check a draft's citations, numbers, structure and framing (local, read-only).

    python3 .agents/skills/biomedical-evidence-verifier/scripts/verify_citation_schema.py \
        --draft draft.md [--evidence bundle.json ...] [--contract clinical|agents] [--red-flag]

Citation tokens (square brackets, several per bracket separated by ';'):
  [PMID:123] [DOI:10.x/y] [NCT01234567]   must be in a session evidence bundle (--evidence, records
                                          with citation_id + verified_via) or in the curated registry
                                          with a verified metadata_status
  [REF:key]                               curated registry entry (references/evidence_registry.json)
  [DATA:script_name]                      a figure computed from the user's own data by that script
  [DOC:doc_id]                            a documented clinical fact from sleep_clinical_compilation.json
                                          (doc_id must exist there; cite the date in the sentence)
Grading tags: [GRADE:High|Moderate|Low|Very low]  [CEBM:1-5]

Exit 0 = pass (warnings allowed), 1 = hard failures. Output is JSON.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REGISTRY = HERE.parent / "references" / "evidence_registry.json"
COMPILATION = HERE.parents[3] / "sleep_clinical_compilation.json"


def compilation_doc_ids(path: Path = COMPILATION) -> set[str]:
    if not path.exists():
        return set()
    raw = path.read_bytes()
    try:
        txt = raw.decode("utf-8")
    except UnicodeDecodeError:
        txt = raw.decode("mac_roman")
    return {d["doc_id"] for d in json.loads(txt).get("documents", [])}

TOKEN = re.compile(r"\[((?:PMID|DOI|NCT|REF|DATA|DOC)[^\]]*)\]")
GRADE = re.compile(r"\[GRADE:\s*(High|Moderate|Low|Very low)\]", re.I)
NUMERIC = re.compile(
    r"(\d+(?:\.\d+)?\s*(?:%|ms\b|bpm\b|/h\b|events/h|cmH2O|L/min|mmHg|ng/mL|min\b|s\b|°C))"
    r"|(\b(?:OR|HR|RR|AUC|CCC|ICC|κ|kappa|MD|MAPE)\s*[=:]?\s*[-+]?\d)"
    r"|(\bp\s*[<=>]\s*0?\.\d)|(95%\s*CI)", re.I)
DIRECTIVE = [
    (re.compile(r"\b(increase|decrease|raise|lower|change|turn (on|off)|set)\s+(your\s+)?(pressure|EPR|min(imum)? pressure|max(imum)? pressure|ramp|backup rate|dose)\b", re.I),
     "therapy directive: frame as a question for the clinician"),
    (re.compile(r"\b(stop|start|discontinue|double|halve)\s+(taking\s+)?(your\s+)?(medication|meds|antidepressant|antihistamine|nasal spray|steroid|melatonin|\w+ine|\w+one)\b", re.I),
     "medication directive"),
    (re.compile(r"\byou (have|are suffering from|definitely have)\s+(OSA|UARS|CSA|insomnia|RLS|RBD|narcolepsy|heart failure|sleep apnea)\b", re.I),
     "diagnostic statement"),
    (re.compile(r"\b(rules? out|confirms?)\s+(OSA|UARS|CSA|sleep apnea|heart failure)\b", re.I),
     "diagnostic certainty from device data"),
]
CONTRACTS = {
    "clinical": ["Urgent Safety", "Data Integrity", "Clinical Synthesis", "Evidence Gaps", "Clinician Discussion"],
    "agents": ["Data Audit", "Key Findings", "Confounder", "Trial Status"],
}
RED_FLAG_HINTS = re.compile(r"cheyne|CSR cycle|cycle length|drows\w* driving|nodd\w* off|SpO2\s*<\s*(88|90)|"
                            r"dream enactment|syncope|chest pain|heart failure", re.I)


def load_registry(path: Path = REGISTRY) -> dict:
    if not path.exists():
        return {}
    return {e["key"]: e for e in json.loads(path.read_text())}


def norm_id(cid: str) -> str:
    """Canonical lookup key: lowercase; NCT written with or without a colon ('NCT:0123', 'NCT0123')."""
    s = str(cid or "").strip().lower()
    m = re.fullmatch(r"nct\s*:?\s*(\d+)", s)
    return f"nct{m.group(1)}" if m else s


def registry_ids(reg: dict) -> dict[str, dict]:
    out = {}
    for e in reg.values():
        for k, prefix in (("pmid", "PMID:"), ("doi", "DOI:"), ("nct", "NCT")):
            if e.get(k):
                val = str(e[k])
                if k == "nct":
                    val = re.sub(r"(?i)^nct\s*:?", "", val)
                out[norm_id(prefix + val)] = e
    return out


BLOCK_FLAGS = {"RETRACTED", "RETRACTION_NOTICE"}


def unusable(rec: dict) -> list[str] | None:
    """Flags that disqualify a record (top level or registry `retrieved`), or None if usable."""
    sub = rec.get("retrieved") if isinstance(rec.get("retrieved"), dict) else {}
    flags = set(rec.get("flags") or []) | set(sub.get("flags") or [])
    if rec.get("usable_as_evidence") is False or sub.get("usable_as_evidence") is False or flags & BLOCK_FLAGS:
        return sorted(flags) or ["usable_as_evidence=false"]
    return None


def split_tokens(inner: str) -> list[str]:
    return [t.strip() for t in inner.split(";") if t.strip()]


def sections(md: str) -> list[tuple[str, str]]:
    parts = re.split(r"^##\s+(.+)$", md, flags=re.M)
    return [(parts[i].strip(), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]


def sentences(text: str) -> list[str]:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"^#{1,6}\s.*$", "\n", text, flags=re.M)   # headings are not claims
    chunks = re.split(r"(?<=[.!?])\s+(?=[A-Z(*\[])|\n\s*[-*]\s+|\n{2,}|\n(?=\|)", text)
    return [c.strip() for c in chunks if c.strip()]


def audit(md: str, evidence: list[dict], contract: str = "clinical", red_flag: bool = False,
          registry: dict | None = None, doc_ids: set[str] | None = None) -> dict:
    registry = load_registry() if registry is None else registry
    doc_ids = compilation_doc_ids() if doc_ids is None else doc_ids
    ev = {norm_id(r.get("citation_id", "")): r for r in evidence}
    reg_ids = registry_ids(registry)
    errors, warnings = [], []

    # Gate 1: every citation token resolves
    for m in TOKEN.finditer(md):
        for tok in split_tokens(m.group(1)):
            kind, _, val = tok.partition(":")
            kind = kind.upper()
            key = tok.lower() if kind != "NCT" else tok.lower()
            if kind == "REF":
                e = registry.get(val.strip())
                if not e:
                    errors.append(f"unknown registry key: [{tok}]")
                elif unusable(e):
                    errors.append(f"[{tok}] is retracted or flagged not usable as evidence ({', '.join(unusable(e))})")
                elif not str(e.get("metadata_status", "")).startswith("verified"):
                    errors.append(f"[{tok}] is in the registry but its metadata is unverified")
            elif kind == "DOC":
                if val.strip() not in doc_ids:
                    errors.append(f"[{tok}] is not a doc_id in sleep_clinical_compilation.json")
            elif kind == "DATA":
                if not val.strip():
                    errors.append("empty [DATA:] token: name the script that computed the figure")
            else:
                key = norm_id(tok)
                rec = ev.get(key) or reg_ids.get(key)
                if rec is None:
                    errors.append(f"[{tok}] not in the session evidence bundle or registry (memory-only citation)")
                elif rec.get("found") is False or rec.get("verdict") in ("not_found", "mismatch"):
                    errors.append(f"[{tok}] failed verification ({rec.get('verdict') or 'not found'})")
                elif unusable(rec):
                    errors.append(f"[{tok}] is retracted or flagged not usable as evidence ({', '.join(unusable(rec))})")
                elif not (rec.get("verified_via") or str(rec.get("metadata_status", "")).startswith("verified")):
                    errors.append(f"[{tok}] has no verified_via provenance")

    # numbers need a citation in the same sentence
    for s in sentences(md):
        if s.startswith("|---") or re.fullmatch(r"[|\s:-]+", s):
            continue
        if NUMERIC.search(s) and not TOKEN.search(s):
            errors.append(f"uncited numeric assertion: {s[:140]}")

    # Gate 4: structure
    heads = [h for h, _ in sections(md)]
    want = CONTRACTS[contract]
    pos = []
    for w in want:
        idx = next((i for i, h in enumerate(heads) if w.lower() in h.lower()), None)
        if idx is None:
            if contract == "clinical" and w == "Urgent Safety" and not red_flag:
                continue
            errors.append(f"missing section: {w}")
        else:
            pos.append(idx)
    if pos != sorted(pos):
        errors.append(f"sections out of order (expected {want})")
    if red_flag and (not heads or "urgent" not in heads[0].lower()):
        errors.append("red flag triggered but 'Urgent Safety' is not the first section")
    if not red_flag and RED_FLAG_HINTS.search(md) and not any("urgent" in h.lower() for h in heads):
        warnings.append("draft mentions red-flag terms but has no Urgent Safety section: confirm none triggered")

    # Gate 2: GRADE tags on externally cited claims in the synthesis section
    for h, body in sections(md):
        if contract == "clinical" and "synthesis" in h.lower():
            for s in sentences(body):
                ext = [t for m in TOKEN.finditer(s) for t in split_tokens(m.group(1))
                       if not t.upper().startswith(("DATA", "DOC"))]
                if ext and not GRADE.search(s):
                    errors.append(f"externally cited claim without [GRADE:...]: {s[:120]}")

    # framing
    for rx, why in DIRECTIVE:
        for m in rx.finditer(md):
            errors.append(f"{why}: '{m.group(0)}'")
    return {"pass": not errors, "errors": errors, "warnings": warnings,
            "n_citation_tokens": sum(len(split_tokens(m.group(1))) for m in TOKEN.finditer(md))}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--draft", type=Path, required=True)
    ap.add_argument("--evidence", type=Path, nargs="*", default=[])
    ap.add_argument("--contract", choices=list(CONTRACTS), default="clinical")
    ap.add_argument("--red-flag", action="store_true")
    a = ap.parse_args(argv)
    evidence: list[dict] = []
    for p in a.evidence:
        body = json.loads(p.read_text())
        evidence += body.get("records", body) if isinstance(body, dict) else body
    res = audit(a.draft.read_text(), evidence, a.contract, a.red_flag)
    print(json.dumps(res, indent=1))
    return 0 if res["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
