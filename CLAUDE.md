# CLAUDE.md — Aarya Capital

Read this first, every session. It carries the invariants, not the narrative.
**Also read `docs/BUILD_LOG.md` (last 3 entries) and `docs/LESSONS.md` (all) before starting any phase.**

`PLAN.md` is the product spec. `docs/DECISIONS.md` records where we deliberately diverge from it.

---

## Safety envelope

- **Paper trading only.** `paper=True` is never parameterized, never read from env, never overridden. No file may construct an Alpaca client with `paper=False`.
- Secrets come from env vars only, read in exactly one place (`bot/config.py`). Never commit a secret, never write one to `data/`, never paste one into a prompt.
- Never `git push`, `git push --force`, `git reset --hard`, or `git rebase` without a human.
- Never run `python main.py` — that is the live v2 entrypoint and it hits the real Alpaca account.
- `memory.json` is read-only. It holds v2's final 40-trade track record and is now frozen (v2's cron was removed 2026-08-19). Note that its `strategy_notes` is a **rolling 12**, not an archive: notes older than 2026-08-05 survive only in `data/lessons.json`, so neither file alone is complete. Do not delete it until Phase 5 step 7, and re-run `python -m tools.migrate_memory` first if anything is ever in doubt — the migration merges and is idempotent.

---

## Current state

- **v4 runtime (DECISIONS D6/C8): the bot runs on the owner's laptop**, not GitHub Actions. Agents use the local Ollama model and the Claude subscription (`claude -p`), routed per agent by `bot/models.toml`. **No API key is used or wanted.** `ClaudeCodeBackend` strips API credentials from the CLI's env, so never "fix" a failure by adding `ANTHROPIC_API_KEY`. The schedule lives in `deploy/systemd/` (New York time), the runner in `deploy/run_session.sh`, and secrets in `~/.config/aarya-capital/env`. The Model-policy table below now applies only to the opt-in `LLM_BACKEND=anthropic` path.
- **Advisory agents (DECISIONS C9):** regime, ticker analysts and the midday monitor (`bot/monitor.py`, hourly, alerts only) have an `off|shadow|live` mode in `bot/models.toml`. **A shadow agent's output must never reach the CIO**, and `tests/test_advisory.py` enforces this. CIO, Risk, Compliance and the Trader have no mode.
- **Phase 12 (DECISIONS C13):**
  - Five sleeves with firm-owned targets (`bot/allocation.py`); every order, proposal and thesis carries a `sleeve` and a `horizon`.
  - Long-term memory lives in `data/strategy/`: `journal.json`, `beliefs.json`, `requests.json`, `brake.json` and `allocation_state.json`. The weekly review writes the first three.
  - The owner answers the firm's requests with `deploy/request.sh R<n> accept|decline "note"`.
  - **The guard rails and the brake (`SPECULATIVE_MAX`, `STEADY_MIN`, `BRAKE_*`) are the owner's; the targets are the firm's.**
- **Phase 11 (DECISIONS C10/C11):**
  - `aarya-collect.timer` runs `bot/collector.py` every 30 min into `data/wire/wire.sqlite`. It is **gitignored local state**, and it never commits or pushes.
  - Sessions build a **market radar** from that wire (`bot/radar.py`).
  - `aarya-weekly.timer` (Saturday) writes `data/scorecard.json`, `data/modes.json` (promotions) and `data/strategy/playbook.json`. **The playbook is the Weekly Reviewer's to rewrite; the charter and Compliance are not.** The guard in `bot/playbook.py` is what enforces that.
  - Tests never see the live wire or playbook: `tests/conftest.py` pins both off for the default `data/` dir.
- Test with real models at $0 and no orders: `python -m bot.main --fixtures tests/fixtures/<dir> --session open --live-llm --data-dir /tmp/x`.

