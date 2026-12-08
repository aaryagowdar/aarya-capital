import type { Journal, PlaybookHistoryEntry, WeeklyReport } from "../types/strategy";

/**
 * "Is it learning?" - one row per Saturday review, oldest first.
 *
 * Two files describe each week, and neither is complete on its own:
 * `data/weekly/<date>.json` has the week's return vs SPY, the sleeve split
 * before and after Python's clamp, and whether the playbook was kept;
 * `data/strategy/history/<date>.json` has the changes and their reasons.
 * They are joined on the date. Display only: every number is a file's own.
 */
export const SLEEVES = ["core", "dividend", "safe", "tactical", "speculative"] as const;
export type Sleeve = (typeof SLEEVES)[number];

export type ReviewStatus = "accepted" | "rejected" | "no_review" | "skipped" | "unknown";

export interface Tally {
  worked: number;
  failed: number;
  inconclusive: number;
  open: number;
}

export interface TimelineWeek {
  date: string;
  status: ReviewStatus;
  version: number | null;
  author: string | null;
  /** The split in force after this review (after Python's clamp). */
  targets: Record<Sleeve, number | null>;
  /** After minus before, per sleeve; 0 when unchanged or unknown. */
  deltas: Record<Sleeve, number>;
  changes: { change: string; reason: string }[];
  excessPct: number | null;
  returnPct: number | null;
  spyPct: number | null;
  switchArmed: boolean;
  /** Journal verdicts closed on or before this date, cumulative. */
  tally: Tally;
}

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

/** Journal verdicts closed on or before `date` (all of them when omitted). */
export function tallyJournal(journal: Journal | null | undefined, date?: string): Tally {
  const t: Tally = { worked: 0, failed: 0, inconclusive: 0, open: 0 };
  for (const e of journal?.entries ?? []) {
    if (date && e.opened && e.opened > date) continue; // not written yet on that date
    const decided = e.status && e.status !== "open";
    // An undated verdict counts as decided whenever it is asked about.
    const decidedBy = decided && (!date || !e.closed || e.closed <= date);
    if (decidedBy) t[e.status as Exclude<typeof e.status, "open" | undefined>] += 1;
    else t.open += 1;
  }
  return t;
}

export function buildTimeline(
  reports: readonly WeeklyReport[] | null | undefined,
  history: readonly PlaybookHistoryEntry[] | null | undefined,
  journal?: Journal | null,
): TimelineWeek[] {
  const byDate = new Map<string, { report?: WeeklyReport; entry?: PlaybookHistoryEntry }>();
  for (const r of reports ?? []) if (r?.date) byDate.set(r.date, { ...byDate.get(r.date), report: r });
  for (const h of history ?? []) if (h?.date) byDate.set(h.date, { ...byDate.get(h.date), entry: h });

  return [...byDate.keys()].sort().map((date) => {
    const { report, entry } = byDate.get(date)!;
    const status: ReviewStatus =
      report?.playbook?.status ?? (entry ? (entry.accepted ? "accepted" : "rejected") : "unknown");
    const after = report?.allocation?.after;
    const before = report?.allocation?.before;
    const targets = {} as Record<Sleeve, number | null>;
    const deltas = {} as Record<Sleeve, number>;
    for (const s of SLEEVES) {
      // A rejected playbook's own split never took effect, so only the
      // report's clamped `after` (or an accepted entry's split) is a target.
      const fromEntry = entry?.accepted ? num(entry.playbook?.allocation?.[s]?.target_pct) : null;
      const t = num(after?.[s]) ?? fromEntry;
      const b = num(before?.[s]);
      targets[s] = t;
      deltas[s] = status === "accepted" && t !== null && b !== null ? Math.round((t - b) * 10) / 10 : 0;
    }
    const week = report?.scorecard?.firm?.week;
    return {
      date,
      status,
      version: num(report?.playbook?.version) ?? num(entry?.playbook?.version),
      author: report?.playbook?.served_by ?? entry?.author ?? null,
      targets,
      deltas,
      changes: (entry?.playbook?.changes ?? []).filter((c) => c && c.change),
      excessPct: num(week?.excess_pct),
      returnPct: num(week?.return_pct),
      spyPct: num(week?.spy_return_pct),
      switchArmed: Boolean(report?.switch?.armed),
      tally: tallyJournal(journal, date),
    };
  });
}
