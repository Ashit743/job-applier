"""Read-only job-source coverage report for watchlist, portals, alerts, and corridor CSV."""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from ..models import Company, CompanyAlias, CompanyCatalogEntry, Job, SavedQuery
from .ats_sync import PUBLIC_SYNC_ATS
from .company_intel import canonicalize_company_name
from .enterprise_sync import get_enterprise_portals

ALERT_SOURCES = {"gmail_alert", "serpapi_gjobs", "serpapi_workday", "jsearch"}
TARGET_TYPES = {"gcc", "established_product"}
DEFAULT_CSV = (
    Path(__file__).resolve().parents[3]
    / "exports"
    / "audit_run_20261224"
    / "blr_companies_audit_next.csv"
)


def re_tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", (name or "").lower()) if t]


def _canon(name: str, aliases: dict[str, str]) -> str:
    raw = canonicalize_company_name(name)
    return aliases.get(raw, raw) or raw


def _alias_map(session: Session) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in session.exec(select(CompanyAlias)).all():
        alias = canonicalize_company_name(row.alias)
        canonical = canonicalize_company_name(row.canonical)
        if alias and canonical:
            out[alias] = canonical
    return out


def _portal_canons(aliases: dict[str, str]) -> set[str]:
    return {_canon(str(p.get("company_name") or ""), aliases) for p in get_enterprise_portals()}


def _csv_rows(csv_path: Path | None) -> tuple[list[dict[str, str]], bool]:
    path = csv_path or DEFAULT_CSV
    if not path.is_file():
        return [], False
    try:
        with path.open(encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh)), True
    except OSError:
        return [], False


