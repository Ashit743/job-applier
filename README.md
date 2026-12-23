# Job Applier & Career Hub (`v0.4.0`)

A local-first **Job Discovery, Data Enrichment & Application Tracker** built with **FastAPI + SQLite WAL + React/TypeScript + Google Material 3 UI** (plus an optional MV3 Chrome Extension `v0.3.0`).

- **No background CRON** — manual **On-Demand Sync** with real-time progress bar & persistent cross-tab state.
- **98 direct official free sources** — `78` ATS boards (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee) + `20` Tier-1 GCC & Rippling career portals (`Amazon`, `Atlassian`, `Rippling`, `Microsoft`, `PayPal`, `Morgan Stanley`, `NVIDIA`, `Qualcomm`, `Cisco`, `Adobe`, `GE HealthCare`, `Mastercard`, `HPE`, `Philips`, `Booking.com`, `Schneider Electric`, `JPMorgan Chase`, `Oracle`, `Honeywell`, `Nokia`).
- **Deep Data Enrichment** — automatic full-JD enrichment (`amazon.jobs`, Phenom `jobDetail`, Eightfold, JSON-LD + `404` detection), **`Short JD · Enrich`** warnings, curated SDE-2 comp bands (`Est. ≥₹25L`), notice-period flags, interview styles, **best resume story**, 1-click **Find Referrals**, and **Gemini Flash-Lite** JD verification.
- **Google Account / Material 3 UI** — clean light rail, pill buttons & chips, `Fresh ≤3d` / `Est. ≥₹25L` / `Full JD` / `Stretch 6y` / `AI Mismatches` filters, Kanban + Table, Application Snapshots, grounded Tailoring Studio, and portable JSON Backup Export.

## Quick Start

### Windows (PowerShell)
```powershell
.\start.ps1   # waits for backend /api/health before starting Vite & opening browser
.\stop.ps1
```

### macOS / Linux
```bash
chmod +x start.sh stop.sh
./start.sh    # health-gated native bash launcher
./stop.sh
# or with PowerShell 7 (pwsh): pwsh ./start.ps1
```

## Configuration (`backend/.env` — never commit)
Copy `backend/.env.example` → `backend/.env`:
- `SERPAPI_API_KEY` — Workday / Apple / Wayfair / Prime Video / GCC X-Ray (`250/mo` free).
- `GEMINI_API_KEY` + `GEMINI_MODEL=gemini-3.5-flash-lite` — dedicated to Free-Tier JD verification (`gemini-3.1-flash-lite` auto-fallback on `HTTP 503`).
- Optional: `JSEARCH_RAPIDAPI_KEY`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`.

See [HANDOFF.md](./HANDOFF.md) for architecture details and test commands.
