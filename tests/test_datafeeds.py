"""bot/datafeeds.py - invariant 4: every external feed fails soft.

The point of most of these tests is not that a fetcher works, it is that a
*broken* fetcher returns empty instead of raising. So the failure paths are
driven by clients that genuinely throw, never by a fixture that happens to be
empty - an empty fixture would pass a fetcher that had no error handling at
all.
"""

from datetime import datetime, timedelta, timezone

from typing import Any

import pytest

from bot import datafeeds
from tests.fakes import FakeDataClient, FakeNewsClient, FakeTradingClient

NOW = datetime(2026, 8, 13, 14, 31, tzinfo=timezone.utc)


def now() -> datetime:
    return NOW


class Boom:
    """A client whose every method raises."""

    def __getattr__(self, name):
        def explode(*args, **kwargs):
            raise RuntimeError(f"simulated outage in {name}")
        return explode


class FakeResponse:
    def __init__(self, text="", payload=None, status=200):
        self.text = text
        self._payload = payload
        self.status = status

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")

    def json(self):
        return self._payload


# ---------------------------------------------------------------------------
# Broker state - the one feed deliberately allowed to raise
# ---------------------------------------------------------------------------
def test_portfolio_state_reads_the_recorded_account(session_dir):
    state = datafeeds.fetch_portfolio_state(FakeTradingClient(session_dir))

    assert state["cash"] == 3.11
    assert state["portfolio_value"] == 108205.25
    assert [h["ticker"] for h in state["holdings"]] == [
        "CRWV", "F", "GILD", "JPM", "MSFT", "XLE", "XLK"
    ]

    crwv = state["holdings"][0]
    assert crwv["quantity"] == 54.0
    # Compliance sizes SELLs against qty_available, not qty.
    assert crwv["quantity_available"] == 54.0
    assert crwv["avg_entry_price"] == 106.3
    assert crwv["unrealized_pl_pct"] == 4.33
    assert crwv["day_pct"] == 2.94  # change_today, as a percent


def test_portfolio_state_is_not_fail_soft():
    """Deliberate exception to invariant 4: the broker account is not a feed.
    A session that cannot see the book must stop, not proceed on `{}`."""
    with pytest.raises(RuntimeError):
        datafeeds.fetch_portfolio_state(Boom())


# ---------------------------------------------------------------------------
# Bars and prices
# ---------------------------------------------------------------------------
def test_fetch_bars_normalizes_to_floats_oldest_first(session_dir):
    bars = datafeeds.fetch_bars(FakeDataClient(session_dir), ["SPY", "MSFT"], now=now)

    assert set(bars) == {"SPY", "MSFT"}
    assert len(bars["SPY"]) == 139
    first, last = bars["SPY"][0], bars["SPY"][-1]
    assert first["timestamp"] < last["timestamp"]
    assert all(isinstance(first[k], float) for k in ("open", "high", "low", "close", "volume"))


def test_fetch_bars_fails_soft(session_dir, caplog):
    with caplog.at_level("WARNING"):
        assert datafeeds.fetch_bars(FakeDataClient(session_dir, fail=True), ["SPY"], now=now) == {}
    assert "[warn]" in caplog.text


def test_fetch_bars_with_no_symbols_makes_no_call(session_dir):
    client = FakeDataClient(session_dir)
    assert datafeeds.fetch_bars(client, [], now=now) == {}
    assert client.bars_requests == []


def test_fetch_bars_returns_empty_when_nothing_was_recorded(fixtures_root):
    """all_feeds_dead has real account data but no bars - the exact shape of a
    dead market-data feed, and it must not raise."""
    client = FakeDataClient(fixtures_root / "all_feeds_dead")
    assert datafeeds.fetch_bars(client, ["SPY", "MSFT"], now=now) == {}


def test_fetch_latest_prices(session_dir):
    prices = datafeeds.fetch_latest_prices(FakeDataClient(session_dir), ["SPY", "MSFT", "SPY"])
    assert prices == {"SPY": 779.0, "MSFT": 498.58}


def test_fetch_latest_prices_fails_soft(session_dir):
    assert datafeeds.fetch_latest_prices(FakeDataClient(session_dir, fail=True), ["SPY"]) == {}


