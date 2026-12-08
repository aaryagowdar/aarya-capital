import { describe, expect, it } from "vitest";
import { squarify } from "../src/lib/treemap";

const W = 100;
const H = 60;

function overlaps(a: { x: number; y: number; w: number; h: number }, b: typeof a): boolean {
  const gap = 1e-6;
  return (
    a.x < b.x + b.w - gap &&
    b.x < a.x + a.w - gap &&
    a.y < b.y + b.h - gap &&
    b.y < a.y + a.h - gap
  );
}

describe("squarify", () => {
  const book = [
    { key: "GILD", value: 27.16 },
    { key: "MSFT", value: 25.59 },
    { key: "JPM", value: 21.37 },
    { key: "XLE", value: 18.0 },
    { key: "TSM", value: 3.49 },
  ];

  it("fills the container exactly", () => {
    const rects = squarify(book, W, H);
    const area = rects.reduce((sum, rect) => sum + rect.w * rect.h, 0);
    expect(area).toBeCloseTo(W * H, 4);
  });

  it("gives each tile an area proportional to its weight", () => {
    const rects = squarify(book, W, H);
    const total = book.reduce((sum, item) => sum + item.value, 0);
    for (const item of book) {
      const rect = rects.find((r) => r.key === item.key)!;
      expect(rect.w * rect.h).toBeCloseTo((item.value / total) * W * H, 4);
    }
  });

  it("keeps every tile inside the container and out of every other tile", () => {
    const rects = squarify(book, W, H);
    for (const rect of rects) {
      expect(rect.x).toBeGreaterThanOrEqual(-1e-9);
      expect(rect.y).toBeGreaterThanOrEqual(-1e-9);
      expect(rect.x + rect.w).toBeLessThanOrEqual(W + 1e-9);
      expect(rect.y + rect.h).toBeLessThanOrEqual(H + 1e-9);
    }
    for (let i = 0; i < rects.length; i += 1) {
      for (let j = i + 1; j < rects.length; j += 1) {
        expect(overlaps(rects[i]!, rects[j]!)).toBe(false);
      }
    }
  });

  it("keeps tiles roughly square rather than laying them out in strips", () => {
    // The point of squarifying. A naive slice-and-dice over these weights
    // produces a 100x16-ish sliver for TSM; the worst aspect ratio here should
    // stay well inside single digits.
    const rects = squarify(book, W, H);
    const worst = Math.max(...rects.map((r) => Math.max(r.w / r.h, r.h / r.w)));
    expect(worst).toBeLessThan(5);
  });

  it("gives a single holding the whole container - the degenerate book", () => {
    const rects = squarify([{ key: "GILD", value: 100 }], W, H);
    expect(rects).toEqual([{ key: "GILD", x: 0, y: 0, w: W, h: H }]);
  });

  it("returns nothing rather than dividing by zero when no weight is positive", () => {
    expect(squarify([], W, H)).toEqual([]);
    expect(squarify([{ key: "CASH", value: 0 }], W, H)).toEqual([]);
    expect(squarify([{ key: "BAD", value: Number.NaN }], W, H)).toEqual([]);
    expect(squarify([{ key: "GILD", value: 5 }], 0, H)).toEqual([]);
  });

  it("drops a non-positive weight instead of clamping it into a tile", () => {
    // A negative weight is not a small position; it is a value the book cannot
    // have. Clamping it to a sliver would draw a holding that does not exist.
    const rects = squarify(
      [
        { key: "GILD", value: 60 },
        { key: "SHORT", value: -20 },
        { key: "MSFT", value: 40 },
      ],
      W,
      H,
    );
    expect(rects.map((r) => r.key).sort()).toEqual(["GILD", "MSFT"]);
    expect(rects.reduce((sum, r) => sum + r.w * r.h, 0)).toBeCloseTo(W * H, 4);
  });

  it("is deterministic when two holdings carry the same weight", () => {
    const tie = [
      { key: "BBB", value: 25 },
      { key: "AAA", value: 25 },
      { key: "CCC", value: 50 },
    ];
    const first = squarify(tie, W, H);
    const second = squarify([...tie].reverse(), W, H);
    expect(first).toEqual(second);
    expect(first[0]!.key).toBe("CCC");
  });
});
