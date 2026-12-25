"""Guardian gate: check a draft's citations, numbers, structure and framing (local, read-only).

    python3 .agents/skills/biomedical-evidence-verifier/scripts/verify_citation_schema.py \
        --draft draft.md [--evidence bundle.json ...] [--contract clinical|agents] [--red-flag]

Citation tokens (square brackets, several per bracket separated by ';'):
  [PMID:123] [DOI:10.x/y] [NCT01234567]   must be in a session evidence bundle (--evidence, records
                                          with citation_id, verified_via and rtv_verdict "Supported") or
                                          in the curated registry with a verified metadata_status
  [REF:key]                               curated registry entry (references/evidence_registry.json)
  [DATA:script_name]                      a figure computed from the user's own data by that script, which
                                          must exist in scripts/ or a skill's scripts/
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
ROOT = HERE.parents[3]
COMPILATION = ROOT / "sleep_clinical_compilation.json"


def compilation_doc_ids(path: Path = COMPILATION) -> set[str]:
    if not path.exists():
        return set()
    raw = path.read_bytes()
    try:
        txt = raw.decode("utf-8")
    except UnicodeDecodeError:
        txt = raw.decode("mac_roman")
    return {d["doc_id"] for d in json.loads(txt).get("documents", [])}


def script_names() -> set[str]:
    return {p.name for d in (ROOT / "scripts", *(HERE.parents[1].glob("*/scripts"))) for p in d.glob("*.py")}


def bad_scripts(val: str, known: set[str]) -> list[str]:
    """Words in a [DATA:...] value that name no script. Optional: a folder, the .py ending, a `.function` after it,
    and trailing arguments ("--since x", "n=4", "(...)")."""
    val = re.split(r"\s--|\(|[\s,]n\s*=", val.replace("`", ""))[0]
    names = [w.rsplit("/", 1)[-1] for w in re.split(r"[\s,+&]+|\band\b", val) if w]
    return [n for n in names if n.split(".", 1)[0] + ".py" not in known] if names else [val.strip() or "(no script)"]


BRACKET = re.compile(r"\[([^\[\]]*)\]")
# Upper-case tokens in any form, plus lower- or mixed-case ones written with a colon or an NCT number.
CITE = re.compile(r"(?:PMID|DOI|NCT|REF|DATA|DOC)|(?i:(?:PMID|DOI)\s*:|NCT\s*:?\s*\d|(?:REF|DATA|DOC):\S+$)")
# An identifier written anywhere else (prose, links, nested brackets) has to resolve as well.
BARE_ID = re.compile(r"\bPMID\W{0,3}(?P<pmid>\d+)|pubmed\.ncbi\.nlm\.nih\.gov/(?P<url>\d+)|\b(?P<pmc>PMC\d+)"
                     r"|\bNCT\W{0,3}(?P<nct>\d{8})\b|\b(?P<doi>10\.\d{4,9}(?:\.\d+)*/[^\s\]>\"'`|]+)", re.I)
RATING = re.compile(r"GRADE\s*:\s*(?:High|Moderate|Low|Very low)|CEBM\s*:\s*[1-5]", re.I)
# A certainty tag, in its own bracket or sharing one with citations.
GRADE = re.compile(r"\[(?:[^\[\]]*;)?\s*GRADE\s*:\s*(High|Moderate|Low|Very low)\s*(?:;[^\[\]]*)?\]", re.I)
_UNIT_WORDS = (r"per ?cent|milliseconds?|msecs?|seconds?|secs?|minutes?|mins?|hours?|hrs?|beats (?:per|a) minute"
               r"|(?:events|arousals) per hour")
_TENS = r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
_WORD_NUMBER = (r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen"
                r"|eighteen|nineteen|hundred|" + _TENS)
# Words that may stand between a metric and its value ("AHI fell to 14", "ISI score of 11", "SpO2 nadir 88").
_LINK = (r"(?:[\s(]{0,2}\b(?:score|index|nadir|mean|median|average|value|of|was|were|is|to|from|by|about|around|near|under|over"
         r"|below|above|fell|rose|dropped|went|averaged|reached)\b){0,3}[\s(]{0,2}[=:<>≤≥≈~]?\s?[-+−]?\.?\d")
# Matched on text with single spaces. "OR" only counts in capitals: "3 or 5" is ordinary text.
NUMERIC = re.compile(
    r"((?<!\d)(?!(?:19\d0|20[1-9]0)s\b)(?!(?:(?<=the )|(?<=early )|(?<=late )|(?<=mid-))(?:18|20)\d0s\b)\d+(?:\.\d+)?[\s-]?"
    r"(?:%|ms\b|bpm\b|/h\b|events/h|cm ?H2O|L/min|mmHg|ng/mL|s\b|°C|mm\b|h\b|mg\b|SDs?\b|kcal\b|(?:" + _UNIT_WORDS + r")\b))"
    r"|(\b(?:(?:" + _TENS + r")[\s-])?(?:" + _WORD_NUMBER + r")[\s-](?:" + _UNIT_WORDS + r")\b)"
    r"|(\b(?:AHI|RDI|ODI|ESS|ISI|SpO2)\b" + _LINK + r")"
    r"|((?:\b(?:[znrdgt]|rho|tau)|\bR[²2]|[ρβτκ]|χ[²2])\s?[=<>≤≥≈~]\s?[-+−]?\.?\d)"
    r"|((?:(?-i:\ba?OR)|\b(?:a?HR|RR|AUC|CCC|ICC|kappa|MD|MAPE|(?:odds|hazard|risk|rate|likelihood) ratio|cohen['’]?s d)|κ)\b"
    + _LINK + r")"
    r"|(\bp(?:[\s-]?values?)?\s?(?:[<=>≤≥]|of|was|is)\s?(?:0?\.\d|\d(?:\.\d+)?e-?\d))|(95% ?CI)", re.I)
# Ordinary words with a drug-like ending ("start baseline", "stop machine").
NOT_DRUGS = (r"(?!(?:(?:base|time|guide|dead|out|pipe|head|on|off|dec|air)?l|rout|mach|f|n|m|sp|eng|comb|def|exam|determ|borderl|ur)ine\b"
             r"|(?:ph|z|al|some|any|every|n|b|t|st|dr|milest|g|d|pr)?one\b)")
DIRECTIVE = [
    (re.compile(r"\b(increase|decrease|raise|lower|change|turn (on|off)|set)\s+(your\s+)?(pressure|EPR|min(imum)? pressure|max(imum)? pressure|ramp|backup rate|dose)\b", re.I),
     "therapy directive: frame as a question for the clinician"),
    (re.compile(r"\b(stop|start|discontinue|double|halve)\s+(taking\s+)?(your\s+)?(medication|meds|antidepressant|antihistamine|nasal spray|steroid|melatonin|" + NOT_DRUGS + r"\w+(?:ine|one))\b", re.I),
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
    s = re.sub(r"^(pmid|doi)\s*:\s*", r"\1:", str(cid or "").strip().lower())
    s = re.sub(r"^doi:(?:https?://)?(?:dx\.|www\.)?doi\.org/", "doi:", s)
    m = re.fullmatch(r"nct\s*:?\s*(\d+)", s)
    return f"nct{m.group(1)}" if m else s


def registry_ids(reg: dict) -> dict[str, dict]:
    out = {}
    for e in reg.values():
        for k, prefix in (("pmid", "PMID:"), ("doi", "DOI:"), ("nct", "NCT"), ("pmcid", "")):
            if e.get(k):
                val = str(e[k])
                if k == "nct":
                    val = re.sub(r"(?i)^nct\s*:?", "", val)
                out[norm_id(prefix + val)] = e
    return out


BLOCK_FLAGS = {"RETRACTED", "RETRACTION_NOTICE"}
RETRACTING = {"retraction", "partial_retraction", "withdrawal", "removal"}   # Crossref update types
# Words that tell the reader a registry claim has not been read in the paper (or a GRADE of Low / Very low).
CAVEAT = re.compile(r"\b(?:unverified|unchecked|not (?:yet )?(?:been )?(?:checked|verified)|indirect(?:ness)?)\b"
                    r"|\[(?:[^\[\]]*;)?\s*GRADE\s*:\s*(?:Very )?Low\s*(?:;[^\[\]]*)?\]", re.I)


def unusable(rec: dict) -> list[str] | None:
    """Flags that disqualify a record (top level or registry `retrieved`), or None if usable."""
    sub = rec.get("retrieved") if isinstance(rec.get("retrieved"), dict) else {}
    flags = {str(f).upper().replace(" ", "_") for f in [*(rec.get("flags") or []), *(sub.get("flags") or [])]}
    pub = {str(t).lower() for r in (rec, sub) for k in ("pub_types", "publication_types") for t in r.get(k) or []}
    flags |= {flag for t, flag in (("retracted publication", "RETRACTED"), ("retraction of publication", "RETRACTION_NOTICE"))
              if t in pub}
    for meta in (rec, sub, rec.get("crossref") or {}):
        types = {str(t).lower() for k in ("update_to", "updated_by") for t in meta.get(k) or []}
        flags |= {"RETRACTED"} if types & RETRACTING else set()
    if rec.get("usable_as_evidence") is False or sub.get("usable_as_evidence") is False or flags & BLOCK_FLAGS:
        return sorted(flags) or ["usable_as_evidence=false"]
    return None


def claim_state(rec: dict) -> str:
    """'supported', 'contradicted' or 'unchecked' from a registry entry's claim_status (its first clause)."""
    head = str(rec.get("claim_status") or "").lower().split(";")[0]
    if "contradicted" in head:
        return "contradicted"
    return "supported" if head.startswith("supported") else "unchecked"


