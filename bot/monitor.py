"""Midday monitor - hourly, pure Python, zero tokens, **places no orders**.

    python -m bot.monitor            # deploy/run_session.sh monitor (systemd, hourly)
    python -m bot.monitor --fixtures tests/fixtures/<dir> --data-dir /tmp/x

Between the two meetings nothing watches the book. This does, once an hour
from 10:30 to 15:30 New York time, and raises an alert when:

  invalidation  a position's recorded thesis invalidation level is breached
  drawdown      a position is down DRAWDOWN_ALERT_PCT or more from its entry
  day_drop      a position is down DAY_DROP_ALERT_PCT or more today

Alerts go to `data/alerts.json` (rolling) and to Telegram. Each alert fires
once per ticker, kind and day, so an hourly run does not repeat itself.

It only ever *tells*. Acting on an alert is the next meeting's decision: in
`live` mode (bot/models.toml `[modes] monitor`) today's alerts enter that
meeting's shared block; in `shadow` they reach the human by Telegram only.

`theses.json` is read, never written - the meetings own the thesis lifecycle.
`DRY_RUN=1` writes alerts.json but sends nothing (invariant 5).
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

from bot.config import Config, load_config
from bot.datafeeds import fetch_portfolio_state
from bot.theses import check_open_theses, load_theses

logger = logging.getLogger(__name__)

DRAWDOWN_ALERT_PCT = -8.0
DAY_DROP_ALERT_PCT = -5.0
ALERTS_KEPT = 300
ALERTS_FILE = "alerts.json"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def scan(
    portfolio: dict[str, Any], theses: dict[str, Any], *, date: str, stamp: str
) -> list[dict[str, Any]]:
    """Every alert condition true right now. Pure: no I/O, no clock."""
    alerts: list[dict[str, Any]] = []
    holdings = portfolio.get("holdings") or []
    prices = {str(h["ticker"]).upper(): float(h["current_price"]) for h in holdings if h.get("current_price")}

    # Only theses for positions still held - a stale thesis on a sold name is
    # the meetings' bookkeeping, not an intraday risk.
    held_theses = {
        **theses,
        "open": [
            t for t in theses.get("open") or []
            if str(t.get("ticker", "")).upper() in prices and not t.get("invalidation_triggered")
        ],
    }
    _, fired = check_open_theses(held_theses, prices, date)
    for thesis in fired:
        ticker = str(thesis.get("ticker", "")).upper()
        alerts.append(_alert(
            date, stamp, ticker, "invalidation", prices.get(ticker),
            f"{ticker} breached its thesis invalidation at ${prices.get(ticker, 0):,.2f}: "
            f"{str(thesis.get('invalidation', '')).strip()[:160]}",
        ))

    for h in holdings:
        ticker = str(h.get("ticker", "")).upper()
        pl = h.get("unrealized_pl_pct")
        day = h.get("day_pct")
        if isinstance(pl, (int, float)) and pl <= DRAWDOWN_ALERT_PCT:
            alerts.append(_alert(
                date, stamp, ticker, "drawdown", pl,
                f"{ticker} is {pl:+.1f}% from its ${h.get('avg_entry_price', 0):,.2f} entry.",
            ))
        if isinstance(day, (int, float)) and day <= DAY_DROP_ALERT_PCT:
            alerts.append(_alert(
                date, stamp, ticker, "day_drop", day, f"{ticker} is {day:+.1f}% today.",
            ))
    return alerts


def _alert(date: str, stamp: str, ticker: str, kind: str, value: Any, message: str) -> dict[str, Any]:
    return {
        "key": f"{date}:{ticker}:{kind}",
        "date": date,
        "time": stamp,
        "ticker": ticker,
        "kind": kind,
        "value": value,
        "message": message,
    }


def load_alerts(path: Path) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        logger.warning("[warn] %s unreadable, starting a fresh alert log: %s", path, exc)
        return []
    alerts = payload.get("alerts") if isinstance(payload, dict) else None
    return [a for a in alerts or [] if isinstance(a, dict)]


def alerts_for(path: Path, date: str) -> list[dict[str, Any]]:
    """Today's alerts, oldest first - what a live-mode meeting is shown."""
    return [a for a in load_alerts(path) if a.get("date") == date]


def merge(existing: Sequence[dict[str, Any]], current: Sequence[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the new log, the alerts that are new this run)."""
    seen = {a.get("key") for a in existing}
    fresh = [a for a in current if a["key"] not in seen]
    return (list(existing) + fresh)[-ALERTS_KEPT:], fresh


def telegram_text(fresh: Sequence[dict[str, Any]]) -> str:
    lines = ["Aarya Capital - midday alert"] + [f"- {a['message']}" for a in fresh]
    lines.append("No orders were placed; the next meeting decides.")
    return "\n".join(lines)


def run_monitor(
    trading_client: Any,
    *,
    data_dir: Path,
    telegram: Any = None,
    now: Callable[[], datetime] = _utcnow,
) -> list[dict[str, Any]]:
    """One check. Returns the alerts that were new this run."""
    try:
        if not trading_client.get_clock().is_open:
            logger.info("[monitor] market closed - nothing to watch")
            return []
        portfolio = fetch_portfolio_state(trading_client)
    except Exception as exc:  # noqa: BLE001 - a missed check is not an outage
        logger.warning("[warn] monitor could not read the account: %s", exc)
        return []

    moment = now()
    date = moment.strftime("%Y-%m-%d")
    current = scan(portfolio, load_theses(data_dir / "theses.json"), date=date, stamp=moment.isoformat())

    path = data_dir / ALERTS_FILE
    log, fresh = merge(load_alerts(path), current)
    if fresh:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"updated": moment.isoformat(), "alerts": log}, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        logger.warning("[monitor] %d new alert(s): %s", len(fresh), "; ".join(a["message"] for a in fresh))
        if telegram is not None:
            telegram.send_message(telegram_text(fresh))  # no-op under DRY_RUN, never raises
    else:
        logger.info("[monitor] %d position(s) checked, no new alerts", len(portfolio.get("holdings") or []))
    return fresh


def main(argv: list[str] | None = None) -> int:
    from bot.clients import get_trading_client
    from bot.notify import TelegramNotifier

    parser = argparse.ArgumentParser(prog="python -m bot.monitor", description=__doc__.splitlines()[0])
    parser.add_argument("--fixtures", type=Path, default=None)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    config: Config = load_config()
    if args.dry_run or args.fixtures is not None:
        config = dataclasses.replace(config, dry_run=True)

    if args.fixtures is not None:
        from tests.fakes import FakeTradingClient

        trading = FakeTradingClient(args.fixtures)
    else:
        trading = get_trading_client(config)

    telegram = TelegramNotifier(config.telegram_bot_token, config.telegram_chat_id, dry_run=config.dry_run)
    run_monitor(trading, data_dir=args.data_dir, telegram=telegram)
    return 0


if __name__ == "__main__":
    sys.exit(main())
