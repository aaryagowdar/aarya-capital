"""Phase 12: the firm's long-term memory - journal, beliefs, wishlist."""

from __future__ import annotations

from bot import beliefs, journal, wishlist


def _change(**kw) -> dict:
    base = {"change": "Raise core to 45%", "reason": "core beat SPY", "hypothesis": "core keeps pace with SPY",
            "metric": "sleeve_excess_vs_spy", "sleeve": "core", "check_days": 3, "strategy_switch": False}
    return {**base, **kw}


# -- journal -----------------------------------------------------------------
def test_journal_check_by_floor_14_days():
    j = journal.open_entries([_change()], date="2026-12-05", journal={"entries": []})
    (e,) = j["entries"]
    assert e["id"] == "H1" and e["status"] == "open"
    assert e["check_by"] == "2026-12-19"


def test_journal_unknown_metric_is_judgment_and_switch_is_28_days():
    j = journal.open_entries([_change(metric="vibes", strategy_switch=True, check_days=60)],
                             date="2026-12-05", journal={"entries": []})
    (e,) = j["entries"]
    assert e["metric"] == "judgment" and e["kind"] == "strategy_switch"
    assert e["check_by"] == "2027-01-02"


def test_journal_ids_continue():
    j = journal.open_entries([_change()], date="2026-12-05", journal={"entries": []})
    j = journal.open_entries([_change()], date="2026-12-12", journal=j)
    assert [e["id"] for e in j["entries"]] == ["H1", "H2"]


def test_journal_extend_once_only():
    j = journal.open_entries([_change()], date="2026-12-05", journal={"entries": []})
    j, notes = journal.apply_verdicts(j, [{"id": "H1", "status": "inconclusive", "reason": "too few", "extend_days": 14}],
                                      date="2026-12-19")
    assert j["entries"][0]["status"] == "open" and j["entries"][0]["extended"] is True
    assert j["entries"][0]["check_by"] == "2027-01-02"
    j, notes = journal.apply_verdicts(j, [{"id": "H1", "status": "inconclusive", "reason": "still", "extend_days": 14}],
                                      date="2027-01-02")
    assert j["entries"][0]["status"] == "inconclusive"
    assert any("already extended" in n for n in notes)


def test_journal_verdict_closes_entry():
    j = journal.open_entries([_change()], date="2026-12-05", journal={"entries": []})
    j, _ = journal.apply_verdicts(j, [{"id": "H1", "status": "failed", "reason": "lagged", "extend_days": 0},
                                      {"id": "H9", "status": "worked", "reason": "?", "extend_days": 0}],
                                  date="2026-12-19")
    e = j["entries"][0]
    assert (e["status"], e["verdict_reason"], e["closed"]) == ("failed", "lagged", "2026-12-19")


def test_journal_due():
    j = journal.open_entries([_change()], date="2026-12-05", journal={"entries": []})
    assert journal.due(j, "2026-12-18") == []
    assert [e["id"] for e in journal.due(j, "2026-12-19")] == ["H1"]


def test_journal_measure_book_excess():
    card = {"firm": {"era": {"excess_pct": -1.5}}, "sleeves": {"era": {"core": {"excess_pct": 2.0}}},
            "agents": {"challenger": {"hit_rate": 0.6}}}
    state = {"actual": {"idle_cash_pct": 12.0}, "brake": {"drawdown_pct": -3.0}}
    m = journal.measure
    assert m({"metric": "book_excess_vs_spy"}, card, state) == -1.5
    assert m({"metric": "sleeve_excess_vs_spy", "sleeve": "core"}, card, state) == 2.0
    assert m({"metric": "idle_cash"}, card, state) == 12.0
    assert m({"metric": "max_drawdown"}, card, state) == -3.0
    assert m({"metric": "hit_rate", "agent": "challenger"}, card, state) == 0.6
    assert m({"metric": "judgment"}, card, state) is None


def test_failed_since_counts_window():
    j = {"entries": [{"id": "H1", "status": "failed", "closed": "2026-12-01"},
                     {"id": "H2", "status": "failed", "closed": "2026-11-01"},
                     {"id": "H3", "status": "worked", "closed": "2026-12-02"}]}
    assert journal.failed_since(j, "2026-12-05", days=28) == 1


# -- beliefs -----------------------------------------------------------------
def _belief(i: int, conf: str = "medium", confirmed: str = "2026-12-05") -> dict:
    return {"id": f"B{i}", "belief": f"belief {i}", "evidence": ["L1"], "confidence": conf,
            "since": "2026-12-05", "last_confirmed": confirmed}


