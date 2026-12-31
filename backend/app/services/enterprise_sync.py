from datetime import datetime, timezone
import logging
import random
import re
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
import httpx

if TYPE_CHECKING:
    from .app_config import PersonalConfig

logger = logging.getLogger(__name__)
from sqlmodel import Session, select

from ..database import DB_WRITE_LOCK
from ..models import Application, Job, Profile, TimelineEvent
from .ats import canonicalize_url, infer_work_mode
from .ats_sync import strip_html
from .app_config import get_personal_config, get_setting, set_setting
from .http_utils import http_request_with_retry, safe_http_get
from .jsonld_crawler import _extract_sitemap_urls, parse_jobposting_jsonld
from .ingestion import (
    RawJobPosting,
    RejectionCollector,
    ingest_postings,
    is_domain_in_cooldown,
    record_sync_run,
    trip_domain_cooldown,
)
from .scoring import (
    ENG_TITLE_KEYWORDS,
    evaluate_location_match,
    hard_mismatch_code,
    is_go_role,
    is_hard_mismatch_jd,
    matches_eng_title,
)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
    "Accept": "application/json",
}

ENG_KEEP_KW = ENG_TITLE_KEYWORDS

# Canonical registry of all 23 Phenom official widget bases (shared with jd_enricher.py).
PHENOM_BASES: dict[str, str] = {
    "cisco": "https://careers.cisco.com",
    "adobe": "https://careers.adobe.com",
    "ge healthcare": "https://careers.gehealthcare.com",
    "mastercard": "https://careers.mastercard.com",
    "hpe": "https://careers.hpe.com",
    "philips": "https://www.careers.philips.com",
    "evernorth": "https://jobs.thecignagroup.com",
    "merck kgaa": "https://careers.merckgroup.com",
    "danaher": "https://jobs.danaher.com",
    "gsk": "https://jobs.gsk.com",
    "thermo fisher": "https://jobs.thermofisher.com",
    "eli lilly": "https://careers.lilly.com",
    "roche": "https://careers.roche.com",
    "athenahealth": "https://careers.athenahealth.com",
    "state street": "https://careers.statestreet.com",
    "baker hughes": "https://careers.bakerhughes.com",
    "ge aerospace": "https://careers.geaerospace.com",
    "abb": "https://careers.abb",
    "ebay": "https://jobs.ebayinc.com",
    "wex": "https://careers.wexinc.com",
    "idfc first bank": "https://careers.idfcfirst.bank.in",
    "ecolab": "https://jobs.ecolab.com",
    "siemens healthineers": "https://careers.siemens-healthineers.com",
}

# Disabled/retired portals documented explicitly for auditability (never polled).
DISABLED_ENTERPRISE_PORTALS: tuple[dict[str, str], ...] = (
    {"key": "jibe_official", "company_name": "Booking.com", "reason": "retired DNS/404"},
    {"key": "jibe_official", "company_name": "Schneider Electric", "reason": "95.7% error / careers.se.com timeouts (Workday)"},
    {"key": "atlassian_careers", "company_name": "Atlassian", "reason": "14 runs / 0 fetched"},
)

_SITEMAP_JOB_PATH_RE = re.compile(r"/(jobs?|careers?|openings?|positions?|roles?|vacanc)/", re.IGNORECASE)
_INDIA_WORD_RE = re.compile(r"(?<![a-z])india(?![a-z])", re.IGNORECASE)


def _sanitize_redirect_location(raw: str | None) -> str:
    s = (raw or "").strip()
    if not s:
        return "(empty)"
    parts = urlsplit(s)
    if parts.scheme or parts.netloc:
        return f"{parts.scheme}://{parts.netloc}{parts.path}"[:240]
    return s[:240]


class OracleRedirectError(RuntimeError):
    """Raised when Oracle Recruiting Cloud returns 3xx SSO/WAF redirect (never followed)."""

    error_type = "redirect_302"

    def __init__(self, status_code: int, location: str, host: str) -> None:
        self.status_code = status_code
        self.location = _sanitize_redirect_location(location)
        self.host = host
        super().__init__(f"{host} returned HTTP {status_code} (redirect_302 -> {self.location})")


def _is_eng_title(title: str, *, cfg: "PersonalConfig | None" = None) -> bool:
    return matches_eng_title(title, None if cfg is not None else ENG_KEEP_KW, cfg=cfg)


