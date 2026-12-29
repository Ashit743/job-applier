from datetime import datetime, timedelta, timezone
import re
from typing import Any
from urllib.parse import urlsplit
import httpx
from sqlmodel import Session, select

from ..models import Company, Job, Profile, utcnow
from .app_config import get_setting, set_setting
from .ats_discovery import detect_ats_from_html
from .ats_sync import PUBLIC_SYNC_ATS, validate_board_slug
from .classifier import classify_company
from .company_catalog import record_detected_company, refresh_company_catalog_cache
from .company_intel import infer_company_domain
from .http_utils import NEVER_FETCH_HOSTS, safe_http_get
from .ingestion import ensure_public_http_url, is_domain_in_cooldown, trip_domain_cooldown
from .scoring import ENG_TITLE_KEYWORDS, is_bengaluru_location, is_hard_mismatch_title, matches_eng_title

_BOARD_API_HOSTS: dict[str, str] = {
    "greenhouse": "boards-api.greenhouse.io",
    "lever": "api.lever.co",
    "ashby": "api.ashbyhq.com",
    "smartrecruiters": "api.smartrecruiters.com",
    "workable": "apply.workable.com",
}

TIVRIN_REGISTRY_URL = "https://raw.githubusercontent.com/Tivrin/awesome-direct-career-portals/main/README.md"
BAD_ATS_SLUGS: set[tuple[str, str]] = {
    ("lever", "linkedin"),  # Known spoof/test board with non-production postings
}
_REGISTRY_SKIP_SLUGS = {"api", "embed", "jobs", "careers", "www", "job", "apply", "v1", "widget", "accounts"}
ENG_TITLE_CHECK = ENG_TITLE_KEYWORDS


