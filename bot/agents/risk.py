"""Risk Manager - agent 4, Haiku plus Python, fail-closed.

The split matters: **Python computes the figures, the model writes the
verdict.** Drawdown, exposure, concentration and the regime call are
arithmetic over the Analyst's tables and the equity history, so they are
computed here, deterministically, and handed to the model as facts. What
Haiku adds is the judgment those numbers do not contain - whether a book
already levered to one theme can absorb a fourth name in it - plus the power
to downsize or veto.

Three rules this module exists to hold:

1. **Fail-closed.** If the model cannot produce a valid verdict after the one
   retry, `Agent.run` raises `SessionAborted` and the session ends with no
   trades. Risk silence is never consent (invariant 3).
2. **The regime signal is the VIXY day-percent change plus SPY 5/20d
   momentum - never VIXY's absolute level**, which decays with the roll and
   means nothing (PLAN.md section 1.1 #4).
3. **A missing signal is unknown, not zero.** A null VIXY move means the feed
   was unavailable, and `regime_call` says so in its `basis` string rather
   than letting "no volatility signal" read as "volatility was flat". The
   same applies to a missing equity history and the drawdown numbers.

This module deliberately does **not** enforce any of the six hard rules.
Compliance is their single source of truth (invariant 1); the limits are
imported from it purely so the model can see the numbers it will be sized
against, and nothing here compares a figure to a limit and rejects on it.
"""

from __future__ import annotations

from typing import Any, Sequence

from bot.agents.base import (
    FAIL_CLOSED,
    Agent,
    AgentResult,
    load_prompt,
    load_schema,
    render_section,
)
from bot.agents.compliance import (
    MAX_ALLOCATION_PCT,
    MAX_POSITION_PCT,
    MAX_TRADES_PER_SESSION,
)

# PLAN.md section 3.4's output budget for this agent. The shortest of the
# five: a verdict per proposal plus one regime word.
RISK_MAX_TOKENS = 4096

# A VIXY day move of this size is a volatility event, and it outranks trend:
# a spike on a rising tape is still a spike. Symmetric on the downside, where
# volatility collapsing is a risk-on tell.
VIXY_SPIKE_PCT = 5.0
VIXY_CALM_PCT = -5.0

TOP_POSITIONS_FOR_EXPOSURE = 3

NO_PROPOSALS = (
    "The CIO proposed no trades this session. Return an empty verdicts list and the "
    "regime call; there is nothing to approve, downsize or veto."
)

RISK_INPUTS_ABSENT = (
    "The risk figures could not be computed this session. Treat every reading as "
    "unknown rather than benign, and size accordingly."
)


class Risk(Agent):
    name = "risk"
    model = "claude-haiku-4-5"
    failure_policy = FAIL_CLOSED
    max_tokens = RISK_MAX_TOKENS

    def __init__(self, client: Any, **kwargs: Any) -> None:
        kwargs.setdefault("schema", load_schema("risk"))
        super().__init__(client, **kwargs)

    def build_message(
        self, proposals: dict[str, Any] | None, risk_inputs: dict[str, Any] | None
    ) -> str:
        """Unlike the Challenger, Risk sees the full proposals including the
        thesis. Rule 4's fresh-context constraint is about *verifying an
        argument*, which is the Challenger's job and the Grader's; Risk is
        judging whether the book can carry the position, and it cannot size
        what it cannot see."""
        return "\n\n".join([
            load_prompt("risk"),
            render_section("THE TRADES ON THE TABLE", proposals, NO_PROPOSALS),
            render_section(
                "THE FIRM'S RISK POSITION (computed in Python, not estimated)",
                risk_inputs,
                RISK_INPUTS_ABSENT,
            ),
        ])

    def assess(
        self,
        shared_block: str,
        *,
        proposals: dict[str, Any] | None,
        risk_inputs: dict[str, Any] | None,
    ) -> AgentResult:
        return self.run(shared_block, self.build_message(proposals, risk_inputs), agent_key="risk")


