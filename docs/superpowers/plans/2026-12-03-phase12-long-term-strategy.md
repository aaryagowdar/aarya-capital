# Phase 12 — Long-term Strategy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the firm five self-adjusting portfolio sleeves, tagged positions with horizons, a strategy journal, curated beliefs, a per-sleeve scorecard, a Compliance-rule-8 drawdown brake, an evidence-armed strategy switch, and a wishlist of tools for the owner.

**Architecture:** One new pure module, `bot/allocation.py`, owns sleeve math, guard rails, drawdown/brake and the ALLOCATION block. `bot/journal.py`, `bot/beliefs.py` and `bot/wishlist.py` own the three new `data/strategy/*.json` files. Sessions read all of it at gather time (frozen into the shared block). Compliance gets rule 8. The Saturday review (`bot/weekly.py`) writes allocation, journal verdicts, beliefs and requests through the existing guard/publish path.

**Tech Stack:** Python 3 stdlib + existing deps, pytest, JSON Schema, React/Vite/TS dashboard.

**Spec:** `docs/superpowers/specs/2026-12-03-phase12-long-term-strategy-design.md`. Read it first. Its "Decisions settled after the builder review" section is binding.

**Working dir:** a git worktree on branch `feat/v4-phase12-long-term`.
- Python: `"../ai-paper-trader/.venv/bin/python"`. Every `pytest` below means `"../ai-paper-trader/.venv/bin/python" -m pytest`.
- Dashboard: symlink `dashboard/node_modules` → `../../ai-paper-trader/dashboard/node_modules` before Task 12.
- **Never** run anything in the main checkout. Never `git push`.

## Global Constraints

- Sleeves, exactly: `core`, `dividend`, `safe`, `tactical`, `speculative`. Horizons: `weeks`, `months`, `years`.
- **Seed:**

  | Sleeve | Target | Band |
  |---|---|---|
  | core | 40 | 30–50 |
  | dividend | 20 | 10–30 |
  | safe | 15 | 5–25 |
  | tactical | 15 | 5–25 |
  | speculative | 10 | 0–20 |

- **Guard rails (owner-owned code constants):** speculative target ≤ 20; core+dividend+safe ≥ 40.
- **Change limits:** weekly step ≤ 5 points per sleeve; switch step ≤ 20.
- **Cash:** cash counts toward `safe` up to 3% of the book; the rest is "idle cash".
- **`review_by` offsets:** weeks = +14 days, months = +61, years = +183. A thesis is `stale` when > 14 days past `review_by`.
- **Brake:** engages at drawdown ≥ 15% from the laptop-era peak (`ERA_START = "2026-11-30"`), releases when < 10%. Peak = max transcript `equity_snapshot.portfolio_value` since `ERA_START`, together with the current value.
- **Rule 8:**
  - Brake on: deny BUY tagged `speculative`/`tactical` (untagged = `tactical`). Deny BUY tagged `core`/`dividend` unless the ticker is an ETF or S&P 500 member (unknown → deny).
  - Always: BUY tagged `safe` must be in `SAFE_ALLOWLIST = {"SGOV","BIL","SHV","USFR","TFLO"}`.
  - Re-tags get the same checks.
- **Switch arms when any of these hold:**
  - laptop-era book excess vs SPY < −3.0 over the trailing 42 days, **and** at least 42 days of laptop-era equity exist;
  - ≥ 2 journal entries marked `failed` within the last 28 days;
  - the brake was on at any session since the last review.
- **Memory caps:**
  - Beliefs ≤ 12 live.
  - Requests ≤ 3 new per week; a request open > 56 days is flagged stale.
  - Journal `check_by` ≥ opened + 14 days.
  - Journal metrics enum: `sleeve_excess_vs_spy`, `book_excess_vs_spy`, `max_drawdown`, `idle_cash`, `hit_rate`, `judgment`.
  - Request kinds: `data_feed`, `tool`, `agent`, `rule_change`, `other`. Request statuses: `proposed`, `accepted`, `declined`, `built`.
- **Invariants:**
  - The shared block stays deterministic, with no clock.
  - Every new reader fails soft (returns the default and logs `[warn]`).
  - The Reviewer fails open.
  - Structured-output schemas get no min/max, and `additionalProperties: false` on every object.
- **Missing tags:** old data without tags is treated as `tactical`/`weeks`.
- **Commits:** every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A playbook with no `allocation`.** This happens on day one and with a Reviewer on the old schema. Sessions render the seed, and the weekly step limit measures from the seed. Covered by a test in Task 1.
2. **Targets that don't sum to 100, negative or NaN targets, or a band with min > max from the Reviewer.** Normalise and clamp; never crash or reject the playbook. Task 1.
3. **Brake state flapping between sessions.** A drawdown of 12% after 16% stays on; 9% releases. Missing `brake.json` means previously off. Task 1.
4. **An open-session final order for a ticker the CIO never proposed.** Its sleeve comes from the order itself, not the proposal; with no sleeve it is `tactical`. Task 3.
5. **A held position with no thesis, plus cash > 3%.** It counts as tactical drift, and idle cash is reported separately, not as `safe`. Task 1.

