"""The weekly review - Saturdays, **places no orders** (Phase 11 design).

    python -m bot.weekly                        # deploy/run_session.sh weekly (systemd)
    python -m bot.weekly --data-dir /tmp/x      # anywhere, safely
    python -m bot.weekly --no-review            # scorecard and promotions only

Three steps, each independent of the next failing:

  1. **Scorecard** - harvest every gradable call into data/predictions.json,
     grade what has matured, write data/scorecard.json.
  2. **Promotions** - move advisory agents between shadow and live on the
     scorecard's evidence alone (bot/promotion.py -> data/modes.json).
  3. **Playbook** - the Weekly Reviewer (bot/models.toml `weekly_reviewer`:
     Opus on the subscription, the local model as fallback) reads the week and
     rewrites data/strategy/playbook.json. bot/playbook.py's guard decides
     whether it goes live. The Reviewer **fails open**: no answer, or a
     rejected one, means last week's playbook stays live and the firm runs on.

Everything written here is under data/, which the runner commits and pushes
like any session record. Nothing here can change Compliance, the charter, a
model routing chain or any other committed code.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from bot import allocation as allocation_mod
from bot import beliefs as beliefs_mod
from bot import journal as journal_mod
from bot import playbook as playbook_mod
from bot import promotion, scorecard
from bot import reconcile as reconcile_mod
from bot import wishlist as wishlist_mod
from bot.strategy_files import load_json
from bot.theses import due_reviews
from bot.veto import load_vetoes
from bot.agents.base import load_prompt, load_schema
from bot.config import Config, load_config
from bot.datafeeds import fetch_bars, fetch_portfolio_state
from bot.radar import DEFAULT_WEIGHTS, WEIGHT_BOUNDS

logger = logging.getLogger(__name__)

REVIEW_MAX_TOKENS = 6000
THESIS_CHARS = 280
WEEKLY_DIR = "weekly"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _clip(text: Any, n: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------
def fetch_equity_history(trading: Any, *, period: str = "3M") -> list[dict[str, Any]]:
    """`[{date, equity}]` from Alpaca, oldest first. `[]` on failure."""
    if trading is None:
        return []
    try:
        from alpaca.trading.requests import GetPortfolioHistoryRequest

        h = trading.get_portfolio_history(GetPortfolioHistoryRequest(period=period, timeframe="1D"))
        out = []
        for ts, eq in zip(getattr(h, "timestamp", None) or [], getattr(h, "equity", None) or []):
            if eq:
                out.append({"date": datetime.fromtimestamp(int(ts), tz=timezone.utc).date().isoformat(),
                            "equity": float(eq)})
        return out
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] equity history unavailable: %s", exc)
        return []


def condense_session(t: dict[str, Any]) -> dict[str, Any]:
    """One meeting record, cut to what a strategist needs."""
    out: dict[str, Any] = {"session": t.get("session_id"), "status": t.get("status"), "mode": t.get("mode")}
    for m in t.get("messages") or []:
        agent, role, p = m.get("agent"), m.get("role"), m.get("payload")
        if agent == "researcher" and isinstance(p, dict):
            out["top_story"] = _clip((p.get("top_story") or {}).get("headline"), 160)
            out["candidates"] = [f"{c.get('ticker')}: {_clip(c.get('catalyst'), 100)}" for c in p.get("candidates") or []]
        elif agent == "cio" and role == "proposal" and isinstance(p, dict):
            out["proposals"] = [
                {"action": x.get("action"), "ticker": x.get("ticker"), "alloc_pct": x.get("alloc_pct"),
                 "conviction": x.get("conviction_1to10"), "thesis": _clip(x.get("thesis"), THESIS_CHARS),
                 "invalidation": _clip(x.get("invalidation"), 140)}
                for x in p.get("proposals") or []
            ]
            out["strategy_note"] = _clip(p.get("strategy_note"), 500)
        elif agent == "challenger" and isinstance(p, dict):
            out["challenger"] = {r.get("ticker"): r.get("concern_level") for r in p.get("rebuttals") or []}
        elif agent == "risk" and isinstance(p, dict):
            out["risk"] = {v.get("ticker"): v.get("action") for v in p.get("verdicts") or []}
        elif agent == "compliance" and isinstance(p, list):
            rejected = [f"{r.get('ticker')}: {r.get('rule_cited')}" for r in p if not r.get("approved")]
            if rejected:
                out["compliance_rejected"] = rejected
        elif agent == "trader" and isinstance(p, list):
            out["fills"] = [_fill_line(f) for f in p if f.get("qty")]
        elif agent == "grader" and isinstance(p, dict):
            out["report_cards"] = p.get("report_cards")
            out["lessons"] = [_lesson_text(x, 200) for x in p.get("lessons") or []]
    return out


def _fill_line(f: dict[str, Any]) -> str:
    """One Trader record. An order that was never placed, or never confirmed,
    says so: "@ None" read as a fill whose price was lost (review 2026-12-05)."""
    head = f"{f.get('action')} {f.get('qty')} {f.get('ticker')}"
    if f.get("placed") is False:
        return f"{head} - NOT PLACED ({f.get('status') or 'unknown'})"
    if f.get("fill_price") is None:
        return f"{head} - placed, fill unconfirmed ({f.get('status') or 'unknown'})"
    return f"{head} @ {f.get('fill_price')}"


def _session_order(path: Path) -> tuple[str, int]:
    """Chronological order for transcript files. A plain sort puts `close`
    before `open` on the same date, which once handed the Reviewer the
    morning's pre-trade book as 'the book now' (owner request R1)."""
    stem = path.stem
    return stem[:10], (0 if stem.endswith("open") else 1)


