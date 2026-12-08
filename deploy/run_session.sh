#!/usr/bin/env bash
# Runs one scheduled job on this laptop. Replaces .github/workflows/trade_v3.yml
# (docs/DECISIONS.md D6). Invoked by the systemd units in deploy/systemd/.
#
#   deploy/run_session.sh open|close|midday|monitor|weekly|collect
#
# Mirrors the workflow step for step: one-at-a-time lock (the workflow's
# concurrency group), fast-forward to origin/main, run, then commit data/ and
# push it - the ONLY push this script ever makes, and only of data/.
# DRY_RUN=1 skips the push and the catch-up guard's skip (so it can be tested
# any time), and bot.main itself places no orders under DRY_RUN.
#
# `collect` (the all-day wire, every 30 minutes) is the exception to all of
# that: it takes the lock without waiting - if a meeting or the monitor is
# running it simply skips this half-hour - and it never syncs, commits or
# pushes. Its store (data/wire/) is gitignored local state.
set -euo pipefail

JOB="${1:?usage: run_session.sh open|close|midday|monitor|weekly|collect}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"
PY="$REPO/.venv/bin/python"
LOCK="${XDG_RUNTIME_DIR:-/tmp}/aarya-capital.lock"

log() { echo "[$(date -u +%FT%TZ)] [$JOB] $*"; }

exec 9>"$LOCK"
if [ "$JOB" = "collect" ]; then
  if ! flock -n 9; then
    log "a session holds the lock - skipping this collection"; exit 0
  fi
  "$PY" -m bot.collector || { STATUS=$?; log "collector exited $STATUS"; exit "$STATUS"; }
  log "collector done (no commit: data/wire/ is local state)"
  exit 0
fi
if ! flock -w 1200 9; then
  log "another job held the lock for 20 minutes - giving up"
  exit 1
fi

# ---------------------------------------------------------------- catch-up guard
# Persistent=true fires a missed timer as soon as the laptop wakes. A late
# open meeting is fine for a while; a "close" meeting after the close, or an
# open meeting at 14:00, is a different meeting and must not happen.
NY_NOW="$(TZ=America/New_York date +%H%M)"
NY_DOW="$(TZ=America/New_York date +%u)"   # 1..7, Mon..Sun
in_window() { [ "$NY_NOW" -ge "$1" ] && [ "$NY_NOW" -le "$2" ]; }
case "$JOB" in
  open)    WIN="0930 1105" ;;
  midday)  WIN="1200 1400" ;;
  close)   WIN="1430 1555" ;;
  monitor) WIN="0930 1600" ;;
  weekly)  WIN="0000 2359" ;;
  *) log "unknown job"; exit 2 ;;
esac
if [ "$JOB" != "weekly" ] && [ "$NY_DOW" -ge 6 ]; then
  log "weekend in New York - nothing to do"; exit 0
fi
if [ "${DRY_RUN:-0}" != "1" ] && ! in_window $WIN; then
  log "outside the $WIN ET window (now $NY_NOW ET) - skipping a stale catch-up run"
  exit 0
fi

# ------------------------------------------------------------- sync with origin
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
if [ "$BRANCH" != "main" ] && [ "${DRY_RUN:-0}" != "1" ]; then
  log "repo is on '$BRANCH', not main - live runs only ever run main; refusing"
  exit 1
fi
if [ "${DRY_RUN:-0}" != "1" ]; then
  if ! git diff --quiet || ! git diff --cached --quiet; then
    log "working tree has uncommitted changes - refusing to run over someone's work"
    exit 1
  fi
  git fetch -q origin main
  if ! git merge --ff-only -q origin/main; then
    log "local main has diverged from origin/main - a human needs to reconcile"
    exit 1
  fi
fi

# ---------------------------------------------------------------- local model
OLLAMA_URL="${OLLAMA_HOST_URL:-http://localhost:11434}"
if ! curl -fsS -m 5 "$OLLAMA_URL/api/tags" >/dev/null; then
  # Not fatal: every chain in bot/models.toml that matters has a Claude
  # subscription hop, and a fail-closed agent with no backend aborts cleanly.
  log "[warn] ollama is not answering at $OLLAMA_URL"
fi

# ---------------------------------------------------------------------- run
STATUS=0
case "$JOB" in
  open|close|midday) "$PY" -m bot.main --session "$JOB" || STATUS=$? ;;
  monitor)           "$PY" -m bot.monitor || STATUS=$? ;;
  weekly)            "$PY" -m bot.weekly || STATUS=$? ;;
esac
log "job exited $STATUS"

# ---------------------------------------------------------- commit + push data/
if [ "${DRY_RUN:-0}" = "1" ]; then
  log "DRY_RUN=1 - not committing or pushing"
  exit "$STATUS"
fi
git add data
if git diff --cached --quiet; then
  log "no session record to commit"
  exit "$STATUS"
fi
git -c user.name="aarya-capital-bot" -c user.email="aarya-capital-bot@localhost" \
  commit -q -m "chore: $JOB session record [skip ci]"
for i in 1 2 3; do
  if git push -q origin HEAD:main; then log "pushed on attempt $i"; exit "$STATUS"; fi
  log "push rejected - rebasing onto origin/main (attempt $i)"
  git pull -q --rebase origin main
done
log "could not push after 3 attempts - the record is committed locally"
exit 1
