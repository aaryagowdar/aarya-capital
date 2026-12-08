"""Market regime - a deterministic risk_on / neutral / risk_off label.

Pure Python, zero tokens, computed in `gather_session_data` before the first
LLM call. That position is what lets it sit in the shared block (invariant 2)
when its mode is `live`: it exists before the meeting starts and never changes
during it. In `shadow` mode it is recorded in the transcript only, so the
weekly scorecard can test whether the label actually predicted anything
before the CIO is ever shown it.

The inputs are all Alpaca daily bars, the same feed every other price
statistic in this system uses, never yfinance:

  trend     SPY and QQQ against their 20- and 50-session moving averages
  breadth   the share of the 11 SPDR sector ETFs trading above their 20-day MA
  stress    VIXY's 5-session move (a volatility ETF; ^VIX itself is not on Alpaca)

Each input scores -1, 0 or +1; the label is the sign of the sum, with a dead
band. Any input whose bars are missing scores nothing and is reported as
None - a missing VIXY is "no volatility signal", never "volatility is calm"
(docs/LESSONS.md, null is not zero).

Fails soft: no SPY bars means no regime at all, `{}`.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Sequence

from bot.agents.analyst import _completed_bars

logger = logging.getLogger(__name__)

SECTOR_ETFS: tuple[str, ...] = (
    "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
)
REGIME_SYMBOLS: tuple[str, ...] = ("SPY", "QQQ", "VIXY") + SECTOR_ETFS

SHORT_MA = 20
LONG_MA = 50
VIXY_WINDOW = 5
# VIXY decays structurally (contango), so a falling VIXY is the normal state
# and only a sharp rise is a stress signal. The thresholds are asymmetric.
VIXY_STRESS_PCT = 10.0
VIXY_CALM_PCT = -5.0
BREADTH_STRONG = 0.6
BREADTH_WEAK = 0.4
# Fewer sectors than this and breadth is not a reading, just noise.
MIN_SECTORS = 6
LABEL_BAND = 2

LABELS = ("risk_off", "neutral", "risk_on")


def compute_regime(
    bars: dict[str, list[dict[str, Any]]],
    prices: dict[str, float],
    as_of: date,
) -> dict[str, Any]:
    """The regime label plus every number it was built from. `{}` without SPY."""
    try:
        return _compute(bars, prices, as_of)
    except Exception as exc:  # noqa: BLE001 - a regime is advisory; never stop a session
        logger.warning("[warn] regime could not be computed: %s", exc)
        return {}


def _compute(
    bars: dict[str, list[dict[str, Any]]], prices: dict[str, float], as_of: date
) -> dict[str, Any]:
    spy = _trend(bars, prices, "SPY", as_of)
    if spy is None:
        return {}
    qqq = _trend(bars, prices, "QQQ", as_of)
    breadth = _breadth(bars, prices, as_of)
    vixy = _vixy_move(bars, prices, as_of)

    scores = {
        "spy_trend": _trend_score(spy),
        "qqq_trend": _trend_score(qqq) if qqq else 0,
        "breadth": _breadth_score(breadth),
        "volatility": _vixy_score(vixy),
    }
    total = sum(scores.values())
    label = "risk_on" if total >= LABEL_BAND else "risk_off" if total <= -LABEL_BAND else "neutral"
    return {
        "label": label,
        "score": total,
        "scores": scores,
        "inputs": {
            "spy": spy,
            "qqq": qqq,
            "sector_breadth_pct": None if breadth is None else round(breadth * 100, 1),
            "vixy_5d_pct": None if vixy is None else round(vixy, 2),
        },
    }


def _closes(bars: dict[str, list[dict[str, Any]]], symbol: str, as_of: date) -> list[float]:
    return [float(b["close"]) for b in _completed_bars(bars.get(symbol) or [], as_of)]


def _price(closes: Sequence[float], prices: dict[str, float], symbol: str) -> float | None:
    live = prices.get(symbol)
    if isinstance(live, (int, float)) and live > 0:
        return float(live)
    return closes[-1] if closes else None


def _ma(closes: Sequence[float], window: int) -> float | None:
    return sum(closes[-window:]) / window if len(closes) >= window else None


def _trend(
    bars: dict[str, list[dict[str, Any]]], prices: dict[str, float], symbol: str, as_of: date
) -> dict[str, Any] | None:
    closes = _closes(bars, symbol, as_of)
    price = _price(closes, prices, symbol)
    ma_short = _ma(closes, SHORT_MA)
    if price is None or ma_short is None:
        return None
    ma_long = _ma(closes, LONG_MA)
    return {
        "price": round(price, 2),
        "ma20": round(ma_short, 2),
        "ma50": None if ma_long is None else round(ma_long, 2),
        "above_ma20": price > ma_short,
        "above_ma50": None if ma_long is None else price > ma_long,
    }


def _trend_score(trend: dict[str, Any]) -> int:
    """+1 above both averages, -1 below both, 0 when they disagree."""
    flags = [trend["above_ma20"]] + ([trend["above_ma50"]] if trend["above_ma50"] is not None else [])
    if all(flags):
        return 1
    if not any(flags):
        return -1
    return 0


def _breadth(
    bars: dict[str, list[dict[str, Any]]], prices: dict[str, float], as_of: date
) -> float | None:
    readings = [t for t in (_trend(bars, prices, s, as_of) for s in SECTOR_ETFS) if t]
    if len(readings) < MIN_SECTORS:
        return None
    return sum(1 for t in readings if t["above_ma20"]) / len(readings)


def _breadth_score(breadth: float | None) -> int:
    if breadth is None:
        return 0
    return 1 if breadth >= BREADTH_STRONG else -1 if breadth <= BREADTH_WEAK else 0


def _vixy_move(
    bars: dict[str, list[dict[str, Any]]], prices: dict[str, float], as_of: date
) -> float | None:
    closes = _closes(bars, "VIXY", as_of)
    if len(closes) < VIXY_WINDOW:
        return None
    base = closes[-VIXY_WINDOW]
    live = prices.get("VIXY")
    # The baseline is a completed bar; the endpoint is the live price only
    # when there is one, else the last completed close. Never both from the
    # same bar (docs/LESSONS.md).
    end = float(live) if isinstance(live, (int, float)) and live > 0 else closes[-1]
    if base <= 0:
        return None
    return (end - base) / base * 100


def _vixy_score(move: float | None) -> int:
    if move is None:
        return 0
    return -1 if move >= VIXY_STRESS_PCT else 1 if move <= VIXY_CALM_PCT else 0


def regime_summary(regime: dict[str, Any]) -> str:
    """One Firm Chat line."""
    if not regime:
        return "No regime reading this session - SPY bars were unavailable."
    inputs = regime.get("inputs", {})
    breadth = inputs.get("sector_breadth_pct")
    vixy = inputs.get("vixy_5d_pct")
    return (
        f"Regime {regime['label'].replace('_', '-')} (score {regime['score']:+d}): "
        f"SPY {'above' if inputs['spy']['above_ma20'] else 'below'} its 20-day average, "
        f"sector breadth {'n/a' if breadth is None else f'{breadth:.0f}%'}, "
        f"VIXY 5-day {'n/a' if vixy is None else f'{vixy:+.1f}%'}."
    )
