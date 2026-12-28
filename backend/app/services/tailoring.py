import html
import json
import os
import re
from typing import Any
import httpx

from ..models import Job, Profile, ResumeVariant
from .gemini_sourcing import acquire_gemini_slot
from .scoring import SKILL_ALIASES, _contains_phrase, _load_list, _matches_skill

STOPWORDS = {
    "with", "that", "this", "from", "have", "your", "will", "about", "into", "more", "than",
    "they", "them", "been", "being", "such", "also", "very", "just", "over", "under", "each",
    "work", "working", "team", "teams", "role", "roles", "experience", "years", "strong",
    "build", "building", "using", "across", "including", "skills", "required", "preferred",
    "ability", "good", "great", "plus", "must", "nice", "join", "help", "company", "product",
    "software", "engineer", "engineering", "developer", "development", "design", "systems",
    "services", "data", "code", "technical", "technology", "technologies", "environment",
    "production", "solutions", "customers", "business", "impact", "opportunity", "hands",
}

TECH_GAP_TERMS = [
    "Node.js", "TypeScript", "JavaScript", "Fastify", "Express", "NestJS", "Python", "Go", "Golang",
    "Java", "Spring Boot", "Rust", "Kotlin", "C++", "GraphQL", "gRPC", "REST API", "Kafka",
    "RabbitMQ", "SQS", "Redis", "PostgreSQL", "MySQL", "MongoDB", "DynamoDB", "Cassandra",
    "Elasticsearch", "ClickHouse", "Kubernetes", "Docker", "Terraform", "Helm", "ArgoCD",
    "AWS", "GCP", "Azure", "OpenTelemetry", "Prometheus", "Grafana", "React", "Next.js", "Vue.js",
    "CI/CD", "GitHub Actions", "Microservices", "Event-Driven", "Distributed Systems", "LLM", "AI",
]


def get_llm_status() -> dict[str, Any]:
    provider = os.getenv("LLM_PROVIDER", "").strip().lower()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    model = os.getenv("LLM_MODEL", "").strip()
    # Keep GEMINI_API_KEY reserved strictly for JD verification unless LLM_PROVIDER=gemini is explicitly set.
    if provider == "gemini" and not api_key:
        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        model = model or os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.5-flash-lite"
    ollama_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").strip()
    configured = False
    if provider == "ollama":
        configured = bool(model)
    elif provider in {"gemini", "openai"}:
        configured = bool(api_key)
    return {
        "configured": configured,
        "mode": "llm" if configured else "template",
        "provider": provider if configured else "grounded_local",
        "model": model or ("" if not configured else "default"),
        "ollama_base_url": ollama_url if provider == "ollama" else "",
    }


def _extract_resume_bullets(notes: str) -> list[str]:
    bullets: list[str] = []
    for raw_line in (notes or "").splitlines():
        line = raw_line.strip()
        if line.startswith(("*", "- ")) and len(line) > 25:
            cleaned = line.lstrip("*-• ").strip()
            # Skip education / meta prep notes
            low = cleaned.lower()
            if low.startswith(("b.tech", "current ctc", "interview coding", "currently studying", "story draft")):
                continue
            bullets.append(cleaned)
    return bullets


def _rank_bullets_for_jd(bullets: list[str], jd_text: str, title: str) -> list[str]:
    haystack = f"{title}\n{jd_text}".lower()
    jd_words = {
        w for w in re.findall(r"[a-z0-9.+#-]{3,}", haystack) if w not in STOPWORDS
    }
    scored = []
    for b in bullets:
        b_words = {w for w in re.findall(r"[a-z0-9.+#-]{3,}", b.lower()) if w not in STOPWORDS}
        overlap = len(b_words & jd_words)
        scored.append((overlap, b))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [b for _s, b in scored[:5]]


