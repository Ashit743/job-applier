from pathlib import Path
import os
import tempfile

# Use an isolated temporary directory for tests so we never touch user data
_TMPDIR = tempfile.mkdtemp(prefix="job_applier_test_")
os.environ["DATA_DIR"] = _TMPDIR
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_TMPDIR) / 'test.db').as_posix()}"
# Keep tests offline/deterministic even when developer .env contains live API keys
os.environ["GEMINI_API_KEY"] = ""
os.environ["LLM_API_KEY"] = ""
os.environ["LLM_PROVIDER"] = ""

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.services.ats import canonicalize_url, compute_dedup_hash, detect_ats_type  # noqa: E402


def test_ats_detection_all_target_platforms() -> None:
    assert detect_ats_type("https://boards.greenhouse.io/acme/jobs/123") == "greenhouse"
    assert detect_ats_type("https://jobs.lever.co/acme/abc-123") == "lever"
    assert detect_ats_type("https://jobs.ashbyhq.com/linear/xyz") == "ashby"
    assert detect_ats_type("https://jobs.smartrecruiters.com/SWIGGY/12345") == "smartrecruiters"
    assert detect_ats_type("https://apply.workable.com/acme/j/ABCD1234/") == "workable"
    assert detect_ats_type("https://acme.recruitee.com/o/backend-engineer") == "recruitee"
    assert detect_ats_type("https://acme.wd5.myworkdayjobs.com/en-US/careers/job/123") == "workday"
    assert detect_ats_type("https://careers-acme.icims.com/jobs/1234/job") == "icims"
    assert detect_ats_type("https://www.linkedin.com/jobs/view/987654321/") == "linkedin"
    assert detect_ats_type("https://in.indeed.com/viewjob?jk=abcdef") == "indeed"
    assert detect_ats_type("https://www.instahyre.com/job-12345-backend-dev/") == "instahyre"
    assert detect_ats_type("https://www.naukri.com/job-listings-backend-engineer-123") == "naukri"
    assert detect_ats_type("https://wellfound.com/jobs/12345-backend-engineer") == "wellfound"
    assert detect_ats_type("https://cutshort.io/job/backend-node-bangalore-xyz") == "cutshort"
    assert detect_ats_type("https://careers.example.com/role") == "custom"


def test_canonicalize_url_strips_tracking() -> None:
    raw = "https://www.greenhouse.io/acme/jobs/42/?utm_source=linkedin&gh_src=abc&keep=1#frag"
    assert canonicalize_url(raw) == "https://greenhouse.io/acme/jobs/42?keep=1"
    assert compute_dedup_hash("Acme Corp.", "Backend Engineer", "Bengaluru") == compute_dedup_hash(
        "acme corp", "Backend Engineer!", "bengaluru"
    )


def test_short_blocked_company_uses_word_boundary() -> None:
    from app.models import Profile
    from app.services.scoring import score_job
    import json

    profile = Profile(
        id=1,
        target_roles_json=json.dumps(["Backend Engineer"]),
        skills_json=json.dumps(["Node.js"]),
        blocked_companies_json=json.dumps(["EY", "TCS"]),
    )
    score_ok, details_ok = score_job(
        profile, company_name="SurveyMonkey", title="Backend Engineer", location="Bangalore", work_mode="onsite", jd_raw="Node.js"
    )
    assert details_ok["blocked"] is False
    assert score_ok > 0

    score_blk, details_blk = score_job(
        profile, company_name="EY GDS", title="Backend Engineer", location="Bangalore", work_mode="onsite", jd_raw="Node.js"
    )
    assert details_blk["blocked"] is True
    assert score_blk == 0


