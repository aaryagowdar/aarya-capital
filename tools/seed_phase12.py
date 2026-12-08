"""Phase 12 merge-day setup: the owner's starting split and today's tags.

    python -m tools.seed_phase12 --data-dir data

- Writes data/strategy/allocation_seed.json (40/20/15/15/10 with bands) if absent.
- Tags every open thesis that has no sleeve yet (SPY/MSFT core-years, JNJ
  dividend-years, GILD tactical-months, everything else tactical-weeks) with
  review dates counted from today, so nothing is instantly overdue.
- Opens journal entry H1 for the starting split itself, checked in 28 days.

Idempotent: a second run changes nothing and reports nothing. Never touches a
thesis that already carries a sleeve.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date as _date, datetime, timezone
from pathlib import Path
from typing import Sequence

from bot import journal
from bot.allocation import SEED, SLEEVES, review_by
from bot.strategy_files import save_json
from bot.theses import load_theses, write_theses

logger = logging.getLogger(__name__)

TAGS = {"SPY": ("core", "years"), "MSFT": ("core", "years"), "JNJ": ("dividend", "years"),
        "GILD": ("tactical", "months"), "XLE": ("tactical", "weeks")}
H1_CHANGE = "Starting split 40/20/15/15/10 set by the owner"


def seed(data_dir: Path, *, date: str) -> list[str]:
    data_dir = Path(data_dir)
    notes: list[str] = []

    seed_path = data_dir / "strategy" / "allocation_seed.json"
    if not seed_path.exists():
        save_json(data_dir, "allocation_seed.json", {s: dict(SEED[s]) for s in SLEEVES})
        notes.append("wrote the owner's starting split")

    theses_path = data_dir / "theses.json"
    theses = load_theses(theses_path)
    changed = False
    for t in theses.get("open") or []:
        if t.get("sleeve"):
            continue
        sleeve, horizon = TAGS.get(str(t.get("ticker", "")).upper(), ("tactical", "weeks"))
        t.update({"sleeve": sleeve, "horizon": horizon, "review_by": review_by(date, horizon)})
        notes.append(f"tagged {t.get('ticker')} {sleeve}/{horizon}")
        changed = True
    if changed:
        day = _date.fromisoformat(date)
        write_theses(theses_path, theses, now=lambda: datetime(day.year, day.month, day.day, tzinfo=timezone.utc))

    j = journal.load(data_dir)
    if not any(e.get("change") == H1_CHANGE for e in j.get("entries") or []):
        j = journal.open_entries([{
            "change": H1_CHANGE, "reason": "The owner's starting guess, to be tested and changed on evidence.",
            "hypothesis": "A diversified split keeps pace with or beats SPY without a deep drawdown.",
            "metric": "book_excess_vs_spy", "check_days": 28, "strategy_switch": False,
        }], date=date, journal=j)
        journal.save(data_dir, j)
        notes.append("opened journal entry for the starting split")
    return notes


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 12 setup: starting split and position tags")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    notes = seed(args.data_dir, date=datetime.now(timezone.utc).date().isoformat())
    for n in notes or ["nothing to do - already seeded"]:
        logger.info("[seed] %s", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
