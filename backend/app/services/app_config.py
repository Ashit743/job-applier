import json
import re
import threading
from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator
from sqlmodel import Session

from ..models import AppSetting, Profile, utcnow

PERSONAL_CONFIG_KEY = "personal_config_v1"

DEFAULT_ENG_TITLE_KEYWORDS_LIST: list[str] = [
    "software engineer",
    "sw engineer",
    "software dev",
    "software developer",
    "software development engineer",
    "software engr",
    "sde",
    "sde 2",
    "sde-2",
    "sde ii",
    "sde2",
    "backend",
    "back-end",
    "back end",
    "api engineer",
    "systems engineer",
    "platform engineer",
    "distributed",
    "node",
    "typescript",
    "python",
    "full stack",
    "full-stack",
    "fullstack",
    "member of technical staff",
    "mts",
]

DEFAULT_BAD_APPLY_DOMAINS_LIST: list[str] = [
    "myinternships.in",
    "softwarejobs4me.in",
    "in.talent.com",
    "kitjob.in",
    "talent.com",
    "jooble.org",
    "jobleads.com",
    "shine.com",
    "foundit.in",
    "careerfit.ai",
    "huntingcube.ai",
    "nexthireconsulting.com",
    "adzuna.in",
    "bebee.com",
    "trabajo.org",
    "expertini.com",
    "jobrapido.com",
    "hyrezy.com",
    "9am.careers",
    "google.com/search",
    "simplyhired",
    "freshersworld",
    "apna.co",
    "internshala",
    "workindia",
    "quikr.com",
    "timesjobs.com",
    "monsterindia.com",
]

DEFAULT_GMAIL_SENDER_RULES: list[str] = [
    "linkedin.com",
    "naukri.com",
    "indeed.com",
    "jobalert.indeed.com",
    "indeedemail.com",
    "instahyre.com",
    "wellfound.com",
    "cutshort.io",
]

DEFAULT_GMAIL_INDEED_SENDERS: list[str] = [
    "alert@indeed.com",
    "donotreply@jobalert.indeed.com",
    "jobalert.indeed.com",
    "indeedemail.com",
]

DEFAULT_JSEARCH_EXCLUDE_PUBLISHERS: list[str] = [
    "Jooble",
    "BeBee",
    "Trabajo",
    "Jobrapido",
    "Adzuna",
    "Talent.com",
    "Shine",
    "Foundit",
    "SimplyHired",
    "KitJob",
    "MyInternships",
    "Freshersworld",
    "Quikr",
    "TimesJobs",
]

DEFAULT_JSEARCH_QUERIES: list[str] = [
    "Node.js Backend Engineer Bengaluru",
    "TypeScript Backend Engineer Bengaluru",
    "SDE 2 Backend Node.js Bengaluru",
    "Software Development Engineer II Python Bengaluru",
    "Full Stack Engineer TypeScript Node.js Bengaluru",
    "Distributed Systems Engineer Backend Bengaluru",
    "Backend Engineer Node.js TypeScript Remote India",
]

