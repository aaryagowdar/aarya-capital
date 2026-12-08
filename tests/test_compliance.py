"""bot/agents/compliance.py - the rule engine.

This is the money-losing surface of the whole system, so the coverage here is
deliberately adversarial rather than illustrative. Happy-path-only coverage on
a rule engine is the failure this file exists to prevent: every rule gets a
case that *should* be rejected, plus the two v2 defects that are fixed rather
than ported (the trade-count slice, and the stale pre-session snapshot).

The portfolios are synthetic so the arithmetic is exact and checkable by hand;
the recorded session is used at the end to prove the engine survives real
numbers - including its $3.11 of cash, which is why that fixture is worth
having.
"""

import json
from pathlib import Path

import jsonschema
import pytest

from bot import datafeeds
from bot.agents.compliance import (
    MAX_ALLOCATION_PCT,
    MAX_POSITION_PCT,
    MAX_TRADES_PER_SESSION,
    Compliance,
    orders_from_payload,
)
from tests.fakes import FakeTradingClient

PRICES = {"MSFT": 100.0, "NVDA": 200.0, "F": 10.0, "GILD": 50.0}


def portfolio(cash: float, holdings=()) -> dict:
    """holdings: (ticker, qty, price, avg_entry[, qty_available])"""
    rows = []
    for h in holdings:
        ticker, qty, price, entry = h[:4]
        available = h[4] if len(h) > 4 else qty
        rows.append({
            "ticker": ticker,
            "quantity": float(qty),
            "quantity_available": float(available),
            "current_price": float(price),
            "current_value": round(qty * price, 2),
            "avg_entry_price": float(entry),
            "unrealized_pl": round(qty * (price - entry), 2),
            "unrealized_pl_pct": round((price - entry) / entry * 100, 2),
            "day_pct": 0.0,
        })
    return {
        "cash": float(cash),
        "portfolio_value": round(cash + sum(r["current_value"] for r in rows), 2),
        "holdings": rows,
    }


def gate(prices=None, *, known=None) -> Compliance:
    prices = PRICES if prices is None else prices
    known = set(prices) if known is None else known
    return Compliance(
        price_lookup=lambda t: prices.get(t.upper()),
        asset_checker=lambda t: t.upper() in known,
    )


def order(action: str, ticker: str, alloc: float) -> dict:
    return {"action": action, "ticker": ticker, "alloc_pct": alloc, "responds_to": "test"}


def only(report):
    assert len(report.checks) == 1
    return report.checks[0]


# ---------------------------------------------------------------------------
# Rule 1 - long only
# ---------------------------------------------------------------------------
def test_rule_1_sell_of_a_ticker_not_held_is_denied():
    """ADVERSARIAL: shorting is not a sizing mistake, it is a different
    business. There is no allocation at which this becomes acceptable."""
    report = gate().run([order("SELL", "NVDA", 50)], portfolio(1000, [("MSFT", 10, 100, 90)]))

    check = only(report)
    assert (check.approved, check.rule_cited) == (False, 1)
    assert "not held" in check.detail
    assert report.orders == []


def test_rule_1_sell_of_a_held_ticker_is_approved():
    report = gate().run([order("SELL", "MSFT", 50)], portfolio(1000, [("MSFT", 10, 100, 90)]))

    assert only(report).approved
    sized = report.orders[0]
    assert (sized.action, sized.ticker, sized.qty) == ("SELL", "MSFT", 5)
    # Carried so the Trader can compute realized P/L from the FILL price.
    assert sized.avg_entry_price == 90.0


def test_rule_1_sell_is_denied_when_every_share_is_already_committed():
    """qty 10 but qty_available 0 - the shares are backing a resting order.
    Selling them anyway is how a long-only account goes short by accident."""
    report = gate().run(
        [order("SELL", "MSFT", 100)], portfolio(1000, [("MSFT", 10, 100, 90, 0)])
    )
    assert (only(report).approved, only(report).rule_cited) == (False, 1)


