---
description: Phase 8 — The Floor, treemap, stat chips, verdict stamps, performance row, events strip, README rewrite.
---

# Phase 8 — Dashboard full & README

**Goal.** Finish the terminal and fix the documentation. Repetition against a design system that already exists.

**Model:** Sonnet 5, no plan mode.

## Preconditions

- Phase 7 gate passes. Create `feat/v3-phase-8` off `main`.
- Ideally ≥10 real sessions of data. The 1M/1Y equity toggles, the lessons sparkline, the blotter scroll and the Firm Chat session dropdown are all degenerate before then.

## Read first

`CLAUDE.md` · `docs/DECISIONS.md` D1–D2 · `docs/BUILD_LOG.md` (last 3) · `PLAN.md` §5 · `README.md` (currently wrong in four specific ways — see below)

## Scope

`dashboard/` · `README.md`

## Out of scope

Any change to `bot/`. Any hosting, deploy, or visibility change — the repo stays private (D1).

## Spec

**1. Remaining regions** (`PLAN.md` §5 numbering):
- [4] SPY benchmark panel beside the equity curve
- [5] Stat chip strip — today's buys, top winners, top losers, high-conviction positions (from `theses.json`), desk news, big movers
- [6] **THE FLOOR** — pixel-art agent cards for The Boss, Research, Challenger, Risk, Compliance, Trader, Grader, Scribe. Each: avatar, model badge, report-card grade, last utterance, badges (positions / ideas / DENIED / ALL CLEAR)
- [7] Market treemap — holdings and watchlist, sized by weight, colored by day % — beside the Compliance and Risk verdict stamps for today
- [8] Performance row — win rate, profit factor, max drawdown, realized P/L, API cost this month — plus the lessons ticker with the report-card history sparkline
- [10] Events calendar strip — upcoming earnings, CPI, jobs from the Researcher, impact-tagged, horizontally scrollable

**2. Verdict stamps reuse the exact JSON the agents emitted** — Compliance ✅ APPROVED / ⛔ DENIED (Rule 3), Risk ALL CLEAR / DOWNSIZED. Do not re-derive them in the frontend; render what Compliance and Risk actually said, rule numbers included.

**3. Empty and degenerate states everywhere.** An empty events list is normal (yfinance is rate-limited on Actions runners), a Grader with fewer than 10 graded sessions has meaningless report cards, and a treemap with one holding is a rectangle. Design for those, don't crash on them.

**4. README rewrite.** The current one has been wrong for weeks — it claims "once per weekday" (it is twice), a 15% allocation rule (20%), max 3 trades/day (4), and a 14:30 UTC schedule (13:35 and 19:30). It also tells the reader to set the repo private, which is now correct but for a different reason (D1). Rewrite it against the code: what v3 is, the nine agents, how to run a dry session, how to run the dashboard locally, what each secret is for, and the human-gate list.

## Gate

```bash
cd dashboard
npx tsc --noEmit
npm run build
npm run test          # golden + degenerate fixtures, plus an axe/Lighthouse smoke
```

Plus: `rg -n "once per weekday|15%|3 trades|14:30" README.md` returns **nothing**. Stale docs are this repo's default failure mode — the gate has to check for them explicitly.

## On completion

Append to `docs/BUILD_LOG.md` and `docs/LESSONS.md`. Commit as `phase 8: dashboard full, readme rewrite`. Do not push.

## If blocked

Write the blocker to `docs/BUILD_LOG.md` and **stop**.