def live_book(trading: Any) -> dict[str, Any] | None:
    """The broker's positions right now, with weights. None on any failure:
    the Reviewer then falls back to the latest session snapshot, labelled."""
    if trading is None:
        return None
    try:
        portfolio = fetch_portfolio_state(trading)
        value = float(portfolio.get("portfolio_value") or 0.0)
        holdings = []
        for h in sorted(portfolio.get("holdings") or [], key=lambda x: str(x.get("ticker"))):
            weight = round(100.0 * float(h.get("current_value") or 0.0) / value, 2) if value > 0 else None
            holdings.append({"ticker": h.get("ticker"), "quantity": h.get("quantity"), "weight_pct": weight,
                             "unrealized_pl_pct": h.get("unrealized_pl_pct")})
        cash_pct = round(100.0 * float(portfolio.get("cash") or 0.0) / value, 2) if value > 0 else None
        return {"source": f"live from the broker, cash {cash_pct}% of the book",
                "live": True, "holdings": holdings}
    except Exception as exc:  # noqa: BLE001 - fails soft, invariant 4
        logger.warning("[warn] weekly could not read broker positions: %s", exc)
        return None


def snapshot_book(data_dir: Path) -> dict[str, Any] | None:
    """The Analyst's holdings table from the chronologically latest session.
    It was taken before that session's trades, and the label says so."""
    paths = sorted((Path(data_dir) / "transcripts").glob("*.json"), key=_session_order)
    if not paths:
        return None
    try:
        last = json.loads(paths[-1].read_text(encoding="utf-8"))
        for m in last.get("messages") or []:
            if m.get("agent") == "analyst" and isinstance(m.get("payload"), dict):
                holdings = [
                    {k: h.get(k) for k in ("ticker", "weight_pct", "unrealized_pl_pct", "momentum_20d_pct")}
                    for h in m["payload"].get("holdings") or []
                ]
                return {"source": f"snapshot from {paths[-1].stem}, taken BEFORE that session's trades",
                        "live": False, "holdings": holdings}
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] weekly could not read %s: %s", paths[-1].name, exc)
    return None


def last_review_date(data_dir: Path, today: str) -> str:
    """The date of the previous weekly report, or the laptop era's start."""
    stems = sorted(p.stem for p in (Path(data_dir) / WEEKLY_DIR).glob("*.json") if p.stem < today)
    return stems[-1] if stems else allocation_mod.ERA_START


