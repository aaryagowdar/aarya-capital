"""The two daily meetings, wired end to end (PLAN.md section 2).

    OPEN   Analyst -> Researcher -> CIO proposals -> Challenger -> Risk
           -> CIO final orders -> Compliance -> Trader -> Scribe
    CLOSE  Analyst -> CIO manage-the-book -> Risk -> Compliance -> Trader
           -> Grader -> Scribe

One challenge round, no loops, and **no sleeps between agent calls** - the
prompt cache TTL is five minutes and the whole point of the shared block is
that the second call of a model tier reads what the first one wrote.

Four things in this module are load-bearing beyond "call the agents in order":

**1. The shared block is built once, before the first LLM call, and never
touched again.** It carries the cache breakpoint, so every call in the session
must send it byte-identically (invariant 2). That is why it holds only what
exists *before* the meeting starts - the charter, the book, the quant tables,
the feeds, the firm's own record - and why everything the meeting itself
produces (proposals, rebuttals, verdicts, the Researcher's candidate table)
travels in the agent-specific message, appended after the breakpoint.

**2. Risk's verdicts are enforced in Python, not by the prompt.** The CIO
prompt says a veto stands; a prompt is guidance, not a control. `apply_risk_
verdicts` drops vetoed tickers and clamps downsized ones before the orders
reach Compliance, which enforces the six hard rules and knows nothing about
Risk.

**3. Review-only mode.** The close session is targeted at 15:00 ET because
The old GitHub cron fired 15-50 minutes late routinely (docs/LESSONS.md), and
a late start on the laptop has the same effect, so a run can land after the
16:00 bell. If the market is already closed, the Trader is
skipped entirely - but the Analyst, the CIO's review, the Grader and the
Scribe all still run, so the equity snapshot and the session's lessons are
never silently dropped.

**4. The failure policy is the pipeline's, not the exception's.** A
FAIL_CLOSED agent raises `SessionAborted`; this module catches it, records the
abort and the tokens it burned, and returns a result carrying *no orders*.
Everything downstream of the abort simply does not run.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

import requests

from bot.agents.analyst import Analyst
from bot.agents.base import SessionAborted, load_prompt, render_section
from bot.agents.challenger import Challenger, rebuttal_summary
from bot.agents.cio import CIO, orders_summary, proposal_summary
from bot.agents.compliance import Compliance, ComplianceReport, SizedOrder, orders_from_payload
from bot.agents.grader import Grader, grader_summary
from bot.agents.researcher import Researcher, briefing_summary, candidate_tickers
from bot.agents.risk import Risk, compute_risk_inputs, risk_summary, verdict_by_ticker
from bot.agents.scribe import Scribe
from bot.agents.ticker_analyst import (
    TickerAnalyst,
    briefs_summary,
    coverage,
    ticker_evidence,
    total_usage,
)
from bot.agents.trader import Trader
from bot.config import Config
from bot.datafeeds import (
    MARKET_SNAPSHOT_SYMBOLS,
    fetch_alpaca_news,
    fetch_bars,
    fetch_earnings_dates,
    fetch_fundamentals,
    fetch_google_rss,
    fetch_latest_prices,
    fetch_portfolio_history,
    fetch_portfolio_state,
    fetch_quiver_congress,
    fetch_quiver_insiders,
    make_asset_checker,
    make_asset_namer,
    make_broad_checker,
    make_price_lookup,
)
from bot.llm.router import load_routing
from bot import allocation as allocation_mod
from bot.agents.compliance import check_retag
from bot.allocation import SAFE_ORDER, norm_horizon, norm_sleeve
from bot.beliefs import load_beliefs, render_beliefs
from bot.playbook import load_playbook, render as render_playbook
from bot.promotion import load_overlay, overlay_modes
from bot.radar import build_radar, filings_rows
from bot.wire import Wire, iso, wire_path
from bot.monitor import ALERTS_FILE, alerts_for
from bot.regime import REGIME_SYMBOLS, compute_regime, regime_summary
from bot import reconcile as reconcile_mod
from bot.theses import (
    apply_retags,
    apply_session,
    check_open_theses,
    due_reviews,
    empty_theses,
    load_theses,
    render_open_theses,
    render_thesis_outcomes,
)

logger = logging.getLogger(__name__)

# The safe sleeve's ETFs always get a quant row (Phase 12); one source of truth.
SAFE_TICKERS = SAFE_ORDER

SONNET = "claude-sonnet-5"
HAIKU = "claude-haiku-4-5"

# How much of the firm's own record goes into the shared block. Windowed
# rather than unbounded: this text is paid for on every call of the session,
# and the oldest rows stop informing today's decision long before they stop
# costing tokens (PLAN.md section 3 - "news truncated; memory windowed").
MEMORY_TRADES_WINDOW = 12
MEMORY_LESSONS_WINDOW = 8

# Sessions of meeting record the Grader reads back, today's included. Three is
# not a round number, it is the grading unit: at a close session it means
# yesterday's close, this morning's open, and this afternoon's own meeting -
# the full arc of a decision made at the open and revisited at the close.
#
# It is also the most expensive input in the system. `render_meeting` includes
# every agent payload, so each transcript is thousands of tokens of *fresh*
# (uncached) input on a Haiku call - `tools/estimate_cost.py` shows this one
# window dominating the entire close session. Widen it only with that number
# in front of you.
GRADER_TRANSCRIPT_WINDOW = 3

# A blotter record's thesis is truncated in the shared block only - the full
# text stays in data/trades.json and in the transcript.
THESIS_PREVIEW_CHARS = 220

_ABORT_STATUS = {"cio": "aborted_cio_failure", "risk": "aborted_risk_failure"}
_ABORT_MODEL = {"cio": SONNET, "risk": HAIKU}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# Advisory agents and their committed modes (bot/models.toml). Read once per
# session at gather time, so a weekly promotion takes effect at the next
# session and never mid-meeting.
ADVISORY_AGENTS = ("regime", "ticker_analyst", "monitor")


def load_modes() -> dict[str, str]:
    """`{agent: off|shadow|live}`. An unreadable table means every advisory
    agent is off: they are optional, and failing toward less is the rule."""
    try:
        routing = load_routing()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] bot/models.toml unreadable, advisory agents off: %s", exc)
        return {name: "off" for name in ADVISORY_AGENTS}
    return {name: routing.mode(name) for name in ADVISORY_AGENTS}


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------
@dataclass
class SessionClients:
    """Every external dependency a session has, in one injectable bundle.

    Built by `bot.main.build_clients` - either from `bot/clients.py` (the real
    thing) or from `tests/fakes` (the --fixtures swap). Nothing under bot/
    constructs any of these at import time, which is what makes the whole
    pipeline runnable offline.
    """

    trading: Any
    data: Any
    news: Any
    llm: Any
    # RSS and Quiver are plain HTTP; yfinance is reached through its own
    # getters. All three are injected so a fixture run makes no network call.
    http_get: Callable[..., Any] = requests.get
    info_getter: Callable[[str], dict[str, Any]] | None = None
    calendar_getter: Callable[[str], Any] | None = None


@dataclass
class SessionData:
    """Everything fetched before the first LLM call, plus the shared block
    built from it.

    `shared_block` is **frozen at gather time and must never be rebuilt**. The
    meeting does add to `bars` and `prices` later - the Researcher's
    candidates are not known until it has spoken - so a second
    `build_shared_block(data)` mid-session would produce a different string,
    and every call after it would miss the cache silently (invariant 2).
    """

    date: str
    session: str
    market_open: bool
    portfolio: dict[str, Any]
    tables: dict[str, Any]
    bars: dict[str, list[dict[str, Any]]]
    prices: dict[str, float]
    fundamentals: dict[str, dict[str, Any]]
    news: list[dict[str, Any]]
    rss: dict[str, list[str]]
    congress: list[dict[str, Any]]
    insiders: list[dict[str, Any]]
    earnings: dict[str, str]
    equity_series: list[float | None]
    prior_trades: list[dict[str, Any]]
    prior_lessons: list[dict[str, Any]]
    prior_transcripts: list[dict[str, Any]]
    # Already checked against today's prices by `gather_session_data`, so the
    # `invalidation_triggered` flags in here are current as of this session.
    prior_theses: dict[str, Any] = field(default_factory=empty_theses)
    regime: dict[str, Any] = field(default_factory=dict)
    # Today's midday-monitor alerts; loaded only when the monitor is `live`.
    alerts: list[dict[str, Any]] = field(default_factory=list)
    modes: dict[str, str] = field(default_factory=dict)
    # Phase 11: the market radar built from the all-day wire, and the
    # Weekly Reviewer's playbook. Both empty/None before Phase 11 data exists,
    # and the block then says so - the session runs exactly as it did.
    radar: dict[str, Any] = field(default_factory=dict)
    playbook: dict[str, Any] | None = None
    # Phase 12: sleeve targets vs actuals and the drawdown brake
    # (bot/allocation.py), and the firm's curated beliefs (bot/beliefs.py).
    allocation: dict[str, Any] = field(default_factory=dict)
    beliefs: list[dict[str, Any]] = field(default_factory=list)
    # Owner request R1: broker positions vs open theses vs the fill log
    # (bot/reconcile.py). Empty means the three records agree.
    reconcile_flags: list[dict[str, Any]] = field(default_factory=list)
    shared_block: str = ""

    def mode(self, agent: str) -> str:
        return self.modes.get(agent, "off")


@dataclass
class MeetingResult:
    """What the meeting produced. `status` is the transcript's status field;
    `orders` is what Compliance approved, `blotter` what the Trader recorded."""

    status: str = "completed"
    mode: str = "dry_run"
    review_only: bool = False
    payloads: dict[str, Any] = field(default_factory=dict)
    compliance: ComplianceReport | None = None
    orders: list[SizedOrder] = field(default_factory=list)
    blotter: list[dict[str, Any]] = field(default_factory=list)
    risk_adjustments: list[str] = field(default_factory=list)
    tables: dict[str, Any] = field(default_factory=dict)
    # Seeded from the checked record at gather time, so an aborted session
    # still persists the invalidations that fired today - the CIO failing is
    # not a reason to forget that a thesis broke.
    theses: dict[str, Any] = field(default_factory=empty_theses)
    closed_theses: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Gathering
# ---------------------------------------------------------------------------
def market_is_open(trading_client: Any) -> bool:
    """Alpaca's own clock. **Fails closed**: an unreadable clock means the
    session runs review-only rather than guessing that the bell has not rung.
    Not knowing must never mean trade - the same rule as the Trader's fuse."""
    try:
        return bool(trading_client.get_clock().is_open)
    except Exception as exc:
        logger.warning("[warn] market clock unavailable, treating the market as closed: %s", exc)
        return False


