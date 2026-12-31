from datetime import datetime
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

AtsType = Literal[
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "workable",
    "recruitee",
    "workday",
    "icims",
    "linkedin",
    "indeed",
    "instahyre",
    "naukri",
    "wellfound",
    "cutshort",
    "custom",
]
JobStatus = Literal[
    "discovered",
    "shortlisted",
    "tailored",
    "referral_requested",
    "applied",
    "assessment",
    "screening",
    "interview",
    "offer",
    "rejected",
    "ghosted",
    "withdrawn",
    "skipped",
]
WorkMode = Literal["remote", "hybrid", "onsite", "unknown"]
SkipReason = Literal["", "stack", "yoe", "company", "comp", "work_mode", "location", "role", "stale", "other"]


# --- Profile & Vault ---
class ProfilePayload(BaseModel):
    full_name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    headline: str = ""
    summary: str = ""
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    other_url: str = ""
    current_company: str = ""
    current_title: str = ""
    years_experience: Optional[float] = None
    work_authorization: str = ""
    requires_sponsorship: bool = False
    notice_period: str = ""
    willing_to_relocate: bool = False
    preferred_locations: list[str] = Field(default_factory=list)
    target_roles: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    blocked_companies: list[str] = Field(default_factory=list)
    work_modes: list[str] = Field(default_factory=lambda: ["remote", "hybrid"])
    salary_min: Optional[int] = None
    salary_currency: str = "INR"
    gender: str = ""
    ethnicity: str = ""
    veteran_status: str = ""
    disability_status: str = ""


class ProfileRead(ProfilePayload):
    id: int
    updated_at: datetime


class ResumeVariantCreate(BaseModel):
    name: str
    role_focus: str = ""
    notes: str = ""
    is_default: bool = False


class ResumeVariantUpdate(BaseModel):
    name: Optional[str] = None
    role_focus: Optional[str] = None
    notes: Optional[str] = None
    is_default: Optional[bool] = None


class ResumeVariantRead(BaseModel):
    id: int
    name: str
    role_focus: str
    file_name: Optional[str]
    file_size: Optional[int]
    has_file: bool
    notes: str
    is_default: bool
    created_at: datetime


class AnswerBankCreate(BaseModel):
    question: str
    keywords_csv: str = ""
    answer: str = ""
    category: str = "general"


class AnswerBankUpdate(BaseModel):
    question: Optional[str] = None
    keywords_csv: Optional[str] = None
    answer: Optional[str] = None
    category: Optional[str] = None


class AnswerBankRead(BaseModel):
    id: int
    question: str
    keywords_csv: str
    answer: str
    category: str
    updated_at: datetime


SyncCadence = Literal["daily", "weekly"]


# --- Companies ---
class CompanyCreate(BaseModel):
    name: str
    website: str = ""
    ats_type: AtsType = "custom"
    board_slug: str = ""
    careers_url: str = ""
    is_watchlisted: bool = True
    notes: str = ""
    sync_cadence: SyncCadence = "daily"


class CompanyUpdate(BaseModel):
    name: Optional[str] = None
    website: Optional[str] = None
    ats_type: Optional[AtsType] = None
    board_slug: Optional[str] = None
    careers_url: Optional[str] = None
    is_watchlisted: Optional[bool] = None
    notes: Optional[str] = None
    sync_cadence: Optional[SyncCadence] = None


class CompanyRead(BaseModel):
    id: int
    name: str
    website: str
    ats_type: str
    board_slug: str
    careers_url: str
    is_watchlisted: bool
    notes: str
    last_synced_at: Optional[datetime]
    last_sync_at: Optional[datetime] = None
    last_http_status: Optional[int] = None
    last_sync_error: str = ""
    last_job_seen_at: Optional[datetime] = None
    roles_matched_ever: int = 0
    board_health: str = "new"
    avg_response_days: Optional[float] = None
    funding_stage: str = ""
    consecutive_empty_syncs: int = 0
    domain_tag: str = ""
    sync_cadence: str = "daily"
    created_at: datetime
    job_count: int = 0
    supports_public_sync: bool = False


