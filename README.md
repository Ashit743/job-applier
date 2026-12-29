# RoleSignal

A local-first **Job Discovery, Data Enrichment & Application Tracker** powered by **FastAPI + SQLite WAL + React/TypeScript**, with a **Go Fetcher Worker + Redpanda (Kafka)** event-driven backend (**Architecture v2**).

> **Default Runtime Stack (`go_kafka` — no silent Python fallback):**
> Running `.\start.ps1` (Windows) or `./start.sh` (macOS/Linux) launches the **full stack automatically**: Redpanda (`:19092`) + Console (`:8080`) + Go Fetcher Worker (`:8090`, `/readyz`) + FastAPI Core (`:8000`, no `--reload`) + Vite Frontend (`:5173`). `.\stop.ps1` / `./stop.sh` tears everything back down (volumes kept; pass `-KeepDocker` / `--keep-docker` to leave Redpanda up).

> **Current Role Scope:** RoleSignal is currently **highly optimized for my specific role profile** (Bengaluru Backend / Full-Stack SDE II). Generalizing scoring heuristics, rules, and sourcing templates across arbitrary roles will be taken up in a future iteration.

> **Architecture Docs:** [Architecture v2 — v1 → v2 Design, Diagrams & ADRs](./docs/ARCHITECTURE_V2.md) · [Phase 2 Kafka Runbook & Chaos Labs](./docs/PHASE2_RUNBOOK.md) · [Historical Handoff Notes](./HANDOFF.md)

## Key Highlights

- **No background CRON** — manual **On-Demand Sync** with real-time SSE progress streaming, 6-stage checklist strip, filterable 1,000-row sync log drawer, and persistent cross-tab state.
- **320+ direct official free sources** — `270+` watched ATS boards (`Greenhouse`, `Lever`, `Ashby`, `SmartRecruiters`, `Workable`, `Recruitee`) + **`56` official enterprise portals** (`Amazon`, `Atlassian`, `Rippling`, `Microsoft`, `PayPal`, `Morgan Stanley`, `NVIDIA`, `Qualcomm`, `Cisco`, `Adobe`, `GE HealthCare`, `Mastercard`, `HPE`, `Philips`, `JPMorgan Chase`, `Oracle`, `Honeywell`, `Nokia`, Sitemap JSON-LD portals, and more).
- **Zero scraping** — never scrapes LinkedIn, Naukri, Indeed, Instahyre, Wellfound, or Cutshort, and never polls `*.myworkdayjobs.com` directly.
- **Deep enrichment & Gemini verification** — full-JD enrichment (`404` detection, ETag/`304` sitemap caching), comp bands, notice-period flags, interview styles, **Go Track** segregation, Kanban + Table views, Application Snapshots, Tailoring Studio, and **Gemini Flash-Lite** JD verification paced at `<=11 RPM`.
- **Full event-driven `go_kafka` stack by default** — **Redpanda/Kafka** scatter-gather pipeline with transactional outbox, idempotency, Dead Letter Queue (`jobs.dlq`), fail-loud errors, and **zero automatic fallback to Python**.

---

## Screenshots

*(Captured locally with PII masked by default in Profile & Resumes and Quotas & Gmail.)*

### Focus — Daily 15-Minute Cockpit
![Focus view](./docs/screenshots/01-focus.png)

### Pipeline — Split View & Triage Queue
![Pipeline view](./docs/screenshots/02-pipeline.png)

### Applications — List View
![Applications List view](./docs/screenshots/03-applications-list.png)

### Applications — Kanban Board
![Applications Board view](./docs/screenshots/04-applications-board.png)

### Applications — Contacts & Referrals
![Contacts view](./docs/screenshots/05-contacts.png)

### Settings — Sources & Sync (`On-Demand Sync`)
![Settings Sources and Sync view](./docs/screenshots/06-settings-sources.png)

### Settings — Watchlist & ATS
![Settings Watchlist view](./docs/screenshots/07-settings-watchlist.png)

### Settings — Rules & Blocklist
![Settings Rules and Blocklist view](./docs/screenshots/08-settings-rules.png)

### Settings — Quotas & Gmail (Masked)
![Settings Quotas and Gmail view](./docs/screenshots/09-settings-quotas.png)

