"""Offline tests for Phase 2 transactional outbox, DLQ routing, and idempotent ingestion."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

import pytest

_TMPDIR = tempfile.mkdtemp(prefix="job_applier_phase2_kafka_")
os.environ["DATA_DIR"] = _TMPDIR
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_TMPDIR) / 'test_p2.db').as_posix()}"

from sqlmodel import Session, SQLModel, create_engine, select  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.contracts import FetchBatchRequest, FetchBatchResult, FetchTarget  # noqa: E402
from app.models import OutboxEvent, ProcessedEvent  # noqa: E402
from app.services import kafka_events, sync_dispatcher  # noqa: E402


def _make_engine():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(eng)
    return eng


class _FakeProducer:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.messages: list[tuple[str, str, bytes]] = []

    def publish(self, topic: str, key: str, value: bytes) -> None:
        if self.fail:
            raise RuntimeError("broker down")
        self.messages.append((topic, key, value))


def test_outbox_relay_publishes_and_handles_failures() -> None:
    eng = _make_engine()
    with Session(eng) as session:
        # 1. Failing broker keeps row pending, records attempt + error, then marks failed at cap
        ev_fail = kafka_events.enqueue_outbox_event(
            session,
            topic=kafka_events.TOPIC_SYNC_REQUESTED,
            partition_key="boards-api.greenhouse.io",
            payload={"command_id": "cmd-fail-1"},
            event_id="evt-fail-1",
        )
        relay_bad = kafka_events.OutboxRelay(_FakeProducer(fail=True), max_attempts=2)
        s1 = relay_bad.flush_pending(session)
        assert s1["failed"] == 1
        session.refresh(ev_fail)
        assert ev_fail.status == "pending" and ev_fail.attempts == 1 and "broker down" in ev_fail.last_error

        relay_bad.flush_pending(session)
        session.refresh(ev_fail)
        assert ev_fail.status == "failed" and ev_fail.attempts == 2

        # 2. GoKafkaSyncDispatcher enqueues + flushes pending row cleanly
        prod_ok = _FakeProducer()
        disp = sync_dispatcher.build_sync_dispatcher("go_kafka", session=session, kafka_producer=prod_ok)
        req = FetchBatchRequest(
            command_id="cmd-k1",
            run_id="run-k1",
            targets=[
                FetchTarget(
                    command_id="t-1",
                    target_type="ats_board",
                    source_name="greenhouse",
                    company_name="Stripe",
                    host="boards-api.greenhouse.io",
                    slug="stripe",
                )
            ],
        )
        stats = disp.enqueue_and_flush(req)  # type: ignore[attr-defined]
        assert stats["published"] == 1
        assert len(prod_ok.messages) == 1
        topic, key, raw = prod_ok.messages[0]
        assert topic == "sync.requested" and key == "boards-api.greenhouse.io"
        assert json.loads(raw.decode("utf-8"))["command_id"] == "cmd-k1"

        saved = session.exec(select(OutboxEvent).where(OutboxEvent.event_id == "cmd-k1")).first()
        assert saved is not None and saved.status == "published" and saved.published_at is not None


def test_ingest_raw_result_idempotent_and_dlq() -> None:
    eng = _make_engine()
    prod = _FakeProducer()
    applied: list[str] = []

    def _apply(_s: Session, res: FetchBatchResult) -> None:
        applied.append(res.command_id)

    valid_bytes = FetchBatchResult(
        command_id="cmd-ok-1",
        run_id="run-1",
        target_type="ats_board",
        source_name="greenhouse",
        company_name="Acme",
        host="boards-api.greenhouse.io",
        status="ok",
    ).model_dump_json().encode("utf-8")

    with Session(eng) as session:
        # 1st delivery processes
        assert kafka_events.ingest_raw_result_idempotent(
            session, raw_key="acme", raw_value=valid_bytes, apply_result=_apply, dlq_producer=prod
        ) == "processed"
        assert applied == ["cmd-ok-1"]
        assert session.get(ProcessedEvent, "jobs.raw:run-1:cmd-ok-1") is not None

        # 2nd delivery is an idempotent no-op
        assert kafka_events.ingest_raw_result_idempotent(
            session, raw_key="acme", raw_value=valid_bytes, apply_result=_apply, dlq_producer=prod
        ) == "duplicate"
        assert applied == ["cmd-ok-1"]

        # Malformed poison message routes to jobs.dlq
        assert kafka_events.ingest_raw_result_idempotent(
            session, raw_key="bad", raw_value=b"{poison", apply_result=_apply, dlq_producer=prod
        ) == "dlq"
        assert len(prod.messages) == 1
        assert prod.messages[0][0] == "jobs.dlq"
        dlq_obj = json.loads(prod.messages[0][2].decode("utf-8"))
        assert dlq_obj["original_topic"] == "jobs.raw"

        # Apply failure must NOT insert ProcessedEvent
        bad_apply_bytes = FetchBatchResult(
            command_id="cmd-boom",
            run_id="run-1",
            target_type="ats_board",
            source_name="greenhouse",
            company_name="BoomCo",
            host="boards-api.greenhouse.io",
            status="ok",
        ).model_dump_json().encode("utf-8")

        def _boom(_s: Session, _r: FetchBatchResult) -> None:
            raise RuntimeError("sqlite transient failure")

        with pytest.raises(RuntimeError):
            kafka_events.ingest_raw_result_idempotent(
                session, raw_key="boom", raw_value=bad_apply_bytes, apply_result=_boom, dlq_producer=prod
            )
        assert session.get(ProcessedEvent, "jobs.raw:run-1:cmd-boom") is None
