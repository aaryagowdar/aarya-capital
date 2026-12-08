# LESSONS.md

Scar tissue. Read this in full before starting any phase.

## How to write an entry

- **One lesson per entry**, ≤ 5 lines, with a one-line summary as the heading.
- Record the **non-obvious conclusion**, not the event. "yfinance returned empty on Actions" is an event. "yfinance is unreliable from datacenter IPs, so every consumer must treat empty as normal rather than as an error" is a lesson.
- Record **confirmed-good approaches**, not only mistakes.
- **Update an existing entry rather than appending a near-duplicate.** Delete entries proven wrong.
- Cap at ~30 entries. When it overflows, merge.

This is deliberately the same discipline `PLAN.md` §7 rule 6 imposes on the bot's own Grader for `lessons.json` — same format, same rules, different consumer. If you change one, change both.

---

## GitHub cron fires 15–50 minutes late, routinely

Never schedule a session so close to a market boundary that lateness loses it. This is why the v3 close session targets 15:00 ET rather than 15:30, and why review-only mode exists: if the market has already closed when the run starts, the Trader is skipped but Analyst, CIO review, Grader and Scribe still run. The equity snapshot and lessons are never silently dropped.

## `submit_order` returns before the fill, so slippage can't be read from it

Alpaca's `submit_order` response carries no fill price. Recording intended-vs-actual requires polling `get_order_by_id` until the status is `filled`. Bound the poll — 10 attempts × 3s, then record `fill_price: null` and continue. An unbounded poll on an order that never fills burns the whole job timeout and the memory commit never happens.

## `[skip ci]` in the memory commit is load-bearing

The workflow commits `memory.json` back to `main` with `contents: write`. Without `[skip ci]` in the message, that commit retriggers the workflow, which commits again. v2 gets this right; carry it into `trade_v3.yml` along with the `concurrency` group and the 3-attempt pull-rebase push.

## `paper=True` is the safety switch and it is not a parameter

v2 hardcodes `TradingClient(..., paper=True)`. Keep it hardcoded. The moment it reads from env or config, one misconfigured variable is the difference between a paper trade and a real one.

## Docs drift is this repo's default state, not an exception

`README.md` has described v2 incorrectly for weeks — it claims "once per weekday" (it's twice), a 15% allocation rule (it's 20%), max 3 trades/day (it's 4), and a 14:30 UTC schedule (it's 13:35 and 19:30). Assume any prose claim about behavior is stale until checked against the code. This is why every phase gate is a shell command, not a description.

## Prompt caching below the model's minimum prefix fails silently

There is no error and no warning — just `cache_creation_input_tokens: 0` and a bill that is quietly ~2× what was budgeted. The floor is 1024 tokens on `claude-sonnet-5` and **4096 on `claude-haiku-4-5`**, and it is not monotonic across generations (Opus 5 is 512, Opus 4.6 is 4096). Assert the hit, don't assume it.

## `max_tokens` caps thinking plus text, and thinking is on by default on Sonnet 5

An output budget sized around the expected answer will truncate mid-response once thinking is included. Combined with a fail-closed policy, that turns a config default into a silent every-session outage. Any route that never set `thinking` needs its `max_tokens` revisited when moving to a model where thinking defaults on.

## `output_config.effort` 400s on Haiku 4.5

Effort is not universal. The `Agent` base class branches per model tier: effort is Sonnet-only, and Haiku agents omit `thinking` entirely (which on Haiku 4.5 means no thinking — correct and cheapest for staff roles bounded by a JSON contract).

## Structured-output schemas don't support numeric bounds

`enum`, `const`, `anyOf`, `$ref` and string formats work. `minimum`/`maximum` and `minLength`/`maxLength` do not, and `additionalProperties: false` is required on every object. Express small ranges as `enum`; enforce real numeric limits in Python, in Compliance, where invariant 1 says they belong.

## On Windows, `Path.write_text()` defaults to the ANSI codepage, not UTF-8

