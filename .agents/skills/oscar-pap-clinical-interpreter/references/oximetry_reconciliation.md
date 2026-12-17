# Oximetry and multi-device clock reconciliation

> Numbers below are as stated in the user-supplied architecture doc (2026-12-07). Check the entry's metadata_status in evidence_registry.json before citing; claims were not checked against full text. `[NO-KEY]` marks a claim with no registry entry yet: treat it as unverified and do not cite it until a researcher run adds one.

## Oximetry triangulation
- Compare PAP AHI with ODI (3% and 4%), mean and nadir SpO2, and TST90 from a continuous recording oximeter (Wellue O2Ring/O2Ring-S, EMAY SleepO2, Contec CMS50) [NO-KEY]. These can catch brief REM desaturations that flow-only AHI misses.
- **No oximeter attached** (SAD all −1)? The Oura API gives SpO2 only as a nightly average, so per-event desaturations are **not observable**. Say so whenever they're relevant.

## Clocks
- **Oura:** absolute timestamps with ISO offsets (phone time).
- **ResMed:** naive device-clock local time. It can drift, and its DST handling is device-specific.
- **Oximeters:** synced to the phone or PC at upload.
- Always run `align_clocks.py` before overlaying events on Oura stages.

## Checking for a PAP clock offset after DST
- **Method** (`align_clocks.py`, containment test): the share of CPAP mask-on minutes falling inside Oura in-bed periods, at lag 0 vs ±60 min. With correct clocks, mask-on sits almost entirely inside in-bed time.
- **Reading it:** nights flagged `probable_1h_shift` (lag +60 fits better) after a DST date mean the device clock stayed an hour off. An upstream export's own DST fix may cover only a few hours.
- **Fix:** set `cpap_clock_fix_from` in `subject.local.json`; `scripts/load_oscar.py` then adds +60 min (`CLOCK_FIX`). Raw EDF stays in device time. The subject's result is in context/cpap_oscar.md §5.
- **Until resolved:** treat epoch-level CPAP×Oura findings on affected nights as provisional. Nightly (date-level) joins are unaffected.
