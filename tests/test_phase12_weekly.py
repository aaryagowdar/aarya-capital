"""Phase 12 weekly: per-sleeve scorecard, the strategy switch, and the review
that writes allocation, journal, beliefs and wishlist."""

from __future__ import annotations

from datetime import date, timedelta

from bot.allocation import switch_armed
from bot.scorecard import sleeve_stats

SPY = [("2026-12-01", 100.0), ("2026-12-02", 101.0), ("2026-12-03", 102.0), ("2026-12-04", 104.0)]


def _open(ticker, sleeve, opened, entry):
    return {"ticker": ticker, "sleeve": sleeve, "opened_date": opened, "entry_price": entry}


def test_sleeve_stats_insufficient_under_3():
    theses = {"open": [_open("SPY", "core", "2026-12-01", 100.0)], "archived": []}
    s = sleeve_stats(theses, {"SPY": 104.0}, SPY, since="2026-11-30")
    assert s["core"]["status"] == "insufficient_data" and s["core"]["positions"] == 1
    assert s["core"]["return_pct"] == 4.0 and s["core"]["price_only"] is True
    assert s["safe"]["positions"] == 0 and s["safe"]["return_pct"] is None


def test_sleeve_stats_excess_vs_spy():
    theses = {
        "open": [_open("A", "core", "2026-12-01", 100.0), _open("B", "core", "2026-12-02", 50.0)],
        "archived": [{"ticker": "C", "sleeve": "core", "opened_date": "2026-12-01", "closed_date": "2026-12-03",
                      "entry_price": 10.0, "realized_pl_pct": -10.0}],
    }
    s = sleeve_stats(theses, {"A": 110.0, "B": 50.0}, SPY, since="2026-11-30")["core"]
    assert s["status"] == "ok" and s["positions"] == 3
    # A +10 vs SPY +4 (from 12-01); B 0 vs SPY +2.97 (from 12-02); C -10 vs SPY +2 (12-01 -> 12-03).
    assert s["return_pct"] == 0.0
    assert s["excess_pct"] == round(0.0 - (4.0 + (104 / 101 - 1) * 100 + 2.0) / 3, 2)


def _equity(days: int, today: date) -> list[dict]:
    return [{"date": (today - timedelta(days=d)).isoformat(), "equity": 100.0} for d in range(days, -1, -1)]


TODAY = date(2027, 1, 20)


def _card(excess: float) -> dict:
    return {"firm": {"trailing42": {"excess_pct": excess}}}


def test_switch_lag_trigger_needs_42_days_of_data():
    armed, why = switch_armed(_card(-5.0), _equity(20, TODAY), {"entries": []}, {"on_dates": []},
                              last_review="2027-01-13", today=TODAY)
    assert armed is False
    armed, why = switch_armed(_card(-5.0), _equity(45, TODAY), {"entries": []}, {"on_dates": []},
                              last_review="2027-01-13", today=TODAY)
    assert armed is True and any("SPY" in w for w in why)


def test_switch_two_failed_hypotheses():
    j = {"entries": [{"id": "H1", "status": "failed", "closed": "2027-01-10"},
                     {"id": "H2", "status": "failed", "closed": "2027-01-15"}]}
    armed, why = switch_armed(_card(0.0), _equity(10, TODAY), j, {"on_dates": []},
                              last_review="2027-01-13", today=TODAY)
    assert armed is True and any("hypotheses" in w for w in why)


def test_switch_brake_on_since_last_review():
    armed, why = switch_armed(_card(0.0), _equity(10, TODAY), {"entries": []}, {"on_dates": ["2027-01-15"]},
                              last_review="2027-01-13", today=TODAY)
    assert armed is True and any("brake" in w for w in why)
    armed, _ = switch_armed(_card(0.0), _equity(10, TODAY), {"entries": []}, {"on_dates": ["2027-01-02"]},
                            last_review="2027-01-13", today=TODAY)
    assert armed is False


def test_switch_not_armed_control():
    armed, why = switch_armed(_card(-1.0), _equity(60, TODAY), {"entries": []}, {"on_dates": []},
                              last_review="2027-01-13", today=TODAY)
    assert (armed, why) == (False, [])


# ---------------------------------------------------------------------------
# The review writes allocation, journal, beliefs and wishlist
# ---------------------------------------------------------------------------
import json  # noqa: E402

from bot import beliefs as beliefs_mod, journal as journal_mod, playbook, weekly, wishlist  # noqa: E402
from bot.allocation import SEED, SLEEVES  # noqa: E402
from tests.test_phase11_weekly import GOOD, NOW, _data_dir  # noqa: E402
from tests.test_pipeline import _config  # noqa: E402
from tests.test_wire_radar import FakeLLM  # noqa: E402


