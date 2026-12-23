import csv
import io
import json
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlmodel import Session, select

from ..database import get_session
from ..models import Application, Company, Contact, Job, JobSource, Profile, ResumeVariant, TimelineEvent, utcnow
from ..schemas import (
    AlertImportedItem,
    AlertImportRequest,
    AlertImportResponse,
    ApplicationRead,
    BulkStatusUpdate,
    ContactRead,
    JobCreate,
    JobDetailRead,
    JobRead,
    JobSourceRead,
    JobUpdate,
    MatchDetails,
    QAPair,
    TailorResponse,
    TimelineEventCreate,
    TimelineEventRead,
)
from ..services.alert_parser import extract_job_candidates_from_alert
from ..services.app_config import get_personal_config
from ..services.ats import canonicalize_url, compute_dedup_hash, detect_ats_type, infer_work_mode, normalize_bengaluru_location, strip_title_job_id
from ..services.company_intel import build_job_enrichment
from ..services.feedback import compute_feedback_profile, feedback_adjustment
from ..services.scoring import score_job
from ..services.tailoring import generate_tailoring_pack, render_printable_resume_html

router = APIRouter(prefix="/api/jobs", tags=["jobs"])

_SOURCE_META: dict[str, tuple[str, str]] = {
    "ats_sync": ("Direct ATS (All)", "Direct ATS"),
    "greenhouse": ("Greenhouse", "Direct ATS"),
    "lever": ("Lever", "Direct ATS"),
    "ashby": ("Ashby", "Direct ATS"),
    "smartrecruiters": ("SmartRecruiters", "Direct ATS"),
    "workable": ("Workable", "Direct ATS"),
    "recruitee": ("Recruitee", "Direct ATS"),
    "rippling_ats": ("Rippling ATS", "Direct ATS"),
    "amazon_jobs": ("Amazon Careers", "Enterprise Portals"),
    "atlassian_careers": ("Atlassian Careers", "Enterprise Portals"),
    "eightfold_pcsx": ("Eightfold PCSX", "Enterprise Portals"),
    "phenom_official": ("Phenom → Workday", "Enterprise Portals"),
    "sitemap_jsonld": ("Sitemap JSON-LD", "Enterprise Portals"),
    "jibe_official": ("Jibe Official", "Enterprise Portals"),
    "oracle_cloud": ("Oracle Cloud", "Enterprise Portals"),
    "gmail_alert:indeed": ("Indeed Alerts", "Email Alerts"),
    "gmail_alert:linkedin": ("LinkedIn Alerts", "Email Alerts"),
    "gmail_alert:naukri": ("Naukri Alerts", "Email Alerts"),
    "gmail_alert:instahyre": ("Instahyre Alerts", "Email Alerts"),
    "gmail_alert:wellfound": ("Wellfound Alerts", "Email Alerts"),
    "gmail_alert:cutshort": ("Cutshort Alerts", "Email Alerts"),
    "gmail_alert": ("Gmail Alerts (Other)", "Email Alerts"),
    "email": ("Pasted Email Alert", "Email Alerts"),
    "serpapi_gjobs": ("SerpApi Google Jobs", "Search / Other"),
    "serpapi_workday": ("SerpApi Workday X-Ray", "Search / Other"),
    "jsearch": ("JSearch (RapidAPI)", "Search / Other"),
    "gemini_search": ("Gemini Search", "Search / Other"),
    "manual": ("Manual Add", "Search / Other"),
    "clipper": ("Chrome Extension", "Search / Other"),
    "demo": ("Demo Data", "Search / Other"),
}


def _facet_label_and_group(key: str) -> tuple[str, str]:
    if key in _SOURCE_META:
        return _SOURCE_META[key]
    if key.startswith("gmail_alert:"):
        sub = key.split(":", 1)[1].replace("_", " ").title()
        return f"{sub} Alerts", "Email Alerts"
    return key.replace("_", " ").title(), "Search / Other"


