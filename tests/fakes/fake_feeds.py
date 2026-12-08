"""Fixture-backed stand-ins for the three feeds that are not SDK clients.

Alpaca has fakes with a client shape (`FakeTradingClient`, `FakeDataClient`,
`FakeNewsClient`); RSS, Quiver and yfinance are reached through injected
callables instead, so this module supplies those callables. Together with the
client fakes they are what makes `--fixtures` a complete offline session: zero
sockets, zero credentials, zero yfinance rate limits.

`fixture_http_get` serves BOTH Google RSS and Quiver, dispatching on the URL,
because `bot/pipeline.py` passes one `http_get` to both fetchers - which is
also what production does with `requests.get`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from bot.datafeeds import NEWS_SEARCH_TERMS


class FixtureResponse:
    """The two attributes `bot/datafeeds.py` reads off a requests.Response."""

    def __init__(self, *, text: str = "", payload: Any = None) -> None:
        self.text = text
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self) -> None:
        return None

    def json(self) -> Any:
        return self._payload


def fixture_http_get(fixtures_dir: str | Path) -> Callable[..., FixtureResponse]:
    """`http_get(url, ...)` over the recorded RSS and Quiver fixtures.

    A URL this scenario has no fixture for raises rather than returning empty:
    every fetcher in `bot/datafeeds.py` is fail-soft, so a silent `{}` here
    would be indistinguishable from a feed that legitimately returned nothing,
    and a whole broken fixture set would still look like a normal session.
    """
    root = Path(fixtures_dir)

    def http_get(url: str, **kwargs: Any) -> FixtureResponse:
        if "quiverquant.com" in url:
            name = "quiver_insiders.json" if "insiders" in url else "quiver_congress.json"
            return FixtureResponse(payload=_load(root / name, default=[]))

        if "news.google.com" in url:
            for term in NEWS_SEARCH_TERMS:
                if term.replace(" ", "%20") in url:
                    slug = term.lower().replace(" ", "_")
                    path = root / f"google_rss_{slug}.xml"
                    return FixtureResponse(text=path.read_text(encoding="utf-8"))

        raise AssertionError(f"No recorded fixture for {url!r} in {root}")

    return http_get


def fixture_info_getter(fixtures_dir: str | Path) -> Callable[[str], dict[str, Any]]:
    """yfinance's `Ticker(...).info`, rebuilt from the recorded fundamentals.

    The fixture stores the *normalized* columns this bot keeps (pe_ratio, eps,
    market_cap), so this maps them back to Yahoo's own key names - the point
    of the fake is to exercise `fetch_fundamentals`' real mapping code, not to
    bypass it.
    """
    root = Path(fixtures_dir)

    def info_getter(ticker: str) -> dict[str, Any]:
        recorded = _load(root / "yfinance_fundamentals.json", default={})
        row = recorded.get(str(ticker).upper().strip()) or {}
        return {
            "trailingPE": row.get("pe_ratio"),
            "trailingEps": row.get("eps"),
            "marketCap": row.get("market_cap"),
        }

    return info_getter


def fixture_calendar_getter(fixtures_dir: str | Path) -> Callable[[str], dict[str, Any]]:
    """yfinance's `Ticker(...).calendar`.

    No scenario records one: Yahoo returned nothing for the calendar on the
    capture runs, which is the documented normal state of this feed. Returning
    `{}` keeps that honest rather than inventing dated events the fixtures
    never had.
    """
    calendar_file = Path(fixtures_dir) / "yfinance_earnings.json"

    def calendar_getter(ticker: str) -> dict[str, Any]:
        recorded = _load(calendar_file, default={})
        date = recorded.get(str(ticker).upper().strip())
        return {"Earnings Date": [date]} if date else {}

    return calendar_getter


def _load(path: Path, *, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))
