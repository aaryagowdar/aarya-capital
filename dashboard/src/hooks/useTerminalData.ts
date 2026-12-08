import { useEffect, useState } from "react";
import {
  loadDashboard,
  loadAllocation,
  loadBeliefs,
  loadJournal,
  loadPlaybook,
  loadWishlist,
  loadPlaybookHistory,
  loadScorecard,
  loadWeeklyReports,
  loadSessionIndex,
  loadTheses,
  loadTranscript,
} from "../data/load";
import type {
  AllocationState, BeliefStore, Journal, Playbook, PlaybookHistoryEntry, Scorecard, WeeklyReport, Wishlist,
} from "../types/strategy";
import type {
  DashboardAggregate,
  OpenAndArchivedTheses,
  SessionTranscript,
} from "../types/generated";

export interface TerminalData {
  dashboard: DashboardAggregate;
  /** Session ids, newest first. Drives the Firm Chat picker. */
  sessions: string[];
  /** Every session on disk, in `sessions` order. Missing files are dropped. */
  transcripts: SessionTranscript[];
  byId: Record<string, SessionTranscript>;
  /** `data/theses.json`, or null when the file is not on disk. */
  theses: OpenAndArchivedTheses | null;
  /** Phase 11: the Weekly Reviewer's playbook and the scorecard, or null. */
  playbook?: Playbook | null;
  scorecard?: Scorecard | null;
  /** Phase 12: data/strategy/ long-term memory, each null until written. */
  allocation?: AllocationState | null;
  journal?: Journal | null;
  beliefs?: BeliefStore | null;
  wishlist?: Wishlist | null;
  /** The learning timeline: Saturday reports and playbook history, oldest first. */
  weeklyReports?: WeeklyReport[];
  history?: PlaybookHistoryEntry[];
}

export type TerminalState =
  | { status: "loading" }
  | { status: "error"; error: string }
  | { status: "ready"; data: TerminalData };

/**
 * Loads everything the terminal reads, once.
 *
 * All of it is fetched up front rather than per panel because a local read is
 * effectively free (DECISIONS D2) and three of the five regions need the
 * transcripts for reasons other than the chat: the equity fallback, the carried
 * -forward Top Story, and the tape headlines. One load keeps those consistent
 * with each other - a panel showing a story from a session another panel has
 * not loaded yet is the kind of incoherence that is very hard to spot.
 *
 * There is deliberately no refresh interval. The data changes twice a weekday,
 * written by a cron on another machine; a reload is the correct gesture.
 */
export function useTerminalData(): TerminalState {
  const [state, setState] = useState<TerminalState>({ status: "loading" });

  useEffect(() => {
    let cancelled = false;

    (async () => {
      try {
        const dashboard = await loadDashboard();
        const sessions = await loadSessionIndex(dashboard.session_id);
        const [theses, loaded, playbook, scorecard, allocation, journal, beliefs, wishlist, weeklyReports, history] = await Promise.all([
          loadTheses(),
          Promise.all(sessions.map((id) => loadTranscript(id))),
          loadPlaybook(),
          loadScorecard(),
          loadAllocation(),
          loadJournal(),
          loadBeliefs(),
          loadWishlist(),
          loadWeeklyReports(),
          loadPlaybookHistory(),
        ]);

        if (cancelled) return;

        const byId: Record<string, SessionTranscript> = {};
        const transcripts: SessionTranscript[] = [];
        sessions.forEach((id, index) => {
          const transcript = loaded[index];
          if (!transcript) return;
          byId[id] = transcript;
          transcripts.push(transcript);
        });

        setState({
          status: "ready",
          data: { dashboard, sessions, transcripts, byId, theses, playbook, scorecard, allocation, journal, beliefs, wishlist, weeklyReports, history },
        });
      } catch (error) {
        if (cancelled) return;
        setState({
          status: "error",
          error: error instanceof Error ? error.message : String(error),
        });
      }
    })();

    return () => {
      cancelled = true;
    };
  }, []);

  return state;
}
