"""Shared HTTP retry & exponential backoff helper for external job APIs."""
from __future__ import annotations

import logging
import random
import time
from typing import Any, Callable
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
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)

RETRYABLE_HTTP_STATUSES = (429, 502, 503, 504)
RETRYABLE_EXCEPTIONS = (httpx.TimeoutException, httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError)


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
    host = (urlsplit(url).hostname or "").lower()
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
