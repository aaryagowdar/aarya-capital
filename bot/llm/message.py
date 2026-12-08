"""The message shape every local backend returns.

Mirrors the fields of `anthropic.types.Message` that `bot/agents/base.py`
reads (`content[].text`, `stop_reason`, `usage.*`), plus `served_by`: the
`<backend>:<model>` that actually answered. The Agent base records that in
the transcript instead of the logical model name, so a session that fell back
from the subscription to the local model says so.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0


@dataclass
class TextBlock:
    text: str
    type: str = "text"


@dataclass
class LLMMessage:
    text: str
    stop_reason: str
    served_by: str
    usage: LLMUsage = field(default_factory=LLMUsage)

    @property
    def content(self) -> list[TextBlock]:
        return [TextBlock(self.text)]

    @property
    def model(self) -> str:
        return self.served_by


class BackendError(Exception):
    """A backend could not produce a message at all (transport, auth, CLI
    error). The router catches it and tries the next backend in the chain."""


def system_text(system: object) -> str:
    """Flattens Anthropic-style `system` (a string or a list of text blocks
    carrying cache_control) to plain text. Order is preserved, so the shared
    block stays first and byte-identical - which is exactly what the local
    prefix cache and invariant 2 both need."""
    if isinstance(system, str):
        return system
    if isinstance(system, list):
        return "".join(
            block.get("text", "") for block in system if isinstance(block, dict)
        )
    return ""


def user_text(messages: object) -> str:
    """Concatenates the user turns. The pipeline sends exactly one."""
    parts: list[str] = []
    for message in messages or []:  # type: ignore[union-attr]
        content = message.get("content", "")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            parts.extend(b.get("text", "") for b in content if isinstance(b, dict))
    return "\n\n".join(parts)


def output_schema(kwargs: dict) -> dict | None:
    fmt = (kwargs.get("output_config") or {}).get("format") or {}
    return fmt.get("schema") if fmt.get("type") == "json_schema" else None
