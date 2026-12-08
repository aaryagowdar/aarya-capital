"""The five LLM agents - Researcher, CIO, Challenger, Risk Manager, Grader.

There is no test that can score a prompt, which is why the phases that wrote
these are small and separate. What *is* testable, and what this file pins:

- the output validates against its schema when the model behaves; and
- **the correct failure branch is taken on each of the three failure modes** -
  a raised transport error, malformed JSON, and `stop_reason: "max_tokens"`.
  Researcher and Challenger fail open, CIO and Risk fail closed, the Grader
  never blocks, and an agent whose failure path was never executed has not
  been tested at all.

Plus the mechanical properties that are cheap to get wrong and expensive to
notice live: the C2 token budget, the Sonnet-only `effort` rule, the
byte-identical shared block that makes the two Sonnet calls share a cache,
and - the subtle one - **the CIO's reasoning never reaching the Challenger**
(PLAN.md section 7 rule 4). That last one has no runtime failure signal at
all: leak the thesis in and the system still runs, still produces rebuttals,
and quietly stops being a red team.
"""

import json
from pathlib import Path

import jsonschema
import pytest

from bot.agents.base import SessionAborted, load_prompt, load_schema
from bot.agents.challenger import (
    CHALLENGER_MAX_TOKENS,
    VISIBLE_PROPOSAL_FIELDS,
    Challenger,
    concern_levels,
    rebuttal_summary,
    strip_reasoning,
)
from bot.agents.cio import (
    CIO_MAX_TOKENS,
    SESSION_BRIEFS,
    CIO,
    orders_summary,
    proposal_summary,
    vetoed_tickers,
)
from bot.agents.compliance import Compliance, orders_from_payload
from bot.agents.grader import (
    GRADER_MAX_TOKENS,
    Grader,
    grader_summary,
    lessons_from,
    render_meeting,
    report_cards,
    superseded_summaries,
)
from bot.agents.researcher import (
    RESEARCHER_MAX_TOKENS,
    Researcher,
    briefing_summary,
    candidate_tickers,
)
from bot.agents.risk import (
    RISK_MAX_TOKENS,
    VIXY_SPIKE_PCT,
    Risk,
    compute_risk_inputs,
    drawdown_stats,
    regime_call,
    risk_summary,
    verdict_by_ticker,
)
from bot.agents.trader import Trader
from tests.fakes import FakeAnthropicClient, FakeTradingClient

# Long enough to stand in for a real session block; the real one is assembled
# in Phase 4c and has to clear Haiku's 4096-token floor (DECISIONS C1).
SHARED_BLOCK = "AARYA CAPITAL - session context\n" + ("portfolio and quant tables. " * 40)

FAILURE_MODES = ["raises", "malformed_json", "max_tokens"]


def apply_failure(client: FakeAnthropicClient, mode: str, agent_key: str) -> None:
    if mode == "raises":
        client.raise_on(agent_key)
    elif mode == "malformed_json":
        client.return_malformed_json(agent_key)
    elif mode == "max_tokens":
        client.return_stop_reason(agent_key, "max_tokens")
    else:  # pragma: no cover - guards against a typo'd parametrization
        raise AssertionError(f"unknown failure mode {mode!r}")


@pytest.fixture
def client(agent_responses_dir):
    return FakeAnthropicClient(fixtures_dir=agent_responses_dir)


@pytest.fixture
def briefing(agent_responses_dir):
    return json.loads(
        (agent_responses_dir / "researcher__claude-haiku-4-5.json").read_text(encoding="utf-8")
    )


@pytest.fixture
def proposals(agent_responses_dir):
    return json.loads(
        (agent_responses_dir / "cio_proposals__claude-sonnet-5.json").read_text(encoding="utf-8")
    )


@pytest.fixture
def rebuttals(agent_responses_dir):
    return json.loads(
        (agent_responses_dir / "challenger__claude-haiku-4-5.json").read_text(encoding="utf-8")
    )


@pytest.fixture
def verdicts(agent_responses_dir):
    return json.loads(
        (agent_responses_dir / "risk__claude-haiku-4-5.json").read_text(encoding="utf-8")
    )


# ---------------------------------------------------------------------------
# Researcher - happy path
# ---------------------------------------------------------------------------
def test_researcher_output_validates_against_its_schema(client):
    result = Researcher(client).brief(SHARED_BLOCK)

    assert result.failed is False
    jsonschema.validate(result.payload, load_schema("researcher"))
    assert 5 <= len(result.payload["candidates"]) <= 8


def test_researcher_is_a_haiku_agent_on_its_plan_budget(client):
    Researcher(client).brief(SHARED_BLOCK)
    call = client.calls_for("researcher")[0]

    assert call["model"] == "claude-haiku-4-5"
    # Phase 11: 6-12 candidates overran the plan's 1200 live (DECISIONS C10).
    assert call["max_tokens"] == RESEARCHER_MAX_TOKENS == 2400
    # C4: effort 400s on Haiku, and `thinking` is never sent by this codebase.
    assert "effort" not in (call["output_config"] or {})
    assert call["thinking"] is None


def test_researcher_sends_the_prompt_after_the_cached_shared_block(client):
    """Invariant 2: the shared block carries the cache breakpoint and the
    agent-specific material is appended after it, never before."""
    Researcher(client).brief(SHARED_BLOCK)
    call = client.calls_for("researcher")[0]

    assert call["system"][0]["text"] == SHARED_BLOCK
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert call["messages"][0]["content"] == load_prompt("researcher")


