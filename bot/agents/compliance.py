"""Compliance - agent 7, pure Python, zero tokens.

**This module is the single source of truth for the hard rules** (CLAUDE.md
invariant 1). It takes the CIO's final orders and emits the final *sized*
orders. The Trader never re-implements any of this; it places what Compliance
approved and nothing else. v2 enforced these rules inline inside
`execute_trades`, which is precisely how rule logic and execution logic drift
apart - and how v2's trade-count bug survived.

The seven numbered rules, cited by number in every check so the dashboard can
render APPROVED / DENIED (Rule 3) stamps:

1. **Long-only.** SELL is valid only for a ticker currently held. Never opens
   a short.
2. **Per-trade allocation <= 20%** of portfolio value. On a BUY this caps the
   notional; on a SELL `alloc_pct` means percent of the existing position, so
   this rule is what rejects an allocation that rounds to zero shares.
3. **Position <= 30% of portfolio value post-trade.**
4. **Valid, tradable US ticker** - both the assets endpoint and a live price.
5. **Sufficient available cash**, tracked across the session.
6. **<= 4 trades per session**, counting *executed* trades.
7. **No leveraged or inverse products** on a BUY (2x/3x, "Ultra", inverse,
   "Bear", "Short <index>" funds and ETNs). Added 2026-12-03 by the owner:
   leverage is how a small account goes into debt, and amplified daily-reset
   products are a game the firm cannot win. A SELL of one already held is
   always allowed - the rule must never trap the firm in a position. Fails
   closed: a BUY whose asset name cannot be read is denied.
   Rule 5 (cash, no borrowing) is the other half of "never go into debt".

Two v2 defects are fixed here rather than ported:

- **The trade-count bug.** `MAX_TRADES_PER_SESSION` sliced the proposal list
  *before* skipped trades were filtered out, so a rejected trade consumed one
  of the four slots. Rule 6 is now evaluated against the count of *approved*
  orders, so only trades that will actually be placed use a slot.
- **The stale-snapshot drift.** v2 computed concentration room against a
  `portfolio_value` captured before any of the session's fills, so a
  multi-trade session accumulated error. Here every rule is evaluated against
  live state: cash, share counts and marks are all updated after each approved
  order, and portfolio value is recomputed from them.

What Compliance still cannot know is the *fill* price - it runs before the
Trader. Sizing therefore uses the intended price, and the Trader records
intended-vs-actual so the slippage is visible rather than assumed away.

`rule_cited` names the rule that **governed the outcome**: the rule that
denied the order, or - on an approved order - the rule that resized it. It is
null only when an order was approved untouched, or was so malformed that no
numbered rule applies.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Sequence

from bot.allocation import SAFE_ALLOWLIST, SAFE_ORDER, norm_horizon, norm_sleeve

logger = logging.getLogger(__name__)

# CLAUDE.md: changing any of these seven limits requires a human. They are not
# configuration and must never be read from env.
MAX_TRADES_PER_SESSION = 4
MAX_ALLOCATION_PCT = 20.0
MAX_POSITION_PCT = 30.0

# A sell of "essentially everything" closes the position outright rather than
# leaving a 1-share stub behind. Ported from v2 deliberately.
SELL_ALL_THRESHOLD_PCT = 99.5

# The recomputed live portfolio value should track the broker's own number.
# More than this apart means something upstream is wrong (stale marks, a units
# mistake) and is worth a [warn] before it silently mis-sizes every order.
PORTFOLIO_VALUE_DIVERGENCE_WARN_PCT = 1.0

VALID_ACTIONS = ("BUY", "SELL")

# Rule 7. The name pattern is the primary test - Alpaca's asset names say
# "Bull 3X", "UltraPro", "Inverse", "Bear", "-1x". "Short" counts only when it
# is not short-*term*/-duration/-maturity (a short-term Treasury fund is not an
# inverse product). The ticker list is belt and braces for the most traded
# leveraged/inverse funds, so they are denied even if a name ever reads oddly.
_SAFE_AFTER_SHORT = (
    r"(term|duration|maturity|dated|treasury|bond|government|municipal|muni|income|"
    r"investment|fixed|ultra|t-?bill|high\s+yield|horizon)"
)
_LEVERAGED_NAME = re.compile(
    r"(?ix)"
    r"\b\d+(\.\d+)?x\b | -\d+(\.\d+)?x\b"                    # 2x, 3X, 1.5x, -1x
    r" | \bultrapro\b"                                          # ProShares UltraPro (3x)
    r" | \bultra\s*-?\s*short\b(?!\s*-?\s*" + _SAFE_AFTER_SHORT + r")"  # UltraShort X (-2x), not ultra-short bonds
    r" | \bproshares\b.*\bultra\b(?!\s*-?\s*(short|small|buffer)\b)"  # ProShares Ultra X (2x)
    r" | \binverse\b | \bleveraged\b | \bbear\b | \bdouble\s+short\b"
    r" | \bdaily\s+(\w+\s+){0,4}bull\b"
    r" | (?<!long/)(?<!long-)(?<!long\s)(?<!ultra)(?<!ultra-)(?<!ultra\s)"
    r"\bshort\b(?!\s*-?\s*" + _SAFE_AFTER_SHORT + r")"            # ProShares Short X (-1x)
)
KNOWN_LEVERAGED_OR_INVERSE = frozenset({
    "TQQQ", "SQQQ", "QLD", "QID", "PSQ", "UPRO", "SPXU", "SPXL", "SPXS", "SSO", "SDS", "SH",
    "SOXL", "SOXS", "USD", "SSG", "TNA", "TZA", "UWM", "TWM", "RWM", "LABU", "LABD", "FNGU", "FNGD",
    "TECL", "TECS", "FAS", "FAZ", "UDOW", "SDOW", "DOG", "DXD", "DDM", "UVXY", "SVXY", "SVIX", "UVIX",
    "TMF", "TMV", "TBT", "UBT", "BOIL", "KOLD", "UCO", "SCO", "NUGT", "DUST", "JNUG", "JDST",
    "NVDL", "NVDU", "NVDD", "NVDS", "TSLL", "TSLQ", "TSLS", "TSLT", "CONL", "MSTU", "MSTX", "MSTZ",
    "AMDL", "BITX", "BITI", "ETHU", "YINN", "YANG", "ERX", "ERY", "GUSH", "DRIP", "CURE", "DPST",
})


# Leveraged and inverse products are always funds or notes. Requiring one of
# these words keeps "Build-A-Bear Workshop" and "Ultra Clean Holdings" - real
# companies - out of a rule meant for "Bear 3X Shares" (found by scanning all
# 13.5k tradable names, 2026-12-03).
_FUND_WORDS = re.compile(r"(?i)\b(etf|etn|etns|etfs|fund|shares|trust|proshares|direxion|notes)\b")


def is_leveraged_or_inverse(ticker: str, name: str | None) -> bool:
    """Rule 7's test. Pure: the asset name comes from the injected namer."""
    if str(ticker).upper() in KNOWN_LEVERAGED_OR_INVERSE:
        return True
    if not name:
        return False
    return bool(_LEVERAGED_NAME.search(str(name))) and bool(_FUND_WORDS.search(str(name)))