def phase12_sections(
    data_dir: Path, card: dict[str, Any], switch: dict[str, Any], *, now: datetime
) -> list[tuple[str, Any]]:
    """The long-term inputs (Phase 12): allocation, sleeves, the switch, the
    journal, retags, due reviews, beliefs and the wishlist."""
    data_dir = Path(data_dir)
    today = now.date().isoformat()
    week_ago = (now - timedelta(days=7)).date().isoformat()
    state = load_json(data_dir, "allocation_state.json", {})
    targets = allocation_mod.current_targets(playbook_mod.load_playbook(data_dir), data_dir)
    theses = _load(data_dir / "theses.json", {})
    retags = [
        {"ticker": t.get("ticker"), **r}
        for t in theses.get("open") or [] for r in t.get("retag_history") or [] if str(r.get("date")) >= week_ago
    ]
    j = journal_mod.load(data_dir)
    entries = j.get("entries") or []
    open_entries = [e for e in entries if e.get("status") == "open"]
    due = journal_mod.due(j, today)
    # Each due entry carries its measured number, so the verdict starts from data.
    measured = [{**e, "measured": journal_mod.measure(e, card, state)} for e in due]
    closed = [e for e in entries if e.get("status") != "open"][-20:]
    store = beliefs_mod.load(data_dir)
    wl = wishlist_mod.load(data_dir)
    return [
        ("ALLOCATION NOW (targets vs actual at the last session, and the drawdown brake)",
         {"targets": targets, "actual": state.get("actual"), "brake": state.get("brake"),
          "as_of": state.get("as_of"), "guard_rails": {"speculative_max": allocation_mod.SPECULATIVE_MAX,
                                                        "core_dividend_safe_min": allocation_mod.STEADY_MIN}}
         if state else {"targets": targets, "actual": "No session has recorded the book's sleeves yet."}),
        ("SLEEVE SCORECARD (price only; under 3 positions is insufficient_data - don't move a target on it "
         "unless the switch is armed)", card.get("sleeves") or "No sleeve data yet."),
        (f"STRATEGY SWITCH: {'ARMED' if switch.get('armed') else 'NOT ARMED'} - your step limit this week is "
         f"{switch.get('step'):g} points per sleeve",
         switch.get("reasons") or "No trigger fired: change the split gradually, on evidence."),
        ("THE STRATEGY JOURNAL (due entries need a verdict; a failed one must be answered by a change that "
         "names its id)", {"due_now": measured, "open": open_entries, "recently_closed": closed}),
        ("RETAGS THIS WEEK", retags or "None."),
        ("THESES DUE OR STALE FOR REVIEW", due_reviews(theses, today) or "None."),
        ("CURRENT BELIEFS (rewrite the full list; dropped ones are retired, not lost)",
         {"live": store.get("live"), "retired": (store.get("retired") or [])[-10:]}),
        ("THE WISHLIST (open, stale, and declined with the owner's reasons - never re-file a declined "
         "request without new evidence; at most 3 new requests a week)",
         {"open": [r for r in wl.get("requests") or [] if r.get("status") in ("proposed", "accepted")],
          "stale": wishlist_mod.stale(wl, today), "declined": wishlist_mod.declined(wl)}),
    ]