class SyncResult(BaseModel):
    company_id: int
    company_name: str
    ats_type: str
    fetched: int
    added: int
    skipped_duplicates: int
    merged: int = 0
    filtered_out: int = 0
    expired: int = 0
    error: Optional[str] = None


# --- Jobs & Applications ---
class JobCreate(BaseModel):
    company_name: str
    canonical_company: str = ""
    title: str
    url: str
    apply_url: str = ""
    location: str = ""
    work_mode: Optional[WorkMode] = None
    salary_text: str = ""
    salary_min: Optional[int] = None
    salary_max: Optional[int] = None
    salary_currency: str = ""
    seniority: str = ""
    source: str = "manual"
    ats_type: Optional[AtsType] = None
    jd_raw: str = ""
    status: JobStatus = "discovered"
    tags_csv: str = ""
    notes: str = ""
    follow_up_at: Optional[datetime] = None


class JobUpdate(BaseModel):
    company_name: Optional[str] = None
    title: Optional[str] = None
    url: Optional[str] = None
    apply_url: Optional[str] = None
    location: Optional[str] = None
    work_mode: Optional[WorkMode] = None
    salary_text: Optional[str] = None
    salary_min: Optional[int] = None
    salary_max: Optional[int] = None
    salary_currency: Optional[str] = None
    seniority: Optional[str] = None
    ats_type: Optional[AtsType] = None
    jd_raw: Optional[str] = None
    status: Optional[JobStatus] = None
    skip_reason: Optional[SkipReason] = None
    tags_csv: Optional[str] = None
    notes: Optional[str] = None
    follow_up_at: Optional[datetime] = None
    applied_at: Optional[datetime] = None


class BulkStatusUpdate(BaseModel):
    job_ids: list[int]
    status: JobStatus


class BulkApplyRequest(BaseModel):
    job_ids: list[int]
    resume_id: Optional[int] = None
    follow_up_date: Optional[str] = None
    notes: str = ""


class BulkApplyResponse(BaseModel):
    updated: int
    failed: list[int] = Field(default_factory=list)
    skipped: list[int] = Field(default_factory=list)


class MatchDetails(BaseModel):
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    blocked: bool = False
    acceptance_score: int = 0
    acceptance_reasons: list[str] = Field(default_factory=list)
    min_yoe: Optional[int] = None
    ai_verdict: Optional[dict[str, Any]] = None
    rule_score: Optional[int] = None
    score_version: str = ""
    yoe_gap: Optional[float] = None
    comp_tier: str = ""
    est_25l_plus: bool = False
    embedding_sim: Optional[float] = None
    recommended_resume_id: Optional[int] = None
    recommended_resume_name: str = ""


class JobRead(BaseModel):
    id: int
    company_id: Optional[int]
    company_name: str
    canonical_company: str = ""
    title: str
    location: str
    work_mode: str
    salary_text: str
    salary_min: Optional[int]
    salary_max: Optional[int]
    salary_currency: str
    seniority: str
    canonical_url: str
    apply_url: str
    dedup_hash: str
    source: str
    sub_source: Optional[str] = None
    ats_type: str
    external_id: str
    jd_raw: str
    jd_len: Optional[int] = None
    status: str
    skip_reason: str = ""
    match_score: int
    match_details: MatchDetails
    tags_csv: str
    notes: str
    date_posted: Optional[datetime] = None
    valid_through: Optional[datetime] = None
    last_seen_at: Optional[datetime] = None
    last_seen_in_feed_at: Optional[datetime] = None
    missed_sync_count: int = 0
    listing_closed: bool = False
    is_active: bool = True
    company_type: str = "unknown"
    company_type_reason: str = ""
    primary_apply_kind: str = "board"
    enrichment: dict[str, Any] = Field(default_factory=dict)
    first_seen_at: Optional[datetime] = None
    seen_count: int = 1
    repost_count: int = 0
    closed_at: Optional[datetime] = None
    follow_up_at: Optional[datetime]
    applied_at: Optional[datetime]
    discovered_at: datetime
    updated_at: datetime


