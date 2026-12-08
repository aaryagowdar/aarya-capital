import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "../src/App";
import { fixture, fullSession, stubFetch, theses, thesis, transcript } from "./factories";

/**
 * The phase gate's smoke test: the terminal must render against BOTH fixtures.
 *
 * A dashboard that only works on the happy fixture is the exact failure this
 * exists to prevent - the firm's first weeks look like `dashboard_degenerate`,
 * not like `dashboard_golden`, so the empty case is the *common* case at the
 * moment the terminal is most likely to be looked at.
 */

const GOLDEN_SESSIONS = ["2026-08-20-close", "2026-08-20-open", "2026-08-19-close"];

/**
 * Three sessions, with SPY moving under the book: 700 -> 710 -> 714 is +2.0%
 * while the book runs 106,402.90 -> 107,681.14 -> 107,283.51, +0.83%. The
 * benchmark panel therefore has a real, checkable negative alpha to render
 * rather than two flat lines.
 */
function goldenTranscripts() {
  return {
    "2026-08-20-close": fullSession("2026-08-20-close", 107283.51, { spyPrice: 714 }),
    "2026-08-20-open": fullSession("2026-08-20-open", 107681.14, { spyPrice: 710 }),
    "2026-08-19-close": fullSession("2026-08-19-close", 106402.9, { spyPrice: 700 }),
  };
}

async function renderGolden(extra: { theses?: ReturnType<typeof theses> } = {}) {
  stubFetch({
    dashboard: fixture("dashboard_golden"),
    sessions: GOLDEN_SESSIONS,
    transcripts: goldenTranscripts(),
    ...extra,
  });
  render(<App />);
  return screen.findByRole("heading", { name: /aarya capital/i });
}

