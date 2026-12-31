"""SQLite-backed company catalog (single source of truth for tiers, service hints, aliases, healthcare, domains, profiles).

app/data/company_catalog_seed.json is a READ-ONLY bootstrap seed loaded ONLY when a catalog
entry_type / table is empty. All runtime classification, aliasing, healthcare-badge matching,
and comp-band lookups read strictly from SQLite via refresh_company_catalog_cache().
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from ..database import DB_WRITE_LOCK
from ..models import CompanyAlias, CompanyCatalogEntry, utcnow

SEED_FILE = Path(__file__).resolve().parent.parent / "data" / "company_catalog_seed.json"

# Runtime aliases for Gmail/aggregator legal names that already have an official source.
# Inserted only when the alias row is missing. Seed JSON stays unchanged.
COVERAGE_ALIASES: dict[str, str] = {
    "aws": "amazon",
    "amazon web services": "amazon",
    "amazon web services aws": "amazon",
    "walmart global tech": "walmart",
    "walmart global tech india": "walmart",
    "walmart labs": "walmart",
    "thermo fisher scientific": "thermo fisher",
    "honeywell aerospace": "honeywell",
    "google india": "google",
    "google india private limited": "google",
    "ibm india": "ibm",
    "ibm india private limited": "ibm",
    "ibm india pvt limited": "ibm",
    "akamai": "akamai technologies",
    "lowes india": "lowe's india",
    "lowe s india": "lowe's india",
    "disney india private limited": "disney",
    "disney (india) private limited": "disney",
    "makemytrip india": "makemytrip",
    "crowdstrike holdings": "crowdstrike",
    "cognite - ai for industry": "cognite",
    "cognite ai for industry": "cognite",
    "moody's corporation": "moody's",
    "moodys corporation": "moody's",
    "moodys": "moody's",
}


def _load_seed() -> dict[str, Any]:
    try:
        data = json.loads(SEED_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def seed_company_catalog(session: Session) -> dict[str, int]:
    """One-time idempotent seed per empty entry_type / alias table. Never overwrites existing DB rows."""
    seed = _load_seed()
    if not seed:
        return {}
    now = utcnow()
    inserted: dict[str, int] = {}

    for list_type in ("gcc", "established_product", "service_hint", "healthcare"):
        has_any = session.exec(
            select(CompanyCatalogEntry.id).where(CompanyCatalogEntry.entry_type == list_type).limit(1)
        ).first()
        if has_any is not None:
            continue
        items = sorted({str(x).strip().lower() for x in (seed.get(list_type) or []) if str(x).strip()})
        for k in items:
            session.add(CompanyCatalogEntry(
                entry_type=list_type,
                key=k,
                value="",
                meta_json="{}",
                is_active=True,
                created_at=now,
                updated_at=now,
            ))
        inserted[list_type] = len(items)

    if session.exec(select(CompanyCatalogEntry.id).where(CompanyCatalogEntry.entry_type == "team_domain").limit(1)).first() is None:
        td = seed.get("team_domain") or {}
        if isinstance(td, dict):
            count = 0
            for k, v in sorted(td.items()):
                kl = str(k).strip().lower()
                vs = str(v).strip()
                if not kl or not vs:
                    continue
                session.add(CompanyCatalogEntry(
                    entry_type="team_domain",
                    key=kl,
                    value=vs,
                    meta_json="{}",
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                ))
                count += 1
            inserted["team_domain"] = count

    if session.exec(select(CompanyCatalogEntry.id).where(CompanyCatalogEntry.entry_type == "profile").limit(1)).first() is None:
        profs = seed.get("profiles") or {}
        if isinstance(profs, dict):
            count = 0
            for k, meta in sorted(profs.items()):
                kl = str(k).strip().lower()
                if not kl or not isinstance(meta, dict):
                    continue
                session.add(CompanyCatalogEntry(
                    entry_type="profile",
                    key=kl,
                    value="",
                    meta_json=json.dumps(meta, ensure_ascii=False),
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                ))
                count += 1
            inserted["profile"] = count

    if session.exec(select(CompanyAlias.alias).limit(1)).first() is None:
        aliases = seed.get("aliases") or {}
        if isinstance(aliases, dict):
            count = 0
            for alias, canonical in sorted(aliases.items()):
                al = str(alias).strip().lower()
                cn = str(canonical).strip().lower()
                if not al or not cn:
                    continue
                session.add(CompanyAlias(alias=al, canonical=cn, updated_at=now))
                count += 1
            inserted["aliases"] = count

    if inserted:
        session.commit()
    ensure_coverage_aliases(session)
    return inserted


def ensure_coverage_aliases(session: Session) -> int:
    """Idempotently add coverage aliases without overwriting curated canonicals."""
    now = utcnow()
    added = 0
    existing = {
        (row.alias or "").strip().lower(): (row.canonical or "").strip().lower()
        for row in session.exec(select(CompanyAlias)).all()
    }
    for alias, canonical in COVERAGE_ALIASES.items():
        al = alias.strip().lower()
        cn = canonical.strip().lower()
        if not al or not cn or al == cn:
            continue
        if al in existing:
            continue
        session.add(CompanyAlias(alias=al, canonical=cn, updated_at=now))
        existing[al] = cn
        added += 1
    if added:
        with DB_WRITE_LOCK:
            session.commit()
    return added


def refresh_company_catalog_cache(session: Session) -> dict[str, int]:
    """Load all active catalog entries & aliases strictly from SQLite into in-process caches."""
    from .classifier import set_classifier_catalog
    from .company_intel import set_company_intel_catalog

    entries = session.exec(select(CompanyCatalogEntry).where(CompanyCatalogEntry.is_active == True)).all()  # noqa: E712
    gcc: list[str] = []
    product: list[str] = []
    service_hints: list[str] = []
    healthcare: list[str] = []
    team_domains: dict[str, str] = {}
    profiles: dict[str, dict[str, Any]] = {}

    for e in entries:
        et = e.entry_type
        kl = (e.key or "").strip().lower()
        if not kl:
            continue
        if et == "gcc":
            gcc.append(kl)
        elif et == "established_product":
            product.append(kl)
        elif et == "service_hint":
            service_hints.append(kl)
        elif et == "healthcare":
            healthcare.append(kl)
        elif et == "team_domain":
            if (e.value or "").strip():
                team_domains[kl] = e.value.strip()
        elif et == "profile":
            try:
                meta = json.loads(e.meta_json or "{}")
                if isinstance(meta, dict):
                    profiles[kl] = meta
            except json.JSONDecodeError:
                pass

    aliases = {
        (a.alias or "").strip().lower(): (a.canonical or "").strip().lower()
        for a in session.exec(select(CompanyAlias)).all()
        if (a.alias or "").strip() and (a.canonical or "").strip()
    }

    set_classifier_catalog(
        gcc=sorted(set(gcc)),
        established_product=sorted(set(product)),
        service_hints=sorted(set(service_hints)),
    )
    set_company_intel_catalog(
        healthcare_names=sorted(set(healthcare)),
        team_domains=team_domains,
        aliases=aliases,
        profiles=profiles,
    )
    return {
        "gcc": len(set(gcc)),
        "established_product": len(set(product)),
        "service_hint": len(set(service_hints)),
        "healthcare": len(set(healthcare)),
        "team_domain": len(team_domains),
        "aliases": len(aliases),
        "profile": len(profiles),
    }


def get_company_catalog_summary(session: Session) -> dict[str, int]:
    """Return active row counts per catalog type strictly from SQLite."""
    out = {
        "gcc": 0,
        "established_product": 0,
        "service_hint": 0,
        "healthcare": 0,
        "team_domain": 0,
        "profile": 0,
        "aliases": 0,
        "auto_learned": 0,
    }
    for e in session.exec(select(CompanyCatalogEntry).where(CompanyCatalogEntry.is_active == True)).all():  # noqa: E712
        if e.entry_type in out:
            out[e.entry_type] += 1
        try:
            meta = json.loads(e.meta_json or "{}")
            if isinstance(meta, dict) and str(meta.get("origin") or "").startswith("auto_"):
                out["auto_learned"] += 1
        except json.JSONDecodeError:
            pass
    out["aliases"] = len(session.exec(select(CompanyAlias.alias)).all())
    return out


_GENERIC_UNSAFE_TOKENS = {
    "unknown", "india", "labs", "lab", "tech", "technologies", "technology", "software",
    "solutions", "global", "group", "systems", "digital", "services", "careers",
    "hr", "it", "ai", "cloud", "data", "security", "network", "networks", "platform",
    "media", "studios", "studio", "ventures", "capital", "holdings", "corp", "inc",
    "llc", "ltd", "backend", "frontend", "fullstack", "engineering", "engineer",
    "developer", "software engineer", "sde", "mts", "product", "products", "analytics",
    "finance", "consulting", "staffing", "recruiting", "recruitment", "placement",
}


def record_detected_company(
    session: Session,
    company_name: str,
    detected_type: str,
    *,
    origin: str,
    reason: str = "",
    commit: bool = False,
) -> bool:
    """Safely persist a newly detected service / GCC / product company into SQLite companycatalogentry.

    Enforces canonicalization, generic-token guards, and conflict guards so auto-detection
    never poisons a verified GCC/Product entry as service (or vice versa).
    Returns True if a new row was inserted and runtime caches were refreshed.
    """
    from sqlalchemy.exc import IntegrityError
    from .company_intel import canonicalize_company_name

    norm_type = "service_hint" if detected_type == "service" else detected_type
    if norm_type not in {"service_hint", "gcc", "established_product"}:
        return False

    canon = canonicalize_company_name(company_name)
    if not canon or len(canon) < 3 or canon.isdigit() or canon in _GENERIC_UNSAFE_TOKENS:
        return False
    # Reject single short generic abbreviations (<=4 chars) from auto-learning as substring service hints
    if norm_type == "service_hint" and len(canon) <= 4 and origin.startswith("auto_"):
        return False

    existing_rows = session.exec(
        select(CompanyCatalogEntry).where(CompanyCatalogEntry.key == canon)
    ).all()
    existing_types = {r.entry_type for r in existing_rows}

    if norm_type in existing_types:
        return False
    # Conflict guards: never contradict an existing verified classification automatically
    if norm_type == "service_hint" and ({"gcc", "established_product"} & existing_types):
        return False
    if norm_type in {"gcc", "established_product"} and ({"service_hint", "gcc"} & existing_types):
        return False

    now = utcnow()
    try:
        with session.begin_nested():
            session.add(CompanyCatalogEntry(
                entry_type=norm_type,
                key=canon,
                value="",
                meta_json=json.dumps({"origin": origin, "reason": reason[:160]}, ensure_ascii=False),
                is_active=True,
                created_at=now,
                updated_at=now,
            ))
            session.flush()
    except IntegrityError:
        return False
    if commit:
        session.commit()
        refresh_company_catalog_cache(session)
    return True


def remove_user_watchlist_entry_if_unused(session: Session, company_name: str) -> bool:
    """Remove an auto-created user_watchlist catalog row when its Company is deleted/un-watchlisted."""
    from ..models import Company
    from .company_intel import canonicalize_company_name

    canon = canonicalize_company_name(company_name)
    if not canon:
        return False
    still_watchlisted = any(
        c.is_watchlisted and canonicalize_company_name(c.name) == canon
        for c in session.exec(select(Company)).all()
    )
    if still_watchlisted:
        return False
    removed = False
    for row in session.exec(
        select(CompanyCatalogEntry).where(
            CompanyCatalogEntry.entry_type == "established_product",
            CompanyCatalogEntry.key == canon,
        )
    ).all():
        try:
            meta = json.loads(row.meta_json or "{}")
        except json.JSONDecodeError:
            meta = {}
        if isinstance(meta, dict) and meta.get("origin") == "user_watchlist":
            session.delete(row)
            removed = True
    if removed:
        session.commit()
        refresh_company_catalog_cache(session)
    return removed
