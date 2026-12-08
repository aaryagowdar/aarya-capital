/**
 * Number and date formatting.
 *
 * One rule runs through all of it: a missing value renders as an em dash, never
 * as zero. `fill_price` is null when the poll timed out and `win_rate` is null
 * until something has been realized - both are "we do not know", and a 0.00
 * would state something the firm never said. Same discipline the Python side
 * applies to drawdown (see `bot/agents/risk.py`).
 */

export const DASH = "—";

const USD = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const USD_COMPACT = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});

/** Session API costs run to fractions of a cent; $0.18 hides the difference
 *  between a normal session and one that retried a Sonnet call twice. */
const USD_PRECISE = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 4,
  maximumFractionDigits: 4,
});

const QTY = new Intl.NumberFormat("en-US", { maximumFractionDigits: 4 });

export function isNum(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function usd(value: number | null | undefined): string {
  return isNum(value) ? USD.format(value) : DASH;
}

export function usdCompact(value: number | null | undefined): string {
  return isNum(value) ? USD_COMPACT.format(value) : DASH;
}

export function usdPrecise(value: number | null | undefined): string {
  return isNum(value) ? USD_PRECISE.format(value) : DASH;
}

export function qty(value: number | null | undefined): string {
  return isNum(value) ? QTY.format(value) : DASH;
}

/** Signed percentage, e.g. `+0.37%`. `signed: false` for weights and cash. */
export function pct(
  value: number | null | undefined,
  { digits = 2, signed = true }: { digits?: number; signed?: boolean } = {},
): string {
  if (!isNum(value)) return DASH;
  const sign = signed && value > 0 ? "+" : "";
  return `${sign}${value.toFixed(digits)}%`;
}

/** `1` up, `-1` down, `0` flat, `null` unknown - drives colour and the caret. */
export function direction(value: number | null | undefined): 1 | -1 | 0 | null {
  if (!isNum(value)) return null;
  if (value > 0) return 1;
  if (value < 0) return -1;
  return 0;
}

export function moveClass(value: number | null | undefined): string {
  switch (direction(value)) {
    case 1:
      return "text-up";
    case -1:
      return "text-down";
    case 0:
      return "text-flat";
    default:
      return "text-term-dim";
  }
}

export function caret(value: number | null | undefined): string {
  switch (direction(value)) {
    case 1:
      return "▲";
    case -1:
      return "▼";
    case 0:
      return "▬";
    default:
      return "";
  }
}

/** `2026-08-20-close` -> `{ date, session }`. Tolerates an unexpected shape. */
export function splitSessionId(sessionId: string): { date: string; session: string } {
  const match = /^(\d{4}-\d{2}-\d{2})-(.+)$/.exec(sessionId);
  return match ? { date: match[1]!, session: match[2]! } : { date: sessionId, session: "" };
}

/** `2026-08-20` -> `Thu 20 Aug`. Parsed as UTC so the label never slips a day. */
export function shortDate(isoDate: string): string {
  const parsed = new Date(`${isoDate.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return isoDate;
  return parsed.toLocaleDateString("en-GB", {
    weekday: "short",
    day: "2-digit",
    month: "short",
    timeZone: "UTC",
  });
}

/**
 * Wall-clock time of a message, in New York - the firm's own clock.
 *
 * Transcript timestamps are UTC (`bot/` is UTC everywhere). Rendering them in
 * the reader's local zone would put a 09:35 ET open session at 14:35 for a
 * European reader, which reads as an afternoon meeting.
 */
export function clockET(isoTimestamp: string): string {
  const parsed = new Date(isoTimestamp);
  if (Number.isNaN(parsed.getTime())) return DASH;
  return parsed.toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "America/New_York",
    hour12: false,
  });
}

export function dateOnly(isoTimestamp: string): string {
  const parsed = new Date(isoTimestamp);
  if (Number.isNaN(parsed.getTime())) return isoTimestamp.slice(0, 10);
  return parsed.toISOString().slice(0, 10);
}
