#!/usr/bin/env bash
# The owner's veto over the Weekly Reviewer's playbook (DECISIONS C11).
#
#   deploy/veto_playbook.sh "why you are vetoing it"
#
# Restores the previous playbook (or the charter alone), records the reason
# for next week's Reviewer, and commits data/strategy/ so the next scheduled
# session - which refuses a dirty tree - runs and pushes it. Does not push.
set -euo pipefail
REASON="${1:?usage: deploy/veto_playbook.sh \"reason\"}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/aarya-capital.lock"
flock -w 600 9 || { echo "a session is running - try again in a few minutes"; exit 1; }
"$REPO/.venv/bin/python" -m bot.veto --reason "$REASON"
git add data/strategy
git -c user.name="aarya-capital-bot" -c user.email="aarya-capital-bot@localhost" \
  commit -q -m "chore: owner vetoed the playbook [skip ci]" -m "$REASON"
echo "vetoed - the next session uses the restored playbook. (Pushed with the next session record.)"
