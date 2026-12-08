"""Offline stand-ins for alpaca's StockHistoricalDataClient and NewsClient.

Both replay the recorded fixtures through the same attribute-accessible
wrapper the trading fake uses, so `bot/datafeeds.py` runs its real code path -
including the real `StockBarsRequest` / `NewsRequest` construction - with no
network call and no credential.

Bars live in two fixture files (`bars_spy_120d.json` and `bars_holdings.json`)
because that is how `tools/record_fixtures.py` captures them. They are merged
on load and then filtered to whatever the request asked for, so a request for
a symbol that was never recorded returns nothing rather than everything.
"""

from pathlib import Path
from typing import Any

from tests.fakes._util import Namespace, load_fixture, wrap


def _requested(request: Any) -> list[str]:
    symbols = getattr(request, "symbol_or_symbols", None)
    if symbols is None:
        return []
    if isinstance(symbols, str):
        return [symbols]
    return [str(s) for s in symbols]


class FakeDataClient:
    def __init__(self, fixtures_dir: str | Path, fail: bool = False) -> None:
        self.fixtures_dir = Path(fixtures_dir)
        # Set to raise on every call - the fail-soft path in datafeeds.py has
        # to be exercised against a client that actually throws, not only
        # against a fixture that happens to be empty.
        self.fail = fail
        self.bars_requests: list[list[str]] = []
        self.price_requests: list[list[str]] = []

    def _all_bars(self) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for name in ("bars_spy_120d.json", "bars_holdings.json"):
            payload = load_fixture(self.fixtures_dir, name)
            merged.update(payload.get("data", {}) or {})
        return merged

    def get_stock_bars(self, request: Any) -> Namespace:
        if self.fail:
            raise RuntimeError("simulated Alpaca bars outage")
        symbols = _requested(request)
        self.bars_requests.append(symbols)
        available = self._all_bars()
        data = {s: available[s] for s in symbols if s in available}
        return wrap({"data": data})

    def get_stock_latest_trade(self, request: Any) -> dict[str, Namespace]:
        if self.fail:
            raise RuntimeError("simulated Alpaca latest-trade outage")
        symbols = _requested(request)
        self.price_requests.append(symbols)
        recorded = load_fixture(self.fixtures_dir, "latest_trades.json")
        return {s: wrap(recorded[s]) for s in symbols if s in recorded}


class FakeNewsClient:
    def __init__(self, fixtures_dir: str | Path, fail: bool = False) -> None:
        self.fixtures_dir = Path(fixtures_dir)
        self.fail = fail
        self.requests: list[Any] = []

    def get_news(self, request: Any) -> Namespace:
        if self.fail:
            raise RuntimeError("simulated Alpaca news outage")
        self.requests.append(request)
        return wrap(load_fixture(self.fixtures_dir, "alpaca_news.json"))
