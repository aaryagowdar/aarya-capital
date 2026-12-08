import { shortDate } from "../lib/format";
import type { DeskEvent } from "../lib/stats";
import { Empty, Panel } from "./Panel";

/**
 * Impact tags in amber tiers, not in green and red.
 *
 * A high-impact event is not a loss - CPI can land either way - so the strip
 * uses the UI accent at three weights. It is also not colour alone: the tag
 * spells the word, which is what makes it readable to anyone who cannot
 * separate the three shades.
 */
const IMPACT_TONE: Record<DeskEvent["impact"], string> = {
  high: "border-term-accent/60 bg-term-accent/15 text-term-accent",
  medium: "border-term-accent/30 text-term-accent/80",
  low: "border-term-border text-term-dim",
};

function EventCard({ event }: { event: DeskEvent }) {
  return (
    <li className="flex w-56 shrink-0 flex-col gap-1 rounded-xs border border-term-border bg-term-raised/40 px-3 py-2">
      <div className="flex items-baseline justify-between gap-2">
        <span className="font-mono text-[11px] text-term-muted">{shortDate(event.date)}</span>
        <span
          className={`rounded-xs border px-1.5 py-px font-mono text-[9px] tracking-wider uppercase ${IMPACT_TONE[event.impact]}`}
        >
          {event.impact}
        </span>
      </div>
      <p className="text-[12px] leading-snug text-term-text">{event.name}</p>
    </li>
  );
}

interface EventsStripProps {
  events: DeskEvent[];
  /** Which session the list came from, for the provenance note. */
  sessionId: string | null;
  /** False when the list came from a briefing rather than from the aggregate. */
  fromContract: boolean;
}

/**
 * [10] Events calendar - earnings, CPI, jobs, horizontally scrollable.
 *
 * An empty strip is the normal case, not a failure: the events feed is
 * yfinance, which is rate-limited on Actions runners, and `schemas/dashboard.json`
 * says in as many words to render an empty strip rather than an error. Every
 * session on record has an empty list, so the empty state here is the state
 * this panel is almost always in - it gets the same care as the populated one.
 */
export function EventsStrip({ events, sessionId, fromContract }: EventsStripProps) {
  return (
    <Panel
      label="Events"
      meta={
        events.length === 0 ? (
          <span className="text-term-dim">nothing on the calendar</span>
        ) : fromContract ? (
          `${events.length} upcoming`
        ) : (
          <span className="text-term-accent">
            {events.length} from the {sessionId} briefing
          </span>
        )
      }
      bodyClassName="term-scroll overflow-x-auto"
    >
      {events.length === 0 ? (
        <Empty reason="No events on the calendar. The feed is yfinance, which is rate-limited from Actions runners, so an empty calendar is a normal session rather than a broken one — the schema says to render it as such." />
      ) : (
        <ul className="flex gap-2 p-3">
          {events.map((event, index) => (
            <EventCard key={`${event.date}-${event.name}-${index}`} event={event} />
          ))}
        </ul>
      )}
    </Panel>
  );
}
