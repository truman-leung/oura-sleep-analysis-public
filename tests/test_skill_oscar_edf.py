from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from skillpaths import add

add("oscar-pap-clinical-interpreter")
import align_clocks as ac  # noqa: E402
import compute_ned_ifl as ned  # noqa: E402
import edf  # noqa: E402
import parse_resmed_edf as pr  # noqa: E402


def write_edf(path: Path, start: datetime, rec_s: float, signals: dict, annotations=None):
    """Tiny EDF(+) writer: signals = {label: (unit, fs, np.array physical, pmin, pmax)}."""
    labels = list(signals)
    if annotations is not None:
        labels.append("EDF Annotations")
    ns = len(labels)
    n_rec = 1
    for lab in signals:
        unit, fs, x, *_ = signals[lab]
        n_rec = max(n_rec, int(np.ceil(len(x) / (fs * rec_s))))
    spr = [int(signals[l][1] * rec_s) for l in signals] + ([60] if annotations is not None else [])
    h = f"{'0':<8}{'X':<80}{'Startdate X':<80}{start:%d.%m.%y}{start:%H.%M.%S}{256 * (ns + 1):<8}{'EDF+C' if annotations is not None else '':<44}{n_rec:<8}{rec_s:<8g}{ns:<4}"
    fields = [labels, [signals[l][0] if l in signals else "" for l in labels]]
    sh = "".join(f"{l:<16}" for l in labels) + "".join(f"{'':<80}" for _ in labels)
    sh += "".join(f"{u:<8}" for u in fields[1])
    pmins = [signals[l][3] if l in signals else -1 for l in labels]
    pmaxs = [signals[l][4] if l in signals else 1 for l in labels]
    sh += "".join(f"{v:<8g}" for v in pmins) + "".join(f"{v:<8g}" for v in pmaxs)
    sh += "".join(f"{-32768:<8}" for _ in labels) + "".join(f"{32767:<8}" for _ in labels)
    sh += "".join(f"{'':<80}" for _ in labels) + "".join(f"{n:<8}" for n in spr) + "".join(f"{'':<32}" for _ in labels)
    body = bytearray()
    for r in range(n_rec):
        for lab, k in zip(labels, spr):
            if lab == "EDF Annotations":
                tal = f"+{r * rec_s:g}\x14\x14\x00".encode()
                if r == 0:
                    for on, du, txt in annotations:
                        tal += f"+{on:g}\x15{du:g}\x14{txt}\x14\x00".encode()
                body += tal.ljust(k * 2, b"\x00")[: k * 2]
            else:
                unit, fs, x, pmin, pmax = signals[lab]
                seg = np.zeros(k)
                chunk = x[r * k:(r + 1) * k]
                seg[: len(chunk)] = chunk
                dig = np.round((seg - pmin) / (pmax - pmin) * 65535 - 32768).astype("<i2")
                body += dig.tobytes()
    path.write_bytes(h.encode() + sh.encode() + bytes(body))


def test_edf_roundtrip_and_annotations(tmp_path):
    x = np.sin(np.linspace(0, 20, 1500))
    p = tmp_path / "20200227_010203_BRP.edf"
    write_edf(p, datetime(2020, 2, 27, 1, 2, 3), 60, {"Flow.40ms": ("L/s", 25, x, -2, 2)})
    e = edf.read_edf(p)
    assert e.start == datetime(2020, 2, 27, 1, 2, 3)
    assert np.allclose(e.signals["Flow.40ms"].data[:1500], x, atol=1e-3)
    q = tmp_path / "20200227_010158_EVE.edf"
    write_edf(q, datetime(2020, 2, 27, 1, 1, 58), 60, {}, annotations=[(120, 17, "Central Apnea"), (300, 0, "Arousal")])
    a = edf.read_edf(q).annotations
    assert (120.0, 17.0, "Central Apnea") in a and (300.0, 0.0, "Arousal") in a


def test_session_files_skip_byte_identical_duplicates(tmp_path):
    for name in ("20200227_010203_BRP.edf", "20200227_010203_BRP 2.edf", "20200228_020000_BRP 2.edf"):
        write_edf(tmp_path / name, datetime(2020, 2, 27), 60, {"Flow.40ms": ("L/s", 25, np.zeros(1500), -2, 2)})
    names = [p.name for p in pr.session_files(tmp_path, "BRP")]
    assert names == ["20200227_010203_BRP.edf", "20200228_020000_BRP 2.edf"]
    assert pr.cpap_date(datetime(2020, 2, 27, 1, 2)) == "2020-02-26"