def test_fetch_latest_prices_drops_unpriced_symbols(session_dir):
    """A symbol the API does not return is simply absent - that absence is how
    Compliance rule 4 learns a ticker is not real."""
    prices = datafeeds.fetch_latest_prices(FakeDataClient(session_dir), ["SPY", "NOTATICKER"])
    assert "NOTATICKER" not in prices


def test_price_lookup_falls_back_to_a_single_fetch_and_memoizes_the_miss(session_dir):
    client = FakeDataClient(session_dir)
    lookup = datafeeds.make_price_lookup({"MSFT": 498.58}, client)

    assert lookup("MSFT") == 498.58
    assert client.price_requests == []          # served from the batch

    assert lookup("spy") == 779.0               # case-insensitive fallback fetch
    assert lookup("SPY") == 779.0               # then cached
    assert client.price_requests == [["SPY"]]

    assert lookup("NOTATICKER") is None
    assert lookup("NOTATICKER") is None
    assert client.price_requests == [["SPY"], ["NOTATICKER"]]  # miss cached, not re-fetched


def test_price_lookup_without_a_client_returns_none_for_unknown():
    lookup = datafeeds.make_price_lookup({"MSFT": 498.58})
    assert lookup("NVDA") is None


# ---------------------------------------------------------------------------
# Asset checker - the one fetcher that denies rather than returning empty
# ---------------------------------------------------------------------------
def test_asset_checker_approves_a_recorded_tradable_ticker(session_dir):
    is_tradable = datafeeds.make_asset_checker(FakeTradingClient(session_dir))
    assert is_tradable("MSFT") is True
    assert is_tradable("msft") is True


def test_asset_checker_denies_unknown_and_untradable(session_dir):
    client = FakeTradingClient(session_dir, untradable={"F"})
    is_tradable = datafeeds.make_asset_checker(client)

    assert is_tradable("NOTATICKER") is False   # the endpoint 404s
    assert is_tradable("F") is False            # known but halted/untradable


def test_asset_checker_denies_on_api_error(caplog):
    """Rule 4 must fail CLOSED. Everything else in this module feeds a
    briefing; this feeds a gate, and 'unknown' can never mean 'trade it'."""
    with caplog.at_level("WARNING"):
        assert datafeeds.make_asset_checker(Boom())("MSFT") is False
    assert "denying" in caplog.text


def test_asset_checker_caches(session_dir):
    calls = []

    class Counting(FakeTradingClient):
        def get_asset(self, symbol_or_asset_id):
            calls.append(symbol_or_asset_id)
            return super().get_asset(symbol_or_asset_id)

    is_tradable = datafeeds.make_asset_checker(Counting(session_dir))
    is_tradable("MSFT")
    is_tradable("MSFT")
    assert calls == ["MSFT"]


# ---------------------------------------------------------------------------
# News
# ---------------------------------------------------------------------------
def test_fetch_alpaca_news_parses_the_wire(session_dir):
    headlines = datafeeds.fetch_alpaca_news(FakeNewsClient(session_dir), ["MSFT"], now=now)

    assert len(headlines) == 25
    first = headlines[0]
    assert first["headline"].startswith("IREN Jumps 10%")
    assert first["symbols"] == ["BTCUSD", "DELL", "IREN", "MSFT", "NVDA"]
    # created_at is a real datetime on both the SDK model and the replayed
    # fixture (tests/fakes/_util.py) - strftime here would explode on a str.
    assert first["time"] == "2026-08-13 14:16 UTC"


def test_fetch_alpaca_news_fails_soft(session_dir):
    assert datafeeds.fetch_alpaca_news(FakeNewsClient(session_dir, fail=True), ["MSFT"], now=now) == []


def test_fetch_alpaca_news_empty_wire_is_not_an_error(fixtures_root):
    client = FakeNewsClient(fixtures_root / "all_feeds_dead")
    assert datafeeds.fetch_alpaca_news(client, ["MSFT"], now=now) == []


