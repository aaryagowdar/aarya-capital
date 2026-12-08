# DECISIONS.md

Append-only architecture decision record. Newest at the bottom.

Each entry: what was decided, what else was considered, why, and what would reverse it.
When code diverges from `PLAN.md`, the reason lives here — not in a lost session.

---

## D1 — The private repo stays private; a public copy is separate

**2026-08-13.** `PLAN.md` opens with "Prerequisite: the repo must be public." That is reversed.

**Considered:** (a) public repo + free GitHub Pages, as specced; (b) private code repo + separate public code-only mirror; (c) private, dashboard local only.

**Why (c):** the requirement is that nobody can see the trades or the dashboard. Free GitHub Pages on a public repo is public — access-controlled Pages needs GitHub Enterprise Cloud. And `memory.json`, which holds the entire trade record, is already committed 18+ times in this repo's history, so making *this* repo public would expose the v2 track record permanently even if the file were deleted first. API keys were never the concern: GitHub Secrets are not readable by the public, forks get no secrets, logs are masked, `workflow_dispatch` needs write access, and Alpaca paper keys cannot touch a live account.

**Would reverse it:** wanting the project as a public portfolio piece. The path is a separate, fresh-history public repo containing code only — never this one.

**2026-12-08 — public copy published.** A clean copy went to a separate public repo with fresh history: code, docs and the paper-trading data as of that date. This repo's own history is unchanged and stays private.

## D2 — Dashboard is local, not hosted

**2026-08-13.** Follows from D1. Vite dev server reading `data/` from disk, plus `npm run snapshot` emitting one self-contained HTML with the data inlined.

**Dropped from PLAN.md §5:** GitHub Pages deploy, the `raw.githubusercontent.com` runtime fetch, the ~5-minute CDN cache and its cache-busting workaround, the 60-second auto-refresh. Local reads are instant and always fresh, so all of that machinery disappears.

**Would reverse it:** wanting the dashboard on a phone. Cloudflare Pages supports private GitHub repos on the free tier and Cloudflare Access (free, 50 users) gates it behind a Google login — a genuinely private hosted URL. Deferred, not rejected.

## D3 — v2 keeps running on `main` throughout the rewrite

**2026-08-13.** All v3 work happens on `feat/v3`; `main` is untouched until the Phase 5 cutover.

**Why:** the track record is the product. Every paused day is a permanent hole in the equity curve, and the Grader and dashboard both need that accumulated history to mean anything on day one. This is also a safety guard, not just a preference: `daily_trade.yml` does `actions/checkout@v4` with `ref: main` and commits `memory.json` back to `main` twice a weekday, unattended. A half-finished v3 on `main` would be *executed* at 13:35 UTC.

## D4 — Memory 2.0 ships before the dashboard

**2026-08-13.** `PLAN.md` §8 specifies build order 1→2→3→**5**→4→6, putting the dashboard ahead of `theses.json`. Reversed.

**Why:** `theses.json` is a write path with calendar lead time — every session that runs without it permanently loses a thesis/outcome pair, and the Grader cannot leave degraded mode until ~15 sessions of thesis data exist. The dashboard is a pure read path with zero lead time; it renders all accumulated history whenever it is built. PLAN.md's reasoning ("build it so you can see it") is real motivation, but it costs the Grader 1–2 weeks of data for no compensating gain.

## D5 — Nine phases, not six

**2026-08-13.** The test spine becomes its own phase (PLAN.md has no test phase at all, which leaves every other phase without a machine-checkable gate). PLAN.md's Phase 3 — five agent prompts, two pipelines, a workflow change, Telegram, *and* the first live session — splits into 4a/4b/4c. The cutover becomes its own human-led phase rather than the tail of a coding phase.

---

## Model configuration

Verified against the `claude-api` skill, 2026-08-13. `PLAN.md` says "Sonnet" and "Haiku 4.5" generically; these are the concrete consequences.

## C1 — Shared context block must be ≥ 4096 tokens

