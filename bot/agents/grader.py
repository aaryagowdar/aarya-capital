"""Grader - agent 5, Haiku, never blocks. The learning loop.

Runs at every close session, because that is when outcomes exist. It reads
the meeting record and the blotter, decides whether the desk was right for
the right reasons, and writes the lessons and report cards the next session
reads back.

Two things shape this module:

**It grades against theses now, not just the blotter.** Phase 6 wired in
`bot/theses.py`, so the Grader sees which theses closed this session and how,
which open ones are being held past an invalidation the firm itself wrote, and
which invalidations no code can check at all. That last group matters as much
as the other two: an invalidation with no price level can never be flagged, so
its silence must never be read as the thesis working.

**It never grades from the CIO's self-assessment** (PLAN.md section 7 rule 4,
the same rule that keeps the Challenger away from the thesis). The transcript
does contain the CIO's strategy note, and it stays: whether the CIO owned a
bad decision or went quiet about it is itself the most gradeable thing in the
record. What the prompt forbids is *treating that account as evidence* -
which is a judgment instruction, not a filter, because unlike the Challenger's
case there is nothing here that can be mechanically removed without destroying
the material being graded.

`NEVER_BLOCKS`: a Grader failure logs a `[warn]` and the session continues to
the Scribe. Nothing downstream waits on it.
"""

from __future__ import annotations

import json
from typing import Any, Sequence

from bot.agents.base import (
    NEVER_BLOCKS,
    Agent,
    AgentResult,
    load_prompt,
    load_schema,
    render_section,
)

# PLAN.md section 3.4 budgeted 800. That was already tight and Phase 6 pushed
# it over: the Grader now writes `grade_reasoning` against thesis outcomes as
# well as the blotter, on top of an uncapped number of lessons with three prose
# fields each. It truncated on both attempts at 2026-08-19-close and
# 2026-08-20-close - `output_tokens: 1600`, exactly 2 x 800 - and the firm's
# learning loop wrote nothing for two sessions while the session still reported
# `status: completed`, because the Grader never blocks.
#
# Unlike the CIO's repeated raises (DECISIONS C2), this one is boundable: Haiku
# 4.5 omits thinking entirely, so the budget covers response text only, and the
# schema fixes the shape of that text. See docs/DECISIONS.md C7.
GRADER_MAX_TOKENS = 2500

NO_THESIS_RECORD = (
    "The thesis record is empty: no position on the book carries a recorded thesis yet, "
    "so nothing can be graded against an outcome this session. theses.json fills one "
    "trade at a time from here. Say in grade_reasoning that no thesis outcome was "
    "available rather than writing as though one was, and do not read an empty record "
    "as evidence that the firm's theses are holding."
)

NO_MEETING_RECORD = (
    "No meeting record was available for this session, which is itself worth noting. "
    "Grade only what the blotter supports, and give no grade you cannot point at "
    "evidence for."
)

NO_BLOTTER = (
    "No trades are on the blotter for the period under review. A session that traded "
    "nothing is a decision like any other and is graded as one."
)

NO_PRIOR_LESSONS = (
    "No lessons are on record yet, so anything you write starts the firm's memory and "
    "`supersedes` is null for every entry."
)


