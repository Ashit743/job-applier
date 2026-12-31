"""Targeted regression tests for Agent B audit remediations (scoring v6.0, feedback, AI verify, Gemini v3, Gold-120)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch

from sqlmodel import Session, SQLModel, create_engine

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models import CompanyCatalogEntry, Job, Profile  # noqa: E402
from app.services import ai_verify_service, company_intel, feedback, gemini_sourcing, scoring  # noqa: E402
from app.services.app_config import PersonalConfig  # noqa: E402
from app.services.company_catalog import refresh_company_catalog_cache  # noqa: E402
from scripts import eval_ranking  # noqa: E402


def _canon_profile(*, yoe: float | None = 4.5, skills: list[str] | None = None) -> Profile:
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
        skills_json=json.dumps(
            skills
            if skills is not None
            else [
                "Node.js", "TypeScript", "Fastify", "Express.js", "Python", "FastAPI",
                "REST API", "Microservices", "Distributed Systems", "Kubernetes", "AWS", "Redis", "Docker",
            ]
        ),
        blocked_companies_json="[]",
        work_modes_json=json.dumps(["onsite", "hybrid", "remote"]),
        salary_min=2_500_000,
        salary_currency="INR",
    )


def _temp_engine(tmp_path: Path):
    eng = create_engine(f"sqlite:///{tmp_path / 'audit_ml.db'}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(eng)
    return eng


def test_scoring_version_and_active_cfg_review_location() -> None:
    assert scoring.SCORING_VERSION == "6.0"
    prev = scoring._ACTIVE_PERSONAL_CONFIG
    try:
        scoring.set_active_personal_config(PersonalConfig(allow_remote_india=True))
        # Must read eff (not just explicit cfg arg) so global allow_remote_india=True takes effect!
        assert scoring.is_review_location("India - Remote", "Remote across India.") is True
        scoring.set_active_personal_config(PersonalConfig(allow_remote_india=False))
        assert scoring.is_review_location("India - Remote", "Bengaluru hub.") is False
    finally:
        scoring.set_active_personal_config(prev)


def test_non_blr_hard_cap_mumbai_and_whitefield_uk() -> None:
    profile = _canon_profile()
    jd = "Requirements:\n- 4+ years Python, FastAPI, Redis, Docker, AWS microservices.\n" + ("Details " * 60)

    # Mumbai (#597-style) must be capped <=40 fit and <=25 chance even with AI is_true_match=True!
    sc_mum, det_mum = scoring.score_job(
        profile,
        company_name="JPMorgan Chase",
        title="Software Engineer II - Python",
        location="Mumbai, Maharashtra, India",
        work_mode="unknown",
        jd_raw=jd,
        company_type="gcc",
        existing_ai_verdict={"is_true_match": True, "fit_score": 92},
    )
    assert sc_mum <= 40
    assert det_mum["acceptance_score"] <= 25
    assert det_mum["score_version"] == "v6"

    # Synthetic Whitefield UK must NOT match Bengaluru and must be hard-capped even if remote!
    sc_uk, det_uk = scoring.score_job(
        profile,
        company_name="Northstar Labs",
        title="Backend Engineer II (Node.js)",
        location="Whitefield, UK",
        work_mode="remote",
        jd_raw=jd,
        company_type="established_product",
        existing_ai_verdict={"is_true_match": True, "fit_score": 95},
    )
    assert scoring.is_bengaluru_location("Whitefield, UK") is False
    assert sc_uk <= 40
    assert det_uk["acceptance_score"] <= 25


def test_extract_min_yoe_upgrades_and_guards() -> None:
    assert scoring.extract_min_yoe("discipline10+ years of relevant industry experience") == 10
    assert scoring.extract_min_yoe("Build Python microservices", "Software Engineer_7+ Years_Python_Bangalore") == 7
    assert scoring.extract_min_yoe("·\xa010+ years shipping full-stack products") == 10
    assert scoring.extract_min_yoe("10 or more years of software engineering experience") == 10
    assert scoring.extract_min_yoe("• 1015+ years of experience in software engineering • 610+ years AWS") == 10
    assert scoring.extract_min_yoe("• 610+ years of software engineering experience") == 6
    # Overall leading/design clause must outrank narrower distributed sub-skill clause
    assert (
        scoring.extract_min_yoe(
            "Qualifications:\n- 8+ years of leading design or architecture\n- 3+ years distributed systems"
        )
        == 8
    )
    # Guards remain intact
    assert (
        scoring.extract_min_yoe(
            "Over 50 years of innovation. Requirements:\n- 4+ years software engineering.\n- 8+ years Kubernetes is preferred and a plus."
        )
        == 4
    )
    assert scoring.extract_min_yoe("Ideally 9+ years of Python experience.") is None


def test_acceptance_score_deflattened_ordering_within_cap() -> None:
    profile = _canon_profile()
    base_jd = "Requirements:\n- 4+ years Node.js, TypeScript, Redis, AWS, Docker microservices.\n" + ("Detail " * 55)

    _, d_ai_near = scoring.score_job(
        profile, company_name="ProductCo", title="Backend Engineer II", location="Bengaluru",
        jd_raw=base_jd, company_type="established_product",
        existing_ai_verdict={"is_true_match": False, "fit_score": 78},
    )
    _, d_mumbai = scoring.score_job(
        profile, company_name="GCCCo", title="Software Engineer II - Python", location="Mumbai, India",
        jd_raw=base_jd.replace("Node.js, TypeScript", "Python, FastAPI"), company_type="gcc",
    )
    _, d_7y = scoring.score_job(
        profile, company_name="ProductCo", title="Backend Engineer II", location="Bengaluru",
        jd_raw=base_jd.replace("4+ years", "7+ years"), company_type="established_product",
    )
    _, d_14y_cpp = scoring.score_job(
        profile, company_name="EmbeddedCo", title="Firmware Engineer (C++)", location="Bengaluru",
        jd_raw="Requirements:\n- 14+ years embedded C++ kernel firmware development.\n" + ("Detail " * 55),
        company_type="established_product",
    )
    _, d_svc = scoring.score_job(
        profile, company_name="Infosys Consulting", title="Backend Engineer II", location="Bengaluru",
        jd_raw=base_jd, company_type="service",
    )

    for d in (d_ai_near, d_mumbai, d_7y, d_14y_cpp, d_svc):
        assert 5 <= d["acceptance_score"] <= 25
    assert d_ai_near["acceptance_score"] > d_14y_cpp["acceptance_score"]
    assert d_mumbai["acceptance_score"] > d_14y_cpp["acceptance_score"]
    assert d_7y["acceptance_score"] > d_14y_cpp["acceptance_score"]
    assert d_ai_near["acceptance_score"] > d_svc["acceptance_score"]


def test_go_verb_guard_and_rule_score_orthogonalization() -> None:
    assert scoring._contains_phrase("see your work go from idea to production", "go") is False
    assert scoring._contains_phrase("we go beyond expectations every day", "go") is False
    assert scoring._contains_phrase("experience with go-to-market strategy", "go") is False
    assert scoring._contains_phrase("experience with go, python, or node.js", "go") is True
    assert scoring._contains_phrase("backend engineer (python / go)", "go") is True
    assert scoring._contains_phrase("strong golang microservices background", "go") is True

    profile = _canon_profile()
    # Language-alias bloat (no infra) must score lower than balanced backend + infra JD, and unverified stays < 100
    sc_bloat, det_bloat = scoring.score_job(
        profile, company_name="Acme", title="Software Engineer II - Backend", location="Bengaluru",
        work_mode="hybrid",
        jd_raw="Requirements:\n- 4+ years Node.js, TypeScript, Express.js, Fastify.\n" + ("Product work " * 40),
        company_type="established_product",
    )
    sc_rich, det_rich = scoring.score_job(
        profile, company_name="Acme", title="Software Engineer II - Backend", location="Bengaluru",
        work_mode="hybrid",
        jd_raw="Requirements:\n- 4+ years Node.js, TypeScript, Redis, DynamoDB, Docker, Kubernetes, AWS, distributed microservices, REST API.\n" + ("Product work " * 40),
        company_type="established_product",
    )
    assert sc_rich > sc_bloat
    assert det_rich["rule_score"] < 100


def test_track_mismatch_fn_fixes_and_associate_swe() -> None:
    assert scoring.is_hard_mismatch_title("Senior Software Engineer I")[0] is False
    assert scoring.is_hard_mismatch_title("SDE 1 / 2")[0] is False
    assert scoring.is_hard_mismatch_title("Software Engineer I / II")[0] is False
    assert scoring.is_hard_mismatch_title("AI Engineer – Backend")[0] is False
    assert scoring.is_hard_mismatch_title("Python Backend AI Engineer")[0] is False

    # Still reject genuine ML / AI MLOps and bare junior Associate SWE
    assert scoring.is_hard_mismatch_title("AI ML Ops Software Engineer")[0] is True
    assert scoring.is_hard_mismatch_title("Machine Learning Engineer")[0] is True
    assert scoring.hard_mismatch_code("Associate Software Engineer", "Learn and grow with us.")[0] is True
    assert scoring.hard_mismatch_code("Associate Software Engineer II", "Build APIs.")[0] is False
    assert scoring.hard_mismatch_code("Associate Software Engineer", "3+ years software engineering.")[0] is False


def test_classify_india_remote_review_and_helpers() -> None:
    assert scoring.classify_india_remote_review("Plane", "India", catalog={"plane"}) == (
        True, "catalog_blr_bare_india_review"
    )
    assert scoring.classify_india_remote_review("UnknownXYZ99", "India", catalog={"plane"}) == (False, "")
    assert scoring.classify_india_remote_review("Plane", "Mumbai, India", catalog={"plane"}) == (False, "")
    assert scoring.classify_india_remote_review("Plane", "Whitefield, UK", catalog={"plane"}) == (False, "")

    assert scoring.is_profile_sanity_ok(None)[0] is False
    assert scoring.is_profile_sanity_ok(_canon_profile(yoe=None))[0] is False
    assert scoring.is_profile_sanity_ok(_canon_profile(skills=["Go", "Python"]))[0] is False
    assert scoring.is_profile_sanity_ok(_canon_profile())[0] is True

    # Healthcare zero-delta
    prof = _canon_profile()
    jd = "Requirements:\n- 4+ years Node.js, TypeScript, Redis, AWS, Docker microservices.\n" + ("Detail " * 40)
    s1, d1 = scoring.score_job(prof, company_name="GenericCo", title="Backend Engineer II", location="Bengaluru", jd_raw=jd, company_type="established_product")
    s2, d2 = scoring.score_job(prof, company_name="Optum", title="Backend Engineer II", location="Bengaluru", jd_raw=jd, company_type="established_product")
    assert s1 == s2 and d1["acceptance_score"] == d2["acceptance_score"]


def test_score_job_record_and_apply_ai_verdict_forward_fields(tmp_path: Path) -> None:
    eng = _temp_engine(tmp_path)
    with Session(eng) as s:
        prof = _canon_profile()
        s.add(prof)
        job = Job(
            company_name="Stripe",
            title="Backend Engineer II",
            location="Bengaluru",
            work_mode="unknown",
            canonical_url="https://stripe.example/1",
            dedup_hash="sjr1",
            company_type="established_product",
            primary_apply_kind="direct_ats",
            jd_raw="Requirements:\n- 4+ years Node.js, TypeScript, Redis, AWS microservices.\n" + ("x " * 180),
            date_posted=datetime.now(timezone.utc) - timedelta(days=2),
            enrichment_json=json.dumps({"comp_tier": "tier1_35_plus", "est_25l_plus": True}),
            match_details_json=json.dumps({"embedding_sim": 0.82}),
        )
        s.add(job)
        s.commit()
        s.refresh(job)

        _sc_rec, det_rec = scoring.score_job_record(job, prof, cfg=PersonalConfig(allow_remote_india=True))
        assert det_rec["comp_tier"] == "tier1_35_plus"
        assert det_rec["est_25l_plus"] is True
        assert det_rec["embedding_sim"] == 0.82

        ai_verify_service.apply_ai_verdict(
            s,
            job,
            {
                "is_true_match": True,
                "fit_score": 88,
                "work_mode": "hybrid",
                "company_category": "established_product",
                "company_category_confidence": "low",
            },
            prof,
            cfg=PersonalConfig(allow_remote_india=True),
        )
        s.refresh(job)
        md = json.loads(job.match_details_json)
        assert md["comp_tier"] == "tier1_35_plus"
        assert md["est_25l_plus"] is True
        assert md["embedding_sim"] == 0.82


def test_feedback_referral_requested_denylist_company_tokens_and_cache(tmp_path: Path) -> None:
    feedback.invalidate_feedback_cache()
    eng = _temp_engine(tmp_path)
    with Session(eng) as s:
        s.add(_canon_profile())
        s.add(Job(
            company_name="Nurix Labs",
            title="Nurix Senior Engineer 5 Years Exp - Full Stack Java Spring Scala Kotlin Rust C++ Ruby PHP .NET",
            canonical_url="https://example.com/fb1",
            dedup_hash="fb1",
            status="referral_requested",
        ))
        s.commit()

        assert "referral_requested" in feedback.SOFT_POSITIVE_STATUSES
        co_w, kw_w = feedback.compute_feedback_profile(s)
        assert co_w["nurix labs"] == 1.0
        for bad in ("years", "yr", "yoe", "exp", "full", "stack", "java", "spring", "scala", "kotlin", "rust", "c++", "ruby", "php", ".net", "nurix"):
            assert bad not in kw_w, f"Leaked positive token: {bad} -> {kw_w.get(bad)}"

        # Flip status from referral_requested -> applied and confirm cache invalidates cleanly
        j = s.query(Job).first()
        j.status = "applied"
        s.add(j)
        s.commit()
        co_w2, _kw_w2 = feedback.compute_feedback_profile(s)
        assert co_w2["nurix labs"] == 2.0


def test_gemini_v3_prompt_truncation_go_track_and_no_extension_copy() -> None:
    assert gemini_sourcing.GEMINI_PROMPT_VERSION == "v3_rubric"
    assert gemini_sourcing.GEMINI_MAX_RPM == 11
    assert gemini_sourcing.GEMINI_MIN_GAP_SECS >= 5.2

    src_text = Path(gemini_sourcing.__file__).read_text(encoding="utf-8")
    assert "with extension" not in src_text.lower()

    # Dual-stack Python/Go vs Go-primary
    assert (
        gemini_sourcing.classify_go_stack_track(
            "SDE II - Backend Engineer (Python / Golang)",
            "Requirements: 3+ years Python or Golang backend microservices.",
            "Python/Go",
            "apply_9am_ist",
        )
        == "dual_stack_python_go"
    )
    assert (
        gemini_sourcing.classify_go_stack_track(
            "Go Backend Engineer",
            "Requirements: 4+ years Golang microservices and gRPC.",
            "Go",
            "apply_9am_ist",
        )
        == "go_primary"
    )
    assert (
        gemini_sourcing.classify_go_stack_track(
            "Senior Software Engineer (Go)",
            "Requirements: 4+ years Go microservices and Kubernetes.",
            "",
            "apply_9am_ist",
        )
        == "go_primary"
    )

    # Smart truncation keeps head, middle Requirements, and tail of a 10,000c JD
    long_jd = (
        ("HEAD_INTRO " * 140)
        + ("MIDDLE_FILLER " * 300)
        + "\n\n## Requirements:\n- KEY_REQ_MARKER_42 Node.js TypeScript Redis\n"
        + ("POST_FILLER " * 300)
        + " TAIL_SENTINEL_99"
    )
    clipped = gemini_sourcing._truncate_jd_for_prompt("Backend Engineer", long_jd, max_chars=6000)
    assert len(clipped) <= 6000
    assert "HEAD_INTRO" in clipped
    assert "KEY_REQ_MARKER_42" in clipped
    assert "TAIL_SENTINEL_99" in clipped

    # Verify v3 prompt content + new structured fields parsed cleanly (mocked, $0)
    captured_prompt: list[str] = []

    class _FakeResp:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": json.dumps({
                "min_yoe": 4,
                "max_yoe": 6,
                "yoe_evidence_quote": "4+ years building backend APIs",
                "level_inferred": "mid_sde2",
                "is_remote_india_eligible": True,
                "primary_backend_lang": "Python/Go",
                "role_track": "Backend SWE",
                "is_true_match": True,
                "fit_score": 84,
                "stack_fit": 82,
                "seniority_fit": 88,
                "role_depth": 85,
                "evidence_quote": "Python or Go backend services",
                "confidence": "high",
                "verdict": "Strong dual-stack backend role accepting Python alongside Go.",
                "reject_reason": "",
                "apply_timing": "apply_9am_ist",
                "notice_flag": "not_stated",
                "work_mode": "hybrid",
                "comp_hint": "",
                "must_have_skills": ["Python", "Go"],
                "dealbreakers": [],
                "best_resume_story": "Scaled Node/Python APIs",
                "company_category": "established_product",
                "company_category_confidence": "high",
            })}]}}]}

    class _FakeClient:
        def __init__(self, **_kw): pass
        def __enter__(self): return self
        def __exit__(self, *_a): return False
        def post(self, _url, headers=None, json=None):
            captured_prompt.append(json["contents"][0]["parts"][0]["text"])
            return _FakeResp()

    job = Job(
        company_name="Okta",
        title="Software Engineer II - Backend (Python / Go)",
        location="Bengaluru",
        jd_raw="Requirements: 4+ years building OAuth/OIDC APIs using Python or Go microservices." + (" x" * 200),
        canonical_url="https://example.com/okta",
        dedup_hash="okt1",
    )
    with patch.object(gemini_sourcing, "get_gemini_api_key", return_value="fake-key"), \
         patch.object(gemini_sourcing, "acquire_gemini_slot", return_value=True), \
         patch.object(gemini_sourcing.httpx, "Client", _FakeClient):
        verdict = gemini_sourcing.verify_job_with_gemini(job, _canon_profile())

    assert "OAuth, OIDC" in captured_prompt[0]
    assert "Flutter, React Native" in captured_prompt[0]
    assert "System Test Infrastructure" in captured_prompt[0]
    assert verdict["prompt_version"] == "v3_rubric"
    assert verdict["stack_track"] == "dual_stack_python_go"
    assert verdict["is_true_match"] is True
    assert verdict["level_inferred"] == "mid_sde2"
    assert verdict["is_remote_india_eligible"] is True
    assert verdict["yoe_evidence_quote"] == "4+ years building backend APIs"


def test_eval_gold_120_structure_zero_pii_and_invariants() -> None:
    path = BACKEND_DIR / "tests" / "eval_gold_120.json"
    assert path.exists()
    raw_txt = path.read_text(encoding="utf-8")
    assert re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", raw_txt) == []

    data = json.loads(raw_txt)
    assert data["total_jobs"] == 120
    assert data["grade_distribution"] == {"3": 30, "2": 25, "1": 25, "0": 40}

    report = eval_ranking.evaluate_fixture(path, BACKEND_DIR / "data" / "job_applier.db", force_canonical=True)
    inv = report["live"]["invariants"]
    assert inv["service_leaks"] == 0
    assert inv["yoe_7plus_leaks"] == 0
    assert inv["non_blr_leaks"] == 0
    assert inv["ai_reject_leaks"] == 0
    assert inv["no_jd_override_leaks"] == 0
    assert inv["go_track_leaked_as_match"] == 0
    assert inv["ai_true_match_on_go_primary"] == 0
    assert inv["healthcare_max_delta"] == 0
    assert report["live"]["tie_rate_at_25"] < 0.15
