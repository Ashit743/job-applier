"""Tests for referral_requested stage, Application.channel, quick-stub contacts, skip_reason, rescore guard, and outbox/processed pruning."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import SQLModel, Session, create_engine, select

from app import database as db_mod
from app.database import get_session
from app.main import app
from app.models import (
    Application,
    Company,
    Job,
    OutboxEvent,
    ProcessedEvent,
    Profile,
    RawIngestionEvent,
    TimelineEvent,
)
from app.services import on_demand_sync

_IST_TZ = timezone(timedelta(hours=5, minutes=30))


def _temp_engine(tmp_path: Path):
    eng = create_engine(
        f"sqlite:///{(tmp_path / 'referral_test.db').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    SQLModel.metadata.create_all(eng)
    return eng


def _client_for(eng) -> TestClient:
    def _override():
        with Session(eng) as s:
            yield s

    app.dependency_overrides[get_session] = _override
    return TestClient(app)


def test_referral_requested_lifecycle_and_default_followup(tmp_path: Path) -> None:
    eng = _temp_engine(tmp_path)
    with Session(eng) as s:
        s.add(Profile(id=1, years_experience=4, skills_json='["Node.js", "TypeScript"]'))
        s.commit()

    client = _client_for(eng)
    try:
        # 1. Create discovered job -> PATCH to referral_requested sets +3d 10:00 AM IST follow_up_at & keeps applied_at=None
        r = client.post(
            "/api/jobs",
            json={
                "company_name": "Stripe",
                "title": "Senior Backend Engineer",
                "url": "https://boards.greenhouse.io/stripe/jobs/1001",
                "location": "Bengaluru, India",
                "jd_raw": "Node.js TypeScript distributed systems.",
            },
        )
        assert r.status_code == 201
        j1_id = r.json()["id"]

        before_ist = datetime.now(timezone.utc).astimezone(_IST_TZ)
        p = client.patch(f"/api/jobs/{j1_id}", json={"status": "referral_requested"})
        assert p.status_code == 200
        body = p.json()
        assert body["status"] == "referral_requested"
        assert body["applied_at"] is None
        assert body["follow_up_at"] is not None

        fu_dt = datetime.fromisoformat(body["follow_up_at"].replace("Z", "+00:00"))
        if fu_dt.tzinfo is None:
            fu_dt = fu_dt.replace(tzinfo=timezone.utc)
        fu_ist = fu_dt.astimezone(_IST_TZ)
        expected_date = (before_ist + timedelta(days=3)).date()
        assert fu_ist.date() == expected_date
        assert (fu_ist.hour, fu_ist.minute) == (10, 0)

        det1 = client.get(f"/api/jobs/{j1_id}").json()
        assert any(ev["event_type"] == "referral_requested" for ev in det1["timeline"])

        # 2. Explicit future follow_up_at must NOT be overwritten on transition into referral_requested
        explicit_fu = (datetime.now(timezone.utc) + timedelta(days=10)).replace(microsecond=0)
        r2 = client.post(
            "/api/jobs",
            json={
                "company_name": "Datadog",
                "title": "Backend Engineer II",
                "url": "https://boards.greenhouse.io/datadog/jobs/1002",
                "location": "Bengaluru, India",
                "follow_up_at": explicit_fu.isoformat(),
            },
        )
        assert r2.status_code == 201
        j2_id = r2.json()["id"]
        p2 = client.patch(f"/api/jobs/{j2_id}", json={"status": "referral_requested"})
        assert p2.status_code == 200
        fu2 = datetime.fromisoformat(p2.json()["follow_up_at"].replace("Z", "+00:00"))
        if fu2.tzinfo is None:
            fu2 = fu2.replace(tzinfo=timezone.utc)
        assert abs((fu2 - explicit_fu).total_seconds()) < 2

        # 3. Direct creation with status="referral_requested" logs event & sets default follow_up_at & keeps applied_at=None
        r3 = client.post(
            "/api/jobs",
            json={
                "company_name": "Razorpay",
                "title": "SDE 2 Backend",
                "url": "https://boards.greenhouse.io/razorpay/jobs/1003",
                "location": "Bengaluru, India",
                "status": "referral_requested",
            },
        )
        assert r3.status_code == 201
        assert r3.json()["applied_at"] is None
        assert r3.json()["follow_up_at"] is not None
        j3_id = r3.json()["id"]
        det3 = client.get(f"/api/jobs/{j3_id}").json()
        assert any(ev["event_type"] == "referral_requested" for ev in det3["timeline"])

        # 4. Bulk status into referral_requested also sets default follow_up_at & logs referral_requested event
        r4 = client.post(
            "/api/jobs",
            json={
                "company_name": "Postman",
                "title": "Backend Engineer",
                "url": "https://boards.greenhouse.io/postman/jobs/1004",
                "location": "Bengaluru, India",
            },
        )
        assert r4.status_code == 201
        j4_id = r4.json()["id"]
        bs = client.post("/api/jobs/bulk-status", json={"job_ids": [j4_id], "status": "referral_requested"})
        assert bs.status_code == 200 and bs.json()["updated"] == 1
        det4 = client.get(f"/api/jobs/{j4_id}").json()
        assert det4["follow_up_at"] is not None
        assert det4["applied_at"] is None
        assert any(ev["event_type"] == "referral_requested" for ev in det4["timeline"])

        # 5. Transition referral_requested -> applied (No Reply -> Apply Anyway) preserves history & persists channel
        ap1 = client.put(
            f"/api/jobs/{j1_id}/application",
            json={
                "had_referral": False,
                "channel": "Direct ATS",
                "notes": "No reply after 3d",
                "mark_applied": True,
            },
        )
        assert ap1.status_code == 200
        assert ap1.json()["channel"] == "Direct ATS"
        assert ap1.json()["had_referral"] is False

        det1_after = client.get(f"/api/jobs/{j1_id}").json()
        assert det1_after["status"] == "applied"
        assert det1_after["applied_at"] is not None
        assert any(ev["event_type"] == "referral_requested" for ev in det1_after["timeline"])
        applied_evs1 = [ev for ev in det1_after["timeline"] if ev["event_type"] == "applied"]
        assert len(applied_evs1) == 1
        assert "Applied direct after no referral reply" in applied_evs1[0]["summary"]
        assert "Direct ATS" in applied_evs1[0]["summary"]

        # Omitting channel in follow-up PUT preserves existing channel; explicit "" clears it
        ap1_note = client.put(f"/api/jobs/{j1_id}/application", json={"notes": "Updated note"})
        assert ap1_note.status_code == 200
        assert ap1_note.json()["channel"] == "Direct ATS"
        ap1_clear = client.put(f"/api/jobs/{j1_id}/application", json={"channel": ""})
        assert ap1_clear.status_code == 200
        assert ap1_clear.json()["channel"] == ""

        # 6. Transition referral_requested -> applied (Got Referral) preserves history & persists Referral channel
        ap2 = client.put(
            f"/api/jobs/{j2_id}/application",
            json={
                "had_referral": True,
                "channel": "Referral",
                "confirmation_id": "DD-REF-9",
                "mark_applied": True,
            },
        )
        assert ap2.status_code == 200
        assert ap2.json()["channel"] == "Referral"
        assert ap2.json()["had_referral"] is True

        det2_after = client.get(f"/api/jobs/{j2_id}").json()
        assert det2_after["status"] == "applied"
        assert any(ev["event_type"] == "referral_requested" for ev in det2_after["timeline"])
        applied_evs2 = [ev for ev in det2_after["timeline"] if ev["event_type"] == "applied"]
        assert len(applied_evs2) == 1
        assert "Applied with referral" in applied_evs2[0]["summary"]

        # 7. Moving applied -> referral_requested with applied_at omitted clears applied_at
        p_back = client.patch(f"/api/jobs/{j2_id}", json={"status": "referral_requested"})
        assert p_back.status_code == 200
        assert p_back.json()["applied_at"] is None
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_analytics_referral_funnel_counts(tmp_path: Path) -> None:
    eng = _temp_engine(tmp_path)
    now = datetime.now(timezone.utc)
    with Session(eng) as s:
        j_wait_ok = Job(
            company_name="WaitOkCo",
            title="BE 1",
            canonical_url="https://e.test/r1",
            dedup_hash="r1",
            status="referral_requested",
            follow_up_at=now + timedelta(days=2),
        )
        j_wait_overdue = Job(
            company_name="WaitLateCo",
            title="BE 2",
            canonical_url="https://e.test/r2",
            dedup_hash="r2",
            status="referral_requested",
            follow_up_at=now - timedelta(hours=5),
        )
        j_got_ref = Job(
            company_name="GotRefCo",
            title="BE 3",
            canonical_url="https://e.test/r3",
            dedup_hash="r3",
            status="interview",
            applied_at=now - timedelta(days=4),
        )
        j_no_reply = Job(
            company_name="NoReplyCo",
            title="BE 4",
            canonical_url="https://e.test/r4",
            dedup_hash="r4",
            status="applied",
            applied_at=now - timedelta(days=2),
        )
        j_shortlisted = Job(
            company_name="ShortCo",
            title="BE 5",
            canonical_url="https://e.test/r5",
            dedup_hash="r5",
            status="shortlisted",
        )
        j_direct_no_ref_flow = Job(
            company_name="NeverAskedCo",
            title="BE 6",
            canonical_url="https://e.test/r6",
            dedup_hash="r6",
            status="applied",
            applied_at=now - timedelta(days=1),
        )
        s.add_all([j_wait_ok, j_wait_overdue, j_got_ref, j_no_reply, j_shortlisted, j_direct_no_ref_flow])
        s.commit()
        for row in (j_wait_ok, j_wait_overdue, j_got_ref, j_no_reply, j_direct_no_ref_flow):
            s.refresh(row)

        s.add_all([
            TimelineEvent(job_id=j_wait_ok.id, event_type="referral_requested", summary="Asked"),  # type: ignore[arg-type]
            TimelineEvent(job_id=j_got_ref.id, event_type="referral_requested", summary="Asked"),  # type: ignore[arg-type]
            TimelineEvent(job_id=j_no_reply.id, event_type="referral_requested", summary="Asked"),  # type: ignore[arg-type]
            Application(job_id=j_got_ref.id, had_referral=True, channel="Referral"),  # type: ignore[arg-type]
            Application(job_id=j_no_reply.id, had_referral=False, channel="Direct ATS"),  # type: ignore[arg-type]
            Application(job_id=j_direct_no_ref_flow.id, had_referral=False, channel="LinkedIn"),  # type: ignore[arg-type]
        ])
        s.commit()

    client = _client_for(eng)
    try:
        data = client.get("/api/analytics").json()
        assert data["by_status"]["referral_requested"] == 2
        assert data["funnel"]["shortlisted"] == 1
        assert data["funnel"]["referral_requested"] == 2
        assert data["funnel"]["applied"] == 3
        assert data["referral_funnel"] == {
            "asked_total": 4,
            "still_waiting": 2,
            "overdue_followups": 1,
            "got_referral_applied": 1,
            "no_reply_direct_applied": 1,
        }
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_quick_stub_contacts_and_skip_reason_persistence(tmp_path: Path) -> None:
    eng = _temp_engine(tmp_path)
    with Session(eng) as s:
        co = Company(name="Atlassian", ats_type="custom", board_slug="")
        job = Job(
            company_name="Stripe",
            title="Backend Engineer",
            canonical_url="https://e.test/skip1",
            dedup_hash="skip1",
            status="discovered",
        )
        s.add_all([co, job])
        s.commit()
        s.refresh(co)
        s.refresh(job)
        co_id, job_id = co.id, job.id

    client = _client_for(eng)
    try:
        # Quick stub by company_name only (omitted name defaults to LinkedIn Contact)
        c1 = client.post(
            "/api/contacts",
            json={
                "company_name": "Stripe",
                "linkedin_url": "https://www.linkedin.com/in/example-ref",
                "relationship_type": "referral",
            },
        )
        assert c1.status_code == 201
        assert c1.json()["name"] == "LinkedIn Contact"
        assert c1.json()["company_name"] == "Stripe"
        assert c1.json()["relationship_type"] == "referral"

        # Quick stub by company_id only (resolves company_name automatically)
        c2 = client.post("/api/contacts", json={"company_id": co_id, "relationship_type": "referral"})
        assert c2.status_code == 201
        assert c2.json()["company_name"] == "Atlassian"
        assert c2.json()["name"] == "LinkedIn Contact"

        # Quick stub by job_id only (resolves company_name from Job)
        c3 = client.post("/api/contacts", json={"job_id": job_id, "relationship_type": "referral"})
        assert c3.status_code == 201
        assert c3.json()["company_name"] == "Stripe"
        assert c3.json()["name"] == "LinkedIn Contact"

        # skip_reason persisted on skipped, updated while skipped, cleared when leaving skipped -> referral_requested
        s1 = client.patch(f"/api/jobs/{job_id}", json={"status": "skipped", "skip_reason": "yoe"})
        assert s1.status_code == 200 and s1.json()["skip_reason"] == "yoe"
        s2 = client.patch(f"/api/jobs/{job_id}", json={"status": "skipped", "skip_reason": "comp"})
        assert s2.status_code == 200 and s2.json()["skip_reason"] == "comp"
        s3 = client.patch(f"/api/jobs/{job_id}", json={"status": "referral_requested", "skip_reason": "comp"})
        assert s3.status_code == 200 and s3.json()["skip_reason"] == ""
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_rescore_all_profile_sanity_guard(tmp_path: Path) -> None:
    eng = _temp_engine(tmp_path)
    with Session(eng) as s:
        s.add(Profile(id=1, years_experience=None, skills_json='["Node.js"]'))
        s.add(
            Job(
                company_name="Acme",
                title="Backend Engineer",
                canonical_url="https://e.test/rs1",
                dedup_hash="rs1",
                location="Bengaluru",
                jd_raw="Node.js backend role",
            )
        )
        s.commit()

    client = _client_for(eng)
    try:
        bad = client.post("/api/jobs/rescore-all")
        assert bad.status_code == 200
        assert bad.json()["rescored"] == 1
        warnings = bad.json()["warnings"]
        assert len(warnings) == 2
        assert any("years_experience" in w for w in warnings)
        assert any("skill" in w.lower() for w in warnings)

        with Session(eng) as s:
            prof = s.get(Profile, 1)
            assert prof is not None
            prof.years_experience = 4.5
            prof.skills_json = '["Node.js", "TypeScript", "Python"]'
            s.add(prof)
            s.commit()

        good = client.post("/api/jobs/rescore-all")
        assert good.status_code == 200
        assert good.json()["warnings"] == []
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_prune_protects_referral_requested_and_prunes_outbox_processed(tmp_path: Path, monkeypatch) -> None:
    eng = _temp_engine(tmp_path)
    monkeypatch.setattr(on_demand_sync, "backup_sqlite_db", lambda keep=5: None)
    now = datetime.now(timezone.utc)

    with Session(eng) as s:
        s.add_all([
            Job(
                company_name="RefCo",
                title="Protected Referral Requested",
                canonical_url="https://e.test/pr1",
                dedup_hash="pr1",
                status="referral_requested",
                is_active=False,
                valid_through=now - timedelta(days=5),
                date_posted=now - timedelta(days=90),
            ),
            Job(
                company_name="OldDiscCo",
                title="Old Discovered",
                canonical_url="https://e.test/pr2",
                dedup_hash="pr2",
                status="discovered",
                is_active=True,
                date_posted=now - timedelta(days=60),
                discovered_at=now - timedelta(days=60),
            ),
            RawIngestionEvent(
                source_name="greenhouse",
                filter_reason="location",
                match_snippet="Rejected snippet sample",
                fetched_at=now - timedelta(days=10),
            ),
            OutboxEvent(
                event_id="ob-old-pub",
                topic="sync.requested",
                payload_json="{}",
                status="published",
                created_at=now - timedelta(days=10),
                published_at=now - timedelta(days=10),
            ),
            OutboxEvent(
                event_id="ob-recent-pub",
                topic="sync.requested",
                payload_json="{}",
                status="published",
                created_at=now - timedelta(days=2),
                published_at=now - timedelta(days=2),
            ),
            OutboxEvent(
                event_id="ob-old-pending",
                topic="sync.requested",
                payload_json="{}",
                status="pending",
                created_at=now - timedelta(days=10),
            ),
            ProcessedEvent(
                event_id="pe-old",
                topic="jobs.raw",
                processed_at=now - timedelta(days=20),
            ),
            ProcessedEvent(
                event_id="pe-recent",
                topic="jobs.raw",
                processed_at=now - timedelta(days=3),
            ),
        ])
        s.commit()

        summary = on_demand_sync.prune_stale_jobs(s, max_age_days=21)
        assert summary["deleted_total"] == 1
        assert summary["pruned_raw_events"] == 1
        assert summary["pruned_outbox_events"] == 1
        assert summary["pruned_processed_events"] == 1

        remaining_jobs = {j.title for j in s.exec(select(Job)).all()}
        assert remaining_jobs == {"Protected Referral Requested"}

        remaining_ob = {e.event_id for e in s.exec(select(OutboxEvent)).all()}
        assert remaining_ob == {"ob-recent-pub", "ob-old-pending"}

        remaining_pe = {e.event_id for e in s.exec(select(ProcessedEvent)).all()}
        assert remaining_pe == {"pe-recent"}

        # Also verify delegation when database.py exposes prune_published_outbox_events / prune_processed_events
        calls: list[tuple[str, int]] = []
        monkeypatch.setattr(
            db_mod,
            "prune_published_outbox_events",
            lambda _s, ttl_days=7: (calls.append(("outbox", ttl_days)) or 42),
            raising=False,
        )
        monkeypatch.setattr(
            db_mod,
            "prune_processed_events",
            lambda _s, ttl_days=14: (calls.append(("processed", ttl_days)) or 99),
            raising=False,
        )
        summary2 = on_demand_sync.prune_stale_jobs(s, max_age_days=21)
        assert calls == [("outbox", 7), ("processed", 14)]
        assert summary2["pruned_outbox_events"] == 42
        assert summary2["pruned_processed_events"] == 99
