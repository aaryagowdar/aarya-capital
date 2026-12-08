/**
 * Pixel-art agent avatars, generated rather than drawn.
 *
 * PLAN.md section 5 asks for pixel avatars "AaryaMetrics style". Nine hand-drawn
 * sprites would be nine binary assets to keep in step with a roster the schema
 * says can grow, so each one is derived from the agent's name instead: a 5x5
 * grid, mirrored down the middle so it reads as a face, filled in the seat's own
 * chat colour. The same name always produces the same face, and a tenth seat
 * gets one for free.
 *
 * The grid is `currentColor` on the <svg>, not a per-rect fill, because the
 * agent hues arrive as Tailwind classes (see lib/agents.ts, which spells them
 * out for the same scanner reason) and a class cannot reach an SVG fill.
 */

const SIZE = 5;
/** Columns 0 and 1 are generated; 3 and 4 mirror them; 2 is the centre line. */
const HALF = Math.ceil(SIZE / 2);

/** FNV-1a. Small, stable, and no dependency - the values only need to be
 *  well-spread and identical across runs, not cryptographic. */
function hash(name: string): number {
  let value = 0x811c9dc5;
  for (let i = 0; i < name.length; i += 1) {
    value ^= name.charCodeAt(i);
    value = Math.imul(value, 0x01000193) >>> 0;
  }
  return value;
}

/** A mirrored 5x5 bitmap. Row 0 is the top of the head. */
export function avatarGrid(name: string): boolean[][] {
  const seed = hash(name);
  const grid: boolean[][] = [];

  for (let row = 0; row < SIZE; row += 1) {
    const cells: boolean[] = new Array(SIZE).fill(false);
    for (let col = 0; col < HALF; col += 1) {
      const bit = (seed >>> ((row * HALF + col) % 30)) & 1;
      // The centre row is always filled at least at the centre, so no name can
      // hash to a blank or near-blank avatar - which would read as a broken
      // image rather than as a face.
      const on = bit === 1 || (row === 2 && col === HALF - 1);
      cells[col] = on;
      cells[SIZE - 1 - col] = on;
    }
    grid.push(cells);
  }
  return grid;
}

interface PixelAvatarProps {
  name: string;
  /** A Tailwind text-colour class; the pixels inherit it via currentColor. */
  className?: string;
}

export function PixelAvatar({ name, className = "" }: PixelAvatarProps) {
  const grid = avatarGrid(name);

  return (
    <svg
      viewBox={`0 0 ${SIZE} ${SIZE}`}
      className={`h-8 w-8 shrink-0 ${className}`}
      shapeRendering="crispEdges"
      // Decorative: the seat's name is rendered as text immediately beside it,
      // so announcing the avatar as well would read the same seat twice.
      aria-hidden="true"
      focusable="false"
    >
      <rect width={SIZE} height={SIZE} fill="currentColor" opacity="0.12" />
      {grid.flatMap((cells, row) =>
        cells.map((on, col) =>
          on ? <rect key={`${row}-${col}`} x={col} y={row} width="1" height="1" fill="currentColor" /> : null,
        ),
      )}
    </svg>
  );
}
