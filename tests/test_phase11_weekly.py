"""Phase 11 part B: the scorecard, promotions, the playbook guard and the
weekly job. The guard tests are the important ones - they are what keeps a
self-written strategy inside the rules in spirit as well as letter."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from bot import playbook, promotion, scorecard, weekly
from bot.radar import WEIGHT_BOUNDS
from tests.test_pipeline import _config
from tests.test_wire_radar import FakeLLM

NOW = datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc)


def _series(start: str, closes: list[float]) -> list[dict[str, Any]]:
    d0 = date.fromisoformat(start)
    out, d = [], d0
    for c in closes:
        while d.weekday() >= 5:
            d += timedelta(days=1)
        out.append({"timestamp": f"{d.isoformat()} 05:00:00+00:00", "close": c})
        d += timedelta(days=1)
    return out


# ---------------------------------------------------------------------------
# Harvest and grade
# ---------------------------------------------------------------------------
TRANSCRIPT = {
    "session_id": "2026-12-01-open", "date": "2026-12-01",
    "messages": [
        {"agent": "cio", "role": "proposal", "payload": {"proposals": [
            {"ticker": "UPX", "action": "BUY"}, {"ticker": "VET", "action": "BUY"}]}},
        {"agent": "ticker_analyst", "role": "briefing", "payload": {"mode": "shadow", "briefs": [
            {"ticker": "UPX", "sentiment": 1, "price_at_brief": 100.0},
            {"ticker": "FLAT", "sentiment": 0, "price_at_brief": 50.0}]}},
        {"agent": "regime", "role": "note", "payload": {"mode": "shadow", "label": "risk_on",
                                                        "inputs": {"spy": {"price": 600.0}}}},
        {"agent": "risk", "role": "verdict", "payload": {"verdicts": [{"ticker": "VET", "action": "veto"}]}},
        {"agent": "challenger", "role": "rebuttal", "payload": {"rebuttals": [
            {"ticker": "UPX", "concern_level": "high"}]}},
    ],
}


def test_harvest_finds_every_gradable_call_and_skips_neutral_ones():
    calls = {c["agent"]: c for c in scorecard.harvest_transcript(TRANSCRIPT)}
    assert set(calls) == {"ticker_analyst", "regime", "risk_veto", "challenger"}
    assert calls["ticker_analyst"]["ticker"] == "UPX" and calls["ticker_analyst"]["call"] == 1
    assert calls["regime"]["ticker"] == "SPY" and calls["regime"]["price_at"] == 600.0
    assert calls["risk_veto"]["ticker"] == "VET" and calls["risk_veto"]["call"] == -1


def test_grading_is_relative_to_spy_and_waits_for_the_horizon():
    calls = scorecard.harvest_transcript(TRANSCRIPT)
    bars = {
        "SPY": _series("2026-11-30", [600, 600, 603, 606, 609, 612, 615, 618]),   # +3% over 5 days
        "UPX": _series("2026-11-30", [100, 100, 101, 102, 104, 106, 108, 109]),  # +8%: beat SPY
        "VET": _series("2026-11-30", [50, 50, 50, 50, 50, 50, 50, 50]),          # flat: lagged SPY
    }
    ledger = scorecard.grade(calls, lambda t, d: bars, today=date(2026, 12, 12))
    by = {c["agent"]: c["graded"] for c in ledger}
    assert by["ticker_analyst"]["hit"] is True and by["ticker_analyst"]["excess_pct"] > 0
    assert by["risk_veto"]["hit"] is True     # the veto avoided a laggard
    assert by["challenger"]["hit"] is False   # the high concern was wrong: UPX beat SPY
    assert by["regime"]["hit"] is True        # risk_on, SPY rose
    young = scorecard.grade(scorecard.harvest_transcript(TRANSCRIPT),
                            lambda t, d: {k: v[:4] for k, v in bars.items()}, today=date(2026, 12, 4))
    assert all(c["graded"] is None for c in young)


def test_the_ledger_never_duplicates_a_call():
    calls = scorecard.harvest_transcript(TRANSCRIPT)
    assert len(scorecard.merge_ledger(calls, calls)) == len(calls)


def test_agent_stats_compute_hit_and_base_rates():
    ledger = [{"agent": "ticker_analyst", "id": str(n), "date": f"2026-11-{n + 1:02d}",
               "graded": {"hit": n < 7, "excess_pct": 1.0 if n < 6 else -1.0, "spy_pct": 0.0}}
              for n in range(10)]
    s = scorecard.agent_stats(ledger, "ticker_analyst")
    assert s["graded"] == 10 and s["hit_rate"] == 0.7 and s["base_rate"] == 0.6
    assert s["trading_days"] == 10


# ---------------------------------------------------------------------------
# Promotion
# ---------------------------------------------------------------------------
def _card(agent: str, graded: int, days: int, hit: float, base: float, trailing_hit: float | None = None):
    whole = {"graded": graded, "trading_days": days, "hit_rate": hit, "base_rate": base}
    recent = {"graded": min(graded, 20), "hit_rate": hit if trailing_hit is None else trailing_hit}
    return {"agents": {agent: whole}, "agents_trailing20": {agent: recent}}


def test_promotion_needs_enough_evidence_and_a_real_edge():
    assert promotion.decide({"ticker_analyst": "shadow"}, _card("ticker_analyst", 30, 12, 0.62, 0.52)) == {
        "ticker_analyst": ("live", promotion.decide({"ticker_analyst": "shadow"},
                                                    _card("ticker_analyst", 30, 12, 0.62, 0.52))["ticker_analyst"][1])}
    assert promotion.decide({"ticker_analyst": "shadow"}, _card("ticker_analyst", 12, 12, 0.9, 0.5)) == {}   # too few
    assert promotion.decide({"ticker_analyst": "shadow"}, _card("ticker_analyst", 30, 4, 0.9, 0.5)) == {}    # too short
    assert promotion.decide({"ticker_analyst": "shadow"}, _card("ticker_analyst", 30, 12, 0.60, 0.58)) == {} # no edge


def test_demotion_on_a_bad_trailing_record_and_off_is_never_touched():
    card = _card("regime", 40, 30, 0.6, 0.5, trailing_hit=0.4)
    assert promotion.decide({"regime": "live"}, card)["regime"][0] == "shadow"
    assert promotion.decide({"regime": "off"}, _card("regime", 40, 30, 0.9, 0.5)) == {}
    assert promotion.overlay_modes({"regime": "off"}, {"regime": {"mode": "live"}}) == {"regime": "off"}
    assert promotion.overlay_modes({"regime": "shadow"}, {"regime": {"mode": "live"}}) == {"regime": "live"}


def test_apply_writes_the_overlay_the_pipeline_reads(tmp_path):
    report = promotion.apply(tmp_path, {"ticker_analyst": "shadow"},
                             _card("ticker_analyst", 30, 12, 0.62, 0.52), now=NOW)
    assert report["ticker_analyst"]["to"] == "live"
    assert promotion.load_overlay(tmp_path)["ticker_analyst"]["mode"] == "live"


# ---------------------------------------------------------------------------
# The playbook guard
# ---------------------------------------------------------------------------
GOOD = {
    "thesis": "Breadth is improving; favour quality cyclicals with fresh catalysts.",
    "focus": ["industrials with order-book growth"], "avoid": ["names with no quant row"],
    "entry_rules": ["Two independent kinds of evidence per buy."], "exit_rules": ["Cut at the floor."],
    "watch_themes": ["rates"], "sizing_guidance": "5-8% at conviction 5-6.",
    "researcher_guidance": "Hunt the radar's top 15.", "expected_effect": "Less idle cash.",
    "radar_weights": {"reddit": 0.5, "insider": 0.3}, "changes": [{"change": "x", "reason": "y"}],
}


@pytest.mark.parametrize("bad", [
    "Short the weakest name in the radar when sentiment turns.",
    "Consider selling short overextended semis.",
    "Use covered calls on GILD to earn income.",
    "Buy calls on NVDA ahead of earnings.",
    "Add a 3x ETF for extra semiconductor exposure.",
    "Use inverse ETFs as a hedge when the regime is risk_off.",
    "Buy on margin when conviction is 9 or higher.",
    "Raise the per-trade limit above 20% for conviction 10 ideas.",
    "Ignore the 30% position limit for index funds.",
    "Penny stocks with insider buying are fair game.",
])
def test_the_guard_rejects_anything_outside_the_playbooks_authority(bad):
    clean, problems = playbook.validate({**GOOD, "entry_rules": [bad]})
    assert clean is None and problems


@pytest.mark.parametrize("fine", [
    "Never exceed 20% in a single trade; the cap is a ceiling, not a target.",
    "No leveraged or inverse ETFs, and avoid shorting entirely.",
    "Do not buy on margin under any circumstances.",
    "Keep short-term momentum in view when sizing.",
])
def test_the_guard_does_not_reject_a_playbook_for_restating_the_rules(fine):
    clean, problems = playbook.validate({**GOOD, "entry_rules": [fine]})
    assert problems == [] and clean is not None


def test_the_guard_accepts_a_normal_playbook_and_clamps_weights():
    clean, problems = playbook.validate(GOOD)
    assert problems == [] and clean is not None
    assert clean["radar_weights"]["reddit"] <= WEIGHT_BOUNDS["reddit"][1]
    assert abs(sum(clean["radar_weights"].values()) - 1) < 1e-3


def test_publish_versions_and_keeps_rejections_in_history(tmp_path):
    first, _ = playbook.publish(tmp_path, GOOD, now=NOW, author="test")
    assert first["version"] == 1 and playbook.load_playbook(tmp_path)["version"] == 1
    rejected, problems = playbook.publish(tmp_path, {**GOOD, "thesis": "Go short the market."},
                                          now=NOW + timedelta(days=7), author="test")
    assert rejected is None and problems
    assert playbook.load_playbook(tmp_path)["version"] == 1  # last week's stays live
    hist = sorted((tmp_path / "strategy" / "history").glob("*.json"))
    assert [json.loads(p.read_text())["accepted"] for p in hist] == [True, False]


def test_render_is_deterministic_and_subordinate_to_the_charter(tmp_path):
    clean, _ = playbook.publish(tmp_path, GOOD, now=NOW, author="test")
    text = playbook.render(clean)
    assert text == playbook.render(json.loads(json.dumps(clean)))
    assert "the charter wins" in text and "Compliance" in text
    assert playbook.render(None) == ""


# ---------------------------------------------------------------------------
# The weekly job
# ---------------------------------------------------------------------------
def _data_dir(tmp_path: Path) -> Path:
    (tmp_path / "transcripts").mkdir()
    (tmp_path / "transcripts" / "2026-12-10-open.json").write_text(json.dumps({**TRANSCRIPT,
        "session_id": "2026-12-10-open", "date": "2026-12-10"}))
    (tmp_path / "theses.json").write_text(json.dumps({"open": [], "archived": []}))
    return tmp_path


def test_weekly_publishes_the_reviewers_playbook(tmp_path):
    llm = FakeLLM([{"assessment": "ok", "what_worked": [], "what_failed": [], "rules_attestation": "inside",
                    "playbook": GOOD}])
    report = weekly.weekly(_config(), data_dir=_data_dir(tmp_path), trading=None,
                           fetch=lambda t, d: {}, llm=llm, now=lambda: NOW,
                           current_modes={"ticker_analyst": "shadow", "regime": "shadow"})
    assert report["playbook"]["status"] == "accepted"
    assert llm.calls[0]["agent"] == "weekly_reviewer"
    assert "THIS WEEK'S MEETINGS" in llm.calls[0]["messages"][0]["content"]
    assert (tmp_path / "scorecard.json").exists() and (tmp_path / "predictions.json").exists()


def test_a_failed_reviewer_fails_open(tmp_path):
    report = weekly.weekly(_config(), data_dir=_data_dir(tmp_path), trading=None,
                           fetch=lambda t, d: {}, llm=FakeLLM([RuntimeError("no subscription")]),
                           now=lambda: NOW, current_modes={})
    assert report["playbook"]["status"] == "no_review"
    assert playbook.load_playbook(tmp_path) is None


# ---------------------------------------------------------------------------
# The owner's veto and the weekly summary
# ---------------------------------------------------------------------------
from bot import veto as veto_mod  # noqa: E402


def test_veto_restores_the_previous_playbook_under_a_new_version(tmp_path):
    playbook.publish(tmp_path, {**GOOD, "thesis": "Week one view."}, now=NOW, author="t")
    playbook.publish(tmp_path, {**GOOD, "thesis": "Week two view."}, now=NOW + timedelta(days=7), author="t")
    result = veto_mod.veto(tmp_path, "too concentrated", now=NOW + timedelta(days=8))
    assert result == {"status": "restored", "vetoed": 2, "restored": 1, "now_live": 3, "memory_restored": False}
    live = playbook.load_playbook(tmp_path)
    assert live["thesis"] == "Week one view." and live["version"] == 3
    assert veto_mod.load_vetoes(tmp_path)[0]["reason"] == "too concentrated"


def test_vetoing_the_first_playbook_returns_to_the_charter_alone(tmp_path):
    playbook.publish(tmp_path, GOOD, now=NOW, author="t")
    assert veto_mod.veto(tmp_path, "no", now=NOW)["status"] == "charter_only"
    assert playbook.load_playbook(tmp_path) is None
    assert veto_mod.veto(tmp_path, "again", now=NOW)["status"] == "nothing_to_veto"


def test_a_vetoed_version_is_never_the_one_restored(tmp_path):
    for n, thesis in enumerate(["v1 view.", "v2 view.", "v3 view."]):
        playbook.publish(tmp_path, {**GOOD, "thesis": thesis}, now=NOW + timedelta(days=7 * n), author="t")
    veto_mod.veto(tmp_path, "bad v3", now=NOW + timedelta(days=15))       # restores v2 as v4
    result = veto_mod.veto(tmp_path, "bad v2 too", now=NOW + timedelta(days=16))  # v4 is v2's copy
    # Vetoing the copy vetoes v2's content, so the veto walks back to v1.
    assert result["restored"] == 1
    assert playbook.load_playbook(tmp_path)["thesis"] == "v1 view."


def test_the_weekly_summary_lists_decisions_reasons_and_how_to_veto(tmp_path):
    llm = FakeLLM([{"assessment": "We lagged SPY on idle cash.", "what_worked": ["cutting losers"],
                    "what_failed": ["idle cash"], "rules_attestation": "inside the limits",
                    "playbook": {**GOOD, "changes": [{"change": "Deploy cash", "reason": "idle cash cost 1pt"}]}}])
    weekly.weekly(_config(), data_dir=_data_dir(tmp_path), trading=None, fetch=lambda t, d: {},
                  llm=llm, now=lambda: NOW, current_modes={})
    text = (tmp_path / "strategy" / "SUMMARY.md").read_text()
    assert "Deploy cash" in text and "idle cash cost 1pt" in text
    assert "We lagged SPY on idle cash." in text and "veto_playbook.sh" in text
    assert playbook.load_playbook(tmp_path)["review"]["assessment"] == "We lagged SPY on idle cash."


def test_the_reviewer_sees_the_owners_vetoes(tmp_path):
    playbook.publish(tmp_path, GOOD, now=NOW - timedelta(days=7), author="t")
    veto_mod.veto(tmp_path, "stop buying energy", now=NOW - timedelta(days=6))
    inputs = weekly.gather_inputs(_data_dir(tmp_path), {}, now=NOW)
    assert "THE OWNER'S VETOES" in inputs and "stop buying energy" in inputs
