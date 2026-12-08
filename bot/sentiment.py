"""Per-headline sentiment and ticker tagging (Phase 11 design, "Sentiment").

The local model reads headlines in batches and returns, per headline, the
tickers it is *about*, a sentiment for those stocks in [-1, 1], and a relevance
to a stock investor in [0, 1]. It runs through the router as agent
`sentiment` (bot/models.toml), so it is the laptop's model at $0.

If that chain fails, a small finance lexicon scores the headline instead and
marks it `sent_by: "lexicon"` - cruder, but a dead model must never mean an
unscored wire. Tickers then come only from what the provider attached.

Nothing here can place or block an order; the scores are inputs to the radar,
which is itself only material for the Researcher.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Callable, Iterable, Sequence

logger = logging.getLogger(__name__)

BATCH_SIZE = 20
MAX_TICKERS_PER_ITEM = 3
SENTIMENT_MAX_TOKENS = 2500

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["i", "tickers", "sentiment", "relevance"],
                "properties": {
                    "i": {"type": "integer"},
                    "tickers": {"type": "array", "items": {"type": "string"}},
                    "sentiment": {"type": "number"},
                    "relevance": {"type": "number"},
                },
            },
        }
    },
}

SYSTEM = """You tag financial headlines for an equity research desk.

For each numbered headline return:
- tickers: the US-listed stock or ETF symbols the headline is primarily ABOUT (at most 3). Use the symbol, not the company name. A headline about the whole market or the economy gets []. Never guess a symbol you are not sure of.
- sentiment: what the news means for those stocks (or for US stocks generally if tickers is empty), from -1.0 (clearly bad) through 0 (neutral or mixed) to 1.0 (clearly good). Judge the news, not the tone of the writing.
- relevance: how much a stock investor should care, from 0.0 (noise, lifestyle, politics with no market angle) to 1.0 (earnings, guidance, M&A, FDA, major contract, rating change, insider or regulatory action).

Return every headline's number exactly once."""

_POS = {
    "beat", "beats", "surge", "surges", "soar", "soars", "jump", "jumps", "rally", "rallies", "record",
    "upgrade", "upgrades", "upgraded", "raises", "raised", "boost", "boosts", "approval", "approved",
    "wins", "win", "strong", "growth", "profit", "outperform", "buyback", "climbs", "gains", "tops",
    "exceeds", "bullish", "expands", "partnership", "contract", "acquire", "acquires",
}
_NEG = {
    "miss", "misses", "plunge", "plunges", "sink", "sinks", "fall", "falls", "slide", "slides", "drop",
    "drops", "downgrade", "downgrades", "downgraded", "cut", "cuts", "lowers", "lowered", "weak", "loss",
    "losses", "lawsuit", "probe", "investigation", "recall", "fraud", "bankruptcy", "layoffs", "warning",
    "warns", "tumbles", "bearish", "decline", "declines", "halt", "delay", "delays", "subpoena", "fine",
}
_WORD = re.compile(r"[a-z]+")


def lexicon_score(text: str) -> float:
    words = _WORD.findall((text or "").lower())
    pos = sum(w in _POS for w in words)
    neg = sum(w in _NEG for w in words)
    if pos == neg:
        return 0.0
    return round(max(-1.0, min(1.0, (pos - neg) / (pos + neg))) * 0.6, 3)


def _clamp(v: Any, lo: float, hi: float) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return max(lo, min(hi, f))


def score_items(
    items: Sequence[dict[str, Any]],
    llm: Any | None,
    *,
    known_tickers: set[str] | None = None,
    budget_s: float = 240.0,
    clock: Callable[[], float] = time.monotonic,
) -> list[dict[str, Any]]:
    """`[{id, sentiment, relevance, sent_by, tickers}]`. Never raises.

    With a working model, items are scored batch by batch until the time
    budget runs out, and **the rest are left out** - they stay unscored in the
    wire and the next run takes them, because a lexicon score written now
    would be permanent. Only when there is no model, or it fails, does the
    lexicon score everything that remains."""
    started = clock()
    out: list[dict[str, Any]] = []
    model_down = llm is None
    for start in range(0, len(items), BATCH_SIZE):
        batch = list(items[start:start + BATCH_SIZE])
        if model_down:
            out.extend(_lexicon(i) for i in batch)
            continue
        if clock() - started >= budget_s:
            break
        try:
            out.extend(_model_batch(batch, llm, known_tickers))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[warn] sentiment model batch failed, using the lexicon: %s", exc)
            model_down = True
            out.extend(_lexicon(i) for i in batch)
    return out


def _lexicon(item: dict[str, Any]) -> dict[str, Any]:
    text = f"{item.get('title', '')} {(item.get('payload') or {}).get('summary', '')}"
    return {"id": item["id"], "sentiment": lexicon_score(text), "relevance": None,
            "sent_by": "lexicon", "tickers": []}


def _model_batch(batch: list[dict[str, Any]], llm: Any, known: set[str] | None) -> list[dict[str, Any]]:
    lines = []
    for n, item in enumerate(batch):
        hint = f" [provider tags: {', '.join(item.get('tickers') or [])}]" if item.get("tickers") else ""
        lines.append(f"{n}. {item.get('title', '')}{hint}")
    response = llm.messages.create(
        agent="sentiment",
        system=SYSTEM,
        messages=[{"role": "user", "content": "\n".join(lines)}],
        max_tokens=SENTIMENT_MAX_TOKENS,
        output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
    )
    text = "".join(getattr(b, "text", "") for b in getattr(response, "content", []) or [])
    data = json.loads(text)
    served = str(getattr(response, "served_by", "") or getattr(response, "model", "") or "model")
    by_index: dict[int, dict[str, Any]] = {}
    for row in data.get("items", []):
        try:
            idx = int(row["i"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= idx < len(batch) and idx not in by_index:
            by_index[idx] = row
    out = []
    for n, item in enumerate(batch):
        row = by_index.get(n)
        if row is None:
            out.append(_lexicon(item))
            continue
        tickers = []
        for t in row.get("tickers") or []:
            sym = str(t).upper().strip().lstrip("$")
            if not re.fullmatch(r"[A-Z]{1,5}", sym):
                continue
            if known is not None and sym not in known:
                continue
            if sym not in tickers:
                tickers.append(sym)
        out.append({
            "id": item["id"],
            "sentiment": _clamp(row.get("sentiment"), -1.0, 1.0),
            "relevance": _clamp(row.get("relevance"), 0.0, 1.0),
            "sent_by": served,
            "tickers": tickers[:MAX_TICKERS_PER_ITEM],
        })
    return out


__all__ = ["score_items", "lexicon_score", "SCHEMA", "BATCH_SIZE"]