def bare_ids(text: str) -> list[str]:
    """Identifiers outside citation brackets, as tokens."""
    text = BRACKET.sub(lambda m: " " if cite_tokens(m.group(0))[0] else m.group(0), text)
    out = []
    for m in BARE_ID.finditer(text):
        g = m.groupdict()
        pmid = g["pmid"] or g["url"]
        doi = (g["doi"] or "").rstrip(".,;:*_")
        doi = doi[:-1] if doi.endswith(")") and doi.count("(") < doi.count(")") else doi
        out.append(f"PMID:{pmid}" if pmid else g["pmc"] or (f"NCT{g['nct']}" if g["nct"] else f"DOI:{doi}"))
    return list(dict.fromkeys(out))


def cite_tokens(text: str) -> tuple[list[str], list[str]]:
    """(citation tokens, unrecognized parts) of every bracket that holds a citation, wherever it sits in the bracket."""
    toks, odd = [], []
    for m in BRACKET.finditer(text):
        # A ";" inside an old SICI DOI ("...3.0.CO;2-J") does not separate tokens.
        parts = [t.strip() for t in re.split(r";(?!\d-[\dA-Z]\s*(?:;|$))", m.group(1)) if t.strip()]
        cites = [t for t in parts if CITE.match(t)]
        toks += cites
        if cites:
            odd += [t for t in parts if t not in cites and not RATING.fullmatch(t)]
        else:   # a citation written after other words in the same part ("see REF:x"); bare_ids covers PMID, DOI, NCT
            odd += [t for t in parts if re.search(r"\b(?:REF|DATA|DOC):", t)]
    return toks, odd


