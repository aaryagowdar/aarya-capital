"""The offline half of the C1 gate: is prompt caching actually going to work?

    python -m tools.check_cache_discipline
    python -m tools.check_cache_discipline --live      # adds the real token count

Prompt caching fails **silently**. Below the model's minimum cacheable prefix
there is no error and no warning, just `cache_creation_input_tokens: 0` and a
bill that is quietly ~2x what was budgeted (docs/LESSONS.md). The same is true
of a prefix that changes between calls: every call writes a new cache, every
call pays the 1.25x write premium, and nothing anywhere says so. Both failures
are invisible in the logs and visible only on the invoice, which is why they
are a gate command rather than a comment.

Five checks, each of them a way the design has actually been broken:

1. **Every call in a real session sends a byte-identical system block.** Run
   with the fake client, then compare `system[0]["text"]` across every call
   the open session made (five: Researcher, CIO proposals, Challenger, Risk,
   CIO orders).
   This is the one that matters: it is checked against what the pipeline
   really sent, not against what the builder returns in isolation.
2. **The breakpoint is on that block**, as `cache_control: ephemeral`.
3. **Agent-specific material is in `messages`, never in `system`** - append
   after the breakpoint or the prefix changes and nothing is reusable.
4. **The block is stable across clocks.** Built twice, seven minutes apart:
   any `datetime.now()`, per-call id or unsorted `json.dumps` that crept in
   shows up here as a diff.
5. **The block clears 4096 tokens**, the Haiku floor - three of the five LLM
   agents are Haiku, so a short block means the caching design buys nothing on
   the majority of calls. **If it measures short, pad it with the strategy
   charter rather than shrinking the block.**

The empirical half - `usage.cache_read_input_tokens > 0` on a real call - can
only run against the API and belongs to Phase 5 (`tools/live_smoke.py`).
"""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import logging
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bot.agents.scribe import Scribe
from bot.config import load_config
from bot.main import build_clients
from bot.pipeline import Meeting, gather_session_data
from tools.tokens import count_tokens_live, estimate_tokens

# DECISIONS C1: 4096 on claude-haiku-4-5, 1024 on claude-sonnet-5. The gate is
# the higher of the two - the block is shared, so the strictest floor governs.
HAIKU_MIN_CACHEABLE_TOKENS = 4096

DEFAULT_FIXTURES = Path("tests/fixtures/session_2026-08-13_open")

# Signatures of per-call variation. Deliberately narrow: the block legitimately
# carries dates and HH:MM news stamps, which are session data and identical
# across calls. What must never appear is a *seconds-precision* time or a
# generated id - neither exists in any feed this bot reads, so either one is
# proof that something is being computed per call.
FORBIDDEN_PATTERNS = (
    (r"\d{2}:\d{2}:\d{2}", "a seconds-precision timestamp (datetime.now() leaking in?)"),
    (r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "a UUID"),
    (r"0x[0-9a-f]{8,}", "a memory address (an object repr instead of its data?)"),
)


class Report:
    def __init__(self) -> None:
        self.checks = 0
        self.failures = 0

    def ok(self, message: str) -> None:
        self.checks += 1
        print(f"[ok] {message}")

    def fail(self, message: str) -> None:
        self.checks += 1
        self.failures += 1
        print(f"[fail] {message}")


def _fixed_clock(moment: datetime):
    return lambda: moment


def _run_fake_session(fixtures_dir: Path, moment: datetime):
    """One full open session against the fixtures, returning the LLM client so
    its recorded calls can be inspected."""
    config = dataclasses.replace(load_config(), dry_run=True)
    clients = build_clients(config, fixtures_dir)
    clock = _fixed_clock(moment)
    data = gather_session_data(clients, config, "open", now=clock)
    Meeting(data, clients, config, Scribe(clock=clock), clock=clock, sleep=lambda _s: None).run()
    return clients.llm, data


def check_cache_discipline(fixtures_dir: Path, *, live: bool = False) -> int:
    """Runs every check and returns a process exit code.

    The fail-soft `[warn]` lines the pipeline emits are noise here, so they are
    silenced - and **restored afterwards**, because this function is also
    called from the test suite and a global `logging.disable` left switched on
    would suppress warnings for every test that ran after it.
    """
    previously_disabled = logging.root.manager.disable
    logging.disable(logging.WARNING)
    try:
        return _run_checks(fixtures_dir, live=live)
    finally:
        logging.disable(previously_disabled)


