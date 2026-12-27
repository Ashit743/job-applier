from array import array
import hashlib
import json
import math
import os
import struct
import sys
from typing import Any

import httpx
from sqlmodel import Session, select

from ..models import EmbeddingCache, Job, Profile, ResumeVariant, utcnow
from .app_config import get_personal_config
from .gemini_sourcing import acquire_gemini_slot, get_gemini_api_key
from .scoring import extract_requirements_section

_FALLBACK_EMBEDDING_MODEL = "text-embedding-004"
_EMBED_ENDPOINT_TMPL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent"


def normalize_vector(vec: list[float]) -> list[float]:
    """Return L2-normalized float list (zero vector preserved if norm is degenerate)."""
    if not vec:
        return []
    vals: list[float] = []
    for x in vec:
        fx = float(x)
        vals.append(fx if math.isfinite(fx) else 0.0)
    norm = math.sqrt(sum(v * v for v in vals))
    if norm <= 1e-12 or not math.isfinite(norm):
        return [0.0] * len(vals)
    return [v / norm for v in vals]


def pack_vector(vec: list[float]) -> bytes:
    """L2-normalize and pack as little-endian float32 bytes."""
    normed = normalize_vector(vec)
    if not normed:
        return b""
    if sys.byteorder == "little":
        return array("f", normed).tobytes()
    return struct.pack(f"<{len(normed)}f", *normed)


def unpack_vector(blob: bytes) -> list[float]:
    """Unpack little-endian float32 bytes into a Python float list."""
    if not blob or len(blob) % 4 != 0:
        return []
    count = len(blob) // 4
    return list(struct.unpack(f"<{count}f", blob))


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute clamped cosine similarity in [-1.0, 1.0]; returns 0.0 if empty or mismatched."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na_sq = 0.0
    nb_sq = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na_sq += x * x
        nb_sq += y * y
    if na_sq <= 1e-24 or nb_sq <= 1e-24:
        return 0.0
    sim = dot / (math.sqrt(na_sq) * math.sqrt(nb_sq))
    if not math.isfinite(sim):
        return 0.0
    return max(-1.0, min(1.0, sim))


def embedding_bonus_from_cosine(sim: float, *, max_bonus: float = 8.0) -> float:
    """Map cosine similarity linearly from [0.35, 0.85] to [0.0, max_bonus], clamped."""
    if max_bonus <= 0.0 or not math.isfinite(sim):
        return 0.0
    ratio = (float(sim) - 0.35) / (0.85 - 0.35)
    clamped = max(0.0, min(1.0, ratio))
    return round(clamped * float(max_bonus), 4)


def get_embedding_model() -> str:
    return os.getenv("GEMINI_EMBEDDING_MODEL", "").strip() or "gemini-embedding-001"


def embed_text_gemini(text: str, *, should_cancel=None) -> tuple[list[float], str]:
    """Call Gemini embedContent API with RPM slot guard and 404 fallback. Never called implicitly."""
    api_key = get_gemini_api_key()
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not configured in backend/.env.")

    clean_text = (text or "").strip()[:6000]
    if not clean_text:
        raise ValueError("Cannot embed empty text.")

    primary = get_embedding_model()
    models = [primary]
    if primary != _FALLBACK_EMBEDDING_MODEL:
        models.append(_FALLBACK_EMBEDDING_MODEL)

    last_exc: Exception | None = None
    with httpx.Client(timeout=30.0) as client:
        for idx, mdl in enumerate(models):
            if not acquire_gemini_slot(should_cancel=should_cancel):
                raise RuntimeError("Cancelled while waiting for Gemini quota slot.")
            try:
                resp = client.post(
                    _EMBED_ENDPOINT_TMPL.format(model=mdl),
                    headers={"x-goog-api-key": api_key},
                    json={
                        "model": f"models/{mdl}",
                        "content": {"parts": [{"text": clean_text}]},
                    },
                )
                if resp.status_code == 404 and idx + 1 < len(models):
                    last_exc = httpx.HTTPStatusError(
                        f"404 Model Not Found ({mdl})",
                        request=resp.request,
                        response=resp,
                    )
                    continue
                resp.raise_for_status()
                payload = resp.json()
                values = (payload.get("embedding") or {}).get("values") if isinstance(payload, dict) else None
                if not isinstance(values, list) or not values:
                    raise ValueError(f"Empty embedding vector returned by {mdl}.")
                vec = normalize_vector([float(v) for v in values])
                return vec, mdl
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                if exc.response.status_code == 404 and idx + 1 < len(models):
                    continue
                raise

    if last_exc is not None:
        raise last_exc
    raise ValueError("Empty embedding response from Gemini API.")


