import json
import os
import re
import threading
from typing import Any, Literal
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from ..database import get_session
from ..models import Company, Job, Profile, SavedQuery, utcnow
from ..services.aggregators import _fetch_jsearch, get_aggregator_status, load_jsearch_quota
from ..services.app_config import (
    PERSONAL_CONFIG_SECTIONS,
    PersonalConfig,
    build_profile_sources_audit,
    default_personal_config,
    get_personal_config,
    get_runtime_config,
    reset_personal_config,
    save_personal_config,
    set_setting,
    sync_runtime_overrides,
)
from ..services.classifier import (
    SERVICE_JD_SIGNALS,
    classify_company,
    get_service_company_hints,
)
from ..services.company_catalog import get_company_catalog_summary
from ..services.company_intel import normalize_comp_tier
from ..services.gemini_sourcing import gemini_status
from ..services.gmail_sync import (
    disconnect_gmail,
    get_gmail_status,
    run_gmail_oauth_flow,
    save_gmail_config,
)
from ..services.scoring import get_builtin_regex_catalog, is_hard_mismatch_jd, is_hard_mismatch_title, score_job

router = APIRouter(prefix="/api/config", tags=["config"])
_gmail_oauth_lock = threading.Lock()
_gmail_oauth_running = False


class RuntimeConfigUpdate(BaseModel):
    hard_max_min_yoe: int | None = Field(default=None, ge=2, le=20)
    default_free_mode: bool | None = None
    default_max_age_days: int | None = Field(default=None, ge=1, le=180)
    default_ai_verify_limit: int | None = Field(default=None, ge=1, le=50)
    default_hide_ai_mismatch: bool | None = None
    custom_service_signals: list[str] | None = None


class AddBlockedRequest(BaseModel):
    companies: list[str] = Field(default_factory=list)
    company: str = ""


class AllowBuiltinRequest(BaseModel):
    name: str


class RegexRuleCreate(BaseModel):
    scope: Literal["title", "jd"] = "title"
    pattern: str
    label: str = ""


class ToggleBuiltinRegexRequest(BaseModel):
    scope: Literal["title", "jd"] = "title"
    pattern: str
    enabled: bool


class RegexTestRequest(BaseModel):
    title: str = ""
    jd_raw: str = ""


class GmailSettingsRequest(BaseModel):
    label: str | None = None
    lookback_days: int | None = Field(default=None, ge=1, le=60)


def _reclassify_and_rescore(session: Session) -> dict[str, int]:
    """Re-classify & re-score all existing jobs after blocklist or YOE-ceiling changes."""
    profile = session.get(Profile, 1)
    pcfg = get_personal_config(session, use_cache=False)
    companies_by_id = {c.id: c for c in session.exec(select(Company)).all() if c.id is not None}
    jobs = session.exec(select(Job)).all()
    blocked_now = 0
    for j in jobs:
        co = companies_by_id.get(j.company_id) if j.company_id else None
        ctype, creason = classify_company(profile, company_name=j.company_name, jd_raw=j.jd_raw, watchlisted_company=co)
        j.company_type = ctype
        j.company_type_reason = creason
        if ctype == "service":
            blocked_now += 1
        try:
            prev_meta = json.loads(j.match_details_json or "{}")
            if not isinstance(prev_meta, dict):
                prev_meta = {}
        except (json.JSONDecodeError, TypeError):
            prev_meta = {}
        prev_verdict = prev_meta.get("ai_verdict")
        raw_sim = prev_meta.get("embedding_sim")
        prev_sim = float(raw_sim) if isinstance(raw_sim, (int, float)) and not isinstance(raw_sim, bool) else None

        try:
            existing_enr = json.loads(j.enrichment_json or "{}")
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
            company_name=j.company_name,
            title=j.title,
            location=j.location,
            work_mode=j.work_mode,
            jd_raw=j.jd_raw,
            salary_text=j.salary_text,
            date_posted=j.date_posted,
            primary_apply_kind=j.primary_apply_kind,
            company_type=ctype,
            existing_ai_verdict=prev_verdict if isinstance(prev_verdict, dict) else None,
            comp_tier=comp_tier,
            est_25l_plus=est_25l_plus,
            embedding_sim=prev_sim,
            cfg=pcfg,
        )
        j.match_score = score
        j.match_details_json = json.dumps(details)
        session.add(j)
    session.commit()
    return {"rescored": len(jobs), "service_or_blocked_jobs": blocked_now}


def _load_profile_blocked(profile: Profile | None) -> list[str]:
    if not profile:
        return []
    try:
        raw = json.loads(profile.blocked_companies_json or "[]")
        return [str(x).strip() for x in raw if str(x).strip()] if isinstance(raw, list) else []
    except json.JSONDecodeError:
        return []


