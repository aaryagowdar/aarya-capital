"""The all-day collector - every 30 minutes while the laptop is on, **places no
orders, makes no commits** (Phase 11 design, "The collector").

    python -m bot.collector                       # deploy/run_session.sh collect (systemd)
    python -m bot.collector --data-dir /tmp/x     # anywhere, safely
    python -m bot.collector --no-llm              # lexicon sentiment only

Each run: fetch every free source, store new items in the wire
(`<data_dir>/wire/wire.sqlite`), tag and score the unscored headlines with the
local model inside a time budget, prune anything older than a week.

The meetings then read a day of context instead of a five-minute grab. The
runner takes the shared session lock *non-blocking* before starting this, so
it never runs while a meeting or the monitor does and never delays one by more
than its own short run.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

import requests

from bot import sources
from bot.config import Config, load_config
from bot.sentiment import score_items
from bot.wire import Wire, iso, wire_path

logger = logging.getLogger(__name__)

CONGRESS_MEMBERS_PER_RUN = 20
FINNHUB_COMPANY_NAMES = 20
SCORE_LIMIT = 240
SCORE_BUDGET_S = 240.0
SCORE_WINDOW_HOURS = 36
ASSET_REFRESH_HOURS = 20


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class CollectorClients:
    """Everything external the collector touches, injectable for tests."""

    http_get: Callable[..., Any] = requests.get
    trading: Any = None
    news: Any = None
    screener: Any = None
    llm: Any = None


@dataclass
class CollectReport:
    fetched: Counter = field(default_factory=Counter)
    new: int = 0
    scored: int = 0
    scored_by: Counter = field(default_factory=Counter)
    pruned: int = 0

    def line(self) -> str:
        srcs = ", ".join(f"{k}={v}" for k, v in sorted(self.fetched.items()))
        by = ", ".join(f"{k}={v}" for k, v in sorted(self.scored_by.items())) or "none"
        return f"fetched [{srcs}] new={self.new} scored={self.scored} ({by}) pruned={self.pruned}"


# ---------------------------------------------------------------------------
# The tradable universe (cached daily in the wire's meta table)
# ---------------------------------------------------------------------------
def refresh_assets(wire: Wire, trading: Any, *, now: datetime) -> dict[str, list[str]]:
    """`{symbol: [name, exchange]}` for every active, tradable US equity.
    Refreshed at most every ASSET_REFRESH_HOURS; a failed refresh keeps the
    previous copy (fail soft)."""
    cached = wire.get_meta("assets", {}) or {}
    stamp = wire.get_meta("assets_at")
    fresh = stamp and stamp >= iso(now - timedelta(hours=ASSET_REFRESH_HOURS))
    if (fresh and cached) or trading is None:
        return cached
    try:
        from alpaca.trading.enums import AssetClass, AssetStatus
        from alpaca.trading.requests import GetAssetsRequest

        assets = trading.get_all_assets(GetAssetsRequest(status=AssetStatus.ACTIVE, asset_class=AssetClass.US_EQUITY))
        table = {
            str(a.symbol).upper(): [str(a.name or ""), str(getattr(a.exchange, "value", a.exchange) or "")]
            for a in assets
            if getattr(a, "tradable", False)
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("[warn] asset list refresh failed, keeping the cached copy: %s", exc)
        return cached
    if table:
        wire.set_meta("assets", table)
        wire.set_meta("assets_at", iso(now))
    return table or cached


def _congress_slice(wire: Wire, http_get: Callable[..., Any], *, now: datetime) -> list[str]:
    members = wire.get_meta("congress_members", []) or []
    stamp = wire.get_meta("congress_members_at")
    if not members or not stamp or stamp < iso(now - timedelta(hours=24)):
        fetched = sources.fetch_tracefour_members(http_get=http_get)
        if fetched:
            members = fetched
            wire.set_meta("congress_members", members)
            wire.set_meta("congress_members_at", iso(now))
    if not members:
        return []
    cursor = int(wire.get_meta("congress_cursor", 0) or 0) % len(members)
    chosen = [members[(cursor + k) % len(members)] for k in range(min(CONGRESS_MEMBERS_PER_RUN, len(members)))]
    wire.set_meta("congress_cursor", (cursor + len(chosen)) % len(members))
    return chosen


def _buzz_tickers(wire: Wire, *, now: datetime, limit: int, known: set[str]) -> list[str]:
    """The names the wire is talking about most over the last day - the ones
    worth a per-company Finnhub lookup."""
    counts: Counter = Counter()
    for item in wire.since(iso(now - timedelta(hours=24)), kinds=["news", "screen", "social", "insider_cluster"]):
        for t in item["tickers"]:
            if not known or t in known:
                counts[t] += 1
    return [t for t, _ in counts.most_common(limit)]


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------
def collect(
    config: Config,
    clients: CollectorClients,
    *,
    data_dir: Path,
    now: Callable[[], datetime] = _utcnow,
    use_llm: bool = True,
    score_budget_s: float = SCORE_BUDGET_S,
) -> CollectReport:
    report = CollectReport()
    wire = Wire(wire_path(data_dir))
    at = now()
    get = clients.http_get

    assets = refresh_assets(wire, clients.trading, now=at)
    known = set(assets)

    batches: dict[str, list[dict[str, Any]]] = {
        "rss": sources.fetch_rss(http_get=get, now=now),
        "google": sources.fetch_google_terms(http_get=get, now=now),
        "apewisdom": sources.fetch_apewisdom(http_get=get, now=now),
        "insiders": sources.fetch_tracefour_insiders(http_get=get),
        "clusters": sources.fetch_tracefour_clusters(http_get=get),
        "congress": sources.fetch_tracefour_congress(_congress_slice(wire, get, now=at), http_get=get, now=now),
        "finnhub": sources.fetch_finnhub_news(config.finnhub_api_key, http_get=get, now=now),
    }
    if clients.news is not None:
        batches["alpaca_news"] = sources.fetch_alpaca_market_news(clients.news, now=now)
    if clients.screener is not None:
        batches["screener"] = sources.fetch_screener(clients.screener, now=now)
    if config.sec_contact_email:
        cik_map = wire.get_meta("sec_cik_map", {}) or {}
        if not cik_map or (wire.get_meta("sec_cik_map_at") or "") < iso(at - timedelta(days=7)):
            fetched = sources.fetch_sec_ticker_map(config.sec_contact_email, http_get=get)
            if fetched:
                cik_map = fetched
                wire.set_meta("sec_cik_map", cik_map)
                wire.set_meta("sec_cik_map_at", iso(at))
        batches["sec_8k"] = sources.fetch_sec_8k(config.sec_contact_email, cik_map, http_get=get, now=now)

    for name, items in batches.items():
        report.fetched[name] = len(items)
        report.new += wire.add(items, now=at)

    if config.finnhub_api_key:
        names = _buzz_tickers(wire, now=at, limit=FINNHUB_COMPANY_NAMES, known=known)
        company = sources.fetch_finnhub_company(config.finnhub_api_key, names, http_get=get, now=now)
        report.fetched["finnhub_company"] = len(company)
        report.new += wire.add(company, now=at)

    pending = wire.unscored_news(since=iso(at - timedelta(hours=SCORE_WINDOW_HOURS)), limit=SCORE_LIMIT)
    if pending:
        scores = score_items(pending, clients.llm if use_llm else None,
                             known_tickers=known or None, budget_s=score_budget_s)
        wire.set_scores(scores)
        report.scored = len(scores)
        report.scored_by = Counter(str(s.get("sent_by")).split(":")[0] for s in scores)

    report.pruned = wire.prune(now=at)
    return report


def build_clients(config: Config, *, use_llm: bool) -> CollectorClients:
    from bot.clients import get_llm_client, get_news_client, get_screener_client, get_trading_client

    have_alpaca = bool(config.alpaca_api_key and config.alpaca_secret_key)
    return CollectorClients(
        http_get=requests.get,
        trading=get_trading_client(config) if have_alpaca else None,
        news=get_news_client(config) if have_alpaca else None,
        screener=get_screener_client(config) if have_alpaca else None,
        llm=get_llm_client(config) if use_llm else None,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aarya Capital - all-day wire collector (no orders)")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--no-llm", action="store_true", help="lexicon sentiment only")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    config = load_config()
    started = time.monotonic()
    report = collect(config, build_clients(config, use_llm=not args.no_llm),
                     data_dir=args.data_dir, use_llm=not args.no_llm)
    logger.info("[collector] %s in %.0fs", report.line(), time.monotonic() - started)
    logger.info("[collector] wire now %s", Wire(wire_path(args.data_dir)).stats())
    return 0


if __name__ == "__main__":
    sys.exit(main())
