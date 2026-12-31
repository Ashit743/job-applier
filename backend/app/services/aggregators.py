import calendar
from datetime import datetime, timedelta, timezone
import logging
import math
import os
import re
import threading
import time
from typing import Any
import httpx

logger = logging.getLogger(__name__)
from sqlmodel import Session, select

from urllib.parse import urlsplit

from ..models import Profile, SavedQuery, SyncRun, utcnow
from .app_config import PersonalConfig, get_personal_config, get_setting, load_jsearch_quota, save_jsearch_quota, set_setting
from .scoring import evaluate_location_match, is_bad_apply_domain, is_hard_mismatch_title, matches_eng_title
from .ats import detect_ats_type, infer_work_mode
from .http_utils import NEVER_FETCH_HOSTS, http_request_with_retry, safe_http_get
from .ingestion import (
    RawJobPosting,
    RejectionCollector,
    ensure_public_http_url,
    ingest_postings,
    is_domain_in_cooldown,
    notify_discovered_ats_url,
    record_sync_run,
    trip_domain_cooldown,
)


def _monthly_run_count(session: Session, source_name: str) -> int:
    start_of_month = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    rows = session.exec(
        select(SyncRun).where(
            SyncRun.source_name == source_name,
            SyncRun.started_at >= start_of_month,
            SyncRun.status.in_(["ok", "partial"]),  # type: ignore[attr-defined]
        )
    ).all()
    return len(rows)


_SERPAPI_QUOTA_LOCK = threading.Lock()
_SERPAPI_QUOTA_CACHE: dict[str, Any] = {"fetched_at": 0.0, "used": None, "limit": 250, "reset_at": None}


