from datetime import datetime, timedelta, timezone
import ipaddress
import json
import logging
import re
import socket

logger = logging.getLogger(__name__)
from typing import Callable, Optional
from urllib.parse import urlsplit
from pydantic import BaseModel
from sqlmodel import Session, select

from ..models import Company, DomainCooldown, Job, JobSource, Profile, RawIngestionEvent, SyncRun, TimelineEvent, utcnow
from .app_config import get_personal_config
from .ats import canonicalize_url, compute_dedup_hash, detect_ats_type, infer_work_mode, normalize_bengaluru_location, strip_title_job_id
from .classifier import classify_company
from .company_catalog import record_detected_company, refresh_company_catalog_cache
from .company_intel import build_job_enrichment, canonicalize_company_name, compute_jd_fingerprint, infer_company_domain, jd_jaccard_similarity, parse_salary_range
from .scoring import evaluate_location_match, extract_requirements_section, hard_mismatch_code, is_bad_apply_domain, is_go_role, score_job

_SNIPPET_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_SNIPPET_PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-()]{8,}\d)")


def _sanitize_match_snippet(text: str) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    clean = _SNIPPET_EMAIL_RE.sub("[redacted-email]", clean)
    clean = _SNIPPET_PHONE_RE.sub("[redacted-phone]", clean)
    return clean[:300]


def _extract_match_snippet(reason_code: str, bad_msg: str, title: str, jd_raw: str) -> str:
    """Return a bounded (<=300c) PII-scrubbed matched clause explaining a hard-gate rejection."""
    if reason_code not in {"yoe_ceiling", "competing_lang", "hard_mismatch_jd"}:
        return ""
    req_sec = extract_requirements_section(jd_raw or "") or (jd_raw or "")
    lines = [ln.strip() for ln in re.split(r"[\n.;]+", req_sec) if ln.strip()]
    if reason_code == "yoe_ceiling":
        for ln in lines:
            if re.search(r"\b\d{1,2}\s*(?:\+|[-–to]+\s*\d{1,2})?\s*(?:years?|yrs?)\b", ln, re.I):
                return _sanitize_match_snippet(ln)
    # Search for keywords referenced in the human reason message (e.g. "Java", "C++", "SAP")
    reason_tokens = [
        tok for tok in re.findall(r"[A-Za-z0-9#+.]{2,}", bad_msg or "")
        if tok.lower() not in {"requires", "years", "above", "your", "stretch", "ceiling", "primary", "stack", "role", "custom", "mismatch", "competing", "language", "backend", "with", "and", "the", "for", "not", "this", "from"}
    ]
    if reason_tokens:
        for ln in lines:
            ln_low = ln.lower()
            if any(tok.lower() in ln_low for tok in reason_tokens):
                return _sanitize_match_snippet(ln)
    return _sanitize_match_snippet(bad_msg or title)

MAX_RAW_EVENTS_PER_REASON = {
    "not_blr": 3,
    "title_miss": 3,
    "missing_fields": 5,
}
DEFAULT_MAX_RAW_EVENTS_PER_REASON = 5

PostIngestAtsHook = Callable[[Session, str, str, Optional[Profile]], Optional[Company]]
_POST_INGEST_ATS_HOOK: Optional[PostIngestAtsHook] = None


def register_post_ingest_ats_hook(hook: Optional[PostIngestAtsHook]) -> None:
    """Register the callback invoked when ingestion or aggregators discover an official ATS URL."""
    global _POST_INGEST_ATS_HOOK
    _POST_INGEST_ATS_HOOK = hook


def notify_discovered_ats_url(
    session: Session,
    url: str,
    company_name: str,
    profile: Optional[Profile] = None,
) -> Optional[Company]:
    """Invoke the registered post-ingest ATS registration hook, if configured."""
    if _POST_INGEST_ATS_HOOK is None:
        return None
    return _POST_INGEST_ATS_HOOK(session, url, company_name, profile)

APPLY_KIND_RANK = {
    "direct_ats": 3,
    "board": 2,
    "aggregator": 1,
}