def test_beliefs_cap_12_retires_overflow():
    proposed = [_belief(i, "high" if i < 3 else "low") for i in range(1, 15)]
    store, notes = beliefs.apply({"live": [], "retired": []}, proposed, date="2026-12-05")
    assert len(store["live"]) == 12
    assert {b["id"] for b in store["live"]} >= {"B1", "B2"}
    assert len(store["retired"]) == 2 and all(b["retired_on"] == "2026-12-05" for b in store["retired"])
    assert notes


def test_beliefs_dropped_id_is_retired_not_lost():
    store, _ = beliefs.apply({"live": [], "retired": []}, [_belief(1), _belief(2)], date="2026-12-05")
    store, notes = beliefs.apply(store, [_belief(2)], date="2026-12-12")
    assert [b["id"] for b in store["live"]] == ["B2"]
    assert [b["id"] for b in store["retired"]] == ["B1"]
    assert any("B1" in n for n in notes)


def test_beliefs_render_is_deterministic():
    live = [_belief(2, "high"), _belief(1, "low")]
    assert beliefs.render_beliefs(live) == beliefs.render_beliefs(list(reversed(live)))
    assert "belief 2" in beliefs.render_beliefs(live)


# -- wishlist ----------------------------------------------------------------
def _req(title: str) -> dict:
    return {"kind": "data_feed", "title": title, "problem": "p", "proposal": "x", "expected_benefit": "b"}


def test_wishlist_three_per_week_and_dedupe():
    store, notes = wishlist.file_requests({"requests": []}, [_req("Options flow"), _req("options FLOW"),
                                                            _req("A"), _req("B"), _req("C")], date="2026-12-05")
    assert [r["id"] for r in store["requests"]] == ["R1", "R2", "R3"]
    assert [r["title"] for r in store["requests"]] == ["Options flow", "A", "B"]
    assert all(r["status"] == "proposed" for r in store["requests"])
    assert notes


def test_wishlist_bad_kind_becomes_other():
    store, _ = wishlist.file_requests({"requests": []}, [{**_req("x"), "kind": "weird"}], date="2026-12-05")
    assert store["requests"][0]["kind"] == "other"


def test_wishlist_decide_and_stale_after_56_days():
    store, _ = wishlist.file_requests({"requests": []}, [_req("A"), _req("B")], date="2026-10-01")
    store = wishlist.decide(store, "R2", "decline", "not worth it", date="2026-10-05")
    assert [r["id"] for r in wishlist.declined(store)] == ["R2"]
    assert store["requests"][1]["owner_note"] == "not worth it"
    assert [r["id"] for r in wishlist.stale(store, "2026-11-25")] == []
    assert [r["id"] for r in wishlist.stale(store, "2026-11-27")] == ["R1"]


def test_wishlist_cli_decides(tmp_path):
    store, _ = wishlist.file_requests({"requests": []}, [_req("A")], date="2026-12-05")
    wishlist.save(tmp_path, store)
    assert wishlist.main(["--data-dir", str(tmp_path), "--id", "R1", "--decision", "accept", "--note", "go"]) == 0
    assert wishlist.load(tmp_path)["requests"][0]["status"] == "accepted"
    assert wishlist.main(["--data-dir", str(tmp_path), "--id", "R7", "--decision", "accept", "--note", ""]) == 1


def test_corrupt_files_load_empty(tmp_path):
    d = tmp_path / "strategy"
    d.mkdir()
    for name in ("journal.json", "beliefs.json", "requests.json"):
        (d / name).write_text("{nope")
    assert journal.load(tmp_path) == {"entries": []}
    assert beliefs.load(tmp_path) == {"live": [], "retired": []}
    assert beliefs.load_beliefs(tmp_path) == []
    assert wishlist.load(tmp_path) == {"requests": []}


def test_verdict_before_check_by_is_ignored():
    """Review I2: premature 'failed' verdicts must not arm the strategy switch."""
    j = journal.open_entries([_change(), _change()], date="2026-12-05", journal={"entries": []})
    j, notes = journal.apply_verdicts(j, [{"id": "H1", "status": "failed", "reason": "early", "extend_days": 0},
                                         {"id": "H2", "status": "failed", "reason": "early", "extend_days": 0}],
                                     date="2026-12-12")
    assert [e["status"] for e in j["entries"]] == ["open", "open"]
    assert journal.failed_since(j, "2026-12-12") == 0
    assert any("not due" in n for n in notes)
