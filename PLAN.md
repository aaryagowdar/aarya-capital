# PLAN.md — **Aarya Capital** · Multi-Agent AI Trading Company (v3, FINAL)

> Paper trading only, via Alpaca. Educational project. Original product spec: the runtime moved from GitHub Actions to the owner's laptop (DECISIONS D6). Where the code diverges from this spec, `docs/DECISIONS.md` has the reason.
> Locked decisions: **Aarya Capital** · CIO on **Sonnet**, staff on **Haiku** · Grader **every close session** ·
> **single-page scrollable terminal dashboard** (dark, dense, pixel-art agents) · notifications on
> dashboard + **free Telegram bot** · **Google Sheets = permanent deep archive**, repo JSONs = rolling recent data.
>
> **AMENDED 2026-08-13 — the repo stays PRIVATE, permanently, and the dashboard runs locally.**
> This reverses the original "prerequisite: the repo must be public." Free GitHub Pages on a public repo is
> public, and `memory.json` — the whole trade record — is already in this repo's git history 18+ times, so
> going public would expose the v2 track record permanently even after deleting the file. See
> `docs/DECISIONS.md` D1–D2 for the full reasoning and the deferred Cloudflare Access alternative.
> Sections below that assume a public repo, GitHub Pages, or a `raw.githubusercontent.com` fetch are
> superseded — read them for layout and intent, not for hosting.

---

## 1. The Company — Org Chart

```
                        ┌─────────────────────┐
                        │   CIO ("The Boss")  │  Sonnet (the only expensive brain)
                        │   final decisions   │
                        └──────────┬──────────┘
           ┌──────────────┬───────┴────────┬────────────────┐
   ┌───────┴──────┐ ┌─────┴──────┐ ┌───────┴──────┐ ┌───────┴───────┐
   │  Researcher  │ │ Challenger │ │ Risk Manager │ │    Grader     │   Haiku (cheap staff)
   │  briefings   │ │  red team  │ │ regime+sizing│ │ report cards  │
   └───────┬──────┘ └─────┬──────┘ └───────┬──────┘ └───────┬───────┘
   ┌───────┴──────┐ ┌─────┴──────┐ ┌───────┴──────┐ ┌───────┴───────┐
   │Quant Analyst │ │ Compliance │ │    Trader    │ │    Scribe     │   Pure Python ($0)
   │ numbers only │ │ rule gate  │ │  execution   │ │ logs & stats  │
   └──────────────┘ └────────────┘ └──────────────┘ └───────────────┘
```

### 1.1 LLM agents (model-tiered)

