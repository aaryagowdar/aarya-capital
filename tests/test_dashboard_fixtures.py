"""The two dashboard fixtures must conform to schemas/dashboard.json.

The terminal's TypeScript types are generated from that schema, so the UI is
compiled against it either way. What nothing else checks is whether the
*fixtures* still match: a fixture that drifts from the contract makes the whole
dashboard suite green while asserting against a shape the Scribe never writes.
The degenerate one carries a second job - it is the "first week of the firm"
state, and every array in it must actually be empty, or the test that proves
the UI survives an empty session is quietly testing a populated one.
"""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

FIXTURES = Path(__file__).parent / "fixtures"
SCHEMA_PATH = Path(__file__).parent.parent / "schemas" / "dashboard.json"


@pytest.fixture(scope="module")
def validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["dashboard_golden", "dashboard_degenerate"])
def test_fixture_conforms_to_schema(name: str, validator: Draft202012Validator) -> None:
    errors = sorted(validator.iter_errors(_load(name)), key=lambda e: list(e.path))
    assert not errors, "\n".join(
        f"{'/'.join(str(p) for p in e.path) or '(root)'}: {e.message}" for e in errors
    )


def test_golden_populates_every_region_the_dashboard_gate_asserts() -> None:
    """The golden fixture only earns its name if it is genuinely populated.

    An assertion like "the equity curve is non-empty" passes trivially against a
    fixture that lost its series in an edit, and nothing downstream would notice.
    """
    golden = _load("dashboard_golden")
    assert golden["top_story"]["headline"]
    assert golden["recent_trades"]
    assert golden["holdings"] and golden["indices"]
    for timeframe in ("1D", "1W", "1M", "1Y"):
        assert len(golden["equity"]["series"][timeframe]) >= 2, timeframe


def test_degenerate_is_actually_degenerate() -> None:
    """No trades, no events, one holding, one session - the first-week state."""
    degenerate = _load("dashboard_degenerate")
    assert degenerate["recent_trades"] == []
    assert degenerate["events"] == []
    assert degenerate["indices"] == []
    assert degenerate["agents"] == []
    assert degenerate["lessons"] == []
    assert degenerate["verdicts"] == {"compliance": [], "risk": []}
    assert len(degenerate["holdings"]) == 1
    assert degenerate["top_story"] == {"headline": "", "subline": ""}
    assert all(series == [] for series in degenerate["equity"]["series"].values())
