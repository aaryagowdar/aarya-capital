import type { Playbook, Scorecard } from "../types/strategy";
import { Empty, Panel } from "./Panel";

/**
 * The firm's current playbook (Phase 11) and how it is doing against SPY.
 *
 * The playbook is written weekly by the Weekly Reviewer, inside the charter and
 * Compliance's limits (bot/playbook.py). Everything shown here is the
 * Reviewer's own text or the scorecard's own numbers.
 */
function pct(value: number | null | undefined): string {
  if (typeof value !== "number") return "–";
  return `${value > 0 ? "+" : ""}${value.toFixed(2)}%`;
}

function tone(value: number | null | undefined): string {
  if (typeof value !== "number" || value === 0) return "text-term-muted";
  return value > 0 ? "text-up" : "text-down";
}

function List({ title, items }: { title: string; items?: string[] }) {
  if (!items || items.length === 0) return null;
  return (
    <div>
      <h3 className="term-label mb-1">{title}</h3>
      <ul className="space-y-1">
        {items.map((item) => (
          <li key={item} className="font-mono text-[11px] leading-relaxed text-term-text">
            <span className="mr-1 text-term-dim">·</span>
            {item}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function Strategy({ playbook, scorecard }: { playbook?: Playbook | null; scorecard?: Scorecard | null }) {
  const era = scorecard?.firm?.era;
  const week = scorecard?.firm?.week;
  const meta = playbook?.version
    ? `v${playbook.version} · ${(playbook.written_at ?? "").slice(0, 10)}`
    : "no playbook yet";

  return (
    <Panel label="Strategy · Weekly Reviewer" meta={meta} bodyClassName="p-3">
      {era || week ? (
        <div className="mb-3 grid grid-cols-2 gap-2 font-mono text-[11px]">
          {[["This week", week], ["Laptop era", era]].map(([label, w]) => {
            const win = w as typeof era;
            return (
              <div key={label as string} className="border border-term-border px-2 py-1.5">
                <div className="text-term-dim">{label as string}</div>
                <div>
                  <span className={tone(win?.return_pct)}>{pct(win?.return_pct)}</span>
                  <span className="text-term-dim"> vs SPY </span>
                  <span className="text-term-muted">{pct(win?.spy_return_pct)}</span>
                </div>
                <div className={tone(win?.excess_pct)}>excess {pct(win?.excess_pct)}</div>
              </div>
            );
          })}
        </div>
      ) : null}

      {playbook?.version ? (
        <div className="space-y-3">
          {playbook.review?.assessment ? (
            <div className="border-l-2 border-term-accent pl-2">
              <h3 className="term-label mb-1">The week, in the Reviewer&apos;s words</h3>
              <p className="font-mono text-[11px] leading-relaxed text-term-muted">{playbook.review.assessment}</p>
            </div>
          ) : null}
          {playbook.restored_from ? (
            <p className="font-mono text-[11px] text-term-accent">
              Restored by your veto (content of v{playbook.restored_from}).
            </p>
          ) : null}
          {playbook.thesis ? (
            <p className="font-mono text-[12px] leading-relaxed text-term-text">{playbook.thesis}</p>
          ) : null}
          <List title="Focus" items={playbook.focus} />
          <List title="Avoid" items={playbook.avoid} />
          <List title="Entry rules" items={playbook.entry_rules} />
          <List title="Exit rules" items={playbook.exit_rules} />
          {playbook.changes && playbook.changes.length > 0 ? (
            <List title="Decisions taken, and why" items={playbook.changes.map((c) => `${c.change} — ${c.reason}`)} />
          ) : null}
          <p className="border-t border-term-border pt-2 font-mono text-[10px] text-term-dim">
            Don&apos;t like it? <span className="text-term-accent">deploy/veto_playbook.sh &quot;reason&quot;</span>{" "}
            brings back the previous playbook at the next session.
          </p>
        </div>
      ) : (
        <Empty reason="The Weekly Reviewer has not written a playbook yet. It runs on Saturday mornings (New York time); until then the firm trades on the charter alone." />
      )}
    </Panel>
  );
}
