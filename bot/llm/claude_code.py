"""Claude Code CLI backend: the user's Claude subscription, no API key.

Runs `claude -p` headless with no tools, no MCP, no session persistence and
the agent's JSON schema as `--json-schema`, then reads `structured_output`
from the `--output-format json` result (verified 2026-11-29).

**The API-key variables are stripped from the child environment.** With
ANTHROPIC_API_KEY set, the CLI would bill the API instead of the subscription
- the exact spend this backend exists to avoid. That is a structural guarantee
here, not a convention, and tests/test_llm_backends.py asserts it.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping

from bot.llm.message import BackendError, LLMMessage, LLMUsage, output_schema, system_text, user_text

logger = logging.getLogger(__name__)

# Never let these reach the child: each one would route the CLI to API billing.
STRIPPED_ENV_VARS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_PROFILE",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
)
DEFAULT_TIMEOUT_S = 600

RunFn = Callable[..., Any]


# Meta keys the CLI's schema validator refuses ("no schema with key or ref
# https://json-schema.org/draft/2020-12/schema" - found 2026-11-29). They carry
# no constraint, so dropping them changes nothing the model is held to.
_SCHEMA_META_KEYS = ("$schema", "$id", "$comment", "title", "description")


def cli_schema(schema: dict) -> dict:
    """The schema as `--json-schema` accepts it: top-level meta keys removed."""
    return {k: v for k, v in schema.items() if k not in _SCHEMA_META_KEYS}


def child_env(parent: Mapping[str, str]) -> dict[str, str]:
    return {k: v for k, v in parent.items() if k not in STRIPPED_ENV_VARS}


class _Messages:
    def __init__(self, backend: "ClaudeCodeBackend") -> None:
        self._backend = backend

    def create(self, **kwargs: Any) -> LLMMessage:
        return self._backend.create(**kwargs)


class ClaudeCodeBackend:
    name = "claude-code"

    def __init__(
        self,
        model: str,
        *,
        binary: str = "claude",
        timeout_s: int = DEFAULT_TIMEOUT_S,
        run: RunFn | None = None,
        parent_env: Mapping[str, str] | None = None,
    ) -> None:
        self.model = model
        self.binary = binary
        self.timeout_s = timeout_s
        self._run = run or subprocess.run
        # Captured once at construction; this module never reads os.environ
        # for configuration - it only forwards the process env minus keys.
        self._env = child_env(parent_env if parent_env is not None else os.environ)
        self.messages = _Messages(self)

    @property
    def served_by(self) -> str:
        return f"claude-code:{self.model}"

    def command(self, system_prompt_file: Path, schema: dict | None) -> list[str]:
        cmd = [
            self.binary, "-p",
            "--model", self.model,
            "--output-format", "json",
            "--tools", "",
            "--no-session-persistence",
            "--strict-mcp-config",
            "--system-prompt-file", str(system_prompt_file),
        ]
        if schema is not None:
            cmd += ["--json-schema", json.dumps(cli_schema(schema), sort_keys=True)]
        return cmd

    def create(self, **kwargs: Any) -> LLMMessage:
        schema = output_schema(kwargs)
        with tempfile.TemporaryDirectory(prefix="aarya-cc-") as tmp:
            prompt_file = Path(tmp) / "system.md"
            prompt_file.write_text(system_text(kwargs.get("system")), encoding="utf-8")
            try:
                proc = self._run(
                    self.command(prompt_file, schema),
                    input=user_text(kwargs.get("messages")),
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_s,
                    env=self._env,
                    cwd=tmp,  # no project CLAUDE.md / settings leak into the agent
                )
            except Exception as exc:
                raise BackendError(f"claude-code {self.model}: {type(exc).__name__}: {exc}") from exc

        try:
            result = json.loads(proc.stdout or "")
        except (json.JSONDecodeError, ValueError) as exc:
            raise BackendError(
                f"claude-code {self.model}: exit {proc.returncode}, unparseable output "
                f"({(proc.stderr or '')[:200]!r})"
            ) from exc

        if result.get("is_error") or proc.returncode != 0:
            raise BackendError(
                f"claude-code {self.model}: {result.get('subtype')} "
                f"{str(result.get('result') or result.get('api_error_status'))[:200]}"
            )

        structured = result.get("structured_output")
        if schema is not None and structured is not None:
            text = json.dumps(structured)
        else:
            text = str(result.get("result") or "")

        usage = result.get("usage") or {}
        stop = result.get("stop_reason")
        return LLMMessage(
            text=text,
            stop_reason="max_tokens" if stop == "max_tokens" else "end_turn",
            served_by=self.served_by,
            usage=LLMUsage(
                input_tokens=int(usage.get("input_tokens") or 0),
                output_tokens=int(usage.get("output_tokens") or 0),
                cache_creation_input_tokens=int(usage.get("cache_creation_input_tokens") or 0),
                cache_read_input_tokens=int(usage.get("cache_read_input_tokens") or 0),
            ),
        )
