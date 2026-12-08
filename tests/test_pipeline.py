"""The two meetings: order of speakers, the cached block, review-only mode,
Risk enforcement in Python, and every branch of the failure-policy table.

The tests that carry this file are the ones that assert a *consequence* rather
than a call:

- `test_review_only_places_no_orders_with_the_fuse_live` runs against a
  broker fake with the Trader's fuse fully armed (`DRY_RUN=0`, a key set, a
  paper client) and asserts nothing was submitted - paired with a control
  proving the same path really does place an order when the market is open.
  Without the control, "no orders" is satisfied by a broken pipeline.
- `test_a_vetoed_ticker_never_reaches_the_broker` does the same for the veto,
  which is the one thing in this system a prompt alone was previously trusted
  to enforce.
"""

import dataclasses
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from bot.agents.base import SessionAborted
from bot.agents.scribe import Scribe
from bot.config import Config
from bot.main import build_clients
from bot.pipeline import (
    HAIKU,
    SONNET,
    Meeting,
    apply_risk_verdicts,
    attach_theses,
    build_shared_block,
    gather_session_data,
    market_is_open,
    proposals_as_orders,
)
from tests.fakes import FakeTradingClient
from tools.tokens import estimate_tokens

MOMENT = datetime(2026, 8, 13, 13, 35, tzinfo=timezone.utc)
HAIKU_MIN_CACHEABLE_TOKENS = 4096


def _config(**overrides) -> Config:
    base = Config(
        alpaca_api_key="", alpaca_secret_key="", anthropic_api_key="", quiver_api_key="",
        google_service_account_json="", google_sheet_name="Trading Bot Log",
        telegram_bot_token="", telegram_chat_id="", dry_run=True,
    )
    return dataclasses.replace(base, **overrides)


def _now():
    return MOMENT


def _canned(name: str) -> dict:
    matches = sorted(Path("tests/fixtures/agent_responses").glob(f"{name}__*.json"))
    return json.loads(matches[0].read_text(encoding="utf-8"))


def _session(fixtures_dir, session="open", *, config=None, data_dir=None, clients=None):
    """A whole meeting. Returns (result, scribe, clients)."""
    config = config or _config()
    clients = clients or build_clients(config, fixtures_dir)
    data = gather_session_data(
        clients, config, session, now=_now, data_dir=data_dir or Path("data")
    )
    scribe = Scribe(clock=_now)
    result = Meeting(data, clients, config, scribe, clock=_now, sleep=lambda _s: None).run()
    return result, scribe, clients


@pytest.fixture
def clients(session_dir):
    return build_clients(_config(), session_dir)


# ---------------------------------------------------------------------------
# Order of speakers (PLAN.md section 2)
# ---------------------------------------------------------------------------
def test_the_open_session_runs_the_five_llm_agents_in_order(session_dir):
    result, scribe, clients = _session(session_dir, "open")

    assert [c["agent"] for c in clients.llm.calls] == [
        "researcher", "cio_proposals", "challenger", "risk", "cio_orders",
    ]
    assert [c["model"] for c in clients.llm.calls] == [HAIKU, SONNET, HAIKU, HAIKU, SONNET]
    assert result.status == "completed"


def test_the_close_session_is_half_the_calls_and_ends_with_the_grader(session_dir):
    """PLAN.md section 2: no Researcher and no Challenger at the close, and the
    Grader runs at every close because that is when outcomes exist."""
    _, _, clients = _session(session_dir, "close")

    assert [c["agent"] for c in clients.llm.calls] == ["cio_proposals", "risk", "grader"]
    assert "researcher" not in {c["agent"] for c in clients.llm.calls}
    assert "challenger" not in {c["agent"] for c in clients.llm.calls}