def gather_inputs(
    data_dir: Path, card: dict[str, Any], *, now: datetime, switch: dict[str, Any] | None = None,
    book: dict[str, Any] | None = None,
) -> str:
    """The Reviewer's whole view of the week, as one deterministic text."""
    data_dir = Path(data_dir)
    week_ago = (now - timedelta(days=7)).date().isoformat()
    sessions = []
    for path in sorted((data_dir / "transcripts").glob("*.json"), key=_session_order):
        if path.stem[:10] < week_ago:
            continue
        try:
            sessions.append(condense_session(json.loads(path.read_text(encoding="utf-8"))))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[warn] weekly skipped %s: %s", path.name, exc)

    theses = _load(data_dir / "theses.json", {})
    open_theses = [
        {"ticker": t.get("ticker"), "opened": t.get("opened_date"), "entry": t.get("entry_price"),
         "thesis": _clip(t.get("thesis"), THESIS_CHARS), "invalidation": _clip(t.get("invalidation"), 140)}
        for t in theses.get("open") or []
    ]
    closed = [
        {"ticker": t.get("ticker"), "opened": t.get("opened_date"), "closed": t.get("closed_date"),
         "realized_pl_pct": t.get("realized_pl_pct"), "thesis": _clip(t.get("thesis"), 200)}
        for t in theses.get("archived") or [] if str(t.get("closed_date") or "") >= scorecard.ERA_START
    ]
    trades = [
        {"date": t.get("date"), "session": t.get("session"), "action": t.get("action"), "ticker": t.get("ticker"),
         "qty": t.get("qty"), "fill": t.get("fill_price"), "realized_pl_pct": t.get("realized_pl_pct")}
        for t in _load(data_dir / "trades.json", []) if str(t.get("date") or "") >= week_ago
    ]
    lessons = [_lesson_text(l, 300) for l in _load(data_dir / "lessons.json", [])]
    if book is None:
        book = snapshot_book(data_dir)
    theses_for_check = theses if isinstance(theses, dict) else {}
    radar_snaps = sorted((data_dir / "radar").glob("*.json"))
    radar_latest = _load(radar_snaps[-1], {}) if radar_snaps else {}

    current = playbook_mod.load_playbook(data_dir)
    history = []
    for path in sorted((playbook_mod.strategy_dir(data_dir) / playbook_mod.HISTORY_DIR).glob("*.json"))[-4:]:
        h = _load(path, {})
        history.append({"date": path.stem, "accepted": h.get("accepted"), "problems": h.get("problems"),
                        "changes": ((h.get("playbook") or {}).get("changes"))})

    sections = [
        ("THE CHARTER (your mandate - the playbook works inside it)", load_prompt("charter")),
        ("THE CURRENT PLAYBOOK", playbook_mod.render(current) or
         "None yet. This is the first playbook: the firm has run on the charter alone so far."),
        ("RECENT PLAYBOOK HISTORY", history or "No history yet."),
        ("THE OWNER'S VETOES (never re-adopt a vetoed change without answering the reason)",
         [{k: v.get(k) for k in ("version", "vetoed_at", "reason", "vetoed_changes")}
          for v in load_vetoes(data_dir)] or "The owner has not vetoed any playbook."),
        ("THE SCORECARD (graded at +5 trading days, relative to SPY)", card),
        ("RADAR SIGNAL WEIGHTS: current, defaults and the bounds Python will clamp to",
         {"current": (current or {}).get("radar_weights") or DEFAULT_WEIGHTS,
          "defaults": DEFAULT_WEIGHTS, "bounds": WEIGHT_BOUNDS}),
        (f"THE BOOK NOW ({book['source']})" if book else "THE BOOK NOW",
         (book or {}).get("holdings") or "No holdings table available."),
        ("POSITION RECONCILIATION (broker vs open theses vs fills)",
         reconcile_mod.render(reconcile_mod.reconcile(book["holdings"], theses_for_check,
                                                       _load(data_dir / "trades.json", [])))
         if book and book.get("live") else
         "Not checked: the broker could not be read, so the book above is a session snapshot."),
        ("OPEN THESES", open_theses or "None."),
        ("THESES CLOSED SINCE THE LAPTOP ERA BEGAN (2026-11-30)", closed or "None yet."),
        ("THIS WEEK'S FILLS", trades or "No fills this week."),
        ("THIS WEEK'S MEETINGS", sessions or "No meeting records this week."),
        ("THE LATEST RADAR (top names)", (radar_latest.get("rows") or [])[:15] or "No radar snapshot yet."),
        ("EVERY LESSON THE GRADER HAS RECORDED", lessons or "None yet."),
        *phase12_sections(data_dir, card, switch or {"armed": False, "reasons": [],
                                                     "step": allocation_mod.WEEKLY_STEP}, now=now),
    ]
    out = []
    for title, body in sections:
        text = body if isinstance(body, str) else json.dumps(body, indent=1, sort_keys=True, default=str)
        out.append(f"=== {title} ===\n{text}")
    return "\n\n".join(out)


def _lesson_text(lesson: Any, n: int) -> str:
    """A lesson record (`summary` + `how_to_apply`, see bot/agents/grader.py)
    as one line; tolerates a bare string."""
    if isinstance(lesson, dict):
        parts = [lesson.get("summary"), lesson.get("how_to_apply")]
        prefix = f"[{lesson['date']}] " if lesson.get("date") else ""
        return _clip(prefix + " - ".join(str(x) for x in parts if x), n)
    return _clip(lesson, n)


