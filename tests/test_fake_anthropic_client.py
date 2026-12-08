"""These tests exist to prove the three failure modes work, because every
branch of CLAUDE.md's failure-policy table is reached through one of them.
If this file is green, Phase 2 can unit-test fail-closed vs fail-open without
spending a cent.
"""

import json

import pytest

from tests.fakes import FakeAnthropicClient

SONNET = "claude-sonnet-5"
HAIKU = "claude-haiku-4-5"


@pytest.fixture
def client(agent_responses_dir) -> FakeAnthropicClient:
    return FakeAnthropicClient(agent_responses_dir)


def _create(client, agent, model=HAIKU, **kwargs):
    return client.messages.create(
        model=model,
        messages=[{"role": "user", "content": "session context"}],
        agent=agent,
        **kwargs,
    )


# -- happy path ------------------------------------------------------------

def test_returns_the_canned_response_for_an_agent(client):
    response = _create(client, "researcher")
    payload = json.loads(response.content[0].text)

    assert response.stop_reason == "end_turn"
    assert payload["top_story"]["headline"]
    assert len(payload["candidates"]) >= 5


def test_cio_has_two_distinct_response_keys(client):
    """The CIO calls the API twice per session against two different schemas,
    so it needs two fixture keys - not one 'cio'."""
    proposals = json.loads(_create(client, "cio_proposals", model=SONNET).content[0].text)
    orders = json.loads(_create(client, "cio_orders", model=SONNET).content[0].text)

    assert "proposals" in proposals and "strategy_note" in proposals
    assert "orders" in orders and "rationale" in orders


def test_every_agent_has_a_canned_response(client):
    for agent, model in [
        ("researcher", HAIKU), ("challenger", HAIKU), ("risk", HAIKU),
        ("grader", HAIKU), ("cio_proposals", SONNET), ("cio_orders", SONNET),
    ]:
        payload = json.loads(_create(client, agent, model=model).content[0].text)
        assert isinstance(payload, dict) and payload


def test_response_mirrors_the_anthropic_message_shape(client):
    response = _create(client, "risk")

    assert response.role == "assistant"
    assert response.model == HAIKU
    assert response.content[0].type == "text"
    assert isinstance(response.content[0].text, str)


def test_unknown_model_falls_back_to_the_unique_agent_fixture(client):
    """Model IDs change between phases; a unique per-agent fixture is still
    unambiguous, so the suite shouldn't break on a model rename."""
    response = _create(client, "researcher", model="claude-haiku-9-9")

    assert json.loads(response.content[0].text)["top_story"]


def test_unknown_agent_raises_clearly(client):
    with pytest.raises(FileNotFoundError, match="nonexistent"):
        _create(client, "nonexistent")


# -- call recording --------------------------------------------------------

def test_calls_are_recorded_in_order(client):
    _create(client, "researcher")
    _create(client, "cio_proposals", model=SONNET, max_tokens=4000)

    assert [c["agent"] for c in client.calls] == ["researcher", "cio_proposals"]
    assert client.calls[1]["model"] == SONNET
    assert client.calls[1]["max_tokens"] == 4000


def test_calls_for_filters_by_agent(client):
    _create(client, "researcher")
    _create(client, "risk")
    _create(client, "researcher")

    assert len(client.calls_for("researcher")) == 2


def test_output_config_and_thinking_are_recorded(client):
    """Phase 2 asserts effort is Sonnet-only and thinking is never sent to
    Haiku (DECISIONS C4), which requires these to survive the call."""
    schema = {"type": "object"}
    _create(
        client, "cio_proposals", model=SONNET,
        output_config={"format": {"type": "json_schema", "schema": schema}},
        thinking={"type": "disabled"},
    )

    call = client.calls[0]
    assert call["output_config"]["format"]["schema"] == schema
    assert call["thinking"] == {"type": "disabled"}


def test_assert_not_called_helper(client):
    client.assert_not_called()

    _create(client, "risk")

    with pytest.raises(AssertionError, match="risk"):
        client.assert_not_called()


# -- failure mode 1: the call raises --------------------------------------

def test_raise_on_makes_that_agent_raise(client):
    client.raise_on("cio_proposals")

    with pytest.raises(RuntimeError, match="cio_proposals"):
        _create(client, "cio_proposals", model=SONNET)