---

### Task 1: `bot/allocation.py`: sleeve math, guard rails, brake, ALLOCATION block

**Files:**
- Create: `bot/allocation.py`
- Test: `tests/test_allocation.py`

**Interfaces — Produces:**
- `SLEEVES: tuple[str, ...]`, `HORIZONS: tuple[str, ...]`, `REVIEW_DAYS: dict[str,int]`, `SEED: dict[str, dict]` (each `{"target_pct","min_pct","max_pct","why"}`), `SAFE_ALLOWLIST: frozenset[str]`, `SPECULATIVE_MAX=20.0`, `STEADY_MIN=40.0`, `WEEKLY_STEP=5.0`, `SWITCH_STEP=20.0`, `CASH_BUFFER_PCT=3.0`, `BRAKE_ENGAGE_PCT=15.0`, `BRAKE_RELEASE_PCT=10.0`, `ERA_START="2026-11-30"`.
- `norm_sleeve(v: Any) -> str` and `norm_horizon(v: Any) -> str`: unknown values give `"tactical"` / `"weeks"`.
- `review_by(opened: str, horizon: str) -> str`: ISO date.
- `current_targets(playbook: dict | None, data_dir: Path) -> dict[str, dict]`: the playbook's `allocation` if valid, else `allocation_seed.json`, else `SEED`.
- `clamp_targets(proposed: dict, previous: dict, *, step: float) -> tuple[dict, list[str]]`: returns clean targets plus human-readable notes on every clamp.
- `actual_weights(portfolio: dict, theses: dict) -> dict`: returns `{"sleeves": {sleeve: {"pct", "tickers": [..]}}, "idle_cash_pct": float, "cash_pct": float}`.
- `peak_equity(transcripts_dir: Path, current_value: float) -> float`.
- `brake_state(current_value: float, peak: float, previously_on: bool) -> dict`: returns `{"on": bool, "drawdown_pct": float, "peak": float}`.
- `load_brake(data_dir) -> dict` and `write_brake(data_dir, state: dict, *, date: str) -> None`: file `data/strategy/brake.json`, which keeps `on_dates: list[str]` (dates the brake was on, last 60).
- `compute_state(portfolio, theses, playbook, data_dir) -> dict`: returns `{"targets", "actual", "brake", "version"}`. This is what `SessionData.allocation` holds.
- `render(state: dict, due: list[dict]) -> str`: the ALLOCATION block as in spec §3. `due` = theses past `review_by`, as `[{"ticker","review_by","stale"}]`.

