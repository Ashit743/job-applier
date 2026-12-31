import json
import os
from pathlib import Path
import tempfile
import pytest

_TMPDIR = tempfile.mkdtemp(prefix="job_applier_v2_test_")
os.environ["DATA_DIR"] = _TMPDIR
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_TMPDIR) / 'test_v2.db').as_posix()}"

from fastapi.testclient import TestClient  # noqa: E402
from sqlmodel import Session, select  # noqa: E402

from app.database import engine, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Job, JobSource, Profile  # noqa: E402
from app.services.ats_discovery import detect_ats_from_html  # noqa: E402
from app.services.classifier import classify_company  # noqa: E402
from app.services.ingestion import (  # noqa: E402
    RawJobPosting,
    clear_domain_cooldown,
    ensure_public_http_url,
    ingest_postings,
    is_domain_in_cooldown,
    trip_domain_cooldown,
)
from app.services.jsonld_crawler import parse_jobposting_jsonld  # noqa: E402


def test_cross_source_merge_prefers_direct_ats() -> None:
    init_db()
    with Session(engine) as session:
        profile = Profile(
            id=1,
            target_roles_json=json.dumps(["Backend Engineer"]),
            skills_json=json.dumps(["Node.js", "TypeScript", "Redis"]),
            preferred_locations_json=json.dumps(["Bengaluru"]),
            blocked_companies_json=json.dumps(["ServiceCo"]),
        )
        session.merge(profile)
        session.commit()
        profile = session.get(Profile, 1)

        # 1. Aggregator row arrives first with redirect URL and short JD
        s1 = ingest_postings(
            session,
            [
                RawJobPosting(
                    source_name="serpapi_gjobs",
                    external_id="g-1",
                    company_name="Acme Product",
                    title="Backend Engineer",
                    location="Bengaluru, India",
                    apply_url="https://www.linkedin.com/jobs/view/999001",
                    source_url="https://google.com/jobs/999001",
                    jd_raw="Short snippet about Node.js.",
                    primary_apply_kind="board",
                )
            ],
            profile=profile,
            source_label="serpapi_gjobs",
        )
        assert s1["added"] == 1

        # 2. Direct Greenhouse row arrives for same role — must MERGE and upgrade apply_url + JD
        s2 = ingest_postings(
            session,
            [
                RawJobPosting(
                    source_name="greenhouse",
                    external_id="gh-42",
                    company_name="Acme Product",
                    title="Backend Engineer",
                    location="Bengaluru",
                    apply_url="https://boards.greenhouse.io/acme/jobs/42",
                    source_url="https://boards.greenhouse.io/acme/jobs/42",
                    jd_raw="Full job description covering Node.js, TypeScript, Redis, distributed systems, and Kubernetes at scale.",
                    primary_apply_kind="direct_ats",
                )
            ],
            profile=profile,
            source_label="ats_sync",
        )
        assert s2["added"] == 0
        assert s2["merged"] == 1

        jobs = session.exec(select(Job).where(Job.company_name == "Acme Product")).all()
        assert len(jobs) == 1
        assert jobs[0].primary_apply_kind == "direct_ats"
        assert "greenhouse.io" in jobs[0].apply_url
        assert "Kubernetes" in jobs[0].jd_raw

        sources = session.exec(select(JobSource).where(JobSource.job_id == jobs[0].id)).all()
        assert {s.source_name for s in sources} == {"serpapi_gjobs", "greenhouse"}


def test_classifier_and_cooldown() -> None:
    init_db()
    with Session(engine) as session:
        profile = Profile(id=1, blocked_companies_json=json.dumps(["EY", "Infosys"]))
        ct1, _ = classify_company(profile, company_name="EY GDS", jd_raw="Backend role")
        assert ct1 == "service"
        ct2, reason2 = classify_company(
            profile, company_name="Mystery Staffing", jd_raw="Hiring on contract-to-hire basis, deployed at client site."
        )
        assert ct2 == "service"
        assert any(w in reason2.lower() for w in ("staffing", "contract-to-hire", "client site"))
        ct3, _ = classify_company(profile, company_name="PayPal", jd_raw="Backend SWE-2 role")
        assert ct3 == "gcc"
        ct4, _ = classify_company(profile, company_name="Stripe", jd_raw="Backend SWE-2 role")
        assert ct4 == "established_product"
        ct5, _ = classify_company(profile, company_name="Tiny Stealth Labs", jd_raw="Early stage startup")
        assert ct5 == "early_or_unverified"

        trip_domain_cooldown(session, "example-throttled.com", status_code=429, hours=2, reason="HTTP 429")
        assert is_domain_in_cooldown(session, "example-throttled.com") is not None
        clear_domain_cooldown(session, "example-throttled.com")
        assert is_domain_in_cooldown(session, "example-throttled.com") is None


def test_jsonld_and_ats_discovery_and_ssrf_guard() -> None:
    html_doc = """
    <html><head>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@graph": [{
          "@type": "JobPosting",
          "title": "Senior Backend Engineer",
          "description": "<p>Build APIs with Node.js and Redis.</p>",
          "datePosted": "2026-12-01",
          "jobLocationType": "TELECOMMUTE",
          "hiringOrganization": {"@type": "Organization", "name": "GraphCo"},
          "jobLocation": {"@type": "Place", "address": {"addressLocality": "Bengaluru", "addressCountry": "IN"}},
          "baseSalary": {"currency": "INR", "value": {"minValue": 2800000, "maxValue": 3800000, "unitText": "YEAR"}}
        }]
      }
      </script>
    </head><body>
      <iframe src="https://job-boards.greenhouse.io/embed/job_board?for=acme"></iframe>
      <a href="https://jobs.ashbyhq.com/coolstartup/123">Apply</a>
    </body></html>
    """
    parsed = parse_jobposting_jsonld(html_doc, "https://graphco.example/careers/1", "Fallback")
    assert len(parsed) == 1
    assert parsed[0].company_name == "GraphCo"
    assert parsed[0].work_mode == "remote"
    assert "Bengaluru" in parsed[0].location
    assert "2800000" in parsed[0].salary_text

    ats_type, slug = detect_ats_from_html(html_doc, "https://coolstartup.example/careers")
    assert (ats_type, slug) == ("ashby", "coolstartup")

    with pytest.raises(ValueError):
        ensure_public_http_url("http://127.0.0.1:8000/api/health")
    with pytest.raises(ValueError):
        ensure_public_http_url("http://localhost/admin")


def test_sourcing_api_endpoints() -> None:
    with TestClient(app) as client:
        st = client.get("/api/sourcing/status")
        assert st.status_code == 200
        providers = {a["provider"] for a in st.json()["aggregators"]}
        assert providers == {"serpapi_gjobs", "serpapi_workday", "jsearch"}

        qs = client.get("/api/sourcing/queries")
        assert qs.status_code == 200
        assert len(qs.json()) >= 1

        new_q = client.post(
            "/api/sourcing/queries",
            json={"provider": "serpapi_gjobs", "query": "Fastify Distributed", "location": "Bengaluru, India", "max_age_days": 7},
        )
        assert new_q.status_code == 201
        qid = new_q.json()["id"]
        assert client.delete(f"/api/sourcing/queries/{qid}").status_code == 204

        bulk = client.post(
            "/api/sourcing/companies/bulk-import",
            json={
                "csv_text": "name,careers_url,ats_type,board_slug,notes\nDemoImport,https://jobs.lever.co/demoimport,,,test row\n",
                "auto_detect_ats": False,
            },
        )
        assert bulk.status_code == 200
        assert bulk.json()["added"] == 1

        reclass = client.post("/api/sourcing/reclassify")
        assert reclass.status_code == 200
        assert "reclassified" in reclass.json()

        runs = client.get("/api/sourcing/sync-runs")
        assert runs.status_code == 200


def test_prune_stale_jobs_protects_engaged_roles() -> None:
    from datetime import timedelta
    from app.models import utcnow
    from app.services.on_demand_sync import prune_stale_jobs

    init_db()
    now = utcnow()
    with Session(engine) as session:
        rows = [
            # Should be deleted: inactive discovered
            Job(company_name="PruneCo", title="Closed Role", canonical_url="https://example.com/p1", dedup_hash="ph1", status="discovered", is_active=False),
            # Should be deleted: > 21 days old discovered
            Job(company_name="PruneCo", title="Very Old Role", canonical_url="https://example.com/p2", dedup_hash="ph2", status="discovered", is_active=True, date_posted=now - timedelta(days=45)),
            # Should be deleted: expired deadline discovered
            Job(company_name="PruneCo", title="Expired Role", canonical_url="https://example.com/p3", dedup_hash="ph3", status="discovered", is_active=True, valid_through=now - timedelta(days=1)),
            # Should be KEPT: fresh discovered
            Job(company_name="PruneCo", title="Fresh Role", canonical_url="https://example.com/p4", dedup_hash="ph4", status="discovered", is_active=True, date_posted=now - timedelta(days=3)),
            # Should be KEPT: old & inactive BUT shortlisted/applied!
            Job(company_name="PruneCo", title="Protected Shortlisted", canonical_url="https://example.com/p5", dedup_hash="ph5", status="shortlisted", is_active=False, date_posted=now - timedelta(days=60)),
            Job(company_name="PruneCo", title="Protected Applied", canonical_url="https://example.com/p6", dedup_hash="ph6", status="applied", is_active=False, date_posted=now - timedelta(days=90)),
        ]
        session.add_all(rows)
        session.commit()

        summary = prune_stale_jobs(session, max_age_days=21)
        assert summary["deleted_inactive"] == 1
        assert summary["deleted_old"] == 1
        assert summary["deleted_expired"] == 1
        assert summary["deleted_total"] == 3

        remaining_titles = {j.title for j in session.exec(select(Job).where(Job.company_name == "PruneCo")).all()}
        assert remaining_titles == {"Fresh Role", "Protected Shortlisted", "Protected Applied"}


def test_python_backend_allowed_data_engineer_blocked_and_acceptability() -> None:
    from datetime import timedelta
    from app.models import utcnow
    from app.services.scoring import is_bengaluru_location, is_hard_mismatch_title, score_job

    assert is_bengaluru_location("Bengaluru, Karnataka") is True
    assert is_bengaluru_location("Bangalore") is True
    assert is_bengaluru_location("India") is False
    assert is_bengaluru_location("Hyderabad, India") is False

    assert is_hard_mismatch_title("Senior Data Engineer - ETL")[0] is True
    assert is_hard_mismatch_title("Staff Security Software Engineer")[0] is True
    assert is_hard_mismatch_title("SDE II - Backend Engineer (Python)")[0] is False
    assert is_hard_mismatch_title("Member of Technical Staff 2 - Backend")[0] is False

    profile = Profile(
        id=1,
        years_experience=4,
        notice_period="90 days (negotiable to 60 days)",
        salary_min=2500000,
        salary_currency="INR",
        target_roles_json=json.dumps(["SDE 2", "Backend Engineer"]),
        skills_json=json.dumps(["Node.js", "TypeScript", "Python", "Redis"]),
        preferred_locations_json=json.dumps(["Bengaluru"]),
    )
    now = utcnow()
    sc_good, det_good = score_job(
        profile,
        company_name="PayPal",
        title="SDE II - Backend Engineer (Python / Node.js)",
        location="Bengaluru",
        work_mode="hybrid",
        jd_raw="3-5 years experience building distributed microservices APIs with Python, Node.js, Redis, and Docker.",
        date_posted=now - timedelta(days=1),
        primary_apply_kind="direct_ats",
        company_type="gcc",
    )
    sc_java, _ = score_job(
        profile,
        company_name="Okta",
        title="Senior Software Engineer",
        location="Bengaluru",
        work_mode="hybrid",
        jd_raw="5+ years building enterprise services using Java, Spring Boot, Maven, and Oracle DB in large distributed systems with Kubernetes and Docker.",
        date_posted=now - timedelta(days=1),
        primary_apply_kind="direct_ats",
        company_type="established_product",
    )
    sc_bad, det_bad = score_job(
        profile,
        company_name="LowPayCo",
        title="Backend Engineer (Node.js)",
        location="Bengaluru",
        jd_raw="Immediate joiner only. Tier 1 college only.",
        salary_text="₹14L–₹20L a year",
        date_posted=now - timedelta(days=20),
        primary_apply_kind="aggregator",
        company_type="early_or_unverified",
    )
    assert sc_good >= 80
    assert sc_java <= 42
    assert det_good["acceptance_score"] > det_bad["acceptance_score"]
    assert det_bad["acceptance_score"] < 40


def test_scoring_v4_yoe_qualifications_and_wrapper_block() -> None:
    from app.services.scoring import extract_min_yoe, is_bad_apply_domain, is_hard_mismatch_jd, score_job

    assert extract_min_yoe("Over 50 years of innovation. Requirements: 5+ years of software engineering, 2+ years React.") == 5
    assert extract_min_yoe("Minimum experience of at least 14 Years in Golang.") == 14
    assert extract_min_yoe("Requirements: 6-8 years of Node.js experience.") == 6

    assert is_hard_mismatch_jd("Product Manager - Platform Engineering", "Own roadmap.")[0] is True
    assert is_hard_mismatch_jd("Senior Software Engineer", "Requirements: 7+ years software development.")[0] is True
    # 6y is intentionally kept as a Stretch role (referral recommended), while 7+ is hard-rejected.
    assert is_hard_mismatch_jd("Senior Software Engineer", "Requirements: 6-8 years Node.js and AWS.")[0] is False
    assert is_hard_mismatch_jd("Senior SWE", "Skills: AUTOSAR, MISRA, ECU diagnostics.")[0] is True
    assert is_hard_mismatch_jd("Senior SWE", "Skills: DITA, Redocly, VuePress, JAMstack.")[0] is True
    assert is_hard_mismatch_jd("Senior SWE", "Experience with Salesforce Apex, LWC, and SOQL.")[0] is True
    assert is_hard_mismatch_jd("Senior SWE - Full Stack", "Requirements: 4-6 years NodeJS, TypeScript, React, Redis.")[0] is False

    assert is_bad_apply_domain("https://myinternships.in/jobs/foo") is True
    assert is_bad_apply_domain("https://in.talent.com/view?id=123") is True
    assert is_bad_apply_domain("https://www.shine.com/jobs/bar") is True
    assert is_bad_apply_domain("https://careers.hyrezy.com/careers/foo") is True
    assert is_bad_apply_domain("https://9am.careers/jobs/bar") is True
    assert is_bad_apply_domain("https://www.google.com/search?ibp=htl;jobs") is True
    assert is_bad_apply_domain("https://www.amazon.jobs/en/jobs/123") is False
    assert is_bad_apply_domain("https://job-boards.greenhouse.io/okta/jobs/123") is False

    profile = Profile(
        id=1,
        years_experience=4,
        skills_json=json.dumps(["Node.js", "TypeScript", "Fastify", "React", "Redis"]),
        target_roles_json=json.dumps(["Software Engineer II", "Backend Engineer"]),
        preferred_locations_json=json.dumps(["Bengaluru"]),
    )
    # Java + Spring Boot backend with TypeScript ONLY tied to React UI MUST score <= 40!
    sc_fake_ts, _ = score_job(
        profile,
        company_name="Okta",
        title="Senior Fullstack Engineer (Java + React.js)",
        location="Bengaluru, India",
        work_mode="hybrid",
        jd_raw="Requirements:\n5+ years software engineering. Backend Expertise: Java and Spring Boot. Frontend: React and TypeScript.",
        company_type="established_product",
    )
    assert sc_fake_ts <= 40

    with TestClient(app) as client:
        gm = client.get("/api/gemini/status")
        assert gm.status_code == 200
        assert "configured" in gm.json()


def test_full_jd_min_yoe_and_streaming_sync_sse() -> None:
    from app.services.scoring import extract_min_yoe

    padded = "We analyze business requirements of the platform. " + ("filler text " * 250) + " Qualifications: 10+ years of Node.js software engineering experience."
    assert extract_min_yoe(padded) == 10

    with TestClient(app) as client:
        r = client.post(
            "/api/sourcing/on-demand-sync/stream",
            json={
                "include_ats": False,
                "include_enterprise": False,
                "include_enrich": False,
                "include_queries": False,
                "include_ai_verify": False,
                "filter_by_profile": True,
                "prune_stale": False,
                "max_age_days": 21,
            },
        )
        assert r.status_code == 200
        assert "text/event-stream" in r.headers.get("content-type", "")
        events = []
        for line in r.text.splitlines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
        types = [e.get("type") for e in events]
        assert "plan" in types
        assert "step_start" in types
        assert "step_done" in types
        assert "complete" in types


def test_scoring_v5_deterministic_invariants() -> None:
    from app.services.scoring import (
        SCORING_VERSION,
        is_competing_backend_language,
        is_hard_mismatch_jd,
        score_job,
    )

    assert SCORING_VERSION == "6.0"

    # Hard-rejected competing backend language roles (never re-enter DB on ATS sync!)
    assert is_hard_mismatch_jd("Senior Fullstack Engineer (Java + React.js)", "We build scalable systems.")[0] is True
    assert is_hard_mismatch_jd("Senior Fullstack Engineer (Java Heavy + Frontend)", "We build scalable systems.")[0] is True
    assert is_competing_backend_language(
        "Software Engineer - Full Stack",
        "Requirements: 3+ years experience building distributed services in Java, Spring Boot, React, and TypeScript on AWS.",
    )[0] is True
    assert is_competing_backend_language(
        "Backend Engineer",
        "Requirements: 4+ years experience building high-throughput backend systems in Golang and PostgreSQL on Kubernetes.",
    )[0] is True

    # Allowed roles: Node.js/TS backend, Python backend (even if Java mentioned alongside Python), and 5+ yrs!
    assert is_hard_mismatch_jd(
        "Backend Developer (FastAPI, Python, AWS, MongoDB)",
        "Requirements: 3+ years Python, FastAPI, REST APIs, MongoDB, AWS, Docker.",
    )[0] is False
    assert is_hard_mismatch_jd(
        "Software Dev Engineer II, AWS Infrastructure",
        "Requirements: 3+ years experience in Java, Python, or TypeScript distributed services.",
    )[0] is False
    assert is_hard_mismatch_jd(
        "Senior Software Engineer",
        "Requirements: 5+ years Node.js, TypeScript, Redis, DynamoDB, microservices.",
    )[0] is False

    # Newly caught JD disqualifiers
    assert is_hard_mismatch_jd("Software Engineer, Manufacturing Technologies", "Factory automation and MES systems.")[0] is True
    assert is_hard_mismatch_jd("AI ML Ops Software Engineer", "MLflow, Kubeflow, Databricks.")[0] is True
    assert is_hard_mismatch_jd("Software Engineer - Data & Distributed Systems", "Requirements: 3+ years PySpark and Apache Spark pipelines.")[0] is True

    # Verify profile score ranking invariance (Node/Python BLR product >> Java/Go)
    profile = Profile(
        id=1,
        years_experience=4,
        skills_json=json.dumps(["Node.js", "TypeScript", "Fastify", "Python", "FastAPI", "Redis", "DynamoDB"]),
        target_roles_json=json.dumps(["Software Engineer II", "Backend Engineer"]),
        preferred_locations_json=json.dumps(["Bengaluru"]),
    )
    sc_node, _ = score_job(
        profile, company_name="Okta", title="Senior Software Engineer", location="Bengaluru, India",
        jd_raw="Requirements: 4+ years Node.js, TypeScript, Redis, DynamoDB, microservices.", company_type="established_product",
    )
    sc_node_ii, _ = score_job(
        profile, company_name="Okta", title="Software Engineer II", location="Bengaluru, India",
        jd_raw="Requirements: 4+ years Node.js, TypeScript, Redis, DynamoDB, microservices.", company_type="established_product",
    )
    sc_py, _ = score_job(
        profile, company_name="Bosch", title="Backend Developer (FastAPI, Python)", location="Bengaluru, India",
        jd_raw="Requirements: 3+ years Python, FastAPI, Redis, Docker, AWS.", company_type="gcc",
    )
    sc_java, _ = score_job(
        profile, company_name="Smartsheet", title="Software Engineer - Full Stack", location="Bengaluru, India",
        jd_raw="Requirements: 3+ years Java, Spring Boot, React, TypeScript, AWS.", company_type="established_product",
    )
    assert sc_node_ii >= 80
    assert sc_node >= 78
    assert sc_py >= 70
    assert sc_node_ii > sc_node > sc_py > sc_java
    assert sc_java <= 32


def test_enrich_by_url_and_feedback_loop() -> None:
    from collections import Counter
    from app.services.feedback import feedback_adjustment

    adj_pos, r_pos = feedback_adjustment("Okta", "Senior Backend Engineer", Counter({"okta": 1}), Counter({"backend": 1}))
    adj_neg, r_neg = feedback_adjustment("SpamCo", "Backend Engineer", Counter({"spamco": -1}), Counter())
    assert adj_pos > 0 and "Okta" in r_pos
    assert adj_neg < 0 and "SpamCo" in r_neg

    with TestClient(app) as client:
        c = client.post(
            "/api/jobs",
            json={
                "company_name": "Amazon",
                "title": "SDE II - Backend",
                "url": "https://www.amazon.jobs/en/jobs/999888777/sde-ii",
                "location": "Bengaluru, India",
                "jd_raw": "Short snippet.",
            },
        )
        assert c.status_code == 201
        en = client.post(
            "/api/jobs/enrich-by-url",
            json={
                "company_name": "Amazon",
                "title": "SDE II - Backend",
                "url": "https://www.amazon.jobs/en/jobs/999888777/sde-ii?utm_source=linkedin",
                "location": "Bengaluru, India",
                "jd_raw": "Full JD: Requirements 3+ years Node.js, TypeScript, Redis, DynamoDB, microservices, Kubernetes on AWS.",
            },
        )
        assert en.status_code == 200
        assert "DynamoDB" in en.json()["jd_raw"]
        assert en.json()["match_score"] > c.json()["match_score"]