def sections(md: str) -> list[tuple[str, str]]:
    parts = re.split(r"^##\s+(.+)$", md, flags=re.M)
    return [(parts[i].strip(), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]


# A sentence may start with a number ("... fell. 12 min of it ..."), but not after an abbreviation ("vs. 12").
# "No." only counts capitalized: a lower-case "no." ends a sentence.
ABBREV = "".join(rf"(?<!\b{a})" for a in (r"(?i:vs\.)", r"(?i:e\.g\.)", r"(?i:i\.e\.)", r"(?i:al\.)", r"(?i:approx\.)",
                                         r"(?i:ca\.)", r"(?i:cf\.)", r"(?i:fig\.)", r"No\.", r"(?i:dr\.)",
                                         *(rf"{x}\." for x in ("Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug", "Sep", "Sept",
                                                               "Oct", "Nov", "Dec", "Tab", "Sec")),
                                         *(rf"(?i:{x}\.)" for x in ("eq", "ref", "refs", "pp", "max", "avg", "est", "incl",
                                                                    "excl", "adj", "corr", r"a\.m", r"p\.m"))))
DIGIT_LED = ABBREV + r"(?<=[^\d\s][.!?])\s+(?=[-+−]?\d)"
# ... or with a statistic ("p < 0.01", "z = -1.8", "ln(RMSSD) fell") or a quotation mark.
SYMBOL_LED = ABBREV + r"""(?<=[.!?])\s+(?=[a-zβκρ]\w{0,3}\s*[<=>≤≥]|ln\s*\(|ln\s+[A-Z]|a[OH]R\b|["'“‘«])"""


# Whatever follows a citation that closes its sentence is a new claim, however it starts ("[DATA:x]. wake rose 12 min").
AFTER_CITE = r"(?:(?<=\]\.)|(?<=\]\)\.))\s+"
MARK_LED = ABBREV + r"(?<=[.!?])\s+(?=[~<>≤≥≈±Δ`_])"
AFTER_CLOSER = r"(?<=[.!?][)\"'”’*_`])\s+(?=[A-Z(*\[\d~<>≤≥≈±Δ`_])|(?<=[.!?]\*\*)\s+"


def sentences(text: str) -> list[str]:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\n[ \t]*\n\s*", "\n\n", re.sub(r"[^\S\n]+", " ", text))   # long blank runs are slow to split
    text = re.sub(r"^#{1,6}\s.*$", "\n", text, flags=re.M)   # headings are not claims
    chunks = re.split(r"(?<=[.!?])\s+(?=[A-Z(*\[])|" + DIGIT_LED + "|" + SYMBOL_LED + "|" + AFTER_CITE + "|" + MARK_LED + "|" + AFTER_CLOSER + r"|\n\s*(?:[-*+]|\d+[.)])\s+|\n{2,}|\n(?=\|)", text)
    return [c.strip() for c in chunks if c.strip()]


def audit(md: str, evidence: list[dict], contract: str = "clinical", red_flag: bool = False,
          registry: dict | None = None, doc_ids: set[str] | None = None) -> dict:
    registry = load_registry() if registry is None else registry
    doc_ids = compilation_doc_ids() if doc_ids is None else doc_ids
    ev: dict[str, dict] = {}
    for r in evidence:   # under every identifier the record carries; an unusable record is never replaced
        ids = [r.get("citation_id"), r.get("pmcid"), *(f"{k}:{r[k]}" for k in ("pmid", "doi") if r.get(k))]
        for key in {norm_id(i) for i in ids if i}:
            if not (key in ev and unusable(ev[key])):
                ev[key] = r
    reg_ids = registry_ids(registry)
    known_scripts = script_names()
    errors, warnings = [], []

    def lookup(tok: str) -> tuple[dict | None, bool]:
        """(record, is it a registry entry) for an external token."""
        kind, _, val = tok.partition(":")
        if kind.strip().upper() == "REF":
            return registry.get(val.strip()), True
        key = norm_id(tok)
        if key in reg_ids and unusable(reg_ids[key]):   # a session record cannot clear a known retraction
            return reg_ids[key], True
        return (ev[key], False) if key in ev else (reg_ids.get(key), True)

    # Gate 1: every citation token resolves
    cited, odd = cite_tokens(md)
    errors += [f"unrecognized text in a citation bracket: [{t}]" for t in odd]
    for tok in [*cited, *bare_ids(md)]:
        kind, _, val = tok.partition(":")
        kind = kind.strip().upper()
        if kind == "REF":
            e = registry.get(val.strip())
            if not e:
                errors.append(f"unknown registry key: [{tok}]")
            elif unusable(e):
                errors.append(f"[{tok}] is retracted or flagged not usable as evidence ({', '.join(unusable(e))})")
            elif not str(e.get("metadata_status", "")).startswith("verified"):
                errors.append(f"[{tok}] is in the registry but its metadata is unverified")
            elif claim_state(e) == "contradicted":
                errors.append(f"[{tok}] registry claim is contradicted by the paper ({e['claim_status'][:80]})")
        elif kind == "DOC":
            if val.strip() not in doc_ids:
                errors.append(f"[{tok}] is not a doc_id in sleep_clinical_compilation.json")
        elif kind == "DATA":
            if not val.strip():
                errors.append("empty [DATA:] token: name the script that computed the figure")
            elif bad := bad_scripts(val, known_scripts):
                errors.append(f"[{tok}] names no script in this repo: {', '.join(bad)}")
        else:
            rec, from_registry = lookup(tok)
            if rec is None:
                errors.append(f"[{tok}] not in the session evidence bundle or registry (memory-only citation)")
            elif rec.get("found") is False or rec.get("verdict") in ("not_found", "mismatch"):
                errors.append(f"[{tok}] failed verification ({rec.get('verdict') or 'not found'})")
            elif unusable(rec):
                errors.append(f"[{tok}] is retracted or flagged not usable as evidence ({', '.join(unusable(rec))})")
            elif not (rec.get("verified_via") or str(rec.get("metadata_status", "")).startswith("verified")):
                errors.append(f"[{tok}] has no verified_via provenance")
            elif not from_registry and rec.get("rtv_verdict") != "Supported":
                errors.append(f"[{tok}] rtv_verdict is {rec.get('rtv_verdict') or 'missing'}, not Supported")
            elif from_registry and claim_state(rec) == "contradicted":
                errors.append(f"[{tok}] registry claim is contradicted by the paper ({rec['claim_status'][:80]})")

    # numbers need a citation in the same sentence
    for s in sentences(md):
        if s.startswith("|---") or re.fullmatch(r"[|\s:-]+", s):
            continue
        toks = cite_tokens(s)[0]
        numeric = NUMERIC.search(re.sub(r"\s+", " ", BRACKET.sub(lambda m: " " if cite_tokens(m.group(0))[0] else m.group(0), s)))
        if numeric and not toks:
            errors.append(f"uncited numeric assertion: {s[:140]}")
        ext = [t for t in toks if not t.upper().startswith(("DATA", "DOC"))]
        # A registry entry nobody has read against the paper: caveat it, and quote no number from it.
        for t in ext:
            rec, from_registry = lookup(t)
            if not rec or not from_registry or claim_state(rec) != "unchecked":
                continue
            if numeric:   # also beside [DATA:]/[DOC:]: the reader cannot tell whose number it is
                errors.append(f"number in the same sentence as [{t}], whose claim is not checked against the paper "
                              f"(put your own figures in a separate sentence): {s[:120]}")
            elif not CAVEAT.search(s):
                errors.append(f"[{t}] claim is not checked against the paper: verify it, or say so "
                              f"(e.g. [GRADE:Low]): {s[:120]}")
        # Gate 2: GRADE tags on every externally cited claim, whichever section it sits in
        if contract == "clinical" and ext and not GRADE.search(s):
            errors.append(f"externally cited claim without [GRADE:...]: {s[:120]}")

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

    # framing
    for rx, why in DIRECTIVE:
        for m in rx.finditer(md):
            errors.append(f"{why}: '{m.group(0)}'")
    return {"pass": not errors, "errors": errors, "warnings": warnings,
            "n_citation_tokens": len(cited)}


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
        evidence += (body.get("records", [body]) if isinstance(body, dict) else body) or []
    res = audit(a.draft.read_text(), evidence, a.contract, a.red_flag)
    print(json.dumps(res, indent=1))
    return 0 if res["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