_SAFE_LIST = ", ".join(SAFE_ORDER)
RULE8_SAFE = (f"rule 8: the safe sleeve holds T-bill/short-Treasury ETFs only ({_SAFE_LIST})")
RULE8_BRAKE = ("rule 8: drawdown brake is on - no tactical or speculative buys until the drawdown "
               "is under 10%")
RULE8_BROAD = "rule 8: while the brake is on, core and dividend buys must be an ETF or an S&P 500 name"


def rule8_denial(
    ticker: str, sleeve: str, *, brake_on: bool,
    broad_checker: Callable[[str], bool | None] | None,
) -> str | None:
    """Rule 8 (Phase 12, DECISIONS C13), owner-owned. Pure.

    The safe sleeve must mean safe, always. While the drawdown brake is on, the
    risky sleeves stop buying, and the steady sleeves may only buy broad names
    - the anti-mislabelling check: tagging a small cap `core` doesn't get it
    past the brake. Unknown broadness fails closed."""
    sleeve = norm_sleeve(sleeve)
    if sleeve == "safe" and ticker.upper() not in SAFE_ALLOWLIST:
        return RULE8_SAFE
    if not brake_on:
        return None
    if sleeve in ("tactical", "speculative"):
        return RULE8_BRAKE
    if sleeve in ("core", "dividend"):
        broad = broad_checker(ticker) if broad_checker is not None else None
        if broad is not True:
            return RULE8_BROAD
    return None


