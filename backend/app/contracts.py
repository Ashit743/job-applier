"""Versioned cross-language wire contracts shared by Python Core, Go Fetcher, and Kafka (v1)."""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

CONTRACT_VERSION = "1.0.0"

TargetType = Literal[
    "ats_board",
    "enterprise_portal",
    "sitemap_jsonld",
    "enrich_jd",
    "liveness_check",
    "probe_ats",
]

BatchStatus = Literal["ok", "not_modified", "cooldown", "rate_limited", "error"]
HealthStatus = Literal["started", "ok", "skipped", "cooldown", "rate_limited", "error", "completed"]
WorkMode = Literal["", "remote", "hybrid", "onsite", "unknown"]
PrimaryApplyKind = Literal["", "direct_ats", "board", "aggregator"]
LocationConfidence = Literal["", "exact", "review"]


class RawPosting(BaseModel):
    schema_version: str = CONTRACT_VERSION
    command_id: str = ""
    source_name: str
    sub_source: Optional[str] = None
    external_id: str = ""
    company_name: str
    title: str
    location: str = ""
    work_mode: WorkMode = "unknown"
    apply_url: str
    source_url: str = ""
    salary_text: str = ""
    jd_raw: str = ""
    ats_type: str = ""
    date_posted: Optional[datetime] = None
    valid_through: Optional[datetime] = None
    primary_apply_kind: PrimaryApplyKind = "direct_ats"
    location_confidence: LocationConfidence = ""


class FetchTarget(BaseModel):
    """Stateless command snapshot sent to a fetcher worker (zero SQLite access needed)."""

    schema_version: str = CONTRACT_VERSION
    command_id: str
    target_type: TargetType
    source_name: str
    company_name: str
    host: str
    url: str = ""
    slug: str = ""
    domain: str = ""
    max_pages: int = 16
    etag: str = ""
    last_modified: str = ""
    known_urls: list[str] = Field(default_factory=list)
    active_cooldowns: dict[str, str] = Field(default_factory=dict)
    eightfold_jitter_min_ms: int = 2500
    eightfold_jitter_max_ms: int = 4500


class FetchBatchRequest(BaseModel):
    schema_version: str = CONTRACT_VERSION
    command_id: str
    run_id: str
    targets: list[FetchTarget]


class FetchBatchResult(BaseModel):
    schema_version: str = CONTRACT_VERSION
    command_id: str
    run_id: str
    target_type: TargetType
    source_name: str
    company_name: str
    host: str
    status: BatchStatus
    postings: list[RawPosting] = Field(default_factory=list)
    raw_fetched: int = 0
    new_etag: str = ""
    new_last_modified: str = ""
    cooldown_code: Optional[int] = None
    cooldown_hours: int = 6
    duration_ms: int = 0
    error_type: str = ""
    error: str = ""


class FetchHealthEvent(BaseModel):
    schema_version: str = CONTRACT_VERSION
    event_id: str
    run_id: str
    command_id: str = ""
    stage: str
    host: str = ""
    label: str = ""
    status: HealthStatus
    fetched: int = 0
    duration_ms: int = 0
    message: str = ""
    occurred_at: datetime


CONTRACT_MODELS: tuple[type[BaseModel], ...] = (
    RawPosting,
    FetchTarget,
    FetchBatchRequest,
    FetchBatchResult,
    FetchHealthEvent,
)


def export_json_schemas(out_dir: Path) -> list[Path]:
    """Write Draft-2020-12 JSON Schema files for all v1 contracts so Go and Kafka share one truth."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for model in CONTRACT_MODELS:
        path = out_dir / f"{model.__name__}.schema.json"
        schema = model.model_json_schema()
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"https://rolesignal.local/contracts/v1/{model.__name__}.schema.json"
        path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        written.append(path)
    return written