def test_the_open_session_speaks_in_the_transcript_as_all_nine_agents(session_dir):
    _, scribe, _ = _session(session_dir, "open")
    transcript = scribe.build_transcript(
        session_id="x", date="2026-08-13", session="open", mode="dry_run",
        status="completed", equity_snapshot={"portfolio_value": 1.0, "cash": 1.0, "cash_pct": 1.0},
    )

    agents = [m["agent"] for m in transcript["messages"]]
    assert agents[0] == "analyst"
    for expected in ("researcher", "cio", "challenger", "risk", "compliance", "trader"):
        assert expected in agents


def test_the_close_session_tells_the_cio_there_is_no_briefing_by_design(session_dir):
    """The Researcher does not run at the close. Rendering that as 'the
    Researcher failed' would be a plain falsehood about the firm's own
    process, and the CIO reasons from it."""
    _, _, clients = _session(session_dir, "close")

    message = clients.llm.calls_for("cio_proposals")[0]["messages"][0]["content"]
    assert "runs only at the open, by design" in message
    assert "the Researcher failed" not in message


# ---------------------------------------------------------------------------
# The cached shared block (invariant 2, DECISIONS C1)
# ---------------------------------------------------------------------------
def test_every_call_sends_a_byte_identical_shared_block(session_dir):
    _, _, clients = _session(session_dir, "open")

    prefixes = {call["system"][0]["text"] for call in clients.llm.calls}
    assert len(prefixes) == 1, "the cached prefix changed mid-session"
    assert all(
        call["system"][0]["cache_control"] == {"type": "ephemeral"} for call in clients.llm.calls
    )


def test_agent_material_is_appended_after_the_breakpoint_never_inside_it(session_dir):
    _, _, clients = _session(session_dir, "open")

    for call in clients.llm.calls:
        message = call["messages"][0]["content"]
        assert len(call["system"]) == 1
        # The role prompts all open with the seat ("You are the Researcher at
        # Aarya Capital"); the CIO's second call is the one exception, since
        # it continues a memo the same agent already wrote.
        assert "You are the" not in call["system"][0]["text"]
        assert len(message) > 200
        assert message not in call["system"][0]["text"]


def test_the_shared_block_does_not_move_when_only_the_clock_does(session_dir):
    config = _config()
    clients = build_clients(config, session_dir)
    first = gather_session_data(clients, config, "open", now=_now).shared_block
    later = gather_session_data(
        clients, config, "open",
        now=lambda: MOMENT.replace(minute=42, second=17),
    ).shared_block

    assert first == later


@pytest.mark.parametrize(
    "scenario", ["session", "all_feeds_dead", "empty_portfolio", "market_closed"]
)
def test_the_shared_block_clears_the_haiku_floor_in_every_scenario(
    scenario, session_dir, fixtures_root, tmp_path
):
    """DECISIONS C1. Checked with **no memory files at all** - the state of
    this repo on its first run - because that is the smallest the block can
    legitimately be, and a floor that only holds once the firm has history is
    a floor that fails on day one. Below it, caching is a silent no-op."""
    directory = session_dir if scenario == "session" else fixtures_root / scenario
    config = _config()
    data = gather_session_data(
        build_clients(config, directory), config, "open", now=_now, data_dir=tmp_path
    )

    assert estimate_tokens(data.shared_block) >= HAIKU_MIN_CACHEABLE_TOKENS


def test_the_block_carries_the_charter_the_handbook_and_the_session_data(session_dir):
    config = _config()
    data = gather_session_data(build_clients(config, session_dir), config, "open", now=_now)

    assert "STRATEGY CHARTER" in data.shared_block
    assert "THE AARYA CAPITAL HANDBOOK" in data.shared_block
    assert "QUANT TABLE - HOLDINGS" in data.shared_block
    assert "THE WIRE" in data.shared_block
    assert "MSFT" in data.shared_block


