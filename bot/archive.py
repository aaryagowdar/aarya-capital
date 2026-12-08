"""The permanent Google Sheets archive (PLAN.md section 4).

`data/` is a rolling window - 60 trades, 20 lessons, 20 transcripts - so that
the repo stays small and the dashboard stays fast. This is the other half of
that design: four worksheets that keep everything forever, with more columns
than the dashboard ever shows.

**One batched `append_rows` per worksheet per session, and never
`append_row`.** v2 appends row by row inside a loop (`main.py` line 511), which
is a straight path to Sheets' 60-writes-per-minute quota on any session that
trades more than a handful of times - and the quota error arrives as a failed
archive, silently, because logging must never block a session. A batched write
is one call whatever the row count. `tests/test_archive.py` asserts both halves
of that: at most four `append_rows` calls, and exactly zero `append_row` calls.

The header row is prepended to the same batch on a worksheet that is new or
empty, rather than written separately as v2 does - a header is not worth its
own API call.

Everything here fails soft (invariants 3 and 4). One unwritable worksheet must
not cost the other three, a Sheets outage must not cost the session, and
nothing raises. And it is inert under `DRY_RUN` (invariant 5), checked here as
well as at the call site for the same reason `bot/notify.py` checks twice:
"did the dry run write to the permanent archive" is exactly the kind of
question that otherwise gets answered in production.
"""

from __future__ import annotations

import logging
from typing import Any, Sequence

logger = logging.getLogger(__name__)

# PLAN.md section 4. Order is the order they are written in.
TRADES = "Trades"
SESSIONS = "Sessions"
LESSONS = "Lessons"
NOTES = "Notes"
WORKSHEETS = (TRADES, SESSIONS, LESSONS, NOTES)

HEADERS: dict[str, list[str]] = {
    TRADES: [
        "Date", "Session", "Ticker", "Action", "Qty", "Intended Price", "Fill Price",
        "Slippage %", "Total Value", "Conviction", "Thesis", "Challenger Concern",
        "Risk Verdict", "Realized P/L %", "Status",
    ],
    SESSIONS: [
        "Date", "Session", "Equity", "Cash %", "Trades Executed", "Top Story",
        "API Cost USD", "Input Tokens", "Output Tokens", "Status", "Mode",
    ],
    LESSONS: [
        "Date", "Session", "Summary", "Why It Mattered", "How To Apply", "Supersedes",
        "CIO", "Challenger", "Risk", "Researcher",
    ],
    NOTES: ["Date", "Session", "Strategy Note"],
}


def archive_session(
    sheets_client: Any,
    sheet_name: str,
    rows: dict[str, list[list[Any]]],
    *,
    dry_run: bool = False,
) -> int:
    """Writes this session's rows and returns the number of worksheets written.

    A worksheet with no rows is skipped entirely rather than touched, so a
    session that traded nothing costs one call, not four.
    """
    if dry_run:
        logger.info("[archive] dry run: the permanent archive is not written.")
        return 0
    if sheets_client is None:
        return 0

    pending = {name: rows.get(name) or [] for name in WORKSHEETS}
    if not any(pending.values()):
        return 0

    try:
        spreadsheet = sheets_client.open(sheet_name)
    except Exception as exc:
        logger.warning("[warn] could not open the archive spreadsheet %r: %s", sheet_name, exc)
        return 0

    written = 0
    for name in WORKSHEETS:
        batch = pending[name]
        if not batch:
            continue
        # Per worksheet, so one unwritable tab cannot cost the other three.
        try:
            worksheet = _worksheet(spreadsheet, name)
            if worksheet is None:
                continue
            if _is_empty(worksheet):
                batch = [HEADERS[name]] + batch
            worksheet.append_rows(batch)
            written += 1
            logger.info("[archive] wrote %d row(s) to %s.", len(batch), name)
        except Exception as exc:
            logger.warning("[warn] archiving to the %s worksheet failed: %s", name, exc)

    return written


def _worksheet(spreadsheet: Any, title: str) -> Any:
    """The worksheet, created on demand if the tab does not exist yet.

    gspread raises `WorksheetNotFound` rather than creating one, and the four
    tabs will not exist the first time this runs. Caught by type name rather
    than by importing gspread's exception, so this module stays importable
    (and testable) without the SDK present.
    """
    try:
        return spreadsheet.worksheet(title)
    except Exception as exc:
        if "worksheetnotfound" not in type(exc).__name__.lower():
            raise
        logger.info("[archive] creating the %s worksheet.", title)
        return spreadsheet.add_worksheet(title=title, rows=1000, cols=len(HEADERS[title]))