# ---------------------------------------------------------------------------
# Google RSS
# ---------------------------------------------------------------------------
def _rss_getter(session_dir, *, failing_terms=()):
    """Serves the recorded XML for whichever search term is in the URL. The
    URL is built with requests' own quoting, so spaces arrive as %20."""
    def http_get(url, timeout=None):
        assert timeout == datafeeds.HTTP_TIMEOUT_SECONDS
        for term in datafeeds.NEWS_SEARCH_TERMS:
            if term.replace(" ", "%20") not in url:
                continue
            if term in failing_terms:
                raise RuntimeError("simulated RSS outage")
            slug = term.lower().replace(" ", "_")
            return FakeResponse(text=(session_dir / f"google_rss_{slug}.xml").read_text(encoding="utf-8"))
        raise AssertionError(f"unexpected RSS url {url}")
    return http_get


def test_fetch_google_rss_reads_every_recorded_feed(session_dir):
    feeds = datafeeds.fetch_google_rss(
        http_get=_rss_getter(session_dir),
        now=lambda: datetime(2026, 8, 13, 14, 31, tzinfo=timezone.utc),
    )

    assert set(feeds) == set(datafeeds.NEWS_SEARCH_TERMS)
    assert all(len(v) <= datafeeds.NEWS_HEADLINES_PER_TERM for v in feeds.values())
    assert any(feeds.values()), "the recorded feeds are not empty"


def test_one_dead_feed_does_not_lose_the_others(session_dir):
    feeds = datafeeds.fetch_google_rss(
        http_get=_rss_getter(session_dir, failing_terms=("FDA approval",)),
        now=now,
    )
    assert feeds["FDA approval"] == []
    assert feeds["stock market today"]


def test_parse_rss_rejects_a_well_formed_error_page(caplog):
    """docs/LESSONS.md: a saved 503 page is perfectly well-formed XML, so
    'it parsed' is not 'it's a feed'. The root tag is the real check."""
    with caplog.at_level("WARNING"):
        assert datafeeds.parse_rss("<html><body><h1>503 Service Unavailable</h1></body></html>") == []
    assert "not <rss>" in caplog.text


def test_parse_rss_rejects_malformed_xml():
    assert datafeeds.parse_rss("<rss><channel><item>oops") == []


def test_parse_rss_filters_by_cutoff_and_limit():
    xml = """<?xml version="1.0"?><rss version="2.0"><channel>
      <item><title>Fresh A</title><pubDate>Thu, 13 Aug 2026 12:00:00 GMT</pubDate></item>
      <item><title>Stale</title><pubDate>Mon, 03 Aug 2026 12:00:00 GMT</pubDate></item>
      <item><title>Fresh B</title><pubDate>Thu, 13 Aug 2026 09:00:00 GMT</pubDate></item>
      <item><title>Undated</title></item>
    </channel></rss>"""
    cutoff = NOW - timedelta(hours=24)

    assert datafeeds.parse_rss(xml, cutoff=cutoff) == ["Fresh A", "Fresh B", "Undated"]
    assert datafeeds.parse_rss(xml, cutoff=cutoff, limit=1) == ["Fresh A"]


# ---------------------------------------------------------------------------
# Quiver (optional)
# ---------------------------------------------------------------------------
def test_quiver_without_a_key_is_an_empty_list_not_a_call():
    def http_get(*args, **kwargs):
        raise AssertionError("no key means no request")

    assert datafeeds.fetch_quiver_congress("", http_get=http_get) == []
    assert datafeeds.fetch_quiver_insiders("", http_get=http_get) == []


def test_quiver_maps_fields_and_respects_the_limit():
    rows = [
        {"Representative": "Rep A", "Ticker": "MSFT", "Transaction": "Purchase",
         "Range": "$1K-$15K", "TransactionDate": "2026-08-01"}
    ] * 40

    congress = datafeeds.fetch_quiver_congress("key", http_get=lambda *a, **k: FakeResponse(payload=rows))
    assert len(congress) == datafeeds.QUIVER_CONGRESS_LIMIT
    assert congress[0] == {
        "politician": "Rep A", "ticker": "MSFT", "transaction": "Purchase",
        "amount_range": "$1K-$15K", "date": "2026-08-01",
    }


def test_quiver_fails_soft_on_http_error_and_on_a_junk_payload():
    def failing(*args, **kwargs):
        return FakeResponse(status=503)

    assert datafeeds.fetch_quiver_congress("key", http_get=failing) == []
    assert datafeeds.fetch_quiver_insiders("key", http_get=lambda *a, **k: FakeResponse(payload={"error": "nope"})) == []


