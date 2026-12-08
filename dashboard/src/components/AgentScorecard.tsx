import { PROMOTION, type AgentRow } from "../lib/agentScores";
import { Empty, Panel } from "./Panel";

/**
 * Agent scorecard: every gradable call, graded at +5 trading days relative
 * to SPY (bot/scorecard.py). A hit rate only means something next to the
 * base rate - the best constant guess - so the two are always shown together.
 */
function rate(v: number | null): string {
  return v === null ? "—" : `${Math.round(v * 100)}%`;
}

function Check({ ok, children }: { ok: boolean; children: React.ReactNode }) {
  return (
    <span className={ok ? "text-up" : "text-term-dim"}>
      {ok ? "✓" : "·"} {children}
    </span>
  );
}

function Progress({ row }: { row: AgentRow }) {
  if (row.gate) {
    return (
      <span className="space-x-2">
        <Check ok={row.gate.graded}>
          {row.graded}/{PROMOTION.minGraded} graded
        </Check>
        <Check ok={row.gate.days}>
          {row.days}/{PROMOTION.minDays} days
        </Check>
        <Check ok={row.gate.hit}>hit ≥{Math.round(PROMOTION.hitRate * 100)}%</Check>
        <Check ok={row.gate.edge}>edge ≥+{Math.round(PROMOTION.edge * 100)}pt</Check>
      </span>
    );
  }
  if (row.mode === "live") {
    const t = row.trailingHitRate;
    const risk = t !== null && t < PROMOTION.demoteHitRate;
    return (
      <span className={risk ? "text-down" : "text-term-muted"}>
        last 20: {rate(t)} (demoted below {Math.round(PROMOTION.demoteHitRate * 100)}%)
      </span>
    );
  }
  if (row.mode === "off") return <span className="text-term-dim">switched off</span>;
  return <span className="text-term-dim">always runs · scored for the record</span>;
}

export function AgentScorecard({ rows, asOf }: { rows: AgentRow[]; asOf?: string }) {
  const graded = rows.reduce((n, r) => n + r.graded, 0);
  const pending = rows.reduce((n, r) => n + r.pending, 0);
  return (
    <Panel
      label="Agent scorecard · Graded calls"
      meta={rows.length ? `${graded} graded · ${pending} pending${asOf ? ` · ${asOf.slice(0, 10)}` : ""}` : "no scorecard yet"}
      bodyClassName="p-3 space-y-2"
    >
      {rows.length ? (
        <>
          <table className="w-full font-mono text-[11px]">
            <thead>
              <tr className="border-b border-term-border text-left text-term-dim">
                <th className="py-1 pr-2 font-normal">agent</th>
                <th className="pr-2 font-normal">mode</th>
                <th className="pr-2 text-right font-normal">graded</th>
                <th className="pr-2 text-right font-normal">hit</th>
                <th className="pr-2 text-right font-normal">base</th>
                <th className="pr-2 text-right font-normal">edge</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.key} className="border-b border-term-border/40">
                  <td className="py-0.5 pr-2 text-term-text">{r.label}</td>
                  <td className={`pr-2 ${r.mode === "live" ? "text-up" : r.mode === "shadow" ? "text-term-accent" : "text-term-muted"}`}>
                    {r.mode}
                  </td>
                  <td className="pr-2 text-right">
                    {r.graded}
                    {r.pending ? <span className="text-term-dim"> +{r.pending}</span> : null}
                  </td>
                  <td className="pr-2 text-right">{rate(r.hitRate)}</td>
                  <td className="pr-2 text-right text-term-muted">{rate(r.baseRate)}</td>
                  <td className={`pr-2 text-right ${r.edgePts === null ? "text-term-dim" : r.edgePts > 0 ? "text-up" : "text-down"}`}>
                    {r.edgePts === null ? "—" : `${r.edgePts > 0 ? "+" : ""}${r.edgePts.toFixed(1)}pt`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <ul className="space-y-0.5 font-mono text-[10px]">
            {rows.map((r) => (
              <li key={r.key}>
                <span className="text-term-muted">{r.label}:</span> <Progress row={r} />
              </li>
            ))}
          </ul>
          {graded === 0 ? (
            <p className="font-mono text-[10px] text-term-dim">
              No call has matured yet. Each one is graded five trading days after it was made, so the first grades land a
              week after the first calls.
            </p>
          ) : null}
        </>
      ) : (
        <Empty reason="No scorecard yet. The Saturday weekly job writes data/scorecard.json." />
      )}
    </Panel>
  );
}
