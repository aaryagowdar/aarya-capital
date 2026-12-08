import { pct, moveClass } from "../lib/format";
import { SLEEVES, tallyJournal, type TimelineWeek } from "../lib/learning";
import type { Journal } from "../types/strategy";
import { Empty, Panel } from "./Panel";

/**
 * "Is it learning?" - each Saturday review as one row: the sleeve split it
 * left in force (and what moved), the week against SPY, and the journal's
 * running verdicts. The decisions and their reasons sit under each row.
 */
const STATUS_TEXT: Record<TimelineWeek["status"], string> = {
  accepted: "kept",
  rejected: "rejected",
  no_review: "no review",
  skipped: "skipped",
  unknown: "?",
};

function Delta({ v }: { v: number }) {
  if (!v) return null;
  return <span className={v > 0 ? "text-up" : "text-down"}> {v > 0 ? `+${v}` : v}</span>;
}

export function Learning({ weeks, journal }: { weeks: TimelineWeek[]; journal?: Journal | null }) {
  const total = tallyJournal(journal);
  const decided = total.worked + total.failed + total.inconclusive;
  const meta = weeks.length
    ? `${weeks.length} review${weeks.length === 1 ? "" : "s"} · ${total.worked} worked / ${total.failed} failed${
        total.open ? ` · ${total.open} open` : ""
      }`
    : "no reviews yet";

  return (
    <Panel label="Is it learning? · Week by week" meta={meta} bodyClassName="p-3 space-y-2">
      {weeks.length ? (
        <>
          <table className="w-full font-mono text-[11px]">
            <thead>
              <tr className="border-b border-term-border text-left text-term-dim">
                <th className="py-1 pr-2 font-normal">week</th>
                <th className="pr-2 font-normal">playbook</th>
                {SLEEVES.map((s) => (
                  <th key={s} className="pr-2 text-right font-normal" title={`${s} target %`}>
                    {s.slice(0, 4)}
                  </th>
                ))}
                <th className="pr-2 text-right font-normal">vs SPY</th>
                <th className="text-right font-normal">journal ✓/✗</th>
              </tr>
            </thead>
            <tbody>
              {weeks.map((w) => (
                <tr key={w.date} className="border-b border-term-border/40">
                  <td className="py-0.5 pr-2 text-term-text">{w.date}</td>
                  <td className={`pr-2 ${w.status === "accepted" ? "text-term-muted" : "text-down"}`}>
                    {w.version ? `v${w.version} ` : ""}
                    {STATUS_TEXT[w.status]}
                    {w.switchArmed ? <span className="text-term-accent"> · switch</span> : null}
                  </td>
                  {SLEEVES.map((s) => (
                    <td key={s} className="pr-2 text-right">
                      {w.targets[s] === null ? "—" : w.targets[s]!.toFixed(0)}
                      <Delta v={w.deltas[s]} />
                    </td>
                  ))}
                  <td className={`pr-2 text-right ${moveClass(w.excessPct)}`}>{pct(w.excessPct)}</td>
                  <td className="text-right">
                    <span className="text-up">{w.tally.worked}</span>/<span className="text-down">{w.tally.failed}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <ul className="space-y-1">
            {[...weeks].reverse().map((w, i) =>
              w.changes.length ? (
                <li key={w.date}>
                  <details open={i === 0}>
                    <summary className="cursor-pointer font-mono text-[11px] text-term-muted">
                      {w.date} · {w.changes.length} decision{w.changes.length === 1 ? "" : "s"}
                      {w.status === "accepted" ? "" : " (not adopted)"}
                    </summary>
                    <ul className="mt-1 space-y-1 pl-3 font-mono text-[11px]">
                      {w.changes.map((c, j) => (
                        <li key={j}>
                          <span className="text-term-text">{c.change}</span>
                          {c.reason ? <span className="text-term-dim"> — {c.reason}</span> : null}
                        </li>
                      ))}
                    </ul>
                  </details>
                </li>
              ) : null,
            )}
          </ul>

          <p className="font-mono text-[10px] text-term-dim">
            {decided
              ? `${decided} hypothes${decided === 1 ? "is" : "es"} decided so far.`
              : "No hypothesis has reached its check date yet, so nothing is graded."}{" "}
            Learning shows up as the split moving for a stated reason and the worked column outgrowing the failed one.
          </p>
        </>
      ) : (
        <Empty reason="No weekly review on record yet. The Weekly Reviewer runs on Saturdays and adds one row each week." />
      )}
    </Panel>
  );
}
