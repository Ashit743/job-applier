"""Offline tests for Phase 2 background Kafka consumer and all 52 enterprise portal Go targets."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select
from sqlalchemy.pool import StaticPool

from app.contracts import FetchBatchResult, FetchHealthEvent, RawPosting
from app.models import Company, ProcessedEvent
from app.services.enterprise_sync import get_enterprise_portals
from app.services.kafka_consumer import KafkaResultProcessor, apply_fetch_batch_result
from app.services.kafka_events import TOPIC_FETCH_EVENTS, TOPIC_JOBS_DLQ, TOPIC_JOBS_RAW
from app.services.sync_dispatcher import enterprise_portals_to_request
from app.services.task_manager import TaskManager


class _FakeProducer:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str, dict[str, Any]]] = []

    def publish(self, topic: str, key: str, value: bytes) -> None:
        self.messages.append((topic, key, json.loads(value.decode("utf-8"))))


def _make_engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    return eng


def test_enterprise_portals_all_52_map_cleanly_to_fetch_targets() -> None:
    portals = get_enterprise_portals()
    assert len(portals) == 52

    req = enterprise_portals_to_request(
        "run-ent-52",
        portals,
        {"paypal.eightfold.ai": "cooldown"},
        sitemap_cache={"https://jobs.intuit.com/sitemap.xml": {"etag": "W/\"abc\"", "last_modified": "Mon"}},
        known_urls={
            "https://jobs.intuit.com/job/123",
            "https://unrelated.example.com/job/999",
        },
    )
    assert len(req.targets) == 52
    by_key_company = {(t.source_name, t.company_name): t for t in req.targets}

    assert by_key_company[("amazon_jobs", "Amazon")].url == "https://www.amazon.jobs"
    assert by_key_company[("atlassian_careers", "Atlassian")].url.endswith("/listings")
    assert by_key_company[("rippling_ats", "RSA Security")].slug == "rsa-security"
    assert by_key_company[("eightfold_pcsx", "Qualitrol")].domain == "ralliant.com"
    assert by_key_company[("phenom_official", "Mastercard")].domain == "country:India"
    assert by_key_company[("phenom_official", "HPE")].domain == "country:India"
    assert by_key_company[("phenom_official", "Philips")].domain == "country:India"
    assert by_key_company[("phenom_official", "athenahealth")].domain == "country:India"
    assert by_key_company[("phenom_official", "Cisco")].domain == ""
    assert by_key_company[("oracle_cloud", "JPMorgan Chase")].slug == "CX_1001"
    assert by_key_company[("oracle_cloud", "Tejas Networks")].slug == "TejasNetworks"

    intuit = by_key_company[("sitemap_jsonld", "Intuit")]
    assert intuit.target_type == "sitemap_jsonld"
    assert intuit.etag == 'W/"abc"'
    assert intuit.known_urls == ["https://jobs.intuit.com/job/123"]  # host-filtered!

    # Every non-sitemap target has the required routing metadata populated.
    for t in req.targets:
        if t.source_name in ("rippling_ats", "oracle_cloud"):
            assert t.slug
        elif t.source_name == "eightfold_pcsx":
            assert t.url and t.domain
        else:
            assert t.url


def test_kafka_result_processor_commits_only_on_safe_outcomes() -> None:
    eng = _make_engine()
    dlq = _FakeProducer()
    tm = TaskManager()

    # Seed one watched company for the apply_fetch_batch_result happy path.
    with Session(eng) as s:
        s.add(Company(name="AcmeGo", ats_type="greenhouse", board_slug="acmego", is_watchlisted=True))
        s.commit()

    valid_res = FetchBatchResult(
        command_id="cmd-1",
        run_id="run-1",
        target_type="ats_board",
        source_name="greenhouse",
        company_name="AcmeGo",
        host="boards-api.greenhouse.io",
        status="ok",
        raw_fetched=1,
        postings=[
            RawPosting(
                command_id="cmd-1",
                source_name="greenhouse",
                external_id="g-1",
                company_name="AcmeGo",
                title="Senior Backend Engineer",
                location="Bengaluru, India",
                work_mode="hybrid",
                apply_url="https://boards.greenhouse.io/acmego/jobs/1",
                source_url="https://boards.greenhouse.io/acmego/jobs/1",
                jd_raw="Distributed Python and Go backend services with PostgreSQL and Kafka.",
                ats_type="greenhouse",
            )
        ],
    )
    raw_bytes = valid_res.model_dump_json().encode("utf-8")

    # 1) DB/apply failure -> MUST return False (withhold Kafka offset commit!)
    def _boom(_s: Session, _r: FetchBatchResult) -> None:
        raise RuntimeError("transient SQLite busy")

    failing_proc = KafkaResultProcessor(
        session_factory=lambda: Session(eng),
        dlq_producer=dlq,
        apply_result=_boom,
        task_mgr=tm,
    )
    assert failing_proc.handle_message(topic=TOPIC_JOBS_RAW, key="acmego", value=raw_bytes) is False

    # 2) Valid message processed -> returns True + records ProcessedEvent
    proc = KafkaResultProcessor(
        session_factory=lambda: Session(eng),
        dlq_producer=dlq,
        apply_result=apply_fetch_batch_result,
        task_mgr=tm,
    )
    assert proc.handle_message(topic=TOPIC_JOBS_RAW, key="acmego", value=raw_bytes) is True
    # 3) Duplicate delivery -> still returns True and keeps single ProcessedEvent row
    assert proc.handle_message(topic=TOPIC_JOBS_RAW, key="acmego", value=raw_bytes) is True
    with Session(eng) as s:
        rows = s.exec(select(ProcessedEvent)).all()
        assert len(rows) == 1

    # 4) Poison message -> routed to jobs.dlq and returns True (advance offset!)
    assert proc.handle_message(topic=TOPIC_JOBS_RAW, key="bad", value=b"{not-json") is True
    assert len(dlq.messages) == 1
    assert dlq.messages[0][0] == TOPIC_JOBS_DLQ

    # 5) Valid fetch.events health message -> returns True and does NOT duplicate into task_manager.logs
    tm.start_task(kind="on_demand_sync", title="t", worker=lambda _ctx: {})
    assert proc.handle_message(topic=TOPIC_JOBS_RAW, key="acmego", value=raw_bytes) is True  # dup
    logs_before = len(tm.get_snapshot()["logs"])
    evt = FetchHealthEvent(
        event_id="evt-1",
        run_id="run-1",
        command_id="cmd-1",
        stage="ats_board",
        host="boards-api.greenhouse.io",
        label="AcmeGo",
        status="ok",
        fetched=1,
        duration_ms=42,
        occurred_at=datetime.now(timezone.utc),
    )
    assert proc.handle_message(
        topic=TOPIC_FETCH_EVENTS,
        key="run-1",
        value=evt.model_dump_json().encode("utf-8"),
    ) is True
    assert len(tm.get_snapshot()["logs"]) == logs_before


def test_lifespan_skips_kafka_consumer_when_python_mode(monkeypatch) -> None:
    monkeypatch.setenv("FETCH_BACKEND", "python")
    monkeypatch.delenv("KAFKA_BROKERS", raising=False)
    import app.main as main_mod

    monkeypatch.setattr(main_mod, "init_db", lambda: None)
    monkeypatch.setattr(main_mod, "ensure_baseline_rows", lambda _s: None)
    monkeypatch.setattr(main_mod, "ensure_default_saved_queries", lambda _s: None)
    monkeypatch.setattr(main_mod, "sync_runtime_overrides", lambda _s: None)
    monkeypatch.setattr(main_mod, "warmup_gmail_session", lambda _s: None)
    monkeypatch.setattr(main_mod, "checkpoint_sqlite_wal", lambda: None)
    if hasattr(main_mod.app.state, "kafka_consumer"):
        delattr(main_mod.app.state, "kafka_consumer")
    with TestClient(main_mod.app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        assert not hasattr(main_mod.app.state, "kafka_consumer")


def test_scatter_gather_kafka_run_dedups_and_isolates_stale_runs() -> None:
    tm = TaskManager()
    tm.start_task(kind="on_demand_sync", title="SG", worker=lambda _ctx: __import__("time").sleep(0.5))
    tm.begin_kafka_run("run-new", expected=2)

    # Stale message from an earlier run must be ignored
    tm.record_kafka_ingest(
        {"stage": "kafka_ingest", "label": "old"},
        run_id="run-old",
        command_id="cmd-old",
        fetched=99,
        increment_done=True,
    )
    assert tm.get_kafka_progress("run-new")["done"] == 0

    # Active run reply #1 increments done and counters once
    tm.record_kafka_ingest(
        {"stage": "kafka_ingest", "label": "jobs.raw · greenhouse · Stripe"},
        run_id="run-new",
        command_id="cmd-1",
        fetched=10,
        added=2,
        filtered_out=8,
        increment_done=True,
    )
    # Duplicate redelivery of cmd-1 MUST NOT double-count
    tm.record_kafka_ingest(
        {"stage": "kafka_ingest", "label": "jobs.raw · greenhouse · Stripe"},
        run_id="run-new",
        command_id="cmd-1",
        fetched=10,
        added=2,
        filtered_out=8,
        increment_done=True,
    )
    prog = tm.get_kafka_progress("run-new")
    assert prog["done"] == 1 and prog["expected"] == 2
    assert prog["stats"]["fetched"] == 10 and prog["stats"]["added"] == 2
    assert tm.get_snapshot()["done"] == 1

    # Reply #2 completes the run with an error captured
    tm.record_kafka_ingest(
        {"stage": "kafka_ingest", "label": "jobs.raw · ashby · FailCo", "error": "HTTP 404"},
        run_id="run-new",
        command_id="cmd-2",
        is_error=True,
        increment_done=True,
    )
    prog2 = tm.get_kafka_progress("run-new")
    assert prog2["done"] == 2 and prog2["stats"]["errors"] == 1
    assert len(prog2["errors"]) == 1
    tm.request_cancel()
