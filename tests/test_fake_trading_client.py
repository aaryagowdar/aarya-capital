"""The fake has to behave enough like alpaca-py that a test passing against it
means something. These tests pin the behaviors later phases depend on."""

import pytest

from tests.fakes import FakeTradingClient


class _OrderRequest:
    """Stands in for MarketOrderRequest without importing the SDK."""

    def __init__(self, symbol="MSFT", qty=3, side="buy", type="market",
                 time_in_force="day", limit_price=None):
        self.symbol = symbol
        self.qty = qty
        self.side = side
        self.type = type
        self.time_in_force = time_in_force
        self.limit_price = limit_price


@pytest.fixture
def client(session_dir) -> FakeTradingClient:
    return FakeTradingClient(session_dir)


# -- read methods ----------------------------------------------------------

def test_get_account_serves_the_recorded_account(client):
    account = client.get_account()

    # alpaca-py keeps money as str; consumers wrap in float(). Asserting the
    # type here is what stops a fake that "helpfully" returns floats.
    assert isinstance(account.cash, str)
    assert float(account.portfolio_value) > 0


def test_get_all_positions_serves_recorded_positions(client):
    positions = client.get_all_positions()

    assert len(positions) > 0
    assert all(isinstance(p.symbol, str) for p in positions)
    assert all(float(p.qty) > 0 for p in positions)


def test_get_clock_reports_open_for_a_recorded_session(client):
    assert client.get_clock().is_open is True


def test_clock_file_can_be_forced_closed(session_dir):
    client = FakeTradingClient(session_dir, clock_file="clock_closed.json")

    assert client.get_clock().is_open is False


def test_degenerate_scenarios_use_their_own_clock(fixtures_root):
    """market_closed/ carries one clock.json, and it must report closed -
    this is what drives review-only mode."""
    assert FakeTradingClient(fixtures_root / "market_closed").get_clock().is_open is False
    assert FakeTradingClient(fixtures_root / "empty_portfolio").get_clock().is_open is True


def test_empty_portfolio_scenario_has_no_positions(fixtures_root):
    client = FakeTradingClient(fixtures_root / "empty_portfolio")

    assert client.get_all_positions() == []
    assert float(client.get_account().cash) > 0


def test_get_portfolio_history_serves_a_series(client):
    history = client.get_portfolio_history()

    assert len(history.equity) == len(history.timestamp)
    assert len(history.equity) > 0


def test_missing_fixture_raises_rather_than_serving_nothing(tmp_path):
    """A fake that silently returns {} for an absent fixture produces tests
    that assert against nothing at all."""
    with pytest.raises(FileNotFoundError, match="account.json"):
        FakeTradingClient(tmp_path).get_account()


def test_iso_timestamps_become_datetimes(client):
    """Fixtures were dumped with mode="json", so datetimes arrived as strings.
    The real SDK hands back datetime objects and v2 calls .strftime() on them."""
    from datetime import datetime

    assert isinstance(client.get_clock().timestamp, datetime)


# -- write methods ---------------------------------------------------------

def test_submit_order_records_to_blotter_and_returns_accepted(client):
    order = client.submit_order(_OrderRequest(symbol="MSFT", qty=3, side="buy"))

    assert order.status == "accepted"
    assert order.symbol == "MSFT"
    assert order.qty == "3"
    assert order.side == "buy"
    assert len(client.blotter) == 1
    assert client.submitted_orders[0].symbol == "MSFT"


def test_submit_order_never_leaves_the_process(client):
    """No network, no credentials - the point of the whole phase."""
    for symbol in ("MSFT", "GILD", "JPM"):
        client.submit_order(_OrderRequest(symbol=symbol))

    assert [r.symbol for r in client.submitted_orders] == ["MSFT", "GILD", "JPM"]


def test_get_order_by_id_is_pending_then_filled(client):
    """The fill-polling loop must genuinely execute its loop body. If the
    first poll returned 'filled', the retry path would never be exercised
    and docs/LESSONS.md's slippage lesson would go untested."""
    order = client.submit_order(_OrderRequest())

    first = client.get_order_by_id(order.id)
    second = client.get_order_by_id(order.id)

    assert first.status == "pending_new"
    assert first.filled_avg_price is None
    assert second.status == "filled"
    assert float(second.filled_avg_price) > 0
    assert second.filled_qty == order.qty


def test_poll_counters_are_per_order(client):
    """Two orders in one session must each get their own pending-then-filled
    sequence, not share a global counter."""
    first_order = client.submit_order(_OrderRequest(symbol="MSFT"))
    second_order = client.submit_order(_OrderRequest(symbol="GILD"))

    client.get_order_by_id(first_order.id)
    client.get_order_by_id(first_order.id)

    assert client.get_order_by_id(second_order.id).status == "pending_new"
    assert client.get_order_by_id(second_order.id).status == "filled"


def test_never_fills_mode_stays_pending_forever(session_dir):
    """The timeout path: 10 attempts, then record fill_price None and move on."""
    client = FakeTradingClient(session_dir, never_fills=True)
    order = client.submit_order(_OrderRequest())

    statuses = [client.get_order_by_id(order.id).status for _ in range(10)]

    assert set(statuses) == {"pending_new"}


def test_get_order_by_id_rejects_unknown_orders(client):
    with pytest.raises(KeyError):
        client.get_order_by_id("not-a-real-order-id")


def test_cancel_order_by_id_is_recorded(client):
    order = client.submit_order(_OrderRequest())

    client.cancel_order_by_id(order.id)

    assert client.canceled_order_ids == [order.id]


def test_assert_no_orders_helper(client):
    client.assert_no_orders()

    client.submit_order(_OrderRequest(symbol="TSLA"))

    with pytest.raises(AssertionError, match="TSLA"):
        client.assert_no_orders()
