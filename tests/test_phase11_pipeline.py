"""Phase 11 in the meeting: the radar, the Tracefour filings and the playbook
reach the shared block - and invariant 2 still holds with them in it."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from bot import playbook
from bot.agents.scribe import Scribe
from bot.main import build_clients, write_radar_snapshot
from bot.pipeline import Meeting, gather_session_data
from bot.wire import Wire, wire_path
from tests.test_pipeline import _config, _now

TS = "2026-08-13T12:00:00Z"


def _wire(data_dir: Path) -> None:
    items = []
    for n in range(3):
        items.append({"id": f"q{n}", "source": f"outlet{n}", "kind": "news", "ts": TS,
                      "title": f"S&P 500 story number {n}", "url": "", "tickers": ["SPY"], "payload": {}})
    items.append({"id": "f1", "source": "outlet0", "kind": "news", "ts": TS,
                  "title": "Financials rally on rates", "url": "", "tickers": ["XLF"], "payload": {}})
    items.append({"id": "c1", "source": "tracefour:congress", "kind": "congress", "ts": "2026-08-10T00:00:00Z",
                  "title": "Jane Doe (D) Purchase QQQ $1,001 - $15,000", "url": "", "tickers": ["QQQ"],
                  "payload": {"member": "Jane Doe", "transaction": "Purchase", "amount": "$1,001 - $15,000",
                              "transaction_date": "2026-08-01"}})
    wire = Wire(wire_path(data_dir))
    wire.add(items, now=datetime(2026, 8, 13, 12, 5, tzinfo=timezone.utc))
    wire.set_scores([{"id": "q0", "sentiment": 0.6, "relevance": 0.9, "sent_by": "ollama:test"}])


def test_an_empty_wire_says_so_and_changes_nothing_else(session_dir, tmp_path):
    config = _config()
    block = gather_session_data(build_clients(config, session_dir), config, "open",
                                now=_now, data_dir=tmp_path).shared_block
    assert "No radar this session" in block
    assert "No playbook yet" in block


def test_the_radar_reaches_the_block_and_the_block_stays_byte_identical(session_dir, tmp_path):
    _wire(tmp_path)
    config = _config()
    first = gather_session_data(build_clients(config, session_dir), config, "open",
                                now=_now, data_dir=tmp_path)
    again = gather_session_data(build_clients(config, session_dir), config, "open",
                                now=_now, data_dir=tmp_path)
    assert first.shared_block == again.shared_block
    radar_part = first.shared_block.split("=== MARKET RADAR")[1].split("===")[1]
    rows = [line for line in radar_part.splitlines() if line[:2].strip().isdigit()]
    # SPY has bars in the recorded fixture; XLF has a price but no bars, so its
    # liquidity cannot be checked and the radar leaves it out.
    assert rows and rows[0].split(" | ")[1] == "SPY"
    assert "XLF" not in radar_part
    assert "S&P 500 story number" in first.shared_block  # headlines by ticker


def test_without_a_quiver_key_the_filings_come_from_the_wire(session_dir, tmp_path):
    _wire(tmp_path)
    config = _config(quiver_api_key="")
    block = gather_session_data(build_clients(config, session_dir), config, "open",
                                now=_now, data_dir=tmp_path).shared_block
    filings = block.split("=== CONGRESSIONAL AND INSIDER FILINGS ===")[1].split("===")[0]
    assert "Jane Doe Purchase QQQ $1,001 - $15,000" in filings


def test_every_call_in_a_meeting_with_a_radar_shares_one_prefix(session_dir, tmp_path):
    _wire(tmp_path)
    config = _config()
    clients = build_clients(config, session_dir)
    data = gather_session_data(clients, config, "open", now=_now, data_dir=tmp_path)
    Meeting(data, clients, config, Scribe(clock=_now), clock=_now, sleep=lambda _s: None).run()
    prefixes = {call["system"][0]["text"] for call in clients.llm.calls}
    assert len(prefixes) == 1 and "MARKET RADAR" in prefixes.pop()


def test_the_live_playbook_sits_after_the_charter(session_dir, tmp_path):
    playbook.publish(tmp_path, {"thesis": "Rotate toward quality cyclicals.", "focus": ["industrials"]},
                     now=datetime(2026, 8, 8, tzinfo=timezone.utc), author="test")
    config = _config()
    block = gather_session_data(build_clients(config, session_dir), config, "open",
                                now=_now, data_dir=tmp_path).shared_block
    charter_at = block.index("=== STRATEGY CHARTER")
    playbook_at = block.index("=== THE FIRM'S CURRENT PLAYBOOK")
    assert charter_at < playbook_at < block.index("=== THE AARYA CAPITAL HANDBOOK")
    assert "Rotate toward quality cyclicals." in block and "Version 1" in block


def test_radar_snapshots_are_written_and_pruned(tmp_path):
    radar = {"rows": [{"ticker": "QQQ", "score": 0.5, "price": 400.0, "sentiment": 0.2, "drivers": "attention"}],
             "weights": {"attention": 1.0}, "stats": {}}
    write_radar_snapshot(tmp_path, "2026-08-13-open", radar)
    saved = json.loads((tmp_path / "2026-08-13-open.json").read_text())
    assert saved["rows"][0]["ticker"] == "QQQ"
    write_radar_snapshot(tmp_path, "2026-08-13-close", {"rows": []})
    assert not (tmp_path / "2026-08-13-close.json").exists()
