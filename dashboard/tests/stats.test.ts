import { describe, expect, it } from "vitest";
import {
  bigMovers,
  highConviction,
  resolveEvents,
  todaysActivity,
  todaysTrades,
  topLosers,
  topWinners,
} from "../src/lib/stats";
import type { DashboardAggregate, Position } from "../src/types/generated";
import { fixture, fullSession, message, theses, thesis, transcript } from "./factories";

function position(overrides: Partial<Position> & Pick<Position, "ticker">): Position {
  return {
    qty: 10,
    avg_entry_price: 100,
    price: 100,
    day_pct: 0,
    unrealized_pl_pct: 0,
    weight_pct: 10,
    ...overrides,
  };
}

describe("todaysTrades", () => {
  it("takes the date from the session id, not from the wall clock", () => {
    const dashboard = fixture("dashboard_golden");
    const trades = todaysTrades(dashboard);
    expect(trades.length).toBeGreaterThan(0);
    for (const trade of trades) expect(trade.date).toBe("2026-08-20");
  });

  it("counts buys and sells separately", () => {
    const activity = todaysActivity(fixture("dashboard_golden"));
    expect(activity.date).toBe("2026-08-20");
    expect(activity.buys + activity.sells).toBeGreaterThan(0);
  });

  it("reports zero of each on a session with no trades", () => {
    const activity = todaysActivity(fixture("dashboard_degenerate"));
    expect(activity).toEqual({ date: "2026-08-13", buys: 0, sells: 0 });
  });
});

describe("topWinners / topLosers", () => {
  const holdings = [
    position({ ticker: "GILD", unrealized_pl_pct: 11.8 }),
    position({ ticker: "JPM", unrealized_pl_pct: 3.4 }),
    position({ ticker: "MSFT", unrealized_pl_pct: -2.1 }),
    position({ ticker: "TSM", unrealized_pl_pct: -8.9 }),
    position({ ticker: "XLE", unrealized_pl_pct: 0 }),
  ];

  it("ranks winners best first and losers worst first", () => {
    expect(topWinners(holdings).map((h) => h.ticker)).toEqual(["GILD", "JPM"]);
    expect(topLosers(holdings).map((h) => h.ticker)).toEqual(["TSM", "MSFT"]);
  });

  it("leaves a flat position out of both lists", () => {
    // XLE is at exactly 0.0%. It is neither a winner nor a loser, and putting
    // it in either column would state a P&L direction the book does not have.
    expect(topWinners(holdings).map((h) => h.ticker)).not.toContain("XLE");
    expect(topLosers(holdings).map((h) => h.ticker)).not.toContain("XLE");
  });

  it("returns an empty list rather than the least-bad names", () => {
    const allGreen = [
      position({ ticker: "A", unrealized_pl_pct: 5 }),
      position({ ticker: "B", unrealized_pl_pct: 1 }),
    ];
    expect(topLosers(allGreen)).toEqual([]);
    expect(topWinners([])).toEqual([]);
  });
});

describe("highConviction", () => {
  it("distinguishes a missing theses.json from an empty one", () => {
    // The chip renders these two states differently and must be able to.
    expect(highConviction(null)).toBeNull();
    expect(highConviction(theses([]))).toEqual([]);
  });

  it("keeps only theses at or above the threshold, strongest first", () => {
    const result = highConviction(
      theses([
        thesis({ ticker: "GILD", conviction: 8 }),
        thesis({ ticker: "MSFT", conviction: 9 }),
        thesis({ ticker: "JPM", conviction: 7 }),
      ]),
    );
    expect(result!.map((t) => t.ticker)).toEqual(["MSFT", "GILD"]);
  });
});

describe("bigMovers", () => {
  it("reads the Analyst's own mover list from the newest session", () => {
    const movers = bigMovers([
      fullSession("2026-08-19-open", 100_000),
      fullSession("2026-08-20-open", 104_000),
    ]);
    expect(movers.sessionId).toBe("2026-08-20-open");
    expect(movers.gainers.map((m) => m.ticker)).toEqual(["XLE"]);
    expect(movers.losers.map((m) => m.ticker)).toEqual(["GILD", "JPM"]);
  });

  it("falls back to an older session rather than reporting none", () => {
    const empty = transcript({
      session_id: "2026-08-21-close",
      date: "2026-08-21",
      session: "close",
      messages: [
        message({ seq: 0, agent: "analyst", role: "note", payload: { movers: { gainers: [], losers: [] } } }),
      ],
    });
    const movers = bigMovers([empty, fullSession("2026-08-20-open", 104_000)]);
    expect(movers.sessionId).toBe("2026-08-20-open");
  });

  it("says nothing when nothing on record has movers", () => {
    expect(bigMovers([])).toEqual({ gainers: [], losers: [], sessionId: null });
  });
});

describe("resolveEvents", () => {
  const briefing = (events: unknown) =>
    transcript({
      session_id: "2026-08-20-open",
      date: "2026-08-20",
      messages: [
        message({
          seq: 0,
          agent: "researcher",
          role: "briefing",
          payload: { upcoming_events: events },
        }),
      ],
    });

  it("prefers the contract's own list and sorts it by date", () => {
    const dashboard = fixture("dashboard_golden");
    const result = resolveEvents(dashboard, []);
    expect(result.fromContract).toBe(true);
    expect(result.events.map((e) => e.date)).toEqual([
      "2026-08-24",
      "2026-08-27",
      "2026-09-01",
    ]);
  });

  it("falls back to the Researcher's list, and names the session it came from", () => {
    const dashboard = { ...fixture("dashboard_golden"), events: [] } as DashboardAggregate;
    const result = resolveEvents(dashboard, [
      briefing([{ date: "2026-08-24", name: "NVDA earnings", impact: "high" }]),
    ]);
    expect(result.fromContract).toBe(false);
    expect(result.sessionId).toBe("2026-08-20-open");
    expect(result.events).toHaveLength(1);
  });

  it("keeps an unrecognised impact out of the accent tiers", () => {
    // The strip indexes a colour map by `impact`; an unknown string would key
    // to undefined and the tag would render with no class at all.
    const dashboard = { ...fixture("dashboard_golden"), events: [] } as DashboardAggregate;
    const result = resolveEvents(dashboard, [
      briefing([{ date: "2026-08-24", name: "Something", impact: "catastrophic" }]),
    ]);
    expect(result.events[0]!.impact).toBe("low");
  });

  it("returns an empty list when both sources are empty - the normal case", () => {
    const dashboard = { ...fixture("dashboard_golden"), events: [] } as DashboardAggregate;
    expect(resolveEvents(dashboard, [briefing([])])).toEqual({
      events: [],
      sessionId: null,
      fromContract: false,
    });
  });
});
