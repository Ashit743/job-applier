from collections import Counter
import re
from typing import TYPE_CHECKING
from sqlmodel import Session, select

from ..models import Job

if TYPE_CHECKING:
    from .app_config import PersonalConfig

POSITIVE_STATUSES = {"shortlisted", "tailored", "applied", "assessment", "screening", "interview", "offer"}
NEGATIVE_STATUSES = {"skipped"}
TITLE_STOP = {
    "the", "and", "for", "with", "senior", "engineer", "software", "developer", "development",
    "lead", "staff", "india", "bengaluru", "bangalore", "remote", "hybrid", "onsite", "sde",
}


def compute_feedback_profile(session: Session) -> tuple[Counter[str], Counter[str]]:
    """Build lightweight preference weights from companies & keywords the user Starred vs Skipped."""
    co_weights: Counter[str] = Counter()
    kw_weights: Counter[str] = Counter()
    rows = session.exec(
        select(Job).where(Job.status.in_(list(POSITIVE_STATUSES | NEGATIVE_STATUSES)))  # type: ignore[attr-defined]
    ).all()
    for j in rows:
        delta = 1 if j.status in POSITIVE_STATUSES else -1
        co = (j.company_name or "").strip().lower()
        if co:
            co_weights[co] += delta
        for tok in re.findall(r"[a-z0-9+#.]{3,}", (j.title or "").lower()):
            if tok not in TITLE_STOP:
                kw_weights[tok] += delta
    return co_weights, kw_weights


def feedback_adjustment(
    company_name: str,
    title: str,
    co_weights: Counter[str],
    kw_weights: Counter[str],
    *,
    bound: int | None = None,
    cfg: "PersonalConfig | None" = None,
) -> tuple[int, str]:
    """Return bounded [-bound, +bound] acceptance_score adjustment + human-readable reason."""
    eff_bound = int(bound if bound is not None else (cfg.feedback_bound if cfg is not None else 12))
    eff_bound = max(0, min(30, eff_bound))
    if eff_bound == 0 or (not co_weights and not kw_weights):
        return 0, ""
    adj = 0
    reasons: list[str] = []
    co = (company_name or "").strip().lower()
    if co in co_weights:
        cw = co_weights[co]
        if cw > 0:
            adj += min(8, cw * 5)
            reasons.append(f"Boosted: you engaged with {company_name}.")
        elif cw < 0:
            adj -= min(10, abs(cw) * 6)
            reasons.append(f"Lowered: you previously skipped {company_name}.")
    kw_score = 0
    for tok in set(re.findall(r"[a-z0-9+#.]{3,}", (title or "").lower())):
        if tok in TITLE_STOP or tok not in kw_weights:
            continue
        kw_score += 2 if kw_weights[tok] > 0 else (-2 if kw_weights[tok] < 0 else 0)
    kw_score = max(-4, min(4, kw_score))
    adj += kw_score
    adj = max(-eff_bound, min(eff_bound, adj))
    if kw_score > 0 and not reasons:
        reasons.append("Boosted: similar title keywords to your starred roles.")
    elif kw_score < 0 and not reasons:
        reasons.append("Lowered: similar title keywords to roles you skipped.")
    return adj, " ".join(reasons)
