"""Read and write data/strategy/*.json for the Phase 12 memory stores.

Reads fail soft (invariant 4): a missing or corrupt file is the empty shape
and a `[warn]`, never an exception - the firm runs on with less memory rather
than not at all.
"""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

STRATEGY_DIR = "strategy"


def load_json(data_dir: Path, name: str, empty: dict[str, Any]) -> dict[str, Any]:
    path = Path(data_dir) / STRATEGY_DIR / name
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and all(isinstance(data.get(k), type(v)) for k, v in empty.items()):
                return data
            logger.warning("[warn] %s has an unexpected shape; starting empty", path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] %s unreadable; starting empty: %s", path, exc)
    return copy.deepcopy(empty)


def save_json(data_dir: Path, name: str, payload: dict[str, Any]) -> None:
    path = Path(data_dir) / STRATEGY_DIR / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
