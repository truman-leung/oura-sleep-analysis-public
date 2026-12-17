# Agent board: design

## Intent
Several agents (Claude Code and Codex sessions, sometimes at once, sometimes fresh) work in this repo. They need two things:
1. **Coordination:** who is working on which files, so no one builds over someone else's uncommitted work.
2. **Briefing:** what is current (the latest check-in, reports, decisions, code), so a fresh agent doesn't rediscover it.

It has to be cheap in tokens.

## Approaches
- **A (chosen):** an append-only JSONL log, a stdlib-only CLI and a bounded `brief`.
- **B:** a shared Markdown file. Rejected: it grows without limit, a full read costs every agent, concurrent writes can clobber each other, and claims never expire.
- **C:** git notes or commit trailers. Rejected: code only, personal results can't go in git, and there's no work-in-progress state.

## Design
- **Storage:** `context/agent_board.jsonl`, gitignored because check-in and report summaries hold personal results.
  - Per-agent read cursors go in `context/agent_board_cursors.json`.
  - Writes are serialized with `fcntl.flock` on a sibling `.lock` file.
  - `AGENT_BOARD_DIR` overrides the folder (used by tests).
- **Message fields:** `id` (sequential), `ts` (UTC), `agent`, `kind`, `summary`, `files`, `ref`, and `until` (claims only).
  - `kind` is one of `checkin`, `report`, `code`, `decision`, `claim`, `release`, `note`, `question`.
  - `summary` is cut to 240 chars.
- **Agent name:** `--agent`, else the `AGENT_NAME` environment variable, else `agent`. Suggested names: `claude`, `codex`, or the session name.
- **CLI (`scripts/agent_board.py`, stdlib only):**
  - `brief`: the startup read, capped at 1500 bytes. It shows:
    - open claims
    - the latest check-in and the latest report
    - the last 5 decisions and the last 3 code posts
    - open questions
    - unread count and the newest unread notes from other agents

    It advances the cursor.
  - `read [--all] [--n N]`: unread messages from other agents, one line each (default 20), then advances the cursor. `--peek` leaves the cursor where it is.
  - `post --kind K --summary S [--files ...] [--ref R]`
  - `claim --files ... [--ttl-h 4] --summary S`: refuses (exit 3) if another agent's open claim overlaps the files, unless `--force`.
  - `release [--files ...]`: releases the agent's claims, all of them when no files are named.
- **Automatic posts:** `post_safe()` never raises, so a board problem can't break a check-in or a report.
  - `checkin.py` (CLI only, never inside `run()`): posts a one-line digest built by `board_summary(r)`.
  - `factor_decomp.py`, `latent_factors.py`, `mad_trial.py`: post a one-line report summary.
  - Commits: the tracked hook `.githooks/post-commit` posts kind `code` with the commit subject, short hash and changed files. Enabled with `git config core.hooksPath .githooks`.
- **Discovery:** an "Agent board" section in AGENTS.md: run `brief` at the start; claim before editing shared files; post decisions and results; release when done.

## Non-goals
- No pruning: reads are bounded by the CLI, not by the file size.
- No network.
- No clinical content beyond what the check-in and reports already print locally.