def build_job_embedding_text(job: Job) -> str:
    """Build concise requirements-focused text for job embedding."""
    req = extract_requirements_section(job.jd_raw or "")
    return f"{job.title}\n{job.company_name}\n{req}".strip()[:4000]


def build_resume_embedding_text(rv: ResumeVariant, profile: Profile | None) -> str:
    """Build text representation of a resume variant enriched with profile headline, summary, and skills."""
    parts = [rv.name or "", rv.role_focus or "", rv.notes or ""]
    if profile is not None:
        parts.extend([profile.headline or "", profile.summary or ""])
        try:
            skills = json.loads(profile.skills_json or "[]")
            if isinstance(skills, list) and skills:
                cleaned = [str(s).strip() for s in skills if str(s).strip()]
                if cleaned:
                    parts.append("Skills: " + ", ".join(cleaned))
        except (json.JSONDecodeError, TypeError):
            pass
    return "\n".join(p.strip() for p in parts if p and p.strip())[:4000]


def _sha1_text(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:24]


def _min_jd_chars(session: Session) -> int:
    try:
        return int(get_personal_config(session).min_jd_chars_for_ai)
    except Exception:
        return 300


def get_cached_vector(session: Session, cache_key: str) -> tuple[list[float], str] | None:
    """Load and unpack a cached embedding vector from SQLite; returns None if missing/empty."""
    row = session.get(EmbeddingCache, cache_key)
    if row is None or not row.vector_blob:
        return None
    vec = unpack_vector(row.vector_blob)
    if not vec:
        return None
    return vec, (row.model or "")


def upsert_cached_vector(
    session: Session,
    *,
    cache_key: str,
    entity_type: str,
    entity_id: int,
    content_hash: str,
    model: str,
    vec: list[float],
) -> EmbeddingCache:
    """Normalize, pack, upsert, and commit a vector into EmbeddingCache."""
    normed = normalize_vector(vec)
    blob = pack_vector(normed)
    row = session.get(EmbeddingCache, cache_key)
    now = utcnow()
    if row is not None:
        row.entity_type = entity_type
        row.entity_id = entity_id
        row.content_hash = content_hash
        row.model = model
        row.dims = len(normed)
        row.vector_blob = blob
        row.updated_at = now
    else:
        row = EmbeddingCache(
            cache_key=cache_key,
            entity_type=entity_type,
            entity_id=entity_id,
            content_hash=content_hash,
            model=model,
            dims=len(normed),
            vector_blob=blob,
            updated_at=now,
        )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def get_embeddings_status(session: Session) -> dict[str, Any]:
    """Report embedding configuration and cache coverage without making any API calls."""
    configured = bool(get_gemini_api_key())
    model = get_embedding_model()
    min_chars = _min_jd_chars(session)

    cache_rows = session.exec(select(EmbeddingCache)).all()
    cached_jobs = 0
    cached_resumes = 0
    cached_hashes: dict[str, str] = {}
    for row in cache_rows:
        if not row.vector_blob or row.dims <= 0:
            continue
        cached_hashes[row.cache_key] = row.content_hash
        if row.entity_type == "job_req":
            cached_jobs += 1
        elif row.entity_type == "resume_variant":
            cached_resumes += 1

    active_non_service = session.exec(
        select(Job).where(Job.is_active == True, Job.company_type != "service")  # noqa: E712
    ).all()
    eligible_jobs = [j for j in active_non_service if j.id is not None and len((j.jd_raw or "").strip()) >= min_chars]
    missing_jobs = 0
    for job in eligible_jobs:
        ckey = f"job_req:{job.id}"
        if cached_hashes.get(ckey) != _sha1_text(build_job_embedding_text(job)):
            missing_jobs += 1

    total_resumes = len(session.exec(select(ResumeVariant)).all())
    note = (
        "On-demand Gemini embeddings only (never called on list, import, or scoring). "
        f"Eligible jobs require active non-service listings with >= {min_chars} JD chars."
    )
    if not configured:
        note = "GEMINI_API_KEY is not configured in backend/.env. " + note

    return {
        "configured": configured,
        "model": model,
        "cached_jobs": cached_jobs,
        "cached_resumes": cached_resumes,
        "eligible_jobs": len(eligible_jobs),
        "missing_jobs": missing_jobs,
        "total_resumes": total_resumes,
        "note": note,
    }


