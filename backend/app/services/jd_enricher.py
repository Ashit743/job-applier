import asyncio
import html
import json
import re
import time
from typing import Any, Callable
from urllib.parse import urlsplit
import httpx
from sqlmodel import Session, select

from ..models import Application, Job, Profile, TimelineEvent, utcnow
from .app_config import get_personal_config
from .ats import infer_work_mode
from .ats_sync import strip_html
from .company_intel import _TRACKED_STATUSES, build_job_enrichment, compute_jd_fingerprint
from .http_utils import (
    HostRateLimiter,
    NEVER_FETCH_HOSTS,
    SYNC_EIGHTFOLD_PACER,
    SyncHostPacer,
    async_safe_http_get,
    create_async_http_client,
    eightfold_portal_target,
    is_blocked_board_host,
    is_eightfold_host,
    safe_http_get,
)
from .ingestion import ensure_public_http_url, is_domain_in_cooldown, trip_domain_cooldown
from .scoring import score_job


def _mark_closed_listing(session: Session, job: Job) -> None:
    """Mark a 404/410 listing closed. Deactivate only discovered rows with no Application."""
    now = utcnow()
    was_closed = bool(job.listing_closed)
    job.listing_closed = True
    has_app = (
        job.id is not None
        and session.exec(select(Application.id).where(Application.job_id == job.id).limit(1)).first() is not None
    )
    if not was_closed and job.id is not None:
        session.add(TimelineEvent(
            job_id=job.id,
            event_type="auto_expired",
            summary="Official listing returned 404/410 during JD enrich.",
            occurred_at=now,
        ))
    if job.status == "discovered" and job.status not in _TRACKED_STATUSES and not has_app:
        job.is_active = False
        job.closed_at = now
    job.updated_at = now
    session.add(job)


HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
    "Accept": "application/json, text/html",
}

_FALLBACK_PHENOM_BASES: dict[str, str] = {
    "cisco": "https://careers.cisco.com",
    "adobe": "https://careers.adobe.com",
    "ge healthcare": "https://careers.gehealthcare.com",
    "hpe": "https://careers.hpe.com",
    "philips": "https://www.careers.philips.com",
    "mastercard": "https://careers.mastercard.com",
}


def _load_phenom_bases() -> dict[str, str]:
    try:
        from .enterprise_sync import PHENOM_BASES as ep_bases  # type: ignore[attr-defined]

        if isinstance(ep_bases, dict) and ep_bases:
            return {str(k).strip().lower(): str(v).rstrip("/") for k, v in ep_bases.items() if k and v}
    except (ImportError, AttributeError):
        pass
    try:
        from .enterprise_sync import get_enterprise_portals

        out: dict[str, str] = {}
        for portal in get_enterprise_portals():
            if portal.get("key") == "phenom_official":
                name = str(portal.get("company_name") or "").strip().lower()
                url = str(portal.get("url") or "").strip().rstrip("/")
                if name and url:
                    out[name] = url
        if out:
            return out
    except Exception:
        pass
    return dict(_FALLBACK_PHENOM_BASES)


PHENOM_BASES: dict[str, str] = _load_phenom_bases()


def _phenom_base_for(company_name: str) -> str:
    return PHENOM_BASES.get((company_name or "").strip().lower(), "")


def _smartrecruiters_target(apply_url: str) -> tuple[str, str] | None:
    m = re.search(r"jobs\.smartrecruiters\.com/([A-Za-z0-9._-]+)/(\d+)", apply_url or "", re.I)
    if not m:
        return None
    return m.group(1), m.group(2)


def _oracle_target(apply_url: str) -> tuple[str, str, str] | None:
    parts = urlsplit((apply_url or "").strip())
    host = (parts.hostname or "").lower()
    if not host.endswith(".oraclecloud.com"):
        return None
    m = re.search(
        r"/hcmUI/CandidateExperience/[^/]+/sites/([^/]+)/(?:job|jobs/preview)/(\d+)",
        parts.path,
        re.I,
    )
    if not m:
        return None
    return host, m.group(1), m.group(2)


def _workable_shortcode(apply_url: str) -> str:
    m = re.search(r"apply\.workable\.com/j/([A-Za-z0-9]+)", apply_url or "", re.I)
    return m.group(1) if m else ""


def _parse_smartrecruiters_detail(payload: dict[str, Any]) -> str:
    sections = ((payload.get("jobAd") or {}).get("sections")) or {}
    parts = [
        strip_html(str((sections.get(k) or {}).get("text") or ""))
        for k in ("companyDescription", "jobDescription", "qualifications", "additionalInformation")
        if isinstance(sections.get(k), dict) and (sections.get(k) or {}).get("text")
    ]
    return "\n\n".join(p for p in parts if p)


def _parse_oracle_detail(payload: dict[str, Any]) -> str:
    items = payload.get("items") or []
    if not items or not isinstance(items[0], dict):
        return ""
    di = items[0]
    parts = [
        strip_html(str(di.get(k) or ""))
        for k in ("ExternalDescriptionStr", "ExternalQualificationsStr", "ExternalResponsibilitiesStr")
        if di.get(k)
    ]
    return "\n\n".join(p for p in parts if p)