class QAPair(BaseModel):
    question: str
    answer: str


class ApplicationUpsert(BaseModel):
    resume_variant_id: Optional[int] = None
    cover_letter: str = ""
    submitted_qa: list[QAPair] = Field(default_factory=list)
    confirmation_id: str = ""
    applied_at: Optional[datetime] = None
    applied_hour_ist: Optional[int] = None
    had_referral: bool = False
    channel: str = ""  # 'Direct ATS' | 'Referral' | 'LinkedIn' | 'Naukri' | 'Indeed' | 'Instahyre' | 'Other' | ''
    follow_up_at: Optional[datetime] = None
    notes: str = ""
    mark_applied: bool = False


class ApplicationRead(BaseModel):
    id: int
    job_id: int
    resume_variant_id: Optional[int]
    resume_snapshot_name: str
    has_resume_snapshot: bool
    cover_letter: str
    submitted_qa: list[QAPair]
    confirmation_id: str
    applied_at: Optional[datetime]
    applied_hour_ist: Optional[int] = None
    had_referral: bool = False
    channel: str = ""
    source_snapshot: str = ""
    days_to_response: Optional[int] = None
    follow_up_at: Optional[datetime]
    notes: str
    updated_at: datetime


class TimelineEventCreate(BaseModel):
    event_type: str = "note"
    summary: str


class TimelineEventRead(BaseModel):
    id: int
    job_id: int
    event_type: str
    summary: str
    occurred_at: datetime


class ContactCreate(BaseModel):
    company_id: Optional[int] = None
    company_name: str = ""
    job_id: Optional[int] = None
    name: str = ""
    role: str = ""
    email: str = ""
    linkedin_url: str = ""
    relationship_type: str = "recruiter"
    notes: str = ""
    last_contacted_at: Optional[datetime] = None


class ContactUpdate(BaseModel):
    company_id: Optional[int] = None
    company_name: Optional[str] = None
    job_id: Optional[int] = None
    name: Optional[str] = None
    role: Optional[str] = None
    email: Optional[str] = None
    linkedin_url: Optional[str] = None
    relationship_type: Optional[str] = None
    notes: Optional[str] = None
    last_contacted_at: Optional[datetime] = None


class ContactRead(BaseModel):
    id: int
    company_id: Optional[int]
    company_name: str
    job_id: Optional[int]
    name: str
    role: str
    email: str
    linkedin_url: str
    relationship_type: str
    notes: str
    last_contacted_at: Optional[datetime]
    created_at: datetime


class JobSourceRead(BaseModel):
    id: int
    job_id: int
    source_name: str
    sub_source: Optional[str] = None
    source_url: str
    external_id: str
    seen_at: datetime


class SyncRunRead(BaseModel):
    id: int
    source_name: str
    company_id: Optional[int]
    company_name: str
    status: str
    fetched: int
    added: int
    merged: int
    filtered: int
    expired: int
    duration_ms: int
    error: str
    rejection_counts_json: str = "{}"
    page_logs_json: str = "{}"
    started_at: datetime


class RawIngestionEventRead(BaseModel):
    id: int
    sync_run_id: Optional[int] = None
    source_name: str
    company_name: str = ""
    external_id: str = ""
    url: str = ""
    title_raw: str = ""
    location_raw: str = ""
    filter_reason: str
    match_snippet: str = ""
    fetched_at: datetime


class SavedQueryCreate(BaseModel):
    provider: Literal["serpapi_gjobs", "serpapi_workday", "jsearch"] = "serpapi_gjobs"
    query: str
    location: str = "Bengaluru, India"
    max_age_days: int = Field(default=14, ge=1, le=90)
    enabled: bool = True


