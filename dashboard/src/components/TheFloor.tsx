import { agentStyle } from "../lib/agents";
import { MEANINGFUL_SESSIONS } from "../lib/grades";
import type { DashboardAggregate } from "../types/generated";
import { Empty, Panel } from "./Panel";
import { PixelAvatar } from "./PixelAvatar";

type AgentCard = DashboardAggregate["agents"][number];

/** Badges the agents emit that are a ruling rather than a count. */
const RULING_BADGES = new Set(["DENIED", "VETOED", "ALL CLEAR", "DOWNSIZED", "ABORTED"]);

/**
 * Grade chips are the GRADER's hue, not green and red.
 *
 * index.css reserves green and red for gain and loss - "a flash of colour in a
 * table always means money" - and a B- is not a loss. So the whole scale is
 * rendered in the Grader's own fuchsia, and the tier is carried by fill weight
 * instead: an A is filled, a B or C is outlined, and a D or F is filled and
 * bold so the one grade that should stop the reader is the loudest thing on
 * the card without borrowing the P&L palette.
 */
function gradeChipClass(grade: string): string {
  const letter = grade.trim().charAt(0).toUpperCase();
  if (letter === "A") {
    return "border-agent-grader/50 bg-agent-grader/15 text-agent-grader";
  }
  if (letter === "D" || letter === "F") {
    return "border-agent-grader bg-agent-grader/25 font-semibold text-agent-grader";
  }
  return "border-term-border bg-term-raised text-term-muted";
}

function Badge({ text }: { text: string }) {
  const ruling = RULING_BADGES.has(text.toUpperCase());
  return (
    <span
      className={[
        "rounded-xs border px-1.5 py-px font-mono text-[9px] tracking-wide whitespace-nowrap",
        ruling
          ? "border-term-accent/50 bg-term-accent/10 text-term-accent"
          : "border-term-border bg-term-bg text-term-dim",
      ].join(" ")}
    >
      {text}
    </span>
  );
}

function Card({ agent }: { agent: AgentCard }) {
  const style = agentStyle(agent.name);

  return (
    // A plain <article> inside a real <li>, rather than an <article
    // role="listitem">. Overriding a sectioning element's role to reimplement
    // list semantics is strictly more to get wrong than <ul><li>, and it leaves
    // the card's own <header>/<footer> sitting under a role that no longer says
    // "this is a self-contained composition".
    <article
      className={`flex h-full min-w-0 flex-col gap-2 rounded-xs border-l-2 bg-term-raised/40 px-3 py-2.5 ${style.border}`}
    >
      <header className="flex min-w-0 items-start gap-2.5">
        <PixelAvatar name={agent.name} className={style.text} />
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <h3 className={`truncate font-mono text-[12px] font-semibold ${style.text}`}>
              {style.label}
            </h3>
            {agent.grade ? (
              <span
                className={`rounded-xs border px-1.5 py-px font-mono text-[10px] ${gradeChipClass(agent.grade)}`}
              >
                {agent.grade}
              </span>
            ) : null}
          </div>
          <p className="truncate font-mono text-[10px] text-term-dim">{style.desk}</p>
        </div>
      </header>

      <p className="line-clamp-3 text-[12px] leading-snug text-term-text/80">
        {agent.last_utterance || (
          <span className="font-mono text-[11px] text-term-dim">
            Did not speak this session.
          </span>
        )}
      </p>

      <footer className="mt-auto flex flex-wrap items-center gap-1.5">
        {/*
          A null model is the schema's marker for a pure-Python seat, and the
          schema says to render it as a $0 badge. That is worth saying out loud
          on the floor: four of the nine seats cost nothing to run, which is the
          single biggest reason this firm's API bill is a dollar a month.
        */}
        <Badge text={agent.model ?? "$0 · python"} />
        {agent.badges.map((badge) => (
          <Badge key={badge} text={badge} />
        ))}
      </footer>
    </article>
  );
}

interface TheFloorProps {
  agents: AgentCard[];
  /** How many Grader report cards exist. Below ten, grades mean little. */
  gradedSessions: number;
}

/**
 * [6] THE FLOOR - one card per seat.
 *
 * Everything on a card is what the Scribe recorded for that agent: the model it
 * ran on, its latest grade, the last thing it said, and its own badges. The
 * frontend adds no judgement of its own.
 *
 * Two absences are stated rather than hidden. A seat with a null grade has not
 * been graded - not a C - and the panel header says how many report cards exist
 * at all, because the phase spec is explicit that under ten graded sessions the
 * grades are not meaningful. Showing an A- from a sample of two without saying
 * it is a sample of two is the kind of quiet overclaim this terminal is meant
 * to avoid.
 */
export function TheFloor({ agents, gradedSessions }: TheFloorProps) {
  const graded = agents.filter((agent) => agent.grade).length;

  return (
    <Panel
      label="The Floor"
      meta={
        gradedSessions === 0 ? (
          <span className="text-term-dim">no report cards yet</span>
        ) : gradedSessions < MEANINGFUL_SESSIONS ? (
          <span className="text-term-dim">
            {graded} graded · {gradedSessions}/{MEANINGFUL_SESSIONS} sessions, not yet meaningful
          </span>
        ) : (
          <span className="text-term-muted">
            {graded} graded over {gradedSessions} sessions
          </span>
        )
      }
      bodyClassName="p-2"
    >
      {agents.length === 0 ? (
        <Empty reason="No agent roster in this aggregate. The Scribe writes one entry per seat, including the pure-Python ones — an empty list means the session never got that far." />
      ) : (
        <ul aria-label="Agent cards" className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3">
          {agents.map((agent) => (
            <li key={agent.name} className="min-w-0">
              <Card agent={agent} />
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
