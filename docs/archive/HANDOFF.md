> [!NOTE] Historical snapshot archived on 2026-12-31.
> Superseded by `README.md`, `docs/ARCHITECTURE_V2.md`, and `.cursor/rules/repo-memory.mdc`.
> Read-only historical context — do not update this file.

# Project Handoff Context — RoleSignal (`v0.4.0`)

Use this file to resume seamlessly on **Windows** or **macOS** in **Antigravity IDE** or **VS Code**.

## 1. Where Everything Lives & Launch Scripts
- **Project Root:** `job-applier/`
- **Backend:** FastAPI + SQLModel + SQLite WAL (`backend/`) on `http://127.0.0.1:8000` (OpenAPI docs: `/docs`)
- **Frontend:** React + TypeScript + Vite (`frontend/`) — **Google Material 3 / Account UI** on `http://127.0.0.1:5173` (proxies `/api` → `8000`)
- **Extension (built, live DOM testing parked):** Manifest V3 (`extension/`, **`v0.3.0`**) — clipper + Full-JD Enrich (`POST /api/jobs/enrich-by-url`) + human-in-the-loop autofill
- **Local Data (gitignored — NEVER commit):** `backend/.env`, `backend/data/job_applier.db`, `backend/data/resumes/`, `backend/data/snapshots/`

### Cross-Platform Launch & Stop (Health-Gated!)
Both launchers wait for `http://127.0.0.1:8000/api/health == ok` before starting Vite, then wait for `5173` HTTP `200` before opening the browser.
```powershell
# Windows (PowerShell 5.1 or pwsh)
.\start.ps1
.\stop.ps1
```
```bash
# macOS / Linux (native bash — run chmod +x once)
chmod +x start.sh stop.sh
./start.sh
./stop.sh

# Or via PowerShell 7 (pwsh) on macOS/Linux:
pwsh ./start.ps1
```

## 2. Commands
```bash
# Backend dev server (Windows: .venv\Scripts\python.exe | macOS: .venv/bin/python)
cd backend && .venv/bin/python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

# Backend test suite (14+ unit & API tests)
cd backend && .venv/bin/python -m pytest -v

# Frontend dev / production build
cd frontend && npm run dev
cd frontend && npm run build
```

## 3. Architecture Summary (`v0.4.0`)
- **`backend/app/services/ats_sync.py`** — Official free public JSON APIs for **6 ATS platforms** (`greenhouse`, `lever`, `ashby`, `smartrecruiters`, `workable`, `recruitee`) across **78 live verified Bengaluru boards**.
- **`backend/app/services/enterprise_sync.py`** — **20 direct official Tier-1 GCC & Rippling APIs** (zero scraping, zero Workday `429`s, zero SerpApi credits!):
  - `Amazon` (`amazon.jobs`), `Atlassian` (`atlassian.com` JSON), `Rippling` (`api.rippling.com` — 84 BLR roles, full JDs)
  - **Eightfold PCSX (2s polite pacing):** `Microsoft`, `PayPal`, `Morgan Stanley`, `NVIDIA`, `Qualcomm`
  - **Phenom (serves direct `*.myworkdayjobs.com` URLs!):** `Cisco`, `Adobe`, `GE HealthCare`, `Mastercard`, `HPE`, `Philips`
  - **Jibe:** `Booking.com`, `Schneider Electric`
  - **Oracle Recruiting Cloud:** `JPMorgan Chase`, `Oracle`, `Honeywell`, `Nokia`
- **`backend/app/services/jd_enricher.py`** — Polite official full-JD enricher:
  - `amazon.jobs` search JSON (`base_query=<id>`)
  - Phenom `ddoKey="jobDetail"` (`jobSeqNo`) — upgrades ~600-char teasers into full 5,000+ char JDs
  - Eightfold `position_details`
  - Generic direct `custom` HTML `schema.org/JobPosting` JSON-LD + `404`/`410` liveness check
- **`backend/app/services/company_intel.py` + `data/company_profiles.json` + `data/company_tiers.json`** — **234 verified Tier-1/Tier-2 companies** (`83` GCC + `151` Established Product), curated SDE-2 comp bands (`Est. Band` vs `JD Listed`), interview style, known stacks, notice-period flag (`immediate_30d` / `standard_60d_ok`), JD completeness (`full` / `teaser` / `short`), and 1-click LinkedIn People **Find Referrals** URL.
- **`backend/app/services/classifier.py`** — 4-tier classifier (`gcc` | `established_product` | `early_or_unverified` | `service`), **183 blocked** IT service, Big 4, consulting, ER&D, and staffing firms.
- **`backend/app/services/scoring.py` (`SCORING_VERSION = "5.0"`)** — Frozen deterministic rubric: Bengaluru-only, `HARD_MAX_MIN_YOE = 7` (`6y` kept as visible **`Stretch 6y`** pill), full-JD `extract_min_yoe()`, permanent `is_competing_backend_language()` hard-gate (allows Node/TS + Python backend; blocks Java/Spring/Go/C++ traps), JD disqualifiers, `BAD_APPLY_DOMAINS` (shady/wrapper blocklist).
- **`backend/app/services/feedback.py`** — Bounded `[-12, +12]` Star/Skip feedback ranking adjustment without mutating Scoring v5 weights.
- **`backend/app/services/gemini_sourcing.py`** — Reserved **strictly for JD Verification** on Free Tier (`gemini-3.5-flash-lite` default + auto-fallback to `gemini-3.1-flash-lite` on `HTTP 503`). Single-call extraction returns `min_yoe`, `is_true_match`, `fit_score`, `team_domain`, `notice_flag`, `comp_hint`, `must_have_skills`, `dealbreakers`, and `best_resume_story`. Skips `<300`-char snippets to protect quota.
- **`backend/app/services/tailoring.py`** — Deterministic `grounded_local` mode by default (does not auto-consume `GEMINI_API_KEY` unless `LLM_PROVIDER=gemini` is explicitly set).
- **`backend/app/services/aggregators.py`** — `serpapi_gjobs`, `serpapi_workday` (covers Workday, `amazon.jobs`, `oraclecloud.com`, `microsoft`, `google`, `adobe`, `cisco`, `apple`, `aboutwayfair.com` with `_is_eng_title` & negative exclusions), optional `jsearch` / `adzuna`. **High-ROI X-Ray preset** disables broad overlapping Google Jobs queries to stretch SerpApi's 250/mo free quota.
- **`backend/app/services/on_demand_sync.py`** — Manual-only (no CRON) **SSE streaming 3-stage funnel**: `1a. Official ATS` → `1b. Tier-1 GCC & Rippling` → `1c. JD Enricher` → `1d. Search APIs` → `2. Code Filter & Prune (live direct_ats kept 60d!)` → `3. Gemini Verify`.
- **`frontend/src/context/SyncContext.tsx`** — Persistent streaming sync state across tab navigation + `localStorage` snapshot + sidebar live mini-progress pill.

