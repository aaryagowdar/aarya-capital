"""theses.json - the firm's closed loop (PLAN.md section 4, DECISIONS D4).

Every BUY that fills creates a thesis. Every close session checks the open
theses against their invalidation level. Every full exit archives one with the
outcome it actually produced. The Grader then grades decisions against what
happened rather than against the blotter alone.

Three things here are load-bearing beyond "keep a JSON file up to date":

**1. An invalidation that cannot be parsed is its own state, never "not
triggered".** `invalidation` is free text - `schemas/cio_proposals.json` asks
for "the specific, checkable condition under which this thesis is wrong" and
gets a sentence back. Roughly half of the real ones this firm has written carry
a dollar level this module can check; the rest say things like "if Microsoft
guides capex down", which no code can evaluate. Reporting those as un-breached
would be the same mistake `docs/LESSONS.md` records three times over - a null
rendered as a zero, an unknown regime rendered as calm - except here it would
read as "this thesis is working". They are collected and stated as uncheckable
instead, which is also the only honest measure of how well the CIO is following
its own instruction to write checkable invalidations.

**2. The parser declines rather than guesses.** It requires a `$` amount after
an explicit direction word. Measured against all 17 invalidations the live CIO
has written to date it parses 8, and every one of the 9 it refuses is refused
correctly - six carry no price at all ("Microsoft guiding capex down"), one
prices a move it cannot resolve ("closes below $63.68 by more than 3%"), and
GILD's "if the position weight falls below 20%" is a portfolio weight rather
than a price. That last one is the argument for requiring the dollar sign: a
parser that accepted bare numbers would have silently installed a $20 floor
under a $148 stock and then reported it, forever, as un-breached. A missed
check costs a flag. A wrong check costs a false accusation of trading past an
invalidation, which is the most serious thing this file says about the CIO.

**3. `outcome` is arithmetic, not a judgment.** `schemas/theses.json` calls it
"the Grader's input", so Python decides it before the Grader ever sees it.
`held_past_invalidation` is an accusation and it should fall out of two dates,
not out of a model's reading of the day.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from bot.agents.trader import TERMINAL_UNFILLED
from bot.allocation import STALE_AFTER_DAYS, norm_horizon, norm_sleeve, review_by

logger = logging.getLogger(__name__)

# The four values schemas/theses.json allows for `outcome`.
THESIS_PLAYED_OUT = "thesis_played_out"
INVALIDATION_HIT = "invalidation_hit"
HELD_PAST_INVALIDATION = "held_past_invalidation"
CLOSED_FOR_OTHER_REASONS = "closed_for_other_reasons"

FLOOR = "floor"
CEILING = "ceiling"

# Share-count slack when deciding whether a SELL closed the position outright.
# Alpaca reports whole shares for equities; this absorbs float noise only, and
# is deliberately far tighter than Compliance's 99.5% SELL_ALL_THRESHOLD_PCT,
# which answers a different question (how much of a position an alloc_pct
# means) than this one (did the position actually go to zero).
FULL_EXIT_TOLERANCE_SHARES = 0.01

# Direction words, longest first so "breaks below" is matched before "below".
_FLOOR_WORDS = (
    "closes back below", "closes below", "closing below", "breaks below",
    "breaks down through", "falls below", "drops below", "closes under",
    "closing under", "falls under", "below", "under", "beneath",
)
_CEILING_WORDS = (
    "closes above", "closing above", "breaks above", "rises above",
    "climbs above", "climbs past", "closes over", "exceeds", "above", "over",
)

_MONEY = re.compile(r"\$\s*(\d[\d,]*(?:\.\d+)?)")
# A percent that MODIFIES the level rather than describing it, which in
# practice means the preposition "by": "closes below $63.68 by more than 3%"
# puts the real level 3% under the number written, and guessing which was meant
# risks a false accusation, so the parse declines. The test is deliberately
# narrow. "closes below $205, roughly 9% off today's price" and "below $330
# (roughly 5% below the current $348.04 print)" are appositives - the CIO
# restating the same level in other units - and both parse, as they should.
_TRAILING_PERCENT = re.compile(
    r"^\s*by\s+(?:more than\s+|at least\s+|about\s+|roughly\s+)?\d+(?:\.\d+)?\s*%"
)
# A percent move measured from the entry price. No live invalidation has used
# this form yet; it is accepted because it is unambiguous when the text
# actually anchors it to the entry, and refused otherwise - which is what
# keeps "revenue growth below 15%" from becoming a price level.
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_ENTRY_ANCHOR = re.compile(r"\b(?:from|below|under|off|above|over)\s+(?:the\s+|our\s+)?(?:entry|cost)\b")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------
def empty_theses() -> dict[str, Any]:
    """A fresh record. `last_updated` is filled in on write, not here, so this
    stays a pure function and callers can compare against it."""
    return {"open": [], "archived": [], "last_updated": ""}


def load_theses(path: Path) -> dict[str, Any]:
    """The thesis record, or an empty one. Never raises.

    Same contract as `bot.pipeline.load_json_list`, which cannot be reused
    because that returns a list and this file is an object: a corrupt or absent
    memory file degrades the briefing, it does not stop the session.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty_theses()
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
        logger.warning("[warn] %s could not be read: %s", path, exc)
        return empty_theses()

    if not isinstance(payload, dict):
        logger.warning("[warn] %s is not an object; starting from an empty record", path)
        return empty_theses()

    return {
        "open": [row for row in payload.get("open") or [] if isinstance(row, dict)],
        "archived": [row for row in payload.get("archived") or [] if isinstance(row, dict)],
        "last_updated": str(payload.get("last_updated") or ""),
    }