def test_an_absent_feed_is_a_stated_fact_not_an_empty_heading(fixtures_root, tmp_path):
    """docs/LESSONS.md: an empty section reads as a confident empty answer -
    'there was no news today' - rather than as a gap."""
    config = _config()
    data = gather_session_data(
        build_clients(config, fixtures_root / "all_feeds_dead"), config, "open",
        now=_now, data_dir=tmp_path,
    )

    assert "the feed was unavailable, not that the day was quiet" in data.shared_block
    assert "no recorded history yet" in data.shared_block


def test_no_sleep_happens_before_the_last_agent_call(session_dir, monkeypatch):
    """The cache TTL is five minutes, so PLAN.md section 3 requires the
    pipeline to run straight through.

    Asserting "nothing ever slept" would be vacuous - a dry run submits no
    orders, so the Trader never polls and nothing sleeps whatever the pipeline
    does. This runs with the fuse live so the Trader really does poll, records
    how many LLM calls had been made at each sleep, and asserts every one of
    them happened after the last of them. The `assert slept` line is the
    control that keeps the rest of it honest.
    """
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")
    config = _config(dry_run=False)
    clients = build_clients(config, session_dir)
    clients.trading = FakeTradingClient(session_dir, paper=True)

    slept: list[int] = []
    data = gather_session_data(clients, config, "open", now=_now)
    Meeting(
        data, clients, config, Scribe(clock=_now), clock=_now,
        sleep=lambda _s: slept.append(len(clients.llm.calls)),
    ).run()

    assert slept, "the control: the Trader must really have polled for a fill"
    assert all(count == len(clients.llm.calls) for count in slept), (
        "something slept while the meeting was still making LLM calls"
    )


# ---------------------------------------------------------------------------
# Review-only mode (PLAN.md section 2, docs/LESSONS.md on cron lateness)
# ---------------------------------------------------------------------------
def test_a_closed_market_switches_the_session_to_review_only(fixtures_root):
    result, scribe, _ = _session(fixtures_root / "market_closed", "close")

    assert result.review_only is True
    assert result.mode == "review_only"
    assert result.blotter == []


def test_review_only_still_runs_the_analyst_cio_grader_and_scribe(fixtures_root):
    """The whole point of the mode: the equity snapshot, the lessons and the
    archive row are never silently dropped just because the bell rang."""
    result, scribe, clients = _session(fixtures_root / "market_closed", "close")
    transcript = scribe.build_transcript(
        session_id="x", date="2026-08-13", session="close", mode="review_only",
        status="completed", equity_snapshot={"portfolio_value": 1.0, "cash": 1.0, "cash_pct": 1.0},
    )

    agents = [m["agent"] for m in transcript["messages"]]
    assert "analyst" in agents and "cio" in agents and "grader" in agents
    assert [c["agent"] for c in clients.llm.calls] == ["cio_proposals", "risk", "grader"]
    assert result.payloads["grader"] is not None


def test_review_only_places_no_orders_with_the_fuse_live(fixtures_root, monkeypatch):
    """`review_only` has to mean zero orders reach the broker, not merely that
    a flag was set. Run with the Trader's fuse fully armed."""
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")
    closed = fixtures_root / "market_closed"
    config = _config(dry_run=False)
    clients = build_clients(config, closed)
    clients.trading = FakeTradingClient(closed, paper=True)

    result, _, _ = _session(closed, "close", config=config, clients=clients)

    assert result.review_only is True
    clients.trading.assert_no_orders()


def test_the_negative_control_an_open_market_really_does_place_orders(
    session_dir, monkeypatch
):
    """Without this, the assertion above passes on a pipeline that never
    places anything at all - a broken Compliance, a broken Trader, or a fuse
    that blocks everything would satisfy it equally."""
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")
    config = _config(dry_run=False)
    clients = build_clients(config, session_dir)
    clients.trading = FakeTradingClient(session_dir, paper=True)

    result, _, _ = _session(session_dir, "open", config=config, clients=clients)

    assert result.review_only is False
    assert len(clients.trading.submitted_orders) >= 1
    assert any(record["placed"] for record in result.blotter)