DEFAULT_JSEARCH_TARGET_COMPANY_QUERIES: list[str] = [
    "Flipkart Software Development Engineer II Bengaluru",
    "Uber Software Engineer Backend Bengaluru",
    "Dream11 Software Development Engineer Backend Bengaluru",
    "Zepto Software Engineer Backend Bengaluru",
    "Juspay Software Development Engineer Bengaluru",
    "Myntra Software Engineer Backend Bengaluru",
    "MakeMyTrip Software Engineer Backend Bengaluru",
    "Goldman Sachs Software Engineer Bengaluru",
    "Google Software Engineer Bengaluru",
    "Netcore Unbxd Software Engineer Backend Bengaluru",
    "Yellow.ai Software Engineer Backend Bengaluru",
    "CarDekho Software Engineer Backend Bengaluru",
    "American Express Software Engineer Bengaluru",
    "Nutanix Software Engineer Bengaluru",
    "Razorpay Software Engineer Backend Bengaluru",
    "PhonePe Software Engineer Backend Bengaluru",
    "Walmart Global Tech Software Engineer III Bengaluru",
    "Target Software Engineer Backend Bengaluru",
    "Salesforce Software Engineer Bengaluru",
    "Swiggy Software Development Engineer II Bengaluru",
    # Phase 4 non-ATS high-priority Bengaluru targets
    "Cashfree Software Engineer Backend Bengaluru",
    "Amagi Software Engineer Backend Bengaluru",
    "Hasura Software Engineer Backend Bengaluru",
    "Pine Labs Software Engineer Backend Bengaluru",
    "Rapido Software Engineer Backend Bengaluru",
    "Zerodha Software Engineer Backend Bengaluru",
    "SymphonyAI Software Engineer Backend Bengaluru",
    "First American India Software Engineer Bengaluru",
    "Best Buy Software Engineer Bengaluru",
    "Intuitive Surgical Software Engineer Bengaluru",
    "BrowserStack Software Engineer Backend Bengaluru",
    "Chargebee Software Engineer Backend Bengaluru",
    "Urban Company Software Engineer Backend Bengaluru",
    # BLR corridor audit v6 priority non-ATS targets (additive, deduplicated)
    "D. E. Shaw Software Engineer Bengaluru",
    "Perfios Software Engineer Backend Bengaluru",
    "Fi Money Software Engineer Backend Bengaluru",
    "Setu Software Engineer Backend Bengaluru",
    "Rupeek Software Engineer Backend Bengaluru",
    "Moneyview Software Engineer Backend Bengaluru",
    "Stable Money Software Engineer Backend Bengaluru",
    "Udaan Software Engineer Backend Bengaluru",
    "Darwinbox Software Engineer Backend Bengaluru",
    "KreditBee Software Engineer Backend Bengaluru",
    "CoinSwitch Software Engineer Backend Bengaluru",
    "ALLEN Digital Software Engineer Backend Bengaluru",
    "Open Financial Software Engineer Backend Bengaluru",
    "Gojek Software Engineer Backend Bengaluru",
    "PayU Software Engineer Backend Bengaluru",
    "Tally Solutions Software Engineer Backend Bengaluru",
    "Oolka Software Engineer Backend Bengaluru",
    "Finnable Software Engineer Backend Bengaluru",
    "Ultrahuman Software Engineer Backend Bengaluru",
    "IDrive Software Engineer Backend Bengaluru",
    "ExxonMobil Software Engineer Bengaluru",
    "JLR Software Engineer Bengaluru",
    "Caterpillar Software Engineer Bengaluru",
    "Swiss Re Software Engineer Bengaluru",
    "HSBC Software Engineer Bengaluru",
    "5C Network Software Engineer Backend Bengaluru",
    "Medi Assist Software Engineer Backend Bengaluru",
    "Docon Software Engineer Backend Bengaluru",
]

PERSONAL_CONFIG_SECTIONS: dict[str, tuple[str, ...]] = {
    "location": (
        "target_cities",
        "target_city_regex",
        "allow_remote_india",
        "candidate_yoe",
        "healthcare_badge_enabled",
    ),
    "yoe": ("min_yoe", "ideal_max_yoe", "stretch_yoe", "hard_max_min_yoe"),
    "stack": (
        "primary_skills",
        "allowed_backend_skills",
        "blocked_competing_stacks",
        "future_track_skills",
    ),
    "titles": (
        "eng_title_keywords",
        "include_title_regexes",
        "custom_title_regexes",
        "custom_jd_regexes",
        "disabled_builtin_title_regexes",
        "disabled_builtin_jd_regexes",
    ),
    "scoring": (
        "target_min_lpa",
        "fresh_days",
        "apply_window_ist_start",
        "apply_window_ist_end",
        "ai_mismatch_score_cap",
        "feedback_bound",
        "min_jd_chars_for_ai",
    ),
    "sourcing": (
        "bad_apply_domains",
        "gmail_alert_label",
        "gmail_lookback_days",
        "gmail_max_messages",
        "gmail_sender_rules",
        "gmail_indeed_senders",
        "jsearch_enabled",
        "jsearch_monthly_limit",
        "jsearch_reserve_buffer",
        "jsearch_max_credits_per_sync",
        "jsearch_date_posted",
        "jsearch_exclude_publishers",
        "jsearch_queries",
        "jsearch_target_company_queries",
        "direct_ats_ttl_days",
        "missed_sync_expire_threshold",
        "raw_event_ttl_days",
    ),
}


