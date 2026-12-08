"""Trader - agent 8, pure Python, zero tokens.

Places what Compliance approved. **It re-implements no rule logic at all**
(CLAUDE.md invariant 1): it receives `SizedOrder`s that are already whole
shares, already checked against all six rules, and already sized against live
cash. If a rule question arises here, the answer is that it belongs in
`bot/agents/compliance.py`.

Two things this file exists to get right:

**1. Slippage comes from the poll, not the submit.** `submit_order` returns
before the fill and its response carries no fill price, so intended-vs-actual
can only be read by polling `get_order_by_id` until the status is filled
(docs/LESSONS.md). The poll is bounded at 10 attempts x 3s; past that the
record gets `fill_price: null` and the session carries on. An unbounded poll
on an order that never fills burns the whole job timeout and the memory
commit - the thing the session exists to produce - never happens.

**2. The fuse.** `_may_submit()` is a code-level guard that has to agree with
the injected config *and* with the raw environment *and* with the client
itself before a single order is submitted. It deliberately reads `DRY_RUN`
from `os.environ` directly, defaulting to dry, which is the one narrow
exception to CLAUDE.md's "one os.environ read site" convention: the entire
point of this guard is to not trust the `Config` it was handed. See
docs/DECISIONS.md D6.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

from bot.agents.compliance import SizedOrder
from bot.clients import is_paper_trading_client

logger = logging.getLogger(__name__)

# docs/LESSONS.md: bound the poll. 10 x 3s is the ceiling v2's fixture capture
# already proved sufficient for a paper market order.
POLL_ATTEMPTS = 10
POLL_INTERVAL_SECONDS = 3

FILLED = "filled"
PARTIALLY_FILLED = "partially_filled"
# Statuses that mean this order will never fill. Polling one of these to the
# full 30 seconds would be waiting for something that has already finished.
TERMINAL_UNFILLED = frozenset({
    "canceled", "cancelled", "expired", "rejected", "suspended", "stopped", "done_for_day",
})

STATUS_DRY_RUN = "skipped_dry_run"
STATUS_SUBMIT_FAILED = "submit_failed"
STATUS_POLL_TIMEOUT = "poll_timeout"

# The exact keys schemas/dashboard.json's trade object allows. It is
# `additionalProperties: false`, so the blotter's richer record is projected
# down to these before the Scribe writes it.
_DASHBOARD_TRADE_KEYS = (
    "date", "session", "ticker", "action", "qty", "intended_price",
    "fill_price", "slippage_pct", "conviction", "thesis", "realized_pl_pct",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Trader:
    name = "trader"
    model = None  # pure Python: renders as a $0 badge on the dashboard

    def __init__(
        self,
        trading_client: Any,
        *,
        dry_run: bool,
        session: str,
        poll_attempts: int = POLL_ATTEMPTS,
        poll_interval_seconds: float = POLL_INTERVAL_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.trading_client = trading_client
        self.dry_run = dry_run
        self.session = session
        self.poll_attempts = poll_attempts
        self.poll_interval_seconds = poll_interval_seconds
        self.sleep = sleep
        self.clock = clock

    # -- the fuse ----------------------------------------------------------

    def _may_submit(self) -> tuple[bool, str]:
        """Four independent conditions, all of which must hold. Any one of
        them being wrong is enough to stop an order, which is the point: this
        survives someone misconfiguring the other three."""
        if self.dry_run:
            return False, "dry_run=True was passed to the Trader"
        if os.environ.get("DRY_RUN", "1") != "0":
            # Defaults to dry. An unset DRY_RUN means "we do not know", and
            # not knowing must never mean "trade".
            return False, "DRY_RUN is not explicitly '0' in the environment"
        if not os.environ.get("ALPACA_API_KEY"):
            return False, "ALPACA_API_KEY is absent from the environment"
        if not is_paper_trading_client(self.trading_client):
            return False, "the trading client is not a confirmed paper client"
        return True, ""

    # -- execution ---------------------------------------------------------

    def execute(self, orders: Sequence[SizedOrder]) -> list[dict[str, Any]]:
        """Places every approved order and returns one blotter record each.

        Records are produced for skipped and failed orders too - the session
        transcript should show what was decided, not only what filled - and
        each carries `placed` so only real fills reach the dashboard blotter.
        """
        may_submit, reason = self._may_submit()
        if not may_submit and orders:
            logger.warning(
                "[trader] not submitting %d approved order(s): %s", len(orders), reason
            )

        records = []
        for order in orders:
            if not may_submit:
                records.append(self._record(order, status=STATUS_DRY_RUN, placed=False))
                continue
            records.append(self._place(order))
        return records

    def _place(self, order: SizedOrder) -> dict[str, Any]:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest

        try:
            submitted = self.trading_client.submit_order(MarketOrderRequest(
                symbol=order.ticker,
                qty=order.qty,
                side=OrderSide.BUY if order.action == "BUY" else OrderSide.SELL,
                time_in_force=TimeInForce.DAY,
            ))
        except Exception as exc:
            # One broken order must not cost the session its other fills, nor
            # the memory commit at the end of it.
            logger.error("[error] %s %s failed to submit: %s", order.action, order.ticker, exc)
            return self._record(order, status=STATUS_SUBMIT_FAILED, placed=False, error=str(exc))

        order_id = getattr(submitted, "id", None)
        logger.info(
            "[trader] submitted %s %d x %s @ ~$%.2f (order %s)",
            order.action, order.qty, order.ticker, order.intended_price, order_id,
        )

        fill_price, filled_qty, status = self._poll_for_fill(order_id)
        return self._record(
            order, status=status, placed=True, order_id=str(order_id) if order_id else None,
            fill_price=fill_price, filled_qty=filled_qty,
        )

    def _poll_for_fill(self, order_id: Any) -> tuple[float | None, float | None, str]:
        """Polls until filled, terminal, or the attempt budget runs out.

        Returns `(fill_price, filled_qty, status)`. A null fill price after the
        budget is spent is a normal outcome, not an error - the dashboard
        renders it as a dash.
        """
        if order_id is None:
            return None, None, STATUS_POLL_TIMEOUT

        last_status = "unknown"
        # The last order state actually observed. Kept separate from the
        # per-attempt result so a transient error on the final poll cannot
        # discard nine successful observations of a real partial fill.
        last_seen: Any = None
        for attempt in range(1, self.poll_attempts + 1):
            try:
                current = self.trading_client.get_order_by_id(order_id)
            except Exception as exc:
                logger.warning("[warn] poll %d for order %s failed: %s", attempt, order_id, exc)
                current = None

            if current is not None:
                last_seen = current
                last_status = _status_of(current)
                if last_status == FILLED:
                    return _as_float(getattr(current, "filled_avg_price", None)), \
                        _as_float(getattr(current, "filled_qty", None)), FILLED
                if last_status in TERMINAL_UNFILLED:
                    logger.warning(
                        "[warn] order %s ended %s without filling", order_id, last_status
                    )
                    return None, None, last_status

            if attempt < self.poll_attempts:
                self.sleep(self.poll_interval_seconds)

        # Out of attempts. A partial fill still bought real shares at a real
        # price, so record what actually happened rather than discarding it.
        if last_seen is not None and last_status == PARTIALLY_FILLED:
            partial_qty = _as_float(getattr(last_seen, "filled_qty", None))
            if partial_qty:
                logger.warning(
                    "[warn] order %s only partially filled (%s shares) within %ds",
                    order_id, partial_qty, self.poll_attempts * self.poll_interval_seconds,
                )
                return _as_float(getattr(last_seen, "filled_avg_price", None)), partial_qty, PARTIALLY_FILLED

        logger.warning(
            "[warn] order %s did not fill within %d attempts x %ss; recording fill_price=None "
            "and continuing", order_id, self.poll_attempts, self.poll_interval_seconds,
        )
        return None, None, STATUS_POLL_TIMEOUT

    # -- record ------------------------------------------------------------

    def _record(
        self,
        order: SizedOrder,
        *,
        status: str,
        placed: bool,
        order_id: str | None = None,
        fill_price: float | None = None,
        filled_qty: float | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        now = self.clock()
        qty = int(filled_qty) if filled_qty else order.qty
        slippage = _slippage_pct(order.intended_price, fill_price)

        return {
            "date": now.strftime("%Y-%m-%d"),
            "timestamp": now.isoformat(),
            "session": self.session,
            "ticker": order.ticker,
            "action": order.action,
            "qty": qty,
            "intended_price": round(order.intended_price, 2),
            "fill_price": round(fill_price, 4) if fill_price is not None else None,
            "slippage_pct": slippage,
            "notional": round(qty * (fill_price or order.intended_price), 2),
            "realized_pl_pct": _realized_pl_pct(order, fill_price, status=status, placed=placed),
            # Filled in by Phase 4c from the CIO's proposal for this ticker;
            # the orders contract carries no thesis of its own.
            "thesis": None,
            "conviction": None,
            "responds_to": order.responds_to,
            "sleeve": order.sleeve,
            "horizon": order.horizon,
            "order_id": order_id,
            "status": status,
            "placed": placed,
            "error": error,
        }


def to_dashboard_trades(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Projects blotter records down to schemas/dashboard.json's trade shape.

    Only orders that reached the market and were not refused by it appear. A
    dry run, a failed submission, and a rejected or canceled order all belong
    in the transcript, never in a blotter that claims to be a record of
    trades. A *timed-out* order does belong here - it is live and will
    probably fill - which is why the schema documents `fill_price: null` as a
    dash rather than as an error.
    """
    return [
        {key: record.get(key) for key in _DASHBOARD_TRADE_KEYS}
        for record in records
        if record.get("placed") and record.get("status") not in TERMINAL_UNFILLED
    ]


