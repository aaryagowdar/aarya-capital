"""Agent base class - the model-tiered LLM wrapper every agent uses.

Encodes CLAUDE.md's Model policy and docs/DECISIONS.md C1-C5:
  - Model tier is per-subclass (CIO -> claude-sonnet-5, staff -> claude-haiku-4-5).
  - `thinking` is never sent by this class at all: omitting it is what gives
    Sonnet adaptive thinking (C2's chosen fix, not `disabled`) and gives
    Haiku no thinking, which is correct and cheapest for a JSON-bounded role.
  - `output_config.effort` is only ever attached on a Sonnet-tier model (C4)
    - sending it to Haiku 4.5 is a 400.
  - Structured outputs (`output_config.format`) make schema conformance a
    server guarantee, but not against `stop_reason in {max_tokens, refusal}`
    or a hand-authored fixture that isn't valid JSON - one retry stays for
    those (C3).
  - Failure policy (FAIL_CLOSED / FAIL_OPEN) is a class attribute, enforced
    once here rather than re-implemented per agent (invariant 3): a
    FAIL_CLOSED agent that can't produce a payload raises SessionAborted;
    everything else returns a failed AgentResult and lets the caller carry on.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

FAIL_CLOSED = "fail_closed"
FAIL_OPEN = "fail_open"
# Distinct from FAIL_OPEN in intent, identical in enforcement: Grader, Scribe,
# Telegram and Sheets are post-hoc, so their failure is a [warn] rather than a
# gap in the decision chain (PLAN.md's failure-policy table). Kept as its own
# constant so a reader of a Phase 4b agent can tell which row of that table it
# belongs to; _handle_failure treats it exactly like FAIL_OPEN.
NEVER_BLOCKS = "never_blocks"

# A typo'd policy string must never silently become fail-open on a FAIL_CLOSED
# agent - that is the one direction of this mistake that places trades on
# silence (invariant 3).
_FAILURE_POLICIES = frozenset({FAIL_CLOSED, FAIL_OPEN, NEVER_BLOCKS})

# docs/DECISIONS.md C2: on claude-sonnet-5 thinking runs by default and
# max_tokens caps thinking PLUS response text. Below this the CIO truncates
# mid-JSON, the parse fails, and the fail-closed policy aborts the session
# with no orders - every session, silently. Enforced at construction so a
# subclass that forgets max_tokens is a build error, not a live outage.
SONNET_MIN_MAX_TOKENS = 4000
HAIKU_DEFAULT_MAX_TOKENS = 1200

SCHEMA_DIR = Path("schemas")

# Anchored to this file rather than to the working directory: prompts ship
# inside the package, and a session launched from anywhere must still find
# them. (schemas/ stays cwd-relative - it is repo data, not package data.)
PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"

# $/MTok, effective through 2026-08-31 per CLAUDE.md's Model policy table.
# Revisit alongside docs/DECISIONS.md C6 when Sonnet 5 pricing changes.
PRICING_USD_PER_MTOK = {
    "claude-sonnet-5": {"input": 2.0, "output": 10.0},
    "claude-haiku-4-5": {"input": 1.0, "output": 5.0},
}
# Backends that bill nothing per token: the local Ollama model and the Claude
# subscription via `claude -p` (docs/DECISIONS.md D6). Tokens are still
# metered and recorded - only the dollar figure is zero.
ZERO_COST_PREFIXES = ("ollama:", "claude-code:")
CACHE_WRITE_MULTIPLIER = 1.25
CACHE_READ_MULTIPLIER = 0.1

_RETRYABLE_STOP_REASONS = {"max_tokens", "refusal"}

# C3 keeps one retry because structured outputs do not protect against
# `max_tokens` or `refusal`. For `refusal` and unparseable text a plain retry
# can genuinely heal. For `max_tokens` it cannot: the same prompt under the
# same ceiling truncates in the same place, so the retry buys a second billed
# call and the identical failure. The evidence is in the invoices - the CIO
# truncated at exactly 4000 twice, then at exactly 8000 twice (C2), and the
# Grader at exactly 800 twice (C7). A truncation is the one retryable stop
# reason that says what it needs: more room. So the retry gets more room.
MAX_TOKENS_RETRY_MULTIPLIER = 2


def load_schema(name: str, schema_dir: Path = SCHEMA_DIR) -> dict[str, Any]:
    """Loads schemas/<name>.json for use as output_config.format.schema."""
    path = schema_dir / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def load_prompt(name: str, prompt_dir: Path = PROMPT_DIR) -> str:
    """Loads bot/prompts/<name>.md.

    Prompts are prose and live in their own files so they can be read, diffed
    and edited as prose - a prompt buried in a Python string literal is a
    prompt nobody rereads. UTF-8 is explicit: these contain en dashes, and on
    Windows the default codepage would mangle them (docs/LESSONS.md).
    """
    return (prompt_dir / f"{name}.md").read_text(encoding="utf-8").strip()


def render_section(title: str, payload: Any, absent: str) -> str:
    """A titled block of the session's own output, for an agent-specific message.

    Two rules live here rather than in four copies across the agent modules:

    - `sort_keys=True`, because this text sits after the cache breakpoint but
      still has to be deterministic - an unsorted `json.dumps` is exactly the
      per-call variation invariant 2 exists to keep out of a session.
    - an absent payload is rendered as a **stated fact**, never as an empty
      heading. Every fail-open path in this system hands its consumer a None
      sooner or later, and an empty section reads as a confident empty answer
      ("there was no news today") rather than as a gap (docs/LESSONS.md).
    """
    if not payload:
        return f"=== {title} ===\n{absent}"
    if isinstance(payload, str):
        # Already-rendered prose (the Grader's meeting record). Dumping it
        # would escape every newline into one unreadable JSON string.
        return f"=== {title} ===\n{payload}"
    return f"=== {title} ===\n{json.dumps(payload, indent=2, sort_keys=True)}"


class SessionAborted(Exception):
    """Raised by Agent.run() when a FAIL_CLOSED agent could not produce a
    valid payload, even after the retry. Caught at the top of the session
    orchestrator, which records an aborted transcript (status:
    aborted_cio_failure / aborted_risk_failure) instead of dropping the
    session silently - see schemas/transcript.json."""

    def __init__(self, agent: str, reason: str, usage: "CallUsage | None" = None) -> None:
        self.agent = agent
        self.reason = reason
        # Tokens burned before the abort. An aborting CIO has usually made two
        # full calls; dropping their cost would under-report the session
        # precisely when a retry storm is what needs noticing (PLAN.md 3.6).
        self.usage = usage
        super().__init__(f"{agent} failed closed: {reason}")


@dataclass
class CallUsage:
    """Mirrors schemas/transcript.json's cost.per_call item shape."""

    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int
    usd: float

    @classmethod
    def zero(cls) -> "CallUsage":
        return cls(0, 0, 0, 0, 0.0)

    def __add__(self, other: "CallUsage") -> "CallUsage":
        """A retried call bills every attempt. Summing them is what keeps the
        transcript's reported cost equal to the invoice."""
        return CallUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_creation_input_tokens=(
                self.cache_creation_input_tokens + other.cache_creation_input_tokens
            ),
            cache_read_input_tokens=self.cache_read_input_tokens + other.cache_read_input_tokens,
            usd=self.usd + other.usd,
        )


