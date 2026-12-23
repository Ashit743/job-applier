#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT/backend"
FRONTEND_DIR="$ROOT/frontend"
VENV_PY="$BACKEND_DIR/.venv/bin/python"

# Prefer Python 3.12+, fall back to python3
SYS_PY=""
if command -v python3.12 >/dev/null 2>&1; then
  SYS_PY="$(command -v python3.12)"
elif command -v python3 >/dev/null 2>&1; then
  SYS_PY="$(command -v python3)"
fi

if [ ! -x "$VENV_PY" ]; then
  if [ -z "$SYS_PY" ]; then
    echo "ERROR: Python 3.12+ not found. Install via 'brew install python@3.12' and re-run ./start.sh." >&2
    exit 1
  fi
  echo "Creating Python virtual environment..."
  "$SYS_PY" -m venv "$BACKEND_DIR/.venv"
  "$VENV_PY" -m pip install -r "$BACKEND_DIR/requirements.txt"
fi

if ! command -v npm >/dev/null 2>&1; then
  echo "ERROR: npm not found. Install Node.js 18+ via 'brew install node' and re-run ./start.sh." >&2
  exit 1
fi

if [ ! -d "$FRONTEND_DIR/node_modules" ]; then
  echo "Installing frontend dependencies..."
  (cd "$FRONTEND_DIR" && npm install)
fi

BE_LOG="$ROOT/.backend.log"
FE_LOG="$ROOT/.frontend.log"

echo "1/3 Starting FastAPI backend on http://127.0.0.1:8000 ..."
(cd "$BACKEND_DIR" && "$VENV_PY" -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000) >"$BE_LOG" 2>&1 &
BE_PID=$!
echo "$BE_PID" >"$ROOT/.backend.pid"

echo "    Waiting for backend /api/health to be ready..."
BACKEND_OK=0
for _ in $(seq 1 30); do
  if curl -sf "http://127.0.0.1:8000/api/health" | grep -q '"status":"ok"'; then
    BACKEND_OK=1
    break
  fi
  sleep 1
done

if [ "$BACKEND_OK" -ne 1 ]; then
  echo "ERROR: Backend failed to respond on :8000 within 30s. Log tail:" >&2
  tail -n 30 "$BE_LOG" >&2 || true
  kill "$BE_PID" 2>/dev/null || true
  exit 1
fi
echo "    Backend is UP!"

echo "2/3 Starting Vite frontend on http://127.0.0.1:5173 ..."
(cd "$FRONTEND_DIR" && npm run dev) >"$FE_LOG" 2>&1 &
FE_PID=$!
echo "$FE_PID" >"$ROOT/.frontend.pid"

FRONTEND_OK=0
for _ in $(seq 1 25); do
  if curl -sf -o /dev/null "http://127.0.0.1:5173"; then
    FRONTEND_OK=1
    break
  fi
  sleep 1
done

if [ "$FRONTEND_OK" -eq 1 ]; then
  echo "3/3 Opening http://127.0.0.1:5173 ..."
  if command -v open >/dev/null 2>&1; then
    open "http://127.0.0.1:5173"
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "http://127.0.0.1:5173"
  fi
else
  echo "Frontend is still starting; open http://127.0.0.1:5173 shortly (log: $FE_LOG)."
fi

cleanup() {
  echo ""
  echo "Stopping Job Applier..."
  kill "$BE_PID" "$FE_PID" 2>/dev/null || true
  rm -f "$ROOT/.backend.pid" "$ROOT/.frontend.pid"
}
trap cleanup INT TERM

echo "Job Applier is running! Press Ctrl+C here (or run ./stop.sh) to stop."
wait
