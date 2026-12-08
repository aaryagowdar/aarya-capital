---
description: Phase 4a — Researcher and CIO prompts. The two that matter most; written while attention is fresh.
---

# Phase 4a — Researcher + CIO

**Goal.** Write the two prompts that determine everything the firm does. The Researcher's briefing is the only news the CIO sees; the CIO is the only expensive brain and issues every order.

**Model:** Opus 5, plan mode. Prompt authoring is judgment work with no test that can score it — which is exactly why this phase is small and separate. Five prompts in one session produces five prompts of steadily declining quality with no gate catching it.

## Preconditions

- Phase 3 gate passes. Create `feat/v3-phase-4a` off `feat/v3`.

## Read first

`CLAUDE.md` · `docs/LESSONS.md` · `docs/BUILD_LOG.md` (last 3) · **`PLAN.md` §7 in full — all eight prompt-design rules** · `PLAN.md` §1.1 rows 1–2 · `schemas/researcher.json` `schemas/cio_proposals.json` `schemas/cio_orders.json` · `main.py` `STRATEGY_CHARTER` (the six mandates carry forward)

## Scope

`bot/agents/researcher.py` `bot/agents/cio.py` · `bot/prompts/researcher.md` `bot/prompts/cio_proposal.md` `bot/prompts/cio_orders.md` · `tests/test_agents.py` (researcher + cio cases) · `tests/fixtures/agent_responses/` (canned outputs for both)

## Out of scope

Challenger, Risk, Grader (4b). Pipelines, workflow, Telegram (4c). Do not wire these agents into a session flow yet.

## Spec

Write both prompts to `PLAN.md` §7's eight rules. The ones most easily got wrong:

- **Rule 1 — give the reason and the downstream consumer, not just the task.** "Your briefing is the only news input the CIO sees before proposing trades — anything you omit, the firm doesn't know."
- **Rule 2 — state the boundary.** The Researcher does not recommend trades. Say so explicitly.
- **Rule 3 — ground every claim in data present in context.** Report a losing trade as a loss, plainly, no hedging.
- **Rule 5 — lead with the outcome, complete sentences.** No arrow-chains, no invented shorthand. This is what keeps the Firm Chat readable.
- **Rule 7 — ask for conclusions, not thinking.** Request `thesis`, `invalidation`, `grade_reasoning` as *task output*. Never "show your reasoning step by step" — that degrades output on current models and can trigger refusals.
- **Rule 8 — one crisp principle beats a checklist of ten failure modes.** Keep both prompts short.

**Researcher** (Haiku): condenses the Alpaca news wire, Google RSS, congressional and insider trades, and the yfinance earnings calendar into a briefing — market mood, 5–8 candidate tickers each with a catalyst and source, a "Top Story" headline, and upcoming events.
**Fail-open.** Also: an empty `upcoming_events` list is normal, never an error — yfinance is rate-limited on Actions runners. Say that in the prompt so the model doesn't invent events to fill the field.

**CIO** (Sonnet, two calls): briefing + memory + strategy charter + quant tables → up to 4 proposals, each with a thesis, sizing, an explicit **invalidation level**, and conviction. A second short call issues final orders after Challenger and Risk have spoken.
**Fail-closed** — if the CIO fails after the retry, the session aborts with no orders and the Scribe still records the aborted session.
`max_tokens` is **4000**, not PLAN.md's 1500 — see DECISIONS C2. Do not lower it.
The two Sonnet calls are where prompt-cache reuse actually happens; keep the shared block byte-identical between them.

## Gate

For each of the two agents:

```bash
pytest -q tests/test_agents.py -k researcher
pytest -q tests/test_agents.py -k cio
```

Each must prove **both**: (i) output validates against its schema when the fake returns a good response, and (ii) the correct failure branch is taken on each of three fake failure modes — raised exception, malformed JSON, and `stop_reason: "max_tokens"`. An agent whose failure path was never executed does not pass this gate.

**All iteration runs through `FakeAnthropicClient`.** Live calls only via `python -m tools.live_smoke --agent researcher --confirm`. Phase 4 is where development cost overruns happen, not production.

## On completion

Append to `docs/BUILD_LOG.md` and `docs/LESSONS.md`. Commit as `phase 4a: researcher and cio prompts`. Do not push.

## If blocked

Write the blocker to `docs/BUILD_LOG.md` and **stop**.