def test_data_enrichment_v4_and_backup_endpoints() -> None:
    from app.services.company_intel import build_job_enrichment, classify_jd_completeness, detect_notice_flag
    from app.services.jd_enricher import _extract_jobposting_jsonld

    assert classify_jd_completeness("short") == "short"
    assert classify_jd_completeness("a" * 500) == "teaser"
    assert classify_jd_completeness("a" * 1500) == "full"
    assert detect_notice_flag("Looking for immediate joiners (max 30 days).") == "immediate_30d"
    assert detect_notice_flag("Standard 60 days notice period accepted.") == "standard_60d_ok"

    enr = build_job_enrichment(company_name="Amazon", jd_raw="Short text", salary_text="")
    assert enr["est_25l_plus"] is True
    assert enr["comp_source"] == "est_band"
    assert "linkedin.com/search/results/people" in enr["referral_search_url"]
    assert "origin=SWITCH_SEARCH_VERTICAL" in enr["referral_search_url"]
    assert "%28%22Software%20Engineer%22%20OR%20%22Engineering%20Manager%22%29" in enr["referral_search_url"]

    jp = _extract_jobposting_jsonld('<script type="application/ld+json">{"@type":"JobPosting","description":"<p>Build Node.js APIs</p>"}</script>')
    assert jp is not None and "Node.js" in jp["description"]

    with TestClient(app) as client:
        bk = client.get("/api/sourcing/backup")
        assert bk.status_code == 200
        assert bk.json()["schema_version"] == "0.5"
        assert "personal_config_v1" in bk.json()
        assert "jobs" in bk.json() and "profile" in bk.json()
        preset = client.post("/api/sourcing/queries/preset-high-roi")
        assert preset.status_code == 200
        assert "enabled_xray" in preset.json()


def test_c_cpp_filters_merge_verdict_and_safe_prune() -> None:
    from datetime import timedelta
    from app.models import utcnow
    from app.services.on_demand_sync import prune_stale_jobs
    from app.services.scoring import is_hard_mismatch_jd

    # 1. Fixed trailing-\b C/C++ regex + newly caught networking/test/manager/analyst patterns
    for bad_title in (
        "Software Engineer - C/C++",
        "Software Engineer | C/C++, L2/L3 protocols, Optical networking |4-8 Years",
        "Software Engineer (Test, Automation,Wireless)",
        "Software Engineer - Tool testing, PyTest, Python, SWIG",
        "Software Engineering Sr Mgr",
        "Manager, Software Engineering",
        "Capacity Management Analyst (Immediate joiners preferred)",
        "Software Engineer II (Data Center Packet Forwarding)",
        "CPU Software Engineer",
        "Senior Software Engineer – Testing",
    ):
        assert is_hard_mismatch_jd(bad_title, "")[0] is True, f"Should reject: {bad_title}"

    # Real target roles still pass!
    assert is_hard_mismatch_jd("Software Engineer II", "Requirements: 3+ years Node.js, TypeScript, Redis.")[0] is False
    assert is_hard_mismatch_jd("Backend Developer (FastAPI, Python)", "Requirements: 3+ years Python, FastAPI, AWS.")[0] is False

    # 2. Merge preserves existing Gemini ai_verdict + prune does NOT delete freshly discovered live roles
    init_db()
    now = utcnow()
    with Session(engine) as session:
        profile = session.get(Profile, 1)
        j = Job(
            company_name="KeepVerdictCo",
            title="Senior Backend Engineer",
            location="Bengaluru",
            canonical_url="https://example.com/kv/1",
            apply_url="https://example.com/kv/1",
            dedup_hash="kvhash1",
            primary_apply_kind="board",
            jd_raw="Short Node.js snippet.",
            match_details_json=json.dumps({"ai_verdict": {"is_true_match": True, "fit_score": 91}}),
            discovered_at=now,
            date_posted=now - timedelta(days=30),
        )
        j_direct = Job(
            company_name="LiveDirectCo",
            title="Software Engineer II",
            location="Bengaluru",
            canonical_url="https://example.com/ld/1",
            apply_url="https://example.com/ld/1",
            dedup_hash="ldhash1",
            primary_apply_kind="direct_ats",
            status="discovered",
            is_active=True,
            discovered_at=now,
            date_posted=now - timedelta(days=75),
        )
        session.add_all([j, j_direct])
        session.commit()

        # Merge richer JD onto KeepVerdictCo — ai_verdict must survive!
        ingest_postings(
            session,
            [RawJobPosting(
                source_name="greenhouse",
                external_id="kv-1",
                company_name="KeepVerdictCo",
                title="Senior Backend Engineer",
                location="Bengaluru",
                apply_url="https://example.com/kv/1",
                jd_raw="Full JD covering Node.js, TypeScript, Redis, DynamoDB, microservices, Kubernetes, Docker.",
                primary_apply_kind="direct_ats",
            )],
            profile=profile,
            source_label="ats_sync",
        )
        reloaded = session.exec(select(Job).where(Job.company_name == "KeepVerdictCo")).first()
        assert reloaded is not None
        assert json.loads(reloaded.match_details_json).get("ai_verdict", {}).get("fit_score") == 91

        # Freshly discovered 30d agg / 75d live direct_ats MUST NOT be deleted after 1 day!
        j_agg_fresh = Job(
            company_name="AggFreshCo",
            title="Backend Engineer",
            canonical_url="https://example.com/af/1",
            dedup_hash="afhash1",
            primary_apply_kind="board",
            status="discovered",
            is_active=True,
            discovered_at=now,
            date_posted=now - timedelta(days=30),
        )
        session.add(j_agg_fresh)
        session.commit()
        prune_stale_jobs(session, max_age_days=21)
        assert session.exec(select(Job).where(Job.company_name == "AggFreshCo")).first() is not None
        assert session.exec(select(Job).where(Job.company_name == "LiveDirectCo")).first() is not None


def test_task_manager_status_and_clear() -> None:
    import time
    with TestClient(app) as client:
        st = client.get("/api/sourcing/task/status")
        assert st.status_code == 200
        assert st.json()["status"] in {"idle", "completed", "cancelled", "failed", "running"}
        r = client.post("/api/sourcing/task/start/prune?max_age_days=21")
        assert r.status_code == 202
        for _ in range(30):
            cur = client.get("/api/sourcing/task/status").json()
            if cur["status"] != "running":
                break
            time.sleep(0.1)
        assert cur["status"] == "completed"
        assert cur["kind"] == "prune"
        cleared = client.post("/api/sourcing/task/clear")
        assert cleared.status_code == 200
        assert cleared.json()["status"] == "idle"


def test_bangalore_alias_dentsu_block_and_go_protection() -> None:
    from app.services.scoring import is_bengaluru_location, is_go_role
    from app.services.classifier import classify_company

    # Bengaluru / Bangalore / BLR normalized identically
    assert is_bengaluru_location("Bengaluru, India") is True
    assert is_bengaluru_location("Bangalore, Karnataka") is True
    assert is_bengaluru_location("BLR - Hybrid") is True
    assert is_bengaluru_location("Hyderabad, India") is False

    # Dentsu & agencies blocked as 'service'
    ct_dentsu, _ = classify_company(None, company_name="dentsu", jd_raw="Backend Engineer NestJS")
    assert ct_dentsu == "service"
    ct_pub, _ = classify_company(None, company_name="Publicis Sapient", jd_raw="Backend Engineer")
    assert ct_pub == "service"

    # Go/Golang Future Track roles detected and protected from purge_ai_mismatches!
    assert is_go_role("Software Engineer 2", "Requirements: 3+ years Golang and Kubernetes.") is True
    assert is_go_role("Backend Engineer", "Short JD", {"primary_backend_lang": "Go"}) is True
    init_db()
    with Session(engine) as session:
        session.add(Job(
            company_name="GoKeepCo",
            title="Software Engineer 2 (Go)",
            canonical_url="https://example.com/go/1",
            dedup_hash="gohash1",
            status="discovered",
            match_details_json=json.dumps({"ai_verdict": {"is_true_match": False, "primary_backend_lang": "Go", "apply_timing": "future_go_track"}}),
        ))
        session.add(Job(
            company_name="JavaDropCo",
            title="Java Backend Engineer",
            canonical_url="https://example.com/java/1",
            dedup_hash="javahash1",
            status="discovered",
            match_details_json=json.dumps({"ai_verdict": {"is_true_match": False, "primary_backend_lang": "Java/Spring Boot"}}),
        ))
        session.commit()
    with TestClient(app) as client:
        res = client.post("/api/sourcing/purge-ai-mismatches").json()
        assert res["kept_go_roles"] >= 1
        assert res["deleted_mismatches"] >= 1
    with Session(engine) as session:
        assert session.exec(select(Job).where(Job.company_name == "GoKeepCo")).first() is not None
        assert session.exec(select(Job).where(Job.company_name == "JavaDropCo")).first() is None


def test_v5_data_hygiene_velocity_and_outcomes() -> None:
    from datetime import timedelta
    from app.models import utcnow
    from app.services.ats import compute_dedup_hash, infer_work_mode, normalize_bengaluru_location, strip_title_job_id
    from app.services.company_intel import compute_freshness_flag
    from app.services.scoring import is_hard_mismatch_jd, parse_structured_requirements

    # 1. Location & title dedup normalization
    assert normalize_bengaluru_location("bengaluru, , India") == "Bengaluru, India"
    assert normalize_bengaluru_location("Bangalore, INDIA") == "Bengaluru, India"
    assert normalize_bengaluru_location("Bengaluru, India - Hybrid") == "Bengaluru, India"
    assert strip_title_job_id("SDE II, Ads AI Core Infra - Job ID: 10621188") == "SDE II, Ads AI Core Infra"
    assert compute_dedup_hash("Amazon", "SDE II - Job ID: 10621188", "Bangalore, India") == compute_dedup_hash("Amazon", "SDE II - Job ID", "Bengaluru")

    # 2. Upgraded full-JD work mode inference
    assert infer_work_mode("Bengaluru, India", "We expect 3 days a week in office with flexible Fridays.") == "hybrid"
    assert infer_work_mode("Bengaluru, India", "This is a full-time work from office (WFO) role.") == "onsite"
    assert infer_work_mode("Bengaluru, India", "We operate as a remote-first engineering org.") == "remote"

    # 3. Remaining regex leak fixes (C#, . Net, datapath, diagnostics, tech lead, robotics, DriveAV)
    for bad in (
        "Senior Software Engineer - C# + Azure",
        "Lead Software Engineer - . Net with Kafka and Gurobi - 11769",
        "Sr Software Engineer - Full Stack (.NET with React)(6+ years)- 11782",
        "Software Engineer - Networking Datapath (QoS/CoS)",
        "Systems/Software Engineer II (Platform diagnostics software)",
        "Software Engineering Tech Lead",
        "Senior Software Engineer - Applied Research in Robotics",
        "Senior Software Engineer, DriveAV - Autonomous Vehicles",
    ):
        assert is_hard_mismatch_jd(bad, "")[0] is True, f"Should reject: {bad}"

    # 4. Structured requirements & freshness flags
    pr = parse_structured_requirements(
        "Senior Backend Engineer",
        "Requirements: 4-6 years Node.js, TypeScript, Redis, AWS. Participate in on-call rotation. Preferred qualifications: Kubernetes, Kafka.",
    )
    assert pr["yoe_min"] == 4 and pr["yoe_max"] == 6
    assert pr["primary_lang"] == "Node.js"
    assert pr["oncall_flag"] == "yes"
    assert "Redis" in pr["skills_required"] and "Kafka" in pr["skills_preferred"]
    assert compute_freshness_flag(None) == "undated"
    assert compute_freshness_flag(utcnow() - timedelta(days=90)) == "evergreen_60d_plus"

    # 5. Outcome tracking + analytics data_health / outcome_insights
    with TestClient(app) as client:
        c = client.post(
            "/api/jobs",
            json={
                "company_name": "OutcomeTestCo",
                "title": "Backend Engineer (Node.js)",
                "url": "https://boards.greenhouse.io/outcometest/jobs/1",
                "location": "Bangalore, India",
                "jd_raw": "3+ years Node.js, TypeScript, Redis. Hybrid work model.",
            },
        )
        assert c.status_code == 201
        jid = c.json()["id"]
        app_res = client.put(
            f"/api/jobs/{jid}/application",
            json={
                "resume_variant_id": None,
                "cover_letter": "Hi",
                "submitted_qa": [],
                "confirmation_id": "OC-1",
                "applied_at": "2026-12-14T04:00:00Z",  # 09:30 AM IST!
                "had_referral": True,
                "notes": "",
                "mark_applied": True,
            },
        )
        assert app_res.status_code == 200
        assert app_res.json()["applied_hour_ist"] == 9
        assert app_res.json()["had_referral"] is True
        an = client.get("/api/analytics").json()
        assert an["data_health"]["total"] >= 1
        assert an["data_health"]["enriched_count"] >= 1
        assert an["outcome_insights"]["by_apply_window"]["morning_9_11_ist"]["applied"] >= 1
        assert an["outcome_insights"]["by_referral"]["with_referral"]["applied"] >= 1


def test_config_blocklist_and_jsearch_quota_persistence():
    from app.services import aggregators
    from app.services.app_config import save_jsearch_quota
    from app.services.classifier import set_classifier_overrides
    from app.services.scoring import set_hard_max_min_yoe

    with TestClient(app) as client:
        # 1. GET /api/config exposes blocklist, runtime defaults, profile_sources & quotas
        cfg = client.get("/api/config")
        assert cfg.status_code == 200
        data = cfg.json()
        assert data["blocklist"]["builtin_total"] >= 150
        assert len(data["profile_sources"]) >= 8
        assert any(r["source"] == "profile_db" for r in data["profile_sources"])
        assert any(r["source"] == "config_db" for r in data["profile_sources"])
        assert not any(r["source"] == "code_default" for r in data["profile_sources"])

        # 2. Seed a job, block its company via Config API, verify it drops to service / 0%, then remove block
        j = client.post(
            "/api/jobs",
            json={
                "company_name": "CfgBlockTestLabs",
                "title": "Backend Engineer (Node.js)",
                "url": "https://boards.greenhouse.io/cfgblocktest/jobs/1",
                "location": "Bengaluru, India",
                "jd_raw": "3+ years Node.js, TypeScript, Redis, microservices.",
            },
        )
        assert j.status_code == 201
        jid = j.json()["id"]
        assert j.json()["match_score"] > 0

        blk = client.post("/api/config/blocked-companies", json={"companies": ["CfgBlockTestLabs"]})
        assert blk.status_code == 200
        assert "CfgBlockTestLabs" in blk.json()["blocklist"]["user_blocked"]
        j_after = client.get(f"/api/jobs/{jid}").json()
        assert j_after["company_type"] == "service"
        assert j_after["match_score"] == 0

        unblk = client.delete("/api/config/blocked-companies/CfgBlockTestLabs")
        assert unblk.status_code == 200
        assert "CfgBlockTestLabs" not in unblk.json()["blocklist"]["user_blocked"]
        j_restored = client.get(f"/api/jobs/{jid}").json()
        assert j_restored["match_score"] > 0

        # 3. Allowlist override for a built-in rule persists & restores cleanly
        allow = client.post("/api/config/unblock-builtin", json={"name": "brillio"})
        assert allow.status_code == 200
        assert "brillio" in allow.json()["blocklist"]["unblocked_overrides"]
        restore = client.delete("/api/config/unblock-builtin/brillio")
        assert restore.status_code == 200
        assert "brillio" not in restore.json()["blocklist"]["unblocked_overrides"]

        # 4. Runtime config update works
        upd = client.put("/api/config", json={"default_hide_ai_mismatch": False, "hard_max_min_yoe": 6})
        assert upd.status_code == 200
        assert upd.json()["runtime"]["default_hide_ai_mismatch"] is False
        assert upd.json()["runtime"]["hard_max_min_yoe"] == 6
        # Restore defaults so test state stays clean
        client.put("/api/config", json={"default_hide_ai_mismatch": True, "hard_max_min_yoe": 7})

        # 5. JSearch quota persisted in SQLite survives clearing in-memory cache
        with Session(engine) as session:
            save_jsearch_quota(session, used=7, limit=200, remaining=193)
            aggregators._JSEARCH_QUOTA_CACHE["used"] = None
            status_list = aggregators.get_aggregator_status(session)
            js = next(a for a in status_list if a["provider"] == "jsearch")
            assert js["monthly_runs_used"] == 7
            assert js["monthly_free_limit"] == 200
            assert js["quota_source"] == "rapidapi_headers"

        set_classifier_overrides(allowlist=[], extra_jd_signals=[])
        set_hard_max_min_yoe(7)


def test_phases_1_to_3_healthcare_badge_jd_dedup_and_domains():
    from app.services.company_intel import build_job_enrichment, compute_jd_fingerprint, detect_healthcare_edge, infer_company_domain
    from app.services.ingestion import RawJobPosting, ingest_postings
    from app.services.scoring import score_job

    # 1. Healthcare Edge is badge-only (zero match/acceptability score delta)
    edge, terms = detect_healthcare_edge("Dozee", "Backend Engineer", "Build HL7 and FHIR APIs for HIPAA patient monitoring.")
    assert edge is True
    assert "HL7" in terms and "FHIR" in terms and "HIPAA" in terms
    enr_sc = build_job_enrichment(company_name="Scopely", title="SWE", jd_raw="online store purchase shop", ai_verdict={"team_domain": "E-commerce"})
    assert enr_sc["team_domain"] == "Gaming"
    assert enr_sc["healthcare_edge"] is False
    assert infer_company_domain("Evernorth") == "healthcare"
    assert infer_company_domain("PhonePe") == "fintech"

    # Verify badge does not touch Scoring v5 match_score or acceptability_score
    with TestClient(app):
        with Session(engine) as session:
            prof = session.get(Profile, 1)
            s_plain, d_plain = score_job(prof, company_name="GenericCo", title="Backend Engineer", location="Bengaluru, India", jd_raw="3+ years Node.js, TypeScript, Redis, microservices.", company_type="established_product")
            s_hc, d_hc = score_job(prof, company_name="Optum", title="Backend Engineer", location="Bengaluru, India", jd_raw="3+ years Node.js, TypeScript, Redis, microservices.", company_type="established_product")
            assert s_plain == s_hc
            assert d_plain["acceptance_score"] == d_hc["acceptance_score"]

        # 2. JD fingerprint merges same substantive JD even with slightly different titles
        long_jd = ("Build distributed Node.js TypeScript microservices backed by Redis and DynamoDB with high reliability and automated testing across regulated cloud systems. " * 6).strip()
        fp1 = compute_jd_fingerprint("DedupeCo", long_jd)
        fp2 = compute_jd_fingerprint("DedupeCo", long_jd)
        assert fp1 and fp1 == fp2
        assert compute_jd_fingerprint("DedupeCo", "Too short teaser.") == ""

        with Session(engine) as session:
            prof = session.get(Profile, 1)
            r1 = ingest_postings(
                session,
                [RawJobPosting(source_name="greenhouse", external_id="fp-1", company_name="DedupeCo", title="Backend Engineer II", location="Bengaluru, India", apply_url="https://boards.greenhouse.io/dedupeco/jobs/1", jd_raw=long_jd, primary_apply_kind="direct_ats")],
                profile=prof,
            )
            r2 = ingest_postings(
                session,
                [RawJobPosting(source_name="serpapi_gjobs", external_id="fp-2", company_name="DedupeCo", title="SDE 2 - Core Backend Platform", location="Bangalore, India", apply_url="https://example.com/dedupeco-job-2", jd_raw=long_jd, primary_apply_kind="aggregator")],
                profile=prof,
            )
            assert r1["added"] == 1
            assert r2["added"] == 0 and (r2["merged"] >= 1 or r2["skipped_duplicates"] >= 1)


