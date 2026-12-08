"""bot/config.py is the only file allowed to read os.environ, so these tests
are the whole contract for how environment reaches the rest of the bot."""

from bot.config import Config, load_config


def test_loads_every_var_from_environment(monkeypatch):
    monkeypatch.setenv("ALPACA_API_KEY", "ak")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "sk")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic")
    monkeypatch.setenv("QUIVER_API_KEY", "quiver")
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", '{"type":"service_account"}')
    monkeypatch.setenv("GOOGLE_SHEET_NAME", "My Sheet")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tg-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")

    config = load_config()

    assert config.alpaca_api_key == "ak"
    assert config.alpaca_secret_key == "sk"
    assert config.anthropic_api_key == "anthropic"
    assert config.quiver_api_key == "quiver"
    assert config.google_service_account_json == '{"type":"service_account"}'
    assert config.google_sheet_name == "My Sheet"
    assert config.telegram_bot_token == "tg-token"
    assert config.telegram_chat_id == "12345"


def test_missing_vars_never_raise():
    """Tests and --fixtures runs must be able to build a Config with no real
    secrets present at all. Raising here would make offline runs impossible."""
    config = load_config()

    assert config.alpaca_api_key == ""
    assert config.anthropic_api_key == ""
    assert config.quiver_api_key == ""
    assert config.google_sheet_name == "Trading Bot Log"


def test_dry_run_is_true_only_for_exactly_1(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    assert load_config().dry_run is True


def test_dry_run_defaults_to_false_when_unset():
    assert load_config().dry_run is False


def test_dry_run_is_false_for_other_values(monkeypatch):
    """"0", "", "true" and "false" all mean not-a-dry-run. Only "1" enables it,
    matching .claude/settings.json and the workflow env block."""
    for value in ("0", "", "true", "false", "yes"):
        monkeypatch.setenv("DRY_RUN", value)
        assert load_config().dry_run is False, f"DRY_RUN={value!r} should be False"


def test_config_is_frozen():
    """Immutable so nothing downstream can flip a credential or a dry-run flag
    mid-session."""
    import dataclasses
    import pytest

    config = load_config()
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.dry_run = True  # type: ignore[misc]


def test_config_has_no_paper_field():
    """paper=True is a literal in bot/clients.py, never configuration.
    If this test ever fails, the safety switch has become a parameter."""
    field_names = {f.name for f in Config.__dataclass_fields__.values()}
    assert not {n for n in field_names if "paper" in n or "live" in n}
