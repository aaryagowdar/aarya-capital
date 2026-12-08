"""Phase 11 part A: the free sources, the wire, sentiment and the radar.

As in test_datafeeds.py, the failure paths are driven by clients that really
raise - an empty fixture would pass a fetcher with no error handling at all.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from bot import radar, sentiment, sources
from bot.wire import Wire, iso, wire_path

NOW = datetime(2026, 12, 3, 14, 0, tzinfo=timezone.utc)


def now() -> datetime:
    return NOW


class Resp:
    def __init__(self, text: str = "", payload: Any = None, status: int = 200) -> None:
        self.text = text
        self.content = text.encode("utf-8")
        self._payload = payload
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> Any:
        return self._payload


def boom(*args: Any, **kwargs: Any) -> Any:
    raise ConnectionError("simulated outage")


RSS = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Acme (NASDAQ: ACME) beats estimates and raises guidance</title><link>https://x/1</link>
<pubDate>Thu, 03 Dec 2026 12:00:00 GMT</pubDate><description>&lt;p&gt;Strong quarter for $ACME&lt;/p&gt;</description></item>
<item><title>Old story</title><link>https://x/2</link><pubDate>Mon, 23 Nov 2026 12:00:00 GMT</pubDate></item>
<item><title>AI and the CEO: no tickers here</title><link>https://x/3</link></item>
</channel></rss>"""


# ---------------------------------------------------------------------------
# Sources: invariant 4
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("call", [
    lambda: sources.fetch_rss(http_get=boom, now=now),
    lambda: sources.fetch_google_terms(http_get=boom, now=now),
    lambda: sources.fetch_apewisdom(http_get=boom, now=now),
    lambda: sources.fetch_tracefour_insiders(http_get=boom),
    lambda: sources.fetch_tracefour_clusters(http_get=boom),
    lambda: sources.fetch_tracefour_members(http_get=boom),
    lambda: sources.fetch_tracefour_congress(["a", "b"], http_get=boom, now=now),
    lambda: sources.fetch_finnhub_news("key", http_get=boom, now=now),
    lambda: sources.fetch_finnhub_company("key", ["AAPL"], http_get=boom, now=now),
    lambda: sources.fetch_sec_8k("me@x", {"1": "A"}, http_get=boom, now=now),
    lambda: sources.fetch_sec_ticker_map("me@x", http_get=boom),
])
def test_every_source_fails_soft(call):
    assert not call()


def test_alpaca_sources_fail_soft_on_a_broken_client():
    class Broken:
        def __getattr__(self, name):
            return boom
    assert sources.fetch_alpaca_market_news(Broken(), now=now) == []
    assert sources.fetch_screener(Broken(), now=now) == []


def test_keyless_sources_make_no_call_without_their_key():
    def must_not_call(*a, **k):
        raise AssertionError("called without a key")
    assert sources.fetch_finnhub_news("", http_get=must_not_call) == []
    assert sources.fetch_finnhub_company("", ["AAPL"], http_get=must_not_call) == []
    assert sources.fetch_sec_8k("", {"1": "A"}, http_get=must_not_call) == []
    assert sources.fetch_sec_ticker_map("", http_get=must_not_call) == {}


def test_rss_parse_keeps_fresh_items_tags_unambiguous_tickers_only():
    items = sources.parse_feed(RSS, "test", now=now)
    titles = [i["title"] for i in items]
    assert "Old story" not in titles  # older than the 48h window
    acme = items[0]
    assert acme["tickers"] == ["ACME"]
    assert acme["kind"] == "news" and acme["ts"] == "2026-12-03T12:00:00Z"
    assert "<p>" not in acme["payload"]["summary"]
    # Capitalised words are not tickers - that is the model's job.
    assert items[1]["tickers"] == []


def test_a_well_formed_html_error_page_is_not_a_feed():
    assert sources.parse_feed("<html><body><h1>503</h1></body></html>", "x", now=now) == []
    assert sources.parse_feed("not xml at all", "x", now=now) == []


