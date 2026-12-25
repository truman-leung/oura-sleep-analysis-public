"""Tagged night-wake reasons (thirst, bathroom, hunger): tag patterns and the check-in line."""
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_nightly as B  # noqa: E402
import checkin as CI  # noqa: E402


def test_wake_reason_patterns():
    assert re.match(B.FLAG_TAGS["woke_hungry"], "hungry")
    assert re.match(B.FLAG_TAGS["woke_hungry"], "woke hungry")
    assert re.match(B.FLAG_TAGS["woke_thirsty"], "thirst")
    assert re.match(B.FLAG_TAGS["woke_to_pee"], "pee")
    assert not re.match(B.FLAG_TAGS["woke_hungry"], "hungry for more")
    for f in B.WAKE_REASON_FLAGS.values():
        assert f in B.FLAG_TAGS
        assert f not in B.STEP_EXCLUDE_FLAGS   # outcomes, not confounders


def test_snapshot_and_compact_show_wake_reasons():
    idx = pd.to_datetime(["2021-02-14", "2021-02-15", "2021-02-16"])
    n = pd.DataFrame({"awake_min": [80.0, 85.0, 110.0],
                      "tag_woke_thirsty": [False, True, True],
                      "tag_woke_to_pee": [False, True, True],
                      "tag_woke_hungry": [False, False, True]}, index=idx)
    s = CI.snapshot(n)
    assert s["nights"][-1]["wake_reasons"] == ["thirst", "pee", "hungry"]
    assert "wake_reasons" not in s["nights"][0]
    out = CI.compact({"today": "2021-02-16", "snapshot": s})
    assert "night wakes (tagged): 02-15 thirst+pee, 02-16 thirst+pee+hungry" in out


def test_compact_omits_wake_line_without_tags():
    idx = pd.to_datetime(["2021-02-16"])
    n = pd.DataFrame({"awake_min": [90.0], "tag_woke_thirsty": [False]}, index=idx)
    assert "night wakes" not in CI.compact({"today": "2021-02-16", "snapshot": CI.snapshot(n)})