def _find_jd_keywords(profile: Profile | None, jd_text: str, title: str) -> tuple[list[str], list[str]]:
    haystack = f"{title}\n{jd_text}".lower()
    skills = _load_list(profile.skills_json) if profile else []
    skills_low = {s.lower() for s in skills}
    matched: list[str] = []
    for s in skills:
        if _matches_skill(haystack, s):
            matched.append(s)

    covered_terms = set(skills_low)
    for s in skills_low:
        covered_terms.update(SKILL_ALIASES.get(s, ()))

    missing: list[str] = []
    for term in TECH_GAP_TERMS:
        tl = term.lower()
        if _contains_phrase(haystack, term) and tl not in covered_terms and not any(tl in m.lower() for m in matched):
            missing.append(term)
    return matched[:15], missing[:12]


def _pick_best_resume(resumes: list[ResumeVariant], title: str, jd_text: str) -> ResumeVariant | None:
    if not resumes:
        return None
    hay = f"{title} {jd_text}".lower()
    best = None
    best_score = -1
    for rv in resumes:
        score = 1 if rv.is_default else 0
        focus_words = [w for w in re.split(r"[^a-z0-9.+#]+", (rv.role_focus or "").lower()) if len(w) > 2]
        score += sum(2 for w in focus_words if w in hay)
        if score > best_score:
            best_score = score
            best = rv
    return best


