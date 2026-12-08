# Aarya Capital

> **Public snapshot.** This is a clean copy of the owner's private development repo, published with a fresh history, so the commit log here starts at publication. Paper trading only.

A nine-agent investment firm that trades a **paper (fake money) Alpaca account** twice every
weekday, with Claude in the seats that require judgement and plain Python in the seats that
require rules.

It is not one model deciding what to buy. A Quant Analyst builds the tables, a Researcher writes
the morning briefing, a CIO proposes, a Challenger argues against the proposal *without being
shown it*, a Risk Manager sizes or vetoes, a Compliance engine applies seven hard limits, a Trader
places what survives, a Grader marks the firm's homework at the close, and a Scribe writes the
whole meeting down. Everything the firm said is kept, and a local terminal renders it.

> ⚠️ **Educational experiment. Not financial advice.** The strategy has no proven edge. The
> Alpaca client is constructed with `paper=True` hardcoded and that is never parameterised — but
> the same code pointed at live keys would trade real money, so do not point it at live keys.

---

## The nine agents

| # | Seat | Model (primary → fallback) | Fails |
|---|---|---|---|
| 1 | **Quant Analyst** — positions, momentum windows, movers, index table | Python, $0 | soft |
| 2 | **Researcher** — the morning briefing, top story, candidate catalysts | local Qwen → Haiku | open |
| 3 | **The Boss (CIO)** — proposals, then final orders after the argument | Opus → Sonnet → local Qwen (thinking) | **closed** |
| 4 | **Challenger** — devil's advocate, given the ideas but never the thesis | local Qwen (thinking) → Haiku | open |
| 5 | **Risk Manager** — regime read, then approve / downsize / veto per name | Sonnet → local Qwen (thinking) | **closed** |
| 6 | **Compliance** — the seven hard rules; emits final *sized* orders | Python, $0 | n/a |
| 7 | **Trader** — places orders, polls for fills, records slippage | Python, $0 | n/a |
| 8 | **Grader** — report cards and lessons, from outcomes not self-assessment | local Qwen → Haiku | never blocks |
| 9 | **Scribe** — transcripts, blotter, dashboard aggregate, Sheets archive | Python, $0 | never blocks |

**Where the models run.** Two backends and no API key. **Local:** Qwen 3.6 35B (`qwen3.6-35b-a3b`)
on the laptop through Ollama. **Claude:** Opus, Sonnet and Haiku through the Claude Code CLI
(`claude -p`) on the owner's Claude subscription. Python seats cost nothing. The ticker analysts,
the sentiment scorer and the regime and midday-monitor agents are advisory: a shadow agent is
recorded in the transcript but its output never reaches the CIO until it is promoted on measured
evidence. Per-agent routing lives in `bot/models.toml` (DECISIONS D6, C8, C14).

**Fails closed** means the session ends with no orders placed. **Fails open** means the session
continues and the next agent is *told, in words, that the input is missing* — a silent gap reads
as a confident empty answer, which is worse than no answer.

The Challenger not seeing the CIO's thesis is deliberate and enforced by a whitelist filter with
a test on both directions: fresh-context verification is the point, and a leak would break
nothing visible.

## The seven hard rules

Compliance is the single source of truth for these. No other module re-implements them, and each
ruling cites its number so the dashboard can stamp **⛔ DENIED (Rule 4)** rather than a shrug.

1. **Long only.** A SELL is valid only for a ticker currently held. Never opens a short.
2. **Per-trade allocation ≤ 20%** of portfolio value.
3. **Position ≤ 30%** of portfolio value *post-trade*, recomputed against fills already made this
   session.
4. **Valid, tradable US ticker** — present on the assets endpoint *and* carrying a live price.
5. **Sufficient available cash**, decremented across the session.
6. **≤ 4 trades per session**, counted against *approved* orders only — a rejected order does not
   consume a slot. (v2 got this wrong; the fix is in `bot/agents/compliance.py`.)
7. **No leveraged or inverse products** on a BUY: no 2x/3x, Ultra, UltraShort, inverse, Bear or
   "Short <index>" funds or notes. Selling one already held is always allowed. Owner's decision, 2026-12-03.

Changing any of these six numbers requires a human. They are not configuration and are never read
from the environment.

## When it runs

Five scheduled sessions and two background jobs, run by systemd timers on the owner's laptop
(`deploy/systemd/`, New York time):

| Job | When (Mon–Fri unless noted) |
|---|---|
| **open** meeting | 09:35 |
| **midday** monitor (alerts only) | hourly, 10:00–15:30 |
| **close** meeting | 15:00 |
| wire collector (no orders) | every 30 minutes, at :10 and :40 |
| weekly review (Saturday) | 10:00 |

`deploy/run_session.sh` takes a lock, fast-forwards to `origin/main`, runs the job, and commits and
pushes only `data/`. A code change reaches the next session once it is on `main`.