def _breaths(shape: str, n=60, fs=25):
    out = []
    for _ in range(n):
        t = np.linspace(0, 1, int(1.6 * fs), endpoint=False)
        if shape == "sine":
            insp = np.sin(np.pi * t)
        elif shape == "scooped":       # peak early, deep mid-inspiratory dip
            insp = np.sin(np.pi * t) * (1 - 0.8 * np.exp(-((t - 0.5) ** 2) / 0.01))
        else:                           # flat Starling plateau
            insp = np.clip(1.6 * np.sin(np.pi * t), 0, 1)
        exp_ = -0.8 * np.sin(np.pi * np.linspace(0, 1, int(2.4 * fs), endpoint=False))
        out.append(np.r_[insp * 0.5, exp_ * 0.5])
    return np.concatenate(out)


def test_ned_separates_breath_shapes():
    s = ned.summarize(ned.breath_metrics(_breaths("sine")))
    c = ned.summarize(ned.breath_metrics(_breaths("scooped")))
    f = ned.summarize(ned.breath_metrics(_breaths("flat")))
    assert s["ned_median"] < 5 and s["pct_flat_plateau"] == 0
    assert c["ned_median"] > 60 and c["pct_ned_severe_ge60.5"] > 90
    assert f["ned_median"] < 10 and f["pct_flat_plateau"] > 90


def test_csr_cycle_length_recovers_period():
    t = np.arange(0, 1800, 2.0)
    mv = 6 + 4 * np.sin(2 * np.pi * t / 70)
    assert abs(ned.csr_cycle_length(mv) - 70) <= 2
    assert ned.csr_cycle_length(np.full(900, 6.0)) is None


def test_align_flags_one_hour_shift_and_ok():
    tz = "America/New_York"
    T = lambda s: pd.Timestamp(s).tz_localize(tz)  # noqa: E731
    oura = [(T("2020-03-15 00:00"), T("2020-03-15 08:00"))]
    good = [(T("2020-03-15 01:00"), T("2020-03-15 07:00"))]
    late = [(T("2020-03-14 23:00"), T("2020-03-15 00:30"))]   # PAP clock 1 h behind
    assert ac.best_lag(good, oura)["flag"] == "ok"
    r = ac.best_lag(late, oura)
    assert r["flag"] == "probable_1h_shift" and r["lag_min"] == 60
    assert ac.best_lag([], oura)["flag"] == "no_data"


# --- regression tests for the 2020-12-07 fixes ---------------------------------------------
from types import SimpleNamespace  # noqa: E402

import pandas as pd  # noqa: E402
import pytest  # noqa: E402


def test_pct_near_max_counts_ceiling_contact():
    p = np.array([8.0, 9.0, 9.6, 10.0, 10.0])
    assert pr.pct_near_max(p, 10.0) == 60.0          # 9.6, 10, 10 within 0.5 cmH2O
    assert pr.pct_near_max(p, 10.0, tol=0.0) == 40.0
    assert pr.pct_near_max(p, None) is None
    assert pr.pct_near_max(p, float("nan")) is None
    assert pr.pct_near_max(np.array([]), 10.0) is None


def _str(days, start=datetime(2020, 2, 21, 12)):
    return SimpleNamespace(signals={"Date": SimpleNamespace(data=np.asarray(days, float))},
                           n_records=len(days), start=start)


def test_str_record_index_uses_date_signal_across_a_gap():
    e = lambda d: (datetime.fromisoformat(d).date() - pr.EPOCH).days  # noqa: E731
    s = _str([e("2020-02-21"), e("2020-02-22"), e("2020-02-25"), e("2020-02-26")])  # gap 22-23
    assert pr.str_record_index(s, "2020-02-25") == 2   # start+i would wrongly give 4
    assert pr.str_record_index(s, "2020-02-23") is None
    assert pr.str_record_index(s, "2020-03-01") is None


def test_str_record_index_falls_back_to_start_plus_i():
    s = SimpleNamespace(signals={}, n_records=3, start=datetime(2020, 2, 21, 12))
    assert pr.str_record_index(s, "2020-02-23") == 2
    assert pr.str_record_index(s, "2020-02-24") is None
    assert pr.str_record_index(s, "2020-02-20") is None


def test_read_header_span_century_rule(tmp_path):
    x = np.zeros(100)
    old = tmp_path / "old.edf"
    write_edf(old, datetime(1999, 5, 1, 22, 0, 0), 60, {"Flow.40ms": ("L/s", 25, x, -2, 2)})
    a, b = pr.read_header_span(old)
    assert a == datetime(1999, 5, 1, 22, 0, 0) and (b - a).total_seconds() == 60
    new = tmp_path / "new.edf"
    write_edf(new, datetime(2020, 3, 1, 22, 0, 0), 60, {"Flow.40ms": ("L/s", 25, x, -2, 2)})
    assert pr.read_header_span(new)[0].year == 2020


def test_align_clocks_edf_requires_datalog(capsys):
    with pytest.raises(SystemExit) as ex:
        ac.main(["--source", "edf"])
    assert ex.value.code == 2
    assert "--datalog is required" in capsys.readouterr().err


