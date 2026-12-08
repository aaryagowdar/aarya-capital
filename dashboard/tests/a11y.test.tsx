import { render, screen } from "@testing-library/react";
import axe, { type Result } from "axe-core";
import { describe, expect, it } from "vitest";
import { App } from "../src/App";
import { fixture, fullSession, stubFetch, transcript } from "./factories";

/**
 * The phase gate's accessibility smoke.
 *
 * axe-core runs in jsdom against the real rendered tree, so it checks the
 * things that are actually decidable without a layout engine: landmark and
 * heading structure, list semantics, accessible names on controls and images,
 * duplicate ids, and ARIA that does not mean what it looks like. It cannot
 * check colour contrast or focus order - jsdom computes no styles - so those
 * are not claimed here.
 *
 * Both fixtures are run. The degenerate one matters more than it looks: empty
 * states are where a panel silently becomes an unlabelled div, and it is the
 * shape the terminal is in during the firm's first weeks.
 */

/** Rules that need a layout engine. jsdom reports them as "incomplete" at best
 *  and as false positives at worst, so they are turned off rather than ignored
 *  in the assertion - a disabled rule is visible in this list; a filtered
 *  violation is not. */
const LAYOUT_RULES = {
  "color-contrast": { enabled: false },
  "scrollable-region-focusable": { enabled: false },
};

async function violations(): Promise<Result[]> {
  const results = await axe.run(document.body, {
    rules: LAYOUT_RULES,
    resultTypes: ["violations"],
  });
  return results.violations;
}

function describeViolations(found: Result[]): string {
  return found
    .map((violation) => {
      const where = violation.nodes.map((node) => node.html.slice(0, 120)).join("\n      ");
      return `${violation.id} (${violation.impact}): ${violation.help}\n      ${where}`;
    })
    .join("\n");
}

describe("accessibility", () => {
  it("has no axe violations on the golden fixture", async () => {
    stubFetch({
      dashboard: fixture("dashboard_golden"),
      sessions: ["2026-08-20-close", "2026-08-20-open", "2026-08-19-close"],
      transcripts: {
        "2026-08-20-close": fullSession("2026-08-20-close", 107283.51, { spyPrice: 714 }),
        "2026-08-20-open": fullSession("2026-08-20-open", 107681.14, { spyPrice: 710 }),
        "2026-08-19-close": fullSession("2026-08-19-close", 106402.9, { spyPrice: 700 }),
      },
    });
    render(<App />);
    await screen.findByRole("heading", { name: /aarya capital/i });

    const found = await violations();
    expect(describeViolations(found)).toBe("");
  }, 30_000);

  it("has no axe violations on the degenerate fixture", async () => {
    const dashboard = fixture("dashboard_degenerate");
    stubFetch({
      dashboard,
      sessions: [dashboard.session_id],
      transcripts: {
        [dashboard.session_id]: transcript({
          session_id: dashboard.session_id,
          date: "2026-08-13",
        }),
      },
    });
    render(<App />);
    await screen.findByRole("heading", { name: /aarya capital/i });

    const found = await violations();
    expect(describeViolations(found)).toBe("");
  }, 30_000);

  it("gives every panel an accessible name", async () => {
    // The Panel chrome relies on `aria-label` to promote its <section> to a
    // landmark; without a name a <section> has no role at all and every panel
    // disappears from the landmark list. axe does not flag that - an unnamed
    // section is legal - so it needs its own assertion.
    stubFetch({
      dashboard: fixture("dashboard_golden"),
      sessions: ["2026-08-20-close"],
      transcripts: { "2026-08-20-close": fullSession("2026-08-20-close", 107283.51) },
    });
    render(<App />);
    await screen.findByRole("heading", { name: /aarya capital/i });

    const named = screen.getAllByRole("region").map((region) => region.getAttribute("aria-label"));
    for (const label of [
      "Top Story", "Equity", "vs SPY", "The Floor",
      "Book", "Verdicts", "Blotter", "Performance", "Events", "Firm Chat",
    ]) {
      expect(named).toContain(label);
    }
    // Every section that made it into the landmark list has a real name.
    expect(named.filter((label) => !label || !label.trim())).toEqual([]);
  });
});
