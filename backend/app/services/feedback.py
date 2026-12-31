from collections import Counter
import json
import re
import threading
from typing import TYPE_CHECKING, Any
from sqlalchemy import func
from sqlmodel import Session, select

from ..models import Job, Profile
from .company_intel import canonicalize_company_name

if TYPE_CHECKING:
    from .app_config import PersonalConfig

STRONG_POSITIVE_STATUSES: frozenset[str] = frozenset({"applied", "assessment", "screening", "interview", "offer"})
SOFT_POSITIVE_STATUSES: frozenset[str] = frozenset({"shortlisted", "tailored", "referral_requested"})
POSITIVE_STATUSES: frozenset[str] = STRONG_POSITIVE_STATUSES | SOFT_POSITIVE_STATUSES
REJECTED_STATUSES: frozenset[str] = frozenset({"rejected"})
SKIPPED_STATUSES: frozenset[str] = frozenset({"skipped"})
NEGATIVE_STATUSES: frozenset[str] = REJECTED_STATUSES | SKIPPED_STATUSES
NON_PENALTY_SKIP_REASONS: frozenset[str] = frozenset(
    {"yoe", "comp", "work_mode", "location", "stale", "role", "other"}
)

TITLE_STOP: frozenset[str] = frozenset({
    "the", "and", "for", "with", "senior", "junior", "mid", "associate",
    "engineer", "engineering", "software", "developer", "development",
    "lead", "staff", "principal", "india", "bengaluru", "bangalore", "blr",
    "remote", "hybrid", "onsite", "sde", "sde2", "sde3", "swe",
    "backend", "back", "end", "frontend", "front", "full", "fullstack",
    "stack", "web", "platform", "systems", "distributed", "microservices",
    "api", "core", "data", "model", "specialist", "customer", "tools",
    "dev", "ect", "sr.", "exp", "yrs.", "yrs", "yr", "year", "years", "yoe",
    "plus", "wwe", "mts", "iii",
    "product", "cloud", "services", "solutions", "technology", "tech",
    "team", "global", "group", "corp", "inc",
})

# Competing backend languages must never gain positive keyword boost from engaged dual-stack/legacy titles.
COMPETING_LANG_POSITIVE_DENY: frozenset[str] = frozenset({
    "java", "spring", "springboot", "scala", "kotlin", "rust", "c++", "c#",
    "ruby", "php", ".net", "dotnet", "golang", "go",
})

_FEEDBACK_CACHE_LOCK = threading.Lock()
_FEEDBACK_STATE_CACHE: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}


def invalidate_feedback_cache() -> None:
    """Clear in-memory memoized feedback state."""
    with _FEEDBACK_CACHE_LOCK:
        _FEEDBACK_STATE_CACHE.clear()

_BASE_PROTECTED_TOKENS: frozenset[str] = frozenset({
    "nodejs", "node.js", "node", "typescript", "javascript", "python",
    "fastapi", "fastify", "django", "flask", "express", "express.js", "expressjs",
    "aws", "gcp", "azure", "docker", "kubernetes", "k8s", "redis",
    "mysql", "mongodb", "mongo", "postgresql", "postgres", "dynamodb",
    "kafka", "rabbitmq", "go", "golang", "react", "nextjs", "next.js",
    "vue", "vue.js", "graphql", "grpc", "helm", "argocd",
})

_TITLE_TOKEN_RE = re.compile(r"[a-z0-9+#.]{3,}")


def _extract_skill_variants(skill: str) -> set[str]:
    low = (skill or "").strip().lower()
    if not low:
        return set()
    out: set[str] = {low}
    for tok in _TITLE_TOKEN_RE.findall(low):
        out.add(tok)
        stripped = tok.strip(".")
        if stripped:
            out.add(stripped)
        if "." in stripped:
            out.add(stripped.replace(".", ""))
            if stripped.endswith(".js") and len(stripped) > 3:
                out.add(stripped[:-3])
    return out