# ---------------------------------------------------------------------------
# Rule 2 - per-trade allocation
# ---------------------------------------------------------------------------
def test_rule_2_a_buy_exactly_at_the_cap_is_approved_untouched():
    """ADVERSARIAL: the boundary. 'less than or equal to 20%' must not be
    implemented as 'less than 20%'."""
    report = gate().run([order("BUY", "MSFT", MAX_ALLOCATION_PCT)], portfolio(10_000))

    check = only(report)
    assert check.approved is True
    assert check.rule_cited is None, "nothing resized it, so nothing to cite"
    assert report.orders[0].qty == 20         # 20% of $10,000 / $100
    assert report.orders[0].notional == 2000.0


def test_rule_2_an_overshooting_allocation_is_clamped_and_reported():
    report = gate().run([order("BUY", "MSFT", 45)], portfolio(10_000))

    check = only(report)
    assert (check.approved, check.rule_cited) == (True, 2)
    assert "capped at the 20% per-trade limit" in check.detail
    assert report.orders[0].qty == 20
    assert report.orders[0].alloc_pct_requested == 45
    assert report.orders[0].alloc_pct_applied == MAX_ALLOCATION_PCT


def test_rule_2_a_budget_that_rounds_to_zero_shares_is_denied():
    """ADVERSARIAL: 1% of a $10,000 book is $100, which buys 0 whole shares of
    a $200 stock. Submitting qty=0 is an API error at best."""
    report = gate().run([order("BUY", "NVDA", 1)], portfolio(10_000))

    check = only(report)
    assert (check.approved, check.rule_cited) == (False, 2)
    assert "0 whole shares" in check.detail
    assert report.orders == []


def test_rule_2_sell_allocation_over_100_is_clamped():
    report = gate().run([order("SELL", "MSFT", 150)], portfolio(1000, [("MSFT", 10, 100, 90)]))

    check = only(report)
    assert (check.approved, check.rule_cited) == (True, 2)
    assert report.orders[0].qty == 10


def test_rule_2_a_sell_that_rounds_to_zero_shares_is_denied():
    report = gate().run([order("SELL", "MSFT", 5)], portfolio(1000, [("MSFT", 10, 100, 90)]))

    check = only(report)
    assert (check.approved, check.rule_cited) == (False, 2)
    assert "rounds to 0 whole shares" in check.detail


def test_a_sell_of_essentially_everything_closes_the_position():
    """Ported from v2 on purpose: 99.6% of 10 shares is 9, which leaves a
    1-share stub behind that nobody meant to keep."""
    report = gate().run([order("SELL", "MSFT", 99.6)], portfolio(1000, [("MSFT", 10, 100, 90)]))
    assert report.orders[0].qty == 10


# ---------------------------------------------------------------------------
# Rule 3 - concentration
# ---------------------------------------------------------------------------
def test_rule_3_a_position_already_at_the_cap_is_denied():
    book = portfolio(6_000, [("MSFT", 40, 100, 90)])   # $4,000 of a $10,000 book
    report = gate().run([order("BUY", "MSFT", 5)], book)

    check = only(report)
    assert (check.approved, check.rule_cited) == (False, 3)
    assert "concentration cap" in check.detail


def test_rule_3_sizes_a_buy_down_to_the_remaining_room():
    book = portfolio(7_500, [("MSFT", 25, 100, 90)])   # $2,500 of a $10,000 book
    report = gate().run([order("BUY", "MSFT", MAX_ALLOCATION_PCT)], book)

    check = only(report)
    assert (check.approved, check.rule_cited) == (True, 3)
    # Room is 30% of $10,000 - $2,500 = $500, i.e. 5 shares, not the 20 the
    # per-trade cap alone would have allowed.
    assert report.orders[0].qty == 5
    assert "concentration cap" in check.detail


