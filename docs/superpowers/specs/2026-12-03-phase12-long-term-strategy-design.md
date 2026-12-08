# Phase 12 — Long-term strategy, portfolio sleeves, and a memory that learns

Date: 2026-12-03. Status: **draft for owner approval.**

## Intent, in the owner's words and ours

The owner asked: *"is there a long term thinking and strategy? or is it just thinking at that point and trading and forgetting?"* Today it is mostly the latter. Every position is a short-term, news-triggered idea (GILD on "FDA approval this morning", XLE on "today's news"). The firm remembers individual trades (theses, 20 Grader lessons) and, from this Saturday, writes a weekly playbook. It has no portfolio-level plan, no time horizons, and no memory of its own strategy decisions and whether they worked.

**What the owner wants:**

- **Split the risk.** Some long-term investments, some dividend payers, some safe "near-guaranteed" yield, some tactical trades and a few risky bets.
- **The goal is the highest return.** Beating SPY is the baseline, not the target. Money is reinvested to compound ("using that money to make more money").
- **Never drown.** The risky part must never be able to ruin the book.
- **Nothing static.** The starting split is a guess, not a rule. The firm tests, makes mistakes, remembers them and changes, forever. If something restricts returns, the firm changes it. If a strategy doesn't work, it switches strategy by itself.

**The philosophy we build to:** the firm learns by doing, like an investor gaining experience. It writes down every strategy decision with a reason and a date to check it. It grades its own past decisions and keeps what worked. The safety rails stay fixed, and only the owner changes them: paper only, Compliance's hard limits, no leverage, and the drawdown brake. Everything inside those rails is the firm's to change.

## Goals

1. **Sleeves.** Five sleeves with targets that the firm itself adjusts over time: core, dividend, safe, tactical, speculative.
2. **Tags.** Every position carries a sleeve and a time horizon, and the exit discipline follows the horizon.
3. **A strategy journal.** Every allocation or strategy change is a hypothesis with a check date, and later reviews grade it.
4. **Beliefs.** A small, curated set of durable lessons, distilled from lessons and journal verdicts. This is the firm's long-term memory, and unlike the trade-level lessons it does not keep growing.
5. **Per-sleeve scorecard.** Which sleeves are earning their place against SPY.
6. **The drawdown brake.** Deterministic code that stops the risky sleeves from drowning the book.
7. **A strategy switch.** The Weekly Reviewer can make large changes, not only small drifts, when the evidence says the current strategy is failing.
8. **A wishlist.** The firm can ask the owner for tools, data or rule changes it needs, with evidence. The owner decides what gets built.

## Non-goals

- **No new agent, and no new cadence.** The allocation lives in the existing Saturday review: approach A, chosen by the owner.
- **No change to the existing seven Compliance limits.**
- **No real-money path, options, margin or shorting.** This is unchanged.
- **No change to model routing.** The CIO-on-Opus question is separate.

## Anti-goals (it fails even if it "works")

- **A split that never moves.** That is the static system the owner rejected. If the targets are still 40/20/15/15/10 after two months with evidence against them, the feature failed.
- **A split that lurches every week.** Then the firm never learns whether anything worked. The current prompt already names churn as a failure mode.
- **A safe sleeve that quietly becomes cash drag.** The owner wants the highest return. Safe money must be in a yielding instrument (a T-bill ETF), not idle cash, and its size must have to justify itself.
- **Mislabelled sleeves.** A risky name tagged "core" to dodge the brake, or a 3-day trade tagged "years" to dodge its stop.
- **Memory that only grows.** Lessons are already at 20 and the build docs are at 43 against a cap of 30. The new memory layer must be curated and bounded.

## Constraints from the existing system

- **The rule layers in `bot/playbook.py` hold:** Compliance, then the charter, then the playbook. Sleeve targets are playbook content, written by the Reviewer. The **brake and the sleeve guard rails** are code, owned by the owner.
- **Adding a Compliance rule is a human decision** (CLAUDE.md item 8). The owner approving this design is that decision, exactly as rule 7 was on 2026-12-03, and it is recorded as DECISIONS C13.
- **The charter is human-owned prose.** Its objective and rule 4 change to the owner's stated philosophy, in the same PR, approved with this doc.
- **The shared context is byte-identical within a session** (invariant 2). New blocks render deterministically, with no clock.
- **The failure policy** (invariant 3): the Reviewer fails open, so last week's plan stays live. Missing sleeve data never blocks a session.
- **Structured-output schema limits:** no min/max, so bounds are enforced in Python.
- **Anything merged to `main` is live at the next session.** The push is a human gate.

