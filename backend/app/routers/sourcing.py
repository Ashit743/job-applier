import asyncio
from collections import deque
import csv
import io
import json
import threading
import time
from typing import Any, Optional
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select

from ..database import DB_WRITE_LOCK, engine, get_session
from datetime import timedelta, timezone
from ..models import Company, DomainCooldown, Job, JobSource, Profile, RawIngestionEvent, SavedQuery, SyncRun, utcnow
from ..schemas import (
    BulkCompanyImportRequest,
    JobSourceRead,
    OnDemandSyncRequest,
    OnDemandSyncResponse,
    PruneResponse,
    SavedQueryCreate,
    SavedQueryRead,
    SavedQueryUpdate,
    SyncResult,
    SyncRunRead,
)
from ..services.aggregators import get_aggregator_status, run_saved_query
from ..services.ai_verify_service import (
    MIN_JD_CHARS_FOR_AI,
    apply_ai_verdict,
    eligible_ai_queue,
    is_gemini_in_cooldown,
    trip_gemini_cooldown,
)
from ..services.ats import compute_dedup_hash, detect_ats_type, infer_work_mode, normalize_bengaluru_location, strip_title_job_id
from ..services.ats_discovery import detect_ats_from_html, discover_company_ats
from ..services.ats_sync import PUBLIC_SYNC_ATS, sync_company_jobs
from ..services.classifier import classify_company
from ..services.company_intel import build_job_enrichment, compute_jd_fingerprint
from ..services.enterprise_sync import get_enterprise_portals
from ..services.gemini_sourcing import (
    GEMINI_MAX_RPM,
    GEMINI_MIN_GAP_SECS,
    apply_gemini_company_category,
    gemini_status,
    search_jobs_with_gemini,
    verify_job_with_gemini,
)
from ..services.ingestion import clear_domain_cooldown
from ..services.jd_enricher import enrich_thin_jobs, try_enrich_single_job
from ..services.jsonld_crawler import crawl_company_jsonld
from ..services.on_demand_sync import (
    DEFAULT_ENG_TITLE_KEYWORDS,
    _ai_priority_key,
    iter_on_demand_sync_events,
    prune_stale_jobs,
    refresh_company_telemetry,
    run_on_demand_sync,
)
from ..services.scoring import is_go_role, is_hard_mismatch_jd, score_job
from ..services.task_manager import TaskBusyError, TaskContext, gemini_task_manager, task_manager


def _eligible_ai_queue(session: Session) -> tuple[list[Job], int, int]:
    """Thin alias kept for existing callers/tests; delegates to shared ai_verify_service."""
    return eligible_ai_queue(session)


def _configured_ai_verify_limit(session: Session | None = None) -> int:
    """Read the saved Gemini batch cap used by Gmail sync and alert resolution."""
    from ..services.app_config import get_runtime_config

    if session is not None:
        return int(get_runtime_config(session)["default_ai_verify_limit"])
    with Session(engine) as s:
        return int(get_runtime_config(s)["default_ai_verify_limit"])


def trigger_background_gemini_verify(limit: int = 0) -> dict[str, Any] | None:
    """Safely auto-start the independent Gemini verifier whenever eligible unverified jobs exist."""
    if not gemini_status()["configured"] or gemini_task_manager.is_running():
        return None
    with Session(engine) as s:
        if is_gemini_in_cooldown(s):
            return None
        queue, _ver, _skip = _eligible_ai_queue(s)
        if not queue:
            return None

    def _worker(ctx: TaskContext) -> dict[str, Any]:
        with Session(engine) as s:
            return _run_verify_ai_batch(s, limit=limit, ctx=ctx)

    title = "Gemini Verify All Listed Jobs" if limit <= 0 else f"Gemini Verify ({limit} jobs)"
    try:
        return gemini_task_manager.start_task(
            kind="verify_ai",
            title=title,
            worker=_worker,
            initial_phase="Starting paced AI verification (≤11 RPM)...",
        )
    except TaskBusyError:
        return None

router = APIRouter(prefix="/api", tags=["sourcing"])


@router.get("/sourcing/status")
def get_sourcing_status(session: Session = Depends(get_session)) -> dict[str, Any]:
    jobs = session.exec(select(Job)).all()
    by_company_type: dict[str, int] = {}
    inactive_count = 0
    for j in jobs:
        if not j.is_active:
            inactive_count += 1
            continue
        ct = j.company_type or "unknown"
        by_company_type[ct] = by_company_type.get(ct, 0) + 1
    now = utcnow()
    cooldowns = session.exec(select(DomainCooldown)).all()
    active_cooldowns: list[dict[str, Any]] = []
    for cd in cooldowns:
        until = cd.cooldown_until
        if until is None:
            continue
        until_utc = until.replace(tzinfo=timezone.utc) if until.tzinfo is None else until.astimezone(timezone.utc)
        if until_utc > now:
            active_cooldowns.append(
                {
                    "domain": cd.domain,
                    "cooldown_until": until_utc.isoformat(),
                    "last_status_code": cd.last_status_code,
                    "reason": cd.reason,
                }
            )
    return {
        "aggregators": get_aggregator_status(session),
        "company_type_counts": by_company_type,
        "inactive_jobs": inactive_count,
        "enterprise_portal_count": len(get_enterprise_portals()),
        "active_cooldowns": active_cooldowns,
    }


@router.get("/sourcing/coverage")
def get_source_coverage(session: Session = Depends(get_session)) -> dict[str, Any]:
    from ..services.source_coverage import build_source_coverage_report

    return build_source_coverage_report(session)


@router.post("/sourcing/coverage/xray")
def enable_coverage_xray(session: Session = Depends(get_session)) -> dict[str, Any]:
    from ..services.source_coverage import build_source_coverage_report
    from ..services.source_resolve import enable_shortlist_xray, ensure_coverage_xray_queries

    with DB_WRITE_LOCK:
        ensure_coverage_xray_queries(session)
        report = build_source_coverage_report(session)
        names = [str(row.get("company_name") or "") for row in report.get("alert_only_companies") or []]
        names.extend(
            str(row.get("name") or "")
            for row in report.get("unfetchable_watchlist") or []
            if not row.get("covered_by_enterprise_portal")
        )
        return enable_shortlist_xray(session, names)


@router.delete("/sourcing/cooldowns/{domain}", status_code=204)
def delete_cooldown(domain: str, session: Session = Depends(get_session)) -> None:
    clear_domain_cooldown(session, domain)


