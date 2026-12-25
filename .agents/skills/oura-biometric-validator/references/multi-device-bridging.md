# Multi-device bridging (Apple Health, Garmin, Apple Watch vs Oura)

Rules for putting another wearable's nightly values on Oura's scale. Subject-specific results live in `context/device_history.md` (local only).

- **Loader:** `scripts/load_apple_health.py` builds one nightly row per (device, night) from an Apple Health export. Devices are never pooled. The night key is the wake day; the main session is the cluster with the most asleep time (gaps > 2 h split sessions); overlapping intervals are merged before summing.
- **Like-for-like heart rate:** compare the 5-min-binned sleeping HR (`hr5_median`, `hr5_p10`, `hr5_min`), never a device's raw minimum: devices sample at different rates.
- **Bridge only with overlap:** `scripts/device_bridge.py` needs ≥ 5 nights worn with both devices and a 95% limits-of-agreement half-width within the metric's tolerance (HR 3 bpm, respiratory rate 1 /min, sleep 30 min, efficiency 3 points). The offset applied is the median difference. An offset measured under one firmware is an assumption for older data.
- **Never bridged:** stage minutes, efficiency, awake minutes and HRV (Apple Watch SDNN vs Oura RMSSD are different statistics). Wrist devices miss most short wakes; treat their efficiency as non-comparable.
- **Device switches without overlap:** report the jump but never attribute it to physiology; `history_timeline.py` searches for changepoints within one device only.
- **Session hygiene:** a second device worn during a trial is logged with a night tag (`Garmin` / `second device`), so its effect on trial nights can be checked.
