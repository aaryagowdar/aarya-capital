"""bot/agents/trader.py - execution, the fill poll, and the fuse.

Three things are being pinned here:

- **slippage comes from the poll, not the submit** (docs/LESSONS.md). The fake
  deliberately returns no fill price on the submit response, so a Trader that
  read it there records `None` and the test fails;
- **the poll is bounded**, and a timeout records `fill_price: null` and lets
  the session continue to its memory commit; and
- **the fuse**, which has to refuse an order when *any one* of its four
  conditions is wrong, since its whole purpose is surviving a
  misconfiguration of the other three.
"""

import json
from pathlib import Path

import jsonschema
import pytest

from bot.agents.compliance import SizedOrder
from bot.agents.trader import (
    POLL_ATTEMPTS,
    POLL_INTERVAL_SECONDS,
    STATUS_DRY_RUN,
    STATUS_POLL_TIMEOUT,
    STATUS_SUBMIT_FAILED,
    Trader,
    to_dashboard_trades,
)
from bot.clients import is_paper_trading_client
from tests.fakes import FakeTradingClient

BUY = SizedOrder(
    action="BUY", ticker="F", qty=10, intended_price=13.99,
    alloc_pct_requested=5.0, alloc_pct_applied=5.0, responds_to="test",
)
SELL = SizedOrder(
    action="SELL", ticker="F", qty=10, intended_price=13.99,
    alloc_pct_requested=100.0, alloc_pct_applied=100.0, avg_entry_price=12.00,
)


@pytest.fixture
def live_env(monkeypatch):
    """The only environment in which the fuse permits a submission."""
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")


class Sleeps(list):
    def __call__(self, seconds):
        self.append(seconds)


def trader(client, *, dry_run=False, sleep=None, **kwargs):
    return Trader(
        client, dry_run=dry_run, session="open",
        sleep=sleep if sleep is not None else Sleeps(), **kwargs,
    )


# ---------------------------------------------------------------------------
# The two gate tests
# ---------------------------------------------------------------------------
def test_slippage_logged_from_poll_not_submit(session_dir, live_env):
    """`submit_order` returns before the fill and its response carries no fill
    price, so intended-vs-actual can only come from `get_order_by_id`."""
    client = FakeTradingClient(session_dir)
    records = trader(client).execute([BUY])

    # The submit response really is empty of fill data - this is what makes the
    # assertion below a test of the poll rather than a coincidence.
    _, submitted = client.blotter[0]
    assert submitted.filled_avg_price is None
    assert submitted.status == "accepted"

    record = records[0]
    assert record["fill_price"] == 14.01               # order_filled.json, via the poll
    assert record["intended_price"] == 13.99
    assert record["slippage_pct"] == pytest.approx((14.01 - 13.99) / 13.99 * 100, abs=1e-4)
    assert record["status"] == "filled"
    assert record["placed"] is True


def test_fill_poll_times_out_and_continues(session_dir, live_env):
    """An unbounded poll on an order that never fills burns the job timeout and
    the memory commit never happens. Bounded at 10 x 3s, then move on."""
    client = FakeTradingClient(session_dir, never_fills=True)
    sleeps = Sleeps()
    records = trader(client, sleep=sleeps).execute([BUY, SELL])

    first = records[0]
    assert first["fill_price"] is None
    assert first["slippage_pct"] is None
    assert first["status"] == STATUS_POLL_TIMEOUT
    assert first["placed"] is True                     # the order WAS sent

    # Bounded, in literals rather than in the constants under test: 10 attempts
    # per order with no sleep after the last one, so 9 waits of 3s each, and at
    # most 30 seconds of wall clock per order.
    assert len(sleeps) == 2 * 9
    assert set(sleeps) == {3}
    assert sum(sleeps) <= 2 * 30

    # ...and the session carried on to the second order rather than aborting.
    assert len(records) == 2
    assert len(client.blotter) == 2
    assert records[1]["ticker"] == "F" and records[1]["action"] == "SELL"


# ---------------------------------------------------------------------------
# The fuse
# ---------------------------------------------------------------------------
def test_all_four_conditions_aligned_submits(session_dir, live_env):
    client = FakeTradingClient(session_dir)
    trader(client).execute([BUY])
    assert len(client.blotter) == 1


