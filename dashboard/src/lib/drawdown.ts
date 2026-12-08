import type { Point } from "./series";

/**
 * The drawdown brake's thresholds, mirrored from bot/allocation.py
 * (BRAKE_ENGAGE_PCT / BRAKE_RELEASE_PCT, DECISIONS C13). Display only: the
 * brake itself is Compliance rule 8, in Python.
 */
export const BRAKE_ENGAGE_PCT = 15;
export const BRAKE_RELEASE_PCT = 10;

/**
 * Percent below the running peak at each point (0 at a new high, negative
 * below it). `priorPeak`, when positive, seeds the running peak - the bot's
 * laptop-era peak, so a window that opens mid-drawdown doesn't read as 0.
 */
export function drawdownSeries(points: readonly Point[], priorPeak?: number | null): Point[] {
  let peak = priorPeak && priorPeak > 0 ? priorPeak : 0;
  return points.map((point) => {
    peak = Math.max(peak, point.v);
    const v = peak > 0 ? Math.round((point.v / peak - 1) * 10000) / 100 : 0;
    return { t: point.t, v: v === 0 ? 0 : v };
  });
}