def test_an_unreadable_market_clock_fails_closed(session_dir):
    """Not knowing must never mean trade - the same rule as the Trader's fuse."""
    class Broken:
        def get_clock(self):
            raise RuntimeError("clock endpoint down")

    assert market_is_open(Broken()) is False


# ---------------------------------------------------------------------------
# Risk enforcement in Python (docs/BUILD_LOG.md's Phase 4b handoff)
# ---------------------------------------------------------------------------
VERDICTS = {
    "regime": "neutral",
    "verdicts": [
        {"ticker": "AAA", "action": "approve", "adjusted_alloc": None, "reason": "fine"},
        {"ticker": "BBB", "action": "downsize", "adjusted_alloc": 4.0, "reason": "too big"},
        {"ticker": "CCC", "action": "veto", "adjusted_alloc": None, "reason": "no"},
    ],
}


def _order(ticker, alloc, action="BUY"):
    return {"action": action, "ticker": ticker, "alloc_pct": alloc, "responds_to": ""}


def test_a_veto_drops_the_order_before_compliance_sees_it():
    kept, notes = apply_risk_verdicts([_order("CCC", 10.0)], VERDICTS)

    assert kept == []
    assert "veto" in notes[0]


def test_a_veto_drops_an_exit_too():
    """A veto is the one verdict that is unambiguous in both directions: Risk
    said this trade does not happen, and that includes a sale."""
    kept, _ = apply_risk_verdicts([_order("CCC", 100.0, action="SELL")], VERDICTS)

    assert kept == []


def test_a_downsize_clamps_to_risks_number():
    kept, notes = apply_risk_verdicts([_order("BBB", 6.0)], VERDICTS)

    assert kept[0]["alloc_pct"] == 4.0
    assert "clamped" in notes[0]


def test_a_downsize_on_a_sell_is_recorded_and_not_applied():
    """The bug this pins: `adjusted_alloc` is a percent of the *book* and a
    SELL's `alloc_pct` is a percent of the *position*, so clamping across them
    compares different units - and the result would shrink a 100% exit to a 4%
    trim, leaving 96% of a name Risk had just objected to. A smaller exit is
    more exposure, which cannot be what a risk downsize means."""
    kept, notes = apply_risk_verdicts([_order("BBB", 100.0, action="SELL")], VERDICTS)

    assert kept[0]["alloc_pct"] == 100.0
    assert "not applied" in notes[0]


def test_a_downsize_on_a_sell_with_no_number_still_does_not_shrink_the_exit():
    verdicts = {"verdicts": [{"ticker": "BBB", "action": "downsize", "adjusted_alloc": None}]}

    kept, _ = apply_risk_verdicts([_order("BBB", 100.0, action="SELL")], verdicts)

    assert kept[0]["alloc_pct"] == 100.0


def test_an_order_whose_own_size_is_not_a_number_is_dropped_on_a_downsize():
    """`min()` against a non-numeric requested size silently left the original
    value in place, so Compliance - which does parse "18" - would have placed
    18% on a verdict that said 4%."""
    kept, notes = apply_risk_verdicts([_order("BBB", "18")], VERDICTS)

    assert kept == []
    assert "no usable pair of numbers" in notes[0]


def test_a_downsize_never_raises_an_order_the_cio_already_sized_smaller():
    """`adjusted_alloc` is the size Risk will *accept*, not the size it wants.
    Taking it literally would turn a 2% order into a 4% one on a downsize."""
    kept, _ = apply_risk_verdicts([_order("BBB", 2.0)], VERDICTS)

    assert kept[0]["alloc_pct"] == 2.0