# ---------------------------------------------------------------------------
# yfinance - best-effort, and empty IS success
# ---------------------------------------------------------------------------
def test_fundamentals_map_only_the_three_yahoo_columns():
    info = {"trailingPE": 27.75, "trailingEps": 17.97, "marketCap": 3703008133120,
            "fiftyTwoWeekHigh": 999.0}

    out = datafeeds.fetch_fundamentals(["MSFT"], info_getter=lambda t: info)

    assert out == {"MSFT": {"pe_ratio": 27.75, "eps": 17.97, "market_cap": 3703008133120.0}}
    # Price-derived columns come from Alpaca bars, never from Yahoo - so a
    # 52-week high offered by yfinance is deliberately ignored here.
    assert "fiftyTwoWeekHigh" not in out["MSFT"]


def test_fundamentals_rate_limited_ticker_is_empty_not_an_error(caplog):
    def rate_limited(ticker):
        raise RuntimeError("429 Too Many Requests")

    with caplog.at_level("WARNING"):
        out = datafeeds.fetch_fundamentals(["MSFT", "NVDA"], info_getter=rate_limited)

    assert out == {"MSFT": {}, "NVDA": {}}
    assert "[warn]" in caplog.text


def test_fundamentals_drop_nan_and_unparseable_values():
    out = datafeeds.fetch_fundamentals(
        ["X"], info_getter=lambda t: {"trailingPE": float("nan"), "trailingEps": "n/a", "marketCap": None}
    )
    assert out == {"X": {"pe_ratio": None, "eps": None, "market_cap": None}}


def test_earnings_dates_accept_the_shapes_yfinance_returns():
    calendars = {
        "MSFT": {"Earnings Date": [datetime(2026, 10, 22, tzinfo=timezone.utc)]},
        "JPM": {"Earnings Date": "2026-10-14"},
        "F": {"Earnings Date": []},
        "GILD": {},
    }
    out = datafeeds.fetch_earnings_dates(list(calendars), calendar_getter=lambda t: calendars[t])
    assert out == {"MSFT": "2026-10-22", "JPM": "2026-10-14"}


def test_earnings_dates_empty_is_the_normal_case():
    def rate_limited(ticker):
        raise RuntimeError("429 Too Many Requests")

    assert datafeeds.fetch_earnings_dates(["MSFT"], calendar_getter=rate_limited) == {}


def test_timeout_session_forces_the_ceiling_yfinance_would_override(monkeypatch):
    """yfinance.data.YfData.get passes timeout=30 explicitly, so a setdefault
    would never bind. No retries, no sleeps anywhere in this path: this ceiling
    is the only bound there is."""
    import requests

    calls = []
    monkeypatch.setattr(
        requests.Session, "request", lambda self, *args, **kwargs: calls.append(kwargs)
    )

    session = datafeeds._TimeoutSession()
    session.request("GET", "https://example.test", timeout=30)   # yfinance's own value
    session.request("GET", "https://example.test")               # nothing passed
    session.request("GET", "https://example.test", timeout=2)    # already tighter

    assert [c["timeout"] for c in calls] == [
        datafeeds.YF_TIMEOUT_SECONDS, datafeeds.YF_TIMEOUT_SECONDS, 2
    ]


# ---------------------------------------------------------------------------
# Review regressions (code-review high, 2026-08-13)
# ---------------------------------------------------------------------------
def test_asset_checker_denies_an_inactive_asset():
    """REGRESSION: `"inactive".endswith("active")` is True, so an endswith
    check silently passed delisted assets through the status limb of rule 4."""
    class Inactive:
        tradable = True
        status = "inactive"
        asset_class = "us_equity"

    class Client:
        def get_asset(self, symbol):
            return Inactive()

    assert datafeeds.make_asset_checker(Client())("DEAD") is False


