# RoleSignal

A local-first **Job Discovery, Data Enrichment & Application Tracker** (app version **`0.3.0`**) powered by **FastAPI + SQLite WAL + React/TypeScript**, with a stateless **Go Fetcher Worker** (**Architecture v2**).

> **Default Runtime Stack (`go_http` — zero Docker required, `<10s` startup):**
> Running `.\start.ps1` (Windows) or `./start.sh` (macOS/Linux) launches the **Go Fetcher Worker** (`:8090`, `/healthz`) + **FastAPI Core** (`:8000`, `FETCH_BACKEND=go_http`, `--reload`) + **Vite Frontend** (`:5173`).
> Optional event-driven **Redpanda/Kafka** mode (`go_kafka`) is activated with `.\start.ps1 -Mode kafka` / `./start.sh --mode kafka` (or `FETCH_BACKEND=go_kafka`), and in-process Python mode (also pinned by pytest) is available with `-Mode python` / `--mode python` (or `FETCH_BACKEND=python`). `.\stop.ps1` / `./stop.sh` tears everything back down cleanly whether or not Docker is running.

> **Current Role Scope:** RoleSignal is currently **highly optimized for one role profile** (Bengaluru Backend / Full-Stack SDE II). Generalizing scoring heuristics, rules, and sourcing templates across arbitrary roles will be taken up in a future iteration.

> **Architecture Docs:** [Architecture v2 — Design, Diagrams & ADRs](./docs/ARCHITECTURE_V2.md) · [Phase 2 Kafka Runbook & Chaos Labs](./docs/PHASE2_RUNBOOK.md) · Archived snapshots: [HANDOFF.md](./docs/archive/HANDOFF.md), [plan.md](./docs/archive/plan.md)

## Key Highlights

- **No background CRON** — manual **On-Demand Sync** with real-time SSE progress streaming (`GET /api/events`), 6-stage checklist strip, filterable sync log drawer, and persistent cross-tab state.
- **Direct official free sources** — watchlisted ATS boards (`Greenhouse`, `Lever`, `Ashby`, `SmartRecruiters`, `Workable`, `Recruitee`) + **`56` official enterprise portals** (`Amazon`, `Rippling`, `Microsoft`, `PayPal`, `Morgan Stanley`, `NVIDIA`, `Qualcomm`, `Cisco`, `Adobe`, `GE HealthCare`, `Mastercard`, `HPE`, `Philips`, `JPMorgan Chase`, `Oracle`, `Honeywell`, `Nokia`, Sitemap JSON-LD portals, and more). Live counts are tracked in **Settings → Sources & Sync** / **Watchlist & ATS** rather than hardcoded in docs.
- **Cold-board hygiene** — watchlisted boards with `roles_matched_ever == 0` are auto-demoted to `weekly` after `>=3` clean syncs. Disabled/non-default adapters (`jibe_official`, `atlassian_careers`) are excluded from active syncs due to reliability/zero yield.
- **Zero scraping** — never scrapes LinkedIn, Naukri, Indeed, Instahyre, Wellfound, or Cutshort, and never polls `*.myworkdayjobs.com` directly.
- **Deep enrichment & Gemini verification** — full-JD enrichment (`404` detection, ETag/`304` sitemap caching), comp bands, notice-period flags, **Go Track** segregation, Kanban + Table views, Application Snapshots, Tailoring Studio, and **Gemini Flash-Lite** JD verification paced at **`<=11 RPM` (`>=5.2s` gap)**.
- **Application lifecycle & referrals** — includes the **`referral_requested` ("Asked for Referral")** stage and a structured **`Application.channel`** column. Chrome extension was removed on `2026-12-27`; autofill is handled by **Simplify** (optional `ALLOWED_EXTENSION_ID` CORS regex in `backend/app/config.py` is inert unless set).
- **Scoring & ML status** — **`SCORING_VERSION = "6.0"` / `v6`** (`backend/app/services/scoring.py`, `test_ranking_v6.py`). `FocusPage` caps at `MAX_FOCUS_ROLES=5`, `MAX_PER_COMPANY=1`. `embeddings.py` and `reranker.py` remain frozen until `>=150` decisions and `>=25` outcomes.
- **Dual-fetcher policy** — Go (`services/fetcher-go`) is primary for all future fetcher adapters; Python in-process fetchers are kept for tests and parity. No silent fallback exists between backends (`sync_dispatcher.py` hardcodes `fallback=None`).
- **Retention & TTL pruning** — `raw_event_ttl_days = 3` (`backend/app/services/app_config.py`), `outbox_events` (`7d` published), and `processed_events` (`14d`).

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
         go_http (default): POST /v1/fetch-batch |             | go_kafka (opt-in):
         go_kafka (-Mode kafka): sync.requested  v             | jobs.raw / fetch.events
                                    [Optional: Redpanda (:19092) / Console (:8080)]
                                                 |             ^
                                                 v             |
                                         Go Fetcher Worker (:8090)
                                  (14 goroutines · SSRF DialControl · stateless)