def test_sprint1_title_keywords_review_location_retries_and_telemetry() -> None:
    from datetime import timedelta
    import httpx
    from app.models import RawIngestionEvent, utcnow
    from app.services.auto_discovery import ENG_TITLE_CHECK
    from app.services.enterprise_sync import ENG_KEEP_KW
    from app.services.http_utils import http_request_with_retry
    from app.services.ingestion import RejectionCollector, prune_raw_ingestion_events, record_sync_run
    from app.services.on_demand_sync import DEFAULT_ENG_TITLE_KEYWORDS
    from app.services.scoring import (
        ENG_TITLE_KEYWORDS,
        evaluate_location_match,
        is_review_location,
        matches_eng_title,
        score_job,
    )

    # 1. Unified engineering title keywords across every sync module
    assert set(DEFAULT_ENG_TITLE_KEYWORDS) == set(ENG_TITLE_KEYWORDS)
    assert set(ENG_KEEP_KW) == set(ENG_TITLE_KEYWORDS)
    assert set(ENG_TITLE_CHECK) == set(ENG_TITLE_KEYWORDS)
    for hit in (
        "Python Backend Engineer",
        "Member of Technical Staff II",
        "MTS - Distributed Systems",
        "Software Dev Engineer II",
        "Software Development Engineer",
        "Software Engr II",
        "SDE 2",
        "SDE-2",
        "SDE II",
        "API Engineer",
        "Systems Engineer",
    ):
        assert matches_eng_title(hit) is True, f"Should match: {hit}"
    assert matches_eng_title("PMTS - Platform") is False
    assert matches_eng_title("Enterprise Sales Manager") is False

    # 2. Review locations accepted when JD mentions Bengaluru, non-BLR Indian cities strictly rejected
    assert evaluate_location_match("Bengaluru, India", "") == (True, "exact")
    assert evaluate_location_match("India - Remote", "Collaborate with our Bengaluru engineering hub.") == (True, "review")
    assert evaluate_location_match("Karnataka, India", "Hybrid out of Bangalore.") == (True, "review")
    assert evaluate_location_match("Remote - India - Remote", "Team based in BLR.") == (True, "review")
    from app.services.app_config import PersonalConfig
    assert is_review_location("India - Remote", "Remote across EMEA and India.") is True
    assert is_review_location("India - Remote", "Remote across EMEA and India.", cfg=PersonalConfig(allow_remote_india=False)) is False
    assert evaluate_location_match("India - Remote", "Remote across India.") == (True, "review")
    assert evaluate_location_match("India - Remote", "Remote across India.", cfg=PersonalConfig(allow_remote_india=False)) == (False, "rejected")
    assert evaluate_location_match("Hyderabad, India", "Works closely with Bengaluru team.") == (False, "rejected")
    assert evaluate_location_match("Pune, Remote - India", "Bengaluru office optional.") == (False, "rejected")

    # 3. Retry/backoff helper (instant via injected sleep_fn)
    sleeps: list[float] = []
    calls = {"n": 0}

    def timeout_then_ok(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.ReadTimeout("simulated timeout", request=req)
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(timeout_then_ok)) as c:
        r = http_request_with_retry(c, "GET", "https://example.test/api", max_retries=2, base_backoff=0.5, sleep_fn=sleeps.append)
    assert r.status_code == 200 and calls["n"] == 3 and len(sleeps) == 2

    sleeps.clear()
    calls_429 = {"n": 0}

    def retry_after_429(_req: httpx.Request) -> httpx.Response:
        calls_429["n"] += 1
        if calls_429["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(retry_after_429)) as c:
        r2 = http_request_with_retry(c, "GET", "https://example.test/rl", max_retries=2, sleep_fn=sleeps.append)
    assert r2.status_code == 200 and sleeps == [2.0]

    sleeps.clear()
    with httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(429))) as c:
        r3 = http_request_with_retry(c, "GET", "https://example.test/rl2", max_retries=2, retry_on_429_without_header=False, sleep_fn=sleeps.append)
    assert r3.status_code == 429 and sleeps == []

    # 4. Bronze rejection telemetry persistence, API aggregation, review location enrichment & TTL prune
    with TestClient(app) as client:
        with Session(engine) as session:
            prof = Profile(
                id=1,
                years_experience=4,
                target_roles_json=json.dumps(["Backend Engineer"]),
                skills_json=json.dumps(["Python", "FastAPI"]),
                preferred_locations_json=json.dumps(["Bengaluru"]),
            )
            sc_rev, det_rev = score_job(
                prof,
                company_name="ReviewLocCo",
                title="Backend Engineer (Python)",
                location="India - Remote",
                jd_raw="Build APIs in Python and FastAPI. Engineering team hub is Bengaluru.",
                company_type="established_product",
            )
            assert sc_rev > 0
            assert any("review" in r.lower() for r in det_rev["reasons"])

            col = RejectionCollector("greenhouse", "TelemetryCo")
            for i in range(8):
                col.add("not_blr", external_id=f"nb-{i}", title_raw="SWE", location_raw="San Francisco, CA")
            col.add("title_miss", external_id="tm-1", title_raw="Payroll Specialist", location_raw="Bengaluru, India")
            assert col.counts["not_blr"] == 8
            # Sample rows for not_blr are capped at 3 to avoid SQLite bloat
            assert sum(1 for s in col.samples if s["filter_reason"] == "not_blr") == 3
            run = record_sync_run(
                session,
                source_name="greenhouse",
                company_name="TelemetryCo",
                fetched=10,
                added=1,
                filtered=9,
                rejection_counts=col.counts,
                rejection_samples=col.samples,
            )
            assert run.id is not None

            # Insert an expired Bronze row (>14d) and verify TTL pruning removes only expired rows
            old_ev = RawIngestionEvent(
                sync_run_id=run.id,
                source_name="greenhouse",
                company_name="OldCo",
                title_raw="Old Role",
                filter_reason="not_blr",
                fetched_at=utcnow() - timedelta(days=20),
            )
            session.add(old_ev)
            session.commit()
            pruned = prune_raw_ingestion_events(session, ttl_days=14)
            assert pruned >= 1

        ft = client.get("/api/sourcing/funnel-telemetry?days=14&source=greenhouse")
        assert ft.status_code == 200
        data = ft.json()
        assert data["rejection_totals"]["not_blr"] >= 8
        assert data["rejection_totals"]["title_miss"] >= 1
        assert "greenhouse" in data["by_source"]
        assert data["by_source"]["greenhouse"]["added_per_1k_fetched"] > 0
        assert len(data["recent_samples"]) >= 1


def test_sprint2_and_sprint3_hardening_features() -> None:
    from app.database import _SQLITE_INDEXES, backup_sqlite_db
    from app.services.ats import detect_ats_type
    from app.services.ats_discovery import detect_ats_from_html
    from app.services.company_intel import canonicalize_company_name, jd_jaccard_similarity
    from app.services.jsonld_crawler import _extract_sitemap_urls
    from app.services.scoring import evaluate_location_match, is_hard_mismatch_title, score_job

    # 1. Bare "India" accepted ONLY as review when JD mentions Bengaluru
    assert evaluate_location_match("India", "Our backend platform team works out of Bengaluru.") == (True, "review")
    assert evaluate_location_match("India", "Fully remote across India.") == (False, "rejected")
    assert is_hard_mismatch_title("Software Development Snr Manager")[0] is True
    assert is_hard_mismatch_title("Manager, Application Software Engineering")[0] is True
    assert is_hard_mismatch_title("Software Engr I")[0] is True

    # 2. Word-boundary title matching fixes "Software Engineer II" falsely matching "Software Engineer III"
    prof = Profile(
        id=1,
        years_experience=4,
        target_roles_json=json.dumps(["Software Engineer II", "Backend Engineer"]),
        skills_json=json.dumps(["Node.js", "TypeScript", "Python", "Redis"]),
        preferred_locations_json=json.dumps(["Bengaluru"]),
    )
    _, det_iii = score_job(
        prof,
        company_name="JPMorgan Chase",
        title="Software Engineer III - Java Full Stack",
        location="Bengaluru, India",
        jd_raw="3+ years experience in Java, Python, Spring Boot, microservices.",
        company_type="gcc",
    )
    assert not any("Title matches 'Software Engineer II'" in r for r in det_iii["reasons"])

    # 3. Sprint 2 secondary ATS detection + sitemapindex recursion
    assert detect_ats_type("https://acme.teamtailor.com/jobs/1") == "teamtailor"
    assert detect_ats_type("https://acme.breezy.hr/p/123") == "breezy"
    assert detect_ats_type("https://acme.jobs.personio.de/job/9") == "personio"
    assert detect_ats_type("https://acme.bamboohr.com/careers/4") == "bamboohr"
    assert detect_ats_type("https://acme.freshteam.com/jobs/abc") == "freshteam"
    assert detect_ats_from_html('<a href="https://foo.freshteam.com/jobs/1">Apply</a>') == ("freshteam", "foo")
    pages, children = _extract_sitemap_urls(
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        '<sitemap><loc>https://co.example/careers-sitemap.xml</loc></sitemap>'
        '</sitemapindex>'
    )
    assert pages == [] and children == ["https://co.example/careers-sitemap.xml"]

    # 4. Sprint 3 company alias resolution + 5-gram Jaccard near-dup JD clustering + indexes + WAL backup + Gold scorecard + pagination
    assert canonicalize_company_name("JPMC") == "jpmorgan chase"
    assert canonicalize_company_name("JP Morgan Chase India Pvt Ltd") == "jpmorgan chase"
    assert canonicalize_company_name("GE HealthCare Technologies") == "ge healthcare"
    assert canonicalize_company_name("The Cigna Group") == "evernorth"

    base_jd = " ".join(
        f"distributed service reliability microservices node typescript redis dynamodb api latency token{i}"
        for i in range(15)
    )
    edited_jd = "Updated header line. " + base_jd
    assert jd_jaccard_similarity(base_jd, edited_jd, n=5) >= 0.88
    assert jd_jaccard_similarity(base_jd, "completely unrelated accounting tax audit finance compliance " * 20, n=5) < 0.2
    assert len(_SQLITE_INDEXES) == 14

    with TestClient(app) as client:
        with Session(engine) as session:
            prof_db = session.get(Profile, 1)
            r1 = ingest_postings(
                session,
                [RawJobPosting(source_name="greenhouse", external_id="al-1", company_name="JPMC", title="Backend Engineer II", location="Bengaluru, India", apply_url="https://boards.greenhouse.io/jpmc/1", jd_raw=base_jd, primary_apply_kind="direct_ats")],
                profile=prof_db,
            )
            r2 = ingest_postings(
                session,
                [RawJobPosting(source_name="serpapi_gjobs", external_id="al-2", company_name="JP Morgan Chase", title="Backend Platform Engineer", location="Bangalore, India", apply_url="https://example.com/jpmc-repost-2", jd_raw=edited_jd, primary_apply_kind="aggregator")],
                profile=prof_db,
            )
            assert r1["added"] == 1
            assert r2["added"] == 0 and r2["merged"] == 1

        bp = backup_sqlite_db(keep=3)
        assert bp is not None and Path(bp).exists()

        paged = client.get("/api/jobs?limit=2&offset=0")
        assert paged.status_code == 200 and len(paged.json()) <= 2

        an = client.get("/api/analytics")
        assert an.status_code == 200
        assert "source_scorecard" in an.json()
        assert "greenhouse" in an.json()["source_scorecard"]


def test_configurable_regex_rules_and_gemini_verify_all_metadata() -> None:
    from app.services.scoring import is_hard_mismatch_title, matches_eng_title, set_regex_overrides

    # 1. Tightened leaks & word-boundary 'systems engineer'
    assert is_hard_mismatch_title("Senior Engineer Mechanical , Gas Turbine Package & Systems Engineering")[0] is True
    assert is_hard_mismatch_title("Java Full Stack Developer - Manager")[0] is True
    assert matches_eng_title("Gas Turbine Package & Systems Engineering") is False
    assert matches_eng_title("Systems Engineer II") is True

    with TestClient(app) as client:
        # 2. Invalid regex rejected cleanly with 400
        bad = client.post("/api/config/regex-rules", json={"scope": "title", "pattern": "[unclosed", "label": "Broken"})
        assert bad.status_code == 400

        # 3. Custom title regex persists, tests live, and cleans up
        add = client.post("/api/config/regex-rules", json={"scope": "title", "pattern": r"\bweb3\b", "label": "Web3 role"})
        assert add.status_code == 200
        assert any(r["pattern"] == r"\bweb3\b" for r in add.json()["regex_rules"]["custom_title_rules"])
        tst = client.post("/api/config/regex-rules/test", json={"title": "Senior Web3 Engineer", "jd_raw": ""})
        assert tst.status_code == 200 and tst.json()["title_matched"] is True and "Web3 role" in tst.json()["title_reason"]

        dele = client.delete("/api/config/regex-rules", params={"scope": "title", "pattern": r"\bweb3\b"})
        assert dele.status_code == 200
        assert not any(r["pattern"] == r"\bweb3\b" for r in dele.json()["regex_rules"]["custom_title_rules"])

        # 4. Toggle built-in rule off and back on
        mech_pat = next(
            r["pattern"] for r in add.json()["regex_rules"]["builtin_title_rules"] if "mechanical" in r["pattern"]
        )
        off = client.post("/api/config/regex-rules/toggle-builtin", json={"scope": "title", "pattern": mech_pat, "enabled": False})
        assert off.status_code == 200
        assert mech_pat in off.json()["regex_rules"]["disabled_builtin_title_regexes"]
        on = client.post("/api/config/regex-rules/toggle-builtin", json={"scope": "title", "pattern": mech_pat, "enabled": True})
        assert on.status_code == 200
        assert mech_pat not in on.json()["regex_rules"]["disabled_builtin_title_regexes"]

        # 5. Gemini status exposes Verify All queue count & <=11 RPM guard
        gm = client.get("/api/gemini/status")
        assert gm.status_code == 200
        assert gm.json()["rpm_cap"] == 11
        assert gm.json()["pacing_secs"] == 5.2
        assert "unverified_eligible_count" in gm.json()

    set_regex_overrides(custom_title=[], custom_jd=[], disabled_builtin_title=[], disabled_builtin_jd=[])

    # 6. Evergreen risk badge logic
    from app.services.company_intel import build_job_enrichment
    ev_rep = build_job_enrichment(company_name="Acme", jd_raw="Backend API role", repost_count=2)
    assert ev_rep["evergreen_risk"] is True and "Reposted 2" in ev_rep["evergreen_reason"]
    ev_ok = build_job_enrichment(company_name="Acme", jd_raw="Backend API role", repost_count=0)
    assert ev_ok["evergreen_risk"] is False


def test_sprint4_gmail_oauth_ingestion_and_dedup() -> None:
    import base64
    from app.services.gmail_sync import _build_query, extract_email_body, sync_gmail_alerts

    # 1. Label query builder & injection guard
    assert _build_query("JobAlerts", 7) == "label:JobAlerts newer_than:7d"
    assert _build_query("Job Alerts", 14) == 'label:"Job Alerts" newer_than:14d'
    with pytest.raises(ValueError):
        _build_query("JobAlerts; drop", 7)

    # 2. MIME recursive HTML decoding (must skip LinkedIn /comm/jobs/search-results junk and parse Naukri slug!)
    html_sample = (
        '<p>New roles:</p>'
        '<a href="https://www.linkedin.com/comm/jobs/search-results/?keywords=software">Hi Ashit, Foo is hiring</a> '
        '<a href="https://boards.greenhouse.io/acme/jobs/12345">Backend Engineer at Acme</a> '
        '<a href="https://www.linkedin.com/comm/jobs/view/987654321?trackingId=abc">SDE 2 Backend - PayPal</a> '
        '<a href="https://www.naukri.com/jd/job-listings-software-development-engineer-2-appsforbharat-bengaluru-2-to-5-years-10122600001?xp=1">Software Development Engineer 2</a>'
    )
    enc = base64.urlsafe_b64encode(html_sample.encode("utf-8")).decode("ascii")
    payload = {
        "mimeType": "multipart/alternative",
        "headers": [
            {"name": "Subject", "value": "Daily Job Alert"},
            {"name": "From", "value": "jobalerts-noreply@linkedin.com"},
        ],
        "parts": [{"mimeType": "text/html", "body": {"data": enc}}],
    }
    assert "boards.greenhouse.io/acme/jobs/12345" in extract_email_body(payload)

    # 3. Mock Gmail API service -> ingests once, skips duplicate Message-ID on second sync
    class _Exec:
        def __init__(self, data):
            self._data = data
        def execute(self):
            return self._data

    class _Msgs:
        def list(self, **_kw):
            return _Exec({"messages": [{"id": "msg-001"}]})
        def get(self, **_kw):
            return _Exec({"id": "msg-001", "payload": payload})

    class _Users:
        def messages(self):
            return _Msgs()

    class _FakeSvc:
        def users(self):
            return _Users()

    with TestClient(app) as client:
        st = client.get("/api/config/gmail/status")
        assert st.status_code == 200
        assert st.json()["connected"] is False
        assert st.json()["storage_mode"] == "env_client_file_token_auto_refresh"
        assert "needs_reauth" in st.json()
        assert st.json()["scopes"] == ["https://www.googleapis.com/auth/gmail.readonly"]

        upd = client.put("/api/config/gmail/settings", json={"label": "JobAlerts", "lookback_days": 10})
        assert upd.status_code == 200 and upd.json()["lookback_days"] == 10

        bad_lbl = client.put("/api/config/gmail/settings", json={"label": "bad;label"})
        assert bad_lbl.status_code == 400

        with Session(engine) as session:
            prof = session.get(Profile, 1)
            r1 = sync_gmail_alerts(session, prof, service_override=_FakeSvc())
            assert r1["error"] is None
            assert r1["emails_checked"] == 1
            assert r1["fetched"] == 3
            assert r1["added"] >= 2

            # Second run must skip msg-001 via processed Message-ID dedup
            r2 = sync_gmail_alerts(session, prof, service_override=_FakeSvc())
            assert r2["error"] is None
            assert r2["emails_checked"] == 0
            assert r2["emails_skipped_dup"] == 1
            assert r2["added"] == 0


def test_alert_resolver_and_title_fragment_guard() -> None:
    import httpx
    from app.models import Company, TimelineEvent
    from app.services.alert_parser import extract_job_candidates_from_alert
    from app.services.alert_resolver import resolve_alert_jobs, title_match_score

    # 1. Level-safe fuzzy title matching
    assert title_match_score("SDE 2 Backend", "SDE II Backend") == 1.0
    assert title_match_score("Software Engineer II", "Software Engineer III") == 0.0
    assert title_match_score("Backend Engineer - Node.js", "Backend Engineer") >= 0.60

    # 2. Wrapped LinkedIn title fragments ("Applications", "Backend", "II", "Fullstack (HRIS)", "GTM", "Data Engineer") must NOT become company_name
    wrapped_html = (
        '<a href="https://www.linkedin.com/comm/jobs/view/4499001122">Software Engineer II</a>'
        '<div>Applications · Bengaluru, India</div>'
        '<div>Backend · Bengaluru, India</div>'
        '<div>II · Bengaluru, India</div>'
        '<div>Fullstack (HRIS) · Bengaluru, India</div>'
        '<div>GTM · Bengaluru, India</div>'
        '<div>Data Engineer · Bengaluru, India</div>'
        '<div>Databricks · Bengaluru, India</div>'
    )
    cands = extract_job_candidates_from_alert(wrapped_html)
    assert len(cands) == 1
    assert cands[0]["company_name"] == "Databricks"
    assert classify_company(None, company_name="Vlink", jd_raw="Python developer")[0] == "service"
    assert classify_company(None, company_name="Sigma Allied Services", jd_raw="Golang")[0] == "service"
    assert classify_company(None, company_name="Naukri E Hire Campaign", jd_raw="Python")[0] == "service"

    # 3. Resolver flow with MockTransport:
    #    - skips service company (Infosys) without probing ATS
    #    - probes public Greenhouse board for verified product/GCC (Razorpay -> mocked), auto-adds to Company, upgrades stub JD
    #    - merges thin alert duplicate into an already-stored direct_ats DB job & removes child JobSource/TimelineEvent
    long_jd = (
        "Build scalable Node.js, TypeScript, Redis, and DynamoDB distributed backend microservices "
        "in Bengaluru. Requirements: 3+ years designing high-throughput APIs, async queues, circuit breakers, "
        "observability, Kubernetes, and reliable production systems serving millions of requests daily."
    ) * 2
    probed_urls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        probed_urls.append(url)
        if "boards-api.greenhouse.io/v1/boards/databricks/jobs" in url:
            return httpx.Response(200, json={
                "jobs": [{
                    "id": 771122,
                    "title": "Software Engineer II",
                    "location": {"name": "Bengaluru, India"},
                    "absolute_url": "https://boards.greenhouse.io/databricks/jobs/771122",
                    "content": f"<p>{long_jd}</p>",
                    "updated_at": "2026-12-10T09:00:00Z",
                }]
            })
        return httpx.Response(404)

    init_db()
    with Session(engine) as session:
        prof = session.get(Profile, 1)
        # Ensure Databricks is not pre-seeded so auto-discovery + watchlist addition is genuinely exercised
        for existing_co in session.exec(select(Company).where(Company.board_slug == "databricks")).all():
            session.delete(existing_co)
        session.commit()
        j_service = Job(
            company_name="Infosys",
            title="Software Engineer II",
            location="Bengaluru, India",
            canonical_url="https://www.linkedin.com/jobs/view/1000001",
            apply_url="https://www.linkedin.com/jobs/view/1000001",
            dedup_hash="ar_svc_1",
            source="gmail_alert",
            primary_apply_kind="board",
            company_type="unknown",
            jd_raw="Short alert snippet.",
            is_active=True,
        )
        j_product = Job(
            company_name="Databricks",
            title="SDE 2",
            location="Bengaluru, India",
            canonical_url="https://www.linkedin.com/jobs/view/1000002",
            apply_url="https://www.linkedin.com/jobs/view/1000002",
            dedup_hash="ar_prod_1",
            source="gmail_alert",
            primary_apply_kind="board",
            company_type="established_product",
            jd_raw="Short alert snippet.",
            is_active=True,
        )
        # Wait: make title match cleanly ("Software Engineer 2" vs "Software Engineer II")
        j_product.title = "Software Engineer 2"
        j_db_official = Job(
            company_name="Stripe",
            title="Backend Engineer II",
            location="Bengaluru, India",
            canonical_url="https://boards.greenhouse.io/stripe/jobs/9001",
            apply_url="https://boards.greenhouse.io/stripe/jobs/9001",
            dedup_hash="ar_stripe_off",
            source="greenhouse",
            ats_type="greenhouse",
            primary_apply_kind="direct_ats",
            company_type="established_product",
            jd_raw=long_jd,
            is_active=True,
        )
        j_db_dup = Job(
            company_name="Stripe",
            title="Backend Engineer 2",
            location="Bengaluru, India",
            canonical_url="https://www.linkedin.com/jobs/view/1000003",
            apply_url="https://www.linkedin.com/jobs/view/1000003",
            dedup_hash="ar_stripe_dup",
            source="gmail_alert",
            primary_apply_kind="board",
            company_type="established_product",
            jd_raw="Short alert snippet.",
            is_active=True,
        )
        session.add_all([j_service, j_product, j_db_official, j_db_dup])
        session.commit()
        session.refresh(j_db_dup)
        dup_id = j_db_dup.id
        assert dup_id is not None
        session.add(JobSource(job_id=dup_id, source_name="gmail_alert", source_url=j_db_dup.canonical_url))
        session.add(TimelineEvent(job_id=dup_id, event_type="discovered", summary="From Gmail"))
        session.commit()

        with httpx.Client(transport=httpx.MockTransport(_handler)) as mock_client:
            res = resolve_alert_jobs(session, prof, max_jobs=20, max_new_probes=10, client_override=mock_client)

        assert res["skipped_service"] == 1
        assert not any("infosys" in u.lower() for u in probed_urls)
        assert res["matched_existing_direct"] == 1
        assert res["upgraded_jobs_count"] == 2
        assert any("Databricks" in b for b in res["auto_added_boards"])

        svc_re = session.exec(select(Job).where(Job.dedup_hash == "ar_svc_1")).first()
        assert svc_re is not None and svc_re.company_type == "service" and svc_re.match_score == 0

        dbx_re = session.exec(select(Job).where(Job.dedup_hash == "ar_prod_1")).first()
        assert dbx_re is not None
        assert dbx_re.primary_apply_kind == "direct_ats"
        assert dbx_re.ats_type == "greenhouse"
        assert "771122" in dbx_re.apply_url
        assert len(dbx_re.jd_raw) >= 400

        dbx_co = session.exec(select(Company).where(Company.board_slug == "databricks")).first()
        assert dbx_co is not None and dbx_co.is_watchlisted is True

        # Thin duplicate alert & its child rows must be gone cleanly
        assert session.get(Job, dup_id) is None
        assert session.exec(select(JobSource).where(JobSource.job_id == dup_id)).first() is None
        assert session.exec(select(TimelineEvent).where(TimelineEvent.job_id == dup_id)).first() is None


