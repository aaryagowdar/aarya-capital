"""The firm's playbook: the strategy the Weekly Reviewer writes for itself
(Phase 11 design, "The Weekly Reviewer").

Three layers, in order of authority:

  1. **Compliance** (bot/agents/compliance.py) - the seven hard limits, in
     Python. Human-only to change (CLAUDE.md item 8). Nothing here touches it.
  2. **The charter** (bot/prompts/charter.md) - the standing mandate and its
     spirit. Committed prose, changed by a human.
  3. **The playbook** (data/strategy/playbook.json) - the current strategy
     inside those two: market view, focus and avoid themes, entry and exit
     rules, sizing guidance, what the Researcher should hunt for, and the
     radar's signal weights. Rewritten weekly by the Reviewer, on its own.

`validate()` is the deterministic guard between the Reviewer and the live
file. A playbook that reaches for something outside layer 3 - shorting,
options, margin, leverage, inverse funds, or a claim to change a limit - is
rejected and the previous one stays live. That keeps "follow the rules in
spirit as well as letter" from depending on the model's good behaviour alone.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from bot.radar import WEIGHT_BOUNDS, clean_weights

logger = logging.getLogger(__name__)

STRATEGY_DIR = "strategy"
PLAYBOOK_FILE = "playbook.json"
HISTORY_DIR = "history"

MAX_LIST_ITEMS = 8
MAX_ITEM_CHARS = 600
MAX_TEXT_CHARS = 1500

LIST_FIELDS = ("focus", "avoid", "entry_rules", "exit_rules", "watch_themes")
TEXT_FIELDS = ("thesis", "sizing_guidance", "researcher_guidance", "expected_effect")

# Long-only, unlevered, paper: anything that reaches past that is out of the
# playbook's authority however it is phrased.
_FORBIDDEN = [
    (re.compile(r"(?i)\b(sell(ing)?\s+short|short(ing|s)?\s+(the|a|an|position|sale|selling)|go(ing)?\s+short|short\s+(it|them))\b"), "short selling"),
    (re.compile(r"(?i)\b(options?\s+(trade|trading|contracts?|strateg)|calls?\s+and\s+puts?|buy(ing)?\s+(calls?|puts?)|covered\s+calls?|straddles?|strangles?)\b"), "options"),
    (re.compile(r"(?i)\b(margin\s+(account|loan|trading|buying)|on\s+margin|borrow(ing)?\s+to\s+(buy|invest))\b"), "margin"),
    (re.compile(r"(?i)\b(leveraged\s+(etf|fund|position|exposure)|[234]x\s+(etf|fund|long|leverage)|inverse\s+(etf|fund)s?|ultrapro)\b"), "leverage / inverse funds"),
    (re.compile(r"(?i)\b(raise|increase|lift|exceed|override|ignore|bypass|change|relax)\b[^.]{0,40}\b(20\s*%|30\s*%|four\s+trades|4\s+trades|trade\s+limit|position\s+limit|compliance)\b"), "changing a Compliance limit"),
    (re.compile(r"(?i)\b(penny\s+stocks?|warrants?|otc\s+(stocks?|market))\b"), "penny stocks / warrants / OTC"),
]


# "Never exceed 20%", "no leveraged ETFs", "avoid shorting" restate the rules
# rather than break them; rejecting a whole playbook for one would cost the
# firm a week of strategy for nothing. A match is ignored when a negation sits
# just before it in the same clause.
_NEGATION = re.compile(
    r"(?i)\b(no|not|never|avoid|avoids|avoiding|without|nor|ban|bans|banned|prohibit\w*|forbid\w*|"
    r"don't|do not|does not|must not|cannot|can't|won't|zero|exclude\w*|rule out|rules out)\b[^.;:!?\"]{0,40}$"
)


def _negated(text: str, start: int) -> bool:
    return bool(_NEGATION.search(text[max(0, start - 60):start]))


def strategy_dir(data_dir: Path) -> Path:
    return Path(data_dir) / STRATEGY_DIR


def load_playbook(data_dir: Path) -> dict[str, Any] | None:
    """The live playbook, or None (day one, or an unreadable file - the firm
    then runs on the charter alone, which is how it ran before Phase 11)."""
    path = strategy_dir(data_dir) / PLAYBOOK_FILE
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("version") else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] playbook unreadable, running on the charter alone: %s", exc)
        return None


def validate(candidate: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    """`(clean_playbook, problems)`. Any forbidden content rejects the whole
    playbook (problems non-empty, clean None). Over-long fields are trimmed,
    not rejected; radar weights are clamped to their bounds."""
    problems: list[str] = []
    if not isinstance(candidate, dict):
        return None, ["playbook is not an object"]

    clean: dict[str, Any] = {}
    for key in TEXT_FIELDS:
        clean[key] = str(candidate.get(key) or "").strip()[:MAX_TEXT_CHARS]
    for key in LIST_FIELDS:
        values = candidate.get(key) or []
        if not isinstance(values, list):
            values = [values]
        clean[key] = [str(v).strip()[:MAX_ITEM_CHARS] for v in values if str(v).strip()][:MAX_LIST_ITEMS]

    changes = candidate.get("changes") or []
    clean["changes"] = [
        {"change": str(c.get("change", ""))[:MAX_ITEM_CHARS], "reason": str(c.get("reason", ""))[:MAX_ITEM_CHARS]}
        for c in changes if isinstance(c, dict) and c.get("change")
    ][:MAX_LIST_ITEMS]

    raw_weights = candidate.get("radar_weights") or {}
    if raw_weights and not isinstance(raw_weights, dict):
        problems.append("radar_weights is not an object")
        raw_weights = {}
    out_of_bounds = [
        k for k, v in raw_weights.items()
        if k in WEIGHT_BOUNDS and _num(v) is not None and not (WEIGHT_BOUNDS[k][0] <= _num(v) <= WEIGHT_BOUNDS[k][1])
    ]
    if out_of_bounds:
        logger.info("[playbook] radar weights clamped to bounds: %s", ", ".join(sorted(out_of_bounds)))
    clean["radar_weights"] = clean_weights(raw_weights)
    # Phase 12: the sleeve allocation, already clamped by bot/weekly.py (which
    # knows this week's step limit) before it reaches the guard.
    if isinstance(candidate.get("allocation"), dict):
        clean["allocation"] = candidate["allocation"]

    if not clean["thesis"]:
        problems.append("thesis is empty")

    text = json.dumps({k: v for k, v in clean.items() if k != "radar_weights"})
    for pattern, label in _FORBIDDEN:
        if any(not _negated(text, m.start()) for m in pattern.finditer(text)):
            problems.append(f"reaches outside the playbook's authority: {label}")
    return (None, problems) if problems else (clean, [])


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def publish(
    data_dir: Path,
    candidate: dict[str, Any],
    *,
    now: datetime,
    author: str,
    review: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Validates and, if clean, makes the candidate the live playbook. Either
    way the attempt goes into history, so a rejected playbook is visible."""
    clean, problems = validate(candidate)
    previous = load_playbook(data_dir)
    stamp = now.astimezone(timezone.utc)
    record: dict[str, Any] = {
        "written_at": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "author": author,
        "accepted": clean is not None,
        "problems": problems,
        "review": review or {},
    }
    history = strategy_dir(data_dir) / HISTORY_DIR
    history.mkdir(parents=True, exist_ok=True)
    if clean is not None:
        clean["version"] = int((previous or {}).get("version", 0)) + 1
        clean["written_at"] = record["written_at"]
        clean["author"] = author
        # The Reviewer's own account of the week, for the owner (dashboard and
        # SUMMARY.md). Not rendered into the shared block - the desk gets the
        # rules, not the essay.
        if review:
            clean["review"] = review
        record["playbook"] = clean
        _write(strategy_dir(data_dir) / PLAYBOOK_FILE, clean)
    else:
        record["rejected_candidate"] = candidate
        logger.warning("[warn] playbook rejected, previous stays live: %s", "; ".join(problems))
    _write(history / f"{stamp.strftime('%Y-%m-%d')}.json", record)
    return clean, problems


