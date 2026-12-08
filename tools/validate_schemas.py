"""Validates that every file in schemas/ is itself a legal JSON Schema.

Phase 0 authored nine contracts before any agent existed. A typo in one of
them would otherwise surface as a confusing structured-output 400 at the
first live API call, months later.

    python -m tools.validate_schemas schemas/
"""

import argparse
import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator


def validate_schemas(schema_dir: Path) -> int:
    schema_files = sorted(schema_dir.glob("*.json"))
    if not schema_files:
        print(f"[fail] No .json files found in {schema_dir}")
        return 1

    failures = 0
    for path in schema_files:
        try:
            schema = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            print(f"[fail] {path.name}: not valid JSON - {e}")
            failures += 1
            continue

        try:
            Draft202012Validator.check_schema(schema)
        except Exception as e:
            print(f"[fail] {path.name}: not a valid JSON Schema - {e}")
            failures += 1
            continue

        print(f"[ok] {path.name}")

    print(f"\n{len(schema_files) - failures}/{len(schema_files)} schemas valid.")
    return 1 if failures else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("schema_dir", nargs="?", type=Path, default=Path("schemas"))
    args = parser.parse_args()
    sys.exit(validate_schemas(args.schema_dir))


if __name__ == "__main__":
    main()
