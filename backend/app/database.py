from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import threading
from sqlalchemy import delete, event, func, text
from sqlmodel import Session, SQLModel, create_engine

from .config import DATABASE_URL, ensure_data_dirs

ensure_data_dirs()

# Shared re-entrant write lock keeping SQLite WAL effectively single-writer across
# background Kafka ingestion, sync stages, rescore-all, and bulk-apply.
DB_WRITE_LOCK = threading.RLock()

connect_args = {"check_same_thread": False, "timeout": 15} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, echo=False, connect_args=connect_args)

if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=15000")
        cursor.close()


_JOB_V2_COLUMNS = [
    ("date_posted", "DATETIME"),
    ("valid_through", "DATETIME"),
    ("last_seen_at", "DATETIME"),
    ("is_active", "BOOLEAN DEFAULT 1"),
    ("company_type", "TEXT DEFAULT 'unknown'"),
    ("company_type_reason", "TEXT DEFAULT ''"),
    ("primary_apply_kind", "TEXT DEFAULT 'board'"),
    ("enrichment_json", "TEXT DEFAULT '{}'"),
    ("first_seen_at", "DATETIME"),
    ("seen_count", "INTEGER DEFAULT 1"),
    ("repost_count", "INTEGER DEFAULT 0"),
    ("closed_at", "DATETIME"),
    ("jd_fingerprint", "TEXT DEFAULT ''"),
    ("sub_source", "TEXT"),
    ("last_seen_in_feed_at", "DATETIME"),
    ("missed_sync_count", "INTEGER DEFAULT 0"),
    ("listing_closed", "BOOLEAN DEFAULT 0"),
]

_JOBSOURCE_V6_COLUMNS = [
    ("sub_source", "TEXT"),
]

_JOB_V6_COLUMNS = [
    ("skip_reason", "TEXT DEFAULT ''"),
]

_COMPANY_V5_COLUMNS = [
    ("last_job_seen_at", "DATETIME"),
    ("roles_matched_ever", "INTEGER DEFAULT 0"),
    ("board_health", "TEXT DEFAULT 'new'"),
    ("avg_response_days", "REAL"),
    ("funding_stage", "TEXT DEFAULT ''"),
    ("consecutive_empty_syncs", "INTEGER DEFAULT 0"),
    ("domain_tag", "TEXT DEFAULT ''"),
    ("last_http_status", "INTEGER"),
    ("last_sync_error", "TEXT DEFAULT ''"),
    ("last_sync_at", "DATETIME"),
    ("sync_cadence", "TEXT DEFAULT 'daily'"),
]

_APPLICATION_V5_COLUMNS = [
    ("applied_hour_ist", "INTEGER"),
    ("had_referral", "BOOLEAN DEFAULT 0"),
    ("source_snapshot", "TEXT DEFAULT ''"),
    ("days_to_response", "INTEGER"),
]

_APPLICATION_V7_COLUMNS = [
    ("channel", "TEXT DEFAULT ''"),
]

_RAW_EVENT_V7_COLUMNS = [
    ("match_snippet", "TEXT DEFAULT ''"),
]

_SYNCRUN_V5_COLUMNS = [
    ("rejection_counts_json", "TEXT DEFAULT '{}'"),
    ("page_logs_json", "TEXT DEFAULT '{}'"),
]


def _add_missing_columns(conn, table: str, cols: list[tuple[str, str]]) -> None:
    existing = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()}
    if not existing:
        return
    for col_name, col_def in cols:
        if col_name not in existing:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}"))