def check_retag(
    retag: dict[str, Any], *, brake_on: bool,
    broad_checker: Callable[[str], bool | None] | None,
) -> str | None:
    """Rule 8 for a re-tag without a trade. Re-tagging *into* a risky sleeve
    buys nothing, so only the safe allowlist and the brake's broadness check
    apply."""
    sleeve = norm_sleeve(retag.get("sleeve"))
    if sleeve in ("tactical", "speculative"):
        return None
    return rule8_denial(str(retag.get("ticker", "")).upper(), sleeve,
                        brake_on=brake_on, broad_checker=broad_checker)


@dataclass(frozen=True)
class SizedOrder:
    """What the Trader is allowed to place. Whole shares, already checked."""

    action: str
    ticker: str
    qty: int
    intended_price: float
    alloc_pct_requested: float
    alloc_pct_applied: float
    responds_to: str = ""
    # Present on SELLs so realized P/L can be computed from the *fill* price
    # rather than from the estimate, which is what v2 had to settle for.
    avg_entry_price: float | None = None
    # Phase 12: which sleeve and horizon this trade belongs to. Untagged is
    # `tactical`/`weeks`, the strictest reading (rule 8 and the brake).
    sleeve: str = "tactical"
    horizon: str = "weeks"

    @property
    def notional(self) -> float:
        return round(self.qty * self.intended_price, 2)


@dataclass(frozen=True)
class ComplianceCheck:
    """One pass/fail line. `to_dashboard()` is the exact shape
    schemas/dashboard.json's verdicts.compliance items require - that object
    is `additionalProperties: false`, so the richer fields stay here and the
    dashboard gets only the four it declares."""

    ticker: str
    approved: bool
    rule_cited: int | None
    detail: str
    action: str = ""
    alloc_pct_requested: float | None = None
    qty: int | None = None

    def to_dashboard(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker,
            "approved": self.approved,
            "rule_cited": self.rule_cited,
            "detail": self.detail,
        }


@dataclass
class ComplianceReport:
    orders: list[SizedOrder] = field(default_factory=list)
    checks: list[ComplianceCheck] = field(default_factory=list)
    portfolio_value: float = 0.0
    cash_remaining: float = 0.0

    @property
    def approved_count(self) -> int:
        return len(self.orders)

    def to_dashboard(self) -> list[dict[str, Any]]:
        return [c.to_dashboard() for c in self.checks]

    def summary(self) -> str:
        denied = [c for c in self.checks if not c.approved]
        return (
            f"{len(self.orders)} order(s) approved, {len(denied)} denied "
            f"({MAX_TRADES_PER_SESSION} max per session)."
        )


class _State:
    """Live portfolio state, advanced after every approved order.

    This is the fix for v2's accumulating error: rules 3 and 5 read from here,
    not from a snapshot taken before the session's first order.
    """

    def __init__(self, portfolio: dict[str, Any]) -> None:
        self.cash = float(portfolio.get("cash", 0.0) or 0.0)
        self.positions: dict[str, dict[str, float]] = {}
        for h in portfolio.get("holdings", []) or []:
            qty = float(h.get("quantity", 0.0) or 0.0)
            available = float(h.get("quantity_available", qty) or 0.0)
            mark = float(h.get("current_price") or 0.0)
            if not mark and qty:
                mark = float(h.get("current_value", 0.0) or 0.0) / qty
            self.positions[h["ticker"]] = {
                "qty": qty,
                "qty_available": available,
                "mark": mark,
                "avg_entry_price": float(h.get("avg_entry_price", 0.0) or 0.0),
            }

        broker_value = float(portfolio.get("portfolio_value", 0.0) or 0.0)
        self.broker_portfolio_value = broker_value
        live = self.portfolio_value
        if broker_value and abs(live - broker_value) / broker_value * 100 > PORTFOLIO_VALUE_DIVERGENCE_WARN_PCT:
            logger.warning(
                "[warn] live portfolio value %.2f diverges from the broker's %.2f by more "
                "than %.1f%%; rules 2/3 are sized against the live figure",
                live, broker_value, PORTFOLIO_VALUE_DIVERGENCE_WARN_PCT,
            )

    @property
    def portfolio_value(self) -> float:
        return self.cash + sum(p["qty"] * p["mark"] for p in self.positions.values())

    def held_qty(self, ticker: str) -> float:
        return self.positions.get(ticker, {}).get("qty", 0.0)

    def available_qty(self, ticker: str) -> float:
        position = self.positions.get(ticker)
        if not position:
            return 0.0
        return min(position["qty"], position["qty_available"])

    def position_value(self, ticker: str) -> float:
        position = self.positions.get(ticker)
        return position["qty"] * position["mark"] if position else 0.0

    def mark(self, ticker: str, price: float) -> None:
        """Re-mark a position to the price this session actually checked."""
        if ticker in self.positions:
            self.positions[ticker]["mark"] = price

    def apply(self, order: SizedOrder) -> None:
        value = order.qty * order.intended_price
        position = self.positions.setdefault(
            order.ticker,
            {"qty": 0.0, "qty_available": 0.0, "mark": order.intended_price, "avg_entry_price": 0.0},
        )
        if order.action == "BUY":
            self.cash -= value
            position["qty"] += order.qty
            position["qty_available"] += order.qty
        else:
            self.cash += value
            position["qty"] -= order.qty
            position["qty_available"] -= order.qty
        position["mark"] = order.intended_price


