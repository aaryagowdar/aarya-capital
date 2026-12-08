"""bot/llm: the Ollama and Claude-subscription backends and the router.

Everything here is offline: HTTP and subprocess are injected fakes.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bot.agents.base import FAIL_CLOSED, FAIL_OPEN, Agent, SessionAborted
from bot.llm.claude_code import STRIPPED_ENV_VARS, ClaudeCodeBackend, child_env
from bot.llm.message import BackendError
from bot.llm.ollama import OllamaBackend, ollama_is_up
from bot.llm.router import ROUTING_FILE, RoutedClient, Routing, AgentRoute, load_routing

SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["yes", "no"]}},
    "required": ["verdict"],
    "additionalProperties": False,
}

REQUEST = {
    "model": "claude-sonnet-5",
    "system": [{"type": "text", "text": "SHARED BLOCK", "cache_control": {"type": "ephemeral"}}],
    "messages": [{"role": "user", "content": "AGENT SPECIFIC"}],
    "max_tokens": 1200,
    "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}},
}


# ---------------------------------------------------------------- Ollama
class _Resp:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._payload = payload
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


def _ollama(payload: dict, calls: list) -> OllamaBackend:
    def post(url: str, json: dict, timeout: int) -> _Resp:
        calls.append((url, json))
        return _Resp(payload)

    return OllamaBackend("http://localhost:11434/", "qwen", think=True, post=post)


def test_ollama_translates_the_anthropic_request_shape():
    calls: list = []
    backend = _ollama({"message": {"content": '{"verdict":"yes"}'}, "done_reason": "stop",
                       "prompt_eval_count": 5700, "eval_count": 40}, calls)

    message = backend.messages.create(**REQUEST)

    url, body = calls[0]
    assert url == "http://localhost:11434/api/chat"
    assert body["messages"][0] == {"role": "system", "content": "SHARED BLOCK"}
    assert body["messages"][1] == {"role": "user", "content": "AGENT SPECIFIC"}
    assert body["format"] == SCHEMA
    # think=True: the answer budget plus a separate reasoning allowance.
    from bot.llm.ollama import THINK_BUDGET_TOKENS

    assert body["options"]["num_predict"] == 1200 + THINK_BUDGET_TOKENS
    assert body["think"] is True and body["stream"] is False
    assert "model" not in body["options"] and body["model"] == "qwen"
    assert message.content[0].text == '{"verdict":"yes"}'
    assert message.stop_reason == "end_turn"
    assert message.served_by == "ollama:qwen"
    assert (message.usage.input_tokens, message.usage.output_tokens) == (5700, 40)


def test_ollama_length_stop_maps_to_max_tokens_so_the_base_retry_applies():
    backend = _ollama({"message": {"content": '{"verd'}, "done_reason": "length"}, [])
    assert backend.messages.create(**REQUEST).stop_reason == "max_tokens"


def test_ollama_transport_error_is_a_backend_error():
    def post(*args: Any, **kwargs: Any) -> Any:
        raise ConnectionError("refused")

    with pytest.raises(BackendError):
        OllamaBackend("http://x", "qwen", post=post).messages.create(**REQUEST)


def test_ollama_4xx_error_carries_the_reason_from_the_body():
    """2026-11-30-close: the log said only "400 Bad Request" while Ollama's
    body said the prompt exceeded the context size."""

    class _HTTPError(Exception):
        def __init__(self) -> None:
            super().__init__("400 Client Error: Bad Request")
            self.response = SimpleNamespace(
                text='{"error":"request (45116 tokens) exceeds the available context size"}'
            )

    class _BadResp(_Resp):
        def raise_for_status(self) -> None:
            raise _HTTPError()

    def post(*args: Any, **kwargs: Any) -> Any:
        return _BadResp({}, status=400)

    with pytest.raises(BackendError, match="exceeds the available context size"):
        OllamaBackend("http://x", "qwen", post=post).messages.create(**REQUEST)


def test_ollama_context_fits_the_largest_grader_prompt_seen():
    """45,116 tokens at 2026-11-30-close. Anything under that sends the
    Grader to the fallback every close session."""
    calls: list = []
    _ollama({"message": {"content": "{}"}}, calls).messages.create(**REQUEST)
    assert calls[0][1]["options"]["num_ctx"] >= 65536


def test_ollama_health_probe_never_raises():
    def get(*args: Any, **kwargs: Any) -> Any:
        raise ConnectionError("down")

    assert ollama_is_up("http://x", get=get) is False
    assert ollama_is_up("http://x", get=lambda *a, **k: _Resp({"models": []})) is True


# ----------------------------------------------------------- Claude Code
def _cc_result(**overrides: Any) -> str:
    result = {
        "type": "result", "subtype": "success", "is_error": False, "stop_reason": "end_turn",
        "result": '{"verdict":"no"}', "structured_output": {"verdict": "no"},
        "usage": {"input_tokens": 2, "output_tokens": 30, "cache_creation_input_tokens": 2400,
                  "cache_read_input_tokens": 0},
    }
    result.update(overrides)
    return json.dumps(result)


class _Run:
    def __init__(self, stdout: str, returncode: int = 0) -> None:
        self.stdout, self.returncode = stdout, returncode
        self.calls: list[dict] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> Any:
        self.calls.append({"cmd": cmd, **kwargs,
                           "system": Path(cmd[cmd.index("--system-prompt-file") + 1]).read_text()})
        return SimpleNamespace(stdout=self.stdout, stderr="", returncode=self.returncode)


def test_claude_code_never_passes_api_credentials_to_the_cli():
    """The whole point of this backend: subscription, never API billing."""
    parent = {name: "secret" for name in STRIPPED_ENV_VARS} | {"HOME": "/home/x", "PATH": "/bin"}
    run = _Run(_cc_result())

    ClaudeCodeBackend("sonnet", run=run, parent_env=parent).messages.create(**REQUEST)

    env = run.calls[0]["env"]
    assert not set(STRIPPED_ENV_VARS) & set(env)
    assert env["HOME"] == "/home/x"
    assert "ANTHROPIC_API_KEY" not in child_env({"ANTHROPIC_API_KEY": "sk"})


def test_claude_code_command_has_no_tools_and_carries_the_schema():
    run = _Run(_cc_result())
    message = ClaudeCodeBackend("sonnet", run=run, parent_env={}).messages.create(**REQUEST)

    call = run.calls[0]
    cmd = call["cmd"]
    assert cmd[:2] == ["claude", "-p"]
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "--no-session-persistence" in cmd and "--strict-mcp-config" in cmd
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == SCHEMA
    assert call["system"] == "SHARED BLOCK"
    assert call["input"] == "AGENT SPECIFIC"
    assert json.loads(message.content[0].text) == {"verdict": "no"}
    assert message.served_by == "claude-code:sonnet"
    assert message.usage.cache_creation_input_tokens == 2400


def test_claude_code_strips_the_meta_schema_key_the_cli_rejects():
    run = _Run(_cc_result())
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": "x", **SCHEMA}
    request = {**REQUEST, "output_config": {"format": {"type": "json_schema", "schema": schema}}}

    ClaudeCodeBackend("sonnet", run=run, parent_env={}).messages.create(**request)

    cmd = run.calls[0]["cmd"]
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == SCHEMA


@pytest.mark.parametrize("stdout,code", [
    ("not json", 1),
    (_cc_result(is_error=True, subtype="error_during_execution", result="rate limited"), 1),
])
def test_claude_code_failures_are_backend_errors(stdout: str, code: int):
    with pytest.raises(BackendError):
        ClaudeCodeBackend("sonnet", run=_Run(stdout, code), parent_env={}).messages.create(**REQUEST)


# ---------------------------------------------------------------- Router
class _Backend:
    def __init__(self, name: str, fail: bool = False) -> None:
        self.name, self.fail, self.calls = name, fail, 0
        self.messages = self

    def create(self, **kwargs: Any) -> Any:
        self.calls += 1
        assert "agent" not in kwargs and "model" not in kwargs
        if self.fail:
            raise BackendError(f"{self.name} down")
        from bot.llm.message import LLMMessage

        return LLMMessage(text='{"verdict":"yes"}', stop_reason="end_turn", served_by=f"test:{self.name}")


def _router(**backends: _Backend) -> RoutedClient:
    routing = Routing(
        backends={name: {} for name in backends},
        agents={"cio_proposals": AgentRoute(chain=tuple(backends)),
                "researcher": AgentRoute(chain=tuple(backends))},
    )
    return RoutedClient(routing, lambda name, spec: backends[name])


def test_router_falls_back_in_chain_order():
    primary, fallback = _Backend("primary", fail=True), _Backend("fallback")
    router = _router(primary=primary, fallback=fallback)

    message = router.messages.create(agent="cio_proposals", **REQUEST)

    assert message.served_by == "test:fallback"
    assert (primary.calls, fallback.calls) == (1, 1)


def test_exhausted_chain_on_a_fail_closed_agent_aborts_the_session():
    router = _router(a=_Backend("a", fail=True), b=_Backend("b", fail=True))
    agent = Agent(router, name="cio", model="claude-sonnet-5", schema=SCHEMA, failure_policy=FAIL_CLOSED)

    with pytest.raises(SessionAborted):
        agent.run("SHARED", "SPECIFIC", agent_key="cio_proposals")


def test_exhausted_chain_on_a_fail_open_agent_proceeds():
    router = _router(a=_Backend("a", fail=True))
    agent = Agent(router, name="researcher", model="claude-haiku-4-5", schema=SCHEMA,
                  failure_policy=FAIL_OPEN)

    result = agent.run("SHARED", "SPECIFIC", agent_key="researcher")

    assert result.failed and result.payload is None


def test_agent_records_the_served_model_at_zero_cost():
    agent = Agent(_router(local=_Backend("local")), name="researcher", model="claude-haiku-4-5",
                  schema=SCHEMA)
    result = agent.run("SHARED", "SPECIFIC", agent_key="researcher")
    assert result.model == "test:local"

    from bot.llm.message import LLMMessage, LLMUsage

    usage = agent._meter(LLMMessage("{}", "end_turn", "ollama:qwen", LLMUsage(9_000_000, 9_000_000)))
    assert usage.usd == 0.0 and usage.input_tokens == 9_000_000


# ------------------------------------------------------- The real table
def test_committed_routing_table_is_valid_and_key_free():
    routing = load_routing(ROUTING_FILE)
    for key in ("cio_proposals", "cio_orders", "risk", "challenger", "researcher", "grader"):
        assert routing.route(key).mode == "live", key
    assert {spec["type"] for spec in routing.backends.values()} <= {"ollama", "claude-code"}
    # The two fail-closed agents always have a second backend to fall back to.
    for key in ("cio_proposals", "cio_orders", "risk"):
        assert len(routing.route(key).chain) >= 2, key


def test_committed_routing_puts_the_cio_on_opus_and_keeps_risk_on_sonnet() -> None:
    """Owner's decision 2026-12-03: the CIO's two calls go to Opus first, with
    Sonnet then local as fallbacks. Risk stays on Sonnet, so the trade's
    author and its last check are different models."""
    from bot.llm.router import load_routing

    routing = load_routing()
    for agent in ("cio_proposals", "cio_orders"):
        assert routing.agents[agent].chain == ("opus", "sonnet", "local_think")
    assert routing.agents["risk"].chain[0] == "sonnet"
