"""Shared fixtures. Nothing here touches the network or reads a real secret."""

from pathlib import Path

import pytest

FIXTURES_ROOT = Path(__file__).parent / "fixtures"

# The env vars bot/config.py reads. Cleared before every test so a developer's
# real shell environment can never leak into an assertion - or into a client.
CONFIG_ENV_VARS = [
    "ALPACA_API_KEY", "ALPACA_SECRET_KEY", "ANTHROPIC_API_KEY", "QUIVER_API_KEY",
    "GOOGLE_SERVICE_ACCOUNT_JSON", "GOOGLE_SHEET_NAME",
    "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "DRY_RUN",
    "FINNHUB_API_KEY", "SEC_CONTACT_EMAIL",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in CONFIG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def fixtures_root() -> Path:
    return FIXTURES_ROOT


@pytest.fixture
def session_dir() -> Path:
    """The recorded market-hours session. There is exactly one; globbing
    rather than hardcoding the date keeps a re-record from breaking tests."""
    matches = sorted(FIXTURES_ROOT.glob("session_*_open"))
    if not matches:
        pytest.skip(
            "No recorded session fixture. Run `python -m tools.record_fixtures` "
            "during weekday market hours."
        )
    return matches[-1]


@pytest.fixture
def agent_responses_dir() -> Path:
    return FIXTURES_ROOT / "agent_responses"


@pytest.fixture(autouse=True)
def advisory_agents_off(monkeypatch, request):
    """Pins every advisory agent (regime, ticker analysts, monitor) to `off`
    so the committed bot/models.toml modes never change what an older test
    observes. Tests of the advisory agents themselves pass `modes=` to
    gather_session_data explicitly, or mark themselves `committed_modes`."""
    if request.node.get_closest_marker("committed_modes"):
        return
    import bot.pipeline

    monkeypatch.setattr(
        bot.pipeline, "load_modes",
        lambda: {name: "off" for name in bot.pipeline.ADVISORY_AGENTS},
    )


@pytest.fixture(autouse=True)
def no_live_wire_or_playbook(monkeypatch, request):
    """The all-day wire (data/wire/, gitignored) and the live playbook change
    from hour to hour on the laptop that runs the bot. A test that gathers
    with the default `data/` directory must not see either, or it would pass
    or fail depending on when the collector last ran. Tests that pass their
    own data_dir are unaffected; tests that genuinely want the real directory
    mark themselves `real_data_dir`."""
    if request.node.get_closest_marker("real_data_dir"):
        return
    import bot.pipeline

    real_wire_path, real_load = bot.pipeline.wire_path, bot.pipeline.load_playbook
    default = Path("data")
    monkeypatch.setattr(
        bot.pipeline, "wire_path",
        lambda d: real_wire_path(d) if Path(d) != default else Path("/nonexistent/aarya-wire.sqlite"),
    )
    monkeypatch.setattr(
        bot.pipeline, "load_playbook", lambda d: real_load(d) if Path(d) != default else None
    )
    # Phase 12: beliefs, the seed and the brake (whose peak reads the real
    # transcripts) are live state too.
    real_beliefs, real_state = bot.pipeline.load_beliefs, bot.pipeline.allocation_mod.compute_state
    nowhere = Path("/nonexistent/aarya-data")
    monkeypatch.setattr(
        bot.pipeline, "load_beliefs", lambda d: real_beliefs(d) if Path(d) != default else []
    )
    monkeypatch.setattr(
        bot.pipeline.allocation_mod, "compute_state",
        lambda pf, th, pb, d: real_state(pf, th, pb, d if Path(d) != default else nowhere),
    )
