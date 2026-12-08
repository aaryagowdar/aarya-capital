import type { AllocationState } from "../types/strategy";
import { BRAKE_ENGAGE_PCT, drawdownSeries } from "../lib/drawdown";
import type { Point } from "../lib/series";

const VIEW_W = 600;
const VIEW_H = 40;

/**
 * How far the book sits below its peak, with the -15% drawdown brake drawn in
 * (Phase 12, Compliance rule 8). The chip prefers the bot's own figure from
 * allocation_state.json - the number the brake actually acts on - and falls
 * back to the window's drawdown when that file isn't there yet.
 */
export function DrawdownStrip({
  points,
  brake,
}: {
  points: readonly Point[];
  brake?: AllocationState["brake"] | null;
}) {
  const series = drawdownSeries(points, brake?.peak ?? null);
  const windowDd = series.at(-1)?.v ?? 0;
  const dd = typeof brake?.drawdown_pct === "number" ? brake.drawdown_pct : windowDd;
  const floor = Math.min(-(BRAKE_ENGAGE_PCT + 2), ...series.map((p) => p.v));
  const y = (v: number) => (v / floor) * (VIEW_H - 2) + 1;
  const stepX = series.length > 1 ? VIEW_W / (series.length - 1) : 0;
  const path = series.map((p, i) => `${i === 0 ? "M" : "L"}${(i * stepX).toFixed(2)},${y(p.v).toFixed(2)}`).join(" ");
  const brakeY = y(-BRAKE_ENGAGE_PCT);

  return (
    <div className="px-4 pb-2">
      <div className="mb-1 flex items-center justify-between font-mono text-[10px]">
        <span className={brake?.on ? "text-down" : "text-term-muted"}>
          {brake?.on ? "BRAKE ON · " : ""}DD {dd.toFixed(1)}%
        </span>
        <span className="text-term-dim">brake at -{BRAKE_ENGAGE_PCT}%</span>
      </div>
      <svg
        viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
        preserveAspectRatio="none"
        className="h-10 w-full"
        role="img"
        aria-label={`Drawdown from peak, now ${dd.toFixed(1)}%, brake engages at -${BRAKE_ENGAGE_PCT}%`}
      >
        <line x1="0" x2={VIEW_W} y1={brakeY} y2={brakeY} stroke="var(--color-down)" strokeDasharray="4 4"
          strokeWidth="1" vectorEffect="non-scaling-stroke" opacity="0.7" />
        {path ? (
          <>
            <path d={`${path} L${VIEW_W},1 L0,1 Z`} fill="var(--color-down)" opacity="0.15" stroke="none" />
            <path d={path} fill="none" stroke="var(--color-down)" strokeWidth="1.25" vectorEffect="non-scaling-stroke" />
          </>
        ) : null}
      </svg>
    </div>
  );
}