def test_localize_span_ambiguous_fall_back_keeps_elapsed():
    tz = "America/New_York"
    a, b = ac.localize_span(pd.Timestamp("2020-11-01 01:30"), pd.Timestamp("2020-11-01 03:30"), tz)
    assert a.utcoffset() == pd.Timedelta(hours=-4)          # first (EDT) occurrence
    assert b - a == pd.Timedelta(hours=2)                     # true elapsed, not wall-clock 3 h
    a2, _ = ac.localize_span(pd.Timestamp("2020-03-08 02:30"), pd.Timestamp("2020-03-08 04:00"), tz)
    assert a2.hour == 3                                       # spring-forward gap shifts forward


def test_movavg_pads_with_edge_values():
    x = np.full(50, 5.0)
    for n in (3, 4, 25):
        y = ned._movavg(x, n)
        assert y.shape == x.shape and np.allclose(y, 5.0)
    r = ned._movavg(np.arange(10.0), 3)
    assert r[0] == pytest.approx((0 + 0 + 1) / 3) and r[-1] == pytest.approx((8 + 9 + 9) / 3)


# --- edge cases: unfinished files, missing settings, gaps, DST ------------------------------
def test_header_span_infers_unknown_record_count(tmp_path):
    p = tmp_path / "x.edf"
    write_edf(p, datetime(2020, 3, 1, 22), 60, {"Flow.40ms": ("L/s", 25, np.zeros(25 * 180), -2, 2)})
    raw = bytearray(p.read_bytes())
    raw[236:244] = b"-1      "  # the recorder never closed the file
    p.write_bytes(bytes(raw))
    a, b = pr.read_header_span(p)
    assert (b - a).total_seconds() == 180 == edf.read_edf(p).duration_s


def test_str_settings_missing_or_nan_signals(monkeypatch):
    sig = lambda v: SimpleNamespace(data=np.array([v]))  # noqa: E731
    e = float((datetime(2020, 2, 21).date() - pr.EPOCH).days)
    s = SimpleNamespace(n_records=1, start=datetime(2020, 2, 21, 12), signals={
        "Date": sig(e), "Mode": sig(np.nan), "S.Mask": sig(np.nan), "S.AS.MaxPress": sig(np.nan),
        "S.EPR.Level": sig(2.0), "Leak.95": sig(np.nan)})
    monkeypatch.setattr(pr, "read_edf", lambda _: s)
    out = pr.str_settings(Path("STR.edf"), "2020-02-21")
    assert all(out[k] is None for k in ("mode", "mask", "pressure_max", "epr_enabled", "str_leak95_lpm"))
    assert out["epr_level"] is None  # enable flag unknown: the effective level is unknown, not 0
    s.signals["S.EPR.EPREnable"] = sig(0.0)
    assert pr.str_settings(Path("STR.edf"), "2020-02-21")["epr_level"] == 0.0


def test_csr_cycle_length_ignores_nan_gaps():
    mv = 6 + 4 * np.sin(2 * np.pi * np.arange(0, 1800, 2.0) / 70)
    mv[100:130] = np.nan
    assert abs(ned.csr_cycle_length(mv) - 70) <= 2
    assert ned.csr_cycle_length(np.full(900, np.nan)) is None


def test_localize_wall_handles_dst_edges():
    tz = "America/New_York"
    a, b = ac.localize_wall("2020-11-01 01:40", "2020-11-01 01:10", tz)  # wall clock steps back overnight
    assert b - a == pd.Timedelta(minutes=30)
    a, b = ac.localize_wall("2020-03-08 02:30", "2020-03-08 04:00", tz)
    assert a.hour == 3 and b > a
    aware = pd.Timestamp("2020-03-15 05:00", tz="UTC")
    assert ac.localize_wall(aware, aware + pd.Timedelta(hours=1), tz)[0] == aware


def test_best_lag_small_range_and_empty_spans():
    T = lambda s: pd.Timestamp(s, tz="America/New_York")  # noqa: E731
    oura = [(T("2020-03-15 00:00"), T("2020-03-15 08:00"))]
    good = [(T("2020-03-15 01:00"), T("2020-03-15 07:00"))]
    r = ac.best_lag(good, oura, max_lag=32)
    assert r["flag"] == "ok" and r["best_lag_min"] == 0
    assert ac.best_lag([(good[0][0], good[0][0])], oura)["flag"] == "no_data"
    assert ac.best_lag([(pd.NaT, pd.NaT)], oura)["flag"] == "no_data"


def test_runs_split_opposite_shifts():
    row = lambda d, lag: {"cpap_date": d, "flag": "probable_1h_shift", "lag_min": lag}  # noqa: E731
    out = ac.runs([row("2020-03-08", 60), row("2020-03-09", 60), row("2020-03-10", -60)])
    assert [(r["lag_min"], r["nights"]) for r in out] == [(60, 2), (-60, 1)]
