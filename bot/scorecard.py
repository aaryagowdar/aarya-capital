"""The weekly scorecard: what the firm and each of its voices actually got
right (Phase 11 design, "scorecard").

Two halves.

**The prediction ledger** (`data/predictions.json`). Transcripts are kept for
only twenty sessions, but an advisory agent needs months of forward record to
be judged fairly, so every gradable call is copied into a ledger the first time
the scorecard sees it and graded once its horizon has passed:

  ticker_analyst  brief sentiment sign on a ticker   hit = beat SPY in that direction
  regime          risk_on / risk_off label            hit = SPY moved that way
  radar           a top-10 radar name                 hit = beat SPY
  risk_veto       Risk vetoed a proposed buy          hit = the name then lagged SPY
  challenger      a "high" concern on a proposed buy  hit = the name then lagged SPY

Grading is relative to SPY wherever a single stock is involved, so a rising
market cannot make every bullish call look right. The horizon is five trading
days, measured on Alpaca daily closes.

**The firm** - week and era return against SPY, closed-thesis win rate,
average winner and loser - from the equity history and theses.json.

Pure apart from the injected bar fetcher. Never raises on missing data: a
call that cannot be graded yet stays pending.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

logger = logging.getLogger(__name__)

PREDICTIONS_FILE = "predictions.json"
SCORECARD_FILE = "scorecard.json"
HORIZON_DAYS = 5          # trading days
RADAR_TOP_N = 10
LEDGER_KEPT = 5000
ERA_START = "2026-11-30"  # first laptop session (DECISIONS D6); the dashboard's default era

BarsFetcher = Callable[[list[str], int], dict[str, list[dict[str, Any]]]]


# ---------------------------------------------------------------------------
# Harvesting calls into the ledger
# ---------------------------------------------------------------------------
def _sign(value: Any) -> int:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0
    return (v > 0) - (v < 0)


def harvest_transcript(transcript: dict[str, Any]) -> list[dict[str, Any]]:
    """Every gradable call in one meeting record."""
    sid = str(transcript.get("session_id") or "")
    day = str(transcript.get("date") or sid[:10])
    out: list[dict[str, Any]] = []
    proposals: dict[str, str] = {}
    for m in transcript.get("messages") or []:
        agent, payload = m.get("agent"), m.get("payload")
        if agent == "cio" and m.get("role") == "proposal" and isinstance(payload, dict):
            for p in payload.get("proposals") or []:
                proposals[str(p.get("ticker", "")).upper()] = str(p.get("action", "")).upper()

    for m in transcript.get("messages") or []:
        agent, payload = m.get("agent"), m.get("payload")
        if not isinstance(payload, dict):
            continue
        if agent == "ticker_analyst":
            for b in payload.get("briefs") or []:
                call = _sign(b.get("sentiment"))
                if call and b.get("ticker") and b.get("price_at_brief"):
                    out.append(_call("ticker_analyst", sid, day, b["ticker"], call, b.get("price_at_brief"),
                                     mode=payload.get("mode")))
        elif agent == "regime":
            label = payload.get("label")
            call = {"risk_on": 1, "risk_off": -1}.get(str(label), 0)
            price = ((payload.get("inputs") or {}).get("spy") or {}).get("price")
            if call:
                out.append(_call("regime", sid, day, "SPY", call, price, mode=payload.get("mode")))
        elif agent == "risk":
            for v in payload.get("verdicts") or []:
                t = str(v.get("ticker", "")).upper()
                if v.get("action") == "veto" and proposals.get(t) == "BUY":
                    out.append(_call("risk_veto", sid, day, t, -1, None))
        elif agent == "challenger":
            for r in payload.get("rebuttals") or []:
                t = str(r.get("ticker", "")).upper()
                if str(r.get("concern_level")) == "high" and proposals.get(t) == "BUY":
                    out.append(_call("challenger", sid, day, t, -1, None))
    return out


def harvest_radar(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    sid = str(snapshot.get("session_id") or "")
    return [
        _call("radar", sid, sid[:10], r["ticker"], 1, r.get("price"), rank=n)
        for n, r in enumerate((snapshot.get("rows") or [])[:RADAR_TOP_N], 1)
        if r.get("ticker")
    ]


def _call(agent: str, sid: str, day: str, ticker: str, call: int, price: Any, **extra: Any) -> dict[str, Any]:
    return {
        "id": f"{agent}|{sid}|{str(ticker).upper()}",
        "agent": agent, "session_id": sid, "date": day, "ticker": str(ticker).upper(),
        "call": call, "price_at": float(price) if price else None, "graded": None,
        **{k: v for k, v in extra.items() if v is not None},
    }


def merge_ledger(ledger: list[dict[str, Any]], calls: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    known = {c["id"] for c in ledger}
    merged = list(ledger)
    for c in calls:
        if c["id"] not in known:
            merged.append(c)
            known.add(c["id"])
    return merged[-LEDGER_KEPT:]


# ---------------------------------------------------------------------------
# Grading
# ---------------------------------------------------------------------------
def _closes_by_date(series: Sequence[dict[str, Any]]) -> list[tuple[str, float]]:
    out = []
    for b in series or []:
        stamp = str(b.get("timestamp") or b.get("t") or "")[:10]
        if stamp and b.get("close") is not None:
            out.append((stamp, float(b["close"])))
    return sorted(out)


def _forward(closes: list[tuple[str, float]], day: str, price_at: float | None) -> tuple[float, float] | None:
    """(start_price, price HORIZON_DAYS trading days later), or None if that
    day has not happened yet. Start is the recorded price, else that day's close."""
    after = [c for c in closes if c[0] > day]
    if len(after) < HORIZON_DAYS:
        return None
    start = price_at
    if start is None:
        on_or_before = [c for c in closes if c[0] <= day]
        if not on_or_before:
            return None
        start = on_or_before[-1][1]
    return start, after[HORIZON_DAYS - 1][1]