def _apply_enriched_jd(
    job: Job,
    full_jd: str,
    source_used: str,
    profile: Profile | None,
    pcfg: Any,
) -> None:
    job.jd_raw = full_jd.strip()
    job.jd_fingerprint = compute_jd_fingerprint(job.company_name, job.jd_raw)
    if (job.work_mode or "unknown") == "unknown":
        inferred_wm = infer_work_mode(job.location, job.jd_raw)
        if inferred_wm != "unknown":
            job.work_mode = inferred_wm
    existing_meta: dict[str, Any] = {}
    try:
        parsed_meta = json.loads(job.match_details_json or "{}")
        if isinstance(parsed_meta, dict):
            existing_meta = parsed_meta
    except json.JSONDecodeError:
        pass
    prev_enr: dict[str, Any] = {}
    try:
        parsed_enr = json.loads(job.enrichment_json or "{}")
        if isinstance(parsed_enr, dict):
            prev_enr = parsed_enr
    except json.JSONDecodeError:
        pass
    prev_enr["enrichment_source"] = source_used
    enr_dict = build_job_enrichment(
        company_name=job.company_name,
        title=job.title,
        jd_raw=job.jd_raw,
        salary_text=job.salary_text,
        date_posted=job.date_posted,
        discovered_at=job.discovered_at,
        repost_count=int(job.repost_count or 0),
        seen_count=int(job.seen_count or 1),
        existing=prev_enr,
        ai_verdict=existing_meta.get("ai_verdict"),
        cfg=pcfg,
    )
    prev_emb = existing_meta.get("embedding_sim")
    score, details = score_job(
        profile,
        company_name=job.company_name,
        title=job.title,
        location=job.location,
        work_mode=job.work_mode,
        jd_raw=job.jd_raw,
        salary_text=job.salary_text,
        date_posted=job.date_posted,
        primary_apply_kind=job.primary_apply_kind or "direct_ats",
        company_type=job.company_type or "unknown",
        existing_ai_verdict=existing_meta.get("ai_verdict"),
        cfg=pcfg,
        comp_tier=str(enr_dict.get("comp_tier") or ""),
        est_25l_plus=bool(enr_dict.get("est_25l_plus")),
        embedding_sim=float(prev_emb) if prev_emb is not None else None,
    )
    job.match_score = score
    job.match_details_json = json.dumps(details)
    job.enrichment_json = json.dumps(enr_dict)
    job.updated_at = utcnow()

JSONLD_RE = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S)


def _extract_jobposting_jsonld(html_text: str) -> dict[str, Any] | None:
    for m in JSONLD_RE.finditer(html_text or ""):
        raw = m.group(1).strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        candidates = obj if isinstance(obj, list) else (obj.get("@graph", [obj]) if isinstance(obj, dict) else [])
        for item in candidates:
            if isinstance(item, dict) and str(item.get("@type", "")).lower() == "jobposting":
                return item
    return None


def _enrich_amazon_job(client: httpx.Client, apply_url: str, external_id: str) -> str:
    m = re.search(r"/jobs/(\d+)", apply_url or "")
    jid = (m.group(1) if m else "") or (external_id if external_id.isdigit() else "")
    if not jid:
        return ""
    r = client.get(
        "https://www.amazon.jobs/en/search.json",
        params={"base_query": jid, "result_limit": 5},
    )
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code != 200:
        return ""
    for j in (r.json().get("jobs") or []):
        if str(j.get("id_icims") or "") == jid or f"/{jid}/" in str(j.get("job_path") or "") or str(j.get("id") or "") == jid:
            parts = [
                strip_html(str(j.get(k) or ""))
                for k in ("description", "basic_qualifications", "preferred_qualifications")
                if j.get(k)
            ]
            return "\n\n".join(p for p in parts if p)
    return ""


def _extract_phenom_req_id(apply_url: str, external_id: str) -> str:
    req_id = (external_id or "").strip()
    if req_id:
        return req_id
    m = re.search(r"_([A-Za-z0-9-]+)(?:/apply)?$", apply_url or "")
    return m.group(1) if m else ""


def _enrich_phenom_job(client: httpx.Client, company_name: str, apply_url: str, external_id: str) -> str:
    base = _phenom_base_for(company_name)
    if not base:
        return ""
    req_id = _extract_phenom_req_id(apply_url, external_id)
    if not req_id:
        return ""
    r = client.post(
        f"{base}/widgets",
        json={
            "lang": "en_us",
            "deviceType": "desktop",
            "country": "us",
            "pageName": "search-results",
            "ddoKey": "refineSearch",
            "from": 0,
            "jobs": True,
            "size": 3,
            "keywords": req_id,
            "global": True,
        },
        headers={**HEADERS, "Content-Type": "application/json"},
    )
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code != 200:
        return ""
    jobs = (((r.json().get("refineSearch") or {}).get("data")) or {}).get("jobs") or []
    seq = ""
    for j in jobs:
        if req_id.lower() in str(j.get("reqId") or "").lower() or req_id.lower() in str(j.get("applyUrl") or "").lower():
            seq = str(j.get("jobSeqNo") or "")
            break
    if not seq:
        return ""
    rd = client.post(
        f"{base}/widgets",
        json={"lang": "en_us", "deviceType": "desktop", "country": "us", "pageName": "job", "ddoKey": "jobDetail", "jobSeqNo": seq},
        headers={**HEADERS, "Content-Type": "application/json"},
    )
    if rd.status_code in (429, 403):
        rd.raise_for_status()
    if rd.status_code != 200:
        return ""
    job_obj = (((rd.json().get("jobDetail") or {}).get("data")) or {}).get("job") or {}
    desc = strip_html(str(job_obj.get("description") or ""))
    skills = ", ".join(str(s) for s in (job_obj.get("ml_skills") or [])[:25])
    return f"{desc}\n\nSkills: {skills}".strip() if (desc and skills) else desc


