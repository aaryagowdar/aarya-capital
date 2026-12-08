import { newestFirst } from "./story";
import type { SessionTranscript } from "../types/generated";

/**
 * Report-card history, for the sparkline in the performance row.
 *
 * `dashboard.json` carries each agent's *latest* grade and nothing else, so a
 * history has to come from the transcripts, where every Grader report card the
 * firm has ever issued is recorded verbatim. Nothing is graded here - the
 * letters are the Grader's, and the only arithmetic is turning them into a
 * plottable number.
 */

/** The thirteen letters `schemas/grader.json` allows, best first. */
export const GRADE_SCALE = [
  "A+", "A", "A-",
  "B+", "B", "B-",
  "C+", "C", "C-",
  "D+", "D", "D-",
  "F",
] as const;

export type Grade = (typeof GRADE_SCALE)[number];

/**
 * Letters to a 0-4.3 GPA, the scale everybody already reads without a legend.
 *
 * A+ is 4.3 rather than 4.0 so the top of the scale is not flat: the Grader
 * hands out A and A- routinely, and a curve where three distinct grades share
 * one y-value would hide exactly the movement the sparkline exists to show.
 */
const POINTS: Record<Grade, number> = {
  "A+": 4.3, A: 4.0, "A-": 3.7,
  "B+": 3.3, B: 3.0, "B-": 2.7,
  "C+": 2.3, C: 2.0, "C-": 1.7,
  "D+": 1.3, D: 1.0, "D-": 0.7,
  F: 0.0,
};

export const GRADE_MIN = 0;
export const GRADE_MAX = 4.3;

/** Null for anything that is not one of the thirteen letters. */
export function gradePoints(grade: string | null | undefined): number | null {
  if (typeof grade !== "string") return null;
  const points = POINTS[grade.trim().toUpperCase() as Grade];
  return typeof points === "number" ? points : null;
}

/** Below this many graded sessions the report cards say nothing. Phase spec. */
export const MEANINGFUL_SESSIONS = 10;

export interface ReportCard {
  sessionId: string;
  date: string;
  /** Exactly what the Grader emitted: seat -> letter. */
  grades: Record<string, string>;
  /** Mean GPA across the seats it graded. Null if none were readable. */
  average: number | null;
}

function cardFrom(transcript: SessionTranscript): ReportCard | null {
  const message = transcript.messages?.find(
    (m) => m.agent === "grader" && m.role === "report_card",
  );
  const payload = message?.payload;
  if (!payload || typeof payload !== "object") return null;

  const raw = (payload as { report_cards?: unknown }).report_cards;
  if (!raw || typeof raw !== "object") return null;

  const grades: Record<string, string> = {};
  const points: number[] = [];
  for (const [seat, value] of Object.entries(raw as Record<string, unknown>)) {
    if (typeof value !== "string") continue;
    grades[seat] = value;
    const gpa = gradePoints(value);
    if (gpa !== null) points.push(gpa);
  }
  if (Object.keys(grades).length === 0) return null;

  return {
    sessionId: transcript.session_id,
    date: transcript.date,
    grades,
    average: points.length === 0 ? null : points.reduce((a, b) => a + b, 0) / points.length,
  };
}

/**
 * Every report card on record, oldest first - the order a curve is read in.
 *
 * A session where the Grader failed contributes nothing rather than a gap or a
 * zero. Both of the firm's live close sessions to date are exactly that (the
 * Grader truncated at `max_tokens`), and plotting those as an F would accuse
 * the desk of bad decisions on the strength of an API error.
 */
export function reportCardHistory(transcripts: readonly SessionTranscript[]): ReportCard[] {
  return newestFirst(transcripts)
    .map(cardFrom)
    .filter((card): card is ReportCard => card !== null)
    .reverse();
}
