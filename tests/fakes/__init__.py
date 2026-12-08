"""Test doubles for every external dependency this bot has.

Importing these is what makes `pytest -q` run the whole pipeline offline at
zero API cost. Production code under bot/ must NEVER import from here - the
real-client-to-fake swap belongs to bot/main.py's --fixtures flag.
"""

from tests.fakes.fake_anthropic_client import FakeAnthropicClient, FakeUsage
from tests.fakes.fake_data_client import FakeDataClient, FakeNewsClient
from tests.fakes.fake_feeds import (
    FixtureResponse,
    fixture_calendar_getter,
    fixture_http_get,
    fixture_info_getter,
)
from tests.fakes.fake_sheets_client import (
    FakeSheetsClient,
    FakeWorksheet,
    WorksheetNotFound,
)
from tests.fakes.fake_telegram import FakeTelegram
from tests.fakes.fake_trading_client import FakeTradingClient

__all__ = [
    "FakeAnthropicClient",
    "FakeDataClient",
    "FakeNewsClient",
    "FakeSheetsClient",
    "FakeTelegram",
    "FakeTradingClient",
    "FakeUsage",
    "FakeWorksheet",
    "FixtureResponse",
    "WorksheetNotFound",
    "fixture_calendar_getter",
    "fixture_http_get",
    "fixture_info_getter",
]