If the market has already closed by
the time a run starts, the session enters **review-only** mode: the Trader is skipped, but the
Analyst, the CIO review, the Grader and the Scribe all still run, so the equity snapshot and the
day's lessons are never silently lost.

---

## Running it yourself

Python 3.12. `pip install -r requirements.txt` (plus `requirements-dev.txt` for the test suite).

### A dry session, offline, at zero API cost

```bash
pytest -q                                    # the full suite: no network, no API calls

python -m bot.main --dry-run \
  --fixtures tests/fixtures/session_2026-08-13_open \
  --session open \
  --data-dir /tmp/v3check                    # ALWAYS pass --data-dir on a fixture run
python -m tools.validate_contracts /tmp/v3check
```

**`--data-dir` is not optional on a fixture run.** Without it, the run writes into the real
`data/` and a fixture transcript overwrites that day's actual session record, because the filename
is `<date>-<session>.json` either way. `--dry-run` is offline with respect to the *network*; with
respect to the filesystem it is a real writer.

What `DRY_RUN=1` guarantees: no order is ever placed, no Google Sheet is written, no Telegram
message is sent. What it deliberately does *not* do: skip writing `data/` — that is the point of
the mode.

### The dashboard

```bash
cd dashboard
npm install
npm run dev            # http://localhost:5173 — reads ../data/ straight off disk
npm run snapshot       # one self-contained HTML with the data inlined, for viewing offline
npm run test           # includes an axe accessibility smoke
```

The terminal is **local only** and is never hosted (see `docs/DECISIONS.md` D2). The Vite dev
server maps `/data/**` onto the repo's `data/` directory, so a read is instant and cannot be
stale — which is why there is no polling, no CDN cache-busting and no refresh indicator anywhere
in it. Its TypeScript types are generated from `schemas/`, so a contract drift between the Scribe
and the UI is a build error rather than a blank panel found three weeks later.

`npm run snapshot` writes `dashboard/snapshot/aarya-terminal.html`, which carries the **entire
trade record** inlined. That directory is gitignored. Do not commit one, and think before mailing
one.

---

## Secrets

They live in `~/.config/aarya-capital/env` on the laptop (template: `deploy/env.template`), read in
exactly one place (`bot/config.py`). None is
required for the test suite or for a `--fixtures` run — every client is constructed lazily and
swapped for a fake.

| Secret | Required? | What it is for |
|---|---|---|
| `ALPACA_API_KEY` | yes | Alpaca **paper** key id |
| `ALPACA_SECRET_KEY` | yes | Alpaca **paper** secret |
| `QUIVER_API_KEY` | optional | Congressional trade data. Absent → that feed returns empty and the session continues |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | optional | The permanent Sheets archive. The whole `.json` file, pasted |
| `GOOGLE_SHEET_NAME` | optional | Sheet name, default `Trading Bot Log` |
| `TELEGRAM_BOT_TOKEN` | optional | One push per session. An unconfigured bot is not an error |
| `TELEGRAM_CHAT_ID` | optional | Where that push goes |

Every external feed fails soft: it returns `{}` or `[]`, logs a `[warn]`, and never raises, retries
or sleeps. A dead wire degrades the briefing; it does not stop the firm.

This is a paper-trading project. No live brokerage account is connected, and `data/` holds the
full paper-trading record: trades, equity, agent transcripts and strategy notes.

---

No Anthropic API key is used or wanted. The Claude seats run on the subscription, and
`ClaudeCodeBackend` strips API credentials from the CLI's environment on purpose.

## What requires a human

Stop and ask; never do these unattended.

1. Creating, reading or rotating any secret in `~/.config/aarya-capital/env`.
2. Changing repo visibility.
3. Creating the Telegram bot (@BotFather) and obtaining the chat id.
4. Creating the Google service account and sharing the Sheet with it.
5. Any change to a systemd timer in `deploy/systemd/` (its schedule runs live trades).
6. Changing `paper=True`, any of the seven Compliance limits, or the failure-policy table.
7. Any `git push`.

---

## Layout

```
bot/          config.py clients.py main.py pipeline.py datafeeds.py notify.py archive.py theses.py agents/
data/         dashboard.json transcripts/ trades.json lessons.json theses.json costs.json
schemas/      one JSON Schema per agent output — the single source of truth for every contract
tests/        fixtures/ fakes/ test_*.py
tools/        validate_contracts.py check_cache_discipline.py estimate_cost.py live_smoke.py …
dashboard/    React + Vite + Tailwind, local only
PLAN.md       the product spec
docs/         DECISIONS.md divergences · BUILD_LOG.md history · LESSONS.md scar tissue
```

`CLAUDE.md` carries the invariants. `docs/LESSONS.md` carries everything that has already gone
wrong once, and is worth more than this file.
