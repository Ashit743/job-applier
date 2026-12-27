#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

for pf in "$ROOT/.fetcher.pid" "$ROOT/.backend.pid" "$ROOT/.frontend.pid"; do
  if [ -f "$pf" ]; then
    PID="$(cat "$pf" 2>/dev/null || true)"
    if [ -n "$PID" ]; then
      kill "$PID" 2>/dev/null || true
    fi
    rm -f "$pf"
  fi
done

KEEP_DOCKER=0
if [ "${1:-}" = "--keep-docker" ]; then
  KEEP_DOCKER=1
fi

for port in 8090 8000 5173; do
  if command -v lsof >/dev/null 2>&1; then
    PIDS="$(lsof -tiTCP:$port -sTCP:LISTEN 2>/dev/null || true)"
    if [ -n "$PIDS" ]; then
      echo "$PIDS" | xargs kill 2>/dev/null || true
    fi
  fi
done

echo "Stopped RoleSignal servers on ports 8090, 8000, and 5173."

if [ "$KEEP_DOCKER" -ne 1 ] && command -v docker >/dev/null 2>&1; then
  if docker info --format '{{.ServerVersion}}' >/dev/null 2>&1; then
    if [ -n "$(docker ps -a --filter 'name=rolesignal-redpanda' -q 2>/dev/null || true)" ]; then
      echo "Stopping Redpanda + Console Docker containers (volumes kept)..."
      (cd "$ROOT" && docker compose --profile events down)
    fi
  fi
fi
