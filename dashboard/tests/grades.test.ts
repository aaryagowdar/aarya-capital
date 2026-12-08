import { describe, expect, it } from "vitest";
import { gradePoints, reportCardHistory } from "../src/lib/grades";
import { fullSession, message, transcript } from "./factories";

describe("gradePoints", () => {
  it("maps the thirteen letters onto a 0-4.3 scale", () => {
    expect(gradePoints("A+")).toBe(4.3);
    expect(gradePoints("B")).toBe(3.0);
    expect(gradePoints("F")).toBe(0);
  });

  it("keeps A+, A and A- apart", () => {
    // Auto-scaling a sparkline over three grades that share a y-value hides
    // exactly the movement it is drawn to show.
    expect(gradePoints("A+")).toBeGreaterThan(gradePoints("A")!);
    expect(gradePoints("A")).toBeGreaterThan(gradePoints("A-")!);
  });

  it("returns null for anything that is not a grade", () => {
    expect(gradePoints("E")).toBeNull();
    expect(gradePoints("")).toBeNull();
    expect(gradePoints(null)).toBeNull();
    expect(gradePoints(undefined)).toBeNull();
  });

  it("does not read F as zero-the-number when asked for a missing grade", () => {
    // `gradePoints("F")` is 0 and `gradePoints(null)` is null. A caller that
    // treated them alike would plot an ungraded session as a failing one.
    expect(gradePoints("F")).not.toBeNull();
    expect(gradePoints(null)).toBeNull();
  });
});

describe("reportCardHistory", () => {
  const close = (id: string, grades: Record<string, string>) =>
    fullSession(id, 100_000, { grades });

  it("returns cards oldest first, which is the order a curve is read in", () => {
    const history = reportCardHistory([
      close("2026-08-20-close", { cio: "A" }),
      close("2026-08-19-close", { cio: "B" }),
      close("2026-08-14-close", { cio: "C" }),
    ]);
    expect(history.map((card) => card.sessionId)).toEqual([
      "2026-08-14-close",
      "2026-08-19-close",
      "2026-08-20-close",
    ]);
  });

  it("averages the seats the Grader actually scored", () => {
    const [card] = reportCardHistory([
      close("2026-08-20-close", { cio: "B+", challenger: "A-", risk: "A", researcher: "B" }),
    ]);
    // 3.3 + 3.7 + 4.0 + 3.0 = 14.0 over four seats.
    expect(card!.average).toBeCloseTo(3.5, 6);
    expect(card!.grades).toEqual({ cio: "B+", challenger: "A-", risk: "A", researcher: "B" });
  });

  it("skips a session where the Grader failed rather than scoring it an F", () => {
    // Both of the firm's live close sessions to date are exactly this: the
    // Grader truncated at max_tokens and filed a warning instead of a card.
    const failed = transcript({
      session_id: "2026-08-20-close",
      date: "2026-08-20",
      session: "close",
      messages: [
        message({
          seq: 0,
          agent: "grader",
          role: "warning",
          body: "grader failed: failed after retry: max_tokens",
        }),
      ],
    });
    const history = reportCardHistory([failed, close("2026-08-19-close", { cio: "B" })]);
    expect(history).toHaveLength(1);
    expect(history[0]!.sessionId).toBe("2026-08-19-close");
  });

  it("reads report cards only off a report_card message", () => {
    // The role is the contract, not the agent name. A Grader that files a
    // warning or a note is not issuing grades, and a payload that happens to
    // carry a `report_cards` key on some other role would otherwise be plotted
    // as if the firm had been graded that session.
    const misfiled = transcript({
      session_id: "2026-08-20-close",
      date: "2026-08-20",
      session: "close",
      messages: [
        message({
          seq: 0,
          agent: "grader",
          role: "warning",
          body: "grader failed after retry",
          payload: { report_cards: { cio: "F" } },
        }),
      ],
    });
    expect(reportCardHistory([misfiled])).toEqual([]);
  });

  it("ignores an open session, which has no report card at all", () => {
    expect(reportCardHistory([fullSession("2026-08-20-open", 100_000)])).toEqual([]);
  });

  it("keeps a card whose letters are unreadable, but reports no average", () => {
    const odd = fullSession("2026-08-20-close", 100_000, { grades: { cio: "excellent" } });
    const [card] = reportCardHistory([odd]);
    expect(card!.grades).toEqual({ cio: "excellent" });
    expect(card!.average).toBeNull();
  });
});
