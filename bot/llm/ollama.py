"""Ollama backend: the laptop's local model, zero marginal cost.

Translation from the Anthropic request shape:
  system (list of blocks)       -> one system message, shared block first
  output_config.format.schema   -> Ollama `format` (server-side JSON-schema decoding)
  max_tokens                    -> options.num_predict
  thinking                      -> `think` from the routing table, never from kwargs
  done_reason == "length"       -> stop_reason "max_tokens", so the base class's
                                   retry-with-2x-room still applies.

No retries and no sleeps here (invariant 4's spirit): a transport error raises
BackendError and the router decides what happens next.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from bot.llm.message import BackendError, LLMMessage, LLMUsage, output_schema, system_text, user_text

logger = logging.getLogger(__name__)

# 32768 was too small: the Grader reads up to three full meeting records plus
# the blotter and every lesson, and at 2026-11-30-close that came to 45,116
# tokens. Ollama answered 400 ("exceeds the available context size") and the
# Grader fell back to Haiku. 65536 costs ~3 GB more (27 GB vs 24 GB for
# qwen3.6-35b-a3b) and stays one value for every agent on purpose: a per-agent
# num_ctx would make Ollama reload the model between calls.
DEFAULT_NUM_CTX = 65536
DEFAULT_TIMEOUT_S = 900
# With think=True, Ollama's num_predict caps reasoning PLUS answer - the same
# trap as DECISIONS C2 on claude-sonnet-5. The agent's max_tokens is sized for
# the answer alone (a Haiku-tier 1200), so thinking gets its own allowance on
# top; otherwise every think-mode call truncates, retries at 2x, and truncates.
THINK_BUDGET_TOKENS = 6000

PostFn = Callable[..., Any]


class _Messages:
    def __init__(self, backend: "OllamaBackend") -> None:
        self._backend = backend

    def create(self, **kwargs: Any) -> LLMMessage:
        return self._backend.create(**kwargs)


class OllamaBackend:
    name = "ollama"

    def __init__(
        self,
        host: str,
        model: str,
        *,
        think: bool = False,
        num_ctx: int = DEFAULT_NUM_CTX,
        timeout_s: int = DEFAULT_TIMEOUT_S,
        post: PostFn | None = None,
        keep_alive: str = "30m",
    ) -> None:
        self.host = host.rstrip("/")
        self.model = model
        self.think = think
        self.num_ctx = num_ctx
        self.timeout_s = timeout_s
        # The meetings keep the model resident for 30m; the all-day collector
        # uses a short keep_alive so 27 GB is not pinned between its runs.
        self.keep_alive = keep_alive
        if post is None:
            import requests

            post = requests.post
        self._post = post
        self.messages = _Messages(self)

    @property
    def served_by(self) -> str:
        return f"ollama:{self.model}"

    def create(self, **kwargs: Any) -> LLMMessage:
        body: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "think": self.think,
            "messages": [
                {"role": "system", "content": system_text(kwargs.get("system"))},
                {"role": "user", "content": user_text(kwargs.get("messages"))},
            ],
            "options": {
                "num_ctx": self.num_ctx,
                "num_predict": int(kwargs.get("max_tokens", 4000))
                + (THINK_BUDGET_TOKENS if self.think else 0),
            },
            # Keep the model resident between agents in one session, so the
            # shared-block KV prefix is reused (measured: 12.5s -> 0.1s prefill).
            "keep_alive": self.keep_alive,
        }
        schema = output_schema(kwargs)
        if schema is not None:
            body["format"] = schema

        try:
            response = self._post(f"{self.host}/api/chat", json=body, timeout=self.timeout_s)
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            # Ollama puts the reason ("exceeds the available context size",
            # "model not found") in the body of a 4xx; HTTPError alone says
            # only "400 Bad Request", which hid the real cause on 2026-11-30.
            detail = ""
            body_text = getattr(getattr(exc, "response", None), "text", "")
            if isinstance(body_text, str) and body_text:
                detail = f" - {body_text[:300]}"
            raise BackendError(
                f"ollama {self.model}: {type(exc).__name__}: {exc}{detail}"
            ) from exc

        if data.get("error"):
            raise BackendError(f"ollama {self.model}: {data['error']}")

        done_reason = data.get("done_reason", "stop")
        text = (data.get("message") or {}).get("content", "") or ""
        return LLMMessage(
            text=text,
            stop_reason="max_tokens" if done_reason == "length" else "end_turn",
            served_by=self.served_by,
            usage=LLMUsage(
                input_tokens=int(data.get("prompt_eval_count") or 0),
                output_tokens=int(data.get("eval_count") or 0),
            ),
        )


def ollama_is_up(host: str, *, get: Callable[..., Any] | None = None, timeout_s: int = 5) -> bool:
    """Health probe for the runner and the live smoke. Never raises."""
    if get is None:
        import requests

        get = requests.get
    try:
        response = get(f"{host.rstrip('/')}/api/tags", timeout=timeout_s)
        return response.status_code == 200 and isinstance(response.json().get("models"), list)
    except Exception as exc:
        logger.warning("[warn] ollama health probe failed: %s", type(exc).__name__)
        return False


__all__ = ["OllamaBackend", "ollama_is_up"]
