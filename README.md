# oura-sleep-analysis

An agent workspace for n-of-1 analysis of one person's Oura Ring data, built to evaluate a
sleep-disordered-breathing treatment (a mandibular advancement device, after a PAP trial)
against personal, regime-matched baselines rather than population norms.

It combines a local MCP server that caches the Oura API, a tested Python analysis pipeline, and a set
of agent skills with explicit guardrails: code-first statistics, no diagnosis or prescription, and a
citation gate that admits only literature verified against PubMed / Europe PMC / Crossref.

All personal data stays out of the repository. A fresh clone runs against a fictional subject.

## What's here

| Path | Contents |
|---|---|
| `oura_mcp/` | Local MCP server: OAuth2 + PKCE against the Oura API v2, append-only JSON cache, incremental sync |
| `scripts/` | Analysis pipeline: nightly table, regime windows, covariate-adjusted trial comparisons, power, latent factors, check-in |
| `.agents/skills/` | Agent skills (symlinked into `.claude/skills/`): data validation, clinical interpretation, evidence verification, PAP data |
| `tests/` | ~930 pytest tests, all on synthetic data and `subject.example.json` |
| `AGENTS.md` | Router for agents: rules, data sources, skill routing, the pipeline and the citation gate |
| `docs/superpowers/` | Design specs and implementation plans |

### Pipeline

1. **Ingest:** `oura` MCP → `.oura_cache/`, plus optional OSCAR (PAP) exports, Apple Health and a snoring app.
2. **Validate** (`oura-biometric-validator`): completeness, PPG validity, schema drift, sensor tiers.
   Analysis stops when the data are underpowered.
3. **Interpret** (`sleep-phenotype-clinician`), in three tiers:
   - proxy observation
   - association
   - clinical questions, written for clinicians only

   Each finding gets a Green / Amber / Red level.
4. **Verify** (`biomedical-evidence-verifier`): every citation is resolved, checked for retraction and read verbatim
   before it can appear in output (`verify_citation_schema.py`).

### Analysis methods

- **Regime windows:** baselines come from the subject config (untreated, clean pre-treatment, travel and washout
  exclusions), never from pooled data.
- **Covariate-adjusted deviation:** OLS on time in bed, prior-day activity and weekend, scored against two
  baselines.
- **Adaptation gate and power:** no efficacy claim before enough steady-state nights. Labels are anecdotal,
  exploratory and confounder-adjusted, with minimum detectable effect estimates.
- **Night structure:**
  - late-night wake
  - REM heart-rate surge
  - HR nadir timing
  - deep and REM bout structure
  - an autonomic vs continuity split
- **Frozen latent factors and factor decomposition:** separate time-in-bed, bedtime and activity effects from the
  unexplained residual.
- **Confounder flags from tags:** alcohol, late meal, jet lag, missed doses, illness. Flagged nights are dropped
  from steady-state medians.
- **Agent board** (`scripts/agent_board.py`): a shared log and file-claim protocol for multiple agents
  working in one checkout.

## Privacy design

- `subject.local.json`, `SUBJECT_ACTIVE.md`, `context/`, `data/`, `reports/` and all caches are gitignored.
  Code reads subject-specific dates, medication and substance tag names and the time zone from the config.
- `subject.example.json` and `SUBJECT_ACTIVE.example.md` describe a fictional subject. The tests use them.
- `scripts/scan_personal_data.py` checks a commit's files, message and author against the local files, and
  `.githooks/pre-push` runs it on every push (enable with `git config core.hooksPath .githooks`). It can't catch
  free-text findings, so read the diff too.
- The evidence verifier refuses queries that look like personal data, so only abstract PICO questions reach
  external APIs. A test enforces that local skills make no network calls.

## Setup

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest -q
```

To use real data:

1. Create an Oura API application.
2. Run `uv run oura-mcp auth`.
3. Copy `subject.example.json` to `subject.local.json` and `SUBJECT_ACTIVE.example.md` to `SUBJECT_ACTIVE.md`,
   then fill them in.
4. Sync through the `oura` MCP server (`.mcp.json`), then run:

```bash
uv run python scripts/checkin.py
```

## Disclaimer

This is a personal research tool, not a medical device. Its outputs are observations and associations, not
diagnoses or treatment advice.

## License

MIT
