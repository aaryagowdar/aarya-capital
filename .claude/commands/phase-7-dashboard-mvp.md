---
description: Phase 7 — Aarya Capital Terminal, local. Ticker tape, Top Story, equity curve, Firm Chat, blotter.
---

# Phase 7 — Dashboard MVP (local)

**Goal.** Build the terminal. React + Vite + Tailwind, reading `data/` **from disk**, running on your machine.

**Model:** Opus 5 in plan mode for the shell and the design system; Sonnet 5 for the individual components once the system exists.

**This is local-only.** See DECISIONS D1/D2: no GitHub Pages, no public repo, no `raw.githubusercontent.com` fetch, no CDN cache-busting, no 60-second polling. `PLAN.md` §5 assumes all of that — ignore those parts and read it for the layout and aesthetic only.

## Preconditions

- Phase 6 complete. Create `feat/v3-phase-7` off `main`.
- Ideally ≥3 real v3 sessions of data exist. If not, build against fixtures and expect a polish pass later.

## Read first

`CLAUDE.md` · `docs/DECISIONS.md` D1–D2 · `docs/BUILD_LOG.md` (last 3) · `PLAN.md` §5 (layout and aesthetic; **not** the hosting or fetching sections) · `schemas/dashboard.json` `schemas/transcript.json`

## Scope

`dashboard/` (all) · `tests/fixtures/dashboard_golden.json` `tests/fixtures/dashboard_degenerate.json`

## Out of scope

The Floor and pixel avatars, the treemap, stat chips, verdict stamps, the performance row, the events strip, the README rewrite — all Phase 8. Any change to `bot/`.

## Spec

**1. Data access, local.** Vite serves the repo's `data/` directory as static content (`publicDir` or a dev-server middleware); the app fetches `./data/dashboard.json` and lazy-loads transcripts per session. Local reads are instant and always fresh — no polling, no cache-busting, no staleness chip needed.

**2. `npm run snapshot`** — emits one self-contained HTML file with the current `data/` inlined. This is how you look at the terminal away from the dev server, or screenshot it.

**3. TypeScript types are generated from `schemas/`**, not hand-written. That is what makes a contract drift a build error rather than a blank panel three weeks later.

**4. Five regions this phase** (`PLAN.md` §5 numbering):
- [1] Sticky ticker tape — holdings and indices with day %, plus headlines
- [2] Top Story hero — the Researcher's headline and subline. This is what makes it feel alive.
- [3] Equity curve — 1D / 1W / 1M / 1Y toggles, cash chip. Reads `data/equity.json`, which the Scribe regenerates each session from Alpaca's portfolio-history API, one series per timeframe (a rolling two-points-per-day append could never power the 1D or 1Y toggles).
- [8, partial] Blotter — the recent ~30 trades, scrollable
- [9] **Firm Chat, the centerpiece** — the full transcript as a group chat. Researcher posts the briefing, the Boss proposes, the Challenger fires back, Risk stamps, Compliance approves or denies citing rule numbers, the Trader confirms fills, the Grader posts report cards. Timestamps, per-agent colors, a TODAY divider, a dropdown for the last ~20 sessions. Sticky right rail on desktop; stacks on mobile.

**5. Aesthetic** — dark, dense, terminal. Monospace numerals. Green/red semantics. Give the model PLAN.md §5's intent concretely rather than fighting a default house style; if the direction is unclear, propose 3–4 concrete palettes and pick one before building.

## Gate

```bash
cd dashboard
npx tsc --noEmit
npm run build
npm run test
```

The smoke test must render against **both** fixtures:
- `dashboard_golden.json` — asserts Firm Chat, equity curve and blotter are non-empty
- `dashboard_degenerate.json` — no trades, no events, one holding, one session — renders **without crashing**

A dashboard that only works on the happy fixture is the failure this gate exists to prevent. Early sessions will look exactly like the degenerate fixture.

## On completion

Append to `docs/BUILD_LOG.md` and `docs/LESSONS.md`. Commit as `phase 7: dashboard mvp`. Do not push.

## If blocked

Write the blocker to `docs/BUILD_LOG.md` and **stop**.