def gather_session_data(
    clients: SessionClients,
    config: Config,
    session: str,
    *,
    now: Callable[[], datetime] = _utcnow,
    data_dir: Path = Path("data"),
    modes: dict[str, str] | None = None,
) -> SessionData:
    """Every fetch this session makes, all of it before the first LLM call.

    yfinance in particular must be fetched here rather than between agent
    calls: it is the one feed with a wall-clock risk, and a ten-second stall
    mid-meeting is ten seconds of a five-minute cache TTL (PLAN.md section 3).
    """
    portfolio = fetch_portfolio_state(clients.trading)
    held = [str(h["ticker"]).upper() for h in portfolio.get("holdings", [])]
    symbols = sorted(set(held) | set(MARKET_SNAPSHOT_SYMBOLS))

    bars = fetch_bars(clients.data, symbols)
    prices = fetch_latest_prices(clients.data, symbols)
    fundamentals = fetch_fundamentals(held, info_getter=clients.info_getter)
    earnings = fetch_earnings_dates(held, calendar_getter=clients.calendar_getter)
    news = fetch_alpaca_news(clients.news, held)
    rss = fetch_google_rss(http_get=clients.http_get)
    congress = fetch_quiver_congress(config.quiver_api_key, http_get=clients.http_get)
    insiders = fetch_quiver_insiders(config.quiver_api_key, http_get=clients.http_get)
    equity_series = fetch_portfolio_history(clients.trading)
    # Committed defaults (bot/models.toml) with the weekly scorecard's
    # promotions on top (data/modes.json). `off` in the toml always wins.
    modes = overlay_modes(load_modes(), load_overlay(data_dir)) if modes is None else dict(modes)

    tables = Analyst(clock=now).run(
        portfolio, bars=bars, prices=prices, fundamentals=fundamentals
    )

    # Checked here rather than after the meeting, because a fired invalidation
    # is an input to the meeting: the CIO has to see it before it decides, and
    # the shared block is frozen the moment this function returns.
    date = now().strftime("%Y-%m-%d")
    playbook = load_playbook(data_dir)
    wire_items = Wire(wire_path(data_dir)).since(iso(now() - timedelta(days=WIRE_LOOKBACK_DAYS)))
    radar = _gather_radar(
        clients, portfolio, bars, prices, wire_items,
        held=held, now=now(), session=session, data_dir=data_dir, playbook=playbook,
    )
    if not config.quiver_api_key and wire_items:
        # No Quiver key (it costs too much): the same section, filled from the
        # wire's Tracefour rows - parsed public filings, CC BY 4.0. Fails soft
        # like the feed it replaces: a malformed row means an empty section.
        try:
            congress, insiders = filings_rows(wire_items, now=now())
        except Exception as exc:  # noqa: BLE001
            logger.warning("[warn] wire filings unavailable this session: %s", exc)
    regime = _gather_regime(clients, bars, prices, now().date()) if modes.get("regime", "off") != "off" else {}
    theses, newly_fired = check_open_theses(load_theses(data_dir / "theses.json"), prices, date)
    if newly_fired:
        logger.warning(
            "[warn] %d invalidation(s) fired today: %s",
            len(newly_fired), ", ".join(str(t.get("ticker")) for t in newly_fired),
        )

    data = SessionData(
        date=date,
        session=session,
        market_open=market_is_open(clients.trading),
        portfolio=portfolio,
        tables=tables,
        bars=bars,
        prices=prices,
        fundamentals=fundamentals,
        news=news,
        rss=rss,
        congress=congress,
        insiders=insiders,
        earnings=earnings,
        equity_series=equity_series,
        prior_trades=load_json_list(data_dir / "trades.json"),
        prior_lessons=load_json_list(data_dir / "lessons.json"),
        prior_transcripts=recent_transcripts(data_dir / "transcripts"),
        prior_theses=theses,
        regime=regime,
        alerts=alerts_for(data_dir / ALERTS_FILE, date) if modes.get("monitor", "off") == "live" else [],
        modes=modes,
        radar=radar,
        playbook=playbook,
        allocation=allocation_mod.compute_state(portfolio, theses, playbook, data_dir),
        beliefs=load_beliefs(data_dir),
    )
    data.reconcile_flags = reconcile_mod.reconcile(portfolio.get("holdings") or [], theses, data.prior_trades)
    if data.reconcile_flags:
        logger.warning(
            "[warn] reconciliation found %d disagreement(s): %s", len(data.reconcile_flags),
            ", ".join(f"{f['kind']}:{f['ticker']}" for f in data.reconcile_flags),
        )
    data.shared_block = build_shared_block(data)
    return data


