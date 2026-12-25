"""Apple Health export -> tidy record cache and nightly per-device tables.

    uv run python scripts/load_apple_health.py            # parse data/apple_health/export.xml, cache (rebuilt when it changes)
    from load_apple_health import nightly                 # -> DataFrame, one row per (device, Oura-style wake day)

The export is personal data: it lives in data/apple_health/ (gitignored). Parsing streams the XML
(it can be ~1 GB). Only sleep-relevant record types are kept.

Devices are labelled from each record's source/device: "watch" (Apple Watch), "garmin"
(Garmin Connect), "oura", "phone", or "other". Different devices are never pooled: their staging,
HR sampling and HRV definitions differ (Apple Watch HRV is SDNN, Oura's is RMSSD). For cross-device
checks use the 5-min-binned sleeping HR (hr5_median), measured on nights worn with both devices; never
convert SDNN to RMSSD or compare stage minutes or efficiency across devices.

Night key: like Oura, a night belongs to the calendar day it ends on. A sleep segment's night is
(start - 12 h).date() + 1 day, so an evening start and an after-midnight start map to the same day.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from xml.etree.ElementTree import iterparse

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from subject import TZ  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "data" / "apple_health"
XML = DIR / "export.xml"
CACHE = DIR / "records.csv.gz"
WORKOUT_CACHE = DIR / "workouts.csv.gz"
WORKOUT_COLS = ["activity", "device", "start_datetime", "end_datetime"]

KEEP = {
    "HKCategoryTypeIdentifierSleepAnalysis": "sleep",
    "HKQuantityTypeIdentifierHeartRate": "hr",
    "HKQuantityTypeIdentifierRestingHeartRate": "rhr",
    "HKQuantityTypeIdentifierHeartRateVariabilitySDNN": "hrv_sdnn",
    "HKQuantityTypeIdentifierRespiratoryRate": "resp",
    "HKQuantityTypeIdentifierOxygenSaturation": "spo2",
    "HKQuantityTypeIdentifierAppleSleepingWristTemperature": "wrist_temp",
    "HKQuantityTypeIdentifierAppleSleepingBreathingDisturbances": "breathing_dist",
    "HKQuantityTypeIdentifierBodyMass": "weight",
}
LB_PER_UNIT = {"lb": 1.0, "kg": 2.2046226, "g": 0.0022046226, "st": 14.0}  # unknown units become NaN
ASLEEP = ("AsleepUnspecified", "AsleepCore", "AsleepDeep", "AsleepREM", "Asleep")


def device_of(source: str, device: str) -> str:
    s, d = source.lower(), device.lower()
    if s == "connect" or "garmin" in s or "garmin" in d:  # before "watch": Garmin names contain it too
        return "garmin"
    if "apple watch" in d or "watch" in s:
        return "watch"
    if s == "oura":
        return "oura"
    if "iphone" in s or "iphone" in d:
        return "phone"
    return "other"


def _elements(xml: Path):
    """Every element as it closes. Finished top-level children are dropped from <HealthData>, which otherwise
    keeps an empty node for each of the export's millions of records."""
    root, depth = None, 0
    for event, el in iterparse(xml, events=("start", "end")):
        if event == "start":
            root = el if root is None else root
            depth += 1
            continue
        depth -= 1
        yield el
        if depth == 1:
            root.clear()


def _stamp(xml: Path) -> dict:
    st = xml.stat()
    return dict(size=st.st_size, mtime_ns=st.st_mtime_ns)


def _stamp_path(cache: Path) -> Path:
    return cache.with_name(cache.name + ".src.json")


def _stale(cache: Path, xml: Path) -> bool:
    """True when the cache is missing or was built from another export.xml (size or mtime differ). A cache
    without a stamp file (written by an older version) is stale only if the export is newer than it."""
    if not cache.exists():
        return True
    if not xml.exists():
        return False
    try:
        return json.loads(_stamp_path(cache).read_text()) != _stamp(xml)
    except (OSError, ValueError):
        return xml.stat().st_mtime > cache.stat().st_mtime


def _write_cache(df: pd.DataFrame, cache: Path, stamp: dict) -> None:
    """Write through a private, synced temp file so a crash or a concurrent reader never sees half a cache."""
    for path, write in ((cache, lambda p: df.to_csv(p, index=False, compression="gzip")),
                        (_stamp_path(cache), lambda p: p.write_text(json.dumps(stamp)))):
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")  # 0600
        try:
            write(Path(tmp))
            os.fsync(fd)  # same file: `write` truncates it in place
            os.replace(tmp, path)
        finally:
            os.close(fd)
            Path(tmp).unlink(missing_ok=True)