def test_raise_on_is_scoped_to_one_agent(client):
    """Fail-closed for CIO and Risk, fail-open for Researcher and Challenger -
    testing that table requires failing exactly one agent at a time."""
    client.raise_on("risk")

    assert _create(client, "researcher").stop_reason == "end_turn"
    with pytest.raises(RuntimeError):
        _create(client, "risk")


def test_raise_on_accepts_a_custom_exception(client):
    client.raise_on("challenger", ConnectionError("connection reset"))

    with pytest.raises(ConnectionError, match="connection reset"):
        _create(client, "challenger")


def test_a_raising_call_is_still_recorded(client):
    """The cost meter and the transcript both need to know an attempt happened."""
    client.raise_on("risk")

    with pytest.raises(RuntimeError):
        _create(client, "risk")

    assert len(client.calls_for("risk")) == 1


# -- failure mode 2: malformed JSON ---------------------------------------

def test_return_malformed_json_breaks_the_parse(client):
    client.return_malformed_json("cio_proposals")

    text = _create(client, "cio_proposals", model=SONNET).content[0].text

    with pytest.raises(json.JSONDecodeError):
        json.loads(text)


def test_malformed_json_still_returns_a_well_formed_message(client):
    """Structured outputs make this server-side-impossible, but the retry
    path still has to exist (DECISIONS C3) - so the response object itself
    must look normal, with only the text being bad."""
    client.return_malformed_json("researcher")

    response = _create(client, "researcher")

    assert response.stop_reason == "end_turn"
    assert response.usage.output_tokens > 0


# -- failure mode 3: stop_reason ------------------------------------------

def test_return_stop_reason_max_tokens_truncates_mid_json(client):
    """This is DECISIONS C2 reproduced offline: at too low a max_tokens the
    CIO truncates mid-JSON, the parse fails, and fail-closed aborts the
    session. Structured outputs do NOT protect against it."""
    client.return_stop_reason("cio_proposals", "max_tokens")

    response = _create(client, "cio_proposals", model=SONNET)

    assert response.stop_reason == "max_tokens"
    with pytest.raises(json.JSONDecodeError):
        json.loads(response.content[0].text)


def test_return_stop_reason_refusal(client):
    client.return_stop_reason("challenger", "refusal")

    assert _create(client, "challenger").stop_reason == "refusal"


# -- usage / cost ----------------------------------------------------------

def test_usage_defaults_show_a_cache_hit(client):
    """Default to a hit above the Haiku 4096 floor so a test that forgets to
    configure usage doesn't accidentally assert a silently-broken cache."""
    usage = _create(client, "researcher").usage

    assert usage.cache_read_input_tokens > 0
    assert usage.input_tokens > 0
    assert usage.output_tokens > 0


def test_usage_is_configurable_per_client(agent_responses_dir):
    client = FakeAnthropicClient(
        agent_responses_dir,
        usage={"input_tokens": 10, "output_tokens": 20,
               "cache_creation_input_tokens": 5000, "cache_read_input_tokens": 0},
    )

    usage = _create(client, "researcher").usage

    assert usage.cache_creation_input_tokens == 5000
    assert usage.cache_read_input_tokens == 0


def test_set_usage_simulates_a_silently_broken_cache(client):
    """DECISIONS C1: below the model's minimum prefix there is no error and
    no cache - just cache_creation_input_tokens 0. Phase 2's cost meter has
    to be able to detect that, so the fake has to be able to produce it."""
    client.set_usage(cache_creation_input_tokens=0, cache_read_input_tokens=0)

    usage = _create(client, "researcher").usage

    assert usage.cache_creation_input_tokens == 0
    assert usage.cache_read_input_tokens == 0


# -- overrides / reset -----------------------------------------------------

def test_set_response_overrides_the_fixture(client):
    """Tests needing a specific payload - an empty proposal list, a veto -
    shouldn't have to add a fixture file for each one."""
    client.set_response("cio_proposals", {"proposals": [], "strategy_note": "Holding."})

    payload = json.loads(_create(client, "cio_proposals", model=SONNET).content[0].text)

    assert payload["proposals"] == []


def test_reset_clears_calls_and_failure_modes(client):
    client.raise_on("risk")
    _create(client, "researcher")

    client.reset()

    assert client.calls == []
    assert _create(client, "risk").stop_reason == "end_turn"
