import asyncio
from datetime import datetime, timedelta, timezone
import html
import logging
import re
import time
from typing import TYPE_CHECKING, Any
import httpx

if TYPE_CHECKING:
    from .app_config import PersonalConfig

logger = logging.getLogger(__name__)
from sqlmodel import Session, select

from ..database import DB_WRITE_LOCK
from ..models import Application, Company, Job, Profile, SyncRun, TimelineEvent
from .app_config import get_personal_config
from .ats import canonicalize_url, infer_work_mode
from .http_utils import (
    HostRateLimiter,
    async_http_request_with_retry,
    async_safe_http_get,
    create_async_http_client,
    http_request_with_retry,
    safe_http_get,
)
from .ingestion import (
    RawJobPosting,
    RejectionCollector,
    ingest_postings,
    is_domain_in_cooldown,
    record_sync_run,
    trip_domain_cooldown,
)
from .scoring import (
    NON_BLR_INDIA_CITIES_RE,
    REVIEW_LOCATION_RE,
    evaluate_location_match,
    hard_mismatch_code,
    is_go_role,
    matches_eng_title,
)

PUBLIC_SYNC_ATS = {"greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee"}
SLUG_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,120}$")
TAG_RE = re.compile(r"<[^>]+>")

ATS_HOSTS = {
    "greenhouse": "boards-api.greenhouse.io",
    "lever": "api.lever.co",
    "ashby": "api.ashbyhq.com",
    "smartrecruiters": "api.smartrecruiters.com",
    "workable": "apply.workable.com",
}

SR_MEGA_BOARDS = {"boschgroup", "eurofins", "sap"}
_INDIA_LOC_TOKEN_RE = re.compile(
    r"(?:bengaluru|bangalore|\bblr\b|\bkarnataka\b|(?<![a-z])india(?![a-z])|whitefield|electronic city)",
    re.IGNORECASE,
)


def _should_skip_expiry_for_country_filter(job: Job, country_filtered: bool) -> bool:
    """Do not falsely expire non-India tracked jobs when SmartRecruiters used country=in."""
    if not country_filtered:
        return False
    return not bool(_INDIA_LOC_TOKEN_RE.search(job.location or ""))


def _maybe_demote_cold_board(
    session: Session,
    company: Company,
    *,
    now: datetime,
    just_matched: bool,
) -> bool:
    """Auto-demote daily boards with roles_matched_ever == 0 after >=3 clean syncs (>=14d old)."""
    if (getattr(company, "sync_cadence", "daily") or "daily").lower() != "daily":
        return False
    if just_matched or int(company.roles_matched_ever or 0) > 0:
        return False
    created = company.created_at
    if created is not None:
        created_tz = created if created.tzinfo is not None else created.replace(tzinfo=timezone.utc)
        if (now - created_tz) < timedelta(days=14):
            return False
    if company.id is None:
        return False
    prior_ok = len(
        session.exec(
            select(SyncRun.id).where(
                SyncRun.company_id == company.id,
                SyncRun.status == "ok",
            )
        ).all()
    )
    # Include the current clean sync (recorded immediately after this commit).
    if (prior_ok + 1) >= 3:
        company.sync_cadence = "weekly"
        logger.info(
            "Auto-demoted cold board to weekly cadence",
            extra={"company": company.name, "ats": company.ats_type, "clean_ok_runs": prior_ok + 1},
        )
        return True
    return False