Every read and write of external data must pass `encoding="utf-8"` explicitly. Without it, `record_fixtures.py` threw `'charmap' codec can't encode` on 4 of 8 Google RSS feeds — em-dashes, non-breaking hyphens, CJK punctuation — and *only* on the feeds that happened to contain them, so the failure looked intermittent and data-dependent rather than systemic. It fails at write time on Windows and passes silently on the Actions runner, which is the worst possible split. This is why the fixture capture needed a second market-hours run.

## "It parsed" is not "it's a feed" — check the root element

`feedparser` reports `bozo=False` for a saved HTTP error page (`<html><body><h1>503…`), because that page is perfectly well-formed XML. So is `ElementTree`. Verified directly: both reject genuinely malformed XML identically, and both accept an error page. Since a rate-limited or 503'd fetch saved to disk is the realistic way an RSS fixture goes bad, `validate_fixtures.py` asserts `root.tag == "rss"` rather than trusting the parse. Applies to any "did the fetch work" check, not just RSS.

## Fixtures captured via `model_dump(mode="json")` lose their types

It is the right way to serialize alpaca-py models, but it turns `datetime` into ISO strings — and v2 calls `.strftime()` on `item.created_at`. A fake that replays the raw JSON therefore hands consumers a `str` where production hands a `datetime`, and every test passes while the real run crashes. `tests/fakes/_util.py` coerces ISO-8601 strings back to `datetime` on load. Note the deliberate non-symmetry: prices and quantities stay strings, because alpaca-py really does return `"3.11"` and every consumer wraps them in `float()`. The rule is to match the real client's types, not to normalize them.

## v2's rule enforcement lives inline in `execute_trades`, and it has a real bug

`MAX_TRADES_PER_SESSION` slices the proposal list *before* skipped trades are filtered out, so a rejected trade still consumes one of the four slots. Fix it while porting to Compliance — and note the class of bug: this is exactly what happens when rule logic and execution logic share a function.

## A safe-looking default is the wrong shape for a per-tier limit

`Agent.max_tokens` defaulted to a flat `1024`. Correct for nothing: staff want ~600–1200, and the CIO needs **4000** (C2), so a `class CIO(Agent)` that simply forgot the field would inherit a budget *lower than the 1500 C2 exists to reject* — reintroducing the silent every-session outage in the one place designed to prevent it, and no test caught it because the test named for C2 passed `4000` in and asserted `4000` came out. Fixed by resolving the default **from the model tier** (`None` means "derive") and raising at construction if a Sonnet agent lands under the floor. The general rule: when a constant is only correct per-variant, the base default must be *absent* and derived, never a middle number that looks harmless — and a test that supplies the value it asserts is testing the constructor, not the invariant.

## A retried API call is billed twice, so meter every attempt

`_meter()` read only the final message, so a call that truncated and retried reported one attempt's tokens against two attempts' spend — and a `FAIL_CLOSED` agent raised before its usage was recorded at all, so an aborting CIO reported `$0` for two full 4000-token Sonnet calls. Cost metering exists to make drift visible (PLAN.md §3.6), and retry storms are exactly the drift it should surface, so the meter must sum attempts and the abort path must carry usage out on the exception. Watch for this wherever a failure path returns early: the cheapest-looking branch is the one that already spent the money.

## `.claude/settings.json` deny rules for `Write`/`Edit` match by filename anywhere, not by path