def parse(xml: Path = XML) -> pd.DataFrame:
    rows = []
    for el in _elements(xml):
        if el.tag == "Record":
            kind = KEEP.get(el.get("type", ""))
            if kind:
                v = el.get("value", "")
                rows.append((kind, device_of(el.get("sourceName", ""), el.get("device", "")),
                             el.get("startDate"), el.get("endDate"),
                             v.replace("HKCategoryValueSleepAnalysis", "") if kind == "sleep" else v,
                             el.get("unit")))
    df = pd.DataFrame(rows, columns=["kind", "device", "start", "end", "value", "unit"])
    return df.drop_duplicates()


def activity_name(hk_type: str) -> str:
    """HKWorkoutActivityTypeTraditionalStrengthTraining -> traditional_strength_training (Oura-style names)."""
    name = hk_type.removeprefix("HKWorkoutActivityType")
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def parse_workouts(xml: Path = XML) -> pd.DataFrame:
    """Every <Workout> in the export (Apple Watch, Garmin Connect, Oura, Fitness...), with its device label."""
    rows = []
    for el in _elements(xml):
        if el.tag == "Workout":
            rows.append((activity_name(el.get("workoutActivityType", "")),
                         device_of(el.get("sourceName", ""), el.get("device", "")),
                         el.get("startDate"), el.get("endDate")))
    w = pd.DataFrame(rows, columns=WORKOUT_COLS).drop_duplicates()
    for c in ("start_datetime", "end_datetime"):
        w[c] = pd.to_datetime(w[c], format="%Y-%m-%d %H:%M:%S %z", utc=True)
    return w


def load_workouts(rebuild: bool = False) -> pd.DataFrame:
    """Cached Apple Health workouts; empty when there is no export. The export is a snapshot: workouts after
    its date come only from the Oura workout endpoint."""
    if rebuild or _stale(WORKOUT_CACHE, XML):
        if not XML.exists():
            return pd.DataFrame(columns=WORKOUT_COLS)
        stamp = _stamp(XML)
        _write_cache(parse_workouts(XML), WORKOUT_CACHE, stamp)
    w = pd.read_csv(WORKOUT_CACHE)
    for c in ("start_datetime", "end_datetime"):
        w[c] = pd.to_datetime(w[c], utc=True)
    return w


def load(rebuild: bool = False) -> pd.DataFrame:
    if rebuild or _stale(CACHE, XML):
        stamp = _stamp(XML)
        _write_cache(parse(XML), CACHE, stamp)
    df = pd.read_csv(CACHE, dtype={"value": str, "unit": str})
    for c in ("start", "end"):
        df[c] = pd.to_datetime(df[c], utc=True, format="%Y-%m-%d %H:%M:%S %z")
    return df


def night_of(start_local: pd.Series) -> pd.Series:
    return (start_local - pd.Timedelta(hours=12)).dt.normalize().dt.tz_localize(None) + pd.Timedelta(days=1)


def union_minutes(seg: pd.DataFrame) -> float:
    """Minutes covered by the union of [start, end) intervals (sources can write overlapping records)."""
    total, cur_s, cur_e = 0.0, None, None
    for s, e in sorted(zip(seg.start, seg.end)):
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                total += (cur_e - cur_s).total_seconds()
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        total += (cur_e - cur_s).total_seconds()
    return total / 60


def per_night_minutes(seg: pd.DataFrame) -> pd.Series:
    """union_minutes per (device, night); an empty Series when there are no segments."""
    if seg.empty:
        return pd.Series(dtype=float, index=pd.MultiIndex.from_tuples([], names=["device", "night"]))
    return pd.Series({k: union_minutes(v) for k, v in seg.groupby(["device", "night"])}, dtype=float).rename_axis(["device", "night"])


def main_sessions(sl: pd.DataFrame, tz: str, gap_h: float = 2.0) -> pd.DataFrame:
    """Cluster each device's sleep records into sessions (a new session starts after a gap > gap_h),
    key each session to the day it ends on (via night_of on its start), and keep only the session with
    the most asleep time per (device, night). Naps and fragments are dropped."""
    parts = []
    for dev, d in sl.groupby("device"):
        d = d.sort_values("start").copy()
        run_end = d.end.cummax().shift()
        d["session"] = (d.start > run_end + pd.Timedelta(hours=gap_h)).cumsum()
        first = d.groupby("session").start.transform("min")
        d["night"] = night_of(first.dt.tz_convert(tz))
        asl = d.end.sub(d.start).dt.total_seconds().where(d.value.isin(ASLEEP), 0)
        size = asl.groupby(d.session).sum()
        night = d.groupby("session").night.first()
        parts.append(d[d.session.isin(size.groupby(night).idxmax())])  # a tie keeps the earlier session
    return pd.concat(parts) if parts else sl.assign(session=0, night=pd.NaT)


NIGHTLY_COLS = ["device", "night", "asleep_min", "span_start", "span_end", "segments", "deep_min", "rem_min",
                "core_min", "awake_min", "hr_median", "hr_min", "hr_n", "hr5_min", "hr5_p10", "hr5_median",
                "hr5_bins", "resp_median", "spo2_median", "hrv_sdnn_median", "wrist_temp", "breathing_dist",
                "span_h", "efficiency"]