def _load(path: Path, default: Any) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


# ---------------------------------------------------------------------------
# The review
# ---------------------------------------------------------------------------
def run_review(llm: Any, inputs: str) -> tuple[dict[str, Any] | None, str]:
    """`(payload, served_by)`. Fails open: any error is `(None, reason)`."""
    try:
        response = llm.messages.create(
            agent="weekly_reviewer",
            system=load_prompt("weekly_reviewer"),
            messages=[{"role": "user", "content": inputs + "\n\nWrite this week's review and the new playbook."}],
            max_tokens=REVIEW_MAX_TOKENS,
            output_config={"format": {"type": "json_schema", "schema": load_schema("weekly_review")}},
        )
        text = "".join(getattr(b, "text", "") for b in getattr(response, "content", []) or [])
        served = str(getattr(response, "served_by", "") or getattr(response, "model", "") or "model")
        payload = json.loads(text)
        if not isinstance(payload, dict) or not isinstance(payload.get("playbook"), dict):
            return None, f"{served}: no playbook in the answer"
        return payload, served
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] Weekly Reviewer failed, last week's playbook stays live: %s", exc)
        return None, f"error: {type(exc).__name__}: {exc}"


def weekly(
    config: Config,
    *,
    data_dir: Path,
    trading: Any,
    fetch: Callable[[list[str], int], dict[str, list[dict[str, Any]]]],
    llm: Any | None,
    now: Callable[[], datetime] = _utcnow,
    current_modes: dict[str, str] | None = None,
) -> dict[str, Any]:
    at = now()
    report: dict[str, Any] = {"date": at.date().isoformat()}

    equity = fetch_equity_history(trading)
    card = scorecard.build_scorecard(data_dir, fetch, equity, now=at)
    report["scorecard"] = {"firm": card["firm"], "agents": card["agents"]}

    today = at.date().isoformat()
    armed, reasons = allocation_mod.switch_armed(
        card, equity, journal_mod.load(data_dir), allocation_mod.load_brake(data_dir),
        last_review=last_review_date(data_dir, today), today=at.date(),
    )
    switch = {"armed": armed, "reasons": reasons,
              "step": allocation_mod.SWITCH_STEP if armed else allocation_mod.WEEKLY_STEP}
    report["switch"] = switch

    if current_modes is None:
        from bot.pipeline import load_modes

        current_modes = promotion.overlay_modes(load_modes(), promotion.load_overlay(data_dir))
    report["promotions"] = promotion.apply(data_dir, current_modes, card, now=at)

    payload: dict[str, Any] | None = None
    if llm is None:
        report["playbook"] = {"status": "skipped"}
    else:
        payload, served = run_review(
            llm, gather_inputs(data_dir, card, now=at, switch=switch, book=live_book(trading)))
        if payload is None:
            report["playbook"] = {"status": "no_review", "detail": served}
        else:
            review = {k: payload.get(k) for k in ("assessment", "what_worked", "what_failed", "rules_attestation")}
            previous_targets = allocation_mod.current_targets(playbook_mod.load_playbook(data_dir), data_dir)
            allocation, clamp_notes = allocation_mod.clamp_targets(
                payload["playbook"].get("allocation"), previous_targets, step=switch["step"])
            report["allocation"] = {
                "before": {s: previous_targets[s]["target_pct"] for s in allocation_mod.SLEEVES},
                "after": {s: allocation[s]["target_pct"] for s in allocation_mod.SLEEVES},
                "notes": clamp_notes,
            }
            candidate = {**payload["playbook"], "allocation": allocation}
            clean, problems = playbook_mod.publish(data_dir, candidate, now=at, author=served, review=review)
            if clean is not None:
                # The playbook is already live: a failure here must still leave
                # the owner a SUMMARY.md and the veto line (review M2).
                try:
                    report["memory"] = update_memory(data_dir, payload, date=today, version=clean["version"])
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[warn] long-term memory not updated this week: %s", exc)
                    report["memory_error"] = f"{type(exc).__name__}: {exc}"
            report["playbook"] = {
                "status": "accepted" if clean else "rejected",
                "version": (clean or {}).get("version"),
                "problems": problems, "served_by": served,
                "assessment": review.get("assessment"),
            }
    write_summary(data_dir, report, payload if llm is not None else None)
    out = Path(data_dir) / WEEKLY_DIR / f"{report['date']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    return report


