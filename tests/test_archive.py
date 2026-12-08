"""bot/archive.py - the permanent Google Sheets archive.

The gate for this file is two assertions, and both are about a bug v2 shipped
rather than about a feature: `append_rows` at most four times per session, and
`append_row` exactly zero times. v2 appends row by row inside a loop, which
walks straight into Sheets' 60-writes-per-minute quota and then fails silently,
because a logging destination must never block a session.

The rest is fail-soft coverage, driven by clients that genuinely raise rather
than by data that happens to be empty - the distinction docs/LESSONS.md records
as the difference between a test and a test that catches something.
"""

import logging

import pytest

from bot.archive import (
    HEADERS,
    LESSONS,
    NOTES,
    SESSIONS,
    TRADES,
    WORKSHEETS,
    archive_session,
    build_rows,
)
from tests.fakes import FakeSheetsClient

SHEET = "Trading Bot Log"


def _blotter() -> list[dict]:
    return [
        {
            "date": "2026-08-21", "session": "open", "ticker": "NVDA", "action": "BUY",
            "qty": 10, "intended_price": 225.0, "fill_price": 225.5, "slippage_pct": 0.22,
            "conviction": 8, "thesis": "AI compute demand.", "realized_pl_pct": None,
            "placed": True, "status": "filled",
        },
        {
            "date": "2026-08-21", "session": "open", "ticker": "GILD", "action": "SELL",
            "qty": 35, "intended_price": 148.59, "fill_price": 148.48, "slippage_pct": -0.07,
            "conviction": 7, "thesis": "Concentration trim.", "realized_pl_pct": 15.19,
            "placed": True, "status": "filled",
        },
    ]


def _rows(**overrides) -> dict:
    base = dict(
        date="2026-08-21",
        session="open",
        blotter=_blotter(),
        equity={"portfolio_value": 108_205.0, "cash": 3.11},
        cash_pct=0.1,
        top_story="Fed holds rates",
        cost={"total_usd": 0.17, "input_tokens": 41_000, "output_tokens": 2_100},
        status="completed",
        mode="live",
        grader_payload={
            "lessons": [{
                "summary": "Trim into strength earlier.",
                "why_it_mattered": "The cap forced a sale at a worse price.",
                "how_to_apply": "Trim at 28%, not at 32%.",
                "supersedes": None,
            }],
            "report_cards": {"cio": "B+", "challenger": "A-", "risk": "B", "researcher": "B-"},
            "grade_reasoning": "...",
        },
        strategy_note="Defensive, cash light.",
        risk_verdicts={"NVDA": {"action": "approve"}, "GILD": {"action": "downsize"}},
        challenger_concerns={"NVDA": 4, "GILD": 2},
    )
    base.update(overrides)
    return build_rows(**base)


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------
def test_one_batched_call_per_worksheet_and_never_a_per_row_append():
    """PLAN.md section 4, and the v2 bug this phase exists not to carry
    forward (`main.py` line 511)."""
    client = FakeSheetsClient()

    written = archive_session(client, SHEET, _rows())

    assert written == 4
    assert client.append_rows_count <= 4
    assert client.append_row_count == 0
    for name in WORKSHEETS:
        assert len(client.tab(name).append_rows_calls) == 1, name


def test_the_row_count_does_not_change_the_call_count():
    """The property that actually protects the quota: 40 trades is still one
    call. A loop would make this test fail with 40."""
    client = FakeSheetsClient()
    many = _blotter() * 20

    archive_session(client, SHEET, _rows(blotter=many))

    assert len(client.tab(TRADES).append_rows_calls) == 1
    assert client.append_row_count == 0
    assert len(client.tab(TRADES).rows) == len(many) + 1  # + the header


def test_a_worksheet_with_no_rows_is_not_touched_at_all():
    client = FakeSheetsClient()

    written = archive_session(client, SHEET, _rows(blotter=[], strategy_note=""))

    assert client.tab(TRADES).append_rows_calls == []
    assert client.tab(NOTES).append_rows_calls == []
    assert len(client.tab(SESSIONS).append_rows_calls) == 1
    assert written == 2


def test_nothing_at_all_is_written_when_every_worksheet_is_empty():
    client = FakeSheetsClient()

    assert archive_session(client, SHEET, {}) == 0
    client.assert_not_called()


# ---------------------------------------------------------------------------
# Worksheets and headers
# ---------------------------------------------------------------------------
def test_missing_worksheets_are_created_on_demand():
    """None of the four tabs exist on the real sheet. gspread raises rather
    than creating them, so without this the first live archive writes nothing."""
    client = FakeSheetsClient()

    archive_session(client, SHEET, _rows())

    assert sorted(client.created) == sorted(WORKSHEETS)


def test_the_header_rides_in_the_same_batch_rather_than_costing_a_call():
    """v2 spends a separate append_row on the header. One call carries both."""
    client = FakeSheetsClient()

    archive_session(client, SHEET, _rows())

    (batch,) = client.tab(TRADES).append_rows_calls
    assert batch[0] == HEADERS[TRADES]
    assert len(batch) == 3  # header + two trades
    assert client.append_row_count == 0


