"""Scribe: transcript + dashboard.json assembly, schema conformance, and the
DRY_RUN side-effect gate (invariant 5)."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from bot.agents.base import AgentResult, CallUsage
from bot.agents.scribe import Scribe
from tests.fakes import FakeSheetsClient, FakeTelegram

SCHEMA_DIR = Path("schemas")


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads((SCHEMA_DIR / f"{name}.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def _fixed_clock():
    calls = {"n": 0}

    def clock():
        calls["n"] += 1
        return datetime(2026, 8, 13, 13, 35, calls["n"], tzinfo=timezone.utc)

    return clock


def _agent_result(agent="researcher", model="claude-haiku-4-5", payload=None) -> AgentResult:
    return AgentResult(
        agent=agent,
        model=model,
        payload=payload or {"ok": True},
        raw_text="{}",
        usage=CallUsage(320, 640, 0, 5200, 0.0034),
        failed=False,
    )


# -- transcript --------------------------------------------------------


def test_build_transcript_validates_against_schema():
    scribe = Scribe(clock=_fixed_clock())
    scribe.record_agent_result("researcher", "briefing", "Chips routed today.", _agent_result())
    scribe.record("compliance", "ruling", "All clear.", model=None)

    transcript = scribe.build_transcript(
        session_id="2026-08-13-open",
        date="2026-08-13",
        session="open",
        mode="dry_run",
        status="completed",
        equity_snapshot=Scribe.equity_snapshot(108205.25, 3.11),
    )

    errors = list(_validator("transcript").iter_errors(transcript))
    assert not errors, [e.message for e in errors]


def test_messages_are_sequential_and_ordered():
    scribe = Scribe(clock=_fixed_clock())
    scribe.record("researcher", "briefing", "first")
    scribe.record("cio", "proposal", "second")
    scribe.record("cio", "orders", "third")

    transcript = scribe.build_transcript(
        session_id="s", date="2026-08-13", session="open", mode="dry_run",
        status="completed", equity_snapshot=Scribe.equity_snapshot(100, 10),
    )

    seqs = [m["seq"] for m in transcript["messages"]]
    assert seqs == [0, 1, 2]


def test_pure_python_agent_has_null_model_and_no_cost_entry():
    scribe = Scribe(clock=_fixed_clock())
    scribe.record("compliance", "ruling", "APPROVED - rule 3", model=None)

    transcript = scribe.build_transcript(
        session_id="s", date="2026-08-13", session="open", mode="dry_run",
        status="completed", equity_snapshot=Scribe.equity_snapshot(100, 10),
    )

    assert transcript["messages"][0]["model"] is None
    assert transcript["cost"]["per_call"] == []
    assert transcript["cost"]["total_usd"] == 0


def test_cost_total_sums_per_call_usd():
    scribe = Scribe(clock=_fixed_clock())
    scribe.record_agent_result("researcher", "briefing", "a", _agent_result())
    scribe.record_agent_result(
        "cio", "proposal", "b", _agent_result(agent="cio", model="claude-sonnet-5")
    )

    transcript = scribe.build_transcript(
        session_id="s", date="2026-08-13", session="open", mode="dry_run",
        status="completed", equity_snapshot=Scribe.equity_snapshot(100, 10),
    )

    assert transcript["cost"]["total_usd"] == pytest.approx(0.0068)
    assert len(transcript["cost"]["per_call"]) == 2


def test_equity_snapshot_computes_cash_pct():
    snap = Scribe.equity_snapshot(portfolio_value=108205.25, cash=3.11)
    assert snap["portfolio_value"] == 108205.25
    assert snap["cash"] == 3.11
    assert snap["cash_pct"] == pytest.approx(3.11 / 108205.25 * 100)


def test_write_transcript_writes_to_expected_path(tmp_path):
    scribe = Scribe(clock=_fixed_clock())
    scribe.record("researcher", "briefing", "hi")
    transcript = scribe.build_transcript(
        session_id="2026-08-13-open", date="2026-08-13", session="open",
        mode="dry_run", status="completed", equity_snapshot=Scribe.equity_snapshot(100, 10),
    )

    path = scribe.write_transcript(transcript, out_dir=tmp_path)

    assert path == tmp_path / "2026-08-13-open.json"
    assert json.loads(path.read_text(encoding="utf-8"))["session_id"] == "2026-08-13-open"


# -- dashboard -----------------------------------------------------------


def test_build_dashboard_with_all_defaults_validates_against_schema():
    scribe = Scribe(clock=_fixed_clock())

    dashboard = scribe.build_dashboard(
        generated_at="2026-08-13T13:35:00+00:00",
        session_id="2026-08-13-open",
        equity_snapshot=Scribe.equity_snapshot(108205.25, 3.11),
    )

    errors = list(_validator("dashboard").iter_errors(dashboard))
    assert not errors, [e.message for e in errors]


def test_dashboard_empty_arrays_are_valid_not_placeholders():
    """schemas/dashboard.json is explicit: every array may legitimately be
    empty. A degenerate first run must not fabricate content to fill them."""
    scribe = Scribe(clock=_fixed_clock())

    dashboard = scribe.build_dashboard(
        generated_at="2026-08-13T13:35:00+00:00",
        session_id="s",
        equity_snapshot=Scribe.equity_snapshot(100, 10),
    )

    assert dashboard["holdings"] == []
    assert dashboard["recent_trades"] == []
    assert dashboard["lessons"] == []
    assert dashboard["events"] == []
    assert dashboard["performance"]["win_rate"] is None


def test_write_dashboard_writes_to_expected_path(tmp_path):
    scribe = Scribe(clock=_fixed_clock())
    dashboard = scribe.build_dashboard(
        generated_at="2026-08-13T13:35:00+00:00", session_id="s",
        equity_snapshot=Scribe.equity_snapshot(100, 10),
    )
    out_path = tmp_path / "dashboard.json"

    scribe.write_dashboard(dashboard, out_path=out_path)

    assert json.loads(out_path.read_text(encoding="utf-8"))["session_id"] == "s"


# -- DRY_RUN side effects (invariant 5) -----------------------------------


def test_dry_run_never_touches_sheets_or_telegram():
    scribe = Scribe(clock=_fixed_clock())
    sheets = FakeSheetsClient()
    telegram = FakeTelegram()

    scribe.run_side_effects(
        dry_run=True,
        sheets_client=sheets,
        telegram_client=telegram,
        archive_rows={"Sessions": [["2026-08-13", "open"]]},
        telegram_summary="Aarya Capital - OPEN session",
    )

    sheets.assert_not_called()
    telegram.assert_not_called()


def test_live_mode_negative_control_performs_both_side_effects():
    """The negative control docs/BUILD_LOG.md's Phase 1 entry calls for: a
    gate that suppressed everything unconditionally must not pass, so live
    mode has to genuinely reach both clients."""
    scribe = Scribe(clock=_fixed_clock())
    sheets = FakeSheetsClient()
    telegram = FakeTelegram()

    scribe.run_side_effects(
        dry_run=False,
        sheets_client=sheets,
        telegram_client=telegram,
        archive_rows={"Sessions": [["2026-08-13", "open"]]},
        telegram_summary="Aarya Capital - OPEN session",
    )

    # One batched call for the one worksheet that had rows, and none for the
    # three that did not (PLAN.md section 4).
    assert len(sheets.tab("Sessions").append_rows_calls) == 1
    assert sheets.append_row_count == 0
    assert telegram.call_count == 1


def test_live_mode_telegram_failure_does_not_raise():
    scribe = Scribe(clock=_fixed_clock())
    telegram = FakeTelegram(fail=True)

    scribe.run_side_effects(
        dry_run=False, telegram_client=telegram, telegram_summary="hi",
    )  # must not raise
