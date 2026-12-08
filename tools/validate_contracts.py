"""Validates every file under data/ against its schemas/*.json contract.

Unlike tools/validate_fixtures.py (which checks hand-authored test fixtures),
this runs against whatever the bot actually wrote on its last invocation -
it is the gate that proves the Scribe's output, not a canned example, is
schema-valid.

Only files with a known contract are checked; data/transcripts/*.json all
validate against transcript.json, data/dashboard.json against dashboard.json,
data/theses.json against theses.json when it exists.
Anything else under data/ (trades.json, lessons.json, events.json, ...) has
no schemas/*.json contract of its own yet - schemas/ is scoped to agent
outputs (CLAUDE.md's target layout) - so this tool does not fail on their
absence or shape; it only validates what has a schema to validate against.

    python -m tools.validate_contracts data/
"""

import argparse
import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

SCHEMA_DIR = Path("schemas")


class Report:
    def __init__(self) -> None:
        self.checks = 0
        self.failures = 0

    def ok(self, message: str) -> None:
        self.checks += 1
        print(f"[ok] {message}")

    def fail(self, message: str) -> None:
        self.checks += 1
        self.failures += 1
        print(f"[fail] {message}")


def _validate_one(path: Path, schema_name: str, schema_dir: Path, report: Report) -> None:
    try:
        instance = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        report.fail(f"{path}: does not parse as JSON - {e}")
        return

    schema_path = schema_dir / f"{schema_name}.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    errors = sorted(Draft202012Validator(schema).iter_errors(instance), key=lambda e: list(e.path))
    if errors:
        for error in errors:
            location = "/".join(str(p) for p in error.path) or "(root)"
            report.fail(f"{path}: violates {schema_path.name} at {location} - {error.message}")
        return

    report.ok(f"{path} conforms to {schema_path.name}")


def validate_contracts(data_dir: Path, schema_dir: Path = SCHEMA_DIR) -> int:
    report = Report()

    dashboard_path = data_dir / "dashboard.json"
    if dashboard_path.exists():
        _validate_one(dashboard_path, "dashboard", schema_dir, report)
    else:
        report.fail(f"{dashboard_path}: missing")

    # Soft, unlike dashboard.json above: theses.json legitimately does not
    # exist until the firm's first BUY fills, and a fresh clone failing this
    # gate would teach whoever ran it to ignore the gate.
    theses_path = data_dir / "theses.json"
    if theses_path.exists():
        _validate_one(theses_path, "theses", schema_dir, report)

    transcripts_dir = data_dir / "transcripts"
    transcripts = sorted(transcripts_dir.glob("*.json")) if transcripts_dir.is_dir() else []
    if not transcripts:
        report.fail(f"{transcripts_dir}/: no transcripts found")
    for path in transcripts:
        _validate_one(path, "transcript", schema_dir, report)

    print(f"\n{report.checks - report.failures}/{report.checks} checks passed.")
    return 1 if report.failures else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_dir", nargs="?", type=Path, default=Path("data"))
    parser.add_argument("--schema-dir", type=Path, default=SCHEMA_DIR)
    args = parser.parse_args()
    sys.exit(validate_contracts(args.data_dir, args.schema_dir))


if __name__ == "__main__":
    main()
