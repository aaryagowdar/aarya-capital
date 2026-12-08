"""The market radar: what the whole market is talking about, ranked (Phase 11
design, "The radar").

Reads the all-day wire at gather time and turns it into a ranked list of
tickers the firm does not hold, each with the evidence behind its rank. It
replaces nothing: it widens the funnel that used to be "held names plus eight
fixed topic searches", which is why the same six tickers kept coming back.

Pure functions of their inputs (wire items, the asset table, bars); the only
I/O is the injected `fetch_bars`/`fetch_prices` pair, which is batched and
fails soft like every feed. An empty wire produces an empty radar, and the
session runs exactly as it did before Phase 11.

The quality filter is the spirit of the charter made concrete: no warrants,
rights or units, no leveraged or inverse ETFs, nothing under $5 or thinly
traded. A 300% warrant gainer at $0.03 obeys every Compliance limit and is
still not what "aggressive growth, but diversified" means.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Sequence

from bot.agents.compliance import is_leveraged_or_inverse
from bot.sentiment import lexicon_score
from bot.wire import iso

RADAR_SIZE = 30
PRE_RANK = 70            # names given a bars check before the final cut
MIN_PRICE = 5.0
MIN_DOLLAR_VOLUME = 10_000_000.0
HEADLINES_PER_TICKER = 3
HEADLINE_TICKERS = 15
CONGRESS_PER_MEMBER = 3

NEWS_WINDOW_HOURS = {"open": 36, "close": 24}
INSIDER_WINDOW_DAYS = 10
CONGRESS_WINDOW_DAYS = 30

# Default weights. The Weekly Reviewer may retune them inside WEIGHT_BOUNDS
# (bot/playbook.py validates); attention from Reddit is capped low on purpose
# so a pure meme spike cannot top the list on its own.
DEFAULT_WEIGHTS: dict[str, float] = {
    "attention": 0.25,
    "breadth": 0.15,
    "sentiment": 0.15,
    "reddit": 0.08,
    "insider": 0.15,
    "congress": 0.05,
    "screen": 0.10,
    "analyst": 0.07,
}
WEIGHT_BOUNDS: dict[str, tuple[float, float]] = {
    "attention": (0.05, 0.40),
    "breadth": (0.0, 0.30),
    "sentiment": (0.0, 0.35),
    "reddit": (0.0, 0.12),
    "insider": (0.0, 0.35),
    "congress": (0.0, 0.20),
    "screen": (0.0, 0.25),
    "analyst": (0.0, 0.20),
}

_PLAIN_SYMBOL = re.compile(r"^[A-Z]{1,5}$")
# Leverage and inverse products are judged by Compliance's own rule 7 test, so
# the radar and the rule gate can never disagree about what counts. The radar
# additionally drops instruments that are not companies or plain funds.
_EXCLUDED_NAME = re.compile(r"(?i)\b(volatility|vix|warrants?|rights?|units?|acquisition corp)\b")


def clean_weights(weights: dict[str, Any] | None) -> dict[str, float]:
    """Defaults overlaid with any valid override, each clamped to its bound,
    then normalised to sum to 1. Unknown keys are ignored."""
    out = dict(DEFAULT_WEIGHTS)
    for key, value in (weights or {}).items():
        if key not in WEIGHT_BOUNDS:
            continue
        try:
            v = float(value)
        except (TypeError, ValueError):
            continue
        lo, hi = WEIGHT_BOUNDS[key]
        out[key] = max(lo, min(hi, v))
    total = sum(out.values()) or 1.0
    return {k: round(v / total, 4) for k, v in out.items()}


def eligible_symbol(symbol: str, assets: dict[str, Sequence[str]]) -> bool:
    if not _PLAIN_SYMBOL.match(symbol):
        return False
    if not assets:
        return True  # no asset table yet: price/volume still filter later
    entry = assets.get(symbol)
    if entry is None:
        return False
    name = str(entry[0] if entry else "")
    return not _EXCLUDED_NAME.search(name) and not is_leveraged_or_inverse(symbol, name)


def _source_family(source: str) -> str:
    return source.split(":")[0] if not source.startswith("google:") else "google"


def aggregate(
    items: Iterable[dict[str, Any]],
    *,
    now: datetime,
    session: str = "open",
) -> dict[str, dict[str, Any]]:
    """Per-ticker evidence from wire items. Windows differ by kind: a day and a
    half of news for the open (overnight included), ten days of insider buys,
    a month of congressional disclosures."""
    news_cut = iso(now - timedelta(hours=NEWS_WINDOW_HOURS.get(session, 24)))
    insider_cut = iso(now - timedelta(days=INSIDER_WINDOW_DAYS))
    congress_cut = iso(now - timedelta(days=CONGRESS_WINDOW_DAYS))

    agg: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "news": 0, "news_weight": 0.0, "sent_num": 0.0, "sent_den": 0.0, "sources": set(),
        "headlines": [], "reddit": None, "insider_value": 0.0, "insider_buyers": set(),
        "cluster": None, "congress_buys": 0, "congress_sells": 0, "screens": {}, "analyst": None,
    })
    latest_social: dict[str, tuple[str, dict[str, Any]]] = {}
    latest_screen_ts = ""
    screens: list[dict[str, Any]] = []
    seen_titles: dict[str, set[str]] = defaultdict(set)

    for item in items:
        kind, ts = item.get("kind"), str(item.get("ts") or "")
        tickers = [t for t in item.get("tickers") or [] if t]
        if kind == "news" and ts >= news_cut:
            title_key = re.sub(r"\W+", " ", str(item.get("title", "")).lower()).strip()[:80]
            rel = item.get("relevance")
            rel = 0.5 if rel is None else float(rel)
            sent = item.get("sentiment")
            if sent is None:
                sent = lexicon_score(f"{item.get('title', '')} {(item.get('payload') or {}).get('summary', '')}")
            for t in tickers[:3]:
                if title_key in seen_titles[t]:
                    continue  # the same story syndicated across outlets counts once
                seen_titles[t].add(title_key)
                a = agg[t]
                a["news"] += 1
                a["news_weight"] += rel
                a["sent_num"] += float(sent) * max(rel, 0.1)
                a["sent_den"] += max(rel, 0.1)
                a["sources"].add(_source_family(str(item.get("source", ""))))
                a["headlines"].append((ts, rel, float(sent), str(item.get("title", "")), str(item.get("source", ""))))
        elif kind == "social":
            for t in tickers:
                if t not in latest_social or ts > latest_social[t][0]:
                    latest_social[t] = (ts, item.get("payload") or {})
        elif kind == "insider" and ts >= insider_cut:
            for t in tickers:
                p = item.get("payload") or {}
                agg[t]["insider_value"] += float(p.get("value") or 0.0)
                agg[t]["insider_buyers"].add(str(p.get("owner") or ""))
        elif kind == "insider_cluster" and ts >= insider_cut:
            for t in tickers:
                agg[t]["cluster"] = item.get("payload") or {}
        elif kind == "congress" and ts >= congress_cut:
            tx = str((item.get("payload") or {}).get("transaction", "")).lower()
            for t in tickers:
                if "purchase" in tx or tx == "buy":
                    agg[t]["congress_buys"] += 1
                elif "sale" in tx or tx == "sell":
                    agg[t]["congress_sells"] += 1
        elif kind == "screen":
            screens.append(item)
            latest_screen_ts = max(latest_screen_ts, ts)
        elif kind == "analyst":
            for t in tickers:
                agg[t]["analyst"] = item.get("payload") or {}

    # Only the most recent screener snapshot counts: "most active an hour ago"
    # is not evidence about now.
    if latest_screen_ts:
        snap_hour = latest_screen_ts[:13]
        for item in screens:
            if str(item.get("ts", ""))[:13] != snap_hour:
                continue
            p = item.get("payload") or {}
            for t in item.get("tickers") or []:
                agg[t]["screens"][str(p.get("list"))] = {"rank": p.get("rank"), "pct": p.get("pct")}

    for t, (_, p) in latest_social.items():
        agg[t]["reddit"] = p
    return dict(agg)


def score(evidence: dict[str, Any], weights: dict[str, float]) -> tuple[float, dict[str, float]]:
    """0..1 composite plus the per-signal parts (shown to the desk, so a rank is
    never a black box)."""
    parts: dict[str, float] = {}
    parts["attention"] = min(math.log1p(evidence["news_weight"]) / math.log1p(8.0), 1.0)
    parts["breadth"] = min(len(evidence["sources"]) / 5.0, 1.0)
    sentiment = evidence["sent_num"] / evidence["sent_den"] if evidence["sent_den"] else 0.0
    parts["sentiment"] = (sentiment + 1.0) / 2.0 if evidence["news"] else 0.0
    reddit = evidence.get("reddit") or {}
    mentions = float(reddit.get("mentions") or 0)
    before = float(reddit.get("mentions_24h_ago") or 0)
    surge = max(0.0, min((mentions - before) / max(before, 10.0), 1.0))
    parts["reddit"] = min(0.6 * min(math.log1p(mentions) / math.log1p(300.0), 1.0) + 0.4 * surge, 1.0)
    insider = evidence["insider_value"]
    cluster = evidence.get("cluster")
    parts["insider"] = min((math.log10(insider) / 7.0 if insider > 1 else 0.0) + (0.4 if cluster else 0.0), 1.0)
    parts["congress"] = min(evidence["congress_buys"] / 3.0, 1.0)
    sc = evidence["screens"]
    active = sc.get("most_active", {}).get("rank")
    parts["screen"] = 1.0 if ("gainer" in sc or "loser" in sc) else (
        max(0.0, 1.0 - (float(active) - 1) / 50.0) if active else 0.0)
    analyst = evidence.get("analyst") or {}
    total = sum(float(analyst.get(k) or 0) for k in ("buy", "hold", "sell"))
    parts["analyst"] = max(0.0, (float(analyst.get("buy") or 0) / total - 0.5) * 2.0) if total else 0.0
    composite = sum(weights[k] * parts[k] for k in weights)
    return round(composite, 4), {k: round(v, 3) for k, v in parts.items()}


def has_substance(evidence: dict[str, Any]) -> bool:
    """A name must have *something to read* - a news story, an insider buy, a
    congressional disclosure - to make the radar. Being on a screener or on
    Reddit alone is attention, not information."""
    return bool(evidence["news"] or evidence["insider_value"] or evidence.get("cluster") or evidence["congress_buys"])


def build_radar(
    items: Sequence[dict[str, Any]],
    *,
    assets: dict[str, Sequence[str]],
    held: Iterable[str],
    now: datetime,
    session: str,
    fetch_bars: Callable[[list[str]], dict[str, list[dict[str, Any]]]],
    fetch_prices: Callable[[list[str]], dict[str, float]],
    weights: dict[str, Any] | None = None,
    size: int = RADAR_SIZE,
) -> dict[str, Any]:
    """`{"rows", "held_rows", "headlines", "bars", "prices", "weights", "stats"}`.

    `rows` are the top `size` non-held names, best first. `held_rows` is the
    same evidence for names the firm owns (the CIO should hear the wire on its
    own book too). `bars`/`prices` are what was fetched for the cut, so the
    caller can compute the Analyst's quant columns without a second fetch.
    """
    w = clean_weights(weights)
    held_set = {str(h).upper() for h in held}
    evidence = aggregate(items, now=now, session=session)

    scored = []
    for ticker, ev in evidence.items():
        if not eligible_symbol(ticker, assets) or not has_substance(ev):
            continue
        composite, parts = score(ev, w)
        scored.append((composite, ticker, parts))
    scored.sort(key=lambda r: (-r[0], r[1]))

    held_scored = [r for r in scored if r[1] in held_set]
    pre = [r for r in scored if r[1] not in held_set][:PRE_RANK]

    want = [t for _, t, _ in pre] + [t for _, t, _ in held_scored]
    bars = fetch_bars(want) if want else {}
    prices = fetch_prices(want) if want else {}

    rows, dropped = [], 0
    for composite, ticker, parts in pre:
        if len(rows) >= size:
            break
        liquid, price, dollar_vol = _liquidity(bars.get(ticker) or [], prices.get(ticker))
        if not liquid:
            dropped += 1
            continue
        rows.append(_row(ticker, composite, parts, evidence[ticker], assets, price, dollar_vol))
    held_rows = [
        _row(t, c, p, evidence[t], assets, prices.get(t), None) for c, t, p in held_scored
    ]

    headline_names = [r["ticker"] for r in rows[:HEADLINE_TICKERS]] + [r["ticker"] for r in held_rows]
    headlines = {t: _top_headlines(evidence[t]) for t in headline_names if evidence[t]["headlines"]}
    return {
        "rows": rows,
        "held_rows": held_rows,
        "headlines": headlines,
        "bars": bars,
        "prices": prices,
        "weights": w,
        "stats": {"tickers_seen": len(evidence), "eligible": len(scored), "illiquid_dropped": dropped},
    }


def _liquidity(series: list[dict[str, Any]], price: float | None) -> tuple[bool, float | None, float | None]:
    recent = series[-20:]
    if price is None and recent:
        price = recent[-1].get("close")
    if not recent or price is None:
        return False, price, None
    dollar = sum(float(b.get("close") or 0) * float(b.get("volume") or 0) for b in recent) / len(recent)
    return (float(price) >= MIN_PRICE and dollar >= MIN_DOLLAR_VOLUME), float(price), dollar


def _row(
    ticker: str, composite: float, parts: dict[str, float], ev: dict[str, Any],
    assets: dict[str, Sequence[str]], price: float | None, dollar_vol: float | None,
) -> dict[str, Any]:
    reddit = ev.get("reddit") or {}
    sentiment = ev["sent_num"] / ev["sent_den"] if ev["sent_den"] else None
    analyst = ev.get("analyst") or {}
    cluster = ev.get("cluster") or {}
    return {
        "ticker": ticker,
        "name": str((assets.get(ticker) or [""])[0])[:40],
        "score": composite,
        "news_items": ev["news"],
        "sources": len(ev["sources"]),
        "sentiment": round(sentiment, 2) if sentiment is not None else None,
        "reddit_mentions": reddit.get("mentions"),
        "reddit_mentions_24h_ago": reddit.get("mentions_24h_ago"),
        "insider_buy_usd": round(ev["insider_value"]) or None,
        "insider_cluster": cluster.get("insiders"),
        "congress_buys": ev["congress_buys"] or None,
        "congress_sells": ev["congress_sells"] or None,
        "screens": ",".join(sorted(ev["screens"])) or None,
        "analyst_buy_hold_sell": (
            f"{analyst.get('buy')}/{analyst.get('hold')}/{analyst.get('sell')}" if analyst else None
        ),
        "price": round(price, 2) if price is not None else None,
        "avg_dollar_volume_m": round(dollar_vol / 1e6, 1) if dollar_vol else None,
        "drivers": ",".join(k for k, v in sorted(parts.items(), key=lambda kv: -kv[1]) if v >= 0.5)[:60] or None,
    }


def _top_headlines(ev: dict[str, Any]) -> list[dict[str, Any]]:
    # Most relevant first; among equals, the newest.
    ranked = sorted(ev["headlines"], key=lambda h: (h[1], h[0]), reverse=True)
    out = []
    for ts, rel, sent, title, source in ranked[:HEADLINES_PER_TICKER]:
        out.append({"time": ts[:16].replace("T", " "), "sentiment": round(sent, 2),
                    "source": _source_family(source), "headline": title[:200]})
    return out


def filings_rows(items: Sequence[dict[str, Any]], *, now: datetime, limit: int = 25) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Congress and insider rows from the wire, in the exact shape the old
    Quiver section rendered - so `_filings_text` works unchanged."""
    congress_cut = iso(now - timedelta(days=CONGRESS_WINDOW_DAYS))
    insider_cut = iso(now - timedelta(days=INSIDER_WINDOW_DAYS))
    # Purchases before sales (a sale is usually diversification; a buy is a
    # choice), newest first, and at most PER_MEMBER rows per member so one
    # busy filer cannot fill the section.
    ordered = sorted(
        (i for i in items if i.get("kind") == "congress" and str(i.get("ts")) >= congress_cut),
        key=lambda i: (
            "purchase" in str((i.get("payload") or {}).get("transaction", "")).lower(),
            str(i.get("ts")), str(i.get("id")),
        ),
        reverse=True,
    )
    per_member: dict[str, int] = defaultdict(int)
    congress = []
    for i in ordered:
        member = str((i.get("payload") or {}).get("member") or "")
        if per_member[member] >= CONGRESS_PER_MEMBER:
            continue
        per_member[member] += 1
        congress.append(i)
        if len(congress) >= limit:
            break
    insiders = sorted(
        (i for i in items if i.get("kind") == "insider" and str(i.get("ts")) >= insider_cut),
        key=lambda i: (float((i.get("payload") or {}).get("value") or 0), i.get("id")), reverse=True,
    )[:limit]
    return (
        [{
            "politician": (i.get("payload") or {}).get("member") or "Unknown",
            "ticker": (i.get("tickers") or [""])[0],
            "transaction": (i.get("payload") or {}).get("transaction", ""),
            "amount_range": (i.get("payload") or {}).get("amount") or "",
            "date": (i.get("payload") or {}).get("transaction_date") or str(i.get("ts"))[:10],
        } for i in congress],
        [{
            "ticker": (i.get("tickers") or [""])[0],
            "name": f"{(i.get('payload') or {}).get('owner', '')} ({(i.get('payload') or {}).get('role', '')})",
            "transaction": "P (open-market buy)",
            "shares": f"${float((i.get('payload') or {}).get('value') or 0):,.0f}",
            "date": (i.get("payload") or {}).get("transaction_date") or str(i.get("ts"))[:10],
        } for i in insiders],
    )


__all__ = [
    "build_radar", "aggregate", "score", "clean_weights", "eligible_symbol", "filings_rows",
    "DEFAULT_WEIGHTS", "WEIGHT_BOUNDS", "RADAR_SIZE",
]
