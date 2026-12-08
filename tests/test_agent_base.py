"""Agent base class: per-model branching, caching, structured outputs, the
one JSON retry, cost metering, and the FAIL_CLOSED/FAIL_OPEN policy split.
See docs/DECISIONS.md C1-C5 and CLAUDE.md's Model policy table."""

import json

import pytest

from bot.agents.base import (
    FAIL_CLOSED,
    FAIL_OPEN,
    HAIKU_DEFAULT_MAX_TOKENS,
    NEVER_BLOCKS,
    SONNET_MIN_MAX_TOKENS,
    Agent,
    CallUsage,
    SessionAborted,
    load_schema,
)
from tests.fakes import FakeAnthropicClient

SONNET = "claude-sonnet-5"
HAIKU = "claude-haiku-4-5"


class RealClientStub:
    """Stands in for anthropic.Anthropic without importing the SDK. Records
    kwargs so a test can assert `agent=` was never sent to it."""

    def __init__(self, text='{"ok": true}', stop_reason="end_turn"):
        self.calls = []
        self._text = text
        self._stop_reason = stop_reason
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        from tests.fakes.fake_anthropic_client import FakeMessage, FakeUsage

        return FakeMessage(
            text=self._text, model=kwargs["model"], stop_reason=self._stop_reason, usage=FakeUsage()
        )


@pytest.fixture
def fake_client(agent_responses_dir):
    return FakeAnthropicClient(fixtures_dir=agent_responses_dir)


# -- happy path --------------------------------------------------------


def test_run_returns_parsed_payload(fake_client):
    agent = Agent(fake_client, name="researcher", model=HAIKU, max_tokens=1200)

    result = agent.run("shared block", "agent-specific block")

    assert result.failed is False
    assert isinstance(result.payload, dict)
    assert "top_story" in result.payload


def test_fake_client_receives_agent_kwarg(fake_client):
    agent = Agent(fake_client, name="researcher", model=HAIKU)

    agent.run("shared", "specific")

    assert fake_client.calls[-1]["agent"] == "researcher"


def test_agent_key_overrides_name_for_cio_two_calls(fake_client):
    """The CIO calls the API twice per session against two different fixture
    keys (cio_proposals, cio_orders) despite self.name being one value."""
    agent = Agent(fake_client, name="cio", model=SONNET, max_tokens=4000)

    agent.run("shared", "propose", agent_key="cio_proposals")
    agent.run("shared", "finalize", agent_key="cio_orders")

    assert [c["agent"] for c in fake_client.calls] == ["cio_proposals", "cio_orders"]


def test_real_client_never_receives_agent_kwarg():
    stub = RealClientStub()
    agent = Agent(stub, name="researcher", model=HAIKU, schema={"type": "object"})

    agent.run("shared", "specific")

    assert "agent" not in stub.calls[-1]


# -- cache placement -----------------------------------------------------


def test_shared_block_is_cached_system_prefix(fake_client):
    agent = Agent(fake_client, name="researcher", model=HAIKU)

    agent.run("SHARED-BLOCK-TEXT", "agent-specific")

    system = fake_client.calls[-1]["system"]
    assert system[0]["text"] == "SHARED-BLOCK-TEXT"
    assert system[0]["cache_control"] == {"type": "ephemeral"}


def test_shared_block_is_byte_identical_across_calls_in_a_session(fake_client):
    agent = Agent(fake_client, name="cio", model=SONNET, max_tokens=4000)

    agent.run("SHARED", "call 1", agent_key="cio_proposals")
    agent.run("SHARED", "call 2", agent_key="cio_orders")

    systems = [c["system"][0]["text"] for c in fake_client.calls]
    assert systems[0] == systems[1] == "SHARED"


# -- per-model branching (C4) --------------------------------------------


def test_effort_is_attached_on_sonnet_when_set(fake_client):
    agent = Agent(fake_client, name="cio", model=SONNET, max_tokens=4000, effort="high")

    agent.run("shared", "specific", agent_key="cio_proposals")

    assert fake_client.calls[-1]["output_config"]["effort"] == "high"


def test_effort_is_never_sent_to_haiku_even_if_set(fake_client):
    """output_config.effort 400s on claude-haiku-4-5 (C4) - the base class
    must not forward it regardless of what a caller passes."""
    agent = Agent(fake_client, name="researcher", model=HAIKU, effort="high")

    agent.run("shared", "specific")

    output_config = fake_client.calls[-1].get("output_config") or {}
    assert "effort" not in output_config


def test_thinking_is_never_sent_for_either_tier(fake_client):
    agent_sonnet = Agent(fake_client, name="cio", model=SONNET, max_tokens=4000)
    agent_haiku = Agent(fake_client, name="researcher", model=HAIKU)

    agent_sonnet.run("shared", "specific", agent_key="cio_proposals")
    agent_haiku.run("shared", "specific")

    assert all("thinking" not in c or c["thinking"] is None for c in fake_client.calls)


