"""Phase 2 Kafka / Redpanda transactional outbox, DLQ routing, and idempotent result ingestion."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from typing import Any, Callable, Protocol
import uuid

from pydantic import ValidationError
from sqlmodel import Session, select

from ..contracts import FetchBatchResult
from ..database import DB_WRITE_LOCK
from ..models import OutboxEvent, ProcessedEvent, utcnow

logger = logging.getLogger(__name__)

TOPIC_SYNC_REQUESTED = "sync.requested"
TOPIC_JOBS_RAW = "jobs.raw"
TOPIC_FETCH_EVENTS = "fetch.events"
TOPIC_JOBS_DLQ = "jobs.dlq"
MAX_DLQ_RAW_BYTES = 256 * 1024  # 256 KiB cap prevents 2 MB DLQ deadlock
STALE_OUTBOX_MAX_AGE_SECS = 900  # 15 minutes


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
        errs = self.publish_batch([(topic, key, value)])
        if errs[0] is not None:
            raise RuntimeError(f"Kafka publish failed: {errs[0]}")

    def publish_batch(self, messages: list[tuple[str, str, bytes]], *, timeout: float = 15.0) -> list[str | None]:
        """Queue all messages on the reused producer instance and perform a single flush()."""
        if not messages:
            return []
        errors: list[str | None] = [None] * len(messages)
        delivered: list[bool] = [False] * len(messages)

        for idx, (topic, key, value) in enumerate(messages):
            def _make_cb(i: int):
                def _cb(err: Any, _msg: Any) -> None:
                    delivered[i] = True
                    if err is not None:
                        errors[i] = str(err)
                return _cb

            try:
                self._producer.produce(
                    topic=topic,
                    key=key.encode("utf-8"),
                    value=value,
                    on_delivery=_make_cb(idx),
                )
            except Exception as exc:
                delivered[idx] = True
                errors[idx] = str(exc)

        remaining = self._producer.flush(timeout=timeout)
        if remaining > 0:
            for idx, is_done in enumerate(delivered):
                if not is_done and errors[idx] is None:
                    errors[idx] = f"Kafka flush timed out ({remaining} undelivered message(s))"
        return errors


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


def expire_stale_pending(
    session: Session,
    *,
    max_age_secs: int = STALE_OUTBOX_MAX_AGE_SECS,
    commit: bool = True,
) -> int:
    """Mark pending outbox rows older than max_age_secs as expired so stale runs never replay."""
    cutoff = utcnow() - timedelta(seconds=max(1, int(max_age_secs)))
    stale = session.exec(
        select(OutboxEvent).where(
            OutboxEvent.status == "pending",
            OutboxEvent.created_at < cutoff,
        )
    ).all()
    if not stale:
        return 0
    for row in stale:
        row.status = "expired"
        row.last_error = f"Expired stale pending outbox event (>{int(max_age_secs)}s)"
        session.add(row)
    if commit:
        with DB_WRITE_LOCK:
            session.commit()
    else:
        session.flush()
    return len(stale)


class OutboxRelay:
    """Publishes pending SQLite outbox_events rows to Redpanda/Kafka in a single batched flush."""

    def __init__(self, producer: KafkaProducerLike, *, max_attempts: int = 5) -> None:
        self.producer = producer
        self.max_attempts = max(1, int(max_attempts))

    def flush_pending(
        self,
        session: Session,
        *,
        limit: int = 100,
        event_ids: Sequence[int] | None = None,
        expire_stale_secs: int = STALE_OUTBOX_MAX_AGE_SECS,
    ) -> dict[str, Any]:
        expired_count = expire_stale_pending(session, max_age_secs=expire_stale_secs, commit=True)
        if event_ids is not None and len(event_ids) == 0:
            return {
                "checked": 0,
                "published": 0,
                "failed": 0,
                "expired": expired_count,
                "published_event_ids": [],
                "failed_event_ids": [],
            }
        stmt = select(OutboxEvent).where(OutboxEvent.status == "pending")
        if event_ids is not None:
            stmt = stmt.where(OutboxEvent.id.in_(list(event_ids)))  # type: ignore[union-attr]
        rows = session.exec(
            stmt.order_by(OutboxEvent.id.asc()).limit(max(1, limit))  # type: ignore[union-attr]
        ).all()
        if not rows:
            return {
                "checked": 0,
                "published": 0,
                "failed": 0,
                "expired": expired_count,
                "published_event_ids": [],
                "failed_event_ids": [],
            }

        pub_ids: list[int] = []
        fail_ids: list[int] = []
        now = utcnow()
        batch_fn = getattr(self.producer, "publish_batch", None)
        if callable(batch_fn):
            payloads = [
                (row.topic, row.partition_key, row.payload_json.encode("utf-8"))
                for row in rows
            ]
            err_list = batch_fn(payloads)
        else:
            err_list = []
            for row in rows:
                try:
                    self.producer.publish(
                        row.topic,
                        row.partition_key,
                        row.payload_json.encode("utf-8"),
                    )
                    err_list.append(None)
                except Exception as exc:
                    err_list.append(str(exc))

        for row, err in zip(rows, err_list):
            row.attempts += 1
            if err is None:
                row.status = "published"
                row.published_at = now
                row.last_error = ""
                if row.id is not None:
                    pub_ids.append(row.id)
            else:
                row.last_error = str(err)[:400]
                if row.attempts >= self.max_attempts:
                    row.status = "failed"
                if row.id is not None:
                    fail_ids.append(row.id)
            session.add(row)

        with DB_WRITE_LOCK:
            session.commit()

        return {
            "checked": len(rows),
            "published": len(pub_ids),
            "failed": len(fail_ids),
            "expired": expired_count,
            "published_event_ids": pub_ids,
            "failed_event_ids": fail_ids,
        }


def publish_dlq_envelope(
    producer: KafkaProducerLike,
    *,
    original_topic: str,
    original_key: str,
    raw_payload: bytes,
    reason: str,
    attempts: int = 1,
) -> None:
    orig_size = len(raw_payload)
    digest = hashlib.sha256(raw_payload).hexdigest()
    truncated = orig_size > MAX_DLQ_RAW_BYTES
    capped = raw_payload[:MAX_DLQ_RAW_BYTES]
    envelope = {
        "event_id": f"dlq-{uuid.uuid4().hex[:12]}",
        "original_topic": original_topic,
        "original_key": original_key,
        "reason": reason[:400],
        "attempts": attempts,
        "original_size_bytes": orig_size,
        "sha256": digest,
        "truncated": truncated,
        "raw_payload": capped.decode("utf-8", errors="replace"),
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
    with DB_WRITE_LOCK:
        if session.get(ProcessedEvent, event_key) is not None:
            return "duplicate"

        apply_result(session, result)
        session.add(ProcessedEvent(event_id=event_key, topic=topic, source_service="python-core"))
        session.commit()
    return "processed"
