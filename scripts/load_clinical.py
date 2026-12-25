"""Load the structured clinical document compilation (PSGs, consult, PAP report, DISE).

    from load_clinical import load, doc, doc_ids, pap_daily, flags, meds
    uv run python scripts/load_clinical.py [--write-denylist]

The file holds identifiers (name, DOB) and stays local: never pass its contents to the
literature skill or any network call. It is decoded as UTF-8, falling back to Mac Roman
(the compiled file uses Mac Roman bytes for dashes). The file itself is never modified.

--write-denylist writes .oura/lit_denylist.txt (0600): the patient's name parts, birth date and file
numbers, clinician and technician names, and facility names, which biomedical-evidence-verifier's guard refuses to send.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "sleep_clinical_compilation.json"
DENYLIST = ROOT / ".oura" / "lit_denylist.txt"


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("mac_roman")


def load(path: str | Path = PATH) -> dict:
    """A fresh copy on every call, so a caller that edits it cannot change what the next one reads."""
    return json.loads(_decode(Path(path).read_bytes()))


def doc_ids(path: str | Path = PATH) -> list[str]:
    return [d["doc_id"] for d in load(path)["documents"]]


def doc(doc_id: str, path: str | Path = PATH) -> dict:
    for d in load(path)["documents"]:
        if d["doc_id"] == doc_id:
            return d
    raise KeyError(doc_id)


def pap_daily(path: str | Path = PATH) -> pd.DataFrame:
    """ResMed report daily series (report dates are CPAP dates: evening start).
    Uses the first document whose id starts with 'pap_' and that has a daily series."""
    pap = next((d for d in load(path)["documents"]
                if d["doc_id"].startswith("pap_") and "daily_chart_series" in d), None)
    if pap is None:
        raise ValueError(f"no document in {Path(path).name} has an id starting 'pap_' and a daily_chart_series")
    days = pd.DataFrame(pap["daily_chart_series"]["days"])
    days["date"] = pd.to_datetime(days["date"])
    days["oura_wake_date"] = days["date"] + pd.Timedelta(days=1)
    return days


def flags(path: str | Path = PATH) -> pd.DataFrame:
    return pd.DataFrame(load(path)["cross_document_flags"])


def meds(path: str | Path = PATH) -> pd.DataFrame:
    return pd.DataFrame(load(path)["patient_profile"]["medications_timeline"])


PERSON_KEYS = ("interpreting_physician", "referring_physician", "surgeon", "consultant", "recording_tech",
               "scoring_tech", "addressee", "cc")
PLACE_KEYS = ("facility", "dme_provider")
CREDENTIALS = {"md", "msc", "phd", "do", "rn", "rpsgt", "rrt", "frcpc", "frcsc", "frcs", "facs", "bsc", "mbbs", "dds",
               "dmd", "mph", "crt", "jr", "sr",
               "ii", "iii", "iv", "bscn", "np", "pa", "ccfp"}
# Words in facility and company names that also appear in literature queries: denying them would block real searches.
GENERIC = {"inc", "ltd", "llc", "corp", "co", "care", "sleep", "centre", "center", "clinic", "hospital", "medical",
           "medicine", "health", "healthcare", "home", "laboratory", "laboratories", "lab", "labs", "disorders",
           "disorder", "services", "service", "group", "associates", "the", "and", "for", "of", "respiratory",
           "endoscopy", "cpap", "pap", "bipap", "ent", "therapy", "therapeutics", "surgery", "surgical",
           "advanced", "advancing", "science", "sciences", "apnea",
           "institute", "university", "general", "diagnostic", "diagnostics", "research", "treatment", "solutions",
           "study", "studies", "program", "department", "division", "unit", "airway", "breathing", "oxygen",
           "professional", "national", "north", "south", "east", "west", "street", "suite", "dental", "better",
           "wellness", "snoring", "insomnia", "patient", "community", "regional", "international", "first", "new"}


# Ordinary words that also turn up in clinic names. Alone they are not denied; the full name still is.
COMMON = {"matters", "life", "living", "rest", "restful", "dream", "dreams", "night", "nights", "day", "wake", "well",
          "being", "best", "good", "total", "complete", "premier", "prime", "family", "women", "men", "adult", "child",
          "children", "heart", "lung", "head", "neck", "nose", "throat", "ear", "face", "facial", "jaw", "oral", "mouth",
          "brain", "mind", "body", "nerve", "pain", "air", "breath", "breathe", "clear", "active", "healthy", "quality",
          "control", "response", "change", "point", "central", "western", "eastern", "northern", "southern", "city",
          "park", "lake", "river", "valley", "hill", "view", "bridge", "gate", "square", "tower", "plaza", "main",
          "royal", "green", "blue", "white", "sun", "star", "light", "one", "plus", "focus", "network", "partners",
          "team", "office", "specialist", "specialists", "physicians", "doctors", "clinical", "company", "systems"}


def _strings(v) -> list[str]:
    """Every name string in a field that may be a string, a list, or a dict with a `name` or `provider`."""
    if isinstance(v, dict):
        v = v.get("name") or v.get("provider")
    if isinstance(v, list):
        return [s for x in v for s in _strings(x)]
    return [v] if isinstance(v, str) else []


def _person_terms(name: str) -> set[str]:
    """The surname and the full name, with or without "Dr." in front and credentials behind. A two-letter surname
    is only denied as part of the full name."""
    terms: set[str] = set()
    for one in re.split(r"\s*[/;]\s*|\s+and\s+", name):
        one = re.sub(r"\([^)]*\)", " ", re.sub(r"^\s*Dr\b\.?\s*", "", one, flags=re.I)).split(",")[0]
        parts = [w for w in re.findall(r"[^\W\d_][\w'’-]*", one) if w.lower() not in CREDENTIALS]
        if parts:
            terms |= {parts[-1]} if len(parts[-1]) > 2 else set()
            terms |= {" ".join(parts)} if len(parts) > 1 else set()
    return terms


def _place_terms(name: str) -> set[str]:
    """The name before the address, whole and by distinctive word."""
    terms: set[str] = set()
    for part in re.split(r"\s*[/—–]\s*", name.split(",")[0]):
        words = re.findall(r"[^\W\d_][\w'’-]*", part)
        distinct = {w for w in words if len(w) > 2 and w[0].isupper() and w.lower() not in GENERIC}
        alone = {w for w in distinct if w.lower() not in COMMON}
        named = any(len(w) > 2 and w.lower() not in GENERIC for w in words)      # also when written in lower case
        terms |= alone | ({part.strip(" .")} if alone or (named and len(words) > 1) else set())
    return terms


def _provider_terms(name: str) -> set[str]:
    """A person's surname, or the clinic name when the entry is an organization."""
    org = not re.match(r"\s*Dr\b", name, re.I) and any(w.lower() in GENERIC for w in re.findall(r"\w+", name))
    return _place_terms(name) if org else _person_terms(name)


