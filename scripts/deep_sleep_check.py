"""Deep sleep on MAD, fully adjusted (kept for reproducibility of earlier reports).

    uv run python scripts/deep_sleep_check.py

Superseded by `stage_check.py`, which runs the same model for deep and REM metrics (and --trips).
This wrapper runs its deep group only.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_check import COVS, GROUPS, REF, design, ppg_valid, run  # noqa: E402,F401

METRICS = [(c, lab) for c, lab, _ in GROUPS["deep"]]

if __name__ == "__main__":
    run(["deep"], trips=False)
