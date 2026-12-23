from datetime import timedelta, timezone
import json
import os
import time
from typing import Any, Callable, Iterator
import httpx
from sqlmodel import Session, select

from ..database import backup_sqlite_db
from ..models import Company, DomainCooldown, Job, Profile, SavedQuery, SyncRun, utcnow
from .app_config import get_personal_config
from .aggregators import run_jsearch_auto_paced, run_saved_query
from .ats import compute_dedup_hash, infer_work_mode, normalize_bengaluru_location, strip_title_job_id
from .ats_sync import PUBLIC_SYNC_ATS, sync_company_jobs
from .alert_resolver import resolve_alert_jobs
from .auto_discovery import auto_audit_registries, auto_promote_from_jobs
from .classifier import classify_company
from .company_intel import build_job_enrichment, canonicalize_company_name, compute_jd_fingerprint, infer_company_domain
from .enterprise_sync import get_enterprise_portals, sync_enterprise_portal
from .gemini_sourcing import gemini_status, verify_job_with_gemini
from .gmail_sync import get_gmail_status, sync_gmail_alerts
from .ingestion import prune_noop_sync_runs, prune_raw_ingestion_events, record_sync_run
from .jd_enricher import enrich_thin_jobs
from .scoring import ENG_TITLE_KEYWORDS, is_bad_apply_domain, is_go_role, is_hard_mismatch_jd, score_job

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