# How far back the session reads the wire: a month covers the congressional
# disclosure window; news is narrowed to a day or so inside the radar.
WIRE_LOOKBACK_DAYS = 31
RADAR_QUANT_FIELDS = ("day_pct", "momentum_5d_pct", "momentum_20d_pct", "pct_off_high", "volatility_20d_pct")


def _gather_radar(
    clients: SessionClients,
    portfolio: dict[str, Any],
    bars: dict[str, list[dict[str, Any]]],
    prices: dict[str, float],
    wire_items: list[dict[str, Any]],
    *,
    held: list[str],
    now: datetime,
    session: str,
    data_dir: Path,
    playbook: dict[str, Any] | None,
) -> dict[str, Any]:
    """The radar plus the Analyst's quant columns for every name on it.

    Fails soft as a whole: the radar is a widening of the funnel, never a
    dependency, so any error here means "no radar this session" and a [warn],
    not a lost meeting. The radar's bars and prices are merged into the
    session's own dicts *after* the holdings tables were computed, so nothing
    already rendered changes - they only save the Researcher's candidates a
    second fetch later."""
    if not wire_items:
        return {}
    try:
        assets = Wire(wire_path(data_dir)).get_meta("assets", {}) or {}
        radar = build_radar(
            wire_items, assets=assets, held=held, now=now, session=session,
            # Names already fetched this session (the snapshot ETFs, the book)
            # are reused, not re-requested - but they must still be *returned*,
            # or the radar would judge them illiquid for want of bars.
            fetch_bars=lambda t: {
                **{s: bars[s] for s in t if s in bars},
                **fetch_bars(clients.data, [s for s in t if s not in bars]),
            },
            fetch_prices=lambda t: {
                **{s: prices[s] for s in t if s in prices},
                **fetch_latest_prices(clients.data, [s for s in t if s not in prices]),
            },
            weights=(playbook or {}).get("radar_weights"),
        )
        new_bars, new_prices = radar.pop("bars", {}), radar.pop("prices", {})
        merged_bars = {**new_bars, **bars}
        merged_prices = {**new_prices, **prices}
        tickers = [r["ticker"] for r in radar["rows"]]
        quant = {
            r["ticker"]: r
            for r in Analyst(clock=lambda: now).run(
                portfolio, bars=merged_bars, prices=merged_prices, candidates=tickers
            ).get("candidates", [])
        }
        for row in radar["rows"]:
            q = quant.get(row["ticker"]) or {}
            for key in RADAR_QUANT_FIELDS:
                row[key] = q.get(key)
        for key, value in new_bars.items():
            bars.setdefault(key, value)
        for key, value in new_prices.items():
            prices.setdefault(key, value)
        logger.info(
            "[radar] %d names on the radar from %d tickers on the wire (%s)",
            len(radar["rows"]), radar["stats"]["tickers_seen"], radar["stats"],
        )
        return radar
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] radar unavailable this session: %s", exc)
        return {}


def _gather_regime(
    clients: SessionClients,
    bars: dict[str, list[dict[str, Any]]],
    prices: dict[str, float],
    as_of: Any,
) -> dict[str, Any]:
    """The regime's extra sector/QQQ bars live in their own dict: merging them
    into `bars` would change nothing today but would put eleven ETFs into any
    table that ever iterates bars rather than a fixed symbol list."""
    extra = [s for s in REGIME_SYMBOLS if s not in bars]
    regime_bars = dict(bars)
    regime_prices = dict(prices)
    if extra:
        regime_bars.update(fetch_bars(clients.data, extra))
        regime_prices.update(fetch_latest_prices(clients.data, extra))
    return compute_regime(regime_bars, regime_prices, as_of)