class Grader(Agent):
    name = "grader"
    model = "claude-haiku-4-5"
    failure_policy = NEVER_BLOCKS
    max_tokens = GRADER_MAX_TOKENS

    def __init__(self, client: Any, **kwargs: Any) -> None:
        kwargs.setdefault("schema", load_schema("grader"))
        super().__init__(client, **kwargs)

    def build_message(
        self,
        *,
        transcripts: Sequence[dict[str, Any]] | None = None,
        trades: Sequence[dict[str, Any]] | None = None,
        prior_lessons: Sequence[dict[str, Any]] | None = None,
        thesis_outcomes: Any = None,
    ) -> str:
        """`transcripts` are Scribe transcripts, oldest first, already windowed
        by the caller - how many sessions of history to pay for is the
        pipeline's decision, not this agent's."""
        return "\n\n".join([
            load_prompt("grader"),
            render_section(
                "THE MEETING RECORD", render_meeting(transcripts), NO_MEETING_RECORD
            ),
            render_section("THE BLOTTER - WHAT ACTUALLY TRADED", list(trades or []), NO_BLOTTER),
            render_section("THESIS OUTCOMES", thesis_outcomes, NO_THESIS_RECORD),
            render_section(
                "LESSONS ALREADY ON RECORD", list(prior_lessons or []), NO_PRIOR_LESSONS
            ),
        ])

    def grade(
        self,
        shared_block: str,
        *,
        transcripts: Sequence[dict[str, Any]] | None = None,
        trades: Sequence[dict[str, Any]] | None = None,
        prior_lessons: Sequence[dict[str, Any]] | None = None,
        thesis_outcomes: Any = None,
    ) -> AgentResult:
        message = self.build_message(
            transcripts=transcripts,
            trades=trades,
            prior_lessons=prior_lessons,
            thesis_outcomes=thesis_outcomes,
        )
        return self.run(shared_block, message, agent_key="grader")


def render_meeting(transcripts: Sequence[dict[str, Any]] | None) -> str:
    """The Firm Chat as text, one session at a time.

    Payloads are included where an agent emitted one: a body line summarizes,
    but "were the Challenger's warnings right" cannot be answered from a
    summary of a bear case. Timestamps are dropped - they carry no grading
    signal and every one of them is per-call variation.
    """
    blocks: list[str] = []
    for transcript in transcripts or []:
        if not isinstance(transcript, dict):
            continue
        header = (
            f"--- {transcript.get('session_id', 'unknown session')} "
            f"({transcript.get('date', 'undated')}, {transcript.get('session', '?')} session, "
            f"status: {transcript.get('status', 'unknown')}) ---"
        )
        lines = [header]
        for message in transcript.get("messages") or []:
            lines.append(f"[{message.get('agent', '?')}] {message.get('body', '')}".rstrip())
            payload = message.get("payload")
            if payload:
                lines.append(json.dumps(payload, indent=2, sort_keys=True))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def report_cards(payload: dict[str, Any] | None) -> dict[str, str]:
    """The letter grades, or an empty dict.

    Never invents a default grade: the dashboard renders a missing grade as a
    dash, and a fabricated "C" on a session the Grader never scored would
    enter the report-card history as though it had been earned.
    """
    cards = (payload or {}).get("report_cards") or {}
    return {agent: grade for agent, grade in cards.items() if isinstance(grade, str)}


def lessons_from(payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The session's lessons, for `data/lessons.json`. An empty list is a
    legitimate result - the prompt asks for one rather than a manufactured
    lesson - and so is a None payload, which is the never-blocks case."""
    lessons = (payload or {}).get("lessons") or []
    return [lesson for lesson in lessons if isinstance(lesson, dict)]


def superseded_summaries(payload: dict[str, Any] | None) -> set[str]:
    """Summary lines this session's lessons replace. Phase 6 uses these to
    retire the old entries rather than letting near-duplicates accumulate;
    reading them out is cheap here and keeps the contract in one place."""
    return {
        lesson["supersedes"].strip()
        for lesson in lessons_from(payload)
        if isinstance(lesson.get("supersedes"), str) and lesson["supersedes"].strip()
    }


def grader_summary(payload: dict[str, Any] | None) -> str:
    """One line for the Firm Chat. Never an empty string."""
    if not payload:
        return "No report cards this session - the Grader did not return one."
    cards = report_cards(payload)
    lessons = lessons_from(payload)
    graded = ", ".join(f"{agent} {grade}" for agent, grade in sorted(cards.items()))
    return (
        f"{len(lessons)} lesson(s) recorded."
        + (f" Report cards: {graded}." if graded else " No report cards issued.")
    )