def test_rule_3_is_recomputed_against_live_state_within_a_session():
    """v2 computed room against a portfolio_value snapshot taken before any of
    the session's fills, so a second buy of the same ticker double-counted its
    own room. Here the first order updates the position before the second is
    judged."""
    book = portfolio(10_000, [("MSFT", 10, 100, 90)])  # $1,000 of an $11,000 book
    report = gate().run([order("BUY", "MSFT", 20), order("BUY", "MSFT", 20)], book)

    first, second = report.orders[0], report.checks[1]
    assert first.qty == 22                              # 20% of $11,000 / $100
    # Position is now $1,000 + $2,200 = $3,200 against a 30% cap of $3,300, so
    # only $100 of room is left - one share, not another twenty-two.
    assert second.approved is True
    assert second.rule_cited == 3
    assert report.orders[1].qty == 1


# ---------------------------------------------------------------------------
# Rule 4 - valid, tradable US ticker
# ---------------------------------------------------------------------------
def test_rule_4_an_unknown_ticker_is_denied():
    """ADVERSARIAL: the model hallucinated a symbol, or typed a real company's
    name instead of its ticker."""
    report = gate().run([order("BUY", "MSFTT", 10)], portfolio(10_000))

    check = only(report)
    assert (check.approved, check.rule_cited) == (False, 4)
    assert "not a tradable US equity" in check.detail


def test_rule_4_a_known_but_untradable_ticker_is_denied():
    """Halted, delisted or OTC: the assets endpoint knows it and refuses it.
    Price availability alone would have let this through."""
    engine = Compliance(price_lookup=lambda t: 100.0, asset_checker=lambda t: False)
    assert only(engine.run([order("BUY", "MSFT", 10)], portfolio(10_000))).rule_cited == 4


def test_rule_4_an_unpriceable_ticker_is_denied():
    engine = Compliance(price_lookup=lambda t: None, asset_checker=lambda t: True)
    check = only(engine.run([order("BUY", "MSFT", 10)], portfolio(10_000)))
    assert (check.approved, check.rule_cited) == (False, 4)
    assert "No live price" in check.detail


# ---------------------------------------------------------------------------
# Rule 5 - cash
# ---------------------------------------------------------------------------
def test_rule_5_sizes_a_buy_down_to_available_cash():
    book = portfolio(450, [("GILD", 191, 50, 45)])     # a $10,000 book, $450 cash
    report = gate().run([order("BUY", "MSFT", MAX_ALLOCATION_PCT)], book)

    check = only(report)
    assert (check.approved, check.rule_cited) == (True, 5)
    assert report.orders[0].qty == 4                    # $450 buys 4 shares at $100
    assert "available cash" in check.detail


def test_rule_5_insufficient_cash_after_earlier_fills_in_the_same_session():
    """ADVERSARIAL: the case v2's estimated-price bookkeeping got wrong. Each
    approved order has to spend the cash it commits before the next is judged,
    or a session can approve four trades it cannot pay for."""
    book = portfolio(2_500, [("GILD", 150, 50, 45)])   # $10,000 book, $2,500 cash
    report = gate().run(
        [order("BUY", "MSFT", 20), order("BUY", "NVDA", 20)], book
    )

    assert report.orders[0].qty == 20                   # $2,000 of the $2,500
    second = report.checks[1]
    assert second.approved is True and second.rule_cited == 5
    assert report.orders[1].qty == 2                    # $500 left buys 2 at $200
    assert report.cash_remaining == pytest.approx(100.0)


def test_rule_5_denies_outright_when_no_cash_is_left():
    book = portfolio(150, [("GILD", 197, 50, 45)])
    report = gate().run([order("BUY", "NVDA", 20)], book)  # $200 a share, $150 cash

    check = only(report)
    assert (check.approved, check.rule_cited) == (False, 5)
    assert "available cash" in check.detail


