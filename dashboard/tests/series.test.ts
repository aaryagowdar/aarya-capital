import { describe, expect, it } from "vitest";
import {
  firstDrawable,
  resolveSeries,
  seriesStats,
  sessionMarks,
  withinWindow,
  type Point,
} from "../src/lib/series";
import type { DashboardAggregate } from "../src/types/generated";
import { fixture, fullSession, transcript } from "./factories";

const ANCHOR = "2026-08-20T19:24:55Z";

function marksOverDays(count: number, everyDays = 1): Point[] {
  const end = Date.parse(ANCHOR);
  return Array.from({ length: count }, (_, index) => ({
    t: new Date(end - (count - 1 - index) * everyDays * 86_400_000).toISOString(),
    v: 100_000 + index * 250,
  }));
}

function emptyAggregate(): DashboardAggregate {
  const degenerate = fixture("dashboard_degenerate");
  return { ...degenerate, generated_at: ANCHOR };
}

describe("sessionMarks", () => {
  it("recovers one mark per session, oldest first", () => {
    const marks = sessionMarks([
      fullSession("2026-08-20-close", 107283.51),
      fullSession("2026-08-19-close", 106402.9),
    ]);
    expect(marks.map((m) => m.v)).toEqual([106402.9, 107283.51]);
  });

  it("drops a session with no messages rather than stacking it at midnight", () => {
    // Two sessions on the same day with no timestamps would land on the same
    // x-position and draw a vertical line through the chart.
    const marks = sessionMarks([
      transcript({ session_id: "2026-08-20-open", messages: [] }),
      transcript({ session_id: "2026-08-20-close", messages: [] }),
    ]);
    expect(marks).toEqual([]);
  });

  it("skips a transcript whose equity snapshot is not a number", () => {
    const broken = transcript({ session_id: "2026-08-20-open" });
    // The schema requires a number; a hand-edited file is how this arrives.
    (broken.equity_snapshot as { portfolio_value: unknown }).portfolio_value = null;
    expect(sessionMarks([broken, fullSession("2026-08-19-close", 106402.9)])).toHaveLength(1);
  });
});

describe("resolveSeries", () => {
  it("prefers the schema's own series and never labels it derived", () => {
    const golden = fixture("dashboard_golden");
    const resolved = resolveSeries(golden, "1M", marksOverDays(20));
    expect(resolved.source).toBe("portfolio_history");
    expect(resolved.note).toBeNull();
    expect(resolved.points).toHaveLength(golden.equity.series["1M"].length);
  });

  it("refuses to synthesize 1D from session marks", () => {
    // Two points a day is not an intraday curve; PLAN.md section 4 says so and
    // drawing one anyway would be a wrong chart, not a degraded one.
    const resolved = resolveSeries(emptyAggregate(), "1D", marksOverDays(40));
    expect(resolved.available).toBe(false);
    expect(resolved.points).toEqual([]);
    expect(resolved.note).toMatch(/intraday/i);
  });

  it("falls back to session marks for 1W and states that it did", () => {
    const resolved = resolveSeries(emptyAggregate(), "1W", marksOverDays(10));
    expect(resolved.source).toBe("session_marks");
    expect(resolved.available).toBe(true);
    expect(resolved.note).toMatch(/not Alpaca portfolio-history/);
    // Only the marks inside the 7-day window, not all ten.
    expect(resolved.points.length).toBeLessThan(10);
  });

  it("reports too-few-marks rather than drawing a one-point line", () => {
    const resolved = resolveSeries(emptyAggregate(), "1W", marksOverDays(1));
    expect(resolved.available).toBe(false);
    expect(resolved.note).toMatch(/fewer than two/i);
  });

  it("keeps the real series even when marks are also available", () => {
    // The fallback must never override a real curve, or it would survive the
    // day the Scribe starts writing them and quietly downgrade the chart.
    const golden = fixture("dashboard_golden");
    expect(resolveSeries(golden, "1W", marksOverDays(30)).source).toBe("portfolio_history");
  });
});

describe("withinWindow", () => {
  it("excludes points older than the window and newer than the anchor", () => {
    const anchor = Date.parse(ANCHOR);
    const points: Point[] = [
      { t: new Date(anchor - 40 * 86_400_000).toISOString(), v: 1 },
      { t: new Date(anchor - 3 * 86_400_000).toISOString(), v: 2 },
      { t: new Date(anchor + 86_400_000).toISOString(), v: 3 },
    ];
    expect(withinWindow(points, "1W", anchor).map((p) => p.v)).toEqual([2]);
  });
});

describe("firstDrawable", () => {
  it("opens on 1D when the real series is present", () => {
    expect(firstDrawable(fixture("dashboard_golden"), [])).toBe("1D");
  });

  it("skips past 1D to the first timeframe the marks can fill", () => {
    expect(firstDrawable(emptyAggregate(), marksOverDays(10))).toBe("1W");
  });

  it("returns a timeframe even when nothing is drawable at all", () => {
    expect(firstDrawable(emptyAggregate(), [])).toBe("1M");
  });
});

describe("seriesStats", () => {
  it("is all-null on an empty series rather than zero", () => {
    expect(seriesStats([])).toEqual({ first: null, last: null, changePct: null, min: 0, max: 0 });
  });

  it("measures the change across the window", () => {
    const stats = seriesStats([
      { t: "2026-08-01T00:00:00Z", v: 100 },
      { t: "2026-08-02T00:00:00Z", v: 110 },
    ]);
    expect(stats.changePct).toBeCloseTo(10, 6);
    expect(stats.min).toBe(100);
    expect(stats.max).toBe(110);
  });
});
