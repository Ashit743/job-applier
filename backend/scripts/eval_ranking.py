#!/usr/bin/env python3
"""Offline Gold-50 / Gold-120 ranking evaluation harness (read-only SQLite, $0 cost, zero API calls).

Usage (from backend/):
  .venv/Scripts/python.exe scripts/eval_ranking.py --build-fixture tests/eval_gold_50.json
  .venv/Scripts/python.exe scripts/eval_ranking.py --fixture tests/eval_gold_120.json --canonical-profile
  .venv/Scripts/python.exe scripts/eval_ranking.py --fixture tests/eval_gold_120.json --canonical-profile --json
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models import Profile  # noqa: E402
from app.services.company_intel import build_job_enrichment, set_company_intel_catalog  # noqa: E402
from app.services.scoring import NON_BLR_INDIA_CITIES_RE, _GLOBAL_NON_BLR_CITIES_RE, is_bengaluru_location, score_job  # noqa: E402

_GLOBAL_NON_BLR_RE = _GLOBAL_NON_BLR_CITIES_RE
_HARD_MISMATCH_TITLE_RE = re.compile(
    r"(?:\b(?:java|spring\s*boot|springboot|c\+\+|cpp|embedded|firmware|vlsi|asic|ios|android|swift|kotlin|objective-c|flutter|react\s*native|sap|salesforce|abap|mainframe|cobol|php|laravel|ruby\s*on\s*rails|scala|dotnet|\.net|c#|unity|unreal|blockchain|solidity|web3)\b"
    r"|\b(?:sde\s*(?:iii|3)|software\s+(?:development\s+)?engineer\s*(?:iii|3)|staff|principal|distinguished|architect|director|vp|vice\s+president|engineering\s+manager|head\s+of)\b"
    r"|\b(?:qa|sdet|test\s+automation|manual\s+test|devops|sre|site\s+reliability|data\s+engineer|ml\s+engineer|machine\s+learning|data\s+scientist|product\s+manager|technical\s+program|scrum\s+master|support\s+engineer)\b)",
    re.I,
)
_GO_PRIMARY_TITLE_RE = re.compile(r"\bgolang\b|\bgo\s+(?:engineer|developer|backend|sde|software)\b", re.I)
_NODE_TS_PY_TITLE_RE = re.compile(r"\b(?:node(?:\.js|js)?|typescript|javascript|python|fastapi|nestjs|express|fastify|django|flask)\b", re.I)
_NODE_TS_PY_STACK_RE = re.compile(r"\b(?:node(?:\.js|js)?|typescript|python|fastapi|nestjs|express(?:\.js)?|fastify|django)\b", re.I)
_SWE_TITLE_RE = re.compile(r"\b(?:software\s+(?:development\s+)?engineer|sde|backend|back-end|full[\s-]?stack|platform\s+engineer|member\s+of\s+technical\s+staff|mts|api\s+engineer)\b", re.I)
_MIN_YOE_RE = re.compile(r"\b(\d{1,2})\s*(?:\+|[-–to]{1,4}\s*\d{1,2})?\s*\+?\s*(?:years?|yrs?)\b", re.I)


def precision_at_k(relevances: list[int], k: int = 10, min_rel: int = 2) -> float:
    """Fraction of top-k items with relevance >= min_rel."""
    if k <= 0 or not relevances:
        return 0.0
    top = relevances[:k]
    return sum(1 for r in top if r >= min_rel) / len(top)


def recall_at_k(relevances: list[int], k: int = 25, ideal_rel: int = 3) -> float:
    """Fraction of all ideal (rel >= ideal_rel) items appearing in the top-k."""
    if k <= 0 or not relevances:
        return 0.0
    total_ideal = sum(1 for r in relevances if r >= ideal_rel)
    if total_ideal == 0:
        return 0.0
    hits = sum(1 for r in relevances[:k] if r >= ideal_rel)
    return hits / total_ideal


def ndcg_at_k(relevances: list[int], k: int = 10) -> float:
    """Normalized Discounted Cumulative Gain at k using exponential gain (2^rel - 1)."""
    if k <= 0 or not relevances:
        return 0.0
    dcg = sum(((2 ** max(0, r)) - 1) / math.log2(i + 2) for i, r in enumerate(relevances[:k]) if r > 0)
    ideal = sorted(relevances, reverse=True)[:k]
    idcg = sum(((2 ** max(0, r)) - 1) / math.log2(i + 2) for i, r in enumerate(ideal) if r > 0)
    return (dcg / idcg) if idcg > 0 else 0.0


def _parse_iso_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _is_non_blr_hard_location(location: str, work_mode: str = "") -> bool:
    if (work_mode or "").strip().lower() == "remote":
        return False
    loc = (location or "").strip().lower()
    if not loc:
        return False
    if is_bengaluru_location(loc) or "remote" in loc or "anywhere" in loc:
        return False
    return bool(NON_BLR_INDIA_CITIES_RE.search(loc) or _GLOBAL_NON_BLR_RE.search(loc))


def _is_go_primary(row: dict[str, Any]) -> bool:
    if row.get("go_primary") is True or row.get("is_go_primary") is True:
        return True
    title = str(row.get("title") or "")
    if _GO_PRIMARY_TITLE_RE.search(title) and not _NODE_TS_PY_TITLE_RE.search(title):
        return True
    reason = str(row.get("rel_reason") or "").lower()
    return "go-primary" in reason or "go_primary" in reason


def _extract_field(row: dict[str, Any], key: str, default: Any = None) -> Any:
    if key in row and row[key] is not None:
        return row[key]
    md = row.get("match_details")
    if isinstance(md, dict) and key in md and md[key] is not None:
        return md[key]
    return default


def check_invariants(scored_rows: list[dict[str, Any]]) -> dict[str, int]:
    """Count zero-leak ranking invariant violations across scored rows."""
    service_leaks = 0
    yoe_7plus_leaks = 0
    non_blr_leaks = 0
    ai_reject_leaks = 0
    no_jd_override_leaks = 0
    go_track_leaked_as_match = 0
    ai_true_match_on_go_primary = 0

    for row in scored_rows:
        acc_raw = _extract_field(row, "acceptance_score", 0)
        acc = float(acc_raw) if isinstance(acc_raw, (int, float)) and not isinstance(acc_raw, bool) else 0.0
        blocked = bool(_extract_field(row, "blocked", False))
        company_type = str(row.get("company_type") or "").strip().lower()
        min_yoe_raw = _extract_field(row, "min_yoe", None)
        min_yoe = float(min_yoe_raw) if isinstance(min_yoe_raw, (int, float)) and not isinstance(min_yoe_raw, bool) else None
        location = str(row.get("location") or "")
        work_mode = str(row.get("work_mode") or "")
        jd_raw = str(row.get("jd_raw") or "")
        jd_len_raw = row.get("jd_len")
        jd_len = int(jd_len_raw) if isinstance(jd_len_raw, (int, float)) else len(jd_raw.strip())
        av = row.get("ai_verdict") if isinstance(row.get("ai_verdict"), dict) else row.get("baseline_ai_verdict")

        if company_type == "service" and acc > 25:
            service_leaks += 1
        if min_yoe is not None and min_yoe >= 7 and not blocked and acc > 25:
            yoe_7plus_leaks += 1
        if _is_non_blr_hard_location(location, work_mode) and not blocked and acc > 25:
            non_blr_leaks += 1
        if isinstance(av, dict) and av.get("is_true_match") is False and acc > 25:
            ai_reject_leaks += 1
        if jd_len < 300 and acc > 55:
            no_jd_override_leaks += 1
        if _is_go_primary(row):
            if not blocked and acc > 50:
                go_track_leaked_as_match += 1
            if isinstance(av, dict) and av.get("is_true_match") is True:
                ai_true_match_on_go_primary += 1

    return {
        "service_leaks": service_leaks,
        "yoe_7plus_leaks": yoe_7plus_leaks,
        "non_blr_leaks": non_blr_leaks,
        "ai_reject_leaks": ai_reject_leaks,
        "no_jd_override_leaks": no_jd_override_leaks,
        "go_track_leaked_as_match": go_track_leaked_as_match,
        "ai_true_match_on_go_primary": ai_true_match_on_go_primary,
    }


def _infer_min_yoe_hint(jd_raw: str, stored_min_yoe: int | None) -> int | None:
    if isinstance(stored_min_yoe, int) and stored_min_yoe >= 0:
        return stored_min_yoe
    hits = [int(m.group(1)) for m in _MIN_YOE_RE.finditer((jd_raw or "")[:6000])]
    plausible = [y for y in hits if 0 <= y <= 18]
    return min(plausible) if plausible else None


def assign_gold_relevance(job_row: dict[str, Any]) -> tuple[int, str]:
    """Deterministic gold relevance rubric in {0, 1, 2, 3}.

    Rules:
      3: verified GCC/established_product, BLR, full JD (>=1000c), Node/TS/Python SWE II (<=5y or unstated), no mismatch.
      2: verified GCC/established_product, 5-6y stretch OR solid Python/Node/TS/full-stack SWE role (teaser/review loc ok).
      1: borderline / undated / snippet / unverified company / ambiguous match.
      0: service, hard title mismatch (Java/Spring/C++/embedded/SDE III/etc.), >=7y, Go-primary, or non-BLR hard fail.
    """
    company_type = str(job_row.get("company_type") or "unknown").strip().lower()
    title = str(job_row.get("title") or "")
    location = str(job_row.get("location") or "")
    work_mode = str(job_row.get("work_mode") or "")
    jd_raw = str(job_row.get("jd_raw") or "")
    jd_len = len(jd_raw.strip())
    min_yoe = _infer_min_yoe_hint(jd_raw, job_row.get("baseline_min_yoe"))

    if company_type == "service":
        return 0, "service_company"
    if _is_non_blr_hard_location(location, work_mode):
        return 0, "non_blr_hard_fail"
    if min_yoe is not None and min_yoe >= 7:
        return 0, f"yoe_7plus({min_yoe}y)"
    if _GO_PRIMARY_TITLE_RE.search(title) and not _NODE_TS_PY_TITLE_RE.search(title):
        return 0, "go_primary"
    if _HARD_MISMATCH_TITLE_RE.search(title):
        return 0, "hard_title_mismatch"

    verified_co = company_type in {"gcc", "established_product"}
    is_blr = is_bengaluru_location(location)
    is_swe = bool(_SWE_TITLE_RE.search(title))
    has_core_stack = bool(_NODE_TS_PY_TITLE_RE.search(title) or _NODE_TS_PY_STACK_RE.search(jd_raw[:4000]))

    if verified_co and is_blr and jd_len >= 1000 and is_swe and has_core_stack and (min_yoe is None or min_yoe <= 5):
        return 3, "verified_blr_full_jd_core_stack_swe"

    if verified_co and (is_blr or "remote" in location.lower() or work_mode == "remote"):
        if min_yoe == 6 and (is_swe or has_core_stack):
            return 2, "verified_6y_stretch"
        if (is_swe and has_core_stack) or (is_swe and jd_len >= 300):
            return 2, "verified_solid_swe"

    if jd_len < 300:
        return 1, "snippet_only"
    if not verified_co:
        return 1, "unverified_or_early_company"
    return 1, "borderline"


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    resolved = db_path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"SQLite database not found: {resolved}")
    uri = f"{resolved.as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _load_tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {str(r["name"]) for r in rows}


def _load_catalog_readonly(conn: sqlite3.Connection) -> None:
    tables = _load_tables(conn)
    if "companycatalogentry" not in tables:
        return
    healthcare: list[str] = []
    team_domains: dict[str, str] = {}
    profiles: dict[str, dict[str, Any]] = {}
    aliases: dict[str, str] = {}

    for r in conn.execute("SELECT entry_type, key, value, meta_json, is_active FROM companycatalogentry"):
        if not r["is_active"]:
            continue
        etype = str(r["entry_type"] or "")
        key = str(r["key"] or "").strip().lower()
        val = str(r["value"] or "")
        if etype == "healthcare" and key:
            healthcare.append(key)
        elif etype == "team_domain" and key:
            team_domains[key] = val
        elif etype == "profile" and key:
            try:
                meta = json.loads(r["meta_json"] or "{}")
            except (json.JSONDecodeError, TypeError):
                meta = {}
            if isinstance(meta, dict):
                profiles[key] = meta

    if "companyalias" in tables:
        for r in conn.execute("SELECT alias, canonical FROM companyalias"):
            a = str(r["alias"] or "").strip().lower()
            c = str(r["canonical"] or "").strip().lower()
            if a and c:
                aliases[a] = c

    set_company_intel_catalog(
        healthcare_names=healthcare,
        team_domains=team_domains,
        aliases=aliases,
        profiles=profiles,
    )


def canonical_test_profile() -> Profile:
    """Explicit canonical non-PII Bengaluru Backend/Full-Stack SDE II profile (Node.js/TS/Python, 4.5y)."""
    return Profile(
        id=1,
        years_experience=4.5,
        preferred_locations_json=json.dumps(["Bengaluru", "Bangalore"]),
        target_roles_json=json.dumps([
            "Software Engineer II",
            "Backend Engineer",
            "Senior Backend Engineer",
            "SDE 2",
            "Full Stack Engineer",
        ]),
        skills_json=json.dumps([
            "Node.js", "TypeScript", "Fastify", "Express.js", "Python", "FastAPI",
            "REST API", "Microservices", "Distributed Systems", "Kubernetes", "AWS", "Redis", "Docker",
        ]),
        blocked_companies_json="[]",
        work_modes_json=json.dumps(["remote", "hybrid", "onsite"]),
        salary_min=2_500_000,
        salary_currency="INR",
        notice_period="90 days (negotiable to 60 days)",
    )


def _default_scoring_profile() -> Profile:
    """Fallback synthetic non-PII profile when no local DB is available."""
    return canonical_test_profile()


def _load_profile_readonly(db_path: Path, *, force_canonical: bool = False) -> tuple[Profile, str]:
    if db_path.exists():
        conn = _connect_readonly(db_path)
        try:
            _load_catalog_readonly(conn)
            if force_canonical:
                return canonical_test_profile(), "canonical_node_ts_py_4.5y"
            tables = _load_tables(conn)
            if "profile" not in tables:
                return canonical_test_profile(), "synthetic_default"
            row = conn.execute(
                """
                SELECT years_experience, preferred_locations_json, target_roles_json, skills_json,
                       blocked_companies_json, work_modes_json, salary_min, salary_currency, notice_period
                FROM profile WHERE id = 1
                """
            ).fetchone()
            if not row:
                return canonical_test_profile(), "synthetic_default"
            return (
                Profile(
                    id=1,
                    years_experience=row["years_experience"],
                    preferred_locations_json=row["preferred_locations_json"] or "[]",
                    target_roles_json=row["target_roles_json"] or "[]",
                    skills_json=row["skills_json"] or "[]",
                    blocked_companies_json=row["blocked_companies_json"] or "[]",
                    work_modes_json=row["work_modes_json"] or '["remote", "hybrid"]',
                    salary_min=row["salary_min"],
                    salary_currency=row["salary_currency"] or "INR",
                    notice_period=row["notice_period"] or "",
                ),
                "db_readonly_non_pii",
            )
        finally:
            conn.close()
    return canonical_test_profile(), "canonical_node_ts_py_4.5y" if force_canonical else "synthetic_default"


def _safe_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(str(raw or "{}"))
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


def build_fixture(db_path: Path, out_path: Path, target_size: int = 50) -> dict[str, Any]:
    """Export a stratified, strictly non-PII 50-job evaluation fixture using read-only SQLite URI."""
    conn = _connect_readonly(db_path)
    try:
        _load_catalog_readonly(conn)
        rows = conn.execute(
            """
            SELECT id, company_name, title, location, work_mode, salary_text, seniority,
                   source, ats_type, jd_raw, date_posted, company_type, primary_apply_kind,
                   repost_count, seen_count, match_score, match_details_json, enrichment_json
            FROM job
            WHERE is_active = 1
            ORDER BY id ASC
            """
        ).fetchall()
    finally:
        conn.close()

    buckets: dict[int, list[dict[str, Any]]] = {3: [], 2: [], 1: [], 0: []}
    for r in rows:
        md = _safe_json_dict(r["match_details_json"])
        enr = _safe_json_dict(r["enrichment_json"])
        item: dict[str, Any] = {
            "id": int(r["id"]),
            "company_name": str(r["company_name"] or ""),
            "title": str(r["title"] or ""),
            "location": str(r["location"] or ""),
            "work_mode": str(r["work_mode"] or "unknown"),
            "salary_text": str(r["salary_text"] or ""),
            "seniority": str(r["seniority"] or ""),
            "source": str(r["source"] or ""),
            "ats_type": str(r["ats_type"] or ""),
            "jd_raw": str(r["jd_raw"] or ""),
            "date_posted": r["date_posted"],
            "company_type": str(r["company_type"] or "unknown"),
            "primary_apply_kind": str(r["primary_apply_kind"] or "board"),
            "repost_count": int(r["repost_count"] or 0),
            "seen_count": int(r["seen_count"] or 1),
            "enrichment_comp_tier": str(enr.get("comp_tier") or ""),
            "enrichment_est_25l_plus": bool(enr.get("est_25l_plus", False)),
            "baseline_match_score": int(r["match_score"] or 0),
            "baseline_acceptance_score": int(md.get("acceptance_score") or 0),
            "baseline_blocked": bool(md.get("blocked", False)),
            "baseline_min_yoe": md.get("min_yoe"),
            "baseline_ai_verdict": md.get("ai_verdict") if isinstance(md.get("ai_verdict"), dict) else None,
        }
        rel, reason = assign_gold_relevance(item)
        item["rel"] = rel
        item["rel_reason"] = reason
        buckets[rel].append(item)

    quotas = {3: 15, 2: 12, 1: 10, 0: 13}
    selected: list[dict[str, Any]] = []
    used_ids: set[int] = set()

    # For grade 0, prioritize diverse hard-gate reasons first (service, yoe_7plus, go_primary, non_blr, mismatch).
    g0_picked: list[dict[str, Any]] = []
    g0_priority_prefixes = ("service_company", "yoe_7plus", "go_primary", "non_blr_hard_fail", "hard_title_mismatch")
    for prefix in g0_priority_prefixes:
        for cand in buckets[0]:
            if cand["id"] in used_ids:
                continue
            if str(cand["rel_reason"]).startswith(prefix):
                g0_picked.append(cand)
                used_ids.add(cand["id"])
                if sum(1 for x in g0_picked if str(x["rel_reason"]).startswith(prefix)) >= 3:
                    break
    for cand in buckets[0]:
        if len(g0_picked) >= quotas[0]:
            break
        if cand["id"] not in used_ids:
            g0_picked.append(cand)
            used_ids.add(cand["id"])
    selected.extend(g0_picked[: quotas[0]])

    for rel in (3, 2, 1):
        picked = 0
        for cand in buckets[rel]:
            if picked >= quotas[rel]:
                break
            if cand["id"] not in used_ids:
                selected.append(cand)
                used_ids.add(cand["id"])
                picked += 1

    # Backfill up to target_size from any remaining buckets in priority order.
    if len(selected) < target_size:
        for rel in (3, 2, 0, 1):
            for cand in buckets[rel]:
                if len(selected) >= target_size:
                    break
                if cand["id"] not in used_ids:
                    selected.append(cand)
                    used_ids.add(cand["id"])

    selected.sort(key=lambda x: (-int(x["rel"]), int(x["id"])))
    dist = {str(rel): sum(1 for x in selected if x["rel"] == rel) for rel in (3, 2, 1, 0)}

    payload = {
        "schema_version": 1,
        "rubric": {
            "3": "verified GCC/product, BLR, full JD (>=1000c), Node/TS/Python SWE II (<=5y), no mismatch",
            "2": "verified GCC/product, 6y stretch OR solid Python/Node/TS/full-stack SWE",
            "1": "borderline / undated / snippet (<300c) / unverified or early company",
            "0": "service, non-BLR hard fail, >=7y, Go-primary, or hard title mismatch",
        },
        "total_jobs": len(selected),
        "grade_distribution": dist,
        "jobs": selected,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"out_path": str(out_path), "total_jobs": len(selected), "grade_distribution": dist}


def _summarize_ranking(scored_rows: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(
        scored_rows,
        key=lambda r: (float(r.get("acceptance_score", 0)), float(r.get("match_score", 0)), -int(r.get("id", 0))),
        reverse=True,
    )
    rels = [int(r["rel"]) for r in ordered]
    per_tier_recall_25: dict[str, float] = {}
    per_tier_recall_50: dict[str, float] = {}
    for tier in (3, 2, 1):
        total_t = sum(1 for r in rels if r == tier)
        per_tier_recall_25[f"rel_{tier}"] = round(
            (sum(1 for r in rels[:25] if r == tier) / total_t) if total_t else 0.0, 4
        )
        per_tier_recall_50[f"rel_{tier}"] = round(
            (sum(1 for r in rels[:50] if r == tier) / total_t) if total_t else 0.0, 4
        )
    n_total = len(ordered)
    ties_at_25 = sum(1 for r in ordered if int(round(float(r.get("acceptance_score", 0)))) == 25)
    return {
        "precision_at_10": round(precision_at_k(rels, k=10, min_rel=2), 4),
        "precision_at_20": round(precision_at_k(rels, k=20, min_rel=2), 4),
        "recall_at_25": round(recall_at_k(rels, k=25, ideal_rel=3), 4),
        "ndcg_at_10": round(ndcg_at_k(rels, k=10), 4),
        "per_tier_recall_at_25": per_tier_recall_25,
        "per_tier_recall_at_50": per_tier_recall_50,
        "tie_rate_at_25": round((ties_at_25 / n_total) if n_total else 0.0, 4),
        "ties_at_25_count": ties_at_25,
        "invariants": check_invariants(ordered),
    }


def _check_healthcare_zero_delta(profile: Profile) -> int:
    jd = "Requirements:\n- 4+ years Node.js, TypeScript, Redis, AWS, Docker microservices.\n" + ("Detail " * 50)
    s_a, d_a = score_job(
        profile, company_name="GenericCo", title="Backend Engineer II", location="Bengaluru",
        work_mode="hybrid", jd_raw=jd, primary_apply_kind="direct_ats", company_type="established_product",
    )
    s_b, d_b = score_job(
        profile, company_name="Optum", title="Backend Engineer II", location="Bengaluru",
        work_mode="hybrid", jd_raw=jd, primary_apply_kind="direct_ats", company_type="established_product",
    )
    return max(abs(s_a - s_b), abs(int(d_a["acceptance_score"]) - int(d_b["acceptance_score"])))


def evaluate_fixture(
    fixture_path: Path,
    db_path: Path,
    *,
    force_canonical: bool = False,
) -> dict[str, Any]:
    raw = json.loads(fixture_path.read_text(encoding="utf-8"))
    jobs: list[dict[str, Any]] = raw["jobs"] if isinstance(raw, dict) else raw
    profile, profile_source = _load_profile_readonly(db_path, force_canonical=force_canonical)

    has_baseline = any("baseline_acceptance_score" in j or "baseline_match_score" in j for j in jobs)
    baseline_rows: list[dict[str, Any]] = []
    live_rows: list[dict[str, Any]] = []

    for j in jobs:
        if has_baseline:
            baseline_rows.append({
                "id": j.get("id", 0),
                "title": j.get("title", ""),
                "location": j.get("location", ""),
                "work_mode": j.get("work_mode", ""),
                "jd_raw": j.get("jd_raw", ""),
                "company_type": j.get("company_type", "unknown"),
                "rel": int(j.get("rel", 0)),
                "rel_reason": j.get("rel_reason", ""),
                "match_score": j.get("baseline_match_score", 0),
                "acceptance_score": j.get("baseline_acceptance_score", 0),
                "blocked": bool(j.get("baseline_blocked", False)),
                "min_yoe": j.get("baseline_min_yoe"),
                "ai_verdict": j.get("baseline_ai_verdict"),
                "go_primary": j.get("go_primary"),
            })

        dp = _parse_iso_dt(j.get("date_posted"))
        enr_existing = {}
        if j.get("enrichment_comp_tier"):
            enr_existing["comp_tier"] = j["enrichment_comp_tier"]
        enr = build_job_enrichment(
            company_name=str(j.get("company_name") or ""),
            title=str(j.get("title") or ""),
            jd_raw=str(j.get("jd_raw") or ""),
            salary_text=str(j.get("salary_text") or ""),
            date_posted=dp,
            repost_count=int(j.get("repost_count") or 0),
            seen_count=int(j.get("seen_count") or 1),
            existing=enr_existing,
            ai_verdict=j.get("baseline_ai_verdict") if isinstance(j.get("baseline_ai_verdict"), dict) else None,
        )
        score_kwargs: dict[str, Any] = {
            "company_name": str(j.get("company_name") or ""),
            "title": str(j.get("title") or ""),
            "location": str(j.get("location") or ""),
            "work_mode": str(j.get("work_mode") or "unknown"),
            "jd_raw": str(j.get("jd_raw") or ""),
            "salary_text": str(j.get("salary_text") or ""),
            "date_posted": dp,
            "primary_apply_kind": str(j.get("primary_apply_kind") or "board"),
            "company_type": str(j.get("company_type") or "unknown"),
            "existing_ai_verdict": j.get("baseline_ai_verdict") if isinstance(j.get("baseline_ai_verdict"), dict) else None,
            "comp_tier": str(enr.get("comp_tier") or j.get("enrichment_comp_tier") or ""),
            "est_25l_plus": bool(enr.get("est_25l_plus", j.get("enrichment_est_25l_plus", False))),
        }
        match_score, details = score_job(profile, **score_kwargs)
        live_rows.append({
            "id": j.get("id", 0),
            "title": j.get("title", ""),
            "location": j.get("location", ""),
            "work_mode": j.get("work_mode", ""),
            "jd_raw": j.get("jd_raw", ""),
            "company_type": j.get("company_type", "unknown"),
            "rel": int(j.get("rel", 0)),
            "rel_reason": j.get("rel_reason", ""),
            "match_score": match_score,
            "acceptance_score": int(details.get("acceptance_score") or 0),
            "blocked": bool(details.get("blocked", False)),
            "min_yoe": details.get("min_yoe"),
            "ai_verdict": details.get("ai_verdict"),
            "go_primary": j.get("go_primary"),
        })

    hc_delta = _check_healthcare_zero_delta(profile)
    live_sum = _summarize_ranking(live_rows)
    live_sum["invariants"]["healthcare_max_delta"] = hc_delta
    base_sum = _summarize_ranking(baseline_rows) if baseline_rows else None
    if base_sum is not None:
        base_sum["invariants"]["healthcare_max_delta"] = 0

    return {
        "fixture": str(fixture_path),
        "total_jobs": len(jobs),
        "profile_source": profile_source,
        "baseline": base_sum,
        "live": live_sum,
    }


def _print_report(report: dict[str, Any]) -> None:
    base = report.get("baseline")
    live = report["live"]
    print(f"Fixture: {report['fixture']} ({report['total_jobs']} jobs, profile={report['profile_source']})")
    print("-" * 68)
    print(f"{'Metric':<30} {'Before':>12} {'After':>12} {'Delta':>10}")
    print("-" * 68)
    for key, label in (
        ("precision_at_10", "Precision@10 (rel>=2)"),
        ("precision_at_20", "Precision@20 (rel>=2)"),
        ("recall_at_25", "Recall@25 (rel==3)"),
        ("ndcg_at_10", "NDCG@10"),
        ("tie_rate_at_25", "Tie-rate at acc==25"),
    ):
        lv = float(live[key])
        if base is not None:
            bv = float(base[key])
            print(f"{label:<30} {bv:>12.4f} {lv:>12.4f} {lv - bv:>+10.4f}")
        else:
            print(f"{label:<30} {'n/a':>12} {lv:>12.4f} {'n/a':>10}")
    print("Per-tier recall @25 / @50:")
    for tier in ("rel_3", "rel_2", "rel_1"):
        l25 = float(live["per_tier_recall_at_25"][tier])
        l50 = float(live["per_tier_recall_at_50"][tier])
        print(f"  {tier:<28} @25={l25:.4f}  @50={l50:.4f}")
    print("-" * 68)
    print("Zero-Leak Invariants:")
    for inv_key in (
        "service_leaks",
        "yoe_7plus_leaks",
        "non_blr_leaks",
        "ai_reject_leaks",
        "no_jd_override_leaks",
        "go_track_leaked_as_match",
        "ai_true_match_on_go_primary",
        "healthcare_max_delta",
    ):
        lv = int(live["invariants"][inv_key])
        if base is not None:
            bv = int(base["invariants"][inv_key])
            print(f"  {inv_key:<28} {bv:>12d} {lv:>12d} {lv - bv:>+10d}")
        else:
            print(f"  {inv_key:<28} {'n/a':>12} {lv:>12d} {'n/a':>10}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline Gold-50/120 ranking evaluation harness (read-only, $0 cost).")
    parser.add_argument("--db", type=Path, default=BACKEND_DIR / "data" / "job_applier.db", help="Path to SQLite DB (opened read-only).")
    parser.add_argument("--canonical-profile", action="store_true", help="Use explicit canonical Node.js/TS/Python 4.5y profile instead of DB profile.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--build-fixture", type=Path, help="Export stratified 50-job JSON fixture to this path.")
    mode.add_argument("--fixture", type=Path, help="Evaluate baseline vs live scoring against this fixture.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    args = parser.parse_args(argv)

    if args.build_fixture:
        result = build_fixture(args.db, args.build_fixture)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"Built fixture: {result['out_path']} ({result['total_jobs']} jobs)")
            print(f"Grade distribution: {result['grade_distribution']}")
        return 0

    report = evaluate_fixture(args.fixture, args.db, force_canonical=args.canonical_profile)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
