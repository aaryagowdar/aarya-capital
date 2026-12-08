import { describe, expect, it } from "vitest";
import type { TerminalData } from "../src/hooks/useTerminalData";
import type { Trade } from "../src/types/generated";
import { defaultEra, filterEra, LAPTOP_ERA_START, winRate } from "../src/lib/era";
import { fixture, transcript } from "./factories";

function data(): TerminalData {
  const dashboard = fixture("dashboard_golden");
  const base = dashboard.recent_trades[0] as Trade;
  dashboard.recent_trades = [
    { ...base, date: "2026-08-20", realized_pl_pct: 12 },
    { ...base, date: "2026-12-01", realized_pl_pct: -5 },
    { ...base, date: "2026-12-02", realized_pl_pct: null },
  ];
  const old = transcript({ session_id: "2026-08-20-open", date: "2026-08-20" });
  const fresh = transcript({ session_id: "2026-12-02-open", date: "2026-12-02" });
  return {
    dashboard,
    sessions: ["2026-12-02-open", "2026-08-20-open"],
    transcripts: [fresh, old],
    byId: { "2026-12-02-open": fresh, "2026-08-20-open": old },
    theses: null,
  };
}

describe("eras", () => {
  it("the laptop era drops everything before the cutover and recomputes the win rate", () => {
    const laptop = filterEra(data(), "laptop");
    expect(laptop.sessions).toEqual(["2026-12-02-open"]);
    expect(Object.keys(laptop.byId)).toEqual(["2026-12-02-open"]);
    expect(laptop.dashboard.recent_trades.every((t) => t.date >= LAPTOP_ERA_START)).toBe(true);
    expect(laptop.dashboard.performance.win_rate).toBe(0); // one realized exit, a loss
  });

  it("all time is the untouched input", () => {
    const input = data();
    expect(filterEra(input, "all")).toBe(input);
  });

  it("keeps the newest session when nothing is in the era yet", () => {
    const input = data();
    input.sessions = ["2026-08-20-open"];
    input.transcripts = [input.byId["2026-08-20-open"]!];
    expect(filterEra(input, "laptop").sessions).toEqual(["2026-08-20-open"]);
  });

  it("opens on the laptop era only once it has a session", () => {
    expect(defaultEra(data())).toBe("laptop");
    expect(defaultEra({ ...data(), sessions: ["2026-08-20-open"] })).toBe("all");
  });

  it("win rate is null with no realized exits, never zero", () => {
    expect(winRate([])).toBeNull();
  });
});