@router.get("/sourcing/sync-runs", response_model=list[SyncRunRead])
def list_sync_runs(
    limit: int = Query(default=40, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
) -> list[SyncRunRead]:
    rows = session.exec(select(SyncRun).order_by(SyncRun.started_at.desc()).offset(offset).limit(limit)).all()
    return [SyncRunRead.model_validate(r, from_attributes=True) for r in rows]


@router.get("/sourcing/funnel-telemetry")
def get_funnel_telemetry(
    days: int = Query(default=14, ge=1, le=90),
    source: Optional[str] = Query(default=None),
    reason: Optional[str] = Query(default=None),
    sample_limit: int = Query(default=30, ge=0, le=200),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Bronze funnel observability: exact filter_reason counts, per-source yield, and raw rejection samples."""
    cutoff = utcnow() - timedelta(days=days)
    q = select(SyncRun).where(SyncRun.started_at >= cutoff, SyncRun.source_name != "on_demand_sync")
    if source:
        q = q.where(SyncRun.source_name == source)
    runs = session.exec(q.order_by(SyncRun.started_at.desc())).all()

    rejection_totals: dict[str, int] = {}
    by_source: dict[str, dict[str, Any]] = {}
    for r in runs:
        bucket = by_source.setdefault(
            r.source_name,
            {"runs": 0, "fetched": 0, "added": 0, "merged": 0, "filtered": 0, "errors": 0, "rejections": {}},
        )
        bucket["runs"] += 1
        bucket["fetched"] += int(r.fetched or 0)
        bucket["added"] += int(r.added or 0)
        bucket["merged"] += int(r.merged or 0)
        bucket["filtered"] += int(r.filtered or 0)
        if r.status in {"error", "rate_limited"}:
            bucket["errors"] += 1
        try:
            rc = json.loads(r.rejection_counts_json or "{}")
            if isinstance(rc, dict):
                for k, v in rc.items():
                    iv = int(v or 0)
                    if iv <= 0:
                        continue
                    rejection_totals[k] = rejection_totals.get(k, 0) + iv
                    bucket["rejections"][k] = bucket["rejections"].get(k, 0) + iv
        except (json.JSONDecodeError, TypeError, ValueError):
            pass

    for bucket in by_source.values():
        fetched = bucket["fetched"]
        runs_n = max(1, bucket["runs"])
        bucket["added_per_1k_fetched"] = round((bucket["added"] * 1000.0) / fetched, 2) if fetched > 0 else 0.0
        bucket["error_rate_pct"] = round((bucket["errors"] * 100.0) / runs_n, 1)

    ev_q = select(RawIngestionEvent).where(RawIngestionEvent.fetched_at >= cutoff)
    if source:
        ev_q = ev_q.where(RawIngestionEvent.source_name == source)
    if reason:
        ev_q = ev_q.where(RawIngestionEvent.filter_reason == reason)
    all_ev_count = len(session.exec(select(RawIngestionEvent.id)).all())
    samples = []
    if sample_limit > 0:
        rows = session.exec(ev_q.order_by(RawIngestionEvent.fetched_at.desc()).limit(sample_limit)).all()
        samples = [
            {
                "id": ev.id,
                "sync_run_id": ev.sync_run_id,
                "source_name": ev.source_name,
                "company_name": ev.company_name,
                "external_id": ev.external_id,
                "url": ev.url,
                "title_raw": ev.title_raw,
                "location_raw": ev.location_raw,
                "filter_reason": ev.filter_reason,
                "fetched_at": ev.fetched_at.isoformat(),
            }
            for ev in rows
        ]

    return {
        "days": days,
        "runs_scanned": len(runs),
        "raw_events_stored": all_ev_count,
        "rejection_totals": dict(sorted(rejection_totals.items(), key=lambda kv: -kv[1])),
        "by_source": by_source,
        "recent_samples": samples,
    }


@router.get("/sourcing/queries", response_model=list[SavedQueryRead])
def list_saved_queries(session: Session = Depends(get_session)) -> list[SavedQueryRead]:
    rows = session.exec(select(SavedQuery).order_by(SavedQuery.provider, SavedQuery.id)).all()
    return [SavedQueryRead.model_validate(r, from_attributes=True) for r in rows]


@router.post("/sourcing/queries", response_model=SavedQueryRead, status_code=201)
def create_saved_query(payload: SavedQueryCreate, session: Session = Depends(get_session)) -> SavedQueryRead:
    q = SavedQuery(
        provider=payload.provider,
        query=payload.query.strip(),
        location=payload.location.strip(),
        max_age_days=payload.max_age_days,
        enabled=payload.enabled,
    )
    session.add(q)
    session.commit()
    session.refresh(q)
    return SavedQueryRead.model_validate(q, from_attributes=True)


@router.patch("/sourcing/queries/{query_id}", response_model=SavedQueryRead)
def update_saved_query(
    query_id: int, payload: SavedQueryUpdate, session: Session = Depends(get_session)
) -> SavedQueryRead:
    q = session.get(SavedQuery, query_id)
    if not q:
        raise HTTPException(status_code=404, detail="Saved query not found")
    for field in ("provider", "query", "location", "max_age_days", "enabled"):
        val = getattr(payload, field)
        if val is not None:
            setattr(q, field, val.strip() if isinstance(val, str) else val)
    session.add(q)
    session.commit()
    session.refresh(q)
    return SavedQueryRead.model_validate(q, from_attributes=True)


@router.delete("/sourcing/queries/{query_id}", status_code=204)
def delete_saved_query(query_id: int, session: Session = Depends(get_session)) -> None:
    q = session.get(SavedQuery, query_id)
    if not q:
        raise HTTPException(status_code=404, detail="Saved query not found")
    session.delete(q)
    session.commit()


@router.post("/sourcing/queries/run")
def run_queries(
    query_id: Optional[int] = Query(default=None),
    session: Session = Depends(get_session),
) -> list[dict[str, Any]]:
    profile = session.get(Profile, 1)
    if query_id is not None:
        q = session.get(SavedQuery, query_id)
        if not q:
            raise HTTPException(status_code=404, detail="Saved query not found")
        return [run_saved_query(session, q, profile)]
    queries = session.exec(select(SavedQuery).where(SavedQuery.enabled == True)).all()  # noqa: E712
    return [run_saved_query(session, q, profile) for q in queries]


@router.post("/sourcing/companies/bulk-import")
def bulk_import_companies(payload: BulkCompanyImportRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    rows: list[dict[str, str]] = []
    if payload.csv_text.strip():
        reader = csv.DictReader(io.StringIO(payload.csv_text.strip()))
        for r in reader:
            norm = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
            name = norm.get("name") or norm.get("company") or norm.get("company_name") or ""
            if name:
                rows.append({
                    "name": name,
                    "careers_url": norm.get("careers_url") or norm.get("url") or "",
                    "website": norm.get("website") or "",
                    "ats_type": norm.get("ats_type") or "",
                    "board_slug": norm.get("board_slug") or norm.get("slug") or "",
                    "notes": norm.get("notes") or "",
                })
    for item in payload.companies:
        if item.name.strip():
            rows.append({
                "name": item.name.strip(),
                "careers_url": item.careers_url.strip(),
                "website": item.website.strip(),
                "ats_type": item.ats_type or "",
                "board_slug": item.board_slug.strip(),
                "notes": item.notes.strip(),
            })

    existing = {c.name.lower(): c for c in session.exec(select(Company)).all()}
    added = 0
    skipped = 0
    detected = 0

    for row in rows[:200]:
        key = row["name"].lower()
        if key in existing:
            skipped += 1
            continue
        ats_type = row["ats_type"] or "custom"
        slug = row["board_slug"]
        if ats_type == "custom" and (row["careers_url"] or row["website"]):
            d_ats, d_slug = detect_ats_from_html("", row["careers_url"] or row["website"])
            if d_ats != "custom":
                ats_type = d_ats
                slug = slug or d_slug
            elif row["careers_url"]:
                ats_type = detect_ats_type(row["careers_url"])

        co = Company(
            name=row["name"],
            careers_url=row["careers_url"],
            website=row["website"],
            ats_type=ats_type,
            board_slug=slug,
            is_watchlisted=True,
            notes=row["notes"],
        )
        session.add(co)
        session.flush()
        if payload.auto_detect_ats and co.ats_type == "custom" and (co.careers_url or co.website):
            res = discover_company_ats(session, co)
            if res.get("detected"):
                detected += 1
        existing[key] = co
        added += 1

    session.commit()
    return {"added": added, "skipped_duplicates": skipped, "ats_detected": detected}


@router.post("/companies/{company_id}/discover-ats")
def discover_ats_endpoint(company_id: int, session: Session = Depends(get_session)) -> dict[str, object]:
    company = session.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    return discover_company_ats(session, company)


@router.post("/companies/{company_id}/crawl-jsonld", response_model=SyncResult)
def crawl_jsonld_endpoint(company_id: int, session: Session = Depends(get_session)) -> SyncResult:
    company = session.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    profile = session.get(Profile, 1)
    loc_kws: list[str] = []
    if profile:
        try:
            loc_kws = json.loads(profile.preferred_locations_json or "[]")
        except json.JSONDecodeError:
            loc_kws = []
    return SyncResult(**crawl_company_jsonld(session, company, profile, location_keywords=loc_kws))


@router.get("/jobs/{job_id}/sources", response_model=list[JobSourceRead])
def list_job_sources(job_id: int, session: Session = Depends(get_session)) -> list[JobSourceRead]:
    rows = session.exec(select(JobSource).where(JobSource.job_id == job_id).order_by(JobSource.seen_at.desc())).all()
    return [JobSourceRead.model_validate(r, from_attributes=True) for r in rows]


@router.post("/sourcing/on-demand-sync", response_model=OnDemandSyncResponse)
def on_demand_sync_endpoint(
    payload: OnDemandSyncRequest, session: Session = Depends(get_session)
) -> OnDemandSyncResponse:
    result = run_on_demand_sync(
        session,
        include_ats=payload.include_ats,
        include_weekly_boards=payload.include_weekly_boards,
        include_enterprise=payload.include_enterprise,
        include_enrich=payload.include_enrich,
        include_queries=payload.include_queries,
        include_ai_verify=payload.include_ai_verify,
        ai_verify_limit=payload.ai_verify_limit,
        filter_by_profile=payload.filter_by_profile,
        prune_stale=payload.prune_stale,
        max_age_days=payload.max_age_days,
    )
    return OnDemandSyncResponse(**result)


@router.post("/sourcing/on-demand-sync/stream")
def on_demand_sync_stream_endpoint(payload: OnDemandSyncRequest) -> StreamingResponse:
    try:
        slot_id = task_manager.acquire_stream_slot(
            kind="on_demand_sync_stream",
            title="On-Demand Sync (Stream)",
            initial_phase="Starting Stage 1/6 · Fetch sources",
        )
    except TaskBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    def event_gen():
        final_status = "completed"
        final_phase = "Completed"
        final_err = ""
        try:
            with Session(engine) as stream_session:
                for evt in iter_on_demand_sync_events(
                    stream_session,
                    include_ats=payload.include_ats,
                    include_weekly_boards=payload.include_weekly_boards,
                    include_enterprise=payload.include_enterprise,
                    include_enrich=payload.include_enrich,
                    include_queries=payload.include_queries,
                    include_gmail=payload.include_gmail,
                    include_ai_verify=payload.include_ai_verify,
                    ai_verify_limit=payload.ai_verify_limit,
                    filter_by_profile=payload.filter_by_profile,
                    prune_stale=payload.prune_stale,
                    max_age_days=payload.max_age_days,
                ):
                    yield f"data: {json.dumps(evt)}\n\n"
        except Exception as exc:
            final_status = "failed"
            final_phase = "Failed"
            final_err = str(exc)
            raise
        finally:
            task_manager.release_stream_slot(slot_id, status=final_status, phase=final_phase, error=final_err)

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/sourcing/prune", response_model=PruneResponse)
def prune_stale_endpoint(
    max_age_days: int = Query(default=21, ge=1, le=180),
    session: Session = Depends(get_session),
) -> PruneResponse:
    return PruneResponse(**prune_stale_jobs(session, max_age_days=max_age_days))


@router.post("/sourcing/reclassify")
def reclassify_all_jobs(session: Session = Depends(get_session)) -> dict[str, int]:
    profile = session.get(Profile, 1)
    companies_by_id = {c.id: c for c in session.exec(select(Company)).all() if c.id is not None}
    jobs = session.exec(select(Job)).all()
    updated = 0
    for j in jobs:
        co = companies_by_id.get(j.company_id) if j.company_id else None
        raw_loc = j.location or ""
        j.location = normalize_bengaluru_location(raw_loc)
        j.title = strip_title_job_id(j.title) or j.title
        j.dedup_hash = compute_dedup_hash(j.company_name, j.title, j.location)
        j.jd_fingerprint = compute_jd_fingerprint(j.company_name, j.jd_raw)
        if (j.work_mode or "unknown") == "unknown":
            j.work_mode = infer_work_mode(raw_loc, j.jd_raw)
        if j.first_seen_at is None:
            j.first_seen_at = j.discovered_at
        ct, cr = classify_company(profile, company_name=j.company_name, jd_raw=j.jd_raw, watchlisted_company=co)
        j.company_type = ct
        j.company_type_reason = cr
        existing_meta = json.loads(j.match_details_json or "{}")
        av = existing_meta.get("ai_verdict")
        score, details = score_job(
            profile,
            company_name=j.company_name,
            title=j.title,
            location=j.location,
            work_mode=j.work_mode,
            jd_raw=j.jd_raw,
            salary_text=j.salary_text,
            date_posted=j.date_posted,
            primary_apply_kind=j.primary_apply_kind or "board",
            company_type=ct,
            existing_ai_verdict=av,
        )
        j.match_score = score
        j.match_details_json = json.dumps(details)
        try:
            prev_enr = json.loads(j.enrichment_json or "{}")
        except json.JSONDecodeError:
            prev_enr = {}
        j.enrichment_json = json.dumps(build_job_enrichment(
            company_name=j.company_name,
            title=j.title,
            jd_raw=j.jd_raw,
            salary_text=j.salary_text,
            date_posted=j.date_posted,
            discovered_at=j.discovered_at,
            existing=prev_enr if isinstance(prev_enr, dict) else {},
            ai_verdict=av if isinstance(av, dict) else None,
        ))
        session.add(j)
        updated += 1
    session.commit()
    refresh_company_telemetry(session)
    return {"reclassified": updated}


@router.get("/gemini/status")
def get_gemini_status(session: Session = Depends(get_session)) -> dict[str, Any]:
    st = gemini_status()
    queue, verified, skipped = _eligible_ai_queue(session)
    stub_in_queue = sum(1 for j in queue if len((j.jd_raw or "").strip()) < 300)
    all_rows = session.exec(select(Job).where(Job.status == "discovered", Job.is_active == True)).all()  # noqa: E712
    stub_verified = 0
    for j in all_rows:
        try:
            av = json.loads(j.match_details_json or "{}").get("ai_verdict")
        except json.JSONDecodeError:
            av = None
        if isinstance(av, dict) and av.get("verification_basis") == "stub_metadata":
            stub_verified += 1
    est_mins = round((len(queue) * GEMINI_MIN_GAP_SECS) / 60.0, 1) if queue else 0.0
    return {
        **st,
        "unverified_eligible_count": len(queue),
        "unverified_stub_count": stub_in_queue,
        "verified_count": verified,
        "stub_verified_count": stub_verified,
        "short_skipped_count": skipped,
        "rpm_cap": GEMINI_MAX_RPM,
        "pacing_secs": GEMINI_MIN_GAP_SECS,
        "est_minutes_remaining": est_mins,
    }


@router.get("/gemini/task/status")
def get_gemini_task_status() -> dict[str, Any]:
    return gemini_task_manager.get_snapshot()


@router.post("/gemini/task/start", status_code=202)
def start_dedicated_gemini_task(limit: int = Query(default=0, ge=0, le=500)) -> dict[str, Any]:
    if not gemini_status()["configured"]:
        raise HTTPException(status_code=400, detail="GEMINI_API_KEY is not configured in backend/.env.")

    def _worker(ctx: TaskContext) -> dict[str, Any]:
        with Session(engine) as s:
            return _run_verify_ai_batch(s, limit=limit, ctx=ctx)

    title = "Gemini Verify All Listed Jobs" if limit <= 0 else f"Gemini Verify (up to {limit} jobs)"
    try:
        return gemini_task_manager.start_task(
            kind="verify_ai",
            title=title,
            worker=_worker,
            initial_phase="Preparing full queue (incl. email alerts)...",
        )
    except TaskBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/gemini/task/cancel")
def cancel_gemini_task() -> dict[str, Any]:
    return gemini_task_manager.request_cancel()


@router.post("/gemini/task/clear")
def clear_gemini_task() -> dict[str, Any]:
    return gemini_task_manager.clear_finished()


@router.post("/jobs/{job_id}/verify-ai")
def verify_single_job_ai(job_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    profile = session.get(Profile, 1)
    if not profile:
        raise HTTPException(status_code=400, detail="Complete your Profile first.")
    # Enrich thin direct official JDs BEFORE asking Gemini to audit; skip if still no real JD (<300 chars)!
    if len((job.jd_raw or "").strip()) < 300:
        _enr, is_dead, _src = try_enrich_single_job(session, job, profile)
        if is_dead:
            raise HTTPException(
                status_code=410,
                detail="Official URL returned 404 — job marked closed/inactive (skipped Gemini call).",
            )
        session.refresh(job)
        if len((job.jd_raw or "").strip()) < 300:
            raise HTTPException(
                status_code=422,
                detail="No full JD available (<300 chars) — skipped Gemini verification to avoid title-only guessing.",
            )
    try:
        verdict = verify_job_with_gemini(job, profile)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        if exc.response is not None and exc.response.status_code == 429:
            trip_gemini_cooldown(session, status_code=429, hours=1, reason="Gemini 429 rate limit")
        raise HTTPException(status_code=502, detail=f"Gemini verification failed: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Gemini verification failed: {exc}") from exc

    score = apply_ai_verdict(session, job, verdict, profile)
    return {"job_id": job.id, "match_score": score, "verdict": verdict}


def _run_verify_ai_batch(
    session: Session,
    *,
    limit: int = 0,
    ctx: TaskContext | None = None,
) -> dict[str, Any]:
    profile = session.get(Profile, 1)
    if not profile:
        raise ValueError("Complete your Profile first.")
    if not gemini_status()["configured"]:
        raise ValueError("GEMINI_API_KEY is not configured in backend/.env.")

    # Pre-step: try to resolve/enrich thin non-service postings to full JDs FIRST,
    # then strictly skip any row that still lacks a real JD (<300 chars) before calling Gemini!
    disc_rows = session.exec(select(Job).where(Job.status == "discovered", Job.is_active == True)).all()  # noqa: E712
    has_thin_alerts = any(
        j.source == "gmail_alert" and (j.company_type or "").lower() != "service" and len((j.jd_raw or "").strip()) < 300
        for j in disc_rows
    )
    if has_thin_alerts:
        if ctx:
            ctx.set_phase("Resolving thin email alerts → official ATS before Gemini...")
        try:
            from ..services.alert_resolver import resolve_alert_jobs
            resolve_alert_jobs(session, profile, max_jobs=25, max_new_probes=10)
        except Exception:
            session.rollback()
    thin_direct = [
        j for j in session.exec(select(Job).where(Job.status == "discovered", Job.is_active == True, Job.primary_apply_kind == "direct_ats")).all()  # noqa: E712
        if (j.company_type or "").lower() != "service" and len((j.jd_raw or "").strip()) < 300
    ][:15]
    if thin_direct:
        if ctx:
            ctx.set_phase(f"Enriching {len(thin_direct)} thin official JDs before Gemini...")
        for dj in thin_direct:
            if ctx and ctx.cancel_requested:
                break
            try_enrich_single_job(session, dj, profile)

    candidates, _already_verified, _skipped = _eligible_ai_queue(session)
    queue = candidates if limit <= 0 else candidates[: max(1, min(limit, 500))]
    cancel_fn = (lambda: ctx.cancel_requested) if ctx else None

    if ctx:
        mode_lbl = f"ALL {len(queue)}" if limit <= 0 else f"{len(queue)}"
        ctx.set_plan(
            total=len(queue),
            phase=f"Gemini ({gemini_status()['model']}) verifying {mode_lbl} unverified JDs · ≤{GEMINI_MAX_RPM} RPM",
        )

    verified = 0
    rejected = 0
    errors: list[str] = []
    candidate_ids = [j.id for j in queue if j.id is not None]
    for q_idx, jid in enumerate(candidate_ids, start=1):
        if cancel_fn and cancel_fn():
            break
        job = session.get(Job, jid)
        if not job or not job.is_active or job.status != "discovered":
            continue
        label = f"Gemini · {job.company_name} — {job.title[:44]}"
        st0 = time.monotonic()
        try:
            if len((job.jd_raw or "").strip()) < MIN_JD_CHARS_FOR_AI:
                if ctx:
                    ctx.record_step({
                        "stage": "ai_verify",
                        "index": q_idx,
                        "total": len(candidate_ids),
                        "label": label,
                        "status": "skipped",
                        "fetched": 0,
                        "added": 0,
                        "merged": 0,
                        "filtered_out": 0,
                        "expired": 0,
                        "duration_ms": int((time.monotonic() - st0) * 1000),
                        "note": "No full JD (<300 chars) — skipped Gemini call",
                    })
                continue
            if ctx:
                ctx.set_current(f"{label} (pacing ≤{GEMINI_MAX_RPM} RPM)")
            verdict = verify_job_with_gemini(job, profile, should_cancel=cancel_fn)
            # Re-fetch after external call so concurrent edits/deletes aren't clobbered
            session.refresh(job)
            if not job.is_active or job.status != "discovered":
                continue
            score = apply_ai_verdict(session, job, verdict, profile)
            verified += 1
            is_match = bool(verdict.get("is_true_match"))
            if not is_match:
                rejected += 1
            if ctx:
                yoe_txt = f"{verdict.get('min_yoe')}+y" if verdict.get("min_yoe") is not None else "?y"
                basis_txt = "Title/Stub" if verdict.get("verification_basis") == "stub_metadata" else "Full JD"
                rem = max(0, len(candidates) - verified)
                ctx.record_step({
                    "stage": "ai_verify",
                    "index": q_idx,
                    "total": len(queue),
                    "label": label,
                    "status": "ok",
                    "fetched": 1,
                    "added": 0,
                    "merged": 0,
                    "filtered_out": 0 if is_match else 1,
                    "expired": 0,
                    "duration_ms": int((time.monotonic() - st0) * 1000),
                    "note": f"{'MATCH' if is_match else 'MISMATCH'} ({basis_txt}) · {yoe_txt} · fit {verdict.get('fit_score')}% · score {score}% · {rem} left",
                })
        except httpx.HTTPStatusError as exc:
            msg = f"HTTP {exc.response.status_code} from Gemini"
            if exc.response.status_code == 429:
                msg = "Gemini HTTP 429 rate limit hit — stopped early; completed verdicts are saved. Click Continue later."
            errors.append(f"{job.company_name}: {msg}")
            if ctx:
                ctx.record_step({
                    "stage": "ai_verify",
                    "index": q_idx,
                    "total": len(queue),
                    "label": label,
                    "status": "error",
                    "fetched": 0,
                    "added": 0,
                    "merged": 0,
                    "filtered_out": 0,
                    "expired": 0,
                    "duration_ms": int((time.monotonic() - st0) * 1000),
                    "error": msg,
                })
            if exc.response.status_code == 429:
                trip_gemini_cooldown(session, status_code=429, hours=1, reason="Gemini 429 rate limit")
                break
        except Exception as exc:
            if cancel_fn and cancel_fn():
                break
            msg = str(exc)
            errors.append(f"{job.company_name}: {msg}")
            if ctx:
                ctx.record_step({
                    "stage": "ai_verify",
                    "index": q_idx,
                    "total": len(queue),
                    "label": label,
                    "status": "error",
                    "fetched": 0,
                    "added": 0,
                    "merged": 0,
                    "filtered_out": 0,
                    "expired": 0,
                    "duration_ms": int((time.monotonic() - st0) * 1000),
                    "error": msg,
                })
            if len(errors) >= 3:
                break

    return {
        "verified": verified,
        "flagged_mismatch": rejected,
        "remaining_unverified": max(0, len(candidates) - verified),
        "rpm_cap": GEMINI_MAX_RPM,
        "errors": errors,
    }


@router.post("/sourcing/verify-ai")
def verify_batch_jobs_ai(
    limit: int = Query(default=10, ge=0, le=500),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        return _run_verify_ai_batch(session, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sourcing/gemini-search")
def gemini_grounded_search_endpoint(
    query: str = Query(..., min_length=3),
    location: str = Query(default="Bengaluru, India"),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    profile = session.get(Profile, 1)
    try:
        return search_jobs_with_gemini(session, profile=profile, query=query.strip(), location=location.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Gemini grounded search failed: {exc}") from exc


@router.post("/sourcing/enrich-thin")
def enrich_thin_endpoint(
    limit: int = Query(default=25, ge=1, le=50),
    max_jd_chars: int = Query(default=1000, ge=200, le=3000),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    profile = session.get(Profile, 1)
    return enrich_thin_jobs(session, profile=profile, limit=limit, max_jd_chars=max_jd_chars)


@router.post("/sourcing/queries/preset-high-roi")
def enable_high_roi_queries(session: Session = Depends(get_session)) -> dict[str, int]:
    """Disable broad overlapping serpapi_gjobs queries; keep only high-ROI Workday/GCC/Apple/Wayfair X-Ray."""
    queries = session.exec(select(SavedQuery)).all()
    enabled = 0
    disabled = 0
    for q in queries:
        if q.provider == "serpapi_workday":
            q.enabled = True
            enabled += 1
        elif q.provider == "serpapi_gjobs":
            q.enabled = False
            disabled += 1
        session.add(q)
    session.commit()
    return {"enabled_xray": enabled, "disabled_broad": disabled}


@router.post("/sourcing/purge-ai-mismatches")
def purge_ai_mismatches(session: Session = Depends(get_session)) -> dict[str, int]:
    """Remove untouched discovered jobs explicitly flagged as AI mismatch — always protects Go/Golang Future Track roles."""
    rows = session.exec(select(Job).where(Job.status == "discovered")).all()
    deleted = 0
    kept_go = 0
    for j in rows:
        try:
            av = json.loads(j.match_details_json or "{}").get("ai_verdict")
        except json.JSONDecodeError:
            av = None
        if isinstance(av, dict) and av.get("is_true_match") is False:
            if is_go_role(j.title, j.jd_raw, av):
                kept_go += 1
                continue
            session.delete(j)
            deleted += 1
    session.commit()
    return {"deleted_mismatches": deleted, "kept_go_roles": kept_go}


@router.get("/sourcing/backup")
def export_backup_json(session: Session = Depends(get_session)) -> dict[str, Any]:
    """Export Vault + Pipeline + Watchlist + PersonalConfig as portable JSON (excludes .env secrets!)."""
    from datetime import datetime, timezone
    from ..models import AnswerBankItem, Contact, ResumeVariant
    from ..services.app_config import PERSONAL_CONFIG_KEY, get_personal_config

    def dump_rows(model):
        return [r.model_dump(mode="json") for r in session.exec(select(model)).all()]

    return {
        "schema_version": "0.5",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        PERSONAL_CONFIG_KEY: get_personal_config(session).model_dump(),
        "profile": dump_rows(Profile),
        "resumes_meta": dump_rows(ResumeVariant),
        "answer_bank": dump_rows(AnswerBankItem),
        "companies": dump_rows(Company),
        "saved_queries": dump_rows(SavedQuery),
        "jobs": dump_rows(Job),
        "contacts": dump_rows(Contact),
    }


@router.post("/sourcing/backup/import")
def import_backup_json(payload: dict[str, Any], session: Session = Depends(get_session)) -> dict[str, Any]:
    """Non-destructively import portable PersonalConfig from a backup JSON (never touches secrets or existing jobs)."""
    from ..services.app_config import PERSONAL_CONFIG_KEY, PersonalConfig, save_personal_config, sync_runtime_overrides

    restored: dict[str, Any] = {"personal_config_restored": False}
    raw_cfg = payload.get(PERSONAL_CONFIG_KEY)
    if isinstance(raw_cfg, dict):
        try:
            validated = PersonalConfig.model_validate(raw_cfg)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid {PERSONAL_CONFIG_KEY}: {exc}") from exc
        save_personal_config(session, validated)
        sync_runtime_overrides(session)
        restored["personal_config_restored"] = True
        restored[PERSONAL_CONFIG_KEY] = validated.model_dump()
    return restored


# --- Server-side single-flight background task endpoints (survive F5 & tab switches!) ---

def _start_or_409(**kwargs) -> dict[str, Any]:
    try:
        return task_manager.start_task(**kwargs)
    except TaskBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/sourcing/task/status")
def get_task_status() -> dict[str, Any]:
    return task_manager.get_snapshot()


@router.post("/sourcing/task/cancel")
def cancel_active_task() -> dict[str, Any]:
    return task_manager.request_cancel()


@router.post("/sourcing/task/clear")
def clear_task_logs() -> dict[str, Any]:
    return task_manager.clear_finished()


@router.post("/sourcing/task/start/on-demand-sync", status_code=202)
def start_on_demand_sync_task(payload: OnDemandSyncRequest) -> dict[str, Any]:
    def _worker(ctx: TaskContext) -> dict[str, Any]:
        summary: dict[str, Any] = {}
        with Session(engine) as s:
            for evt in iter_on_demand_sync_events(
                s,
                include_ats=payload.include_ats,
                include_weekly_boards=payload.include_weekly_boards,
                include_enterprise=payload.include_enterprise,
                include_enrich=payload.include_enrich,
                include_queries=payload.include_queries,
                include_gmail=payload.include_gmail,
                include_ai_verify=payload.include_ai_verify,
                ai_verify_limit=payload.ai_verify_limit,
                filter_by_profile=payload.filter_by_profile,
                prune_stale=payload.prune_stale,
                max_age_days=payload.max_age_days,
                should_cancel=lambda: ctx.cancel_requested,
            ):
                etype = evt.get("type")
                if etype == "plan":
                    ctx.set_plan(total=int(evt.get("total_steps") or 0), phase="Starting Stage 1/6 · Fetch sources")
                elif etype == "phase":
                    ctx.set_phase(str(evt.get("label") or ""), total=evt.get("total_steps"))
                elif etype == "step_start":
                    detail = f" ({evt['detail']})" if evt.get("detail") else ""
                    ctx.set_current(f"{evt.get('label') or ''}{detail}", total=evt.get("total"))
                elif etype == "step_done":
                    ctx.record_step({
                        "stage": evt.get("stage") or "",
                        "index": evt.get("index") or 0,
                        "total": evt.get("total") or 0,
                        "label": evt.get("label") or "",
                        "status": evt.get("status") or "ok",
                        "fetched": evt.get("fetched") or 0,
                        "added": evt.get("added") or 0,
                        "merged": evt.get("merged") or 0,
                        "filtered_out": evt.get("filtered_out") or 0,
                        "expired": evt.get("expired") or 0,
                        "duration_ms": evt.get("duration_ms") or 0,
                        "error": evt.get("error"),
                        "note": evt.get("note"),
                    })
                elif etype == "complete" and isinstance(evt.get("summary"), dict):
                    summary = evt["summary"]
                    ctx.set_summary(summary)
        if not ctx.cancel_requested:
            # Auto-chain independent Gemini verification capped at payload.ai_verify_limit
            # (0 means all remaining eligible jobs; positive value caps the batch).
            trigger_background_gemini_verify(limit=payload.ai_verify_limit)
        return summary

    return _start_or_409(
        kind="on_demand_sync",
        title="On-Demand Sync (3-Stage Funnel)",
        worker=_worker,
        initial_phase="Planning sync...",
    )


@router.post("/sourcing/task/start/verify-ai", status_code=202)
def start_verify_ai_task(limit: int = Query(default=0, ge=0, le=500)) -> dict[str, Any]:
    return start_dedicated_gemini_task(limit=limit)


@router.post("/sourcing/task/start/enrich-thin", status_code=202)
def start_enrich_thin_task(
    limit: int = Query(default=25, ge=1, le=50),
    max_jd_chars: int = Query(default=1000, ge=200, le=3000),
) -> dict[str, Any]:
    def _worker(ctx: TaskContext) -> dict[str, Any]:
        with Session(engine) as s:
            profile = s.get(Profile, 1)
            ctx.set_phase("Fetching full official JDs...")

            def _on_prog(idx: int, total: int, label: str, status: str, ms: int) -> None:
                ctx.set_plan(total=total, phase=f"Enriching thin JDs ({idx}/{total})")
                ctx.set_current(label)
                ctx.record_step({
                    "stage": "enrich",
                    "index": idx,
                    "total": total,
                    "label": label,
                    "status": status,
                    "fetched": 1,
                    "added": 0,
                    "merged": 0,
                    "filtered_out": 0,
                    "expired": 0,
                    "duration_ms": ms,
                })

            return enrich_thin_jobs(
                s,
                profile=profile,
                limit=limit,
                max_jd_chars=max_jd_chars,
                on_progress=_on_prog,
                should_cancel=lambda: ctx.cancel_requested,
            )

    return _start_or_409(
        kind="enrich_thin",
        title="Enrich Thin JDs",
        worker=_worker,
        initial_phase="Scanning for short/teaser JDs...",
    )


@router.post("/sourcing/task/start/prune", status_code=202)
def start_prune_task(max_age_days: int = Query(default=21, ge=1, le=180)) -> dict[str, Any]:
    def _worker(ctx: TaskContext) -> dict[str, Any]:
        with Session(engine) as s:
            ctx.set_plan(total=1, phase=f"Checking inactive/expired/>{max_age_days}d jobs...")
            t0 = time.monotonic()
            res = prune_stale_jobs(s, max_age_days=max_age_days)
            note = f"deleted {res['deleted_total']} (inactive={res['deleted_inactive']}, expired={res['deleted_expired']}, old={res['deleted_old']})"
            ctx.record_step({
                "stage": "prune",
                "index": 1,
                "total": 1,
                "label": f"Clean Old Only (>{max_age_days}d agg / >90d live ATS)",
                "status": "ok",
                "fetched": 0,
                "added": 0,
                "merged": 0,
                "filtered_out": 0,
                "expired": res["deleted_total"],
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "note": note,
            })
            return res

    return _start_or_409(
        kind="prune",
        title=f"Clean Old Only (>{max_age_days}d)",
        worker=_worker,
        initial_phase="Checking stale/inactive jobs...",
    )


@router.post("/sourcing/task/start/sync-all", status_code=202)
def start_sync_all_task(filter_by_profile: bool = Query(default=True)) -> dict[str, Any]:
    def _worker(ctx: TaskContext) -> dict[str, Any]:
        with Session(engine) as s:
            profile = s.get(Profile, 1)
            loc_kws: list[str] = []
            title_kws: list[str] = []
            if filter_by_profile:
                if profile:
                    try:
                        loc_kws = json.loads(profile.preferred_locations_json or "[]")
                    except json.JSONDecodeError:
                        loc_kws = []
                title_kws = DEFAULT_ENG_TITLE_KEYWORDS
            targets = [
                c
                for c in s.exec(select(Company).where(Company.is_watchlisted == True)).all()  # noqa: E712
                if c.ats_type in PUBLIC_SYNC_ATS and c.board_slug
            ]
            ctx.set_plan(total=len(targets), phase=f"Syncing {len(targets)} watchlisted ATS boards")
            added = merged = filtered = expired = 0
            errors: list[str] = []
            for idx, co in enumerate(targets, start=1):
                if ctx.cancel_requested:
                    break
                label = f"{co.ats_type} · {co.name}"
                ctx.set_current(label)
                st0 = time.monotonic()
                res = sync_company_jobs(s, co, profile, location_keywords=loc_kws, title_keywords=title_kws)
                added += res.get("added", 0)
                merged += res.get("merged", 0)
                filtered += res.get("filtered_out", 0)
                expired += res.get("expired", 0)
                err = res.get("error")
                if err:
                    errors.append(f"{label}: {err}")
                ctx.record_step({
                    "stage": "fetch_ats",
                    "index": idx,
                    "total": len(targets),
                    "label": label,
                    "status": "cooldown" if (err and "cooldown" in err.lower()) else ("error" if err else "ok"),
                    "fetched": res.get("fetched", 0),
                    "added": res.get("added", 0),
                    "merged": res.get("merged", 0),
                    "filtered_out": res.get("filtered_out", 0),
                    "expired": res.get("expired", 0),
                    "duration_ms": int((time.monotonic() - st0) * 1000),
                    "error": err,
                })
            return {"ats_boards_synced": len(targets), "added": added, "merged": merged, "filtered_out": filtered, "deleted_total": expired, "errors": errors}

    return _start_or_409(
        kind="sync_all",
        title="Sync All Watchlisted ATS Boards",
        worker=_worker,
        initial_phase="Loading watchlisted ATS boards...",
    )


@router.post("/sourcing/task/start/run-queries", status_code=202)
def start_run_queries_task(query_id: Optional[int] = Query(default=None)) -> dict[str, Any]:
    def _worker(ctx: TaskContext) -> dict[str, Any]:
        with Session(engine) as s:
            profile = s.get(Profile, 1)
            if query_id is not None:
                q = s.get(SavedQuery, query_id)
                targets = [q] if q else []
            else:
                targets = list(s.exec(select(SavedQuery).where(SavedQuery.enabled == True)).all())  # noqa: E712
            ctx.set_plan(total=len(targets), phase=f"Running {len(targets)} saved search query(s)")
            added = merged = filtered = 0
            errors: list[str] = []
            for idx, q in enumerate(targets, start=1):
                if ctx.cancel_requested:
                    break
                short_q = q.query[:58] + ("..." if len(q.query) > 58 else "")
                label = f"{q.provider} · {short_q}"
                ctx.set_current(label)
                st0 = time.monotonic()
                res = run_saved_query(s, q, profile)
                added += res.get("added", 0)
                merged += res.get("merged", 0)
                filtered += res.get("filtered_out", 0)
                err = res.get("error")
                if err:
                    errors.append(f"{q.provider}: {err}")
                ctx.record_step({
                    "stage": "fetch_queries",
                    "index": idx,
                    "total": len(targets),
                    "label": label,
                    "status": "error" if err else "ok",
                    "fetched": res.get("fetched", 0),
                    "added": res.get("added", 0),
                    "merged": res.get("merged", 0),
                    "filtered_out": res.get("filtered_out", 0),
                    "expired": 0,
                    "duration_ms": int((time.monotonic() - st0) * 1000),
                    "error": err,
                })
            return {"queries_run": len(targets), "added": added, "merged": merged, "filtered_out": filtered, "errors": errors}

    return _start_or_409(
        kind="run_queries",
        title="Run Saved Search Queries" if query_id is None else f"Run Query #{query_id}",
        worker=_worker,
        initial_phase="Starting search queries...",
    )


@router.post("/sourcing/task/start/reclassify", status_code=202)
def start_reclassify_task() -> dict[str, Any]:
    def _worker(ctx: TaskContext) -> dict[str, Any]:
        with Session(engine) as s:
            ctx.set_plan(total=1, phase="Reclassifying & re-scoring all jobs...")
            t0 = time.monotonic()
            res = reclassify_all_jobs(s)
            ctx.record_step({
                "stage": "code_filter",
                "index": 1,
                "total": 1,
                "label": "Reclassify & Re-score All",
                "status": "ok",
                "fetched": res["reclassified"],
                "added": 0,
                "merged": 0,
                "filtered_out": 0,
                "expired": 0,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "note": f"re-scored {res['reclassified']} job(s) with latest Scoring v5 rules",
            })
            return res

    return _start_or_409(
        kind="reclassify",
        title="Reclassify & Re-score All Jobs",
        worker=_worker,
        initial_phase="Re-scoring jobs...",
    )


@router.post("/sourcing/task/start/purge-mismatches", status_code=202)
def start_purge_mismatches_task() -> dict[str, Any]:
    def _worker(ctx: TaskContext) -> dict[str, Any]:
        with Session(engine) as s:
            ctx.set_plan(total=1, phase="Purging untouched AI Mismatch rows...")
            t0 = time.monotonic()
            res = purge_ai_mismatches(s)
            ctx.record_step({
                "stage": "prune",
                "index": 1,
                "total": 1,
                "label": "Purge AI Mismatches",
                "status": "ok",
                "fetched": 0,
                "added": 0,
                "merged": 0,
                "filtered_out": 0,
                "expired": res["deleted_mismatches"],
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "note": f"deleted {res['deleted_mismatches']} AI mismatch row(s)",
            })
            return res

    return _start_or_409(
        kind="purge_mismatches",
        title="Purge AI Mismatches",
        worker=_worker,
        initial_phase="Purging AI mismatch rows...",
    )


@router.post("/sourcing/task/start/gmail-sync", status_code=202)
def start_gmail_sync_task() -> dict[str, Any]:
    from ..services.gmail_sync import get_gmail_status, sync_gmail_alerts

    with Session(engine) as check_s:
        st = get_gmail_status(check_s)
        if not st["connected"]:
            raise HTTPException(
                status_code=400,
                detail="Gmail token needs authorization or refresh. Click 'Connect / Reconnect Gmail (OAuth)' in Configuration -> Quotas & Gmail.",
            )

    def _worker(ctx: TaskContext) -> dict[str, Any]:
        with Session(engine) as s:
            prof = s.get(Profile, 1)
            ctx.set_plan(total=1, phase="Syncing read-only Gmail JobAlerts & resolving official ATS portals...")
            t0 = time.monotonic()
            res = sync_gmail_alerts(s, prof)
            resolved = res.get("resolved") or {}
            extra_parts = []
            if resolved.get("upgraded_jobs_count"):
                extra_parts.append(f"{resolved['upgraded_jobs_count']} upgraded to official JD")
            if resolved.get("auto_added_boards"):
                extra_parts.append(f"{len(resolved['auto_added_boards'])} new ATS board(s)")
            note = (
                f"checked {res['emails_checked']} email(s) ({res['emails_skipped_dup']} dup), "
                f"+{res['added']} new, {res['merged']} merged"
                + (f" · {', '.join(extra_parts)}" if extra_parts else "")
            )
            ctx.record_step({
                "stage": "fetch_gmail",
                "index": 1,
                "total": 1,
                "label": f"Gmail OAuth · label:{res['label']}",
                "status": "error" if res.get("error") else "ok",
                "fetched": res.get("fetched", 0),
                "added": res.get("added", 0),
                "merged": res.get("merged", 0),
                "filtered_out": res.get("filtered_out", 0),
                "expired": 0,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "error": res.get("error"),
                "note": None if res.get("error") else note,
            })
            if not res.get("error") and (res.get("added") or (resolved.get("upgraded_jobs_count") or 0) > 0):
                trigger_background_gemini_verify(limit=_configured_ai_verify_limit(s))
            return res

    return _start_or_409(
        kind="gmail_sync",
        title="Gmail JobAlerts Sync (Read-Only OAuth)",
        worker=_worker,
        initial_phase="Opening JobAlerts label...",
    )


@router.post("/sourcing/gmail/backfill-indeed")
def backfill_indeed_endpoint(
    days: int = Query(default=30, ge=1, le=90),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    """Re-scan Indeed alert senders (default 30d), bypassing gmail_processed_ids for Indeed ONLY."""
    from ..services.gmail_sync import backfill_indeed_emails

    profile = session.get(Profile, 1)
    res = backfill_indeed_emails(session, profile, days=days)
    if res.get("error"):
        raise HTTPException(status_code=502, detail=str(res["error"]))
    return res


@router.post("/sourcing/task/start/resolve-alerts", status_code=202)
def start_resolve_alerts_task(
    max_jobs: int = Query(default=20, ge=1, le=60),
    max_new_probes: int = Query(default=12, ge=0, le=30),
) -> dict[str, Any]:
    from ..services.alert_resolver import resolve_alert_jobs

    def _worker(ctx: TaskContext) -> dict[str, Any]:
        with Session(engine) as s:
            prof = s.get(Profile, 1)
            ctx.set_plan(total=1, phase="Filtering alerts -> probing official ATS -> upgrading JDs...")
            t0 = time.monotonic()
            res = resolve_alert_jobs(s, prof, max_jobs=max_jobs, max_new_probes=max_new_probes)
            step_items: list[dict[str, Any]] = []
            for label in res.get("upgraded_samples") or []:
                step_items.append({"status": "ok", "label": f"Upgraded · {label}", "merged": 1, "added": 0, "filtered_out": 0})
            for b in res.get("auto_added_boards") or []:
                step_items.append({"status": "ok", "label": f"Auto-added ATS · {b}", "merged": 0, "added": 1, "filtered_out": 0})
            for sk in res.get("service_skipped_names") or []:
                step_items.append({"status": "skipped", "label": f"Service skipped · {sk}", "merged": 0, "added": 0, "filtered_out": 1})
            for u in (res.get("unmatched_samples") or [])[:12]:
                step_items.append({"status": "skipped", "label": f"No public ATS match · {u}", "merged": 0, "added": 0, "filtered_out": 0})
            probed_str = ", ".join((res.get("probed_names") or [])[:8])
            summary_note = (
                f"checked {res['checked_alerts']} alert(s) ({res['remaining_thin_alerts']} left), "
                f"{res['upgraded_jobs_count']} upgraded, "
                f"{len(res['auto_added_boards'])} new ATS board(s), "
                f"probed {res['probed_new_companies']}"
                + (f" [{probed_str}]" if probed_str else "")
                + f", {res['skipped_service']} service skipped"
            )
            total_steps = 1 + len(step_items)
            ctx.set_plan(total=total_steps, phase=f"Resolved {res['checked_alerts']} alert(s)")
            ctx.record_step({
                "stage": "resolve_alerts",
                "index": 1,
                "total": total_steps,
                "label": "Resolve Alert JDs → Official ATS (summary)",
                "status": "ok",
                "fetched": res.get("checked_alerts", 0),
                "added": len(res.get("auto_added_boards") or []),
                "merged": res.get("upgraded_jobs_count", 0),
                "filtered_out": res.get("skipped_service", 0),
                "expired": 0,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "note": summary_note,
            })
            for i, it in enumerate(step_items, start=2):
                ctx.record_step({
                    "stage": "resolve_alerts",
                    "index": i,
                    "total": total_steps,
                    "label": it["label"],
                    "status": it["status"],
                    "fetched": 0,
                    "added": it["added"],
                    "merged": it["merged"],
                    "filtered_out": it["filtered_out"],
                    "expired": 0,
                    "duration_ms": 0,
                })
            if (res.get("upgraded_jobs_count") or 0) > 0:
                trigger_background_gemini_verify(limit=_configured_ai_verify_limit(s))
            return res

    return _start_or_409(
        kind="resolve_alerts",
        title="Resolve Alert JDs -> Official ATS",
        worker=_worker,
        initial_phase="Scanning thin Gmail alert stubs...",
    )


@router.get("/events")
async def stream_task_events(
    request: Request,
    interval_secs: float = Query(default=1.0, ge=0.05, le=10.0),
    max_events: int = Query(default=0, ge=0, le=100),
) -> StreamingResponse:
    """Browser EventSource-compatible async SSE feed emitting scoped task/sync/gemini deltas."""

    def _digest(snap: dict[str, Any]) -> tuple[Any, ...]:
        ks = snap.get("kafka_stats") or {}
        return (
            snap.get("task_id"),
            snap.get("status"),
            snap.get("done"),
            snap.get("total"),
            snap.get("phase"),
            snap.get("current_label"),
            len(snap.get("logs") or []),
            ks.get("boards", 0),
            ks.get("fetched", 0),
            ks.get("added", 0),
            ks.get("errors", 0),
            snap.get("error"),
        )

    async def _event_gen():
        yield "retry: 3000\n\n"
        sent = 0
        last_sync_sig: tuple[Any, ...] | None = None
        last_gem_sig: tuple[Any, ...] | None = None
        while max_events == 0 or sent < max_events:
            if await request.is_disconnected():
                break
            sync_snap = task_manager.get_snapshot()
            gem_snap = gemini_task_manager.get_snapshot()
            sync_sig = _digest(sync_snap)
            gem_sig = _digest(gem_snap)
            sync_changed = sync_sig != last_sync_sig
            gem_changed = gem_sig != last_gem_sig
            last_sync_sig = sync_sig
            last_gem_sig = gem_sig

            if sync_changed and gem_changed:
                payload = {"sync": sync_snap, "gemini": gem_snap}
                yield f"event: task_snapshot\ndata: {json.dumps(payload)}\n\n"
            elif sync_changed:
                yield f"event: sync_snapshot\ndata: {json.dumps(sync_snap)}\n\n"
            elif gem_changed:
                yield f"event: gemini_snapshot\ndata: {json.dumps(gem_snap)}\n\n"
            else:
                yield ": keepalive\n\n"
            sent += 1
            if max_events == 0 or sent < max_events:
                await asyncio.sleep(interval_secs)

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