def test_asset_checker_reads_enum_valued_fields():
    """alpaca-py returns AssetStatus/AssetClass enums, whose str() is
    "AssetStatus.ACTIVE" - the value has to be read, not the repr."""
    import enum

    class Status(enum.Enum):
        ACTIVE = "active"

    class Klass(enum.Enum):
        US_EQUITY = "us_equity"

    class Asset:
        tradable = True
        status = Status.ACTIVE
        asset_class = Klass.US_EQUITY

    class Client:
        def get_asset(self, symbol):
            return Asset()

    assert datafeeds.make_asset_checker(Client())("MSFT") is True


def test_asset_checker_denies_a_non_equity_asset():
    class Crypto:
        tradable = True
        status = "active"
        asset_class = "crypto"

    class Client:
        def get_asset(self, symbol):
            return Crypto()

    assert datafeeds.make_asset_checker(Client())("BTCUSD") is False


def test_fundamentals_and_earnings_are_keyed_uppercase():
    """REGRESSION: the Analyst looks these up by uppercased ticker. Keying by
    the caller's raw string made a lower-case candidate render blank columns -
    indistinguishable from Yahoo rate-limiting, so invisible."""
    out = datafeeds.fetch_fundamentals(["msft"], info_getter=lambda t: {"trailingPE": 27.75})
    assert out["MSFT"]["pe_ratio"] == 27.75

    dates = datafeeds.fetch_earnings_dates(
        ["msft"], calendar_getter=lambda t: {"Earnings Date": "2026-10-22"}
    )
    assert dates == {"MSFT": "2026-10-22"}


def test_a_failing_lowercase_ticker_is_still_keyed_uppercase():
    def boom(ticker):
        raise RuntimeError("429")

    assert datafeeds.fetch_fundamentals(["nvda"], info_getter=boom) == {"NVDA": {}}


def test_timeout_clamp_handles_a_connect_read_tuple(monkeypatch):
    """REGRESSION: min((3, 30), 10) raises TypeError, which the caller's except
    would swallow into permanently empty fundamentals."""
    import requests

    calls = []
    monkeypatch.setattr(
        requests.Session, "request", lambda self, *args, **kwargs: calls.append(kwargs)
    )

    datafeeds._TimeoutSession().request("GET", "https://example.test", timeout=(3, 30))
    assert calls[0]["timeout"] == (3, datafeeds.YF_TIMEOUT_SECONDS)


# -- Nasdaq: primary source for fundamentals and earnings dates ---------------
class _NasdaqResp:
    def __init__(self, data: Any) -> None:
        self._data = data

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"data": self._data, "status": {"rCode": 200}}


def _nasdaq_fake(routes: dict) -> Any:
    calls: list = []

    def get(url: str, headers: dict, timeout: Any) -> _NasdaqResp:
        calls.append(url)
        assert "Mozilla" in headers["User-Agent"] and timeout
        for fragment, data in routes.items():
            if fragment in url:
                return _NasdaqResp(data)
        return _NasdaqResp(None)

    get.calls = calls  # type: ignore[attr-defined]
    return get


_MSFT_SUMMARY = {"summaryData": {"MarketCap": {"value": "3,622,126,392,738"},
                                 "PreviousClose": {"value": "$492.85"}}}


def _surprise(*eps: float) -> dict:
    return {"earningsSurpriseTable": {"rows": [{"eps": e} for e in eps]}}


def test_nasdaq_info_sums_four_quarters_and_derives_pe():
    from bot.datafeeds import nasdaq_info

    get = _nasdaq_fake({"/summary": _MSFT_SUMMARY,
                        "/earnings-surprise": _surprise(4.89, 4.74, 4.27, 4.14, 9.99)})
    info = nasdaq_info("msft", get=get)
    assert info == {"trailingPE": 27.32, "trailingEps": 18.04, "marketCap": 3622126392738.0}
    assert all("/MSFT/" in url for url in get.calls)


def test_nasdaq_info_blank_pe_for_negative_eps_and_short_history():
    from bot.datafeeds import nasdaq_info

    negative = nasdaq_info("GILD", get=_nasdaq_fake(
        {"/summary": _MSFT_SUMMARY, "/earnings-surprise": _surprise(2.55, -6.75, 2.03, 1.86)}))
    assert negative["trailingEps"] == -0.31 and negative["trailingPE"] is None

    short = nasdaq_info("NEW", get=_nasdaq_fake(
        {"/summary": _MSFT_SUMMARY, "/earnings-surprise": _surprise(1.0, 2.0)}))
    assert short["trailingEps"] is None and short["trailingPE"] is None
    assert short["marketCap"] == 3622126392738.0


