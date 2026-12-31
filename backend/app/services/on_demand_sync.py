import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone
import json
import os
import queue
import threading
import time
from typing import Any, Callable, Iterator
import uuid
import httpx
from sqlmodel import Session, select

from .. import database as _db_mod
from ..database import DB_WRITE_LOCK, backup_sqlite_db
from ..models import Application, Company, DomainCooldown, Job, OutboxEvent, ProcessedEvent, Profile, SavedQuery, SyncRun, TimelineEvent, utcnow
from .app_config import get_personal_config, get_setting
from .aggregators import (
    apply_jsearch_auto_paced_batch,
    apply_saved_query_batch,
    fetch_jsearch_auto_paced_batch,
    fetch_saved_query_batch,
    plan_jsearch_auto_paced,
    run_jsearch_auto_paced,
    run_saved_query,
)
from .ats import compute_dedup_hash, infer_work_mode, normalize_bengaluru_location, strip_title_job_id
from .ats_sync import (
    PUBLIC_SYNC_ATS,
    apply_company_board_batch,
    async_fetch_company_board,
    sync_company_jobs,
)
from .ai_verify_service import (
    ai_priority_key as _ai_priority_key,
    apply_ai_verdict,
    eligible_ai_queue,
    is_gemini_in_cooldown,
    trip_gemini_cooldown,
)
from .alert_resolver import resolve_alert_jobs
from .auto_discovery import auto_audit_registries, auto_promote_from_jobs
from .classifier import classify_company
from .company_intel import build_job_enrichment, canonicalize_company_name, compute_jd_fingerprint, infer_company_domain
from .enterprise_sync import (
    apply_enterprise_portal_batch,
    fetch_enterprise_portal_batch,
    get_enterprise_portals,
    sync_enterprise_portal,
)
from .gemini_sourcing import gemini_status, verify_job_with_gemini
from .gmail_sync import (
    apply_gmail_alerts_batch,
    fetch_gmail_alerts_batch,
    get_gmail_status,
    plan_gmail_sync,
    sync_gmail_alerts,
)
from .http_utils import HostRateLimiter, create_async_http_client
from .ingestion import prune_noop_sync_runs, prune_raw_ingestion_events, record_sync_run
from .jd_enricher import enrich_thin_jobs
from .scoring import ENG_TITLE_KEYWORDS, is_bad_apply_domain, is_go_role, is_hard_mismatch_jd, score_job
from .sync_dispatcher import (
    ats_snaps_to_request,
    build_sync_dispatcher,
    enterprise_portals_to_request,
    get_fetch_backend,
    result_to_ats_batch,
    result_to_enterprise_batch,
)

DEFAULT_ENG_TITLE_KEYWORDS = list(ENG_TITLE_KEYWORDS)

# Only untouched/skipped roles may be auto-deleted by stale pruning.
PRUNABLE_STATUSES = {"discovered", "skipped"}


