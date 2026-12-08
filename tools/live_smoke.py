"""The only file in this repo that makes a paid API call.

    python -m tools.live_smoke --agent researcher --confirm
    python -m tools.live_smoke --agent risk --confirm --repeat 2

CLAUDE.md: *all* prompt iteration goes through `tests/fakes/FakeAnthropicClient`.
Development is where cost overruns happen, not production - a loop of "tweak
the prompt, run it, look" against the real API is how a $2/month system becomes
a $40 one. So this tool exists to be run deliberately, a handful of times, and
`--confirm` is required precisely so it cannot be reached by habit.

What it is for:

- **Proving a prompt survives contact with the real model.** The fakes replay
  a canned response; they cannot tell you the model refuses your prompt, or
  truncates at your `max_tokens`, or returns something the schema rejects.
- **The empirical half of the C1 cache gate.** `--repeat 2` sends the same
  shared block twice and prints `cache_read_input_tokens` for each call. The
  second one being zero means caching is silently not happening - which is the
  one failure mode that has no error and no log line (DECISIONS C1). The
  offline half is `tools/check_cache_discipline.py`; this is the half that
  Phase 5 has to see before the first live session.

**It constructs no trading client at all.** Not a paper one, not any. There is
no code path from this file to an order.

The session context comes from the recorded fixtures, so the numbers the model
reasons over are real but the market data costs nothing and nothing is fetched
from Alpaca beyond what is already on disk.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bot.agents.challenger import Challenger
from bot.agents.cio import CIO
from bot.agents.grader import Grader
from bot.agents.researcher import Researcher
from bot.agents.risk import Risk, compute_risk_inputs
from bot.clients import get_llm_client
from bot.config import load_config
from bot.main import build_clients
from bot.pipeline import gather_session_data

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DEFAULT_FIXTURES = Path("tests/fixtures/session_2026-08-13_open")
AGENTS = ("researcher", "cio_proposals", "cio_orders", "challenger", "risk", "grader")


def _canned(fixtures_dir: Path, agent: str) -> dict[str, Any] | None:
    """A recorded response for the agents that need an upstream one as input.

    The Challenger needs proposals to challenge and the CIO's orders call needs
    rebuttals and verdicts to answer. Feeding those from the fixtures keeps
    this tool to *one* live call, which is the entire point of it.
    """
    matches = sorted((fixtures_dir.parent / "agent_responses").glob(f"{agent}__*.json"))
    return json.loads(matches[0].read_text(encoding="utf-8")) if matches else None


def run_smoke(agent_name: str, fixtures_dir: Path, repeat: int) -> int:
    config = load_config()
    if not config.anthropic_api_key:
        print("[fail] ANTHROPIC_API_KEY is not set; nothing to call.")
        return 1

    fixture_config = dataclasses.replace(config, dry_run=True)
    clients = build_clients(fixture_config, fixtures_dir)
    session = "close" if agent_name == "grader" else "open"
    data = gather_session_data(
        clients, fixture_config, session,
        now=lambda: datetime(2026, 8, 13, 13, 35, tzinfo=timezone.utc),
    )

    live = get_llm_client(config)
    block = data.shared_block
    print(
        f"[live] agent={agent_name} shared block={len(block):,} chars "
        f"from {fixtures_dir}. No trading client is constructed by this tool."
    )

    for attempt in range(1, repeat + 1):
        result = _call(agent_name, live, block, data, fixtures_dir)
        usage = result.usage
        print(
            f"\n--- call {attempt}/{repeat}: {result.agent} on {result.model} ---\n"
            f"stop_reason           {result.stop_reason}\n"
            f"input_tokens          {usage.input_tokens:,}\n"
            f"output_tokens         {usage.output_tokens:,}\n"
            f"cache_creation_tokens {usage.cache_creation_input_tokens:,}\n"
            f"cache_read_tokens     {usage.cache_read_input_tokens:,}\n"
            f"usd                   ${usage.usd:.4f}"
        )
        if result.failed:
            print(f"[fail] the agent failed: {result.error}")
            return 1
        print(json.dumps(result.payload, indent=2)[:2000])

        # Checked on every call after the first, not only the second: with
        # --repeat 4 a cache that worked once and then stopped is exactly the
        # thing worth catching.
        if attempt >= 2 and usage.cache_read_input_tokens == 0:
            print(
                "\n[fail] the second call read nothing from cache. The shared block is "
                "either below this model's minimum cacheable prefix or is not "
                "byte-identical between calls - and neither failure produces an error "
                "(DECISIONS C1). Run `python -m tools.check_cache_discipline --live`."
            )
            return 1

    if repeat >= 2:
        print("\n[ok] the second call read the shared block from cache.")
    return 0


def _call(agent_name: str, live: Any, block: str, data: Any, fixtures_dir: Path) -> Any:
    proposals = _canned(fixtures_dir, "cio_proposals")

    if agent_name == "researcher":
        return Researcher(live).brief(block)
    if agent_name == "cio_proposals":
        return CIO(live).propose(
            block, session="open", briefing=_canned(fixtures_dir, "researcher")
        )
    if agent_name == "cio_orders":
        return CIO(live).finalize(
            block,
            proposals=proposals,
            rebuttals=_canned(fixtures_dir, "challenger"),
            verdicts=_canned(fixtures_dir, "risk"),
        )
    if agent_name == "challenger":
        return Challenger(live).challenge(block, proposals=proposals)
    if agent_name == "risk":
        return Risk(live).assess(
            block,
            proposals=proposals,
            risk_inputs=compute_risk_inputs(
                data.tables, proposals=proposals, equity_series=data.equity_series
            ),
        )
    if agent_name == "grader":
        return Grader(live).grade(
            block,
            transcripts=data.prior_transcripts,
            trades=data.prior_trades[-12:],
            prior_lessons=data.prior_lessons,
        )
    raise ValueError(f"unknown agent {agent_name!r}; expected one of {AGENTS}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=AGENTS, required=True)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument(
        "--repeat", type=int, default=1,
        help="Send the same call N times. Use 2 to observe cache_read_input_tokens.",
    )
    parser.add_argument(
        "--confirm", action="store_true",
        help="Required. This tool spends real money; every other path in this repo does not.",
    )
    args = parser.parse_args()

    if not args.confirm:
        print(
            "[refused] tools/live_smoke.py makes a real, billed API call. Re-run with "
            "--confirm if that is what you meant. For prompt iteration use "
            "tests/fakes/FakeAnthropicClient, which is free."
        )
        sys.exit(2)

    sys.exit(run_smoke(args.agent, args.fixtures, max(1, args.repeat)))


if __name__ == "__main__":
    main()