def test_a_sell_earlier_in_the_session_funds_a_later_buy():
    book = portfolio(0, [("GILD", 100, 50, 45)])       # $5,000 book, no cash
    report = gate().run(
        [order("SELL", "GILD", 100), order("BUY", "MSFT", 20)], book
    )

    assert [o.qty for o in report.orders] == [100, 10]  # $5,000 freed, 20% = $1,000
    assert report.cash_remaining == pytest.approx(4_000.0)


def test_cash_is_never_driven_negative_across_a_session():
    book = portfolio(1_000, [("GILD", 180, 50, 45)])
    report = gate().run([order("BUY", "MSFT", 20) for _ in range(4)], book)

    assert report.cash_remaining >= 0
    assert sum(o.notional for o in report.orders) <= 1_000


# ---------------------------------------------------------------------------
# Rule 6 - trades per session
# ---------------------------------------------------------------------------
def test_rule_6_the_fifth_trade_is_denied():
    """ADVERSARIAL: the CIO's contract allows up to four orders, but nothing
    stops a fifth arriving."""
    report = gate().run(
        [order("BUY", "MSFT", 5) for _ in range(5)], portfolio(100_000)
    )

    assert len(report.orders) == MAX_TRADES_PER_SESSION
    fifth = report.checks[4]
    assert (fifth.approved, fifth.rule_cited) == (False, 6)
    assert "already approved" in fifth.detail


def test_rule_6_denied_orders_do_not_consume_a_slot():
    """REGRESSION - v2's bug (docs/LESSONS.md). It sliced the proposal list to
    four *before* filtering out the skips, so three rejections meant one real
    trade. Rule 6 now counts approved orders only."""
    orders = [
        order("SELL", "NVDA", 50),      # denied, rule 1 (not held)
        order("BUY", "MSFTT", 10),      # denied, rule 4 (unknown)
        order("BUY", "NVDA", 0.1),      # denied, rule 2 (0 shares)
        order("BUY", "MSFT", 5),
        order("BUY", "NVDA", 5),
        order("BUY", "F", 5),
        order("BUY", "GILD", 5),
    ]
    report = gate().run(orders, portfolio(100_000))

    assert [c.approved for c in report.checks] == [False, False, False, True, True, True, True]
    assert len(report.orders) == MAX_TRADES_PER_SESSION


# ---------------------------------------------------------------------------
# Malformed input
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("raw", [
    {"action": "HOLD", "ticker": "MSFT", "alloc_pct": 10},
    {"action": "BUY", "ticker": "", "alloc_pct": 10},
    {"action": "BUY", "ticker": "MSFT", "alloc_pct": 0},
    {"action": "BUY", "ticker": "MSFT", "alloc_pct": -5},
    {"action": "BUY", "ticker": "MSFT", "alloc_pct": "lots"},
    {},
])
def test_malformed_orders_are_denied_without_a_rule_number(raw):
    report = gate().run([raw], portfolio(10_000))
    check = only(report)
    assert check.approved is False
    assert check.rule_cited is None
    assert report.orders == []


def test_lowercase_tickers_and_actions_are_normalized():
    report = gate().run(
        [{"action": "buy", "ticker": " msft ", "alloc_pct": 10}], portfolio(10_000)
    )
    assert report.orders[0].ticker == "MSFT"
    assert report.orders[0].action == "BUY"


def test_orders_from_payload_tolerates_a_failed_agent():
    assert orders_from_payload(None) == []
    assert orders_from_payload({}) == []
    assert orders_from_payload({"orders": None}) == []
    assert orders_from_payload({"orders": []}) == []
    assert orders_from_payload({"orders": [order("BUY", "MSFT", 5)]})[0]["ticker"] == "MSFT"