def test_sonnet_subclass_that_forgets_max_tokens_gets_the_c2_floor():
    """The Phase 4a trap: a CIO subclass that sets model and policy but omits
    max_tokens must NOT inherit a small default. Before this was enforced the
    inherited value was 1024 - worse than the 1500 C2 exists to reject."""

    class CIO(Agent):
        name = "cio"
        model = SONNET
        failure_policy = FAIL_CLOSED

    assert CIO(None).max_tokens == SONNET_MIN_MAX_TOKENS == 4000


def test_haiku_subclass_that_forgets_max_tokens_gets_a_staff_budget():
    class Researcher(Agent):
        name = "researcher"
        model = HAIKU

    assert Researcher(None).max_tokens == HAIKU_DEFAULT_MAX_TOKENS


@pytest.mark.parametrize("budget", [500, 1024, 1500, 3999])
def test_sonnet_below_the_c2_floor_is_a_construction_error(budget):
    """Including PLAN.md's original 1500 and the old 1024 default. This is the
    silent every-session outage C2 describes, turned into a build error."""
    with pytest.raises(ValueError, match="C2"):
        Agent(None, name="cio", model=SONNET, max_tokens=budget)


def test_haiku_is_not_subject_to_the_sonnet_floor():
    """Haiku 4.5 has no default thinking eating the budget, so staff agents
    are legitimately budgeted well below 4000 (PLAN.md section 3.4)."""
    assert Agent(None, name="risk", model=HAIKU, max_tokens=600).max_tokens == 600


def test_explicit_sonnet_max_tokens_above_the_floor_is_kept():
    assert Agent(None, name="cio", model=SONNET, max_tokens=8000).max_tokens == 8000


# -- structured outputs ----------------------------------------------------


def test_schema_is_sent_as_output_config_format(fake_client):
    schema = load_schema("researcher")
    agent = Agent(fake_client, name="researcher", model=HAIKU, schema=schema)

    agent.run("shared", "specific")

    output_config = fake_client.calls[-1]["output_config"]
    assert output_config["format"] == {"type": "json_schema", "schema": schema}


def test_load_schema_reads_from_schemas_dir():
    schema = load_schema("cio_proposals")
    assert schema["$id"] == "cio_proposals.json"


# -- retry path (C3) --------------------------------------------------------


def test_malformed_json_is_retried_once_then_fails_open(fake_client):
    fake_client.return_malformed_json("researcher")
    agent = Agent(fake_client, name="researcher", model=HAIKU, failure_policy=FAIL_OPEN)

    result = agent.run("shared", "specific")

    assert result.failed is True
    assert "invalid_json" in result.error
    # One initial attempt + one retry = two calls to the transport.
    assert len(fake_client.calls_for("researcher")) == 2


def test_max_tokens_stop_reason_is_retried_then_fails_open(fake_client):
    """C2's exact failure mode: truncated mid-JSON. Structured outputs do not
    protect against this - the retry path must stay reachable."""
    fake_client.return_stop_reason("researcher", "max_tokens")
    agent = Agent(fake_client, name="researcher", model=HAIKU, failure_policy=FAIL_OPEN)

    result = agent.run("shared", "specific")

    assert result.failed is True
    assert len(fake_client.calls_for("researcher")) == 2


def test_max_tokens_retry_asks_for_more_room_than_the_attempt_that_truncated(fake_client):
    """A retry after a truncation must not repeat the ceiling it truncated on.

    The same prompt under the same `max_tokens` truncates in the same place, so
    an identical retry only buys a second billed call and the identical
    failure. Live evidence: the CIO burned two attempts at exactly 4000, then
    two at exactly 8000 (DECISIONS C2), and the Grader two at exactly 800 (C7).
    """
    fake_client.return_stop_reason("researcher", "max_tokens")
    agent = Agent(fake_client, name="researcher", model=HAIKU, max_tokens=800)

    agent.run("shared", "specific")

    first, retry = fake_client.calls_for("researcher")
    assert first["max_tokens"] == 800
    assert retry["max_tokens"] == 1600


def test_a_retry_that_is_not_a_truncation_keeps_the_same_budget(fake_client):
    """`refusal` and unparseable text can genuinely heal on an identical
    retry. Only a truncation is asking for more room, so only a truncation
    gets it - raising the ceiling on every retry would inflate the bill for
    failures that had nothing to do with length."""
    fake_client.return_malformed_json("researcher")
    agent = Agent(fake_client, name="researcher", model=HAIKU, max_tokens=800)

    agent.run("shared", "specific")

    assert [call["max_tokens"] for call in fake_client.calls_for("researcher")] == [800, 800]


