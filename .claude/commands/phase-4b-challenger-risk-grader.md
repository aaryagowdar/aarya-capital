---
description: Phase 4b — Challenger, Risk Manager, Grader prompts. Fresh-context verification is the subtle part.
---

# Phase 4b — Challenger + Risk + Grader

**Goal.** Write the three staff prompts that make this system more than a single-model trader: the red team, the risk veto, and the learning loop.

**Model:** Opus 5, plan mode.

## Preconditions

- Phase 4a gate passes. Create `feat/v3-phase-4b` off `feat/v3`.

## Read first

`CLAUDE.md` · `docs/LESSONS.md` · `docs/BUILD_LOG.md` (last 3) · **`PLAN.md` §7 in full** · `PLAN.md` §1.1 rows 3–5 · `schemas/challenger.json` `schemas/risk.json` `schemas/grader.json` · `bot/prompts/cio_proposal.md` (what the Challenger will and will not see)

## Scope

`bot/agents/challenger.py` `bot/agents/risk.py` `bot/agents/grader.py` · `bot/prompts/challenger.md` `bot/prompts/risk.md` `bot/prompts/grader.md` · `tests/test_agents.py` (three more cases) · `tests/fixtures/agent_responses/`

## Out of scope

Pipelines, workflow, Telegram (4c). The `theses.json` lifecycle and real thesis-vs-outcome grading (Phase 6) — the Grader ships here in **degraded mode**, judging from the blotter and transcripts only.

## Spec

**The subtle one, and the reason this phase is separate: `PLAN.md` §7 rule 4 — fresh-context verification beats self-critique.** The Challenger receives the **proposals only**, plus market data. It must **not** see the CIO's reasoning. Leaking the CIO's thesis into the Challenger's context collapses the entire design back into asking one model to critique itself. Assert this in a test: the Challenger's rendered prompt must not contain the CIO's `thesis` strings.

**Challenger** (Haiku) — the strongest bear case for every proposal, what the CIO ignored, a base-rate check, `concern_level` 1–5. Boundary (rule 2): it does **not** propose alternatives. Steer with one principle — "attack the strongest version of each proposal, not a strawman" — rather than a checklist. **Fail-open**: proceed, logged as "no rebuttal filed."

**Risk Manager** (Haiku + Python) — Python computes drawdown, exposure, regime and concentration; Haiku writes the verdict and may downsize or veto.
**Regime signal is VIXY day-percent change plus SPY 5/20d momentum — never VIXY's absolute level**, which is meaningless due to ETF roll decay. The Analyst already computes both.
Boundary: Risk does not originate ideas.
**Fail-closed — all proposals held, no trades. Risk silence is never consent.**

**Grader** (Haiku, every close session — that is when outcomes exist) — were the Challenger's warnings right? Did the CIO cut losers per the charter? Writes lessons plus per-agent report cards.
**Memory hygiene (rule 6) belongs in this prompt:** one lesson per entry with a one-line summary; record *why it mattered* and *how to apply it*; record confirmed-good approaches, not only mistakes; update an existing lesson rather than writing a near-duplicate; retire lessons proven wrong; don't store what the blotter and transcripts already record — store the non-obvious conclusion.
It judges from outcomes and the transcript, **never from the CIO's self-assessment** (rule 4 again).
**Never blocks** — a Grader failure logs `[warn]` and the session continues.

## Gate

```bash
pytest -q tests/test_agents.py -k challenger
pytest -q tests/test_agents.py -k risk
pytest -q tests/test_agents.py -k grader
pytest -q tests/test_agents.py::test_challenger_prompt_excludes_cio_reasoning
pytest -q                                   # whole suite green
```

Each agent must prove schema-valid output from the fake **and** the correct failure branch on all three fake failure modes. Risk in particular must be shown to fail *closed* — a test asserting zero orders result from a Risk exception.

All iteration through `FakeAnthropicClient`.

## On completion

Append to `docs/BUILD_LOG.md` and `docs/LESSONS.md`. Commit as `phase 4b: challenger, risk, grader prompts`. Do not push.

## If blocked

Write the blocker to `docs/BUILD_LOG.md` and **stop**.
