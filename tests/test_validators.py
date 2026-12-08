"""The two validators are Phase 1's gate, and every later phase's gate too.
A validator that cannot fail is not a gate, so these tests feed each one
something broken and assert it says so."""

import json
import shutil

from tools.validate_fixtures import validate_fixtures
from tools.validate_schemas import validate_schemas

SCHEMA_DIR_NAME = "schemas"


def test_real_fixtures_pass(fixtures_root):
    assert validate_fixtures(fixtures_root, _schemas()) == 0


def test_real_schemas_pass():
    assert validate_schemas(_schemas()) == 0


def _schemas():
    from pathlib import Path
    return Path(__file__).parent.parent / SCHEMA_DIR_NAME


# -- validate_schemas ------------------------------------------------------

def test_invalid_schema_is_rejected(tmp_path):
    """`type` must be a string or list of strings; 7 is neither."""
    (tmp_path / "broken.json").write_text(json.dumps({"type": 7}), encoding="utf-8")

    assert validate_schemas(tmp_path) == 1


def test_unparseable_schema_is_rejected(tmp_path):
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")

    assert validate_schemas(tmp_path) == 1


def test_empty_schema_dir_is_rejected(tmp_path):
    assert validate_schemas(tmp_path) == 1


# -- validate_fixtures -----------------------------------------------------

def test_missing_fixture_file_is_caught(fixtures_root, tmp_path):
    staged = _stage(fixtures_root, tmp_path)
    (staged / "market_closed" / "account.json").unlink()

    assert validate_fixtures(staged, _schemas()) == 1


def test_missing_scenario_directory_is_caught(fixtures_root, tmp_path):
    staged = _stage(fixtures_root, tmp_path)
    shutil.rmtree(staged / "all_feeds_dead")

    assert validate_fixtures(staged, _schemas()) == 1


def test_missing_recorded_session_is_caught(fixtures_root, tmp_path):
    """If nobody has run record_fixtures during market hours, say so loudly
    rather than passing a suite that asserts against nothing."""
    staged = _stage(fixtures_root, tmp_path)
    for session in staged.glob("session_*_open"):
        shutil.rmtree(session)

    assert validate_fixtures(staged, _schemas()) == 1


def test_corrupt_json_fixture_is_caught(fixtures_root, tmp_path):
    staged = _stage(fixtures_root, tmp_path)
    (staged / "empty_portfolio" / "positions.json").write_text("{not json", encoding="utf-8")

    assert validate_fixtures(staged, _schemas()) == 1


def test_malformed_rss_fixture_is_caught(fixtures_root, tmp_path):
    staged = _stage(fixtures_root, tmp_path)
    (staged / "all_feeds_dead" / "google_rss_fda_approval.xml").write_text(
        "<rss><channel><title>unclosed", encoding="utf-8"
    )

    assert validate_fixtures(staged, _schemas()) == 1


def test_rss_fixture_that_is_really_an_error_page_is_caught(fixtures_root, tmp_path):
    """A 503 page saved as .xml is well-formed XML, so a pure well-formedness
    check passes it. That is the realistic way an RSS fixture goes bad, so the
    root element has to be checked too."""
    staged = _stage(fixtures_root, tmp_path)
    (staged / "market_closed" / "google_rss_earnings_report.xml").write_text(
        "<html><body><h1>503 Service Unavailable</h1></body></html>", encoding="utf-8"
    )

    assert validate_fixtures(staged, _schemas()) == 1


def test_agent_response_violating_its_schema_is_caught(fixtures_root, tmp_path):
    """conviction_1to10 is an enum of 1-10 because structured outputs don't
    support numeric ranges (DECISIONS C5). 11 must be rejected."""
    staged = _stage(fixtures_root, tmp_path)
    path = staged / "agent_responses" / "cio_proposals__claude-sonnet-5.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["proposals"][0]["conviction_1to10"] = 11
    path.write_text(json.dumps(payload), encoding="utf-8")

    assert validate_fixtures(staged, _schemas()) == 1


def test_agent_response_with_extra_property_is_caught(fixtures_root, tmp_path):
    """additionalProperties: false is required on every object, so a stray
    key is a contract violation rather than harmless extra data."""
    staged = _stage(fixtures_root, tmp_path)
    path = staged / "agent_responses" / "risk__claude-haiku-4-5.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["verdicts"][0]["unexpected_key"] = "surprise"
    path.write_text(json.dumps(payload), encoding="utf-8")

    assert validate_fixtures(staged, _schemas()) == 1


def test_missing_agent_response_is_caught(fixtures_root, tmp_path):
    staged = _stage(fixtures_root, tmp_path)
    (staged / "agent_responses" / "grader__claude-haiku-4-5.json").unlink()

    assert validate_fixtures(staged, _schemas()) == 1