def test_tracefour_insiders_keeps_open_market_purchases_only():
    payload = {"data": [
        {"issuerTicker": "abc", "transactionCode": "P", "filingId": "1", "totalValue": 250000,
         "ownerName": "Jane", "isOfficer": True, "filedAt": "2026-12-02T20:00:00Z"},
        {"issuerTicker": "XYZ", "transactionCode": "S", "filingId": "2", "totalValue": 9e6},
        {"issuerTicker": "", "transactionCode": "P", "filingId": "3"},
    ]}
    items = sources.fetch_tracefour_insiders(http_get=lambda *a, **k: Resp(payload=payload))
    assert [i["tickers"] for i in items] == [["ABC"]]
    assert items[0]["payload"]["value"] == 250000.0 and items[0]["payload"]["role"] == "CEO/officer"


def test_tracefour_congress_drops_old_disclosures():
    payload = {"data": {"trades": [
        {"ticker": "NVDA", "type": "Purchase", "disclosureDate": "2026-11-25", "memberName": "A",
         "amountLabel": "$1,001 - $15,000", "filingId": "f1"},
        {"ticker": "OLD", "type": "Purchase", "disclosureDate": "2026-01-01", "filingId": "f2"},
    ]}}
    items = sources.fetch_tracefour_congress(["a"], http_get=lambda *a, **k: Resp(payload=payload), now=now)
    assert [i["tickers"][0] for i in items] == ["NVDA"]
    assert items[0]["payload"]["amount"] == "$1,001 - $15,000"


# ---------------------------------------------------------------------------
# The wire
# ---------------------------------------------------------------------------
def _item(id_: str, kind: str = "news", ts: str = "2026-12-03T12:00:00Z", tickers=("ACME",), title=None, **payload):
    return {"id": id_, "source": "test", "kind": kind, "ts": ts, "title": title or f"story {id_}",
            "url": "", "tickers": list(tickers), "payload": payload}


def test_wire_dedups_by_id_and_reads_back_in_time_order(tmp_path):
    wire = Wire(wire_path(tmp_path))
    assert wire.add([_item("b", ts="2026-12-03T13:00:00Z"), _item("a")], now=NOW) == 2
    assert wire.add([_item("a"), _item("c")], now=NOW) == 1
    assert [i["id"] for i in wire.since("2026-12-03T00:00:00Z")] == ["a", "c", "b"]
    assert wire.since("2026-12-03T12:30:00Z", kinds=["news"])[0]["id"] == "b"


def test_wire_scores_merge_reader_tickers_with_provider_tickers(tmp_path):
    wire = Wire(wire_path(tmp_path))
    wire.add([_item("a", tickers=["ACME"])], now=NOW)
    assert [i["id"] for i in wire.unscored_news(since="2026-12-01T00:00:00Z", limit=10)] == ["a"]
    wire.set_scores([{"id": "a", "sentiment": 0.5, "relevance": 0.9, "sent_by": "m", "tickers": ["beta"]}])
    row = wire.since("2026-12-01T00:00:00Z")[0]
    assert row["tickers"] == ["ACME", "BETA"] and row["sentiment"] == 0.5
    assert wire.unscored_news(since="2026-12-01T00:00:00Z", limit=10) == []


def test_wire_prunes_old_items_and_a_missing_store_reads_as_empty(tmp_path):
    assert Wire(wire_path(tmp_path / "nowhere")).since("2026-01-01T00:00:00Z") == []
    wire = Wire(wire_path(tmp_path))
    wire.add([_item("old", ts="2026-11-01T00:00:00Z")], now=datetime(2026, 11, 1, tzinfo=timezone.utc))
    wire.add([_item("new")], now=NOW)
    assert wire.prune(now=NOW) == 1
    assert [i["id"] for i in wire.since("2000-01-01T00:00:00Z")] == ["new"]