def load_json_list(path: Path) -> list[dict[str, Any]]:
    """A rolling data file, or `[]`. Never raises: a corrupt or absent
    memory file degrades the briefing, it does not stop the session."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
        logger.warning("[warn] %s could not be read: %s", path, exc)
        return []
    return [row for row in payload if isinstance(row, dict)] if isinstance(payload, list) else []


def recent_transcripts(
    transcripts_dir: Path, limit: int = GRADER_TRANSCRIPT_WINDOW
) -> list[dict[str, Any]]:
    """The last few session transcripts, oldest first, for the Grader.

    Sorted by filename, which is `<date>-<session>.json` - `close` sorts
    before `open` within a day, so this is chronological except for same-day
    ordering, which the Grader reads from each transcript's own session field.
    """
    if not transcripts_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(transcripts_dir.glob("*.json"))[-limit:]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
            logger.warning("[warn] transcript %s could not be read: %s", path, exc)
            continue
        if isinstance(payload, dict):
            out.append(payload)
    return out


# ---------------------------------------------------------------------------
# The shared block (invariant 2, DECISIONS C1)
# ---------------------------------------------------------------------------
def build_shared_block(data: SessionData) -> str:
    """The cached prefix every agent in this session sees, byte for byte.

    Two rules govern what may appear here. It must be **stable within the
    session** - nothing derived from a call-time clock, no per-call ids - or
    the cache misses on every call after the first and nobody notices, because
    a cache miss is silent (DECISIONS C1). And it must be **big**: the Haiku
    minimum cacheable prefix is 4096 tokens and three of the five LLM agents
    are Haiku, so a short block means the caching design buys nothing. If it
    ever measures short, pad it with the charter - never shrink it.
    """
    sections = [
        _header(data),
        # First after the header, so every seat reads it before the book:
        # an orphan or a stale thesis changes what every number below means.
        "=== POSITION RECONCILIATION - BROKER VS THESES VS FILLS ===\n"
        + reconcile_mod.render(data.reconcile_flags),
        load_prompt("charter"),
        render_section(
            "WHAT THIS FIRM HAS LEARNED",
            render_beliefs(data.beliefs),
            "No beliefs yet: the Weekly Reviewer distils them from lessons and graded "
            "strategy decisions, so this fills in as the firm builds a record.",
        ),
        render_section(
            "THE FIRM'S CURRENT PLAYBOOK",
            render_playbook(data.playbook),
            "No playbook yet: the Weekly Reviewer has not written one, so the firm runs on "
            "the charter alone.",
        ),
        render_section(
            "THE FIRM'S ALLOCATION - SLEEVE TARGETS VS THE BOOK",
            allocation_mod.render(data.allocation, due_reviews(data.prior_theses, data.date))
            if data.allocation else "",
            "No allocation could be computed this session.",
        ),
        # The handbook is here for two reasons at once, and both are real.
        # It is the standing context every seat benefits from - the meeting
        # order, the six limits, what each column means and where it came
        # from, and the null-is-not-zero rule - which is precisely the kind of
        # durable material a cached prefix should be made of. It is also what
        # keeps this block above the 4096-token Haiku floor on a session where
        # the feeds are dead and the firm has no memory yet: measured without
        # it, that session's block comes in around 1,600 tokens and caching
        # silently stops happening (DECISIONS C1). The instruction there is
        # explicit - pad the block, never shrink it.
        load_prompt("handbook"),
        render_section(
            "THE BOOK - POSITIONS AND P/L",
            {"portfolio": data.tables.get("portfolio"), "pl": data.tables.get("pl")},
            "The account returned no portfolio figures this session.",
        ),
        render_section(
            "QUANT TABLE - HOLDINGS",
            data.tables.get("holdings"),
            "The firm holds no positions right now; the book is entirely cash.",
        ),
        render_section(
            "MARKET SNAPSHOT",
            {
                "indices": data.tables.get("indices"),
                "movers": data.tables.get("movers"),
                "regime_inputs": data.tables.get("regime_inputs"),
            },
            "No market snapshot was available this session.",
        ),
        *_live_advisory_sections(data),
        *_radar_sections(data),
        render_section(
            "THE WIRE - BENZINGA, LAST 24 HOURS",
            _wire_text(data.news),
            "The wire returned nothing this session. That means the feed was "
            "unavailable, not that the day was quiet.",
        ),
        render_section(
            "GOOGLE NEWS HEADLINES BY TOPIC",
            _rss_text(data.rss),
            "No topic headlines came back this session; the RSS feeds were unavailable.",
        ),
        render_section(
            "CONGRESSIONAL AND INSIDER FILINGS",
            _filings_text(data.congress, data.insiders),
            "No congressional or insider filings were available this session. Quiver is "
            "optional and an empty response is normal rather than an error.",
        ),
        render_section(
            "THE EARNINGS CALENDAR",
            _calendar_text(data.earnings),
            "The earnings calendar came back empty. yfinance is rate-limited from "
            "datacenter IPs and this is a normal session, not a failure - report no "
            "dated events rather than inventing one.",
        ),
        render_section(
            "OPEN THESES AND THEIR INVALIDATIONS",
            render_open_theses(data.prior_theses, data.prices),
            "No position on the book has a recorded thesis yet. theses.json fills one "
            "session at a time from here, so this is a young record rather than a clean "
            "bill of health.",
        ),
        render_section(
            "THE FIRM'S OWN RECORD",
            _memory_text(data.prior_trades, data.prior_lessons),
            "The firm has no recorded history yet; this is the start of the track record.",
        ),
    ]
    return "\n\n".join(sections) + "\n"


def _radar_sections(data: SessionData) -> list[str]:
    """The market radar and its headlines, as compact tables.

    The radar is a ranked shortlist of names the firm does NOT hold, built from
    the all-day wire: market-wide news from a dozen outlets with per-headline
    sentiment, the most-active and top-mover lists, Reddit attention, insider
    purchases and congressional disclosures. Quality-filtered (no warrants,
    leveraged/inverse funds, sub-$5 or illiquid names). The score ranks
    attention and evidence, not merit - it is where to look, never what to buy.

    Rendered as one line per name rather than indented JSON: the same facts in
    roughly a third of the tokens, which matters because the Grader's local
    context is finite and it reads this block too."""
    radar = data.radar or {}
    rows = radar.get("rows") or []
    held_rows = radar.get("held_rows") or []
    headlines = radar.get("headlines") or {}
    return [
        render_section(
            "MARKET RADAR - WHAT THE WHOLE MARKET IS TALKING ABOUT (EACH LINE IS A QUANT ROW)",
            _radar_table(rows, radar.get("weights")) if rows else None,
            "No radar this session: the all-day wire is empty or unreadable (the collector has not "
            "run yet, or its store is missing). That is a gap in the inputs, not a quiet market.",
        ),
        render_section(
            "HEADLINES BY TICKER (RADAR AND BOOK)",
            _headline_text(headlines) if headlines else None,
            "No per-ticker headlines this session.",
        ),
        render_section(
            "YOUR HOLDINGS ON THE WIRE",
            _held_wire_text(held_rows) if held_rows else None,
            "None of the firm's holdings had news, filings or attention on the wire this session.",
        ),
    ]


RADAR_COLUMNS = (
    "rank", "ticker", "name", "score", "news/outlets", "sentiment", "reddit now/24h-ago",
    "insider buys $ (cluster)", "congress buys/sells", "screens", "analysts buy/hold/sell",
    "price", "avg $vol M", "day%", "5d%", "20d%", "off-high%", "drivers",
)


def _cell(value: Any) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value).replace("|", "/")


def _radar_table(rows: Sequence[dict[str, Any]], weights: dict[str, Any] | None) -> str:
    lines = [
        "Names the firm does not hold, ranked by evidence score (0-1). '-' means no data, never zero.",
        "news/outlets = distinct stories / distinct outlets in the window. sentiment = relevance-weighted "
        "mean, -1 bad to +1 good, scored per headline by the local model (a lexicon where it had not read "
        "the story yet). insider buys = open-market purchases, last 10 days; cluster = distinct insiders "
        "buying together. congress = disclosures, last 30 days. screens = today's most-active / gainer / "
        "loser lists. drivers = the signals that put the name here. The price columns (price, day%, "
        "5d%, 20d%, off-high%) are the Analyst's own quant figures from Alpaca bars, computed exactly "
        "as in the quant tables - each line here IS that name's quant row.",
        "signal weights: " + ", ".join(f"{k} {v:g}" for k, v in sorted((weights or {}).items())),
        "",
        " | ".join(RADAR_COLUMNS),
    ]
    for n, r in enumerate(rows, 1):
        insider = r.get("insider_buy_usd")
        insider_cell = "-" if not insider else f"{insider:,.0f}" + (
            f" ({r['insider_cluster']})" if r.get("insider_cluster") else "")
        lines.append(" | ".join(_cell(v) for v in (
            n, r.get("ticker"), r.get("name"), r.get("score"),
            f"{r.get('news_items') or 0}/{r.get('sources') or 0}", r.get("sentiment"),
            (f"{_cell(r.get('reddit_mentions'))}/{_cell(r.get('reddit_mentions_24h_ago'))}"
             if r.get("reddit_mentions") is not None else None),
            insider_cell,
            (f"{r.get('congress_buys') or 0}/{r.get('congress_sells') or 0}"
             if (r.get("congress_buys") or r.get("congress_sells")) else None),
            r.get("screens"), r.get("analyst_buy_hold_sell"), r.get("price"), r.get("avg_dollar_volume_m"),
            r.get("day_pct"), r.get("momentum_5d_pct"), r.get("momentum_20d_pct"), r.get("pct_off_high"),
            r.get("drivers"),
        )))
    return "\n".join(lines)


def _headline_text(headlines: dict[str, list[dict[str, Any]]]) -> str:
    blocks = []
    for ticker in headlines:  # radar order first, then the book - the builder's order
        items = headlines[ticker] or []
        if not items:
            continue
        blocks.append(f"{ticker}:\n" + "\n".join(
            f"  - [{h.get('sentiment'):+.2f} {h.get('source')} {h.get('time')}] {h.get('headline')}"
            for h in items
        ))
    return "\n".join(blocks)


def _held_wire_text(rows: Sequence[dict[str, Any]]) -> str:
    lines = ["ticker | news/outlets | sentiment | reddit now/24h-ago | insider buys $ | congress buys/sells | screens"]
    for r in rows:
        lines.append(" | ".join(_cell(v) for v in (
            r.get("ticker"), f"{r.get('news_items') or 0}/{r.get('sources') or 0}", r.get("sentiment"),
            (f"{_cell(r.get('reddit_mentions'))}/{_cell(r.get('reddit_mentions_24h_ago'))}"
             if r.get("reddit_mentions") is not None else None),
            r.get("insider_buy_usd"),
            (f"{r.get('congress_buys') or 0}/{r.get('congress_sells') or 0}"
             if (r.get("congress_buys") or r.get("congress_sells")) else None),
            r.get("screens"),
        )))
    return "\n".join(lines)


def _live_advisory_sections(data: SessionData) -> list[str]:
    """Advisory material the CIO may see - only for agents promoted to `live`.
    A shadow agent's output never reaches this block; that is the guarantee
    that lets an unproven agent run without being able to hurt a trade."""
    sections = []
    if data.mode("regime") == "live":
        sections.append(render_section(
            "MARKET REGIME (DETERMINISTIC)",
            data.regime,
            "No regime reading this session; SPY bars were unavailable.",
        ))
    if data.mode("monitor") == "live":
        sections.append(render_section(
            "INTRADAY ALERTS SINCE THE LAST MEETING",
            [{k: a.get(k) for k in ("time", "ticker", "kind", "message")} for a in data.alerts],
            "The midday monitor raised no alerts today.",
        ))
    return sections


def _header(data: SessionData) -> str:
    session_name = "morning investment committee" if data.session == "open" else "end-of-day book review"
    market = (
        "The market is open."
        if data.market_open
        else (
            "The market is already closed, so this session is review-only: the desk's "
            "decisions are recorded and graded exactly as usual, but no orders will be "
            "placed. Reason and decide as you normally would - the record is the point."
        )
    )
    return "\n".join([
        "=== AARYA CAPITAL - SESSION CONTEXT ===",
        "",
        "Everything below is shared by every agent in this meeting and is identical in "
        "every call. Material produced during the meeting itself - proposals, rebuttals, "
        "verdicts - is appended after this block, in each agent's own message.",
        "",
        f"date: {data.date}",
        f"session: {data.session} ({session_name})",
        f"market: {market}",
    ])


def _wire_text(news: Sequence[dict[str, Any]]) -> str:
    lines = []
    for item in news:
        headline = str(item.get("headline", "")).strip()
        if not headline:
            continue
        symbols = ", ".join(str(s) for s in item.get("symbols", []) or [])
        source = str(item.get("source", "")).strip()
        stamp = str(item.get("time", "")).strip()
        tag = " | ".join(part for part in (source, stamp, symbols) if part)
        lines.append(f"- {headline}" + (f"  [{tag}]" if tag else ""))
    return "\n".join(lines)


def _rss_text(rss: dict[str, list[str]]) -> str:
    blocks = []
    # Sorted, not insertion-ordered: a dict built from a feed loop is one
    # reordering away from changing this block mid-session (invariant 2).
    for term in sorted(rss):
        headlines = [h.strip() for h in rss.get(term) or [] if str(h).strip()]
        if not headlines:
            continue
        blocks.append(f"{term}:\n" + "\n".join(f"  - {h}" for h in headlines))
    return "\n\n".join(blocks)


def _filings_text(
    congress: Sequence[dict[str, Any]], insiders: Sequence[dict[str, Any]]
) -> str:
    blocks = []
    if congress:
        blocks.append(
            "Congressional trades:\n"
            + "\n".join(
                f"  - {r.get('date', '')} {r.get('politician', 'Unknown')} "
                f"{r.get('transaction', '')} {r.get('ticker', '')} {r.get('amount_range', '')}".rstrip()
                for r in congress
            )
        )
    if insiders:
        blocks.append(
            "Insider filings:\n"
            + "\n".join(
                f"  - {r.get('date', '')} {r.get('ticker', '')} {r.get('name', '')} "
                f"{r.get('transaction', '')} {r.get('shares', '')}".rstrip()
                for r in insiders
            )
        )
    return "\n\n".join(blocks)


def _calendar_text(earnings: dict[str, str]) -> str:
    return "\n".join(f"- {ticker}: earnings {date}" for ticker, date in sorted(earnings.items()))


def _memory_text(
    trades: Sequence[dict[str, Any]], lessons: Sequence[dict[str, Any]]
) -> str:
    blocks = []
    recent = list(trades)[-MEMORY_TRADES_WINDOW:]
    if recent:
        blocks.append(
            f"The last {len(recent)} trades this firm placed:\n"
            + "\n".join(f"  - {_trade_line(t)}" for t in recent)
        )

    notes = list(lessons)[-MEMORY_LESSONS_WINDOW:]
    if notes:
        blocks.append(
            "What the firm has written down about its own decisions:\n"
            + "\n".join(f"  - {_lesson_line(n)}" for n in notes)
        )
    return "\n\n".join(blocks)


def _trade_line(trade: dict[str, Any]) -> str:
    price = trade.get("fill_price") or trade.get("intended_price")
    parts = [
        str(trade.get("date", "")),
        str(trade.get("session", "")),
        str(trade.get("action", "")),
        str(trade.get("qty", "")),
        str(trade.get("ticker", "")),
        f"@ ${float(price):,.2f}" if isinstance(price, (int, float)) else "@ unknown price",
    ]
    line = " ".join(part for part in parts if part)
    realized = trade.get("realized_pl_pct")
    if isinstance(realized, (int, float)):
        line += f" (realized {realized:+.2f}%)"
    thesis = str(trade.get("thesis") or "").strip()
    if thesis:
        line += f" - {_clip(thesis, THESIS_PREVIEW_CHARS)}"
    return line


def _lesson_line(lesson: dict[str, Any]) -> str:
    date = str(lesson.get("date", "")).strip()
    summary = str(lesson.get("summary", "")).strip()
    how = str(lesson.get("how_to_apply", "")).strip()
    line = f"{date}: {summary}" if date else summary
    return f"{line} Apply it by: {how}" if how else line


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# ---------------------------------------------------------------------------
# Enforcing Risk's verdicts in Python (the 4b handoff)
# ---------------------------------------------------------------------------
def apply_risk_verdicts(
    orders: Sequence[dict[str, Any]], verdicts_payload: dict[str, Any] | None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Drops vetoed tickers and clamps downsized ones before Compliance.

    The CIO's prompt says a veto stands and the Risk Manager's says its number
    is the one it will accept - but a prompt is guidance, and Compliance, which
    is the only other gate, enforces the six hard rules and knows nothing about
    Risk. Without this function a vetoed ticker reaches the broker whenever the
    model decides to argue.

    A **veto drops the order**, on a BUY or a SELL. It is the one verdict that
    is unambiguous in both directions: this trade does not happen.

    A **downsize applies to a BUY only**, and this is the subtle part. Risk's
    `adjusted_alloc` is "the allocation percent Risk will accept" - percent of
    *portfolio value*, the same unit a BUY's `alloc_pct` uses. A SELL's
    `alloc_pct` is percent of the *existing position* (Compliance rule 2), a
    different denominator entirely, so `min()` across the two compares numbers
    that do not mean the same thing. Worse, every reading of a shrunken exit
    ends the same way: selling less of something increases exposure to it,
    which cannot be what a *risk* downsize means. So a downsize on a SELL
    leaves the exit at the size the CIO chose and says so in the record.

    On a BUY, then:

    - **downsize -> `min(requested, adjusted)`.** Taking Risk's number
      literally could *raise* an order the CIO had already sized smaller, so
      the smaller of the two wins in both directions.
    - **downsize with no usable number, or on an order whose own size is not a
      number -> dropped.** Risk objected to the size and named no size it
      would accept; that is not consent to the original.

    An order for a ticker Risk never saw is kept and logged: the CIO's own
    prompt allows a late addition, and Compliance still sizes it. The `[warn]`
    is what puts it in front of a human.
    """
    verdicts = verdict_by_ticker(verdicts_payload)
    kept: list[dict[str, Any]] = []
    notes: list[str] = []

    for order in orders:
        ticker = str(order.get("ticker", "")).upper().strip()
        verdict = verdicts.get(ticker)

        if verdict is None:
            if ticker:
                logger.warning(
                    "[warn] order for %s carries no Risk verdict - it was added after the "
                    "risk review; Compliance is the only gate left on it", ticker,
                )
                notes.append(f"{ticker}: no Risk verdict on record; passed to Compliance unreviewed.")
            kept.append(order)
            continue

        action = str(verdict.get("action", "")).strip().lower()

        if action == "veto":
            notes.append(f"{ticker}: dropped in Python - Risk vetoed it and a veto stands.")
            logger.info("[pipeline] dropping %s: Risk veto", ticker)
            continue

        if action == "downsize":
            if str(order.get("action", "")).upper().strip() == "SELL":
                notes.append(
                    f"{ticker}: Risk downsized an exit, which is not applied. Its number is a "
                    "percent of the book and a SELL's is a percent of the position, and "
                    "selling less of a name only increases exposure to it."
                )
                logger.warning(
                    "[warn] %s: ignoring a downsize on a SELL - mismatched denominators, and "
                    "a smaller exit is more risk, not less", ticker,
                )
                kept.append(order)
                continue

            adjusted = _as_number(verdict.get("adjusted_alloc"))
            requested = _as_number(order.get("alloc_pct"))
            if adjusted is None or adjusted <= 0 or requested is None:
                notes.append(
                    f"{ticker}: dropped in Python - Risk downsized it and there is no usable "
                    "pair of numbers to clamp with, which is not consent to the original size."
                )
                logger.warning(
                    "[warn] dropping %s: downsize with adjusted_alloc=%r against alloc_pct=%r",
                    ticker, verdict.get("adjusted_alloc"), order.get("alloc_pct"),
                )
                continue

            applied = min(requested, adjusted)
            if applied < requested:
                notes.append(
                    f"{ticker}: {requested:.1f}% clamped to {applied:.1f}% in Python on Risk's downsize."
                )
                logger.info("[pipeline] clamping %s from %.1f%% to %.1f%%", ticker, requested, applied)
                order = {**order, "alloc_pct": applied}

        kept.append(order)

    return kept, notes


