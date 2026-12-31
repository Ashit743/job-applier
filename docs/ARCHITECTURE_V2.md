# RoleSignal Architecture: v1 → v2 (Python Core + Go Fetcher + Redpanda/Kafka)

> **Status:** Implemented on `main` (Architecture v2, PR #1)  
> **Companion docs:** [README](../README.md) · [Phase 2 Runbook & Chaos Labs](./PHASE2_RUNBOOK.md)

This document captures how **RoleSignal** evolved from a single-process Python monolith (**v1**, `main` branch `efaf492`) into a **polyglot, event-driven local architecture** (**v2**, merged in PR #1) using **Python + Go + Redpanda (Kafka)** — **why** every decision was taken, **what** trade-offs come with it, and **how** all original features and security invariants remain intact.

---

## 1. Executive Summary

RoleSignal runs locally on a single developer machine (Windows/macOS/Linux), managing ~680 active jobs across **~270+ watched ATS boards** and **56 official enterprise portals** — with **zero background CRON** and **zero scraping** of restricted sites.

The v2 rearchitecture had two goals:
1. **Production-grade boundary hardening** (SSRF guards, rate limiting, contract schemas, single SQLite writer, bug fixes).
2. **Real-world Go + Kafka learning** inside a working product — without drowning a solo project in Kubernetes, 8 CRUD microservices, or unnecessary complexity.

**Core verdict (`2` services + Redpanda broker):**
- **Keep Python Core (`:8000`)** as the API hub, domain/scoring/ML/AI layer, Gmail OAuth owner, and **single SQLite writer**.
- **Extract Go Fetcher Worker (`:8090`)** as a **stateless, database-free** high-concurrency HTTP worker (`net/http`, custom SSRF `DialContext`, goroutine pool, per-host limiter, Eightfold `2.5–4.5s` jitter, `franz-go` Kafka worker).
- **Use Redpanda (`:19092`)** (single-container, JVM-free Kafka-compatible broker) + **Redpanda Console (`:8080`)** as the event bus (`FETCH_BACKEND=go_kafka`).

Launchers default to `FETCH_BACKEND=go_kafka` and refuse `python` / `go_http`. FastAPI still accepts `python` as a manual rollback if you start uvicorn yourself.

---

## 2. Architecture v1 (`main` — Python Monolith)

```text
+--------------------+     HTTP + 1.2s polling     +---------------------------------------------+
|  React / Vite UI   | --------------------------> |         Python FastAPI Monolith (:8000)     |
|  (127.0.0.1:5173)  | <-------------------------- |                                             |
+--------------------+                             |  - 8 CRUD/analytics/sourcing routers        |
                                                   |  - 270+ ATS boards (asyncio + httpx)        |
                                                   |  - 56 enterprise portals (ThreadPool)       |
                                                   |  - Gmail OAuth, SerpApi, JSearch            |
                                                   |  - Scoring, classifiers, Gemini <=11 RPM    |
                                                   |  - Direct SQLite WAL writes                 |
                                                   +---------------------------------------------+
                                                                          |
                                                                          v
                                                           backend/data/job_applier.db (SQLite WAL)
```

### What Worked Well in v1
- Simple to run (`./start.ps1` or `./start.sh`, zero Docker).
- Fast local CRUD iteration and zero cross-service serialization overhead.
- Single SQLite WAL file is ideal for one user and ~680 jobs.

### Limitations That Motivated v2
- **One runtime did everything:** network fan-out, HTML/JSON parsing, SSRF checks, per-host rate limiting, NLP/scoring, Gmail, LLM calls, and DB writes all shared Python's GIL and process memory.
- **Hidden coupling inside the monolith:** circular imports (`ingestion` → `alert_resolver`), duplicated AI verification logic between `sourcing.py` and `on_demand_sync.py`, inconsistent Gemini RPM gates (`tailoring.py` bypassed the limiter), and no versioned wire contract for fetchers.
- **Chatty UI updates:** React polled HTTP every `1.2s` / `1.5s` while tasks ran.
- **Limited distributed-systems learning value:** no typed cross-language contract, no worker-pool isolation, no message broker, no transactional outbox, no idempotent consumer, and no Dead Letter Queue (DLQ).

---

## 3. Architecture v2 (Python Core + Go Fetcher + Redpanda)

```text
                           1) Click "On-Demand Sync"
+--------------------+ -----------------------------------------> +---------------------------------+
|  React / Vite UI   |                                            |     Python Core Hub (:8000)     |
|  (127.0.0.1:5173)  | <----------------------------------------- |                                 |
+--------------------+   6) SSE push: GET /api/events             |  - 8 routers (unchanged roster) |
                         (auto-falls back to polling on error)    |  - Scoring, classifiers, ML     |
                                                                  |  - Gmail OAuth, Gemini <=11 RPM |
                                                                  |  - ONLY writer to SQLite WAL    |
                                                                  +---------------------------------+
                                                                     |              ^            |
                                  2) Transactional Outbox            |              | 5) Consume |
                                     (1 msg per target,              |              | jobs.raw   |
                                      key = target.host)             |              | & validate |
                                                                     v              | fetch.evts |
                                                         +----------------------------+          |
                                                         |   Redpanda (:19092, 1 GB)  |          |
                                                         |   Console  (:8080, 256 MB) |          |
                                                         |                            |          |
                                                         |   sync.requested (3p, 15m) |----+     |
                                                         |   jobs.raw       (3p, 24h) |----+---> |
                                                         |   fetch.events   (1p,  6h) |    |     |
                                                         |   jobs.dlq       (1p,  7d) |    |     |
                                                         +----------------------------+    |     |
                                                                  ^                        |     |
                                            4) Publish compressed |                        | 3)  |
                                               results + events   |                        |     |
                                               (or DLQ on poison) |                        v     |
                                                         +---------------------------------+     |
                                                         |    Go Fetcher Worker (:8090)    |     |
                                                         |    (ZERO database access!)      |     |
                                                         |                                 |     |
                                                         |  - 14-goroutine worker pool     |     |
                                                         |  - net.Dialer.Control SSRF guard|     |
                                                         |  - Global/per-host limiter      |     |
                                                         |  - Eightfold 2.5-4.5s jitter    |     |
                                                         |  - franz-go manual offset commit|     |
                                                         |  - HTTP POST /v1/fetch-batch    |     |
                                                         +---------------------------------+     |
                                                                                                 v
                                                                               backend/data/job_applier.db
                                                                               (17 core + outbox_events
                                                                                + processed_events tables)
```

### Runtime Modes (`FETCH_BACKEND`)

```text
FETCH_BACKEND=python   (manual rollback) : UI -> FastAPI (in-process fetch + score + SQLite)
FETCH_BACKEND=go_http  (Phase 1, manual) : UI -> FastAPI --HTTP POST /v1/fetch-batch--> Go (:8090) -> FastAPI -> SQLite
FETCH_BACKEND=go_kafka (launcher default): UI -> FastAPI --outbox--> Redpanda (:19092) <--> Go (:8090)
                                                 <--jobs.raw-- [Scatter-Gather Barrier] -> Code Filter -> SQLite
```

---

## 4. Scatter-Gather Sync Flow (`go_kafka` Mode)

Early live testing showed that pure fire-and-forget async caused two bad UX problems: `Code filter` fought `python-core-ingestor` for Python's GIL and SQLite lock (`~131s` instead of `~17s`), and the UI said `Completed` while the last ~50 boards were still arriving.

Adding a **Scatter-Gather Barrier** correlated by `run_id` solved both:

```text
Time --->

Python Sync (Stage 1)  : [Enqueue 322 msgs w/ run_id] -> [Gmail + Queries] -> [WAIT BARRIER]
                                  |                                                 ^
Go Fetcher (14 workers):          +--> [Fetch 322 boards across 3 partitions] --> jobs.raw
                                                                                    |
Python Kafka Consumer  :                                   [Write SQLite + tick done+1 live]
                                                                                    |
Python Sync (Stage 2-3):                              (all replies received!) ---> [Code Filter (~17s)]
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
| **Python Core Hub** (`:8000`) | Python 3.12 (FastAPI + SQLModel) | All 19 SQLite tables, scoring/NLP/classifiers, Gmail OAuth, SerpApi/JSearch, Gemini AI (`<=11 RPM`), `OutboxRelay`, `ConfluentKafkaResultConsumer`, SSE `/api/events` | Direct outbound ATS HTTP in `go_http`/`go_kafka` modes | Single-writer DB, transactional outbox, idempotent consumer, leaf serializers, post-ingest hook |
| **Go Fetcher Worker** (`:8090`) | Go 1.27 (`net/http` + `franz-go`) | Public ATS adapters (`greenhouse`, `lever`, `ashby`, `smartrecruiters`, `workable`, `recruitee`, `rippling_ats`), 56 enterprise portals (`amazon_jobs`, `atlassian_careers`, `eightfold_pcsx`, `phenom_official`, `oracle_cloud`, `sitemap_jsonld`), JD enricher, ATS probe | Any database connection, AI/LLM keys, Gmail tokens, scoring rules | Bounded worker pool (14), `net.Dialer.Control` SSRF guard, `sync.Once` slot release, `time.NewTimer`, TTL idempotency cache, manual contiguous-prefix Kafka commits |
| **Redpanda + Console** (`:19092`, `:8080`) | C++ broker + web UI (Docker) | Durable topics, consumer group offsets, partition assignment, live message inspection | Business logic | Kafka wire protocol, `gzip` batch compression, `10 MB` broker/topic limits, retention policies |
| **Frontend** (`:5173`) | React + TypeScript + Vite | Material 3 UI, `SyncContext` SSE subscriber with polling fallback, detailed filterable 1,000-row sync log drawer | Direct Go/Kafka connections | `EventSource` SSE, shared state-transition helpers, 6-stage checklist strip |
| **Wire Contracts** (`contracts/v1/`) | JSON Schema Draft-2020-12 | `RawPosting`, `FetchTarget`, `FetchBatchRequest`, `FetchBatchResult`, `FetchHealthEvent` | Language-specific code | Generated from Pydantic (`backend/app/contracts.py`), verified by Go & Python tests |

---

## 6. Kafka / Redpanda Topics & Event Contracts

| Topic | Partitions | Retention | Max Message | Partition Key | Producer | Consumer Group | Purpose |
|---|---:|---:|---:|---|---|---|---|
| `sync.requested` | `3` | `15m` | `10 MB` | `target.host` | Python `OutboxRelay` | `fetcher-go-workers` | **1 message per board/portal** fetch command (even fan-out + per-board failure isolation) |
| `jobs.raw` | `3` | `24h` | `10 MB` | `company_name` | Go `kafkaworker` | `python-core-ingestor` | Compressed `FetchBatchResult` containing parsed `RawPosting[]`, ETag/`Last-Modified`, and cooldown codes |
| `fetch.events` | `1` | `6h` | `2 MB` | `run_id` | Go `kafkaworker` | `python-core-ingestor` | Lightweight `FetchHealthEvent` progress stream (validated & acked without duplicating UI logs) |
| `jobs.dlq` | `1` | `7d` | `2 MB` | original key | Go & Python | Manual inspection (`:8080`) | Poison JSON, schema errors, and compact `MESSAGE_TOO_LARGE` diagnostic envelopes |

**Delivery semantics:** At-least-once delivery + idempotent processing = **effectively-once state transitions** (`command_id` TTL cache in Go; `processed_events` PK in SQLite checked inside the same transaction as job writes).

---

## 7. Key Architecture Decision Records (ADRs)

### ADR-1: Split Fetcher to Go, Keep API + AI + DB in Python
- **Why:** High-concurrency outbound HTTP fan-out, custom socket-level SSRF guards (`net.Dialer.Control` + `netip.Addr.Unmap()`), per-host rate limiting, and worker pools are Go's strongest suit and highest-ROI learning boundary for Backend SWE II roles. Scoring, regexes, embeddings, Gmail OAuth, and Gemini tailoring iterate fastest in Python.
- **Anti-goal:** We did **not** split the 8 CRUD routers (`analytics`, `applications`, `companies`, `config`, `contacts`, `jobs`, `profile`, `sourcing`) into 8 micro-APIs — that would add network hops and boilerplate with zero benefit.

### ADR-2: Single-Writer SQLite (No Shared Mutable DB Across Languages)
- **Why:** Letting both Go and Python write to the same SQLite WAL file invites lock thrashing and corruption risks. Keeping Go **100% stateless** (zero DB drivers) gives strict ownership today while preserving the option to migrate to PostgreSQL in Phase 3.

### ADR-3: Redpanda over Apache Kafka (KRaft) & NATS JetStream
- **Why:** Redpanda speaks the **exact Kafka wire protocol** (`franz-go` and `confluent-kafka` work identically against real Kafka in interviews/production) while running in a single lightweight container (`mem_limit: 1024m` + Console `256m`) inside a `4 GB` WSL2 budget on Windows — far lighter than JVM Kafka.

### ADR-4: Transactional Outbox + Manual Offset Commits
- **Why:** Writing to SQLite and Kafka directly is a classic **dual-write bug** (if Kafka is down, DB state and events diverge). `outbox_events` records intent inside SQLite first; `OutboxRelay` publishes with `acks=all` + `enable.idempotence=True` and tracks `attempts`/`last_error`. Both Go (`DisableAutoCommit`) and Python (`enable.auto.commit=False`) commit offsets **only after** downstream persistence succeeds.

### ADR-5: 1 Message per Target + 14-Worker Concurrent Consumer
- **Why:** Packing all 269 ATS boards into 1 Kafka message hit `MESSAGE_TOO_LARGE` (`3.73 MB`), sent all work to a single partition, and forced full-batch replays on any single error. Switching to **1 message per target** + `gzip` + `10 MB` limits + **14 concurrent goroutines** with **contiguous error-free prefix commits per partition** spreads load across all 3 partitions and isolates failures to individual boards.

### ADR-6: No Silent Fallback to Python in `go_http` / `go_kafka` Modes
- **Why:** `sync_dispatcher.py` hardcodes `fallback=None` with no environment-variable override. Silent fallback hides real misconfigurations (e.g., stopped Go binary or down Redpanda) and tricks developers into thinking Go/Kafka handled a run when Python quietly covered for it.

### ADR-7: SSE (`GET /api/events`) with Automatic Polling Fallback
- **Why:** `EventSource` pushes state snapshots in real time without idle HTTP polling spam, and Vite proxies `/api` seamlessly. If SSE drops, `SyncContext.tsx` automatically falls back to polling until `EventSource` reconnects.

### ADR-8: JSON Schema Draft-2020-12 First (Defer Protobuf)
- **Why:** Human-readable JSON makes Redpanda Console debugging and learning dramatically faster in Phase 2. Strong schema discipline is already enforced (`DisallowUnknownFields()` in Go, Pydantic `model_validate()` in Python, 5 exported schemas in `contracts/v1/`). Protobuf (`buf`) stays pinned in Phase 3.

---

## 8. Real Production Bugs Caught by Live Testing

Every one of these bugs only surfaced by running real end-to-end tests against live feeds and Redpanda — great talking points for systems interviews:

| Bug Found | Root Cause | Fix |
|---|---|---|
| `greenhouse:figma` `work_mode` mismatch (`66/152`) | Go used naive substring matching (`strings.Contains(hay, "remote")`), matching `"remote debugging"` / `"remote procedure"` | Ported Python's full RE2-safe regex precedence rules to `internal/ats/ats.go` → **`152/152`** parity (`0`-byte JD length delta) |
| Kafka `MESSAGE_TOO_LARGE` (`3.73 MB` / `1.02 MB`) | All 269 ATS boards stuffed into 1 message; Redpanda default broker + topic limit was `1 MB` | 1 msg/target fan-out, `gzip` compression, `10 MB` `kafka_batch_max_bytes` + topic `max.message.bytes`, compact DLQ summary on oversized result |
| Sequential Kafka consumer bottleneck | `kafkaworker` looped `for !iter.Done()` 1 record at a time (effective concurrency = `1`) | Added 14-worker semaphore pool with contiguous error-free prefix offset commits per partition |
| `ashby · OpenAI` `unexpected end of JSON input` | Live OpenAI Ashby JSON is **`15.17 MB`**, silently truncated by Go's `12 MB` `MaxBodyBytes` cap | Raised `MaxBodyBytes` to `32 MB` (`ats.go`) |
| `eightfold_pcsx · Eightfold.ai` unmarshal error | JSON returned numeric `displayJobId`, while Go struct expected `string` | Switched `ATSJobID` and `DisplayJobID` to `json.RawMessage` with safe quote-trimming |
| Fake `GoWireCo` 404s & `ExampleEnt` rows in live DB | Test files set `os.environ["DATABASE_URL"]` *after* another test file already imported `app.database.engine` | Switched phase test suites to isolated in-memory `StaticPool` SQLite engines + cleaned leaked rows |
| Misleading UI counters & trailing logs after `Completed` | 200-entry ring buffer evicted non-Kafka steps, double-logged `fetch.events`, ignored `kafka_stats` in summary, and Python finished before Kafka drained | 1,000-row cap, single-logged `jobs.raw`, unbounded `kafka_stats`, filterable detailed log drawer, 6-stage checklist strip, and Scatter-Gather Barrier |

---

## 9. Honest Trade-Offs: `python` vs `go_http` vs `go_kafka`

| Mode | Local Latency | Operational Cost | What You Gain |
|---|---|---|---|
| **`python`** (manual rollback) | Baseline | Zero (no Go, no Docker) | Simplest setup if you start FastAPI yourself |
| **`go_http`** | **Fastest** (full 14-goroutine Go pool, zero broker hop) | Low (1 local Go binary) | Real Go concurrency, socket-level SSRF guard, clean service split |
| **`go_kafka`** | Slightly higher local overhead (JSON + Redpanda disk + per-msg outbox relay) | Medium (Docker Desktop + `~1.2 GB` RAM) | Durability, crash recovery, replayability, DLQ isolation, partition fan-out, real Kafka mastery |

> **Key takeaway:** Kafka does **not** reduce single-laptop latency compared to direct HTTP — it buys **durability, decoupling, fault isolation, and horizontal scalability across machines**.

---

## 10. Non-Negotiable Invariants Preserved

- **Manual on-demand sync only** — zero background CRON.
- **Zero scraping** of LinkedIn, Naukri, Indeed, Instahyre, Wellfound, or Cutshort; never poll `*.myworkdayjobs.com` directly.
- **`NEVER_FETCH_HOSTS` + per-hop SSRF validation** (`safe_http_get()` in Python; `net.Dialer.Control` + `netip.Addr.Unmap()` + `CheckRedirect` in Go).
- **`DomainCooldown` + Eightfold `2.5–4.5s` per-host jitter** (enforced in both Python and Go; slept *before* acquiring global slot in Go).
- **Gemini `<=11 RPM` (`>=5.2s` gap)** enforced everywhere including `tailoring.py`, with 429 cooldown tripping.
- **`<300`-char `no_jd_skip`, Go Track segregation, and SerpApi precedence** untouched.
- **Local-only bindings (`127.0.0.1`)** for Vite (`:5173`), FastAPI (`:8000`), Go (`:8090`), Redpanda (`:19092`), and Console (`:8080`).

---

## 11. Parity vs `main` (`efaf492`)

| Surface | v1 (`main`) | v2 (current `main`) | Removed |
|---|---:|---:|---:|
| FastAPI routers | `8` | `8` | `0` |
| API route decorators | `106` | `118` (incl. `GET /api/events` & `/sourcing/coverage*`) | `0` |
| SQLite tables | `17` | `19` (+`outbox_events`, `processed_events`) | `0` |
| Chrome extension (`extension/`) | Absent | Absent | Already removed before `efaf492` |

All original functionality is retained; the only intentional behavior differences are Phase 0.1–0.4 bug fixes (rate-limit, SSRF, cooldown, ETag, and Stage 3 AI re-entry fixes) and fail-loud `go_kafka` default (`fallback=None` hardcoded; zero silent Python fallback in `go_http`/`go_kafka`).

---

## 12. Pinned Phase 3 Roadmap (Not Yet Started)

Deliberately kept out of scope for v2 so the system stays clean and reviewable:
- **PostgreSQL + Alembic** (local Docker or managed free tier) + `SELECT ... FOR UPDATE SKIP LOCKED` outbox relay.
- **Standalone slow-consumer AI worker** (`ai.verify.requested` / `ai.verify.completed`, `max.poll.records=1`, enforces Gemini `<=11 RPM`).
- **Protobuf (`buf`)** replacing JSON contracts with strict breaking-change checks.
- **OpenTelemetry `traceparent` propagation + Prometheus `/metrics`** (consumer lag, per-host latency, 429 rates).

### Explicit Anti-Goals
- No Kubernetes / Helm / service mesh for a single-user local app.
- No splitting CRUD routers into separate microservices.
- No migrating away from SQLite until multi-writer concurrency is actually needed.
