from datetime import datetime, timezone
import json
import math
from typing import Any

from sqlmodel import Session, select

from ..models import Application, AppSetting, EmbeddingCache, Job, Profile, utcnow
from .embeddings import cosine_similarity, unpack_vector

RERANKER_MODEL_KEY = "reranker_model_v1"
MIN_DECISIONS_FOR_TRAINING = 150
MIN_OUTCOMES_FOR_CALLBACK = 25

FEATURE_NAMES: list[str] = [
    "rule_score_norm",
    "yoe_gap_clamped",
    "yoe_known",
    "freshness_log_days",
    "is_undated",
    "is_direct_ats",
    "comp_tier_ord",
    "stack_match_ratio",
    "req_embedding_sim",
    "llm_stack_fit_norm",
    "llm_seniority_fit_norm",
    "work_mode_known",
]

_ALWAYS_POST_APPLY_STATUSES = {"applied", "assessment", "screening", "interview", "offer"}
_CONDITIONAL_POST_APPLY_STATUSES = {"rejected", "ghosted", "withdrawn"}
_CALLBACK_OUTCOME_STATUSES = {"screening", "assessment", "interview", "offer"}
_NEGATIVE_DECISION_STATUSES = {"skipped"}


def _safe_json_dict(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def _to_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return utcnow()
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _clamp01(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return max(0.0, min(1.0, value))


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def extract_features(
    job: Job,
    *,
    rule_score: float | None = None,
    embedding_sim: float | None = None,
    cand_yoe: float = 4.5,
    reference_time: datetime | None = None,
) -> list[float]:
    """Build the 12-float reranker feature vector in exact FEATURE_NAMES order using frozen decision-time timestamps."""
    match_details = _safe_json_dict(job.match_details_json)
    enrichment = _safe_json_dict(job.enrichment_json)
    parsed_req = enrichment.get("parsed_requirements") if isinstance(enrichment.get("parsed_requirements"), dict) else {}
    av = match_details.get("ai_verdict") if isinstance(match_details.get("ai_verdict"), dict) else None

    raw_score = rule_score if rule_score is not None else (job.match_score or 0)
    rule_score_norm = _clamp01(float(raw_score) / 100.0)

    min_yoe = _safe_float(match_details.get("min_yoe"))
    if min_yoe is None:
        min_yoe = _safe_float(parsed_req.get("yoe_min"))
    if min_yoe is not None:
        yoe_gap_clamped = max(-4.0, min(4.0, min_yoe - float(cand_yoe))) / 4.0
        yoe_known = 1.0
    else:
        yoe_gap_clamped = 0.0
        yoe_known = 0.0

    # Anchor freshness at frozen decision time (never live utcnow() leakage during training/eval).
    ref_dt = _to_utc(reference_time or job.applied_at or job.updated_at or job.discovered_at)
    if job.date_posted is not None:
        age_days = max(0.0, (ref_dt - _to_utc(job.date_posted)).total_seconds() / 86400.0)
        freshness_log_days = min(1.0, math.log1p(age_days) / math.log1p(90.0))
        is_undated = 0.0
    else:
        freshness_log_days = 0.5
        is_undated = 1.0

    is_direct_ats = 1.0 if (job.primary_apply_kind or "").strip().lower() == "direct_ats" else 0.0

    comp_tier = str(enrichment.get("comp_tier") or "").strip().lower()
    if comp_tier == "tier1_35_plus":
        comp_tier_ord = 1.0
    elif comp_tier in {"strong_tier2_25_42", "tier2_25_45"}:
        comp_tier_ord = 0.7
    elif comp_tier == "mid_18_30":
        comp_tier_ord = 0.35
    else:
        comp_tier_ord = 0.0

    matched_skills = match_details.get("matched_skills")
    matched_count = len(matched_skills) if isinstance(matched_skills, list) else 0
    stack_match_ratio = min(1.0, matched_count / 6.0)

    req_embedding_sim = _clamp01(float(embedding_sim)) if embedding_sim is not None else 0.0

    if av is not None:
        raw_fit = _safe_float(av.get("fit_score"))
        raw_stack = _safe_float(av.get("stack_fit"))
        if raw_stack is None:
            raw_stack = raw_fit
        raw_sen = _safe_float(av.get("seniority_fit"))
        if raw_sen is None:
            raw_sen = raw_fit
        llm_stack_fit_norm = _clamp01(raw_stack / 100.0) if raw_stack is not None else 0.5
        llm_seniority_fit_norm = _clamp01(raw_sen / 100.0) if raw_sen is not None else 0.5
    else:
        llm_stack_fit_norm = 0.5
        llm_seniority_fit_norm = 0.5

    work_mode = (job.work_mode or "unknown").strip().lower()
    work_mode_known = 1.0 if work_mode and work_mode != "unknown" else 0.0

    return [
        rule_score_norm,
        yoe_gap_clamped,
        yoe_known,
        freshness_log_days,
        is_undated,
        is_direct_ats,
        comp_tier_ord,
        stack_match_ratio,
        req_embedding_sim,
        llm_stack_fit_norm,
        llm_seniority_fit_norm,
        work_mode_known,
    ]


def _sigmoid(z: float) -> float:
    zc = max(-30.0, min(30.0, float(z)))
    return 1.0 / (1.0 + math.exp(-zc))


def fit_l2_logistic(
    X: list[list[float]],
    y: list[int],
    *,
    l2: float = 2.0,
    lr: float = 0.2,
    steps: int = 300,
) -> dict[str, Any]:
    """Fit standardized L2-regularized logistic regression via pure-Python batch gradient descent."""
    n = len(X)
    if n == 0 or n != len(y) or not X[0]:
        d = len(FEATURE_NAMES)
        return {
            "means": [0.0] * d,
            "stds": [1.0] * d,
            "weights": [0.0] * d,
            "bias": 0.0,
            "feature_names": list(FEATURE_NAMES),
            "l2": float(l2),
            "n_samples": 0,
        }

    d = len(X[0])
    fnames = list(FEATURE_NAMES) if d == len(FEATURE_NAMES) else [f"f{i}" for i in range(d)]
    y_bin = [1 if int(lbl) > 0 else 0 for lbl in y]
    n_pos = sum(y_bin)

    means = [sum(float(row[j]) for row in X) / n for j in range(d)]
    stds = []
    for j in range(d):
        var = sum((float(row[j]) - means[j]) ** 2 for row in X) / n
        stds.append(max(math.sqrt(var), 1e-6))

    if n_pos == 0 or n_pos == n:
        return {
            "means": means,
            "stds": stds,
            "weights": [0.0] * d,
            "bias": -3.0 if n_pos == 0 else 3.0,
            "feature_names": fnames,
            "l2": float(l2),
            "n_samples": n,
        }

    xs = [[(float(row[j]) - means[j]) / stds[j] for j in range(d)] for row in X]
    weights = [0.0] * d
    bias = 0.0
    inv_n = 1.0 / n
    reg = float(l2)

    for _ in range(max(1, int(steps))):
        grad_w = [0.0] * d
        grad_b = 0.0
        for row, yi in zip(xs, y_bin):
            z = bias + sum(wj * xij for wj, xij in zip(weights, row))
            err = _sigmoid(z) - yi
            grad_b += err
            for j in range(d):
                grad_w[j] += err * row[j]
        bias -= lr * (grad_b * inv_n)
        for j in range(d):
            g = (grad_w[j] + reg * weights[j]) * inv_n
            weights[j] -= lr * g

    return {
        "means": means,
        "stds": stds,
        "weights": weights,
        "bias": bias,
        "feature_names": fnames,
        "l2": reg,
        "n_samples": n,
    }


def predict_proba(model: dict[str, Any], x: list[float]) -> float:
    """Predict positive-class probability with overflow-guarded sigmoid."""
    weights = model.get("weights") or []
    means = model.get("means") or []
    stds = model.get("stds") or []
    bias = float(model.get("bias") or 0.0)
    if not weights or len(x) != len(weights) or len(means) != len(weights) or len(stds) != len(weights):
        return _sigmoid(bias)
    z = bias
    for w, xi, mu, sd in zip(weights, x, means, stds):
        z += float(w) * ((float(xi) - float(mu)) / max(float(sd), 1e-6))
    return _sigmoid(z)


def compute_roc_auc(y_true: list[int], y_score: list[float]) -> float | None:
    """Compute rank-based Mann-Whitney U ROC-AUC with average tie handling. None if single class."""
    if not y_true or len(y_true) != len(y_score):
        return None
    y_bin = [1 if int(lbl) > 0 else 0 for lbl in y_true]
    n_pos = sum(y_bin)
    n_neg = len(y_bin) - n_pos
    if n_pos == 0 or n_neg == 0:
        return None

    paired = sorted(((float(s), y) for s, y in zip(y_score, y_bin)), key=lambda item: item[0])
    n = len(paired)
    rank_sum_pos = 0.0
    i = 0
    while i < n:
        j = i + 1
        while j < n and paired[j][0] == paired[i][0]:
            j += 1
        avg_rank = 0.5 * ((i + 1) + j)
        for k in range(i, j):
            if paired[k][1] == 1:
                rank_sum_pos += avg_rank
        i = j

    auc = (rank_sum_pos - (n_pos * (n_pos + 1) / 2.0)) / (n_pos * n_neg)
    return round(max(0.0, min(1.0, auc)), 4)


def time_ordered_cv_evaluate(
    samples: list[tuple[datetime, list[float], int]],
    *,
    l2: float = 2.0,
) -> dict[str, Any]:
    """Chronological 75/25 holdout evaluation (oldest 75% train, newest 25% validate)."""
    if len(samples) < 4:
        return {
            "val_auc": None,
            "val_accuracy": None,
            "precision_at_10": None,
            "n_train": 0,
            "n_val": 0,
        }

    ordered = sorted(samples, key=lambda item: _to_utc(item[0]))
    split = max(1, min(len(ordered) - 1, int(len(ordered) * 0.75)))
    train = ordered[:split]
    val = ordered[split:]

    model = fit_l2_logistic(
        [row[1] for row in train],
        [row[2] for row in train],
        l2=l2,
    )
    probs = [predict_proba(model, row[1]) for row in val]
    y_val = [1 if int(row[2]) > 0 else 0 for row in val]

    val_auc = compute_roc_auc(y_val, probs)
    val_accuracy = round(sum(1 for p, y in zip(probs, y_val) if (1 if p >= 0.5 else 0) == y) / len(y_val), 4)
    ranked = sorted(zip(probs, y_val), key=lambda item: item[0], reverse=True)
    top_k = ranked[: min(10, len(ranked))]
    precision_at_10 = round(sum(y for _p, y in top_k) / len(top_k), 4) if top_k else None

    return {
        "val_auc": val_auc,
        "val_accuracy": val_accuracy,
        "precision_at_10": precision_at_10,
        "n_train": len(train),
        "n_val": len(val),
    }


def apply_reranker_safely(
    base_score: int,
    prob: float | None,
    *,
    company_type: str,
    mismatch_hit: bool,
    blocked: bool,
    no_jd_skip: bool,
    go_track: bool,
    max_delta: int = 10,
) -> int:
    """Apply bounded reranker adjustment only when no hard gate applies."""
    if prob is None or company_type == "service" or mismatch_hit or blocked or no_jd_skip or go_track:
        return int(base_score)
    p = _clamp01(float(prob))
    bound = max(0, int(max_delta))
    delta = round((p - 0.5) * 2.0 * bound)
    return max(0, min(100, int(base_score) + delta))


def _load_applied_app_job_ids(session: Session) -> set[int]:
    rows = session.exec(select(Application)).all()
    return {r.job_id for r in rows if r.applied_at is not None}


def _is_post_apply(job: Job, applied_app_ids: set[int]) -> bool:
    st = (job.status or "").strip().lower()
    return (
        st in _ALWAYS_POST_APPLY_STATUSES
        or (
            st in _CONDITIONAL_POST_APPLY_STATUSES
            and (job.applied_at is not None or (job.id is not None and job.id in applied_app_ids))
        )
    )


def classify_apply_label(job: Job, applied_app_ids: set[int]) -> int | None:
    """Apply-preference target ONLY: 1 if applied (post-apply), 0 if skipped, else None."""
    st = (job.status or "").strip().lower()
    if _is_post_apply(job, applied_app_ids):
        return 1
    if st in _NEGATIVE_DECISION_STATUSES:
        return 0
    return None


def classify_callback_label(job: Job, applied_app_ids: set[int]) -> int | None:
    """Callback target ONLY: 1 for screening/assessment/interview/offer, 0 for post-apply rejected, else None."""
    st = (job.status or "").strip().lower()
    if st in _CALLBACK_OUTCOME_STATUSES:
        return 1
    if st == "rejected" and _is_post_apply(job, applied_app_ids):
        return 0
    return None


def _classify_decision_label(
    job: Job,
    applied_app_ids: set[int],
    *,
    target: str = "callback",
) -> tuple[int | None, bool]:
    """Return (label, is_positive_callback). Never assigns label=1 to rejected for callback target."""
    cb_label = classify_callback_label(job, applied_app_ids)
    is_callback = cb_label == 1
    if target == "apply_preference":
        return classify_apply_label(job, applied_app_ids), is_callback
    return cb_label, is_callback


def _load_saved_reranker(session: Session) -> dict[str, Any] | None:
    row = session.get(AppSetting, RERANKER_MODEL_KEY)
    if row is None:
        return None
    parsed = _safe_json_dict(row.value_json)
    return parsed if parsed else None


def _compute_status(
    session: Session,
    *,
    target: str = "callback",
) -> tuple[dict[str, Any], list[tuple[Job, int]]]:
    jobs = session.exec(select(Job)).all()
    applied_app_ids = _load_applied_app_job_ids(session)

    apply_positive_count = 0
    apply_negative_count = 0
    callback_positive_count = 0
    callback_negative_count = 0
    structured_skip_count = 0
    labeled_jobs: list[tuple[Job, int]] = []

    for job in jobs:
        apply_lbl = classify_apply_label(job, applied_app_ids)
        cb_lbl = classify_callback_label(job, applied_app_ids)
        if apply_lbl == 1:
            apply_positive_count += 1
        elif apply_lbl == 0:
            apply_negative_count += 1
            if (job.skip_reason or "").strip():
                structured_skip_count += 1
        if cb_lbl == 1:
            callback_positive_count += 1
        elif cb_lbl == 0:
            callback_negative_count += 1

        chosen_lbl = apply_lbl if target == "apply_preference" else cb_lbl
        if chosen_lbl is not None:
            labeled_jobs.append((job, chosen_lbl))

    decision_count = apply_positive_count + apply_negative_count
    outcome_count = callback_positive_count + callback_negative_count
    thresholds_met = (
        decision_count >= MIN_DECISIONS_FOR_TRAINING
        and outcome_count >= MIN_OUTCOMES_FOR_CALLBACK
        and callback_positive_count > 0
        and callback_negative_count > 0
        and apply_positive_count > 0
        and apply_negative_count > 0
    )
    # Frozen at ready=False until apply-preference vs callback target specification is calibrated offline.
    ready = False

    saved = _load_saved_reranker(session)
    active_model_saved = bool(saved and isinstance(saved.get("weights"), list) and len(saved["weights"]) == len(FEATURE_NAMES))
    saved_metrics = saved.get("metrics") if (saved and isinstance(saved.get("metrics"), dict)) else None

    if not thresholds_met:
        need_dec = max(0, MIN_DECISIONS_FOR_TRAINING - decision_count)
        need_out = max(0, MIN_OUTCOMES_FOR_CALLBACK - outcome_count)
        gate_reason = "insufficient_data"
        note = (
            f"Gated (frozen): need {need_dec} more labeled apply/skip decisions (target {MIN_DECISIONS_FOR_TRAINING}) "
            f"and {need_out} more resolved callback/rejected outcomes (target {MIN_OUTCOMES_FOR_CALLBACK}). "
            "Callback target excludes pending 'applied' and assigns label=0 to 'rejected' (never label=1). "
            "Apply-preference and callback targets are separated, and features anchor at frozen decision-time timestamps."
        )
    else:
        gate_reason = "frozen_target_separation"
        note = (
            "Gated (frozen): model promotion is disabled pending offline validation of separated "
            "apply-preference vs callback models and historical decision-time feature calibration."
        )

    status = {
        "decision_count": decision_count,
        "structured_skip_count": structured_skip_count,
        "outcome_count": outcome_count,
        "positive_count": callback_positive_count,
        "negative_count": callback_negative_count,
        "apply_positive_count": apply_positive_count,
        "apply_negative_count": apply_negative_count,
        "callback_positive_count": callback_positive_count,
        "callback_negative_count": callback_negative_count,
        "min_decisions_required": MIN_DECISIONS_FOR_TRAINING,
        "min_outcomes_required": MIN_OUTCOMES_FOR_CALLBACK,
        "target_mode": "separated_apply_vs_callback",
        "ready": ready,
        "gate_reason": gate_reason,
        "active_model_saved": active_model_saved,
        "saved_metrics": saved_metrics,
        "note": note,
    }
    return status, labeled_jobs


def get_reranker_status(session: Session) -> dict[str, Any]:
    """Honestly report decision/outcome readiness and whether a trained reranker model is saved."""
    status, _labeled = _compute_status(session)
    return status


def _cached_best_embedding_sims(session: Session) -> dict[int, float]:
    """Pure DB read from EmbeddingCache returning best cached job-resume cosine similarity per job_id."""
    rows = session.exec(select(EmbeddingCache)).all()
    job_vecs: dict[int, tuple[list[float], str]] = {}
    resume_vecs: list[tuple[list[float], str]] = []
    for row in rows:
        if not row.vector_blob:
            continue
        vec = unpack_vector(row.vector_blob)
        if not vec:
            continue
        if row.entity_type == "resume_variant":
            resume_vecs.append((vec, row.model or ""))
        elif row.entity_type == "job_req":
            job_vecs[row.entity_id] = (vec, row.model or "")
    if not job_vecs or not resume_vecs:
        return {}

    sims: dict[int, float] = {}
    for job_id, (jvec, jmodel) in job_vecs.items():
        best: float | None = None
        for rvec, rmodel in resume_vecs:
            if len(jvec) != len(rvec):
                continue
            if jmodel and rmodel and jmodel != rmodel:
                continue
            s = cosine_similarity(jvec, rvec)
            if best is None or s > best:
                best = s
        if best is not None:
            sims[job_id] = best
    return sims


def train_reranker(
    session: Session,
    *,
    force_dry_run: bool = False,
    target: str = "callback",
) -> dict[str, Any]:
    """Train and time-order-validate the gated L2 logistic reranker. Frozen while ready=False."""
    eff_target = "apply_preference" if target == "apply_preference" else "callback"
    status, labeled_jobs = _compute_status(session, target=eff_target)
    if not status["ready"] and not force_dry_run:
        return {
            "trained": False,
            "saved": False,
            "reason": status["gate_reason"],
            "target": eff_target,
            "status": status,
        }

    profile = session.get(Profile, 1)
    cand_yoe = float(profile.years_experience) if (profile and profile.years_experience is not None) else 4.5
    emb_sims = _cached_best_embedding_sims(session)

    samples: list[tuple[datetime, list[float], int]] = []
    for job, label in labeled_jobs:
        ts = _to_utc(job.applied_at or job.updated_at or job.discovered_at)
        sim = emb_sims.get(job.id) if job.id is not None else None
        feats = extract_features(job, embedding_sim=sim, cand_yoe=cand_yoe, reference_time=ts)
        samples.append((ts, feats, label))

    metrics = time_ordered_cv_evaluate(samples)

    if not status["ready"] and force_dry_run:
        return {
            "trained": True,
            "saved": False,
            "dry_run": True,
            "target": eff_target,
            "metrics": metrics,
            "status": status,
        }

    model = fit_l2_logistic(
        [row[1] for row in samples],
        [row[2] for row in samples],
    )
    val_auc = metrics.get("val_auc")
    auc_ok = val_auc is not None and val_auc >= 0.52

    if force_dry_run:
        return {
            "trained": True,
            "saved": False,
            "dry_run": True,
            "metrics": metrics,
            "status": status,
        }

    if not auc_ok:
        return {
            "trained": True,
            "saved": False,
            "dry_run": False,
            "reason": "degenerate_cv_auc",
            "metrics": metrics,
            "status": status,
        }

    payload = {
        **model,
        "metrics": metrics,
        "trained_at": utcnow().isoformat(),
    }
    row = session.get(AppSetting, RERANKER_MODEL_KEY)
    encoded = json.dumps(payload)
    if row is not None:
        row.value_json = encoded
        row.updated_at = utcnow()
    else:
        row = AppSetting(key=RERANKER_MODEL_KEY, value_json=encoded, updated_at=utcnow())
    session.add(row)
    session.commit()

    updated_status, _ = _compute_status(session)
    return {
        "trained": True,
        "saved": True,
        "dry_run": False,
        "metrics": metrics,
        "status": updated_status,
    }
