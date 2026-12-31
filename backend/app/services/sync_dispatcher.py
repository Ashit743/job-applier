"""Pluggable fetch-dispatch seam (default: full go_kafka stack; no silent Python fallback)."""
from __future__ import annotations

import logging
import os
from typing import Any, Callable, Literal, Protocol
import uuid

import httpx

from ..contracts import FetchBatchRequest, FetchBatchResult, FetchTarget
from .ats_sync import ATS_HOSTS
from .ingestion import RawJobPosting, RejectionCollector

logger = logging.getLogger(__name__)

FetchBackend = Literal["python", "go_http", "go_kafka"]


def get_fetch_backend() -> FetchBackend:
    raw = os.getenv("FETCH_BACKEND", "go_kafka").strip().lower()
    if raw in ("go_kafka", "go_http", "python"):
        return raw  # type: ignore[return-value]
    raise ValueError(f"Unsupported FETCH_BACKEND={raw!r}. Expected 'go_kafka' (default).")


class SyncDispatcher(Protocol):
    backend_name: str

    def fetch_batch(self, request: FetchBatchRequest) -> list[FetchBatchResult]:
        ...


class PythonSyncDispatcher:
    """In-process Python dispatcher (default through Phase 0 and rollback target forever)."""

    backend_name = "python"

    def __init__(self, runner: Callable[[FetchBatchRequest], list[FetchBatchResult]] | None = None) -> None:
        self._runner = runner

    def fetch_batch(self, request: FetchBatchRequest) -> list[FetchBatchResult]:
        if self._runner is None:
            raise RuntimeError("PythonSyncDispatcher requires a local runner callback.")
        return self._runner(request)


class GoHttpSyncDispatcher:
    """Phase 1 HTTP adapter calling the stateless Go Fetcher Worker on GO_FETCHER_URL."""

    backend_name = "go_http"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        timeout: float = 120.0,
        fallback: SyncDispatcher | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or os.getenv("GO_FETCHER_URL", "http://127.0.0.1:8090")).rstrip("/")
        self.timeout = timeout
        self.fallback = fallback
        self._transport = transport

    def fetch_batch(self, request: FetchBatchRequest) -> list[FetchBatchResult]:
        try:
            with httpx.Client(
                timeout=self.timeout,
                follow_redirects=False,
                headers={"Content-Type": "application/json", "X-Command-Id": request.command_id},
                transport=self._transport,
            ) as client:
                resp = client.post(
                    f"{self.base_url}/v1/fetch-batch",
                    json=request.model_dump(mode="json"),
                )
                resp.raise_for_status()
                payload = resp.json()
                raw_results = payload.get("results", payload) if isinstance(payload, dict) else payload
                return [FetchBatchResult.model_validate(item) for item in raw_results]
        except Exception as exc:
            if self.fallback is not None:
                logger.warning(
                    "go_http fetcher unavailable (%s); falling back to %s",
                    exc,
                    self.fallback.backend_name,
                )
                return self.fallback.fetch_batch(request)
            raise


class GoKafkaSyncDispatcher:
    """Phase 2 transactional-outbox dispatcher publishing sync.requested via Redpanda/Kafka."""

    backend_name = "go_kafka"

    def __init__(self, session=None, producer=None) -> None:
        self._session = session
        self._producer = producer

    def enqueue_and_flush(self, request: FetchBatchRequest) -> dict[str, Any]:
        from .kafka_events import (
            ConfluentKafkaProducer,
            OutboxRelay,
            TOPIC_SYNC_REQUESTED,
            enqueue_outbox_event,
        )

        if self._session is None:
            raise RuntimeError("GoKafkaSyncDispatcher requires a SQLModel Session for outbox persistence.")
        enqueued_rows = []
        if len(request.targets) <= 1:
            part_key = request.targets[0].host if request.targets else request.run_id
            enqueued_rows.append(
                enqueue_outbox_event(
                    self._session,
                    topic=TOPIC_SYNC_REQUESTED,
                    partition_key=part_key,
                    payload=request.model_dump(mode="json"),
                    event_id=request.command_id,
                    commit=False,
                )
            )
        else:
            for target in request.targets:
                single_payload = {
                    "schema_version": request.schema_version,
                    "command_id": target.command_id,
                    "run_id": request.run_id,
                    "targets": [target.model_dump(mode="json")],
                }
                enqueued_rows.append(
                    enqueue_outbox_event(
                        self._session,
                        topic=TOPIC_SYNC_REQUESTED,
                        partition_key=target.host or request.run_id,
                        payload=single_payload,
                        event_id=target.command_id,
                        commit=False,
                    )
                )
        self._session.flush()
        event_ids = [r.id for r in enqueued_rows if r.id is not None]
        self._session.commit()
        producer = self._producer if self._producer is not None else ConfluentKafkaProducer()
        return OutboxRelay(producer).flush_pending(
            self._session,
            limit=max(500, len(event_ids) + 50),
            event_ids=event_ids,
        )

    def fetch_batch(self, request: FetchBatchRequest) -> list[FetchBatchResult]:
        raise RuntimeError(
            "GoKafkaSyncDispatcher is asynchronous (fire-and-forget via outbox_events -> sync.requested). "
            "Call enqueue_and_flush(request) and consume results from jobs.raw."
        )