def _enrich_eightfold_job(
    client: httpx.Client,
    apply_url: str,
    external_id: str,
    *,
    company_name: str = "",
) -> str:
    target = eightfold_portal_target(apply_url, company_name)
    if target is None:
        return ""
    base, domain = target
    m = re.search(r"/job/(\d+)", apply_url)
    pid = m.group(1) if m else external_id
    if not pid:
        return ""
    r = client.get(f"{base}/api/pcsx/position_details", params={"position_id": pid, "domain": domain})
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code == 200:
        dd = r.json().get("data") or {}
        return strip_html(str(dd.get("jobDescription") or dd.get("description") or ""))
    return ""


def _enrich_smartrecruiters_job(client: httpx.Client, apply_url: str) -> tuple[str, bool]:
    target = _smartrecruiters_target(apply_url)
    if target is None:
        return "", False
    slug, pid = target
    r = safe_http_get(
        client,
        f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{pid}",
        allowed_host="api.smartrecruiters.com",
        max_redirects=2,
    )
    if r.status_code in (404, 410):
        return "", True
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code != 200:
        return "", False
    return _parse_smartrecruiters_detail(r.json() or {}), False


def _enrich_oracle_job(client: httpx.Client, apply_url: str) -> tuple[str, bool]:
    target = _oracle_target(apply_url)
    if target is None:
        return "", False
    host, site_number, rid = target
    r = safe_http_get(
        client,
        f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
        f"?onlyData=true&finder=ById;Id=%22{rid}%22,siteNumber={site_number}",
        allowed_host=host,
        max_redirects=2,
    )
    if r.status_code in (404, 410):
        return "", True
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code != 200:
        return "", False
    return _parse_oracle_detail(r.json() or {}), False


def _enrich_workable_job(client: httpx.Client, apply_url: str) -> tuple[str, bool]:
    sc = _workable_shortcode(apply_url)
    if not sc:
        return "", False
    return _enrich_via_jsonld(client, f"https://apply.workable.com/j/{sc}")


def _enrich_via_jsonld(client: httpx.Client, apply_url: str) -> tuple[str, bool]:
    """Polite single GET on direct official HTML page with per-hop SSRF/board checks; returns (jd_text, is_dead_404)."""
    if is_blocked_board_host(apply_url, NEVER_FETCH_HOSTS):
        return "", False
    try:
        r = safe_http_get(
            client,
            apply_url,
            max_redirects=4,
            blocked_hosts=NEVER_FETCH_HOSTS,
            url_validator=ensure_public_http_url,
        )
    except ValueError:
        return "", False
    if r.status_code in (404, 410):
        return "", True
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code != 200:
        return "", False
    jp = _extract_jobposting_jsonld(r.text)
    if jp and jp.get("description"):
        return strip_html(str(jp["description"])), False
    return "", False


_NEVER_FETCH_HOSTS = NEVER_FETCH_HOSTS


def try_enrich_single_job(
    session: Session,
    job: Job,
    profile: Profile | None,
    *,
    client_override: httpx.Client | None = None,
    pacer: SyncHostPacer | None = None,
) -> tuple[bool, bool, str]:
    """Attempt a polite official-source full-JD upgrade for ONE thin job before Gemini verification.

    Strictly skips LinkedIn/Naukri/Indeed/Instahyre/Workday hosts (zero scraping, zero 429 polling).
    Returns (enriched, is_dead, source_used).
    """
    apply_url = (job.apply_url or "").strip()
    low_url = apply_url.lower()
    if not apply_url or any(h in low_url for h in _NEVER_FETCH_HOSTS):
        return False, False, "skipped_board"
    if (job.primary_apply_kind or "") != "direct_ats":
        return False, False, "skipped_non_direct"
    host = (urlsplit(apply_url).hostname or "").lower()
    if host and is_domain_in_cooldown(session, host):
        return False, False, "cooldown"
    pcfg = get_personal_config(session)

    def _run(client: httpx.Client) -> tuple[bool, bool, str]:
        full_jd = ""
        is_dead = False
        source_used = ""
        try:
            if "amazon.jobs" in low_url:
                full_jd = _enrich_amazon_job(client, apply_url, job.external_id)
                source_used = "amazon_json"
            elif _phenom_base_for(job.company_name):
                full_jd = _enrich_phenom_job(client, job.company_name, apply_url, job.external_id)
                source_used = "phenom_jobDetail"
            elif is_eightfold_host(apply_url):
                active_pacer = pacer or SYNC_EIGHTFOLD_PACER
                with active_pacer.acquire(host or apply_url):
                    full_jd = _enrich_eightfold_job(client, apply_url, job.external_id, company_name=job.company_name)
                source_used = "eightfold_detail"
            elif _smartrecruiters_target(apply_url):
                full_jd, is_dead = _enrich_smartrecruiters_job(client, apply_url)
                source_used = "smartrecruiters_detail"
            elif _oracle_target(apply_url):
                full_jd, is_dead = _enrich_oracle_job(client, apply_url)
                source_used = "oracle_cloud_detail"
            elif _workable_shortcode(apply_url):
                full_jd, is_dead = _enrich_workable_job(client, apply_url)
                source_used = "workable_jsonld"
            else:
                full_jd, is_dead = _enrich_via_jsonld(client, apply_url)
                source_used = "jsonld"
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (429, 403) and host:
                trip_domain_cooldown(session, host, status_code=exc.response.status_code, hours=6, reason=f"HTTP {exc.response.status_code}")
            return False, False, f"http_{exc.response.status_code}"
        except Exception:
            return False, False, "error"

        if is_dead:
            _mark_closed_listing(session, job)
            session.commit()
            return False, True, source_used

        if full_jd and len(full_jd.strip()) > len((job.jd_raw or "").strip()) + 80:
            _apply_enriched_jd(job, full_jd, source_used, profile, pcfg)
            session.add(job)
            session.commit()
            return True, False, source_used
        return False, False, source_used

    if client_override is not None:
        return _run(client_override)
    with httpx.Client(timeout=12.0, headers=HEADERS) as client:
        return _run(client)