# ---------------------------------------------------------------------------
# The Python half: every number the model is allowed to reason from
# ---------------------------------------------------------------------------
def compute_risk_inputs(
    tables: dict[str, Any] | None,
    *,
    proposals: dict[str, Any] | None = None,
    equity_series: Sequence[Any] | None = None,
) -> dict[str, Any]:
    """Drawdown, exposure, concentration and regime, from the Analyst's tables.

    `tables` is `Analyst.run()`'s output - this function does no fetching and
    holds no client, so it is a pure function of its inputs and checkable
    against hand arithmetic. `equity_series` is Alpaca's portfolio-history
    `equity` array (oldest first); absent, the drawdown block reports
    unavailable rather than zero.
    """
    tables = tables or {}
    portfolio = tables.get("portfolio") or {}
    holdings = tables.get("holdings") or []

    return {
        "equity": {
            "portfolio_value": portfolio.get("portfolio_value"),
            "cash": portfolio.get("cash"),
            "cash_pct": portfolio.get("cash_pct"),
            "invested_pct": portfolio.get("invested_pct"),
            "unrealized_pl_pct": (tables.get("pl") or {}).get("total_unrealized_pl_pct"),
        },
        "drawdown": drawdown_stats(equity_series),
        "exposure": exposure_stats(holdings, portfolio),
        "concentration": concentration_for(proposals, holdings),
        "regime": regime_call(tables.get("regime_inputs") or {}),
        # Shown so the model can see what its verdicts will be sized against.
        # Compliance applies these, in Python, after Risk - nothing in this
        # module enforces them (invariant 1).
        "compliance_limits": {
            "max_allocation_pct": MAX_ALLOCATION_PCT,
            "max_position_pct_post_trade": MAX_POSITION_PCT,
            "max_trades_per_session": MAX_TRADES_PER_SESSION,
        },
    }


def drawdown_stats(equity_series: Sequence[Any] | None) -> dict[str, Any]:
    """Peak-to-trough on the equity curve, plus where the book sits now.

    An absent or single-point series returns `available: False` with every
    figure None. Reporting 0.0% drawdown from no data would tell the Risk
    Manager the book has never lost money, which is a far more confident
    claim than "unknown" (docs/LESSONS.md - a fallback that collapses to zero
    is worse than no reading at all).
    """
    series = _as_equity_floats(equity_series)
    if len(series) < 2:
        return {
            "available": False,
            "peak_equity": None,
            "drawdown_from_peak_pct": None,
            "max_drawdown_pct": None,
            "note": (
                "No equity history was available this session, so drawdown is unknown "
                "rather than zero."
            ),
        }

    peak = series[0]
    max_drawdown = 0.0
    for value in series:
        peak = max(peak, value)
        if peak:
            max_drawdown = min(max_drawdown, (value - peak) / peak * 100)

    running_peak = max(series)
    current = series[-1]
    from_peak = ((current - running_peak) / running_peak * 100) if running_peak else None

    return {
        "available": True,
        "peak_equity": round(running_peak, 2),
        "drawdown_from_peak_pct": round(from_peak, 2) if from_peak is not None else None,
        "max_drawdown_pct": round(max_drawdown, 2),
        "sessions_of_history": len(series),
    }


def exposure_stats(
    holdings: Sequence[dict[str, Any]], portfolio: dict[str, Any]
) -> dict[str, Any]:
    """How much of the book is committed, and how evenly."""
    weights = sorted(
        (
            {"ticker": h.get("ticker"), "weight_pct": h.get("weight_pct") or 0.0}
            for h in holdings
        ),
        key=lambda row: row["weight_pct"],
        reverse=True,
    )
    top = weights[:TOP_POSITIONS_FOR_EXPOSURE]
    return {
        "positions": len(weights),
        "cash_pct": portfolio.get("cash_pct"),
        "invested_pct": portfolio.get("invested_pct"),
        "largest_position": weights[0] if weights else None,
        "top_3_weight_pct": round(sum(row["weight_pct"] for row in top), 2) if top else 0.0,
        "weights": weights,
    }


