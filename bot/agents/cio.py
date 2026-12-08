"""CIO - agent 2, Sonnet, fail-closed. The only expensive brain.

Two calls per session against two different schemas, so this module is two
`Agent` subclasses behind one facade:

  1. `propose()`  -> schemas/cio_proposals.json, after the Researcher.
  2. `finalize()` -> schemas/cio_orders.json, after the Challenger and Risk.

Both are **fail-closed**: if either cannot produce a valid payload after the
one retry, `Agent.run` raises `SessionAborted` and the session ends with no
orders, with the Scribe still recording it (invariant 3).

`max_tokens` is 8000 on both, never PLAN.md's original 1500 nor C2's original
4000. On `claude-sonnet-5` thinking runs by default and `max_tokens` caps
thinking plus response text, so a smaller budget truncates mid-JSON, the
parse fails, and the fail-closed policy then aborts every session - silently,
from a config default (docs/DECISIONS.md C2). `Agent.__init__` refuses to
construct a Sonnet agent below the floor, so this is belt and braces.

4000 was itself proven insufficient live, on the first real Sonnet call this
project ever made (Phase 5 dry run #1, 2026-08-14): `propose()` truncated on
attempt 1, retried, truncated again, and the session aborted
`aborted_cio_failure` with zero orders - fail-closed working exactly as
designed, but on a config default no fixture could have caught, since
`FakeAnthropicClient` returns canned text with no simulated thinking cost.
Raising the ceiling to 8000 was **not** sufficient either: the very next live
run truncated again at 8000, on both attempts. `CIO`'s `effort` now defaults
to `"medium"` rather than the implicit Sonnet-5 `"high"` for exactly this
reason - see DECISIONS.md C2's addenda, both dated 2026-08-14.

These two calls were designed on the assumption that prompt caching pays here:
caches are scoped per model, and the Sonnet cache written by call 1 should be
read by call 2. **That has not been observed reliably live.** Dry run #1
(2026-08-14) showed `cache_read_input_tokens == 0` on every one of five calls
in the session, Sonnet and Haiku alike, despite the shared block being
verified byte-identical at the application layer.

The schema-invalidation hypothesis carried in this docstring through
2026-08-17 - that `output_config.format` differing per agent breaks the
cache - is **refuted**, not just unconfirmed. Anthropic's documented cache
invalidation hierarchy (verified against the `claude-api` skill, 2026-08-17)
lists exactly what invalidates which cache tier - tool definitions, model
switch, system-prompt content, `tool_choice`, images, `thinking`
enable/disable - and `output_config.format` and `effort` are not on it in
any tier. `bot/pipeline.py`'s `build_shared_block()` also confirms the
architectural claim independently: `shared_block` is frozen once at gather
time and reused verbatim (`block = self.data.shared_block`) for every call
in the session, so there is no code path that could be quietly varying the
cached prefix between calls. The remaining candidates are genuine
infra-level cache-read variance (Anthropic does not guarantee a hit even on
an eligible, in-TTL, byte-identical prefix) or a shared-block non-determinism
this analysis hasn't found yet - not the schema. The shared block passed to
both calls must still be **byte-identical** regardless of whether caching is
actually paying for it - that discipline is cheap and correct either way -
which is why the proposals, rebuttals and verdicts produced during the
session go in the agent-specific message, appended after the breakpoint, and
never into the block itself.
"""

from __future__ import annotations

from typing import Any

from bot.agents.base import (
    FAIL_CLOSED,
    Agent,
    AgentResult,
    load_prompt,
    load_schema,
    render_section,
)

# docs/DECISIONS.md C2. Do not lower this below 8000 without a live smoke run
# proving the lower value survives real adaptive thinking on a real prompt.
CIO_MAX_TOKENS = 8000

MAX_PROPOSALS = 4

# Short enough to live in code rather than in a prompt file: choosing between
# them is program logic, not prose. They are interpolated into
# bot/prompts/cio_proposal.md at `{session_brief}`.
SESSION_BRIEFS = {
    "open": (
        "This is the morning session, just after the bell. Your focus is new "
        "opportunity: digest what happened overnight and before the open, and "
        "open or add to positions where the risk and reward justify it. You may "
        "also exit a position outright on decisive overnight news."
    ),
    "close": (
        "This is the afternoon session, before the bell. Your focus is managing "
        "the book you already hold: review the day's news against your open "
        "positions, take profit where a winner is extended, and cut a loser "
        "whose thesis has broken. Open a new position only where the day's news "
        "created a setup clearly worth owning overnight."
    ),
}

FAILED_BRIEFING = (
    "No briefing today - the Researcher failed and the firm has no news input "
    "this session. Work from the portfolio and the quant tables above, and say "
    "in your strategy note that you were flying without news."
)

NO_CLOSE_BRIEFING = (
    "There is no Researcher briefing at a close session - the Researcher runs only "
    "at the open, by design, so this is the normal state of an afternoon meeting and "
    "not a failure. Your news input is the wire and the headlines in the session "
    "context above, read against the book you already hold."
)


class _CIOCall(Agent):
    """Shared configuration for both Sonnet calls. Named `cio` in the
    transcript either way - the two calls are one agent speaking twice."""

    name = "cio"
    model = "claude-sonnet-5"
    failure_policy = FAIL_CLOSED
    max_tokens = CIO_MAX_TOKENS


class CIOProposals(_CIOCall):
    def __init__(self, client: Any, **kwargs: Any) -> None:
        kwargs.setdefault("schema", load_schema("cio_proposals"))
        super().__init__(client, **kwargs)


