# Phase 2 Runbook — Redpanda (Kafka), Outbox, DLQ & Chaos Labs

```text
  Python Core (:8000)                  Redpanda (:19092)                Go Fetcher (:8090)
  -------------------                  -----------------                ------------------
  1. Write outbox_events  --relay-->   sync.requested (3p, 15m)  ---->  franz-go consumer
                                       (key = target host)              (DisableAutoCommit)
                                                                               |
  3. Idempotent SQLite    <--ingest--  jobs.raw (3p, 24h)        <----  FetchBatchResult
     (processed_events)                (key = company)                         |
     Updates task_manager              fetch.events (1p, 6h)     <----  FetchHealthEvent
                                       (key = run_id)                          |
     Poison / decode err  --------->   jobs.dlq (1p, 7d)         <----  DLQEnvelope
```

## 1. Fix Docker Desktop / WSL2 (One-Time, Admin PowerShell)
If Docker Desktop reports `unable to start`:
```powershell
wsl --install --no-distribution
wsl --update
# Reboot Windows, then launch Docker Desktop (respects ~/.wslconfig memory=4GB)
```

## 2. Start Redpanda + Redpanda Console
```powershell
docker compose --profile events up -d
docker compose --profile events ps
# Open Redpanda Console: http://127.0.0.1:8080
```

## 3. Run Go Race Detector Inside Linux Container (No Local gcc Needed)
```powershell
cd services\fetcher-go
docker run --rm -v "${PWD}:/app" -w /app golang:1.27 go test -race ./...
```

## 4. Run Both Services Hands-Free (`start.ps1` / `stop.ps1`)
```powershell
# Default Python mode (zero Go / Docker required)
.\start.ps1

# Phase 1 Go HTTP mode (auto-starts bin\fetcher.exe on :8090, NO silent fallback to Python)
$env:FETCH_BACKEND = "go_http"
.\start.ps1

# Phase 2 Go + Redpanda Kafka mode (checks Redpanda :19092, auto-starts fetcher.exe + Python background consumer)
$env:FETCH_BACKEND = "go_kafka"
$env:KAFKA_BROKERS = "127.0.0.1:19092"
$env:KAFKA_PY_GROUP_ID = "python-core-ingestor"
.\start.ps1

# Stop everything cleanly (ports 8090, 8000, 5173)
.\stop.ps1
```

## 5. Hands-On Chaos Labs (Interview Practice)
1. **Poison-pill DLQ lab:**
   ```powershell
   "{not valid json" | docker exec -i rolesignal-redpanda rpk topic produce sync.requested --brokers redpanda:9092 -k bad-key
   docker exec rolesignal-redpanda rpk topic consume jobs.dlq --brokers redpanda:9092 -n 1
   ```
   Verify the malformed message appears inside `jobs.dlq` with `json_decode_error` and the consumer keeps moving cleanly.

2. **Kill-worker & redelivery recovery lab:**
   - Start a sync, kill `fetcher.exe` mid-batch (`Stop-Process -Name fetcher -Force`).
   - Check lag in Redpanda Console (`http://127.0.0.1:8080` → Consumer Groups → `fetcher-go-workers`).
   - Restart `fetcher.exe` — uncommitted messages are redelivered and `command_id` / `processed_events` prevents duplicate DB rows.

3. **Outbox failure lab:**
   - Stop Redpanda (`docker compose --profile events stop redpanda`).
   - Notice `outbox_events` rows stay `status='pending'` with `attempts` & `last_error` instead of silently vanishing!
   - Restart Redpanda and call `OutboxRelay(producer).flush_pending(session)` to deliver them cleanly.

## 6. Stop Event Stack
```powershell
docker compose --profile events down
```

## Optional Phase 3 Menu (Future)
- **PostgreSQL + Alembic** (local Docker or free Neon) + `SELECT ... FOR UPDATE SKIP LOCKED` outbox
- **Dedicated slow-consumer AI worker** (`ai.verify.requested` / `ai.verify.completed`, `max.poll.records=1`, keeps Gemini `<=11 RPM`)
- **Protobuf (`buf`)** replacing JSON contracts with strict breaking-change checks
- **OpenTelemetry `traceparent` propagation + Prometheus `/metrics`**