@pytest.mark.parametrize("break_it", ["dry_run_flag", "env_unset", "env_one", "no_key", "not_paper"])
def test_any_single_broken_condition_refuses_to_submit(session_dir, monkeypatch, break_it):
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")

    dry_run = False
    paper = True
    if break_it == "dry_run_flag":
        dry_run = True
    elif break_it == "env_unset":
        monkeypatch.delenv("DRY_RUN")
    elif break_it == "env_one":
        monkeypatch.setenv("DRY_RUN", "1")
    elif break_it == "no_key":
        monkeypatch.delenv("ALPACA_API_KEY")
    elif break_it == "not_paper":
        paper = False

    client = FakeTradingClient(session_dir, paper=paper)
    records = trader(client, dry_run=dry_run).execute([BUY])

    client.assert_no_orders()
    assert records[0]["status"] == STATUS_DRY_RUN
    assert records[0]["placed"] is False
    assert records[0]["fill_price"] is None


def test_an_unset_dry_run_defaults_to_dry(session_dir, monkeypatch):
    """`os.environ.get("DRY_RUN", "1")` - not knowing must never mean trade.
    Note this is deliberately stricter than bot/config.py's own default; the
    fuse exists precisely so it does not have to trust that value."""
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")
    client = FakeTradingClient(session_dir)

    assert trader(client)._may_submit()[0] is False
    trader(client).execute([BUY])
    client.assert_no_orders()


def test_dry_run_still_produces_records_for_the_transcript(session_dir):
    """Invariant 5: DRY_RUN never places an order, but it does write data/.
    A dry run that produced no records would leave the session invisible."""
    records = trader(FakeTradingClient(session_dir), dry_run=True).execute([BUY, SELL])
    assert len(records) == 2
    assert all(r["status"] == STATUS_DRY_RUN and not r["placed"] for r in records)
    assert to_dashboard_trades(records) == []          # ...but never in the blotter


def test_no_orders_means_no_fuse_warning(session_dir, caplog):
    with caplog.at_level("WARNING"):
        assert trader(FakeTradingClient(session_dir), dry_run=True).execute([]) == []
    assert "not submitting" not in caplog.text


# ---------------------------------------------------------------------------
# is_paper_trading_client - what the fuse's fourth condition actually reads
# ---------------------------------------------------------------------------
def test_the_real_trading_client_is_recognized_as_paper():
    """alpaca-py keeps no public `paper` attribute - it turns the flag into
    `_sandbox` plus a base URL. A naive `getattr(client, "paper", False)` would
    refuse the real production client and the bot would never trade at all."""
    from alpaca.trading.client import TradingClient

    # paper=True is the literal bot/clients.py uses; no file may ever construct
    # one with paper=False, so the live case below is a stub, not a real client.
    assert is_paper_trading_client(TradingClient("key", "secret", paper=True)) is True


def test_a_live_addressed_client_is_refused():
    class LiveLooking:
        _sandbox = False
        _base_url = "https://api.alpaca.markets"

    assert is_paper_trading_client(LiveLooking()) is False


def test_disagreeing_signals_are_refused():
    class Mixed:
        paper = True
        _sandbox = False
        _base_url = "https://paper-api.alpaca.markets"

    assert is_paper_trading_client(Mixed()) is False


def test_a_client_with_no_signals_at_all_is_refused():
    assert is_paper_trading_client(object()) is False


# ---------------------------------------------------------------------------
# Order construction and polling behavior
# ---------------------------------------------------------------------------
def test_orders_are_whole_share_market_day_orders(session_dir, live_env):
    from alpaca.trading.enums import OrderSide, TimeInForce

    client = FakeTradingClient(session_dir)
    trader(client).execute([BUY, SELL])

    buy, sell = client.submitted_orders
    assert (buy.symbol, buy.qty, buy.side, buy.time_in_force) == (
        "F", 10, OrderSide.BUY, TimeInForce.DAY
    )
    assert sell.side is OrderSide.SELL
    assert float(buy.qty).is_integer(), "whole shares only - Alpaca rejects a fractional market order"


