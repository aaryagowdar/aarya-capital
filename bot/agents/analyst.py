"""Quant Analyst - agent 6, pure Python, zero tokens.

Builds every number the LLM agents reason over: momentum, volatility, P/L,
cash weight, day movers, and a fundamentals table for holdings plus the
Researcher's candidates. Numbers do not need a model, and a model asked to do
arithmetic over a news dump will get it wrong quietly.

**The split by data source is the load-bearing design rule** (PLAN.md section
1.2 #6). Every price-derived column here - 52-week high/low, % off high,
average volume, 5/20-day momentum, volatility - comes from **Alpaca bars**,
which are keyed and reliable. yfinance supplies **only** PE, EPS and market
cap, best-effort: those three columns go blank on a rate-limited runner and
the table is still correct and still renders. Nothing in this module treats an
absent fundamental as an error, and nothing derives a price statistic from
Yahoo.

Everything is None-tolerant on purpose. `tests/fixtures/all_feeds_dead/` is a
real scenario: bars `{}`, prices `{}`, fundamentals `{}`. The tables come back
with the portfolio intact and every computed column None, because a briefing
that says "unknown" is usable and a crash is not.
"""

from __future__ import annotations

import logging
import statistics
from datetime import date, datetime, timezone
from typing import Any, Callable, Sequence

logger = logging.getLogger(__name__)

MOMENTUM_SHORT_DAYS = 5
MOMENTUM_LONG_DAYS = 20
VOLATILITY_WINDOW_DAYS = 20
AVG_VOLUME_WINDOW_DAYS = 20
TRADING_DAYS_PER_YEAR = 252

# The "52-week" window is capped at a trading year, but the recorded feed is
# ~200 calendar days (BARS_LOOKBACK_DAYS), so in practice the high/low covers
# whatever is available. Every row reports `bars_used` so a consumer can see
# the difference rather than assume a full year it never had.
HIGH_LOW_WINDOW_DAYS = TRADING_DAYS_PER_YEAR

MOVERS_LIMIT = 5

