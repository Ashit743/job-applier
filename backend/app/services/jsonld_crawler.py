from datetime import datetime, timezone
import json
import logging
import re
import time
from typing import Any
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
import xml.etree.ElementTree as ET
import httpx

logger = logging.getLogger(__name__)
from sqlmodel import Session, select

from ..models import Company, Job, Profile
from .app_config import get_setting, set_setting
from .ats import infer_work_mode
from .ats_sync import strip_html
from .http_utils import http_request_with_retry, safe_http_get
from .ingestion import (
    RawJobPosting,
    ensure_public_http_url,
    ingest_postings,
    is_domain_in_cooldown,
    record_sync_run,
    trip_domain_cooldown,
)

JSONLD_SCRIPT_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
JOB_URL_HINT_RE = re.compile(r"/(jobs?|careers?|openings?|positions?|roles?|vacanc)/", re.IGNORECASE)
MAX_SITEMAP_CHILDREN = 3
MAX_PAGES_PER_RUN = 16


_BLR_OR_INDIA_URL_RE = re.compile(
    r"(?<![a-z])(?:bengaluru|bangalore|blr|india)(?![a-z])",
    re.IGNORECASE,
)


def _prefilter_sitemap_job_urls(urls: list[str], *, wants_blr: bool, existing_urls: set[str]) -> list[str]:
    """Pre-filter sitemap URLs by job path, Bengaluru/India hint, eng keyword, and skip already-ingested URLs."""
    eng_tokens = ("software", "engineer", "developer", "backend", "python", "node", "sde", "platform", "full-stack", "fullstack", "api")
    out: list[str] = []
    for raw in dict.fromkeys(u.strip() for u in urls if u and u.strip()):
        low = raw.lower()
        if not JOB_URL_HINT_RE.search(raw):
            continue
        if raw in existing_urls or raw.split("?", 1)[0] in existing_urls:
            continue
        if wants_blr:
            if not _BLR_OR_INDIA_URL_RE.search(low):
                continue
        if not any(k in low for k in eng_tokens):
            continue
        out.append(raw)
    return out