def _parse_skills_input(raw: str | list[str] | tuple[str, ...] | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw or "[]")
        except (json.JSONDecodeError, TypeError):
            return []
        return [str(s) for s in parsed] if isinstance(parsed, list) else []
    return [str(s) for s in raw]


def _build_protected_tokens(
    session: Session | None = None,
    cfg: "PersonalConfig | None" = None,
    profile_skills: str | list[str] | tuple[str, ...] | None = None,
) -> set[str]:
    protected: set[str] = set(_BASE_PROTECTED_TOKENS)
    if profile_skills is not None:
        for s in _parse_skills_input(profile_skills):
            protected.update(_extract_skill_variants(s))
    elif session is not None:
        profile = session.get(Profile, 1)
        if profile is not None:
            for s in _parse_skills_input(profile.skills_json):
                protected.update(_extract_skill_variants(s))
    if session is not None and cfg is None:
        from .app_config import get_personal_config

        try:
            cfg = get_personal_config(session)
        except Exception:
            cfg = None
    if cfg is not None:
        for group in (cfg.primary_skills, cfg.allowed_backend_skills, cfg.future_track_skills):
            for s in group or ():
                protected.update(_extract_skill_variants(str(s)))
    return protected


def _cache_key_for_session(session: Session) -> str:
    bind = session.get_bind()
    url_str = str(getattr(bind, "url", ""))
    return f"{id(bind)}:{url_str}"


def _clone_feedback_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "co_weights": Counter(state["co_weights"]),
        "kw_weights": Counter(state["kw_weights"]),
        "skip_reasons": Counter(state["skip_reasons"]),
        "protected_tokens": set(state["protected_tokens"]),
        "total_positive_jobs": state["total_positive_jobs"],
        "total_skipped_jobs": state["total_skipped_jobs"],
        "total_rejected_jobs": state["total_rejected_jobs"],
    }


