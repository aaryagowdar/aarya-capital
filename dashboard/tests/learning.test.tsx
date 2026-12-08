import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { listDated } from "../scripts/serve-data";
import { AgentScorecard } from "../src/components/AgentScorecard";
import { Learning } from "../src/components/Learning";
import { agentRows, latestModes } from "../src/lib/agentScores";
import { buildTimeline, tallyJournal } from "../src/lib/learning";
import type { SessionTranscript } from "../src/types/generated";
import type { Journal, PlaybookHistoryEntry, Scorecard, WeeklyReport } from "../src/types/strategy";

const split = (core: number, tactical: number) => ({ core, dividend: 20, safe: 15, tactical, speculative: 10 });

const reports: WeeklyReport[] = [
  {
    date: "2026-12-12",
    playbook: { status: "accepted", version: 2, served_by: "claude-code:opus" },
    allocation: { before: split(40, 15), after: split(45, 10) },
    scorecard: { firm: { week: { excess_pct: 0.42, return_pct: 1.1, spy_return_pct: 0.68 } } },
  },
  {
    date: "2026-12-05",
    playbook: { status: "accepted", version: 1 },
    allocation: { before: split(40, 15), after: split(40, 15) },
    scorecard: { firm: { week: { excess_pct: -0.81 } } },
  },
  {
    date: "2026-12-19",
    playbook: { status: "rejected", version: null },
    allocation: { before: split(45, 10), after: split(45, 10) },
  },
];
const history: PlaybookHistoryEntry[] = [
  { date: "2026-12-05", accepted: true, playbook: { version: 1, changes: [{ change: "Fired-floor rule", reason: "CEG held below floor" }] } },
  { date: "2026-12-12", accepted: true, playbook: { version: 2, changes: [{ change: "Core to 45", reason: "SPY lag" }] } },
  {
    date: "2026-12-19",
    accepted: false,
    // A rejected playbook's own split never took effect and must not show.
    playbook: { changes: [{ change: "Speculative to 30", reason: "yolo" }], allocation: { core: { target_pct: 5 } } },
  },
];
const journal: Journal = {
  entries: [
    { id: "H1", opened: "2026-12-03", status: "worked", closed: "2026-12-10" },
    { id: "H2", opened: "2026-12-05", status: "failed", closed: "2026-12-17" },
    { id: "H3", opened: "2026-12-12", status: "open" },
    { id: "H4", opened: "2026-12-19", status: "open" },
  ],
};

describe("buildTimeline", () => {
  it("joins report and history by date, oldest first, with deltas", () => {
    const weeks = buildTimeline(reports, history, journal);
    expect(weeks.map((w) => w.date)).toEqual(["2026-12-05", "2026-12-12", "2026-12-19"]);
    const w2 = weeks[1]!;
    expect(w2.targets.core).toBe(45);
    expect(w2.deltas.core).toBe(5);
    expect(w2.deltas.tactical).toBe(-5);
    expect(w2.deltas.dividend).toBe(0);
    expect(w2.changes[0]!.reason).toBe("SPY lag");
    expect(w2.excessPct).toBe(0.42);
    expect(w2.author).toBe("claude-code:opus");
  });

  it("never shows a rejected playbook's split as a target", () => {
    const w3 = buildTimeline(reports, history, journal)[2]!;
    expect(w3.status).toBe("rejected");
    expect(w3.targets.core).toBe(45);
    expect(Object.values(w3.deltas).every((d) => d === 0)).toBe(true);
    const entryOnly = buildTimeline([], [history[2]!])[0]!;
    expect(entryOnly.targets.core).toBeNull();
  });

  it("tallies journal verdicts as they stood on each date", () => {
    const [w1, w2, w3] = buildTimeline(reports, history, journal);
    expect(w1!.tally).toEqual({ worked: 0, failed: 0, inconclusive: 0, open: 2 }); // H3, H4 not written yet
    expect(w2!.tally).toEqual({ worked: 1, failed: 0, inconclusive: 0, open: 2 });
    expect(w3!.tally).toEqual({ worked: 1, failed: 1, inconclusive: 0, open: 2 });
    expect(tallyJournal(journal)).toEqual({ worked: 1, failed: 1, inconclusive: 0, open: 2 });
  });
});

describe("listDated", () => {
  it("lists only dated weekly files, oldest first", () => {
    const root = mkdtempSync(join(tmpdir(), "aarya-dated-"));
    mkdirSync(join(root, "strategy", "history"), { recursive: true });
    for (const name of ["2026-12-12.json", "memory-before-v1.json", "2026-12-05.json", "notes.txt"]) {
      writeFileSync(join(root, "strategy", "history", name), "{}");
    }
    expect(listDated(root, "strategy/history")).toEqual(["2026-12-05", "2026-12-12"]);
    expect(listDated(root, "weekly")).toEqual([]);
  });
});

