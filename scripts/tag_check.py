"""Missing-tag reminder: run after every sync and relay its output to the user (AGENTS.md §4; also run by checkin.py).

Checks the last LOOKBACK days for:
- Groggy 1-5 on every synced long_sleep day from RATINGS_START (morning rating of the night just ended)
- Energy 1-5 on every calendar day from RATINGS_START through yesterday (today's isn't due until evening)
- MAD <n>mm on every synced long_sleep day from the trial start, phrased "if you wore it"
- ESS at least once in the last 7 days, once tracking has run a week
- ISI at least once in the last 7 days, once tracking has run a week from isi_start
- Jaw 0-3 on every MAD night from the config's jaw_start (no reminders for earlier nights)

Exit code is always 0: reminders are advice, not errors.
Usage: uv run python scripts/tag_check.py [--today YYYY-MM-DD] [--lookback 7]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_nightly import RATINGS_START, build, dose_tags, rating_tags, mad_tags  # noqa: E402
from subject import CFG, TZ  # noqa: E402
TRIAL_START = CFG["dates"]["trial_start"]
JAW_START = CFG["dates"].get("jaw_start")
ISI_START = CFG["dates"].get("isi_start")
LOOKBACK = 7


def missing_tags(sleep_days, ratings: pd.DataFrame, mad_days, today, lookback: int = LOOKBACK,
                 start: str = RATINGS_START, trial_start: str = TRIAL_START,
                 jaw_start: str | None = JAW_START, doses: dict | None = None,
                 isi_start: str | None = ISI_START) -> dict[str, list]:
    """Days missing each tag within the lookback window. `today` is the user's local date."""
    today = pd.Timestamp(today).normalize()
    lo = max(pd.Timestamp(start), today - pd.Timedelta(days=lookback))
    sleep_days = pd.DatetimeIndex(sleep_days)
    recent_sleep = sleep_days[(sleep_days >= lo) & (sleep_days <= today)]
    have = lambda c: set(ratings.index[ratings[c].notna()]) if c in ratings else set()
    out = {
        "groggy": [d for d in recent_sleep if d not in have("groggy")],
        "energy": [d for d in pd.date_range(lo, today - pd.Timedelta(days=1)) if d not in have("energy")],
    }
    mlo = max(pd.Timestamp(trial_start), today - pd.Timedelta(days=lookback))
    mad = set(pd.DatetimeIndex(mad_days))
    out["mad"] = [d for d in sleep_days[(sleep_days >= mlo) & (sleep_days <= today)] if d not in mad]
    ess_days = [d for d in have("ess") if today - pd.Timedelta(days=7) < d <= today]
    isi_days = [d for d in have("isi") if today - pd.Timedelta(days=7) < d <= today]
    jlo = None if jaw_start is None else max(pd.Timestamp(jaw_start), today - pd.Timedelta(days=lookback))
    out["jaw"] = [] if jlo is None else sorted(d for d in mad if jlo <= d <= today and d not in have("jaw"))
    out["dose"] = [(name, d) for name, days in (doses or {}).items() if len(days)
                   for d in pd.date_range(max(today - pd.Timedelta(days=lookback), days.min()),
                                         today - pd.Timedelta(days=1)) if d not in set(days)]
    out["ess"] = [today] if today - pd.Timestamp(start) >= pd.Timedelta(days=7) and not ess_days else []
    out["isi"] = [today] if isi_start is not None and today - pd.Timestamp(isi_start) >= pd.Timedelta(days=7) and not isi_days else []
    return out


def message(miss: dict[str, list[pd.Timestamp]]) -> str:
    f = lambda ds: ", ".join(d.strftime("%a %m-%d") for d in ds)
    lines = []
    if miss["groggy"]:
        lines.append(f"- Groggy 1–5 (morning, about the night): missing for {f(miss['groggy'])}")
    if miss["energy"]:
        lines.append(f"- Energy 1–5 (evening, about the day): missing for {f(miss['energy'])}")
    if miss["mad"]:
        lines.append(f"- MAD <n>mm, if you wore the device: no tag for {f(miss['mad'])}")
    if miss.get("jaw"):
        lines.append(f"- Jaw 0–3 (morning, after a device night): missing for {f(miss['jaw'])}")
    if miss["ess"]:
        lines.append("- ESS (weekly Epworth total): none logged in the last 7 days")
    if miss.get("isi"):
        lines.append("- ISI (weekly Insomnia Severity Index total): none logged in the last 7 days")
    dose = [f"- {name} missed {d.strftime('%a %m-%d')} (night "
            f"{(d + pd.Timedelta(days=1)).strftime('%a %m-%d')} flagged; tag if taken)"
            for name, d in miss.get("dose", [])]
    if not lines:
        head = "Daily doses without a tag in the last week:" if dose else "Tags complete for the last week."
    else:
        head = ("Tags to add in the Oura app (if you add one late, set it to the day shown):\n"
                + "\n".join(lines))
    return head + ("\n" + "\n".join(dose) if dose else "")


def main(today: str | None, lookback: int) -> None:
    n = build()
    today = pd.Timestamp(today) if today else pd.Timestamp.now(tz=TZ).tz_localize(None)
    miss = missing_tags(n.index, rating_tags(), mad_tags().day, today, lookback, doses=dose_tags())
    print(message(miss))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--today")
    ap.add_argument("--lookback", type=int, default=LOOKBACK)
    a = ap.parse_args()
    main(a.today, a.lookback)