def test_the_escalated_budget_never_compounds_across_calls(fake_client):
    """The raise lives in the retry's kwargs, not on the agent. A session that
    truncates twice must start each call from its configured budget - an agent
    that quietly ratcheted its own ceiling upward would drift away from the
    number DECISIONS records, silently and permanently."""
    fake_client.return_stop_reason("researcher", "max_tokens")
    agent = Agent(fake_client, name="researcher", model=HAIKU, max_tokens=800)

    agent.run("shared", "one")
    agent.run("shared", "two")

    assert agent.max_tokens == 800
    assert [call["max_tokens"] for call in fake_client.calls_for("researcher")] == [
        800, 1600, 800, 1600,
    ]


def test_refusal_stop_reason_is_retried_then_fails_open(fake_client):
    fake_client.return_stop_reason("researcher", "refusal")
    agent = Agent(fake_client, name="researcher", model=HAIKU, failure_policy=FAIL_OPEN)

    result = agent.run("shared", "specific")

    assert result.failed is True
    assert len(fake_client.calls_for("researcher")) == 2


def test_retry_recovers_when_the_second_attempt_succeeds(fake_client):
    """A genuine recovery, not just a call count: attempt 1 truncates, the
    transport heals, attempt 2 parses and the agent reports success."""
    fake_client.return_stop_reason("researcher", "max_tokens")
    original_create = fake_client.messages.create

    def heal_after_first_call(**kwargs):
        message = original_create(**kwargs)                 # attempt 1 truncates
        fake_client._stop_reasons.pop("researcher", None)   # heal for attempt 2
        return message

    fake_client.messages.create = heal_after_first_call
    agent = Agent(fake_client, name="researcher", model=HAIKU, failure_policy=FAIL_OPEN)

    result = agent.run("shared", "specific")

    assert result.failed is False
    assert result.payload is not None
    assert len(fake_client.calls) == 2


# -- failure policy (invariant 3) -------------------------------------------


def test_fail_closed_raises_session_aborted_after_retry_exhausted(fake_client):
    fake_client.return_malformed_json("cio")
    agent = Agent(fake_client, name="cio", model=SONNET, max_tokens=4000, failure_policy=FAIL_CLOSED)

    with pytest.raises(SessionAborted) as exc_info:
        agent.run("shared", "specific", agent_key="cio")

    assert exc_info.value.agent == "cio"


def test_fail_closed_raises_immediately_on_transport_error_no_retry(fake_client):
    fake_client.raise_on("risk")
    agent = Agent(fake_client, name="risk", model=HAIKU, failure_policy=FAIL_CLOSED)

    with pytest.raises(SessionAborted):
        agent.run("shared", "specific")

    assert len(fake_client.calls_for("risk")) == 1


def test_fail_open_returns_failed_result_on_transport_error(fake_client):
    fake_client.raise_on("challenger")
    agent = Agent(fake_client, name="challenger", model=HAIKU, failure_policy=FAIL_OPEN)

    result = agent.run("shared", "specific")

    assert result.failed is True
    assert result.payload is None
    assert "Simulated API failure" in result.error


def test_happy_path_never_raises_for_fail_closed_agent(fake_client):
    agent = Agent(fake_client, name="risk", model=HAIKU, failure_policy=FAIL_CLOSED)

    result = agent.run("shared", "specific")

    assert result.failed is False


# -- cost metering -----------------------------------------------------------


def test_cost_meter_records_all_four_token_fields(fake_client):
    fake_client.set_usage(
        input_tokens=100, output_tokens=200, cache_creation_input_tokens=50, cache_read_input_tokens=0
    )
    agent = Agent(fake_client, name="researcher", model=HAIKU)

    result = agent.run("shared", "specific")

    assert result.usage.input_tokens == 100
    assert result.usage.output_tokens == 200
    assert result.usage.cache_creation_input_tokens == 50
    assert result.usage.cache_read_input_tokens == 0


def test_cost_meter_computes_usd_with_cache_multipliers(fake_client):
    fake_client.set_usage(
        input_tokens=1000, output_tokens=1000, cache_creation_input_tokens=1000, cache_read_input_tokens=1000
    )
    agent = Agent(fake_client, name="researcher", model=HAIKU)

    result = agent.run("shared", "specific")

    price = 1.0  # HAIKU input $/MTok
    expected = (
        1000 * price
        + 1000 * price * 1.25
        + 1000 * price * 0.1
        + 1000 * 5.0
    ) / 1_000_000
    assert result.usage.usd == pytest.approx(expected)


