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
        ("Groggy 3", "2021-02-10", "2021-02-10T08:05:00-05:00", "20"),
        ("groggy 4", "2021-02-11", "2021-02-11T07:50:00-05:00", None),
        ("Energy 2", "2021-02-10", "2021-02-10T21:00:00-05:00", None),
        ("Energy 4", "2021-02-12", "2021-02-12T00:40:00-05:00", None),   # after midnight → 12-10
        ("ESS 9", "2021-02-13", "2021-02-13T10:00:00-05:00", None),
        ("MAD 1mm", "2021-02-10", "2021-02-10T08:00:00-05:00", "SnoreLab 3"),  # ignored
        ("Groggy 7", "2021-02-13", "2021-02-13T08:00:00-05:00", None),   # out of range → ignored
    ])
    r = parse_ratings(t)
    d = lambda s: pd.Timestamp(s)
    assert r.loc[d("2021-02-10"), "groggy"] == 3 and r.loc[d("2021-02-10"), "groggy_wake_min"] == 20
    assert r.loc[d("2021-02-11"), "groggy"] == 4 and np.isnan(r.loc[d("2021-02-11"), "groggy_wake_min"])
    assert r.loc[d("2021-02-10"), "energy"] == 2 and r.loc[d("2021-02-11"), "energy"] == 4
    assert r.loc[d("2021-02-13"), "ess"] == 9 and np.isnan(r.loc[d("2021-02-13"), "groggy"])


def test_parse_ratings_last_log_wins_and_empty():
    t = _tags([("Energy 2", "2021-02-10", "2021-02-10T20:00:00-05:00", None),
               ("Energy 3", "2021-02-10", "2021-02-10T22:00:00-05:00", None)])
    assert parse_ratings(t).loc[pd.Timestamp("2021-02-10"), "energy"] == 3
    assert parse_ratings(_tags([])).empty and list(parse_ratings(_tags([])).columns)[:2] == ["groggy", "groggy_wake_min"]


def test_missing_tags_windows():
    days = pd.date_range("2021-02-10", "2021-02-13")
    ratings = pd.DataFrame({"groggy": [3.0, np.nan], "energy": [2.0, np.nan], "ess": [np.nan, np.nan]},
                           index=pd.DatetimeIndex(["2021-02-10", "2021-02-11"]))
    m = TC.missing_tags(days, ratings, mad_days=pd.DatetimeIndex(["2021-02-10", "2021-02-11"]),
                        today="2021-02-13", start="2021-02-10", trial_start="2021-02-05")
    D = pd.DatetimeIndex
    assert D(m["groggy"]).equals(D(["2021-02-11", "2021-02-12", "2021-02-13"]))
    assert D(m["energy"]).equals(D(["2021-02-11", "2021-02-12"]))          # today's not due yet
    assert D(m["mad"]).equals(D(["2021-02-12", "2021-02-13"]))
    assert m["ess"] == []                                                   # tracking < 7 days old
    assert TC.missing_tags(days, ratings, days, today="2021-02-18", start="2021-02-10")["ess"]


def test_missing_tags_before_start_and_message():
    m = TC.missing_tags(pd.date_range("2021-02-02", "2021-02-09"), parse_ratings(_tags([])),
                        mad_days=pd.date_range("2021-02-05", "2021-02-09"), today="2021-02-09",
                        start="2021-02-10", trial_start="2021-02-05")
    assert all(not v for v in m.values())
    assert TC.message(m) == "Tags complete for the last week."
    msg = TC.message({"groggy": [pd.Timestamp("2021-02-11")], "energy": [], "mad": [], "ess": []})
    assert "Groggy" in msg and "Thu 02-11" in msg


def test_parse_jaw_scores_and_day_mapping():
    from build_nightly import parse_ratings as pr
    r = pr(_tags([
        ("Jaw 2", "2021-02-11", "2021-02-11T08:05:00-05:00", None),
        ("jaw 0", "2021-02-12", "2021-02-12T13:30:00-05:00", None),   # rated late: still that night
        ("Jaw 4", "2021-02-13", "2021-02-13T08:00:00-05:00", None),   # out of range → ignored
        ("MAD jaw sore", "2021-02-13", "2021-02-13T08:00:00-05:00", None),  # binary flag, not a score
    ]))
    assert r.loc[pd.Timestamp("2021-02-11"), "jaw"] == 2
    assert r.loc[pd.Timestamp("2021-02-12"), "jaw"] == 0
    assert pd.Timestamp("2021-02-13") not in r.index or np.isnan(r.loc[pd.Timestamp("2021-02-13"), "jaw"])


def test_jaw_alert_rules():
    from build_nightly import jaw_alert
    s = lambda vals, days: pd.Series(vals, index=pd.DatetimeIndex(days), dtype=float)
    assert jaw_alert(s([], []))["alert"] is False
    a = jaw_alert(s([1, 3], ["2021-02-11", "2021-02-12"]))
    assert a["alert"] and a["latest"] == 3 and "3" in a["reason"]
    assert jaw_alert(s([2, 2], ["2021-02-11", "2021-02-12"]))["alert"]
    assert not jaw_alert(s([2, 2], ["2021-02-09", "2021-02-12"]))["alert"]   # not consecutive mornings
    assert not jaw_alert(s([2, 1], ["2021-02-11", "2021-02-12"]))["alert"]
    assert not jaw_alert(s([3, 1], ["2021-02-11", "2021-02-12"]))["alert"]   # latest decides
    a = jaw_alert(s([2, np.nan, 2], ["2021-02-10", "2021-02-11", "2021-02-12"]))
    assert not a["alert"]                                                     # unrated morning breaks the run


