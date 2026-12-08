"""Human-run tool. Captures one real market-hours session's worth of Alpaca
(and best-effort Quiver/yfinance/Google-RSS) API responses into
tests/fixtures/session_<date>_open/, so every later phase can be verified
offline against real response shapes instead of hand-typed guesses.

Usage (weekday, 09:30-16:00 ET, real ALPACA_API_KEY/ALPACA_SECRET_KEY set):

    python -m tools.record_fixtures
    python -m tools.record_fixtures --confirm-orders   # also captures
                                                         # order_pending.json /
                                                         # order_filled.json by
                                                         # placing two tiny
                                                         # PAPER orders

Never touches paper=False - see bot/clients.py and CLAUDE.md safety envelope.
"""

import argparse
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from alpaca.data.requests import (
    NewsRequest,
    StockBarsRequest,
    StockLatestTradeRequest,
)
from alpaca.data.timeframe import TimeFrame
from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.trading.requests import (
    GetPortfolioHistoryRequest,
    LimitOrderRequest,
    MarketOrderRequest,
)

from bot.clients import get_data_client, get_news_client, get_trading_client
from bot.config import load_config

# Same terms/symbols v2 uses in main.py, so the captured shapes match what
# datafeeds.py will actually request in later phases.
NEWS_SEARCH_TERMS = [
    "stock market today", "Federal Reserve interest rates", "earnings report",
    "FDA approval", "SEC investigation", "merger acquisition",
    "semiconductor AI chips", "oil prices energy",
]
MARKET_SNAPSHOT_SYMBOLS = ["SPY", "QQQ", "IWM", "VIXY", "XLE", "XLF", "XLK", "XLV"]

ORDER_POLL_ATTEMPTS = 10
ORDER_POLL_SLEEP_SECONDS = 3