def test_the_researcher_prompt_states_its_boundary_and_the_empty_events_case():
    """PLAN.md section 7 rule 2, and the one instruction that stops a
    rate-limited yfinance from being papered over with invented events."""
    prompt = load_prompt("researcher").lower()

    assert "you do not recommend trades" in prompt
    assert "empty list is the correct answer" in prompt
    assert "only news the cio sees" in prompt


def test_candidate_tickers_dedups_uppercases_and_keeps_order(briefing):
    assert candidate_tickers(briefing)[:3] == ["IREN", "CRWV", "MSFT"]
    assert candidate_tickers({"candidates": [{"ticker": "msft"}, {"ticker": "MSFT"}]}) == ["MSFT"]
    assert candidate_tickers(None) == []


def test_briefing_summary_never_returns_an_empty_string(briefing):
    assert briefing_summary(briefing).startswith("Cooler inflation print")
    assert briefing_summary({"top_story": {"headline": ""}, "market_summary": "Mood."}) == "Mood."
    assert "No briefing today" in briefing_summary(None)


# ---------------------------------------------------------------------------
# Researcher - fails OPEN on all three failure modes
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("mode", FAILURE_MODES)
def test_researcher_fails_open(client, mode, caplog):
    """A dead Researcher means the CIO works without news, flagged in the
    transcript. It must never take the session down with it."""
    apply_failure(client, mode, "researcher")

    with caplog.at_level("WARNING"):
        result = Researcher(client).brief(SHARED_BLOCK)

    assert result.failed is True
    assert result.payload is None
    assert result.error
    assert "FAIL_OPEN" in caplog.text
    # Cost is still reported: a retried call is billed twice.
    assert result.usage.usd >= 0


@pytest.mark.parametrize("mode", ["malformed_json", "max_tokens"])
def test_researcher_retries_once_before_giving_up(client, mode):
    """C3: structured outputs do not protect against max_tokens or a refusal,
    so exactly one retry survives for those."""
    apply_failure(client, mode, "researcher")
    Researcher(client).brief(SHARED_BLOCK)

    assert len(client.calls_for("researcher")) == 2


def test_a_raised_transport_error_is_not_retried(client):
    """Deliberate reading of C3, flagged in the Phase 2 review: only JSON and
    stop_reason failures retry. Pinned so a change here is a decision."""
    client.raise_on("researcher")
    Researcher(client).brief(SHARED_BLOCK)

    assert len(client.calls_for("researcher")) == 1


# ---------------------------------------------------------------------------
# CIO - happy path, both calls
# ---------------------------------------------------------------------------
def test_cio_proposals_validate_against_the_schema(client, briefing):
    result = CIO(client).propose(SHARED_BLOCK, session="open", briefing=briefing)

    assert result.failed is False
    jsonschema.validate(result.payload, load_schema("cio_proposals"))
    assert len(result.payload["proposals"]) <= 4


def test_cio_orders_validate_against_the_schema(client, briefing, rebuttals, verdicts):
    proposals = CIO(client).propose(SHARED_BLOCK, session="open", briefing=briefing).payload
    result = CIO(client).finalize(
        SHARED_BLOCK, proposals=proposals, rebuttals=rebuttals, verdicts=verdicts
    )

    assert result.failed is False
    jsonschema.validate(result.payload, load_schema("cio_orders"))


def test_cio_runs_on_sonnet_at_the_c2_budget(client, briefing):
    """C2: at PLAN.md's original 1500 the CIO truncates mid-JSON, the parse
    fails, and the fail-closed policy aborts the session - every session.
    4000 (C2's original number) was itself proven insufficient live on
    2026-08-14 - see the addendum in docs/DECISIONS.md - so this now pins
    8000, not a literal, so the floor moves with the constant on purpose."""
    cio = CIO(client)
    cio.propose(SHARED_BLOCK, session="open", briefing=briefing)
    cio.finalize(SHARED_BLOCK, proposals=None, rebuttals=None, verdicts=None)

    for call in client.calls:
        assert call["model"] == "claude-sonnet-5"
        assert call["max_tokens"] == CIO_MAX_TOKENS == 8000
        assert call["thinking"] is None  # omitted means adaptive on Sonnet 5


def test_cio_defaults_to_medium_effort_not_the_sonnet_5_implicit_high(client, briefing):
    """DECISIONS.md C2's second addendum, 2026-08-14: omitting `effort` on
    claude-sonnet-5 is documented as equivalent to its `high` default, and
    `high` truncated live at 8000 output tokens on two separate runs the same
    day. A caller that constructs CIO() with no `effort` kwarg - which is
    every real call site in bot/pipeline.py - must get `medium`, not the
    Sonnet-5 implicit `high`, without having to know to ask for it."""
    cio = CIO(client)
    cio.propose(SHARED_BLOCK, session="open", briefing=briefing)
    cio.finalize(SHARED_BLOCK, proposals=None, rebuttals=None, verdicts=None)

    for call in client.calls:
        assert call["output_config"]["effort"] == "medium"


