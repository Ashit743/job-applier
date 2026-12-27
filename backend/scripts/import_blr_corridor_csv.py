"""Idempotent importer for the Bengaluru 329-company corridor audit CSV.

Default mode is --dry-run (preview only, zero DB/seed mutations).
Pass --verify-live to live-probe the 27 Direct ATS boards and 4 Eightfold portals.
Pass --apply to persist changes into both company_catalog_seed.json and SQLite DB.

Safety invariants:
- NEVER scrapes LinkedIn, Indeed, Naukri, Instahyre, Wellfound, or Cutshort.
- NEVER polls *.myworkdayjobs.com directly (only emits disabled SavedQuery X-Ray batches).
- NEVER overwrites existing curated catalog tiers or creates tier conflicts.
- NEVER deletes/deactivates jobs with status in ('applied', 'interviewing', 'interview', 'offer')
  or any Job with an Application row.
- Explicitly blocks known ATS slug traps (scaler/velocity/even/emagine on Ashby).
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
from sqlmodel import Session, create_engine, select

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.models import (  # noqa: E402
    Application,
    AppSetting,
    Company,
    CompanyAlias,
    CompanyCatalogEntry,
    Job,
    Profile,
    SavedQuery,
    utcnow,
)
from app.services.ats import compute_dedup_hash, strip_title_job_id  # noqa: E402
from app.services.ats_discovery import is_slug_plausible_for_company  # noqa: E402
from app.services.classifier import classify_company  # noqa: E402
from app.services.company_catalog import refresh_company_catalog_cache  # noqa: E402
from app.services.company_intel import (  # noqa: E402
    build_job_enrichment,
    canonicalize_company_name,
    compute_jd_fingerprint,
    infer_company_domain,
)
from app.services.scoring import _load_list, score_job  # noqa: E402

ORIGIN_TAG = "blr_corridor_audit_v6"
SEED_DEFAULT = BACKEND_DIR / "app" / "data" / "company_catalog_seed.json"
DB_DEFAULT = BACKEND_DIR / "data" / "job_applier.db"

EXPLICIT_ATS_TRAPS: set[tuple[str, str]] = {
    ("ashby", "scaler"),
    ("ashby", "velocity"),
    ("ashby", "even"),
    ("ashby", "emagine"),
    ("smartrecruiters", "pentoztechnology"),
    ("smartrecruiters", "altairengineeringinc"),
    ("smartrecruiters", "mckesson4"),
    ("smartrecruiters", "symphonyai"),
    ("smartrecruiters", "indegene"),
    ("smartrecruiters", "indegenelimited"),
    ("lever", "zeiss"),
    ("lever", "epifi"),
    ("lever", "payugpo"),
    ("lever", "linkedin"),
    ("greenhouse", "archer"),
    ("greenhouse", "fox"),
    ("greenhouse", "mcafee"),
    ("greenhouse", "porter"),
    ("ashby", "safe"),
    ("breezy", "google"),
    ("bamboohr", "zepto"),
    ("bamboohr", "salesforce"),
    ("bamboohr", "walmart"),
}

CORRIDOR_ALIASES: dict[str, str] = {
    "hotstar": "jiostar",
    "traceable ai": "harness",
    "appsforbharat": "firstprinciple appsforbharat",
}

PRIORITY_JSEARCH_COMPANIES: list[tuple[str, str]] = [
    ("D. E. Shaw", "D. E. Shaw Software Engineer Bengaluru"),
    ("Hasura", "Hasura Software Engineer Backend Bengaluru"),
    ("Cashfree", "Cashfree Software Engineer Backend Bengaluru"),
    ("Perfios", "Perfios Software Engineer Backend Bengaluru"),
    ("Fi Money", "Fi Money Software Engineer Backend Bengaluru"),
    ("Setu", "Setu Software Engineer Backend Bengaluru"),
    ("Rupeek", "Rupeek Software Engineer Backend Bengaluru"),
    ("Moneyview", "Moneyview Software Engineer Backend Bengaluru"),
    ("Stable Money", "Stable Money Software Engineer Backend Bengaluru"),
    ("Udaan", "Udaan Software Engineer Backend Bengaluru"),
    ("Rapido", "Rapido Software Engineer Backend Bengaluru"),
    ("Darwinbox", "Darwinbox Software Engineer Backend Bengaluru"),
    ("KreditBee", "KreditBee Software Engineer Backend Bengaluru"),
    ("Zerodha", "Zerodha Software Engineer Backend Bengaluru"),
    ("CoinSwitch", "CoinSwitch Software Engineer Backend Bengaluru"),
    ("ALLEN Digital", "ALLEN Digital Software Engineer Backend Bengaluru"),
    ("Open Financial", "Open Financial Software Engineer Backend Bengaluru"),
    ("GoTo/Gojek", "Gojek Software Engineer Backend Bengaluru"),
    ("PayU", "PayU Software Engineer Backend Bengaluru"),
    ("Pine Labs", "Pine Labs Software Engineer Backend Bengaluru"),
    ("Tally Solutions", "Tally Solutions Software Engineer Backend Bengaluru"),
    ("Oolka", "Oolka Software Engineer Backend Bengaluru"),
    ("Finnable", "Finnable Software Engineer Backend Bengaluru"),
    ("Ultrahuman", "Ultrahuman Software Engineer Backend Bengaluru"),
    ("IDrive", "IDrive Software Engineer Backend Bengaluru"),
    ("ExxonMobil", "ExxonMobil Software Engineer Bengaluru"),
    ("JLR", "JLR Software Engineer Bengaluru"),
    ("Caterpillar", "Caterpillar Software Engineer Bengaluru"),
    ("Swiss Re", "Swiss Re Software Engineer Bengaluru"),
    ("HSBC", "HSBC Software Engineer Bengaluru"),
    ("5C Network", "5C Network Software Engineer Backend Bengaluru"),
    ("Medi Assist", "Medi Assist Software Engineer Backend Bengaluru"),
    ("Docon", "Docon Software Engineer Backend Bengaluru"),
]

PROTECTED_STATUSES = {"applied", "interviewing", "interview", "offer", "assessment", "screening"}
PROBE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
    "Accept": "application/json, text/html;q=0.9",
}


def resolve_default_csv() -> Path:
    candidates = [
        PROJECT_ROOT / "blr_companies_329_final.csv",
        PROJECT_ROOT / "exports" / "blr_companies_329_final.csv",
        BACKEND_DIR / "data" / "imports" / "blr_companies_329_final.csv",
    ]
    for p in candidates:
        if p.exists():
            return p
    return candidates[0]


def _normalize_key(raw_key: str, fallback_name: str, extra_aliases: dict[str, str] | None = None) -> str:
    candidate = (raw_key or "").strip() or (fallback_name or "").strip()
    if extra_aliases:
        low = re.sub(r"\s+", " ", candidate).lower().strip()
        if low in extra_aliases:
            return extra_aliases[low]
    return canonicalize_company_name(candidate) or re.sub(r"\s+", " ", candidate.lower()).strip()


def _parse_stacks(stack_signals: str) -> list[str]:
    if not stack_signals or not stack_signals.strip():
        return []
    parts = [s.strip() for s in re.split(r"[,;/|]", stack_signals) if s.strip()]
    seen: set[str] = set()
    out: list[str] = []
    for p in parts:
        pl = p.lower()
        if pl not in seen and pl not in {"n/a", "none", "unknown", "tbd"}:
            seen.add(pl)
            out.append(p)
    return out[:12]


def _normalize_workday_host(slug_or_url: str) -> str:
    raw = (slug_or_url or "").strip()
    if not raw or "verify tenant" in raw.lower() or "myworkdayjobs.com" not in raw.lower():
        return ""
    raw = re.sub(r"^https?://", "", raw, flags=re.I).strip("/")
    return raw


def _guess_eightfold_domain(host: str) -> str:
    h = host.strip().lower().removeprefix("https://").removeprefix("http://").split("/", 1)[0]
    if h.startswith("jobs."):
        return h.removeprefix("jobs.")
    if h.endswith(".eightfold.ai"):
        prefix = h.removesuffix(".eightfold.ai")
        return f"{prefix}.com"
    return h


def _is_blr_location(text: str) -> bool:
    return bool(re.search(r"\b(?:bengaluru|bangalore|blr)\b", text or "", re.I))


def probe_direct_ats(
    client: httpx.Client,
    company_name: str,
    channel: str,
    slug: str,
) -> dict[str, Any]:
    """Live-probe greenhouse / ashby / smartrecruiters with strict company-name collision guard."""
    ats = "smartrecruiters" if channel == "smartrecruiters_verify_or_workday" else channel.strip().lower()
    slug_clean = (slug or "").strip()
    if (ats, slug_clean.lower()) in EXPLICIT_ATS_TRAPS:
        return {
            "company_name": company_name,
            "channel": ats,
            "slug": slug_clean,
            "http_status": 0,
            "returned_org": "",
            "total_jobs": 0,
            "blr_jobs": 0,
            "verified": False,
            "decision": "BLOCKED_TRAP",
            "reason": f"Explicit ATS trap guard matched ({ats}:{slug_clean})",
        }

    if ats == "greenhouse":
        url_meta = f"https://boards-api.greenhouse.io/v1/boards/{slug_clean}"
        url_jobs = f"https://boards-api.greenhouse.io/v1/boards/{slug_clean}/jobs"
        try:
            rm = client.get(url_meta, timeout=15.0)
            status = rm.status_code
            org = ""
            if status == 200:
                meta = rm.json()
                org = str(meta.get("name") or "").strip()
            else:
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "SKIP_HTTP",
                    "reason": f"HTTP {status}",
                }
            rj = client.get(url_jobs, timeout=18.0)
            jobs = rj.json().get("jobs", []) if rj.status_code == 200 else []
            blr = sum(1 for j in jobs if _is_blr_location((j.get("location") or {}).get("name") or ""))
            plausible = is_slug_plausible_for_company(company_name, slug_clean, org)
            return {
                "company_name": company_name,
                "channel": ats,
                "slug": slug_clean,
                "http_status": status,
                "returned_org": org,
                "total_jobs": len(jobs),
                "blr_jobs": blr,
                "verified": bool(plausible and isinstance(jobs, list)),
                "decision": "WATCHLIST" if plausible else "SKIP_COLLISION",
                "reason": "" if plausible else f"Org '{org}' failed collision guard for '{company_name}'",
            }
        except (httpx.HTTPError, ValueError) as exc:
            return {
                "company_name": company_name,
                "channel": ats,
                "slug": slug_clean,
                "http_status": 0,
                "returned_org": "",
                "total_jobs": 0,
                "blr_jobs": 0,
                "verified": False,
                "decision": "SKIP_ERROR",
                "reason": str(exc)[:120],
            }

    if ats == "ashby":
        url = f"https://api.ashbyhq.com/posting-api/job-board/{slug_clean}"
        try:
            r = client.get(url, timeout=15.0)
            status = r.status_code
            if status != 200:
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "SKIP_HTTP",
                    "reason": f"HTTP {status}",
                }
            data = r.json()
            jobs = data.get("jobs") if isinstance(data, dict) else None
            if not isinstance(jobs, list):
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "SKIP_JSON",
                    "reason": "Missing jobs list in Ashby response",
                }
            org = str(data.get("organizationName") or "").strip()
            if not org:
                try:
                    rh = client.get(f"https://jobs.ashbyhq.com/{slug_clean}", timeout=10.0)
                    if rh.status_code == 200:
                        m = re.search(r"<title>\s*(.*?)\s*(?:Jobs|Careers|\|)?\s*</title>", rh.text[:15000], re.I | re.S)
                        if m:
                            cand = re.sub(r"\s+", " ", m.group(1)).strip()
                            cand = re.sub(r"\s*(?:Jobs|Careers)\s*$", "", cand, flags=re.I).strip(" -|@")
                            if cand.lower() not in {"ashby", "jobs", "careers"}:
                                org = cand
                except httpx.HTTPError:
                    pass
            blr = 0
            for j in jobs:
                loc_parts = [str(j.get("location") or "")]
                for sec in (j.get("secondaryLocations") or []):
                    if isinstance(sec, dict):
                        loc_parts.append(str(sec.get("location") or ""))
                if _is_blr_location(" ".join(loc_parts)):
                    blr += 1
            plausible = is_slug_plausible_for_company(company_name, slug_clean, org)
            return {
                "company_name": company_name,
                "channel": ats,
                "slug": slug_clean,
                "http_status": status,
                "returned_org": org or f"(slug:{slug_clean})",
                "total_jobs": len(jobs),
                "blr_jobs": blr,
                "verified": bool(plausible),
                "decision": "WATCHLIST" if plausible else "SKIP_COLLISION",
                "reason": "" if plausible else f"Org '{org or slug_clean}' failed collision guard for '{company_name}'",
            }
        except (httpx.HTTPError, ValueError) as exc:
            return {
                "company_name": company_name,
                "channel": ats,
                "slug": slug_clean,
                "http_status": 0,
                "returned_org": "",
                "total_jobs": 0,
                "blr_jobs": 0,
                "verified": False,
                "decision": "SKIP_ERROR",
                "reason": str(exc)[:120],
            }

    if ats == "smartrecruiters":
        url = f"https://api.smartrecruiters.com/v1/companies/{slug_clean}/postings?offset=0&limit=100"
        try:
            r = client.get(url, timeout=18.0)
            status = r.status_code
            if status != 200:
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "SKIP_HTTP",
                    "reason": f"HTTP {status}",
                }
            payload = r.json()
            batch = payload.get("content") if isinstance(payload, dict) else None
            total = int(payload.get("totalFound") or 0) if isinstance(payload, dict) else 0
            if not isinstance(batch, list):
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "SKIP_JSON",
                    "reason": "Missing content list",
                }
            org = ""
            if batch:
                co_obj = batch[0].get("company") or {}
                org = str(co_obj.get("name") or "").strip()
            blr = 0
            in_cnt = 0
            tech_blr = 0
            for j in batch:
                loc = j.get("location") or {}
                loc_str = " ".join(str(loc.get(k) or "") for k in ("city", "region", "country", "fullLocation"))
                if re.search(r"\bin\b|\bindia\b", loc_str, re.I):
                    in_cnt += 1
                if _is_blr_location(loc_str):
                    blr += 1
                    title = str(j.get("name") or "")
                    if re.search(r"software|engineer|developer|architect|data|cloud|devops|sde|platform|backend|python|node|tech", title, re.I):
                        tech_blr += 1
            plausible = is_slug_plausible_for_company(company_name, slug_clean, org) if (org or total == 0) else False
            if not org and total == 0:
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "(empty)",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "FALLBACK_XRAY" if channel == "smartrecruiters_verify_or_workday" else "SKIP_EMPTY",
                    "reason": "0 postings returned",
                }
            if channel == "smartrecruiters_verify_or_workday" and (not plausible or (blr == 0 and tech_blr == 0)):
                return {
                    "company_name": company_name,
                    "channel": channel,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": org,
                    "total_jobs": total,
                    "blr_jobs": blr,
                    "verified": False,
                    "decision": "FALLBACK_XRAY",
                    "reason": f"total={total}, in_p1={in_cnt}, blr_p1={blr}, tech_blr_p1={tech_blr} — keeping catalog + Workday X-Ray fallback",
                }
            return {
                "company_name": company_name,
                "channel": channel,
                "slug": slug_clean,
                "http_status": status,
                "returned_org": org,
                "total_jobs": total,
                "blr_jobs": blr,
                "verified": bool(plausible),
                "decision": "WATCHLIST" if plausible else "SKIP_COLLISION",
                "reason": (f"in_p1={in_cnt}, blr_p1={blr}" if plausible else f"Org '{org}' failed collision guard for '{company_name}'"),
            }
        except (httpx.HTTPError, ValueError) as exc:
            return {
                "company_name": company_name,
                "channel": channel,
                "slug": slug_clean,
                "http_status": 0,
                "returned_org": "",
                "total_jobs": 0,
                "blr_jobs": 0,
                "verified": False,
                "decision": "SKIP_ERROR",
                "reason": str(exc)[:120],
            }

    if ats in {"lever", "lever_eu"}:
        hosts = (
            [f"https://api.eu.lever.co/v0/postings/{slug_clean}?mode=json"]
            if ats == "lever_eu"
            else [
                f"https://api.lever.co/v0/postings/{slug_clean}?mode=json",
                f"https://api.eu.lever.co/v0/postings/{slug_clean}?mode=json",
            ]
        )
        try:
            r = None
            for url in hosts:
                r = client.get(url, timeout=16.0)
                if r.status_code == 200:
                    break
            assert r is not None
            status = r.status_code
            if status != 200:
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "SKIP_HTTP",
                    "reason": f"HTTP {status}",
                }
            jobs = r.json()
            if not isinstance(jobs, list):
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "SKIP_JSON",
                    "reason": "Expected JSON list from Lever",
                }
            org = slug_clean
            blr = 0
            for j in jobs:
                cats = j.get("categories") or {}
                loc_str = " ".join(str(x) for x in [cats.get("location") or "", *(cats.get("allLocations") or [])])
                if _is_blr_location(loc_str):
                    blr += 1
            plausible = is_slug_plausible_for_company(company_name, slug_clean, org)
            return {
                "company_name": company_name,
                "channel": ats,
                "slug": slug_clean,
                "http_status": status,
                "returned_org": org,
                "total_jobs": len(jobs),
                "blr_jobs": blr,
                "verified": bool(plausible),
                "decision": "WATCHLIST" if plausible else "SKIP_COLLISION",
                "reason": "" if plausible else f"Slug '{slug_clean}' failed collision guard for '{company_name}'",
            }
        except (httpx.HTTPError, ValueError) as exc:
            return {
                "company_name": company_name,
                "channel": ats,
                "slug": slug_clean,
                "http_status": 0,
                "returned_org": "",
                "total_jobs": 0,
                "blr_jobs": 0,
                "verified": False,
                "decision": "SKIP_ERROR",
                "reason": str(exc)[:120],
            }

    if ats == "workable":
        url = f"https://apply.workable.com/api/v3/accounts/{slug_clean}/jobs"
        try:
            r = client.post(
                url,
                json={"query": "", "location": [], "department": [], "worktype": [], "remote": []},
                timeout=16.0,
            )
            status = r.status_code
            if status != 200:
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "SKIP_HTTP",
                    "reason": f"HTTP {status}",
                }
            data = r.json()
            jobs = data.get("results") if isinstance(data, dict) else None
            if not isinstance(jobs, list):
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "SKIP_JSON",
                    "reason": "Missing results list in Workable v3 response",
                }
            total = int(data.get("total") or len(jobs))
            blr = 0
            for j in jobs:
                loc = j.get("location") or {}
                loc_str = " ".join(str(loc.get(k) or "") for k in ("city", "region", "country")) if isinstance(loc, dict) else str(loc)
                if _is_blr_location(loc_str):
                    blr += 1
            plausible = is_slug_plausible_for_company(company_name, slug_clean, slug_clean)
            return {
                "company_name": company_name,
                "channel": ats,
                "slug": slug_clean,
                "http_status": status,
                "returned_org": slug_clean,
                "total_jobs": total,
                "blr_jobs": blr,
                "verified": bool(plausible),
                "decision": "WATCHLIST" if plausible else "SKIP_COLLISION",
                "reason": "" if plausible else f"Slug '{slug_clean}' failed collision guard for '{company_name}'",
            }
        except (httpx.HTTPError, ValueError) as exc:
            return {
                "company_name": company_name,
                "channel": ats,
                "slug": slug_clean,
                "http_status": 0,
                "returned_org": "",
                "total_jobs": 0,
                "blr_jobs": 0,
                "verified": False,
                "decision": "SKIP_ERROR",
                "reason": str(exc)[:120],
            }

    if ats == "recruitee":
        url = f"https://{slug_clean}.recruitee.com/api/offers/"
        try:
            r = client.get(url, timeout=16.0)
            status = r.status_code
            if status != 200:
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "SKIP_HTTP",
                    "reason": f"HTTP {status}",
                }
            data = r.json()
            offers = data.get("offers") if isinstance(data, dict) else None
            if not isinstance(offers, list):
                return {
                    "company_name": company_name,
                    "channel": ats,
                    "slug": slug_clean,
                    "http_status": status,
                    "returned_org": "",
                    "total_jobs": 0,
                    "blr_jobs": 0,
                    "verified": False,
                    "decision": "SKIP_JSON",
                    "reason": "Missing offers list in Recruitee response",
                }
            org = str(offers[0].get("company_name") or "").strip() if offers else slug_clean
            blr = sum(1 for j in offers if _is_blr_location(f"{j.get('location') or ''} {j.get('city') or ''}"))
            plausible = is_slug_plausible_for_company(company_name, slug_clean, org)
            return {
                "company_name": company_name,
                "channel": ats,
                "slug": slug_clean,
                "http_status": status,
                "returned_org": org,
                "total_jobs": len(offers),
                "blr_jobs": blr,
                "verified": bool(plausible),
                "decision": "WATCHLIST" if plausible else "SKIP_COLLISION",
                "reason": "" if plausible else f"Org '{org}' failed collision guard for '{company_name}'",
            }
        except (httpx.HTTPError, ValueError) as exc:
            return {
                "company_name": company_name,
                "channel": ats,
                "slug": slug_clean,
                "http_status": 0,
                "returned_org": "",
                "total_jobs": 0,
                "blr_jobs": 0,
                "verified": False,
                "decision": "SKIP_ERROR",
                "reason": str(exc)[:120],
            }

    return {
        "company_name": company_name,
        "channel": channel,
        "slug": slug_clean,
        "http_status": 0,
        "returned_org": "",
        "total_jobs": 0,
        "blr_jobs": 0,
        "verified": False,
        "decision": "SKIP_UNSUPPORTED",
        "reason": f"Unsupported ATS channel '{channel}'",
    }


def probe_eightfold(client: httpx.Client, company_name: str, host_raw: str) -> dict[str, Any]:
    parts = [p.strip() for p in (host_raw or "").split("|", 1)]
    host = parts[0].lower().removeprefix("https://").removeprefix("http://").split("/", 1)[0]
    domain_guess = parts[1].lower() if len(parts) > 1 and parts[1].strip() else _guess_eightfold_domain(host)
    url = f"https://{host}/api/pcsx/search"
    try:
        r = client.get(
            url,
            params={
                "domain": domain_guess,
                "query": "software engineer",
                "location": "Bengaluru, Karnataka, India",
                "start": 0,
                "num": 10,
            },
            timeout=16.0,
        )
        status = r.status_code
        if status == 429:
            return {
                "company_name": company_name,
                "channel": "eightfold_pcsx",
                "slug": f"{host} (domain={domain_guess})",
                "host": host,
                "domain": domain_guess,
                "http_status": 429,
                "returned_org": "",
                "total_jobs": 0,
                "blr_jobs": 0,
                "verified": False,
                "decision": "SKIP_429",
                "reason": f"Retry-After={r.headers.get('retry-after', '')}",
            }
        if status != 200:
            return {
                "company_name": company_name,
                "channel": "eightfold_pcsx",
                "slug": f"{host} (domain={domain_guess})",
                "host": host,
                "domain": domain_guess,
                "http_status": status,
                "returned_org": "",
                "total_jobs": 0,
                "blr_jobs": 0,
                "verified": False,
                "decision": "SKIP_HTTP",
                "reason": f"HTTP {status}",
            }
        body = r.json()
        data = body.get("data") if isinstance(body, dict) else None
        positions = data.get("positions") if isinstance(data, dict) else None
        if not isinstance(positions, list):
            return {
                "company_name": company_name,
                "channel": "eightfold_pcsx",
                "slug": f"{host} (domain={domain_guess})",
                "host": host,
                "domain": domain_guess,
                "http_status": status,
                "returned_org": "",
                "total_jobs": 0,
                "blr_jobs": 0,
                "verified": False,
                "decision": "SKIP_JSON",
                "reason": "Missing data.positions list",
            }
        count = int(data.get("count") or len(positions))
        blr = sum(
            1
            for p in positions
            if _is_blr_location(" ".join(str(x) for x in (p.get("standardizedLocations") or p.get("locations") or [])))
        )
        return {
            "company_name": company_name,
            "channel": "eightfold_pcsx",
            "slug": f"{host} (domain={domain_guess})",
            "host": host,
            "domain": domain_guess,
            "http_status": status,
            "returned_org": host,
            "total_jobs": count,
            "blr_jobs": blr,
            "verified": True,
            "decision": "ADD_PORTAL",
            "reason": f"positions_p1={len(positions)}, count={count}, blr_p1={blr}",
        }
    except (httpx.HTTPError, ValueError) as exc:
        return {
            "company_name": company_name,
            "channel": "eightfold_pcsx",
            "slug": f"{host} (domain={domain_guess})",
            "host": host,
            "domain": domain_guess,
            "http_status": 0,
            "returned_org": "",
            "total_jobs": 0,
            "blr_jobs": 0,
            "verified": False,
            "decision": "SKIP_ERROR",
            "reason": str(exc)[:120],
        }


def _load_seed(seed_path: Path) -> dict[str, Any]:
    if not seed_path.exists():
        return {"gcc": [], "established_product": [], "service_hint": [], "healthcare": [], "team_domain": {}, "aliases": {}, "profiles": {}}
    return json.loads(seed_path.read_text(encoding="utf-8"))


def _save_seed(seed_path: Path, seed: dict[str, Any]) -> None:
    for list_key in ("gcc", "established_product", "service_hint", "healthcare"):
        if isinstance(seed.get(list_key), list):
            seed[list_key] = sorted({str(x).strip().lower() for x in seed[list_key] if str(x).strip()})
    for dict_key in ("team_domain", "aliases", "profiles"):
        if isinstance(seed.get(dict_key), dict):
            seed[dict_key] = dict(sorted(seed[dict_key].items(), key=lambda kv: str(kv[0]).lower()))
    seed_path.write_text(json.dumps(seed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _extract_existing_xray_hosts(queries: list[SavedQuery]) -> set[str]:
    hosts: set[str] = set()
    for q in queries:
        if q.provider != "serpapi_workday":
            continue
        for m in re.findall(r"site:([^\s\)]+)", q.query or "", flags=re.I):
            hosts.add(m.strip().lower().split("/", 1)[0])
    return hosts


def _chunked(items: list[str], size: int) -> list[list[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _reclassify_and_rescore(session: Session, profile: Profile | None) -> dict[str, int]:
    """Reclassify & locally rescore active jobs with zero Gemini calls.

    Deactivates untouched 'discovered' jobs classified as 'service'.
    NEVER deletes or deactivates protected statuses or jobs with an Application row.
    """
    refresh_company_catalog_cache(session)
    companies_by_id = {c.id: c for c in session.exec(select(Company)).all() if c.id is not None}
    app_job_ids = set(session.exec(select(Application.job_id)).all())
    jobs = session.exec(select(Job).where(Job.is_active == True)).all()  # noqa: E712

    deactivated = 0
    rescored = 0
    tier_upgraded = 0

    for j in jobs:
        co = companies_by_id.get(j.company_id) if j.company_id else None
        prev_type = j.company_type
        ct, cr = classify_company(profile, company_name=j.company_name, jd_raw=j.jd_raw, watchlisted_company=co)
        j.company_type = ct
        j.company_type_reason = cr

        canon_co = canonicalize_company_name(j.company_name) or j.company_name
        clean_title = strip_title_job_id(j.title) or j.title
        j.dedup_hash = compute_dedup_hash(canon_co, clean_title, j.location or "")
        j.jd_fingerprint = compute_jd_fingerprint(canon_co, j.jd_raw or "")

        is_protected = (j.status in PROTECTED_STATUSES) or (j.id in app_job_ids)
        if ct == "service" and j.status == "discovered" and not is_protected:
            j.is_active = False
            deactivated += 1
            session.add(j)
            continue

        if prev_type == "early_or_unverified" and ct in {"gcc", "established_product"}:
            tier_upgraded += 1

        if not is_protected:
            try:
                existing_meta = json.loads(j.match_details_json or "{}")
            except json.JSONDecodeError:
                existing_meta = {}
            score, details = score_job(
                profile,
                company_name=j.company_name,
                title=j.title,
                location=j.location,
                work_mode=j.work_mode,
                jd_raw=j.jd_raw,
                salary_text=j.salary_text,
                date_posted=j.date_posted,
                primary_apply_kind=j.primary_apply_kind or "board",
                company_type=ct,
                existing_ai_verdict=existing_meta.get("ai_verdict"),
            )
            j.match_score = score
            j.match_details_json = json.dumps(details)
            rescored += 1

        try:
            prev_enr = json.loads(j.enrichment_json or "{}")
        except json.JSONDecodeError:
            prev_enr = {}
        try:
            cur_meta = json.loads(j.match_details_json or "{}")
        except json.JSONDecodeError:
            cur_meta = {}
        j.enrichment_json = json.dumps(
            build_job_enrichment(
                company_name=j.company_name,
                title=j.title,
                jd_raw=j.jd_raw,
                salary_text=j.salary_text,
                date_posted=j.date_posted,
                discovered_at=j.discovered_at,
                existing=prev_enr if isinstance(prev_enr, dict) else {},
                ai_verdict=cur_meta.get("ai_verdict"),
            )
        )
        session.add(j)

    session.commit()
    return {"deactivated_service": deactivated, "rescored_jobs": rescored, "tier_upgraded": tier_upgraded}


def run_import(
    *,
    csv_path: Path,
    db_path: Path,
    seed_path: Path,
    apply: bool = False,
    verify_live: bool = False,
    reclassify: bool = True,
    probe_client: httpx.Client | None = None,
    sleep_between_eightfold: bool = True,
) -> dict[str, Any]:
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    engine = create_engine(f"sqlite:///{db_path.resolve().as_posix()}", connect_args={"check_same_thread": False})
    seed = _load_seed(seed_path)
    seed_changed = False

    stats: dict[str, Any] = {
        "rows_total": len(rows),
        "mode": "apply" if apply else "dry_run",
        "inserted": 0,
        "updated": 0,
        "skipped_existing": 0,
        "conflicts": 0,
        "aliases_added": 0,
        "profile_blocked_added": 0,
        "watchlisted_added": 0,
        "watchlisted_skipped": 0,
        "xray_batches_added": 0,
        "xray_hosts_registered": 0,
        "jsearch_queries_added": 0,
        "seed_added": 0,
        "deactivated_service": 0,
        "rescored_jobs": 0,
        "tier_upgraded": 0,
        "conflict_details": [],
        "probe_results": [],
    }

    # --- Optional Live Verification (always runs BEFORE any DB/seed writes) ---
    verified_ats_keys: dict[tuple[str, str], dict[str, Any]] = {}
    verified_eightfold: list[dict[str, Any]] = []
    if verify_live:
        own_client = probe_client is None
        client = probe_client or httpx.Client(headers=PROBE_HEADERS, follow_redirects=True)
        try:
            for row in rows:
                if row["action"] == "TRACK_DIRECT_ATS":
                    res = probe_direct_ats(client, row["company_name"], row["ats_or_channel"], row["slug_or_url"])
                    res["row_canonical_key"] = row["canonical_key"]
                    stats["probe_results"].append(res)
                    if res["verified"]:
                        verified_ats_keys[(row["company_name"], row["slug_or_url"])] = res
            ef_rows = [r for r in rows if r["action"] == "TRACK_ENTERPRISE_PORTAL" and r["ats_or_channel"] == "eightfold_pcsx"]
            for i, row in enumerate(ef_rows):
                if i > 0 and sleep_between_eightfold:
                    time.sleep(random.uniform(2.0, 3.0))
                res = probe_eightfold(client, row["company_name"], row["slug_or_url"])
                stats["probe_results"].append(res)
                if res["verified"]:
                    verified_eightfold.append(res)
        finally:
            if own_client:
                client.close()

    now = utcnow()
    with Session(engine) as session:
        # Load existing aliases into cache so canonicalization is exact
        refresh_company_catalog_cache(session)
        existing_aliases = {a.alias.lower(): a.canonical.lower() for a in session.exec(select(CompanyAlias)).all()}
        merged_aliases = {**existing_aliases, **CORRIDOR_ALIASES}

        # 1. Upsert the 3 corridor aliases into DB + seed
        seed_aliases: dict[str, str] = dict(seed.get("aliases") or {})
        for alias, canonical in sorted(CORRIDOR_ALIASES.items()):
            al = alias.strip().lower()
            cn = canonical.strip().lower()
            if al not in existing_aliases:
                stats["aliases_added"] += 1
                stats["inserted"] += 1
                if apply:
                    session.add(CompanyAlias(alias=al, canonical=cn, updated_at=now))
                existing_aliases[al] = cn
            elif existing_aliases[al] != cn:
                stats["conflicts"] += 1
                stats["conflict_details"].append(f"alias '{al}': existing='{existing_aliases[al]}' vs csv='{cn}'")
            if al not in {k.lower() for k in seed_aliases}:
                seed_aliases[al] = cn
                seed_changed = True
                stats["seed_added"] += 1
        seed["aliases"] = seed_aliases

        # 2. Index existing catalog entries (by key)
        all_entries = session.exec(select(CompanyCatalogEntry)).all()
        entries_by_type_key: dict[tuple[str, str], CompanyCatalogEntry] = {
            (e.entry_type, e.key.lower()): e for e in all_entries
        }
        types_by_key: dict[str, set[str]] = {}
        for e in all_entries:
            if e.is_active and e.entry_type in {"gcc", "established_product", "service_hint"}:
                types_by_key.setdefault(e.key.lower(), set()).add(e.entry_type)

        seed_sets: dict[str, set[str]] = {
            k: {str(x).strip().lower() for x in (seed.get(k) or []) if str(x).strip()}
            for k in ("gcc", "established_product", "service_hint", "healthcare")
        }
        seed_profiles: dict[str, dict[str, Any]] = dict(seed.get("profiles") or {})

        # Helper to safely upsert catalog entry + seed without tier conflicts
        def _upsert_tier_entry(entry_type: str, key: str, row: dict[str, Any]) -> bool:
            nonlocal seed_changed
            kl = key.strip().lower()
            if not kl:
                return False
            existing_types = types_by_key.get(kl, set())
            # Also check seed sets for cross-tier conflicts
            if entry_type == "service_hint":
                if ({"gcc", "established_product"} & existing_types) or (kl in seed_sets["gcc"]) or (kl in seed_sets["established_product"]):
                    stats["conflicts"] += 1
                    stats["conflict_details"].append(f"tier_conflict service_hint '{kl}' ({row['company_name']}) already in {sorted(existing_types)}")
                    return False
            else:
                if ("service_hint" in existing_types) or (kl in seed_sets["service_hint"]):
                    stats["conflicts"] += 1
                    stats["conflict_details"].append(f"tier_conflict {entry_type} '{kl}' ({row['company_name']}) already in service_hint")
                    return False
                # Never overwrite an existing curated gcc <-> established_product classification
                other_tier = "established_product" if entry_type == "gcc" else "gcc"
                if other_tier in existing_types:
                    stats["skipped_existing"] += 1
                    return True

            if (entry_type, kl) in entries_by_type_key:
                stats["skipped_existing"] += 1
            else:
                meta = {
                    "origin": ORIGIN_TAG,
                    "corridor": row.get("corridor", ""),
                    "tech_park": row.get("tech_park", ""),
                    "action": row.get("action", ""),
                }
                obj = CompanyCatalogEntry(
                    entry_type=entry_type,
                    key=kl,
                    value="",
                    meta_json=json.dumps(meta, ensure_ascii=False),
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
                stats["inserted"] += 1
                types_by_key.setdefault(kl, set()).add(entry_type)
                entries_by_type_key[(entry_type, kl)] = obj
                if apply:
                    session.add(obj)

            if kl not in seed_sets[entry_type]:
                seed_sets[entry_type].add(kl)
                seed_changed = True
                stats["seed_added"] += 1
            return True

        def _upsert_healthcare(key: str, row: dict[str, Any]) -> None:
            nonlocal seed_changed
            kl = key.strip().lower()
            if not kl:
                return
            if ("healthcare", kl) in entries_by_type_key:
                stats["skipped_existing"] += 1
            else:
                obj = CompanyCatalogEntry(
                    entry_type="healthcare",
                    key=kl,
                    value="",
                    meta_json=json.dumps({"origin": ORIGIN_TAG, "company_name": row.get("company_name", "")}, ensure_ascii=False),
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
                stats["inserted"] += 1
                entries_by_type_key[("healthcare", kl)] = obj
                if apply:
                    session.add(obj)
            if kl not in seed_sets["healthcare"]:
                seed_sets["healthcare"].add(kl)
                seed_changed = True
                stats["seed_added"] += 1

        def _upsert_profile(key: str, row: dict[str, Any]) -> None:
            nonlocal seed_changed
            kl = key.strip().lower()
            if not kl:
                return
            comp_tier = (row.get("comp_tier_est") or "").strip()
            stacks = _parse_stacks(row.get("stack_signals") or "")
            new_meta: dict[str, Any] = {}
            if comp_tier and comp_tier not in {"n/a", "none", "unknown"}:
                new_meta["comp_tier"] = comp_tier
            if stacks:
                new_meta["stacks"] = stacks
            if not new_meta:
                return
            if ("profile", kl) in entries_by_type_key:
                stats["skipped_existing"] += 1
            else:
                db_meta = {
                    **new_meta,
                    "corridor": row.get("corridor", ""),
                    "tech_park": row.get("tech_park", ""),
                    "origin": ORIGIN_TAG,
                }
                obj = CompanyCatalogEntry(
                    entry_type="profile",
                    key=kl,
                    value="",
                    meta_json=json.dumps(db_meta, ensure_ascii=False),
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
                stats["inserted"] += 1
                entries_by_type_key[("profile", kl)] = obj
                if apply:
                    session.add(obj)
            if kl not in seed_profiles:
                seed_profiles[kl] = new_meta
                seed_changed = True
                stats["seed_added"] += 1

        # 3. Profile blocked_companies_json
        profile = session.get(Profile, 1)
        cur_blocked = _load_list(profile.blocked_companies_json) if profile else []
        cur_blocked_low = {b.strip().lower() for b in cur_blocked if b.strip()}
        blocked_to_add: list[str] = []

        # 4. Existing Company watchlist
        existing_companies = session.exec(select(Company)).all()
        co_by_ats_slug = {
            ((c.ats_type or "").lower(), (c.board_slug or "").lower()): c
            for c in existing_companies
            if c.board_slug
        }
        co_by_canon = {
            _normalize_key("", c.name, merged_aliases): c
            for c in existing_companies
            if c.name
        }

        # 5. Concrete Workday X-Ray hosts to batch (skipping already-covered hosts)
        existing_queries = session.exec(select(SavedQuery)).all()
        existing_wd_hosts = _extract_existing_xray_hosts(existing_queries)
        new_wd_hosts: list[str] = []
        seen_new_wd_hosts: set[str] = set()

        # Process all 329 CSV rows
        for row in rows:
            action = (row.get("action") or "").strip()
            cat = (row.get("category") or "").strip().lower()
            canon = _normalize_key(row.get("canonical_key") or "", row.get("company_name") or "", merged_aliases)

            if action == "BLOCK_SERVICE":
                ok = _upsert_tier_entry("service_hint", canon, row)
                if ok:
                    blk_label = canon
                    if blk_label not in cur_blocked_low:
                        cur_blocked_low.add(blk_label)
                        blocked_to_add.append(blk_label)
                continue

            if cat not in {"gcc", "established_product"}:
                stats["conflicts"] += 1
                stats["conflict_details"].append(f"unexpected category '{cat}' for '{row['company_name']}' ({action})")
                continue

            ok = _upsert_tier_entry(cat, canon, row)
            if not ok:
                continue
            _upsert_profile(canon, row)
            if (row.get("healthcare_badge") or "").strip().lower() == "yes":
                _upsert_healthcare(canon, row)

            if action == "TRACK_DIRECT_ATS":
                raw_ch = (row.get("ats_or_channel") or "").strip().lower()
                ats_type = "smartrecruiters" if raw_ch == "smartrecruiters_verify_or_workday" else raw_ch
                slug = (row.get("slug_or_url") or "").strip()
                cadence = "weekly" if (row.get("sync_cadence") or "").strip().lower() == "weekly" else "daily"

                if (ats_type, slug.lower()) in EXPLICIT_ATS_TRAPS:
                    stats["watchlisted_skipped"] += 1
                    continue

                should_watchlist = False
                if verify_live:
                    should_watchlist = (row["company_name"], row["slug_or_url"]) in verified_ats_keys
                else:
                    # Without --verify-live, never add unverified boards automatically
                    should_watchlist = False

                if not should_watchlist:
                    stats["watchlisted_skipped"] += 1
                    continue

                if (ats_type, slug.lower()) in co_by_ats_slug:
                    stats["skipped_existing"] += 1
                    continue
                existing_co = co_by_canon.get(canon)
                if existing_co is not None and existing_co.board_slug and existing_co.is_watchlisted:
                    stats["skipped_existing"] += 1
                    continue

                if existing_co is not None and not existing_co.board_slug:
                    stats["updated"] += 1
                    if apply:
                        existing_co.ats_type = ats_type
                        existing_co.board_slug = slug
                        existing_co.is_watchlisted = True
                        existing_co.sync_cadence = cadence
                        if not existing_co.domain_tag:
                            existing_co.domain_tag = infer_company_domain(existing_co.name, row.get("notes", ""))
                        session.add(existing_co)
                    co_by_ats_slug[(ats_type, slug.lower())] = existing_co
                else:
                    careers_url = {
                        "greenhouse": f"https://job-boards.greenhouse.io/{slug}",
                        "ashby": f"https://jobs.ashbyhq.com/{slug}",
                        "smartrecruiters": f"https://jobs.smartrecruiters.com/{slug}",
                        "lever": f"https://jobs.lever.co/{slug}",
                        "lever_eu": f"https://jobs.eu.lever.co/{slug}",
                        "workable": f"https://apply.workable.com/{slug}",
                        "recruitee": f"https://{slug}.recruitee.com",
                    }.get(ats_type, "")
                    note = f"[{ORIGIN_TAG}] {row.get('corridor', '')} · {row.get('tech_park', '')} · {row.get('notes', '')}"[:300]
                    new_co = Company(
                        name=row["company_name"].strip(),
                        ats_type=ats_type,
                        board_slug=slug,
                        careers_url=careers_url,
                        is_watchlisted=True,
                        sync_cadence=cadence,
                        domain_tag=infer_company_domain(row["company_name"], row.get("notes", "")),
                        notes=note,
                        created_at=now,
                    )
                    stats["watchlisted_added"] += 1
                    stats["inserted"] += 1
                    co_by_ats_slug[(ats_type, slug.lower())] = new_co
                    co_by_canon[canon] = new_co
                    if apply:
                        session.add(new_co)

            elif action == "TRACK_XRAY_OR_JSEARCH" and (row.get("ats_or_channel") or "").strip().lower() == "workday_xray":
                wd_target = _normalize_workday_host(row.get("slug_or_url") or "")
                if not wd_target:
                    continue
                host_only = wd_target.split("/", 1)[0].lower()
                if host_only in existing_wd_hosts or host_only in seen_new_wd_hosts:
                    stats["skipped_existing"] += 1
                    continue
                seen_new_wd_hosts.add(host_only)
                new_wd_hosts.append(wd_target)

        # Persist blocked_companies_json additions
        if blocked_to_add:
            stats["profile_blocked_added"] = len(blocked_to_add)
            stats["updated"] += 1
            if apply and profile is not None:
                profile.blocked_companies_json = json.dumps(sorted(set(cur_blocked) | set(blocked_to_add)), ensure_ascii=False)
                profile.updated_at = now
                session.add(profile)

        # Persist disabled Workday X-Ray batches (5 tenants per query, keeping SerpApi quota untouched!)
        stats["xray_hosts_registered"] = len(new_wd_hosts)
        existing_query_texts = {q.query.strip().lower() for q in existing_queries}
        for batch in _chunked(new_wd_hosts, 5):
            sites = " OR ".join(f"site:{t}" for t in batch)
            q_text = (
                f'({sites}) ("Bengaluru" OR "Bangalore") '
                f'("Software Engineer" OR "Backend" OR "Node" OR "TypeScript" OR "Python") '
                f'-principal -staff -intern -manager -"10+" -"12+"'
            )
            if q_text.strip().lower() in existing_query_texts:
                stats["skipped_existing"] += 1
                continue
            stats["xray_batches_added"] += 1
            stats["inserted"] += 1
            existing_query_texts.add(q_text.strip().lower())
            if apply:
                session.add(SavedQuery(
                    provider="serpapi_workday",
                    query=q_text,
                    location="Bengaluru, India",
                    max_age_days=14,
                    enabled=False,
                    created_at=now,
                ))

        # Update stored personal_config_v1 if present (if absent, code defaults supply them!)
        pc_row = session.get(AppSetting, "personal_config_v1")
        if pc_row is not None:
            pc_data = json.loads(pc_row.value_json or "{}")
            existing_jq = list(pc_data.get("jsearch_target_company_queries") or [])
            existing_jq_low = {x.strip().lower() for x in existing_jq}
            added_jq = []
            for _label, q_str in PRIORITY_JSEARCH_COMPANIES:
                if q_str.strip().lower() not in existing_jq_low:
                    existing_jq.append(q_str)
                    existing_jq_low.add(q_str.strip().lower())
                    added_jq.append(q_str)
            if added_jq:
                stats["jsearch_queries_added"] = len(added_jq)
                stats["updated"] += 1
                if apply:
                    pc_data["jsearch_target_company_queries"] = existing_jq
                    pc_row.value_json = json.dumps(pc_data, ensure_ascii=False)
                    pc_row.updated_at = now
                    session.add(pc_row)

        if apply:
            session.commit()
            if reclassify:
                rc = _reclassify_and_rescore(session, profile)
                stats.update(rc)

    # Write seed JSON cleanly
    if apply and seed_changed:
        for k in ("gcc", "established_product", "service_hint", "healthcare"):
            seed[k] = sorted(seed_sets[k])
        seed["profiles"] = seed_profiles
        _save_seed(seed_path, seed)

    return stats


def _print_probe_table(results: list[dict[str, Any]]) -> None:
    if not results:
        return
    print("\n=== LIVE VERIFICATION TABLE (Direct ATS + Eightfold Portals) ===")
    print(f"{'Company':<34} | {'Channel':<32} | {'Slug/Host':<38} | {'HTTP':<4} | {'Returned Org':<26} | {'BLR/Tot':<9} | Decision")
    print("-" * 172)
    for r in results:
        org = (r.get("returned_org") or "")[:26]
        slug = (r.get("slug") or "")[:38]
        bt = f"{r.get('blr_jobs', 0)}/{r.get('total_jobs', 0)}"
        reason = f" ({r['reason']})" if r.get("reason") else ""
        print(f"{r['company_name'][:34]:<34} | {r['channel'][:32]:<32} | {slug:<38} | {r['http_status']:<4} | {org:<26} | {bt:<9} | {r['decision']}{reason}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Idempotent importer for blr_companies_329_final.csv")
    parser.add_argument("--csv", type=Path, default=resolve_default_csv(), help="Path to blr_companies_329_final.csv")
    parser.add_argument("--db", type=Path, default=DB_DEFAULT, help="Path to SQLite DB")
    parser.add_argument("--seed", type=Path, default=SEED_DEFAULT, help="Path to company_catalog_seed.json")
    parser.add_argument("--apply", action="store_true", help="Apply changes to seed JSON and SQLite DB")
    parser.add_argument("--dry-run", action="store_true", help="Preview only (default when --apply is omitted)")
    parser.add_argument("--verify-live", action="store_true", help="Live-verify Direct ATS & Eightfold portals first")
    parser.add_argument("--no-reclassify", action="store_true", help="Skip local reclassification/rescoring on --apply")
    args = parser.parse_args()

    do_apply = bool(args.apply)
    if args.dry_run:
        do_apply = False

    if not args.csv.exists():
        print(f"ERROR: CSV file not found: {args.csv}", file=sys.stderr)
        return 1

    res = run_import(
        csv_path=args.csv,
        db_path=args.db,
        seed_path=args.seed,
        apply=do_apply,
        verify_live=args.verify_live,
        reclassify=not args.no_reclassify,
    )
    _print_probe_table(res.get("probe_results") or [])
    summary = {k: v for k, v in res.items() if k not in {"probe_results", "conflict_details"}}
    print("\n=== IMPORT SUMMARY ===")
    print(json.dumps(summary, indent=2))
    if res.get("conflict_details"):
        print("\n=== CONFLICTS / SKIPPED ===")
        for line in res["conflict_details"]:
            print("  -", line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
