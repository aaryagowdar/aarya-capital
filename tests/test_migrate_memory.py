"""memory.json -> data/trades.json + data/lessons.json.

memory.json is real, irreplaceable v2 data (40 trades / 19 realized exits /
12 strategy notes) and is deny-listed for Write/Edit in .claude/settings.json.
Every test here either reads the real file or constructs an in-memory dict -
none of them touch the real memory.json's contents, and run_migrate() is
always pointed at tmp_path outputs.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tools.migrate_memory import (
    EXPECTED_NOTE_COUNT,
    EXPECTED_REALIZED_COUNT,
    EXPECTED_TRADE_COUNT,
    _date_only,
    check_counts,
    load_memory,
    merge_rows,
    migrate_lessons,
    migrate_trades,
    run_check,
    run_migrate,
)

REAL_MEMORY = Path("memory.json")


@pytest.fixture
def real_memory() -> dict:
    if not REAL_MEMORY.exists():
        pytest.skip("memory.json not present in this checkout")
    return load_memory(REAL_MEMORY)


def _tiny_memory() -> dict:
    return {
        "trade_log": [
            {
                "date": "2026-07-13 16:07 UTC", "session": "open", "ticker": "JPM",
                "action": "BUY", "quantity": 35, "est_price": 333.8, "reasoning": "buy thesis",
            },
            {
                "date": "2026-07-16 15:19 UTC", "session": "open", "ticker": "AVGO",
                "action": "SELL", "quantity": 7, "est_price": 380.46, "reasoning": "sell thesis",
            },
        ],
        "realized_pl": [
            {
                "date": "2026-07-16 15:19 UTC", "ticker": "AVGO", "realized_pl_pct": -2.39,
                "reasoning_at_exit": "sector slump",
            },
        ],
        "strategy_notes": [
            {"date": "2026-07-21", "session": "open", "note": "rotating into energy"},
        ],
        "last_updated": "2026-08-05T15:49:17.679893+00:00",
    }


# -- real memory.json: exact counts ------------------------------------------


def test_real_memory_has_expected_counts(real_memory):
    assert len(real_memory["trade_log"]) == EXPECTED_TRADE_COUNT == 40
    assert len(real_memory["realized_pl"]) == EXPECTED_REALIZED_COUNT == 19
    assert len(real_memory["strategy_notes"]) == EXPECTED_NOTE_COUNT == 12


def test_check_counts_passes_on_real_memory(real_memory):
    assert check_counts(real_memory) == []


def test_run_check_reports_ok_and_never_writes(capsys):
    if not REAL_MEMORY.exists():
        pytest.skip("memory.json not present in this checkout")

    with patch.object(Path, "write_text", side_effect=AssertionError("must not write")):
        exit_code = run_check(REAL_MEMORY)

    assert exit_code == 0
    assert "40 trades" in capsys.readouterr().out


# -- migration mapping (tiny in-memory fixture, deterministic) --------------


def test_date_only_strips_time_and_utc_suffix():
    assert _date_only("2026-07-13 16:07 UTC") == "2026-07-13"


def test_date_only_passes_through_plain_dates():
    assert _date_only("2026-07-21") == "2026-07-21"


def test_migrate_trades_row_shape():
    trades = migrate_trades(_tiny_memory())

    buy = trades[0]
    assert buy["date"] == "2026-07-13"
    assert buy["session"] == "open"
    assert buy["ticker"] == "JPM"
    assert buy["action"] == "BUY"
    assert buy["qty"] == 35
    assert buy["intended_price"] == 333.8
    assert buy["fill_price"] is None
    assert buy["slippage_pct"] is None
    assert buy["conviction"] is None
    assert buy["thesis"] == "buy thesis"
    assert buy["realized_pl_pct"] is None


def test_migrate_trades_joins_realized_pl_onto_matching_sell():
    trades = migrate_trades(_tiny_memory())

    sell = trades[1]
    assert sell["ticker"] == "AVGO"
    assert sell["action"] == "SELL"
    assert sell["realized_pl_pct"] == -2.39


def test_migrate_trades_never_fabricates_fill_data():
    """v2 never polled for an actual fill price - null is correct here, not
    a gap. schemas/dashboard.json documents null fill_price as 'not an
    error - render as a dash.'"""
    trades = migrate_trades(_tiny_memory())
    assert all(t["fill_price"] is None and t["slippage_pct"] is None for t in trades)


def test_migrate_lessons_row_shape():
    lessons = migrate_lessons(_tiny_memory())
    assert lessons == [{"date": "2026-07-21", "summary": "rotating into energy"}]


def test_real_memory_realized_pl_matches_every_sell_row(real_memory):
    """Every SELL row in the real file gets an exact (date, ticker) match from
    realized_pl - this is what makes the join a lookup, not a guess.

    The reverse does NOT hold, and that is not a defect. v2 rolls all three of
    its lists at different depths, so `realized_pl` currently carries five
    entries whose SELL row has already scrolled out of `trade_log`. Those five
    trades are in data/trades.json with their P/L intact, captured by the
    2026-08-13 migration while they were still in the window - which is the
    whole argument for the migration merging rather than overwriting.
    """
    trades = migrate_trades(real_memory)
    sells = [t for t in trades if t["action"] == "SELL"]
    matched = [t for t in sells if t["realized_pl_pct"] is not None]

    assert sells, "no SELL rows at all means this test proves nothing"
    assert len(matched) == len(sells)
    assert len(real_memory["realized_pl"]) >= len(sells)