def _config_payload(session: Session) -> dict[str, Any]:
    cfg = sync_runtime_overrides(session)
    profile = session.get(Profile, 1)
    user_blocked = _load_profile_blocked(profile)
    allowlist_low = {x.lower() for x in cfg["blocked_allowlist"]}
    builtin_hints = get_service_company_hints()
    active_builtin = [h for h in builtin_hints if h not in allowlist_low]
    return {
        "runtime": {
            "hard_max_min_yoe": cfg["hard_max_min_yoe"],
            "default_free_mode": cfg["default_free_mode"],
            "default_max_age_days": cfg["default_max_age_days"],
            "default_ai_verify_limit": cfg["default_ai_verify_limit"],
            "default_hide_ai_mismatch": cfg["default_hide_ai_mismatch"],
        },
        "blocklist": {
            "user_blocked": user_blocked,
            "builtin_blocked": active_builtin,
            "builtin_total": len(builtin_hints),
            "unblocked_overrides": sorted(allowlist_low),
            "builtin_jd_signals": list(SERVICE_JD_SIGNALS),
            "custom_service_signals": cfg["custom_service_signals"],
        },
        "catalog_summary": get_company_catalog_summary(session),
        "profile_sources": build_profile_sources_audit(profile, cfg),
        "regex_rules": {
            "builtin_title_rules": get_builtin_regex_catalog()["title"],
            "builtin_jd_rules": get_builtin_regex_catalog()["jd"],
            "custom_title_rules": cfg["custom_title_regexes"],
            "custom_jd_rules": cfg["custom_jd_regexes"],
            "disabled_builtin_title_regexes": cfg["disabled_builtin_title_regexes"],
            "disabled_builtin_jd_regexes": cfg["disabled_builtin_jd_regexes"],
        },
        "quotas": {
            "aggregators": get_aggregator_status(session),
            "gemini": gemini_status(),
        },
    }


@router.get("")
def get_config(session: Session = Depends(get_session)) -> dict[str, Any]:
    return _config_payload(session)


@router.put("")
def update_config(payload: RuntimeConfigUpdate, session: Session = Depends(get_session)) -> dict[str, Any]:
    rescore_needed = False
    for key in (
        "hard_max_min_yoe",
        "default_free_mode",
        "default_max_age_days",
        "default_ai_verify_limit",
        "default_hide_ai_mismatch",
        "custom_service_signals",
    ):
        val = getattr(payload, key)
        if val is not None:
            if key == "custom_service_signals":
                cleaned = sorted({x.strip().lower() for x in val if x.strip()})
                set_setting(session, key, cleaned)
                rescore_needed = True
            else:
                set_setting(session, key, val)
                if key == "hard_max_min_yoe":
                    rescore_needed = True

    sync_runtime_overrides(session)
    if rescore_needed:
        cur_p = get_personal_config(session, use_cache=False)
        if payload.hard_max_min_yoe is not None:
            cur_p.hard_max_min_yoe = payload.hard_max_min_yoe
            save_personal_config(session, cur_p)
    stats = _reclassify_and_rescore(session) if rescore_needed else {"rescored": 0, "service_or_blocked_jobs": 0}
    out = _config_payload(session)
    out["reclassification"] = stats
    return out


# --- Versioned PersonalConfig endpoints ---

@router.get("/personal")
def get_personal_config_endpoint(session: Session = Depends(get_session)) -> dict[str, Any]:
    cfg = get_personal_config(session)
    return {
        "config": cfg.model_dump(),
        "defaults": default_personal_config().model_dump(),
        "sections": {k: list(v) for k, v in PERSONAL_CONFIG_SECTIONS.items()},
    }