def grade(ledger: list[dict[str, Any]], fetch: BarsFetcher, *, today: date) -> list[dict[str, Any]]:
    pending = [c for c in ledger if not c.get("graded")]
    if not pending:
        return ledger
    oldest = min(c["date"] for c in pending)
    days = max(30, (today - date.fromisoformat(oldest)).days + 15)
    tickers = sorted({c["ticker"] for c in pending} | {"SPY"})
    try:
        bars = fetch(tickers, days) or {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] scorecard bars unavailable, grading deferred: %s", exc)
        return ledger
    closes = {t: _closes_by_date(bars.get(t) or []) for t in tickers}
    spy = closes.get("SPY") or []
    for c in pending:
        fwd = _forward(closes.get(c["ticker"]) or [], c["date"], c.get("price_at"))
        spy_fwd = _forward(spy, c["date"], None)
        if fwd is None or spy_fwd is None or not fwd[0] or not spy_fwd[0]:
            continue
        ret = (fwd[1] / fwd[0] - 1) * 100
        spy_ret = (spy_fwd[1] / spy_fwd[0] - 1) * 100
        measure = spy_ret if c["agent"] == "regime" else ret - spy_ret
        c["graded"] = {
            "ret_pct": round(ret, 2), "spy_pct": round(spy_ret, 2),
            "excess_pct": round(ret - spy_ret, 2),
            "hit": (_sign(measure) == c["call"]) if _sign(measure) else None,
        }
    return ledger


def agent_stats(ledger: Sequence[dict[str, Any]], agent: str, *, trailing: int | None = None) -> dict[str, Any]:
    graded = [c for c in ledger if c["agent"] == agent and c.get("graded") and c["graded"].get("hit") is not None]
    graded.sort(key=lambda c: (c["date"], c["id"]))
    if trailing:
        graded = graded[-trailing:]
    n = len(graded)
    hits = sum(1 for c in graded if c["graded"]["hit"])
    ups = sum(1 for c in graded if (c["graded"]["spy_pct"] if agent == "regime" else c["graded"]["excess_pct"]) > 0)
    base = max(ups, n - ups) / n if n else None  # the best constant guess
    days = sorted({c["date"] for c in graded})
    return {
        "graded": n,
        "pending": sum(1 for c in ledger if c["agent"] == agent and not c.get("graded")),
        "hit_rate": round(hits / n, 3) if n else None,
        "base_rate": round(base, 3) if base is not None else None,
        "avg_excess_pct": round(sum(c["graded"]["excess_pct"] for c in graded) / n, 2) if n else None,
        "trading_days": len(days),
        "first": days[0] if days else None,
        "last": days[-1] if days else None,
    }