| # | Agent | Model | Job | Output (strict JSON) |
|---|-------|-------|-----|----------------------|
| 1 | **Researcher** | Haiku | Condense all raw feeds (Alpaca news wire, Google RSS, congressional + insider trades, yfinance earnings calendar) into a *Briefing*: market mood, 5–8 candidate tickers with catalyst + source, **a "Top Story" headline** (powers the dashboard hero), and **upcoming events** — earnings dates for held/candidate tickers from the yfinance calendar, plus macro events (CPI, jobs) it spots in the news → feeds the dashboard calendar strip (**best-effort**: earnings dates come from yfinance, which is often rate-limited on Actions runners — an empty events list is normal, never an error). | `{top_story:{headline, subline}, market_summary, candidates:[...], upcoming_events:[{date, name, impact}]}` |
| 2 | **CIO / "The Boss"** | Sonnet | The main brain. Briefing + memory + strategy charter + quant tables → proposes up to 4 trades with thesis, sizing, and explicit **invalidation level**. Second short call issues final orders after Challenger + Risk. | `{proposals:[{action,ticker,alloc_pct,thesis,invalidation,conviction_1to10}], strategy_note}` |
| 3 | **Challenger** | Haiku | Attacks every proposal: strongest bear case, what the CIO ignores, base-rate check. `concern_level` 1–5 per trade. | `{rebuttals:[{ticker, bear_case, concern_level}]}` |
| 4 | **Risk Manager** | Haiku + Python | Python computes drawdown, exposure, regime, concentration; Haiku writes the verdict and may **downsize or veto**. Regime signal = **VIXY day-% change + SPY 5/20d momentum** (already computed by the Analyst) — never VIXY's absolute level, which is meaningless due to ETF roll decay. | `{regime, verdicts:[{ticker, action: approve/downsize/veto, adjusted_alloc, reason}]}` |
| 5 | **Grader** | Haiku, **every close session** (close only — that's when outcomes exist) | Compares past decisions against outcomes: were Challenger warnings right? Did the CIO cut losers per charter? Writes **lessons** + per-agent **report cards** (letter grades). The learning loop. Runs in degraded mode (blotter + transcripts only) until Phase 4 wires in `theses.json` outcomes. | `{lessons:[...], report_cards:{cio:"B+", challenger:"A-", risk:"A", researcher:"B"}, grade_reasoning}` |

### 1.2 Deterministic agents (pure Python — $0)

| # | Agent | Job |
|---|-------|-----|
| 6 | **Quant Analyst** | Momentum (5/20d), volatility, P/L tables, cash %, day movers for holdings + candidates. Also builds a **fundamentals table** for holdings + Researcher candidates, so the CIO sees valuation context and the Challenger/Risk get concrete anchors ("buying at the 52w high at PE 95"). **Split by data source for reliability:** price-derived columns — 52-week high/low, % off high, avg volume, momentum — come from **Alpaca bars** (keyed, reliable, already a dependency); only PE, EPS and market cap come from yfinance, **best-effort** (Yahoo rate-limits Actions runners — those columns may be blank, which is fine). Numbers don't need an LLM. |
| 7 | **Compliance** | Hard rule gate after final orders: long-only, per-trade ≤ 20 %, position ≤ 30 % post-trade, valid US ticker, cash sufficiency, ≤ 4 trades/session. **The single source of truth for the hard rules** — it emits the final *sized* orders; the Trader never re-implements rule logic (v2 enforced these inline in `execute_trades`; that logic moves here, in one place, so the two can't drift). Pass/fail report **citing rule numbers** — renders as APPROVED/DENIED stamps on the dashboard. |
| 8 | **Trader** | Takes Compliance-approved orders only; converts to whole shares, places market DAY orders on Alpaca paper. **Polls `get_order_by_id` until filled (with timeout)** to record intended vs. actual fill price — `submit_order` returns before the fill, so slippage can't be logged from the submit response. |
| 9 | **Scribe** | Records every inter-agent message into the session transcript, meters tokens & $ per agent, snapshots equity, writes all dashboard JSONs, appends the deep archive to Google Sheets, fires the Telegram summary. |

> Honest note: more agents ≠ better returns. Challenger + Grader genuinely improve decision quality; the rest is engineering, interpretability, and portfolio-showcase value — which is the point.

---

## 2. The Daily Meetings (pipelines)

### OPEN session (~9:35 ET) — Morning Investment Committee
```
Analyst → tables (free)
Researcher → Briefing + Top Story + events          [Haiku 1]
CIO → Proposal Memo                                 [Sonnet 1]
Challenger → Rebuttals                              [Haiku 2]
Risk → Verdicts                                     [Haiku 3]
CIO → Final Orders (short)                          [Sonnet 2]
Compliance → Trader → Scribe (free)                 → Sheets + Telegram
```

### CLOSE session (~15:00 ET) — End-of-Day Book Review

> Targeted at 15:00 ET, not 15:30: GitHub cron routinely fires 15–50 min late, and a run landing
> after the 16:00 bell must not lose the whole session. If the market has already closed when the
> run starts, the pipeline switches to **review-only mode**: Trader is skipped (no orders), but
> Analyst, CIO review, Grader and Scribe still run — the equity snapshot, lessons and Sheets row
> are never silently dropped. (Same fix applies to the winter-DST morning gap: keep the extra
> winter cron from v2's workflow comment, or use a market-clock-aware guard.)

```
Analyst → intraday P/L (free)
CIO → Manage-the-book decision                      [Sonnet 1]
Risk → quick verdict                                [Haiku 1]
Compliance → Trader (free)
Grader → lessons + report cards (every CLOSE run)   [Haiku 2]
Scribe (free)                                       → Sheets + Telegram
```

One challenge round, no loops. Bounded cost, and the transcript still reads like a real meeting.

### Failure policy (what happens when an agent still fails after the one JSON retry)

| Agent fails | Behavior |
|---|---|
| Researcher | Fail-open: CIO proceeds on quant tables + portfolio only, flagged in the transcript ("no briefing today"). |
| CIO | Fail-closed: session aborts with **no orders**; Scribe still records the aborted session. |
| Challenger | Fail-open: proceed, logged as "no rebuttal filed". |
| Risk Manager | **Fail-closed: all proposals held, no trades.** Risk silence is never consent. |
| Grader / Scribe / Telegram / Sheets | Never block anything; log a `[warn]` and continue. |

---

## 3. Cost Control

1. **Model tiering** — CIO on Sonnet; everyone else Haiku 4.5.
2. **Prompt caching** — the shared context block (portfolio, quant tables, news, memory) is cached and re-read at ~10 % input price. **Caveat: caches are scoped per model** — the Haiku agents and the Sonnet CIO each build their own cache; a Haiku cache is invisible to Sonnet and vice versa. So the real reuse is Sonnet call 1 → Sonnet call 2, and Haiku → Haiku. Two design rules make this work: (a) session context is **append-only** — the shared block comes first, byte-identical across calls, with agent-specific material appended after it, so the cached prefix stays valid; (b) the pipeline runs **straight through** — the cache TTL is 5 minutes, so no sleeps between agent calls.
3. **4 of 9 agents are pure Python** — zero tokens.
4. **Token budgets** — Researcher 1200, ~~CIO 1500~~ **CIO 4000**, Challenger 800, Risk 600, Grader 800 max output; news truncated; memory windowed. **AMENDED 2026-08-13 (`docs/DECISIONS.md` C2):** on `claude-sonnet-5` thinking runs by default and `max_tokens` caps thinking **plus** response text. At 1500 the CIO truncates mid-JSON, the parse fails, and this plan's own fail-closed policy then aborts the session with no orders — every session, silently, caused by a config default.
5. **Cheap close session** — half the calls of the open session.
6. **Cost metering** — Scribe records exact tokens/$ per call; visible on the dashboard, so drift is caught immediately.

**Estimated: ~$5–8/month** (2 sessions × ~21 trading days, Sonnet CIO + Haiku staff, with per-model caching). **AMENDED 2026-08-13 from ~$3–6 (`docs/DECISIONS.md` C6):** `claude-sonnet-5` uses a new tokenizer producing ~30% more tokens for the same text than the `claude-sonnet-4-5` v2 runs on; caching *halves* input cost at this call volume rather than delivering the headline 90% (writes cost 1.25×, reads 0.1×, and 2–3 calls per tier per session barely clears break-even); and Sonnet 5's introductory $2/$10 pricing ends 2026-08-31, after which it is $3/$15. `tools/estimate_cost.py` replaces this guess with a measurement before the first live session. GitHub Actions, Alpaca paper, RSS, yfinance, Telegram Bot API: all free.

> **The caching design has a hard prerequisite the section above misses.** The minimum cacheable prefix is 1024 tokens on `claude-sonnet-5` and **4096 on `claude-haiku-4-5`**, and falling below it is a *silent* no-op — no error, just `cache_creation_input_tokens: 0`. Three of the five LLM agents are Haiku, so a shared block under 4096 tokens means none of this section's savings materialize on the majority of calls. `tools/check_cache_discipline.py` gates it offline; Phase 5 asserts `usage.cache_read_input_tokens > 0` live. If the block measures short, **pad it with the strategy charter rather than shrinking it.**

---

## 4. Data Architecture — rolling vs. archive

**Design rule:** the repo holds *rolling recent* data (keeps repo small, dashboard fast); **Google Sheets holds everything forever** (the deep memory). Scribe writes both.

```
repo/
├── .github/workflows/trade.yml       # 2 crons + memory commit + Pages deploy
├── bot/
│   ├── main.py                       # session orchestrator
│   ├── pipeline.py                   # open/close meeting flows
│   ├── datafeeds.py                  # Alpaca news, RSS, Quiver, snapshot, yfinance fundamentals + earnings
│   ├── notify.py                     # Telegram
│   └── agents/
│       ├── base.py                   # Agent class, caching, JSON retry, cost meter
│       ├── researcher.py cio.py challenger.py risk.py grader.py
│       └── analyst.py compliance.py trader.py scribe.py
├── data/                             # ROLLING — everything the dashboard needs
│   ├── dashboard.json                # one aggregate: latest snapshot of everything
│   ├── transcripts/  (last ~20 sessions)
│   ├── equity.json   (regenerated each session from Alpaca's portfolio-history
│   │                  API, one series per dashboard timeframe — a rolling 2-points
│   │                  -per-day append could never power the 1D or 1Y toggles)
│   ├── trades.json   (last ~60 trades)
│   ├── theses.json   (open positions: thesis + invalidation + conviction)
│   ├── lessons.json  (last ~20 + current report cards)
│   └── events.json   (upcoming calendar items from Researcher)
└── dashboard/                        # React single-page app
```

> **Fundamentals feed:** `yfinance` — free, no API key/secret, **but treat it as best-effort**: Yahoo aggressively rate-limits datacenter IPs, so on GitHub Actions runners it may return nothing on many sessions. That's why the Analyst computes every price-derived stat (52w high/low, % off high, avg volume, momentum) from Alpaca bars and yfinance only supplies PE / EPS / market cap / earnings dates. The fetcher follows the same fail-soft pattern as every other feed (returns `{}` on error, logs a `[warn]`, never kills a session); `yfinance` gets added to requirements in Phase 2. Google Finance was evaluated first — no official API exists and its new AI features aren't reachable programmatically.

**Google Sheets — the permanent archive** (multiple worksheets; Scribe writes each worksheet with **one batched `append_rows` call per session**, not per-row appends):
- **Trades** — full blotter forever: date, session, ticker, action, qty, intended vs fill price, slippage, total, conviction, thesis, Challenger concern, Risk verdict, realized P/L %, reasoning.
- **Sessions** — one row per session: date, session, equity, cash %, SPY close, trades executed, top-story headline, API cost, tokens.
- **Lessons** — every Grader lesson + report-card snapshot.
- **Notes** — every CIO strategy note.

Dashboard shows sufficient recent info; when you want "that trade from weeks ago", the Sheet has it with more columns than the dashboard ever shows.

---

## 5. The Dashboard — "Aarya Capital Terminal" (single page, scrollable)

**Stack (AMENDED 2026-08-13 — see `docs/DECISIONS.md` D2):** React + Vite + Tailwind, **running locally**. Vite serves the repo's `data/` directory as static content and the app reads `./data/dashboard.json` from disk; `npm run snapshot` emits one self-contained HTML with the data inlined, for viewing or screenshotting away from the dev server. Local reads are instant and always fresh, which removes the whole hosting layer: **no GitHub Pages, no raw.githubusercontent.com fetch, no ~5-minute CDN cache, no cache-busting, no 60-second polling.** The README's "set it to Private" instruction stands — for privacy of the trade record rather than by omission. Dark dense terminal aesthetic, monospace numerals, green/red semantics, **pixel-art agent avatars** (AaryaMetrics style).

**One page, no routing.** Layout top-to-bottom (desktop: 12-col grid; the Firm Chat is a sticky right rail; mobile: everything stacks):

```
┌──────────────────────────────────────────────────────────────┬──────────┐
│ [1] TICKER TAPE (sticky) — holdings & indices % + headlines  │          │
├──────────────────────────────────────────────────────────────┤   [9]    │
│ [2] TOP STORY hero          [3] EQUITY CURVE      [4] SPY vs │  FIRM    │
│  headline + subline          portfolio, 1D/1W/1M/  BENCHMARK │  CHAT    │
│  (Researcher-written)        1Y toggles, cash chip  panel    │  sticky  │
├──────────────────────────────────────────────────────────────┤  right   │
│ [5] STAT CHIP STRIP — today's buys · top winners · top      │  rail:   │
│  losers · high conviction (from theses) · desk news · big   │  live    │
│  movers                                                      │  meeting │
├──────────────────────────────────────────────────────────────┤  feed,   │
│ [6] THE FLOOR — pixel agent cards: The Boss(CIO), Research,  │  color-  │
│  Challenger, Risk, Compliance, Trader, Grader, Scribe.       │  coded   │
│  Each: avatar · model badge · report-card grade · last       │  per     │
│  utterance · badges (positions / ideas / DENIED / ALL CLEAR) │  agent,  │
├──────────────────────────────────────────────────────────────┤  session │
│ [7] MARKET TREEMAP — holdings + watchlist, sized by weight,  │  picker, │
│  colored by day % · beside it: Compliance & Risk verdict     │  expand- │
│  stamps for today                                            │  able    │
├──────────────────────────────────────────────────────────────┤  JSON    │
│ [8] BLOTTER (recent ~30 trades, scrollable table) ·          │  payloads│
│  PERFORMANCE ROW — win rate, profit factor, max DD, realized │          │
│  P/L, API cost this month · LESSONS ticker (latest Grader    │          │
│  lessons + report-card history sparkline)                    │          │
├──────────────────────────────────────────────────────────────┴──────────┤
│ [10] EVENTS CALENDAR STRIP — upcoming earnings/CPI/jobs from Researcher, │
│  impact-tagged, horizontally scrollable                                  │
└──────────────────────────────────────────────────────────────────────────┘
```

Details worth getting right:
- **Firm Chat [9]** is the centerpiece: the full transcript as a group chat — Researcher posts the briefing, Boss proposes, Challenger fires back, Risk stamps, Compliance APPROVES/DENIES with rule numbers, Trader confirms fills, Grader posts report cards. Timestamps, agent colors, "TODAY" divider, dropdown for the last ~20 sessions.
- **Top Story [2]** headline is written by the Researcher each session ("Dow hits record close as chip stocks get routed" energy) — this is what makes it feel alive.
- **Verdict stamps** — Compliance ✅ APPROVED / ⛔ DENIED (Rule 3) and Risk ALL CLEAR / DOWNSIZED chips reuse the exact JSON the agents emitted.
- Everything reads from one `dashboard.json` aggregate (single read, no rate-limit worries), with transcripts lazy-loaded per session. The dashboard's TypeScript types are **generated from `schemas/dashboard.json`**, so a contract drift between the Scribe and the UI is a build error rather than a blank panel discovered three weeks later.

---

## 6. Telegram (free)

Telegram Bot API costs nothing. Scribe posts one message per session via `requests.post` to `api.telegram.org`:

> **Aarya Capital — OPEN session** · "Chips routed, book rotates defensive" · 2 trades: BUY 10 DLO @ $15.10, SELL 40% NVDA (+12.3%) · Equity $72,914 (−0.11%) · Cost $0.07

Secrets: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (create bot via @BotFather, 2 minutes). Fail-soft: a Telegram error never kills the run.

---

## 7. Agent Prompt Design Rules

Distilled from Anthropic's Claude 5 prompting guide — the parts that apply to this system's agent prompts (they hold for Sonnet/Haiku today and carry over if the CIO ever moves to a Fable-class model):

1. **Give the reason, not only the request.** Every agent prompt states the *why* and the downstream consumer, not just the task: "You are the Researcher at Aarya Capital. Your briefing is the only news input the CIO sees before proposing trades — anything you omit, the firm doesn't know." Models perform measurably better when they can connect the task to intent.
2. **State the boundaries explicitly.** Each agent's prompt defines what it must NOT do: Researcher doesn't recommend trades, Challenger doesn't propose alternatives, Risk doesn't originate ideas. Do the simplest thing that fills the role — no elaboration beyond the JSON contract.
3. **Ground claims in evidence.** CIO and Grader prompts require every claim to point at data actually present in context (quant tables, blotter, prior transcripts): "Only assert what you can cite from the tables above; if something is unverified, say so." Report outcomes faithfully — a losing trade is reported as a loss, plainly, no hedging. This nearly eliminates fabricated status/performance claims.
4. **Fresh-context verification beats self-critique.** Validates the Challenger design: the Challenger gets the *proposals only* (plus market data), NOT the CIO's full reasoning — an independent verifier with fresh context outperforms asking the CIO to critique itself. Same for the Grader: it judges from outcomes + transcript, never from the CIO's self-assessment.
5. **Lead with the outcome; readable over compressed.** Agent text fields (theses, bear cases, lessons, Telegram summary) open with the conclusion, in complete sentences — no arrow-chains (`A → B → fails`), fragments, or invented shorthand. Cut detail by dropping what doesn't change a decision, not by compressing the prose. This is what keeps the Firm Chat readable.
6. **Memory hygiene (lessons.json / Sheets Lessons).** One lesson per entry with a one-line summary; record *why it mattered* and *how to apply it*; record confirmed-good approaches, not just mistakes; the Grader updates an existing lesson rather than writing a near-duplicate, and retires lessons proven wrong. Don't store what the blotter/transcripts already record — store the non-obvious conclusion.
7. **Ask for conclusions, not thinking.** Prompts request justifications as task output (`thesis`, `bear_case`, `grade_reasoning`) — never "show your reasoning/thinking step by step." Echo-your-reasoning instructions degrade output and trigger refusals on newer models.
8. **Steer with short principles, not enumerations.** Instruction-following is strong enough that one crisp sentence ("attack the strongest version of each proposal, not a strawman") beats a checklist of ten failure modes. Keep agent prompts short; revisit and prune instructions when upgrading models — over-prescriptive prompts written for older models degrade newer ones.

---

## 8. Implementation Phases

**Phase 1 — Skeleton & Message Bus.** Repo restructure; `Agent` base class (LLM wrapper w/ per-model prompt caching, JSON parse w/ one retry, cost meter); Scribe + transcript format; `DRY_RUN=1` mode (no orders, runs with market closed); **migrate the existing v2 `memory.json`** (trade log, realized P/L, strategy notes) into the new data files + Sheets archive — history is never dropped. The new `trade.yml` **carries over v2's workflow hardening**: `concurrency` group, `[skip ci]` commits, pull-rebase before push, `timeout-minutes`. *Deliverable: one fake end-to-end session producing a transcript + dashboard.json.*

**Phase 2 — Deterministic Staff.** Analyst (incl. the yfinance fundamentals/earnings fetcher in `datafeeds.py` it consumes), Compliance (numbered rules, unit-tested), Trader (v2 refactor + slippage logging).

**Phase 3 — LLM Staff & Meetings.** Researcher/CIO/Challenger/Risk/Grader prompts (written to the §7 rules); open + close pipelines; workflow update; Telegram. *Deliverable: first live paper session, cost printed in Actions log.*

**Phase 4 — Memory 2.0 & Archive.** `theses.json` lifecycle (created on buy, checked vs invalidation at close, archived on sell); Grader upgraded from its Phase-3 degraded mode (blotter + transcripts only) to real thesis-vs-outcome grading; Google Sheets multi-worksheet archive.

**Phase 5 — Dashboard MVP.** Single-page shell: ticker tape, hero, equity curve, Firm Chat, blotter. GitHub Pages live.

**Phase 6 — Dashboard Full.** The Floor with pixel avatars, treemap, stat chips, verdict stamps, performance row, events strip, polish + README.

**AMENDED 2026-08-13 — the executable build order is nine phases, not six.** See `docs/DECISIONS.md` D4–D5 for the phases above. Three changes:

- **A test spine comes first** (new Phase 1: dependency injection, recorded fixtures, fake clients, `DRY_RUN`). The plan above has no test phase, which leaves every other phase without a machine-checkable gate.
- **Phase 3 splits into 4a / 4b / 4c** — five agent prompts plus two pipelines plus a workflow plus Telegram plus the first live session is three or four phases of work, and prompt quality degrades across a long session with no gate to catch it.
- **The cutover is its own phase (5)** and **Memory 2.0 ships before the dashboard**, reversing "→ 5 (see it) → 4". `theses.json` is a write path with calendar lead time — every session without it permanently loses a thesis/outcome pair — while the dashboard is a read path that loses nothing by waiting and gains real data to render.

Resulting order: `0 harness → 1 test spine → 2 skeleton → 3 deterministic staff → 4a/4b/4c agents & pipelines → 5 CUTOVER → 6 memory 2.0 → 7 dashboard MVP → 8 dashboard full`.

Original order, for the record: 1 → 2 → 3 (company is alive) → 5 (see it) → 4 → 6.

---

*Paper trading only. Educational/engineering project, not financial advice; returns will be noisy and that's fine.*