- **`main`** is live and trades from the laptop's systemd timers (09:35 and 15:00 New York time). The GitHub trading workflows (`trade_v3.yml`, `daily_trade.yml`) were deleted on 2026-11-29. `.github/workflows/ci.yml` runs tests only: no schedule, no secrets.
- **Phases 1–8 are all merged into `main`** as of 2026-08-21. `feat/v3` and the `feat/v3-phase-N` branches are history now, not the place to work. New work branches off `main`.
- `deploy/run_session.sh` live-runs only a clean `main` fast-forwarded to `origin/main`. **Anything merged to `main` is live on the next session.** Merging is deploying, and the push is a human gate (item 7 below).
- `main.py` and `memory.json` are still in the tree, unreferenced, per Phase 5 step 7: they get deleted no earlier than 30 days after the cutover (**on or after 2026-09-18**), in a separate commit, with a human.

Layout (all of it now exists — see `docs/BUILD_LOG.md` for the history):

```
bot/      config.py clients.py main.py pipeline.py datafeeds.py notify.py agents/
data/     dashboard.json transcripts/ equity.json trades.json theses.json lessons.json events.json
schemas/  one JSON Schema per agent output — the single source of truth for contracts
tests/    fixtures/ fakes/ test_*.py
tools/    record_fixtures.py migrate_memory.py validate_*.py check_cache_discipline.py estimate_cost.py
dashboard/  React + Vite + Tailwind, local only
```

---

## The five invariants

These are what an agent violates after a context compaction. They are not style preferences.

1. **Compliance is the single source of truth for the hard rules.** Long-only, per-trade ≤ 20%, position ≤ 30% post-trade, valid US ticker, cash sufficiency, ≤ 4 trades/session, no leveraged/inverse buys (rule 7, owner's decision 2026-12-03), and rule 8: safe-sleeve buys only in T-bill ETFs, and the drawdown brake (owner's decision 2026-12-03, DECISIONS C13). It emits final *sized* orders. The Trader never re-implements rule logic. (v2 enforced these inline in `execute_trades`; that is the drift this prevents.)
2. **Session context is append-only and byte-identical across calls within a session.** No `datetime.now()`, no unsorted `json.dumps`, no per-call IDs above the cache breakpoint. Shared block first, agent-specific material appended after.
3. **Failure policy.** CIO and Risk fail **closed** (no orders). Researcher and Challenger fail **open** (proceed, log it). Grader, Scribe, Telegram, Sheets never block anything — log `[warn]` and continue.
4. **Every external feed fails soft.** Returns `{}` / `[]` on error, logs `[warn]`, never raises, never retries, never sleeps.
5. **`DRY_RUN=1` never places an order, never writes Sheets, never posts Telegram.** It *does* write `data/` files — that is the point.

---

## Model policy

Verified against the `claude-api` skill on 2026-08-13. Do not change these without updating `docs/DECISIONS.md`.

| | CIO | Staff (Researcher, Challenger, Risk, Grader) |
|---|---|---|
| Model ID | `claude-sonnet-5` | `claude-haiku-4-5` |
| Price /MTok | $2/$10 until 2026-08-31, then $3/$15 | $1/$5 |
| Context | 1M | 200K |
| Min cacheable prefix | **1024 tokens** | **4096 tokens** |
| `thinking` omitted | runs **adaptive** | runs **without** thinking |
| `output_config.effort` | supported (`low`…`max`) | **400s — never send it** |
| Structured outputs | supported | supported |

Five things that will bite:

