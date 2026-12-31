"""Resolve alert-only product/GCC companies onto official sources or quota-capped X-Ray."""
from __future__ import annotations

import re
from typing import Any

from sqlmodel import Session, select

from ..database import DB_WRITE_LOCK
from ..models import SavedQuery
from .source_coverage import build_source_coverage_report, re_tokens

XRAY_QUERY_CAP = 8
COVERAGE_XRAY_QUERIES: tuple[str, ...] = (
    '(site:higher.gs.com OR site:motorolasolutions.com OR site:ibm.com/careers OR site:akamai.com/careers) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE" OR "Full Stack") Goldman Motorola IBM Akamai -principal -staff -intern -manager',
    '(site:visa.wd5.myworkdayjobs.com OR site:jobs.bt.com OR site:thomsonreuters.wd5.myworkdayjobs.com OR site:postman.wd108.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE") Visa BT Thomson Postman -principal -staff -intern -manager',
    '(site:google.com/about/careers OR site:careers.google.com OR site:jobs.apple.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "SDE" OR "Backend") Google Apple -principal -staff -intern -manager',
)


_SHORT_BRAND_TOKENS = {"bt", "ge", "hp", "3m"}
_STOP_COMPANY_TOKENS = {"the", "and", "for", "india", "global", "group", "limited", "pvt", "ltd"}


def _query_matches_company(query: str, company_name: str) -> bool:
    blob = (query or "").lower()
    tokens = [
        t
        for t in re_tokens(company_name)
        if (len(t) >= 3 or t in _SHORT_BRAND_TOKENS) and t not in _STOP_COMPANY_TOKENS
    ]
    if not tokens:
        return False
    return any(re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", blob) for tok in tokens)


def _coverage_xray_query_for_names(names: list[str]) -> str:
    quoted = " OR ".join(f'"{name.strip()}"' for name in names if name.strip())
    if not quoted:
        raise ValueError("At least one company name is required for a site-scoped X-Ray query.")
    # Scoped strictly to Google X-Ray on myworkdayjobs.com (never direct Workday polling).
    return (
        f"site:myworkdayjobs.com ({quoted}) "
        '("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE") '
        "-principal -staff -intern -manager"
    )


def ensure_coverage_xray_queries(session: Session) -> int:
    """Register shortlist X-Ray queries disabled; Coverage Sync / cap logic enables a subset."""
    existing = {(q.query or "").strip() for q in session.exec(select(SavedQuery)).all()}
    added = 0
    for query in COVERAGE_XRAY_QUERIES:
        if query in existing:
            continue
        session.add(
            SavedQuery(
                provider="serpapi_workday",
                query=query,
                location="Bengaluru, India",
                max_age_days=14,
                enabled=False,
            )
        )
        added += 1
    if added:
        with DB_WRITE_LOCK:
            session.commit()
    added += ensure_unresolved_alert_xray_queries(session)
    return added


def ensure_unresolved_alert_xray_queries(session: Session, *, chunk_size: int = 8) -> int:
    """Document disabled X-Ray fallbacks for alert-only companies with no official board/portal."""
    report = build_source_coverage_report(session)
    names = [str(row.get("company_name") or "").strip() for row in report.get("alert_only_unresolved") or []]
    names = [n for n in names if n]
    if not names:
        return 0
    existing = {(q.query or "").strip() for q in session.exec(select(SavedQuery)).all()}
    added = 0
    for idx in range(0, len(names), max(1, chunk_size)):
        query = _coverage_xray_query_for_names(names[idx : idx + chunk_size])
        if query in existing:
            continue
        session.add(
            SavedQuery(
                provider="serpapi_workday",
                query=query,
                location="Bengaluru, India",
                max_age_days=14,
                enabled=False,
            )
        )
        existing.add(query)
        added += 1
    if added:
        with DB_WRITE_LOCK:
            session.commit()
    return added


def enable_shortlist_xray(
    session: Session,
    company_names: list[str],
    *,
    max_queries: int = XRAY_QUERY_CAP,
) -> dict[str, Any]:
    """Enable existing Workday X-Ray queries that mention unresolved shortlist companies.

    Quota-capped: never enables more than ``max_queries`` Workday queries in total.
    """
    names = [n.strip() for n in company_names if n and n.strip()]
    queries = [q for q in session.exec(select(SavedQuery)).all() if q.provider == "serpapi_workday"]
    already_enabled = [q for q in queries if q.enabled]
    enabled_now: list[int] = []
    matched_companies: set[str] = set()

    def _covers(q: SavedQuery) -> list[str]:
        return [name for name in names if _query_matches_company(q.query, name)]

    for q in already_enabled:
        matched_companies.update(_covers(q))

    remaining_slots = max(0, max_queries - len(already_enabled))
    candidates = []
    for q in queries:
        if q.enabled:
            continue
        covered = _covers(q)
        if covered:
            candidates.append((len(covered), q, covered))
    candidates.sort(key=lambda row: (-row[0], row[1].id or 0))

    for _score, q, covered in candidates:
        if remaining_slots <= 0:
            break
        q.enabled = True
        session.add(q)
        enabled_now.append(int(q.id or 0))
        matched_companies.update(covered)
        remaining_slots -= 1

    if enabled_now:
        with DB_WRITE_LOCK:
            session.commit()

    enabled_total = sum(1 for q in session.exec(select(SavedQuery)).all() if q.provider == "serpapi_workday" and q.enabled)
    return {
        "enabled_query_ids": enabled_now,
        "enabled_total": enabled_total,
        "cap": max_queries,
        "matched_companies": sorted(matched_companies),
        "unmatched_companies": sorted(n for n in names if n not in matched_companies),
    }
