"""Targeted unit & API tests for Backend Funnel, Analytics, Scoring & Data Hygiene.

All tests run strictly against isolated temporary SQLite databases (never touching
backend/data/job_applier.db) and never call Gemini or metered APIs.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import get_session
from app.main import app
from app.models import Application, Job, Profile, ResumeVariant, SyncRun
from app.routers import config as config_router
from app.services import company_intel, feedback, reranker


def _temp_engine(tmp_path: Path):
    db_file = tmp_path / "funnel_hygiene_test.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    return engine


def _override_client(engine):
    def _get_test_session():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = _get_test_session
    return TestClient(app)


def _make_profile(*, skills: list[str] | None = None, yoe: float = 4.5) -> Profile:
    return Profile(
        id=1,
        location="Bengaluru",
        years_experience=yoe,
        preferred_locations_json=json.dumps(["Bengaluru"]),
        target_roles_json=json.dumps(["Backend Engineer", "Software Engineer II"]),
        skills_json=json.dumps(skills or ["Node.js", "TypeScript", "Python", "FastAPI", "Redis", "AWS"]),
        blocked_companies_json=json.dumps(["Infosys"]),
        work_modes_json=json.dumps(["remote", "hybrid", "onsite"]),
        salary_min=2500000,
        salary_currency="INR",
    )


def test_analytics_callback_vs_rejection_rate_recommended_avg_and_enriched_count(tmp_path: Path) -> None:
    engine = _temp_engine(tmp_path)
    now = datetime.now(timezone.utc)
    full_jd = "Requirements:\n- Node.js TypeScript Redis PostgreSQL microservices.\n" + ("Detail " * 180)
    with Session(engine) as s:
        s.add_all([
            Job(company_name="A", title="BE 1", canonical_url="https://e.com/1", dedup_hash="h1", status="applied", match_score=80, applied_at=now - timedelta(days=1)),
            Job(company_name="B", title="BE 2", canonical_url="https://e.com/2", dedup_hash="h2", status="screening", match_score=80, applied_at=now - timedelta(days=2)),
            Job(company_name="C", title="BE 3", canonical_url="https://e.com/3", dedup_hash="h3", status="interview", match_score=85, applied_at=now - timedelta(days=3)),
            Job(company_name="D", title="BE 4", canonical_url="https://e.com/4", dedup_hash="h4", status="offer", match_score=90, applied_at=now - timedelta(days=4)),
            Job(company_name="E", title="BE 5", canonical_url="https://e.com/5", dedup_hash="h5", status="rejected", match_score=70, applied_at=now - timedelta(days=5)),
            # Recommended #1 with explicit acceptance_score=88 (preferred over match_score=60) + full JD
            Job(
                company_name="Rec1", title="Backend Engineer", canonical_url="https://e.com/r1", dedup_hash="hr1",
                status="discovered", company_type="gcc", match_score=60, jd_raw=full_jd,
                match_details_json=json.dumps({"acceptance_score": 88, "reasons": []}),
                enrichment_json=json.dumps({"jd_completeness": "full", "freshness_flag": "fresh_3d", "comp_tier": "tier1_35_plus"}),
            ),
            # Recommended #2 without acceptance_score (falls back to match_score=72) + AI verdict (>=300c, <1000c)
            Job(
                company_name="Rec2", title="Backend Engineer", canonical_url="https://e.com/r2", dedup_hash="hr2",
                status="discovered", company_type="established_product", match_score=72,
                jd_raw="Build scalable backend services using Node.js, TypeScript, Redis, and PostgreSQL. " * 5,
                match_details_json=json.dumps({"ai_verdict": {"is_true_match": True, "fit_score": 78}, "reasons": []}),
                enrichment_json=json.dumps({"jd_completeness": "short"}),
            ),
            # Bare stub with non-empty enrichment_json (must NOT count in enriched_count!)
            Job(
                company_name="StubCo", title="Backend Engineer", canonical_url="https://e.com/s1", dedup_hash="hs1",
                status="discovered", company_type="service", match_score=20, jd_raw="Tiny stub.",
                enrichment_json=json.dumps({"jd_completeness": "short", "freshness_flag": "undated", "comp_tier": "unverified"}),
            ),
        ])
        s.commit()

    client = _override_client(engine)
    try:
        resp = client.get("/api/analytics")
        assert resp.status_code == 200
        data = resp.json()

        assert data["applied_count"] == 5
        assert data["callback_count"] == 3
        assert data["rejected_count"] == 1
        assert data["responded_count"] == 3
        assert data["callback_rate"] == 60.0
        assert data["response_rate"] == 60.0
        assert data["rejection_rate"] == 20.0
        assert data["recommended_count"] == 2
        assert data["avg_match_score_recommended"] == 80.0  # (88 + 72) / 2
        assert data["data_health"]["full_jd_count"] == 1
        assert data["data_health"]["ai_verified_count"] == 1
        assert data["data_health"]["enriched_count"] == 2  # full JD + AI verified; bare stub excluded!
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_analytics_apply_window_and_resume_ab_unassigned_guard(tmp_path: Path) -> None:
    engine = _temp_engine(tmp_path)
    # 04:00 UTC == 09:30 IST
    t_930_ist = datetime(2026, 12, 1, 4, 0, tzinfo=timezone.utc)
    with Session(engine) as s:
        jobs = [
            Job(company_name="W9", title="BE", canonical_url="https://e.com/w9", dedup_hash="w9", status="screening"),
            Job(company_name="W10", title="BE", canonical_url="https://e.com/w10", dedup_hash="w10", status="rejected"),
            Job(company_name="W11", title="BE", canonical_url="https://e.com/w11", dedup_hash="w11", status="interview"),
            Job(company_name="WNull", title="BE", canonical_url="https://e.com/wn", dedup_hash="wn", status="applied"),
        ]
        s.add_all(jobs)
        s.commit()
        for j in jobs:
            s.refresh(j)

        s.add_all([
            Application(job_id=jobs[0].id, applied_hour_ist=9, resume_snapshot_name="Node v1", had_referral=True),
            Application(job_id=jobs[1].id, applied_hour_ist=10, resume_snapshot_name="", had_referral=False),
            Application(job_id=jobs[2].id, applied_hour_ist=11, resume_snapshot_name="Unassigned", had_referral=False),
            Application(job_id=jobs[3].id, applied_hour_ist=None, applied_at=t_930_ist, resume_snapshot_name="Node v1", had_referral=False),
        ])
        s.commit()

    client = _override_client(engine)
    try:
        oi = client.get("/api/analytics").json()["outcome_insights"]
        win = oi["by_apply_window"]
        assert set(win.keys()) == {"morning_9_11_ist", "other_hours"}
        # Hours 9, 10, and derived 09:30 IST => 3 in morning_9_11_ist; hour 11 => other_hours!
        assert win["morning_9_11_ist"]["applied"] == 3
        assert win["morning_9_11_ist"]["responded"] == 1  # rejected MUST NOT inflate responded!
        assert win["morning_9_11_ist"]["rejected"] == 1
        assert win["other_hours"]["applied"] == 1
        assert win["other_hours"]["responded"] == 1

        # Unassigned legacy rows separated from real variants
        assert list(oi["by_resume_variant"].keys()) == ["Node v1"]
        assert oi["by_resume_variant"]["Node v1"]["applied"] == 2
        assert oi["by_resume_variant"]["Node v1"]["responded"] == 1
        assert oi["unassigned_resume_applications"]["applied"] == 2
        assert oi["unassigned_resume_applications"]["responded"] == 1
        assert oi["unassigned_resume_applications"]["rejected"] == 1
        assert oi["resume_ab_summary"]["has_comparable_variants"] is False
        assert oi["resume_ab_summary"]["unassigned_applied"] == 2
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_analytics_due_follow_ups_overdue_upcoming_and_total(tmp_path: Path) -> None:
    engine = _temp_engine(tmp_path)
    now = datetime.now(timezone.utc)
    with Session(engine) as s:
        rows = []
        # 6 explicit overdue follow_ups
        for i in range(6):
            rows.append(Job(
                company_name=f"Ov{i}", title="BE", canonical_url=f"https://e.com/ov{i}", dedup_hash=f"ov{i}",
                status="applied", follow_up_at=now - timedelta(hours=i + 1),
            ))
        # 1 stale applied job (>7d, no follow_up_at) -> overdue
        rows.append(Job(
            company_name="Stale", title="BE", canonical_url="https://e.com/stale", dedup_hash="stale",
            status="applied", applied_at=now - timedelta(days=10), follow_up_at=None,
        ))
        # 6 upcoming follow_ups (0 < follow_up_at <= 3d)
        for i in range(6):
            rows.append(Job(
                company_name=f"Up{i}", title="BE", canonical_url=f"https://e.com/up{i}", dedup_hash=f"up{i}",
                status="applied", follow_up_at=now + timedelta(hours=12 + i),
            ))
        # Excluded: outside 3d window & rejected
        rows.append(Job(
            company_name="Later", title="BE", canonical_url="https://e.com/later", dedup_hash="later",
            status="applied", follow_up_at=now + timedelta(days=10),
        ))
        rows.append(Job(
            company_name="Rej", title="BE", canonical_url="https://e.com/rej", dedup_hash="rej",
            status="rejected", follow_up_at=now - timedelta(days=1),
        ))
        s.add_all(rows)
        s.commit()

    client = _override_client(engine)
    try:
        data = client.get("/api/analytics").json()
        assert data["overdue_follow_ups_count"] == 7
        assert data["upcoming_follow_ups_count"] == 6
        assert data["due_follow_ups_total"] == 13
        assert len(data["due_follow_ups"]) == 10
        assert len(data["due_follow_ups_items"]) == 10
        assert all(isinstance(it["is_overdue"], bool) for it in data["due_follow_ups_items"])
        assert sum(1 for it in data["due_follow_ups_items"] if it["is_overdue"]) == 7
        assert sum(1 for it in data["due_follow_ups_items"] if not it["is_overdue"]) == 3
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_analytics_source_scorecard_split_sort_and_warnings(tmp_path: Path) -> None:
    engine = _temp_engine(tmp_path)
    with Session(engine) as s:
        s.add_all([
            SyncRun(source_name="jibe_official", status="ok", fetched=1000, added=500),
            SyncRun(source_name="jsearch", status="ok", fetched=1000, added=400),
            SyncRun(source_name="greenhouse", status="ok", fetched=100, added=5),
            Job(company_name="GH1", title="BE", canonical_url="https://boards.greenhouse.io/gh/1", dedup_hash="gh1", source="ats_sync", ats_type="greenhouse", status="interview", is_active=True),
            Job(company_name="GH2", title="BE", canonical_url="https://boards.greenhouse.io/gh/2", dedup_hash="gh2", source="ats_sync", ats_type="greenhouse", status="applied", is_active=False),
            Job(company_name="LI", title="BE", canonical_url="https://www.linkedin.com/jobs/view/1", dedup_hash="li1", source="gmail_alert", sub_source="linkedin", ats_type="linkedin"),
            Job(company_name="NK", title="BE", canonical_url="https://www.naukri.com/job-listings-1", dedup_hash="nk1", source="gmail_alert", sub_source="naukri", ats_type="naukri"),
            Job(company_name="IN", title="BE", canonical_url="https://in.indeed.com/viewjob?jk=1", dedup_hash="in1", source="gmail_alert", sub_source=None, ats_type="indeed"),
            Job(company_name="JB", title="BE", canonical_url="https://jibe.example.com/1", dedup_hash="jb1", source="jibe_official", ats_type="custom"),
            Job(company_name="JS", title="BE", canonical_url="https://jsearch.example.com/1", dedup_hash="js1", source="jsearch", ats_type="custom"),
        ])
        s.commit()

    client = _override_client(engine)
    try:
        sc = client.get("/api/analytics").json()["source_scorecard"]
        assert "gmail_alert:linkedin" in sc
        assert "gmail_alert:naukri" in sc
        assert "gmail_alert:indeed" in sc
        assert sc["jibe_official"]["low_roi"] is True and sc["jibe_official"]["warning"]
        assert sc["jsearch"]["low_roi"] is True and sc["jsearch"]["warning"]
        assert sc["greenhouse"]["active_jobs"] == 1
        assert sc["greenhouse"]["inactive_jobs"] == 1
        assert sc["greenhouse"]["historical_jobs"] == 2
        assert sc["greenhouse"]["historical_added"] == 5

        keys = list(sc.keys())
        assert keys.index("greenhouse") < keys.index("jibe_official")
        assert keys.index("greenhouse") < keys.index("jsearch")

        facets = {f["key"]: f for f in client.get("/api/jobs/meta").json()["source_facets"]}
        assert facets["jibe_official"]["low_roi"] is True and facets["jibe_official"]["warning"]
        assert facets["jsearch"]["low_roi"] is True and facets["jsearch"]["warning"]
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_bulk_and_single_status_app_creation_skip_reason_and_days_to_response(tmp_path: Path) -> None:
    engine = _temp_engine(tmp_path)
    five_days_ago_utc = datetime.now(timezone.utc) - timedelta(days=5)
    three_days_ago_utc = datetime.now(timezone.utc) - timedelta(days=3)
    with Session(engine) as s:
        rv = ResumeVariant(name="Backend Default", role_focus="Backend", file_name="backend_default.pdf", is_default=True)
        j1 = Job(company_name="AppCo", title="BE 1", canonical_url="https://e.com/a1", dedup_hash="a1", source="greenhouse", status="skipped", skip_reason="stack")
        j2 = Job(company_name="SkipCo", title="BE 2", canonical_url="https://e.com/a2", dedup_hash="a2", source="lever", status="discovered")
        j3 = Job(company_name="RejCo", title="BE 3", canonical_url="https://e.com/a3", dedup_hash="a3", source="ashby", status="applied", applied_at=three_days_ago_utc)
        s.add_all([rv, j1, j2, j3])
        s.commit()
        for obj in (rv, j1, j2, j3):
            s.refresh(obj)
        rv_id, j1_id, j2_id, j3_id = rv.id, j1.id, j2.id, j3.id

    client = _override_client(engine)
    try:
        # Bulk move skipped -> applied creates Application with default resume & clears skip_reason
        r1 = client.post("/api/jobs/bulk-status", json={"job_ids": [j1_id], "status": "applied"})
        assert r1.status_code == 200 and r1.json()["updated"] == 1
        d1 = client.get(f"/api/jobs/{j1_id}").json()
        assert d1["skip_reason"] == ""
        assert d1["application"] is not None
        assert d1["application"]["resume_variant_id"] == rv_id
        assert d1["application"]["source_snapshot"] == "greenhouse"
        assert d1["application"]["applied_hour_ist"] is not None

        # Bulk skip persists skip_reason
        r2 = client.post("/api/jobs/bulk-status", json={"job_ids": [j2_id], "status": "skipped", "skip_reason": "yoe"})
        assert r2.status_code == 200 and r2.json()["updated"] == 1
        assert client.get(f"/api/jobs/{j2_id}").json()["skip_reason"] == "yoe"

        # Single PATCH leaving skipped clears skip_reason even if stale skip_reason is sent
        r2_back = client.patch(f"/api/jobs/{j2_id}", json={"status": "shortlisted", "skip_reason": "yoe"})
        assert r2_back.status_code == 200 and r2_back.json()["skip_reason"] == ""

        # Edit j1 applied_at to 5d ago, then PATCH applied -> screening computes days_to_response == 5
        with Session(engine) as s:
            row = s.get(Job, j1_id)
            app_row = s.exec(select(Application).where(Application.job_id == j1_id)).first()
            row.applied_at = five_days_ago_utc
            app_row.applied_at = five_days_ago_utc
            app_row.days_to_response = None
            s.add_all([row, app_row])
            s.commit()

        assert client.patch(f"/api/jobs/{j1_id}", json={"status": "screening"}).status_code == 200
        assert client.get(f"/api/jobs/{j1_id}").json()["application"]["days_to_response"] == 5

        # Subsequent transition screening -> interview must NOT overwrite days_to_response
        with Session(engine) as s:
            app_row = s.exec(select(Application).where(Application.job_id == j1_id)).first()
            app_row.applied_at = datetime.now(timezone.utc) - timedelta(days=30)
            s.add(app_row)
            s.commit()
        assert client.patch(f"/api/jobs/{j1_id}", json={"status": "interview"}).status_code == 200
        assert client.get(f"/api/jobs/{j1_id}").json()["application"]["days_to_response"] == 5

        # Bulk transition applied -> rejected computes days_to_response == 3
        r3 = client.post("/api/jobs/bulk-status", json={"job_ids": [j3_id], "status": "rejected"})
        assert r3.status_code == 200 and r3.json()["updated"] == 1
        assert client.get(f"/api/jobs/{j3_id}").json()["application"]["days_to_response"] == 3
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_near_duplicate_stub_collapsing_by_canonical_company_and_norm_title() -> None:
    full_a = "Distributed platform role building backend APIs " * 20
    full_b = "Payments ledger service owning reconciliation workflows " * 20
    jobs = [
        {"id": 1, "company_name": "Acme Corp.", "title": "Backend Engineer II - Job ID: 1234", "jd_raw": "Short stub 1.", "jd_fingerprint": "", "status": "discovered", "match_score": 50},
        {"id": 2, "company_name": "Acme", "title": "Backend Engineer II!", "jd_raw": "Different short stub 2.", "jd_fingerprint": "", "status": "shortlisted", "match_score": 60},
        # Full JDs with identical company & title must NOT collapse by title alone
        {"id": 3, "company_name": "Acme", "title": "Backend Engineer II", "jd_raw": full_a, "jd_fingerprint": "fp_a", "status": "discovered", "match_score": 70},
        {"id": 4, "company_name": "Acme", "title": "Backend Engineer II", "jd_raw": full_b, "jd_fingerprint": "fp_b", "status": "discovered", "match_score": 75},
        # Short stub with explicit jd_fingerprint must NOT collapse via stub-title rule
        {"id": 5, "company_name": "Acme", "title": "Backend Engineer II", "jd_raw": "Short with fp.", "jd_fingerprint": "explicit_fp", "status": "discovered", "match_score": 55},
        # Different company & different title must NOT collapse
        {"id": 6, "company_name": "OtherCo", "title": "Backend Engineer II", "jd_raw": "Short stub.", "jd_fingerprint": "", "status": "discovered", "match_score": 50},
        {"id": 7, "company_name": "Acme", "title": "Frontend Engineer II", "jd_raw": "Short stub.", "jd_fingerprint": "", "status": "discovered", "match_score": 50},
    ]
    dup_to_rep = company_intel.cluster_near_duplicates(jobs)
    assert dup_to_rep == {1: 2}


def test_profile_and_config_rescore_preserve_enrichment_bonus_and_args(tmp_path: Path) -> None:
    engine = _temp_engine(tmp_path)
    jd = "Requirements:\n- 4+ years Node.js TypeScript Fastify Redis AWS microservices.\n" + ("Scale " * 80)
    enr_payload = {"comp_tier": "tier1_35_plus", "est_25l_plus": True, "jd_completeness": "full", "custom_keep": "yes"}
    md_payload = {"embedding_sim": 0.80, "ai_verdict": {"is_true_match": True, "fit_score": 82}}
    with Session(engine) as s:
        s.add(_make_profile())
        s.add(Job(
            company_name="BonusCo", title="Backend Engineer", location="Bengaluru", work_mode="hybrid",
            canonical_url="https://e.com/b1", dedup_hash="b1", jd_raw=jd,
            company_type="established_product", primary_apply_kind="direct_ats",
            enrichment_json=json.dumps(enr_payload),
            match_details_json=json.dumps(md_payload),
        ))
        s.commit()

    client = _override_client(engine)
    try:
        prof_body = {
            "location": "Bengaluru",
            "years_experience": 4.5,
            "preferred_locations": ["Bengaluru"],
            "target_roles": ["Backend Engineer", "Software Engineer II"],
            "skills": ["Node.js", "TypeScript", "Python", "FastAPI", "Redis", "AWS"],
            "blocked_companies": ["Infosys"],
            "work_modes": ["remote", "hybrid", "onsite"],
            "salary_min": 2500000,
            "salary_currency": "INR",
        }
        assert client.put("/api/profile", json=prof_body).status_code == 200

        with Session(engine) as s:
            job = s.exec(select(Job)).first()
            enr_after = json.loads(job.enrichment_json)
            md_after = json.loads(job.match_details_json)
            assert enr_after == enr_payload
            assert md_after["comp_tier"] == "tier1_35_plus"
            assert md_after["embedding_sim"] == 0.8
            assert md_after["ai_verdict"]["fit_score"] == 82
            assert any("₹25L" in r for r in md_after["acceptance_reasons"])

            config_router._reclassify_and_rescore(s)
            s.refresh(job)
            enr_after_cfg = json.loads(job.enrichment_json)
            md_after_cfg = json.loads(job.match_details_json)
            assert enr_after_cfg == enr_payload
            assert md_after_cfg["comp_tier"] == "tier1_35_plus"
            assert md_after_cfg["embedding_sim"] == 0.8
            assert any("₹25L" in r for r in md_after_cfg["acceptance_reasons"])
    finally:
        app.dependency_overrides.pop(get_session, None)


def test_feedback_protects_profile_skills_json(tmp_path: Path) -> None:
    engine = _temp_engine(tmp_path)
    with Session(engine) as s:
        prof = _make_profile(skills=["Node.js", "Temporal"])
        s.add(prof)
        s.add_all([
            Job(company_name="S1", title="Temporal & Blockchain Engineer", canonical_url="https://e.com/f1", dedup_hash="f1", status="skipped", skip_reason="stack"),
            Job(company_name="S2", title="Senior Temporal Blockchain Dev", canonical_url="https://e.com/f2", dedup_hash="f2", status="skipped", skip_reason="stack"),
        ])
        s.commit()

        _co_w, kw_w = feedback.compute_feedback_profile(s)
        assert kw_w.get("temporal", 0) == 0
        assert kw_w.get("blockchain", 0) <= -2.0

        forced_kw = Counter({"temporal": -5.0, "blockchain": -5.0})
        adj_protected, _ = feedback.feedback_adjustment(
            "Acme", "Temporal Engineer", Counter(), forced_kw, profile_skills=prof.skills_json
        )
        adj_unprotected, _ = feedback.feedback_adjustment(
            "Acme", "Blockchain Engineer", Counter(), forced_kw, profile_skills=prof.skills_json
        )
        assert adj_protected == 0
        assert adj_unprotected < 0


def test_reranker_target_separation_frozen_timestamps_and_gate(tmp_path: Path) -> None:
    posted = datetime(2026, 1, 1, tzinfo=timezone.utc)
    decided = datetime(2026, 1, 3, tzinfo=timezone.utc)
    rej_job = Job(
        id=1, company_name="Acme", title="BE", canonical_url="https://e.com/rr1", dedup_hash="rr1",
        status="rejected", date_posted=posted, applied_at=decided, updated_at=decided,
    )
    app_job = Job(
        id=2, company_name="Acme", title="BE", canonical_url="https://e.com/rr2", dedup_hash="rr2",
        status="applied", date_posted=posted, applied_at=decided, updated_at=decided,
    )
    int_job = Job(
        id=3, company_name="Acme", title="BE", canonical_url="https://e.com/rr3", dedup_hash="rr3",
        status="interview", date_posted=posted, applied_at=decided, updated_at=decided,
    )

    assert reranker.classify_callback_label(rej_job, set()) == 0
    assert reranker.classify_apply_label(rej_job, set()) == 1
    assert reranker._classify_decision_label(rej_job, set()) == (0, False)
    assert reranker._classify_decision_label(rej_job, set(), target="apply_preference") == (1, False)
    assert reranker.classify_callback_label(app_job, set()) is None
    assert reranker.classify_callback_label(int_job, set()) == 1

    # Frozen decision-time timestamps prevent utcnow() leakage
    with patch.object(reranker, "utcnow", return_value=datetime(2026, 2, 1, tzinfo=timezone.utc)):
        f_early = reranker.extract_features(rej_job)
    with patch.object(reranker, "utcnow", return_value=datetime(2027, 2, 1, tzinfo=timezone.utc)):
        f_late = reranker.extract_features(rej_job)
    assert f_early == f_late

    # Gate stays ready=False even when raw counts exceed thresholds
    engine = _temp_engine(tmp_path)
    with Session(engine) as s:
        bulk = []
        for i in range(130):
            bulk.append(Job(company_name="C", title="BE", canonical_url=f"https://e.com/sk{i}", dedup_hash=f"sk{i}", status="skipped"))
        for i in range(15):
            bulk.append(Job(company_name="C", title="BE", canonical_url=f"https://e.com/iv{i}", dedup_hash=f"iv{i}", status="interview", applied_at=decided))
        for i in range(15):
            bulk.append(Job(company_name="C", title="BE", canonical_url=f"https://e.com/rj{i}", dedup_hash=f"rj{i}", status="rejected", applied_at=decided))
        s.add_all(bulk)
        s.commit()

        st = reranker.get_reranker_status(s)
        assert st["decision_count"] == 160
        assert st["callback_positive_count"] == 15
        assert st["callback_negative_count"] == 15
        assert st["ready"] is False
        assert st["gate_reason"] == "frozen_target_separation"

        res = reranker.train_reranker(s, force_dry_run=False)
        assert res["trained"] is False and res["saved"] is False and res["reason"] == "frozen_target_separation"