def write_theses(
    path: Path,
    theses: dict[str, Any],
    *,
    persist: bool = True,
    now: Any = _utcnow,
) -> dict[str, Any]:
    """Stamps and writes the record, returning it either way.

    `persist=False` mirrors `write_cost_ledger`: the caller still needs the
    updated structure, but a fixture run's theses are canned agent output and
    must never enter the firm's memory.
    """
    stamped = {
        "open": list(theses.get("open") or []),
        "archived": list(theses.get("archived") or []),
        "last_updated": now().isoformat(),
    }
    if persist:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(stamped, indent=2), encoding="utf-8")
    return stamped


# ---------------------------------------------------------------------------
# Parsing an invalidation
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class InvalidationLevel:
    """A mechanically checkable price condition extracted from prose."""

    level: float
    direction: str  # FLOOR or CEILING
    matched: str  # the phrase it came from, so a human can audit the parse

    def is_breached(self, price: float) -> bool:
        return price <= self.level if self.direction == FLOOR else price >= self.level

    def describe(self) -> str:
        side = "floor" if self.direction == FLOOR else "ceiling"
        return f"{side} at ${self.level:,.2f}"


def parse_invalidation(text: Any) -> InvalidationLevel | None:
    """The first `$` amount after an explicit direction word, or `None`.

    `None` means "this cannot be checked", which is a real answer and is
    rendered as one. It never means "not breached".

    Requiring the dollar sign is the whole safety property. Bare numbers in
    these sentences are far more often percentages, momentum readings and
    52-week counts than they are prices, and a bare-number parse installs a
    silent, wrong level that can only surface as a false accusation later.
    """
    # A fast path only: `_MONEY` is what actually requires the dollar sign, so
    # deleting this line changes nothing. Verified by mutation - it is here to
    # state the rule where a reader looks first, not to enforce it.
    if not isinstance(text, str) or "$" not in text:
        return None
    lowered = text.lower()

    best: tuple[int, str] | None = None
    for direction, words in ((FLOOR, _FLOOR_WORDS), (CEILING, _CEILING_WORDS)):
        for word in words:
            position = lowered.find(word)
            if position != -1 and (best is None or position < best[0]):
                best = (position, direction)
    if best is None:
        return None

    position, direction = best
    match = _MONEY.search(text, position)
    if match is None:
        return None

    tail = text[match.end():]
    if _TRAILING_PERCENT.match(tail):
        logger.info(
            "[theses] declining to parse an invalidation whose level carries a percent "
            "qualifier - the level is ambiguous and a wrong one is worse than none: %r", text,
        )
        return None

    try:
        level = float(match.group(1).replace(",", ""))
    except ValueError:  # pragma: no cover - the regex cannot produce this
        return None
    if level <= 0:
        return None

    start = max(0, position - 8)
    return InvalidationLevel(
        level=level, direction=direction, matched=text[start:match.end()].strip()
    )