def _get_real_serpapi_quota(session: Session) -> tuple[int, int]:
    """Return real billed (used, limit) from SerpApi account.json (cached 60s, 0 credits spent)."""
    key = os.getenv("SERPAPI_API_KEY", "").strip()
    if not key:
        return _monthly_run_count(session, "serpapi_gjobs"), 250
    now_ts = time.monotonic()
    with _SERPAPI_QUOTA_LOCK:
        if _SERPAPI_QUOTA_CACHE["used"] is not None and (now_ts - _SERPAPI_QUOTA_CACHE["fetched_at"]) < 60:
            return int(_SERPAPI_QUOTA_CACHE["used"]), int(_SERPAPI_QUOTA_CACHE["limit"])
    if is_domain_in_cooldown(session, "serpapi.com"):
        return _monthly_run_count(session, "serpapi_gjobs"), 250
    try:
        with httpx.Client(timeout=6.0, follow_redirects=False, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
            r = safe_http_get(
                client,
                "https://serpapi.com/account.json",
                max_redirects=2,
                blocked_hosts=NEVER_FETCH_HOSTS,
                url_validator=ensure_public_http_url,
                params={"api_key": key},
            )
        if r.status_code == 200:
            d = r.json()
            used = int(d.get("this_month_usage") or 0)
            limit = int(d.get("searches_per_month") or 250)
            renewal = str(d.get("plan_renewal_date") or "").strip() or None
            with _SERPAPI_QUOTA_LOCK:
                _SERPAPI_QUOTA_CACHE["fetched_at"] = now_ts
                _SERPAPI_QUOTA_CACHE["used"] = used
                _SERPAPI_QUOTA_CACHE["limit"] = limit
                _SERPAPI_QUOTA_CACHE["reset_at"] = renewal
            return used, limit
        if r.status_code in (429, 403):
            trip_domain_cooldown(session, "serpapi.com", status_code=r.status_code, hours=6, reason=f"HTTP {r.status_code}")
    except (httpx.HTTPError, ValueError) as exc:
        err = str(exc)
        if key:
            err = err.replace(key, "***")
        logger.warning("SerpApi quota lookup failed; falling back to local count", extra={"source": "serpapi", "error": err})
    return _monthly_run_count(session, "serpapi_gjobs"), 250


_JSEARCH_QUOTA_LOCK = threading.Lock()
_JSEARCH_QUOTA_CACHE: dict[str, Any] = {"used": None, "limit": 200, "remaining": None, "reset_at": None, "reset_seconds": None, "updated_at": None}


def _parse_reset_header(raw_reset: str | None) -> tuple[str | None, int | None]:
    if not raw_reset:
        return None, None
    s = str(raw_reset).strip()
    try:
        val = int(float(s))
    except ValueError:
        return None, None
    now = utcnow()
    # Epoch seconds (> 1e9) vs duration seconds remaining until reset
    if val > 1_000_000_000:
        dt = datetime.fromtimestamp(val, tz=timezone.utc)
        secs = max(0, int((dt - now).total_seconds()))
        return dt.isoformat(), secs
    secs = max(0, val)
    return (now + timedelta(seconds=secs)).isoformat(), secs


def _record_jsearch_headers(resp: httpx.Response, session: Session | None = None) -> None:
    rem = (
        resp.headers.get("x-ratelimit-requests-remaining")
        or resp.headers.get("x-rate-limit-rapid-free-plans-hard-limit-remaining")
        or resp.headers.get("x-ratelimit-remaining")
    )
    lim = (
        resp.headers.get("x-ratelimit-requests-limit")
        or resp.headers.get("x-rate-limit-rapid-free-plans-hard-limit-limit")
        or resp.headers.get("x-ratelimit-limit")
    )
    reset_raw = (
        resp.headers.get("x-ratelimit-requests-reset")
        or resp.headers.get("x-rate-limit-rapid-free-plans-hard-limit-reset")
    )
    reset_at, reset_secs = _parse_reset_header(reset_raw)
    if rem is None:
        return
    try:
        rem_i = max(0, int(float(rem)))
    except ValueError:
        return
    with _JSEARCH_QUOTA_LOCK:
        try:
            lim_i = max(1, int(float(lim))) if lim is not None else int(_JSEARCH_QUOTA_CACHE.get("limit") or 200)
        except ValueError:
            return
        if lim_i < rem_i:
            lim_i = rem_i
        used_i = max(0, lim_i - rem_i)
        _JSEARCH_QUOTA_CACHE["limit"] = lim_i
        _JSEARCH_QUOTA_CACHE["used"] = used_i
        _JSEARCH_QUOTA_CACHE["remaining"] = rem_i
        _JSEARCH_QUOTA_CACHE["reset_at"] = reset_at
        _JSEARCH_QUOTA_CACHE["reset_seconds"] = reset_secs
        _JSEARCH_QUOTA_CACHE["updated_at"] = utcnow().isoformat()
    if session is not None:
        save_jsearch_quota(session, used=used_i, limit=lim_i, remaining=rem_i, reset_at=reset_at, reset_seconds=reset_secs)


def _days_until_reset(reset_at_iso: str | None) -> int:
    now = utcnow()
    if reset_at_iso:
        try:
            dt = datetime.fromisoformat(str(reset_at_iso).replace("Z", "+00:00"))
            dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            delta_days = (dt - now).total_seconds() / 86400.0
            if delta_days > 0:
                return max(1, math.ceil(delta_days))
        except ValueError:
            pass
    last_day = calendar.monthrange(now.year, now.month)[1]
    return max(1, last_day - now.day + 1)


def compute_jsearch_budget(session: Session, *, cfg: PersonalConfig | None = None) -> dict[str, Any]:
    """Calendar auto-pacing governor for additive JSearch credits (never touches SerpApi)."""
    pcfg = cfg if cfg is not None else get_personal_config(session)
    persisted = load_jsearch_quota(session)
    if persisted:
        limit = int(persisted.get("limit") or pcfg.jsearch_monthly_limit)
        remaining = int(persisted.get("remaining") if persisted.get("remaining") is not None else max(0, limit - int(persisted.get("used") or 0)))
        reset_at = persisted.get("reset_at")
    else:
        limit = int(pcfg.jsearch_monthly_limit)
        used_est = _monthly_run_count(session, "jsearch")
        remaining = max(0, limit - used_est)
        reset_at = None

    days_left = _days_until_reset(reset_at)
    available = max(0, remaining - int(pcfg.jsearch_reserve_buffer))
    daily_allowance = math.ceil(available / max(days_left, 1)) if available > 0 else 0
    sync_budget = min(int(pcfg.jsearch_max_credits_per_sync), daily_allowance) if (pcfg.jsearch_enabled and available > 0) else 0
    surplus_mode = daily_allowance >= 12
    num_pages = 2 if (surplus_mode and sync_budget >= 2) else 1
    return {
        "limit": limit,
        "remaining": remaining,
        "available": available,
        "reserve_buffer": int(pcfg.jsearch_reserve_buffer),
        "reset_at": reset_at,
        "days_until_reset": days_left,
        "daily_allowance": daily_allowance,
        "next_sync_budget": sync_budget,
        "num_pages": num_pages,
        "surplus_mode": surplus_mode,
        "enabled": bool(pcfg.jsearch_enabled),
    }


def get_aggregator_status(session: Session, *, cfg: PersonalConfig | None = None) -> list[dict[str, Any]]:
    pcfg = cfg if cfg is not None else get_personal_config(session)
    serp_key = bool(os.getenv("SERPAPI_API_KEY", "").strip())
    serp_used, serp_limit = _get_real_serpapi_quota(session)
    with _SERPAPI_QUOTA_LOCK:
        serp_snap = dict(_SERPAPI_QUOTA_CACHE)
    serp_source = "serpapi_account" if (serp_key and serp_snap["used"] is not None) else "local_runs_estimate"
    serp_reset_at = serp_snap.get("reset_at") if serp_source == "serpapi_account" else None
    serp_days_left = _days_until_reset(serp_reset_at) if serp_reset_at else None

    persisted_js = load_jsearch_quota(session)
    with _JSEARCH_QUOTA_LOCK:
        js_snap = dict(_JSEARCH_QUOTA_CACHE)
    if persisted_js:
        jsearch_limit = int(persisted_js.get("limit") or pcfg.jsearch_monthly_limit)
        jsearch_used = int(persisted_js.get("used") or 0)
        jsearch_source = "rapidapi_headers"
        jsearch_updated_at = persisted_js.get("updated_at")
    elif js_snap["used"] is not None:
        jsearch_limit = int(js_snap["limit"] or pcfg.jsearch_monthly_limit)
        jsearch_used = int(js_snap["used"])
        jsearch_source = "rapidapi_headers"
        jsearch_updated_at = js_snap.get("updated_at")
    else:
        jsearch_limit = int(pcfg.jsearch_monthly_limit)
        jsearch_used = _monthly_run_count(session, "jsearch")
        jsearch_source = "local_runs_estimate"
        jsearch_updated_at = None

    return [
        {
            "provider": "serpapi_gjobs",
            "label": "SerpApi — Google Jobs",
            "configured": serp_key,
            "env_keys": ["SERPAPI_API_KEY"],
            "free_quota_note": "250 free searches/month shared with Workday X-Ray (covers LinkedIn, Indeed, Instahyre, company sites)",
            "monthly_runs_used": serp_used,
            "monthly_free_limit": serp_limit,
            "remaining": max(0, serp_limit - serp_used),
            "reset_at": serp_reset_at,
            "days_until_reset": serp_days_left,
            "quota_source": serp_source,
            "quota_updated_at": None,
            "signup_url": "https://serpapi.com/",
        },
        {
            "provider": "serpapi_workday",
            "label": "SerpApi — Workday & GCC X-Ray",
            "configured": serp_key,
            "env_keys": ["SERPAPI_API_KEY"],
            "free_quota_note": "Uses Google's index of *.myworkdayjobs.com, amazon.jobs, oraclecloud.com, Microsoft/Google/Adobe/Cisco (tbs=qdr:m) — ZERO HTTP 429s! Shares SerpApi quota.",
            "monthly_runs_used": serp_used,
            "monthly_free_limit": serp_limit,
            "remaining": max(0, serp_limit - serp_used),
            "reset_at": serp_reset_at,
            "days_until_reset": serp_days_left,
            "quota_source": serp_source,
            "quota_updated_at": None,
            "signup_url": "https://serpapi.com/",
        },
        {
            "provider": "jsearch",
            "label": "JSearch (RapidAPI /search-v2 · Additive)",
            "configured": bool(os.getenv("JSEARCH_RAPIDAPI_KEY", "").strip()),
            "env_keys": ["JSEARCH_RAPIDAPI_KEY"],
            "free_quota_note": "200 free requests/month on RapidAPI Basic plan (auto-paced additive channel; lower merge precedence than Direct ATS & SerpApi).",
            "monthly_runs_used": jsearch_used,
            "monthly_free_limit": jsearch_limit,
            "quota_source": jsearch_source,
            "quota_updated_at": jsearch_updated_at,
            "signup_url": "https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch",
            **compute_jsearch_budget(session, cfg=pcfg),
        },
    ]


# 8 clean, non-overlapping Workday/GCC Google X-Ray batches (zero overlap with free EP portals).
DEFAULT_SERPAPI_WORKDAY_QUERIES: tuple[str, ...] = (
    '(site:visa.wd5.myworkdayjobs.com OR site:postman.wd108.myworkdayjobs.com OR site:thomsonreuters.wd5.myworkdayjobs.com OR site:lseg.wd3.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE") -principal -staff -intern -manager',
    '(site:walmart.wd5.myworkdayjobs.com OR site:salesforce.wd12.myworkdayjobs.com OR site:servicenow.wd1.myworkdayjobs.com OR site:target.wd5.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE") -principal -staff -intern -manager',
    '(site:elevancehealth.wd1.myworkdayjobs.com OR site:mckesson.wd3.myworkdayjobs.com OR site:firstam.wd1.myworkdayjobs.com OR site:veralto.wd1.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE") -principal -staff -intern -manager',
    '(site:browserstack.wd3.myworkdayjobs.com OR site:ghr.wd1.myworkdayjobs.com OR site:expedia.wd108.myworkdayjobs.com OR site:guidewire.wd5.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE") -principal -staff -intern -manager',
    '(site:higher.gs.com OR site:jobs.bt.com OR site:careers.ibm.com OR site:motorolasolutions.com/en_us/about/careers OR site:akamai.com/careers) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE") -principal -staff -intern -manager',
    '(site:cba.wd3.myworkdayjobs.com OR site:ntrs.wd1.myworkdayjobs.com OR site:aig.wd1.myworkdayjobs.com OR site:spgi.wd5.myworkdayjobs.com OR site:fis.wd5.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE") -principal -staff -intern -manager',
    '(site:maersk.wd3.myworkdayjobs.com OR site:diageo.wd3.myworkdayjobs.com OR site:ag.wd3.myworkdayjobs.com OR site:sabre.wd1.myworkdayjobs.com OR site:manh.wd5.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE") -principal -staff -intern -manager',
    '(site:globalfoundries.wd1.myworkdayjobs.com OR site:nxp.wd3.myworkdayjobs.com OR site:fico.wd1.myworkdayjobs.com OR site:3m.wd1.myworkdayjobs.com OR site:careers.juspay.io) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE") -principal -staff -intern -manager',
)


def ensure_default_saved_queries(session: Session) -> None:
    if session.exec(select(SavedQuery)).first():
        return
    defaults = [
        SavedQuery(provider="serpapi_gjobs", query="Node.js Backend Engineer", location="Bengaluru, India", max_age_days=14),
        SavedQuery(provider="serpapi_gjobs", query="TypeScript Backend Engineer", location="Bengaluru, India", max_age_days=14),
        SavedQuery(provider="serpapi_gjobs", query="SDE 2 Backend", location="Bengaluru, India", max_age_days=14),
        SavedQuery(provider="serpapi_gjobs", query="Software Development Engineer II Backend", location="Bengaluru, India", max_age_days=14),
        SavedQuery(provider="serpapi_gjobs", query="Software Engineer II Distributed Systems", location="Bengaluru, India", max_age_days=14),
    ]
    defaults.extend(
        SavedQuery(provider="serpapi_workday", query=q, location="Bengaluru, India", max_age_days=14, enabled=False)
        for q in DEFAULT_SERPAPI_WORKDAY_QUERIES
    )
    session.add_all(defaults)
    session.commit()


def _parse_relative_age(text: str) -> datetime | None:
    if not text:
        return None
    low = text.lower()
    now = utcnow()
    m = re.search(r"(\d+)\s*(hour|day|week|month)", low)
    if not m:
        return None
    n = int(m.group(1))
    unit = m.group(2)
    if unit == "hour":
        return now - timedelta(hours=n)
    if unit == "day":
        return now - timedelta(days=n)
    if unit == "week":
        return now - timedelta(weeks=n)
    return now - timedelta(days=n * 30)


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _pick_best_apply_link(apply_options: list[dict[str, Any]], fallback: str) -> tuple[str, str]:
    """Prefer official ATS/company portals and drop spammy scraper/wrapper sites."""
    direct_hints = (
        "greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com",
        "workable.com", "recruitee.com", "myworkdayjobs.com", "amazon.jobs",
        "oraclecloud.com", "careers.google.com", "careers.microsoft.com",
        "atlassian.com/company/careers", "jobs.netflix.net", "careers.adobe.com",
        "careers.cisco.com", "jobs.apple.com",
    )
    clean_opts = [
        opt for opt in (apply_options or [])
        if (opt.get("link") or "").strip() and not is_bad_apply_domain(str(opt.get("link")))
    ]
    for opt in clean_opts:
        link = str(opt["link"]).strip()
        if any(h in link.lower() for h in direct_hints):
            return link, "direct_ats"
    for opt in clean_opts:
        link = str(opt["link"]).strip()
        title = str(opt.get("title") or "").lower()
        if "direct" in title or "company" in title:
            return link, "direct_ats"
    for opt in clean_opts:
        link = str(opt["link"]).strip()
        if any(b in link.lower() for b in ("linkedin.com", "instahyre.com", "naukri.com", "wellfound.com", "cutshort.io")):
            return link, "board"
    if clean_opts:
        return str(clean_opts[0]["link"]).strip(), "board"
    if fallback and not is_bad_apply_domain(fallback):
        return fallback, "aggregator"
    return "", "aggregator"


def _fetch_serpapi(client: httpx.Client, q: SavedQuery, api_key: str) -> list[RawJobPosting]:
    loc_q = q.location.strip()
    if loc_q and ("bengaluru" in loc_q.lower() or "bangalore" in loc_q.lower()) and "or" not in loc_q.lower():
        loc_q = "Bengaluru OR Bangalore"
    params = {
        "engine": "google_jobs",
        "q": f"{q.query} {loc_q}".strip(),
        "gl": "in",
        "hl": "en",
        "api_key": api_key,
    }
    resp = http_request_with_retry(
        client, "GET", "https://serpapi.com/search.json", params=params, max_retries=1, base_backoff=1.5, source_name="serpapi_gjobs"
    )
    resp.raise_for_status()
    results = resp.json().get("jobs_results") or []
    postings: list[RawJobPosting] = []
    for item in results:
        apply_options = item.get("apply_options") or []
        fallback_url = item.get("share_link") or ""
        apply_url, kind = _pick_best_apply_link(apply_options, fallback_url)
        if not apply_url:
            continue
        loc = (item.get("location") or "").strip()
        jd = (item.get("description") or "").strip()
        exts = item.get("detected_extensions") or {}
        posted_dt = _parse_relative_age(str(exts.get("posted_at") or ""))
        work_mode = "remote" if exts.get("work_from_home") else infer_work_mode(loc, jd)
        postings.append(RawJobPosting(
            source_name="serpapi_gjobs",
            external_id=str(item.get("job_id") or ""),
            company_name=(item.get("company_name") or "Unknown").strip(),
            title=(item.get("title") or "").strip(),
            location=loc,
            work_mode=work_mode,
            apply_url=apply_url,
            source_url=fallback_url or apply_url,
            salary_text=str(exts.get("salary") or ""),
            jd_raw=jd,
            ats_type=detect_ats_type(apply_url),
            date_posted=posted_dt,
            primary_apply_kind=kind,
        ))
    return postings


def _pick_jsearch_apply_link(
    apply_options: list[dict[str, Any]],
    fallback: str,
    *,
    cfg: PersonalConfig | None = None,
) -> tuple[str, str, list[str]]:
    """Prefer is_direct=true links, drop bad_apply_domains, and collect any ATS URLs for passive discovery."""
    direct_hints = (
        "greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com",
        "workable.com", "recruitee.com", "myworkdayjobs.com", "amazon.jobs",
        "oraclecloud.com", "careers.google.com", "careers.microsoft.com",
        "atlassian.com/company/careers", "jobs.netflix.net", "careers.adobe.com",
        "careers.cisco.com", "jobs.apple.com",
    )
    ats_urls: list[str] = []
    clean_opts: list[dict[str, Any]] = []
    for opt in apply_options or []:
        link = str(opt.get("link") or "").strip()
        if not link or is_bad_apply_domain(link, cfg=cfg):
            continue
        clean_opts.append(opt)
        if any(h in link.lower() for h in ("greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com", "workable.com", "recruitee.com")):
            ats_urls.append(link)

    for opt in clean_opts:
        if opt.get("is_direct") is True:
            return str(opt["link"]).strip(), "direct_ats", ats_urls
    for opt in clean_opts:
        link = str(opt["link"]).strip()
        if any(h in link.lower() for h in direct_hints):
            return link, "direct_ats", ats_urls
    for opt in clean_opts:
        link = str(opt["link"]).strip()
        if any(b in link.lower() for b in ("linkedin.com", "instahyre.com", "naukri.com", "wellfound.com", "cutshort.io")):
            return link, "board", ats_urls
    if clean_opts:
        return str(clean_opts[0]["link"]).strip(), "board", ats_urls
    if fallback and not is_bad_apply_domain(fallback, cfg=cfg):
        return fallback, "aggregator", ats_urls
    return "", "aggregator", ats_urls


def _fetch_jsearch(
    client: httpx.Client,
    q: SavedQuery,
    api_key: str,
    session: Session | None = None,
    *,
    cfg: PersonalConfig | None = None,
    num_pages: int = 1,
) -> list[RawJobPosting]:
    date_posted = cfg.jsearch_date_posted if cfg is not None else ("today" if q.max_age_days <= 1 else ("3days" if q.max_age_days <= 3 else ("week" if q.max_age_days <= 7 else "month")))
    loc_q = q.location.strip()
    if loc_q and ("bengaluru" in loc_q.lower() or "bangalore" in loc_q.lower()) and "or" not in loc_q.lower():
        loc_q = "Bengaluru OR Bangalore"
    # JSearch /search-v2 treats literal boolean "OR" inconsistently; simplify for clean hits.
    clean_q = re.sub(r"\s+OR\s+", " ", q.query.strip(), flags=re.I)
    clean_loc = re.sub(r"\s+OR\s+Bangalore", "", loc_q, flags=re.I).strip()
    full_query = clean_q if ("bengaluru" in clean_q.lower() or "bangalore" in clean_q.lower() or "india" in clean_q.lower()) else f"{clean_q} in {clean_loc}"
    params: dict[str, str] = {
        "query": full_query,
        "country": "in",
        "employment_types": "FULLTIME",
        "num_pages": str(max(1, min(3, int(num_pages)))),
        "date_posted": date_posted,
    }
    if cfg is not None and cfg.jsearch_exclude_publishers:
        params["exclude_job_publishers"] = ",".join(cfg.jsearch_exclude_publishers)
    if "remote" in full_query.lower():
        params["work_from_home"] = "true"
    resp = http_request_with_retry(
        client,
        "GET",
        "https://jsearch.p.rapidapi.com/search-v2",
        headers={"X-RapidAPI-Key": api_key, "X-RapidAPI-Host": "jsearch.p.rapidapi.com"},
        params=params,
        max_retries=2,
        base_backoff=1.5,
        source_name="jsearch",
    )
    _record_jsearch_headers(resp, session=session)
    resp.raise_for_status()
    payload = resp.json().get("data") or {}
    rows = payload.get("jobs") if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
    postings: list[RawJobPosting] = []
    for item in rows or []:
        apply_options = list(item.get("apply_options") or [])
        raw_apply = (item.get("job_apply_link") or "").strip()
        if raw_apply and not any(str(o.get("link") or "").strip() == raw_apply for o in apply_options):
            apply_options = [{"link": raw_apply, "title": str(item.get("job_publisher") or ""), "is_direct": bool(item.get("job_apply_is_direct"))}] + apply_options
        apply_url, kind, discovered_ats_urls = _pick_jsearch_apply_link(apply_options, item.get("job_google_link") or "", cfg=cfg)
        if not apply_url:
            continue
        if session is not None and discovered_ats_urls:
            try:
                for au in discovered_ats_urls[:3]:
                    notify_discovered_ats_url(session, au, str(item.get("employer_name") or ""))
            except Exception:
                pass
        loc = (item.get("job_location") or "").strip() or ", ".join(
            p for p in (item.get("job_city"), item.get("job_state"), item.get("job_country")) if p
        )
        jd = (item.get("job_description") or "").strip()
        salary = str(item.get("job_salary_string") or "").strip()
        if not salary and (item.get("job_min_salary") or item.get("job_max_salary")):
            salary = f"{item.get('job_salary_currency', '')} {item.get('job_min_salary', '')}-{item.get('job_max_salary', '')}".strip()
        posted_dt = _parse_iso_dt(item.get("job_posted_at_datetime_utc")) or _parse_relative_age(str(item.get("job_posted_at") or ""))
        postings.append(RawJobPosting(
            source_name="jsearch",
            external_id=str(item.get("job_id") or ""),
            company_name=(item.get("employer_name") or "Unknown").strip(),
            title=(item.get("job_title") or "").strip(),
            location=loc,
            work_mode="remote" if item.get("job_is_remote") else infer_work_mode(loc, jd),
            apply_url=apply_url,
            source_url=(item.get("job_google_link") or apply_url),
            salary_text=salary,
            jd_raw=jd,
            ats_type=detect_ats_type(apply_url),
            date_posted=posted_dt,
            primary_apply_kind=kind,
        ))
    return postings


def run_jsearch_auto_paced(
    session: Session,
    profile: Profile | None = None,
    *,
    cfg: PersonalConfig | None = None,
    client_override: httpx.Client | None = None,
) -> dict[str, Any]:
    """Run rotated additive JSearch queries strictly within the calendar auto-pacing budget."""
    pcfg = cfg if cfg is not None else get_personal_config(session)
    api_key = os.getenv("JSEARCH_RAPIDAPI_KEY", "").strip()
    if not api_key or not pcfg.jsearch_enabled:
        return {"skipped": True, "reason": "disabled or key missing", "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "queries_run": 0, "credits_planned": 0}
    cd = is_domain_in_cooldown(session, "jsearch.p.rapidapi.com")
    if cd:
        return {"skipped": True, "reason": f"cooldown until {cd.cooldown_until.isoformat()}", "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "queries_run": 0, "credits_planned": 0}

    budget_info = compute_jsearch_budget(session, cfg=pcfg)
    budget = int(budget_info["next_sync_budget"])
    if budget <= 0:
        return {"skipped": True, "reason": f"budget=0 ({budget_info['remaining']} remaining, reserve={budget_info['reserve_buffer']})", "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "queries_run": 0, "credits_planned": 0}

    pool: list[str] = []
    core = list(pcfg.jsearch_queries or [])
    targets = list(pcfg.jsearch_target_company_queries or [])
    # Interleave core + target-company queries so every sync gets fresh coverage of both!
    for i in range(max(len(core), len(targets))):
        if i < len(core):
            pool.append(core[i])
        if i < len(targets):
            pool.append(targets[i])
    if not pool:
        return {"skipped": True, "reason": "no JSearch queries configured", "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "queries_run": 0, "credits_planned": 0}

    num_pages = int(budget_info["num_pages"])
    max_queries = min(len(pool), max(1, budget // num_pages), 6 if not budget_info["surplus_mode"] else len(pool))
    cursor = int(get_setting(session, "jsearch_query_cursor", 0) or 0) % len(pool)
    chosen = [pool[(cursor + i) % len(pool)] for i in range(max_queries)]
    set_setting(session, "jsearch_query_cursor", (cursor + max_queries) % len(pool))

    total_fetched = total_added = total_merged = total_filtered = 0
    errors: list[str] = []
    collector = RejectionCollector("jsearch", f"auto-paced ({len(chosen)}q × {num_pages}p)")
    t0 = time.monotonic()

    def _exec(client: httpx.Client) -> None:
        nonlocal total_fetched, total_added, total_merged, total_filtered
        for q_text in chosen:
            dummy_q = SavedQuery(provider="jsearch", query=q_text, location="Bengaluru, India", max_age_days=3)
            try:
                postings = _fetch_jsearch(client, dummy_q, api_key, session=session, cfg=pcfg, num_pages=num_pages)
                stats = ingest_postings(session, postings, profile=profile, source_label="jsearch", collector=collector)
                total_fetched += len(postings)
                total_added += stats["added"]
                total_merged += stats["merged"]
                total_filtered += stats["filtered_out"]
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                if code in (429, 403):
                    trip_domain_cooldown(session, "jsearch.p.rapidapi.com", status_code=code, hours=6, reason=f"HTTP {code}")
                    errors.append(f"HTTP {code} on '{q_text}'")
                    break
                errors.append(f"HTTP {code} on '{q_text}'")
            except httpx.RequestError as exc:
                errors.append(f"Network error on '{q_text}': {exc}")

    if client_override is not None:
        _exec(client_override)
    else:
        with httpx.Client(timeout=35.0, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
            _exec(client)

    record_sync_run(
        session,
        source_name="jsearch",
        company_name=f"auto-paced ({len(chosen)}q × {num_pages}p)",
        status="partial" if errors else "ok",
        fetched=total_fetched,
        added=total_added,
        merged=total_merged,
        filtered=total_filtered,
        duration_ms=int((time.monotonic() - t0) * 1000),
        error="; ".join(errors[:3]),
        rejection_counts=collector.counts,
        rejection_samples=collector.samples,
    )
    return {
        "skipped": False,
        "queries_run": len(chosen),
        "queries": chosen,
        "num_pages": num_pages,
        "surplus_mode": budget_info["surplus_mode"],
        "credits_planned": len(chosen) * num_pages,
        "fetched": total_fetched,
        "added": total_added,
        "merged": total_merged,
        "filtered_out": total_filtered,
        "errors": errors,
    }


def _matches_gcc_host(link: str, gcc_hosts: tuple[str, ...], *, broad_roots: set[str]) -> bool:
    parts = urlsplit(link)
    host = (parts.hostname or "").rstrip(".").lower()
    path = (parts.path or "").lower()
    if not host:
        return False
    for entry in gcc_hosts:
        ent = entry.strip().lower()
        if "/" in ent:
            ent_host, ent_path = ent.split("/", 1)
            ent_path = "/" + ent_path
            if (host == ent_host or host.endswith(f".{ent_host}")) and path.startswith(ent_path):
                return True
        elif host == ent or host.endswith(f".{ent}"):
            if ent in broad_roots:
                if (
                    host.startswith("careers.")
                    or host.startswith("jobs.")
                    or "/careers" in path
                    or "/job/" in path
                    or "/jobs/" in path
                ):
                    return True
            else:
                return True
    return False


def _matches_company_pattern(link: str, pat: str) -> bool:
    parts = urlsplit(link)
    host = (parts.hostname or "").rstrip(".").lower()
    path = (parts.path or "").lower()
    p = pat.strip().lower()
    if not host or not p:
        return False
    if "/" in p:
        p_host, p_path = p.split("/", 1)
        return (host == p_host or host.endswith(f".{p_host}")) and path.startswith("/" + p_path)
    if "." in p and not p.endswith(".") and not re.search(r"\.wd\d+$", p):
        return host == p or host.endswith(f".{p}")
    return p in host


def _fetch_serpapi_workday(
    client: httpx.Client, q: SavedQuery, api_key: str, collector: RejectionCollector | None = None
) -> list[RawJobPosting]:
    """Query Google's indexed Workday & official GCC portals via SerpApi engine=google (zero 429s)."""
    tbs = "qdr:d" if q.max_age_days <= 1 else ("qdr:w" if q.max_age_days <= 7 else ("qdr:m" if q.max_age_days <= 31 else "qdr:y"))
    params = {
        "engine": "google",
        "q": q.query.strip(),
        "gl": "in",
        "hl": "en",
        "num": 20,
        "tbs": tbs,
        "api_key": api_key,
    }
    resp = http_request_with_retry(
        client, "GET", "https://serpapi.com/search.json", params=params, max_retries=1, base_backoff=1.5, source_name="serpapi_workday"
    )
    resp.raise_for_status()
    rows = resp.json().get("organic_results") or []
    gcc_hosts = (
        "myworkdayjobs.com",
        "amazon.jobs",
        "oraclecloud.com",
        "careers.microsoft.com",
        "careers.google.com",
        "careers.adobe.com",
        "careers.cisco.com",
        "jobs.apple.com",
        "aboutwayfair.com",
        "uber.com/careers",
        "higher.gs.com",
        "motorolasolutions.com",
        "ibm.com",
        "jobs.bt.com",
        "akamai.com",
        "careers.walmart.com",
        "google.com/about/careers",
        "jobs.ecolab.com",
        "careers.siemens-healthineers.com",
        "juspay.io",
    )
    host_to_company = (
        ("postman.wd108", "Postman"),
        ("thomsonreuters.wd5", "Thomson Reuters"),
        ("elevancehealth.wd1", "Elevance Health"),
        ("lseg.wd3", "LSEG"),
        ("browserstack.wd3", "BrowserStack"),
        ("firstam.wd1", "First American"),
        ("ghr.wd1", "GHR"),
        ("mckesson.wd3", "McKesson"),
        ("veralto.wd1", "Veralto"),
        ("juspay.io", "Juspay"),
        ("amazon.jobs", "Amazon"),
        ("jpmc", "JPMorgan Chase"),
        ("oraclecloud.com", "Oracle Cloud GCC"),
        ("careers.microsoft.com", "Microsoft"),
        ("careers.google.com", "Google"),
        ("careers.adobe.com", "Adobe"),
        ("careers.cisco.com", "Cisco"),
        ("jobs.apple.com", "Apple"),
        ("aboutwayfair.com", "Wayfair"),
        ("uber.com", "Uber"),
        ("crowdstrike", "CrowdStrike"),
        ("higher.gs.com", "Goldman Sachs"),
        ("motorolasolutions.com", "Motorola Solutions"),
        ("ibm.com", "IBM"),
        ("jobs.bt.com", "BT Group"),
        ("akamai.com", "Akamai Technologies"),
        ("careers.walmart.com", "Walmart"),
        ("google.com/about/careers", "Google"),
        ("jobs.ecolab.com", "Ecolab"),
        ("careers.siemens-healthineers.com", "Siemens Healthineers"),
        ("expedia", "Expedia"),
        ("miqdigital", "MiQ"),
        ("amadeus", "Amadeus"),
        ("zeissgroup", "Carl Zeiss"),
        # BLR corridor audit v6 Workday X-Ray tenants (registered disabled by default)
        ("guidewire", "Guidewire Software"),
        ("clearwateranalytics", "Enfusion (Clearwater Analytics)"),
        ("csgi.", "CSG Systems International"),
        ("jda.wd5", "Blue Yonder"),
        ("manh.wd5", "Manhattan Associates"),
        ("sabre.wd1", "Sabre Travel Technologies"),
        ("firstadvantage", "First Advantage"),
        ("aig.wd1", "AIG India"),
        ("groupon.wd5", "Groupon India"),
        ("mavenir", "Mavenir"),
        ("ag.wd3", "Airbus India"),
        ("netscout", "NETSCOUT Systems"),
        ("dover.wd103", "Dover India"),
        ("elanco", "Elanco India"),
        ("remitly", "Remitly"),
        ("blackline", "BlackLine"),
        ("cba.wd3", "Commonwealth Bank (CBA India)"),
        ("blackstone", "Blackstone"),
        ("maersk.wd3", "A.P. Moller - Maersk"),
        ("mufgub", "MUFG Global Services"),
        ("ntrs.wd1", "Northern Trust"),
        ("diageo.wd3", "Diageo India"),
        ("gianteagle", "Giant Eagle"),
        ("globalfoundries", "GlobalFoundries"),
        ("nxp.", "NXP Semiconductors"),
        ("rollsroyce", "Rolls-Royce"),
        ("abercrombie", "Abercrombie & Fitch"),
        ("wmg.wd1", "Warner Music Group"),
        ("spgi.wd5", "S&P Global"),
        ("fico.wd1", "FICO"),
        ("fis.wd5", "FIS"),
        ("3m.wd1", "3M India"),
        ("epicorsoftware", "Epicor Software"),
    )
    broad_root_domains = {"ibm.com", "akamai.com", "motorolasolutions.com", "juspay.io"}
    postings: list[RawJobPosting] = []
    for item in rows:
        link = (item.get("link") or "").strip()
        low_link = link.lower()
        if not link or is_bad_apply_domain(link) or not _matches_gcc_host(link, gcc_hosts, broad_roots=broad_root_domains):
            continue
        # Only keep specific job posting pages (skip generic search roots)
        if not any(tok in low_link for tok in ("/job/", "/jobs/", "/jobdetail", "/details/", "/requisition")):
            continue
        host = (urlsplit(link).hostname or "").rstrip(".").lower()
        tenant = ""
        for pat, name in host_to_company:
            if _matches_company_pattern(link, pat):
                tenant = name
                break
        if not tenant:
            tenant = host.split(".")[0].replace("-", " ").title() if host else "Unknown"
        raw_title = (item.get("title") or "").strip()
        clean_title = re.sub(r"\s*[-|–]\s*(workday|careers?|myworkdayjobs.*|job details|amazon\.jobs|microsoft careers|google careers)$", "", raw_title, flags=re.I).strip()
        clean_title = re.sub(rf"\s+at\s+{re.escape(tenant)}.*$", "", clean_title, flags=re.I).strip()
        final_title = clean_title or raw_title
        if not matches_eng_title(final_title):
            if collector:
                collector.add("title_miss", company_name=tenant, url=link, title_raw=final_title, location_raw="")
            continue
        if is_hard_mismatch_title(final_title)[0]:
            if collector:
                collector.add("hard_mismatch_title", company_name=tenant, url=link, title_raw=final_title, location_raw="")
            continue
        snippet = (item.get("snippet") or "").strip()
        loc_blob = f"{clean_title} {snippet} {link}"
        loc_ok, loc_conf = evaluate_location_match(loc_blob, snippet)
        loc = "Bengaluru, India" if loc_conf == "exact" else (loc_blob[:80] if loc_ok else "")
        if not loc_ok:
            if collector:
                collector.add("not_blr", company_name=tenant, url=link, title_raw=final_title, location_raw=loc_blob[:120])
            continue
        posted_dt = _parse_relative_age(str(item.get("date") or ""))
        postings.append(RawJobPosting(
            source_name="serpapi_workday",
            external_id="",
            company_name=tenant,
            title=clean_title or raw_title,
            location=loc,
            work_mode=infer_work_mode(loc, snippet),
            apply_url=link,
            source_url=link,
            salary_text="",
            jd_raw=snippet,
            ats_type="workday" if "myworkdayjobs.com" in low_link else detect_ats_type(link),
            date_posted=posted_dt,
            primary_apply_kind="direct_ats",
            location_confidence=loc_conf if loc_conf in {"exact", "review"} else "",
        ))
    return postings


def run_saved_query(
    session: Session,
    q: SavedQuery,
    profile: Profile | None = None,
    *,
    cfg: PersonalConfig | None = None,
) -> dict[str, Any]:
    pcfg = cfg if cfg is not None else get_personal_config(session)
    t0 = time.monotonic()
    provider_hosts = {
        "serpapi_gjobs": "serpapi.com",
        "serpapi_workday": "serpapi.com",
        "jsearch": "jsearch.p.rapidapi.com",
    }
    host = provider_hosts.get(q.provider, q.provider)
    cd = is_domain_in_cooldown(session, host)
    if cd:
        msg = f"{host} is in cooldown until {cd.cooldown_until.isoformat()} ({cd.reason})."
        record_sync_run(session, source_name=q.provider, company_name=q.query, status="cooldown", error=msg)
        return {"query_id": q.id, "provider": q.provider, "query": q.query, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "error": msg}

    collector = RejectionCollector(q.provider, q.query[:80])
    req_timeout = 35.0 if q.provider in {"serpapi_gjobs", "serpapi_workday"} else 45.0
    try:
        with httpx.Client(timeout=req_timeout, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
            if q.provider == "serpapi_gjobs":
                key = os.getenv("SERPAPI_API_KEY", "").strip()
                if not key:
                    return {"query_id": q.id, "provider": q.provider, "query": q.query, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "error": "SERPAPI_API_KEY not configured in backend/.env."}
                postings = _fetch_serpapi(client, q, key)
            elif q.provider == "serpapi_workday":
                key = os.getenv("SERPAPI_API_KEY", "").strip()
                if not key:
                    return {"query_id": q.id, "provider": q.provider, "query": q.query, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "error": "SERPAPI_API_KEY not configured in backend/.env."}
                postings = _fetch_serpapi_workday(client, q, key, collector=collector)
            elif q.provider == "jsearch":
                key = os.getenv("JSEARCH_RAPIDAPI_KEY", "").strip()
                if not key:
                    return {"query_id": q.id, "provider": q.provider, "query": q.query, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "error": "JSEARCH_RAPIDAPI_KEY not configured in backend/.env."}
                postings = _fetch_jsearch(client, q, key, session=session, cfg=pcfg)
            else:
                return {"query_id": q.id, "provider": q.provider, "query": q.query, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "error": f"Unknown provider '{q.provider}'."}
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code in (429, 403):
            trip_domain_cooldown(session, host, status_code=code, hours=6, reason=f"HTTP {code}")
        msg = f"{q.provider} returned HTTP {code}."
        record_sync_run(
            session, source_name=q.provider, company_name=q.query,
            status="rate_limited" if code == 429 else "error",
            duration_ms=int((time.monotonic() - t0) * 1000), error=msg,
        )
        return {"query_id": q.id, "provider": q.provider, "query": q.query, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "error": msg}
    except httpx.RequestError as exc:
        msg = f"Network error reaching {q.provider}: {exc}"
        record_sync_run(
            session, source_name=q.provider, company_name=q.query,
            status="error", duration_ms=int((time.monotonic() - t0) * 1000), error=msg,
        )
        return {"query_id": q.id, "provider": q.provider, "query": q.query, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "error": msg}

    stats = ingest_postings(session, postings, profile=profile, source_label=q.provider, collector=collector)
    q.last_run_at = utcnow()
    session.add(q)
    session.commit()
    record_sync_run(
        session,
        source_name=q.provider,
        company_name=q.query,
        status="ok",
        fetched=len(postings),
        added=stats["added"],
        merged=stats["merged"],
        filtered=stats["filtered_out"],
        duration_ms=int((time.monotonic() - t0) * 1000),
        rejection_counts=collector.counts,
        rejection_samples=collector.samples,
    )
    return {
        "query_id": q.id,
        "provider": q.provider,
        "query": q.query,
        "fetched": len(postings),
        "added": stats["added"],
        "merged": stats["merged"],
        "filtered_out": stats["filtered_out"],
        "error": None,
    }


def fetch_saved_query_batch(
    q_snap: dict[str, Any],
    *,
    cooldown_map: dict[str, str],
    cfg: PersonalConfig,
) -> dict[str, Any]:
    """Pure-network fetch for ONE SavedQuery (ZERO DB session access — safe in worker threads!)."""
    t0 = time.monotonic()
    provider = q_snap["provider"]
    query_text = q_snap["query"]
    location = q_snap.get("location") or "Bengaluru, India"
    max_age_days = int(q_snap.get("max_age_days") or 14)
    qid = q_snap["id"]
    dummy_q = SavedQuery(id=qid, provider=provider, query=query_text, location=location, max_age_days=max_age_days)
    provider_hosts = {
        "serpapi_gjobs": "serpapi.com",
        "serpapi_workday": "serpapi.com",
        "jsearch": "jsearch.p.rapidapi.com",
    }
    host = provider_hosts.get(provider, provider)
    collector = RejectionCollector(provider, query_text[:80])
    batch: dict[str, Any] = {
        "query_id": qid,
        "provider": provider,
        "query": query_text,
        "location": location,
        "host": host,
        "status": "ok",
        "postings": [],
        "collector": collector,
        "duration_ms": 0,
        "error": None,
        "cooldown_code": None,
    }
    cd_msg = cooldown_map.get(host.lower())
    if cd_msg:
        batch["status"] = "cooldown"
        batch["error"] = cd_msg
        return batch

    req_timeout = 35.0 if provider in {"serpapi_gjobs", "serpapi_workday"} else 45.0
    try:
        with httpx.Client(timeout=req_timeout, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
            if provider == "serpapi_gjobs":
                key = os.getenv("SERPAPI_API_KEY", "").strip()
                if not key:
                    batch["status"] = "error"
                    batch["error"] = "SERPAPI_API_KEY not configured in backend/.env."
                else:
                    batch["postings"] = _fetch_serpapi(client, dummy_q, key)
            elif provider == "serpapi_workday":
                key = os.getenv("SERPAPI_API_KEY", "").strip()
                if not key:
                    batch["status"] = "error"
                    batch["error"] = "SERPAPI_API_KEY not configured in backend/.env."
                else:
                    batch["postings"] = _fetch_serpapi_workday(client, dummy_q, key, collector=collector)
            elif provider == "jsearch":
                key = os.getenv("JSEARCH_RAPIDAPI_KEY", "").strip()
                if not key:
                    batch["status"] = "error"
                    batch["error"] = "JSEARCH_RAPIDAPI_KEY not configured in backend/.env."
                else:
                    batch["postings"] = _fetch_jsearch(client, dummy_q, key, session=None, cfg=cfg)
            else:
                batch["status"] = "error"
                batch["error"] = f"Unknown provider '{provider}'."
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        batch["status"] = "rate_limited" if code == 429 else "error"
        batch["error"] = f"{provider} returned HTTP {code}."
        if code in (429, 403):
            batch["cooldown_code"] = code
    except httpx.RequestError as exc:
        batch["status"] = "error"
        batch["error"] = f"Network error reaching {provider}: {exc}"
    batch["duration_ms"] = int((time.monotonic() - t0) * 1000)
    return batch


def apply_saved_query_batch(
    session: Session,
    q: SavedQuery | None,
    batch: dict[str, Any],
    *,
    profile: Profile | None,
) -> dict[str, Any]:
    """Single serialized SQLite writer transaction for ONE fetched SavedQuery batch."""
    provider = batch["provider"]
    query_text = batch["query"]
    qid = batch["query_id"]
    collector: RejectionCollector = batch.get("collector") or RejectionCollector(provider, query_text[:80])
    st = batch.get("status", "ok")

    if st == "cooldown":
        record_sync_run(session, source_name=provider, company_name=query_text, status="cooldown", error=batch.get("error") or "")
        return {"query_id": qid, "provider": provider, "query": query_text, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "error": batch.get("error"), "duration_ms": int(batch.get("duration_ms") or 0)}

    if st != "ok":
        if batch.get("cooldown_code") in (429, 403):
            trip_domain_cooldown(session, batch["host"], status_code=int(batch["cooldown_code"]), hours=6, reason=f"HTTP {batch['cooldown_code']}")
        record_sync_run(
            session,
            source_name=provider,
            company_name=query_text,
            status="rate_limited" if st == "rate_limited" else "error",
            duration_ms=int(batch.get("duration_ms") or 0),
            error=batch.get("error") or "",
        )
        return {"query_id": qid, "provider": provider, "query": query_text, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "error": batch.get("error"), "duration_ms": int(batch.get("duration_ms") or 0)}

    postings = batch.get("postings") or []
    stats = ingest_postings(session, postings, profile=profile, source_label=provider, collector=collector)
    if q is not None:
        q.last_run_at = utcnow()
        session.add(q)
        session.commit()
    record_sync_run(
        session,
        source_name=provider,
        company_name=query_text,
        status="ok",
        fetched=len(postings),
        added=stats["added"],
        merged=stats["merged"],
        filtered=stats["filtered_out"],
        duration_ms=int(batch.get("duration_ms") or 0),
        rejection_counts=collector.counts,
        rejection_samples=collector.samples,
    )
    return {
        "query_id": qid,
        "provider": provider,
        "query": query_text,
        "fetched": len(postings),
        "added": stats["added"],
        "merged": stats["merged"],
        "filtered_out": stats["filtered_out"],
        "error": None,
        "duration_ms": int(batch.get("duration_ms") or 0),
    }


def plan_jsearch_auto_paced(session: Session, *, cfg: PersonalConfig) -> dict[str, Any]:
    """Snapshot JSearch rotation & budget upfront on the main thread before concurrent fetching."""
    api_key = os.getenv("JSEARCH_RAPIDAPI_KEY", "").strip()
    if not api_key or not cfg.jsearch_enabled:
        return {"skipped": True, "reason": "disabled or key missing"}
    cd = is_domain_in_cooldown(session, "jsearch.p.rapidapi.com")
    if cd:
        return {"skipped": True, "reason": f"cooldown until {cd.cooldown_until.isoformat()}"}
    budget_info = compute_jsearch_budget(session, cfg=cfg)
    budget = int(budget_info["next_sync_budget"])
    if budget <= 0:
        return {"skipped": True, "reason": f"budget=0 ({budget_info['remaining']} remaining, reserve={budget_info['reserve_buffer']})"}
    pool: list[str] = []
    core = list(cfg.jsearch_queries or [])
    targets = list(cfg.jsearch_target_company_queries or [])
    for i in range(max(len(core), len(targets))):
        if i < len(core):
            pool.append(core[i])
        if i < len(targets):
            pool.append(targets[i])
    if not pool:
        return {"skipped": True, "reason": "no JSearch queries configured"}
    num_pages = int(budget_info["num_pages"])
    max_queries = min(len(pool), max(1, budget // num_pages), 6 if not budget_info["surplus_mode"] else len(pool))
    cursor = int(get_setting(session, "jsearch_query_cursor", 0) or 0) % len(pool)
    chosen = [pool[(cursor + i) % len(pool)] for i in range(max_queries)]
    set_setting(session, "jsearch_query_cursor", (cursor + max_queries) % len(pool))
    return {
        "skipped": False,
        "api_key": api_key,
        "chosen": chosen,
        "num_pages": num_pages,
        "surplus_mode": bool(budget_info["surplus_mode"]),
        "credits_planned": len(chosen) * num_pages,
    }


def fetch_jsearch_auto_paced_batch(plan: dict[str, Any], *, cfg: PersonalConfig) -> dict[str, Any]:
    """Pure-network fetch for planned auto-paced JSearch queries (ZERO DB session access)."""
    t0 = time.monotonic()
    if plan.get("skipped"):
        return {**plan, "postings": [], "errors": [], "cooldown_code": None, "duration_ms": 0}
    chosen: list[str] = plan["chosen"]
    num_pages = int(plan["num_pages"])
    api_key = plan["api_key"]
    postings: list[RawJobPosting] = []
    errors: list[str] = []
    cooldown_code: int | None = None
    with httpx.Client(timeout=35.0, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
        for q_text in chosen:
            dummy_q = SavedQuery(provider="jsearch", query=q_text, location="Bengaluru, India", max_age_days=3)
            try:
                postings.extend(_fetch_jsearch(client, dummy_q, api_key, session=None, cfg=cfg, num_pages=num_pages))
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                errors.append(f"HTTP {code} on '{q_text}'")
                if code in (429, 403):
                    cooldown_code = code
                    break
            except httpx.RequestError as exc:
                errors.append(f"Network error on '{q_text}': {exc}")
    return {
        "skipped": False,
        "queries_run": len(chosen),
        "queries": chosen,
        "num_pages": num_pages,
        "surplus_mode": bool(plan["surplus_mode"]),
        "credits_planned": int(plan["credits_planned"]),
        "postings": postings,
        "errors": errors,
        "cooldown_code": cooldown_code,
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }


def apply_jsearch_auto_paced_batch(
    session: Session,
    batch: dict[str, Any],
    *,
    profile: Profile | None,
) -> dict[str, Any]:
    """Single serialized SQLite writer transaction for auto-paced JSearch results + quota header persistence."""
    if batch.get("skipped"):
        return {"skipped": True, "reason": batch.get("reason", ""), "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "queries_run": 0, "credits_planned": 0, "errors": []}
    with _JSEARCH_QUOTA_LOCK:
        js_snap = dict(_JSEARCH_QUOTA_CACHE)
    if js_snap.get("used") is not None and js_snap.get("remaining") is not None:
        save_jsearch_quota(
            session,
            used=int(js_snap["used"]),
            limit=int(js_snap["limit"] or 200),
            remaining=int(js_snap["remaining"]),
            reset_at=js_snap.get("reset_at"),
            reset_seconds=js_snap.get("reset_seconds"),
        )
    if batch.get("cooldown_code") in (429, 403):
        trip_domain_cooldown(session, "jsearch.p.rapidapi.com", status_code=int(batch["cooldown_code"]), hours=6, reason=f"HTTP {batch['cooldown_code']}")
    postings: list[RawJobPosting] = batch.get("postings") or []
    collector = RejectionCollector("jsearch", f"auto-paced ({batch.get('queries_run', 0)}q × {batch.get('num_pages', 1)}p)")
    stats = ingest_postings(session, postings, profile=profile, source_label="jsearch", collector=collector)
    errors = list(batch.get("errors") or [])
    record_sync_run(
        session,
        source_name="jsearch",
        company_name=f"auto-paced ({batch.get('queries_run', 0)}q × {batch.get('num_pages', 1)}p)",
        status="partial" if errors else "ok",
        fetched=len(postings),
        added=stats["added"],
        merged=stats["merged"],
        filtered=stats["filtered_out"],
        duration_ms=int(batch.get("duration_ms") or 0),
        error="; ".join(errors[:3]),
        rejection_counts=collector.counts,
        rejection_samples=collector.samples,
    )
    return {
        "skipped": False,
        "queries_run": batch.get("queries_run", 0),
        "queries": batch.get("queries", []),
        "num_pages": batch.get("num_pages", 1),
        "surplus_mode": batch.get("surplus_mode", False),
        "credits_planned": batch.get("credits_planned", 0),
        "fetched": len(postings),
        "added": stats["added"],
        "merged": stats["merged"],
        "filtered_out": stats["filtered_out"],
        "errors": errors,
        "duration_ms": int(batch.get("duration_ms") or 0),
    }
