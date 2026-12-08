"""The firm's sleeves: targets, guard rails, the drawdown brake, and the
ALLOCATION block every seat sees (Phase 12, DECISIONS C13).

Two kinds of number live here, and the difference is the whole design:

* **Targets belong to the firm.** The five sleeve targets (and their bands)
  start at the owner's seed and are rewritten by the Weekly Reviewer on
  evidence - "nothing static". `clamp_targets` only limits *how fast* they
  move: 5 points a week, 20 when the strategy switch is armed.
* **The guard rails belong to the owner.** Speculative never above 20%;
  core + dividend + safe never below 40%; the brake at a 15% drawdown,
  released under 10%. These are the "risk can't drown us" floor, and only a
  human changes them (CLAUDE.md item 8).

Everything here is pure and deterministic except the two small readers
(`peak_equity`, `load_brake`), which fail soft (invariant 4).
"""

from __future__ import annotations

import json
import logging
import math
from datetime import date as _date, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SLEEVES: tuple[str, ...] = ("core", "dividend", "safe", "tactical", "speculative")
HORIZONS: tuple[str, ...] = ("weeks", "months", "years")
REVIEW_DAYS: dict[str, int] = {"weeks": 14, "months": 61, "years": 183}
STALE_AFTER_DAYS = 14

SEED: dict[str, dict[str, Any]] = {
    "core": {"target_pct": 40.0, "min_pct": 30.0, "max_pct": 50.0,
             "why": "Owner's starting split: broad index ETFs and quality large caps held for compounding."},
    "dividend": {"target_pct": 20.0, "min_pct": 10.0, "max_pct": 30.0,
                 "why": "Owner's starting split: dividend payers, dividends reinvested."},
    "safe": {"target_pct": 15.0, "min_pct": 5.0, "max_pct": 25.0,
             "why": "Owner's starting split: T-bill ETFs - yield and dry powder, not idle cash."},
    "tactical": {"target_pct": 15.0, "min_pct": 5.0, "max_pct": 25.0,
                 "why": "Owner's starting split: catalyst- and news-driven trades."},
    "speculative": {"target_pct": 10.0, "min_pct": 0.0, "max_pct": 20.0,
                    "why": "Owner's starting split: a few high-risk, high-reward bets."},
}

# Owner-owned guard rails. Not the Reviewer's to change.
SAFE_ORDER: tuple[str, ...] = ("SGOV", "BIL", "SHV", "USFR", "TFLO")  # reading order, for prompts
SAFE_ALLOWLIST: frozenset[str] = frozenset(SAFE_ORDER)
SPECULATIVE_MAX = 20.0
STEADY_MIN = 40.0
STEADY = ("core", "dividend", "safe")
WEEKLY_STEP = 5.0
SWITCH_STEP = 20.0
CASH_BUFFER_PCT = 3.0
BRAKE_ENGAGE_PCT = 15.0
BRAKE_RELEASE_PCT = 10.0
ERA_START = "2026-11-30"

STRATEGY_DIR = "strategy"
SEED_FILE = "allocation_seed.json"
BRAKE_FILE = "brake.json"
BRAKE_HISTORY = 60
WHY_CHARS = 300


def norm_sleeve(value: Any) -> str:
    v = str(value or "").strip().lower()
    return v if v in SLEEVES else "tactical"


def norm_horizon(value: Any) -> str:
    v = str(value or "").strip().lower()
    return v if v in HORIZONS else "weeks"


def review_by(opened: str, horizon: str) -> str:
    start = _date.fromisoformat(str(opened)[:10])
    return (start + timedelta(days=REVIEW_DAYS[norm_horizon(horizon)])).isoformat()


def _finite(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _strategy(data_dir: Path) -> Path:
    return Path(data_dir) / STRATEGY_DIR


def _valid_allocation(alloc: Any) -> bool:
    return isinstance(alloc, dict) and all(
        isinstance(alloc.get(s), dict) and _finite(alloc[s].get("target_pct")) is not None for s in SLEEVES
    )


def current_targets(playbook: dict[str, Any] | None, data_dir: Path) -> dict[str, dict[str, Any]]:
    """The live targets: the playbook's allocation, else the owner's seed file,
    else the built-in seed. Never raises."""
    alloc = (playbook or {}).get("allocation")
    if _valid_allocation(alloc):
        return {s: dict(alloc[s]) for s in SLEEVES}
    try:
        path = _strategy(data_dir) / SEED_FILE
        if path.exists():
            seed = json.loads(path.read_text(encoding="utf-8"))
            if _valid_allocation(seed):
                return {s: dict(seed[s]) for s in SLEEVES}
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] allocation seed unreadable, using the built-in seed: %s", exc)
    return {s: dict(SEED[s]) for s in SLEEVES}