- **The Haiku cache floor is 4096 tokens and failing it is silent.** Below the floor there is no error and no cache — just `cache_creation_input_tokens: 0`. Three of five agents are Haiku, so if the shared block is short, the entire caching design buys nothing. If the block comes in under 4096, **pad it with the strategy charter — do not shrink it.**
- **On `claude-sonnet-5`, `max_tokens` caps thinking + text together, and thinking is on by default.** PLAN.md §3 budgets the CIO at 1500 output tokens; at that ceiling the CIO truncates mid-JSON, the parse fails, and the fail-closed policy aborts the session with no orders — every session. Either send `thinking={"type": "disabled"}` (accepted on Sonnet 5 at effort `high` or below) or raise CIO `max_tokens` to ~4000.
- **`temperature`, `top_p`, `top_k` return 400 on `claude-sonnet-5`.** v2 never set them. Never add them.
- **Structured outputs replace the JSON-retry loop**, but not entirely. `output_config={"format": {"type": "json_schema", "schema": ...}}`, or `client.messages.parse()` with a Pydantic model. Schema conformance becomes a server guarantee — but `stop_reason: "max_tokens"` and `"refusal"` still break it, so keep one retry for those.
- **JSON Schema support is partial.** `enum`, `const`, `anyOf`, `$ref` work. `minimum`/`maximum`, `minLength`/`maxLength`, and recursive schemas do **not**. `additionalProperties: false` is required on every object. So `conviction_1to10` is an `enum` of 1–10, not a numeric range; `alloc_pct` bounds are enforced by Compliance in Python, never by the schema.

Caching economics, so nobody over-claims: writes cost 1.25×, reads 0.1×, TTL 5 minutes, caches are **scoped per model**. With 2–3 calls per model tier per session, caching roughly halves input cost — it does not deliver the "90%" headline. The bigger lever is truncating the shared block. Run the pipeline straight through; no sleeps between agent calls.

---

## Conventions

- Standard-library `logging`, never bare `print`.
- **No module-level client construction.** Clients are built in `bot/clients.py` and passed to consumers as constructor arguments. This is the single thing that makes the code testable — v2 is untestable because it builds Alpaca and Anthropic clients at import.
- Type hints on every function. `pathlib` for paths. UTC everywhere; never naive datetimes.
- One `os.environ` read site: `bot/config.py`.

## How to run and verify

```bash
pytest -q                                                    # full suite, offline, zero API cost
python -m tools.validate_fixtures tests/fixtures/
# ALWAYS pass --data-dir on a fixture run. Without it these two write into the
# real data/, and a fixture transcript silently overwrites the live session
# record for the same date - see docs/LESSONS.md.
python -m bot.main --dry-run --fixtures tests/fixtures/<session_dir> --session open  --data-dir /tmp/v3check
python -m bot.main --dry-run --fixtures tests/fixtures/market_closed --session close --data-dir /tmp/v3check
python -m tools.validate_contracts /tmp/v3check              # what the run just wrote
python -m tools.validate_contracts data/                     # the real committed records
python -m tools.check_cache_discipline
python -m tools.estimate_cost
python -m tools.migrate_memory --check                       # must report 40 / 19 / 12
cd dashboard && npx tsc --noEmit && npm run build && npm run test
```

A phase is done when its gate command exits 0. Not when it looks done.

**All prompt iteration goes through `tests/fakes/FakeAnthropicClient`.** Live API calls only via `python -m tools.live_smoke --agent <name> --confirm`. Development is where cost overruns happen, not production.

---

## What requires a human

Stop and ask. Never do these yourself.

1. Creating, reading, or rotating any secret in `~/.config/aarya-capital/env`.
2. Changing repo visibility. (See DECISIONS D1. Before any visibility change, a human greps the *full history*, not HEAD: `git log -p | rg -i 'sk-ant|BEGIN PRIVATE KEY|api[_-]?key\s*='`.)
3. Creating the Telegram bot via @BotFather; obtaining the chat ID.
4. Creating the Google service account; sharing the Sheet with it.
5. Any change to a systemd timer in `deploy/systemd/`, and any new scheduled job.
6. The v2 → v3 cutover. Deleting `main.py` or `memory.json`.
7. Any `git push`.
8. Changing `paper=True`, the eight Compliance limits, the sleeve guard rails or brake thresholds in `bot/allocation.py`, or the failure-policy table.

---

## Working style

Finish the phase in front of you. Do not build the next phase early — each phase's command file has an explicit **Out of scope** list, and jumping ahead leaves work with no verifiable increment.

If you are blocked, write the blocker to `docs/BUILD_LOG.md` and **stop**. Do not improvise a workaround that silently changes the spec. A stopped phase with a clear blocker is recoverable; a phase that quietly built something else is not.