describe("dashboard_golden", () => {
  it("renders the masthead once the data is read", async () => {
    await renderGolden();
    // Scoped to the masthead itself: "close session" also appears in the
    // treemap's watchlist note, and an unscoped match breaks on unrelated copy.
    const masthead = screen.getByRole("heading", { name: /aarya capital/i }).closest("header")!;
    expect(within(masthead).getByText(/close session/i)).toBeInTheDocument();
  });

  it("renders a non-empty Firm Chat", async () => {
    await renderGolden();
    const chat = screen.getByRole("region", { name: /firm chat/i });

    // Every seat that spoke is named, in the order they spoke.
    for (const seat of ["Analyst", "Research", "The Boss", "Challenger", "Risk", "Compliance", "Trader"]) {
      expect(within(chat).getAllByText(seat).length).toBeGreaterThan(0);
    }
    // Nine, not eight: the Grader sits at the close and files a report card.
    expect(within(chat).getByText(/9 messages/)).toBeInTheDocument();
    expect(within(chat).getAllByText("JSON").length).toBeGreaterThan(0);
  });

  it("renders a non-empty equity curve from the schema's own series", async () => {
    await renderGolden();
    const equity = screen.getByRole("region", { name: /^equity$/i });
    expect(within(equity).getByRole("img", { name: /equity curve, 13 points/i })).toBeInTheDocument();
    expect(within(equity).getByText("$107,283.51")).toBeInTheDocument();
    expect(within(equity).getByText(/CASH 4\.4%/)).toBeInTheDocument();
    // The real series is present, so nothing is derived and nothing says so.
    expect(within(equity).queryByText("DERIVED")).not.toBeInTheDocument();
  });

  it("renders a non-empty blotter, with unfilled orders as a dash", async () => {
    await renderGolden();
    const blotter = screen.getByRole("region", { name: /blotter/i });
    const rows = within(blotter).getAllByRole("row");
    expect(rows.length).toBe(13); // 12 trades + the header
    expect(within(blotter).getAllByText("BUY").length).toBeGreaterThan(0);
    expect(within(blotter).getAllByText("SELL").length).toBeGreaterThan(0);
    // TSM 2026-08-20 has fill_price: null - it must not read as $0.00.
    expect(within(blotter).getAllByText("—").length).toBeGreaterThan(0);
    expect(within(blotter).queryByText("$0.00")).not.toBeInTheDocument();
    // Same rule on the percent columns: `slippage_pct` is null when the fill
    // poll timed out and `realized_pl_pct` is null on every open position.
    // A 0.00% there would report a flat trade the firm never closed.
    expect(within(blotter).queryByText("0.00%")).not.toBeInTheDocument();
    expect(within(blotter).queryByText("+0.00%")).not.toBeInTheDocument();
  });

  it("renders the Top Story hero and the ticker tape", async () => {
    await renderGolden();
    expect(
      screen.getByRole("heading", { name: /oil surges past four-week high/i }),
    ).toBeInTheDocument();
    // Holdings and indices both reach the tape.
    expect(screen.getAllByText("GILD").length).toBeGreaterThan(0);
    expect(screen.getAllByText("SPY").length).toBeGreaterThan(0);
  });

  it("switches sessions from the picker", async () => {
    await renderGolden();
    const picker = screen.getByLabelText("Session");
    expect(picker).toHaveValue("2026-08-20-close");

    await userEvent.selectOptions(picker, "2026-08-19-close");
    expect(picker).toHaveValue("2026-08-19-close");
    const chat = screen.getByRole("region", { name: /firm chat/i });
    expect(within(chat).getByText(/9 messages/)).toBeInTheDocument();
  });

  it("renders the SPY benchmark on the same window as the equity curve", async () => {
    await renderGolden();
    const bench = screen.getByRole("region", { name: /vs spy/i });

    await userEvent.click(
      within(screen.getByRole("region", { name: /^equity$/i })).getByRole("button", { name: "1W" }),
    );

    // Over 1W the book's own portfolio-history runs 105,215.61 -> 105,530.96,
    // +0.30%, while SPY runs 700 -> 714, +2.00%. Alpha is the difference,
    // stated in points, and the panel must not round it away or drop the sign.
    expect(within(bench).getByRole("img", { name: /book against spy over 1W/i })).toBeInTheDocument();
    expect(within(bench).getByText(/\+0\.30%/)).toBeInTheDocument();
    expect(within(bench).getByText(/\+2\.00%/)).toBeInTheDocument();
    expect(within(bench).getByText("-1.70% pts")).toBeInTheDocument();
    // The book's side is the real Alpaca series here; SPY's never is, so the
    // panel still has to say the comparison is part-derived.
    expect(within(bench).getByText("DERIVED")).toBeInTheDocument();
    expect(within(bench).getByText(/SPY from 3 session quotes/)).toBeInTheDocument();
  });

  it("moves the equity curve and the benchmark together", async () => {
    await renderGolden();
    const equity = screen.getByRole("region", { name: /^equity$/i });
    const bench = screen.getByRole("region", { name: /vs spy/i });

    await userEvent.click(within(equity).getByRole("button", { name: "1M" }));
    // One window, two panels. A benchmark showing a different window than the
    // curve beside it reads as one comparison and is two.
    expect(within(equity).getByText(/over 1M/)).toBeInTheDocument();
    expect(within(bench).getByText("1M")).toBeInTheDocument();
  });

  it("renders the stat chips, each naming its own source", async () => {
    await renderGolden();
    const strip = screen.getByRole("list", { name: /desk statistics/i });
    for (const label of [
      "Today's trades", "Top winners", "Top losers",
      "High conviction", "Desk news", "Big movers",
    ]) {
      expect(within(strip).getByText(label)).toBeInTheDocument();
    }
    // theses.json is not stubbed here, which is what every real session looks
    // like. The chip must say the file is missing, not report zero.
    expect(within(strip).getByText(/no theses\.json on disk/i)).toBeInTheDocument();
    expect(within(strip).getByText(/as the Analyst measured them/i)).toBeInTheDocument();
  });

  it("fills the high-conviction chip when theses.json is on disk", async () => {
    await renderGolden({
      theses: theses([
        thesis({ ticker: "GILD", conviction: 9 }),
        thesis({ ticker: "JPM", conviction: 6 }),
      ]),
    });
    const strip = screen.getByRole("list", { name: /desk statistics/i });
    expect(within(strip).getByText("9/10")).toBeInTheDocument();
    // A 6 is not high conviction and must not be listed as one.
    expect(within(strip).queryByText("6/10")).not.toBeInTheDocument();
    expect(within(strip).queryByText(/no theses\.json on disk/i)).not.toBeInTheDocument();
  });

  it("puts every seat on the floor, with its model and its badges", async () => {
    await renderGolden();
    const floor = screen.getByRole("region", { name: /the floor/i });
    const cards = within(floor).getAllByRole("listitem");
    expect(cards).toHaveLength(9);

    expect(within(floor).getAllByText("claude-sonnet-5").length).toBeGreaterThan(0);
    // A null model is the schema's marker for a pure-Python seat.
    expect(within(floor).getAllByText("$0 · python").length).toBe(4);
    expect(within(floor).getByText("DENIED")).toBeInTheDocument();
    expect(within(floor).getByText("DOWNSIZED")).toBeInTheDocument();
    expect(within(floor).getAllByText("A-").length).toBeGreaterThan(0);
  });

  it("says how thin the grading sample is instead of showing grades bare", async () => {
    await renderGolden();
    const floor = screen.getByRole("region", { name: /the floor/i });
    // Two close sessions in the fixture set, so two report cards - nowhere
    // near the ten the spec says the grades need to mean anything.
    expect(within(floor).getByText(/2\/10 sessions, not yet meaningful/)).toBeInTheDocument();
  });

  it("draws the book as a treemap and lists the watchlist separately", async () => {
    await renderGolden();
    const book = screen.getByRole("region", { name: /^book$/i });
    expect(within(book).getByRole("img", { name: /treemap of 5 positions/i })).toBeInTheDocument();
    // Weights are in the tiles; the watchlist is named but deliberately not
    // sized, because a name the firm does not own has no weight.
    expect(within(book).getByText("GILD")).toBeInTheDocument();

    // The briefing's candidates here are XLE and TSM, and the book already
    // holds both. A watchlist is what the desk does NOT own yet; listing a
    // holding on it would double-count the position and invent a second,
    // weightless copy of a name already on the map above.
    const watchlist = within(book).getByText("Watchlist").parentElement!;
    expect(within(watchlist).getByText(/no names on the radar/i)).toBeInTheDocument();
    expect(within(watchlist).queryByText("XLE")).not.toBeInTheDocument();
    expect(within(watchlist).queryByText("TSM")).not.toBeInTheDocument();
  });

  it("renders Compliance and Risk stamps with the rule numbers they cited", async () => {
    await renderGolden();
    const verdicts = screen.getByRole("region", { name: /^verdicts$/i });
    expect(within(verdicts).getAllByText(/✅ APPROVED/).length).toBe(2);
    expect(within(verdicts).getByText(/⛔ DENIED/)).toBeInTheDocument();
    expect(within(verdicts).getByText("Rule 4")).toBeInTheDocument();
    expect(within(verdicts).getByText("Rule 2")).toBeInTheDocument();
    // Verbatim, not re-derived.
    expect(within(verdicts).getByText(/ZZZZ is not a tradable US equity\./)).toBeInTheDocument();
    expect(within(verdicts).getByText("ALL CLEAR")).toBeInTheDocument();
    expect(within(verdicts).getByText("DOWNSIZED")).toBeInTheDocument();
    expect(within(verdicts).getByText("VETOED")).toBeInTheDocument();
  });

  it("renders the performance row and the lessons ticker", async () => {
    await renderGolden();
    const performance = screen.getByRole("region", { name: /^performance$/i });
    expect(within(performance).getByText("70.59%")).toBeInTheDocument();
    expect(within(performance).getByText("2.41")).toBeInTheDocument();
    expect(within(performance).getByText("-0.88%")).toBeInTheDocument();
    expect(within(performance).getByText("$1,284.66")).toBeInTheDocument();
    expect(within(performance).getByText("$1.08")).toBeInTheDocument();
    expect(within(performance).getByRole("img", { name: /report-card history/i })).toBeInTheDocument();
    const stats = within(performance).getByRole("list", { name: /performance statistics/i });
    expect(within(stats).getAllByRole("listitem")).toHaveLength(5);
    expect(within(performance).getByText(/wait a session/i)).toBeInTheDocument();
  });

  it("renders the events strip with its impact tags", async () => {
    await renderGolden();
    const events = screen.getByRole("region", { name: /^events$/i });
    expect(within(events).getByText("NVDA earnings")).toBeInTheDocument();
    expect(within(events).getByText("high")).toBeInTheDocument();
    expect(within(events).getByText("medium")).toBeInTheDocument();
    expect(within(events).getByText("low")).toBeInTheDocument();
  });
});

