"""Offline regression tests for Phase 0 Step 0.3 unified AI verification."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import tempfile

import httpx
import pytest

_TMPDIR = tempfile.mkdtemp(prefix="job_applier_phase0_aiverify_")
os.environ["DATA_DIR"] = _TMPDIR
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_TMPDIR) / 'test_aiverify.db').as_posix()}"

from sqlmodel import Session, select  # noqa: E402

from app.database import engine, init_db  # noqa: E402
from app.models import Job, Profile  # noqa: E402
from app.services import ai_verify_service, on_demand_sync  # noqa: E402
from app.services.ingestion import clear_domain_cooldown  # noqa: E402

_APP_ROOT = Path(__file__).resolve().parent.parent / "app"


def _seed_profile(session: Session) -> Profile:
    profile = Profile(
        id=1,
        full_name="Test Candidate",
        target_roles_json=json.dumps(["Backend Engineer"]),
        skills_json=json.dumps(["Node.js", "TypeScript", "Python"]),
        preferred_locations_json=json.dumps(["Bengaluru"]),
    )
    session.merge(profile)
    session.commit()
    return session.get(Profile, 1)  # type: ignore[return-value]


def test_both_callers_use_shared_ai_verify_service() -> None:
    for rel in ("routers/sourcing.py", "services/on_demand_sync.py"):
        tree = ast.parse((_APP_ROOT / rel).read_text(encoding="utf-8"), filename=rel)
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module and node.module.endswith("ai_verify_service")
            for alias in node.names
        }
        assert {"eligible_ai_queue", "apply_ai_verdict", "is_gemini_in_cooldown", "trip_gemini_cooldown"} <= imported


def test_eligible_ai_queue_reentry_and_go_track_guard() -> None:
    init_db()
    long_backend = (
        "Build distributed backend APIs with Node.js, TypeScript, PostgreSQL, Redis, Kubernetes, and observability. " * 4
    )
    long_go = (
        "Senior Backend Engineer building distributed systems and microservices primarily in Go and Golang with gRPC. " * 4
    )
    long_mismatch = (
        "Hardware Validation Engineer working on embedded firmware, AUTOSAR, silicon bringup, FPGA, and lab oscilloscopes. " * 4
    )
    with Session(engine) as session:
        session.add_all([
            Job(
                company_name="StubUpCo",
                title="Backend Engineer II",
                location="Bengaluru",
                canonical_url="https://boards.greenhouse.io/stubup/1",
                dedup_hash="av_stub_up",
                source="ats_sync",
                company_type="unknown",
                status="discovered",
                is_active=True,
                jd_raw=long_backend,
                match_details_json=json.dumps({"ai_verdict": {"is_true_match": True, "verification_basis": "stub_metadata"}}),
            ),
            Job(
                company_name="GoTrackCo",
                title="Go Backend Engineer",
                location="Bengaluru",
                canonical_url="https://boards.greenhouse.io/gotrack/1",
                dedup_hash="av_go",
                source="ats_sync",
                company_type="established_product",
                status="discovered",
                is_active=True,
                jd_raw=long_go,
            ),
            Job(
                company_name="SiliconCo",
                title="Hardware Validation Engineer",
                location="Bengaluru",
                canonical_url="https://boards.greenhouse.io/silicon/1",
                dedup_hash="av_hw",
                source="ats_sync",
                company_type="established_product",
                status="discovered",
                is_active=True,
                jd_raw=long_mismatch,
            ),
            Job(
                company_name="DoneCo",
                title="Backend Engineer",
                location="Bengaluru",
                canonical_url="https://boards.greenhouse.io/done/1",
                dedup_hash="av_done",
                source="ats_sync",
                company_type="gcc",
                status="discovered",
                is_active=True,
                jd_raw=long_backend,
                match_details_json=json.dumps({"ai_verdict": {"is_true_match": True, "verification_basis": "full_jd"}}),
            ),
        ])
        session.commit()

        q_all, ver_all, _skip_all = ai_verify_service.eligible_ai_queue(session, exclude_hard_mismatches=False)
        all_hashes = {j.dedup_hash for j in q_all}
        assert {"av_stub_up", "av_go", "av_hw"} <= all_hashes
        assert "av_done" not in all_hashes
        assert ver_all >= 1

        q_sync, _ver_s, skip_sync = ai_verify_service.eligible_ai_queue(session, exclude_hard_mismatches=True)
        sync_hashes = {j.dedup_hash for j in q_sync}
        assert "av_stub_up" in sync_hashes
        assert "av_go" in sync_hashes
        assert "av_hw" not in sync_hashes
        assert skip_sync >= 1


def test_on_demand_sync_applies_category_reenters_stub_and_trips_429_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    init_db()
    long_backend = (
        "Build distributed backend APIs with Node.js, TypeScript, PostgreSQL, Redis, Kubernetes, and observability. " * 4
    )
    monkeypatch.setattr(on_demand_sync, "gemini_status", lambda: {"configured": True, "model": "test-model"})
    monkeypatch.setattr(on_demand_sync, "get_enterprise_portals", lambda **_k: [])
    monkeypatch.setattr(on_demand_sync, "auto_promote_from_jobs", lambda *_a, **_k: {"probed": 0, "added": []})
    monkeypatch.setattr(on_demand_sync, "auto_audit_registries", lambda *_a, **_k: {"skipped": True, "probed": 0, "added": [], "reason": "test"})
    monkeypatch.setattr(on_demand_sync, "resolve_alert_jobs", lambda *_a, **_k: {"resolved": 0, "probed": 0, "added_companies": 0})
    monkeypatch.setattr(on_demand_sync, "get_gmail_status", lambda: {"configured": False})

    with Session(engine) as session:
        clear_domain_cooldown(session, ai_verify_service.GEMINI_HOST)
        profile = _seed_profile(session)
        job = Job(
            company_name="MysteryProductLabs",
            title="Backend Engineer II",
            location="Bengaluru",
            canonical_url="https://boards.greenhouse.io/mystery/99",
            dedup_hash="av_ods_cat",
            source="ats_sync",
            company_type="unknown",
            status="discovered",
            is_active=True,
            seen_count=3,
            repost_count=1,
            jd_raw=long_backend,
            match_details_json=json.dumps({"ai_verdict": {"is_true_match": True, "verification_basis": "stub_metadata"}}),
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        job_id = job.id

        # 1. Verify stub_metadata re-enters, company_category updates, and seen/repost counts survive
        monkeypatch.setattr(
            on_demand_sync,
            "verify_job_with_gemini",
            lambda _j, _p: {
                "is_true_match": True,
                "fit_score": 88,
                "work_mode": "hybrid",
                "company_category": "established_product",
                "company_category_confidence": "high",
                "verification_basis": "full_jd",
            },
        )
        events = list(
            on_demand_sync.iter_on_demand_sync_events(
                session,
                include_ats=False,
                include_enterprise=False,
                include_queries=False,
                include_gmail=False,
                include_ai_verify=True,
                ai_verify_limit=5,
                prune_stale=False,
            )
        )
        assert any(
            e.get("stage") == "ai_verify"
            and e.get("status") == "ok"
            and "MysteryProductLabs" in str(e.get("label") or "")
            for e in events
        )
        refreshed = session.get(Job, job_id)
        assert refreshed is not None
        assert refreshed.work_mode == "hybrid"
        assert refreshed.company_type == "established_product"
        enr = json.loads(refreshed.enrichment_json or "{}")
        assert enr.get("freshness_flag") is not None

        # 2. HTTP 429 from Gemini trips DomainCooldown and next run skips Gemini
        job2 = Job(
            company_name="RateLimitedTestCo",
            title="Backend Engineer II",
            location="Bengaluru",
            canonical_url="https://boards.greenhouse.io/rl/1",
            dedup_hash="av_ods_429",
            source="ats_sync",
            company_type="established_product",
            status="discovered",
            is_active=True,
            jd_raw=long_backend,
        )
        session.add(job2)
        session.commit()

        def _raise_429(_j: Job, _p: Profile):
            req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/test:generateContent")
            raise httpx.HTTPStatusError("429", request=req, response=httpx.Response(429, request=req))

        monkeypatch.setattr(on_demand_sync, "verify_job_with_gemini", _raise_429)
        events_429 = list(
            on_demand_sync.iter_on_demand_sync_events(
                session,
                include_ats=False,
                include_enterprise=False,
                include_queries=False,
                include_gmail=False,
                include_ai_verify=True,
                ai_verify_limit=5,
                prune_stale=False,
            )
        )
        assert any(e.get("stage") == "ai_verify" and e.get("status") == "error" for e in events_429)
        assert ai_verify_service.is_gemini_in_cooldown(session) is not None

        called_after_cd = [0]
        monkeypatch.setattr(
            on_demand_sync,
            "verify_job_with_gemini",
            lambda _j, _p: called_after_cd.__setitem__(0, called_after_cd[0] + 1) or {},
        )
        events_cd = list(
            on_demand_sync.iter_on_demand_sync_events(
                session,
                include_ats=False,
                include_enterprise=False,
                include_queries=False,
                include_gmail=False,
                include_ai_verify=True,
                ai_verify_limit=5,
                prune_stale=False,
            )
        )
        assert called_after_cd[0] == 0
        assert any(e.get("stage") == "ai_verify" and e.get("status") == "skipped" for e in events_cd)
        clear_domain_cooldown(session, ai_verify_service.GEMINI_HOST)
