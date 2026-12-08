"""bot/agents/analyst.py - the numbers every other agent reasons over.

Two properties matter more than coverage of the happy path:

- the arithmetic is checked against values computed by hand, not against the
  implementation restated in the test; and
- every degenerate feed still produces a *table*, because the whole point of
  splitting price stats (Alpaca) from fundamentals (yfinance, best-effort) is
  that a rate-limited Yahoo leaves three columns blank instead of taking the
  session down.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from bot import datafeeds
from bot.agents.analyst import (
    Analyst,
    average_volume,
    momentum_pct,
    volatility_pct,
)
from tests.fakes import FakeDataClient, FakeTradingClient

NOW = datetime(2026, 8, 13, 14, 31, tzinfo=timezone.utc)


def now() -> datetime:
    return NOW


def bar(day: int, close: float, *, high=None, low=None, volume=1_000_000.0, month=8):
    return {
        "timestamp": datetime(2026, month, day, 4, tzinfo=timezone.utc),
        "open": close,
        "high": high if high is not None else close,
        "low": low if low is not None else close,
        "close": close,
        "volume": volume,
    }


def series(closes, *, start=datetime(2026, 1, 5, 4, tzinfo=timezone.utc), **kwargs):
    return [
        {
            "timestamp": start + timedelta(days=i),
            "open": c, "high": kwargs.get("high", c), "low": kwargs.get("low", c),
            "close": c, "volume": kwargs.get("volume", 1_000_000.0),
        }
        for i, c in enumerate(closes)
    ]


@pytest.fixture
def analyst():
    return Analyst(clock=now)


@pytest.fixture
def portfolio(session_dir):
    return datafeeds.fetch_portfolio_state(FakeTradingClient(session_dir))


@pytest.fixture
def recorded(session_dir):
    client = FakeDataClient(session_dir)
    symbols = ["CRWV", "F", "GILD", "JPM", "MSFT", "XLE", "XLK", *datafeeds.MARKET_SNAPSHOT_SYMBOLS]
    return {
        "bars": datafeeds.fetch_bars(client, symbols, now=now),
        "prices": datafeeds.fetch_latest_prices(client, symbols),
        "fundamentals": json.loads(
            (session_dir / "yfinance_fundamentals.json").read_text(encoding="utf-8")
        ),
    }


# ---------------------------------------------------------------------------
# The statistics, against hand arithmetic
# ---------------------------------------------------------------------------
def test_momentum_measures_from_the_close_n_sessions_back_to_the_live_price():
    closes = [100.0, 101.0, 102.0, 103.0, 104.0, 105.0]
    # 5 sessions back from the end is closes[-5] == 101.0
    assert momentum_pct(closes, 5, price=110.0) == pytest.approx((110 - 101) / 101 * 100)


def test_momentum_falls_back_to_the_last_close_without_a_live_price():
    closes = [100.0, 101.0, 102.0, 103.0, 104.0]
    assert momentum_pct(closes, 5) == pytest.approx(4.0)


def test_momentum_is_none_rather_than_wrong_when_the_window_is_short():
    assert momentum_pct([100.0, 101.0], 5) is None
    assert momentum_pct([], 5) is None


def test_volatility_is_annualized_stdev_of_daily_returns():
    closes = [100.0]
    for i in range(20):  # exactly +1% / -1% alternating -> stdev is closed form
        closes.append(closes[-1] * (1.01 if i % 2 == 0 else 0.99))

    expected = (0.0001 * 20 / 19) ** 0.5 * (252 ** 0.5) * 100
    assert volatility_pct(closes, 20) == pytest.approx(expected)


def test_volatility_needs_a_full_window_plus_one_close():
    assert volatility_pct([100.0] * 20, 20) is None      # 19 returns
    assert volatility_pct([100.0] * 21, 20) == pytest.approx(0.0)


def test_average_volume_uses_the_trailing_window():
    bars = series([100.0] * 30)
    for i, b in enumerate(bars):
        b["volume"] = float(i)
    assert average_volume(bars, 20) == pytest.approx(sum(range(10, 30)) / 20)


def test_high_low_and_pct_off_high_come_from_bars(analyst):
    bars = {"X": [bar(3, 100, high=120, low=90), bar(4, 110, high=115, low=95)]}
    row = analyst.run(
        {"portfolio_value": 1000, "cash": 1000, "holdings": []},
        bars=bars, prices={"X": 108.0}, candidates=["X"],
    )["candidates"][0]

    assert row["high_52w"] == 120.0
    assert row["low_52w"] == 90.0
    assert row["pct_off_high"] == pytest.approx(-10.0)  # 108 vs 120


# ---------------------------------------------------------------------------
# The partial-bar trap
# ---------------------------------------------------------------------------
def test_todays_partial_bar_is_excluded_from_completed_windows(analyst):
    """Alpaca serves a partial bar for the session in progress. Treating it as
    a completed close makes the 'previous close' today's own price, so the day
    move silently reads 0% - the number would look plausible and be wrong."""
    bars = {"X": [bar(11, 100.0), bar(12, 100.0), bar(13, 105.0)]}  # 13th is today

    row = analyst.run(
        {"portfolio_value": 1000, "cash": 1000, "holdings": []},
        bars=bars, prices={"X": 105.0}, candidates=["X"],
    )["candidates"][0]

    assert row["day_pct"] == pytest.approx(5.0)  # vs the 12th's close, not the 13th's


def test_day_pct_for_a_holding_comes_from_the_brokers_own_number(analyst, portfolio, recorded):
    tables = analyst.run(portfolio, **recorded)
    crwv = next(r for r in tables["holdings"] if r["ticker"] == "CRWV")
    assert crwv["day_pct"] == 2.94  # positions.json change_today, not re-derived


# ---------------------------------------------------------------------------
# The recorded session end to end
# ---------------------------------------------------------------------------
def test_tables_over_the_recorded_session(analyst, portfolio, recorded):
    tables = analyst.run(portfolio, **recorded, candidates=["NVDA", "AMD"])

    assert tables["portfolio"] == {
        "portfolio_value": 108205.25,
        "cash": 3.11,
        "cash_pct": 0.0,
        "invested_pct": 100.0,
        "holdings_count": 7,
    }
    assert len(tables["holdings"]) == 7
    assert sum(r["weight_pct"] for r in tables["holdings"]) == pytest.approx(100.0, abs=0.5)

    msft = next(r for r in tables["holdings"] if r["ticker"] == "MSFT")
    assert msft["price"] == 498.58                    # latest trade, not last close
    assert msft["bars_used"] == 139
    assert msft["momentum_5d_pct"] is not None
    assert msft["volatility_20d_pct"] > 0
    assert msft["high_52w"] >= msft["price"]
    assert msft["pe_ratio"] == 27.750975              # yfinance, best-effort
    assert msft["eps"] == 17.97

    assert tables["pl"]["best"]["ticker"] == "MSFT"
    assert tables["pl"]["worst"]["ticker"] == "F"
    assert tables["movers"]["gainers"][0]["ticker"] == "CRWV"


def test_candidates_exclude_holdings_dedup_and_keep_researcher_order(analyst, portfolio, recorded):
    tables = analyst.run(portfolio, **recorded, candidates=["nvda", "MSFT", "AMD", "NVDA", ""])
    assert [r["ticker"] for r in tables["candidates"]] == ["NVDA", "AMD"]
    assert all(r["held"] is False for r in tables["candidates"])


# ---------------------------------------------------------------------------
# Degenerate feeds - the reason the source split exists
# ---------------------------------------------------------------------------
def test_empty_fundamentals_still_produce_a_valid_table(analyst, portfolio, recorded):
    """Mandated by the phase spec. Yahoo rate-limits datacenter IPs, so this is
    a normal session on an Actions runner, not an error: the three yfinance
    columns go blank and every Alpaca-derived column is still populated."""
    tables = analyst.run(portfolio, bars=recorded["bars"], prices=recorded["prices"], fundamentals={})

    assert len(tables["holdings"]) == 7
    for row in tables["holdings"]:
        assert row["pe_ratio"] is None and row["eps"] is None and row["market_cap"] is None
        assert row["price"] is not None
        assert row["momentum_5d_pct"] is not None
        assert row["momentum_20d_pct"] is not None
        assert row["volatility_20d_pct"] is not None
        assert row["high_52w"] is not None and row["low_52w"] is not None
        assert row["avg_volume_20d"] is not None


def test_all_feeds_dead_leaves_the_portfolio_intact_and_every_stat_none(fixtures_root, analyst):
    dead = fixtures_root / "all_feeds_dead"
    portfolio = datafeeds.fetch_portfolio_state(FakeTradingClient(dead))
    tables = analyst.run(portfolio, bars={}, prices={}, fundamentals={})

    assert tables["portfolio"]["holdings_count"] == 7
    assert tables["pl"]["total_unrealized_pl"] != 0     # broker P/L survives
    for row in tables["holdings"]:
        assert row["price"] is not None                # falls back to the position's mark
        assert row["momentum_5d_pct"] is None
        assert row["volatility_20d_pct"] is None
        assert row["high_52w"] is None
        assert row["bars_used"] == 0
    assert tables["indices"] == []
    assert tables["regime_inputs"] == {
        "spy_momentum_5d_pct": None, "spy_momentum_20d_pct": None, "vixy_day_pct": None,
    }


def test_empty_portfolio_produces_empty_tables_not_a_crash(fixtures_root, analyst):
    empty = fixtures_root / "empty_portfolio"
    portfolio = datafeeds.fetch_portfolio_state(FakeTradingClient(empty))
    client = FakeDataClient(empty)
    tables = analyst.run(
        portfolio,
        bars=datafeeds.fetch_bars(client, list(datafeeds.MARKET_SNAPSHOT_SYMBOLS), now=now),
        prices=datafeeds.fetch_latest_prices(client, list(datafeeds.MARKET_SNAPSHOT_SYMBOLS)),
    )

    assert tables["holdings"] == []
    assert tables["portfolio"]["cash_pct"] == 100.0
    assert tables["pl"]["best"] is None and tables["pl"]["worst"] is None
    assert tables["movers"] == {"gainers": [], "losers": []}
    assert tables["indices"]  # the market still exists when the book is empty


# ---------------------------------------------------------------------------
# Regime inputs - what the Risk Manager is allowed to read
# ---------------------------------------------------------------------------
def test_regime_inputs_use_vixy_day_change_not_its_level(analyst):
    bars = {
        "SPY": series([100.0 + i for i in range(25)]),
        "VIXY": series([20.0] * 24 + [18.0]),
    }
    inputs = analyst.run(
        {"portfolio_value": 1000, "cash": 1000, "holdings": []},
        bars=bars, prices={"SPY": 130.0, "VIXY": 19.8},
    )["regime_inputs"]

    # 19.8 against the previous close of 18.0 - the day move, never the level.
    assert inputs["vixy_day_pct"] == pytest.approx(10.0)
    assert inputs["spy_momentum_5d_pct"] == pytest.approx((130 - 120) / 120 * 100, abs=0.01)
    assert inputs["spy_momentum_20d_pct"] == pytest.approx((130 - 105) / 105 * 100, abs=0.01)


def test_missing_vixy_bars_read_as_unknown_not_as_zero(analyst, portfolio, recorded):
    """A null volatility signal means 'no signal today'. Zero would mean
    'volatility did not move', which is a different and much more confident
    claim than the data supports."""
    inputs = analyst.run(portfolio, **recorded)["regime_inputs"]
    assert inputs["vixy_day_pct"] is None
    assert inputs["spy_momentum_5d_pct"] is not None


# ---------------------------------------------------------------------------
# Review regressions (code-review high, 2026-08-13)
# ---------------------------------------------------------------------------
def test_a_dead_price_feed_reads_as_unknown_not_as_a_flat_day(analyst):
    """REGRESSION: when the price had to be derived from the last bar, the
    previous close was read from that same bar, so every day move came out
    exactly 0.0% - 'the market was flat' rather than 'we do not know'."""
    bars = {
        "SPY": series([600.0] * 24 + [610.0]),       # +1.67% on the last session
        "VIXY": series([20.0] * 24 + [25.0]),        # a 25% volatility spike
    }
    tables = analyst.run(
        {"portfolio_value": 1000, "cash": 1000, "holdings": []},
        bars=bars, prices={}, candidates=["SPY"],
    )

    spy_index = next(i for i in tables["indices"] if i["ticker"] == "SPY")
    assert spy_index["day_pct"] == pytest.approx(1.67, abs=0.01)
    assert tables["regime_inputs"]["vixy_day_pct"] == pytest.approx(25.0)
    assert tables["candidates"][0]["day_pct"] == pytest.approx(1.67, abs=0.01)


def test_a_single_bar_with_no_prior_gives_an_unknown_day_move(analyst):
    """One bar and no live price means there is nothing to compare against.
    None, never 0.0."""
    tables = analyst.run(
        {"portfolio_value": 1000, "cash": 1000, "holdings": []},
        bars={"VIXY": series([20.0]), "SPY": series([600.0])}, prices={},
    )
    assert tables["regime_inputs"]["vixy_day_pct"] is None
    assert next(i for i in tables["indices"] if i["ticker"] == "SPY")["day_pct"] is None


def test_the_in_progress_bar_still_compares_against_yesterday(analyst):
    """The other half of the same fix: when the last bar IS today's partial
    one, the last completed bar is already the right comparison and must not
    be stepped back a further session."""
    bars = {"SPY": [bar(11, 100.0), bar(12, 100.0), bar(13, 105.0)]}  # 13th is today
    tables = analyst.run(
        {"portfolio_value": 1000, "cash": 1000, "holdings": []}, bars=bars, prices={},
    )
    spy = next(i for i in tables["indices"] if i["ticker"] == "SPY")
    assert spy["price"] == 105.0
    assert spy["day_pct"] == pytest.approx(5.0)


def test_a_bar_with_an_unusable_timestamp_is_not_treated_as_completed(analyst, caplog):
    """REGRESSION: an unparseable timestamp was classified as completed, which
    is exactly the partial-bar trap arriving through a different door."""
    bars = {"SPY": [bar(12, 100.0), {**bar(13, 105.0), "timestamp": "not-a-date"}]}

    with caplog.at_level("WARNING"):
        tables = analyst.run(
            {"portfolio_value": 1000, "cash": 1000, "holdings": []},
            bars=bars, prices={"SPY": 105.0},
        )

    assert "[warn]" in caplog.text
    spy = next(i for i in tables["indices"] if i["ticker"] == "SPY")
    assert spy["day_pct"] == pytest.approx(5.0)  # vs the 12th, not vs itself
