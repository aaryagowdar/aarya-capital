import { useMemo, useState } from "react";
import { Benchmark } from "./components/Benchmark";
import { Blotter } from "./components/Blotter";
import { EquityCurve } from "./components/EquityCurve";
import { EventsStrip } from "./components/EventsStrip";
import { FirmChat } from "./components/FirmChat";
import { PerformanceRow } from "./components/PerformanceRow";
import { StatStrip } from "./components/StatStrip";
import { LongTerm } from "./components/LongTerm";
import { Learning } from "./components/Learning";
import { AgentScorecard } from "./components/AgentScorecard";
import { buildTimeline } from "./lib/learning";
import { agentRows, latestModes } from "./lib/agentScores";
import { Strategy } from "./components/Strategy";
import { TheFloor } from "./components/TheFloor";
import { TickerTape } from "./components/TickerTape";
import { TopStory } from "./components/TopStory";
import { Treemap } from "./components/Treemap";
import { Verdicts } from "./components/Verdicts";
import { useTerminalData } from "./hooks/useTerminalData";
import { benchmarkMarks } from "./lib/benchmark";
import { defaultEra, ERA_LABEL, filterEra, type Era } from "./lib/era";
import { dateOnly, shortDate, splitSessionId } from "./lib/format";
import { reportCardHistory } from "./lib/grades";
import { firstDrawable, sessionMarks, type Timeframe } from "./lib/series";
import { resolveEvents } from "./lib/stats";
import { resolveTopStory, tapeHeadlines } from "./lib/story";
import type { TerminalData } from "./hooks/useTerminalData";

function Chrome({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-full items-center justify-center p-8 font-mono text-[12px] text-term-muted">
      {children}
    </div>
  );
}

function EraToggle({ era, onEra }: { era: Era; onEra: (era: Era) => void }) {
  return (
    <div role="group" aria-label="Era" className="flex gap-1 font-mono text-[11px]">
      {(Object.keys(ERA_LABEL) as Era[]).map((key) => (
        <button
          key={key}
          type="button"
          aria-pressed={era === key}
          onClick={() => onEra(key)}
          className={`border px-2 py-0.5 ${
            era === key
              ? "border-term-accent text-term-accent"
              : "border-term-border text-term-muted hover:text-term-accent"
          }`}
        >
          {ERA_LABEL[key]}
        </button>
      ))}
    </div>
  );
}

function Masthead({ data, era, onEra }: { data: TerminalData; era: Era; onEra: (era: Era) => void }) {
  const { date, session } = splitSessionId(data.dashboard.session_id);
  return (
    <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-term-border px-4 py-2.5">
      <h1 className="font-mono text-[13px] tracking-[0.18em] text-term-accent uppercase">
        Aarya Capital<span className="ml-2 text-term-dim">Terminal</span>
      </h1>
      <EraToggle era={era} onEra={onEra} />
      <p className="font-mono text-[11px] text-term-muted">
        {shortDate(date)} · {session} session
        <span className="mx-2 text-term-border">|</span>
        generated {dateOnly(data.dashboard.generated_at)}
      </p>
    </header>
  );
}