def test_misnamed_agent_response_is_caught(fixtures_root, tmp_path):
    """The <agent>__<model>.json convention is how FakeAnthropicClient finds
    responses, so a name that doesn't parse must fail here rather than at
    lookup time in some later phase's test."""
    staged = _stage(fixtures_root, tmp_path)
    responses = staged / "agent_responses"
    (responses / "researcher__claude-haiku-4-5.json").rename(responses / "researcher.json")

    assert validate_fixtures(staged, _schemas()) == 1


def _stage(fixtures_root, tmp_path):
    """Copy the real fixtures somewhere writable so a test can break one."""
    staged = tmp_path / "fixtures"
    shutil.copytree(fixtures_root, staged)
    return staged


# -- check_cache_discipline -------------------------------------------------
#
# The same rule as above, applied to the C1 gate: caching fails silently, so a
# gate that cannot fail would leave the whole design unverified while printing
# six green ticks.

def test_the_cache_gate_passes_on_the_real_pipeline(session_dir):
    from tools.check_cache_discipline import check_cache_discipline

    assert check_cache_discipline(session_dir) == 0


def test_the_cache_gate_catches_a_block_below_the_floor(session_dir, monkeypatch):
    import tools.check_cache_discipline as gate

    monkeypatch.setattr(gate, "HAIKU_MIN_CACHEABLE_TOKENS", 10_000_000)

    assert gate.check_cache_discipline(session_dir) == 1


def test_the_cache_gate_catches_a_per_call_timestamp(session_dir, monkeypatch):
    """The failure this gate exists for: something computed per call lands
    above the breakpoint, every call writes a fresh cache, nothing errors and
    the bill quietly doubles."""
    from datetime import datetime, timezone

    import bot.pipeline as pipeline
    from tools.check_cache_discipline import check_cache_discipline

    real = pipeline.build_shared_block
    monkeypatch.setattr(
        pipeline, "build_shared_block",
        lambda data: f"{real(data)}\ngenerated at {datetime.now(timezone.utc).isoformat()}",
    )

    assert check_cache_discipline(session_dir) == 1


# -- estimate_cost ----------------------------------------------------------

def test_the_cost_estimate_runs_over_both_sessions(session_dir, fixtures_root):
    from tools.estimate_cost import estimate_cost

    assert estimate_cost(session_dir, fixtures_root / "market_closed", 42) == 0


def test_the_cost_model_charges_a_cache_write_then_reads(session_dir):
    """Caches are scoped per model: the first call of a tier pays the 1.25x
    write and every later call of that tier pays the 0.1x read. Getting this
    backwards would make the estimate claim savings that never arrive."""
    from bot.agents.base import PRICING_USD_PER_MTOK
    from tools.estimate_cost import price_session

    calls = [
        {"agent": "a", "model": "claude-haiku-4-5", "max_tokens": 800,
         "system": [{"text": "s" * 4500}], "messages": [{"content": "m"}]},
        {"agent": "b", "model": "claude-haiku-4-5", "max_tokens": 800,
         "system": [{"text": "s" * 4500}], "messages": [{"content": "m"}]},
        {"agent": "c", "model": "claude-sonnet-5", "max_tokens": 4000,
         "system": [{"text": "s" * 4500}], "messages": [{"content": "m"}]},
    ]

    rows = price_session(calls, PRICING_USD_PER_MTOK, high=False)

    assert [row["cache"] for row in rows] == ["write", "read", "write"]
    assert rows[0]["usd"] > rows[1]["usd"], "the cached call should be the cheaper one"


def test_cio_schemas_require_sleeve_and_horizon() -> None:
    """Phase 12: Compliance reads the sleeve from the final orders, and the
    close session's proposals ARE its orders, so both contracts carry it."""
    import json
    from pathlib import Path

    from bot.allocation import HORIZONS, SLEEVES

    for name, key in (("cio_proposals.json", "proposals"), ("cio_orders.json", "orders")):
        schema = json.loads((Path("schemas") / name).read_text())
        item = schema["properties"][key]["items"]
        assert "sleeve" in item["required"] and "horizon" in item["required"], name
        assert item["properties"]["sleeve"]["enum"] == list(SLEEVES)
        assert item["properties"]["horizon"]["enum"] == list(HORIZONS)
    orders = json.loads(Path("schemas/cio_orders.json").read_text())
    assert "retags" in orders["required"]
    retag = orders["properties"]["retags"]["items"]
    assert set(retag["required"]) == {"ticker", "sleeve", "horizon", "reason"}
    assert retag["additionalProperties"] is False
