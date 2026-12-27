import json
from pathlib import Path
from uuid import uuid4
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlmodel import Session, select

from ..config import ALLOWED_RESUME_EXTENSIONS, MAX_RESUME_BYTES, RESUMES_DIR
from ..database import get_session
from ..models import AnswerBankItem, Job, Profile, ResumeVariant, utcnow
from ..schemas import (
    AnswerBankCreate,
    AnswerBankRead,
    AnswerBankUpdate,
    ProfilePayload,
    ProfileRead,
    ResumeVariantCreate,
    ResumeVariantRead,
    ResumeVariantUpdate,
)
from ..services.app_config import get_personal_config
from ..services.company_intel import normalize_comp_tier
from ..services.scoring import score_job

router = APIRouter(prefix="/api", tags=["vault"])


def _safe_json_list(raw: str) -> list[str]:
    try:
        data = json.loads(raw or "[]")
        return [str(x) for x in data] if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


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
        preferred_locations=_safe_json_list(profile.preferred_locations_json),
        target_roles=_safe_json_list(profile.target_roles_json),
        skills=_safe_json_list(profile.skills_json),
        blocked_companies=_safe_json_list(profile.blocked_companies_json),
        work_modes=_safe_json_list(profile.work_modes_json),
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


@router.get("/profile", response_model=ProfileRead)
def get_profile(session: Session = Depends(get_session)) -> ProfileRead:
    profile = session.get(Profile, 1)
    if not profile:
        profile = Profile(id=1)
        session.add(profile)
        session.commit()
        session.refresh(profile)
    return profile_to_read(profile)


@router.put("/profile", response_model=ProfileRead)
def update_profile(payload: ProfilePayload, session: Session = Depends(get_session)) -> ProfileRead:
    profile = session.get(Profile, 1) or Profile(id=1)
    profile.full_name = payload.full_name.strip()
    profile.email = payload.email.strip()
    profile.phone = payload.phone.strip()
    profile.location = payload.location.strip()
    profile.headline = payload.headline.strip()
    profile.summary = payload.summary.strip()
    profile.linkedin_url = payload.linkedin_url.strip()
    profile.github_url = payload.github_url.strip()
    profile.portfolio_url = payload.portfolio_url.strip()
    profile.other_url = payload.other_url.strip()
    profile.current_company = payload.current_company.strip()
    profile.current_title = payload.current_title.strip()
    profile.years_experience = payload.years_experience
    profile.work_authorization = payload.work_authorization.strip()
    profile.requires_sponsorship = payload.requires_sponsorship
    profile.notice_period = payload.notice_period.strip()
    profile.willing_to_relocate = payload.willing_to_relocate
    profile.preferred_locations_json = json.dumps([x.strip() for x in payload.preferred_locations if x.strip()])
    profile.target_roles_json = json.dumps([x.strip() for x in payload.target_roles if x.strip()])
    profile.skills_json = json.dumps([x.strip() for x in payload.skills if x.strip()])
    profile.blocked_companies_json = json.dumps([x.strip() for x in payload.blocked_companies if x.strip()])
    profile.work_modes_json = json.dumps([x.strip().lower() for x in payload.work_modes if x.strip()])
    profile.salary_min = payload.salary_min
    profile.salary_currency = payload.salary_currency.strip() or "INR"
    profile.gender = payload.gender.strip()
    profile.ethnicity = payload.ethnicity.strip()
    profile.veteran_status = payload.veteran_status.strip()
    profile.disability_status = payload.disability_status.strip()
    profile.updated_at = utcnow()
    session.add(profile)
    session.commit()
    session.refresh(profile)

    # Re-score existing jobs so match scores stay fresh without wiping Gemini verdicts or enrichment metadata
    pcfg = get_personal_config(session, use_cache=False)
    jobs = session.exec(select(Job)).all()
    for job in jobs:
        try:
            existing_meta = json.loads(job.match_details_json or "{}")
            if not isinstance(existing_meta, dict):
                existing_meta = {}
        except (json.JSONDecodeError, TypeError):
            existing_meta = {}
        existing_av = existing_meta.get("ai_verdict")
        raw_sim = existing_meta.get("embedding_sim")
        existing_sim = float(raw_sim) if isinstance(raw_sim, (int, float)) and not isinstance(raw_sim, bool) else None

        try:
            existing_enr = json.loads(job.enrichment_json or "{}")
            if not isinstance(existing_enr, dict):
                existing_enr = {}
        except (json.JSONDecodeError, TypeError):
            existing_enr = {}
        raw_tier = str(existing_enr.get("comp_tier") or "")
        norm_tier, _norm_band, norm_est_25 = normalize_comp_tier(
            raw_tier, str(existing_enr.get("comp_band_lpa") or "")
        )
        comp_tier = norm_tier if raw_tier else ""
        est_25l_plus = (
            bool(existing_enr.get("est_25l_plus"))
            if "est_25l_plus" in existing_enr
            else norm_est_25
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
            existing_ai_verdict=existing_av if isinstance(existing_av, dict) else None,
            comp_tier=comp_tier,
            est_25l_plus=est_25l_plus,
            embedding_sim=existing_sim,
            cfg=pcfg,
        )
        job.match_score = score
        job.match_details_json = json.dumps(details)
        session.add(job)
    session.commit()

    return profile_to_read(profile)