`"Write(./main.py)"` was meant to protect only the v2 root entrypoint but also blocked `bot/main.py` — the `./` prefix does not anchor to the repo root the way it looks like it should. Worse: guessing at a rooted syntax (`//main.py`, modeled on the settings schema's own `Edit(//etc/*)` example) didn't error and didn't warn — it silently matched *nothing*, deprotecting the root file entirely rather than narrowing the match. This was only caught because a test write was immediately followed by `git status`/`git diff` before anything got staged. **Never guess at permission-glob syntax against a file whose protection actually matters; verify the *protected* side still blocks, not just that the *target* got unblocked** — a deny rule fails silently in both directions (over-broad and no-op), and only a `deny` rule with zero prompt gives you no signal either way at the point you change it.

## alpaca-py has no public `paper` attribute, and its `_base_url` hides the host behind an Enum

The Phase 3 spec said the Trader's fuse must check "the client's `paper` attribute is `True`". `TradingClient` does not have one — it converts the constructor flag into `_sandbox` plus a `BaseURL` member, and `BaseURL` is a plain `Enum`, so `str(client._base_url)` is `"BaseURL.TRADING_PAPER"` and the hostname never appears. A fuse written from the spec's wording, and tested only against a fake built to satisfy it, would have refused the *real* client on every live session — a safety guard whose failure mode is "never trades", discovered in production. Read `.value` before matching a URL, and **test a guard against the real object, not only against the double that was written to pass it.**

## Alpaca daily bars include a partial bar for the session in progress

During market hours the last bar is today, still forming. Treat it as a completed close and "yesterday's close" silently becomes *today's own price*: the day move reads 0%, momentum windows shift by one session, and every number still looks plausible. Windows must be computed over bars strictly before the session date, with the live trade price as the endpoint. Applies to any provider that serves an in-progress candle, which is most of them.

## A fallback price and the close it is compared against must not come from the same bar

When the live price feed is empty, the obvious fallback is "use the last bar's close" — and the obvious previous close is also "the last bar's close". Both fallbacks are individually reasonable and together they compute `(x - x) / x`, so every day move, index quote and VIXY change reports exactly **0.0%**. That is strictly worse than reporting nothing: `None` says "no signal today", `0.0` tells the Risk Manager volatility was flat on a day it spiked. This shipped in three places at once (holdings, the index strip, the regime input) despite a test and three paragraphs of documentation all asserting it must never happen — the test passed only because the fixtures contained no VIXY bars at all, so the branch was never reached. **When a value and its baseline share a fallback chain, they collapse; step the baseline back a source, and make sure the degenerate fixture actually exercises the branch rather than skipping it.**

## `endswith` and `in` are the wrong matchers for a status field

`str(asset.status).lower().endswith("active")` was written to tolerate alpaca-py rendering its enum as `"AssetStatus.ACTIVE"`. It also returns `True` for `"inactive"` — so a delisted asset cleared the status limb of Compliance rule 4, a gate whose own docstring says it must never fail open. Read `.value` off the enum and compare with `==`. The general rule: a loose matcher chosen to absorb one formatting quirk will absorb the negation of the thing being matched too, and status fields almost always have a negated form one prefix away.

## Prompt rules that nothing else can check need a test, or they erode

PLAN.md §7's rules 7 and 8 — never ask a model to show its reasoning, keep prompts short — have no failure signal at all. A prompt that drifts into "think through this step by step" over six months of edits produces slightly worse output forever and nothing ever flags it. So both are asserted mechanically: every prompt file is grepped for seven reasoning-echo phrases and held under 500 words. Cheap, and it converts a style rule that depends on whoever edits next into a build error. The general form: **when a guideline's only enforcement is the discipline of the next person to touch the file, spend the ten lines on a test.**

## Fail-open only works if the downstream agent is told it happened

The Researcher fails open, so the CIO can be handed no briefing at all. Rendering that as an empty "briefing" section is worse than useless — it reads as *"there was no news today"*, which is a substantive and false claim, and the CIO will reason from it. The absent case has to be stated as a fact ("the Researcher failed; you have no news input this session") along with what to do about it. Applies to every fail-open path in this system: a silent gap is indistinguishable from a confident empty answer, and the consumer cannot tell them apart.

## A filter has no failure signal, so the fixture must contain something it has to reject

The Challenger must not see the CIO's thesis (PLAN.md §7 rule 4). Leak it in and nothing breaks: the call succeeds, rebuttals come back, the transcript reads normally, and the firm has quietly stopped doing fresh-context verification. Two things make that testable rather than aspirational. **A whitelist, not a blacklist** — a blacklist is correct only until `schemas/cio_proposals.json` grows a field, at which point the new field flows straight through and nothing fails; with a whitelist, forgetting to update the filter means the Challenger sees *less*, which is the safe direction. And **a negative control**, because a filter test that only asserts absence passes just as happily on a filter that removed everything. Both directions get an assertion: no thesis, and still the ticker, action and size.

Phase 8 found the same shape three more times, and they were the *only* three survivors of
sixteen mutations. Every one was a narrowing step whose removal produces **more** output rather
than an error: the benchmark's `withinWindow` clip (drop it and a 1W panel quotes a month of
market return against a week of the book's), the report-card reader's `role === "report_card"`
gate, and the watchlist's "not already held" exclusion. Each had tests, each test asserted what
*was* there, and no fixture contained a single member the filter was supposed to reject — so
deleting the filter changed nothing anyone was looking at. **The general rule: a filter is only
tested by an input it must throw away.** Put the out-of-window mark, the misfiled role and the
held ticker in the fixture, then assert their absence.

## A floor that only clears once the firm has history is a floor that fails on day one

The shared block measured ~5,000 tokens against the recorded fixtures and passed the 4096-token C1 gate. Rebuilt with **no memory files and dead feeds** — a first run, or any session where the wire is down — it measured 1,566, and caching would have silently stopped happening on exactly the sessions where something had already gone wrong. A size gate has to be measured in the *smallest legitimate state*, not the usual one. The fix is the one C1 already names: pad with standing material (the charter, and now `bot/prompts/handbook.md`) rather than trimming session data, so the constant part carries the floor on its own and no feed's weather can drop the block under it.

## An absent input means different things to different callers, and one string cannot say both

Phase 4a's rule — state an absence as a fact, never render it as an empty section — is only half of it. The CIO's no-briefing text said "the Researcher failed and the firm has no news input", which is true at the open and **false every single afternoon**: the Researcher does not run at the close, by design. Same `None`, two different facts, and the wrong one is a confident claim about the firm's own process that the CIO would reason from. Where a stated absence is shared by more than one caller, the statement belongs to the caller, not to the value.

## A model's verdict is guidance until code applies it, and a partial verdict must fail toward less

The CIO prompt says a Risk veto stands and the Risk prompt says `adjusted_alloc` is the size it will accept. Nothing enforced either: Compliance is the only other gate and it knows nothing about Risk, so a vetoed ticker reached the broker whenever the model chose to argue. `apply_risk_verdicts` now drops vetoes and clamps downsizes in Python, and every branch of it only ever *reduces* what gets placed — `min(requested, adjusted)`, because taking Risk's number literally would **raise** an order the CIO had already sized smaller, and a downsize carrying no usable number drops the order outright, because objecting to a size while naming no acceptable size is not consent to the original.

## Fail-closed is a property of the pipeline, not of the exception

`pytest.raises(SessionAborted)` proves an agent raised; it does not prove no trades were placed, which is what "Risk fails closed" actually promises. The test that means something runs Risk → Compliance → Trader with the Trader's fuse *live* (`DRY_RUN=0`, a key set, a paper client) and asserts `assert_no_orders()`, paired with a control proving that same path really does place two orders when Risk answers. Without the control the assertion is satisfied by any of: the fuse blocking everything, Compliance denying everything, or the Trader being wired up wrong — none of which is the property under test.

## A `schedule:` event carries no inputs, so a dispatch-only workflow breaks the day you schedule it

`trade_v3.yml` was built `workflow_dispatch`-only and read `${{ inputs.session }}`. On a
`schedule` event that expression is the **empty string** — so `--session ""` exits 2 on an
argparse `invalid choice` and every scheduled run dies at the first step, having placed nothing
and committed nothing. Adding the cron is therefore not the small change it reads as: it changes
the trigger, and the trigger is what populates `inputs`. Worse in the same expression set,
`inputs.dry_run == 'true'` is *false* when the input is absent, so the dry-run ternary fell
through to **live** — the safe-looking default was safe only because nobody had scheduled it yet.
Derive session and dry-run from `github.event_name`/`github.event.schedule`, and test the
expressions against an absent input, not only against the dispatch form you have been running.

## Resolve DST by UTC offset, never by comparing the wall-clock hour

Two crons an hour apart cover both halves of the year, and the run has to drop the wrong one.
The obvious guard — "run only if it is 09:xx in New York" — is wrong here, because cron fires
15–50 minutes late routinely, so it skips exactly the late runs that lateness lesson exists to
protect. `TZ=America/New_York date +%z` is a property of the *date*, not of the minute the runner
happened to start, so lateness cannot move it. (DST switches on a Sunday, so a `1-5` cron never
fires inside the ambiguous hour.) The general form: when guarding a schedule, key on something
the delay cannot change.

## `effort=None` is not "less thinking" — it's the model's own default, which is `high`

The CIO's Sonnet calls omit `output_config.effort` on purpose (C4: effort is Sonnet-only, and the
CIO's constructor accepts one but wasn't given one). It is tempting to read an omitted `effort` as
"minimal" or "whatever's cheapest" — it isn't. Anthropic documents an omitted `effort` on
`claude-sonnet-5` as equivalent to its `high` default. A live CIO call that truncates at
`max_tokens` is therefore not running under-strength; it is running at full documented strength
and still not fitting. Don't diagnose a token-budget failure by reaching for `effort` first —
check what the omitted value actually resolves to before assuming it's the lever.