def _collect_feedback_state(session: Session) -> dict[str, Any]:
    status_list = list(POSITIVE_STATUSES | NEGATIVE_STATUSES)
    stats_rows = session.exec(
        select(Job.status, Job.skip_reason, func.count(Job.id), func.max(Job.updated_at))
        .where(Job.status.in_(status_list))  # type: ignore[attr-defined]
        .group_by(Job.status, Job.skip_reason)
    ).all()
    profile = session.get(Profile, 1)
    skills_sig = str(profile.skills_json if profile is not None else "")
    cache_id = _cache_key_for_session(session)
    fingerprint = (
        tuple(sorted((str(r[0] or ""), str(r[1] or ""), int(r[2] or 0), str(r[3] or "")) for r in stats_rows)),
        hash(skills_sig),
    )
    with _FEEDBACK_CACHE_LOCK:
        hit = _FEEDBACK_STATE_CACHE.get(cache_id)
        if hit is not None and hit[0] == fingerprint:
            return _clone_feedback_state(hit[1])

    co_weights: Counter[str] = Counter()
    kw_weights: Counter[str] = Counter()
    skip_reasons: Counter[str] = Counter()
    protected_tokens = _build_protected_tokens(
        session,
        profile_skills=profile.skills_json if profile is not None else None,
    )
    total_positive_jobs = 0
    total_skipped_jobs = 0
    total_rejected_jobs = 0
    company_name_tokens: set[str] = set()

    rows = session.exec(
        select(Job).where(Job.status.in_(status_list))  # type: ignore[attr-defined]
    ).all()
    for j in rows:
        co = canonicalize_company_name(j.company_name or "")
        for src_name in (j.company_name or "", co):
            for ctok in _TITLE_TOKEN_RE.findall(src_name.lower()):
                if len(ctok) >= 3:
                    company_name_tokens.add(ctok)
        title_tokens = {
            tok for tok in _TITLE_TOKEN_RE.findall((j.title or "").lower()) if tok not in TITLE_STOP
        }
        if j.status in STRONG_POSITIVE_STATUSES:
            total_positive_jobs += 1
            if co:
                co_weights[co] += 2.0
            for tok in title_tokens:
                if tok in COMPETING_LANG_POSITIVE_DENY:
                    continue
                kw_weights[tok] += 2.0
        elif j.status in SOFT_POSITIVE_STATUSES:
            total_positive_jobs += 1
            if co:
                co_weights[co] += 1.0
            for tok in title_tokens:
                if tok in COMPETING_LANG_POSITIVE_DENY:
                    continue
                kw_weights[tok] += 1.0
        elif j.status in REJECTED_STATUSES:
            total_rejected_jobs += 1
            # Rejected applications apply a company-level cooldown ONLY — never keyword penalties.
            if co:
                co_weights[co] -= 1.0
        elif j.status in SKIPPED_STATUSES:
            total_skipped_jobs += 1
            skip_reason = (getattr(j, "skip_reason", "") or "").strip().lower()
            skip_reasons[skip_reason or "legacy_unannotated"] += 1
            if skip_reason == "company":
                if co:
                    co_weights[co] -= 1.0
            elif skip_reason == "stack":
                # Stack skips penalize only non-protected, non-stopword tokens (no company penalty).
                for tok in title_tokens:
                    if tok not in protected_tokens:
                        kw_weights[tok] -= 1.0
            elif skip_reason in NON_PENALTY_SKIP_REASONS:
                # Non-stack/non-company skip dimensions are tracked diagnostically only.
                continue
            elif skip_reason == "":
                # Legacy unannotated skips give a gentle company signal only — NEVER keyword penalties.
                if co:
                    co_weights[co] -= 0.5

    # Guarantee kw_weights stays free of TITLE_STOP, positive competing langs / company tokens,
    # and negative entries for protected tokens.
    for tok in list(kw_weights.keys()):
        if (
            tok in TITLE_STOP
            or kw_weights[tok] == 0
            or (kw_weights[tok] > 0 and (tok in COMPETING_LANG_POSITIVE_DENY or tok in company_name_tokens))
            or (kw_weights[tok] < 0 and tok in protected_tokens)
        ):
            del kw_weights[tok]
    for co in list(co_weights.keys()):
        if co_weights[co] == 0:
            del co_weights[co]

    state = {
        "co_weights": co_weights,
        "kw_weights": kw_weights,
        "skip_reasons": skip_reasons,
        "protected_tokens": protected_tokens,
        "total_positive_jobs": total_positive_jobs,
        "total_skipped_jobs": total_skipped_jobs,
        "total_rejected_jobs": total_rejected_jobs,
    }
    with _FEEDBACK_CACHE_LOCK:
        if len(_FEEDBACK_STATE_CACHE) >= 32:
            _FEEDBACK_STATE_CACHE.clear()
        _FEEDBACK_STATE_CACHE[cache_id] = (fingerprint, _clone_feedback_state(state))
    return state


def compute_feedback_profile(session: Session) -> tuple[Counter[str], Counter[str]]:
    """Build Bayesian-friendly preference weights from engaged vs skipped/rejected jobs."""
    state = _collect_feedback_state(session)
    return state["co_weights"], state["kw_weights"]