def test_a_terminal_status_stops_the_poll_early(session_dir, live_env):
    class Canceled(FakeTradingClient):
        def get_order_by_id(self, order_id, filter=None):
            order = super().get_order_by_id(order_id, filter)
            order.status = "canceled"
            return order

    sleeps = Sleeps()
    records = trader(Canceled(session_dir), sleep=sleeps).execute([BUY])

    assert records[0]["status"] == "canceled"
    assert records[0]["fill_price"] is None
    assert sleeps == [], "a canceled order is finished; there is nothing to wait for"


def test_a_partial_fill_at_timeout_records_what_actually_filled(session_dir, live_env):
    class Partial(FakeTradingClient):
        def get_order_by_id(self, order_id, filter=None):
            order = super().get_order_by_id(order_id, filter)
            order.status = "partially_filled"
            order.filled_qty = "4"
            order.filled_avg_price = "14.05"
            return order

    record = trader(Partial(session_dir)).execute([BUY])[0]

    assert record["status"] == "partially_filled"
    assert record["qty"] == 4                          # not the 10 we asked for
    assert record["fill_price"] == 14.05


def test_a_poll_error_does_not_lose_the_order(session_dir, live_env):
    class FlakyPoll(FakeTradingClient):
        def get_order_by_id(self, order_id, filter=None):
            raise RuntimeError("transient 502")

    record = trader(FlakyPoll(session_dir)).execute([BUY])[0]

    assert record["placed"] is True                    # it was submitted
    assert record["status"] == STATUS_POLL_TIMEOUT
    assert record["fill_price"] is None


def test_a_failed_submit_is_recorded_and_the_session_continues(session_dir, live_env, caplog):
    class FirstSubmitFails(FakeTradingClient):
        attempts = 0

        def submit_order(self, order_data):
            FirstSubmitFails.attempts += 1
            if FirstSubmitFails.attempts == 1:
                raise RuntimeError("422 insufficient buying power")
            return super().submit_order(order_data)

    client = FirstSubmitFails(session_dir)
    with caplog.at_level("ERROR"):
        records = trader(client).execute([BUY, SELL])

    assert records[0]["status"] == STATUS_SUBMIT_FAILED
    assert records[0]["placed"] is False
    assert "insufficient buying power" in records[0]["error"]
    assert records[1]["placed"] is True                # the second order still went


# ---------------------------------------------------------------------------
# Realized P/L
# ---------------------------------------------------------------------------
def test_realized_pl_on_a_sell_uses_the_fill_price(session_dir, live_env):
    record = trader(FakeTradingClient(session_dir)).execute([SELL])[0]
    # v2 could only ever compute this against the estimate, because it never
    # polled for a fill.
    assert record["realized_pl_pct"] == pytest.approx((14.01 - 12.00) / 12.00 * 100, abs=0.01)


def test_realized_pl_falls_back_to_the_intended_price_on_a_timeout(session_dir, live_env):
    record = trader(FakeTradingClient(session_dir, never_fills=True)).execute([SELL])[0]
    assert record["fill_price"] is None
    assert record["realized_pl_pct"] == pytest.approx((13.99 - 12.00) / 12.00 * 100, abs=0.01)


def test_a_buy_has_no_realized_pl(session_dir, live_env):
    assert trader(FakeTradingClient(session_dir)).execute([BUY])[0]["realized_pl_pct"] is None


# ---------------------------------------------------------------------------
# Contract
# ---------------------------------------------------------------------------
def test_dashboard_trades_match_the_schema_and_exclude_unplaced(session_dir, live_env):
    schema = json.loads(Path("schemas/dashboard.json").read_text(encoding="utf-8"))
    trade_schema = dict(schema["$defs"]["trade"])
    trade_schema["$defs"] = schema["$defs"]

    client = FakeTradingClient(session_dir)
    records = trader(client).execute([BUY, SELL])
    trades = to_dashboard_trades(records)

    assert len(trades) == 2
    for trade in trades:
        jsonschema.validate(trade, trade_schema)