The minimum cacheable prefix is **1024 tokens on `claude-sonnet-5` and 4096 on `claude-haiku-4-5`**, and the minimum is not monotonic across model generations. Below the floor, caching is a silent no-op: no error, `cache_creation_input_tokens: 0`.

Three of five LLM agents are Haiku, so a shared block under 4096 tokens means PLAN.md §3's caching design buys nothing on the majority of calls — discovered on the invoice, not in the logs. This becomes a gate (`tools/check_cache_discipline.py`, statically, plus `usage.cache_read_input_tokens > 0` live at Phase 5), not a comment. **If the block comes in short, pad it with the strategy charter rather than shrinking it.**

## C2 — CIO `max_tokens` is 4000, not PLAN.md's 1500

On `claude-sonnet-5`, thinking runs by default when the `thinking` field is omitted, and `max_tokens` is a hard cap on thinking **plus** response text. At 1500 the CIO truncates mid-JSON → parse fails → the fail-closed policy aborts the session with no orders. Every session, silently, caused by a config default.

**Chosen:** raise CIO `max_tokens` to 4000 and leave adaptive thinking on. **Considered:** `thinking={"type": "disabled"}` (accepted on Sonnet 5 at effort `high` or below) — cheaper, but the CIO is the one place in this system where reasoning quality justifies the tokens. Revisit if cost runs over.

Also: `temperature`, `top_p`, and `top_k` return 400 on `claude-sonnet-5`. v2 never set them; never add them.

**Addendum, 2026-08-14 — 4000 was itself insufficient, live.** Phase 5 dry run #1 — the first real `claude-sonnet-5` call this project has ever made — truncated `propose()` at exactly 4000 output tokens on attempt 1, retried, truncated again at exactly 4000 (8000 total), and the session aborted `aborted_cio_failure` with zero orders. `CIO()` is constructed with `effort=None`, and Sonnet 5 documents omitted `effort` as equivalent to its `high` default — so this was not an under-specified-effort miss, it was `high`-effort adaptive thinking on a real ~6–9k-token prompt with real structured output genuinely needing more than 4000 tokens of thinking plus text. No fixture could have caught it: `FakeAnthropicClient` returns canned text with zero simulated thinking cost.

**Chosen (revised):** raise `CIO_MAX_TOKENS` to 8000, keep adaptive thinking at the implicit `high` effort. **Considered and declined again:** lowering `effort` to `medium` — Anthropic's own guidance says `medium`/`low` "punch above their weight" on Sonnet 5 and would cut cost, but that is the quality tradeoff this decision already declined once, and doing it now, unforced, would be swapping one config default for another without a second live data point. 8000 is not proven sufficient — it is proven *more* sufficient than 4000, since both truncations landed exactly on the old ceiling and told us nothing about how far past it the real requirement sits. Phase 5 dry run #2 is the next data point; if 8000 also truncates, revisit `effort` next, not `max_tokens` again.

**Second addendum, 2026-08-14, same day — 8000 also truncated, on the very next live run.** The
contingency the first addendum named has happened: a second dispatch of dry run #1, on the
identical 8000-token code, truncated `propose()` on both the original attempt and the retry. Two
live data points now exist: one run completed with `cio_proposals` at 7,762/8,000 output tokens
(a 3% margin — effectively a near-miss, not headroom), the next run needed more than 8,000 on both
tries. `high`-effort adaptive thinking on this prompt shape is not reliably boundable by a static
`max_tokens` picked from a single data point.

**Chosen (revised again):** `CIO`'s `effort` now defaults to `"medium"`, explicitly, rather than
omitting `effort` and inheriting Sonnet 5's implicit `"high"`. `CIO_MAX_TOKENS` stays at 8000 —
per the first addendum's own stated plan, the next lever was `effort`, not another `max_tokens`
raise, and unwinding that commitment on the same day it was written would be reacting to noise
rather than following the escalation ladder already reasoned through. This is a real quality
tradeoff, not a free fix: `medium` is documented as roughly comparable to Sonnet 4.6 at `high`,
a real step down in reasoning depth from what C2 originally chose to pay for. **Not yet proven
sufficient — the next live run is the data point that tells us**, and if `medium` also truncates,
the CIO's prompt itself (not just its config) needs to shrink, since two static-config escalations
in one day without a change in prompt scope points at the *ask* being too large for a bounded
response, not at the budget being wrong.