class Compliance:
    """Rule gate. Construct with the two lookups it needs and call `run`.

    `price_lookup` and `asset_checker` are injected rather than built here so
    the whole engine is exercisable offline - see `bot/datafeeds.py` for the
    production implementations.
    """

    name = "compliance"
    model = None  # pure Python: renders as a $0 badge on the dashboard

    def __init__(
        self,
        price_lookup: Callable[[str], float | None],
        asset_checker: Callable[[str], bool] | None = None,
        *,
        asset_namer: Callable[[str], str | None] | None = None,
        max_trades: int = MAX_TRADES_PER_SESSION,
        max_allocation_pct: float = MAX_ALLOCATION_PCT,
        max_position_pct: float = MAX_POSITION_PCT,
        brake_on: bool = False,
        broad_checker: Callable[[str], bool | None] | None = None,
    ) -> None:
        self.price_lookup = price_lookup
        # No checker means price availability alone stands in for rule 4. That
        # is v2's behavior and a strictly weaker check, so it is opt-out rather
        # than the default anyone gets by accident.
        self.asset_checker = asset_checker
        # Rule 7. Without a namer only the known-ticker list applies; with one,
        # an unreadable name on a BUY is a denial (fail closed).
        self.asset_namer = asset_namer
        self.max_trades = max_trades
        self.max_allocation_pct = max_allocation_pct
        self.max_position_pct = max_position_pct
        # Rule 8 (Phase 12): the drawdown brake's state, decided before the
        # session from the laptop-era peak (bot/allocation.py).
        self.brake_on = brake_on
        self.broad_checker = broad_checker

    def run(
        self, orders: Iterable[dict[str, Any]], portfolio: dict[str, Any]
    ) -> ComplianceReport:
        state = _State(portfolio)
        report = ComplianceReport()

        for raw in orders or []:
            check, sized = self._evaluate(raw, state, approved_so_far=len(report.orders))
            report.checks.append(check)
            if sized is not None:
                report.orders.append(sized)
                state.apply(sized)
                logger.info(
                    "[compliance] APPROVED %s %d x %s @ ~$%.2f (%s)",
                    sized.action, sized.qty, sized.ticker, sized.intended_price, check.detail,
                )
            else:
                logger.info(
                    "[compliance] DENIED %s (rule %s): %s",
                    check.ticker, check.rule_cited, check.detail,
                )

        report.portfolio_value = round(state.portfolio_value, 2)
        report.cash_remaining = round(state.cash, 2)
        return report

    # -- per-order evaluation ----------------------------------------------

    def _evaluate(
        self, raw: dict[str, Any], state: _State, *, approved_so_far: int
    ) -> tuple[ComplianceCheck, SizedOrder | None]:
        action = str(raw.get("action", "")).upper().strip()
        ticker = str(raw.get("ticker", "")).upper().strip()
        responds_to = str(raw.get("responds_to", ""))[:500]
        sleeve, horizon = norm_sleeve(raw.get("sleeve")), norm_horizon(raw.get("horizon"))

        try:
            alloc = float(raw.get("alloc_pct", 0))
        except (TypeError, ValueError):
            alloc = 0.0

        if action not in VALID_ACTIONS or not ticker or alloc <= 0:
            return _deny(
                ticker or "?", None,
                f"Malformed order: action={raw.get('action')!r} ticker={raw.get('ticker')!r} "
                f"alloc_pct={raw.get('alloc_pct')!r}.",
                action=action, alloc=alloc,
            ), None

        # Rule 6 first, and against APPROVED orders only. Evaluating it here
        # is what stops a denied order from consuming a slot - v2 sliced the
        # proposal list up front and lost trades to rejections.
        if approved_so_far >= self.max_trades:
            return _deny(
                ticker, 6,
                f"Session limit reached: {self.max_trades} trades already approved.",
                action=action, alloc=alloc,
            ), None

        # Rule 4 - a ticker we cannot price or cannot trade is not a ticker.
        if self.asset_checker is not None and not self.asset_checker(ticker):
            return _deny(
                ticker, 4, f"{ticker} is not a tradable US equity.", action=action, alloc=alloc
            ), None

        price = self.price_lookup(ticker)
        if price is None or price <= 0:
            return _deny(
                ticker, 4, f"No live price for {ticker}; cannot validate or size the order.",
                action=action, alloc=alloc,
            ), None

        # Rule 8 - before rule 7: during a drawdown the brake is the more useful
        # citation, and it needs no network lookup.
        if action == "BUY":
            denial = rule8_denial(ticker, sleeve, brake_on=self.brake_on, broad_checker=self.broad_checker)
            if denial:
                return _deny(ticker, 8, f"{ticker} ({sleeve}): {denial}.", action=action, alloc=alloc), None

        # Rule 7 - buys only: selling a leveraged product already held must
        # always be possible, or the rule would trap the firm in it.
        if action == "BUY":
            name: str | None = None
            if self.asset_namer is not None:
                name = self.asset_namer(ticker)
                if name is None:
                    return _deny(
                        ticker, 7,
                        f"Could not confirm {ticker} is not a leveraged or inverse product; "
                        "rule 7 fails closed.",
                        action=action, alloc=alloc,
                    ), None
            if is_leveraged_or_inverse(ticker, name):
                return _deny(
                    ticker, 7,
                    f"{ticker} is a leveraged or inverse product ({name or 'known list'}); "
                    "the firm never buys leverage.",
                    action=action, alloc=alloc,
                ), None

        state.mark(ticker, price)

        if action == "BUY":
            check, sized = self._evaluate_buy(ticker, alloc, price, responds_to, state)
        else:
            check, sized = self._evaluate_sell(ticker, alloc, price, responds_to, state)
        if sized is not None:
            sized = replace(sized, sleeve=sleeve, horizon=horizon)
        return check, sized

    def _evaluate_buy(
        self, ticker: str, alloc: float, price: float, responds_to: str, state: _State
    ) -> tuple[ComplianceCheck, SizedOrder | None]:
        portfolio_value = state.portfolio_value

        # Rule 2 - clamp rather than reject. An overshooting allocation is a
        # sizing opinion, not an attempt to break the rule, and clamping only
        # ever reduces exposure. The clamp is reported, never silent.
        applied_alloc = min(alloc, self.max_allocation_pct)
        alloc_budget = portfolio_value * applied_alloc / 100.0

        # Rule 3 - room left under the concentration cap, against the live
        # position value, marked at the price this order is being sized on.
        room = portfolio_value * self.max_position_pct / 100.0 - state.position_value(ticker)
        if room <= 0:
            return _deny(
                ticker, 3,
                f"{ticker} is already at or above the {self.max_position_pct:.0f}% "
                f"concentration cap (position ${state.position_value(ticker):,.2f} of "
                f"${portfolio_value:,.2f}).",
                action="BUY", alloc=alloc,
            ), None

        # Rule 5 - live cash, decremented by every order already approved.
        cash = max(state.cash, 0.0)

        # Whichever constraint is tightest is the rule that governed this
        # order, and therefore the rule the stamp cites.
        budget, binding_rule = min(
            ((alloc_budget, 2), (room, 3), (cash, 5)), key=lambda pair: pair[0]
        )

        qty = int(budget // price)
        if qty < 1:
            return _deny(
                ticker, binding_rule,
                f"Budget ${budget:,.2f} buys 0 whole shares of {ticker} at ${price:,.2f} "
                f"({_rule_name(binding_rule)}).",
                action="BUY", alloc=alloc,
            ), None

        detail = (
            f"BUY {qty} x {ticker} @ ~${price:,.2f} = ${qty * price:,.2f} "
            f"({qty * price / portfolio_value * 100:.1f}% of ${portfolio_value:,.2f})."
        )
        # Cite whichever rule actually determined the share count. If nothing
        # bound below the requested allocation, but the allocation itself was
        # clamped, rule 2 is the one that governed.
        if budget < alloc_budget:
            cited: int | None = binding_rule
        elif applied_alloc < alloc:
            cited = 2
        else:
            cited = None

        if applied_alloc < alloc:
            detail += f" Requested {alloc:.1f}%, capped at the {self.max_allocation_pct:.0f}% per-trade limit."
        if cited == 3:
            detail += f" Sized down to stay under the {self.max_position_pct:.0f}% concentration cap."
        elif cited == 5:
            detail += " Sized down to available cash."

        return (
            ComplianceCheck(
                ticker=ticker, approved=True, rule_cited=cited, detail=detail,
                action="BUY", alloc_pct_requested=alloc, qty=qty,
            ),
            SizedOrder(
                action="BUY", ticker=ticker, qty=qty, intended_price=price,
                alloc_pct_requested=alloc, alloc_pct_applied=applied_alloc,
                responds_to=responds_to,
            ),
        )

    def _evaluate_sell(
        self, ticker: str, alloc: float, price: float, responds_to: str, state: _State
    ) -> tuple[ComplianceCheck, SizedOrder | None]:
        # Rule 1 - long only. A SELL of something we do not hold is a short.
        available = state.available_qty(ticker)
        if state.held_qty(ticker) <= 0 or available <= 0:
            return _deny(
                ticker, 1,
                f"SELL {ticker} rejected: not held (shorting is forbidden).",
                action="SELL", alloc=alloc,
            ), None

        # Rule 2 - here alloc_pct is percent of the position, not of the book.
        applied_alloc = min(alloc, 100.0)
        qty = int(available) if applied_alloc >= SELL_ALL_THRESHOLD_PCT else int(available * applied_alloc / 100.0)
        qty = min(qty, int(available))

        if qty < 1:
            return _deny(
                ticker, 2,
                f"SELL {ticker} rejected: {alloc:.1f}% of {available:g} shares rounds to 0 whole shares.",
                action="SELL", alloc=alloc,
            ), None

        position = state.positions.get(ticker, {})
        detail = (
            f"SELL {qty} of {available:g} {ticker} @ ~${price:,.2f} = ${qty * price:,.2f}."
        )
        cited = 2 if applied_alloc < alloc else None
        if cited == 2:
            detail += f" Requested {alloc:.1f}% of the position, capped at 100%."

        return (
            ComplianceCheck(
                ticker=ticker, approved=True, rule_cited=cited, detail=detail,
                action="SELL", alloc_pct_requested=alloc, qty=qty,
            ),
            SizedOrder(
                action="SELL", ticker=ticker, qty=qty, intended_price=price,
                alloc_pct_requested=alloc, alloc_pct_applied=applied_alloc,
                responds_to=responds_to,
                avg_entry_price=position.get("avg_entry_price") or None,
            ),
        )


def _deny(
    ticker: str, rule: int | None, detail: str, *, action: str = "", alloc: float | None = None
) -> ComplianceCheck:
    return ComplianceCheck(
        ticker=ticker, approved=False, rule_cited=rule, detail=detail,
        action=action, alloc_pct_requested=alloc, qty=0,
    )


def _rule_name(rule: int) -> str:
    return {
        2: f"rule 2, the {MAX_ALLOCATION_PCT:.0f}% per-trade cap",
        3: f"rule 3, the {MAX_POSITION_PCT:.0f}% concentration cap",
        5: "rule 5, available cash",
        8: "rule 8, the drawdown brake and safe-sleeve allowlist",
    }.get(rule, f"rule {rule}")


def orders_from_payload(payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Pulls the order list out of a CIO `cio_orders` payload, tolerating the
    fail-open case where the payload is None or the key is absent. An empty
    list is a legitimate outcome - deciding to trade nothing is a decision."""
    if not payload:
        return []
    orders = payload.get("orders")
    return list(orders) if isinstance(orders, Sequence) and not isinstance(orders, str) else []