## Approaches considered

| | Approach | Trade-off | Decision |
|---|---|---|---|
| **A** | Extend the weekly review. Sleeve targets live in the playbook, plus a strategy journal and a beliefs file. | Learns weekly and reuses the guard, veto and SUMMARY.md. Allocation changes only weekly. | **Chosen by the owner**, with one addition: the firm may switch strategy by itself when it isn't working. |
| B | A separate monthly Strategist agent. | Cleaner separation, but more parts, and about 12 learning cycles a year is too slow for "forever improving". | Rejected. |
| C | Formula-driven allocation, with the LLM only explaining it. | Testable, but it can't learn anything the formula doesn't encode. | Rejected. Code handles the safety rails only. |

## The design

### 1. Sleeves

Five sleeves. The names are fixed in code, so Compliance and the scorecard can rely on them. Their targets are not fixed.

| Sleeve | Starting target | Meaning | Typical horizon |
|---|---|---|---|
| `core` | 40% | Broad index ETFs, quality large caps held for compounding | years |
| `dividend` | 20% | Dividend payers and dividend ETFs; dividends are reinvested | years |
| `safe` | 15% | T-bill / short-Treasury ETFs (SGOV-class): near-guaranteed yield, the dry powder | months |
| `tactical` | 15% | Catalyst- and news-driven trades: what the firm does today | weeks |
| `speculative` | 10% | High-risk, high-reward: radar names, small caps, momentum | weeks–months |

- Cash counts toward `safe` up to 3% of the book as a trading buffer. Any cash beyond that is reported as **idle cash**, a named drag, because the owner wants the highest return.
- The playbook gains an `allocation` object: `{sleeve: {target_pct, min_pct, max_pct, why}}`. The bands come from the Reviewer, so they can move too. Targets must sum to 100 ± 1. Python normalises them.

**The guard rails, in code and owned by the owner** (`bot/allocation.py`). These are the "never drown" floor, not strategy:
- `speculative` target is at most **20%**.
- `core + dividend + safe` targets are at least **40%**. This is the "money that keeps growing so the risk doesn't drown us".

The guard clamps the Reviewer's targets into these rails and says so in SUMMARY.md. It does not reject the whole playbook.

**Rate of change.** Normally each sleeve's target moves at most **5 points per week**. That is enough to learn, and not enough to lurch. See §4 for the exception.

### 2. Every position gets a sleeve and a horizon

- `schemas/cio_proposals.json` gets two required fields on each proposal:
  - `sleeve`: an enum of the five sleeves.
  - `horizon`: an enum of `weeks | months | years`.
- These are carried into the thesis: `theses.json` open and archived records gain `sleeve`, `horizon` and `review_by`. `review_by` is the date the thesis must be re-argued: 2 weeks for `weeks`, 2 months for `months`, 6 months for `years`.
- **The exit discipline follows the horizon.** Charter rule 4 is rewritten:
  - A `weeks` position is cut on a broken thesis or about an 8% loss, as today.
  - A `months` or `years` position is **not** sold on a price dip alone. It is sold when the thesis is broken, or when the evidence at its `review_by` date doesn't support it.
  - Price invalidation floors still apply to every horizon. A `years` position's floor is simply wider, and the CIO sets it.
- **Re-tagging is allowed** (a tactical winner graduating to core), but the CIO must state it in the strategy note, and it is journaled. It is never silent.
- **Migration:** the five open theses get tagged once by a migration tool using the owner-visible defaults below, recorded in the journal. The first Reviewer run may re-tag them.

  | Position | Sleeve | Horizon |
  |---|---|---|
  | SPY | core | years |
  | MSFT | core | years |
  | JNJ | dividend | years |
  | GILD | tactical | months |
  | XLE | tactical | weeks |

### 3. What the desk sees each session

A new deterministic **ALLOCATION** block in the shared context, after the playbook:

```
ALLOCATION (playbook v4)        target  band     actual  drift
  core         SPY MSFT           40%   30-50    40.1%   +0.1
  dividend     JNJ                20%   10-30     5.0%  -15.0  UNDER
  safe         (none)             15%    5-25     3.0%  -12.0  UNDER  (cash buffer only)
  tactical     GILD XLE           15%    5-25    25.0%  +10.0  OVER
  speculative  -                  10%    0-20     0.0%  -10.0
  idle cash beyond buffer: 24.0%  <- costs return
  Drawdown from peak: -0.9% (brake at -15%: off)
  Open hypotheses due this week: H3 "dividend sleeve lowers drawdown without lagging SPY" (check 2026-12-31)
```