@router.put("/personal")
def update_personal_config_endpoint(
    payload: PersonalConfig,
    rescore: bool = Query(default=False),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    saved = save_personal_config(session, payload)
    sync_runtime_overrides(session)
    stats = _reclassify_and_rescore(session) if rescore else {"rescored": 0, "service_or_blocked_jobs": 0}
    return {
        "config": saved.model_dump(),
        "reclassification": stats,
    }


@router.post("/personal/reset")
def reset_personal_config_endpoint(
    section: str | None = Query(default=None),
    rescore: bool = Query(default=False),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    try:
        saved = reset_personal_config(session, section=section)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    sync_runtime_overrides(session)
    stats = _reclassify_and_rescore(session) if rescore else {"rescored": 0, "service_or_blocked_jobs": 0}
    return {
        "config": saved.model_dump(),
        "section": section or "all",
        "reclassification": stats,
    }


@router.post("/blocked-companies")
def add_blocked_companies(payload: AddBlockedRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    profile = session.get(Profile, 1)
    if not profile:
        profile = Profile(id=1)
        session.add(profile)
        session.commit()
        session.refresh(profile)

    names = list(payload.companies)
    if payload.company.strip():
        names.append(payload.company.strip())
    names = [x.strip() for x in names if x.strip()]
    if not names:
        raise HTTPException(status_code=400, detail="Provide at least one company name.")

    existing = _load_profile_blocked(profile)
    seen_low = {x.lower() for x in existing}
    added: list[str] = []
    for n in names:
        if n.lower() not in seen_low:
            existing.append(n)
            seen_low.add(n.lower())
            added.append(n)

    profile.blocked_companies_json = json.dumps(existing)
    profile.updated_at = utcnow()
    session.add(profile)
    session.commit()

    # If user explicitly re-blocks a name they previously allowlisted, remove the override
    cfg = get_runtime_config(session)
    added_low = {n.lower() for n in names}
    new_allow = [a for a in cfg["blocked_allowlist"] if a.lower() not in added_low]
    if len(new_allow) != len(cfg["blocked_allowlist"]):
        set_setting(session, "blocked_allowlist", new_allow)

    sync_runtime_overrides(session)
    stats = _reclassify_and_rescore(session)
    out = _config_payload(session)
    out["added"] = added
    out["reclassification"] = stats
    return out


@router.delete("/blocked-companies/{name}")
def remove_blocked_company(
    name: str,
    allow_builtin: bool = Query(default=False),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    target = name.strip()
    target_low = target.lower()
    profile = session.get(Profile, 1)
    if profile:
        existing = _load_profile_blocked(profile)
        filtered = [x for x in existing if x.lower() != target_low]
        if len(filtered) != len(existing):
            profile.blocked_companies_json = json.dumps(filtered)
            profile.updated_at = utcnow()
            session.add(profile)
            session.commit()

    if allow_builtin:
        cfg = get_runtime_config(session)
        allow = {x.lower() for x in cfg["blocked_allowlist"]}
        allow.add(target_low)
        set_setting(session, "blocked_allowlist", sorted(allow))

    sync_runtime_overrides(session)
    stats = _reclassify_and_rescore(session)
    out = _config_payload(session)
    out["reclassification"] = stats
    return out


@router.post("/unblock-builtin")
def unblock_builtin_company(payload: AllowBuiltinRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    name_low = payload.name.strip().lower()
    if not name_low:
        raise HTTPException(status_code=400, detail="Company name is required.")
    cfg = get_runtime_config(session)
    allow = {x.lower() for x in cfg["blocked_allowlist"]}
    allow.add(name_low)
    set_setting(session, "blocked_allowlist", sorted(allow))
    sync_runtime_overrides(session)
    stats = _reclassify_and_rescore(session)
    out = _config_payload(session)
    out["reclassification"] = stats
    return out


@router.delete("/unblock-builtin/{name}")
def restore_builtin_company(name: str, session: Session = Depends(get_session)) -> dict[str, Any]:
    name_low = name.strip().lower()
    cfg = get_runtime_config(session)
    allow = sorted({x.lower() for x in cfg["blocked_allowlist"] if x.lower() != name_low})
    set_setting(session, "blocked_allowlist", allow)
    sync_runtime_overrides(session)
    stats = _reclassify_and_rescore(session)
    out = _config_payload(session)
    out["reclassification"] = stats
    return out


@router.post("/regex-rules")
def add_regex_rule(payload: RegexRuleCreate, session: Session = Depends(get_session)) -> dict[str, Any]:
    pat = payload.pattern.strip()
    if not pat:
        raise HTTPException(status_code=400, detail="Regex pattern cannot be empty.")
    try:
        re.compile(pat, re.I)
    except re.error as exc:
        raise HTTPException(status_code=400, detail=f"Invalid regex syntax: {exc}") from exc

    key = "custom_title_regexes" if payload.scope == "title" else "custom_jd_regexes"
    cfg = get_runtime_config(session)
    items = list(cfg[key])
    items = [x for x in items if x["pattern"] != pat]
    items.append({"pattern": pat, "label": (payload.label.strip() or pat)[:120]})
    set_setting(session, key, items)
    cur_p = get_personal_config(session, use_cache=False)
    setattr(cur_p, key, items)
    save_personal_config(session, cur_p)
    sync_runtime_overrides(session)
    stats = _reclassify_and_rescore(session)
    out = _config_payload(session)
    out["reclassification"] = stats
    return out


@router.delete("/regex-rules")
def delete_regex_rule(
    scope: Literal["title", "jd"] = Query(...),
    pattern: str = Query(...),
    session: Session = Depends(get_session),
) -> dict[str, Any]:
    key = "custom_title_regexes" if scope == "title" else "custom_jd_regexes"
    cfg = get_runtime_config(session)
    items = [x for x in cfg[key] if x["pattern"] != pattern]
    set_setting(session, key, items)
    cur_p = get_personal_config(session, use_cache=False)
    setattr(cur_p, key, items)
    save_personal_config(session, cur_p)
    sync_runtime_overrides(session)
    stats = _reclassify_and_rescore(session)
    out = _config_payload(session)
    out["reclassification"] = stats
    return out


@router.post("/regex-rules/toggle-builtin")
def toggle_builtin_regex(payload: ToggleBuiltinRegexRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    key = "disabled_builtin_title_regexes" if payload.scope == "title" else "disabled_builtin_jd_regexes"
    cfg = get_runtime_config(session)
    disabled = set(cfg[key])
    if payload.enabled:
        disabled.discard(payload.pattern)
    else:
        disabled.add(payload.pattern)
    sorted_dis = sorted(disabled)
    set_setting(session, key, sorted_dis)
    cur_p = get_personal_config(session, use_cache=False)
    setattr(cur_p, key, sorted_dis)
    save_personal_config(session, cur_p)
    sync_runtime_overrides(session)
    stats = _reclassify_and_rescore(session)
    out = _config_payload(session)
    out["reclassification"] = stats
    return out


@router.post("/regex-rules/test")
def test_regex_rules(payload: RegexTestRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    sync_runtime_overrides(session)
    t_bad, t_reason = is_hard_mismatch_title(payload.title)
    j_bad, j_reason = is_hard_mismatch_jd(payload.title, payload.jd_raw)
    return {
        "title_matched": t_bad,
        "title_reason": t_reason,
        "jd_matched": j_bad,
        "jd_reason": j_reason,
    }


@router.get("/gmail/status")
def gmail_status_endpoint(session: Session = Depends(get_session)) -> dict[str, Any]:
    return get_gmail_status(session)


@router.put("/gmail/settings")
def gmail_settings_endpoint(payload: GmailSettingsRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    try:
        save_gmail_config(session, label=payload.label, lookback_days=payload.lookback_days)
        cur_p = get_personal_config(session, use_cache=False)
        if payload.label is not None:
            cur_p.gmail_alert_label = payload.label.strip() or cur_p.gmail_alert_label
        if payload.lookback_days is not None:
            cur_p.gmail_lookback_days = int(payload.lookback_days)
        save_personal_config(session, cur_p)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return get_gmail_status(session)


@router.post("/gmail/connect", status_code=202)
def gmail_connect_endpoint(session: Session = Depends(get_session)) -> dict[str, Any]:
    global _gmail_oauth_running
    st = get_gmail_status(session)
    if not st["packages_installed"]:
        raise HTTPException(status_code=400, detail="Google OAuth packages missing in backend/.venv.")
    if not st["credentials_present"]:
        raise HTTPException(
            status_code=400,
            detail="Add GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET to backend/.env and restart the backend first.",
        )
    with _gmail_oauth_lock:
        if _gmail_oauth_running:
            raise HTTPException(
                status_code=409,
                detail="Gmail OAuth consent is already running. Complete or close the browser window first.",
            )
        _gmail_oauth_running = True

    from ..database import engine

    def _oauth_bg() -> None:
        global _gmail_oauth_running
        try:
            with Session(engine) as s:
                try:
                    run_gmail_oauth_flow(s)
                except Exception as exc:
                    set_setting(s, "gmail_last_error", str(exc)[:400])
        finally:
            with _gmail_oauth_lock:
                _gmail_oauth_running = False

    threading.Thread(target=_oauth_bg, daemon=True, name="gmail-oauth-consent").start()
    return {"started": True, "message": "Opened Google OAuth consent in your default browser (read-only gmail.readonly). Refresh status after approving."}


@router.post("/gmail/disconnect")
def gmail_disconnect_endpoint(session: Session = Depends(get_session)) -> dict[str, Any]:
    return disconnect_gmail(session)


@router.post("/jsearch-probe")
def probe_jsearch_quota(session: Session = Depends(get_session)) -> dict[str, Any]:
    """Spend exactly 1 RapidAPI JSearch credit to persist real x-ratelimit-* quota headers into SQLite."""
    key = os.getenv("JSEARCH_RAPIDAPI_KEY", "").strip()
    if not key:
        raise HTTPException(status_code=400, detail="JSEARCH_RAPIDAPI_KEY is not configured in backend/.env.")
    dummy_q = SavedQuery(provider="jsearch", query="Software Engineer II Backend Node.js", location="Bengaluru", max_age_days=30)
    try:
        with httpx.Client(timeout=45.0, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
            postings = _fetch_jsearch(client, dummy_q, key, session=session)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"JSearch probe failed: {exc}") from exc
    quota = load_jsearch_quota(session)
    return {
        "fetched": len(postings),
        "quota": quota,
    }
