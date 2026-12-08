"""Scribe - the pure-Python agent that records a session.

Builds schemas/transcript.json (every inter-agent message, metered cost,
one equity snapshot) and schemas/dashboard.json (the single aggregate the
dashboard reads), and writes both under data/. Sheets and Telegram are gated
behind DRY_RUN (invariant 5): a dry run writes data/ files but never touches
either. Scribe itself never blocks a session - callers are expected to catch
their own agent failures; nothing here raises for anything short of a
programming error in the caller (e.g. writing a transcript with no messages).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from bot.agents.base import AgentResult
from bot.archive import archive_session

logger = logging.getLogger(__name__)

TRANSCRIPTS_DIR = Path("data/transcripts")
DASHBOARD_PATH = Path("data/dashboard.json")

_EMPTY_SERIES = {"1D": [], "1W": [], "1M": [], "1Y": []}


def _default_clock() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Message:
    seq: int
    agent: str
    role: str
    timestamp: str
    body: str
    payload: Any = None
    model: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "seq": self.seq,
            "agent": self.agent,
            "role": self.role,
            "timestamp": self.timestamp,
            "body": self.body,
        }
        if self.payload is not None:
            out["payload"] = self.payload
        out["model"] = self.model
        return out


@dataclass
class CostEntry:
    agent: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int
    usd: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_creation_input_tokens": self.cache_creation_input_tokens,
            "cache_read_input_tokens": self.cache_read_input_tokens,
            "usd": self.usd,
        }


class Scribe:
    def __init__(self, clock: Callable[[], datetime] = _default_clock) -> None:
        self._clock = clock
        self._messages: list[Message] = []
        self._cost_entries: list[CostEntry] = []
        self._seq = 0

    # -- recording -----------------------------------------------------

    def record(
        self,
        agent: str,
        role: str,
        body: str,
        *,
        payload: Any = None,
        model: str | None = None,
    ) -> Message:
        """Records one line of the Firm Chat. `model` is None for the four
        pure-Python agents - the dashboard renders that as a $0 badge."""
        message = Message(
            seq=self._seq,
            agent=agent,
            role=role,
            timestamp=self._clock().isoformat(),
            body=body,
            payload=payload,
            model=model,
        )
        self._messages.append(message)
        self._seq += 1
        return message

    def record_cost(self, agent: str, model: str, usage: Any) -> None:
        """Meter a call with no accompanying Firm Chat line. The one caller is
        the session orchestrator's SessionAborted handler: a FAIL_CLOSED agent
        raises rather than returning a result, but the tokens it burned before
        aborting were still billed."""
        self._cost_entries.append(
            CostEntry(
                agent=agent,
                model=model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_creation_input_tokens=usage.cache_creation_input_tokens,
                cache_read_input_tokens=usage.cache_read_input_tokens,
                usd=usage.usd,
            )
        )

    def record_agent_result(self, agent: str, role: str, body: str, result: AgentResult) -> Message:
        """Records both the Firm Chat line and the metered cost for one LLM
        call. Failed calls still meter (usually $0) - a FAIL_OPEN agent that
        burned tokens before truncating should not vanish from the cost log."""
        message = self.record(agent, role, body, payload=result.payload, model=result.model)
        self._cost_entries.append(
            CostEntry(
                agent=result.agent,
                model=result.model,
                input_tokens=result.usage.input_tokens,
                output_tokens=result.usage.output_tokens,
                cache_creation_input_tokens=result.usage.cache_creation_input_tokens,
                cache_read_input_tokens=result.usage.cache_read_input_tokens,
                usd=result.usage.usd,
            )
        )
        return message

    # -- transcript ------------------------------------------------------

    @staticmethod
    def equity_snapshot(portfolio_value: float, cash: float) -> dict[str, float]:
        cash_pct = (cash / portfolio_value * 100) if portfolio_value else 0.0
        return {"portfolio_value": portfolio_value, "cash": cash, "cash_pct": cash_pct}

    def build_transcript(
        self,
        *,
        session_id: str,
        date: str,
        session: str,
        mode: str,
        status: str,
        equity_snapshot: dict[str, float],
    ) -> dict[str, Any]:
        total_usd = sum(entry.usd for entry in self._cost_entries)
        return {
            "session_id": session_id,
            "date": date,
            "session": session,
            "mode": mode,
            "status": status,
            "messages": [m.to_dict() for m in self._messages],
            "cost": {
                "total_usd": total_usd,
                "per_call": [entry.to_dict() for entry in self._cost_entries],
            },
            "equity_snapshot": equity_snapshot,
        }

    def write_transcript(self, transcript: dict[str, Any], out_dir: Path = TRANSCRIPTS_DIR) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{transcript['session_id']}.json"
        path.write_text(json.dumps(transcript, indent=2), encoding="utf-8")
        return path

    # -- dashboard aggregate -----------------------------------------------

    def build_dashboard(
        self,
        *,
        generated_at: str,
        session_id: str,
        equity_snapshot: dict[str, float],
        top_story: dict[str, str] | None = None,
        series: dict[str, list[dict[str, Any]]] | None = None,
        holdings: list[dict[str, Any]] | None = None,
        indices: list[dict[str, Any]] | None = None,
        recent_trades: list[dict[str, Any]] | None = None,
        agents: list[dict[str, Any]] | None = None,
        verdicts: dict[str, list[Any]] | None = None,
        performance: dict[str, Any] | None = None,
        lessons: list[dict[str, Any]] | None = None,
        events: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Every collection defaults to empty/zeroed rather than fabricated -
        schemas/dashboard.json is explicit that every array may legitimately
        be empty and the UI must survive that. Phase 3+ agents supply the
        real values; this phase only has to produce a schema-valid file."""
        return {
            "generated_at": generated_at,
            "session_id": session_id,
            "top_story": top_story or {"headline": "", "subline": ""},
            "equity": {
                "portfolio_value": equity_snapshot["portfolio_value"],
                "cash_pct": equity_snapshot["cash_pct"],
                "series": series or dict(_EMPTY_SERIES),
            },
            "holdings": holdings or [],
            "indices": indices or [],
            "recent_trades": recent_trades or [],
            "agents": agents or [],
            "verdicts": verdicts or {"compliance": [], "risk": []},
            "performance": performance
            or {
                "win_rate": None,
                "profit_factor": None,
                "max_drawdown_pct": None,
                "realized_pl_usd": 0.0,
                "api_cost_month_usd": 0.0,
            },
            "lessons": lessons or [],
            "events": events or [],
        }

    def write_dashboard(self, dashboard: dict[str, Any], out_path: Path = DASHBOARD_PATH) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(dashboard, indent=2), encoding="utf-8")
        return out_path

    # -- side effects (invariant 5) -----------------------------------------

    def run_side_effects(
        self,
        *,
        dry_run: bool,
        sheets_client: Any = None,
        telegram_client: Any = None,
        archive_rows: dict[str, list[list[Any]]] | None = None,
        sheet_name: str = "Trading Bot Log",
        telegram_summary: str = "",
    ) -> None:
        """DRY_RUN=1 never writes Sheets, never posts Telegram (invariant 5).

        This is the single place invariant 5 is enforced for both destinations,
        which is why the archive is reached through here rather than from
        `bot/main.py` directly. `bot/archive.py` owns what the four worksheets
        contain and checks `dry_run` again itself - belt and braces, for the
        same reason `bot/notify.py` does.

        Never raises: Sheets and Telegram never block a session (invariant 3).
        """
        if dry_run:
            return

        if sheets_client is not None and archive_rows:
            try:
                archive_session(sheets_client, sheet_name, archive_rows, dry_run=dry_run)
            except Exception as exc:  # pragma: no cover - archive_session already fails soft
                logger.warning("[scribe] Sheets archive failed: %s", exc)

        if telegram_client is not None and telegram_summary:
            try:
                telegram_client.send_message(telegram_summary)
            except Exception as exc:
                logger.warning("[scribe] Telegram send failed: %s", exc)
