from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from typing import Any
from fastapi import APIRouter, Depends
from sqlmodel import Session, select

from ..database import get_session
from ..models import AnswerBankItem, Application, Job, Profile, ResumeVariant, SyncRun, VALID_ATS_TYPES, VALID_JOB_STATUSES
from ..schemas import AnswerBankRead, AutofillPayload
from ..services.tailoring import get_llm_status
from .jobs import job_to_read
from .profile import profile_to_read, resume_to_read

router = APIRouter(prefix="/api", tags=["analytics"])

APPLIED_OR_BEYOND = {"applied", "assessment", "screening", "interview", "offer", "rejected", "ghosted", "withdrawn"}
RESPONDED_STAGES = {"assessment", "screening", "interview", "offer", "rejected"}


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
    responded_count = sum(1 for j in jobs if j.status in RESPONDED_STAGES)
    interview_count = sum(1 for j in jobs if j.status in {"interview", "offer"})
    offer_count = status_counts.get("offer", 0)

    avg_score = round(sum(j.match_score for j in jobs) / len(jobs), 1) if jobs else 0.0
    response_rate = round((responded_count / applied_count) * 100, 1) if applied_count else 0.0

    due_follow_ups = []
    stale_cutoff = now - timedelta(days=7)
    for j in jobs:
        if j.status in {"rejected", "withdrawn", "skipped", "offer"}:
            continue
        follow_up = j.follow_up_at
        if follow_up and follow_up.tzinfo is None:
            follow_up = follow_up.replace(tzinfo=timezone.utc)
        applied_at = j.applied_at
        if applied_at and applied_at.tzinfo is None:
            applied_at = applied_at.replace(tzinfo=timezone.utc)
        if follow_up and follow_up <= now + timedelta(days=3):
            due_follow_ups.append(job_to_read(j))
        elif j.status == "applied" and applied_at and applied_at <= stale_cutoff:
            due_follow_ups.append(job_to_read(j))

    due_follow_ups.sort(key=lambda item: item.follow_up_at or item.applied_at or item.updated_at)

    # Data health telemetry (honest completeness snapshot)
    full_jd_count = sum(1 for j in jobs if len((j.jd_raw or "").strip()) >= 1000)
    enriched_count = sum(1 for j in jobs if len((j.enrichment_json or "").strip()) > 2)
    work_mode_known_count = sum(1 for j in jobs if (j.work_mode or "unknown") != "unknown")
    evergreen_60d_count = 0
    undated_count = 0
    for j in jobs:
        if not j.date_posted:
            undated_count += 1
        else:
            dp = j.date_posted if j.date_posted.tzinfo else j.date_posted.replace(tzinfo=timezone.utc)
            if (now - dp).days > 60:
                evergreen_60d_count += 1

    # Empirical outcome telemetry (compounding callback analytics once applications are logged)
    jobs_by_id = {j.id: j for j in jobs if j.id is not None}
    apps = session.exec(select(Application)).all()
    by_resume: dict[str, dict[str, int]] = {}
    by_window: dict[str, dict[str, int]] = {
        "morning_9_11_ist": {"applied": 0, "responded": 0},
        "other_hours": {"applied": 0, "responded": 0},
    }
    by_referral: dict[str, dict[str, int]] = {
        "with_referral": {"applied": 0, "responded": 0},
        "direct_no_ref": {"applied": 0, "responded": 0},
    }
    for a in apps:
        j = jobs_by_id.get(a.job_id)
        if not j or j.status not in APPLIED_OR_BEYOND:
            continue
        is_resp = j.status in RESPONDED_STAGES
        rname = a.resume_snapshot_name or "Unassigned"
        bucket = by_resume.setdefault(rname, {"applied": 0, "responded": 0})
        bucket["applied"] += 1
        if is_resp:
            bucket["responded"] += 1
        win_key = "morning_9_11_ist" if (a.applied_hour_ist is not None and 9 <= a.applied_hour_ist <= 11) else "other_hours"
        by_window[win_key]["applied"] += 1
        if is_resp:
            by_window[win_key]["responded"] += 1
        ref_key = "with_referral" if a.had_referral else "direct_no_ref"
        by_referral[ref_key]["applied"] += 1
        if is_resp:
            by_referral[ref_key]["responded"] += 1

    # Gold Layer: Per-Source Quality Scorecard (yield, errors, AI precision, freshness, callbacks)
    sync_runs = session.exec(
        select(SyncRun).where(SyncRun.source_name != "on_demand_sync")
    ).all()
    scorecard: dict[str, dict[str, Any]] = {}
    for sr in sync_runs:
        sc = scorecard.setdefault(
            sr.source_name,
            {
                "runs": 0, "fetched": 0, "added": 0, "merged": 0, "filtered": 0, "errors": 0,
                "ai_verified": 0, "ai_match": 0, "applied": 0, "responded": 0, "_ages": [],
            },
        )
        sc["runs"] += 1
        sc["fetched"] += int(sr.fetched or 0)
        sc["added"] += int(sr.added or 0)
        sc["merged"] += int(sr.merged or 0)
        sc["filtered"] += int(sr.filtered or 0)
        if sr.status in {"error", "rate_limited"}:
            sc["errors"] += 1
    for j in jobs:
        src_key = j.ats_type if j.source == "ats_sync" else (j.source or "manual")
        sc = scorecard.setdefault(
            src_key,
            {
                "runs": 0, "fetched": 0, "added": 0, "merged": 0, "filtered": 0, "errors": 0,
                "ai_verified": 0, "ai_match": 0, "applied": 0, "responded": 0, "_ages": [],
            },
        )
        if j.date_posted:
            dp = j.date_posted if j.date_posted.tzinfo else j.date_posted.replace(tzinfo=timezone.utc)
            sc["_ages"].append(max(0, (now - dp).days))
        try:
            av = json.loads(j.match_details_json or "{}").get("ai_verdict")
            if isinstance(av, dict) and "is_true_match" in av:
                sc["ai_verified"] += 1
                if av.get("is_true_match") is True:
                    sc["ai_match"] += 1
        except (json.JSONDecodeError, TypeError):
            pass
        if j.status in APPLIED_OR_BEYOND:
            sc["applied"] += 1
            if j.status in RESPONDED_STAGES:
                sc["responded"] += 1

    source_scorecard_out: dict[str, dict[str, Any]] = {}
    for src_name, sc in sorted(scorecard.items(), key=lambda kv: -kv[1]["added"]):
        ages = sc.pop("_ages")
        fetched = sc["fetched"]
        runs_n = max(1, sc["runs"])
        sc["added_per_1k_fetched"] = round((sc["added"] * 1000.0) / fetched, 2) if fetched > 0 else 0.0
        sc["error_rate_pct"] = round((sc["errors"] * 100.0) / runs_n, 1) if sc["runs"] > 0 else 0.0
        sc["ai_true_match_rate_pct"] = round((sc["ai_match"] * 100.0) / sc["ai_verified"], 1) if sc["ai_verified"] > 0 else None
        sc["avg_freshness_days"] = round(sum(ages) / len(ages), 1) if ages else None
        sc["callback_rate_pct"] = round((sc["responded"] * 100.0) / sc["applied"], 1) if sc["applied"] > 0 else None
        source_scorecard_out[src_name] = sc

    return {
        "total_jobs": len(jobs),
        "inactive_jobs": inactive_jobs,
        "applied_count": applied_count,
        "responded_count": responded_count,
        "interview_count": interview_count,
        "offer_count": offer_count,
        "response_rate": response_rate,
        "avg_match_score": avg_score,
        "by_status": {s: status_counts.get(s, 0) for s in VALID_JOB_STATUSES},
        "by_ats": dict(ats_counts.most_common()),
        "by_source": dict(source_counts.most_common()),
        "by_work_mode": dict(work_mode_counts.most_common()),
        "due_follow_ups": due_follow_ups[:10],
        "data_health": {
            "total": len(jobs),
            "full_jd_count": full_jd_count,
            "enriched_count": enriched_count,
            "work_mode_known_count": work_mode_known_count,
            "evergreen_60d_count": evergreen_60d_count,
            "undated_count": undated_count,
        },
        "outcome_insights": {
            "by_resume_variant": by_resume,
            "by_apply_window": by_window,
            "by_referral": by_referral,
        },
        "source_scorecard": source_scorecard_out,
    }


@router.get("/ai/status")
def ai_status() -> dict[str, Any]:
    return get_llm_status()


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