def _backfill_gmail_sub_sources(conn) -> None:
    """Idempotently backfill sub_source for existing gmail_alert rows in job and jobsource."""
    plat_sql = (
        "CASE "
        "WHEN lower(coalesce(ats_type,'')) IN ('indeed','linkedin','naukri','instahyre','wellfound','cutshort') THEN lower(ats_type) "
        "WHEN lower(coalesce(canonical_url,'')) LIKE '%indeed.%' THEN 'indeed' "
        "WHEN lower(coalesce(canonical_url,'')) LIKE '%linkedin.%' THEN 'linkedin' "
        "WHEN lower(coalesce(canonical_url,'')) LIKE '%naukri.%' THEN 'naukri' "
        "WHEN lower(coalesce(canonical_url,'')) LIKE '%instahyre.%' THEN 'instahyre' "
        "WHEN lower(coalesce(canonical_url,'')) LIKE '%wellfound.%' THEN 'wellfound' "
        "WHEN lower(coalesce(canonical_url,'')) LIKE '%cutshort.%' THEN 'cutshort' "
        "ELSE NULL END"
    )
    conn.execute(text(
        f"UPDATE job SET sub_source = {plat_sql} WHERE source = 'gmail_alert' AND (sub_source IS NULL OR sub_source = '')"
    ))
    conn.execute(text(
        "UPDATE jobsource SET sub_source = ("
        "CASE "
        "WHEN lower(coalesce(source_url,'')) LIKE '%indeed.%' THEN 'indeed' "
        "WHEN lower(coalesce(source_url,'')) LIKE '%linkedin.%' THEN 'linkedin' "
        "WHEN lower(coalesce(source_url,'')) LIKE '%naukri.%' THEN 'naukri' "
        "WHEN lower(coalesce(source_url,'')) LIKE '%instahyre.%' THEN 'instahyre' "
        "WHEN lower(coalesce(source_url,'')) LIKE '%wellfound.%' THEN 'wellfound' "
        "WHEN lower(coalesce(source_url,'')) LIKE '%cutshort.%' THEN 'cutshort' "
        "ELSE NULL END"
        ") WHERE source_name = 'gmail_alert' AND (sub_source IS NULL OR sub_source = '')"
    ))


def _migrate_sqlite_columns() -> None:
    """Safely add new columns across job, jobsource, company, application, and syncrun without losing data."""
    if not DATABASE_URL.startswith("sqlite"):
        return
    with engine.begin() as conn:
        _add_missing_columns(conn, "job", _JOB_V2_COLUMNS)
        _add_missing_columns(conn, "job", _JOB_V6_COLUMNS)
        _add_missing_columns(conn, "jobsource", _JOBSOURCE_V6_COLUMNS)
        _add_missing_columns(conn, "company", _COMPANY_V5_COLUMNS)
        _add_missing_columns(conn, "application", _APPLICATION_V5_COLUMNS)
        _add_missing_columns(conn, "application", _APPLICATION_V7_COLUMNS)
        _add_missing_columns(conn, "rawingestionevent", _RAW_EVENT_V7_COLUMNS)
        _add_missing_columns(conn, "syncrun", _SYNCRUN_V5_COLUMNS)
        _backfill_gmail_sub_sources(conn)


_SQLITE_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_job_company_id ON job(company_id)",
    "CREATE INDEX IF NOT EXISTS idx_job_is_active ON job(is_active)",
    "CREATE INDEX IF NOT EXISTS idx_job_company_type ON job(company_type)",
    "CREATE INDEX IF NOT EXISTS idx_job_date_posted ON job(date_posted)",
    "CREATE INDEX IF NOT EXISTS idx_job_jd_fingerprint ON job(jd_fingerprint)",
    "CREATE INDEX IF NOT EXISTS idx_job_sub_source ON job(sub_source)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_catalog_type_key ON companycatalogentry(entry_type, key)",
    "CREATE INDEX IF NOT EXISTS idx_embedding_type_id ON embeddingcache(entity_type, entity_id)",
    "CREATE INDEX IF NOT EXISTS idx_application_job_id ON application(job_id)",
    "CREATE INDEX IF NOT EXISTS idx_application_resume_variant_id ON application(resume_variant_id)",
    "CREATE INDEX IF NOT EXISTS idx_syncrun_status_started ON syncrun(status, started_at)",
    "CREATE INDEX IF NOT EXISTS idx_syncrun_company_id ON syncrun(company_id)",
    "CREATE INDEX IF NOT EXISTS idx_outbox_status_created ON outbox_events(status, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_processed_at ON processed_events(processed_at)",
]


