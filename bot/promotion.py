"""Automatic promotion and demotion of advisory agents, from measured evidence
only (Phase 11 design, "promotion"; DECISIONS C9: "Promotion is Phase 11's
scorecard's call, never a hunch").

`bot/models.toml` holds each advisory agent's committed default mode.
`data/modes.json` is the overlay this module writes and `bot.pipeline.load_modes`
reads on top of it - so a promotion is a data change committed by the weekly
run, reviewable in git history, and never a code edit.

Rules (an agent with no measurable prediction is never auto-moved):

  shadow -> live    at least MIN_GRADED graded calls spanning at least
                    MIN_TRADING_DAYS trading days, a hit rate of at least
                    PROMOTE_HIT_RATE, and beating the best constant guess
                    (the base rate) by at least PROMOTE_EDGE.
  live -> shadow    the trailing MIN_GRADED calls hit below DEMOTE_HIT_RATE.

`off` is a human's switch and is never changed here. The monitor makes no
gradable prediction, so it is report-only. Whatever this module decides, the
pipeline's guarantee is unchanged: a shadow agent's output never reaches the
CIO (tests/test_advisory.py).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MODES_FILE = "modes.json"
MIN_GRADED = 20
MIN_TRADING_DAYS = 10
PROMOTE_HIT_RATE = 0.55
PROMOTE_EDGE = 0.05
DEMOTE_HIT_RATE = 0.50

# advisory agent -> the scorecard series that grades it
GRADED_BY = {"ticker_analyst": "ticker_analyst", "regime": "regime"}


def load_overlay(data_dir: Path) -> dict[str, Any]:
    """`{agent: {"mode", "since", "reason"}}`, or {} - never raises."""
    try:
        data = json.loads((Path(data_dir) / MODES_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def overlay_modes(base: dict[str, str], overlay: dict[str, Any]) -> dict[str, str]:
    """Committed modes with the overlay applied. An agent switched `off` in
    models.toml stays off whatever the overlay says - off is a human's call."""
    out = dict(base)
    for agent, entry in overlay.items():
        mode = (entry or {}).get("mode") if isinstance(entry, dict) else None
        if agent in out and out[agent] != "off" and mode in ("shadow", "live"):
            out[agent] = mode
    return out


def decide(current: dict[str, str], scorecard: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """`{agent: (new_mode, reason)}` for every graded advisory agent whose mode
    should change. Pure."""
    changes: dict[str, tuple[str, str]] = {}
    for agent, series in GRADED_BY.items():
        mode = current.get(agent, "off")
        if mode == "off":
            continue
        whole = (scorecard.get("agents") or {}).get(series) or {}
        recent = (scorecard.get("agents_trailing20") or {}).get(series) or {}
        if mode == "shadow":
            n, days = whole.get("graded") or 0, whole.get("trading_days") or 0
            hit, base = whole.get("hit_rate"), whole.get("base_rate")
            if (n >= MIN_GRADED and days >= MIN_TRADING_DAYS and hit is not None and base is not None
                    and hit >= PROMOTE_HIT_RATE and hit >= base + PROMOTE_EDGE):
                changes[agent] = ("live", f"{n} graded calls over {days} trading days: hit rate {hit:.0%} "
                                          f"vs base rate {base:.0%}")
        elif mode == "live":
            n, hit = recent.get("graded") or 0, recent.get("hit_rate")
            if n >= MIN_GRADED and hit is not None and hit < DEMOTE_HIT_RATE:
                changes[agent] = ("shadow", f"trailing {n} calls hit {hit:.0%}, below {DEMOTE_HIT_RATE:.0%}")
    return changes


def apply(data_dir: Path, current: dict[str, str], scorecard: dict[str, Any], *, now: datetime) -> dict[str, Any]:
    """Decides and writes the overlay. Returns `{agent: {"from", "to", "reason"}}`."""
    overlay = load_overlay(data_dir)
    changes = decide(current, scorecard)
    stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    report: dict[str, Any] = {}
    for agent, (mode, reason) in changes.items():
        overlay[agent] = {"mode": mode, "since": stamp, "reason": reason}
        report[agent] = {"from": current.get(agent), "to": mode, "reason": reason}
        logger.info("[promotion] %s: %s -> %s (%s)", agent, current.get(agent), mode, reason)
    if changes:
        path = Path(data_dir) / MODES_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(overlay, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


__all__ = ["load_overlay", "overlay_modes", "decide", "apply", "MIN_GRADED"]