## C3 — Structured outputs, with a retry kept as fallback

Both `claude-sonnet-5` and `claude-haiku-4-5` support `output_config.format`. Constrained decoding makes schema conformance a server-side guarantee, which turns contract drift across nine agents from a runtime mystery into a build error.

One retry stays, because structured outputs do **not** protect against `stop_reason: "max_tokens"` or `"refusal"`.

## C4 — Never send `output_config.effort` to Haiku

`output_config.effort` **400s on `claude-haiku-4-5`**. The `Agent` base class must branch per model tier: effort is Sonnet-only. Haiku agents omit `thinking` entirely, which on Haiku 4.5 means no thinking — the correct and cheapest behavior for staff roles bounded by a JSON contract.

## C5 — Schema constraints are partial; bounds live in Compliance

Structured-output JSON Schema supports `enum`, `const`, `anyOf`, `allOf`, `$ref`, and string formats. It does **not** support `minimum`/`maximum`, `minLength`/`maxLength`, or recursive schemas, and requires `additionalProperties: false` on every object.

So `conviction_1to10` is an `enum` of 1–10, not a numeric range. And `alloc_pct` bounds are **not** schema-enforced — Compliance enforces them in Python, which is where invariant 1 says they belong anyway.

## C6 — Cost estimate revised to ~$5–8/month

`PLAN.md` §3 estimates $3–6/month. Three corrections push it up:

- `claude-sonnet-5` uses a new tokenizer producing **~30% more tokens for the same text** than the `claude-sonnet-4-5` v2 runs on. Any budget carried over from v2 experience is understated.
- Caching roughly *halves* input cost at this call volume — it does not deliver the headline 90%. Writes cost 1.25×, reads 0.1×, and with only 2–3 calls per model tier per session the write premium eats most of the benefit.
- Sonnet 5 introductory pricing ($2/$10 per MTok) ends **2026-08-31**, after which it is $3/$15.

Still small in absolute terms. `tools/estimate_cost.py` replaces the guess with a measurement before the first live session.

## C7 — Grader `max_tokens` is 2500, and a truncated retry asks for more room

**2026-08-21.** The Grader failed at both `2026-08-19-close` and `2026-08-20-close` with
`grader failed: failed after retry: max_tokens`. `output_tokens: 1600` — exactly 2 × the 800-token
budget PLAN.md §3.4 assigned it. Both sessions still recorded `status: completed`, because the
Grader never blocks (invariant 3). That is the failure policy working as designed, and it is also
why nobody noticed for two sessions: the firm's learning loop wrote no lessons and no report cards,
and the only trace was one `[warn]` line inside a transcript.

800 was tight from the start and Phase 6 pushed it over. The Grader now reasons about thesis
outcomes as well as the blotter, and neither the schema nor the prompt caps how many lessons it may
write — each with a summary, a why, a how-to-apply and a supersedes line. Both truncations happened
before `theses.json` existed, so the raise has to clear the pre-Phase-6 case with room to spare and
the larger post-Phase-6 one as well.

**Chosen:** `GRADER_MAX_TOKENS = 2500`. Unlike C2's repeated CIO raises this one is boundable
rather than a guess at an unbounded quantity: Haiku 4.5 omits thinking entirely, so the budget
covers response text only, and the schema fixes that text's shape. At $5/MTok output the worst case
is $0.0125 a session against the ~$0.12 the session already costs.

