"""Regression coverage for RoleSignal audit P1/P2 remediations."""
from __future__ import annotations

import json
import os

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.database import engine, init_db
from app.main import app
from app.models import Application, Company, Job, Profile
from app.services.classifier import classify_company
from app.services.jd_enricher import try_enrich_single_job
from app.services.on_demand_sync import _run_code_filter_stage
from app.services.scoring import evaluate_location_match, is_bengaluru_location, is_go_role


def test_pytest_pins_python_fetch_backend() -> None:
    assert os.environ.get("FETCH_BACKEND") == "python"
    assert os.environ.get("KAFKA_BROKERS") == ""


def test_ibm_gcc_does_not_swallow_named_service_firms() -> None:
    init_db()
    with Session(engine) as session:
        prof = session.get(Profile, 1)
        assert classify_company(prof, company_name="IBM")[0] == "gcc"
        assert classify_company(prof, company_name="Sage")[0] == "gcc"
        assert classify_company(prof, company_name="IBM Consulting")[0] == "service"
        assert classify_company(prof, company_name="Infosys")[0] == "service"
        assert classify_company(prof, company_name="Infosys Consulting")[0] == "service"


def test_location_keywords_do_not_treat_india_or_remote_as_bengaluru() -> None:
    kws = ["Bengaluru", "Remote", "India"]
    assert evaluate_location_match("Hyderabad, India", "", kws) == (False, "rejected")
    assert evaluate_location_match("Bengaluru, India", "", kws) == (True, "exact")
    assert evaluate_location_match("Whitefield", "", kws) == (True, "exact")
    from app.services.app_config import PersonalConfig
    assert is_bengaluru_location("Electronic City") is True
    assert evaluate_location_match("India Remote", "", kws) == (True, "review")
    assert evaluate_location_match("India Remote", "", kws, cfg=PersonalConfig(allow_remote_india=False))[0] is False


def test_go_track_accepts_bare_go_engineering_titles() -> None:
    assert is_go_role("Software Engineer (Go)", "") is True
    assert is_go_role("Go Backend Engineer", "") is True
    assert is_go_role("Go to market specialist", "") is False
    assert is_go_role("Go-To-Market Engineer", "") is False
    assert is_go_role("Go Live Software Engineer", "") is False


def test_whitefield_foreign_location_is_not_bengaluru() -> None:
    assert is_bengaluru_location("Whitefield, Manchester, UK") is False
    assert is_bengaluru_location("Whitefield, Bengaluru, India") is True


def test_classifier_agency_jd_signals_beat_catalog_tiers() -> None:
    init_db()
    with Session(engine) as session:
        prof = session.get(Profile, 1)
        # Strong agency JD phrases must flag staffing/agency posts even when naming a GCC/product client.
        assert classify_company(prof, company_name="IBM", jd_raw="Hiring on behalf of our client for backend work.")[0] == "service"
        assert classify_company(prof, company_name="Sage", jd_raw="Employee will be on third-party payroll at client site.")[0] == "service"
        # Generic company-name tokens must NOT falsely trigger service classification without agency JD phrases.
        assert classify_company(prof, company_name="IBM", jd_raw="Join our core platform team in Bengaluru.")[0] == "gcc"
        assert classify_company(prof, company_name="Infosys Consulting", jd_raw="Enterprise delivery role.")[0] == "service"


def test_aggregators_broad_gcc_host_matching() -> None:
    from app.services.aggregators import _matches_gcc_host

    hosts = ("ibm.com", "akamai.com", "motorolasolutions.com")
    broad = {"ibm.com", "akamai.com", "motorolasolutions.com"}
    assert _matches_gcc_host("https://notibm.com/jobs/1", hosts, broad_roots=broad) is False
    assert _matches_gcc_host("https://ibm.com/marketing/cloud", hosts, broad_roots=broad) is False
    assert _matches_gcc_host("https://careers.ibm.com/job/1", hosts, broad_roots=broad) is True
    assert _matches_gcc_host("https://www.akamai.com/careers/job/42", hosts, broad_roots=broad) is True


def test_ats_sync_pending_review_respects_allow_remote_india_false() -> None:
    from app.services.app_config import PersonalConfig
    from app.services.ats_sync import _evaluate_sync_filters

    row = {"title": "Backend Engineer", "location": "India - Remote", "jd_raw": ""}
    ok_disabled, reason_disabled, conf_disabled = _evaluate_sync_filters(
        row,
        location_keywords=["Bengaluru"],
        title_keywords=["Backend Engineer"],
        allow_pending_review_loc=True,
        cfg=PersonalConfig(allow_remote_india=False),
    )
    assert (ok_disabled, reason_disabled, conf_disabled) == (False, "not_blr", "rejected")

    ok_enabled, _reason_enabled, conf_enabled = _evaluate_sync_filters(
        row,
        location_keywords=["Bengaluru"],
        title_keywords=["Backend Engineer"],
        allow_pending_review_loc=True,
        cfg=PersonalConfig(allow_remote_india=True),
    )
    assert ok_enabled is True
    assert conf_enabled in {"review", "review_pending"}


