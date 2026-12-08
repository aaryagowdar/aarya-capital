import { splitSessionId } from "./format";
import { newestFirst } from "./story";
import type {
  DashboardAggregate,
  OpenAndArchivedTheses,
  OpenThesis,
  Position,
  SessionTranscript,
  Trade,
} from "../types/generated";

/**
 * The stat chip strip [PLAN.md section 5, region 5].
 *
 * Every function here is a selection over data the firm already published -
 * none of them computes a new number. That matters because the chips sit right
 * next to the verdict stamps, which the spec says must be the agents' own
 * words; a strip of frontend-invented statistics beside them would blur which
 * numbers the firm actually stands behind.
 */

/** Trades stamped with the same date as the aggregate's own session. */
export function todaysTrades(dashboard: DashboardAggregate): Trade[] {
  const { date } = splitSessionId(dashboard.session_id);
  return dashboard.recent_trades.filter((trade) => trade.date === date);
}

export interface DayCount {
  buys: number;
  sells: number;
  date: string;
}

export function todaysActivity(dashboard: DashboardAggregate): DayCount {
  const trades = todaysTrades(dashboard);
  return {
    date: splitSessionId(dashboard.session_id).date,
    buys: trades.filter((trade) => trade.action === "BUY").length,
    sells: trades.filter((trade) => trade.action === "SELL").length,
  };
}

/**
 * Open positions ranked by unrealized P/L.
 *
 * Winners are strictly positive and losers strictly negative, rather than "the
 * top three either way". A book that is entirely green has no losers, and
 * labelling its three weakest gains as losses would be a false statement about
 * the book made purely to fill a chip.
 */
export function topWinners(holdings: readonly Position[], limit = 3): Position[] {
  return [...holdings]
    .filter((h) => h.unrealized_pl_pct > 0)
    .sort((a, b) => b.unrealized_pl_pct - a.unrealized_pl_pct)
    .slice(0, limit);
}

export function topLosers(holdings: readonly Position[], limit = 3): Position[] {
  return [...holdings]
    .filter((h) => h.unrealized_pl_pct < 0)
    .sort((a, b) => a.unrealized_pl_pct - b.unrealized_pl_pct)
    .slice(0, limit);
}

/** The conviction at or above which a thesis is "high conviction". */
export const HIGH_CONVICTION = 8;

/**
 * High-conviction open theses.
 *
 * `theses.json` is not part of `dashboard.json` and is loaded separately, so
 * `null` here means "the file is not on disk" - which is the state every
 * session is in until Phase 6's write path reaches the live branch. That is
 * different from an empty list ("the firm holds nothing it feels strongly
 * about") and the chip says so, rather than showing a confident zero.
 */
export function highConviction(
  theses: OpenAndArchivedTheses | null,
  threshold = HIGH_CONVICTION,
): OpenThesis[] | null {
  if (!theses || !Array.isArray(theses.open)) return null;
  return theses.open
    .filter((thesis) => typeof thesis.conviction === "number" && thesis.conviction >= threshold)
    .sort((a, b) => b.conviction - a.conviction);
}

export interface Mover {
  ticker: string;
  day_pct: number;
}

export interface Movers {
  gainers: Mover[];
  losers: Mover[];
  /** The session the Analyst wrote them in. Null when nothing on record has any. */
  sessionId: string | null;
}

function moverList(value: unknown): Mover[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((raw) => {
    if (!raw || typeof raw !== "object") return [];
    const item = raw as { ticker?: unknown; day_pct?: unknown };
    if (typeof item.ticker !== "string" || typeof item.day_pct !== "number") return [];
    return [{ ticker: item.ticker, day_pct: item.day_pct }];
  });
}

/**
 * The day's big movers, as the Analyst measured them.
 *
 * Recomputing this from `holdings` would be easy and would be wrong: the
 * Analyst's mover list spans names the book has since sold, which is exactly
 * what makes it interesting next to a holdings-only treemap.
 */
export function bigMovers(transcripts: readonly SessionTranscript[]): Movers {
  for (const transcript of newestFirst(transcripts)) {
    const message = transcript.messages?.find((m) => m.agent === "analyst");
    const payload = message?.payload;
    if (!payload || typeof payload !== "object") continue;

    const movers = (payload as { movers?: unknown }).movers;
    if (!movers || typeof movers !== "object") continue;

    const gainers = moverList((movers as { gainers?: unknown }).gainers);
    const losers = moverList((movers as { losers?: unknown }).losers);
    if (gainers.length > 0 || losers.length > 0) {
      return { gainers, losers, sessionId: transcript.session_id };
    }
  }
  return { gainers: [], losers: [], sessionId: null };
}

export interface DeskEvent {
  date: string;
  name: string;
  impact: "high" | "medium" | "low";
}

const IMPACTS = new Set(["high", "medium", "low"]);

/**
 * The events calendar [region 10], with the Researcher's own list as a backstop.
 *
 * `dashboard.events` is the contract and wins whenever it has anything. It is
 * empty on every session on record, and the Researcher's briefing carries an
 * `upcoming_events` list of the same shape, so the strip falls back to that and
 * names the session it came from. Both being empty is a legitimate state, not
 * an error - the schema says so.
 */
export function resolveEvents(
  dashboard: DashboardAggregate,
  transcripts: readonly SessionTranscript[],
): { events: DeskEvent[]; sessionId: string | null; fromContract: boolean } {
  const byDate = (a: DeskEvent, b: DeskEvent) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0);

  if (dashboard.events.length > 0) {
    return {
      events: [...dashboard.events].sort(byDate),
      sessionId: dashboard.session_id,
      fromContract: true,
    };
  }

  for (const transcript of newestFirst(transcripts)) {
    const message = transcript.messages?.find((m) => m.agent === "researcher");
    const payload = message?.payload;
    if (!payload || typeof payload !== "object") continue;

    const raw = (payload as { upcoming_events?: unknown }).upcoming_events;
    if (!Array.isArray(raw)) continue;

    const events = raw.flatMap((item): DeskEvent[] => {
      if (!item || typeof item !== "object") return [];
      const event = item as { date?: unknown; name?: unknown; impact?: unknown };
      if (typeof event.date !== "string" || typeof event.name !== "string") return [];
      const impact = typeof event.impact === "string" && IMPACTS.has(event.impact)
        ? (event.impact as DeskEvent["impact"])
        : "low";
      return [{ date: event.date, name: event.name, impact }];
    });

    if (events.length > 0) {
      return { events: events.sort(byDate), sessionId: transcript.session_id, fromContract: false };
    }
  }

  return { events: [], sessionId: null, fromContract: false };
}
