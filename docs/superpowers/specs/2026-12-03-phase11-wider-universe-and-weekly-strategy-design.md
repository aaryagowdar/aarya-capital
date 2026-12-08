# Phase 11: a wider universe, an all-day wire, and a self-written strategy

Written 2026-12-03 at about 01:00 CET. The owner approved the direction and asked for an autonomous overnight build, to be reviewed at 11:00. Nothing here is merged; merging to `main` makes it live at the next session.

## Why

The firm keeps trading the same few names: MSFT, TSM, XLE, GILD, JPM and CEG. The news isn't biased. The funnel is narrow:

- Alpaca news is filtered to held tickers.
- Google News runs 8 fixed topic queries, two of which ("semiconductor AI chips", "oil prices energy") are where TSM, XLE and CEG come from.
- Quant data covers only held names plus 8 fixed ETFs.
- Quiver is keyless, so it's empty.

The Researcher can only pick from what's in that block, so the book feeds itself. The owner's goal for the firm is "only goal is to make money and be good at it while following the rules in both the system and the spirit". They want the strategy to evolve on its own, weekly.

## Goals

1. **See the whole market.** Pull candidates from what the market is actually doing: most-active and top-mover lists, market-wide news across many outlets, retail attention, insider buying and congress trades.
2. **Gather all day, not 5 minutes before the bell.** A collector runs every 30 minutes whenever the laptop is on. It stores everything locally, so each meeting reads a day of context.
3. **Score sentiment per ticker** with the local model, at $0, with a lexicon fallback.
4. **Phase 11 proper:** a weekly scorecard, automatic promotion and demotion of shadow agents from measured evidence, and a Weekly Reviewer that rewrites the firm's playbook itself.
5. **Dashboard:** split the laptop era (since 2026-11-30) from all-time stats.

## Non-goals and anti-goals

- **No change to the six Compliance limits, `paper=True`, or the failure-policy table.** These are human-only (CLAUDE.md item 8). The Reviewer writes the playbook, which is strategy. It never writes rules.
- **No scraping of sites that ask not to be scraped** (Quiver), and no headless-browser Google search. Google already 429s plain RSS, and a scripted browser gets CAPTCHAs sooner. Every source used is a public feed or a free API.
- **No overnight / 23-hour trading.** It's parked by agreement.
- **Anti-goal:** the wider universe must not turn the firm into a penny-stock or warrant gambler. Today's top gainers include warrants up 300% at $0.03. That would follow the letter of the rules (per-trade ≤ 20%) and break their spirit ("diversified", "data before conviction"). The radar filters these out.
- **Anti-goal:** a collector that interferes with a live session. It never runs while a session holds the lock, and it never commits or pushes.

## Sources (all probed live on 2026-12-03)

| Source | What | Key? | Status |
|---|---|---|---|
| Alpaca screener | most actives (volume), top gainers/losers | existing Alpaca key | works |
| Alpaca news, unfiltered | market-wide wire, with symbols attached | existing | works |
| RSS: CNBC (top, markets), MarketWatch (top, pulse), WSJ markets, Nasdaq markets, Seeking Alpha currents, Investing.com, Benzinga, PR Newswire, BusinessWire, FT markets, Federal Reserve | headlines | none | all 200 |
| Google News (the 8 legacy terms) | headlines | none | works, intermittent 429 |
| ApeWisdom | Reddit mention counts and rank change, ~870 tickers | none | works |
| Tracefour | SEC Form 4 open-market buys (parsed), insider buying clusters, congress trades per member | none (60/h), CC BY 4.0 | works |
| Finnhub | general and merger news, company news, insider sentiment (MSPR), analyst recommendation trend, earnings calendar | `FINNHUB_API_KEY` (free) | works; its own sentiment and congress endpoints are paid (403) |
| SEC EDGAR current 8-K feed | material-event filings | needs `SEC_CONTACT_EMAIL` in env | works when the contact is set |
| StockTwits, Reddit direct, Yahoo RSS, Senate eFD, House/Senate Stock Watcher S3 | | | 403/404, not used |

## Design

### The wire (`bot/wire.py`, `bot/sources/`)

- A SQLite store at `data/wire/wire.sqlite`, gitignored. It's local state, like a cache. Losing it costs a day of context, nothing else.
- Each source is one fail-soft function (invariant 4). It returns `[]` on error, logs `[warn]`, and never retries or sleeps.
- Items are deduplicated by URL or id. Item kinds: `news`, `social`, `insider`, `congress`, `screen`, `analyst`.
- Retention is 7 days.

### The collector (`bot/collector.py`, `deploy/systemd/aarya-collect.*`)

- `python -m bot.collector` runs every 30 minutes at :10 and :40 New York time, every day. The timer isn't Persistent: a missed run is superseded by the next one.
- Runner: `run_session.sh collect`. It takes the shared lock **non-blocking**, so it skips if a session or monitor is running. It doesn't sync with origin and never commits.
- Order: fetch every source, store, score up to a capped batch of unscored news with the local model (time budget ~4 min), then prune.
- Ollama `keep_alive` for the collector is short, so 27 GB isn't pinned all day.

### Sentiment (`bot/sentiment.py`)

- The local model scores each headline in batches of 20, with a JSON schema. It returns, per headline, the tickers it is *about* (validated against the asset list), sentiment from −1 to +1, and relevance from 0 to 1.
- If Ollama is down, a small finance lexicon scores the headline and marks it `sent_by: "lexicon"`. Tickers then come only from provider symbols, cashtags and `(NYSE: X)` patterns.

### The radar (`bot/radar.py`)