def test_full_api_lifecycle() -> None:
    with TestClient(app) as client:
        # Health
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        # Update profile
        prof = {
            "full_name": "Test Candidate",
            "email": "candidate@example.com",
            "target_roles": ["Backend Engineer"],
            "skills": ["Python", "FastAPI", "PostgreSQL"],
            "preferred_locations": ["Bengaluru", "Remote"],
            "work_modes": ["remote", "hybrid"],
            "blocked_companies": ["SpamCo"],
        }
        r = client.put("/api/profile", json=prof)
        assert r.status_code == 200
        assert r.json()["full_name"] == "Test Candidate"

        # Create resume variant + upload file
        rv = client.post("/api/resumes", json={"name": "Backend v1", "role_focus": "Backend", "is_default": True})
        assert rv.status_code == 201
        rv_id = rv.json()["id"]
        up = client.post(
            f"/api/resumes/{rv_id}/upload",
            files={"file": ("resume.pdf", b"%PDF-1.4 fake pdf bytes", "application/pdf")},
        )
        assert up.status_code == 200
        assert up.json()["has_file"] is True

        # Reject invalid extension
        bad_up = client.post(
            f"/api/resumes/{rv_id}/upload",
            files={"file": ("evil.exe", b"nope", "application/octet-stream")},
        )
        assert bad_up.status_code == 400

        # Create job
        job_resp = client.post(
            "/api/jobs",
            json={
                "company_name": "Acme",
                "title": "Backend Engineer",
                "url": "https://boards.greenhouse.io/acme/jobs/101?utm_source=test",
                "location": "Bengaluru (Remote)",
                "jd_raw": "We use Python, FastAPI, and PostgreSQL daily.",
            },
        )
        assert job_resp.status_code == 201
        job = job_resp.json()
        job_id = job["id"]
        assert job["ats_type"] == "greenhouse"
        assert job["match_score"] >= 90
        assert "utm_source" not in job["canonical_url"]

        # Duplicate detection (tracking-param variant)
        dup = client.post(
            "/api/jobs",
            json={
                "company_name": "Acme",
                "title": "Backend Engineer",
                "url": "https://boards.greenhouse.io/acme/jobs/101?gh_src=xyz",
                "location": "Bengaluru (Remote)",
            },
        )
        assert dup.status_code == 409

        # Blocked company gets score 0
        blocked = client.post(
            "/api/jobs",
            json={
                "company_name": "SpamCo Inc",
                "title": "Backend Engineer",
                "url": "https://www.instahyre.com/job-999-spamco/",
                "location": "Remote",
            },
        )
        assert blocked.status_code == 201
        assert blocked.json()["match_score"] == 0
        assert blocked.json()["match_details"]["blocked"] is True
        assert blocked.json()["ats_type"] == "instahyre"

        # Save application snapshot & mark applied
        app_resp = client.put(
            f"/api/jobs/{job_id}/application",
            json={
                "resume_variant_id": rv_id,
                "cover_letter": "Excited to apply!",
                "submitted_qa": [{"question": "Notice period?", "answer": "30 days"}],
                "confirmation_id": "GH-101",
                "mark_applied": True,
            },
        )
        assert app_resp.status_code == 200
        assert app_resp.json()["has_resume_snapshot"] is True

        # Detail includes application + timeline
        detail = client.get(f"/api/jobs/{job_id}").json()
        assert detail["status"] == "applied"
        assert detail["application"]["confirmation_id"] == "GH-101"
        assert len(detail["timeline"]) >= 2

        # Snapshot download works
        snap_dl = client.get(f"/api/jobs/{job_id}/application/resume")
        assert snap_dl.status_code == 200
        assert snap_dl.content.startswith(b"%PDF")

        # Analytics reflects applied count
        stats = client.get("/api/analytics").json()
        assert stats["total_jobs"] >= 2
        assert stats["applied_count"] >= 1

        # Autofill payload includes profile, default resume, and instahyre
        af = client.get("/api/autofill-payload").json()
        assert af["profile"]["email"] == "candidate@example.com"
        assert "instahyre" in af["supported_platforms"]

        # CSV export works
        csv_resp = client.get("/api/jobs/export/csv")
        assert csv_resp.status_code == 200
        assert "Backend Engineer" in csv_resp.text

        # Non-public ATS sync returns graceful guidance instead of error crash
        wd = client.post(
            "/api/companies",
            json={"name": "WorkdayCo", "ats_type": "workday", "careers_url": "https://x.wd5.myworkdayjobs.com/y"},
        )
        assert wd.status_code == 201
        sync_res = client.post(f"/api/companies/{wd.json()['id']}/sync")
        assert sync_res.status_code == 200
        assert sync_res.json()["error"] is not None

        # Phase 2: Job alert email importer
        alert_html = """
        <p><a href="https://www.linkedin.com/comm/jobs/view/555111222?trackingId=abc">Backend Engineer at AcmePay</a></p>
        <p><a href="https://www.naukri.com/job-listings-nodejs-engineer-bangalore-999">Node.js Engineer - FinStack</a></p>
        <p><a href="https://www.linkedin.com/comm/feed/">Feed Link Should Ignore</a></p>
        <p><a href="https://example.com/unsubscribe">Unsubscribe</a></p>
        """
        imp = client.post("/api/jobs/import-alert", json={"raw_content": alert_html})
        assert imp.status_code == 200
        imp_data = imp.json()
        assert imp_data["found_urls"] == 2
        assert imp_data["added"] == 2
        # Second import deduplicates cleanly
        imp2 = client.post("/api/jobs/import-alert", json={"raw_content": alert_html})
        assert imp2.json()["added"] == 0
        assert imp2.json()["skipped_duplicates"] == 2

        # Phase 2: Tailoring pack + printable resume HTML
        tailor = client.post(f"/api/jobs/{job_id}/tailor")
        assert tailor.status_code == 200
        tp = tailor.json()
        assert tp["mode"] == "template"
        assert "Backend Engineer" in tp["cover_letter"]
        html_res = client.get(f"/api/jobs/{job_id}/tailored-resume")
        assert html_res.status_code == 200
        assert "Print / Save as PDF" in html_res.text

        # Phase 2: AI status (scheduler removed in favor of manual On-Demand Sync)
        ai_st = client.get("/api/ai/status")
        assert ai_st.status_code == 200
        assert "configured" in ai_st.json()
        assert client.get("/api/scheduler/status").status_code == 404