# ---------------------------------------------------------------------------
# Report contract
# ---------------------------------------------------------------------------
def test_checks_render_as_the_dashboard_stamp_shape():
    """schemas/dashboard.json's verdicts.compliance items are
    additionalProperties:false, so the richer internal check has to project
    down to exactly four keys."""
    schema = json.loads(Path("schemas/dashboard.json").read_text(encoding="utf-8"))
    item_schema = schema["properties"]["verdicts"]["properties"]["compliance"]["items"]

    report = gate().run(
        [order("BUY", "MSFT", 45), order("SELL", "NVDA", 50)], portfolio(10_000)
    )
    rendered = report.to_dashboard()

    assert len(rendered) == 2
    for item in rendered:
        jsonschema.validate(item, item_schema)
        assert set(item) == {"ticker", "approved", "rule_cited", "detail"}


def test_every_cited_rule_is_one_of_the_six():
    report = gate().run(
        [
            order("SELL", "NVDA", 50), order("BUY", "MSFTT", 10),
            order("BUY", "NVDA", 0.1), order("BUY", "MSFT", 45),
        ],
        portfolio(10_000),
    )
    assert all(c.rule_cited in {None, 1, 2, 3, 4, 5, 6} for c in report.checks)


def test_an_empty_order_list_is_a_valid_outcome():
    report = gate().run([], portfolio(10_000))
    assert report.orders == [] and report.checks == []
    assert "0 order(s) approved" in report.summary()


# ---------------------------------------------------------------------------
# The recorded session - real numbers, including $3.11 of cash
# ---------------------------------------------------------------------------
def test_the_recorded_cash_constrained_session_denies_every_buy(session_dir):
    client = FakeTradingClient(session_dir)
    book = datafeeds.fetch_portfolio_state(client)
    engine = Compliance(
        price_lookup=datafeeds.make_price_lookup({"MSFT": 498.58, "GILD": 137.195}),
        asset_checker=datafeeds.make_asset_checker(client),
    )

    report = engine.run([order("BUY", "MSFT", 10), order("BUY", "GILD", 10)], book)

    assert report.orders == []
    assert [c.rule_cited for c in report.checks] == [5, 5]  # $3.11 buys nothing


def test_the_recorded_session_can_still_sell(session_dir):
    client = FakeTradingClient(session_dir)
    book = datafeeds.fetch_portfolio_state(client)
    engine = Compliance(
        price_lookup=datafeeds.make_price_lookup({"MSFT": 498.58}),
        asset_checker=datafeeds.make_asset_checker(client),
    )

    report = engine.run([order("SELL", "MSFT", 50)], book)

    sized = report.orders[0]
    assert sized.action == "SELL" and sized.qty == 32  # half of the 65 shares held
    assert sized.avg_entry_price == 400.22


def test_limits_are_the_documented_six():
    """CLAUDE.md: changing these requires a human. Pinning them here makes an
    accidental edit a failing test rather than a live behavior change."""
    assert (MAX_TRADES_PER_SESSION, MAX_ALLOCATION_PCT, MAX_POSITION_PCT) == (4, 20.0, 30.0)