@pytest.mark.parametrize("adjusted", [None, 0, -3.0, "4%", True])
def test_a_downsize_with_no_usable_number_drops_the_buy(adjusted):
    """Risk objected to the size and named no size it would accept. That is
    not consent to the original."""
    verdicts = {"verdicts": [{"ticker": "BBB", "action": "downsize", "adjusted_alloc": adjusted}]}

    kept, notes = apply_risk_verdicts([_order("BBB", 6.0)], verdicts)

    assert kept == []
    assert "no usable pair of numbers" in notes[0]


def test_an_approved_order_passes_through_untouched():
    """The negative control: a filter that dropped everything would satisfy
    all three assertions above."""
    kept, notes = apply_risk_verdicts([_order("AAA", 12.0)], VERDICTS)

    assert kept == [_order("AAA", 12.0)]
    assert notes == []


def test_an_order_risk_never_saw_is_kept_and_flagged():
    kept, notes = apply_risk_verdicts([_order("ZZZ", 5.0)], VERDICTS)

    assert kept[0]["ticker"] == "ZZZ"
    assert "no Risk verdict" in notes[0]


def test_a_vetoed_ticker_never_reaches_the_broker(session_dir, monkeypatch):
    """End to end, with the fuse live: the CIO issuing an order for a ticker
    Risk vetoed must not put that order on the wire. The prompt says a veto
    stands; this proves the Python does."""
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")
    config = _config(dry_run=False)
    clients = build_clients(config, session_dir)
    clients.trading = FakeTradingClient(session_dir, paper=True)
    clients.llm.set_response("risk", {
        "regime": "risk_off",
        "verdicts": [
            {"ticker": "XLE", "action": "veto", "adjusted_alloc": None,
             "reason": "The book cannot carry this exit today."},
        ],
    })

    result, _, _ = _session(session_dir, "open", config=config, clients=clients)

    assert "XLE" not in [
        getattr(o, "symbol", "") for o in clients.trading.submitted_orders
    ]
    assert any("XLE" in note and "veto" in note for note in result.risk_adjustments)


def test_the_close_session_turns_proposals_into_orders_carrying_risks_reason():
    orders = proposals_as_orders(
        {"proposals": [{"action": "SELL", "ticker": "bbb", "alloc_pct": 50.0}]}, VERDICTS
    )

    assert orders[0]["ticker"] == "BBB"
    assert orders[0]["action"] == "SELL"
    assert "too big" in orders[0]["responds_to"]


# ---------------------------------------------------------------------------
# The blotter keeps the reason for the trade
# ---------------------------------------------------------------------------
def test_the_blotter_carries_the_thesis_and_conviction_from_the_proposal():
    """The orders contract carries neither, by design - the final call is the
    short one - so the blotter would otherwise record what traded and lose
    why, which is the column Phase 6's grading needs."""
    records = attach_theses(
        [{"ticker": "IREN", "thesis": None, "conviction": None}],
        {"proposals": [{"ticker": "IREN", "thesis": "Contracted milestone.", "conviction_1to10": 7}]},
    )

    assert records[0]["thesis"] == "Contracted milestone."
    assert records[0]["conviction"] == 7


def test_a_trade_with_no_matching_proposal_keeps_a_null_thesis():
    records = attach_theses([{"ticker": "ZZZ", "thesis": None}], {"proposals": []})

    assert records[0]["thesis"] is None


# ---------------------------------------------------------------------------
# The failure-policy table, end to end (invariant 3)
# ---------------------------------------------------------------------------
FAILURE_MODES = ("raise", "malformed", "truncated")


def _apply_failure(client, mode, agent):
    if mode == "raise":
        client.raise_on(agent)
    elif mode == "malformed":
        client.return_malformed_json(agent)
    else:
        client.return_stop_reason(agent, "max_tokens")


@pytest.mark.parametrize("mode", FAILURE_MODES)
def test_a_failed_researcher_does_not_stop_the_session(session_dir, mode):
    config = _config()
    clients = build_clients(config, session_dir)
    _apply_failure(clients.llm, mode, "researcher")

    result, _, _ = _session(session_dir, "open", config=config, clients=clients)

    assert result.status == "completed"
    assert result.payloads["researcher"] is None
    message = clients.llm.calls_for("cio_proposals")[0]["messages"][0]["content"]
    assert "flying without news" in message


