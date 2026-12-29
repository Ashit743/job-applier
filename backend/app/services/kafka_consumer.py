"""Phase 2 background Kafka consumer for Python Core (jobs.raw + fetch.events -> single SQLite writer)."""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any, Callable

from pydantic import ValidationError
from sqlmodel import Session, select

from ..contracts import FetchBatchResult, FetchHealthEvent
from ..database import engine
from ..models import Company, Profile
from .app_config import get_personal_config
from .ats_sync import apply_company_board_batch
from .enterprise_sync import apply_enterprise_portal_batch, get_enterprise_portals
from .kafka_events import (
    ConfluentKafkaProducer,
    KafkaProducerLike,
    TOPIC_FETCH_EVENTS,
    TOPIC_JOBS_RAW,
    ingest_raw_result_idempotent,
    publish_dlq_envelope,
)
from .sync_dispatcher import result_to_ats_batch, result_to_enterprise_batch
from .task_manager import TaskManager, task_manager

logger = logging.getLogger(__name__)


def apply_fetch_batch_result(
    session: Session,
    result: FetchBatchResult,
    *,
    commit: bool = False,
) -> dict[str, Any] | None:
    """Apply one FetchBatchResult from jobs.raw into SQLite using existing single-writer helpers.

    Defaults to commit=False so ingest_raw_result_idempotent commits domain writes and
    ProcessedEvent together in a single atomic SQLite transaction.
    """
    profile = session.exec(select(Profile)).first()
    pcfg = get_personal_config(session)

    if result.target_type == "ats_board":
        company = session.exec(
            select(Company).where(
                Company.name == result.company_name,
                Company.ats_type == result.source_name,
            )
        ).first()
        if company is None:
            company = session.exec(
                select(Company).where(Company.name == result.company_name)
            ).first()
        if company is None:
            logger.warning(
                "jobs.raw ATS result for unknown company %r (%s); withholding ProcessedEvent",
                result.company_name,
                result.source_name,
            )
            raise LookupError(
                f"Unknown ATS company {result.company_name!r} ({result.source_name}); retry after watchlist repair"
            )
        snap = {
            "id": company.id,
            "name": company.name,
            "ats_type": company.ats_type,
            "board_slug": company.board_slug,
        }
        batch = result_to_ats_batch(snap, result)
        return apply_company_board_batch(
            session,
            company,
            batch,
            profile=profile,
            location_keywords=pcfg.target_cities,
            title_keywords=pcfg.eng_title_keywords,
            cfg=pcfg,
            commit=commit,
        )

    if result.target_type in ("enterprise_portal", "sitemap_jsonld"):
        matched_portal = next(
            (
                p for p in get_enterprise_portals(cfg=pcfg)
                if p.get("key") == result.source_name and p.get("company_name") == result.company_name
            ),
            None,
        )
        portal = matched_portal or {
            "key": result.source_name,
            "company_name": result.company_name,
            "host": result.host,
            "label": result.company_name,
        }
        batch = result_to_enterprise_batch(portal, result)
        return apply_enterprise_portal_batch(session, batch, profile=profile, cfg=pcfg, commit=commit)

    logger.info("Ignoring unsupported jobs.raw target_type=%r command_id=%s", result.target_type, result.command_id)
    return None