def build_source_coverage_report(
    session: Session,
    *,
    csv_path: Path | None = None,
    catalog_limit: int = 80,
) -> dict[str, Any]:
    aliases = _alias_map(session)
    companies = session.exec(select(Company)).all()
    watchlisted = [c for c in companies if c.is_watchlisted]
    watch_canons = {_canon(c.name, aliases) for c in watchlisted}
    slug_pairs = {
        ((c.ats_type or "").strip().lower(), (c.board_slug or "").strip().lower())
        for c in companies
        if (c.board_slug or "").strip()
    }
    portal_canons = _portal_canons(aliases)
    covered = watch_canons | portal_canons

    unfetchable: list[dict[str, Any]] = []
    public_syncable = 0
    for c in watchlisted:
        ats = (c.ats_type or "custom").strip().lower()
        slug = (c.board_slug or "").strip()
        if ats in PUBLIC_SYNC_ATS and slug:
            public_syncable += 1
            continue
        portal_hit = _canon(c.name, aliases) in portal_canons
        unfetchable.append(
            {
                "id": c.id,
                "name": c.name,
                "ats_type": ats,
                "board_slug": slug,
                "covered_by_enterprise_portal": portal_hit,
                "reason": (
                    "enterprise_portal"
                    if portal_hit
                    else ("workday_not_polled" if ats == "workday" else "no_public_fetcher")
                ),
            }
        )

    catalog_rows = session.exec(
        select(CompanyCatalogEntry).where(
            CompanyCatalogEntry.is_active == True,  # noqa: E712
            CompanyCatalogEntry.entry_type.in_(list(TARGET_TYPES)),  # type: ignore[attr-defined]
        )
    ).all()
    catalog_untracked: list[dict[str, str]] = []
    for row in catalog_rows:
        key = _canon(row.key, aliases)
        if key and key not in covered:
            catalog_untracked.append({"key": row.key, "entry_type": row.entry_type})
    catalog_untracked.sort(key=lambda r: (r["entry_type"], r["key"]))

    jobs = session.exec(select(Job).where(Job.is_active == True)).all()  # noqa: E712
    alert_only: dict[str, dict[str, Any]] = {}
    for job in jobs:
        if (job.source or "") not in ALERT_SOURCES:
            continue
        if (job.company_type or "") not in TARGET_TYPES:
            continue
        canon = _canon(job.company_name, aliases)
        if not canon or canon in covered:
            continue
        bucket = alert_only.setdefault(
            canon,
            {
                "company_name": job.company_name,
                "company_type": job.company_type,
                "job_count": 0,
                "sources": set(),
            },
        )
        bucket["job_count"] += 1
        bucket["sources"].add(job.source)
    alert_only_list = [
        {
            "company_name": v["company_name"],
            "company_type": v["company_type"],
            "job_count": v["job_count"],
            "sources": sorted(v["sources"]),
        }
        for v in alert_only.values()
    ]
    alert_only_list.sort(key=lambda r: (-int(r["job_count"]), str(r["company_name"]).lower()))

    leftover_csv: list[dict[str, str]] = []
    csv_direct_total = 0
    csv_rows, csv_found = _csv_rows(csv_path)
    for row in csv_rows:
        if (row.get("action") or "") != "TRACK_DIRECT_ATS":
            continue
        csv_direct_total += 1
        raw_ch = (row.get("ats_or_channel") or "").strip().lower()
        ats = "smartrecruiters" if raw_ch == "smartrecruiters_verify_or_workday" else raw_ch
        slug = (row.get("slug_or_url") or "").strip()
        name = row.get("company_name") or ""
        if (ats, slug.lower()) in slug_pairs or _canon(name, aliases) in watch_canons:
            continue
        leftover_csv.append(
            {
                "company_name": name,
                "ats_type": ats,
                "board_slug": slug,
                "sync_cadence": row.get("sync_cadence") or "",
            }
        )

    queries = session.exec(select(SavedQuery)).all()
    workday_q = [q for q in queries if q.provider == "serpapi_workday"]
    # Only count valid site:-scoped X-Ray queries; ignore broken rows lacking site:.
    valid_workday_q = [q for q in workday_q if "site:" in (q.query or "").lower()]
    invalid_workday_q = [q for q in workday_q if "site:" not in (q.query or "").lower()]
    enabled_blob = " ".join((q.query or "").lower() for q in valid_workday_q if q.enabled)
    disabled_blob = " ".join((q.query or "").lower() for q in valid_workday_q if not q.enabled)
    short_brands = {"bt", "ge", "hp", "3m"}
    stop_tokens = {"the", "and", "for", "india", "global", "group", "limited", "pvt", "ltd"}
    xray_enabled: list[dict[str, Any]] = []
    xray_disabled_valid: list[dict[str, Any]] = []
    unresolved_alert_only: list[dict[str, Any]] = []
    for row in alert_only_list:
        tokens = [
            t
            for t in re_tokens(str(row["company_name"]))
            if (len(t) >= 3 or t in short_brands) and t not in stop_tokens
        ]
        hit_enabled = bool(tokens) and any(
            re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", enabled_blob)
            for tok in tokens
        )
        hit_disabled = (not hit_enabled) and bool(tokens) and any(
            re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", disabled_blob)
            for tok in tokens
        )
        item = {
            **row,
            "xray_fallback": hit_enabled or hit_disabled,
            "xray_status": "xray_enabled" if hit_enabled else ("xray_disabled_valid" if hit_disabled else "alert_only_unresolved"),
        }
        if hit_enabled:
            xray_enabled.append(item)
        elif hit_disabled:
            xray_disabled_valid.append(item)
        else:
            unresolved_alert_only.append(item)
    xray_fallback = xray_enabled + xray_disabled_valid

    return {
        "watchlisted_companies": len(watchlisted),
        "public_syncable_boards": public_syncable,
        "enterprise_portal_count": len(get_enterprise_portals()),
        "unfetchable_watchlist": unfetchable,
        "catalog_target_count": len(catalog_rows),
        "catalog_untracked_count": len(catalog_untracked),
        "catalog_untracked_sample": catalog_untracked[: max(0, catalog_limit)],
        "alert_only_companies": alert_only_list,
        "alert_only_count": len(alert_only_list),
        "csv_found": csv_found,
        "csv_direct_ats_total": csv_direct_total,
        "csv_direct_ats_missing": leftover_csv,
        "csv_direct_ats_missing_count": len(leftover_csv),
        "workday_xray_queries": len(workday_q),
        "workday_xray_enabled": sum(1 for q in valid_workday_q if q.enabled),
        "workday_xray_valid_queries": len(valid_workday_q),
        "workday_xray_invalid_queries": len(invalid_workday_q),
        "xray_enabled": xray_enabled,
        "xray_disabled_valid": xray_disabled_valid,
        "alert_only_xray_fallback": xray_fallback,
        "alert_only_unresolved": unresolved_alert_only,
        "alert_only_unresolved_count": len(unresolved_alert_only),
    }