def test_phase1_personal_config_and_multi_source_filtering() -> None:
    from app.database import engine, init_db
    from app.models import Job, JobSource, Profile
    from app.services.app_config import PersonalConfig, reset_personal_config
    from app.services.scoring import score_job
    from sqlmodel import Session

    init_db()
    with TestClient(app) as client:
        # 1. GET defaults & sections
        g = client.get("/api/config/personal")
        assert g.status_code == 200
        data = g.json()
        assert data["config"]["schema_version"] == 1
        assert data["config"]["hard_max_min_yoe"] == 7
        assert data["config"]["stretch_yoe"] == 6
        assert data["config"]["target_min_lpa"] == 25
        assert "yoe" in data["sections"]

        # 2. Invalid regex rejected cleanly (422)
        bad_cfg = dict(data["config"])
        bad_cfg["target_city_regex"] = "[unclosed"
        assert client.put("/api/config/personal", json=bad_cfg).status_code == 422

        # 3. Update & round-trip + rescore=true + backup export/import (no secrets)
        upd_cfg = dict(data["config"])
        upd_cfg["hard_max_min_yoe"] = 6
        upd_cfg["stretch_yoe"] = 5
        upd_cfg["target_min_lpa"] = 30
        upd_cfg["feedback_bound"] = 8
        put_r = client.put("/api/config/personal?rescore=true", json=upd_cfg)
        assert put_r.status_code == 200
        assert put_r.json()["config"]["hard_max_min_yoe"] == 6
        assert put_r.json()["config"]["target_min_lpa"] == 30

        bkp = client.get("/api/sourcing/backup")
        assert bkp.status_code == 200
        bkp_json = bkp.json()
        assert "personal_config_v1" in bkp_json
        assert bkp_json["personal_config_v1"]["hard_max_min_yoe"] == 6
        assert "SERPAPI_API_KEY" not in str(bkp_json)
        assert "GEMINI_API_KEY" not in str(bkp_json)

        # 4. Reset single section restores only yoe defaults
        rst = client.post("/api/config/personal/reset?section=yoe")
        assert rst.status_code == 200
        assert rst.json()["config"]["hard_max_min_yoe"] == 7
        assert rst.json()["config"]["target_min_lpa"] == 30  # untouched!

        # 5. Non-destructive backup import restores personal_config_v1
        imp = client.post("/api/sourcing/backup/import", json={"personal_config_v1": bkp_json["personal_config_v1"]})
        assert imp.status_code == 200
        assert imp.json()["personal_config_restored"] is True
        assert client.get("/api/config/personal").json()["config"]["hard_max_min_yoe"] == 6

        # Reset back to defaults so subsequent tests see clean defaults
        with Session(engine) as s:
            reset_personal_config(s)

        # 6. Injectable PersonalConfig in score_job (no monkeypatching!)
        prof = Profile(
            id=1,
            years_experience=4,
            skills_json='["Node.js", "TypeScript"]',
            target_roles_json='["Software Engineer II"]',
            preferred_locations_json='["Bengaluru"]',
            work_modes_json='["hybrid"]',
        )
        strict_cfg = PersonalConfig(hard_max_min_yoe=5, stretch_yoe=4, ai_mismatch_score_cap=12)
        loose_cfg = PersonalConfig(hard_max_min_yoe=8, stretch_yoe=7)
        jd_6y = "Requirements: 6+ years of experience with Node.js and TypeScript building scalable REST APIs."
        s_strict, d_strict = score_job(
            prof, company_name="Acme", title="Software Engineer II", location="Bengaluru", jd_raw=jd_6y, cfg=strict_cfg
        )
        s_loose, d_loose = score_job(
            prof, company_name="Acme", title="Software Engineer II", location="Bengaluru", jd_raw=jd_6y, cfg=loose_cfg
        )
        assert s_strict <= 32
        assert any("Hard mismatch" in r for r in d_strict["reasons"])
        assert s_loose > s_strict
        assert not any("Hard mismatch" in r for r in d_loose["reasons"])

        # 7. Multi-source filtering (repeated, comma-separated, backwards-compat source, gmail_alert:indeed, meta facets)
        created_ids: list[int] = []
        with Session(engine) as s:
            j_ind = Job(
                company_name="IndeedSrcCo",
                title="Backend Engineer Node",
                location="Bengaluru, India",
                canonical_url="https://in.indeed.com/viewjob?jk=p1test111",
                apply_url="https://in.indeed.com/viewjob?jk=p1test111",
                dedup_hash="p1_ind_hash_1",
                source="gmail_alert",
                ats_type="indeed",
                jd_raw="Node.js backend role",
            )
            j_ats = Job(
                company_name="AtsSrcCo",
                title="SDE 2 Backend",
                location="Bengaluru, India",
                canonical_url="https://boards.greenhouse.io/atssrcco/jobs/999001",
                apply_url="https://boards.greenhouse.io/atssrcco/jobs/999001",
                dedup_hash="p1_ats_hash_1",
                source="ats_sync",
                ats_type="greenhouse",
                jd_raw="Node.js backend role",
            )
            j_ph = Job(
                company_name="PhenomSrcCo",
                title="Software Engineer II",
                location="Bengaluru, India",
                canonical_url="https://careers.cisco.com/jobs/p1phenom1",
                apply_url="https://careers.cisco.com/jobs/p1phenom1",
                dedup_hash="p1_ph_hash_1",
                source="phenom_official",
                ats_type="workday",
                jd_raw="Python backend role",
            )
            s.add_all([j_ind, j_ats, j_ph])
            s.commit()
            for row in (j_ind, j_ats, j_ph):
                s.refresh(row)
                created_ids.append(row.id)  # type: ignore[arg-type]
            # Link j_ph also to JobSource gmail_alert (linkedin) to verify JobSource matching!
            s.add(JobSource(job_id=j_ph.id, source_name="phenom_official", source_url=j_ph.canonical_url))  # type: ignore[arg-type]
            s.commit()

        try:
            meta = client.get("/api/jobs/meta")
            assert meta.status_code == 200
            facet_keys = {f["key"] for f in meta.json()["source_facets"]}
            assert "gmail_alert:indeed" in facet_keys
            assert "ats_sync" in facet_keys
            assert "phenom_official" in facet_keys

            r_multi = client.get("/api/jobs?sources=gmail_alert:indeed&sources=phenom_official")
            assert r_multi.status_code == 200
            names = {j["company_name"] for j in r_multi.json()}
            assert "IndeedSrcCo" in names and "PhenomSrcCo" in names and "AtsSrcCo" not in names

            r_csv = client.get("/api/jobs?sources=ats_sync,gmail_alert:indeed")
            assert r_csv.status_code == 200
            names_csv = {j["company_name"] for j in r_csv.json()}
            assert "IndeedSrcCo" in names_csv and "AtsSrcCo" in names_csv and "PhenomSrcCo" not in names_csv

            r_legacy = client.get("/api/jobs?source=ats_sync")
            assert r_legacy.status_code == 200
            assert "AtsSrcCo" in {j["company_name"] for j in r_legacy.json()}
        finally:
            with Session(engine) as s:
                for jid in created_ids:
                    row = s.get(Job, jid)
                    if row:
                        s.delete(row)
                s.commit()


