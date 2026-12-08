"""Carries v2's memory.json (40 trades, 19 realized exits, 12 strategy notes)
into the new data/ files, without dropping or fabricating anything.

memory.json is READ-ONLY here - it is an irreplaceable track record and is in
.claude/settings.json's deny list for Write/Edit. This script only ever opens
it for reading and only ever writes under data/.

**The counts were 34 / 13 / 12 and are now 40 / 19 / 12.** The first migration
ran during Phase 2 on 2026-08-13, but v2 kept trading until the cutover on
2026-08-19 - so the snapshot was taken while the source was still moving, and
19 v2 trades between 2026-08-07 and 2026-08-19 never reached data/trades.json.
v2's schedule was removed on 2026-08-19, so memory.json is now frozen and these
counts are final. See docs/BUILD_LOG.md's Phase 6 entry.

**This migration merges; it does not overwrite.** The original version replaced
data/trades.json outright, which was correct exactly once - on a repo where v3
had never traded. Run today that would delete every live v3 trade. Rows already
present are kept, migrated rows not already present are added, and the result
is sorted chronologically, so re-running is safe and idempotent.

Mapping:
  - trade_log (34 rows)  -> data/trades.json, reshaped to the trade record
    schemas/dashboard.json's $defs.trade uses (date/session/ticker/action/
    qty/intended_price/fill_price/slippage_pct/thesis/realized_pl_pct).
    v2 never polled for an actual fill separate from its estimate, so
    fill_price and slippage_pct are null - not fabricated - for every
    migrated row (schemas/dashboard.json documents null fill_price as "not
    an error", exactly this case). realized_pl_pct is joined onto the 13
    SELL rows from memory.json's separate realized_pl list, keyed on
    (date, ticker) - every SELL row has an exact match; this is a lookup on
    real recorded data, not an estimate.
  - strategy_notes (12 rows) -> data/lessons.json, {date, summary}. These are
    v2's freeform notes, not real Grader lessons (Phase 4b) - kept as-is
    rather than summarized, so nothing is lost in translation.

    python -m tools.migrate_memory                 # writes data/trades.json, data/lessons.json
    python -m tools.migrate_memory --check          # read-only, asserts exact counts
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

MEMORY_PATH = Path("memory.json")
TRADES_OUT = Path("data/trades.json")
LESSONS_OUT = Path("data/lessons.json")

EXPECTED_TRADE_COUNT = 40
EXPECTED_REALIZED_COUNT = 19
EXPECTED_NOTE_COUNT = 12

# open before close within a day. v2 wrote a full timestamp and v3 writes a
# plain date, so the session name is the only ordering signal both share.
_SESSION_RANK = {"open": 0, "close": 1}


def load_memory(memory_path: Path = MEMORY_PATH) -> dict[str, Any]:
    return json.loads(memory_path.read_text(encoding="utf-8"))


def _date_only(v2_timestamp: str) -> str:
    """v2 stores 'YYYY-MM-DD HH:MM UTC' or plain 'YYYY-MM-DD'; trades.json
    only carries a date (schemas/dashboard.json's trade $def is format:
    date, not date-time)."""
    return v2_timestamp.split(" ")[0]


def migrate_trades(memory: dict[str, Any]) -> list[dict[str, Any]]:
    realized_by_key = {
        (row["date"], row["ticker"]): row["realized_pl_pct"] for row in memory["realized_pl"]
    }

    trades = []
    for row in memory["trade_log"]:
        key = (row["date"], row["ticker"])
        trades.append(
            {
                "date": _date_only(row["date"]),
                "session": row["session"],
                "ticker": row["ticker"],
                "action": row["action"],
                "qty": row["quantity"],
                "intended_price": row["est_price"],
                "fill_price": None,
                "slippage_pct": None,
                "conviction": None,
                "thesis": row["reasoning"],
                "realized_pl_pct": realized_by_key.get(key),
            }
        )
    return trades


def _trade_key(row: dict[str, Any]) -> tuple:
    """What makes two blotter rows the same trade. Deliberately includes qty:
    v2 traded the same ticker twice in one day more than once, and a key of
    (date, ticker, action) alone would silently swallow the second."""
    return (
        str(row.get("date", ""))[:10], str(row.get("session", "")),
        str(row.get("ticker", "")), str(row.get("action", "")), row.get("qty"),
    )


def _chronological(row: dict[str, Any]) -> tuple:
    return (str(row.get("date", ""))[:10], _SESSION_RANK.get(str(row.get("session", "")), 2))


def _lesson_key(row: dict[str, Any]) -> tuple:
    """A lesson is identified by its text, not its date. Several of v2's
    strategy notes share a date, and keying on the date alone would drop all
    but the first."""
    return (str(row.get("date", ""))[:10], str(row.get("summary", "")))


def merge_rows(
    existing: list[dict[str, Any]],
    migrated: list[dict[str, Any]],
    key: Any = _trade_key,
) -> list[dict[str, Any]]:
    """Existing rows win; migrated rows not already present are added.

    Never drops an existing row, whatever its provenance - the v3 blotter is
    the live record and this tool has no business editing it. The sort is
    stable, so rows already in the file keep their relative order and a
    backfilled row lands among its own date rather than at the end.
    """
    seen = {key(row) for row in existing}
    added = [row for row in migrated if key(row) not in seen]
    return sorted(existing + added, key=_chronological)


def load_existing(path: Path) -> list[dict[str, Any]]:
    """Whatever is already in a data/ file, or []. A missing file is the
    first-migration case; a corrupt one must not be silently replaced, so it
    raises rather than being treated as empty."""
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, list) else []


def migrate_lessons(memory: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"date": note["date"], "summary": note["note"]} for note in memory["strategy_notes"]
    ]


def check_counts(memory: dict[str, Any]) -> list[str]:
    problems = []
    if len(memory["trade_log"]) != EXPECTED_TRADE_COUNT:
        problems.append(
            f"trade_log has {len(memory['trade_log'])} rows, expected {EXPECTED_TRADE_COUNT}"
        )
    if len(memory["realized_pl"]) != EXPECTED_REALIZED_COUNT:
        problems.append(
            f"realized_pl has {len(memory['realized_pl'])} rows, expected {EXPECTED_REALIZED_COUNT}"
        )
    if len(memory["strategy_notes"]) != EXPECTED_NOTE_COUNT:
        problems.append(
            f"strategy_notes has {len(memory['strategy_notes'])} rows, expected {EXPECTED_NOTE_COUNT}"
        )
    return problems


def run_check(memory_path: Path = MEMORY_PATH) -> int:
    memory = load_memory(memory_path)
    problems = check_counts(memory)
    if problems:
        for p in problems:
            print(f"[fail] {p}")
        return 1
    print(
        f"[ok] {len(memory['trade_log'])} trades / "
        f"{len(memory['realized_pl'])} realized / "
        f"{len(memory['strategy_notes'])} notes"
    )
    return 0


def run_migrate(
    memory_path: Path = MEMORY_PATH,
    trades_out: Path = TRADES_OUT,
    lessons_out: Path = LESSONS_OUT,
) -> int:
    memory = load_memory(memory_path)
    problems = check_counts(memory)
    if problems:
        for p in problems:
            print(f"[fail] {p}")
        return 1

    existing_trades = load_existing(trades_out)
    existing_lessons = load_existing(lessons_out)

    trades = merge_rows(existing_trades, migrate_trades(memory))
    lessons = merge_rows(existing_lessons, migrate_lessons(memory), key=_lesson_key)

    trades_out.parent.mkdir(parents=True, exist_ok=True)
    trades_out.write_text(json.dumps(trades, indent=2), encoding="utf-8")

    lessons_out.parent.mkdir(parents=True, exist_ok=True)
    lessons_out.write_text(json.dumps(lessons, indent=2), encoding="utf-8")

    matched_realized = sum(1 for t in trades if t.get("realized_pl_pct") is not None)
    print(
        f"[ok] wrote {len(trades)} trades to {trades_out} "
        f"({len(trades) - len(existing_trades)} added, {matched_realized} with realized P/L)"
    )
    print(
        f"[ok] wrote {len(lessons)} lessons to {lessons_out} "
        f"({len(lessons) - len(existing_lessons)} added)"
    )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Read-only: assert memory.json's exact counts and exit."
    )
    args = parser.parse_args()
    sys.exit(run_check() if args.check else run_migrate())


if __name__ == "__main__":
    main()
