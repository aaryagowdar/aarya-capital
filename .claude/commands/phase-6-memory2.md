---
description: Phase 6 — theses.json lifecycle, real thesis-vs-outcome grading, Google Sheets archive. The write path with calendar lead time.
---

# Phase 6 — Memory 2.0 & archive

**Goal.** Give the firm a memory that closes the loop: every buy creates a thesis with an invalidation level, every close session checks open theses against it, every sell archives the outcome. The Grader then grades decisions against what actually happened instead of against the blotter alone.

**Model:** Sonnet 5 for the lifecycle code and the Sheets archive — mechanical. **Opus 5, plan mode, for the thesis-vs-outcome grading prompt** — the rubric is judgment work.

**This phase ships before the dashboard, reversing PLAN.md's build order.** See DECISIONS D4: `theses.json` is a write path with calendar lead time, so every session that runs without it permanently loses a thesis/outcome pair. The dashboard is a read path with zero lead time and loses nothing by waiting.

## Preconditions

- Phase 5 complete — v3 is live and has run at least one real session.
- Create `feat/v3-phase-6` off `main`.
- A human has created the Google service account and shared the Sheet with it (~20 minutes).

## Read first

`CLAUDE.md` · `docs/LESSONS.md` · `docs/BUILD_LOG.md` (last 3) · `PLAN.md` §4 (the Sheets worksheets) and §8 Phase 4 · `schemas/theses.json` · `bot/prompts/grader.md` (the degraded-mode prompt you are upgrading) · `main.py` `log_to_sheets` lines ~498–520 (the per-row append bug **not** to carry forward)

## Scope

`bot/theses.py` · `bot/archive.py` · `bot/prompts/grader.md` (upgrade) · `bot/agents/grader.py` · `tests/test_theses.py` `tests/test_archive.py`

## Out of scope

The dashboard (Phase 7). Any change to Compliance, the Trader, or the failure-policy table.

## Spec

**1. `theses.json` lifecycle.**
- **Created on buy** — from the CIO's proposal: thesis text, invalidation level, conviction, entry price, date.
- **Checked at every close session** against the invalidation level. A thesis whose invalidation has triggered is flagged for the CIO, loudly.
- **Archived on sell** with the realized outcome — did the thesis play out, was the invalidation hit first, what did the Challenger say at the time.

**2. Grader upgrade.** Out of degraded mode: it now compares each closed thesis against its outcome. Were the Challenger's warnings borne out? Did the CIO cut losers per the charter, or hold past invalidation? Keep `PLAN.md` §7 rule 4 — it judges from outcomes and the transcript, **never from the CIO's self-assessment**.
**Do not tune this prompt on fewer than 10 graded sessions.** Below that you are fitting to randomness. Report cards will read as noise for roughly the first month after cutover; that is expected and is not a bug to fix.

**3. Google Sheets archive** — four worksheets per `PLAN.md` §4: Trades, Sessions, Lessons, Notes.
**One batched `append_rows` call per worksheet per session.** v2 appends row by row in a loop, which is a straight path to the 60-writes-per-minute quota. A test must forbid it.
Fail-soft: a Sheets error logs `[warn]` and never blocks a session. No-op under `DRY_RUN`.

## Gate

```bash
pytest -q tests/test_theses.py     # create-on-buy, check-vs-invalidation, archive-on-sell
pytest -q tests/test_archive.py
pytest -q                          # whole suite green
```

`test_archive.py` must assert, against `FakeSheetsClient`: `append_rows` called **at most 4 times** per session and `append_row` called **exactly 0 times**.

## On completion

Append to `docs/BUILD_LOG.md` and `docs/LESSONS.md`. Commit as `phase 6: theses lifecycle, real grading, sheets archive`. Do not push.

## If blocked

Write the blocker to `docs/BUILD_LOG.md` and **stop**.
