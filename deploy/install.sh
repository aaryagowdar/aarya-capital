#!/usr/bin/env bash
# One-time setup of the local scheduler. Safe to re-run.
#   deploy/install.sh            install + enable timers
#   deploy/install.sh --uninstall
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
ENV_FILE="$HOME/.config/aarya-capital/env"
UNITS=$(cd "$REPO/deploy/systemd" && ls aarya-*.service aarya-*.timer)

if [ "${1:-}" = "--uninstall" ]; then
  for t in $(cd "$REPO/deploy/systemd" && ls aarya-*.timer); do systemctl --user disable --now "$t" || true; done
  for u in $UNITS; do rm -f "$UNIT_DIR/$u"; done
  systemctl --user daemon-reload
  echo "uninstalled"; exit 0
fi

# 1. Python env (same interpreter line GitHub Actions used: 3.12)
if [ ! -x "$REPO/.venv/bin/python" ]; then
  uv venv -p 3.12 "$REPO/.venv"
fi
uv pip install -q -p "$REPO/.venv" -r "$REPO/requirements.txt"

# 2. Secrets file (template only - you fill it in)
if [ ! -f "$ENV_FILE" ]; then
  mkdir -p "$(dirname "$ENV_FILE")"
  install -m 600 "$REPO/deploy/env.template" "$ENV_FILE"
  echo ">> created $ENV_FILE from the template - fill in the keys, then re-run."
fi
chmod 600 "$ENV_FILE"

# 3. Units: rendered copies with the repo path baked in (it contains spaces,
#    which systemd's ExecStart needs quoted).
mkdir -p "$UNIT_DIR"
for u in $UNITS; do
  sed "s|ExecStart=%REPO%/deploy/run_session.sh|ExecStart=\"$REPO/deploy/run_session.sh\"|" \
    "$REPO/deploy/systemd/$u" > "$UNIT_DIR/$u"
done
systemctl --user daemon-reload

# 4. Run timers even when you are not logged in.
loginctl enable-linger "$USER" || echo "[warn] could not enable linger - timers only run while logged in"

# 5. Never arm the schedule with a blank secrets file: a session without
#    Alpaca keys can only fail, and it would still commit that failure.
for k in ALPACA_API_KEY ALPACA_SECRET_KEY; do
  if ! grep -Eq "^$k=.+" "$ENV_FILE"; then
    echo ">> $k is empty in $ENV_FILE - timers NOT enabled."
    echo ">> Fill in the keys (nano $ENV_FILE), then re-run deploy/install.sh."
    exit 0
  fi
done

for t in $(cd "$REPO/deploy/systemd" && ls aarya-*.timer); do systemctl --user enable --now "$t"; done
systemctl --user list-timers 'aarya-*'
