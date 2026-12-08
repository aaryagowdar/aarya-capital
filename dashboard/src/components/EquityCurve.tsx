import { useMemo } from "react";
import { caret, moveClass, pct, usd } from "../lib/format";
import {
  resolveSeries,
  seriesStats,
  TIMEFRAMES,
  type Point,
  type Timeframe,
} from "../lib/series";
import type { DashboardAggregate } from "../types/generated";
import type { AllocationState } from "../types/strategy";
import { DrawdownStrip } from "./DrawdownStrip";
import { Panel } from "./Panel";

const VIEW_W = 600;
const VIEW_H = 160;
const PAD_Y = 8;

/** Points to an SVG path in a fixed viewBox; the SVG itself scales to fit. */
function toPath(points: readonly Point[], min: number, max: number): string {
  if (points.length === 0) return "";
  const span = max - min || 1;
  const stepX = points.length > 1 ? VIEW_W / (points.length - 1) : 0;
  const y = (value: number) =>
    VIEW_H - PAD_Y - ((value - min) / span) * (VIEW_H - PAD_Y * 2);

  return points
    .map((point, index) => `${index === 0 ? "M" : "L"}${(index * stepX).toFixed(2)},${y(point.v).toFixed(2)}`)
    .join(" ");
}

interface ChartProps {
  points: readonly Point[];
  rising: boolean;
  /** Session marks are drawn as dots; a dense intraday series is not. */
  showMarks: boolean;
}

function Chart({ points, rising, showMarks }: ChartProps) {
  const { min, max } = seriesStats(points);
  const pad = (max - min || Math.abs(max) || 1) * 0.08;
  const lo = min - pad;
  const hi = max + pad;
  const path = toPath(points, lo, hi);
  const stroke = rising ? "var(--color-up)" : "var(--color-down)";
  const stepX = points.length > 1 ? VIEW_W / (points.length - 1) : 0;
  const span = hi - lo || 1;
  const y = (value: number) => VIEW_H - PAD_Y - ((value - lo) / span) * (VIEW_H - PAD_Y * 2);
  const gradientId = rising ? "equity-fill-up" : "equity-fill-down";

  return (
    <svg
      viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
      preserveAspectRatio="none"
      className="h-40 w-full"
      role="img"
      aria-label={`Equity curve, ${points.length} points, ${rising ? "up" : "down"} over the window`}
    >
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={stroke} stopOpacity="0.22" />
          <stop offset="100%" stopColor={stroke} stopOpacity="0" />
        </linearGradient>
      </defs>
      {path ? (
        <>
          <path
            d={`${path} L${VIEW_W},${VIEW_H} L0,${VIEW_H} Z`}
            fill={`url(#${gradientId})`}
            stroke="none"
          />
          <path
            d={path}
            fill="none"
            stroke={stroke}
            strokeWidth="1.5"
            strokeLinejoin="round"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
          />
        </>
      ) : null}
      {showMarks
        ? points.map((point, index) => (
            <circle
              key={point.t}
              cx={index * stepX}
              cy={y(point.v)}
              r="2"
              fill={stroke}
              vectorEffect="non-scaling-stroke"
            />
          ))
        : null}
    </svg>
  );
}

interface EquityCurveProps {
  dashboard: DashboardAggregate;
  marks: readonly Point[];
  /**
   * The window, owned by `App` rather than by this panel.
   *
   * The SPY benchmark sits directly beside the curve and answers "against
   * what" for the same window. Two panels side by side showing 1M and 1W would
   * read as one comparison and be two, so the toggle drives both.
   */
  timeframe: Timeframe;
  onTimeframe: (timeframe: Timeframe) => void;
  /** Phase 12: the drawdown brake's state from allocation_state.json, if any. */
  brake?: AllocationState["brake"] | null;
}

/**
 * [3] Equity curve with 1D / 1W / 1M / 1Y toggles and a cash chip.
 *
 * `dashboard.equity.series` is the contract and is always preferred. It is
 * empty on every real session today, so `resolveSeries` falls back to two
 * equity marks per session recovered from the transcripts - and says so, in the
 * panel, every time it does. 1D is left visibly disabled rather than drawn from
 * two points, because a two-point "intraday" line is not a degraded curve, it
 * is a wrong one.
 */
export function EquityCurve({ dashboard, marks, timeframe, onTimeframe, brake }: EquityCurveProps) {
  const resolved = useMemo(
    () => resolveSeries(dashboard, timeframe, marks),
    [dashboard, timeframe, marks],
  );
  const stats = seriesStats(resolved.points);
  const rising = (stats.changePct ?? 0) >= 0;

  return (
    <Panel
      label="Equity"
      meta={
        <div className="flex items-center gap-1">
          {TIMEFRAMES.map((frame) => {
            const drawable = resolveSeries(dashboard, frame, marks);
            const active = frame === timeframe;
            return (
              <button
                key={frame}
                type="button"
                disabled={!drawable.available}
                title={drawable.note ?? undefined}
                onClick={() => onTimeframe(frame)}
                className={[
                  "rounded-xs px-1.5 py-0.5 font-mono text-[11px] transition-colors",
                  active
                    ? "bg-term-accent/15 text-term-accent"
                    : "text-term-muted hover:text-term-text",
                  drawable.available ? "cursor-pointer" : "cursor-not-allowed opacity-30",
                ].join(" ")}
              >
                {frame}
              </button>
            );
          })}
        </div>
      }
      bodyClassName="flex flex-col"
    >
      <div className="flex items-end justify-between gap-4 px-4 pt-4">
        <div>
          <div className="font-mono text-2xl leading-none tracking-tight text-term-text">
            {usd(dashboard.equity.portfolio_value)}
          </div>
          <div className={`mt-1.5 font-mono text-[12px] ${moveClass(stats.changePct)}`}>
            {stats.changePct === null ? (
              <span className="text-term-dim">no window change</span>
            ) : (
              <>
                {caret(stats.changePct)} {pct(stats.changePct)}{" "}
                <span className="text-term-dim">over {timeframe}</span>
              </>
            )}
          </div>
        </div>
        <span className="rounded-xs border border-term-border bg-term-raised px-2 py-1 font-mono text-[11px] text-term-muted">
          CASH {pct(dashboard.equity.cash_pct, { digits: 1, signed: false })}
        </span>
      </div>

      {resolved.points.length >= 2 ? (
        <div className="mt-3">
          <Chart points={resolved.points} rising={rising} showMarks={resolved.source === "session_marks"} />
          <DrawdownStrip points={resolved.points} brake={brake} />
        </div>
      ) : (
        <div className="flex h-40 items-center justify-center px-4">
          <p className="max-w-sm text-center font-mono text-[11px] leading-relaxed text-term-dim">
            {resolved.note ?? "No equity series for this window."}
          </p>
        </div>
      )}

      {resolved.source === "session_marks" ? (
        <p className="border-t border-term-border px-4 py-2 font-mono text-[10px] leading-relaxed text-term-dim">
          <span className="text-term-accent">DERIVED</span> · {resolved.note}
        </p>
      ) : null}
    </Panel>
  );
}