def prune_stale_jobs(session: Session, *, max_age_days: int = 21) -> dict[str, Any]:
    """Delete inactive, expired, or genuinely stale untouched jobs (with rolling WAL-safe backup first)."""
    now = utcnow()
    cutoff_agg = now - timedelta(days=max(1, max_age_days))
    cutoff_agg_hard = now - timedelta(days=max(1, max_age_days * 2))
    cutoff_direct = now - timedelta(days=max(90, max_age_days))
    jobs = session.exec(select(Job)).all()
    backup_path = backup_sqlite_db(keep=5) if jobs else None

    deleted_inactive = 0
    deleted_expired = 0
    deleted_old = 0
    deleted_titles: list[str] = []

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
                    # Aggregator/board: avoid deleting a 22-41d role the same day it was discovered
                    if posted and posted < cutoff_agg_hard:
                        reason = "old"
                    elif discovered and discovered < cutoff_agg and (posted is None or posted < cutoff_agg):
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
    pruned_events = prune_raw_ingestion_events(session, ttl_days=get_personal_config(session).raw_event_ttl_days)
    pruned_runs = prune_noop_sync_runs(session, ttl_days=get_personal_config(session).raw_event_ttl_days)
    total = deleted_inactive + deleted_expired + deleted_old
    return {
        "max_age_days": max_age_days,
        "deleted_total": total,
        "deleted_inactive": deleted_inactive,
        "deleted_expired": deleted_expired,
        "deleted_old": deleted_old,
        "pruned_raw_events": pruned_events,
        "pruned_noop_runs": pruned_runs,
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
    """Stage 2: Normalize location/work_mode, persist enrichment_json, re-score with Scoring v5, refresh Company telemetry."""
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
                removed += 1
                why = cr if ct == "service" else ("Shady/wrapper apply URL" if is_bad_apply_domain(j.apply_url) else bad_reason)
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


def _ai_priority_key(job: Job) -> tuple[int, int, int]:
    tier_rank = {"gcc": 2, "established_product": 2}.get((job.company_type or "").lower(), 0)
    try:
        acc = int(json.loads(job.match_details_json or "{}").get("acceptance_score") or 0)
    except (json.JSONDecodeError, TypeError, ValueError):
        acc = 0
    return (tier_rank, acc, int(job.match_score or 0))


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
    base_total = (
        len(ats_targets)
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

    # --- Stage 1A: Direct Official ATS Watchlist ---
    skip_note = f" · Skipped {skipped_weekly_boards} weekly board(s) (synced <7d ago)" if skipped_weekly_boards > 0 else ""
    yield {"type": "phase", "stage": "fetch_ats", "label": f"Stage 1/3 · Fetching {len(ats_targets)} official ATS boards{skip_note}"}
    for company in ats_targets:
        if should_cancel and should_cancel():
            break
        idx += 1
        label = f"{company.ats_type} · {company.name}"
        yield {
            "type": "step_start",
            "stage": "fetch_ats",
            "index": idx,
            "total": planned_total,
            "label": label,
            "detail": f"slug={company.board_slug}",
        }
        st0 = time.monotonic()
        try:
            res = sync_company_jobs(
                session,
                company,
                profile,
                location_keywords=loc_kws,
                title_keywords=title_kws,
                cfg=pcfg,
            )
        except Exception as exc:
            session.rollback()
            res = {
                "company_id": company.id,
                "company_name": company.name,
                "ats_type": company.ats_type,
                "fetched": 0,
                "added": 0,
                "merged": 0,
                "filtered_out": 0,
                "expired": 0,
                "error": f"{label} crashed: {exc}",
            }
        ats_results.append(res)
        err = res.get("error")
        status = "ok"
        if err:
            status = "cooldown" if "cooldown" in err.lower() else "error"
            errors.append(f"{label}: {err}")
        yield {
            "type": "step_done",
            "stage": "fetch_ats",
            "index": idx,
            "total": planned_total,
            "label": label,
            "status": status,
            "fetched": res.get("fetched", 0),
            "added": res.get("added", 0),
            "merged": res.get("merged", 0),
            "filtered_out": res.get("filtered_out", 0),
            "expired": res.get("expired", 0),
            "duration_ms": int((time.monotonic() - st0) * 1000),
            "error": err,
        }

    # --- Stage 1B: Direct Official Tier-1 GCC Career Portals (zero SerpApi credits) ---
    if enterprise_targets:
        yield {"type": "phase", "stage": "fetch_enterprise", "label": f"Stage 1/3 · Fetching {len(enterprise_targets)} official Tier-1 GCC career portals"}
    for portal in enterprise_targets:
        if should_cancel and should_cancel():
            break
        idx += 1
        label = portal["label"]
        yield {
            "type": "step_start",
            "stage": "fetch_enterprise",
            "index": idx,
            "total": planned_total,
            "label": label,
            "detail": portal["host"],
        }
        st0 = time.monotonic()
        try:
            res = sync_enterprise_portal(session, portal, profile)
        except Exception as exc:
            session.rollback()
            res = {
                "portal": portal["key"],
                "company_name": portal["company_name"],
                "fetched": 0,
                "added": 0,
                "merged": 0,
                "filtered_out": 0,
                "error": f"{label} crashed: {exc}",
            }
        enterprise_results.append(res)
        err = res.get("error")
        status = "ok"
        if err:
            status = "cooldown" if "cooldown" in err.lower() else "error"
            errors.append(f"{label}: {err}")
        yield {
            "type": "step_done",
            "stage": "fetch_enterprise",
            "index": idx,
            "total": planned_total,
            "label": label,
            "status": status,
            "fetched": res.get("fetched", 0),
            "added": res.get("added", 0),
            "merged": res.get("merged", 0),
            "filtered_out": res.get("filtered_out", 0),
            "expired": res.get("expired", 0),
            "duration_ms": int((time.monotonic() - st0) * 1000),
            "error": err,
        }

    # --- Stage 1C: Wide-Net Saved Search API Queries ---
    if query_targets:
        yield {"type": "phase", "stage": "fetch_queries", "label": f"Stage 1/3 · Running {len(query_targets)} search API queries"}
    for q in query_targets:
        if should_cancel and should_cancel():
            break
        idx += 1
        short_q = q.query[:58] + ("..." if len(q.query) > 58 else "")
        label = f"{q.provider} · {short_q}"
        yield {
            "type": "step_start",
            "stage": "fetch_queries",
            "index": idx,
            "total": planned_total,
            "label": label,
            "detail": q.location,
        }
        st0 = time.monotonic()
        try:
            res = run_saved_query(session, q, profile)
        except Exception as exc:
            session.rollback()
            res = {
                "query_id": q.id,
                "provider": q.provider,
                "query": q.query,
                "fetched": 0,
                "added": 0,
                "merged": 0,
                "filtered_out": 0,
                "error": f"{q.provider} crashed: {exc}",
            }
        query_results.append(res)
        err = res.get("error")
        status = "ok"
        if err:
            status = "cooldown" if "cooldown" in err.lower() else "error"
            errors.append(f"{q.provider}: {err}")
        yield {
            "type": "step_done",
            "stage": "fetch_queries",
            "index": idx,
            "total": planned_total,
            "label": label,
            "status": status,
            "fetched": res.get("fetched", 0),
            "added": res.get("added", 0),
            "merged": res.get("merged", 0),
            "filtered_out": res.get("filtered_out", 0),
            "expired": res.get("expired", 0),
            "duration_ms": int((time.monotonic() - st0) * 1000),
            "error": err,
        }

    # --- Stage 1C-2: Additive Auto-Paced JSearch (lower merge precedence than Direct ATS/Enterprise/SerpApi) ---
    if jsearch_auto_enabled and not (should_cancel and should_cancel()):
        idx += 1
        yield {
            "type": "step_start",
            "stage": "fetch_queries",
            "index": idx,
            "total": planned_total,
            "label": "jsearch · Auto-paced rotated queries",
            "detail": "additive discovery",
        }
        st0 = time.monotonic()
        try:
            jr = run_jsearch_auto_paced(session, profile, cfg=pcfg)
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
                "duration_ms": int((time.monotonic() - st0) * 1000),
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
                "duration_ms": int((time.monotonic() - st0) * 1000),
                "error": str(exc),
            }

    # --- Stage 1E: Read-Only Gmail JobAlerts (auto-runs only when OAuth token is connected) ---
    if gmail_ready:
        idx += 1
        yield {
            "type": "step_start",
            "stage": "fetch_gmail",
            "index": idx,
            "total": planned_total,
            "label": "Gmail OAuth · JobAlerts label",
            "detail": "gmail.readonly",
        }
        st0 = time.monotonic()
        try:
            # Skip inline post-hook here because Stage 1F runs Resolve Alerts visibly right below!
            gr = sync_gmail_alerts(session, profile, auto_resolve=False)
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
            resolved_info = gr.get("resolved") or {}
            res_suffix = ""
            if resolved_info.get("upgraded_jobs_count") or resolved_info.get("auto_added_boards"):
                res_suffix = f" · {resolved_info.get('upgraded_jobs_count', 0)} resolved, {len(resolved_info.get('auto_added_boards') or [])} new ATS"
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
                "duration_ms": int((time.monotonic() - st0) * 1000),
                "error": gr.get("error"),
                "note": None if gr.get("error") else f"checked {gr['emails_checked']} email(s), +{gr['added']} new, {gr['merged']} merged{res_suffix}",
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
                "duration_ms": int((time.monotonic() - st0) * 1000),
                "error": str(exc),
            }

    # --- Stage 1F: Resolve Gmail Alert Stubs -> Official ATS Boards & Full JDs ---
    if resolve_alerts_enabled:
        idx += 1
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

    # --- Stage 1D: Full-JD Enrichment (Amazon JSON / Phenom jobDetail / Eightfold / JSON-LD) ---
    enriched_count = 0
    if include_enrich:
        idx += 1
        yield {"type": "phase", "stage": "enrich", "label": "Stage 1/3 · Enriching short & teaser official JDs"}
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

    # --- Stage 2A: Code-Level Filter & Rescore ---
    idx += 1
    yield {"type": "phase", "stage": "code_filter", "label": "Stage 2/3 · Code-level Scoring v4 & hard-gate filtering"}
    yield {
        "type": "step_start",
        "stage": "code_filter",
        "index": idx,
        "total": planned_total,
        "label": "Code filter · Scoring v4 + YOE>=6 + tier check",
        "detail": "re-evaluating discovered jobs",
    }
    st0 = time.monotonic()
    cf = _run_code_filter_stage(session, profile)
    yield {
        "type": "step_done",
        "stage": "code_filter",
        "index": idx,
        "total": planned_total,
        "label": "Code filter · Scoring v4 + YOE>=6 + tier check",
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

    # --- Stage 2B: Prune Closed / Expired / Stale ---
    if prune_stale:
        idx += 1
        yield {
            "type": "step_start",
            "stage": "prune",
            "index": idx,
            "total": planned_total,
            "label": f"Prune stale · >{max_age_days}d / inactive / expired",
            "detail": "protects shortlisted/applied+",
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
            "sample_deleted": [],
        }

    # --- Stage 2C: Auto-Flywheel (Aggregator -> Watchlist, ZERO buttons) ---
    idx += 1
    yield {
        "type": "step_start",
        "stage": "auto_flywheel",
        "index": idx,
        "total": planned_total,
        "label": "Auto-Flywheel · promote new product/GCC ATS boards",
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
            "label": "Auto-Flywheel · promote new product/GCC ATS boards",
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
            "label": "Auto-Flywheel · promote new product/GCC ATS boards",
            "status": "error",
            "fetched": 0,
            "added": 0,
            "merged": 0,
            "filtered_out": 0,
            "expired": 0,
            "duration_ms": int((time.monotonic() - st0) * 1000),
            "error": str(exc),
        }

    # --- Stage 2D: Weekly Auto Registry Audit (Tivrin -> Watchlist, ZERO buttons) ---
    idx += 1
    yield {
        "type": "step_start",
        "stage": "registry_audit",
        "index": idx,
        "total": planned_total,
        "label": "Weekly Registry Audit · Tivrin public ATS diff",
        "detail": "runs automatically every 7 days",
    }
    st0 = time.monotonic()
    try:
        reg = auto_audit_registries(session, profile, force=False, min_interval_days=7, max_probes=25)
        reg_added = reg.get("added") or []
        yield {
            "type": "step_done",
            "stage": "registry_audit",
            "index": idx,
            "total": planned_total,
            "label": "Weekly Registry Audit · Tivrin public ATS diff",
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
            "label": "Weekly Registry Audit · Tivrin public ATS diff",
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
    elif ai_enabled and profile:
        # Quota guard: align with _eligible_ai_queue() (skip <300c snippets, service, and hard mismatches!)
        unverified_jobs = [
            j
            for j in session.exec(select(Job).where(Job.status == "discovered", Job.is_active == True)).all()  # noqa: E712
            if not json.loads(j.match_details_json or "{}").get("ai_verdict")
            and len((j.jd_raw or "").strip()) >= 300
            and (j.company_type or "").lower() != "service"
            and (is_go_role(j.title, j.jd_raw) or not is_hard_mismatch_jd(j.title, j.jd_raw)[0])
        ]
        unverified_jobs.sort(key=_ai_priority_key, reverse=True)
        ai_queue = unverified_jobs[:ai_verify_limit]
        left_after = max(0, len(unverified_jobs) - len(ai_queue))
        actual_total = base_total + len(ai_queue)
        planned_total = actual_total
        yield {
            "type": "phase",
            "stage": "ai_verify",
            "label": (
                f"Stage 3/3 · Gemini ({gemini_status()['model']}) verifying {len(ai_queue)}/{len(unverified_jobs)} eligible unverified JDs"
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
                if (job.work_mode or "unknown") == "unknown" and verdict.get("work_mode") in {"remote", "hybrid", "onsite"}:
                    job.work_mode = str(verdict["work_mode"])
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
                    existing_ai_verdict=verdict,
                )
                job.match_score = score
                job.match_details_json = json.dumps(details)
                prev_enr = {}
                try:
                    prev_enr = json.loads(job.enrichment_json or "{}")
                except json.JSONDecodeError:
                    pass
                job.enrichment_json = json.dumps(build_job_enrichment(
                    company_name=job.company_name,
                    title=job.title,
                    jd_raw=job.jd_raw,
                    salary_text=job.salary_text,
                    date_posted=job.date_posted,
                    discovered_at=job.discovered_at,
                    repost_count=int(job.repost_count or 0),
                    seen_count=int(job.seen_count or 1),
                    existing=prev_enr if isinstance(prev_enr, dict) else {},
                    ai_verdict=verdict,
                ))
                session.add(job)
                session.commit()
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

    total_fetched = (
        sum(r.get("fetched", 0) for r in ats_results)
        + sum(r.get("fetched", 0) for r in enterprise_results)
        + sum(r.get("fetched", 0) for r in query_results)
    )
    total_added = (
        sum(r.get("added", 0) for r in ats_results)
        + sum(r.get("added", 0) for r in enterprise_results)
        + sum(r.get("added", 0) for r in query_results)
    )
    total_merged = (
        sum(r.get("merged", 0) for r in ats_results)
        + sum(r.get("merged", 0) for r in enterprise_results)
        + sum(r.get("merged", 0) for r in query_results)
    )
    total_filtered = (
        sum(r.get("filtered_out", 0) for r in ats_results)
        + sum(r.get("filtered_out", 0) for r in enterprise_results)
        + sum(r.get("filtered_out", 0) for r in query_results)
        + cf["removed"]
    )

    record_sync_run(
        session,
        source_name="on_demand_sync",
        company_name=f"{len(ats_results)} ATS + {len(enterprise_results)} GCC portals + {len(query_results)} queries + {ai_verified} AI",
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
        "ats_boards_synced": len(ats_results),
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