MEMORY_BACKUP = "memory-before-v{version}.json"


def update_memory(
    data_dir: Path, payload: dict[str, Any], *, date: str, version: int | None = None
) -> dict[str, Any]:
    """After an accepted playbook only: grade the journal, open new
    hypotheses, curate beliefs, file requests. A rejected playbook changes
    none of these. The stores as they were before are kept in history, so an
    owner veto of this playbook rolls them back too (bot/veto.py)."""
    if version is not None:
        backup = {"journal": journal_mod.load(data_dir), "beliefs": beliefs_mod.load(data_dir),
                  "requests": wishlist_mod.load(data_dir)}
        path = playbook_mod.strategy_dir(data_dir) / playbook_mod.HISTORY_DIR / MEMORY_BACKUP.format(version=version)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(backup, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    j = journal_mod.load(data_dir)
    j, verdict_notes = journal_mod.apply_verdicts(j, payload.get("journal_verdicts") or [], date=date)
    changes = (payload.get("playbook") or {}).get("changes") or []
    before = {e["id"] for e in j.get("entries") or []}
    j = journal_mod.open_entries(changes, date=date, journal=j)
    opened = [e for e in j["entries"] if e["id"] not in before]
    journal_mod.save(data_dir, j)

    answered_text = " ".join(f"{c.get('change', '')} {c.get('reason', '')}" for c in changes if isinstance(c, dict))
    failed_now = [v.get("id") for v in payload.get("journal_verdicts") or []
                  if isinstance(v, dict) and v.get("status") == "failed"]
    unanswered = [h for h in failed_now if h and not re.search(rf"\b{re.escape(h)}\b", answered_text)]

    belief_notes: list[str] = []
    if "beliefs" in payload:
        store, belief_notes = beliefs_mod.apply(beliefs_mod.load(data_dir), payload.get("beliefs") or [], date=date)
        beliefs_mod.save(data_dir, store)

    wl, request_notes = wishlist_mod.file_requests(wishlist_mod.load(data_dir), payload.get("requests") or [], date=date)
    wishlist_mod.save(data_dir, wl)
    filed = [r for r in wl["requests"] if r.get("filed") == date and r.get("status") == "proposed"]
    return {"verdicts": verdict_notes, "opened": opened, "unanswered_failures": unanswered,
            "beliefs": belief_notes, "requests": filed, "request_notes": request_notes}


def write_summary(data_dir: Path, report: dict[str, Any], payload: dict[str, Any] | None) -> None:
    """data/strategy/SUMMARY.md: the week's decisions and their reasons in
    plain words, for the owner - who has a veto (deploy/veto_playbook.sh)."""
    pb = report.get("playbook") or {}
    firm = (report.get("scorecard") or {}).get("firm") or {}
    week, era = firm.get("week") or {}, firm.get("era") or {}

    def pct(v: Any) -> str:
        return f"{v:+.2f}%" if isinstance(v, (int, float)) else "n/a"

    lines = [
        f"# Weekly review - {report.get('date')}",
        "",
        f"**This week:** book {pct(week.get('return_pct'))} vs SPY {pct(week.get('spy_return_pct'))} "
        f"(excess {pct(week.get('excess_pct'))}).  ",
        f"**Laptop era:** book {pct(era.get('return_pct'))} vs SPY {pct(era.get('spy_return_pct'))} "
        f"(excess {pct(era.get('excess_pct'))}).",
        "",
    ]
    status = pb.get("status")
    if status == "accepted":
        lines.append(f"**New playbook v{pb.get('version')} is live from the next session** "
                     f"(written by {pb.get('served_by')}).")
    elif status == "rejected":
        lines.append("**The Reviewer's playbook was REJECTED by the rule guard; last week's stays live.** "
                     "Reasons: " + "; ".join(pb.get("problems") or []))
    else:
        lines.append(f"**No new playbook this week** ({status}: {pb.get('detail', '')}). Last week's stays live.")
    if payload:
        lines += ["", "## How the week went", "", str(payload.get("assessment") or "")]
        for title, key in (("What worked", "what_worked"), ("What failed", "what_failed")):
            items = payload.get(key) or []
            if items:
                lines += ["", f"## {title}", ""] + [f"- {x}" for x in items]
        changes = (payload.get("playbook") or {}).get("changes") or []
        if changes:
            lines += ["", "## Decisions taken, and why", ""]
            lines += [f"- **{c.get('change')}**  \n  Why: {c.get('reason')}" for c in changes]
        effect = (payload.get("playbook") or {}).get("expected_effect")
        if effect:
            lines += ["", f"**Expected effect:** {effect}"]
        if payload.get("rules_attestation"):
            lines += ["", f"**Rules check (Reviewer's own words):** {payload['rules_attestation']}"]
    alloc = report.get("allocation")
    if alloc and status == "accepted":
        lines += ["", "## Allocation", ""]
        lines += [f"- {s}: {alloc['before'][s]:.1f} -> {alloc['after'][s]:.1f}" for s in allocation_mod.SLEEVES]
        lines += [f"- (guard) {n}" for n in alloc.get("notes") or []]
    switch = report.get("switch") or {}
    lines += ["", "## Strategy switch", "",
              ("**Armed** - big changes allowed this week: " + "; ".join(switch.get("reasons") or []))
              if switch.get("armed") else "Not armed - the split moves at most 5 points per sleeve this week."]
    memory = report.get("memory") or {}
    if memory:
        if memory.get("verdicts"):
            lines += ["", "## Hypotheses graded", ""] + [f"- {v}" for v in memory["verdicts"]]
        for h in memory.get("unanswered_failures") or []:
            lines += ["", f"**Warning: {h} failed and this review did not answer it.**"]
        if memory.get("opened"):
            lines += ["", "## New hypotheses", ""]
            lines += [f"- **{e['id']}** {e['change']} - expecting: {e['hypothesis']} "
                      f"(measured by {e['metric']}, checked {e['check_by']})" for e in memory["opened"]]
        if memory.get("beliefs"):
            lines += ["", "## Beliefs", ""] + [f"- {b}" for b in memory["beliefs"]]
        if memory.get("requests"):
            lines += ["", "## The firm is asking for", ""]
            for r in memory["requests"]:
                lines += [f"- **{r['id']} ({r['kind']}): {r['title']}**  ",
                          f"  Problem: {r['problem']}  ",
                          f"  Proposal: {r['proposal']}  ",
                          f"  Benefit: {r['expected_benefit']}  ",
                          f"  Answer: `deploy/request.sh {r['id']} accept|decline \"note\"`"]
    promos = report.get("promotions") or {}
    if promos:
        lines += ["", "## Agent promotions", ""]
        lines += [f"- {a}: {p['from']} -> {p['to']} ({p['reason']})" for a, p in promos.items()]
    lines += [
        "",
        "---",
        "Don't like it? Veto it - the previous playbook comes back at the next session, and next "
        "week's Reviewer is told why:",
        "",
        "    deploy/veto_playbook.sh \"your reason\"",
        "",
    ]
    path = playbook_mod.strategy_dir(data_dir) / "SUMMARY.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aarya Capital - weekly review (no orders)")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--no-review", action="store_true", help="scorecard and promotions only")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from bot.clients import get_data_client, get_llm_client, get_trading_client

    config = load_config()
    have_alpaca = bool(config.alpaca_api_key and config.alpaca_secret_key)
    data_client = get_data_client(config) if have_alpaca else None
    report = weekly(
        config,
        data_dir=args.data_dir,
        trading=get_trading_client(config) if have_alpaca else None,
        fetch=lambda tickers, days: fetch_bars(data_client, tickers, days=days) if data_client else {},
        llm=None if args.no_review else get_llm_client(config),
    )
    logger.info("[weekly] promotions=%s playbook=%s", report["promotions"] or "none",
                {k: v for k, v in report["playbook"].items() if k != "assessment"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
