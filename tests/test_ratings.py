"""Groggy / Energy / ESS tag parsing and the missing-tag reminder."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_nightly import parse_ratings  # noqa: E402
import tag_check as TC  # noqa: E402


def _tags(rows):
    return pd.DataFrame(rows, columns=["custom_name", "start_day", "start_time", "comment"])


def test_parse_ratings_days_values_and_comment():
    t = _tags([
        ("Groggy 3", "2020-12-09", "2020-12-09T08:05:00-05:00", "20"),
        ("groggy 4", "2020-12-10", "2020-12-10T07:50:00-05:00", None),
        ("Energy 2", "2020-12-09", "2020-12-09T21:00:00-05:00", None),
        ("Energy 4", "2020-12-11", "2020-12-11T00:40:00-05:00", None),   # after midnight → 12-10
        ("ESS 9", "2020-12-12", "2020-12-12T10:00:00-05:00", None),
        ("MAD 1mm", "2020-12-09", "2020-12-09T08:00:00-05:00", "SnoreLab 3"),  # ignored
        ("Groggy 7", "2020-12-12", "2020-12-12T08:00:00-05:00", None),   # out of range → ignored
    ])
    r = parse_ratings(t)
    d = lambda s: pd.Timestamp(s)
    assert r.loc[d("2020-12-09"), "groggy"] == 3 and r.loc[d("2020-12-09"), "groggy_wake_min"] == 20
    assert r.loc[d("2020-12-10"), "groggy"] == 4 and np.isnan(r.loc[d("2020-12-10"), "groggy_wake_min"])
    assert r.loc[d("2020-12-09"), "energy"] == 2 and r.loc[d("2020-12-10"), "energy"] == 4
    assert r.loc[d("2020-12-12"), "ess"] == 9 and np.isnan(r.loc[d("2020-12-12"), "groggy"])


def test_parse_ratings_last_log_wins_and_empty():
    t = _tags([("Energy 2", "2020-12-09", "2020-12-09T20:00:00-05:00", None),
               ("Energy 3", "2020-12-09", "2020-12-09T22:00:00-05:00", None)])
    assert parse_ratings(t).loc[pd.Timestamp("2020-12-09"), "energy"] == 3
    assert parse_ratings(_tags([])).empty and list(parse_ratings(_tags([])).columns)[:2] == ["groggy", "groggy_wake_min"]


def test_missing_tags_windows():
    days = pd.date_range("2020-12-09", "2020-12-12")
    ratings = pd.DataFrame({"groggy": [3.0, np.nan], "energy": [2.0, np.nan], "ess": [np.nan, np.nan]},
                           index=pd.DatetimeIndex(["2020-12-09", "2020-12-10"]))
    m = TC.missing_tags(days, ratings, mad_days=pd.DatetimeIndex(["2020-12-09", "2020-12-10"]),
                        today="2020-12-12", start="2020-12-09", trial_start="2020-12-04")
    D = pd.DatetimeIndex
    assert D(m["groggy"]).equals(D(["2020-12-10", "2020-12-11", "2020-12-12"]))
    assert D(m["energy"]).equals(D(["2020-12-10", "2020-12-11"]))          # today's not due yet
    assert D(m["mad"]).equals(D(["2020-12-11", "2020-12-12"]))
    assert m["ess"] == []                                                   # tracking < 7 days old
    assert TC.missing_tags(days, ratings, days, today="2020-12-17", start="2020-12-09")["ess"]


def test_missing_tags_before_start_and_message():
    m = TC.missing_tags(pd.date_range("2020-12-01", "2020-12-08"), parse_ratings(_tags([])),
                        mad_days=pd.date_range("2020-12-04", "2020-12-08"), today="2020-12-08",
                        start="2020-12-09", trial_start="2020-12-04")
    assert all(not v for v in m.values())
    assert TC.message(m) == "Tags complete for the last week."
    msg = TC.message({"groggy": [pd.Timestamp("2020-12-10")], "energy": [], "mad": [], "ess": []})
    assert "Groggy" in msg and "Thu 12-10" in msg


def test_parse_jaw_scores_and_day_mapping():
    from build_nightly import parse_ratings as pr
    r = pr(_tags([
        ("Jaw 2", "2020-12-10", "2020-12-10T08:05:00-05:00", None),
        ("jaw 0", "2020-12-11", "2020-12-11T13:30:00-05:00", None),   # rated late: still that night
        ("Jaw 4", "2020-12-12", "2020-12-12T08:00:00-05:00", None),   # out of range → ignored
        ("MAD jaw sore", "2020-12-12", "2020-12-12T08:00:00-05:00", None),  # binary flag, not a score
    ]))
    assert r.loc[pd.Timestamp("2020-12-10"), "jaw"] == 2
    assert r.loc[pd.Timestamp("2020-12-11"), "jaw"] == 0
    assert pd.Timestamp("2020-12-12") not in r.index or np.isnan(r.loc[pd.Timestamp("2020-12-12"), "jaw"])


def test_jaw_alert_rules():
    from build_nightly import jaw_alert
    s = lambda vals, days: pd.Series(vals, index=pd.DatetimeIndex(days), dtype=float)
    assert jaw_alert(s([], []))["alert"] is False
    a = jaw_alert(s([1, 3], ["2020-12-10", "2020-12-11"]))
    assert a["alert"] and a["latest"] == 3 and "3" in a["reason"]
    assert jaw_alert(s([2, 2], ["2020-12-10", "2020-12-11"]))["alert"]
    assert not jaw_alert(s([2, 2], ["2020-12-08", "2020-12-11"]))["alert"]   # not consecutive mornings
    assert not jaw_alert(s([2, 1], ["2020-12-10", "2020-12-11"]))["alert"]
    assert not jaw_alert(s([3, 1], ["2020-12-10", "2020-12-11"]))["alert"]   # latest decides
    a = jaw_alert(s([2, np.nan, 2], ["2020-12-09", "2020-12-10", "2020-12-11"]))
    assert not a["alert"]                                                     # unrated morning breaks the run


def test_jaw_reminder_only_from_jaw_start_on_mad_nights():
    days = pd.date_range("2020-12-09", "2020-12-12")
    ratings = pd.DataFrame({"groggy": 3.0, "energy": 3.0, "ess": np.nan, "jaw": [np.nan, np.nan, 1.0, np.nan]},
                           index=days)
    mad = pd.DatetimeIndex(["2020-12-09", "2020-12-10", "2020-12-11"])
    m = TC.missing_tags(days, ratings, mad, today="2020-12-12", start="2020-12-09", trial_start="2020-12-04",
                        jaw_start="2020-12-10")
    assert pd.DatetimeIndex(m["jaw"]).equals(pd.DatetimeIndex(["2020-12-10"]))  # 12-09 predates jaw_start; 12-12 no MAD
    assert "Jaw 0–3" in TC.message(m)
    assert TC.missing_tags(days, ratings, mad, today="2020-12-12", start="2020-12-09", jaw_start=None)["jaw"] == []


def test_dose_tags_and_missed_dose_nights():
    from build_nightly import dose_tags, missed_dose_nights
    tags = _tags([("Examplamine 10 mg", d, f"{d}T08:30:00-05:00", None)
                  for d in ["2020-12-08", "2020-12-09", "2020-12-11"]]
                 + [("examplamine", "2020-12-12", "2020-12-12T15:00:00-05:00", None),
                    ("Other 5 mg", "2020-12-10", "2020-12-10T08:30:00-05:00", None)])
    doses = dose_tags(["Examplamine"], tags)
    assert list(doses["Examplamine"].strftime("%m-%d")) == ["12-08", "12-09", "12-11", "12-12"]
    nights = pd.date_range("2020-12-07", "2020-12-13")
    m = missed_dose_nights(doses, nights)
    # 12-10 dose missing -> the night ending 12-11 is flagged; nothing before the first tagged day.
    assert list(m[m].index.strftime("%m-%d")) == ["12-11"]
    assert missed_dose_nights({}, nights).sum() == 0
    from build_nightly import STEP_EXCLUDE_FLAGS
    assert "missed_dose" in STEP_EXCLUDE_FLAGS   # a missed dose is a pharmacological confounder


def test_missing_dose_reminder():
    doses = {"Examplamine": pd.DatetimeIndex(["2020-12-08", "2020-12-09", "2020-12-11", "2020-12-12"])}
    days = pd.date_range("2020-12-08", "2020-12-13")
    m = TC.missing_tags(days, parse_ratings(_tags([])), mad_days=days, today="2020-12-13",
                        start="2020-12-20", trial_start="2020-12-20", doses=doses)
    assert m["dose"] == [("Examplamine", pd.Timestamp("2020-12-10"))]   # today (12-13) not yet due
    msg = TC.message(m)
    assert "Examplamine" in msg and "Thu 12-10" in msg and "Fri 12-11" in msg


def test_parse_isi_and_reminder():
    r = parse_ratings(_tags([
        ("ISI 13", "2020-12-14", "2020-12-14T10:00:00-05:00", None),
        ("isi 0", "2020-12-21", "2020-12-21T10:00:00-05:00", None),
        ("ISI 29", "2020-12-22", "2020-12-22T10:00:00-05:00", None),   # out of range → ignored
        ("ESS 25", "2020-12-22", "2020-12-22T10:00:00-05:00", None),   # out of range → ignored
    ]))
    assert r.loc[pd.Timestamp("2020-12-14"), "isi"] == 13
    assert r.loc[pd.Timestamp("2020-12-21"), "isi"] == 0
    assert pd.Timestamp("2020-12-22") not in r.index
    days = pd.date_range("2020-12-14", "2020-12-22")
    empty = parse_ratings(_tags([]))
    assert TC.missing_tags(days, empty, days, today="2020-12-20", start="2020-12-09", isi_start="2020-12-14")["isi"] == []
    m = TC.missing_tags(days, empty, days, today="2020-12-21", start="2020-12-09", isi_start="2020-12-14")
    assert m["isi"] == [pd.Timestamp("2020-12-21")]
    assert "ISI (weekly Insomnia Severity Index total)" in TC.message(m)
    assert TC.missing_tags(days, r, days, today="2020-12-21", start="2020-12-09", isi_start="2020-12-14")["isi"] == []
