"""Shared AI JD verification queue, verdict application, and Gemini cooldown policy."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from sqlmodel import Session, select

from ..models import Job, Profile
from .company_intel import build_job_enrichment
from .gemini_sourcing import apply_gemini_company_category
from .ingestion import is_domain_in_cooldown, trip_domain_cooldown
from .scoring import is_go_role, is_hard_mismatch_jd, score_job_record

if TYPE_CHECKING:
    from .app_config import PersonalConfig

GEMINI_HOST = "generativelanguage.googleapis.com"
MIN_JD_CHARS_FOR_AI = 300


def ai_priority_key(job: Job) -> tuple[int, int, int]:
    tier_rank = {"gcc": 2, "established_product": 2}.get((job.company_type or "").lower(), 0)
    try:
        acc = int(json.loads(job.match_details_json or "{}").get("acceptance_score") or 0)
    except (json.JSONDecodeError, TypeError, ValueError):
        acc = 0
    return (tier_rank, acc, int(job.match_score or 0))


def is_gemini_in_cooldown(session: Session):
    return is_domain_in_cooldown(session, GEMINI_HOST)


def trip_gemini_cooldown(
    session: Session,
    *,
    status_code: int = 429,
    hours: int = 1,
    reason: str = "Gemini 429 rate limit",
) -> None:
    trip_domain_cooldown(session, GEMINI_HOST, status_code=status_code, hours=hours, reason=reason)


def eligible_ai_queue(
    session: Session,
    *,
    exclude_hard_mismatches: bool = False,
) -> tuple[list[Job], int, int]:
    """Return (eligible_sorted, already_verified_count, skipped_count).

    Strictly skips blocked 'service' companies AND thin/stub rows without a real JD (<300 chars).
    Jobs previously verified from 'stub_metadata' automatically re-enter the queue if upgraded to >=300c.
    When exclude_hard_mismatches=True, obvious hard-mismatch JDs are skipped while preserving Go Track roles.
    """
    rows = session.exec(select(Job).where(Job.status == "discovered", Job.is_active == True)).all()  # noqa: E712
    candidates: list[Job] = []
    verified = 0
    skipped = 0
    for j in rows:
        if (j.company_type or "").lower() == "service":
            skipped += 1
            continue
        jd_len = len((j.jd_raw or "").strip())
        try:
            av = json.loads(j.match_details_json or "{}").get("ai_verdict")
        except json.JSONDecodeError:
            av = None
        if isinstance(av, dict) and "is_true_match" in av:
            if av.get("verification_basis") == "stub_metadata":
                if jd_len >= MIN_JD_CHARS_FOR_AI and (
                    not exclude_hard_mismatches
                    or is_go_role(j.title, j.jd_raw)
                    or not is_hard_mismatch_jd(j.title, j.jd_raw)[0]
                ):
                    candidates.append(j)
                else:
                    skipped += 1
                continue
            verified += 1
            continue
        if jd_len < MIN_JD_CHARS_FOR_AI:
            skipped += 1
            continue
        if exclude_hard_mismatches and not is_go_role(j.title, j.jd_raw) and is_hard_mismatch_jd(j.title, j.jd_raw)[0]:
            skipped += 1
            continue
        candidates.append(j)
    candidates.sort(key=ai_priority_key, reverse=True)
    return candidates, verified, skipped


def apply_ai_verdict(
    session: Session,
    job: Job,
    verdict: dict[str, Any],
    profile: Profile,
    *,
    commit: bool = True,
    cfg: "PersonalConfig | None" = None,
) -> int:
    """Persist a Gemini verdict consistently: work_mode, company_category, re-score, and enrichment."""
    from .app_config import get_personal_config

    eff_cfg = cfg
    if eff_cfg is None:
        try:
            eff_cfg = get_personal_config(session)
        except Exception:
            eff_cfg = None
    if (job.work_mode or "unknown") == "unknown" and verdict.get("work_mode") in {"remote", "hybrid", "onsite"}:
        job.work_mode = str(verdict["work_mode"])
    apply_gemini_company_category(session, job, verdict, profile)
    try:
        prev_enr = json.loads(job.enrichment_json or "{}")
    except json.JSONDecodeError:
        prev_enr = {}
    new_enr = build_job_enrichment(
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
    )
    score, details = score_job_record(
        job,
        profile,
        cfg=eff_cfg,
        existing_ai_verdict=verdict,
        comp_tier=str(new_enr.get("comp_tier") or ""),
        est_25l_plus=bool(new_enr.get("est_25l_plus", False)),
    )
    job.match_score = score
    job.match_details_json = json.dumps(details)
    job.enrichment_json = json.dumps(new_enr)
    session.add(job)
    if commit:
        session.commit()
    return score
