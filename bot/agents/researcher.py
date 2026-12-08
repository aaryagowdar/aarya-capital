"""Researcher - agent 1, Haiku, fail-open.

Condenses the raw feeds into the briefing that is the CIO's only view of the
news. Because it is the only news path, its failure policy matters: it fails
**open**, so a dead Researcher means the CIO proceeds on quant tables and the
portfolio alone, flagged in the transcript, rather than the session aborting
(PLAN.md's failure-policy table, CLAUDE.md invariant 3).

The prompt lives in `bot/prompts/researcher.md` rather than in this file so it
can be read and edited as prose. The **feeds themselves are not sent here** -
they belong to the session's shared context block, which every agent shares
and which carries the cache breakpoint (invariant 2). This agent's own message
is just its role.
"""

from __future__ import annotations

from typing import Any

from bot.agents.base import FAIL_OPEN, Agent, AgentResult, load_prompt, load_schema

# PLAN.md section 3.4 budgeted 1200; Phase 11 raised it to 2400 because 6-12
# candidates with catalysts overran 1200 and forced a retry (2026-12-03 live run).
# Haiku on the API path, so `thinking` is never sent and this is a text-only
# ceiling (unlike the CIO - see C2).
RESEARCHER_MAX_TOKENS = 2400

MIN_CANDIDATES = 6
MAX_CANDIDATES = 12


class Researcher(Agent):
    name = "researcher"
    model = "claude-haiku-4-5"
    failure_policy = FAIL_OPEN
    max_tokens = RESEARCHER_MAX_TOKENS

    def __init__(self, client: Any, **kwargs: Any) -> None:
        kwargs.setdefault("schema", load_schema("researcher"))
        super().__init__(client, **kwargs)

    def build_message(self) -> str:
        """The agent-specific half of the call, appended after the cached
        shared block. The feeds are already in that block; repeating them here
        would double the session's input tokens and break the byte-identical
        prefix that makes caching work."""
        return load_prompt("researcher")

    def brief(self, shared_block: str) -> AgentResult:
        return self.run(shared_block, self.build_message(), agent_key="researcher")


def candidate_tickers(payload: dict[str, Any] | None) -> list[str]:
    """Uppercased, deduplicated candidate tickers, in the Researcher's own
    order - that order is its priority. Tolerates a fail-open `None` payload:
    no briefing means no candidates, not a crash."""
    seen: list[str] = []
    for candidate in (payload or {}).get("candidates", []) or []:
        ticker = str(candidate.get("ticker", "")).upper().strip()
        if ticker and ticker not in seen:
            seen.append(ticker)
    return seen


def briefing_summary(payload: dict[str, Any] | None) -> str:
    """One line for the Firm Chat transcript. Falls back to the market summary
    if the model returned no headline, and to a plain statement of absence if
    the whole briefing failed - never an empty string, which would render as a
    blank row on the dashboard."""
    if not payload:
        return "No briefing today - the Researcher did not return one."
    headline = (payload.get("top_story") or {}).get("headline") or ""
    return headline.strip() or (payload.get("market_summary") or "").strip() or "Briefing filed."
