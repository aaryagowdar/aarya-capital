"""Every external data feed this bot reads, in one place.

CLAUDE.md invariant 4: **every external feed fails soft.** Each fetcher here
returns `{}` / `[]` on error, logs a `[warn]`, and never raises, never retries
and never sleeps. A dead feed degrades the briefing; it must never abort a
session or stall the pipeline.

Two deliberate exceptions to "returns empty", both documented at their call
site:

- `fetch_portfolio_state` **does** propagate. The broker account is not a
  "feed" - a session with no idea what it holds cannot size an order, and
  pretending the book is empty would be far more dangerous than stopping.
  (This is the same line `tests/fixtures/all_feeds_dead/` draws: it keeps
  account/positions/clock real on purpose.)
- `make_asset_checker` denies on error rather than approving. It backs
  Compliance rule 4, and a rule gate that fails open on an API hiccup is the
  one direction of this mistake that places trades.

**Fundamentals and earnings dates are best-effort and empty is success, not
an error.** They come from api.nasdaq.com first and yfinance second: Yahoo
rate-limits datacenter IPs and, since 2026-11, the laptop too, so it returns
nothing on many sessions. Every consumer must render blank columns rather than raise. It is
also the one feed with a wall-clock risk, so it is bounded at
`YF_TIMEOUT_SECONDS` per HTTP request and must be fetched *before* the LLM
pipeline starts - never between agent calls, where a slow response would blow
the 5-minute prompt-cache TTL (PLAN.md section 3).
"""

from __future__ import annotations

import logging
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Iterable, Sequence

import requests

logger = logging.getLogger(__name__)

# Same terms/symbols v2 ran on, so the recorded fixtures match what this module
# actually requests (tools/record_fixtures.py captures against these lists).
NEWS_SEARCH_TERMS: tuple[str, ...] = (
    "stock market today", "Federal Reserve interest rates", "earnings report",
    "FDA approval", "SEC investigation", "merger acquisition",
    "semiconductor AI chips", "oil prices energy",
)
MARKET_SNAPSHOT_SYMBOLS: tuple[str, ...] = (
    "SPY", "QQQ", "IWM", "VIXY", "XLE", "XLF", "XLK", "XLV",
)

NEWS_HEADLINES_PER_TERM = 6
ALPACA_NEWS_LIMIT = 25
NEWS_WINDOW_HOURS = 24
QUIVER_CONGRESS_LIMIT = 25
QUIVER_INSIDERS_LIMIT = 20

# ~200 calendar days of daily bars, which is ~139 trading days - enough for a
# 20-day momentum/volatility window with room to spare, and short enough that
# the response stays small. The "52-week" high/low is therefore computed over
# whatever window is actually available; the Analyst reports how many bars it
# used rather than implying a full year it does not have.
BARS_LOOKBACK_DAYS = 200

HTTP_TIMEOUT_SECONDS = 30
YF_TIMEOUT_SECONDS = 10


# ---------------------------------------------------------------------------
# Broker state (Alpaca) - the one feed allowed to raise
# ---------------------------------------------------------------------------
def fetch_portfolio_state(trading_client: Any) -> dict[str, Any]:
    """Cash, portfolio value and holdings with live P/L.

    Deliberately NOT fail-soft: see the module docstring. If Alpaca cannot
    tell us what we own, the session has nothing to reason about.
    """
    account = trading_client.get_account()
    positions = trading_client.get_all_positions()

    holdings = []
    for p in positions:
        qty = float(p.qty)
        holdings.append({
            "ticker": p.symbol,
            "quantity": qty,
            # qty_available excludes shares already committed to a resting
            # order. Compliance sizes SELLs against this, not against qty.
            "quantity_available": float(getattr(p, "qty_available", None) or qty),
            "current_value": round(float(p.market_value), 2),
            "current_price": round(float(p.current_price), 2),
            "avg_entry_price": round(float(p.avg_entry_price), 2),
            "unrealized_pl": round(float(p.unrealized_pl), 2),
            "unrealized_pl_pct": round(float(p.unrealized_plpc) * 100, 2),
            "day_pct": round(float(getattr(p, "change_today", 0.0) or 0.0) * 100, 2),
        })

    return {
        "cash": round(float(account.cash), 2),
        "portfolio_value": round(float(account.portfolio_value), 2),
        "holdings": holdings,
    }