# ---------------------------------------------------------------------------
# The firm
# ---------------------------------------------------------------------------
def firm_stats(
    theses: dict[str, Any],
    equity: Sequence[dict[str, Any]],
    spy_closes: list[tuple[str, float]],
    *,
    since: str,
) -> dict[str, Any]:
    closed = [t for t in theses.get("archived") or [] if str(t.get("closed_date") or "") >= since
              and t.get("realized_pl_pct") is not None]
    wins = [float(t["realized_pl_pct"]) for t in closed if float(t["realized_pl_pct"]) > 0]
    losses = [float(t["realized_pl_pct"]) for t in closed if float(t["realized_pl_pct"]) <= 0]
    points = sorted((str(p.get("date")), float(p.get("equity") or 0)) for p in equity
                    if p.get("date") and str(p.get("date")) >= since and p.get("equity"))
    firm_ret = (points[-1][1] / points[0][1] - 1) * 100 if len(points) >= 2 and points[0][1] else None
    spy = [c for c in spy_closes if c[0] >= since]
    spy_ret = (spy[-1][1] / spy[0][1] - 1) * 100 if len(spy) >= 2 else None
    return {
        "since": since,
        "return_pct": round(firm_ret, 2) if firm_ret is not None else None,
        "spy_return_pct": round(spy_ret, 2) if spy_ret is not None else None,
        "excess_pct": round(firm_ret - spy_ret, 2) if firm_ret is not None and spy_ret is not None else None,
        "closed_theses": len(closed),
        "win_rate": round(len(wins) / len(closed), 3) if closed else None,
        "avg_win_pct": round(sum(wins) / len(wins), 2) if wins else None,
        "avg_loss_pct": round(sum(losses) / len(losses), 2) if losses else None,
    }


def _close_on_or_before(closes: list[tuple[str, float]], day: str) -> float | None:
    found = None
    for d, c in closes:
        if d <= day:
            found = c
        else:
            break
    return found


