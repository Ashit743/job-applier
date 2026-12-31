"""Comprehensive unit & integration tests for Ranking v6, Feedback v6, Embeddings, Reranker & Eval Harness.

All tests run strictly against isolated temporary SQLite databases (never touching backend/data/job_applier.db)
and never call Gemini or external HTTP services.
"""
from datetime import datetime, timedelta, timezone
import json
import sys
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import get_session
from app.main import app
from app.models import CompanyAlias, CompanyCatalogEntry, Job, Profile, ResumeVariant
from app.services import company_intel, embeddings, feedback, gemini_sourcing, reranker, scoring
from app.services.company_catalog import refresh_company_catalog_cache
from scripts import eval_ranking


def _make_profile(*, yoe: float = 4.5, blocked: list[str] | None = None) -> Profile:
    return Profile(
        id=1,
        location="Bengaluru",
        years_experience=yoe,
        notice_period="90 days (negotiable to 60 days)",
        preferred_locations_json=json.dumps(["Bengaluru", "Bangalore"]),
        target_roles_json=json.dumps([
            "Software Engineer II",
            "Backend Engineer",
            "Senior Backend Engineer",
            "SDE 2",
        ]),
        skills_json=json.dumps([
            "Node.js", "TypeScript", "Fastify", "Express.js", "Python", "FastAPI",
            "REST API", "Microservices", "Distributed Systems", "Kubernetes", "AWS", "Redis", "Docker",
        ]),
        blocked_companies_json=json.dumps(blocked or ["Deloitte", "Infosys"]),
        work_modes_json=json.dumps(["onsite", "hybrid", "remote"]),
        salary_min=2500000,
        salary_currency="INR",
    )


def _temp_session(tmp_path: Path):
    db_file = tmp_path / "test_v6.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    return engine


def test_scoring_v6_float_yoe_freshness_comp_tier_and_rule_score() -> None:
    profile = _make_profile(yoe=4.5)
    now = datetime.now(timezone.utc)
    jd = (
        "About the Company\nWe build awesome developer tooling with lots of buzzwords like React and Java.\n\n"
        "Requirements:\n"
        "- 5+ years of backend engineering experience\n"
        "- Strong Node.js, TypeScript, and Fastify REST API microservices\n"
        "- Redis, Docker, Kubernetes, and AWS distributed systems\n"
        "\nNice to have:\n- FastAPI or Python\n"
    )
    score_5y, det_5y = scoring.score_job(
        profile,
        company_name="CodeRabbit",
        title="Senior Software Engineer - Backend",
        location="Bengaluru",
        work_mode="remote",
        jd_raw=jd,
        date_posted=now - timedelta(days=5),
        primary_apply_kind="direct_ats",
        company_type="established_product",
        comp_tier="tier1_35_plus",
        est_25l_plus=True,
    )
    assert det_5y["score_version"] == "v6"
    assert det_5y["min_yoe"] == 5
    assert det_5y["yoe_gap"] == 0.5
    # Previously hit -18.0 because 5 != 5.5; now gets +8.0 slight stretch!
    assert any("slight +0.5 yr stretch" in r for r in det_5y["acceptance_reasons"])
    assert any("₹25L" in r for r in det_5y["acceptance_reasons"])
    assert det_5y["rule_score"] == score_5y
    assert det_5y["acceptance_score"] >= 75

    # 6y stretch gets -6.0 (not -18.0)
    jd_6y = jd.replace("5+ years", "6+ years")
    _s6, det_6y = scoring.score_job(
        profile,
        company_name="BitGo",
        title="Backend Engineer",
        location="Bengaluru",
        work_mode="hybrid",
        jd_raw=jd_6y,
        date_posted=now - timedelta(days=5),
        primary_apply_kind="direct_ats",
        company_type="established_product",
    )
    assert det_6y["yoe_gap"] == 1.5
    assert any("Stretch (6+ yrs" in r for r in det_6y["acceptance_reasons"])

    # Undated (+4) must NOT outscore honest 10-day-old ATS posting (+9)
    _su, det_undated = scoring.score_job(
        profile,
        company_name="Acme",
        title="Backend Engineer",
        location="Bengaluru",
        work_mode="hybrid",
        jd_raw=jd,
        date_posted=None,
        primary_apply_kind="direct_ats",
        company_type="established_product",
    )
    _s10, det_10d = scoring.score_job(
        profile,
        company_name="Acme",
        title="Backend Engineer",
        location="Bengaluru",
        work_mode="hybrid",
        jd_raw=jd,
        date_posted=now - timedelta(days=10),
        primary_apply_kind="direct_ats",
        company_type="established_product",
    )
    assert det_10d["acceptance_score"] > det_undated["acceptance_score"]

    # Evergreen >60d gets penalty relative to 10d
    _s90, det_90d = scoring.score_job(
        profile,
        company_name="Acme",
        title="Backend Engineer",
        location="Bengaluru",
        work_mode="hybrid",
        jd_raw=jd,
        date_posted=now - timedelta(days=90),
        primary_apply_kind="direct_ats",
        company_type="established_product",
    )
    assert det_10d["acceptance_score"] - det_90d["acceptance_score"] >= 12


