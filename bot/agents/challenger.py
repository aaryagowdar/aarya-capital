"""Challenger - agent 3, Haiku, fail-open. The red team.

**This module's whole reason to exist is what it does NOT send.** PLAN.md
section 7 rule 4: fresh-context verification beats self-critique. The
Challenger sees the *trades* - action, ticker, size - plus the session's
market data, and never the CIO's case for them. Leak the thesis in and the
design collapses back into asking one model to critique its own argument,
which is the thing the rule says does not work.

The filter is a **whitelist** (`VISIBLE_PROPOSAL_FIELDS`), not a blacklist.
A blacklist is correct only until someone adds a field to
`schemas/cio_proposals.json` - the new field then flows straight through into
the Challenger's context and nothing fails. With a whitelist, forgetting to
update this module means the Challenger sees *less*, which is the safe
direction of the mistake.

Fail-open (PLAN.md's failure-policy table): no rebuttal is filed, the session
carries on, and `bot/agents/cio.py` states the absence to the CIO as a fact
rather than as an empty section.
"""

from __future__ import annotations

from typing import Any

from bot.agents.base import FAIL_OPEN, Agent, AgentResult, load_prompt, load_schema, render_section

# PLAN.md section 3.4 originally budgeted 800. Raised to 4096 (2026-08-17,
# matching RISK_MAX_TOKENS's identical fix in 6a16a53) after a live 4-trade
# session - Compliance's session max - truncated on both attempts at 800
# (output_tokens: 1600 = 800+800, the same both-attempts-truncate signature
# CIO hit twice at 4000 and 8000). One bear_case paragraph per proposal, up
# to 4 proposals, does not fit in 800; it is not a small nudge for the same
# reason CIO's wasn't - see docs/BUILD_LOG.md 2026-08-17.
CHALLENGER_MAX_TOKENS = 4096

# The only fields of a CIO proposal the Challenger is allowed to see: the
# trade, and nothing about why. `thesis` and `strategy_note` are the CIO's
# reasoning outright; `invalidation` is its own statement of what would prove
# it wrong, which is the exact question the Challenger is being asked
# independently; `conviction_1to10` is an anchor on how hard to push. All four
# stay out.
VISIBLE_PROPOSAL_FIELDS = ("action", "ticker", "alloc_pct")

NO_PROPOSALS = (
    "The CIO proposed no trades this session, so there is nothing to challenge. "
    "Return an empty rebuttals list rather than inventing a trade to argue with."
)


def strip_reasoning(proposals: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The CIO's proposal memo reduced to the trades themselves.

    Tolerates a None payload: the CIO fails closed, so in practice a session
    that reaches the Challenger has proposals - but a caller holding an empty
    memo should get an empty list rather than an exception.
    """
    out: list[dict[str, Any]] = []
    for proposal in (proposals or {}).get("proposals", []) or []:
        if not isinstance(proposal, dict):
            continue
        out.append({
            field: proposal[field] for field in VISIBLE_PROPOSAL_FIELDS if field in proposal
        })
    return out


class Challenger(Agent):
    name = "challenger"
    model = "claude-haiku-4-5"
    failure_policy = FAIL_OPEN
    max_tokens = CHALLENGER_MAX_TOKENS

    def __init__(self, client: Any, **kwargs: Any) -> None:
        kwargs.setdefault("schema", load_schema("challenger"))
        super().__init__(client, **kwargs)

    def build_message(self, proposals: dict[str, Any] | None) -> str:
        """The agent-specific half of the call, appended after the cached
        shared block. The market data is already in that block; only the
        trade list is new here - and it arrives stripped."""
        return "\n\n".join([
            load_prompt("challenger"),
            render_section("THE TRADES ON THE TABLE", strip_reasoning(proposals), NO_PROPOSALS),
        ])

    def challenge(self, shared_block: str, *, proposals: dict[str, Any] | None) -> AgentResult:
        return self.run(shared_block, self.build_message(proposals), agent_key="challenger")


def concern_levels(payload: dict[str, Any] | None) -> dict[str, int]:
    """Ticker -> concern_level, for the dashboard's Challenger chips and for
    the Sheets blotter column. Tolerates the fail-open None payload."""
    out: dict[str, int] = {}
    for rebuttal in (payload or {}).get("rebuttals", []) or []:
        ticker = str(rebuttal.get("ticker", "")).upper().strip()
        level = rebuttal.get("concern_level")
        if ticker and isinstance(level, int):
            out[ticker] = level
    return out


def rebuttal_summary(payload: dict[str, Any] | None) -> str:
    """One line for the Firm Chat. Never an empty string, and the fail-open
    case says what happened rather than rendering as a blank row."""
    if not payload:
        return "No rebuttal filed - the Challenger did not respond this session."
    rebuttals = payload.get("rebuttals") or []
    if not rebuttals:
        return "No objection to any of today's proposals."
    highest = max(rebuttals, key=lambda r: r.get("concern_level") or 0)
    return (
        f"{len(rebuttals)} rebuttal(s) filed; the strongest objection is to "
        f"{highest.get('ticker', 'an unnamed ticker')} at concern level "
        f"{highest.get('concern_level', '?')}."
    )
