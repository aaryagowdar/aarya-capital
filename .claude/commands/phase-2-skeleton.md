---
description: Phase 2 — Agent base class (caching, structured outputs, cost meter, failure policy), Scribe, transcript format, memory migration.
---

# Phase 2 — Skeleton & message bus

**Goal.** Build the `Agent` base class every other agent inherits from, the Scribe that records and persists a session, and the one-way migration that carries v2's track record into the new data files. Deliverable: one fake end-to-end session that produces a schema-valid transcript and `dashboard.json`.

**Model:** Opus 5 in plan mode for `bot/agents/base.py` — it encodes C1–C5 and every other file depends on it. Then Sonnet 5 for the Scribe and the migration script, which are mechanical once the format is fixed.

## Preconditions

- Phase 1 gate passes. Create `feat/v3-phase-2` off `feat/v3`.

## Read first

`CLAUDE.md` (the Model policy section, closely) · `docs/DECISIONS.md` C1–C6 · `docs/LESSONS.md` · `docs/BUILD_LOG.md` (last 3) · `PLAN.md` §1.2 #9, §3, §4 · `schemas/transcript.json` `schemas/dashboard.json`

## Scope

`bot/agents/__init__.py` `bot/agents/base.py` `bot/agents/scribe.py` · `bot/main.py` (session orchestrator skeleton only) · `tools/migrate_memory.py` `tools/validate_contracts.py` · `tests/test_agent_base.py` `tests/test_scribe.py` `tests/test_migrate_memory.py`

## Out of scope

No agent prompts. No Analyst, Compliance or Trader logic (Phase 3). No pipelines (Phase 4c). No Sheets, no Telegram. `bot/main.py` here is a skeleton that wires a fake session end to end — not the real open/close flows.

## Spec

**1. `Agent` base class.** Per-model branching is the whole point:

- Model tier is a property of the subclass. CIO → `claude-sonnet-5`, staff → `claude-haiku-4-5`.
- **Never send `output_config.effort` to Haiku — it 400s** (C4). Effort is Sonnet-only.
- Haiku agents omit `thinking` entirely (on Haiku 4.5 that means no thinking, which is correct and cheapest for roles bounded by a JSON contract).
- **CIO `max_tokens` is 4000, not PLAN.md's 1500** (C2). Sonnet 5 thinks by default and `max_tokens` caps thinking + text together; 1500 truncates mid-JSON and the fail-closed policy then aborts the session with no orders.
- Structured outputs via `output_config={"format": {"type": "json_schema", "schema": ...}}` or `client.messages.parse()` against a Pydantic model generated from `schemas/`. **Keep one retry** for `stop_reason: "max_tokens"` and `"refusal"` — structured outputs don't cover those (C3).
- `cache_control` on the shared block. The shared block comes **first and byte-identical** across every call in a session; agent-specific material is appended after it. No `datetime.now()`, no unsorted `json.dumps`, no per-call IDs above the breakpoint (invariant 2).
- Cost meter: record `input_tokens`, `output_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens` and the dollar cost per call.
- Failure policy is declared per subclass — `FAIL_CLOSED` or `FAIL_OPEN` — and enforced in the base class, not re-implemented per agent (invariant 3).

**2. Scribe** — records every inter-agent message into a session transcript, meters tokens and cost per agent, snapshots equity, writes the `data/` JSONs. Sheets and Telegram are stubs here.

**3. `tools/migrate_memory.py`** — carries v2's `memory.json` (34 trades, 13 realized exits, 12 strategy notes) into the new `data/` files.
**This script is read-only on `memory.json`.** It only writes under `data/`. That file is an irreplaceable track record and is in the settings `deny` list. A `--check` mode asserts the exact counts.

## Gate

```bash
pytest -q                                          # ≥25 tests
python -m bot.main --dry-run --fixtures tests/fixtures/session_<date>_open --session open
# exits 0, writes data/transcripts/*.json and data/dashboard.json
python -m tools.validate_contracts data/           # every written file validates against schemas/
python -m tools.migrate_memory --check             # reports exactly 34 trades / 13 realized / 12 notes
```

Plus a test asserting `FakeSheetsClient` and `FakeTelegram` were never called under `DRY_RUN=1`.

## On completion

Append to `docs/BUILD_LOG.md` and `docs/LESSONS.md`. Commit as `phase 2: agent base, scribe, memory migration`. Do not push.

## If blocked

Write the blocker to `docs/BUILD_LOG.md` and **stop**.