### Settings — Profile & Resumes (Masked)
![Settings Profile and Resumes view](./docs/screenshots/10-settings-profile.png)

### Insights — Outcomes, Conversion Funnel & Source Scorecard
![Insights view](./docs/screenshots/11-insights.png)

---

## Architecture Overview (v2)

```text
React / Vite (:5173)  <-- SSE /api/events -->  FastAPI Core (:8000)  --> SQLite WAL (ONLY writer)
                                                 |             ^
                   go_http: POST /v1/fetch-batch |             | go_kafka: jobs.raw / fetch.events
                   go_kafka: sync.requested      v             |
                                       [Redpanda (:19092) / Console (:8080)]
                                                 |             ^
                                                 v             |
                                         Go Fetcher Worker (:8090)
                                  (14 goroutines · SSRF DialControl · stateless)
```

Read **[docs/ARCHITECTURE_V2.md](./docs/ARCHITECTURE_V2.md)** for the full **v1 vs v2** comparison, scatter-gather barrier diagram, Kafka topic contracts, ADRs (why every decision was made), real live-testing bugs caught & fixed, and the pinned Phase 3 roadmap.

---

## Prerequisites

| Requirement | Needed For | Notes |
|---|---|---|
| **Python 3.12+** | All modes | `start.ps1` / `start.sh` auto-creates `backend/.venv` on first run |
| **Node.js 18+** | All modes | Installs `frontend/node_modules` automatically on first run |
| **Go 1.27+** | `go_http`, `go_kafka` | Only needed to build `services/fetcher-go/bin/fetcher[.exe]` |
| **Docker Desktop** | `go_kafka` (and Go `-race` on Windows) | On Windows, enable WSL2 (`wsl --install --no-distribution; wsl --update`) and cap RAM in `%USERPROFILE%\.wslconfig` (`memory=4GB`, `processors=2`, `swap=1GB`) |

---

## Setup Instructions

### 1. Configure Environment (`backend/.env` — never commit)
Copy `backend/.env.example` → `backend/.env` and fill in only the keys you use:
- `SERPAPI_API_KEY` — Workday / Apple / Wayfair / Prime Video / GCC X-Ray (`250/mo` free).
- `GEMINI_API_KEY` + `GEMINI_MODEL=gemini-3.5-flash-lite` — paced JD verification (`<=11 RPM`).
- Optional: `JSEARCH_RAPIDAPI_KEY`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, Gmail OAuth credentials.

> All secrets, tokens, `backend/data/job_applier.db`, and compiled Go binaries are gitignored. Never commit them.

### 2. Build the Go Fetcher Worker (auto-built by launchers if missing)

**Windows (PowerShell):**
```powershell
cd services\fetcher-go
go build -o bin\fetcher.exe .\cmd\fetcher
cd ..\..
```

**macOS / Linux:**
```bash
cd services/fetcher-go
go build -o bin/fetcher ./cmd/fetcher
cd ../..
```

### 3. Start Redpanda (Kafka) + Console (auto-started by launchers if unreachable)
```bash
docker compose --profile events up -d
docker compose --profile events ps
# Redpanda Console UI: http://127.0.0.1:8080
```
*(Topics created automatically by `redpanda-init`: `sync.requested`, `jobs.raw`, `fetch.events`, `jobs.dlq` with `10 MB` broker/topic limits on request/result topics.)*

---

## Running RoleSignal

### Windows (PowerShell)
Opens a single Windows Terminal window with **4 titled tabs** (`Go Fetcher`, `FastAPI`, `Vite UI`, `Redpanda`); pass `-NoTabs` to launch without Windows Terminal tabs.
```powershell
# Default — Go Fetcher + Redpanda/Kafka (full event-driven scatter-gather pipeline)
docker compose --profile events up -d
.\start.ps1

# Python monolith and go_http remain available if you start FastAPI yourself.
# start.ps1 / start.sh refuse those modes.

# Stop local servers (ports 8090, 8000, 5173)
.\stop.ps1
# Stop Redpanda containers too (if running)
docker compose --profile events down
```

