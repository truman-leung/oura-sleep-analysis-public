"""Minimal, dependency-free EDF / EDF+ reader (numpy only).

Enough for ResMed SD-card files: BRP (25 Hz flow/pressure), PLD (0.5 Hz
leak/pressure/FL...), SAD (oximetry), STR (daily summary) and the EDF+
annotation files EVE (events) and CSL (Cheyne-Stokes windows).
Spec: https://www.edfplus.info/specs/edf.html and edfplus.html
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np


@dataclass
class Signal:
    label: str
    unit: str
    fs: float               # samples per second
    data: np.ndarray        # physical units


@dataclass
class EDF:
    path: Path
    start: datetime         # device clock, naive local time
    record_seconds: float
    n_records: int
    signals: dict[str, Signal] = field(default_factory=dict)
    annotations: list[tuple[float, float, str]] = field(default_factory=list)  # (onset_s, dur_s, text)
    header_text: str = ""

    @property
    def duration_s(self) -> float:
        return self.n_records * self.record_seconds


def _f(b: bytes) -> str:
    return b.decode("latin-1").strip()


_TAL = re.compile(rb"([+-]\d+(?:\.\d+)?)(?:\x15(\d+(?:\.\d+)?))?\x14(.*?)\x00", re.S)


def _parse_tal(raw: bytes) -> list[tuple[float, float, str]]:
    out = []
    for m in _TAL.finditer(raw):
        onset = float(m.group(1))
        dur = float(m.group(2)) if m.group(2) else 0.0
        texts = [t for t in m.group(3).split(b"\x14") if t]
        for t in texts:
            out.append((onset, dur, t.decode("latin-1")))
    return out


def read_edf(path: str | Path) -> EDF:
    path = Path(path)
    raw = path.read_bytes()
    h = raw[:256]
    start_date, start_time = _f(h[168:176]), _f(h[176:184])
    dd, mm, yy = (int(x) for x in start_date.split("."))
    hh, mi, ss = (int(x) for x in start_time.split("."))
    year = 2000 + yy if yy < 85 else 1900 + yy
    start = datetime(year, mm, dd, hh, mi, ss)
    header_bytes = int(_f(h[184:192]))
    n_records = int(_f(h[236:244]))
    rec_dur = float(_f(h[244:252]))
    ns = int(_f(h[252:256]))
    sh = raw[256:header_bytes]

    def col(offset: int, width: int) -> list[str]:
        base = offset * ns
        return [_f(sh[base + i * width: base + (i + 1) * width]) for i in range(ns)]

    labels = col(0, 16)
    units = [_f(sh[ns * 96 + i * 8: ns * 96 + (i + 1) * 8]) for i in range(ns)]
    o = ns * (16 + 80 + 8)
    pmin = [float(_f(sh[o + i * 8: o + (i + 1) * 8])) for i in range(ns)]; o += ns * 8
    pmax = [float(_f(sh[o + i * 8: o + (i + 1) * 8])) for i in range(ns)]; o += ns * 8
    dmin = [float(_f(sh[o + i * 8: o + (i + 1) * 8])) for i in range(ns)]; o += ns * 8
    dmax = [float(_f(sh[o + i * 8: o + (i + 1) * 8])) for i in range(ns)]; o += ns * 8
    o += ns * 80  # prefiltering
    nsamp = [int(_f(sh[o + i * 8: o + (i + 1) * 8])) for i in range(ns)]

    rec_len = sum(nsamp) * 2
    body = raw[header_bytes:]
    if n_records < 0:  # -1 = unknown, infer
        n_records = len(body) // rec_len
    n_records = min(n_records, len(body) // rec_len) if rec_len else 0
    edf = EDF(path, start, rec_dur, n_records, header_text=_f(h[8:168]))

    rec = np.frombuffer(body[: n_records * rec_len], dtype="<i2").reshape(n_records, sum(nsamp)) if rec_len else None
    pos = 0
    for i in range(ns):
        k = nsamp[i]
        if labels[i] == "EDF Annotations":
            chunk = body[: n_records * rec_len]
            for r in range(n_records):
                seg = chunk[r * rec_len + pos * 2: r * rec_len + (pos + k) * 2]
                edf.annotations.extend(_parse_tal(seg))
        else:
            dig = rec[:, pos:pos + k].reshape(-1).astype(np.float64)
            span_d = dmax[i] - dmin[i]
            gain = (pmax[i] - pmin[i]) / span_d if span_d else 1.0
            phys = (dig - dmin[i]) * gain + pmin[i]
            name = labels[i]
            while name in edf.signals:
                name += "_"
            edf.signals[name] = Signal(name, units[i], k / rec_dur if rec_dur else 0.0, phys)
        pos += k
    # drop timekeeping-only annotations (empty text) already filtered by regex
    edf.annotations = [a for a in edf.annotations if a[2].strip()]
    return edf


def time_index(edf: EDF, sig: Signal) -> np.ndarray:
    """Absolute device-clock timestamps (numpy datetime64[ms]) for each sample."""
    n = len(sig.data)
    t0 = np.datetime64(edf.start, "ms")
    return t0 + (np.arange(n) * (1000.0 / sig.fs)).astype("timedelta64[ms]")
