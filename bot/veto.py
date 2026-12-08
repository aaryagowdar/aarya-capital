"""The owner's veto over the Weekly Reviewer's playbook (DECISIONS C11).

    deploy/veto_playbook.sh "too concentrated in energy"     # the usual way
    python -m bot.veto --reason "..." [--data-dir data]       # what it runs

The Reviewer rewrites the strategy with no approval step, by the owner's
choice - but the owner keeps a veto. Vetoing the live playbook:

  1. restores the previous accepted playbook (or, if there was none, removes
     it, so the firm runs on the charter alone),
  2. records the veto and its reason in data/strategy/vetoes.json, and
  3. puts the veto in front of next week's Reviewer, who is told not to
     re-adopt a vetoed change without answering the reason.

It takes effect at the next session: the playbook is read at gather time.
This module only writes data/; the shell wrapper commits it so the next
scheduled session (which refuses a dirty tree) runs and pushes it.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from bot.playbook import HISTORY_DIR, PLAYBOOK_FILE, load_playbook, strategy_dir

logger = logging.getLogger(__name__)

VETOES_FILE = "vetoes.json"


def load_vetoes(data_dir: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads((strategy_dir(data_dir) / VETOES_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def _previous_accepted(data_dir: Path, below_version: int) -> dict[str, Any] | None:
    """The newest accepted playbook in history older than `below_version`
    that was not itself vetoed."""
    # A restored copy carries the version it restored; vetoing the copy vetoes
    # that content too, so the veto walks further back rather than restoring it.
    vetoed = {v.get("version") for v in load_vetoes(data_dir)} | {
        v.get("restored_from") for v in load_vetoes(data_dir) if v.get("restored_from")
    }
    best: dict[str, Any] | None = None
    for path in sorted((strategy_dir(data_dir) / HISTORY_DIR).glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        pb = record.get("playbook") if record.get("accepted") else None
        if not pb or not isinstance(pb.get("version"), int):
            continue
        if pb["version"] < below_version and pb["version"] not in vetoed:
            if best is None or pb["version"] > best["version"]:
                best = pb
    return best


def _restore_memory(data_dir: Path, version: int) -> bool:
    """Puts journal.json, beliefs.json and requests.json back as they were
    before the vetoed review wrote them. False when there is no backup (a
    playbook from before Phase 12, or one restored by an earlier veto)."""
    from bot import beliefs, journal, wishlist

    path = strategy_dir(data_dir) / HISTORY_DIR / f"memory-before-v{version}.json"
    try:
        backup = json.loads(path.read_text(encoding="utf-8"))
        journal.save(data_dir, backup["journal"])
        beliefs.save(data_dir, backup["beliefs"])
        wishlist.save(data_dir, backup["requests"])
        return True
    except Exception as exc:  # noqa: BLE001
        logger.info("no long-term memory to roll back for v%s: %s", version, exc)
        return False


def veto(data_dir: Path, reason: str, *, now: datetime) -> dict[str, Any]:
    """Vetoes the live playbook. Returns what happened; raises nothing."""
    current = load_playbook(data_dir)
    if current is None:
        return {"status": "nothing_to_veto"}
    version = int(current["version"])
    stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    vetoes = load_vetoes(data_dir) + [{
        "version": version, "restored_from": current.get("restored_from"),
        "vetoed_at": stamp, "reason": reason.strip(),
        "vetoed_thesis": current.get("thesis"), "vetoed_changes": current.get("changes"),
    }]
    sdir = strategy_dir(data_dir)
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / VETOES_FILE).write_text(json.dumps(vetoes, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    previous = _previous_accepted(data_dir, version)
    live = sdir / PLAYBOOK_FILE
    if previous is not None:
        # Restored under a NEW version number so the history stays a straight
        # line and nothing ever reuses the vetoed number.
        restored = {**previous, "version": version + 1, "written_at": stamp,
                    "restored_from": previous["version"],
                    "author": f"owner veto of v{version} (restores v{previous['version']})"}
        live.write_text(json.dumps(restored, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        result = {"status": "restored", "vetoed": version, "restored": previous["version"],
                  "now_live": version + 1}
    else:
        live.unlink(missing_ok=True)
        result = {"status": "charter_only", "vetoed": version}
    # Phase 12: the vetoed review's journal, beliefs and requests go too.
    result["memory_restored"] = _restore_memory(data_dir, version)
    record = {"written_at": stamp, "author": "owner", "accepted": False, "veto": True,
              "reason": reason.strip(), "result": result}
    hist = sdir / HISTORY_DIR
    hist.mkdir(parents=True, exist_ok=True)
    (hist / f"{now.strftime('%Y-%m-%d')}-veto-v{version}.json").write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Veto the Weekly Reviewer's live playbook")
    parser.add_argument("--reason", required=True, help="why - next week's Reviewer reads this")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    result = veto(args.data_dir, args.reason, now=datetime.now(timezone.utc))
    print(json.dumps(result))
    return 0 if result["status"] != "nothing_to_veto" else 1


if __name__ == "__main__":
    sys.exit(main())