def _ensure_tz(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _probe_get(
    client: httpx.Client,
    url: str,
    host: str,
    session: Session | None = None,
) -> httpx.Response | None:
    if session is not None and host and is_domain_in_cooldown(session, host):
        return None
    r = safe_http_get(
        client,
        url,
        max_redirects=3,
        blocked_hosts=NEVER_FETCH_HOSTS,
        allowed_host=host or None,
        url_validator=ensure_public_http_url,
    )
    if r.status_code in (429, 403):
        if session is not None and host:
            trip_domain_cooldown(session, host, status_code=r.status_code, hours=6, reason=f"HTTP {r.status_code}")
        return None
    return r


def _has_blr_backend_role(
    ats_type: str,
    slug: str,
    client: httpx.Client,
    *,
    session: Session | None = None,
) -> tuple[bool, int, str]:
    """Verify a public ATS board is live AND holds >=1 matching Bengaluru engineering/backend role."""
    if (ats_type.lower(), slug.lower()) in BAD_ATS_SLUGS:
        return False, 0, ""
    host = _BOARD_API_HOSTS.get(ats_type.lower(), "")
    try:
        if ats_type == "greenhouse":
            r = _probe_get(client, f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", host, session)
            if r is None or r.status_code != 200:
                return False, 0, ""
            jobs = r.json().get("jobs") or []
            matches = [
                str(j.get("title") or "")
                for j in jobs
                if is_bengaluru_location((j.get("location") or {}).get("name") or "")
                and matches_eng_title(str(j.get("title") or ""), ENG_TITLE_CHECK)
                and not is_hard_mismatch_title(str(j.get("title") or ""))[0]
            ]
            return bool(matches), len(matches), (matches[0] if matches else "")
        if ats_type == "lever":
            r = _probe_get(client, f"https://api.lever.co/v0/postings/{slug}?mode=json", host, session)
            if r is None or r.status_code != 200 or not isinstance(r.json(), list):
                return False, 0, ""
            jobs = r.json()
            # Guard against test/spoof boards containing dummy job titles
            if sum(1 for j in jobs if any(x in str(j.get("text") or "").lower() for x in ("jobreq", "deauth test", "rug maker"))) >= 1:
                return False, 0, ""
            matches = []
            for j in jobs:
                cats = j.get("categories") or {}
                loc = f"{cats.get('location') or ''} {' '.join(str(x) for x in (cats.get('allLocations') or []))}"
                title = str(j.get("text") or "")
                if (
                    is_bengaluru_location(loc)
                    and matches_eng_title(title, ENG_TITLE_CHECK)
                    and not is_hard_mismatch_title(title)[0]
                    and "jobreq" not in title.lower()
                ):
                    matches.append(title)
            return bool(matches), len(matches), (matches[0] if matches else "")
        if ats_type == "ashby":
            r = _probe_get(client, f"https://api.ashbyhq.com/posting-api/job-board/{slug}", host, session)
            if r is None or r.status_code != 200:
                return False, 0, ""
            jobs = r.json().get("jobs") or []
            matches = []
            for j in jobs:
                loc = f"{j.get('location') or ''} {' '.join(str(x.get('location') or '') for x in (j.get('secondaryLocations') or []))}"
                title = str(j.get("title") or "")
                if (
                    is_bengaluru_location(loc)
                    and matches_eng_title(title, ENG_TITLE_CHECK)
                    and not is_hard_mismatch_title(title)[0]
                ):
                    matches.append(title)
            return bool(matches), len(matches), (matches[0] if matches else "")
        if ats_type == "smartrecruiters":
            r = _probe_get(client, f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100", host, session)
            if r is None or r.status_code != 200:
                return False, 0, ""
            jobs = r.json().get("content") or []
            matches = []
            for j in jobs:
                loc_obj = j.get("location") or {}
                loc = f"{loc_obj.get('city') or ''} {loc_obj.get('fullLocation') or ''}"
                title = str(j.get("name") or "")
                if (
                    is_bengaluru_location(loc)
                    and matches_eng_title(title, ENG_TITLE_CHECK)
                    and not is_hard_mismatch_title(title)[0]
                ):
                    matches.append(title)
            return bool(matches), len(matches), (matches[0] if matches else "")
        if ats_type == "workable":
            slug = validate_board_slug(slug)
            if slug.lower() in _REGISTRY_SKIP_SLUGS:
                return False, 0, ""
            r = _probe_get(client, f"https://apply.workable.com/api/v1/widget/accounts/{slug}", host, session)
            if r is None or r.status_code != 200:
                return False, 0, ""
            jobs = r.json().get("jobs") or []
            matches = []
            for j in jobs:
                loc = ", ".join(p for p in (j.get("city"), j.get("state"), j.get("country")) if p)
                title = str(j.get("title") or "")
                if (
                    is_bengaluru_location(loc)
                    and matches_eng_title(title, ENG_TITLE_CHECK)
                    and not is_hard_mismatch_title(title)[0]
                ):
                    matches.append(title)
            return bool(matches), len(matches), (matches[0] if matches else "")
        if ats_type == "recruitee":
            slug = validate_board_slug(slug)
            if slug.lower() in _REGISTRY_SKIP_SLUGS:
                return False, 0, ""
            rec_host = f"{slug}.recruitee.com"
            r = _probe_get(client, f"https://{rec_host}/api/offers/", rec_host, session)
            if r is None or r.status_code != 200:
                return False, 0, ""
            jobs = r.json().get("offers") or []
            matches = []
            for j in jobs:
                loc = j.get("location") or ", ".join(p for p in (j.get("city"), j.get("country")) if p)
                title = str(j.get("title") or "")
                if (
                    is_bengaluru_location(str(loc or ""))
                    and matches_eng_title(title, ENG_TITLE_CHECK)
                    and not is_hard_mismatch_title(title)[0]
                ):
                    matches.append(title)
            return bool(matches), len(matches), (matches[0] if matches else "")
    except (httpx.HTTPError, ValueError):
        return False, 0, ""
    return False, 0, ""


def _board_url(ats_type: str, slug: str) -> str:
    if ats_type == "greenhouse":
        return f"https://boards.greenhouse.io/{slug}"
    if ats_type == "lever":
        return f"https://jobs.lever.co/{slug}"
    if ats_type == "ashby":
        return f"https://jobs.ashbyhq.com/{slug}"
    if ats_type == "smartrecruiters":
        return f"https://careers.smartrecruiters.com/{slug}"
    if ats_type == "workable":
        return f"https://apply.workable.com/{slug}"
    if ats_type == "recruitee":
        return f"https://{slug}.recruitee.com"
    return ""


def auto_promote_from_jobs(
    session: Session,
    profile: Profile | None,
    *,
    max_probes: int = 12,
) -> dict[str, Any]:
    """Phase 2 Flywheel: auto-watchlist verified product/GCC companies found via aggregators/alerts."""
    existing_cos = session.exec(select(Company)).all()
    existing_names = {c.name.strip().lower() for c in existing_cos}
    existing_slugs = {(c.ats_type.lower(), c.board_slug.lower()) for c in existing_cos if c.board_slug}

    candidates = [
        j
        for j in session.exec(
            select(Job).where(Job.is_active == True, Job.company_id == None)  # noqa: E711, E712
        ).all()
        if j.company_type in {"gcc", "established_product"}
        and (j.company_name or "").strip().lower() not in existing_names
        and j.match_score >= 60
    ]

    added: list[str] = []
    probed = 0
    seen_co: set[str] = set()
    with httpx.Client(timeout=6.0, follow_redirects=False, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
        for job in candidates:
            if probed >= max_probes:
                break
            co_name = (job.company_name or "").strip()
            co_low = co_name.lower()
            if not co_name or co_low in seen_co or co_low in existing_names:
                continue
            seen_co.add(co_low)

            apply_url = job.apply_url or job.canonical_url or ""
            ats_type, slug = detect_ats_from_html("", apply_url)
            apply_host = (urlsplit(apply_url).hostname or "").rstrip(".").lower()
            if (ats_type not in PUBLIC_SYNC_ATS or not slug) and apply_host == "jobs.workable.com":
                try:
                    page = _probe_get(client, apply_url, "jobs.workable.com", session)
                except (httpx.HTTPError, ValueError):
                    page = None
                if page is not None and page.status_code == 200:
                    ats_type, slug = detect_ats_from_html(page.text[:250_000], str(page.url))
            if ats_type not in PUBLIC_SYNC_ATS or not slug:
                continue
            if (ats_type.lower(), slug.lower()) in existing_slugs:
                continue

            ctype, _ = classify_company(profile, company_name=co_name, jd_raw=job.jd_raw)
            if ctype not in {"gcc", "established_product"}:
                continue

            probed += 1
            ok, blr_cnt, sample = _has_blr_backend_role(ats_type, slug, client, session=session)
            if not ok:
                continue

            new_co = Company(
                name=co_name,
                website=f"https://{urlsplit(job.apply_url or '').netloc}" if job.apply_url else "",
                ats_type=ats_type,
                board_slug=slug,
                careers_url=_board_url(ats_type, slug) or job.apply_url,
                is_watchlisted=True,
                notes=f"Auto-added via On-Demand Sync flywheel ({blr_cnt} BLR eng match, e.g. {sample[:60]}).",
                board_health="healthy",
                funding_stage=ctype,
                domain_tag=infer_company_domain(co_name, job.jd_raw[:300]),
            )
            session.add(new_co)
            session.flush()
            record_detected_company(session, co_name, ctype, origin="auto_discovery", reason=f"Verified {ats_type}/{slug} ({blr_cnt} BLR match)")
            job.company_id = new_co.id
            session.add(job)
            existing_names.add(co_low)
            existing_slugs.add((ats_type.lower(), slug.lower()))
            added.append(f"{co_name} ({ats_type}/{slug})")

    if added:
        session.commit()
        refresh_company_catalog_cache(session)
    return {"probed": probed, "added": added}


def auto_audit_registries(
    session: Session,
    profile: Profile | None,
    *,
    force: bool = False,
    min_interval_days: int = 7,
    max_probes: int = 40,
) -> dict[str, Any]:
    """Phase 3: Periodically diff public ATS registry (Tivrin) & auto-add verified product/GCC boards."""
    now = utcnow()
    last_raw = get_setting(session, "last_registry_audit_at", None)
    if not force and isinstance(last_raw, str):
        try:
            last_dt = _ensure_tz(datetime.fromisoformat(last_raw.replace("Z", "+00:00")))
            if last_dt and (now - last_dt) < timedelta(days=min_interval_days):
                return {"skipped": True, "reason": f"audited {(now - last_dt).days}d ago (<{min_interval_days}d)", "added": [], "probed": 0}
        except ValueError:
            pass

    reg_host = (urlsplit(TIVRIN_REGISTRY_URL).hostname or "").lower()
    if reg_host and is_domain_in_cooldown(session, reg_host):
        return {"skipped": True, "reason": f"{reg_host} in cooldown", "added": [], "probed": 0}
    try:
        with httpx.Client(timeout=12.0, follow_redirects=False, headers={"User-Agent": "JobApplierLocal/1.0"}) as reg_client:
            resp = safe_http_get(
                reg_client,
                TIVRIN_REGISTRY_URL,
                max_redirects=3,
                blocked_hosts=NEVER_FETCH_HOSTS,
                url_validator=ensure_public_http_url,
            )
        if resp.status_code in (429, 403):
            if reg_host:
                trip_domain_cooldown(session, reg_host, status_code=resp.status_code, hours=6, reason=f"HTTP {resp.status_code}")
            return {"skipped": True, "reason": f"registry HTTP {resp.status_code}", "added": [], "probed": 0}
        if resp.status_code != 200:
            return {"skipped": True, "reason": f"registry HTTP {resp.status_code}", "added": [], "probed": 0}
        txt = resp.text
    except (httpx.HTTPError, ValueError) as exc:
        return {"skipped": True, "reason": f"registry fetch error: {exc}", "added": [], "probed": 0}

    existing_cos = session.exec(select(Company)).all()
    existing_slugs = {(c.ats_type.lower(), c.board_slug.lower()) for c in existing_cos if c.board_slug}
    existing_names = {c.name.strip().lower() for c in existing_cos}

    # Parse (ats_type, slug) pairs from README links
    found: list[tuple[str, str]] = []
    for a in re.findall(r"(?:boards|job-boards)\.greenhouse\.io/([a-zA-Z0-9._-]+)", txt):
        found.append(("greenhouse", a.lower()))
    for s in re.findall(r"jobs\.lever\.co/([a-zA-Z0-9._-]+)", txt):
        found.append(("lever", s.lower()))
    for s in re.findall(r"jobs\.ashbyhq\.com/([a-zA-Z0-9._-]+)", txt):
        found.append(("ashby", s.lower()))
    for s in re.findall(r"careers\.smartrecruiters\.com/([a-zA-Z0-9._-]+)", txt):
        found.append(("smartrecruiters", s))
    for s in re.findall(r"apply\.workable\.com/([a-zA-Z0-9._-]+)", txt):
        slug = s.lower()
        if slug not in _REGISTRY_SKIP_SLUGS:
            found.append(("workable", slug))
    for s in re.findall(r"([a-zA-Z0-9-]+)\.recruitee\.com", txt):
        slug = s.lower()
        if slug not in _REGISTRY_SKIP_SLUGS:
            found.append(("recruitee", slug))

    seen_pair: set[tuple[str, str]] = set()
    to_check: list[tuple[str, str]] = []
    for ats, slug in found:
        key = (ats, slug.lower())
        if key in seen_pair or key in existing_slugs:
            continue
        seen_pair.add(key)
        # Strict gate: only probe known/verified product or GCC names (never unknown or service!)
        display_guess = slug.replace("-", " ").replace("_", " ").replace(".", " ").strip()
        ctype, _ = classify_company(profile, company_name=display_guess, jd_raw="")
        if ctype not in {"gcc", "established_product"}:
            continue
        to_check.append((ats, slug))

    added: list[str] = []
    probed = 0
    with httpx.Client(timeout=5.5, follow_redirects=False, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
        for ats, slug in to_check[:max_probes]:
            display_name = slug.replace("-", " ").replace("_", " ").title()
            if display_name.lower() in existing_names:
                continue
            probed += 1
            ok, blr_cnt, sample = _has_blr_backend_role(ats, slug, client, session=session)
            if not ok:
                continue
            ctype, _ = classify_company(profile, company_name=display_name, jd_raw="")
            if ctype not in {"gcc", "established_product"}:
                continue
            new_co = Company(
                name=display_name,
                website="",
                ats_type=ats,
                board_slug=slug,
                careers_url=_board_url(ats, slug),
                is_watchlisted=True,
                notes=f"Auto-added via weekly registry audit ({blr_cnt} BLR eng match, e.g. {sample[:60]}).",
                board_health="healthy",
                funding_stage=ctype,
                domain_tag=infer_company_domain(display_name),
            )
            session.add(new_co)
            record_detected_company(session, display_name, ctype, origin="auto_registry", reason=f"Verified {ats}/{slug} ({blr_cnt} BLR match)")
            existing_names.add(display_name.lower())
            existing_slugs.add((ats.lower(), slug.lower()))
            added.append(f"{display_name} ({ats}/{slug})")

    set_setting(session, "last_registry_audit_at", now.isoformat())
    if added:
        session.commit()
        refresh_company_catalog_cache(session)
    return {"skipped": False, "probed": probed, "candidates": len(to_check), "added": added}
