"""Position reconciliation: the broker, the open theses and the fill log
must tell the same story (owner request R1, filed by the weekly review
2026-12-05).

Three records can drift apart, and each kind of drift has cost the firm
before it was caught:

- **orphan** - a position the broker holds with no open thesis. Nobody owns
  it, no floor guards it, and it drifts until someone notices.
- **stale_thesis** - an open thesis for a ticker the broker no longer holds.
  The firm then guards and sizes against a position that is not there.
- **unpriced_fill** - an order recorded as placed with no fill price. Until
  someone confirms it, the firm cannot know whether the trade happened.

Pure Python, zero tokens, and deterministic: the same inputs always render
the same text, because the result is part of the cached session block
(invariant 2). It never raises. A broken input degrades to fewer flags plus
a `[warn]`, never to an aborted session, because the check is advisory: the
broker remains the source of truth for what is held.
"""

from __future__ import annotations

import logging
from typing import Any, Sequence

logger = logging.getLogger(__name__)

# Fills before the laptop era are v2-migrated rows. Fifteen of them carry a
# null price because v2 never polled for fills, and that is history rather
# than drift, so they are not flagged.
FILLS_SINCE = "2026-11-30"

ORPHAN = "orphan"
STALE_THESIS = "stale_thesis"
UNPRICED_FILL = "unpriced_fill"


def reconcile(
    holdings: Sequence[dict[str, Any]],
    theses: dict[str, Any],
    trades: Sequence[dict[str, Any]],
    *,
    since: str = FILLS_SINCE,
) -> list[dict[str, Any]]:
    """Every disagreement between the three records, sorted by kind, then ticker."""
    try:
        return _reconcile(holdings, theses, trades, since=since)
    except Exception as exc:  # noqa: BLE001 - advisory check, must never block a session
        logger.warning("[warn] position reconciliation skipped: %s", exc)
        return []


def _reconcile(
    holdings: Sequence[dict[str, Any]],
    theses: dict[str, Any],
    trades: Sequence[dict[str, Any]],
    *,
    since: str,
) -> list[dict[str, Any]]:
    held = {
        str(h.get("ticker") or "").upper(): h
        for h in holdings or []
        if h.get("ticker") and _qty(h) != 0
    }
    open_theses = {str(t.get("ticker") or "").upper(): t for t in (theses or {}).get("open") or [] if t.get("ticker")}
    last_closed: dict[str, str] = {}
    for t in (theses or {}).get("archived") or []:
        ticker = str(t.get("ticker") or "").upper()
        closed = str(t.get("closed_date") or "")
        if ticker and closed >= last_closed.get(ticker, ""):
            last_closed[ticker] = closed

    flags: list[dict[str, Any]] = []
    for ticker in sorted(set(held) - set(open_theses)):
        qty = _qty(held[ticker])
        closed = last_closed.get(ticker)
        detail = (
            f"The broker holds {_fmt_qty(qty)} {ticker} shares, but its thesis was closed on {closed}. "
            "Either the exit did not fully fill or a later buy never recorded a thesis."
            if closed else
            f"The broker holds {_fmt_qty(qty)} {ticker} shares with no thesis on record. "
            "No floor guards this position."
        )
        flags.append({"kind": ORPHAN, "ticker": ticker, "detail": detail})

    for ticker in sorted(set(open_theses) - set(held)):
        opened = open_theses[ticker].get("opened_date") or "an unknown date"
        flags.append({
            "kind": STALE_THESIS, "ticker": ticker,
            "detail": f"An open thesis (opened {opened}) exists for {ticker}, but the broker holds no shares.",
        })

    unpriced = [
        t for t in trades or []
        if str(t.get("date") or "") >= since and t.get("fill_price") is None and t.get("ticker")
    ]
    for t in sorted(unpriced, key=lambda r: (str(r.get("ticker")).upper(), str(r.get("date")), str(r.get("session")))):
        flags.append({
            "kind": UNPRICED_FILL, "ticker": str(t.get("ticker")).upper(),
            "detail": (
                f"{t.get('action')} {t.get('qty')} {str(t.get('ticker')).upper()} at the "
                f"{t.get('date')} {t.get('session')} session was recorded as placed with no fill price. "
                "Check the broker's position before acting on it as filled."
            ),
        })

    order = {ORPHAN: 0, STALE_THESIS: 1, UNPRICED_FILL: 2}
    return sorted(flags, key=lambda f: (order[f["kind"]], f["ticker"]))


def render(flags: Sequence[dict[str, Any]]) -> str:
    """The text for the session block. When the records agree, it says so."""
    if not flags:
        return (
            "Clean: every broker position has an open thesis, every open thesis has shares "
            "behind it, and every recent recorded fill has a price."
        )
    lines = [
        f"{len(flags)} disagreement(s) between the broker, the theses and the fill log. "
        "The broker is the truth for what is held. Resolve each one this session: sell or "
        "write a thesis for an orphan, and do not size or guard against a stale thesis.",
    ]
    lines += [f"- [{f['kind']}] {f['detail']}" for f in flags]
    return "\n".join(lines)


def _qty(h: dict[str, Any]) -> float:
    for key in ("quantity", "qty"):
        try:
            if h.get(key) is not None:
                return float(h[key])
        except (TypeError, ValueError):
            continue
    return 1.0  # a holding row with no quantity is still a holding


def _fmt_qty(q: float) -> str:
    return str(int(q)) if float(q).is_integer() else f"{q:g}"
