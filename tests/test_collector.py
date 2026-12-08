"""The collector: one run fills the wire from every source, scores headlines,
rotates the congress slice, and never needs a working network to finish."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bot import collector
from bot.collector import CollectorClients, collect
from bot.wire import Wire, wire_path
from tests.test_pipeline import _config
from tests.test_wire_radar import RSS, FakeLLM, Resp, boom

NOW = datetime(2026, 12, 3, 14, 0, tzinfo=timezone.utc)


def fake_get(url: str, **kwargs: Any) -> Resp:
    if "apewisdom" in url:
        return Resp(payload={"results": [{"ticker": "ACME", "rank": 1, "mentions": 50, "mentions_24h_ago": 10}]})
    if url.endswith("/v1/filings"):
        return Resp(payload={"data": [{"issuerTicker": "ACME", "transactionCode": "P", "filingId": "x",
                                       "totalValue": 500000, "filedAt": "2026-12-02T20:00:00Z"}]})
    if url.endswith("/v1/clusters"):
        return Resp(payload={"data": []})
    if url.endswith("/v1/congress"):
        return Resp(payload={"data": [{"slug": f"m{n}"} for n in range(50)]})
    if "/v1/congress/" in url:
        return Resp(payload={"data": {"trades": []}})
    if "finnhub" in url:
        return Resp(payload=[])
    return Resp(text=RSS)


def test_one_run_fills_the_wire_and_scores_the_news(tmp_path):
    llm = FakeLLM([{"items": [{"i": k, "tickers": ["ACME"], "sentiment": 0.5, "relevance": 0.7}
                              for k in range(20)]}] * 40)
    report = collect(_config(), CollectorClients(http_get=fake_get, llm=llm),
                     data_dir=tmp_path, now=lambda: NOW)
    wire = Wire(wire_path(tmp_path))
    kinds = wire.stats()["by_kind"]
    assert kinds["news"] > 0 and kinds["social"] == 1 and kinds["insider"] == 1
    assert report.new == wire.stats()["items"]
    assert report.scored == kinds["news"] and set(report.scored_by) == {"ollama"}
    # The congress slice advanced, so the next run reads the next members.
    assert wire.get_meta("congress_cursor") == collector.CONGRESS_MEMBERS_PER_RUN


def test_a_second_run_adds_only_what_is_new(tmp_path):
    clients = CollectorClients(http_get=fake_get, llm=None)
    collect(_config(), clients, data_dir=tmp_path, now=lambda: NOW, use_llm=False)
    report = collect(_config(), clients, data_dir=tmp_path, now=lambda: NOW, use_llm=False)
    assert report.new == 0


def test_a_dead_network_is_an_empty_run_not_a_crash(tmp_path):
    report = collect(_config(finnhub_api_key="k", sec_contact_email="x@y"),
                     CollectorClients(http_get=boom), data_dir=tmp_path, now=lambda: NOW)
    assert report.new == 0 and report.scored == 0
