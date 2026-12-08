import type { DashboardAggregate, SessionTranscript } from "../types/generated";

export const TIMEFRAMES = ["1D", "1W", "1M", "1Y"] as const;
export type Timeframe = (typeof TIMEFRAMES)[number];

export interface Point {
  t: string;
  v: number;
}

export type SeriesSource = "portfolio_history" | "session_marks" | "none";

export interface ResolvedSeries {
  timeframe: Timeframe;
  points: Point[];
  source: SeriesSource;
  /** False means the toggle is offered but disabled, with `note` as the reason. */
  available: boolean;
  /** A stated fact about what is missing. Null when the real series is present. */
  note: string | null;
}

const WINDOW_DAYS: Record<Timeframe, number> = { "1D": 1, "1W": 7, "1M": 31, "1Y": 366 };

const MS_PER_DAY = 86_400_000;

/**
 * Two equity marks a day - one per session - recovered from the transcripts.
 *
 * This is the fallback, and PLAN.md section 4 is explicit that it is not a
 * substitute: "a rolling two-points-per-day append could never power the 1D or
 * 1Y toggles". It is here because `bot/main.py` leaves `equity.series` empty on
 * every real session today (the four Alpaca portfolio-history series are a
 * `bot/` change, out of scope for this phase), and an equity panel that is
 * permanently blank tells the reader nothing at all. Everything downstream
 * labels it as derived rather than passing it off as the real curve.
 */
export function sessionMarks(transcripts: readonly SessionTranscript[]): Point[] {
  const points: Point[] = [];
  for (const transcript of transcripts) {
    const value = transcript?.equity_snapshot?.portfolio_value;
    if (typeof value !== "number" || !Number.isFinite(value)) continue;
    const t = sessionTimestamp(transcript);
    if (t) points.push({ t, v: value });
  }
  points.sort((a, b) => Date.parse(a.t) - Date.parse(b.t));
  return dedupeByTimestamp(points);
}

/**
 * When the equity was actually snapped: the first message of the session, which
 * is the Analyst building its tables off the account. Falling back to midnight
 * on the session date would stack the morning and afternoon marks on the same
 * x-position, so a session with no messages is dropped instead.
 *
 * Exported because the SPY benchmark marks have to sit on the SAME x-positions
 * as the equity marks - both are read out of the Analyst's tables at the top of
 * the session, and a benchmark stamped at a different time than the portfolio
 * it is compared against is not a comparison.
 */
export function sessionTimestamp(transcript: SessionTranscript): string | null {
  const first = transcript.messages?.[0]?.timestamp;
  if (typeof first === "string" && !Number.isNaN(Date.parse(first))) return first;
  return null;
}

function dedupeByTimestamp(points: Point[]): Point[] {
  const seen = new Set<string>();
  return points.filter((point) => {
    if (seen.has(point.t)) return false;
    seen.add(point.t);
    return true;
  });
}

export function withinWindow(points: readonly Point[], timeframe: Timeframe, anchorMs: number): Point[] {
  const floor = anchorMs - WINDOW_DAYS[timeframe] * MS_PER_DAY;
  return points.filter((point) => {
    const ms = Date.parse(point.t);
    return Number.isFinite(ms) && ms >= floor && ms <= anchorMs;
  });
}

/** The right-hand edge of every window: when the aggregate was written. */
export function anchorMs(dashboard: DashboardAggregate): number {
  const parsed = Date.parse(dashboard.generated_at);
  return Number.isFinite(parsed) ? parsed : 0;
}

/**
 * The series to draw for one timeframe, and an honest account of where it
 * came from.
 *
 * Precedence is the schema's series first, always. The fallback only ever fills
 * a gap; it never overrides a real Alpaca portfolio-history series, so this
 * whole path evaporates the day the Scribe starts writing them.
 */
export function resolveSeries(
  dashboard: DashboardAggregate,
  timeframe: Timeframe,
  marks: readonly Point[],
): ResolvedSeries {
  const real = dashboard.equity?.series?.[timeframe] ?? [];
  if (real.length > 0) {
    return { timeframe, points: [...real], source: "portfolio_history", available: true, note: null };
  }

  // 1D needs intraday resolution. Two marks a day cannot produce it, and
  // drawing a two-point "day" would read as a real intraday curve.
  if (timeframe === "1D") {
    return {
      timeframe,
      points: [],
      source: "none",
      available: false,
      note: "No intraday series. 1D needs Alpaca portfolio-history, which the Scribe does not write yet.",
    };
  }

  const windowed = withinWindow(marks, timeframe, anchorMs(dashboard));
  if (windowed.length < 2) {
    return {
      timeframe,
      points: windowed,
      source: "none",
      available: false,
      note: `Fewer than two session marks in the last ${WINDOW_DAYS[timeframe]} days.`,
    };
  }
  return {
    timeframe,
    points: windowed,
    source: "session_marks",
    available: true,
    note: `Derived from ${windowed.length} session equity marks, not Alpaca portfolio-history.`,
  };
}

/** First timeframe with something to draw, so the panel never opens empty. */
export function firstDrawable(
  dashboard: DashboardAggregate,
  marks: readonly Point[],
): Timeframe {
  for (const timeframe of TIMEFRAMES) {
    if (resolveSeries(dashboard, timeframe, marks).available) return timeframe;
  }
  return "1M";
}

export interface SeriesStats {
  first: number | null;
  last: number | null;
  changePct: number | null;
  min: number;
  max: number;
}

export function seriesStats(points: readonly Point[]): SeriesStats {
  if (points.length === 0) return { first: null, last: null, changePct: null, min: 0, max: 0 };
  const values = points.map((point) => point.v);
  const first = values[0]!;
  const last = values[values.length - 1]!;
  return {
    first,
    last,
    changePct: first === 0 ? null : ((last - first) / first) * 100,
    min: Math.min(...values),
    max: Math.max(...values),
  };
}
