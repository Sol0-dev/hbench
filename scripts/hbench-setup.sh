#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-python3}"
HBENCH=("$PYTHON" "$ROOT_DIR/hbench.py")

CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
CONFIG_DIR="$CONFIG_HOME/harness2-opencode"
ENV_FILE="$CONFIG_DIR/mysql.env"
RUNS_DIR="${HBENCH_RUNS_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/harness2-opencode/runs}"

FILE_HOST=""
FILE_PORT=""
FILE_NAME=""
FILE_USER=""
FILE_PASSWORD=""
if [[ -f "$ENV_FILE" ]]; then
  IFS=$'\t' read -r FILE_USER FILE_PASSWORD FILE_HOST FILE_PORT FILE_NAME < <("$PYTHON" - "$ENV_FILE" <<'PY'
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

path = Path(sys.argv[1])
for line in path.read_text(encoding="utf-8").splitlines():
    text = line.strip()
    if text.startswith("export "):
        text = text[7:].strip()
    if text.startswith("HBENCH_MYSQL_URL="):
        value = text.split("=", 1)[1].strip().strip("'\"")
        parsed = urlparse(value)
        print(
            "\t".join(
                [
                    unquote(parsed.username or ""),
                    unquote(parsed.password or ""),
                    parsed.hostname or "",
                    str(parsed.port or 3306),
                    (parsed.path or "").lstrip("/"),
                ]
            )
        )
        break
PY
)
fi

DB_HOST="${HBENCH_DB_HOST:-${FILE_HOST:-127.0.0.1}}"
DB_PORT="${HBENCH_DB_PORT:-${FILE_PORT:-3306}}"
DB_NAME="${HBENCH_DB_NAME:-${FILE_NAME:-hbench}}"
DB_USER="${HBENCH_DB_USER:-${FILE_USER:-hbench}}"
DASH_HOST="${HBENCH_DASHBOARD_HOST:-127.0.0.1}"
DASH_PORT="${HBENCH_DASHBOARD_PORT:-8787}"

RUN_DEMO=1
OPEN_BROWSER=1
ORIGINAL_DSN="${HBENCH_MYSQL_URL:-}"

usage() {
  cat <<'EOF'
Usage: scripts/hbench-setup.sh [options]

Options:
  --port N       Dashboard port (default 8787)
  --no-demo      Set up MySQL and the dashboard without running the demo
  --no-open      Do not call xdg-open
  -h, --help     Show this help

Environment overrides:
  HBENCH_DB_HOST, HBENCH_DB_PORT, HBENCH_DB_NAME, HBENCH_DB_USER
  HBENCH_DB_PASSWORD, HBENCH_RUNS_DIR, HBENCH_DASHBOARD_HOST
  HBENCH_ADMIN_MYSQL   Admin client command (default: sudo mysql)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port)
      DASH_PORT="${2:?missing port}"
      shift 2
      ;;
    --no-demo)
      RUN_DEMO=0
      shift
      ;;
    --no-open)
      OPEN_BROWSER=0
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

for name in "$DB_NAME" "$DB_USER"; do
  if [[ ! "$name" =~ ^[A-Za-z0-9_]+$ ]]; then
    echo "error: invalid database name or user: $name" >&2
    exit 1
  fi
done

mysql_ready() {
  "$PYTHON" - "$DB_HOST" "$DB_PORT" <<'PY'
import socket
import sys

try:
    with socket.create_connection((sys.argv[1], int(sys.argv[2])), 1):
        pass
except OSError:
    raise SystemExit(1)
PY
}

if ! mysql_ready; then
  echo "starting MySQL or MariaDB"
  if command -v systemctl >/dev/null 2>&1; then
    sudo systemctl start mariadb 2>/dev/null || sudo systemctl start mysql 2>/dev/null || true
  fi
  for _ in $(seq 1 20); do
    mysql_ready && break
    sleep 0.5
  done
fi

if ! mysql_ready; then
  echo "error: MySQL is not reachable at $DB_HOST:$DB_PORT" >&2
  echo "start it manually, then rerun this script" >&2
  exit 1
fi