**Also chosen, and the more general fix:** a retry after `max_tokens` now doubles the ceiling
(`MAX_TOKENS_RETRY_MULTIPLIER = 2` in `bot/agents/base.py`). C3 keeps one retry because structured
outputs do not protect against `max_tokens` or `refusal` — but for a truncation specifically, an
identical retry cannot do anything except truncate in the same place. The invoices say so three
times over: the CIO burned two attempts at exactly 4000, then two at exactly 8000 (C2), and the
Grader two at exactly 800. Every one of those second calls was billed in full to reproduce a known
failure. A truncation is the one retryable stop reason that states what it needs.

The raise lives in the retry's kwargs, never on the agent, so it cannot compound across calls — an
agent that ratcheted its own ceiling would drift away from the number this file records. `refusal`
and unparseable JSON keep the plain identical retry, which for them can genuinely heal.

**What this does not fix:** the ceiling is still a static number chosen from a truncation that
landed exactly on it, so it says nothing about how far past 800 the real requirement sat — the same
blind spot C2 names. The escalating retry is what covers that gap now: if 2500 is still short, the
retry gets 5000 and the session recovers instead of losing its Grader. If a `[warn]` shows a
truncated *first* attempt recovering on the retry, raise the base budget rather than leaning on the
escalation.

---

## D6 — The Trader's fuse reads `os.environ` directly, outside `bot/config.py`

**2026-08-13.** `CLAUDE.md` says there is exactly one `os.environ` read site. `bot/agents/trader.py::_may_submit` is a deliberate, narrow second one.

**Why:** the fuse's stated purpose is to survive a misconfiguration of everything else — "refuse to submit unless `DRY_RUN=0` **and** the client is paper **and** `ALPACA_API_KEY` is present". A guard that read the injected `Config` would inherit whatever mistake put the session in live mode in the first place. It also uses a *stricter* default than `Config` does: `os.environ.get("DRY_RUN", "1")`, so an unset variable means dry, where `load_config()` treats unset as live. That asymmetry is the point — not knowing must never mean trade.

**Scope:** this is the only exception. It reads two variables, never writes, and is unit-tested one broken condition at a time.

**Would reverse it:** nothing short of the fuse being removed, which would need the same human sign-off as changing `paper=True`.

## D7 — Compliance clamps an over-cap allocation instead of rejecting it

**2026-08-13.** A BUY requesting 45% of the book is sized down to 20% and approved, citing rule 2, rather than denied.

**Considered:** rejecting outright, which is arguably the purer reading of "per-trade ≤ 20%".

**Why clamp:** it only ever *reduces* exposure, it matches v2's production-proven behavior, and it preserves the CIO's intent (it wanted this trade, and it wanted it big) instead of discarding the order over a sizing opinion. The adjustment is never silent — the check reports `rule_cited: 2` with the requested and applied percentages, so the dashboard stamp shows the clamp. `rule_cited` on an *approved* order therefore means "the rule that resized this", not "the rule this broke"; on a denied order it means the rule that denied it.

**Would reverse it:** evidence that the CIO systematically over-requests because it knows the clamp exists. That would show up as a run of approved orders all carrying `rule_cited: 2`.

## D8 — Dry run #1's cache-hit gate is satisfied by *recording* the result, not by a positive result

**2026-08-17.** `.claude/commands/phase-5-cutover.md` step 2 reads: *"Confirm `usage.cache_read_input_tokens > 0` on the second Sonnet call and on the second Haiku call... Record the result in `docs/BUILD_LOG.md`."* Taken literally that's a pass/fail assertion. Human decision, after four live dry-run attempts today, was to read it as "the check was performed and the result is recorded" and move on to dry run #2 regardless of the result.

**The evidence that forced the call:** four genuine market-hours `trade_v3.yml -f dry_run=true` sessions today (2026-08-17), 20 total LLM calls, **1 cache hit** — and that one was on Challenger (a Haiku call), not on either call the gate actually names. `tools/live_smoke.py --agent risk --confirm --repeat 2` showed a clean same-agent, same-schema hit the same day, so the caching mechanism itself works; the miss is specific to this multi-agent session shape, and neither the schema hypothesis nor the effort hypothesis survived checking against Anthropic's documented cache-invalidation hierarchy (see the 2026-08-17 BUILD_LOG entries and the `cio.py` docstring). Re-running today a fifth or sixth time was judged unlikely to produce new information.

