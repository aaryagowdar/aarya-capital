import type {
  DashboardAggregate,
  OpenAndArchivedTheses,
  SessionTranscript,
} from "../types/generated";
import type {
  AllocationState, BeliefStore, Journal, Playbook, PlaybookHistoryEntry, Scorecard, WeeklyReport, Wishlist,
} from "../types/strategy";

/**
 * Reading `data/` from disk.
 *
 * Two sources, in order of preference:
 *
 * 1. `window.__AARYA_DATA__` - present only in the `npm run snapshot` artifact,
 *    which inlines the whole of `data/` into one HTML file.
 * 2. `./data/**` over fetch - the Vite dev/preview server maps that onto the
 *    repo's `data/` directory (see `scripts/serve-data.ts`).
 *
 * DECISIONS D2 removed the hosting layer entirely, so there is deliberately no
 * polling, no cache-busting query string and no staleness indicator: a local
 * read is instant and cannot be stale.
 */

export interface InlinedData {
  dashboard: DashboardAggregate;
  sessions: string[];
  transcripts: Record<string, SessionTranscript>;
  /** Absent in snapshots taken before `theses.json` existed on disk. */
  theses?: OpenAndArchivedTheses | null;
  /** Phase 11 - absent in older snapshots and before the first weekly review. */
  playbook?: Playbook | null;
  scorecard?: Scorecard | null;
  /** Phase 12 - each absent until its first writer has run. */
  allocation?: AllocationState | null;
  journal?: Journal | null;
  beliefs?: BeliefStore | null;
  wishlist?: Wishlist | null;
  /** The learning timeline - absent in snapshots taken before it existed. */
  weeklyReports?: WeeklyReport[];
  history?: PlaybookHistoryEntry[];
}

declare global {
  interface Window {
    __AARYA_DATA__?: InlinedData;
  }
}

export function inlined(): InlinedData | undefined {
  return typeof window === "undefined" ? undefined : window.__AARYA_DATA__;
}

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(path, { cache: "no-store" });
  if (!response.ok) throw new Error(`${path} -> HTTP ${response.status}`);
  return (await response.json()) as T;
}

export async function loadDashboard(): Promise<DashboardAggregate> {
  const snapshot = inlined();
  if (snapshot) return snapshot.dashboard;
  return getJson<DashboardAggregate>("./data/dashboard.json");
}

/**
 * Session ids for the Firm Chat picker, newest first.
 *
 * `index.json` is synthesized by the dev-server middleware, so it is absent
 * from a plain `vite build` opened off the filesystem. That is a degraded but
 * legitimate state, not an error: fall back to the one session the aggregate
 * names, which is always on disk.
 */
export async function loadSessionIndex(fallback: string): Promise<string[]> {
  const snapshot = inlined();
  if (snapshot) return snapshot.sessions;
  try {
    const ids = await getJson<string[]>("./data/transcripts/index.json");
    if (Array.isArray(ids) && ids.length > 0) return ids;
  } catch {
    // Falls through to the aggregate's own session below.
  }
  return fallback ? [fallback] : [];
}

/**
 * `data/theses.json`, or null when it is not on disk.
 *
 * This is the one file the terminal reads that is NOT part of the dashboard
 * aggregate. It is loaded separately because the high-conviction chip needs the
 * firm's open theses and the Scribe does not copy them into `dashboard.json`;
 * `bot/` is out of scope for this phase, so adding them there was not an option.
 *
 * Absent is a normal state, not a failure: Phase 6 wrote the file's producer
 * but the live branch has not run it yet, so every session on record predates
 * it. Null and empty are kept distinct all the way to the chip - "no theses
 * file" and "no high-conviction positions" are different facts.
 */
export async function loadTheses(): Promise<OpenAndArchivedTheses | null> {
  const snapshot = inlined();
  if (snapshot) return snapshot.theses ?? null;
  try {
    return await getJson<OpenAndArchivedTheses>("./data/theses.json");
  } catch {
    return null;
  }
}

/** `null` when the transcript is missing - the chat renders an empty state. */
export async function loadTranscript(sessionId: string): Promise<SessionTranscript | null> {
  const snapshot = inlined();
  if (snapshot) return snapshot.transcripts[sessionId] ?? null;
  try {
    return await getJson<SessionTranscript>(`./data/transcripts/${sessionId}.json`);
  } catch {
    return null;
  }
}


/**
 * Phase 11's two optional files: the Weekly Reviewer's playbook and the
 * scorecard. Absent is the normal state until the first Saturday review has
 * run, so a missing file is `null`, never an error.
 */
export async function loadPlaybook(): Promise<Playbook | null> {
  const snapshot = inlined();
  if (snapshot) return snapshot.playbook ?? null;
  try {
    return await getJson<Playbook>("./data/strategy/playbook.json");
  } catch {
    return null;
  }
}

export async function loadScorecard(): Promise<Scorecard | null> {
  const snapshot = inlined();
  if (snapshot) return snapshot.scorecard ?? null;
  try {
    return await getJson<Scorecard>("./data/scorecard.json");
  } catch {
    return null;
  }
}


/** Phase 12: one optional data/strategy/ file, null when absent. */
async function loadStrategyFile<T>(name: string, key: "allocation" | "journal" | "beliefs" | "wishlist"): Promise<T | null> {
  const snapshot = inlined();
  if (snapshot) return (snapshot[key] as T | undefined) ?? null;
  try {
    return await getJson<T>(`./data/strategy/${name}`);
  } catch {
    return null;
  }
}

export const loadAllocation = () => loadStrategyFile<AllocationState>("allocation_state.json", "allocation");
export const loadJournal = () => loadStrategyFile<Journal>("journal.json", "journal");
export const loadBeliefs = () => loadStrategyFile<BeliefStore>("beliefs.json", "beliefs");
export const loadWishlist = () => loadStrategyFile<Wishlist>("requests.json", "wishlist");


/**
 * Every dated file in `data/weekly/` or `data/strategy/history/`, oldest
 * first, each carrying its `date`. The dev server synthesizes the index; a
 * missing index or file is an empty timeline, never an error.
 */
async function loadDated<T>(sub: string, key: "weeklyReports" | "history"): Promise<T[]> {
  const snapshot = inlined();
  if (snapshot) return (snapshot[key] as T[] | undefined) ?? [];
  let dates: string[];
  try {
    dates = await getJson<string[]>(`./data/${sub}/index.json`);
    if (!Array.isArray(dates)) return [];
  } catch {
    return [];
  }
  const files = await Promise.all(
    dates.map(async (date) => {
      try {
        return { date, ...(await getJson<object>(`./data/${sub}/${date}.json`)) } as T;
      } catch {
        return null;
      }
    }),
  );
  return files.filter((f): f is Awaited<T> => f !== null) as T[];
}

export const loadWeeklyReports = () => loadDated<WeeklyReport>("weekly", "weeklyReports");
export const loadPlaybookHistory = () => loadDated<PlaybookHistoryEntry>("strategy/history", "history");