def clamp_targets(
    proposed: dict[str, Any] | None, previous: dict[str, Any], *, step: float
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """The Reviewer's targets, limited to `step` points of movement per sleeve,
    held inside the owner's rails, and normalised to 100. Never rejects: every
    adjustment is returned as a plain-English note for SUMMARY.md."""
    proposed = proposed if isinstance(proposed, dict) else {}
    notes: list[str] = []
    t: dict[str, float] = {}
    box: dict[str, tuple[float, float]] = {}
    for s in SLEEVES:
        prev = _finite((previous.get(s) or {}).get("target_pct"))
        prev = SEED[s]["target_pct"] if prev is None else prev
        lo, hi = max(prev - step, 0.0), min(prev + step, 100.0)
        if s == "speculative":
            hi = min(hi, max(SPECULATIVE_MAX, lo))
        box[s] = (lo, hi)
        raw = _finite((proposed.get(s) or {}).get("target_pct")) if isinstance(proposed.get(s), dict) else None
        want = prev if raw is None else raw
        got = min(max(want, lo), hi)
        if raw is not None and abs(got - raw) > 1e-9:
            notes.append(f"{s}: {raw:.1f} -> {got:.1f} ({step:g}-point limit per week from {prev:.1f})")
        t[s] = got

    # Normalise to 100 *inside* each sleeve's step box, spreading the residual
    # in proportion to the room each sleeve has left - so a proposal that
    # doesn't add up can never lurch one sleeve (review I1). The previous split
    # sums to 100 and sits inside every box, so the room always suffices.
    residual = 100.0 - sum(t.values())
    if abs(residual) > 1e-9:
        if residual > 0:
            room = {s: box[s][1] - t[s] for s in SLEEVES}
        else:
            room = {s: t[s] - box[s][0] for s in SLEEVES}
        total = sum(room.values())
        if total > 1e-9:
            share = min(abs(residual) / total, 1.0)
            for s in SLEEVES:
                t[s] += (1 if residual > 0 else -1) * room[s] * share
        notes.append(f"targets {'raised' if residual > 0 else 'lowered'} by {abs(residual):.1f} in total, "
                     "spread within each sleeve's weekly limit, so they sum to 100")

    # The owner's rails win over the step limit.
    if t["speculative"] > SPECULATIVE_MAX:
        excess = t["speculative"] - SPECULATIVE_MAX
        notes.append(f"speculative: {t['speculative']:.1f} -> {SPECULATIVE_MAX:.1f} (owner's cap)")
        t["speculative"] = SPECULATIVE_MAX
        t["safe"] += excess
    steady = sum(t[s] for s in STEADY)
    if steady < STEADY_MIN:
        deficit = STEADY_MIN - steady
        notes.append(f"safe: +{deficit:.1f} so core+dividend+safe reach the owner's {STEADY_MIN:.0f}% floor")
        t["safe"] += deficit
        for s in ("speculative", "tactical"):
            cut = min(deficit, t[s])
            t[s] -= cut
            deficit -= cut

    # Round to one decimal and give the rounding remainder (at most a few
    # tenths) to the largest sleeve, so the targets still sum to exactly 100.
    rounded = {s: round(t[s], 1) for s in SLEEVES}
    drift = round(100.0 - sum(rounded.values()), 1)
    if drift:
        biggest = max(SLEEVES, key=lambda s: rounded[s])
        rounded[biggest] = round(rounded[biggest] + drift, 1)

    out: dict[str, dict[str, Any]] = {}
    for s in SLEEVES:
        target = rounded[s]
        src = proposed.get(s) if isinstance(proposed.get(s), dict) else {}
        lo = _finite(src.get("min_pct"))
        hi = _finite(src.get("max_pct"))
        lo = target - 10.0 if lo is None else lo
        hi = target + 10.0 if hi is None else hi
        lo, hi = max(0.0, min(lo, 100.0)), max(0.0, min(hi, 100.0))
        if lo > hi:
            lo, hi = hi, lo
        lo, hi = min(lo, target), max(hi, target)
        if s == "speculative":
            hi = min(hi, SPECULATIVE_MAX)
        why = str(src.get("why") or (previous.get(s) or {}).get("why") or "")[:WHY_CHARS]
        out[s] = {"target_pct": target, "min_pct": round(lo, 1), "max_pct": round(hi, 1), "why": why}
    return out, notes


def actual_weights(portfolio: dict[str, Any], theses: dict[str, Any]) -> dict[str, Any]:
    """Where the book actually sits, by sleeve. A holding with no thesis is
    `tactical` (the strictest reading); cash beyond a 3% buffer is idle."""
    pv = _finite(portfolio.get("portfolio_value")) or 0.0
    tags = {
        str(t.get("ticker", "")).upper(): norm_sleeve(t.get("sleeve"))
        for t in (theses or {}).get("open") or []
    }
    sleeves: dict[str, dict[str, Any]] = {s: {"pct": 0.0, "tickers": []} for s in SLEEVES}
    if pv <= 0:
        return {"sleeves": sleeves, "idle_cash_pct": 0.0, "cash_pct": 0.0}
    for h in portfolio.get("holdings") or []:
        ticker = str(h.get("ticker", "")).upper()
        value = _finite(h.get("current_value")) or 0.0
        sleeve = tags.get(ticker, "tactical")
        sleeves[sleeve]["pct"] += value / pv * 100.0
        sleeves[sleeve]["tickers"].append(ticker)
    cash_pct = (_finite(portfolio.get("cash")) or 0.0) / pv * 100.0
    buffer = min(max(cash_pct, 0.0), CASH_BUFFER_PCT)
    sleeves["safe"]["pct"] += buffer
    for s in SLEEVES:
        sleeves[s]["pct"] = round(sleeves[s]["pct"], 1)
        sleeves[s]["tickers"] = sorted(sleeves[s]["tickers"])
    return {"sleeves": sleeves, "idle_cash_pct": round(max(cash_pct - buffer, 0.0), 1),
            "cash_pct": round(cash_pct, 1)}


def peak_equity(transcripts_dir: Path, current_value: float) -> float:
    """Highest recorded portfolio value since the laptop era began, or the
    current value if that is higher. Unreadable records are skipped."""
    peak = _finite(current_value) or 0.0
    try:
        paths = sorted(Path(transcripts_dir).glob("*.json"))
    except Exception:  # noqa: BLE001
        paths = []
    for path in paths:
        if path.stem[:10] < ERA_START:
            continue
        try:
            snap = json.loads(path.read_text(encoding="utf-8")).get("equity_snapshot") or {}
            value = _finite(snap.get("portfolio_value"))
            if value is not None:
                peak = max(peak, value)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[warn] peak equity skipped %s: %s", path.name, exc)
    return peak


def brake_state(current_value: float, peak: float, previously_on: bool) -> dict[str, Any]:
    """Engages at a 15% drawdown, releases under 10%. No peak, no brake."""
    cur, pk = _finite(current_value) or 0.0, _finite(peak) or 0.0
    if pk <= 0:
        return {"on": False, "drawdown_pct": 0.0, "peak": 0.0}
    dd = (pk - cur) / pk * 100.0
    on = dd >= BRAKE_ENGAGE_PCT or (bool(previously_on) and dd >= BRAKE_RELEASE_PCT)
    return {"on": on, "drawdown_pct": round(-dd, 2), "peak": round(pk, 2)}


def load_brake(data_dir: Path) -> dict[str, Any]:
    try:
        path = _strategy(data_dir) / BRAKE_FILE
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("on", False)
                data.setdefault("on_dates", [])
                return data
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] brake state unreadable, treating as off: %s", exc)
    return {"on": False, "on_dates": []}