class CIOOrders(_CIOCall):
    def __init__(self, client: Any, **kwargs: Any) -> None:
        kwargs.setdefault("schema", load_schema("cio_orders"))
        super().__init__(client, **kwargs)


class CIO:
    """Facade over the two calls. Holds no session state: everything either
    call needs is passed in, so the same instance can run an open and a close
    session without one leaking into the other."""

    name = "cio"

    def __init__(self, client: Any, *, effort: str | None = "medium") -> None:
        # `effort` is Sonnet-only (C4). Defaults to "medium", not omitted -
        # omitting it on claude-sonnet-5 is documented as equivalent to its
        # "high" default, and "high" is what truncated live twice at 8000
        # output tokens in the same session (docs/DECISIONS.md C2's second
        # addendum, 2026-08-14). Adaptive thinking stays on either way -
        # `effort` only bounds how deep it runs, `thinking` is never set here.
        self.proposals = CIOProposals(client, effort=effort)
        self.orders = CIOOrders(client, effort=effort)

    def build_proposal_message(
        self,
        session: str,
        briefing: dict[str, Any] | None,
        *,
        candidates: list[dict[str, Any]] | None = None,
        ticker_briefs: list[dict[str, Any]] | None = None,
    ) -> str:
        """`candidates` is the Analyst's quant table for the tickers the
        Researcher named. It cannot live in the shared block - the block is
        built before the Researcher speaks and must stay byte-identical for
        the rest of the session (invariant 2) - so it is appended here, after
        the cache breakpoint, where per-session material belongs."""
        if session not in SESSION_BRIEFS:
            raise ValueError(f"session must be one of {sorted(SESSION_BRIEFS)}, got {session!r}")

        prompt = load_prompt("cio_proposal").format(session_brief=SESSION_BRIEFS[session])
        return "\n\n".join([
            prompt,
            _briefing_section(briefing, session),
            render_section(
                "QUANT TABLE - CANDIDATES NAMED IN THE BRIEFING",
                list(candidates or []),
                "No candidate rows were computed this session; judge any new name from the "
                "feeds above rather than from a quant table you do not have.",
            ),
            # Only present once the Ticker Analysts are promoted to `live`
            # (bot/models.toml); in shadow mode the CIO never sees them.
            *(
                [render_section(
                    "TICKER ANALYST BRIEFS (ADVISORY, ONE PER NAME)", ticker_briefs,
                    "The ticker analysts filed no briefs this session.",
                )]
                if ticker_briefs is not None
                else []
            ),
        ])

    def build_orders_message(
        self,
        *,
        proposals: dict[str, Any] | None,
        rebuttals: dict[str, Any] | None,
        verdicts: dict[str, Any] | None,
    ) -> str:
        return "\n\n".join([
            load_prompt("cio_orders"),
            render_section("YOUR PROPOSAL MEMO", proposals, "No proposals were recorded."),
            render_section(
                "THE CHALLENGER'S REBUTTALS", rebuttals,
                "No rebuttal was filed this session; the Challenger did not respond.",
            ),
            render_section(
                "THE RISK MANAGER'S VERDICTS", verdicts,
                "No risk verdicts were recorded this session.",
            ),
        ])

    def propose(
        self,
        shared_block: str,
        *,
        session: str,
        briefing: dict[str, Any] | None,
        candidates: list[dict[str, Any]] | None = None,
        ticker_briefs: list[dict[str, Any]] | None = None,
    ) -> AgentResult:
        return self.proposals.run(
            shared_block,
            self.build_proposal_message(
                session, briefing, candidates=candidates, ticker_briefs=ticker_briefs
            ),
            agent_key="cio_proposals",
        )

    def finalize(
        self,
        shared_block: str,
        *,
        proposals: dict[str, Any] | None,
        rebuttals: dict[str, Any] | None,
        verdicts: dict[str, Any] | None,
    ) -> AgentResult:
        return self.orders.run(
            shared_block,
            self.build_orders_message(
                proposals=proposals, rebuttals=rebuttals, verdicts=verdicts
            ),
            agent_key="cio_orders",
        )


def _briefing_section(briefing: dict[str, Any] | None, session: str = "open") -> str:
    """An absent briefing means two completely different things.

    At the open it means the Researcher *failed*, and the CIO has to know it is
    flying without news. At the close the Researcher never runs at all
    (PLAN.md section 2's close pipeline), so telling the CIO the Researcher
    failed would be a plain falsehood about the firm's own process - and the
    CIO would reason from it. Same absent payload, two different facts.
    """
    return render_section(
        "THE RESEARCHER'S BRIEFING", briefing,
        FAILED_BRIEFING if session == "open" else NO_CLOSE_BRIEFING,
    )


def proposal_summary(payload: dict[str, Any] | None) -> str:
    if not payload:
        return "The CIO did not file a proposal memo."
    return (payload.get("strategy_note") or "").strip() or "Proposal memo filed."


def orders_summary(payload: dict[str, Any] | None) -> str:
    if not payload:
        return "The CIO did not issue final orders."
    return (payload.get("rationale") or "").strip() or "Final orders issued."


def vetoed_tickers(verdicts: dict[str, Any] | None) -> set[str]:
    """Tickers Risk vetoed.

    The CIO prompt says a veto stands, but a prompt is guidance, not a control.
    Phase 4c must drop these in Python before the orders reach Compliance -
    Compliance enforces the six hard rules and knows nothing about Risk.
    """
    return {
        str(v.get("ticker", "")).upper().strip()
        for v in (verdicts or {}).get("verdicts", []) or []
        if v.get("action") == "veto"
    }
