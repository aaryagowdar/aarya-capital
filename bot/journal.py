"""The strategy journal: every strategy change is a hypothesis with a date to
check it, and a later review grades it (Phase 12, spec section 4).

This is how the firm learns from its *strategy* decisions, not just its
trades. Python opens entries, measures what it can, and enforces the dates;
the Weekly Reviewer writes the verdicts.
"""

from __future__ import annotations

import logging
from datetime import date as _date, timedelta
from pathlib import Path
from typing import Any

from bot.strategy_files import load_json, save_json

logger = logging.getLogger(__name__)

FILE = "journal.json"
EMPTY: dict[str, Any] = {"entries": []}
METRICS = ("sleeve_excess_vs_spy", "book_excess_vs_spy", "max_drawdown", "idle_cash", "hit_rate", "judgment")
VERDICTS = ("worked", "failed", "inconclusive")
MIN_CHECK_DAYS = 14
SWITCH_CHECK_DAYS = 28
TEXT_CHARS = 600


def load(data_dir: Path) -> dict[str, Any]:
    return load_json(data_dir, FILE, EMPTY)


def save(data_dir: Path, journal: dict[str, Any]) -> None:
    save_json(data_dir, FILE, journal)


def _plus(day: str, days: int) -> str:
    return (_date.fromisoformat(day[:10]) + timedelta(days=days)).isoformat()


def _next_id(journal: dict[str, Any]) -> int:
    nums = [int(str(e.get("id", "H0"))[1:]) for e in journal.get("entries") or []
            if str(e.get("id", "")).startswith("H") and str(e.get("id"))[1:].isdigit()]
    return max(nums, default=0) + 1


def open_entries(changes: list[dict[str, Any]], *, date: str, journal: dict[str, Any]) -> dict[str, Any]:
    """One `open` entry per change. The check date is at least 14 days out
    (a strategy switch: exactly 28), so nothing is graded on noise."""
    entries = [dict(e) for e in journal.get("entries") or []]
    n = _next_id(journal)
    for c in changes or []:
        if not isinstance(c, dict) or not str(c.get("change") or "").strip():
            continue
        switch = bool(c.get("strategy_switch"))
        metric = str(c.get("metric") or "")
        metric = metric if metric in METRICS else "judgment"
        try:
            days = int(float(c.get("check_days") or 0))
        except (TypeError, ValueError):
            days = 0
        days = SWITCH_CHECK_DAYS if switch else max(days, MIN_CHECK_DAYS)
        entry: dict[str, Any] = {
            "id": f"H{n}", "opened": date, "kind": "strategy_switch" if switch else "change",
            "change": str(c.get("change"))[:TEXT_CHARS], "reason": str(c.get("reason") or "")[:TEXT_CHARS],
            "hypothesis": str(c.get("hypothesis") or "")[:TEXT_CHARS], "metric": metric,
            "check_by": _plus(date, days), "status": "open", "verdict_reason": "", "extended": False,
        }
        if c.get("sleeve") and c.get("sleeve") != "none":
            entry["sleeve"] = str(c["sleeve"])
        if c.get("agent"):
            entry["agent"] = str(c["agent"])
        entries.append(entry)
        n += 1
    return {**journal, "entries": entries}


def due(journal: dict[str, Any], date: str) -> list[dict[str, Any]]:
    return [e for e in journal.get("entries") or []
            if e.get("status") == "open" and str(e.get("check_by", "9999")) <= date]


def measure(entry: dict[str, Any], card: dict[str, Any], allocation_state: dict[str, Any]) -> float | None:
    """The number the entry's metric names, from this week's scorecard and
    allocation state. None for `judgment` or a missing number."""
    metric = entry.get("metric")
    try:
        if metric == "book_excess_vs_spy":
            return card["firm"]["era"]["excess_pct"]
        if metric == "sleeve_excess_vs_spy":
            return card["sleeves"]["era"][entry["sleeve"]]["excess_pct"]
        if metric == "idle_cash":
            return allocation_state["actual"]["idle_cash_pct"]
        if metric == "max_drawdown":
            return allocation_state["brake"]["drawdown_pct"]
        if metric == "hit_rate":
            return card["agents"][entry["agent"]]["hit_rate"]
    except (KeyError, TypeError):
        return None
    return None


def apply_verdicts(
    journal: dict[str, Any], verdicts: list[dict[str, Any]], *, date: str
) -> tuple[dict[str, Any], list[str]]:
    """The Reviewer's verdicts on due entries. `inconclusive` with extend_days
    pushes the check out once; a second extension closes it inconclusive."""
    entries = [dict(e) for e in journal.get("entries") or []]
    by_id = {e.get("id"): e for e in entries}
    notes: list[str] = []
    for v in verdicts or []:
        if not isinstance(v, dict):
            continue
        e = by_id.get(v.get("id"))
        status = str(v.get("status") or "")
        if e is None or e.get("status") != "open" or status not in VERDICTS:
            notes.append(f"verdict for {v.get('id')} ignored (no open entry or unknown status)")
            continue
        if str(e.get("check_by", "")) > date:
            # Nothing is graded before its date - and premature 'failed'
            # verdicts would let the Reviewer arm the switch itself (review I2).
            notes.append(f"verdict for {e['id']} ignored: not due until {e['check_by']}")
            continue
        reason = str(v.get("reason") or "")[:TEXT_CHARS]
        try:
            extend = int(float(v.get("extend_days") or 0))
        except (TypeError, ValueError):
            extend = 0
        if status == "inconclusive" and extend > 0:
            if e.get("extended"):
                notes.append(f"{e['id']} already extended once; closed inconclusive")
            else:
                e["extended"] = True
                e["check_by"] = _plus(date, max(extend, MIN_CHECK_DAYS))
                e["verdict_reason"] = reason
                notes.append(f"{e['id']} extended to {e['check_by']}")
                continue
        e["status"], e["verdict_reason"], e["closed"] = status, reason, date
        notes.append(f"{e['id']} {status}: {reason}")
    return {**journal, "entries": entries}, notes


def failed_since(journal: dict[str, Any], date: str, days: int = 28) -> int:
    since = _plus(date, -days)
    return sum(1 for e in journal.get("entries") or []
               if e.get("status") == "failed" and str(e.get("closed", "")) > since)