def test_the_poll_budget_is_the_documented_one():
    """docs/LESSONS.md fixes this at 10 x 3s. Asserted as literals on purpose:
    a test that reads the same constant it is checking would follow the value
    anywhere it was moved, which is how the C2 landmine survived Phase 2."""
    assert (POLL_ATTEMPTS, POLL_INTERVAL_SECONDS) == (10, 3)


def test_the_trader_re_implements_no_rule_logic():
    """CLAUDE.md invariant 1: Compliance is the single source of truth for the
    hard rules and emits the final sized orders. v2's bug came from rule logic
    and execution logic sharing a function, so this asserts they no longer do."""
    source = Path("bot/agents/trader.py").read_text(encoding="utf-8")
    for forbidden in (
        "MAX_ALLOCATION_PCT", "MAX_POSITION_PCT", "MAX_TRADES_PER_SESSION",
        "alloc_pct", "portfolio_value", "concentration",
    ):
        assert forbidden not in source, f"{forbidden} belongs in compliance.py, not the Trader"


# ---------------------------------------------------------------------------
# Review regressions (code-review high, 2026-08-13)
# ---------------------------------------------------------------------------
def test_a_known_partial_fill_survives_an_error_on_the_final_poll(session_dir, live_env):
    """REGRESSION: the per-attempt exception handler set `current = None`, so a
    transient 502 on poll 10 discarded nine successful observations of a real
    fill - and the blotter then reported 10 shares that were never bought."""
    class FlakyLastPoll(FakeTradingClient):
        polls = 0

        def get_order_by_id(self, order_id, filter=None):
            FlakyLastPoll.polls += 1
            if FlakyLastPoll.polls >= POLL_ATTEMPTS:
                raise RuntimeError("transient 502")
            order = super().get_order_by_id(order_id, filter)
            order.status = "partially_filled"
            order.filled_qty = "4"
            order.filled_avg_price = "14.05"
            return order

    record = trader(FlakyLastPoll(session_dir)).execute([BUY])[0]

    assert record["status"] == "partially_filled"
    assert record["qty"] == 4
    assert record["fill_price"] == 14.05


def test_a_rejected_order_is_not_a_trade(session_dir, live_env):
    """REGRESSION: `placed` is True for anything the API accepted for
    submission, including orders it then rejected. Filtering the blotter on it
    put a 10-share BUY that never happened into the permanent record."""
    class Rejected(FakeTradingClient):
        def get_order_by_id(self, order_id, filter=None):
            order = super().get_order_by_id(order_id, filter)
            order.status = "rejected"
            return order

    records = Trader(
        Rejected(session_dir), dry_run=False, session="open", sleep=Sleeps()
    ).execute([BUY, SELL])

    assert [r["status"] for r in records] == ["rejected", "rejected"]
    assert to_dashboard_trades(records) == []


def test_a_rejected_sell_reports_no_realized_pl(session_dir, live_env):
    """There is no realized return on a trade that did not happen, and this
    number eventually reaches the permanent track record."""
    class Rejected(FakeTradingClient):
        def get_order_by_id(self, order_id, filter=None):
            order = super().get_order_by_id(order_id, filter)
            order.status = "canceled"
            return order

    record = trader(Rejected(session_dir)).execute([SELL])[0]
    assert record["status"] == "canceled"
    assert record["realized_pl_pct"] is None


def test_a_dry_run_sell_reports_no_realized_pl(session_dir):
    record = trader(FakeTradingClient(session_dir), dry_run=True).execute([SELL])[0]
    assert record["realized_pl_pct"] is None


def test_a_timed_out_order_stays_in_the_blotter(session_dir, live_env):
    """The other side of the same filter: a timed-out order is live and will
    probably fill, which is why schemas/dashboard.json documents
    `fill_price: null` as a dash rather than as an error."""
    records = trader(FakeTradingClient(session_dir, never_fills=True)).execute([BUY])
    trades = to_dashboard_trades(records)

    assert len(trades) == 1
    assert trades[0]["fill_price"] is None


def test_blotter_record_carries_sleeve_and_horizon(session_dir) -> None:
    from dataclasses import replace

    (record,) = trader(FakeTradingClient(session_dir), dry_run=True).execute(
        [replace(BUY, sleeve="dividend", horizon="years")]
    )
    assert (record["sleeve"], record["horizon"]) == ("dividend", "years")
