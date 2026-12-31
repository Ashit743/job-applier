"""Backend pipeline: turn thin Gmail/board alert stubs into watchlisted official ATS boards & full verified JDs.

Flow (zero LinkedIn/Naukri scraping, zero Workday 429 polling):
  1. Filter FIRST: canonicalize company name, classify company (skip 'service' / blocked!).
  2. Discover official ATS: reuse existing watchlisted board/enterprise portal OR politely probe
     public unauthenticated ATS APIs (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee, Rippling).
     If verified GCC / established_product has >=1 real BLR eng role -> auto-add to Company watchlist!
  3. Match specific alert job on the official career portal -> upgrade stub apply_url, full jd_raw,
     date_posted, work_mode, primary_apply_kind='direct_ats', attach JobSource, and re-score!
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
import json
import logging
import re
import threading
from typing import Any

import httpx
from sqlmodel import Session, select

from ..models import Application, Company, Job, JobSource, Profile, TimelineEvent, utcnow
from .app_config import get_personal_config, get_setting, set_setting
from .ats_discovery import detect_ats_from_html
from .ats_sync import PUBLIC_SYNC_ATS, _fetch_ashby, _fetch_greenhouse, _fetch_lever, _fetch_recruitee, _fetch_smartrecruiters, _fetch_workable, validate_board_slug
from .http_utils import safe_http_get
from .auto_discovery import BAD_ATS_SLUGS, _board_url, _has_blr_backend_role
from .classifier import classify_company
from .company_catalog import record_detected_company, refresh_company_catalog_cache
from .company_intel import build_job_enrichment, canonicalize_company_name, compute_jd_fingerprint, infer_company_domain
from .enterprise_sync import get_enterprise_portals
from .ingestion import _attach_job_source
from .scoring import evaluate_location_match, matches_eng_title, score_job

logger = logging.getLogger(__name__)

_NEG_PROBE_CACHE_KEY = "ats_negative_probe_cache"
_NEG_PROBE_TTL_DAYS = 14
_TOKEN_STOP = {"the", "and", "for", "with", "india", "ind", "bengaluru", "bangalore", "blr", "hybrid", "remote", "onsite", "role", "job", "at", "in", "of", "a", "an"}
_LEVEL_DIGITS = {"1", "2", "3", "4", "5", "6"}
_SENIOR_HIGH = {"staff", "principal", "lead", "architect", "director", "vp", "manager", "head"}
_SYNONYMS = {
    "sde": "software",
    "swe": "software",
    "dev": "developer",
    "development": "developer",
    "engr": "engineer",
    "be": "backend",
    "fe": "frontend",
    "fs": "fullstack",
    "sr": "senior",
    "i": "1",
    "ii": "2",
    "iii": "3",
    "iv": "4",
}


def _clean_title_for_match(title: str) -> str:
    t = (title or "").lower()
    # Strip parenthetical stack tags & trailing location suffixes
    t = re.sub(r"\([^)]*\)", " ", t)
    t = re.sub(r"\b(?:bengaluru|bangalore|blr|india|karnataka|hybrid|remote|onsite|on-site)\b", " ", t)
    t = t.replace("node.js", "nodejs").replace("next.js", "nextjs").replace("full-stack", "fullstack").replace("full stack", "fullstack").replace("back-end", "backend").replace("back end", "backend")
    t = re.sub(r"\bsde\s*[-–]?\s*([1-4]|ii|iii|iv)\b", lambda m: f"software engineer {m.group(1)}", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _title_tokens(title: str) -> set[str]:
    norm = _clean_title_for_match(title)
    toks = []
    for raw_t in norm.split():
        t = _SYNONYMS.get(raw_t, raw_t)
        if t in _TOKEN_STOP:
            continue
        toks.append(t)
    return set(toks)


def title_match_score(alert_title: str, official_title: str) -> float:
    ta = _title_tokens(alert_title)
    to = _title_tokens(official_title)
    if not ta or not to:
        return 0.0
    # Strict seniority guard: level II never matches III/IV/Staff/Principal/Lead!
    la = ta & _LEVEL_DIGITS
    lo = to & _LEVEL_DIGITS
    if la and lo and la.isdisjoint(lo):
        return 0.0
    if "2" in la and (to & _SENIOR_HIGH):
        return 0.0
    if "2" in lo and (ta & _SENIOR_HIGH):
        return 0.0
    if ("senior" in ta) != ("senior" in to) and (la or lo):
        # Allow Senior Software Engineer vs Software Engineer II only if levels match; reject Senior vs plain non-leveled II mismatch
        if "2" in (la | lo) and ("3" in (la | lo) or "staff" in (ta | to)):
            return 0.0
    inter = len(ta & to)
    if inter == 0:
        return 0.0
    jaccard = inter / len(ta | to)
    ca = _clean_title_for_match(alert_title)
    co = _clean_title_for_match(official_title)
    fuzzy = SequenceMatcher(None, ca, co).ratio() if (ca and co) else 0.0
    return round(max(jaccard, 0.55 * jaccard + 0.45 * fuzzy), 4)


def _load_neg_probe_cache(session: Session) -> dict[str, str]:
    raw = get_setting(session, _NEG_PROBE_CACHE_KEY, {})
    return raw if isinstance(raw, dict) else {}


def _is_neg_cached(cache: dict[str, str], canon: str) -> bool:
    iso = cache.get(canon)
    if not iso:
        return False
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        return (utcnow() - dt) < timedelta(days=_NEG_PROBE_TTL_DAYS)
    except ValueError:
        return False


def _mark_neg_cached(session: Session, cache: dict[str, str], canon: str) -> None:
    cache[canon] = utcnow().isoformat()
    set_setting(session, _NEG_PROBE_CACHE_KEY, cache)


def candidate_slugs_for_company(name: str) -> list[str]:
    canon = canonicalize_company_name(name)
    base_clean = re.sub(r"[^a-z0-9 ]+", " ", canon).strip()
    if not base_clean:
        return []
    words = [w for w in base_clean.split() if w]
    compact = "".join(words)
    hyphen = "-".join(words)
    raw_cands = [
        compact,
        hyphen,
        words[0] if len(words[0]) >= 3 else "",
    ]
    base_short = compact if len(words) <= 2 else words[0]
    if len(base_short) >= 3:
        raw_cands.extend([f"{base_short}hq", f"{base_short}labs", f"{base_short}tech", f"{base_short}ai"])
    seen: set[str] = set()
    out: list[str] = []
    for c in raw_cands:
        cl = c.lower().strip("-")
        if cl and len(cl) >= 3 and cl not in seen:
            seen.add(cl)
            out.append(cl)
    return out[:8]


def _company_name_similarity(expected_name: str, candidate_name: str) -> float:
    """Compute canonical similarity between expected company and ATS org/slug name (strict collision guard)."""
    exp_canon = canonicalize_company_name(expected_name or "")
    cand_canon = canonicalize_company_name(candidate_name or "")
    exp_tok = re.sub(r"[^a-z0-9]+", "", exp_canon)
    cand_tok = re.sub(r"[^a-z0-9]+", "", cand_canon)
    if not exp_tok or not cand_tok:
        return 0.0
    if exp_tok == cand_tok:
        return 1.0
    # Strip trailing corporate/board descriptors before substring comparison
    exp_short = re.sub(r"(?:global|solution|solutions|center|centre|india|inc|ltd|limited|llc|corp|pvt|private|jobboard|careers|technologies|technology|software)$", "", exp_tok)
    cand_short = re.sub(r"(?:global|solution|solutions|center|centre|india|inc|ltd|limited|llc|corp|pvt|private|jobboard|careers|technologies|technology|software)$", "", cand_tok)
    exp_short = exp_short or exp_tok
    cand_short = cand_short or cand_tok
    if exp_short == cand_short and len(exp_short) >= 3:
        return 0.95
    # Allow prefix/substring match only when the shorter token is substantive (>=4 chars) and covers >=50% of longer
    shorter, longer = (exp_short, cand_short) if len(exp_short) <= len(cand_short) else (cand_short, exp_short)
    if len(shorter) >= 4 and shorter in longer and (len(shorter) / max(len(longer), 1)) >= 0.45:
        return 0.85
    # First distinctive word equality (e.g. "7-Eleven Global Solution Center" vs "7-Eleven", "MiQ" vs "MiQ Job Board")
    exp_w = [w for w in re.split(r"[^a-z0-9]+", exp_canon) if w and len(w) >= 3]
    cand_w = [w for w in re.split(r"[^a-z0-9]+", cand_canon) if w and len(w) >= 3]
    if exp_w and cand_w and exp_w[0] == cand_w[0] and exp_w[0] not in {"the", "new", "one", "get", "my", "our", "global", "tech", "india"}:
        return 0.82
    return round(SequenceMatcher(None, exp_short, cand_short).ratio(), 4)


def _names_match_strict(expected_name: str, api_org_name: str, slug: str) -> bool:
    """Require strong canonical similarity against ATS returned company/board name (falling back to slug only if API omits name)."""
    if api_org_name and api_org_name.strip():
        return _company_name_similarity(expected_name, api_org_name) >= 0.78
    return _company_name_similarity(expected_name, slug.replace("-", " ").replace("_", " ")) >= 0.78


def _probe_board_with_collision_guard(
    ats: str,
    slug: str,
    company_name: str,
    client: httpx.Client,
    *,
    incoming_title: str = "",
) -> tuple[bool, int, str]:
    """Probe public ATS API (incl. EU Lever, Ashby includeCompensation, Workable, Recruitee) with strict org-name guard."""
    if (ats, slug.lower()) in BAD_ATS_SLUGS or (ats, slug) in BAD_ATS_SLUGS:
        return False, 0, ""
    try:
        slug = validate_board_slug(slug)
    except ValueError:
        return False, 0, ""
    try:
        if ats == "greenhouse":
            r = safe_http_get(
                client,
                f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
                allowed_host="boards-api.greenhouse.io",
                use_retry=True,
                source_name="ats_probe",
            )
            if r.status_code != 200:
                return False, 0, ""
            jobs = r.json().get("jobs") or []
            if not jobs:
                return False, 0, ""
            api_org = ""
            try:
                rb = safe_http_get(
                    client,
                    f"https://boards-api.greenhouse.io/v1/boards/{slug}",
                    allowed_host="boards-api.greenhouse.io",
                    use_retry=True,
                    source_name="ats_probe",
                )
                if rb.status_code == 200:
                    api_org = str((rb.json() or {}).get("name") or "")
            except (httpx.HTTPError, ValueError):
                api_org = ""
            if not _names_match_strict(company_name, api_org, slug):
                return False, 0, ""
            blr_titles = [
                str(j.get("title") or "") for j in jobs
                if evaluate_location_match((j.get("location") or {}).get("name") or "", "")[0] and matches_eng_title(str(j.get("title") or ""))
            ]
            return bool(blr_titles), len(blr_titles), (blr_titles[0] if blr_titles else "")
        if ats in ("lever", "lever_eu"):
            host = "api.eu.lever.co" if ats == "lever_eu" else "api.lever.co"
            r = safe_http_get(
                client,
                f"https://{host}/v0/postings/{slug}?mode=json",
                allowed_host=host,
                use_retry=True,
                source_name="ats_probe",
            )
            if r.status_code != 200 or not isinstance(r.json(), list):
                return False, 0, ""
            jobs = r.json()
            if not jobs:
                return False, 0, ""
            api_org = str((jobs[0].get("company") or "") if isinstance(jobs[0], dict) else "")
            if not _names_match_strict(company_name, api_org, slug):
                return False, 0, ""
            blr_titles = []
            for j in jobs:
                cats = j.get("categories") or {}
                loc = f"{cats.get('location') or ''} {' '.join(str(x) for x in (cats.get('allLocations') or []))}"
                t = str(j.get("text") or "")
                if evaluate_location_match(loc, "")[0] and matches_eng_title(t):
                    blr_titles.append(t)
            return bool(blr_titles), len(blr_titles), (blr_titles[0] if blr_titles else "")
        if ats == "ashby":
            r = safe_http_get(
                client,
                f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true",
                allowed_host="api.ashbyhq.com",
                use_retry=True,
                source_name="ats_probe",
            )
            if r.status_code != 200:
                return False, 0, ""
            data = r.json() or {}
            jobs = data.get("jobs") or []
            if not jobs:
                return False, 0, ""
            api_org = str(data.get("organizationName") or data.get("name") or "")
            if not _names_match_strict(company_name, api_org, slug):
                return False, 0, ""
            blr_titles = [
                str(j.get("title") or "") for j in jobs
                if evaluate_location_match(f"{j.get('location') or ''} {' '.join(str(x.get('location') or '') for x in (j.get('secondaryLocations') or []))}", "")[0]
                and matches_eng_title(str(j.get("title") or ""))
            ]
            return bool(blr_titles), len(blr_titles), (blr_titles[0] if blr_titles else "")
        if ats == "smartrecruiters":
            r = safe_http_get(
                client,
                f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=50",
                allowed_host="api.smartrecruiters.com",
                use_retry=True,
                source_name="ats_probe",
            )
            if r.status_code != 200:
                return False, 0, ""
            jobs = r.json().get("content") or []
            if not jobs:
                return False, 0, ""
            api_org = str(((jobs[0].get("company") or {}).get("name")) or "")
            if not _names_match_strict(company_name, api_org, slug):
                return False, 0, ""
            blr_titles = [
                str(j.get("name") or "") for j in jobs
                if evaluate_location_match(f"{(j.get('location') or {}).get('city') or ''} {(j.get('location') or {}).get('fullLocation') or ''}", "")[0]
                and matches_eng_title(str(j.get("name") or ""))
            ]
            return bool(blr_titles), len(blr_titles), (blr_titles[0] if blr_titles else "")
        if ats == "workable":
            r = safe_http_get(
                client,
                f"https://apply.workable.com/api/v1/widget/accounts/{slug}",
                allowed_host="apply.workable.com",
                use_retry=True,
                source_name="ats_probe",
            )
            if r.status_code != 200:
                return False, 0, ""
            data = r.json() or {}
            jobs = data.get("jobs") or []
            api_org = str(data.get("name") or "")
            if not _names_match_strict(company_name, api_org, slug):
                return False, 0, ""
            blr_titles = [
                str(j.get("title") or "") for j in jobs
                if evaluate_location_match(f"{j.get('city') or ''} {j.get('state') or ''} {j.get('country') or ''}", "")[0]
                and matches_eng_title(str(j.get("title") or ""))
            ]
            return bool(blr_titles), len(blr_titles), (blr_titles[0] if blr_titles else "")
        if ats == "recruitee":
            recruitee_host = f"{slug}.recruitee.com"
            r = safe_http_get(
                client,
                f"https://{recruitee_host}/api/offers/",
                allowed_host=recruitee_host,
                use_retry=True,
                source_name="ats_probe",
            )
            if r.status_code != 200:
                return False, 0, ""
            jobs = r.json().get("offers") or []
            api_org = str((jobs[0].get("company_name") or "") if jobs else "")
            if not _names_match_strict(company_name, api_org, slug):
                return False, 0, ""
            blr_titles = [
                str(j.get("title") or "") for j in jobs
                if evaluate_location_match(f"{j.get('location') or ''} {j.get('city') or ''}", "")[0]
                and matches_eng_title(str(j.get("title") or ""))
            ]
            return bool(blr_titles), len(blr_titles), (blr_titles[0] if blr_titles else "")
    except (httpx.HTTPError, ValueError):
        return False, 0, ""
    return False, 0, ""


def _probe_public_ats_for_company(
    company_name: str,
    client: httpx.Client,
    *,
    incoming_title: str = "",
) -> tuple[str, str, int, str]:
    """Probe public unauthenticated ATS boards for candidate slugs. Returns (ats, slug, blr_cnt, sample)."""
    for slug in candidate_slugs_for_company(company_name):
        for ats in ("greenhouse", "lever", "lever_eu", "ashby", "smartrecruiters", "workable", "recruitee"):
            ok, blr_cnt, sample = _probe_board_with_collision_guard(
                ats, slug, company_name, client, incoming_title=incoming_title
            )
            if ok and blr_cnt >= 1:
                return ("lever" if ats == "lever_eu" else ats), slug, blr_cnt, sample
    return "", "", 0, ""


def passive_register_ats_board(
    session: Session,
    url: str,
    company_name: str,
    profile: Profile | None = None,
    *,
    api_org_name: str = "",
) -> Company | None:
    """Passively register a discovered public ATS board (with strict company-name vs slug/org collision guard)."""
    ats, slug = detect_ats_from_html("", url or "")
    if ats not in PUBLIC_SYNC_ATS or not slug or (ats, slug.lower()) in BAD_ATS_SLUGS:
        return None
    cname = (company_name or "").strip()
    if not cname or cname.lower() in {"unknown", "unknown company"}:
        cname = slug.replace("-", " ").title()
    else:
        # Never blindly attach a third-party/vendor ATS board (e.g. 7-Eleven -> PentozTechnology)
        if not _names_match_strict(cname, api_org_name, slug):
            logger.warning(
                "Skipped passive ATS registration due to company-name mismatch",
                extra={"source": "passive_ats", "ats": ats, "slug": slug, "company": cname, "api_org": api_org_name},
            )
            return None
    ctype, _ = classify_company(profile, company_name=cname, jd_raw="")
    if ctype == "service":
        return None
    existing = session.exec(
        select(Company).where(Company.ats_type == ats, Company.board_slug == slug)
    ).first()
    if existing:
        return existing
    new_co = Company(
        name=cname[:120],
        ats_type=ats,
        board_slug=slug,
        careers_url=_board_url(ats, slug) or url,
        is_watchlisted=True,
        notes=f"Auto-registered passively from ingested {ats} URL.",
        board_health="new",
        funding_stage=ctype if ctype in {"gcc", "established_product"} else "",
        domain_tag=infer_company_domain(cname),
    )
    session.add(new_co)
    session.flush()
    return new_co


def _fetch_official_rows_for_company(company: Company, client: httpx.Client) -> list[dict[str, Any]]:
    ats = company.ats_type
    slug = company.board_slug
    if not slug or ats not in PUBLIC_SYNC_ATS:
        return []
    try:
        slug = validate_board_slug(slug)
    except ValueError:
        return []
    if ats == "greenhouse":
        return _fetch_greenhouse(client, slug)
    if ats == "lever":
        return _fetch_lever(client, slug)
    if ats == "ashby":
        return _fetch_ashby(client, slug)
    if ats == "smartrecruiters":
        items, _f, _ids = _fetch_smartrecruiters(client, slug, location_keywords=["bengaluru"], title_keywords=[])
        return items
    if ats == "workable":
        return _fetch_workable(client, slug)
    if ats == "recruitee":
        return _fetch_recruitee(client, slug)
    return []


def resolve_alert_jobs(
    session: Session,
    profile: Profile | None,
    *,
    max_jobs: int = 20,
    max_new_probes: int = 12,
    client_override: httpx.Client | None = None,
) -> dict[str, Any]:
    """Filter -> expand ATS watchlist -> match direct official job -> upgrade thin Gmail/board alert stubs."""
    pcfg = get_personal_config(session)
    rows = session.exec(
        select(Job).where(Job.is_active == True, Job.source == "gmail_alert", Job.status == "discovered")  # noqa: E712
    ).all()
    thin_alerts = [j for j in rows if len((j.jd_raw or "").strip()) < 350]
    # Stage A: prioritize GCC / established_product FIRST (never waste probes on blocked/service!)
    thin_alerts.sort(key=lambda j: (0 if j.company_type == "gcc" else (1 if j.company_type == "established_product" else 2), -(j.match_score or 0)))

    existing_cos = session.exec(select(Company)).all()
    co_by_canon: dict[str, Company] = {}
    existing_slugs: set[tuple[str, str]] = set()
    for c in existing_cos:
        co_by_canon[canonicalize_company_name(c.name)] = c
        if c.board_slug:
            existing_slugs.add((c.ats_type.lower(), c.board_slug.lower()))

    enterprise_by_canon = {
        canonicalize_company_name(p["company_name"]): p for p in get_enterprise_portals()
    }
    direct_by_canon: dict[str, list[Job]] = {}
    for cand in session.exec(
        select(Job).where(Job.is_active == True, Job.primary_apply_kind == "direct_ats")  # noqa: E712
    ).all():
        if len((cand.jd_raw or "").strip()) < 350:
            continue
        ck = canonicalize_company_name(cand.company_name)
        if ck:
            direct_by_canon.setdefault(ck, []).append(cand)

    skipped_service = 0
    probed_companies = 0
    auto_added_boards: list[str] = []
    upgraded_jobs: list[str] = []
    probed_names: list[str] = []
    unmatched_names: list[str] = []
    service_skipped_names: list[str] = []
    matched_existing_direct = 0
    probed_canons: set[str] = set()
    neg_cache = _load_neg_probe_cache(session)
    cached_official_rows: dict[int, list[dict[str, Any]]] = {}

    def _run_with_client(
        client: httpx.Client,
        prefetched_probes: dict[str, tuple[str, str, int, str]] | None = None,
    ) -> None:
        nonlocal skipped_service, probed_companies, matched_existing_direct
        for job in thin_alerts[: max(1, max_jobs)]:
            cname = (job.company_name or "").strip()
            canon = canonicalize_company_name(cname)
            if not canon or canon == "unknown":
                continue

            watch_co = co_by_canon.get(canon)
            ctype, creason = classify_company(profile, company_name=cname, jd_raw=job.jd_raw, watchlisted_company=watch_co)
            if ctype == "service":
                if creason.startswith("JD contains consulting/staffing phrase:") and watch_co is None:
                    record_detected_company(session, cname, "service", origin="auto_alert_jd_signal", reason=creason)
                job.company_type = "service"
                job.company_type_reason = creason
                job.match_score = 0
                session.add(job)
                skipped_service += 1
                service_skipped_names.append(f"{cname} — {job.title}")
                continue

            # Step 1: check if an official direct_ats job ALREADY sits in our DB for this company + title!
            same_co_direct = [cand for cand in direct_by_canon.get(canon, []) if cand.id != job.id]
            best_db: Job | None = None
            best_db_sim = 0.0
            for cand in same_co_direct:
                sim = title_match_score(job.title, cand.title)
                if sim > best_db_sim:
                    best_db_sim = sim
                    best_db = cand
            if best_db and best_db_sim >= 0.60:
                # Merge alert provenance onto the full official job & retire the thin duplicate alert row cleanly
                if best_db.id is not None:
                    _attach_job_source(
                        session,
                        job_id=best_db.id,
                        source_name="gmail_alert",
                        source_url=job.canonical_url,
                        external_id=job.external_id,
                        now=utcnow(),
                    )
                    session.add(TimelineEvent(
                        job_id=best_db.id,
                        event_type="sync",
                        summary=f"Matched Gmail alert '{job.title}' ({best_db_sim:.0%}) to official direct posting.",
                        occurred_at=utcnow(),
                    ))
                has_app = (
                    job.id is not None
                    and session.exec(select(Application.id).where(Application.job_id == job.id).limit(1)).first() is not None
                )
                if job.status == "discovered" and not has_app:
                    # Child JobSource/TimelineEvent rows cascade via FK ondelete="CASCADE"
                    session.delete(job)
                else:
                    # Never delete tracked/applied jobs; upgrade apply_url & JD in place
                    job.apply_url = best_db.apply_url or job.apply_url
                    job.primary_apply_kind = best_db.primary_apply_kind or "direct_ats"
                    if len((best_db.jd_raw or "").strip()) > len((job.jd_raw or "").strip()):
                        job.jd_raw = best_db.jd_raw
                    job.updated_at = utcnow()
                    session.add(job)
                matched_existing_direct += 1
                upgraded_jobs.append(f"{cname} — {best_db.title} (matched DB official #{best_db.id})")
                continue

            # Step 2: Auto-probe newly discovered non-service companies (with 14d negative-probe cache & collision guard!)
            co = co_by_canon.get(canon)
            if co is None and ctype != "service" and canon not in enterprise_by_canon:
                if canon not in probed_canons and not _is_neg_cached(neg_cache, canon) and probed_companies < max_new_probes:
                    probed_canons.add(canon)
                    probed_companies += 1
                    probed_names.append(cname)
                    if prefetched_probes is not None and canon in prefetched_probes:
                        ats, slug, blr_cnt, sample = prefetched_probes[canon]
                    else:
                        ats, slug, blr_cnt, sample = _probe_public_ats_for_company(cname, client, incoming_title=job.title)
                    if ats and slug and (ats.lower(), slug.lower()) not in existing_slugs:
                        co = Company(
                            name=cname,
                            ats_type=ats,
                            board_slug=slug,
                            careers_url=_board_url(ats, slug),
                            is_watchlisted=True,
                            notes=f"Auto-added from Gmail Alert resolver ({blr_cnt} BLR eng match, e.g. {sample[:60]}).",
                            board_health="healthy",
                            funding_stage=ctype if ctype in {"gcc", "established_product"} else "",
                            domain_tag=infer_company_domain(cname),
                        )
                        session.add(co)
                        session.flush()
                        if ctype in {"gcc", "established_product"}:
                            record_detected_company(session, cname, ctype, origin="auto_alert_resolver", reason=f"Verified {ats}/{slug} ({blr_cnt} BLR match)")
                        co_by_canon[canon] = co
                        existing_slugs.add((ats.lower(), slug.lower()))
                        auto_added_boards.append(f"{cname} ({ats}/{slug})")
                    else:
                        _mark_neg_cached(session, neg_cache, canon)

            if co and co.id is not None and co.ats_type in PUBLIC_SYNC_ATS and co.board_slug:
                job.company_id = co.id
                if co.id not in cached_official_rows:
                    try:
                        cached_official_rows[co.id] = _fetch_official_rows_for_company(co, client)
                    except httpx.HTTPError as exc:
                        logger.warning("Alert resolver ATS fetch failed", extra={"source": "alert_resolver", "company": co.name, "error": str(exc)})
                        cached_official_rows[co.id] = []
                official_rows = cached_official_rows[co.id]
                best_row: dict[str, Any] | None = None
                best_sim = 0.0
                for o in official_rows:
                    ok_loc, _conf = evaluate_location_match(o.get("location") or "", o.get("jd_raw") or "", cfg=pcfg)
                    if not ok_loc or not matches_eng_title(o.get("title") or "", cfg=pcfg):
                        continue
                    sim = title_match_score(job.title, o.get("title") or "")
                    if sim > best_sim:
                        best_sim = sim
                        best_row = o
                if best_row and best_sim >= 0.60 and len((best_row.get("jd_raw") or "").strip()) >= 300:
                    now = utcnow()
                    job.apply_url = best_row.get("apply_url") or best_row["url"]
                    job.primary_apply_kind = "direct_ats"
                    job.ats_type = co.ats_type
                    job.external_id = str(best_row.get("external_id") or job.external_id)
                    job.jd_raw = best_row["jd_raw"].strip()
                    job.jd_fingerprint = compute_jd_fingerprint(job.company_name, job.jd_raw)
                    if best_row.get("work_mode") and best_row["work_mode"] != "unknown":
                        job.work_mode = best_row["work_mode"]
                    if best_row.get("date_posted") is not None:
                        job.date_posted = best_row["date_posted"]
                    job.company_type = ctype
                    job.company_type_reason = creason
                    prev_enr = {}
                    try:
                        prev_enr = json.loads(job.enrichment_json or "{}")
                    except json.JSONDecodeError:
                        pass
                    prev_enr["resolved_from_alert"] = True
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
                        cfg=pcfg,
                    )
                    score, details = score_job(
                        profile,
                        company_name=job.company_name,
                        title=job.title,
                        location=job.location,
                        work_mode=job.work_mode,
                        jd_raw=job.jd_raw,
                        salary_text=job.salary_text,
                        date_posted=job.date_posted,
                        primary_apply_kind="direct_ats",
                        company_type=ctype,
                        cfg=pcfg,
                        comp_tier=str(enr_dict.get("comp_tier") or ""),
                        est_25l_plus=bool(enr_dict.get("est_25l_plus")),
                    )
                    job.match_score = score
                    job.match_details_json = json.dumps(details)
                    job.enrichment_json = json.dumps(enr_dict)
                    job.updated_at = now
                    session.add(job)
                    if job.id is not None:
                        _attach_job_source(
                            session,
                            job_id=job.id,
                            source_name=co.ats_type,
                            source_url=best_row["url"],
                            external_id=str(best_row.get("external_id") or ""),
                            now=now,
                        )
                        session.add(TimelineEvent(
                            job_id=job.id,
                            event_type="sync",
                            summary=f"Resolved Gmail alert to official {co.ats_type} JD ({len(job.jd_raw)} chars, match {best_sim:.0%}).",
                            occurred_at=now,
                        ))
                    upgraded_jobs.append(f"{cname} — {job.title} ({co.ats_type}, {len(job.jd_raw)}c, score {score}%)")
                else:
                    unmatched_names.append(f"{cname} — {job.title} (no matching {co.ats_type} BLR role)")
                    session.add(job)
            else:
                unmatched_names.append(f"{cname} — {job.title} ({ctype}, no public ATS API)")

    if client_override is not None:
        _run_with_client(client_override)
    else:
        # Bounded-concurrent pre-fetch (max 6 global, max 1 per ATS host) before serialized DB writes!
        probe_candidates: list[tuple[str, str, str]] = []
        seen_probe_c: set[str] = set()
        watch_to_fetch: dict[int, Company] = {}
        for job in thin_alerts[: max(1, max_jobs)]:
            cname = (job.company_name or "").strip()
            canon = canonicalize_company_name(cname)
            if not canon or canon == "unknown":
                continue
            watch_co = co_by_canon.get(canon)
            ctype, _creason = classify_company(profile, company_name=cname, jd_raw=job.jd_raw, watchlisted_company=watch_co)
            if ctype == "service":
                continue
            if watch_co is None and canon not in enterprise_by_canon:
                if canon not in seen_probe_c and not _is_neg_cached(neg_cache, canon) and len(probe_candidates) < max_new_probes:
                    seen_probe_c.add(canon)
                    probe_candidates.append((canon, cname, job.title))
            elif watch_co and watch_co.id is not None and watch_co.ats_type in PUBLIC_SYNC_ATS and watch_co.board_slug:
                watch_to_fetch[watch_co.id] = watch_co

        prefetched_probes: dict[str, tuple[str, str, int, str]] = {}
        host_locks: dict[str, threading.Lock] = {}
        host_locks_guard = threading.Lock()

        def _get_host_lock(host_key: str) -> threading.Lock:
            with host_locks_guard:
                lk = host_locks.get(host_key)
                if lk is None:
                    lk = threading.Lock()
                    host_locks[host_key] = lk
                return lk

        def _worker_probe(item: tuple[str, str, str]) -> tuple[str, tuple[str, str, int, str]]:
            canon_k, cname_k, title_k = item
            with httpx.Client(timeout=8.0, follow_redirects=False, headers={"User-Agent": "JobApplierLocal/1.0"}) as pc:
                return canon_k, _probe_public_ats_for_company(cname_k, pc, incoming_title=title_k)

        def _worker_fetch_co(co_item: Company) -> tuple[int, list[dict[str, Any]]]:
            assert co_item.id is not None
            lk = _get_host_lock(co_item.ats_type.lower())
            with lk:
                with httpx.Client(timeout=10.0, follow_redirects=False, headers={"User-Agent": "JobApplierLocal/1.0"}) as fc:
                    try:
                        return co_item.id, _fetch_official_rows_for_company(co_item, fc)
                    except httpx.HTTPError as exc:
                        logger.warning("Alert resolver concurrent ATS fetch failed", extra={"source": "alert_resolver", "company": co_item.name, "error": str(exc)})
                        return co_item.id, []

        if probe_candidates or watch_to_fetch:
            with ThreadPoolExecutor(max_workers=6, thread_name_prefix="alert-res") as pool:
                pfuts = [pool.submit(_worker_probe, pc_item) for pc_item in probe_candidates]
                ffuts = [pool.submit(_worker_fetch_co, co_item) for co_item in watch_to_fetch.values()]
                for fut in pfuts:
                    try:
                        ck, res_tuple = fut.result()
                        prefetched_probes[ck] = res_tuple
                    except Exception:
                        pass
                for fut in ffuts:
                    try:
                        cid, rows = fut.result()
                        cached_official_rows[cid] = rows
                    except Exception:
                        pass

        with httpx.Client(timeout=8.0, follow_redirects=False, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
            _run_with_client(client, prefetched_probes=prefetched_probes)

    session.commit()
    refresh_company_catalog_cache(session)
    return {
        "checked_alerts": min(len(thin_alerts), max_jobs),
        "remaining_thin_alerts": max(0, len(thin_alerts) - min(len(thin_alerts), max_jobs)),
        "skipped_service": skipped_service,
        "service_skipped_names": service_skipped_names[:20],
        "probed_new_companies": probed_companies,
        "probed_names": probed_names[:20],
        "auto_added_boards": auto_added_boards,
        "matched_existing_direct": matched_existing_direct,
        "upgraded_jobs_count": len(upgraded_jobs),
        "upgraded_samples": upgraded_jobs[:20],
        "unmatched_samples": unmatched_names[:20],
    }
