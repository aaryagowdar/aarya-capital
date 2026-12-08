"""tools/seed_phase12.py - the owner's starting split and today's tags."""

from __future__ import annotations

import json

from bot import journal
from tools.seed_phase12 import seed


def _theses(tmp_path, tickers):
    rows = [{"ticker": t, "opened_date": "2026-09-01", "entry_price": 10.0, "thesis": "t", "invalidation": "i",
             "conviction": 5, "challenger_concern": None, "invalidation_triggered": None} for t in tickers]
    (tmp_path / "theses.json").write_text(json.dumps({"open": rows, "archived": [], "last_updated": "2026-12-03T00:00:00Z"}))


def test_seed_tags_known_positions(tmp_path):
    _theses(tmp_path, ["SPY", "MSFT", "JNJ", "GILD", "XLE", "ZZZ"])
    notes = seed(tmp_path, date="2026-12-04")
    assert notes
    by = {t["ticker"]: t for t in json.loads((tmp_path / "theses.json").read_text())["open"]}
    assert (by["SPY"]["sleeve"], by["SPY"]["horizon"]) == ("core", "years")
    assert (by["JNJ"]["sleeve"], by["GILD"]["horizon"]) == ("dividend", "months")
    assert (by["XLE"]["sleeve"], by["ZZZ"]["sleeve"]) == ("tactical", "tactical")
    assert by["XLE"]["review_by"] == "2026-12-18"  # from today, not from 2026-09-01
    seed_file = json.loads((tmp_path / "strategy" / "allocation_seed.json").read_text())
    assert seed_file["core"]["target_pct"] == 40.0
    (h1,) = journal.load(tmp_path)["entries"]
    assert h1["id"] == "H1" and h1["check_by"] == "2027-01-01" and h1["metric"] == "book_excess_vs_spy"


def test_seed_is_idempotent(tmp_path):
    _theses(tmp_path, ["SPY", "XLE"])
    seed(tmp_path, date="2026-12-04")
    before = {p.name: p.read_text() for p in sorted(tmp_path.rglob("*.json"))}
    assert seed(tmp_path, date="2026-12-05") == []
    assert {p.name: p.read_text() for p in sorted(tmp_path.rglob("*.json"))} == before


def test_seed_never_retags_an_already_tagged_thesis(tmp_path):
    _theses(tmp_path, ["XLE"])
    data = json.loads((tmp_path / "theses.json").read_text())
    data["open"][0].update({"sleeve": "core", "horizon": "years", "review_by": "2027-06-01"})
    (tmp_path / "theses.json").write_text(json.dumps(data))
    seed(tmp_path, date="2026-12-04")
    (t,) = json.loads((tmp_path / "theses.json").read_text())["open"]
    assert t["sleeve"] == "core"