def _alloc(**targets) -> dict:
    out = {s: {"target_pct": SEED[s]["target_pct"], "min_pct": SEED[s]["min_pct"],
               "max_pct": SEED[s]["max_pct"], "why": "w"} for s in SLEEVES}
    for s, v in targets.items():
        out[s]["target_pct"] = v
    return out


def _payload(**over) -> dict:
    pb = {**GOOD, "allocation": _alloc(core=60, tactical=0, speculative=5),
          "changes": [{"change": "More core", "reason": "core compounding", "hypothesis": "core keeps up with SPY",
                       "metric": "book_excess_vs_spy", "sleeve": "core", "check_days": 21, "strategy_switch": False}]}
    base = {"assessment": "ok", "what_worked": [], "what_failed": [], "rules_attestation": "inside",
            "playbook": pb, "journal_verdicts": [],
            "beliefs": [{"id": "", "belief": "Idle cash costs us vs SPY.", "evidence": ["scorecard"],
                         "confidence": "medium", "since": "2026-12-12", "last_confirmed": "2026-12-12"}],
            "requests": [{"kind": "data_feed", "title": "Dividend calendar", "problem": "no ex-dates",
                          "proposal": "add a feed", "expected_benefit": "time dividend buys"}]}
    base.update(over)
    return base


def _run(tmp_path, payload, **kw):
    return weekly.weekly(_config(), data_dir=tmp_path, trading=None, fetch=lambda t, d: {},
                         llm=FakeLLM([payload]), now=lambda: NOW, current_modes={}, **kw)


def test_weekly_clamps_allocation_to_5_when_not_armed(tmp_path):
    _run(_data_dir(tmp_path), _payload())
    alloc = playbook.load_playbook(tmp_path)["allocation"]
    assert alloc["core"]["target_pct"] == 45.0
    assert abs(sum(alloc[s]["target_pct"] for s in SLEEVES) - 100) < 0.05


def test_weekly_allows_20_when_armed(tmp_path):
    d = _data_dir(tmp_path)
    (d / "strategy").mkdir()
    (d / "strategy" / "brake.json").write_text(json.dumps({"on": False, "on_dates": ["2026-12-11"]}))
    report = _run(d, _payload())
    assert report["switch"]["armed"] is True
    assert playbook.load_playbook(tmp_path)["allocation"]["core"]["target_pct"] == 60.0


def test_weekly_opens_journal_entries_from_changes(tmp_path):
    _run(_data_dir(tmp_path), _payload())
    (e,) = journal_mod.load(tmp_path)["entries"]
    assert (e["id"], e["metric"], e["check_by"]) == ("H1", "book_excess_vs_spy", "2027-01-02")


def test_weekly_unanswered_failed_hypothesis_warns_in_summary(tmp_path):
    d = _data_dir(tmp_path)
    journal_mod.save(d, {"entries": [{"id": "H1", "opened": "2026-11-20", "kind": "change", "change": "c",
                                      "reason": "", "hypothesis": "h", "metric": "judgment",
                                      "check_by": "2026-12-05", "status": "open", "verdict_reason": "",
                                      "extended": False}]})
    _run(d, _payload(journal_verdicts=[{"id": "H1", "status": "failed", "reason": "lagged", "extend_days": 0}]))
    summary = (d / "strategy" / "SUMMARY.md").read_text()
    assert "H1 failed and this review did not answer it" in summary


def test_weekly_beliefs_and_requests_written(tmp_path):
    _run(_data_dir(tmp_path), _payload())
    assert beliefs_mod.load_beliefs(tmp_path)[0]["belief"] == "Idle cash costs us vs SPY."
    assert wishlist.load(tmp_path)["requests"][0]["id"] == "R1"


def test_rejected_playbook_leaves_stores_untouched(tmp_path):
    bad = _payload()
    bad["playbook"] = {**bad["playbook"], "thesis": "Buy on margin when conviction is high."}
    report = _run(_data_dir(tmp_path), bad)
    assert report["playbook"]["status"] == "rejected"
    assert journal_mod.load(tmp_path) == {"entries": []}
    assert beliefs_mod.load_beliefs(tmp_path) == []
    assert wishlist.load(tmp_path) == {"requests": []}


def test_summary_lists_requests_with_command(tmp_path):
    _run(_data_dir(tmp_path), _payload())
    s = (tmp_path / "strategy" / "SUMMARY.md").read_text()
    assert "## The firm is asking for" in s and 'deploy/request.sh R1 accept|decline "note"' in s
    assert "## Allocation" in s and "core: 40.0 -> 45.0" in s
    assert "## Strategy switch" in s and "## New hypotheses" in s and "## Beliefs" in s


