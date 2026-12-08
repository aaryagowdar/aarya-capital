"""Shared helpers for the fakes.

Fixtures were captured with pydantic's `model_dump(mode="json")`, which turns
the SDK's models into plain dicts and its datetimes into ISO strings. The
fakes have to hand consumers something that behaves like the real model, so
these helpers put the attribute access and the datetimes back.

What is deliberately NOT restored: prices and quantities. alpaca-py keeps
those as `str` on the real models (`account.cash == "3.11"`, `pos.qty == "54"`)
and every consumer wraps them in `float()`, so leaving them as strings is the
faithful behavior, not a shortcut.
"""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

# Matches an ISO-8601 datetime, optionally fractional, with a Z/offset suffix.
# Deliberately requires the time component so plain dates stay strings.
_ISO_DATETIME = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$"
)


def _coerce(value: Any) -> Any:
    if isinstance(value, str) and _ISO_DATETIME.match(value):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    return value


class Namespace:
    """Attribute access over a fixture dict, mirroring an alpaca-py model.

    Also supports `in`, `[]` and `.get()` so the handful of places where the
    real SDK returns a mapping rather than a model work the same way.
    """

    def __init__(self, data: dict) -> None:
        self._data = data
        for key, value in data.items():
            setattr(self, key, wrap(value))

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def __contains__(self, key: str) -> bool:
        return key in self._data

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def __repr__(self) -> str:
        preview = ", ".join(sorted(self._data)[:4])
        return f"<Namespace {preview}{'...' if len(self._data) > 4 else ''}>"


def wrap(value: Any) -> Any:
    """Recursively turn fixture JSON into attribute-accessible objects."""
    if isinstance(value, dict):
        return Namespace(value)
    if isinstance(value, list):
        return [wrap(v) for v in value]
    return _coerce(value)


def load_fixture(fixtures_dir: Path, name: str) -> Any:
    """Read one fixture file as raw JSON. Raises if it is missing - a fake
    silently serving `{}` for an absent fixture is how a test ends up
    asserting against nothing at all."""
    path = Path(fixtures_dir) / name
    if not path.exists():
        raise FileNotFoundError(
            f"Fixture {name} not found in {fixtures_dir}. "
            "Run `python -m tools.record_fixtures` during market hours, or "
            "check tools/validate_fixtures.py for which files a scenario needs."
        )
    return json.loads(path.read_text(encoding="utf-8"))
