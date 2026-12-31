from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from typing import Any
from fastapi import APIRouter, Depends, Query
from sqlmodel import Session, select

from ..database import get_session
from ..models import AnswerBankItem, Application, Job, Profile, ResumeVariant, SyncRun, TimelineEvent, VALID_ATS_TYPES, VALID_JOB_STATUSES
from ..schemas import AnswerBankRead, AutofillPayload
from ..serializers import job_to_read, profile_to_read, resume_to_read
from ..services.tailoring import get_llm_status

router = APIRouter(prefix="/api", tags=["analytics"])

APPLIED_OR_BEYOND = {"applied", "assessment", "screening", "interview", "offer", "rejected", "ghosted", "withdrawn"}
CALLBACK_STAGES = {"screening", "assessment", "interview", "offer"}
REJECTED_STAGES = {"rejected"}
RESPONDED_STAGES = CALLBACK_STAGES

_KNOWN_ALERT_SUBSOURCES = {"indeed", "linkedin", "naukri", "instahyre", "wellfound", "cutshort"}
_DIRECT_ATS_SOURCES = {"greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee", "rippling_ats"}
_SOURCE_ROI_META: dict[str, dict[str, Any]] = {
    "jibe_official": {
        "low_roi": True,
        "roi_tier": "low",
        "warning": "Low ROI / brittle enterprise portal scraper — verify postings manually before prioritizing.",
    },
    "jsearch": {
        "low_roi": True,
        "roi_tier": "low",
        "warning": "Low ROI metered aggregator (RapidAPI) — lower precision and yield than Direct ATS sync.",
    },
}