def test_old_schema_reviewer_without_new_fields_still_publishes(tmp_path):
    report = _run(_data_dir(tmp_path), {"assessment": "ok", "what_worked": [], "what_failed": [],
                                        "rules_attestation": "inside", "playbook": GOOD})
    assert report["playbook"]["status"] == "accepted"
    assert playbook.load_playbook(tmp_path)["allocation"]["core"]["target_pct"] == 40.0


def test_gather_inputs_includes_declined_requests_and_journal(tmp_path):
    d = _data_dir(tmp_path)
    store, _ = wishlist.file_requests({"requests": []}, [{"kind": "tool", "title": "Options flow",
                                                         "problem": "p", "proposal": "x", "expected_benefit": "b"}],
                                      date="2026-12-01")
    wishlist.save(d, wishlist.decide(store, "R1", "decline", "too costly", date="2026-12-02"))
    llm = FakeLLM([_payload()])
    weekly.weekly(_config(), data_dir=d, trading=None, fetch=lambda t, d2: {}, llm=llm,
                  now=lambda: NOW, current_modes={})
    text = llm.calls[0]["messages"][0]["content"]
    for section in ("ALLOCATION NOW", "SLEEVE SCORECARD", "STRATEGY SWITCH", "THE STRATEGY JOURNAL",
                    "RETAGS THIS WEEK", "THESES DUE OR STALE", "CURRENT BELIEFS", "THE WISHLIST"):
        assert section in text, section
    assert "too costly" in text


def test_a_memory_write_failure_still_writes_the_summary(tmp_path, monkeypatch):
    """Review M2 (graded Important): the playbook is already live, so the owner
    must still get SUMMARY.md and the veto line."""
    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(journal_mod, "save", boom)
    report = _run(_data_dir(tmp_path), _payload())
    assert report["playbook"]["status"] == "accepted"
    assert "memory_error" in report
    assert (tmp_path / "strategy" / "SUMMARY.md").exists()


# -- the smaller review findings ------------------------------------------------
def test_unanswered_check_uses_whole_ids(tmp_path):
    """M1: a change naming H12 does not answer a failed H1."""
    d = _data_dir(tmp_path)
    journal_mod.save(d, {"entries": [{"id": "H1", "opened": "2026-11-20", "kind": "change", "change": "c",
                                      "reason": "", "hypothesis": "h", "metric": "judgment",
                                      "check_by": "2026-12-05", "status": "open", "verdict_reason": "",
                                      "extended": False}]})
    p = _payload(journal_verdicts=[{"id": "H1", "status": "failed", "reason": "lagged", "extend_days": 0}])
    p["playbook"]["changes"][0]["reason"] = "follows up H12"
    _run(d, p)
    assert "H1 failed and this review did not answer it" in (d / "strategy" / "SUMMARY.md").read_text()


def test_sleeve_stats_counts_pre_era_open_positions_from_the_window_start():
    """M6: MSFT opened before the era still counts in core, measured from the window start."""
    theses = {"open": [{"ticker": "MSFT", "sleeve": "core", "opened_date": "2026-09-01", "entry_price": 400.0}],
              "archived": []}
    history = {"MSFT": [("2026-11-27", 500.0), ("2026-12-01", 510.0)]}
    s = sleeve_stats(theses, {"MSFT": 520.0}, SPY, since="2026-11-30", history=history)["core"]
    assert s["positions"] == 1 and s["return_pct"] == 4.0   # 500 -> 520, not 400 -> 520


def test_sleeve_stats_credits_the_sleeve_at_entry():
    """M6: a tactical winner re-tagged to core keeps its pre-retag return in tactical."""
    theses = {"open": [{"ticker": "A", "sleeve": "core", "opened_date": "2026-12-01", "entry_price": 100.0,
                        "retag_history": [{"date": "2026-12-03", "from": "tactical", "to": "core",
                                           "horizon": "years", "reason": "graduated"}]}], "archived": []}
    s = sleeve_stats(theses, {"A": 110.0}, SPY, since="2026-11-30")
    assert s["tactical"]["positions"] == 1 and s["core"]["positions"] == 0


def test_veto_rolls_back_that_weeks_memory(tmp_path):
    """M7: vetoing a playbook also undoes the journal, beliefs and requests it wrote."""
    from bot import veto as veto_mod

    d = _data_dir(tmp_path)
    _run(d, _payload())
    assert journal_mod.load(d)["entries"] and wishlist.load(d)["requests"]
    result = veto_mod.veto(d, "too aggressive", now=NOW)
    assert result.get("memory_restored") is True
    assert journal_mod.load(d) == {"entries": []}
    assert beliefs_mod.load_beliefs(d) == []
    assert wishlist.load(d) == {"requests": []}