def test_a_worksheet_that_already_has_rows_gets_no_second_header():
    client = FakeSheetsClient({TRADES: [HEADERS[TRADES], ["old", "row"]]})

    archive_session(client, SHEET, _rows())

    (batch,) = client.tab(TRADES).append_rows_calls
    assert batch[0] != HEADERS[TRADES]
    assert len(batch) == 2


# ---------------------------------------------------------------------------
# Fail-soft (invariants 3 and 4)
# ---------------------------------------------------------------------------
def test_a_dry_run_writes_nothing(caplog):
    """Invariant 5, checked here as well as in Scribe.run_side_effects - "did
    the dry run write to the permanent archive" is the kind of question that
    otherwise gets answered in production."""
    client = FakeSheetsClient()

    with caplog.at_level(logging.INFO):
        assert archive_session(client, SHEET, _rows(), dry_run=True) == 0

    client.assert_not_called()
    assert "dry run" in caplog.text


def test_the_control_a_live_run_reaches_every_worksheet():
    """Without this, the dry-run test above would pass against an archive that
    never wrote anything under any conditions."""
    client = FakeSheetsClient()

    assert archive_session(client, SHEET, _rows(), dry_run=False) == 4
    assert client.opened == [SHEET]


def test_an_unopenable_spreadsheet_is_a_warning_not_an_exception(caplog):
    client = FakeSheetsClient(fail_open=True)

    with caplog.at_level(logging.WARNING):
        assert archive_session(client, SHEET, _rows()) == 0

    assert "could not open" in caplog.text


def test_one_unwritable_worksheet_does_not_cost_the_other_three(caplog):
    """The reason each worksheet is wrapped separately: a quota error on the
    biggest tab must not silently drop the session row as well."""
    client = FakeSheetsClient(fail_worksheets=(TRADES,))

    with caplog.at_level(logging.WARNING):
        written = archive_session(client, SHEET, _rows())

    assert written == 3
    assert client.tab(TRADES).append_rows_calls == []
    assert len(client.tab(SESSIONS).append_rows_calls) == 1
    assert len(client.tab(LESSONS).append_rows_calls) == 1
    assert "Trades worksheet failed" in caplog.text


def test_a_none_client_is_a_no_op_rather_than_an_error():
    assert archive_session(None, SHEET, _rows()) == 0


# ---------------------------------------------------------------------------
# Row shapes
# ---------------------------------------------------------------------------
def test_every_row_matches_its_header_width():
    """A row that has drifted from its header silently shifts every column
    after the drift - which is exactly the bug that made the v2 log look like
    it had stopped recording (docs/BUILD_LOG.md, Phase 1)."""
    rows = _rows()

    for name in WORKSHEETS:
        for row in rows[name]:
            assert len(row) == len(HEADERS[name]), f"{name} row width"


def test_an_absent_value_is_a_blank_cell_not_the_string_none():
    """A spreadsheet has no null. "None" printed in a column reads as data."""
    rows = _rows(blotter=[{
        "ticker": "XLE", "action": "BUY", "qty": 2, "intended_price": 63.68,
        "fill_price": None, "slippage_pct": None, "realized_pl_pct": None,
        "conviction": None, "thesis": None, "placed": True, "status": "poll_timeout",
    }])

    (row,) = rows[TRADES]
    assert "None" not in [str(cell) for cell in row]
    assert row[6] == ""  # fill price


def test_the_trades_row_carries_the_risk_verdict_and_the_challenger_concern():
    """PLAN.md section 4 asks the archive for more columns than the dashboard
    shows; these two are the ones nothing else keeps."""
    rows = _rows()
    by_ticker = {row[2]: row for row in rows[TRADES]}

    assert by_ticker["NVDA"][11] == 4
    assert by_ticker["NVDA"][12] == "approve"
    assert by_ticker["GILD"][12] == "downsize"


def test_report_cards_are_archived_even_when_the_grader_wrote_no_lesson():
    """An empty lesson list is a legitimate answer (PLAN.md section 7 rule 6),
    but the grades still happened and are still the record."""
    rows = _rows(grader_payload={
        "lessons": [],
        "report_cards": {"cio": "B", "challenger": "B", "risk": "A", "researcher": "C"},
        "grade_reasoning": "...",
    })

    (row,) = rows[LESSONS]
    assert row[2] == ""
    assert row[6] == "B"


def test_a_session_with_no_grader_payload_writes_no_lessons_row():
    rows = _rows(grader_payload=None)

    assert rows[LESSONS] == []


def test_the_sessions_row_counts_only_orders_that_were_placed():
    rows = _rows(blotter=_blotter() + [{
        "ticker": "IREN", "action": "BUY", "qty": 1, "placed": False,
        "status": "skipped_dry_run",
    }])

    (row,) = rows[SESSIONS]
    assert row[4] == 2


def test_an_empty_strategy_note_writes_no_notes_row():
    assert _rows(strategy_note="   ")[NOTES] == []


def test_the_notional_is_computed_from_the_fill_when_there_is_one():
    rows = _rows()
    by_ticker = {row[2]: row for row in rows[TRADES]}

    assert by_ticker["NVDA"][8] == pytest.approx(2255.0)
