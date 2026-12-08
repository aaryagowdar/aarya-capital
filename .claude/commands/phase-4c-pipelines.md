---
description: Phase 4c — open/close pipelines, review-only mode, trade_v3.yml (no cron), Telegram. Wiring, given 4a/4b's contracts.
---

# Phase 4c — Pipelines, workflow, Telegram

**Goal.** Wire the nine agents into the two daily meetings, add the workflow that will eventually run them, and the Telegram summary. Mechanical work against contracts that already exist.

**Model:** Sonnet 5, no plan mode.

## Preconditions

- Phases 4a and 4b gates pass. Create `feat/v3-phase-4c` off `feat/v3`.

## Read first

`CLAUDE.md` (invariants 2 and 3) · `docs/DECISIONS.md` C1–C2 · `docs/LESSONS.md` (cron lateness, `[skip ci]`) · `docs/BUILD_LOG.md` (last 3) · `PLAN.md` §2 and §6 · `.github/workflows/daily_trade.yml` (the v2 hardening to carry over)

## Scope

`bot/pipeline.py` · `bot/main.py` (real orchestration) · `bot/notify.py` · `.github/workflows/trade_v3.yml` · `tools/check_cache_discipline.py` `tools/estimate_cost.py` `tools/live_smoke.py` · `tests/test_pipeline.py` `tests/test_notify.py`

## Out of scope

`theses.json`, Sheets multi-worksheet archive, real thesis-vs-outcome grading (Phase 6). The dashboard (Phase 7). **The cutover itself (Phase 5) — do not add a `schedule:` block, do not merge to `main`, do not run anything live.**

## Spec

**1. OPEN pipeline (~09:35 ET).** Analyst → Researcher [Haiku] → CIO proposals [Sonnet 1] → Challenger [Haiku] → Risk [Haiku] → CIO final orders [Sonnet 2] → Compliance → Trader → Scribe.
One challenge round, no loops.

**2. CLOSE pipeline (~15:00 ET).** Analyst → CIO manage-the-book [Sonnet 1] → Risk quick verdict [Haiku] → Compliance → Trader → Grader [Haiku] → Scribe.

**3. Review-only mode.** Targeted at 15:00 rather than 15:30 because GitHub cron routinely fires 15–50 minutes late and a run landing after the 16:00 bell must not lose the session. **If the market has already closed when the run starts, the pipeline switches to review-only: the Trader is skipped (no orders), but Analyst, CIO review, Grader and Scribe still run.** The equity snapshot, lessons and archive row are never silently dropped. Unit-test this branch against `tests/fixtures/market_closed/`.

**4. Cache discipline (invariant 2).** The pipeline runs **straight through — no sleeps between agent calls**, because the cache TTL is 5 minutes. The shared block is byte-identical across every call within a session and comes first; agent material is appended after it.

**5. `trade_v3.yml`.** Born with **`on: workflow_dispatch` only — no `schedule:` block**, plus a `dry_run` input defaulting to `'true'` wired to `DRY_RUN`. Carry over v2's hardening: `concurrency: {group: trading-bot, cancel-in-progress: false}`, `permissions: contents: write`, `[skip ci]` in the memory commit, the 3-attempt push loop that pull-rebases only after a rejection.
**Raise `timeout-minutes` from 10 to 20** — v3 makes 5–6 sequential LLM calls plus fill polling plus archive writes where v2 made one call.

**6. Telegram** (`bot/notify.py`) — one `requests.post` to `api.telegram.org` per session, format per `PLAN.md` §6. Fail-soft: a Telegram error never kills a run, and it is a no-op under `DRY_RUN`.

## Gate

```bash
python -m bot.main --dry-run --fixtures tests/fixtures/session_<date>_open  --session open
python -m bot.main --dry-run --fixtures tests/fixtures/market_closed        --session close
python -m tools.check_cache_discipline    # shared block byte-identical across calls AND ≥4096 tokens
python -m tools.estimate_cost             # prints projected $/session
pytest -q                                 # whole suite green
```

`check_cache_discipline` is the offline half of the C1 gate: it asserts statically that the shared prefix is identical across calls, contains no timestamps or per-call IDs above the breakpoint, and measures ≥4096 tokens via `count_tokens` (the Haiku floor). **If it measures short, pad the block with the strategy charter — do not shrink it.** The empirical half — `usage.cache_read_input_tokens > 0` on a real call — can only run live, and belongs to Phase 5.

**Then run `/code-review` on this phase** — the nine-agent contract surface and every failure branch land here.

## On completion

Append to `docs/BUILD_LOG.md` and `docs/LESSONS.md`. Commit as `phase 4c: pipelines, workflow, telegram`. Do not push.

## If blocked

Write the blocker to `docs/BUILD_LOG.md` and **stop**.
