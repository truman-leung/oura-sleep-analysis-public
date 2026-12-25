# Oura MCP server — short design (approved 2026-12-07)

**Intent:** Let Claude pull the user's Oura Ring data directly, caching raw JSON so the Python analysis protocol in `AGENTS.md` runs reproducibly.

**Goals:** OAuth2 sign-in once, auto token refresh; fetch any `/v2/usercollection/*` endpoint over any date range with pagination; write timestamped raw JSON to `./.oura_cache/`; one-call sync of all AGENTS.md endpoints.
**Non-goals:** analysis inside the server (lives in `./scripts/`), webhooks, multi-user support.
**Anti-goals:** secrets or tokens in git or chat logs; caching that silently overwrites prior pulls.

**Constraints:** Oura PATs were deprecated Dec 2025 — OAuth2 authorization-code flow only (authorize `https://cloud.ouraring.com/oauth/authorize`, token `https://api.ouraring.com/oauth/token`). User registers the OAuth app themselves; redirect `http://localhost:8765/callback`.

**API facts from spec review (openapi-1.43 + /docs/authentication, 2026-12-07):**
- Refresh tokens are **single-use**: persist the new pair atomically before use; serialize refreshes with a file lock (MCP server and CLI may run concurrently). Access tokens last ~30 days (`expires_in`).
- PKCE (`S256`) recommended → use it. Auth code valid 10 min. Denial returns `error=access_denied`.
- Scope lists disagree (auth page: 8 scopes; spec adds `heart_health`). Omitting `scope` requests all available scopes → omit it.
- Every request needs a non-empty `User-Agent` or may get 403. Use `oura-mcp-local/0.1`.
- 403 = expired membership or missing scope consent; 422/400 = bad params; 429 carries `Retry-After` + `X-RateLimit-*`.
- Date params are interpreted in the user's local timezone; `heartrate`/`ring_battery_level` use `start_datetime`/`end_datetime` (no documented max range → chunk defensively at 30 d). `end_date` inclusivity undocumented → verify live.
- No-date endpoints: `personal_info` (single object, no scope), `ring_configuration` (paginated list).
- `/v2/sandbox/usercollection/*` mirrors every endpoint with fake data → `sandbox=True` option for smoke tests.
- Sleep records embed 5-min `heart_rate`/`hrv` sample series, `sleep_algorithm_version` (`v1`/`v2`), and `type` incl. `deleted`; `ring_id` is deprecated (null).

**Approaches considered:**
1. *Custom Python MCP server (picked)* — matches the Python analysis stack and AGENTS.md caching rules.
2. Community Oura MCP server — no AGENTS.md-style caching; some still assume PATs.
3. No MCP, plain fetch script — works, but Claude can't pull on demand inside a session.

**Design:**
- `oura_mcp/` package run via `uv` (FastMCP, httpx). Registered project-scoped in `.mcp.json`.
- Credentials: client id/secret in `.oura/credentials.json`, tokens in `.oura/token.json` (chmod 600, gitignored). Refresh token saved on every refresh.
- `oura_mcp auth` CLI: opens browser, local callback server on :8765, state check, stores tokens.
- Tools: `auth_status`, `fetch(endpoint, start, end)`, `sync_all(start, end)`. Heart rate chunked by datetime windows. Cache file: `.oura_cache/<endpoint>/<start>_<end>__<fetched_utc>.json` with request metadata + `data` list.

**Left to the builder:** chunk sizes, retry/backoff on 429, exact tool return summaries.
