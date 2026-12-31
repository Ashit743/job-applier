> [!NOTE] Historical snapshot archived on 2026-12-31.
> Superseded by `README.md`, `docs/ARCHITECTURE_V2.md`, and `.cursor/rules/repo-memory.mdc`.
> Read-only historical context — do not update this file.

# RoleSignal — Data Engineering Plan (Bronze → Silver → Gold)

**Owner:** Ashit Darurmath  
**Target Profile:** SDE 2 / Software Development Engineer II / Backend Engineer (`4 YOE`, Bengaluru / Bangalore / BLR, Node.js / TypeScript / Fastify primary + Python backend allowed, `4.5+ yrs` Healthcare domain edge badge-only, `₹25 LPA+` Tier-1/Tier-2 Product & GCCs, `2–6y` with `6y` stretch, Go/Golang preserved on Go Track).  
**Created:** 2026-12-15

---

## Hard Constraints & Guardrails

- **Zero ToS violations:** Never scrape LinkedIn, Indeed, Naukri, Instahyre, bypass CAPTCHAs, or poll `*.myworkdayjobs.com` directly (`HTTP 429`).
- **Manual On-Demand Sync only:** No CRON schedulers.
- **No local Ollama:** Hardware (`i5-1145G7`, `15.7 GB` RAM, `Intel Iris Xe`, no CUDA) stays on Gemini Free Tier (`gemini-3.5-flash-lite`, `4.8s` pacing ≤ 12.5 RPM).
- **Scoring v5 stability:** Keep rubric weights stable. **Healthcare Edge is badge-only** (zero delta to `match_score` or `acceptability_score`).
- **Never skip cold watchlisted boards:** Sync every watchlisted board on every On-Demand Sync.
- **Flywheel / registry auto-add gate:** Auto-add strictly verified `gcc` / `established_product` boards with ≥ 1 real BLR backend/SWE role (never unknowns, service companies, or spoof boards).
- **Secrets hygiene:** Never echo or commit raw API keys, `backend/.env`, or `backend/data/`.

---

## Live Baseline Funnel Metrics (Captured 2026-12-15)

Database snapshot: `142` active jobs, `844` `SyncRun` records, `119` watchlisted companies + `28` GCC portals (`147` free direct sources), `291` company tier entries (`104` GCC, `187` product), SerpApi `47/250`, JSearch `9/200`.

| Source | Runs | Fetched | Added | Filtered | Errors | Full JD | Date | Work Mode | AI Precision (`Match / Verified`) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `phenom_official` | 41 | 2,410 | **115** | 1,774 | **0** | 29/29 | 29/29 | 15/29 | 5 / 22 (**22.7%**) · *9 Healthcare* |
| `serpapi_gjobs` | 50 | 347 | **90** | 146 | **10** | 26/28 | 16/28 | 5/28 | 5 / 11 (**45.5%**) · *6/7 salaries* |
| `greenhouse` | 432 | 82,007 | **75** | 81,736 | **0** | — | — | — | *(in `ats_sync`: 9 / 33 = **27.3%**)* |
| `amazon_jobs` | 6 | 1,200 | **8** | 1,147 | 0 | 8/8 | 8/8 | 0/8 | 3 / 8 (**37.5%**) |
| `rippling_ats` | 3 | 2,323 | **12** | 2,299 | 0 | 7/7 | 7/7 | 2/7 | 2 / 7 (**28.6%**) |
| `eightfold_pcsx` | 26 | 190 | 24 | 141 | **7** | 6/6 | 6/6 | 6/6 | 0 / 6 (**0%**) |
| `sitemap_jsonld` | 1 | 17 | 2 | 14 | 0 | 2/2 | 2/2 | 0/2 | *(new — 2/2 Healthcare)* |
| `atlassian_careers` | 6 | 1,214 | **0** | 1,214 | 0 | — | — | — | *audit in Sprint 1* |
| `oracle_cloud` | 22 | 190 | **0** | 190 | 0 | — | — | — | *audit in Sprint 1* |
| `jibe_official` | 10 | 381 | 1 | 380 | 0 | 1/1 | 1/1 | 0/1 | 0 / 1 (**0%**) |

**Key Observations:**
1. Source overlap in `jobsource` is ~1.4% (`150` single-source links vs `2` multi-source links) — orthogonal free channels multiply real volume.
2. `99.8%` of direct ATS volume (`113,172` fetched → `119` kept) was discarded with zero rejection-reason observability.
3. `phenom_official` is the #1 zero-cost engine; `serpapi_gjobs` has the highest precision (`45.5%`) and almost all real salaries, but lost `10` runs to read timeouts.
4. Remaining enrichment gaps (`142` jobs): `91` unknown `work_mode`, `16` undated, `32` unverified GCC/Product full-JD roles.

