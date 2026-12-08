import { moveClass, pct, shortDate, usd } from "../lib/format";
import { GRADE_MAX, GRADE_MIN, MEANINGFUL_SESSIONS, type ReportCard } from "../lib/grades";
import type { DashboardAggregate } from "../types/generated";
import { Empty, Panel } from "./Panel";

const SPARK_W = 120;
const SPARK_H = 28;

function Stat({
  label,
  value,
  className = "",
  note,
}: {
  label: string;
  value: string;
  className?: string;
  note?: string;
}) {
  return (
    <div role="listitem" className="flex min-w-0 flex-col gap-0.5 px-3 py-2">
      <span className="term-label truncate">{label}</span>
      <span className={`font-mono text-[15px] leading-tight ${className}`}>{value}</span>
      {note ? <span className="font-mono text-[10px] text-term-dim">{note}</span> : null}
    </div>
  );
}

/**
 * The report-card curve: mean GPA per graded session, oldest to newest.
 *
 * Drawn in the Grader's own hue for the same reason the grade chips are - a
 * falling grade is not a loss and must not be red. The y-axis is pinned to the
 * full 0-4.3 range rather than auto-scaled to the data: with three points
 * inside half a grade of each other, an auto-scaled sparkline turns a B+ to a
 * B into a cliff.
 */
function GradeSpark({ cards }: { cards: ReportCard[] }) {
  const points = cards
    .map((card, index) => ({ index, value: card.average }))
    .filter((point): point is { index: number; value: number } => point.value !== null);

  if (points.length < 2) return null;

  const stepX = SPARK_W / (points[points.length - 1]!.index || 1);
  const y = (value: number) =>
    SPARK_H - ((value - GRADE_MIN) / (GRADE_MAX - GRADE_MIN)) * SPARK_H;

  const path = points
    .map((point, i) => `${i === 0 ? "M" : "L"}${(point.index * stepX).toFixed(2)},${y(point.value).toFixed(2)}`)
    .join(" ");

  const latest = points[points.length - 1]!.value;

  return (
    <svg
      viewBox={`0 0 ${SPARK_W} ${SPARK_H}`}
      className="h-7 w-32 shrink-0"
      role="img"
      aria-label={`Report-card history, ${points.length} graded sessions, latest average ${latest.toFixed(2)} GPA`}
    >
      <path
        d={path}
        fill="none"
        stroke="var(--color-agent-grader)"
        strokeWidth="1.25"
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
      />
      {points.map((point) => (
        <circle
          key={point.index}
          cx={point.index * stepX}
          cy={y(point.value)}
          r="1.4"
          fill="var(--color-agent-grader)"
        />
      ))}
    </svg>
  );
}

interface PerformanceRowProps {
  performance: DashboardAggregate["performance"];
  lessons: DashboardAggregate["lessons"];
  cards: ReportCard[];
}

/**
 * [8] Performance row and the lessons ticker.
 *
 * Every figure here can be null and null renders as a dash, never as zero. That
 * is not defensiveness: `profit_factor` is null until the firm has both a
 * winning and a losing closed trade, and a profit factor of 0.00 would state
 * that every closed trade lost money - the opposite of what the null means.
 */
export function PerformanceRow({ performance, lessons, cards }: PerformanceRowProps) {
  const graded = cards.length;

  return (
    <Panel
      label="Performance"
      meta={
        <div className="flex items-center gap-2">
          <GradeSpark cards={cards} />
          <span className="text-term-dim">
            {graded === 0
              ? "no report cards"
              : graded < MEANINGFUL_SESSIONS
                ? `${graded}/${MEANINGFUL_SESSIONS} graded`
                : `${graded} graded`}
          </span>
        </div>
      }
      bodyClassName="flex flex-col"
    >
      <div
        role="list"
        aria-label="Performance statistics"
        className="grid grid-cols-2 divide-x divide-y divide-term-border sm:grid-cols-3 xl:grid-cols-5 xl:divide-y-0"
      >
        <Stat
          label="Win rate"
          value={pct(performance.win_rate, { signed: false })}
          className="text-term-text"
          note="closed trades"
        />
        <Stat
          label="Profit factor"
          value={performance.profit_factor === null ? "—" : performance.profit_factor.toFixed(2)}
          className="text-term-text"
          note="gross win / gross loss"
        />
        <Stat
          label="Max drawdown"
          value={pct(performance.max_drawdown_pct)}
          className={moveClass(performance.max_drawdown_pct)}
          note="peak to trough"
        />
        <Stat
          label="Realized P/L"
          value={usd(performance.realized_pl_usd)}
          className={moveClass(performance.realized_pl_usd)}
          note="closed positions"
        />
        <Stat
          label="API cost"
          value={usd(performance.api_cost_month_usd)}
          className="text-term-text"
          note="this month"
        />
      </div>

      <div className="border-t border-term-border">
        <h3 className="term-label px-3 pt-2 pb-1">Lessons</h3>
        {lessons.length === 0 ? (
          <Empty reason="The Grader has recorded no lessons. An honest empty list beats a manufactured lesson — schemas/grader.json says so explicitly." />
        ) : (
          <ul className="term-scroll max-h-40 divide-y divide-term-border/50 overflow-auto">
            {lessons.map((lesson, index) => (
              <li key={`${lesson.date}-${index}`} className="flex gap-3 px-3 py-1.5">
                <span className="shrink-0 font-mono text-[10px] text-term-dim">
                  {shortDate(lesson.date)}
                </span>
                <span className="text-[11px] leading-snug text-term-muted">{lesson.summary}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Panel>
  );
}