At gather time, the radar aggregates the wire over the last 24 hours (36 h for the open session, to include overnight) per ticker:

- news mentions and distinct sources
- relevance-weighted mean sentiment
- Reddit mentions and their 24 h change
- insider purchase dollars and clusters
- congress buys
- screener membership

**Quality filter:**
- Alpaca says the asset is tradable.
- The symbol is plain (`^[A-Z]{1,5}$`, so no warrants, rights or units).
- The name doesn't match leveraged or inverse ETF patterns.
- Price is at least $5.
- 20-day average dollar volume is at least $10 M.

**Scoring:**
- Each signal is a z-score, combined with weights. The defaults are in code. The Weekly Reviewer may retune them within bounds that Python enforces.
- The top 30 non-held names become the radar. Their bars are fetched, and the Analyst computes the same quant columns it computes for candidates.
- A ticker can make the radar on one strong signal, but attention alone (Reddit) is capped so a pure meme spike can't top the list.

**In the shared block:**
- Two new sections: `MARKET RADAR` and `HEADLINES BY TICKER` (up to 3 per radar name, each with its sentiment).
- The radar snapshot is also written to `data/radar/<date>-<session>.json` (committed). That's the forward record the scorecard measures.
- The block is still built once at gather time, so invariant 2 holds.

**Insider and congress section:** if `QUIVER_API_KEY` is empty, the existing filings section is filled from Tracefour, in the same row shape.

### Researcher

- Candidates go from 5–8 to **6–12**.
- The prompt makes the radar the primary hunting ground. It requires at least half the candidates to come from outside the current book, and a repeat of the last session's candidate needs a fresh catalyst.
- The CIO prompt is unchanged apart from being told the radar exists. The limits are unchanged: ≤ 4 trades/session is still Compliance's.

### Phase 11: scorecard (`bot/scorecard.py`)

Computed weekly, written to `data/scorecard.json`:

- **Firm:** week and era return vs SPY, closed-thesis win rate, average winner and loser, turnover.
- **Signals (forward record):**
  - radar top 10 vs SPY at +1 and +5 trading days
  - ticker-analyst brief stance vs the +5 day move
  - regime label vs SPY +5 day return
- **Agents:**
  - CIO closed-trade P/L
  - Risk vetoes vs the vetoed name's forward return (did a veto avoid a loss?)
  - Challenger objections vs outcome, where recorded

### Phase 11: promotion (`bot/promotion.py`)

- `data/modes.json` overlays `bot/models.toml` modes. `load_modes` reads both.
- **shadow → live** when at least 20 graded predictions span at least 10 trading days, the hit rate is at least 55%, and it beats the base rate by at least 5 points.
- **live → shadow** when the trailing 20 hit rate falls below 50%.
- The monitor is never auto-promoted, because it has no measurable prediction. It's report-only.
- `tests/test_advisory.py` invariants hold: a shadow agent's output never reaches the CIO.

### Phase 11: the Weekly Reviewer (`bot/weekly.py`, `bot/agents/weekly_reviewer.py`)

- **Schedule:** Saturdays at 10:00 New York time (`aarya-weekly.timer`). Chain `opus → local_think` (already in `models.toml`).
- **Reads:**
  - the week's transcripts (condensed)
  - trades, theses (open and closed) and lessons
  - the scorecard
  - the radar hit record
  - the current playbook and its history
  - the charter
- **Writes:**
  - `data/strategy/playbook.json`: the current playbook, versioned
  - `data/strategy/history/<date>.json`
- **Playbook fields:**
  - `thesis`: the firm's current market view
  - `focus` and `avoid` themes
  - `entry_rules[]` and `exit_rules[]`, within the charter
  - `sizing_guidance`
  - `researcher_guidance`
  - `radar_weights`: bounded in Python
  - `changes[]`, each with a reason
  - `expected_effect`
  - `rules_attestation`
- **Guard (Python, deterministic):** the playbook is rejected, and the previous one kept, if it:
  - mentions shorting, options, margin, leverage or inverse ETFs
  - claims to change a Compliance limit
  - exceeds length caps
  - has radar weights out of bounds

  A rejected playbook is logged, and the rejection is kept in history.
- **Where it shows up:** the shared block gets `THE FIRM'S CURRENT PLAYBOOK` right after the charter. The charter says the playbook is subordinate to it.
- **Day one:** with no playbook yet, the section says so and the firm runs on the charter alone.

### Dashboard

- An era toggle: **Laptop era (since 2026-11-30)** is the default, the other option is **All time**. It filters the equity curve, stats, blotter and performance row.
- A small "Current playbook" panel, if one exists.

## Decided by the owner

- The build order: universe first, then Phase 11, with overnight trading parked.
- The Reviewer changes the strategy itself, with no approval step, under the rules and their spirit.
- No Quiver scraping, because it costs too much. Free sources only.
- The SEC contact email comes from env (`SEC_CONTACT_EMAIL`), set by the owner.
- Finnhub's free key goes in env, and the webhook secret isn't used.
- Laptop-era stats are kept separate from the old ones.

## Left to the builder (my calls, flagged for review)

- Radar size 30, filters ($5 price, $10 M dollar volume, no leveraged ETFs), and default weights.
- Collector cadence: every 30 min, every day, at :10/:40 NY.
- Promotion thresholds (20 predictions / 55% / +5 pts).
- Weekly Reviewer timing: Saturday 10:00 NY.
- Excluding leveraged ETFs is done in the radar only. Making it a hard Compliance rule is **a proposal for the owner**, since Compliance limits are human-gated.