def test_hourly_snapshots_are_pruned_sooner_than_news(tmp_path):
    wire = Wire(wire_path(tmp_path))
    three_days_ago = "2026-11-30T14:00:00Z"
    wire.add([_item("n", ts=three_days_ago), _item("s", kind="social", ts=three_days_ago)], now=NOW)
    wire.prune(now=NOW)
    assert [i["id"] for i in wire.since("2000-01-01T00:00:00Z")] == ["n"]


def test_a_corrupt_store_reads_as_empty_not_a_crash(tmp_path):
    path = wire_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"this is not sqlite")
    assert Wire(path).since("2000-01-01T00:00:00Z") == []


# ---------------------------------------------------------------------------
# Sentiment
# ---------------------------------------------------------------------------
class FakeLLM:
    def __init__(self, answers: list[Any]) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []
        self.messages = self

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer

        class Block:
            text = json.dumps(answer)

        class Msg:
            content = [Block()]
            served_by = "ollama:test"
        return Msg()


def test_model_scores_are_clamped_and_tickers_validated():
    items = [_item("a", title="Acme soars"), _item("b", title="Beta sinks")]
    llm = FakeLLM([{"items": [
        {"i": 0, "tickers": ["ACME", "$ZZZZ", "not a ticker"], "sentiment": 3.0, "relevance": 0.8},
        {"i": 1, "tickers": ["BETA"], "sentiment": -0.4, "relevance": -1},
    ]}])
    out = sentiment.score_items(items, llm, known_tickers={"ACME", "BETA"})
    assert out[0]["sentiment"] == 1.0 and out[0]["tickers"] == ["ACME"]
    assert out[1]["relevance"] == 0.0 and out[1]["sent_by"] == "ollama:test"
    assert llm.calls[0]["agent"] == "sentiment"


def test_over_budget_items_stay_unscored_for_the_next_run():
    items = [_item(str(n), title=f"story {n}") for n in range(sentiment.BATCH_SIZE * 2)]
    llm = FakeLLM([{"items": [{"i": k, "tickers": [], "sentiment": 0, "relevance": 0.5}
                              for k in range(sentiment.BATCH_SIZE)]}])
    ticks = iter([0.0, 0.0, 999.0])
    out = sentiment.score_items(items, llm, budget_s=10, clock=lambda: next(ticks))
    assert len(out) == sentiment.BATCH_SIZE  # second batch left for later, NOT lexicon-scored
    assert all(s["sent_by"] == "ollama:test" for s in out)


def test_a_failed_model_falls_back_to_the_lexicon_for_everything_left():
    items = [_item("a", title="Acme beats and raises guidance"), _item("b", title="Beta plunges on fraud probe")]
    out = sentiment.score_items(items, FakeLLM([RuntimeError("ollama down")]))
    assert [s["sent_by"] for s in out] == ["lexicon", "lexicon"]
    assert out[0]["sentiment"] > 0 > out[1]["sentiment"]
    assert sentiment.score_items(items, None)[0]["sent_by"] == "lexicon"


# ---------------------------------------------------------------------------
# The radar
# ---------------------------------------------------------------------------
ASSETS = {
    "ACME": ["Acme Corp Common Stock", "NASDAQ"],
    "BETA": ["Beta Inc", "NYSE"],
    "HELD": ["Held Co", "NYSE"],
    "SOXL": ["Direxion Daily Semiconductor Bull 3X Shares", "ARCA"],
    "WARR": ["Something Acquisition Corp Warrants", "NASDAQ"],
    "PENNY": ["Penny Co", "NASDAQ"],
    "THIN": ["Thin Co", "NASDAQ"],
}


def _bars(price: float, volume: float) -> list[dict[str, Any]]:
    return [{"close": price, "volume": volume, "timestamp": f"2026-11-{d:02d}"} for d in range(1, 21)]


