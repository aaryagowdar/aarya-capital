import {
  anchorMs,
  resolveSeries,
  sessionTimestamp,
  withinWindow,
  type Point,
  type Timeframe,
} from "./series";
import type { DashboardAggregate, SessionTranscript } from "../types/generated";

/** The benchmark. SPY is the only index the Analyst quotes on every session. */
export const BENCHMARK_TICKER = "SPY";

interface AnalystPayload {
  indices?: unknown;
}

/**
 * SPY's price at each session, recovered from the Analyst's own tables.
 *
 * `dashboard.json` carries SPY's *current* price and day move but no history at
 * all, so there is nothing in the contract to compare the book against over a
 * window. The Analyst's `indices` payload has been written into every
 * transcript since Phase 3, which makes a per-session SPY series recoverable
 * the same way the equity marks are - and it carries the same warning label,
 * for the same reason: two points a day is a comparison of session closes, not
 * a price curve.
 */
export function benchmarkMarks(
  transcripts: readonly SessionTranscript[],
  ticker: string = BENCHMARK_TICKER,
): Point[] {
  const points: Point[] = [];

  for (const transcript of transcripts) {
    const message = transcript.messages?.find((m) => m.agent === "analyst");
    const payload = message?.payload;
    if (!payload || typeof payload !== "object") continue;

    const indices = (payload as AnalystPayload).indices;
    if (!Array.isArray(indices)) continue;

    const quote = indices.find(
      (item) => item && typeof item === "object" && (item as { ticker?: unknown }).ticker === ticker,
    ) as { price?: unknown } | undefined;

    const price = quote?.price;
    if (typeof price !== "number" || !Number.isFinite(price) || price <= 0) continue;

    const t = sessionTimestamp(transcript);
    if (t) points.push({ t, v: price });
  }

  points.sort((a, b) => Date.parse(a.t) - Date.parse(b.t));

  const seen = new Set<string>();
  return points.filter((point) => (seen.has(point.t) ? false : (seen.add(point.t), true)));
}

/** A series rebased so its first point is 100 - the only way two instruments
 *  with different price scales can share one axis. */
export function rebase(points: readonly Point[]): Point[] {
  const first = points[0]?.v;
  if (typeof first !== "number" || first === 0) return [];
  return points.map((point) => ({ t: point.t, v: (point.v / first) * 100 }));
}

function changePct(points: readonly Point[]): number | null {
  const first = points[0]?.v;
  const last = points[points.length - 1]?.v;
  if (typeof first !== "number" || typeof last !== "number" || first === 0) return null;
  return ((last - first) / first) * 100;
}

export interface Comparison {
  timeframe: Timeframe;
  /** Both rebased to 100 at the window's first point. Empty when unavailable. */
  portfolio: Point[];
  benchmark: Point[];
  portfolioPct: number | null;
  benchmarkPct: number | null;
  /** Portfolio minus benchmark, in points of percent. Null if either is. */
  alphaPct: number | null;
  available: boolean;
  /** Why there is nothing to draw, or where the two sides came from. */
  note: string | null;
  /**
   * True when either side came from session marks rather than a real series.
   *
   * The benchmark side always is - there is no SPY history in the contract at
   * all - so today this is true whenever `available` is. It stays a field
   * rather than a constant so that the day a SPY series is added to
   * `dashboard.json`, the label is switched off by this one expression instead
   * of being deleted from the panel.
   */
  derived: boolean;
}

const UNAVAILABLE = {
  portfolio: [] as Point[],
  benchmark: [] as Point[],
  portfolioPct: null,
  benchmarkPct: null,
  alphaPct: null,
  available: false,
  derived: false,
};

/**
 * The book against SPY over one timeframe.
 *
 * The portfolio side defers to `resolveSeries`, so it uses the real Alpaca
 * portfolio-history series whenever the Scribe writes one and the session marks
 * otherwise - the same precedence, and the same honesty label, as the equity
 * panel. Both sides are rebased to 100 at the start of the window rather than
 * compared on price, and `alphaPct` is stated in points of percent because that
 * is the only claim two series of different lengths can jointly support.
 */
export function compareToBenchmark(
  dashboard: DashboardAggregate,
  timeframe: Timeframe,
  marks: readonly Point[],
  benchmark: readonly Point[],
): Comparison {
  const resolved = resolveSeries(dashboard, timeframe, marks);
  if (!resolved.available || resolved.points.length < 2) {
    return {
      ...UNAVAILABLE,
      timeframe,
      note: resolved.note ?? `No portfolio series for ${timeframe}.`,
    };
  }

  const windowed = withinWindow(benchmark, timeframe, anchorMs(dashboard));
  if (windowed.length < 2) {
    return {
      ...UNAVAILABLE,
      timeframe,
      note:
        `Fewer than two ${BENCHMARK_TICKER} quotes in this window. The benchmark is ` +
        `recovered from the Analyst's tables, one quote per session - there is no ` +
        `${BENCHMARK_TICKER} price history in the contract.`,
    };
  }

  const portfolioPct = changePct(resolved.points);
  const benchmarkPct = changePct(windowed);

  return {
    timeframe,
    portfolio: rebase(resolved.points),
    benchmark: rebase(windowed),
    portfolioPct,
    benchmarkPct,
    alphaPct:
      portfolioPct === null || benchmarkPct === null ? null : portfolioPct - benchmarkPct,
    available: true,
    // The benchmark side is recovered from transcripts in every case.
    derived: true,
    note:
      `${BENCHMARK_TICKER} from ${windowed.length} session quotes in the Analyst's tables; ` +
      `book from ${
        resolved.source === "session_marks"
          ? `${resolved.points.length} session equity marks`
          : "Alpaca portfolio-history"
      }.`,
  };
}
