from collections import deque
import json
import os
import re
import threading
import time
from typing import TYPE_CHECKING, Any
import httpx
from sqlmodel import Session

from ..models import Job, Profile
from .ats import detect_ats_type
from .ingestion import RawJobPosting, ingest_postings, record_sync_run
from .scoring import is_bad_apply_domain

if TYPE_CHECKING:
    from .app_config import PersonalConfig

# Shared rolling-window Gemini RPM guard across ALL callers (free tier cap is 15 RPM)
GEMINI_MAX_RPM = 11
GEMINI_MIN_GAP_SECS = 5.2
_GEMINI_RATE_LOCK = threading.Lock()
_GEMINI_CALL_TIMESTAMPS: deque[float] = deque()


def acquire_gemini_slot(should_cancel=None) -> bool:
    """Wait politely until both >=5.2s gap AND <=11 calls in the trailing 60s window hold. False if cancelled."""
    while True:
        if should_cancel and should_cancel():
            return False
        wait_for = 0.0
        with _GEMINI_RATE_LOCK:
            now = time.monotonic()
            while _GEMINI_CALL_TIMESTAMPS and (now - _GEMINI_CALL_TIMESTAMPS[0]) >= 60.0:
                _GEMINI_CALL_TIMESTAMPS.popleft()
            if len(_GEMINI_CALL_TIMESTAMPS) >= GEMINI_MAX_RPM:
                wait_for = max(wait_for, 60.0 - (now - _GEMINI_CALL_TIMESTAMPS[0]) + 0.15)
            if _GEMINI_CALL_TIMESTAMPS:
                gap = now - _GEMINI_CALL_TIMESTAMPS[-1]
                if gap < GEMINI_MIN_GAP_SECS:
                    wait_for = max(wait_for, GEMINI_MIN_GAP_SECS - gap)
            if wait_for <= 0.0:
                _GEMINI_CALL_TIMESTAMPS.append(now)
                return True
        time.sleep(min(wait_for, 0.4))


def get_gemini_api_key() -> str:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if key:
        return key
    if os.getenv("LLM_PROVIDER", "").strip().lower() == "gemini":
        return os.getenv("LLM_API_KEY", "").strip()
    return ""


def get_gemini_model() -> str:
    return os.getenv("GEMINI_MODEL", "").strip() or os.getenv("LLM_MODEL", "").strip() or "gemini-3.5-flash-lite"


def gemini_status() -> dict[str, Any]:
    key = get_gemini_api_key()
    return {
        "configured": bool(key),
        "model": get_gemini_model(),
        "features": ["jd_verifier"],
        "setup_url": "https://aistudio.google.com/rate-limit",
        "note": (
            "Dedicated to JD verification on Gemini Free Tier using the cheapest/highest-quota Flash-Lite model. "
            "Google Search grounding API requires a billed/paid AI Studio project."
        ),
    }


GEMINI_PROMPT_VERSION = "v3_rubric"

_VALID_LEVEL_INFERRED = frozenset({
    "junior", "mid_sde2", "senior_5_6y", "overlevel_7plus_staff", "lead_mgr", "unknown",
})
_PY_OR_NODE_ACCEPTED_RE = re.compile(
    r"\b(?:python|fastapi|django|flask|node(?:\.js|js)?|fastify|express(?:\.js)?)\b",
    re.I,
)
_GO_TOKEN_RE = re.compile(r"\bgo(?:lang)?\b", re.I)


def _truncate_jd_for_prompt(title: str, jd_clean: str, max_chars: int = 6000) -> str:
    """Smart JD truncation: keep title, first 1500c, extracted qualifications section, and last 800c."""
    if len(jd_clean) <= max_chars:
        return jd_clean
    from .scoring import extract_requirements_section

    head = jd_clean[:1500]
    req_sec = extract_requirements_section(jd_clean)
    tail = jd_clean[-800:] if len(jd_clean) > 2300 else ""
    parts: list[str] = [head]
    if req_sec and req_sec.strip() not in head:
        parts.append("\n[...QUALIFICATIONS / REQUIREMENTS SECTION...]\n" + req_sec[: max(1500, max_chars - 2400)])
    if tail and tail.strip() not in parts[-1] and tail.strip() not in head:
        parts.append("\n[...END OF JD...]\n" + tail)
    combined = "\n".join(parts)
    return combined[:max_chars]


