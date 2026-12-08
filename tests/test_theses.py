"""bot/theses.py - the firm's closed loop.

The tests that carry this file are the ones asserting what the parser
*refuses*. A missed parse costs a flag; a wrong parse installs a silent price
level that surfaces later as `held_past_invalidation`, which is the most
serious accusation this system makes about the CIO. So the corpus test below
runs against every invalidation the live CIO has actually written and pins both
halves - what parses, and what must not.

The second load-bearing test is `test_an_uncheckable_invalidation_never_fires`
paired with its control. "Never fires" is satisfied by a parser that returns
None for everything, so the control proves a checkable one still does.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from bot.theses import (
    CEILING,
    CLOSED_FOR_OTHER_REASONS,
    FLOOR,
    HELD_PAST_INVALIDATION,
    INVALIDATION_HIT,
    THESIS_PLAYED_OUT,
    apply_session,
    check_open_theses,
    classify_outcome,
    empty_theses,
    invalidation_level,
    load_theses,
    parse_invalidation,
    parse_percent_from_entry,
    render_open_theses,
    render_thesis_outcomes,
    write_theses,
)

SCHEMA_DIR = Path("schemas")


def _validator(name: str) -> Draft202012Validator:
    schema = json.loads((SCHEMA_DIR / f"{name}.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def _assert_schema_valid(record: dict) -> None:
    errors = list(_validator("theses").iter_errors(record))
    assert not errors, [e.message for e in errors]


def _now():
    return datetime(2026, 8, 21, 19, 0, tzinfo=timezone.utc)


def _open_thesis(**overrides) -> dict:
    base = {
        "ticker": "GILD",
        "opened_date": "2026-08-05",
        "entry_price": 128.90,
        "thesis": "Defensive pharma with an intact pipeline.",
        "invalidation": "The thesis breaks if GILD closes below $120.",
        "conviction": 7,
        "challenger_concern": 3,
        "invalidation_triggered": None,
    }
    return {**base, **overrides}


def _fill(**overrides) -> dict:
    base = {
        "date": "2026-08-21", "session": "open", "ticker": "NVDA", "action": "BUY",
        "qty": 10, "intended_price": 225.0, "fill_price": 225.5, "slippage_pct": 0.22,
        "placed": True, "status": "filled", "realized_pl_pct": None,
    }
    return {**base, **overrides}


def _proposals(*proposals) -> dict:
    return {"proposals": list(proposals), "strategy_note": "note"}


def _proposal(**overrides) -> dict:
    base = {
        "action": "BUY", "ticker": "NVDA", "alloc_pct": 8.0,
        "thesis": "AI compute demand is still ahead of supply.",
        "invalidation": "The thesis breaks if NVDA closes below $205.",
        "conviction_1to10": 8,
    }
    return {**base, **overrides}


# ---------------------------------------------------------------------------
# Parsing - what it reads, and more importantly what it refuses
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text,direction,level",
    [
        ("The thesis breaks if NVDA closes below $205.", FLOOR, 205.0),
        ("Thesis is wrong if MSFT closes above $500 within five sessions.", CEILING, 500.0),
        ("Revisit if JPM breaks below its trend by closing under roughly $350.", FLOOR, 350.0),
        ("closes back below approximately $61.50", FLOOR, 61.50),
        ("closes below its 52-week low support near $340", FLOOR, 340.0),
        ("falls below $1,250.75", FLOOR, 1250.75),
    ],
)
def test_parses_a_price_level_and_its_direction(text, direction, level):
    parsed = parse_invalidation(text)

    assert parsed is not None
    assert parsed.direction == direction
    assert parsed.level == pytest.approx(level)


def test_the_level_is_the_one_after_the_direction_word_not_the_first_in_the_string():
    """The CIO routinely restates a level in other units. "$330" is the
    condition; "$348.04" is today's price mentioned in the same breath."""
    parsed = parse_invalidation(
        "The thesis breaks if HD closes below $330 (roughly 5% below the current $348.04 print)."
    )

    assert parsed is not None
    assert parsed.level == pytest.approx(330.0)


