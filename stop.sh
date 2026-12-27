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

for port in 8090 8000 5173; do
  if command -v lsof >/dev/null 2>&1; then
    PIDS="$(lsof -tiTCP:$port -sTCP:LISTEN 2>/dev/null || true)"
    if [ -n "$PIDS" ]; then
      echo "$PIDS" | xargs kill 2>/dev/null || true
    fi
  fi
done

echo "Stopped RoleSignal servers on ports 8090, 8000, and 5173."