def classify_go_stack_track(
    title: str,
    jd_raw: str,
    primary_lang: str,
    apply_timing: str,
    *,
    cfg: "PersonalConfig | None" = None,
) -> str:
    """Classify a role as 'go_primary', 'dual_stack_python_go', or 'core' using scoring.is_go_role()."""
    from .scoring import extract_requirements_section, is_go_role

    pl = (primary_lang or "").strip()
    pl_has_go = bool(_GO_TOKEN_RE.search(pl))
    pl_has_core = bool(_PY_OR_NODE_ACCEPTED_RE.search(pl))
    # Explicit Go-only primary language (e.g. "Go", "Golang", "Go/Rust", "Go/Java")
    if pl_has_go and not pl_has_core:
        return "go_primary"

    go_flagged = is_go_role(title, jd_raw, {"primary_backend_lang": pl}, cfg=cfg)
    if not go_flagged and apply_timing != "future_go_track":
        return "core"

    # Distinguish dual-stack roles where Python or Node.js backend is genuinely accepted alongside Go.
    req_low = extract_requirements_section(jd_raw).lower()
    if pl_has_core or bool(_PY_OR_NODE_ACCEPTED_RE.search(f"{title}\n{req_low}")):
        return "dual_stack_python_go"
    return "go_primary"


def _truncate_word_boundary(text: str, max_len: int = 240) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= max_len:
        return clean
    clipped = clean[: max_len - 1]
    sp = clipped.rfind(" ")
    if sp >= max_len // 2:
        clipped = clipped[:sp]
    return clipped.rstrip(" ,;:-—") + "…"


def _clamp_int_0_100(val: Any, fallback: int = 0) -> int:
    try:
        if val is None or isinstance(val, bool):
            return max(0, min(100, int(fallback)))
        return max(0, min(100, int(round(float(val)))))
    except (TypeError, ValueError):
        return max(0, min(100, int(fallback)))