def test_company_slug_rejects_ssrf_payloads() -> None:
    init_db()
    with TestClient(app) as client:
        bad = client.post(
            "/api/companies",
            json={"name": "EvilRecruitee", "ats_type": "recruitee", "board_slug": "evil.com/"},
        )
        assert bad.status_code == 400
        ok = client.post(
            "/api/companies",
            json={"name": "GoodRecruitee", "ats_type": "recruitee", "board_slug": "good-co"},
        )
        assert ok.status_code == 201
        cid = ok.json()["id"]
        patched = client.patch(f"/api/companies/{cid}", json={"board_slug": "../internal"})
        assert patched.status_code == 400
        assert client.delete(f"/api/companies/{cid}").status_code == 204


def test_code_filter_keeps_discovered_job_with_application() -> None:
    init_db()
    with Session(engine) as session:
        prof = session.get(Profile, 1)
        orig_blocked = prof.blocked_companies_json if prof else None
        job = Job(
            company_name="SpamCo",
            title="Backend Engineer",
            location="Bengaluru, India",
            canonical_url="https://spamco.example/jobs/keep-app",
            apply_url="https://spamco.example/jobs/keep-app",
            dedup_hash="audit_keep_app",
            jd_raw="Build Node.js APIs in Bengaluru.",
            status="discovered",
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        session.add(Application(job_id=job.id))  # type: ignore[arg-type]
        if prof:
            blocked = json.loads(prof.blocked_companies_json or "[]")
            if "SpamCo" not in blocked:
                blocked.append("SpamCo")
                prof.blocked_companies_json = json.dumps(blocked)
                session.add(prof)
        session.commit()
        try:
            _run_code_filter_stage(session, session.get(Profile, 1))
            kept = session.get(Job, job.id)
            assert kept is not None
            assert kept.is_active is False
            assert session.exec(select(Application).where(Application.job_id == job.id)).first() is not None
        finally:
            prof_restore = session.get(Profile, 1)
            if prof_restore and orig_blocked is not None:
                prof_restore.blocked_companies_json = orig_blocked
                session.add(prof_restore)
            app_row = session.exec(select(Application).where(Application.job_id == job.id)).first()
            if app_row is not None:
                session.delete(app_row)
            kept_row = session.get(Job, job.id)
            if kept_row is not None:
                session.delete(kept_row)
            session.commit()


def test_enricher_404_does_not_deactivate_applied_job(monkeypatch) -> None:
    import httpx
    import app.services.jd_enricher as enr_mod

    monkeypatch.setattr(enr_mod, "ensure_public_http_url", lambda u: u)
    init_db()
    with Session(engine) as session:
        job = Job(
            company_name="AppliedCo",
            title="Backend Engineer II",
            location="Bengaluru, India",
            canonical_url="https://careers.appliedco.example/jobs/7",
            apply_url="https://careers.appliedco.example/jobs/7",
            dedup_hash="audit_applied_404",
            primary_apply_kind="direct_ats",
            jd_raw="Short snippet.",
            status="applied",
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        session.add(Application(job_id=job.id))  # type: ignore[arg-type]
        session.commit()

        def _handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(404, text="Not found", request=req)

        with httpx.Client(transport=httpx.MockTransport(_handler)) as mock_c:
            _enr, dead, src = try_enrich_single_job(session, job, session.get(Profile, 1), client_override=mock_c)
        session.refresh(job)
        assert dead is True and src == "jsonld"
        assert job.listing_closed is True
        assert job.is_active is True
        session.delete(session.exec(select(Application).where(Application.job_id == job.id)).one())
        session.delete(job)
        session.commit()


def test_unknown_kafka_company_does_not_mark_processed() -> None:
    from sqlalchemy.pool import StaticPool
    from sqlmodel import SQLModel, create_engine

    from app.contracts import FetchBatchResult
    from app.models import ProcessedEvent
    from app.services.kafka_consumer import KafkaResultProcessor
    from app.services.kafka_events import TOPIC_JOBS_DLQ, TOPIC_JOBS_RAW
    from app.services.task_manager import TaskManager

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(eng)
    payload = FetchBatchResult(
        command_id="cmd-unknown",
        run_id="run-unknown",
        target_type="ats_board",
        source_name="greenhouse",
        company_name="MissingKafkaCo",
        host="boards-api.greenhouse.io",
        status="ok",
        postings=[],
    )
    raw = payload.model_dump_json().encode("utf-8")

    # Without DLQ producer: returns False (withhold commit) and writes NO ProcessedEvent.
    proc_no_dlq = KafkaResultProcessor(session_factory=lambda: Session(eng))
    assert proc_no_dlq.handle_message(topic=TOPIC_JOBS_RAW, key="missing", value=raw) is False
    with Session(eng) as session:
        assert session.exec(select(ProcessedEvent)).all() == []

    # With DLQ producer + TaskManager: publishes DLQ envelope, commits offset (True),
    # increments barrier as error, and still writes NO ProcessedEvent.
    class _FakeDLQ:
        def __init__(self) -> None:
            self.messages: list[tuple[str, str, dict]] = []

        def publish(self, topic: str, key: str, value: bytes) -> None:
            self.messages.append((topic, key, json.loads(value.decode("utf-8"))))

    import time

    dlq = _FakeDLQ()
    tm = TaskManager()
    tm.start_task(kind="on_demand_sync", title="DLQ test", worker=lambda _ctx: time.sleep(0.5))
    try:
        tm.begin_kafka_run("run-unknown", expected=1)
        proc_dlq = KafkaResultProcessor(
            session_factory=lambda: Session(eng),
            dlq_producer=dlq,
            task_mgr=tm,
        )
        assert proc_dlq.handle_message(topic=TOPIC_JOBS_RAW, key="missing", value=raw) is True
        prog = tm.get_kafka_progress("run-unknown")
        assert prog["done"] == 1
        assert prog["stats"]["errors"] == 1
    finally:
        tm.request_cancel()

    assert len(dlq.messages) == 1
    assert dlq.messages[0][0] == TOPIC_JOBS_DLQ
    assert dlq.messages[0][1] == "missing"
    assert "unknown_company" in json.dumps(dlq.messages[0][2])
    with Session(eng) as session:
        assert session.exec(select(ProcessedEvent)).all() == []


def _wait_for_task(client: TestClient, timeout_s: float = 8.0) -> dict:
    import time

    deadline = time.monotonic() + timeout_s
    snap: dict = {}
    while time.monotonic() < deadline:
        snap = client.get("/api/sourcing/task/status").json()
        if snap.get("status") not in {"running", "idle"}:
            return snap
        time.sleep(0.05)
    raise AssertionError(f"task did not finish: {snap}")


def test_on_demand_sync_auto_chains_gemini_without_stage6_toggle(monkeypatch) -> None:
    import app.routers.sourcing as sourcing_mod

    calls: list[int] = []

    def _fake_events(*_args, **_kwargs):
        yield {"type": "complete", "summary": {"added": 1}}

    monkeypatch.setattr(sourcing_mod, "iter_on_demand_sync_events", _fake_events)
    monkeypatch.setattr(
        sourcing_mod,
        "trigger_background_gemini_verify",
        lambda limit=0: calls.append(limit) or None,
    )
    init_db()
    with TestClient(app) as client:
        client.post("/api/sourcing/task/clear")
        res = client.post(
            "/api/sourcing/task/start/on-demand-sync",
            json={"include_ai_verify": False, "ai_verify_limit": 12},
        )
        assert res.status_code == 202
        snap = _wait_for_task(client)
        assert snap.get("status") == "completed"
    assert calls == [12]


def test_gmail_and_resolve_use_configured_ai_verify_limit(monkeypatch) -> None:
    import app.routers.sourcing as sourcing_mod
    from app.services.app_config import set_setting
    from app.services import alert_resolver, gmail_sync

    calls: list[int] = []
    monkeypatch.setattr(
        sourcing_mod,
        "trigger_background_gemini_verify",
        lambda limit=0: calls.append(limit) or None,
    )
    monkeypatch.setattr(gmail_sync, "get_gmail_status", lambda _s: {"connected": True})
    monkeypatch.setattr(
        gmail_sync,
        "sync_gmail_alerts",
        lambda _s, _p: {
            "error": None,
            "label": "JobAlerts",
            "emails_checked": 1,
            "emails_skipped_dup": 0,
            "added": 1,
            "merged": 0,
            "fetched": 1,
            "filtered_out": 0,
            "resolved": {"upgraded_jobs_count": 0},
        },
    )
    monkeypatch.setattr(
        alert_resolver,
        "resolve_alert_jobs",
        lambda _s, _p, max_jobs=20, max_new_probes=12: {
            "checked_alerts": 1,
            "remaining_thin_alerts": 0,
            "upgraded_jobs_count": 1,
            "auto_added_boards": [],
            "probed_new_companies": 0,
            "probed_names": [],
            "skipped_service": 0,
            "upgraded_samples": [],
            "service_skipped_names": [],
            "unmatched_samples": [],
        },
    )
    init_db()
    from app.services.app_config import get_runtime_config

    with Session(engine) as session:
        orig_limit = int(get_runtime_config(session)["default_ai_verify_limit"])
        set_setting(session, "default_ai_verify_limit", 7)
    try:
        with TestClient(app) as client:
            client.post("/api/sourcing/task/clear")
            gmail = client.post("/api/sourcing/task/start/gmail-sync")
            assert gmail.status_code == 202
            assert _wait_for_task(client).get("status") == "completed"
            client.post("/api/sourcing/task/clear")
            resolve = client.post("/api/sourcing/task/start/resolve-alerts")
            assert resolve.status_code == 202
            assert _wait_for_task(client).get("status") == "completed"
        assert calls == [7, 7]
    finally:
        with Session(engine) as session:
            set_setting(session, "default_ai_verify_limit", orig_limit)