def proposals_as_orders(
    proposals_payload: dict[str, Any] | None, verdicts_payload: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """The close session's proposals, turned into the order shape Compliance
    takes. There is no second CIO call at the close (PLAN.md section 2), so
    `responds_to` is written here from Risk's own verdict rather than by the
    model - the blotter still records what the trade answered to."""
    orders = []
    verdicts = verdict_by_ticker(verdicts_payload)
    for proposal in (proposals_payload or {}).get("proposals", []) or []:
        ticker = str(proposal.get("ticker", "")).upper().strip()
        verdict = verdicts.get(ticker) or {}
        reason = str(verdict.get("reason", "")).strip()
        responds_to = (
            f"Close-session decision. Risk {verdict.get('action', 'did not rule')}: {reason}"
            if verdict
            else "Close-session decision. Risk filed no verdict on this ticker."
        )
        orders.append({
            "action": proposal.get("action"),
            "ticker": ticker,
            "alloc_pct": proposal.get("alloc_pct"),
            "responds_to": responds_to,
            "sleeve": norm_sleeve(proposal.get("sleeve")),
            "horizon": norm_horizon(proposal.get("horizon")),
        })
    return orders


def attach_theses(
    records: Sequence[dict[str, Any]], proposals_payload: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Joins the CIO's thesis and conviction onto the blotter by ticker.

    The orders contract carries neither - by design, the final orders call is
    the short one - so the blotter would otherwise record what traded and lose
    why, which is the one column Phase 6's thesis-vs-outcome grading needs.
    """
    by_ticker: dict[str, dict[str, Any]] = {}
    for proposal in (proposals_payload or {}).get("proposals", []) or []:
        ticker = str(proposal.get("ticker", "")).upper().strip()
        if ticker:
            by_ticker[ticker] = proposal

    out = []
    for record in records:
        proposal = by_ticker.get(str(record.get("ticker", "")).upper())
        if proposal:
            record = {
                **record,
                "thesis": proposal.get("thesis"),
                "conviction": proposal.get("conviction_1to10"),
            }
        out.append(record)
    return out


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


# ---------------------------------------------------------------------------
# The meetings
# ---------------------------------------------------------------------------
class Meeting:
    """One session, start to finish. Holds no state between runs.

    `dry_run` reaches the Trader, which treats it as one of four independent
    conditions it will not submit without (see `Trader._may_submit`); the
    pipeline never places an order itself and never re-implements a rule.
    """

    def __init__(
        self,
        data: SessionData,
        clients: SessionClients,
        config: Config,
        scribe: Scribe,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.data = data
        self.clients = clients
        self.config = config
        self.scribe = scribe
        self.sleep = sleep
        self.clock = clock

        self.result = MeetingResult(
            review_only=not data.market_open,
            tables=data.tables,
            theses=data.prior_theses,
            mode=(
                "review_only"
                if not data.market_open
                else ("dry_run" if config.dry_run else "live")
            ),
        )

    # -- entry point -------------------------------------------------------

    def run(self) -> MeetingResult:
        self.scribe.record(
            "analyst", "note", self._analyst_summary(), payload=self.data.tables, model=None
        )
        if self.data.mode("regime") != "off":
            self.scribe.record(
                "regime", "note", regime_summary(self.data.regime),
                payload={"mode": self.data.mode("regime"), **self.data.regime}, model=None,
            )
        if self.result.review_only:
            self.scribe.record(
                "scribe", "note",
                "The market is closed, so this session is review-only: every agent runs and "
                "the record is written, but the Trader is skipped and no orders are placed.",
                model=None,
            )

        try:
            if self.data.session == "open":
                self._open_meeting()
            else:
                self._close_meeting()
        except SessionAborted as exc:
            self._record_abort(exc)
        except Exception as exc:  # noqa: BLE001 - see below
            # An unexpected error is not one of the two fail-closed states and
            # must not be recorded as one. It is caught rather than propagated
            # because bot/main.py's guarantee is that *every* session produces
            # a transcript, an equity snapshot and a dashboard - and a session
            # that crashed is precisely the one worth having a record of.
            self._record_crash(exc)

        # The Grader runs at every close, including one that aborted. It never
        # blocks anything, and a session where the CIO or Risk could not answer
        # is exactly the kind the firm most wants graded - putting this inside
        # the try above would have made an abort the one close that taught the
        # firm nothing.
        if self.data.session == "close":
            try:
                self._run_grader(self.data.shared_block)
            except Exception as exc:  # noqa: BLE001 - never blocks (invariant 3)
                logger.warning("[warn] the Grader could not run: %s", exc)

        return self.result

    # -- OPEN --------------------------------------------------------------

    def _open_meeting(self) -> None:
        block = self.data.shared_block
        cio = CIO(self.clients.llm)

        briefing = self._run_researcher(block)
        candidate_rows = self._candidate_rows(briefing)

        analyst_mode = self.data.mode("ticker_analyst")
        live_briefs = self._run_ticker_analysts(block, briefing) if analyst_mode == "live" else None

        proposals = cio.propose(
            block, session="open", briefing=briefing, candidates=candidate_rows,
            ticker_briefs=live_briefs,
        )
        self.scribe.record_agent_result("cio", "proposal", proposal_summary(proposals.payload), proposals)
        self.result.payloads["cio_proposals"] = proposals.payload

        rebuttals = Challenger(self.clients.llm).challenge(block, proposals=proposals.payload)
        self._record_optional("challenger", "rebuttal", rebuttal_summary(rebuttals.payload), rebuttals)
        self.result.payloads["challenger"] = rebuttals.payload

        verdicts = self._run_risk(block, proposals.payload)

        orders = cio.finalize(
            block,
            proposals=proposals.payload,
            rebuttals=rebuttals.payload,
            verdicts=verdicts.payload,
        )
        self.scribe.record_agent_result("cio", "orders", orders_summary(orders.payload), orders)
        self.result.payloads["cio_orders"] = orders.payload

        self._settle(
            orders_from_payload(orders.payload),
            verdicts_payload=verdicts.payload,
            proposals_payload=proposals.payload,
        )
        self._apply_retags()

        # Shadow analysts run only after the orders are settled: their output
        # goes nowhere but the transcript, so they must not delay a trade.
        if analyst_mode == "shadow":
            try:
                self._run_ticker_analysts(block, briefing)
            except Exception as exc:  # noqa: BLE001 - advisory, never blocks
                logger.warning("[warn] shadow ticker analysts failed: %s", exc)

    # -- CLOSE -------------------------------------------------------------

    def _close_meeting(self) -> None:
        block = self.data.shared_block

        # No Researcher and no Challenger at the close (PLAN.md section 2):
        # half the calls of the open session, on the book the firm already
        # holds. The CIO speaks once and its proposals ARE the orders.
        proposals = CIO(self.clients.llm).propose(
            block, session="close", briefing=None, candidates=self._candidate_rows(None))
        self.scribe.record_agent_result("cio", "proposal", proposal_summary(proposals.payload), proposals)
        self.result.payloads["cio_proposals"] = proposals.payload

        verdicts = self._run_risk(block, proposals.payload)

        self._settle(
            proposals_as_orders(proposals.payload, verdicts.payload),
            verdicts_payload=verdicts.payload,
            proposals_payload=proposals.payload,
        )
        # The Grader is deliberately not called here - `run()` calls it after
        # the abort handler, so it runs on an aborted close too.

    # -- shared stages -----------------------------------------------------

    def _run_researcher(self, block: str) -> dict[str, Any] | None:
        result = Researcher(self.clients.llm).brief(block)
        self._record_optional("researcher", "briefing", briefing_summary(result.payload), result)
        self.result.payloads["researcher"] = result.payload
        return result.payload

    def _run_ticker_analysts(
        self, block: str, briefing: dict[str, Any] | None
    ) -> list[dict[str, Any]]:
        """One brief per covered ticker, recorded as ONE transcript message
        (with every call's cost summed) so twelve briefs are one chat line.
        Each brief carries the price at the time, which is what the weekly
        scorecard grades its sentiment against."""
        mode = self.data.mode("ticker_analyst")
        held = [str(h.get("ticker", "")).upper() for h in self.data.portfolio.get("holdings", []) or []]
        tickers = coverage(held, candidate_tickers(briefing))
        if not tickers:
            return []

        unknown = [t for t in tickers if t not in self.data.prices]
        if unknown:
            self.data.prices.update(fetch_latest_prices(self.clients.data, unknown))
        news = list(self.data.news)
        not_held = [t for t in tickers if t not in held]
        if not_held:
            news += fetch_alpaca_news(self.clients.news, not_held)

        quant_rows = list(self.result.tables.get("holdings") or []) + list(
            self.result.tables.get("candidates") or []
        )
        analyst = TickerAnalyst(self.clients.llm)
        results, briefs = [], []
        for ticker in tickers:
            evidence = ticker_evidence(
                ticker,
                news=news,
                quant_rows=quant_rows,
                fundamentals=self.data.fundamentals,
                earnings=self.data.earnings,
                congress=self.data.congress,
                insiders=self.data.insiders,
                researcher_payload=briefing,
                held=ticker in held,
            )
            result = analyst.brief(block, ticker, evidence)
            results.append(result)
            if result.payload is not None:
                briefs.append({**result.payload, "price_at_brief": self.data.prices.get(ticker)})

        served = next((r.model for r in results if not r.failed), results[0].model)
        failed = [t for t, r in zip(tickers, results) if r.failed]
        body = briefs_summary(briefs, mode) + (
            f" {len(failed)} failed: {', '.join(failed)}." if failed else ""
        )
        self.scribe.record("ticker_analyst", "briefing", body, payload={"mode": mode, "briefs": briefs}, model=served)
        self.scribe.record_cost("ticker_analyst", served, total_usage(results))
        self.result.payloads["ticker_analyst"] = {"mode": mode, "briefs": briefs}
        return briefs

    def _run_risk(self, block: str, proposals: dict[str, Any] | None) -> Any:
        risk_inputs = compute_risk_inputs(
            self.result.tables, proposals=proposals, equity_series=self.data.equity_series
        )
        result = Risk(self.clients.llm).assess(
            block, proposals=proposals, risk_inputs=risk_inputs
        )
        self.scribe.record_agent_result("risk", "verdict", risk_summary(result.payload), result)
        self.result.payloads["risk"] = result.payload
        return result

    def _run_grader(self, block: str) -> None:
        """Runs at every close, including a review-only one - a session that
        placed no trades is still a session with decisions to grade, and the
        Grader never blocks anything (invariant 3)."""
        transcripts = list(self.data.prior_transcripts) + [self._current_meeting_record()]
        result = Grader(self.clients.llm).grade(
            block,
            transcripts=transcripts[-GRADER_TRANSCRIPT_WINDOW:],
            trades=list(self.data.prior_trades[-MEMORY_TRADES_WINDOW:]) + self.result.blotter,
            prior_lessons=self.data.prior_lessons,
            thesis_outcomes=render_thesis_outcomes(
                self.result.theses, self.result.closed_theses
            ),
        )
        self._record_optional("grader", "report_card", grader_summary(result.payload), result)
        self.result.payloads["grader"] = result.payload

    def _settle(
        self,
        raw_orders: Sequence[dict[str, Any]],
        *,
        verdicts_payload: dict[str, Any] | None,
        proposals_payload: dict[str, Any] | None,
    ) -> None:
        """Risk enforcement -> Compliance -> Trader. The only path to a broker."""
        orders, adjustments = apply_risk_verdicts(raw_orders, verdicts_payload)
        self.result.risk_adjustments = adjustments
        if adjustments:
            self.scribe.record(
                "risk", "verdict",
                "Applied in Python before Compliance: " + " ".join(adjustments),
                model=None,
            )

        namer = make_asset_namer(self.clients.trading)
        compliance = Compliance(
            make_price_lookup(self.data.prices, self.clients.data),
            make_asset_checker(self.clients.trading),
            asset_namer=namer,
            brake_on=self._brake_on(),
            broad_checker=make_broad_checker(namer),
        ).run(orders, self.data.portfolio)

        self.result.compliance = compliance
        self.result.orders = compliance.orders
        self.scribe.record(
            "compliance", "ruling", compliance.summary(),
            payload=compliance.to_dashboard(), model=None,
        )

        if self.result.review_only:
            self.scribe.record(
                "trader", "fill",
                "No orders placed: the market is closed and this session is review-only. "
                + (
                    f"{len(compliance.orders)} order(s) had cleared Compliance and would "
                    "have been placed during market hours."
                    if compliance.orders
                    else "Compliance approved nothing, so there was nothing to place."
                ),
                model=None,
            )
            return

        trader = Trader(
            self.clients.trading,
            dry_run=self.config.dry_run,
            session=self.data.session,
            sleep=self.sleep,
            clock=self.clock,
        )
        records = attach_theses(trader.execute(compliance.orders), proposals_payload)
        self.result.blotter = records
        self.scribe.record(
            "trader", "fill", _blotter_summary(records), payload=records, model=None
        )
        self._update_theses(records, proposals_payload)

    def _brake_on(self) -> bool:
        return bool((self.data.allocation.get("brake") or {}).get("on"))

    def _apply_retags(self) -> None:
        """The open session's `retags` (Phase 12): re-tag held positions without
        a trade, through Compliance rule 8's re-tag check."""
        retags = (self.result.payloads.get("cio_orders") or {}).get("retags") or []
        if not retags:
            return
        broad = make_broad_checker(make_asset_namer(self.clients.trading))
        self.result.theses, notes = apply_retags(
            self.result.theses, retags, date=self.data.date,
            check=lambda r: check_retag(r, brake_on=self._brake_on(), broad_checker=broad),
        )
        if notes:
            self.scribe.record("cio", "note", "Re-tags: " + " ".join(notes), model=None)

    def _update_theses(
        self, records: Sequence[dict[str, Any]], proposals_payload: dict[str, Any] | None
    ) -> None:
        """Creates, supersedes and archives theses against what actually filled.

        Runs here rather than in `bot/main.py` because the Grader reads the
        session's closed theses and the Grader runs before main.py writes
        anything. Held quantities come from the **pre-trade** book, which is
        what makes a full exit distinguishable from a trim.
        """
        held = {
            str(h.get("ticker", "")).upper(): float(h.get("quantity", 0.0) or 0.0)
            for h in self.data.portfolio.get("holdings", []) or []
        }
        self.result.theses, self.result.closed_theses = apply_session(
            self.result.theses,
            blotter=records,
            proposals_payload=proposals_payload,
            challenger_payload=self.result.payloads.get("challenger"),
            held_qty=held,
            date=self.data.date,
        )

    # -- helpers -----------------------------------------------------------

    def _candidate_rows(self, briefing: dict[str, Any] | None) -> list[dict[str, Any]]:
        """The Analyst's second pass, over the tickers the Researcher named.

        These rows cannot go in the shared block - the block was built and
        cached before the Researcher spoke - so they ride in the CIO's own
        message. The two Alpaca fetches here are batched and sub-second;
        yfinance is deliberately NOT called at this point, so a fresh
        candidate's PE/EPS columns come back blank, which is the documented
        normal state of that column rather than an error.
        """
        # Phase 12: the safe sleeve's T-bill ETFs always get a row, at the open
        # and the close, or the CIO's "no buy without a quant row" rule keeps
        # the safe sleeve empty and the cash idle (live run, 2026-12-03).
        candidates = list(candidate_tickers(briefing))
        candidates += [t for t in SAFE_TICKERS if t not in candidates]

        unknown = [t for t in candidates if t not in self.data.bars]
        if unknown:
            self.data.bars.update(fetch_bars(self.clients.data, unknown))
            self.data.prices.update(fetch_latest_prices(self.clients.data, unknown))

        tables = Analyst(clock=self.clock).run(
            self.data.portfolio,
            bars=self.data.bars,
            prices=self.data.prices,
            fundamentals=self.data.fundamentals,
            candidates=candidates,
        )
        # Keep the enriched tables for Risk's concentration figures too.
        self.result.tables = tables
        return tables.get("candidates", [])

    def _record_optional(self, agent: str, role: str, body: str, result: Any) -> None:
        """A fail-open or never-blocks agent. A failed call still records its
        cost - it may have burned two attempts before giving up."""
        if result.failed:
            self.scribe.record_agent_result(
                agent, "warning", f"{agent} failed: {result.error}", result
            )
        else:
            self.scribe.record_agent_result(agent, role, body, result)

    def _record_abort(self, exc: SessionAborted) -> None:
        # Nothing downstream of a fail-closed agent runs, so there is nothing
        # to undo: every raise site is upstream of `_settle`. The blotter is
        # deliberately NOT cleared here - if an order ever did reach the
        # broker before an abort, silently emptying the record would be a lie
        # about what the firm did, and this log line is how that gets noticed.
        self.result.status = _ABORT_STATUS.get(exc.agent, "aborted_cio_failure")
        if self.result.blotter:
            logger.error(
                "[error] session aborted after %d order(s) had already been placed; "
                "the blotter is kept as-is", len(self.result.blotter),
            )
        self.scribe.record(exc.agent, "warning", f"Session aborted: {exc.reason}", model=None)
        if exc.usage is not None:
            self.scribe.record_cost(exc.agent, _ABORT_MODEL.get(exc.agent, SONNET), exc.usage)
        logger.error("[main] session aborted: %s", exc)

    def _record_crash(self, exc: Exception) -> None:
        """An error nothing in the failure-policy table anticipated.

        Recorded as its own status rather than folded into one of the two
        fail-closed ones: `aborted_cio_failure` means the CIO could not
        produce a decision, and writing that when a `KeyError` came out of
        Compliance would send whoever reads the transcript looking in the
        wrong place.
        """
        self.result.status = "aborted_error"
        self.scribe.record(
            "scribe", "warning",
            f"Session stopped by an unexpected error: {type(exc).__name__}: {exc}",
            model=None,
        )
        logger.exception("[error] session stopped by an unexpected error")

    def _current_meeting_record(self) -> dict[str, Any]:
        """Today's meeting as a transcript, for the Grader to read back.

        The Scribe writes the real file after the Grader has spoken, so the
        Grader would otherwise grade every session except the one it is in.
        """
        return self.scribe.build_transcript(
            session_id=f"{self.data.date}-{self.data.session}",
            date=self.data.date,
            session=self.data.session,
            mode=self.result.mode,
            status=self.result.status,
            equity_snapshot=Scribe.equity_snapshot(
                float(self.data.portfolio.get("portfolio_value", 0.0) or 0.0),
                float(self.data.portfolio.get("cash", 0.0) or 0.0),
            ),
        )

    def _analyst_summary(self) -> str:
        portfolio = self.data.tables.get("portfolio") or {}
        pl = self.data.tables.get("pl") or {}
        return (
            f"Tables built: {portfolio.get('holdings_count', 0)} position(s), "
            f"${portfolio.get('portfolio_value', 0.0):,.2f} portfolio value, "
            f"{portfolio.get('cash_pct', 0.0):.1f}% cash, "
            f"unrealized P/L {pl.get('total_unrealized_pl_pct', 0.0):+.2f}%."
        )


def _blotter_summary(records: Sequence[dict[str, Any]]) -> str:
    placed = [r for r in records if r.get("placed")]
    if not records:
        return "No orders to place this session."
    if not placed:
        return f"{len(records)} approved order(s) were not placed: {records[0].get('status')}."
    filled = [r for r in placed if r.get("fill_price") is not None]
    return (
        f"{len(placed)} order(s) placed, {len(filled)} filled within the poll window: "
        + ", ".join(
            f"{r.get('action')} {r.get('qty')} {r.get('ticker')}" for r in placed
        )
        + "."
    )