def test_phase4_sync_cadence_patch_and_location_rules() -> None:
    from app.services.app_config import PersonalConfig
    from app.services.scoring import evaluate_location_match

    # Location matcher handles Bengaluru variants + India Remote respecting PersonalConfig.allow_remote_india
    cfg_on = PersonalConfig(allow_remote_india=True)
    cfg_off = PersonalConfig(allow_remote_india=False)
    assert evaluate_location_match("Bengaluru, IN", "", cfg=cfg_on) == (True, "exact")
    assert evaluate_location_match("India, Bengaluru (Hybrid)", "", cfg=cfg_on) == (True, "exact")
    assert evaluate_location_match("IN - Bangalore", "", cfg=cfg_on) == (True, "exact")
    assert evaluate_location_match("India Remote", "", cfg=cfg_on) == (True, "review")
    assert evaluate_location_match("Remote - India", "", cfg=cfg_on) == (True, "review")
    assert evaluate_location_match("India Remote", "", cfg=cfg_off) == (False, "rejected")
    # Default cfg=None uses PersonalConfig default (allow_remote_india=True), matching Go location.go
    assert evaluate_location_match("India - Remote", "Remote across India.") == (True, "review")
    assert evaluate_location_match("Pune, Remote - India", "", cfg=cfg_on) == (False, "rejected")

    # PATCH /api/companies/{id} updates sync_cadence and rejects invalid values
    with TestClient(app) as client:
        cr = client.post("/api/companies", json={"name": "CadenceTestCo", "ats_type": "greenhouse", "board_slug": "cadencetest", "sync_cadence": "daily"})
        assert cr.status_code == 201 and cr.json()["sync_cadence"] == "daily"
        cid = cr.json()["id"]
        try:
            up = client.patch(f"/api/companies/{cid}", json={"sync_cadence": "weekly"})
            assert up.status_code == 200 and up.json()["sync_cadence"] == "weekly"
            bad = client.patch(f"/api/companies/{cid}", json={"sync_cadence": "hourly"})
            assert bad.status_code == 422
            lst = client.get("/api/companies").json()
            assert next(c for c in lst if c["id"] == cid)["sync_cadence"] == "weekly"
        finally:
            assert client.delete(f"/api/companies/{cid}").status_code == 204