def test_scoring_v6_preserves_rule_score_and_all_hard_gates() -> None:
    profile = _make_profile(yoe=4.5)
    jd = "Requirements:\n- 4+ years Node.js, TypeScript, Redis, Kubernetes, AWS microservices.\n" + ("Detail " * 60)

    # Rule score stays intact when AI verdict blends down/up
    blended, det = scoring.score_job(
        profile,
        company_name="Refold AI",
        title="Backend Engineer",
        location="Bengaluru",
        work_mode="remote",
        jd_raw=jd,
        primary_apply_kind="direct_ats",
        company_type="established_product",
        existing_ai_verdict={"is_true_match": True, "fit_score": 50},
    )
    assert det["rule_score"] > blended

    # Service gate beats high AI fit & embedding sim (de-flattened inside [5..25])
    s_svc, d_svc = scoring.score_job(
        profile,
        company_name="Random Body Shop",
        title="Backend Engineer",
        location="Bengaluru",
        jd_raw=jd,
        company_type="service",
        embedding_sim=0.95,
        existing_ai_verdict={"is_true_match": True, "fit_score": 99},
    )
    assert s_svc <= 25 and 5 <= d_svc["acceptance_score"] <= 25

    # SDE III hard mismatch beats high AI fit & embedding sim (de-flattened inside [5..25])
    s_iii, d_iii = scoring.score_job(
        profile,
        company_name="Synapsewave",
        title="Backend Developer III (Python / Go)",
        location="Bengaluru",
        jd_raw=jd,
        company_type="established_product",
        embedding_sim=0.95,
        existing_ai_verdict={"is_true_match": True, "fit_score": 95},
    )
    assert s_iii <= 32 and 5 <= d_iii["acceptance_score"] <= 25

    # Near-miss AI reject outranks service company inside capped [5..25] band
    _s_nm, d_nm = scoring.score_job(
        profile,
        company_name="ProductCo",
        title="Backend Engineer",
        location="Bengaluru",
        jd_raw=jd,
        company_type="established_product",
        existing_ai_verdict={"is_true_match": False, "fit_score": 75},
    )
    assert d_svc["acceptance_score"] < d_nm["acceptance_score"] <= 25
    assert scoring.SCORING_VERSION == "6.0"

    # Short snippet (<300c) capped <=55 acceptance
    _s_short, d_short = scoring.score_job(
        profile,
        company_name="Microsoft",
        title="Software Engineer II",
        location="Bengaluru",
        jd_raw="Short alert snippet mentioning Node.js.",
        primary_apply_kind="direct_ats",
        company_type="gcc",
    )
    assert d_short["acceptance_score"] <= 55


