"""Free market-wide sources for the all-day wire (Phase 11, docs/superpowers/specs/
2026-12-03-phase11-wider-universe-and-weekly-strategy-design.md).

Every function here is a feed in the sense of CLAUDE.md invariant 4: it
returns `[]` on any error, logs `[warn]`, and never raises, retries or sleeps.
Each returns *wire items*, one flat dict shape for everything:

    {"id", "source", "kind", "ts", "title", "url", "tickers", "payload"}

`kind` is one of news | social | insider | insider_cluster | congress | screen
| analyst. `ts` is ISO-8601 UTC. `tickers` are the symbols the *provider*
attached (or that the text names unambiguously - cashtags and "(NYSE: X)");
the sentiment pass adds the ones only a reader would see.

Every source was probed live on 2026-12-03; the ones that 403 from a laptop
(StockTwits, Reddit direct, Yahoo RSS, Senate eFD) are deliberately absent.
Nothing here scrapes a site that asks not to be scraped: these are public RSS
feeds and free APIs. Tracefour's compilation is CC BY 4.0, so its record URLs
are kept on every item it produces.
"""

from __future__ import annotations

import hashlib
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Iterable, Sequence
from urllib.parse import quote

logger = logging.getLogger(__name__)

HTTP_TIMEOUT_SECONDS = 15
# Some feeds (CNBC, Dow Jones) serve a bot page to python-requests' default UA.
# A generic browser-like UA, no personal details (the SEC contact is separate
# and only ever sent to sec.gov).
BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AaryaCapitalWire/1.0"

RSS_FEEDS: dict[str, str] = {
    "cnbc_top": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
    "cnbc_markets": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839069",
    "marketwatch_top": "https://feeds.content.dowjones.io/public/rss/mw_topstories",
    "marketwatch_pulse": "https://feeds.content.dowjones.io/public/rss/mw_marketpulse",
    "wsj_markets": "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain",
    "nasdaq_markets": "https://www.nasdaq.com/feed/rssoutbound?category=Markets",
    "seekingalpha_currents": "https://seekingalpha.com/market_currents.xml",
    "investing_stocks": "https://www.investing.com/rss/news_25.rss",
    "benzinga": "https://www.benzinga.com/feed",
    "prnewswire_fin": "https://www.prnewswire.com/rss/financial-services-latest-news/financial-services-latest-news-list.rss",
    "businesswire": "https://feed.businesswire.com/rss/home/?rss=G1QFDERJXkJeGVtRWA==",
    "ft_markets": "https://www.ft.com/markets?format=rss",
    "fed_press": "https://www.federalreserve.gov/feeds/press_all.xml",
}
# The eight legacy topic searches stay, as one source among many rather than
# the whole funnel (they were where TSM/XLE/CEG kept coming from).
GOOGLE_TERMS: tuple[str, ...] = (
    "stock market today", "Federal Reserve interest rates", "earnings report",
    "FDA approval", "SEC investigation", "merger acquisition",
    "semiconductor AI chips", "oil prices energy",
)
PER_FEED_LIMIT = 40
NEWS_MAX_AGE_HOURS = 48

TRACEFOUR = "https://tracefour.com/v1"
TRACEFOUR_MIN_INSIDER_VALUE = 100_000
APEWISDOM = "https://apewisdom.io/api/v1.0/filter/all-stocks/page/{page}"
FINNHUB = "https://finnhub.io/api/v1"

_CASHTAG = re.compile(r"\$([A-Z]{1,5})\b")
_EXCHANGE_TAG = re.compile(
    r"\((?:NYSE(?: American| Arca)?|NASDAQ|Nasdaq|NasdaqGS|NasdaqGM|NasdaqCM|AMEX|OTCQX|OTC)\s*:\s*([A-Z]{1,5}(?:\.[A-Z])?)\)"
)
_TAGS = re.compile(r"<[^>]+>")

HttpGet = Callable[..., Any]
Now = Callable[[], datetime]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def item_id(*parts: Any) -> str:
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def tickers_in_text(text: str) -> list[str]:
    """Symbols the text names unambiguously. Bare capitalised words are *not*
    tickers ("AI", "CEO", "IT" would all match) - that is left to the model."""
    found: list[str] = []
    for match in [*_CASHTAG.findall(text or ""), *_EXCHANGE_TAG.findall(text or "")]:
        sym = match.upper()
        if sym not in found:
            found.append(sym)
    return found


