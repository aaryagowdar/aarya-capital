"""Session orchestrator - the entrypoint the workflow runs.

    python -m bot.main --session open
    python -m bot.main --dry-run --fixtures tests/fixtures/session_<date>_open --session open
    python -m bot.main --dry-run --fixtures tests/fixtures/market_closed --session close

This file owns the *outside* of a session: the CLI, client construction, and
everything written after the meeting ends - the transcript, the dashboard
aggregate, the rolling `data/` files, and the one Telegram message.
`bot/pipeline.py` owns the meeting itself.

The split is deliberate. Every write below happens whatever the meeting did:
an aborted session, a review-only session and a completed one all produce a
transcript, an equity snapshot and a dashboard, because a session that is not
recorded may as well not have happened. `DRY_RUN` suppresses orders, Sheets and
Telegram - never a `data/` write (invariant 5).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from bot.agents.challenger import concern_levels
from bot.agents.grader import lessons_from, report_cards
from bot.agents.risk import drawdown_stats, verdict_by_ticker
from bot.agents.scribe import Scribe
from bot.agents.trader import to_dashboard_trades
from bot.archive import build_rows
from bot.clients import (
    get_data_client,
    get_llm_client,
    get_news_client,
    get_sheets_client,
    get_trading_client,
)
from bot.config import Config, load_config
from bot.notify import TelegramNotifier, format_session_summary
from bot.pipeline import (
    Meeting,
    SessionClients,
    SessionData,
    gather_session_data,
    load_json_list,
)
from bot.allocation import write_brake
from bot.strategy_files import save_json
from bot.theses import write_theses

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DATA_DIR = Path("data")

# Rolling windows for the repo's own files. Google Sheets is the permanent
# archive (PLAN.md section 4); these exist to keep the repo small and the
# dashboard fast, so they are trimmed rather than grown forever.
TRADES_KEPT = 60
LESSONS_KEPT = 20
TRANSCRIPTS_KEPT = 20
# Deliberately longer than the others: a month is ~42 sessions, and this is
# the file the dashboard's monthly API spend is summed from. One line per
# session, so a year of history is a few kilobytes.
COSTS_KEPT = 500

# The nine agents, in meeting order, for the dashboard's Floor panel.
AGENT_ROSTER: tuple[tuple[str, str | None], ...] = (
    ("analyst", None),
    ("researcher", "claude-haiku-4-5"),
    ("cio", "claude-sonnet-5"),
    ("challenger", "claude-haiku-4-5"),
    ("risk", "claude-haiku-4-5"),
    ("compliance", None),
    ("trader", None),
    ("grader", "claude-haiku-4-5"),
    ("scribe", None),
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Clients
# ---------------------------------------------------------------------------
def build_clients(config: Config, fixtures_dir: Path | None) -> SessionClients:
    """The --fixtures client swap. Lives here rather than in bot/clients.py
    (which is production-only and must never know about tests/) - see
    docs/BUILD_LOG.md's Phase 1 handoff entry. The import is local to this
    branch so `python -m bot.main --session open` - the real production path -
    never touches tests/ at all."""
    if fixtures_dir is not None:
        from tests.fakes import (
            FakeAnthropicClient,
            FakeDataClient,
            FakeNewsClient,
            FakeTradingClient,
            fixture_calendar_getter,
            fixture_http_get,
            fixture_info_getter,
        )

        return SessionClients(
            trading=FakeTradingClient(fixtures_dir),
            data=FakeDataClient(fixtures_dir),
            news=FakeNewsClient(fixtures_dir),
            llm=FakeAnthropicClient(fixtures_dir=fixtures_dir.parent / "agent_responses"),
            http_get=fixture_http_get(fixtures_dir),
            info_getter=fixture_info_getter(fixtures_dir),
            calendar_getter=fixture_calendar_getter(fixtures_dir),
        )

    return SessionClients(
        trading=get_trading_client(config),
        data=get_data_client(config),
        news=get_news_client(config),
        llm=get_llm_client(config),
    )


# ---------------------------------------------------------------------------
# One session
# ---------------------------------------------------------------------------
def write_allocation_state(data_dir: Path, allocation: dict[str, Any], *, date: str) -> None:
    """data/strategy/allocation_state.json - sleeves vs targets and the brake,
    for the dashboard's long-term panel (Phase 12)."""
    try:
        save_json(data_dir, "allocation_state.json", {**allocation, "as_of": date})
    except Exception as exc:  # noqa: BLE001 - an output, never blocks
        logger.warning("[warn] allocation state not written: %s", exc)


