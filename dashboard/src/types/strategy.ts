/**
 * Phase 11 files the terminal reads but that are not API contracts, so they
 * have no schema under schemas/ and no generated type: data/strategy/
 * playbook.json (bot/playbook.py) and data/scorecard.json (bot/scorecard.py).
 * Every field is optional on purpose - both files are young, and a missing
 * field is a normal state, never a crash.
 */
export interface Playbook {
  version?: number;
  written_at?: string;
  author?: string;
  thesis?: string;
  focus?: string[];
  avoid?: string[];
  entry_rules?: string[];
  exit_rules?: string[];
  watch_themes?: string[];
  sizing_guidance?: string;
  researcher_guidance?: string;
  expected_effect?: string;
  changes?: { change: string; reason: string }[];
  radar_weights?: Record<string, number>;
  /** The Reviewer's own account of the week (bot/playbook.py `review`). */
  review?: { assessment?: string; what_worked?: string[]; what_failed?: string[]; rules_attestation?: string };
  /** Set when an owner veto brought back an older playbook. */
  restored_from?: number;
}

export interface FirmWindow {
  since?: string;
  return_pct?: number | null;
  spy_return_pct?: number | null;
  excess_pct?: number | null;
  closed_theses?: number;
  win_rate?: number | null;
}

export interface AgentScore {
  graded?: number;
  pending?: number;
  hit_rate?: number | null;
  base_rate?: number | null;
  avg_excess_pct?: number | null;
  trading_days?: number;
}

export interface Scorecard {
  as_of?: string;
  firm?: { week?: FirmWindow; era?: FirmWindow };
  agents?: Record<string, AgentScore>;
  /** The same stats over each agent's last 20 graded calls (demotion test). */
  agents_trailing20?: Record<string, AgentScore>;
}

/** data/weekly/<date>.json - what one Saturday review did (bot/weekly.py). */
export interface WeeklyReport {
  date: string;
  scorecard?: { firm?: { week?: FirmWindow; era?: FirmWindow } };
  allocation?: { before?: Record<string, number>; after?: Record<string, number>; notes?: string[] };
  playbook?: { status?: "accepted" | "rejected" | "no_review" | "skipped"; version?: number | null; served_by?: string; problems?: string[] };
  switch?: { armed?: boolean; reasons?: string[] };
  promotions?: Record<string, unknown>;
}

/** data/strategy/history/<date>.json - each playbook the Reviewer wrote, kept or not. */
export interface PlaybookHistoryEntry {
  date: string;
  accepted?: boolean;
  author?: string;
  problems?: string[];
  playbook?: Playbook & { allocation?: Record<string, SleeveTarget> };
}

/**
 * Phase 12 - the long-term memory under data/strategy/ (bot/allocation.py,
 * bot/journal.py, bot/beliefs.py, bot/wishlist.py). Optional everywhere: each
 * file appears only after its first writer has run.
 */
export interface SleeveTarget {
  target_pct?: number;
  min_pct?: number;
  max_pct?: number;
  why?: string;
}

export interface AllocationState {
  as_of?: string;
  version?: number | string | null;
  targets?: Record<string, SleeveTarget>;
  actual?: { sleeves?: Record<string, { pct?: number; tickers?: string[] }>; idle_cash_pct?: number; cash_pct?: number };
  brake?: { on?: boolean; drawdown_pct?: number; peak?: number };
}

export interface JournalEntry {
  id: string;
  opened?: string;
  change?: string;
  hypothesis?: string;
  metric?: string;
  check_by?: string;
  status?: "open" | "worked" | "failed" | "inconclusive";
  verdict_reason?: string;
  closed?: string;
}
export interface Journal {
  entries?: JournalEntry[];
}

export interface Belief {
  id: string;
  belief?: string;
  confidence?: "low" | "medium" | "high";
  since?: string;
}
export interface BeliefStore {
  live?: Belief[];
  retired?: Belief[];
}

export interface WishRequest {
  id: string;
  kind?: string;
  title?: string;
  status?: "proposed" | "accepted" | "declined" | "built";
}
export interface Wishlist {
  requests?: WishRequest[];
}
