from datetime import datetime, timezone
from typing import Optional
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


VALID_ATS_TYPES = (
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
)

VALID_JOB_STATUSES = (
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
)

ACTIVE_PIPELINE_STATUSES = (
    "discovered",
    "shortlisted",
    "tailored",
    "referral_requested",
    "applied",
    "assessment",
    "screening",
    "interview",
    "offer",
)


class Profile(SQLModel, table=True):
    id: Optional[int] = Field(default=1, primary_key=True)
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

    preferred_locations_json: str = "[]"
    target_roles_json: str = "[]"
    skills_json: str = "[]"
    blocked_companies_json: str = "[]"
    work_modes_json: str = '["remote", "hybrid"]'
    salary_min: Optional[int] = None
    salary_currency: str = "INR"

    gender: str = ""
    ethnicity: str = ""
    veteran_status: str = ""
    disability_status: str = ""
    updated_at: datetime = Field(default_factory=utcnow)


class ResumeVariant(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    role_focus: str = ""
    file_name: Optional[str] = None
    stored_name: Optional[str] = None
    file_size: Optional[int] = None
    notes: str = ""
    is_default: bool = False
    created_at: datetime = Field(default_factory=utcnow)


class AnswerBankItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    question: str
    keywords_csv: str = ""
    answer: str = ""
    category: str = "general"
    updated_at: datetime = Field(default_factory=utcnow)


class Company(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True)
    website: str = ""
    ats_type: str = "custom"
    board_slug: str = ""
    careers_url: str = ""
    is_watchlisted: bool = True
    notes: str = ""
    last_synced_at: Optional[datetime] = None
    last_sync_at: Optional[datetime] = None
    last_http_status: Optional[int] = None
    last_sync_error: str = ""
    last_job_seen_at: Optional[datetime] = None
    roles_matched_ever: int = 0
    board_health: str = "new"  # new | healthy | ok_zero_blr | slug_404 | rate_limited_429 | blocked_403 | timeout_error | dns_error | parse_error | empty | error | cooldown
    avg_response_days: Optional[float] = None
    funding_stage: str = ""
    consecutive_empty_syncs: int = 0
    domain_tag: str = ""
    sync_cadence: str = Field(default="daily")  # daily | weekly
    created_at: datetime = Field(default_factory=utcnow)


class Job(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: Optional[int] = Field(default=None, foreign_key="company.id", ondelete="SET NULL")
    company_name: str = Field(index=True)
    title: str = Field(index=True)
    location: str = ""
    work_mode: str = "unknown"  # remote | hybrid | onsite | unknown
    salary_text: str = ""
    salary_min: Optional[int] = None
    salary_max: Optional[int] = None
    salary_currency: str = ""
    seniority: str = ""

    canonical_url: str = Field(unique=True, index=True)
    apply_url: str = ""
    dedup_hash: str = Field(index=True)
    jd_fingerprint: str = Field(default="", index=True)
    source: str = "manual"  # manual | clipper | ats_sync | email | demo
    sub_source: Optional[str] = Field(default=None, index=True)  # indeed | linkedin | naukri | instahyre | wellfound | cutshort
    ats_type: str = Field(default="custom", index=True)
    external_id: str = ""

    jd_raw: str = ""
    status: str = Field(default="discovered", index=True)
    skip_reason: str = ""
    match_score: int = 0
    match_details_json: str = "{}"
    tags_csv: str = ""
    notes: str = ""

    # Sourcing v2 metadata
    date_posted: Optional[datetime] = None
    valid_through: Optional[datetime] = None
    last_seen_at: Optional[datetime] = None
    last_seen_in_feed_at: Optional[datetime] = None
    missed_sync_count: int = 0
    listing_closed: bool = False
    is_active: bool = True
    company_type: str = "unknown"  # product | service | service_suspect | unknown
    company_type_reason: str = ""
    primary_apply_kind: str = "board"  # direct_ats | board | aggregator
    enrichment_json: str = "{}"
    first_seen_at: Optional[datetime] = None
    seen_count: int = 1
    repost_count: int = 0
    closed_at: Optional[datetime] = None

    follow_up_at: Optional[datetime] = None
    applied_at: Optional[datetime] = None
    discovered_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Application(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    job_id: int = Field(unique=True, foreign_key="job.id", ondelete="CASCADE")
    resume_variant_id: Optional[int] = Field(default=None, foreign_key="resumevariant.id", ondelete="SET NULL")
    resume_snapshot_name: str = ""
    resume_snapshot_stored: str = ""
    cover_letter: str = ""
    submitted_qa_json: str = "[]"
    confirmation_id: str = ""
    applied_at: Optional[datetime] = None
    applied_hour_ist: Optional[int] = None
    had_referral: bool = False
    channel: str = Field(default="")
    source_snapshot: str = ""
    days_to_response: Optional[int] = None
    follow_up_at: Optional[datetime] = None
    notes: str = ""
    updated_at: datetime = Field(default_factory=utcnow)


class TimelineEvent(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    job_id: int = Field(foreign_key="job.id", ondelete="CASCADE", index=True)
    event_type: str = "note"
    summary: str
    occurred_at: datetime = Field(default_factory=utcnow)


class Contact(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    company_id: Optional[int] = Field(default=None, foreign_key="company.id", ondelete="SET NULL")
    company_name: str = ""
    job_id: Optional[int] = Field(default=None, foreign_key="job.id", ondelete="SET NULL")
    name: str
    role: str = ""
    email: str = ""
    linkedin_url: str = ""
    relationship_type: str = "recruiter"
    notes: str = ""
    last_contacted_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utcnow)


# --- Sourcing v2 Tables ---
class JobSource(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    job_id: int = Field(foreign_key="job.id", ondelete="CASCADE", index=True)
    source_name: str = Field(index=True)
    sub_source: Optional[str] = Field(default=None, index=True)
    source_url: str = ""
    external_id: str = ""
    seen_at: datetime = Field(default_factory=utcnow)


class SyncRun(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    source_name: str = Field(index=True)
    company_id: Optional[int] = Field(default=None, foreign_key="company.id", ondelete="SET NULL")
    company_name: str = ""
    status: str = "ok"  # ok | partial | rate_limited | cooldown | error
    fetched: int = 0
    added: int = 0
    merged: int = 0
    filtered: int = 0
    expired: int = 0
    duration_ms: int = 0
    error: str = ""
    rejection_counts_json: str = "{}"
    page_logs_json: str = "{}"
    started_at: datetime = Field(default_factory=utcnow, index=True)


class RawIngestionEvent(SQLModel, table=True):
    """Bronze audit sample of filtered/rejected postings (14-day TTL) for precision/recall tuning."""
    id: Optional[int] = Field(default=None, primary_key=True)
    sync_run_id: Optional[int] = Field(default=None, foreign_key="syncrun.id", ondelete="SET NULL", index=True)
    source_name: str = Field(index=True)
    company_name: str = ""
    external_id: str = ""
    url: str = ""
    title_raw: str = ""
    location_raw: str = ""
    filter_reason: str = Field(index=True)
    match_snippet: str = Field(default="")
    fetched_at: datetime = Field(default_factory=utcnow, index=True)


class SavedQuery(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    provider: str = "serpapi_gjobs"  # serpapi_gjobs | serpapi_workday | jsearch
    query: str
    location: str = "Bengaluru, India"
    max_age_days: int = 14
    enabled: bool = True
    last_run_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utcnow)


class DomainCooldown(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    domain: str = Field(unique=True, index=True)
    cooldown_until: datetime
    last_status_code: int = 429
    reason: str = ""
    updated_at: datetime = Field(default_factory=utcnow)


class AppSetting(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value_json: str = "{}"
    updated_at: datetime = Field(default_factory=utcnow)


class CompanyCatalogEntry(SQLModel, table=True):
    """Unified DB-backed catalog for all non-watchlist company data.

    entry_type values:
      - 'gcc': verified Bengaluru GCC / enterprise tech center
      - 'established_product': verified established product / unicorn / public SaaS
      - 'service_hint': IT service / staffing / consulting blocklist hint
      - 'healthcare': Healthcare / Pharma / MedTech domain-badge name
      - 'team_domain': key -> value override (e.g. 'stripe' -> 'Fintech / Payments')
      - 'profile': key -> meta_json ({band, comp_tier, stacks})
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    entry_type: str = Field(index=True)
    key: str = Field(index=True)
    value: str = ""
    meta_json: str = "{}"
    is_active: bool = True
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class CompanyAlias(SQLModel, table=True):
    """DB-backed subsidiary / legal-name alias mapping (e.g. 'prime video' -> 'amazon')."""

    alias: str = Field(primary_key=True)
    canonical: str = Field(index=True)
    updated_at: datetime = Field(default_factory=utcnow)


class EmbeddingCache(SQLModel, table=True):
    """Cached normalized float32 API embeddings for job requirements and resume variants."""

    cache_key: str = Field(primary_key=True)
    entity_type: str = Field(index=True)  # "job_req" | "resume_variant"
    entity_id: int = Field(index=True)
    content_hash: str = Field(index=True)
    model: str = ""
    dims: int = 0
    vector_blob: bytes = b""
    updated_at: datetime = Field(default_factory=utcnow)


# --- Phase 2 Event-Driven Outbox & Idempotency Tables ---
class OutboxEvent(SQLModel, table=True):
    """Transactional outbox row written in the same SQLite transaction as domain changes."""

    __tablename__ = "outbox_events"

    id: Optional[int] = Field(default=None, primary_key=True)
    event_id: str = Field(unique=True, index=True)
    topic: str = Field(index=True)
    partition_key: str = ""
    payload_json: str
    status: str = Field(default="pending", index=True)  # pending | published | failed
    attempts: int = 0
    last_error: str = ""
    created_at: datetime = Field(default_factory=utcnow, index=True)
    published_at: Optional[datetime] = None


class ProcessedEvent(SQLModel, table=True):
    """Consumer-side deduplication ledger guaranteeing idempotent ingestion on redelivery."""

    __tablename__ = "processed_events"

    event_id: str = Field(primary_key=True)
    topic: str = Field(index=True)
    source_service: str = "python-core"
    processed_at: datetime = Field(default_factory=utcnow)