def test_scoring_v6_heading_anchor_and_unified_yoe_guard() -> None:
    # Early prose contains "requirements" — heading section below MUST win
    jd = (
        "We understand customer requirements and regulatory qualifications across global teams.\n"
        + ("Corporate intro fluff. " * 25)
        + "\n\n## Requirements:\n- 4+ years Python, FastAPI, PostgreSQL, Redis, Docker\n"
    )
    sec = scoring.extract_requirements_section(jd)
    assert "Python, FastAPI" in sec

    # Unified YOE hallucination guard catches both direct claim and range-fit claim, respects negation
    v1 = scoring.flag_ai_yoe_hallucination(
        {"verdict": "Candidate fits the 6-10 years experience range well."}, 4.5
    )
    assert v1 and v1.get("yoe_warning")
    assert "[Note: verify YOE" in v1["verdict"]

    v2 = scoring.flag_ai_yoe_hallucination(
        {"verdict": "Candidate does not meet the 7+ years requirement."}, 4.5
    )
    assert not (v2 or {}).get("yoe_warning")


def test_company_intel_lookup_boundary_and_comp_tier_normalization() -> None:
    company_intel.set_company_intel_catalog(
        healthcare_names=[],
        team_domains={},
        aliases={"prime video & amazon mgm studios": "amazon"},
        profiles={
            "genera": {"comp_tier": "INR 28-50L ($10M First Round)", "stacks": ["go"]},
            "general motors": {"comp_tier": "strong_tier2_25_42", "stacks": ["python"]},
        },
    )
    assert company_intel.lookup_company_profile("Societe Generale Global Solution Centre") is None
    assert company_intel.lookup_company_profile("Genera")["comp_tier"] == "INR 28-50L ($10M First Round)"
    assert company_intel.lookup_company_profile("General Motors")["comp_tier"] == "strong_tier2_25_42"

    # Comp tier normalization across real free-text DB labels
    t1, b1, e1 = company_intel.normalize_comp_tier("INR 35-65L (Series B $77M)")
    assert t1 == "strong_tier2_25_42" and b1 == "INR 35-65L (Series B $77M)" and e1 is True

    t2, b2, e2 = company_intel.normalize_comp_tier("tier1_40_plus")
    assert t2 == "tier1_35_plus" and e2 is True

    t3, _b3, e3 = company_intel.normalize_comp_tier("22L-40L")
    assert t3 == "mid_18_30" and e3 is False

    t4, _b4, e4 = company_intel.normalize_comp_tier("12-22L_est")
    assert t4 == "unverified_small" and e4 is False

    t5, _b5, e5 = company_intel.normalize_comp_tier("tier1_25L_plus")
    assert t5 == "tier1_35_plus" and e5 is True