def test_both_sonnet_calls_send_a_byte_identical_shared_block(client, briefing, verdicts):
    """The Sonnet cache written by call 1 is read by call 2 - that is where
    caching actually pays in this design. One byte of drift in the prefix and
    the second call silently pays full price."""
    cio = CIO(client)
    proposals = cio.propose(SHARED_BLOCK, session="open", briefing=briefing).payload
    cio.finalize(SHARED_BLOCK, proposals=proposals, rebuttals=None, verdicts=verdicts)

    blocks = [call["system"][0]["text"] for call in client.calls]
    assert len(blocks) == 2
    assert blocks[0] == blocks[1]
    # ...and the session's own output went into the appended message instead.
    assert "IREN" in client.calls[1]["messages"][0]["content"]


def test_the_two_calls_use_different_schemas(client, briefing):
    cio = CIO(client)
    cio.propose(SHARED_BLOCK, session="open", briefing=briefing)
    cio.finalize(SHARED_BLOCK, proposals=None, rebuttals=None, verdicts=None)

    schemas = [call["output_config"]["format"]["schema"]["$id"] for call in client.calls]
    assert schemas == ["cio_proposals.json", "cio_orders.json"]


@pytest.mark.parametrize("session", ["open", "close"])
def test_the_session_brief_is_interpolated(client, briefing, session):
    message = CIO(client).build_proposal_message(session, briefing)

    assert SESSION_BRIEFS[session] in message
    assert "{session_brief}" not in message
    assert SESSION_BRIEFS["close" if session == "open" else "open"] not in message


def test_an_unknown_session_is_a_build_error_not_a_silent_default(client, briefing):
    with pytest.raises(ValueError, match="session must be one of"):
        CIO(client).build_proposal_message("premarket", briefing)


def test_a_failed_researcher_is_stated_plainly_to_the_cio(client):
    """Fail-open has to reach the CIO as a fact, not as an empty section it
    might read as 'there was no news today'."""
    message = CIO(client).build_proposal_message("open", None)
    assert "No briefing today" in message
    assert "flying without news" in message


def test_the_orders_message_carries_proposals_rebuttals_and_verdicts(
    client, briefing, rebuttals, verdicts
):
    proposals = json.loads(
        Path("tests/fixtures/agent_responses/cio_proposals__claude-sonnet-5.json")
        .read_text(encoding="utf-8")
    )
    message = CIO(client).build_orders_message(
        proposals=proposals, rebuttals=rebuttals, verdicts=verdicts
    )

    assert "YOUR PROPOSAL MEMO" in message
    assert "THE CHALLENGER'S REBUTTALS" in message
    assert "THE RISK MANAGER'S VERDICTS" in message
    assert "vetoed on concentration" in message.lower()


def test_a_missing_rebuttal_is_stated_rather_than_left_blank(client):
    message = CIO(client).build_orders_message(proposals=None, rebuttals=None, verdicts=None)

    assert "No rebuttal was filed" in message
    assert "No risk verdicts" in message


def test_rendered_sections_are_deterministic(client, verdicts):
    """Invariant 2 in spirit: this text sits after the cache breakpoint, but an
    unsorted json.dumps is still per-call variation nobody wants to debug."""
    first = CIO(client).build_orders_message(proposals=None, rebuttals=None, verdicts=verdicts)
    second = CIO(client).build_orders_message(proposals=None, rebuttals=None, verdicts=verdicts)
    assert first == second


def test_the_orders_prompt_makes_a_risk_veto_binding():
    prompt = load_prompt("cio_orders").lower()
    assert "a risk veto is different — it stands" in prompt or "veto is different" in prompt
    assert "never issue a zero-size order" in prompt


def test_the_proposal_prompt_demands_a_checkable_invalidation():
    """The single highest-value instruction in this phase: an invalidation
    that cannot be checked never fires, and Phase 6 grades against it."""
    prompt = load_prompt("cio_proposal").lower()
    assert "checkable condition" in prompt
    assert "nothing can check it, so it will never fire" in prompt


def test_vetoed_tickers_are_extractable_for_phase_4c(verdicts):
    """The prompt says a veto stands, but a prompt is guidance, not a control.
    4c drops these in Python before the orders reach Compliance."""
    assert vetoed_tickers(verdicts) == {"MSFT"}
    assert vetoed_tickers(None) == set()


def test_cio_summaries_never_return_an_empty_string():
    assert proposal_summary(None) == "The CIO did not file a proposal memo."
    assert orders_summary({"rationale": ""}) == "Final orders issued."


# ---------------------------------------------------------------------------
# CIO - fails CLOSED on all three failure modes, on both calls
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("mode", FAILURE_MODES)
def test_cio_proposals_fail_closed(client, briefing, mode):
    """No orders, session aborted, and the tokens already burned still come out
    on the exception - an aborting CIO has usually made two full 8000-token
    Sonnet calls."""
    apply_failure(client, mode, "cio_proposals")

    with pytest.raises(SessionAborted) as excinfo:
        CIO(client).propose(SHARED_BLOCK, session="open", briefing=briefing)

    assert excinfo.value.agent == "cio"
    assert excinfo.value.usage is not None


@pytest.mark.parametrize("mode", FAILURE_MODES)
def test_cio_orders_fail_closed(client, mode):
    apply_failure(client, mode, "cio_orders")

    with pytest.raises(SessionAborted) as excinfo:
        CIO(client).finalize(SHARED_BLOCK, proposals=None, rebuttals=None, verdicts=None)

    assert excinfo.value.agent == "cio"