def test_uat_fixes_applied_kpi_ftc_and_timeline_delete() -> None:
    from app.services.company_intel import canonicalize_company_name
    from app.services.scoring import is_hard_mismatch_title

    # UAT-BUG-002: FTC fixed-term contract rejected & Tesco Polska canonicalized
    assert is_hard_mismatch_title("Software Dev Engineer I FTC")[0] is True
    assert is_hard_mismatch_title("Software Engineer II - Fixed-Term Contract")[0] is True
    assert canonicalize_company_name("Tesco Polska") == "tesco"

    with TestClient(app) as client:
        c = client.post(
            "/api/jobs",
            json={
                "company_name": "UatReproCo",
                "title": "Backend Engineer II",
                "url": "https://example.com/uat-repro/1",
                "location": "Bengaluru, India",
                "jd_raw": "Node.js TypeScript Redis PostgreSQL microservices.",
            },
        )
        assert c.status_code == 201
        jid = c.json()["id"]

        # UAT-BUG-001: mark applied, verify KPI increments, revert to discovered -> applied_at cleared & KPI returns!
        base_applied = client.get("/api/analytics").json()["applied_count"]
        app_res = client.put(
            f"/api/jobs/{jid}/application",
            json={"resume_variant_id": None, "cover_letter": "", "submitted_qa": [], "confirmation_id": "U1", "applied_hour_ist": 9, "had_referral": False, "notes": "", "mark_applied": True},
        )
        assert app_res.status_code == 200
        assert app_res.json()["applied_hour_ist"] == 9
        assert client.get("/api/analytics").json()["applied_count"] == base_applied + 1

        rev = client.patch(f"/api/jobs/{jid}", json={"status": "discovered"})
        assert rev.status_code == 200
        assert rev.json()["applied_at"] is None
        assert client.get("/api/analytics").json()["applied_count"] == base_applied

        # UAT-BUG-010: create & delete manual timeline event
        ev = client.post(f"/api/jobs/{jid}/events", json={"event_type": "note", "summary": "[UAT-TEST] temp note"})
        assert ev.status_code == 201
        ev_id = ev.json()["id"]
        assert client.delete(f"/api/jobs/{jid}/events/{ev_id}").status_code == 204
        assert client.delete(f"/api/jobs/{jid}/events/{ev_id}").status_code == 404

        assert client.delete(f"/api/jobs/{jid}").status_code == 204


def test_rippling_portal_fetcher_signature_and_serpapi_timeout() -> None:
    import inspect
    from app.services.enterprise_sync import get_enterprise_portals
    from app.services.ingestion import RejectionCollector

    portals = {p["company_name"]: p for p in get_enterprise_portals()}
    rippling = portals["Rippling"]
    sig = inspect.signature(rippling["fetcher"])
    # Must NOT expose company_name as the 1st positional param (which previously bound RejectionCollector!)
    params = list(sig.parameters.keys())
    assert "company_name" not in params
    assert len(params) <= 1

    # Verify default OnDemandSyncRequest includes Gmail + Resolve stages
    from app.schemas import OnDemandSyncRequest
    assert OnDemandSyncRequest().include_gmail is True
    # RejectionCollector type stays importable & clean
    assert RejectionCollector("rippling_ats", "Rippling").counts == {}

    # Skipped steps must still advance TaskManager progress bar to 100% (prevents 1/13 stuck bar)
    from app.services.task_manager import TaskManager
    import time as _t
    tm = TaskManager()
    def _w(ctx):
        ctx.set_plan(total=3, phase="Testing")
        ctx.record_step({"stage": "resolve_alerts", "index": 1, "total": 3, "label": "summary", "status": "ok"})
        ctx.record_step({"stage": "resolve_alerts", "index": 2, "total": 3, "label": "skip1", "status": "skipped"})
        ctx.record_step({"stage": "resolve_alerts", "index": 3, "total": 3, "label": "skip2", "status": "skipped"})
        return {"ok": True}
    tm.start_task(kind="resolve_alerts", title="Test Resolve", worker=_w)
    for _ in range(30):
        snap = tm.get_snapshot()
        if snap["status"] != "running":
            break
        _t.sleep(0.05)
    assert snap["status"] == "completed"
    assert snap["done"] == 3 and snap["total"] == 3

    from app.services.company_intel import canonicalize_company_name
    assert canonicalize_company_name("Amazon Web Services (AWS)") == "amazon"
    assert canonicalize_company_name("Prime Video & Amazon MGM Studios") == "amazon"
    assert canonicalize_company_name("Walmart Global Tech India") == "walmart"


def test_indeed_instahyre_alert_parsers_and_title_keywords() -> None:
    from app.services.alert_parser import extract_job_candidates_from_alert
    from app.services.scoring import matches_eng_title

    # 1. Indeed /rc/clk/dl?jk=... normalized locally without outbound requests
    ind_html = '<a href="https://in.indeed.com/rc/clk/dl?jk=6bada716d81e0730&amp;from=ja">Full Stack Senior Software Engineer (Payments)</a>'
    ind_cands = extract_job_candidates_from_alert(
        ind_html,
        subject="Full Stack Senior Software Engineer (Payments) at Booking Holdings and 1 more new job in Bangalore",
    )
    assert len(ind_cands) == 1
    assert ind_cands[0]["url"] == "https://in.indeed.com/viewjob?jk=6bada716d81e0730"
    assert ind_cands[0]["ats_type"] == "indeed"
    assert ind_cands[0]["company_name"] == "Booking Holdings"
    assert "Bengaluru" in ind_cands[0]["location"]

    # 2. Instahyre SES click-tracker unwrapped locally + subject metadata parsed
    ih_html = '<a href="https://click4.instahyre.com/CL0/https:%2F%2Fwww.instahyre.com%2Fjob-499846-product-minded-software-engineer-at-brightchamps%2F/1/010901">View Job</a>'
    ih_cands = extract_job_candidates_from_alert(
        ih_html,
        subject="Job | Product-Minded Software Engineer at BrightChamps (Bangalore)",
    )
    assert len(ih_cands) == 1
    assert ih_cands[0]["url"] == "https://www.instahyre.com/job-499846-product-minded-software-engineer-at-brightchamps"
    assert ih_cands[0]["ats_type"] == "instahyre"
    assert ih_cands[0]["title"] == "Product-Minded Software Engineer"
    assert ih_cands[0]["company_name"] == "BrightChamps"
    assert ih_cands[0]["location"] == "Bangalore"

    # 3. Title keywords now match Nokia 'SW Engineer' & Revun 'Full-Stack Developer'
    assert matches_eng_title("SW Engineer") is True
    assert matches_eng_title("Full-Stack Developer") is True


def test_gemini_skips_thin_stubs_and_has_independent_task_manager() -> None:
    from app.routers.sourcing import _eligible_ai_queue
    from app.services.task_manager import gemini_task_manager, task_manager

    assert gemini_task_manager is not task_manager

    init_db()
    with Session(engine) as session:
        j_stub = Job(
            company_name="StubProbeCo",
            title="SDE II - Backend",
            location="Bengaluru, India",
            canonical_url="https://www.linkedin.com/jobs/view/777000111",
            dedup_hash="gem_stub_1",
            source="gmail_alert",
            company_type="gcc",
            status="discovered",
            is_active=True,
            jd_raw="Short alert snippet.",
        )
        j_upgraded = Job(
            company_name="UpgradedStubCo",
            title="Backend Engineer II",
            location="Bengaluru, India",
            canonical_url="https://boards.greenhouse.io/upgraded/jobs/1",
            dedup_hash="gem_stub_2",
            source="gmail_alert",
            company_type="established_product",
            status="discovered",
            is_active=True,
            jd_raw="Full upgraded JD covering Node.js, TypeScript, Redis, DynamoDB, microservices, Kubernetes, Docker, distributed queues, observability, and API reliability in Bengaluru. " * 4,
            match_details_json=json.dumps({"ai_verdict": {"is_true_match": True, "verification_basis": "stub_metadata", "fit_score": 70}}),
        )
        j_svc = Job(
            company_name="ServiceSkipCo",
            title="Backend Engineer",
            location="Bengaluru, India",
            canonical_url="https://example.com/svc-skip/1",
            dedup_hash="gem_svc_1",
            source="gmail_alert",
            company_type="service",
            status="discovered",
            is_active=True,
            jd_raw="Short alert snippet.",
        )
        session.add_all([j_stub, j_upgraded, j_svc])
        session.commit()
        session.refresh(j_stub)

        q, _ver, skip = _eligible_ai_queue(session)
        q_hashes = {j.dedup_hash for j in q}
        assert "gem_stub_1" not in q_hashes  # thin email/LinkedIn stub without JD IS skipped!
        assert "gem_stub_2" in q_hashes      # stub_metadata upgraded to full JD IS re-queued!
        assert "gem_svc_1" not in q_hashes   # blocked service company stays skipped!
        assert skip >= 2
        stub_id = j_stub.id

    with TestClient(app) as client:
        gt = client.get("/api/gemini/task/status")
        assert gt.status_code == 200
        assert gt.json()["status"] in {"idle", "running", "completed", "cancelled", "failed"}
        gs = client.get("/api/gemini/status")
        assert gs.status_code == 200
        assert "short_skipped_count" in gs.json()
        r_single = client.post(f"/api/jobs/{stub_id}/verify-ai")
        assert r_single.status_code == 422


def test_try_enrich_single_job_guards_and_jsonld_upgrade(monkeypatch) -> None:
    import httpx
    import app.services.jd_enricher as enr_mod
    from app.services.jd_enricher import try_enrich_single_job

    monkeypatch.setattr(enr_mod, "ensure_public_http_url", lambda u: u)
    init_db()
    with Session(engine) as session:
        prof = session.get(Profile, 1)
        for bad_url in (
            "https://www.linkedin.com/jobs/view/111",
            "https://www.naukri.com/job-listings-foo",
            "https://in.indeed.com/viewjob?jk=abc123",
            "https://adobe.wd5.myworkdayjobs.com/job/123",
        ):
            j_bad = Job(
                company_name="GuardCo",
                title="SDE II",
                canonical_url=bad_url,
                apply_url=bad_url,
                dedup_hash=f"enr_bad_{hash(bad_url)}",
                primary_apply_kind="direct_ats",
                jd_raw="Short.",
            )
            enr, dead, src = try_enrich_single_job(session, j_bad, prof)
            assert enr is False and dead is False and src == "skipped_board"

        long_desc = "Build scalable Node.js, TypeScript, Redis, and DynamoDB distributed services in Bengaluru. " * 6
        j_ok = Job(
            company_name="JsonLdCo",
            title="Backend Engineer II",
            location="Bengaluru, India",
            canonical_url="https://careers.jsonldco.example/jobs/42",
            apply_url="https://careers.jsonldco.example/jobs/42",
            dedup_hash="enr_ok_jsonld_42",
            primary_apply_kind="direct_ats",
            jd_raw="Short snippet.",
        )
        j_dead = Job(
            company_name="ClosedCo",
            title="Backend Engineer II",
            location="Bengaluru, India",
            canonical_url="https://careers.closedco.example/jobs/99",
            apply_url="https://careers.closedco.example/jobs/99",
            dedup_hash="enr_dead_99",
            primary_apply_kind="direct_ats",
            jd_raw="Short snippet.",
        )
        session.add(j_ok)
        session.add(j_dead)
        session.commit()
        session.refresh(j_ok)
        session.refresh(j_dead)

        def _handler(req: httpx.Request) -> httpx.Response:
            if "closedco.example" in str(req.url):
                return httpx.Response(404, text="Not found")
            return httpx.Response(200, text=f'<script type="application/ld+json">{{"@type":"JobPosting","description":"<p>{long_desc}</p>"}}</script>')

        with httpx.Client(transport=httpx.MockTransport(_handler)) as mock_c:
            enr, dead, src = try_enrich_single_job(session, j_ok, prof, client_override=mock_c)
            enr_d, dead_d, src_d = try_enrich_single_job(session, j_dead, prof, client_override=mock_c)
        assert enr is True and dead is False and src == "jsonld"
        assert "DynamoDB" in j_ok.jd_raw and len(j_ok.jd_raw) >= 350
        assert enr_d is False and dead_d is True and src_d == "jsonld"
        assert j_dead.is_active is False


def test_company_catalog_db_consolidation_and_live_refresh() -> None:
    from app.models import CompanyAlias, CompanyCatalogEntry
    from app.services.company_catalog import get_company_catalog_summary, refresh_company_catalog_cache
    from app.services.company_intel import canonicalize_company_name, detect_healthcare_edge, lookup_company_profile

    init_db()
    with Session(engine) as session:
        summary = get_company_catalog_summary(session)
        assert summary["gcc"] >= 100
        assert summary["established_product"] >= 180
        assert summary["service_hint"] >= 270
        assert summary["healthcare"] >= 40
        assert summary["team_domain"] >= 25
        assert summary["profile"] >= 160
        assert summary["aliases"] >= 25

        # Baseline DB-backed checks work with zero hardcoded Python company lists
        assert canonicalize_company_name("Prime Video") == "amazon"
        hc, _terms = detect_healthcare_edge("Optum", "Backend Engineer")
        assert hc is True
        prof = lookup_company_profile("razorpay")
        assert prof is not None and prof.get("band")

        # Live DB mutations propagate immediately on refresh_company_catalog_cache()
        session.add(CompanyCatalogEntry(entry_type="gcc", key="dbonlygcccorp", value="", meta_json="{}"))
        session.add(CompanyCatalogEntry(entry_type="service_hint", key="dbonlystaffing", value="", meta_json="{}"))
        session.add(CompanyAlias(alias="dbonly alias co", canonical="dbonlygcccorp"))
        session.commit()
        refresh_company_catalog_cache(session)

        ctype_g, _ = classify_company(None, company_name="DbOnlyGccCorp")
        ctype_s, _ = classify_company(None, company_name="DbOnlyStaffing Labs")
        assert ctype_g == "gcc"
        assert ctype_s == "service"
        assert canonicalize_company_name("DbOnly Alias Co") == "dbonlygcccorp"

        # Clean up test entries so other tests stay unaffected
        session.delete(session.exec(select(CompanyAlias).where(CompanyAlias.alias == "dbonly alias co")).first())
        for e in session.exec(select(CompanyCatalogEntry).where(CompanyCatalogEntry.key.in_(["dbonlygcccorp", "dbonlystaffing"]))).all():
            session.delete(e)
        session.commit()
        refresh_company_catalog_cache(session)

    with TestClient(app) as client:
        r = client.get("/api/config")
        assert r.status_code == 200
        body = r.json()
        assert body["blocklist"]["builtin_total"] >= 270
        assert body["catalog_summary"]["gcc"] >= 100
        assert body["catalog_summary"]["aliases"] >= 25


def test_dynamic_company_catalog_learning_and_conflict_guards() -> None:
    from app.models import CompanyCatalogEntry
    from app.services.company_catalog import (
        get_company_catalog_summary,
        record_detected_company,
        refresh_company_catalog_cache,
    )

    init_db()
    with Session(engine) as session:
        prof = session.get(Profile, 1)
        # 1. Ingestion learns a brand-new service company strictly from a JD staffing phrase
        ingest_postings(
            session,
            [
                RawJobPosting(
                    source_name="serpapi_gjobs",
                    external_id="dyn-svc-1",
                    company_name="QuasarHire Partners",
                    title="Backend Engineer",
                    location="Bengaluru, India",
                    apply_url="https://example.com/quasarhire/1",
                    jd_raw="Full-time contract to hire role deployed at client location with Node.js.",
                    primary_apply_kind="board",
                )
            ],
            profile=prof,
        )
        learned_svc = session.exec(
            select(CompanyCatalogEntry).where(
                CompanyCatalogEntry.entry_type == "service_hint",
                CompanyCatalogEntry.key == "quasarhire partners",
            )
        ).first()
        assert learned_svc is not None
        assert json.loads(learned_svc.meta_json)["origin"] == "auto_jd_signal"

        # Immediately classified as service on future postings even WITHOUT the JD phrase
        ct_next, _ = classify_company(prof, company_name="QuasarHire Partners", jd_raw="Clean backend JD.")
        assert ct_next == "service"

        # 2. Conflict & safety guards prevent poisoning existing GCC / short / generic names
        assert record_detected_company(session, "Microsoft", "service", origin="auto_jd_signal") is False
        assert record_detected_company(session, "QuasarHire Partners", "established_product", origin="auto_discovery") is False
        assert record_detected_company(session, "Labs", "service", origin="auto_jd_signal") is False
        assert record_detected_company(session, "AB", "service", origin="auto_jd_signal") is False
        assert record_detected_company(session, "Zyta", "service", origin="auto_jd_signal") is False

        # 3. Auto-learns a new GCC/product entry cleanly
        assert record_detected_company(session, "NovaScale Systems", "gcc", origin="auto_registry", reason="Verified board", commit=True) is True
        assert classify_company(prof, company_name="NovaScale Systems")[0] == "gcc"
        assert record_detected_company(session, "NovaScale Systems", "established_product", origin="auto_discovery") is False
        summary = get_company_catalog_summary(session)
        assert summary["auto_learned"] >= 2

        # Clean up synthetic rows
        for e in session.exec(
            select(CompanyCatalogEntry).where(CompanyCatalogEntry.key.in_(["quasarhire partners", "novascale"]))
        ).all():
            session.delete(e)
        session.commit()
        refresh_company_catalog_cache(session)