if [[ -n "${HBENCH_ADMIN_MYSQL:-}" ]]; then
  read -r -a ADMIN_CMD <<< "$HBENCH_ADMIN_MYSQL"
elif [[ "$(id -u)" -eq 0 ]]; then
  ADMIN_CMD=(mysql)
else
  ADMIN_CMD=(sudo mysql)
fi

PASSWORD="${HBENCH_DB_PASSWORD:-$FILE_PASSWORD}"
if [[ -z "$PASSWORD" && -n "$ORIGINAL_DSN" ]]; then
  PASSWORD="$("$PYTHON" - "$ORIGINAL_DSN" <<'PY'
import sys
from urllib.parse import unquote, urlparse

print(unquote(urlparse(sys.argv[1]).password or ""))
PY
)"
fi
if [[ -z "$PASSWORD" ]]; then
  PASSWORD="$("$PYTHON" -c 'import secrets; print(secrets.token_hex(16))')"
fi

escaped_password="${PASSWORD//\'/\'\'}"

echo "creating database and local accounts"
{
  printf "CREATE DATABASE IF NOT EXISTS \`%s\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;\n" "$DB_NAME"
  for account_host in localhost 127.0.0.1; do
    printf "CREATE USER IF NOT EXISTS '%s'@'%s' IDENTIFIED BY '%s';\n" "$DB_USER" "$account_host" "$escaped_password"
    printf "ALTER USER '%s'@'%s' IDENTIFIED BY '%s';\n" "$DB_USER" "$account_host" "$escaped_password"
    printf "GRANT ALL PRIVILEGES ON \`%s\`.* TO '%s'@'%s';\n" "$DB_NAME" "$DB_USER" "$account_host"
  done
  printf "FLUSH PRIVILEGES;\n"
} | "${ADMIN_CMD[@]}"

DSN="$("$PYTHON" - "$DB_USER" "$PASSWORD" "$DB_HOST" "$DB_PORT" "$DB_NAME" <<'PY'
import sys
from urllib.parse import quote

user, password, host, port, name = sys.argv[1:]
print(
    "mysql://{}:{}@{}:{}/{}".format(
        quote(user, safe=""),
        quote(password, safe=""),
        host,
        port,
        name,
    )
)
PY
)"

umask 077
mkdir -p "$CONFIG_DIR"
printf "export HBENCH_MYSQL_URL='%s'\n" "$DSN" > "$ENV_FILE"
chmod 600 "$ENV_FILE"
export HBENCH_MYSQL_URL="$DSN"
export HBENCH_DB_SYNC=live

echo "initializing hbench schema"
"${HBENCH[@]}" db init

if [[ "$RUN_DEMO" -eq 1 ]]; then
  mkdir -p "$RUNS_DIR"
  echo "running the safe demo"
  "${HBENCH[@]}" demo --no-tunnel --host "$DASH_HOST" --port "$DASH_PORT" --runs-dir "$RUNS_DIR"
else
  mkdir -p "$RUNS_DIR"
  "${HBENCH[@]}" serve start --no-tunnel --host "$DASH_HOST" --port "$DASH_PORT" --runs-dir "$RUNS_DIR"
fi

URL="$("$PYTHON" - "$RUNS_DIR/.server.json" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
if not path.is_file():
    raise SystemExit(0)
try:
    doc = json.loads(path.read_text(encoding="utf-8"))
except (OSError, json.JSONDecodeError):
    raise SystemExit(0)
print(doc.get("local") or doc.get("url") or "")
PY
)"

echo
echo "database config: $ENV_FILE"
if [[ -n "$URL" ]]; then
  echo "dashboard:       $URL"
  if [[ "$OPEN_BROWSER" -eq 1 ]] && command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$URL" >/dev/null 2>&1 &
  fi
else
  echo "dashboard:       start it with hbench dashboard latest --serve --no-tunnel"
fi

if [[ -n "$ORIGINAL_DSN" && "$ORIGINAL_DSN" != "$DSN" ]]; then
  echo
  echo "note: your shell has an old HBENCH_MYSQL_URL"
  echo "run: unset HBENCH_MYSQL_URL"
fi
