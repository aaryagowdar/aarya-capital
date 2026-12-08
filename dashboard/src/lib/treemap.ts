/**
 * Squarified treemap layout.
 *
 * Weights are the only thing sized here - colour comes from the day move and is
 * the caller's business. The algorithm is the standard Bruls/Huizing/van Wijk
 * squarify: fill the container's short side with a row, extending the row while
 * that improves the worst aspect ratio in it, then recurse into what is left.
 *
 * Written rather than pulled in as a dependency because the whole thing is
 * forty lines and the terminal has exactly one treemap. A layout library would
 * be a bigger surface than the feature.
 */

export interface TreemapItem {
  key: string;
  /** Any positive magnitude. Zero and negative values are dropped, not clamped. */
  value: number;
}

export interface TreemapRect {
  key: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface Sized extends TreemapItem {
  area: number;
}

/**
 * The worst (largest) aspect ratio in a row, given the side it is laid along.
 *
 * Squarify's whole decision rule is "does adding this item make the worst
 * rectangle in the row rounder or squarer" - so both the flattest and the
 * thinnest candidate matter, which is why max and min are both considered.
 */
function worstRatio(areas: readonly number[], rowArea: number, side: number): number {
  if (rowArea <= 0 || side <= 0 || areas.length === 0) return Infinity;
  const max = Math.max(...areas);
  const min = Math.min(...areas);
  if (min <= 0) return Infinity;
  const sideSq = side * side;
  const rowSq = rowArea * rowArea;
  return Math.max((sideSq * max) / rowSq, rowSq / (sideSq * min));
}

function place(items: readonly Sized[], box: Box, out: TreemapRect[]): void {
  if (items.length === 0 || box.w <= 0 || box.h <= 0) return;
  if (items.length === 1) {
    out.push({ key: items[0]!.key, x: box.x, y: box.y, w: box.w, h: box.h });
    return;
  }

  const side = Math.min(box.w, box.h);
  const row: Sized[] = [];
  let rowArea = 0;
  let best = Infinity;
  let index = 0;

  while (index < items.length) {
    const candidate = items[index]!;
    const nextArea = rowArea + candidate.area;
    const areas = [...row.map((item) => item.area), candidate.area];
    const ratio = worstRatio(areas, nextArea, side);
    if (row.length > 0 && ratio > best) break;
    row.push(candidate);
    rowArea = nextArea;
    best = ratio;
    index += 1;
  }

  const rest = items.slice(index);

  // The row always runs along the container's SHORT side; that is what keeps
  // the tiles square-ish. A tall box gets a horizontal strip off the top, a
  // wide box gets a vertical strip off the left.
  if (box.w < box.h) {
    const rowH = rowArea / box.w;
    let cursor = box.x;
    for (const item of row) {
      const w = item.area / rowH;
      out.push({ key: item.key, x: cursor, y: box.y, w, h: rowH });
      cursor += w;
    }
    place(rest, { x: box.x, y: box.y + rowH, w: box.w, h: box.h - rowH }, out);
  } else {
    const rowW = rowArea / box.h;
    let cursor = box.y;
    for (const item of row) {
      const h = item.area / rowW;
      out.push({ key: item.key, x: box.x, y: cursor, w: rowW, h });
      cursor += h;
    }
    place(rest, { x: box.x + rowW, y: box.y, w: box.w - rowW, h: box.h }, out);
  }
}

/**
 * Lays `items` out inside `width` x `height`, largest first.
 *
 * A single item is the whole container - which is the degenerate case the phase
 * spec names, and it is correct: one holding at 100% of the book really is one
 * rectangle. Anything non-positive is dropped, so a book with no weights at all
 * returns an empty layout rather than a division by zero.
 */
export function squarify(
  items: readonly TreemapItem[],
  width: number,
  height: number,
): TreemapRect[] {
  if (width <= 0 || height <= 0) return [];

  const positive = items.filter(
    (item) => typeof item.value === "number" && Number.isFinite(item.value) && item.value > 0,
  );
  if (positive.length === 0) return [];

  const total = positive.reduce((sum, item) => sum + item.value, 0);
  const scale = (width * height) / total;

  const sorted = [...positive].sort((a, b) =>
    b.value - a.value || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0),
  );
  const sized: Sized[] = sorted.map((item) => ({ ...item, area: item.value * scale }));

  const out: TreemapRect[] = [];
  place(sized, { x: 0, y: 0, w: width, h: height }, out);
  return out;
}