## A fixture that returns canned text can't exercise a truncation branch, no matter how good the fixture is

`FakeAnthropicClient` was built carefully (three failure modes, configurable usage, canned
responses authored against real schemas) and every CIO test in three phases passed. None of that
tests actual thinking-token consumption, because the fake never simulates thinking — it returns
finished text instantly. The first real `claude-sonnet-5` call this project ever made truncated at
exactly `max_tokens` on both the original attempt and the retry, on a config value (`CIO_MAX_TOKENS
= 4000`) that three separate code reviews had already looked at and signed off. This is the same
shape as the earlier VIXY-bars and hardcoded-`"active"`-status misses: a fixture that structurally
cannot reach a branch proves nothing about that branch, and a value chosen to satisfy the *fake*
is not evidence it satisfies the *real* API. Any config value tuned against real model behavior
(token budgets, effort levels, thinking configuration) needs a live smoke test before it's trusted,
not just a green fixture suite — `tools/live_smoke.py` exists for exactly this and should have run
before Phase 5, not during it.

## A diff that touches every line isn't necessarily a rewrite — check what actually changed

The phase-5 cutover edit (`9550051`) added four `cron:` lines and removed one `schedule:` block —
a small, reviewable change. What actually got committed also flattened every second-level key in
both workflow files to column 0 (`on`/`schedule`, `permissions`/`contents`, `jobs`/`trade`/`steps`),
which is invalid YAML. The diff's line count (~470 changed across two files) looked like the kind
of diff that gets skimmed rather than read, and the real semantic change — four cron lines — was
buried inside hundreds of pure re-indents. GitHub caught it fast here only because the cutover
commit itself triggered a push-validated run that failed in 0s; a less-active workflow, or an edit
that landed outside market hours, could have sat broken until the next scheduled window with no
signal at all. Before any edit to `.github/workflows/*.yml` goes near a `schedule:` block, parse it
(`python -c "import yaml; yaml.safe_load(open(f))"` or `gh workflow view`) and check the diff isn't
mostly indentation noise hiding the one real line.