def verify_job_with_gemini(
    job: Job,
    profile: Profile,
    *,
    should_cancel=None,
    cfg: "PersonalConfig | None" = None,
) -> dict[str, Any]:
    """Use Gemini to strictly audit the real JD Qualifications against the candidate's Profile + PersonalConfig."""
    api_key = get_gemini_api_key()
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not configured in backend/.env.")

    from . import scoring

    hard_max_yoe = int(cfg.hard_max_min_yoe) if cfg is not None else int(scoring.HARD_MAX_MIN_YOE)
    stretch_yoe = int(cfg.stretch_yoe) if cfg is not None else max(1, hard_max_yoe - 1)
    min_jd_chars = int(cfg.min_jd_chars_for_ai) if cfg is not None else 300
    future_skills = ", ".join(cfg.future_track_skills) if (cfg is not None and cfg.future_track_skills) else "Go / Golang"
    yoe = profile.years_experience if profile.years_experience is not None else (cfg.candidate_yoe if cfg is not None else 4)
    candidate_yoe = float(yoe)
    curr_co = profile.current_company or "current company"
    curr_title = profile.current_title or "Software Engineer"
    notice = profile.notice_period or "not stated"
    try:
        pref_locs = json.loads(profile.preferred_locations_json or "[]")
    except json.JSONDecodeError:
        pref_locs = []
    try:
        skills_list = json.loads(profile.skills_json or "[]")
    except json.JSONDecodeError:
        skills_list = []
    loc_str = ", ".join(str(x) for x in pref_locs) if pref_locs else (profile.location or "Any")
    if any(k in loc_str.lower() for k in ("bengaluru", "bangalore")):
        loc_str = f"{loc_str} (Bengaluru / Bangalore / BLR are the exact same city)"
    skills_str = ", ".join(str(x) for x in skills_list[:20]) if skills_list else "See JD"
    has_node_python_profile = any(k in skills_str.lower() for k in ("node.js", "typescript", "fastify", "python"))
    jd_clean = (job.jd_raw or "").strip()
    is_stub = len(jd_clean) < min_jd_chars
    stub_note = (
        "\nIMPORTANT — SHORT/EMAIL-ALERT STUB RULE:\n"
        "- Full JD is NOT available yet; only title, company, location, and a brief alert snippet are provided.\n"
        "- Audit strictly from title, level, company tier, and any explicit stack/domain terms shown. NEVER invent hidden JD requirements.\n"
        "- Keep verdict concise and end with '(based on alert/title metadata)'.\n"
        if is_stub
        else ""
    )

    jd_prompt_slice = _truncate_jd_for_prompt(job.title, jd_clean, max_chars=6000)
    model = get_gemini_model()
    prompt = f"""You are a strict technical recruiter auditing a job posting for this candidate.
Return ONLY valid JSON with exact keys:
- "min_yoe": integer or null (overall minimum years of experience required, NOT a sub-skill)
- "max_yoe": integer or null
- "yoe_evidence_quote": string (verbatim quote <=160 chars proving min_yoe/max_yoe, or empty string if none)
- "level_inferred": string (EXACTLY one of "junior", "mid_sde2", "senior_5_6y", "overlevel_7plus_staff", "lead_mgr", "unknown")
- "is_remote_india_eligible": boolean or null (true if explicitly India-remote eligible, false if restricted outside India/non-BLR onsite, null if unstated)
- "primary_backend_lang": string (e.g. "Node.js/TypeScript", "Python", "Python/Go", "Java/Spring Boot", "Go", "C++", "Rust", "None/Frontend", "Hardware/Embedded")
- "role_track": string (e.g. "Backend SWE", "Full Stack", "Data Eng", "DevOps/Infra", "Security/IAM", "ML/AI", "QA/SDET", "Product Manager", "Hardware")
- "is_true_match": boolean
- "fit_score": integer 0-100
- "stack_fit": integer 0-100 (backend stack alignment based strictly on JD evidence)
- "seniority_fit": integer 0-100 (YOE & level alignment vs candidate_yoe)
- "role_depth": integer 0-100 (true backend/distributed systems SWE vs support/QA/devops/frontend)
- "evidence_quote": string (1 short verbatim quote <=200 chars from JD supporting the verdict, or empty string if stub)
- "confidence": string (EXACTLY one of "high", "medium", "low")
- "verdict": string (concise 1-sentence explanation, never just one word)
- "reject_reason": string (empty if is_true_match is true)
- "team_domain": string (e.g. "Payments", "Platform", "Cloud Infra", "Identity/Auth", "Gaming", "Developer Tools", "Fintech", "Marketplace", "Observability", "E-commerce", "Security", "Core Backend")
- "apply_timing": string (EXACTLY one of "apply_9am_ist", "referral_first", "future_go_track", "skip")
- "notice_flag": string (EXACTLY one of "immediate_30d", "standard_60d_ok", "not_stated")
- "work_mode": string (EXACTLY one of "remote", "hybrid", "onsite", "unknown")
- "comp_hint": string (salary/equity/ESOP clues mentioned in JD, or empty string)
- "must_have_skills": array of up to 5 short strings (key non-negotiable skills from Qualifications)
- "dealbreakers": array of up to 3 short strings (real blockers like "Go required", "Mobile-first Flutter/RN", "System Test/Benchmarking", "24x7 pager", "immediate joiner", or empty array)
- "best_resume_story": string (pick the ONE best matching candidate highlight from the candidate's profile/resume, or empty string)
- "company_category": string (EXACTLY one of "gcc", "established_product", "early_startup", "service", "unknown" — infer from the JD's company description)
- "company_category_confidence": string (EXACTLY one of "high", "medium", "low")

CANDIDATE RULES (STRICT, derived from Profile & Config):
- EVIDENCE-ONLY RULE: Judge STRICTLY from the provided JD text. NEVER assume or reject a company (such as Amazon, Google, Microsoft, Oracle, Apple, Uber, PayPal) requires Java, C++, Go, or Scala when the provided JD does NOT explicitly require those languages!
- Experience (candidate_yoe): EXACTLY {candidate_yoe:g} years ({curr_title} at {curr_co}). Notice period: {notice}. NEVER claim or imply the candidate meets or exceeds a higher YOE threshold (if a role requires >= {candidate_yoe + 1:g} years, explicitly state the gap, e.g. "{candidate_yoe:g}y vs {candidate_yoe + 1:g}+y required").
- YOE ceiling: min_yoe up to {stretch_yoe} years is acceptable (mark {stretch_yoe}+ as a stretch fit with apply_timing="referral_first" if stack matches strongly). Hard reject ONLY if overall min_yoe >= {hard_max_yoe}.
- Reject over-level titles such as Developer III, Backend Developer III, SDE III, SDE 3, Staff, Principal, Architect, LMTS, Engineering Manager, or SDM unless clearly scoped as SWE II / mid-level 2-6y.
- Primary skills from Profile: {skills_str}.
{"- Python backend roles (FastAPI, Django, Flask, or general Python SDE/Backend Engineer) ARE FULLY ACCEPTABLE — do NOT reject a Python backend role just because primary production language is Node.js! Only reject Python roles if they are Data Engineer, ETL, Spark/Databricks, MLOps, or ML/Data Science." if has_node_python_profile else ""}
- Future-track ({future_skills}) rule: If Go/Golang is the ONLY/primary required backend language (without Python or Node.js/TypeScript backend accepted), set is_true_match=false, primary_backend_lang="Go", apply_timing="future_go_track", and reject_reason="Go/Golang primary stack (kept for Future Go Track)". If Python or Node.js backend IS genuinely accepted alongside Go (e.g. "Python or Go"), label primary_backend_lang="Python/Go" (or "Node.js/Go") and evaluate fairly!
- IAM / Security SaaS nuance: Building OAuth, OIDC, or SSO APIs/integrations in Node.js/TypeScript/Python at an IAM or Security SaaS company (e.g. Okta, Auth0, Ping) is a VALID Backend/Full-Stack role — do NOT reject just because the company is in Identity/Security! Reject ONLY applied cryptography, X.509/PKI internals, AppSec/pentesting, threat research, or pure IAM security-specialist roles.
- Mobile-first Fullstack reject: Reject full-stack roles where Flutter, React Native, iOS, or Android is required as a primary front-end/mobile focus.
- System Test / Benchmarking reject: Reject System Test Infrastructure, QA/SDET automation frameworks, and performance-benchmarking-only roles.
- Reject non-matching primary backend languages (Java/Spring Boot backend even if TS/React frontend, Rust-only, C++/systems), AUTOSAR/embedded, silicon/hardware, factory automation, docs sites, Salesforce Apex, Product Manager, DevOps/Terraform-only, Staff/Principal/Architect/LMTS.
- Preferred location: {loc_str}.
- Company preference: established product company or GCC (flag agencies/IT services/staffing and early-stage unknown).
- Set apply_timing="apply_9am_ist" when is_true_match=true and (min_yoe is null or min_yoe < {stretch_yoe}); "referral_first" when is_true_match=true and min_yoe == {stretch_yoe}.
{stub_note}
JOB TO AUDIT:
Company: {job.company_name}
Title: {job.title}
Location: {job.location}
Salary: {job.salary_text or "Not listed"}
JD:
{jd_prompt_slice}
"""

    url_tmpl = "https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
    fallback_models = [model] + ([m for m in ("gemini-3.1-flash-lite", "gemini-2.5-flash") if m != model])
    used_model = model
    last_exc: Exception | None = None
    text = ""
    with httpx.Client(timeout=35.0) as client:
        for mdl in fallback_models:
            if not acquire_gemini_slot(should_cancel=should_cancel):
                raise RuntimeError("Cancelled while waiting for Gemini quota slot.")
            try:
                resp = client.post(
                    url_tmpl.format(m=mdl),
                    headers={"x-goog-api-key": api_key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
                    },
                )
                if resp.status_code == 503:
                    last_exc = httpx.HTTPStatusError("503 Service Unavailable", request=resp.request, response=resp)
                    continue
                resp.raise_for_status()
                text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                used_model = mdl
                break
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                if exc.response.status_code == 503:
                    continue
                raise
    if not text:
        if last_exc:
            raise last_exc
        raise ValueError("Empty response from Gemini API.")
    model = used_model
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Unexpected non-object JSON response from Gemini.")
    raw_cat = str(parsed.get("company_category") or "unknown").strip().lower()
    raw_conf = str(parsed.get("company_category_confidence") or "low").strip().lower()
    raw_rubric_conf = str(parsed.get("confidence") or "").strip().lower()
    confidence = raw_rubric_conf if raw_rubric_conf in {"high", "medium", "low"} else "medium"
    fit_score = _clamp_int_0_100(parsed.get("fit_score"), 0)
    stack_fit = _clamp_int_0_100(parsed.get("stack_fit"), fit_score)
    seniority_fit = _clamp_int_0_100(parsed.get("seniority_fit"), fit_score)
    role_depth = _clamp_int_0_100(parsed.get("role_depth"), fit_score)
    evidence_quote = str(parsed.get("evidence_quote") or "")[:220].strip()
    primary_lang = str(parsed.get("primary_backend_lang") or "")
    apply_timing = (
        str(parsed.get("apply_timing") or "")
        if parsed.get("apply_timing") in {"apply_9am_ist", "referral_first", "future_go_track", "skip"}
        else ""
    )
    raw_level = str(parsed.get("level_inferred") or "unknown").strip().lower()
    level_inferred = raw_level if raw_level in _VALID_LEVEL_INFERRED else "unknown"
    raw_rem_in = parsed.get("is_remote_india_eligible")
    is_remote_india_eligible = raw_rem_in if isinstance(raw_rem_in, bool) else None
    yoe_evidence_quote = str(parsed.get("yoe_evidence_quote") or "")[:180].strip()

    is_true_match = bool(parsed.get("is_true_match", False))
    reject_reason = str(parsed.get("reject_reason") or "")
    stack_track = classify_go_stack_track(job.title, jd_clean, primary_lang, apply_timing, cfg=cfg)
    if stack_track == "go_primary":
        is_true_match = False
        apply_timing = "future_go_track"
        if not reject_reason:
            reject_reason = "Go/Golang primary stack (kept for Future Go Track)"
    verdict_dict: dict[str, Any] = {
        "min_yoe": parsed.get("min_yoe"),
        "max_yoe": parsed.get("max_yoe"),
        "yoe_evidence_quote": yoe_evidence_quote,
        "level_inferred": level_inferred,
        "is_remote_india_eligible": is_remote_india_eligible,
        "primary_backend_lang": primary_lang,
        "stack_track": stack_track,
        "role_track": str(parsed.get("role_track") or ""),
        "is_true_match": is_true_match,
        "fit_score": fit_score,
        "stack_fit": stack_fit,
        "seniority_fit": seniority_fit,
        "role_depth": role_depth,
        "evidence_quote": evidence_quote,
        "confidence": confidence,
        "verdict": str(parsed.get("verdict") or "").strip(),
        "reject_reason": reject_reason,
        "team_domain": str(parsed.get("team_domain") or "")[:60],
        "apply_timing": apply_timing,
        "notice_flag": str(parsed.get("notice_flag") or "not_stated") if parsed.get("notice_flag") in {"immediate_30d", "standard_60d_ok", "not_stated"} else "not_stated",
        "work_mode": str(parsed.get("work_mode") or "unknown").lower() if str(parsed.get("work_mode") or "").lower() in {"remote", "hybrid", "onsite", "unknown"} else "unknown",
        "comp_hint": str(parsed.get("comp_hint") or "")[:120],
        "must_have_skills": [str(x)[:40] for x in (parsed.get("must_have_skills") or [])[:5]],
        "dealbreakers": [str(x)[:60] for x in (parsed.get("dealbreakers") or [])[:3]],
        "best_resume_story": _truncate_word_boundary(str(parsed.get("best_resume_story") or ""), 240),
        "company_category": raw_cat if raw_cat in {"gcc", "established_product", "early_startup", "service", "unknown"} else "unknown",
        "company_category_confidence": raw_conf if raw_conf in {"high", "medium", "low"} else "low",
        "verification_basis": "stub_metadata" if is_stub else "full_jd",
        "prompt_version": GEMINI_PROMPT_VERSION,
        "model": model,
    }
    annotated = scoring.flag_ai_yoe_hallucination(verdict_dict, candidate_yoe)
    return annotated if isinstance(annotated, dict) else verdict_dict