# ---------------------------------------------------------------------------
# Rule 7 - no leveraged or inverse products (owner's decision, 2026-12-03)
# ---------------------------------------------------------------------------
NAMES = {
    "MSFT": "Microsoft Corporation Common Stock",
    "SOXL": "Direxion Daily Semiconductor Bull 3X Shares",
    "SQQQ": "ProShares UltraPro Short QQQ",
    "SH": "ProShares Short S&P500",
    "XYZI": "Some Fund -1x Inverse ETF",
    "SHV": "iShares Short Treasury Bond ETF",
    "VGSH": "Vanguard Short-Term Treasury ETF",
    "BBW": "Build-A-Bear Workshop, Inc.",
    "UCTT": "Ultra Clean Holdings, Inc. Common Stock",
    "SCUS": "Schwab Ultra-Short Income ETF",
    "USEP": "Innovator U.S. Equity Ultra Buffer ETF - September",
    "AMUN": "abrdn Funds Ultra Short Municipal  Income Active ETF",
    "BUSM": "EA Bridgeway Ultra-Small Company Market ETF",
    "CLSE": "Convergence Long/Short Equity ETF",
    "DUSB": "Dimensional Ultrashort Fixed Income ETF",
    "URTY": "ProShares UltraPro Russell2000",
    "AGQ": "ProShares Ultra Silver",
    "BIS": "ProShares Trust ProShares UltraShort Nasdaq Biotechnology",
    "DZZ": "DB Gold Double Short ETN due February 15, 2038",
    "CRSH": "YieldMax Short TSLA Option Income Strategy ETF",
    "RDIV": "Invesco S&P Ultra Dividend Revenue ETF",
    "SPTU": "State Street SPDR Portfolio Ultra Short TBill Index ETF",
    "TBUX": "T. Rowe Price Ultra Short-Term Bond ETF",
    "SHYD": "VanEck Short High Yield Muni ETF",
}
R7_PRICES = {**PRICES, **{t: 30.0 for t in ("SCUS", "USEP", "AMUN", "BUSM", "CLSE", "DUSB",
                                               "URTY", "AGQ", "BIS", "DZZ", "CRSH",
                                               "RDIV", "SPTU", "TBUX", "SHYD")}, "BBW": 60.0, "UCTT": 30.0, "SOXL": 30.0, "SQQQ": 20.0, "SH": 40.0, "XYZI": 25.0, "SHV": 110.0, "VGSH": 58.0}


def gate7(names=NAMES) -> Compliance:
    return Compliance(
        price_lookup=lambda t: R7_PRICES.get(t.upper()),
        asset_checker=lambda t: t.upper() in R7_PRICES,
        asset_namer=lambda t: names.get(t.upper()),
    )


@pytest.mark.parametrize("ticker", ["SOXL", "SQQQ", "SH", "XYZI", "URTY", "AGQ", "BIS", "DZZ", "CRSH"])
def test_rule_7_a_leveraged_or_inverse_buy_is_denied(ticker):
    check = only(gate7().run([order("BUY", ticker, 5)], portfolio(100_000)))
    assert (check.approved, check.rule_cited) == (False, 7)


@pytest.mark.parametrize("ticker", ["MSFT", "SHV", "VGSH", "BBW", "UCTT", "SCUS", "USEP", "AMUN", "BUSM", "CLSE", "DUSB",
                                    "RDIV", "SPTU", "TBUX", "SHYD"])
def test_rule_7_ordinary_and_short_term_bond_funds_are_not_caught(ticker):
    check = only(gate7().run([order("BUY", ticker, 5)], portfolio(100_000)))
    assert check.approved


def test_rule_7_never_traps_the_firm_in_a_leveraged_position():
    """Selling one already held must always be possible."""
    book = portfolio(10_000, [("SOXL", 100, 30.0, 25.0)])
    check = only(gate7().run([order("SELL", "SOXL", 100)], book))
    assert check.approved


def test_rule_7_fails_closed_when_the_name_cannot_be_read():
    check = only(gate7(names={}).run([order("BUY", "MSFT", 5)], portfolio(100_000)))
    assert (check.approved, check.rule_cited) == (False, 7)


def test_rule_7_known_tickers_are_denied_even_without_a_namer():
    check = only(gate(R7_PRICES).run([order("BUY", "SOXL", 5)], portfolio(100_000)))
    assert (check.approved, check.rule_cited) == (False, 7)


def test_rule_7_namer_denies_on_a_broken_client():
    class Broken:
        def get_asset(self, _):
            raise RuntimeError("outage")
    assert datafeeds.make_asset_namer(Broken())("MSFT") is None


def test_sized_order_carries_sleeve_and_untagged_defaults_tactical() -> None:
    report = gate().run(
        [{**order("BUY", "MSFT", 5), "sleeve": "core", "horizon": "years"}, order("BUY", "F", 1)],
        portfolio(100000),
    )
    assert (report.orders[0].sleeve, report.orders[0].horizon) == ("core", "years")
    assert (report.orders[1].sleeve, report.orders[1].horizon) == ("tactical", "weeks")