describe("dashboard_degenerate", () => {
  /** No trades, no events, one holding, one session - it must not crash. */
  async function renderDegenerate() {
    const dashboard = fixture("dashboard_degenerate");
    stubFetch({
      dashboard,
      sessions: [dashboard.session_id],
      transcripts: {
        [dashboard.session_id]: transcript({
          session_id: dashboard.session_id,
          date: "2026-08-13",
          session: "open",
          equity_snapshot: { portfolio_value: 100000, cash: 98420, cash_pct: 98.42 },
        }),
      },
    });
    render(<App />);
    return screen.findByRole("heading", { name: /aarya capital/i });
  }

  it("renders without crashing", async () => {
    await renderDegenerate();
    expect(screen.getByText(/open session/i)).toBeInTheDocument();
  });

  it("states why the equity curve is empty instead of drawing one", async () => {
    await renderDegenerate();
    const equity = screen.getByRole("region", { name: /^equity$/i });
    expect(within(equity).queryByRole("img")).not.toBeInTheDocument();
    expect(within(equity).getByText(/fewer than two session marks/i)).toBeInTheDocument();
    // The one number it does have is still shown, honestly.
    expect(within(equity).getByText("$100,000.00")).toBeInTheDocument();
  });

  it("says the Researcher wrote no story, rather than showing a blank hero", async () => {
    await renderDegenerate();
    expect(screen.getByText(/no researcher briefing on record/i)).toBeInTheDocument();
  });

  it("gives the empty blotter a reason", async () => {
    await renderDegenerate();
    const blotter = screen.getByRole("region", { name: /blotter/i });
    expect(within(blotter).queryByRole("table")).not.toBeInTheDocument();
    expect(within(blotter).getByText(/no trades on record/i)).toBeInTheDocument();
  });

  it("renders a chat with no messages without crashing", async () => {
    await renderDegenerate();
    const chat = screen.getByRole("region", { name: /firm chat/i });
    expect(within(chat).getByText(/nobody spoke/i)).toBeInTheDocument();
  });

  it("disables every timeframe toggle when there is nothing to draw", async () => {
    await renderDegenerate();
    const equity = screen.getByRole("region", { name: /^equity$/i });
    for (const frame of ["1D", "1W", "1M", "1Y"]) {
      expect(within(equity).getByRole("button", { name: frame })).toBeDisabled();
    }
  });

  it("reports no alpha at all rather than a flat zero", async () => {
    await renderDegenerate();
    const bench = screen.getByRole("region", { name: /vs spy/i });
    expect(within(bench).queryByRole("img")).not.toBeInTheDocument();
    // Zero alpha is a claim - "the book matched the market". It has to be a
    // dash, and the panel has to say which side it is missing.
    expect(within(bench).queryByText(/0\.00% pts/)).not.toBeInTheDocument();
    expect(within(bench).getAllByText("—").length).toBeGreaterThan(0);
  });

  it("gives every empty stat chip a reason of its own", async () => {
    await renderDegenerate();
    const strip = screen.getByRole("list", { name: /desk statistics/i });
    expect(within(strip).getByText(/no trades placed/i)).toBeInTheDocument();
    expect(within(strip).getByText(/no position is under water/i)).toBeInTheDocument();
    expect(within(strip).getByText(/no theses\.json on disk/i)).toBeInTheDocument();
    expect(within(strip).getByText(/no briefing on record/i)).toBeInTheDocument();
    expect(within(strip).getByText(/logged no movers/i)).toBeInTheDocument();
  });

  it("says the roster is empty rather than drawing an empty floor", async () => {
    await renderDegenerate();
    const floor = screen.getByRole("region", { name: /the floor/i });
    expect(within(floor).queryByRole("list")).not.toBeInTheDocument();
    expect(within(floor).getByText(/no agent roster/i)).toBeInTheDocument();
    expect(within(floor).getByText(/no report cards yet/i)).toBeInTheDocument();
  });

  it("draws one holding as one rectangle", async () => {
    // The spec's own degenerate case: a treemap with one holding is a
    // rectangle, and that is correct rather than a rendering failure.
    await renderDegenerate();
    const book = screen.getByRole("region", { name: /^book$/i });
    expect(within(book).getByRole("img", { name: /treemap of 1 position\b/i })).toBeInTheDocument();
    expect(within(book).getByText(/no names on the radar/i)).toBeInTheDocument();
  });

  it("says nobody ruled on anything rather than showing empty stamps", async () => {
    await renderDegenerate();
    const verdicts = screen.getByRole("region", { name: /^verdicts$/i });
    expect(within(verdicts).getByText(/no rulings this session/i)).toBeInTheDocument();
    expect(within(verdicts).queryByText(/APPROVED/)).not.toBeInTheDocument();
  });

  it("dashes every performance figure the firm cannot yet compute", async () => {
    await renderDegenerate();
    const performance = screen.getByRole("region", { name: /^performance$/i });
    const stats = within(performance).getByRole("list", { name: /performance statistics/i });
    // win_rate, profit_factor and max_drawdown_pct are all null here. A 0.00%
    // win rate would state that every closed trade lost, which is not what a
    // null means - there are no closed trades at all.
    expect(within(stats).getAllByText("—")).toHaveLength(3);
    expect(within(stats).queryByText("0.00%")).not.toBeInTheDocument();
    expect(within(stats).queryByText("0.00")).not.toBeInTheDocument();
    // realized_pl_usd and api_cost_month_usd are real zeros and stay zeros.
    expect(within(stats).getAllByText("$0.00")).toHaveLength(2);
    expect(within(performance).queryByRole("img")).not.toBeInTheDocument();
    expect(within(performance).getByText(/honest empty list/i)).toBeInTheDocument();
  });

  it("calls an empty events calendar normal, not broken", async () => {
    await renderDegenerate();
    const events = screen.getByRole("region", { name: /^events$/i });
    expect(within(events).getByText(/rate-limited from Actions runners/i)).toBeInTheDocument();
    expect(within(events).getByText(/nothing on the calendar/i)).toBeInTheDocument();
  });
});