def _run_checks(fixtures_dir: Path, *, live: bool = False) -> int:
    report = Report()

    moment = datetime(2026, 8, 13, 13, 35, tzinfo=timezone.utc)
    llm, data = _run_fake_session(fixtures_dir, moment)
    calls = llm.calls

    if not calls:
        report.fail("the session made no LLM calls at all; nothing to check")
        return _finish(report)

    # -- 1/2/3: what the session actually sent --------------------------
    prefixes = []
    for index, call in enumerate(calls):
        system = call.get("system")
        agent = call.get("agent", "?")
        if not isinstance(system, list) or not system:
            report.fail(f"call {index} ({agent}) sent no system block")
            continue
        block = system[0]
        prefixes.append((agent, block.get("text", "")))
        if block.get("cache_control") != {"type": "ephemeral"}:
            report.fail(f"call {index} ({agent}) has no ephemeral cache_control on the shared block")
        if len(system) > 1:
            report.fail(
                f"call {index} ({agent}) sends {len(system)} system blocks; agent material "
                "belongs in messages, after the breakpoint"
            )

    if len(prefixes) == len(calls):
        report.ok(f"all {len(calls)} calls carry a cached system prefix with an ephemeral breakpoint")

    baseline_agent, baseline = prefixes[0]
    drifted = [agent for agent, text in prefixes if text != baseline]
    if drifted:
        _, other = next(pair for pair in prefixes if pair[1] != baseline)
        diff = "\n".join(
            list(difflib.unified_diff(baseline.splitlines(), other.splitlines(), lineterm=""))[:12]
        )
        report.fail(
            f"the shared block is not byte-identical across calls; {sorted(set(drifted))} differ "
            f"from {baseline_agent}. First lines of the diff:\n{diff}"
        )
    else:
        report.ok(f"the shared block is byte-identical across all {len(calls)} calls of the session")

    leaked = [
        agent for agent, text in prefixes
        if "=== THE TRADES ON THE TABLE ===" in text or "You are the" in text
    ]
    if leaked:
        report.fail(f"agent-specific prompt text appears inside the cached prefix for {leaked}")
    else:
        report.ok("no agent-specific prompt text appears above the breakpoint")

    # -- 4: stable across clocks ----------------------------------------
    later = moment + timedelta(minutes=7)
    _, data_later = _run_fake_session(fixtures_dir, later)
    if data_later.shared_block != data.shared_block:
        diff = "\n".join(
            list(difflib.unified_diff(
                data.shared_block.splitlines(), data_later.shared_block.splitlines(), lineterm=""
            ))[:12]
        )
        report.fail(
            "the shared block changes when only the clock moves - something in it is computed "
            f"per call:\n{diff}"
        )
    else:
        report.ok("the shared block is unchanged when the clock moves seven minutes")

    for pattern, description in FORBIDDEN_PATTERNS:
        found = re.search(pattern, data.shared_block, flags=re.IGNORECASE)
        if found:
            report.fail(f"the shared block contains {description}: {found.group(0)!r}")
    if not any(re.search(p, data.shared_block, re.IGNORECASE) for p, _ in FORBIDDEN_PATTERNS):
        report.ok("the shared block contains no per-call timestamps, ids or object reprs")

    # -- 5: the floor, in every state the firm can be in -----------------
    #
    # Checked against every scenario rather than only the recorded session,
    # because the block's size depends on things that vary: a firm with no
    # trades yet has no memory section, and a session where the feeds are down
    # has no news. Measured on the recorded session alone, this gate passes on
    # a block that would drop under the floor on the firm's first ever run.
    for scenario in _scenarios(fixtures_dir):
        block = _block_for(scenario, moment)
        measured, source = _measure(block, live=live, report=report)
        if measured < HAIKU_MIN_CACHEABLE_TOKENS:
            report.fail(
                f"[{scenario.name}] the shared block measures ~{measured:,} tokens ({source}), "
                f"below the {HAIKU_MIN_CACHEABLE_TOKENS:,}-token claude-haiku-4-5 floor. "
                "Caching will be a silent no-op on three of the five agents. PAD the block "
                "with standing material - the charter and the handbook - and do not shrink "
                "the session data to make room."
            )
        else:
            report.ok(
                f"[{scenario.name}] ~{measured:,} tokens ({source}), clearing the "
                f"{HAIKU_MIN_CACHEABLE_TOKENS:,}-token Haiku floor"
            )

    return _finish(report)


def _scenarios(fixtures_dir: Path) -> list[Path]:
    """Every recorded scenario, so the floor is checked in the firm's worst
    state as well as its usual one."""
    root = fixtures_dir.parent
    others = sorted(
        d for d in root.iterdir()
        if d.is_dir() and d != fixtures_dir and (d / "account.json").exists()
    )
    return [fixtures_dir] + others


def _block_for(fixtures_dir: Path, moment: datetime) -> str:
    """The shared block for one scenario, with **no memory files at all** -
    the state of this repo on its first run, and the smallest the block can
    legitimately be."""
    config = dataclasses.replace(load_config(), dry_run=True)
    clients = build_clients(config, fixtures_dir)
    with tempfile.TemporaryDirectory() as empty:
        data = gather_session_data(
            clients, config, "open", now=_fixed_clock(moment), data_dir=Path(empty)
        )
    return data.shared_block


def _measure(block: str, *, live: bool, report: Report) -> tuple[int, str]:
    if not live:
        return estimate_tokens(block), f"conservative offline estimate, {len(block):,} chars"
    try:
        from anthropic import Anthropic

        counted = count_tokens_live(
            Anthropic(api_key=load_config().anthropic_api_key), "claude-haiku-4-5", block, ".",
        )
        return counted, "messages.count_tokens"
    except Exception as exc:
        report.fail(f"--live token count failed: {exc}")
        return estimate_tokens(block), "fell back to the offline estimate"


def _finish(report: Report) -> int:
    print(f"\n{report.checks - report.failures}/{report.checks} checks passed.")
    return 1 if report.failures else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument(
        "--live", action="store_true",
        help="Replace the offline estimate with messages.count_tokens (needs ANTHROPIC_API_KEY).",
    )
    args = parser.parse_args()
    sys.exit(check_cache_discipline(args.fixtures, live=args.live))


if __name__ == "__main__":
    main()
