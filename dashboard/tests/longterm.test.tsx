import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { LongTerm } from "../src/components/LongTerm";
import type { AllocationState, BeliefStore, Journal, Wishlist } from "../src/types/strategy";

const SLEEVES = ["core", "dividend", "safe", "tactical", "speculative"] as const;

function state(brakeOn = false): AllocationState {
  const t = { core: 40, dividend: 20, safe: 15, tactical: 15, speculative: 10 };
  const a = { core: 40.1, dividend: 5, safe: 3, tactical: 25, speculative: 0 };
  return {
    as_of: "2026-12-04",
    version: "seed",
    targets: Object.fromEntries(SLEEVES.map((s) => [s, { target_pct: t[s], min_pct: t[s] - 10, max_pct: t[s] + 10, why: "w" }])),
    actual: {
      sleeves: Object.fromEntries(SLEEVES.map((s) => [s, { pct: a[s], tickers: s === "core" ? ["SPY", "MSFT"] : [] }])),
      idle_cash_pct: 24,
      cash_pct: 27,
    },
    brake: { on: brakeOn, drawdown_pct: brakeOn ? -16.2 : -0.9, peak: 103500 },
  };
}

const journal: Journal = {
  entries: [
    { id: "H1", change: "Starting split", hypothesis: "keeps pace with SPY", metric: "book_excess_vs_spy", check_by: "2027-01-01", status: "open" },
    { id: "H0", change: "Old idea", hypothesis: "x", metric: "judgment", check_by: "2026-11-01", status: "failed", verdict_reason: "lagged" },
  ],
};
const beliefs: BeliefStore = { live: [{ id: "B1", belief: "Idle cash costs us.", confidence: "high", since: "2026-12-05" }], retired: [] };
const wishlist: Wishlist = { requests: [{ id: "R1", kind: "data_feed", title: "Dividend calendar", status: "proposed" }] };

describe("LongTerm panel", () => {
  it("renders sleeves with drift", () => {
    render(<LongTerm allocation={state()} journal={journal} beliefs={beliefs} wishlist={wishlist} />);
    const panel = screen.getByRole("region", { name: /long-term/i });
    expect(within(panel).getByText("core")).toBeTruthy();
    expect(within(panel).getByText("SPY MSFT")).toBeTruthy();
    expect(within(panel).getByText("+10.0")).toBeTruthy(); // tactical over by 10
    expect(within(panel).getByText(/idle cash 24.0%/i)).toBeTruthy();
    expect(within(panel).getByText(/H1/)).toBeTruthy();
    expect(within(panel).getByText(/lagged/)).toBeTruthy();
    expect(within(panel).getByText(/Idle cash costs us/)).toBeTruthy();
    expect(within(panel).getByText(/Dividend calendar/)).toBeTruthy();
  });

  it("shows brake on", () => {
    render(<LongTerm allocation={state(true)} journal={null} beliefs={null} wishlist={null} />);
    expect(screen.getByText(/BRAKE ON -16.2%/)).toBeTruthy();
  });

  it("renders empty states when all files are null", () => {
    render(<LongTerm allocation={null} journal={null} beliefs={null} wishlist={null} />);
    expect(screen.getByText(/No session has recorded the sleeves yet/)).toBeTruthy();
    expect(screen.getByText(/No beliefs yet/)).toBeTruthy();
  });
});