def compute_missing_embeddings(
    session: Session,
    *,
    limit: int = 50,
    should_cancel=None,
) -> dict[str, Any]:
    """Compute missing or stale resume_variant embeddings first, then up to limit eligible job_req embeddings."""
    min_chars = _min_jd_chars(session)
    profile = session.get(Profile, 1)
    max_jobs = max(0, int(limit))

    existing_hashes = {
        row.cache_key: row.content_hash
        for row in session.exec(select(EmbeddingCache)).all()
        if row.vector_blob and row.dims > 0
    }

    computed_resumes = 0
    computed_jobs = 0
    skipped_cached = 0
    errors: list[str] = []
    aborted = False

    resumes = session.exec(select(ResumeVariant).order_by(ResumeVariant.id)).all()
    for rv in resumes:
        if rv.id is None:
            continue
        if should_cancel and should_cancel():
            aborted = True
            break
        text = build_resume_embedding_text(rv, profile)
        if not text:
            continue
        ckey = f"resume_variant:{rv.id}"
        chash = _sha1_text(text)
        if existing_hashes.get(ckey) == chash:
            skipped_cached += 1
            continue
        try:
            vec, used_model = embed_text_gemini(text, should_cancel=should_cancel)
            upsert_cached_vector(
                session,
                cache_key=ckey,
                entity_type="resume_variant",
                entity_id=rv.id,
                content_hash=chash,
                model=used_model,
                vec=vec,
            )
            existing_hashes[ckey] = chash
            computed_resumes += 1
        except RuntimeError as exc:
            if (should_cancel and should_cancel()) or "cancelled" in str(exc).lower():
                aborted = True
                break
            errors.append(f"resume:{rv.id}: RuntimeError: {str(exc)[:140]}")
        except ValueError as exc:
            errors.append(f"resume:{rv.id}: ValueError: {str(exc)[:140]}")
            if "GEMINI_API_KEY" in str(exc):
                aborted = True
                break
        except Exception as exc:
            errors.append(f"resume:{rv.id}: {exc.__class__.__name__}: {str(exc)[:140]}")

    if not aborted and max_jobs > 0:
        jobs = session.exec(
            select(Job)
            .where(Job.is_active == True, Job.company_type != "service")  # noqa: E712
            .order_by(Job.match_score.desc(), Job.id.desc())
        ).all()
        for job in jobs:
            if computed_jobs >= max_jobs:
                break
            if job.id is None or len((job.jd_raw or "").strip()) < min_chars:
                continue
            if should_cancel and should_cancel():
                break
            text = build_job_embedding_text(job)
            if not text:
                continue
            ckey = f"job_req:{job.id}"
            chash = _sha1_text(text)
            if existing_hashes.get(ckey) == chash:
                skipped_cached += 1
                continue
            try:
                vec, used_model = embed_text_gemini(text, should_cancel=should_cancel)
                upsert_cached_vector(
                    session,
                    cache_key=ckey,
                    entity_type="job_req",
                    entity_id=job.id,
                    content_hash=chash,
                    model=used_model,
                    vec=vec,
                )
                existing_hashes[ckey] = chash
                computed_jobs += 1
            except RuntimeError as exc:
                if (should_cancel and should_cancel()) or "cancelled" in str(exc).lower():
                    break
                errors.append(f"job:{job.id}: RuntimeError: {str(exc)[:140]}")
            except ValueError as exc:
                errors.append(f"job:{job.id}: ValueError: {str(exc)[:140]}")
                if "GEMINI_API_KEY" in str(exc):
                    break
            except Exception as exc:
                errors.append(f"job:{job.id}: {exc.__class__.__name__}: {str(exc)[:140]}")

    return {
        "computed_resumes": computed_resumes,
        "computed_jobs": computed_jobs,
        "skipped_cached": skipped_cached,
        "errors": errors,
    }