def compute_feedback_diagnostics(session: Session) -> dict[str, Any]:
    """Return structured feedback loop diagnostics for analytics and inspection."""
    state = _collect_feedback_state(session)
    co_weights: Counter[str] = state["co_weights"]
    kw_weights: Counter[str] = state["kw_weights"]
    skip_reasons: Counter[str] = state["skip_reasons"]

    pos_cos = sorted(
        ((k, v) for k, v in co_weights.items() if v > 0),
        key=lambda kv: (-kv[1], kv[0]),
    )
    neg_cos = sorted(
        ((k, v) for k, v in co_weights.items() if v < 0),
        key=lambda kv: (kv[1], kv[0]),
    )
    pos_kws = sorted(
        ((k, v) for k, v in kw_weights.items() if v > 0),
        key=lambda kv: (-kv[1], kv[0]),
    )
    neg_kws = sorted(
        ((k, v) for k, v in kw_weights.items() if v < 0),
        key=lambda kv: (kv[1], kv[0]),
    )
    return {
        "positive_companies": [{"name": k, "weight": round(float(v), 2)} for k, v in pos_cos],
        "negative_companies": [{"name": k, "weight": round(float(v), 2)} for k, v in neg_cos],
        "positive_keywords": [{"name": k, "weight": round(float(v), 2)} for k, v in pos_kws],
        "negative_keywords": [{"name": k, "weight": round(float(v), 2)} for k, v in neg_kws],
        "skip_reasons": dict(sorted(skip_reasons.items(), key=lambda kv: (-kv[1], kv[0]))),
        "protected_tokens_count": len(state["protected_tokens"]),
        "total_positive_jobs": state["total_positive_jobs"],
        "total_skipped_jobs": state["total_skipped_jobs"],
        "total_rejected_jobs": state["total_rejected_jobs"],
    }


def feedback_adjustment(
    company_name: str,
    title: str,
    co_weights: Counter[str],
    kw_weights: Counter[str],
    *,
    bound: int | None = None,
    cfg: "PersonalConfig | None" = None,
    session: Session | None = None,
    profile_skills: str | list[str] | tuple[str, ...] | None = None,
) -> tuple[int, str]:
    """Return bounded [-bound, +bound] acceptance_score adjustment + human-readable reason."""
    eff_bound = int(bound if bound is not None else (cfg.feedback_bound if cfg is not None else 12))
    eff_bound = max(0, min(30, eff_bound))
    if eff_bound == 0 or (not co_weights and not kw_weights):
        return 0, ""
    adj = 0
    reasons: list[str] = []
    co = canonicalize_company_name(company_name or "")
    if co and co in co_weights:
        cw = float(co_weights[co])
        if cw > 0:
            boost = min(8, round(8 * (cw / (cw + 2.0))))
            if boost > 0:
                adj += boost
                reasons.append(f"Boosted: you engaged with {company_name}.")
        elif cw < 0 and abs(cw) >= 1.0:
            # Bayesian shrinkage: single legacy skip (-0.5) => 0; single rejected (-1.0) => -2; repeated => -4..-8.
            penalty = min(8, round(8 * (abs(cw) / (abs(cw) + 2.5))))
            if penalty > 0:
                adj -= penalty
                reasons.append(f"Lowered: cooldown after prior skip/rejection at {company_name}.")
    eff_skills = profile_skills
    if eff_skills is None and session is not None:
        prof = session.get(Profile, 1)
        if prof is not None:
            eff_skills = prof.skills_json
    protected_tokens = _build_protected_tokens(session, cfg=cfg, profile_skills=eff_skills)
    kw_score = 0
    for tok in set(_TITLE_TOKEN_RE.findall((title or "").lower())):
        if tok in TITLE_STOP or tok not in kw_weights:
            continue
        kw = float(kw_weights[tok])
        if kw > 0:
            kw_score += 1 if kw < 3.0 else 2
        elif kw < 0 and tok not in protected_tokens and abs(kw) >= 1.5:
            kw_score -= 1 if abs(kw) < 3.0 else 2
    kw_score = max(-3, min(3, kw_score))
    adj += kw_score
    adj = max(-eff_bound, min(eff_bound, adj))
    if adj == 0:
        return 0, ""
    if kw_score > 0 and not reasons:
        reasons.append("Boosted: similar title keywords to roles you engaged with.")
    elif kw_score < 0 and not reasons:
        reasons.append("Lowered: similar title keywords to stacks you skipped.")
    return adj, " ".join(reasons)
