import type { TerminalData } from "../hooks/useTerminalData";
import type { Trade } from "../types/generated";

/**
 * Eras: which stretch of the firm's history the terminal is showing.
 *
 * The firm moved from GitHub Actions to the owner's laptop on 2026-11-30 and
 * placed its first real order since September that day (DECISIONS D6). Mixing
 * the v2/v3 track record into the laptop era's win rate and equity marks made
 * the new setup impossible to judge, so the terminal opens on the laptop era
 * and offers "all time" one click away.
 *
 * Filtering only - no number here is invented. The win rate is the same rule
 * the Scribe applies (`bot/main.py::_win_rate`: share of realized exits that
 * made money), run over the era's trades instead of all of them.
 */
export type Era = "laptop" | "all";

export const LAPTOP_ERA_START = "2026-11-30";

export const ERA_LABEL: Record<Era, string> = {
  laptop: `Laptop era (since ${LAPTOP_ERA_START})`,
  all: "All time",
};

/**
 * Opens on the laptop era once it has at least one session; before that (an
 * old snapshot, a fixture) "all time" is the only view with anything in it.
 */
export function defaultEra(data: TerminalData): Era {
  return data.sessions.some((id) => id.slice(0, 10) >= LAPTOP_ERA_START) ? "laptop" : "all";
}

export function eraStart(era: Era): string | null {
  return era === "laptop" ? LAPTOP_ERA_START : null;
}

function inEra(date: string | undefined | null, start: string | null): boolean {
  return start === null || (typeof date === "string" && date.slice(0, 10) >= start);
}

/** Share of realized exits that made money, in percent; null with no exits. */
export function winRate(trades: readonly Trade[]): number | null {
  const realized = trades
    .map((t) => t.realized_pl_pct)
    .filter((pl): pl is number => typeof pl === "number");
  if (realized.length === 0) return null;
  return Math.round((realized.filter((pl) => pl > 0).length / realized.length) * 10000) / 100;
}

/**
 * The terminal's data, narrowed to one era. "All time" returns the input
 * untouched (same object), so nothing re-renders for nothing. The newest
 * session is always kept even if it predates the era, so the chat and the
 * Top Story never go blank on a fresh install.
 */
export function filterEra(data: TerminalData, era: Era): TerminalData {
  const start = eraStart(era);
  if (start === null) return data;

  const sessions = data.sessions.filter((id) => inEra(id, start));
  const keep = sessions.length > 0 ? sessions : data.sessions.slice(0, 1);
  const kept = new Set(keep);
  const transcripts = data.transcripts.filter((t) => kept.has(t.session_id));
  const byId = Object.fromEntries(transcripts.map((t) => [t.session_id, t]));
  const trades = data.dashboard.recent_trades.filter((t) => inEra(t.date, start));

  return {
    ...data,
    sessions: keep,
    transcripts,
    byId,
    dashboard: {
      ...data.dashboard,
      recent_trades: trades,
      performance: { ...data.dashboard.performance, win_rate: winRate(trades) },
    },
  };
}
