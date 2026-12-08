"""Phase 10 advisory agents: the regime label and the ticker analysts.

The property that matters most is the shadow guarantee - a shadow agent runs
and is recorded, but nothing it says reaches the CIO. Per docs/LESSONS.md a
filter is only tested by an input it must throw away, so every shadow test
has a live-mode control proving the same output DOES arrive when promoted.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from bot.agents.scribe import Scribe
from bot.agents.ticker_analyst import MAX_TICKERS, coverage, ticker_evidence
from bot.config import Config
from bot.main import build_clients
from bot.pipeline import ADVISORY_AGENTS, Meeting, gather_session_data, load_modes
from bot.regime import SECTOR_ETFS, compute_regime

MOMENT = datetime(2026, 8, 13, 13, 35, tzinfo=timezone.utc)
ALL_OFF = {name: "off" for name in ADVISORY_AGENTS}


def _config() -> Config:
    return Config(
        alpaca_api_key="", alpaca_secret_key="", anthropic_api_key="", quiver_api_key="",
        google_service_account_json="", google_sheet_name="Trading Bot Log",
        telegram_bot_token="", telegram_chat_id="", dry_run=True,
    )


def _run(session_dir, session="open", data_dir=Path("/nonexistent"), **modes):
    config = _config()
    clients = build_clients(config, session_dir)
    data = gather_session_data(
        clients, config, session, now=lambda: MOMENT, data_dir=data_dir,
        modes={**ALL_OFF, **modes},
    )
    scribe = Scribe(clock=lambda: MOMENT)
    result = Meeting(data, clients, config, scribe, clock=lambda: MOMENT, sleep=lambda _s: None).run()
    return data, result, scribe, clients


def _series(start: float, step: float, n: int = 60) -> list[dict]:
    first = date(2026, 5, 1)
    return [
        {"timestamp": datetime.combine(first + timedelta(days=i), datetime.min.time(), timezone.utc),
         "close": start + step * i}
        for i in range(n)
    ]


AS_OF = date(2026, 5, 1) + timedelta(days=60)


# ---------------------------------------------------------------------------
# Regime arithmetic
# ---------------------------------------------------------------------------
def test_a_broad_uptrend_with_falling_volatility_is_risk_on():
    bars = {"SPY": _series(400, 1), "QQQ": _series(300, 1), "VIXY": _series(30, -0.5)}
    bars.update({s: _series(50, 0.2) for s in SECTOR_ETFS})
    regime = compute_regime(bars, {}, AS_OF)
    assert regime["label"] == "risk_on"
    assert regime["scores"] == {"spy_trend": 1, "qqq_trend": 1, "breadth": 1, "volatility": 1}


def test_a_broad_downtrend_with_a_volatility_spike_is_risk_off():
    vixy = _series(20, 0)
    for bar in vixy[-3:]:
        bar["close"] = 24.0  # +20% in a week: a genuine stress spike
    bars = {"SPY": _series(500, -1), "QQQ": _series(400, -1), "VIXY": vixy}
    bars.update({s: _series(80, -0.2) for s in SECTOR_ETFS})
    regime = compute_regime(bars, {}, AS_OF)
    assert regime["label"] == "risk_off"
    assert regime["score"] == -4


def test_missing_inputs_are_none_and_score_nothing_never_zero_percent():
    regime = compute_regime({"SPY": _series(400, 1)}, {}, AS_OF)
    assert regime["inputs"]["vixy_5d_pct"] is None
    assert regime["inputs"]["sector_breadth_pct"] is None
    assert regime["inputs"]["qqq"] is None
    assert regime["scores"]["volatility"] == 0 and regime["scores"]["breadth"] == 0
    # One positive input alone is inside the dead band.
    assert regime["label"] == "neutral"


def test_no_spy_means_no_regime_at_all():
    assert compute_regime({"QQQ": _series(300, 1)}, {}, AS_OF) == {}
    assert compute_regime({}, {}, AS_OF) == {}


def test_the_in_progress_bar_is_not_treated_as_a_close():
    """Alpaca serves today's partial bar during market hours (LESSONS)."""
    bars = {"SPY": _series(400, 1, n=61)}  # the 61st bar is dated AS_OF itself
    bars["SPY"][-1]["close"] = 1.0  # a crash that has not closed yet
    regime = compute_regime(bars, {}, AS_OF)
    assert regime["inputs"]["spy"]["above_ma20"] is True


# ---------------------------------------------------------------------------
# The shadow guarantee - regime
# ---------------------------------------------------------------------------
def test_a_shadow_regime_is_recorded_but_never_enters_the_shared_block(session_dir):
    data, _, scribe, _ = _run(session_dir, regime="shadow")
    assert data.regime, "the fixture has SPY bars, so there must be a reading"
    assert "MARKET REGIME" not in data.shared_block
    recorded = [m for m in scribe._messages if m.agent == "regime"]
    assert len(recorded) == 1 and recorded[0].payload["mode"] == "shadow"


def test_a_live_regime_enters_the_shared_block(session_dir):
    data, _, _, _ = _run(session_dir, regime="live")
    assert "MARKET REGIME (DETERMINISTIC)" in data.shared_block


def test_an_off_regime_does_nothing(session_dir):
    data, _, scribe, _ = _run(session_dir)
    assert data.regime == {}
    assert not [m for m in scribe._messages if m.agent == "regime"]


# ---------------------------------------------------------------------------
# The shadow guarantee - ticker analysts
# ---------------------------------------------------------------------------
def _cio_proposal_text(clients) -> str:
    return clients.llm.calls_for("cio_proposals")[0]["messages"][0]["content"]