/**
 * The shape every real session actually has, which neither fixture carries:
 * `equity.series` empty (bot/main.py leaves it so) and `top_story` blank (the
 * Researcher runs at the open only, so no close session writes one).
 *
 * Both fallbacks exist only because they say what they are. Mutation runs
 * confirmed that: deleting the DERIVED stamp and deleting the "carried from"
 * stamp both left the suite green, because `dashboard_golden` has a real series
 * and a current story, and `dashboard_degenerate` has too few marks to derive
 * anything. An unlabelled fallback is worse than a blank panel.
 */
describe("live shape - derived curve and carried story", () => {
  function liveAggregate() {
    const dashboard = fixture("dashboard_golden");
    dashboard.equity.series = { "1D": [], "1W": [], "1M": [], "1Y": [] };
    dashboard.top_story = { headline: "", subline: "" };
    return dashboard;
  }

  /**
   * The close session carries no Researcher briefing at all - it is the one
   * seat that does not sit in the afternoon. `goldenTranscripts` gives every
   * session a full roster, which is convenient but not what the close looks
   * like, and it is exactly what hides the carry-forward path.
   */
  function liveTranscripts() {
    const transcripts = goldenTranscripts();
    for (const id of ["2026-08-20-close", "2026-08-19-close"] as const) {
      transcripts[id] = {
        ...transcripts[id],
        messages: transcripts[id].messages.filter((m) => m.agent !== "researcher"),
      };
    }
    return transcripts;
  }

  async function renderLive() {
    stubFetch({
      dashboard: liveAggregate(),
      sessions: GOLDEN_SESSIONS,
      transcripts: liveTranscripts(),
    });
    render(<App />);
    return screen.findByRole("heading", { name: /aarya capital/i });
  }

  it("stamps the curve DERIVED and names what it is not", async () => {
    await renderLive();
    const equity = screen.getByRole("region", { name: /^equity$/i });
    expect(within(equity).getByRole("img", { name: /equity curve/i })).toBeInTheDocument();
    expect(within(equity).getByText("DERIVED")).toBeInTheDocument();
    expect(within(equity).getByText(/not Alpaca portfolio-history/i)).toBeInTheDocument();
  });

  it("leaves 1D disabled rather than drawing a day from two marks", async () => {
    await renderLive();
    const equity = screen.getByRole("region", { name: /^equity$/i });
    expect(within(equity).getByRole("button", { name: "1D" })).toBeDisabled();
    expect(within(equity).getByRole("button", { name: "1W" })).toBeEnabled();
  });

  it("says the hero was carried from the session that wrote it", async () => {
    await renderLive();
    const hero = screen.getByRole("region", { name: /top story/i });
    expect(within(hero).getByText(/carried from/i)).toBeInTheDocument();
    expect(within(hero).getByText(/Thu 20 Aug open/)).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: /oil surges past four-week high/i }),
    ).toBeInTheDocument();
  });

  it("opens on a window both panels can answer, without a click", async () => {
    // 1D is refused on both sides here, so the shared timeframe starts at 1W -
    // which is what keeps the benchmark from opening blank beside a drawn
    // curve on the shape every real afternoon has.
    await renderLive();
    const equity = screen.getByRole("region", { name: /^equity$/i });
    expect(within(equity).getByRole("button", { name: "1D" })).toBeDisabled();
    expect(within(equity).getByText(/over 1W/)).toBeInTheDocument();

    const bench = screen.getByRole("region", { name: /vs spy/i });
    expect(within(bench).getByRole("img", { name: /book against spy over 1W/i })).toBeInTheDocument();
    // Both sides are derived now, and the note has to name both.
    expect(within(bench).getByText("DERIVED")).toBeInTheDocument();
    expect(within(bench).getByText(/session equity marks/)).toBeInTheDocument();
  });

  it("falls back to the Researcher's own events when the aggregate has none", async () => {
    // The state every session on record is in: dashboard.events empty, and
    // whatever the last briefing listed is the only calendar the firm has.
    const dashboard = liveAggregate();
    dashboard.events = [];
    const transcripts = liveTranscripts();
    transcripts["2026-08-20-open"] = {
      ...transcripts["2026-08-20-open"],
      messages: transcripts["2026-08-20-open"].messages.map((m) =>
        m.agent === "researcher"
          ? {
              ...m,
              payload: {
                ...(m.payload as object),
                upcoming_events: [{ date: "2026-08-24", name: "NVDA earnings", impact: "high" }],
              },
            }
          : m,
      ),
    };
    stubFetch({ dashboard, sessions: GOLDEN_SESSIONS, transcripts });
    render(<App />);
    await screen.findByRole("heading", { name: /aarya capital/i });

    const events = screen.getByRole("region", { name: /^events$/i });
    expect(within(events).getByText("NVDA earnings")).toBeInTheDocument();
    expect(within(events).getByText(/from the 2026-08-20-open briefing/)).toBeInTheDocument();
  });
});

