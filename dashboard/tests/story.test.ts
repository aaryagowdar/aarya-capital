import { describe, expect, it } from "vitest";
import { newestFirst, resolveTopStory, tapeHeadlines } from "../src/lib/story";
import { fixture, fullSession, transcript } from "./factories";

describe("resolveTopStory", () => {
  it("uses the aggregate's own story and marks it current", () => {
    const story = resolveTopStory(fixture("dashboard_golden"), []);
    expect(story.headline).toMatch(/Oil Surges/);
    expect(story.current).toBe(true);
    expect(story.sessionId).toBe("2026-08-20-close");
  });

  it("carries the morning's story into the afternoon and says where it came from", () => {
    // The Researcher runs at the open only, so `top_story` is empty in every
    // close-session aggregate. That is by design, not a fault - but a blank
    // hero would read as "nothing happened today".
    const closeAggregate = { ...fixture("dashboard_golden") };
    closeAggregate.top_story = { headline: "", subline: "" };

    const story = resolveTopStory(closeAggregate, [fullSession("2026-08-20-open")]);
    expect(story.headline).toMatch(/Oil Surges/);
    expect(story.current).toBe(false);
    expect(story.sessionId).toBe("2026-08-20-open");
  });

  it("prefers the newest briefing when several sessions have one", () => {
    const closeAggregate = { ...fixture("dashboard_golden") };
    closeAggregate.top_story = { headline: "", subline: "" };

    const older = fullSession("2026-08-18-open");
    const briefing = older.messages.find((m) => m.agent === "researcher")!;
    (briefing.payload as { top_story: { headline: string } }).top_story.headline = "Stale news";

    const story = resolveTopStory(closeAggregate, [older, fullSession("2026-08-20-open")]);
    expect(story.headline).toMatch(/Oil Surges/);
  });

  it("returns an empty story when nothing on record has one", () => {
    const story = resolveTopStory(fixture("dashboard_degenerate"), [
      transcript({ session_id: "2026-08-13-open" }),
    ]);
    expect(story).toEqual({ headline: "", subline: "", sessionId: null, current: false });
  });
});

describe("tapeHeadlines", () => {
  it("takes the top story and every sourced candidate catalyst", () => {
    const headlines = tapeHeadlines([fullSession("2026-08-20-open")]);
    expect(headlines[0]).toEqual({ ticker: null, text: expect.stringMatching(/Oil Surges/) });
    expect(headlines.map((h) => h.ticker)).toContain("XLE");
    expect(headlines.map((h) => h.ticker)).toContain("TSM");
  });

  it("is empty when no session carries a briefing", () => {
    expect(tapeHeadlines([transcript({ session_id: "2026-08-13-open" })])).toEqual([]);
  });

  it("caps the tape", () => {
    expect(tapeHeadlines([fullSession("2026-08-20-open")], 2)).toHaveLength(2);
  });
});

describe("newestFirst", () => {
  it("ranks the afternoon above the morning of the same day", () => {
    // `close` sorts before `open` lexically, so a plain reverse sort gets this
    // backwards and carries a stale story forward over a fresher one.
    const ordered = newestFirst([
      transcript({ session_id: "2026-08-20-open" }),
      transcript({ session_id: "2026-08-20-close" }),
      transcript({ session_id: "2026-08-21-open" }),
    ]);
    expect(ordered.map((t) => t.session_id)).toEqual([
      "2026-08-21-open",
      "2026-08-20-close",
      "2026-08-20-open",
    ]);
  });
});