def _status_of(order: Any) -> str:
    status = getattr(order, "status", "")
    status = getattr(status, "value", status)  # OrderStatus enum or plain str
    return str(status or "").lower()


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _slippage_pct(intended: float, fill: float | None) -> float | None:
    """Signed percent difference of the fill from the intended price.

    Sign is left raw rather than flipped for SELLs: positive means the fill
    printed above the intended price, which is bad on a buy and good on a
    sale. One consistent definition beats a helpful one that has to be
    remembered.
    """
    if fill is None or not intended:
        return None
    return round((fill - intended) / intended * 100, 4)


def _realized_pl_pct(
    order: SizedOrder, fill_price: float | None, *, status: str, placed: bool
) -> float | None:
    """Realized P/L on a SELL, from the fill price when the poll got one.

    v2 could only ever record this against the estimated price, because it
    never polled. Falling back to the intended price is still right for a
    timed-out poll - the order is live and will probably fill - but **not**
    for an order that was never sent or that ended rejected/canceled. There is
    no realized return on a trade that did not happen, and this number
    eventually reaches the permanent track record.
    """
    if order.action != "SELL" or not order.avg_entry_price:
        return None
    if not placed or status in TERMINAL_UNFILLED:
        return None
    exit_price = fill_price if fill_price is not None else order.intended_price
    return round((exit_price - order.avg_entry_price) / order.avg_entry_price * 100, 2)