def write_brake(data_dir: Path, state: dict[str, Any], *, date: str) -> None:
    previous = load_brake(data_dir)
    on_dates = [d for d in previous.get("on_dates") or [] if d != date]
    if state.get("on"):
        on_dates.append(date)
    record = {
        "on": bool(state.get("on")),
        "drawdown_pct": state.get("drawdown_pct"),
        "peak": state.get("peak"),
        "as_of": date,
        "on_dates": sorted(on_dates)[-BRAKE_HISTORY:],
    }
    path = _strategy(data_dir) / BRAKE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")


LAG_TRIGGER_PCT = -3.0
LAG_WINDOW_DAYS = 42
FAILED_TRIGGER = 2
FAILED_WINDOW_DAYS = 28


def switch_armed(
    card: dict[str, Any],
    equity: list[dict[str, Any]],
    journal: dict[str, Any],
    brake: dict[str, Any],
    *,
    last_review: str,
    today: _date,
) -> tuple[bool, list[str]]:
    """Whether the Reviewer may move sleeves by 20 points this week. Evidence
    only - the Reviewer cannot arm it. Laptop-era data only: the lag trigger
    waits for 42 days of it (DECISIONS C13)."""
    from bot.journal import failed_since

    reasons: list[str] = []
    era_dates = sorted(str(p.get("date")) for p in equity or [] if str(p.get("date") or "") >= ERA_START)
    enough = bool(era_dates) and era_dates[0] <= (today - timedelta(days=LAG_WINDOW_DAYS)).isoformat()
    excess = _finite(((card.get("firm") or {}).get("trailing42") or {}).get("excess_pct"))
    if enough and excess is not None and excess < LAG_TRIGGER_PCT:
        reasons.append(f"the book lags SPY by {-excess:.1f} points over the last {LAG_WINDOW_DAYS} days")
    failed = failed_since(journal, today.isoformat(), days=FAILED_WINDOW_DAYS)
    if failed >= FAILED_TRIGGER:
        reasons.append(f"{failed} strategy hypotheses failed in the last {FAILED_WINDOW_DAYS} days")
    braked = [d for d in brake.get("on_dates") or [] if d > last_review]
    if braked:
        reasons.append(f"the drawdown brake was on since the last review ({braked[0]})")
    return bool(reasons), reasons


