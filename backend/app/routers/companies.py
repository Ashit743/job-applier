import json
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlmodel import Session, select

from ..database import get_session
from ..models import Company, Job, Profile
from ..schemas import CompanyCreate, CompanyRead, CompanyUpdate, SyncResult
from ..services.ats import detect_ats_type
from ..services.company_catalog import record_detected_company, remove_user_watchlist_entry_if_unused
from ..services.ats_sync import PUBLIC_SYNC_ATS, sync_company_jobs, validate_board_slug
from ..services.on_demand_sync import DEFAULT_ENG_TITLE_KEYWORDS

router = APIRouter(prefix="/api/companies", tags=["companies"])


def _resolve_sync_filters(
    profile: Profile | None,
    filter_by_profile: bool,
    location_filter: str,
    title_filter: str,
) -> tuple[list[str], list[str]]:
    if location_filter.strip():
        loc_kws = [x.strip() for x in location_filter.split(",") if x.strip()]
    elif filter_by_profile and profile:
        try:
            loc_kws = json.loads(profile.preferred_locations_json or "[]")
        except json.JSONDecodeError:
            loc_kws = []
    else:
        loc_kws = []

    if title_filter.strip():
        title_kws = [x.strip() for x in title_filter.split(",") if x.strip()]
    elif filter_by_profile:
        title_kws = DEFAULT_ENG_TITLE_KEYWORDS
    else:
        title_kws = []
    return loc_kws, title_kws


def _validated_board_slug(ats_type: str, slug: str | None) -> str:
    cleaned = (slug or "").strip()
    if ats_type in PUBLIC_SYNC_ATS and cleaned:
        try:
            return validate_board_slug(cleaned)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return cleaned


def _company_to_read(session: Session, company: Company) -> CompanyRead:
    count = session.exec(select(func.count(Job.id)).where(Job.company_id == company.id)).one()
    return CompanyRead(
        id=company.id,  # type: ignore[arg-type]
        name=company.name,
        website=company.website,
        ats_type=company.ats_type,
        board_slug=company.board_slug,
        careers_url=company.careers_url,
        is_watchlisted=company.is_watchlisted,
        notes=company.notes,
        last_synced_at=company.last_synced_at,
        last_sync_at=company.last_sync_at or company.last_synced_at,
        last_http_status=company.last_http_status,
        last_sync_error=company.last_sync_error or "",
        last_job_seen_at=company.last_job_seen_at,
        roles_matched_ever=int(company.roles_matched_ever or 0),
        board_health=company.board_health or "new",
        avg_response_days=company.avg_response_days,
        funding_stage=company.funding_stage or "",
        consecutive_empty_syncs=int(company.consecutive_empty_syncs or 0),
        domain_tag=company.domain_tag or "",
        sync_cadence=(company.sync_cadence or "daily"),
        created_at=company.created_at,
        job_count=int(count or 0),
        supports_public_sync=company.ats_type in PUBLIC_SYNC_ATS,
    )


@router.get("", response_model=list[CompanyRead])
def list_companies(session: Session = Depends(get_session)) -> list[CompanyRead]:
    rows = session.exec(select(Company).order_by(Company.is_watchlisted.desc(), Company.name)).all()
    return [_company_to_read(session, c) for c in rows]


@router.post("", response_model=CompanyRead, status_code=201)
def create_company(payload: CompanyCreate, session: Session = Depends(get_session)) -> CompanyRead:
    ats_type = payload.ats_type
    if ats_type == "custom" and payload.careers_url:
        detected = detect_ats_type(payload.careers_url)
        if detected != "custom":
            ats_type = detected  # type: ignore[assignment]
    company = Company(
        name=payload.name.strip(),
        website=payload.website.strip(),
        ats_type=ats_type,
        board_slug=_validated_board_slug(ats_type, payload.board_slug),
        careers_url=payload.careers_url.strip(),
        is_watchlisted=payload.is_watchlisted,
        notes=payload.notes.strip(),
        sync_cadence=payload.sync_cadence or "daily",
    )
    session.add(company)
    session.commit()
    session.refresh(company)
    if company.is_watchlisted:
        record_detected_company(session, company.name, "established_product", origin="user_watchlist", reason="Added to watchlist via UI", commit=True)
    return _company_to_read(session, company)


@router.patch("/{company_id}", response_model=CompanyRead)
def update_company(
    company_id: int, payload: CompanyUpdate, session: Session = Depends(get_session)
) -> CompanyRead:
    company = session.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    old_name = company.name
    was_watchlisted = bool(company.is_watchlisted)
    for field in ("name", "website", "ats_type", "board_slug", "careers_url", "is_watchlisted", "notes", "sync_cadence"):
        val = getattr(payload, field)
        if val is not None:
            setattr(company, field, val.strip() if isinstance(val, str) else val)
    company.board_slug = _validated_board_slug(company.ats_type, company.board_slug)
    session.add(company)
    session.commit()
    session.refresh(company)
    if was_watchlisted and (not company.is_watchlisted or company.name != old_name):
        remove_user_watchlist_entry_if_unused(session, old_name)
    if company.is_watchlisted and (not was_watchlisted or company.name != old_name):
        record_detected_company(session, company.name, "established_product", origin="user_watchlist", reason="Added to watchlist via UI", commit=True)
    return _company_to_read(session, company)


@router.delete("/{company_id}", status_code=204)
def delete_company(company_id: int, session: Session = Depends(get_session)) -> None:
    company = session.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    old_name = company.name
    session.delete(company)
    session.commit()
    remove_user_watchlist_entry_if_unused(session, old_name)


@router.post("/{company_id}/sync", response_model=SyncResult)
def sync_single_company(
    company_id: int,
    filter_by_profile: bool = Query(default=True),
    location_filter: str = Query(default=""),
    title_filter: str = Query(default=""),
    session: Session = Depends(get_session),
) -> SyncResult:
    company = session.get(Company, company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    profile = session.get(Profile, 1)
    loc_kws, title_kws = _resolve_sync_filters(profile, filter_by_profile, location_filter, title_filter)
    result = sync_company_jobs(
        session,
        company,
        profile,
        location_keywords=loc_kws,
        title_keywords=title_kws,
    )
    return SyncResult(**result)


@router.post("/sync-all", response_model=list[SyncResult])
def sync_all_watchlisted(
    filter_by_profile: bool = Query(default=True),
    location_filter: str = Query(default=""),
    title_filter: str = Query(default=""),
    session: Session = Depends(get_session),
) -> list[SyncResult]:
    profile = session.get(Profile, 1)
    loc_kws, title_kws = _resolve_sync_filters(profile, filter_by_profile, location_filter, title_filter)
    companies = session.exec(select(Company).where(Company.is_watchlisted == True)).all()  # noqa: E712
    results: list[SyncResult] = []
    for company in companies:
        if company.ats_type in PUBLIC_SYNC_ATS and company.board_slug:
            results.append(
                SyncResult(
                    **sync_company_jobs(
                        session,
                        company,
                        profile,
                        location_keywords=loc_kws,
                        title_keywords=title_kws,
                    )
                )
            )
    return results
