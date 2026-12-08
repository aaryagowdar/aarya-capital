"""Offline stand-in for alpaca.trading.client.TradingClient.

Serves recorded fixtures for the read methods, and keeps submitted orders in
an in-memory blotter instead of sending them anywhere. There is no network
call and no credential in this object.

The one behavior worth knowing about: `get_order_by_id` returns `pending_new`
on the first call for an order and `filled` on the second. That is what makes
the Trader's fill-polling loop actually execute its loop body in tests rather
than succeeding on the first pass and leaving the retry path unexercised
(docs/LESSONS.md: submit_order returns before the fill). Construct with
`never_fills=True` to exercise the poll-timeout path instead.
"""

import uuid
from pathlib import Path
from typing import Any

from tests.fakes._util import Namespace, load_fixture, wrap


class FakeTradingClient:
    def __init__(
        self,
        fixtures_dir: str | Path,
        never_fills: bool = False,
        clock_file: str | None = None,
        paper: bool = True,
        untradable: set[str] | None = None,
    ) -> None:
        self.fixtures_dir = Path(fixtures_dir)
        self.never_fills = never_fills
        self._clock_file = clock_file or self._detect_clock_file()
        # What bot.clients.is_paper_trading_client reads. It stands in for the
        # real client's _sandbox/_base_url pair; a test can set paper=False to
        # prove the Trader's fuse refuses a non-paper client.
        self.paper = paper
        # Symbols the assets endpoint knows but will not trade (halted, OTC).
        self.untradable = {s.upper() for s in (untradable or set())}

        # Every order submitted this session, as (order_request, order_response).
        self.blotter: list[tuple[Any, Namespace]] = []
        # order_id -> number of get_order_by_id calls so far.
        self._poll_counts: dict[str, int] = {}
        self._submitted: dict[str, Namespace] = {}
        self.canceled_order_ids: list[str] = []

    def _detect_clock_file(self) -> str:
        """Recorded sessions carry clock_open.json/clock_closed.json; the
        derived degenerate scenarios carry a single clock.json."""
        if (self.fixtures_dir / "clock.json").exists():
            return "clock.json"
        return "clock_open.json"

    # -- read methods ------------------------------------------------------

    def get_account(self) -> Namespace:
        return wrap(load_fixture(self.fixtures_dir, "account.json"))

    def get_all_positions(self) -> list[Namespace]:
        return wrap(load_fixture(self.fixtures_dir, "positions.json"))

    def get_clock(self) -> Namespace:
        return wrap(load_fixture(self.fixtures_dir, self._clock_file))

    def get_portfolio_history(self, history_filter: Any = None) -> Namespace:
        return wrap(load_fixture(self.fixtures_dir, "portfolio_history.json"))

    def get_asset(self, symbol_or_asset_id: Any) -> Namespace:
        """Backs Compliance rule 4.

        The symbols this session actually recorded are the ones the assets
        endpoint knows; anything else raises, exactly as the real API 404s on
        a ticker that does not exist. That is the difference the rule has to
        catch, so the fake must not answer for symbols it never saw.
        """
        symbol = str(symbol_or_asset_id).upper()
        if symbol not in self.known_symbols:
            raise ValueError(f"asset not found: {symbol}")
        return wrap({
            "symbol": symbol,
            "asset_class": "us_equity",
            "status": "active",
            "tradable": symbol not in self.untradable,
            "exchange": "NASDAQ",
            "fractionable": True,
        })

    @property
    def known_symbols(self) -> set[str]:
        held = {p["symbol"] for p in load_fixture(self.fixtures_dir, "positions.json")}
        priced = set(load_fixture(self.fixtures_dir, "latest_trades.json"))
        return {s.upper() for s in held | priced}

    # -- write methods -----------------------------------------------------

    def submit_order(self, order_data: Any) -> Namespace:
        """Records the order and returns an accepted Order, shaped from the
        recorded order_pending.json so the response carries every field the
        real API returns rather than the four the caller happens to read."""
        template = load_fixture(self.fixtures_dir, "order_pending.json")
        order_id = str(uuid.uuid4())

        response = dict(template)
        response.update({
            "id": order_id,
            "client_order_id": str(uuid.uuid4()),
            "symbol": getattr(order_data, "symbol", None),
            "qty": str(getattr(order_data, "qty", "")) or None,
            "side": _enum_value(getattr(order_data, "side", None)),
            "order_type": _enum_value(getattr(order_data, "type", None)),
            "type": _enum_value(getattr(order_data, "type", None)),
            "time_in_force": _enum_value(getattr(order_data, "time_in_force", None)),
            "limit_price": _str_or_none(getattr(order_data, "limit_price", None)),
            "status": "accepted",
            "filled_at": None,
            "filled_avg_price": None,
            "filled_qty": "0",
        })

        wrapped = wrap(response)
        self._submitted[order_id] = response
        self.blotter.append((order_data, wrapped))
        return wrapped

    def get_order_by_id(self, order_id: Any, filter: Any = None) -> Namespace:
        key = str(order_id)
        submitted = self._submitted.get(key)
        if submitted is None:
            raise KeyError(
                f"No order {key} in this fake's blotter. Submit it through "
                "submit_order first, or assert against .blotter directly."
            )

        self._poll_counts[key] = self._poll_counts.get(key, 0) + 1
        first_call = self._poll_counts[key] == 1

        response = dict(submitted)
        if first_call or self.never_fills:
            response.update({
                "status": "pending_new",
                "filled_at": None,
                "filled_avg_price": None,
                "filled_qty": "0",
            })
        else:
            filled = load_fixture(self.fixtures_dir, "order_filled.json")
            response.update({
                "status": "filled",
                "filled_at": filled["filled_at"],
                "filled_avg_price": filled["filled_avg_price"],
                "filled_qty": response.get("qty"),
            })
        return wrap(response)

    def cancel_order_by_id(self, order_id: Any) -> None:
        self.canceled_order_ids.append(str(order_id))

    # -- test helpers ------------------------------------------------------

    @property
    def submitted_orders(self) -> list[Any]:
        """The order-request objects passed to submit_order, in order."""
        return [request for request, _ in self.blotter]

    def assert_no_orders(self) -> None:
        if self.blotter:
            symbols = [getattr(r, "symbol", "?") for r in self.submitted_orders]
            raise AssertionError(
                f"Expected no orders, but {len(self.blotter)} were submitted: {symbols}"
            )


def _enum_value(value: Any) -> Any:
    return getattr(value, "value", value)


def _str_or_none(value: Any) -> str | None:
    return None if value is None else str(value)
