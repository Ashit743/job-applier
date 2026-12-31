import csv
import io
import json
import shutil
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlmodel import Session, select

from ..config import RESUMES_DIR, SNAPSHOTS_DIR
from ..database import DB_WRITE_LOCK, get_session
from ..models import Application, Company, Contact, Job, JobSource, Profile, ResumeVariant, TimelineEvent, utcnow
from ..serializers import app_to_read, job_to_read, parse_json_dict as _parse_json_dict
from ..schemas import (
    AlertImportedItem,
    AlertImportRequest,
    AlertImportResponse,
    ApplicationRead,
    BulkApplyRequest,
    BulkApplyResponse,
    BulkStatusUpdate,
    ContactRead,
    JobCreate,
    JobDetailRead,
    JobRead,
    JobSourceRead,
    JobUpdate,
    MatchDetails,
    QAPair,
    SkipReason,
    TailorResponse,
    TimelineEventCreate,
    TimelineEventRead,
)
from ..services.alert_parser import extract_job_candidates_from_alert
from ..services.app_config import get_personal_config
from ..services.ats import canonicalize_url, compute_dedup_hash, detect_ats_type, infer_work_mode, normalize_bengaluru_location, strip_title_job_id
from ..services.company_intel import build_job_enrichment, canonicalize_company_name, compute_freshness_flag, compute_jd_fingerprint, normalize_comp_tier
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


def _preserve_embedding_sim(meta: dict[str, object]) -> Optional[float]:
    raw = meta.get("embedding_sim")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    return None


_APPLIED_OR_BEYOND_STATUSES = {"applied", "assessment", "screening", "interview", "offer", "rejected", "ghosted", "withdrawn"}
_POST_APPLY_RESPONSE_STAGES = {"assessment", "screening", "interview", "offer", "rejected"}
_IST_TZ = timezone(timedelta(hours=5, minutes=30))
_LOW_ROI_SOURCE_WARNINGS: dict[str, str] = {
    "jibe_official": "Low ROI / brittle enterprise portal scraper — verify postings manually before prioritizing.",
    "jsearch": "Low ROI metered aggregator (RapidAPI) — lower precision and yield than Direct ATS sync.",
}


class BulkStatusUpdateWithReason(BulkStatusUpdate):
    skip_reason: Optional[SkipReason] = None


def _to_utc_dt(dt):
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _default_referral_followup_ist(now_utc: datetime) -> datetime:
    """Default follow-up for referral_requested: +3 calendar days at 10:00 AM IST, stored in UTC."""
    ist_now = _to_utc_dt(now_utc).astimezone(_IST_TZ)
    target_ist = (ist_now + timedelta(days=3)).replace(hour=10, minute=0, second=0, microsecond=0)
    return target_ist.astimezone(timezone.utc)


def _get_default_resume_variant(session: Session) -> Optional[ResumeVariant]:
    return session.exec(
        select(ResumeVariant)
        .where(ResumeVariant.is_default == True)  # noqa: E712
        .order_by(ResumeVariant.created_at.desc())
    ).first()


