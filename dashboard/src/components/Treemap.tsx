import { useMemo } from "react";
import { caret, moveClass, pct } from "../lib/format";
import { squarify } from "../lib/treemap";
import type { Headline } from "../lib/story";
import type { Position, Quote } from "../types/generated";
import { Empty, Panel } from "./Panel";

const VIEW_W = 100;
const VIEW_H = 62;

/**
 * Tile colour: green up, red down, along the one axis the palette reserves for
 * money. Opacity carries magnitude so a 0.2% day and a 4% day do not look the
 * same, and the floor of 0.12 keeps a flat name visible rather than invisible.
 */
function tileFill(dayPct: number | null): { fill: string; opacity: number } {
  if (typeof dayPct !== "number" || !Number.isFinite(dayPct)) {
    return { fill: "var(--color-term-raised)", opacity: 1 };
  }
  const magnitude = Math.min(Math.abs(dayPct) / 3, 1);
  return {
    fill: dayPct >= 0 ? "var(--color-up)" : "var(--color-down)",
    opacity: 0.12 + magnitude * 0.5,
  };
}

interface TreemapProps {
  holdings: Position[];
  /** Names on the desk's radar that the book does not own. */
  watchlist: Headline[];
  indices: Quote[];
}

/**
 * [7] Market treemap - the book, sized by weight and coloured by the day move.
 *
 * The watchlist is deliberately NOT in the treemap. PLAN.md asks for "holdings
 * + watchlist, sized by weight", and a name the firm does not own has no
 * weight: it would need an invented area, which is the one thing a weight map
 * must not contain. The desk's candidates are listed underneath instead, with
 * a quote where the Analyst has one, so they are visible without pretending to
 * be positions.
 */
export function Treemap({ holdings, watchlist, indices }: TreemapProps) {
  const rects = useMemo(
    () =>
      squarify(
        holdings.map((holding) => ({ key: holding.ticker, value: holding.weight_pct })),
        VIEW_W,
        VIEW_H,
      ),
    [holdings],
  );

  const byTicker = new Map(holdings.map((holding) => [holding.ticker, holding]));
  const held = new Set(holdings.map((holding) => holding.ticker));
  const quotes = new Map(indices.map((quote) => [quote.ticker, quote]));

  const candidates = watchlist
    .map((headline) => headline.ticker)
    .filter((ticker): ticker is string => Boolean(ticker) && !held.has(ticker!))
    .filter((ticker, index, all) => all.indexOf(ticker) === index)
    .slice(0, 8);

  return (
    <Panel
      label="Book"
      meta={`${holdings.length} position${holdings.length === 1 ? "" : "s"} · sized by weight`}
      bodyClassName="flex flex-col"
    >
      {rects.length === 0 ? (
        <Empty reason="No weighted positions. An all-cash book has nothing to map — that is a state the firm starts in and can return to." />
      ) : (
        <svg
          viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
          preserveAspectRatio="none"
          className="h-56 w-full"
          role="img"
          aria-label={`Treemap of ${rects.length} position${rects.length === 1 ? "" : "s"} sized by portfolio weight and coloured by day move`}
        >
          {rects.map((rect) => {
            const holding = byTicker.get(rect.key);
            const { fill, opacity } = tileFill(holding?.day_pct ?? null);
            // Below roughly this size the label collides with the tile edge;
            // the ticker is still in the aria-label and the title tooltip.
            const roomy = rect.w > 13 && rect.h > 9;
            return (
              <g key={rect.key}>
                <title>
                  {rect.key} · {holding ? pct(holding.weight_pct, { signed: false }) : "—"} of the
                  book · {pct(holding?.day_pct)} today
                </title>
                <rect
                  x={rect.x}
                  y={rect.y}
                  width={rect.w}
                  height={rect.h}
                  fill={fill}
                  fillOpacity={opacity}
                  stroke="var(--color-term-panel)"
                  strokeWidth="0.5"
                />
                {roomy ? (
                  <>
                    <text
                      x={rect.x + 1.6}
                      y={rect.y + 5}
                      fill="var(--color-term-text)"
                      fontSize="3.6"
                      fontFamily="var(--font-mono)"
                    >
                      {rect.key}
                    </text>
                    <text
                      x={rect.x + 1.6}
                      y={rect.y + 9.4}
                      fill="var(--color-term-text)"
                      fillOpacity="0.7"
                      fontSize="2.8"
                      fontFamily="var(--font-mono)"
                    >
                      {pct(holding?.weight_pct, { signed: false, digits: 1 })}
                    </text>
                  </>
                ) : null}
              </g>
            );
          })}
        </svg>
      )}

      <div className="border-t border-term-border px-3 py-2">
        <h3 className="term-label">Watchlist</h3>
        {candidates.length === 0 ? (
          <p className="mt-1 font-mono text-[10px] leading-relaxed text-term-dim">
            No names on the radar that the book does not already own. The desk's candidates come
            from the latest briefing, so a close session usually shows none.
          </p>
        ) : (
          <div className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 font-mono text-[11px]">
            {candidates.map((ticker) => {
              const quote = quotes.get(ticker);
              return (
                <span key={ticker} className="whitespace-nowrap">
                  <span className="text-term-accent">{ticker}</span>{" "}
                  {quote ? (
                    <span className={moveClass(quote.day_pct)}>
                      {caret(quote.day_pct)} {pct(quote.day_pct)}
                    </span>
                  ) : (
                    <span className="text-term-dim">no quote</span>
                  )}
                </span>
              );
            })}
          </div>
        )}
      </div>
    </Panel>
  );
}
