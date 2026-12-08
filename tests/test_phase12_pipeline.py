"""Phase 12 in the meeting: allocation and beliefs reach the shared block, the
brake reaches Compliance, retags are applied - and invariant 2 still holds."""

from __future__ import annotations

import json
from pathlib import Path

from bot import beliefs as beliefs_mod
from bot.agents.scribe import Scribe
from bot.main import build_clients, run_session
from bot.pipeline import Meeting, gather_session_data
from bot.theses import write_theses
from tests.test_pipeline import _config, _now


def _beliefs(data_dir: Path) -> None:
    beliefs_mod.save(data_dir, {"live": [{"id": "B1", "belief": "Post-earnings pops on weak trends lose money.",
                                          "evidence": ["L3"], "confidence": "high", "since": "2026-12-01",
                                          "last_confirmed": "2026-12-01"}], "retired": []})


def _brake_history(data_dir: Path, peak: float) -> None:
    d = data_dir / "transcripts"
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-12-01-open.json").write_text(json.dumps({"equity_snapshot": {"portfolio_value": peak}}))


def _gather(session_dir, tmp_path, session="open"):
    config = _config()
    clients = build_clients(config, session_dir)
    return config, clients, gather_session_data(clients, config, session, now=_now, data_dir=tmp_path)


def test_shared_block_has_allocation_and_beliefs_sections(session_dir, tmp_path):
    _beliefs(tmp_path)
    _, _, data = _gather(session_dir, tmp_path)
    block = data.shared_block
    charter = block.index("=== STRATEGY CHARTER")
    learned = block.index("=== WHAT THIS FIRM HAS LEARNED")
    playbook = block.index("=== THE FIRM'S CURRENT PLAYBOOK")
    alloc = block.index("=== THE FIRM'S ALLOCATION")
    assert charter < learned < playbook < alloc < block.index("=== THE AARYA CAPITAL HANDBOOK")
    assert "Post-earnings pops" in block
    assert "the owner's starting split" in block and "tactical" in block


def test_empty_beliefs_say_so(session_dir, tmp_path):
    _, _, data = _gather(session_dir, tmp_path)
    assert "No beliefs yet" in data.shared_block


def test_shared_block_byte_identical_across_two_builds(session_dir, tmp_path):
    _beliefs(tmp_path)
    _, _, a = _gather(session_dir, tmp_path)
    _, _, b = _gather(session_dir, tmp_path)
    assert a.shared_block == b.shared_block


def test_brake_on_reaches_compliance(session_dir, tmp_path):
    _brake_history(tmp_path, peak=10_000_000.0)
    config, clients, data = _gather(session_dir, tmp_path)
    assert data.allocation["brake"]["on"] is True
    clients.llm.set_response("cio_orders", {
        "orders": [{"action": "BUY", "ticker": "MSFT", "alloc_pct": 2.0, "responds_to": "t",
                    "sleeve": "tactical", "horizon": "weeks"}],
        "rationale": "r", "retags": []})
    clients.llm.set_response("risk", {"regime": "neutral", "verdicts": [
        {"ticker": "MSFT", "action": "approve", "adjusted_alloc": 2.0, "reason": "fine"}]})
    result = Meeting(data, clients, config, Scribe(clock=_now), clock=_now, sleep=lambda _s: None).run()
    (check,) = [c for c in result.compliance.checks if c.ticker == "MSFT"]
    assert not check.approved and check.rule_cited == 8


def test_brake_off_control_lets_the_same_buy_through(session_dir, tmp_path):
    config, clients, data = _gather(session_dir, tmp_path)
    assert data.allocation["brake"]["on"] is False
    clients.llm.set_response("cio_orders", {
        "orders": [{"action": "BUY", "ticker": "MSFT", "alloc_pct": 2.0, "responds_to": "t",
                    "sleeve": "tactical", "horizon": "weeks"}],
        "rationale": "r", "retags": []})
    clients.llm.set_response("risk", {"regime": "neutral", "verdicts": [
        {"ticker": "MSFT", "action": "approve", "adjusted_alloc": 2.0, "reason": "fine"}]})
    result = Meeting(data, clients, config, Scribe(clock=_now), clock=_now, sleep=lambda _s: None).run()
    (check,) = [c for c in result.compliance.checks if c.ticker == "MSFT"]
    # Past rule 8 to the next gate (the fixture broker cannot name assets, so rule 7).
    assert check.rule_cited == 7


