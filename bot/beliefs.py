"""Beliefs: the firm's long-term memory (Phase 12, spec section 5).

At most 12 durable principles distilled from lessons, journal verdicts and
closed theses. Lessons are per-session and keep growing; beliefs are curated
and bounded. A belief that is dropped is *retired*, never deleted - the firm
remembers what it unlearned.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bot.strategy_files import load_json, save_json

FILE = "beliefs.json"
EMPTY: dict[str, Any] = {"live": [], "retired": []}
MAX_LIVE = 12
CONFIDENCE = ("low", "medium", "high")
TEXT_CHARS = 400


def load(data_dir: Path) -> dict[str, Any]:
    return load_json(data_dir, FILE, EMPTY)


def load_beliefs(data_dir: Path) -> list[dict[str, Any]]:
    return list(load(data_dir).get("live") or [])


def save(data_dir: Path, store: dict[str, Any]) -> None:
    save_json(data_dir, FILE, store)


def _clean(b: dict[str, Any], date: str) -> dict[str, Any] | None:
    text = str(b.get("belief") or "").strip()
    if not text:
        return None
    conf = str(b.get("confidence") or "low")
    return {
        "id": str(b.get("id") or "").strip(), "belief": text[:TEXT_CHARS],
        "evidence": [str(x)[:120] for x in (b.get("evidence") or []) if str(x).strip()][:8],
        "confidence": conf if conf in CONFIDENCE else "low",
        "since": str(b.get("since") or date)[:10], "last_confirmed": str(b.get("last_confirmed") or date)[:10],
    }


def apply(current: dict[str, Any], proposed_live: list[dict[str, Any]], *, date: str) -> tuple[dict[str, Any], list[str]]:
    """The Reviewer's full revised list becomes the live set, capped at 12 by
    confidence then recency; anything that falls out is retired with a date."""
    notes: list[str] = []
    old = {b.get("id"): b for b in current.get("live") or []}
    used = {b.get("id") for b in current.get("retired") or []} | set(old)
    n = max([int(i[1:]) for i in used if isinstance(i, str) and i[1:].isdigit()], default=0) + 1
    clean: list[dict[str, Any]] = []
    for raw in proposed_live or []:
        if not isinstance(raw, dict):
            continue
        b = _clean(raw, date)
        if b is None:
            continue
        if not b["id"] or b["id"] in {c["id"] for c in clean} or (b["id"] not in old and b["id"] in used):
            b["id"] = f"B{n}"
            n += 1
        clean.append(b)
    # Highest confidence first, most recently confirmed first within a tier
    # (two stable sorts).
    clean.sort(key=lambda b: b["last_confirmed"], reverse=True)
    clean.sort(key=lambda b: CONFIDENCE.index(b["confidence"]), reverse=True)
    live, overflow = clean[:MAX_LIVE], clean[MAX_LIVE:]
    retired = list(current.get("retired") or [])
    for b in overflow:
        retired.append({**b, "retired_on": date, "why_retired": "over the 12-belief cap"})
        notes.append(f"{b['id']} retired: over the 12-belief cap")
    live_ids = {b["id"] for b in live} | {b["id"] for b in overflow}
    for bid, b in old.items():
        if bid not in live_ids:
            retired.append({**b, "retired_on": date, "why_retired": "dropped by the Reviewer"})
            notes.append(f"{bid} retired: dropped by the Reviewer")
    for b in live:
        if b["id"] not in old:
            notes.append(f"{b['id']} added: {b['belief'][:80]}")
    return {"live": live, "retired": retired}, notes


def render_beliefs(live: list[dict[str, Any]]) -> str:
    """For the shared block. Deterministic: sorted by id."""
    def key(b: dict[str, Any]) -> tuple[int, str]:
        bid = str(b.get("id", ""))
        return (int(bid[1:]) if bid[1:].isdigit() else 10**6, bid)

    lines = []
    for b in sorted(live or [], key=key):
        lines.append(f"- {b.get('id')} ({b.get('confidence')} confidence, since {b.get('since')}): {b.get('belief')}")
    return "\n".join(lines)