def _iter_job_posting_nodes(obj: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(obj, list):
        for item in obj:
            found.extend(_iter_job_posting_nodes(item))
    elif isinstance(obj, dict):
        t = obj.get("@type")
        if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
            found.append(obj)
        if "@graph" in obj:
            found.extend(_iter_job_posting_nodes(obj["@graph"]))
    return found


def parse_jobposting_jsonld(html_text: str, page_url: str, fallback_company: str) -> list[RawJobPosting]:
    """Extract schema.org JobPosting objects embedded in a public career page."""
    results: list[RawJobPosting] = []
    for block in JSONLD_SCRIPT_RE.findall(html_text or ""):
        raw = block.strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for node in _iter_job_posting_nodes(parsed):
            title = str(node.get("title") or "").strip()
            if not title:
                continue
            org = node.get("hiringOrganization") or {}
            comp = (org.get("name") if isinstance(org, dict) else str(org)) or fallback_company
            loc = _extract_location(node.get("jobLocation"))
            loc_type = str(node.get("jobLocationType") or "").upper()
            jd = strip_html(str(node.get("description") or ""))
            work_mode = "remote" if loc_type == "TELECOMMUTE" else infer_work_mode(loc, jd)
            salary = _extract_salary(node.get("baseSalary"))
            date_posted = _parse_date(node.get("datePosted"))
            valid_through = _parse_date(node.get("validThrough"))
            apply_url = str(node.get("url") or page_url).strip()
            results.append(RawJobPosting(
                source_name="jsonld_sitemap",
                external_id=str(node.get("identifier", {}).get("value") if isinstance(node.get("identifier"), dict) else ""),
                company_name=str(comp).strip(),
                title=title,
                location=loc,
                work_mode=work_mode,
                apply_url=apply_url,
                source_url=page_url,
                salary_text=salary,
                jd_raw=jd,
                date_posted=date_posted,
                valid_through=valid_through,
                primary_apply_kind="direct_ats",
            ))
    return results


def _extract_location(job_loc: Any) -> str:
    locs = job_loc if isinstance(job_loc, list) else ([job_loc] if job_loc else [])
    parts_out: list[str] = []
    for entry in locs[:2]:
        if not isinstance(entry, dict):
            continue
        addr = entry.get("address") or {}
        if isinstance(addr, dict):
            city = addr.get("addressLocality") or ""
            region = addr.get("addressRegion") or ""
            country = addr.get("addressCountry") or ""
            label = ", ".join(str(x) for x in (city, region, country) if x)
            if label:
                parts_out.append(label)
    return " / ".join(parts_out)


def _extract_salary(base_salary: Any) -> str:
    if not isinstance(base_salary, dict):
        return ""
    currency = str(base_salary.get("currency") or "")
    val = base_salary.get("value")
    if isinstance(val, dict):
        mn = val.get("minValue") or ""
        mx = val.get("maxValue") or ""
        unit = val.get("unitText") or ""
        if mn or mx:
            return f"{currency} {mn}-{mx} {unit}".strip()
    elif val:
        return f"{currency} {val}".strip()
    return ""


def _parse_date(val: Any) -> datetime | None:
    if not val:
        return None
    s = str(val).strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _extract_sitemap_urls(xml_text: str) -> tuple[list[str], list[str]]:
    page_urls: list[str] = []
    child_sitemaps: list[str] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return page_urls, child_sitemaps
    root_tag = root.tag.split("}")[-1].lower()
    if root_tag == "sitemapindex":
        for elem in root.iter():
            if elem.tag.split("}")[-1].lower() == "loc" and elem.text:
                child_sitemaps.append(elem.text.strip())
        return page_urls, child_sitemaps
    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag == "loc" and elem.text:
            url = elem.text.strip()
            parent_hint = "sitemap" in url.lower() and url.lower().endswith(".xml")
            if parent_hint:
                child_sitemaps.append(url)
            else:
                page_urls.append(url)
    return page_urls, child_sitemaps


def _conditional_get(
    session: Session, client: httpx.Client, url: str, *, allowed_host: str | None = None
) -> tuple[httpx.Response | None, bool]:
    """Conditional GET using persisted ETag / Last-Modified headers with per-hop SSRF validation."""
    cache_key = "sitemap_http_cache"
    cache = get_setting(session, cache_key, {})
    if not isinstance(cache, dict):
        cache = {}
    meta = cache.get(url) if isinstance(cache.get(url), dict) else {}
    headers: dict[str, str] = {}
    if meta.get("etag"):
        headers["If-None-Match"] = str(meta["etag"])
    if meta.get("last_modified"):
        headers["If-Modified-Since"] = str(meta["last_modified"])
    resp = safe_http_get(
        client,
        url,
        allowed_host=allowed_host,
        use_retry=True,
        source_name="jsonld_sitemap",
        headers=headers,
    )
    if resp.status_code == 304:
        return resp, True
    if resp.status_code == 200:
        new_etag = resp.headers.get("etag")
        new_lm = resp.headers.get("last-modified")
        if new_etag or new_lm:
            cache[url] = {"etag": new_etag or "", "last_modified": new_lm or ""}
            # Bound cache size politely
            if len(cache) > 120:
                oldest = next(iter(cache))
                cache.pop(oldest, None)
            set_setting(session, cache_key, cache)
    return resp, False


def crawl_company_jsonld(
    session: Session,
    company: Company,
    profile: Profile | None = None,
    *,
    location_keywords: list[str] | None = None,
) -> dict[str, Any]:
    """Opt-in polite sitemap.xml + schema.org JobPosting JSON-LD crawler."""
    t0 = time.monotonic()
    base_url = (company.careers_url or company.website or "").strip()
    result: dict[str, Any] = {
        "company_id": company.id,
        "company_name": company.name,
        "ats_type": "jsonld_sitemap",
        "fetched": 0,
        "added": 0,
        "merged": 0,
        "skipped_duplicates": 0,
        "filtered_out": 0,
        "expired": 0,
        "error": None,
    }
    if not base_url:
        result["error"] = "Company needs a careers_url or website before running JSON-LD crawl."
        return result

    try:
        safe_base = ensure_public_http_url(base_url)
    except ValueError as exc:
        result["error"] = str(exc)
        return result

    parsed = urlsplit(safe_base)
    host = parsed.netloc.lower()
    cd = is_domain_in_cooldown(session, host)
    if cd:
        result["error"] = f"{host} is in cooldown until {cd.cooldown_until.isoformat()} ({cd.reason})."
        record_sync_run(session, source_name="jsonld_sitemap", company_id=company.id, company_name=company.name, status="cooldown", error=result["error"])
        return result

    origin = f"{parsed.scheme}://{parsed.netloc}"
    loc_kws = [k.strip().lower() for k in (location_keywords or []) if k.strip()]
    postings: list[RawJobPosting] = []
    pages_checked = 0

    try:
        with httpx.Client(timeout=12.0, follow_redirects=False, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
            rp = RobotFileParser()
            robots_ok = True
            try:
                rr = safe_http_get(client, f"{origin}/robots.txt", max_redirects=3, allowed_host=parsed.hostname)
                if rr.status_code == 200:
                    rp.parse(rr.text.splitlines())
                elif rr.status_code in (429, 403):
                    robots_ok = False
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("robots.txt fetch failed", extra={"source": "jsonld_sitemap", "host": host, "error": str(exc)})

            if not robots_ok:
                trip_domain_cooldown(session, host, status_code=403, hours=12, reason="robots.txt returned 403/429")
                result["error"] = "Site blocked robots.txt check; stopped cleanly."
                record_sync_run(session, source_name="jsonld_sitemap", company_id=company.id, company_name=company.name, status="rate_limited", error=result["error"])
                return result

            # 1. Try extracting JSON-LD directly from careers landing page
            if rp.can_fetch("JobApplierLocal", safe_base):
                lr = safe_http_get(client, safe_base, max_redirects=4)
                if lr.status_code in (429, 403):
                    trip_domain_cooldown(session, host, status_code=lr.status_code, hours=12, reason=f"HTTP {lr.status_code}")
                    result["error"] = f"Site returned HTTP {lr.status_code}; cooled down and stopped."
                    record_sync_run(session, source_name="jsonld_sitemap", company_id=company.id, company_name=company.name, status="rate_limited", error=result["error"])
                    return result
                if lr.status_code == 200:
                    pages_checked += 1
                    postings.extend(parse_jobposting_jsonld(lr.text[:400_000], str(lr.url), company.name))

            # 2. Check /sitemap.xml with ETag / If-Modified-Since conditional GET + sitemap index recursion
            sm_url = f"{origin}/sitemap.xml"
            if rp.can_fetch("JobApplierLocal", sm_url) and pages_checked < MAX_PAGES_PER_RUN:
                sr, not_mod = _conditional_get(session, client, sm_url, allowed_host=parsed.hostname)
                if not not_mod and sr is not None and sr.status_code == 200 and "<" in sr.text[:100]:
                    page_urls, child_sms = _extract_sitemap_urls(sr.text[:1_500_000])
                    job_urls = [u for u in page_urls if JOB_URL_HINT_RE.search(u)]
                    for child in child_sms[:MAX_SITEMAP_CHILDREN]:
                        if (urlsplit(child).hostname or "").lower() != (parsed.hostname or "").lower():
                            continue
                        if "job" not in child.lower() and "career" not in child.lower():
                            continue
                        if not rp.can_fetch("JobApplierLocal", child):
                            continue
                        cr, c_not_mod = _conditional_get(session, client, child, allowed_host=parsed.hostname)
                        if not c_not_mod and cr is not None and cr.status_code == 200:
                            cpages, _ = _extract_sitemap_urls(cr.text[:1_500_000])
                            job_urls.extend([u for u in cpages if JOB_URL_HINT_RE.search(u)])

                    for jurl in _prefilter_sitemap_job_urls(
                        job_urls,
                        wants_blr=any(k in ("bengaluru", "bangalore", "blr") for k in loc_kws),
                        existing_urls={u for u in session.exec(select(Job.canonical_url)).all() if u},
                    )[: MAX_PAGES_PER_RUN - pages_checked]:
                        if (urlsplit(jurl).hostname or "").lower() != (parsed.hostname or "").lower():
                            continue
                        if not rp.can_fetch("JobApplierLocal", jurl):
                            continue
                        time.sleep(0.3)
                        jr = safe_http_get(client, jurl, max_redirects=3, allowed_host=parsed.hostname)
                        if jr.status_code in (429, 403):
                            trip_domain_cooldown(session, host, status_code=jr.status_code, hours=12, reason=f"HTTP {jr.status_code}")
                            break
                        if jr.status_code == 200:
                            pages_checked += 1
                            postings.extend(parse_jobposting_jsonld(jr.text[:400_000], jurl, company.name))
    except (httpx.HTTPError, ValueError) as exc:
        result["error"] = f"Network error crawling {host}: {exc}"
        record_sync_run(session, source_name="jsonld_sitemap", company_id=company.id, company_name=company.name, status="error", duration_ms=int((time.monotonic() - t0) * 1000), error=result["error"])
        return result

    if loc_kws:
        kept = [p for p in postings if not p.location or any(k in p.location.lower() for k in loc_kws)]
        filtered_loc = len(postings) - len(kept)
        postings = kept
    else:
        filtered_loc = 0

    stats = ingest_postings(session, postings, profile=profile, company=company, source_label="jsonld_sitemap")
    result["fetched"] = pages_checked
    result["added"] = stats["added"]
    result["merged"] = stats["merged"]
    result["skipped_duplicates"] = stats["skipped_duplicates"]
    result["filtered_out"] = stats["filtered_out"] + filtered_loc
    record_sync_run(
        session,
        source_name="jsonld_sitemap",
        company_id=company.id,
        company_name=company.name,
        status="ok",
        fetched=pages_checked,
        added=stats["added"],
        merged=stats["merged"],
        filtered=result["filtered_out"],
        duration_ms=int((time.monotonic() - t0) * 1000),
    )
    return result