def _sync_application_lifecycle(
    session: Session,
    job: Job,
    *,
    prev_status: str,
    new_status: str,
    now,
    edited_applied_at: bool = False,
    default_resume: Optional[ResumeVariant] = None,
) -> None:
    """Keep Application row, IST apply hour, default resume, and days_to_response consistent."""
    if job.id is None:
        return
    should_sync_applied = job.applied_at is not None and (new_status == "applied" or edited_applied_at)
    should_compute_response = prev_status == "applied" and new_status in _POST_APPLY_RESPONSE_STAGES and new_status != prev_status
    if not should_sync_applied and not should_compute_response:
        return

    app_row = session.exec(select(Application).where(Application.job_id == job.id)).first()
    ref_applied = job.applied_at if (should_sync_applied and job.applied_at is not None) else (
        app_row.applied_at if (app_row is not None and app_row.applied_at is not None) else job.applied_at
    )
    if ref_applied is None:
        return

    hr_ist = _to_utc_dt(ref_applied).astimezone(_IST_TZ).hour
    days_diff: Optional[int] = None
    if should_compute_response:
        days_diff = max(0, (_to_utc_dt(now) - _to_utc_dt(ref_applied)).days)

    if app_row is None and job.status in _APPLIED_OR_BEYOND_STATUSES:
        rv = default_resume
        app_row = Application(
            job_id=job.id,
            resume_variant_id=rv.id if rv is not None else None,
            resume_snapshot_name=(rv.file_name or rv.name) if rv is not None else "",
            applied_at=ref_applied,
            applied_hour_ist=hr_ist,
            source_snapshot=job.source or "",
            days_to_response=days_diff,
            updated_at=now,
        )
        session.add(app_row)
    elif app_row is not None:
        changed = False
        if should_sync_applied:
            app_row.applied_at = job.applied_at
            if edited_applied_at or app_row.applied_hour_ist is None:
                app_row.applied_hour_ist = hr_ist
            if not app_row.source_snapshot and job.source:
                app_row.source_snapshot = job.source
            if app_row.resume_variant_id is None and new_status == "applied" and default_resume is not None:
                app_row.resume_variant_id = default_resume.id
                if not app_row.resume_snapshot_name:
                    app_row.resume_snapshot_name = default_resume.file_name or default_resume.name
            changed = True
        if should_compute_response and app_row.days_to_response is None and days_diff is not None:
            app_row.days_to_response = days_diff
            changed = True
        if changed:
            app_row.updated_at = now
            session.add(app_row)