def build_sync_dispatcher(
    backend: str | None = None,
    *,
    python_runner: Callable[[FetchBatchRequest], list[FetchBatchResult]] | None = None,
    go_base_url: str | None = None,
    go_transport: httpx.BaseTransport | None = None,
    session=None,
    kafka_producer=None,
) -> SyncDispatcher:
    selected = (backend or get_fetch_backend()).strip().lower()
    py_disp = PythonSyncDispatcher(runner=python_runner)
    if selected == "go_http":
        # Strictly fail loudly — never fall back to Python automatically.
        return GoHttpSyncDispatcher(
            base_url=go_base_url,
            fallback=None,
            transport=go_transport,
        )
    if selected == "go_kafka":
        return GoKafkaSyncDispatcher(session=session, producer=kafka_producer)
    if selected == "python":
        return py_disp
    raise ValueError(f"Unsupported fetch backend {selected!r}.")


def ats_snaps_to_request(
    run_id: str,
    ats_snaps: list[dict[str, Any]],
    cooldown_map: dict[str, str],
) -> FetchBatchRequest:
    """Convert Python ATS board snapshots into a stateless contracts/v1 FetchBatchRequest."""
    targets: list[FetchTarget] = []
    for snap in ats_snaps:
        ats_type = str(snap.get("ats_type") or "").lower().strip()
        slug = str(snap.get("board_slug") or "").strip()
        host = ATS_HOSTS.get(ats_type, f"{slug}.recruitee.com" if ats_type == "recruitee" and slug else "")
        targets.append(
            FetchTarget(
                command_id=f"ats-{snap.get('id')}-{uuid.uuid4().hex[:8]}",
                target_type="ats_board",
                source_name=ats_type,
                company_name=str(snap.get("name") or ""),
                host=host,
                slug=slug,
                active_cooldowns=dict(cooldown_map),
            )
        )
    return FetchBatchRequest(
        command_id=f"batch-{uuid.uuid4().hex[:10]}",
        run_id=run_id,
        targets=targets,
    )


def result_to_ats_batch(snap: dict[str, Any], result: FetchBatchResult) -> dict[str, Any]:
    """Convert a Go FetchBatchResult back into apply_company_board_batch()'s expected dict shape."""
    ats_type = str(snap.get("ats_type") or result.source_name).lower()
    comp_name = str(snap.get("name") or result.company_name)
    collector = RejectionCollector(ats_type, comp_name)
    rows = [
        {
            "external_id": p.external_id,
            "title": p.title,
            "location": p.location,
            "url": p.source_url or p.apply_url,
            "apply_url": p.apply_url,
            "jd_raw": p.jd_raw,
            "salary_text": p.salary_text,
            "work_mode": p.work_mode,
            "date_posted": p.date_posted,
        }
        for p in result.postings
    ]
    err_low = (result.error or "").lower()
    err_health = "error"
    http_status = result.cooldown_code
    if result.error_type == "rate_limited_429":
        err_health = "rate_limited_429"
        http_status = 429
    elif result.error_type == "blocked_403":
        err_health = "blocked_403"
        http_status = 403
    elif result.error_type == "slug_404":
        err_health = "slug_404"
        http_status = 404
    elif result.error_type == "parse_error":
        err_health = "parse_error"
    elif "timeout" in err_low or "timed out" in err_low or "deadline exceeded" in err_low:
        err_health = "timeout_error"
    elif "no such host" in err_low or "getaddrinfo failed" in err_low or "name or service not known" in err_low:
        err_health = "dns_error"
    return {
        "company_id": snap.get("id"),
        "company_name": comp_name,
        "ats_type": ats_type,
        "host": result.host,
        "status": result.status,
        "rows": rows,
        "pre_filtered": 0,
        "all_live_ids": None,
        "collector": collector,
        "duration_ms": result.duration_ms,
        "error": result.error or None,
        "http_status": http_status,
        "err_health": err_health,
        "cooldown_code": result.cooldown_code,
        "cooldown_msg": result.error or "",
    }