def _iso(dt: datetime | None) -> str:
    return (dt or _utcnow()).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _get(http_get: HttpGet, url: str, **kwargs: Any) -> Any:
    headers = {"User-Agent": BROWSER_UA, **(kwargs.pop("headers", None) or {})}
    response = http_get(url, headers=headers, timeout=HTTP_TIMEOUT_SECONDS, **kwargs)
    response.raise_for_status()
    return response


# ---------------------------------------------------------------------------
# RSS / Atom
# ---------------------------------------------------------------------------
def parse_feed(xml_text: str | bytes, source: str, *, now: Now = _utcnow, limit: int = PER_FEED_LIMIT) -> list[dict[str, Any]]:
    """Items out of one RSS or Atom document. `[]` for anything that is not a
    feed - a well-formed HTML error page included (docs/LESSONS.md: "it parsed"
    is not "it's a feed")."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        logger.warning("[warn] feed %s did not parse: %s", source, exc)
        return []
    tag = root.tag.split("}")[-1]
    if tag == "rss":
        nodes = root.iterfind("./channel/item")
        atom = False
    elif tag == "feed":
        nodes = root.iterfind("{http://www.w3.org/2005/Atom}entry")
        atom = True
    else:
        logger.warning("[warn] feed %s root is <%s>, not rss/feed", source, tag)
        return []

    cutoff = now() - timedelta(hours=NEWS_MAX_AGE_HOURS)
    out: list[dict[str, Any]] = []
    ns = "{http://www.w3.org/2005/Atom}"
    for node in nodes:
        if atom:
            title = (node.findtext(f"{ns}title") or "").strip()
            link_el = node.find(f"{ns}link")
            url = (link_el.get("href") if link_el is not None else "") or ""
            summary = node.findtext(f"{ns}summary") or ""
            published = _parse_date(node.findtext(f"{ns}updated") or node.findtext(f"{ns}published"))
        else:
            title = (node.findtext("title") or "").strip()
            url = (node.findtext("link") or "").strip()
            summary = node.findtext("description") or ""
            published = _parse_date(node.findtext("pubDate"))
        if not title:
            continue
        if published is not None and published < cutoff:
            continue
        summary = _TAGS.sub(" ", summary)
        summary = re.sub(r"\s+", " ", summary).strip()[:400]
        out.append({
            "id": item_id(source, url or title),
            "source": source,
            "kind": "news",
            "ts": _iso(published),
            "title": title[:300],
            "url": url,
            "tickers": tickers_in_text(f"{title} {summary}"),
            "payload": {"summary": summary} if summary else {},
        })
        if len(out) >= limit:
            break
    return out


def fetch_rss(
    feeds: dict[str, str] | None = None, *, http_get: HttpGet, now: Now = _utcnow
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for source, url in (feeds if feeds is not None else RSS_FEEDS).items():
        try:
            items.extend(parse_feed(_get(http_get, url).content, source, now=now))
        except Exception as exc:
            logger.warning("[warn] feed %s failed: %s", source, exc)
    return items


def fetch_google_terms(
    terms: Sequence[str] = GOOGLE_TERMS, *, http_get: HttpGet, now: Now = _utcnow
) -> list[dict[str, Any]]:
    feeds = {
        f"google:{t}": f"https://news.google.com/rss/search?q={quote(t)}&hl=en-US&gl=US&ceid=US:en"
        for t in terms
    }
    return fetch_rss(feeds, http_get=http_get, now=now)


# ---------------------------------------------------------------------------
# Alpaca (the account we already have)
# ---------------------------------------------------------------------------
def fetch_alpaca_market_news(news_client: Any, *, limit: int = 50, now: Now = _utcnow) -> list[dict[str, Any]]:
    """Market-wide news - no symbol filter. The session's own wire fetch asks
    only about held names, which is half of why the book fed itself."""
    try:
        from alpaca.data.requests import NewsRequest

        response = news_client.get_news(NewsRequest(
            start=now() - timedelta(hours=24), limit=limit, include_content=False
        ))
        data = getattr(response, "data", None) or {}
        rows = data.get("news", []) if isinstance(data, dict) else []
    except Exception as exc:
        logger.warning("[warn] Alpaca market news failed: %s", exc)
        return []
    out = []
    for n in rows or []:
        try:
            created = getattr(n, "created_at", None)
            if isinstance(created, str):
                created = _parse_date(created)
            out.append({
                "id": item_id("alpaca", getattr(n, "id", "") or getattr(n, "headline", "")),
                "source": f"alpaca:{getattr(n, 'source', '') or 'news'}",
                "kind": "news",
                "ts": _iso(created),
                "title": str(getattr(n, "headline", "") or "")[:300],
                "url": str(getattr(n, "url", "") or ""),
                "tickers": [str(s).upper() for s in (getattr(n, "symbols", None) or [])][:8],
                "payload": {"summary": str(getattr(n, "summary", "") or "")[:400]},
            })
        except Exception as exc:
            logger.warning("[warn] skipping malformed Alpaca news item: %s", exc)
    return [i for i in out if i["title"]]


def fetch_screener(screener_client: Any, *, top: int = 50, now: Now = _utcnow) -> list[dict[str, Any]]:
    """Most-actives by volume plus top gainers and losers. One snapshot per
    collector run (the id carries the hour), so the radar reads the latest."""
    stamp = now().strftime("%Y-%m-%dT%H")
    out: list[dict[str, Any]] = []
    try:
        from alpaca.data.requests import MostActivesRequest

        actives = screener_client.get_most_actives(MostActivesRequest(top=top, by="volume"))
        for rank, a in enumerate(getattr(actives, "most_actives", []) or [], 1):
            out.append(_screen_item("most_active", rank, a.symbol, stamp, now,
                                    volume=getattr(a, "volume", None), trades=getattr(a, "trade_count", None)))
    except Exception as exc:
        logger.warning("[warn] Alpaca most-actives failed: %s", exc)
    try:
        from alpaca.data.requests import MarketMoversRequest

        movers = screener_client.get_market_movers(MarketMoversRequest(top=top))
        for name in ("gainers", "losers"):
            for rank, m in enumerate(getattr(movers, name, []) or [], 1):
                out.append(_screen_item(name[:-1], rank, m.symbol, stamp, now,
                                        pct=getattr(m, "percent_change", None), price=getattr(m, "price", None)))
    except Exception as exc:
        logger.warning("[warn] Alpaca market movers failed: %s", exc)
    return out


def _screen_item(lst: str, rank: int, symbol: str, stamp: str, now: Now, **payload: Any) -> dict[str, Any]:
    return {
        "id": item_id("screen", lst, symbol, stamp),
        "source": "alpaca:screener",
        "kind": "screen",
        "ts": _iso(now()),
        "title": f"{symbol} #{rank} {lst.replace('_', ' ')}",
        "url": "",
        "tickers": [str(symbol).upper()],
        "payload": {"list": lst, "rank": rank, **{k: v for k, v in payload.items() if v is not None}},
    }


# ---------------------------------------------------------------------------
# Retail attention
# ---------------------------------------------------------------------------
def fetch_apewisdom(*, http_get: HttpGet, pages: int = 2, now: Now = _utcnow) -> list[dict[str, Any]]:
    """Reddit mention counts across the stock subreddits, ~100 per page."""
    stamp = now().strftime("%Y-%m-%dT%H")
    out: list[dict[str, Any]] = []
    for page in range(1, pages + 1):
        try:
            data = _get(http_get, APEWISDOM.format(page=page)).json()
            rows = data.get("results", []) if isinstance(data, dict) else []
        except Exception as exc:
            logger.warning("[warn] ApeWisdom page %d failed: %s", page, exc)
            break
        for r in rows:
            try:
                sym = str(r["ticker"]).upper()
                out.append({
                    "id": item_id("apewisdom", sym, stamp),
                    "source": "apewisdom",
                    "kind": "social",
                    "ts": _iso(now()),
                    "title": f"{sym} Reddit rank {r.get('rank')} ({r.get('mentions')} mentions)",
                    "url": "",
                    "tickers": [sym],
                    "payload": {
                        "rank": _int(r.get("rank")),
                        "mentions": _int(r.get("mentions")),
                        "mentions_24h_ago": _int(r.get("mentions_24h_ago")),
                        "rank_24h_ago": _int(r.get("rank_24h_ago")),
                        "upvotes": _int(r.get("upvotes")),
                    },
                })
            except Exception:
                continue
    return out


def _int(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _float(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Insiders and Congress (Tracefour - parsed public filings, CC BY 4.0)
# ---------------------------------------------------------------------------
def fetch_tracefour_insiders(
    *, http_get: HttpGet, min_value: int = TRACEFOUR_MIN_INSIDER_VALUE, limit: int = 100
) -> list[dict[str, Any]]:
    """Open-market insider *purchases* (code P) over a value floor. Sales are
    mostly scheduled diversification and say little; buys are the signal."""
    try:
        data = _get(http_get, f"{TRACEFOUR}/filings",
                    params={"direction": "P", "min_value": min_value, "limit": limit}).json()
        rows = data.get("data", []) if isinstance(data, dict) else []
    except Exception as exc:
        logger.warning("[warn] Tracefour insider filings failed: %s", exc)
        return []
    out = []
    for r in rows:
        sym = str(r.get("issuerTicker") or "").upper()
        if not sym or r.get("transactionCode") != "P":
            continue
        role = "CEO/officer" if r.get("isOfficer") else "director" if r.get("isDirector") else (
            "10% owner" if r.get("isTenPercentOwner") else "insider")
        out.append({
            "id": item_id("t4-insider", r.get("filingId") or r.get("rawFilingUrl")),
            "source": "tracefour:form4",
            "kind": "insider",
            "ts": _iso(_parse_date(r.get("filedAt"))),
            "title": f"{sym} insider buy: {r.get('ownerName', '')} ({role}) ${_float(r.get('totalValue')) or 0:,.0f}",
            "url": str(r.get("url") or ""),
            "tickers": [sym],
            "payload": {
                "owner": r.get("ownerName"), "role": role,
                "is_officer": bool(r.get("isOfficer")), "is_director": bool(r.get("isDirector")),
                "ten_pct_owner": bool(r.get("isTenPercentOwner")), "plan_10b5_1": bool(r.get("is10b5_1")),
                "value": _float(r.get("totalValue")), "price": _float(r.get("pricePerShare")),
                "transaction_date": r.get("transactionDate"),
            },
        })
    return out


def fetch_tracefour_clusters(*, http_get: HttpGet) -> list[dict[str, Any]]:
    """Tickers where several distinct insiders bought in the same window -
    the strongest form of the insider signal."""
    try:
        data = _get(http_get, f"{TRACEFOUR}/clusters").json()
        rows = data.get("data", []) if isinstance(data, dict) else []
    except Exception as exc:
        logger.warning("[warn] Tracefour clusters failed: %s", exc)
        return []
    out = []
    for r in rows:
        sym = str(r.get("issuerTicker") or "").upper()
        if not sym or r.get("direction") != "buy":
            continue
        out.append({
            "id": item_id("t4-cluster", sym, r.get("lastFiledAt")),
            "source": "tracefour:clusters",
            "kind": "insider_cluster",
            "ts": _iso(_parse_date(r.get("lastFiledAt"))),
            "title": f"{sym} insider cluster: {r.get('insiderCount')} insiders bought ${_float(r.get('totalValue')) or 0:,.0f}",
            "url": f"https://tracefour.com/insider-trading/{sym}",
            "tickers": [sym],
            "payload": {
                "insiders": _int(r.get("insiderCount")), "value": _float(r.get("totalValue")),
                "conviction": _int(r.get("conviction")), "sector": r.get("sector"),
                "live": bool(r.get("isLive")), "price_since_filing_pct": _float(r.get("priceSinceFilingPct")),
            },
        })
    return out


def fetch_tracefour_members(*, http_get: HttpGet) -> list[str]:
    try:
        data = _get(http_get, f"{TRACEFOUR}/congress").json()
        return [str(m["slug"]) for m in data.get("data", []) if m.get("slug")]
    except Exception as exc:
        logger.warning("[warn] Tracefour member list failed: %s", exc)
        return []


def fetch_tracefour_congress(
    members: Iterable[str], *, http_get: HttpGet, now: Now = _utcnow, max_age_days: int = 45
) -> list[dict[str, Any]]:
    """STOCK Act trades for a rotating slice of members (keyless quota is
    60/h, so the collector walks the 300-odd members a slice per run)."""
    cutoff = (now() - timedelta(days=max_age_days)).date().isoformat()
    out = []
    for slug in members:
        try:
            data = _get(http_get, f"{TRACEFOUR}/congress/{slug}").json()
            trades = (data.get("data") or {}).get("trades", []) or []
        except Exception as exc:
            logger.warning("[warn] Tracefour congress %s failed: %s", slug, exc)
            continue
        for t in trades:
            sym = str(t.get("ticker") or "").upper()
            disclosed = str(t.get("disclosureDate") or "")
            if not sym or disclosed < cutoff:
                continue
            kind = str(t.get("type") or t.get("transactionType") or "")
            out.append({
                "id": item_id("t4-congress", t.get("filingId") or (slug, sym, disclosed, kind)),
                "source": "tracefour:congress",
                "kind": "congress",
                "ts": f"{disclosed}T00:00:00Z" if disclosed else _iso(now()),
                "title": f"{t.get('memberName', slug)} ({t.get('party', '')}) {kind} {sym} {t.get('amountLabel', '')}".strip(),
                "url": str(t.get("sourceLink") or f"https://tracefour.com/congress/{slug}"),
                "tickers": [sym],
                "payload": {
                    "member": t.get("memberName"), "party": t.get("party"), "chamber": t.get("chamber"),
                    "transaction": kind, "amount_mid": _float(t.get("amountMid")),
                    "amount": t.get("amountLabel"),
                    "transaction_date": t.get("transactionDate"), "disclosure_date": disclosed,
                },
            })
    return out


# ---------------------------------------------------------------------------
# Finnhub (free key, optional)
# ---------------------------------------------------------------------------
def fetch_finnhub_news(api_key: str, *, http_get: HttpGet, now: Now = _utcnow) -> list[dict[str, Any]]:
    if not api_key:
        return []
    out: list[dict[str, Any]] = []
    for category in ("general", "merger"):
        try:
            rows = _get(http_get, f"{FINNHUB}/news", params={"category": category},
                        headers={"X-Finnhub-Token": api_key}).json()
        except Exception as exc:
            logger.warning("[warn] Finnhub %s news failed: %s", category, exc)
            continue
        out.extend(_finnhub_items(rows, f"finnhub:{category}", now))
    return out


def fetch_finnhub_company(
    api_key: str, tickers: Sequence[str], *, http_get: HttpGet, now: Now = _utcnow
) -> list[dict[str, Any]]:
    """Company news plus the analyst recommendation trend for a short list of
    names (the radar's current top). Two calls per name; the free tier allows
    60 a minute, so the caller keeps the list to ~25."""
    if not api_key:
        return []
    today = now().date()
    out: list[dict[str, Any]] = []
    headers = {"X-Finnhub-Token": api_key}
    for sym in tickers:
        try:
            rows = _get(http_get, f"{FINNHUB}/company-news", headers=headers, params={
                "symbol": sym, "from": (today - timedelta(days=2)).isoformat(), "to": today.isoformat(),
            }).json()
            items = _finnhub_items(rows[:8] if isinstance(rows, list) else [], "finnhub:company", now)
            for i in items:
                if sym not in i["tickers"]:
                    i["tickers"].insert(0, sym)
            out.extend(items)
        except Exception as exc:
            logger.warning("[warn] Finnhub company news %s failed: %s", sym, exc)
        try:
            recs = _get(http_get, f"{FINNHUB}/stock/recommendation", headers=headers,
                        params={"symbol": sym}).json()
            if isinstance(recs, list) and recs:
                r = recs[0]
                bull = (_int(r.get("strongBuy")) or 0) + (_int(r.get("buy")) or 0)
                bear = (_int(r.get("strongSell")) or 0) + (_int(r.get("sell")) or 0)
                hold = _int(r.get("hold")) or 0
                out.append({
                    "id": item_id("finnhub-rec", sym, r.get("period")),
                    "source": "finnhub:recommendation",
                    "kind": "analyst",
                    "ts": f"{r.get('period')}T00:00:00Z" if r.get("period") else _iso(now()),
                    "title": f"{sym} analysts: {bull} buy / {hold} hold / {bear} sell ({r.get('period')})",
                    "url": "",
                    "tickers": [sym],
                    "payload": {"buy": bull, "hold": hold, "sell": bear, "period": r.get("period")},
                })
        except Exception as exc:
            logger.warning("[warn] Finnhub recommendation %s failed: %s", sym, exc)
    return out


def _finnhub_items(rows: Any, source: str, now: Now) -> list[dict[str, Any]]:
    out = []
    cutoff = now() - timedelta(hours=NEWS_MAX_AGE_HOURS)
    for r in rows if isinstance(rows, list) else []:
        try:
            ts = datetime.fromtimestamp(int(r.get("datetime") or 0), tz=timezone.utc)
        except (TypeError, ValueError, OSError):
            continue
        if ts < cutoff or not r.get("headline"):
            continue
        related = [s.strip().upper() for s in str(r.get("related") or "").split(",") if s.strip()]
        out.append({
            "id": item_id("finnhub", r.get("id") or r.get("url")),
            "source": source,
            "kind": "news",
            "ts": _iso(ts),
            "title": str(r["headline"])[:300],
            "url": str(r.get("url") or ""),
            "tickers": [s for s in related if re.fullmatch(r"[A-Z]{1,5}", s)][:8],
            "payload": {"summary": str(r.get("summary") or "")[:400], "publisher": r.get("source")},
        })
    return out


# ---------------------------------------------------------------------------
# SEC EDGAR 8-K current feed (needs SEC_CONTACT_EMAIL - set by the owner)
# ---------------------------------------------------------------------------
def fetch_sec_8k(
    contact: str, cik_to_ticker: dict[str, str], *, http_get: HttpGet, now: Now = _utcnow
) -> list[dict[str, Any]]:
    """Material-event filings. SEC requires a contact in the User-Agent; with
    none configured this is a legitimate empty, not an error."""
    if not contact or not cik_to_ticker:
        return []
    url = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K"
           "&owner=include&count=100&output=atom")
    try:
        text = _get(http_get, url, headers={"User-Agent": f"AaryaCapital research {contact}"}).content
    except Exception as exc:
        logger.warning("[warn] SEC 8-K feed failed: %s", exc)
        return []
    out = []
    for item in parse_feed(text, "sec:8k", now=now, limit=100):
        m = re.search(r"\((\d{6,10})\)", item["title"])
        sym = cik_to_ticker.get(m.group(1).lstrip("0")) if m else None
        if not sym:
            continue
        item["tickers"] = [sym]
        item["kind"] = "news"
        out.append(item)
    return out


def fetch_sec_ticker_map(contact: str, *, http_get: HttpGet) -> dict[str, str]:
    """CIK (no leading zeros) -> ticker, from SEC's own company list."""
    if not contact:
        return {}
    try:
        data = _get(http_get, "https://www.sec.gov/files/company_tickers.json",
                    headers={"User-Agent": f"AaryaCapital research {contact}"}).json()
        return {str(v["cik_str"]): str(v["ticker"]).upper() for v in data.values()}
    except Exception as exc:
        logger.warning("[warn] SEC ticker map failed: %s", exc)
        return {}


__all__ = [
    "RSS_FEEDS", "GOOGLE_TERMS", "item_id", "tickers_in_text", "parse_feed",
    "fetch_rss", "fetch_google_terms", "fetch_alpaca_market_news", "fetch_screener",
    "fetch_apewisdom", "fetch_tracefour_insiders", "fetch_tracefour_clusters",
    "fetch_tracefour_members", "fetch_tracefour_congress", "fetch_finnhub_news",
    "fetch_finnhub_company", "fetch_sec_8k", "fetch_sec_ticker_map",
]