def test_nasdaq_info_symbol_it_does_not_cover_is_all_blank():
    """ETFs come back HTTP 200 with data: null."""
    from bot.datafeeds import nasdaq_info

    assert nasdaq_info("SPY", get=_nasdaq_fake({})) == {
        "trailingPE": None, "trailingEps": None, "marketCap": None}


def test_nasdaq_calendar_parses_the_announced_date_or_returns_empty():
    from bot.datafeeds import nasdaq_calendar

    announced = {"reportText": "Salesforce is expected* to report earnings on  12/02/2026 "
                               "after market close."}
    assert nasdaq_calendar("CRM", get=_nasdaq_fake({"/earnings-date": announced})) == {
        "Earnings Date": ["2026-12-02"]}
    unknown = {"reportText": "Our vendor hasn't provided us with the upcoming date."}
    assert nasdaq_calendar("MSFT", get=_nasdaq_fake({"/earnings-date": unknown})) == {}


def test_default_info_getter_falls_back_to_yfinance_only_when_nasdaq_has_nothing(monkeypatch):
    import bot.datafeeds as feeds

    yahoo_calls: list = []
    monkeypatch.setattr(feeds, "_yfinance_info",
                        lambda t: yahoo_calls.append(t) or {"trailingPE": 25.0})

    monkeypatch.setattr(feeds, "nasdaq_info",
                        lambda t: {"trailingPE": None, "trailingEps": None, "marketCap": 1.0})
    assert feeds._default_info_getter("MSFT") == {
        "trailingPE": None, "trailingEps": None, "marketCap": 1.0}
    assert yahoo_calls == []

    monkeypatch.setattr(feeds, "nasdaq_info",
                        lambda t: {"trailingPE": None, "trailingEps": None, "marketCap": None})
    assert feeds._default_info_getter("SPY") == {"trailingPE": 25.0}

    def unreachable(t: str) -> dict:
        raise ConnectionError("down")

    monkeypatch.setattr(feeds, "nasdaq_info", unreachable)
    assert feeds._default_info_getter("XLE") == {"trailingPE": 25.0}
    assert yahoo_calls == ["SPY", "XLE"]


def test_default_calendar_getter_does_not_fall_back_on_no_date(monkeypatch):
    import sys

    import bot.datafeeds as feeds

    monkeypatch.setitem(sys.modules, "yfinance", None)  # any import would fail loudly
    monkeypatch.setattr(feeds, "nasdaq_calendar", lambda t: {})
    assert feeds._default_calendar_getter("MSFT") == {}


def test_broad_checker_etf_by_name_sp500_by_list_unknown_is_none() -> None:
    from bot.datafeeds import make_broad_checker

    names = {"SCHD": "Schwab US Dividend Equity ETF", "TINY": "Tiny Corp Common Stock", "AAPL": "Apple Inc."}
    broad = make_broad_checker(lambda t: names.get(t), sp500=frozenset({"AAPL"}))
    assert broad("SCHD") is True
    assert broad("AAPL") is True
    assert broad("TINY") is False
    assert broad("NONAME") is None


def test_committed_sp500_list_is_plausible() -> None:
    from bot.datafeeds import load_sp500

    tickers = load_sp500()
    assert 490 <= len(tickers) <= 510
    assert {"AAPL", "MSFT", "JNJ"} <= tickers


def test_broad_checker_rejects_trusts_and_closed_end_funds() -> None:
    """Review I3: 'trust' and 'fund' in a name are not 'an ETF'."""
    from bot.datafeeds import make_broad_checker

    names = {"PBT": "Permian Basin Royalty Trust", "XRT1": "Small Realty Trust Inc", "CEF1": "Acme Closed-End Fund",
             "SPYX": "SPDR S&P 500 ETF Trust"}
    broad = make_broad_checker(lambda t: names.get(t), sp500=frozenset())
    assert broad("PBT") is False and broad("XRT1") is False and broad("CEF1") is False
    assert broad("SPYX") is True