def _parse_any_dt(raw: str | int | float | None) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        ts = raw / 1000.0 if raw > 1e11 else float(raw)
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OSError, ValueError):
            return None
    s = str(raw).strip()
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00").replace("+0000", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _run_portal_wrapper(
    session: Session,
    *,
    portal_key: str,
    company_name: str,
    host: str,
    fetcher,
    profile: Profile | None,
    cfg: "PersonalConfig | None" = None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    cd = is_domain_in_cooldown(session, host)
    if cd:
        msg = f"{host} is in cooldown until {cd.cooldown_until.isoformat()} ({cd.reason})."
        record_sync_run(session, source_name=portal_key, company_name=company_name, status="cooldown", error=msg)
        return {
            "portal": portal_key,
            "company_name": company_name,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "error": msg,
        }

    collector = RejectionCollector(portal_key, company_name)
    try:
        try:
            postings, raw_fetched = fetcher(collector)
        except TypeError:
            postings, raw_fetched = fetcher()
    except OracleRedirectError as exc:
        msg = f"{company_name} portal returned HTTP {exc.status_code} (redirect_302 -> {exc.location})."
        record_sync_run(
            session,
            source_name=portal_key,
            company_name=company_name,
            status="error",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error=msg,
            page_logs_json=collector.page_logs_json(),
        )
        return {
            "portal": portal_key,
            "company_name": company_name,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "error_type": "redirect_302",
            "error": msg,
        }
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if 300 <= code < 400:
            safe_loc = _sanitize_redirect_location(exc.response.headers.get("location"))
            logger.warning(
                "Enterprise portal redirect",
                extra={"source": portal_key, "company": company_name, "host": host, "status_code": code, "location": safe_loc},
            )
            msg = f"{company_name} portal returned HTTP {code} (redirect_302 -> {safe_loc})."
            record_sync_run(
                session,
                source_name=portal_key,
                company_name=company_name,
                status="error",
                duration_ms=int((time.monotonic() - t0) * 1000),
                error=msg,
                page_logs_json=collector.page_logs_json(),
            )
            return {
                "portal": portal_key,
                "company_name": company_name,
                "fetched": 0,
                "added": 0,
                "merged": 0,
                "filtered_out": 0,
                "error_type": "redirect_302",
                "error": msg,
            }
        if code in (429, 403):
            ra_raw = (exc.response.headers.get("retry-after") or "").strip()
            cd_hours = 6
            if ra_raw.isdigit():
                ra_secs = int(ra_raw)
                cd_hours = max(1, min(24, (ra_secs + 3599) // 3600))
                if ra_secs <= 15:
                    time.sleep(float(ra_secs))
            trip_domain_cooldown(session, host, status_code=code, hours=cd_hours, reason=f"HTTP {code}")
        err_kind = "rate_limited_429" if code == 429 else ("blocked_403" if code == 403 else ("slug_404" if code in (404, 410) else "error"))
        msg = f"{company_name} portal returned HTTP {code} ({err_kind})."
        record_sync_run(
            session,
            source_name=portal_key,
            company_name=company_name,
            status="rate_limited" if code == 429 else "error",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error=msg,
            page_logs_json=collector.page_logs_json(),
        )
        return {
            "portal": portal_key,
            "company_name": company_name,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "error_type": err_kind,
            "error": msg,
        }
    except httpx.TimeoutException as exc:
        msg = f"{company_name} portal timeout_error: {exc}"
        record_sync_run(
            session,
            source_name=portal_key,
            company_name=company_name,
            status="error",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error=msg,
            page_logs_json=collector.page_logs_json(),
        )
        return {
            "portal": portal_key,
            "company_name": company_name,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "error_type": "timeout_error",
            "error": msg,
        }
    except Exception as exc:
        exc_s = str(exc)
        low_e = exc_s.lower()
        if "getaddrinfo failed" in low_e or "errno 11001" in low_e or "name or service not known" in low_e:
            err_kind = "dns_error"
        elif "timed out" in low_e or "timeout" in low_e:
            err_kind = "timeout_error"
        else:
            err_kind = "parse_error" if isinstance(exc, ValueError) else "error"
        msg = f"{company_name} portal {err_kind}: {exc_s}"
        record_sync_run(
            session,
            source_name=portal_key,
            company_name=company_name,
            status="error",
            duration_ms=int((time.monotonic() - t0) * 1000),
            error=msg,
            page_logs_json=collector.page_logs_json(),
        )
        return {
            "portal": portal_key,
            "company_name": company_name,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "error_type": err_kind,
            "error": msg,
        }

    pcfg = cfg if cfg is not None else get_personal_config(session)
    kept: list[RawJobPosting] = []
    # Count raw rejects already tracked in collector vs uncategorized difference
    pre_filtered = max(0, raw_fetched - len(postings))
    for p in postings:
        if not p.title or not p.apply_url:
            pre_filtered += 1
            collector.add("missing_fields", url=p.apply_url, title_raw=p.title, location_raw=p.location)
            continue
        if not _is_eng_title(p.title, cfg=pcfg):
            pre_filtered += 1
            collector.add("title_miss", url=p.apply_url, title_raw=p.title, location_raw=p.location)
            continue
        loc_ok, _loc_conf = evaluate_location_match(
            p.location or "", p.jd_raw or "", pcfg.target_cities, cfg=pcfg
        )
        if not loc_ok:
            pre_filtered += 1
            collector.add("not_blr", url=p.apply_url, title_raw=p.title, location_raw=p.location)
            continue
        if not is_go_role(p.title, p.jd_raw, cfg=pcfg):
            bad_jd, _msg, bad_code = hard_mismatch_code(p.title, p.jd_raw, cfg=pcfg)
            if bad_jd:
                pre_filtered += 1
                collector.add(bad_code or "hard_mismatch_jd", url=p.apply_url, title_raw=p.title, location_raw=p.location)
                continue
        kept.append(p)

    stats = ingest_postings(session, kept, profile=profile, source_label=portal_key, collector=collector)
    # Layer 1 feed-diff expiry for full-list enterprise portals (skip sitemap_jsonld incremental fetches!)
    expired_count = 0
    if portal_key != "sitemap_jsonld" and len(postings) >= 1:
        miss_threshold = max(1, int(pcfg.missed_sync_expire_threshold or 2))
        now_diff = datetime.now(timezone.utc)
        live_urls = {canonicalize_url(p.apply_url) for p in postings if p.apply_url}
        live_ids = {str(p.external_id) for p in postings if p.external_id}
        existing_rows = session.exec(
            select(Job).where(
                Job.source == portal_key,
                Job.company_name == company_name,
                Job.is_active == True,  # noqa: E712
            )
        ).all()
        for ej in existing_rows:
            still_present = (ej.external_id and ej.external_id in live_ids) or (ej.canonical_url in live_urls)
            if still_present:
                ej.last_seen_in_feed_at = now_diff
                ej.missed_sync_count = 0
                ej.listing_closed = False
                session.add(ej)
            else:
                ej.missed_sync_count = int(ej.missed_sync_count or 0) + 1
                if ej.missed_sync_count >= miss_threshold:
                    was_closed = bool(ej.listing_closed)
                    ej.listing_closed = True
                    has_app = (
                        ej.id is not None
                        and session.exec(select(Application.id).where(Application.job_id == ej.id).limit(1)).first() is not None
                    )
                    if not was_closed and ej.id is not None:
                        session.add(TimelineEvent(
                            job_id=ej.id,
                            event_type="auto_expired",
                            summary=f"Absent from {company_name} official feed for {ej.missed_sync_count} consecutive sync(s) — marked Listing Closed.",
                            occurred_at=now_diff,
                        ))
                    if ej.status == "discovered" and not has_app:
                        ej.is_active = False
                        ej.closed_at = now_diff
                        expired_count += 1
                session.add(ej)
        session.commit()
    total_filtered = pre_filtered + stats["filtered_out"]
    record_sync_run(
        session,
        source_name=portal_key,
        company_name=company_name,
        status="ok",
        fetched=raw_fetched,
        added=stats["added"],
        merged=stats["merged"],
        filtered=total_filtered,
        expired=expired_count,
        duration_ms=int((time.monotonic() - t0) * 1000),
        rejection_counts=collector.counts,
        rejection_samples=collector.samples,
        page_logs_json=collector.page_logs_json(),
    )
    return {
        "portal": portal_key,
        "company_name": company_name,
        "fetched": raw_fetched,
        "added": stats["added"],
        "merged": stats["merged"],
        "filtered_out": total_filtered,
        "expired": expired_count,
        "error": None,
    }


def _fetch_amazon(
    collector: RejectionCollector | None = None,
    *,
    max_pages: int = 25,
    city: str = "Bengaluru",
    country_code: str = "IND",
    cfg: "PersonalConfig | None" = None,
) -> tuple[list[RawJobPosting], int]:
    """Fetch exact Amazon Bengaluru software-dev postings across ALL pages (zero early-stop shortcut)."""
    out: list[RawJobPosting] = []
    total_seen = 0
    seen_ids: set[str] = set()
    total_hits: int | None = None
    stop_reason = "cap_reached"
    with httpx.Client(timeout=20.0, headers=HEADERS) as c:
        for page_idx in range(max_pages):
            offset = page_idx * 100
            if page_idx > 0:
                time.sleep(0.35)
            # Exact city+country filter (~219 pure BLR hits in 3 pages vs 2,605 global hits from loose loc_query!)
            loc_params = (
                f"normalized_country_code%5B%5D={country_code}&normalized_city_name%5B%5D={city}"
                if city and country_code
                else "loc_query=Bengaluru%2C+India"
            )
            url = (
                "https://www.amazon.jobs/en/search.json"
                f"?{loc_params}&category%5B%5D=software-development&result_limit=100&offset={offset}&sort=recent"
            )
            r = http_request_with_retry(c, "GET", url, max_retries=2, source_name="amazon_jobs")
            r.raise_for_status()
            payload = r.json() or {}
            jobs = payload.get("jobs") or []
            if not jobs:
                stop_reason = "empty_page"
                break
            total_hits = int(payload.get("hits") or 0) or total_hits
            total_seen += len(jobs)
            blr_in_page = 0
            for j in jobs:
                ext_id = str(j.get("id_icims") or j.get("id") or "")
                if ext_id and ext_id in seen_ids:
                    continue
                if ext_id:
                    seen_ids.add(ext_id)
                loc = j.get("normalized_location") or f"{j.get('city', '')}, {j.get('country_code', '')}"
                jd = "\n\n".join(
                    strip_html(str(j.get(k) or ""))
                    for k in ("description", "basic_qualifications", "preferred_qualifications")
                    if j.get(k)
                )
                loc_ok, loc_conf = evaluate_location_match(loc, jd, cfg=cfg)
                if not loc_ok:
                    if collector:
                        collector.add("not_blr", external_id=str(j.get("id") or ""), title_raw=str(j.get("title") or ""), location_raw=loc)
                    continue
                blr_in_page += 1
                path = (j.get("job_path") or "").strip()
                if not path:
                    if collector:
                        collector.add("missing_fields", title_raw=str(j.get("title") or ""), location_raw=loc)
                    continue
                apply_url = f"https://www.amazon.jobs{path}" if path.startswith("/") else path
                out.append(RawJobPosting(
                    source_name="amazon_jobs",
                    external_id=ext_id,
                    company_name="Amazon",
                    title=str(j.get("title") or "").strip(),
                    location="Bengaluru, India" if loc_conf == "exact" else loc,
                    work_mode=infer_work_mode(loc, jd),
                    apply_url=apply_url,
                    source_url=apply_url,
                    jd_raw=jd,
                    ats_type="custom",
                    date_posted=_parse_any_dt(j.get("posted_date")),
                    primary_apply_kind="direct_ats",
                    location_confidence=loc_conf,
                ))
            if collector:
                collector.record_page(
                    page_idx + 1,
                    offset=offset,
                    returned=len(jobs),
                    matched=blr_in_page,
                    total_available=total_hits,
                )
            if (offset + len(jobs) >= total_hits) if total_hits else (len(jobs) < 100):
                stop_reason = "exhausted"
                break
    if collector:
        collector.finish_pagination(
            stop_reason=stop_reason,
            total_available=total_hits,
            total_returned=total_seen,
        )
    return out, total_seen


def _fetch_atlassian(
    collector: RejectionCollector | None = None,
    *,
    cfg: "PersonalConfig | None" = None,
) -> tuple[list[RawJobPosting], int]:
    out: list[RawJobPosting] = []
    with httpx.Client(timeout=20.0, headers=HEADERS) as c:
        r = http_request_with_retry(c, "GET", "https://www.atlassian.com/endpoint/careers/listings", max_retries=2, source_name="atlassian_careers")
        r.raise_for_status()
        rows = r.json() if isinstance(r.json(), list) else []
    for j in rows:
        locs = [str(x) for x in (j.get("locations") or [])]
        jd = "\n\n".join(
            strip_html(str(j.get(k) or ""))
            for k in ("overview", "responsibilities", "qualifications")
            if j.get(k)
        )
        matched_conf = ""
        matched_loc = ""
        for x in locs:
            ok, conf = evaluate_location_match(x, jd, cfg=cfg)
            if ok and (conf == "exact" or not matched_conf):
                matched_conf = conf
                matched_loc = x
                if conf == "exact":
                    break
        if not matched_conf:
            if collector:
                collector.add("not_blr", external_id=str(j.get("id") or ""), title_raw=str(j.get("title") or ""), location_raw=" | ".join(locs)[:200])
            continue
        url = str(j.get("applyUrl") or "").strip()
        if not url:
            if collector:
                collector.add("missing_fields", title_raw=str(j.get("title") or ""), location_raw=matched_loc)
            continue
        out.append(RawJobPosting(
            source_name="atlassian_careers",
            external_id=str(j.get("id") or ""),
            company_name="Atlassian",
            title=str(j.get("title") or "").strip(),
            location="Bengaluru, India" if matched_conf == "exact" else matched_loc,
            work_mode=infer_work_mode(" ".join(locs), jd),
            apply_url=url,
            source_url=url,
            jd_raw=jd,
            ats_type="icims" if "icims.com" in url.lower() else "custom",
            primary_apply_kind="direct_ats",
            location_confidence=matched_conf,
        ))
    return out, len(rows)


def _fetch_phenom(
    company_name: str,
    base_url: str,
    *,
    cities: list[str] | None = None,
    country_india: bool = False,
    max_jobs: int = 100,
    max_total: int = 1000,
    known_urls: set[str] | None = None,
    known_ids: set[str] | None = None,
    collector: RejectionCollector | None = None,
    cfg: "PersonalConfig | None" = None,
) -> tuple[list[RawJobPosting], int]:
    out: list[RawJobPosting] = []
    seen_seqs: set[str] = set()
    known_url_set = set(known_urls or ())
    known_id_set = set(known_ids or ())
    total_seen = 0
    total_hits: int | None = None
    stop_reason = "cap_reached"
    page_idx = 0
    selected: dict[str, list[str]] = {}
    if country_india:
        selected["country"] = ["India"]
    elif cities:
        selected["city"] = cities
    page_size = max(10, min(100, int(max_jobs or 100)))
    details_fetched = 0
    max_details = 30
    with httpx.Client(timeout=20.0, headers={**HEADERS, "Content-Type": "application/json"}) as c:
        from_offset = 0
        while from_offset < max_total:
            if from_offset > 0:
                time.sleep(0.35)
            page_idx += 1
            payload = {
                "lang": "en_us",
                "deviceType": "desktop",
                "country": "us",
                "pageName": "search-results",
                "ddoKey": "refineSearch",
                "sortBy": "",
                "subsearch": "",
                "from": from_offset,
                "jobs": True,
                "counts": False,
                "all_fields": ["country", "city", "category"],
                "size": page_size,
                "clearAll": False,
                "jdsource": "facets",
                "isSliderEnable": False,
                "pageId": "page11",
                "siteType": "external",
                "keywords": "software engineer",
                "global": True,
                "selected_fields": selected,
            }
            r = http_request_with_retry(c, "POST", f"{base_url.rstrip('/')}/widgets", json=payload, max_retries=2, source_name="phenom_official")
            r.raise_for_status()
            rs_obj = r.json().get("refineSearch") or {}
            total_hits = int(rs_obj.get("totalHits") or 0) or total_hits
            jobs = ((rs_obj.get("data")) or {}).get("jobs") or []
            if not jobs:
                stop_reason = "empty_page"
                break
            total_seen += len(jobs)
            page_matched = 0
            for j in jobs:
                seq = str(j.get("jobSeqNo") or j.get("jobId") or "").strip()
                if seq and seq in seen_seqs:
                    continue
                if seq:
                    seen_seqs.add(seq)
                loc_raw = f"{j.get('city','')} {j.get('state','')} {j.get('location','')} {j.get('cityStateCountry','')}".strip()
                teaser = strip_html(str(j.get("descriptionTeaser") or ""))
                loc_ok, loc_conf = evaluate_location_match(loc_raw, teaser, cfg=cfg)
                if not loc_ok:
                    continue
                title = str(j.get("title") or "").strip()
                if not _is_eng_title(title, cfg=cfg) or (not is_go_role(title, teaser, cfg=cfg) and is_hard_mismatch_jd(title, "", cfg=cfg)[0]):
                    continue
                apply_url = str(j.get("applyUrl") or "").strip()
                if not apply_url and seq:
                    apply_url = f"{base_url.rstrip('/')}/global/en/job/{seq}"
                if not apply_url:
                    continue
                skills = ", ".join(str(s) for s in (j.get("ml_skills") or [])[:25])
                jd = f"{teaser}\n\nSkills: {skills}".strip() if skills else teaser
                req_id = str(j.get("reqId") or j.get("jobId") or "").strip()
                apply_base = apply_url.split("?", 1)[0]
                skip_detail = (
                    (seq and seq in known_id_set)
                    or (req_id and req_id in known_id_set)
                    or apply_url in known_url_set
                    or apply_base in known_url_set
                )
                # Fetch full real JD BEFORE ingest (skipping already-known postings on repeat syncs).
                if seq and not skip_detail and details_fetched < max_details:
                    try:
                        rd = c.post(
                            f"{base_url.rstrip('/')}/widgets",
                            json={"lang": "en_us", "deviceType": "desktop", "country": "us", "pageName": "job", "ddoKey": "jobDetail", "jobSeqNo": seq},
                        )
                        if rd.status_code == 200:
                            job_obj = (((rd.json().get("jobDetail") or {}).get("data")) or {}).get("job") or {}
                            full_desc = strip_html(str(job_obj.get("description") or ""))
                            if len(full_desc) > len(jd):
                                jd = f"{full_desc}\n\nSkills: {skills}".strip() if skills else full_desc
                        details_fetched += 1
                        time.sleep(0.15)
                    except httpx.HTTPError as exc:
                        logger.warning("Phenom jobDetail fetch failed", extra={"source": "phenom_official", "company": company_name, "seq": seq, "error": str(exc)})
                page_matched += 1
                out.append(RawJobPosting(
                    source_name="phenom_official",
                    external_id=str(j.get("reqId") or j.get("jobId") or ""),
                    company_name=company_name,
                    title=title,
                    location="Bengaluru, India" if loc_conf == "exact" else loc_raw,
                    work_mode=infer_work_mode(loc_raw, jd),
                    apply_url=apply_url,
                    source_url=apply_url,
                    jd_raw=jd,
                    ats_type="workday" if "myworkdayjobs.com" in apply_url.lower() else "custom",
                    date_posted=_parse_any_dt(j.get("postedDate") or j.get("dateCreated")),
                    primary_apply_kind="direct_ats",
                    location_confidence=loc_conf,
                ))
            if collector:
                collector.record_page(
                    page_idx,
                    offset=from_offset,
                    returned=len(jobs),
                    matched=page_matched,
                    total_available=total_hits,
                )
            from_offset += len(jobs)
            if (from_offset >= total_hits) if total_hits else (len(jobs) < page_size):
                stop_reason = "exhausted"
                break
    if collector:
        collector.finish_pagination(
            stop_reason=stop_reason,
            total_available=total_hits,
            total_returned=total_seen,
        )
    return out, total_seen


def _fetch_eightfold_pcsx(
    company_name: str,
    base_url: str,
    domain: str,
    *,
    query: str | None = None,
    num: int = 100,
    max_pages: int = 10,
    page_size: int = 10,
    max_details: int = 16,
    known_urls: set[str] | None = None,
    known_ids: set[str] | None = None,
    client_override: httpx.Client | None = None,
    sleep_fn=time.sleep,
    collector: RejectionCollector | None = None,
    cfg: "PersonalConfig | None" = None,
) -> tuple[list[RawJobPosting], int]:
    """Fetch official Eightfold PCSX careers API with polite pagination (server caps page size at 10) + immediate 429/403 abort."""
    out: list[RawJobPosting] = []
    positions: list[dict[str, Any]] = []
    seen_pids: set[str] = set()
    known_url_set = set(known_urls or ())
    known_id_set = set(known_ids or ())
    search_query = "software engineer" if query is None else query
    details_fetched = 0
    total_avail_seen: int | None = None
    stop_reason = "cap_reached"

    def _run(c: httpx.Client) -> None:
        nonlocal details_fetched, total_avail_seen, stop_reason
        total_cap = max(1, min(int(num or 40), max_pages * page_size))
        pages = max(1, min(max_pages, (total_cap + page_size - 1) // page_size))
        for page_idx in range(pages):
            if page_idx > 0:
                sleep_fn(random.uniform(3.0, 4.5))
            start = page_idx * page_size
            r = c.get(
                f"{base_url.rstrip('/')}/api/pcsx/search",
                params={
                    "domain": domain,
                    "query": search_query,
                    "location": "Bengaluru, Karnataka, India",
                    "start": start,
                    "num": page_size,
                },
            )
            if r.status_code in (429, 403):
                stop_reason = "rate_limited_429" if r.status_code == 429 else "blocked_403"
                if collector:
                    collector.finish_pagination(
                        stop_reason=stop_reason,
                        total_available=total_avail_seen,
                        total_returned=len(positions),
                    )
                # Abort remaining pages for this host immediately so _run_portal_wrapper records DomainCooldown + honors Retry-After
                r.raise_for_status()
            r.raise_for_status()
            data = (r.json().get("data")) or {}
            batch = data.get("positions") or []
            if not batch:
                stop_reason = "empty_page"
                break
            page_new = 0
            for p in batch:
                pid = str(p.get("id") or "").strip()
                if pid and pid in seen_pids:
                    continue
                if pid:
                    seen_pids.add(pid)
                positions.append(p)
                page_new += 1
            total_avail = data.get("count")
            if isinstance(total_avail, int):
                total_avail_seen = total_avail
            if collector:
                collector.record_page(
                    page_idx + 1,
                    offset=start,
                    returned=len(batch),
                    matched=page_new,
                    total_available=total_avail_seen,
                )
            if isinstance(total_avail, int) and total_avail > 0:
                if (start + len(batch)) >= total_avail:
                    stop_reason = "exhausted"
                    break
            elif len(batch) < page_size:
                stop_reason = "exhausted"
                break
        if collector:
            collector.finish_pagination(
                stop_reason=stop_reason,
                total_available=total_avail_seen,
                total_returned=len(positions),
            )

        for p in positions:
            locs = [str(x) for x in (p.get("standardizedLocations") or p.get("locations") or [])]
            loc_ok, loc_conf = (True, "exact") if not locs else (False, "rejected")
            matched_loc = locs[0] if locs else "Bengaluru, India"
            if locs:
                for x in locs:
                    ok, conf = evaluate_location_match(x, "", cfg=cfg)
                    if ok:
                        loc_ok, loc_conf, matched_loc = True, conf, x
                        break
            if not loc_ok:
                continue
            title = str(p.get("name") or "").strip()
            pid = str(p.get("id") or "").strip()
            pos_url = str(p.get("positionUrl") or "").strip()
            if pos_url.startswith("/"):
                pos_url = f"{base_url.rstrip('/')}{pos_url}"
            if not pos_url and pid:
                pos_url = f"{base_url.rstrip('/')}/careers/job/{pid}"
            dept = str(p.get("department") or "")
            jd = f"Official {company_name} Careers listing ({dept})."
            ext_id = str(p.get("atsJobId") or p.get("displayJobId") or pid)
            pos_base = pos_url.split("?", 1)[0]
            skip_detail = (
                (pid and pid in known_id_set)
                or (ext_id and ext_id in known_id_set)
                or (pos_url and (pos_url in known_url_set or pos_base in known_url_set))
            )
            # Politely pull full JD description for matching engineering titles (skipping already-known postings; paced 1.5-3.0s)
            if pid and not skip_detail and _is_eng_title(title, cfg=cfg) and not is_hard_mismatch_jd(title, "", cfg=cfg)[0] and details_fetched < max_details:
                try:
                    if details_fetched > 0:
                        sleep_fn(random.uniform(1.5, 3.0))
                    rd = safe_http_get(
                        c,
                        f"{base_url.rstrip('/')}/api/pcsx/position_details",
                        params={"position_id": pid, "domain": domain},
                        allowed_host=(urlsplit(base_url).hostname or "").lower(),
                        use_retry=False,
                        source_name="eightfold_pcsx",
                    )
                    if rd.status_code in (429, 403):
                        rd.raise_for_status()
                    if rd.status_code == 200:
                        dd = rd.json().get("data") or {}
                        full = strip_html(str(dd.get("jobDescription") or dd.get("description") or ""))
                        if len(full) > 80:
                            jd = full
                    details_fetched += 1
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code in (429, 403):
                        raise
                    logger.warning("Eightfold position_details fetch failed", extra={"source": "eightfold_pcsx", "company": company_name, "pid": pid, "error": str(exc)})
                except httpx.HTTPError as exc:
                    logger.warning("Eightfold position_details fetch failed", extra={"source": "eightfold_pcsx", "company": company_name, "pid": pid, "error": str(exc)})
            wlo = str(p.get("workLocationOption") or "").lower()
            out.append(RawJobPosting(
                source_name="eightfold_pcsx",
                external_id=ext_id,
                company_name=company_name,
                title=title,
                location="Bengaluru, India" if loc_conf == "exact" else matched_loc,
                work_mode=wlo if wlo in {"remote", "hybrid", "onsite"} else infer_work_mode(" ".join(locs), jd),
                apply_url=pos_url,
                source_url=pos_url,
                jd_raw=jd,
                ats_type="workday" if "myworkdayjobs.com" in pos_url.lower() else "custom",
                date_posted=_parse_any_dt(p.get("postedTs") or p.get("creationTs")),
                primary_apply_kind="direct_ats",
                location_confidence=loc_conf,
            ))

    if client_override is not None:
        _run(client_override)
    else:
        with httpx.Client(timeout=16.0, headers=HEADERS) as c:
            _run(c)
    return out, len(positions)


def _fetch_jibe(
    company_name: str,
    base_url: str,
    *,
    limit: int = 50,
    max_pages: int = 10,
    collector: RejectionCollector | None = None,
    cfg: "PersonalConfig | None" = None,
) -> tuple[list[RawJobPosting], int]:
    """Fetch Jibe postings filtered by software + backend keywords (deduped) across all pages with per-page telemetry."""
    out: list[RawJobPosting] = []
    seen_ids: set[str] = set()
    total_seen = 0
    stop_reason = "exhausted"
    with httpx.Client(timeout=15.0, headers=HEADERS) as c:
        for kw in ("software", "backend"):
            kw_stop = "cap_reached"
            for page_num in range(1, max_pages + 1):
                url = f"{base_url.rstrip('/')}/api/jobs?keywords={kw}&location=Bengaluru&limit={limit}&page={page_num}"
                r = http_request_with_retry(c, "GET", url, max_retries=2, source_name="jibe_official")
                r.raise_for_status()
                payload = r.json() or {}
                total_kw = int(payload.get("totalCount") or 0) or None
                rows = payload.get("jobs") or []
                if not rows:
                    kw_stop = "empty_page"
                    break
                total_seen += len(rows)
                new_on_page = 0
                matched_on_page = 0
                for row in rows:
                    j = row.get("data") or {}
                    ext_id = str(j.get("req_id") or j.get("slug") or "")
                    if ext_id and ext_id in seen_ids:
                        continue
                    if ext_id:
                        seen_ids.add(ext_id)
                    new_on_page += 1
                    loc = f"{j.get('city','')} {j.get('state','')} {j.get('country','')}".strip()
                    jd = "\n\n".join(
                        strip_html(str(j.get(k) or ""))
                        for k in ("description", "qualifications", "responsibilities")
                        if j.get(k)
                    )
                    loc_ok, loc_conf = evaluate_location_match(loc, jd, cfg=cfg)
                    if not loc_ok:
                        continue
                    matched_on_page += 1
                    url_job = str((j.get("meta_data") or {}).get("canonical_url") or j.get("apply_url") or "").strip()
                    if not url_job and j.get("slug"):
                        url_job = f"{base_url.rstrip('/')}/jobs/{j['slug']}"
                    out.append(RawJobPosting(
                        source_name="jibe_official",
                        external_id=ext_id,
                        company_name=company_name,
                        title=str(j.get("title") or "").strip(),
                        location="Bengaluru, India" if loc_conf == "exact" else loc,
                        work_mode=infer_work_mode(loc, jd),
                        apply_url=url_job,
                        source_url=url_job,
                        jd_raw=jd,
                        ats_type="workday" if "myworkdayjobs.com" in url_job.lower() else "custom",
                        date_posted=_parse_any_dt(j.get("posted_date") or j.get("create_date")),
                        primary_apply_kind="direct_ats",
                        location_confidence=loc_conf,
                    ))
                if collector:
                    collector.record_page(
                        page_num,
                        offset=(page_num - 1) * limit,
                        returned=len(rows),
                        matched=matched_on_page,
                        total_available=total_kw,
                        label=kw,
                    )
                # Never stop early on new_on_page == 0 (overlapping keyword pages!) or short page when totalCount says more exist
                if (page_num * limit >= total_kw) if total_kw else (len(rows) < limit):
                    kw_stop = "exhausted"
                    break
                time.sleep(0.25)
            if kw_stop == "cap_reached":
                stop_reason = "cap_reached"
    if collector:
        collector.finish_pagination(stop_reason=stop_reason, total_returned=total_seen)
    return out, total_seen


def _fetch_oracle_cloud(
    company_name: str,
    host: str,
    site_number: str,
    keyword: str = "Software",
    *,
    location_filter: str = "India",
    max_details: int = 16,
    known_urls: set[str] | None = None,
    known_ids: set[str] | None = None,
    collector: RejectionCollector | None = None,
    cfg: "PersonalConfig | None" = None,
) -> tuple[list[RawJobPosting], int]:
    """Query Oracle Recruiting Cloud by keyword='Software' + location='India' (never follows 3xx SSO redirects)."""
    out: list[RawJobPosting] = []
    seen_ids: set[str] = set()
    known_url_set = set(known_urls or ())
    known_id_set = set(known_ids or ())
    total_seen = 0
    details_fetched = 0
    search_kw = keyword if keyword.lower() not in {"bengaluru", "bangalore"} else "Software"
    max_pages = 10  # Up to 500 requisitions per Oracle Cloud tenant (stops early via TotalJobsCount!)
    total_count_seen: int | None = None
    stop_reason = "cap_reached"
    with httpx.Client(timeout=18.0, follow_redirects=False, headers=HEADERS) as c:
        for page_idx in range(max_pages):
            offset = page_idx * 50
            if page_idx > 0:
                time.sleep(0.3)
            url = (
                f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
                f"?onlyData=true&expand=requisitionList.secondaryLocations"
                f"&finder=findReqs;siteNumber={site_number},limit=50,offset={offset},"
                f"keyword={search_kw},location={location_filter}"
            )
            r = http_request_with_retry(c, "GET", url, max_retries=2, source_name="oracle_cloud")
            if 300 <= r.status_code < 400:
                raw_loc = r.headers.get("location") or ""
                safe_loc = _sanitize_redirect_location(raw_loc)
                logger.warning(
                    "Oracle Cloud returned redirect (not followed)",
                    extra={"source": "oracle_cloud", "company": company_name, "host": host, "status_code": r.status_code, "location": safe_loc},
                )
                raise OracleRedirectError(r.status_code, raw_loc, host)
            r.raise_for_status()
            items = r.json().get("items") or [{}]
            total_count = int(items[0].get("TotalJobsCount") or 0)
            if total_count:
                total_count_seen = total_count
            reqs = items[0].get("requisitionList") or []
            if not reqs:
                stop_reason = "empty_page"
                break
            total_seen += len(reqs)
            new_on_page = 0
            matched_on_page = 0
            for req in reqs:
                rid = str(req.get("Id") or "").strip()
                if not rid or rid in seen_ids:
                    continue
                seen_ids.add(rid)
                new_on_page += 1
                title = str(req.get("Title") or "").strip()
                loc = str(req.get("PrimaryLocation") or "")
                sec = " ".join(str(s.get("Name") or "") for s in (req.get("secondaryLocations") or []))
                loc_blob = f"{loc} {sec}".strip()
                jd = strip_html(str(req.get("ShortDescriptionStr") or ""))
                loc_ok, loc_conf = evaluate_location_match(loc_blob, jd, cfg=cfg)
                apply_url = f"https://{host}/hcmUI/CandidateExperience/en/sites/{site_number}/job/{rid}"
                skip_detail = (rid in known_id_set) or (apply_url in known_url_set)
                # Oracle Cloud tenants like Nokia put bare "India" in PrimaryLocation and may mention Bengaluru in full description
                deferred_detail_fetched = False
                if not loc_ok and not skip_detail and loc_blob.strip().lower() == "india" and _is_eng_title(title, cfg=cfg) and details_fetched < max_details:
                    if not is_go_role(title, jd, cfg=cfg) and hard_mismatch_code(title, "", cfg=cfg)[0]:
                        if collector:
                            collector.add("hard_mismatch_title", external_id=rid, title_raw=title, location_raw=loc_blob[:200])
                        continue
                    try:
                        rd = http_request_with_retry(
                            c, "GET",
                            f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
                            f"?onlyData=true&finder=ById;Id=%22{rid}%22,siteNumber={site_number}",
                            max_retries=1,
                            source_name="oracle_cloud",
                        )
                        if 300 <= rd.status_code < 400:
                            logger.warning(
                                "Oracle Cloud detail redirect (not followed)",
                                extra={"source": "oracle_cloud", "company": company_name, "host": host, "rid": rid, "status_code": rd.status_code, "location": _sanitize_redirect_location(rd.headers.get("location"))},
                            )
                        elif rd.status_code == 200:
                            d_items = rd.json().get("items") or []
                            if d_items:
                                di = d_items[0]
                                parts = [
                                    strip_html(str(di.get(k) or ""))
                                    for k in ("ExternalDescriptionStr", "ExternalQualificationsStr", "ExternalResponsibilitiesStr")
                                    if di.get(k)
                                ]
                                if parts:
                                    jd = "\n\n".join(parts)
                        details_fetched += 1
                        deferred_detail_fetched = True
                        time.sleep(0.25)
                    except httpx.HTTPError as exc:
                        logger.warning("Oracle Cloud detail fetch failed", extra={"source": "oracle_cloud", "company": company_name, "rid": rid, "error": str(exc)})
                    loc_ok, loc_conf = evaluate_location_match(loc_blob, jd, cfg=cfg)
                if not loc_ok:
                    if collector:
                        collector.add("not_blr", external_id=rid, title_raw=title, location_raw=loc_blob[:200])
                    continue
                if not _is_eng_title(title, cfg=cfg):
                    if collector:
                        collector.add("title_miss", external_id=rid, title_raw=title, location_raw=loc_blob[:200])
                    continue
                if not is_go_role(title, jd, cfg=cfg):
                    bad_t, _msg_t, code_t = hard_mismatch_code(title, "", cfg=cfg)
                    if bad_t:
                        if collector:
                            collector.add(code_t or "hard_mismatch_title", external_id=rid, title_raw=title, location_raw=loc_blob[:200])
                        continue
                if not deferred_detail_fetched and not skip_detail and details_fetched < max_details:
                    try:
                        rd = http_request_with_retry(
                            c, "GET",
                            f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
                            f"?onlyData=true&finder=ById;Id=%22{rid}%22,siteNumber={site_number}",
                            max_retries=1,
                            source_name="oracle_cloud",
                        )
                        if 300 <= rd.status_code < 400:
                            logger.warning(
                                "Oracle Cloud detail redirect (not followed)",
                                extra={"source": "oracle_cloud", "company": company_name, "host": host, "rid": rid, "status_code": rd.status_code, "location": _sanitize_redirect_location(rd.headers.get("location"))},
                            )
                        elif rd.status_code == 200:
                            d_items = rd.json().get("items") or []
                            if d_items:
                                di = d_items[0]
                                parts = [
                                    strip_html(str(di.get(k) or ""))
                                    for k in ("ExternalDescriptionStr", "ExternalQualificationsStr", "ExternalResponsibilitiesStr")
                                    if di.get(k)
                                ]
                                if parts:
                                    jd = "\n\n".join(parts)
                        details_fetched += 1
                        time.sleep(0.25)
                    except httpx.HTTPError as exc:
                        logger.warning("Oracle Cloud detail fetch failed", extra={"source": "oracle_cloud", "company": company_name, "rid": rid, "error": str(exc)})
                matched_on_page += 1
                out.append(RawJobPosting(
                    source_name="oracle_cloud",
                    external_id=rid,
                    company_name=company_name,
                    title=title,
                    location="Bengaluru, India" if loc_conf == "exact" else loc,
                    work_mode=infer_work_mode(loc, jd),
                    apply_url=apply_url,
                    source_url=apply_url,
                    jd_raw=jd,
                    ats_type="custom",
                    date_posted=_parse_any_dt(req.get("PostedDate")),
                    primary_apply_kind="direct_ats",
                    location_confidence=loc_conf,
                ))
            if collector:
                collector.record_page(
                    page_idx + 1,
                    offset=offset,
                    returned=len(reqs),
                    matched=matched_on_page,
                    total_available=total_count_seen,
                )
            # Never stop early on new_on_page == 0 or short page when TotalJobsCount says more requisitions exist
            if (offset + len(reqs) >= total_count) if total_count else (len(reqs) < 50):
                stop_reason = "exhausted"
                break
    if collector:
        collector.finish_pagination(
            stop_reason=stop_reason,
            total_available=total_count_seen,
            total_returned=total_seen,
        )
    return out, total_seen


def _fetch_rippling(
    company_name: str = "Rippling",
    slug: str = "rippling",
    *,
    max_details: int = 20,
    cfg: "PersonalConfig | None" = None,
) -> tuple[list[RawJobPosting], int]:
    """Fetch official Rippling ATS public JSON API (zero scraping, zero auth) with full JDs."""
    out: list[RawJobPosting] = []
    details_fetched = 0
    with httpx.Client(timeout=16.0, headers=HEADERS) as c:
        r = c.get(f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs")
        r.raise_for_status()
        rows = r.json() if isinstance(r.json(), list) else []
        for j in rows:
            loc_obj = j.get("workLocation") or {}
            loc_label = str((loc_obj.get("label") if isinstance(loc_obj, dict) else loc_obj) or "")
            loc_ok, loc_conf = evaluate_location_match(loc_label, "", cfg=cfg)
            if not loc_ok:
                continue
            title = str(j.get("name") or "").strip()
            if not _is_eng_title(title, cfg=cfg) or is_hard_mismatch_jd(title, "", cfg=cfg)[0]:
                continue
            uid = str(j.get("uuid") or "").strip()
            apply_url = str(j.get("url") or f"https://ats.rippling.com/{slug}/jobs/{uid}").strip()
            jd = f"Official {company_name} careers listing."
            date_posted = None
            salary_text = ""
            if uid and details_fetched < max_details:
                try:
                    rd = c.get(f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs/{uid}")
                    if rd.status_code == 200:
                        dd = rd.json()
                        desc = dd.get("description") or {}
                        parts = [
                            strip_html(str(desc.get(k) or ""))
                            for k in ("role", "company")
                            if isinstance(desc, dict) and desc.get(k)
                        ]
                        if not parts and isinstance(desc, str):
                            parts = [strip_html(desc)]
                        if parts:
                            jd = "\n\n".join(parts)
                        date_posted = _parse_any_dt(dd.get("createdOn"))
                    details_fetched += 1
                    time.sleep(0.2)
                except httpx.HTTPError as exc:
                    logger.warning("Rippling detail fetch failed", extra={"source": "rippling_ats", "company": company_name, "uid": uid, "error": str(exc)})
            out.append(RawJobPosting(
                source_name="rippling_ats",
                external_id=uid,
                company_name=company_name,
                title=title,
                location="Bengaluru, India" if loc_conf == "exact" else loc_label,
                work_mode=infer_work_mode(loc_label, jd),
                apply_url=apply_url,
                source_url=apply_url,
                salary_text=salary_text,
                jd_raw=jd,
                ats_type="custom",
                date_posted=date_posted,
                primary_apply_kind="direct_ats",
                location_confidence=loc_conf,
            ))
    return out, len(rows)


def _fetch_sitemap_jsonld(
    company_name: str,
    sitemap_url: str,
    *,
    max_pages: int = 16,
    session: Session | None = None,
    sitemap_etag: str = "",
    sitemap_last_modified: str = "",
    known_urls: set[str] | None = None,
    cache_out: dict[str, str] | None = None,
    status_out: dict[str, str] | None = None,
    cfg: "PersonalConfig | None" = None,
) -> tuple[list[RawJobPosting], int]:
    """Fetch Bengaluru engineering pages from an XML sitemap/sitemapindex via ETag + schema.org JobPosting JSON-LD."""
    out: list[RawJobPosting] = []
    cache_key = "enterprise_sitemap_cache"
    cache: dict[str, Any] = get_setting(session, cache_key, {}) if session is not None else {}
    if not isinstance(cache, dict):
        cache = {}
    sm_host = (urlsplit(sitemap_url).hostname or "").lower()
    if known_urls is not None:
        existing_urls = set(known_urls)
    elif session is not None:
        existing_urls = {u for u in session.exec(select(Job.canonical_url)).all() if u}
    else:
        existing_urls = set()
    with httpx.Client(timeout=16.0, follow_redirects=False, headers=HEADERS) as c:
        meta = cache.get(sitemap_url) if isinstance(cache.get(sitemap_url), dict) else {}
        eff_etag = sitemap_etag or str(meta.get("etag") or "")
        eff_last_mod = sitemap_last_modified or str(meta.get("last_modified") or "")
        req_headers = dict(HEADERS)
        if eff_etag:
            req_headers["If-None-Match"] = eff_etag
        if eff_last_mod:
            req_headers["If-Modified-Since"] = eff_last_mod
        r = safe_http_get(
            c, sitemap_url, headers=req_headers, allowed_host=sm_host, use_retry=True, source_name="sitemap_jsonld"
        )
        if r.status_code == 304:
            if status_out is not None:
                status_out["status"] = "not_modified"
            return [], 0
        r.raise_for_status()
        new_etag = r.headers.get("etag") or ""
        new_last_mod = r.headers.get("last-modified") or ""
        if new_etag or new_last_mod:
            if cache_out is not None:
                cache_out["url"] = sitemap_url
                cache_out["etag"] = new_etag
                cache_out["last_modified"] = new_last_mod
            if session is not None:
                cache[sitemap_url] = {
                    "etag": new_etag,
                    "last_modified": new_last_mod,
                }
                set_setting(session, cache_key, cache)
        page_urls, child_sitemaps = _extract_sitemap_urls(r.text)
        # Recurse into up to 3 career/job child sitemaps if root is a <sitemapindex>
        for child in [u for u in child_sitemaps if any(k in u.lower() for k in ("job", "career", "position", "en"))][:3]:
            try:
                cr = safe_http_get(
                    c, child, allowed_host=sm_host, use_retry=True, source_name="sitemap_jsonld"
                )
                if cr.status_code == 200:
                    cpages, _ = _extract_sitemap_urls(cr.text)
                    page_urls.extend(cpages)
            except (httpx.HTTPError, ValueError):
                continue
        blr_eng = [
            u.strip()
            for u in list(dict.fromkeys(page_urls))
            if _SITEMAP_JOB_PATH_RE.search(u.lower())
            and (
                "bengaluru" in u.lower()
                or "bangalore" in u.lower()
                or "-blr" in u.lower()
                or bool(_INDIA_WORD_RE.search(u.lower()))
            )
            and any(
                k in u.lower()
                for k in (
                    "software", "engineer", "developer", "backend", "python", "node", "sde",
                    "platform", "full-stack", "fullstack", "data", "ai", "cloud", "analytics", "devops", "sre",
                )
            )
            and not any(bad in u.lower() for bad in ("principal", "staff-", "director", "intern", "lead-ai-ml", "machine-learning", "data-scientist", "-qa-", "sdet", "-net-"))
        ]
        # Skip already-ingested URLs so Sitemap + JSON-LD stays polite and avoids N+1 re-fetches!
        fresh_urls = [u for u in blr_eng if u.split("?", 1)[0] not in existing_urls and u not in existing_urls]
        for url in fresh_urls[:max_pages]:
            try:
                rp = safe_http_get(
                    c, url, allowed_host=sm_host, use_retry=True, source_name="sitemap_jsonld"
                )
                if rp.status_code != 200:
                    continue
                parsed = parse_jobposting_jsonld(rp.text, str(rp.url), company_name)
                for p in parsed:
                    p.source_name = "sitemap_jsonld"
                    p.company_name = company_name
                    loc = (p.location or "").strip()
                    if not loc:
                        ul = url.lower()
                        if "bengaluru" in ul or "bangalore" in ul or "-blr" in ul:
                            loc = "Bengaluru, India"
                        elif _INDIA_WORD_RE.search(ul):
                            loc = "India"
                        p.location = loc
                    loc_ok, _conf = evaluate_location_match(p.location, p.jd_raw, cfg=cfg)
                    if not loc_ok:
                        continue
                    p.primary_apply_kind = "direct_ats"
                    out.append(p)
                time.sleep(0.2)
            except (httpx.HTTPError, ValueError):
                continue
    return out, len(blr_eng)


def _portal_entry(
    key: str,
    company_name: str,
    host: str,
    label: str,
    cfg_fn,
    *,
    cfg: "PersonalConfig | None" = None,
    sync_cadence: str = "daily",
    url: str = "",
    domain: str = "",
    slug: str = "",
    max_pages: int = 0,
    query: str | None = None,
    enabled: bool = True,
    disabled_reason: str = "",
    jitter_min_ms: int = 0,
    jitter_max_ms: int = 0,
) -> dict[str, Any]:
    """Keep portal['fetcher'] as a 1-arg (col=None) callable while letting sync_enterprise_portal inject cfg."""
    default_fetcher = lambda col=None: cfg_fn(col, cfg)  # noqa: E731
    entry: dict[str, Any] = {
        "key": key,
        "company_name": company_name,
        "host": host,
        "label": label,
        "sync_cadence": sync_cadence,
        "url": url,
        "domain": domain,
        "slug": slug,
        "max_pages": max_pages,
        "enabled": enabled,
        "fetcher": default_fetcher,
        "_default_fetcher": default_fetcher,
        "_cfg_fetcher": cfg_fn,
    }
    if query is not None:
        entry["query"] = query
    if disabled_reason:
        entry["disabled_reason"] = disabled_reason
    if jitter_min_ms > 0:
        entry["jitter_min_ms"] = jitter_min_ms
    if jitter_max_ms > 0:
        entry["jitter_max_ms"] = jitter_max_ms
    return entry


def get_enterprise_portals(*, cfg: "PersonalConfig | None" = None) -> list[dict[str, Any]]:
    """56 direct official Tier-1 GCC, Healthcare/Pharma GCC, Eightfold, Oracle Cloud & Rippling career APIs (zero SerpApi credits, zero scraping)."""
    return [
        # Amazon, Atlassian & Rippling (direct official APIs!)
        _portal_entry("amazon_jobs", "Amazon", "www.amazon.jobs", "Amazon · amazon.jobs", lambda col=None, c=None: _fetch_amazon(collector=col, cfg=c), cfg=cfg, url="https://www.amazon.jobs", max_pages=25),
        _portal_entry("atlassian_careers", "Atlassian", "www.atlassian.com", "Atlassian · official JSON (disabled)", lambda col=None, c=None: _fetch_atlassian(collector=col, cfg=c), cfg=cfg, url="https://www.atlassian.com/endpoint/careers/listings", enabled=False, disabled_reason="14 runs / 0 fetched"),
        _portal_entry("rippling_ats", "Rippling", "api.rippling.com", "Rippling · official ATS JSON", lambda col=None, c=None: _fetch_rippling("Rippling", "rippling", cfg=c), cfg=cfg, slug="rippling"),
        _portal_entry("rippling_ats", "RSA Security", "api.rippling.com", "RSA Security · official Rippling ATS", lambda col=None, c=None: _fetch_rippling("RSA Security", "rsa-security", cfg=c), cfg=cfg, slug="rsa-security"),
        _portal_entry("rippling_ats", "Esper", "api.rippling.com", "Esper · official Rippling ATS", lambda col=None, c=None: _fetch_rippling("Esper", "esper", cfg=c), cfg=cfg, slug="esper"),
        # Eightfold PCSX (official JSON + full JD details!)
        _portal_entry("eightfold_pcsx", "Microsoft", "apply.careers.microsoft.com", "Microsoft · PCSX official (weekly paced)", lambda col=None, c=None: _fetch_eightfold_pcsx("Microsoft", "https://apply.careers.microsoft.com", "microsoft.com", num=100, max_pages=5, max_details=6, collector=col, cfg=c), cfg=cfg, sync_cadence="weekly", url="https://apply.careers.microsoft.com", domain="microsoft.com", max_pages=5, jitter_min_ms=4000, jitter_max_ms=6500),
        _portal_entry("eightfold_pcsx", "PayPal", "paypal.eightfold.ai", "PayPal · PCSX official", lambda col=None, c=None: _fetch_eightfold_pcsx("PayPal", "https://paypal.eightfold.ai", "paypal.com", num=100, max_pages=10, max_details=16, collector=col, cfg=c), cfg=cfg, url="https://paypal.eightfold.ai", domain="paypal.com", max_pages=10),
        _portal_entry("eightfold_pcsx", "Morgan Stanley", "morganstanley.eightfold.ai", "Morgan Stanley · PCSX official", lambda col=None, c=None: _fetch_eightfold_pcsx("Morgan Stanley", "https://morganstanley.eightfold.ai", "morganstanley.com", num=100, max_pages=10, max_details=16, collector=col, cfg=c), cfg=cfg, url="https://morganstanley.eightfold.ai", domain="morganstanley.com", max_pages=10),
        _portal_entry("eightfold_pcsx", "NVIDIA", "nvidia.eightfold.ai", "NVIDIA · PCSX official", lambda col=None, c=None: _fetch_eightfold_pcsx("NVIDIA", "https://nvidia.eightfold.ai", "nvidia.com", num=150, max_pages=15, max_details=14, collector=col, cfg=c), cfg=cfg, url="https://nvidia.eightfold.ai", domain="nvidia.com", max_pages=15),
        _portal_entry("eightfold_pcsx", "Qualcomm", "careers.qualcomm.com", "Qualcomm · PCSX official (weekly)", lambda col=None, c=None: _fetch_eightfold_pcsx("Qualcomm", "https://careers.qualcomm.com", "qualcomm.com", num=100, max_pages=10, max_details=14, collector=col, cfg=c), cfg=cfg, sync_cadence="weekly", url="https://careers.qualcomm.com", domain="qualcomm.com", max_pages=10),
        _portal_entry("eightfold_pcsx", "Eightfold.ai", "app.eightfold.ai", "Eightfold.ai · PCSX official", lambda col=None, c=None: _fetch_eightfold_pcsx("Eightfold.ai", "https://app.eightfold.ai", "eightfold.ai", num=100, max_pages=10, max_details=14, collector=col, cfg=c), cfg=cfg, url="https://app.eightfold.ai", domain="eightfold.ai", max_pages=10),
        _portal_entry("eightfold_pcsx", "Dolby Laboratories", "dolby.eightfold.ai", "Dolby · PCSX official", lambda col=None, c=None: _fetch_eightfold_pcsx("Dolby Laboratories", "https://dolby.eightfold.ai", "dolby.com", num=100, max_pages=10, max_details=14, collector=col, cfg=c), cfg=cfg, url="https://dolby.eightfold.ai", domain="dolby.com", max_pages=10),
        _portal_entry("eightfold_pcsx", "Kraft Heinz", "jobs.kraftheinz.com", "Kraft Heinz · PCSX official", lambda col=None, c=None: _fetch_eightfold_pcsx("Kraft Heinz", "https://jobs.kraftheinz.com", "kraftheinz.com", num=100, max_pages=10, max_details=14, collector=col, cfg=c), cfg=cfg, url="https://jobs.kraftheinz.com", domain="kraftheinz.com", max_pages=10),
        _portal_entry("eightfold_pcsx", "Vodafone Intelligent Solutions (VOIS)", "vodafone.eightfold.ai", "Vodafone VOIS · PCSX official (weekly)", lambda col=None, c=None: _fetch_eightfold_pcsx("Vodafone Intelligent Solutions (VOIS)", "https://vodafone.eightfold.ai", "vodafone.com", num=100, max_pages=10, max_details=10, collector=col, cfg=c), cfg=cfg, sync_cadence="weekly", url="https://vodafone.eightfold.ai", domain="vodafone.com", max_pages=10),
        _portal_entry("eightfold_pcsx", "Dexcom", "dexcom.eightfold.ai", "Dexcom · PCSX official", lambda col=None, c=None: _fetch_eightfold_pcsx("Dexcom", "https://dexcom.eightfold.ai", "dexcom.com", num=100, max_pages=10, max_details=14, collector=col, cfg=c), cfg=cfg, url="https://dexcom.eightfold.ai", domain="dexcom.com", max_pages=10),
        _portal_entry("eightfold_pcsx", "AstraZeneca", "astrazeneca.eightfold.ai", "AstraZeneca · PCSX official (weekly)", lambda col=None, c=None: _fetch_eightfold_pcsx("AstraZeneca", "https://astrazeneca.eightfold.ai", "astrazeneca.com", query="", num=100, max_pages=10, max_details=12, collector=col, cfg=c), cfg=cfg, sync_cadence="weekly", url="https://astrazeneca.eightfold.ai", domain="astrazeneca.com", max_pages=10, query=""),
        _portal_entry("eightfold_pcsx", "Eaton", "eaton.eightfold.ai", "Eaton · PCSX official (weekly)", lambda col=None, c=None: _fetch_eightfold_pcsx("Eaton", "https://eaton.eightfold.ai", "eaton.com", num=100, max_pages=10, max_details=10, collector=col, cfg=c), cfg=cfg, sync_cadence="weekly", url="https://eaton.eightfold.ai", domain="eaton.com", max_pages=10),
        _portal_entry("eightfold_pcsx", "Qualitrol", "app.eightfold.ai", "Qualitrol (Ralliant) · PCSX official", lambda col=None, c=None: _fetch_eightfold_pcsx("Qualitrol", "https://app.eightfold.ai", "ralliant.com", num=100, max_pages=10, max_details=12, collector=col, cfg=c), cfg=cfg, url="https://app.eightfold.ai", domain="ralliant.com", max_pages=10),
        # Phenom (serves direct *.myworkdayjobs.com apply links — zero Workday 429s!)
        _portal_entry("phenom_official", "Cisco", "careers.cisco.com", "Cisco · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("Cisco", "https://careers.cisco.com", cities=["Bangalore", "Bengaluru"], max_jobs=100, collector=col, cfg=c), cfg=cfg, url="https://careers.cisco.com"),
        _portal_entry("phenom_official", "Adobe", "careers.adobe.com", "Adobe · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("Adobe", "https://careers.adobe.com", cities=["Bangalore", "Bengaluru"], max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://careers.adobe.com"),
        _portal_entry("phenom_official", "GE HealthCare", "careers.gehealthcare.com", "GE HealthCare · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("GE HealthCare", "https://careers.gehealthcare.com", cities=["Bangalore", "Bengaluru"], max_jobs=100, collector=col, cfg=c), cfg=cfg, url="https://careers.gehealthcare.com"),
        _portal_entry("phenom_official", "Mastercard", "careers.mastercard.com", "Mastercard · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("Mastercard", "https://careers.mastercard.com", country_india=True, max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://careers.mastercard.com", domain="country:India"),
        _portal_entry("phenom_official", "HPE", "careers.hpe.com", "HPE · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("HPE", "https://careers.hpe.com", country_india=True, max_jobs=100, collector=col, cfg=c), cfg=cfg, url="https://careers.hpe.com", domain="country:India"),
        _portal_entry("phenom_official", "Philips", "www.careers.philips.com", "Philips · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("Philips", "https://www.careers.philips.com", country_india=True, max_jobs=50, collector=col, cfg=c), cfg=cfg, url="https://www.careers.philips.com", domain="country:India"),
        # Healthcare / Pharma / Life-Sciences GCCs via Phenom → Workday (zero 429s!)
        _portal_entry("phenom_official", "Evernorth", "jobs.thecignagroup.com", "Evernorth (Cigna) · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("Evernorth", "https://jobs.thecignagroup.com", cities=["Bangalore", "Bengaluru"], max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://jobs.thecignagroup.com"),
        _portal_entry("phenom_official", "Merck KGaA", "careers.merckgroup.com", "Merck KGaA · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("Merck KGaA", "https://careers.merckgroup.com", cities=["Bangalore", "Bengaluru"], max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://careers.merckgroup.com"),
        _portal_entry("phenom_official", "Danaher", "jobs.danaher.com", "Danaher · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("Danaher", "https://jobs.danaher.com", cities=["Bangalore", "Bengaluru"], max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://jobs.danaher.com"),
        _portal_entry("phenom_official", "GSK", "jobs.gsk.com", "GSK · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("GSK", "https://jobs.gsk.com", cities=["Bangalore", "Bengaluru"], max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://jobs.gsk.com"),
        _portal_entry("phenom_official", "Thermo Fisher", "jobs.thermofisher.com", "Thermo Fisher · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("Thermo Fisher", "https://jobs.thermofisher.com", cities=["Bangalore", "Bengaluru"], max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://jobs.thermofisher.com"),
        _portal_entry("phenom_official", "Eli Lilly", "careers.lilly.com", "Eli Lilly · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("Eli Lilly", "https://careers.lilly.com", cities=["Bangalore", "Bengaluru"], max_jobs=40, collector=col, cfg=c), cfg=cfg, url="https://careers.lilly.com"),
        _portal_entry("phenom_official", "Roche", "careers.roche.com", "Roche · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("Roche", "https://careers.roche.com", cities=["Bangalore", "Bengaluru"], max_jobs=40, collector=col, cfg=c), cfg=cfg, url="https://careers.roche.com"),
        _portal_entry("phenom_official", "athenahealth", "careers.athenahealth.com", "athenahealth · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("athenahealth", "https://careers.athenahealth.com", country_india=True, max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://careers.athenahealth.com", domain="country:India"),
        # Sprint 2 newly verified Fortune-500 GCCs via Phenom → Workday (zero 429s!)
        _portal_entry("phenom_official", "State Street", "careers.statestreet.com", "State Street · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("State Street", "https://careers.statestreet.com", cities=["Bangalore", "Bengaluru"], max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://careers.statestreet.com"),
        _portal_entry("phenom_official", "Baker Hughes", "careers.bakerhughes.com", "Baker Hughes · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("Baker Hughes", "https://careers.bakerhughes.com", cities=["Bangalore", "Bengaluru"], max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://careers.bakerhughes.com"),
        _portal_entry("phenom_official", "GE Aerospace", "careers.geaerospace.com", "GE Aerospace · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("GE Aerospace", "https://careers.geaerospace.com", cities=["Bangalore", "Bengaluru"], max_jobs=40, collector=col, cfg=c), cfg=cfg, url="https://careers.geaerospace.com"),
        _portal_entry("phenom_official", "ABB", "careers.abb", "ABB · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("ABB", "https://careers.abb", cities=["Bangalore", "Bengaluru"], max_jobs=40, collector=col, cfg=c), cfg=cfg, url="https://careers.abb"),
        # LinkedIn Pages 5-26 live-verified Phenom & Sitemap JSON-LD portals (zero Workday 429s!)
        _portal_entry("phenom_official", "eBay", "jobs.ebayinc.com", "eBay · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("eBay", "https://jobs.ebayinc.com", cities=["Bangalore", "Bengaluru"], max_jobs=100, collector=col, cfg=c), cfg=cfg, url="https://jobs.ebayinc.com"),
        _portal_entry("phenom_official", "WEX", "careers.wexinc.com", "WEX · Phenom → Workday", lambda col=None, c=None: _fetch_phenom("WEX", "https://careers.wexinc.com", cities=["Bangalore", "Bengaluru"], max_jobs=40, collector=col, cfg=c), cfg=cfg, url="https://careers.wexinc.com"),
        _portal_entry("phenom_official", "IDFC FIRST Bank", "careers.idfcfirst.bank.in", "IDFC FIRST Bank · Phenom", lambda col=None, c=None: _fetch_phenom("IDFC FIRST Bank", "https://careers.idfcfirst.bank.in", cities=["Bangalore", "Bengaluru"], max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://careers.idfcfirst.bank.in"),
        _portal_entry("phenom_official", "Ecolab", "jobs.ecolab.com", "Ecolab · Phenom", lambda col=None, c=None: _fetch_phenom("Ecolab", "https://jobs.ecolab.com", cities=["Bangalore", "Bengaluru"], max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://jobs.ecolab.com"),
        _portal_entry("phenom_official", "Siemens Healthineers", "careers.siemens-healthineers.com", "Siemens Healthineers · Phenom", lambda col=None, c=None: _fetch_phenom("Siemens Healthineers", "https://careers.siemens-healthineers.com", cities=["Bangalore", "Bengaluru"], max_jobs=60, collector=col, cfg=c), cfg=cfg, url="https://careers.siemens-healthineers.com"),
        {"key": "sitemap_jsonld", "company_name": "Optum", "host": "careers.unitedhealthgroup.com", "sitemap_url": "https://careers.unitedhealthgroup.com/sitemap.xml", "max_pages": 16, "label": "Optum (UHG) · Sitemap JSON-LD", "fetcher": lambda col=None, s=None, **kw: _fetch_sitemap_jsonld("Optum", "https://careers.unitedhealthgroup.com/sitemap.xml", max_pages=16, session=s, **{"cfg": cfg, **kw})},
        {"key": "sitemap_jsonld", "company_name": "Intuit", "host": "jobs.intuit.com", "sitemap_url": "https://jobs.intuit.com/sitemap.xml", "max_pages": 16, "label": "Intuit · Sitemap JSON-LD", "fetcher": lambda col=None, s=None, **kw: _fetch_sitemap_jsonld("Intuit", "https://jobs.intuit.com/sitemap.xml", max_pages=16, session=s, **{"cfg": cfg, **kw})},
        {"key": "sitemap_jsonld", "company_name": "Takeda", "host": "jobs.takeda.com", "sitemap_url": "https://jobs.takeda.com/sitemap.xml", "max_pages": 16, "label": "Takeda · Sitemap JSON-LD (weekly)", "sync_cadence": "weekly", "fetcher": lambda col=None, s=None, **kw: _fetch_sitemap_jsonld("Takeda", "https://jobs.takeda.com/sitemap.xml", max_pages=16, session=s, **{"cfg": cfg, **kw})},
        {"key": "sitemap_jsonld", "company_name": "Palo Alto Networks", "host": "jobs.paloaltonetworks.com", "sitemap_url": "https://jobs.paloaltonetworks.com/sitemap.xml", "max_pages": 16, "label": "Palo Alto Networks · Sitemap JSON-LD", "fetcher": lambda col=None, s=None, **kw: _fetch_sitemap_jsonld("Palo Alto Networks", "https://jobs.paloaltonetworks.com/sitemap.xml", max_pages=16, session=s, **{"cfg": cfg, **kw})},
        {"key": "sitemap_jsonld", "company_name": "Cargill", "host": "careers.cargill.com", "sitemap_url": "https://careers.cargill.com/sitemap.xml", "max_pages": 16, "label": "Cargill · Sitemap JSON-LD", "fetcher": lambda col=None, s=None, **kw: _fetch_sitemap_jsonld("Cargill", "https://careers.cargill.com/sitemap.xml", max_pages=16, session=s, **{"cfg": cfg, **kw})},
        {"key": "sitemap_jsonld", "company_name": "NetApp", "host": "careers.netapp.com", "sitemap_url": "https://careers.netapp.com/sitemap.xml", "max_pages": 16, "label": "NetApp · Sitemap JSON-LD", "fetcher": lambda col=None, s=None, **kw: _fetch_sitemap_jsonld("NetApp", "https://careers.netapp.com/sitemap.xml", max_pages=16, session=s, **{"cfg": cfg, **kw})},
        {"key": "sitemap_jsonld", "company_name": "Moody's", "host": "careers.moodys.com", "sitemap_url": "https://careers.moodys.com/en/sitemap.xml", "max_pages": 16, "label": "Moody's · Sitemap JSON-LD", "fetcher": lambda col=None, s=None, **kw: _fetch_sitemap_jsonld("Moody's", "https://careers.moodys.com/en/sitemap.xml", max_pages=16, session=s, **{"cfg": cfg, **kw})},
        # Jibe (Booking.com retired: DNS/404; Schneider Electric retired 2026-12-24: careers.se.com timed out 6/6 runs ~49s
        # across /api/jobs, /global/en, and /sitemap.xml on both HTTP/1.1 & HTTP/2 — ATS is Workday, covered via catalog/alerts)
        # Oracle Recruiting Cloud (keyword=Software + location=India, full JD details!)
        _portal_entry("oracle_cloud", "JPMorgan Chase", "jpmc.fa.oraclecloud.com", "JPMorgan Chase · Oracle Cloud", lambda col=None, c=None: _fetch_oracle_cloud("JPMorgan Chase", "jpmc.fa.oraclecloud.com", "CX_1001", "Software", collector=col, cfg=c), cfg=cfg, slug="CX_1001"),
        _portal_entry("oracle_cloud", "Oracle", "eeho.fa.us2.oraclecloud.com", "Oracle · Oracle Cloud", lambda col=None, c=None: _fetch_oracle_cloud("Oracle", "eeho.fa.us2.oraclecloud.com", "CX_45001", "Software", collector=col, cfg=c), cfg=cfg, slug="CX_45001"),
        _portal_entry("oracle_cloud", "Honeywell", "ibqbjb.fa.ocs.oraclecloud.com", "Honeywell · Oracle Cloud", lambda col=None, c=None: _fetch_oracle_cloud("Honeywell", "ibqbjb.fa.ocs.oraclecloud.com", "CX_1", "Software", collector=col, cfg=c), cfg=cfg, slug="CX_1"),
        _portal_entry("oracle_cloud", "Nokia", "fa-evmr-saasfaprod1.fa.ocs.oraclecloud.com", "Nokia · Oracle Cloud", lambda col=None, c=None: _fetch_oracle_cloud("Nokia", "fa-evmr-saasfaprod1.fa.ocs.oraclecloud.com", "CX_1", "Software", collector=col, cfg=c), cfg=cfg, slug="CX_1"),
        _portal_entry("oracle_cloud", "American Express", "egug.fa.us2.oraclecloud.com", "American Express · Oracle Cloud", lambda col=None, c=None: _fetch_oracle_cloud("American Express", "egug.fa.us2.oraclecloud.com", "CX_1", "Software", collector=col, cfg=c), cfg=cfg, slug="CX_1"),
        _portal_entry("oracle_cloud", "Pearson", "hccz.fa.em3.oraclecloud.com", "Pearson · Oracle Cloud", lambda col=None, c=None: _fetch_oracle_cloud("Pearson", "hccz.fa.em3.oraclecloud.com", "CX_1", "Software", collector=col, cfg=c), cfg=cfg, slug="CX_1"),
        _portal_entry("oracle_cloud", "Tejas Networks", "iablcp.fa.ocs.oraclecloud.com", "Tejas Networks · Oracle Cloud", lambda col=None, c=None: _fetch_oracle_cloud("Tejas Networks", "iablcp.fa.ocs.oraclecloud.com", "TejasNetworks", "Software", collector=col, cfg=c), cfg=cfg, slug="TejasNetworks"),
        _portal_entry("oracle_cloud", "Resideo", "ehtl.fa.us6.oraclecloud.com", "Resideo · Oracle Cloud", lambda col=None, c=None: _fetch_oracle_cloud("Resideo", "ehtl.fa.us6.oraclecloud.com", "CX", "Software", collector=col, cfg=c), cfg=cfg, slug="CX"),
    ]


def sync_enterprise_portal(session: Session, portal: dict[str, Any], profile: Profile | None) -> dict[str, Any]:
    if portal.get("enabled", True) is False:
        reason = str(portal.get("disabled_reason") or "disabled")
        return {
            "portal": portal["key"],
            "company_name": portal["company_name"],
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "skipped": True,
            "disabled_reason": reason,
            "error": None,
        }
    if portal.get("key") == "eightfold_pcsx":
        j_min = float(portal.get("jitter_min_ms") or 2500) / 1000.0
        j_max = float(portal.get("jitter_max_ms") or 4500) / 1000.0
        time.sleep(random.uniform(j_min, max(j_min, j_max)))  # polite jittered pacing across shared Eightfold PCSX infra
    pcfg = get_personal_config(session)
    base_fetcher = portal["fetcher"]
    cfg_fetcher = portal.get("_cfg_fetcher")
    if portal.get("key") == "sitemap_jsonld":
        wrapped = lambda col=None: base_fetcher(col, session)  # noqa: E731
    elif base_fetcher is portal.get("_default_fetcher") and callable(cfg_fetcher):
        wrapped = lambda col=None: cfg_fetcher(col, pcfg)  # noqa: E731
    else:
        wrapped = base_fetcher
    return _run_portal_wrapper(
        session,
        portal_key=portal["key"],
        company_name=portal["company_name"],
        host=portal["host"],
        fetcher=wrapped,
        profile=profile,
        cfg=pcfg,
    )


def fetch_enterprise_portal_batch(
    portal: dict[str, Any],
    *,
    cooldown_map: dict[str, str],
    cfg: "PersonalConfig | None" = None,
    sitemap_cache: dict[str, dict[str, str]] | None = None,
    known_urls: set[str] | None = None,
    known_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Pure-network fetch for ONE enterprise portal (ZERO DB session access — safe in worker threads!)."""
    t0 = time.monotonic()
    portal_key = portal["key"]
    company_name = portal["company_name"]
    host = portal["host"]
    cache_out: dict[str, str] = {}
    status_out: dict[str, str] = {}
    batch: dict[str, Any] = {
        "portal": portal_key,
        "company_name": company_name,
        "host": host,
        "label": portal.get("label") or company_name,
        "status": "ok",
        "postings": [],
        "raw_fetched": 0,
        "new_sitemap_meta": None,
        "collector": RejectionCollector(portal_key, company_name),
        "duration_ms": 0,
        "error": None,
        "error_type": "",
        "cooldown_code": None,
        "cooldown_hours": 6,
    }
    if portal.get("enabled", True) is False:
        batch["status"] = "not_modified"
        batch["error"] = f"disabled: {portal.get('disabled_reason') or 'portal disabled'}"
        return batch
    cd_msg = cooldown_map.get(host.lower())
    if cd_msg:
        batch["status"] = "cooldown"
        batch["error"] = cd_msg
        return batch

    if portal_key == "eightfold_pcsx":
        j_min = float(portal.get("jitter_min_ms") or 2500) / 1000.0
        j_max = float(portal.get("jitter_max_ms") or 4500) / 1000.0
        time.sleep(random.uniform(j_min, max(j_min, j_max)))  # preserve strict Eightfold PCSX per-host jitter

    base_fetcher = portal["fetcher"]
    cfg_fetcher = portal.get("_cfg_fetcher")
    if portal_key == "sitemap_jsonld":
        sm_url = str(portal.get("sitemap_url") or "")
        sm_meta = (sitemap_cache or {}).get(sm_url, {}) if isinstance(sitemap_cache, dict) else {}
        wrapped = lambda col=None: base_fetcher(  # noqa: E731
            col,
            None,
            sitemap_etag=str(sm_meta.get("etag") or ""),
            sitemap_last_modified=str(sm_meta.get("last_modified") or ""),
            known_urls=known_urls,
            cache_out=cache_out,
            status_out=status_out,
        )
    elif base_fetcher is portal.get("_default_fetcher") and portal_key in ("eightfold_pcsx", "phenom_official", "oracle_cloud"):
        if portal_key == "eightfold_pcsx":
            max_det = 6 if company_name == "Microsoft" else (16 if company_name in ("PayPal", "Morgan Stanley") else 14)
            wrapped = lambda col=None: _fetch_eightfold_pcsx(  # noqa: E731
                company_name,
                str(portal.get("url") or f"https://{host}"),
                str(portal.get("domain") or ""),
                query=portal.get("query"),
                num=max(100, int(portal.get("max_pages") or 10) * 10),
                max_pages=int(portal.get("max_pages") or 10),
                max_details=max_det,
                known_urls=known_urls,
                known_ids=known_ids,
                collector=col,
                cfg=cfg,
            )
        elif portal_key == "phenom_official":
            is_india = str(portal.get("domain") or "").lower() == "country:india"
            wrapped = lambda col=None: _fetch_phenom(  # noqa: E731
                company_name,
                str(portal.get("url") or f"https://{host}"),
                cities=None if is_india else ["Bangalore", "Bengaluru"],
                country_india=is_india,
                known_urls=known_urls,
                known_ids=known_ids,
                collector=col,
                cfg=cfg,
            )
        else:
            wrapped = lambda col=None: _fetch_oracle_cloud(  # noqa: E731
                company_name,
                host,
                str(portal.get("slug") or ""),
                "Software",
                known_urls=known_urls,
                known_ids=known_ids,
                collector=col,
                cfg=cfg,
            )
    elif base_fetcher is portal.get("_default_fetcher") and callable(cfg_fetcher):
        wrapped = lambda col=None: cfg_fetcher(col, cfg)  # noqa: E731
    else:
        wrapped = base_fetcher

    collector: RejectionCollector = batch["collector"]
    try:
        try:
            postings, raw_fetched = wrapped(collector)
        except TypeError:
            postings, raw_fetched = wrapped()
        batch["postings"] = postings
        batch["raw_fetched"] = raw_fetched
        if status_out.get("status") == "not_modified":
            batch["status"] = "not_modified"
        if cache_out.get("url"):
            batch["new_sitemap_meta"] = cache_out
    except OracleRedirectError as exc:
        batch["status"] = "error"
        batch["error_type"] = "redirect_302"
        batch["error"] = f"{company_name} portal returned HTTP {exc.status_code} (redirect_302 -> {exc.location})."
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if 300 <= code < 400:
            safe_loc = _sanitize_redirect_location(exc.response.headers.get("location"))
            logger.warning(
                "Enterprise portal redirect",
                extra={"source": portal_key, "company": company_name, "host": host, "status_code": code, "location": safe_loc},
            )
            batch["status"] = "error"
            batch["error_type"] = "redirect_302"
            batch["error"] = f"{company_name} portal returned HTTP {code} (redirect_302 -> {safe_loc})."
            batch["duration_ms"] = int((time.monotonic() - t0) * 1000)
            return batch
        if code in (429, 403):
            ra_raw = (exc.response.headers.get("retry-after") or "").strip()
            cd_hours = 6
            if ra_raw.isdigit():
                ra_secs = int(ra_raw)
                cd_hours = max(1, min(24, (ra_secs + 3599) // 3600))
                if ra_secs <= 15:
                    time.sleep(float(ra_secs))
            batch["cooldown_code"] = code
            batch["cooldown_hours"] = cd_hours
        err_kind = "rate_limited_429" if code == 429 else ("blocked_403" if code == 403 else ("slug_404" if code in (404, 410) else "error"))
        batch["status"] = "rate_limited" if code == 429 else "error"
        batch["error_type"] = err_kind
        batch["error"] = f"{company_name} portal returned HTTP {code} ({err_kind})."
    except httpx.TimeoutException as exc:
        batch["status"] = "error"
        batch["error_type"] = "timeout_error"
        batch["error"] = f"{company_name} portal timeout_error: {exc}"
    except Exception as exc:
        exc_s = str(exc)
        low_e = exc_s.lower()
        if "getaddrinfo failed" in low_e or "errno 11001" in low_e or "name or service not known" in low_e:
            err_kind = "dns_error"
        elif "timed out" in low_e or "timeout" in low_e:
            err_kind = "timeout_error"
        else:
            err_kind = "parse_error" if isinstance(exc, ValueError) else "error"
        batch["status"] = "error"
        batch["error_type"] = err_kind
        batch["error"] = f"{company_name} portal {err_kind}: {exc_s}"

    batch["duration_ms"] = int((time.monotonic() - t0) * 1000)
    return batch


def apply_enterprise_portal_batch(
    session: Session,
    batch: dict[str, Any],
    *,
    profile: Profile | None,
    cfg: "PersonalConfig | None" = None,
    commit: bool = True,
) -> dict[str, Any]:
    """Single serialized SQLite writer transaction for ONE fetched enterprise portal batch."""
    with DB_WRITE_LOCK:
        return _apply_enterprise_portal_batch_unlocked(
            session,
            batch,
            profile=profile,
            cfg=cfg,
            commit=commit,
        )


def _apply_enterprise_portal_batch_unlocked(
    session: Session,
    batch: dict[str, Any],
    *,
    profile: Profile | None,
    cfg: "PersonalConfig | None" = None,
    commit: bool = True,
) -> dict[str, Any]:
    portal_key = batch["portal"]
    company_name = batch["company_name"]
    host = batch["host"]
    collector: RejectionCollector = batch.get("collector") or RejectionCollector(portal_key, company_name)
    st = batch.get("status", "ok")

    if st == "cooldown":
        record_sync_run(session, source_name=portal_key, company_name=company_name, status="cooldown", error=batch.get("error") or "", commit=commit)
        return {
            "portal": portal_key,
            "company_name": company_name,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "error": batch.get("error"),
            "duration_ms": int(batch.get("duration_ms") or 0),
        }

    if st == "not_modified":
        record_sync_run(
            session,
            source_name=portal_key,
            company_name=company_name,
            status="ok",
            duration_ms=int(batch.get("duration_ms") or 0),
            page_logs_json=collector.page_logs_json(),
            commit=commit,
        )
        return {
            "portal": portal_key,
            "company_name": company_name,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "not_modified": True,
            "error": None,
            "duration_ms": int(batch.get("duration_ms") or 0),
        }

    new_sm_meta = batch.get("new_sitemap_meta")
    if st == "ok" and isinstance(new_sm_meta, dict) and new_sm_meta.get("url"):
        cache_key = "enterprise_sitemap_cache"
        cur_cache = get_setting(session, cache_key, {})
        if not isinstance(cur_cache, dict):
            cur_cache = {}
        cur_cache[str(new_sm_meta["url"])] = {
            "etag": str(new_sm_meta.get("etag") or ""),
            "last_modified": str(new_sm_meta.get("last_modified") or ""),
        }
        set_setting(session, cache_key, cur_cache, commit=commit)

    if st != "ok":
        if batch.get("cooldown_code") in (429, 403):
            trip_domain_cooldown(
                session,
                host,
                status_code=int(batch["cooldown_code"]),
                hours=int(batch.get("cooldown_hours") or 6),
                reason=f"HTTP {batch['cooldown_code']}",
                commit=commit,
            )
        record_sync_run(
            session,
            source_name=portal_key,
            company_name=company_name,
            status="rate_limited" if st == "rate_limited" else "error",
            duration_ms=int(batch.get("duration_ms") or 0),
            error=batch.get("error") or "",
            page_logs_json=collector.page_logs_json(),
            commit=commit,
        )
        return {
            "portal": portal_key,
            "company_name": company_name,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "error_type": batch.get("error_type") or "error",
            "error": batch.get("error"),
            "duration_ms": int(batch.get("duration_ms") or 0),
        }

    postings = batch.get("postings") or []
    raw_fetched = int(batch.get("raw_fetched") or 0)
    pcfg = cfg if cfg is not None else get_personal_config(session)
    kept: list[RawJobPosting] = []
    pre_filtered = max(0, raw_fetched - len(postings))
    for p in postings:
        if not p.title or not p.apply_url:
            pre_filtered += 1
            collector.add("missing_fields", url=p.apply_url, title_raw=p.title, location_raw=p.location)
            continue
        if not _is_eng_title(p.title, cfg=pcfg):
            pre_filtered += 1
            collector.add("title_miss", url=p.apply_url, title_raw=p.title, location_raw=p.location)
            continue
        loc_ok, _loc_conf = evaluate_location_match(
            p.location or "", p.jd_raw or "", pcfg.target_cities, cfg=pcfg
        )
        if not loc_ok:
            pre_filtered += 1
            collector.add("not_blr", url=p.apply_url, title_raw=p.title, location_raw=p.location)
            continue
        if not is_go_role(p.title, p.jd_raw, cfg=pcfg):
            bad_jd, _msg, bad_code = hard_mismatch_code(p.title, p.jd_raw, cfg=pcfg)
            if bad_jd:
                pre_filtered += 1
                collector.add(bad_code or "hard_mismatch_jd", url=p.apply_url, title_raw=p.title, location_raw=p.location)
                continue
        kept.append(p)

    stats = ingest_postings(session, kept, profile=profile, source_label=portal_key, collector=collector, commit=commit)
    expired_count = 0
    if portal_key != "sitemap_jsonld" and len(postings) >= 1:
        miss_threshold = max(1, int(pcfg.missed_sync_expire_threshold or 2))
        now_diff = datetime.now(timezone.utc)
        live_urls = {canonicalize_url(p.apply_url) for p in postings if p.apply_url}
        live_ids = {str(p.external_id) for p in postings if p.external_id}
        existing_rows = session.exec(
            select(Job).where(
                Job.source == portal_key,
                Job.company_name == company_name,
                Job.is_active == True,  # noqa: E712
            )
        ).all()
        for ej in existing_rows:
            still_present = (ej.external_id and ej.external_id in live_ids) or (ej.canonical_url in live_urls)
            if still_present:
                ej.last_seen_in_feed_at = now_diff
                ej.missed_sync_count = 0
                ej.listing_closed = False
                session.add(ej)
            else:
                ej.missed_sync_count = int(ej.missed_sync_count or 0) + 1
                if ej.missed_sync_count >= miss_threshold:
                    was_closed = bool(ej.listing_closed)
                    ej.listing_closed = True
                    has_app = (
                        ej.id is not None
                        and session.exec(select(Application.id).where(Application.job_id == ej.id).limit(1)).first() is not None
                    )
                    if not was_closed and ej.id is not None:
                        session.add(TimelineEvent(
                            job_id=ej.id,
                            event_type="auto_expired",
                            summary=f"Absent from {company_name} official feed for {ej.missed_sync_count} consecutive sync(s) — marked Listing Closed.",
                            occurred_at=now_diff,
                        ))
                    if ej.status == "discovered" and not has_app:
                        ej.is_active = False
                        ej.closed_at = now_diff
                        expired_count += 1
                session.add(ej)
        if commit:
            session.commit()
        else:
            session.flush()
    total_filtered = pre_filtered + stats["filtered_out"]
    record_sync_run(
        session,
        source_name=portal_key,
        company_name=company_name,
        status="ok",
        fetched=raw_fetched,
        added=stats["added"],
        merged=stats["merged"],
        filtered=total_filtered,
        expired=expired_count,
        duration_ms=int(batch.get("duration_ms") or 0),
        rejection_counts=collector.counts,
        rejection_samples=collector.samples,
        page_logs_json=collector.page_logs_json(),
        commit=commit,
    )
    return {
        "portal": portal_key,
        "company_name": company_name,
        "fetched": raw_fetched,
        "added": stats["added"],
        "merged": stats["merged"],
        "filtered_out": total_filtered,
        "expired": expired_count,
        "error": None,
        "duration_ms": int(batch.get("duration_ms") or 0),
    }