def _is_empty(worksheet: Any) -> bool:
    """Whether the header still needs writing. An unreadable worksheet is
    treated as non-empty: a duplicate header row is cosmetic, whereas skipping
    the write entirely would lose the session."""
    try:
        return not worksheet.get_all_values()
    except Exception as exc:
        logger.warning("[warn] could not read the %s worksheet; assuming it has a header: %s",
                       getattr(worksheet, "title", "?"), exc)
        return False


# ---------------------------------------------------------------------------
# Building the rows
# ---------------------------------------------------------------------------
def build_rows(
    *,
    date: str,
    session: str,
    blotter: Sequence[dict[str, Any]],
    equity: dict[str, float],
    cash_pct: float | None,
    top_story: str,
    cost: dict[str, Any],
    status: str,
    mode: str,
    grader_payload: dict[str, Any] | None,
    strategy_note: str,
    risk_verdicts: dict[str, dict[str, Any]] | None = None,
    challenger_concerns: dict[str, int | None] | None = None,
) -> dict[str, list[list[Any]]]:
    """Projects one session into the four worksheets' row shapes.

    Every value is rendered as text or a number, never as `None`: a Sheets cell
    has no null, and `"None"` printed into a spreadsheet column reads as data.
    An absent value is an empty cell.
    """
    verdicts = risk_verdicts or {}
    concerns = challenger_concerns or {}

    trades = [
        [
            _cell(record.get("date", date)), _cell(session), _cell(record.get("ticker")),
            _cell(record.get("action")), _cell(record.get("qty")),
            _cell(record.get("intended_price")), _cell(record.get("fill_price")),
            _cell(record.get("slippage_pct")), _cell(_notional(record)),
            _cell(record.get("conviction")), _cell(record.get("thesis")),
            _cell(concerns.get(str(record.get("ticker", "")).upper())),
            _cell((verdicts.get(str(record.get("ticker", "")).upper()) or {}).get("action")),
            _cell(record.get("realized_pl_pct")), _cell(record.get("status")),
        ]
        for record in blotter
    ]

    sessions = [[
        _cell(date), _cell(session), _cell(equity.get("portfolio_value")), _cell(cash_pct),
        len([r for r in blotter if r.get("placed")]), _cell(top_story),
        _cell(cost.get("total_usd")), _cell(cost.get("input_tokens")),
        _cell(cost.get("output_tokens")), _cell(status), _cell(mode),
    ]]

    payload = grader_payload or {}
    cards = payload.get("report_cards") or {}
    lessons = [
        [
            _cell(date), _cell(session), _cell(lesson.get("summary")),
            _cell(lesson.get("why_it_mattered")), _cell(lesson.get("how_to_apply")),
            _cell(lesson.get("supersedes")), _cell(cards.get("cio")),
            _cell(cards.get("challenger")), _cell(cards.get("risk")),
            _cell(cards.get("researcher")),
        ]
        for lesson in payload.get("lessons") or []
        if isinstance(lesson, dict) and str(lesson.get("summary", "")).strip()
    ]
    # A session that produced no lesson but did produce grades still belongs in
    # the record: the report cards are the row, and an empty lesson column says
    # honestly that the Grader had nothing to add (PLAN.md section 7 rule 6).
    if not lessons and cards:
        lessons = [[
            _cell(date), _cell(session), "", "", "", "", _cell(cards.get("cio")),
            _cell(cards.get("challenger")), _cell(cards.get("risk")),
            _cell(cards.get("researcher")),
        ]]

    notes = [[_cell(date), _cell(session), _cell(strategy_note)]] if str(strategy_note).strip() else []

    return {TRADES: trades, SESSIONS: sessions, LESSONS: lessons, NOTES: notes}


def _notional(record: dict[str, Any]) -> float | None:
    qty = record.get("qty")
    price = record.get("fill_price") or record.get("intended_price")
    if isinstance(qty, (int, float)) and isinstance(price, (int, float)):
        return round(float(qty) * float(price), 2)
    return None


def _cell(value: Any) -> Any:
    """A spreadsheet cell. `None` becomes blank rather than the string
    "None", which would otherwise be indistinguishable from real data."""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return str(value)