def test_feedback_v6_no_poisoning_canonical_and_skip_reason(tmp_path: Path) -> None:
    engine = _temp_session(tmp_path)
    with Session(engine) as s:
        s.add(_make_profile(yoe=4.5))
        s.add(CompanyAlias(alias="jp morgan and chase", canonical="jpmorgan chase"))
        s.add(CompanyAlias(alias="bosch group", canonical="bosch"))
        s.commit()
        refresh_company_catalog_cache(s)

        # Legacy unannotated skips mentioning Python / FastAPI / AWS / Kubernetes MUST NOT poison keywords!
        s.add(Job(
            company_name="Bosch Group",
            title="Backend Developer (FastAPI, Python, AWS, Kubernetes)",
            canonical_url="https://example.com/1",
            dedup_hash="d1",
            status="skipped",
            skip_reason="",
        ))
        s.add(Job(
            company_name="Cisco",
            title="Software Engineer - Python, Angular, Systems",
            canonical_url="https://example.com/2",
            dedup_hash="d2",
            status="skipped",
            skip_reason="yoe",
        ))
        # Explicit stack skip on non-protected token ONLY penalizes non-protected token (not Python!)
        s.add(Job(
            company_name="Acme",
            title="Software Engineer - Python & Blockchain",
            canonical_url="https://example.com/3",
            dedup_hash="d3",
            status="skipped",
            skip_reason="stack",
        ))
        s.add(Job(
            company_name="Acme2",
            title="Senior Blockchain Developer",
            canonical_url="https://example.com/4",
            dedup_hash="d4",
            status="skipped",
            skip_reason="stack",
        ))
        # Alias canonicalization: +applied on "JP Morgan and Chase", rejected on "JPMorgan Chase"
        s.add(Job(
            company_name="JP Morgan and Chase",
            title="Software Engineer II",
            canonical_url="https://example.com/5",
            dedup_hash="d5",
            status="applied",
        ))
        s.add(Job(
            company_name="JPMorgan Chase",
            title="Backend Engineer",
            canonical_url="https://example.com/6",
            dedup_hash="d6",
            status="rejected",
        ))
        s.commit()

        co_w, kw_w = feedback.compute_feedback_profile(s)
        diag = feedback.compute_feedback_diagnostics(s)

        for skill in ("python", "aws", "fastapi", "kubernetes", "systems"):
            assert kw_w.get(skill, 0) >= 0, f"Protected token {skill} was poisoned: {kw_w.get(skill)}"
        assert "jpmorgan chase" in co_w and "jp morgan and chase" not in co_w
        assert co_w["jpmorgan chase"] == 1.0  # +2.0 applied - 1.0 rejected
        assert kw_w["blockchain"] <= -2.0
        assert diag["skip_reasons"].get("yoe") == 1
        assert diag["skip_reasons"].get("stack") == 2

        # Single legacy skip (-0.5) causes 0 penalty under Bayesian shrinkage threshold!
        adj_bosch, _ = feedback.feedback_adjustment("Bosch", "Backend Engineer", co_w, kw_w)
        assert adj_bosch == 0


def test_gemini_rubric_prompt_and_go_track_guard() -> None:
    profile = _make_profile(yoe=4.5)
    job = Job(
        company_name="Amazon",
        title="Software Development Engineer II",
        location="Bengaluru",
        jd_raw="Requirements: 3+ years building scalable distributed backend services." + (" Details" * 80),
        canonical_url="https://example.com/amz",
        dedup_hash="amz1",
    )
    captured_prompt: list[str] = []

    class _FakeResp:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": json.dumps({
                "min_yoe": 3,
                "max_yoe": 5,
                "primary_backend_lang": "Go",
                "role_track": "Backend SWE",
                "is_true_match": True,  # Intentionally wrong to test post-check!
                "fit_score": 88,
                "stack_fit": 120,       # Clamped to 100
                "seniority_fit": -5,    # Clamped to 0
                "role_depth": 90,
                "evidence_quote": "scalable distributed backend services",
                "confidence": "bogus",  # Clamped to medium
                "verdict": "Candidate fits the 6-10 years experience range.",
                "reject_reason": "",
                "apply_timing": "future_go_track",
                "notice_flag": "not_stated",
                "work_mode": "hybrid",
                "comp_hint": "",
                "must_have_skills": ["Go"],
                "dealbreakers": ["Go required"],
                "best_resume_story": "",
                "company_category": "gcc",
                "company_category_confidence": "high",
            })}]}}]}

    class _FakeClient:
        def __init__(self, **_kw): pass
        def __enter__(self): return self
        def __exit__(self, *_a): return False
        def post(self, _url, headers=None, json=None):
            assert headers and "x-goog-api-key" in headers
            captured_prompt.append(json["contents"][0]["parts"][0]["text"])
            return _FakeResp()

    with patch.object(gemini_sourcing, "get_gemini_api_key", return_value="test-key-never-real"), \
         patch.object(gemini_sourcing, "acquire_gemini_slot", return_value=True), \
         patch.object(gemini_sourcing.httpx, "Client", _FakeClient):
        out = gemini_sourcing.verify_job_with_gemini(job, profile)

    assert "NEVER assume or reject" in captured_prompt[0]
    assert "Developer III" in captured_prompt[0]
    assert out["prompt_version"] == gemini_sourcing.GEMINI_PROMPT_VERSION
    assert out["is_true_match"] is False  # Go Track post-check enforced!
    assert out["apply_timing"] == "future_go_track"
    assert out["stack_fit"] == 100
    assert out["seniority_fit"] == 0
    assert out["role_depth"] == 90
    assert out["confidence"] == "medium"
    assert out.get("yoe_warning")


