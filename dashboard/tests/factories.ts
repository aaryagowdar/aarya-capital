import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { vi } from "vitest";
import type {
  DashboardAggregate,
  OpenAndArchivedTheses,
  SessionTranscript,
} from "../src/types/generated";

const FIXTURES = resolve(import.meta.dirname, "..", "..", "tests", "fixtures");

/**
 * The two fixtures the phase gate names. They live in the repo's `tests/`
 * directory rather than under `dashboard/` because they are dashboard
 * *contracts*, validated against `schemas/dashboard.json` by
 * `tests/test_dashboard_fixtures.py` in the Python suite - the same file
 * checked from both sides.
 */
export function fixture(name: "dashboard_golden" | "dashboard_degenerate"): DashboardAggregate {
  return JSON.parse(readFileSync(resolve(FIXTURES, `${name}.json`), "utf-8")) as DashboardAggregate;
}

type Message = SessionTranscript["messages"][number];

export function message(overrides: Partial<Message> & Pick<Message, "agent" | "role">): Message {
  return {
    seq: 0,
    timestamp: "2026-08-20T13:35:12Z",
    body: "",
    ...overrides,
  } as Message;
}

export function transcript(overrides: Partial<SessionTranscript> = {}): SessionTranscript {
  return {
    session_id: "2026-08-20-open",
    date: "2026-08-20",
    session: "open",
    mode: "live",
    status: "completed",
    messages: [],
    cost: { total_usd: 0, per_call: [] },
    equity_snapshot: { portfolio_value: 100000, cash: 5000, cash_pct: 5 },
    ...overrides,
  } as SessionTranscript;
}

export interface SessionOptions {
  /** SPY's close in the Analyst's index table. Drives the benchmark series. */
  spyPrice?: number;
  /** The Grader's report card. Close sessions only - it does not sit at the open. */
  grades?: Record<string, string> | null;
}

/**
 * A full session: every seat speaks, in the order they speak live.
 *
 * The Analyst's payload carries the index table and the mover list because two
 * panels read them out of the transcript rather than out of the aggregate - the
 * SPY benchmark, which has no price history in the contract at all, and the big
 * movers chip. A factory that omitted them would leave both panels permanently
 * in their empty state across the whole suite, which is the shape of miss
 * LESSONS already records twice.
 */
export function fullSession(
  sessionId = "2026-08-20-open",
  portfolioValue = 107681.14,
  { spyPrice = 763.58, grades }: SessionOptions = {},
): SessionTranscript {
  const date = sessionId.slice(0, 10);
  const isClose = sessionId.endsWith("-close");
  // 13:35 UTC at the open, 19:05 at the close - the two times the crons
  // actually fire. Stamping both at 13:35 collapses a day's two marks onto one
  // x-position, and `sessionMarks` dedupes by timestamp, so the afternoon
  // session would silently vanish from every series drawn in these tests.
  const at = (minute: number) =>
    `${date}T${isClose ? "19" : "13"}:${String((isClose ? 5 : 35) + minute).padStart(2, "0")}:00Z`;

  return transcript({
    session_id: sessionId,
    date,
    session: sessionId.endsWith("-close") ? "close" : "open",
    equity_snapshot: { portfolio_value: portfolioValue, cash: 8200, cash_pct: 7.6 },
    cost: { total_usd: 0.1818, per_call: [] },
    messages: [
      message({
        seq: 0, agent: "analyst", role: "note", timestamp: at(0),
        body: "Tables built: 4 position(s), $107,681.14 portfolio value, 7.6% cash.",
        payload: {
          positions: 4,
          indices: [
            { ticker: "SPY", price: spyPrice, day_pct: -0.35 },
            { ticker: "QQQ", price: 712.81, day_pct: -0.46 },
            { ticker: "VIXY", price: 18.5, day_pct: 1.01 },
          ],
          movers: {
            gainers: [{ ticker: "XLE", day_pct: 1.51 }],
            losers: [
              { ticker: "GILD", day_pct: -1.84 },
              { ticker: "JPM", day_pct: -0.65 },
            ],
          },
        },
      }),
      message({
        seq: 1, agent: "researcher", role: "briefing", timestamp: at(1),
        body: "Oil Surges Past Four-Week High as Iran Ceasefire Collapses",
        model: "claude-haiku-4-5",
        payload: {
          top_story: {
            headline: "Oil Surges Past Four-Week High as Iran Ceasefire Collapses",
            subline: "Energy leads a narrow tape while semiconductors give back gains.",
          },
          candidates: [
            { ticker: "XLE", catalyst: "Crude backwardation steepens on supply risk.", source: "alpaca_news" },
            { ticker: "TSM", catalyst: "Foundry pricing power confirmed in the monthly print.", source: "google_rss" },
          ],
        },
      }),
      message({
        seq: 2, agent: "cio", role: "proposal", timestamp: at(2),
        body: "The book remains concentrated in four names; rotate toward energy.",
        model: "claude-sonnet-5", payload: { proposals: [] },
      }),
      message({
        seq: 3, agent: "challenger", role: "rebuttal", timestamp: at(3),
        body: "3 rebuttal(s) filed; the strongest objection is to XLE at concern level 4.",
        model: "claude-haiku-4-5", payload: { rebuttals: [] },
      }),
      message({
        seq: 4, agent: "risk", role: "verdict", timestamp: at(4),
        body: "Regime neutral: 2 approved, 1 downsized, 0 vetoed.",
        model: "claude-haiku-4-5", payload: { verdicts: [] },
      }),
      message({
        seq: 5, agent: "cio", role: "orders", timestamp: at(5),
        body: "Sizing shifts to reflect Risk's read of a neutral regime.",
        model: "claude-sonnet-5", payload: { orders: [] },
      }),
      message({
        seq: 6, agent: "compliance", role: "ruling", timestamp: at(6),
        body: "3 order(s) approved, 0 denied (4 max per session).",
        payload: { checks: [] },
      }),
      message({
        seq: 7, agent: "trader", role: "fill", timestamp: at(7),
        body: "3 order(s) placed, 3 filled within the poll window: SELL 16 JPM, BUY 83 XLE, BUY 9 TSM.",
        payload: { fills: [] },
      }),
      // The Grader runs at the close only - that is when outcomes exist.
      ...(isClose && grades !== null
        ? [
            message({
              seq: 8, agent: "grader", role: "report_card", timestamp: at(8),
              body: "Report cards: challenger A-, cio B+, researcher B, risk A.",
              model: "claude-haiku-4-5",
              payload: {
                report_cards: grades ?? { cio: "B+", challenger: "A-", risk: "A", researcher: "B" },
                lessons: [],
              },
            }),
          ]
        : []),
    ],
  });
}

