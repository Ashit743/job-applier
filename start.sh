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

MODE_ARG="${1:-}"
FETCH_BACKEND="$(printf '%s' "${MODE_ARG:-${FETCH_BACKEND:-python}}" | tr '[:upper:]' '[:lower:]')"
GO_FETCHER_URL="${GO_FETCHER_URL:-http://127.0.0.1:8090}"
KAFKA_BROKERS="${KAFKA_BROKERS:-127.0.0.1:19092}"
KAFKA_GROUP_ID="${KAFKA_GROUP_ID:-fetcher-go-workers}"
KAFKA_PY_GROUP_ID="${KAFKA_PY_GROUP_ID:-python-core-ingestor}"
FETCHER_DIR="$ROOT/services/fetcher-go"
FETCHER_BIN="$FETCHER_DIR/bin/fetcher"
GO_PID=""
GO_LOG="$ROOT/.fetcher.log"
BE_LOG="$ROOT/.backend.log"
FE_LOG="$ROOT/.frontend.log"

case "$FETCH_BACKEND" in
  python|go_http|go_kafka) ;;
  *)
    echo "ERROR: Invalid FETCH_BACKEND='$FETCH_BACKEND'. Expected: python, go_http, or go_kafka." >&2
    exit 1
    ;;
esac

if [ "$FETCH_BACKEND" = "go_http" ] || [ "$FETCH_BACKEND" = "go_kafka" ]; then
  if [ ! -x "$FETCHER_BIN" ]; then
    if ! command -v go >/dev/null 2>&1; then
      echo "ERROR: FETCH_BACKEND=$FETCH_BACKEND requires Go binary at $FETCHER_BIN, and 'go' was not found in PATH." >&2
      exit 1
    fi
    echo "Building Go Fetcher binary at $FETCHER_BIN ..."
    mkdir -p "$(dirname "$FETCHER_BIN")"
    (cd "$FETCHER_DIR" && go build -o "$FETCHER_BIN" ./cmd/fetcher)
  fi
  if [ "$FETCH_BACKEND" = "go_kafka" ]; then
    FIRST_BROKER="${KAFKA_BROKERS%%,*}"
    FIRST_BROKER="$(printf '%s' "$FIRST_BROKER" | xargs)"
    check_broker() {
      "$VENV_PY" - "$FIRST_BROKER" <<'PY'
import socket, sys
broker = sys.argv[1]
host, _, port_s = broker.rpartition(":")
host = host or broker
port = int(port_s) if port_s.isdigit() else 19092
try:
    with socket.create_connection((host, port), timeout=1.5):
        pass
except OSError:
    sys.exit(1)
PY
    }
    if ! check_broker; then
      if ! command -v docker >/dev/null 2>&1; then
        echo "ERROR: FETCH_BACKEND=go_kafka needs Redpanda at $FIRST_BROKER, and 'docker' was not found in PATH." >&2
        exit 1
      fi
      if ! docker info --format '{{.ServerVersion}}' >/dev/null 2>&1; then
        echo "ERROR: Docker daemon is not running. Start Docker Desktop, then re-run ./start.sh go_kafka." >&2
        exit 1
      fi
      echo "0a/4 Starting Redpanda + Console via Docker Compose ..."
      (cd "$ROOT" && docker compose --profile events up -d)
      KAFKA_OK=0
      for _ in $(seq 1 30); do
        if check_broker; then
          KAFKA_OK=1
          break
        fi
        sleep 1
      done
      if [ "$KAFKA_OK" -ne 1 ]; then
        echo "ERROR: Redpanda did not become reachable at $FIRST_BROKER within 30s." >&2
        exit 1
      fi
      echo "    Redpanda is UP! (Console: http://127.0.0.1:8080)"
    fi
  fi

  echo "0/3 Starting Go Fetcher Worker ($FETCH_BACKEND) on $GO_FETCHER_URL ..."
  if [ "$FETCH_BACKEND" = "go_kafka" ]; then
    (cd "$FETCHER_DIR" && KAFKA_BROKERS="$KAFKA_BROKERS" KAFKA_GROUP_ID="$KAFKA_GROUP_ID" "$FETCHER_BIN") >"$GO_LOG" 2>&1 &
  else
    (cd "$FETCHER_DIR" && env -u KAFKA_BROKERS "$FETCHER_BIN") >"$GO_LOG" 2>&1 &
  fi
  GO_PID=$!
  echo "$GO_PID" >"$ROOT/.fetcher.pid"

  GO_PROBE="/healthz"
  GO_EXPECT='"status":"ok"'
  if [ "$FETCH_BACKEND" = "go_kafka" ]; then
    GO_PROBE="/readyz"
    GO_EXPECT='"status":"ready"'
  fi
  GO_OK=0
  for _ in $(seq 1 15); do
    if curl -sf "${GO_FETCHER_URL%/}${GO_PROBE}" | grep -q "$GO_EXPECT"; then
      GO_OK=1
      break
    fi
    sleep 1
  done
  if [ "$GO_OK" -ne 1 ]; then
    echo "ERROR: Go Fetcher Worker failed to respond ready on ${GO_FETCHER_URL%/}${GO_PROBE} within 15s. Log tail:" >&2
    tail -n 30 "$GO_LOG" >&2 || true
    kill "$GO_PID" 2>/dev/null || true
    rm -f "$ROOT/.fetcher.pid"
    exit 1
  fi
  echo "    Go Fetcher is UP!"
fi

echo "1/3 Starting FastAPI backend (FETCH_BACKEND=$FETCH_BACKEND) on http://127.0.0.1:8000 ..."
if [ "$FETCH_BACKEND" = "go_kafka" ]; then
  # Omit --reload in go_kafka mode so watcher restarts cannot spawn duplicate Kafka consumers.
  (cd "$BACKEND_DIR" && FETCH_BACKEND="$FETCH_BACKEND" GO_FETCHER_URL="$GO_FETCHER_URL" KAFKA_BROKERS="$KAFKA_BROKERS" KAFKA_PY_GROUP_ID="$KAFKA_PY_GROUP_ID" "$VENV_PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8000) >"$BE_LOG" 2>&1 &
else
  (cd "$BACKEND_DIR" && FETCH_BACKEND="$FETCH_BACKEND" GO_FETCHER_URL="$GO_FETCHER_URL" "$VENV_PY" -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000) >"$BE_LOG" 2>&1 &
fi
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
  kill "$BE_PID" ${GO_PID:+"$GO_PID"} 2>/dev/null || true
  rm -f "$ROOT/.backend.pid" "$ROOT/.fetcher.pid"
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
  echo "Stopping RoleSignal..."
  kill ${GO_PID:+"$GO_PID"} "$BE_PID" "$FE_PID" 2>/dev/null || true
  rm -f "$ROOT/.fetcher.pid" "$ROOT/.backend.pid" "$ROOT/.frontend.pid"
}
trap cleanup INT TERM

echo "RoleSignal is running! Press Ctrl+C here (or run ./stop.sh) to stop."
wait