@pytest.mark.parametrize("mode", FAILURE_MODES)
def test_a_failed_challenger_does_not_stop_the_session(session_dir, mode):
    config = _config()
    clients = build_clients(config, session_dir)
    _apply_failure(clients.llm, mode, "challenger")

    result, _, _ = _session(session_dir, "open", config=config, clients=clients)

    assert result.status == "completed"
    message = clients.llm.calls_for("cio_orders")[0]["messages"][0]["content"]
    assert "No rebuttal was filed this session" in message


@pytest.mark.parametrize("mode", FAILURE_MODES)
def test_a_failed_grader_does_not_stop_the_close_session(session_dir, mode):
    config = _config()
    clients = build_clients(config, session_dir)
    _apply_failure(clients.llm, mode, "grader")

    result, _, _ = _session(session_dir, "close", config=config, clients=clients)

    assert result.status == "completed"
    assert result.payloads["grader"] is None


@pytest.mark.parametrize("agent,status", [
    ("cio_proposals", "aborted_cio_failure"),
    ("cio_orders", "aborted_cio_failure"),
    ("risk", "aborted_risk_failure"),
])
@pytest.mark.parametrize("mode", FAILURE_MODES)
def test_a_fail_closed_agent_aborts_the_session_with_no_orders(
    session_dir, monkeypatch, agent, status, mode
):
    """Fail-closed is a property of the pipeline, not of the exception:
    `pytest.raises` proves an agent raised, this proves nothing traded."""
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")
    config = _config(dry_run=False)
    clients = build_clients(config, session_dir)
    clients.trading = FakeTradingClient(session_dir, paper=True)
    _apply_failure(clients.llm, mode, agent)

    result, scribe, _ = _session(session_dir, "open", config=config, clients=clients)

    assert result.status == status
    assert result.orders == []
    assert result.blotter == []
    clients.trading.assert_no_orders()


def test_the_grader_still_runs_when_a_close_session_aborts(session_dir):
    """A session where Risk could not answer is exactly the kind the firm most
    wants graded, and the Grader never blocks anything (invariant 3)."""
    config = _config()
    clients = build_clients(config, session_dir)
    clients.llm.raise_on("risk")

    result, _, _ = _session(session_dir, "close", config=config, clients=clients)

    assert result.status == "aborted_risk_failure"
    assert result.orders == []
    assert result.payloads.get("grader") is not None


def test_an_unexpected_error_is_recorded_as_its_own_status(session_dir, monkeypatch):
    """Not folded into a fail-closed status: `aborted_cio_failure` means the
    CIO could not decide, and writing that when Compliance raised a KeyError
    sends whoever reads the transcript looking in the wrong place."""
    import bot.pipeline as pipeline

    class Exploding:
        def __init__(self, *a, **k):
            pass

        def run(self, *a, **k):
            raise KeyError("something nobody anticipated")

    monkeypatch.setattr(pipeline, "Compliance", Exploding)

    result, scribe, _ = _session(session_dir, "open")

    assert result.status == "aborted_error"
    assert result.blotter == []
    transcript = scribe.build_transcript(
        session_id="x", date="2026-08-13", session="open", mode="dry_run",
        status=result.status,
        equity_snapshot={"portfolio_value": 1.0, "cash": 1.0, "cash_pct": 1.0},
    )
    assert any("unexpected error" in m["body"] for m in transcript["messages"])