def test_an_empty_proposal_list_is_a_valid_session_not_a_failure(client, briefing):
    """Trading nothing is a decision. It must not read as a broken CIO, or the
    fail-closed policy would abort a session that worked correctly."""
    client.set_response("cio_proposals", {
        "proposals": [],
        "strategy_note": "Holding. Nothing in today's feeds justified committing the last of the cash.",
    })

    result = CIO(client).propose(SHARED_BLOCK, session="open", briefing=briefing)

    assert result.failed is False
    assert result.payload["proposals"] == []
    jsonschema.validate(result.payload, load_schema("cio_proposals"))


# ---------------------------------------------------------------------------
# Challenger - the red team, and the one agent defined by what it cannot see
# ---------------------------------------------------------------------------
def test_challenger_output_validates_against_its_schema(client, proposals):
    result = Challenger(client).challenge(SHARED_BLOCK, proposals=proposals)

    assert result.failed is False
    jsonschema.validate(result.payload, load_schema("challenger"))
    assert all(1 <= r["concern_level"] <= 5 for r in result.payload["rebuttals"])


def test_challenger_prompt_excludes_cio_reasoning(client, proposals):
    """PLAN.md section 7 rule 4, and the reason this phase exists.

    An independent verifier with fresh context beats self-critique. Leak the
    CIO's thesis into this message and the Challenger is no longer an
    independent reader of the trade - it is a model asked to disagree with an
    argument it has just been walked through. Nothing fails at runtime when
    that happens, which is why it is asserted here.
    """
    message = Challenger(client).build_message(proposals)

    for proposal in proposals["proposals"]:
        assert proposal["thesis"] not in message
        assert proposal["invalidation"] not in message
    assert proposals["strategy_note"] not in message

    # Distinctive fragments, in case a future renderer reflows the strings.
    for fragment in (
        "de-risks the Bitcoin-mining",
        "closing below the pre-announcement price",
        "leaning further into AI infrastructure",
    ):
        assert fragment not in message
    # ...and no anchor on how hard the CIO holds the view.
    assert "conviction" not in message.lower()


def test_challenger_context_is_a_whitelist_so_a_new_field_cannot_leak(client):
    """A blacklist would be correct only until `schemas/cio_proposals.json`
    grows a field - the new one would flow straight through and nothing would
    fail. With a whitelist, forgetting to update this module means the
    Challenger sees less, which is the safe direction of the mistake."""
    memo = {"proposals": [{
        "action": "BUY", "ticker": "MSFT", "alloc_pct": 4.0,
        "thesis": "secret", "invalidation": "secret", "conviction_1to10": 9,
        "a_field_added_in_a_later_phase": "the CIO's private notes",
    }]}

    stripped = strip_reasoning(memo)

    assert stripped == [{"action": "BUY", "ticker": "MSFT", "alloc_pct": 4.0}]
    assert set(stripped[0]) <= set(VISIBLE_PROPOSAL_FIELDS)
    assert "private notes" not in Challenger(client).build_message(memo)


def test_the_challenger_still_sees_the_trade_itself(client, proposals):
    """The negative control for the two tests above: a filter that stripped
    everything would pass them both and leave the Challenger arguing with
    nothing."""
    message = Challenger(client).build_message(proposals)

    for ticker in ("IREN", "XLE", "MSFT"):
        assert ticker in message
    assert "6.0" in message and "BUY" in message and "SELL" in message


def test_challenger_is_a_haiku_agent_on_its_plan_budget(client, proposals):
    Challenger(client).challenge(SHARED_BLOCK, proposals=proposals)
    call = client.calls_for("challenger")[0]

    assert call["model"] == "claude-haiku-4-5"
    assert call["max_tokens"] == CHALLENGER_MAX_TOKENS == 4096
    assert "effort" not in (call["output_config"] or {})  # C4: 400s on Haiku
    assert call["thinking"] is None
    # Invariant 2: the trade list is appended after the cached block.
    assert call["system"][0]["text"] == SHARED_BLOCK
    assert call["messages"][0]["content"].startswith(load_prompt("challenger")[:40])


def test_the_challenger_prompt_states_its_boundary_and_its_principle():
    """Rule 2 (state the boundary) and rule 8 (one crisp principle, not a
    checklist of failure modes)."""
    prompt = load_prompt("challenger").lower()

    assert "you do not propose alternatives" in prompt
    assert "strongest version of the trade, not a strawman" in prompt
    assert "base rate" in prompt


def test_an_empty_memo_is_stated_to_the_challenger_rather_than_shown_as_a_blank(client):
    message = Challenger(client).build_message({"proposals": [], "strategy_note": "Holding."})

    assert "nothing to challenge" in message
    assert "Return an empty rebuttals list" in message


def test_challenger_helpers_tolerate_a_failed_challenger(rebuttals):
    assert concern_levels(rebuttals) == {"IREN": 4, "XLE": 3, "MSFT": 4}
    assert concern_levels(None) == {}
    assert "IREN" in rebuttal_summary(rebuttals)
    assert rebuttal_summary(None) == (
        "No rebuttal filed - the Challenger did not respond this session."
    )
    assert rebuttal_summary({"rebuttals": []}) == "No objection to any of today's proposals."


@pytest.mark.parametrize("mode", FAILURE_MODES)
def test_challenger_fails_open(client, proposals, mode, caplog):
    """No rebuttal filed, session continues. A dead red team is a worse
    session, not a stopped one (PLAN.md's failure-policy table)."""
    apply_failure(client, mode, "challenger")

    with caplog.at_level("WARNING"):
        result = Challenger(client).challenge(SHARED_BLOCK, proposals=proposals)

    assert result.failed is True
    assert result.payload is None
    assert "FAIL_OPEN" in caplog.text