def fetch_portfolio_history(
    trading_client: Any, *, period: str = "1M", timeframe: str = "1D"
) -> list[float | None]:
    """The account's equity curve, oldest first. `[]` on any failure.

    This is the series `bot.agents.risk.drawdown_stats` needs; without it the
    Risk Manager judges every session with `available: False` and no drawdown
    number at all. Fail-soft like every other feed here - an unavailable
    history means drawdown is reported as *unknown*, which is the honest
    reading, and never as zero.

    Alpaca returns `null` for a period it has no data for, and those **holes
    are preserved as None rather than compacted away**. Dropping them would
    silently make two non-adjacent points look consecutive, and a consumer
    asking "what did the book do today" would get a three-day move labelled
    as one day's. `drawdown_stats` skips non-numbers already, so the holes
    cost it nothing.
    """
    try:
        from alpaca.trading.requests import GetPortfolioHistoryRequest

        history = trading_client.get_portfolio_history(
            GetPortfolioHistoryRequest(period=period, timeframe=timeframe)
        )
    except Exception as exc:
        logger.warning("[warn] portfolio history fetch failed: %s", exc)
        return []

    out: list[float | None] = []
    for value in getattr(history, "equity", None) or []:
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = None
        out.append(number if number and number > 0 else None)
    return out


def fetch_bars(
    data_client: Any,
    symbols: Sequence[str],
    *,
    days: int = BARS_LOOKBACK_DAYS,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> dict[str, list[dict[str, Any]]]:
    """Daily bars per symbol, oldest first. `{}` on any failure.

    Every price-derived statistic in this system comes from here, not from
    yfinance (PLAN.md section 1.2): Alpaca bars are keyed, reliable and already
    a dependency, while Yahoo is best-effort at best.
    """
    if not symbols:
        return {}
    try:
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame

        response = data_client.get_stock_bars(StockBarsRequest(
            symbol_or_symbols=list(symbols),
            timeframe=TimeFrame.Day,
            start=now() - timedelta(days=days),
        ))
    except Exception as exc:
        logger.warning("[warn] bars fetch failed for %s: %s", ",".join(symbols), exc)
        return {}

    return _normalize_barset(response)


def _normalize_barset(response: Any) -> dict[str, list[dict[str, Any]]]:
    """alpaca-py returns a BarSet whose `.data` maps symbol -> [Bar]. The
    fixtures replay the same shape through tests/fakes, so both paths land
    here and produce plain dicts of floats."""
    data = getattr(response, "data", None)
    if data is None:
        return {}

    symbols = data.keys() if hasattr(data, "keys") else getattr(data, "_data", {}).keys()
    out: dict[str, list[dict[str, Any]]] = {}
    for symbol in symbols:
        bars = data[symbol] if not hasattr(data, "get") else data.get(symbol)
        rows = []
        for bar in bars or []:
            try:
                rows.append({
                    "timestamp": getattr(bar, "timestamp", None),
                    "open": float(bar.open),
                    "high": float(bar.high),
                    "low": float(bar.low),
                    "close": float(bar.close),
                    "volume": float(bar.volume),
                })
            except Exception as exc:  # one malformed bar must not lose the series
                logger.warning("[warn] skipping malformed bar for %s: %s", symbol, exc)
        if rows:
            out[str(symbol)] = rows
    return out


def fetch_latest_prices(data_client: Any, symbols: Sequence[str]) -> dict[str, float]:
    """Latest trade price per symbol. `{}` on failure, and symbols the API
    does not return are simply absent - an absent price is how Compliance
    rule 4 learns a ticker is not real."""
    if not symbols:
        return {}
    try:
        from alpaca.data.requests import StockLatestTradeRequest

        trades = data_client.get_stock_latest_trade(
            StockLatestTradeRequest(symbol_or_symbols=sorted(set(symbols)))
        )
    except Exception as exc:
        logger.warning("[warn] latest-price fetch failed: %s", exc)
        return {}

    prices: dict[str, float] = {}
    items = trades.items() if hasattr(trades, "items") else []
    for symbol, trade in items:
        try:
            price = float(trade.price)
        except Exception:
            continue
        if price > 0:
            prices[str(symbol)] = price
    return prices


def make_price_lookup(
    prices: dict[str, float], data_client: Any = None
) -> Callable[[str], float | None]:
    """A `ticker -> price | None` callable over an already-fetched batch.

    Compliance needs a price for tickers the Analyst never saw (a fresh
    candidate the CIO named). Passing `data_client` lets those fall back to a
    single-symbol fetch, memoized so a repeated ticker in one session is one
    call. Without it, unknown tickers simply return None, which Compliance
    reads as rule 4.
    """
    cache = dict(prices)
    missed: set[str] = set()

    def lookup(ticker: str) -> float | None:
        key = ticker.upper().strip()
        if key in cache:
            return cache[key]
        if data_client is None or key in missed:
            return None
        fetched = fetch_latest_prices(data_client, [key])
        if key in fetched:
            cache[key] = fetched[key]
            return cache[key]
        missed.add(key)
        return None

    return lookup


def make_asset_namer(trading_client: Any) -> Callable[[str], str | None]:
    """`ticker -> asset name`, or None when it cannot be read. Backs
    Compliance rule 7 (no leveraged/inverse buys), which treats None as a
    denial - so, like the asset checker, this never guesses."""
    cache: dict[str, str | None] = {}

    def name_of(ticker: str) -> str | None:
        key = ticker.upper().strip()
        if key not in cache:
            try:
                cache[key] = str(getattr(trading_client.get_asset(key), "name", "") or "") or None
            except Exception as exc:
                logger.warning("[warn] asset name unavailable for %s: %s", key, exc)
                cache[key] = None
        return cache[key]

    return name_of


SP500_FILE = Path(__file__).resolve().parent / "reference" / "sp500.txt"
# "ETF" only: a royalty trust, a REIT or a closed-end fund is not broad (review I3).
_ETF_NAME = re.compile(r"(?i)\betfs?\b")


def load_sp500(path: Path = SP500_FILE) -> frozenset[str]:
    """The committed S&P 500 list (tools/fetch_sp500.py). Empty on error,
    which makes rule 8's broadness check deny - a gate never guesses."""
    try:
        return frozenset(t.strip().upper() for t in path.read_text(encoding="utf-8").split() if t.strip())
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] S&P 500 list unreadable: %s", exc)
        return frozenset()