# --- Resume Variants ---
@router.get("/resumes", response_model=list[ResumeVariantRead])
def list_resumes(session: Session = Depends(get_session)) -> list[ResumeVariantRead]:
    rows = session.exec(select(ResumeVariant).order_by(ResumeVariant.is_default.desc(), ResumeVariant.created_at.desc())).all()
    return [resume_to_read(r) for r in rows]


@router.post("/resumes", response_model=ResumeVariantRead, status_code=201)
def create_resume(payload: ResumeVariantCreate, session: Session = Depends(get_session)) -> ResumeVariantRead:
    if payload.is_default:
        for existing in session.exec(select(ResumeVariant).where(ResumeVariant.is_default == True)).all():  # noqa: E712
            existing.is_default = False
            session.add(existing)
    rv = ResumeVariant(
        name=payload.name.strip(),
        role_focus=payload.role_focus.strip(),
        notes=payload.notes.strip(),
        is_default=payload.is_default,
    )
    session.add(rv)
    session.commit()
    session.refresh(rv)
    return resume_to_read(rv)


@router.patch("/resumes/{resume_id}", response_model=ResumeVariantRead)
def update_resume(
    resume_id: int, payload: ResumeVariantUpdate, session: Session = Depends(get_session)
) -> ResumeVariantRead:
    rv = session.get(ResumeVariant, resume_id)
    if not rv:
        raise HTTPException(status_code=404, detail="Resume variant not found")
    if payload.is_default is True:
        for existing in session.exec(select(ResumeVariant).where(ResumeVariant.id != resume_id)).all():
            if existing.is_default:
                existing.is_default = False
                session.add(existing)
    if payload.name is not None:
        rv.name = payload.name.strip()
    if payload.role_focus is not None:
        rv.role_focus = payload.role_focus.strip()
    if payload.notes is not None:
        rv.notes = payload.notes.strip()
    if payload.is_default is not None:
        rv.is_default = payload.is_default
    session.add(rv)
    session.commit()
    session.refresh(rv)
    return resume_to_read(rv)