def test_exclude_rejected_from_best_chance_query() -> None:
    with TestClient(app) as client:
        r_rej = client.post("/api/jobs", json={
            "company_name": "RejFilterCo",
            "title": "Backend Engineer II",
            "url": "https://example.com/rej-filter/1",
            "location": "Bengaluru, India",
            "jd_raw": "Node.js TypeScript PostgreSQL Redis.",
            "status": "rejected",
        })
        assert r_rej.status_code == 201
        jid = r_rej.json()["id"]
        try:
            default_res = client.get("/api/jobs?sort=acceptability_desc").json()
            assert any(j["id"] == jid for j in default_res)

            filtered_res = client.get("/api/jobs?sort=acceptability_desc&exclude_rejected=true").json()
            assert not any(j["id"] == jid for j in filtered_res)

            explicit_res = client.get("/api/jobs?status=rejected&exclude_rejected=true").json()
            assert any(j["id"] == jid for j in explicit_res)
        finally:
            assert client.delete(f"/api/jobs/{jid}").status_code == 204


def test_lean_jobs_list_and_sync_runs_offset() -> None:
    with TestClient(app) as client:
        jd = "Node.js TypeScript Fastify PostgreSQL Redis " * 20
        r = client.post("/api/jobs", json={
            "company_name": "LeanListCo",
            "title": "Backend Engineer II",
            "url": "https://example.com/lean-list/1",
            "location": "Bengaluru, India",
            "jd_raw": jd,
        })
        assert r.status_code == 201
        jid = r.json()["id"]
        try:
            full_list = client.get("/api/jobs").json()
            full_item = next(j for j in full_list if j["id"] == jid)
            assert len(full_item["jd_raw"]) == len(jd.strip())
            assert full_item["jd_len"] == len(jd.strip())

            lean_list = client.get("/api/jobs?include_jd=false").json()
            lean_item = next(j for j in lean_list if j["id"] == jid)
            assert lean_item["jd_raw"] == ""
            assert lean_item["jd_len"] == len(jd.strip())

            detail = client.get(f"/api/jobs/{jid}").json()
            assert len(detail["jd_raw"]) == len(jd.strip())

            sr_all = client.get("/api/sourcing/sync-runs?limit=5&offset=0").json()
            sr_off = client.get("/api/sourcing/sync-runs?limit=2&offset=1").json()
            if len(sr_all) >= 3:
                assert [x["id"] for x in sr_off] == [x["id"] for x in sr_all[1:3]]
        finally:
            assert client.delete(f"/api/jobs/{jid}").status_code == 204