def test_quality_filter_rejects_leveraged_funds_warrants_and_odd_symbols():
    assert radar.eligible_symbol("ACME", ASSETS)
    assert not radar.eligible_symbol("SOXL", ASSETS)
    assert not radar.eligible_symbol("WARR", ASSETS)
    assert not radar.eligible_symbol("BRK.B", ASSETS)
    assert not radar.eligible_symbol("NOPE", ASSETS)  # not tradable on Alpaca


def test_clean_weights_clamps_to_bounds_and_normalises():
    w = radar.clean_weights({"reddit": 0.9, "attention": "x", "made_up": 5})
    assert abs(sum(w.values()) - 1.0) < 1e-3
    raw_reddit_cap = radar.WEIGHT_BOUNDS["reddit"][1]
    assert w["reddit"] <= raw_reddit_cap + 1e-9


def test_build_radar_ranks_filters_and_excludes_held_names():
    items = [
        *[_item(f"a{n}", tickers=["ACME"], title=f"Acme story {n}", ) for n in range(4)],
        _item("b1", tickers=["BETA"], title="Beta story"),
        _item("h1", tickers=["HELD"], title="Held story"),
        _item("s1", tickers=["SOXL"], title="Leveraged fund story"),
        _item("p1", tickers=["PENNY"], title="Penny story"),
        _item("t1", tickers=["THIN"], title="Thin story"),
        _item("r1", kind="social", tickers=["MEME"], rank=1, mentions=900, mentions_24h_ago=10),
    ]
    bars = {"ACME": _bars(50, 1e6), "BETA": _bars(20, 1e6), "HELD": _bars(10, 1e7),
            "PENNY": _bars(2, 1e8), "THIN": _bars(50, 1000)}
    out = radar.build_radar(
        items, assets={**ASSETS, "MEME": ["Meme Co", "NYSE"]}, held=["held"], now=NOW, session="open",
        fetch_bars=lambda t: {k: v for k, v in bars.items() if k in t},
        fetch_prices=lambda t: {},
    )
    tickers = [r["ticker"] for r in out["rows"]]
    assert tickers == ["ACME", "BETA"]          # PENNY < $5, THIN illiquid, SOXL leveraged
    assert "MEME" not in tickers                # Reddit alone is attention, not information
    assert [r["ticker"] for r in out["held_rows"]] == ["HELD"]
    assert out["rows"][0]["news_items"] == 4
    assert out["stats"]["illiquid_dropped"] == 2
    assert set(out["headlines"]) == {"ACME", "BETA", "HELD"}


def test_a_syndicated_story_counts_once():
    items = [_item(f"x{n}", tickers=["ACME"], title="Acme wins big contract") for n in range(5)]
    ev = radar.aggregate(items, now=NOW, session="open")
    assert ev["ACME"]["news"] == 1


def test_only_the_latest_screener_snapshot_counts():
    items = [
        _item("old", kind="screen", ts="2026-12-03T10:05:00Z", tickers=["OLDY"], list="gainer", rank=1),
        _item("new", kind="screen", ts="2026-12-03T13:05:00Z", tickers=["NEWY"], list="gainer", rank=1),
    ]
    ev = radar.aggregate(items, now=NOW, session="open")
    assert ev["NEWY"]["screens"] and "OLDY" not in ev


def test_filings_rows_put_purchases_first_and_cap_each_member():
    items = [
        _item(f"s{n}", kind="congress", ts=f"2026-12-0{1 + n % 2}T00:00:00Z", tickers=[f"S{n}"],
              member="Busy", transaction="Sale") for n in range(6)
    ] + [_item("p", kind="congress", ts="2026-11-20T00:00:00Z", tickers=["BUY"], member="Other",
               transaction="Purchase", amount="$1,001 - $15,000")]
    congress, insiders = radar.filings_rows(items, now=NOW)
    assert congress[0]["ticker"] == "BUY" and congress[0]["amount_range"] == "$1,001 - $15,000"
    assert sum(1 for r in congress if r["politician"] == "Busy") == radar.CONGRESS_PER_MEMBER
    assert insiders == []