def test_retags_applied_on_open_session(session_dir, tmp_path):
    write_theses(tmp_path / "theses.json", {"open": [{
        "ticker": "GILD", "opened_date": "2026-08-01", "entry_price": 100.0, "thesis": "t",
        "invalidation": "below $1", "conviction": 5, "challenger_concern": None,
        "invalidation_triggered": None}], "archived": []}, persist=True, now=_now)
    config, clients, data = _gather(session_dir, tmp_path)
    clients.llm.set_response("cio_orders", {"orders": [], "rationale": "r", "retags": [
        {"ticker": "GILD", "sleeve": "core", "horizon": "years", "reason": "graduated"}]})
    result = Meeting(data, clients, config, Scribe(clock=_now), clock=_now, sleep=lambda _s: None).run()
    (gild,) = [t for t in result.theses["open"] if t["ticker"] == "GILD"]
    assert gild["sleeve"] == "core" and gild["retag_history"][0]["reason"] == "graduated"


def test_main_writes_brake_and_allocation_state_in_dry_run(session_dir, tmp_path):
    config = _config()
    run_session(config, "open", build_clients(config, session_dir), now=_now, data_dir=tmp_path,
                sleep=lambda _s: None)
    brake = json.loads((tmp_path / "strategy" / "brake.json").read_text())
    state = json.loads((tmp_path / "strategy" / "allocation_state.json").read_text())
    assert brake["on"] is False and "as_of" in brake
    assert set(state["targets"]) == {"core", "dividend", "safe", "tactical", "speculative"}
    assert state["as_of"]


def test_fixture_run_does_not_write_brake_memory(session_dir, tmp_path):
    config = _config()
    run_session(config, "open", build_clients(config, session_dir), now=_now, data_dir=tmp_path,
                sleep=lambda _s: None, memory_writes=False)
    assert not (tmp_path / "strategy" / "brake.json").exists()


def test_default_data_dir_never_sees_the_live_brake(session_dir):
    """conftest pins Phase 12 state off for the real data/ dir."""
    config = _config()
    data = gather_session_data(build_clients(config, session_dir), config, "open", now=_now)
    assert data.allocation["brake"]["on"] is False and data.beliefs == []


def _cio_proposal_text(clients) -> str:
    calls = [c for c in clients.llm.calls if c.get("agent") == "cio_proposals"]
    return json.dumps(calls[0]["messages"])


def test_safe_sleeve_etfs_get_quant_rows_at_the_open(session_dir, tmp_path):
    """Live run 2026-12-03: the CIO could not fill the safe sleeve because no
    T-bill ETF ever had a quant row ('no buy without one')."""
    config, clients, data = _gather(session_dir, tmp_path)
    Meeting(data, clients, config, Scribe(clock=_now), clock=_now, sleep=lambda _s: None).run()
    assert "SGOV" in _cio_proposal_text(clients)


def test_safe_sleeve_etfs_get_quant_rows_at_the_close(session_dir, tmp_path):
    config, clients, data = _gather(session_dir, tmp_path, session="close")
    Meeting(data, clients, config, Scribe(clock=_now), clock=_now, sleep=lambda _s: None).run()
    assert "SGOV" in _cio_proposal_text(clients)


def test_safe_tickers_come_from_the_allowlist():
    """M3: one source of truth for the safe ETFs."""
    from bot import allocation, pipeline
    from bot.agents import compliance

    assert set(pipeline.SAFE_TICKERS) == allocation.SAFE_ALLOWLIST
    assert pipeline.SAFE_TICKERS == allocation.SAFE_ORDER
    assert ", ".join(allocation.SAFE_ORDER) in compliance.RULE8_SAFE


def test_fixture_run_does_not_write_allocation_state(session_dir, tmp_path):
    """M5: a fixture run must not feed fixture sleeves to Saturday's Reviewer."""
    config = _config()
    run_session(config, "open", build_clients(config, session_dir), now=_now, data_dir=tmp_path,
                sleep=lambda _s: None, memory_writes=False)
    assert not (tmp_path / "strategy" / "allocation_state.json").exists()
