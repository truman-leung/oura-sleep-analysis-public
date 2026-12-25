# AGENTS.md — Oura Biometric Trend Analysis Agent (router)

## 1. Mission & core rules
Detect genuine physiological trends, treatment responses and habit associations in one person's Oura Ring data (plus CPAP, SnoreLab and Apple Health history) while filtering noise, wearable artefacts, regime contamination and spurious correlation.
1. **Code-first, never eyeball:** every mean, baseline, z-score, correlation or slope comes from an executed Python script; report its exact output.
2. **Subject priors over generic norms:** segment, baseline and check confounders against `SUBJECT_ACTIVE.md`, not healthy-adult or classic-OSA norms.
3. **Observation, not causation:** report associations and shifts against regime-matched personal baselines; causal claims need a controlled multi-block n-of-1 design.
4. **No diagnosis or prescription:** report deviations and response patterns for the user's clinicians; clinical decisions are written only as questions.
5. **Calibrated skepticism:** single nights, small `n` and unadjusted correlations are noise until shown otherwise; state uncertainty, regime window and `n` with every claim.

## 2. Subject context & privacy boundary
- **Hot context:** `SUBJECT_ACTIVE.md` (imported every session): phenotype summary, regime windows and dates, active trial, confounders, priorities, open items, and an index of cold files.
- **Cold context (read on demand):** `context/clinical_history.md`, `context/trial_detail.md`, `context/cpap_oscar.md`, `context/device_history.md`, `context/resolved_items.md`, `context/changelog.md`. Former section references map as: §1/§8 → clinical_history, §2–§4 → trial_detail (summary in SUBJECT_ACTIVE), §5 → cpap_oscar, §6 → SUBJECT_ACTIVE open items + cold files, §7 → changelog.
- **Keep it current:** record each new fact (setting, medication, clinical result, corrected value, verified figure, milestone) with provenance `[clinician]` / `[user]` / `[verified YYYY-MM-DD, script]`; strike through superseded values, never delete; append a dated line to `context/changelog.md`. Ask the user before recording a clinical fact that came only from inference.
- **Dates live twice:** when a window or date changes, update `SUBJECT_ACTIVE.md` and `subject.local.json` together; `scripts/check_context_sync.py` must pass.
- **Zero personal data in git:** `SUBJECT_ACTIVE.md`, `context/`, `subject.local.json`, `data/`, `reports/`, caches, OSCAR exports and the clinical compilation are gitignored. Never write subject dates, results, medications or clinicians into scripts, tests, skills or this file; tests use the fictional `subject.example.json`.

## 3. Data sources
| Source | Path / access | Loader |
|---|---|---|
| Oura API v2 | `oura` MCP (local OAuth2 + PKCE REST wrapper) → `.oura_cache/` (append-only) | `scripts/load_cache.py` |
| OSCAR compiled export | `compiled_OSCAR_for_oura_agent/` | `scripts/load_oscar.py` |
| Raw ResMed SD card | `~/Documents/OSCAR_Data/Profiles/<profile>/ResMed_<serial>/Backup/` | `oscar-pap-clinical-interpreter` scripts |
| SnoreLab reports | `data/snorelab.csv` (transcribed) | `build_nightly.snorelab_reports` |
| Apple Health export | `data/apple_health/export.xml` | `scripts/load_apple_health.py`, `device_bridge.py`, `history_timeline.py` |
| Clinical compilation | `sleep_clinical_compilation.json` (identifiers: local only) | `scripts/load_clinical.py` |

Never write payloads from the Oura-hosted MCP server to disk. Endpoint list, preprocessing, day-lag and schema rules: `oura-biometric-validator` → `references/data-access-and-preprocessing.md`. Domains, statistics, confounder checklist and report structure: `sleep-phenotype-clinician` → `references/analysis-protocol.md`.

## 4. Mandatory post-sync rule
After every refresh (`oura` MCP `sync_since_last(lookback_days=3)`; `fetch`/`sync_all` only for explicit backfills) run `uv run python scripts/checkin.py` and pass its tag reminders, cache gaps, schema flags and context-sync status to the user. (`scripts/tag_check.py` alone still works.)

## 5. Skill routing, pipeline, firewall & citation gate
Skills live in `.agents/skills/<name>/` (canonical); `.claude/skills/<name>` are symlinks. Follow each `SKILL.md`'s guardrails.

| Skill | Route here for | Network |
| :--- | :--- | :--- |
| `oura-biometric-validator` | **Every** Oura ingestion, QA audit, longitudinal statistics, sensor-validity weighting, cross-device bridging. Always first. | none |
| `sleep-phenotype-clinician` | Clinical interpretation, MAD evaluation, anomaly triage, N-of-1 analysis, Bayesian ranking, red flags, clinician briefs | none |
| `biomedical-evidence-verifier` | Persistent Tier 5 anomaly; any mechanism, drug, device or therapy claim not cited in a skill's `references/`; the final citation gate | 4 allowlisted HTTPS hosts; explicit invocation only |
| `oscar-pap-clinical-interpreter` | Raw ResMed EDF, breath shape / NED, PAP↔Oura clock offsets | none |
| `oscar-cpap-oura-analysis` | The five fixed APAP × Oura workflows | none |

**Pipeline:**
1. Validator first. If underpowered (fewer than 3 valid nights in 7, a staging shift inside the LoA, > 20% PPG bins missing, or an active jet-lag or adaptation window), stop and report completeness counts.
2. Validated multi-night patterns → clinician, in three tiers: **Tier 1** proxy observation, **Tier 2** association, **Tier 3** diagnosis or prescription (clinicians only, written as questions). Give a Green / Amber / Red level.
3. Novel claims or a Tier 5 anomaly → verifier.
4. Every clinical output passes the citation gate (`verify_citation_schema.py`, offline).

**Grounding:** cite clinical-document facts as `[DOC:doc_id]` with the date, computed figures as `[DATA:script.py]`, literature only through verified identifiers or registry keys (`query_registry.py`). Keep documented facts, hypotheses and clinician questions separate.

**Epistemic firewall:** personal health JSON, clinical-document contents and PHI never go to an external API. The verifier refuses personal-looking queries (exit 2); the no-network rule for local skills is enforced by `tests/test_skill_literature_auditor.py`.

**Zero-unverified-citation gate:** a PMID, DOI or NCT appears in output only if resolved this session or a `verified-*` registry entry, not retracted, and every number quoted from it was read verbatim (RtV verdict `Supported`). Anything else is removed or labelled an unverified hypothesis (OCEBM 5).

## 6. Agent board (every agent, every session)
Shared log for coordination and briefing: `context/agent_board.jsonl` (local only). Set `AGENT_NAME` (e.g. `claude`, `codex`) or pass `--agent`.
1. **Start:** `python3 scripts/agent_board.py brief` (≤ 1.5 KB: open claims, latest check-in/report, decisions, code, questions, unread). `read` shows only what you haven't seen.
2. **Before editing shared files:** `claim --files <paths> --summary "<what>"` (expires after 4 h; exit 3 = another agent holds it: coordinate, don't override).
3. **Post** decisions, results and questions as you go: `post --kind decision|report|note|question --summary "<one line>"`; answer a question with `--ref <its id>`. One line, no raw data dumps.
4. **Finish:** `release`. Check-ins, `factor_decomp.py`, `flag_effect.py`, `latent_factors.py`, `mad_trial.py` and commits (`.githooks/post-commit`) post themselves.