## 4. Environment Keys (`backend/.env` — gitignored)
- `SERPAPI_API_KEY` — configured (`250/mo` free quota; check live counter in sidebar).
- `GEMINI_API_KEY` + `GEMINI_MODEL=gemini-3.5-flash-lite` — configured (JD verification only).
- Optional: `JSEARCH_RAPIDAPI_KEY`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`.

## 5. Key Rules & Parked Items
- **NEVER** scrape LinkedIn, Indeed, Naukri, Instahyre, bypass CAPTCHAs, or poll `*.myworkdayjobs.com` directly (`HTTP 429`).
- **Parked until later:** Chrome Extension live DOM testing, Playwright headed assisted pre-fill, read-only Gmail/IMAP sync.
- **Portable Backup:** Use **Companies & ATS → Sync Health → Export Backup JSON** to export Vault + Pipeline before moving machines (copy `backend/data/resumes/` PDF separately).


---

## 6. Verification & Comprehensive Addendum (`2026-12-22` — Preserved Full Chat Context)

> **Preservation note:** Sections 1–5 above are preserved **verbatim** (zero lines deleted). Because the project evolved substantially after the original `v0.4.0` handoff was written, this addendum records the **live-verified state as of `2026-12-22`** and summarizes every architectural change, audit, sprint fix, and open item from the full session history.

### 6.1 Verification Audit of Sections 1–5 (Outdated Claims vs Verified Reality)

| Original Claim (Sections 1–5) | Verified State on `2026-12-22` |
| --- | --- |
| `backend/data/job_applier.db` listed as gitignored | **Changed (Option C):** `.gitignore` now un-ignores **only** `!backend/data/job_applier.db` (placed after `backend/data/*` and `*.db`). `backend/.env`, `backend/data/gmail_token.json`, `backups/`, `resumes/`, `snapshots/`, `*.db-wal`, `*.db-shm`, `*.sqlite3`, and any other `*.db` remain ignored. **No `.git/` directory is initialized yet** — push only to a **strictly private** remote repo. |
| Header says `v0.4.0` | `backend/app/main.py` and `extension/manifest.json` report **`0.3.0`**; `scoring.py` uses **`SCORING_VERSION = "5.0"`**. |
| `14+ unit & API tests` | **`36` collected tests** (`backend/tests/test_api.py` + `backend/tests/test_sourcing_v2.py`). Last verified run: **`36 passed, 1 warning in 31.47s`**. |
| `78 live verified Bengaluru boards` | **`119` watchlisted `Company` rows** (`healthy: 37`, `empty: 76`, `new: 6`). |
| `20 direct official Tier-1 GCC & Rippling APIs` | **`33` enterprise portals** returned by `get_enterprise_portals()` in `backend/app/services/enterprise_sync.py`. |
| `data/company_profiles.json` + `data/company_tiers.json` + `183 blocked` | **Both split JSONs are deleted.** 100% of company data now lives in SQLite (`companycatalogentry` = **`841` rows**, `companyalias` = **`29` rows**, plus `Profile.blocked_companies_json` = **`288`**), seeded once from the single read-only bootstrap file `backend/app/data/company_catalog_seed.json` (`53,373` bytes). |
| `read-only Gmail/IMAP sync` marked "parked" | **Gmail OAuth read-only sync is LIVE & implemented** (`gmail_sync.py`, `alert_parser.py`, `alert_resolver.py`). Client ID/secret/project stay in `backend/.env`; OAuth user token persists in gitignored `backend/data/gmail_token.json` with automatic refresh and a minimalist `Configured` card (zero top warning banners). |
| `gemini_sourcing.py` skips `<300c` snippets | **Verified intact** (we briefly experimented with `stub_metadata` verification, then reverted and cleared all `97` title-only verdicts). Current DB: `stub_verified = 0`, `no_jd_skip = 179`, `unv_ge300 = 0`. |
| `frontend` dev/build | `tsc --noEmit` exits `0`; production build verified at `frontend/dist/assets/index-C9y1fzNY.js` (`344,516` B) and `index-DovtLcfX.css` (`25,640` B). |
| Live server ports (`8000`, `5173`) | **Currently `STOPPED`** after host restart; launch via `.\start.ps1` (Windows) or `./start.sh` (macOS/Linux). |

### 6.2 Verified `backend/.env` Key Presence (Booleans Only — Zero Values)
`APP_HOST=set`, `APP_PORT=set`, `SERPAPI_API_KEY=set`, `GEMINI_API_KEY=set`, `GEMINI_MODEL=set`, `JSEARCH_RAPIDAPI_KEY=set`, `GMAIL_CLIENT_ID=set`, `GMAIL_CLIENT_SECRET=set`, `GMAIL_PROJECT_ID=set`. *(Optional new env var: `ALLOWED_EXTENSION_ID` to pin a single 32-char `[a-p]{32}` Chrome extension ID.)*

### 6.3 Candidate Target Identity & Standing Rules
- **Profile:** Backend Software Engineer II in **Bengaluru / Bangalore / BLR** (4 YOE; primary **Node.js / TypeScript / Fastify / DynamoDB / Redis**; **Python backend** allowed, **no** Data Engineer / ETL / ML / MLOps; `4.5+ yrs` Healthcare domain = **badge only, zero score delta**).
- **Target comp & level:** `₹25 LPA+` Tier-1 / Tier-2 established product companies & GCCs (`2–6y`, `6y` shown as **`Stretch 6y`**; `HARD_MAX_MIN_YOE = 7`).
- **Go / Golang Future Track:** Preserved in `Go Track` pill while keeping `AI: Mismatch` accurate (no production Go yet).
- **India apply timing cue:** `Fresh · 9 AM` badge for `≤3d` postings (`9:00–10:30 AM IST` target window); `Applied Hour (IST, 0–23)` tracked in Application Snapshot.
- **Hard constraints:**
  - **NEVER** scrape LinkedIn, Indeed, Naukri, Instahyre, Wellfound, or Cutshort, bypass CAPTCHAs, or poll `*.myworkdayjobs.com` directly (`HTTP 429`).
  - **No CRON** (manual On-Demand Sync only; independent Gemini verifier auto-chains after sync/Gmail/resolve).
  - **No local Ollama**; Gemini stays on Free Tier Flash-Lite (`≤11 RPM`, `≥5.2s` gap via shared `acquire_gemini_slot()`).
  - **Never echo** API keys, `GMAIL_CLIENT_SECRET`, OAuth tokens, or personal phone/email values; never commit `backend/.env` or `backend/data/gmail_token.json`.

### 6.4 Live Verified Database Snapshot (`backend/data/job_applier.db`, `2026-12-22`, read-only)
- **File & SQLite state:** `job_applier.db` = `8,040,448` B (`~7.67 MB`), `job_applier.db-wal` = `828,152` B (`~809 KB`), `job_applier.db-shm` = `32,768` B, `journal_mode = wal`, `freelist_count = 369`, `PRAGMA busy_timeout = 15000`, `6` indexes (`idx_catalog_type_key`, `idx_job_company_id`, `idx_job_is_active`, `idx_job_company_type`, `idx_job_date_posted`, `idx_job_jd_fingerprint`), `0` orphan `jobsource` / `timelineevent` rows, `5` rolling backups in `backend/data/backups/` (`2026-12-19` to `2026-12-21`).
- **Table row counts:** `job: 408`, `jobsource: 695`, `timelineevent: 459`, `company: 119` (all watchlisted), `companycatalogentry: 841`, `companyalias: 29`, `profile: 1`, `resumevariant: 1`, `answerbankitem: 8`, `application: 0`, `contact: 0`, `savedquery: 14`, `domaincooldown: 3`, `appsetting: 10`, `syncrun: 1,398`, `rawingestionevent: 8,401`.
- **Active jobs (`408` total, `0` inactive):**
  - **By status:** `discovered: 378`, `applied: 16`, `skipped: 13`, `rejected: 1`. *(Note: `application: 0`, so the `16` applied roles were status-changed without formal `Application Snapshot` records yet.)*
  - **By `company_type`:** `gcc: 165`, `early_or_unverified: 160`, `established_product: 83`, `service: 0`.
  - **By `primary_apply_kind`:** `board: 233`, `direct_ats: 175`.
  - **By `source`:** `gmail_alert: 176`, `ats_sync: 68`, `serpapi_gjobs: 65`, `phenom_official: 42`, `eightfold_pcsx: 16`, `oracle_cloud: 12`, `amazon_jobs: 9`, `serpapi_workday: 9`, `rippling_ats: 7`, `sitemap_jsonld: 2`, `jibe_official: 1`, `microsoft_careers: 1`.
  - **JD & AI coverage:** `jd >= 1000c: 219`, `jd >= 300c: 229`, `jd < 300c: 179`; `ai_match: 71`, `ai_mismatch: 158`, `stub_verified: 0`, `no_jd_skip: 179`, `unv_ge300: 0`; `recommended_equiv: 71`, `work_mode_unknown: 229`, `undated: 210`.
- **Catalog (`companycatalogentry: 841`, `companyalias: 29`, `auto_learned: 3`):**
  - `service_hint: 308`, `established_product: 189`, `profile: 164`, `gcc: 105`, `healthcare: 48`, `team_domain: 27`.
  - Live `auto_learned` rows: `composio` (`established_product`, `auto_watchlist`), `fampay` (`established_product`, `auto_watchlist`), `symphoni hr` (`service_hint`, `auto_jd_signal`).
- **`domaincooldown` rows (`3`, all timestamps prior to `2026-12-22`):** `apply.careers.microsoft.com`, `careers.qualcomm.com`, `nvidia.eightfold.ai` (all HTTP `429`).
- **`appsetting` keys:** `custom_title_regexes`, `default_free_mode`, `disabled_builtin_title_regexes`, `gmail_account_email`, `gmail_last_error`, `gmail_last_sync_at`, `gmail_needs_reauth`, `gmail_processed_ids`, `jsearch_quota`, `last_registry_audit_at`.

### 6.5 Major Features & Changes Shipped Since Original `v0.4.0` Handoff
1. **Gmail Alert Ingestion & Resolver Pipeline (zero scraping):**
   - `gmail_sync.py`: `GMAIL_CLIENT_*` in `.env`, token in gitignored `backend/data/gmail_token.json`, automatic refresh under `_TOKEN_LOCK` + atomic temp-file `os.replace()`, balanced fetch (`max_messages=100` + secondary Naukri/Indeed/Instahyre query).
   - `alert_parser.py`: local decoding of LinkedIn `/comm/jobs/view/`, Indeed `jk=` (`viewjob?jk=`), and Instahyre SES redirects; subject hints; truncated trailing `<td style="` stripping & entity decoding; cross-card snippet isolation; role/suffix company fragment rejection; empty/`Job Posting (...)` filtering.
   - `alert_resolver.py`: filters `service` first → matches existing official `direct_ats` DB rows (level-safe similarity `>=0.60`, never deletes tracked/applied jobs or rows with an `Application`) → probes Greenhouse/Lever/Ashby/SmartRecruiters for verified `gcc`/`established_product` → auto-adds board & upgrades JD.
2. **Independent Gemini Verification & Enrich-Before-Verify:**
   - Dedicated `gemini_task_manager` (`GET /api/gemini/task/status`, `POST /api/gemini/task/start|cancel|clear`) with separate progress bar in `JobsPage.tsx` and sidebar status widget, completely decoupled from `On-Demand Sync` (`task_manager`).
   - Enrich-before-verify: `resolve_alert_jobs()` + `try_enrich_single_job()` (guarded by `NEVER_FETCH_HOSTS` & `safe_http_get()` SSRF checks) run **before** Gemini. Dead `404`/`410` official URLs mark inactive & return HTTP `410`; thin postings still `<300` chars are **skipped** (HTTP `422` on single-job verify, **`No JD · Skip AI`** badge in `JobsTable.tsx`, `stub_verified = 0`).
3. **Full SQLite Company Catalog Consolidation + Dynamic Learning:**
   - Added `CompanyCatalogEntry` and `CompanyAlias` in `models.py` + `company_catalog.py`; deleted `company_tiers.json` & `company_profiles.json`; created single read-only bootstrap seed `company_catalog_seed.json`; stripped hardcoded company tuples/dicts from `classifier.py` and `company_intel.py`.
   - `record_detected_company()` dynamically persists newly detected `service_hint` (from JD staffing signals), `gcc`, and `established_product` entries with canonicalization, generic/short-token guards, conflict guards, `begin_nested()` `IntegrityError` handling, `meta_json.origin` provenance, and post-commit cache refresh (`ingestion.py`, `auto_discovery.py`, `alert_resolver.py`, `routers/companies.py`).
   - `remove_user_watchlist_entry_if_unused()` cleans up `origin="user_watchlist"` entries on company delete/rename/un-watchlist.
   - `classifier.py`: `_matches_company_token()` enforces word-boundary matching for **all** `blocked_companies_json` and `service_hint` checks.
4. **Sync, UAT #1 & UI/UX Improvements:**
   - Fixed Rippling portal lambda bug (`770` fetched, `0` errors), SerpApi timeout (`60s → 35s`, `max_retries=1`), `task_manager` `1/13` stuck-bar bug (snaps `done = total`), and `include_gmail` option + `resolve_alerts` stage in `On-Demand Sync`.
   - Fixed all 10 UAT bugs (`UAT-BUG-001`–`010`): `applied` KPI counts only `APPLIED_OR_BEYOND`, `ftc`/`fixed-term contract` mismatch rule, `tesco polska → tesco` alias, `Direct ATS` pill, always-visible `Verify All`, inline Watchlist/Edit on Companies & Contacts, `localStorage` toast dedup across `F5`, `Applied Hour (IST)`, `DELETE /api/jobs/{id}/events/{event_id}`.
   - Implemented Senior UI/UX & PM `Now` batch: action-first `DashboardPage` (`Today's Queue` + `Due Follow-ups`), `JobDetailDrawer` triage (`1/N`, `←`/`→`, `J`/`K`/`S`/`X`/`Esc`, `decodeJdDisplay()`), merged `Interested Companies` into `Companies & ATS`, reduced `Configuration` to **4 tabs**, deduplicated `SerpApi (shared)` quota, hash routing (`#/dashboard`, `#/jobs`, etc.).
5. **Parallel 4-Subagent Deep Audit & Sprints A–D (all completed & tested):**
   - **Sprint A (`AUD-01`–`05`):** alert resolver status/`Application` delete guard; `PUT /api/profile` & `PATCH /api/jobs/{id}` preserving `ai_verdict` + metadata; `safe_http_get()` per-hop redirect SSRF + `ip.is_global` (blocks RFC 6598 `100.64.0.0/10` & `0.0.0.0`); `CHROME_EXTENSION_ORIGIN_REGEX` fixed `[a-z]` → `[a-p]{32}` + optional `ALLOWED_EXTENSION_ID`; `PRAGMA busy_timeout=15000`, `checkpoint_sqlite_wal()` on shutdown & backup, `DEFAULT_MAX_RAW_EVENTS_PER_REASON=5` (`not_blr`/`title_miss`=`3`), `3d` event & no-op `SyncRun` TTL, `23` orphan child rows cleaned.
   - **Sprint B (`AUD-09`, `10`, `11`, `15`, `16`):** tightened `TRACK_MISMATCH_PATTERNS` (`Contract`, `Automation Engineer`, `Senior Lead`, `Junior`, `AI Engineer`, `III`/`IV`/`3`/`4`, `MTS-3/4`, trailing `, Staff`, `Senior Consultant`, `Lead Software/Full Stack`, `Mobile Platform`; keeps `MTS` I/II & dual `Java/Python`); blocked `kitjob.in`; capped `acceptance_score` at `25%` on `AI: Mismatch`; hardened `alert_parser.py`; unified canonical `dedup_hash` in `on_demand_sync.py` & merged `4` duplicate clusters; cleaned `genesys` cross-tier conflict & alnum dup pairs; added `'jp morgan and chase' → 'jpmorgan chase'`; unified **`Chance %`** headline badge on Kanban/Drawer (matching Dashboard/Table); filtered hard mismatches out of `Go Track`.
   - **Sprint C (`AUD-06`, `07`, `08`, `18`, `19`):** `250ms` search debounce, decoupled `refreshMeta`/`refreshJobs`, unfiltered `allJobs` for `DashboardPage`, lightweight 8s `refreshJobsTick`, `localStorage` persistence for `jobsView` & `jobsQuickFilter`; `SyncContext` monotonic seq & double-start guards; typed `ApiError` (`410`/`422`) + disabled Verify on closed/thin non-direct stubs; Drawer `detailSeqRef` + `tailorPack` reset + `isComposing`/`isContentEditable`/CapsLock guards + inline `Confirm Delete / Cancel`; `selectedIds` pruning + `geminiMeta` refresh; `JobsTable` hides `AI: Pending` on ineligible rows; `ConfigurationPage` `catalog_summary` chips + `SerpApi (shared)` dedupe + removed `code_default`/`classifier.py` copy; WCAG `--text-subtle` / `--warning` contrast tweaks.
   - **Sprint D (`AUD-12`, `13`, `14`, `17`):** `record_detected_company()` `begin_nested()` `IntegrityError` handling + deferred post-commit cache refresh + `remove_user_watchlist_entry_if_unused()`; centralized `acquire_gemini_slot()` across all callers (incl. `503` fallbacks, `on_demand_sync`, `gemini-search`) + 1h Gemini `429` cooldown + re-fetch `Job` by ID inside batch loop + forwarded `include_gmail` in `run_on_demand_sync()` + full `build_job_enrichment()` fields; fixed unreachable `429`/`403` cooldowns & `NEVER_FETCH_HOSTS` in `jd_enricher.py`; `gmail_sync` `_TOKEN_LOCK` across load/refresh/persist + atomic `os.replace()`; CSV leading-space/`\n` escaping; printable resume `http`/`https` `<a href>` validation; removed hardcoded greeting name from `alert_parser.py`.

### 6.6 Complete Current File Index
- **Backend routers (`backend/app/routers/`):** `analytics.py`, `applications.py`, `companies.py`, `config.py`, `contacts.py`, `jobs.py`, `profile.py`, `sourcing.py`.
- **Backend services (`backend/app/services/`):** `aggregators.py`, `alert_parser.py`, `alert_resolver.py`, `app_config.py`, `ats.py`, `ats_discovery.py`, `ats_sync.py`, `auto_discovery.py`, `classifier.py`, `company_catalog.py`, `company_intel.py`, `enterprise_sync.py`, `feedback.py`, `gemini_sourcing.py`, `gmail_sync.py`, `http_utils.py`, `ingestion.py`, `jd_enricher.py`, `jsonld_crawler.py`, `on_demand_sync.py`, `scoring.py`, `tailoring.py`, `task_manager.py`.
- **Backend seed & tests:** `backend/app/data/company_catalog_seed.json`, `backend/tests/test_api.py`, `backend/tests/test_sourcing_v2.py`.
- **Frontend (`frontend/src/`):** `App.tsx`, `api.ts`, `types.ts`, `index.css`, `main.tsx`, `context/SyncContext.tsx`, `pages/{DashboardPage,JobsPage,CompaniesPage,VaultPage,ContactsPage,ConfigurationPage}.tsx`, `components/{AddJobModal,ImportAlertModal,JobDetailDrawer,JobsTable,KanbanBoard,StatusBadge}.tsx`.
- **Launchers & Extension:** `start.ps1`, `stop.ps1`, `start.sh`, `stop.sh`, `extension/{manifest.json,content.js,popup.html,popup.css,popup.js,README.md}`.

### 6.7 Open Items, Operational Watchlist & Recommended Next Steps
1. **Git initialization & WAL rule:** There is still no `.git/` directory. Before running `git add backend/data/job_applier.db`, **always stop FastAPI via `.\stop.ps1`** (flushes the `~809 KB` `-wal` file into `job_applier.db`), and push **only to a strictly private repo**.
2. **Application tracking habit:** `16` jobs are currently marked `applied`, but `application` table has `0` rows — log `Application Snapshot` (resume variant, `Applied Hour IST`, referral flag) to unlock callback analytics.
3. **Gmail Indeed filter:** Apply the Gmail `JobAlerts` filter retroactively to matching conversations so older Indeed `Updates` emails get ingested on the next sync.
4. **DB hygiene:** `rawingestionevent` (`8,401`) and `syncrun` (`1,398`) continue growing (~`8 MB` DB, `freelist_count: 369`). Periodically run Prune (now uses `3d` TTL for raw events & no-op runs); optional `VACUUM` after pruning. Review `76/119` `empty` watchlisted boards quarterly.
5. **Verification & manual checks:** Run the post-Sprint A–D UAT pass against `http://localhost:5173` (start servers first with `.\start.ps1`), plus manual Chrome checks for Kanban drag-and-drop (`UAT-014`) and offline banner (`UAT-004`).
6. **Deferred low-priority polish (do NOT block daily applying):** Collapse 9-column Kanban to 5 lanes; remove duplicate `Blocked Companies` input from `Profile & Vault`; allow clearing `follow_up_at: null`; prune `14` unused `api.ts` methods; add `useDialogFocus` trap / Escape priority; align `connectGmailOAuth` vs CLI copy; memoize `SyncContext` provider / `Set<number>` / pre-grouped Kanban `Map`.
7. **Still parked:** Chrome Extension live DOM testing (optional `ALLOWED_EXTENSION_ID` pin ready in `backend/.env`), Playwright headed pre-fill.

---

## 7. `2026-12-22` — Phases 1–3 Complete (`PersonalConfig`, Multi-Source Filtering, Indeed Ingestion, ATS/Portal Fixes, Additive JSearch Auto-Pacing & Liveness)

> **Preservation note:** Sections 1–6 above are preserved **verbatim** (zero lines deleted).

### 7.1 Summary of Changes Implemented

1. **Phase 1 — `PersonalConfig` + Multi-Source Filtering**
   - Versioned `PersonalConfig(BaseModel)` (`schema_version=1`, persisted in `AppSetting(key="personal_config_v1")`) with regex validators, `PERSONAL_CONFIG_SECTIONS` (`location`, `yoe`, `stack`, `titles`, `scoring`, `sourcing`), bind-URL-scoped thread-safe cache with invalidation, legacy `AppSetting` hydration & bidirectional mirroring.
   - Injected `cfg: PersonalConfig | None = None` across `scoring.py`, `feedback.py`, `company_intel.py`, `gemini_sourcing.py`, `gmail_sync.py`, `ats_sync.py`, `on_demand_sync.py`, and `aggregators.py`.
   - Security & compliance invariants remain **hardcoded** (not exposed in `PersonalConfig` or UI): `NEVER_FETCH_HOSTS`, `safe_http_get()` / `ip.is_global`, `acquire_gemini_slot()`, CORS extension regex, and `.env` secrets.
   - Backup export bumped to `schema_version="0.5"` (includes `personal_config_v1`, zero secrets) + added non-destructive `POST /api/sourcing/backup/import`.
   - Multi-source filtering across `Job` + `JobSource` (including `gmail_alert:<sub_source>` and repeated/comma-separated `sources` params) backed by dynamic SQLite `source_facets` in `GET /api/jobs/meta`, plus grouped Material 3 multi-select `Sources` popover persisted in `localStorage` (`job_applier_sources_filter_v1`).
   - Full `PersonalConfig` editor + per-section `Reset Section` + `Save & Re-score Locally (0 Gemini)` added inside the existing **`Rules & Profile Sources`** tab (still **4 tabs** in `ConfigurationPage.tsx`).

2. **Phase 2 — Indeed Emails, Auto-Classification, ATS/Portal Fixes & Additive JSearch Auto-Pacing**
   - Dedicated `_parse_indeed_email()` in `alert_parser.py` (2-pass `_unwrap_indeed_jk()`, strict per-card isolation, INR salary `comp_hint`, `_infer_sub_source()`).
   - Expanded Gmail query (driven by `PersonalConfig`) to capture unlabeled Indeed `Updates` emails + `POST /api/sourcing/gmail/backfill-indeed?days=30` + `Backfill Indeed (30d)` UI action.
   - Piggybacked `company_category` + `company_category_confidence` on the existing single Gemini JD call (zero extra calls); `apply_gemini_company_category()` persists only `"high"`-confidence unknown companies (`origin="auto_gemini_jd"`), never overwriting seeded/user-curated catalog entries.
   - Fixed missing `from urllib.parse import urlsplit` `NameError` in `enterprise_sync.py`, capped portal read timeouts (`15–18s`), classified `dns_error` / `timeout_error` / `rate_limited_429` / `blocked_403` / `slug_404` / `parse_error`, retired dead `Booking.com` Jibe portal (live `get_enterprise_portals()` count is now **`32`**, and `CompaniesPage.tsx` label updated `28 → 32 GCC portals`), added Eightfold jittered delays (`2.5–4.5s`) + `Retry-After` handling, and added sitemap pre-filtering + skip-already-ingested in `jsonld_crawler.py` / `enterprise_sync.py` (`MAX_PAGES_PER_RUN = 16`).
   - Implemented `Company` board health taxonomy (`healthy`, `ok_zero_blr`, `slug_404`, `rate_limited_429`, `blocked_403`, `timeout_error`, `dns_error`, `parse_error`) + 1-click `Re-discover` action on `slug_404` in `CompaniesPage.tsx`.
   - Upgraded `alert_resolver.py`: normalized `title_match_score()`, expanded `candidate_slugs_for_company()`, `_probe_board_with_collision_guard()` (incl. `api.eu.lever.co`, Ashby `?includeCompensation=true`, Workable, Recruitee), 14-day negative-probe cache (`ats_negative_probe_cache`), auto-probing all non-`service` companies, `passive_register_ats_board()`, and `follow_redirects=False`.
   - **SerpApi left untouched** (`serpapi_gjobs`, `serpapi_workday`, High-ROI X-Ray). JSearch wired strictly as **additive/supplementary** via `SOURCE_PRECEDENCE` (`jsearch: 1 < gmail_alert: 2 < serpapi_*: 3 < enterprise: 4 < direct ATS: 5`), RapidAPI quota/reset header persistence, `compute_jsearch_budget()` calendar auto-pacing (steady `num_pages=1` vs late-month surplus `>=12/day → num_pages=2`), persisted `jsearch_query_cursor` rotation, `employment_types="FULLTIME"`, `exclude_job_publishers`, `work_from_home="true"` (remote), `is_direct: true` apply-link preference + passive ATS discovery, and quota/reset/next-sync budget readout in sidebar & `ConfigurationPage.tsx`.

3. **Phase 3 — Older-Role Liveness Verification + Clear "New vs. Merged" Explanation**
   - Layer 1 feed-diff auto-expiry (`missed_sync_expire_threshold=2`; skips incremental `sitemap_jsonld` fetches; logs `TimelineEvent("auto_expired", ...)`; sets `listing_closed=True`; sets `is_active=False` **only** when `status == "discovered"` and no `Application` row exists). Tracked/applied jobs stay active with a `Listing Closed` pill.
   - Layer 2 targeted liveness recheck (`recheck_older_jobs_liveness()` + `POST /api/jobs/recheck-liveness?limit=30&min_age_days=14`, respecting `NEVER_FETCH_HOSTS` and `DomainCooldown`, plus `Recheck Liveness` button in `JobsPage.tsx`).
   - Kept only the existing `New` and `Merged` counters (no extra sync-state filters or merge states) with inline tooltips/legend in `CompaniesPage.tsx`, clarified completion toasts in `SyncContext.tsx`, `Listing Closed` pill in `JobsTable.tsx`/`JobDetailDrawer.tsx`, and chronological **Source Trail** in `JobDetailDrawer.tsx`.

### 7.2 Schema Additions & New API Endpoints
- **Added SQLite columns (idempotent `ALTER TABLE`):**
  - `job`: `sub_source`, `last_seen_in_feed_at`, `missed_sync_count`, `listing_closed`
  - `jobsource`: `sub_source`
  - `company`: `last_http_status`, `last_sync_error`, `last_sync_at`
- **Added index:** `idx_job_sub_source` (**`7` indexes total**: `idx_catalog_type_key`, `idx_job_company_id`, `idx_job_company_type`, `idx_job_date_posted`, `idx_job_is_active`, `idx_job_jd_fingerprint`, `idx_job_sub_source`).
- **New endpoints:**
  - `GET /api/config/personal`, `PUT /api/config/personal?rescore=false`, `POST /api/config/personal/reset?section=...&rescore=false`
  - `POST /api/sourcing/backup/import`
  - `GET /api/jobs/meta`
  - `POST /api/sourcing/gmail/backfill-indeed?days=30`
  - `POST /api/jobs/recheck-liveness?limit=30&min_age_days=14`

### 7.3 Changed Files Index
- **Backend:** `app/models.py`, `app/database.py`, `app/schemas.py`, `app/routers/{config,jobs,sourcing,companies}.py`, `app/services/{app_config,scoring,feedback,company_intel,gemini_sourcing,gmail_sync,alert_parser,alert_resolver,ats_sync,enterprise_sync,jsonld_crawler,ingestion,aggregators,on_demand_sync,jd_enricher}.py`, `tests/{test_api,test_sourcing_v2}.py`.
- **Frontend:** `src/{types,api,App}.ts(x)`, `src/context/SyncContext.tsx`, `src/pages/{ConfigurationPage,JobsPage,CompaniesPage}.tsx`, `src/components/{JobsTable,JobDetailDrawer}.tsx`.

### 7.4 Verified Test, Build & Live DB Migration Results
- **Backend pytest (`backend/`):** `39 passed, 1 warning in 30.56s` *(includes Phase 1, Phase 2, and Phase 3 test suites; warning is pre-existing `StarletteDeprecationWarning`)*.
- **Frontend typecheck & build (`frontend/`):** `npx tsc --noEmit` + `npm run build` exit `0` after the `28 → 32 GCC portals` fix (`dist/index.html 0.71 kB`, `dist/assets/index-DovtLcfX.css 25.64 kB`, `dist/assets/index-gLf3bZxo.js 367.01 kB`, built in `2.68s`).
- **Live DB backup:** `backend/data/backups/job_applier_20261222_123058.db` (`8,040,448` B).
- **Live DB post-migration verification (idempotent `init_db()` run twice, `before == after`):**
  - `jobs: 444` (all active), `applied: 15`, `applications: 0`, `companies: 119`, `catalog: 841`, `jobsource` orphans: `0`, active enterprise portals: `32`.
  - Gmail `sub_source` backfill: `job` (`indeed: 16`, `linkedin: 132`, `naukri: 59`), `jobsource` (`indeed: 19`, `linkedin: 188`, `naukri: 72`).
  - Note: `git` CLI is not installed on this Windows PATH, so `git status` was not run.

### 7.5 Remaining Manual UI Checks
1. Launch services via `.\start.ps1` (currently stopped) and verify visually in Dark & Light modes:
   - `Configuration → Rules & Profile Sources`: `PersonalConfig` editor, `Reset Section`, `Save & Re-score Locally (0 Gemini)`.
   - `Configuration → Quotas & Gmail`: `Backfill Indeed (30d)` button and JSearch remaining credits, reset countdown, and next-sync budget.
   - `Job Pipeline`: grouped multi-select `Sources` popover (incl. `gmail_alert:indeed` & `localStorage` persistence), `Recheck Liveness` button, `Listing Closed` pill.
   - `Companies & ATS`: `32 GCC portals` label, board health badges, 1-click `Re-discover` on `slug_404`, and `New` vs `Merged` tooltips/legend.
   - `Job Detail Drawer`: chronological **Source Trail** and `Listing Closed` badge.
   - Previously blocked manual checks: `UAT-014` (Kanban drag-and-drop) and `UAT-004` (offline backend banner).

---

## 8. `2026-12-22` — Source Quality, Catalog Hygiene & Coverage Sprint (Phases 1–3 Complete)

> **Preservation note:** Sections 1–7 above are preserved **verbatim** (zero lines deleted).

### 8.1 Changes Shipped Across Phases 1–3
- **Phase 1 — Critical Data Hygiene, Staffing Leaks, Aliases & Alert Parser Hardening:**
  - Deleted watchlisted `Company` ID `120` (`7-Eleven Global Solution Center – India` → mismatched `smartrecruiters:PentozTechnology`) and reset job `#686`'s `apply_url` back to its LinkedIn view URL.
  - Verified `Company` ID `121` (`smartrecruiters:SAPITBusinessSysteme`: `HTTP 200`, `1,660` total / `90` India postings incl. `"Bangalore - Campus"` & `"SAP ABAP"`, matching `jobs.sap.com` sequential IDs); kept board and normalized name `"SAP Careers"` → `"SAP"`.
  - Hardened `ats_discovery.py` (`is_slug_plausible_for_company()`) and `alert_resolver.py` (`_company_name_similarity()`, `_names_match_strict()`, `passive_register_ats_board()`) to require strong canonical org-name similarity against the ATS API's returned company/board name — never auto-adding solely from job-title similarity.
  - Fixed `_matches_company_token()` in `classifier.py` with safe compact alphanumeric normalization (`len >= 6`, catches `"H R FACTOR"` vs `"hr factor"` and `"Citius Tech"` vs `"citiustech"` without short-token false positives).
  - Synced `3` `profile_blocked_only` entries (`citius tech`, `e-infochips`, `global logic`) and `25` leaked staffing/IT-service agencies into `company_catalog_seed.json`, SQLite `companycatalogentry` (`service_hint`), and `Profile.blocked_companies_json` (`100%` parity achieved).
  - Added `_is_invalid_company_name()` and `recover_company_from_alert_context()` (preferring per-card `). <Company> · Bengaluru` over email subject line) in `alert_parser.py`.
  - Added `16` missing canonical `CompanyAlias` entries (incl. `ADCI - Karnataka → amazon`, `Okta Identity India → okta`, `Tesco Bengaluru → tesco`, `Ibm India Pvt → ibm`, `Booking → booking.com`, `Fidelity → fidelity investments`, `AMEX → american express`, `Barracuda Networks Inc. → barracuda`, `CITI → citibank`, `Curefit → cult.fit`, `1MG → tata 1mg`, `Lilly → eli lilly`, `CISCO Credit → cisco`, `Cargill Business Services India → cargill`, fixed typo `Cleartap → clevertap`, standardized `Hewlett Packard → hp inc`) and promoted `20` GCCs + `13` product companies (plus alias targets `fidelity investments`, `booking.com`).
  - Cleaned live untouched `discovered` rows (never touching `applied`/`interviewing`/`offer`/`Application`): `17` real company names recovered (incl. `#578 → Ecolab`, `#734 → Larsen & Toubro`), `2` unrecoverable invalid rows deactivated, `30` service/staffing rows deactivated (incl. `H R FACTOR`, `Bounteous`, `Ridik`), `9` alias-updated (`1` dup deactivated), `56` promoted/rescored locally (`0` Gemini quota).
- **Phase 2 — New Target Companies & Live-Verified Boards / Portals:**
  - Added `MiQ` (`established_product`), `athenahealth` (`gcc` + `healthcare` badge), `Netcore Unbxd` (`established_product` + aliases `netcore`, `unbxd`), `Yellow.ai` (`established_product`), and `CarDekho` (`established_product`) to seed + SQLite.
  - Evicted `visa` from `ats_negative_probe_cache`.
  - Live-verified and added `5` Direct ATS boards: `Couchbase` (`greenhouse:couchbaseinc`), `MiQ` (`greenhouse:tradingco`), `Cloudflare` (`greenhouse:cloudflare`), `Braze` (`greenhouse:braze`), `Zomato` (`smartrecruiters:Zomato1`). Kept `Razorpay` (`greenhouse:razorpaysoftwareprivatelimited`; `razorpay` is `404`).
  - Live-verified and added `athenahealth` (`phenom_official`, `careers.athenahealth.com` — `15` total, `+3` BLR Workday links added). Updated `CompaniesPage.tsx` label `32 → 33 GCC portals` and rebuilt frontend.
  - **Explicitly skipped (failed live `200 OK` + non-empty org-name verification):** `Visa` (`SR visa`/`Visa`/`VisaInc` `total=0`; GH/Ashby `404`), `Postman` (`404`), `Confluent` (`Ashby` `total=0`; GH/Lever `404`), `Sprinto` (`404` / `total=0`), `American Express` (`aexp.eightfold.ai` `404`), `Nutanix` (`careers.nutanix.com` `403`).
- **Phase 3 — Eightfold Pagination, Oracle Cloud Bare-India Check, Additive JSearch & X-Ray Presets:**
  - Paginated `_fetch_eightfold_pcsx()` in `enterprise_sync.py` (up to `4` pages × `10` items = `40` jobs, early stop, ID dedup, `3.0–4.5s` jittered delay between pages, immediate abort on `429` tripping `DomainCooldown` + honoring `Retry-After`).
  - Added deferred `ById` description check in `_fetch_oracle_cloud()` for bare `"India"` `PrimaryLocation` rows matching eng titles (within `max_details`). Confirmed `JPMorgan Chase` (`19` BLR/KA, filtered by `III`/`Lead`/`Java`), `Roche` (`20` India, `0` BLR), `Atlassian` (`[]`), `Intuit` (`16` BLR mostly `staff-`/`manager`), and `10` `ok_zero_blr` Indian product boards all pass location checks cleanly (`(True, 'exact')`).
  - Expanded `DEFAULT_JSEARCH_TARGET_COMPANY_QUERIES` in `app_config.py` from `7` → `20` (all `12` requested targets + `American Express` & `Nutanix` + existing `6`), added `RejectionCollector` observability to `run_jsearch_auto_paced()` in `aggregators.py`, and added `crowdstrike`/`expedia`/`miqdigital` host mappings in `_fetch_serpapi_workday()`.
  - Enabled `SavedQuery` `#12` (`Apple`/`Wayfair`/`Prime Video`) and added `#17` (`Walmart`/`Target`/`Salesforce`/`ServiceNow`) and `#18` (`CrowdStrike`/`Expedia`); kept `#8` (`NIKE`) and `#9` (`Autodesk`) disabled.

### 8.2 Verified Test, Build & Before/After DB Metrics
- **Backup before edits:** `backend/data/backups/job_applier_20261222_173653.db`.
- **Backend pytest (`backend/`):** `40 passed, 1 warning in 31.17s` *(includes new `test_source_quality_hygiene_collision_pagination_and_jsearch`)*.
- **Frontend build (`frontend/`):** `npx tsc --noEmit` + `npm run build` exit `0` (`dist/assets/index-DqYPysR2.js 367.01 kB`, `gzip: 99.14 kB`).
- **Before → After live DB snapshot (`backend/data/job_applier.db`):**
  - `active_jobs`: `438 → 409` (`33` untouched `discovered` deactivated: `30` service/staffing, `2` invalid, `1` alias dup)
  - `applied_or_beyond`: `15 → 15` (`0` tracked/applied affected)
  - `direct_source_jobs`: `161 → 165` (`+1` MiQ, `+3` athenahealth)
  - `gcc`: `164 → 205` · `established_product`: `83 → 99` · `early_or_unverified`: `191 → 105` (`-45%`)
  - `service` leaks (column & live classifier): `0 → 0` · `blocked_only` missing from `service_hint`: `3 → 0`
  - `watchlisted_companies`: `121 → 125` · `enterprise_portals`: `32 → 33`
  - `enabled serpapi_workday presets`: `2 → 5` · `jsearch_target_company_queries`: `7 → 20`
  - `jsearch_primary_jobs`: `0 → 0` (`jsearch_jobsource: 1` preserved; `158/200` credits left, next On-Demand Sync will use new `20`-company pool + `RejectionCollector`)
  - `visa` in negative probe cache: `True → False` · `jobsource` orphans: `0`
  - Catalog cache: `gcc=126`, `established_product=206`, `service_hint=336`, `healthcare=49`, `team_domain=27`, `aliases=47`, `profile=164`.

---

## 9. `2026-12-22` — Phase 4: Bengaluru Source Portfolio Expansion & Daily/Weekly Sync Tiering

> **Preservation note:** Sections 1–8 above are preserved **verbatim** (zero lines deleted).

### 9.1 Summary of Phase 4 Changes
1. **Verified Net-New Direct ATS Boards Added (`12` boards, `125 → 137` watchlisted):**
   - `BitGo` (`greenhouse:bitgo`, `daily`) · `50` fetched, **`+1` added** (`Backend Engineer E3 - India`, `88%`); existing `#590` refreshed to `established_product`
   - `Smallest.ai` (`ashby:smallest`, `daily`) · `2` fetched, **`+2` added** (`Backend Engineer - Payments` **`97%`**, `Software Engineer - Systems and Reliablity` **`82%`**)
   - `AlphaSense` (`greenhouse:alphasense`, `daily`) · `163` fetched (`5` BLR, filtered by JD/role rules)
   - `YipitData` (`greenhouse:yipitdata`, `daily`) · `38` fetched, **`+3` added** (`Backend Engineer` `64%`, `Senior Software Engineer` `40%`, `Senior Staff Software Engineer` `32%` — Go Track via `India Remote` / `India - Remote`)
   - `AB InBev` (`smartrecruiters:ABInBev1`, `daily`) · `15` fetched
   - `Redis` (`ashby:redis`, `daily`) · `26` fetched (`2` India-Remote)
   - `Supabase` (`ashby:supabase`, `weekly`) · `84` fetched (`0` India/BLR)
   - `PagerDuty` (`greenhouse:pagerduty`, `weekly`) · `44` fetched (`0` BLR)
   - `Adyen` (`greenhouse:adyen`, `weekly`) · `200` fetched (`0` BLR)
   - `Druva` (`greenhouse:druva`, `weekly`, promoted from Catalog Only) · `18` fetched (`0` BLR)
   - `Cockroach Labs` (`greenhouse:cockroachlabs`, `weekly`) · `7` fetched (`0` BLR)
   - `PostHog` (`ashby:posthog`, `weekly`) · `6` fetched (`0` India/BLR)
   - **Explicitly skipped (failed live `200 OK` / trap guard):** `Even Healthcare` (NO `ashby:even` — `even.biz` trap avoided!), `BrowserStack`, `Chargebee`, `CleverTap`, `Urban Company`, `Plum`, `Orange Health`, `Tata 1Mg`, `Innovaccer`, `HealthPlix`, `Cashfree`, `Amagi`, `Hasura`, `Glomopay`, `Revolut`, and `Intuitive Surgical` (`careers.intuitive.com` returned Cloudflare `HTTP 403` challenge on `/widgets` and `/en/jobs/`).
2. **Catalog, Workday X-Ray & JSearch Expansion (`0` tier conflicts):**
   - `company_catalog_seed.json` + SQLite: `+33` `established_product`, `+11` `gcc`, `+2` `healthcare` (`intuitive surgical`, `carl zeiss`), `+1` alias (`zeiss → carl zeiss`), `+8` `profiles`.
   - `aggregators.py`: added `amadeus` & `zeissgroup` host mappings; added opt-in (`enabled=False`) `serpapi_workday` preset `#19` (`Amadeus` & `Carl Zeiss`).
   - `app_config.py`: added `13` non-ATS high-priority Bengaluru targets (`Cashfree`, `Amagi`, `Hasura`, `Pine Labs`, `Rapido`, `Zerodha`, `SymphonyAI`, `First American India`, `Best Buy`, `Intuitive Surgical`, `BrowserStack`, `Chargebee`, `Urban Company`) to `DEFAULT_JSEARCH_TARGET_COMPANY_QUERIES` (`20 → 33` entries).
3. **`daily` vs. `weekly` Sync Cadence Tiering:**
   - Added `Company.sync_cadence: str = "daily"` (`models.py`, idempotent `ALTER TABLE` in `database.py`, `schemas.py`, `routers/companies.py`).
   - Marked `16` existing US-centric boards (`OpenAI`, `Anthropic`, `Harvey`, `Cognition`, `Toast`, `Karat`, `Poppulo`, `Zapier`, `Kognitos`, `Veeva`, `Avery Dennison`, `Western Digital`, `Duolingo`, `Roku`, `Wrike`, `Take-Two`) + `6` new `0`-BLR boards as `weekly` (**`115` `daily` / `22` `weekly`**).
   - Updated `on_demand_sync.py` & `routers/sourcing.py` (`include_weekly_boards: bool = False`): skips `weekly` boards synced `<7d` ago and reports `Skipped N weekly board(s) (synced <7d ago)` in the phase banner & summary.
   - Updated UI (`types.ts`, `api.ts`, `SyncContext.tsx`, `CompaniesPage.tsx`): clickable `Daily` / `Weekly` toggle pill per row, `All Cadences` filter dropdown, and `Include Weekly Boards` checkbox in On-Demand Sync options.
4. **`ok_zero_blr` Audit & `India Remote` Fix (`scoring.py`, `ats_sync.py`):**
   - Verified `"Bengaluru, IN"` (Navan), `"India, Bengaluru (Hybrid)"` (Five9), `"IN - Bangalore"`, and all `10` boards (`Stripe`, `Databricks`, `MongoDB`, `Snowflake`, `Paytm`, `Freshworks`, `OneTrust`, etc.) pass exact location checks; drops are genuine `not_blr` or `III`/`IV`/`Staff`/`Manager`/`Java`/`YOE` gates.
   - Fixed `REVIEW_LOCATION_RE` to include space-separated `"India Remote"` / `"Remote India"` and wired explicit `PersonalConfig.allow_remote_india=True` in `is_review_location()` / `evaluate_location_match()` (keeping `cfg=None` default behavior strict so existing regression tests pass). Passed `cfg=eff_cfg` inside `ats_sync.py`.

### 9.2 Verified Checks & Before/After Metrics
- **Backup before edits:** `backend/data/backups/job_applier_20261222_174812.db`.
- **Backend pytest (`backend/`):** **`42 passed, 1 warning in 69.01s`** *(includes new `test_phase4_sync_cadence_patch_and_location_rules` and `test_phase4_catalog_integrity_and_weekly_sync_skip`)*.
- **Frontend build (`frontend/`):** `npx tsc --noEmit` + `npm run build` exit `0` (`dist/assets/index-CxxM6d57.js 368.91 kB`, `gzip: 99.58 kB`).
- **Live DB before → after Phase 4:**
  - `watchlisted_companies`: `125 → 137` (`daily: 115`, `weekly: 22`)
  - `active_jobs`: `409 → 415` (`+6` new direct roles) · `direct_source_jobs`: `165 → 171`
  - `applied_or_beyond`: `15 → 15` · `early_or_unverified`: `105 → 104` (`#590` BitGo refreshed) · `service_active`: `0 → 0` · `jobsource` orphans: `0`
  - Catalog cache: `gcc=137`, `established_product=239`, `service_hint=336`, `healthcare=51`, `team_domain=27`, `aliases=48`, `profile=172`.

---

## 10. `2026-12-22` — DB Filtering Audit, Full Pagination, Best Chance Rejection Filter & Dashboard Queue Removal

> **Preservation note:** Sections 1–9 above are preserved **verbatim** (zero lines deleted). Zero DB mutations were made during this audit/code sprint.

### 10.1 Read-Only DB & Filtering Audit (`backend/data/job_applier.db`)
- **Drop breakdown (`RawIngestionEvent`, `8,615` total):** `hard_mismatch_title: 2448`, `not_blr: 2415`, `title_miss: 1252`, `excluded_title: 1040`, `yoe_ceiling: 947`, `competing_lang: 229`, `hard_mismatch_jd: 218`, `blocked_company: 65`, `service_company: 1`. Majority are genuine guards (`III`/`Principal`/`Lead`/`Manager`/`L5`/`L6`/`SDET`/`QA`, non-BLR, non-SWE, `>=7y`, competing Java/C++/.NET stacks, MLOps/CPQ/Pentest/Consultant).
- **Active jobs snapshot (`427` total, post-user sync):** `discovered: 397`, `applied: 15`, `skipped: 13`, `rejected: 2` (`#260 HPE — Cloud Software Engineer`, `81%`, `gcc`; `#710 PayPal — Senior Software Engineer - Python`, `88%`, `gcc`).
- **Enrichment & AI coverage (`427` active):** `jd_raw < 300c: 189` (`no_jd_skip`), `300–999c: 10`, `>= 1000c: 228`, `work_mode=unknown: 213`, `date_posted IS NULL: 210`, `salary_text empty: 413`, `enrichment_json empty: 0` (`100%` enriched with `comp_band_lpa` estimates). AI verdicts: `ai_match: 74`, `ai_mismatch: 144`, `no_jd_skip: 189`, `unverified_ge300: 20`.
- **Flagged edge cases (reported for user approval — NOT silently loosened):**
  - `not_blr`: `Barracuda` (`Bagalur, Karnataka`, North BLR near KIAL); `Plane`/`Starburst` (bare `India`); `Zapier`/`Jobgether`/`Merge Kart` (`India (Remote)`, logged prior to Phase 4 `allow_remote_india` fix — next sync picks them up).
  - `title_miss`: `Oracle` (`Core Infrastructure Engineer 2`, `Senior Core Infrastructure Engineer` — `"infrastructure engineer"` not in `ENG_TITLE_KEYWORDS`, often C++/Go/Java).
  - `early_or_unverified` remaining: `CLANX` (`9`), `Bt Group` (`3`), `Thomson Reuters` (`2`), `Flexiple` (`2`, contractor marketplace), `Versatile Club Employer of Record` (`1`, EOR/staffing), `7-Eleven Global Solution Center – India` (`2`, GCC).
- **Live pagination caps identified:** `amazon_jobs` `hits=2602` (was capped `200`), `phenom_official` Cisco `totalHits=166` (was `100`), `oracle_cloud` `TotalJobsCount=100` capped on JPMC/Honeywell/Nokia/Oracle (was `100`), `smartrecruiters` SAP `totalFound=1657` & Bosch hit `500` (was `500`), `eightfold_pcsx` Microsoft/NVIDIA hit `40` (NVIDIA `count=142`), and `gmail_sync.py` lacked `nextPageToken` pagination.

### 10.2 Code & UI Changes
1. **Multi-page pagination fixes:**
   - `ats_sync.py`: SmartRecruiters raised `range(5) → range(25)` (up to `2,500` postings, `0.15s` delay after page 0, early exit on `offset >= totalFound` or empty batch).
   - `enterprise_sync.py`: `_fetch_amazon(..., max_pages=10)` (up to `1,000`, `hits` + ID dedup + early stop after `2` zero-BLR pages + `0.35s` delay); `_fetch_phenom(..., max_total=500)` (`totalHits` + seq dedup + `max_details=30` + `0.35s` delay); `_fetch_eightfold_pcsx` raised defaults to `num=100, max_pages=10, max_details=16` (keeps `3.0–4.5s` jittered delay, immediate `429` abort → `DomainCooldown`, `total_avail` stop); `_fetch_jibe` (`page=1..4` with early stop); `_fetch_oracle_cloud` (`max_pages=10`, up to `500` reqs, `TotalJobsCount` + dedup + `0.3s` delay).
   - `gmail_sync.py`: added `_list_all_message_refs(svc, q, max_total)` following `nextPageToken` across main label query, secondary Naukri/Indeed/Instahyre query (`100`), and unlabeled Indeed query (`100`).
2. **Exclude `rejected` / closed outcomes from `Best Chance` & quick pills:**
   - `routers/jobs.py`: added optional `exclude_rejected: bool = Query(default=False)` (excludes `rejected`, `withdrawn`, `ghosted` when `status` is unset; default stays `false` so Kanban `REJECTED` column still renders).
   - `frontend/src/pages/JobsPage.tsx`: added `isClosedOutcome(j)` (`skipped`/`rejected`/`withdrawn`/`ghosted`), applied across `recommended`, `top`, `direct_ats`, `stretch`, and `go` pills; in `view === 'table' && sortBy === 'acceptability_desc' && !statusFilter` also hides `rejected`/`withdrawn`/`ghosted` from `all` with inline count hint (`N rejected/closed hidden`).
3. **Removed `9 AM` / `Today's Queue` from Dashboard:**
   - `frontend/src/pages/DashboardPage.tsx`: removed `morningQueue`, `morningQueueIds`, the `Today's Queue · 9:00–10:30 AM IST Window` card, unused imports, and unused `jobs`/`onQuickStatus` props; added **`Apply from Job Pipeline →`** primary button (`onNavigateJobs('recommended')`) in the `Due Follow-ups` card header.
   - `frontend/src/App.tsx`: removed `jobs`/`onQuickStatus` props passed to `<DashboardPage />`, plus cleaned up unused `JobStatus` type import, `allJobs` state, and redundant `api.listJobs({ sort: 'acceptability_desc' })` calls inside `refreshJobsTick` and `refreshAll`.

### 10.3 Verified Tests & Build
- **Backend pytest (`backend/`):** **`44 passed, 1 warning in 51.82s`** *(includes new `test_exclude_rejected_from_best_chance_query` and `test_multi_page_pagination_amazon_phenom_oracle_and_gmail`; pre-existing `StarletteDeprecationWarning` only)*.
- **Frontend typecheck & build (`frontend/`):** `npx tsc --noEmit` + `npm run build` exit `0` (`dist/index.html 0.71 kB`, `dist/assets/index-DovtLcfX.css 25.64 kB`, `dist/assets/index-oBMsll2D.js 366.03 kB`, `gzip: 99.18 kB`, built in `7.18s`).

---

## 11. `2026-12-22` — Phase 5: Net-New Bengaluru Portfolio, Live Board Verification & Pagination/Gmail Cap Audit

> **Preservation note:** Sections 1–10 above are preserved **verbatim** (zero lines deleted).

### 11.1 Pagination & Gmail Cap Answers (Verified in Code)
- **Pagination across all adapters:**
  - Single-shot APIs (no pagination needed): `greenhouse`, `lever`, `ashby`, `rippling_ats`, `workable`, `recruitee`.
  - Paginated APIs with polite safety caps: `smartrecruiters` (`25` pages = `2,500`), `amazon_jobs` (`10` pages = `1,000`, stops early after `2` zero-BLR pages vs. `hits=2,602`), `phenom_official` (`max_total=500`, `max_details=30`), `eightfold_pcsx` (`10` pages × `10` = `100`, `max_details=16`, immediate `429` abort), `jibe_official` (`4` pages × `50` per keyword = `200`/kw), `oracle_cloud` (`10` pages × `50` = `500`), `sitemap_jsonld` (`3` child sitemaps, `16` fresh pages/run).
- **Gmail caps (`gmail_sync.py`):** Main label query is capped by `PersonalConfig.gmail_max_messages` (default **`100`**, hard clamp **`1–250`**); secondary `naukri/indeed/instahyre` query is capped at **`100`**; unlabeled Indeed query is capped at **`100`** (worst-case `300` refs at default / `450` at max `250`, and `gmail_processed_ids` skips already-processed messages before calling `messages().get()`).

### 11.2 Live Verification & Phase 5 Changes
- **Backup before edits:** `backend/data/backups/job_applier_20261222_235251.db`.
- **Verified `daily` boards added & live-synced (`8` `Company` boards + `1` `enterprise_sync.py` portal = `9` sources):**
  - `Nexla` (`greenhouse:nexla`, `daily`) · `7` fetched, `+1` (`#884 Full-Stack Marketer` caught & deactivated; `API(Python)` genuinely requires `7+ yrs`).
  - `Get Well Network` (`greenhouse:getwellnetwork`, `daily`, `healthcare=true`) · `1` fetched (`Principal Software Engineer` filtered).
  - `Ambient.ai` (`ashby:ambient.ai`, `daily`) · `22` fetched, **`+1`** (`#885 Senior Software Engineer, Backend` `69%`).
  - `Super.com` (`greenhouse:superapp`, `daily`, alias `superapp → super.com`) · `7` fetched, **`+2`** (`#886 Backend Core Services (Mid Level)` **`90%`**, `#887 Full-Stack (Early Careers)` `58%`) + `1` merged.
  - `Konovo` (`greenhouse:konovo`, `daily`, upgraded from email-only) · `27` fetched, `1` merged; **`#801 Software Engineer`** reclassified `early_or_unverified (70%) → established_product (83%)` *(note: `Senior Software Engineer` JD reads `6–10+ years`, where `extract_min_yoe` returned `10` — flagged to user)*.
  - `CertifyOS` (`ashby:certifyos`, `daily`, `healthcare=true`) · `19` fetched, **`+1`** (`#888 Senior Software Engineer - Apps Team` `50%`).
  - `Arista Networks` (`smartrecruiters:AristaNetworks`, `daily`, `gcc`) · `219` fetched across pages, **`+3`** (`#891 Routing Protocols` `65%`, `#890 SONiC` `53%`, `#889 Platform/EOS/Networking` `43%`).
  - `LaunchDarkly` (`greenhouse:launchdarkly`, `daily`) · `29` fetched (`4` India non-eng).
  - `Eightfold.ai` (`eightfold_pcsx`, `https://app.eightfold.ai`, `domain=eightfold.ai`) · `8` fetched (`Senior Engineer`/`Staff`/`Secuirty` filtered). Updated `CompaniesPage.tsx` (`33 → 34 GCC portals`).
- **Verified `weekly` boards added (`14` HTTP 200 boards, `board_health="ok_zero_blr"`, `last_sync_at=now`):** `Fastly`, `Kore.ai`, `Vanta`, `Drata`, `Checkr`, `Amplitude`, `Airbyte`, `Intercom` (`org='Fin'`), `Airtable`, `Asana`, `Brex`, `Ramp`, `Carta`, `PlanetScale`.
- **Checks correcting pasted report / collision traps:**
  - `Poppulo` (`greenhouse:poppulo`): ALL `8` live postings are Denver / Cork, Ireland (`0` BLR) — kept on `weekly` (no filter bug).
  - `SHIELD` (`greenhouse:shield` → `org='S.H.I.E.L.D.'`) and `Ethos` (`greenhouse:ethos` → Navy Mission Success Manager): collision traps avoided — added to catalog only.
- **Catalog expansion (`company_catalog_seed.json` + SQLite, `0` tier conflicts):** `+16` `gcc`, `+49` `established_product`, `+4` `healthcare`, `+33` `profile`, `+9` `alias`. Cache: `gcc=153`, `established_product=289`, `service_hint=337`, `healthcare=55`, `team_domain=27`, `aliases=57`, `profile=205`.
- **Filter fix (`scoring.py`):** Added `\b(marketer|marketing|growth hacker|account executive|customer success|recruiter|recruiting)\b` to `TRACK_MISMATCH_PATTERNS`; deactivated `#884 Nexla — Full-Stack Marketer`.

### 11.3 Verified Metrics, Tests & Build
- `watchlisted_companies`: **`137 → 159`** (`daily: 123`, `weekly: 36`) · `enterprise_portals`: **`33 → 34`**.
- `active_jobs`: **`420 → 427`** (`+8` synced, `-1` `#884 Full-Stack Marketer` deactivated; **`+7` net real engineering jobs** + `#801 Konovo` upgraded to `83%`).
- **Backend pytest (`backend/`):** **`44 passed, 1 warning in 42.33s`** *(extended `test_phase4_catalog_integrity_and_weekly_sync_skip` with Phase 5 catalog, `Eightfold.ai`, and `Full-Stack Marketer` assertions)*.
- **Frontend build (`frontend/`):** `tsc && vite build` exit `0` (`dist/assets/index-BAbOSp9M.js 366.03 kB`, `gzip: 99.18 kB`, built in `2.89s`).

---

## 12. `2026-12-23` — General Per-Page Telemetry, Exact Amazon BLR Filter & Early-Stop Removal

> **Preservation note:** Sections 1–11 above are preserved **verbatim** (zero lines deleted).

### 12.1 Problem Found & Root Cause
- Live probing `amazon.jobs` (`offset=0..2500`) proved `loc_query=Bengaluru, India` did **NOT** filter strictly — it returned **`2,605` global software-development jobs** with `3–12` Bengaluru hits scattered on every page all the way to offset `2,500`. Stopping at `max_pages=10` + `consecutive_no_blr >= 2` dropped **81 real Bengaluru Amazon roles** (and risked early-stopping on any dip).
- Multi-page adapters previously aggregated all pages into a single `SyncRun` row with no per-page logs or explicit `truncated` / `total_available` signal (e.g., `Qualcomm: 100/334`, `NVIDIA: 100/142`).

### 12.2 General Changes Across ALL Paginated Adapters
1. **Schema & general helper (`models.py`, `database.py`, `schemas.py`, `services/ingestion.py`):**
   - Added `SyncRun.page_logs_json: str = "{}"` (idempotent SQLite `ALTER TABLE` in `_SYNCRUN_V5_COLUMNS`) + `SyncRunRead.page_logs_json` + frontend `SyncRunItem.page_logs_json`.
   - Added `record_page(...)`, `finish_pagination(...)`, and `page_logs_json()` on `RejectionCollector` (standalone `logger.info("[page] ...")` per page + separate per-page entries inside `pages[]` + `stop_reason` + `truncated: bool` without bloating `syncrun` with 25× rows per board).
2. **Adapter updates (`ats_sync.py`, `enterprise_sync.py`, `gmail_sync.py`):**
   - `amazon_jobs`: switched to exact `normalized_country_code[]=IND&normalized_city_name[]=Bengaluru&category[]=software-development`, **removed `consecutive_no_blr >= 2` early stop**, raised `max_pages=25`, logs every page separately.
   - `smartrecruiters`: logs every page (`matched`, `totalFound`) + `finish_pagination(...)`.
   - `phenom_official`: raised `max_total=500 → 1000`, logs every page separately + `finish_pagination(...)`.
   - `eightfold_pcsx`: logs every page separately + records `rate_limited_429` before aborting or `cap_reached` with `truncated=true` + `total_available` (e.g., `Qualcomm 100/334`).
   - `jibe_official`: raised `max_pages=4 → 10`, reads `totalCount`, logs every page per keyword (`software`/`backend`).
   - `oracle_cloud`: logs every page with `TotalJobsCount` and `matched`.
   - `gmail_sync`: `_list_all_message_refs` + `backfill_indeed_emails` log every `nextPageToken` page separately with `note="cap_reached"` when capped (`100` default / `250` max + `100` Naukri/Indeed/Instahyre + `100` unlabeled Indeed).
   - Passed `page_logs_json=collector.page_logs_json()` on success and error paths in `ats_sync.py`, `enterprise_sync.py`, and `gmail_sync.py`.
   - **Follow-up zero-early-stop hardening (all 6 paginated adapters):** Removed `if new_on_page == 0: break` from `jibe_official` (overlapping `"software"`/`"backend"` pages) and `oracle_cloud` (shifted/duplicate pages), and switched `smartrecruiters`, `amazon_jobs`, `phenom_official`, `eightfold_pcsx`, `jibe_official`, and `oracle_cloud` to check server-reported `total_*` *before* falling back to `len(batch) < page_size` (stops only on empty page, total exhausted, `429`, or safety cap). Confirmed remaining `break` lines in `jsonld_crawler.py` and `aggregators.py` are strictly `429/403` circuit-breakers.
3. **UI (`frontend/src/pages/CompaniesPage.tsx`):**
   - Added collapsible `<details>` per-page viewer in `Sync Health & Cooldowns` showing **`N page(s)`** (or amber **`Truncated (R/T)`** when `truncated === true`), expanding to show every individual page line and `stop_reason`.

### 12.3 Live Amazon Verification, Tests & Build
- **Backup before live sync:** `backend/data/backups/job_applier_20261223_000508.db`.
- **Live Amazon sync result:** `fetched=218` (`3` pages: `p1 99/218`, `p2 99/218`, `p3 16/218`, `stop_reason="exhausted"`, `truncated=false`), **`+81` added**, **`45` merged**, `87` filtered, `0` expired!
- **`active_jobs`:** **`427 → 508`** (`amazon_jobs` active: `84`; flagged `#922 Software Dev Engineer I, L4` as a minor `dev engineer` L4 regex gap for optional follow-up).
- **Backend pytest (`backend/`):** **`44 passed, 1 warning in 38.29s`** *(extended `test_multi_page_pagination_amazon_phenom_oracle_and_gmail` verifying no 2-zero-BLR early stop, exact Amazon params, Eightfold `truncated=True`, and Gmail `cap_reached` per-page logs)*.
- **Frontend build (`frontend/`):** `tsc && vite build` exit `0` (`dist/assets/index-BCS92dmz.js 367.12 kB`, `gzip: 99.56 kB`, built in `3.10s`).

---

## 13. `2026-12-23` — Quota Card UI, SerpApi Reset Date, Pagination Batch A & Lean List Payload

> **Preservation note:** Sections 1–12 above are preserved **verbatim** (zero lines deleted).

### 13.1 Sidebar Quotas & SerpApi Renewal Countdown
- **Frontend (`App.tsx`, `index.css`):** Replaced mismatched text lines with one compact `API Quotas` card (`used/quota` format for both `SerpApi` and `JSearch`, 3px progress bars, `resets Nd` sub-line, manual `RefreshCw` 0-credit icon, plus throttled `30s` refresh inside `refreshJobsTick`).
- **Backend (`services/aggregators.py`):** Cached `plan_renewal_date` from SerpApi's free `/account.json` (`0` credits) and returned `remaining`, `reset_at`, and `days_until_reset` on `serpapi_gjobs` and `serpapi_workday` (direct code verified: `148/250 | rem=102 | reset_at=2027-01-14 | days=23`).

### 13.2 Batch A Pagination, Company De-Clustering & Lean List Payload
- **Backend (`schemas.py`, `routers/jobs.py`, `routers/sourcing.py`):**
  - Added `jd_len: Optional[int] = None` to `JobRead` and `include_jd: bool = Query(default=True)` to `GET /api/jobs` (backwards-compatible default; `GET /api/jobs/{id}` always returns full `jd_raw`).
  - Added `offset: int = Query(default=0, ge=0)` to `GET /api/sourcing/sync-runs`.
- **Frontend (`types.ts`, `api.ts`, `App.tsx`, `JobsPage.tsx`, `JobsTable.tsx`, `KanbanBoard.tsx`, `CompaniesPage.tsx`, `ConfigurationPage.tsx`):**
  - `App.tsx` sends `include_jd: false` on list fetches.
  - `JobsPage` + `JobsTable`: single-pass `useMemo` pill counts, `O(1)` `Set` selection, **`Max 3/co` toggle** (default ON, inline `+N more role(s) — Show all` expander stops 82-row Amazon flood), and **`50`/page Table pagination** (`25/50/100`). `JobsTable` uses `jd_len` fallback so `Short JD` / `No JD · Skip AI` stay exact.
  - `KanbanBoard`: single-pass `jobsByStatus` grouping + **`40`/column initial cap** with `Show 40 more (X remaining)`.
  - `CompaniesPage`: **`50`/page `Target Companies`** pagination (`Show All` toggle) + **`Load 40 more`** button on `Sync Health & Cooldowns`.
  - `ConfigurationPage`: **`60`-chip slicing** (`Show 60 more` / `Show all`) on both `Your DB Blocklist` and `Built-in Service / Big 4 / Staffing Rules`.

### 13.3 Verified Checks & Operational Note
- **Backend pytest (`backend/`):** **`45 passed, 1 warning in 28.22s`** *(added `test_lean_jobs_list_and_sync_runs_offset` in `tests/test_api.py`)*.
- **Frontend build (`frontend/`):** `tsc && vite build` exit `0` (`dist/assets/index-C0xWQ2-o.css 26.64 kB`, `dist/assets/index-99-N_fJe.js 376.03 kB`, `gzip: 101.92 kB`, built in `3.35s`).
- **Stale port `8000` listeners still running:** Live probes still hit the pre-restart `uvicorn` workers (`3,236.8 KB` on `?include_jd=false`, `jd_len: False`, `page_logs_json: False`, `serpapi days: None`) — restart port `8000` to activate ALL recent backend improvements (`page_logs_json`, `exclude_rejected`, SerpApi `days_until_reset`, `include_jd=false`, and `sync-runs offset`).

---

## 14. `2026-12-23` — Full Multi-Agent Fix Sprint (Sprint 1 + Sprint 2 + Sprint 3: `U-02`–`U-20`)

> **Preservation note:** Sections 1–13 above are preserved **verbatim** (zero lines deleted).

### 14.1 Pre-Flight & Parallel Execution
- **DB backup before sprint:** `backend/data/backups/job_applier_20261223_100041.db` (`8,916,992` bytes).
- Executed **4 parallel workers** with strictly non-overlapping file ownership (`scoring/seed/sync` · `routers/gemini_sourcing` · `pipeline/drawer/modals/chrome` · `companies/config/vault/contacts/dashboard`), then integrated and added regression tests.

### 14.2 Fixes Shipped (`U-02` – `U-20`)
1. **Backend Scoring & Sync (`Worker 1` — `scoring.py`, `company_catalog_seed.json`, `enterprise_sync.py`, `gmail_sync.py`, `ats_sync.py`):**
   - `U-02`: `extract_min_yoe` captures lower bound on `lo-hi+` ranges (ASCII `-`, `–`, `to`) + added `"distributed"` context term (`#399 Cisco`: `yoe 8 → 6`, `#222 Cisco`: `yoe 5 → 3`).
   - `U-03` & `U-18`: Blocked `Software Dev Engineer I` / `\bl4\b` / `university talent acquisition` / `graduates only` (`#922`, `#907`) and `backend lead` / `software engineer lead` / `lead developer` (`#635`, `#688`, `#716`); deduped 3 `service_hint` pairs (`citiustech`, `einfochips`, `globallogic` removed in seed & SQLite; spaced/hyphenated canonical keys retained).
   - `U-08`: Hard cap `<=25` for `company_type == "service"` and `<=32` for `mismatch_hit` enforced **after** AI verdict blending (`#568`: `70 → 32`, `#716`: `87 → 32`).
   - `U-12`: Snippet-only `<300c` `acceptance_score` capped at `<=55`; exported `flag_ai_yoe_hallucination()` (deduped against `gemini_sourcing.py`'s `[Note: candidate has ` marker so no double note occurs).
   - `U-15` & `U-20`: Passed `page_logs_json` on `gmail_sync.py` & `ats_sync.py` error/cooldown paths (100% coverage); threaded explicit `cfg=pcfg` across `gmail_sync.py` and `enterprise_sync.py` (via `_portal_entry` preserving 1-arg `fetcher` signatures).
2. **Backend API & Gemini (`Worker 2` — `routers/jobs.py`, `routers/analytics.py`, `routers/sourcing.py`, `services/gemini_sourcing.py`):**
   - `U-07`: Defaulted `Job.is_active == True` across `GET /api/jobs` (`include_inactive=false`), `GET /api/jobs/meta`, `GET /api/analytics` (added `inactive_jobs`), and `GET /api/sourcing/status` `company_type_counts`.
   - `U-09` & `U-19`: Filtered expired `DomainCooldown` rows (`cooldown_until > utcnow()`); exposed `"enterprise_portal_count": 34` on `/api/sourcing/status`.
   - `U-12`: Extracted `_apply_feedback_adjustment()` used in list, detail GET, PATCH, and enrich — fixing **Table vs Drawer `Chance %` drift** (verified live: **Scopely `#804` `97 == 97`**). Passed real `candidate_yoe` in Gemini prompt + `_annotate_yoe_overclaim()`; bumped `best_resume_story` slice `[:120] → [:240]` for future runs.
   - `U-15`: Hardened CSV `_safe_csv_cell` with `text.lstrip(" \t\r\n")`.
   - **Inline `No JD`:** Added `POST /api/jobs/{job_id}/enrich` (`try_enrich_single_job`, safe `200 enriched=False` on restricted boards, `404` missing) + verified `PATCH /api/jobs/{id}` re-scores `jd_raw` locally.
   - `U-08`: `apply_gemini_company_category` immediately refreshes `company_type="service"` and rescores (preserving `applied`/`interview`/`offer`/`Application`).
3. **Frontend Pipeline, Drawer, Modals & Chrome (`Worker 3`):**
   - Created `utils/jobFilters.ts`; fixed `U-05` (`allowClosed` bypass on explicit closed `statusFilter` + exact `hiddenClosedCount` delta); fixed `U-04` dark-mode hex colors; fixed `U-11` `1280×720` layout (sidebar stays visible, 2-row toolbar, `CHANCE`/`QUICK` unclipped); fixed `U-14` `Application Snapshot` overlap; added inline `Fetch Full JD` / `Paste JD` + `Re-verify` + footer `Delete`; fixed `U-16` (`SyncContext` `useMemo`, `cancelSync` seq bump, `getGeminiStatus` deps, `gTask.summary` counts); added `U-17` focus traps; fixed `U-19` (`Fresh · Top`, humanized enums, `aria-live` toast, keyboard Kanban cards, dead `api.ts` cleanup, `React.memo` rows, snappy `J`/`K`).
4. **Frontend Companies, Config, Vault, Contacts & Dashboard (`Worker 4`):**
   - Fixed `U-04` undefined CSS vars (`--warn`/`--muted`/`--accent`/`--accent-soft` + `#065f46`), `U-06` raw-draft list inputs & `0`-valid numbers in `ConfigurationPage`, `U-11` `Sync Health` `LATENCY` unclipped + hardened `page_logs_json` `<details>` + removed stray `Load 40 more` under `search` tab, `U-13` collapsed `On-Demand Sync` banner + dynamic `enterprise_portal_count`, `U-16` `try/catch` + `VaultPage` `isDirty` guard, `U-19` compact `Gmail` heading, clean labels (`Built-in Catalog rules`, `Personal Settings`), `VaultPage` YOE/Notice move + `Blocked Companies` summary/link (fixed `nowrap` overflow!), and crisp `DashboardPage` `Applied` subtitle + 1-line `Outcomes` summary.

### 14.3 Verified Results
- **Backend pytest (`backend/`):** **`47 passed, 1 warning in 32.48s`** *(added `test_sprint123_api_active_defaults_cooldowns_parity_enrich_and_csv` + `test_sprint123_yoe_entry_lead_service_cap_snippet_and_hallucination`)*.
- **Frontend build (`frontend/`):** `tsc && vite build` exit `0` (`dist/assets/index-DnRcrgQF.js 387.48 kB`, `gzip: 105.02 kB`, built in `8.31s`).
- **Safe DB reclassify/rescore:** `229` active non-tracked jobs updated, **`16` tracked/applied untouched** (`service` count now `0`).
- **Live endpoints verified (`127.0.0.1:8000` & `5173`):** `Health 200`, `Frontend 200`, `total_jobs=528`, `inactive_jobs=0`, `enterprise_portal_count=34`, `active_cooldowns=2`, `SyncRuns all_have_page_logs=True`, **`Scopely #804` `list_acc=97 == detail_acc=97`**.
- **Live Browser Verification (`127.0.0.1:5173`, Dark/Light, `1440×900` & `1280×720`):** Dashboard, `Job Pipeline` (`Max 3/co`, `50`/page, `1280×720` 2-row toolbar unclipped, `Status=rejected` on `Recommended`, `Fresh · Top`, `Scopely 97==97`), Drawer (`Application Snapshot` no overlap, `Fetch Full JD`/`Paste JD`, `Re-verify`, footer `Delete`, humanized enums), `Companies & ATS` (compact card, `Daily` contrast, `34 GCC portals`, `50`/page, `LATENCY` unclipped, `amazon_jobs` `3 page(s)` expandable), `Config` (`Gmail` heading compact, `60`-chip slicing, clean labels) all **PASS**! Fixed the 2 minor defects spotted (`VaultPage` link `nowrap` overflow + `gemini_sourcing.py` `best_resume_story[:120] → [:240]`; Scopely's existing stored text was saved earlier at 120 chars).

### 14.4 Deferred / Optional Items
- Parked per user request: Playwright auto-apply, Gmail reply tracking, Chrome Extension testing, `Batch B` server-side `/api/jobs/page` (wait until `~1,500+` jobs).
- Optional review: `Flexiple` (×2) & `Versatile Club EOR` (blocklist review), `Contacts` referral picker inside `Application Snapshot`, private-repo `.gitignore` check for `job_applier.db`.

---

## 15. `2026-12-23` — Clean-Slate Redesign (R1 + R2 + R3)

> **Preservation note:** Sections 1–14 above are preserved **verbatim** (zero lines deleted).

### 15.1 Pre-Flight & Zero-Backend-Rewrite Scope
- **DB backup before redesign:** `backend/data/backups/job_applier_20261223_103958.db`.
- **Zero backend code changes** — reused existing `PUT /api/jobs/{job_id}/application` (`api.saveApplication`), `GET /api/jobs/{id}`, `POST /api/jobs/{id}/enrich`, `PATCH /api/jobs/{id}`, `GET /api/jobs?include_jd=false`, `GET /api/contacts`, `GET /api/analytics`, `GET /api/sourcing/status`, and `GET /api/sourcing/sync-runs`.
- Built via **4 parallel frontend workers** with strictly disjoint file ownership (`Worker A`: design system CSS + Command Palette + 1-tap Applied sheet; `Worker B`: `Focus` + `Insights`; `Worker C`: Split-Pane `Pipeline` + `PipelineReadingPane` + `KanbanBoard` active-only mode; `Worker D`: `Applications` + `Settings` left-rail + minimal embed props on existing pages), integrated in `App.tsx`.

### 15.2 Changes Shipped
1. **Navigation & Command Palette (`App.tsx`, `CommandPalette.tsx`, `styles/redesign.css`, `main.tsx`):**
   - Collapsed 6 equal sidebar tabs into **`Focus · Pipeline · Applications (count) · Settings · Insights`** with `dueFollowUps` badge on `Focus` and active count badge on `Applications`.
   - Legacy hash aliases (`#/dashboard → #/focus`, `#/jobs → #/pipeline`, `#/companies → #/settings/watchlist`, `#/vault → #/settings/profile`, `#/contacts → #/applications/contacts`, `#/config/* → #/settings/*`) preserve old bookmarks cleanly.
   - Added **`⌘K` / `Ctrl+K` Command Palette** (jump to views/Settings sections, search jobs/companies, Add Job, Import Alert, toggle Dark/Light, refresh data; full Arrow/Enter/Escape keyboard nav).
   - Added **R3 tonal elevation & calm visual tokens** in `frontend/src/styles/redesign.css` (Light & Dark, neutral-slate chart bars reserving `--primary` for CTAs & active nav, tabular numerals, viewport-constrained `.content.split-mode` and `.content.apps-board-mode`).
   - Kept `allJobs` unfiltered in `App.tsx` (reused for `Pipeline` whenever no API search/status/source filters are active — zero extra request on default load) so `Focus`, `Applications`, and `CommandPalette` always see all jobs even when `Pipeline` is filtered.
2. **Action-First `Focus` Home & Moved `Insights` (`FocusPage.tsx`, `InsightsPage.tsx`):**
   - `FocusPage`: 3 compact inline counters (`Active`, `Follow-ups Due`, `Strong Unreviewed`), `Due Follow-ups` (`Followed Up` +5d / `Heard Back` / `Rejected` or quiet `"No follow-ups due today."`), `Worth Reviewing Now` (top 8 diverse full-JD `>=300c` non-mismatch roles, max 2/company, `Review →` opens straight into `Pipeline` split pane, `Applied`, `Skip`), quiet bottom sync summary line (`159 watched companies · 34 enterprise portals · 16 active tracked`), and cold-load skeleton (`initialLoading`) preventing empty-state flash.
   - `InsightsPage`: houses all 6 KPI cards (balanced `6 → 3 → 2` grid), neutral-slate horizontal bars (`Pipeline Breakdown`, `By ATS Platform`, `By Discovery Source`, `By Work Mode`), `Data Health & Freshness`, and `Outcome Insights` (`Resume A/B`, `Apply Window IST`, `Referral Lift`).
3. **Master-Detail Split-Pane `Pipeline` Cockpit (`JobsPage.tsx`, `PipelineReadingPane.tsx`, `JobsTable.tsx`, `KanbanBoard.tsx`):**
   - Default view bumped to `job_applier_jobs_view_v2 = 'split'` (with optional `Table` toggle preserving bulk checkboxes).
   - Left queue shows max 3 signals/row (Score, Title+Company, 1 highest-signal pill), `Max 3/co`, `50`/page, quick filter pills, `Hide AI Mismatch`, multi-select `Sources`, collapsible `Filters`, `Verify All` + Gemini progress bar, `CSV`, and **`J`/`K`/`S`/`X`/`A`/`R`** keyboard triage.
   - Right reading pane (`PipelineReadingPane`): sticky 1-row action strip (`Apply ↗`, `Applied`, `Shortlist`, `Skip`, `Referral ↗`, `Drawer`), `Chance %` + `Match %`, matched/missing skill chips, AI verdict + `Re-verify`, inline `Fetch Full JD` / `Paste JD` for `<300c` stubs, `Referrers at <Company>` with inline `+ Quick Add Referrer`, and safe HTML-entity-decoded JD reader highlighting matched skills via React `<mark className="rd-jd-mark">` (zero `dangerouslySetInnerHTML`).
4. **1-Tap `Applied` Micro-Sheet (`AppliedCaptureModal.tsx`):**
   - Triggered globally whenever moving any job to `applied` from `Focus`, `Pipeline` (`Split`/`Table`), or `Applications` (`List`/`Board`).
   - Pre-fills default Resume, auto-detected Channel pill (`Direct ATS`, `Referral`, `LinkedIn`, `Naukri`, `Indeed`, `Instahyre`, `Other`), current IST hour, and `+5d` follow-up date (`Save & Mark Applied` calls `PUT /api/jobs/{id}/application` with `mark_applied: true`; `Just mark Applied` skips details without blocking; `Cancel`/`Esc` leaves data untouched).
5. **`Applications` & Unified `Settings` Shell (`ApplicationsPage.tsx`, `SettingsPage.tsx`, minimal optional props on `CompaniesPage.tsx`, `VaultPage.tsx`, `ConfigurationPage.tsx`, `ContactsPage.tsx`):**
   - `ApplicationsPage`: active-only stages (`shortlisted` → `offer`, zero `discovered` graveyard!) with **`List | Board | Contacts`** tabs, collapsible `Closed / Rejected (N)` with restore dropdown, embedded `Referrers (N)` popover + quick-add, and active-only `KanbanBoard` (`statuses` + `compact` props).
   - `SettingsPage`: calm left-rail hub (`Sources & Sync`, `Watchlist & ATS`, `Profile & Resumes`, `Targeting & Scoring`, `Blocklist`, `Regex Rules (Adv)`, `Quotas & Gmail`) wrapping existing battle-tested pages cleanly with zero duplicate horizontal tab bars and zero lost features.

### 15.3 QA Defects Caught & Fixed
1. **P1 Cold-load onboarding flash on `#/focus`:** Added `initialLoading` in `App.tsx` + loading state in `FocusPage.tsx` (`"Loading your workspace…"` — zero `"Load Demo Data"` flash).
2. **P1 `Pipeline` opening in `Table` from stale `localStorage`:** Bumped storage key to `job_applier_jobs_view_v2` defaulting to `'split'`.
3. **P2 Native `<button>` look on `Focus` counters:** Reset border/background/font/appearance on `.rd-focus-metric` with theme surface hover & focus ring.
4. **P2 Missing gap on `Focus` section header:** Added `display: flex; align-items: baseline; justify-content: space-between; gap: 12px;` to `.rd-section-title`.
5. **P2 `Full Drawer` wrapping on `Pipeline` action bar:** Compacted labels (`Applied`, `Referral`, `Drawer`) + single-row scroll-safe `.rd-reader-actions` (`flex-wrap: nowrap`).
6. **P3 `Insights` 5+1 KPI orphan wrap:** Changed `.rd-insights-kpis` to `repeat(6, minmax(0, 1fr))` (`3` cols `<=1180px`, `2` cols `<=640px`).
7. **P3 Search placeholder clip at `1280×720`:** Shortened placeholder to `"Search title, company…"` with `minWidth: 195`.

### 15.4 Verified Results
- **Backend pytest (`backend/`):** **`47 passed, 1 warning in 45.73s`** *(zero backend regressions)*.
- **Frontend build (`frontend/`):** `tsc && vite build` exit `0` (`dist/assets/index-CRv6dtsD.css 52.01 kB | gzip: 9.23 kB`, `dist/assets/index-BUgstbbg.js 468.55 kB | gzip: 125.83 kB`, built in `3.00s`).
- **Live Browser QA (`http://127.0.0.1:5173`, Dark & Light, `1440×900` & `1280×720`, read-only):** Initial audit + **7/7 fix re-verification PASS** across `Focus`, `Pipeline` (`Split`/`Table`, `J`/`K`), `Applied` micro-sheet (canceled cleanly), `Applications` (`List`/`Board`/`Contacts` — zero `DISCOVERED` column), `Settings` (all 7 left-rail items, zero duplicate tab bars), `Insights` (6×1 balanced KPIs, neutral-slate bars), `Ctrl+K` Command Palette, and legacy hash redirects (`#/jobs`, `#/companies`, `#/config/blocklist`). Zero mutations made; restored to Dark / `1440×900` / `#/focus`.
- **Running services:** Existing listeners remain live on `http://127.0.0.1:8000` (backend API v0.3.0, PID `9500`) and `http://127.0.0.1:5173` (Vite dev server, PID `13996`).

---

## 16. `2026-12-23` — Bengaluru 329-Company Corridor Import (`blr_corridor_audit_v6`)

> **Preservation note:** Sections 1–15 above are preserved **verbatim** (zero lines deleted).

### 16.1 Pre-Flight & Artifacts
- **Source CSV:** `exports/blr_companies_329_final.csv` (`329` rows across 6 corridors: `27` `TRACK_DIRECT_ATS`, `4` `TRACK_ENTERPRISE_PORTAL`, `120` `TRACK_XRAY_OR_JSEARCH`, `70` `TRACK_CATALOG_LOW_PRIORITY`, `108` `BLOCK_SERVICE`).
- **DB backup before import:** `backend/data/backups/job_applier_20261223_141100.db`.
- **Reusable importer:** `backend/scripts/import_blr_corridor_csv.py` (`--dry-run` default, `--verify-live`, `--apply`, `--no-reclassify`; hardcoded trap guard blocking `ashby:scaler`, `ashby:velocity`, `ashby:even`, `ashby:emagine`; strict tier-conflict & protected-status guards).

### 16.2 Live Verification Highlights & Code Wiring
- **Direct ATS (`27` probed):** `25` returned `HTTP 200` and passed org collision guard (`24` newly watchlisted + `CertifyOS` already watchlisted). Safely skipped: `Altair Engineering` (`smartrecruiters:AltairEngineeringInc`, `0/0` empty) and `McKesson India` (`smartrecruiters:mckesson4`, `0/40` IN/BLR/tech — kept catalog + Workday X-Ray fallback).
- **Eightfold PCSX (`enterprise_sync.py`, `on_demand_sync.py`):**
  - Added `3` live-verified portals (`34 → 37`): `Dolby Laboratories` (`dolby.eightfold.ai`, `5/5` BLR, daily), `Kraft Heinz` (`jobs.kraftheinz.com`, `8/8` BLR, daily), and `Vodafone Intelligent Solutions (VOIS)` (`vodafone.eightfold.ai`, `9/34` BLR, `sync_cadence="weekly"` — added `sync_cadence` skip support in `on_demand_sync.py`).
  - Safely skipped `Teva Pharmaceuticals` (`tevapharm.eightfold.ai` returned `403` for `tevapharm.com` and `404` for `teva.com`; kept in catalog + `healthcare` badge).
- **Workday X-Ray (`aggregators.py`, `SavedQuery`):** Added `33` new host tokens to `host_to_company` and registered `7` **disabled** (`enabled=False`) `serpapi_workday` batches (`amadeus` and `salesforce` already covered; Alteryx placeholder skipped). Existing `5` enabled X-Ray queries untouched.
- **Additive JSearch (`app_config.py`):** Added `28` net-new priority target queries (`33 → 61`, deduplicated against the `5` already present: `Hasura`, `Cashfree`, `Pine Labs`, `Rapido`, `Zerodha`).
- **Aliases & Guards:** Added `Hotstar → jiostar`, `Traceable AI → harness`, `AppsForBharat → firstprinciple appsforbharat` in both SQLite and seed JSON; verified `Ansys` is `established_product` (not blocked by `Volansys`) and `emagine` is blocked as `service_hint`.

### 16.3 Before vs. After & Verification
- **Idempotency proof:** Run 1 (`--apply --verify-live`) inserted `572`, updated `1`, `seed_added: 541`, `conflicts: 0`, `rescored_jobs: 534` (`18` applied untouched), `tier_upgraded: 2`, `deactivated_service: 0`. Run 2 returned **`inserted: 0, updated: 0, conflicts: 0, seed_added: 0, watchlisted_added: 0, xray_batches_added: 0, tier_upgraded: 0`**.
- **Catalog / DB deltas:** `gcc` `153 → 218`, `established_product` `290 → 420`, `service_hint` `334 → 442`, `healthcare` `55 → 77`, `profile` `205 → 418`, `aliases` `57 → 60`, `profile_blocked` `313 → 421`, watchlisted `Company` `159 (123d/36w) → 183 (145d/38w)`, `enterprise_portals` `34 → 37`, `early_or_unverified` active jobs `119 → 117`, `service` leaks `0`, tier conflicts `0`.
- **Backend pytest (`backend/`):** **`51 passed, 1 warning in 94.11s`** *(added `test_blr_corridor_csv_importer_idempotency_and_conflicts`, `test_ansys_not_blocked_by_volansys_and_emagine_blocked`, `test_corridor_aliases_resolution`, `test_company_catalog_seed_integrity` in `tests/test_sourcing_v2.py`)*.
- **Note:** Restart `uvicorn` (PID `9500` on port `8000`) when ready so the running API process picks up the 3 new Eightfold portals, weekly portal cadence check, and expanded `DEFAULT_JSEARCH_TARGET_COMPANY_QUERIES`.

---

## 17. `2026-12-27` — Chrome Extension Removed (`extension/`)

> **Preservation note:** Sections 1–16 above are preserved **verbatim** (zero lines deleted).

- **Deleted `extension/` (`6` files):** `manifest.json`, `content.js`, `popup.html`, `popup.css`, `popup.js`, `README.md`.
- **Rationale:** Read-only DB check showed `0` `clipper` jobs, `0` `clipper` `jobsource` rows, and `0` `clipper` timeline events. Application autofill is delegated to Simplify instead of maintaining brittle per-ATS DOM selectors locally.
- **Docs & copy updated:**
  - `README.md`: removed Chrome Extension mention.
  - `frontend/src/pages/VaultPage.tsx`: removed `"used by Extension Autofill"` / `"for extension autofill"` copy from `Identity & Links` and `Match Keywords`.
  - `backend/app/main.py`: removed `Extension Autofill` from FastAPI app description.
  - `backend/app/services/ats_sync.py`: removed `Chrome Extension clipper` from the non-public ATS guidance string.
- **Intentionally kept for compatibility / tests (optional future cleanup):** `CHROME_EXTENSION_ORIGIN_REGEX` in `backend/app/config.py` (tested by `test_sprint_a_safety_and_data_integrity`), `GET /api/autofill-payload` (tested by `test_api.py`), `POST /api/jobs/enrich-by-url` (tested by `test_sourcing_v2.py`), and the `"clipper"` source label in `models.py` / `ingestion.py` / `routers/jobs.py`.