def _ensure_tz(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _is_provider_configured(provider: str) -> bool:
    if provider in {"serpapi_gjobs", "serpapi_workday"}:
        return bool(os.getenv("SERPAPI_API_KEY", "").strip())
    if provider == "jsearch":
        return bool(os.getenv("JSEARCH_RAPIDAPI_KEY", "").strip())
    return False


def _shutdown_pool_bounded(pool: ThreadPoolExecutor | None, *, cancelled: bool, timeout_secs: float = 10.0) -> None:
    if pool is None:
        return
    if cancelled:
        pool.shutdown(wait=False, cancel_futures=True)
        return
    t = threading.Thread(target=lambda: pool.shutdown(wait=True), daemon=True, name="pool-shutdown-join")
    t.start()
    t.join(timeout=timeout_secs)
    if t.is_alive():
        pool.shutdown(wait=False, cancel_futures=True)


def prune_stale_jobs(session: Session, *, max_age_days: int = 21) -> dict[str, Any]:
    """Delete inactive, expired, or genuinely stale untouched jobs (with rolling WAL-safe backup first)."""
    now = utcnow()
    cutoff_agg = now - timedelta(days=max(1, max_age_days))
    cutoff_agg_undated = now - timedelta(days=max(45, max_age_days))
    cutoff_agg_hard = now - timedelta(days=max(1, max_age_days * 2))
    cutoff_direct = now - timedelta(days=max(90, max_age_days))
    jobs = session.exec(select(Job)).all()
    backup_path = backup_sqlite_db(keep=5) if jobs else None

    deleted_inactive = 0
    deleted_expired = 0
    deleted_old = 0
    deleted_titles: list[str] = []

    with DB_WRITE_LOCK:
        for job in jobs:
            if job.status not in PRUNABLE_STATUSES:
                continue

            reason = ""
            if job.is_active is False:
                reason = "inactive"
            else:
                valid_through = _ensure_tz(job.valid_through)
                if valid_through and valid_through < now:
                    reason = "expired"
                else:
                    posted = _ensure_tz(job.date_posted)
                    discovered = _ensure_tz(job.discovered_at)
                    if job.primary_apply_kind == "direct_ats":
                        # Live official ATS postings stay open until closed or truly untouched >90d
                        if posted and posted < cutoff_direct and (not discovered or discovered < cutoff_direct):
                            reason = "old"
                    else:
                        # Aggregator/board: undated postings get a 45d grace window; dated rows keep 21d/42d windows
                        if posted is None:
                            if discovered and discovered < cutoff_agg_undated:
                                reason = "old"
                        elif posted < cutoff_agg_hard:
                            reason = "old"
                        elif discovered and discovered < cutoff_agg and posted < cutoff_agg:
                            reason = "old"

            if reason:
                if reason == "inactive":
                    deleted_inactive += 1
                elif reason == "expired":
                    deleted_expired += 1
                else:
                    deleted_old += 1
                deleted_titles.append(f"{job.company_name} — {job.title} ({reason})")
                session.delete(job)

        session.commit()
        raw_ttl = get_personal_config(session).raw_event_ttl_days
        pruned_events = prune_raw_ingestion_events(session, ttl_days=raw_ttl)
        pruned_runs = prune_noop_sync_runs(session, ttl_days=raw_ttl)
        pruned_outbox = 0
        pruned_processed = 0
        fn_outbox = getattr(_db_mod, "prune_published_outbox_events", None)
        if callable(fn_outbox):
            pruned_outbox = int(fn_outbox(session, ttl_days=7) or 0)
        else:
            cutoff_outbox = now - timedelta(days=7)
            old_outbox = session.exec(
                select(OutboxEvent).where(
                    OutboxEvent.status == "published",
                    OutboxEvent.created_at < cutoff_outbox,
                )
            ).all()
            to_del_ob = [
                r for r in old_outbox
                if r.published_at is None or (_ensure_tz(r.published_at) or now) < cutoff_outbox
            ]
            for r in to_del_ob:
                session.delete(r)
            if to_del_ob:
                session.commit()
            pruned_outbox = len(to_del_ob)
        fn_processed = getattr(_db_mod, "prune_processed_events", None)
        if callable(fn_processed):
            pruned_processed = int(fn_processed(session, ttl_days=14) or 0)
        else:
            cutoff_proc = now - timedelta(days=14)
            old_proc = session.exec(
                select(ProcessedEvent).where(ProcessedEvent.processed_at < cutoff_proc)
            ).all()
            for r in old_proc:
                session.delete(r)
            if old_proc:
                session.commit()
            pruned_processed = len(old_proc)
    total = deleted_inactive + deleted_expired + deleted_old
    return {
        "max_age_days": max_age_days,
        "deleted_total": total,
        "deleted_inactive": deleted_inactive,
        "deleted_expired": deleted_expired,
        "deleted_old": deleted_old,
        "pruned_raw_events": pruned_events,
        "pruned_noop_runs": pruned_runs,
        "pruned_outbox_events": pruned_outbox,
        "pruned_processed_events": pruned_processed,
        "backup_path": backup_path or "",
        "sample_deleted": deleted_titles[:15],
    }


def refresh_company_telemetry(session: Session) -> None:
    """Recompute Company board_health, last_job_seen_at, and roles_matched_ever from live DB + sync runs."""
    companies = session.exec(select(Company)).all()
    jobs = session.exec(select(Job)).all()
    cooldowns = {
        cd.domain.lower()
        for cd in session.exec(select(DomainCooldown)).all()
        if _ensure_tz(cd.cooldown_until) and _ensure_tz(cd.cooldown_until) > utcnow()
    }
    latest_run_by_co: dict[int, SyncRun] = {}
    for run in session.exec(select(SyncRun).where(SyncRun.company_id != None).order_by(SyncRun.started_at.desc())).all():  # noqa: E711
        if run.company_id is not None and run.company_id not in latest_run_by_co:
            latest_run_by_co[run.company_id] = run

    jobs_by_co: dict[int, list[Job]] = {}
    for j in jobs:
        if j.company_id is not None:
            jobs_by_co.setdefault(j.company_id, []).append(j)

    with DB_WRITE_LOCK:
        for co in companies:
            if co.id is None:
                continue
            co_jobs = jobs_by_co.get(co.id, [])
            if co_jobs:
                seen_times = [_ensure_tz(j.last_seen_at or j.discovered_at) for j in co_jobs if (j.last_seen_at or j.discovered_at)]
                if seen_times:
                    co.last_job_seen_at = max(seen_times)
                matched = sum(
                    1 for j in co_jobs
                    if j.match_score >= 70 and (json.loads(j.match_details_json or "{}").get("ai_verdict") or {}).get("is_true_match") is not False
                )
                co.roles_matched_ever = max(int(co.roles_matched_ever or 0), matched)

            lr = latest_run_by_co.get(co.id)
            specific_healths = {"ok_zero_blr", "slug_404", "rate_limited_429", "blocked_403", "timeout_error", "dns_error", "parse_error"}
            if lr and lr.status == "cooldown":
                co.board_health = "cooldown"
            elif lr and lr.status in {"error", "rate_limited"}:
                if co.board_health not in specific_healths:
                    co.board_health = "rate_limited_429" if lr.status == "rate_limited" else "error"
            elif co_jobs:
                co.board_health = "healthy"
            elif co.last_synced_at is not None or (lr and lr.status == "ok"):
                if co.board_health not in {"ok_zero_blr", "empty"}:
                    co.board_health = "ok_zero_blr"
            else:
                co.board_health = "new"
            if co.ats_type == "greenhouse" and "boards-api.greenhouse.io" in cooldowns:
                co.board_health = "cooldown"
            if not co.domain_tag:
                co.domain_tag = infer_company_domain(co.name, co.notes)
            session.add(co)
        session.commit()


def _run_code_filter_stage(session: Session, profile: Profile | None) -> dict[str, Any]:
    """Stage 4: Normalize location/work_mode, persist enrichment_json, re-score with Rule Scoring & Filters, refresh Company telemetry."""
    with DB_WRITE_LOCK:
        companies_by_id = {c.id: c for c in session.exec(select(Company)).all() if c.id is not None}
        jobs = session.exec(select(Job)).all()
        rescored = 0
        removed = 0
        removed_samples: list[str] = []
        for j in jobs:
            co = companies_by_id.get(j.company_id) if j.company_id else None
            raw_loc = j.location or ""
            j.location = normalize_bengaluru_location(raw_loc)
            j.title = strip_title_job_id(j.title) or j.title
            canon_co = canonicalize_company_name(j.company_name) or j.company_name
            j.dedup_hash = compute_dedup_hash(canon_co, j.title, j.location)
            j.jd_fingerprint = compute_jd_fingerprint(canon_co, j.jd_raw)
            if (j.work_mode or "unknown") == "unknown":
                j.work_mode = infer_work_mode(raw_loc, j.jd_raw)
            if j.first_seen_at is None:
                j.first_seen_at = j.discovered_at

            ct, cr = classify_company(profile, company_name=j.company_name, jd_raw=j.jd_raw, watchlisted_company=co)
            j.company_type = ct
            j.company_type_reason = cr

            existing_meta = {}
            try:
                existing_meta = json.loads(j.match_details_json or "{}")
            except json.JSONDecodeError:
                existing_meta = {}

            if j.status == "discovered":
                bad_jd, bad_reason = is_hard_mismatch_jd(j.title, j.jd_raw)
                keep_for_go_track = is_go_role(j.title, j.jd_raw, existing_meta.get("ai_verdict"))
                if ct == "service" or is_bad_apply_domain(j.apply_url) or (bad_jd and not keep_for_go_track):
                    why = cr if ct == "service" else ("Shady/wrapper apply URL" if is_bad_apply_domain(j.apply_url) else bad_reason)
                    has_app = (
                        j.id is not None
                        and session.exec(select(Application.id).where(Application.job_id == j.id).limit(1)).first() is not None
                    )
                    if has_app:
                        now_cf = utcnow()
                        was_closed = bool(j.listing_closed)
                        j.is_active = False
                        j.listing_closed = True
                        if j.closed_at is None:
                            j.closed_at = now_cf
                        j.updated_at = now_cf
                        session.add(j)
                        if not was_closed and j.id is not None:
                            session.add(TimelineEvent(
                                job_id=j.id,
                                event_type="auto_expired",
                                summary=f"Deactivated during code filter (retained due to existing application): {why}",
                                occurred_at=now_cf,
                            ))
                        continue
                    removed += 1
                    removed_samples.append(f"{j.company_name} — {j.title} ({why})")
                    session.delete(j)
                    continue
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
                existing_ai_verdict=existing_meta.get("ai_verdict"),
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
                ai_verdict=existing_meta.get("ai_verdict"),
            ))
            session.add(j)
            rescored += 1
        session.commit()
        refresh_company_telemetry(session)
        return {"rescored": rescored, "removed": removed, "removed_samples": removed_samples[:10]}


