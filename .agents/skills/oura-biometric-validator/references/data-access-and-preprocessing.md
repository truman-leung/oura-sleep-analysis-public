# Oura data access, preprocessing and sensor validity (moved from AGENTS.md)

Verbatim from AGENTS.md §3 and the §4 sensor hierarchy (moved 2026-12-09 when AGENTS.md became a router). Section numbers refer to the old AGENTS.md; the routing, firewall and citation gate are still in AGENTS.md.

## 3. Data Access & Oura API v2 / MCP Hygiene
Retrieve data through the configured Oura MCP server or live Oura API v2 endpoints (`/v2/usercollection/*`). CPAP data for the APAP trial comes from the local OSCAR export (context/cpap_oscar.md §5), not an API. Local, non-API sources:
- **OSCAR compiled export:** `compiled_OSCAR_for_oura_agent/`, loaded via `scripts/load_oscar.py`.
- **Raw ResMed SD card:** `~/Documents/OSCAR_Data/Profiles/<profile>/ResMed_<serial>/Backup/` (STR.edf + DATALOG EDFs), read via the `oscar-pap-clinical-interpreter` scripts.
- **SnoreLab reports:** `data/snorelab.csv` (one row per Oura wake day: score, loud snoring, BreathFlow, partial), transcribed from the user's emailed reports; read via `build_nightly.snorelab_reports`. Gitignored.
- **Apple Health export:** `data/apple_health/export.xml` (gitignored), loaded via `scripts/load_apple_health.py` (nightly tables per device; never pooled). `scripts/device_bridge.py` decides which metrics can be put on Oura's scale (nights worn with both devices, limits of agreement) and flags device switches with no overlap; `scripts/history_timeline.py` writes the multi-year timeline (`reports/history_timeline.html`) with within-device change detection. Stage minutes, efficiency and HRV (SDNN vs RMSSD) are never bridged.
- **Clinical document compilation:** `sleep_clinical_compilation.json` (the subject's clinical documents), loaded via `scripts/load_clinical.py` (context/clinical_history.md §8). It contains identifiers: keep it local.

### Primary Endpoints
- `sleep` (detailed sleep periods — **primary source** for nocturnal physiology, continuity, and staging)
- `daily_sleep` (composite sleep score and contributors)
- `daily_readiness` (readiness score, `temperature_deviation`, `temperature_trend_deviation`, contributors)
- `daily_activity` (active/total calories, steps, intensity minutes, `sedentary_time`, `non_wear_time`)
- `workout` & `session` (discrete exercise bouts and guided/unguided sessions)
- `enhanced_tag` (user-logged tags and notes; prefer over legacy `tag`, which is deprecated; parse for the MAD setting `mm`, adherence, the medication and habit tags listed in SUBJECT_ACTIVE §3, and the subjective ratings `Groggy 1–5`, `Energy 1–5` and `ESS <n>` (`build_nightly.parse_ratings`))
- `daily_stress` & `daily_resilience` (daytime physiological stress/recovery and longitudinal resilience)
- `rest_mode_period` (illness/recovery mode windows — critical confounder flag)
- `sleep_time` (Oura circadian bedtime window recommendations)
- `heartrate` & `daily_spo2` (pull `heartrate` when computing intraday HR nadir timing; pull `daily_spo2` only to check for severe outliers, never to validate airway patency. Exception: its `breathing_disturbance_index` is tracked as an exploratory Tier 3 MAD metric (`bdi`), never as evidence of patency)

### Mandatory Preprocessing & Schema Guardrails
1. **Cache per session (REST only):** Save raw JSON to `./.oura_cache/` (gitignored) with fetch timestamps **only** for personal data pulled through direct REST API v2 with OAuth2. The project's `oura` MCP tool is such a client: a local OAuth2 + PKCE REST v2 wrapper. Personal Access Tokens were deprecated in Dec 2025 `[user spec, unverified]`. **Never write payloads from the Oura-hosted MCP Server to disk**; process them in memory only (Oura API Agreement clause 3(m) `[user spec, unverified]`).
   - Refresh with the `oura` MCP tool `sync_since_last(lookback_days=3)` (re-pulls the last few days because Oura revises recent nights); use `fetch`/`sync_all` only for explicit backfills. The cache is append-only — never edit or delete raw files.
   - **After every sync, run `scripts/checkin.py` and pass its tag reminders, cache gaps, schema flags and context-sync status to the user** (tags: missing `Groggy`, `Energy`, `MAD <n>mm` or weekly `ESS` tags in the last 7 days).
   - Load data in Python only via `scripts/load_cache.py` → `load(endpoint) -> DataFrame` (merges all files, newest-fetch-wins dedup by `id`, or by `(timestamp, source)` for heartrate/battery; ignores `_sandbox/`).
   - Oura's own `end_date` is exclusive for some endpoints; the MCP normalizes every range to be end-inclusive.
2. **Filter `sleep` by `type == "long_sleep"`:** Multiple records can exist for the same `day` (naps, rest periods, fragmented sleep). Compute nightly sleep, HRV, RHR, and awake-time baselines strictly on `long_sleep` sessions. Retain `sleep` / `late_nap` records in a separate `naps` covariate table.
3. **Prefer raw physiological metrics over composite scores:** Treat Oura's 0–100 `score` fields as secondary summaries. Anchor statistical analysis on underlying variables: `average_hrv`, `lowest_heart_rate`, `average_heart_rate`, `awake_time`, `efficiency`, `total_sleep_duration`, `restless_periods`, `bedtime_start`, `bedtime_end`, `latency`, `deep_sleep_duration`, `rem_sleep_duration`, `average_breath`, `temperature_deviation`, and `active_calories`.
4. **Enforce strict temporal day-lag alignment:** Oura assigns a nocturnal `sleep` record to the calendar `day` of wake-up (`day = t`).
   - Daytime behaviors, workouts, stressors, evening medications/supplements, and pre-bed device/nasal-spray tags from calendar day `t - 1` precede and influence sleep on `day = t` (e.g., a device worn the night of Monday → Tuesday maps to Oura `day` = Tuesday). Exception: tags logged on waking about the night just ended (the `MAD <n>mm` tags) already carry the Oura `day` as `start_day` — always check a tag's `start_time` against `bedtime_end` before choosing the lag.
   - Nocturnal recovery on `day = t` precedes and influences daytime activity/stress and morning grogginess on `day = t`.
   - Always verify lag direction in code before joining `sleep` with `daily_activity`, `workout`, `enhanced_tag`, or external logs (e.g., SnoreLab exports).
5. **Schema hygiene and `bedtime_edit` mutability:** run `oura-biometric-validator`'s `audit_oura_schema.py` on every pull.
   - Primary nightly baselines use `type == "long_sleep"` only; store naps separately.
   - Inspect `sleep_analysis_reason`. When `bedtime_edit` appears, re-fetch the trailing 3–7 days.
   - Align `heart_rate.items`, `hrv.items` and `sleep_phase_5_min` by `timestamp + i * interval` (the series' own ISO-8601 timestamp), never by array index.
   - Treat `sleep_algorithm_version`, `ring_configuration` (`hardware_type`, `firmware_version`) and UTC-offset shifts as structural changepoints.
6. **Audit data quality, exclusions, and sync state:**
   - Missing `sleep` or `daily_readiness` for today typically indicates the ring has not yet synced via the Oura mobile app. Note this without erroring.
   - Automatically tag every night with its regime label from `SUBJECT_ACTIVE.md` §2 and explicit exclusion flags (`is_apap_trial`, `is_dise_window`, `is_travel`, `is_post_travel_washout`, `is_mad_adaptation`, `is_rest_mode`).
   - Inspect ISO-8601 UTC offsets in `bedtime_start` / `bedtime_end` to verify travel and timezone shifts programmatically.
   - Flag nights with high `non_wear_time`, missing HRV/HR intervals, or `sleep_algorithm_version` transitions before running longitudinal comparisons.
   - Note that API `average_hrv` / `lowest_heart_rate` values can differ slightly from Oura app UI summaries due to aggregation differences; compare API-to-API consistently.

---

## 4. Physiological Framework & Analytical Priorities

### Subject-Calibrated Sensor Validity Hierarchy
- **Tier 1 (High Validity — Primary Analytical Targets):** Nocturnal HRV (`average_hrv` / RMSSD), nocturnal resting heart rate (`lowest_heart_rate`, `average_heart_rate`), HR nadir timing, awake time (`awake_time`), sleep efficiency (`efficiency`), Total Sleep Time (TST), sleep timing (`bedtime_start`, `bedtime_end`, sleep midpoint), skin temperature deviation (`temperature_deviation`), and respiratory rate (`average_breath`).
- **Tier 2 (Within-Subject Relative Trends Only):** Sleep architecture (`deep_sleep_duration`, `rem_sleep_duration`, `light_sleep_duration`) and `latency`. Oura staging can disagree sharply with PSG for this subject (SUBJECT_ACTIVE §1), so treat stage durations and `% of TST` strictly as rolling multi-week relative shifts within the same algorithm version, never as absolute PSG staging.
- **Tier 3 (Low Sensitivity / Contextual Only):** Oura composite scores (0–100) and `daily_spo2` (non-discriminative for lean UARS airway resistance).