**Why satisfied-by-record rather than blocked-indefinitely:** the dollar cost of a cache miss here is small (a few cents/session per DECISIONS.md C6), invariant 2's byte-identical-shared-block discipline is independently verified and stays in place regardless of whether caching pays for it, and the alternative — refusing to advance the cutover until Anthropic's infrastructure exhibits a cache hit at this call shape, on a timeline nobody controls — blocks the whole ~1-week phase 5 floor on a question that isn't actionable from application code.

**Would reverse it:** a live dry run showing `cache_read_input_tokens > 0` on the actual named calls (nothing stops this from just happening on a future run and quietly making the question moot), or new information from Anthropic (support, docs update) explaining the near-zero hit rate in a way that implies an actual code fix exists.

## D9 — Invalidations are parsed in Python, and an unparseable one is its own state

**2026-08-21.** `invalidation` is free text (`schemas/cio_proposals.json` asks for "the specific, checkable condition under which this thesis is wrong" and gets a sentence back). `bot/theses.py` extracts a price level with a regex that requires a `$` amount after an explicit direction word, and reports anything else as **uncheckable** — never as "not triggered".

**Considered:** adding a structured `invalidation_price` / `invalidation_direction` to `schemas/cio_proposals.json`, which is the reliable fix. Rejected for now because it changes a live agent contract that has been trading unattended since the cutover two days ago, and would need live re-verification of the CIO prompt.

**Why require the `$`:** measured against all 17 invalidations the live CIO has written, the parser reads 8 and refuses 9, and every refusal is correct. The case that decides it is GILD's *"if the position weight falls below 20%"* — a portfolio weight, not a price. A parser that accepted bare numbers would have installed a $20 floor under a $148 stock and then reported it as un-breached forever. A missed check costs a flag; a wrong check costs a false `held_past_invalidation`, which is the most serious thing this system says about the CIO. The refusals are surfaced to the CIO and the Grader as a stated fact, which also makes them the only honest measure of how well the CIO follows its own instruction to write checkable invalidations.

**Would reverse it:** parse coverage dropping well below half over a larger sample, or a `held_past_invalidation` that turns out to be wrong. Either points at the schema change above.

## D10 — A second BUY supersedes the ticker's open thesis rather than sitting beside it

**2026-08-21.** Adding to a position replaces its open thesis outright — new thesis, invalidation, conviction, entry price and opened date. The old row is dropped, not archived.

