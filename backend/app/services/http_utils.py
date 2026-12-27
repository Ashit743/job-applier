"""Shared sync & async HTTP retry, SSRF guard, and per-host rate limiter helpers."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager
import importlib.util
import inspect
import logging
import random
import threading
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Iterator
from urllib.parse import urljoin, urlsplit

import httpx

logger = logging.getLogger(__name__)

NEVER_FETCH_HOSTS: tuple[str, ...] = (
    "linkedin.com",
    "naukri.com",
    "indeed.",
    "instahyre.com",
    "wellfound.com",
    "cutshort.io",
    "myworkdayjobs.com",
)

EIGHTFOLD_HOSTS: tuple[str, ...] = (
    "eightfold.ai",
    "apply.careers.microsoft.com",
    "careers.qualcomm.com",
    "jobs.kraftheinz.com",
)

# Single source of truth matching enterprise_sync.get_enterprise_portals() Eightfold PCSX entries.
EIGHTFOLD_PORTAL_DOMAINS: tuple[tuple[str, str], ...] = (
    ("apply.careers.microsoft.com", "microsoft.com"),
    ("paypal.eightfold.ai", "paypal.com"),
    ("morganstanley.eightfold.ai", "morganstanley.com"),
    ("nvidia.eightfold.ai", "nvidia.com"),
    ("careers.qualcomm.com", "qualcomm.com"),
    ("app.eightfold.ai", "eightfold.ai"),
    ("dolby.eightfold.ai", "dolby.com"),
    ("jobs.kraftheinz.com", "kraftheinz.com"),
    ("vodafone.eightfold.ai", "vodafone.com"),
    ("dexcom.eightfold.ai", "dexcom.com"),
    ("astrazeneca.eightfold.ai", "astrazeneca.com"),
    ("eaton.eightfold.ai", "eaton.com"),
)

_REDIRECT_STATUSES = (301, 302, 303, 307, 308)

RETRYABLE_HTTP_STATUSES = (429, 502, 503, 504)
RETRYABLE_EXCEPTIONS = (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError)

H2_AVAILABLE: bool = importlib.util.find_spec("h2") is not None


def is_eightfold_host(host_or_url: str) -> bool:
    raw = (host_or_url or "").strip().lower()
    host = (urlsplit(raw).hostname if "://" in raw else raw).split("/", 1)[0].split(":", 1)[0]
    if not host:
        return False
    return any(host == pat or host.endswith(f".{pat}") for pat in EIGHTFOLD_HOSTS)


def eightfold_portal_target(apply_url: str, company_name: str = "") -> tuple[str, str] | None:
    """Resolve an Eightfold posting URL to (base_url, pcsx_domain) from the shared registry."""
    host = (urlsplit((apply_url or "").strip()).hostname or "").lower()
    if not host:
        return None
    for pat, domain in EIGHTFOLD_PORTAL_DOMAINS:
        if host == pat or host.endswith(f".{pat}"):
            if pat == "app.eightfold.ai" and "qualitrol" in (company_name or "").strip().lower():
                return f"https://{pat}", "ralliant.com"
            return f"https://{pat}", domain
    return None


class SyncHostPacer:
    """Thread-safe per-host jitter pacer for sync Eightfold calls (mirrors HostRateLimiter)."""

    def __init__(
        self,
        *,
        eightfold_pace_range: tuple[float, float] = (2.5, 4.5),
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
        rand_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.eightfold_pace_range = eightfold_pace_range
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn
        self._rand_fn = rand_fn
        self._meta_lock = threading.Lock()
        self._host_locks: dict[str, threading.Lock] = {}
        self._last_done: dict[str, float] = {}

    def _get_host_lock(self, host: str) -> threading.Lock:
        with self._meta_lock:
            lock = self._host_locks.get(host)
            if lock is None:
                lock = threading.Lock()
                self._host_locks[host] = lock
            return lock

    @contextmanager
    def acquire(self, host_or_url: str) -> Iterator[None]:
        raw = (host_or_url or "").strip().lower()
        host = (urlsplit(raw).hostname if "://" in raw else raw).split("/", 1)[0].split(":", 1)[0]
        if not host or not is_eightfold_host(host):
            yield
            return
        h_lock = self._get_host_lock(host)
        with h_lock:
            last = self._last_done.get(host)
            if last is not None:
                target_gap = self._rand_fn(*self.eightfold_pace_range)
                remaining = target_gap - (self._clock_fn() - last)
                if remaining > 0:
                    self._sleep_fn(remaining)
            try:
                yield
            finally:
                self._last_done[host] = self._clock_fn()


SYNC_EIGHTFOLD_PACER = SyncHostPacer()


def parse_retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    raw = value.strip()
    try:
        secs = float(raw)
        return secs if secs >= 0 else None
    except ValueError:
        return None


def http_request_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    max_retries: int = 2,
    base_backoff: float = 1.0,
    max_retry_after: float = 15.0,
    retry_statuses: tuple[int, ...] = RETRYABLE_HTTP_STATUSES,
    retry_on_429_without_header: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
    source_name: str = "",
    **kwargs: Any,
) -> httpx.Response:
    """Issue an HTTP request with bounded exponential backoff + Retry-After support."""
    attempts = max(0, int(max_retries)) + 1
    last_exc: Exception | None = None

    for attempt in range(attempts):
        is_last = attempt == attempts - 1
        try:
            resp = client.request(method, url, **kwargs)
        except RETRYABLE_EXCEPTIONS as exc:
            last_exc = exc
            if is_last:
                raise
            delay = base_backoff * (2 ** attempt) + random.uniform(0.0, 0.25)
            logger.warning(
                "HTTP transient error, retrying (%d/%d) after %.2fs",
                attempt + 1,
                max_retries,
                delay,
                extra={"source": source_name, "url": url, "error": str(exc)},
            )
            sleep_fn(delay)
            continue

        if resp.status_code in retry_statuses and not is_last:
            retry_after = parse_retry_after_seconds(resp.headers.get("retry-after"))
            if resp.status_code == 429:
                # Don't hammer rate-limited ATS/GCC portals when no short Retry-After is provided.
                if retry_after is not None and retry_after <= max_retry_after:
                    delay = retry_after
                elif retry_on_429_without_header:
                    delay = base_backoff * (2 ** attempt) + random.uniform(0.0, 0.25)
                else:
                    return resp
            else:
                delay = retry_after if (retry_after is not None and retry_after <= max_retry_after) else (
                    base_backoff * (2 ** attempt) + random.uniform(0.0, 0.25)
                )
            logger.warning(
                "HTTP %s, retrying (%d/%d) after %.2fs",
                resp.status_code,
                attempt + 1,
                max_retries,
                delay,
                extra={"source": source_name, "url": url, "status": resp.status_code},
            )
            sleep_fn(delay)
            continue

        return resp

    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"http_request_with_retry exhausted attempts for {url}")


def is_blocked_board_host(url: str, blocked_hosts: tuple[str, ...] = NEVER_FETCH_HOSTS) -> bool:
    host = (urlsplit(url).hostname or "").rstrip(".").lower()
    if not host:
        return True
    for pat in blocked_hosts:
        p = pat.lower()
        if p.endswith("."):
            if p in host:
                return True
        elif host == p or host.endswith(f".{p}"):
            return True
    return False


def safe_http_get(
    client: httpx.Client,
    url: str,
    *,
    max_redirects: int = 4,
    blocked_hosts: tuple[str, ...] = NEVER_FETCH_HOSTS,
    allowed_host: str | None = None,
    url_validator: Callable[[str], str] | None = None,
    use_retry: bool = False,
    source_name: str = "",
    **kwargs: Any,
) -> httpx.Response:
    """Issue a GET validating every redirect hop for SSRF, restricted hosts, and optional same-host pinning."""
    if url_validator is None:
        from .ingestion import ensure_public_http_url
        url_validator = ensure_public_http_url

    current = url
    allowed_low = allowed_host.lower() if allowed_host else None
    for hop in range(max_redirects + 1):
        safe_url = url_validator(current)
        if blocked_hosts and is_blocked_board_host(safe_url, blocked_hosts):
            raise ValueError(f"Refusing to fetch restricted host in '{safe_url}'.")
        if allowed_low:
            hop_host = (urlsplit(safe_url).hostname or "").lower()
            if hop_host != allowed_low:
                raise ValueError(f"Refusing cross-host redirect to '{hop_host}'.")
        if use_retry:
            resp = http_request_with_retry(
                client, "GET", safe_url, max_retries=1, source_name=source_name, follow_redirects=False, **kwargs
            )
        else:
            resp = client.get(safe_url, follow_redirects=False, **kwargs)
        if resp.status_code in _REDIRECT_STATUSES:
            loc = resp.headers.get("location")
            if not loc:
                return resp
            if hop >= max_redirects:
                raise ValueError(f"Too many redirects fetching '{url}'.")
            current = urljoin(safe_url, loc)
            continue
        return resp
    raise ValueError(f"Too many redirects fetching '{url}'.")


# ---------------------------------------------------------------------------
# Async HTTP Engine (bounded per-host + global concurrency, SSRF-safe)
# ---------------------------------------------------------------------------


class HostRateLimiter:
    """Bounded global + per-host async concurrency limiter with strict Eightfold jitter pacing."""

    def __init__(
        self,
        *,
        global_limit: int = 14,
        default_per_host: int = 2,
        eightfold_pace_range: tuple[float, float] = (2.5, 4.5),
        per_host_overrides: dict[str, int] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.global_limit = max(1, int(global_limit))
        self.default_per_host = max(1, int(default_per_host))
        self.eightfold_pace_range = eightfold_pace_range
        self.per_host_overrides = {k.lower().strip(): max(1, int(v)) for k, v in (per_host_overrides or {}).items()}
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn
        self._global_sem: asyncio.Semaphore | None = None
        self._host_sems: dict[str, asyncio.Semaphore] = {}
        self._last_done: dict[str, float] = {}
        self._bound_loop: asyncio.AbstractEventLoop | None = None

    def _ensure_loop(self) -> None:
        loop = asyncio.get_running_loop()
        if self._bound_loop is not loop:
            self._bound_loop = loop
            self._global_sem = asyncio.Semaphore(self.global_limit)
            self._host_sems = {}

    def limit_for_host(self, host: str) -> int:
        h = (host or "").lower().strip()
        if h in self.per_host_overrides:
            return self.per_host_overrides[h]
        if is_eightfold_host(h):
            return 1
        return self.default_per_host

    def _host_sem(self, host: str) -> asyncio.Semaphore:
        h = (host or "").lower().strip()
        sem = self._host_sems.get(h)
        if sem is None:
            sem = asyncio.Semaphore(self.limit_for_host(h))
            self._host_sems[h] = sem
        return sem

    @asynccontextmanager
    async def acquire(self, host_or_url: str) -> AsyncIterator[None]:
        self._ensure_loop()
        raw = (host_or_url or "").strip().lower()
        host = (urlsplit(raw).hostname if "://" in raw else raw).split("/", 1)[0].split(":", 1)[0]
        h_sem = self._host_sem(host)
        assert self._global_sem is not None
        async with h_sem:
            if is_eightfold_host(host):
                last = self._last_done.get(host)
                if last is not None:
                    target_gap = random.uniform(*self.eightfold_pace_range)
                    remaining = target_gap - (self._clock_fn() - last)
                    if remaining > 0:
                        await self._sleep_fn(remaining)
            async with self._global_sem:
                try:
                    yield
                finally:
                    if is_eightfold_host(host):
                        self._last_done[host] = self._clock_fn()


def create_async_http_client(
    *,
    timeout: float = 25.0,
    headers: dict[str, str] | None = None,
    max_connections: int = 40,
    max_keepalive_connections: int = 20,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    """Create a pooled AsyncClient with HTTP/2 auto-enabled when `h2` is installed."""
    return httpx.AsyncClient(
        http2=H2_AVAILABLE,
        limits=httpx.Limits(
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
        ),
        timeout=timeout,
        follow_redirects=False,
        headers=headers or {"User-Agent": "JobApplierLocal/1.0"},
        transport=transport,
    )


async def async_http_request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_retries: int = 2,
    base_backoff: float = 1.0,
    max_retry_after: float = 15.0,
    retry_statuses: tuple[int, ...] = RETRYABLE_HTTP_STATUSES,
    retry_on_429_without_header: bool = False,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    source_name: str = "",
    **kwargs: Any,
) -> httpx.Response:
    """Async twin of http_request_with_retry with bounded exponential backoff + Retry-After support."""
    attempts = max(0, int(max_retries)) + 1
    last_exc: Exception | None = None

    for attempt in range(attempts):
        is_last = attempt == attempts - 1
        try:
            resp = await client.request(method, url, **kwargs)
        except RETRYABLE_EXCEPTIONS as exc:
            last_exc = exc
            if is_last:
                raise
            delay = base_backoff * (2 ** attempt) + random.uniform(0.0, 0.25)
            logger.warning(
                "Async HTTP transient error, retrying (%d/%d) after %.2fs",
                attempt + 1,
                max_retries,
                delay,
                extra={"source": source_name, "url": url, "error": str(exc)},
            )
            await sleep_fn(delay)
            continue

        if resp.status_code in retry_statuses and not is_last:
            retry_after = parse_retry_after_seconds(resp.headers.get("retry-after"))
            if resp.status_code == 429:
                if retry_after is not None and retry_after <= max_retry_after:
                    delay = retry_after
                elif retry_on_429_without_header:
                    delay = base_backoff * (2 ** attempt) + random.uniform(0.0, 0.25)
                else:
                    return resp
            else:
                delay = retry_after if (retry_after is not None and retry_after <= max_retry_after) else (
                    base_backoff * (2 ** attempt) + random.uniform(0.0, 0.25)
                )
            logger.warning(
                "Async HTTP %s, retrying (%d/%d) after %.2fs",
                resp.status_code,
                attempt + 1,
                max_retries,
                delay,
                extra={"source": source_name, "url": url, "status": resp.status_code},
            )
            await sleep_fn(delay)
            continue

        return resp

    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"async_http_request_with_retry exhausted attempts for {url}")


async def async_safe_http_get(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_redirects: int = 4,
    blocked_hosts: tuple[str, ...] = NEVER_FETCH_HOSTS,
    allowed_host: str | None = None,
    url_validator: Callable[[str], str] | None = None,
    use_retry: bool = False,
    source_name: str = "",
    **kwargs: Any,
) -> httpx.Response:
    """Async twin of safe_http_get validating every redirect hop for SSRF, restricted hosts, and host pinning."""
    run_in_thread = url_validator is None
    if url_validator is None:
        from .ingestion import ensure_public_http_url
        url_validator = ensure_public_http_url

    current = url
    allowed_low = allowed_host.lower() if allowed_host else None
    for hop in range(max_redirects + 1):
        if run_in_thread:
            safe_url = await asyncio.to_thread(url_validator, current)
        else:
            res = url_validator(current)
            safe_url = await res if inspect.isawaitable(res) else res
        if blocked_hosts and is_blocked_board_host(safe_url, blocked_hosts):
            raise ValueError(f"Refusing to fetch restricted host in '{safe_url}'.")
        if allowed_low:
            hop_host = (urlsplit(safe_url).hostname or "").lower()
            if hop_host != allowed_low:
                raise ValueError(f"Refusing cross-host redirect to '{hop_host}'.")
        if use_retry:
            resp = await async_http_request_with_retry(
                client, "GET", safe_url, max_retries=1, source_name=source_name, follow_redirects=False, **kwargs
            )
        else:
            resp = await client.get(safe_url, follow_redirects=False, **kwargs)
        if resp.status_code in _REDIRECT_STATUSES:
            loc = resp.headers.get("location")
            if not loc:
                return resp
            if hop >= max_redirects:
                raise ValueError(f"Too many redirects fetching '{url}'.")
            current = urljoin(safe_url, loc)
            continue
        return resp
    raise ValueError(f"Too many redirects fetching '{url}'.")