function Terminal({ data: all }: { data: TerminalData }) {
  // The laptop era is the default view once it exists: the old GitHub-era
  // record mixed into the new setup's stats made it impossible to judge.
  const [era, setEra] = useState<Era>(() => defaultEra(all));
  const data = useMemo(() => filterEra(all, era), [all, era]);
  const [selected, setSelected] = useState(data.sessions[0] ?? data.dashboard.session_id);

  const marks = useMemo(() => sessionMarks(data.transcripts), [data.transcripts]);
  const spy = useMemo(() => benchmarkMarks(data.transcripts), [data.transcripts]);
  const story = useMemo(
    () => resolveTopStory(data.dashboard, data.transcripts),
    [data.dashboard, data.transcripts],
  );
  const headlines = useMemo(() => tapeHeadlines(data.transcripts), [data.transcripts]);
  const cards = useMemo(() => reportCardHistory(data.transcripts), [data.transcripts]);
  const events = useMemo(
    () => resolveEvents(data.dashboard, data.transcripts),
    [data.dashboard, data.transcripts],
  );

  // Owned here, not in the equity panel: the SPY benchmark beside it answers
  // "against what" for the same window, and the two must never disagree.
  const [timeframe, setTimeframe] = useState<Timeframe>(() =>
    firstDrawable(data.dashboard, sessionMarks(data.transcripts)),
  );

  // The newest session on disk is the firm's "today". Reading the wall clock
  // instead would label every divider as a past date whenever the terminal is
  // opened on a weekend, which is most of the time it gets looked at.
  const todayISO = splitSessionId(data.sessions[0] ?? data.dashboard.session_id).date;

  return (
    <div className="flex min-h-full flex-col">
      <div className="sticky top-0 z-30 bg-term-bg">
        <Masthead data={data} era={era} onEra={setEra} />
        <TickerTape
          holdings={data.dashboard.holdings}
          indices={data.dashboard.indices}
          headlines={headlines}
        />
      </div>

      <main className="grid flex-1 grid-cols-1 gap-3 p-3 lg:grid-cols-12">
        <div className="flex min-w-0 flex-col gap-3 lg:col-span-8">
          {/* [2][3][4] - the story, the book's own curve, and what it is
              being measured against, in that reading order. */}
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
            <div className="xl:col-span-4">
              <TopStory story={story} />
            </div>
            <div className="xl:col-span-5">
              <EquityCurve
                dashboard={data.dashboard}
                marks={marks}
                timeframe={timeframe}
                onTimeframe={setTimeframe}
                brake={data.allocation?.brake}
              />
            </div>
            <div className="xl:col-span-3">
              <Benchmark
                dashboard={data.dashboard}
                timeframe={timeframe}
                marks={marks}
                benchmarkMarks={spy}
              />
            </div>
          </div>

          <StatStrip
            dashboard={data.dashboard}
            transcripts={data.transcripts}
            headlines={headlines}
            theses={data.theses}
          />

          <TheFloor agents={data.dashboard.agents} gradedSessions={cards.length} />

          <div className="grid grid-cols-1 gap-3 xl:grid-cols-3">
            <div className="xl:col-span-2">
              <Treemap
                holdings={data.dashboard.holdings}
                watchlist={headlines}
                indices={data.dashboard.indices}
              />
            </div>
            <Verdicts verdicts={data.dashboard.verdicts} />
          </div>

          <Strategy playbook={data.playbook} scorecard={data.scorecard} />

          <LongTerm allocation={data.allocation} journal={data.journal} beliefs={data.beliefs} wishlist={data.wishlist} />

          <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            <Learning weeks={buildTimeline(data.weeklyReports, data.history, data.journal)} journal={data.journal} />
            <AgentScorecard rows={agentRows(data.scorecard, latestModes(data.transcripts))} asOf={data.scorecard?.as_of} />
          </div>

          <Blotter trades={data.dashboard.recent_trades} />

          <PerformanceRow
            performance={data.dashboard.performance}
            lessons={data.dashboard.lessons}
            cards={cards}
          />
        </div>

        {/* Sticky right rail on desktop, stacked beneath everything on mobile.
            The offset clears the sticky masthead and tape above it. */}
        <aside className="min-w-0 lg:col-span-4">
          <div className="lg:sticky lg:top-[6.5rem] lg:h-[calc(100dvh-7.5rem)]">
            <FirmChat
              sessions={data.sessions}
              selected={selected}
              onSelect={setSelected}
              transcript={data.byId[selected] ?? null}
              todayISO={todayISO}
            />
          </div>
        </aside>
      </main>

      {/* [10] Full width beneath both columns, as PLAN.md section 5 lays it out. */}
      <div className="px-3 pb-3">
        <EventsStrip
          events={events.events}
          sessionId={events.sessionId}
          fromContract={events.fromContract}
        />
      </div>
    </div>
  );
}

export function App() {
  const state = useTerminalData();

  if (state.status === "loading") return <Chrome>Reading data/ …</Chrome>;
  if (state.status === "error") {
    return (
      <Chrome>
        <div className="max-w-lg space-y-3 text-center">
          <p className="text-down">Could not read data/dashboard.json</p>
          <p className="text-[11px] leading-relaxed text-term-dim">{state.error}</p>
          <p className="text-[11px] leading-relaxed text-term-dim">
            The terminal reads the repo&apos;s data/ directory from disk. Run{" "}
            <span className="text-term-accent">npm run dev</span> from dashboard/, or{" "}
            <span className="text-term-accent">npm run snapshot</span> for a standalone file.
          </p>
        </div>
      </Chrome>
    );
  }
  return <Terminal data={state.data} />;
}
