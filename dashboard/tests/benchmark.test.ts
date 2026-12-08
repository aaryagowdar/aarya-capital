import { describe, expect, it } from "vitest";
import { benchmarkMarks, compareToBenchmark, rebase } from "../src/lib/benchmark";
import type { DashboardAggregate } from "../src/types/generated";
import { fixture, fullSession, message, transcript } from "./factories";

function aggregate(overrides: Partial<DashboardAggregate> = {}): DashboardAggregate {
  const base = fixture("dashboard_golden");
  return {
    ...base,
    equity: { ...base.equity, series: { "1D": [], "1W": [], "1M": [], "1Y": [] } },
    generated_at: "2026-08-20T19:24:55Z",
    ...overrides,
  };
}

/** Two sessions a day for three days, with SPY quoted in the Analyst's table. */
function sessions() {
  return [
    fullSession("2026-08-18-open", 100_000, { spyPrice: 700 }),
    fullSession("2026-08-19-open", 102_000, { spyPrice: 710 }),
    fullSession("2026-08-20-open", 104_000, { spyPrice: 714 }),
  ];
}

describe("benchmarkMarks", () => {
  it("reads SPY out of the Analyst's index table, oldest first", () => {
    const marks = benchmarkMarks(sessions());
    expect(marks.map((mark) => mark.v)).toEqual([700, 710, 714]);
    expect(marks[0]!.t < marks[2]!.t).toBe(true);
  });

  it("skips a session whose Analyst never quoted the benchmark", () => {
    const silent = transcript({
      session_id: "2026-08-17-open",
      date: "2026-08-17",
      messages: [
        message({
          seq: 0,
          agent: "analyst",
          role: "note",
          timestamp: "2026-08-17T13:35:00Z",
          payload: { indices: [{ ticker: "QQQ", price: 712, day_pct: 0.1 }] },
        }),
      ],
    });
    expect(benchmarkMarks([silent, ...sessions()])).toHaveLength(3);
  });

  it("skips a session with no Analyst at all rather than throwing", () => {
    // An aborted CIO session has a briefing and a warning and nothing else.
    const aborted = transcript({ session_id: "2026-08-14-open", date: "2026-08-14" });
    expect(() => benchmarkMarks([aborted])).not.toThrow();
    expect(benchmarkMarks([aborted])).toEqual([]);
  });

  it("refuses a non-positive price instead of plotting it", () => {
    const bad = fullSession("2026-08-18-open", 100_000, { spyPrice: 0 });
    expect(benchmarkMarks([bad])).toEqual([]);
  });
});

describe("rebase", () => {
  it("puts the first point at 100 and scales the rest", () => {
    expect(rebase([{ t: "a", v: 700 }, { t: "b", v: 714 }])).toEqual([
      { t: "a", v: 100 },
      { t: "b", v: 102 },
    ]);
  });

  it("returns nothing rather than dividing by a zero first point", () => {
    expect(rebase([{ t: "a", v: 0 }, { t: "b", v: 10 }])).toEqual([]);
    expect(rebase([])).toEqual([]);
  });
});

describe("compareToBenchmark", () => {
  const transcripts = sessions();
  const marks = [
    { t: "2026-08-18T13:35:00Z", v: 100_000 },
    { t: "2026-08-19T13:35:00Z", v: 102_000 },
    { t: "2026-08-20T13:35:00Z", v: 104_000 },
  ];

  it("states alpha as the difference between the two window changes", () => {
    const result = compareToBenchmark(aggregate(), "1W", marks, benchmarkMarks(transcripts));
    expect(result.available).toBe(true);
    expect(result.portfolioPct).toBeCloseTo(4, 6);
    expect(result.benchmarkPct).toBeCloseTo(2, 6);
    expect(result.alphaPct).toBeCloseTo(2, 6);
  });

  it("rebases both sides to 100 so they share one axis", () => {
    const result = compareToBenchmark(aggregate(), "1W", marks, benchmarkMarks(transcripts));
    expect(result.portfolio[0]!.v).toBe(100);
    expect(result.benchmark[0]!.v).toBe(100);
    expect(result.portfolio.at(-1)!.v).toBeCloseTo(104, 6);
    expect(result.benchmark.at(-1)!.v).toBeCloseTo(102, 6);
  });

  it("labels the comparison as derived and names both sources", () => {
    const result = compareToBenchmark(aggregate(), "1W", marks, benchmarkMarks(transcripts));
    expect(result.derived).toBe(true);
    expect(result.note).toMatch(/SPY from 3 session quotes/);
    expect(result.note).toMatch(/session equity marks/);
  });

  it("says so when the benchmark has too few quotes in the window", () => {
    const result = compareToBenchmark(aggregate(), "1W", marks, [
      { t: "2026-08-20T13:35:00Z", v: 714 },
    ]);
    expect(result.available).toBe(false);
    expect(result.alphaPct).toBeNull();
    expect(result.note).toMatch(/Fewer than two SPY quotes/);
  });

  it("refuses 1D for the same reason the equity curve does", () => {
    // No intraday portfolio series means no intraday comparison, and a "day"
    // drawn from two session marks would be a wrong line, not a rough one.
    const result = compareToBenchmark(aggregate(), "1D", marks, benchmarkMarks(transcripts));
    expect(result.available).toBe(false);
    expect(result.note).toMatch(/intraday/i);
  });

  it("uses the real portfolio-history series when the contract carries one", () => {
    const real = fixture("dashboard_golden");
    const result = compareToBenchmark(real, "1W", marks, benchmarkMarks(transcripts));
    expect(result.available).toBe(true);
    expect(result.note).toMatch(/Alpaca portfolio-history/);
    expect(result.note).not.toMatch(/session equity marks/);
  });

  it("clips the benchmark to the window, not to its whole history", () => {
    // The mutation this exists to catch is dropping `withinWindow` on the SPY
    // side: over 1W the panel would then quote a month of market return
    // against a week of the book's, and the alpha would be pure fiction. SPY
    // runs 600 -> 700 -> 714, but only the last two marks are inside 1W.
    const wide = [
      { t: "2026-08-03T13:35:00Z", v: 600 },
      { t: "2026-08-18T13:35:00Z", v: 700 },
      { t: "2026-08-20T13:35:00Z", v: 714 },
    ];
    const bookMarks = [
      { t: "2026-08-03T13:35:00Z", v: 90_000 },
      { t: "2026-08-18T13:35:00Z", v: 100_000 },
      { t: "2026-08-20T13:35:00Z", v: 104_000 },
    ];

    const week = compareToBenchmark(aggregate(), "1W", bookMarks, wide);
    expect(week.benchmark).toHaveLength(2);
    expect(week.benchmarkPct).toBeCloseTo(2, 6);
    expect(week.portfolioPct).toBeCloseTo(4, 6);
    expect(week.note).toMatch(/SPY from 2 session quotes/);

    // And the wider window really does see the older mark, so the clip above
    // is the window doing its job rather than the older mark being dropped.
    const month = compareToBenchmark(aggregate(), "1M", bookMarks, wide);
    expect(month.benchmark).toHaveLength(3);
    expect(month.benchmarkPct).toBeCloseTo(19, 6);
  });

  it("reports no alpha at all when either side is missing, rather than zero", () => {
    // Zero alpha is a claim: "the book matched the market". Missing is not.
    const result = compareToBenchmark(aggregate(), "1M", [], benchmarkMarks(transcripts));
    expect(result.alphaPct).toBeNull();
    expect(result.portfolioPct).toBeNull();
    expect(result.benchmarkPct).toBeNull();
  });
});
