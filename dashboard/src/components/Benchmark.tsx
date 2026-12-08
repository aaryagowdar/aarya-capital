import { useMemo } from "react";
import { BENCHMARK_TICKER, compareToBenchmark } from "../lib/benchmark";
import { caret, moveClass, pct } from "../lib/format";
import type { Point, Timeframe } from "../lib/series";
import type { DashboardAggregate } from "../types/generated";
import { Panel } from "./Panel";

const VIEW_W = 300;
const VIEW_H = 92;
const PAD_Y = 6;

function path(points: readonly Point[], min: number, max: number): string {
  if (points.length === 0) return "";
  const span = max - min || 1;
  const stepX = points.length > 1 ? VIEW_W / (points.length - 1) : 0;
  const y = (value: number) => VIEW_H - PAD_Y - ((value - min) / span) * (VIEW_H - PAD_Y * 2);
  return points
    .map((point, i) => `${i === 0 ? "M" : "L"}${(i * stepX).toFixed(2)},${y(point.v).toFixed(2)}`)
    .join(" ");
}

function Row({
  label,
  value,
  className = "",
}: {
  label: string;
  value: string;
  className?: string;
}) {
  return (
    <div className="flex items-baseline justify-between gap-3">
      <span className="font-mono text-[11px] text-term-muted">{label}</span>
      <span className={`font-mono text-[12px] ${className}`}>{value}</span>
    </div>
  );
}

interface BenchmarkProps {
  dashboard: DashboardAggregate;
  timeframe: Timeframe;
  marks: readonly Point[];
  benchmarkMarks: readonly Point[];
}

/**
 * [4] SPY benchmark, on the same timeframe as the equity curve beside it.
 *
 * Both lines are rebased to 100 at the window's first point, which is the only
 * way a $107k book and a $763 ETF share an axis. The book is drawn in amber
 * (the UI accent) and SPY in grey rather than in green and red: green and red
 * are reserved for gain and loss throughout the terminal, and a benchmark that
 * is *below* the book is not a loss.
 *
 * Alpha is stated in points of percent and only when both sides have a number.
 * "Beating the market" with one of the two figures missing is the kind of claim
 * this panel exists to make checkable.
 */
export function Benchmark({ dashboard, timeframe, marks, benchmarkMarks }: BenchmarkProps) {
  const comparison = useMemo(
    () => compareToBenchmark(dashboard, timeframe, marks, benchmarkMarks),
    [dashboard, timeframe, marks, benchmarkMarks],
  );

  const spot = dashboard.indices.find((quote) => quote.ticker === BENCHMARK_TICKER);

  const all = [...comparison.portfolio, ...comparison.benchmark].map((point) => point.v);
  const min = all.length > 0 ? Math.min(...all) : 0;
  const max = all.length > 0 ? Math.max(...all) : 0;
  const pad = (max - min || 1) * 0.1;

  return (
    <Panel
      label={`vs ${BENCHMARK_TICKER}`}
      meta={<span className="text-term-muted">{timeframe}</span>}
      bodyClassName="flex flex-col"
    >
      <div className="space-y-1 px-3 pt-3">
        <Row
          label="Book"
          value={
            comparison.portfolioPct === null
              ? "—"
              : `${caret(comparison.portfolioPct)} ${pct(comparison.portfolioPct)}`
          }
          className={comparison.portfolioPct === null ? "text-term-dim" : "text-term-accent"}
        />
        <Row
          label={BENCHMARK_TICKER}
          value={
            comparison.benchmarkPct === null
              ? "—"
              : `${caret(comparison.benchmarkPct)} ${pct(comparison.benchmarkPct)}`
          }
          className={comparison.benchmarkPct === null ? "text-term-dim" : "text-term-muted"}
        />
        <div className="mt-1 border-t border-term-border pt-1">
          <Row
            label="Alpha"
            value={comparison.alphaPct === null ? "—" : `${pct(comparison.alphaPct)} pts`}
            className={moveClass(comparison.alphaPct)}
          />
        </div>
      </div>

      {comparison.available ? (
        <div className="mt-2 px-1">
          <svg
            viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
            preserveAspectRatio="none"
            className="h-24 w-full"
            role="img"
            aria-label={`Book against ${BENCHMARK_TICKER} over ${timeframe}, both rebased to 100`}
          >
            <path
              d={path(comparison.benchmark, min - pad, max + pad)}
              fill="none"
              stroke="var(--color-term-muted)"
              strokeWidth="1.25"
              strokeDasharray="3 3"
              vectorEffect="non-scaling-stroke"
            />
            <path
              d={path(comparison.portfolio, min - pad, max + pad)}
              fill="none"
              stroke="var(--color-term-accent)"
              strokeWidth="1.5"
              strokeLinejoin="round"
              vectorEffect="non-scaling-stroke"
            />
          </svg>
        </div>
      ) : (
        <div className="flex flex-1 items-center justify-center px-4 py-6">
          <p className="max-w-xs text-center font-mono text-[11px] leading-relaxed text-term-dim">
            {comparison.note}
          </p>
        </div>
      )}

      <div className="mt-auto border-t border-term-border px-3 py-2 font-mono text-[10px] leading-relaxed text-term-dim">
        {spot ? (
          <span>
            {BENCHMARK_TICKER} {spot.price.toFixed(2)}{" "}
            <span className={moveClass(spot.day_pct)}>
              {caret(spot.day_pct)} {pct(spot.day_pct)}
            </span>{" "}
            today ·{" "}
          </span>
        ) : null}
        {comparison.available && comparison.derived ? (
          <>
            <span className="text-term-accent">DERIVED</span> · {comparison.note}
          </>
        ) : (
          <span>No {BENCHMARK_TICKER} history in the contract; quotes come from the transcripts.</span>
        )}
      </div>
    </Panel>
  );
}