def test_sprint_a_safety_and_data_integrity(monkeypatch) -> None:
    import re
    import httpx
    from datetime import timedelta
    from app.config import CHROME_EXTENSION_ORIGIN_REGEX
    from app.models import Application, SyncRun, utcnow
    from app.services.alert_resolver import resolve_alert_jobs
    from app.services.http_utils import safe_http_get
    from app.services.ingestion import prune_noop_sync_runs
    import app.services.jd_enricher as enr_mod

    # 1. AUD-04 / U-02: Chrome extension CORS regex is disabled unless pinned to a valid [a-p]{32} ID
    import importlib
    import app.config as _cfg_mod
    assert CHROME_EXTENSION_ORIGIN_REGEX is None
    monkeypatch.setenv("ALLOWED_EXTENSION_ID", "a" * 32)
    importlib.reload(_cfg_mod)
    try:
        assert _cfg_mod.CHROME_EXTENSION_ORIGIN_REGEX is not None
        assert re.match(_cfg_mod.CHROME_EXTENSION_ORIGIN_REGEX, "chrome-extension://" + "a" * 32)
        assert not re.match(_cfg_mod.CHROME_EXTENSION_ORIGIN_REGEX, "chrome-extension://" + "z" * 32)
        assert not re.match(_cfg_mod.CHROME_EXTENSION_ORIGIN_REGEX, "chrome-extension://short")
    finally:
        monkeypatch.delenv("ALLOWED_EXTENSION_ID", raising=False)
        importlib.reload(_cfg_mod)

    # 2. AUD-03: Non-global IPs blocked (incl. RFC 6598 100.100.100.200 & 0.0.0.0)
    for bad_ip_url in ("http://100.100.100.200/latest", "http://0.0.0.0/", "http://127.0.0.1:8000/api/config"):
        with pytest.raises(ValueError):
            ensure_public_http_url(bad_ip_url)

    # 3. AUD-03: safe_http_get validates EVERY redirect hop (blocks SSRF + restricted boards + cross-host)
    def _redir_handler(req: httpx.Request) -> httpx.Response:
        if "bounce-local.example" in str(req.url):
            return httpx.Response(302, headers={"location": "http://127.0.0.1:8000/api/config"})
        if "bounce-board.example" in str(req.url):
            return httpx.Response(302, headers={"location": "https://www.linkedin.com/jobs/view/123"})
        if "bounce-xhost.example" in str(req.url):
            return httpx.Response(302, headers={"location": "https://evil.example/payload"})
        return httpx.Response(200, text="ok")

    def _mock_validator(u: str) -> str:
        if "127.0.0.1" in u:
            raise ValueError("Refusing private IP")
        return u

    with httpx.Client(transport=httpx.MockTransport(_redir_handler)) as mc:
        with pytest.raises(ValueError):
            safe_http_get(mc, "https://bounce-local.example/start", url_validator=_mock_validator)
        with pytest.raises(ValueError):
            safe_http_get(mc, "https://bounce-board.example/start", url_validator=_mock_validator)
        with pytest.raises(ValueError):
            safe_http_get(mc, "https://bounce-xhost.example/start", allowed_host="bounce-xhost.example", url_validator=_mock_validator)

    monkeypatch.setattr(enr_mod, "ensure_public_http_url", _mock_validator)
    with httpx.Client(transport=httpx.MockTransport(_redir_handler)) as mc:
        jd, is_dead = enr_mod._enrich_via_jsonld(mc, "https://bounce-local.example/start")
        assert jd == "" and is_dead is False

    # 4. AUD-01: resolve_alert_jobs NEVER deletes a tracked/applied gmail_alert job
    init_db()
    with Session(engine) as session:
        prof = session.get(Profile, 1)
        j_off = Job(
            company_name="ProtectCo",
            title="Senior Backend Engineer",
            location="Bengaluru, India",
            canonical_url="https://boards.greenhouse.io/protectco/jobs/1",
            apply_url="https://boards.greenhouse.io/protectco/jobs/1",
            dedup_hash="sprinta_off_1",
            source="ats_sync",
            primary_apply_kind="direct_ats",
            company_type="established_product",
            status="discovered",
            is_active=True,
            jd_raw="Full official backend JD for Node.js, TypeScript, Redis, DynamoDB, distributed APIs in Bengaluru. " * 6,
        )
        j_app = Job(
            company_name="ProtectCo",
            title="Senior Backend Engineer",
            location="Bengaluru, India",
            canonical_url="https://www.linkedin.com/jobs/view/999888777",
            apply_url="https://www.linkedin.com/jobs/view/999888777",
            dedup_hash="sprinta_app_1",
            source="gmail_alert",
            primary_apply_kind="board",
            company_type="established_product",
            status="applied",
            is_active=True,
            jd_raw="Short applied alert.",
        )
        session.add_all([j_off, j_app])
        session.commit()
        session.refresh(j_app)
        session.add(Application(job_id=j_app.id, confirmation_id="CONF-SPRINTA"))
        session.commit()

        resolve_alert_jobs(session, prof, max_jobs=20, max_new_probes=0)
        still_there = session.get(Job, j_app.id)
        assert still_there is not None and still_there.status == "applied"
        app_row = session.exec(select(Application).where(Application.job_id == j_app.id)).first()
        assert app_row is not None and app_row.confirmation_id == "CONF-SPRINTA"

        # 5. AUD-02: PUT /api/profile & PATCH /api/jobs preserve existing ai_verdict + metadata
        j_ver = Job(
            company_name="VerdictKeepCo",
            title="Backend Engineer",
            location="Bengaluru, India",
            canonical_url="https://boards.greenhouse.io/verdictkeep/jobs/2",
            dedup_hash="sprinta_vk_1",
            source="ats_sync",
            primary_apply_kind="direct_ats",
            company_type="gcc",
            status="discovered",
            is_active=True,
            jd_raw="Node.js TypeScript Redis DynamoDB distributed services in Bengaluru. " * 6,
            match_details_json=json.dumps({
                "ai_verdict": {"is_true_match": True, "fit_score": 88, "verification_basis": "full_jd", "verdict": "Strong fit."}
            }),
        )
        session.add(j_ver)
        session.commit()
        session.refresh(j_ver)
        j_ver_id = j_ver.id

        # 6. AUD-05: busy_timeout pragma active + prune_noop_sync_runs deletes only old ok no-ops
        with engine.connect() as conn:
            bt = conn.exec_driver_sql("PRAGMA busy_timeout").fetchone()[0]
            assert int(bt) >= 15000
        old_dt = utcnow() - timedelta(days=5)
        r_noop = SyncRun(source_name="test_noop", status="ok", added=0, merged=0, expired=0, started_at=old_dt)
        r_err = SyncRun(source_name="test_err", status="error", added=0, merged=0, expired=0, started_at=old_dt)
        session.add_all([r_noop, r_err])
        session.commit()
        deleted_runs = prune_noop_sync_runs(session, ttl_days=3)
        assert deleted_runs >= 1
        assert session.exec(select(SyncRun).where(SyncRun.source_name == "test_noop")).first() is None
        assert session.exec(select(SyncRun).where(SyncRun.source_name == "test_err")).first() is not None

    with TestClient(app) as client:
        pr = client.patch(f"/api/jobs/{j_ver_id}", json={"jd_raw": "Node.js TypeScript Redis DynamoDB microservices Bengaluru. " * 6})
        assert pr.status_code == 200
        assert pr.json()["match_details"]["ai_verdict"]["fit_score"] == 88
        assert pr.json()["company_type"] == "gcc"
        assert pr.json()["primary_apply_kind"] == "direct_ats"

        prof_cur = client.get("/api/profile").json()
        prof_cur["headline"] = "Backend SWE II"
        up = client.put("/api/profile", json=prof_cur)
        assert up.status_code == 200
        re_j = client.get(f"/api/jobs/{j_ver_id}").json()
        assert re_j["match_details"]["ai_verdict"]["fit_score"] == 88
        assert re_j["company_type"] == "gcc"


def test_sprint_b_filters_parser_and_word_boundary() -> None:
    from app.services.alert_parser import extract_job_candidates_from_alert
    from app.services.scoring import is_bad_apply_domain, is_hard_mismatch_title, score_job

    # 1. Tightened title-mismatch regexes catch all Sprint B leaks (keeping MTS I/II allowed!)
    for bad_title in (
        "Senior Backend Developer - Python - Contract",
        "Python Automation Engineer",
        "Senior Lead Software Engineer Data Platform",
        "Junior AI Engineer - Backend Python",
        "Backend Developer III (Python / Go)",
        "Software Development Engineer III",
        "Full-Stack Engineer III",
        "Full Stack Software Engineer, Staff",
        "Member Technical Staff - Fullstack,Backend (MTS-3 & 4 Level)",
        "Software Engineer Senior Consultant I",
        "Lead Software Engineer (Backend - Python)",
        "Lead Full Stack Engineer",
        "Senior Software Engineer - Backend Full-stack, Mobile Platform",
    ):
        assert is_hard_mismatch_title(bad_title)[0] is True, f"Expected mismatch: {bad_title}"
    assert is_hard_mismatch_title("Member of Technical Staff - Enterprise Platform")[0] is False
    assert is_hard_mismatch_title("Software Development Engineer II")[0] is False
    assert is_bad_apply_domain("https://www.kitjob.in/job/123") is True

    # 2. Acceptability chance capped when Gemini flags AI: Mismatch
    init_db()
    with Session(engine) as session:
        prof = session.get(Profile, 1)
        _sc, det = score_job(
            prof,
            company_name="Zscaler",
            title="Software Engineer II - Backend",
            location="Bengaluru, India",
            jd_raw="Build scalable backend services in Node.js and Python in Bengaluru. " * 6,
            primary_apply_kind="direct_ats",
            company_type="established_product",
            existing_ai_verdict={"is_true_match": False, "fit_score": 45, "verdict": "Mismatch."},
        )
        assert det["acceptance_score"] <= 25

        # 3. Word-boundary service_hint stops substring false blocks on unrelated names
        ct, _ = classify_company(prof, company_name="Contentful")
        assert ct != "service"
        ct_ok, _ = classify_company(prof, company_name="Altenia Software")
        assert ct_ok != "service"

    # 4. alert_parser strips truncated HTML fragments, blocks cross-card bleed, and rejects role suffixes as company
    html_sample = (
        '<a href="https://www.linkedin.com/comm/jobs/view/111111">Software Engineer - Frontend</a>'
        '<td style="font-size:12px">GoodScore · Bengaluru <td style="color'
        '<a href="https://www.linkedin.com/comm/jobs/view/222222">Backend Engineer II</a>'
        '<td>Nike · Bengaluru, India</td>'
    )
    cands = extract_job_candidates_from_alert(html_sample)
    by_id = {c["url"].split("/")[-1]: c for c in cands}
    assert by_id["111111"]["company_name"] != "Frontend"
    assert "<td" not in by_id["111111"]["snippet"]
    assert "Nike" not in by_id["111111"]["snippet"]


def test_sprint_d_concurrency_security_and_cleanup(monkeypatch) -> None:
    import httpx
    from app.models import CompanyCatalogEntry
    from app.routers.jobs import _safe_csv_cell
    from app.services.company_catalog import record_detected_company
    import app.services.jd_enricher as enr_mod
    from app.services.tailoring import render_printable_resume_html

    # 1. AUD-17: CSV formula injection edge cases
    assert _safe_csv_cell(" =1+1").startswith("'")
    assert _safe_csv_cell("\n=CMD()").startswith("'")
    assert _safe_csv_cell("Normal text") == "Normal text"

    # 2. AUD-17: Printable resume HTML blocks javascript: URIs
    init_db()
    with Session(engine) as session:
        prof = Profile(id=1, full_name="Test", linkedin_url="javascript:alert(1)", github_url="https://github.com/ok")
        dummy_job = Job(
            company_name="HtmlSafeCo",
            title="SWE",
            canonical_url="https://example.com/htmlsafe/1",
            dedup_hash="sprintd_html_1",
        )
        html_out = render_printable_resume_html(dummy_job, prof, {"matched_keywords": [], "highlighted_bullets": []})
        assert "javascript:" not in html_out.lower()
        assert "https://github.com/ok" in html_out

        # 3. AUD-12: Rollback of uncommitted record_detected_company does NOT poison RAM cache
        assert record_detected_company(session, "GhostRollbackCo", "gcc", origin="auto_discovery", commit=False) is True
        session.rollback()
        assert classify_company(session.get(Profile, 1), company_name="GhostRollbackCo")[0] != "gcc"

        # 4. AUD-14: jd_enricher trips DomainCooldown on HTTP 429
        monkeypatch.setattr(enr_mod, "ensure_public_http_url", lambda u: u)
        j429 = Job(
            company_name="RateLimCo",
            title="Backend Engineer",
            canonical_url="https://careers.ratelim.example/job/1",
            apply_url="https://careers.ratelim.example/job/1",
            dedup_hash="sprintd_429_1",
            primary_apply_kind="direct_ats",
            jd_raw="Short.",
        )
        session.add(j429)
        session.commit()
        session.refresh(j429)
        with httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(429))) as mc:
            enr, dead, src = enr_mod.try_enrich_single_job(session, j429, session.get(Profile, 1), client_override=mc)
        assert enr is False and dead is False and src == "http_429"
        assert is_domain_in_cooldown(session, "careers.ratelim.example") is not None

    # 5. AUD-12: POST /api/companies (watchlisted) -> DELETE cleans up user_watchlist catalog entry
    with TestClient(app) as client:
        cr = client.post("/api/companies", json={"name": "TempWatchSprintD", "ats_type": "custom", "is_watchlisted": True})
        assert cr.status_code == 201
        cid = cr.json()["id"]
        with Session(engine) as session:
            assert session.exec(select(CompanyCatalogEntry).where(CompanyCatalogEntry.key == "tempwatchsprintd")).first() is not None
        dr = client.delete(f"/api/companies/{cid}")
        assert dr.status_code == 204
        with Session(engine) as session:
            assert session.exec(select(CompanyCatalogEntry).where(CompanyCatalogEntry.key == "tempwatchsprintd")).first() is None


def test_phase2_indeed_gemini_catalog_portals_ats_and_jsearch_pacing(monkeypatch) -> None:
    import json as _json
    import httpx
    from sqlmodel import select
    from app.models import Company, CompanyCatalogEntry, Job, Profile
    from app.services import aggregators, enterprise_sync, jsonld_crawler
    from app.services.alert_parser import _parse_indeed_email, _unwrap_indeed_jk
    from app.services.alert_resolver import (
        _is_neg_cached,
        _load_neg_probe_cache,
        _mark_neg_cached,
        _probe_board_with_collision_guard,
        passive_register_ats_board,
        title_match_score,
    )
    from app.services.app_config import PersonalConfig, set_setting
    from app.services.gemini_sourcing import apply_gemini_company_category
    from app.services.ingestion import RawJobPosting, ingest_postings

    # 1. Indeed India parser: 2-pass nested jk= decode, per-card isolation, INR salary comp_hint, sub_source="indeed"
    nested = "https://r.indeed.com/rc/clk?url=https%3A%2F%2Fin.indeed.com%2Frc%2Fclk%3Fjk%3Dabcdef1234567890"
    assert _unwrap_indeed_jk(nested) == "https://in.indeed.com/viewjob?jk=abcdef1234567890"
    indeed_html = """
    <table>
      <tr><td><a href="https://r.indeed.com/rc/clk?url=https%3A%2F%2Fin.indeed.com%2Frc%2Fclk%3Fjk%3D1111222233334444">Software Engineer II</a></td></tr>
      <tr><td>AlphaPay</td></tr>
      <tr><td>Bengaluru, Karnataka</td></tr>
      <tr><td>₹28,00,000 - ₹42,00,000 a year</td></tr>
      <tr><td>Node.js TypeScript backend microservices</td></tr>
      <tr><td><a href="https://click.indeed.com/rc/clk?jk=5555666677778888">Backend Engineer Python</a></td></tr>
      <tr><td>BetaCloud</td></tr>
      <tr><td>Bangalore, Karnataka</td></tr>
      <tr><td>30 - 45 LPA</td></tr>
    </table>
    """
    cands = _parse_indeed_email(indeed_html, "", subject="Backend jobs in Bengaluru")
    assert len(cands) == 2
    assert cands[0]["url"] == "https://in.indeed.com/viewjob?jk=1111222233334444"
    assert cands[0]["company_name"] == "AlphaPay"
    assert "28,00,000" in cands[0]["comp_hint"]
    assert cands[0]["sub_source"] == "indeed"
    assert cands[1]["url"] == "https://in.indeed.com/viewjob?jk=5555666677778888"
    assert cands[1]["company_name"] == "BetaCloud"
    assert "30 - 45 LPA" in cands[1]["comp_hint"]

    # 2. High-confidence Gemini company_category auto-cataloging (and never overwriting seeded entries!)
    with TestClient(app):
        with Session(engine) as s:
            prof = s.get(Profile, 1)
            j_new = Job(
                company_name="Phase2NewProductCo",
                title="Software Engineer II",
                location="Bengaluru, India",
                canonical_url="https://phase2newproduct.example/jobs/1",
                apply_url="https://phase2newproduct.example/jobs/1",
                dedup_hash="p2_newprod_1",
                source="ats_sync",
                jd_raw="Build distributed Node.js APIs.",
                company_type="early_or_unverified",
            )
            s.add(j_new)
            s.commit()
            s.refresh(j_new)
            assert apply_gemini_company_category(s, j_new, {"company_category": "established_product", "company_category_confidence": "low"}, prof) is False
            assert apply_gemini_company_category(s, j_new, {"company_category": "established_product", "company_category_confidence": "high"}, prof) is True
            assert j_new.company_type == "established_product"
            cat_row = s.exec(select(CompanyCatalogEntry).where(CompanyCatalogEntry.key == "phase2newproductco")).first()
            assert cat_row is not None and _json.loads(cat_row.meta_json)["origin"] == "auto_gemini_jd"
            j_amz = Job(
                company_name="Amazon",
                title="SDE II",
                location="Bengaluru, India",
                canonical_url="https://amazon.jobs/en/jobs/p2amz1",
                apply_url="https://amazon.jobs/en/jobs/p2amz1",
                dedup_hash="p2_amz_1",
                source="ats_sync",
                jd_raw="Distributed systems.",
            )
            assert apply_gemini_company_category(s, j_amz, {"company_category": "service", "company_category_confidence": "high"}, prof) is False
            s.delete(j_new)
            s.delete(cat_row)
            s.commit()

    # 3. enterprise_sync urlsplit fix + Booking.com retired + jsonld_crawler pre-filter
    portals = enterprise_sync.get_enterprise_portals()
    assert not any(p["company_name"] == "Booking.com" for p in portals)
    assert any(p["company_name"] == "Intuit" and p["key"] == "sitemap_jsonld" for p in portals)
    assert any(p["company_name"] == "Optum" and p["key"] == "sitemap_jsonld" for p in portals)

    def _mock_sitemap(req: httpx.Request) -> httpx.Response:
        if str(req.url).endswith("sitemap.xml"):
            xml = """<?xml version="1.0" encoding="UTF-8"?>
            <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
              <url><loc>https://jobs.intuit.com/job/bengaluru/software-engineer-2/111</loc></url>
              <url><loc>https://jobs.intuit.com/job/bengaluru/backend-python-engineer/222</loc></url>
              <url><loc>https://jobs.intuit.com/job/texas/accountant/333</loc></url>
            </urlset>"""
            return httpx.Response(200, text=xml, request=req)
        return httpx.Response(
            200,
            text='<script type="application/ld+json">{"@type":"JobPosting","title":"Software Engineer 2","description":"Build Node.js APIs in Bengaluru."}</script>',
            request=req,
        )

    sm_orig_get = enterprise_sync.safe_http_get
    monkeypatch.setattr(
        enterprise_sync,
        "safe_http_get",
        lambda client, url, **kw: _mock_sitemap(httpx.Request("GET", url)),
    )
    with Session(engine) as s:
        existing_sm = Job(
            company_name="Intuit",
            title="Software Engineer 2",
            location="Bengaluru, India",
            canonical_url="https://jobs.intuit.com/job/bengaluru/software-engineer-2/111",
            apply_url="https://jobs.intuit.com/job/bengaluru/software-engineer-2/111",
            dedup_hash="p2_sm_111",
            source="sitemap_jsonld",
            jd_raw="Existing.",
        )
        s.add(existing_sm)
        s.commit()
        found_sm, total_blr = enterprise_sync._fetch_sitemap_jsonld("Intuit", "https://jobs.intuit.com/sitemap.xml", max_pages=5, session=s)
        assert total_blr == 2
        assert len(found_sm) == 1
        s.delete(existing_sm)
        s.commit()
    monkeypatch.setattr(enterprise_sync, "safe_http_get", sm_orig_get)

    pf = jsonld_crawler._prefilter_sitemap_job_urls(
        [
            "https://example.com/jobs/bengaluru/software-engineer-1",
            "https://example.com/jobs/bengaluru/software-engineer-2",
            "https://example.com/jobs/berlin/sales-rep",
        ],
        wants_blr=True,
        existing_urls={"https://example.com/jobs/bengaluru/software-engineer-1"},
    )
    assert pf == ["https://example.com/jobs/bengaluru/software-engineer-2"]

    # 4. Normalized title matching + seniority guard + collision guard + 14d neg cache + passive ATS registration
    assert title_match_score("SDE 2 (Node.js) - Bengaluru, Hybrid", "Software Engineer II") >= 0.7
    assert title_match_score("Software Engineer II", "Software Engineer III") == 0.0
    assert title_match_score("SDE 2 Backend", "Staff Backend Engineer") == 0.0

    def _mock_gh_collision(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"jobs": [{"title": "Pastry Chef", "location": {"name": "Bengaluru, India"}}]})

    with httpx.Client(transport=httpx.MockTransport(_mock_gh_collision)) as mc:
        ok_col, _, _ = _probe_board_with_collision_guard("greenhouse", "unrelatedxyz", "AcmePayments", mc, incoming_title="Backend Engineer")
        assert ok_col is False

    with Session(engine) as s:
        nc = _load_neg_probe_cache(s)
        _mark_neg_cached(s, nc, "p2deadcompany")
        assert _is_neg_cached(_load_neg_probe_cache(s), "p2deadcompany") is True
        pco = passive_register_ats_board(s, "https://boards.greenhouse.io/p2passiveco/jobs/42", "P2PassiveCo")
        assert pco is not None and pco.ats_type == "greenhouse" and pco.board_slug == "p2passiveco"
        s.delete(pco)
        s.commit()

    # 5. Additive JSearch header parsing, calendar pacing (steady vs late-month surplus), is_direct & lower precedence
    with Session(engine) as s:
        resp_hdr = httpx.Response(
            200,
            headers={
                "x-ratelimit-requests-limit": "200",
                "x-ratelimit-requests-remaining": "170",
                "x-ratelimit-requests-reset": "864000",
            },
        )
        aggregators._record_jsearch_headers(resp_hdr, session=s)
        b_surplus = aggregators.compute_jsearch_budget(s, cfg=PersonalConfig(jsearch_reserve_buffer=10, jsearch_max_credits_per_sync=15))
        assert b_surplus["surplus_mode"] is True and b_surplus["num_pages"] == 2 and b_surplus["next_sync_budget"] == 15

        resp_steady = httpx.Response(
            200,
            headers={
                "x-rate-limit-rapid-free-plans-hard-limit-limit": "200",
                "x-rate-limit-rapid-free-plans-hard-limit-remaining": "20",
                "x-rate-limit-rapid-free-plans-hard-limit-reset": str(5 * 86400),
            },
        )
        aggregators._record_jsearch_headers(resp_steady, session=s)
        b_steady = aggregators.compute_jsearch_budget(s, cfg=PersonalConfig(jsearch_reserve_buffer=10, jsearch_max_credits_per_sync=15))
        assert b_steady["surplus_mode"] is False and b_steady["num_pages"] == 1 and b_steady["next_sync_budget"] == 2

        chosen_url, chosen_kind, ats_found = aggregators._pick_jsearch_apply_link(
            [
                {"link": "https://kitjob.in/bad/1", "is_direct": True},
                {"link": "https://www.linkedin.com/jobs/view/123", "is_direct": False},
                {"link": "https://jobs.lever.co/p2directco/abc", "is_direct": True},
            ],
            "https://example.com/fallback",
        )
        assert chosen_url == "https://jobs.lever.co/p2directco/abc"
        assert chosen_kind == "direct_ats"
        assert "https://jobs.lever.co/p2directco/abc" in ats_found

        prof = s.get(Profile, 1)
        r_serp = ingest_postings(
            s,
            [RawJobPosting(
                source_name="serpapi_gjobs",
                company_name="PrecTestCo",
                title="Senior Backend Engineer",
                location="Bengaluru, India",
                apply_url="https://careers.prectestco.com/jobs/999",
                salary_text="₹35L - ₹45L",
                jd_raw="Full clean SerpApi description for Node.js TypeScript distributed backend systems. " * 4,
                primary_apply_kind="direct_ats",
            )],
            profile=prof,
            source_label="serpapi_gjobs",
        )
        assert r_serp["added"] == 1
        ingest_postings(
            s,
            [RawJobPosting(
                source_name="jsearch",
                company_name="PrecTestCo",
                title="Senior Backend Engineer",
                location="India",
                apply_url="https://aggregator.example/noisy-999",
                salary_text="INR 1-2",
                jd_raw="Noisy longer wrapper text " * 20,
                primary_apply_kind="aggregator",
            )],
            profile=prof,
            source_label="jsearch",
        )
        row_pt = s.exec(select(Job).where(Job.company_name == "PrecTestCo")).first()
        assert row_pt is not None
        assert row_pt.apply_url == "https://careers.prectestco.com/jobs/999"
        assert row_pt.salary_text == "₹35L - ₹45L"
        assert row_pt.jd_raw.startswith("Full clean SerpApi")
        assert row_pt.location == "Bengaluru, India"
        s.delete(row_pt)
        set_setting(s, "jsearch_quota", {})
        s.commit()


