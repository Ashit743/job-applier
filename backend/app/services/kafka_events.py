"""Phase 2 Kafka / Redpanda transactional outbox, DLQ routing, and idempotent result ingestion."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from typing import Any, Callable, Protocol
import uuid

from pydantic import ValidationError
from sqlmodel import Session, select

from ..contracts import FetchBatchResult
from ..models import OutboxEvent, ProcessedEvent, utcnow

logger = logging.getLogger(__name__)

TOPIC_SYNC_REQUESTED = "sync.requested"
TOPIC_JOBS_RAW = "jobs.raw"
TOPIC_FETCH_EVENTS = "fetch.events"
TOPIC_JOBS_DLQ = "jobs.dlq"


class KafkaProducerLike(Protocol):
    def publish(self, topic: str, key: str, value: bytes) -> None:
        ...


class ConfluentKafkaProducer:
    """Lazy wrapper around confluent-kafka configured for idempotent, ACK-all delivery."""

    def __init__(self, brokers: str | None = None) -> None:
        self.brokers = (brokers or os.getenv("KAFKA_BROKERS", "")).strip()
        if not self.brokers:
            raise RuntimeError("KAFKA_BROKERS is not configured (expected e.g. 127.0.0.1:19092).")
        from confluent_kafka import Producer  # type: ignore[import-not-found]

        self._producer = Producer({
            "bootstrap.servers": self.brokers,
            "acks": "all",
            "enable.idempotence": True,
            "retries": 5,
            "message.timeout.ms": 10000,
            "compression.type": "gzip",
            "message.max.bytes": 10485760,
        })

    def publish(self, topic: str, key: str, value: bytes) -> None:
        delivery_err: list[Any] = []

        def _cb(err: Any, _msg: Any) -> None:
            if err is not None:
                delivery_err.append(err)

        self._producer.produce(topic=topic, key=key.encode("utf-8"), value=value, on_delivery=_cb)
        remaining = self._producer.flush(timeout=10.0)
        if remaining > 0:
            raise RuntimeError(f"Kafka flush timed out with {remaining} undelivered message(s).")
        if delivery_err:
            raise RuntimeError(f"Kafka publish failed: {delivery_err[0]}")


def enqueue_outbox_event(
    session: Session,
    *,
    topic: str,
    partition_key: str,
    payload: dict[str, Any],
    event_id: str | None = None,
    commit: bool = True,
) -> OutboxEvent:
    """Write an outgoing event inside SQLite so DB state and event intent commit atomically."""
    eid = event_id or f"evt-{uuid.uuid4().hex}"
    row = OutboxEvent(
        event_id=eid,
        topic=topic,
        partition_key=partition_key,
        payload_json=json.dumps(payload),
        status="pending",
    )
    session.add(row)
    if commit:
        session.commit()
        session.refresh(row)
    return row


class OutboxRelay:
    """Publishes pending SQLite outbox_events rows to Redpanda/Kafka and records ACKs."""

    def __init__(self, producer: KafkaProducerLike, *, max_attempts: int = 5) -> None:
        self.producer = producer
        self.max_attempts = max(1, int(max_attempts))

    def flush_pending(self, session: Session, *, limit: int = 100) -> dict[str, int]:
        rows = session.exec(
            select(OutboxEvent)
            .where(OutboxEvent.status == "pending")
            .order_by(OutboxEvent.id.asc())  # type: ignore[union-attr]
            .limit(max(1, limit))
        ).all()
        published = 0
        failed = 0
        for row in rows:
            row.attempts += 1
            try:
                self.producer.publish(
                    row.topic,
                    row.partition_key,
                    row.payload_json.encode("utf-8"),
                )
                row.status = "published"
                row.published_at = utcnow()
                row.last_error = ""
                published += 1
            except Exception as exc:
                row.last_error = str(exc)[:400]
                if row.attempts >= self.max_attempts:
                    row.status = "failed"
                failed += 1
            session.add(row)
            session.commit()
        return {"checked": len(rows), "published": published, "failed": failed}


def publish_dlq_envelope(
    producer: KafkaProducerLike,
    *,
    original_topic: str,
    original_key: str,
    raw_payload: bytes,
    reason: str,
    attempts: int = 1,
) -> None:
    envelope = {
        "event_id": f"dlq-{uuid.uuid4().hex[:12]}",
        "original_topic": original_topic,
        "original_key": original_key,
        "reason": reason[:400],
        "attempts": attempts,
        "raw_payload": raw_payload.decode("utf-8", errors="replace"),
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }
    producer.publish(TOPIC_JOBS_DLQ, original_key, json.dumps(envelope).encode("utf-8"))


def ingest_raw_result_idempotent(
    session: Session,
    *,
    raw_key: str,
    raw_value: bytes,
    apply_result: Callable[[Session, FetchBatchResult], None],
    dlq_producer: KafkaProducerLike | None = None,
    topic: str = TOPIC_JOBS_RAW,
) -> str:
    """Process one jobs.raw message atomically with ProcessedEvent idempotency.

    Returns one of: "processed" | "duplicate" | "dlq".
    Raises only when DLQ publishing or DB apply fails (so caller must NOT commit Kafka offset).
    """
    try:
        payload = json.loads(raw_value.decode("utf-8"))
        result = FetchBatchResult.model_validate(payload)
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
        if dlq_producer is not None:
            publish_dlq_envelope(
                dlq_producer,
                original_topic=topic,
                original_key=raw_key,
                raw_payload=raw_value,
                reason=f"invalid_jobs_raw: {exc}",
            )
            return "dlq"
        raise

    event_key = f"{topic}:{result.run_id}:{result.command_id}"
    if session.get(ProcessedEvent, event_key) is not None:
        return "duplicate"

    apply_result(session, result)
    session.add(ProcessedEvent(event_id=event_key, topic=topic, source_service="python-core"))
    session.commit()
    return "processed"