---

## Sprint 1 — Recover Hidden Recall, Fix Timeouts & Add Bronze Telemetry *(Completed & Verified)*

**Goal:** Recover valid Bengaluru backend/SDE roles currently dropped silently, eliminate `serpapi_gjobs` timeout errors, diagnose `0`-yield portals, and make funnel drops measurable.

1. **Unify & expand engineering title keywords everywhere**
   - Single shared constant `ENG_TITLE_KEYWORDS` in `backend/app/services/scoring.py`, reused by `on_demand_sync.py` (`DEFAULT_ENG_TITLE_KEYWORDS`), `enterprise_sync.py` (`ENG_KEEP_KW`), `auto_discovery.py` (`ENG_TITLE_CHECK`), and `aggregators.py` (`_fetch_serpapi_workday`).
   - Include: `"software engineer"`, `"software dev"`, `"software developer"`, `"software development engineer"`, `"sde"`, `"sde 2"`, `"sde-2"`, `"sde ii"`, `"backend"`, `"back-end"`, `"back end"`, `"platform engineer"`, `"distributed"`, `"node"`, `"typescript"`, `"python"`, `"full stack"`, `"fullstack"`, `"member of technical staff"`, `"mts"`, `"api engineer"`, `"systems engineer"`.
   - Also align `ROLE_BONUS_TERMS` / core title fallback in `scoring.py` and check `SavedQuery` seed/live search queries for `SDE`, `SDE 2`, and `Software Development Engineer` coverage (without wasting extra SerpApi credits).
2. **Accept review-eligible India/Karnataka locations when JD mentions Bengaluru**
   - Add `is_review_location(location, jd_raw)` helper in `scoring.py`.
   - Accept `"India - Remote"`, `"Remote - India"`, `"Remote, India"`, `"India (Remote)"`, `"Karnataka, India"`, `"Remote"` + India context when JD mentions `Bengaluru` / `Bangalore` / `BLR`.
   - Flag accepted review rows explicitly (`enrichment["location_confidence"] = "review"`, vs `"exact"` for direct Bengaluru matches) rather than silently dropping them; continue strictly rejecting non-Bengaluru Indian cities (`Hyderabad`, `Pune`, `Chennai`, `Mumbai`, `Gurugram`, `Noida`, `Kolkata`, etc.).
3. **Audit `0`-yield & low-yield portals**
   - Live read-only probe of **`atlassian_careers`** (`1,214 → 0`), **`oracle_cloud`** (`190 → 0`: JPMorgan Chase, Oracle, Honeywell, Nokia), **`jibe_official`** (`381 → 1`: Booking.com, Schneider Electric), and **`eightfold_pcsx`** (`7` HTTP 429s / `0%` match).
   - Fix any real parser, query parameter, location-field, or filter bug discovered.
4. **Shared HTTP retry/backoff helper & `60s` SerpApi timeout**
   - Add `backend/app/services/http_utils.py` (`http_request_with_retry`) with exponential backoff + jitter (`2` retries on `TimeoutException`, `ConnectError`, `502`, `503`, `504`, and `429` respecting `Retry-After` capped safely).
   - Bump `serpapi_gjobs` / `serpapi_workday` timeout from `45s` → `60s` and wire retry helper in `aggregators.py` (and `enterprise_sync.py` / `ats_sync.py` read paths where appropriate).
   - Support optional `date_posted` slicing / freshness query hints without bloating credit consumption.
5. **Bronze rejection-reason telemetry (`RawIngestionEvent` + `SyncRun.rejection_counts_json`)**
   - Add lightweight SQLite table `raw_ingestion_event` (`id`, `sync_run_id`, `source_name`, `company_name`, `external_id`, `url`, `title_raw`, `location_raw`, `filter_reason`, `fetched_at`) with 14-day TTL auto-prune helper.
   - Add `rejection_counts_json` column on `syncrun` (auto-migrated safely in `database.py`).
   - Standardize `filter_reason` taxonomy: `missing_fields`, `not_blr`, `title_miss`, `excluded_title`, `hard_mismatch_title`, `hard_mismatch_jd`, `yoe_ceiling`, `competing_lang`, `blocked_company`, `service_company`, `bad_domain`.
   - Expose read-only endpoint `GET /api/sourcing/funnel-telemetry` returning aggregated `GROUP BY filter_reason`, per-source yield (`added_per_1k_fetched`), and recent samples — zero extra UI button clutter.