### macOS / Linux (Bash)
```bash
chmod +x start.sh stop.sh

# Default — Go Fetcher + Redpanda/Kafka
docker compose --profile events up -d
./start.sh

# Python monolith and go_http remain available if you start FastAPI yourself.
# start.sh / start.ps1 refuse those modes.

# Stop local servers (ports 8090, 8000, 5173)
./stop.sh
docker compose --profile events down
```

*(You can also run `pwsh ./start.ps1` with PowerShell 7 on macOS/Linux.)*

### Local URLs
- **App UI:** http://127.0.0.1:5173
- **FastAPI Core:** http://127.0.0.1:8000/api/health
- **Go Fetcher (`go_http`/`go_kafka`):** http://127.0.0.1:8090/healthz
- **Redpanda Console (`go_kafka`):** http://127.0.0.1:8080

---

## Runtime Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `FETCH_BACKEND` | `go_kafka` | Launchers default to `go_kafka` and refuse `python` / `go_http`. Zero silent Python fallback (`sync_dispatcher.py` hardcodes `fallback=None`; no env override). FastAPI still accepts `python` / `go_http` if started by hand; pytest pins `python`. |
| `GO_FETCHER_URL` | `http://127.0.0.1:8090` | Go Fetcher Worker HTTP endpoint |
| `FETCHER_ADDR` | `127.0.0.1:8090` | Bind address for `fetcher` binary |
| `KAFKA_BROKERS` | `127.0.0.1:19092` | Redpanda/Kafka bootstrap servers (`go_kafka`) |
| `KAFKA_GROUP_ID` | `fetcher-go-workers` | Go consumer group on `sync.requested` |
| `KAFKA_PY_GROUP_ID` | `python-core-ingestor` | Python consumer group on `jobs.raw` + `fetch.events` |
| `KAFKA_WAIT_TIMEOUT_SECS` | `600` | Scatter-gather Stage 1 barrier timeout in `go_kafka` |

---

## Watching Live Kafka Events (`go_kafka`)

1. Open **Redpanda Console** at http://127.0.0.1:8080 → **Topics** → `fetch.events` or `jobs.raw` → **Messages** → **Live Tail**.
2. Click **On-Demand Sync** in RoleSignal (http://127.0.0.1:5173 → **Settings → Sources & Sync**).
3. Watch **Consumer Groups** (`fetcher-go-workers`, `python-core-ingestor`) drain **Lag** back to `0`, and inspect `jobs.dlq` for quarantined poison messages.
4. Optional terminal tail:
   ```bash
   docker exec -it rolesignal-redpanda rpk topic consume fetch.events --brokers redpanda:9092 -o end
   ```

See [docs/PHASE2_RUNBOOK.md](./docs/PHASE2_RUNBOOK.md) for hands-on chaos labs (poison-pill DLQ, kill-worker recovery, outbox failure lab).

---

## Running Tests & Verification

```powershell
# Python test suite (isolated in-memory SQLite for phase tests)
cd backend
.\.venv\Scripts\python.exe -m pytest -q

# Go unit tests
cd ..\services\fetcher-go
go test -count=1 ./...

# Go race detector (Windows without gcc -> run inside Docker)
docker run --rm -v "${PWD}:/app" -w /app golang:1.27 go test -race -count=1 ./...

# Frontend TypeScript check
cd ..\..\frontend
.\node_modules\.bin\tsc.cmd --noEmit

# Validate Redpanda Compose config
cd ..
docker compose --profile events config --quiet
```

---

## Troubleshooting

- **Docker Desktop says `unable to start` on Windows:** Run `wsl --install --no-distribution` and `wsl --update` in an elevated PowerShell, reboot, then start Docker Desktop from the Start Menu.
- **`FETCH_BACKEND=go_http` / `python` from the launcher:** Intentional — `start.ps1` / `start.sh` run `go_kafka` only. Start FastAPI by hand if you need those modes.
- **Want to verify monolith rollback?** Set `FETCH_BACKEND=python` and start uvicorn yourself; do not use `.\start.ps1` / `./start.sh`.
- **Single-laptop latency note:** Default `go_kafka` prioritizes durability, replayability, DLQ isolation, and live Kafka visibility; starting FastAPI manually with `FETCH_BACKEND=go_http` skips the broker hop if you only want minimum local latency.