export interface StubbedData {
  dashboard: DashboardAggregate;
  sessions?: string[];
  transcripts?: Record<string, SessionTranscript>;
  /** Omit the synthesized session index, as a plain `vite build` would. */
  withoutIndex?: boolean;
  /**
   * `data/theses.json`. Omitted means the file 404s, which is what every
   * session on record actually looks like - Phase 6 wrote the producer but the
   * live branch has not run it yet.
   */
  theses?: OpenAndArchivedTheses;
}

/**
 * Stubs `fetch` over the three paths the terminal reads.
 *
 * Deliberately a stub rather than a mock of `src/data/load.ts`: the loader's
 * own fallbacks - a missing index, a missing transcript - are behaviour worth
 * covering, and mocking the module would skip straight past all of it.
 */
export function stubFetch({
  dashboard,
  sessions,
  transcripts = {},
  withoutIndex,
  theses,
}: StubbedData) {
  const index = sessions ?? Object.keys(transcripts);

  const respond = (body: unknown) =>
    Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
  const missing = () => Promise.resolve(new Response("not found", { status: 404 }));

  return vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
    const url = String(input);
    if (url.endsWith("/data/dashboard.json")) return respond(dashboard);
    if (url.endsWith("/data/theses.json")) return theses ? respond(theses) : missing();
    if (url.endsWith("/data/transcripts/index.json")) {
      return withoutIndex ? missing() : respond(index);
    }
    const match = /\/data\/transcripts\/(.+)\.json$/.exec(url);
    if (match) {
      const found = transcripts[match[1]!];
      return found ? respond(found) : missing();
    }
    return missing();
  });
}

/** An open thesis, defaulted to the shape `schemas/theses.json` requires. */
export function thesis(
  overrides: Partial<OpenAndArchivedTheses["open"][number]> = {},
): OpenAndArchivedTheses["open"][number] {
  return {
    ticker: "GILD",
    opened_date: "2026-08-13",
    entry_price: 129.61,
    thesis: "HIV franchise re-rating on the oral PrEP launch.",
    invalidation: "A close below $120 or a label setback.",
    conviction: 8,
    challenger_concern: 3,
    invalidation_triggered: null,
    ...overrides,
  } as OpenAndArchivedTheses["open"][number];
}

export function theses(
  open: OpenAndArchivedTheses["open"] = [],
): OpenAndArchivedTheses {
  return { open, archived: [], last_updated: "2026-08-20T19:24:55Z" };
}