EXCLUDED_TITLE_PATTERNS = (
    r"\bsales\b",
    r"\brecruiter\b",
    r"\bdesigner\b",
    r"\baccount executive\b",
    r"\bcounsel\b",
    r"\bfinance\b",
    r"\bmarketing\b",
    r"\banalyst\b",
    r"\bsolutions architect\b",
    r"\bfde\b",
)


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    text = re.sub(r"<(br|p|div|li|h[1-6])[^>]*>", "\n", unescaped, flags=re.IGNORECASE)
    text = TAG_RE.sub("", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _is_partial_feed(fetched_count: int, tracked_count: int) -> bool:
    """Skip Layer 1 feed-diff expiry when a feed looks truncated (<50% of >=5 active roles)."""
    return tracked_count >= 5 and fetched_count < (0.5 * tracked_count)


def validate_board_slug(slug: str) -> str:
    cleaned = (slug or "").strip()
    if not cleaned or not SLUG_PATTERN.match(cleaned):
        raise ValueError("Invalid board slug. Use only letters, numbers, dots, underscores, or hyphens.")
    return cleaned


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _evaluate_sync_filters(
    row: dict[str, Any],
    *,
    location_keywords: list[str],
    title_keywords: list[str],
    allow_pending_review_loc: bool = False,
    cfg: "PersonalConfig | None" = None,
) -> tuple[bool, str, str]:
    """Return (accepted, reject_reason_code, location_confidence)."""
    loc_raw = row.get("location") or ""
    loc_low = loc_raw.lower()
    title_raw = row.get("title") or ""
    title_low = title_raw.lower()
    jd_raw = row.get("jd_raw") or ""
    loc_conf = "any"

    if location_keywords:
        loc_ok, loc_conf = evaluate_location_match(loc_raw, jd_raw, location_keywords, cfg=cfg)
        if not loc_ok:
            if (
                allow_pending_review_loc
                and (cfg is None or cfg.allow_remote_india)
                and any(x in {k.lower() for k in location_keywords} for x in ("bengaluru", "bangalore", "blr"))
                and not NON_BLR_INDIA_CITIES_RE.search(loc_low)
                and REVIEW_LOCATION_RE.search(loc_low)
            ):
                loc_conf = "review_pending"
            else:
                return False, "not_blr", "rejected"

    if title_keywords:
        go_keep = is_go_role(title_raw, jd_raw)
        if not go_keep:
            bad, _msg, code = hard_mismatch_code(title_raw, jd_raw)
            if bad:
                return False, code or "hard_mismatch_jd", loc_conf
        if any(re.search(pat, title_low) for pat in EXCLUDED_TITLE_PATTERNS):
            return False, "excluded_title", loc_conf
        if not matches_eng_title(title_raw, title_keywords):
            return False, "title_miss", loc_conf
    return True, "", loc_conf


def _matches_sync_filters(
    row: dict[str, Any],
    *,
    location_keywords: list[str],
    title_keywords: list[str],
) -> bool:
    ok, _reason, _conf = _evaluate_sync_filters(
        row, location_keywords=location_keywords, title_keywords=title_keywords
    )
    return ok


def _fetch_greenhouse(client: httpx.Client, slug: str) -> list[dict[str, Any]]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    resp = http_request_with_retry(client, "GET", url, source_name="greenhouse")
    resp.raise_for_status()
    items = []
    for raw in resp.json().get("jobs", []):
        loc = (raw.get("location") or {}).get("name") or ""
        jd = strip_html(raw.get("content") or "")
        job_url = raw.get("absolute_url") or ""
        if not job_url:
            continue
        items.append({
            "external_id": str(raw.get("id") or ""),
            "title": (raw.get("title") or "").strip(),
            "location": loc.strip(),
            "url": job_url,
            "apply_url": job_url,
            "jd_raw": jd,
            "salary_text": "",
            "work_mode": infer_work_mode(loc, jd),
            "date_posted": _parse_iso_dt(raw.get("updated_at") or raw.get("first_published")),
        })
    return items


def _fetch_lever(client: httpx.Client, slug: str) -> list[dict[str, Any]]:
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    resp = http_request_with_retry(client, "GET", url, source_name="lever")
    resp.raise_for_status()
    postings = resp.json()
    if not isinstance(postings, list):
        return []
    items = []
    for raw in postings:
        cats = raw.get("categories") or {}
        loc = cats.get("location") or ""
        workplace = (raw.get("workplaceType") or "").lower()
        jd = "\n\n".join(
            p for p in (
                strip_html(raw.get("descriptionPlain") or raw.get("description") or ""),
                strip_html(raw.get("additionalPlain") or raw.get("additional") or ""),
            ) if p
        )
        job_url = raw.get("hostedUrl") or ""
        if not job_url:
            continue
        created_ms = raw.get("createdAt")
        posted_dt = datetime.fromtimestamp(created_ms / 1000.0, tz=timezone.utc) if isinstance(created_ms, (int, float)) else None
        work_mode = workplace if workplace in {"remote", "hybrid", "onsite"} else infer_work_mode(loc, jd)
        items.append({
            "external_id": str(raw.get("id") or ""),
            "title": (raw.get("text") or "").strip(),
            "location": loc.strip(),
            "url": job_url,
            "apply_url": raw.get("applyUrl") or job_url,
            "jd_raw": jd,
            "salary_text": "",
            "work_mode": work_mode,
            "date_posted": posted_dt,
        })
    return items


def _fetch_ashby(client: httpx.Client, slug: str) -> list[dict[str, Any]]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
    resp = http_request_with_retry(client, "GET", url, source_name="ashby")
    resp.raise_for_status()
    items = []
    for raw in resp.json().get("jobs", []):
        if raw.get("isListed") is False:
            continue
        loc = raw.get("location") or ""
        if raw.get("isRemote"):
            loc = f"{loc} (Remote)".strip() if loc else "Remote"
        jd = strip_html(raw.get("descriptionPlain") or raw.get("descriptionHtml") or "")
        job_url = raw.get("jobUrl") or ""
        if not job_url:
            continue
        comp = raw.get("compensation") or {}
        items.append({
            "external_id": str(raw.get("id") or ""),
            "title": (raw.get("title") or "").strip(),
            "location": loc.strip(),
            "url": job_url,
            "apply_url": raw.get("applyUrl") or job_url,
            "jd_raw": jd,
            "salary_text": comp.get("compensationTierSummary") or "",
            "work_mode": "remote" if raw.get("isRemote") else infer_work_mode(loc, jd),
            "date_posted": _parse_iso_dt(raw.get("publishedAt")),
        })
    return items


def _fetch_smartrecruiters(
    client: httpx.Client,
    slug: str,
    *,
    location_keywords: list[str],
    title_keywords: list[str],
    collector: RejectionCollector | None = None,
) -> tuple[list[dict[str, Any]], int, set[str]]:
    items: list[dict[str, Any]] = []
    all_live_ids: set[str] = set()
    filtered_count = 0
    offset = 0
    limit = 100
    max_pages = 25  # Up to 2,500 postings (covers large boards like SAP ~1,657 and Bosch >500!)
    total_found: int | None = None
    stop_reason = "cap_reached"
    use_country_in = slug.lower() in SR_MEGA_BOARDS
    page_idx = 0
    while page_idx < max_pages:
        if page_idx > 0:
            time.sleep(0.15)
        country_q = "&country=in" if use_country_in else ""
        url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?offset={offset}&limit={limit}{country_q}"
        resp = http_request_with_retry(client, "GET", url, source_name="smartrecruiters")
        resp.raise_for_status()
        payload = resp.json()
        page_total = int(payload.get("totalFound") or 0)
        if page_idx == 0 and not use_country_in and page_total > 500:
            use_country_in = True
            offset = 0
            total_found = None
            all_live_ids.clear()
            items.clear()
            filtered_count = 0
            continue
        total_found = page_total or total_found
        batch = payload.get("content") or []
        if not batch:
            stop_reason = "empty_page"
            break
        page_matched = 0
        for raw in batch:
            pid = str(raw.get("id") or "")
            if pid:
                all_live_ids.add(pid)
            loc_obj = raw.get("location") or {}
            loc = loc_obj.get("fullLocation") or ", ".join(
                p for p in (loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")) if p
            )
            title = (raw.get("name") or "").strip()
            job_url = f"https://jobs.smartrecruiters.com/{slug}/{pid}"
            if location_keywords or title_keywords:
                ok, reason, _conf = _evaluate_sync_filters(
                    {"title": title, "location": loc},
                    location_keywords=location_keywords,
                    title_keywords=title_keywords,
                    allow_pending_review_loc=True,
                )
                if not ok:
                    filtered_count += 1
                    if collector:
                        collector.add(
                            reason,
                            external_id=pid,
                            url=job_url,
                            title_raw=title,
                            location_raw=loc,
                        )
                    continue
            apply_url = job_url
            jd = ""
            if pid:
                try:
                    det_resp = http_request_with_retry(
                        client, "GET",
                        f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{pid}",
                        max_retries=1,
                        source_name="smartrecruiters",
                    )
                    det = det_resp.json()
                    job_url = det.get("postingUrl") or job_url
                    apply_url = det.get("applyUrl") or job_url
                    sections = ((det.get("jobAd") or {}).get("sections")) or {}
                    jd = "\n\n".join(
                        p for p in (
                            strip_html((sections.get(k) or {}).get("text") or "")
                            for k in ("companyDescription", "jobDescription", "qualifications", "additionalInformation")
                        ) if p
                    )
                except (httpx.HTTPError, ValueError) as exc:
                    logger.warning("SmartRecruiters detail fetch failed", extra={"source": "smartrecruiters", "slug": slug, "posting_id": pid, "error": str(exc)})
            work_mode = "remote" if loc_obj.get("remote") else ("hybrid" if loc_obj.get("hybrid") else infer_work_mode(loc, jd))
            page_matched += 1
            items.append({
                "external_id": pid,
                "title": title,
                "location": loc.strip(),
                "url": job_url,
                "apply_url": apply_url,
                "jd_raw": jd,
                "salary_text": "",
                "work_mode": work_mode,
                "date_posted": _parse_iso_dt(raw.get("releasedDate")),
            })
        if collector:
            collector.record_page(
                page_idx + 1,
                offset=offset,
                returned=len(batch),
                matched=page_matched,
                total_available=total_found,
            )
        offset += len(batch)
        page_idx += 1
        if (offset >= total_found) if total_found else (len(batch) < limit):
            stop_reason = "exhausted"
            break
    if collector:
        collector.finish_pagination(
            stop_reason=stop_reason,
            total_available=total_found,
            total_returned=offset,
        )
    return items, filtered_count, all_live_ids


def _fetch_workable(client: httpx.Client, slug: str) -> list[dict[str, Any]]:
    url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}"
    resp = http_request_with_retry(client, "GET", url, source_name="workable")
    resp.raise_for_status()
    items = []
    for raw in resp.json().get("jobs", []):
        loc = ", ".join(p for p in (raw.get("city"), raw.get("state"), raw.get("country")) if p)
        if raw.get("telecommuting"):
            loc = f"{loc} (Remote)".strip() if loc else "Remote"
        job_url = raw.get("url") or ""
        if not job_url:
            continue
        items.append({
            "external_id": str(raw.get("shortcode") or ""),
            "title": (raw.get("title") or "").strip(),
            "location": loc.strip(),
            "url": job_url,
            "apply_url": raw.get("application_url") or job_url,
            "jd_raw": strip_html(raw.get("description") or ""),
            "salary_text": "",
            "work_mode": "remote" if raw.get("telecommuting") else infer_work_mode(loc, ""),
            "date_posted": _parse_iso_dt(raw.get("published_on")),
        })
    return items


def _fetch_recruitee(client: httpx.Client, slug: str) -> list[dict[str, Any]]:
    slug = validate_board_slug(slug)
    host = f"{slug}.recruitee.com"
    url = f"https://{host}/api/offers/"
    resp = safe_http_get(client, url, allowed_host=host, use_retry=True, source_name="recruitee")
    resp.raise_for_status()
    items = []
    for raw in resp.json().get("offers", []):
        loc = raw.get("location") or ", ".join(p for p in (raw.get("city"), raw.get("country")) if p)
        job_url = raw.get("careers_url") or ""
        if not job_url:
            continue
        jd = "\n\n".join(
            p for p in (strip_html(raw.get("description") or ""), strip_html(raw.get("requirements") or "")) if p
        )
        salary_obj = raw.get("salary") or {}
        salary_text = ""
        if isinstance(salary_obj, dict) and (salary_obj.get("min") or salary_obj.get("max")):
            salary_text = f"{salary_obj.get('currency', '')} {salary_obj.get('min', '')}-{salary_obj.get('max', '')}".strip()
        work_mode = "remote" if raw.get("remote") else ("hybrid" if raw.get("hybrid") else infer_work_mode(loc, jd))
        items.append({
            "external_id": str(raw.get("id") or ""),
            "title": (raw.get("title") or "").strip(),
            "location": loc.strip(),
            "url": job_url,
            "apply_url": raw.get("careers_apply_url") or job_url,
            "jd_raw": jd,
            "salary_text": salary_text,
            "work_mode": work_mode,
            "date_posted": _parse_iso_dt(raw.get("published_at") or raw.get("created_at")),
        })
    return items


def sync_company_jobs(
    session: Session,
    company: Company,
    profile: Profile | None = None,
    *,
    location_keywords: list[str] | None = None,
    title_keywords: list[str] | None = None,
    exclude_blocked: bool = True,
    cfg: "PersonalConfig | None" = None,
) -> dict[str, Any]:
    """Fetch open roles via unified ingestion pipeline with cooldown, dedup-merge, and auto-expiry."""
    t0 = time.monotonic()
    result: dict[str, Any] = {
        "company_id": company.id,
        "company_name": company.name,
        "ats_type": company.ats_type,
        "fetched": 0,
        "added": 0,
        "merged": 0,
        "skipped_duplicates": 0,
        "filtered_out": 0,
        "expired": 0,
        "error": None,
    }

    if company.ats_type not in PUBLIC_SYNC_ATS:
        result["error"] = (
            f"{company.ats_type.title()} does not expose a public unauthenticated board API. "
            "Use Google Jobs/Adzuna Search APIs, JSON-LD Crawl (for custom sites), or Import Alert."
        )
        return result

    try:
        slug = validate_board_slug(company.board_slug)
    except ValueError as exc:
        result["error"] = str(exc)
        return result

    host = ATS_HOSTS.get(company.ats_type, f"{slug}.recruitee.com")
    collector = RejectionCollector(company.ats_type, company.name)
    cd = is_domain_in_cooldown(session, host)
    if cd:
        result["error"] = f"{host} is in cooldown until {cd.cooldown_until.isoformat()} ({cd.reason})."
        record_sync_run(
            session, source_name=company.ats_type, company_id=company.id,
            company_name=company.name, status="cooldown", error=result["error"],
            page_logs_json=collector.page_logs_json(),
        )
        return result

    loc_kws = [k.strip().lower() for k in (location_keywords or (cfg.target_cities if cfg is not None else [])) if k.strip()]
    title_kws = [k.strip().lower() for k in (title_keywords or (cfg.eng_title_keywords if cfg is not None else [])) if k.strip()]
    eff_cfg = cfg if cfg is not None else get_personal_config(session)
    pre_filtered = 0
    all_live_ids: set[str] | None = None

    try:
        with httpx.Client(timeout=25.0, follow_redirects=False, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
            if company.ats_type == "greenhouse":
                rows = _fetch_greenhouse(client, slug)
            elif company.ats_type == "lever":
                rows = _fetch_lever(client, slug)
            elif company.ats_type == "ashby":
                rows = _fetch_ashby(client, slug)
            elif company.ats_type == "smartrecruiters":
                rows, pre_filtered, all_live_ids = _fetch_smartrecruiters(
                    client, slug, location_keywords=loc_kws, title_keywords=title_kws, collector=collector
                )
            elif company.ats_type == "workable":
                rows = _fetch_workable(client, slug)
            else:
                rows = _fetch_recruitee(client, slug)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code in (429, 403):
            trip_domain_cooldown(session, host, status_code=code, hours=6, reason=f"HTTP {code}")
        err_health = (
            "slug_404" if code in (404, 410)
            else "rate_limited_429" if code == 429
            else "blocked_403" if code == 403
            else "error"
        )
        result["error"] = f"ATS board returned HTTP {code} for slug '{slug}'."
        now_err = datetime.now(timezone.utc)
        company.board_health = err_health
        company.last_http_status = code
        company.last_sync_error = result["error"][:400]
        company.last_sync_at = now_err
        company.last_synced_at = now_err
        session.add(company)
        record_sync_run(
            session, source_name=company.ats_type, company_id=company.id, company_name=company.name,
            status="rate_limited" if code == 429 else "error",
            duration_ms=int((time.monotonic() - t0) * 1000), error=result["error"],
            page_logs_json=collector.page_logs_json(),
        )
        return result
    except httpx.TimeoutException as exc:
        result["error"] = f"Timeout reaching {company.ats_type}: {exc}"
        now_err = datetime.now(timezone.utc)
        company.board_health = "timeout_error"
        company.last_http_status = None
        company.last_sync_error = result["error"][:400]
        company.last_sync_at = now_err
        company.last_synced_at = now_err
        session.add(company)
        record_sync_run(
            session, source_name=company.ats_type, company_id=company.id, company_name=company.name,
            status="error", duration_ms=int((time.monotonic() - t0) * 1000), error=result["error"],
            page_logs_json=collector.page_logs_json(),
        )
        return result
    except httpx.RequestError as exc:
        low_e = str(exc).lower()
        err_health = "dns_error" if ("getaddrinfo failed" in low_e or "errno 11001" in low_e or "name or service not known" in low_e) else "timeout_error" if "timed out" in low_e else "error"
        result["error"] = f"Network error reaching {company.ats_type}: {exc}"
        now_err = datetime.now(timezone.utc)
        company.board_health = err_health
        company.last_http_status = None
        company.last_sync_error = result["error"][:400]
        company.last_sync_at = now_err
        company.last_synced_at = now_err
        session.add(company)
        record_sync_run(
            session, source_name=company.ats_type, company_id=company.id, company_name=company.name,
            status="error", duration_ms=int((time.monotonic() - t0) * 1000), error=result["error"],
            page_logs_json=collector.page_logs_json(),
        )
        return result
    except ValueError as exc:
        result["error"] = f"Parse error on {company.ats_type}: {exc}"
        now_err = datetime.now(timezone.utc)
        company.board_health = "parse_error"
        company.last_http_status = 200
        company.last_sync_error = result["error"][:400]
        company.last_sync_at = now_err
        company.last_synced_at = now_err
        session.add(company)
        record_sync_run(
            session, source_name=company.ats_type, company_id=company.id, company_name=company.name,
            status="error", duration_ms=int((time.monotonic() - t0) * 1000), error=result["error"],
            page_logs_json=collector.page_logs_json(),
        )
        return result

    result["fetched"] = len(rows) + pre_filtered
    live_canonical_urls = {canonicalize_url(r["url"]) for r in rows if r.get("url")}
    if all_live_ids is None:
        all_live_ids = {str(r["external_id"]) for r in rows if r.get("external_id")}

    kept_postings: list[RawJobPosting] = []
    filtered_now = pre_filtered
    for row in rows:
        if not row["title"] or not row["url"]:
            filtered_now += 1
            collector.add("missing_fields", external_id=row.get("external_id", ""), url=row.get("url", ""), title_raw=row.get("title", ""), location_raw=row.get("location", ""))
            continue
        loc_conf = ""
        if loc_kws or title_kws:
            ok, reason, loc_conf = _evaluate_sync_filters(
                row,
                location_keywords=loc_kws,
                title_keywords=title_kws,
                cfg=eff_cfg,
                allow_pending_review_loc=(
                    company.ats_type == "smartrecruiters" and not str(row.get("jd_raw") or "").strip()
                ),
            )
            if not ok:
                filtered_now += 1
                collector.add(
                    reason,
                    external_id=row.get("external_id", ""),
                    url=row.get("url", ""),
                    title_raw=row.get("title", ""),
                    location_raw=row.get("location", ""),
                )
                continue
        kept_postings.append(RawJobPosting(
            source_name=company.ats_type,
            external_id=row["external_id"],
            company_name=company.name,
            title=row["title"],
            location=row["location"],
            work_mode=row["work_mode"],
            apply_url=row["apply_url"] or row["url"],
            source_url=row["url"],
            salary_text=row["salary_text"],
            jd_raw=row["jd_raw"],
            ats_type=company.ats_type,
            date_posted=row.get("date_posted"),
            primary_apply_kind="direct_ats",
            location_confidence=(
                loc_conf if loc_conf in {"exact", "review"}
                else ("review" if loc_conf == "review_pending" else "")
            ),
        ))

    stats = ingest_postings(
        session,
        kept_postings,
        profile=profile,
        company=company,
        source_label="ats_sync",
        exclude_blocked=exclude_blocked,
        collector=collector,
    )

    # Layer 1 Feed-Diff Auto-Expiry (zero extra HTTP calls; protects tracked/applied jobs & Application rows!)
    expired_count = 0
    if result["fetched"] > 0 and company.id is not None:
        pcfg = cfg if cfg is not None else get_personal_config(session)
        miss_threshold = max(1, int(pcfg.missed_sync_expire_threshold or 2))
        now_diff = datetime.now(timezone.utc)
        tracked = session.exec(
            select(Job).where(
                Job.company_id == company.id,
                Job.source == "ats_sync",
                Job.is_active == True,  # noqa: E712
            )
        ).all()
        country_filtered = (
            company.ats_type == "smartrecruiters"
            and (slug.lower() in SR_MEGA_BOARDS or result["fetched"] > 500)
        )
        if _is_partial_feed(result["fetched"], len(tracked)):
            note = (
                f"Skipped auto-expiry: partial feed detected "
                f"({result['fetched']} fetched vs {len(tracked)} active tracked roles)."
            )
            logger.warning("%s · %s: %s", company.ats_type, company.name, note)
            result["feed_diff_note"] = note
        else:
            for tj in tracked:
                if _should_skip_expiry_for_country_filter(tj, country_filtered):
                    continue
                still_present = (
                    (tj.external_id and tj.external_id in all_live_ids)
                    or (tj.canonical_url in live_canonical_urls)
                )
                if still_present:
                    tj.last_seen_in_feed_at = now_diff
                    tj.missed_sync_count = 0
                    tj.listing_closed = False
                    session.add(tj)
                else:
                    tj.missed_sync_count = int(tj.missed_sync_count or 0) + 1
                    if tj.missed_sync_count >= miss_threshold:
                        was_closed = bool(tj.listing_closed)
                        tj.listing_closed = True
                        has_app = (
                            tj.id is not None
                            and session.exec(select(Application.id).where(Application.job_id == tj.id).limit(1)).first() is not None
                        )
                        if not was_closed and tj.id is not None:
                            session.add(TimelineEvent(
                                job_id=tj.id,
                                event_type="auto_expired",
                                summary=f"Absent from {company.ats_type} feed for {tj.missed_sync_count} consecutive sync(s) — marked Listing Closed.",
                                occurred_at=now_diff,
                            ))
                        if tj.status == "discovered" and not has_app:
                            tj.is_active = False
                            tj.closed_at = now_diff
                            expired_count += 1
                    session.add(tj)

    now_ok = datetime.now(timezone.utc)
    company.last_synced_at = now_ok
    company.last_sync_at = now_ok
    company.last_http_status = 200
    company.last_sync_error = ""
    just_matched = (stats["added"] + stats["merged"]) > 0 or len(kept_postings) > 0
    if just_matched:
        company.consecutive_empty_syncs = 0
        company.board_health = "healthy"
    elif result["fetched"] > 0:
        company.consecutive_empty_syncs = int(company.consecutive_empty_syncs or 0) + 1
        company.board_health = "ok_zero_blr"
    else:
        company.board_health = "ok_zero_blr"
    if _maybe_demote_cold_board(session, company, now=now_ok, just_matched=just_matched):
        result["demoted_to_weekly"] = True
    session.add(company)
    session.commit()

    result["added"] = stats["added"]
    result["merged"] = stats["merged"]
    result["skipped_duplicates"] = stats["skipped_duplicates"]
    result["filtered_out"] = filtered_now + stats["filtered_out"]
    result["expired"] = expired_count

    record_sync_run(
        session,
        source_name=company.ats_type,
        company_id=company.id,
        company_name=company.name,
        status="ok",
        fetched=result["fetched"],
        added=result["added"],
        merged=result["merged"],
        filtered=result["filtered_out"],
        expired=expired_count,
        duration_ms=int((time.monotonic() - t0) * 1000),
        rejection_counts=collector.counts,
        rejection_samples=collector.samples,
        page_logs_json=collector.page_logs_json(),
    )
    return result


# ---------------------------------------------------------------------------
# Async bounded-concurrent ATS fetchers + serialized SQLite batch writer
# ---------------------------------------------------------------------------
async def async_fetch_greenhouse(client: httpx.AsyncClient, slug: str) -> list[dict[str, Any]]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    resp = await async_http_request_with_retry(client, "GET", url, source_name="greenhouse")
    resp.raise_for_status()
    items = []
    for raw in resp.json().get("jobs", []):
        loc = (raw.get("location") or {}).get("name") or ""
        jd = strip_html(raw.get("content") or "")
        job_url = raw.get("absolute_url") or ""
        if not job_url:
            continue
        items.append({
            "external_id": str(raw.get("id") or ""),
            "title": (raw.get("title") or "").strip(),
            "location": loc.strip(),
            "url": job_url,
            "apply_url": job_url,
            "jd_raw": jd,
            "salary_text": "",
            "work_mode": infer_work_mode(loc, jd),
            "date_posted": _parse_iso_dt(raw.get("updated_at") or raw.get("first_published")),
        })
    return items


async def async_fetch_lever(client: httpx.AsyncClient, slug: str) -> list[dict[str, Any]]:
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    resp = await async_http_request_with_retry(client, "GET", url, source_name="lever")
    resp.raise_for_status()
    postings = resp.json()
    if not isinstance(postings, list):
        return []
    items = []
    for raw in postings:
        cats = raw.get("categories") or {}
        loc = cats.get("location") or ""
        workplace = (raw.get("workplaceType") or "").lower()
        jd = "\n\n".join(
            p for p in (
                strip_html(raw.get("descriptionPlain") or raw.get("description") or ""),
                strip_html(raw.get("additionalPlain") or raw.get("additional") or ""),
            ) if p
        )
        job_url = raw.get("hostedUrl") or ""
        if not job_url:
            continue
        created_ms = raw.get("createdAt")
        posted_dt = datetime.fromtimestamp(created_ms / 1000.0, tz=timezone.utc) if isinstance(created_ms, (int, float)) else None
        work_mode = workplace if workplace in {"remote", "hybrid", "onsite"} else infer_work_mode(loc, jd)
        items.append({
            "external_id": str(raw.get("id") or ""),
            "title": (raw.get("text") or "").strip(),
            "location": loc.strip(),
            "url": job_url,
            "apply_url": raw.get("applyUrl") or job_url,
            "jd_raw": jd,
            "salary_text": "",
            "work_mode": work_mode,
            "date_posted": posted_dt,
        })
    return items


async def async_fetch_ashby(client: httpx.AsyncClient, slug: str) -> list[dict[str, Any]]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
    resp = await async_http_request_with_retry(client, "GET", url, source_name="ashby")
    resp.raise_for_status()
    items = []
    for raw in resp.json().get("jobs", []):
        if raw.get("isListed") is False:
            continue
        loc = raw.get("location") or ""
        if raw.get("isRemote"):
            loc = f"{loc} (Remote)".strip() if loc else "Remote"
        jd = strip_html(raw.get("descriptionPlain") or raw.get("descriptionHtml") or "")
        job_url = raw.get("jobUrl") or ""
        if not job_url:
            continue
        comp = raw.get("compensation") or {}
        items.append({
            "external_id": str(raw.get("id") or ""),
            "title": (raw.get("title") or "").strip(),
            "location": loc.strip(),
            "url": job_url,
            "apply_url": raw.get("applyUrl") or job_url,
            "jd_raw": jd,
            "salary_text": comp.get("compensationTierSummary") or "",
            "work_mode": "remote" if raw.get("isRemote") else infer_work_mode(loc, jd),
            "date_posted": _parse_iso_dt(raw.get("publishedAt")),
        })
    return items


async def async_fetch_smartrecruiters(
    client: httpx.AsyncClient,
    slug: str,
    *,
    location_keywords: list[str],
    title_keywords: list[str],
    collector: RejectionCollector | None = None,
    detail_concurrency: int = 2,
) -> tuple[list[dict[str, Any]], int, set[str]]:
    items: list[dict[str, Any]] = []
    all_live_ids: set[str] = set()
    filtered_count = 0
    offset = 0
    limit = 100
    max_pages = 25
    total_found: int | None = None
    stop_reason = "cap_reached"
    det_sem = asyncio.Semaphore(max(1, detail_concurrency))

    async def _fetch_detail(raw: dict[str, Any], pid: str, job_url: str, loc: str, loc_obj: dict[str, Any], title: str) -> dict[str, Any]:
        apply_url = job_url
        jd = ""
        if pid:
            async with det_sem:
                try:
                    det_resp = await async_http_request_with_retry(
                        client,
                        "GET",
                        f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{pid}",
                        max_retries=1,
                        source_name="smartrecruiters",
                    )
                    det = det_resp.json()
                    job_url = det.get("postingUrl") or job_url
                    apply_url = det.get("applyUrl") or job_url
                    sections = ((det.get("jobAd") or {}).get("sections")) or {}
                    jd = "\n\n".join(
                        p for p in (
                            strip_html((sections.get(k) or {}).get("text") or "")
                            for k in ("companyDescription", "jobDescription", "qualifications", "additionalInformation")
                        ) if p
                    )
                except (httpx.HTTPError, ValueError) as exc:
                    logger.warning("SmartRecruiters async detail fetch failed", extra={"source": "smartrecruiters", "slug": slug, "posting_id": pid, "error": str(exc)})
        work_mode = "remote" if loc_obj.get("remote") else ("hybrid" if loc_obj.get("hybrid") else infer_work_mode(loc, jd))
        return {
            "external_id": pid,
            "title": title,
            "location": loc.strip(),
            "url": job_url,
            "apply_url": apply_url,
            "jd_raw": jd,
            "salary_text": "",
            "work_mode": work_mode,
            "date_posted": _parse_iso_dt(raw.get("releasedDate")),
        }

    use_country_in = slug.lower() in SR_MEGA_BOARDS
    page_idx = 0
    while page_idx < max_pages:
        if page_idx > 0:
            await asyncio.sleep(0.1)
        country_q = "&country=in" if use_country_in else ""
        url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?offset={offset}&limit={limit}{country_q}"
        resp = await async_http_request_with_retry(client, "GET", url, source_name="smartrecruiters")
        resp.raise_for_status()
        payload = resp.json()
        page_total = int(payload.get("totalFound") or 0)
        if page_idx == 0 and not use_country_in and page_total > 500:
            use_country_in = True
            offset = 0
            total_found = None
            all_live_ids.clear()
            items.clear()
            filtered_count = 0
            continue
        total_found = page_total or total_found
        batch = payload.get("content") or []
        if not batch:
            stop_reason = "empty_page"
            break
        pending: list[Any] = []
        for raw in batch:
            pid = str(raw.get("id") or "")
            if pid:
                all_live_ids.add(pid)
            loc_obj = raw.get("location") or {}
            loc = loc_obj.get("fullLocation") or ", ".join(
                p for p in (loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")) if p
            )
            title = (raw.get("name") or "").strip()
            job_url = f"https://jobs.smartrecruiters.com/{slug}/{pid}"
            if location_keywords or title_keywords:
                ok, reason, _conf = _evaluate_sync_filters(
                    {"title": title, "location": loc},
                    location_keywords=location_keywords,
                    title_keywords=title_keywords,
                    allow_pending_review_loc=True,
                )
                if not ok:
                    filtered_count += 1
                    if collector:
                        collector.add(
                            reason,
                            external_id=pid,
                            url=job_url,
                            title_raw=title,
                            location_raw=loc,
                        )
                    continue
            pending.append(_fetch_detail(raw, pid, job_url, loc, loc_obj, title))
        page_items = await asyncio.gather(*pending) if pending else []
        items.extend(page_items)
        if collector:
            collector.record_page(
                page_idx + 1,
                offset=offset,
                returned=len(batch),
                matched=len(page_items),
                total_available=total_found,
            )
        offset += len(batch)
        page_idx += 1
        if (offset >= total_found) if total_found else (len(batch) < limit):
            stop_reason = "exhausted"
            break
    if collector:
        collector.finish_pagination(
            stop_reason=stop_reason,
            total_available=total_found,
            total_returned=offset,
        )
    return items, filtered_count, all_live_ids


async def async_fetch_workable(client: httpx.AsyncClient, slug: str) -> list[dict[str, Any]]:
    url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}"
    resp = await async_http_request_with_retry(client, "GET", url, source_name="workable")
    resp.raise_for_status()
    items = []
    for raw in resp.json().get("jobs", []):
        loc = ", ".join(p for p in (raw.get("city"), raw.get("state"), raw.get("country")) if p)
        if raw.get("telecommuting"):
            loc = f"{loc} (Remote)".strip() if loc else "Remote"
        job_url = raw.get("url") or ""
        if not job_url:
            continue
        items.append({
            "external_id": str(raw.get("shortcode") or ""),
            "title": (raw.get("title") or "").strip(),
            "location": loc.strip(),
            "url": job_url,
            "apply_url": raw.get("application_url") or job_url,
            "jd_raw": strip_html(raw.get("description") or ""),
            "salary_text": "",
            "work_mode": "remote" if raw.get("telecommuting") else infer_work_mode(loc, ""),
            "date_posted": _parse_iso_dt(raw.get("published_on")),
        })
    return items


async def async_fetch_recruitee(client: httpx.AsyncClient, slug: str) -> list[dict[str, Any]]:
    slug = validate_board_slug(slug)
    host = f"{slug}.recruitee.com"
    url = f"https://{host}/api/offers/"
    resp = await async_safe_http_get(client, url, allowed_host=host, use_retry=True, source_name="recruitee")
    resp.raise_for_status()
    items = []
    for raw in resp.json().get("offers", []):
        loc = raw.get("location") or ", ".join(p for p in (raw.get("city"), raw.get("country")) if p)
        job_url = raw.get("careers_url") or ""
        if not job_url:
            continue
        jd = "\n\n".join(
            p for p in (strip_html(raw.get("description") or ""), strip_html(raw.get("requirements") or "")) if p
        )
        salary_obj = raw.get("salary") or {}
        salary_text = ""
        if isinstance(salary_obj, dict) and (salary_obj.get("min") or salary_obj.get("max")):
            salary_text = f"{salary_obj.get('currency', '')} {salary_obj.get('min', '')}-{salary_obj.get('max', '')}".strip()
        work_mode = "remote" if raw.get("remote") else ("hybrid" if raw.get("hybrid") else infer_work_mode(loc, jd))
        items.append({
            "external_id": str(raw.get("id") or ""),
            "title": (raw.get("title") or "").strip(),
            "location": loc.strip(),
            "url": job_url,
            "apply_url": raw.get("careers_apply_url") or job_url,
            "jd_raw": jd,
            "salary_text": salary_text,
            "work_mode": work_mode,
            "date_posted": _parse_iso_dt(raw.get("published_at") or raw.get("created_at")),
        })
    return items


async def async_fetch_company_board(
    client: httpx.AsyncClient,
    limiter: HostRateLimiter,
    company_snap: dict[str, Any],
    *,
    location_keywords: list[str],
    title_keywords: list[str],
    cooldown_map: dict[str, str],
) -> dict[str, Any]:
    """Pure-network async fetch for ONE watchlisted ATS board (ZERO DB access)."""
    t0 = time.monotonic()
    cid = company_snap["id"]
    cname = company_snap["name"]
    ats_type = company_snap["ats_type"]
    raw_slug = company_snap["board_slug"]

    batch: dict[str, Any] = {
        "company_id": cid,
        "company_name": cname,
        "ats_type": ats_type,
        "host": "",
        "status": "ok",
        "rows": [],
        "pre_filtered": 0,
        "all_live_ids": None,
        "collector": RejectionCollector(ats_type, cname),
        "duration_ms": 0,
        "error": None,
        "http_status": None,
        "err_health": "",
        "cooldown_code": None,
        "cooldown_msg": "",
    }
    if ats_type not in PUBLIC_SYNC_ATS:
        batch["status"] = "invalid"
        batch["error"] = f"{ats_type.title()} does not expose a public unauthenticated board API."
        return batch
    try:
        slug = validate_board_slug(raw_slug)
    except ValueError as exc:
        batch["status"] = "invalid"
        batch["error"] = str(exc)
        return batch

    host = ATS_HOSTS.get(ats_type, f"{slug}.recruitee.com")
    batch["host"] = host
    cd_msg = cooldown_map.get(host.lower())
    if cd_msg:
        batch["status"] = "cooldown"
        batch["error"] = cd_msg
        return batch

    try:
        async with limiter.acquire(host):
            if ats_type == "greenhouse":
                rows = await async_fetch_greenhouse(client, slug)
            elif ats_type == "lever":
                rows = await async_fetch_lever(client, slug)
            elif ats_type == "ashby":
                rows = await async_fetch_ashby(client, slug)
            elif ats_type == "smartrecruiters":
                rows, pre_f, live_ids = await async_fetch_smartrecruiters(
                    client,
                    slug,
                    location_keywords=location_keywords,
                    title_keywords=title_keywords,
                    collector=batch["collector"],
                )
                batch["pre_filtered"] = pre_f
                batch["all_live_ids"] = live_ids
            elif ats_type == "workable":
                rows = await async_fetch_workable(client, slug)
            else:
                rows = await async_fetch_recruitee(client, slug)
        batch["rows"] = rows
        batch["http_status"] = 200
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        batch["status"] = "rate_limited" if code == 429 else "error"
        batch["http_status"] = code
        batch["error"] = f"ATS board returned HTTP {code} for slug '{slug}'."
        batch["err_health"] = (
            "slug_404" if code in (404, 410)
            else "rate_limited_429" if code == 429
            else "blocked_403" if code == 403
            else "error"
        )
        if code in (429, 403):
            batch["cooldown_code"] = code
            batch["cooldown_msg"] = f"HTTP {code}"
    except httpx.TimeoutException as exc:
        batch["status"] = "error"
        batch["err_health"] = "timeout_error"
        batch["error"] = f"Timeout reaching {ats_type}: {exc}"
    except httpx.RequestError as exc:
        low_e = str(exc).lower()
        batch["status"] = "error"
        batch["err_health"] = (
            "dns_error" if ("getaddrinfo failed" in low_e or "errno 11001" in low_e or "name or service not known" in low_e)
            else "timeout_error" if "timed out" in low_e
            else "error"
        )
        batch["error"] = f"Network error reaching {ats_type}: {exc}"
    except ValueError as exc:
        batch["status"] = "error"
        batch["http_status"] = 200
        batch["err_health"] = "parse_error"
        batch["error"] = f"Parse error on {ats_type}: {exc}"

    batch["duration_ms"] = int((time.monotonic() - t0) * 1000)
    return batch


def apply_company_board_batch(
    session: Session,
    company: Company,
    batch: dict[str, Any],
    *,
    profile: Profile | None = None,
    location_keywords: list[str] | None = None,
    title_keywords: list[str] | None = None,
    exclude_blocked: bool = True,
    cfg: "PersonalConfig | None" = None,
    commit: bool = True,
) -> dict[str, Any]:
    """Single serialized SQLite writer transaction for ONE fetched ATS board batch."""
    with DB_WRITE_LOCK:
        return _apply_company_board_batch_unlocked(
            session,
            company,
            batch,
            profile=profile,
            location_keywords=location_keywords,
            title_keywords=title_keywords,
            exclude_blocked=exclude_blocked,
            cfg=cfg,
            commit=commit,
        )


def _apply_company_board_batch_unlocked(
    session: Session,
    company: Company,
    batch: dict[str, Any],
    *,
    profile: Profile | None = None,
    location_keywords: list[str] | None = None,
    title_keywords: list[str] | None = None,
    exclude_blocked: bool = True,
    cfg: "PersonalConfig | None" = None,
    commit: bool = True,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "company_id": company.id,
        "company_name": company.name,
        "ats_type": company.ats_type,
        "fetched": 0,
        "added": 0,
        "merged": 0,
        "skipped_duplicates": 0,
        "filtered_out": 0,
        "expired": 0,
        "error": batch.get("error"),
        "duration_ms": batch.get("duration_ms", 0),
    }
    collector: RejectionCollector = batch.get("collector") or RejectionCollector(company.ats_type, company.name)
    st = batch.get("status", "ok")

    if st == "invalid":
        return result

    if st == "cooldown":
        record_sync_run(
            session,
            source_name=company.ats_type,
            company_id=company.id,
            company_name=company.name,
            status="cooldown",
            error=result["error"] or "",
            page_logs_json=collector.page_logs_json(),
            commit=commit,
        )
        return result

    if st != "ok":
        if batch.get("cooldown_code") in (429, 403) and batch.get("host"):
            trip_domain_cooldown(
                session,
                batch["host"],
                status_code=int(batch["cooldown_code"]),
                hours=6,
                reason=batch.get("cooldown_msg") or f"HTTP {batch['cooldown_code']}",
                commit=commit,
            )
        now_err = datetime.now(timezone.utc)
        company.board_health = batch.get("err_health") or "error"
        company.last_http_status = batch.get("http_status")
        company.last_sync_error = (result["error"] or "")[:400]
        company.last_sync_at = now_err
        company.last_synced_at = now_err
        session.add(company)
        record_sync_run(
            session,
            source_name=company.ats_type,
            company_id=company.id,
            company_name=company.name,
            status="rate_limited" if st == "rate_limited" else "error",
            duration_ms=int(batch.get("duration_ms") or 0),
            error=result["error"] or "",
            page_logs_json=collector.page_logs_json(),
            commit=commit,
        )
        return result

    rows = batch.get("rows") or []
    pre_filtered = int(batch.get("pre_filtered") or 0)
    all_live_ids = batch.get("all_live_ids")
    loc_kws = [k.strip().lower() for k in (location_keywords or (cfg.target_cities if cfg is not None else [])) if k.strip()]
    title_kws = [k.strip().lower() for k in (title_keywords or (cfg.eng_title_keywords if cfg is not None else [])) if k.strip()]
    eff_cfg = cfg if cfg is not None else get_personal_config(session)

    result["fetched"] = len(rows) + pre_filtered
    live_canonical_urls = {canonicalize_url(r["url"]) for r in rows if r.get("url")}
    if all_live_ids is None:
        all_live_ids = {str(r["external_id"]) for r in rows if r.get("external_id")}

    kept_postings: list[RawJobPosting] = []
    filtered_now = pre_filtered
    for row in rows:
        if not row["title"] or not row["url"]:
            filtered_now += 1
            collector.add("missing_fields", external_id=row.get("external_id", ""), url=row.get("url", ""), title_raw=row.get("title", ""), location_raw=row.get("location", ""))
            continue
        loc_conf = ""
        if loc_kws or title_kws:
            ok, reason, loc_conf = _evaluate_sync_filters(
                row,
                location_keywords=loc_kws,
                title_keywords=title_kws,
                cfg=eff_cfg,
                allow_pending_review_loc=(
                    company.ats_type == "smartrecruiters" and not str(row.get("jd_raw") or "").strip()
                ),
            )
            if not ok:
                filtered_now += 1
                collector.add(
                    reason,
                    external_id=row.get("external_id", ""),
                    url=row.get("url", ""),
                    title_raw=row.get("title", ""),
                    location_raw=row.get("location", ""),
                )
                continue
        kept_postings.append(RawJobPosting(
            source_name=company.ats_type,
            external_id=row["external_id"],
            company_name=company.name,
            title=row["title"],
            location=row["location"],
            work_mode=row["work_mode"],
            apply_url=row["apply_url"] or row["url"],
            source_url=row["url"],
            salary_text=row["salary_text"],
            jd_raw=row["jd_raw"],
            ats_type=company.ats_type,
            date_posted=row.get("date_posted"),
            primary_apply_kind="direct_ats",
            location_confidence=(
                loc_conf if loc_conf in {"exact", "review"}
                else ("review" if loc_conf == "review_pending" else "")
            ),
        ))

    stats = ingest_postings(
        session,
        kept_postings,
        profile=profile,
        company=company,
        source_label="ats_sync",
        exclude_blocked=exclude_blocked,
        collector=collector,
        commit=commit,
    )

    expired_count = 0
    if result["fetched"] > 0 and company.id is not None:
        miss_threshold = max(1, int(eff_cfg.missed_sync_expire_threshold or 2))
        now_diff = datetime.now(timezone.utc)
        tracked = session.exec(
            select(Job).where(
                Job.company_id == company.id,
                Job.source == "ats_sync",
                Job.is_active == True,  # noqa: E712
            )
        ).all()
        country_filtered = (
            company.ats_type == "smartrecruiters"
            and (slug.lower() in SR_MEGA_BOARDS or result["fetched"] > 500)
        )
        if _is_partial_feed(result["fetched"], len(tracked)):
            note = (
                f"Skipped auto-expiry: partial feed detected "
                f"({result['fetched']} fetched vs {len(tracked)} active tracked roles)."
            )
            logger.warning("%s · %s: %s", company.ats_type, company.name, note)
            result["feed_diff_note"] = note
        else:
            for tj in tracked:
                if _should_skip_expiry_for_country_filter(tj, country_filtered):
                    continue
                still_present = (
                    (tj.external_id and tj.external_id in all_live_ids)
                    or (tj.canonical_url in live_canonical_urls)
                )
                if still_present:
                    tj.last_seen_in_feed_at = now_diff
                    tj.missed_sync_count = 0
                    tj.listing_closed = False
                    session.add(tj)
                else:
                    tj.missed_sync_count = int(tj.missed_sync_count or 0) + 1
                    if tj.missed_sync_count >= miss_threshold:
                        was_closed = bool(tj.listing_closed)
                        tj.listing_closed = True
                        has_app = (
                            tj.id is not None
                            and session.exec(select(Application.id).where(Application.job_id == tj.id).limit(1)).first() is not None
                        )
                        if not was_closed and tj.id is not None:
                            session.add(TimelineEvent(
                                job_id=tj.id,
                                event_type="auto_expired",
                                summary=f"Absent from {company.ats_type} feed for {tj.missed_sync_count} consecutive sync(s) — marked Listing Closed.",
                                occurred_at=now_diff,
                            ))
                        if tj.status == "discovered" and not has_app:
                            tj.is_active = False
                            tj.closed_at = now_diff
                            expired_count += 1
                    session.add(tj)

    now_ok = datetime.now(timezone.utc)
    company.last_synced_at = now_ok
    company.last_sync_at = now_ok
    company.last_http_status = 200
    company.last_sync_error = ""
    just_matched = (stats["added"] + stats["merged"]) > 0 or len(kept_postings) > 0
    if just_matched:
        company.consecutive_empty_syncs = 0
        company.board_health = "healthy"
    elif result["fetched"] > 0:
        company.consecutive_empty_syncs = int(company.consecutive_empty_syncs or 0) + 1
        company.board_health = "ok_zero_blr"
    else:
        company.board_health = "ok_zero_blr"
    if _maybe_demote_cold_board(session, company, now=now_ok, just_matched=just_matched):
        result["demoted_to_weekly"] = True
    session.add(company)
    if commit:
        session.commit()
    else:
        session.flush()

    result["added"] = stats["added"]
    result["merged"] = stats["merged"]
    result["skipped_duplicates"] = stats["skipped_duplicates"]
    result["filtered_out"] = filtered_now + stats["filtered_out"]
    result["expired"] = expired_count

    record_sync_run(
        session,
        source_name=company.ats_type,
        company_id=company.id,
        company_name=company.name,
        status="ok",
        fetched=result["fetched"],
        added=result["added"],
        merged=result["merged"],
        filtered=result["filtered_out"],
        expired=expired_count,
        duration_ms=int(batch.get("duration_ms") or 0),
        rejection_counts=collector.counts,
        rejection_samples=collector.samples,
        page_logs_json=collector.page_logs_json(),
        commit=commit,
    )
    return result


async def async_fetch_all_companies(
    company_snaps: list[dict[str, Any]],
    *,
    location_keywords: list[str],
    title_keywords: list[str],
    cooldown_map: dict[str, str],
    client: httpx.AsyncClient | None = None,
    limiter: HostRateLimiter | None = None,
) -> list[dict[str, Any]]:
    """Concurrently fetch ATS boards across platforms with bounded per-host and global concurrency."""
    eff_limiter = limiter or HostRateLimiter(global_limit=14, default_per_host=2)
    own_client = client is None
    eff_client = client or create_async_http_client(timeout=25.0)
    try:
        tasks = [
            async_fetch_company_board(
                eff_client,
                eff_limiter,
                snap,
                location_keywords=location_keywords,
                title_keywords=title_keywords,
                cooldown_map=cooldown_map,
            )
            for snap in company_snaps
        ]
        raw_results = await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        if own_client:
            await eff_client.aclose()

    out: list[dict[str, Any]] = []
    for snap, item in zip(company_snaps, raw_results):
        if isinstance(item, BaseException):
            out.append({
                "company_id": snap["id"],
                "company_name": snap["name"],
                "ats_type": snap["ats_type"],
                "host": ATS_HOSTS.get(snap["ats_type"], ""),
                "status": "error",
                "rows": [],
                "pre_filtered": 0,
                "all_live_ids": None,
                "collector": RejectionCollector(snap["ats_type"], snap["name"]),
                "duration_ms": 0,
                "error": f"{snap['ats_type']} fetch crashed: {item}",
                "http_status": None,
                "err_health": "error",
                "cooldown_code": None,
                "cooldown_msg": "",
            })
        else:
            out.append(item)
    return out
