---
description: Phase 5 — the v2→v3 cutover. Human-led, ~1 week of weekday market sessions. Small diffs, high stakes.
---

# Phase 5 — Cutover

**Goal.** Move v3 from a branch nobody runs to the bot that trades. This is the project's highest-risk, most human-dependent, most calendar-bound event, which is why it is its own phase and not the tail of a coding phase.

**Model:** Opus 5, plan mode — but this phase is mostly the human's. Your job is to prepare diffs, inspect results, and refuse to skip steps.

**Start on a Monday.** There is a hard ~1-week floor here: four separate weekday market sessions. No amount of speed compresses it.

## Preconditions

- Phase 4c gate passes, on `feat/v3`.
- **`/security-review` has been run on the branch** — secret handling in the new workflow, the Telegram and Sheets credential paths, the DRY_RUN fuse.
- A human has confirmed why v2 stopped running on 2026-08-05 (see `docs/BUILD_LOG.md`, Phase 0 open items). Do not cut over onto an unexplained failure.

## Read first

`CLAUDE.md` (the whole "What requires a human" section) · `docs/DECISIONS.md` D3 · `docs/BUILD_LOG.md` (all of it) · `docs/LESSONS.md` · `.github/workflows/daily_trade.yml`

## Out of scope

Everything else. This phase writes almost no code — it merges, observes, and flips one cron.

## The protocol — do not reorder, do not skip

1. **Merge `feat/v3` → `main` with the v3 cron still absent.** v2 keeps running unchanged. Nothing about the live bot's behavior changes at this step.
2. **Dry run #1.** A human runs `gh workflow run trade_v3.yml -f dry_run=true` during market hours, then `gh run watch`. Inspect: the full transcript, the printed cost line, `data/dashboard.json`. Confirm **`usage.cache_read_input_tokens > 0` on the second Sonnet call and on the second Haiku call** — this is the live half of the C1 gate and the one thing no fixture can prove. Record the result in `docs/BUILD_LOG.md`.
3. **Dry run #2, the next trading day.** Different market conditions, same inspection.
4. **Shadow session.** Run v3 dry immediately after a v2 live session and diff v3's proposed orders against v2's actual orders. This is not a correctness test — the two will disagree and that is fine. It is a sanity check that v3 isn't proposing something wild.
5. **One live session** with `MAX_TRADES_PER_SESSION` temporarily set to **1**.
6. **Add v3's cron and remove v2's cron in the same commit.** Never both scheduled — the shared `concurrency: trading-bot` group would *serialize* them, not prevent double-trading. Include the winter cron (`35 14 * * 1-5`) from the start rather than leaving it as v2's "if you want" comment.
7. **Leave `main.py` and `memory.json` in the tree, unreferenced, for 30 days.** Delete later, in a separate commit, with a human.

## Gate

- Two dry runs completed on separate trading days, both exiting 0 with a readable transcript.
- Live cache-hit assertion recorded in `docs/BUILD_LOG.md`.
- One live session executed, at most one trade, fill price and slippage recorded.
- Exactly one `schedule:` block across all workflows after step 6. Verify: `rg -n "cron:" .github/workflows/`.

## Human gates in this phase

Steps 1, 2, 3, 4, 5 and 6 all require a human. You may prepare the diffs and read the results; you may not run `gh workflow run`, `git push`, or edit a `schedule:` block yourself.

## On completion

Append a detailed entry to `docs/BUILD_LOG.md` — this is the entry future sessions will read most. Append the live cache-hit numbers and anything surprising to `docs/LESSONS.md`.

## If blocked

Write the blocker to `docs/BUILD_LOG.md` and **stop**. In this phase especially: a stalled cutover is safe, a rushed one is not.
