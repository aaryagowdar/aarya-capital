"""Telegram - one message per session, and nothing else (PLAN.md section 6).

There is no SDK here on purpose: the Bot API is a single `requests.post` to
`api.telegram.org`, and pulling in a library to make one HTTP call would add a
dependency whose failure modes we would then have to learn.

Three rules, in the order they bite:

**It never blocks a session.** Telegram sits in the same row of the failure
table as Sheets and the Grader (invariant 3): a delivery error is a `[warn]`
and the run continues. `send_message` returns a bool and raises nothing, ever
- the session has already written `data/` by the time this is called, and a
push notification is not worth losing that.

**It is a no-op under DRY_RUN** (invariant 5), checked here rather than only
at the call site, because "did the dry run message my phone" is exactly the
kind of thing that gets discovered in production.

**An unconfigured bot is not an error.** No token or no chat id means the
firm simply has no Telegram wired up yet - that is the state of the repo until
a human does the @BotFather step (CLAUDE.md's what-requires-a-human list), and
it must not print a warning on every session until then.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Sequence

import requests

logger = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org"
TIMEOUT_SECONDS = 10

# Telegram rejects anything longer; a session summary is nowhere near this,
# but a truncated message beats a dropped one if a thesis ever leaks in.
MAX_MESSAGE_CHARS = 4096


class TelegramNotifier:
    """Implements the one method the Scribe calls: `send_message(text)`."""

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        *,
        dry_run: bool = True,
        http_post: Callable[..., Any] = requests.post,
    ) -> None:
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.dry_run = dry_run
        self.http_post = http_post

    @property
    def configured(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def send_message(self, text: str) -> bool:
        """True only if Telegram accepted the message. Never raises."""
        if self.dry_run:
            logger.info("[notify] DRY_RUN: not posting to Telegram. Message would be: %s", text)
            return False
        if not self.configured:
            logger.info("[notify] no Telegram bot token or chat id configured; skipping.")
            return False
        if not text.strip():
            return False

        try:
            response = self.http_post(
                f"{TELEGRAM_API}/bot{self.bot_token}/sendMessage",
                json={
                    "chat_id": self.chat_id,
                    "text": text[:MAX_MESSAGE_CHARS],
                    "disable_web_page_preview": True,
                },
                timeout=TIMEOUT_SECONDS,
            )
            response.raise_for_status()
        except Exception as exc:
            logger.warning("[warn] Telegram send failed: %s", exc)
            return False

        logger.info("[notify] session summary posted to Telegram.")
        return True


def format_session_summary(
    *,
    session: str,
    top_story: str,
    trades: Sequence[dict[str, Any]],
    portfolio_value: float,
    day_pct: float | None,
    cost_usd: float,
    review_only: bool = False,
    status: str = "completed",
) -> str:
    """One line per PLAN.md section 6, in the firm's own voice.

        Aarya Capital - OPEN session · "Chips routed, book rotates defensive"
        · 2 trades: BUY 10 DLO @ $15.10, SELL 40 NVDA · Equity $72,914 (-0.11%)
        · Cost $0.07

    Every part states what actually happened. An aborted session says it
    aborted, a review-only run says no orders were placed, and an unknown day
    move renders as "unknown" rather than as 0.00% - a fallback that collapses
    to zero is a more confident claim than no reading at all.
    """
    parts = [f"Aarya Capital - {session.upper()} session"]

    story = (top_story or "").strip()
    if story:
        parts.append(f'"{story}"')

    if status != "completed":
        parts.append("SESSION ABORTED - no orders placed. " + _abort_reason(status))
    elif review_only:
        parts.append("Review-only: the market was closed, so no orders were placed.")

    parts.append(_trades_phrase(trades))

    equity = f"Equity ${portfolio_value:,.0f}"
    equity += f" ({day_pct:+.2f}%)" if day_pct is not None else " (day move unknown)"
    parts.append(equity)

    parts.append(f"Cost ${cost_usd:,.2f}")
    return " · ".join(parts)


def _abort_reason(status: str) -> str:
    return {
        "aborted_cio_failure": "The CIO could not produce a valid decision and fails closed.",
        "aborted_risk_failure": "The Risk Manager did not answer, and risk silence is never consent.",
    }.get(status, "A fail-closed agent could not answer.")


def _trades_phrase(trades: Sequence[dict[str, Any]]) -> str:
    placed = [t for t in trades if t.get("placed")]
    if not placed:
        return "No trades"

    described = []
    for trade in placed:
        price = trade.get("fill_price") or trade.get("intended_price")
        line = f"{trade.get('action')} {trade.get('qty')} {trade.get('ticker')}"
        if isinstance(price, (int, float)):
            line += f" @ ${price:,.2f}"
        realized = trade.get("realized_pl_pct")
        if isinstance(realized, (int, float)):
            line += f" ({realized:+.1f}%)"
        described.append(line)

    return f"{len(placed)} trade{'s' if len(placed) != 1 else ''}: " + ", ".join(described)
