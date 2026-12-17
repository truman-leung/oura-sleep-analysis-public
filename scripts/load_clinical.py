"""Load the structured clinical document compilation (PSGs, consult, PAP report, DISE).

    from load_clinical import load, doc, doc_ids, pap_daily, flags, meds
    uv run python scripts/load_clinical.py [--write-denylist]

The file holds identifiers (name, DOB) and stays local: never pass its contents to the
literature skill or any network call. It is decoded as UTF-8, falling back to Mac Roman
(the compiled file uses Mac Roman bytes for dashes). The file itself is never modified.

--write-denylist writes .oura/lit_denylist.txt (0600): the patient's name parts, clinician
surnames and facility names, which biomedical-evidence-verifier's guard refuses to send.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from functools import lru_cache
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


@lru_cache(maxsize=1)
def load(path: str | Path = PATH) -> dict:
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
    pap = next(d for d in load(path)["documents"]
               if d["doc_id"].startswith("pap_") and "daily_chart_series" in d)
    days = pd.DataFrame(pap["daily_chart_series"]["days"])
    days["date"] = pd.to_datetime(days["date"])
    days["oura_wake_date"] = days["date"] + pd.Timedelta(days=1)
    return days


def flags(path: str | Path = PATH) -> pd.DataFrame:
    return pd.DataFrame(load(path)["cross_document_flags"])


def meds(path: str | Path = PATH) -> pd.DataFrame:
    return pd.DataFrame(load(path)["patient_profile"]["medications_timeline"])


def denylist_terms(path: str | Path = PATH) -> list[str]:
    j = load(path)
    p = j["patient_profile"]
    terms = set(p.get("full_name", "").split())
    for c in p.get("care_team", []):
        name = re.sub(r"^Dr\.\s*", "", c.get("name", "")).split(",")[0]
        parts = [w for w in name.replace(".", " ").split() if len(w) > 2]
        if parts:
            terms.add(parts[-1])
    for d in j["documents"]:
        for k in ("facility",):
            v = d.get(k)
            if isinstance(v, dict):
                v = v.get("name")
            if isinstance(v, str):
                terms.add(v.split(",")[0])
    stop = {"Inc", "Ltd", "LLC", "Care", "Sleep", "Centre", "Center"}
    return sorted(t for t in terms if t and len(t) > 2 and t not in stop)


def write_denylist(path: str | Path = PATH) -> Path:
    """Atomic write: the terms go to a 0600 temp file in .oura/, then replace the old list, so the
    list is never readable by others or left half-written."""
    DENYLIST.parent.mkdir(mode=0o700, exist_ok=True)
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
