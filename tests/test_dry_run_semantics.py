"""DRY_RUN, defined once so later phases have something to conform to.

Invariant 5: DRY_RUN=1 never places an order, never writes Sheets, never
posts Telegram. It DOES write data/ files - that is the point of it.

There is no pipeline yet (bot/main.py is Phase 2), so these tests pin the
contract at the level that exists today: how DRY_RUN is read, and the exact
gate pattern consumers must apply. The `_side_effects` helper below is
deliberately a miniature of what the Trader and Scribe will do, so that when
Phase 2/4c wire up the real thing, the shape is already fixed here.
"""

import json

from bot.config import Config, load_config
from tests.fakes import FakeSheetsClient, FakeTelegram, FakeTradingClient


class _OrderRequest:
    def __init__(self, symbol="MSFT", qty=3, side="buy", type="market",
                 time_in_force="day", limit_price=None):
        self.symbol = symbol
        self.qty = qty
        self.side = side
        self.type = type
        self.time_in_force = time_in_force
        self.limit_price = limit_price


def _side_effects(config: Config, trading, sheets, telegram, data_dir) -> None:
    """The canonical DRY_RUN gate. Every real consumer must read this way:
    the guard wraps the external effects only, never the data/ write."""
    if config.dry_run:
        pass  # log and skip - the Trader submits nothing
    else:
        trading.submit_order(_OrderRequest())

    if not config.dry_run:
        sheets.open(config.google_sheet_name).add_worksheet("Trades").append_rows([["row"]])
        telegram.send_message("Session complete.")

    # Outside every guard on purpose: data/ is always written.
    (data_dir / "dashboard.json").write_text(
        json.dumps({"session_id": "2026-08-13-open"}), encoding="utf-8"
    )


def test_dry_run_suppresses_orders_sheets_and_telegram(session_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    config = load_config()
    trading = FakeTradingClient(session_dir)
    sheets, telegram = FakeSheetsClient(), FakeTelegram()

    _side_effects(config, trading, sheets, telegram, tmp_path)

    trading.assert_no_orders()
    sheets.assert_not_called()
    telegram.assert_not_called()


def test_dry_run_still_writes_data_files(session_dir, tmp_path, monkeypatch):
    """The one thing DRY_RUN must NOT suppress. Without this the dashboard
    and the transcripts would be empty in exactly the mode used to develop
    them."""
    monkeypatch.setenv("DRY_RUN", "1")
    trading = FakeTradingClient(session_dir)

    _side_effects(load_config(), trading, FakeSheetsClient(), FakeTelegram(), tmp_path)

    written = json.loads((tmp_path / "dashboard.json").read_text(encoding="utf-8"))
    assert written["session_id"] == "2026-08-13-open"


def test_live_mode_performs_all_side_effects(session_dir, tmp_path, monkeypatch):
    """The negative control. Without it, a gate that suppressed everything
    unconditionally would pass every test above."""
    monkeypatch.setenv("DRY_RUN", "0")
    config = load_config()
    trading = FakeTradingClient(session_dir)
    sheets, telegram = FakeSheetsClient(), FakeTelegram()

    _side_effects(config, trading, sheets, telegram, tmp_path)

    assert len(trading.blotter) == 1
    assert sheets.call_count == 1
    assert telegram.call_count == 1
    assert (tmp_path / "dashboard.json").exists()


def test_unset_dry_run_is_live(session_dir, tmp_path):
    """DRY_RUN unset means live. GitHub Actions sets it explicitly; a local
    shell may not, so the default must not silently disable trading."""
    trading = FakeTradingClient(session_dir)

    _side_effects(load_config(), trading, FakeSheetsClient(), FakeTelegram(), tmp_path)

    assert len(trading.blotter) == 1


def test_fixtures_mode_needs_no_credentials_at_all(session_dir):
    """--fixtures swaps every real client for a fake, so a full session's
    worth of reads must work with a completely empty environment."""
    config = load_config()
    assert config.alpaca_api_key == ""
    assert config.anthropic_api_key == ""

    trading = FakeTradingClient(session_dir)

    assert float(trading.get_account().portfolio_value) > 0
    assert trading.get_all_positions()
    assert trading.get_clock().is_open is True
