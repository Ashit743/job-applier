from contextlib import asynccontextmanager
import logging
import os
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlmodel import Session

from .config import ALLOWED_ORIGINS, CHROME_EXTENSION_ORIGIN_REGEX
from .database import checkpoint_sqlite_wal, engine, get_session, init_db
from .routers import analytics, applications, companies, config, contacts, jobs, profile, sourcing
from .seed import ensure_baseline_rows, load_demo_data
from .services.aggregators import ensure_default_saved_queries
from .services.alert_resolver import passive_register_ats_board
from .services.app_config import sync_runtime_overrides
from .services.gmail_sync import warmup_gmail_session
from .services.ingestion import register_post_ingest_ats_hook
from .services.sync_dispatcher import get_fetch_backend

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    register_post_ingest_ats_hook(passive_register_ats_board)
    with Session(engine) as session:
        ensure_baseline_rows(session)
        ensure_default_saved_queries(session)
        sync_runtime_overrides(session)
        warmup_gmail_session(session)
    kafka_consumer = None
    if get_fetch_backend() == "go_kafka":
        brokers = os.getenv("KAFKA_BROKERS", "").strip()
        if brokers:
            from .services.kafka_consumer import ConfluentKafkaResultConsumer

            kafka_consumer = ConfluentKafkaResultConsumer(brokers=brokers)
            kafka_consumer.start()
            app.state.kafka_consumer = kafka_consumer
        else:
            logger.warning("FETCH_BACKEND=go_kafka but KAFKA_BROKERS is empty; Kafka result consumer not started.")
    try:
        yield
    finally:
        if kafka_consumer is not None:
            kafka_consumer.stop()
        checkpoint_sqlite_wal()


app = FastAPI(
    title="RoleSignal API",
    version="0.3.0",
    description="Local-first Job Tracker, Multi-Source Aggregator, ATS Sync, Resume/Answer Vault, and Tailoring API.",
    lifespan=lifespan,
)

_cors_kwargs: dict[str, object] = {
    "allow_origins": ALLOWED_ORIGINS,
    "allow_credentials": True,
    "allow_methods": ["*"],
    "allow_headers": ["*"],
}
if CHROME_EXTENSION_ORIGIN_REGEX:
    _cors_kwargs["allow_origin_regex"] = CHROME_EXTENSION_ORIGIN_REGEX

app.add_middleware(CORSMiddleware, **_cors_kwargs)

app.include_router(profile.router)
app.include_router(companies.router)
app.include_router(jobs.router)
app.include_router(applications.router)
app.include_router(contacts.router)
app.include_router(analytics.router)
app.include_router(sourcing.router)
app.include_router(config.router)


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "version": "0.3.0"}


from .models import Company, Contact, Job
from sqlmodel import select


@app.post("/api/seed-demo")
def seed_demo(session: Session = Depends(get_session)) -> dict[str, int]:
    return load_demo_data(session)


@app.delete("/api/demo-data")
def clear_demo_data(session: Session = Depends(get_session)) -> dict[str, int]:
    demo_jobs = session.exec(select(Job).where(Job.source == "demo")).all()
    for j in demo_jobs:
        session.delete(j)
    demo_companies = session.exec(select(Company).where(Company.name.contains("(Sample)"))).all()  # type: ignore[attr-defined]
    for c in demo_companies:
        session.delete(c)
    demo_contacts = session.exec(select(Contact).where(Contact.name.contains("(Sample)"))).all()  # type: ignore[attr-defined]
    for ct in demo_contacts:
        session.delete(ct)
    session.commit()
    return {
        "deleted_jobs": len(demo_jobs),
        "deleted_companies": len(demo_companies),
        "deleted_contacts": len(demo_contacts),
    }