# ---------------------------------------------------------------------------
# Risk Manager - Python computes, Haiku judges, and silence is never consent
# ---------------------------------------------------------------------------
TABLES = {
    "portfolio": {
        "portfolio_value": 108205.0, "cash": 3.11, "cash_pct": 0.0,
        "invested_pct": 100.0, "holdings_count": 2,
    },
    "holdings": [
        {"ticker": "MSFT", "weight_pct": 29.9},
        {"ticker": "XLE", "weight_pct": 6.0},
    ],
    "pl": {"total_unrealized_pl_pct": 8.4},
    "regime_inputs": {
        "spy_momentum_5d_pct": 0.8, "spy_momentum_20d_pct": 2.1, "vixy_day_pct": -1.4,
    },
}

ORDER_PATH_PRICES = {"IREN": 50.0, "XLE": 80.0}
ORDER_PATH_PORTFOLIO = {
    "cash": 10000.0,
    "portfolio_value": 18000.0,
    "holdings": [{
        "ticker": "XLE", "quantity": 100.0, "quantity_available": 100.0,
        "current_price": 80.0, "current_value": 8000.0, "avg_entry_price": 78.0,
        "unrealized_pl": 200.0, "unrealized_pl_pct": 2.56, "day_pct": 0.0,
    }],
}


def _order_path(client, trading, orders_payload):
    """The Phase 4c order path in miniature: Risk speaks, Compliance sizes,
    the Trader places. Risk comes first on purpose - fail-closed means the two
    stages after it never run."""
    Risk(client).assess(SHARED_BLOCK, proposals=None, risk_inputs=None)
    gate = Compliance(
        price_lookup=lambda t: ORDER_PATH_PRICES.get(t.upper()),
        asset_checker=lambda t: t.upper() in ORDER_PATH_PRICES,
    )
    report = gate.run(orders_from_payload(orders_payload), ORDER_PATH_PORTFOLIO)
    trader = Trader(trading, dry_run=False, session="open", sleep=lambda _: None)
    return trader.execute(report.orders)


def test_risk_output_validates_against_its_schema(client, proposals):
    result = Risk(client).assess(
        SHARED_BLOCK, proposals=proposals, risk_inputs=compute_risk_inputs(TABLES)
    )

    assert result.failed is False
    jsonschema.validate(result.payload, load_schema("risk"))


def test_risk_is_a_haiku_agent_on_its_plan_budget(client):
    Risk(client).assess(SHARED_BLOCK, proposals=None, risk_inputs=None)
    call = client.calls_for("risk")[0]

    assert call["model"] == "claude-haiku-4-5"
    assert call["max_tokens"] == RISK_MAX_TOKENS == 4096
    assert "effort" not in (call["output_config"] or {})
    assert call["thinking"] is None
    assert call["system"][0]["text"] == SHARED_BLOCK


def test_the_risk_message_carries_the_python_figures(client, proposals):
    """Risk's whole design is that the numbers are computed rather than
    estimated by a model reading a news dump."""
    message = Risk(client).build_message(proposals, compute_risk_inputs(TABLES, proposals=proposals))

    assert "computed in Python" in message
    assert "estimated_post_trade_weight_pct" in message
    assert "max_drawdown_pct" in message
    assert "risk_on" in message  # the regime call itself
    # Unlike the Challenger, Risk sees the thesis - it cannot size what it
    # cannot see, and rule 4 is about verifying an argument, not about sizing.
    assert proposals["proposals"][0]["thesis"] in message


def test_the_risk_prompt_states_the_regime_rule_and_its_boundary():
    prompt = load_prompt("risk").lower()

    assert "never from vixy's absolute level" in prompt
    assert "you do not originate ideas" in prompt
    assert "a veto stands" in prompt
    assert "unknown argues for smaller size" in prompt


@pytest.mark.parametrize("mode", FAILURE_MODES)
def test_risk_fails_closed(client, mode):
    """Risk silence is never consent: no verdict means no trades, and the
    tokens already spent still come out on the exception."""
    apply_failure(client, mode, "risk")

    with pytest.raises(SessionAborted) as excinfo:
        Risk(client).assess(SHARED_BLOCK, proposals=None, risk_inputs=None)

    assert excinfo.value.agent == "risk"
    assert excinfo.value.usage is not None


@pytest.mark.parametrize("mode", FAILURE_MODES)
def test_a_risk_failure_places_no_orders(client, session_dir, monkeypatch, mode):
    """The gate's own test: fail-closed has to mean zero orders reach Alpaca,
    not merely that an exception was raised somewhere."""
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")
    apply_failure(client, mode, "risk")
    trading = FakeTradingClient(session_dir, paper=True)
    orders = json.loads(
        Path("tests/fixtures/agent_responses/cio_orders__claude-sonnet-5.json")
        .read_text(encoding="utf-8")
    )

    with pytest.raises(SessionAborted):
        _order_path(client, trading, orders)

    trading.assert_no_orders()


def test_the_risk_order_path_really_can_place_orders(client, session_dir, monkeypatch):
    """The negative control. Without it, a Trader fuse that blocked
    everything would make the test above pass on a broken Risk Manager, a
    working one, or no Risk Manager at all."""
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setenv("ALPACA_API_KEY", "test-key")
    trading = FakeTradingClient(session_dir, paper=True)
    orders = json.loads(
        Path("tests/fixtures/agent_responses/cio_orders__claude-sonnet-5.json")
        .read_text(encoding="utf-8")
    )

    records = _order_path(client, trading, orders)

    assert len(trading.submitted_orders) == 2
    assert [r["ticker"] for r in records] == ["IREN", "XLE"]


