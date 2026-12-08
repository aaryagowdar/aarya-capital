import { describe, expect, it } from "vitest";
import {
  DASH,
  caret,
  clockET,
  dateOnly,
  direction,
  moveClass,
  pct,
  qty,
  shortDate,
  splitSessionId,
  usd,
  usdCompact,
  usdPrecise,
} from "../src/lib/format";

/**
 * Mutation-driven. Every case here was written because a deliberate break of
 * `format.ts` left the 46-test suite green - the module had no test file of its
 * own and was covered only incidentally, through whichever values the two
 * dashboard fixtures happen to carry. The four that survived are named in the
 * blocks below.
 */

const HOST_IS_ET = Intl.DateTimeFormat().resolvedOptions().timeZone === "America/New_York";

describe("a missing number is a dash, never a zero", () => {
  // SURVIVED: `pct` returning "0.00%" for null. `slippage_pct` is null whenever
  // the fill poll timed out and `realized_pl_pct` is null on every open
  // position - a 0.00% states a flat trade the firm never reported.
  const formatters: Array<[string, (v: number | null | undefined) => string]> = [
    ["usd", usd],
    ["usdCompact", usdCompact],
    ["usdPrecise", usdPrecise],
    ["qty", qty],
    ["pct", pct],
  ];

  for (const [name, format] of formatters) {
    it(`${name} renders null, undefined and NaN as the dash`, () => {
      expect(format(null)).toBe(DASH);
      expect(format(undefined)).toBe(DASH);
      expect(format(Number.NaN)).toBe(DASH);
      expect(format(Number.POSITIVE_INFINITY)).toBe(DASH);
    });

    it(`${name} still renders a real zero`, () => {
      // Zero is a fact. Only absence is a dash.
      expect(format(0)).not.toBe(DASH);
    });
  }
});

describe("money", () => {
  it("carries cents, and cost carries four places", () => {
    expect(usd(107283.51)).toBe("$107,283.51");
    expect(usdCompact(107283.51)).toBe("$107,284");
    // $0.18 hides the difference between a normal session and one that
    // retried a Sonnet call twice.
    expect(usdPrecise(0.1818)).toBe("$0.1818");
    expect(usdPrecise(0.18)).not.toBe(usdPrecise(0.1818));
  });
});

describe("pct", () => {
  it("signs a gain and never signs a loss twice", () => {
    expect(pct(0.37)).toBe("+0.37%");
    expect(pct(-0.37)).toBe("-0.37%");
    expect(pct(0)).toBe("0.00%");
  });

  it("drops the sign for weights and cash", () => {
    expect(pct(4.4, { digits: 1, signed: false })).toBe("4.4%");
  });
});

describe("direction", () => {
  // SURVIVED: `direction` returning 0 for a missing value. Flat and unknown are
  // different claims - flat gets a colour and a bar glyph, unknown gets neither.
  it("separates unknown from flat", () => {
    expect(direction(null)).toBeNull();
    expect(direction(undefined)).toBeNull();
    expect(direction(0)).toBe(0);
    expect(direction(1.2)).toBe(1);
    expect(direction(-1.2)).toBe(-1);
  });

  it("gives unknown its own class and no caret", () => {
    expect(moveClass(null)).toBe("text-term-dim");
    expect(moveClass(0)).toBe("text-flat");
    expect(moveClass(1)).toBe("text-up");
    expect(moveClass(-1)).toBe("text-down");

    expect(caret(null)).toBe("");
    expect(caret(0)).toBe("▬");
    expect(caret(1)).toBe("▲");
    expect(caret(-1)).toBe("▼");
  });
});

describe("session ids", () => {
  it("splits a well-formed id", () => {
    expect(splitSessionId("2026-08-20-close")).toEqual({ date: "2026-08-20", session: "close" });
  });

  it("hands back an unexpected shape whole rather than half-parsing it", () => {
    expect(splitSessionId("market_closed")).toEqual({ date: "market_closed", session: "" });
  });
});

describe("dates and clocks", () => {
  // SURVIVED: `shortDate` parsing the date in local time. On any host east of
  // UTC that renders midnight as the previous day, so every label in the
  // blotter and the session picker slips back one.
  it("labels a date by its own day, whatever the host zone is", () => {
    expect(shortDate("2026-08-20")).toBe("Thu 20 Aug");
    expect(shortDate("2026-08-20-close")).toBe("Thu 20 Aug");
    expect(shortDate("2026-01-01")).toBe("Thu 01 Jan");
  });

  it("hands back an unparseable date unchanged", () => {
    expect(shortDate("not-a-date")).toBe("not-a-date");
  });

  // SURVIVED: `clockET` dropping the New York zone. A 09:35 ET open session
  // then reads as an afternoon meeting for a European reader.
  it("shows the firm's own clock, not the reader's", () => {
    expect(clockET("2026-08-20T13:35:12Z")).toBe("09:35"); // EDT, UTC-4
    expect(clockET("2026-01-15T14:35:12Z")).toBe("09:35"); // EST, UTC-5
  });

  it.skipIf(HOST_IS_ET)("differs from the host's own rendering", () => {
    // The assertions above pin ET only because they hardcode it; this one
    // proves the zone is actually being applied. It cannot mean anything on a
    // host already in New York, hence the skip.
    const local = new Date("2026-08-20T13:35:12Z").toLocaleTimeString("en-GB", {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    });
    expect(clockET("2026-08-20T13:35:12Z")).not.toBe(local);
  });

  it("is a dash when the timestamp will not parse", () => {
    expect(clockET("")).toBe(DASH);
  });

  it("takes the UTC calendar day off a timestamp", () => {
    expect(dateOnly("2026-08-20T23:35:12Z")).toBe("2026-08-20");
    expect(dateOnly("bad")).toBe("bad");
  });
});