def test_shadow_analysts_run_after_the_orders_and_the_cio_never_sees_them(session_dir):
    _, result, scribe, clients = _run(session_dir, ticker_analyst="shadow")
    agents = [c["agent"] for c in clients.llm.calls]
    assert "ticker_analyst" in agents
    assert agents.index("ticker_analyst") > agents.index("cio_orders")
    assert "TICKER ANALYST BRIEFS" not in _cio_proposal_text(clients)

    recorded = [m for m in scribe._messages if m.agent == "ticker_analyst"]
    assert len(recorded) == 1
    briefs = recorded[0].payload["briefs"]
    assert briefs and all("price_at_brief" in b for b in briefs)
    assert result.status == "completed"


def test_live_analysts_run_before_the_cio_and_reach_its_message(session_dir):
    _, _, _, clients = _run(session_dir, ticker_analyst="live")
    agents = [c["agent"] for c in clients.llm.calls]
    assert agents.index("ticker_analyst") < agents.index("cio_proposals")
    assert "TICKER ANALYST BRIEFS" in _cio_proposal_text(clients)


def test_analysts_share_the_byte_identical_block(session_dir):
    data, _, _, clients = _run(session_dir, ticker_analyst="shadow")
    systems = {c["system"][0]["text"] for c in clients.llm.calls}
    assert systems == {data.shared_block}


def test_failing_analysts_never_change_the_orders(session_dir):
    _, baseline, _, _ = _run(session_dir)

    config = _config()
    clients = build_clients(config, session_dir)
    clients.llm.raise_on("ticker_analyst")
    data = gather_session_data(
        clients, config, "open", now=lambda: MOMENT, data_dir=Path("/nonexistent"),
        modes={**ALL_OFF, "ticker_analyst": "live"},
    )
    result = Meeting(data, clients, config, Scribe(clock=lambda: MOMENT),
                     clock=lambda: MOMENT, sleep=lambda _s: None).run()
    assert result.status == "completed"
    assert [(o.ticker, o.qty) for o in result.orders] == [(o.ticker, o.qty) for o in baseline.orders]


def test_the_ticker_analyst_is_never_called_when_off(session_dir):
    _, _, _, clients = _run(session_dir)
    assert not clients.llm.calls_for("ticker_analyst")


# ---------------------------------------------------------------------------
# The shadow guarantee - monitor alerts
# ---------------------------------------------------------------------------
def _alerts_dir(tmp_path):
    alerts = [
        {"key": "a", "date": "2026-08-13", "time": "t", "ticker": "TODAY", "kind": "drawdown", "message": "TODAY is down"},
        {"key": "b", "date": "2026-08-12", "time": "t", "ticker": "STALE", "kind": "drawdown", "message": "STALE is down"},
    ]
    (tmp_path / "alerts.json").write_text(json.dumps({"alerts": alerts}), encoding="utf-8")
    return tmp_path


def test_shadow_monitor_alerts_never_enter_the_shared_block(session_dir, tmp_path):
    data, _, _, _ = _run(session_dir, data_dir=_alerts_dir(tmp_path), monitor="shadow")
    assert "TODAY is down" not in data.shared_block


def test_live_monitor_alerts_enter_the_block_and_only_todays(session_dir, tmp_path):
    data, _, _, _ = _run(session_dir, data_dir=_alerts_dir(tmp_path), monitor="live")
    assert "TODAY is down" in data.shared_block
    assert "STALE is down" not in data.shared_block


# ---------------------------------------------------------------------------
# Coverage and evidence
# ---------------------------------------------------------------------------
def test_coverage_puts_the_book_first_dedupes_and_caps():
    held = ["msft", "NVDA"]
    candidates = ["NVDA"] + [f"T{i}" for i in range(20)]
    tickers = coverage(held, candidates)
    assert tickers[:2] == ["MSFT", "NVDA"]
    assert len(tickers) == MAX_TICKERS and len(set(tickers)) == MAX_TICKERS


def test_evidence_contains_only_the_named_ticker():
    news = [
        {"headline": "MSFT beats", "symbols": ["MSFT"]},
        {"headline": "NVDA misses", "symbols": ["NVDA"]},
    ]
    evidence = ticker_evidence(
        "MSFT", news=news,
        quant_rows=[{"ticker": "NVDA", "day_pct": 1.0}, {"ticker": "MSFT", "day_pct": 2.0}],
        fundamentals={"NVDA": {"pe": 50}}, earnings={"NVDA": "2026-08-20"},
        congress=[{"ticker": "NVDA"}], insiders=[{"ticker": "NVDA"}],
        researcher_payload={"candidates": [{"ticker": "NVDA", "catalyst": "x"}]}, held=True,
    )
    assert [h["headline"] for h in evidence["headlines"]] == ["MSFT beats"]
    assert evidence["quant_row"]["ticker"] == "MSFT"
    assert evidence["congress_trades"] == [] and evidence["insider_filings"] == []
    # Absence is stated, never an empty field that reads as "nothing happened".
    assert isinstance(evidence["fundamentals"], str)
    assert isinstance(evidence["earnings_date"], str)
    assert isinstance(evidence["researcher_catalyst"], str)


# ---------------------------------------------------------------------------
# The committed table
# ---------------------------------------------------------------------------
@pytest.mark.committed_modes
def test_no_advisory_agent_is_committed_live_without_evidence():
    """New agents start in shadow. Promotion is the weekly scorecard's job;
    if this fails, check that the promotion carried its evidence."""
    modes = load_modes()
    assert set(modes) == set(ADVISORY_AGENTS)
    assert all(mode in {"off", "shadow"} for mode in modes.values()), modes