## A verification command that writes into the live data directory will eventually eat live data

`CLAUDE.md`'s documented gate has run `python -m bot.main --dry-run --fixtures ... --session open`
every phase since 4c, with no `--data-dir`. It defaults to `data/`. `run_session` deliberately
writes the transcript and the dashboard even on a fixture run — they are outputs, not memory, and
the contract gate reads them — and the transcript filename is `<date>-<session>.json`. So the
moment the bot went live on a cron, running the documented verification command **overwrote that
day's real session transcript with fixture output**: `2026-08-20-open.json` went from `mode: live,
cost $0.1818` to `mode: dry_run, cost $0.0283`, and the close session with it. Both were recovered
from git, which is the only reason this is a lesson and not an incident.

The `memory_writes=False` guard that protects `trades.json` / `lessons.json` / `theses.json` did
exactly its job and was never the issue — the gap was the files deliberately left *outside* that
guard. A fixture run is only safely offline with respect to the network; with respect to the
filesystem it is a real writer pointed at the real directory. The gate now passes `--data-dir` to a
scratch path and validates both that and `data/`.

## An "irreplaceable track record" that is actually a rolling window is worse than either

`memory.json` was documented as "an irreplaceable 34-trade track record", read-only, migrated once
in Phase 2. Three things turned out to be wrong at once. It kept growing (v2 traded until the
2026-08-19 cutover, so 34/13/12 became 40/19/12 and five tests had been failing on `main`). It also
kept *shrinking* — v2 rolls all three of its lists at different depths, so `strategy_notes` holds
only the most recent 12 and `realized_pl` now carries five entries whose SELL row has already
scrolled out of `trade_log`. And because the one-shot migration ran mid-stream, 20 v2 trades between
2026-08-07 and 2026-08-19 never reached `data/trades.json` at all — the firm's blotter had a hole
across exactly the v2→v3 transition.

The repair is the interesting part: **neither file was complete on its own.** `data/trades.json`
held trades `memory.json` had already forgotten, and `memory.json` held trades that had never been
migrated. Only a merge produced the full record. So the migration was rewritten to merge and be
idempotent rather than to overwrite — which also removed a live footgun, since running the original
`run_migrate` today would have silently deleted every v3 fill. A snapshot taken while the source is
still moving is not a snapshot, and a one-shot migration tool that outlives its one shot is a
loaded gun pointed at the data it was written to save.

## Mutation testing finds tests that pass for the wrong reason, not just missing tests

Sixteen mutations, fourteen caught on the first pass. Both misses were tests that existed, read
correctly, and could not fail. The sticky-invalidation test set the price *above* the level, so
"the flag survives" was true whether or not the guard existed — the branch that matters is a
re-check while the price is **still** breached, where a missing guard re-dates the first-fired
stamp and silently downgrades `held_past_invalidation` to `invalidation_hit`, erasing the
accusation. And the "bare numbers never become a level" test asserted against the `$` fast-path
rather than the regex that actually enforces it, so deleting the line under test changed nothing.

Two further mutations were no-ops that taught something anyway: one proved the `$` guard is
genuinely dead code for correctness (now commented as such), and one proved `qty` in the migration's
identity key is defensive rather than observed — no two rows in `memory.json` share date, session,
ticker and action, so the test docstring claiming otherwise was simply false and was corrected. A
mutation that cannot fail is as informative as one that does; it tells you which line you actually
depend on.

## Fixtures at the two extremes leave the shape you actually ship untested

Phase 7's dashboard suite was 46 tests green on the first attempt, against a golden fixture and a
degenerate one. Twelve mutations later, six had survived — and the six were not scattered. Four
were in `format.ts`, which had no test file of its own and was covered only incidentally, through
whichever values the two fixtures happened to carry: `pct(null)` could return `0.00%`, `direction`
could collapse unknown into flat, `clockET` could drop `America/New_York`, and `shortDate` could
parse in local time and slip every label back a day — all with the suite still green.

The other two mattered more. Deleting the **DERIVED** stamp from the equity panel and the
**"carried from"** stamp from the Top Story hero both changed nothing, because neither fixture
exercises the path they label. `dashboard_golden` has a real Alpaca series and a current story;
`dashboard_degenerate` has too few marks to derive anything at all. But *every real session today
sits between them* — `equity.series` is empty because `bot/main.py` leaves it so, and `top_story`
is blank at the close because the Researcher runs at the open only. So the one shape the terminal
renders every single afternoon had no test, and the two labels that are the entire justification
for showing derived data instead of a blank panel could be deleted without a sound. Golden-and-
degenerate is a tempting pair because it feels like the extremes bracket the middle. They do not:
a fallback is invisible in the happy fixture and unreachable in the empty one, and the honesty
label on a fallback is only ever load-bearing in the case neither fixture contains. Fixture the
*live* shape, third, explicitly.

## A build output inside the project root can break the dev server, and blame the app for it

`npm run snapshot` writes a self-contained `dashboard/snapshot/aarya-terminal.html` with the whole
bundle inlined. Vite's dependency scanner crawls every `.html` under the root, so the next
`npm run dev` fed that output back to esbuild as a source entry and died with
`Expected ")" but found "module"` — pointing at the inlined `<script type="module">` tag. The file
is gitignored, so nothing in the repo hints at where the error comes from, and the message reads
like a syntax error in the app. Fixed with `optimizeDeps: { entries: ["index.html"] }` and a
watcher ignore. Generated artifacts that live inside the source tree are inputs to every tool that
globs, whether or not they are inputs to yours.

## Role-scoped queries cannot see content that belongs to no region

141 DOM assertions, all of the form "inside the Equity panel, find X". Not one of them could
notice that the ticker tape — the only thing on the page outside a panel — sat in no landmark at
all, because every query starts *from* a landmark and the leftovers are unreachable by
construction. An axe-core run in jsdom found it on the first pass (`region: all page content
should be contained by landmarks`), and the fix was one `<section aria-label>`. Worth knowing
what that run can and cannot claim: in jsdom it decides structure — landmarks, headings, list
semantics, accessible names, ARIA that does not mean what it looks like — and it decides nothing
about contrast or focus order, because no styles are computed. So disable those rules explicitly
rather than filtering their results out of the assertion; a disabled rule is visible in the
config, a filtered violation is not.

## `String.replace` expands `$&` in a replacement *string*, so never inline code with one

`npm run snapshot` produced a file that opened to a wall of raw JavaScript for two whole phases,
and every check it had passed: 430 KB, exit 0, eight sessions, the right trade count. The bundle
was passed as the *replacement string* of a `.replace()`, and a minified React chunk contains
`$&` — which expands to the matched text, here the `<script src=...></script>` tag being replaced.
That closed the module block mid-file and dumped the remaining 240 KB onto the page as text. A
replacer **function** is passed through verbatim; the string form is only ever safe for content
you control. Sitting beside it, a second no-op: `.replace(/</g, "<")` had been written with
the escape *evaluated*, so it replaced `<` with `<`. Both are the same mistake — a string that
looks like data being read as syntax — and both are invisible to a byte count. Verify a generated
artifact by asserting the property it promises (here: exactly two `</script>`, no external
`src=`), never by checking that it is large and the exit code was zero.

## A "does it look right" check needs the states the live data never reaches

A snapshot opened in a browser is what finally caught the inliner bug, after 141 green DOM
assertions and a clean axe run. But live data covers only the states the firm is *currently* in:
today it proposes nothing, so the verdict stamps, a populated events strip, a watchlist and the
high-conviction chip were all rendering their empty branch, and looking at the live snapshot
confirms nothing about any of them. The fix is cheap — inline the golden fixture through the same
build, view that too — and it is the visual counterpart of the fixture lesson two entries up:
the shape you ship is neither the happy one nor the empty one, and a look-around that only ever
sees one of them is a look at a third of the app.

## A test that reads the default `data/` directory sees whatever the laptop's background jobs wrote last

Once the collector and the weekly review write into `data/` on the same machine that runs `pytest`, every test that gathers with the default data directory reads a different wire and playbook depending on when the timers last fired. It passes at 09:00 and fails at 09:40, which looks like flakiness and isn't. `tests/conftest.py` now pins the wire and the playbook off whenever a test uses the default `data/`, and tests that need them pass their own `tmp_path`. The general rule: any file a background job writes must be either injected or pinned in tests, never read from its live path.

## A permanent fallback written under time pressure replaces a better answer that was minutes away

The first collector run had a 4-minute sentiment budget. The model scored 100 headlines, and the lexicon scored the other 140 *permanently*. Because scored items are never re-read, the model would never have looked at them. The fix is to leave over-budget items unscored, so the next run takes them, and to use the fallback only when the primary is actually down. Applies to any "budget exhausted, so degrade" path whose output is stored rather than recomputed.

## An ordering quirk fixed in one consumer stays live in every other consumer of the same files

`<date>-close.json` sorts before `<date>-open.json`. The dashboard's session picker and `recent_transcripts` both documented this and handled it. Then `bot/weekly.py` wrote a fresh `sorted(glob)[-1]` and fed the Weekly Reviewer the morning's pre-trade book as "the book now". The Reviewer then filed an owner request over a discrepancy that existed only in its own input. Nothing failed: the book was plausible, just a session stale. When a naming scheme has an ordering trap, give it one shared sort key and grep for every other `sorted(...glob(...))` over the same files. A docstring at one call site protects only that call site.
