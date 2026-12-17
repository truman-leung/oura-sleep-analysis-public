# PAP manufacturer algorithms and the ResMed SD-card file guide

> Numbers below are as stated in the user-supplied architecture doc (2026-12-07). Check the entry's metadata_status in evidence_registry.json before citing; claims were not checked against full text. `[NO-KEY]` marks a claim with no registry entry yet: treat it as unverified and do not cite it until a researcher run adds one.

Identify the manufacturer and model before reading any metric, and note whether an oximeter was attached (the subject's device is recorded in local context, never here).

## Cross-manufacturer differences [NO-KEY: vendor documentation summarised in the paste]
| | ResMed (AirSense 10/11, AirCurve) | Philips (DreamStation 1/2, System One) | Löwenstein (prisma) |
|---|---|---|---|
| SD format | Open EDF: BRP, PLD, EVE, CSL, SAD, STR | Proprietary binary | JSON + XML + WMEDF |
| Ventilation estimate | RMS of filtered flow vs a 5-min baseline | Weighted peak flow vs a 4-min baseline | Proprietary |
| OA vs CA | Forced oscillation (~1 cmH2O, 4–5 Hz, from ~4 s into the apnea); defaults to CA if leak is high | Pressure pulse + recovery-breath size | Forced oscillation |
| Flow limitation | 0–1 score, proactive; AutoSet for Her more FL-sensitive | Shape features over several breaths; more reactive | Standard or dynamic APAP |
| Leak | **Unintentional** leak (vent subtracted); large-leak working cutoff **24 L/min**; reports **P95** | **Total** leak (vent + unintentional); **24 L/min does NOT apply**; reports **P90** | Brand-specific |
| Expiratory relief | **EPR** 1–3 cmH2O for the whole expiration (end-expiratory pressure not preserved) | C-Flex preserves end-expiratory pressure; C-Flex+/A-Flex/P-Flex do not | softPAP (3 levels) |

## ResMed EDF files (AirSense 10)
| File | Rate | Signals / content |
|---|---|---|
| `*_BRP.edf` | 25 Hz | `Flow.40ms` (L/s, inspiration positive), `Press.40ms` (cmH2O), `Crc16` |
| `*_PLD.edf` | 0.5 Hz | `MaskPress.2s`, `Press.2s`, `EprPress.2s` (cmH2O); `Leak.2s` in **L/s → ×60 for L/min**; `RespRate.2s` (bpm); `TidVol.2s` (L); `MinVent.2s` (L/min); `Snore.2s`; `FlowLim.2s` (0–1) |
| `*_EVE.edf` | EDF+ annotations | Labels `Obstructive Apnea`, `Central Apnea`, `Hypopnea`, `Apnea` (unclassified), `Arousal` (RERA) with onset and duration |
| `*_CSL.edf` | EDF+ annotations | Cheyne–Stokes windows |
| `*_SAD.edf` | 1 Hz | `Pulse.1s`, `SpO2.1s`; **all −1 = no oximeter attached** |
| `STR.edf` | 1 record/day starting at noon | Daily summary + `S.*` settings (Mode, S.AS.Min/MaxPress, S.EPR.EPREnable/Level, S.Mask, …), Leak.95 etc. |

Gotchas:
- **STR keeps the last EPR level when EPR is disabled.** The effective level is 0 if `S.EPR.EPREnable` = 0.
- `" 2.edf"` files are **byte-identical copies** (checked). Skip them when the original exists.
- File names and EDF start times are the **device clock**. DST and drift are not corrected (see oximetry_reconciliation.md).
- Zero-length BRP files are blower blips, not sessions.
- Percentiles from raw 2-s PLD samples can differ from STR's or OSCAR's own aggregation: leak P95 can differ by several L/min while % time >24 L/min matches exactly. AHI and CAI cross-check against OSCAR.
