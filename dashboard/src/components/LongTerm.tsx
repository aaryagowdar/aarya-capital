import type { AllocationState, BeliefStore, Journal, Wishlist } from "../types/strategy";
import { Empty, Panel } from "./Panel";

/**
 * The firm's long-term strategy (Phase 12): sleeve targets vs the book, the
 * drawdown brake, the strategy journal, what it has learned, and what it is
 * asking the owner for. Every number here is a file's own number.
 */
const SLEEVES = ["core", "dividend", "safe", "tactical", "speculative"] as const;

function signed(v: number): string {
  return `${v > 0 ? "+" : ""}${v.toFixed(1)}`;
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h3 className="term-label mb-1">{title}</h3>
      {children}
    </div>
  );
}

export function LongTerm({
  allocation,
  journal,
  beliefs,
  wishlist,
}: {
  allocation?: AllocationState | null;
  journal?: Journal | null;
  beliefs?: BeliefStore | null;
  wishlist?: Wishlist | null;
}) {
  const brake = allocation?.brake;
  const meta = brake ? (
    <span className={brake.on ? "text-down" : "text-term-muted"}>
      {brake.on ? "BRAKE ON" : "BRAKE OFF"} {(brake.drawdown_pct ?? 0).toFixed(1)}%
    </span>
  ) : (
    "no allocation yet"
  );
  const entries = journal?.entries ?? [];
  const open = entries.filter((e) => e.status === "open");
  const closed = entries.filter((e) => e.status && e.status !== "open").slice(-5);
  const live = beliefs?.live ?? [];
  const asks = (wishlist?.requests ?? []).filter((r) => r.status === "proposed" || r.status === "accepted");

  return (
    <Panel label="Long-term · Sleeves and memory" meta={meta} bodyClassName="p-3 space-y-3">
      {allocation?.targets ? (
        <Section title={`Sleeves · ${allocation.version === "seed" ? "owner's starting split" : `playbook v${allocation.version}`}`}>
          <table className="w-full font-mono text-[11px]">
            <tbody>
              {SLEEVES.map((s) => {
                const t = allocation.targets?.[s] ?? {};
                const a = allocation.actual?.sleeves?.[s] ?? {};
                const target = t.target_pct ?? 0;
                const actual = a.pct ?? 0;
                const drift = actual - target;
                const out = actual < (t.min_pct ?? 0) || actual > (t.max_pct ?? 100);
                return (
                  <tr key={s} className="border-b border-term-border/40">
                    <td className="py-0.5 pr-2 text-term-text">{s}</td>
                    <td className="pr-2">
                      <div className="relative h-2 w-28 bg-term-border/40" aria-hidden>
                        <div className="absolute h-2 bg-term-accent/40" style={{ width: `${Math.min(target, 100)}%` }} />
                        <div className="absolute h-1 top-0.5 bg-term-text" style={{ width: `${Math.min(actual, 100)}%` }} />
                      </div>
                    </td>
                    <td className="pr-2 text-term-muted">{target.toFixed(0)}%</td>
                    <td className="pr-2">{actual.toFixed(1)}%</td>
                    <td className={`pr-2 ${out ? "text-down" : "text-term-dim"}`}>{signed(drift)}</td>
                    <td className="text-term-dim">{(a.tickers ?? []).join(" ")}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-1 font-mono text-[10px] text-term-dim">
            idle cash {(allocation.actual?.idle_cash_pct ?? 0).toFixed(1)}% · as of {allocation.as_of}
          </p>
        </Section>
      ) : (
        <Empty reason="No session has recorded the sleeves yet. The next session after the Phase 12 setup writes them." />
      )}

      <Section title="Strategy journal">
        {open.length || closed.length ? (
          <ul className="space-y-1 font-mono text-[11px]">
            {open.map((e) => (
              <li key={e.id} className="text-term-text">
                <span className="text-term-accent">{e.id}</span> {e.change} — expecting {e.hypothesis}{" "}
                <span className="text-term-dim">(check {e.check_by})</span>
              </li>
            ))}
            {closed.map((e) => (
              <li key={e.id} className={e.status === "worked" ? "text-up" : e.status === "failed" ? "text-down" : "text-term-muted"}>
                {e.id} {e.status}: {e.verdict_reason}
              </li>
            ))}
          </ul>
        ) : (
          <p className="font-mono text-[11px] text-term-dim">No hypotheses on record yet.</p>
        )}
      </Section>

      <Section title="What the firm has learned">
        {live.length ? (
          <ul className="space-y-1 font-mono text-[11px] text-term-text">
            {live.map((b) => (
              <li key={b.id}>
                <span className="mr-1 border border-term-border px-1 text-[10px] text-term-muted">{b.confidence}</span>
                {b.belief}
              </li>
            ))}
          </ul>
        ) : (
          <p className="font-mono text-[11px] text-term-dim">No beliefs yet - the Weekly Reviewer distils them on Saturdays.</p>
        )}
      </Section>

      <Section title="The firm is asking for">
        {asks.length ? (
          <ul className="space-y-1 font-mono text-[11px] text-term-text">
            {asks.map((r) => (
              <li key={r.id}>
                <span className="text-term-accent">{r.id}</span> <span className="text-term-dim">[{r.kind}]</span> {r.title}{" "}
                <span className="text-term-dim">({r.status})</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="font-mono text-[11px] text-term-dim">Nothing requested.</p>
        )}
        <p className="mt-1 font-mono text-[10px] text-term-dim">
          Answer with <span className="text-term-accent">deploy/request.sh R&lt;n&gt; accept|decline &quot;note&quot;</span>
        </p>
      </Section>
    </Panel>
  );
}
