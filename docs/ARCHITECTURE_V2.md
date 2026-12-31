# RoleSignal Architecture: v1 → v2 (Python Core + Go Fetcher + Optional Redpanda/Kafka)

> **Status:** Implemented on `main` (Architecture v2, app version **`0.3.0`**, **`SCORING_VERSION = "6.0"` / `v6`**)  
> **Companion docs:** [README](../README.md) · [Phase 2 Runbook & Chaos Labs](./PHASE2_RUNBOOK.md) · Archived snapshots: [HANDOFF.md](./archive/HANDOFF.md), [plan.md](./archive/plan.md)

This document captures how **RoleSignal** evolved from a single-process Python monolith (**v1**, `main` branch `efaf492`) into a **polyglot local architecture** (**v2**, PR #1) using **Python + Go** with optional **Redpanda (Kafka)** — **why** every decision was taken, **what** trade-offs come with it, and **how** all original features and security invariants remain intact.

---

## 1. Executive Summary

RoleSignal runs locally on a single developer machine (Windows/macOS/Linux), managing **watchlisted ATS boards** and **`56` official enterprise portals** — with **zero background CRON** and **zero scraping** of restricted sites. *(Live job, application, and board counts are intentionally not hardcoded here; inspect them directly in the app or via read-only SQLite queries.)*

The v2 rearchitecture had two goals:
1. **Production-grade boundary hardening** (SSRF guards, rate limiting, contract schemas, single SQLite writer, bug fixes).
2. **Real-world Go + Kafka learning** inside a working product — without drowning a solo project in Kubernetes, 8 CRUD microservices, or unnecessary complexity.

**Core verdict (`2` services + optional Redpanda broker):**
- **Keep Python Core (`:8000`)** as the API hub, domain/scoring/ML/AI layer, Gmail OAuth owner, and **single SQLite writer**.
- **Extract Go Fetcher Worker (`:8090`)** as a **stateless, database-free** high-concurrency HTTP worker (`net/http`, custom SSRF `DialContext`, goroutine pool, per-host limiter, Eightfold jitter, `franz-go` Kafka worker). Go is **primary for all future fetcher adapters**; the Python in-process fetcher is kept for tests and parity.
- **Default daily launcher runtime (`go_http`):** `start.ps1` / `start.sh` default to **`FETCH_BACKEND=go_http`** — zero Docker Desktop required, `<10s` startup, full 14-goroutine Go worker pool over local HTTP (`POST /v1/fetch-batch`, `/healthz`).
- **Optional event bus (`go_kafka`):** Redpanda (`:19092`) + Redpanda Console (`:8080`) remain fully supported via **`start.ps1 -Mode kafka`** / **`start.sh --mode kafka`** (or `FETCH_BACKEND=go_kafka`). Pytest and manual parity runs use **`FETCH_BACKEND=python`** (`-Mode python` / `--mode python`).

---

## 2. Architecture v1 (`main` — Python Monolith)

```text
+--------------------+     HTTP + 1.2s polling     +---------------------------------------------+
|  React / Vite UI   | --------------------------> |         Python FastAPI Monolith (:8000)     |
|  (127.0.0.1:5173)  | <-------------------------- |                                             |
+--------------------+                             |  - 8 CRUD/analytics/sourcing routers        |
                                                   |  - Watchlisted ATS boards (asyncio + httpx) |
                                                   |  - 56 enterprise portals (ThreadPool)       |
                                                   |  - Gmail OAuth, SerpApi, JSearch            |
                                                   |  - Scoring v6, classifiers, Gemini <=11 RPM |
                                                   |  - Direct SQLite WAL writes                 |
                                                   +---------------------------------------------+
                                                                          |
                                                                          v
                                                           backend/data/job_applier.db (SQLite WAL)
```

### What Worked Well in v1
- Simple to run (zero Docker).
- Fast local CRUD iteration and zero cross-service serialization overhead.
- Single SQLite WAL file is ideal for one user and local-first triage.

### Limitations That Motivated v2
- **One runtime did everything:** network fan-out, HTML/JSON parsing, SSRF checks, per-host rate limiting, NLP/scoring, Gmail, LLM calls, and DB writes all shared Python's GIL and process memory.
- **Hidden coupling inside the monolith:** circular imports (`ingestion` → `alert_resolver`), duplicated AI verification logic between `sourcing.py` and `on_demand_sync.py`, inconsistent Gemini RPM gates (`tailoring.py` bypassed the limiter), and no versioned wire contract for fetchers.
- **Chatty UI updates:** React polled HTTP every `1.2s` / `1.5s` while tasks ran.
- **Limited distributed-systems learning value:** no typed cross-language contract, no worker-pool isolation, no optional message broker, no transactional outbox, no idempotent consumer, and no Dead Letter Queue (DLQ).

---

## 3. Architecture v2 (Python Core + Go Fetcher + Optional Redpanda)

```text
                           1) Click "On-Demand Sync"
+--------------------+ -----------------------------------------> +---------------------------------+
|  React / Vite UI   |                                            |     Python Core Hub (:8000)     |
|  (127.0.0.1:5173)  | <----------------------------------------- |                                 |
+--------------------+   SSE push: GET /api/events                |  - 8 routers (unchanged roster) |
                         (auto-falls back to polling on error)    |  - Scoring v6, classifiers, ML  |
                                                                  |  - Gmail OAuth, Gemini <=11 RPM |
                                                                  |  - ONLY writer to SQLite WAL    |
                                                                  +---------------------------------+
                                                                     |              ^            |
                      go_http (default): POST /v1/fetch-batch        |              | go_kafka:  |
                      go_kafka (-Mode kafka): Transactional Outbox   |              | jobs.raw   |
                      (1 msg per target, key = target.host)          v              | fetch.evts |
                                                         +----------------------------+          |
                                                         | [Optional: Redpanda :19092]|          |
                                                         |  Console (:8080, 256 MB)   |          |
                                                         |                            |          |
                                                         |  sync.requested (3p, 15m)  |----+     |
                                                         |  jobs.raw       (3p, 24h)  |----+---> |
                                                         |  fetch.events   (1p,  6h)  |    |     |
                                                         |  jobs.dlq       (1p,  7d)  |    |     |
                                                         +----------------------------+    |     |
                                                                  ^                        |     |
                                            go_kafka: publish     |                        |     |
                                            results + events      |                        v     |
                                            (or DLQ on poison)    +---------------------------------+
                                                                  |    Go Fetcher Worker (:8090)    |
                                                                  |    (ZERO database access!)      |
                                                                  |                                 |
                                                                  |  - 14-goroutine worker pool     |
                                                                  |  - net.Dialer.Control SSRF guard|
                                                                  |  - Global/per-host limiter      |
                                                                  |  - Eightfold jitter             |
                                                                  |  - franz-go manual offset commit|
                                                                  |  - HTTP POST /v1/fetch-batch    |
                                                                  +---------------------------------+
                                                                                                 v
                                                                               backend/data/job_applier.db
                                                                               (17 core + outbox_events
                                                                                + processed_events tables)
```

### Runtime Modes (`FETCH_BACKEND`)

```text
FETCH_BACKEND=go_http  (launcher default) : UI -> FastAPI --HTTP POST /v1/fetch-batch--> Go (:8090) -> FastAPI -> SQLite
FETCH_BACKEND=go_kafka (-Mode kafka)      : UI -> FastAPI --outbox--> Redpanda (:19092) <--> Go (:8090)
                                                  <--jobs.raw-- [Scatter-Gather Barrier] -> Code Filter -> SQLite
FETCH_BACKEND=python   (tests / parity)   : UI -> FastAPI (in-process fetch + score + SQLite)
```

*(Launchers default to `go_http`; explicit `-Mode` / `--mode` overrides `$env:FETCH_BACKEND`. Note that `get_fetch_backend()` defaults to `go_kafka` only when FastAPI is launched directly without setting `FETCH_BACKEND`.)*

---

## 4. Scatter-Gather Sync Flow (`go_kafka` Mode)

Early live testing showed that pure fire-and-forget async caused two bad UX problems: `Code filter` fought `python-core-ingestor` for Python's GIL and SQLite lock (`~131s` instead of `~17s`), and the UI said `Completed` while the last ~50 boards were still arriving.

Adding a **Scatter-Gather Barrier** correlated by `run_id` solved both:

```text
Time --->

Python Sync (Stage 1)  : [Enqueue target msgs w/ run_id] -> [Gmail + Queries] -> [WAIT BARRIER]
                                  |                                                     ^
Go Fetcher (14 workers):          +--> [Fetch boards across 3 partitions] ------> jobs.raw
                                                                                        |
Python Kafka Consumer  :                                       [Write SQLite + tick done+1 live]
                                                                                        |
Python Sync (Stage 2-3):                                  (all replies received!) ---> [Code Filter]
                                                                                    -> [Prune & Audit]
                                                                                    -> [Gemini AI]
                                                                                    -> [COMPLETED — 0 stray logs!]
```

- **Idempotent progress:** `task_manager` stores `_kafka_done_ids: set[str]` per `run_id`. Duplicate Kafka redeliveries never double-increment `done`, and stale messages from earlier runs never pollute the active sync bar.
- **Bounded & cancellable:** waits up to `KAFKA_WAIT_TIMEOUT_SECS` (default `600s`) and exits cleanly if the user clicks **Cancel** or if partial outbox publishing fails.

---

## 5. Service & Component Ownership Matrix

| Component | Language | Owns | Does NOT Own | Key Patterns Used |
|---|---|---|---|---|
| **Python Core Hub** (`:8000`) | Python 3.12 (FastAPI + SQLModel) | All 19 SQLite tables, scoring (`SCORING_VERSION = "6.0"` / `v6`), NLP/classifiers, Gmail OAuth, SerpApi/JSearch, Gemini AI (`<=11 RPM`, `>=5.2s` gap), `OutboxRelay`, `ConfluentKafkaResultConsumer`, SSE `/api/events`, TTL pruning | Direct outbound ATS HTTP in `go_http`/`go_kafka` modes (Python fetchers kept for tests/parity) | Single-writer DB, transactional outbox, idempotent consumer, leaf serializers, post-ingest hook |
| **Go Fetcher Worker** (`:8090`) | Go 1.27 (`net/http` + `franz-go`) | **Primary for future adapters:** public ATS adapters (`greenhouse`, `lever`, `ashby`, `smartrecruiters`, `workable`, `recruitee`, `rippling_ats`), `56` official enterprise portals (`amazon_jobs`, `eightfold_pcsx`, `phenom_official`, `oracle_cloud`, `sitemap_jsonld`, etc.; `jibe_official` and `atlassian_careers` disabled/non-default), JD enricher, ATS probe | Any database connection, AI/LLM keys, Gmail tokens, scoring rules | Bounded worker pool (14), `net.Dialer.Control` SSRF guard, `sync.Once` slot release, `time.NewTimer`, TTL idempotency cache, manual contiguous-prefix Kafka commits |
| **Redpanda + Console** (`:19092`, `:8080`) | C++ broker + web UI (Docker, optional) | Durable topics, consumer group offsets, partition assignment, live message inspection (`-Mode kafka` only) | Business logic | Kafka wire protocol, `gzip` batch compression, `10 MB` broker/topic limits, retention policies |
| **Frontend** (`:5173`) | React + TypeScript + Vite | Material 3 UI, `FocusPage` (`MAX_FOCUS_ROLES=5`, `MAX_PER_COMPANY=1`), `Applications` (incl. `referral_requested` / "Asked for Referral" stage & `Application.channel`), `SyncContext` SSE subscriber with polling fallback, filterable sync log drawer | Direct Go/Kafka connections | `EventSource` SSE, shared state-transition helpers, 6-stage checklist strip |
| **Wire Contracts** (`contracts/v1/`) | JSON Schema Draft-2020-12 | `RawPosting`, `FetchTarget`, `FetchBatchRequest`, `FetchBatchResult`, `FetchHealthEvent` | Language-specific code | Generated from Pydantic (`backend/app/contracts.py`), verified by Go & Python tests |

---

## 6. Kafka / Redpanda Topics & Event Contracts (`-Mode kafka`)

| Topic | Partitions | Retention | Max Message | Partition Key | Producer | Consumer Group | Purpose |
|---|---:|---:|---:|---|---|---|---|
| `sync.requested` | `3` | `15m` | `10 MB` | `target.host` | Python `OutboxRelay` | `fetcher-go-workers` | **1 message per board/portal** fetch command (even fan-out + per-board failure isolation) |
| `jobs.raw` | `3` | `24h` | `10 MB` | `company_name` | Go `kafkaworker` | `python-core-ingestor` | Compressed `FetchBatchResult` containing parsed `RawPosting[]`, ETag/`Last-Modified`, and cooldown codes |
| `fetch.events` | `1` | `6h` | `2 MB` | `run_id` | Go `kafkaworker` | `python-core-ingestor` | Lightweight `FetchHealthEvent` progress stream (validated & acked without duplicating UI logs) |
| `jobs.dlq` | `1` | `7d` | `2 MB` | original key | Go & Python | Manual inspection (`:8080`) | Poison JSON, schema errors, and compact `MESSAGE_TOO_LARGE` diagnostic envelopes |

**Delivery semantics:** At-least-once delivery + idempotent processing = **effectively-once state transitions** (`command_id` TTL cache in Go; `processed_events` PK in SQLite checked inside the same transaction as job writes).

---

## 7. Data Lifecycle, Policies & Current Product State

- **SQLite retention & TTL pruning:**
  - `raw_event_ttl_days = 3` (`backend/app/services/app_config.py`) for `rawingestionevent` and no-op `syncrun` cleanup.
  - `outbox_events` published rows pruned after **`7` days**.
  - `processed_events` rows pruned after **`14` days**.
- **Cold-board policy:** Watchlisted ATS boards with `roles_matched_ever == 0` are automatically demoted to **`weekly`** after `>=3` clean syncs.
- **Disabled / non-default adapters:** `jibe_official` and `atlassian_careers` are disabled in active syncs due to reliability failures / zero yield.
- **Scoring & frozen ML code:** Active rubric is **`SCORING_VERSION = "6.0"` / `v6`** (`backend/app/services/scoring.py`, `test_ranking_v6.py`). `embeddings.py` and `reranker.py` stay **frozen** until **`>=150` decisions** and **`>=25` outcomes** are collected.
- **Application lifecycle:** Adds the **`referral_requested` ("Asked for Referral")** stage and a structured **`Application.channel`** column (replacing `[Channel: ...]` prefixes in `notes`).
- **Focus view caps:** `MAX_FOCUS_ROLES = 5`, `MAX_PER_COMPANY = 1` (`frontend/src/pages/FocusPage.tsx`).
- **Chrome extension:** Removed on **`2026-12-27`**; autofill is handled by **Simplify**. An optional `ALLOWED_EXTENSION_ID` CORS regex guard remains in `backend/app/config.py` and is inert unless set in env.
- **Historical docs:** `HANDOFF.md` and `plan.md` were archived to `docs/archive/` on `2026-12-31` and are read-only historical context.

---

## 8. Key Architecture Decision Records (ADRs)

### ADR-1: Split Fetcher to Go, Keep API + AI + DB in Python
- **Why:** High-concurrency outbound HTTP fan-out, custom socket-level SSRF guards (`net.Dialer.Control` + `netip.Addr.Unmap()`), per-host rate limiting, and worker pools are Go's strongest suit and highest-ROI learning boundary for Backend SWE II roles. Scoring, regexes, embeddings, Gmail OAuth, and Gemini tailoring iterate fastest in Python.
- **Dual-fetcher fate:** Go (`services/fetcher-go`) is primary for all future fetcher adapters; Python fetchers are retained only for tests and parity.
- **Anti-goal:** Do **not** split the 8 CRUD routers (`analytics`, `applications`, `companies`, `config`, `contacts`, `jobs`, `profile`, `sourcing`) into 8 micro-APIs.

### ADR-2: Single-Writer SQLite (No Shared Mutable DB Across Languages)
- **Why:** Letting both Go and Python write to the same SQLite WAL file invites lock thrashing and corruption risks. Keeping Go **100% stateless** (zero DB drivers) gives strict ownership and clean crash boundaries for a single-user local app.

### ADR-3: Redpanda over Apache Kafka (KRaft) & NATS JetStream (Optional Mode)
- **Why:** Redpanda speaks the **exact Kafka wire protocol** (`franz-go` and `confluent-kafka` work identically against real Kafka) while running in a single lightweight container (`mem_limit: 1024m` + Console `256m`) inside a `4 GB` WSL2 budget on Windows — far lighter than JVM Kafka. Daily launches default to `go_http` so Docker Desktop is never required unless running `-Mode kafka`.

### ADR-4: Transactional Outbox + Manual Offset Commits (`go_kafka` Mode)
- **Why:** Writing to SQLite and Kafka directly is a classic **dual-write bug** (if Kafka is down, DB state and events diverge). `outbox_events` records intent inside SQLite first; `OutboxRelay` publishes with `acks=all` + `enable.idempotence=True` and tracks `attempts`/`last_error`. Both Go (`DisableAutoCommit`) and Python (`enable.auto.commit=False`) commit offsets **only after** downstream persistence succeeds.

### ADR-5: 1 Message per Target + 14-Worker Concurrent Consumer
- **Why:** Packing all watchlisted ATS boards into 1 Kafka message hit `MESSAGE_TOO_LARGE` (`3.73 MB`), sent all work to a single partition, and forced full-batch replays on any single error. Switching to **1 message per target** + `gzip` + `10 MB` limits + **14 concurrent goroutines** with **contiguous error-free prefix commits per partition** spreads load across all 3 partitions and isolates failures to individual boards.

### ADR-6: No Silent Fallback Across Backends
- **Why:** `sync_dispatcher.py` hardcodes `fallback=None` with no environment-variable override. Silent fallback hides real misconfigurations (e.g., stopped Go binary or down Redpanda) and tricks developers into thinking Go/Kafka handled a run when Python quietly covered for it.

### ADR-7: SSE (`GET /api/events`) with Automatic Polling Fallback
- **Why:** `EventSource` pushes state snapshots in real time without idle HTTP polling spam, and Vite proxies `/api` seamlessly. If SSE drops, `SyncContext.tsx` automatically falls back to polling until `EventSource` reconnects.

### ADR-8: JSON Schema Draft-2020-12 (No Protobuf)
- **Why:** Human-readable JSON makes debugging and Redpanda Console inspection fast and keeps cross-language contracts simple (`DisallowUnknownFields()` in Go, Pydantic `model_validate()` in Python, 5 exported schemas in `contracts/v1/`).

---

## 9. Real Production Bugs Caught by Live Testing

| Bug Found | Root Cause | Fix |
|---|---|---|
| `greenhouse:figma` `work_mode` mismatch (`66/152`) | Go used naive substring matching (`strings.Contains(hay, "remote")`), matching `"remote debugging"` / `"remote procedure"` | Ported Python's full RE2-safe regex precedence rules to `internal/ats/ats.go` → **`152/152`** parity (`0`-byte JD length delta) |
| Kafka `MESSAGE_TOO_LARGE` (`3.73 MB` / `1.02 MB`) | All watchlisted ATS boards stuffed into 1 message; Redpanda default broker + topic limit was `1 MB` | 1 msg/target fan-out, `gzip` compression, `10 MB` `kafka_batch_max_bytes` + topic `max.message.bytes`, compact DLQ summary on oversized result |
| Sequential Kafka consumer bottleneck | `kafkaworker` looped `for !iter.Done()` 1 record at a time (effective concurrency = `1`) | Added 14-worker semaphore pool with contiguous error-free prefix offset commits per partition |
| `ashby · OpenAI` `unexpected end of JSON input` | Live OpenAI Ashby JSON is **`15.17 MB`**, silently truncated by Go's `12 MB` `MaxBodyBytes` cap | Raised `MaxBodyBytes` to `32 MB` (`ats.go`) |
| `eightfold_pcsx · Eightfold.ai` unmarshal error | JSON returned numeric `displayJobId`, while Go struct expected `string` | Switched `ATSJobID` and `DisplayJobID` to `json.RawMessage` with safe quote-trimming |
| Fake `GoWireCo` 404s & `ExampleEnt` rows in live DB | Test files set `os.environ["DATABASE_URL"]` *after* another test file already imported `app.database.engine` | Switched phase test suites to isolated in-memory `StaticPool` SQLite engines + cleaned leaked rows |
| Misleading UI counters & trailing logs after `Completed` | 200-entry ring buffer evicted non-Kafka steps, double-logged `fetch.events`, ignored `kafka_stats` in summary, and Python finished before Kafka drained | 1,000-row cap, single-logged `jobs.raw`, unbounded `kafka_stats`, filterable detailed log drawer, 6-stage checklist strip, and Scatter-Gather Barrier |

---

## 10. Trade-Offs: `go_http` vs `go_kafka` vs `python`

| Mode | Launcher Flag | Local Latency | Operational Cost | What You Gain |
|---|---|---|---|---|
| **`go_http`** *(default)* | *(none)* | **Fastest** (14-goroutine Go pool, zero broker hop) | Low (1 local Go binary, **no Docker**) | Daily `<10s` startup, real Go concurrency, socket-level SSRF guard, clean service split |
| **`go_kafka`** *(opt-in)* | `-Mode kafka` / `--mode kafka` | Slightly higher local overhead (JSON + Redpanda disk + per-msg outbox relay) | Medium (Docker Desktop + `~1.2 GB` RAM) | Durability, crash recovery, replayability, DLQ isolation, partition fan-out, Kafka visibility |
| **`python`** *(tests/parity)* | `-Mode python` / `--mode python` | Baseline | Zero (no Go, no Docker) | In-process parity checks and isolated pytest suite |

---

## 11. Non-Negotiable Invariants Preserved

- **Manual on-demand sync only** — zero background CRON.
- **Zero scraping** of LinkedIn, Naukri, Indeed, Instahyre, Wellfound, or Cutshort; never poll `*.myworkdayjobs.com` directly.
- **`NEVER_FETCH_HOSTS` + per-hop SSRF validation** (`safe_http_get()` in Python; `net.Dialer.Control` + `netip.Addr.Unmap()` + `CheckRedirect` in Go).
- **`DomainCooldown` + Eightfold jitter** (enforced in both Python and Go; slept *before* acquiring global slot in Go).
- **Gemini `<=11 RPM` (`>=5.2s` gap)** enforced everywhere including `tailoring.py`, with 429 cooldown tripping.
- **`<300`-char `no_jd_skip`, Go Track segregation, Healthcare badge-only (zero delta), and SerpApi precedence** untouched.
- **Local-only bindings (`127.0.0.1`)** for Vite (`:5173`), FastAPI (`:8000`), Go (`:8090`), Redpanda (`:19092`), and Console (`:8080`).

---

## 12. Parity vs `main` (`efaf492`)

| Surface | v1 (`main`) | v2 (current) | Removed |
|---|---:|---:|---:|
| FastAPI routers | `8` | `8` | `0` |
| SQLite tables | `17` | `19` (+`outbox_events`, `processed_events`) | `0` |
| Chrome extension (`extension/`) | Absent | Removed `2026-12-27` (autofill is Simplify) | Removed |

All core functionality is retained; intentional differences are Phase 0.1–0.4 bug fixes (rate-limit, SSRF, cooldown, ETag, Stage 3 AI re-entry), fail-loud dispatch (`fallback=None`), default `go_http` launcher mode with `-Mode kafka` opt-in, TTL pruning (`raw_event_ttl_days=3`, `outbox_events=7d`, `processed_events=14d`), and the `referral_requested` stage + `Application.channel` column.

---

## 13. Won't-Do / Out of Scope

Deliberately excluded so a single-user local app stays fast, simple, and maintainable:
- **PostgreSQL + Alembic migration** (including `SELECT ... FOR UPDATE SKIP LOCKED` outbox relay) — SQLite WAL is single-writer and more than sufficient for one user.
- **Standalone slow-consumer AI Kafka worker** (`ai.verify.requested` / `ai.verify.completed`) — unnecessary overhead under a `<=11 RPM` free-tier Gemini cap.
- **Protobuf (`buf`) wire migration** — JSON Schema Draft-2020-12 already enforces strict cross-language validation while staying inspectable.
- **OpenTelemetry `traceparent` propagation + Prometheus `/metrics`** — disproportionate infra for a local laptop tool.
- **Kubernetes / Helm / service mesh** and **splitting CRUD routers into microservices**.
- **Background CRON schedulers**, **scraping forbidden boards**, **direct Workday polling**, and **custom autofill browser extensions** (autofill is Simplify).