describe("degraded reads", () => {
  it("falls back to the aggregate's own session when the index is absent", async () => {
    const dashboard = fixture("dashboard_golden");
    stubFetch({
      dashboard,
      transcripts: { "2026-08-20-close": fullSession("2026-08-20-close") },
      withoutIndex: true,
    });
    render(<App />);
    await screen.findByRole("heading", { name: /aarya capital/i });

    const picker = screen.getByLabelText("Session");
    expect(within(picker).getAllByRole("option")).toHaveLength(1);
    expect(picker).toHaveValue("2026-08-20-close");
  });

  it("explains itself when data/dashboard.json cannot be read", async () => {
    stubFetch({ dashboard: fixture("dashboard_golden") });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("nope", { status: 404 }));
    render(<App />);
    expect(await screen.findByText(/could not read data\/dashboard\.json/i)).toBeInTheDocument();
    expect(screen.getByText(/npm run dev/)).toBeInTheDocument();
  });

  it("reads the inlined snapshot payload in preference to fetching", async () => {
    const dashboard = fixture("dashboard_golden");
    const fetchSpy = stubFetch({ dashboard });
    window.__AARYA_DATA__ = {
      dashboard,
      sessions: ["2026-08-20-close"],
      transcripts: { "2026-08-20-close": fullSession("2026-08-20-close") },
    };

    render(<App />);
    await screen.findByRole("heading", { name: /aarya capital/i });
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});