def run_session(
    config: Config,
    session: str,
    clients: SessionClients,
    *,
    now: Callable[[], datetime] = _utcnow,
    data_dir: Path = DATA_DIR,
    sheets_client: Any = None,
    telegram_client: Any = None,
    sleep: Callable[[float], None] | None = None,
    memory_writes: bool = True,
) -> dict[str, Any]:
    """Runs the meeting and writes everything it produced. Returns the
    transcript, which is also what the exit code is derived from.

    `memory_writes=False` keeps a **fixture** run out of `data/trades.json`
    and `data/lessons.json`. Those two files are the firm's rolling memory and
    are read back into every future session's shared block, so a canned
    Grader response appended to them becomes a fabricated lesson the firm
    reasons from forever - and the documented verification command runs
    against fixtures twice a phase. The transcript and the dashboard are
    still written: they are outputs, not memory, and the contract gate reads
    them. This is orthogonal to `DRY_RUN`, which is about *orders*: a real
    dry run against the live API produces real lessons and keeps them.
    """
    data = gather_session_data(clients, config, session, now=now, data_dir=data_dir)
    scribe = Scribe(clock=now)

    meeting_kwargs: dict[str, Any] = {"clock": now}
    if sleep is not None:
        meeting_kwargs["sleep"] = sleep
    result = Meeting(data, clients, config, scribe, **meeting_kwargs).run()

    equity_snapshot = Scribe.equity_snapshot(
        float(data.portfolio.get("portfolio_value", 0.0) or 0.0),
        float(data.portfolio.get("cash", 0.0) or 0.0),
    )
    session_id = f"{data.date}-{session}"

    transcript = scribe.build_transcript(
        session_id=session_id,
        date=data.date,
        session=session,
        mode=result.mode,
        status=result.status,
        equity_snapshot=equity_snapshot,
    )
    scribe.write_transcript(transcript, out_dir=data_dir / "transcripts")
    # The cost ledger is written BEFORE the prune, and read from rather than
    # from the transcripts, because the transcript window is 20 sessions and a
    # month is 42 - see `write_cost_ledger`.
    costs = write_cost_ledger(
        data_dir / "costs.json", session_id, data.date, transcript, persist=memory_writes
    )
    prune_transcripts(data_dir / "transcripts")

    if memory_writes:
        trades = write_trades(data_dir / "trades.json", data.prior_trades, result.blotter)
        lessons = write_lessons(
            data_dir / "lessons.json", data.prior_lessons, result.payloads.get("grader"), data.date
        )
    else:
        logger.info(
            "[main] fixture run: data/trades.json, data/lessons.json and data/theses.json "
            "left untouched - canned agent output is not one of the firm's memories."
        )
        trades, lessons = list(data.prior_trades), list(data.prior_lessons)

    # theses.json is firm memory on the same terms as the two above: it is read
    # back into the next session's shared block and graded against. A canned
    # thesis written from a fixture would be reasoned from forever.
    write_theses(data_dir / "theses.json", result.theses, persist=memory_writes, now=now)
    if memory_writes:
        write_radar_snapshot(data_dir / "radar", session_id, data.radar)
        # Phase 12: the brake's state is memory (its release needs yesterday's
        # answer), so a fixture run must not write it.
        if data.allocation.get("brake"):
            write_brake(data_dir, data.allocation["brake"], date=data.date)
        # The allocation snapshot feeds the dashboard AND Saturday's Reviewer, so
        # a fixture run must not write fixture sleeves into it.
        if data.allocation:
            write_allocation_state(data_dir, data.allocation, date=data.date)

    dashboard = build_dashboard(
        scribe, data, result, transcript,
        session_id=session_id, equity_snapshot=equity_snapshot,
        trades=trades, lessons=lessons, costs=costs, now=now,
    )
    scribe.write_dashboard(dashboard, out_path=data_dir / "dashboard.json")

    scribe.run_side_effects(
        dry_run=config.dry_run,
        sheets_client=sheets_client,
        telegram_client=telegram_client,
        sheet_name=config.google_sheet_name,
        archive_rows=build_rows(
            date=data.date,
            session=session,
            blotter=result.blotter,
            equity=equity_snapshot,
            cash_pct=(result.tables.get("portfolio") or {}).get("cash_pct"),
            top_story=_top_story(result).get("headline", ""),
            cost=transcript["cost"],
            status=result.status,
            mode=result.mode,
            grader_payload=result.payloads.get("grader"),
            strategy_note=str(
                (result.payloads.get("cio_proposals") or {}).get("strategy_note", "")
            ),
            risk_verdicts=verdict_by_ticker(result.payloads.get("risk")),
            challenger_concerns=concern_levels(result.payloads.get("challenger")),
        ),
        telegram_summary=format_session_summary(
            session=session,
            top_story=_top_story(result).get("headline", ""),
            trades=result.blotter,
            portfolio_value=equity_snapshot["portfolio_value"],
            day_pct=_book_day_pct(data),
            cost_usd=transcript["cost"]["total_usd"],
            review_only=result.review_only,
            status=result.status,
        ),
    )

    logger.info(
        "[main] session %s complete: status=%s mode=%s orders=%d cost=$%.4f",
        session_id, result.status, result.mode, len(result.orders),
        transcript["cost"]["total_usd"],
    )
    return transcript