def compute_state(
    portfolio: dict[str, Any], theses: dict[str, Any], playbook: dict[str, Any] | None, data_dir: Path
) -> dict[str, Any]:
    """What `SessionData.allocation` holds: targets, actuals, brake."""
    pv = _finite(portfolio.get("portfolio_value")) or 0.0
    peak = peak_equity(Path(data_dir) / "transcripts", pv)
    return {
        "targets": current_targets(playbook, data_dir),
        "actual": actual_weights(portfolio, theses),
        "brake": brake_state(pv, peak, bool(load_brake(data_dir).get("on"))),
        "version": (playbook or {}).get("version") if _valid_allocation((playbook or {}).get("allocation")) else "seed",
    }


def render(state: dict[str, Any], due: list[dict[str, Any]]) -> str:
    """The ALLOCATION block. Deterministic: no clock, sorted everything."""
    targets, actual, brake = state.get("targets") or {}, state.get("actual") or {}, state.get("brake") or {}
    sleeves = actual.get("sleeves") or {}
    version = state.get("version")
    source = "the owner's starting split" if version == "seed" else f"playbook v{version}"
    lines = [f"Targets from {source}. Drift outside a band is a reason to rebalance over the next sessions, "
             "not to fire-sell in one.",
             f"{'sleeve':<12} {'target':>6} {'band':>7} {'actual':>7} {'drift':>6}  holdings"]
    for s in SLEEVES:
        tg = targets.get(s) or {}
        tp = float(tg.get("target_pct") or 0.0)
        ap = float((sleeves.get(s) or {}).get("pct") or 0.0)
        drift = ap - tp
        flag = ""
        if ap < float(tg.get("min_pct", 0.0)):
            flag = " UNDER"
        elif ap > float(tg.get("max_pct", 100.0)):
            flag = " OVER"
        tickers = " ".join((sleeves.get(s) or {}).get("tickers") or []) or "-"
        if s == "safe":
            tickers += " (+ cash buffer up to 3%)"
        band = f"{tg.get('min_pct', 0):g}-{tg.get('max_pct', 100):g}"
        lines.append(f"{s:<12} {tp:>5.1f}% {band:>7} {ap:>6.1f}% {drift:>+6.1f}{flag}  {tickers}")
    lines.append(f"idle cash beyond the buffer: {float(actual.get('idle_cash_pct') or 0.0):.1f}% - it earns nothing")
    status = "ON - rule 8 blocks tactical and speculative buys" if brake.get("on") else "off"
    lines.append(f"Drawdown from the laptop-era peak: {float(brake.get('drawdown_pct') or 0.0):+.2f}% "
                 f"(brake at -15%, releases above -10%: {status})")
    if due:
        lines.append("Theses whose review date has passed (re-argue each in the strategy note: hold, re-tag or sell):")
        for d in sorted(due, key=lambda x: str(x.get("ticker"))):
            mark = "STALE" if d.get("stale") else "REVIEW DUE"
            lines.append(f"  {d.get('ticker')}: {mark} since {d.get('review_by')}")
    return "\n".join(lines)


__all__ = [
    "SLEEVES", "HORIZONS", "REVIEW_DAYS", "SEED", "SAFE_ALLOWLIST", "SAFE_ORDER", "SPECULATIVE_MAX", "STEADY_MIN",
    "WEEKLY_STEP", "SWITCH_STEP", "CASH_BUFFER_PCT", "BRAKE_ENGAGE_PCT", "BRAKE_RELEASE_PCT", "ERA_START",
    "norm_sleeve", "norm_horizon", "review_by", "current_targets", "clamp_targets", "actual_weights",
    "peak_equity", "brake_state", "load_brake", "write_brake", "compute_state", "render",
]
