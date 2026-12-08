/**
 * GENERATED FILE - do not edit by hand.
 *
 * Regenerate with `npm run gen:types` (which `dev`, `build` and `test` all
 * run first). Source of truth: schemas/dashboard.json, schemas/transcript.json, schemas/theses.json.
 */

// ---- schemas/dashboard.json --------------------------------------

export type Series = {
  t: string;
  v: number;
}[];

/**
 * The single file the terminal reads. Written by the Scribe each session. The dashboard's TypeScript types are GENERATED from this schema - that is what makes contract drift a build error instead of a blank panel three weeks later. Every array here may legitimately be empty; the degenerate-fixture test exists to prove the UI survives that.
 */
export interface DashboardAggregate {
  generated_at: string;
  session_id: string;
  top_story: {
    headline: string;
    subline: string;
  };
  /**
   * series is regenerated each session from Alpaca's portfolio-history API, one entry per timeframe. A rolling two-points-per-day append could never power the 1D or 1Y toggles.
   */
  equity: {
    portfolio_value: number;
    cash_pct: number;
    series: {
      "1D": Series;
      "1W": Series;
      "1M": Series;
      "1Y": Series;
    };
  };
  holdings: Position[];
  indices: Quote[];
  recent_trades: Trade[];
  /**
   * Powers THE FLOOR. One entry per agent, including the pure-Python ones.
   */
  agents: {
    name: string;
    /**
     * Null for pure-Python agents - render as a $0 badge.
     */
    model: string | null;
    /**
     * Null until the Grader has enough sessions to say anything.
     */
    grade: string | null;
    last_utterance: string;
    badges: string[];
  }[];
  /**
   * Rendered as stamps. Reuses the exact JSON Compliance and Risk emitted - never re-derived in the frontend.
   */
  verdicts: {
    compliance: {
      ticker: string;
      approved: boolean;
      rule_cited: number | null;
      detail: string;
    }[];
    risk: {
      ticker: string;
      action: "approve" | "downsize" | "veto";
      reason: string;
    }[];
  };
  performance: {
    win_rate: number | null;
    profit_factor: number | null;
    max_drawdown_pct: number | null;
    realized_pl_usd: number;
    api_cost_month_usd: number;
  };
  lessons: {
    date: string;
    summary: string;
  }[];
  /**
   * Empty is normal - yfinance is rate-limited on Actions runners. Render an empty strip, not an error.
   */
  events: {
    date: string;
    name: string;
    impact: "high" | "medium" | "low";
  }[];
}
export interface Position {
  ticker: string;
  qty: number;
  avg_entry_price: number;
  price: number;
  day_pct: number;
  unrealized_pl_pct: number;
  weight_pct: number;
}
export interface Quote {
  ticker: string;
  price: number;
  day_pct: number;
}
export interface Trade {
  date: string;
  session: "open" | "close";
  ticker: string;
  action: "BUY" | "SELL";
  qty: number;
  intended_price: number;
  /**
   * Null when the fill poll timed out after 10 attempts. Not an error - render as a dash.
   */
  fill_price: number | null;
  slippage_pct: number | null;
  conviction?: number | null;
  thesis?: string | null;
  realized_pl_pct?: number | null;
}

// ---- schemas/transcript.json -------------------------------------

/**
 * One file per session under data/transcripts/. Written by the Scribe; rendered as the dashboard's Firm Chat. Internal file - full JSON Schema available.
 */
export interface SessionTranscript {
  /**
   * e.g. 2026-08-17-open
   */
  session_id: string;
  date: string;
  session: "open" | "close";
  /**
   * review_only means the run landed after the bell: Trader skipped, everything else ran.
   */
  mode: "live" | "dry_run" | "review_only";
  /**
   * aborted_cio_failure and aborted_risk_failure are the two fail-closed paths; aborted_error is an unexpected exception, kept distinct so a crash in Compliance is never read as the CIO failing to decide. Scribe records an aborted session rather than dropping it.
   */
  status: "completed" | "aborted_cio_failure" | "aborted_risk_failure" | "aborted_error";
  messages: {
    seq: number;
    agent:
      | "analyst"
      | "researcher"
      | "cio"
      | "challenger"
      | "risk"
      | "compliance"
      | "trader"
      | "grader"
      | "scribe"
      | "regime"
      | "ticker_analyst";
    role:
      | "briefing"
      | "proposal"
      | "rebuttal"
      | "verdict"
      | "orders"
      | "ruling"
      | "fill"
      | "report_card"
      | "note"
      | "warning";
    timestamp: string;
    /**
     * Human-readable prose for the Firm Chat.
     */
    body: string;
    /**
     * The raw JSON the agent emitted, if any. Expandable in the dashboard.
     */
    payload?: {
      [k: string]: unknown;
    };
    /**
     * Model ID, or null for the pure-Python agents.
     */
    model?: string | null;
  }[];
  cost: {
    total_usd: number;
    per_call: {
      agent: string;
      model: string;
      input_tokens: number;
      output_tokens: number;
      cache_creation_input_tokens: number;
      /**
       * Zero on the first call of each model tier is expected. Zero on the SECOND call of a tier means the cache is silently broken - see DECISIONS C1.
       */
      cache_read_input_tokens: number;
      usd: number;
    }[];
  };
  equity_snapshot: {
    portfolio_value: number;
    cash: number;
    cash_pct: number;
  };
}

// ---- schemas/theses.json -----------------------------------------

/**
 * Internal data file, validated by tools/validate_contracts.py - NOT sent to the API, so full JSON Schema is available here. Lifecycle: created on buy, checked against invalidation at every close session, archived on sell. Phase 6.
 */
export interface OpenAndArchivedTheses {
  open: OpenThesis[];
  archived: ArchivedThesis[];
  last_updated: string;
}
export interface OpenThesis {
  ticker: string;
  opened_date: string;
  entry_price: number;
  thesis: string;
  invalidation: string;
  conviction: number;
  /**
   * What the Challenger said at entry. Null if the Challenger failed open that session.
   */
  challenger_concern: number | null;
  /**
   * Date the invalidation condition first fired, or null. A non-null value here must be surfaced loudly to the CIO at the next close session.
   */
  invalidation_triggered: string | null;
  /**
   * Phase 12. Absent on older records, which count as tactical.
   */
  sleeve?: "core" | "dividend" | "safe" | "tactical" | "speculative";
  /**
   * Phase 12. Absent on older records, which count as weeks.
   */
  horizon?: "weeks" | "months" | "years";
  /**
   * Phase 12: when this thesis must be re-argued.
   */
  review_by?: string;
  retag_history?: {
    date: string;
    from: "core" | "dividend" | "safe" | "tactical" | "speculative";
    to: "core" | "dividend" | "safe" | "tactical" | "speculative";
    horizon: "weeks" | "months" | "years";
    reason: string;
  }[];
}
export interface ArchivedThesis {
  ticker: string;
  opened_date: string;
  closed_date: string;
  entry_price: number;
  exit_price: number;
  realized_pl_pct: number;
  thesis: string;
  invalidation: string;
  conviction: number;
  challenger_concern: number | null;
  /**
   * The Grader's input. held_past_invalidation is the one that should sting - it means the charter was not followed.
   */
  outcome: "thesis_played_out" | "invalidation_hit" | "held_past_invalidation" | "closed_for_other_reasons";
  /**
   * Phase 12. Absent on older records, which count as tactical.
   */
  sleeve?: "core" | "dividend" | "safe" | "tactical" | "speculative";
  /**
   * Phase 12. Absent on older records, which count as weeks.
   */
  horizon?: "weeks" | "months" | "years";
}