**Considered:** keeping both (the schema's `open` is an array with no uniqueness constraint), or keeping the original and ignoring the new text.

**Why supersede:** the invalidation is the operative control, and the firm must be checked against the condition it *currently* stands behind. Two open theses for one ticker means two levels and no answer to "which one fires". Keeping the original means checking against a level the CIO has since revised. The old row is dropped rather than archived because nothing was sold, and writing an exit price for a position still on the book would fabricate a sale. Nothing is lost: the superseded thesis stays in the transcript and in the Sheets archive forever.

**Would reverse it:** wanting per-tranche cost basis, which would be a different data model rather than a tweak to this one.

---

## D6 — The bot runs on the owner's laptop, on local models and the Claude subscription; no API key

**2026-11-29.** Supersedes the GitHub-Actions runtime and the API column of CLAUDE.md's Model policy.

**Why:** every session from ≤ 2026-10-30 to 2026-11-14 aborted with `credit balance is too low`, with zero tokens on every per-call line. For two weeks the firm made no decisions and graded nothing. The owner does not want to buy API tokens. The laptop is a Ryzen AI 9 HX 370 with 64 GB unified memory, and Ollama runs `qwen3.6-35b-a3b` on its iGPU. Measured: 5.7K-token prefill in 12.5s, ~20 tok/s generation, schema-valid JSON through Ollama `format`, and the prefix cache reused across calls (12.5s → 0.1s), so invariant 2's shared-block design still pays off.

**What:**
- `bot/llm/` adds two backends behind the existing `messages.create` seam:
  - `OllamaBackend` (local);
  - `ClaudeCodeBackend` (`claude -p --json-schema`, on the subscription). It **strips every API-credential variable from the child env**, so it cannot fall through to API billing.
- `RoutedClient` reads per-agent chains from `bot/models.toml`. That routing table is C8 below.
- `LLM_BACKEND=anthropic` restores the old client; nothing sets it.
- Scheduling moves to systemd user timers in `deploy/`. They run on New York wall-clock time, with `Persistent` + `WakeSystem` and a catch-up window guard. `deploy/run_session.sh` reproduces the workflow's lock → ff-only sync → run → commit `data/` → push.

**Considered:**
- Topping up API credits: about $3/mo, but the owner declined.
- Fully local: a weaker CIO.
- GitHub Actions calling the subscription: not possible without the owner's credentials in CI.

**Costs we accept:**
- The laptop must be on or asleep, not powered off, at 09:35 and 15:00 ET.
- The subscription's rate limits are shared with the owner's own Claude use. A rate-limited CIO falls back to the local model rather than aborting.

**Would reverse it:** the laptop proving unreliable as a host, or the local CIO fallback measurably degrading decisions. The fix then is a small always-on box running the same `deploy/`, not a return to API billing.

## C8 — Routing table (bot/models.toml)

| Agent | Chain | Why |
|---|---|---|
| CIO ×2, Risk (fail closed) | subscription Sonnet → local Qwen (think) | The decisions that matter get the strongest model. They always have a second backend, so one outage doesn't abort the session. |
| Challenger | local Qwen (think) → subscription Haiku | A different model family from the CIO, so the review is independent and doesn't share the CIO's blind spots. |
| Researcher, Grader | local Qwen → subscription Haiku | Summarising and grading at volume costs nothing locally. |
| Ticker Analyst (new, shadow) | local Qwen | Per-ticker fan-out is only affordable at $0 per call. |

C1's 4096-token Haiku cache floor and C2's Sonnet `max_tokens` floor apply only on the `anthropic` backend. The logical model names stay in the agent classes for that path and for the fixtures. The transcript records the model that actually answered (`ollama:…` / `claude-code:…`) at `usd: 0` with real token counts.

## C9 — Advisory agents start in shadow and are promoted on evidence

**What:** every new advisory agent has a mode in `bot/models.toml`: `off`, `shadow` or `live`. LLM agents keep it on their route (`agents.ticker_analyst.mode`); pure-Python ones in `[modes]` (`regime`, `monitor`).
- `shadow` means the agent runs and is recorded in the transcript, and **nothing it says reaches the CIO**. Shadow ticker analysts run after the Trader, so they cannot even delay an order.
- `live` means its output reaches the meeting:
  - Regime and today's monitor alerts go into the shared block. They are built at gather time, so invariant 2 holds.
  - Ticker briefs go into the CIO's proposal message, after the breakpoint.
- Modes are read once per session at gather time, so a change applies from the next session, never mid-meeting.
- An unreadable `bot/models.toml` turns every advisory agent off. When in doubt, the system does less.

**Why:** a new agent's effect on trading is unknown until it is measured. In shadow mode its predictions accumulate a forward record (each ticker brief carries `price_at_brief`) at zero risk to the book. Promotion is Phase 11's scorecard's call, never a hunch.

**Not covered:** CIO, Risk, Compliance and the Trader have no mode. They always run, and no automated process may change them.

## C10 — The market radar and the all-day wire (Phase 11)

**What:**
- A collector (`bot/collector.py`, `aarya-collect.timer`) runs every 30 minutes at :10/:40 New York time, every day, whenever the laptop is on.
  - It pulls about 15 free sources into a local SQLite wire (`data/wire/`, gitignored).
  - It scores each headline with the local model: the tickers it is about, sentiment −1..1 and relevance 0..1.
  - It takes the session lock **non-blocking**, so it never runs over a meeting. It never commits or pushes.
- At gather time the session builds a **radar** (`bot/radar.py`): the top 30 names the firm does not hold, ranked by a weighted score of news attention, outlet breadth, sentiment, Reddit attention, insider buys, congress buys, screener membership and analyst consensus.
  - It is quality-filtered: plain symbols only, no warrants, rights or units, no leveraged or inverse funds, price ≥ $5, 20-day dollar volume ≥ $10M.
  - A name needs real information (a story, an insider buy, a congressional disclosure) to qualify; attention alone doesn't count.
- The radar and per-ticker headlines join the shared block. The Researcher's slots go from 5–8 to 6–12, and at least half must be names the firm doesn't hold.
- With no `QUIVER_API_KEY`, the congress and insider section is filled from Tracefour (CC BY 4.0).

**Why:** the firm traded the same six tickers because its funnel was held names plus 8 fixed Google topic searches plus 8 ETFs. Two of those searches ("semiconductor AI chips", "oil prices energy") produced TSM, XLE and CEG almost by construction.

**Considered:**
- Scraping Quiver: its terms are personal-use only and its llms.txt asks agents to use the paid API. The same filings are public at source.
- Headless-browser Google search: Google already 429s the plain RSS, and a scripted browser gets CAPTCHAs faster.
- Paid sentiment APIs: Finnhub's sentiment endpoints are paid (403 on the free tier). The local model does it at $0.

**Costs we accept:**
- The shared block grows by about 4k tokens. That matters only for the Grader's local 65k context.
- The radar's weights are a guess until the scorecard grades them. They are bounded in code and retunable by the Weekly Reviewer.
- ~~The leveraged-ETF exclusion lives in the radar only.~~ Superseded the same day by C12: the owner made it Compliance rule 7.

## C11 — The Weekly Reviewer writes the firm's strategy itself (Phase 11)

**What:** every Saturday at 10:00 New York time, `bot/weekly.py` runs three steps:
1. It grades every gradable call at +5 trading days relative to SPY (`data/predictions.json` → `data/scorecard.json`).
2. It promotes or demotes shadow agents on that evidence alone (`data/modes.json`, overlaying `bot/models.toml`; `off` always wins).
3. It asks the Weekly Reviewer (Opus on the subscription → local fallback) to rewrite the **playbook** (`data/strategy/playbook.json`).

The playbook sits right after the charter in the shared block, and the CIO follows it or explains why not. **No human approves it.** The owner chose that: "change and build strategy itself… its only goal is to make money… while following the rules in both the system and the spirit".

**Three layers of authority:**
1. **Compliance** (code, human-only).
2. **The charter** (committed prose, human-only).
3. **The playbook** (data, the Reviewer's).

A deterministic guard (`bot/playbook.py::validate`) rejects any playbook that reaches past layer 3: shorting, options, margin, leverage, inverse funds, penny stocks, warrants or OTC names, or a change to a limit. The guard is negation-aware, so restating a rule ("never exceed 20%") is fine. A rejected playbook leaves last week's live, and the attempt is kept in history.

**Why** the guard and not just the prompt: "follows the rules in spirit" must not depend on the model's good behaviour alone.

**Promotion thresholds:**
- shadow → live: at least 20 graded calls over at least 10 trading days, a hit rate of at least 55%, and at least 5 points above the best constant guess.
- live → shadow: the trailing 20 calls hit below 50%.

**Would reverse it:** a playbook that measurably worsens excess return against SPY for several consecutive weeks. The fix then is an approval step (playbook → PR), not removing the Reviewer.

## C12 — Compliance rule 7: no leveraged or inverse products (owner's decision, 2026-12-03)

**What:** a seventh hard limit. A BUY of any leveraged or inverse fund or note is denied:
- 2x/3x/−1x, ProShares Ultra, UltraPro and UltraShort, "Inverse", "Bear", "Double Short", and "Short <index>" names;
- plus a fixed list of the most-traded tickers (TQQQ, SQQQ, SOXL…).

A SELL of one already held is always allowed, so the rule can never trap the firm in a position. The rule **fails closed**: if the asset's name can't be read, the buy is denied.

The same test (`is_leveraged_or_inverse`) filters the radar, so the shortlist and the gate can never disagree.

**Why:** in the owner's words, "leverage is a hard rule so we do not go in debt later and is very risky and we cannot beat the Wall Street guys anyway". Rule 5 (cash sufficiency, no borrowing) is the other half of "never in debt".

**Calibration:** the name pattern was run over all 13,543 tradable Alpaca assets.
- The first version blocked real companies: Build-A-Bear, Ultra Clean Holdings.
- It also blocked cash-like funds: ultra-short bond and T-bill funds, a buffer fund, long/short equity funds.

Each of those is now a test case on the "must pass" side. About 800 products are blocked, and each blocked name carries an explicit multiple, an inverse marker or a known short exposure. Funds that use leverage or options internally (risk parity, YieldMax option income) are also blocked, which matches the rule's spirit.

## C13 — Phase 12: sleeves, rule 8, the strategy switch, long-term memory, the wishlist (owner's decision, 2026-12-03)

Spec: `docs/superpowers/specs/2026-12-03-phase12-long-term-strategy-design.md`.

**What:**
- **Five sleeves.** Core, dividend, safe, tactical and speculative, seeded 40/20/15/15/10. The targets belong to the firm: the Weekly Reviewer moves them by at most 5 points per sleeve per week, or 20 when the strategy switch is armed.
- **Guard rails, owner-owned code in `bot/allocation.py`:**
  - speculative ≤ 20%;
  - core + dividend + safe ≥ 40%.
- **Compliance rule 8.** An eighth hard limit:
  - A BUY tagged `safe` must be SGOV, BIL, SHV, USFR or TFLO, always.
  - At a 15% drawdown from the laptop-era peak the brake engages: no tactical or speculative BUYs, and core or dividend BUYs only of ETFs or S&P 500 names. It releases under 10%.
  - Untagged counts as tactical. Unknown broadness is denied. Sells are never blocked.
- **The strategy switch** arms on evidence only:
  - lagging SPY by more than 3 points over 42 days, once 42 days of laptop-era data exist;
  - 2 or more failed hypotheses in 28 days;
  - the brake having engaged since the last review.
- **Long-term memory** in `data/strategy/`:
  - `journal.json`: every change is a hypothesis with a check date and a verdict.
  - `beliefs.json`: at most 12 curated principles; retired ones are kept.
  - `requests.json`: the wishlist, at most 3 a week. The owner answers with `deploy/request.sh`.

**Why:** in the owner's words, the firm should "split the risks", aim for the "highest return" with SPY as the baseline, never let risk "drown us", and be "forever improving, nothing static". The targets move on evidence; only the safety rails are fixed.

**Would reverse it:**
- If the brake ever blocks a clearly correct recovery buy, revisit 15/10 with the owner.
- If the split churns without a journal record showing it learned anything, lower the steps.

## C14 — The CIO runs on Opus (owner's decision, 2026-12-03)

**What:** the CIO's two calls (`cio_proposals`, `cio_orders`) route Opus → Sonnet → local Qwen in `bot/models.toml`. Risk stays Sonnet → local.

**Why:**
- C8 chose Sonnet when every token was billed through the API. On the subscription (D6), that cost is gone.
- What remains is quota and speed. The CIO makes 3 calls a day (2 at the open, 1 at the close), and Opus wrote the sharpest analysis this project has produced (the weekly playbook).
- Keeping Risk on a different model means the trade's author and its last check don't share blind spots. The Challenger is already a different family, for the same reason.

**Would reverse it:**
- Opus hitting the subscription's usage limits, so sessions fall back to Sonnet most days.
- CIO calls slow enough to push orders past about 09:45 New York time.
- The agent scorecard (planned panel) showing no improvement over Sonnet after a few weeks.
