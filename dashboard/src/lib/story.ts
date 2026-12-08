import type { DashboardAggregate, SessionTranscript } from "../types/generated";

export interface TopStory {
  headline: string;
  subline: string;
  /** Which session wrote it. Null when nothing on record has one. */
  sessionId: string | null;
  /** False when it was carried forward from an earlier session. */
  current: boolean;
}

interface ResearcherPayload {
  top_story?: { headline?: unknown; subline?: unknown };
  market_summary?: unknown;
  candidates?: unknown;
}

function researcherPayload(transcript: SessionTranscript): ResearcherPayload | null {
  const message = transcript.messages?.find(
    (m) => m.agent === "researcher" && m.role === "briefing",
  );
  const payload = message?.payload;
  return payload && typeof payload === "object" ? (payload as ResearcherPayload) : null;
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

/**
 * The hero headline, with the reason it might not be this session's.
 *
 * `dashboard.json`'s `top_story` is empty every single afternoon, and that is
 * by design rather than a fault: the Researcher runs at the open only, so the
 * close session has no story of its own and `bot/main.py` writes empty strings.
 * Rendering that as a blank hero would read as "nothing happened today", which
 * is the failure LESSONS calls out for every fail-open path - a silent gap is
 * indistinguishable from a confident empty answer. So the most recent story on
 * record is carried forward and stamped with the session that wrote it.
 */
export function resolveTopStory(
  dashboard: DashboardAggregate,
  transcripts: readonly SessionTranscript[],
): TopStory {
  const headline = text(dashboard.top_story?.headline);
  if (headline) {
    return {
      headline,
      subline: text(dashboard.top_story?.subline),
      sessionId: dashboard.session_id,
      current: true,
    };
  }

  for (const transcript of newestFirst(transcripts)) {
    const story = researcherPayload(transcript)?.top_story;
    const carried = text(story?.headline);
    if (carried) {
      return {
        headline: carried,
        subline: text(story?.subline),
        sessionId: transcript.session_id,
        current: transcript.session_id === dashboard.session_id,
      };
    }
  }

  return { headline: "", subline: "", sessionId: null, current: false };
}

export interface Headline {
  ticker: string | null;
  text: string;
}

/**
 * Headlines for the ticker tape, taken from the most recent briefing that has
 * one. Every line is something the Researcher actually wrote and sourced -
 * nothing here is synthesized from prices.
 */
export function tapeHeadlines(transcripts: readonly SessionTranscript[], limit = 8): Headline[] {
  for (const transcript of newestFirst(transcripts)) {
    const payload = researcherPayload(transcript);
    if (!payload) continue;

    const out: Headline[] = [];
    const story = text(payload.top_story?.headline);
    if (story) out.push({ ticker: null, text: story });

    if (Array.isArray(payload.candidates)) {
      for (const raw of payload.candidates) {
        if (!raw || typeof raw !== "object") continue;
        const candidate = raw as { ticker?: unknown; catalyst?: unknown };
        const catalyst = text(candidate.catalyst);
        if (catalyst) out.push({ ticker: text(candidate.ticker) || null, text: catalyst });
      }
    }
    if (out.length > 0) return out.slice(0, limit);
  }
  return [];
}

/**
 * Transcripts sorted newest first by session id. `close` sorts before `open`
 * lexically, so a plain reverse sort would rank a morning above the afternoon
 * of the same day and carry a stale story forward over a fresher one.
 */
export function newestFirst(
  transcripts: readonly SessionTranscript[],
): SessionTranscript[] {
  return [...transcripts].sort((a, b) => {
    const dateA = (a.session_id ?? "").slice(0, 10);
    const dateB = (b.session_id ?? "").slice(0, 10);
    if (dateA !== dateB) return dateA < dateB ? 1 : -1;
    const rank = (id: string) => (id.endsWith("-close") ? 1 : 0);
    return rank(b.session_id ?? "") - rank(a.session_id ?? "");
  });
}