async def _async_enrich_amazon_job(client: httpx.AsyncClient, apply_url: str, external_id: str) -> str:
    m = re.search(r"/jobs/(\d+)", apply_url or "")
    jid = (m.group(1) if m else "") or (external_id if external_id.isdigit() else "")
    if not jid:
        return ""
    r = await client.get(
        "https://www.amazon.jobs/en/search.json",
        params={"base_query": jid, "result_limit": 5},
    )
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code != 200:
        return ""
    for j in (r.json().get("jobs") or []):
        if str(j.get("id_icims") or "") == jid or f"/{jid}/" in str(j.get("job_path") or "") or str(j.get("id") or "") == jid:
            parts = [
                strip_html(str(j.get(k) or ""))
                for k in ("description", "basic_qualifications", "preferred_qualifications")
                if j.get(k)
            ]
            return "\n\n".join(p for p in parts if p)
    return ""


async def _async_enrich_phenom_job(client: httpx.AsyncClient, company_name: str, apply_url: str, external_id: str) -> str:
    base = _phenom_base_for(company_name)
    if not base:
        return ""
    req_id = _extract_phenom_req_id(apply_url, external_id)
    if not req_id:
        return ""
    r = await client.post(
        f"{base}/widgets",
        json={
            "lang": "en_us",
            "deviceType": "desktop",
            "country": "us",
            "pageName": "search-results",
            "ddoKey": "refineSearch",
            "from": 0,
            "jobs": True,
            "size": 3,
            "keywords": req_id,
            "global": True,
        },
        headers={**HEADERS, "Content-Type": "application/json"},
    )
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code != 200:
        return ""
    jobs = (((r.json().get("refineSearch") or {}).get("data")) or {}).get("jobs") or []
    seq = ""
    for j in jobs:
        if req_id.lower() in str(j.get("reqId") or "").lower() or req_id.lower() in str(j.get("applyUrl") or "").lower():
            seq = str(j.get("jobSeqNo") or "")
            break
    if not seq:
        return ""
    rd = await client.post(
        f"{base}/widgets",
        json={"lang": "en_us", "deviceType": "desktop", "country": "us", "pageName": "job", "ddoKey": "jobDetail", "jobSeqNo": seq},
        headers={**HEADERS, "Content-Type": "application/json"},
    )
    if rd.status_code in (429, 403):
        rd.raise_for_status()
    if rd.status_code != 200:
        return ""
    job_obj = (((rd.json().get("jobDetail") or {}).get("data")) or {}).get("job") or {}
    desc = strip_html(str(job_obj.get("description") or ""))
    skills = ", ".join(str(s) for s in (job_obj.get("ml_skills") or [])[:25])
    return f"{desc}\n\nSkills: {skills}".strip() if (desc and skills) else desc


async def _async_enrich_eightfold_job(
    client: httpx.AsyncClient,
    apply_url: str,
    external_id: str,
    *,
    company_name: str = "",
) -> str:
    target = eightfold_portal_target(apply_url, company_name)
    if target is None:
        return ""
    base, domain = target
    m = re.search(r"/job/(\d+)", apply_url)
    pid = m.group(1) if m else external_id
    if not pid:
        return ""
    r = await client.get(f"{base}/api/pcsx/position_details", params={"position_id": pid, "domain": domain})
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code == 200:
        dd = r.json().get("data") or {}
        return strip_html(str(dd.get("jobDescription") or dd.get("description") or ""))
    return ""


async def _async_enrich_smartrecruiters_job(client: httpx.AsyncClient, apply_url: str) -> tuple[str, bool]:
    target = _smartrecruiters_target(apply_url)
    if target is None:
        return "", False
    slug, pid = target
    r = await async_safe_http_get(
        client,
        f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{pid}",
        max_redirects=2,
        blocked_hosts=NEVER_FETCH_HOSTS,
    )
    if r.status_code in (404, 410):
        return "", True
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code != 200:
        return "", False
    return _parse_smartrecruiters_detail(r.json() or {}), False


async def _async_enrich_oracle_job(client: httpx.AsyncClient, apply_url: str) -> tuple[str, bool]:
    target = _oracle_target(apply_url)
    if target is None:
        return "", False
    host, site_number, rid = target
    r = await async_safe_http_get(
        client,
        f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
        f"?onlyData=true&finder=ById;Id=%22{rid}%22,siteNumber={site_number}",
        max_redirects=2,
        blocked_hosts=NEVER_FETCH_HOSTS,
    )
    if r.status_code in (404, 410):
        return "", True
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code != 200:
        return "", False
    return _parse_oracle_detail(r.json() or {}), False


async def _async_enrich_workable_job(client: httpx.AsyncClient, apply_url: str) -> tuple[str, bool]:
    sc = _workable_shortcode(apply_url)
    if not sc:
        return "", False
    return await _async_enrich_via_jsonld(client, f"https://apply.workable.com/j/{sc}")


async def _async_enrich_via_jsonld(client: httpx.AsyncClient, apply_url: str) -> tuple[str, bool]:
    if is_blocked_board_host(apply_url, NEVER_FETCH_HOSTS):
        return "", False
    try:
        r = await async_safe_http_get(
            client,
            apply_url,
            max_redirects=4,
            blocked_hosts=NEVER_FETCH_HOSTS,
        )
    except ValueError:
        return "", False
    if r.status_code in (404, 410):
        return "", True
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code != 200:
        return "", False
    jp = _extract_jobposting_jsonld(r.text)
    if jp and jp.get("description"):
        return strip_html(str(jp["description"])), False
    return "", False