**`clamp_targets` algorithm** (the signature and tests don't determine it):
1. For each sleeve:
   - `t = proposed[s].target_pct` if it is a finite number, else `previous[s].target_pct`;
   - clamp `t` into `[prev - step, prev + step]` and then into `[0, 100]`.
2. `speculative = min(speculative, SPECULATIVE_MAX)`.
3. If `core + dividend + safe < STEADY_MIN`, add the deficit to `safe`.
4. `r = 100 - sum`:
   - if `r > 0`, add it to `safe`;
   - if `r < 0`, subtract from `tactical`, then `speculative`, `core`, `dividend`, `safe`, each floored at 0.
5. Bands:
   - `min_pct` = the given value if finite, else `t - 10`;
   - `max_pct` likewise, else `t + 10`;
   - clamp both to `[0, 100]`; swap them if min > max; widen so that `min ≤ t ≤ max`;
   - speculative `max_pct ≤ SPECULATIVE_MAX`.
6. Round targets to 1 decimal. Keep `why` (str, ≤ 300 chars). Each clamp in steps 1–4 appends a note: `"core: 52.0 -> 45.0 (5-point weekly limit)"`.

**Actual weights:**
- Sleeve per position comes from `theses["open"]` (`norm_sleeve(t.get("sleeve"))`). A held ticker with no thesis is `tactical`.
- `pct` = `current_value / portfolio_value * 100`.
- Cash up to 3 points of the book counts toward `safe`; the remainder is `idle_cash_pct`.

- [ ] **Step 1: Write failing tests** in `tests/test_allocation.py`:

```python
def test_no_playbook_allocation_falls_back_to_seed(tmp_path):
    t = current_targets(None, tmp_path)
    assert {s: t[s]["target_pct"] for s in SLEEVES} == {"core": 40, "dividend": 20, "safe": 15, "tactical": 15, "speculative": 10}

def test_step_limit_clamps_each_sleeve():
    new, notes = clamp_targets({"core": {"target_pct": 60}, "speculative": {"target_pct": 0}}, SEED, step=5)
    assert new["core"]["target_pct"] == 45.0 and any("core" in n for n in notes)

def test_switch_step_allows_20():
    new, _ = clamp_targets({"core": {"target_pct": 60}, "tactical": {"target_pct": 0}, "safe": {"target_pct": 0}}, SEED, step=20)
    assert new["core"]["target_pct"] == 60.0

def test_rails_speculative_cap_and_steady_floor():
    prev = {**SEED, "speculative": {**SEED["speculative"], "target_pct": 20}}
    new, _ = clamp_targets({"speculative": {"target_pct": 35}, "core": {"target_pct": 0},
                            "dividend": {"target_pct": 0}, "safe": {"target_pct": 0}}, prev, step=100)
    assert new["speculative"]["target_pct"] <= 20
    assert new["core"]["target_pct"] + new["dividend"]["target_pct"] + new["safe"]["target_pct"] >= 40

def test_garbage_targets_normalise_to_100():
    new, _ = clamp_targets({"core": {"target_pct": float("nan")}, "dividend": {"target_pct": -5},
                            "safe": {"target_pct": "x", "min_pct": 30, "max_pct": 10}}, SEED, step=5)
    assert abs(sum(new[s]["target_pct"] for s in SLEEVES) - 100) < 0.05
    assert new["safe"]["min_pct"] <= new["safe"]["target_pct"] <= new["safe"]["max_pct"]

def test_untagged_holding_is_tactical_and_cash_beyond_buffer_is_idle():
    portfolio = {"portfolio_value": 100000, "cash": 20000,
                 "holdings": [{"ticker": "XYZ", "current_value": 80000, "quantity": 1}]}
    a = actual_weights(portfolio, {"open": [], "archived": []})
    assert a["sleeves"]["tactical"]["pct"] == 80.0
    assert a["sleeves"]["safe"]["pct"] == 3.0 and a["idle_cash_pct"] == 17.0

def test_brake_hysteresis():
    assert brake_state(84, 100, False)["on"] is True      # -16%
    assert brake_state(88, 100, True)["on"] is True       # -12%, stays on
    assert brake_state(91, 100, True)["on"] is False      # -9%, releases
    assert brake_state(88, 100, False)["on"] is False     # -12%, never engaged

def test_peak_reads_era_transcripts_only(tmp_path):
    # write 2026-11-20-open.json (pv 200000), 2026-12-01-open.json (pv 105000)
    assert peak_equity(tmp_path, 103000) == 105000

def test_render_is_deterministic_and_names_brake():
    state = compute_state(PORTFOLIO, THESES, None, tmp_dir)   # module-level fixtures
    assert render(state, []) == render(state, []) and "brake at -15%" in render(state, [])

def test_review_by_offsets():
    assert review_by("2026-12-01", "weeks") == "2026-12-15"
    assert review_by("2026-12-01", "years") == "2027-06-02"
```

- [ ] **Step 2:** Run `pytest tests/test_allocation.py -q`. Expected: FAIL with an ImportError.
- [ ] **Step 3:** Implement `bot/allocation.py` per the interfaces above. Use the module docstring for the why: the safety rails are owner-owned, and targets belong to the firm.
- [ ] **Step 4:** Run `pytest tests/test_allocation.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: allocation module - sleeves, guard rails, drawdown brake`.

### Task 2: Schemas and fixtures: `sleeve`/`horizon` on proposals and orders, plus `retags`

**Files:**
- Modify: `schemas/cio_proposals.json` and `schemas/cio_orders.json`
- Modify: `tests/fixtures/agent_responses/cio_proposals__claude-sonnet-5.json` and `cio_orders__claude-sonnet-5.json`, plus any other fixture that `python -m tools.validate_fixtures tests/fixtures/` flags
- Test: `tests/test_validators.py` (extend)

**Interfaces — Produces:**
- Each proposal and each order item **requires** `sleeve` (enum of `SLEEVES`) and `horizon` (enum of `HORIZONS`).
- `cio_orders` gets an optional top-level `retags`: an array of `{ticker, sleeve, horizon, reason}`, all required inside the item. Because structured outputs need it, add `retags` to `required` and document that an empty list is normal.

- [ ] **Step 1:** Add the test `test_cio_schemas_require_sleeve_and_horizon`. It loads both schemas, asserts `"sleeve"` and `"horizon"` are in each item's `required`, that the enums equal `list(SLEEVES)` / `list(HORIZONS)`, and that `"retags"` is in `cio_orders` `required`.
- [ ] **Step 2:** Run `pytest tests/test_validators.py -q`. Expected: FAIL.
- [ ] **Step 3:** Edit the schemas. Add `sleeve`/`horizon` to every fixture proposal and order: SPY/MSFT → core/years, JNJ → dividend/years, others → tactical/weeks. Add `"retags": []` to the orders fixtures.
- [ ] **Step 4:** Run `pytest -q && "../ai-paper-trader/.venv/bin/python" -m tools.validate_fixtures tests/fixtures/`. Expected: all pass, fixtures 86/86 (or the new total).
- [ ] **Step 5:** Commit: `feat: CIO proposals and orders carry sleeve and horizon; orders carry retags`.

### Task 3: Tags flow through Compliance, Trader and theses; re-tags; `review_by`

**Files:**
- Modify: `bot/agents/compliance.py` (`SizedOrder` gains `sleeve: str = "tactical"`, `horizon: str = "weeks"`; `_evaluate` reads them with `norm_*`)
- Modify: `bot/agents/trader.py` (`_record` emits `sleeve`, `horizon`)
- Modify: `bot/pipeline.py` (`proposals_as_orders` copies `sleeve`/`horizon` from the proposal)
- Modify: `bot/theses.py` (`_open_thesis` writes `sleeve`, `horizon`, `review_by` from the **record** first, then the proposal, then defaults; `_archive` keeps them; new `apply_retags`; `render_open_theses` shows sleeve, horizon and `REVIEW DUE`/`STALE`)
- Modify: `schemas/theses.json` (open and archived records gain optional `sleeve`, `horizon`, `review_by`, `retag_history`; not required, for back-compat)
- Test: `tests/test_theses.py`, `tests/test_pipeline.py`

**Interfaces — Produces:**
- `apply_retags(theses: dict, retags: list[dict], *, date: str, check: Callable[[dict], str | None]) -> tuple[dict, list[str]]`.
  - `check` returns a denial reason or `None` (it comes from Compliance, Task 4).
  - It updates `sleeve`/`horizon`/`review_by` and appends `{"date", "from", "to", "horizon", "reason"}` to `retag_history`.
  - Returns notes, including denials.
  - Re-tagging a ticker with no open thesis is a note, not a change.
- `due_reviews(theses: dict, date: str) -> list[dict]`: returns `[{"ticker", "review_by", "stale": bool}]`, sorted by ticker.

- [ ] **Step 1:** Write the failing tests:
  - `test_open_thesis_takes_sleeve_from_order_record` (a record with `sleeve="core"`, a proposal with `"tactical"` → the thesis is `core`, and `review_by` = opened + 183 days for `years`);
  - `test_final_order_without_proposal_defaults_tactical`;
  - `test_archive_keeps_sleeve`;
  - `test_apply_retags_records_history_and_respects_denial`;
  - `test_due_reviews_flags_stale_after_14_days`;
  - `test_proposals_as_orders_carries_sleeve`;
  - `test_old_thesis_without_tags_renders_as_tactical`.
- [ ] **Step 2:** Run `pytest tests/test_theses.py tests/test_pipeline.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement. Order of precedence for a thesis's sleeve: blotter record → proposal → `tactical`.
- [ ] **Step 4:** Run `pytest -q` (full suite) and `python -m tools.validate_contracts data/`. Expected: PASS, with old records still valid.
- [ ] **Step 5:** Commit: `feat: sleeve and horizon on every thesis; retags; review-by dates`.

### Task 4: Compliance rule 8: the drawdown brake and safe allowlist (DECISIONS C13)

**Files:**
- Create: `bot/reference/sp500.txt` (one ticker per line, committed) and `tools/fetch_sp500.py` (one-off refresher: fetches the Wikipedia S&P 500 constituents table with a generic User-Agent and writes the file; not run in sessions)
- Modify: `bot/agents/compliance.py`
- Modify: `bot/datafeeds.py` (if needed: `make_broad_checker(asset_namer) -> Callable[[str], bool | None]`, which is ETF-by-name or S&P 500 by list)
- Test: `tests/test_compliance.py`

**Interfaces:**
- Consumes: `SAFE_ALLOWLIST` and `norm_sleeve` from Task 1.
- `Compliance.__init__` gains `brake_on: bool = False` and `broad_checker: Callable[[str], bool | None] | None = None`.
- Rule 8 runs in `_evaluate` after rule 7, for BUYs only:
  1. `safe` and not in the allowlist → deny with: `"rule 8: the safe sleeve holds T-bill/short-Treasury ETFs only (SGOV, BIL, SHV, USFR, TFLO)"`.
  2. If `brake_on` and the sleeve is `tactical`/`speculative` → deny with: `"rule 8: drawdown brake is on - no tactical or speculative buys until the drawdown is under 10%"`.
  3. If `brake_on` and the sleeve is `core`/`dividend` and `broad_checker(ticker)` is not `True` → deny with: `"rule 8: while the brake is on, core and dividend buys must be an ETF or an S&P 500 name"`.
- `check_retag(retag: dict, *, brake_on: bool, broad_checker) -> str | None`: the same three checks for a re-tag. Used by Task 3's `apply_retags`.
- `_rule_name` maps 8.
- `ETF_WORDS`: reuse `_FUND_WORDS`.

- [ ] **Step 1:** Write the failing tests:
  - `test_rule8_safe_requires_allowlist_even_without_brake`;
  - `test_rule8_brake_blocks_tactical_and_speculative_buys`;
  - `test_rule8_brake_blocks_untagged_buy` (untagged → tactical);
  - `test_rule8_brake_allows_sp500_core_and_etf_dividend`;
  - `test_rule8_brake_denies_core_smallcap_and_unknown_broadness`;
  - `test_rule8_brake_never_blocks_sells`;
  - `test_brake_off_control_allows_tactical`;
  - `test_check_retag_into_core_under_brake`.
- [ ] **Step 2:** Run `pytest tests/test_compliance.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement, run `tools/fetch_sp500.py` once, and commit the list. If the fetch fails, stop and log a blocker; do not hand-type the list.
- [ ] **Step 4:** Run `pytest -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: Compliance rule 8 - drawdown brake and safe-sleeve allowlist`.

### Task 5: Session wiring: allocation and beliefs in the shared block, brake to Compliance, re-tags applied

**Files:**
- Modify: `bot/pipeline.py`:
  - `SessionData` gains `allocation: dict` and `beliefs: list`.
  - `gather_session_data` calls `compute_state` and `load_beliefs`.
  - `build_shared_block` inserts `WHAT THIS FIRM HAS LEARNED` (beliefs) right after the charter, and `THE FIRM'S ALLOCATION` right after the playbook. Both have empty-state text.
  - `_settle` passes `brake_on=data.allocation["brake"]["on"]` and a `broad_checker`.
  - `_update_theses` applies `orders.payload["retags"]` on the open session, using `check_retag`.
- Modify: `bot/main.py`: after the session, `write_brake(data_dir, data.allocation["brake"], date=data.date)` and write `data/strategy/allocation_state.json` (`compute_state` output plus `as_of` date) for the dashboard. Both are written in DRY_RUN too (invariant 5).
- Modify: `tests/conftest.py`: pin beliefs off for the default `data/` dir, exactly like the playbook.
- Test: `tests/test_phase12_pipeline.py`

**Interfaces — Consumes:** Task 1's `compute_state`, `render`, `write_brake`; Task 3's `due_reviews`, `apply_retags`; Task 4's `check_retag`; Task 6's `load_beliefs`, `render_beliefs`. **Execute Task 6 before Task 5** (order: 1, 2, 3, 4, 6, 5, 7, ...).

- [ ] **Step 1:** Write the failing tests:
  - `test_shared_block_has_allocation_and_beliefs_sections`;
  - `test_shared_block_byte_identical_across_two_builds`;
  - `test_brake_on_reaches_compliance` (transcripts with a peak ≥ 15% above current → a tactical BUY is denied with rule 8);
  - `test_retags_applied_on_open_session`;
  - `test_main_writes_brake_and_allocation_state_in_dry_run`.
- [ ] **Step 2:** Run `pytest tests/test_phase12_pipeline.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pytest -q && "../ai-paper-trader/.venv/bin/python" -m tools.check_cache_discipline`, then the fixture dry runs from CLAUDE.md with `--data-dir /tmp/p12check`, then `validate_contracts /tmp/p12check`. Expected: all exit 0.
- [ ] **Step 5:** Commit: `feat: sessions see allocation, beliefs and brake; retags applied`.

### Task 6: Journal, beliefs and wishlist stores

**Files:**
- Create: `bot/journal.py`, `bot/beliefs.py`, `bot/wishlist.py`, `deploy/request.sh` (copy the `deploy/veto_playbook.sh` pattern: lock, `python -m bot.wishlist --id R4 --decision accept|decline --note "..."`, commit `data/strategy`, no push)
- Test: `tests/test_memory_stores.py`

**Interfaces — Produces:**
- `journal.py`, file `data/strategy/journal.json`, shape `{"entries": [...]}`:
  - `open_entries(changes: list[dict], *, date: str, journal: dict) -> dict`: appends `H{n}` entries. It clamps `check_by` to ≥ date + 14 days, maps an unknown metric to `judgment`, and maps a `strategy_switch: true` change to `kind: "strategy_switch"` with `check_by` = date + 28 days.
  - `due(journal, date) -> list[dict]`: open entries with `check_by ≤ date`.
  - `measure(entry, card: dict, allocation_state: dict) -> float | None`: numbers from the scorecard (`book_excess_vs_spy` = `firm.era.excess_pct`, `sleeve_excess_vs_spy` = `sleeves[entry.sleeve].excess_pct`, `idle_cash` = `actual.idle_cash_pct`, `max_drawdown` = `brake.drawdown_pct`, `hit_rate` = `agents[entry.agent].hit_rate`, `judgment` → None).
  - `apply_verdicts(journal, verdicts: list[dict], *, date) -> tuple[dict, list[str]]`: verdict `{id, status, reason, extend_days}`. An `inconclusive` verdict with `extend_days` extends the check **once** (`extended: true`), and a second extension is refused with a note.
  - `failed_since(journal, date, days=28) -> int`.
- `beliefs.py`, file `data/strategy/beliefs.json`, shape `{"live": [...], "retired": [...]}`:
  - `load_beliefs(data_dir) -> list[dict]`.
  - `apply(current: dict, proposed_live: list[dict], *, date) -> tuple[dict, list[str]]`. It keeps ≤ 12 (sorted by confidence, then `last_confirmed`, and drops the rest to `retired` with a note). Any previous id missing from `proposed_live` moves to `retired` with `retired_on`.
  - `render_beliefs(live) -> str`, deterministic.
  - Belief fields: `id`, `belief`, `evidence` (list[str]), `confidence` (`low|medium|high`), `since`, `last_confirmed`.
- `wishlist.py`, file `data/strategy/requests.json`, shape `{"requests": [...]}`:
  - `file_requests(store, new: list[dict], *, date) -> tuple[dict, list[str]]`: takes at most 3 per call, dedupes by case-insensitive title against open requests, and assigns `R{n}`, `status: "proposed"`.
  - `decide(store, rid, decision, note, *, date)`.
  - `stale(store, date) -> list[dict]`: proposed for > 56 days.
  - `declined(store) -> list[dict]`.
  - `main(argv)` CLI.
- All loaders return the empty shape on a missing or corrupt file and log `[warn]`.

- [ ] **Step 1:** Write the failing tests:
  - `test_journal_check_by_floor_14_days`;
  - `test_journal_extend_once_only`;
  - `test_journal_measure_book_excess`;
  - `test_failed_since_counts_window`;
  - `test_beliefs_cap_12_retires_overflow`;
  - `test_beliefs_dropped_id_is_retired_not_lost`;
  - `test_wishlist_three_per_week_and_dedupe`;
  - `test_wishlist_decide_and_stale_after_56_days`;
  - `test_corrupt_files_load_empty`.
- [ ] **Step 2:** Run `pytest tests/test_memory_stores.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement. Make `deploy/request.sh` executable.
- [ ] **Step 4:** Run `pytest tests/test_memory_stores.py -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: strategy journal, beliefs and wishlist stores`.

### Task 7: Per-sleeve scorecard and switch arming

**Files:**
- Modify: `bot/scorecard.py`
- Modify: `bot/allocation.py` (`switch_armed`)
- Test: `tests/test_phase11_weekly.py`, or a new `tests/test_phase12_weekly.py`

**Interfaces — Produces:**
- `sleeve_stats(theses: dict, prices: dict[str, float], spy_closes: list[tuple[str, float]], *, since: str) -> dict[str, dict]`. For each sleeve:
  - `{"positions", "return_pct", "spy_return_pct", "excess_pct", "status"}`;
  - return is value-weighted over open (vs current price) and archived (`realized_pl_pct`) theses opened ≥ `since`;
  - the SPY return is measured from each position's open date, then weighted the same way;
  - `status` is `"insufficient_data"` when there are < 3 positions, else `"ok"`;
  - distributions are ignored, and the result is labelled `"price_only": true`.
- `build_scorecard` adds `card["sleeves"] = {"week":…, "era":…}`. Prices come from the same `fetch` it already uses.
- `switch_armed(card: dict, equity: list[dict], journal: dict, brake: dict, *, today: date) -> tuple[bool, list[str]]`: returns `(armed, reasons)` per Global Constraints. The lag trigger requires the earliest era equity date to be ≤ today − 42 days.

- [ ] **Step 1:** Write the failing tests:
  - `test_sleeve_stats_insufficient_under_3`;
  - `test_sleeve_stats_excess_vs_spy`;
  - `test_switch_lag_trigger_needs_42_days_of_data` (two cases: −5 excess with 20 days → not armed; with 45 days → armed);
  - `test_switch_two_failed_hypotheses`;
  - `test_switch_brake_on_since_last_review`;
  - `test_switch_not_armed_control`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pytest -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: per-sleeve scorecard and evidence-armed strategy switch`.

### Task 8: The weekly review writes allocation, journal, beliefs and requests

**Files:**
- Modify: `schemas/weekly_review.json`:
  - `playbook.allocation`: an object with the five sleeve keys, each `{target_pct, min_pct, max_pct, why}`.
  - Each `changes[]` item gains `hypothesis`, `metric` (enum), `sleeve` (enum plus `"none"`), `check_days` (number) and `strategy_switch` (bool).
  - New top-level fields: `journal_verdicts[]` `{id, status (worked|failed|inconclusive), reason, extend_days}`, `beliefs[]` (the belief fields), `requests[]` `{kind, title, problem, proposal, expected_benefit}`.
  - Everything is required, per the structured-outputs rules.
- Modify: `bot/playbook.py`: `validate` passes `allocation` through unchanged; it is clamped in `weekly.py`, which knows the step. `render` appends nothing about the allocation, which is Task 5's block.
- Modify: `bot/weekly.py`:
  - `gather_inputs` gains these sections: `ALLOCATION NOW (targets vs actual, brake)`, `SLEEVE SCORECARD`, `STRATEGY SWITCH: ARMED/NOT ARMED (+ reasons; your weekly step limit is N points)`, `THE STRATEGY JOURNAL (open + due + last 20 closed)`, `RETAGS THIS WEEK` (from `retag_history`), `THESES DUE OR STALE FOR REVIEW`, `CURRENT BELIEFS (and retired)`, `THE WISHLIST (open, stale, and declined with the owner's reasons - never re-file a declined request without new evidence)`.
  - `weekly()` does the following:
    1. `armed = switch_armed(...)`.
    2. `clamp_targets(payload.playbook.allocation, current_targets(...), step=SWITCH_STEP if armed else WEEKLY_STEP)`, writing the result back into the candidate playbook before `publish`.
    3. On accept: `journal.apply_verdicts`, then `journal.open_entries(changes)`, then `beliefs.apply`, then `wishlist.file_requests`.
    4. A failed verdict with no change in the same review that references its id → add a SUMMARY warning line: `"H3 failed and this review did not answer it"`.
  - `write_summary` gains these sections:
    - `Allocation` (old → new per sleeve, plus clamp notes);
    - `Strategy switch` (armed or not, with reasons);
    - `Hypotheses graded`;
    - `New hypotheses`;
    - `Beliefs` (added, changed, retired);
    - `The firm is asking for` (each request, plus the `deploy/request.sh R<n> accept|decline "note"` line).
  - On a rejected playbook, none of the stores change.
- Test: `tests/test_phase12_weekly.py`

- [ ] **Step 1:** Write the failing tests:
  - `test_weekly_clamps_allocation_to_5_when_not_armed`;
  - `test_weekly_allows_20_when_armed`;
  - `test_weekly_opens_journal_entries_from_changes`;
  - `test_weekly_unanswered_failed_hypothesis_warns_in_summary`;
  - `test_weekly_beliefs_and_requests_written`;
  - `test_rejected_playbook_leaves_stores_untouched`;
  - `test_summary_lists_requests_with_command`;
  - `test_gather_inputs_includes_declined_requests`.

  Use the FakeAnthropic client pattern already in `tests/test_phase11_weekly.py`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pytest -q && "../ai-paper-trader/.venv/bin/python" -m tools.validate_schemas`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: weekly review owns allocation, journal, beliefs and wishlist`.

### Task 9: Charter, prompts, decisions and docs (owner-approved prose)

**Files:**
- Modify: `bot/prompts/charter.md`. Copy the objective from spec §8, rewrite rule 1, rewrite rule 4 per spec §2, and add rule 7 ("The firm learns by doing…").
- Modify: `bot/prompts/cio_proposal.md` and `bot/prompts/cio_orders.md`:
  - every proposal and order needs a sleeve and a horizon;
  - read the ALLOCATION block, and rebalance toward targets over sessions without fire-selling;
  - re-argue `REVIEW DUE` theses in the strategy note;
  - use `retags` for re-tagging without trading;
  - name any tool or data you lacked in the strategy note;
  - while the brake is on, rule 8 applies.
- Modify: `bot/prompts/risk.md` (sleeve bands and the brake), `bot/prompts/handbook.md` ("seven" → "eight" limits; add rule 8 to the §3 list; describe sleeves), `bot/prompts/weekly_reviewer.md` (allocation, journal grading, beliefs curation, the switch, the wishlist; "seven" → "eight").
- Modify: `bot/playbook.py` `_FORBIDDEN`. Leave it unchanged, but confirm with a test that a belief or request mentioning "rule change request" doesn't trip it. The guard covers only the playbook's text, not requests; requests may ask for rule changes.
- Modify: `docs/DECISIONS.md` (add C13: rule 8, the guard rails, the switch, the wishlist; owner approved 2026-12-03), `CLAUDE.md` (invariant 1 lists rule 8; Current state mentions Phase 12 files; "seven Compliance limits" → "eight"), `docs/BUILD_LOG.md` (a Phase 12 entry).
- Test: `tests/test_agents.py` (prompt smoke) and `python -m tools.check_cache_discipline`

- [ ] **Step 1:** Write the failing test `test_handbook_and_reviewer_name_eight_limits_and_rule_8`. It asserts that `"eight"` appears in both prompts, that `"seven hard limits"` appears in neither, and that `"rule 8"` or `"Rule 8"` appears in the handbook.
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Edit the prose.
- [ ] **Step 4:** Run `pytest -q && "../ai-paper-trader/.venv/bin/python" -m tools.check_cache_discipline`. Expected: PASS, cache discipline 9/9.
- [ ] **Step 5:** Commit: `docs: charter and prompts for sleeves, horizons, rule 8, journal, beliefs, wishlist; C13`.

### Task 10: Migration: seed the allocation and tag today's positions

**Files:**
- Create: `tools/seed_phase12.py`
- Test: `tests/test_migrate_memory.py`, or a new `tests/test_seed_phase12.py`

**Interfaces — Produces:**
- `seed(data_dir: Path, *, date: str) -> list[str]`:
  - writes `data/strategy/allocation_seed.json` from `SEED` if it is absent;
  - tags open theses that have no `sleeve`: SPY → core/years, MSFT → core/years, JNJ → dividend/years, GILD → tactical/months, XLE → tactical/weeks; others → tactical/weeks;
  - sets `review_by` from today (**not** from `opened_date`, so nothing is instantly overdue);
  - opens journal entry H1: `"Starting split 40/20/15/15/10 set by the owner"`, metric `book_excess_vs_spy`, check_by date + 28 days;
  - is idempotent: a second run changes nothing and returns `[]`.
- CLI: `python -m tools.seed_phase12 --data-dir data`. Do **not** run it against the real `data/` in this plan. The owner's merge-day checklist (Task 12) runs it.

- [ ] **Step 1:** Write the failing tests: `test_seed_tags_known_positions` and `test_seed_is_idempotent`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `pytest -q`, then `python -m tools.seed_phase12 --data-dir /tmp/p12copy` on a `cp -r data /tmp/p12copy`, then `validate_contracts /tmp/p12copy`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat: seed_phase12 migration - starting split and position tags`.

### Task 11: Dashboard: the allocation, journal, beliefs and wishlist panel

**Files:**
- Create: `dashboard/src/components/LongTerm.tsx`
- Modify: `dashboard/src/types/strategy.ts` (`AllocationState`, `JournalEntry`, `Belief`, `WishRequest`), `dashboard/src/data/load.ts` and `dashboard/src/hooks/useTerminalData.ts` (fetch `strategy/allocation_state.json`, `journal.json`, `beliefs.json` and `requests.json`, each `null` on a 404, like the playbook), `dashboard/src/App.tsx` (render next to `<Strategy>`)
- Test: `dashboard/src/components/LongTerm.test.tsx`

**Panel contents:**
- per-sleeve rows: target bar vs actual bar, band, drift, tickers;
- an idle-cash line;
- a brake chip: `BRAKE OFF -0.9%` or `BRAKE ON -16.2%`;
- open hypotheses with `check_by`, and the last 5 verdicts;
- live beliefs, with a confidence chip;
- open requests, with id, kind and title.

Every section shows an `Empty` state when its file is null. Follow `Strategy.tsx` styling (`Panel`, `term-label`, `text-up`/`text-down`).

- [ ] **Step 1:** Symlink node_modules (see header). Write the failing vitest tests: `renders sleeves with drift`, `shows brake on`, `renders empty states when all files are null`.
- [ ] **Step 2:** Run `cd dashboard && npx vitest run src/components/LongTerm.test.tsx`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `cd dashboard && npx tsc --noEmit && npm run test && npm run build`. Expected: all ok.
- [ ] **Step 5:** Commit: `feat: dashboard long-term panel - sleeves, brake, journal, beliefs, wishlist`.

### Task 12: Full gate, live checks, build log, and handoff

**Files:**
- Modify: `docs/BUILD_LOG.md` (results)

- [ ] **Step 1:** Run the full CLAUDE.md gate (pytest, validate_fixtures, the fixture dry runs with `--data-dir /tmp/p12check`, validate_contracts for both `/tmp/p12check` and `data/`, check_cache_discipline, `migrate_memory --check` → 40/19/12, and the dashboard tsc/test/build). Expected: all exit 0. Record the numbers.
- [ ] **Step 2:** Run a live weekly on a copy:
  1. `cp -r data /tmp/p12live && python -m tools.seed_phase12 --data-dir /tmp/p12live`;
  2. `python -m bot.weekly --data-dir /tmp/p12live`.

  Expected: the playbook is accepted; `allocation` is present and within ±5 of the seed; `journal.json` has entries; `beliefs.json` has ≤ 12; SUMMARY.md has all the new sections. This uses Opus on the subscription at $0, and places no orders.
- [ ] **Step 3:** Run a live open on fixtures: `python -m bot.main --fixtures tests/fixtures/session_2026-08-13_open --session open --live-llm --data-dir /tmp/p12live`.

  Expected: completed; every CIO proposal and order carries a sleeve and a horizon; the CIO's text references the allocation. Place no orders: fixtures plus DRY_RUN.
- [ ] **Step 4:** Write the BUILD_LOG entry. Include a merge-day checklist for the owner:
  1. merge and push;
  2. `python -m tools.seed_phase12 --data-dir data` and commit `data/strategy`;
  3. confirm the next session's transcript shows the ALLOCATION block.

  Commit: `docs: build log - Phase 12`.
- [ ] **Step 5:** Run superpowers:requesting-code-review on the whole branch, fix real findings, and report to the owner. **Do not merge or push.**