describe("Learning panel", () => {
  it("renders a row per week and the latest decisions open", () => {
    render(<Learning weeks={buildTimeline(reports, history, journal)} journal={journal} />);
    const panel = screen.getByRole("region", { name: /is it learning/i });
    expect(within(panel).getByText(/3 reviews · 1 worked \/ 1 failed · 2 open/)).toBeTruthy();
    expect(within(panel).getByText("v2 kept")).toBeTruthy();
    expect(within(panel).getByText("rejected")).toBeTruthy();
    expect(within(panel).getByText("+0.42%")).toBeTruthy();
    expect(within(panel).getByText(/\(not adopted\)/)).toBeTruthy();
    expect(within(panel).getByText("Fired-floor rule")).toBeTruthy();
  });

  it("has an empty state", () => {
    render(<Learning weeks={[]} journal={null} />);
    expect(screen.getByText(/No weekly review on record yet/)).toBeTruthy();
  });
});

// ---------------------------------------------------------------------------
const transcript = (id: string, messages: { agent: string; mode?: unknown }[]) =>
  ({
    session_id: id,
    messages: messages.map((m, i) => ({
      seq: i, agent: m.agent, role: "note", timestamp: "", body: "", payload: { mode: m.mode },
    })),
  }) as unknown as SessionTranscript;

const scorecard: Scorecard = {
  as_of: "2026-12-12",
  agents: {
    regime: { graded: 22, pending: 1, trading_days: 12, hit_rate: 0.6, base_rate: 0.5 },
    ticker_analyst: { graded: 25, pending: 0, trading_days: 14, hit_rate: 0.52, base_rate: 0.5 },
    challenger: { graded: 3, pending: 4, trading_days: 2, hit_rate: 0.33, base_rate: 0.5 },
    radar: { graded: 0, pending: 40, trading_days: 0, hit_rate: null, base_rate: null },
  },
  agents_trailing20: { ticker_analyst: { hit_rate: 0.45 } },
};

describe("agent scorecard", () => {
  it("reads each moded agent's mode from the newest session that recorded it", () => {
    const modes = latestModes([
      transcript("2026-12-11-close", [{ agent: "regime", mode: "shadow" }, { agent: "cio", mode: "live" }]),
      transcript("2026-12-11-open", [{ agent: "regime", mode: "live" }, { agent: "ticker_analyst", mode: "live" }]),
      transcript("2026-12-10-close", [{ agent: "ticker_analyst", mode: "bogus" }]),
    ]);
    expect(modes).toEqual({ regime: "shadow", ticker_analyst: "live" }); // no cio, no bogus
  });

  it("gates only shadow agents and marks the rest", () => {
    const rows = agentRows(scorecard, { regime: "shadow", ticker_analyst: "live" });
    expect(rows.map((r) => r.key)).toEqual(["challenger", "radar", "ticker_analyst", "regime"]);
    const byKey = Object.fromEntries(rows.map((r) => [r.key, r]));
    expect(byKey.regime!.gate).toEqual({ graded: true, days: true, hit: true, edge: true });
    expect(byKey.regime!.edgePts).toBe(10);
    expect(byKey.ticker_analyst!.gate).toBeNull();
    expect(byKey.challenger!.mode).toBe("always on");
    expect(agentRows(scorecard, {}).find((r) => r.key === "regime")!.mode).toBe("off");
  });

  it("renders progress, demotion risk and the not-yet-graded note", () => {
    render(<AgentScorecard rows={agentRows(scorecard, { regime: "shadow", ticker_analyst: "live" })} asOf="2026-12-12" />);
    const panel = screen.getByRole("region", { name: /agent scorecard/i });
    expect(within(panel).getByText(/50 graded · 45 pending · 2026-12-12/)).toBeTruthy();
    expect(within(panel).getByText(/22\/20 graded/)).toBeTruthy();
    expect(within(panel).getAllByText(/hit ≥55%/).length).toBe(1);
    expect(within(panel).getByText(/last 20: 45%/)).toBeTruthy();
    expect(within(panel).getByText("+10.0pt")).toBeTruthy();
    expect(within(panel).queryByText(/No call has matured yet/)).toBeNull();

    const fresh: Scorecard = { agents: { radar: { graded: 0, pending: 40 } } };
    render(<AgentScorecard rows={agentRows(fresh, {})} />);
    expect(screen.getByText(/No call has matured yet/)).toBeTruthy();
  });
});
