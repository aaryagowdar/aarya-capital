"""Owner request R1: reconcile broker positions, open theses and the fill
log before every session, and give the weekly review the real book.

Every filter here gets an input it must throw away (docs/LESSONS.md): a
held ticker with a thesis, a pre-era null fill, a priced fill."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from bot import reconcile, weekly
from bot.main import build_clients
from bot.pipeline import gather_session_data
from tests.test_pipeline import _config, _now

NOW = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)

THESES = {
    "open": [
        {"ticker": "GILD", "opened_date": "2026-08-31"},
        {"ticker": "XLE", "opened_date": "2026-12-02"},
        {"ticker": "MSFT", "opened_date": "2026-07-01"},  # sold, thesis never closed
    ],
    "archived": [
        {"ticker": "CEG", "closed_date": "2026-11-30"},
        {"ticker": "CEG", "closed_date": "2026-09-01"},
    ],
}
HOLDINGS = [
    {"ticker": "GILD", "quantity": 102.0},
    {"ticker": "XLE", "quantity": 244.0},
    {"ticker": "CEG", "quantity": 4.0},    # closed thesis, shares still held
    {"ticker": "NVDA", "quantity": 10.0},  # never had a thesis
    {"ticker": "ZERO", "quantity": 0.0},   # a zero row is not a holding
]
TRADES = [
    {"date": "2026-08-12", "session": "open", "ticker": "MSFT", "action": "BUY", "qty": 3, "fill_price": None},
    {"date": "2026-12-04", "session": "open", "ticker": "SPY", "action": "BUY", "qty": 13, "fill_price": 733.0},
    {"date": "2026-12-07", "session": "close", "ticker": "JNJ", "action": "BUY", "qty": 5, "fill_price": None},
]


def test_flags_every_kind_and_nothing_that_agrees():
    flags = reconcile.reconcile(HOLDINGS, THESES, TRADES)
    got = [(f["kind"], f["ticker"]) for f in flags]
    assert got == [
        ("orphan", "CEG"), ("orphan", "NVDA"),
        ("stale_thesis", "MSFT"),
        ("unpriced_fill", "JNJ"),
    ]
    # Negative controls: matched positions, the pre-era v2 null fill, the
    # priced fill and the zero-quantity row must all be absent.
    tickers = {f["ticker"] for f in flags}
    assert not tickers & {"GILD", "XLE", "SPY", "ZERO"}
    assert "2026-11-30" in flags[0]["detail"], "names the latest close, not the oldest"


def test_clean_records_render_as_clean_and_the_text_is_deterministic():
    clean = reconcile.reconcile([{"ticker": "GILD", "quantity": 1}], {"open": [{"ticker": "gild"}]}, [])
    assert clean == []
    assert reconcile.render(clean).startswith("Clean:")
    flags = reconcile.reconcile(HOLDINGS, THESES, TRADES)
    assert reconcile.render(reconcile.reconcile(list(reversed(HOLDINGS)), THESES, list(reversed(TRADES)))) \
        == reconcile.render(flags)
    assert reconcile.render(flags).startswith("4 disagreement(s)")


def test_broken_input_fails_soft():
    assert reconcile.reconcile([{"ticker": "A"}], {"open": "not-a-list-of-dicts"}, []) == []


def test_the_session_block_carries_reconciliation_right_after_the_header(fixtures_root, tmp_path):
    config = _config()
    data = gather_session_data(
        build_clients(config, fixtures_root / "all_feeds_dead"), config, "open", now=_now, data_dir=tmp_path,
    )
    block = data.shared_block
    head = block.index("=== POSITION RECONCILIATION")
    assert head < block.index("=== AARYA CAPITAL") + 2000
    assert head < block.index("THE BOOK - POSITIONS AND P/L")
    # tmp_path has no theses, so every fixture holding is an orphan.
    held = {h["ticker"].upper() for h in data.portfolio["holdings"]}
    assert held and {f["ticker"] for f in data.reconcile_flags} == held
    assert all(f["kind"] == "orphan" for f in data.reconcile_flags)


# ---------------------------------------------------------------------------
# Weekly: the book the Reviewer sees
# ---------------------------------------------------------------------------
def _transcript(session_id: str, tickers: list[str]) -> dict:
    return {"session_id": session_id, "messages": [{"agent": "analyst", "role": "note", "payload": {
        "holdings": [{"ticker": t, "weight_pct": 10.0} for t in tickers]}}]}


def test_snapshot_book_takes_the_close_not_the_open(tmp_path):
    d = tmp_path / "transcripts"
    d.mkdir()
    (d / "2026-12-04-open.json").write_text(json.dumps(_transcript("2026-12-04-open", ["MSFT"])))
    (d / "2026-12-04-close.json").write_text(json.dumps(_transcript("2026-12-04-close", ["SPY"])))
    (d / "2026-12-03-close.json").write_text(json.dumps(_transcript("2026-12-03-close", ["OLD"])))
    book = weekly.snapshot_book(tmp_path)
    assert [h["ticker"] for h in book["holdings"]] == ["SPY"]
    assert "2026-12-04-close" in book["source"] and "BEFORE" in book["source"]
    assert book["live"] is False


class _Trading:
    def __init__(self, fail: bool = False):
        self.fail = fail

    def get_account(self):
        if self.fail:
            raise RuntimeError("broker down")
        return SimpleNamespace(cash="3000", portfolio_value="100000")

    def get_all_positions(self):
        def pos(sym, qty, value):
            return SimpleNamespace(symbol=sym, qty=str(qty), qty_available=str(qty), market_value=str(value),
                                   current_price="1", avg_entry_price="1", unrealized_pl="0",
                                   unrealized_plpc="0.01", change_today="0")
        return [pos("SPY", 34, 25000), pos("GILD", 102, 17000)]


def test_live_book_reads_the_broker_and_fails_soft():
    book = weekly.live_book(_Trading())
    assert book["live"] is True and "cash 3.0%" in book["source"]
    assert [(h["ticker"], h["weight_pct"]) for h in book["holdings"]] == [("GILD", 17.0), ("SPY", 25.0)]
    assert weekly.live_book(_Trading(fail=True)) is None
    assert weekly.live_book(None) is None


def test_reviewer_inputs_use_the_live_book_and_reconcile_it(tmp_path):
    (tmp_path / "theses.json").write_text(json.dumps({"open": [{"ticker": "SPY"}], "archived": []}))
    d = tmp_path / "transcripts"
    d.mkdir()
    (d / "2026-12-04-close.json").write_text(json.dumps(_transcript("2026-12-04-close", ["QQSNAP"])))
    text = weekly.gather_inputs(tmp_path, {}, now=NOW, book=weekly.live_book(_Trading()))
    assert "THE BOOK NOW (live from the broker" in text
    assert "QQSNAP" not in text
    assert "[orphan] The broker holds 102 GILD shares" in text

    fallback = weekly.gather_inputs(tmp_path, {}, now=NOW)
    assert "QQSNAP" in fallback and "BEFORE that session's trades" in fallback
    assert "Not checked: the broker could not be read" in fallback


def test_condensed_fills_say_when_nothing_was_placed():
    t = {"session_id": "2026-11-30-open", "messages": [{"agent": "trader", "role": "fill", "payload": [
        {"action": "SELL", "qty": 84, "ticker": "CEG", "placed": False, "status": "skipped_dry_run",
         "fill_price": None},
        {"action": "BUY", "qty": 5, "ticker": "JNJ", "placed": True, "status": "poll_timeout", "fill_price": None},
        {"action": "BUY", "qty": 6, "ticker": "SPY", "placed": True, "status": "filled", "fill_price": 727.97},
    ]}]}
    assert weekly.condense_session(t)["fills"] == [
        "SELL 84 CEG - NOT PLACED (skipped_dry_run)",
        "BUY 5 JNJ - placed, fill unconfirmed (poll_timeout)",
        "BUY 6 SPY @ 727.97",
    ]