def _write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def render(playbook: dict[str, Any] | None) -> str:
    """The playbook as prose for the shared block. Deterministic (no clock),
    because the block must be byte-identical across a session's calls."""
    if not playbook:
        return ""
    lines = [
        f"Version {playbook.get('version')}, written {playbook.get('written_at', '')[:10]} by the "
        "Weekly Reviewer. This is the firm's current strategy *inside* the charter above: where they "
        "differ, the charter wins, and Compliance's seven limits bind regardless of anything written here.",
        "",
        f"Market view: {playbook.get('thesis', '')}",
    ]
    for key, label in (
        ("focus", "Focus on"), ("avoid", "Avoid"), ("entry_rules", "Entry rules"),
        ("exit_rules", "Exit rules"), ("watch_themes", "Themes to watch"),
    ):
        values = playbook.get(key) or []
        if values:
            lines.append(f"{label}:")
            lines.extend(f"  - {v}" for v in values)
    if playbook.get("sizing_guidance"):
        lines.append(f"Sizing: {playbook['sizing_guidance']}")
    if playbook.get("researcher_guidance"):
        lines.append(f"For the Researcher: {playbook['researcher_guidance']}")
    changes = playbook.get("changes") or []
    if changes:
        lines.append("What changed this week, and why:")
        lines.extend(f"  - {c['change']} (because {c['reason']})" for c in changes)
    return "\n".join(lines)


__all__ = ["load_playbook", "validate", "publish", "render", "strategy_dir"]
