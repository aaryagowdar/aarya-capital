import type { DashboardAggregate } from "../types/generated";
import { Empty, Panel } from "./Panel";

type ComplianceVerdict = DashboardAggregate["verdicts"]["compliance"][number];
type RiskVerdict = DashboardAggregate["verdicts"]["risk"][number];

/**
 * Risk's three words, exactly as `schemas/risk.json` enumerates them.
 *
 * The map is over the enum rather than over a boolean because "approve" and
 * "not vetoed" are not the same thing: a downsize is an objection Risk raised
 * and the CIO had to answer, and collapsing it into ALL CLEAR would erase the
 * only record that the argument happened.
 */
const RISK_STAMP: Record<RiskVerdict["action"], { text: string; tone: string }> = {
  approve: { text: "ALL CLEAR", tone: "border-up/40 bg-up/10 text-up" },
  downsize: { text: "DOWNSIZED", tone: "border-term-accent/50 bg-term-accent/10 text-term-accent" },
  veto: { text: "VETOED", tone: "border-down/50 bg-down/10 text-down" },
};

function Stamp({ text, tone }: { text: string; tone: string }) {
  return (
    <span
      className={`shrink-0 rounded-xs border px-1.5 py-px font-mono text-[10px] tracking-wider ${tone}`}
    >
      {text}
    </span>
  );
}

function ComplianceRow({ verdict }: { verdict: ComplianceVerdict }) {
  return (
    <li className="flex flex-col gap-1 border-b border-term-border/50 px-3 py-2 last:border-b-0">
      <div className="flex items-baseline gap-2">
        <span className="font-mono text-[12px] text-term-accent">{verdict.ticker}</span>
        <Stamp
          // The tick and the cross are the spec's own notation; the word beside
          // each one carries the meaning, so nothing depends on the glyph
          // rendering or on colour alone.
          text={verdict.approved ? "✅ APPROVED" : "⛔ DENIED"}
          tone={
            verdict.approved
              ? "border-up/40 bg-up/10 text-up"
              : "border-down/50 bg-down/10 text-down"
          }
        />
        {verdict.rule_cited !== null ? (
          <span className="font-mono text-[10px] text-term-muted">Rule {verdict.rule_cited}</span>
        ) : null}
      </div>
      <p className="text-[11px] leading-snug text-term-muted">{verdict.detail}</p>
    </li>
  );
}

function RiskRow({ verdict }: { verdict: RiskVerdict }) {
  const stamp = RISK_STAMP[verdict.action] ?? {
    text: verdict.action.toUpperCase(),
    tone: "border-term-border bg-term-raised text-term-muted",
  };
  return (
    <li className="flex flex-col gap-1 border-b border-term-border/50 px-3 py-2 last:border-b-0">
      <div className="flex items-baseline gap-2">
        <span className="font-mono text-[12px] text-term-accent">{verdict.ticker}</span>
        <Stamp text={stamp.text} tone={stamp.tone} />
      </div>
      <p className="text-[11px] leading-snug text-term-muted">{verdict.reason}</p>
    </li>
  );
}

/**
 * [7, companion] Today's Compliance and Risk stamps.
 *
 * Every string on this panel is the agent's own. The rule numbers are the ones
 * Compliance cited, the details are the ones Compliance wrote, and Risk's
 * reasons are verbatim. Nothing is re-derived: the frontend does not know what
 * Rule 3 is and must not learn, because the moment it can compute a verdict it
 * can disagree with the engine that actually blocked the trade - which is the
 * drift invariant 1 exists to prevent, arriving through the back door.
 */
export function Verdicts({ verdicts }: { verdicts: DashboardAggregate["verdicts"] }) {
  const total = verdicts.compliance.length + verdicts.risk.length;

  return (
    <Panel
      label="Verdicts"
      meta={total === 0 ? <span className="text-term-dim">none today</span> : `${total} today`}
      bodyClassName="term-scroll overflow-auto"
      className="max-h-[24rem]"
    >
      {total === 0 ? (
        <Empty reason="No rulings this session. Compliance and Risk only speak when there are orders to rule on — a session where the CIO proposed nothing produces no stamps." />
      ) : (
        <div className="divide-y divide-term-border">
          <section aria-label="Compliance verdicts">
            <h3 className="term-label px-3 pt-2 pb-1">Compliance</h3>
            {verdicts.compliance.length === 0 ? (
              <p className="px-3 pb-2 font-mono text-[11px] text-term-dim">
                Nothing reached Compliance this session.
              </p>
            ) : (
              <ul>
                {verdicts.compliance.map((verdict, index) => (
                  <ComplianceRow key={`${verdict.ticker}-${index}`} verdict={verdict} />
                ))}
              </ul>
            )}
          </section>

          <section aria-label="Risk verdicts">
            <h3 className="term-label px-3 pt-2 pb-1">Risk</h3>
            {verdicts.risk.length === 0 ? (
              <p className="px-3 pb-2 font-mono text-[11px] text-term-dim">
                Risk filed no verdicts this session.
              </p>
            ) : (
              <ul>
                {verdicts.risk.map((verdict, index) => (
                  <RiskRow key={`${verdict.ticker}-${index}`} verdict={verdict} />
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
    </Panel>
  );
}
