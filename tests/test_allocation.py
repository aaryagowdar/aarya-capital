"""Phase 12: sleeves, guard rails, drawdown brake (bot/allocation.py)."""

from __future__ import annotations

import json
from pathlib import Path

from bot.allocation import (
    SEED,
    SLEEVES,
    actual_weights,
    brake_state,
    clamp_targets,
    compute_state,
    current_targets,
    load_brake,
    peak_equity,
    render,
    review_by,
    write_brake,
)

PORTFOLIO = {
    "portfolio_value": 100000.0,
    "cash": 10000.0,
    "holdings": [
        {"ticker": "SPY", "current_value": 40000.0, "quantity": 50},
        {"ticker": "JNJ", "current_value": 20000.0, "quantity": 70},
        {"ticker": "XLE", "current_value": 30000.0, "quantity": 400},
    ],
}
THESES = {
    "open": [
        {"ticker": "SPY", "sleeve": "core", "horizon": "years"},
        {"ticker": "JNJ", "sleeve": "dividend", "horizon": "years"},
        {"ticker": "XLE", "sleeve": "tactical", "horizon": "weeks"},
    ],
    "archived": [],
}


def _targets(t: dict) -> dict:
    return {s: t[s]["target_pct"] for s in SLEEVES}


def test_no_playbook_allocation_falls_back_to_seed(tmp_path):
    t = current_targets(None, tmp_path)
    assert _targets(t) == {"core": 40, "dividend": 20, "safe": 15, "tactical": 15, "speculative": 10}


def test_seed_file_wins_over_builtin_seed(tmp_path):
    seed = {s: dict(SEED[s]) for s in SLEEVES}
    seed["core"]["target_pct"] = 35
    seed["safe"]["target_pct"] = 20
    (tmp_path / "strategy").mkdir()
    (tmp_path / "strategy" / "allocation_seed.json").write_text(json.dumps(seed))
    assert current_targets(None, tmp_path)["core"]["target_pct"] == 35


def test_playbook_allocation_wins(tmp_path):
    alloc = {s: dict(SEED[s]) for s in SLEEVES}
    alloc["core"]["target_pct"] = 45
    alloc["tactical"]["target_pct"] = 10
    assert current_targets({"allocation": alloc}, tmp_path)["core"]["target_pct"] == 45


def test_step_limit_clamps_each_sleeve():
    new, notes = clamp_targets({"core": {"target_pct": 60}, "speculative": {"target_pct": 0}}, SEED, step=5)
    assert new["core"]["target_pct"] == 45.0
    assert any(n.startswith("core") for n in notes)


def test_switch_step_allows_20():
    new, _ = clamp_targets(
        {"core": {"target_pct": 60}, "tactical": {"target_pct": 0}, "safe": {"target_pct": 0}}, SEED, step=20
    )
    assert new["core"]["target_pct"] == 60.0


def test_rails_speculative_cap_and_steady_floor():
    prev = {**SEED, "speculative": {**SEED["speculative"], "target_pct": 20}}
    new, notes = clamp_targets(
        {"speculative": {"target_pct": 35}, "core": {"target_pct": 0},
         "dividend": {"target_pct": 0}, "safe": {"target_pct": 0}},
        prev, step=100,
    )
    assert new["speculative"]["target_pct"] <= 20
    assert new["core"]["target_pct"] + new["dividend"]["target_pct"] + new["safe"]["target_pct"] >= 40
    assert notes


def test_garbage_targets_normalise_to_100():
    new, _ = clamp_targets(
        {"core": {"target_pct": float("nan")}, "dividend": {"target_pct": -5},
         "safe": {"target_pct": "x", "min_pct": 30, "max_pct": 10}},
        SEED, step=5,
    )
    assert abs(sum(new[s]["target_pct"] for s in SLEEVES) - 100) < 0.05
    for s in SLEEVES:
        assert new[s]["min_pct"] <= new[s]["target_pct"] <= new[s]["max_pct"]
    assert new["speculative"]["max_pct"] <= 20


def test_untagged_holding_is_tactical_and_cash_beyond_buffer_is_idle():
    portfolio = {"portfolio_value": 100000, "cash": 20000,
                 "holdings": [{"ticker": "XYZ", "current_value": 80000, "quantity": 1}]}
    a = actual_weights(portfolio, {"open": [], "archived": []})
    assert a["sleeves"]["tactical"]["pct"] == 80.0
    assert a["sleeves"]["tactical"]["tickers"] == ["XYZ"]
    assert a["sleeves"]["safe"]["pct"] == 3.0
    assert a["idle_cash_pct"] == 17.0


def test_brake_hysteresis():
    assert brake_state(84, 100, False)["on"] is True
    assert brake_state(88, 100, True)["on"] is True
    assert brake_state(91, 100, True)["on"] is False
    assert brake_state(88, 100, False)["on"] is False


def test_brake_with_no_peak_is_off():
    assert brake_state(100, 0, True)["on"] is False


def _transcript(dirpath: Path, stem: str, pv: float) -> None:
    dirpath.mkdir(parents=True, exist_ok=True)
    (dirpath / f"{stem}.json").write_text(json.dumps({"equity_snapshot": {"portfolio_value": pv}}))


def test_peak_reads_era_transcripts_only(tmp_path):
    _transcript(tmp_path, "2026-11-20-open", 200000)
    _transcript(tmp_path, "2026-12-01-open", 105000)
    (tmp_path / "2026-12-02-open.json").write_text("{not json")
    assert peak_equity(tmp_path, 103000) == 105000
    assert peak_equity(tmp_path, 110000) == 110000


def test_brake_file_roundtrip_and_missing_is_off(tmp_path):
    assert load_brake(tmp_path)["on"] is False
    write_brake(tmp_path, {"on": True, "drawdown_pct": -16.0, "peak": 100.0}, date="2026-12-04")
    b = load_brake(tmp_path)
    assert b["on"] is True and b["on_dates"] == ["2026-12-04"]


def test_compute_state_and_render_are_deterministic(tmp_path):
    state = compute_state(PORTFOLIO, THESES, None, tmp_path)
    assert state["actual"]["sleeves"]["core"]["pct"] == 40.0
    text = render(state, [{"ticker": "XLE", "review_by": "2026-12-01", "stale": False}])
    assert text == render(state, [{"ticker": "XLE", "review_by": "2026-12-01", "stale": False}])
    assert "brake at -15%" in text
    assert "idle cash" in text
    assert "REVIEW DUE" in text


def test_review_by_offsets():
    assert review_by("2026-12-01", "weeks") == "2026-12-15"
    assert review_by("2026-12-01", "months") == "2027-01-31"
    assert review_by("2026-12-01", "years") == "2027-06-02"
    assert review_by("2026-12-01", "bogus") == "2026-12-15"


def test_normalising_never_breaks_the_step_limit():
    """Review I1: a proposal that doesn't sum to 100 must not lurch any sleeve."""
    for proposal in ({"core": 45, "dividend": 25, "safe": 20, "tactical": 20, "speculative": 15},
                     {"core": 35, "dividend": 15, "safe": 10, "tactical": 10, "speculative": 5}):
        new, _ = clamp_targets({s: {"target_pct": v} for s, v in proposal.items()}, SEED, step=5)
        assert abs(sum(new[s]["target_pct"] for s in SLEEVES) - 100) < 0.05
        for s in SLEEVES:
            assert abs(new[s]["target_pct"] - SEED[s]["target_pct"]) <= 5.0 + 1e-9, (proposal, s, new[s])