# -- the Python half ---------------------------------------------------------
def test_a_missing_volatility_signal_is_unknown_not_calm():
    """docs/BUILD_LOG.md's Phase 3 open item: the Analyst reports None when
    VIXY bars are absent, and None must never read as 'volatility was flat'."""
    regime = regime_call({"spy_momentum_5d_pct": None, "spy_momentum_20d_pct": None})

    assert regime["call"] == "neutral"
    assert regime["vixy_day_pct"] is None
    assert "unknown today rather than calm" in regime["basis"]
    assert "never VIXY's absolute level" in regime["basis"]


def test_a_vixy_spike_is_risk_off_even_on_a_rising_tape():
    regime = regime_call({
        "vixy_day_pct": 8.0, "spy_momentum_5d_pct": 1.2, "spy_momentum_20d_pct": 3.4,
    })

    assert regime["call"] == "risk_off"
    assert VIXY_SPIKE_PCT == 5.0  # pinned separately, not read from the input


@pytest.mark.parametrize(
    "m5, m20, expected",
    [(1.0, 2.0, "risk_on"), (-1.0, -2.0, "risk_off"), (1.0, -2.0, "neutral")],
)
def test_momentum_decides_when_volatility_is_quiet(m5, m20, expected):
    regime = regime_call({
        "vixy_day_pct": -0.4, "spy_momentum_5d_pct": m5, "spy_momentum_20d_pct": m20,
    })

    assert regime["call"] == expected


def test_drawdown_is_unavailable_rather_than_zero_without_history():
    """Reporting 0.0% from no data tells the Risk Manager this book has never
    lost money - a far more confident claim than 'unknown'."""
    stats = drawdown_stats(None)

    assert stats["available"] is False
    assert stats["max_drawdown_pct"] is None
    assert "unknown rather than zero" in stats["note"]


def test_drawdown_matches_hand_arithmetic():
    stats = drawdown_stats([100.0, 120.0, 90.0, 108.0])

    assert stats["peak_equity"] == 120.0
    assert stats["max_drawdown_pct"] == -25.0       # 90 against a 120 peak
    assert stats["drawdown_from_peak_pct"] == -10.0  # 108 against the same peak
    assert stats["sessions_of_history"] == 4
    # Alpaca's portfolio-history array is floats; a row shape is tolerated so
    # a Phase 4c mismatch cannot silently degrade to "no history".
    assert drawdown_stats([{"equity": 100.0}, {"equity": 90.0}])["max_drawdown_pct"] == -10.0


def test_concentration_estimates_the_post_trade_weight_of_each_proposal():
    inputs = compute_risk_inputs(TABLES, proposals={"proposals": [
        {"action": "BUY", "ticker": "MSFT", "alloc_pct": 4.0},
        {"action": "SELL", "ticker": "XLE", "alloc_pct": 100.0},
        {"action": "BUY", "ticker": "IREN", "alloc_pct": 6.0},
    ]})
    by_ticker = {row["ticker"]: row for row in inputs["concentration"]}

    assert by_ticker["MSFT"]["estimated_post_trade_weight_pct"] == 33.9
    assert by_ticker["XLE"]["estimated_post_trade_weight_pct"] == 0.0
    assert by_ticker["IREN"]["estimated_post_trade_weight_pct"] == 6.0
    assert by_ticker["IREN"]["held"] is False


def test_exposure_and_limits_are_reported_without_being_enforced():
    """Invariant 1: Compliance is the single source of truth for the hard
    rules. The limits are shown to the model; nothing here rejects on them."""
    inputs = compute_risk_inputs(TABLES)

    assert inputs["exposure"]["largest_position"] == {"ticker": "MSFT", "weight_pct": 29.9}
    assert inputs["exposure"]["top_3_weight_pct"] == 35.9
    assert inputs["exposure"]["positions"] == 2
    assert inputs["compliance_limits"] == {
        "max_allocation_pct": 20.0,
        "max_position_pct_post_trade": 30.0,
        "max_trades_per_session": 4,
    }
    assert inputs["equity"]["cash_pct"] == 0.0


def test_risk_verdict_helpers(verdicts):
    assert verdict_by_ticker(verdicts)["MSFT"]["action"] == "veto"
    assert verdict_by_ticker(None) == {}
    assert risk_summary(verdicts) == "Regime neutral: 1 approved, 1 downsized, 1 vetoed."
    assert risk_summary(None) == "No risk verdict was recorded - the session was held."


# ---------------------------------------------------------------------------
# Grader - the learning loop, degraded until Phase 6, blocking nothing
# ---------------------------------------------------------------------------
TRANSCRIPT = {
    "session_id": "2026-08-13-close",
    "date": "2026-08-13",
    "session": "close",
    "status": "completed",
    "messages": [
        {"seq": 0, "agent": "challenger", "role": "rebuttal",
         "body": "Strongest objection is to IREN at concern level 4.",
         "payload": {"rebuttals": [{"ticker": "IREN", "concern_level": 4}]}},
        {"seq": 1, "agent": "cio", "role": "orders",
         "body": "Two orders instead of three.", "payload": None},
    ],
}