@pytest.mark.parametrize(
    "text,why",
    [
        (
            "Reassess if the position weight falls below 20% making further trims unnecessary.",
            "a portfolio weight, not a price - the case that argues for requiring the $",
        ),
        ("Microsoft guiding capex down at the next quarterly report.", "no number at all"),
        ("the stock closing below the pre-announcement price", "no number at all"),
        (
            "XLE closes below its current level of $63.68 by more than 3% on de-escalation.",
            "the level is qualified by a percent and is therefore ambiguous",
        ),
        ("NVDA is a great business at $205.", "no direction word"),
        ("if quarterly revenue growth falls below 15", "a bare number, and not a price"),
    ],
)
def test_refuses_to_invent_a_level(text, why):
    assert parse_invalidation(text) is None, why


def test_a_bare_number_never_becomes_a_price_level():
    """The specific bug this rules out: GILD's "falls below 20%" would have
    installed a $20 floor under a $148 stock and then reported it as
    un-breached forever.

    Asserted through `check_open_theses` as well as through the parser,
    because "returns None" is only half the property - the half that matters
    is that no flag can ever be raised off a number that was never a price.
    """
    text = "Reassess if the position weight falls below 20%."
    assert parse_invalidation(text) is None

    theses = {"open": [_open_thesis(invalidation=text)], "archived": [], "last_updated": ""}
    # $18 is below a bogus $20 floor. A parser that read one would fire here.
    _, fired = check_open_theses(theses, {"GILD": 18.0}, "2026-08-21")

    assert fired == []


def test_percent_from_entry_needs_an_entry_anchor():
    anchored = parse_percent_from_entry("if it falls 10% from entry", 100.0)
    assert anchored is not None
    assert anchored.direction == FLOOR
    assert anchored.level == pytest.approx(90.0)

    # The same percent with no anchor is a statement about something else.
    assert parse_percent_from_entry("if revenue growth falls below 10%", 100.0) is None
    assert parse_percent_from_entry("if it falls 10% from entry", None) is None