6. **Verification & Acceptance Criteria**
   - Unit tests covering expanded title keywords (`MTS`, `Python`, `SDE 2`, `Software Development Engineer`, `API Engineer`, `Systems Engineer`), review-location accept vs non-BLR reject, retry/backoff (mocked `TimeoutException`/`503`/`429` + `Retry-After`), and rejection-reason telemetry counts + TTL prune.
   - Full pytest suite passes.
   - Restart FastAPI daemon and run 1 free-only ATS + GCC re-sync; report before→after recall, `filter_reason` distribution, and portal audit findings.

---

## Sprint 2 — Multiply Free Direct Source Coverage *(Completed & Verified — 33 GCC portals incl. Intuit sitemap JSON-LD, 5 secondary ATS probes, YC India HTML probe)*

1. **Expand `phenom_official` GCC fleet** (#1 zero-credit engine): systematically probe Fortune-500 Bengaluru GCC career portals for `/widgets` (`ddoKey: "refineSearch"`) across retail, banking, insurance, pharma, semiconductors, and industrial SaaS. Zero Workday `429`s.
2. **Generalize `sitemap_jsonld` connector** (proven live with `Optum`): add `ETag` / `If-Modified-Since` conditional GETs + sitemap index recursion, targeting public career sites with `schema.org JobPosting` markup.
3. **Portfolio-based free ATS discovery:** run automated discovery against public JSON directories (`yc-oss.github.io/api/companies/all.json` filtered to India/Bengaluru, Peak XV / Accel / Lightspeed lists, and `Tivrin`) probing `greenhouse`, `lever`, `ashby`, `smartrecruiters`, `workable`, `recruitee`. Strict gate: auto-add only verified `gcc` / `established_product` with ≥ 1 real BLR backend/SWE role.
4. **Add new public ATS probes:** `teamtailor`, `breezy`, `personio`, `bamboohr`, and `freshteam` unauthenticated public JSON/XML feeds.

---

## Sprint 3 — Silver & Gold Quality Hardening *(Completed & Verified — 155/164 AI-verified, 0 unverified left, work_mode + evergreen_risk + Regex Rules UI)*

1. **Company Entity Resolution (Canonical Name Registry):** normalize & merge aliases before classification/dedup (`"JPMorgan Chase"` = `"JPMC"` = `"JP Morgan"`, `"Zscaler Inc"` = `"Zscaler"`, `"GE Healthcare"` = `"GE HealthCare"`, stripping `Inc`, `Pvt Ltd`, `Technologies`, `Careers`, `India`).
2. **Near-Duplicate JD Clustering:** keep exact full-JD `jd_fingerprint` and add 5-gram token Jaccard similarity (`≥ 0.88`) within the same canonical company to merge lightly edited reposts.
3. **Structured logging:** replace the `13` silent `except/pass` blocks with `logging.warning(..., extra={source, host, status})` so broken portals surface immediately.
4. **Close metadata gaps honestly:** parse `jobLocationType` in JSON-LD + Gemini Verify for `work_mode` (`91/142` unknown); tag `date_source = "api" | "jsonld" | "lastmod" | "none"` for `date_posted`.
5. **Ghost / Evergreen scoring signal:** track `(company_id, avg_posting_lifespan_days, repost_rate)` to flag `evergreen_risk`.
6. **Targeted AI Verification Budget:** send the `32` unverified `gcc` / `established_product` full-JD roles through Gemini Flash-Lite (`4.8s` pacing); skip C++/hardware `eightfold_pcsx` roles before calling Gemini.
7. **Gold Layer Analytics Scorecard:** `added_per_1k_fetched`, `ai_true_match_rate`, `error_rate`, `avg_freshness_days`, and `callback_rate` per source.
8. **SQLite Hardening & Pagination:** add missing indexes (`company_id`, `is_active`, `company_type`, `date_posted`, `jd_fingerprint`), rolling pre-prune DB backups, and `?limit=&offset=` pagination on `/api/jobs`.

---

## Sprint 4 — Read-Only Email Alert Ingestion (Option B: Desktop OAuth `gmail.readonly`) *(Completed & Live-Verified)*

- Connected via Desktop OAuth (`gmail.readonly`, `label:JobAlerts`) with upgraded LinkedIn/Naukri card parser and Sprint 1 code gates.
- First clean sync (`60` emails): `83` valid Bengaluru eng links → **`+64` added, `11` merged, `8` filtered, `0` errors** (`TOTAL_ACTIVE: 228`, `113` GCC).

---

## Pending UI / Test Verification Carryover

- Re-screenshot Jira Kanban / `<select>` chevron fix (`select::picker-icon { display: none !important; }`).
- Verify Free Direct Mode 3-way toggle live in browser (`SyncContext` ↔ `1d. Search APIs` ↔ `default_free_mode`).
- Keep full pytest suite green after every sprint.
