"""Pluggable fetch-dispatch seam (FETCH_BACKEND=python|go_http|go_kafka)."""
from __future__ import annotations

import logging
import os
from typing import Callable, Literal, Protocol

import httpx

from ..contracts import FetchBatchRequest, FetchBatchResult

logger = logging.getLogger(__name__)

FetchBackend = Literal["python", "go_http", "go_kafka"]


def get_fetch_backend() -> FetchBackend:
    raw = os.getenv("FETCH_BACKEND", "python").strip().lower()
    if raw in ("python", "go_http", "go_kafka"):
        return raw  # type: ignore[return-value]
    logger.warning("Unknown FETCH_BACKEND=%r; defaulting to 'python'", raw)
    return "python"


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
    """Explicit Phase 2 seam — activates once Redpanda Compose profile is enabled."""

    backend_name = "go_kafka"

    def fetch_batch(self, request: FetchBatchRequest) -> list[FetchBatchResult]:
        raise NotImplementedError(
            "FETCH_BACKEND=go_kafka activates in Phase 2 once Redpanda/Kafka is running. "
            "Use FETCH_BACKEND=python or FETCH_BACKEND=go_http."
        )


def build_sync_dispatcher(
    backend: str | None = None,
    *,
    python_runner: Callable[[FetchBatchRequest], list[FetchBatchResult]] | None = None,
    go_base_url: str | None = None,
    go_transport: httpx.BaseTransport | None = None,
) -> SyncDispatcher:
    selected = (backend or get_fetch_backend()).strip().lower()
    py_disp = PythonSyncDispatcher(runner=python_runner)
    if selected == "go_http":
        allow_fallback = os.getenv("GO_FETCHER_FALLBACK", "true").strip().lower() not in ("0", "false", "no")
        return GoHttpSyncDispatcher(
            base_url=go_base_url,
            fallback=py_disp if (allow_fallback and python_runner is not None) else None,
            transport=go_transport,
        )
    if selected == "go_kafka":
        return GoKafkaSyncDispatcher()
    return py_disp