def _validate_regex_entries(items: list[dict[str, str]]) -> list[dict[str, str]]:
    cleaned: list[dict[str, str]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        pat = str(item.get("pattern") or "").strip()
        lbl = str(item.get("label") or pat).strip()[:120]
        if not pat:
            continue
        try:
            re.compile(pat, re.I)
        except re.error as exc:
            raise ValueError(f"Invalid regex syntax '{pat}': {exc}") from exc
        cleaned.append({"pattern": pat, "label": lbl})
    return cleaned


class PersonalConfig(BaseModel):
    """Versioned, user-editable personal targeting & sourcing config persisted in SQLite.

    Security & compliance invariants (NEVER_FETCH_HOSTS, safe_http_get, acquire_gemini_slot,
    CORS regex, and .env secrets) are deliberately excluded and remain hardcoded.
    """

    schema_version: int = 1

    # Location & candidate
    target_cities: list[str] = Field(default_factory=lambda: ["Bengaluru", "Bangalore", "BLR"])
    target_city_regex: str = r"\b(?:bengaluru|bangalore|blr)\b"
    allow_remote_india: bool = True
    candidate_yoe: float = Field(default=4.0, ge=0.0, le=30.0)
    healthcare_badge_enabled: bool = True

    # YOE & seniority gates
    min_yoe: int = Field(default=2, ge=0, le=20)
    ideal_max_yoe: int = Field(default=5, ge=1, le=25)
    stretch_yoe: int = Field(default=6, ge=1, le=25)
    hard_max_min_yoe: int = Field(default=7, ge=2, le=25)

    # Tech stack & language gates
    primary_skills: list[str] = Field(
        default_factory=lambda: ["Node.js", "TypeScript", "JavaScript", "Fastify", "Express.js"]
    )
    allowed_backend_skills: list[str] = Field(
        default_factory=lambda: ["Python", "FastAPI", "Django", "Flask"]
    )
    blocked_competing_stacks: list[str] = Field(
        default_factory=lambda: [
            "Java",
            "Spring Boot",
            "Spring Framework",
            "Scala",
            "C++",
            "Kotlin",
            "Ruby",
            "C#",
            ".NET",
            "Rust",
        ]
    )
    future_track_skills: list[str] = Field(default_factory=lambda: ["Go", "Golang"])

    # Title & track rules
    eng_title_keywords: list[str] = Field(default_factory=lambda: list(DEFAULT_ENG_TITLE_KEYWORDS_LIST))
    include_title_regexes: list[dict[str, str]] = Field(default_factory=list)
    custom_title_regexes: list[dict[str, str]] = Field(default_factory=list)
    custom_jd_regexes: list[dict[str, str]] = Field(default_factory=list)
    disabled_builtin_title_regexes: list[str] = Field(default_factory=list)
    disabled_builtin_jd_regexes: list[str] = Field(default_factory=list)

    # Comp, timing & scoring knobs
    target_min_lpa: int = Field(default=25, ge=1, le=500)
    fresh_days: int = Field(default=3, ge=1, le=30)
    apply_window_ist_start: int = Field(default=9, ge=0, le=23)
    apply_window_ist_end: int = Field(default=11, ge=0, le=23)
    ai_mismatch_score_cap: int = Field(default=25, ge=0, le=100)
    feedback_bound: int = Field(default=12, ge=0, le=30)
    min_jd_chars_for_ai: int = Field(default=300, ge=100, le=2000)

    # Sourcing, additive JSearch & retention
    bad_apply_domains: list[str] = Field(default_factory=lambda: list(DEFAULT_BAD_APPLY_DOMAINS_LIST))
    gmail_alert_label: str = "JobAlerts"
    gmail_lookback_days: int = Field(default=7, ge=1, le=60)
    gmail_max_messages: int = Field(default=100, ge=10, le=250)
    gmail_sender_rules: list[str] = Field(default_factory=lambda: list(DEFAULT_GMAIL_SENDER_RULES))
    gmail_indeed_senders: list[str] = Field(default_factory=lambda: list(DEFAULT_GMAIL_INDEED_SENDERS))

    jsearch_enabled: bool = True
    jsearch_monthly_limit: int = Field(default=200, ge=1, le=10000)
    jsearch_reserve_buffer: int = Field(default=10, ge=0, le=500)
    jsearch_max_credits_per_sync: int = Field(default=15, ge=1, le=100)
    jsearch_date_posted: Literal["all", "today", "3days", "week", "month"] = "3days"
    jsearch_exclude_publishers: list[str] = Field(default_factory=lambda: list(DEFAULT_JSEARCH_EXCLUDE_PUBLISHERS))
    jsearch_queries: list[str] = Field(default_factory=lambda: list(DEFAULT_JSEARCH_QUERIES))
    jsearch_target_company_queries: list[str] = Field(
        default_factory=lambda: list(DEFAULT_JSEARCH_TARGET_COMPANY_QUERIES)
    )

    direct_ats_ttl_days: int = Field(default=60, ge=7, le=365)
    missed_sync_expire_threshold: int = Field(default=2, ge=1, le=10)
    raw_event_ttl_days: int = Field(default=3, ge=1, le=30)

    @field_validator("target_city_regex")
    @classmethod
    def _validate_city_rx(cls, v: str) -> str:
        s = (v or "").strip()
        if s:
            try:
                re.compile(s, re.I)
            except re.error as exc:
                raise ValueError(f"Invalid target_city_regex: {exc}") from exc
        return s

    @field_validator("gmail_alert_label")
    @classmethod
    def _validate_gmail_label(cls, v: str) -> str:
        cleaned = (v or "JobAlerts").strip()
        if not re.match(r"^[A-Za-z0-9_./ -]{1,80}$", cleaned):
            raise ValueError("gmail_alert_label may only contain letters, numbers, spaces, '/', '-', '_', or '.'.")
        return cleaned

    @field_validator("include_title_regexes", "custom_title_regexes", "custom_jd_regexes")
    @classmethod
    def _validate_regex_lists(cls, v: list[dict[str, str]]) -> list[dict[str, str]]:
        return _validate_regex_entries(v)

    @field_validator(
        "target_cities",
        "primary_skills",
        "allowed_backend_skills",
        "blocked_competing_stacks",
        "future_track_skills",
        "eng_title_keywords",
        "disabled_builtin_title_regexes",
        "disabled_builtin_jd_regexes",
        "bad_apply_domains",
        "gmail_sender_rules",
        "gmail_indeed_senders",
        "jsearch_exclude_publishers",
        "jsearch_queries",
        "jsearch_target_company_queries",
    )
    @classmethod
    def _clean_str_list(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for x in v or []:
            s = str(x or "").strip()
            if not s or s.lower() in seen:
                continue
            seen.add(s.lower())
            out.append(s)
        return out


_PERSONAL_CFG_LOCK = threading.Lock()
_PERSONAL_CFG_CACHE: dict[str, tuple[str, PersonalConfig]] = {}


def _bind_cache_key(session: Session) -> str:
    try:
        bind = session.get_bind()
        return str(bind.url)
    except Exception:
        return "default"


def invalidate_personal_config_cache(session: Session | None = None) -> None:
    with _PERSONAL_CFG_LOCK:
        if session is None:
            _PERSONAL_CFG_CACHE.clear()
        else:
            _PERSONAL_CFG_CACHE.pop(_bind_cache_key(session), None)


def default_personal_config() -> PersonalConfig:
    return PersonalConfig()


def _hydrate_personal_config_from_legacy(session: Session) -> PersonalConfig:
    """Seed PersonalConfig from existing legacy AppSetting keys on first load without losing user customizations."""
    legacy = get_runtime_config(session)
    gmail_label = str(get_setting(session, "gmail_label", "JobAlerts") or "JobAlerts").strip()
    try:
        gmail_days = max(1, min(60, int(get_setting(session, "gmail_lookback_days", 7) or 7)))
    except (TypeError, ValueError):
        gmail_days = 7
    hard_max = int(legacy.get("hard_max_min_yoe") or 7)
    return PersonalConfig(
        hard_max_min_yoe=hard_max,
        stretch_yoe=max(1, hard_max - 1),
        custom_title_regexes=legacy.get("custom_title_regexes") or [],
        custom_jd_regexes=legacy.get("custom_jd_regexes") or [],
        disabled_builtin_title_regexes=legacy.get("disabled_builtin_title_regexes") or [],
        disabled_builtin_jd_regexes=legacy.get("disabled_builtin_jd_regexes") or [],
        gmail_alert_label=gmail_label,
        gmail_lookback_days=gmail_days,
    )


def get_personal_config(session: Session, *, use_cache: bool = True) -> PersonalConfig:
    """Load versioned PersonalConfig from AppSetting(key='personal_config_v1') with bind-scoped in-memory caching."""
    cache_key = _bind_cache_key(session)
    row = session.get(AppSetting, PERSONAL_CONFIG_KEY)
    if row is None:
        cfg = _hydrate_personal_config_from_legacy(session)
        return cfg

    stamp = row.updated_at.isoformat() if row.updated_at else ""
    if use_cache:
        with _PERSONAL_CFG_LOCK:
            cached = _PERSONAL_CFG_CACHE.get(cache_key)
            if cached and cached[0] == stamp:
                return cached[1]
    try:
        raw = json.loads(row.value_json or "{}")
        cfg = PersonalConfig.model_validate(raw if isinstance(raw, dict) else {})
    except Exception:
        cfg = _hydrate_personal_config_from_legacy(session)
    with _PERSONAL_CFG_LOCK:
        _PERSONAL_CFG_CACHE[cache_key] = (stamp, cfg)
    return cfg


def save_personal_config(session: Session, cfg: PersonalConfig) -> PersonalConfig:
    """Persist PersonalConfig, mirror legacy AppSetting keys for backward compatibility, and refresh runtime caches."""
    validated = PersonalConfig.model_validate(cfg.model_dump())
    row = set_setting(session, PERSONAL_CONFIG_KEY, validated.model_dump())
    # Mirror overlapping legacy AppSetting keys so existing endpoints stay consistent.
    set_setting(session, "hard_max_min_yoe", validated.hard_max_min_yoe)
    set_setting(session, "custom_title_regexes", validated.custom_title_regexes)
    set_setting(session, "custom_jd_regexes", validated.custom_jd_regexes)
    set_setting(session, "disabled_builtin_title_regexes", validated.disabled_builtin_title_regexes)
    set_setting(session, "disabled_builtin_jd_regexes", validated.disabled_builtin_jd_regexes)
    set_setting(session, "gmail_label", validated.gmail_alert_label)
    set_setting(session, "gmail_lookback_days", validated.gmail_lookback_days)

    stamp = row.updated_at.isoformat() if row.updated_at else ""
    with _PERSONAL_CFG_LOCK:
        _PERSONAL_CFG_CACHE[_bind_cache_key(session)] = (stamp, validated)
    _push_personal_config_to_modules(validated)
    return validated


def reset_personal_config(session: Session, *, section: str | None = None) -> PersonalConfig:
    """Reset either one PersonalConfig section or all fields to exact defaults."""
    defaults = default_personal_config()
    if not section:
        return save_personal_config(session, defaults)
    fields = PERSONAL_CONFIG_SECTIONS.get(section.strip().lower())
    if not fields:
        raise ValueError(f"Unknown config section '{section}'. Expected one of: {', '.join(PERSONAL_CONFIG_SECTIONS)}")
    current = get_personal_config(session, use_cache=False).model_dump()
    def_dump = defaults.model_dump()
    for f in fields:
        current[f] = def_dump[f]
    return save_personal_config(session, PersonalConfig.model_validate(current))


def _push_personal_config_to_modules(cfg: PersonalConfig) -> None:
    from .scoring import set_active_personal_config, set_hard_max_min_yoe, set_regex_overrides

    set_active_personal_config(cfg)
    set_hard_max_min_yoe(cfg.hard_max_min_yoe)
    set_regex_overrides(
        custom_title=cfg.custom_title_regexes,
        custom_jd=cfg.custom_jd_regexes,
        disabled_builtin_title=cfg.disabled_builtin_title_regexes,
        disabled_builtin_jd=cfg.disabled_builtin_jd_regexes,
    )


DEFAULT_RUNTIME_CONFIG: dict[str, Any] = {
    "hard_max_min_yoe": 7,
    "default_free_mode": True,
    "default_max_age_days": 21,
    "default_ai_verify_limit": 15,
    "default_hide_ai_mismatch": True,
    "blocked_allowlist": [],
    "custom_service_signals": [],
    "custom_title_regexes": [],
    "custom_jd_regexes": [],
    "disabled_builtin_title_regexes": [],
    "disabled_builtin_jd_regexes": [],
}


def get_setting(session: Session, key: str, default: Any = None) -> Any:
    row = session.get(AppSetting, key)
    if not row:
        return default
    try:
        return json.loads(row.value_json)
    except (json.JSONDecodeError, TypeError):
        return default


def set_setting(session: Session, key: str, value: Any, *, commit: bool = True) -> AppSetting:
    row = session.get(AppSetting, key)
    encoded = json.dumps(value)
    if row:
        row.value_json = encoded
        row.updated_at = utcnow()
    else:
        row = AppSetting(key=key, value_json=encoded, updated_at=utcnow())
    session.add(row)
    if commit:
        session.commit()
        session.refresh(row)
    else:
        session.flush()
    return row


def get_runtime_config(session: Session) -> dict[str, Any]:
    out = dict(DEFAULT_RUNTIME_CONFIG)
    for k, default in DEFAULT_RUNTIME_CONFIG.items():
        val = get_setting(session, k, None)
        if val is not None:
            out[k] = val
    # Normalize types defensively
    try:
        out["hard_max_min_yoe"] = max(2, min(20, int(out["hard_max_min_yoe"])))
    except (TypeError, ValueError):
        out["hard_max_min_yoe"] = 7
    try:
        out["default_max_age_days"] = max(1, min(180, int(out["default_max_age_days"])))
    except (TypeError, ValueError):
        out["default_max_age_days"] = 21
    try:
        out["default_ai_verify_limit"] = max(1, min(50, int(out["default_ai_verify_limit"])))
    except (TypeError, ValueError):
        out["default_ai_verify_limit"] = 15
    out["default_free_mode"] = bool(out["default_free_mode"])
    out["default_hide_ai_mismatch"] = bool(out["default_hide_ai_mismatch"])
    out["blocked_allowlist"] = [str(x).strip() for x in (out.get("blocked_allowlist") or []) if str(x).strip()]
    out["custom_service_signals"] = [str(x).strip().lower() for x in (out.get("custom_service_signals") or []) if str(x).strip()]
    out["custom_title_regexes"] = [
        {"pattern": str(x.get("pattern") or "").strip(), "label": str(x.get("label") or "").strip()}
        for x in (out.get("custom_title_regexes") or [])
        if isinstance(x, dict) and str(x.get("pattern") or "").strip()
    ]
    out["custom_jd_regexes"] = [
        {"pattern": str(x.get("pattern") or "").strip(), "label": str(x.get("label") or "").strip()}
        for x in (out.get("custom_jd_regexes") or [])
        if isinstance(x, dict) and str(x.get("pattern") or "").strip()
    ]
    out["disabled_builtin_title_regexes"] = [str(x) for x in (out.get("disabled_builtin_title_regexes") or []) if str(x)]
    out["disabled_builtin_jd_regexes"] = [str(x) for x in (out.get("disabled_builtin_jd_regexes") or []) if str(x)]
    return out


def save_jsearch_quota(
    session: Session,
    *,
    used: int,
    limit: int,
    remaining: int,
    reset_at: str | None = None,
    reset_seconds: int | None = None,
) -> None:
    payload: dict[str, Any] = {
        "used": max(0, int(used)),
        "limit": max(1, int(limit)),
        "remaining": max(0, int(remaining)),
        "updated_at": utcnow().isoformat(),
    }
    if reset_at:
        payload["reset_at"] = str(reset_at)
    if reset_seconds is not None:
        payload["reset_seconds"] = max(0, int(reset_seconds))
    set_setting(session, "jsearch_quota", payload)


def load_jsearch_quota(session: Session) -> dict[str, Any] | None:
    data = get_setting(session, "jsearch_quota", None)
    if isinstance(data, dict) and data.get("limit"):
        return data
    return None


def sync_runtime_overrides(session: Session) -> dict[str, Any]:
    """Push DB-backed catalog, allowlist, custom service hints, PersonalConfig, YOE cap & regex rules into caches."""
    from .classifier import set_classifier_overrides
    from .company_catalog import refresh_company_catalog_cache
    from .scoring import set_active_personal_config, set_hard_max_min_yoe, set_regex_overrides

    refresh_company_catalog_cache(session)
    cfg = get_runtime_config(session)
    pcfg = get_personal_config(session, use_cache=False)
    set_active_personal_config(pcfg)
    set_classifier_overrides(
        allowlist=cfg["blocked_allowlist"],
        extra_jd_signals=cfg["custom_service_signals"],
    )
    set_hard_max_min_yoe(cfg["hard_max_min_yoe"])
    set_regex_overrides(
        custom_title=cfg["custom_title_regexes"],
        custom_jd=cfg["custom_jd_regexes"],
        disabled_builtin_title=cfg["disabled_builtin_title_regexes"],
        disabled_builtin_jd=cfg["disabled_builtin_jd_regexes"],
    )
    return cfg


def _format_modes(raw: str) -> str:
    try:
        items = json.loads(raw or "[]")
        if isinstance(items, list) and items:
            return ", ".join(str(x).replace("_", " ").title() for x in items)
    except (json.JSONDecodeError, TypeError):
        pass
    return "Any"


def _format_comp(currency: str, amount: int | None) -> str:
    if not amount:
        return "Not set"
    cur = (currency or "INR").upper()
    if cur == "INR" and amount >= 100_000:
        lpa = amount / 100_000
        return f"₹{lpa:g} LPA"
    return f"{cur} {amount:,}"


def build_profile_sources_audit(profile: Profile | None, cfg: dict[str, Any]) -> list[dict[str, str]]:
    """Honest transparency matrix showing what is Profile/DB-driven vs static code defaults."""
    locs = json.loads(profile.preferred_locations_json or "[]") if profile else []
    roles = json.loads(profile.target_roles_json or "[]") if profile else []
    skills = json.loads(profile.skills_json or "[]") if profile else []
    blocked = json.loads(profile.blocked_companies_json or "[]") if profile else []
    return [
        {
            "area": "Target roles & title alignment",
            "source": "profile_db",
            "detail": f"{len(roles)} roles from Profile ({', '.join(roles[:3])}{'…' if len(roles) > 3 else ''})",
        },
        {
            "area": "Core skills & resume keyword matching",
            "source": "profile_db",
            "detail": f"{len(skills)} skills from Profile; changing Profile re-scores all jobs live.",
        },
        {
            "area": "Preferred city & work modes",
            "source": "profile_db",
            "detail": f"Locations: {', '.join(locs) or 'Any'} · Modes: {_format_modes(profile.work_modes_json if profile else '[]')}",
        },
        {
            "area": "Minimum expected CTC & notice period",
            "source": "profile_db",
            "detail": f"{_format_comp(profile.salary_currency if profile else 'INR', profile.salary_min if profile else None)} · Notice: {profile.notice_period if profile else '—'}",
        },
        {
            "area": "User-blocked companies & allowlist overrides",
            "source": "config_db",
            "detail": f"{len(blocked)} in DB blocklist · {len(cfg['blocked_allowlist'])} built-in overrides (editable here).",
        },
        {
            "area": "Hard max minimum YOE ceiling",
            "source": "config_db",
            "detail": f"Rejects ≥ {cfg['hard_max_min_yoe']} yrs min ({cfg['hard_max_min_yoe'] - 1} yrs kept as Stretch).",
        },
        {
            "area": "Built-in service / Big 4 / staffing rules",
            "source": "config_db",
            "detail": "Stored in SQLite (companycatalogentry · service_hint); seeded once on fresh DB and overridable via Allowlist.",
        },
        {
            "area": "Scoring v5 weights & track regexes",
            "source": "hybrid",
            "detail": "Scoring weights (25/30/25/20) are fixed; all Title & JD regex rules are editable/toggleable in the Regex Rules tab.",
        },
        {
            "area": "Node.js/Python bias & Go Future Track",
            "source": "hybrid",
            "detail": "Triggered dynamically when Profile contains Node.js/TypeScript/Fastify; Go protection keeps Go roles visible.",
        },
        {
            "area": "Company tiers, aliases, healthcare & comp bands",
            "source": "config_db",
            "detail": "Stored in SQLite (companycatalogentry & companyalias) + watchlisted DB companies (seeded once from company_catalog_seed.json).",
        },
        {
            "area": "Gemini JD Verifier prompt",
            "source": "hybrid",
            "detail": "Pulls YOE, current company, notice period, locations, skills & YOE cap from Profile/Config; Go track & story list stay curated.",
        },
    ]
