import type { SessionTranscript } from "../types/generated";

export type AgentName = SessionTranscript["messages"][number]["agent"];
export type MessageRole = SessionTranscript["messages"][number]["role"];

export interface AgentStyle {
  /** How the seat is announced in the chat. */
  label: string;
  /** The seat, one line - shown under the name in the Firm Chat header. */
  desk: string;
  text: string;
  border: string;
  bg: string;
  dot: string;
}

/**
 * Per-agent colour, spelled out rather than composed.
 *
 * Tailwind scans source text for complete class names, so `text-agent-${name}`
 * would compile to nothing and every agent would render in the inherited grey -
 * a failure with no error attached to it. Every class here is written in full
 * for that reason; do not refactor these into template strings.
 */
export const AGENTS: Record<AgentName, AgentStyle> = {
  analyst: {
    label: "Analyst",
    desk: "Quant desk · Python",
    text: "text-agent-analyst",
    border: "border-agent-analyst",
    bg: "bg-agent-analyst",
    dot: "bg-agent-analyst",
  },
  researcher: {
    label: "Research",
    desk: "Morning briefing",
    text: "text-agent-researcher",
    border: "border-agent-researcher",
    bg: "bg-agent-researcher",
    dot: "bg-agent-researcher",
  },
  cio: {
    label: "The Boss",
    desk: "Chief Investment Officer",
    text: "text-agent-cio",
    border: "border-agent-cio",
    bg: "bg-agent-cio",
    dot: "bg-agent-cio",
  },
  challenger: {
    label: "Challenger",
    desk: "Devil's advocate · fresh context",
    text: "text-agent-challenger",
    border: "border-agent-challenger",
    bg: "bg-agent-challenger",
    dot: "bg-agent-challenger",
  },
  risk: {
    label: "Risk",
    desk: "Risk Manager",
    text: "text-agent-risk",
    border: "border-agent-risk",
    bg: "bg-agent-risk",
    dot: "bg-agent-risk",
  },
  compliance: {
    label: "Compliance",
    desk: "Rule engine · Python",
    text: "text-agent-compliance",
    border: "border-agent-compliance",
    bg: "bg-agent-compliance",
    dot: "bg-agent-compliance",
  },
  trader: {
    label: "Trader",
    desk: "Execution · Python",
    text: "text-agent-trader",
    border: "border-agent-trader",
    bg: "bg-agent-trader",
    dot: "bg-agent-trader",
  },
  grader: {
    label: "Grader",
    desk: "Report cards",
    text: "text-agent-grader",
    border: "border-agent-grader",
    bg: "bg-agent-grader",
    dot: "bg-agent-grader",
  },
  scribe: {
    label: "Scribe",
    desk: "Records · Python",
    text: "text-agent-scribe",
    border: "border-agent-scribe",
    bg: "bg-agent-scribe",
    dot: "bg-agent-scribe",
  },
  regime: {
    label: "Regime",
    desk: "Market regime · Python",
    text: "text-agent-regime",
    border: "border-agent-regime",
    bg: "bg-agent-regime",
    dot: "bg-agent-regime",
  },
  ticker_analyst: {
    label: "Ticker Desk",
    desk: "One brief per name · local model",
    text: "text-agent-ticker_analyst",
    border: "border-agent-ticker_analyst",
    bg: "bg-agent-ticker_analyst",
    dot: "bg-agent-ticker_analyst",
  },
};

const FALLBACK: AgentStyle = {
  label: "Unknown",
  desk: "",
  text: "text-term-muted",
  border: "border-term-border",
  bg: "bg-term-raised",
  dot: "bg-term-muted",
};

/**
 * The schema pins `agent` to a fixed set of values, but `dashboard.json`'s own `agents`
 * array is a free `string` and a future seat would arrive here before this map
 * did. An unknown name renders grey rather than crashing the chat.
 */
export function agentStyle(name: string): AgentStyle {
  return AGENTS[name as AgentName] ?? { ...FALLBACK, label: name || FALLBACK.label };
}

export const ROLE_LABELS: Record<MessageRole, string> = {
  briefing: "BRIEFING",
  proposal: "PROPOSAL",
  rebuttal: "REBUTTAL",
  verdict: "VERDICT",
  orders: "FINAL ORDERS",
  ruling: "RULING",
  fill: "FILLS",
  report_card: "REPORT CARD",
  note: "NOTE",
  warning: "WARNING",
};

export function roleLabel(role: string): string {
  return ROLE_LABELS[role as MessageRole] ?? role.replace(/_/g, " ").toUpperCase();
}
