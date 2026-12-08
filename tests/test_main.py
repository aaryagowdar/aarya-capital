"""The outside of a session: the --fixtures client swap, everything written
after the meeting, and the DRY_RUN gates.

`tests/test_pipeline.py` covers the meeting itself. These tests are about what
survives it - a transcript, a dashboard, the rolling data files - because a
session that is not recorded may as well not have happened, and that has to
hold for an aborted and a review-only session as much as a completed one.
"""

import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from bot.archive import WORKSHEETS
from bot.config import Config
from bot.main import build_clients, main, run_session, write_lessons, write_trades
from bot.pipeline import SessionClients
from tests.fakes import FakeSheetsClient, FakeTelegram

SCHEMA_DIR = Path("schemas")


def _fixed_now():
    return datetime(2026, 8, 13, 13, 35, tzinfo=timezone.utc)


def _dry_run_config() -> Config:
    return Config(
        alpaca_api_key="", alpaca_secret_key="", anthropic_api_key="", quiver_api_key="",
        google_service_account_json="", google_sheet_name="Trading Bot Log",
        telegram_bot_token="", telegram_chat_id="", dry_run=True,
    )


def _live_config() -> Config:
    return dataclasses.replace(_dry_run_config(), dry_run=False)


@pytest.fixture
def clients(session_dir):
    return build_clients(_dry_run_config(), session_dir)


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads((SCHEMA_DIR / f"{name}.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def _run(config, session, clients, tmp_path, **kwargs):
    return run_session(
        config, session, clients, now=_fixed_now, data_dir=tmp_path,
        sleep=lambda _s: None, **kwargs,
    )


# ---------------------------------------------------------------------------
# The client swap
# ---------------------------------------------------------------------------
def test_build_clients_with_fixtures_returns_fakes_for_every_feed(session_dir):
    from tests.fakes import (
        FakeAnthropicClient, FakeDataClient, FakeNewsClient, FakeTradingClient,
    )

    clients = build_clients(_dry_run_config(), session_dir)

    assert isinstance(clients, SessionClients)
    assert isinstance(clients.trading, FakeTradingClient)
    assert isinstance(clients.data, FakeDataClient)
    assert isinstance(clients.news, FakeNewsClient)
    assert isinstance(clients.llm, FakeAnthropicClient)
    # RSS, Quiver and yfinance are callables rather than clients; if any of
    # them fell through to the real one, a fixture run would hit the network.
    assert clients.http_get is not None
    assert clients.info_getter is not None
    assert clients.calendar_getter is not None


def test_build_clients_agent_responses_dir_is_sibling_of_fixtures_dir(session_dir):
    clients = build_clients(_dry_run_config(), session_dir)
    assert clients.llm.fixtures_dir == session_dir.parent / "agent_responses"


# ---------------------------------------------------------------------------
# What gets written
# ---------------------------------------------------------------------------
def test_run_session_writes_a_schema_valid_transcript(clients, tmp_path):
    transcript = _run(_dry_run_config(), "open", clients, tmp_path)

    errors = list(_validator("transcript").iter_errors(transcript))
    assert not errors, [e.message for e in errors]
    assert transcript["status"] == "completed"
    assert transcript["mode"] == "dry_run"
    assert (tmp_path / "transcripts" / "2026-08-13-open.json").exists()


def test_run_session_writes_a_schema_valid_dashboard(clients, tmp_path):
    _run(_dry_run_config(), "open", clients, tmp_path)

    dashboard = json.loads((tmp_path / "dashboard.json").read_text(encoding="utf-8"))
    errors = list(_validator("dashboard").iter_errors(dashboard))
    assert not errors, [e.message for e in errors]


def test_a_review_only_session_is_recorded_as_review_only(fixtures_root, tmp_path):
    clients = build_clients(_dry_run_config(), fixtures_root / "market_closed")

    transcript = _run(_dry_run_config(), "close", clients, tmp_path)

    assert transcript["mode"] == "review_only"
    assert not list(_validator("transcript").iter_errors(transcript))


def test_an_aborted_session_is_still_written_in_full(clients, tmp_path):
    clients.llm.raise_on("cio_proposals")

    transcript = _run(_dry_run_config(), "open", clients, tmp_path)

    assert transcript["status"] == "aborted_cio_failure"
    assert (tmp_path / "transcripts" / "2026-08-13-open.json").exists()
    assert (tmp_path / "dashboard.json").exists()
    assert transcript["equity_snapshot"]["portfolio_value"] == pytest.approx(108205.25)


def test_the_dashboard_carries_this_sessions_own_output(clients, tmp_path):
    _run(_dry_run_config(), "open", clients, tmp_path)
    dashboard = json.loads((tmp_path / "dashboard.json").read_text(encoding="utf-8"))

    assert dashboard["top_story"]["headline"]
    assert [h["ticker"] for h in dashboard["holdings"]]
    assert [v["ticker"] for v in dashboard["verdicts"]["risk"]]
    assert [v["ticker"] for v in dashboard["verdicts"]["compliance"]]
    assert {a["name"] for a in dashboard["agents"]} == {
        "analyst", "researcher", "cio", "challenger", "risk",
        "compliance", "trader", "grader", "scribe",
    }


def test_an_ungraded_agent_gets_a_null_grade_not_an_invented_one(clients, tmp_path):
    """A fabricated 'C' would enter the report-card history as though it had
    been earned. The open session has no Grader, and with no prior close
    transcript there is nothing to carry forward either."""
    _run(_dry_run_config(), "open", clients, tmp_path)
    dashboard = json.loads((tmp_path / "dashboard.json").read_text(encoding="utf-8"))

    assert all(agent["grade"] is None for agent in dashboard["agents"])


def test_the_pure_python_agents_carry_a_null_model(clients, tmp_path):
    _run(_dry_run_config(), "open", clients, tmp_path)
    dashboard = json.loads((tmp_path / "dashboard.json").read_text(encoding="utf-8"))

    models = {a["name"]: a["model"] for a in dashboard["agents"]}
    assert models["analyst"] is None and models["compliance"] is None
    assert models["cio"] == "claude-sonnet-5"
    assert models["risk"] == "claude-haiku-4-5"


def test_the_month_cost_comes_from_the_ledger_not_the_transcripts(clients, tmp_path):
    _run(_dry_run_config(), "open", clients, tmp_path)
    _run(_dry_run_config(), "close", clients, tmp_path)

    dashboard = json.loads((tmp_path / "dashboard.json").read_text(encoding="utf-8"))
    ledger = json.loads((tmp_path / "costs.json").read_text(encoding="utf-8"))
    assert [row["session_id"] for row in ledger] == ["2026-08-13-open", "2026-08-13-close"]
    assert dashboard["performance"]["api_cost_month_usd"] == pytest.approx(
        sum(row["usd"] for row in ledger), abs=1e-4  # the field is reported to 4dp
    )


def test_the_month_cost_survives_the_transcript_prune(clients, tmp_path):
    """The defect this pins: the month cost was summed over data/transcripts/,
    which is a rolling 20-session window against a ~42-session month, and the
    prune ran first. From the 21st session onward the dashboard silently
    reported roughly half the month's spend - the exact opposite of what cost
    metering is for."""
    transcripts = tmp_path / "transcripts"
    transcripts.mkdir(parents=True)
    ledger = [
        {"session_id": f"2026-08-{day:02d}-open", "date": f"2026-08-{day:02d}", "usd": 0.10}
        for day in range(1, 13)
    ]
    (tmp_path / "costs.json").write_text(json.dumps(ledger), encoding="utf-8")
    for day in range(1, 26):
        (transcripts / f"2026-08-{day:02d}-close.json").write_text("{}", encoding="utf-8")

    _run(_dry_run_config(), "open", clients, tmp_path)

    dashboard = json.loads((tmp_path / "dashboard.json").read_text(encoding="utf-8"))
    assert len(list(transcripts.glob("*.json"))) == 20  # the prune really happened
    assert dashboard["performance"]["api_cost_month_usd"] > 1.19  # all 12 earlier sessions


def test_re_running_a_session_replaces_its_cost_rather_than_doubling_it(clients, tmp_path):
    _run(_dry_run_config(), "open", clients, tmp_path)
    first = json.loads((tmp_path / "costs.json").read_text(encoding="utf-8"))
    _run(_dry_run_config(), "open", clients, tmp_path)
    second = json.loads((tmp_path / "costs.json").read_text(encoding="utf-8"))

    assert len(first) == len(second) == 1
    assert first[0]["usd"] == pytest.approx(second[0]["usd"])


def test_an_open_session_carries_the_last_report_cards_forward(clients, tmp_path):
    """The Grader only runs at the close, so rebuilding the dashboard every
    morning with no cards blanked every grade for the whole trading day."""
    _run(_dry_run_config(), "close", clients, tmp_path)
    after_close = json.loads((tmp_path / "dashboard.json").read_text(encoding="utf-8"))

    _run(_dry_run_config(), "open", clients, tmp_path)
    after_open = json.loads((tmp_path / "dashboard.json").read_text(encoding="utf-8"))

    graded = {a["name"]: a["grade"] for a in after_close["agents"] if a["grade"]}
    assert graded, "the control: the close session really did issue report cards"
    assert {a["name"]: a["grade"] for a in after_open["agents"] if a["grade"]} == graded


# ---------------------------------------------------------------------------
# Rolling data files
# ---------------------------------------------------------------------------
def test_a_fixture_run_never_writes_the_firms_memory(clients, tmp_path):
    """The defect this pins: the documented verification command wrote canned
    Grader output into data/lessons.json, which gather_session_data reads back
    into every future session's shared block. A fabricated lesson about trades
    that never happened then becomes something the firm reasons from forever.
    """
    prior = [{"date": "2026-01-01", "summary": "A real lesson from a real session."}]
    (tmp_path / "lessons.json").write_text(json.dumps(prior), encoding="utf-8")
    (tmp_path / "trades.json").write_text("[]", encoding="utf-8")

    _run(_dry_run_config(), "close", clients, tmp_path, memory_writes=False)

    assert json.loads((tmp_path / "lessons.json").read_text(encoding="utf-8")) == prior
    # Nor the cost ledger: a fixture run's spend never happened either.
    assert not (tmp_path / "costs.json").exists()
    # The outputs are still written - they are what the contract gate reads.
    assert (tmp_path / "dashboard.json").exists()
    assert (tmp_path / "transcripts" / "2026-08-13-close.json").exists()


def test_the_control_a_real_run_does_write_the_firms_memory(clients, tmp_path):
    """Without this, the assertion above is satisfied by a session that never
    records a lesson at all. `memory_writes` is about *fixtures*, not DRY_RUN:
    a real dry run against the live API produces real lessons and keeps them.
    """
    (tmp_path / "lessons.json").write_text("[]", encoding="utf-8")

    _run(_dry_run_config(), "close", clients, tmp_path, memory_writes=True)

    assert json.loads((tmp_path / "lessons.json").read_text(encoding="utf-8"))


def test_the_cli_passes_memory_writes_false_for_a_fixture_run(session_dir, cli, tmp_path):
    prior = [{"date": "2026-01-01", "summary": "A real lesson."}]
    (tmp_path / "lessons.json").write_text(json.dumps(prior), encoding="utf-8")

    main(["--dry-run", "--fixtures", str(session_dir), "--session", "close"])

    assert json.loads((tmp_path / "lessons.json").read_text(encoding="utf-8")) == prior


def test_a_dry_run_appends_no_trades_because_none_were_placed(clients, tmp_path):
    (tmp_path / "trades.json").write_text("[]", encoding="utf-8")

    _run(_dry_run_config(), "open", clients, tmp_path)

    assert json.loads((tmp_path / "trades.json").read_text(encoding="utf-8")) == []


def test_only_orders_that_reached_the_market_are_appended(tmp_path):
    """A file called trades.json must never contain a trade that did not
    happen: a dry run, a failed submission and a rejected order are all in the
    transcript and none of them is a trade."""
    blotter = [
        {"date": "2026-08-13", "session": "open", "ticker": "MSFT", "action": "BUY", "qty": 3,
         "intended_price": 500.0, "fill_price": 501.0, "slippage_pct": 0.2,
         "placed": True, "status": "filled"},
        {"date": "2026-08-13", "session": "open", "ticker": "NVDA", "action": "BUY", "qty": 1,
         "intended_price": 180.0, "fill_price": None, "slippage_pct": None,
         "placed": False, "status": "skipped_dry_run"},
        {"date": "2026-08-13", "session": "open", "ticker": "F", "action": "BUY", "qty": 9,
         "intended_price": 12.0, "fill_price": None, "slippage_pct": None,
         "placed": True, "status": "rejected"},
    ]

    trades = write_trades(tmp_path / "trades.json", [], blotter)

    assert [t["ticker"] for t in trades] == ["MSFT"]


def test_the_trade_file_is_a_rolling_window(tmp_path):
    prior = [{"ticker": f"T{i}", "date": "2026-01-01"} for i in range(80)]

    trades = write_trades(tmp_path / "trades.json", prior, [])

    assert len(trades) == 60
    assert trades[-1]["ticker"] == "T79"


def test_a_close_session_appends_the_graders_lessons(clients, tmp_path):
    (tmp_path / "lessons.json").write_text("[]", encoding="utf-8")

    _run(_dry_run_config(), "close", clients, tmp_path)

    lessons = json.loads((tmp_path / "lessons.json").read_text(encoding="utf-8"))
    assert lessons, "the Grader ran but nothing was written down"
    assert lessons[0]["date"] == "2026-08-13"
    # The dashboard renders date and summary; the file keeps the parts that
    # make a lesson usable next session (PLAN.md section 7 rule 6).
    assert lessons[0]["how_to_apply"]


def test_a_grader_that_returned_nothing_writes_nothing(tmp_path):
    """An honest empty list is a legitimate result and must not overwrite the
    firm's memory with one."""
    prior = [{"date": "2026-01-01", "summary": "Something learned earlier."}]

    lessons = write_lessons(tmp_path / "lessons.json", prior, None, "2026-08-13")

    assert lessons == prior
    assert not (tmp_path / "lessons.json").exists()


def test_transcripts_are_pruned_to_the_rolling_window(clients, tmp_path):
    transcripts = tmp_path / "transcripts"
    transcripts.mkdir(parents=True)
    for day in range(1, 26):
        (transcripts / f"2026-07-{day:02d}-open.json").write_text("{}", encoding="utf-8")

    _run(_dry_run_config(), "open", clients, tmp_path)

    assert len(list(transcripts.glob("*.json"))) == 20
    assert (transcripts / "2026-08-13-open.json").exists()


# ---------------------------------------------------------------------------
# DRY_RUN (invariant 5)
# ---------------------------------------------------------------------------
def test_dry_run_never_touches_sheets_or_telegram(clients, tmp_path):
    sheets, telegram = FakeSheetsClient(), FakeTelegram()

    _run(_dry_run_config(), "open", clients, tmp_path,
         sheets_client=sheets, telegram_client=telegram)

    sheets.assert_not_called()
    telegram.assert_not_called()


def test_dry_run_still_writes_every_data_file(clients, tmp_path):
    """The one thing DRY_RUN must NOT suppress - without it the dashboard and
    the transcripts would be empty in exactly the mode used to develop them."""
    _run(_dry_run_config(), "open", clients, tmp_path)

    assert (tmp_path / "dashboard.json").exists()
    assert (tmp_path / "transcripts" / "2026-08-13-open.json").exists()


def test_a_fixture_run_never_writes_a_thesis(clients, tmp_path):
    """theses.json is firm memory on the same terms as trades.json and
    lessons.json: it is read back into the next session's shared block and
    graded against, so a canned thesis written from a fixture would be
    reasoned from forever."""
    _run(_dry_run_config(), "open", clients, tmp_path, memory_writes=False)

    assert not (tmp_path / "theses.json").exists()


def test_the_control_a_real_run_does_write_theses(clients, tmp_path):
    """Without this, the test above would pass against a run_session that had
    stopped writing theses.json under any conditions at all."""
    _run(_dry_run_config(), "open", clients, tmp_path, memory_writes=True)

    written = json.loads((tmp_path / "theses.json").read_text(encoding="utf-8"))
    assert set(written) == {"open", "archived", "last_updated"}


def test_the_control_live_mode_reaches_sheets_and_telegram(clients, tmp_path):
    sheets, telegram = FakeSheetsClient(), FakeTelegram()

    _run(_live_config(), "open", clients, tmp_path,
         sheets_client=sheets, telegram_client=telegram)

    # The Sessions worksheet always has exactly one row - one per session - so
    # it is the one that proves the archive was genuinely reached whatever the
    # session traded. Asserting a total call count instead would silently pass
    # if the archive degraded to writing only that sheet.
    assert len(sheets.tab("Sessions").append_rows_calls) == 1
    assert sheets.append_rows_count <= len(WORKSHEETS)
    assert sheets.append_row_count == 0
    assert telegram.call_count == 1
    assert telegram.messages[0].startswith("Aarya Capital - OPEN session")


def test_a_telegram_failure_never_kills_the_session(clients, tmp_path):
    transcript = _run(
        _live_config(), "open", clients, tmp_path, telegram_client=FakeTelegram(fail=True)
    )

    assert transcript["status"] == "completed"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
@pytest.fixture
def cli(monkeypatch, tmp_path):
    """The real `main()`, redirected to write under tmp_path instead of the
    repo's own data/. Everything else - argument parsing, the client swap, the
    notifier, the exit code - is the production path."""
    import bot.main as module

    real_run = module.run_session
    real_build = module.build_clients
    failures: list[str] = []

    def build(config, fixtures_dir):
        clients = real_build(config, fixtures_dir)
        for agent in failures:
            clients.llm.raise_on(agent)
        return clients

    def run(config, session, clients, **kwargs):
        kwargs.update(data_dir=tmp_path, sleep=lambda _s: None, now=_fixed_now)
        return real_run(config, session, clients, **kwargs)

    monkeypatch.setattr(module, "build_clients", build)
    monkeypatch.setattr(module, "run_session", run)
    return failures


def test_the_cli_exits_zero_on_a_completed_session(session_dir, cli):
    assert main(["--dry-run", "--fixtures", str(session_dir), "--session", "open"]) == 0


def test_the_cli_exits_nonzero_on_an_aborted_session(session_dir, cli):
    """The workflow reads this exit code, so a fail-closed abort has to be
    visibly a failure rather than a quiet zero."""
    cli.append("risk")

    assert main(["--dry-run", "--fixtures", str(session_dir), "--session", "open"]) == 1


def test_the_cli_requires_a_session(session_dir):
    with pytest.raises(SystemExit):
        main(["--dry-run", "--fixtures", str(session_dir)])
