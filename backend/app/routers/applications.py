import json
import shutil
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlmodel import Session, select

from ..config import RESUMES_DIR, SNAPSHOTS_DIR
from ..database import get_session
from ..models import Application, Job, ResumeVariant, TimelineEvent, utcnow
from ..schemas import ApplicationRead, ApplicationUpsert
from ..serializers import app_to_read

router = APIRouter(prefix="/api/jobs", tags=["applications"])


@router.put("/{job_id}/application", response_model=ApplicationRead)
def upsert_application(
    job_id: int, payload: ApplicationUpsert, session: Session = Depends(get_session)
) -> ApplicationRead:
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    app_row = session.exec(select(Application).where(Application.job_id == job_id)).first()
    if not app_row:
        app_row = Application(job_id=job_id)

    # Snapshot selected resume file so future edits to the base variant don't alter history
    if payload.resume_variant_id is not None and payload.resume_variant_id != app_row.resume_variant_id:
        rv = session.get(ResumeVariant, payload.resume_variant_id)
        if not rv:
            raise HTTPException(status_code=404, detail="Selected resume variant not found")
        app_row.resume_variant_id = rv.id
        app_row.resume_snapshot_name = rv.file_name or rv.name
        if rv.stored_name:
            src = (RESUMES_DIR / rv.stored_name).resolve()
            if RESUMES_DIR.resolve() in src.parents and src.exists():
                SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
                snap_name = f"job{job_id}_{uuid4().hex[:10]}{src.suffix}"
                shutil.copy2(src, SNAPSHOTS_DIR / snap_name)
                app_row.resume_snapshot_stored = snap_name

    app_row.cover_letter = payload.cover_letter
    app_row.submitted_qa_json = json.dumps([qa.model_dump() for qa in payload.submitted_qa])
    app_row.confirmation_id = payload.confirmation_id.strip()
    app_row.notes = payload.notes.strip()
    app_row.had_referral = bool(payload.had_referral)
    if "channel" in payload.model_fields_set:
        app_row.channel = (payload.channel or "").strip()
    if not app_row.source_snapshot:
        app_row.source_snapshot = job.source or ""
    if payload.applied_at is not None:
        app_row.applied_at = payload.applied_at
        job.applied_at = payload.applied_at
    if payload.follow_up_at is not None:
        app_row.follow_up_at = payload.follow_up_at
        job.follow_up_at = payload.follow_up_at

    now = utcnow()
    if payload.mark_applied:
        prev = job.status
        job.status = "applied"
        job.skip_reason = ""
        app_row.applied_at = app_row.applied_at or now
        job.applied_at = job.applied_at or now
        if prev != "applied":
            ch_suffix = f" · {app_row.channel}" if getattr(app_row, "channel", "") else ""
            if prev == "referral_requested":
                ref_note = (
                    "Applied with referral"
                    if app_row.had_referral
                    else "Applied direct after no referral reply"
                )
                summary = f"{ref_note} (snapshot: {app_row.resume_snapshot_name or 'none'}{ch_suffix})."
            else:
                ref_suffix = " · Referral" if app_row.had_referral else ""
                summary = f"Application submitted (snapshot: {app_row.resume_snapshot_name or 'none'}{ref_suffix}{ch_suffix})."
            session.add(
                TimelineEvent(
                    job_id=job_id,
                    event_type="applied",
                    summary=summary,
                    occurred_at=now,
                )
            )
    else:
        session.add(
            TimelineEvent(
                job_id=job_id,
                event_type="note",
                summary="Updated application draft / snapshot.",
                occurred_at=now,
            )
        )

    # Record IST apply hour (+05:30) for empirical 9 AM morning callback analytics
    from datetime import timedelta, timezone
    ref_applied = app_row.applied_at
    if payload.applied_hour_ist is not None:
        app_row.applied_hour_ist = payload.applied_hour_ist
    elif ref_applied is not None:
        dt_utc = ref_applied if ref_applied.tzinfo else ref_applied.replace(tzinfo=timezone.utc)
        app_row.applied_hour_ist = dt_utc.astimezone(timezone(timedelta(hours=5, minutes=30))).hour

    app_row.updated_at = now
    job.updated_at = now
    session.add(app_row)
    session.add(job)
    session.commit()
    session.refresh(app_row)
    return app_to_read(app_row)


@router.get("/{job_id}/application/resume")
def download_application_snapshot(job_id: int, session: Session = Depends(get_session)) -> FileResponse:
    app_row = session.exec(select(Application).where(Application.job_id == job_id)).first()
    if not app_row or not app_row.resume_snapshot_stored:
        raise HTTPException(status_code=404, detail="No resume snapshot attached to this application")
    target = (SNAPSHOTS_DIR / app_row.resume_snapshot_stored).resolve()
    if SNAPSHOTS_DIR.resolve() not in target.parents or not target.exists():
        raise HTTPException(status_code=404, detail="Snapshot file missing on disk")
    return FileResponse(path=str(target), filename=app_row.resume_snapshot_name or target.name)