def apply_gemini_company_category(
    session: Session,
    job: Job,
    verdict: dict[str, Any],
    profile: Profile | None,
) -> bool:
    """Persist high-confidence Gemini company_category to companycatalogentry without overwriting seeded/curated rows."""
    from sqlmodel import select
    from ..models import CompanyCatalogEntry
    from .classifier import classify_company, get_classifier_overrides
    from .company_catalog import record_detected_company, refresh_company_catalog_cache
    from .company_intel import canonicalize_company_name

    cat = str(verdict.get("company_category") or "").strip().lower()
    conf = str(verdict.get("company_category_confidence") or "").strip().lower()
    if conf != "high" or cat not in {"gcc", "established_product", "service"}:
        return False
    canon = canonicalize_company_name(job.company_name)
    if not canon:
        return False
    # Never overwrite or contradict any existing seeded or user-curated catalog row
    exists = session.exec(
        select(CompanyCatalogEntry.id).where(CompanyCatalogEntry.key == canon).limit(1)
    ).first()
    if exists is not None:
        return False
    allowlist, _extra = get_classifier_overrides()
    allowlist_set = set(allowlist)
    if cat == "service" and canon in allowlist_set:
        return False
    inserted = record_detected_company(
        session,
        job.company_name,
        cat,
        origin="auto_gemini_jd",
        reason=f"High-confidence Gemini JD classification ({cat})",
        commit=False,
    )
    if inserted:
        session.flush()
        refresh_company_catalog_cache(session)
        ctype, creason = classify_company(profile, company_name=job.company_name, jd_raw=job.jd_raw)
        if cat == "service" and ctype != "service":
            ctype = "service"
            creason = "High-confidence Gemini JD classification (service)"
        job.company_type = ctype
        job.company_type_reason = creason
    elif cat == "service":
        # Non-catalog short/generic company name skipped from global substring hints; still refresh this job.
        job.company_type = "service"
        job.company_type_reason = "High-confidence Gemini JD classification (service)"

    if cat == "service" and job.company_type == "service":
        # Immediately rescore cleanly so the service-company cap takes effect without deactivating tracked rows.
        from .app_config import get_personal_config
        from .scoring import score_job_record

        try:
            existing_meta = json.loads(job.match_details_json or "{}")
            existing_av = existing_meta.get("ai_verdict") if isinstance(existing_meta, dict) else None
        except (json.JSONDecodeError, TypeError):
            existing_av = None
        try:
            eff_cfg = get_personal_config(session)
        except Exception:
            eff_cfg = None
        eff_av = verdict if (isinstance(verdict, dict) and "is_true_match" in verdict) else existing_av
        score, details = score_job_record(
            job,
            profile,
            cfg=eff_cfg,
            existing_ai_verdict=eff_av if isinstance(eff_av, dict) else None,
        )
        job.match_score = score
        job.match_details_json = json.dumps(details)
    return inserted