@dataclass
class AgentResult:
    agent: str
    model: str
    payload: dict[str, Any] | None
    raw_text: str | None
    usage: CallUsage
    failed: bool = False
    error: str | None = None
    stop_reason: str | None = None


def _wants_agent_key(client: Any) -> bool:
    """True for clients that route by agent identity: the test fake, and
    bot/llm/router.RoutedClient. Never true for the real Anthropic SDK client,
    which would 400 on the extra keyword."""
    return _is_fake_client(client) or getattr(client, "accepts_agent_key", False) is True


def _served_model(message: Any, fallback: str) -> str:
    """The model that actually answered: a local backend reports
    `<backend>:<model>` via `served_by`; the API and the fake do not, so the
    agent's logical model stands."""
    served = getattr(message, "served_by", None)
    return served if isinstance(served, str) and served else fallback


def _is_fake_client(client: Any) -> bool:
    """Duck-types tests/fakes/FakeAnthropicClient by class name rather than
    importing it - production code (everything under bot/) must never import
    from tests/. See docs/BUILD_LOG.md's Phase 1 handoff entry for why this
    swap belongs to the caller/base class, not bot/clients.py."""
    return type(client).__name__ == "FakeAnthropicClient"


class Agent:
    """Usable directly (pass name/model/schema/... to the constructor) or by
    subclassing and setting the same names as class attributes - Phase 4a/4b
    agents do the latter. Constructor kwargs win over class attributes so a
    caller can override per instance without a new subclass."""

    name: str = ""
    model: str = ""
    schema: dict[str, Any] | None = None
    failure_policy: str = FAIL_OPEN
    # None means "derive from the model tier" - deliberately NOT a flat number.
    # A subclass that omits max_tokens gets its tier's correct value rather
    # than inheriting a one-size default that would silently under-budget the
    # CIO (C2). Set it explicitly to override.
    max_tokens: int | None = None
    effort: str | None = None  # Sonnet-only (C4); None means omitted.

    def __init__(
        self,
        client: Any,
        *,
        name: str | None = None,
        model: str | None = None,
        schema: dict[str, Any] | None = None,
        failure_policy: str | None = None,
        max_tokens: int | None = None,
        effort: str | None = None,
    ) -> None:
        self.client = client
        self.name = name if name is not None else self.__class__.name
        self.model = model if model is not None else self.__class__.model
        self.schema = schema if schema is not None else self.__class__.schema
        self.failure_policy = (
            failure_policy if failure_policy is not None else self.__class__.failure_policy
        )
        self.effort = effort if effort is not None else self.__class__.effort

        if not self.name:
            raise ValueError("Agent requires a name")
        if not self.model:
            raise ValueError(f"Agent {self.name!r} requires a model")

        if self.failure_policy not in _FAILURE_POLICIES:
            raise ValueError(
                f"Agent {self.name!r} has unknown failure_policy "
                f"{self.failure_policy!r}; expected one of {sorted(_FAILURE_POLICIES)}. "
                "A typo here would silently fail OPEN on an agent meant to fail "
                "closed, which is how a session places trades on agent silence."
            )

        # Resolve max_tokens by tier when nobody set it explicitly (C2).
        resolved = max_tokens if max_tokens is not None else self.__class__.max_tokens
        if resolved is None:
            resolved = SONNET_MIN_MAX_TOKENS if self.is_sonnet else HAIKU_DEFAULT_MAX_TOKENS
        self.max_tokens = resolved

        if self.is_sonnet and self.max_tokens < SONNET_MIN_MAX_TOKENS:
            raise ValueError(
                f"Agent {self.name!r} on {self.model} has max_tokens="
                f"{self.max_tokens}, below the {SONNET_MIN_MAX_TOKENS} floor. "
                "On claude-sonnet-5 thinking is on by default and max_tokens "
                "caps thinking PLUS text, so a lower budget truncates mid-JSON "
                "and the fail-closed policy then aborts the session with no "
                "orders, every session. See docs/DECISIONS.md C2."
            )

    @property
    def is_sonnet(self) -> bool:
        return self.model.startswith("claude-sonnet")

    def run(self, shared_block: str, agent_specific: str, *, agent_key: str | None = None) -> AgentResult:
        """`shared_block` must be byte-identical across every call in a
        session (invariant 2) - it is what carries the cache_control
        breakpoint. `agent_specific` is appended after it, never before."""
        kwargs = self._build_kwargs(shared_block, agent_specific, agent_key)

        # Every attempt is billed, so every attempt is metered and summed.
        billed = CallUsage.zero()

        try:
            payload, raw_text, message, error_reason = self._attempt(kwargs)
        except Exception as exc:  # transport/API error - not retried
            return self._handle_failure(str(exc), usage=billed, stop_reason=None)
        billed = billed + self._meter(message)

        if error_reason is not None:
            retry_kwargs = self._retry_kwargs(kwargs, error_reason)
            logger.warning(
                "[%s] attempt 1 failed (%s), retrying once with max_tokens=%s",
                self.name,
                error_reason,
                retry_kwargs["max_tokens"],
            )
            try:
                payload, raw_text, message, error_reason = self._attempt(retry_kwargs)
            except Exception as exc:
                return self._handle_failure(str(exc), usage=billed, stop_reason=None)
            billed = billed + self._meter(message)
            if error_reason is not None:
                return self._handle_failure(
                    f"failed after retry: {error_reason}",
                    usage=billed,
                    stop_reason=getattr(message, "stop_reason", None),
                )

        return AgentResult(
            agent=self.name,
            model=_served_model(message, self.model),
            payload=payload,
            raw_text=raw_text,
            usage=billed,
            failed=False,
            stop_reason=getattr(message, "stop_reason", None),
        )

    # -- internals -----------------------------------------------------

    def _build_kwargs(
        self, shared_block: str, agent_specific: str, agent_key: str | None
    ) -> dict[str, Any]:
        system = [{"type": "text", "text": shared_block, "cache_control": {"type": "ephemeral"}}]
        messages = [{"role": "user", "content": agent_specific}]

        kwargs: dict[str, Any] = {
            "model": self.model,
            "system": system,
            "messages": messages,
            "max_tokens": self.max_tokens,
        }

        output_config: dict[str, Any] = {}
        if self.schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": self.schema}
        if self.is_sonnet and self.effort is not None:
            output_config["effort"] = self.effort
        if output_config:
            kwargs["output_config"] = output_config

        # `thinking` is deliberately never set here: omitted means adaptive
        # on Sonnet (C2's chosen fix) and no-thinking on Haiku 4.5 (C4).

        if _wants_agent_key(self.client):
            kwargs["agent"] = agent_key or self.name

        return kwargs

    def _retry_kwargs(self, kwargs: dict[str, Any], error_reason: str) -> dict[str, Any]:
        """The retry's kwargs. Identical to the first attempt's, except that a
        truncation gets a larger ceiling - repeating the same one would only
        truncate again. Bounded by the single retry: the budget can double
        once per call, never compound."""
        if error_reason != "max_tokens":
            return kwargs
        return {**kwargs, "max_tokens": kwargs["max_tokens"] * MAX_TOKENS_RETRY_MULTIPLIER}

    def _attempt(self, kwargs: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None, Any, str | None]:
        """One call. Returns (payload, raw_text, message, error_reason).
        A non-None error_reason means this attempt should be retried."""
        message = self.client.messages.create(**kwargs)

        stop_reason = getattr(message, "stop_reason", None)
        if stop_reason in _RETRYABLE_STOP_REASONS:
            return None, None, message, stop_reason

        text = _extract_text(message)
        try:
            payload = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return None, text, message, "invalid_json"

        return payload, text, message, None

    def _meter(self, message: Any) -> CallUsage:
        usage = getattr(message, "usage", None)
        input_tokens = getattr(usage, "input_tokens", 0)
        output_tokens = getattr(usage, "output_tokens", 0)
        cache_creation = getattr(usage, "cache_creation_input_tokens", 0)
        cache_read = getattr(usage, "cache_read_input_tokens", 0)

        model = _served_model(message, self.model)
        price = PRICING_USD_PER_MTOK.get(model)
        if model.startswith(ZERO_COST_PREFIXES):
            usd = 0.0
        elif price is None:
            logger.warning("[%s] no pricing entry for model %r; cost recorded as 0", self.name, model)
            usd = 0.0
        else:
            usd = (
                input_tokens * price["input"]
                + cache_creation * price["input"] * CACHE_WRITE_MULTIPLIER
                + cache_read * price["input"] * CACHE_READ_MULTIPLIER
                + output_tokens * price["output"]
            ) / 1_000_000

        return CallUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_creation_input_tokens=cache_creation,
            cache_read_input_tokens=cache_read,
            usd=usd,
        )

    def _handle_failure(
        self, reason: str, *, usage: CallUsage | None, stop_reason: str | None
    ) -> AgentResult:
        billed = usage or CallUsage.zero()

        if self.failure_policy == FAIL_CLOSED:
            logger.error("[%s] FAIL_CLOSED: %s", self.name, reason)
            raise SessionAborted(self.name, reason, usage=billed)

        # FAIL_OPEN and NEVER_BLOCKS are identical here by design - see the
        # constant's definition for why they stay distinct names.
        logger.warning(
            "[%s] %s: %s - proceeding without this agent",
            self.name, self.failure_policy.upper(), reason,
        )
        return AgentResult(
            agent=self.name,
            model=self.model,
            payload=None,
            raw_text=None,
            usage=billed,
            failed=True,
            error=reason,
            stop_reason=stop_reason,
        )


def _extract_text(message: Any) -> str:
    blocks = getattr(message, "content", []) or []
    return "".join(
        getattr(block, "text", "") for block in blocks if getattr(block, "type", None) == "text"
    )