def concentration_for(
    proposals: dict[str, Any] | None, holdings: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Where each proposed trade would leave that ticker's weight.

    Arithmetic, not a rule: a BUY funded from cash leaves portfolio value
    unchanged, so the ticker's weight moves by the allocation; a SELL of N%
    of a position takes N% off its weight. Whether the result is allowed is
    Compliance's call, made against live prices, not this estimate's.
    """
    by_ticker = {
        str(h.get("ticker", "")).upper(): (h.get("weight_pct") or 0.0) for h in holdings
    }

    out = []
    for proposal in (proposals or {}).get("proposals", []) or []:
        ticker = str(proposal.get("ticker", "")).upper().strip()
        if not ticker:
            continue
        action = str(proposal.get("action", "")).upper().strip()
        alloc = proposal.get("alloc_pct")
        current = by_ticker.get(ticker, 0.0)

        post: float | None
        if not isinstance(alloc, (int, float)):
            post = None
        elif action == "BUY":
            post = current + float(alloc)
        elif action == "SELL":
            post = current * max(0.0, 1 - float(alloc) / 100)
        else:
            post = None

        out.append({
            "ticker": ticker,
            "action": action,
            "proposed_alloc_pct": alloc,
            "held": ticker in by_ticker,
            "current_weight_pct": round(current, 2),
            "estimated_post_trade_weight_pct": round(post, 2) if post is not None else None,
        })
    return out


def regime_call(regime_inputs: dict[str, Any]) -> dict[str, Any]:
    """risk_on / neutral / risk_off, from the two signals that are allowed.

    A VIXY spike outranks trend: volatility rising hard on a rising tape is
    still a volatility event. Otherwise the SPY 5/20d momentum pair decides,
    and disagreement between them is neutral. Every branch states its basis in
    words, because the model has to be able to tell a computed `neutral` from
    a `neutral` that means "we had no signals today".
    """
    vixy = _number(regime_inputs.get("vixy_day_pct"))
    momentum = [
        _number(regime_inputs.get("spy_momentum_5d_pct")),
        _number(regime_inputs.get("spy_momentum_20d_pct")),
    ]
    known = [m for m in momentum if m is not None]

    vixy_note = (
        f"VIXY day move {vixy:+.2f}%"
        if vixy is not None
        else (
            "VIXY day move unavailable, so volatility is unknown today rather than calm"
        )
    )
    momentum_note = (
        "SPY momentum " + ", ".join(f"{m:+.2f}%" for m in known)
        if known
        else "SPY momentum unavailable"
    )

    if vixy is not None and vixy >= VIXY_SPIKE_PCT:
        call = "risk_off"
    elif not known:
        call = "neutral"
    elif all(m > 0 for m in known):
        call = "risk_on"
    elif all(m < 0 for m in known):
        call = "risk_off"
    elif vixy is not None and vixy <= VIXY_CALM_PCT:
        call = "risk_on"
    else:
        call = "neutral"

    return {
        "call": call,
        "vixy_day_pct": vixy,
        "spy_momentum_5d_pct": momentum[0],
        "spy_momentum_20d_pct": momentum[1],
        "basis": (
            f"{vixy_note}; {momentum_note}. Read from the VIXY day-percent change and "
            "SPY momentum only - never VIXY's absolute level."
        ),
    }


# ---------------------------------------------------------------------------
# Reading the verdicts back out
# ---------------------------------------------------------------------------
def verdict_by_ticker(payload: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Ticker -> verdict, uppercased. Phase 4c applies these to the order list
    in Python; `bot.agents.cio.vetoed_tickers` reads the same payload for the
    veto set specifically."""
    out: dict[str, dict[str, Any]] = {}
    for verdict in (payload or {}).get("verdicts", []) or []:
        ticker = str(verdict.get("ticker", "")).upper().strip()
        if ticker:
            out[ticker] = verdict
    return out


def risk_summary(payload: dict[str, Any] | None) -> str:
    """One line for the Firm Chat. Risk fails closed, so a None payload here
    means the session is already aborting - it still gets a sentence, because
    the Scribe records the aborted session."""
    if not payload:
        return "No risk verdict was recorded - the session was held."
    verdicts = payload.get("verdicts") or []
    counts = {action: 0 for action in ("approve", "downsize", "veto")}
    for verdict in verdicts:
        action = str(verdict.get("action", ""))
        if action in counts:
            counts[action] += 1
    return (
        f"Regime {payload.get('regime', 'unknown')}: {counts['approve']} approved, "
        f"{counts['downsize']} downsized, {counts['veto']} vetoed."
    )


def _as_equity_floats(series: Sequence[Any] | None) -> list[float]:
    """Alpaca's portfolio-history `equity` array is plain floats; a caller
    holding rows keyed by `equity`/`portfolio_value` is accepted too, so a
    shape mismatch in Phase 4c cannot silently degrade to 'no history'."""
    out: list[float] = []
    for point in series or []:
        if isinstance(point, dict):
            point = point.get("equity", point.get("portfolio_value"))
        value = _number(point)
        if value is not None:
            out.append(value)
    return out


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)
