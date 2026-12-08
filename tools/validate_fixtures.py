"""Validates the recorded and derived fixtures under tests/fixtures/.

Three checks, because fixtures rot in three different ways:
  1. Every scenario directory has the files its consumers expect.
  2. Every .json parses, and every .xml parses as a feed (bozo == 0).
  3. Every agent_responses/*.json conforms to its schemas/*.json contract -
     these are hand-authored against our own contracts, so this is the only
     thing standing between a typo and a downstream test asserting fiction.

    python -m tools.validate_fixtures tests/fixtures/
"""

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from jsonschema import Draft202012Validator

# The eight Google News search terms v2 uses, as filename slugs.
RSS_SLUGS = [
    "stock_market_today", "federal_reserve_interest_rates", "earnings_report",
    "fda_approval", "sec_investigation", "merger_acquisition",
    "semiconductor_ai_chips", "oil_prices_energy",
]

# Files every scenario directory must carry, whatever its clock state.
COMMON_FILES = [
    "account.json", "positions.json", "bars_spy_120d.json", "bars_holdings.json",
    "latest_trades.json", "alpaca_news.json", "quiver_congress.json",
    "quiver_insiders.json", "yfinance_fundamentals.json", "portfolio_history.json",
] + [f"google_rss_{slug}.xml" for slug in RSS_SLUGS]

# A recorded session carries both clock states plus the two order shapes; the
# derived degenerate scenarios each carry a single clock.json matching their
# own premise. See docs/BUILD_LOG.md on same-shape state derivation.
RECORDED_SESSION_EXTRA = [
    "clock_open.json", "clock_closed.json", "order_pending.json", "order_filled.json",
]
DEGENERATE_EXTRA = ["clock.json"]

DEGENERATE_DIRS = ["empty_portfolio", "all_feeds_dead", "market_closed"]

# agent_responses/<agent>__<model>.json -> the contract it must satisfy.
AGENT_SCHEMAS = {
    "researcher": "researcher.json",
    "cio_proposals": "cio_proposals.json",
    "cio_orders": "cio_orders.json",
    "challenger": "challenger.json",
    "risk": "risk.json",
    "grader": "grader.json",
    "ticker_analyst": "ticker_brief.json",
}


class Report:
    def __init__(self) -> None:
        self.failures = 0
        self.checks = 0

    def ok(self, message: str) -> None:
        self.checks += 1
        print(f"[ok] {message}")

    def fail(self, message: str) -> None:
        self.checks += 1
        self.failures += 1
        print(f"[fail] {message}")


def _check_parses(path: Path, report: Report, label: str) -> None:
    if path.suffix == ".json":
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            report.fail(f"{label}: does not parse as JSON - {e}")
            return
    elif path.suffix == ".xml":
        # ElementTree rather than feedparser: both reject malformed XML, but
        # ElementTree is ~3x faster over these ~130KB feeds and this runs on
        # every gate. The root-tag check below is the part feedparser does NOT
        # give us - it reports bozo=False for a saved HTTP error page, which is
        # the realistic way an RSS fixture goes bad.
        try:
            root = ElementTree.fromstring(path.read_text(encoding="utf-8"))
        except UnicodeDecodeError as e:
            report.fail(f"{label}: not readable as UTF-8 - {e}")
            return
        except ElementTree.ParseError as e:
            report.fail(f"{label}: not well-formed XML - {e}")
            return
        if root.tag not in ("rss", "{http://www.w3.org/2005/Atom}feed"):
            report.fail(
                f"{label}: root element is <{root.tag}>, not <rss> - this is "
                "what a saved error page looks like, not a feed"
            )
            return
    report.ok(label)


def _validate_scenario(scenario_dir: Path, required: list[str], report: Report) -> None:
    print(f"\n-- {scenario_dir.name}")
    for filename in required:
        path = scenario_dir / filename
        if not path.exists():
            report.fail(f"{scenario_dir.name}/{filename}: missing")
            continue
        _check_parses(path, report, f"{scenario_dir.name}/{filename}")


def _validate_agent_responses(responses_dir: Path, schema_dir: Path, report: Report) -> None:
    print("\n-- agent_responses")
    if not responses_dir.is_dir():
        report.fail("agent_responses/: missing")
        return

    seen_agents = set()
    for path in sorted(responses_dir.glob("*.json")):
        match = re.fullmatch(r"(?P<agent>.+?)__(?P<model>.+)", path.stem)
        if not match:
            report.fail(f"agent_responses/{path.name}: expected <agent>__<model>.json")
            continue

        agent = match.group("agent")
        if agent not in AGENT_SCHEMAS:
            report.fail(
                f"agent_responses/{path.name}: unknown agent '{agent}' "
                f"(expected one of {sorted(AGENT_SCHEMAS)})"
            )
            continue

        try:
            instance = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            report.fail(f"agent_responses/{path.name}: does not parse as JSON - {e}")
            continue

        schema_path = schema_dir / AGENT_SCHEMAS[agent]
        try:
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
        except OSError as e:
            report.fail(f"agent_responses/{path.name}: cannot read {schema_path} - {e}")
            continue

        errors = sorted(
            Draft202012Validator(schema).iter_errors(instance),
            key=lambda e: list(e.path),
        )
        if errors:
            for error in errors:
                location = "/".join(str(p) for p in error.path) or "(root)"
                report.fail(
                    f"agent_responses/{path.name}: violates {schema_path.name} "
                    f"at {location} - {error.message}"
                )
            continue

        seen_agents.add(agent)
        report.ok(f"agent_responses/{path.name} conforms to {schema_path.name}")

    for missing in sorted(set(AGENT_SCHEMAS) - seen_agents):
        report.fail(f"agent_responses/: no valid canned response for '{missing}'")


def validate_fixtures(fixtures_dir: Path, schema_dir: Path) -> int:
    report = Report()

    recorded = sorted(fixtures_dir.glob("session_*_open"))
    if not recorded:
        report.fail(
            f"{fixtures_dir}/: no session_<date>_open directory. "
            "Run `python -m tools.record_fixtures` during market hours."
        )
    for scenario_dir in recorded:
        _validate_scenario(scenario_dir, COMMON_FILES + RECORDED_SESSION_EXTRA, report)

    for name in DEGENERATE_DIRS:
        scenario_dir = fixtures_dir / name
        if not scenario_dir.is_dir():
            report.fail(f"{name}/: missing")
            continue
        _validate_scenario(scenario_dir, COMMON_FILES + DEGENERATE_EXTRA, report)

    _validate_agent_responses(fixtures_dir / "agent_responses", schema_dir, report)

    print(f"\n{report.checks - report.failures}/{report.checks} checks passed.")
    return 1 if report.failures else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures_dir", nargs="?", type=Path, default=Path("tests/fixtures"))
    parser.add_argument("--schema-dir", type=Path, default=Path("schemas"))
    args = parser.parse_args()
    sys.exit(validate_fixtures(args.fixtures_dir, args.schema_dir))


if __name__ == "__main__":
    main()