def parse_percent_from_entry(text: Any, entry_price: float | None) -> InvalidationLevel | None:
    """A percent move measured from the entry price, when the text says so.

    Accepted only when an entry anchor is present ("falls 10% from entry"). A
    percent with no anchor is refused, because the live CIO writes percentages
    about portfolio weight, momentum and distance from a 52-week high far more
    often than about a price stop.
    """
    if not isinstance(text, str) or not entry_price or entry_price <= 0:
        return None
    lowered = text.lower()
    if not _ENTRY_ANCHOR.search(lowered):
        return None
    match = _PERCENT.search(lowered)
    if match is None:
        return None

    try:
        pct = float(match.group(1))
    except ValueError:  # pragma: no cover
        return None
    if pct <= 0 or pct >= 100:
        return None

    before = lowered[: match.start()]
    direction = CEILING if any(w in before for w in ("above", "over", "rises", "gains")) else FLOOR
    level = entry_price * (1 - pct / 100) if direction == FLOOR else entry_price * (1 + pct / 100)
    return InvalidationLevel(level=level, direction=direction, matched=match.group(0))


def invalidation_level(thesis: dict[str, Any]) -> InvalidationLevel | None:
    """The checkable level for one open thesis, by either recognized form."""
    text = thesis.get("invalidation")
    return parse_invalidation(text) or parse_percent_from_entry(
        text, _as_price(thesis.get("entry_price"))
    )


