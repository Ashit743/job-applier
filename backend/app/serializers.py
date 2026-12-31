"""Shared ORM-to-Pydantic DTO mappers (leaf module — never imports routers)."""
from __future__ import annotations

import json
from typing import Optional

from .config import RESUMES_DIR
from .models import Application, Job, Profile, ResumeVariant
from .schemas import ApplicationRead, JobRead, MatchDetails, ProfileRead, QAPair, ResumeVariantRead
from .services.company_intel import (
    build_job_enrichment,
    canonicalize_company_name,
    compute_freshness_flag,
    normalize_comp_tier,
)


def parse_json_dict(raw: Optional[str]) -> dict[str, object]:
    try:
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def parse_match_details(raw: str) -> MatchDetails:
    try:
        data = json.loads(raw or "{}")
        return MatchDetails(**data) if isinstance(data, dict) else MatchDetails()
    except (json.JSONDecodeError, TypeError, ValueError):
        return MatchDetails()


def safe_json_list(raw: str) -> list[str]:
    try:
        data = json.loads(raw or "[]")
        return [str(x) for x in data] if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def job_to_read(job: Job, *, include_jd: bool = True, cfg=None, recompute_enrichment: bool = True) -> JobRead:
    md = parse_match_details(job.match_details_json)
    stored_enr = parse_json_dict(job.enrichment_json)
    if (
        not recompute_enrichment
        and stored_enr
        and "jd_completeness" in stored_enr
        and "freshness_flag" in stored_enr
        and "comp_tier" in stored_enr
    ):
        enrichment = dict(stored_enr)
        if job.date_posted is not None:
            fresh_days = int(cfg.fresh_days) if cfg is not None else 3
            evergreen_days = int(cfg.direct_ats_ttl_days) if cfg is not None else 60
            enrichment["freshness_flag"] = compute_freshness_flag(
                job.date_posted, job.discovered_at, fresh_days=fresh_days, evergreen_days=evergreen_days
            )
        norm_tier, norm_band, est_25 = normalize_comp_tier(
            str(enrichment.get("comp_tier") or ""),
            str(enrichment.get("comp_band_lpa") or ""),
        )
        enrichment["comp_tier"] = norm_tier
        if norm_band and not enrichment.get("comp_band_lpa"):
            enrichment["comp_band_lpa"] = norm_band
        enrichment["est_25l_plus"] = est_25
    else:
        enrichment = build_job_enrichment(
            company_name=job.company_name,
            title=job.title,
            jd_raw=job.jd_raw,
            salary_text=job.salary_text,
            date_posted=job.date_posted,
            discovered_at=job.discovered_at,
            repost_count=int(job.repost_count or 0),
            seen_count=int(job.seen_count or 1),
            existing=stored_enr,
            ai_verdict=md.ai_verdict if isinstance(md.ai_verdict, dict) else None,
            cfg=cfg,
        )
    if not isinstance(enrichment, dict):
        enrichment = {}
    return JobRead(
        id=job.id,  # type: ignore[arg-type]
        company_id=job.company_id,
        company_name=job.company_name,
        canonical_company=canonicalize_company_name(job.company_name),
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
        skip_reason=getattr(job, "skip_reason", "") or "",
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
        channel=getattr(app_row, "channel", "") or "",
        source_snapshot=app_row.source_snapshot or "",
        days_to_response=app_row.days_to_response,
        follow_up_at=app_row.follow_up_at,
        notes=app_row.notes,
        updated_at=app_row.updated_at,
    )


def profile_to_read(profile: Profile) -> ProfileRead:
    return ProfileRead(
        id=profile.id or 1,
        full_name=profile.full_name,
        email=profile.email,
        phone=profile.phone,
        location=profile.location,
        headline=profile.headline,
        summary=profile.summary,
        linkedin_url=profile.linkedin_url,
        github_url=profile.github_url,
        portfolio_url=profile.portfolio_url,
        other_url=profile.other_url,
        current_company=profile.current_company,
        current_title=profile.current_title,
        years_experience=profile.years_experience,
        work_authorization=profile.work_authorization,
        requires_sponsorship=profile.requires_sponsorship,
        notice_period=profile.notice_period,
        willing_to_relocate=profile.willing_to_relocate,
        preferred_locations=safe_json_list(profile.preferred_locations_json),
        target_roles=safe_json_list(profile.target_roles_json),
        skills=safe_json_list(profile.skills_json),
        blocked_companies=safe_json_list(profile.blocked_companies_json),
        work_modes=safe_json_list(profile.work_modes_json),
        salary_min=profile.salary_min,
        salary_currency=profile.salary_currency,
        gender=profile.gender,
        ethnicity=profile.ethnicity,
        veteran_status=profile.veteran_status,
        disability_status=profile.disability_status,
        updated_at=profile.updated_at,
    )


def resume_to_read(rv: ResumeVariant) -> ResumeVariantRead:
    has_file = bool(rv.stored_name and (RESUMES_DIR / rv.stored_name).exists())
    return ResumeVariantRead(
        id=rv.id,  # type: ignore[arg-type]
        name=rv.name,
        role_focus=rv.role_focus,
        file_name=rv.file_name,
        file_size=rv.file_size,
        has_file=has_file,
        notes=rv.notes,
        is_default=rv.is_default,
        created_at=rv.created_at,
    )