def _dob_terms(dob: str) -> set[str]:
    try:
        d = pd.Timestamp(dob)
    except ValueError:
        return {dob}
    if pd.isna(d):
        return set()
    mon, month = d.strftime("%b"), d.strftime("%B")
    out = {dob, d.strftime("%Y-%m-%d"), d.strftime("%Y/%m/%d"), d.strftime("%Y%m%d"), d.strftime("%d/%m/%Y"),
           d.strftime("%m/%d/%Y")}
    for m in (mon, month):
        out |= {f"{m} {d.day}, {d.year}", f"{m} {d.day} {d.year}", f"{d.day} {m} {d.year}"}
    return out


def denylist_terms(path: str | Path = PATH) -> list[str]:
    """Terms the literature guard matches as whole words, so each starts and ends with a letter or digit."""
    j = load(path)
    p = j["patient_profile"]
    terms = set((p.get("full_name") or "").split())
    if isinstance(p.get("dob"), str):
        terms |= _dob_terms(p["dob"])
    ids = [p.get("phn"), p.get("file_number")]
    for c in p.get("care_team") or []:
        for name in _strings(c):
            terms |= _provider_terms(name)
        for place in _strings(c.get("location")) if isinstance(c, dict) else []:
            terms |= _place_terms(place)
    for d in j["documents"]:
        device = d.get("device")
        ids += [d.get("phn"), d.get("file_number"), d.get("subject_code"),
                device.get("serial_number") if isinstance(device, dict) else None]
        plan = d.get("candidacy_and_plan")
        for name in _strings(plan.get("referrals_made")) if isinstance(plan, dict) else []:
            terms |= _provider_terms(name)
        for k in PERSON_KEYS:
            for name in _strings(d.get(k)):
                terms |= _person_terms(name)
        for k in PLACE_KEYS:
            for name in _strings(d.get(k)):
                terms |= _place_terms(name)
    for v in ids:                                       # a redacted placeholder has no digits: skip it
        s = str(v or "").strip()
        if re.search(r"\d", s):
            terms |= {s, re.sub(r"[\s-]+", "", s)}
    clean = {re.sub(r"^\W+|\W+$", "", t) for t in terms}
    return sorted(t for t in clean if len(t) > 2 and t.lower() not in GENERIC | CREDENTIALS)


def write_denylist(path: str | Path = PATH) -> Path:
    """Atomic write: the terms go to a 0600 temp file in .oura/, then replace the old list, so the
    list is never readable by others or left half-written."""
    DENYLIST.parent.mkdir(mode=0o700, exist_ok=True)
    os.chmod(DENYLIST.parent, 0o700)
    data = ("\n".join(denylist_terms(path)) + "\n").encode()
    fd, tmp = tempfile.mkstemp(dir=DENYLIST.parent, prefix=".lit_denylist.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, DENYLIST)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return DENYLIST


if __name__ == "__main__":
    if "--write-denylist" in sys.argv:
        p = write_denylist()
        print(f"wrote {len(p.read_text().splitlines())} terms to {p}")
    else:
        print(json.dumps({"documents": doc_ids(), "flags": flags()["flag_id"].tolist()}, indent=1))
