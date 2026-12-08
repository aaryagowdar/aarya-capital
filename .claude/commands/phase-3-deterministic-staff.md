---
description: Phase 3 — Quant Analyst, Compliance (the rule engine), Trader with fill polling. Pure Python, zero tokens.
---

# Phase 3 — Deterministic staff

**Goal.** Build the four-of-nine agents that cost nothing to run: Analyst (numbers), Compliance (the rule gate), Trader (execution). This is the money-losing surface of the whole system — it gets the most test coverage and the most review.

**Model:** Sonnet 5, no plan mode. Fully specified by `PLAN.md` §1.2 and by v2's existing `execute_trades()`. Pure logic and arithmetic.

## Preconditions

- Phase 2 gate passes. Create `feat/v3-phase-3` off `feat/v3`.

## Read first

`CLAUDE.md` (invariant 1, closely) · `docs/LESSONS.md` (the two entries on v2's inline rules and on fill polling) · `docs/BUILD_LOG.md` (last 3) · `PLAN.md` §1.2 · `main.py` lines ~382–466 (`execute_trades` — the logic being split apart)

## Scope

`bot/datafeeds.py` · `bot/agents/analyst.py` `bot/agents/compliance.py` `bot/agents/trader.py` · `tests/test_analyst.py` `tests/test_compliance.py` `tests/test_trader.py` `tests/test_datafeeds.py`

## Out of scope

No LLM agents, no prompts, no pipelines, no Sheets, no Telegram, no dashboard.

## Spec

**1. Analyst.** Momentum (5/20d), volatility, P/L tables, cash %, day movers, and a fundamentals table for holdings plus candidates.
**Split strictly by data source** (`PLAN.md` §1.2 #6): every price-derived stat — 52-week high/low, % off high, average volume, momentum — comes from **Alpaca bars**, which are keyed and reliable. yfinance supplies only PE, EPS, market cap and earnings dates, **best-effort**.

**2. `datafeeds.py`** — Alpaca news, Google RSS, Quiver, market snapshot, yfinance fundamentals/earnings. Every fetcher returns `{}`/`[]` on error, logs `[warn]`, never raises (invariant 4).
**yfinance is best-effort and empty is success, not an error.** Yahoo rate-limits datacenter IPs, so on Actions runners it returns nothing on many sessions. **No retries, no sleeps, 10-second timeout.** Fetch it *before* the LLM pipeline starts and never between agent calls — a sleep in the middle blows the 5-minute cache TTL and the job timeout. A test must assert that empty fundamentals still produce a valid Analyst table.

**3. Compliance — the single source of truth for the hard rules.** Six numbered rules, cited by number in the pass/fail report so the dashboard can render APPROVED / DENIED (Rule 3) stamps:
1. Long-only — SELL is valid only for currently-held tickers
2. Per-trade allocation ≤ 20% of portfolio value
3. Position ≤ 30% of portfolio value post-trade
4. Valid, tradable US ticker
5. Sufficient available cash
6. ≤ 4 trades per session

Compliance emits the final **sized** orders. The Trader never re-implements any of this (invariant 1).
**Fix v2's bug while porting:** `MAX_TRADES_PER_SESSION` currently slices the proposal list *before* skipped trades are filtered, so a rejected trade still consumes one of the four slots. Count executed trades, not considered ones.
Also fix the drift v2 has: concentration `room` is computed against a `portfolio_value` snapshot taken before any of the session's fills, and `available_cash` is decremented by an *estimated* price — so multi-trade sessions accumulate error. Recompute against live state per order.

**4. Trader.** Takes Compliance-approved orders only. Whole shares, market DAY orders on Alpaca paper.
**Polls `get_order_by_id` until filled** to record intended vs actual fill price — `submit_order` returns before the fill, so slippage cannot be read from the submit response. **Bound the poll: 10 attempts × 3s, then record `fill_price: null` and continue.** An unbounded poll on an order that never fills burns the job timeout and the memory commit never happens.
Code-level fuse, unit-tested: refuse to submit unless `os.environ.get("DRY_RUN", "1") == "0"` **and** the client's `paper` attribute is `True` **and** `ALPACA_API_KEY` is present. This is the guard that survives someone misconfiguring the other three.

## Gate

```bash
pytest -q tests/test_compliance.py    # all 6 rules + ≥6 adversarial cases
pytest -q tests/test_trader.py::test_slippage_logged_from_poll_not_submit
pytest -q tests/test_trader.py::test_fill_poll_times_out_and_continues
pytest -q                             # whole suite still green
```

The six adversarial Compliance cases are mandatory — happy-path-only coverage on a rule engine is the failure this gate exists to prevent:
buy exactly at the 20% cap · budget that rounds to 0 shares · SELL a ticker not held · the 5th trade in a session · unknown/untradable ticker · insufficient cash after earlier fills in the same session.

**Then run `/code-review high` on this phase before merging.** Compliance is the highest-value review target in the project.

## On completion

Append to `docs/BUILD_LOG.md` and `docs/LESSONS.md`. Commit as `phase 3: analyst, compliance, trader`. Do not push.

## If blocked

Write the blocker to `docs/BUILD_LOG.md` and **stop**.
