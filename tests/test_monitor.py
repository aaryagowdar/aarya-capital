"""The midday monitor: alerts only, once per ticker/kind/day, never an order."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from bot.monitor import (
    DAY_DROP_ALERT_PCT,
    DRAWDOWN_ALERT_PCT,
    merge,
    run_monitor,
    scan,
)
from tests.fakes import FakeTradingClient

NOW = datetime(2026, 8, 13, 16, 30, tzinfo=timezone.utc)


def _holding(ticker, *, price=100.0, pl=0.0, day=0.0):
    return {"ticker": ticker, "current_price": price, "avg_entry_price": 100.0,
            "unrealized_pl_pct": pl, "day_pct": day}


def _thesis(ticker, invalidation, triggered=None):
    return {"ticker": ticker, "entry_price": 100.0, "invalidation": invalidation,
            "invalidation_triggered": triggered}


def test_each_condition_raises_its_alert_and_healthy_positions_raise_none():
    portfolio = {"holdings": [
        _holding("DOWN", pl=DRAWDOWN_ALERT_PCT - 1),
        _holding("DROP", day=DAY_DROP_ALERT_PCT - 0.5),
        _holding("BROKE", price=80.0),
        _holding("FINE", pl=DRAWDOWN_ALERT_PCT + 3, day=DAY_DROP_ALERT_PCT + 2),
    ]}
    theses = {"open": [
        _thesis("BROKE", "Exit if it closes below $90"),
        _thesis("FINE", "Exit if it closes below $50"),
        # Already fired at a meeting: not news to anyone, must not re-alert.
        _thesis("DOWN", "Exit below $95", triggered="2026-08-12"),
        # A thesis on a name no longer held is not an intraday risk.
        _thesis("SOLD", "Exit below $500"),
    ]}
    alerts = scan(portfolio, theses, date="2026-08-13", stamp="t")
    kinds = sorted((a["ticker"], a["kind"]) for a in alerts)
    assert kinds == [("BROKE", "invalidation"), ("DOWN", "drawdown"), ("DROP", "day_drop")]


def test_an_alert_fires_once_per_day_not_every_hour():
    first = [{"key": "2026-08-13:X:drawdown"}]
    log, fresh = merge([], first)
    assert fresh == first
    log, fresh = merge(log, [{"key": "2026-08-13:X:drawdown"}])
    assert fresh == [] and len(log) == 1
    _, fresh = merge(log, [{"key": "2026-08-14:X:drawdown"}])
    assert len(fresh) == 1


class _Telegram:
    def __init__(self):
        self.sent = []

    def send_message(self, text):
        self.sent.append(text)
        return True


def test_a_run_writes_alerts_and_messages_but_never_orders(session_dir, tmp_path):
    trading = FakeTradingClient(session_dir)
    # Force a drawdown on whatever the fixture holds.
    positions = trading.get_all_positions()
    assert positions, "the recorded session holds positions"
    telegram = _Telegram()
    original = trading.get_all_positions

    def crashed():
        out = original()
        for p in out:
            p.unrealized_plpc = "-0.25"
        return out

    trading.get_all_positions = crashed
    fresh = run_monitor(trading, data_dir=tmp_path, telegram=telegram, now=lambda: NOW)

    assert fresh and all(a["kind"] == "drawdown" for a in fresh)
    saved = json.loads((tmp_path / "alerts.json").read_text(encoding="utf-8"))
    assert len(saved["alerts"]) == len(fresh)
    assert len(telegram.sent) == 1 and "No orders were placed" in telegram.sent[0]
    trading.assert_no_orders()

    # The next hour: same conditions, nothing new, no second message.
    assert run_monitor(trading, data_dir=tmp_path, telegram=telegram, now=lambda: NOW) == []
    assert len(telegram.sent) == 1


def test_a_closed_market_is_not_watched(tmp_path, fixtures_root):
    trading = FakeTradingClient(fixtures_root / "market_closed")
    assert run_monitor(trading, data_dir=tmp_path, now=lambda: NOW) == []
    assert not (tmp_path / "alerts.json").exists()