class KafkaResultProcessor:
    """Testable message handler deciding when it is safe to commit a Kafka offset."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        dlq_producer: KafkaProducerLike | None = None,
        apply_result: Callable[[Session, FetchBatchResult], Any] = apply_fetch_batch_result,
        task_mgr: TaskManager | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.dlq_producer = dlq_producer
        self.apply_result = apply_result
        self.task_mgr = task_mgr

    def handle_message(self, *, topic: str, key: str, value: bytes) -> bool:
        """Process one Kafka message. Returns True ONLY when offset commit is safe."""
        if topic == TOPIC_JOBS_RAW:
            applied_summary: dict[str, Any] = {}

            def _apply_and_capture(s: Session, res: FetchBatchResult) -> None:
                out = self.apply_result(s, res)
                if isinstance(out, dict):
                    applied_summary["stats"] = out
                applied_summary["result"] = res

            session = self.session_factory()
            try:
                outcome = ingest_raw_result_idempotent(
                    session,
                    raw_key=key,
                    raw_value=value,
                    apply_result=_apply_and_capture,
                    dlq_producer=self.dlq_producer,
                    topic=topic,
                )
            except LookupError as exc:
                session.rollback()
                raw_obj = None
                try:
                    raw_obj = json.loads(value.decode("utf-8", errors="replace"))
                except Exception:
                    raw_obj = None
                dlq_ok = False
                if self.dlq_producer is not None:
                    try:
                        publish_dlq_envelope(
                            self.dlq_producer,
                            original_topic=topic,
                            original_key=key,
                            raw_payload=value,
                            reason=f"unknown_company: {exc}",
                        )
                        dlq_ok = True
                    except Exception as dlq_exc:
                        logger.error("Failed to publish unknown-company jobs.raw to DLQ: %s", dlq_exc)
                if (dlq_ok or self.dlq_producer is None) and self.task_mgr is not None and isinstance(raw_obj, dict):
                    dlq_run_id = str(raw_obj.get("run_id") or "").strip()
                    dlq_cmd_id = str(raw_obj.get("command_id") or "").strip()
                    if dlq_run_id and dlq_cmd_id:
                        dlq_src = str(raw_obj.get("source_name") or "unknown").strip()
                        dlq_co = str(raw_obj.get("company_name") or key or "unknown").strip()
                        self.task_mgr.record_kafka_ingest(
                            {
                                "stage": "kafka_ingest",
                                "index": 0,
                                "total": 0,
                                "label": f"{dlq_src} · {dlq_co}",
                                "status": "error",
                                "fetched": 0,
                                "added": 0,
                                "merged": 0,
                                "filtered_out": 0,
                                "expired": 0,
                                "duration_ms": 0,
                                "error": f"Routed to jobs.dlq ({exc})" if dlq_ok else str(exc),
                            },
                            run_id=dlq_run_id,
                            command_id=dlq_cmd_id,
                            is_error=True,
                            increment_done=True,
                        )
                if dlq_ok:
                    logger.warning("jobs.raw unknown company routed to jobs.dlq (no ProcessedEvent): %s", exc)
                    return True
                logger.error("jobs.raw unknown company failed; withholding offset commit (no ProcessedEvent): %s", exc)
                return False
            except Exception as exc:
                session.rollback()
                logger.error("jobs.raw ingest failed; withholding offset commit: %s", exc)
                return False
            finally:
                session.close()

            if outcome in ("processed", "duplicate") and self.task_mgr is not None:
                res = applied_summary.get("result")
                st = applied_summary.get("stats") or {}
                if isinstance(res, FetchBatchResult):
                    err_val = st.get("error") or (res.error or None)
                    fetched_n = int(st.get("fetched") or res.raw_fetched or 0)
                    added_n = int(st.get("added") or 0)
                    merged_n = int(st.get("merged") or 0)
                    filtered_n = int(st.get("filtered_out") or 0)
                    self.task_mgr.record_kafka_ingest(
                        {
                            "stage": "kafka_ingest",
                            "index": 0,
                            "total": 0,
                            "label": f"{res.source_name} · {res.company_name}",
                            "status": "error" if err_val else "ok",
                            "fetched": fetched_n,
                            "added": added_n,
                            "merged": merged_n,
                            "filtered_out": filtered_n,
                            "expired": int(st.get("expired") or 0),
                            "duration_ms": int(res.duration_ms or 0),
                            "error": err_val,
                        },
                        run_id=res.run_id,
                        command_id=res.command_id,
                        fetched=fetched_n,
                        added=added_n,
                        merged=merged_n,
                        filtered_out=filtered_n,
                        is_error=bool(err_val),
                        increment_done=True,
                    )
            elif outcome == "dlq" and self.task_mgr is not None:
                # Best-effort parse so a DLQ'd jobs.raw message still advances the Scatter-Gather barrier.
                try:
                    raw_obj = json.loads(value.decode("utf-8", errors="replace"))
                except Exception:
                    raw_obj = None
                if isinstance(raw_obj, dict):
                    dlq_run_id = str(raw_obj.get("run_id") or "").strip()
                    dlq_cmd_id = str(raw_obj.get("command_id") or "").strip()
                    if dlq_run_id and dlq_cmd_id:
                        dlq_src = str(raw_obj.get("source_name") or "unknown").strip()
                        dlq_co = str(raw_obj.get("company_name") or key or "unknown").strip()
                        self.task_mgr.record_kafka_ingest(
                            {
                                "stage": "kafka_ingest",
                                "index": 0,
                                "total": 0,
                                "label": f"{dlq_src} · {dlq_co}",
                                "status": "error",
                                "fetched": 0,
                                "added": 0,
                                "merged": 0,
                                "filtered_out": 0,
                                "expired": 0,
                                "duration_ms": 0,
                                "error": "Routed to jobs.dlq (invalid payload)",
                            },
                            run_id=dlq_run_id,
                            command_id=dlq_cmd_id,
                            is_error=True,
                            increment_done=True,
                        )
            return outcome in ("processed", "duplicate", "dlq")

        if topic == TOPIC_FETCH_EVENTS:
            try:
                _ = FetchHealthEvent.model_validate(json.loads(value.decode("utf-8")))
            except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
                if self.dlq_producer is not None:
                    publish_dlq_envelope(
                        self.dlq_producer,
                        original_topic=topic,
                        original_key=key,
                        raw_payload=value,
                        reason=f"invalid_fetch_event: {exc}",
                    )
                    return True
                logger.warning("Dropping malformed fetch.events message (no DLQ producer): %s", exc)
                return True
            # Intentionally validated & acked without duplicating into task_manager.logs
            # (jobs.raw already records the authoritative per-board entry with DB stats).
            return True

        logger.debug("Ignoring message from unexpected topic %r", topic)
        return True


class ConfluentKafkaResultConsumer:
    """Background daemon thread consuming jobs.raw + fetch.events with manual commits."""

    def __init__(
        self,
        *,
        brokers: str | None = None,
        group_id: str | None = None,
        session_factory: Callable[[], Session] | None = None,
        task_mgr: TaskManager = task_manager,
        apply_result: Callable[[Session, FetchBatchResult], Any] = apply_fetch_batch_result,
    ) -> None:
        self.brokers = (brokers or os.getenv("KAFKA_BROKERS", "")).strip()
        if not self.brokers:
            raise RuntimeError("KAFKA_BROKERS is required to start ConfluentKafkaResultConsumer.")
        self.group_id = (group_id or os.getenv("KAFKA_PY_GROUP_ID", "python-core-ingestor")).strip()
        self._session_factory = session_factory or (lambda: Session(engine))
        self._dlq_producer = ConfluentKafkaProducer(brokers=self.brokers)
        self.processor = KafkaResultProcessor(
            session_factory=self._session_factory,
            dlq_producer=self._dlq_producer,
            apply_result=apply_result,
            task_mgr=task_mgr,
        )
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._consumer: Any = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        from confluent_kafka import Consumer  # type: ignore[import-not-found]

        self._consumer = Consumer({
            "bootstrap.servers": self.brokers,
            "group.id": self.group_id,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
            "session.timeout.ms": 15000,
        })
        self._consumer.subscribe([TOPIC_JOBS_RAW, TOPIC_FETCH_EVENTS])
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run_loop, name="kafka-result-consumer", daemon=True)
        self._thread.start()
        logger.info(
            "Kafka result consumer started (brokers=%s group=%s topics=%s,%s)",
            self.brokers,
            self.group_id,
            TOPIC_JOBS_RAW,
            TOPIC_FETCH_EVENTS,
        )

    def _run_loop(self) -> None:
        try:
            while not self._stop_evt.is_set():
                msg = self._consumer.poll(0.5)
                if msg is None:
                    continue
                if msg.error():
                    logger.warning("Kafka consumer poll error: %s", msg.error())
                    continue
                topic = msg.topic()
                key_bytes = msg.key()
                key = key_bytes.decode("utf-8", errors="replace") if key_bytes else ""
                val = msg.value() or b""
                safe_to_commit = self.processor.handle_message(topic=topic, key=key, value=val)
                if safe_to_commit:
                    try:
                        self._consumer.commit(message=msg, asynchronous=False)
                    except Exception as exc:
                        logger.warning("Kafka offset commit failed (%s@%s): %s", topic, msg.offset(), exc)
        finally:
            try:
                if self._consumer is not None:
                    self._consumer.close()
            except Exception:
                pass
            logger.info("Kafka result consumer stopped cleanly")

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_evt.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