# ---------------------------------------------------------------------------
# Rolling data files
# ---------------------------------------------------------------------------
RADAR_SNAPSHOTS_KEPT = 120


def write_radar_snapshot(radar_dir: Path, session_id: str, radar: dict[str, Any]) -> None:
    """The radar as the session saw it: ticker, score, price at the time and
    what drove it. This is the forward record the weekly scorecard grades
    (does the radar's top 10 beat SPY over the next days?), so it is written
    for every live session and never for a fixture run. Never raises."""
    rows = (radar or {}).get("rows") or []
    if not rows:
        return
    try:
        snapshot = {
            "session_id": session_id,
            "weights": radar.get("weights"),
            "stats": radar.get("stats"),
            "rows": [
                {k: r.get(k) for k in ("ticker", "score", "price", "sentiment", "drivers")}
                for r in rows
            ],
        }
        _write_json(radar_dir / f"{session_id}.json", snapshot)
        kept = sorted(radar_dir.glob("*.json"))
        for old in kept[:-RADAR_SNAPSHOTS_KEPT]:
            old.unlink()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] radar snapshot not written: %s", exc)


def write_trades(
    path: Path,
    prior: Sequence[dict[str, Any]],
    blotter: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Appends this session's fills to the rolling blotter.

    Only orders that reached the market are appended - `to_dashboard_trades`
    already drops dry runs, failed submissions and rejected orders, because a
    file called trades.json must never contain a trade that did not happen.
    """
    trades = list(prior) + to_dashboard_trades(blotter)
    trades = trades[-TRADES_KEPT:]
    _write_json(path, trades)
    return trades


def write_lessons(
    path: Path,
    prior: Sequence[dict[str, Any]],
    grader_payload: dict[str, Any] | None,
    date: str,
) -> list[dict[str, Any]]:
    """Appends the Grader's lessons, keeping every field it wrote.

    The dashboard only renders `date` and `summary`, but `why_it_mattered` and
    `how_to_apply` are the parts that make a lesson usable next session
    (PLAN.md section 7 rule 6), so the file keeps them and the dashboard
    projection drops them. Retiring a superseded lesson is Phase 6's job; this
    only ever appends and trims.
    """
    new = [
        {"date": date, **lesson}
        for lesson in lessons_from(grader_payload)
        if str(lesson.get("summary", "")).strip()
    ]
    lessons = (list(prior) + new)[-LESSONS_KEPT:]
    # Rewrite only when there is something to change: a session where the
    # Grader honestly had nothing to add must not touch the firm's memory,
    # but an over-long file still gets trimmed to the rolling window.
    if new or len(prior) > LESSONS_KEPT:
        _write_json(path, lessons)
    return lessons


def write_cost_ledger(
    path: Path, session_id: str, date: str, transcript: dict[str, Any], *, persist: bool = True
) -> list[dict[str, Any]]:
    """One line per session: what it actually cost.

    This exists because the two obvious alternatives are both wrong. Summing
    `data/transcripts/` under-reports from the 21st session of a month onward,
    since the transcript window is 20 and a month is 42 - and it under-reports
    *silently*, which is the opposite of what cost metering is for (PLAN.md
    section 3.6: drift is caught immediately). Accumulating into a counter
    would drift across re-runs. A tiny append-only ledger, keyed by session so
    a re-run replaces rather than doubles, is exact and survives both.

    `persist=False` still returns the updated ledger - the dashboard needs the
    number - but leaves the file alone, because a fixture run's cost is spend
    that never happened.
    """
    ledger = [row for row in load_json_list(path) if row.get("session_id") != session_id]
    ledger.append({
        "session_id": session_id,
        "date": date,
        "usd": round(float(transcript["cost"]["total_usd"]), 6),
    })
    ledger = ledger[-COSTS_KEPT:]
    if persist:
        _write_json(path, ledger)
    return ledger


def month_cost(ledger: Sequence[dict[str, Any]], date: str) -> float:
    """Every dollar this calendar month's sessions reported."""
    month = date[:7]
    return round(
        sum(
            float(row.get("usd", 0.0) or 0.0)
            for row in ledger
            if str(row.get("date", "")).startswith(month)
        ),
        4,
    )


def prune_transcripts(transcripts_dir: Path, keep: int = TRANSCRIPTS_KEPT) -> None:
    """data/ is the rolling window, not the archive (PLAN.md section 4)."""
    if not transcripts_dir.is_dir():
        return
    for path in sorted(transcripts_dir.glob("*.json"))[:-keep]:
        try:
            path.unlink()
        except OSError as exc:  # pragma: no cover - defensive
            logger.warning("[warn] could not prune %s: %s", path, exc)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# Dashboard aggregate
# ---------------------------------------------------------------------------
def build_dashboard(
    scribe: Scribe,
    data: SessionData,
    result: Any,
    transcript: dict[str, Any],
    *,
    session_id: str,
    equity_snapshot: dict[str, float],
    trades: Sequence[dict[str, Any]],
    lessons: Sequence[dict[str, Any]],
    costs: Sequence[dict[str, Any]],
    now: Callable[[], datetime],
) -> dict[str, Any]:
    """Fills schemas/dashboard.json from what this session actually produced.

    `equity.series` stays empty here: the four timeframe series are
    regenerated from Alpaca's portfolio-history API in Phase 7, and a
    two-points-per-session append could never power the 1D or 1Y toggles
    (PLAN.md section 4). `profit_factor` and `realized_pl_usd` are likewise
    left at their honest defaults rather than approximated from percentages.
    """
    # The Grader runs only at the close, so an open session has no report
    # cards of its own. Carrying the most recent ones forward keeps The Floor
    # readable through the trading day; rebuilding with an empty dict would
    # blank every grade every morning. A carried grade is the agent's latest
    # grade, which is what a report card is - it is never invented.
    cards = report_cards(result.payloads.get("grader")) or last_report_cards(
        data.prior_transcripts
    )
    drawdown = drawdown_stats(data.equity_series)

    return scribe.build_dashboard(
        generated_at=now().isoformat(),
        session_id=session_id,
        equity_snapshot=equity_snapshot,
        top_story=_top_story(result),
        holdings=_dashboard_holdings(result.tables),
        indices=[q for q in result.tables.get("indices", []) if q.get("day_pct") is not None],
        recent_trades=list(trades),
        agents=_dashboard_agents(transcript, cards),
        verdicts={
            "compliance": result.compliance.to_dashboard() if result.compliance else [],
            "risk": _dashboard_risk(result.payloads.get("risk")),
        },
        performance={
            "win_rate": _win_rate(trades),
            "profit_factor": None,
            "max_drawdown_pct": drawdown.get("max_drawdown_pct"),
            "realized_pl_usd": 0.0,
            "api_cost_month_usd": month_cost(costs, data.date),
        },
        lessons=[
            {"date": str(lesson.get("date", data.date)), "summary": str(lesson.get("summary", ""))}
            for lesson in lessons
            if str(lesson.get("summary", "")).strip()
        ],
        events=_dashboard_events(result.payloads.get("researcher")),
    )


_POSITION_KEYS = (
    "ticker", "quantity", "avg_entry_price", "price", "day_pct", "unrealized_pl_pct", "weight_pct",
)


def _dashboard_holdings(tables: dict[str, Any]) -> list[dict[str, Any]]:
    """schemas/dashboard.json's position object requires a number in every
    field. A row missing one is dropped with a `[warn]` rather than zero-filled
    - a fabricated 0.00% day move is a claim, and an absent row is visibly
    absent."""
    out = []
    for row in tables.get("holdings", []) or []:
        values = {key: row.get(key) for key in _POSITION_KEYS}
        missing = [k for k, v in values.items() if k != "ticker" and not isinstance(v, (int, float))]
        if missing:
            logger.warning(
                "[warn] holding %s omitted from the dashboard: no value for %s",
                row.get("ticker"), ", ".join(missing),
            )
            continue
        out.append({
            "ticker": str(values["ticker"]),
            "qty": float(values["quantity"]),
            "avg_entry_price": float(values["avg_entry_price"]),
            "price": float(values["price"]),
            "day_pct": float(values["day_pct"]),
            "unrealized_pl_pct": float(values["unrealized_pl_pct"]),
            "weight_pct": float(values["weight_pct"]),
        })
    return out


def _dashboard_agents(
    transcript: dict[str, Any], cards: dict[str, str]
) -> list[dict[str, Any]]:
    """One row per agent, including the ones that never speak to a model.

    `grade` stays null for an agent the Grader did not score - an invented "C"
    would enter the report-card history as though it had been earned.
    """
    last: dict[str, str] = {}
    badges: dict[str, list[str]] = {}
    for message in transcript.get("messages", []):
        agent = str(message.get("agent", ""))
        last[agent] = str(message.get("body", ""))
        if message.get("role") == "warning":
            badges.setdefault(agent, []).append("failed")

    return [
        {
            "name": name,
            "model": model,
            "grade": cards.get(name),
            "last_utterance": last.get(name, ""),
            "badges": badges.get(name, []),
        }
        for name, model in AGENT_ROSTER
    ]


def _dashboard_risk(payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [
        {
            "ticker": str(v.get("ticker", "")),
            "action": str(v.get("action", "")),
            "reason": str(v.get("reason", "")),
        }
        for v in (payload or {}).get("verdicts", []) or []
        if v.get("action") in {"approve", "downsize", "veto"}
    ]


def _dashboard_events(researcher_payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [
        {
            "date": str(event.get("date", "")),
            "name": str(event.get("name", "")),
            "impact": str(event.get("impact", "")),
        }
        for event in (researcher_payload or {}).get("upcoming_events", []) or []
        if event.get("impact") in {"high", "medium", "low"} and event.get("date")
    ]


def _top_story(result: Any) -> dict[str, str]:
    story = (result.payloads.get("researcher") or {}).get("top_story") or {}
    return {
        "headline": str(story.get("headline", "")),
        "subline": str(story.get("subline", "")),
    }


def _win_rate(trades: Sequence[dict[str, Any]]) -> float | None:
    """Share of closed trades that made money. None until something has been
    realized - a win rate of 0.0 with no exits reads as "we lose every time"."""
    realized = [
        t["realized_pl_pct"] for t in trades if isinstance(t.get("realized_pl_pct"), (int, float))
    ]
    if not realized:
        return None
    return round(sum(1 for pl in realized if pl > 0) / len(realized) * 100, 2)


def last_report_cards(transcripts: Sequence[dict[str, Any]]) -> dict[str, str]:
    """The most recent grades on record, newest transcript first."""
    for transcript in reversed(list(transcripts)):
        for message in reversed(transcript.get("messages") or []):
            if message.get("agent") == "grader" and message.get("payload"):
                cards = report_cards(message["payload"])
                if cards:
                    return cards
    return {}


def _book_day_pct(data: SessionData) -> float | None:
    """The book's own move today, from the equity curve.

    Both endpoints have to be real *and adjacent*. Alpaca returns nulls for
    days it has no data for, and `fetch_portfolio_history` preserves them as
    holes rather than closing the gap precisely so this cannot quietly report
    a three-day move as today's. No usable pair means None, never 0.0 - which
    would say the book was flat on a day it was not (docs/LESSONS.md).
    """
    series = data.equity_series
    if len(series) < 2:
        return None
    today, yesterday = series[-1], series[-2]
    if not isinstance(today, (int, float)) or not isinstance(yesterday, (int, float)):
        return None
    if not yesterday:
        return None
    return round((today - yesterday) / yesterday * 100, 2)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run regardless of env.")
    parser.add_argument(
        "--fixtures", type=Path, default=None, help="Use recorded fixtures instead of live clients."
    )
    parser.add_argument("--session", choices=["open", "close"], required=True)
    parser.add_argument(
        "--data-dir", type=Path, default=DATA_DIR,
        help="Where to write the session record. Defaults to data/.",
    )
    parser.add_argument(
        "--live-llm", action="store_true",
        help="With --fixtures: keep the recorded market data but call the real routed "
             "LLM backends (local Ollama + Claude subscription). Always a dry run.",
    )
    args = parser.parse_args(argv)
    if args.live_llm and args.fixtures is None:
        parser.error("--live-llm only makes sense with --fixtures")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = load_config()
    if args.dry_run or args.live_llm:
        config = dataclasses.replace(config, dry_run=True)

    clients = build_clients(config, args.fixtures)
    if args.live_llm:
        # Fixture market data, real model output: the way to evaluate a prompt
        # or a backend change on this laptop at zero cost and with no orders.
        clients = dataclasses.replace(clients, llm=get_llm_client(config))
    telegram = TelegramNotifier(
        config.telegram_bot_token, config.telegram_chat_id, dry_run=config.dry_run
    )
    # A fixture run gets no archive client at all. Everything else about it is
    # offline, and the permanent archive is the one destination where a canned
    # session would be indistinguishable from a real one after the fact.
    sheets = None if args.fixtures is not None else get_sheets_client(config)

    transcript = run_session(
        config, args.session, clients,
        data_dir=args.data_dir,
        telegram_client=telegram,
        sheets_client=sheets,
        # A fixture run's agent output is canned, so it never enters the
        # firm's rolling memory. See run_session's docstring.
        memory_writes=args.fixtures is None,
    )
    return 0 if transcript["status"] == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