def test_second_call_cache_read_hit_is_visible_on_the_result(fake_client):
    """Zero on the SECOND call of a tier would mean the cache silently broke
    (schemas/transcript.json's cache_read_input_tokens description, C1)."""
    fake_client.set_usage(cache_read_input_tokens=5200)
    agent = Agent(fake_client, name="cio", model=SONNET, max_tokens=4000)

    agent.run("shared", "call1", agent_key="cio_proposals")
    second = agent.run("shared", "call2", agent_key="cio_orders")

    assert second.usage.cache_read_input_tokens > 0


# -- constructor / validation -------------------------------------------------


def test_retried_call_bills_every_attempt(fake_client):
    """A retried call hits the API twice and is billed twice. Reporting one
    attempt's usage understates the invoice in exactly the retry-storm case
    the cost meter exists to surface (PLAN.md section 3.6)."""
    fake_client.return_stop_reason("researcher", "max_tokens")
    fake_client.set_usage(
        input_tokens=500, output_tokens=1200,
        cache_creation_input_tokens=0, cache_read_input_tokens=5200,
    )
    agent = Agent(fake_client, name="researcher", model=HAIKU, failure_policy=FAIL_OPEN)

    result = agent.run("shared", "specific")

    assert len(fake_client.calls_for("researcher")) == 2
    assert result.usage.input_tokens == 1000     # 2 x 500
    assert result.usage.output_tokens == 2400    # 2 x 1200
    assert result.usage.cache_read_input_tokens == 10400
    assert result.usage.usd > 0


def test_transport_error_on_the_retry_still_bills_attempt_one(fake_client):
    """Attempt 1 burned tokens before the transport died on attempt 2. That
    is real money and must not vanish."""
    fake_client.return_stop_reason("researcher", "max_tokens")
    fake_client.set_usage(input_tokens=400, output_tokens=900,
                          cache_creation_input_tokens=0, cache_read_input_tokens=0)
    original_create = fake_client.messages.create
    calls = {"n": 0}

    def die_on_second(**kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("transport died mid-retry")
        return original_create(**kwargs)

    fake_client.messages.create = die_on_second
    agent = Agent(fake_client, name="researcher", model=HAIKU, failure_policy=FAIL_OPEN)

    result = agent.run("shared", "specific")

    assert result.failed is True
    assert result.usage.input_tokens == 400
    assert result.usage.output_tokens == 900


def test_session_aborted_carries_the_tokens_burned_before_aborting(fake_client):
    """A FAIL_CLOSED agent raises instead of returning a result, so its cost
    can only reach the transcript via the exception."""
    fake_client.return_stop_reason("cio_proposals", "max_tokens")
    fake_client.set_usage(input_tokens=800, output_tokens=4000,
                          cache_creation_input_tokens=0, cache_read_input_tokens=0)
    agent = Agent(fake_client, name="cio", model=SONNET, failure_policy=FAIL_CLOSED)

    with pytest.raises(SessionAborted) as exc_info:
        agent.run("shared", "specific", agent_key="cio_proposals")

    assert exc_info.value.usage.input_tokens == 1600   # both attempts
    assert exc_info.value.usage.usd > 0


def test_call_usage_addition_sums_every_field():
    total = CallUsage(1, 2, 3, 4, 0.5) + CallUsage(10, 20, 30, 40, 1.5)
    assert (total.input_tokens, total.output_tokens) == (11, 22)
    assert (total.cache_creation_input_tokens, total.cache_read_input_tokens) == (33, 44)
    assert total.usd == pytest.approx(2.0)


# -- failure-policy validation -----------------------------------------------


def test_never_blocks_behaves_like_fail_open(fake_client):
    """Grader/Scribe never block a session (invariant 3). Distinct constant,
    identical enforcement - pinned so the distinction can't silently become
    a fail-closed abort."""
    fake_client.raise_on("grader")
    agent = Agent(fake_client, name="grader", model=HAIKU, failure_policy=NEVER_BLOCKS)

    result = agent.run("shared", "specific")

    assert result.failed is True
    assert result.payload is None


def test_unknown_failure_policy_is_rejected_at_construction(fake_client):
    """A typo'd policy silently fell through to fail-open, which on an agent
    meant to fail closed means trading on agent silence."""
    with pytest.raises(ValueError, match="unknown failure_policy"):
        Agent(fake_client, name="cio", model=SONNET, failure_policy="fail_clsoed")


def test_agent_requires_a_name(fake_client):
    with pytest.raises(ValueError):
        Agent(fake_client, model=HAIKU)


def test_agent_requires_a_model(fake_client):
    with pytest.raises(ValueError):
        Agent(fake_client, name="researcher")


def test_is_sonnet_property():
    assert Agent(None, name="cio", model=SONNET).is_sonnet is True
    assert Agent(None, name="researcher", model=HAIKU).is_sonnet is False