# JSearch is strictly additive with LOWER precedence than Direct ATS, Enterprise Portals, and SerpApi.
SOURCE_PRECEDENCE = {
    "ats_sync": 5,
    "greenhouse": 5,
    "lever": 5,
    "ashby": 5,
    "smartrecruiters": 5,
    "workable": 5,
    "recruitee": 5,
    "rippling_ats": 5,
    "amazon_jobs": 4,
    "atlassian_careers": 4,
    "eightfold_pcsx": 4,
    "phenom_official": 4,
    "sitemap_jsonld": 4,
    "jsonld_sitemap": 4,
    "jibe_official": 4,
    "oracle_cloud": 4,
    "clipper": 4,
    "serpapi_workday": 3,
    "serpapi_gjobs": 3,
    "manual": 3,
    "gmail_alert": 2,
    "email": 2,
    "gemini_search": 2,
    "jsearch": 1,
}


class RawJobPosting(BaseModel):
    source_name: str
    sub_source: Optional[str] = None
    external_id: str = ""
    company_name: str
    title: str
    location: str = ""
    work_mode: str = "unknown"
    apply_url: str
    source_url: str = ""
    salary_text: str = ""
    jd_raw: str = ""
    ats_type: str = ""
    date_posted: Optional[datetime] = None
    valid_through: Optional[datetime] = None
    primary_apply_kind: str = "direct_ats"  # direct_ats | board | aggregator
    location_confidence: str = ""  # exact | review | ""


def ensure_public_http_url(raw_url: str) -> str:
    """Reject non-http(s) URLs and private/loopback/link-local hosts (SSRF protection).

    Note: Python validates DNS ahead of httpx connect (TOCTOU DNS-rebinding limit);
    use Go Fetcher's DialControl when socket-level IP pinning is required.
    """
    cleaned = (raw_url or "").strip()
    parts = urlsplit(cleaned)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError("URL must be a valid public http:// or https:// URL.")
    host = parts.hostname.rstrip(".").lower()
    if not host:
        raise ValueError("URL must be a valid public http:// or https:// URL.")
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        raise ValueError("Refusing to fetch private or local host.")
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if not ip.is_global:
                raise ValueError("Refusing to fetch non-public IP address.")
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve host '{host}': {exc}") from exc
    return cleaned