def _call_llm_tailor(
    status: dict[str, Any],
    *,
    profile: Profile,
    job: Job,
    bullets: list[str],
    matched: list[str],
    missing: list[str],
) -> dict[str, Any] | None:
    provider = status["provider"]
    api_key = os.getenv("LLM_API_KEY", "").strip() or (os.getenv("GEMINI_API_KEY", "").strip() if provider == "gemini" else "")
    model = os.getenv("LLM_MODEL", "").strip() or (os.getenv("GEMINI_MODEL", "").strip() if provider == "gemini" else "")
    system_prompt = (
        "You are a careful job application assistant. Return ONLY valid JSON with keys: "
        '"tailored_summary" (string, 2-3 sentences), '
        '"cover_letter" (string, concise 120-180 words), '
        '"highlighted_bullets" (array of up to 5 strings copied or lightly tightened from the provided real bullets ONLY). '
        "STRICT RULE: NEVER invent companies, years, tools, degrees, or metrics not in the candidate data."
    )
    user_prompt = json.dumps({
        "candidate": {
            "name": profile.full_name,
            "current_title": profile.current_title,
            "current_company": profile.current_company,
            "years_experience": profile.years_experience,
            "summary": profile.summary,
            "verified_skills": matched,
            "verified_bullets": bullets,
            "notice_period": profile.notice_period,
        },
        "target_job": {
            "company": job.company_name,
            "title": job.title,
            "location": job.location,
            "jd_excerpt": (job.jd_raw or "")[:4000],
            "missing_jd_keywords_do_not_claim": missing,
        },
    })

    if provider == "gemini" and not acquire_gemini_slot():
        return None

    try:
        with httpx.Client(timeout=30.0) as client:
            if provider == "gemini":
                mdl = model or "gemini-2.5-flash"
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{mdl}:generateContent"
                resp = client.post(
                    url,
                    headers={"x-goog-api-key": api_key},
                    json={
                        "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}],
                        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
                    },
                )
                resp.raise_for_status()
                text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            elif provider == "openai":
                base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
                mdl = model or "gpt-4o-mini"
                resp = client.post(
                    f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": mdl,
                        "response_format": {"type": "json_object"},
                        "temperature": 0.2,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                resp.raise_for_status()
                text = resp.json()["choices"][0]["message"]["content"]
            elif provider == "ollama":
                base = status["ollama_base_url"].rstrip("/")
                resp = client.post(
                    f"{base}/api/chat",
                    json={
                        "model": model,
                        "format": "json",
                        "stream": False,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                resp.raise_for_status()
                text = resp.json()["message"]["content"]
            else:
                return None

        parsed = json.loads(text)
        if isinstance(parsed, dict) and parsed.get("tailored_summary") and parsed.get("cover_letter"):
            return parsed
    except Exception:
        return None
    return None


def generate_tailoring_pack(
    job: Job,
    profile: Profile | None,
    resumes: list[ResumeVariant],
) -> dict[str, Any]:
    """Generate a strictly grounded tailoring pack (uses configured LLM or local deterministic engine)."""
    recommended = _pick_best_resume(resumes, job.title, job.jd_raw)
    all_notes = "\n".join(r.notes or "" for r in resumes)
    bullets = _extract_resume_bullets(all_notes)
    ranked_bullets = _rank_bullets_for_jd(bullets, job.jd_raw, job.title)
    matched, missing = _find_jd_keywords(profile, job.jd_raw, job.title)

    warnings: list[str] = []
    if not job.jd_raw or len(job.jd_raw.strip()) < 80:
        warnings.append("JD text is short or missing — paste the full job description for sharper tailoring.")
    if missing:
        warnings.append(
            f"JD mentions {', '.join(missing[:5])} which are not in your Profile skills. Do NOT claim them unless you have real experience."
        )

    llm_status = get_llm_status()
    if llm_status["configured"] and profile:
        llm_out = _call_llm_tailor(
            llm_status,
            profile=profile,
            job=job,
            bullets=bullets[:15],
            matched=matched,
            missing=missing,
        )
        if llm_out:
            return {
                "job_id": job.id,
                "mode": "llm",
                "provider": llm_status["provider"],
                "tailored_summary": str(llm_out["tailored_summary"]).strip(),
                "cover_letter": str(llm_out["cover_letter"]).strip(),
                "highlighted_bullets": [str(b) for b in (llm_out.get("highlighted_bullets") or ranked_bullets)[:5]],
                "matched_keywords": matched,
                "missing_keywords": missing,
                "recommended_resume_id": recommended.id if recommended else None,
                "recommended_resume_name": recommended.name if recommended else "",
                "warnings": warnings,
            }
        warnings.append("Configured LLM call failed; fell back to grounded local tailoring.")

    # Grounded deterministic local engine
    name = (profile.full_name if profile and profile.full_name else "Candidate").strip()
    cur_title = (profile.current_title if profile and profile.current_title else "Software Engineer").strip()
    cur_co = (profile.current_company if profile and profile.current_company else "").strip()
    yrs = f"{profile.years_experience:g}" if profile and profile.years_experience else ""
    notice = (profile.notice_period if profile and profile.notice_period else "").strip()

    profile_skills = _load_list(profile.skills_json) if profile else []
    fallback_skills = ", ".join(profile_skills[:6]) if profile_skills else "backend systems and production reliability"
    focus_skills = ", ".join(matched[:6]) if matched else fallback_skills
    summary_parts = [
        f"{cur_title} with {yrs + ' years ' if yrs else ''}of backend engineering experience"
        + (f" at {cur_co}" if cur_co else "")
        + f", focused on scalable APIs, distributed services, and production reliability using {focus_skills}.",
    ]
    if profile and profile.summary:
        summary_parts.append(profile.summary.strip())
    tailored_summary = " ".join(summary_parts[:2])

    top_bullet_lines = ""
    if ranked_bullets:
        top_bullet_lines = "\n" + "\n".join(f"- {b}" for b in ranked_bullets[:3]) + "\n"

    notice_line = f"\nNotice period: {notice}." if notice else ""
    links = []
    if profile and profile.linkedin_url:
        links.append(profile.linkedin_url)
    if profile and profile.github_url:
        links.append(profile.github_url)
    if profile and profile.portfolio_url:
        links.append(profile.portfolio_url)
    link_line = ("\nLinks: " + " | ".join(links)) if links else ""

    cover_letter = (
        f"Hi {job.company_name} Hiring Team,\n\n"
        f"I'm applying for the {job.title} role. I'm currently a {cur_title}"
        + (f" at {cur_co}" if cur_co else "")
        + (f" with {yrs} years" if yrs else "")
        + f" building high-throughput backend systems and reliable microservices ({focus_skills}).\n"
        f"{top_bullet_lines}\n"
        f"I'd love to bring this focus on performance, reliability, and clean architecture to {job.company_name}."
        f"{notice_line}{link_line}\n\n"
        f"Best regards,\n{name}"
    )

    return {
        "job_id": job.id,
        "mode": "template",
        "provider": "grounded_local",
        "tailored_summary": tailored_summary,
        "cover_letter": cover_letter,
        "highlighted_bullets": ranked_bullets,
        "matched_keywords": matched,
        "missing_keywords": missing,
        "recommended_resume_id": recommended.id if recommended else None,
        "recommended_resume_name": recommended.name if recommended else "",
        "warnings": warnings,
    }


def render_printable_resume_html(job: Job, profile: Profile | None, pack: dict[str, Any]) -> str:
    """Render a clean, single-column ATS-friendly HTML page ready for Print -> Save as PDF."""
    esc = html.escape
    name = esc(profile.full_name if profile and profile.full_name else "Candidate")
    headline = esc(profile.headline if profile and profile.headline else "")
    contact_bits = []
    if profile:
        if profile.email:
            contact_bits.append(esc(profile.email))
        if profile.phone:
            contact_bits.append(esc(profile.phone))
        if profile.location:
            contact_bits.append(esc(profile.location))
        for label, url in (
            ("LinkedIn", profile.linkedin_url),
            ("GitHub", profile.github_url),
            ("Portfolio", profile.portfolio_url),
        ):
            if url:
                from urllib.parse import urlsplit
                if urlsplit(url.strip()).scheme.lower() in {"http", "https"}:
                    safe_url = esc(url.strip(), quote=True)
                    contact_bits.append(f'<a href="{safe_url}">{label}</a>')

    skills = _load_list(profile.skills_json) if profile else []
    matched_set = {m.lower() for m in pack.get("matched_keywords", [])}
    ordered_skills = sorted(skills, key=lambda s: (0 if s.lower() in matched_set else 1))
    bullets_html = "\n".join(f"<li>{esc(b)}</li>" for b in pack.get("highlighted_bullets", []))

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{name} — Tailored for {esc(job.company_name)} {esc(job.title)}</title>
<style>
  body {{ font-family: Arial, Helvetica, sans-serif; color: #111; max-width: 780px; margin: 28px auto; padding: 0 24px; line-height: 1.45; font-size: 13px; }}
  h1 {{ margin: 0; font-size: 24px; letter-spacing: -0.02em; }}
  .sub {{ color: #444; margin: 3px 0 6px; font-size: 13px; }}
  .contact {{ font-size: 12px; color: #333; margin-bottom: 14px; border-bottom: 1.5px solid #222; padding-bottom: 8px; }}
  h2 {{ font-size: 12.5px; text-transform: uppercase; letter-spacing: 0.06em; border-bottom: 1px solid #ccc; padding-bottom: 3px; margin: 16px 0 8px; color: #222; }}
  ul {{ margin: 6px 0; padding-left: 18px; }}
  li {{ margin-bottom: 5px; }}
  .noprint {{ background: #eef2ff; border: 1px solid #c7d2fe; padding: 10px 14px; border-radius: 6px; margin-bottom: 18px; font-size: 12.5px; display: flex; justify-content: space-between; align-items: center; }}
  .noprint button {{ background: #4f46e5; color: #fff; border: none; border-radius: 6px; padding: 6px 12px; cursor: pointer; font-weight: 600; }}
  @media print {{ .noprint {{ display: none; }} body {{ margin: 0; padding: 0; }} }}
</style>
</head>
<body>
  <div class="noprint">
    <span>Tailored preview for <strong>{esc(job.title)}</strong> at <strong>{esc(job.company_name)}</strong> (strictly grounded in your real profile).</span>
    <button onclick="window.print()">Print / Save as PDF</button>
  </div>
  <h1>{name}</h1>
  <div class="sub">{headline}</div>
  <div class="contact">{" &nbsp;|&nbsp; ".join(contact_bits)}</div>

  <h2>Targeted Summary</h2>
  <p>{esc(pack.get("tailored_summary", ""))}</p>

  <h2>Most Relevant Verified Highlights</h2>
  <ul>{bullets_html or "<li>Add bullet notes in your Resume Vault to auto-rank highlights per JD.</li>"}</ul>

  <h2>Skills (JD-matched listed first)</h2>
  <p>{esc(", ".join(ordered_skills))}</p>

  <h2>Cover Letter Draft</h2>
  <p style="white-space: pre-wrap;">{esc(pack.get("cover_letter", ""))}</p>
</body>
</html>"""