def _apply_feedback_adjustment(
    item: JobRead, co_w, kw_w, pcfg, *, profile_skills: str | None = None
) -> JobRead:
    """Apply subtle bounded [-bound, +bound] Star/Skip feedback loop at read time (never modifies hard-gated rows)."""
    if (
        item.company_type == "service"
        or item.match_details.blocked
        or item.match_details.acceptance_score <= 25
    ):
        return item
    if (co_w or kw_w) and item.status == "discovered":
        adj, f_reason = feedback_adjustment(
            item.company_name, item.title, co_w, kw_w, cfg=pcfg, profile_skills=profile_skills
        )
        if adj != 0:
            item.match_details.acceptance_score = max(0, min(100, item.match_details.acceptance_score + adj))
            if f_reason:
                item.match_details.acceptance_reasons.append(f_reason)
    return item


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
        warning = _LOW_ROI_SOURCE_WARNINGS.get(k)
        facets.append({
            "key": k,
            "label": label,
            "group": group,
            "count": len(ids),
            "low_roi": warning is not None,
            "warning": warning,
        })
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
    pcfg = get_personal_config(session)
    result_items = [job_to_read(r, include_jd=include_jd, cfg=pcfg, recompute_enrichment=False) for r in rows]
    # Apply subtle bounded [-bound, +bound] Star/Skip feedback loop at read time (keeps Scoring v6 weights untouched)
    co_w, kw_w = compute_feedback_profile(session)
    if co_w or kw_w:
        prof = session.get(Profile, 1)
        prof_skills = prof.skills_json if prof is not None else None
        for item in result_items:
            _apply_feedback_adjustment(item, co_w, kw_w, pcfg, profile_skills=prof_skills)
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
    pcfg = get_personal_config(session)
    existing_meta = _parse_json_dict(job.match_details_json)
    existing_av = existing_meta.get("ai_verdict")
    existing_av_dict = existing_av if isinstance(existing_av, dict) else None
    existing_enr = _parse_json_dict(job.enrichment_json)
    enr = build_job_enrichment(
        company_name=job.company_name,
        title=job.title,
        jd_raw=job.jd_raw,
        salary_text=job.salary_text,
        date_posted=job.date_posted,
        discovered_at=job.discovered_at,
        repost_count=int(job.repost_count or 0),
        seen_count=int(job.seen_count or 1),
        existing=existing_enr,
        ai_verdict=existing_av_dict,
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
        primary_apply_kind=job.primary_apply_kind or "board",
        company_type=job.company_type or "unknown",
        existing_ai_verdict=existing_av_dict,
        comp_tier=str(enr.get("comp_tier") or ""),
        est_25l_plus=bool(enr.get("est_25l_plus", False)),
        embedding_sim=_preserve_embedding_sim(existing_meta),
        cfg=pcfg,
    )
    job.match_score = score
    job.match_details_json = json.dumps(details)
    job.enrichment_json = json.dumps(enr)
    job.updated_at = utcnow()
    session.add(job)
    session.commit()
    session.refresh(job)
    return job_to_read(job, cfg=pcfg)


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
    pcfg = get_personal_config(session)
    now = utcnow()
    norm_loc = normalize_bengaluru_location(payload.location)
    clean_title = strip_title_job_id(payload.title.strip()) or payload.title.strip()
    clean_company = payload.company_name.strip()
    clean_jd = payload.jd_raw.strip()
    clean_salary = payload.salary_text.strip()
    enr = build_job_enrichment(
        company_name=clean_company,
        title=clean_title,
        jd_raw=clean_jd,
        salary_text=clean_salary,
        discovered_at=now,
        cfg=pcfg,
    )
    score, details = score_job(
        profile,
        company_name=clean_company,
        title=clean_title,
        location=norm_loc,
        work_mode=work_mode,
        jd_raw=clean_jd,
        salary_text=clean_salary,
        comp_tier=str(enr.get("comp_tier") or ""),
        est_25l_plus=bool(enr.get("est_25l_plus", False)),
        cfg=pcfg,
    )
    job = Job(
        company_id=company.id if company else None,
        company_name=clean_company,
        title=clean_title,
        location=norm_loc,
        work_mode=work_mode,
        salary_text=clean_salary,
        salary_min=payload.salary_min,
        salary_max=payload.salary_max,
        salary_currency=payload.salary_currency.strip(),
        seniority=payload.seniority.strip(),
        canonical_url=canon_url,
        apply_url=canonicalize_url(payload.apply_url) or canon_url,
        dedup_hash=dedup_hash,
        source=payload.source.strip() or "manual",
        ats_type=ats_type,
        jd_raw=clean_jd,
        status=payload.status,
        match_score=score,
        match_details_json=json.dumps(details),
        enrichment_json=json.dumps(enr),
        first_seen_at=now,
        tags_csv=payload.tags_csv.strip(),
        notes=payload.notes.strip(),
        follow_up_at=(
            payload.follow_up_at
            if payload.follow_up_at is not None
            else (_default_referral_followup_ist(now) if payload.status == "referral_requested" else None)
        ),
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
    if job.status == "referral_requested":
        session.add(
            TimelineEvent(
                job_id=job.id,  # type: ignore[arg-type]
                event_type="referral_requested",
                summary="Asked for referral.",
            )
        )
    session.commit()
    session.refresh(job)
    return job_to_read(job, cfg=pcfg)


@router.post("/bulk-status")
def bulk_update_status(
    payload: BulkStatusUpdateWithReason, session: Session = Depends(get_session)
) -> dict[str, int]:
    now = utcnow()
    updated = 0
    default_rv = _get_default_resume_variant(session) if payload.status == "applied" else None
    for jid in payload.job_ids:
        job = session.get(Job, jid)
        if not job:
            continue
        if job.status == payload.status:
            if (
                payload.status == "skipped"
                and payload.skip_reason is not None
                and (job.skip_reason or "") != payload.skip_reason
            ):
                job.skip_reason = payload.skip_reason
                job.updated_at = now
                session.add(job)
                updated += 1
            continue
        prev = job.status
        job.status = payload.status
        job.updated_at = now
        if payload.status == "applied" and not job.applied_at:
            job.applied_at = now
        elif payload.status == "referral_requested" and (
            job.follow_up_at is None or _to_utc_dt(job.follow_up_at) <= now
        ):
            job.follow_up_at = _default_referral_followup_ist(now)
        if payload.status == "skipped":
            if payload.skip_reason is not None:
                job.skip_reason = payload.skip_reason
        else:
            job.skip_reason = ""
        session.add(job)
        _sync_application_lifecycle(
            session,
            job,
            prev_status=prev,
            new_status=payload.status,
            now=now,
            default_resume=default_rv,
        )
        if payload.status == "referral_requested":
            session.add(
                TimelineEvent(
                    job_id=job.id,  # type: ignore[arg-type]
                    event_type="referral_requested",
                    summary=f"Asked for referral (from '{prev}').",
                )
            )
        else:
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


def _parse_follow_up_date(raw: Optional[str]) -> Optional[datetime]:
    val = (raw or "").strip()
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid follow_up_date '{val}': expected ISO date or datetime.") from exc
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


@router.post("/bulk-apply", response_model=BulkApplyResponse)
def bulk_apply_jobs(
    payload: BulkApplyRequest, session: Session = Depends(get_session)
) -> BulkApplyResponse:
    """Mark multiple jobs applied in one atomic SQLite transaction with immutable resume snapshots."""
    follow_up_dt = _parse_follow_up_date(payload.follow_up_date)
    rv: Optional[ResumeVariant] = None
    if payload.resume_id is not None:
        rv = session.get(ResumeVariant, payload.resume_id)
        if not rv:
            raise HTTPException(status_code=404, detail="Selected resume variant not found")
    else:
        rv = _get_default_resume_variant(session)

    # Deduplicate job IDs while preserving caller order.
    unique_ids: list[int] = list(dict.fromkeys(payload.job_ids))
    now = utcnow()
    note_text = (payload.notes or "").strip()
    updated = 0
    failed: list[int] = []
    skipped: list[int] = []

    with DB_WRITE_LOCK:
        for jid in unique_ids:
            job = session.get(Job, jid)
            if not job:
                failed.append(jid)
                continue
            if job.status == "applied":
                skipped.append(jid)
                continue

            prev = job.status
            job.status = "applied"
            job.skip_reason = ""
            job.applied_at = job.applied_at or now
            if follow_up_dt is not None:
                job.follow_up_at = follow_up_dt
            if note_text:
                job.notes = f"{job.notes}\n{note_text}".strip() if (job.notes or "").strip() else note_text
            job.updated_at = now

            app_row = session.exec(select(Application).where(Application.job_id == jid)).first()
            if not app_row:
                app_row = Application(job_id=jid)

            if rv is not None and (
                payload.resume_id is not None or app_row.resume_variant_id is None
            ) and app_row.resume_variant_id != rv.id:
                app_row.resume_variant_id = rv.id
                app_row.resume_snapshot_name = rv.file_name or rv.name
                if rv.stored_name:
                    src = (RESUMES_DIR / rv.stored_name).resolve()
                    if RESUMES_DIR.resolve() in src.parents and src.exists():
                        SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
                        snap_name = f"job{jid}_{uuid4().hex[:10]}{src.suffix}"
                        shutil.copy2(src, SNAPSHOTS_DIR / snap_name)
                        app_row.resume_snapshot_stored = snap_name

            app_row.applied_at = app_row.applied_at or job.applied_at
            if follow_up_dt is not None:
                app_row.follow_up_at = follow_up_dt
            if not app_row.source_snapshot:
                app_row.source_snapshot = job.source or ""
            if note_text:
                app_row.notes = f"{app_row.notes}\n{note_text}".strip() if (app_row.notes or "").strip() else note_text
            app_row.applied_hour_ist = _to_utc_dt(app_row.applied_at).astimezone(_IST_TZ).hour
            app_row.updated_at = now

            session.add(job)
            session.add(app_row)
            session.add(
                TimelineEvent(
                    job_id=jid,
                    event_type="applied",
                    summary=(
                        f"Application submitted via bulk apply "
                        f"(from '{prev}', snapshot: {app_row.resume_snapshot_name or 'none'})."
                    ),
                    occurred_at=now,
                )
            )
            updated += 1
        session.commit()

    return BulkApplyResponse(updated=updated, failed=failed, skipped=skipped)


@router.post("/rescore-all")
def rescore_all_jobs(session: Session = Depends(get_session)) -> dict[str, object]:
    """Fast local $0 rescore of all active jobs using Scoring v6 without deleting, deactivating, or calling Gemini."""
    with DB_WRITE_LOCK:
        profile = session.get(Profile, 1)
        warnings: list[str] = []
        if profile is None:
            warnings.append("Profile row (id=1) is missing — rescore ran with default/empty profile.")
        else:
            if profile.years_experience is None:
                warnings.append("Profile years_experience is unset — YoE gating and match scores may be distorted.")
            try:
                parsed_skills = json.loads(profile.skills_json or "[]")
                skills_list = [str(s).strip() for s in parsed_skills if str(s).strip()] if isinstance(parsed_skills, list) else []
            except (json.JSONDecodeError, TypeError):
                skills_list = []
            if len(skills_list) < 2:
                warnings.append(
                    f"Profile has only {len(skills_list)} skill(s) configured (expected >= 2) — match scores may be distorted."
                )
        pcfg = get_personal_config(session)
        jobs = session.exec(select(Job).where(Job.is_active == True)).all()  # noqa: E712

        before_match: list[int] = []
        after_match: list[int] = []
        before_acc: list[int] = []
        after_acc: list[int] = []

        for job in jobs:
            existing_meta = _parse_json_dict(job.match_details_json)
            existing_av = existing_meta.get("ai_verdict")
            existing_av_dict = existing_av if isinstance(existing_av, dict) else None
            existing_sim = _preserve_embedding_sim(existing_meta)
            raw_acc = existing_meta.get("acceptance_score")
            before_match.append(int(job.match_score or 0))
            before_acc.append(int(raw_acc) if isinstance(raw_acc, (int, float)) and not isinstance(raw_acc, bool) else 0)

            existing_enr = _parse_json_dict(job.enrichment_json)
            enr = build_job_enrichment(
                company_name=job.company_name,
                title=job.title,
                jd_raw=job.jd_raw,
                salary_text=job.salary_text,
                date_posted=job.date_posted,
                discovered_at=job.discovered_at,
                repost_count=int(job.repost_count or 0),
                seen_count=int(job.seen_count or 1),
                existing=existing_enr,
                ai_verdict=existing_av_dict,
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
                primary_apply_kind=job.primary_apply_kind or "board",
                company_type=job.company_type or "unknown",
                existing_ai_verdict=existing_av_dict,
                comp_tier=str(enr.get("comp_tier") or ""),
                est_25l_plus=bool(enr.get("est_25l_plus", False)),
                embedding_sim=existing_sim,
                cfg=pcfg,
            )
            job.match_score = score
            job.match_details_json = json.dumps(details)
            job.enrichment_json = json.dumps(enr)
            session.add(job)

            after_match.append(int(score))
            new_acc = details.get("acceptance_score") if isinstance(details, dict) else 0
            after_acc.append(int(new_acc) if isinstance(new_acc, (int, float)) and not isinstance(new_acc, bool) else 0)

        session.commit()
    count = len(jobs)
    return {
        "rescored": count,
        "avg_match_before": round(sum(before_match) / count, 2) if count else 0.0,
        "avg_match_after": round(sum(after_match) / count, 2) if count else 0.0,
        "avg_acc_before": round(sum(before_acc) / count, 2) if count else 0.0,
        "avg_acc_after": round(sum(after_acc) / count, 2) if count else 0.0,
        "score_version": "v6",
        "warnings": warnings,
    }


@router.get("/embeddings/status")
def get_embeddings_status_endpoint(session: Session = Depends(get_session)) -> dict[str, object]:
    from ..services import embeddings

    return embeddings.get_embeddings_status(session)


@router.post("/embeddings/compute")
def compute_embeddings_endpoint(
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
) -> dict[str, object]:
    from ..services import embeddings

    return embeddings.compute_missing_embeddings(session, limit=limit)


@router.get("/near-duplicates")
def get_near_duplicates_endpoint(
    jaccard_threshold: float = Query(default=0.75, ge=0.5, le=0.99),
    cosine_threshold: float = Query(default=0.92, ge=0.7, le=0.999),
    session: Session = Depends(get_session),
) -> dict[str, object]:
    from ..services import embeddings

    return embeddings.find_near_duplicate_clusters(
        session,
        jaccard_threshold=jaccard_threshold,
        cosine_threshold=cosine_threshold,
    )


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
    pcfg = get_personal_config(session)
    base = job_to_read(job, cfg=pcfg)
    if base.status == "discovered":
        co_w, kw_w = compute_feedback_profile(session)
        prof = session.get(Profile, 1)
        _apply_feedback_adjustment(base, co_w, kw_w, pcfg, profile_skills=prof.skills_json if prof is not None else None)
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
        rescore_needed = True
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
        elif payload.status in {"discovered", "shortlisted", "tailored", "referral_requested", "skipped"} and payload.applied_at is None:
            job.applied_at = None
    if payload.status is not None and payload.status != "skipped" and payload.status != prev_status:
        job.skip_reason = ""
    elif payload.skip_reason is not None:
        job.skip_reason = payload.skip_reason

    now = utcnow()
    if (
        payload.status == "referral_requested"
        and prev_status != "referral_requested"
        and payload.follow_up_at is None
        and (job.follow_up_at is None or _to_utc_dt(job.follow_up_at) <= now)
    ):
        job.follow_up_at = _default_referral_followup_ist(now)
    default_rv = _get_default_resume_variant(session) if payload.status == "applied" else None
    _sync_application_lifecycle(
        session,
        job,
        prev_status=prev_status,
        new_status=job.status,
        now=now,
        edited_applied_at=payload.applied_at is not None,
        default_resume=default_rv,
    )

    pcfg = get_personal_config(session)
    if rescore_needed:
        job.dedup_hash = compute_dedup_hash(job.company_name, job.title, job.location)
        job.jd_fingerprint = compute_jd_fingerprint(job.company_name, job.jd_raw)
        profile = session.get(Profile, 1)
        existing_meta = _parse_json_dict(job.match_details_json)
        existing_av = existing_meta.get("ai_verdict")
        existing_av_dict = existing_av if isinstance(existing_av, dict) else None
        existing_enr = _parse_json_dict(job.enrichment_json)
        enr = build_job_enrichment(
            company_name=job.company_name,
            title=job.title,
            jd_raw=job.jd_raw,
            salary_text=job.salary_text,
            date_posted=job.date_posted,
            discovered_at=job.discovered_at,
            repost_count=int(job.repost_count or 0),
            seen_count=int(job.seen_count or 1),
            existing=existing_enr,
            ai_verdict=existing_av_dict,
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
            primary_apply_kind=job.primary_apply_kind or "board",
            company_type=job.company_type or "unknown",
            existing_ai_verdict=existing_av_dict,
            comp_tier=str(enr.get("comp_tier") or ""),
            est_25l_plus=bool(enr.get("est_25l_plus", False)),
            embedding_sim=_preserve_embedding_sim(existing_meta),
            cfg=pcfg,
        )
        job.match_score = score
        job.match_details_json = json.dumps(details)
        job.enrichment_json = json.dumps(enr)

    job.updated_at = utcnow()
    session.add(job)
    if job.status != prev_status:
        if job.status == "referral_requested":
            session.add(
                TimelineEvent(
                    job_id=job.id,  # type: ignore[arg-type]
                    event_type="referral_requested",
                    summary=f"Asked for referral (from '{prev_status}').",
                )
            )
        else:
            session.add(
                TimelineEvent(
                    job_id=job.id,  # type: ignore[arg-type]
                    event_type="status_change",
                    summary=f"Status changed from '{prev_status}' to '{job.status}'.",
                )
            )
    session.commit()
    session.refresh(job)
    result = job_to_read(job, cfg=pcfg)
    if result.status == "discovered":
        co_w, kw_w = compute_feedback_profile(session)
        prof = session.get(Profile, 1)
        _apply_feedback_adjustment(result, co_w, kw_w, pcfg, profile_skills=prof.skills_json if prof is not None else None)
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
    pcfg = get_personal_config(session)
    job_read = job_to_read(job, cfg=pcfg)
    if job_read.status == "discovered":
        co_w, kw_w = compute_feedback_profile(session)
        _apply_feedback_adjustment(job_read, co_w, kw_w, pcfg, profile_skills=profile.skills_json if profile is not None else None)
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
    pcfg = get_personal_config(session)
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
        enr = build_job_enrichment(
            company_name=c["company_name"],
            title=c["title"],
            jd_raw="",
            discovered_at=now,
            cfg=pcfg,
        )
        score, details = score_job(
            profile,
            company_name=c["company_name"],
            title=c["title"],
            location="",
            work_mode="unknown",
            jd_raw="",
            comp_tier=str(enr.get("comp_tier") or ""),
            est_25l_plus=bool(enr.get("est_25l_plus", False)),
            cfg=pcfg,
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
            enrichment_json=json.dumps(enr),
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


@router.get("/{job_id}/resume-match")
def get_job_resume_match_endpoint(job_id: int, session: Session = Depends(get_session)) -> dict[str, object]:
    from ..services import embeddings

    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return embeddings.score_job_resume_similarity(session, job_id)


@router.delete("/{job_id}", status_code=204)
def delete_job(job_id: int, session: Session = Depends(get_session)) -> None:
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    session.delete(job)
    session.commit()
