import { DASH, moveClass, pct, qty, shortDate, usd } from "../lib/format";
import type { Trade } from "../types/generated";
import { Empty, Panel } from "./Panel";

const MAX_ROWS = 30;

/** Most recent first. `recent_trades` arrives oldest-first from the Scribe. */
function newestFirst(trades: readonly Trade[]): Trade[] {
  const rank = (trade: Trade) => `${trade.date}-${trade.session === "close" ? 1 : 0}`;
  return [...trades].sort((a, b) => (rank(a) < rank(b) ? 1 : rank(a) > rank(b) ? -1 : 0));
}

function ActionChip({ action }: { action: Trade["action"] }) {
  const buy = action === "BUY";
  return (
    <span
      className={[
        "inline-block w-11 rounded-xs border px-1 py-px text-center text-[10px] tracking-wide",
        buy
          ? "border-up/40 bg-up/10 text-up"
          : "border-down/40 bg-down/10 text-down",
      ].join(" ")}
    >
      {action}
    </span>
  );
}

/**
 * [8, partial] The blotter - the recent ~30 trades, scrollable.
 *
 * `fill_price` and `slippage_pct` are null when the fill poll timed out after
 * ten attempts. The schema is explicit that this is not an error, so both
 * render as a dash: an unfilled order and a zero-slippage fill are different
 * events and must not look alike.
 */
export function Blotter({ trades }: { trades: Trade[] }) {
  const rows = newestFirst(trades).slice(0, MAX_ROWS);

  return (
    <Panel
      label="Blotter"
      meta={`${rows.length} of ${trades.length}`}
      bodyClassName="term-scroll overflow-auto"
      className="max-h-[26rem]"
    >
      {rows.length === 0 ? (
        <Empty reason="No trades on record. The firm can legitimately sit out a session — a CIO that proposes nothing is a decision, not a failure." />
      ) : (
        <table className="w-full border-collapse font-mono text-[11px]">
          <thead className="sticky top-0 z-10 bg-term-panel text-term-dim">
            <tr className="border-b border-term-border text-left">
              <th className="px-3 py-1.5 font-normal">Date</th>
              <th className="px-2 py-1.5 font-normal">Ticker</th>
              <th className="px-2 py-1.5 font-normal">Action</th>
              <th className="px-2 py-1.5 text-right font-normal">Qty</th>
              <th className="px-2 py-1.5 text-right font-normal">Intended</th>
              <th className="px-2 py-1.5 text-right font-normal">Fill</th>
              <th className="px-2 py-1.5 text-right font-normal">Slip</th>
              <th className="px-2 py-1.5 text-right font-normal">Conv</th>
              <th className="px-3 py-1.5 text-right font-normal">P/L</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((trade, index) => (
              <tr
                key={`${trade.date}-${trade.session}-${trade.ticker}-${trade.action}-${index}`}
                className="border-b border-term-border/50 last:border-b-0 hover:bg-term-raised"
                title={trade.thesis ?? undefined}
              >
                <td className="whitespace-nowrap px-3 py-1.5 text-term-muted">
                  {shortDate(trade.date)}
                  <span className="ml-1.5 text-term-dim">{trade.session === "close" ? "pm" : "am"}</span>
                </td>
                <td className="px-2 py-1.5 text-term-accent">{trade.ticker}</td>
                <td className="px-2 py-1.5">
                  <ActionChip action={trade.action} />
                </td>
                <td className="px-2 py-1.5 text-right text-term-text">{qty(trade.qty)}</td>
                <td className="px-2 py-1.5 text-right text-term-muted">{usd(trade.intended_price)}</td>
                <td className="px-2 py-1.5 text-right text-term-text">{usd(trade.fill_price)}</td>
                <td className={`px-2 py-1.5 text-right ${moveClass(trade.slippage_pct)}`}>
                  {pct(trade.slippage_pct)}
                </td>
                <td className="px-2 py-1.5 text-right text-term-muted">
                  {trade.conviction ?? DASH}
                </td>
                <td className={`px-3 py-1.5 text-right ${moveClass(trade.realized_pl_pct)}`}>
                  {pct(trade.realized_pl_pct)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}
