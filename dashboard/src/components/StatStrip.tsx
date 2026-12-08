import type { ReactNode } from "react";
import { caret, moveClass, pct, shortDate } from "../lib/format";
import {
  bigMovers,
  highConviction,
  todaysActivity,
  topLosers,
  topWinners,
  type Movers,
} from "../lib/stats";
import type { Headline } from "../lib/story";
import type {
  DashboardAggregate,
  OpenAndArchivedTheses,
  Position,
  SessionTranscript,
} from "../types/generated";

interface ChipProps {
  label: string;
  children: ReactNode;
  /** One line under the value, stating provenance or an absence. */
  footnote?: string;
}

/** One chip. The label is the key, the body is whatever the chip is about. */
function Chip({ label, children, footnote }: ChipProps) {
  return (
    <div
      // A list of chips is a list; without this the strip is six anonymous divs
      // to a screen reader with no way to tell where one ends and the next starts.
      role="listitem"
      className="term-panel flex min-w-0 flex-col gap-1.5 px-3 py-2.5"
    >
      <h3 className="term-label truncate">{label}</h3>
      <div className="min-w-0 font-mono text-[12px] text-term-text">{children}</div>
      {footnote ? (
        <p className="font-mono text-[10px] leading-snug text-term-dim">{footnote}</p>
      ) : null}
    </div>
  );
}

function Absent({ reason }: { reason: string }) {
  return <span className="font-mono text-[11px] text-term-dim">{reason}</span>;
}

function TickerMove({ ticker, value }: { ticker: string; value: number | null }) {
  return (
    <span className="inline-flex items-baseline gap-1.5 whitespace-nowrap">
      <span className="text-term-accent">{ticker}</span>
      <span className={moveClass(value)}>
        {caret(value)} {pct(value)}
      </span>
    </span>
  );
}

function PositionList({ positions }: { positions: Position[] }) {
  return (
    <div className="flex flex-wrap gap-x-3 gap-y-1">
      {positions.map((position) => (
        <TickerMove
          key={position.ticker}
          ticker={position.ticker}
          value={position.unrealized_pl_pct}
        />
      ))}
    </div>
  );
}

function MoverList({ movers }: { movers: Movers }) {
  const items = [...movers.gainers, ...movers.losers]
    .sort((a, b) => Math.abs(b.day_pct) - Math.abs(a.day_pct))
    .slice(0, 4);
  return (
    <div className="flex flex-wrap gap-x-3 gap-y-1">
      {items.map((mover) => (
        <TickerMove key={mover.ticker} ticker={mover.ticker} value={mover.day_pct} />
      ))}
    </div>
  );
}

interface StatStripProps {
  dashboard: DashboardAggregate;
  transcripts: SessionTranscript[];
  headlines: Headline[];
  theses: OpenAndArchivedTheses | null;
}

/**
 * [5] The stat chip strip.
 *
 * Six chips, each of which can legitimately be empty, and each of which says
 * which kind of empty it is. That distinction is the whole design of this row:
 * "the firm bought nothing today" is a decision the CIO made and is worth
 * reading, whereas "theses.json is not on disk" is a fact about the plumbing
 * and must not be rendered as a confident zero.
 */
export function StatStrip({ dashboard, transcripts, headlines, theses }: StatStripProps) {
  const activity = todaysActivity(dashboard);
  const winners = topWinners(dashboard.holdings);
  const losers = topLosers(dashboard.holdings);
  const conviction = highConviction(theses);
  const movers = bigMovers(transcripts);

  return (
    <div
      role="list"
      aria-label="Desk statistics"
      className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3"
    >
      <Chip label="Today's trades" footnote={`Session dated ${shortDate(activity.date)}`}>
        {activity.buys === 0 && activity.sells === 0 ? (
          <Absent reason="No trades placed. Sitting out is a decision." />
        ) : (
          <span className="inline-flex items-baseline gap-3">
            <span className="text-up">{activity.buys} BUY</span>
            <span className="text-down">{activity.sells} SELL</span>
          </span>
        )}
      </Chip>

      <Chip label="Top winners" footnote="Unrealized, open positions only">
        {winners.length === 0 ? (
          <Absent reason="No position is in profit." />
        ) : (
          <PositionList positions={winners} />
        )}
      </Chip>

      <Chip label="Top losers" footnote="Unrealized, open positions only">
        {losers.length === 0 ? (
          <Absent reason="No position is under water." />
        ) : (
          <PositionList positions={losers} />
        )}
      </Chip>

      <Chip
        label="High conviction"
        footnote={
          conviction === null ? undefined : "Open theses the CIO scored 8 or above at entry"
        }
      >
        {conviction === null ? (
          <Absent reason="No theses.json on disk — the firm has not written one yet." />
        ) : conviction.length === 0 ? (
          <Absent reason="No open thesis is scored 8 or above." />
        ) : (
          <div className="flex flex-wrap gap-x-3 gap-y-1">
            {conviction.map((thesis) => (
              <span key={thesis.ticker} className="whitespace-nowrap">
                <span className="text-term-accent">{thesis.ticker}</span>{" "}
                <span className="text-term-muted">{thesis.conviction}/10</span>
              </span>
            ))}
          </div>
        )}
      </Chip>

      <Chip label="Desk news" footnote="Sourced lines from the latest briefing">
        {headlines.length === 0 ? (
          <Absent reason="No briefing on record. The Researcher runs at the open only." />
        ) : (
          <span>
            {headlines.length} line{headlines.length === 1 ? "" : "s"} on the wire
          </span>
        )}
      </Chip>

      <Chip
        label="Big movers"
        footnote={
          movers.sessionId ? `As the Analyst measured them, ${movers.sessionId}` : undefined
        }
      >
        {movers.gainers.length === 0 && movers.losers.length === 0 ? (
          <Absent reason="The Analyst logged no movers." />
        ) : (
          <MoverList movers={movers} />
        )}
      </Chip>
    </div>
  );
}