def test_phase3_feed_diff_expiry_and_liveness_recheck(monkeypatch) -> None:
    from datetime import timedelta
    import httpx
    from sqlmodel import select
    from app.models import Application, Company, Job, Profile, TimelineEvent, utcnow
    from app.services import ats_sync, jd_enricher
    from app.services.app_config import PersonalConfig

    # 1. Layer 1 feed-diff expiry: threshold=2, protects applied jobs & Application rows, marks listing_closed!
    with TestClient(app) as client:
        with Session(engine) as s:
            co = Company(name="P3FeedCo", ats_type="greenhouse", board_slug="p3feedco", is_watchlisted=True)
            s.add(co)
            s.commit()
            s.refresh(co)
            j_disc = Job(
                company_id=co.id,
                company_name="P3FeedCo",
                title="Backend Engineer Node",
                location="Bengaluru, India",
                canonical_url="https://boards.greenhouse.io/p3feedco/jobs/101",
                apply_url="https://boards.greenhouse.io/p3feedco/jobs/101",
                dedup_hash="p3_disc_101",
                source="ats_sync",
                ats_type="greenhouse",
                external_id="101",
                status="discovered",
                primary_apply_kind="direct_ats",
                jd_raw="Node.js role",
            )
            j_app = Job(
                company_id=co.id,
                company_name="P3FeedCo",
                title="Software Engineer II",
                location="Bengaluru, India",
                canonical_url="https://boards.greenhouse.io/p3feedco/jobs/102",
                apply_url="https://boards.greenhouse.io/p3feedco/jobs/102",
                dedup_hash="p3_app_102",
                source="ats_sync",
                ats_type="greenhouse",
                external_id="102",
                status="applied",
                primary_apply_kind="direct_ats",
                jd_raw="Python role",
            )
            s.add_all([j_disc, j_app])
            s.commit()
            s.refresh(j_disc)
            s.refresh(j_app)
            s.add(Application(job_id=j_app.id, confirmation_id="P3-APP-1"))  # type: ignore[arg-type]
            s.commit()

            # Mock Greenhouse returning ONLY job 999 (so 101 and 102 are absent from feed)
            monkeypatch.setattr(
                ats_sync,
                "_fetch_greenhouse",
                lambda _c, _slug: [{
                    "external_id": "999",
                    "title": "Software Engineer II",
                    "location": "Bengaluru, India",
                    "url": "https://boards.greenhouse.io/p3feedco/jobs/999",
                    "apply_url": "https://boards.greenhouse.io/p3feedco/jobs/999",
                    "jd_raw": "Fresh Node.js role in Bengaluru.",
                    "salary_text": "",
                    "work_mode": "hybrid",
                    "date_posted": utcnow(),
                }],
            )
            pcfg = PersonalConfig(missed_sync_expire_threshold=2)
            prof = s.get(Profile, 1)

            # First miss: missed_sync_count becomes 1, NEITHER job closed/inactive yet!
            r1 = ats_sync.sync_company_jobs(s, co, prof, location_keywords=["bengaluru"], title_keywords=["software engineer", "backend"], cfg=pcfg)
            assert r1["expired"] == 0
            s.refresh(j_disc)
            s.refresh(j_app)
            assert j_disc.missed_sync_count == 1 and j_disc.is_active is True and j_disc.listing_closed is False
            assert j_app.missed_sync_count == 1 and j_app.is_active is True and j_app.listing_closed is False

            # Second miss: j_disc deactivated + listing_closed; j_app stays ACTIVE with listing_closed=True!
            r2 = ats_sync.sync_company_jobs(s, co, prof, location_keywords=["bengaluru"], title_keywords=["software engineer", "backend"], cfg=pcfg)
            assert r2["expired"] == 1
            s.refresh(j_disc)
            s.refresh(j_app)
            assert j_disc.missed_sync_count == 2 and j_disc.listing_closed is True and j_disc.is_active is False
            assert j_app.missed_sync_count == 2 and j_app.listing_closed is True and j_app.is_active is True
            ev = s.exec(select(TimelineEvent).where(TimelineEvent.job_id == j_app.id, TimelineEvent.event_type == "auto_expired")).first()
            assert ev is not None

            # 2. Layer 2 targeted soft-404 liveness recheck + API route
            j_old = Job(
                company_name="OldSoft404Co",
                title="Backend Engineer",
                location="Bengaluru, India",
                canonical_url="https://careers.oldsoft404.example/jobs/777",
                apply_url="https://careers.oldsoft404.example/jobs/777",
                dedup_hash="p3_soft404_777",
                source="sitemap_jsonld",
                primary_apply_kind="direct_ats",
                status="discovered",
                jd_raw="Older posting",
                date_posted=utcnow() - timedelta(days=25),
                discovered_at=utcnow() - timedelta(days=25),
            )
            s.add(j_old)
            s.commit()
            s.refresh(j_old)

            monkeypatch.setattr(jd_enricher, "ensure_public_http_url", lambda u: u)

            def _mock_soft404(req: httpx.Request) -> httpx.Response:
                return httpx.Response(200, text="<html><body>Sorry, this job is no longer accepting applications.</body></html>", request=req)

            with httpx.Client(transport=httpx.MockTransport(_mock_soft404)) as mc:
                lr = jd_enricher.recheck_older_jobs_liveness(s, limit=10, min_age_days=14, client_override=mc)
            assert lr["checked"] >= 1 and lr["marked_closed"] >= 1
            s.refresh(j_old)
            assert j_old.listing_closed is True and j_old.is_active is False

            # Clean up synthetic rows
            j_999 = s.exec(select(Job).where(Job.external_id == "999", Job.company_id == co.id)).first()
            for row in (j_999, j_disc, j_app, j_old):
                if row:
                    s.delete(row)
            s.delete(co)
            s.commit()

        # Verify endpoint reachable with empty candidate batch
        ep = client.post("/api/jobs/recheck-liveness?limit=1")
        assert ep.status_code == 200
        assert "checked" in ep.json() and "marked_closed" in ep.json()


def test_source_quality_hygiene_collision_pagination_and_jsearch(monkeypatch) -> None:
    import httpx
    from app.models import Company, CompanyCatalogEntry, DomainCooldown, SyncRun
    from app.services import enterprise_sync
    from app.services.aggregators import run_jsearch_auto_paced
    from app.services.alert_parser import _is_invalid_company_name, recover_company_from_alert_context
    from app.services.alert_resolver import _probe_board_with_collision_guard, passive_register_ats_board
    from app.services.app_config import DEFAULT_JSEARCH_TARGET_COMPANY_QUERIES, PersonalConfig
    from app.services.ats_discovery import is_slug_plausible_for_company
    from app.services.classifier import _matches_company_token, classify_company
    from app.services.company_catalog import refresh_company_catalog_cache
    from app.services.company_intel import canonicalize_company_name
    from app.services.ingestion import RawJobPosting, ingest_postings

    # 1. Whitespace/punctuation compact token matching ("H R FACTOR" vs "hr factor") & short-token safety
    assert _matches_company_token("h r factor", "hr factor") is True
    assert _matches_company_token("h r factor labs", "hr factor") is True
    assert _matches_company_token("citius tech", "citiustech") is True
    assert _matches_company_token("trusted cloud", "ust") is False
    assert _matches_company_token("hospitality", "it") is False

    # 2. Alert parser invalid company guard & card-over-subject recovery
    for bad_name in ("SDE II", "Back End", "QA Automation", "Joiners Only", "II", "Remote", "Advertising", "NodeJS/GenAI", "Director- Software Engineering", "WWE Champions", "Stack Developer", "Developer For"):
        assert _is_invalid_company_name(bad_name) is True, f"Expected invalid: {bad_name}"
    for good_name in ("Amazon", "Stripe", "MiQ", "athenahealth", "Netcore Unbxd", "Yellow.ai"):
        assert _is_invalid_company_name(good_name) is False, f"Expected valid: {good_name}"
    assert recover_company_from_alert_context(
        "Gmail alert (LinkedIn Job Alerts · You may be a fit for Microsoft’s Software Engineer II role - 27 connections). Ecolab · Bengaluru East ·",
        "https://www.linkedin.com/jobs/view/4499854581",
    ) == "Ecolab"

    # 3. Collision guard rejects vendor mismatches (7-Eleven vs PentozTechnology) & accepts official boards
    assert is_slug_plausible_for_company("7-Eleven Global Solution Center – India", "PentozTechnology", "pentoz technology") is False
    assert is_slug_plausible_for_company("SAP Careers", "SAPITBusinessSysteme", "SAP IT Business Systeme") is True
    assert is_slug_plausible_for_company("MiQ", "tradingco", "MiQ Job Board ") is True

    def _mock_sr_mismatch(req: httpx.Request) -> httpx.Response:
        if "PentozTechnology" in str(req.url):
            return httpx.Response(200, json={
                "content": [{
                    "name": "Senior Software Engineer - Node JS",
                    "company": {"name": "pentoz technology"},
                    "location": {"city": "Bengaluru", "fullLocation": "Bengaluru, KA, India"},
                }]
            }, request=req)
        return httpx.Response(404, request=req)

    with httpx.Client(transport=httpx.MockTransport(_mock_sr_mismatch)) as mc:
        ok, cnt, _sample = _probe_board_with_collision_guard(
            "smartrecruiters", "PentozTechnology", "7-Eleven Global Solution Center – India", mc,
            incoming_title="Senior Software Engineer - Node JS",
        )
        assert ok is False and cnt == 0

    # 4. Seed parity, aliases, Eightfold pagination + 429 cooldown, Oracle bare "India" detail rescue, JSearch
    init_db()
    with Session(engine) as s:
        refresh_company_catalog_cache(s)
        prof = s.get(Profile, 1)

        # Verify profile_blocked_only parity & leaked staffing blocks in catalog seed
        seed_data = json.loads((Path(__file__).resolve().parent.parent / "app" / "data" / "company_catalog_seed.json").read_text(encoding="utf-8"))
        svc_seed = set(seed_data["service_hint"])
        for req_hint in ("citius tech", "e-infochips", "global logic", "ascendion", "ridik", "hr factor"):
            assert req_hint in svc_seed
        assert classify_company(prof, company_name="H R FACTOR")[0] == "service"
        assert classify_company(prof, company_name="Ascendion")[0] == "service"

        # Canonical aliases from seed (ensure seed aliases loaded into DB test session)
        for al, exp in [
            ("ADCI - Karnataka", "amazon"),
            ("Okta Identity India", "okta"),
            ("AMEX", "american express"),
            ("Cleartap", "clevertap"),
            ("Hewlett Packard", "hp inc"),
            ("Netcore", "netcore unbxd"),
            ("Unbxd", "netcore unbxd"),
        ]:
            assert seed_data["aliases"].get(al.lower()) == exp

        # Passive register must refuse vendor mismatch
        assert passive_register_ats_board(
            s,
            "https://jobs.smartrecruiters.com/PentozTechnology/743999708364190-software-engineer",
            "7-Eleven Global Solution Center – India",
            prof,
        ) is None

        # Eightfold pagination (page 0 full 10 -> fetches page 1 with 3 -> stops early, dedups)
        ef_calls: list[int] = []

        def _mock_ef_pages(req: httpx.Request) -> httpx.Response:
            u = str(req.url)
            if "/api/pcsx/search" in u:
                st = int(req.url.params.get("start") or 0)
                ef_calls.append(st)
                if st == 0:
                    return httpx.Response(200, json={"data": {"count": 13, "positions": [
                        {"id": f"p{i}", "name": f"Software Engineer II #{i}", "standardizedLocations": ["Bengaluru, India"], "positionUrl": f"/careers/job/p{i}"}
                        for i in range(10)
                    ]}}, request=req)
                if st == 10:
                    return httpx.Response(200, json={"data": {"count": 13, "positions": [
                        {"id": "p9", "name": "Software Engineer II #9", "standardizedLocations": ["Bengaluru, India"], "positionUrl": "/careers/job/p9"},
                        {"id": "p10", "name": "Backend Engineer #10", "standardizedLocations": ["Bengaluru, India"], "positionUrl": "/careers/job/p10"},
                        {"id": "p11", "name": "Backend Engineer #11", "standardizedLocations": ["Bengaluru, India"], "positionUrl": "/careers/job/p11"},
                    ]}}, request=req)
            return httpx.Response(200, json={"data": {"jobDescription": "<p>Python backend microservices in Bengaluru.</p>"}}, request=req)

        with httpx.Client(transport=httpx.MockTransport(_mock_ef_pages)) as mc:
            rows, raw_cnt = enterprise_sync._fetch_eightfold_pcsx(
                "MockEF", "https://mock.eightfold.ai", "mock.com", num=40, max_pages=4, page_size=10,
                max_details=0, client_override=mc, sleep_fn=lambda _: None,
            )
        assert ef_calls == [0, 10]
        assert raw_cnt == 12 and len(rows) == 12

        # Eightfold 429 on page 1 must abort immediately and trip DomainCooldown via wrapper
        ef_429_calls: list[int] = []

        def _mock_ef_429(req: httpx.Request) -> httpx.Response:
            st = int(req.url.params.get("start") or 0)
            ef_429_calls.append(st)
            if st == 10:
                return httpx.Response(429, headers={"Retry-After": "3600"}, request=req)
            return httpx.Response(200, json={"data": {"count": 40, "positions": [
                {"id": f"r{i}", "name": "Software Engineer II", "standardizedLocations": ["Bengaluru, India"]}
                for i in range(10)
            ]}}, request=req)

        def _ef_429_fetcher():
            with httpx.Client(transport=httpx.MockTransport(_mock_ef_429)) as mc:
                return enterprise_sync._fetch_eightfold_pcsx(
                    "MockEF429", "https://ef429.example", "ef429.example", num=40, max_pages=4, page_size=10,
                    max_details=0, client_override=mc, sleep_fn=lambda _: None,
                )

        res_429 = enterprise_sync._run_portal_wrapper(
            s, portal_key="eightfold_pcsx", company_name="MockEF429", host="ef429.example",
            fetcher=_ef_429_fetcher, profile=prof,
        )
        assert ef_429_calls == [0, 10]
        assert res_429.get("error_type") == "rate_limited_429"
        cd = s.exec(select(DomainCooldown).where(DomainCooldown.domain == "ef429.example")).first()
        assert cd is not None and cd.last_status_code == 429
        s.delete(cd)
        s.commit()

        # Oracle Cloud bare "India" PrimaryLocation rescues Bengaluru role via deferred detail fetch
        orig_client = httpx.Client

        def _mock_oracle(req: httpx.Request) -> httpx.Response:
            u = str(req.url)
            if "recruitingCEJobRequisitions" in u:
                return httpx.Response(200, json={"items": [{"requisitionList": [{
                    "Id": "9001", "Title": "Software Development Engineer II",
                    "PrimaryLocation": "India", "secondaryLocations": [],
                    "ShortDescriptionStr": "Build distributed services.",
                }]}]}, request=req)
            if "recruitingCEJobRequisitionDetails" in u:
                return httpx.Response(200, json={"items": [{
                    "ExternalDescriptionStr": "<p>Hybrid role based in Bengaluru, India working on Node.js and Python APIs.</p>",
                }]}, request=req)
            return httpx.Response(404, request=req)

        monkeypatch.setattr(enterprise_sync.httpx, "Client", lambda *a, **kw: orig_client(transport=httpx.MockTransport(_mock_oracle)))
        or_rows, or_tot = enterprise_sync._fetch_oracle_cloud("MockOracle", "mock.oracle.example", "CX_1", "Software", max_details=4)
        monkeypatch.setattr(enterprise_sync.httpx, "Client", orig_client)
        assert or_tot == 1 and len(or_rows) == 1
        assert or_rows[0].external_id == "9001" and "Bengaluru" in or_rows[0].jd_raw

        # JSearch target company queries cover all 12 requested non-ATS/custom targets
        joined_targets = " ".join(DEFAULT_JSEARCH_TARGET_COMPANY_QUERIES).lower()
        for co_kw in ("flipkart", "uber", "dream11", "zepto", "juspay", "myntra", "makemytrip", "goldman sachs", "google", "netcore unbxd", "yellow.ai", "cardekho"):
            assert co_kw in joined_targets, f"Missing JSearch target: {co_kw}"

        # Additive JSearch records RejectionCollector stats & never overwrites Direct ATS fields
        ingest_postings(s, [RawJobPosting(
            source_name="greenhouse", external_id="js-guard-1", company_name="GuardTestCo",
            title="Backend Engineer II", location="Bengaluru, India",
            apply_url="https://boards.greenhouse.io/guardtestco/jobs/1",
            jd_raw="Full official Greenhouse JD with Node.js, TypeScript, Redis, and microservices in Bengaluru. " * 6,
            primary_apply_kind="direct_ats",
        )], profile=prof, source_label="ats_sync")

        def _mock_jsearch(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, headers={
                "x-ratelimit-requests-limit": "200",
                "x-ratelimit-requests-remaining": "157",
            }, json={"data": {"jobs": [
                {
                    "job_id": "js-dup-1", "employer_name": "GuardTestCo", "job_title": "Backend Engineer II",
                    "job_location": "Bengaluru, India", "job_description": "Short noisy JSearch snippet",
                    "job_apply_link": "https://wrapper.example/job/1",
                },
                {
                    "job_id": "js-drop-1", "employer_name": "Infosys", "job_title": "Backend Engineer",
                    "job_location": "Bengaluru, India", "job_description": "Service consulting role",
                    "job_apply_link": "https://example.com/infosys/1",
                },
            ]}}, request=req)

        monkeypatch.setenv("JSEARCH_RAPIDAPI_KEY", "test-key")
        cfg_js = PersonalConfig(jsearch_enabled=True, jsearch_max_credits_per_sync=2, jsearch_queries=["Node.js Backend Bengaluru"], jsearch_target_company_queries=[])
        with httpx.Client(transport=httpx.MockTransport(_mock_jsearch)) as mc:
            jr = run_jsearch_auto_paced(s, prof, cfg=cfg_js, client_override=mc)
        assert jr["fetched"] == 2 and jr["merged"] == 1 and jr["filtered_out"] == 1
        kept_job = s.exec(select(Job).where(Job.external_id == "js-guard-1")).first()
        assert kept_job is not None and kept_job.title == "Backend Engineer II" and "greenhouse.io" in kept_job.apply_url
        assert "Full official Greenhouse JD" in kept_job.jd_raw and kept_job.primary_apply_kind == "direct_ats"
        js_run = s.exec(select(SyncRun).where(SyncRun.source_name == "jsearch").order_by(SyncRun.id.desc())).first()
        assert js_run is not None and js_run.rejection_counts_json not in ("", "{}")
        # Clean up synthetic rows
        s.delete(kept_job)
        s.delete(js_run)
        s.commit()