def _slug(term: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", term.lower()).strip("_")


def _dump(obj):
    """Recursively convert alpaca-py pydantic models (and plain containers)
    into JSON-safe structures. model_dump(mode="json") already stringifies
    Decimal/datetime/UUID, so this only needs to walk containers."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if isinstance(obj, dict):
        return {k: _dump(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_dump(v) for v in obj]
    return obj


def _write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(_dump(obj), indent=2, sort_keys=True), encoding="utf-8")
    print(f"  [ok] {path.name}")


def _write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    print(f"  [ok] {path.name}")


def record(out_root: Path, confirm_orders: bool, order_ticker: str) -> None:
    config = load_config()
    if not config.alpaca_api_key or not config.alpaca_secret_key:
        raise SystemExit(
            "[fatal] ALPACA_API_KEY / ALPACA_SECRET_KEY must be set in the "
            "environment - this tool captures real API responses."
        )

    trading = get_trading_client(config)
    data = get_data_client(config)
    news = get_news_client(config)

    print("Checking market clock...")
    clock = trading.get_clock()
    if not clock.is_open:
        raise SystemExit(
            "[fatal] Market is closed. This tool must run during weekday "
            "09:30-16:00 ET so the captured session is non-degenerate. "
            f"next_open={clock.next_open}"
        )

    date_str = clock.timestamp.date().isoformat()
    out_dir = out_root / f"session_{date_str}_open"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Recording into {out_dir}\n")

    _write_json(out_dir / "clock_open.json", clock)

    print("Account + positions...")
    account = trading.get_account()
    _write_json(out_dir / "account.json", account)

    positions = trading.get_all_positions()
    _write_json(out_dir / "positions.json", positions)
    holdings = [p.symbol for p in positions]

    print("Bars...")
    bars_spy = data.get_stock_bars(StockBarsRequest(
        symbol_or_symbols="SPY",
        timeframe=TimeFrame.Day,
        start=datetime.now(timezone.utc) - timedelta(days=200),
    ))
    _write_json(out_dir / "bars_spy_120d.json", bars_spy)

    if holdings:
        bars_holdings = data.get_stock_bars(StockBarsRequest(
            symbol_or_symbols=holdings,
            timeframe=TimeFrame.Day,
            start=datetime.now(timezone.utc) - timedelta(days=200),
        ))
        _write_json(out_dir / "bars_holdings.json", bars_holdings)
    else:
        print("  [info] no holdings - bars_holdings.json is genuinely {}")
        _write_json(out_dir / "bars_holdings.json", {})

    print("Latest trades...")
    snapshot_symbols = sorted(set(MARKET_SNAPSHOT_SYMBOLS) | set(holdings))
    latest_trades = data.get_stock_latest_trade(
        StockLatestTradeRequest(symbol_or_symbols=snapshot_symbols)
    )
    _write_json(out_dir / "latest_trades.json", latest_trades)

    print("Alpaca news...")
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    alpaca_news = news.get_news(NewsRequest(
        start=since, limit=25, symbols=",".join(holdings) or None,
    ))
    _write_json(out_dir / "alpaca_news.json", alpaca_news)

    print("Google News RSS (raw XML)...")
    for term in NEWS_SEARCH_TERMS:
        url = (
            "https://news.google.com/rss/search?"
            f"q={requests.utils.quote(term)}&hl=en-US&gl=US&ceid=US:en"
        )
        try:
            resp = requests.get(url, timeout=30)
            resp.raise_for_status()
            _write_text(out_dir / f"google_rss_{_slug(term)}.xml", resp.text)
        except Exception as e:
            print(f"  [warn] RSS fetch failed for '{term}': {e}")

    print("Quiver Quantitative (optional)...")
    if config.quiver_api_key:
        for name, endpoint in (
            ("quiver_congress.json", "congresstrading"),
            ("quiver_insiders.json", "insiders"),
        ):
            try:
                resp = requests.get(
                    f"https://api.quiverquant.com/beta/live/{endpoint}",
                    headers={"Authorization": f"Bearer {config.quiver_api_key}"},
                    timeout=30,
                )
                resp.raise_for_status()
                _write_json(out_dir / name, resp.json())
            except Exception as e:
                print(f"  [warn] Quiver {endpoint} fetch failed: {e}")
                _write_json(out_dir / name, [])
    else:
        print("  [info] no QUIVER_API_KEY - this is the real fail-soft state")
        _write_json(out_dir / "quiver_congress.json", [])
        _write_json(out_dir / "quiver_insiders.json", [])

    print("yfinance fundamentals (best-effort)...")
    fundamentals = {}
    fundamentals_tickers = holdings or ["SPY"]
    try:
        import yfinance as yf
        for ticker in fundamentals_tickers:
            try:
                info = yf.Ticker(ticker).info
                fundamentals[ticker] = {
                    "pe_ratio": info.get("trailingPE"),
                    "eps": info.get("trailingEps"),
                    "market_cap": info.get("marketCap"),
                }
            except Exception as e:
                print(f"  [warn] yfinance failed for {ticker}: {e}")
                fundamentals[ticker] = {}
    except Exception as e:
        print(f"  [warn] yfinance unavailable: {e}")
    _write_json(out_dir / "yfinance_fundamentals.json", fundamentals)

    print("Portfolio history...")
    history = trading.get_portfolio_history(
        GetPortfolioHistoryRequest(period="1M", timeframe="1D")
    )
    _write_json(out_dir / "portfolio_history.json", history)

    if confirm_orders:
        print(f"\nCapturing order shapes via tiny PAPER orders on {order_ticker}...")
        _record_orders(trading, data, out_dir, order_ticker)
    else:
        print(
            "\n[info] Skipped order_pending.json / order_filled.json. "
            "Re-run with --confirm-orders to place two tiny PAPER orders "
            f"({order_ticker}) and capture real Order response shapes."
        )

    print(f"\nDone. Fixtures written to {out_dir}")


def _record_orders(trading, data, out_dir: Path, ticker: str) -> None:
    latest = data.get_stock_latest_trade(StockLatestTradeRequest(symbol_or_symbols=ticker))
    price = float(latest[ticker].price)

    # Pending: a limit buy priced well below market, so it sits unfilled.
    pending_order = trading.submit_order(LimitOrderRequest(
        symbol=ticker,
        qty=1,
        side=OrderSide.BUY,
        time_in_force=TimeInForce.DAY,
        limit_price=round(price * 0.5, 2),
    ))
    _write_json(out_dir / "order_pending.json", pending_order)
    trading.cancel_order_by_id(pending_order.id)
    print(f"  [ok] canceled the pending limit order ({pending_order.id})")

    # Filled: a market buy, polled until it reports filled.
    filled_order = trading.submit_order(MarketOrderRequest(
        symbol=ticker,
        qty=1,
        side=OrderSide.BUY,
        time_in_force=TimeInForce.DAY,
    ))
    for attempt in range(ORDER_POLL_ATTEMPTS):
        order = trading.get_order_by_id(filled_order.id)
        if order.status == "filled":
            _write_json(out_dir / "order_filled.json", order)
            break
        time.sleep(ORDER_POLL_SLEEP_SECONDS)
    else:
        print(
            f"  [warn] order {filled_order.id} did not fill within "
            f"{ORDER_POLL_ATTEMPTS * ORDER_POLL_SLEEP_SECONDS}s - "
            "order_filled.json NOT written, re-run later."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir", type=Path, default=Path("tests/fixtures"),
        help="Root directory fixtures are written under (default: tests/fixtures)",
    )
    parser.add_argument(
        "--confirm-orders", action="store_true",
        help="Also place two tiny PAPER orders to capture order_pending.json "
             "and order_filled.json. Requires explicit opt-in.",
    )
    parser.add_argument(
        "--order-ticker", default="F",
        help="Cheap, liquid ticker used for the --confirm-orders capture (default: F)",
    )
    args = parser.parse_args()
    record(args.out_dir, args.confirm_orders, args.order_ticker)


if __name__ == "__main__":
    main()
