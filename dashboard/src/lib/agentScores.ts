import type { SessionTranscript } from "../types/generated";
import type { AgentScore, Scorecard } from "../types/strategy";

/**
 * The promotion gate, mirrored from bot/promotion.py (MIN_GRADED,
 * MIN_TRADING_DAYS, PROMOTE_HIT_RATE, PROMOTE_EDGE, DEMOTE_HIT_RATE).
 * Display only: the weekly job in Python is what promotes and demotes.
 */
export const PROMOTION = { minGraded: 20, minDays: 10, hitRate: 0.55, edge: 0.05, demoteHitRate: 0.5 } as const;

/** Agents with an off|shadow|live switch (bot/models.toml). The rest always run. */
export const MODED = ["ticker_analyst", "regime"] as const;

export const AGENT_LABELS: Record<string, string> = {
  challenger: "Challenger",
  risk_veto: "Risk vetoes",
  radar: "Radar",
  ticker_analyst: "Ticker analysts",
  regime: "Regime",
};

export type Mode = "off" | "shadow" | "live" | "always on" | "unknown";

export interface Gate {
  graded: boolean;
  days: boolean;
  hit: boolean;
  edge: boolean;
}

export interface AgentRow {
  key: string;
  label: string;
  mode: Mode;
  graded: number;
  pending: number;
  days: number;
  hitRate: number | null;
  baseRate: number | null;
  /** Hit rate minus base rate, in percentage points. */
  edgePts: number | null;
  trailingHitRate: number | null;
  /** Only for a shadow agent: which promotion conditions it already meets. */
  gate: Gate | null;
}

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

/**
 * Each moded agent's mode as the most recent session recorded it in its own
 * payload. `transcripts` is newest first, as the terminal loads them. The
 * mode is what actually ran, which is what matters here, not the config.
 */
export function latestModes(transcripts: readonly SessionTranscript[]): Record<string, Mode> {
  const out: Record<string, Mode> = {};
  for (const t of transcripts) {
    for (const m of t.messages ?? []) {
      const mode = m.payload?.mode;
      if ((MODED as readonly string[]).includes(m.agent) && !(m.agent in out) && typeof mode === "string") {
        if (mode === "off" || mode === "shadow" || mode === "live") out[m.agent] = mode;
      }
    }
  }
  return out;
}

export function agentRows(scorecard: Scorecard | null | undefined, modes: Record<string, Mode>): AgentRow[] {
  const agents = scorecard?.agents ?? {};
  const trailing = scorecard?.agents_trailing20 ?? {};
  const keys = [
    ...Object.keys(AGENT_LABELS).filter((k) => k in agents),
    ...Object.keys(agents).filter((k) => !(k in AGENT_LABELS)).sort(),
  ];
  return keys.map((key) => {
    const a: AgentScore = agents[key] ?? {};
    const hit = num(a.hit_rate);
    const base = num(a.base_rate);
    const moded = (MODED as readonly string[]).includes(key);
    // A moded agent that has never run reads as off, not unknown: no
    // payload means no session has carried its output.
    const mode: Mode = moded ? (modes[key] ?? "off") : "always on";
    const graded = num(a.graded) ?? 0;
    const days = num(a.trading_days) ?? 0;
    return {
      key,
      label: AGENT_LABELS[key] ?? key,
      mode,
      graded,
      pending: num(a.pending) ?? 0,
      days,
      hitRate: hit,
      baseRate: base,
      edgePts: hit !== null && base !== null ? Math.round((hit - base) * 1000) / 10 : null,
      trailingHitRate: num(trailing[key]?.hit_rate),
      gate:
        mode === "shadow"
          ? {
              graded: graded >= PROMOTION.minGraded,
              days: days >= PROMOTION.minDays,
              hit: hit !== null && hit >= PROMOTION.hitRate,
              edge: hit !== null && base !== null && hit >= base + PROMOTION.edge,
            }
          : null,
    };
  });
}
