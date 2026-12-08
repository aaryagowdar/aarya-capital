import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { DrawdownStrip } from "../src/components/DrawdownStrip";
import { BRAKE_ENGAGE_PCT, drawdownSeries } from "../src/lib/drawdown";

const pts = (vs: number[]) => vs.map((v, i) => ({ t: `2026-12-0${i + 1}`, v }));

describe("drawdownSeries", () => {
  it("is the percent below the running peak", () => {
    const dd = drawdownSeries(pts([100, 110, 99, 120]));
    expect(dd.map((p) => p.v)).toEqual([0, 0, -10, 0]);
  });

  it("starts from a known earlier peak when given one", () => {
    expect(drawdownSeries(pts([90, 95]), 100).map((p) => p.v)).toEqual([-10, -5]);
  });

  it("ignores a non-positive peak and empty input", () => {
    expect(drawdownSeries([], 100)).toEqual([]);
    expect(drawdownSeries(pts([50]), 0).map((p) => p.v)).toEqual([0]);
  });

  it("matches the bot's brake threshold", () => {
    expect(BRAKE_ENGAGE_PCT).toBe(15);
  });
});

describe("DrawdownStrip", () => {
  it("draws the brake line and the official drawdown", () => {
    render(<DrawdownStrip points={pts([100, 95, 97])} brake={{ on: false, drawdown_pct: -0.9, peak: 103500 }} />);
    expect(screen.getByRole("img", { name: /drawdown/i })).toBeTruthy();
    expect(screen.getByText(/brake at -15%/i)).toBeTruthy();
    expect(screen.getByText(/DD -0.9%/)).toBeTruthy();
  });

  it("says the brake is on", () => {
    render(<DrawdownStrip points={pts([100, 84])} brake={{ on: true, drawdown_pct: -16.2, peak: 100 }} />);
    expect(screen.getByText(/BRAKE ON/)).toBeTruthy();
  });

  it("falls back to the window's own drawdown with no brake state", () => {
    render(<DrawdownStrip points={pts([100, 90])} brake={null} />);
    expect(screen.getByText(/DD -10.0%/)).toBeTruthy();
  });
});