# ---------------------------------------------------------------------------
# Checking (every close session)
# ---------------------------------------------------------------------------
def check_open_theses(
    theses: dict[str, Any], prices: dict[str, float], today: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Flags open theses whose invalidation has fired. Returns the updated
    record and the ones that fired **for the first time today**.

    `invalidation_triggered` is sticky: it records the date the condition first
    fired and is never cleared. A thesis that breached and then recovered still
    breached, and clearing the flag would hide the one event the CIO has to
    answer for. Current price is reported alongside it so the reader can see
    that a recovery happened rather than being told the breach did not.
    """
    updated: list[dict[str, Any]] = []
    newly_fired: list[dict[str, Any]] = []

    for thesis in theses.get("open") or []:
        ticker = str(thesis.get("ticker", "")).upper()
        level = invalidation_level(thesis)
        price = _as_price(prices.get(ticker))

        if thesis.get("invalidation_triggered") or level is None or price is None:
            updated.append(thesis)
            continue

        if level.is_breached(price):
            thesis = {**thesis, "invalidation_triggered": today}
            newly_fired.append(thesis)
            logger.warning(
                "[warn] %s invalidation fired: last $%.2f against its %s",
                ticker, price, level.describe(),
            )
        updated.append(thesis)

    return {**theses, "open": updated}, newly_fired


# ---------------------------------------------------------------------------
# The lifecycle
# ---------------------------------------------------------------------------
def classify_outcome(
    thesis: dict[str, Any], closed_date: str, realized_pl_pct: float | None
) -> str:
    """Which of the four schema outcomes this closure was.

    Deliberately mechanical. `thesis_played_out` keys off the sign of realized
    P/L, so it means "made money with no invalidation fired" and not "the
    reasoning was sound" - the Grader's prompt is told so explicitly, because a
    label read as a verdict would grade luck.
    """
    triggered = str(thesis.get("invalidation_triggered") or "")
    if triggered:
        return HELD_PAST_INVALIDATION if closed_date > triggered else INVALIDATION_HIT
    if isinstance(realized_pl_pct, (int, float)) and not isinstance(realized_pl_pct, bool):
        if realized_pl_pct > 0:
            return THESIS_PLAYED_OUT
    return CLOSED_FOR_OTHER_REASONS


def apply_session(
    theses: dict[str, Any],
    *,
    blotter: Sequence[dict[str, Any]],
    proposals_payload: dict[str, Any] | None,
    challenger_payload: dict[str, Any] | None,
    held_qty: dict[str, float],
    date: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Creates, supersedes and archives against what actually traded.

    Returns the updated record and the theses archived this session, which the
    Grader reads as the session's closed loop.

    `held_qty` is the **pre-trade** share count per ticker, which is what makes
    a full exit distinguishable from a trim: a SELL of 15% of a position closes
    nothing, and archiving it would file an exit for a position the firm still
    holds.
    """
    open_by_ticker = {
        str(t.get("ticker", "")).upper(): t for t in theses.get("open") or [] if t.get("ticker")
    }
    proposals = _by_ticker((proposals_payload or {}).get("proposals"))
    concerns = _concern_by_ticker(challenger_payload)
    archived: list[dict[str, Any]] = []

    for record in _executed(blotter):
        ticker = str(record.get("ticker", "")).upper()
        action = str(record.get("action", "")).upper()
        if not ticker:
            continue

        if action == "BUY":
            created = _open_thesis(record, proposals.get(ticker), concerns.get(ticker), date)
            if created is None:
                continue
            if ticker in open_by_ticker:
                # The newest BUY supersedes the old thesis rather than sitting
                # beside it. The invalidation is the operative control and the
                # firm must be checked against the one it currently stands
                # behind, never a stale one. The old row is dropped rather than
                # archived - nothing was sold, and writing an exit price would
                # be inventing a sale (DECISIONS).
                logger.info(
                    "[theses] %s already had an open thesis; the new BUY supersedes it", ticker
                )
                old = open_by_ticker[ticker]
                history = list(old.get("retag_history") or [])
                old_sleeve = norm_sleeve(old.get("sleeve"))
                if old_sleeve != created["sleeve"]:
                    # A sleeve never changes silently (Phase 12 review M4).
                    history.append({"date": date, "from": old_sleeve, "to": created["sleeve"],
                                    "horizon": created["horizon"], "reason": "a new BUY superseded the thesis"})
                if history:
                    created["retag_history"] = history
            open_by_ticker[ticker] = created

        elif action == "SELL":
            existing = open_by_ticker.get(ticker)
            if existing is None:
                logger.info("[theses] sold %s with no open thesis on record", ticker)
                continue
            if not _is_full_exit(record, held_qty.get(ticker)):
                logger.info(
                    "[theses] %s was trimmed, not closed; its thesis stays open", ticker
                )
                continue
            closed = _archive(existing, record, date)
            if closed is None:
                continue
            archived.append(closed)
            open_by_ticker.pop(ticker, None)

    return (
        {
            **theses,
            "open": [open_by_ticker[t] for t in sorted(open_by_ticker)],
            "archived": list(theses.get("archived") or []) + archived,
        },
        archived,
    )


def apply_retags(
    theses: dict[str, Any],
    retags: Sequence[dict[str, Any]] | None,
    *,
    date: str,
    check: Callable[[dict[str, Any]], str | None],
) -> tuple[dict[str, Any], list[str]]:
    """Re-tags held positions without a trade (Phase 12). `check` is Compliance
    rule 8 for re-tags and returns a denial reason or None. Every change is
    kept on the thesis's `retag_history`; the weekly Reviewer reads it."""
    notes: list[str] = []
    open_rows = [dict(t) for t in theses.get("open") or []]
    by_ticker = {str(t.get("ticker", "")).upper(): t for t in open_rows}
    for raw in retags or []:
        if not isinstance(raw, dict):
            continue
        ticker = str(raw.get("ticker", "")).upper().strip()
        retag = {"ticker": ticker, "sleeve": norm_sleeve(raw.get("sleeve")),
                 "horizon": norm_horizon(raw.get("horizon")), "reason": str(raw.get("reason", ""))[:300]}
        thesis = by_ticker.get(ticker)
        if thesis is None:
            notes.append(f"{ticker}: re-tag ignored - no open thesis to re-tag.")
            continue
        denial = check(retag)
        if denial:
            notes.append(f"{ticker}: re-tag to {retag['sleeve']} denied - {denial}")
            continue
        old = norm_sleeve(thesis.get("sleeve"))
        thesis["retag_history"] = list(thesis.get("retag_history") or []) + [
            {"date": date, "from": old, "to": retag["sleeve"], "horizon": retag["horizon"],
             "reason": retag["reason"]}]
        thesis["sleeve"], thesis["horizon"] = retag["sleeve"], retag["horizon"]
        thesis["review_by"] = review_by(date, retag["horizon"])
        notes.append(f"{ticker}: re-tagged {old} -> {retag['sleeve']} ({retag['horizon']}).")
    return {**theses, "open": open_rows}, notes


def due_reviews(theses: dict[str, Any], date: str) -> list[dict[str, Any]]:
    """Open theses whose review-by date has passed; `stale` past 14 days."""
    from datetime import date as _d, timedelta

    today = _d.fromisoformat(date[:10])
    out = []
    for t in theses.get("open") or []:
        rb = str(t.get("review_by") or "")[:10]
        if not rb:
            continue
        try:
            when = _d.fromisoformat(rb)
        except ValueError:
            continue
        if when <= today:
            out.append({"ticker": str(t.get("ticker", "")).upper(), "review_by": rb,
                        "stale": today - when > timedelta(days=STALE_AFTER_DAYS)})
    return sorted(out, key=lambda d: d["ticker"])


def _executed(blotter: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Orders that reached the market and were not refused by it - the same
    predicate `to_dashboard_trades` applies, so a thesis is created on exactly
    the trades that reach `data/trades.json` and never on a dry run, a failed
    submission or a rejected order."""
    return [
        r for r in blotter
        if r.get("placed") and r.get("status") not in TERMINAL_UNFILLED
    ]


def _open_thesis(
    record: dict[str, Any],
    proposal: dict[str, Any] | None,
    concern: int | None,
    date: str,
) -> dict[str, Any] | None:
    """One open thesis, or None when there is nothing honest to write.

    `entry_price` falls back to the intended price when the fill poll timed
    out, matching the Trader's own rule. With neither, the schema's
    `exclusiveMinimum: 0` cannot be satisfied and no thesis is written -
    a zero entry price would corrupt every outcome computed from it.
    """
    ticker = str(record.get("ticker", "")).upper()
    entry = _as_price(record.get("fill_price")) or _as_price(record.get("intended_price"))
    if entry is None:
        logger.warning(
            "[warn] no usable entry price for %s; no thesis recorded for this buy", ticker
        )
        return None

    proposal = proposal or {}
    thesis_text = str(proposal.get("thesis") or record.get("thesis") or "").strip()
    invalidation = str(proposal.get("invalidation") or "").strip()
    conviction = _as_conviction(proposal.get("conviction_1to10") or record.get("conviction"))
    sleeve = norm_sleeve(record.get("sleeve") or proposal.get("sleeve"))
    horizon = norm_horizon(record.get("horizon") or proposal.get("horizon"))

    if not thesis_text or not invalidation:
        logger.warning(
            "[warn] %s bought without a thesis or an invalidation on record; not tracked", ticker
        )
        return None

    return {
        "ticker": ticker,
        "opened_date": date,
        "entry_price": entry,
        "thesis": thesis_text,
        "invalidation": invalidation,
        "conviction": conviction,
        "challenger_concern": concern,
        "invalidation_triggered": None,
        # Phase 12. The order record (what Compliance actually approved) wins
        # over the proposal, because the CIO may re-tag on its final call.
        "sleeve": sleeve,
        "horizon": horizon,
        "review_by": review_by(date, horizon),
    }


def _archive(
    thesis: dict[str, Any], record: dict[str, Any], date: str
) -> dict[str, Any] | None:
    """The closed thesis, with the outcome the trade actually produced."""
    exit_price = _as_price(record.get("fill_price")) or _as_price(record.get("intended_price"))
    if exit_price is None:
        logger.warning(
            "[warn] %s closed with no usable exit price; its thesis stays open rather "
            "than being archived against a price that does not exist", thesis.get("ticker"),
        )
        return None

    realized = record.get("realized_pl_pct")
    realized = float(realized) if isinstance(realized, (int, float)) and not isinstance(realized, bool) else None

    return {
        "ticker": str(thesis.get("ticker", "")).upper(),
        "opened_date": str(thesis.get("opened_date", "")),
        "closed_date": date,
        "entry_price": float(thesis.get("entry_price", 0.0)),
        "exit_price": exit_price,
        # The schema requires a number. A fill the poll never saw leaves the
        # firm without one, and 0.0 would read as "broke even" - so the trade
        # is archived at its honest arithmetic instead: price change from entry.
        "realized_pl_pct": realized if realized is not None else _pl_from_prices(thesis, exit_price),
        "thesis": str(thesis.get("thesis", "")),
        "invalidation": str(thesis.get("invalidation", "")),
        "conviction": _as_conviction(thesis.get("conviction")),
        "challenger_concern": _as_concern(thesis.get("challenger_concern")),
        "outcome": classify_outcome(thesis, date, realized),
        "sleeve": norm_sleeve(thesis.get("sleeve")),
        "horizon": norm_horizon(thesis.get("horizon")),
    }


def _pl_from_prices(thesis: dict[str, Any], exit_price: float) -> float:
    entry = _as_price(thesis.get("entry_price"))
    if entry is None:
        return 0.0
    return round((exit_price - entry) / entry * 100, 4)


def _is_full_exit(record: dict[str, Any], held: float | None) -> bool:
    """Did this SELL close the position outright?

    An unknown pre-trade holding is treated as **not** a full exit. Archiving a
    thesis is irreversible in the record, and the cost of being wrong is
    asymmetric: a missed archive is picked up on the next real exit, while a
    premature one files an outcome for a position the firm still holds.
    """
    sold = _as_price(record.get("qty"))
    if sold is None or held is None or held <= 0:
        return False
    return sold >= held - FULL_EXIT_TOLERANCE_SHARES


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def render_open_theses(theses: dict[str, Any], prices: dict[str, float]) -> str:
    """The open book with its invalidations, for the shared block.

    Three groups, because they are three different facts and one list would
    flatten them into "here are some theses". Nothing here reads a call-time
    clock, so the block stays byte-identical across the session (invariant 2).
    """
    fired: list[str] = []
    holding: list[str] = []
    unparseable: list[str] = []

    for thesis in sorted(theses.get("open") or [], key=lambda t: str(t.get("ticker", ""))):
        ticker = str(thesis.get("ticker", "")).upper()
        level = invalidation_level(thesis)
        price = _as_price(prices.get(ticker))
        invalidation = str(thesis.get("invalidation", "")).strip()
        triggered = str(thesis.get("invalidation_triggered") or "")
        tag = f"[{norm_sleeve(thesis.get('sleeve'))}, {norm_horizon(thesis.get('horizon'))}]"

        if level is None:
            unparseable.append(f"  - {ticker} {tag}: \"{invalidation}\"")
            continue

        state = f"last ${price:,.2f}" if price is not None else "no current price available"
        if triggered:
            recovered = (
                " - and has since recovered above it, which does not un-fire the breach"
                if price is not None and not level.is_breached(price)
                else ""
            )
            fired.append(
                f"  - {ticker} {tag}: FIRED on {triggered}. Its {level.describe()}; {state}{recovered}.\n"
                f"    invalidation as written: \"{invalidation}\""
            )
        else:
            holding.append(f"  - {ticker} {tag}: {level.describe()}, {state}.")

    blocks: list[str] = []
    if fired:
        blocks.append(
            "INVALIDATIONS THAT HAVE FIRED - these positions are held against the firm's own "
            "stated condition. Act on each one or say in the record why it is still held:\n"
            + "\n".join(fired)
        )
    if holding:
        blocks.append("Open theses, invalidation not reached:\n" + "\n".join(holding))
    if unparseable:
        blocks.append(
            "Open theses whose invalidation CANNOT be checked mechanically - no price level "
            "was written, so nothing will ever flag these. Their silence is not evidence that "
            "they are working:\n" + "\n".join(unparseable)
        )
    return "\n\n".join(blocks)


def render_thesis_outcomes(
    theses: dict[str, Any], closed_this_session: Sequence[dict[str, Any]]
) -> str:
    """The Grader's thesis-versus-outcome record.

    Carries the closed theses and their labels, which the shared block
    deliberately does not: those are grading material and pre-loading them into
    the CIO's context would hand it the scorecard it is about to be scored on.
    """
    blocks: list[str] = []

    if closed_this_session:
        rows = []
        for row in closed_this_session:
            level = parse_invalidation(row.get("invalidation"))
            checkable = level.describe() if level else "no checkable level was written"
            concern = row.get("challenger_concern")
            rows.append(
                f"  - {row.get('ticker')} | opened {row.get('opened_date')} at "
                f"${float(row.get('entry_price', 0.0)):,.2f} | closed {row.get('closed_date')} at "
                f"${float(row.get('exit_price', 0.0)):,.2f} | realized "
                f"{float(row.get('realized_pl_pct', 0.0)):+.2f}%\n"
                f"    outcome: {row.get('outcome')}  [a mechanical label, not a verdict]\n"
                f"    invalidation: \"{row.get('invalidation')}\"  [{checkable}]\n"
                f"    Challenger concern at entry: "
                f"{concern if concern is not None else 'none on record'}\n"
                f"    thesis at entry: {row.get('thesis')}"
            )
        blocks.append(f"THESES CLOSED THIS SESSION ({len(rows)}):\n" + "\n".join(rows))

    fired = [
        t for t in theses.get("open") or [] if t.get("invalidation_triggered")
    ]
    if fired:
        blocks.append(
            f"STILL OPEN WITH THEIR INVALIDATION ALREADY FIRED ({len(fired)}) - a live charge "
            "against this session, not history:\n"
            + "\n".join(
                f"  - {t.get('ticker')}: fired {t.get('invalidation_triggered')}, "
                f"opened {t.get('opened_date')}. \"{t.get('invalidation')}\""
                for t in sorted(fired, key=lambda t: str(t.get("ticker", "")))
            )
        )

    unparseable = [
        t for t in theses.get("open") or [] if invalidation_level(t) is None
    ]
    if unparseable:
        blocks.append(
            f"OPEN THESES WITH AN UNCHECKABLE INVALIDATION ({len(unparseable)}) - no price "
            "level, so none of these can ever be flagged and their silence proves nothing. "
            "Writing one of these is itself a CIO miss:\n"
            + "\n".join(
                f"  - {t.get('ticker')}: \"{t.get('invalidation')}\""
                for t in sorted(unparseable, key=lambda t: str(t.get("ticker", "")))
            )
        )

    archived = theses.get("archived") or []
    if archived and not closed_this_session:
        blocks.append(
            f"No thesis closed this session. {len(archived)} are archived in total; the "
            "record is still thin, so read any single outcome as one case rather than a pattern."
        )
    return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _by_ticker(rows: Any) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        if isinstance(row, dict):
            ticker = str(row.get("ticker", "")).upper().strip()
            if ticker:
                out[ticker] = row
    return out


def _concern_by_ticker(challenger_payload: dict[str, Any] | None) -> dict[str, int | None]:
    """Concern levels by ticker. An empty mapping is the fail-open case and is
    why `challenger_concern` is nullable in the schema."""
    return {
        ticker: _as_concern(row.get("concern_level"))
        for ticker, row in _by_ticker((challenger_payload or {}).get("rebuttals")).items()
    }


def _as_price(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value > 0 else None


def _as_conviction(value: Any) -> int:
    """Conviction is required and integral in the schema. An absent one is
    recorded as the neutral 5 rather than dropping the thesis: the trade
    happened, and losing the whole record over a missing scalar would cost far
    more than the scalar is worth."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 5
    return max(1, min(10, int(value)))


def _as_concern(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return max(1, min(5, int(value)))