def _ensure_sqlite_indexes() -> None:
    if not DATABASE_URL.startswith("sqlite"):
        return
    with engine.begin() as conn:
        for stmt in _SQLITE_INDEXES:
            conn.execute(text(stmt))


def checkpoint_sqlite_wal() -> bool:
    """Flush SQLite WAL frames into the main DB file (useful before backups, shutdown, or git commits)."""
    if not DATABASE_URL.startswith("sqlite"):
        return False
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
        return True
    except Exception:
        return False


def backup_sqlite_db(*, keep: int = 5) -> str | None:
    """Create a WAL-safe rolling backup before destructive prune runs."""
    if not DATABASE_URL.startswith("sqlite:///"):
        return None
    db_path = Path(DATABASE_URL.replace("sqlite:///", "", 1))
    if not db_path.exists():
        return None
    checkpoint_sqlite_wal()
    backup_dir = db_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dest = backup_dir / f"{db_path.stem}_{ts}.db"
    src_con = sqlite3.connect(str(db_path), timeout=15)
    dst_con = sqlite3.connect(str(dest), timeout=15)
    try:
        src_con.backup(dst_con)
    finally:
        dst_con.close()
        src_con.close()
    backups = sorted(backup_dir.glob(f"{db_path.stem}_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[max(1, keep) :]:
        for target in (old, Path(f"{old}-wal"), Path(f"{old}-shm")):
            try:
                if target.exists():
                    target.unlink()
            except OSError:
                pass
    # Clean any stray orphaned backup sidecars whose matching .db file no longer exists
    for sidecar in list(backup_dir.glob(f"{db_path.stem}_*.db-wal")) + list(backup_dir.glob(f"{db_path.stem}_*.db-shm")):
        parent_db = backup_dir / sidecar.name.rsplit("-", 1)[0]
        if not parent_db.exists():
            try:
                sidecar.unlink()
            except OSError:
                pass
    return str(dest)


def prune_published_outbox_events(session: Session, ttl_days: int = 7, *, commit: bool = True) -> int:
    """Delete published outbox_events rows older than ttl_days (never touches pending/failed)."""
    from .models import OutboxEvent, utcnow

    cutoff = utcnow() - timedelta(days=max(1, int(ttl_days)))
    stmt = delete(OutboxEvent).where(
        OutboxEvent.status == "published",
        func.coalesce(OutboxEvent.published_at, OutboxEvent.created_at) < cutoff,
    )
    res = session.exec(stmt)  # type: ignore[call-overload]
    count = int(res.rowcount or 0)
    if count:
        if commit:
            session.commit()
        else:
            session.flush()
    return count


def prune_processed_events(session: Session, ttl_days: int = 14, *, commit: bool = True) -> int:
    """Delete processed_events idempotency rows older than ttl_days."""
    from .models import ProcessedEvent, utcnow

    cutoff = utcnow() - timedelta(days=max(1, int(ttl_days)))
    stmt = delete(ProcessedEvent).where(ProcessedEvent.processed_at < cutoff)
    res = session.exec(stmt)  # type: ignore[call-overload]
    count = int(res.rowcount or 0)
    if count:
        if commit:
            session.commit()
        else:
            session.flush()
    return count


def init_db() -> None:
    ensure_data_dirs()
    from . import models  # noqa: F401
    from .services.company_catalog import refresh_company_catalog_cache, seed_company_catalog

    SQLModel.metadata.create_all(engine)
    _migrate_sqlite_columns()
    _ensure_sqlite_indexes()
    with Session(engine) as session:
        seed_company_catalog(session)
        refresh_company_catalog_cache(session)


def get_session() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session