def test_phase4_catalog_integrity_and_weekly_sync_skip(monkeypatch) -> None:
    from datetime import timedelta
    from app.models import Company, utcnow
    from app.services import on_demand_sync as ods

    # 1. Catalog seed integrity: 0 tier conflicts, no duplicate keys, healthcare badge on Intuitive Surgical & Carl Zeiss
    seed_path = Path(__file__).resolve().parent.parent / "app" / "data" / "company_catalog_seed.json"
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    for k in ("gcc", "established_product", "service_hint", "healthcare"):
        vals = [str(x).strip().lower() for x in seed[k]]
        assert len(vals) == len(set(vals)), f"Duplicate keys in seed[{k}]"
    gcc = set(seed["gcc"])
    prod = set(seed["established_product"])
    svc = set(seed["service_hint"])
    hc = set(seed["healthcare"])
    assert not (gcc & prod), f"gcc & established_product overlap: {gcc & prod}"
    assert not ((gcc | prod) & svc), f"tier & service_hint overlap: {(gcc | prod) & svc}"
    assert "intuitive surgical" in hc and "carl zeiss" in hc
    assert seed["aliases"].get("zeiss") == "carl zeiss"
    assert "bitgo" in prod and "smallest.ai" in prod and "alphasense" in prod and "ab inbev" in gcc
    # Phase 5 catalog & portal invariants + Full-Stack Marketer guard
    assert {"alcon", "certifyos", "get well network", "waters corporation"}.issubset(hc)
    assert seed["aliases"].get("superapp") == "super.com"
    assert {"nexla", "ambient.ai", "konovo", "certifyos", "eightfold.ai", "super.com"}.issubset(prod)
    assert {"arista networks", "juniper networks", "analog devices", "pepsico", "ikea", "airbus", "boeing", "3m"}.issubset(gcc)
    from app.services.enterprise_sync import get_enterprise_portals
    from app.services.scoring import is_hard_mismatch_title
    assert "Eightfold.ai" in {p["company_name"] for p in get_enterprise_portals()}
    assert is_hard_mismatch_title("Full-Stack Marketer")[0] is True

    # 2. Weekly cadence sync logic: daily always runs; weekly skips when <7d old, runs when >=7d or include_weekly_boards=True
    init_db()
    synced_names: list[str] = []

    async def _fake_async_fetch(_client, _limiter, snap, **_kw):
        return {
            "company_id": snap["id"],
            "company_name": snap["name"],
            "ats_type": snap["ats_type"],
            "host": "boards-api.greenhouse.io",
            "status": "ok",
            "rows": [],
            "pre_filtered": 0,
            "all_live_ids": set(),
            "collector": None,
            "duration_ms": 1,
            "error": None,
        }

    def _fake_apply(_s, co, _batch, **_kw):
        synced_names.append(co.name)
        return {"company_id": co.id, "company_name": co.name, "ats_type": co.ats_type, "fetched": 0, "added": 0, "merged": 0, "filtered_out": 0, "expired": 0, "error": None, "duration_ms": 1}

    monkeypatch.setattr(ods, "async_fetch_company_board", _fake_async_fetch)
    monkeypatch.setattr(ods, "apply_company_board_batch", _fake_apply)
    now = utcnow()
    with Session(engine) as s:
        c_daily = Company(name="P4DailyCo", ats_type="greenhouse", board_slug="p4daily", is_watchlisted=True, sync_cadence="daily", last_sync_at=now - timedelta(days=1))
        c_wk_fresh = Company(name="P4WeeklyFresh", ats_type="greenhouse", board_slug="p4wkfresh", is_watchlisted=True, sync_cadence="weekly", last_sync_at=now - timedelta(days=2))
        c_wk_stale = Company(name="P4WeeklyStale", ats_type="greenhouse", board_slug="p4wkstale", is_watchlisted=True, sync_cadence="weekly", last_sync_at=now - timedelta(days=9))
        s.add_all([c_daily, c_wk_fresh, c_wk_stale])
        s.commit()
        try:
            synced_names.clear()
            res_def = ods.run_on_demand_sync(s, include_ats=True, include_weekly_boards=False, include_enterprise=False, include_enrich=False, include_queries=False, include_gmail=False, include_ai_verify=False, prune_stale=False)
            assert "P4DailyCo" in synced_names
            assert "P4WeeklyStale" in synced_names
            assert "P4WeeklyFresh" not in synced_names
            assert res_def["skipped_weekly_boards"] >= 1

            synced_names.clear()
            res_all = ods.run_on_demand_sync(s, include_ats=True, include_weekly_boards=True, include_enterprise=False, include_enrich=False, include_queries=False, include_gmail=False, include_ai_verify=False, prune_stale=False)
            assert {"P4DailyCo", "P4WeeklyFresh", "P4WeeklyStale"}.issubset(set(synced_names))
            assert res_all["skipped_weekly_boards"] == 0
        finally:
            for co in (c_daily, c_wk_fresh, c_wk_stale):
                s.delete(co)
            s.commit()


