---
description: Phase 1 — dependency injection, recorded fixtures, fake clients, DRY_RUN. The gate everything else depends on.
---

# Phase 1 — Test spine

**Goal.** Make this codebase executable offline. Today not one line can run without live market hours and paid API keys, which means no later phase can have a machine-checkable gate. Build the seams, the fixtures, and the fakes that let phases 2–4 be verified with zero API cost and no market open.

**Model:** Opus 5, plan mode. Fixture *shape* decisions are near-irreversible — everything downstream asserts against them — so this is design work, not typing.

## Preconditions

- On branch `feat/v3`. Create `feat/v3-phase-1` off it.
- `CLAUDE.md`, `docs/DECISIONS.md`, `docs/LESSONS.md`, `schemas/` all exist (Phase 0 gate passed).

**This phase has a human handoff in the middle, so work in this order:**

1. Build `bot/config.py`, `bot/clients.py`, and `tools/record_fixtures.py` **first**.
2. **Stop and hand off.** A human runs `python -m tools.record_fixtures` during **weekday market hours (09:30–16:00 ET)** — it needs live Alpaca keys and an open clock to capture a non-degenerate session. Write the handoff to `docs/BUILD_LOG.md` and wait.
3. Resume with the fakes, the degenerate fixture variants, `DRY_RUN`, and the tests.

**Never fabricate fixture data by hand.** Hand-written fixtures that don't match real API response shapes are worse than none — they make every downstream test assert against a fiction, and the mismatch surfaces at the Phase 5 live run instead of here. If the market is closed and you cannot get real captures, stop at step 2.

## Read first

`CLAUDE.md` · `docs/LESSONS.md` (all) · `docs/BUILD_LOG.md` (last 3) · `PLAN.md` §4 · `main.py` (the v2 data-gathering functions you are extracting from)

## Scope — you may create or modify

`bot/__init__.py` `bot/config.py` `bot/clients.py` · `tests/` (all) · `tools/record_fixtures.py` `tools/validate_fixtures.py` `tools/validate_schemas.py` · `requirements.txt` `requirements-dev.txt` · `pytest.ini` or `pyproject.toml`

## Out of scope

No agents. No pipeline. No Analyst/Compliance/Trader logic. No prompts. No dashboard. `bot/main.py` is Phase 2 — this phase produces the seams and the test harness only.

## Spec

**1. Dependency injection.** `bot/clients.py` exposes `get_trading_client()`, `get_data_client()`, `get_news_client()`, `get_llm_client()`. Every consumer takes clients as constructor arguments. **No module-level client construction anywhere** — this single change is what makes offline verification possible, and it is why v2 is untestable. `bot/config.py` is the only file that reads `os.environ`.

**2. `tools/record_fixtures.py`** — human-run, captures one real session's worth of API responses to `tests/fixtures/session_<date>_open/`:
`account.json` `positions.json` `bars_spy_120d.json` `bars_holdings.json` `latest_trades.json` `alpaca_news.json` `google_rss_*.xml` `quiver_congress.json` `quiver_insiders.json` `yfinance_fundamentals.json` `clock_open.json` `clock_closed.json` `portfolio_history.json` `order_pending.json` `order_filled.json`

Plus three deliberately degenerate variants, because these are the states the failure policy exists for:
- `tests/fixtures/empty_portfolio/` — first-ever run, no positions, all cash
- `tests/fixtures/all_feeds_dead/` — every external fetcher returns empty
- `tests/fixtures/market_closed/` — clock closed, for review-only mode

**3. `tests/fakes/`:**
- `FakeTradingClient` — serves fixtures; `submit_order` appends to an in-memory blotter and returns `status=accepted`; **`get_order_by_id` returns `pending` on the first call and `filled` on the second**, so the Trader's fill-polling loop is genuinely exercised. Also a `never_fills` mode for the timeout path.
- `FakeAnthropicClient` — returns canned per-agent JSON keyed by `(model, agent_name)` from `tests/fixtures/agent_responses/`. Exposes a configurable `usage` object (`cache_read_input_tokens`, `cache_creation_input_tokens`, `input_tokens`, `output_tokens`) and three failure modes: `raise_on(agent)`, `return_malformed_json(agent)`, `return_stop_reason(agent, "max_tokens")`. **These three are what let the entire failure-policy table be unit-tested without one paid call** — build them properly, they are the most valuable objects in this phase.
- `FakeSheetsClient`, `FakeTelegram` — record calls; assert never called under `DRY_RUN`.

**4. DRY_RUN semantics**, defined once and enforced by a test: bypasses the market-clock check; Trader logs instead of submitting; Sheets and Telegram are no-ops; `data/` files **are** written. A separate `--fixtures <dir>` flag additionally swaps every real client for a fake.

**5. `requirements-dev.txt`** — `pytest`, `pytest-cov`, `jsonschema`. Add `yfinance` to `requirements.txt` (PLAN.md §4 schedules it here or Phase 2; here is fine since `datafeeds.py` lands next).

## Gate

```bash
pytest -q                                          # green, ≥1 test per fake
python -m tools.validate_fixtures tests/fixtures/  # exit 0
python -m tools.validate_schemas schemas/          # exit 0
```

Plus: `rg -n "TradingClient\(|Anthropic\(" bot/` returns matches **only** inside `bot/clients.py`.

## On completion

Append to `docs/BUILD_LOG.md`. Append any surprises to `docs/LESSONS.md`. Commit on `feat/v3-phase-1` as `phase 1: test spine, fixtures, fakes`. Do not push.

## If blocked

Write the blocker to `docs/BUILD_LOG.md` and **stop**. Do not improvise a workaround that changes the spec.