def iter_on_demand_sync_events(
    session: Session,
    *,
    include_ats: bool = True,
    include_weekly_boards: bool = False,
    include_enterprise: bool = True,
    include_enrich: bool = True,
    include_queries: bool = True,
    include_gmail: bool = True,
    include_ai_verify: bool = False,
    ai_verify_limit: int = 10,
    filter_by_profile: bool = True,
    prune_stale: bool = True,
    max_age_days: int = 21,
    should_cancel: Callable[[], bool] | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield live progress events for the 3-stage funnel: Wide Fetch -> Code Filter -> AI JD Verify."""
    t0 = time.monotonic()
    profile = session.get(Profile, 1)
    pcfg = get_personal_config(session)

    loc_kws: list[str] = []
    title_kws: list[str] = []
    if filter_by_profile:
        if profile:
            try:
                loc_kws = json.loads(profile.preferred_locations_json or "[]")
            except json.JSONDecodeError:
                loc_kws = []
        if not loc_kws:
            loc_kws = list(pcfg.target_cities)
        title_kws = list(pcfg.eng_title_keywords or DEFAULT_ENG_TITLE_KEYWORDS)

    ats_targets: list[Company] = []
    skipped_weekly_boards = 0
    if include_ats:
        now_cad = utcnow()
        weekly_cutoff = now_cad - timedelta(days=7)
        companies = session.exec(select(Company).where(Company.is_watchlisted == True)).all()  # noqa: E712
        for c in companies:
            if not (c.ats_type in PUBLIC_SYNC_ATS and c.board_slug):
                continue
            cadence = (getattr(c, "sync_cadence", "daily") or "daily").lower()
            if cadence == "weekly" and not include_weekly_boards:
                last_dt = _ensure_tz(c.last_sync_at or c.last_synced_at)
                if last_dt is not None and last_dt > weekly_cutoff:
                    skipped_weekly_boards += 1
                    continue
            ats_targets.append(c)

    query_targets: list[SavedQuery] = []
    if include_queries:
        queries = session.exec(select(SavedQuery).where(SavedQuery.enabled == True)).all()  # noqa: E712
        # Keep SerpApi queries untouched; run JSearch via calendar auto-paced runner (avoid duplicate spend!).
        query_targets = [
            q for q in queries
            if _is_provider_configured(q.provider) and not (q.provider == "jsearch" and pcfg.jsearch_enabled)
        ]

    jsearch_auto_enabled = bool(include_queries and pcfg.jsearch_enabled and _is_provider_configured("jsearch"))
    enterprise_targets: list[dict[str, Any]] = []
    if include_enterprise:
        weekly_cutoff_ent = utcnow() - timedelta(days=7)
        for p in get_enterprise_portals():
            if (p.get("sync_cadence") or "daily").lower() == "weekly" and not include_weekly_boards:
                last_run = session.exec(
                    select(SyncRun)
                    .where(
                        SyncRun.source_name == p["key"],
                        SyncRun.company_name == p["company_name"],
                        SyncRun.status == "ok",
                    )
                    .order_by(SyncRun.started_at.desc())
                    .limit(1)
                ).first()
                if last_run is not None:
                    last_ent_dt = _ensure_tz(last_run.started_at)
                    if last_ent_dt is not None and last_ent_dt > weekly_cutoff_ent:
                        skipped_weekly_boards += 1
                        continue
            enterprise_targets.append(p)
    gmail_ready = bool(include_gmail and get_gmail_status(session).get("connected"))
    resolve_alerts_enabled = bool(include_gmail)
    ai_enabled = bool(include_ai_verify and gemini_status()["configured"] and profile)
    backend_mode = get_fetch_backend()
    kafka_enq_steps = ((1 if ats_targets else 0) + (1 if enterprise_targets else 0)) if backend_mode == "go_kafka" else 0
    base_total = (
        kafka_enq_steps
        + len(ats_targets)
        + len(enterprise_targets)
        + len(query_targets)
        + (1 if jsearch_auto_enabled else 0)
        + (1 if gmail_ready else 0)
        + (1 if resolve_alerts_enabled else 0)
        + (1 if include_enrich else 0)
        + 1
        + (1 if prune_stale else 0)
        + 2
    )
    planned_total = base_total + (ai_verify_limit if ai_enabled else 0)

    yield {
        "type": "plan",
        "total_steps": planned_total,
        "stages": {
            "fetch_ats": len(ats_targets),
            "fetch_enterprise": len(enterprise_targets),
            "fetch_queries": len(query_targets),
            "fetch_gmail": 1 if gmail_ready else 0,
            "resolve_alerts": 1 if resolve_alerts_enabled else 0,
            "enrich": 1 if include_enrich else 0,
            "code_filter": 1,
            "prune": 1 if prune_stale else 0,
            "ai_verify": ai_verify_limit if ai_enabled else 0,
        },
        "ai_model": gemini_status()["model"] if ai_enabled else "",
    }

    idx = 0
    ats_results: list[dict[str, Any]] = []
    enterprise_results: list[dict[str, Any]] = []
    query_results: list[dict[str, Any]] = []
    errors: list[str] = []

    # --- Stage 1 (CONCURRENT): ATS + Enterprise Portals + Search Queries + JSearch + Gmail ---
    # Pure network I/O runs concurrently under per-host/global limiters (ZERO DB locks held during HTTP).
    # All results funnel into ONE serialized SQLite writer loop on the current thread/session.
    now_cd = utcnow()
    cooldown_map: dict[str, str] = {}
    for cd in session.exec(select(DomainCooldown)).all():
        until = _ensure_tz(cd.cooldown_until)
        if until and until > now_cd:
            cooldown_map[cd.domain.lower().strip()] = f"{cd.domain} is in cooldown until {until.isoformat()} ({cd.reason})."
    has_sitemaps = any(p.get("key") == "sitemap_jsonld" for p in enterprise_targets)
    sitemap_cache_raw = get_setting(session, "enterprise_sitemap_cache", {}) if has_sitemaps else {}
    sitemap_cache: dict[str, dict[str, str]] = sitemap_cache_raw if isinstance(sitemap_cache_raw, dict) else {}
    known_sitemap_urls: set[str] = (
        {u for u in session.exec(select(Job.canonical_url)).all() if u} if has_sitemaps else set()
    )

    companies_by_id = {c.id: c for c in ats_targets if c.id is not None}
    ats_snaps = [
        {"id": c.id, "name": c.name, "ats_type": c.ats_type, "board_slug": c.board_slug}
        for c in ats_targets
    ]
    queries_by_id = {q.id: q for q in query_targets if q.id is not None}
    query_snaps = [
        {"id": q.id, "provider": q.provider, "query": q.query, "location": q.location, "max_age_days": q.max_age_days}
        for q in query_targets
    ]
    jsearch_plan = plan_jsearch_auto_paced(session, cfg=pcfg) if jsearch_auto_enabled else None
    gmail_plan: dict[str, Any] | None = None
    gmail_plan_error: str | None = None
    if gmail_ready:
        try:
            gmail_plan = plan_gmail_sync(session)
        except Exception as exc:
            gmail_plan_error = str(exc)

    expected_stage1 = (
        len(ats_snaps)
        + len(enterprise_targets)
        + len(query_snaps)
        + (1 if jsearch_auto_enabled else 0)
        + (1 if gmail_ready else 0)
    )
    if expected_stage1 > 0:
        skip_note = f" · Skipped {skipped_weekly_boards} weekly board(s)/portal(s) (<7d ago)" if skipped_weekly_boards > 0 else ""
        yield {
            "type": "phase",
            "stage": "fetch_parallel",
            "label": (
                f"Stage 1/6 · Fetch sources: {len(ats_snaps)} ATS + {len(enterprise_targets)} portals"
                f" + {len(query_snaps) + (1 if jsearch_auto_enabled else 0)} queries"
                f"{' + Gmail' if gmail_ready else ''}{skip_note}"
            ),
        }

    result_q: queue.Queue[tuple[str, Any]] = queue.Queue()
    cancel_evt = threading.Event()
    bg_threads: list[threading.Thread] = []

    run_id_now = f"sync-{int(time.time())}-{uuid.uuid4().hex[:8]}"
    kafka_expected = (len(ats_snaps) + len(enterprise_targets)) if backend_mode == "go_kafka" else 0
    kafka_wait_active = False
    kafka_relay_obj = None
    if kafka_expected > 0:
        from .task_manager import task_manager as _tm

        _tm.begin_kafka_run(run_id_now, kafka_expected)
        kafka_wait_active = True

    if ats_snaps and backend_mode == "go_kafka":
        idx += 1
        try:
            from .kafka_events import ConfluentKafkaProducer, OutboxRelay, TOPIC_SYNC_REQUESTED, enqueue_outbox_event

            batch_req = ats_snaps_to_request(run_id_now, ats_snaps, cooldown_map)
            # Fan out 1 message per target keyed by host so all 3 Kafka partitions run in parallel
            # and one oversized/failing board never blocks or replays the other 268!
            ats_outbox_rows = []
            for target in batch_req.targets:
                single_payload = {
                    "schema_version": batch_req.schema_version,
                    "command_id": target.command_id,
                    "run_id": run_id_now,
                    "targets": [target.model_dump(mode="json")],
                }
                ats_outbox_rows.append(
                    enqueue_outbox_event(
                        session,
                        topic=TOPIC_SYNC_REQUESTED,
                        partition_key=target.host or run_id_now,
                        payload=single_payload,
                        event_id=target.command_id,
                        commit=False,
                    )
                )
            session.flush()
            ats_event_ids = [r.id for r in ats_outbox_rows if r.id is not None]
            session.commit()
            if kafka_relay_obj is None:
                kafka_relay_obj = OutboxRelay(ConfluentKafkaProducer())
            relay_stats = kafka_relay_obj.flush_pending(
                session,
                limit=max(500, len(ats_event_ids) + 50),
                event_ids=ats_event_ids,
            )
            ats_published = int(relay_stats.get("published") or 0)
            if ats_published < len(batch_req.targets):
                kafka_expected = max(0, kafka_expected - (len(batch_req.targets) - ats_published))
                _tm.update_kafka_expected(run_id_now, kafka_expected)
            st_lbl = "ok" if relay_stats.get("failed", 0) == 0 else "error"
            note = f"published={ats_published}/{len(batch_req.targets)} failed={relay_stats.get('failed', 0)} (1 msg/board across 3 partitions; results arrive on jobs.raw)"
            err_msg = None if st_lbl == "ok" else "Kafka outbox relay failed for one or more ATS boards"
            if err_msg:
                errors.append(err_msg)
        except Exception as exc:
            session.rollback()
            kafka_expected = max(0, kafka_expected - len(ats_snaps))
            _tm.update_kafka_expected(run_id_now, kafka_expected)
            st_lbl = "error"
            note = None
            err_msg = f"go_kafka ATS enqueue failed: {exc}"
            errors.append(err_msg)
        yield {
            "type": "step_done",
            "stage": "fetch_parallel",
            "index": idx,
            "total": planned_total,
            "label": f"Kafka outbox -> sync.requested ({len(ats_snaps)} ATS boards)",
            "status": st_lbl,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "duration_ms": 0,
            "error": err_msg,
            "note": note,
        }
        ats_snaps = []

    if enterprise_targets and backend_mode == "go_kafka":
        idx += 1
        try:
            from .kafka_events import ConfluentKafkaProducer, OutboxRelay, TOPIC_SYNC_REQUESTED, enqueue_outbox_event

            ent_req = enterprise_portals_to_request(
                run_id_now,
                enterprise_targets,
                cooldown_map,
                sitemap_cache=sitemap_cache,
                known_urls=known_sitemap_urls,
            )
            ent_outbox_rows = []
            for target in ent_req.targets:
                single_payload = {
                    "schema_version": ent_req.schema_version,
                    "command_id": target.command_id,
                    "run_id": run_id_now,
                    "targets": [target.model_dump(mode="json")],
                }
                ent_outbox_rows.append(
                    enqueue_outbox_event(
                        session,
                        topic=TOPIC_SYNC_REQUESTED,
                        partition_key=target.host or run_id_now,
                        payload=single_payload,
                        event_id=target.command_id,
                        commit=False,
                    )
                )
            session.flush()
            ent_event_ids = [r.id for r in ent_outbox_rows if r.id is not None]
            session.commit()
            if kafka_relay_obj is None:
                kafka_relay_obj = OutboxRelay(ConfluentKafkaProducer())
            relay_stats = kafka_relay_obj.flush_pending(
                session,
                limit=max(500, len(ent_event_ids) + 50),
                event_ids=ent_event_ids,
            )
            ent_published = int(relay_stats.get("published") or 0)
            if ent_published < len(ent_req.targets):
                kafka_expected = max(0, kafka_expected - (len(ent_req.targets) - ent_published))
                _tm.update_kafka_expected(run_id_now, kafka_expected)
            st_lbl = "ok" if relay_stats.get("failed", 0) == 0 else "error"
            note = f"published={ent_published}/{len(ent_req.targets)} failed={relay_stats.get('failed', 0)} (1 msg/portal across 3 partitions; results arrive on jobs.raw)"
            err_msg = None if st_lbl == "ok" else "Kafka outbox relay failed for one or more enterprise portals"
            if err_msg:
                errors.append(err_msg)
        except Exception as exc:
            session.rollback()
            kafka_expected = max(0, kafka_expected - len(enterprise_targets))
            _tm.update_kafka_expected(run_id_now, kafka_expected)
            st_lbl = "error"
            note = None
            err_msg = f"go_kafka enterprise enqueue failed: {exc}"
            errors.append(err_msg)
        yield {
            "type": "step_done",
            "stage": "fetch_parallel",
            "index": idx,
            "total": planned_total,
            "label": f"Kafka outbox -> sync.requested ({len(enterprise_targets)} enterprise portals)",
            "status": st_lbl,
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "duration_ms": 0,
            "error": err_msg,
            "note": note,
        }
        enterprise_targets = []

    if ats_snaps:
        def _run_ats_lane() -> None:
            if backend_mode == "go_http":
                try:
                    req = ats_snaps_to_request(run_id_now, ats_snaps, cooldown_map)
                    go_disp = build_sync_dispatcher("go_http")
                    results = go_disp.fetch_batch(req)
                    if len(results) != len(ats_snaps):
                        raise RuntimeError(f"Expected {len(ats_snaps)} ATS results, got {len(results)}")
                    snap_by_cmd = {t.command_id: s for t, s in zip(req.targets, ats_snaps)}
                    seen_cmds: set[str] = set()
                    paired: list[tuple[dict[str, Any], Any]] = []
                    for res in results:
                        if res.command_id not in snap_by_cmd or res.command_id in seen_cmds:
                            raise RuntimeError(f"Mismatched or duplicate ATS command_id in go_http response: {res.command_id!r}")
                        seen_cmds.add(res.command_id)
                        paired.append((snap_by_cmd[res.command_id], res))
                    for snap, res in paired:
                        result_q.put(("ats", (snap, result_to_ats_batch(snap, res))))
                    return
                except Exception as exc:
                    # Fail loudly (no silent fallback to Python).
                    for snap in ats_snaps:
                        result_q.put(("ats", (snap, {
                            "company_id": snap["id"],
                            "company_name": snap["name"],
                            "ats_type": snap["ats_type"],
                            "status": "error",
                            "error": f"go_http failed: {exc}",
                        })))
                    return

            async def _go() -> None:
                limiter = HostRateLimiter(global_limit=14, default_per_host=2)
                async with create_async_http_client(timeout=25.0) as client:
                    async def _one(snap: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
                        if cancel_evt.is_set():
                            return snap, {"status": "cancelled"}
                        try:
                            b = await async_fetch_company_board(
                                client,
                                limiter,
                                snap,
                                location_keywords=loc_kws,
                                title_keywords=title_kws,
                                cooldown_map=cooldown_map,
                            )
                            return snap, b
                        except Exception as exc:
                            return snap, {
                                "company_id": snap["id"],
                                "company_name": snap["name"],
                                "ats_type": snap["ats_type"],
                                "host": "",
                                "status": "error",
                                "rows": [],
                                "pre_filtered": 0,
                                "all_live_ids": None,
                                "collector": None,
                                "duration_ms": 0,
                                "error": f"{snap['ats_type']} fetch crashed: {exc}",
                                "http_status": None,
                                "err_health": "error",
                                "cooldown_code": None,
                                "cooldown_msg": "",
                            }

                    tasks = [asyncio.create_task(_one(s)) for s in ats_snaps]
                    for fut in asyncio.as_completed(tasks):
                        snap, batch = await fut
                        result_q.put(("ats", (snap, batch)))

            try:
                asyncio.run(_go())
            except Exception as exc:
                for snap in ats_snaps:
                    result_q.put(("ats", (snap, {"company_id": snap["id"], "company_name": snap["name"], "ats_type": snap["ats_type"], "status": "error", "error": f"ATS loop error: {exc}"})))

        t_ats = threading.Thread(target=_run_ats_lane, name="sync-ats-async", daemon=True)
        bg_threads.append(t_ats)
        t_ats.start()

    ent_pool: ThreadPoolExecutor | None = None
    if enterprise_targets and backend_mode == "go_http":
        def _run_enterprise_go_http() -> None:
            try:
                ent_req = enterprise_portals_to_request(
                    run_id_now,
                    enterprise_targets,
                    cooldown_map,
                    sitemap_cache=sitemap_cache,
                    known_urls=known_sitemap_urls,
                )
                go_disp = build_sync_dispatcher("go_http")
                results = go_disp.fetch_batch(ent_req)
                if len(results) != len(enterprise_targets):
                    raise RuntimeError(f"Expected {len(enterprise_targets)} enterprise results, got {len(results)}")
                portal_by_cmd = {t.command_id: p for t, p in zip(ent_req.targets, enterprise_targets)}
                seen_cmds: set[str] = set()
                paired: list[tuple[dict[str, Any], Any]] = []
                for res in results:
                    if res.command_id not in portal_by_cmd or res.command_id in seen_cmds:
                        raise RuntimeError(f"Mismatched or duplicate enterprise command_id in go_http response: {res.command_id!r}")
                    seen_cmds.add(res.command_id)
                    paired.append((portal_by_cmd[res.command_id], res))
                for portal, res in paired:
                    result_q.put(("enterprise", (portal, result_to_enterprise_batch(portal, res))))
            except Exception as exc:
                # Fail loudly (no silent fallback to Python).
                for portal in enterprise_targets:
                    result_q.put(("enterprise", (portal, {
                        "portal": portal["key"],
                        "company_name": portal["company_name"],
                        "host": portal["host"],
                        "label": portal.get("label") or portal["company_name"],
                        "status": "error",
                        "error": f"go_http failed: {exc}",
                        "duration_ms": 0,
                    })))

        t_ent = threading.Thread(target=_run_enterprise_go_http, name="sync-ent-go-http", daemon=True)
        bg_threads.append(t_ent)
        t_ent.start()
    elif enterprise_targets:
        ent_host_locks: dict[str, threading.Lock] = {}
        ent_locks_guard = threading.Lock()

        def _ent_host_lock(host_name: str) -> threading.Lock:
            hk = (host_name or "").lower().strip()
            with ent_locks_guard:
                lk = ent_host_locks.get(hk)
                if lk is None:
                    lk = threading.Lock()
                    ent_host_locks[hk] = lk
                return lk

        def _ent_worker(portal: dict[str, Any]) -> None:
            if cancel_evt.is_set():
                result_q.put(("enterprise", (portal, {"status": "cancelled"})))
                return
            try:
                with _ent_host_lock(portal["host"]):
                    if cancel_evt.is_set():
                        result_q.put(("enterprise", (portal, {"status": "cancelled"})))
                        return
                    b = fetch_enterprise_portal_batch(
                        portal,
                        cooldown_map=cooldown_map,
                        cfg=pcfg,
                        sitemap_cache=sitemap_cache,
                        known_urls=known_sitemap_urls,
                    )
                result_q.put(("enterprise", (portal, b)))
            except Exception as exc:
                result_q.put(("enterprise", (portal, {
                    "portal": portal["key"],
                    "company_name": portal["company_name"],
                    "host": portal["host"],
                    "label": portal.get("label") or portal["company_name"],
                    "status": "error",
                    "error": f"{portal.get('label') or portal['company_name']} crashed: {exc}",
                    "duration_ms": 0,
                })))

        ent_pool = ThreadPoolExecutor(max_workers=min(10, len(enterprise_targets)), thread_name_prefix="sync-ent")
        for portal in enterprise_targets:
            ent_pool.submit(_ent_worker, portal)

    qry_pool: ThreadPoolExecutor | None = None
    if query_snaps:
        def _qry_worker(q_snap: dict[str, Any]) -> None:
            if cancel_evt.is_set():
                result_q.put(("query", (q_snap, {"status": "cancelled"})))
                return
            try:
                b = fetch_saved_query_batch(q_snap, cooldown_map=cooldown_map, cfg=pcfg)
                result_q.put(("query", (q_snap, b)))
            except Exception as exc:
                result_q.put(("query", (q_snap, {
                    "query_id": q_snap["id"],
                    "provider": q_snap["provider"],
                    "query": q_snap["query"],
                    "host": q_snap["provider"],
                    "status": "error",
                    "error": f"{q_snap['provider']} crashed: {exc}",
                    "duration_ms": 0,
                })))

        qry_pool = ThreadPoolExecutor(max_workers=min(3, len(query_snaps)), thread_name_prefix="sync-qry")
        for qs in query_snaps:
            qry_pool.submit(_qry_worker, qs)

    if jsearch_auto_enabled and jsearch_plan is not None:
        def _js_worker() -> None:
            if cancel_evt.is_set():
                result_q.put(("jsearch", {"status": "cancelled"}))
                return
            try:
                result_q.put(("jsearch", fetch_jsearch_auto_paced_batch(jsearch_plan, cfg=pcfg)))
            except Exception as exc:
                result_q.put(("jsearch", {"skipped": False, "errors": [str(exc)], "postings": [], "queries_run": 0, "num_pages": 1, "credits_planned": 0, "duration_ms": 0}))

        t_js = threading.Thread(target=_js_worker, name="sync-jsearch", daemon=True)
        bg_threads.append(t_js)
        t_js.start()

    if gmail_ready:
        if gmail_plan is not None:
            def _gm_worker() -> None:
                if cancel_evt.is_set():
                    result_q.put(("gmail", {"status": "cancelled"}))
                    return
                try:
                    result_q.put(("gmail", fetch_gmail_alerts_batch(gmail_plan)))
                except Exception as exc:
                    result_q.put(("gmail", {"status": "error", "label": gmail_plan["label"], "error": str(exc), "postings": [], "emails_checked": 0, "emails_skipped_dup": 0, "processed_list": [], "collector": None, "duration_ms": 0}))

            t_gm = threading.Thread(target=_gm_worker, name="sync-gmail", daemon=True)
            bg_threads.append(t_gm)
            t_gm.start()
        else:
            result_q.put(("gmail", {"status": "error", "label": pcfg.gmail_alert_label, "error": gmail_plan_error or "Gmail auth unavailable", "postings": [], "emails_checked": 0, "emails_skipped_dup": 0, "processed_list": [], "collector": None, "duration_ms": 0}))

    # Serialized single-writer drain loop (strictly monotonic `idx`, ZERO concurrent SQLite writes!)
    remaining = (
        len(ats_snaps)
        + len(enterprise_targets)
        + len(query_snaps)
        + (1 if jsearch_auto_enabled else 0)
        + (1 if gmail_ready else 0)
    )
    while remaining > 0:
        if should_cancel and should_cancel():
            cancel_evt.set()
        try:
            kind, payload = result_q.get(timeout=0.5)
        except queue.Empty:
            continue
        remaining -= 1

        if kind == "ats":
            snap, batch = payload
            if batch.get("status") == "cancelled":
                continue
            idx += 1
            label = f"{snap['ats_type']} · {snap['name']}"
            co = companies_by_id.get(snap["id"])
            if co is not None:
                try:
                    res = apply_company_board_batch(
                        session, co, batch, profile=profile, location_keywords=loc_kws, title_keywords=title_kws, cfg=pcfg
                    )
                except Exception as exc:
                    session.rollback()
                    res = {"company_id": co.id, "company_name": co.name, "ats_type": co.ats_type, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "expired": 0, "duration_ms": int(batch.get("duration_ms") or 0), "error": f"{label} write failed: {exc}"}
            else:
                res = {"company_id": snap["id"], "company_name": snap["name"], "ats_type": snap["ats_type"], "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "expired": 0, "duration_ms": int(batch.get("duration_ms") or 0), "error": batch.get("error")}
            ats_results.append(res)
            err = res.get("error")
            st_lbl = "ok"
            if err:
                st_lbl = "cooldown" if "cooldown" in err.lower() else "error"
                errors.append(f"{label}: {err}")
            yield {
                "type": "step_done",
                "stage": "fetch_ats",
                "index": idx,
                "total": planned_total,
                "label": label,
                "status": st_lbl,
                "fetched": res.get("fetched", 0),
                "added": res.get("added", 0),
                "merged": res.get("merged", 0),
                "filtered_out": res.get("filtered_out", 0),
                "expired": res.get("expired", 0),
                "duration_ms": int(res.get("duration_ms") or 0),
                "error": err,
            }

        elif kind == "enterprise":
            portal, batch = payload
            if batch.get("status") == "cancelled":
                continue
            idx += 1
            label = portal["label"]
            try:
                res = apply_enterprise_portal_batch(session, batch, profile=profile, cfg=pcfg)
            except Exception as exc:
                session.rollback()
                res = {"portal": portal["key"], "company_name": portal["company_name"], "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "expired": 0, "duration_ms": int(batch.get("duration_ms") or 0), "error": f"{label} write failed: {exc}"}
            enterprise_results.append(res)
            err = res.get("error")
            st_lbl = "ok"
            if err:
                st_lbl = "cooldown" if "cooldown" in err.lower() else "error"
                errors.append(f"{label}: {err}")
            yield {
                "type": "step_done",
                "stage": "fetch_enterprise",
                "index": idx,
                "total": planned_total,
                "label": label,
                "status": st_lbl,
                "fetched": res.get("fetched", 0),
                "added": res.get("added", 0),
                "merged": res.get("merged", 0),
                "filtered_out": res.get("filtered_out", 0),
                "expired": res.get("expired", 0),
                "duration_ms": int(res.get("duration_ms") or 0),
                "error": err,
            }

        elif kind == "query":
            q_snap, batch = payload
            if batch.get("status") == "cancelled":
                continue
            idx += 1
            short_q = q_snap["query"][:58] + ("..." if len(q_snap["query"]) > 58 else "")
            label = f"{q_snap['provider']} · {short_q}"
            q_obj = queries_by_id.get(q_snap["id"])
            try:
                res = apply_saved_query_batch(session, q_obj, batch, profile=profile)
            except Exception as exc:
                session.rollback()
                res = {"query_id": q_snap["id"], "provider": q_snap["provider"], "query": q_snap["query"], "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "duration_ms": int(batch.get("duration_ms") or 0), "error": f"{q_snap['provider']} write failed: {exc}"}
            query_results.append(res)
            err = res.get("error")
            st_lbl = "ok"
            if err:
                st_lbl = "cooldown" if "cooldown" in err.lower() else "error"
                errors.append(f"{q_snap['provider']}: {err}")
            yield {
                "type": "step_done",
                "stage": "fetch_queries",
                "index": idx,
                "total": planned_total,
                "label": label,
                "status": st_lbl,
                "fetched": res.get("fetched", 0),
                "added": res.get("added", 0),
                "merged": res.get("merged", 0),
                "filtered_out": res.get("filtered_out", 0),
                "expired": 0,
                "duration_ms": int(res.get("duration_ms") or 0),
                "error": err,
            }

        elif kind == "jsearch":
            if payload.get("status") == "cancelled":
                continue
            idx += 1
            try:
                jr = apply_jsearch_auto_paced_batch(session, payload, profile=profile)
                query_results.append({
                    "provider": "jsearch",
                    "fetched": jr.get("fetched", 0),
                    "added": jr.get("added", 0),
                    "merged": jr.get("merged", 0),
                    "filtered_out": jr.get("filtered_out", 0),
                    "error": "; ".join(jr.get("errors") or []) if jr.get("errors") else None,
                })
                if jr.get("errors"):
                    errors.extend(f"jsearch: {e}" for e in (jr.get("errors") or [])[:2])
                yield {
                    "type": "step_done",
                    "stage": "fetch_queries",
                    "index": idx,
                    "total": planned_total,
                    "label": "jsearch · Auto-paced rotated queries",
                    "status": "skipped" if jr.get("skipped") else ("error" if (jr.get("errors") and not jr.get("fetched")) else "ok"),
                    "fetched": jr.get("fetched", 0),
                    "added": jr.get("added", 0),
                    "merged": jr.get("merged", 0),
                    "filtered_out": jr.get("filtered_out", 0),
                    "expired": 0,
                    "duration_ms": int(jr.get("duration_ms") or 0),
                    "error": "; ".join(jr.get("errors") or []) if jr.get("errors") else None,
                    "note": jr.get("reason") if jr.get("skipped") else f"{jr.get('queries_run', 0)}q × {jr.get('num_pages', 1)}p ({jr.get('credits_planned', 0)} cr{' · surplus' if jr.get('surplus_mode') else ''})",
                }
            except Exception as exc:
                session.rollback()
                errors.append(f"jsearch auto-paced: {exc}")
                yield {
                    "type": "step_done",
                    "stage": "fetch_queries",
                    "index": idx,
                    "total": planned_total,
                    "label": "jsearch · Auto-paced rotated queries",
                    "status": "error",
                    "fetched": 0,
                    "added": 0,
                    "merged": 0,
                    "filtered_out": 0,
                    "expired": 0,
                    "duration_ms": 0,
                    "error": str(exc),
                }

        elif kind == "gmail":
            if payload.get("status") == "cancelled":
                continue
            idx += 1
            try:
                if payload.get("collector") is None:
                    from .ingestion import RejectionCollector as _RC
                    payload["collector"] = _RC("gmail_alert", f"label:{payload.get('label') or pcfg.gmail_alert_label}")
                gr = apply_gmail_alerts_batch(session, payload, profile=profile)
                if gr.get("error"):
                    errors.append(f"Gmail Alerts: {gr['error']}")
                query_results.append({
                    "provider": "gmail_alert",
                    "fetched": gr.get("fetched", 0),
                    "added": gr.get("added", 0),
                    "merged": gr.get("merged", 0),
                    "filtered_out": gr.get("filtered_out", 0),
                    "error": gr.get("error"),
                })
                yield {
                    "type": "step_done",
                    "stage": "fetch_gmail",
                    "index": idx,
                    "total": planned_total,
                    "label": f"Gmail OAuth · label:{gr['label']}",
                    "status": "error" if gr.get("error") else "ok",
                    "fetched": gr.get("fetched", 0),
                    "added": gr.get("added", 0),
                    "merged": gr.get("merged", 0),
                    "filtered_out": gr.get("filtered_out", 0),
                    "expired": 0,
                    "duration_ms": int(gr.get("duration_ms") or 0),
                    "error": gr.get("error"),
                    "note": None if gr.get("error") else f"checked {gr['emails_checked']} email(s), +{gr['added']} new, {gr['merged']} merged",
                }
            except Exception as exc:
                session.rollback()
                errors.append(f"Gmail Alerts: {exc}")
                yield {
                    "type": "step_done",
                    "stage": "fetch_gmail",
                    "index": idx,
                    "total": planned_total,
                    "label": "Gmail OAuth · JobAlerts label",
                    "status": "error",
                    "fetched": 0,
                    "added": 0,
                    "merged": 0,
                    "filtered_out": 0,
                    "expired": 0,
                    "duration_ms": 0,
                    "error": str(exc),
                }

    _shutdown_pool_bounded(ent_pool, cancelled=cancel_evt.is_set())
    _shutdown_pool_bounded(qry_pool, cancelled=cancel_evt.is_set())
    for t in bg_threads:
        t.join(timeout=5.0)

    # --- Scatter-Gather Barrier (go_kafka): wait for ALL expected jobs.raw replies BEFORE Stage 2 ---
    # Ensures zero GIL/SQLite contention with Code Filter, accurate done/total, and no stray logs after Completed.
    kafka_completed_boards = 0
    if kafka_wait_active:
        from .task_manager import task_manager as _tm

        wait_timeout = max(0.0, float(os.getenv("KAFKA_WAIT_TIMEOUT_SECS", "600")))
        deadline = time.monotonic() + wait_timeout
        kp = _tm.get_kafka_progress(run_id_now)
        if kp["done"] < kp["expected"]:
            yield {
                "type": "phase",
                "stage": "fetch_parallel",
                "label": f"Stage 1/6 · Go + Kafka fetching ({kp['done']}/{kp['expected']} boards ingested)",
            }
        while kp["done"] < kp["expected"]:
            if should_cancel and should_cancel():
                errors.append(f"Kafka wait cancelled at {kp['done']}/{kp['expected']} boards.")
                break
            if time.monotonic() >= deadline:
                errors.append(f"Kafka wait timed out after {int(wait_timeout)}s at {kp['done']}/{kp['expected']} boards.")
                break
            time.sleep(0.5)
            kp = _tm.get_kafka_progress(run_id_now)
        kafka_completed_boards = kp["done"]
        idx += kafka_completed_boards
        errors.extend(kp["errors"])

    # --- Stage 2/6: Resolve Gmail Alert Stubs -> Official ATS Boards & Full JDs ---
    if resolve_alerts_enabled:
        idx += 1
        yield {"type": "phase", "stage": "resolve_alerts", "label": "Stage 2/6 · Alerts"}
        yield {
            "type": "step_start",
            "stage": "resolve_alerts",
            "index": idx,
            "total": planned_total,
            "label": "Resolve Alert JDs → Official ATS",
            "detail": "match DB / probe public ATS",
        }
        st0 = time.monotonic()
        try:
            rr = resolve_alert_jobs(session, profile, max_jobs=25, max_new_probes=12)
            probed_preview = ", ".join((rr.get("probed_names") or [])[:5])
            added_preview = ", ".join((rr.get("auto_added_boards") or [])[:4])
            note_parts = [
                f"checked {rr['checked_alerts']} ({rr['remaining_thin_alerts']} left)",
                f"{rr['upgraded_jobs_count']} upgraded",
                f"{len(rr.get('auto_added_boards') or [])} new ATS" + (f" ({added_preview})" if added_preview else ""),
                f"probed {rr['probed_new_companies']}" + (f" [{probed_preview}]" if probed_preview else ""),
                f"{rr['skipped_service']} service skipped",
            ]
            yield {
                "type": "step_done",
                "stage": "resolve_alerts",
                "index": idx,
                "total": planned_total,
                "label": "Resolve Alert JDs → Official ATS",
                "status": "ok",
                "fetched": rr.get("checked_alerts", 0),
                "added": len(rr.get("auto_added_boards") or []),
                "merged": rr.get("upgraded_jobs_count", 0),
                "filtered_out": rr.get("skipped_service", 0),
                "expired": 0,
                "duration_ms": int((time.monotonic() - st0) * 1000),
                "error": None,
                "note": " · ".join(note_parts),
            }
        except Exception as exc:
            session.rollback()
            errors.append(f"Resolve Alerts: {exc}")
            yield {
                "type": "step_done",
                "stage": "resolve_alerts",
                "index": idx,
                "total": planned_total,
                "label": "Resolve Alert JDs → Official ATS",
                "status": "error",
                "fetched": 0,
                "added": 0,
                "merged": 0,
                "filtered_out": 0,
                "expired": 0,
                "duration_ms": int((time.monotonic() - st0) * 1000),
                "error": str(exc),
            }

    # --- Stage 3/6: Full-JD Enrichment (Amazon JSON / Phenom jobDetail / Eightfold / JSON-LD) ---
    enriched_count = 0
    if include_enrich:
        idx += 1
        yield {"type": "phase", "stage": "enrich", "label": "Stage 3/6 · Enrich JDs"}
        yield {
            "type": "step_start",
            "stage": "enrich",
            "index": idx,
            "total": planned_total,
            "label": "JD Enricher · Amazon/Phenom/Eightfold/JSON-LD",
            "detail": "max 25 thin direct URLs",
        }
        st0 = time.monotonic()
        try:
            er = enrich_thin_jobs(session, profile=profile, limit=25, max_jd_chars=1000)
            enriched_count = er["enriched"]
            if er["errors"]:
                errors.extend(er["errors"][:3])
            yield {
                "type": "step_done",
                "stage": "enrich",
                "index": idx,
                "total": planned_total,
                "label": "JD Enricher · Amazon/Phenom/Eightfold/JSON-LD",
                "status": "ok",
                "fetched": er["checked"],
                "added": 0,
                "merged": 0,
                "filtered_out": er["marked_dead"],
                "expired": er["marked_dead"],
                "duration_ms": int((time.monotonic() - st0) * 1000),
                "error": None,
                "note": f"enriched {er['enriched']}/{er['checked']} ({er['marked_dead']} dead 404s, {er['remaining_thin']} still thin)",
            }
        except Exception as exc:
            session.rollback()
            errors.append(f"JD Enricher: {exc}")
            yield {
                "type": "step_done",
                "stage": "enrich",
                "index": idx,
                "total": planned_total,
                "label": "JD Enricher · Amazon/Phenom/Eightfold/JSON-LD",
                "status": "error",
                "fetched": 0,
                "added": 0,
                "merged": 0,
                "filtered_out": 0,
                "expired": 0,
                "duration_ms": int((time.monotonic() - st0) * 1000),
                "error": str(exc),
            }

    # --- Stage 4/6: Rule Scoring & Filters ---
    idx += 1
    yield {"type": "phase", "stage": "code_filter", "label": "Stage 4/6 · Score & filter"}
    yield {
        "type": "step_start",
        "stage": "code_filter",
        "index": idx,
        "total": planned_total,
        "label": "Rule Scoring & Filters",
        "detail": "re-evaluating discovered jobs",
    }
    st0 = time.monotonic()
    cf = _run_code_filter_stage(session, profile)
    yield {
        "type": "step_done",
        "stage": "code_filter",
        "index": idx,
        "total": planned_total,
        "label": "Rule Scoring & Filters",
        "status": "ok",
        "fetched": cf["rescored"] + cf["removed"],
        "added": 0,
        "merged": 0,
        "filtered_out": cf["removed"],
        "expired": 0,
        "duration_ms": int((time.monotonic() - st0) * 1000),
        "error": None,
        "note": f"kept {cf['rescored']}, removed {cf['removed']} mismatch/service",
    }

    # --- Stage 5/6: Cleanup (Prune Closed / Expired / Stale) ---
    if prune_stale:
        idx += 1
        yield {"type": "phase", "stage": "prune", "label": "Stage 5/6 · Cleanup"}
        yield {
            "type": "step_start",
            "stage": "prune",
            "index": idx,
            "total": planned_total,
            "label": f"Prune stale · >{max_age_days}d / inactive / expired",
            "detail": "protects shortlisted/referral_requested/applied+",
        }
        st0 = time.monotonic()
        prune_summary = prune_stale_jobs(session, max_age_days=max_age_days)
        yield {
            "type": "step_done",
            "stage": "prune",
            "index": idx,
            "total": planned_total,
            "label": f"Prune stale · >{max_age_days}d / inactive / expired",
            "status": "ok",
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": prune_summary["deleted_total"],
            "duration_ms": int((time.monotonic() - st0) * 1000),
            "error": None,
            "note": f"deleted {prune_summary['deleted_total']} (inactive={prune_summary['deleted_inactive']}, expired={prune_summary['deleted_expired']}, old={prune_summary['deleted_old']})",
        }
    else:
        prune_summary = {
            "max_age_days": max_age_days,
            "deleted_total": 0,
            "deleted_inactive": 0,
            "deleted_expired": 0,
            "deleted_old": 0,
            "pruned_raw_events": 0,
            "pruned_noop_runs": 0,
            "pruned_outbox_events": 0,
            "pruned_processed_events": 0,
            "sample_deleted": [],
        }

    # --- Board Discovery (Aggregator -> Watchlist, ZERO buttons) ---
    idx += 1
    yield {
        "type": "step_start",
        "stage": "auto_flywheel",
        "index": idx,
        "total": planned_total,
        "label": "Board Discovery · promote new product/GCC ATS boards",
        "detail": "from matched aggregator hits",
    }
    st0 = time.monotonic()
    try:
        fw = auto_promote_from_jobs(session, profile, max_probes=12)
        fw_added = fw.get("added") or []
        yield {
            "type": "step_done",
            "stage": "auto_flywheel",
            "index": idx,
            "total": planned_total,
            "label": "Board Discovery · promote new product/GCC ATS boards",
            "status": "ok",
            "fetched": fw.get("probed", 0),
            "added": len(fw_added),
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "duration_ms": int((time.monotonic() - st0) * 1000),
            "error": None,
            "note": f"added {len(fw_added)}: {', '.join(fw_added[:4])}" if fw_added else f"probed {fw.get('probed', 0)}, no new boards",
        }
    except Exception as exc:
        session.rollback()
        fw_added = []
        yield {
            "type": "step_done",
            "stage": "auto_flywheel",
            "index": idx,
            "total": planned_total,
            "label": "Board Discovery · promote new product/GCC ATS boards",
            "status": "error",
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "duration_ms": int((time.monotonic() - st0) * 1000),
            "error": str(exc),
        }

    # --- Weekly Registry Check (Public ATS updates -> Watchlist, ZERO buttons) ---
    idx += 1
    yield {
        "type": "step_start",
        "stage": "registry_audit",
        "index": idx,
        "total": planned_total,
        "label": "Registry Check · public ATS updates",
        "detail": "runs automatically every 7 days",
    }
    st0 = time.monotonic()
    try:
        reg = auto_audit_registries(session, profile, force=False, min_interval_days=7, max_probes=40)
        reg_added = reg.get("added") or []
        yield {
            "type": "step_done",
            "stage": "registry_audit",
            "index": idx,
            "total": planned_total,
            "label": "Registry Check · public ATS updates",
            "status": "skipped" if reg.get("skipped") else "ok",
            "fetched": reg.get("probed", 0),
            "added": len(reg_added),
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "duration_ms": int((time.monotonic() - st0) * 1000),
            "error": None,
            "note": reg.get("reason") if reg.get("skipped") else (
                f"added {len(reg_added)}: {', '.join(reg_added[:4])}" if reg_added else f"probed {reg.get('probed', 0)} verified candidates, 0 new"
            ),
        }
    except Exception as exc:
        session.rollback()
        reg_added = []
        yield {
            "type": "step_done",
            "stage": "registry_audit",
            "index": idx,
            "total": planned_total,
            "label": "Registry Check · public ATS updates",
            "status": "error",
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "duration_ms": int((time.monotonic() - st0) * 1000),
            "error": str(exc),
        }

    # --- Stage 3: Gemini AI JD Verification (cheapest Flash-Lite, throttled) ---
    ai_verified = 0
    ai_flagged_mismatch = 0
    if include_ai_verify and not ai_enabled:
        yield {
            "type": "step_done",
            "stage": "ai_verify",
            "index": idx,
            "total": planned_total,
            "label": "Gemini JD Verifier",
            "status": "skipped",
            "error": "GEMINI_API_KEY missing or profile incomplete.",
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "duration_ms": 0,
        }
    elif ai_enabled and profile and is_gemini_in_cooldown(session):
        yield {
            "type": "step_done",
            "stage": "ai_verify",
            "index": idx,
            "total": planned_total,
            "label": "Gemini JD Verifier",
            "status": "skipped",
            "error": "Gemini is in cooldown after HTTP 429.",
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "duration_ms": 0,
        }
    elif ai_enabled and profile:
        # Shared queue guard with sourcing.py (re-enters upgraded stub_metadata, skips <300c/service/hard mismatches while keeping Go Track).
        unverified_jobs, _already_ver, _skipped_ai = eligible_ai_queue(session, exclude_hard_mismatches=True)
        ai_queue = unverified_jobs[:ai_verify_limit]
        left_after = max(0, len(unverified_jobs) - len(ai_queue))
        actual_total = base_total + len(ai_queue)
        planned_total = actual_total
        yield {
            "type": "phase",
            "stage": "ai_verify",
            "label": (
                f"Stage 6/6 · AI Verify ({gemini_status()['model']}) — {len(ai_queue)}/{len(unverified_jobs)} eligible unverified JDs"
                + (f" ({left_after} will remain for Verify All)" if left_after else "")
            ),
            "total_steps": actual_total,
        }

        for q_idx, job in enumerate(ai_queue):
            if should_cancel and should_cancel():
                break
            idx += 1
            label = f"Gemini · {job.company_name} — {job.title[:44]}"
            yield {
                "type": "step_start",
                "stage": "ai_verify",
                "index": idx,
                "total": actual_total,
                "label": label,
                "detail": gemini_status()["model"],
            }
            st0 = time.monotonic()
            try:
                verdict = verify_job_with_gemini(job, profile)
                score = apply_ai_verdict(session, job, verdict, profile)
                ai_verified += 1
                is_match = bool(verdict.get("is_true_match"))
                if not is_match:
                    ai_flagged_mismatch += 1
                yoe_txt = f"{verdict.get('min_yoe')}+y" if verdict.get("min_yoe") is not None else "?y"
                note = f"{'MATCH' if is_match else 'MISMATCH'} · {yoe_txt} · fit {verdict.get('fit_score')}% · score {score}%"
                yield {
                    "type": "step_done",
                    "stage": "ai_verify",
                    "index": idx,
                    "total": actual_total,
                    "label": label,
                    "status": "ok",
                    "fetched": 1,
                    "added": 0,
                    "merged": 0,
                    "filtered_out": 0 if is_match else 1,
                    "expired": 0,
                    "duration_ms": int((time.monotonic() - st0) * 1000),
                    "error": None,
                    "note": note,
                }
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                msg = f"HTTP {code} from Gemini"
                if code == 429:
                    msg = "Gemini HTTP 429 rate limit/quota hit — stopping AI verification stage early; fetched jobs are saved."
                errors.append(f"{label}: {msg}")
                yield {
                    "type": "step_done",
                    "stage": "ai_verify",
                    "index": idx,
                    "total": actual_total,
                    "label": label,
                    "status": "error",
                    "fetched": 0,
                    "added": 0,
                    "merged": 0,
                    "filtered_out": 0,
                    "expired": 0,
                    "duration_ms": int((time.monotonic() - st0) * 1000),
                    "error": msg,
                }
                if code == 429:
                    trip_gemini_cooldown(session, status_code=429, hours=1, reason="Gemini 429 rate limit")
                    break
            except Exception as exc:
                msg = str(exc)
                errors.append(f"{label}: {msg}")
                yield {
                    "type": "step_done",
                    "stage": "ai_verify",
                    "index": idx,
                    "total": actual_total,
                    "label": label,
                    "status": "error",
                    "fetched": 0,
                    "added": 0,
                    "merged": 0,
                    "filtered_out": 0,
                    "expired": 0,
                    "duration_ms": int((time.monotonic() - st0) * 1000),
                    "error": msg,
                }

    kafka_final_stats = {"boards": 0, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "errors": 0}
    if kafka_wait_active:
        from .task_manager import task_manager as _tm

        kafka_final_stats = _tm.get_kafka_progress(run_id_now)["stats"]
        kafka_completed_boards = max(kafka_completed_boards, int(kafka_final_stats.get("boards") or 0))

    total_fetched = (
        sum(r.get("fetched", 0) for r in ats_results)
        + sum(r.get("fetched", 0) for r in enterprise_results)
        + sum(r.get("fetched", 0) for r in query_results)
        + int(kafka_final_stats.get("fetched") or 0)
    )
    total_added = (
        sum(r.get("added", 0) for r in ats_results)
        + sum(r.get("added", 0) for r in enterprise_results)
        + sum(r.get("added", 0) for r in query_results)
        + int(kafka_final_stats.get("added") or 0)
    )
    total_merged = (
        sum(r.get("merged", 0) for r in ats_results)
        + sum(r.get("merged", 0) for r in enterprise_results)
        + sum(r.get("merged", 0) for r in query_results)
        + int(kafka_final_stats.get("merged") or 0)
    )
    total_filtered = (
        sum(r.get("filtered_out", 0) for r in ats_results)
        + sum(r.get("filtered_out", 0) for r in enterprise_results)
        + sum(r.get("filtered_out", 0) for r in query_results)
        + int(kafka_final_stats.get("filtered_out") or 0)
        + cf["removed"]
    )

    ats_count_summary = len(ats_results) + kafka_completed_boards if kafka_wait_active else len(ats_results)
    record_sync_run(
        session,
        source_name="on_demand_sync",
        company_name=(
            f"{kafka_completed_boards} Kafka boards/portals + {len(query_results)} queries + {ai_verified} AI"
            if kafka_wait_active
            else f"{len(ats_results)} ATS + {len(enterprise_results)} GCC portals + {len(query_results)} queries + {ai_verified} AI"
        ),
        status="partial" if errors else "ok",
        fetched=total_fetched,
        added=total_added,
        merged=total_merged,
        filtered=total_filtered,
        expired=prune_summary["deleted_total"],
        duration_ms=int((time.monotonic() - t0) * 1000),
        error="; ".join(errors[:3]),
    )

    summary = {
        "ats_boards_synced": ats_count_summary,
        "skipped_weekly_boards": skipped_weekly_boards,
        "enterprise_portals_synced": len(enterprise_results),
        "queries_run": len(query_results),
        "fetched": total_fetched,
        "added": total_added,
        "merged": total_merged,
        "filtered_out": total_filtered,
        "enriched_count": enriched_count,
        "deleted_total": prune_summary["deleted_total"],
        "deleted_inactive": prune_summary["deleted_inactive"],
        "deleted_expired": prune_summary["deleted_expired"],
        "deleted_old": prune_summary["deleted_old"],
        "ai_verified": ai_verified,
        "ai_flagged_mismatch": ai_flagged_mismatch,
        "auto_added_companies": list(fw_added) + list(reg_added),
        "sample_deleted": prune_summary["sample_deleted"],
        "errors": errors,
        "ats_results": ats_results,
        "query_results": query_results,
    }
    yield {"type": "complete", "summary": summary, "duration_ms": int((time.monotonic() - t0) * 1000)}


def run_on_demand_sync(
    session: Session,
    *,
    include_ats: bool = True,
    include_weekly_boards: bool = False,
    include_enterprise: bool = True,
    include_enrich: bool = True,
    include_queries: bool = True,
    include_gmail: bool = True,
    include_ai_verify: bool = False,
    ai_verify_limit: int = 10,
    filter_by_profile: bool = True,
    prune_stale: bool = True,
    max_age_days: int = 21,
) -> dict[str, Any]:
    """Run one complete user-triggered sync across configured sources and prune stale postings."""
    summary: dict[str, Any] = {}
    for evt in iter_on_demand_sync_events(
        session,
        include_ats=include_ats,
        include_weekly_boards=include_weekly_boards,
        include_enterprise=include_enterprise,
        include_enrich=include_enrich,
        include_queries=include_queries,
        include_gmail=include_gmail,
        include_ai_verify=include_ai_verify,
        ai_verify_limit=ai_verify_limit,
        filter_by_profile=filter_by_profile,
        prune_stale=prune_stale,
        max_age_days=max_age_days,
    ):
        if evt.get("type") == "complete":
            summary = evt["summary"]
    return summary