# The market barometers whose day move the Risk Manager's regime call reads.
# VIXY is the volatility signal, and it is the DAY-PERCENT CHANGE that matters,
# never the absolute level - VIXY decays with the roll, so its level means
# nothing (PLAN.md section 1.1 #4).
REGIME_SYMBOLS = ("SPY", "VIXY")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Analyst:
    """Stateless by design - takes already-fetched data, returns tables.

    It holds no client: `bot/datafeeds.py` does the fetching so this module
    stays a pure function of its inputs and therefore trivially testable
    against hand-computed numbers.
    """

    name = "analyst"
    model = None  # pure Python: renders as a $0 badge on the dashboard

    def __init__(self, *, clock: Callable[[], datetime] = _utcnow) -> None:
        self.clock = clock

    def run(
        self,
        portfolio: dict[str, Any],
        *,
        bars: dict[str, list[dict[str, Any]]] | None = None,
        prices: dict[str, float] | None = None,
        fundamentals: dict[str, dict[str, Any]] | None = None,
        candidates: Sequence[str] = (),
    ) -> dict[str, Any]:
        bars = bars or {}
        prices = prices or {}
        fundamentals = fundamentals or {}

        as_of = self.clock()
        as_of_date = as_of.date()

        holdings = portfolio.get("holdings", []) or []
        portfolio_value = float(portfolio.get("portfolio_value", 0.0) or 0.0)
        cash = float(portfolio.get("cash", 0.0) or 0.0)
        held_tickers = {h["ticker"] for h in holdings}

        holding_rows = [
            self._row(
                h["ticker"], bars, prices, fundamentals, as_of_date,
                holding=h, portfolio_value=portfolio_value,
            )
            for h in holdings
        ]

        # Candidates the Researcher named that we do not already own. Dedup
        # while preserving the Researcher's ordering, which is its priority.
        candidate_tickers: list[str] = []
        for ticker in candidates:
            key = str(ticker).upper().strip()
            if key and key not in held_tickers and key not in candidate_tickers:
                candidate_tickers.append(key)

        candidate_rows = [
            self._row(t, bars, prices, fundamentals, as_of_date, portfolio_value=portfolio_value)
            for t in candidate_tickers
        ]

        return {
            "as_of": as_of.isoformat(),
            "portfolio": {
                "portfolio_value": round(portfolio_value, 2),
                "cash": round(cash, 2),
                "cash_pct": _pct(cash, portfolio_value),
                "invested_pct": _pct(portfolio_value - cash, portfolio_value),
                "holdings_count": len(holdings),
            },
            "holdings": holding_rows,
            "candidates": candidate_rows,
            "pl": self._pl_summary(holding_rows, holdings),
            "indices": self._indices(bars, prices, as_of_date),
            "regime_inputs": self._regime_inputs(bars, prices, as_of_date),
            "movers": self._movers(holding_rows + candidate_rows),
        }

    # -- rows ---------------------------------------------------------------

    def _row(
        self,
        ticker: str,
        bars: dict[str, list[dict[str, Any]]],
        prices: dict[str, float],
        fundamentals: dict[str, dict[str, Any]],
        as_of_date: date,
        *,
        holding: dict[str, Any] | None = None,
        portfolio_value: float = 0.0,
    ) -> dict[str, Any]:
        series = bars.get(ticker) or []
        completed = _completed_bars(series, as_of_date)
        closes = [b["close"] for b in completed]

        # A live price - from the trade feed or the broker's own mark on a
        # position we hold - is measured against the last completed close.
        price = prices.get(ticker)
        if price is None and holding is not None:
            price = holding.get("current_price")
        if price is not None:
            prev_close = closes[-1] if closes else None
        else:
            price, prev_close = _last_close_and_prior(series, completed)

        if holding is not None and holding.get("day_pct") is not None:
            # Alpaca's own change_today, which is the broker's number for a
            # position we hold - preferred over re-deriving it from bars.
            day_pct = holding.get("day_pct")
        else:
            day_pct = _pct_change(prev_close, price)

        high, low = _high_low(series, HIGH_LOW_WINDOW_DAYS)
        fundamental = fundamentals.get(ticker) or {}

        return {
            "ticker": ticker,
            "held": holding is not None,
            "quantity": holding.get("quantity") if holding else None,
            "avg_entry_price": holding.get("avg_entry_price") if holding else None,
            "price": _round(price),
            "day_pct": _round(day_pct),
            "unrealized_pl_pct": holding.get("unrealized_pl_pct") if holding else None,
            "weight_pct": (
                _pct(float(holding.get("current_value", 0.0) or 0.0), portfolio_value)
                if holding else 0.0
            ),
            # -- price-derived, Alpaca bars only --
            "momentum_5d_pct": _round(momentum_pct(closes, MOMENTUM_SHORT_DAYS, price)),
            "momentum_20d_pct": _round(momentum_pct(closes, MOMENTUM_LONG_DAYS, price)),
            "volatility_20d_pct": _round(volatility_pct(closes, VOLATILITY_WINDOW_DAYS)),
            "high_52w": _round(high),
            "low_52w": _round(low),
            "pct_off_high": _round(_pct_change(high, price)),
            "avg_volume_20d": _round(average_volume(completed, AVG_VOLUME_WINDOW_DAYS), 0),
            "bars_used": len(series),
            # -- yfinance, best-effort, blank is normal --
            "pe_ratio": fundamental.get("pe_ratio"),
            "eps": fundamental.get("eps"),
            "market_cap": fundamental.get("market_cap"),
        }

    # -- aggregates ---------------------------------------------------------

    def _pl_summary(
        self, rows: list[dict[str, Any]], holdings: list[dict[str, Any]]
    ) -> dict[str, Any]:
        total_pl = sum(float(h.get("unrealized_pl", 0.0) or 0.0) for h in holdings)
        cost_basis = sum(
            float(h.get("current_value", 0.0) or 0.0) - float(h.get("unrealized_pl", 0.0) or 0.0)
            for h in holdings
        )
        held = [r for r in rows if r["held"] and r["unrealized_pl_pct"] is not None]
        ranked = sorted(held, key=lambda r: r["unrealized_pl_pct"], reverse=True)
        return {
            "total_unrealized_pl": round(total_pl, 2),
            "total_unrealized_pl_pct": _pct(total_pl, cost_basis),
            "best": _name_and_pct(ranked[0], "unrealized_pl_pct") if ranked else None,
            "worst": _name_and_pct(ranked[-1], "unrealized_pl_pct") if ranked else None,
        }

    def _indices(
        self,
        bars: dict[str, list[dict[str, Any]]],
        prices: dict[str, float],
        as_of_date: date,
    ) -> list[dict[str, Any]]:
        from bot.datafeeds import MARKET_SNAPSHOT_SYMBOLS

        out = []
        for symbol in MARKET_SNAPSHOT_SYMBOLS:
            series = bars.get(symbol) or []
            completed = _completed_bars(series, as_of_date)
            price = prices.get(symbol)
            if price is not None:
                prev_close = completed[-1]["close"] if completed else None
            else:
                price, prev_close = _last_close_and_prior(series, completed)
            if price is None:
                continue
            out.append({
                "ticker": symbol,
                "price": _round(price),
                "day_pct": _round(_pct_change(prev_close, price)),
            })
        return out

    def _regime_inputs(
        self,
        bars: dict[str, list[dict[str, Any]]],
        prices: dict[str, float],
        as_of_date: date,
    ) -> dict[str, Any]:
        """The three numbers the Risk Manager's regime call is allowed to use.

        Any of them may be None when its bars are missing. That is honest, and
        the Risk prompt (Phase 4b) has to handle it - a null VIXY day move
        means "no volatility signal today", never "volatility is zero".
        """
        spy_series = bars.get("SPY") or []
        spy_completed = _completed_bars(spy_series, as_of_date)
        spy_closes = [b["close"] for b in spy_completed]
        spy_price = prices.get("SPY")
        if spy_price is None:
            spy_price, _ = _last_close_and_prior(spy_series, spy_completed)

        # The VIXY day move, specifically. Deriving the price from the same bar
        # that supplies the previous close would make this exactly 0.0 whenever
        # the price feed is down - reporting "volatility was flat" on a day it
        # spiked, which is a far more confident claim than None.
        vixy_series = bars.get("VIXY") or []
        vixy_completed = _completed_bars(vixy_series, as_of_date)
        vixy_price = prices.get("VIXY")
        if vixy_price is not None:
            vixy_prev = vixy_completed[-1]["close"] if vixy_completed else None
        else:
            vixy_price, vixy_prev = _last_close_and_prior(vixy_series, vixy_completed)

        return {
            "spy_momentum_5d_pct": _round(momentum_pct(spy_closes, MOMENTUM_SHORT_DAYS, spy_price)),
            "spy_momentum_20d_pct": _round(momentum_pct(spy_closes, MOMENTUM_LONG_DAYS, spy_price)),
            "vixy_day_pct": _round(_pct_change(vixy_prev, vixy_price)),
        }

    def _movers(self, rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
        movers = [r for r in rows if r["day_pct"] is not None]
        ranked = sorted(movers, key=lambda r: r["day_pct"], reverse=True)
        return {
            "gainers": [_name_and_pct(r, "day_pct") for r in ranked[:MOVERS_LIMIT] if r["day_pct"] > 0],
            "losers": [
                _name_and_pct(r, "day_pct")
                for r in reversed(ranked[-MOVERS_LIMIT:]) if r["day_pct"] < 0
            ],
        }


# ---------------------------------------------------------------------------
# Statistics - module level so they can be unit-tested against hand arithmetic
# ---------------------------------------------------------------------------
def _completed_bars(series: list[dict[str, Any]], as_of_date: date) -> list[dict[str, Any]]:
    """Bars for sessions that have already closed.

    Alpaca includes a partial bar for the current session during market hours,
    and treating that as a completed close silently corrupts every window: the
    "previous close" becomes today's own price, so the day move reads 0%.

    A bar whose date cannot be determined is **excluded**, not kept. Unknown
    is not the same as old, and the in-progress bar arriving with an
    unparseable timestamp is exactly the trap above.
    """
    out = []
    for bar in series:
        bar_date = _as_date(bar.get("timestamp"))
        if bar_date is None:
            logger.warning("[warn] bar with no usable timestamp excluded from completed windows")
            continue
        if bar_date < as_of_date:
            out.append(bar)
    return out


def _last_close_and_prior(
    series: list[dict[str, Any]], completed: list[dict[str, Any]]
) -> tuple[float | None, float | None]:
    """Price and previous close when there is no live price to use.

    The price then has to come from a bar, and the previous close must be the
    bar *before that one* - otherwise both read the same bar and every day
    move is exactly 0.0%, which looks like data rather than like a gap.
    """
    if not series:
        return None, None
    price = series[-1]["close"]
    if completed and completed[-1] is not series[-1]:
        # The last bar is today's in-progress one; the last completed bar is
        # already the correct comparison.
        return price, completed[-1]["close"]
    return price, (completed[-2]["close"] if len(completed) >= 2 else None)


def momentum_pct(closes: Sequence[float], window: int, price: float | None = None) -> float | None:
    """Percent change from the close `window` sessions ago to `price`.

    Uses the live price rather than the latest close as the endpoint, so the
    number reflects the session the meeting is actually happening in.
    """
    if len(closes) < window:
        return None
    endpoint = price if price is not None else closes[-1]
    return _pct_change(closes[-window], endpoint)


def volatility_pct(closes: Sequence[float], window: int = VOLATILITY_WINDOW_DAYS) -> float | None:
    """Annualized standard deviation of daily returns, in percent."""
    if len(closes) < window + 1:
        return None
    recent = closes[-(window + 1):]
    returns = [
        (b - a) / a
        for a, b in zip(recent, recent[1:])
        if a
    ]
    if len(returns) < 2:
        return None
    return statistics.stdev(returns) * (TRADING_DAYS_PER_YEAR ** 0.5) * 100


def average_volume(bars: Sequence[dict[str, Any]], window: int = AVG_VOLUME_WINDOW_DAYS) -> float | None:
    volumes = [b["volume"] for b in bars[-window:] if b.get("volume") is not None]
    return sum(volumes) / len(volumes) if volumes else None


def _high_low(
    bars: Sequence[dict[str, Any]], window: int = HIGH_LOW_WINDOW_DAYS
) -> tuple[float | None, float | None]:
    recent = bars[-window:]
    highs = [b["high"] for b in recent if b.get("high") is not None]
    lows = [b["low"] for b in recent if b.get("low") is not None]
    return (max(highs) if highs else None, min(lows) if lows else None)


def _pct_change(base: float | None, value: float | None) -> float | None:
    if base is None or value is None or base == 0:
        return None
    return (value - base) / base * 100


def _pct(part: float, whole: float) -> float:
    return round(part / whole * 100, 2) if whole else 0.0


def _round(value: float | None, digits: int = 2) -> float | None:
    if value is None:
        return None
    rounded = round(value, digits)
    return rounded if digits > 0 else float(rounded)


def _name_and_pct(row: dict[str, Any], key: str) -> dict[str, Any]:
    return {"ticker": row["ticker"], key: row[key]}


def _as_date(stamp: Any) -> date | None:
    if isinstance(stamp, datetime):
        return stamp.date()
    if isinstance(stamp, date):
        return stamp
    if isinstance(stamp, str):
        try:
            return datetime.fromisoformat(stamp.replace("Z", "+00:00")).date()
        except ValueError:
            return None
    return None