- The CIO prompt says: drift outside a band is a reason to act. Rebalance toward targets over several sessions, within the 4-trades and 20%-per-trade limits, and don't fire-sale to close drift in one day.
- Risk sees the same block and may downsize a buy that pushes a sleeve over its band.

### 4. The strategy journal: hypotheses with check dates (`data/strategy/journal.json`)

Every change the Reviewer makes (`playbook.changes`) becomes a journal entry with these fields:

| Field | Content |
|---|---|
| `id` | A sequential ID, e.g. H7 |
| `opened` | The date the entry was made |
| `change` | What was changed |
| `hypothesis` | What should happen if it's right |
| `metric` | One of a fixed set the code can measure: `sleeve_excess_vs_spy`, `book_excess_vs_spy`, `max_drawdown`, `idle_cash`, `hit_rate:<agent>`, or `judgment` |
| `check_by` | The date to evaluate it, at least 2 weeks out |
| `status` | `open` / `worked` / `failed` / `inconclusive` |
| `verdict_reason` | Why it got that status |

**Grading:**
- Each Saturday, Python computes the metric for every entry past its `check_by`, using the scorecard's numbers.
- The Reviewer writes the verdict and the reason. It may extend the check once, as inconclusive.
- A verdict of `failed` must be answered in that week's changes: revert, adjust, or explain why to keep it.
- The Reviewer's input gets the full journal: open entries, plus the last 20 closed ones.