PRIOR_LESSONS = [{
    "summary": "Chasing a single-day 10% move has been a poor entry for this desk.",
    "why_it_mattered": "Three of the last five did it.",
    "how_to_apply": "Wait for the second day.",
    "supersedes": None,
}]


def test_grader_output_validates_against_its_schema(client):
    result = Grader(client).grade(SHARED_BLOCK, transcripts=[TRANSCRIPT], trades=[])

    assert result.failed is False
    jsonschema.validate(result.payload, load_schema("grader"))
    assert set(result.payload["report_cards"]) == {"cio", "challenger", "risk", "researcher"}


def test_grader_is_a_haiku_agent_on_its_plan_budget(client):
    """PLAN.md section 3.4 said 800; DECISIONS C7 raised it to 2500 after the
    Grader truncated on both attempts at two consecutive close sessions and
    the learning loop wrote nothing, while the session still reported
    `status: completed` because the Grader never blocks."""
    Grader(client).grade(SHARED_BLOCK)
    call = client.calls_for("grader")[0]

    assert call["model"] == "claude-haiku-4-5"
    assert call["max_tokens"] == GRADER_MAX_TOKENS == 2500
    assert "effort" not in (call["output_config"] or {})
    assert call["thinking"] is None
    assert call["system"][0]["text"] == SHARED_BLOCK


def test_an_empty_thesis_record_is_stated_as_a_fact_not_left_blank(client):
    """An empty THESIS OUTCOMES section would read as 'no thesis was ever
    invalidated', which is a substantive and false claim. Phase 6 replaced the
    degraded-mode text with this one; the rule it enforces is unchanged."""
    message = Grader(client).build_message(transcripts=[TRANSCRIPT], trades=[])

    assert "The thesis record is empty" in message
    assert "do not read an empty record" in message.lower()


def test_the_grader_is_handed_real_thesis_outcomes_when_they_exist(client):
    """The other half: a real record must reach the prompt intact, including
    the label and the fact that the label is mechanical."""
    outcomes = (
        "THESES CLOSED THIS SESSION (1):\n"
        "  - GILD | closed 2026-08-19 at $148.48\n"
        "    outcome: held_past_invalidation  [a mechanical label, not a verdict]"
    )
    message = Grader(client).build_message(
        transcripts=[TRANSCRIPT], trades=[], thesis_outcomes=outcomes
    )

    assert "held_past_invalidation" in message
    assert "a mechanical label, not a verdict" in message
    assert "The thesis record is empty" not in message


def test_the_grader_message_carries_the_meeting_record_and_the_blotter(client):
    message = Grader(client).build_message(
        transcripts=[TRANSCRIPT],
        trades=[{"ticker": "IREN", "action": "BUY", "qty": 14, "fill_price": 50.1}],
        prior_lessons=PRIOR_LESSONS,
    )

    assert "[challenger] Strongest objection is to IREN" in message
    assert '"concern_level": 4' in message  # the payload, not only the summary line
    assert "fill_price" in message
    # Prior lessons are shown so `supersedes` can name one instead of the
    # Grader writing a near-duplicate.
    assert "Chasing a single-day 10% move" in message
    assert "2026-08-13-close" in message


def test_an_absent_meeting_record_is_stated_rather_than_left_blank(client):
    message = Grader(client).build_message()

    assert "No meeting record was available" in message
    assert "No trades are on the blotter" in message
    assert "No lessons are on record yet" in message


def test_the_meeting_record_drops_timestamps_and_survives_junk():
    rendered = render_meeting([TRANSCRIPT, "not a transcript"])

    assert "timestamp" not in rendered
    assert "[cio] Two orders instead of three." in rendered


def test_the_grader_prompt_grades_from_outcomes_not_from_self_assessment():
    """PLAN.md section 7 rule 4 again. Unlike the Challenger's case this
    cannot be enforced by a filter - the CIO's note is part of the material
    being graded - so the instruction is the control, and this is its test."""
    prompt = load_prompt("grader").lower()

    assert "the cio's own account of how it did is not evidence" in prompt
    assert "check it against the blotter" in prompt


def test_the_grader_prompt_carries_the_memory_hygiene_rules():
    """PLAN.md section 7 rule 6 - the same discipline docs/LESSONS.md imposes
    on this repo's own lessons file. Change one and change both."""
    prompt = load_prompt("grader").lower()

    assert "one lesson per entry" in prompt
    assert "do not write a near-duplicate" in prompt
    assert "supersedes" in prompt
    assert "retire a lesson that has been proven wrong" in prompt
    assert "record what worked, not only what failed" in prompt
    assert "do not store what the blotter and the transcripts already record" in prompt
    assert "never manufacture a lesson" in prompt


@pytest.mark.parametrize("mode", FAILURE_MODES)
def test_grader_never_blocks(client, mode, caplog):
    """The learning loop is post-hoc: a failure here is a [warn] and the
    session finishes. It must not raise, and it must not be silent either."""
    apply_failure(client, mode, "grader")

    with caplog.at_level("WARNING"):
        result = Grader(client).grade(SHARED_BLOCK, transcripts=[TRANSCRIPT])

    assert result.failed is True
    assert result.payload is None
    assert "NEVER_BLOCKS" in caplog.text


