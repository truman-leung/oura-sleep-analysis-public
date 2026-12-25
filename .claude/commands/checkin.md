---
description: Sync Oura and run the post-sync check-in (tags, alerts, UARS scorecard)
---
Daily check-in. Do these in order:

1. Call the `oura` MCP tool `sync_since_last` with `lookback_days=3`.
2. Run `uv run python scripts/checkin.py`.
3. Relay the result briefly and in plain language:
   - tag reminders: list each missing tag and its day;
   - alerts: any JAW ALERT, schema flags that need action, and a context sync that is not OK;
   - the `uars` scorecard: the gate line first (setting, main-test nights out of 14 (the gate), clean and total steady nights, adapting nights, power label), then
     symptoms, continuity, autonomic and direction. Repeat the "not interpretable yet" caveat whenever it appears;
   - the `factors` attribution line: how much of the awake and lowest-HR shift is explained by time in bed,
     bedtime, and 2-day activity vs. the unexplained residual (never call the residual a proven MAD effect—it
     bundles MAD with seasonal/recovery/noise variance), plus the matched-day jet-lag residual check whenever shown.
   - the `latent` line: median adjusted z (+ = worse) for each frozen factor and each domain composite on the current
     step, with the power label. Name a factor by its top loadings (`latent_factors.py` prints them); a `?` marks an
     unstable factor, and then the domains lead. Never read it as efficacy before 14 main-test nights.
   - the `weekly` line: each 7-night device week against same-size pre-device weeks (+ = worse; the share is how many
     of those weeks were at least as good). Say whether the latest week differs from the one before. An unusual week
     means something shifted, not that the device did it; season, travel recovery and activity are not removed.
   - the `weekly watch` line: latest week / clean baseline / same month last year. Mention only what stands out. One
     earlier season is a rough check, and these metrics were picked after seeing device nights: leads, not evidence.

Don't run the heavy trial reports (`mad_trial.py`, `stage_check.py`, `regime_compare.py`) unless the user
asks, or a JAW ALERT or a red-flag trigger appears. A jaw alert is a factual match with the trial's stop rule:
report it and suggest raising it with the dentist; never tell the user to stop or change the device.