def _to_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _safe_json_dict(raw: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def _scorecard_source_key(j: Job) -> str:
    src = (j.source or "manual").strip().lower()
    if src == "ats_sync":
        return (j.ats_type or "ats_sync").strip().lower()
    if src == "gmail_alert":
        sub = (getattr(j, "sub_source", None) or "").strip().lower()
        if not sub and (j.ats_type or "").strip().lower() in _KNOWN_ALERT_SUBSOURCES:
            sub = (j.ats_type or "").strip().lower()
        return f"gmail_alert:{sub}" if sub else "gmail_alert:other"
    return src


def _is_recommended_job(j: Job, md: dict[str, Any]) -> bool:
    if not j.is_active or j.listing_closed:
        return False
    if j.status != "discovered":
        return False
    if len((j.jd_raw or "").strip()) < 300:
        return False
    if (j.company_type or "") not in {"gcc", "established_product"}:
        return False
    av = md.get("ai_verdict")
    if isinstance(av, dict) and av.get("is_true_match") is False:
        return False
    reasons = md.get("reasons")
    if isinstance(reasons, list) and any(str(r).lower().startswith("hard mismatch:") for r in reasons):
        return False
    return (j.match_score or 0) >= 35


def _new_scorecard_bucket(src_name: str) -> dict[str, Any]:
    roi = _SOURCE_ROI_META.get(src_name)
    if roi is not None:
        low_roi = bool(roi["low_roi"])
        roi_tier = str(roi["roi_tier"])
        warning = str(roi["warning"])
    else:
        low_roi = False
        roi_tier = "high" if src_name in _DIRECT_ATS_SOURCES else "normal"
        warning = None
    return {
        "runs": 0,
        "fetched": 0,
        "added": 0,
        "historical_added": 0,
        "merged": 0,
        "filtered": 0,
        "errors": 0,
        "active_jobs": 0,
        "inactive_jobs": 0,
        "historical_jobs": 0,
        "ai_verified": 0,
        "ai_match": 0,
        "applied": 0,
        "responded": 0,
        "rejected": 0,
        "historical_applied": 0,
        "historical_callbacks": 0,
        "historical_rejected": 0,
        "low_roi": low_roi,
        "roi_tier": roi_tier,
        "warning": warning,
        "_ages": [],
    }


def _scorecard_sort_key(item: tuple[str, dict[str, Any]]) -> tuple[Any, ...]:
    src_name, sc = item
    cb_rate = sc["callback_rate_pct"] if sc["callback_rate_pct"] is not None else -1.0
    ai_rate = sc["ai_true_match_rate_pct"] if sc["ai_true_match_rate_pct"] is not None else -1.0
    return (
        1 if sc["low_roi"] else 0,
        -cb_rate,
        -ai_rate,
        -sc["active_jobs"],
        -sc["added_per_1k_fetched"],
        sc["error_rate_pct"],
        -sc["added"],
        src_name,
    )


@router.get("/analytics")
def get_analytics(session: Session = Depends(get_session)) -> dict[str, Any]:
    all_jobs = session.exec(select(Job)).all()
    jobs = [j for j in all_jobs if j.is_active]
    inactive_jobs = len(all_jobs) - len(jobs)
    now = datetime.now(timezone.utc)

    status_counts = Counter(j.status for j in jobs)
    ats_counts = Counter(j.ats_type for j in jobs)
    source_counts = Counter(j.source for j in jobs)
    work_mode_counts = Counter(j.work_mode for j in jobs)

    applied_count = sum(1 for j in jobs if j.status in APPLIED_OR_BEYOND)
    applied_7d = sum(
        1
        for j in jobs
        if j.status in APPLIED_OR_BEYOND
        and j.applied_at is not None
        and _to_utc(j.applied_at) >= now - timedelta(days=7)
    )
    active_interviews = status_counts.get("interview", 0)
    callback_count = sum(1 for j in jobs if j.status in CALLBACK_STAGES)
    rejected_count = status_counts.get("rejected", 0)
    responded_count = callback_count
    interview_count = sum(1 for j in jobs if j.status in {"interview", "offer"})
    offer_count = status_counts.get("offer", 0)
    funnel = {
        "discovered": status_counts.get("discovered", 0),
        "shortlisted": status_counts.get("shortlisted", 0) + status_counts.get("tailored", 0),
        "referral_requested": status_counts.get("referral_requested", 0),
        "applied": applied_count,
        "callback": callback_count,
        "interview": interview_count,
        "offer": offer_count,
    }

    avg_score = round(sum(j.match_score for j in jobs) / len(jobs), 1) if jobs else 0.0
    callback_rate = round((callback_count / applied_count) * 100, 1) if applied_count else 0.0
    rejection_rate = round((rejected_count / applied_count) * 100, 1) if applied_count else 0.0
    # Keep response_rate aligned with true recruiter callbacks (never inflated by rejections).
    response_rate = callback_rate

    md_by_job_id: dict[int, dict[str, Any]] = {}
    enr_by_job_id: dict[int, dict[str, Any]] = {}
    recommended_scores: list[float] = []
    for j in jobs:
        md = _safe_json_dict(j.match_details_json)
        enr = _safe_json_dict(j.enrichment_json)
        if j.id is not None:
            md_by_job_id[j.id] = md
            enr_by_job_id[j.id] = enr
        if _is_recommended_job(j, md):
            acc = md.get("acceptance_score")
            if isinstance(acc, (int, float)) and not isinstance(acc, bool):
                recommended_scores.append(float(acc))
            else:
                recommended_scores.append(float(j.match_score or 0))
    avg_match_score_recommended = (
        round(sum(recommended_scores) / len(recommended_scores), 1) if recommended_scores else 0.0
    )

    due_entries: list[tuple[Any, bool, datetime]] = []
    overdue_follow_ups_count = 0
    upcoming_follow_ups_count = 0
    stale_cutoff = now - timedelta(days=7)
    upcoming_cutoff = now + timedelta(days=3)
    for j in jobs:
        if j.status in {"rejected", "withdrawn", "skipped", "offer"}:
            continue
        follow_up = _to_utc(j.follow_up_at) if j.follow_up_at else None
        applied_at = _to_utc(j.applied_at) if j.applied_at else None
        if follow_up and follow_up <= upcoming_cutoff:
            is_overdue = follow_up <= now
            if is_overdue:
                overdue_follow_ups_count += 1
            else:
                upcoming_follow_ups_count += 1
            due_entries.append((job_to_read(j), is_overdue, follow_up))
        elif j.status == "applied" and applied_at and applied_at <= stale_cutoff:
            overdue_follow_ups_count += 1
            due_entries.append((job_to_read(j), True, applied_at))

    due_entries.sort(key=lambda entry: (0 if entry[1] else 1, entry[2]))
    due_follow_ups_total = len(due_entries)
    due_follow_ups = [entry[0] for entry in due_entries[:10]]
    due_follow_ups_items = [{**entry[0].model_dump(), "is_overdue": entry[1]} for entry in due_entries[:10]]

    # Data health telemetry (honest completeness snapshot)
    full_jd_count = sum(1 for j in jobs if len((j.jd_raw or "").strip()) >= 1000)
    ai_verified_count = 0
    enriched_count = 0
    for j in jobs:
        md = md_by_job_id.get(j.id, _safe_json_dict(j.match_details_json)) if j.id is not None else _safe_json_dict(j.match_details_json)
        enr = enr_by_job_id.get(j.id, _safe_json_dict(j.enrichment_json)) if j.id is not None else _safe_json_dict(j.enrichment_json)
        is_full = len((j.jd_raw or "").strip()) >= 1000 or str(enr.get("jd_completeness") or "").lower() == "full"
        av = md.get("ai_verdict")
        has_ai_verdict = isinstance(av, dict) and "is_true_match" in av
        if has_ai_verdict:
            ai_verified_count += 1
        if is_full or has_ai_verdict:
            enriched_count += 1
    work_mode_known_count = sum(1 for j in jobs if (j.work_mode or "unknown") != "unknown")
    evergreen_60d_count = 0
    undated_count = 0
    for j in jobs:
        if not j.date_posted:
            undated_count += 1
        else:
            dp = _to_utc(j.date_posted)
            if (now - dp).days > 60:
                evergreen_60d_count += 1

    # Empirical outcome telemetry (compounding callback analytics once applications are logged)
    jobs_by_id = {j.id: j for j in jobs if j.id is not None}
    apps = session.exec(select(Application)).all()
    app_by_job_id = {a.job_id: a for a in apps}
    ref_event_job_ids = {
        ev_job_id
        for ev_job_id in session.exec(
            select(TimelineEvent.job_id).where(TimelineEvent.event_type == "referral_requested")
        ).all()
        if ev_job_id is not None
    }
    asked_job_ids = {
        j.id
        for j in jobs
        if j.id is not None and (j.status == "referral_requested" or j.id in ref_event_job_ids)
    }
    still_waiting = sum(1 for j in jobs if j.status == "referral_requested")
    overdue_ref_followups = sum(
        1
        for j in jobs
        if j.status == "referral_requested" and j.follow_up_at is not None and _to_utc(j.follow_up_at) < now
    )
    got_referral_applied = 0
    no_reply_direct_applied = 0
    for j in jobs:
        if j.id is not None and j.id in ref_event_job_ids and j.status in APPLIED_OR_BEYOND:
            app_row = app_by_job_id.get(j.id)
            if app_row is not None and bool(app_row.had_referral):
                got_referral_applied += 1
            else:
                no_reply_direct_applied += 1
    referral_funnel = {
        "asked_total": len(asked_job_ids),
        "still_waiting": still_waiting,
        "overdue_followups": overdue_ref_followups,
        "got_referral_applied": got_referral_applied,
        "no_reply_direct_applied": no_reply_direct_applied,
    }
    by_resume: dict[str, dict[str, int]] = {}
    unassigned_resume_apps: dict[str, int] = {"applied": 0, "responded": 0, "rejected": 0}
    by_window: dict[str, dict[str, int]] = {
        "morning_9_11_ist": {"applied": 0, "responded": 0, "rejected": 0},
        "other_hours": {"applied": 0, "responded": 0, "rejected": 0},
    }
    by_referral: dict[str, dict[str, int]] = {
        "with_referral": {"applied": 0, "responded": 0, "rejected": 0},
        "direct_no_ref": {"applied": 0, "responded": 0, "rejected": 0},
    }
    ist_tz = timezone(timedelta(hours=5, minutes=30))
    for a in apps:
        j = jobs_by_id.get(a.job_id)
        if not j or j.status not in APPLIED_OR_BEYOND:
            continue
        is_callback = j.status in CALLBACK_STAGES
        is_rejected = j.status in REJECTED_STAGES
        rname = (a.resume_snapshot_name or "").strip()
        if rname and rname.lower() != "unassigned":
            bucket = by_resume.setdefault(rname, {"applied": 0, "responded": 0, "rejected": 0})
            bucket["applied"] += 1
            if is_callback:
                bucket["responded"] += 1
            if is_rejected:
                bucket["rejected"] += 1
        else:
            unassigned_resume_apps["applied"] += 1
            if is_callback:
                unassigned_resume_apps["responded"] += 1
            if is_rejected:
                unassigned_resume_apps["rejected"] += 1
        eff_hour = a.applied_hour_ist
        if eff_hour is None and a.applied_at is not None:
            eff_hour = _to_utc(a.applied_at).astimezone(ist_tz).hour
        win_key = "morning_9_11_ist" if (eff_hour is not None and 9 <= eff_hour < 11) else "other_hours"
        by_window[win_key]["applied"] += 1
        if is_callback:
            by_window[win_key]["responded"] += 1
        if is_rejected:
            by_window[win_key]["rejected"] += 1
        ref_key = "with_referral" if a.had_referral else "direct_no_ref"
        by_referral[ref_key]["applied"] += 1
        if is_callback:
            by_referral[ref_key]["responded"] += 1
        if is_rejected:
            by_referral[ref_key]["rejected"] += 1

    assigned_applied = sum(v["applied"] for v in by_resume.values())
    variants_with_min_sample = sum(1 for v in by_resume.values() if v["applied"] >= 5)
    resume_ab_summary = {
        "assigned_variant_count": len(by_resume),
        "assigned_applied": assigned_applied,
        "unassigned_applied": unassigned_resume_apps["applied"],
        "has_comparable_variants": len(by_resume) >= 2,
        "min_sample_met": variants_with_min_sample >= 2,
        "note": (
            "Unassigned legacy applications are excluded from Resume A/B variant comparison to prevent artificial lift."
            if unassigned_resume_apps["applied"] > 0
            else "All tracked applications are linked to named resume variants."
        ),
    }

    # Gold Layer: Per-Source Quality Scorecard (historical sync totals clearly separated from active counts)
    sync_runs = session.exec(
        select(SyncRun).where(SyncRun.source_name != "on_demand_sync")
    ).all()
    scorecard: dict[str, dict[str, Any]] = {}
    for sr in sync_runs:
        sc = scorecard.setdefault(sr.source_name, _new_scorecard_bucket(sr.source_name))
        sc["runs"] += 1
        sc["fetched"] += int(sr.fetched or 0)
        sc["added"] += int(sr.added or 0)
        sc["historical_added"] += int(sr.added or 0)
        sc["merged"] += int(sr.merged or 0)
        sc["filtered"] += int(sr.filtered or 0)
        if sr.status in {"error", "rate_limited"}:
            sc["errors"] += 1
    for j in all_jobs:
        src_key = _scorecard_source_key(j)
        sc = scorecard.setdefault(src_key, _new_scorecard_bucket(src_key))
        sc["historical_jobs"] += 1
        if j.status in APPLIED_OR_BEYOND:
            sc["historical_applied"] += 1
            if j.status in CALLBACK_STAGES:
                sc["historical_callbacks"] += 1
            elif j.status in REJECTED_STAGES:
                sc["historical_rejected"] += 1
        if not j.is_active:
            sc["inactive_jobs"] += 1
            continue
        sc["active_jobs"] += 1
        if j.date_posted:
            dp = _to_utc(j.date_posted)
            sc["_ages"].append(max(0, (now - dp).days))
        md = md_by_job_id.get(j.id, _safe_json_dict(j.match_details_json)) if j.id is not None else _safe_json_dict(j.match_details_json)
        av = md.get("ai_verdict")
        if isinstance(av, dict) and "is_true_match" in av:
            sc["ai_verified"] += 1
            if av.get("is_true_match") is True:
                sc["ai_match"] += 1
        if j.status in APPLIED_OR_BEYOND:
            sc["applied"] += 1
            if j.status in CALLBACK_STAGES:
                sc["responded"] += 1
            elif j.status in REJECTED_STAGES:
                sc["rejected"] += 1

    prepared_scorecard: list[tuple[str, dict[str, Any]]] = []
    for src_name, sc in scorecard.items():
        ages = sc.pop("_ages")
        fetched = sc["fetched"]
        runs_n = max(1, sc["runs"])
        sc["added_per_1k_fetched"] = round((sc["added"] * 1000.0) / fetched, 2) if fetched > 0 else 0.0
        sc["error_rate_pct"] = round((sc["errors"] * 100.0) / runs_n, 1) if sc["runs"] > 0 else 0.0
        sc["ai_true_match_rate_pct"] = round((sc["ai_match"] * 100.0) / sc["ai_verified"], 1) if sc["ai_verified"] > 0 else None
        sc["avg_freshness_days"] = round(sum(ages) / len(ages), 1) if ages else None
        sc["callback_rate_pct"] = round((sc["responded"] * 100.0) / sc["applied"], 1) if sc["applied"] > 0 else None
        sc["rejection_rate_pct"] = round((sc["rejected"] * 100.0) / sc["applied"], 1) if sc["applied"] > 0 else None
        prepared_scorecard.append((src_name, sc))

    prepared_scorecard.sort(key=_scorecard_sort_key)
    source_scorecard_out: dict[str, dict[str, Any]] = {name: sc for name, sc in prepared_scorecard}

    return {
        "total_jobs": len(jobs),
        "inactive_jobs": inactive_jobs,
        "applied_count": applied_count,
        "applied_7d": applied_7d,
        "active_interviews": active_interviews,
        "funnel": funnel,
        "referral_funnel": referral_funnel,
        "responded_count": responded_count,
        "callback_count": callback_count,
        "rejected_count": rejected_count,
        "interview_count": interview_count,
        "offer_count": offer_count,
        "response_rate": response_rate,
        "callback_rate": callback_rate,
        "rejection_rate": rejection_rate,
        "avg_match_score": avg_score,
        "avg_match_score_recommended": avg_match_score_recommended,
        "recommended_count": len(recommended_scores),
        "by_status": {s: status_counts.get(s, 0) for s in VALID_JOB_STATUSES},
        "by_ats": dict(ats_counts.most_common()),
        "by_source": dict(source_counts.most_common()),
        "by_work_mode": dict(work_mode_counts.most_common()),
        "due_follow_ups": due_follow_ups,
        "due_follow_ups_items": due_follow_ups_items,
        "due_follow_ups_total": due_follow_ups_total,
        "overdue_follow_ups_count": overdue_follow_ups_count,
        "upcoming_follow_ups_count": upcoming_follow_ups_count,
        "data_health": {
            "total": len(jobs),
            "full_jd_count": full_jd_count,
            "enriched_count": enriched_count,
            "ai_verified_count": ai_verified_count,
            "work_mode_known_count": work_mode_known_count,
            "evergreen_60d_count": evergreen_60d_count,
            "undated_count": undated_count,
        },
        "outcome_insights": {
            "by_resume_variant": by_resume,
            "unassigned_resume_applications": unassigned_resume_apps,
            "resume_ab_summary": resume_ab_summary,
            "by_apply_window": by_window,
            "by_referral": by_referral,
        },
        "source_scorecard": source_scorecard_out,
    }


@router.get("/ai/status")
def ai_status() -> dict[str, Any]:
    return get_llm_status()


@router.get("/analytics/feedback-diagnostics")
def get_feedback_diagnostics(session: Session = Depends(get_session)) -> dict[str, Any]:
    from ..services.feedback import compute_feedback_diagnostics

    return compute_feedback_diagnostics(session)


@router.get("/analytics/reranker")
def get_reranker_status_endpoint(session: Session = Depends(get_session)) -> dict[str, Any]:
    from ..services.reranker import get_reranker_status

    return get_reranker_status(session)


@router.post("/analytics/reranker/train")
def train_reranker_endpoint(
    dry_run: bool = Query(default=False),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    from ..services.reranker import train_reranker

    return train_reranker(session, force_dry_run=dry_run)


@router.get("/autofill-payload", response_model=AutofillPayload)
def get_autofill_payload(session: Session = Depends(get_session)) -> AutofillPayload:
    profile = session.get(Profile, 1) or Profile(id=1)
    default_resume = session.exec(
        select(ResumeVariant).order_by(ResumeVariant.is_default.desc(), ResumeVariant.created_at.desc())
    ).first()
    answers = session.exec(select(AnswerBankItem)).all()

    return AutofillPayload(
        profile=profile_to_read(profile),
        default_resume=resume_to_read(default_resume) if default_resume else None,
        answer_bank=[AnswerBankRead.model_validate(a, from_attributes=True) for a in answers],
        supported_platforms=list(VALID_ATS_TYPES),
        hints={
            "manual_submit_required": True,
            "note": "Autofill populates fields for review; always verify answers and upload your PDF before clicking Submit.",
        },
    )