def _source_keys_for_record(source_name: str, sub_source: Optional[str], ats_type: str = "") -> set[str]:
    src = (source_name or "").strip().lower()
    if not src:
        return set()
    keys = {src}
    if src == "gmail_alert":
        eff_sub = (sub_source or "").strip().lower()
        if not eff_sub and ats_type in {"indeed", "linkedin", "naukri", "instahyre", "wellfound", "cutshort"}:
            eff_sub = ats_type
        if eff_sub:
            keys.add(f"gmail_alert:{eff_sub}")
    return keys


def _parse_sources_filter(sources: Optional[list[str]], single_source: Optional[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    raw_items: list[str] = []
    if sources:
        raw_items.extend(sources)
    if single_source:
        raw_items.append(single_source)
    for item in raw_items:
        for tok in str(item or "").split(","):
            clean = tok.strip().lower()
            if clean and clean not in seen:
                seen.add(clean)
                out.append(clean)
    return out


def _safe_csv_cell(value: object) -> str:
    text = "" if value is None else str(value)
    if text and (
        text[0] in ("=", "+", "-", "@", "\t", "\r", "\n")
        or text.lstrip(" \t\r\n")[:1] in ("=", "+", "-", "@")
    ):
        return "'" + text
    return text


def _parse_match_details(raw: str) -> MatchDetails:
    try:
        data = json.loads(raw or "{}")
        return MatchDetails(**data) if isinstance(data, dict) else MatchDetails()
    except (json.JSONDecodeError, TypeError, ValueError):
        return MatchDetails()


def job_to_read(job: Job, *, include_jd: bool = True) -> JobRead:
    md = _parse_match_details(job.match_details_json)
    try:
        stored_enr = json.loads(job.enrichment_json or "{}")
    except (json.JSONDecodeError, TypeError):
        stored_enr = {}
    enrichment = build_job_enrichment(
        company_name=job.company_name,
        title=job.title,
        jd_raw=job.jd_raw,
        salary_text=job.salary_text,
        date_posted=job.date_posted,
        discovered_at=job.discovered_at,
        repost_count=int(job.repost_count or 0),
        seen_count=int(job.seen_count or 1),
        existing=stored_enr if isinstance(stored_enr, dict) else {},
        ai_verdict=md.ai_verdict if isinstance(md.ai_verdict, dict) else None,
    )
    return JobRead(
        id=job.id,  # type: ignore[arg-type]
        company_id=job.company_id,
        company_name=job.company_name,
        title=job.title,
        location=job.location,
        work_mode=job.work_mode,
        salary_text=job.salary_text,
        salary_min=job.salary_min,
        salary_max=job.salary_max,
        salary_currency=job.salary_currency,
        seniority=job.seniority,
        canonical_url=job.canonical_url,
        apply_url=job.apply_url,
        dedup_hash=job.dedup_hash,
        source=job.source,
        sub_source=job.sub_source,
        ats_type=job.ats_type,
        external_id=job.external_id,
        jd_raw=job.jd_raw if include_jd else "",
        jd_len=len((job.jd_raw or "").strip()),
        status=job.status,
        match_score=job.match_score,
        match_details=md,
        tags_csv=job.tags_csv,
        notes=job.notes,
        date_posted=job.date_posted,
        valid_through=job.valid_through,
        last_seen_at=job.last_seen_at,
        last_seen_in_feed_at=job.last_seen_in_feed_at,
        missed_sync_count=int(job.missed_sync_count or 0),
        listing_closed=bool(job.listing_closed),
        is_active=True if job.is_active is None else bool(job.is_active),
        company_type=job.company_type or "unknown",
        company_type_reason=job.company_type_reason or "",
        primary_apply_kind=job.primary_apply_kind or "board",
        enrichment=enrichment,
        first_seen_at=job.first_seen_at or job.discovered_at,
        seen_count=int(job.seen_count or 1),
        repost_count=int(job.repost_count or 0),
        closed_at=job.closed_at,
        follow_up_at=job.follow_up_at,
        applied_at=job.applied_at,
        discovered_at=job.discovered_at,
        updated_at=job.updated_at,
    )


def _apply_feedback_adjustment(item: JobRead, co_w, kw_w, pcfg) -> JobRead:
    """Apply subtle bounded [-bound, +bound] Star/Skip feedback loop at read time (keeps Scoring v5 weights untouched)."""
    if (co_w or kw_w) and item.status == "discovered":
        adj, f_reason = feedback_adjustment(item.company_name, item.title, co_w, kw_w, cfg=pcfg)
        if adj != 0:
            item.match_details.acceptance_score = max(0, min(100, item.match_details.acceptance_score + adj))
            if f_reason:
                item.match_details.acceptance_reasons.append(f_reason)
    return item


def app_to_read(app_row: Application) -> ApplicationRead:
    try:
        raw_qa = json.loads(app_row.submitted_qa_json or "[]")
        qa_pairs = [QAPair(**item) for item in raw_qa if isinstance(item, dict)]
    except (json.JSONDecodeError, TypeError, ValueError):
        qa_pairs = []
    return ApplicationRead(
        id=app_row.id,  # type: ignore[arg-type]
        job_id=app_row.job_id,
        resume_variant_id=app_row.resume_variant_id,
        resume_snapshot_name=app_row.resume_snapshot_name,
        has_resume_snapshot=bool(app_row.resume_snapshot_stored),
        cover_letter=app_row.cover_letter,
        submitted_qa=qa_pairs,
        confirmation_id=app_row.confirmation_id,
        applied_at=app_row.applied_at,
        applied_hour_ist=app_row.applied_hour_ist,
        had_referral=bool(app_row.had_referral),
        source_snapshot=app_row.source_snapshot or "",
        days_to_response=app_row.days_to_response,
        follow_up_at=app_row.follow_up_at,
        notes=app_row.notes,
        updated_at=app_row.updated_at,
    )


@router.get("/meta")
def get_jobs_meta(session: Session = Depends(get_session)) -> dict[str, object]:
    """Return dynamic SQLite-computed source facets across active Job.source and linked JobSource rows."""
    jobs = session.exec(select(Job).where(Job.is_active == True)).all()  # noqa: E712
    active_job_ids = {j.id for j in jobs if j.id is not None}
    job_sources = session.exec(select(JobSource)).all()
    job_ids_by_key: dict[str, set[int]] = {}
    for j in jobs:
        if j.id is None:
            continue
        for k in _source_keys_for_record(j.source, getattr(j, "sub_source", None), j.ats_type):
            job_ids_by_key.setdefault(k, set()).add(j.id)
    for js in job_sources:
        if js.job_id not in active_job_ids:
            continue
        for k in _source_keys_for_record(js.source_name, getattr(js, "sub_source", None), ""):
            job_ids_by_key.setdefault(k, set()).add(js.job_id)

    group_order = {"Direct ATS": 0, "Enterprise Portals": 1, "Email Alerts": 2, "Search / Other": 3}
    facets = []
    for k, ids in job_ids_by_key.items():
        if not ids:
            continue
        label, group = _facet_label_and_group(k)
        facets.append({"key": k, "label": label, "group": group, "count": len(ids)})
    facets.sort(key=lambda f: (group_order.get(f["group"], 9), -int(f["count"]), str(f["label"])))
    return {"total_jobs": len(jobs), "source_facets": facets}


@router.get("", response_model=list[JobRead])
def list_jobs(
    q: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    ats_type: Optional[str] = Query(default=None),
    work_mode: Optional[str] = Query(default=None),
    source: Optional[str] = Query(default=None),
    sources: Optional[list[str]] = Query(default=None),
    min_score: Optional[int] = Query(default=None, ge=0, le=100),
    sort: str = Query(default="updated_desc"),
    exclude_rejected: bool = Query(default=False),
    include_jd: bool = Query(default=True),
    include_inactive: bool = Query(default=False),
    limit: Optional[int] = Query(default=None, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> list[JobRead]:
    stmt = select(Job)
    if not include_inactive:
        stmt = stmt.where(Job.is_active == True)  # noqa: E712
    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        if statuses:
            stmt = stmt.where(Job.status.in_(statuses))  # type: ignore[attr-defined]
    elif exclude_rejected:
        stmt = stmt.where(Job.status.notin_(["rejected", "withdrawn", "ghosted"]))  # type: ignore[attr-defined]
    if ats_type:
        stmt = stmt.where(Job.ats_type == ats_type.strip().lower())
    if work_mode:
        stmt = stmt.where(Job.work_mode == work_mode.strip().lower())
    if min_score is not None:
        stmt = stmt.where(Job.match_score >= min_score)

    if sort == "score_desc":
        stmt = stmt.order_by(Job.match_score.desc(), Job.updated_at.desc())
    elif sort == "discovered_desc":
        stmt = stmt.order_by(Job.discovered_at.desc())
    elif sort == "company_asc":
        stmt = stmt.order_by(Job.company_name.asc(), Job.title.asc())
    else:
        stmt = stmt.order_by(Job.updated_at.desc())

    rows = session.exec(stmt).all()
    selected_sources = _parse_sources_filter(sources, source)
    if selected_sources:
        sel_set = set(selected_sources)
        js_by_job: dict[int, set[str]] = {}
        for js in session.exec(select(JobSource)).all():
            js_by_job.setdefault(js.job_id, set()).update(
                _source_keys_for_record(js.source_name, getattr(js, "sub_source", None), "")
            )
        rows = [
            r
            for r in rows
            if (
                _source_keys_for_record(r.source, getattr(r, "sub_source", None), r.ats_type)
                | (js_by_job.get(r.id, set()) if r.id is not None else set())
            )
            & sel_set
        ]
    if q:
        needle = q.strip().lower()
        rows = [
            r for r in rows
            if needle in r.title.lower()
            or needle in r.company_name.lower()
            or needle in r.location.lower()
            or needle in r.tags_csv.lower()
            or needle in r.jd_raw.lower()
        ]
    result_items = [job_to_read(r, include_jd=include_jd) for r in rows]
    # Apply subtle bounded [-bound, +bound] Star/Skip feedback loop at read time (keeps Scoring v5 weights untouched!)
    pcfg = get_personal_config(session)
    co_w, kw_w = compute_feedback_profile(session)
    if co_w or kw_w:
        for item in result_items:
            _apply_feedback_adjustment(item, co_w, kw_w, pcfg)
    if sort == "acceptability_desc":
        result_items.sort(key=lambda item: (item.match_details.acceptance_score, item.match_score), reverse=True)
    if offset:
        result_items = result_items[offset:]
    if limit is not None:
        result_items = result_items[:limit]
    return result_items


@router.post("/enrich-by-url", response_model=JobRead)
def enrich_job_by_url(payload: JobCreate, session: Session = Depends(get_session)) -> JobRead:
    """Extension v0.3: update an existing tracked job with its full real DOM JD & re-score."""
    canon_url = canonicalize_url(payload.url)
    dedup_hash = compute_dedup_hash(payload.company_name, payload.title, payload.location)
    job = session.exec(
        select(Job).where((Job.canonical_url == canon_url) | (Job.dedup_hash == dedup_hash))
    ).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found in tracker yet.")
    if payload.jd_raw and len(payload.jd_raw.strip()) > len((job.jd_raw or "").strip()):
        job.jd_raw = payload.jd_raw.strip()
    if payload.location and not job.location:
        job.location = payload.location.strip()
    profile = session.get(Profile, 1)
    existing_meta = json.loads(job.match_details_json or "{}")
    score, details = score_job(
        profile,
        company_name=job.company_name,
        title=job.title,
        location=job.location,
        work_mode=job.work_mode,
        jd_raw=job.jd_raw,
        salary_text=job.salary_text,
        date_posted=job.date_posted,
        primary_apply_kind=job.primary_apply_kind or "board",
        company_type=job.company_type or "unknown",
        existing_ai_verdict=existing_meta.get("ai_verdict"),
    )
    job.match_score = score
    job.match_details_json = json.dumps(details)
    job.updated_at = utcnow()
    session.add(job)
    session.commit()
    session.refresh(job)
    return job_to_read(job)


@router.post("/recheck-liveness")
def recheck_liveness_endpoint(
    limit: int = Query(default=30, ge=1, le=30),
    min_age_days: int = Query(default=14, ge=1, le=180),
    session: Session = Depends(get_session),
) -> dict[str, object]:
    """Targeted manual liveness check for up to 30 older (>14d) or undated active jobs."""
    from ..services.jd_enricher import recheck_older_jobs_liveness

    return recheck_older_jobs_liveness(session, limit=limit, min_age_days=min_age_days)


@router.get("/export/csv")
def export_jobs_csv(session: Session = Depends(get_session)) -> StreamingResponse:
    rows = session.exec(select(Job).order_by(Job.updated_at.desc())).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "ID", "Company", "Title", "Status", "Match Score", "ATS", "Work Mode",
        "Location", "Salary", "Source", "URL", "Applied At", "Follow Up At", "Notes",
    ])
    for r in rows:
        writer.writerow([
            _safe_csv_cell(r.id),
            _safe_csv_cell(r.company_name),
            _safe_csv_cell(r.title),
            _safe_csv_cell(r.status),
            _safe_csv_cell(r.match_score),
            _safe_csv_cell(r.ats_type),
            _safe_csv_cell(r.work_mode),
            _safe_csv_cell(r.location),
            _safe_csv_cell(r.salary_text),
            _safe_csv_cell(r.source),
            _safe_csv_cell(r.canonical_url),
            _safe_csv_cell(r.applied_at.isoformat() if r.applied_at else ""),
            _safe_csv_cell(r.follow_up_at.isoformat() if r.follow_up_at else ""),
            _safe_csv_cell(r.notes),
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="job_tracker_export.csv"'},
    )


@router.post("/detect-ats")
def detect_ats_endpoint(url: str = Query(...)) -> dict[str, str]:
    canon = canonicalize_url(url)
    return {"canonical_url": canon, "ats_type": detect_ats_type(canon)}


@router.post("", response_model=JobRead, status_code=201)
def create_job(payload: JobCreate, session: Session = Depends(get_session)) -> JobRead:
    canon_url = canonicalize_url(payload.url)
    if not canon_url:
        raise HTTPException(status_code=400, detail="A valid job URL is required.")
    dedup_hash = compute_dedup_hash(payload.company_name, payload.title, payload.location)

    duplicate = session.exec(
        select(Job).where((Job.canonical_url == canon_url) | (Job.dedup_hash == dedup_hash))
    ).first()
    if duplicate:
        raise HTTPException(
            status_code=409,
            detail=f"Duplicate job already tracked: {duplicate.title} at {duplicate.company_name} (ID {duplicate.id})",
        )

    ats_type = payload.ats_type or detect_ats_type(canon_url)
    work_mode = payload.work_mode or infer_work_mode(payload.location, payload.jd_raw)
    company = session.exec(select(Company).where(Company.name == payload.company_name.strip())).first()
    profile = session.get(Profile, 1)
    score, details = score_job(
        profile,
        company_name=payload.company_name,
        title=payload.title,
        location=payload.location,
        work_mode=work_mode,
        jd_raw=payload.jd_raw,
    )

    now = utcnow()
    norm_loc = normalize_bengaluru_location(payload.location)
    clean_title = strip_title_job_id(payload.title.strip()) or payload.title.strip()
    enr = build_job_enrichment(
        company_name=payload.company_name.strip(),
        title=clean_title,
        jd_raw=payload.jd_raw.strip(),
        salary_text=payload.salary_text.strip(),
        discovered_at=now,
    )
    job = Job(
        company_id=company.id if company else None,
        company_name=payload.company_name.strip(),
        title=clean_title,
        location=norm_loc,
        work_mode=work_mode,
        salary_text=payload.salary_text.strip(),
        salary_min=payload.salary_min,
        salary_max=payload.salary_max,
        salary_currency=payload.salary_currency.strip(),
        seniority=payload.seniority.strip(),
        canonical_url=canon_url,
        apply_url=canonicalize_url(payload.apply_url) or canon_url,
        dedup_hash=dedup_hash,
        source=payload.source.strip() or "manual",
        ats_type=ats_type,
        jd_raw=payload.jd_raw.strip(),
        status=payload.status,
        match_score=score,
        match_details_json=json.dumps(details),
        enrichment_json=json.dumps(enr),
        first_seen_at=now,
        tags_csv=payload.tags_csv.strip(),
        notes=payload.notes.strip(),
        follow_up_at=payload.follow_up_at,
        applied_at=now if payload.status == "applied" else None,
        discovered_at=now,
        updated_at=now,
    )
    session.add(job)
    session.flush()
    session.add(
        TimelineEvent(
            job_id=job.id,  # type: ignore[arg-type]
            event_type="created",
            summary=f"Added via {job.source} ({job.ats_type}).",
        )
    )
    session.commit()
    session.refresh(job)
    return job_to_read(job)


@router.post("/bulk-status")
def bulk_update_status(payload: BulkStatusUpdate, session: Session = Depends(get_session)) -> dict[str, int]:
    now = utcnow()
    updated = 0
    for jid in payload.job_ids:
        job = session.get(Job, jid)
        if not job or job.status == payload.status:
            continue
        prev = job.status
        job.status = payload.status
        job.updated_at = now
        if payload.status == "applied" and not job.applied_at:
            job.applied_at = now
        session.add(job)
        session.add(
            TimelineEvent(
                job_id=job.id,  # type: ignore[arg-type]
                event_type="status_change",
                summary=f"Status changed from '{prev}' to '{payload.status}'.",
            )
        )
        updated += 1
    session.commit()
    return {"updated": updated}


@router.get("/{job_id}", response_model=JobDetailRead)
def get_job_detail(job_id: int, session: Session = Depends(get_session)) -> JobDetailRead:
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    app_row = session.exec(select(Application).where(Application.job_id == job_id)).first()
    events = session.exec(
        select(TimelineEvent).where(TimelineEvent.job_id == job_id).order_by(TimelineEvent.occurred_at.desc())
    ).all()
    contacts = session.exec(select(Contact).where(Contact.job_id == job_id)).all()
    sources = session.exec(select(JobSource).where(JobSource.job_id == job_id).order_by(JobSource.seen_at.desc())).all()
    base = job_to_read(job)
    if base.status == "discovered":
        pcfg = get_personal_config(session)
        co_w, kw_w = compute_feedback_profile(session)
        _apply_feedback_adjustment(base, co_w, kw_w, pcfg)
    return JobDetailRead(
        **base.model_dump(),
        application=app_to_read(app_row) if app_row else None,
        timeline=[TimelineEventRead.model_validate(e, from_attributes=True) for e in events],
        contacts=[ContactRead.model_validate(c, from_attributes=True) for c in contacts],
        sources=[JobSourceRead.model_validate(s, from_attributes=True) for s in sources],
    )


@router.patch("/{job_id}", response_model=JobRead)
def update_job(job_id: int, payload: JobUpdate, session: Session = Depends(get_session)) -> JobRead:
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    prev_status = job.status
    rescore_needed = False

    if payload.company_name is not None:
        job.company_name = payload.company_name.strip()
        rescore_needed = True
    if payload.title is not None:
        job.title = payload.title.strip()
        rescore_needed = True
    if payload.url is not None:
        canon = canonicalize_url(payload.url)
        existing = session.exec(select(Job).where(Job.canonical_url == canon, Job.id != job_id)).first()
        if existing:
            raise HTTPException(status_code=409, detail="Another job already uses that URL.")
        job.canonical_url = canon
        if payload.ats_type is None:
            job.ats_type = detect_ats_type(canon)
    if payload.apply_url is not None:
        job.apply_url = canonicalize_url(payload.apply_url)
    if payload.location is not None:
        job.location = payload.location.strip()
        rescore_needed = True
    if payload.work_mode is not None:
        job.work_mode = payload.work_mode
        rescore_needed = True
    if payload.salary_text is not None:
        job.salary_text = payload.salary_text.strip()
    if payload.salary_min is not None:
        job.salary_min = payload.salary_min
    if payload.salary_max is not None:
        job.salary_max = payload.salary_max
    if payload.salary_currency is not None:
        job.salary_currency = payload.salary_currency.strip()
    if payload.seniority is not None:
        job.seniority = payload.seniority.strip()
    if payload.ats_type is not None:
        job.ats_type = payload.ats_type
    if payload.jd_raw is not None:
        job.jd_raw = payload.jd_raw.strip()
        rescore_needed = True
    if payload.tags_csv is not None:
        job.tags_csv = payload.tags_csv.strip()
    if payload.notes is not None:
        job.notes = payload.notes.strip()
    if payload.follow_up_at is not None:
        job.follow_up_at = payload.follow_up_at
    if payload.applied_at is not None:
        job.applied_at = payload.applied_at
    if payload.status is not None:
        job.status = payload.status
        if payload.status == "applied" and not job.applied_at:
            job.applied_at = utcnow()
        elif payload.status in {"discovered", "shortlisted", "tailored", "skipped"} and payload.applied_at is None:
            job.applied_at = None

    if rescore_needed:
        job.dedup_hash = compute_dedup_hash(job.company_name, job.title, job.location)
        profile = session.get(Profile, 1)
        try:
            existing_meta = json.loads(job.match_details_json or "{}")
            existing_av = existing_meta.get("ai_verdict") if isinstance(existing_meta, dict) else None
        except (json.JSONDecodeError, TypeError):
            existing_av = None
        score, details = score_job(
            profile,
            company_name=job.company_name,
            title=job.title,
            location=job.location,
            work_mode=job.work_mode,
            jd_raw=job.jd_raw,
            salary_text=job.salary_text,
            date_posted=job.date_posted,
            primary_apply_kind=job.primary_apply_kind or "board",
            company_type=job.company_type or "unknown",
            existing_ai_verdict=existing_av if isinstance(existing_av, dict) else None,
        )
        job.match_score = score
        job.match_details_json = json.dumps(details)

    job.updated_at = utcnow()
    session.add(job)
    if job.status != prev_status:
        session.add(
            TimelineEvent(
                job_id=job.id,  # type: ignore[arg-type]
                event_type="status_change",
                summary=f"Status changed from '{prev_status}' to '{job.status}'.",
            )
        )
    session.commit()
    session.refresh(job)
    result = job_to_read(job)
    if result.status == "discovered":
        pcfg = get_personal_config(session)
        co_w, kw_w = compute_feedback_profile(session)
        _apply_feedback_adjustment(result, co_w, kw_w, pcfg)
    return result


@router.post("/{job_id}/enrich")
def enrich_single_job_endpoint(job_id: int, session: Session = Depends(get_session)) -> dict[str, object]:
    """Attempt polite official-source full-JD enrichment for one job; never raises 500 on fetch failures."""
    from ..services.jd_enricher import try_enrich_single_job

    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    profile = session.get(Profile, 1)
    try:
        enriched, is_dead, source_used = try_enrich_single_job(session, job, profile)
    except Exception:
        session.rollback()
        enriched, is_dead, source_used = False, False, "error"
    session.refresh(job)
    if enriched:
        reason = f"Enriched full JD from {source_used}."
    elif is_dead:
        reason = f"Posting returned closed/404 from {source_used} and was marked inactive."
    elif source_used == "skipped_board":
        reason = "Blocked or aggregator host is not fetched automatically — paste JD manually."
    elif source_used == "skipped_non_direct":
        reason = "Non-direct posting cannot be fetched automatically — paste JD manually."
    elif source_used == "cooldown":
        reason = "Domain is currently in rate-limit cooldown — try again later or paste JD manually."
    elif source_used.startswith("http_"):
        reason = f"Remote server returned {source_used.upper().replace('_', ' ')} — paste JD manually."
    elif source_used == "error":
        reason = "Could not fetch full JD from source — paste JD manually."
    else:
        reason = "No fuller JD found on the official posting page — paste JD manually."
    job_read = job_to_read(job)
    if job_read.status == "discovered":
        pcfg = get_personal_config(session)
        co_w, kw_w = compute_feedback_profile(session)
        _apply_feedback_adjustment(job_read, co_w, kw_w, pcfg)
    return {
        "enriched": bool(enriched),
        "reason": reason,
        "source": source_used,
        "jd_len": len((job.jd_raw or "").strip()),
        "job": job_read,
    }


@router.post("/{job_id}/events", response_model=TimelineEventRead, status_code=201)
def add_timeline_event(
    job_id: int, payload: TimelineEventCreate, session: Session = Depends(get_session)
) -> TimelineEventRead:
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    ev = TimelineEvent(
        job_id=job_id,
        event_type=payload.event_type.strip() or "note",
        summary=payload.summary.strip(),
        occurred_at=utcnow(),
    )
    job.updated_at = utcnow()
    session.add(ev)
    session.add(job)
    session.commit()
    session.refresh(ev)
    return TimelineEventRead.model_validate(ev, from_attributes=True)


@router.delete("/{job_id}/events/{event_id}", status_code=204)
def delete_timeline_event(job_id: int, event_id: int, session: Session = Depends(get_session)) -> None:
    ev = session.get(TimelineEvent, event_id)
    if not ev or ev.job_id != job_id:
        raise HTTPException(status_code=404, detail="Timeline event not found")
    session.delete(ev)
    session.commit()


@router.post("/import-alert", response_model=AlertImportResponse)
def import_job_alert(payload: AlertImportRequest, session: Session = Depends(get_session)) -> AlertImportResponse:
    candidates = extract_job_candidates_from_alert(payload.raw_content)
    profile = session.get(Profile, 1)
    now = utcnow()
    added = 0
    skipped = 0
    items: list[AlertImportedItem] = []

    for c in candidates:
        canon_url = canonicalize_url(c["url"])
        existing = session.exec(select(Job).where(Job.canonical_url == canon_url)).first()
        if existing:
            skipped += 1
            items.append(AlertImportedItem(
                id=existing.id,
                url=canon_url,
                title=existing.title,
                company_name=existing.company_name,
                ats_type=existing.ats_type,
                status="duplicate",
            ))
            continue

        dedup_hash = compute_dedup_hash(c["company_name"], c["title"], "")
        score, details = score_job(
            profile,
            company_name=c["company_name"],
            title=c["title"],
            location="",
            work_mode="unknown",
            jd_raw="",
        )
        job = Job(
            company_name=c["company_name"],
            title=c["title"],
            location="",
            work_mode="unknown",
            canonical_url=canon_url,
            apply_url=canon_url,
            dedup_hash=dedup_hash,
            source="email",
            ats_type=c["ats_type"],
            jd_raw="",
            status=payload.default_status,
            match_score=score,
            match_details_json=json.dumps(details),
            notes="Imported from job alert email — open posting & clip JD for full match scoring.",
            discovered_at=now,
            updated_at=now,
        )
        session.add(job)
        session.flush()
        session.add(TimelineEvent(
            job_id=job.id,  # type: ignore[arg-type]
            event_type="email",
            summary=f"Imported from pasted job alert email ({job.ats_type}).",
            occurred_at=now,
        ))
        added += 1
        items.append(AlertImportedItem(
            id=job.id,
            url=canon_url,
            title=job.title,
            company_name=job.company_name,
            ats_type=job.ats_type,
            status="added",
        ))

    session.commit()
    return AlertImportResponse(
        found_urls=len(candidates),
        added=added,
        skipped_duplicates=skipped,
        items=items,
    )


@router.post("/{job_id}/tailor", response_model=TailorResponse)
def tailor_job(job_id: int, session: Session = Depends(get_session)) -> TailorResponse:
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    profile = session.get(Profile, 1)
    resumes = session.exec(select(ResumeVariant).order_by(ResumeVariant.is_default.desc())).all()
    pack = generate_tailoring_pack(job, profile, list(resumes))
    return TailorResponse(**pack)


@router.get("/{job_id}/tailored-resume", response_class=HTMLResponse)
def get_tailored_resume_html(job_id: int, session: Session = Depends(get_session)) -> HTMLResponse:
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    profile = session.get(Profile, 1)
    resumes = session.exec(select(ResumeVariant).order_by(ResumeVariant.is_default.desc())).all()
    pack = generate_tailoring_pack(job, profile, list(resumes))
    return HTMLResponse(content=render_printable_resume_html(job, profile, pack))


@router.delete("/{job_id}", status_code=204)
def delete_job(job_id: int, session: Session = Depends(get_session)) -> None:
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    session.delete(job)
    session.commit()