def search_jobs_with_gemini(
    session: Session,
    *,
    profile: Profile | None,
    query: str,
    location: str = "Bengaluru, India",
) -> dict[str, Any]:
    """Use Gemini Google Search grounding to discover verified official URLs ONLY from groundingChunks."""
    api_key = get_gemini_api_key()
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not configured in backend/.env.")

    model = get_gemini_model()
    prompt = (
        f"Search for real, currently open {query} job postings in {location} "
        "from established product companies or GCCs (prefer direct official career portals: "
        "myworkdayjobs.com, greenhouse.io, lever.co, ashbyhq.com, smartrecruiters.com, "
        "amazon.jobs, oraclecloud.com, careers.google.com, careers.microsoft.com). "
        "Target 2 to 5 years experience only (no Staff, Principal, LMTS, Architect, 6+ years, "
        "no IT service/staffing agencies). List each matching job title, company, and experience level."
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    acquire_gemini_slot()
    with httpx.Client(timeout=45.0) as client:
        resp = client.post(
            url,
            headers={"x-goog-api-key": api_key},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "tools": [{"google_search": {}}],
            },
        )
        resp.raise_for_status()
        data = resp.json()

    cand = (data.get("candidates") or [{}])[0]
    grounding = cand.get("groundingMetadata") or {}
    chunks = grounding.get("groundingChunks") or []

    postings: list[RawJobPosting] = []
    for ch in chunks:
        web = ch.get("web") or {}
        uri = (web.get("uri") or "").strip()
        title = (web.get("title") or "").strip()
        if not uri or is_bad_apply_domain(uri):
            continue
        ats = detect_ats_type(uri)
        # Keep only official ATS / company portals or LinkedIn/Instahyre (skip generic blog/list pages)
        is_job_portal = ats in {
            "greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee", "workday", "instahyre",
        } or any(
            d in uri.lower()
            for d in ("amazon.jobs", "oraclecloud.com", "careers.google.com", "careers.microsoft.com", "linkedin.com/jobs/view")
        )
        if not is_job_portal:
            continue
        postings.append(RawJobPosting(
            source_name="gemini_search",
            company_name=title.split(" - ")[-1].strip()[:80] if " - " in title else "Unknown",
            title=title[:160] or "Backend Role (Gemini Grounded)",
            location=location,
            apply_url=uri,
            source_url=uri,
            jd_raw="Discovered via Gemini Google Search grounding — open URL & paste/enrich full JD.",
            ats_type=ats,
            primary_apply_kind="direct_ats" if ats != "linkedin" else "board",
        ))

    stats = ingest_postings(session, postings, profile=profile, source_label="gemini_search")
    record_sync_run(
        session,
        source_name="gemini_search",
        company_name=query,
        status="ok",
        fetched=len(chunks),
        added=stats["added"],
        merged=stats["merged"],
        filtered=stats["filtered_out"],
    )
    return {
        "grounding_links_found": len(chunks),
        "official_job_links_kept": len(postings),
        "added": stats["added"],
        "merged": stats["merged"],
        "filtered_out": stats["filtered_out"],
        "model": model,
    }
