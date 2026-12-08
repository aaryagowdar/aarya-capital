import { caret, moveClass, pct } from "../lib/format";
import type { Headline } from "../lib/story";
import type { Position, Quote } from "../types/generated";

interface TickerTapeProps {
  holdings: Position[];
  indices: Quote[];
  headlines: Headline[];
}

interface TapeItem {
  key: string;
  ticker: string;
  price: number;
  dayPct: number;
  held: boolean;
}

function toItems(holdings: Position[], indices: Quote[]): TapeItem[] {
  return [
    ...holdings.map((h) => ({
      key: `h:${h.ticker}`,
      ticker: h.ticker,
      price: h.price,
      dayPct: h.day_pct,
      held: true,
    })),
    ...indices.map((q) => ({
      key: `i:${q.ticker}`,
      ticker: q.ticker,
      price: q.price,
      dayPct: q.day_pct,
      held: false,
    })),
  ];
}

function Quote_({ item }: { item: TapeItem }) {
  return (
    <span className="inline-flex items-baseline gap-1.5 whitespace-nowrap px-3">
      <span className={item.held ? "text-term-accent" : "text-term-muted"}>{item.ticker}</span>
      <span className="text-term-text">{item.price.toFixed(2)}</span>
      <span className={moveClass(item.dayPct)}>
        {caret(item.dayPct)} {pct(item.dayPct)}
      </span>
    </span>
  );
}

function HeadlineItem({ headline }: { headline: Headline }) {
  return (
    <span className="inline-flex items-baseline gap-2 whitespace-nowrap px-3">
      <span className="text-term-accent-dim">•</span>
      {headline.ticker ? <span className="text-term-accent">{headline.ticker}</span> : null}
      <span className="text-term-muted">{headline.text}</span>
    </span>
  );
}

/**
 * [1] Sticky ticker tape - holdings and indices with the day move, then the
 * Researcher's headlines.
 *
 * Held names are amber and indices are grey, so the book is distinguishable
 * from the market at a glance without a second row of labels.
 *
 * The marquee is a duplicated track translated by exactly -50%, which is what
 * makes the loop seamless; the duplicate is `aria-hidden` so a screen reader
 * hears each quote once. `prefers-reduced-motion` stops the animation (see
 * index.css) and the tape stays readable as a static, scrollable row.
 */
export function TickerTape({ holdings, indices, headlines }: TickerTapeProps) {
  const items = toItems(holdings, indices);

  if (items.length === 0 && headlines.length === 0) {
    return (
      <section
        aria-label="Ticker tape"
        className="border-b border-term-border bg-term-panel px-3 py-2 font-mono text-[11px] text-term-dim"
      >
        No quotes on record for this session.
      </section>
    );
  }

  const track = (
    <div className="flex shrink-0 items-baseline font-mono text-[12px]">
      {items.map((item) => (
        <Quote_ key={item.key} item={item} />
      ))}
      {headlines.map((headline, index) => (
        <HeadlineItem key={`n:${index}`} headline={headline} />
      ))}
    </div>
  );

  return (
    // A <section> with a name, not a bare <div>: the tape is the only content
    // that sits outside the panels, and without a landmark of its own it is
    // content belonging to no region at all - which axe flags and a screen
    // reader user experiences as a strip of quotes with no way back to it.
    <section
      aria-label="Ticker tape"
      className="group relative overflow-hidden border-b border-term-border bg-term-panel py-2"
    >
      <div className="animate-[tape_90s_linear_infinite] flex w-max group-hover:[animation-play-state:paused] motion-reduce:animate-none">
        {track}
        <div aria-hidden="true" className="flex">
          {track}
        </div>
      </div>
      <style>{`@keyframes tape { from { transform: translateX(0); } to { transform: translateX(-50%); } }`}</style>
    </section>
  );
}