def test_check_counts_fails_on_wrong_trade_count():
    memory = _tiny_memory()
    problems = check_counts(memory)
    assert any("trade_log" in p for p in problems)


def test_check_counts_passes_when_expectations_are_overridden(monkeypatch):
    import tools.migrate_memory as mod

    monkeypatch.setattr(mod, "EXPECTED_TRADE_COUNT", 2)
    monkeypatch.setattr(mod, "EXPECTED_REALIZED_COUNT", 1)
    monkeypatch.setattr(mod, "EXPECTED_NOTE_COUNT", 1)

    assert check_counts(_tiny_memory()) == []


# -- run_migrate: writes only under data/, real memory.json untouched -------


def test_run_migrate_writes_expected_files(tmp_path, real_memory):
    trades_out = tmp_path / "trades.json"
    lessons_out = tmp_path / "lessons.json"

    exit_code = run_migrate(REAL_MEMORY, trades_out, lessons_out)

    assert exit_code == 0
    trades = json.loads(trades_out.read_text(encoding="utf-8"))
    lessons = json.loads(lessons_out.read_text(encoding="utf-8"))
    assert len(trades) == EXPECTED_TRADE_COUNT
    assert len(lessons) == EXPECTED_NOTE_COUNT


def test_run_migrate_never_deletes_a_trade_it_did_not_write(tmp_path, real_memory):
    """The footgun this replaced. The original run_migrate overwrote
    data/trades.json outright, which was right exactly once - on a repo where
    v3 had never traded. Run today that would have deleted every live v3 fill.
    """
    trades_out = tmp_path / "trades.json"
    lessons_out = tmp_path / "lessons.json"
    live = {
        "date": "2026-08-20", "session": "open", "ticker": "TSM", "action": "BUY",
        "qty": 9, "intended_price": 416.05, "fill_price": 416.33,
        "slippage_pct": 0.067, "conviction": 5, "thesis": "v3 trade",
        "realized_pl_pct": None,
    }
    trades_out.write_text(json.dumps([live]), encoding="utf-8")

    assert run_migrate(REAL_MEMORY, trades_out, lessons_out) == 0

    trades = json.loads(trades_out.read_text(encoding="utf-8"))
    assert live in trades
    assert len(trades) == EXPECTED_TRADE_COUNT + 1


def test_run_migrate_is_idempotent(tmp_path, real_memory):
    """Re-running must add nothing. Without this the backfill would duplicate
    the whole blotter every time someone ran the documented command."""
    trades_out = tmp_path / "trades.json"
    lessons_out = tmp_path / "lessons.json"

    run_migrate(REAL_MEMORY, trades_out, lessons_out)
    first = trades_out.read_text(encoding="utf-8")
    run_migrate(REAL_MEMORY, trades_out, lessons_out)

    assert trades_out.read_text(encoding="utf-8") == first


def test_merge_separates_two_sessions_of_the_same_name_on_one_day():
    """v2 really did sell XLE at both the open and the close of 2026-08-17, so
    the identity key has to carry the session. Keying on (date, ticker,
    action) alone silently swallows the second."""
    existing = [{"date": "2026-08-17", "session": "close", "ticker": "XLE",
                 "action": "SELL", "qty": 54}]
    migrated = [
        {"date": "2026-08-17", "session": "close", "ticker": "XLE", "action": "SELL", "qty": 54},
        {"date": "2026-08-17", "session": "open", "ticker": "XLE", "action": "SELL", "qty": 53},
    ]

    merged = merge_rows(existing, migrated)

    assert len(merged) == 2
    assert [row["qty"] for row in merged] == [53, 54]  # open sorts before close


def test_merge_separates_two_fills_that_differ_only_in_quantity():
    """`qty` in the identity key is **defensive, not observed**: no such
    collision exists in memory.json today (checked - zero rows share date,
    session, ticker and action). It is there because a scaled entry inside one
    session is an ordinary thing for this desk to do, and the failure mode is
    silent loss of a real fill. Built as a stub rather than from the fixture,
    since the fixture cannot reach this branch at all.
    """
    existing = [{"date": "2026-08-12", "session": "open", "ticker": "XLE",
                 "action": "BUY", "qty": 105}]
    migrated = [{"date": "2026-08-12", "session": "open", "ticker": "XLE",
                 "action": "BUY", "qty": 40}]

    merged = merge_rows(existing, migrated)

    assert len(merged) == 2
    assert sorted(row["qty"] for row in merged) == [40, 105]


def test_merge_sorts_a_backfilled_row_into_its_own_date(tmp_path):
    existing = [{"date": "2026-08-20", "session": "open", "ticker": "TSM",
                 "action": "BUY", "qty": 9}]
    migrated = [{"date": "2026-08-07", "session": "open", "ticker": "AMD",
                 "action": "BUY", "qty": 22}]

    merged = merge_rows(existing, migrated)

    assert [row["ticker"] for row in merged] == ["AMD", "TSM"]


def test_run_migrate_never_calls_write_on_the_memory_path(tmp_path, real_memory):
    original_write_text = Path.write_text

    def guarded_write_text(self, *args, **kwargs):
        assert self != REAL_MEMORY, "migrate_memory must never write memory.json"
        return original_write_text(self, *args, **kwargs)

    with patch.object(Path, "write_text", guarded_write_text):
        run_migrate(REAL_MEMORY, tmp_path / "trades.json", tmp_path / "lessons.json")
