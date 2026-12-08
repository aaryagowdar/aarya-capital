#!/usr/bin/env bash
# The owner's answer to one of the firm's requests (Phase 12, spec section 10).
#
#   deploy/request.sh R4 accept "build it next week"
#   deploy/request.sh R5 decline "the data costs too much"
#   deploy/request.sh R4 built  "shipped in Phase 13"
#
# Records the decision in data/strategy/requests.json and commits it so the next
# scheduled session - which refuses a dirty tree - runs and pushes it. An accepted
# request is built by a human with Claude Code, never automatically. Does not push.
set -euo pipefail
ID="${1:?usage: deploy/request.sh R<n> accept|decline|built \"note\"}"
DECISION="${2:?usage: deploy/request.sh R<n> accept|decline|built \"note\"}"
NOTE="${3:-}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/aarya-capital.lock"
flock -w 600 9 || { echo "a session is running - try again in a few minutes"; exit 1; }
"$REPO/.venv/bin/python" -m bot.wishlist --id "$ID" --decision "$DECISION" --note "$NOTE"
git add data/strategy
git -c user.name="aarya-capital-bot" -c user.email="aarya-capital-bot@localhost" \
  commit -q -m "chore: owner answered request $ID ($DECISION) [skip ci]" -m "$NOTE"
echo "$ID marked $DECISION. (Pushed with the next session record.)"