**The strategy switch** (the owner's addition: "able to switch strategy by itself if it does not work"):
- It is triggered by evidence, never by mood. It arms when any of these is true:
  - The book lags SPY by more than **3 points over the trailing 6 weeks**.
  - **Two or more** journal hypotheses failed in the last 4 weeks.
  - The drawdown brake engaged at any point since the last review.
- When armed, the Reviewer may move any sleeve by up to **20 points** that week. It may also rewrite the playbook's whole approach: focus, entry and exit rules.
- It must record a `strategy_switch` journal entry with:
  - what was failing;
  - what it is switching to;
  - a 4-week check.
- The guard rails (§1) and Compliance still bind.

When not armed, the 5-point rate limit applies. The code computes whether the switch is armed and tells the Reviewer. The Reviewer can't arm it itself.

### 5. Beliefs: the long-term memory (`data/strategy/beliefs.json`)

- **What it holds:** at most **12** durable principles the firm has learned. For example: "Post-earnings jumps on names with negative 20-day momentum have lost money for us (3 of 3); skip them." Each belief has `{id, belief, evidence (lesson/journal/thesis refs), confidence: low|medium|high, since, last_confirmed}`.
- **Who curates it:** the Reviewer, weekly, from lessons, journal verdicts and closed theses. It adds a belief, strengthens one, merges two, or retires one that the evidence has contradicted. Retired beliefs move to `beliefs_retired`, so the firm remembers what it unlearned.
- **Where it appears:** rendered into the shared block, after the charter and before the playbook, as "What this firm has learned".
- **Why beliefs, when lessons already exist:** lessons are per-session, raw and growing. Beliefs are the distilled, bounded, long-term layer. The Grader keeps writing lessons, unchanged. The CIO's shared block drops "every lesson" in favour of beliefs plus the **8 most recent** lessons. That keeps the block bounded as time passes, but the block must still meet the cache-discipline check.

### 6. Per-sleeve scorecard

`bot/scorecard.py` gains `sleeve_stats`. For each sleeve, it reports return since tag, weighted by position, and excess vs SPY over the same windows, plus the current weight vs target, for the week and the laptop era.

- It is computed from theses (entry/exit, sleeve), trades and the latest prices. No new feed.
- Sleeves with fewer than 3 graded positions are marked `insufficient_data`. The Reviewer is told not to move a target on insufficient data, except under the switch.
- Safe-sleeve yield is approximated from price change plus distributions as reported by the price series. Exact dividend accounting is **left to the builder**, and approximate is acceptable if it is labelled.

### 7. The drawdown brake — Compliance rule 8 (DECISIONS C13)

- **Peak equity** is the maximum `equity_snapshot.portfolio_value` across session transcripts since the laptop era began (2026-11-30), together with the current value. It is computed in Python each session, deterministically, before the meeting.
- **The trigger:** if the current value is **15% or more below the peak**, rule 8 denies every BUY tagged `speculative` or `tactical`. SELLs and buys in `core`, `dividend` and `safe` are unaffected. The firm can still de-risk and rebalance into the safe sleeves.
- **Release:** the brake releases when the drawdown recovers to under **10%**. That hysteresis stops it flickering on and off.
- **Anti-mislabelling:**
  - While the brake is on, a BUY tagged `core` or `dividend` for a ticker that is **not** an ETF and **not** in the S&P 500 is denied by rule 8 too. The builder picks the membership source; Alpaca asset attributes or a committed list are both fine.
  - A BUY tagged `safe` must be on a committed allowlist of T-bill / short-Treasury ETFs (e.g. SGOV, BIL, SHV, USFR, TFLO). This applies **always**, not only under the brake, because "safe" must mean safe.
- **Failure:** if no peak can be computed (first run, unreadable transcripts), the brake is off and that is logged `[warn]`, consistent with invariant 4.
- **Visibility:** the brake's state is shown in the ALLOCATION block and on the dashboard.
- **Numbers:** 15% and 10% are owner-owned constants in `bot/agents/compliance.py`.

### 8. The charter and prompt changes (human-owned prose, approved here)

**Charter:**
- **Objective:** the highest total return. Beating SPY is the minimum bar. Compound by reinvesting. Never take a loss that can ruin the book.
- **Rule 1** changes: "cash earning nothing is a cost" becomes "idle cash is a cost; the safe sleeve holds yield, not cash".
- **Rule 4** is rewritten per §2.
- **New rule 7:** "The firm learns by doing: its sleeve targets, playbook and beliefs are its own to change on evidence, and it says why each time."

**Prompts:**
- `weekly_reviewer.md` covers allocation, journal grading, beliefs curation and the switch.
- The schema `weekly_review.json` gains:
  - `playbook.allocation`
  - `journal_verdicts[]`
  - `beliefs` (the full revised list)
  - `hypotheses` on each change (`metric`, `check_by`)
- `cio_proposal.md` covers sleeves, horizons, rebalancing toward targets and re-tagging.

### 9. Dashboard

One new panel (Strategy tab, next to the Phase 11 Strategy panel):
- target vs actual bars per sleeve;
- the brake status;
- open hypotheses with check dates and recent verdicts;
- current beliefs.

It reads `data/strategy/*.json` through `dashboard.json`.

### 10. The firm's wishlist: tools it asks the owner to build (`data/strategy/requests.json`)

The owner: *"it should be able to build things if it needs: it can suggest and write what it wants, and tools, and I can let you build it if I feel it's worthwhile."*

The firm can't change its own code. That stays a hard line: merging is deploying, and the push is a human gate. But it can **ask**. This is how "nothing static" reaches the code itself.

**Writing requests:**
- The Weekly Reviewer may file up to **3 requests a week** in a new `requests[]` field of its output. The CIO may flag a need in its strategy note ("I needed X and didn't have it"); the Reviewer reads those notes and decides whether to turn one into a request.
- Each request has these fields:

  | Field | Content |
  |---|---|
  | `id` | A sequential ID, e.g. R4 |
  | `filed` | The date it was filed |
  | `kind` | `data_feed`, `tool`, `agent`, `rule_change` or `other` |
  | `title` | A short name for the request |
  | `problem` | What it couldn't do, and the evidence: session IDs, missed trades, failed hypotheses |
  | `proposal` | What it wants built, in plain words |
  | `expected_benefit` | What it would let the firm do |
  | `status` | `proposed` / `accepted` / `declined` / `built` |
  | `owner_note` | The owner's comment |

- `rule_change` requests (asking to change Compliance limits, the brake or the guard rails) are allowed **as requests**. Asking is fine; only the owner decides.

**Keeping the list honest:**
- Requests are deduplicated by the Reviewer against open ones.
- A request open for 8 weeks is restated or dropped. The list never just grows.

**How the owner sees them:**
- A **"The firm is asking for"** section in `SUMMARY.md`;
- a list on the dashboard Strategy panel.

**What the owner does with them:**
- Read them, then tell Claude Code to build one, or mark it declined with a reason: `deploy/request.sh R4 accept|decline "note"`.
- Declined requests and their reasons go into the Reviewer's next input, so it doesn't keep asking for the same thing without new evidence. This works the same way as playbook vetoes.
- Building an accepted request goes through the normal process: design, plan, tests, owner push. Nothing is auto-built.

## Decisions settled after the builder review (Claude's calls; the owner can overrule any of them)

1. **Where Compliance gets a buy's sleeve.**
   - `sleeve` and `horizon` are required on **both** `cio_proposals.json` and `cio_orders.json`. Compliance reads them from the final orders, which are what it already receives. They are never copied over from the matching proposal by ticker.
   - Structured outputs guarantee the fields are present on live calls.
   - An order or position that has no tag (old data or old fixtures) is treated as `tactical`/`weeks`. That is the strictest reading, so a missing tag can never get around the brake.
   - A held position with no thesis counts as `tactical` for drift and for the brake.
2. **Re-tagging without trading.**
   - `cio_orders.json` gets an optional `retags[]` list: `{ticker, sleeve, horizon, reason}`.
   - The session applies each re-tag to the open thesis and appends it to that thesis's `retag_history` (date, from, to, reason). It does not write to `journal.json`.
   - On Saturday the Reviewer sees the week's re-tags and journals any it considers strategic.
   - Re-tagging a held name **into** `core` or `dividend` while the brake is on gets the same check as a buy: it must be an ETF or an S&P 500 name.
   - Re-tagging into `safe` follows the safe allowlist at all times.
3. **What history the "lags SPY" trigger uses.**
   - Laptop-era data only, matching the brake. The lag trigger stays **unarmed until 6 weeks of laptop-era equity exist**, around mid-January 2027.
   - The other two triggers (failed hypotheses, the brake engaging) are live from day one. So the switch can still fire early if the evidence turns bad.
   - Reason: the v2 era was a different system, and judging the new firm by it would arm a switch on someone else's record.
4. **What `review_by` and the stops do.**
   - When `review_by` passes, the thesis is **flagged**, not acted on by code. The ALLOCATION/thesis block shows `REVIEW DUE`. The CIO must re-argue that thesis in its strategy note (hold, re-tag or sell). Risk sees the flag.
   - A thesis more than 2 weeks past `review_by` with no re-argument is marked `stale` in the Grader's and the Reviewer's inputs.
   - The roughly 8% cut on `weeks` positions stays prompt guidance, as it is today.
   - Reason: forced sells written in code would be a new hard rule. The owner wants the firm to learn its exits, so they stay judgment, graded by the journal. The firm can still file a wishlist request (§10) if it wants stops enforced in code.
5. **How the first allocation starts.**
   - The migration tool writes the owner's starting split (40/20/15/15/10, with the §1 bands) to `data/strategy/allocation_seed.json`.
   - Until a playbook carries an `allocation`, the seed is what sessions render. So drift shows up from the next session on.
   - The first review is held to **±5 points from the seed**, like any other week, unless the switch is armed.
   - Reason: the seed is a guess, but so would a first-week rewrite be, with no graded evidence behind it. ±5 lets the firm start moving without lurching.

## What's left to the builder

- Module boundaries: `bot/allocation.py` is suggested, covering sleeve math, guard rails, peak and drawdown, and rendering.
- Exact dividend/yield accounting for sleeve returns (§6), and where S&P 500 membership comes from (§7).
- Test structure, and fixture updates for the new required schema fields. Existing recorded fixtures need `sleeve`/`horizon` added, or a back-compat default of `tactical`/`weeks` when they are absent from old data.
- Dashboard layout details.
- Whether the beliefs block plus 8 lessons leaves the shared block above the cache floor. Measure it with `tools/check_cache_discipline`.

## Gate

- `pytest -q` passes, with new tests for:
  - the guard-rail clamp and the rate limit;
  - switch arming (each trigger, plus a not-armed control);
  - rule 8 (each case, plus a brake-off control and release hysteresis);
  - the safe allowlist;
  - journal grading;
  - the beliefs cap;
  - migration idempotence.
- Validators, contracts and cache discipline are clean, and `migrate_memory --check` reports 40/19/12.
- **Live checks on a copy of `data/`:**
  - a weekly run with Opus that produces an allocation, journal entries and beliefs, accepted by the guard;
  - a live-LLM fixture open in which the CIO tags every proposal and references the ALLOCATION block.
- Merging and pushing are left to the owner.