# ---------------------------------------------------------------------------
# Rule 8 - the drawdown brake and the safe-sleeve allowlist (Phase 12, C13)
# ---------------------------------------------------------------------------
from bot.agents.compliance import check_retag  # noqa: E402

R8_PRICES = {**PRICES, "SGOV": 100.0, "XYZ": 10.0, "SPY": 600.0, "SCHD": 30.0, "TINY": 5.0}
BROAD = {"SPY": True, "SCHD": True, "MSFT": True, "TINY": False}


def brake_gate(*, brake_on: bool) -> Compliance:
    return Compliance(
        price_lookup=lambda t: R8_PRICES.get(t.upper()),
        asset_checker=lambda t: t.upper() in R8_PRICES,
        brake_on=brake_on,
        broad_checker=lambda t: BROAD.get(t.upper()),
    )


def tagged(action: str, ticker: str, alloc: float, sleeve: str | None) -> dict:
    o = order(action, ticker, alloc)
    if sleeve:
        o["sleeve"] = sleeve
    return o


def test_rule8_safe_requires_allowlist_even_without_brake() -> None:
    denied = only(brake_gate(brake_on=False).run([tagged("BUY", "XYZ", 2, "safe")], portfolio(100000)))
    assert not denied.approved and denied.rule_cited == 8 and "SGOV" in denied.detail
    ok = only(brake_gate(brake_on=False).run([tagged("BUY", "SGOV", 2, "safe")], portfolio(100000)))
    assert ok.approved


def test_rule8_brake_blocks_tactical_and_speculative_buys() -> None:
    for sleeve in ("tactical", "speculative"):
        c = only(brake_gate(brake_on=True).run([tagged("BUY", "MSFT", 2, sleeve)], portfolio(100000)))
        assert not c.approved and c.rule_cited == 8 and "brake" in c.detail


def test_rule8_brake_blocks_untagged_buy() -> None:
    c = only(brake_gate(brake_on=True).run([tagged("BUY", "MSFT", 2, None)], portfolio(100000)))
    assert not c.approved and c.rule_cited == 8


def test_rule8_brake_allows_sp500_core_and_etf_dividend() -> None:
    r = brake_gate(brake_on=True).run(
        [tagged("BUY", "SPY", 5, "core"), tagged("BUY", "SCHD", 2, "dividend")], portfolio(100000))
    assert [c.approved for c in r.checks] == [True, True]


def test_rule8_brake_denies_core_smallcap_and_unknown_broadness() -> None:
    r = brake_gate(brake_on=True).run(
        [tagged("BUY", "TINY", 1, "core"), tagged("BUY", "XYZ", 1, "dividend")], portfolio(100000))
    assert [(c.approved, c.rule_cited) for c in r.checks] == [(False, 8), (False, 8)]


def test_rule8_brake_never_blocks_sells() -> None:
    c = only(brake_gate(brake_on=True).run(
        [tagged("SELL", "MSFT", 100, "speculative")], portfolio(0, [("MSFT", 10, 100.0, 90.0)])))
    assert c.approved


def test_brake_off_control_allows_tactical() -> None:
    c = only(brake_gate(brake_on=False).run([tagged("BUY", "MSFT", 2, "tactical")], portfolio(100000)))
    assert c.approved


def test_check_retag_into_core_under_brake() -> None:
    broad = lambda t: BROAD.get(t)  # noqa: E731
    assert check_retag({"ticker": "TINY", "sleeve": "core"}, brake_on=True, broad_checker=broad)
    assert check_retag({"ticker": "SPY", "sleeve": "core"}, brake_on=True, broad_checker=broad) is None
    assert check_retag({"ticker": "TINY", "sleeve": "core"}, brake_on=False, broad_checker=broad) is None
    assert check_retag({"ticker": "XYZ", "sleeve": "safe"}, brake_on=False, broad_checker=broad)
    assert check_retag({"ticker": "XLE", "sleeve": "tactical"}, brake_on=True, broad_checker=broad) is None