def test_embeddings_math_cache_resume_routing_and_near_duplicates(tmp_path: Path) -> None:
    v_a = embeddings.normalize_vector([3.0, 4.0, 0.0])
    v_b = embeddings.normalize_vector([3.0, 4.0, 0.0])
    v_orth = embeddings.normalize_vector([0.0, 0.0, 1.0])
    assert abs(embeddings.cosine_similarity(v_a, v_b) - 1.0) < 1e-6
    assert abs(embeddings.cosine_similarity(v_a, v_orth)) < 1e-6
    blob = embeddings.pack_vector(v_a)
    unpacked = embeddings.unpack_vector(blob)
    assert all(abs(x - y) < 1e-6 for x, y in zip(v_a, unpacked))
    assert embeddings.embedding_bonus_from_cosine(0.30) == 0.0
    assert embeddings.embedding_bonus_from_cosine(0.90) == 8.0

    engine = _temp_session(tmp_path)
    with Session(engine) as s:
        rv1 = ResumeVariant(name="Node Backend", role_focus="Node.js TypeScript")
        rv2 = ResumeVariant(name="Python Backend", role_focus="Python FastAPI")
        jd_body = " ".join([f"distributed backend microservice component{i} reliable scalable api" for i in range(60)])
        j1 = Job(company_name="Acme", title="Backend Engineer A", canonical_url="https://e.com/a", dedup_hash="h1", jd_raw=jd_body, match_score=70, status="discovered")
        j2 = Job(company_name="Acme Corp", title="Backend Engineer B", canonical_url="https://e.com/b", dedup_hash="h2", jd_raw=jd_body, match_score=80, status="applied")
        s.add_all([rv1, rv2, j1, j2])
        s.commit()
        s.refresh(rv1); s.refresh(rv2); s.refresh(j1); s.refresh(j2)

        embeddings.upsert_cached_vector(s, cache_key=f"resume_variant:{rv1.id}", entity_type="resume_variant", entity_id=rv1.id, content_hash="c1", model="m1", vec=[1.0, 0.0, 0.0])
        embeddings.upsert_cached_vector(s, cache_key=f"resume_variant:{rv2.id}", entity_type="resume_variant", entity_id=rv2.id, content_hash="c2", model="m1", vec=[0.0, 1.0, 0.0])
        embeddings.upsert_cached_vector(s, cache_key=f"job_req:{j1.id}", entity_type="job_req", entity_id=j1.id, content_hash="cj1", model="m1", vec=[0.1, 0.99, 0.0])
        embeddings.upsert_cached_vector(s, cache_key=f"job_req:{j2.id}", entity_type="job_req", entity_id=j2.id, content_hash="cj2", model="m1", vec=[0.1, 0.99, 0.0])

        rm = embeddings.score_job_resume_similarity(s, j1.id)
        assert rm["cached"] is True
        assert rm["best_resume_id"] == rv2.id
        assert rm["embedding_bonus"] > 6.0

        # Near-duplicate clustering works end-to-end with company_intel.cluster_near_duplicates!
        clusters = embeddings.find_near_duplicate_clusters(s, jaccard_threshold=0.75, cosine_threshold=0.92)
        assert clusters["cluster_count"] == 1
        assert clusters["duplicate_count"] == 1
        assert clusters["clusters"][0]["representative_id"] == j2.id  # tracked status wins!
        assert clusters["clusters"][0]["duplicate_ids"] == [j1.id]


