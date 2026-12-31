"""Regression tests for RoleSignal v2 audit remediations (U-02 through U-24)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import importlib
import json
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import config as app_config
from app.contracts import FetchBatchResult
from app.database import get_session
from app.main import app
from app.models import Application, Company, Job, OutboxEvent, ProcessedEvent, Profile, ResumeVariant, TimelineEvent
from app.routers import config as config_router
from app.routers import sourcing as sourcing_router
from app.services import ats_sync, ingestion, jd_enricher, kafka_events, on_demand_sync, scoring, sync_dispatcher, tailoring
from app.services.http_utils import is_blocked_board_host
from app.services.kafka_consumer import KafkaResultProcessor, apply_fetch_batch_result
from app.services.kafka_events import MAX_DLQ_RAW_BYTES, TOPIC_JOBS_DLQ, TOPIC_JOBS_RAW, TOPIC_SYNC_REQUESTED
from app.services.task_manager import TaskBusyError, TaskManager


def _make_engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(eng)
    return eng


def _client_for(eng) -> TestClient:
    def _override():
        with Session(eng) as s:
            yield s

    app.dependency_overrides[get_session] = _override
    return TestClient(app)


class _BatchFakeProducer:
    def __init__(self, fail_indices: set[int] | None = None) -> None:
        self.messages: list[tuple[str, str, bytes]] = []
        self.batch_calls = 0
        self.fail_indices = fail_indices or set()

    def publish(self, topic: str, key: str, value: bytes) -> None:
        self.messages.append((topic, key, value))

    def publish_batch(self, messages: list[tuple[str, str, bytes]]) -> list[str | None]:
        self.batch_calls += 1
        errs: list[str | None] = []
        for idx, msg in enumerate(messages):
            if idx in self.fail_indices:
                errs.append("simulated broker error")
            else:
                self.messages.append(msg)
                errs.append(None)
        return errs


def test_u02_chrome_extension_origin_regex(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ALLOWED_EXTENSION_ID", raising=False)
    importlib.reload(app_config)
    assert app_config.CHROME_EXTENSION_ORIGIN_REGEX is None

    monkeypatch.setenv("ALLOWED_EXTENSION_ID", "not-a-valid-id")
    importlib.reload(app_config)
    assert app_config.CHROME_EXTENSION_ORIGIN_REGEX is None

    valid_id = "a" * 32
    monkeypatch.setenv("ALLOWED_EXTENSION_ID", valid_id)
    importlib.reload(app_config)
    assert app_config.CHROME_EXTENSION_ORIGIN_REGEX == rf"^chrome-extension://{valid_id}$"

    monkeypatch.delenv("ALLOWED_EXTENSION_ID", raising=False)
    importlib.reload(app_config)


def test_u10_trailing_dot_blocked_hosts_and_ssrf() -> None:
    assert is_blocked_board_host("https://linkedin.com./jobs/view/123") is True
    assert is_blocked_board_host("https://www.linkedin.com./jobs/view/123") is True
    assert is_blocked_board_host("https://acme.wd5.myworkdayjobs.com./en-US/jobs/1") is True
    assert is_blocked_board_host("https://boards.greenhouse.io/acme/jobs/1") is False

    with pytest.raises(ValueError):
        ingestion.ensure_public_http_url("https://localhost./secret")
    with pytest.raises(ValueError):
        ingestion.ensure_public_http_url("https://./foo")


def test_u04_partial_feed_guard_and_soft_404_footer_filtering() -> None:
    eng = _make_engine()
    with Session(eng) as s:
        co = Company(name="BigBoard", ats_type="greenhouse", board_slug="bigboard", is_watchlisted=True)
        s.add(co)
        s.commit()
        s.refresh(co)
        for i in range(6):
            s.add(Job(
                company_id=co.id,
                company_name="BigBoard",
                title=f"Backend Engineer {i}",
                canonical_url=f"https://boards.greenhouse.io/bigboard/jobs/{i}",
                dedup_hash=f"bb-{i}",
                source="ats_sync",
                external_id=str(i),
                is_active=True,
                missed_sync_count=1,
            ))
        s.commit()

        # Truncated feed (2 fetched < 0.5 * 6 active tracked) MUST skip expiry.
        batch = {
            "status": "ok",
            "rows": [
                {"external_id": "0", "title": "Backend Engineer 0", "location": "Bengaluru", "url": "https://boards.greenhouse.io/bigboard/jobs/0", "apply_url": "https://boards.greenhouse.io/bigboard/jobs/0", "jd_raw": "Python APIs", "salary_text": "", "work_mode": "hybrid", "date_posted": None},
                {"external_id": "1", "title": "Backend Engineer 1", "location": "Bengaluru", "url": "https://boards.greenhouse.io/bigboard/jobs/1", "apply_url": "https://boards.greenhouse.io/bigboard/jobs/1", "jd_raw": "Python APIs", "salary_text": "", "work_mode": "hybrid", "date_posted": None},
            ],
            "pre_filtered": 0,
            "duration_ms": 10,
        }
        res = ats_sync.apply_company_board_batch(s, co, batch)
        assert res["expired"] == 0
        assert "partial feed" in (res.get("feed_diff_note") or "").lower()
        active_left = s.exec(select(Job).where(Job.company_id == co.id, Job.is_active == True)).all()  # noqa: E712
        assert len(active_left) == 6

    # Soft-404: boilerplate in footer/nav/script/style must NOT close live page
    live_html = """
    <html>
      <head><title>Senior Backend Engineer - Acme</title></head>
      <body>
        <nav>If this job has expired, visit our careers home.</nav>
        <script>const msg = "no longer accepting applications";</script>
        <style>/* this position is closed */</style>
        <main><h1>Senior Backend Engineer</h1><p>Build Node.js APIs in Bengaluru.</p></main>
        <footer>Once the position has been filled it is removed automatically.</footer>
      </body>
    </html>
    """
    assert jd_enricher._detect_closed_listing_phrase(live_html) is None

    closed_html = "<html><head><title>Job Closed</title></head><body><main><h1>This position is closed</h1></main></body></html>"
    assert jd_enricher._detect_closed_listing_phrase(closed_html) == "this position is closed"


def test_u16_yoe_preferred_skip_est25_no_bonus_and_tailoring_fallback() -> None:
    jd_pref = (
        "Requirements:\n"
        "- 4+ years of software engineering experience building backend services.\n"
        "- 7+ years experience with Kubernetes is preferred and a bonus.\n"
        "- 8+ years in Go is nice-to-have.\n"
    )
    assert scoring.extract_min_yoe(jd_pref, "Backend Engineer") == 4

    jd_only_pref = "Qualifications:\n- Ideally 6+ years of Python experience."
    assert scoring.extract_min_yoe(jd_only_pref, "Backend Engineer") is None

    profile = Profile(
        id=1,
        full_name="Dev One",
        current_title="SWE II",
        years_experience=4.0,
        target_roles_json='["Backend Engineer"]',
        skills_json='["Python", "FastAPI", "PostgreSQL"]',
        preferred_locations_json='["Bengaluru"]',
    )
    jd_full = "Requirements:\n- 4+ years of backend software engineering experience with Python, FastAPI, PostgreSQL."
    _, d_true = scoring.score_job(
        profile, company_name="Acme", title="Backend Engineer", location="Bengaluru",
        jd_raw=jd_full, salary_text="", company_type="established_product", est_25l_plus=True,
    )
    _, d_false = scoring.score_job(
        profile, company_name="Acme", title="Backend Engineer", location="Bengaluru",
        jd_raw=jd_full, salary_text="", company_type="established_product", est_25l_plus=False,
    )
    assert d_true["acceptance_score"] == d_false["acceptance_score"]
    assert d_true["est_25l_plus"] is True
    assert d_false["est_25l_plus"] is False

    # Tailoring fallback derives focus skills from profile.skills_json (never hardcoded Node.js/TS)
    job = Job(company_name="Acme", title="Systems Engineer", canonical_url="https://acme.test/1", dedup_hash="t1", jd_raw="Build scalable services.")
    pack_prof = tailoring.generate_tailoring_pack(job, profile, [])
    assert pack_prof["mode"] == "template"
    assert "Python" in pack_prof["tailored_summary"]
    assert "Node.js" not in pack_prof["tailored_summary"]

    empty_prof = Profile(id=2, skills_json="[]")
    pack_empty = tailoring.generate_tailoring_pack(job, empty_prof, [])
    assert pack_empty["mode"] == "template"
    assert "backend systems and production reliability" in pack_empty["tailored_summary"]
    assert "Node.js" not in pack_empty["tailored_summary"]


def test_u07b_dlq_256k_cap_and_barrier_credit() -> None:
    prod = _BatchFakeProducer()
    tm = TaskManager()
    tm.start_task(kind="on_demand_sync", title="SG", worker=lambda _ctx: __import__("time").sleep(0.5))
    tm.begin_kafka_run("run-dlq", expected=1)

    big_bad = json.dumps({
        "run_id": "run-dlq",
        "command_id": "cmd-dlq-1",
        "source_name": "greenhouse",
        "company_name": "BigBadCo",
        "status": "INVALID_STATUS",
        "blob": "x" * (MAX_DLQ_RAW_BYTES + 50000),
    }).encode("utf-8")

    eng = _make_engine()
    proc = KafkaResultProcessor(session_factory=lambda: Session(eng), dlq_producer=prod, task_mgr=tm)
    assert proc.handle_message(topic=TOPIC_JOBS_RAW, key="bigbad", value=big_bad) is True
    assert len(prod.messages) == 1
    assert prod.messages[0][0] == TOPIC_JOBS_DLQ
    dlq_env = json.loads(prod.messages[0][2].decode("utf-8"))
    assert dlq_env["original_size_bytes"] == len(big_bad)
    assert dlq_env["sha256"] == hashlib.sha256(big_bad).hexdigest()
    assert dlq_env["truncated"] is True
    assert len(dlq_env["raw_payload"].encode("utf-8")) <= MAX_DLQ_RAW_BYTES

    prog = tm.get_kafka_progress("run-dlq")
    assert prog["done"] == 1
    assert prog["stats"]["errors"] == 1
    tm.request_cancel()


def test_u08_atomic_processed_event_and_u09_outbox_relay() -> None:
    eng = _make_engine()
    with Session(eng) as s:
        s.add(Company(name="AtomicCo", ats_type="greenhouse", board_slug="atomicco", is_watchlisted=True))
        s.commit()

        res = FetchBatchResult(
            command_id="cmd-at-1",
            run_id="run-at",
            target_type="ats_board",
            source_name="greenhouse",
            company_name="AtomicCo",
            host="boards-api.greenhouse.io",
            status="ok",
        )

        # Simulate crash after apply_fetch_batch_result (commit=False) -> neither domain update nor ProcessedEvent commits!
        def _apply_then_fail(sess: Session, r: FetchBatchResult) -> None:
            apply_fetch_batch_result(sess, r)
            raise RuntimeError("crash before commit")

        with pytest.raises(RuntimeError):
            kafka_events.ingest_raw_result_idempotent(
                s,
                raw_key="atomicco",
                raw_value=res.model_dump_json().encode("utf-8"),
                apply_result=_apply_then_fail,
            )
        s.rollback()
        assert s.get(ProcessedEvent, f"{TOPIC_JOBS_RAW}:run-at:cmd-at-1") is None
        co = s.exec(select(Company).where(Company.name == "AtomicCo")).first()
        assert co is not None and co.last_synced_at is None

        # OutboxRelay: expire stale pending (>900s), scope by event_ids, single batch flush
        stale_ev = kafka_events.enqueue_outbox_event(
            s, topic=TOPIC_SYNC_REQUESTED, partition_key="k0", payload={"old": True}, event_id="ev-stale"
        )
        stale_ev.created_at = datetime.now(timezone.utc) - timedelta(seconds=1000)
        s.add(stale_ev)
        other_ev = kafka_events.enqueue_outbox_event(
            s, topic=TOPIC_SYNC_REQUESTED, partition_key="k1", payload={"other": True}, event_id="ev-other"
        )
        ev1 = kafka_events.enqueue_outbox_event(
            s, topic=TOPIC_SYNC_REQUESTED, partition_key="k2", payload={"cur": 1}, event_id="ev-cur-1"
        )
        ev2 = kafka_events.enqueue_outbox_event(
            s, topic=TOPIC_SYNC_REQUESTED, partition_key="k3", payload={"cur": 2}, event_id="ev-cur-2"
        )
        s.commit()

        prod = _BatchFakeProducer(fail_indices={1})
        stats = kafka_events.OutboxRelay(prod).flush_pending(s, event_ids=[ev1.id, ev2.id])
        assert prod.batch_calls == 1
        assert stats["expired"] == 1
        assert stats["published_event_ids"] == [ev1.id]
        assert stats["failed_event_ids"] == [ev2.id]
        s.refresh(stale_ev)
        s.refresh(other_ev)
        assert stale_ev.status == "expired"
        assert other_ev.status == "pending"  # untouched because outside event_ids


def test_u19_task_manager_guards_and_error_code_mapping() -> None:
    tm = TaskManager()
    tm.start_task(kind="sync", title="Active", worker=lambda _ctx: __import__("time").sleep(0.3))
    # active_run == "" MUST ignore stale Kafka messages
    tm.record_kafka_ingest(
        {"stage": "kafka_ingest", "label": "stale"},
        run_id="run-stale",
        command_id="cmd-stale",
        fetched=5,
        increment_done=True,
    )
    snap = tm.request_cancel()
    assert snap["kafka_stats"]["fetched"] == 0
    assert snap["kafka_stats"] is not tm._state["kafka_stats"]  # copied!
    snap_clear = tm.clear_finished()
    assert snap_clear["kafka_stats"] is not tm._state["kafka_stats"]

    # Stream slot lock guard prevents concurrent runs
    tm2 = TaskManager()
    slot = tm2.acquire_stream_slot(kind="on_demand_sync_stream", title="Stream")
    with pytest.raises(TaskBusyError):
        tm2.acquire_stream_slot(kind="on_demand_sync", title="Other")
    tm2.release_stream_slot(slot)
    assert tm2.is_running() is False

    # Error code mapping preservation
    s_base = {"id": 1, "name": "Co", "ats_type": "greenhouse", "board_slug": "co"}
    for etype, exp_health, exp_http in (
        ("slug_404", "slug_404", 404),
        ("rate_limited_429", "rate_limited_429", 429),
        ("blocked_403", "blocked_403", 403),
        ("parse_error", "parse_error", None),
    ):
        r = FetchBatchResult(command_id="c", run_id="r", target_type="ats_board", source_name="greenhouse", company_name="Co", host="h", status="error", error_type=etype)
        b = sync_dispatcher.result_to_ats_batch(s_base, r)
        assert b["err_health"] == exp_health and b["http_status"] == exp_http

    r_to = FetchBatchResult(command_id="c", run_id="r", target_type="ats_board", source_name="greenhouse", company_name="Co", host="h", status="error", error="context deadline exceeded (timeout)")
    assert sync_dispatcher.result_to_ats_batch(s_base, r_to)["err_health"] == "timeout_error"
    r_dns = FetchBatchResult(command_id="c", run_id="r", target_type="ats_board", source_name="greenhouse", company_name="Co", host="h", status="error", error="lookup x: no such host")
    assert sync_dispatcher.result_to_ats_batch(s_base, r_dns)["err_health"] == "dns_error"


def test_u22_prune_undated_45d_grace() -> None:
    eng = _make_engine()
    now = datetime.now(timezone.utc)
    with Session(eng) as s:
        # Undated aggregator discovered 30d ago MUST survive 45d grace window
        s.add(Job(company_name="KeepCo", title="BE", canonical_url="https://k.test/1", dedup_hash="k1", primary_apply_kind="aggregator", date_posted=None, discovered_at=now - timedelta(days=30), status="discovered", is_active=True))
        # Undated aggregator discovered 50d ago MUST be pruned
        s.add(Job(company_name="DropUndated", title="BE", canonical_url="https://k.test/2", dedup_hash="k2", primary_apply_kind="aggregator", date_posted=None, discovered_at=now - timedelta(days=50), status="discovered", is_active=True))
        # Dated aggregator posted 25d ago and discovered 25d ago MUST be pruned at max_age_days=21
        s.add(Job(company_name="DropDated", title="BE", canonical_url="https://k.test/3", dedup_hash="k3", primary_apply_kind="aggregator", date_posted=now - timedelta(days=25), discovered_at=now - timedelta(days=25), status="discovered", is_active=True))
        s.commit()

        res = on_demand_sync.prune_stale_jobs(s, max_age_days=21)
        assert res["deleted_old"] == 2
        remaining = {j.company_name for j in s.exec(select(Job)).all()}
        assert remaining == {"KeepCo"}


def test_u20_bulk_apply_u05_analytics_funnel_and_u24_gmail_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    eng = _make_engine()
    now = datetime.now(timezone.utc)
    long_jd = "Build scalable Python and FastAPI microservices on AWS with PostgreSQL and Redis. " * 6
    with Session(eng) as s:
        rv = ResumeVariant(name="Backend Main", file_name="backend.pdf", is_default=True)
        s.add(rv)
        s.flush()
        rv_id = rv.id
        j1 = Job(company_name="Apply1", title="BE 1", canonical_url="https://a.test/1", dedup_hash="a1", status="discovered", company_type="gcc", match_score=80, jd_raw=long_jd)
        j2 = Job(company_name="Apply2", title="BE 2", canonical_url="https://a.test/2", dedup_hash="a2", status="shortlisted", company_type="established_product", match_score=75, jd_raw=long_jd)
        j_app = Job(company_name="Already", title="BE 3", canonical_url="https://a.test/3", dedup_hash="a3", status="applied", applied_at=now - timedelta(days=2))
        j_int = Job(company_name="IntCo", title="BE 4", canonical_url="https://a.test/4", dedup_hash="a4", status="interview", applied_at=now - timedelta(days=10))
        j_stub = Job(company_name="StubCo", title="BE 5", canonical_url="https://a.test/5", dedup_hash="a5", status="discovered", company_type="gcc", match_score=80, jd_raw="Short stub")
        s.add_all([j1, j2, j_app, j_int, j_stub])
        s.commit()
        for j in (j1, j2, j_app, j_int, j_stub):
            s.refresh(j)
        j1_id, j2_id, j_app_id = j1.id, j2.id, j_app.id

    client = _client_for(eng)
    try:
        # Analytics before bulk-apply: j_stub (<300c) and j2 (shortlisted) excluded from recommended_count!
        an = client.get("/api/analytics").json()
        assert an["recommended_count"] == 1
        assert an["applied_7d"] == 1
        assert an["active_interviews"] == 1
        assert an["funnel"] == {
            "discovered": 2,
            "shortlisted": 1,
            "referral_requested": 0,
            "applied": 2,
            "callback": 1,
            "interview": 1,
            "offer": 0,
        }

        # Bulk-apply j1, j2, already-applied j_app, and nonexistent 99999
        ba = client.post(
            "/api/jobs/bulk-apply",
            json={"job_ids": [j1_id, j2_id, j_app_id, 99999], "resume_id": rv_id, "follow_up_date": "2027-01-10", "notes": "Applied batch"},
        )
        assert ba.status_code == 200
        assert ba.json() == {"updated": 2, "failed": [99999], "skipped": [j_app_id]}
        with Session(eng) as s:
            app1 = s.exec(select(Application).where(Application.job_id == j1_id)).first()
            assert app1 is not None and app1.resume_snapshot_name == "backend.pdf" and app1.notes == "Applied batch"
            ev1 = s.exec(select(TimelineEvent).where(TimelineEvent.job_id == j1_id, TimelineEvent.event_type == "applied")).first()
            assert ev1 is not None

        # U-24 Gmail OAuth duplicate guard
        monkeypatch.setattr(config_router, "get_gmail_status", lambda _s: {"packages_installed": True, "credentials_present": True})
        monkeypatch.setattr(config_router, "_gmail_oauth_running", True)
        g_resp = client.post("/api/config/gmail/connect")
        assert g_resp.status_code == 409
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_u11_sse_events_scoped_snapshots(monkeypatch: pytest.MonkeyPatch) -> None:
    sync_tm = TaskManager()
    gem_tm = TaskManager()
    monkeypatch.setattr(sourcing_router, "task_manager", sync_tm)
    monkeypatch.setattr(sourcing_router, "gemini_task_manager", gem_tm)

    # First emit -> task_snapshot; then mutate sync only -> sync_snapshot; then gemini only -> gemini_snapshot; then keepalive.
    orig_sleep = asyncio.sleep
    tick = [0]

    async def _fake_sleep(_s: float) -> None:
        tick[0] += 1
        if tick[0] == 1:
            sync_tm.acquire_stream_slot(kind="sync", title="S1")
        elif tick[0] == 2:
            gem_tm.acquire_stream_slot(kind="verify_ai", title="G1")
        await orig_sleep(0)

    monkeypatch.setattr(sourcing_router.asyncio, "sleep", _fake_sleep)
    with TestClient(app) as client:
        with client.stream("GET", "/api/events?max_events=4&interval_secs=0.05") as resp:
            assert resp.status_code == 200
            body = "".join(resp.iter_text())

    assert body.startswith("retry: 3000\n\n")
    assert "event: task_snapshot" in body
    assert "event: sync_snapshot" in body
    assert "event: gemini_snapshot" in body
    assert ": keepalive" in body


def test_u09_go_http_result_length_and_command_id_check(monkeypatch: pytest.MonkeyPatch) -> None:
    eng = _make_engine()
    with Session(eng) as s:
        s.add_all([
            Company(name="OneCo", ats_type="greenhouse", board_slug="oneco", is_watchlisted=True),
            Company(name="TwoCo", ats_type="greenhouse", board_slug="twoco", is_watchlisted=True),
        ])
        s.commit()

        class _ShortDispatcher:
            def fetch_batch(self, req):
                return [
                    FetchBatchResult(
                        command_id=req.targets[0].command_id,
                        run_id=req.run_id,
                        target_type="ats_board",
                        source_name="greenhouse",
                        company_name="OneCo",
                        host="boards-api.greenhouse.io",
                        status="ok",
                    )
                ]

        monkeypatch.setattr(on_demand_sync, "get_fetch_backend", lambda: "go_http")
        monkeypatch.setattr(on_demand_sync, "build_sync_dispatcher", lambda *_a, **_k: _ShortDispatcher())
        events = list(
            on_demand_sync.iter_on_demand_sync_events(
                s,
                include_ats=True,
                include_enterprise=False,
                include_enrich=False,
                include_queries=False,
                include_gmail=False,
                include_ai_verify=False,
                prune_stale=False,
            )
        )
        ats_steps = [e for e in events if e.get("type") == "step_done" and e.get("stage") == "fetch_ats"]
        assert len(ats_steps) == 2
        assert all(st["status"] == "error" and "Expected 2 ATS results, got 1" in (st.get("error") or "") for st in ats_steps)

