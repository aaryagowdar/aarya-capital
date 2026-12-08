"""Offline stand-in for anthropic.Anthropic.

This is the object that lets CLAUDE.md's entire failure-policy table be
unit-tested without one paid call: CIO and Risk fail closed, Researcher and
Challenger fail open, Grader and Scribe never block. Each of those branches
needs a *different* kind of API failure to reach it, so the three failure
modes below are the point of this class, not an extra.

CONTRACT FOR PHASE 2's Agent BASE CLASS
---------------------------------------
The real `messages.create()` has no idea which agent is calling it - that
identity lives in our code. This fake needs it to pick a canned response, so
it accepts an extra `agent=` keyword. Phase 2 must pass it in exactly ONE
place and only to the fake:

    kwargs = {...}
    if isinstance(self.client, FakeAnthropicClient):
        kwargs["agent"] = self.name
    response = self.client.messages.create(**kwargs)

Never send `agent=` to the real client - it will 400.

Canned responses live in tests/fixtures/agent_responses/<agent>__<model>.json.
The CIO has two keys, `cio_proposals` and `cio_orders`, because it calls the
API twice per session against two different schemas.
"""

import json
from pathlib import Path
from typing import Any

DEFAULT_FIXTURES_DIR = Path("tests/fixtures/agent_responses")

# Rough but realistic defaults: a cache hit on a shared block comfortably
# above the Haiku 4096-token floor (DECISIONS C1). Override per test with
# set_usage() when asserting on cost or cache discipline.
DEFAULT_USAGE = {
    "input_tokens": 320,
    "output_tokens": 640,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 5200,
}


class FakeUsage:
    def __init__(self, **kwargs: int) -> None:
        merged = {**DEFAULT_USAGE, **kwargs}
        self.input_tokens: int = merged["input_tokens"]
        self.output_tokens: int = merged["output_tokens"]
        self.cache_creation_input_tokens: int = merged["cache_creation_input_tokens"]
        self.cache_read_input_tokens: int = merged["cache_read_input_tokens"]

    def __repr__(self) -> str:
        return (
            f"<FakeUsage in={self.input_tokens} out={self.output_tokens} "
            f"cache_write={self.cache_creation_input_tokens} "
            f"cache_read={self.cache_read_input_tokens}>"
        )


class FakeTextBlock:
    def __init__(self, text: str) -> None:
        self.type = "text"
        self.text = text


class FakeMessage:
    """Mirrors the fields of anthropic.types.Message that this bot reads."""

    def __init__(self, text: str, model: str, stop_reason: str, usage: FakeUsage) -> None:
        self.id = "msg_fake"
        self.type = "message"
        self.role = "assistant"
        self.model = model
        self.stop_reason = stop_reason
        self.stop_sequence = None
        self.content = [FakeTextBlock(text)]
        self.usage = usage


class FakeAnthropicClient:
    def __init__(
        self,
        fixtures_dir: str | Path = DEFAULT_FIXTURES_DIR,
        usage: dict[str, int] | None = None,
    ) -> None:
        self.fixtures_dir = Path(fixtures_dir)
        self.usage = FakeUsage(**(usage or {}))
        self.messages = _FakeMessages(self)

        # Every create() call's kwargs, in order. Phase 2+ asserts against
        # this for cache-breakpoint placement and prompt content.
        self.calls: list[dict[str, Any]] = []

        self._raise_on: dict[str, Exception] = {}
        self._malformed: set[str] = set()
        self._stop_reasons: dict[str, str] = {}
        self._overrides: dict[str, Any] = {}

    # -- failure modes -----------------------------------------------------

    def raise_on(self, agent: str, exc: Exception | None = None) -> None:
        """Make this agent's call raise, as a transport/API error would.
        Exercises the fail-closed (CIO, Risk) and fail-open (Researcher,
        Challenger) branches."""
        self._raise_on[agent] = exc or RuntimeError(
            f"Simulated API failure for agent {agent!r}"
        )

    def return_malformed_json(self, agent: str) -> None:
        """Return text that is not valid JSON. Structured outputs make this
        impossible server-side, but the retry path still has to exist for
        the cases where they do not apply (DECISIONS C3)."""
        self._malformed.add(agent)

    def return_stop_reason(self, agent: str, stop_reason: str) -> None:
        """Return a truncated/refused response. `max_tokens` is the one that
        bit us in DECISIONS C2 - structured outputs do NOT protect against
        it, so it must stay reachable in tests."""
        self._stop_reasons[agent] = stop_reason

    def set_response(self, agent: str, payload: Any) -> None:
        """Override the canned fixture for one agent, for tests that need a
        specific payload (an empty proposal list, a veto, a tripped
        invalidation) rather than the default happy path."""
        self._overrides[agent] = payload

    def set_usage(self, **kwargs: int) -> None:
        self.usage = FakeUsage(**kwargs)

    def reset(self) -> None:
        self.calls.clear()
        self._raise_on.clear()
        self._malformed.clear()
        self._stop_reasons.clear()
        self._overrides.clear()

    # -- test helpers ------------------------------------------------------

    def calls_for(self, agent: str) -> list[dict[str, Any]]:
        return [call for call in self.calls if call.get("agent") == agent]

    def assert_not_called(self) -> None:
        if self.calls:
            agents = [c.get("agent") for c in self.calls]
            raise AssertionError(f"Expected no API calls, got {len(self.calls)}: {agents}")

    # -- response construction --------------------------------------------

    def _load_response_text(self, agent: str, model: str) -> str:
        if agent in self._overrides:
            return json.dumps(self._overrides[agent])

        exact = self.fixtures_dir / f"{agent}__{model}.json"
        if exact.exists():
            return exact.read_text(encoding="utf-8")

        # Model IDs change across phases; a unique per-agent fixture is still
        # unambiguous, so fall back to it rather than failing the whole suite.
        candidates = sorted(self.fixtures_dir.glob(f"{agent}__*.json"))
        if len(candidates) == 1:
            return candidates[0].read_text(encoding="utf-8")
        if not candidates:
            raise FileNotFoundError(
                f"No canned response for agent {agent!r} in {self.fixtures_dir}. "
                f"Expected {agent}__{model}.json. Use set_response() for "
                "one-off payloads."
            )
        raise ValueError(
            f"Ambiguous canned response for agent {agent!r}: {[c.name for c in candidates]}. "
            f"Expected {agent}__{model}.json."
        )


class _FakeMessages:
    def __init__(self, client: FakeAnthropicClient) -> None:
        self._client = client

    def create(
        self,
        model: str = "",
        messages: list | None = None,
        agent: str = "",
        system: Any = None,
        max_tokens: int | None = None,
        output_config: dict | None = None,
        thinking: dict | None = None,
        **kwargs: Any,
    ) -> FakeMessage:
        client = self._client
        client.calls.append({
            "model": model,
            "messages": messages,
            "agent": agent,
            "system": system,
            "max_tokens": max_tokens,
            "output_config": output_config,
            "thinking": thinking,
            **kwargs,
        })

        if agent in client._raise_on:
            raise client._raise_on[agent]

        if agent in client._malformed:
            return FakeMessage(
                text='{"proposals": [{"ticker": "MSFT", "alloc_',
                model=model,
                stop_reason="end_turn",
                usage=client.usage,
            )

        stop_reason = client._stop_reasons.get(agent, "end_turn")
        text = client._load_response_text(agent, model)
        if stop_reason == "max_tokens":
            # Truncated mid-JSON, which is exactly how C2 manifested.
            text = text[: len(text) // 2]

        return FakeMessage(text=text, model=model, stop_reason=stop_reason, usage=client.usage)