def make_broad_checker(
    asset_namer: Callable[[str], str | None], *, sp500: frozenset[str] | None = None
) -> Callable[[str], bool | None]:
    """`ticker -> is a broad name` for Compliance rule 8 while the brake is on:
    True for an S&P 500 member or an ETF ("ETF" in its name), False
    for anything else, None when the name can't be read (rule 8 denies)."""
    members = load_sp500() if sp500 is None else sp500

    def is_broad(ticker: str) -> bool | None:
        key = ticker.upper().strip()
        if key in members:
            return True
        name = asset_namer(key)
        if name is None:
            return None
        return bool(_ETF_NAME.search(name))

    return is_broad


def make_asset_checker(trading_client: Any) -> Callable[[str], bool]:
    """A `ticker -> is a tradable US equity` callable backing Compliance rule 4.

    Denies on any error. That is the opposite of this module's usual fail-soft
    rule and it is intentional: everything else here feeds a *briefing*, but
    this feeds a *gate*. An unknown answer from the assets endpoint must never
    read as "yes, trade it".
    """
    cache: dict[str, bool] = {}

    def is_tradable(ticker: str) -> bool:
        key = ticker.upper().strip()
        if key in cache:
            return cache[key]
        try:
            asset = trading_client.get_asset(key)
            # `.value` first, then an exact match. `endswith("active")` looks
            # equivalent and is not: "inactive" ends with "active", so a
            # delisted asset would clear the status limb of a gate that must
            # never fail open.
            status = getattr(asset, "status", "")
            status = str(getattr(status, "value", status)).lower()
            asset_class = getattr(asset, "asset_class", "")
            asset_class = str(getattr(asset_class, "value", asset_class)).lower()
            ok = (
                bool(getattr(asset, "tradable", False))
                and status == "active"
                and asset_class == "us_equity"
            )
        except Exception as exc:
            logger.warning("[warn] asset check failed for %s, denying: %s", key, exc)
            ok = False
        cache[key] = ok
        return ok

    return is_tradable


