"""What a day of trading actually costs, measured offline.

    python -m tools.estimate_cost
    python -m tools.estimate_cost --sessions-per-month 42

PLAN.md section 3 guesses ~$5-8/month and DECISIONS C6 says a measurement
should replace the guess before the first live session. This is that
measurement, minus the API: it runs a real open session and a real close
session against the fixtures, reads back **the exact prompts the pipeline
sent**, and prices them with the same table `bot/agents/base.py` bills with.

Two things it models that a back-of-envelope does not:

**Caching, per tier.** Caches are scoped per model, so the first Haiku call of
a session writes the shared block at 1.25x and the two after it read it at
0.1x; Sonnet does the same across its own two calls. That write premium is why
caching roughly halves input cost at this call volume rather than delivering
the headline 90% (DECISIONS C6).

**A range, not a number.** Token counts here are character estimates, so every
figure is reported low-to-high rather than as a single confident number the
invoice will then contradict. Run `--live` on `tools/check_cache_discipline.py`
if you want the real tokenizer on the shared block.

Sonnet 5's introductory pricing ends 2026-08-31, so the monthly projection is
printed at both price points.
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bot.agents.base import CACHE_READ_MULTIPLIER, CACHE_WRITE_MULTIPLIER, PRICING_USD_PER_MTOK
from bot.agents.scribe import Scribe
from bot.config import load_config
from bot.main import build_clients
from bot.pipeline import Meeting, gather_session_data
from tools.tokens import estimate_tokens, estimate_tokens_upper

DEFAULT_FIXTURES = Path("tests/fixtures/session_2026-08-13_open")
CLOSED_FIXTURES = Path("tests/fixtures/market_closed")

# 21 trading days, two sessions each.
SESSIONS_PER_MONTH = 42

# Sonnet 5's introductory pricing ends 2026-08-31 (CLAUDE.md's model policy).
POST_INTRO_PRICING = {
    "claude-sonnet-5": {"input": 3.0, "output": 15.0},
    "claude-haiku-4-5": {"input": 1.0, "output": 5.0},
}


def _fixed(moment: datetime):
    return lambda: moment


def _record_session(fixtures_dir: Path, session: str) -> list[dict[str, Any]]:
    """One session against the fixtures; returns the calls it made."""
    config = dataclasses.replace(load_config(), dry_run=True)
    clients = build_clients(config, fixtures_dir)
    clock = _fixed(datetime(2026, 8, 13, 13, 35, tzinfo=timezone.utc))
    data = gather_session_data(clients, config, session, now=clock)
    Meeting(data, clients, config, Scribe(clock=clock), clock=clock, sleep=lambda _s: None).run()
    return clients.llm.calls


def _message_text(call: dict[str, Any]) -> str:
    return "".join(str(m.get("content", "")) for m in call.get("messages") or [])


def _system_text(call: dict[str, Any]) -> str:
    system = call.get("system") or []
    return "".join(str(block.get("text", "")) for block in system)


def price_session(calls: list[dict[str, Any]], pricing: dict[str, dict[str, float]], *, high: bool):
    """Per-call cost for one session, with the shared block cached per tier."""
    estimator = estimate_tokens_upper if high else estimate_tokens
    seen_tiers: set[str] = set()
    rows = []

    for call in calls:
        model = str(call.get("model", ""))
        price = pricing.get(model)
        if price is None:
            continue

        shared = estimator(_system_text(call))
        fresh = estimator(_message_text(call))
        # The fake replays the recorded response, so its length is a real
        # agent's real output rather than a guess. max_tokens is the ceiling,
        # reported separately.
        output = estimator(call.get("_response_text", "")) or int(call.get("max_tokens", 0) * 0.5)

        first_of_tier = model not in seen_tiers
        seen_tiers.add(model)
        cache_write = shared if first_of_tier else 0
        cache_read = 0 if first_of_tier else shared

        usd = (
            fresh * price["input"]
            + cache_write * price["input"] * CACHE_WRITE_MULTIPLIER
            + cache_read * price["input"] * CACHE_READ_MULTIPLIER
            + output * price["output"]
        ) / 1_000_000
        uncached_usd = (
            (fresh + shared) * price["input"] + output * price["output"]
        ) / 1_000_000

        rows.append({
            "agent": call.get("agent", "?"),
            "model": model,
            "shared": shared,
            "fresh": fresh,
            "output": output,
            "cache": "write" if first_of_tier else "read",
            "usd": usd,
            "uncached_usd": uncached_usd,
        })
    return rows


def _attach_response_lengths(calls: list[dict[str, Any]], fixtures_dir: Path) -> None:
    """The canned response each call would have produced, for output sizing."""
    responses = fixtures_dir.parent / "agent_responses"
    for call in calls:
        matches = sorted(responses.glob(f"{call.get('agent', '')}__*.json"))
        call["_response_text"] = matches[0].read_text(encoding="utf-8") if matches else ""


def estimate_cost(fixtures_dir: Path, closed_dir: Path, sessions_per_month: int) -> int:
    """Restores the logging state on the way out: this is called from the test
    suite too, and a global `logging.disable` left on would silence every test
    that ran after it."""
    previously_disabled = logging.root.manager.disable
    logging.disable(logging.WARNING)
    try:
        return _estimate(fixtures_dir, closed_dir, sessions_per_month)
    finally:
        logging.disable(previously_disabled)


def _estimate(fixtures_dir: Path, closed_dir: Path, sessions_per_month: int) -> int:
    sessions = {}
    for label, directory, session in (
        ("OPEN", fixtures_dir, "open"),
        ("CLOSE", closed_dir, "close"),
    ):
        calls = _record_session(directory, session)
        _attach_response_lengths(calls, directory)
        sessions[label] = calls

    totals = {}
    for label, calls in sessions.items():
        print(f"\n=== {label} session - {len(calls)} LLM calls ===")
        print(f"{'agent':<16}{'model':<20}{'shared':>8}{'fresh':>8}{'out':>7}{'cache':>7}{'$ low':>9}{'$ high':>9}")
        low_rows = price_session(calls, PRICING_USD_PER_MTOK, high=False)
        high_rows = price_session(calls, PRICING_USD_PER_MTOK, high=True)
        for low, high in zip(low_rows, high_rows):
            print(
                f"{low['agent']:<16}{low['model']:<20}{low['shared']:>8,}{low['fresh']:>8,}"
                f"{low['output']:>7,}{low['cache']:>7}{low['usd']:>9.4f}{high['usd']:>9.4f}"
            )
        low_total = sum(r["usd"] for r in low_rows)
        high_total = sum(r["usd"] for r in high_rows)
        uncached = sum(r["uncached_usd"] for r in high_rows)
        totals[label] = (low_total, high_total)
        print(f"{'':<44}{'session':>22}{low_total:>9.4f}{high_total:>9.4f}")
        if uncached:
            print(
                f"  caching saves {(1 - high_total / uncached) * 100:.0f}% of this session's "
                f"cost at the high estimate (${uncached:.4f} uncached)."
            )

    day_low = sum(low for low, _ in totals.values())
    day_high = sum(high for _, high in totals.values())
    month_low = day_low * sessions_per_month / 2
    month_high = day_high * sessions_per_month / 2

    print("\n=== projection ===")
    print(f"per trading day (open + close):  ${day_low:.4f} - ${day_high:.4f}")
    print(
        f"per month ({sessions_per_month} sessions):        "
        f"${month_low:.2f} - ${month_high:.2f}   at Sonnet 5 introductory pricing"
    )

    post = {
        label: (
            sum(r["usd"] for r in price_session(calls, POST_INTRO_PRICING, high=False)),
            sum(r["usd"] for r in price_session(calls, POST_INTRO_PRICING, high=True)),
        )
        for label, calls in sessions.items()
    }
    post_month_low = sum(low for low, _ in post.values()) * sessions_per_month / 2
    post_month_high = sum(high for _, high in post.values()) * sessions_per_month / 2
    print(
        f"per month ({sessions_per_month} sessions):        "
        f"${post_month_low:.2f} - ${post_month_high:.2f}   after 2026-08-31 "
        "($3/$15 Sonnet 5)"
    )
    print(
        "\nToken counts are character estimates, low-to-high; the shared block's real count "
        "is available from `python -m tools.check_cache_discipline --live`."
    )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument("--closed-fixtures", type=Path, default=CLOSED_FIXTURES)
    parser.add_argument("--sessions-per-month", type=int, default=SESSIONS_PER_MONTH)
    args = parser.parse_args()
    sys.exit(estimate_cost(args.fixtures, args.closed_fixtures, args.sessions_per_month))


if __name__ == "__main__":
    main()