def nightly(df: pd.DataFrame | None = None, tz: str = TZ) -> pd.DataFrame:
    """One row per (device, night): asleep/stage minutes, in-session awake minutes, sleep span, and HR,
    resp, SpO2, HRV SDNN, wrist temperature and breathing disturbances measured inside the sleep span."""
    df = load() if df is None else df
    sl = df[(df.kind == "sleep")].sort_values(["device", "start"]).copy()
    sl = main_sessions(sl, tz)
    sl["min"] = (sl.end - sl.start).dt.total_seconds() / 60
    asleep = sl[sl.value.isin(ASLEEP)]
    if asleep.empty:
        return pd.DataFrame(columns=NIGHTLY_COLS)
    g = asleep.groupby(["device", "night"])
    out = pd.DataFrame({"asleep_min": per_night_minutes(asleep), "span_start": g.start.min(),
                        "span_end": g.end.max(), "segments": g.size()})
    for stage in ("Deep", "REM", "Core"):
        out[f"{stage.lower()}_min"] = per_night_minutes(asleep[asleep.value == f"Asleep{stage}"])
    out["awake_min"] = per_night_minutes(sl[sl.value == "Awake"]).reindex(out.index).fillna(0)
    out = out.reset_index()

    def inside(kind: str) -> pd.DataFrame:
        x = df[df.kind == kind][["device", "start", "value"]].copy()
        x["value"] = pd.to_numeric(x.value, errors="coerce")
        spans = out[["device", "night", "span_start", "span_end"]]
        m = pd.merge_asof(x.sort_values("start"), spans.sort_values("span_start"), left_on="start",
                          right_on="span_start", by="device", direction="backward")
        return m[m.start <= m.span_end]

    hr_in = inside("hr")
    hr = hr_in.groupby(["device", "night"]).value
    out = out.merge(pd.DataFrame({"hr_median": hr.median(), "hr_min": hr.min(), "hr_n": hr.size()}).reset_index(),
                    on=["device", "night"], how="left")
    # Sampling-harmonised HR: devices sample at different rates (Garmin ~1/2 min, Watch sparse, Oura 5-min
    # averages), so a raw minimum is not comparable. Average into 5-min bins first, then summarise.
    hb = hr_in.assign(bin=lambda x: x.start.dt.floor("5min"))
    hb = hb.groupby(["device", "night", "bin"]).value.mean().groupby(["device", "night"])
    out = out.merge(pd.DataFrame({"hr5_min": hb.min(), "hr5_p10": hb.quantile(0.1), "hr5_median": hb.median(),
                                  "hr5_bins": hb.size()}).reset_index(), on=["device", "night"], how="left")
    for kind, col, fn in [("resp", "resp_median", "median"), ("spo2", "spo2_median", "median"),
                          ("hrv_sdnn", "hrv_sdnn_median", "median")]:
        s = inside(kind).groupby(["device", "night"]).value.agg(fn).rename(col).reset_index()
        out = out.merge(s, on=["device", "night"], how="left")
    # Nightly summary records (one per night, timestamped around the sleep span): key by night directly.
    for kind, col in [("wrist_temp", "wrist_temp"), ("breathing_dist", "breathing_dist")]:
        x = df[df.kind == kind].copy()
        x["night"] = x.end.dt.tz_convert(tz).dt.normalize().dt.tz_localize(None)
        x["value"] = pd.to_numeric(x.value, errors="coerce")
        out = out.merge(x.groupby(["device", "night"]).value.mean().rename(col).reset_index(),
                        on=["device", "night"], how="left")
    out["span_h"] = (out.span_end - out.span_start).dt.total_seconds() / 3600
    out["efficiency"] = 100 * out.asleep_min / (out.span_h * 60)
    return out.sort_values(["device", "night"]).reset_index(drop=True)


def weight(df: pd.DataFrame | None = None) -> pd.DataFrame:
    df = load() if df is None else df
    w = df[df.kind == "weight"].copy()
    w["day"] = w.start.dt.tz_convert(TZ).dt.normalize().dt.tz_localize(None)
    # The export uses the phone's unit; caches written before the unit was kept hold lb.
    unit = w["unit"].fillna("lb") if "unit" in w else pd.Series("lb", index=w.index)
    w["lb"] = pd.to_numeric(w.value, errors="coerce") * unit.map(LB_PER_UNIT)
    return w.groupby("day").lb.median().reset_index()


if __name__ == "__main__":
    d = load(rebuild="--rebuild" in sys.argv)
    print(d.groupby(["kind", "device"]).size().to_string())
    n = nightly(d)
    print(n.groupby("device").agg(nights=("night", "size"), first=("night", "min"), last=("night", "max")).to_string())