def test_grader_helpers_never_invent_a_grade(client):
    """A fabricated 'C' on a session the Grader never scored would enter the
    report-card history as though it had been earned."""
    assert report_cards(None) == {}
    assert lessons_from(None) == []
    assert grader_summary(None) == "No report cards this session - the Grader did not return one."

    payload = Grader(client).grade(SHARED_BLOCK).payload
    assert report_cards(payload)["risk"] == "A"
    assert len(lessons_from(payload)) == 2
    assert "risk A" in grader_summary(payload)


def test_superseded_lessons_are_extractable_for_phase_6(client):
    client.set_response("grader", {
        "lessons": [
            {"summary": "New.", "why_it_mattered": "w", "how_to_apply": "h",
             "supersedes": "Chasing a single-day 10% move has been a poor entry for this desk."},
            {"summary": "Also new.", "why_it_mattered": "w", "how_to_apply": "h",
             "supersedes": None},
        ],
        "report_cards": {"cio": "B", "challenger": "B", "risk": "B", "researcher": "B"},
        "grade_reasoning": "Process only; no outcomes exist yet.",
    })

    payload = Grader(client).grade(SHARED_BLOCK).payload

    assert superseded_summaries(payload) == {
        "Chasing a single-day 10% move has been a poor entry for this desk."
    }


def test_a_session_that_taught_nothing_is_a_valid_grading(client):
    """An honest empty list beats a manufactured lesson - and it must not look
    like a broken Grader."""
    client.set_response("grader", {
        "lessons": [],
        "report_cards": {"cio": "B", "challenger": "B", "risk": "B", "researcher": "C+"},
        "grade_reasoning": "Nothing traded and nothing new was learned. Grades are for process.",
    })

    result = Grader(client).grade(SHARED_BLOCK, transcripts=[TRANSCRIPT])

    assert result.failed is False
    jsonschema.validate(result.payload, load_schema("grader"))
    assert lessons_from(result.payload) == []


# ---------------------------------------------------------------------------
# Prompt hygiene - PLAN.md section 7
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "name",
    ["researcher", "cio_proposal", "cio_orders", "charter", "handbook",
     "challenger", "risk", "grader"],
)
def test_no_prompt_asks_the_model_to_show_its_reasoning(name):
    """Rule 7. Echo-your-reasoning instructions degrade output on current
    models and can trigger refusals; justifications are requested as task
    output (`thesis`, `invalidation`) instead."""
    prompt = load_prompt(name).lower()
    for banned in (
        "step by step", "step-by-step", "show your reasoning", "show your work",
        "think out loud", "chain of thought", "let's think",
    ):
        assert banned not in prompt, f"{name}.md contains {banned!r}"


@pytest.mark.parametrize(
    "name", ["researcher", "cio_proposal", "cio_orders", "challenger", "risk", "grader"]
)
def test_prompts_stay_short(name):
    """Rule 8: one crisp principle beats a checklist of ten failure modes, and
    over-prescriptive prompts written for older models degrade newer ones."""
    assert len(load_prompt(name).split()) < 500


def test_the_handbook_states_the_limits_compliance_actually_enforces():
    """The handbook is standing context in every agent's cached prefix, so a
    stale number in it is a wrong number nine agents reason from. Asserted
    against Compliance's own constants rather than against a copy of them:
    changing a limit without updating the handbook is a build error.

    It is deliberately exempt from the 500-word rule above - that rule is
    about *instructions*, and this is reference material. It is also what
    keeps the shared block above the Haiku cache floor (DECISIONS C1).
    """
    from bot.agents.compliance import (
        MAX_ALLOCATION_PCT, MAX_POSITION_PCT, MAX_TRADES_PER_SESSION, SELL_ALL_THRESHOLD_PCT,
    )

    handbook = load_prompt("handbook")

    assert f"{MAX_ALLOCATION_PCT:.0f}% of portfolio value" in handbook
    assert f"above {MAX_POSITION_PCT:.0f}% of portfolio value" in handbook
    assert f"At most {_word(MAX_TRADES_PER_SESSION)} trades per session" in handbook
    assert f"{SELL_ALL_THRESHOLD_PCT}" in handbook


def _word(number: int) -> str:
    return {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}[number]


def test_the_handbook_carries_the_failure_policy_and_the_null_rule():
    """Both are things an agent gets wrong silently: a gap in the record read
    as an empty answer, and a null read as a zero (docs/LESSONS.md)."""
    handbook = load_prompt("handbook").lower()

    assert "the researcher fails open" in handbook
    assert "the cio fails closed" in handbook
    assert "risk silence is never consent" in handbook
    assert "a null is a missing reading. it is never a zero" in handbook


def test_the_charter_carries_v2s_six_mandates_and_v3s_real_limits():
    charter = load_prompt("charter")

    for mandate in ("Objective", "Diversification", "Conviction sizing",
                    "Ride winners", "Data before conviction", "Learn in public"):
        assert mandate in charter
    # The numbers Compliance actually enforces, not README's stale ones.
    assert "20%" in charter and "30%" in charter and "4 trades" in charter


def test_handbook_and_reviewer_name_eight_limits_and_rule_8() -> None:
    from bot.agents.base import load_prompt

    handbook, reviewer = load_prompt("handbook"), load_prompt("weekly_reviewer")
    for text in (handbook, reviewer):
        assert "eight" in text and "seven hard limits" not in text
    assert "Rule 8" in handbook or "rule 8" in handbook
    charter = load_prompt("charter")
    assert "learns by doing" in charter and "sleeve" in charter
    for name in ("cio_proposal", "cio_orders"):
        assert "sleeve" in load_prompt(name) and "horizon" in load_prompt(name)