def test_reranker_gate_l2_logistic_cv_and_guardrails(tmp_path: Path) -> None:
    # Synthetic separable time-ordered dataset
    now = datetime.now(timezone.utc)
    samples = []
    for i in range(60):
        label = 1 if i % 2 == 0 else 0
        x = [0.85 if label else 0.25, -0.2 if label else 0.6, 1.0, 0.2, 0.0, float(label), 0.7 if label else 0.0, 0.8 if label else 0.2, 0.0, 0.85 if label else 0.3, 0.8 if label else 0.3, 1.0]
        samples.append((now - timedelta(days=60 - i), x, label))

    cv = reranker.time_ordered_cv_evaluate(samples)
    assert cv["n_train"] == 45 and cv["n_val"] == 15
    assert cv["val_auc"] is not None and cv["val_auc"] > 0.9

    # Guardrail clamping never alters blocked/service/mismatch/no_jd/go_track jobs
    assert reranker.apply_reranker_safely(10, 0.99, company_type="service", mismatch_hit=False, blocked=False, no_jd_skip=False, go_track=False) == 10
    assert reranker.apply_reranker_safely(25, 0.99, company_type="gcc", mismatch_hit=False, blocked=False, no_jd_skip=False, go_track=True) == 25
    assert reranker.apply_reranker_safely(45, 0.99, company_type="gcc", mismatch_hit=False, blocked=False, no_jd_skip=True, go_track=False) == 45
    assert reranker.apply_reranker_safely(70, 0.99, company_type="gcc", mismatch_hit=False, blocked=False, no_jd_skip=False, go_track=False) == 80

    # Data-readiness gate refuses to persist when below thresholds
    engine = _temp_session(tmp_path)
    with Session(engine) as s:
        st = reranker.get_reranker_status(s)
        assert st["ready"] is False
        res = reranker.train_reranker(s, force_dry_run=False)
        assert res["trained"] is False and res["saved"] is False and res["reason"] == "insufficient_data"


def test_eval_metrics_and_api_routes(tmp_path: Path) -> None:
    assert eval_ranking.precision_at_k([3, 2, 0, 3, 1], k=4, min_rel=2) == 0.75
    assert abs(eval_ranking.recall_at_k([3, 2, 3, 0, 3], k=3, ideal_rel=3) - (2 / 3)) < 1e-9
    assert eval_ranking.ndcg_at_k([3, 2, 1, 0], k=4) == 1.0
    assert eval_ranking.ndcg_at_k([0, 1, 2, 3], k=4) < 0.8

    engine = _temp_session(tmp_path)
    with Session(engine) as s:
        s.add(_make_profile(yoe=4.5))
        s.add(Job(
            company_name="CodeRabbit",
            title="Senior Software Engineer - Backend",
            location="Bengaluru",
            work_mode="remote",
            canonical_url="https://example.com/cr",
            dedup_hash="cr1",
            company_type="established_product",
            primary_apply_kind="direct_ats",
            jd_raw="Requirements:\n- 5+ years Node.js, TypeScript, Redis, Kubernetes, AWS.\n" + ("x " * 200),
            date_posted=datetime.now(timezone.utc) - timedelta(days=4),
            match_score=80,
            status="discovered",
        ))
        s.commit()

    def _override_session():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = _override_session
    try:
        client = TestClient(app)
        assert client.get("/api/jobs/embeddings/status").status_code == 200
        assert client.get("/api/jobs/near-duplicates").status_code == 200
        assert client.get("/api/analytics/feedback-diagnostics").status_code == 200
        rr = client.get("/api/analytics/reranker")
        assert rr.status_code == 200 and rr.json()["ready"] is False
        tr = client.post("/api/analytics/reranker/train")
        assert tr.status_code == 200 and tr.json()["saved"] is False
        rs = client.post("/api/jobs/rescore-all")
        assert rs.status_code == 200 and rs.json()["rescored"] == 1 and rs.json()["score_version"] == "v6"
        jobs_list = client.get("/api/jobs?sort=acceptability_desc").json()
        assert jobs_list[0]["match_details"]["score_version"] == "v6"
        assert jobs_list[0]["match_details"]["rule_score"] is not None
        assert jobs_list[0]["canonical_company"] == "coderabbit"
        rm = client.get(f"/api/jobs/{jobs_list[0]['id']}/resume-match")
        assert rm.status_code == 200 and rm.json()["cached"] is False
    finally:
        app.dependency_overrides.pop(get_session, None)
