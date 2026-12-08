import { agentStyle, roleLabel } from "../lib/agents";
import { clockET, shortDate, splitSessionId, usdPrecise } from "../lib/format";
import type { SessionTranscript } from "../types/generated";
import { Empty, Panel } from "./Panel";

type Message = SessionTranscript["messages"][number];

function StatusChip({ transcript }: { transcript: SessionTranscript }) {
  const aborted = transcript.status !== "completed";
  const modeClass =
    transcript.mode === "live"
      ? "border-up/40 text-up"
      : "border-term-border text-term-muted";
  return (
    <span className="flex items-center gap-1.5">
      <span className={`rounded-xs border px-1.5 py-px text-[10px] tracking-wide ${modeClass}`}>
        {transcript.mode.replace("_", " ").toUpperCase()}
      </span>
      {aborted ? (
        <span className="rounded-xs border border-down/50 bg-down/10 px-1.5 py-px text-[10px] tracking-wide text-down">
          {transcript.status.replace(/_/g, " ").toUpperCase()}
        </span>
      ) : null}
    </span>
  );
}

function DayDivider({ label }: { label: string }) {
  return (
    <div className="flex items-center gap-3 py-1">
      <span className="h-px flex-1 bg-term-border" />
      <span className="font-mono text-[10px] tracking-[0.2em] text-term-accent">{label}</span>
      <span className="h-px flex-1 bg-term-border" />
    </div>
  );
}

function Bubble({ message }: { message: Message }) {
  const style = agentStyle(message.agent);
  const warning = message.role === "warning";

  return (
    <article
      className={[
        "rounded-xs border-l-2 bg-term-raised/60 px-3 py-2",
        warning ? "border-down" : style.border,
      ].join(" ")}
    >
      <header className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className={`font-mono text-[11px] font-semibold ${warning ? "text-down" : style.text}`}>
          {style.label}
        </span>
        <span className="rounded-xs bg-term-bg px-1 py-px font-mono text-[9px] tracking-wider text-term-dim">
          {roleLabel(message.role)}
        </span>
        <span className="ml-auto font-mono text-[10px] text-term-dim">
          {clockET(message.timestamp)}
        </span>
      </header>

      <p className="mt-1.5 text-[13px] leading-relaxed whitespace-pre-wrap text-term-text/90">
        {message.body}
      </p>

      {message.payload ? (
        <details className="group mt-2">
          <summary className="cursor-pointer list-none font-mono text-[10px] text-term-dim hover:text-term-accent">
            <span className="inline-block w-3 transition-transform group-open:rotate-90">›</span>
            JSON
          </summary>
          <pre className="term-scroll mt-1.5 max-h-64 overflow-auto rounded-xs bg-term-bg p-2 font-mono text-[10px] leading-relaxed text-term-muted">
            {JSON.stringify(message.payload, null, 2)}
          </pre>
        </details>
      ) : null}

      {message.model ? (
        <div className="mt-1.5 font-mono text-[9px] text-term-dim">{message.model}</div>
      ) : null}
    </article>
  );
}

interface FirmChatProps {
  sessions: string[];
  selected: string;
  onSelect: (sessionId: string) => void;
  transcript: SessionTranscript | null;
  /** `YYYY-MM-DD`. Injected rather than read from the clock, so the TODAY
   *  divider is deterministic in tests. */
  todayISO: string;
}

/**
 * [9] Firm Chat - the centerpiece. One session's transcript as a group chat.
 *
 * Everything shown here is what the agents actually emitted: the prose bodies
 * the Scribe recorded and, behind the JSON toggle, the raw payload. Nothing on
 * this panel is re-derived in the frontend, which is what makes it usable as
 * the record of what the firm said rather than as a summary of it.
 */
export function FirmChat({ sessions, selected, onSelect, transcript, todayISO }: FirmChatProps) {
  const { date } = splitSessionId(selected);
  const dividerLabel = date === todayISO ? "TODAY" : shortDate(date).toUpperCase();

  return (
    <Panel
      label="Firm Chat"
      className="h-full"
      meta={
        <div className="flex items-center gap-2">
          {transcript ? <StatusChip transcript={transcript} /> : null}
          <select
            aria-label="Session"
            value={selected}
            onChange={(event) => onSelect(event.target.value)}
            className="max-w-40 rounded-xs border border-term-border bg-term-bg px-1.5 py-0.5 font-mono text-[11px] text-term-text focus:border-term-accent focus:outline-none"
          >
            {sessions.map((id) => (
              <option key={id} value={id}>
                {id}
              </option>
            ))}
          </select>
        </div>
      }
      bodyClassName="term-scroll flex flex-col gap-2 overflow-y-auto p-3"
    >
      {!transcript ? (
        <Empty reason={`No transcript on disk for ${selected}.`} />
      ) : transcript.messages.length === 0 ? (
        <Empty reason="The session was recorded but nobody spoke. An aborted run is still written to disk rather than dropped." />
      ) : (
        <>
          <DayDivider label={dividerLabel} />
          {transcript.messages.map((message) => (
            <Bubble key={`${message.seq}-${message.agent}`} message={message} />
          ))}
          <footer className="mt-1 flex items-baseline justify-between border-t border-term-border pt-2 font-mono text-[10px] text-term-dim">
            <span>
              {transcript.messages.length} message{transcript.messages.length === 1 ? "" : "s"}
            </span>
            <span>API cost {usdPrecise(transcript.cost.total_usd)}</span>
          </footer>
        </>
      )}
    </Panel>
  );
}
