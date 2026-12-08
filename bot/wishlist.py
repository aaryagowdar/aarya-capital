"""The firm's wishlist: tools, data and rule changes it asks the owner for
(Phase 12, spec section 10).

The firm cannot change its own code - merging is deploying and the push is a
human gate - but it can ask, with evidence. The owner decides:

    deploy/request.sh R4 accept|decline "note"

Declined requests and their reasons go back to the Reviewer, which must not
re-file one without new evidence.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date as _date, timedelta
from pathlib import Path
from typing import Any, Sequence

from bot.strategy_files import load_json, save_json

logger = logging.getLogger(__name__)

FILE = "requests.json"
EMPTY: dict[str, Any] = {"requests": []}
KINDS = ("data_feed", "tool", "agent", "rule_change", "other")
MAX_PER_WEEK = 3
STALE_DAYS = 56
TEXT_CHARS = 800


def load(data_dir: Path) -> dict[str, Any]:
    return load_json(data_dir, FILE, EMPTY)


def save(data_dir: Path, store: dict[str, Any]) -> None:
    save_json(data_dir, FILE, store)


def file_requests(store: dict[str, Any], new: list[dict[str, Any]], *, date: str) -> tuple[dict[str, Any], list[str]]:
    requests = [dict(r) for r in store.get("requests") or []]
    open_titles = {str(r.get("title", "")).strip().lower() for r in requests if r.get("status") == "proposed"}
    n = max([int(str(r.get("id", "R0"))[1:]) for r in requests if str(r.get("id", ""))[1:].isdigit()], default=0) + 1
    notes: list[str] = []
    filed = 0
    for raw in new or []:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()[:160]
        if not title:
            continue
        if title.lower() in open_titles:
            notes.append(f"'{title}' is already on the list; not filed twice")
            continue
        if filed >= MAX_PER_WEEK:
            notes.append(f"'{title}' not filed: at most {MAX_PER_WEEK} requests a week")
            continue
        kind = str(raw.get("kind") or "other")
        requests.append({
            "id": f"R{n}", "filed": date, "kind": kind if kind in KINDS else "other", "title": title,
            "problem": str(raw.get("problem") or "")[:TEXT_CHARS],
            "proposal": str(raw.get("proposal") or "")[:TEXT_CHARS],
            "expected_benefit": str(raw.get("expected_benefit") or "")[:TEXT_CHARS],
            "status": "proposed", "owner_note": "",
        })
        open_titles.add(title.lower())
        notes.append(f"R{n} filed: {title}")
        n += 1
        filed += 1
    return {**store, "requests": requests}, notes


def decide(store: dict[str, Any], rid: str, decision: str, note: str, *, date: str) -> dict[str, Any]:
    status = {"accept": "accepted", "decline": "declined", "built": "built"}[decision]
    requests = [dict(r) for r in store.get("requests") or []]
    for r in requests:
        if r.get("id") == rid:
            r["status"], r["owner_note"], r["decided"] = status, note, date
            return {**store, "requests": requests}
    raise KeyError(rid)


def stale(store: dict[str, Any], date: str) -> list[dict[str, Any]]:
    cutoff = (_date.fromisoformat(date[:10]) - timedelta(days=STALE_DAYS)).isoformat()
    return [r for r in store.get("requests") or [] if r.get("status") == "proposed" and str(r.get("filed")) < cutoff]


def declined(store: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in store.get("requests") or [] if r.get("status") == "declined"]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Accept or decline one of the firm's requests")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--id", required=True)
    parser.add_argument("--decision", choices=("accept", "decline", "built"), required=True)
    parser.add_argument("--note", default="")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    from datetime import datetime, timezone

    try:
        store = decide(load(args.data_dir), args.id, args.decision, args.note,
                       date=datetime.now(timezone.utc).date().isoformat())
    except KeyError:
        logger.error("no request %s on the list", args.id)
        return 1
    save(args.data_dir, store)
    logger.info("%s marked %s", args.id, args.decision)
    return 0


if __name__ == "__main__":
    sys.exit(main())