def score_job_resume_similarity(session: Session, job_id: int) -> dict[str, Any]:
    """Pure DB read scoring a job against all cached resume variants (never calls Gemini)."""
    job_cached = get_cached_vector(session, f"job_req:{job_id}")
    if job_cached is None:
        return {
            "job_id": job_id,
            "cached": False,
            "best_resume_id": None,
            "best_resume_name": "",
            "similarity": None,
            "embedding_bonus": 0.0,
            "all_resumes": [],
        }

    job_vec, job_model = job_cached
    resumes = session.exec(
        select(ResumeVariant).order_by(ResumeVariant.is_default.desc(), ResumeVariant.id.asc())
    ).all()
    rv_rows = session.exec(
        select(EmbeddingCache).where(EmbeddingCache.entity_type == "resume_variant")
    ).all()
    rv_cache: dict[int, tuple[list[float], str]] = {}
    for row in rv_rows:
        if row.vector_blob:
            vec = unpack_vector(row.vector_blob)
            if vec:
                rv_cache[row.entity_id] = (vec, row.model or "")

    scored: list[dict[str, Any]] = []
    for rv in resumes:
        if rv.id is None or rv.id not in rv_cache:
            continue
        rv_vec, rv_model = rv_cache[rv.id]
        if len(rv_vec) != len(job_vec):
            continue
        if job_model and rv_model and job_model != rv_model:
            continue
        sim = round(cosine_similarity(job_vec, rv_vec), 4)
        bonus = embedding_bonus_from_cosine(sim)
        scored.append(
            {
                "resume_id": rv.id,
                "resume_name": rv.name,
                "role_focus": rv.role_focus,
                "similarity": sim,
                "embedding_bonus": bonus,
                "model": rv_model,
            }
        )

    scored.sort(key=lambda item: item["similarity"], reverse=True)
    best = scored[0] if scored else None
    return {
        "job_id": job_id,
        "cached": True,
        "best_resume_id": best["resume_id"] if best else None,
        "best_resume_name": best["resume_name"] if best else "",
        "similarity": best["similarity"] if best else None,
        "embedding_bonus": best["embedding_bonus"] if best else 0.0,
        "all_resumes": scored,
    }


