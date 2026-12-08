"""RoutedClient: one `messages.create` surface over several backends.

The Agent base passes `agent=<agent_key>` to any client whose
`accepts_agent_key` is true (the same contract FakeAnthropicClient already
uses), and the router picks that agent's backend chain from bot/models.toml.

One attempt per backend, in order, no sleeps. A BackendError moves to the next
backend with a [warn]; when the chain is exhausted the last error propagates,
and the Agent base's failure policy takes over exactly as it did with the API.
"""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from bot.llm.message import BackendError

logger = logging.getLogger(__name__)

ROUTING_FILE = Path(__file__).resolve().parent.parent / "models.toml"
MODES = frozenset({"off", "shadow", "live"})


@dataclass(frozen=True)
class AgentRoute:
    chain: tuple[str, ...]
    mode: str = "live"


@dataclass(frozen=True)
class Routing:
    backends: dict[str, dict[str, Any]]
    agents: dict[str, AgentRoute] = field(default_factory=dict)
    # Modes for advisory agents that make no LLM call (regime, monitor):
    # they have no chain, only a switch.
    modes: dict[str, str] = field(default_factory=dict)

    def route(self, agent_key: str) -> AgentRoute:
        if agent_key not in self.agents:
            raise KeyError(f"no route for agent {agent_key!r} in {ROUTING_FILE.name}")
        return self.agents[agent_key]

    def mode(self, agent_key: str) -> str:
        route = self.agents.get(agent_key)
        if route is not None:
            return route.mode
        return self.modes.get(agent_key, "off")


def load_routing(path: Path = ROUTING_FILE) -> Routing:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    backends = dict(raw.get("backends") or {})
    agents: dict[str, AgentRoute] = {}
    for key, spec in (raw.get("agents") or {}).items():
        chain = tuple(spec.get("chain") or ())
        mode = spec.get("mode", "live")
        if not chain:
            raise ValueError(f"agent {key!r} has an empty chain")
        unknown = [b for b in chain if b not in backends]
        if unknown:
            raise ValueError(f"agent {key!r} names unknown backends {unknown}")
        if mode not in MODES:
            raise ValueError(f"agent {key!r} has unknown mode {mode!r}")
        agents[key] = AgentRoute(chain=chain, mode=mode)
    modes = {str(k): str(v) for k, v in (raw.get("modes") or {}).items()}
    bad = {k: v for k, v in modes.items() if v not in MODES}
    if bad:
        raise ValueError(f"unknown modes {bad}")
    return Routing(backends=backends, agents=agents, modes=modes)


class _Messages:
    def __init__(self, router: "RoutedClient") -> None:
        self._router = router

    def create(self, **kwargs: Any) -> Any:
        return self._router.create(**kwargs)


class RoutedClient:
    accepts_agent_key = True

    def __init__(self, routing: Routing, build_backend: Callable[[str, dict[str, Any]], Any]) -> None:
        self.routing = routing
        self._build = build_backend
        self._cache: dict[str, Any] = {}
        self.messages = _Messages(self)

    def backend(self, name: str) -> Any:
        if name not in self._cache:
            self._cache[name] = self._build(name, self.routing.backends[name])
        return self._cache[name]

    def create(self, **kwargs: Any) -> Any:
        agent_key = kwargs.pop("agent", None)
        if agent_key is None:
            raise ValueError("RoutedClient needs agent=<agent_key> to pick a route")
        # Anthropic-only request fields that local backends must not see.
        kwargs.pop("model", None)

        last: Exception | None = None
        chain = self.routing.route(agent_key).chain
        for index, name in enumerate(chain):
            try:
                return self.backend(name).messages.create(**kwargs)
            except BackendError as exc:
                last = exc
                nxt = chain[index + 1] if index + 1 < len(chain) else None
                logger.warning(
                    "[warn] [%s] backend %s failed (%s)%s",
                    agent_key, name, exc, f" - falling back to {nxt}" if nxt else " - chain exhausted",
                )
        assert last is not None
        raise last
