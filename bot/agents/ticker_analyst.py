"""Ticker Analysts - one local-model call per ticker, fail-open, advisory.

Each held position and each Researcher candidate (capped at
`MAX_TICKERS`) gets its own brief: sentiment -2..2, confidence 1..5, horizon,
catalysts and risks, from that ticker's own evidence. The point is depth the
Researcher cannot give - it reads the whole wire at once, an analyst reads one
name.

Mode comes from bot/models.toml (`agents.ticker_analyst.mode`):

  shadow  briefs are written to the transcript, with the price at the time,
          and **never shown to the CIO**. They run after the Trader, so a
          shadow agent cannot even delay an order. The weekly scorecard grades
          sentiment against the forward return; only a measured edge promotes.
  live    briefs run before the CIO and ride in its proposal message, after
          the cache breakpoint (invariant 2: the shared block is untouched).

Every call shares the session's shared block as its system prefix, so the
local model's prefix cache makes calls 2..N cost only their own few hundred
tokens of evidence.
"""

from __future__ import annotations

import json
from typing import Any, Sequence

from bot.agents.base import FAIL_OPEN, Agent, AgentResult, CallUsage, load_prompt, load_schema

MAX_TICKERS = 12
TICKER_ANALYST_MAX_TOKENS = 700
NEWS_PER_TICKER = 8


class TickerAnalyst(Agent):
    name = "ticker_analyst"
    model = "claude-haiku-4-5"  # logical tier only; the router serves it locally
    failure_policy = FAIL_OPEN
    max_tokens = TICKER_ANALYST_MAX_TOKENS

    def __init__(self, client: Any, **kwargs: Any) -> None:
        kwargs.setdefault("schema", load_schema("ticker_brief"))
        super().__init__(client, **kwargs)

    def build_message(self, ticker: str, evidence: dict[str, Any]) -> str:
        return "\n\n".join([
            load_prompt("ticker_analyst"),
            f"=== THE STOCK: {ticker} ===",
            "=== ITS EVIDENCE ===\n" + json.dumps(evidence, indent=2, sort_keys=True, default=str),
        ])

    def brief(self, shared_block: str, ticker: str, evidence: dict[str, Any]) -> AgentResult:
        result = self.run(shared_block, self.build_message(ticker, evidence), agent_key="ticker_analyst")
        if result.payload is not None:
            # The model's echo of the ticker is not trusted as the key.
            result.payload["ticker"] = ticker
        return result


def coverage(held: Sequence[str], candidates: Sequence[str], limit: int = MAX_TICKERS) -> list[str]:
    """Held names first (the book is what the firm is exposed to), then the
    Researcher's candidates in its priority order, deduplicated, capped."""
    out: list[str] = []
    for ticker in list(held) + list(candidates):
        t = str(ticker).upper().strip()
        if t and t not in out:
            out.append(t)
    return out[:limit]


def ticker_evidence(
    ticker: str,
    *,
    news: Sequence[dict[str, Any]],
    quant_rows: Sequence[dict[str, Any]],
    fundamentals: dict[str, dict[str, Any]],
    earnings: dict[str, str],
    congress: Sequence[dict[str, Any]],
    insiders: Sequence[dict[str, Any]],
    researcher_payload: dict[str, Any] | None,
    held: bool,
) -> dict[str, Any]:
    """Everything the firm has on one name, and nothing about any other.

    Absent pieces are stated, not omitted, so the analyst cannot read an
    empty news list as "nothing happened" when it means "no feed".
    """
    headlines = [
        {"headline": n.get("headline"), "source": n.get("source"), "time": n.get("time")}
        for n in news
        if ticker in {str(s).upper() for s in (n.get("symbols") or [])}
    ][:NEWS_PER_TICKER]
    row = next((r for r in quant_rows if str(r.get("ticker", "")).upper() == ticker), None)
    catalyst = next(
        (
            c for c in (researcher_payload or {}).get("candidates", []) or []
            if str(c.get("ticker", "")).upper() == ticker
        ),
        None,
    )
    return {
        "held_by_the_firm": held,
        "headlines": headlines or "No ticker-specific headlines came back for this name.",
        "quant_row": row or "No quant row was computed for this name.",
        "fundamentals": fundamentals.get(ticker) or "No fundamentals (yfinance is best-effort).",
        "earnings_date": earnings.get(ticker) or "No earnings date on the calendar.",
        "congress_trades": [r for r in congress if str(r.get("ticker", "")).upper() == ticker],
        "insider_filings": [r for r in insiders if str(r.get("ticker", "")).upper() == ticker],
        "researcher_catalyst": catalyst or "The Researcher did not name this ticker today.",
    }


def total_usage(results: Sequence[AgentResult]) -> CallUsage:
    usage = CallUsage.zero()
    for r in results:
        usage = usage + r.usage
    return usage


def briefs_summary(briefs: Sequence[dict[str, Any]], mode: str) -> str:
    if not briefs:
        return f"Ticker analysts ({mode}): no briefs filed."
    lean = sorted(briefs, key=lambda b: -abs(int(b.get("sentiment", 0) or 0)))[:4]
    parts = ", ".join(f"{b['ticker']} {int(b.get('sentiment', 0)):+d}/c{b.get('confidence')}" for b in lean)
    return f"Ticker analysts ({mode}) filed {len(briefs)} brief(s). Strongest: {parts}."
