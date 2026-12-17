"""Subject-specific settings (regime dates, trial dates, baselines) kept out of the code.

The real values live in `subject.local.json` at the repo root, which is gitignored. A fresh clone
falls back to `subject.example.json`, a fictional subject used by the tests. Set SUBJECT_CONFIG
to point at another file.

    from subject import CFG, D, window
    a, b = window("travel")
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pandas is imported lazily so stdlib-only callers (check_context_sync.py) stay fast
    import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / "subject.local.json"
EXAMPLE = ROOT / "subject.example.json"



def D(value) -> "pd.Timestamp":
    """pd.Timestamp(value), importing pandas only when a date helper is used."""
    import pandas as pd
    return pd.Timestamp(value)


def config_path() -> Path:
    env = os.environ.get("SUBJECT_CONFIG")
    if env:
        return Path(env)
    return LOCAL if LOCAL.exists() else EXAMPLE


def load(path: Path | None = None) -> dict:
    return json.loads(Path(path or config_path()).read_text())


CFG = load()
# IANA time zone the subject lives in (Oura days, PAP device clock, "today").
TZ: str = CFG.get("timezone", "UTC")


def window(name: str, cfg: dict | None = None) -> tuple[pd.Timestamp, pd.Timestamp]:
    a, b = (cfg or CFG)["windows"][name]
    return D(a), D(b)


def date(key: str, cfg: dict | None = None) -> pd.Timestamp:
    """A single date from the config's `dates` block."""
    return D((cfg or CFG)["dates"][key])