class SavedQueryUpdate(BaseModel):
    provider: Optional[Literal["serpapi_gjobs", "serpapi_workday", "jsearch"]] = None
    query: Optional[str] = None
    location: Optional[str] = None
    max_age_days: Optional[int] = Field(default=None, ge=1, le=90)
    enabled: Optional[bool] = None


class SavedQueryRead(BaseModel):
    id: int
    provider: str
    query: str
    location: str
    max_age_days: int
    enabled: bool
    last_run_at: Optional[datetime]
    created_at: datetime


class BulkCompanyImportItem(BaseModel):
    name: str
    careers_url: str = ""
    website: str = ""
    ats_type: Optional[AtsType] = None
    board_slug: str = ""
    notes: str = ""


class BulkCompanyImportRequest(BaseModel):
    csv_text: str = ""
    companies: list[BulkCompanyImportItem] = Field(default_factory=list)
    auto_detect_ats: bool = False


class JobDetailRead(JobRead):
    application: Optional[ApplicationRead] = None
    timeline: list[TimelineEventRead] = Field(default_factory=list)
    contacts: list[ContactRead] = Field(default_factory=list)
    sources: list[JobSourceRead] = Field(default_factory=list)


class AlertImportRequest(BaseModel):
    raw_content: str
    default_status: JobStatus = "discovered"


class AlertImportedItem(BaseModel):
    id: Optional[int] = None
    url: str
    title: str
    company_name: str
    ats_type: str
    status: str  # added | duplicate | skipped


class AlertImportResponse(BaseModel):
    found_urls: int
    added: int
    skipped_duplicates: int
    items: list[AlertImportedItem]


class TailorResponse(BaseModel):
    job_id: int
    mode: str  # llm | template
    provider: str
    tailored_summary: str
    cover_letter: str
    highlighted_bullets: list[str]
    matched_keywords: list[str]
    missing_keywords: list[str]
    recommended_resume_id: Optional[int] = None
    recommended_resume_name: str = ""
    warnings: list[str] = Field(default_factory=list)


class OnDemandSyncRequest(BaseModel):
    include_ats: bool = True
    include_weekly_boards: bool = False
    include_enterprise: bool = True
    include_enrich: bool = True
    include_queries: bool = True
    include_gmail: bool = True
    include_ai_verify: bool = False
    ai_verify_limit: int = Field(default=10, ge=1, le=30)
    filter_by_profile: bool = True
    prune_stale: bool = True
    max_age_days: int = Field(default=21, ge=1, le=180)


class OnDemandSyncResponse(BaseModel):
    ats_boards_synced: int
    enterprise_portals_synced: int = 0
    queries_run: int
    fetched: int
    added: int
    merged: int
    filtered_out: int
    enriched_count: int = 0
    deleted_total: int
    deleted_inactive: int
    deleted_expired: int
    deleted_old: int
    ai_verified: int = 0
    ai_flagged_mismatch: int = 0
    sample_deleted: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    ats_results: list[dict[str, Any]] = Field(default_factory=list)
    query_results: list[dict[str, Any]] = Field(default_factory=list)


class PruneResponse(BaseModel):
    max_age_days: int
    deleted_total: int
    deleted_inactive: int
    deleted_expired: int
    deleted_old: int
    pruned_raw_events: int = 0
    pruned_noop_runs: int = 0
    pruned_outbox_events: int = 0
    pruned_processed_events: int = 0
    sample_deleted: list[str] = Field(default_factory=list)


class AutofillPayload(BaseModel):
    profile: ProfilePayload
    default_resume: Optional[ResumeVariantRead] = None
    answer_bank: list[AnswerBankRead] = Field(default_factory=list)
    supported_platforms: list[str]
    hints: dict[str, Any] = Field(default_factory=dict)