def sleeve_stats(
    theses: dict[str, Any],
    prices: dict[str, float],
    spy_closes: list[tuple[str, float]],
    *,
    since: str,
    history: dict[str, list[tuple[str, float]]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Per-sleeve return vs SPY over the same holding windows (Phase 12).

    Each position counts equally - theses record no size - and its SPY
    comparison runs from its own open date to its close (or the latest close
    for an open one). Price only: distributions are not counted, and the
    output says so. Under 3 positions a sleeve is `insufficient_data`, which
    the Reviewer is told not to move a target on."""
    from bot.allocation import SLEEVES, norm_sleeve

    rows: dict[str, list[tuple[float, float | None]]] = {s: [] for s in SLEEVES}
    latest_spy = spy_closes[-1][1] if spy_closes else None
    def entry_sleeve(t: dict[str, Any]) -> str:
        # Credited to the sleeve it was bought in: a tactical winner re-tagged
        # to core keeps its pre-retag return in tactical (review M6).
        hist = t.get("retag_history") or []
        return norm_sleeve(hist[0].get("from") if hist else t.get("sleeve"))

    for t in theses.get("open") or []:
        ticker = str(t.get("ticker", "")).upper()
        opened = str(t.get("opened_date") or "")
        price, entry = prices.get(ticker), t.get("entry_price")
        start = opened
        if opened < since:
            # Held from before the window: measure from the window's start
            # price, so legacy holdings count (review M6).
            entry = _close_on_or_before((history or {}).get(ticker) or [], since)
            start = since
        if not price or not entry:
            continue
        spy0 = _close_on_or_before(spy_closes, start)
        spy_ret = (latest_spy / spy0 - 1) * 100 if spy0 and latest_spy else None
        rows[entry_sleeve(t)].append(((float(price) / float(entry) - 1) * 100, spy_ret))
    for t in theses.get("archived") or []:
        opened, closed = str(t.get("opened_date") or ""), str(t.get("closed_date") or "")
        if opened < since or t.get("realized_pl_pct") is None:
            continue
        spy0, spy1 = _close_on_or_before(spy_closes, opened), _close_on_or_before(spy_closes, closed)
        spy_ret = (spy1 / spy0 - 1) * 100 if spy0 and spy1 else None
        rows[entry_sleeve(t)].append((float(t["realized_pl_pct"]), spy_ret))
    out: dict[str, dict[str, Any]] = {}
    for s in SLEEVES:
        r = rows[s]
        ret = round(sum(x for x, _ in r) / len(r), 2) if r else None
        spys = [y for _, y in r if y is not None]
        spy = round(sum(spys) / len(spys), 2) if r and len(spys) == len(r) else None
        out[s] = {
            "positions": len(r), "return_pct": ret, "spy_return_pct": spy,
            "excess_pct": round(ret - spy, 2) if ret is not None and spy is not None else None,
            "status": "ok" if len(r) >= 3 else "insufficient_data", "price_only": True,
        }
    return out


AGENTS = ("ticker_analyst", "regime", "radar", "risk_veto", "challenger")


def build_scorecard(
    data_dir: Path,
    fetch: BarsFetcher,
    equity: Sequence[dict[str, Any]],
    *,
    now: datetime,
) -> dict[str, Any]:
    """Harvests, grades, persists the ledger, and returns the scorecard (also
    written to data/scorecard.json)."""
    data_dir = Path(data_dir)
    ledger = _load_list(data_dir / PREDICTIONS_FILE)
    calls: list[dict[str, Any]] = []
    for path in sorted((data_dir / "transcripts").glob("*.json")):
        try:
            calls.extend(harvest_transcript(json.loads(path.read_text(encoding="utf-8"))))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[warn] scorecard skipped %s: %s", path.name, exc)
    for path in sorted((data_dir / "radar").glob("*.json")):
        try:
            calls.extend(harvest_radar(json.loads(path.read_text(encoding="utf-8"))))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[warn] scorecard skipped radar %s: %s", path.name, exc)
    today = now.date()
    ledger = grade(merge_ledger(ledger, calls), fetch, today=today)
    _write(data_dir / PREDICTIONS_FILE, ledger)

    try:
        spy_bars = fetch(["SPY"], 400).get("SPY") or []
    except Exception:  # noqa: BLE001
        spy_bars = []
    spy = _closes_by_date(spy_bars)
    theses = _load_dict(data_dir / "theses.json")
    week_start = (today - timedelta(days=7)).isoformat()
    history = _open_history(fetch, theses)
    prices = {t: closes[-1][1] for t, closes in history.items() if closes}
    card = {
        "as_of": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "horizon_trading_days": HORIZON_DAYS,
        "firm": {
            "week": firm_stats(theses, equity, spy, since=week_start),
            "era": firm_stats(theses, equity, spy, since=ERA_START),
            # Phase 12: the strategy switch's lag trigger reads this window.
            "trailing42": firm_stats(theses, equity, spy, since=max(ERA_START, (today - timedelta(days=42)).isoformat())),
        },
        "sleeves": {
            "week": sleeve_stats(theses, prices, spy, since=week_start, history=history),
            "era": sleeve_stats(theses, prices, spy, since=ERA_START, history=history),
        },
        "agents": {a: agent_stats(ledger, a) for a in AGENTS},
        "agents_trailing20": {a: agent_stats(ledger, a, trailing=20) for a in AGENTS},
    }
    _write(data_dir / SCORECARD_FILE, card)
    return card


def _open_history(fetch: BarsFetcher, theses: dict[str, Any]) -> dict[str, list[tuple[str, float]]]:
    """Daily closes for every open ticker, enough to price the era's start."""
    tickers = sorted({str(t.get("ticker", "")).upper() for t in theses.get("open") or [] if t.get("ticker")})
    if not tickers:
        return {}
    try:
        bars = fetch(tickers, 120)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] sleeve prices unavailable: %s", exc)
        return {}
    return {t: _closes_by_date(bars.get(t) or []) for t in tickers}


def _load_list(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def _load_dict(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


__all__ = ["build_scorecard", "harvest_transcript", "harvest_radar", "grade", "agent_stats",
           "firm_stats", "merge_ledger", "ERA_START", "HORIZON_DAYS"]