def enterprise_portals_to_request(
    run_id: str,
    portals: list[dict[str, Any]],
    cooldown_map: dict[str, str],
    *,
    sitemap_cache: dict[str, dict[str, str]] | None = None,
    known_urls: set[str] | None = None,
    known_ids: dict[str, set[str]] | set[str] | None = None,
) -> FetchBatchRequest:
    """Convert enterprise portal definitions (incl. sitemap_jsonld) into a stateless FetchBatchRequest."""
    targets: list[FetchTarget] = []
    sm_cache = sitemap_cache if isinstance(sitemap_cache, dict) else {}
    all_known = sorted(known_urls) if known_urls else []
    for portal in portals:
        key = str(portal.get("key") or "").strip().lower()
        company = str(portal.get("company_name") or "").strip()
        host = str(portal.get("host") or "").strip().lower()
        cmd_id = f"ent-{key}-{company.lower().replace(' ', '-')[:28]}-{uuid.uuid4().hex[:8]}"
        if key == "sitemap_jsonld":
            sm_url = str(portal.get("sitemap_url") or portal.get("url") or "").strip()
            meta = sm_cache.get(sm_url, {}) if isinstance(sm_cache.get(sm_url), dict) else {}
            host_known = [u for u in all_known if host and host in u.lower()][:2000]
            targets.append(
                FetchTarget(
                    command_id=cmd_id,
                    target_type="sitemap_jsonld",
                    source_name=key,
                    company_name=company,
                    host=host,
                    url=sm_url,
                    max_pages=int(portal.get("max_pages") or 16),
                    etag=str(meta.get("etag") or ""),
                    last_modified=str(meta.get("last_modified") or ""),
                    known_urls=host_known,
                    active_cooldowns=dict(cooldown_map),
                )
            )
        else:
            domain = str(portal.get("domain") or "").strip()
            if portal.get("enabled", True) is False:
                domain = "disabled"
            elif key == "eightfold_pcsx" and "query" in portal and portal["query"] is not None:
                domain = f"{domain}|query={portal['query']}"

            portal_known: list[str] = []
            if key in ("eightfold_pcsx", "phenom_official", "oracle_cloud"):
                portal_known = [u for u in all_known if host and host in u.lower()]
                if isinstance(known_ids, dict):
                    raw_ids = known_ids.get(company.lower()) or known_ids.get(host) or set()
                elif isinstance(known_ids, (set, list, tuple)):
                    raw_ids = known_ids
                else:
                    raw_ids = ()
                for eid in sorted(str(x).strip() for x in raw_ids if str(x).strip()):
                    portal_known.append(f"id:{eid}")
                portal_known = portal_known[:2000]

            ef_min = int(portal.get("jitter_min_ms") or 2500)
            ef_max = int(portal.get("jitter_max_ms") or max(4500, ef_min))
            targets.append(
                FetchTarget(
                    command_id=cmd_id,
                    target_type="enterprise_portal",
                    source_name=key,
                    company_name=company,
                    host=host,
                    url=str(portal.get("url") or "").strip(),
                    slug=str(portal.get("slug") or "").strip(),
                    domain=domain,
                    max_pages=int(portal.get("max_pages") or 10),
                    known_urls=portal_known,
                    active_cooldowns=dict(cooldown_map),
                    eightfold_jitter_min_ms=ef_min,
                    eightfold_jitter_max_ms=ef_max,
                )
            )
    return FetchBatchRequest(
        command_id=f"ent-batch-{uuid.uuid4().hex[:10]}",
        run_id=run_id,
        targets=targets,
    )


def result_to_enterprise_batch(portal: dict[str, Any], result: FetchBatchResult) -> dict[str, Any]:
    """Convert a Go FetchBatchResult back into apply_enterprise_portal_batch()'s expected dict shape."""
    postings = [
        RawJobPosting(
            source_name=p.source_name,
            sub_source=p.sub_source,
            external_id=p.external_id,
            company_name=p.company_name,
            title=p.title,
            location=p.location,
            work_mode=p.work_mode,
            apply_url=p.apply_url,
            source_url=p.source_url,
            salary_text=p.salary_text,
            jd_raw=p.jd_raw,
            ats_type=p.ats_type,
            date_posted=p.date_posted,
            valid_through=p.valid_through,
            primary_apply_kind=p.primary_apply_kind,
            location_confidence=p.location_confidence,
        )
        for p in result.postings
    ]
    new_sm_meta = None
    if portal.get("sitemap_url") and (result.new_etag or result.new_last_modified):
        new_sm_meta = {
            "url": str(portal["sitemap_url"]),
            "etag": result.new_etag,
            "last_modified": result.new_last_modified,
        }
    return {
        "portal": portal["key"],
        "company_name": portal["company_name"],
        "host": result.host or portal["host"],
        "label": portal.get("label") or portal["company_name"],
        "status": result.status,
        "postings": postings,
        "raw_fetched": result.raw_fetched,
        "new_sitemap_meta": new_sm_meta,
        "collector": RejectionCollector(portal["key"], portal["company_name"]),
        "duration_ms": result.duration_ms,
        "error": result.error or None,
        "error_type": result.error_type,
        "cooldown_code": result.cooldown_code,
        "cooldown_hours": result.cooldown_hours,
    }