def test_jaw_reminder_only_from_jaw_start_on_mad_nights():
    days = pd.date_range("2021-02-10", "2021-02-13")
    ratings = pd.DataFrame({"groggy": 3.0, "energy": 3.0, "ess": np.nan, "jaw": [np.nan, np.nan, 1.0, np.nan]},
                           index=days)
    mad = pd.DatetimeIndex(["2021-02-10", "2021-02-11", "2021-02-12"])
    m = TC.missing_tags(days, ratings, mad, today="2021-02-13", start="2021-02-10", trial_start="2021-02-05",
                        jaw_start="2021-02-11")
    assert pd.DatetimeIndex(m["jaw"]).equals(pd.DatetimeIndex(["2021-02-11"]))  # 02-10 predates jaw_start; 02-13 no MAD
    assert "Jaw 0–3" in TC.message(m)
    assert TC.missing_tags(days, ratings, mad, today="2021-02-13", start="2021-02-10", jaw_start=None)["jaw"] == []


def test_dose_tags_and_missed_dose_nights():
    from build_nightly import dose_tags, missed_dose_nights
    tags = _tags([("Examplamine 10 mg", d, f"{d}T08:30:00-05:00", None)
                  for d in ["2021-02-09", "2021-02-10", "2021-02-12"]]
                 + [("examplamine", "2021-02-13", "2021-02-13T15:00:00-05:00", None),
                    ("Other 5 mg", "2021-02-11", "2021-02-11T08:30:00-05:00", None)])
    doses = dose_tags(["Examplamine"], tags)
    assert list(doses["Examplamine"].strftime("%m-%d")) == ["02-09", "02-10", "02-12", "02-13"]
    nights = pd.date_range("2021-02-08", "2021-02-14")
    m = missed_dose_nights(doses, nights)
    # 02-11 dose missing -> the night ending 02-12 is flagged; nothing before the first tagged day.
    assert list(m[m].index.strftime("%m-%d")) == ["02-12"]
    assert missed_dose_nights({}, nights).sum() == 0
    from build_nightly import STEP_EXCLUDE_FLAGS
    assert "missed_dose" in STEP_EXCLUDE_FLAGS   # a missed dose is a pharmacological confounder


def test_missing_dose_reminder():
    doses = {"Examplamine": pd.DatetimeIndex(["2021-02-09", "2021-02-10", "2021-02-12", "2021-02-13"])}
    days = pd.date_range("2021-02-09", "2021-02-14")
    m = TC.missing_tags(days, parse_ratings(_tags([])), mad_days=days, today="2021-02-14",
                        start="2021-02-21", trial_start="2021-02-21", doses=doses)
    assert m["dose"] == [("Examplamine", pd.Timestamp("2021-02-11"))]   # today (12-13) not yet due
    msg = TC.message(m)
    assert "Examplamine" in msg and "Thu 02-11" in msg and "Fri 02-12" in msg


def test_parse_isi_and_reminder():
    r = parse_ratings(_tags([
        ("ISI 13", "2021-02-15", "2021-02-15T10:00:00-05:00", None),
        ("isi 0", "2021-02-22", "2021-02-22T10:00:00-05:00", None),
        ("ISI 29", "2021-02-23", "2021-02-23T10:00:00-05:00", None),   # out of range → ignored
        ("ESS 25", "2021-02-23", "2021-02-23T10:00:00-05:00", None),   # out of range → ignored
    ]))
    assert r.loc[pd.Timestamp("2021-02-15"), "isi"] == 13
    assert r.loc[pd.Timestamp("2021-02-22"), "isi"] == 0
    assert pd.Timestamp("2021-02-23") not in r.index
    days = pd.date_range("2021-02-15", "2021-02-23")
    empty = parse_ratings(_tags([]))
    assert TC.missing_tags(days, empty, days, today="2021-02-21", start="2021-02-10", isi_start="2021-02-15")["isi"] == []
    m = TC.missing_tags(days, empty, days, today="2021-02-22", start="2021-02-10", isi_start="2021-02-15")
    assert m["isi"] == [pd.Timestamp("2021-02-22")]
    assert "ISI (weekly Insomnia Severity Index total)" in TC.message(m)
    assert TC.missing_tags(days, r, days, today="2021-02-22", start="2021-02-10", isi_start="2021-02-15")["isi"] == []


def test_future_ess_does_not_hide_a_missing_one():
    days = pd.date_range("2021-02-10", "2021-02-18")
    r = parse_ratings(_tags([("ESS 9", "2021-02-21", "2021-02-21T10:00:00-05:00", None),
                             ("ISI 9", "2021-02-24", "2021-02-24T10:00:00-05:00", None)]))
    m = TC.missing_tags(days, r, days, today="2021-02-18", start="2021-02-10")
    assert m["ess"]
    m = TC.missing_tags(days, r, days, today="2021-02-23", start="2021-02-10", isi_start="2021-02-15")
    assert m["isi"] and not m["ess"]


def test_missed_dose_is_never_reported_as_complete():
    msg = TC.message({"groggy": [], "energy": [], "mad": [], "ess": [],
                      "dose": [("Examplamine", pd.Timestamp("2021-02-11"))]})
    assert "complete" not in msg and "Examplamine missed" in msg
    from checkin import board_summary
    assert "tags missing" in board_summary({"today": "x", "tags": {"message": msg}})