def test_an_aborting_agents_tokens_still_reach_the_cost_log(session_dir):
    """A FAIL_CLOSED agent raises rather than returning, so this cost can only
    arrive via SessionAborted.usage - and two full Sonnet attempts is real
    money to lose from the record."""
    config = _config()
    clients = build_clients(config, session_dir)
    clients.llm.return_stop_reason("cio_proposals", "max_tokens")
    clients.llm.set_usage(input_tokens=800, output_tokens=4000,
                          cache_creation_input_tokens=0, cache_read_input_tokens=0)

    _, scribe, _ = _session(session_dir, "open", config=config, clients=clients)
    transcript = scribe.build_transcript(
        session_id="x", date="2026-08-13", session="open", mode="dry_run",
        status="aborted_cio_failure",
        equity_snapshot={"portfolio_value": 1.0, "cash": 1.0, "cash_pct": 1.0},
    )

    cio_cost = [c for c in transcript["cost"]["per_call"] if c["agent"] == "cio"]
    assert cio_cost and cio_cost[0]["input_tokens"] == 1600
    assert cio_cost[0]["model"] == SONNET
    assert transcript["cost"]["total_usd"] > 0


def test_a_failed_agents_cost_still_reaches_the_cost_log(session_dir):
    config = _config()
    clients = build_clients(config, session_dir)
    clients.llm.return_stop_reason("researcher", "max_tokens")
    clients.llm.set_usage(input_tokens=500, output_tokens=1200,
                          cache_creation_input_tokens=0, cache_read_input_tokens=0)

    _, scribe, _ = _session(session_dir, "open", config=config, clients=clients)
    transcript = scribe.build_transcript(
        session_id="x", date="2026-08-13", session="open", mode="dry_run",
        status="completed",
        equity_snapshot={"portfolio_value": 1.0, "cash": 1.0, "cash_pct": 1.0},
    )

    researcher = [c for c in transcript["cost"]["per_call"] if c["agent"] == "researcher"]
    assert len(researcher) == 1
    assert researcher[0]["input_tokens"] == 1000  # both attempts


# ---------------------------------------------------------------------------
# The Researcher's candidates
# ---------------------------------------------------------------------------
def test_candidate_rows_reach_the_cio_but_never_the_cached_block(session_dir):
    """They cannot go in the block - it was built and cached before the
    Researcher spoke - so they ride after the breakpoint, in the CIO's own
    message."""
    _, _, clients = _session(session_dir, "open")

    call = clients.llm.calls_for("cio_proposals")[0]
    assert "QUANT TABLE - CANDIDATES NAMED IN THE BRIEFING" in call["messages"][0]["content"]
    assert "CANDIDATES NAMED IN THE BRIEFING" not in call["system"][0]["text"]


def test_a_candidate_the_analyst_can_price_arrives_with_its_quant_row(session_dir):
    _, _, clients = _session(session_dir, "open")

    message = clients.llm.calls_for("cio_proposals")[0]["messages"][0]["content"]
    candidates = _canned("researcher")["candidates"]
    assert any(c["ticker"] in message for c in candidates)


def test_a_failed_researcher_leaves_the_candidate_section_stated_as_absent(session_dir):
    config = _config()
    clients = build_clients(config, session_dir)
    clients.llm.raise_on("researcher")

    _session(session_dir, "open", config=config, clients=clients)

    message = clients.llm.calls_for("cio_proposals")[0]["messages"][0]["content"]
    # Phase 12: the safe sleeve's T-bill ETFs always get rows; nothing the
    # failed Researcher would have named appears.
    assert "SGOV" in message
    assert "IREN" not in message


def test_proposals_as_orders_carries_sleeve() -> None:
    orders = proposals_as_orders(
        {"proposals": [{"action": "BUY", "ticker": "SPY", "alloc_pct": 5, "sleeve": "core", "horizon": "years"},
                       {"action": "BUY", "ticker": "XYZ", "alloc_pct": 5}]},
        None,
    )
    assert (orders[0]["sleeve"], orders[0]["horizon"]) == ("core", "years")
    assert (orders[1]["sleeve"], orders[1]["horizon"]) == ("tactical", "weeks")