def _ensure_tz(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def is_domain_in_cooldown(session: Session, domain: str) -> DomainCooldown | None:
    dom = domain.lower().strip()
    row = session.exec(select(DomainCooldown).where(DomainCooldown.domain == dom)).first()
    if not row:
        return None
    until = _ensure_tz(row.cooldown_until)
    if until and until > utcnow():
        return row
    return None


def trip_domain_cooldown(
    session: Session,
    domain: str,
    *,
    status_code: int = 429,
    hours: int = 6,
    reason: str = "",
    commit: bool = True,
) -> None:
    dom = domain.lower().strip()
    until = utcnow() + timedelta(hours=hours)
    row = session.exec(select(DomainCooldown).where(DomainCooldown.domain == dom)).first()
    if not row:
        row = DomainCooldown(domain=dom, cooldown_until=until, last_status_code=status_code, reason=reason)
    else:
        row.cooldown_until = until
        row.last_status_code = status_code
        row.reason = reason
        row.updated_at = utcnow()
    session.add(row)
    if commit:
        session.commit()
    else:
        session.flush()


def clear_domain_cooldown(session: Session, domain: str) -> None:
    dom = domain.lower().strip()
    row = session.exec(select(DomainCooldown).where(DomainCooldown.domain == dom)).first()
    if row:
        session.delete(row)
        session.commit()


def _attach_job_source(
    session: Session,
    *,
    job_id: int,
    source_name: str,
    source_url: str,
    external_id: str,
    now: datetime,
    sub_source: Optional[str] = None,
) -> bool:
    existing = session.exec(
        select(JobSource).where(
            JobSource.job_id == job_id,
            JobSource.source_name == source_name,
            JobSource.source_url == source_url,
        )
    ).first()
    if existing:
        existing.seen_at = now
        if sub_source and not existing.sub_source:
            existing.sub_source = sub_source
        session.add(existing)
        return False
    session.add(JobSource(
        job_id=job_id,
        source_name=source_name,
        sub_source=sub_source,
        source_url=source_url,
        external_id=external_id,
        seen_at=now,
    ))
    return True


class RejectionCollector:
    """Tracks 100% exact filter_reason counts plus bounded Bronze sample events for debugging."""

    def __init__(self, source_name: str, company_name: str = "") -> None:
        self.source_name = source_name
        self.company_name = company_name
        self.counts: dict[str, int] = {}
        self._sample_counts: dict[str, int] = {}
        self.samples: list[dict[str, str]] = []
        self.page_logs: list[dict[str, object]] = []
        self.total_available: int | None = None
        self.pagination_stop_reason: str = ""
        self.pagination_truncated: bool = False

    def record_page(
        self,
        page: int,
        *,
        offset: int = 0,
        returned: int = 0,
        matched: int | None = None,
        total_available: int | None = None,
        label: str = "",
        note: str = "",
    ) -> None:
        """Record a separate per-page fetch entry and emit a standalone structured log line."""
        if total_available is not None and total_available >= 0:
            self.total_available = max(self.total_available or 0, int(total_available))
        entry: dict[str, object] = {
            "page": int(page),
            "offset": int(offset),
            "returned": int(returned),
        }
        if matched is not None:
            entry["matched"] = int(matched)
        if total_available is not None:
            entry["total_available"] = int(total_available)
        if label:
            entry["label"] = label[:40]
        if note:
            entry["note"] = note[:80]
        self.page_logs.append(entry)
        logger.info(
            "[page] %s · %s%s p%d (offset=%d): returned=%d%s%s%s",
            self.source_name,
            self.company_name or "—",
            f" [{label}]" if label else "",
            int(page),
            int(offset),
            int(returned),
            f" matched={matched}" if matched is not None else "",
            f"/{total_available}" if total_available is not None else "",
            f" ({note})" if note else "",
        )

    def finish_pagination(
        self,
        *,
        stop_reason: str = "exhausted",
        total_available: int | None = None,
        total_returned: int | None = None,
    ) -> None:
        if total_available is not None and total_available >= 0:
            self.total_available = max(self.total_available or 0, int(total_available))
        self.pagination_stop_reason = stop_reason
        seen = int(total_returned) if total_returned is not None else sum(int(p.get("returned") or 0) for p in self.page_logs)
        self.pagination_truncated = bool(
            stop_reason in {"cap_reached", "rate_limited_429"}
            or (self.total_available is not None and self.total_available > 0 and seen < self.total_available)
        )
        if self.pagination_truncated:
            logger.warning(
                "[page] %s · %s truncated (%s): returned=%d total_available=%s across %d page(s)",
                self.source_name,
                self.company_name or "—",
                stop_reason,
                seen,
                self.total_available,
                len(self.page_logs),
            )

    def page_logs_json(self) -> str:
        if not self.page_logs:
            return "{}"
        seen = sum(int(p.get("returned") or 0) for p in self.page_logs)
        return json.dumps({
            "pages": self.page_logs,
            "pages_fetched": len(self.page_logs),
            "total_returned": seen,
            "total_available": self.total_available,
            "stop_reason": self.pagination_stop_reason or "exhausted",
            "truncated": self.pagination_truncated,
        })

    def add(
        self,
        reason: str,
        *,
        company_name: str = "",
        external_id: str = "",
        url: str = "",
        title_raw: str = "",
        location_raw: str = "",
        match_snippet: str = "",
    ) -> None:
        key = (reason or "unknown").strip()
        self.counts[key] = self.counts.get(key, 0) + 1
        cap = MAX_RAW_EVENTS_PER_REASON.get(key, DEFAULT_MAX_RAW_EVENTS_PER_REASON)
        cur = self._sample_counts.get(key, 0)
        if cur < cap:
            self._sample_counts[key] = cur + 1
            sample: dict[str, str] = {
                "source_name": self.source_name,
                "company_name": (company_name or self.company_name)[:160],
                "external_id": (external_id or "")[:120],
                "url": (url or "")[:500],
                "title_raw": (title_raw or "")[:240],
                "location_raw": (location_raw or "")[:240],
                "filter_reason": key,
            }
            if match_snippet:
                sample["match_snippet"] = _sanitize_match_snippet(match_snippet)
            self.samples.append(sample)

    def merge(self, other: "RejectionCollector | None") -> None:
        if not other:
            return
        for k, v in other.counts.items():
            self.counts[k] = self.counts.get(k, 0) + int(v)
        for s in other.samples:
            key = s["filter_reason"]
            cap = MAX_RAW_EVENTS_PER_REASON.get(key, DEFAULT_MAX_RAW_EVENTS_PER_REASON)
            cur = self._sample_counts.get(key, 0)
            if cur < cap:
                self._sample_counts[key] = cur + 1
                self.samples.append(s)


def prune_raw_ingestion_events(session: Session, *, ttl_days: int = 3) -> int:
    """Delete Bronze raw rejection samples older than ttl_days."""
    cutoff = utcnow() - timedelta(days=max(1, int(ttl_days)))
    rows = session.exec(select(RawIngestionEvent).where(RawIngestionEvent.fetched_at < cutoff)).all()
    for r in rows:
        session.delete(r)
    if rows:
        session.commit()
    return len(rows)


def prune_noop_sync_runs(session: Session, *, ttl_days: int = 3) -> int:
    """Delete successful no-op SyncRun rows (0 added, 0 merged, 0 expired) older than ttl_days."""
    cutoff = utcnow() - timedelta(days=max(1, int(ttl_days)))
    rows = session.exec(
        select(SyncRun).where(
            SyncRun.started_at < cutoff,
            SyncRun.status == "ok",
            SyncRun.added == 0,
            SyncRun.merged == 0,
            SyncRun.expired == 0,
        )
    ).all()
    for r in rows:
        session.delete(r)
    if rows:
        session.commit()
    return len(rows)


def record_sync_run(
    session: Session,
    *,
    source_name: str,
    company_id: int | None = None,
    company_name: str = "",
    status: str = "ok",
    fetched: int = 0,
    added: int = 0,
    merged: int = 0,
    filtered: int = 0,
    expired: int = 0,
    duration_ms: int = 0,
    error: str = "",
    rejection_counts: dict[str, int] | None = None,
    rejection_samples: list[dict[str, str]] | None = None,
    page_logs_json: str = "{}",
    commit: bool = True,
) -> SyncRun:
    run = SyncRun(
        source_name=source_name,
        company_id=company_id,
        company_name=company_name,
        status=status,
        fetched=fetched,
        added=added,
        merged=merged,
        filtered=filtered,
        expired=expired,
        duration_ms=duration_ms,
        error=error[:500],
        rejection_counts_json=json.dumps(rejection_counts or {}),
        page_logs_json=page_logs_json or "{}",
        started_at=utcnow(),
    )
    session.add(run)
    if commit:
        session.commit()
        session.refresh(run)
    else:
        session.flush()
    if rejection_samples and run.id is not None:
        now = utcnow()
        supports_snippet = "match_snippet" in getattr(RawIngestionEvent, "model_fields", {})
        events = []
        for s in rejection_samples:
            ev_kwargs: dict[str, object] = {
                "sync_run_id": run.id,
                "source_name": str(s.get("source_name") or source_name)[:80],
                "company_name": str(s.get("company_name") or company_name)[:160],
                "external_id": str(s.get("external_id") or "")[:120],
                "url": str(s.get("url") or "")[:500],
                "title_raw": str(s.get("title_raw") or "")[:240],
                "location_raw": str(s.get("location_raw") or "")[:240],
                "filter_reason": str(s.get("filter_reason") or "unknown")[:60],
                "fetched_at": now,
            }
            if supports_snippet:
                ev_kwargs["match_snippet"] = str(s.get("match_snippet") or "")[:300]
            events.append(RawIngestionEvent(**ev_kwargs))
        session.add_all(events)
        if commit:
            session.commit()
        else:
            session.flush()
    return run


def ingest_postings(
    session: Session,
    postings: list[RawJobPosting],
    *,
    profile: Profile | None = None,
    company: Company | None = None,
    source_label: str = "ats_sync",
    exclude_blocked: bool = True,
    collector: RejectionCollector | None = None,
    commit: bool = True,
) -> dict[str, int]:
    """Unified ingestion with cross-source entity resolution, merge, classification, and scoring."""
    now = utcnow()
    pcfg = get_personal_config(session)
    added = 0
    merged = 0
    skipped_duplicates = 0
    filtered_out = 0
    seen_canonical_urls: set[str] = set()
    catalog_dirty = False
    active_by_canon_co: dict[str, list[Job]] | None = None
    co_by_low: dict[str, Company] | None = None
    co_by_canon: dict[str, Company] | None = None

    def _lookup_company(name: str) -> Company | None:
        nonlocal co_by_low, co_by_canon
        if co_by_low is None or co_by_canon is None:
            co_by_low = {}
            co_by_canon = {}
            all_cos = session.exec(select(Company)).all()
            # Prefer watchlisted boards, then lowest id for determinism
            all_cos.sort(key=lambda c: (0 if c.is_watchlisted else 1, c.id or 0))
            for c in all_cos:
                low_k = (c.name or "").strip().lower()
                if low_k and low_k not in co_by_low:
                    co_by_low[low_k] = c
                ck = canonicalize_company_name(c.name)
                if ck and ck not in co_by_canon:
                    co_by_canon[ck] = c
        low_q = (name or "").strip().lower()
        if low_q in co_by_low:
            return co_by_low[low_q]
        canon_q = canonicalize_company_name(name)
        return co_by_canon.get(canon_q) if canon_q else None

    for raw in postings:
        if not raw.title.strip() or not raw.apply_url.strip():
            continue

        canon_apply = canonicalize_url(raw.apply_url)
        canon_src = canonicalize_url(raw.source_url or raw.apply_url)
        if not canon_apply:
            continue
        seen_canonical_urls.add(canon_apply)

        norm_location = normalize_bengaluru_location(raw.location)
        clean_title = strip_title_job_id(raw.title.strip()) or raw.title.strip()
        canon_company = canonicalize_company_name(raw.company_name) or raw.company_name.strip()
        dedup_hash = compute_dedup_hash(canon_company, clean_title, norm_location)
        # Fallback match across aggregator vs direct ATS when location text differs slightly
        city_token = norm_location.split(",")[0].strip() if norm_location else ""
        city_hash = compute_dedup_hash(canon_company, clean_title, city_token) if city_token else dedup_hash
        jd_fp = compute_jd_fingerprint(canon_company, raw.jd_raw)

        existing = session.exec(
            select(Job).where(
                (Job.canonical_url == canon_apply)
                | (Job.dedup_hash == dedup_hash)
                | (Job.dedup_hash == city_hash)
            )
        ).first()
        if not existing and jd_fp:
            existing = session.exec(
                select(Job).where(Job.jd_fingerprint == jd_fp)
            ).first()
        # Sprint 3 near-duplicate JD clustering (5-gram token Jaccard >= 0.88 inside same canonical company)
        if not existing and len((raw.jd_raw or "").strip()) >= 350:
            if active_by_canon_co is None:
                active_by_canon_co = {}
                for cand in session.exec(select(Job).where(Job.is_active == True)).all():  # noqa: E712
                    if len((cand.jd_raw or "").strip()) >= 350:
                        ckey = canonicalize_company_name(cand.company_name)
                        active_by_canon_co.setdefault(ckey, []).append(cand)
            for cand in active_by_canon_co.get(canon_company, ()):
                if jd_jaccard_similarity(cand.jd_raw, raw.jd_raw, n=5) >= 0.88:
                    existing = cand
                    break

        ats_type = raw.ats_type or detect_ats_type(canon_apply)
        work_mode = raw.work_mode if raw.work_mode != "unknown" else infer_work_mode(raw.location, raw.jd_raw)
        watch_co = company or _lookup_company(raw.company_name)
        if watch_co and not watch_co.domain_tag:
            watch_co.domain_tag = infer_company_domain(watch_co.name, watch_co.notes)
            session.add(watch_co)
        comp_type, comp_reason = classify_company(
            profile,
            company_name=raw.company_name,
            jd_raw=raw.jd_raw,
            watchlisted_company=watch_co,
        )
        # Dynamically learn newly detected service firms (from JD staffing phrases) or watchlisted product boards
        if comp_type == "service" and comp_reason.startswith("JD contains consulting/staffing phrase:"):
            if record_detected_company(session, raw.company_name, "service", origin="auto_jd_signal", reason=comp_reason):
                catalog_dirty = True
        elif comp_type == "established_product" and comp_reason.startswith("On your target product-company watchlist"):
            if record_detected_company(session, raw.company_name, "established_product", origin="auto_watchlist", reason=comp_reason):
                catalog_dirty = True

        if existing:
            changed = False
            incoming_prec = SOURCE_PRECEDENCE.get(raw.source_name, 2)
            existing_prec = SOURCE_PRECEDENCE.get(existing.source, 2)
            lower_prec = incoming_prec < existing_prec

            # Upgrade apply_url if higher apply kind (e.g. verified direct ATS beats aggregator redirect)
            new_rank = APPLY_KIND_RANK.get(raw.primary_apply_kind, 1)
            old_rank = APPLY_KIND_RANK.get(existing.primary_apply_kind or "board", 2)
            if new_rank > old_rank:
                existing.apply_url = canon_apply
                existing.primary_apply_kind = raw.primary_apply_kind
                if ats_type != "custom":
                    existing.ats_type = ats_type
                changed = True

            if existing.company_id is None and watch_co is not None and watch_co.id is not None:
                existing.company_id = watch_co.id
                changed = True

            # Lower-precedence sources (e.g. jsearch) may ONLY fill missing JD or upgrade apply_url to direct_ats!
            if lower_prec:
                if len((existing.jd_raw or "").strip()) < 100 and len((raw.jd_raw or "").strip()) > len((existing.jd_raw or "").strip()) + 50:
                    existing.jd_raw = raw.jd_raw.strip()
                    changed = True
            else:
                # Keep longest/richest JD snapshot
                if len((raw.jd_raw or "").strip()) > len((existing.jd_raw or "").strip()) + 50:
                    existing.jd_raw = raw.jd_raw.strip()
                    changed = True
                if not existing.salary_text and raw.salary_text:
                    existing.salary_text = raw.salary_text.strip()
                    changed = True
                if norm_location and (not existing.location or existing.location != norm_location):
                    existing.location = norm_location
                    changed = True
                if (existing.work_mode or "unknown") == "unknown" and work_mode != "unknown":
                    existing.work_mode = work_mode
                    changed = True
                if existing.date_posted is None and raw.date_posted is not None:
                    existing.date_posted = raw.date_posted
                    changed = True
                if raw.valid_through is not None:
                    existing.valid_through = raw.valid_through

            if existing.salary_text and (existing.salary_min is None or existing.salary_max is None):
                s_min, s_max, s_cur = parse_salary_range(existing.salary_text)
                if s_min is not None and s_max is not None:
                    existing.salary_min = int(round(s_min))
                    existing.salary_max = int(round(s_max))
                    existing.salary_currency = s_cur
                    changed = True

            # Repost & seen velocity tracking
            if existing.is_active is False:
                existing.repost_count = int(existing.repost_count or 0) + 1
                existing.closed_at = None
                changed = True
            elif not lower_prec and existing.date_posted is not None and raw.date_posted is not None:
                old_dp = _ensure_tz(existing.date_posted)
                new_dp = _ensure_tz(raw.date_posted)
                if old_dp and new_dp and (new_dp - old_dp).days >= 7:
                    existing.repost_count = int(existing.repost_count or 0) + 1
                    existing.date_posted = raw.date_posted
                    changed = True

            if jd_fp and not existing.jd_fingerprint:
                existing.jd_fingerprint = jd_fp
            if existing.first_seen_at is None:
                existing.first_seen_at = existing.discovered_at or now
            existing.seen_count = int(existing.seen_count or 1) + 1
            existing.last_seen_at = now
            if SOURCE_PRECEDENCE.get(raw.source_name, 2) >= 4:
                existing.last_seen_in_feed_at = now
                existing.missed_sync_count = 0
                existing.listing_closed = False
            existing.is_active = True
            if existing.company_type == "unknown" and comp_type != "unknown":
                existing.company_type = comp_type
                existing.company_type_reason = comp_reason

            prev_verdict = None
            prev_emb_sim = None
            try:
                prev_details = json.loads(existing.match_details_json or "{}")
                if isinstance(prev_details, dict):
                    prev_verdict = prev_details.get("ai_verdict")
                    raw_emb = prev_details.get("embedding_sim")
                    if raw_emb is not None:
                        prev_emb_sim = float(raw_emb)
            except (json.JSONDecodeError, TypeError, ValueError):
                prev_verdict = None
            try:
                prev_enr = json.loads(existing.enrichment_json or "{}")
            except (json.JSONDecodeError, TypeError):
                prev_enr = {}
            enr_dict = build_job_enrichment(
                company_name=existing.company_name,
                title=existing.title,
                jd_raw=existing.jd_raw,
                salary_text=existing.salary_text,
                date_posted=existing.date_posted,
                discovered_at=existing.discovered_at,
                existing=prev_enr if isinstance(prev_enr, dict) else {},
                ai_verdict=prev_verdict,
                cfg=pcfg,
            )
            if changed:
                score, details = score_job(
                    profile,
                    company_name=existing.company_name,
                    title=existing.title,
                    location=existing.location,
                    work_mode=existing.work_mode,
                    jd_raw=existing.jd_raw,
                    salary_text=existing.salary_text,
                    date_posted=existing.date_posted,
                    primary_apply_kind=existing.primary_apply_kind or "board",
                    company_type=existing.company_type or "unknown",
                    existing_ai_verdict=prev_verdict,
                    cfg=pcfg,
                    comp_tier=str(enr_dict.get("comp_tier") or ""),
                    est_25l_plus=bool(enr_dict.get("est_25l_plus")),
                    embedding_sim=prev_emb_sim,
                )
                existing.match_score = score
                existing.match_details_json = json.dumps(details)
                existing.updated_at = now
            existing.enrichment_json = json.dumps(enr_dict)

            session.add(existing)
            new_source = _attach_job_source(
                session,
                job_id=existing.id,  # type: ignore[arg-type]
                source_name=raw.source_name,
                sub_source=raw.sub_source,
                source_url=canon_src,
                external_id=raw.external_id,
                now=now,
            )
            if source_label in {"gmail_alert", "serpapi_gjobs", "serpapi_workday", "jsearch", "jsonld_sitemap", "sitemap_jsonld"}:
                try:
                    notify_discovered_ats_url(session, canon_apply, raw.company_name, profile)
                except Exception:
                    pass
            if new_source or changed:
                merged += 1
            else:
                skipped_duplicates += 1
            continue

        enr_preview = build_job_enrichment(
            company_name=raw.company_name.strip(),
            title=clean_title,
            jd_raw=raw.jd_raw.strip(),
            salary_text=raw.salary_text.strip(),
            date_posted=raw.date_posted,
            discovered_at=now,
            location_confidence=raw.location_confidence,
            cfg=pcfg,
        )
        score, details = score_job(
            profile,
            company_name=raw.company_name,
            title=raw.title,
            location=raw.location,
            work_mode=work_mode,
            jd_raw=raw.jd_raw,
            salary_text=raw.salary_text,
            date_posted=raw.date_posted,
            primary_apply_kind=raw.primary_apply_kind,
            company_type=comp_type,
            cfg=pcfg,
            comp_tier=str(enr_preview.get("comp_tier") or ""),
            est_25l_plus=bool(enr_preview.get("est_25l_plus")),
        )
        if exclude_blocked and (details.get("blocked") or comp_type == "service"):
            filtered_out += 1
            if collector:
                collector.add(
                    "blocked_company" if details.get("blocked") else "service_company",
                    company_name=raw.company_name,
                    external_id=raw.external_id,
                    url=canon_apply,
                    title_raw=raw.title,
                    location_raw=raw.location,
                )
            continue
        loc_conf = raw.location_confidence
        if source_label in {"serpapi_gjobs", "serpapi_workday", "jsearch", "gemini_search"}:
            if is_bad_apply_domain(canon_apply):
                filtered_out += 1
                if collector:
                    collector.add(
                        "bad_domain",
                        company_name=raw.company_name,
                        external_id=raw.external_id,
                        url=canon_apply,
                        title_raw=raw.title,
                        location_raw=raw.location,
                    )
                continue
            go_keep = is_go_role(raw.title, raw.jd_raw, cfg=pcfg)
            if comp_type == "service":
                filtered_out += 1
                if collector:
                    collector.add(
                        "service_company",
                        company_name=raw.company_name,
                        external_id=raw.external_id,
                        url=canon_apply,
                        title_raw=raw.title,
                        location_raw=raw.location,
                    )
                continue
            if not go_keep:
                bad_jd, bad_msg, bad_code = hard_mismatch_code(raw.title, raw.jd_raw, cfg=pcfg)
                if bad_jd:
                    filtered_out += 1
                    if collector:
                        eff_code = bad_code or "hard_mismatch_jd"
                        collector.add(
                            eff_code,
                            company_name=raw.company_name,
                            external_id=raw.external_id,
                            url=canon_apply,
                            title_raw=raw.title,
                            location_raw=raw.location,
                            match_snippet=_extract_match_snippet(eff_code, bad_msg, raw.title, raw.jd_raw),
                        )
                    continue
            if profile and any(k in (profile.preferred_locations_json or "").lower() for k in ("bengaluru", "bangalore")):
                if raw.location:
                    loc_ok, detected_conf = evaluate_location_match(raw.location, raw.jd_raw, cfg=pcfg)
                    if not loc_ok:
                        filtered_out += 1
                        if collector:
                            collector.add(
                                "not_blr",
                                company_name=raw.company_name,
                                external_id=raw.external_id,
                                url=canon_apply,
                                title_raw=raw.title,
                                location_raw=raw.location,
                            )
                        continue
                    loc_conf = loc_conf or detected_conf

        enr = enr_preview if loc_conf == raw.location_confidence else build_job_enrichment(
            company_name=raw.company_name.strip(),
            title=clean_title,
            jd_raw=raw.jd_raw.strip(),
            salary_text=raw.salary_text.strip(),
            date_posted=raw.date_posted,
            discovered_at=now,
            location_confidence=loc_conf,
            cfg=pcfg,
        )
        sal_min_f, sal_max_f, sal_cur = parse_salary_range(raw.salary_text)
        job = Job(
            company_id=watch_co.id if watch_co else None,
            company_name=raw.company_name.strip(),
            title=clean_title,
            location=norm_location,
            work_mode=work_mode,
            salary_text=raw.salary_text.strip(),
            salary_min=int(round(sal_min_f)) if sal_min_f is not None else None,
            salary_max=int(round(sal_max_f)) if sal_max_f is not None else None,
            salary_currency=sal_cur,
            canonical_url=canon_apply,
            apply_url=canon_apply,
            dedup_hash=city_hash if city_token else dedup_hash,
            jd_fingerprint=jd_fp,
            source=source_label,
            sub_source=raw.sub_source,
            ats_type=ats_type,
            external_id=raw.external_id,
            jd_raw=raw.jd_raw.strip(),
            status="discovered",
            match_score=score,
            match_details_json=json.dumps(details),
            date_posted=raw.date_posted,
            valid_through=raw.valid_through,
            last_seen_at=now,
            last_seen_in_feed_at=now if SOURCE_PRECEDENCE.get(raw.source_name, 2) >= 4 else None,
            missed_sync_count=0,
            listing_closed=False,
            first_seen_at=now,
            seen_count=1,
            repost_count=0,
            is_active=True,
            company_type=comp_type,
            company_type_reason=comp_reason,
            primary_apply_kind=raw.primary_apply_kind,
            enrichment_json=json.dumps(enr),
            discovered_at=now,
            updated_at=now,
        )
        session.add(job)
        session.flush()
        if active_by_canon_co is not None and len((job.jd_raw or "").strip()) >= 350:
            active_by_canon_co.setdefault(canon_company, []).append(job)
        _attach_job_source(
            session,
            job_id=job.id,  # type: ignore[arg-type]
            source_name=raw.source_name,
            sub_source=raw.sub_source,
            source_url=canon_src,
            external_id=raw.external_id,
            now=now,
        )
        if source_label in {"gmail_alert", "serpapi_gjobs", "serpapi_workday", "jsearch", "jsonld_sitemap", "sitemap_jsonld"}:
            try:
                p_co = notify_discovered_ats_url(session, canon_apply, raw.company_name, profile)
                if p_co and job.company_id is None:
                    job.company_id = p_co.id
                    session.add(job)
            except Exception:
                pass
        session.add(TimelineEvent(
            job_id=job.id,  # type: ignore[arg-type]
            event_type="sync",
            summary=f"Ingested via {raw.source_name} ({ats_type}).",
            occurred_at=now,
        ))
        added += 1

    if commit:
        session.commit()
    else:
        session.flush()
    if catalog_dirty:
        refresh_company_catalog_cache(session)
    return {
        "added": added,
        "merged": merged,
        "skipped_duplicates": skipped_duplicates,
        "filtered_out": filtered_out,
        "seen_urls_count": len(seen_canonical_urls),
    }