def _fallback_cluster_near_duplicates(
    items: list[dict[str, Any]],
    *,
    vectors: dict[int, list[float]],
    jaccard_threshold: float,
    cosine_threshold: float,
) -> list[dict[str, Any]]:
    from .company_intel import canonicalize_company_name, compute_jd_shingles

    by_company: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        co_key = canonicalize_company_name(str(item.get("company_name") or ""))
        if not co_key:
            continue
        by_company.setdefault(co_key, []).append(item)

    clusters: list[dict[str, Any]] = []
    for co_key, group in by_company.items():
        if len(group) < 2:
            continue
        shingles = {it["id"]: compute_jd_shingles(str(it.get("jd_raw") or "")) for it in group}
        parent = {it["id"]: it["id"] for it in group}

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def _union(a: int, b: int) -> None:
            ra, rb = _find(a), _find(b)
            if ra != rb:
                parent[rb] = ra

        for i in range(len(group)):
            id_a = group[i]["id"]
            sa = shingles[id_a]
            va = vectors.get(id_a)
            for j in range(i + 1, len(group)):
                id_b = group[j]["id"]
                matched = False
                sb = shingles[id_b]
                if sa and sb:
                    union_sz = len(sa | sb)
                    if union_sz and (len(sa & sb) / union_sz) >= jaccard_threshold:
                        matched = True
                if not matched and va is not None:
                    vb = vectors.get(id_b)
                    if vb is not None and len(va) == len(vb) and cosine_similarity(va, vb) >= cosine_threshold:
                        matched = True
                if matched:
                    _union(id_a, id_b)

        buckets: dict[int, list[dict[str, Any]]] = {}
        for it in group:
            buckets.setdefault(_find(it["id"]), []).append(it)

        for members in buckets.values():
            if len(members) < 2:
                continue
            members.sort(
                key=lambda m: (
                    int(m.get("match_score") or 0),
                    (
                        m["date_posted"].isoformat()
                        if m.get("date_posted") is not None
                        else ""
                    ),
                    -int(m["id"]),
                ),
                reverse=True,
            )
            rep = members[0]
            clusters.append(
                {
                    "representative_id": rep["id"],
                    "company": str(rep.get("company_name") or co_key),
                    "duplicate_ids": [m["id"] for m in members[1:]],
                    "titles": [str(m.get("title") or "") for m in members],
                }
            )
    return clusters


def find_near_duplicate_clusters(
    session: Session,
    *,
    jaccard_threshold: float = 0.75,
    cosine_threshold: float = 0.92,
) -> dict[str, Any]:
    """Cluster near-duplicate active jobs using shingle Jaccard and cached job_req embeddings."""
    jobs = session.exec(select(Job).where(Job.is_active == True)).all()  # noqa: E712
    cached_rows = session.exec(
        select(EmbeddingCache).where(EmbeddingCache.entity_type == "job_req")
    ).all()
    emb_by_job_id: dict[int, list[float]] = {}
    for row in cached_rows:
        if row.vector_blob:
            vec = unpack_vector(row.vector_blob)
            if vec:
                emb_by_job_id[row.entity_id] = vec

    items: list[dict[str, Any]] = [
        {
            "id": j.id,
            "company_name": j.company_name,
            "title": j.title,
            "jd_raw": j.jd_raw or "",
            "date_posted": j.date_posted,
            "match_score": j.match_score,
            "status": j.status,
        }
        for j in jobs
        if j.id is not None
    ]

    from .company_intel import cluster_near_duplicates

    dup_to_rep = cluster_near_duplicates(
        items,
        jaccard_threshold=jaccard_threshold,
        embedding_map=emb_by_job_id,
        cosine_threshold=cosine_threshold,
    )
    by_id = {int(it["id"]): it for it in items}
    grouped: dict[int, list[int]] = {}
    for dup_id, rep_id in dup_to_rep.items():
        grouped.setdefault(int(rep_id), []).append(int(dup_id))

    clusters: list[dict[str, Any]] = []
    duplicate_count = 0
    for rep_id, dup_ids in grouped.items():
        dup_ids_sorted = sorted(dup_ids)
        duplicate_count += len(dup_ids_sorted)
        rep = by_id.get(rep_id, {})
        titles = [str(rep.get("title") or "")] + [str(by_id.get(did, {}).get("title") or "") for did in dup_ids_sorted]
        clusters.append(
            {
                "representative_id": rep_id,
                "company": str(rep.get("company_name") or ""),
                "duplicate_ids": dup_ids_sorted,
                "titles": titles,
            }
        )

    return {
        "cluster_count": len(clusters),
        "duplicate_count": duplicate_count,
        "clusters": clusters,
    }
