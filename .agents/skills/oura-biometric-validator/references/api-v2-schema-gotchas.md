# Oura API v2: schema gotchas

Status legend:
- **[verified YYYY-MM-DD]**: checked against this project's cache or a live call.
- **[user spec, unverified]**: stated in the user-supplied spec and not independently checked.

## 1. Resolution: 5-min API vs 30-s app
- `sleep_phase_5_min` codes: **1 = deep, 2 = light, 3 = REM, 4 = awake** [verified; `audit_oura_schema.py` window permutation test]. Some records also carry `sleep_phase_30_sec` and `app_sleep_phase_5_min`.
- The 5-min string does **not** reproduce the scalar durations exactly; the scalars come from the 30-s staging.
  - Per-stage gaps of 10–30 min are common; only a minority of nights fall within ±300 s on both deep and awake (`audit_oura_schema.py` reports the counts).
  - `count('4')` also includes in-period wake that `awake_time` may leave out.
- So a per-night miss is an aggregation gap, not a mis-encoding. Judge encoding at window level (`dataset_mapping.encoding_confirmed`), where an inverted 1↔4 mapping produces an error several times larger.
- `movement_30_sec` is one character per 30 s: 1 = no motion … 4 = high motion [user spec, unverified]. Use it as a restlessness covariate only.
- `heart_rate` and `hrv` are `{timestamp, interval: 300, items[]}`. `items` can contain `null` (PPG dropout). The HR series typically starts at `bedtime_start`, and the hypnogram can be one bin shorter than the HR series [verified].
- Timestamp every bin as `timestamp + i * interval`. Arrays don't start on :00/:05, so re-grid them before joining other 5-min data (`load_oscar.oura_epochs`).

## 2. Record types and duplicates
- `long_sleep` is primary. `sleep` and `late_nap` are naps (keep them as a covariate). Drop `rest` and `deleted`.
- Two `long_sleep` records on one `day` (it happens): keep the longer one and note it [verified].
- Oura assigns a night to the wake-up `day`. Behaviour on day t−1 maps to sleep on day t (references/data-access-and-preprocessing.md, rule 4).

## 3. `sleep_analysis_reason` and `bedtime_edit`
- Values seen: `foreground_sleep_analysis`, `background_sleep_analysis`, `background_created_foreground_updated`, and `bedtime_edit` [verified; counts from `audit_oura_schema.py`].
- When `bedtime_edit` appears, the user has moved the sleep window: arrays and scalars may be truncated or shifted [user spec, unverified]. Re-fetch the trailing 3–7 days (`sync_since_last(lookback_days=7)`). Re-derive every bin time from the new `timestamp`, and never reuse cached array offsets.
- Oura also revises recent nights without an edit, which is why routine syncs re-pull 3 days.

## 4. Changepoints
- **`sleep_algorithm_version`:** check the version on every pull (`audit_oura_schema.py`). Never pool across a change.
- **`ring_configuration`:** this endpoint returns a snapshot, so compare across fetch files. It reports hardware type, firmware and set-up date. A firmware change is a changepoint for HRV and staging.
- **OSSA 2.0** (the Gen 3+ staging algorithm, 2021) moved Deep and REM baselines when it launched [user spec, unverified]. Treat any future algorithm release the same way.
- **UTC offset** in `bedtime_start`:
  - ±1 h jumps are DST.
  - Larger jumps are travel; match them to the travel windows in SUBJECT_ACTIVE §2.

## 5. Ranges, sync and wear
- `end_date` is exclusive for some endpoints (`sleep`, `daily_activity`) and inclusive for others. The project MCP normalizes every range to end-inclusive [verified, project MCP].
- A missing day today usually means the ring hasn't synced through the app yet. Note it; it's not an error.
- **Sync vs wear:** `daily_activity.non_wear_time` ≥ 18 h means not worn. Less means worn with no sleep record. A dead battery shows as a gap in `ring_battery_level`.
- `daily_spo2`: read only for gen3+ hardware and TST > 3 h. Even then it's Tier 3.

## 6. Authentication
- OAuth2 (authorization code + PKCE) is the supported path. A User-Agent header is required. HTTP 403 means an expired membership or a missing scope [verified, project client].
- Personal Access Tokens were deprecated in Dec 2025 [user spec, unverified].
- Secrets live in `.oura/` (0600, gitignored). Never paste a client secret into chat.

## 7. Caching rule (MCP vs REST)
- **Direct REST v2 (OAuth2) pulls may be cached** to `./.oura_cache/`. Caching is append-only and newest-fetch-wins by `id`. The project's `oura` MCP server is a local REST v2 client, so its cache is in scope.
- **Payloads from the Oura-hosted MCP Server must stay in memory only.** Never write them to disk or to the cache (Oura API Agreement clause 3(m) [user spec, unverified]). If an Oura-hosted MCP tool is ever added to this workspace, process its output in the session and compute from memory.