# ---------------------------------------------------------------------------
# News (Alpaca wire + Google RSS)
# ---------------------------------------------------------------------------
def fetch_alpaca_news(
    news_client: Any,
    symbols: Sequence[str] = (),
    *,
    limit: int = ALPACA_NEWS_LIMIT,
    hours: int = NEWS_WINDOW_HOURS,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> list[dict[str, Any]]:
    """Benzinga wire via Alpaca, general market plus our holdings. `[]` on error."""
    try:
        from alpaca.data.requests import NewsRequest

        response = news_client.get_news(NewsRequest(
            start=now() - timedelta(hours=hours),
            limit=limit,
            symbols=",".join(symbols) or None,
        ))
    except Exception as exc:
        logger.warning("[warn] Alpaca news fetch failed: %s", exc)
        return []

    data = getattr(response, "data", None)
    items = (data.get("news", []) if data is not None else []) or []

    headlines = []
    for item in items:
        try:
            created = getattr(item, "created_at", None)
            headlines.append({
                "headline": item.headline,
                "symbols": list(getattr(item, "symbols", []) or [])[:5],
                "source": getattr(item, "source", ""),
                # created_at is a real datetime on the SDK models and, thanks to
                # tests/fakes/_util.py, on the replayed fixtures too - see the
                # LESSONS entry on model_dump losing its types.
                "time": created.strftime("%Y-%m-%d %H:%M UTC") if created else "",
            })
        except Exception as exc:
            logger.warning("[warn] skipping malformed news item: %s", exc)
    return headlines


def fetch_google_rss(
    terms: Sequence[str] = NEWS_SEARCH_TERMS,
    *,
    http_get: Callable[..., Any] = requests.get,
    per_term: int = NEWS_HEADLINES_PER_TERM,
    hours: int = NEWS_WINDOW_HOURS,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> dict[str, list[str]]:
    """Broad-topic headlines from Google News RSS, `{term: [headline]}`.

    A term whose fetch or parse fails gets an empty list; the other seven still
    come back. Parsed with ElementTree rather than feedparser, and the root tag
    is asserted to be `rss`: a saved 503 HTML error page is *perfectly
    well-formed XML*, so "it parsed" is not "it's a feed" (docs/LESSONS.md).
    """
    cutoff = now() - timedelta(hours=hours)
    out: dict[str, list[str]] = {}

    for term in terms:
        url = (
            "https://news.google.com/rss/search?"
            f"q={requests.utils.quote(term)}&hl=en-US&gl=US&ceid=US:en"
        )
        try:
            response = http_get(url, timeout=HTTP_TIMEOUT_SECONDS)
            response.raise_for_status()
            out[term] = parse_rss(response.text, cutoff=cutoff, limit=per_term)
        except Exception as exc:
            logger.warning("[warn] RSS fetch failed for %r: %s", term, exc)
            out[term] = []
    return out


def parse_rss(xml_text: str, *, cutoff: datetime | None = None, limit: int = NEWS_HEADLINES_PER_TERM) -> list[str]:
    """Headlines out of one RSS document. `[]` for anything that is not an
    actual feed - malformed XML *and* a well-formed error page."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        logger.warning("[warn] RSS document did not parse: %s", exc)
        return []

    if root.tag != "rss":
        logger.warning("[warn] RSS document root is <%s>, not <rss>", root.tag)
        return []

    headlines: list[str] = []
    for item in root.iterfind("./channel/item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        published = _parse_rfc822(item.findtext("pubDate"))
        if cutoff is not None and published is not None and published < cutoff:
            continue
        headlines.append(title)
        if len(headlines) >= limit:
            break
    return headlines


def _parse_rfc822(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:  # UTC everywhere; never a naive datetime
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


# ---------------------------------------------------------------------------
# Quiver Quantitative (optional - no key is a legitimate empty, not an error)
# ---------------------------------------------------------------------------
def fetch_quiver_congress(
    api_key: str, *, http_get: Callable[..., Any] = requests.get
) -> list[dict[str, Any]]:
    rows = _quiver(api_key, "congresstrading", QUIVER_CONGRESS_LIMIT, http_get)
    return [
        {
            "politician": r.get("Representative", "Unknown"),
            "ticker": r.get("Ticker", ""),
            "transaction": r.get("Transaction", ""),
            "amount_range": r.get("Range", ""),
            "date": r.get("TransactionDate", ""),
        }
        for r in rows
    ]


def fetch_quiver_insiders(
    api_key: str, *, http_get: Callable[..., Any] = requests.get
) -> list[dict[str, Any]]:
    rows = _quiver(api_key, "insiders", QUIVER_INSIDERS_LIMIT, http_get)
    return [
        {
            "ticker": r.get("Ticker", ""),
            "name": r.get("Name", ""),
            "transaction": r.get("TransactionCode", ""),
            "shares": r.get("Shares", ""),
            "date": r.get("Date", ""),
        }
        for r in rows
    ]


def _quiver(
    api_key: str, endpoint: str, limit: int, http_get: Callable[..., Any]
) -> list[dict[str, Any]]:
    if not api_key:
        # Not a failure: Quiver is optional and the recorded fixtures capture
        # exactly this state as a real `[]`.
        return []
    try:
        response = http_get(
            f"https://api.quiverquant.com/beta/live/{endpoint}",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        rows = response.json()
    except Exception as exc:
        logger.warning("[warn] Quiver %s fetch failed: %s", endpoint, exc)
        return []
    if not isinstance(rows, list):
        logger.warning("[warn] Quiver %s returned %s, not a list", endpoint, type(rows).__name__)
        return []
    return [r for r in rows[:limit] if isinstance(r, dict)]


# ---------------------------------------------------------------------------
# yfinance (best-effort - empty IS success)
# ---------------------------------------------------------------------------
class _TimeoutSession(requests.Session):
    """Forces a ceiling on every request yfinance makes.

    `yfinance.data.YfData.get` passes `timeout=30` explicitly, so this has to
    overwrite the value rather than `setdefault` it. There are no retries and
    no sleeps anywhere in this path by design.
    """

    def request(self, *args: Any, **kwargs: Any) -> Any:
        kwargs["timeout"] = _clamp_timeout(kwargs.get("timeout"))
        return super().request(*args, **kwargs)


def _clamp_timeout(existing: Any) -> Any:
    """requests also accepts `timeout=(connect, read)`, which `min()` would
    raise on. yfinance passes a scalar today, but a silent TypeError here
    would surface only as permanently empty fundamentals."""
    if existing is None:
        return YF_TIMEOUT_SECONDS
    if isinstance(existing, tuple):
        return tuple(min(v, YF_TIMEOUT_SECONDS) for v in existing)
    return min(existing, YF_TIMEOUT_SECONDS)


# ---------------------------------------------------------------------------
# Nasdaq (primary for fundamentals and earnings dates since 2026-11-30)
# ---------------------------------------------------------------------------
# Yahoo rate-limits the laptop as well as datacenter runners: every yfinance
# call of the 2026-11-30 open session returned 429, with or without yfinance's
# own curl_cffi session. api.nasdaq.com is keyless and answered the same
# requests at the same time. It wants a browser User-Agent, carries no personal
# data, and returns HTTP 200 with `data: null` for symbols it does not cover
# (every ETF) - that is "no data", not an error.
NASDAQ_API = "https://api.nasdaq.com/api"
NASDAQ_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
    ),
    "Accept": "application/json",
}
_NASDAQ_DATE = re.compile(r"(\d{2}/\d{2}/\d{4})")


def _nasdaq_get(path: str, *, get: Callable[..., Any] | None = None) -> dict[str, Any]:
    """`data` from one Nasdaq endpoint, `{}` when Nasdaq has none. Raises on
    transport/HTTP errors so the caller can tell "no data" from "unreachable"."""
    response = (get or requests.get)(
        f"{NASDAQ_API}/{path}", headers=NASDAQ_HEADERS, timeout=YF_TIMEOUT_SECONDS
    )
    response.raise_for_status()
    payload = response.json() or {}
    data = payload.get("data") if isinstance(payload, dict) else None
    return data if isinstance(data, dict) else {}


def _money(value: Any) -> float | None:
    if value is None:
        return None
    return _as_float(str(value).replace("$", "").replace(",", "").strip() or None)


def nasdaq_info(ticker: str, *, get: Callable[..., Any] | None = None) -> dict[str, Any]:
    """PE / EPS / market cap in yfinance's `.info` key names, so
    `fetch_fundamentals` reads both sources the same way.

    EPS is the sum of the last four reported quarters (Zacks, i.e. adjusted,
    where Yahoo's trailingEps is GAAP). PE is previous close / that EPS, and is
    left blank for a non-positive EPS rather than reported as negative.
    """
    symbol = requests.utils.quote(str(ticker).upper().strip(), safe="")
    summary = (_nasdaq_get(f"quote/{symbol}/summary?assetclass=stocks", get=get)
               .get("summaryData") or {})
    market_cap = _money((summary.get("MarketCap") or {}).get("value"))
    previous_close = _money((summary.get("PreviousClose") or {}).get("value"))

    eps: float | None = None
    try:
        rows = ((_nasdaq_get(f"company/{symbol}/earnings-surprise", get=get)
                 .get("earningsSurpriseTable") or {}).get("rows") or [])[:4]
        quarters = [_as_float(row.get("eps")) for row in rows if isinstance(row, dict)]
        if len(quarters) == 4 and all(q is not None for q in quarters):
            eps = round(sum(quarters), 4)  # type: ignore[arg-type]
    except Exception as exc:
        logger.warning("[warn] nasdaq EPS failed for %s: %s", ticker, exc)

    pe = round(previous_close / eps, 2) if previous_close and eps and eps > 0 else None
    return {"trailingPE": pe, "trailingEps": eps, "marketCap": market_cap}


def nasdaq_calendar(ticker: str, *, get: Callable[..., Any] | None = None) -> dict[str, Any]:
    """`{"Earnings Date": ["YYYY-MM-DD"]}` like yfinance's `.calendar`, or `{}`
    when no date is announced yet (Nasdaq says so in prose)."""
    symbol = requests.utils.quote(str(ticker).upper().strip(), safe="")
    text = str(_nasdaq_get(f"analyst/{symbol}/earnings-date", get=get).get("reportText") or "")
    match = _NASDAQ_DATE.search(text)
    if not match:
        return {}
    date = datetime.strptime(match.group(1), "%m/%d/%Y").date().isoformat()
    return {"Earnings Date": [date]}


def _yfinance_info(ticker: str) -> dict[str, Any]:
    import yfinance as yf

    return yf.Ticker(ticker, session=_TimeoutSession()).info or {}


def _default_info_getter(ticker: str) -> dict[str, Any]:
    """Nasdaq first. yfinance only when Nasdaq has nothing at all for the
    ticker (an ETF, or Nasdaq unreachable) - one fallback, never a retry."""
    try:
        info = nasdaq_info(ticker)
    except Exception as exc:
        logger.warning("[warn] nasdaq fundamentals failed for %s: %s", ticker, exc)
        info = {}
    if any(value is not None for value in info.values()):
        return info
    return _yfinance_info(ticker)


def fetch_fundamentals(
    tickers: Iterable[str],
    *,
    info_getter: Callable[[str], dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """PE / EPS / market cap per ticker, best-effort.

    **Only these three columns come from yfinance.** Everything price-derived
    (52-week high/low, % off high, average volume, momentum) comes from Alpaca
    bars via `fetch_bars`, because those have to be right. A ticker Yahoo
    refuses gets `{}` and the Analyst renders blanks - that is a normal
    session on an Actions runner, not an error.
    """
    getter = info_getter or _default_info_getter
    out: dict[str, dict[str, Any]] = {}

    for ticker in tickers:
        # Keyed uppercase because that is how the Analyst looks them up. A
        # lower-case candidate ticker arriving from the Researcher would
        # otherwise render blank columns - indistinguishable from Yahoo
        # rate-limiting, and therefore invisible.
        key = str(ticker).upper().strip()
        try:
            info = getter(ticker) or {}
            out[key] = {
                "pe_ratio": _as_float(info.get("trailingPE")),
                "eps": _as_float(info.get("trailingEps")),
                "market_cap": _as_float(info.get("marketCap")),
            }
        except Exception as exc:
            logger.warning("[warn] fundamentals failed for %s: %s", ticker, exc)
            out[key] = {}
    return out


def fetch_earnings_dates(
    tickers: Iterable[str],
    *,
    calendar_getter: Callable[[str], Any] | None = None,
) -> dict[str, str]:
    """Next earnings date per ticker as `YYYY-MM-DD`, best-effort.

    Feeds the Researcher's `upcoming_events` and the dashboard calendar strip.
    An empty dict is the documented normal case (schemas/dashboard.json says
    the events strip renders empty, never an error).
    """
    getter = calendar_getter or _default_calendar_getter
    out: dict[str, str] = {}

    for ticker in tickers:
        try:
            calendar = getter(ticker) or {}
            dates = calendar.get("Earnings Date") if hasattr(calendar, "get") else None
            date = _first_date(dates)
            if date:
                out[str(ticker).upper().strip()] = date
        except Exception as exc:
            logger.warning("[warn] earnings date failed for %s: %s", ticker, exc)
    return out


def _default_calendar_getter(ticker: str) -> Any:
    """Nasdaq first; yfinance only if Nasdaq could not be reached. "No date
    announced yet" from Nasdaq is an answer, so it does not fall through."""
    try:
        return nasdaq_calendar(ticker)
    except Exception as exc:
        logger.warning("[warn] nasdaq earnings date failed for %s: %s", ticker, exc)
    import yfinance as yf

    return yf.Ticker(ticker, session=_TimeoutSession()).calendar


def _first_date(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()[:10]
    text = str(value)[:10]
    return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else None


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # drop NaN
