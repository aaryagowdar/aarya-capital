"""Sheets and Telegram are the two side effects DRY_RUN must suppress, and
the two that must never block a session when they fail (invariants 3 and 5).
Both fakes exist mainly so those two facts are assertable."""

import pytest

from tests.fakes import FakeSheetsClient, FakeTelegram


# -- Sheets ----------------------------------------------------------------

def test_sheets_records_batched_appends():
    client = FakeSheetsClient({"Trades": []})
    worksheet = client.open("Trading Bot Log").worksheet("Trades")

    worksheet.append_rows([["2026-08-13", "open", "IREN", "BUY"],
                           ["2026-08-13", "open", "XLE", "SELL"]])

    assert len(worksheet.append_rows_calls) == 1
    assert len(worksheet.rows) == 2
    assert client.opened == ["Trading Bot Log"]


def test_sheets_distinguishes_batched_from_per_row_writes():
    """PLAN.md section 4 requires ONE batched append_rows per worksheet per
    session. Tracking both call styles is what lets a later test assert the
    batching actually held instead of silently degrading to per-row appends."""
    client = FakeSheetsClient({"Trades": []})
    worksheet = client.worksheet("Trades")

    worksheet.append_row(["one"])
    worksheet.append_row(["two"])

    assert len(worksheet.append_row_calls) == 2
    assert worksheet.append_rows_calls == []
    assert client.append_row_count == 2


def test_sheets_worksheets_are_independent():
    client = FakeSheetsClient({"Trades": [], "Sessions": []})

    client.worksheet("Trades").append_rows([["a"]])
    client.worksheet("Sessions").append_rows([["b"], ["c"]])

    assert len(client.worksheet("Trades").rows) == 1
    assert len(client.worksheet("Sessions").rows) == 2
    assert client.call_count == 2


def test_a_missing_worksheet_raises_the_way_gspread_does():
    """The four archive tabs do not exist on the real sheet, so the
    create-on-demand path in bot/archive.py runs on the first live session or
    never. A fake whose worksheet() always succeeded could not reach it."""
    from tests.fakes import WorksheetNotFound

    client = FakeSheetsClient()

    with pytest.raises(WorksheetNotFound):
        client.worksheet("Trades")

    created = client.add_worksheet("Trades")
    assert client.worksheet("Trades") is created
    assert client.created == ["Trades"]


def test_sheets_assert_not_called():
    client = FakeSheetsClient({"Trades": []})
    client.assert_not_called()

    client.worksheet("Trades").append_rows([["a"]])

    with pytest.raises(AssertionError):
        client.assert_not_called()


def test_sheets_assert_not_called_catches_a_created_worksheet():
    """Creating a tab is a write to the real spreadsheet even before a row
    lands in it, so a dry run that created one has already broken invariant 5."""
    client = FakeSheetsClient()

    client.add_worksheet("Trades")

    with pytest.raises(AssertionError, match="created"):
        client.assert_not_called()


def test_sheets_assert_not_called_catches_a_bare_open():
    """Opening the sheet is already a network call, even with no rows written."""
    client = FakeSheetsClient()

    client.open("Trading Bot Log")

    with pytest.raises(AssertionError, match="Trading Bot Log"):
        client.assert_not_called()


# -- Telegram --------------------------------------------------------------

def test_telegram_records_messages():
    telegram = FakeTelegram()

    telegram.send_message("Session complete: 2 orders filled.")

    assert telegram.messages == ["Session complete: 2 orders filled."]
    assert telegram.call_count == 1


def test_telegram_assert_not_called():
    telegram = FakeTelegram()
    telegram.assert_not_called()

    telegram.send_message("hello")

    with pytest.raises(AssertionError):
        telegram.assert_not_called()


def test_telegram_failure_mode_is_available():
    """Invariant 3: Telegram never blocks anything. Proving that needs a
    Telegram that can fail."""
    telegram = FakeTelegram(fail=True)

    with pytest.raises(RuntimeError):
        telegram.send_message("hello")

    assert telegram.messages == []