async def async_enrich_thin_jobs(
    session: Session,
    *,
    profile: Profile | None,
    limit: int = 25,
    max_jd_chars: int = 1000,
    on_progress: Callable[[int, int, str, str, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    client_override: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Bounded-concurrent JD enrichment (Semaphore(6) global, Semaphore(1) per host) + single serialized DB commit."""
    pcfg = get_personal_config(session)
    candidates = session.exec(
        select(Job).where(
            Job.is_active == True,  # noqa: E712
            Job.primary_apply_kind == "direct_ats",
        )
    ).all()
    thin = [j for j in candidates if len((j.jd_raw or "").strip()) < max_jd_chars]
    thin.sort(key=lambda j: (0 if len((j.jd_raw or "").strip()) < 300 else 1, 0 if j.company_type in {"gcc", "established_product"} else 1, len((j.jd_raw or "").strip())))
    batch = thin[: max(1, min(limit, 50))]

    # Snapshot read-only job data & active cooldown hosts BEFORE launching network I/O
    snaps: list[dict[str, Any]] = []
    cooldown_hosts: set[str] = set()
    for j in batch:
        host = (urlsplit(j.apply_url or "").hostname or "").lower()
        if host and host not in cooldown_hosts and is_domain_in_cooldown(session, host):
            cooldown_hosts.add(host)
        snaps.append({
            "id": j.id,
            "company_name": j.company_name,
            "title": j.title,
            "apply_url": (j.apply_url or "").strip(),
            "external_id": j.external_id or "",
            "host": host,
            "cur_len": len((j.jd_raw or "").strip()),
        })
    jobs_by_id = {j.id: j for j in batch if j.id is not None}

    limiter = HostRateLimiter(global_limit=6, default_per_host=1)
    own_client = client_override is None
    client = client_override or create_async_http_client(timeout=15.0, headers=HEADERS, max_connections=12, max_keepalive_connections=8)

    async def _fetch_one(sn: dict[str, Any]) -> dict[str, Any]:
        t_step = time.monotonic()
        url = sn["apply_url"]
        host = sn["host"]
        if should_cancel and should_cancel():
            return {"id": sn["id"], "status": "cancelled", "ms": 0}
        if not url or is_blocked_board_host(url, NEVER_FETCH_HOSTS):
            return {"id": sn["id"], "status": "skipped_board", "ms": 0}
        if host and host in cooldown_hosts:
            return {"id": sn["id"], "status": "cooldown", "host": host, "ms": int((time.monotonic() - t_step) * 1000)}
        low_url = url.lower()
        full_jd = ""
        is_dead = False
        source_used = ""
        try:
            async with limiter.acquire(host or url):
                if should_cancel and should_cancel():
                    return {"id": sn["id"], "status": "cancelled", "ms": 0}
                if "amazon.jobs" in low_url:
                    full_jd = await _async_enrich_amazon_job(client, url, sn["external_id"])
                    source_used = "amazon_json"
                elif _phenom_base_for(sn["company_name"]):
                    full_jd = await _async_enrich_phenom_job(client, sn["company_name"], url, sn["external_id"])
                    source_used = "phenom_jobDetail"
                elif is_eightfold_host(url):
                    full_jd = await _async_enrich_eightfold_job(client, url, sn["external_id"], company_name=sn["company_name"])
                    source_used = "eightfold_detail"
                elif _smartrecruiters_target(url):
                    full_jd, is_dead = await _async_enrich_smartrecruiters_job(client, url)
                    source_used = "smartrecruiters_detail"
                elif _oracle_target(url):
                    full_jd, is_dead = await _async_enrich_oracle_job(client, url)
                    source_used = "oracle_cloud_detail"
                elif _workable_shortcode(url):
                    full_jd, is_dead = await _async_enrich_workable_job(client, url)
                    source_used = "workable_jsonld"
                else:
                    full_jd, is_dead = await _async_enrich_via_jsonld(client, url)
                    source_used = "jsonld"
        except httpx.HTTPStatusError as exc:
            return {
                "id": sn["id"],
                "status": "http_error",
                "code": exc.response.status_code,
                "host": host,
                "ms": int((time.monotonic() - t_step) * 1000),
            }
        except Exception as exc:
            return {"id": sn["id"], "status": "error", "error": str(exc)[:80], "ms": int((time.monotonic() - t_step) * 1000)}
        return {
            "id": sn["id"],
            "status": "ok",
            "full_jd": full_jd,
            "is_dead": is_dead,
            "source_used": source_used,
            "ms": int((time.monotonic() - t_step) * 1000),
        }

    try:
        outcomes = await asyncio.gather(*(_fetch_one(sn) for sn in snaps), return_exceptions=False)
    finally:
        if own_client:
            await client.aclose()

    # Single serialized SQLite write transaction (ZERO DB locks held during HTTP I/O!)
    enriched = 0
    marked_dead = 0
    skipped_cooldown = 0
    errors: list[str] = []
    tripped_hosts: set[str] = set()

    for b_idx, (sn, out) in enumerate(zip(snaps, outcomes), start=1):
        job = jobs_by_id.get(sn["id"])
        if job is None:
            continue
        st = out["status"]
        if st in ("cancelled", "skipped_board"):
            continue
        if st == "cooldown":
            skipped_cooldown += 1
            if on_progress:
                on_progress(b_idx, len(batch), f"{job.company_name} — {job.title[:42]}", "cooldown", out["ms"])
            continue
        if st == "http_error":
            code = int(out["code"])
            host = out.get("host") or ""
            if code in (429, 403) and host and host not in tripped_hosts:
                tripped_hosts.add(host)
                trip_domain_cooldown(session, host, status_code=code, hours=6, reason=f"HTTP {code}")
            errors.append(f"{job.company_name} #{job.id}: HTTP {code}")
            continue
        if st == "error":
            errors.append(f"{job.company_name} #{job.id}: {out['error']}")
            continue

        if out.get("is_dead"):
            _mark_closed_listing(session, job)
            marked_dead += 1
            if on_progress:
                on_progress(b_idx, len(batch), f"{job.company_name} — {job.title[:42]} (404 closed)", "ok", out["ms"])
            continue

        full_jd = str(out.get("full_jd") or "").strip()
        if full_jd and len(full_jd) > len((job.jd_raw or "").strip()) + 80:
            _apply_enriched_jd(job, full_jd, out["source_used"], profile, pcfg)
            session.add(job)
            enriched += 1
            if on_progress:
                on_progress(b_idx, len(batch), f"{job.company_name} — {job.title[:42]} (+{len(job.jd_raw)}c)", "ok", out["ms"])
        elif on_progress:
            on_progress(b_idx, len(batch), f"{job.company_name} — {job.title[:42]} (unchanged)", "ok", out["ms"])

    session.commit()
    return {
        "checked": len(batch),
        "remaining_thin": max(0, len(thin) - len(batch)),
        "enriched": enriched,
        "marked_dead": marked_dead,
        "skipped_cooldown": skipped_cooldown,
        "errors": errors[:10],
    }


def enrich_thin_jobs(
    session: Session,
    *,
    profile: Profile | None,
    limit: int = 25,
    max_jd_chars: int = 1000,
    on_progress: Callable[[int, int, str, str, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Upgrade short/teaser direct official JDs concurrently (Semaphore(6), 1/host) + single DB commit."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(
            async_enrich_thin_jobs(
                session,
                profile=profile,
                limit=limit,
                max_jd_chars=max_jd_chars,
                on_progress=on_progress,
                should_cancel=should_cancel,
            )
        )
    # Fallback when called inside an already-running event loop (e.g. async endpoint)
    pcfg = get_personal_config(session)
    candidates = session.exec(
        select(Job).where(
            Job.is_active == True,  # noqa: E712
            Job.primary_apply_kind == "direct_ats",
        )
    ).all()
    thin = [j for j in candidates if len((j.jd_raw or "").strip()) < max_jd_chars]
    thin.sort(key=lambda j: (0 if len((j.jd_raw or "").strip()) < 300 else 1, 0 if j.company_type in {"gcc", "established_product"} else 1, len((j.jd_raw or "").strip())))
    batch = thin[: max(1, min(limit, 50))]

    enriched = 0
    marked_dead = 0
    skipped_cooldown = 0
    errors: list[str] = []

    with httpx.Client(timeout=15.0, headers=HEADERS) as client:
        for b_idx, job in enumerate(batch, start=1):
            if should_cancel and should_cancel():
                break
            t_step = time.monotonic()
            if is_blocked_board_host(job.apply_url or "", NEVER_FETCH_HOSTS):
                continue
            host = (urlsplit(job.apply_url or "").hostname or "").lower()
            if host and is_domain_in_cooldown(session, host):
                skipped_cooldown += 1
                if on_progress:
                    on_progress(b_idx, len(batch), f"{job.company_name} — {job.title[:42]}", "cooldown", int((time.monotonic() - t_step) * 1000))
                continue
            full_jd = ""
            is_dead = False
            source_used = ""
            try:
                low_url = (job.apply_url or "").lower()
                if "amazon.jobs" in low_url:
                    full_jd = _enrich_amazon_job(client, job.apply_url, job.external_id)
                    source_used = "amazon_json"
                elif _phenom_base_for(job.company_name):
                    full_jd = _enrich_phenom_job(client, job.company_name, job.apply_url, job.external_id)
                    source_used = "phenom_jobDetail"
                elif is_eightfold_host(job.apply_url or ""):
                    with SYNC_EIGHTFOLD_PACER.acquire(host or job.apply_url):
                        full_jd = _enrich_eightfold_job(client, job.apply_url, job.external_id, company_name=job.company_name)
                    source_used = "eightfold_detail"
                elif _smartrecruiters_target(job.apply_url or ""):
                    full_jd, is_dead = _enrich_smartrecruiters_job(client, job.apply_url or "")
                    source_used = "smartrecruiters_detail"
                elif _oracle_target(job.apply_url or ""):
                    full_jd, is_dead = _enrich_oracle_job(client, job.apply_url or "")
                    source_used = "oracle_cloud_detail"
                elif _workable_shortcode(job.apply_url or ""):
                    full_jd, is_dead = _enrich_workable_job(client, job.apply_url or "")
                    source_used = "workable_jsonld"
                else:
                    full_jd, is_dead = _enrich_via_jsonld(client, job.apply_url)
                    source_used = "jsonld"
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (429, 403) and host:
                    trip_domain_cooldown(session, host, status_code=exc.response.status_code, hours=6, reason=f"HTTP {exc.response.status_code}")
                errors.append(f"{job.company_name} #{job.id}: HTTP {exc.response.status_code}")
                continue
            except Exception as exc:
                errors.append(f"{job.company_name} #{job.id}: {str(exc)[:80]}")
                continue

            if is_dead:
                _mark_closed_listing(session, job)
                marked_dead += 1
                if on_progress:
                    on_progress(b_idx, len(batch), f"{job.company_name} — {job.title[:42]} (404 closed)", "ok", int((time.monotonic() - t_step) * 1000))
                continue

            if full_jd and len(full_jd.strip()) > len((job.jd_raw or "").strip()) + 80:
                _apply_enriched_jd(job, full_jd, source_used, profile, pcfg)
                session.add(job)
                enriched += 1
                if on_progress:
                    on_progress(b_idx, len(batch), f"{job.company_name} — {job.title[:42]} (+{len(job.jd_raw)}c)", "ok", int((time.monotonic() - t_step) * 1000))
            elif on_progress:
                on_progress(b_idx, len(batch), f"{job.company_name} — {job.title[:42]} (unchanged)", "ok", int((time.monotonic() - t_step) * 1000))
            time.sleep(0.25)

    session.commit()
    return {
        "checked": len(batch),
        "remaining_thin": max(0, len(thin) - len(batch)),
        "enriched": enriched,
        "marked_dead": marked_dead,
        "skipped_cooldown": skipped_cooldown,
        "errors": errors[:10],
    }


_CLOSED_LISTING_PHRASES = (
    "no longer accepting applications",
    "position has been filled",
    "job is no longer available",
    "this job has expired",
    "this position is closed",
    "role has been closed",
    "posting has closed",
)


def _detect_closed_listing_phrase(raw_html: str) -> str | None:
    """Inspect title, h1, and main visible text for closed-listing phrases (ignoring nav/footer/script/style)."""
    if not raw_html:
        return None
    sample = raw_html[:120000]
    cleaned = re.sub(r"<!--.*?-->", " ", sample, flags=re.DOTALL)
    cleaned = re.sub(
        r"<(script|style|noscript|footer|nav)\b[^>]*>.*?</\1>",
        " ",
        cleaned,
        flags=re.IGNORECASE | re.DOTALL,
    )
    chunks: list[str] = []
    title_m = re.search(r"<title\b[^>]*>(.*?)</title>", cleaned, flags=re.IGNORECASE | re.DOTALL)
    if title_m:
        chunks.append(title_m.group(1))
    for h1_m in re.finditer(r"<h1\b[^>]*>(.*?)</h1>", cleaned, flags=re.IGNORECASE | re.DOTALL):
        chunks.append(h1_m.group(1))
    main_m = re.search(r"<main\b[^>]*>(.*?)</main>", cleaned, flags=re.IGNORECASE | re.DOTALL)
    chunks.append(main_m.group(1) if main_m else cleaned)
    for chunk in chunks:
        text = html.unescape(re.sub(r"<[^>]+>", " ", chunk))
        text = re.sub(r"\s+", " ", text).strip().lower()
        hit = next((ph for ph in _CLOSED_LISTING_PHRASES if ph in text), None)
        if hit:
            return hit
    return None


def _check_amazon_liveness(client: httpx.Client, apply_url: str, external_id: str) -> str:
    m = re.search(r"/jobs/(\d+)", apply_url or "")
    jid = (m.group(1) if m else "") or (external_id if external_id.isdigit() else "")
    if not jid:
        return "indeterminate"
    r = client.get("https://www.amazon.jobs/en/search.json", params={"base_query": jid, "result_limit": 5})
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code in (404, 410):
        return "closed"
    if r.status_code != 200:
        return "indeterminate"
    payload = r.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        return "indeterminate"
    for j in payload["jobs"]:
        if str(j.get("id_icims") or "") == jid or f"/{jid}/" in str(j.get("job_path") or "") or str(j.get("id") or "") == jid:
            return "live"
    return "closed"


def _check_phenom_liveness(client: httpx.Client, company_name: str, apply_url: str, external_id: str) -> str:
    base = _phenom_base_for(company_name)
    req_id = _extract_phenom_req_id(apply_url, external_id)
    if not base or not req_id:
        return "indeterminate"
    r = client.post(
        f"{base}/widgets",
        json={
            "lang": "en_us",
            "deviceType": "desktop",
            "country": "us",
            "pageName": "search-results",
            "ddoKey": "refineSearch",
            "from": 0,
            "jobs": True,
            "size": 3,
            "keywords": req_id,
            "global": True,
        },
        headers={**HEADERS, "Content-Type": "application/json"},
    )
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code in (404, 410):
        return "closed"
    if r.status_code != 200:
        return "indeterminate"
    payload = r.json()
    data = (payload.get("refineSearch") or {}).get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        return "indeterminate"
    for j in data["jobs"]:
        if req_id.lower() in str(j.get("reqId") or "").lower() or req_id.lower() in str(j.get("applyUrl") or "").lower():
            return "live"
    return "closed"


def _check_eightfold_liveness(client: httpx.Client, apply_url: str, external_id: str, company_name: str) -> str:
    target = eightfold_portal_target(apply_url, company_name)
    m = re.search(r"/job/(\d+)", apply_url)
    pid = m.group(1) if m else external_id
    if target is None or not pid:
        return "indeterminate"
    base, domain = target
    r = client.get(f"{base}/api/pcsx/position_details", params={"position_id": pid, "domain": domain})
    if r.status_code in (429, 403):
        r.raise_for_status()
    if r.status_code in (404, 410):
        return "closed"
    if r.status_code != 200:
        return "indeterminate"
    payload = r.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        return "indeterminate"
    dd = payload["data"]
    if dd.get("jobDescription") or dd.get("description") or dd.get("name") or dd.get("id"):
        return "live"
    return "indeterminate"


def recheck_older_jobs_liveness(
    session: Session,
    *,
    limit: int = 30,
    min_age_days: int = 14,
    client_override: httpx.Client | None = None,
    pacer: SyncHostPacer | None = None,
) -> dict[str, Any]:
    """Layer 2 targeted liveness recheck for up to 30 older (>14d) or undated active jobs.

    Strictly respects NEVER_FETCH_HOSTS and DomainCooldown. Protects tracked/applied jobs & Application rows.
    """
    from datetime import timedelta, timezone
    from ..models import Application, TimelineEvent

    cutoff = utcnow() - timedelta(days=max(1, int(min_age_days)))
    allowed_sources = {"ats_sync", "sitemap_jsonld", "jsonld_sitemap", "serpapi_gjobs", "serpapi_workday"}
    rows = session.exec(select(Job).where(Job.is_active == True)).all()  # noqa: E712
    eligible: list[Job] = []
    for j in rows:
        if not j.apply_url or is_blocked_board_host(j.apply_url, NEVER_FETCH_HOSTS):
            continue
        if (j.primary_apply_kind or "") != "direct_ats" and j.source not in allowed_sources:
            continue
        dp = j.date_posted
        if dp is not None and dp.tzinfo is None:
            dp = dp.replace(tzinfo=timezone.utc)
        disc = j.discovered_at
        if disc is not None and disc.tzinfo is None:
            disc = disc.replace(tzinfo=timezone.utc)
        is_older_or_undated = dp is None or dp < cutoff or (disc is not None and disc < cutoff)
        if is_older_or_undated:
            eligible.append(j)
    # Check oldest/never-rechecked first
    eligible.sort(key=lambda j: (j.last_seen_in_feed_at or j.discovered_at).isoformat() if (j.last_seen_in_feed_at or j.discovered_at) else "")
    batch = eligible[: max(1, min(limit, 30))]

    checked = 0
    still_live = 0
    marked_closed = 0
    deactivated = 0
    skipped_cooldown = 0
    errors: list[str] = []

    def _run(client: httpx.Client) -> None:
        nonlocal checked, still_live, marked_closed, deactivated, skipped_cooldown
        for job in batch:
            url = (job.apply_url or "").strip()
            low_url = url.lower()
            host = (urlsplit(url).hostname or "").lower()
            if host and is_domain_in_cooldown(session, host):
                skipped_cooldown += 1
                continue
            checked += 1
            now = utcnow()
            is_closed = False
            reason = ""
            try:
                api_state = ""
                if "amazon.jobs" in low_url:
                    api_state = _check_amazon_liveness(client, url, job.external_id)
                    if api_state == "closed":
                        is_closed = True
                        reason = "Absent from amazon.jobs search.json"
                elif _phenom_base_for(job.company_name):
                    api_state = _check_phenom_liveness(client, job.company_name, url, job.external_id)
                    if api_state == "closed":
                        is_closed = True
                        reason = "Absent from official Phenom career API"
                elif is_eightfold_host(url):
                    active_pacer = pacer or SYNC_EIGHTFOLD_PACER
                    with active_pacer.acquire(host or url):
                        api_state = _check_eightfold_liveness(client, url, job.external_id, job.company_name)
                    if api_state == "closed":
                        is_closed = True
                        reason = "Absent from official Eightfold PCSX API"
                else:
                    r = safe_http_get(
                        client,
                        url,
                        max_redirects=4,
                        blocked_hosts=NEVER_FETCH_HOSTS,
                        url_validator=ensure_public_http_url,
                    )
                    if r.status_code in (404, 410):
                        is_closed = True
                        reason = f"HTTP {r.status_code}"
                    elif r.status_code in (429, 403):
                        if host:
                            trip_domain_cooldown(session, host, status_code=r.status_code, hours=6, reason=f"HTTP {r.status_code}")
                        skipped_cooldown += 1
                        continue
                    elif r.status_code == 200:
                        hit = _detect_closed_listing_phrase(r.text or "")
                        if hit:
                            is_closed = True
                            reason = f"Closed notice on page: '{hit}'"
                if api_state == "indeterminate":
                    continue
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (429, 403) and host:
                    trip_domain_cooldown(session, host, status_code=exc.response.status_code, hours=6, reason=f"HTTP {exc.response.status_code}")
                    skipped_cooldown += 1
                else:
                    errors.append(f"{job.company_name} #{job.id}: HTTP {exc.response.status_code}")
                continue
            except Exception as exc:
                errors.append(f"{job.company_name} #{job.id}: {str(exc)[:80]}")
                continue

            if is_closed:
                was_closed = bool(job.listing_closed)
                job.listing_closed = True
                marked_closed += 1
                has_app = (
                    job.id is not None
                    and session.exec(select(Application.id).where(Application.job_id == job.id).limit(1)).first() is not None
                )
                if not was_closed and job.id is not None:
                    session.add(TimelineEvent(
                        job_id=job.id,
                        event_type="auto_expired",
                        summary=f"Liveness recheck detected closed posting ({reason}).",
                        occurred_at=now,
                    ))
                if job.status == "discovered" and job.status not in _TRACKED_STATUSES and not has_app:
                    job.is_active = False
                    job.closed_at = now
                    deactivated += 1
                job.updated_at = now
                session.add(job)
            else:
                job.last_seen_in_feed_at = now
                job.missed_sync_count = 0
                job.listing_closed = False
                still_live += 1
                session.add(job)
            if client_override is None:
                time.sleep(0.2)

    if client_override is not None:
        _run(client_override)
    else:
        with httpx.Client(timeout=12.0, headers=HEADERS) as client:
            _run(client)
    session.commit()
    return {
        "eligible": len(eligible),
        "checked": checked,
        "still_live": still_live,
        "marked_closed": marked_closed,
        "deactivated": deactivated,
        "skipped_cooldown": skipped_cooldown,
        "errors": errors[:10],
    }
