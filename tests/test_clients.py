"""bot/clients.py is the DI seam and the home of the paper=True safety switch.

These tests monkeypatch the SDK constructors, so no client is ever really
built and no credential is ever needed.
"""

import ast
from pathlib import Path

import pytest

import bot.clients as clients
from bot.config import Config

CLIENTS_PY = Path(__file__).parent.parent / "bot" / "clients.py"


@pytest.fixture
def config() -> Config:
    return Config(
        alpaca_api_key="test-key",
        alpaca_secret_key="test-secret",
        anthropic_api_key="test-anthropic",
        quiver_api_key="",
        google_service_account_json="",
        google_sheet_name="Trading Bot Log",
        telegram_bot_token="",
        telegram_chat_id="",
        dry_run=True,
    )


class _Recorder:
    """Stands in for an SDK constructor and records how it was called."""

    def __init__(self) -> None:
        self.args: tuple = ()
        self.kwargs: dict = {}

    def __call__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        return self


def test_trading_client_is_always_paper(monkeypatch, config):
    """The safety switch. If this test fails, a paper trade could become a
    real one - see CLAUDE.md safety envelope."""
    recorder = _Recorder()
    monkeypatch.setattr(clients, "TradingClient", recorder)

    clients.get_trading_client(config)

    assert recorder.kwargs["paper"] is True
    assert recorder.args == ("test-key", "test-secret")


def test_trading_client_paper_flag_ignores_config(monkeypatch):
    """Even a Config that has somehow grown a truthy 'live' notion cannot
    reach the paper flag, because the flag is a literal."""
    recorder = _Recorder()
    monkeypatch.setattr(clients, "TradingClient", recorder)

    for dry_run in (True, False):
        config = Config(
            alpaca_api_key="k", alpaca_secret_key="s", anthropic_api_key="a",
            quiver_api_key="", google_service_account_json="",
            google_sheet_name="", telegram_bot_token="", telegram_chat_id="",
            dry_run=dry_run,
        )
        clients.get_trading_client(config)
        assert recorder.kwargs["paper"] is True


def test_data_client_gets_alpaca_credentials(monkeypatch, config):
    recorder = _Recorder()
    monkeypatch.setattr(clients, "StockHistoricalDataClient", recorder)

    clients.get_data_client(config)

    assert recorder.args == ("test-key", "test-secret")


def test_news_client_gets_alpaca_credentials(monkeypatch, config):
    recorder = _Recorder()
    monkeypatch.setattr(clients, "NewsClient", recorder)

    clients.get_news_client(config)

    assert recorder.args == ("test-key", "test-secret")


def test_llm_client_gets_anthropic_key_only_when_explicitly_chosen(monkeypatch, config):
    from dataclasses import replace

    recorder = _Recorder()
    monkeypatch.setattr(clients, "Anthropic", recorder)

    clients.get_llm_client(replace(config, llm_backend="anthropic"))

    assert recorder.kwargs == {"api_key": "test-anthropic"}


def test_default_llm_client_is_routed_and_never_builds_the_api_client(monkeypatch, config):
    """The default must not touch the paid API at all (docs/DECISIONS.md D6),
    even with an API key present in Config."""
    from bot.llm.router import RoutedClient

    recorder = _Recorder()
    monkeypatch.setattr(clients, "Anthropic", recorder)

    client = clients.get_llm_client(config)

    assert isinstance(client, RoutedClient)
    assert recorder.kwargs == {} and recorder.args == ()


def test_paper_true_is_a_literal_in_the_source():
    """A monkeypatched constructor proves the value passed today; this proves
    it cannot be computed. Parses the AST rather than grepping so that a
    comment mentioning paper=True can't satisfy it."""
    tree = ast.parse(CLIENTS_PY.read_text(encoding="utf-8"))

    paper_kwargs = [
        keyword
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        for keyword in node.keywords
        if keyword.arg == "paper"
    ]

    assert paper_kwargs, "No paper= keyword found in bot/clients.py"
    for keyword in paper_kwargs:
        assert isinstance(keyword.value, ast.Constant), (
            "paper= must be a literal constant, not an expression"
        )
        assert keyword.value.value is True


def test_no_module_level_client_construction():
    """v2 is untestable because it builds clients at import. Every client
    here must be built inside a function body.

    Attribute calls are walked as well as bare names: the Sheets client is
    built by `gspread.service_account_from_dict(...)`, which an `ast.Name`-only
    check would not see at all.
    """
    tree = ast.parse(CLIENTS_PY.read_text(encoding="utf-8"))
    constructors = {
        "TradingClient", "StockHistoricalDataClient", "NewsClient", "Anthropic",
        "service_account_from_dict",
    }

    for node in tree.body:
        for child in ast.walk(node) if not isinstance(node, ast.FunctionDef) else []:
            if isinstance(child, ast.Call):
                name = getattr(child.func, "id", None) or getattr(child.func, "attr", None)
                assert name not in constructors, f"{name} is constructed at module level"


# -- the Sheets archive client ---------------------------------------------


def test_sheets_client_is_none_when_unconfigured(config):
    """No service account is a normal state, not an error: the archive is a
    logging destination and the session runs without it (invariant 3)."""
    assert clients.get_sheets_client(config) is None


def test_sheets_client_is_built_from_the_service_account_json(monkeypatch, config):
    import dataclasses

    recorder = _Recorder()
    monkeypatch.setattr(clients.gspread, "service_account_from_dict", recorder)
    configured = dataclasses.replace(
        config, google_service_account_json='{"type": "service_account", "project_id": "x"}'
    )

    assert clients.get_sheets_client(configured) is recorder
    assert recorder.args[0] == {"type": "service_account", "project_id": "x"}


def test_a_malformed_service_account_returns_none_rather_than_raising(config):
    """A broken secret is a broken archive, never a failed session."""
    import dataclasses

    configured = dataclasses.replace(config, google_service_account_json="{not json")
    assert clients.get_sheets_client(configured) is None


def test_the_service_account_payload_never_reaches_the_log(caplog, config):
    """A credential must not be logged even on the failure path - the whole
    private key lives in that string (CLAUDE.md safety envelope)."""
    import dataclasses

    secret = '{"private_key": "-----BEGIN PRIVATE KEY-----AAAABBBB", '  # deliberately malformed
    configured = dataclasses.replace(config, google_service_account_json=secret)

    with caplog.at_level("DEBUG"):
        assert clients.get_sheets_client(configured) is None

    assert "BEGIN PRIVATE KEY" not in caplog.text
    assert "AAAABBBB" not in caplog.text