```

Read **[docs/ARCHITECTURE_V2.md](./docs/ARCHITECTURE_V2.md)** for the full **v1 vs v2** comparison, scatter-gather barrier diagram, Kafka topic contracts, ADRs, real live-testing bugs caught & fixed, and explicit **Won't-Do / Out of Scope** decisions.

---

## Prerequisites

| Requirement | Needed For | Notes |
|---|---|---|
| **Python 3.12+** | All modes | `start.ps1` / `start.sh` auto-creates `backend/.venv` on first run |
| **Node.js 18+** | All modes | Installs `frontend/node_modules` automatically on first run |
| **Go 1.27+** | `go_http`, `go_kafka` | Only needed to build `services/fetcher-go/bin/fetcher[.exe]` |
| **Docker Desktop** | `-Mode kafka` (`go_kafka`) only | Not required for default `go_http`. On Windows, enable WSL2 (`wsl --install --no-distribution; wsl --update`) and cap RAM in `%USERPROFILE%\.wslconfig` (`memory=4GB`, `processors=2`, `swap=1GB`) |

---

## Setup Instructions

### 1. Configure Environment (`backend/.env` — never commit)
Copy `backend/.env.example` → `backend/.env` and fill in only the keys you use:
- `SERPAPI_API_KEY` — Workday / Apple / Wayfair / Prime Video / GCC X-Ray (`250/mo` free).
- `GEMINI_API_KEY` + `GEMINI_MODEL=gemini-3.5-flash-lite` — paced JD verification (`<=11 RPM`, `>=5.2s` gap).
- Optional: `JSEARCH_RAPIDAPI_KEY`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, Gmail OAuth credentials.

> This repo uses git; secrets, tokens, `backend/data/job_applier.db`, resumes, snapshots, and compiled Go binaries are gitignored. Never commit them.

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

### 3. Optional: Redpanda (Kafka) + Console (`-Mode kafka` only)
Only needed when running in `go_kafka` mode (auto-started by the launchers if unreachable):
```bash
docker compose --profile events up -d
docker compose --profile events ps
# Redpanda Console UI: http://127.0.0.1:8080
```
*(Topics created automatically by `redpanda-init`: `sync.requested`, `jobs.raw`, `fetch.events`, `jobs.dlq` with `10 MB` broker/topic limits on request/result topics.)*

---

## Running RoleSignal

### Windows (PowerShell)
In default `go_http` mode, opens a single Windows Terminal window with **3 titled tabs** (`Go Fetcher`, `FastAPI`, `Vite UI`). `-Mode kafka` opens **4 tabs** (adds `Redpanda` logs) and runs uvicorn without `--reload`. Pass `-NoTabs` to launch without Windows Terminal tabs, or `-NoBrowser` to skip opening the browser.
```powershell
# Default — go_http (Go Fetcher + FastAPI + Vite; zero Docker required, <10s startup)
.\start.ps1

# Optional — full Redpanda/Kafka event-driven stack
.\start.ps1 -Mode kafka

# Optional — in-process Python fetcher (tests/parity mode; no Go binary or Docker)
.\start.ps1 -Mode python