@router.post("/resumes/{resume_id}/upload", response_model=ResumeVariantRead)
async def upload_resume_file(
    resume_id: int, file: UploadFile = File(...), session: Session = Depends(get_session)
) -> ResumeVariantRead:
    rv = session.get(ResumeVariant, resume_id)
    if not rv:
        raise HTTPException(status_code=404, detail="Resume variant not found")
    orig_name = Path(file.filename or "resume.pdf").name
    ext = Path(orig_name).suffix.lower()
    if ext not in ALLOWED_RESUME_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_RESUME_EXTENSIONS))}",
        )
    content = await file.read()
    if len(content) > MAX_RESUME_BYTES:
        raise HTTPException(status_code=400, detail="File exceeds 10 MB limit.")
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid4().hex}{ext}"
    dest = (RESUMES_DIR / stored_name).resolve()
    if RESUMES_DIR.resolve() not in dest.parents:
        raise HTTPException(status_code=400, detail="Invalid destination path.")

    # Remove previous file if present
    if rv.stored_name:
        old_path = (RESUMES_DIR / rv.stored_name).resolve()
        if RESUMES_DIR.resolve() in old_path.parents and old_path.exists():
            old_path.unlink()

    dest.write_bytes(content)
    rv.file_name = orig_name
    rv.stored_name = stored_name
    rv.file_size = len(content)
    session.add(rv)
    session.commit()
    session.refresh(rv)
    return resume_to_read(rv)


@router.get("/resumes/{resume_id}/download")
def download_resume_file(resume_id: int, session: Session = Depends(get_session)) -> FileResponse:
    rv = session.get(ResumeVariant, resume_id)
    if not rv or not rv.stored_name:
        raise HTTPException(status_code=404, detail="Resume file not found")
    target = (RESUMES_DIR / rv.stored_name).resolve()
    if RESUMES_DIR.resolve() not in target.parents or not target.exists():
        raise HTTPException(status_code=404, detail="Stored resume file missing on disk")
    return FileResponse(path=str(target), filename=rv.file_name or target.name)


@router.delete("/resumes/{resume_id}", status_code=204)
def delete_resume(resume_id: int, session: Session = Depends(get_session)) -> None:
    rv = session.get(ResumeVariant, resume_id)
    if not rv:
        raise HTTPException(status_code=404, detail="Resume variant not found")
    if rv.stored_name:
        old_path = (RESUMES_DIR / rv.stored_name).resolve()
        if RESUMES_DIR.resolve() in old_path.parents and old_path.exists():
            old_path.unlink()
    session.delete(rv)
    session.commit()


# --- Answer Bank ---
@router.get("/answers", response_model=list[AnswerBankRead])
def list_answers(session: Session = Depends(get_session)) -> list[AnswerBankRead]:
    rows = session.exec(select(AnswerBankItem).order_by(AnswerBankItem.category, AnswerBankItem.id)).all()
    return [AnswerBankRead.model_validate(r, from_attributes=True) for r in rows]


@router.post("/answers", response_model=AnswerBankRead, status_code=201)
def create_answer(payload: AnswerBankCreate, session: Session = Depends(get_session)) -> AnswerBankRead:
    item = AnswerBankItem(
        question=payload.question.strip(),
        keywords_csv=payload.keywords_csv.strip(),
        answer=payload.answer.strip(),
        category=payload.category.strip() or "general",
        updated_at=utcnow(),
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return AnswerBankRead.model_validate(item, from_attributes=True)


@router.patch("/answers/{answer_id}", response_model=AnswerBankRead)
def update_answer(
    answer_id: int, payload: AnswerBankUpdate, session: Session = Depends(get_session)
) -> AnswerBankRead:
    item = session.get(AnswerBankItem, answer_id)
    if not item:
        raise HTTPException(status_code=404, detail="Answer item not found")
    if payload.question is not None:
        item.question = payload.question.strip()
    if payload.keywords_csv is not None:
        item.keywords_csv = payload.keywords_csv.strip()
    if payload.answer is not None:
        item.answer = payload.answer.strip()
    if payload.category is not None:
        item.category = payload.category.strip() or "general"
    item.updated_at = utcnow()
    session.add(item)
    session.commit()
    session.refresh(item)
    return AnswerBankRead.model_validate(item, from_attributes=True)


@router.delete("/answers/{answer_id}", status_code=204)
def delete_answer(answer_id: int, session: Session = Depends(get_session)) -> None:
    item = session.get(AnswerBankItem, answer_id)
    if not item:
        raise HTTPException(status_code=404, detail="Answer item not found")
    session.delete(item)
    session.commit()