def test_every_invalidation_the_live_cio_has_written_is_classified_correctly():
    """A corpus regression over data/transcripts/. This is the only test here
    with real model output in it, and it is the one that would catch a
    "harmless" widening of the direction-word list turning a portfolio weight
    into a price floor.

    The corpus is pinned in tests/fixtures/invalidation_corpus.json (recovered
    from git history, BUY proposals only - a SELL's "invalidation" narrates a
    fired exit rather than stating a level) and topped up from data/transcripts/.
    data/ rotates, and a run of failed sessions once left it with zero CIO
    proposals, which made this test fail for a reason that had nothing to do
    with the parser."""
    corpus = json.loads(
        Path("tests/fixtures/invalidation_corpus.json").read_text(encoding="utf-8")
    )
    for path in sorted(Path("data/transcripts").glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        for message in payload.get("messages") or []:
            body = message.get("payload")
            if isinstance(body, dict):
                for proposal in body.get("proposals") or []:
                    if proposal.get("invalidation"):
                        corpus.append(proposal["invalidation"])

    assert len(corpus) >= 15, "the corpus went missing; this test is now vacuous"

    parsed = [text for text in corpus if parse_invalidation(text) is not None]
    refused = [text for text in corpus if parse_invalidation(text) is None]

    # Every refusal must be a genuine one: no dollar sign, or a percent-qualified
    # level. If a refusal ever fails this, the parser lost a case it used to read.
    for text in refused:
        assert "$" not in text or "by more than" in text or "by at least" in text, text

    # And every parse must land on a level that is plausibly a share price
    # rather than a percentage or a year that happened to follow "below".
    for text in parsed:
        level = parse_invalidation(text)
        assert 1.0 <= level.level <= 100_000.0, text

    assert parsed, "the parser reads nothing at all, which is not a passing state"


# ---------------------------------------------------------------------------
# Checking against a price (every close session)
# ---------------------------------------------------------------------------
def test_a_breached_floor_fires_and_is_dated():
    theses = {"open": [_open_thesis()], "archived": [], "last_updated": ""}

    updated, fired = check_open_theses(theses, {"GILD": 118.0}, "2026-08-21")

    assert updated["open"][0]["invalidation_triggered"] == "2026-08-21"
    assert [t["ticker"] for t in fired] == ["GILD"]


def test_an_unbreached_floor_does_not_fire():
    theses = {"open": [_open_thesis()], "archived": [], "last_updated": ""}

    updated, fired = check_open_theses(theses, {"GILD": 148.0}, "2026-08-21")

    assert updated["open"][0]["invalidation_triggered"] is None
    assert fired == []


def test_a_breached_ceiling_fires():
    thesis = _open_thesis(
        ticker="MSFT", invalidation="Thesis is wrong if MSFT closes above $500."
    )
    theses = {"open": [thesis], "archived": [], "last_updated": ""}

    _, fired = check_open_theses(theses, {"MSFT": 512.0}, "2026-08-21")

    assert [t["ticker"] for t in fired] == ["MSFT"]


def test_a_fired_invalidation_is_sticky_across_a_recovery():
    """The breach happened. Clearing the flag when the price recovers would
    hide the one event the CIO has to answer for."""
    thesis = _open_thesis(invalidation_triggered="2026-08-19")
    theses = {"open": [thesis], "archived": [], "last_updated": ""}

    updated, fired = check_open_theses(theses, {"GILD": 155.0}, "2026-08-21")

    assert updated["open"][0]["invalidation_triggered"] == "2026-08-19"
    assert fired == [], "a thesis already flagged is not flagged again"


def test_a_still_breached_thesis_keeps_its_original_fired_date():
    """The date is the accusation. Re-stamping it every session a thesis stays
    underwater would slide `closed_date > triggered` back to equality and
    silently downgrade `held_past_invalidation` to `invalidation_hit` - the
    firm would look like it acted promptly every single time.
    """
    thesis = _open_thesis(invalidation_triggered="2026-08-19")
    theses = {"open": [thesis], "archived": [], "last_updated": ""}

    updated, fired = check_open_theses(theses, {"GILD": 118.0}, "2026-08-21")

    assert updated["open"][0]["invalidation_triggered"] == "2026-08-19"
    assert fired == []
    assert classify_outcome(
        updated["open"][0], "2026-08-21", -8.0
    ) == HELD_PAST_INVALIDATION


def test_an_uncheckable_invalidation_never_fires():
    """No price level means nothing can ever flag it - which is exactly why
    the rendered sections say so out loud rather than leaving it silent."""
    thesis = _open_thesis(invalidation="The thesis breaks if the macro environment sours.")
    theses = {"open": [thesis], "archived": [], "last_updated": ""}

    updated, fired = check_open_theses(theses, {"GILD": 1.0}, "2026-08-21")

    assert fired == []
    assert updated["open"][0]["invalidation_triggered"] is None


def test_the_control_a_checkable_invalidation_at_the_same_price_does_fire():
    """Without this, `test_an_uncheckable_invalidation_never_fires` would pass
    just as happily against a parser that returned None for everything."""
    theses = {"open": [_open_thesis()], "archived": [], "last_updated": ""}

    _, fired = check_open_theses(theses, {"GILD": 1.0}, "2026-08-21")

    assert [t["ticker"] for t in fired] == ["GILD"]


def test_a_missing_price_does_not_fire_an_invalidation():
    """An unavailable price is an unknown, not a breach (handbook section 6)."""
    theses = {"open": [_open_thesis()], "archived": [], "last_updated": ""}

    _, fired = check_open_theses(theses, {}, "2026-08-21")

    assert fired == []


# ---------------------------------------------------------------------------
# Create on buy
# ---------------------------------------------------------------------------
def test_a_filled_buy_creates_a_thesis():
    updated, closed = apply_session(
        empty_theses(),
        blotter=[_fill()],
        proposals_payload=_proposals(_proposal()),
        challenger_payload={"rebuttals": [{"ticker": "NVDA", "concern_level": 4}]},
        held_qty={},
        date="2026-08-21",
    )

    assert closed == []
    (thesis,) = updated["open"]
    assert thesis["ticker"] == "NVDA"
    assert thesis["entry_price"] == pytest.approx(225.5)
    assert thesis["conviction"] == 8
    assert thesis["challenger_concern"] == 4
    assert thesis["invalidation_triggered"] is None
    _assert_schema_valid(write_theses(Path("unused"), updated, persist=False, now=_now))


def test_the_entry_price_falls_back_to_intended_when_the_fill_poll_timed_out():
    updated, _ = apply_session(
        empty_theses(),
        blotter=[_fill(fill_price=None, status="poll_timeout")],
        proposals_payload=_proposals(_proposal()),
        challenger_payload=None,
        held_qty={},
        date="2026-08-21",
    )

    assert updated["open"][0]["entry_price"] == pytest.approx(225.0)


def test_a_challenger_that_failed_open_leaves_the_concern_null_rather_than_zero():
    updated, _ = apply_session(
        empty_theses(),
        blotter=[_fill()],
        proposals_payload=_proposals(_proposal()),
        challenger_payload=None,
        held_qty={},
        date="2026-08-21",
    )

    assert updated["open"][0]["challenger_concern"] is None


@pytest.mark.parametrize(
    "record",
    [
        _fill(placed=False, status="skipped_dry_run"),
        _fill(placed=False, status="submit_failed"),
        _fill(status="rejected"),
        _fill(status="canceled"),
    ],
)
def test_no_thesis_is_created_for_an_order_that_never_traded(record):
    """A thesis is created on exactly the trades that reach data/trades.json.
    A dry run must not populate the firm's memory (invariant 5)."""
    updated, _ = apply_session(
        empty_theses(),
        blotter=[record],
        proposals_payload=_proposals(_proposal()),
        challenger_payload=None,
        held_qty={},
        date="2026-08-21",
    )

    assert updated["open"] == []


def test_a_buy_with_no_invalidation_on_record_is_not_tracked():
    updated, _ = apply_session(
        empty_theses(),
        blotter=[_fill()],
        proposals_payload=_proposals(_proposal(invalidation="")),
        challenger_payload=None,
        held_qty={},
        date="2026-08-21",
    )

    assert updated["open"] == []


def test_a_second_buy_supersedes_the_open_thesis_rather_than_duplicating_it():
    """The invalidation is the operative control, so the firm is checked
    against the one it currently stands behind. The old row is dropped, never
    archived - nothing was sold (DECISIONS)."""
    existing = {"open": [_open_thesis(ticker="NVDA", entry_price=200.0)],
                "archived": [], "last_updated": ""}

    updated, closed = apply_session(
        existing,
        blotter=[_fill()],
        proposals_payload=_proposals(_proposal()),
        challenger_payload=None,
        held_qty={"NVDA": 5.0},
        date="2026-08-21",
    )

    assert len(updated["open"]) == 1
    assert updated["open"][0]["entry_price"] == pytest.approx(225.5)
    assert updated["open"][0]["opened_date"] == "2026-08-21"
    assert closed == [], "a superseded thesis is not an exit"
    assert updated["archived"] == []


# ---------------------------------------------------------------------------
# Archive on sell
# ---------------------------------------------------------------------------
def test_a_full_exit_archives_the_thesis_with_its_outcome():
    existing = {"open": [_open_thesis()], "archived": [], "last_updated": ""}
    sale = _fill(
        ticker="GILD", action="SELL", qty=35, fill_price=148.48,
        intended_price=148.59, realized_pl_pct=15.19,
    )

    updated, closed = apply_session(
        existing,
        blotter=[sale],
        proposals_payload=_proposals(),
        challenger_payload=None,
        held_qty={"GILD": 35.0},
        date="2026-08-21",
    )

    assert updated["open"] == []
    (archived,) = closed
    assert archived["ticker"] == "GILD"
    assert archived["exit_price"] == pytest.approx(148.48)
    assert archived["realized_pl_pct"] == pytest.approx(15.19)
    assert archived["outcome"] == THESIS_PLAYED_OUT
    assert archived["opened_date"] == "2026-08-05"
    _assert_schema_valid(write_theses(Path("unused"), updated, persist=False, now=_now))


def test_a_partial_trim_leaves_the_thesis_open():
    """The GILD case from the first live v3 session: a 15% trim for the
    concentration cap closes nothing. Archiving it would file an exit for a
    position the firm still holds."""
    existing = {"open": [_open_thesis()], "archived": [], "last_updated": ""}
    trim = _fill(ticker="GILD", action="SELL", qty=35, fill_price=148.48, realized_pl_pct=15.19)

    updated, closed = apply_session(
        existing,
        blotter=[trim],
        proposals_payload=_proposals(),
        challenger_payload=None,
        held_qty={"GILD": 109.0},
        date="2026-08-21",
    )

    assert closed == []
    assert len(updated["open"]) == 1
    assert updated["archived"] == []


def test_an_unknown_pre_trade_holding_is_not_treated_as_a_full_exit():
    """Asymmetric costs: a missed archive is picked up on the next real exit,
    a premature one files an outcome for a live position."""
    existing = {"open": [_open_thesis()], "archived": [], "last_updated": ""}
    sale = _fill(ticker="GILD", action="SELL", qty=35, fill_price=148.48)

    _, closed = apply_session(
        existing,
        blotter=[sale],
        proposals_payload=_proposals(),
        challenger_payload=None,
        held_qty={},
        date="2026-08-21",
    )

    assert closed == []


def test_selling_a_ticker_with_no_open_thesis_archives_nothing():
    updated, closed = apply_session(
        empty_theses(),
        blotter=[_fill(ticker="XLE", action="SELL", qty=107, fill_price=60.75)],
        proposals_payload=_proposals(),
        challenger_payload=None,
        held_qty={"XLE": 107.0},
        date="2026-08-21",
    )

    assert closed == []
    assert updated["archived"] == []


# ---------------------------------------------------------------------------
# classify_outcome - the arithmetic, one branch at a time
# ---------------------------------------------------------------------------
def test_held_past_invalidation_when_the_exit_came_after_the_breach():
    """The sting. The firm wrote the condition, the condition fired, and the
    position was still on the book the next session."""
    thesis = _open_thesis(invalidation_triggered="2026-08-19")

    assert classify_outcome(thesis, "2026-08-21", -4.0) == HELD_PAST_INVALIDATION


def test_invalidation_hit_when_the_firm_acted_the_same_session():
    thesis = _open_thesis(invalidation_triggered="2026-08-21")

    assert classify_outcome(thesis, "2026-08-21", -4.0) == INVALIDATION_HIT


def test_a_profitable_exit_with_no_breach_played_out():
    assert classify_outcome(_open_thesis(), "2026-08-21", 15.19) == THESIS_PLAYED_OUT


@pytest.mark.parametrize("realized", [-3.0, 0.0, None])
def test_everything_else_is_closed_for_other_reasons(realized):
    """A losing exit that never breached means either the invalidation was
    written too loosely to fire or the firm exited for a reason it did not
    write down. Both are worth the Grader's attention, and neither is
    `thesis_played_out`."""
    assert classify_outcome(_open_thesis(), "2026-08-21", realized) == CLOSED_FOR_OTHER_REASONS


def test_a_held_past_invalidation_outcome_survives_a_profitable_exit():
    """Profit does not excuse it. The position was held against the firm's own
    stated condition and happened to come back - that is the case most likely
    to be rationalised away, so the label is deliberately blind to P/L."""
    thesis = _open_thesis(invalidation_triggered="2026-08-19")

    assert classify_outcome(thesis, "2026-08-21", 12.0) == HELD_PAST_INVALIDATION


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def test_a_fired_invalidation_is_rendered_loudly_for_the_cio():
    theses = {
        "open": [_open_thesis(invalidation_triggered="2026-08-19")],
        "archived": [], "last_updated": "",
    }

    rendered = render_open_theses(theses, {"GILD": 118.0})

    assert "INVALIDATIONS THAT HAVE FIRED" in rendered
    assert "GILD" in rendered
    assert "2026-08-19" in rendered


def test_a_recovered_price_is_shown_without_erasing_the_breach():
    theses = {
        "open": [_open_thesis(invalidation_triggered="2026-08-19")],
        "archived": [], "last_updated": "",
    }

    rendered = render_open_theses(theses, {"GILD": 155.0})

    assert "FIRED on 2026-08-19" in rendered
    assert "does not un-fire the breach" in rendered


def test_an_uncheckable_invalidation_is_named_as_uncheckable_not_omitted():
    """Dropping it would leave the CIO reading a clean list of theses, which is
    a stronger claim than the record supports."""
    theses = {
        "open": [_open_thesis(invalidation="The thesis breaks if the macro picture sours.")],
        "archived": [], "last_updated": "",
    }

    rendered = render_open_theses(theses, {"GILD": 148.0})

    assert "CANNOT be checked mechanically" in rendered
    assert "not evidence that" in rendered
    assert "GILD" in rendered


def test_the_open_render_is_stable_regardless_of_input_order():
    """It rides in the shared block, which must be byte-identical across every
    call in the session (invariant 2)."""
    a, b = _open_thesis(ticker="AAA"), _open_thesis(ticker="ZZZ")
    forward = render_open_theses({"open": [a, b], "archived": []}, {})
    backward = render_open_theses({"open": [b, a], "archived": []}, {})

    assert forward == backward


def test_the_grader_render_carries_the_label_and_says_it_is_mechanical():
    closed = [{
        "ticker": "GILD", "opened_date": "2026-08-05", "closed_date": "2026-08-21",
        "entry_price": 128.90, "exit_price": 118.0, "realized_pl_pct": -8.46,
        "thesis": "Defensive pharma.", "invalidation": "closes below $120",
        "conviction": 7, "challenger_concern": 3, "outcome": HELD_PAST_INVALIDATION,
    }]

    rendered = render_thesis_outcomes(empty_theses(), closed)

    assert HELD_PAST_INVALIDATION in rendered
    assert "a mechanical label, not a verdict" in rendered
    assert "-8.46%" in rendered
    assert "Challenger concern at entry: 3" in rendered


def test_the_grader_render_flags_open_theses_past_their_invalidation():
    theses = {
        "open": [_open_thesis(invalidation_triggered="2026-08-19")],
        "archived": [], "last_updated": "",
    }

    rendered = render_thesis_outcomes(theses, [])

    assert "STILL OPEN WITH THEIR INVALIDATION ALREADY FIRED" in rendered
    assert "a live charge against this session" in rendered


def test_the_grader_render_reports_uncheckable_invalidations_as_a_cio_miss():
    theses = {
        "open": [_open_thesis(invalidation="if the macro environment deteriorates")],
        "archived": [], "last_updated": "",
    }

    rendered = render_thesis_outcomes(theses, [])

    assert "UNCHECKABLE INVALIDATION" in rendered
    assert "itself a CIO miss" in rendered


# ---------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------
def test_a_missing_file_starts_an_empty_record(tmp_path):
    assert load_theses(tmp_path / "theses.json") == empty_theses()


def test_a_corrupt_file_degrades_rather_than_stopping_the_session(tmp_path, caplog):
    path = tmp_path / "theses.json"
    path.write_text("{not json", encoding="utf-8")

    with caplog.at_level("WARNING"):
        assert load_theses(path) == empty_theses()

    assert "could not be read" in caplog.text


def test_a_written_record_round_trips_and_is_schema_valid(tmp_path):
    path = tmp_path / "theses.json"
    record = {"open": [_open_thesis()], "archived": [], "last_updated": ""}

    written = write_theses(path, record, now=_now)

    _assert_schema_valid(written)
    assert written["last_updated"] == _now().isoformat()
    assert load_theses(path)["open"][0]["ticker"] == "GILD"


def test_persist_false_returns_the_record_without_writing_it(tmp_path):
    """The fixture-run gate: a canned thesis must never enter the firm's
    memory, but the caller still needs the structure."""
    path = tmp_path / "theses.json"

    written = write_theses(path, {"open": [_open_thesis()], "archived": []},
                           persist=False, now=_now)

    assert written["open"]
    assert not path.exists()


def test_invalidation_level_reads_either_recognized_form():
    assert invalidation_level(_open_thesis()).level == pytest.approx(120.0)
    assert invalidation_level(
        _open_thesis(invalidation="wrong if it falls 10% from entry", entry_price=100.0)
    ).level == pytest.approx(90.0)
    assert invalidation_level(_open_thesis(invalidation="if sentiment sours")) is None


# ---------------------------------------------------------------------------
# Phase 12 - sleeve, horizon, review-by, retags
# ---------------------------------------------------------------------------
from bot.theses import apply_retags, due_reviews  # noqa: E402


def test_open_thesis_takes_sleeve_from_order_record():
    updated, _ = apply_session(
        empty_theses(),
        blotter=[_fill(sleeve="core", horizon="years")],
        proposals_payload=_proposals(_proposal(sleeve="tactical", horizon="weeks")),
        challenger_payload=None, held_qty={}, date="2026-12-01",
    )
    (t,) = updated["open"]
    assert (t["sleeve"], t["horizon"], t["review_by"]) == ("core", "years", "2027-06-02")
    _assert_schema_valid(write_theses(Path("unused"), updated, persist=False, now=_now))


def test_final_order_without_proposal_or_tag_defaults_tactical():
    updated, _ = apply_session(
        empty_theses(),
        blotter=[_fill(thesis="Bought on the final call.")],
        proposals_payload=_proposals(_proposal(ticker="OTHER")),
        challenger_payload=None, held_qty={}, date="2026-12-01",
    )
    # No proposal for NVDA means no invalidation, so nothing is tracked - but a
    # proposal with no tag still lands as tactical/weeks:
    updated, _ = apply_session(
        empty_theses(), blotter=[_fill()], proposals_payload=_proposals(_proposal()),
        challenger_payload=None, held_qty={}, date="2026-12-01",
    )
    (t,) = updated["open"]
    assert (t["sleeve"], t["horizon"], t["review_by"]) == ("tactical", "weeks", "2026-12-15")


def test_archive_keeps_sleeve():
    existing = {"open": [_open_thesis(sleeve="dividend", horizon="years", review_by="2027-02-01")],
                "archived": [], "last_updated": ""}
    sale = _fill(ticker="GILD", action="SELL", qty=35, fill_price=148.48, realized_pl_pct=15.19)
    updated, (closed,) = apply_session(
        existing, blotter=[sale], proposals_payload=_proposals(), challenger_payload=None,
        held_qty={"GILD": 35.0}, date="2026-12-01",
    )
    assert closed["sleeve"] == "dividend" and closed["horizon"] == "years"
    _assert_schema_valid(write_theses(Path("unused"), updated, persist=False, now=_now))


def test_apply_retags_records_history_and_respects_denial():
    theses = {"open": [_open_thesis(ticker="GILD", sleeve="tactical", horizon="weeks"),
                       _open_thesis(ticker="XLE")], "archived": [], "last_updated": ""}
    retags = [
        {"ticker": "GILD", "sleeve": "core", "horizon": "years", "reason": "graduated"},
        {"ticker": "XLE", "sleeve": "safe", "horizon": "months", "reason": "nope"},
        {"ticker": "ZZZ", "sleeve": "core", "horizon": "years", "reason": "not held"},
    ]
    check = lambda r: "rule 8: safe" if r["sleeve"] == "safe" else None  # noqa: E731
    updated, notes = apply_retags(theses, retags, date="2026-12-04", check=check)
    by = {t["ticker"]: t for t in updated["open"]}
    assert by["GILD"]["sleeve"] == "core" and by["GILD"]["review_by"] == "2027-06-05"
    assert by["GILD"]["retag_history"] == [
        {"date": "2026-12-04", "from": "tactical", "to": "core", "horizon": "years", "reason": "graduated"}]
    assert by["XLE"].get("sleeve", "tactical") == "tactical"
    assert any("XLE" in n and "rule 8" in n for n in notes)
    assert any("ZZZ" in n for n in notes)
    _assert_schema_valid(write_theses(Path("unused"), updated, persist=False, now=_now))


def test_due_reviews_flags_stale_after_14_days():
    theses = {"open": [_open_thesis(ticker="B", review_by="2026-12-01"),
                       _open_thesis(ticker="A", review_by="2026-11-10"),
                       _open_thesis(ticker="C", review_by="2027-01-01"),
                       _open_thesis(ticker="D")]}
    assert due_reviews(theses, "2026-12-04") == [
        {"ticker": "A", "review_by": "2026-11-10", "stale": True},
        {"ticker": "B", "review_by": "2026-12-01", "stale": False},
    ]


def test_old_thesis_without_tags_renders_as_tactical():
    text = render_open_theses({"open": [_open_thesis()]}, {"GILD": 130.0})
    assert "[tactical, weeks]" in text


def test_same_tag_retag_re_argues_and_resets_review_by():
    """Review I4: a hold is re-argued with a same-tag retag, which clears REVIEW DUE."""
    theses = {"open": [_open_thesis(ticker="MSFT", sleeve="core", horizon="years", review_by="2026-11-01")],
              "archived": [], "last_updated": ""}
    updated, _ = apply_retags(theses, [{"ticker": "MSFT", "sleeve": "core", "horizon": "years",
                                        "reason": "thesis intact: cloud growth"}], date="2026-12-04",
                              check=lambda r: None)
    assert due_reviews(updated, "2026-12-04") == []
    from bot.agents.base import load_prompt
    assert "same sleeve" in load_prompt("cio_orders")


def test_a_new_buy_that_changes_the_sleeve_is_recorded():
    """M4: a superseding BUY with a different sleeve leaves a retag_history entry."""
    existing = {"open": [_open_thesis(ticker="NVDA", sleeve="tactical", horizon="weeks", review_by="2026-12-10")],
                "archived": [], "last_updated": ""}
    updated, _ = apply_session(existing, blotter=[_fill(sleeve="core", horizon="years")],
                               proposals_payload=_proposals(_proposal()), challenger_payload=None,
                               held_qty={"NVDA": 5.0}, date="2026-12-04")
    (t,) = updated["open"]
    assert t["sleeve"] == "core"
    assert t["retag_history"][-1]["from"] == "tactical" and t["retag_history"][-1]["to"] == "core"
    _assert_schema_valid(write_theses(Path("unused"), updated, persist=False, now=_now))