def test_sprint123_api_active_defaults_cooldowns_parity_enrich_and_csv() -> None:
    from datetime import timedelta
    from sqlmodel import Session
    from app.database import engine
    from app.models import DomainCooldown, Job, utcnow
    from app.routers.jobs import _safe_csv_cell

    # CSV formula injection hardening incl. leading whitespace + control chars
    assert _safe_csv_cell("  =SUM(A1)").startswith("'")
    assert _safe_csv_cell("\t@cmd").startswith("'")
    assert _safe_csv_cell("\r+1").startswith("'")
    assert _safe_csv_cell(" -foo").startswith("'")
    assert _safe_csv_cell("Normal Title") == "Normal Title"

    with TestClient(app) as client:
        # Enrich missing job -> 404
        assert client.post("/api/jobs/999999999/enrich").status_code == 404

        r_inact = client.post("/api/jobs", json={
            "company_name": "InactiveGuardCo",
            "title": "Backend Engineer II",
            "url": "https://example.com/inactive-guard/1",
            "location": "Bengaluru, India",
            "jd_raw": "Node.js TypeScript Fastify Redis PostgreSQL " * 12,
        })
        r_star = client.post("/api/jobs", json={
            "company_name": "ParityStarCo",
            "title": "Backend Engineer II",
            "url": "https://example.com/parity-star/1",
            "location": "Bengaluru, India",
            "jd_raw": "Node.js TypeScript Fastify Redis PostgreSQL " * 12,
            "status": "shortlisted",
        })
        r_disc = client.post("/api/jobs", json={
            "company_name": "ParityStarCo",
            "title": "Software Engineer II Backend",
            "url": "https://www.linkedin.com/jobs/view/9999990001",
            "location": "Bengaluru, India",
            "jd_raw": "Short snippet.",
            "status": "discovered",
        })
        assert r_inact.status_code == 201 and r_star.status_code == 201 and r_disc.status_code == 201
        inact_id, star_id, disc_id = r_inact.json()["id"], r_star.json()["id"], r_disc.json()["id"]
        exp_dom = "expired-uat-test.example"
        act_dom = "active-uat-test.example"
        with Session(engine) as s:
            row = s.get(Job, inact_id)
            assert row is not None
            row.is_active = False
            s.add(row)
            s.add(DomainCooldown(domain=exp_dom, cooldown_until=utcnow() - timedelta(hours=2), last_status_code=429, reason="expired"))
            s.add(DomainCooldown(domain=act_dom, cooldown_until=utcnow() + timedelta(hours=2), last_status_code=429, reason="active"))
            s.commit()
        try:
            # Default GET /api/jobs hides inactive; include_inactive=true reveals it; detail GET still works
            assert not any(j["id"] == inact_id for j in client.get("/api/jobs?include_jd=false").json())
            assert any(j["id"] == inact_id for j in client.get("/api/jobs?include_jd=false&include_inactive=true").json())
            assert client.get(f"/api/jobs/{inact_id}").status_code == 200

            # /api/sourcing/status filters expired cooldowns and exposes enterprise_portal_count
            st = client.get("/api/sourcing/status").json()
            assert st["enterprise_portal_count"] >= 34
            cd_doms = {c["domain"] for c in st["active_cooldowns"]}
            assert act_dom in cd_doms and exp_dom not in cd_doms

            # Table vs Drawer acceptance_score parity (with feedback_adjustment from starred sibling!)
            lst = client.get("/api/jobs?include_jd=false").json()
            list_item = next(j for j in lst if j["id"] == disc_id)
            det_item = client.get(f"/api/jobs/{disc_id}").json()
            assert list_item["match_details"]["acceptance_score"] == det_item["match_details"]["acceptance_score"]

            # Inline single-job enrich gracefully skips restricted board (200, enriched=False)
            enr = client.post(f"/api/jobs/{disc_id}/enrich")
            assert enr.status_code == 200 and enr.json()["enriched"] is False
        finally:
            with Session(engine) as s:
                for dom in (exp_dom, act_dom):
                    cd = s.get(DomainCooldown, dom)
                    if cd:
                        s.delete(cd)
                s.commit()
            for jid in (inact_id, star_id, disc_id):
                assert client.delete(f"/api/jobs/{jid}").status_code == 204