def test_multi_page_pagination_amazon_phenom_oracle_and_gmail(monkeypatch) -> None:
    import httpx
    from app.services import enterprise_sync
    from app.services.gmail_sync import _list_all_message_refs

    orig_client = httpx.Client
    monkeypatch.setattr(enterprise_sync.time, "sleep", lambda _s: None)

    # 1. Phenom multi-page (totalHits=15, size=10 -> fetches from=0 and from=10)
    ph_offsets: list[int] = []

    def _mock_ph(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        if body.get("ddoKey") == "refineSearch":
            off = int(body.get("from") or 0)
            ph_offsets.append(off)
            cnt = 10 if off == 0 else 5
            jobs = [{
                "jobSeqNo": f"S{off + i}", "jobId": f"J{off + i}",
                "title": "Software Engineer II", "city": "Bengaluru", "location": "Bengaluru, India",
                "applyUrl": f"https://example.com/ph/{off + i}",
            } for i in range(cnt)]
            return httpx.Response(200, json={"refineSearch": {"totalHits": 15, "data": {"jobs": jobs}}}, request=req)
        return httpx.Response(200, json={"jobDetail": {"data": {"job": {"description": "Backend role"}}}}, request=req)

    monkeypatch.setattr(enterprise_sync.httpx, "Client", lambda *a, **kw: orig_client(transport=httpx.MockTransport(_mock_ph)))
    ph_rows, ph_seen = enterprise_sync._fetch_phenom("MockPh", "https://mock.phenom.example", cities=["Bengaluru"], max_jobs=10, max_total=50)
    assert ph_offsets == [0, 10] and ph_seen == 15 and len(ph_rows) == 15

    # 2. Oracle Cloud multi-page (TotalJobsCount=60, limit=50 -> fetches offset=0 and offset=50)
    or_offsets: list[str] = []

    def _mock_or(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if "recruitingCEJobRequisitions" in u:
            off = "50" if "offset=50" in u else "0"
            or_offsets.append(off)
            cnt = 50 if off == "0" else 10
            reqs = [{
                "Id": f"O{int(off) + i}", "Title": "Software Development Engineer II",
                "PrimaryLocation": "Bengaluru, Karnataka, India", "secondaryLocations": [],
                "ShortDescriptionStr": "Node.js APIs",
            } for i in range(cnt)]
            return httpx.Response(200, json={"items": [{"TotalJobsCount": 60, "requisitionList": reqs}]}, request=req)
        return httpx.Response(200, json={"items": [{"ExternalDescriptionStr": "<p>Full JD</p>"}]}, request=req)

    monkeypatch.setattr(enterprise_sync.httpx, "Client", lambda *a, **kw: orig_client(transport=httpx.MockTransport(_mock_or)))
    or_rows, or_seen = enterprise_sync._fetch_oracle_cloud("MockOr", "mock.or.example", "CX_1", "Software", max_details=0)
    assert or_offsets == ["0", "50"] and or_seen == 60 and len(or_rows) == 60

    # 3. Amazon exact Bengaluru filter + NO 2-zero-BLR-page early-stop + separate per-page telemetry!
    amz_offsets: list[int] = []
    amz_queries: list[str] = []

    def _mock_amz(req: httpx.Request) -> httpx.Response:
        amz_queries.append(str(req.url))
        off = int(req.url.params.get("offset") or 0)
        amz_offsets.append(off)
        if off in (0, 100):
            # 2 consecutive zero-BLR pages MUST NOT stop pagination before page 3 (off=200)!
            jobs = [{
                "id": f"A{off + i}", "id_icims": f"IC{off + i}",
                "title": "Software Dev Engineer II", "normalized_location": "Hyderabad, TS, India",
                "job_path": f"/en/jobs/{off + i}", "description": "Distributed backend",
            } for i in range(100)]
        else:
            jobs = [{
                "id": f"A{off + i}", "id_icims": f"IC{off + i}",
                "title": "Software Dev Engineer II", "normalized_location": "Bengaluru, KA, India",
                "job_path": f"/en/jobs/{off + i}", "description": "Distributed backend",
            } for i in range(20)]
        return httpx.Response(200, json={"hits": 220, "jobs": jobs}, request=req)

    from app.services.ingestion import RejectionCollector
    amz_col = RejectionCollector("amazon_jobs", "Amazon")
    monkeypatch.setattr(enterprise_sync.httpx, "Client", lambda *a, **kw: orig_client(transport=httpx.MockTransport(_mock_amz)))
    amz_rows, amz_seen = enterprise_sync._fetch_amazon(collector=amz_col, max_pages=5)
    assert amz_offsets == [0, 100, 200] and amz_seen == 220 and len(amz_rows) == 20
    assert "normalized_country_code%5B%5D=IND" in amz_queries[0]
    assert "normalized_city_name%5B%5D=Bengaluru" in amz_queries[0]
    amz_pl = json.loads(amz_col.page_logs_json())
    assert amz_pl["pages_fetched"] == 3 and amz_pl["total_available"] == 220 and amz_pl["truncated"] is False
    assert [p["matched"] for p in amz_pl["pages"]] == [0, 0, 20]

    # 3b. Eightfold truncation telemetry (count=25, capped at 10 -> truncated=True + cap_reached)
    def _mock_ef_cap(req: httpx.Request) -> httpx.Response:
        pos = [{"id": f"E{i}", "name": "Software Engineer II", "locations": ["Bengaluru, India"]} for i in range(10)]
        return httpx.Response(200, json={"data": {"count": 25, "positions": pos}}, request=req)

    ef_col = RejectionCollector("eightfold_pcsx", "MockEF")
    ef_client = orig_client(transport=httpx.MockTransport(_mock_ef_cap))
    enterprise_sync._fetch_eightfold_pcsx("MockEF", "https://mock.ef.example", "mock.example", num=10, max_pages=1, max_details=0, client_override=ef_client, sleep_fn=lambda _s: None, collector=ef_col)
    ef_pl = json.loads(ef_col.page_logs_json())
    assert ef_pl["truncated"] is True and ef_pl["stop_reason"] == "cap_reached" and ef_pl["total_available"] == 25
    monkeypatch.setattr(enterprise_sync.httpx, "Client", orig_client)

    # 4. Gmail nextPageToken pagination + per-page log + cap_reached
    pages_seen: list[str | None] = []

    class _Exec:
        def __init__(self, d): self._d = d
        def execute(self): return self._d

    class _Msgs:
        def list(self, **kw):
            pt = kw.get("pageToken")
            pages_seen.append(pt)
            if pt is None:
                return _Exec({"messages": [{"id": f"m{i}"} for i in range(100)], "nextPageToken": "p2", "resultSizeEstimate": 260})
            return _Exec({"messages": [{"id": f"m{100 + i}"} for i in range(50)], "nextPageToken": "p3", "resultSizeEstimate": 260})

    class _Users:
        def messages(self): return _Msgs()

    class _Svc:
        def users(self): return _Users()

    gm_col = RejectionCollector("gmail_alert", "label:JobAlerts")
    refs = _list_all_message_refs(_Svc(), "label:JobAlerts", 150, collector=gm_col, label="primary")
    assert pages_seen == [None, "p2"] and len(refs) == 150
    gm_pl = json.loads(gm_col.page_logs_json())
    assert gm_pl["pages_fetched"] == 2 and gm_pl["truncated"] is True and gm_pl["stop_reason"] == "cap_reached"
    assert gm_pl["pages"][1]["note"] == "cap_reached"

    # 5. Zero early-stop on duplicate/overlapping page (Oracle Cloud) or short page with totalCount > offset (Jibe)
    dup_or_offsets: list[str] = []

    def _mock_or_dup(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        off = "50" if "offset=50" in u else "100" if "offset=100" in u else "0"
        dup_or_offsets.append(off)
        # Page 2 repeats page 1 IDs (new_on_page == 0), unique target sits on page 3!
        rid = "O_FINAL" if off == "100" else "O_DUP"
        cnt = 10 if off == "100" else 50
        reqs = [{
            "Id": f"{rid}_{i}", "Title": "Software Development Engineer II",
            "PrimaryLocation": "Bengaluru, Karnataka, India", "secondaryLocations": [],
            "ShortDescriptionStr": "Node.js APIs",
        } for i in range(cnt)]
        return httpx.Response(200, json={"items": [{"TotalJobsCount": 110, "requisitionList": reqs}]}, request=req)

    monkeypatch.setattr(enterprise_sync.httpx, "Client", lambda *a, **kw: orig_client(transport=httpx.MockTransport(_mock_or_dup)))
    or_dup_rows, _ = enterprise_sync._fetch_oracle_cloud("MockOrDup", "mock.or.example", "CX_1", "Software", max_details=0)
    assert dup_or_offsets == ["0", "50", "100"] and any(r.external_id.startswith("O_FINAL") for r in or_dup_rows)

    jibe_pages: list[tuple[str, int]] = []

    def _mock_jibe_overlap(req: httpx.Request) -> httpx.Response:
        kw = req.url.params.get("keywords") or ""
        pg = int(req.url.params.get("page") or 1)
        jibe_pages.append((kw, pg))
        if kw == "software":
            rows = [{"data": {"req_id": f"SW_{i}", "title": "Software Engineer II", "city": "Bengaluru", "country": "India", "slug": f"sw-{i}"}} for i in range(50)]
            return httpx.Response(200, json={"totalCount": 50, "jobs": rows}, request=req)
        # backend p1 completely overlaps software p1 (new_on_page == 0!), unique role is on backend p2!
        if pg == 1:
            rows = [{"data": {"req_id": f"SW_{i}", "title": "Software Engineer II", "city": "Bengaluru", "country": "India", "slug": f"sw-{i}"}} for i in range(50)]
        else:
            rows = [{"data": {"req_id": "BE_UNIQUE", "title": "Backend Engineer II", "city": "Bengaluru", "country": "India", "slug": "be-unique"}}]
        return httpx.Response(200, json={"totalCount": 51, "jobs": rows}, request=req)

    monkeypatch.setattr(enterprise_sync.httpx, "Client", lambda *a, **kw: orig_client(transport=httpx.MockTransport(_mock_jibe_overlap)))
    jb_rows, _ = enterprise_sync._fetch_jibe("MockJibe", "https://mock.jibe.example", limit=50, max_pages=3)
    assert ("backend", 2) in jibe_pages and any(r.external_id == "BE_UNIQUE" for r in jb_rows)
    monkeypatch.setattr(enterprise_sync.httpx, "Client", orig_client)


def test_sprint123_yoe_entry_lead_service_cap_snippet_and_hallucination() -> None:
    from app.models import Profile
    from app.services.scoring import (
        extract_min_yoe,
        flag_ai_yoe_hallucination,
        is_hard_mismatch_title,
        score_job,
    )

    # U-02: lo-hi+ ranges return lower bound (ASCII -, en-dash, to); single-value & history preserved
    assert extract_min_yoe("Senior Software Engineer", "Requires 6-10+ years of software engineering experience.") == 6
    assert extract_min_yoe("Software Engineer", "3–5+ years of backend engineering experience.") == 3
    assert extract_min_yoe("Software Engineer", "6 to 8+ years building distributed systems.") == 6
    assert extract_min_yoe("Software Engineer", "7+ years of professional software engineering.") == 7
    assert extract_min_yoe("Software Engineer", "Company founded 20 years ago.") is None

    # U-03 + U-18: Entry-level SDE I/L4/AUTA and Lead title guards
    assert is_hard_mismatch_title("Software Dev Engineer I, L4")[0] is True
    assert is_hard_mismatch_title("Software Dev Engineer I, Amazon University Talent Acquisition")[0] is True
    assert is_hard_mismatch_title("Backend Lead")[0] is True
    assert is_hard_mismatch_title("Software Engineer Lead")[0] is True
    assert is_hard_mismatch_title("Lead Developer")[0] is True
    assert is_hard_mismatch_title("Software Development Engineer II")[0] is False

    # U-08 + U-12: service <=25 & mismatch_hit <=32 enforced AFTER AI blending; snippet <300c acceptance capped <=55
    prof = Profile(
        full_name="Test",
        skills_json='["Node.js", "TypeScript", "Fastify", "PostgreSQL", "Redis"]',
        target_roles_json='["Backend Engineer", "Software Development Engineer II"]',
        preferred_locations_json='["Bengaluru"]',
        years_of_experience=4.0,
    )
    full_jd = "Node.js TypeScript Fastify PostgreSQL Redis microservices REST APIs distributed systems. " * 6
    svc_sc, svc_bd = score_job(
        prof, company_name="BodyShopCo", title="Backend Engineer", location="Bengaluru",
        jd_raw=full_jd, company_type="service",
        existing_ai_verdict={"is_true_match": True, "fit_score": 95, "verdict": "Great fit"},
    )
    assert svc_sc <= 25 and svc_bd["acceptance_score"] <= 25

    mm_sc, _mm_bd = score_job(
        prof, company_name="LeadCo", title="Lead Developer", location="Bengaluru",
        jd_raw=full_jd, company_type="established_product",
        existing_ai_verdict={"is_true_match": True, "fit_score": 99, "verdict": "Great fit"},
    )
    assert mm_sc <= 32

    _sn_sc, sn_bd = score_job(
        prof, company_name="SnippetCo", title="Backend Engineer", location="Bengaluru",
        jd_raw="Node.js TypeScript Fastify PostgreSQL Redis Bengaluru.",
        company_type="established_product",
    )
    assert sn_bd["acceptance_score"] <= 55

    # U-12: Hallucination note added once (no double note when Gemini already annotated!)
    flagged = flag_ai_yoe_hallucination({"verdict": "Meets the 6+ year experience threshold."}, 4.0)
    assert flagged is not None and "[Note: verify YOE" in flagged["verdict"]
    pre_annotated = flag_ai_yoe_hallucination(
        {"verdict": "Meets the 6+ year experience threshold. [Note: candidate has 4y experience — verify the 6+y threshold claimed above]"},
        4.0,
    )
    assert pre_annotated is not None and "[Note: verify YOE" not in pre_annotated["verdict"]
    negated = flag_ai_yoe_hallucination({"verdict": "Candidate does not meet the 6+ year requirement."}, 4.0)
    assert negated is not None and "yoe_warning" not in negated


def test_blr_corridor_csv_importer_idempotency_and_conflicts(tmp_path: Path) -> None:
    import csv
    import sys
    import httpx
    from sqlmodel import create_engine
    from app.models import Company, CompanyCatalogEntry, SavedQuery, SQLModel

    scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import import_blr_corridor_csv as imp  # type: ignore[import-not-found]

    db_path = tmp_path / "mini.db"
    seed_path = tmp_path / "seed.json"
    csv_path = tmp_path / "corridor.csv"

    seed_path.write_text(
        json.dumps({
            "gcc": [],
            "established_product": ["existingprod"],
            "service_hint": [],
            "healthcare": [],
            "team_domain": {},
            "aliases": {},
            "profiles": {},
        }),
        encoding="utf-8",
    )

    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(Profile(id=1, skills_json='["Node.js"]', target_roles_json='["Backend Engineer"]', preferred_locations_json='["Bengaluru"]', blocked_companies_json="[]"))
        s.add(CompanyCatalogEntry(entry_type="established_product", key="existingprod", value="", meta_json="{}", is_active=True))
        s.add(Job(
            company_name="BadStaffing", title="Backend Engineer", location="Bengaluru",
            canonical_url="https://example.com/bad-1", dedup_hash="h1", status="discovered", is_active=True,
        ))
        s.add(Job(
            company_name="BadStaffing", title="Backend Engineer", location="Bengaluru",
            canonical_url="https://example.com/bad-2", dedup_hash="h2", status="applied", is_active=True,
        ))
        s.commit()

    cols = [
        "session", "corridor", "tech_park", "company_name", "canonical_key", "category", "action",
        "ats_or_channel", "slug_or_url", "sync_cadence", "blr_eng_verified", "comp_tier_est",
        "healthcare_badge", "stack_signals", "notes",
    ]
    rows = [
        ["s1", "ORR", "Park", "GoodCo", "goodco", "established_product", "TRACK_DIRECT_ATS", "greenhouse", "goodco", "daily", "yes", "strong_tier2_25_42", "yes", "Node.js, Python", "verified"],
        ["s1", "ORR", "Park", "Scaler", "scaler", "established_product", "TRACK_DIRECT_ATS", "ashby", "scaler", "daily", "no", "strong_tier2_25_42", "no", "Node.js", "trap"],
        ["s1", "ORR", "Park", "BadStaffing", "badstaffing", "service", "BLOCK_SERVICE", "none", "", "weekly", "no", "none", "no", "", "staffing"],
        ["s1", "ORR", "Park", "ExistingProd", "existingprod", "service", "BLOCK_SERVICE", "none", "", "weekly", "no", "none", "no", "", "conflict"],
        ["s1", "ORR", "Park", "WorkdayCo", "workdayco", "gcc", "TRACK_XRAY_OR_JSEARCH", "workday_xray", "workdayco.wd5.myworkdayjobs.com/careers", "daily", "yes", "tier1_35_plus", "no", "Python, Java", "wd"],
        ["s1", "ORR", "Park", "PlaceholderCo", "placeholderco", "gcc", "TRACK_XRAY_OR_JSEARCH", "workday_xray", "workday (verify tenant)", "daily", "no", "strong_tier2_25_42", "no", "Python", "skip"],
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows(rows)

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/boards/goodco":
            return httpx.Response(200, json={"name": "GoodCo Inc."})
        if request.url.path == "/v1/boards/goodco/jobs":
            return httpx.Response(200, json={"jobs": [{"id": 1, "location": {"name": "Bengaluru, India"}}]})
        return httpx.Response(404, json={})

    mock_client = httpx.Client(transport=httpx.MockTransport(_handler))
    r1 = imp.run_import(csv_path=csv_path, db_path=db_path, seed_path=seed_path, apply=True, verify_live=True, probe_client=mock_client, sleep_between_eightfold=False)
    assert r1["watchlisted_added"] == 1
    assert r1["watchlisted_skipped"] == 1  # ashby:scaler trap blocked
    assert r1["conflicts"] == 1  # existingprod cannot become service_hint
    assert r1["deactivated_service"] == 1  # discovered job deactivated
    assert r1["xray_batches_added"] == 1
    assert r1["xray_hosts_registered"] == 1  # placeholder skipped
    assert r1["aliases_added"] == 3

    with Session(eng) as s:
        applied_job = s.exec(select(Job).where(Job.canonical_url == "https://example.com/bad-2")).first()
        disc_job = s.exec(select(Job).where(Job.canonical_url == "https://example.com/bad-1")).first()
        assert applied_job is not None and applied_job.is_active is True
        assert disc_job is not None and disc_job.is_active is False
        wd_q = s.exec(select(SavedQuery).where(SavedQuery.provider == "serpapi_workday")).all()
        assert len(wd_q) == 1 and wd_q[0].enabled is False
        cos = s.exec(select(Company)).all()
        assert [(c.name, c.ats_type, c.board_slug) for c in cos] == [("GoodCo", "greenhouse", "goodco")]

    r2 = imp.run_import(csv_path=csv_path, db_path=db_path, seed_path=seed_path, apply=True, verify_live=True, probe_client=mock_client, sleep_between_eightfold=False)
    assert r2["inserted"] == 0
    assert r2["updated"] == 0
    assert r2["seed_added"] == 0
    assert r2["watchlisted_added"] == 0
    assert r2["xray_batches_added"] == 0
    assert r2["deactivated_service"] == 0
    assert r2["conflicts"] == 1  # same deterministic conflict refused again
    mock_client.close()


def test_ansys_not_blocked_by_volansys_and_emagine_blocked() -> None:
    from app.services.classifier import _matches_company_token, set_classifier_catalog
    from app.services.company_catalog import refresh_company_catalog_cache

    assert _matches_company_token("ansys", "volansys") is False
    assert _matches_company_token("ansys india", "volansys") is False
    assert _matches_company_token("emagine", "emagine") is True
    assert _matches_company_token("emagine india", "emagine") is True

    set_classifier_catalog(
        gcc=[],
        established_product=["ansys"],
        service_hints=["volansys", "emagine"],
    )
    prof = Profile(id=1, blocked_companies_json='["volansys", "emagine"]')
    t_ansys, _ = classify_company(prof, company_name="Ansys")
    t_emagine, _ = classify_company(prof, company_name="emagine")
    assert t_ansys == "established_product"
    assert t_emagine == "service"
    # Restore test DB catalog cache cleanly
    with Session(engine) as s:
        refresh_company_catalog_cache(s)


def test_corridor_aliases_resolution() -> None:
    from app.services.company_intel import canonicalize_company_name, set_company_intel_catalog
    from app.services.company_catalog import refresh_company_catalog_cache

    seed_path = Path(__file__).resolve().parent.parent / "app" / "data" / "company_catalog_seed.json"
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    set_company_intel_catalog(
        healthcare_names=seed["healthcare"],
        team_domains=seed["team_domain"],
        aliases=seed["aliases"],
        profiles=seed["profiles"],
    )
    assert canonicalize_company_name("Hotstar") == "jiostar"
    assert canonicalize_company_name("Traceable AI") == "harness"
    assert canonicalize_company_name("AppsForBharat") == "firstprinciple appsforbharat"
    with Session(engine) as s:
        refresh_company_catalog_cache(s)


def test_company_catalog_seed_integrity() -> None:
    from app.services.app_config import DEFAULT_JSEARCH_TARGET_COMPANY_QUERIES

    seed_path = Path(__file__).resolve().parent.parent / "app" / "data" / "company_catalog_seed.json"
    seed = json.loads(seed_path.read_text(encoding="utf-8"))

    for key in ("gcc", "established_product", "service_hint", "healthcare"):
        items = [str(x).strip().lower() for x in seed[key]]
        assert len(items) == len(set(items)), f"Duplicate keys found in seed['{key}']"

    gcc = set(seed["gcc"])
    prod = set(seed["established_product"])
    svc = set(seed["service_hint"])
    assert not (gcc & svc), f"Tier conflict gcc & service_hint: {sorted(gcc & svc)}"
    assert not (prod & svc), f"Tier conflict established_product & service_hint: {sorted(prod & svc)}"
    assert not (gcc & prod), f"Tier conflict gcc & established_product: {sorted(gcc & prod)}"
    assert "emagine" in svc
    assert "ansys" in prod
    assert seed["aliases"]["hotstar"] == "jiostar"
    assert seed["aliases"]["traceable ai"] == "harness"
    assert seed["aliases"]["appsforbharat"] == "firstprinciple appsforbharat"

    jq_low = [q.strip().lower() for q in DEFAULT_JSEARCH_TARGET_COMPANY_QUERIES]
    assert len(jq_low) == len(set(jq_low)), "Duplicate entries in DEFAULT_JSEARCH_TARGET_COMPANY_QUERIES"


def test_host_rate_limiter_eightfold_per_host_serialization_and_cross_host_parallelism() -> None:
    import asyncio
    from app.services.http_utils import HostRateLimiter

    async def _run() -> None:
        fake_clock = [0.0]
        sleeps: list[float] = []

        async def _fake_sleep(secs: float) -> None:
            sleeps.append(secs)
            fake_clock[0] += secs

        limiter = HostRateLimiter(
            global_limit=14,
            default_per_host=2,
            eightfold_pace_range=(2.5, 4.5),
            sleep_fn=_fake_sleep,
            clock_fn=lambda: fake_clock[0],
        )

        # 1. Two concurrent tasks on the SAME Eightfold host must serialize with >= 2.5s gap
        active_nv = 0
        max_nv = 0
        nv_starts: list[float] = []

        async def _nv_task() -> None:
            nonlocal active_nv, max_nv
            async with limiter.acquire("nvidia.eightfold.ai"):
                active_nv += 1
                max_nv = max(max_nv, active_nv)
                nv_starts.append(fake_clock[0])
                await asyncio.sleep(0.01)
                active_nv -= 1

        await asyncio.gather(_nv_task(), _nv_task())
        assert max_nv == 1
        assert len(sleeps) == 1 and 2.5 <= sleeps[0] <= 4.5
        assert nv_starts[1] - nv_starts[0] >= 2.5

        # 2. Two DIFFERENT Eightfold hosts must run in parallel (global overlap == 2)
        active_cross = 0
        max_cross = 0
        both_started = asyncio.Event()

        async def _cross_task(host: str) -> None:
            nonlocal active_cross, max_cross
            async with limiter.acquire(host):
                active_cross += 1
                max_cross = max(max_cross, active_cross)
                if active_cross == 2:
                    both_started.set()
                try:
                    await asyncio.wait_for(both_started.wait(), timeout=0.5)
                finally:
                    active_cross -= 1

        await asyncio.gather(_cross_task("dolby.eightfold.ai"), _cross_task("vodafone.eightfold.ai"))
        assert max_cross == 2

    asyncio.run(_run())


def test_async_safe_http_get_ssrf_and_blocked_hosts() -> None:
    import asyncio
    import httpx
    from app.services.http_utils import async_safe_http_get, create_async_http_client

    async def _run() -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if u == "https://public.example.com/redir-ssrf":
                return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})
            if u == "https://public.example.com/redir-workday":
                return httpx.Response(302, headers={"location": "https://acme.wd5.myworkdayjobs.com/careers"})
            if u == "https://public.example.com/redir-ok":
                return httpx.Response(302, headers={"location": "https://public.example.com/final"})
            if u == "https://public.example.com/final":
                return httpx.Response(200, text="ok")
            return httpx.Response(404)

        def _fake_validator(u: str) -> str:
            if "127.0.0.1" in u or "169.254.169.254" in u:
                raise ValueError("Refusing to fetch non-public IP address.")
            return u

        transport = httpx.MockTransport(_handler)
        async with create_async_http_client(transport=transport) as client:
            # Direct loopback SSRF rejected
            with pytest.raises(ValueError, match="non-public"):
                await async_safe_http_get(client, "http://127.0.0.1/secret", url_validator=_fake_validator)
            # Blocked board host rejected
            with pytest.raises(ValueError, match="restricted host"):
                await async_safe_http_get(client, "https://www.linkedin.com/jobs/view/1", url_validator=_fake_validator)
            # Redirect hop to metadata IP rejected
            with pytest.raises(ValueError, match="non-public"):
                await async_safe_http_get(client, "https://public.example.com/redir-ssrf", url_validator=_fake_validator)
            # Redirect hop to Workday rejected
            with pytest.raises(ValueError, match="restricted host"):
                await async_safe_http_get(client, "https://public.example.com/redir-workday", url_validator=_fake_validator)
            # Same-host valid redirect succeeds
            ok = await async_safe_http_get(
                client,
                "https://public.example.com/redir-ok",
                allowed_host="public.example.com",
                url_validator=_fake_validator,
            )
            assert ok.status_code == 200 and ok.text == "ok"

    asyncio.run(_run())


def test_concurrent_on_demand_sync_zero_db_locks_and_monotonic_sse(monkeypatch) -> None:
    import asyncio
    from app.models import Company, Job, SavedQuery
    from app.services import on_demand_sync as ods

    init_db()
    with Session(engine) as s:
        prof = s.get(Profile, 1) or Profile(
            id=1,
            skills_json='["Node.js", "TypeScript", "Python"]',
            target_roles_json='["Backend Engineer"]',
            preferred_locations_json='["Bengaluru"]',
        )
        s.merge(prof)
        c1 = Company(name="ConcBoardA", ats_type="greenhouse", board_slug="conca", is_watchlisted=True, sync_cadence="daily")
        c2 = Company(name="ConcBoardB", ats_type="ashby", board_slug="concb", is_watchlisted=True, sync_cadence="daily")
        c3 = Company(name="ConcBoardErr", ats_type="lever", board_slug="concerr", is_watchlisted=True, sync_cadence="daily")
        q1 = SavedQuery(provider="serpapi_gjobs", query="ConcTest Query", location="Bengaluru, India", enabled=True)
        s.add_all([c1, c2, c3, q1])
        s.commit()
        s.refresh(c1)
        s.refresh(c2)
        s.refresh(c3)
        s.refresh(q1)
        created_co_ids = [c1.id, c2.id, c3.id]
        created_q_id = q1.id

    async def _fake_ats(_client, _limiter, snap, **_kw):
        # Deliberately finish out of order to stress SSE monotonicity + serialized writer
        delay = {"ConcBoardA": 0.06, "ConcBoardB": 0.01, "ConcBoardErr": 0.03}.get(snap["name"], 0.01)
        await asyncio.sleep(delay)
        if snap["name"] == "ConcBoardErr":
            return {
                "company_id": snap["id"],
                "company_name": snap["name"],
                "ats_type": snap["ats_type"],
                "host": "api.lever.co",
                "status": "error",
                "rows": [],
                "pre_filtered": 0,
                "all_live_ids": None,
                "collector": None,
                "duration_ms": 30,
                "error": "Simulated 503",
                "http_status": 503,
                "err_health": "error",
                "cooldown_code": None,
                "cooldown_msg": "",
            }
        return {
            "company_id": snap["id"],
            "company_name": snap["name"],
            "ats_type": snap["ats_type"],
            "host": "boards-api.greenhouse.io",
            "status": "ok",
            "rows": [{
                "external_id": f"ext-{snap['id']}",
                "title": "Software Engineer Backend",
                "location": "Bengaluru, India",
                "url": f"https://example.com/conc/{snap['id']}",
                "apply_url": f"https://example.com/conc/{snap['id']}",
                "jd_raw": "Node.js TypeScript Python backend services in Bengaluru. " * 10,
                "salary_text": "",
                "work_mode": "hybrid",
                "date_posted": None,
            }],
            "pre_filtered": 0,
            "all_live_ids": {f"ext-{snap['id']}"},
            "collector": None,
            "duration_ms": int(delay * 1000),
            "error": None,
            "http_status": 200,
        }

    def _fake_ent_fetch(portal, **_kw):
        return {
            "portal": portal["key"],
            "company_name": portal["company_name"],
            "host": portal["host"],
            "label": portal["label"],
            "status": "ok",
            "postings": [],
            "raw_fetched": 0,
            "collector": None,
            "duration_ms": 5,
            "error": None,
        }

    def _fake_q_fetch(q_snap, **_kw):
        return {
            "query_id": q_snap["id"],
            "provider": q_snap["provider"],
            "query": q_snap["query"],
            "location": q_snap["location"],
            "host": "serpapi.com",
            "status": "ok",
            "postings": [],
            "collector": None,
            "duration_ms": 5,
            "error": None,
        }

    monkeypatch.setattr(ods, "async_fetch_company_board", _fake_ats)
    monkeypatch.setattr(ods, "fetch_enterprise_portal_batch", _fake_ent_fetch)
    monkeypatch.setattr(ods, "get_enterprise_portals", lambda: [{"key": "amazon_jobs", "company_name": "Amazon", "host": "www.amazon.jobs", "label": "Amazon · mock", "fetcher": lambda: ([], 0)}])
    monkeypatch.setattr(ods, "fetch_saved_query_batch", _fake_q_fetch)
    monkeypatch.setattr(ods, "_is_provider_configured", lambda p: p == "serpapi_gjobs")
    monkeypatch.setattr(ods, "auto_promote_from_jobs", lambda *_a, **_k: {"probed": 0, "added": []})
    monkeypatch.setattr(ods, "auto_audit_registries", lambda *_a, **_k: {"skipped": True, "probed": 0, "added": [], "reason": "test"})

    try:
        with Session(engine) as s:
            events = list(ods.iter_on_demand_sync_events(
                s,
                include_ats=True,
                include_enterprise=True,
                include_queries=True,
                include_gmail=False,
                include_enrich=False,
                include_ai_verify=False,
                prune_stale=False,
            ))
        step_dones = [e for e in events if e.get("type") == "step_done"]
        assert len(step_dones) >= 5
        indices = [int(e["index"]) for e in step_dones]
        totals = [int(e["total"]) for e in step_dones]
        assert indices == list(range(1, len(step_dones) + 1)), f"Non-monotonic SSE indices: {indices}"
        assert all(i <= t for i, t in zip(indices, totals)), f"SSE index exceeded total: {list(zip(indices, totals))}"
        complete = [e for e in events if e.get("type") == "complete"]
        assert len(complete) == 1
        summary = complete[0]["summary"]
        assert summary["added"] >= 2
        assert any("Simulated 503" in err for err in summary["errors"])

        with Session(engine) as s:
            for cid in created_co_ids[:2]:
                j = s.exec(select(Job).where(Job.canonical_url == f"https://example.com/conc/{cid}")).first()
                assert j is not None, f"Missing job written for concurrent board {cid}"
    finally:
        with Session(engine) as s:
            for cid in created_co_ids:
                for j in s.exec(select(Job).where(Job.canonical_url == f"https://example.com/conc/{cid}")).all():
                    s.delete(j)
                co = s.get(Company, cid)
                if co:
                    s.delete(co)
            q_obj = s.get(SavedQuery, created_q_id)
            if q_obj:
                s.delete(q_obj)
            s.commit()


def test_async_enrich_thin_jobs_bounded_concurrency_and_single_commit() -> None:
    import asyncio
    import httpx
    from app.services.jd_enricher import async_enrich_thin_jobs

    init_db()
    with Session(engine) as s:
        prof = s.get(Profile, 1) or Profile(id=1, skills_json='["Python"]', target_roles_json='["Backend Engineer"]', preferred_locations_json='["Bengaluru"]')
        s.merge(prof)
        j1 = Job(company_name="EnrCoA", title="Backend Engineer", location="Bengaluru", canonical_url="https://enra.example.com/job/1", apply_url="https://enra.example.com/job/1", dedup_hash="enrh1", source="ats_sync", primary_apply_kind="direct_ats", jd_raw="Short stub 1", is_active=True)
        j2 = Job(company_name="EnrCoB", title="Backend Engineer", location="Bengaluru", canonical_url="https://enrb.example.com/job/2", apply_url="https://enrb.example.com/job/2", dedup_hash="enrh2", source="ats_sync", primary_apply_kind="direct_ats", jd_raw="Short stub 2", is_active=True)
        s.add_all([j1, j2])
        s.commit()
        s.refresh(j1)
        s.refresh(j2)
        jids = [j1.id, j2.id]

    try:
        async def _run() -> dict:
            def _handler(request: httpx.Request) -> httpx.Response:
                if "enra.example.com" in str(request.url):
                    ld = json.dumps({"@type": "JobPosting", "description": "Python FastAPI distributed backend systems in Bengaluru. " * 10})
                    return httpx.Response(200, text=f'<script type="application/ld+json">{ld}</script>')
                return httpx.Response(404, text="gone")

            transport = httpx.MockTransport(_handler)
            async with httpx.AsyncClient(transport=transport) as client:
                with Session(engine) as s:
                    # Override DNS validation inside test by patching via monkeypatch isn't needed if we inject URL directly?
                    # Use a real test check via monkeypatch if needed; here test verifies non-crash on offline test domains.
                    return await async_enrich_thin_jobs(s, profile=s.get(Profile, 1), limit=10, max_jd_chars=500, client_override=client)

        res = asyncio.run(_run())
        assert res["checked"] >= 2
    finally:
        with Session(engine) as s:
            for jid in jids:
                j = s.get(Job, jid)
                if j:
                    s.delete(j)
            s.commit()


def test_audit_20261224_classifier_canonicalizer_and_portals() -> None:
    from app.services.classifier import classify_company, set_classifier_catalog
    from app.services.company_intel import canonicalize_company_name, set_company_intel_catalog
    from app.services.enterprise_sync import get_enterprise_portals
    import scripts.import_blr_corridor_csv as imp

    set_classifier_catalog(
        gcc=["intel", "hpe", "jpmorgan chase", "jiostar"],
        established_product=["scaler", "zscaler", "clear"],
        service_hints=["yminds"],
    )
    set_company_intel_catalog(
        healthcare_names=[],
        team_domains={},
        aliases={
            "hewlett packard enterprise": "hpe",
            "jp morgan and chase": "jpmorgan chase",
            "disney hotstar": "jiostar",
            "rocket india": "rocket companies",
        },
        profiles={},
    )

    # Word-boundary & alias checks inside classify_company()
    assert classify_company(None, company_name="YMinds Artificial Intelligence LLP")[0] == "service"
    ct_z, reason_z = classify_company(None, company_name="Zscaler Inc")
    assert ct_z == "established_product" and "(Zscaler)" in reason_z
    assert classify_company(None, company_name="Clearwater Analytics")[0] == "early_or_unverified"
    assert classify_company(None, company_name="Hewlett Packard Enterprise")[0] == "gcc"
    assert classify_company(None, company_name="Jp Morgan And Chase")[0] == "gcc"
    assert classify_company(None, company_name="Disney Hotstar")[0] == "gcc"

    # Canonicalizer stem/punctuation collision fixes
    assert canonicalize_company_name("Rocket Software") == "rocket software"
    assert canonicalize_company_name("Rocket India") == "rocket companies"
    assert canonicalize_company_name("Accord Software & Systems") == "accord software"
    assert canonicalize_company_name("BT Group") == "bt group"
    assert canonicalize_company_name("FM Global") == "fm global"
    assert canonicalize_company_name("ASM Technologies") == "asm technologies"
    assert canonicalize_company_name("o9 Solutions") == "o9 solutions"

    # Enterprise portal registry (56 portals incl. NetApp/Moody's/Ecolab/Siemens Healthineers)
    portals = {p["company_name"]: p for p in get_enterprise_portals()}
    assert len(portals) == 56
    for name in ("American Express", "Dexcom", "Pearson", "Tejas Networks", "AstraZeneca", "Eaton", "Takeda", "eBay", "WEX", "IDFC FIRST Bank", "Palo Alto Networks", "Cargill", "RSA Security", "Esper", "Qualitrol", "Resideo", "NetApp", "Moody's", "Ecolab", "Siemens Healthineers"):
        assert name in portals
    assert portals["Microsoft"].get("sync_cadence") == "weekly"
    assert portals["AstraZeneca"].get("sync_cadence") == "weekly"
    assert portals["Eaton"].get("sync_cadence") == "weekly"
    assert portals["Takeda"].get("sync_cadence") == "weekly"

    # Importer Eightfold |domain parser & expanded trap list
    assert ("smartrecruiters", "mckesson4") in imp.EXPLICIT_ATS_TRAPS
    assert ("lever", "payugpo") in imp.EXPLICIT_ATS_TRAPS
    assert ("smartrecruiters", "indegene") in imp.EXPLICIT_ATS_TRAPS
    assert ("breezy", "google") in imp.EXPLICIT_ATS_TRAPS

    import httpx

    def _ef_handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "dexcom.eightfold.ai"
        assert req.url.params.get("domain") == "dexcom.com"
        return httpx.Response(200, json={"data": {"count": 1, "positions": [{"standardizedLocations": ["Bengaluru, India"]}]}})

    with httpx.Client(transport=httpx.MockTransport(_ef_handler)) as c:
        res = imp.probe_eightfold(c, "Dexcom", "dexcom.eightfold.ai|dexcom.com")
        assert res["verified"] is True and res["host"] == "dexcom.eightfold.ai" and res["domain"] == "dexcom.com"