# Stop local servers (ports 8090, 8000, 5173) and Redpanda if running
.\stop.ps1
# Keep Redpanda running when stopping in kafka mode
.\stop.ps1 -KeepDocker
```

### macOS / Linux (Bash)
```bash
chmod +x start.sh stop.sh

# Default — go_http (no Docker required)
./start.sh

# Optional — full Redpanda/Kafka event-driven stack
./start.sh --mode kafka

# Optional — in-process Python fetcher (tests/parity mode)
./start.sh --mode python

# Stop local servers (and Redpanda if running; pass --keep-docker to leave it up)
./stop.sh
```

*(You can also run `pwsh ./start.ps1` with PowerShell 7 on macOS/Linux. Explicit `-Mode` / `--mode` overrides `$env:FETCH_BACKEND` / `FETCH_BACKEND`.)*

### Local URLs
- **App UI:** http://127.0.0.1:5173
- **FastAPI Core:** http://127.0.0.1:8000/api/health
- **Go Fetcher (`go_http` / `go_kafka`):** http://127.0.0.1:8090/healthz (`go_kafka` also exposes `/readyz`)
- **Redpanda Console (`-Mode kafka` only):** http://127.0.0.1:8080

---

## Runtime Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `FETCH_BACKEND` | `go_http` (launchers) | Accepted values: `go_http` (launcher default, zero Docker), `go_kafka` (or `-Mode kafka` / `--mode kafka`), `python` (parity & pytest). Zero silent fallback (`sync_dispatcher.py` hardcodes `fallback=None`). Note: `get_fetch_backend()` defaults to `go_kafka` if FastAPI is launched directly without setting `FETCH_BACKEND`. |
| `GO_FETCHER_URL` | `http://127.0.0.1:8090` | Go Fetcher Worker HTTP endpoint |
| `FETCHER_ADDR` | `127.0.0.1:8090` | Bind address for `fetcher` binary |
| `KAFKA_BROKERS` | `127.0.0.1:19092` | Redpanda/Kafka bootstrap servers (`go_kafka` only) |
| `KAFKA_GROUP_ID` | `fetcher-go-workers` | Go consumer group on `sync.requested` (`go_kafka` only) |
| `KAFKA_PY_GROUP_ID` | `python-core-ingestor` | Python consumer group on `jobs.raw` + `fetch.events` (`go_kafka` only) |
| `KAFKA_WAIT_TIMEOUT_SECS` | `600` | Scatter-gather Stage 1 barrier timeout in `go_kafka` |

---

## Watching Live Kafka Events (`-Mode kafka`)

1. Start with `.\start.ps1 -Mode kafka` or `./start.sh --mode kafka`.
2. Open **Redpanda Console** at http://127.0.0.1:8080 → **Topics** → `fetch.events` or `jobs.raw` → **Messages** → **Live Tail**.
3. Click **On-Demand Sync** in RoleSignal (http://127.0.0.1:5173 → **Settings → Sources & Sync**).
4. Watch **Consumer Groups** (`fetcher-go-workers`, `python-core-ingestor`) drain **Lag** back to `0`, and inspect `jobs.dlq` for quarantined poison messages.
5. Optional terminal tail:
   ```bash
   docker exec -it rolesignal-redpanda rpk topic consume fetch.events --brokers redpanda:9092 -o end
   ```

See [docs/PHASE2_RUNBOOK.md](./docs/PHASE2_RUNBOOK.md) for hands-on chaos labs (poison-pill DLQ, kill-worker recovery, outbox failure lab).

---

## Running Tests & Verification

```powershell
# Python test suite (isolated temp/in-memory SQLite; pins FETCH_BACKEND=python)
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

- **Starting without Docker Desktop:** Default `.\start.ps1` / `./start.sh` uses `go_http` and does not touch Docker at all. `.\stop.ps1` / `./stop.sh` also succeeds cleanly when Docker Desktop is closed.
- **Docker Desktop says `unable to start` on Windows (only for `-Mode kafka`):** Run `wsl --install --no-distribution` and `wsl --update` in an elevated PowerShell, reboot, then start Docker Desktop from the Start Menu.
- **Explicit backend override:** Passing `-Mode <mode>` or `--mode <mode>` overrides any `FETCH_BACKEND` value set in your shell environment.
