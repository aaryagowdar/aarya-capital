"""The all-day wire: a local SQLite store the collector fills and the session
reads (Phase 11 design, "The wire").

Lives at `<data_dir>/wire/wire.sqlite`, gitignored. It is local state, like a
cache: losing it costs a day of context and nothing else, so every read here
fails soft (invariant 4) - an unreadable store is an empty wire, never a
crashed session.

Times are ISO-8601 UTC strings (`...Z`), which sort lexically, so "since"
queries are plain string comparisons.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

WIRE_DIR = "wire"
WIRE_FILE = "wire.sqlite"
RETENTION_DAYS = 7
SNAPSHOT_DAYS = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    kind TEXT NOT NULL,
    ts TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    tickers TEXT NOT NULL DEFAULT '[]',
    payload TEXT NOT NULL DEFAULT '{}',
    fetched_at TEXT NOT NULL,
    sentiment REAL,
    relevance REAL,
    sent_by TEXT
);
CREATE INDEX IF NOT EXISTS items_ts ON items (ts);
CREATE INDEX IF NOT EXISTS items_kind_ts ON items (kind, ts);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def wire_path(data_dir: Path) -> Path:
    return Path(data_dir) / WIRE_DIR / WIRE_FILE


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Wire:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.executescript(_SCHEMA)
        return conn

    # ------------------------------------------------------------- writing
    def add(self, items: Iterable[dict[str, Any]], *, now: datetime) -> int:
        """Inserts new items, ignores ids already stored. Returns how many were
        new. A malformed item is skipped, never fatal."""
        fetched = iso(now)
        rows = []
        for i in items:
            try:
                rows.append((
                    str(i["id"]), str(i["source"]), str(i["kind"]), str(i["ts"]),
                    str(i["title"])[:300], str(i.get("url") or ""),
                    json.dumps(sorted({str(t).upper() for t in i.get("tickers") or []})),
                    json.dumps(i.get("payload") or {}, sort_keys=True, default=str),
                    fetched,
                ))
            except Exception as exc:  # noqa: BLE001
                logger.warning("[warn] skipping malformed wire item: %s", exc)
        if not rows:
            return 0
        with closing(self._connect()) as conn, conn:
            before = conn.total_changes
            conn.executemany(
                "INSERT OR IGNORE INTO items (id, source, kind, ts, title, url, tickers, payload, fetched_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            return conn.total_changes - before

    def unscored_news(self, *, since: str, limit: int) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            cur = conn.execute(
                "SELECT * FROM items WHERE kind = 'news' AND sent_by IS NULL AND ts >= ?"
                " ORDER BY ts DESC LIMIT ?",
                (since, limit),
            )
            return [_row(r) for r in cur.fetchall()]

    def set_scores(self, scores: Iterable[dict[str, Any]]) -> None:
        """`{id, sentiment, relevance, sent_by, tickers?}`. Tickers found by the
        reader are merged into the provider's, never replace them."""
        with closing(self._connect()) as conn, conn:
            for s in scores:
                extra = [str(t).upper() for t in s.get("tickers") or []]
                row = conn.execute("SELECT tickers FROM items WHERE id = ?", (s["id"],)).fetchone()
                if row is None:
                    continue
                merged = sorted(set(json.loads(row["tickers"])) | set(extra))
                conn.execute(
                    "UPDATE items SET sentiment = ?, relevance = ?, sent_by = ?, tickers = ? WHERE id = ?",
                    (s.get("sentiment"), s.get("relevance"), s.get("sent_by"), json.dumps(merged), s["id"]),
                )

    def prune(self, *, now: datetime, days: int = RETENTION_DAYS) -> int:
        """Drops items older than the retention window - and hourly snapshots
        (screener lists, Reddit counts) after SNAPSHOT_DAYS, since the radar
        only ever reads the latest one and they are ~350 rows an hour."""
        cutoff = iso(now - timedelta(days=days))
        snap_cutoff = iso(now - timedelta(days=SNAPSHOT_DAYS))
        with closing(self._connect()) as conn, conn:
            old = conn.execute("DELETE FROM items WHERE ts < ? AND fetched_at < ?", (cutoff, cutoff)).rowcount
            snaps = conn.execute(
                "DELETE FROM items WHERE kind IN ('screen', 'social') AND ts < ?", (snap_cutoff,)
            ).rowcount
            return old + snaps

    def get_meta(self, key: str, default: Any = None) -> Any:
        try:
            with closing(self._connect()) as conn:
                row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return json.loads(row["value"]) if row else default
        except Exception as exc:  # noqa: BLE001
            logger.warning("[warn] wire meta %s unreadable: %s", key, exc)
            return default

    def set_meta(self, key: str, value: Any) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value, sort_keys=True, default=str)),
            )

    # ------------------------------------------------------------- reading
    def since(self, since: str, *, kinds: Iterable[str] | None = None) -> list[dict[str, Any]]:
        """Every item at or after `since`, oldest first. **Fails soft**: the
        session must run on an empty wire exactly as it ran before Phase 11."""
        if not self.path.exists():
            return []
        try:
            with closing(self._connect()) as conn:
                if kinds:
                    kinds = list(kinds)
                    marks = ",".join("?" * len(kinds))
                    cur = conn.execute(
                        f"SELECT * FROM items WHERE ts >= ? AND kind IN ({marks}) ORDER BY ts, id",
                        (since, *kinds),
                    )
                else:
                    cur = conn.execute("SELECT * FROM items WHERE ts >= ? ORDER BY ts, id", (since,))
                return [_row(r) for r in cur.fetchall()]
        except Exception as exc:  # noqa: BLE001
            logger.warning("[warn] wire unreadable, treating it as empty: %s", exc)
            return []

    def stats(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"items": 0}
        with closing(self._connect()) as conn:
            total = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
            kinds = dict(conn.execute("SELECT kind, COUNT(*) FROM items GROUP BY kind").fetchall())
            scored = conn.execute("SELECT COUNT(*) FROM items WHERE sent_by IS NOT NULL").fetchone()[0]
        return {"items": total, "by_kind": kinds, "scored": scored}


def _row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["tickers"] = json.loads(d.get("tickers") or "[]")
    d["payload"] = json.loads(d.get("payload") or "{}")
    return d


__all__ = ["Wire", "wire_path", "iso", "RETENTION_DAYS"]
