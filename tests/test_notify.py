"""Telegram: the DRY_RUN no-op, the fail-soft, and the message itself.

Three of these tests are about things that must NOT happen - a dry run must
not reach the phone, an unconfigured bot must not warn every session, a
delivery failure must not raise - so each is paired with a control proving the
happy path still posts. A notifier that silently did nothing would otherwise
pass every one of them.
"""

import pytest

from bot.notify import TelegramNotifier, format_session_summary


class _Recorder:
    """Stands in for requests.post."""

    def __init__(self, fail: bool = False, status_error: bool = False) -> None:
        self.calls: list[dict] = []
        self.fail = fail
        self.status_error = status_error

    def __call__(self, url, json=None, timeout=None):
        if self.fail:
            raise ConnectionError("simulated network failure")
        self.calls.append({"url": url, "json": json, "timeout": timeout})
        return _Response(status_error=self.status_error)


class _Response:
    def __init__(self, status_error: bool = False) -> None:
        self.status_error = status_error

    def raise_for_status(self):
        if self.status_error:
            raise RuntimeError("403 Forbidden: bot was blocked by the user")


def _notifier(post, **kwargs) -> TelegramNotifier:
    options = {"bot_token": "token", "chat_id": "42", "dry_run": False, "http_post": post}
    options.update(kwargs)
    return TelegramNotifier(
        options.pop("bot_token"), options.pop("chat_id"), **options
    )


# ---------------------------------------------------------------------------
# The gates
# ---------------------------------------------------------------------------
def test_a_dry_run_never_posts(caplog):
    """Invariant 5, enforced here as well as at the call site - 'did the dry
    run message my phone' is exactly what gets discovered in production."""
    post = _Recorder()

    assert _notifier(post, dry_run=True).send_message("hello") is False
    assert post.calls == []


def test_an_unconfigured_bot_is_not_an_error():
    """The repo has no Telegram bot until a human does the @BotFather step;
    that state must not raise and must not warn on every session."""
    post = _Recorder()

    assert _notifier(post, bot_token="").send_message("hello") is False
    assert _notifier(post, chat_id="").send_message("hello") is False
    assert post.calls == []


def test_the_control_a_configured_live_notifier_really_posts():
    """Without this, every assertion above is satisfied by a notifier that
    never posts at all."""
    post = _Recorder()

    assert _notifier(post).send_message("Aarya Capital - OPEN session") is True
    assert len(post.calls) == 1
    call = post.calls[0]
    assert call["url"] == "https://api.telegram.org/bottoken/sendMessage"
    assert call["json"]["chat_id"] == "42"
    assert call["json"]["text"] == "Aarya Capital - OPEN session"
    assert call["timeout"] == 10


@pytest.mark.parametrize("kwargs", [{"fail": True}, {"status_error": True}])
def test_a_delivery_failure_never_raises(kwargs):
    """Telegram sits in the never-blocks row of the failure table: the session
    has already written data/ by the time this runs."""
    assert _notifier(_Recorder(**kwargs)).send_message("hello") is False


def test_an_over_long_message_is_truncated_not_dropped():
    post = _Recorder()

    _notifier(post).send_message("x" * 9000)

    assert len(post.calls[0]["json"]["text"]) == 4096


# ---------------------------------------------------------------------------
# The message (PLAN.md section 6)
# ---------------------------------------------------------------------------
TRADES = [
    {"action": "BUY", "ticker": "DLO", "qty": 10, "intended_price": 15.10,
     "fill_price": 15.10, "placed": True, "realized_pl_pct": None},
    {"action": "SELL", "ticker": "NVDA", "qty": 40, "intended_price": 180.0,
     "fill_price": 181.2, "placed": True, "realized_pl_pct": 12.3},
]


def test_the_summary_carries_the_session_story_trades_equity_and_cost():
    summary = format_session_summary(
        session="open", top_story="Chips routed, book rotates defensive",
        trades=TRADES, portfolio_value=72914.0, day_pct=-0.11, cost_usd=0.07,
    )

    assert summary.startswith("Aarya Capital - OPEN session")
    assert '"Chips routed, book rotates defensive"' in summary
    assert "2 trades: BUY 10 DLO @ $15.10, SELL 40 NVDA @ $181.20 (+12.3%)" in summary
    assert "Equity $72,914 (-0.11%)" in summary
    assert "Cost $0.07" in summary


def test_a_session_that_traded_nothing_says_so():
    summary = format_session_summary(
        session="close", top_story="", trades=[], portfolio_value=1000.0,
        day_pct=0.0, cost_usd=0.05,
    )

    assert "No trades" in summary


def test_an_unplaced_order_is_not_reported_as_a_trade():
    """A dry run and a rejected order both produce blotter records. Neither is
    a trade, and the phone must not say otherwise."""
    summary = format_session_summary(
        session="open", top_story="", portfolio_value=1000.0, day_pct=None, cost_usd=0.0,
        trades=[{"action": "BUY", "ticker": "MSFT", "qty": 3, "placed": False,
                 "intended_price": 500.0, "status": "skipped_dry_run"}],
    )

    assert "No trades" in summary
    assert "MSFT" not in summary


def test_an_unknown_day_move_is_stated_rather_than_rendered_as_zero():
    """docs/LESSONS.md: a fallback that collapses to 0.0% is a more confident
    claim than no reading at all."""
    summary = format_session_summary(
        session="open", top_story="", trades=[], portfolio_value=1000.0,
        day_pct=None, cost_usd=0.01,
    )

    assert "day move unknown" in summary
    assert "0.00%" not in summary


def test_a_review_only_session_says_no_orders_were_placed():
    summary = format_session_summary(
        session="close", top_story="Late run", trades=[], portfolio_value=1000.0,
        day_pct=1.0, cost_usd=0.05, review_only=True,
    )

    assert "market was closed" in summary


@pytest.mark.parametrize("status,fragment", [
    ("aborted_cio_failure", "CIO could not produce a valid decision"),
    ("aborted_risk_failure", "risk silence is never consent"),
])
def test_an_aborted_session_says_it_aborted(status, fragment):
    summary = format_session_summary(
        session="open", top_story="", trades=[], portfolio_value=1000.0,
        day_pct=1.0, cost_usd=0.02, status=status,
    )

    assert "SESSION ABORTED" in summary
    assert fragment.lower() in summary.lower()
