#!/usr/bin/env bash
# Restart the hbench backend (MariaDB or MySQL) and the web UI.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENTRY="${HBENCH_ENTRY:-$SCRIPT_DIR/../hbench.py}"
PYTHON="${PYTHON:-python3}"
RUNS_DIR="${HBENCH_RUNS_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/harness2-opencode/runs}"
HOST="${HBENCH_DASHBOARD_HOST:-0.0.0.0}"
PORT="${HBENCH_DASHBOARD_PORT:-8787}"
ENV_FILE="${HBENCH_ENV_FILE:-${XDG_CONFIG_HOME:-$HOME/.config}/harness2-opencode/mysql.env}"
RESTART_DB=1
TUNNEL=0

usage() {
  cat <<'EOF'
Restart the hbench backend and web UI.

Usage: hbench-restart.sh [options]

Options:
  --no-db            skip the database restart
  --tunnel           start the dashboard with the public tunnel
  --host HOST        dashboard bind host (default 0.0.0.0)
  --port PORT        dashboard port (default 8787)
  --runs-dir DIR     run store directory
  -h, --help         show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --no-db) RESTART_DB=0; shift ;;
    --tunnel) TUNNEL=1; shift ;;
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --runs-dir) RUNS_DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ ! -f "$ENTRY" ]]; then
  echo "hbench entry not found: $ENTRY" >&2
  exit 1
fi

if [[ -f "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  set -a
  . "$ENV_FILE"
  set +a
fi

if [[ "$RESTART_DB" == "1" ]]; then
  echo "backend: restarting database"
  if command -v systemctl >/dev/null 2>&1; then
    sudo systemctl restart mariadb 2>/dev/null \
      || sudo systemctl restart mysql 2>/dev/null \
      || echo "backend: restart skipped, database service not controllable" >&2
  elif command -v service >/dev/null 2>&1; then
    sudo service mariadb restart 2>/dev/null \
      || sudo service mysql restart 2>/dev/null \
      || echo "backend: restart skipped, database service not controllable" >&2
  else
    echo "backend: restart skipped, no service manager found" >&2
  fi
  for _ in $(seq 1 30); do
    if systemctl is-active --quiet mariadb 2>/dev/null \
      || systemctl is-active --quiet mysql 2>/dev/null; then
      break
    fi
    sleep 1
  done
fi

echo "web ui: stopping"
"$PYTHON" "$ENTRY" serve stop --runs-dir "$RUNS_DIR" >/dev/null 2>&1 || true

echo "web ui: starting on $HOST:$PORT"
TUNNEL_FLAG="--no-tunnel"
[[ "$TUNNEL" == "1" ]] && TUNNEL_FLAG="--tunnel"
if ! "$PYTHON" "$ENTRY" serve start \
  --host "$HOST" \
  --port "$PORT" \
  --runs-dir "$RUNS_DIR" \
  "$TUNNEL_FLAG"; then
  echo "web ui: failed to start. Check for a dashboard already using port $PORT." >&2
  exit 1
fi

echo
if [[ -n "${HBENCH_MYSQL_URL:-}" ]]; then
  echo "backend: configured"
else
  echo "backend: not configured in $ENV_FILE"
fi
echo "web ui:  http://$HOST:$PORT/index.html"
echo "open the tokenized URL printed above, or run: hbench serve status"
