"""Idempotent audit remediation & DB hygiene script for RoleSignal (2026-12-31).

STRICTLY DRY-RUN BY DEFAULT (opens SQLite read-only with PRAGMA query_only=ON).
Pass --apply to mutate a database (creates a rolling backup first unless --no-backup).
Never prints secrets or PII (counts, sanitized IDs, company names, and statuses only).

Usage:
  python backend/scripts/repair_audit_20261231.py
  python backend/scripts/repair_audit_20261231.py --db-path path/to/copy.db --apply --restore-profile --rescope-xray --rescore
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.alert_parser import _is_invalid_company_name  # noqa: E402
from app.services.company_intel import (  # noqa: E402
    _TRACKED_STATUSES,
    build_job_enrichment,
    canonicalize_company_name,
    parse_salary_range,
)
from app.services.scoring import evaluate_location_match  # noqa: E402

FIXTURE_SITEMAP_KEY = "https://jobs.example-enterprise.test/sitemap.xml"

VERIFIED_NEW_SERVICE_HINTS: tuple[str, ...] = (
    "10decoders",
    "collegekampus",
    "cyberproof",
    "joinstartup",
    "kansal corporate solutions",
    "radome technologies and services pvt ltd",
    "sourcebae",
    "sri krishna education trust",
    "talent to opportunity",
)

CHANNEL_PREFIX_RE = re.compile(r"^\s*\[Channel:\s*([^\]]+)\]\s*", re.I)

RESTORE_PROFILE_VALUES: dict[str, Any] = {
    "years_experience": 4.0,
    "salary_min": 2500000,
    "salary_currency": "INR",
    "notice_period": "",
    "preferred_locations_json": json.dumps(["Bengaluru"]),
    "target_roles_json": json.dumps([
        "Software Engineer II",
        "SDE II",
        "SDE 2",
        "Backend Engineer",
        "Full Stack Engineer",
    ]),
    "skills_json": json.dumps([
        "Node.js",
        "TypeScript",
        "JavaScript",
        "Fastify",
        "Express",
        "DynamoDB",
        "Redis",
        "PostgreSQL",
        "Python",
        "REST API",
        "Microservices",
        "AWS",
        "Docker",
        "Kubernetes",
    ]),
    "work_modes_json": json.dumps(["remote", "hybrid"]),
}

# Clean 8 non-overlapping Workday/GCC X-Ray batches (excludes free EP: Amazon, JPMC,
# Microsoft, Adobe, Cisco, NVIDIA, PayPal, Oracle, Honeywell, Mastercard, HPE, Philips, Intuit, Optum, Takeda, AstraZeneca).
CLEAN_XRAY_BATCHES: tuple[str, ...] = (
    '(site:visa.wd5.myworkdayjobs.com OR site:postman.wd108.myworkdayjobs.com OR site:thomsonreuters.wd5.myworkdayjobs.com OR site:lseg.wd3.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "Node" OR "TypeScript" OR "Python" OR "SDE") -principal -staff -intern -manager -"10+" -"12+"',
    '(site:walmart.wd5.myworkdayjobs.com OR site:salesforce.wd12.myworkdayjobs.com OR site:servicenow.wd1.myworkdayjobs.com OR site:target.wd5.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "Node" OR "TypeScript" OR "Python" OR "SDE") -DFT -hardware -silicon -principal -staff -intern -manager -"10+" -"12+"',
    '(site:browserstack.wd3.myworkdayjobs.com OR site:elevancehealth.wd1.myworkdayjobs.com/carelonglobal_in OR site:mckesson.wd3.myworkdayjobs.com OR site:firstam.wd1.myworkdayjobs.com OR site:allstate.wd5.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "Node" OR "TypeScript" OR "Python") -principal -staff -intern -manager -"10+" -"12+"',
    '(site:crowdstrike.wd5.myworkdayjobs.com OR site:expedia.wd108.myworkdayjobs.com OR site:nike.wd1.myworkdayjobs.com OR site:sprinklr.wd1.myworkdayjobs.com OR site:genesys.wd1.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "Node" OR "TypeScript" OR "Python") -principal -staff -intern -manager -"10+" -"12+"',
    '(site:higher.gs.com OR site:motorolasolutions.com OR site:ibm.com/careers OR site:akamai.com/careers OR site:jobs.bt.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "SDE" OR "Full Stack") -principal -staff -intern -manager',
    '(site:jobs.apple.com OR site:careers.google.com OR site:google.com/about/careers OR site:aboutwayfair.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "SDE" OR "Backend" OR "Full Stack" OR "Node" OR "Python") -DFT -hardware -silicon -principal -staff -intern -manager',
    '(site:guidewire.wd5.myworkdayjobs.com OR site:clearwateranalytics.wd1.myworkdayjobs.com OR site:csgi.wd5.myworkdayjobs.com OR site:manh.wd5.myworkdayjobs.com OR site:amadeus.wd502.myworkdayjobs.com OR site:zeissgroup.wd3.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "Node" OR "TypeScript" OR "Python") -principal -staff -intern -manager -"10+" -"12+"',
    '(site:spgi.wd5.myworkdayjobs.com OR site:fico.wd1.myworkdayjobs.com OR site:fis.wd5.myworkdayjobs.com OR site:redhat.wd5.myworkdayjobs.com OR site:circle.wd1.myworkdayjobs.com OR site:ringcentral.wd1.myworkdayjobs.com) ("Bengaluru" OR "Bangalore") ("Software Engineer" OR "Backend" OR "Node" OR "TypeScript" OR "Python") -principal -staff -intern -manager -"10+" -"12+"',
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _table_exists(con: sqlite3.Connection, table: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    return row is not None


def _table_cols(con: sqlite3.Connection, table: str) -> set[str]:
    if not _table_exists(con, table):
        return set()
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})").fetchall()}


def _open_ro(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")
    return con


def _open_rw(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path.resolve()), timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


def _make_backup(db_path: Path, keep: int = 5) -> Path | None:
    backup_dir = db_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dest = backup_dir / f"{db_path.stem}_repair_{ts}.db"
    src = sqlite3.connect(str(db_path), timeout=15)
    dst = sqlite3.connect(str(dest), timeout=15)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    # Keep rolling backups cleanly (never leave sidecars)
    backups = sorted(backup_dir.glob(f"{db_path.stem}_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[max(1, keep) :]:
        for t in (old, Path(f"{old}-wal"), Path(f"{old}-shm")):
            if t.exists():
                t.unlink()
    return dest


def _find_orphan_backup_sidecars(db_path: Path) -> list[Path]:
    backup_dir = db_path.parent / "backups"
    if not backup_dir.is_dir():
        return []
    orphans: list[Path] = []
    for sidecar in sorted(list(backup_dir.glob("*.db-wal")) + list(backup_dir.glob("*.db-shm"))):
        parent_db = backup_dir / sidecar.name.rsplit("-", 1)[0]
        if not parent_db.exists():
            orphans.append(sidecar)
    return orphans


def _ensure_schema_migrations(con: sqlite3.Connection) -> list[str]:
    applied: list[str] = []
    app_cols = _table_cols(con, "application")
    if app_cols and "channel" not in app_cols:
        con.execute("ALTER TABLE application ADD COLUMN channel TEXT DEFAULT ''")
        applied.append("application.channel")
    raw_cols = _table_cols(con, "rawingestionevent")
    if raw_cols and "match_snippet" not in raw_cols:
        con.execute("ALTER TABLE rawingestionevent ADD COLUMN match_snippet TEXT DEFAULT ''")
        applied.append("rawingestionevent.match_snippet")
    idx_stmts = [
        ("idx_application_job_id", "CREATE INDEX IF NOT EXISTS idx_application_job_id ON application(job_id)"),
        ("idx_application_resume_variant_id", "CREATE INDEX IF NOT EXISTS idx_application_resume_variant_id ON application(resume_variant_id)"),
        ("idx_syncrun_status_started", "CREATE INDEX IF NOT EXISTS idx_syncrun_status_started ON syncrun(status, started_at)"),
        ("idx_syncrun_company_id", "CREATE INDEX IF NOT EXISTS idx_syncrun_company_id ON syncrun(company_id)"),
        ("idx_outbox_status_created", "CREATE INDEX IF NOT EXISTS idx_outbox_status_created ON outbox_events(status, created_at)"),
        ("idx_processed_at", "CREATE INDEX IF NOT EXISTS idx_processed_at ON processed_events(processed_at)"),
    ]
    for name, stmt in idx_stmts:
        table = stmt.split(" ON ", 1)[1].split("(", 1)[0].strip()
        if _table_exists(con, table):
            con.execute(stmt)
            applied.append(f"index:{name}")
    return applied


def _load_catalog_aliases(con: sqlite3.Connection) -> None:
    if not _table_exists(con, "companyalias") or not _table_exists(con, "companycatalogentry"):
        return
    from app.services.classifier import set_classifier_catalog
    from app.services.company_intel import set_company_intel_catalog

    gcc: list[str] = []
    prod: list[str] = []
    sh: list[str] = []
    hc: list[str] = []
    td: dict[str, str] = {}
    profs: dict[str, dict[str, Any]] = {}
    for row in con.execute("SELECT entry_type, key, value, meta_json FROM companycatalogentry WHERE is_active = 1"):
        et, k, v, mj = row["entry_type"], (row["key"] or "").strip().lower(), (row["value"] or "").strip(), row["meta_json"]
        if not k:
            continue
        if et == "gcc":
            gcc.append(k)
        elif et == "established_product":
            prod.append(k)
        elif et == "service_hint":
            sh.append(k)
        elif et == "healthcare":
            hc.append(k)
        elif et == "team_domain" and v:
            td[k] = v
        elif et == "profile":
            try:
                parsed = json.loads(mj or "{}")
                if isinstance(parsed, dict):
                    profs[k] = parsed
            except json.JSONDecodeError:
                pass
    aliases = {
        (r["alias"] or "").strip().lower(): (r["canonical"] or "").strip().lower()
        for r in con.execute("SELECT alias, canonical FROM companyalias")
        if (r["alias"] or "").strip() and (r["canonical"] or "").strip()
    }
    set_classifier_catalog(gcc=sorted(set(gcc)), established_product=sorted(set(prod)), service_hints=sorted(set(sh)))
    set_company_intel_catalog(healthcare_names=sorted(set(hc)), team_domains=td, aliases=aliases, profiles=profs)


def run_repair(
    db_path: Path,
    *,
    apply: bool = False,
    restore_profile: bool = False,
    rescope_xray: bool = False,
    rescore: bool = False,
    no_backup: bool = False,
) -> dict[str, Any]:
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")

    mode = "APPLY" if apply else "DRY-RUN"
    summary: dict[str, Any] = {"mode": mode, "db_path": str(db_path)}

    backup_path: Path | None = None
    if apply and not no_backup:
        backup_path = _make_backup(db_path)
    summary["backup_created"] = str(backup_path) if backup_path else None

    con = _open_rw(db_path) if apply else _open_ro(db_path)
    try:
        if apply:
            summary["schema_migrations"] = _ensure_schema_migrations(con)
        _load_catalog_aliases(con)

        # 1. Seed missing verified service_hint catalog entries (idempotent, conflict-safe)
        service_hints_added: list[str] = []
        if _table_exists(con, "companycatalogentry"):
            now_iso = _utc_now_iso()
            for hint in VERIFIED_NEW_SERVICE_HINTS:
                existing_types = {
                    r["entry_type"]
                    for r in con.execute("SELECT entry_type FROM companycatalogentry WHERE lower(key)=?", (hint,))
                }
                if "service_hint" in existing_types or ({"gcc", "established_product"} & existing_types):
                    continue
                service_hints_added.append(hint)
                if apply:
                    con.execute(
                        "INSERT INTO companycatalogentry (entry_type, key, value, meta_json, is_active, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, 1, ?, ?)",
                        ("service_hint", hint, "", json.dumps({"origin": "audit_20261231"}), now_iso, now_iso),
                    )
        summary["service_hints_added"] = service_hints_added

        # 2. Restore profile id=1 (only when --restore-profile is explicitly passed)
        profile_action: dict[str, Any] = {"requested": restore_profile, "updated": False}
        if restore_profile and _table_exists(con, "profile"):
            all_sh = sorted({
                (r["key"] or "").strip().lower()
                for r in con.execute("SELECT key FROM companycatalogentry WHERE entry_type='service_hint' AND is_active=1")
                if (r["key"] or "").strip()
            })
            if not apply:
                all_sh = sorted(set(all_sh) | set(service_hints_added))
            profile_action["blocked_companies_count"] = len(all_sh)
            prof_row = con.execute("SELECT id FROM profile WHERE id=1").fetchone()
            profile_action["profile_exists"] = prof_row is not None
            if prof_row is not None and apply:
                con.execute(
                    """
                    UPDATE profile
                       SET years_experience = ?,
                           salary_min = ?,
                           salary_currency = ?,
                           notice_period = ?,
                           preferred_locations_json = ?,
                           target_roles_json = ?,
                           skills_json = ?,
                           work_modes_json = ?,
                           blocked_companies_json = ?,
                           updated_at = ?
                     WHERE id = 1
                    """,
                    (
                        RESTORE_PROFILE_VALUES["years_experience"],
                        RESTORE_PROFILE_VALUES["salary_min"],
                        RESTORE_PROFILE_VALUES["salary_currency"],
                        RESTORE_PROFILE_VALUES["notice_period"],
                        RESTORE_PROFILE_VALUES["preferred_locations_json"],
                        RESTORE_PROFILE_VALUES["target_roles_json"],
                        RESTORE_PROFILE_VALUES["skills_json"],
                        RESTORE_PROFILE_VALUES["work_modes_json"],
                        json.dumps(all_sh),
                        _utc_now_iso(),
                    ),
                )
                profile_action["updated"] = True
        summary["profile_restore"] = profile_action

        # 3. Remove test-fixture sitemap cache entry
        sitemap_removed = False
        if _table_exists(con, "appsetting"):
            row = con.execute("SELECT value_json FROM appsetting WHERE key='enterprise_sitemap_cache'").fetchone()
            if row:
                try:
                    cache = json.loads(row["value_json"] or "{}")
                except json.JSONDecodeError:
                    cache = {}
                if isinstance(cache, dict) and FIXTURE_SITEMAP_KEY in cache:
                    sitemap_removed = True
                    if apply:
                        cache.pop(FIXTURE_SITEMAP_KEY, None)
                        con.execute(
                            "UPDATE appsetting SET value_json=?, updated_at=? WHERE key='enterprise_sitemap_cache'",
                            (json.dumps(cache), _utc_now_iso()),
                        )
        summary["fixture_sitemap_removed"] = sitemap_removed

        # 4. Delete orphan timelineevent rows
        orphan_timeline_ids: list[int] = []
        if _table_exists(con, "timelineevent") and _table_exists(con, "job"):
            orphan_timeline_ids = [
                int(r["id"])
                for r in con.execute("SELECT id FROM timelineevent WHERE job_id NOT IN (SELECT id FROM job)")
            ]
            if apply and orphan_timeline_ids:
                con.execute("DELETE FROM timelineevent WHERE job_id NOT IN (SELECT id FROM job)")
        summary["orphan_timeline_deleted"] = len(orphan_timeline_ids)
        summary["orphan_timeline_ids"] = orphan_timeline_ids[:50]

        # 5. Deduplicate exact (job_id, source_name, source_url) rows in jobsource
        dup_jobsource_deleted = 0
        if _table_exists(con, "jobsource"):
            dup_groups = con.execute(
                "SELECT job_id, source_name, source_url, COUNT(*) AS cnt FROM jobsource "
                "GROUP BY job_id, source_name, source_url HAVING COUNT(*) > 1"
            ).fetchall()
            for g in dup_groups:
                rows = con.execute(
                    "SELECT id, seen_at FROM jobsource WHERE job_id=? AND source_name=? AND source_url=? ORDER BY id",
                    (g["job_id"], g["source_name"], g["source_url"]),
                ).fetchall()
                keeper = rows[0]
                losers = [int(r["id"]) for r in rows[1:]]
                max_seen = max((str(r["seen_at"] or "") for r in rows), default="")
                dup_jobsource_deleted += len(losers)
                if apply and losers:
                    if max_seen:
                        con.execute("UPDATE jobsource SET seen_at=? WHERE id=?", (max_seen, keeper["id"]))
                    placeholders = ",".join("?" for _ in losers)
                    con.execute(f"DELETE FROM jobsource WHERE id IN ({placeholders})", losers)
        summary["dup_jobsource_deleted"] = dup_jobsource_deleted

        # 6. Merge exact dedup_hash duplicate clusters
        merged_clusters: list[dict[str, Any]] = []
        if _table_exists(con, "job"):
            app_job_ids: set[int] = set()
            if _table_exists(con, "application"):
                app_job_ids = {int(r["job_id"]) for r in con.execute("SELECT job_id FROM application")}
            hash_groups = con.execute(
                "SELECT dedup_hash, COUNT(*) AS cnt FROM job WHERE dedup_hash != '' "
                "GROUP BY dedup_hash HAVING COUNT(*) > 1"
            ).fetchall()
            for g in hash_groups:
                members = con.execute(
                    "SELECT id, company_id, company_name, title, status, is_active, jd_raw, date_posted, salary_text "
                    "FROM job WHERE dedup_hash=? ORDER BY id",
                    (g["dedup_hash"],),
                ).fetchall()

                def _keep_key(r: sqlite3.Row) -> tuple[int, int, int, int, int]:
                    jid = int(r["id"])
                    has_app = 1 if jid in app_job_ids else 0
                    tracked = 1 if (str(r["status"] or "").lower() in _TRACKED_STATUSES) else 0
                    active = 1 if r["is_active"] else 0
                    jd_len = len(str(r["jd_raw"] or "").strip())
                    return (-has_app, -tracked, -active, -jd_len, jid)

                ordered = sorted(members, key=_keep_key)
                keeper = ordered[0]
                keeper_id = int(keeper["id"])
                losers = ordered[1:]
                merged_clusters.append({
                    "dedup_hash": g["dedup_hash"],
                    "keeper_id": keeper_id,
                    "keeper_company": keeper["company_name"],
                    "loser_ids": [int(x["id"]) for x in losers],
                })
                if apply:
                    best_jd = str(keeper["jd_raw"] or "")
                    best_co_id = keeper["company_id"]
                    best_date = keeper["date_posted"]
                    best_sal = str(keeper["salary_text"] or "")
                    for lr in losers:
                        lid = int(lr["id"])
                        if len(str(lr["jd_raw"] or "").strip()) > len(best_jd.strip()):
                            best_jd = str(lr["jd_raw"])
                        if best_co_id is None and lr["company_id"] is not None:
                            best_co_id = lr["company_id"]
                        if not best_date and lr["date_posted"]:
                            best_date = lr["date_posted"]
                        if not best_sal and lr["salary_text"]:
                            best_sal = str(lr["salary_text"])
                        if _table_exists(con, "jobsource"):
                            for src in con.execute("SELECT id, source_name, source_url, external_id, seen_at, sub_source FROM jobsource WHERE job_id=?", (lid,)).fetchall():
                                exists_k = con.execute(
                                    "SELECT id FROM jobsource WHERE job_id=? AND source_name=? AND source_url=?",
                                    (keeper_id, src["source_name"], src["source_url"]),
                                ).fetchone()
                                if exists_k:
                                    con.execute("DELETE FROM jobsource WHERE id=?", (src["id"],))
                                else:
                                    con.execute("UPDATE jobsource SET job_id=? WHERE id=?", (keeper_id, src["id"]))
                        if _table_exists(con, "timelineevent"):
                            con.execute("UPDATE timelineevent SET job_id=? WHERE job_id=?", (keeper_id, lid))
                        if _table_exists(con, "contact"):
                            con.execute("UPDATE contact SET job_id=? WHERE job_id=?", (keeper_id, lid))
                        if _table_exists(con, "application") and lid in app_job_ids and keeper_id not in app_job_ids:
                            con.execute("UPDATE application SET job_id=? WHERE job_id=?", (keeper_id, lid))
                            app_job_ids.add(keeper_id)
                            app_job_ids.discard(lid)
                        con.execute("DELETE FROM job WHERE id=?", (lid,))
                    con.execute(
                        "UPDATE job SET jd_raw=?, company_id=?, date_posted=?, salary_text=?, updated_at=? WHERE id=?",
                        (best_jd, best_co_id, best_date, best_sal, _utc_now_iso(), keeper_id),
                    )
        summary["dedup_hash_merges"] = len(merged_clusters)
        summary["dedup_hash_clusters"] = merged_clusters

        # 7. Backfill job.company_id matching company canonically
        company_id_backfilled = 0
        if _table_exists(con, "job") and _table_exists(con, "company"):
            co_rows = con.execute(
                "SELECT id, name, is_watchlisted FROM company ORDER BY CASE WHEN is_watchlisted=1 THEN 0 ELSE 1 END, id"
            ).fetchall()
            co_by_canon: dict[str, int] = {}
            for c in co_rows:
                ck = canonicalize_company_name(c["name"])
                if ck and ck not in co_by_canon:
                    co_by_canon[ck] = int(c["id"])
            for j in con.execute("SELECT id, company_name FROM job WHERE company_id IS NULL").fetchall():
                ck = canonicalize_company_name(j["company_name"])
                cid = co_by_canon.get(ck) if ck else None
                if cid is not None:
                    company_id_backfilled += 1
                    if apply:
                        con.execute("UPDATE job SET company_id=? WHERE id=?", (cid, j["id"]))
        summary["company_id_backfilled"] = company_id_backfilled

        # 8. Fix enrichment_json.date_source ('none' -> 'api') where date_posted IS NOT NULL
        date_source_fixed = 0
        if _table_exists(con, "job"):
            for j in con.execute("SELECT id, enrichment_json FROM job WHERE date_posted IS NOT NULL").fetchall():
                try:
                    enr = json.loads(j["enrichment_json"] or "{}")
                except json.JSONDecodeError:
                    continue
                if isinstance(enr, dict) and enr.get("date_source") == "none":
                    date_source_fixed += 1
                    if apply:
                        enr["date_source"] = "api"
                        con.execute("UPDATE job SET enrichment_json=? WHERE id=?", (json.dumps(enr), j["id"]))
        summary["date_source_fixed"] = date_source_fixed

        # 9. Parse salary_min / salary_max / salary_currency from salary_text
        salaries_parsed = 0
        salaries_skipped_anomaly: list[dict[str, Any]] = []
        if _table_exists(con, "job"):
            for j in con.execute(
                "SELECT id, company_name, salary_text, salary_min, salary_max FROM job "
                "WHERE salary_text IS NOT NULL AND trim(salary_text) != ''"
            ).fetchall():
                if j["salary_min"] is not None and j["salary_max"] is not None:
                    continue
                s_min, s_max, s_cur = parse_salary_range(j["salary_text"])
                if s_min is None or s_max is None or not s_cur:
                    salaries_skipped_anomaly.append({"id": int(j["id"]), "company": j["company_name"], "salary_text": j["salary_text"]})
                    continue
                salaries_parsed += 1
                if apply:
                    con.execute(
                        "UPDATE job SET salary_min=?, salary_max=?, salary_currency=? WHERE id=?",
                        (int(round(s_min)), int(round(s_max)), s_cur, j["id"]),
                    )
        summary["salaries_parsed"] = salaries_parsed
        summary["salaries_skipped_anomaly"] = salaries_skipped_anomaly

        # 10. Backfill application.channel from [Channel: ...] prefix in notes & strip prefix
        channels_backfilled = 0
        app_cols = _table_cols(con, "application")
        if _table_exists(con, "application"):
            has_channel = "channel" in app_cols
            sel_cols = "id, notes, channel" if has_channel else "id, notes, '' AS channel"
            for a in con.execute(f"SELECT {sel_cols} FROM application").fetchall():
                notes = str(a["notes"] or "")
                m = CHANNEL_PREFIX_RE.match(notes)
                if not m:
                    continue
                chan = m.group(1).strip()
                new_notes = notes[m.end() :].strip()
                channels_backfilled += 1
                if apply and has_channel:
                    cur_chan = str(a["channel"] or "").strip()
                    con.execute(
                        "UPDATE application SET channel=?, notes=? WHERE id=?",
                        (cur_chan or chan, new_notes, a["id"]),
                    )
        summary["application_channels_backfilled"] = channels_backfilled

        # 11. Deactivate junk early_or_unverified alert rows (status=='discovered' and no application only)
        junk_deactivated: list[dict[str, Any]] = []
        if _table_exists(con, "job"):
            app_job_ids = set()
            if _table_exists(con, "application"):
                app_job_ids = {int(r["job_id"]) for r in con.execute("SELECT job_id FROM application")}
            service_hint_set = set(VERIFIED_NEW_SERVICE_HINTS)
            if _table_exists(con, "companycatalogentry"):
                service_hint_set |= {
                    (r["key"] or "").strip().lower()
                    for r in con.execute("SELECT key FROM companycatalogentry WHERE entry_type='service_hint' AND is_active=1")
                }
            for j in con.execute(
                "SELECT id, company_name, status, source FROM job "
                "WHERE is_active=1 AND company_type='early_or_unverified' ORDER BY id"
            ).fetchall():
                jid = int(j["id"])
                cname = str(j["company_name"] or "")
                if str(j["status"] or "").lower() != "discovered" or jid in app_job_ids:
                    continue
                canon = canonicalize_company_name(cname)
                if _is_invalid_company_name(cname) or canon in service_hint_set or cname.strip().lower() in service_hint_set:
                    junk_deactivated.append({"id": jid, "company": cname, "source": j["source"]})
                    if apply:
                        con.execute(
                            "UPDATE job SET is_active=0, company_type=CASE WHEN ? THEN 'service' ELSE company_type END, "
                            "company_type_reason=?, updated_at=? WHERE id=?",
                            (1 if (canon in service_hint_set or cname.strip().lower() in service_hint_set) else 0,
                             "Audit 2026-12-31 junk/service cleanup",
                             _utc_now_iso(),
                             jid),
                        )
        summary["junk_early_or_unverified_deactivated"] = junk_deactivated

        # 12. Clean malformed savedquery id=45..53 & optional --rescope-xray
        malformed_queries: list[int] = []
        xray_diff: dict[str, Any] = {"rescope_requested": rescope_xray}
        if _table_exists(con, "savedquery"):
            for q in con.execute(
                "SELECT id, query FROM savedquery WHERE provider='serpapi_workday' AND id BETWEEN 45 AND 53 ORDER BY id"
            ).fetchall():
                q_txt = str(q["query"] or "")
                if "site:" not in q_txt.lower() or " OR " not in q_txt:
                    malformed_queries.append(int(q["id"]))
            if apply and malformed_queries:
                placeholders = ",".join("?" for _ in malformed_queries)
                con.execute(f"DELETE FROM savedquery WHERE id IN ({placeholders})", malformed_queries)
            if rescope_xray:
                prev_enabled = [
                    {"id": int(r["id"]), "query": r["query"][:120]}
                    for r in con.execute("SELECT id, query FROM savedquery WHERE provider='serpapi_workday' AND enabled=1 ORDER BY id")
                ]
                xray_diff["previously_enabled_count"] = len(prev_enabled)
                xray_diff["previously_enabled_ids"] = [x["id"] for x in prev_enabled]
                xray_diff["new_enabled_count"] = len(CLEAN_XRAY_BATCHES)
                if apply:
                    con.execute("UPDATE savedquery SET enabled=0 WHERE provider='serpapi_workday'")
                    now_iso = _utc_now_iso()
                    for batch_q in CLEAN_XRAY_BATCHES:
                        existing_q = con.execute(
                            "SELECT id FROM savedquery WHERE provider='serpapi_workday' AND query=?",
                            (batch_q,),
                        ).fetchone()
                        if existing_q:
                            con.execute(
                                "UPDATE savedquery SET enabled=1, location='Bengaluru, India', max_age_days=14 WHERE id=?",
                                (existing_q["id"],),
                            )
                        else:
                            con.execute(
                                "INSERT INTO savedquery (provider, query, location, max_age_days, enabled, created_at) "
                                "VALUES ('serpapi_workday', ?, 'Bengaluru, India', 14, 1, ?)",
                                (batch_q, now_iso),
                            )
        summary["malformed_savedqueries_deleted"] = malformed_queries
        summary["xray_rescope"] = xray_diff

        # 13. Clean orphaned backup sidecars
        orphan_sidecars = _find_orphan_backup_sidecars(db_path)
        if apply:
            for sc in orphan_sidecars:
                try:
                    sc.unlink()
                except OSError:
                    pass
        summary["orphan_backup_sidecars_removed"] = [p.name for p in orphan_sidecars]

        # 14. Prune published outbox_events (>7d) and processed_events (>14d)
        now_dt = datetime.now(timezone.utc)
        outbox_cutoff = (now_dt - timedelta(days=7)).isoformat()
        proc_cutoff = (now_dt - timedelta(days=14)).isoformat()
        outbox_pruned = 0
        proc_pruned = 0
        if _table_exists(con, "outbox_events"):
            outbox_pruned = int(con.execute(
                "SELECT COUNT(*) FROM outbox_events WHERE status='published' AND coalesce(published_at, created_at) < ?",
                (outbox_cutoff,),
            ).fetchone()[0])
            if apply and outbox_pruned:
                con.execute(
                    "DELETE FROM outbox_events WHERE status='published' AND coalesce(published_at, created_at) < ?",
                    (outbox_cutoff,),
                )
        if _table_exists(con, "processed_events"):
            proc_pruned = int(con.execute(
                "SELECT COUNT(*) FROM processed_events WHERE processed_at < ?",
                (proc_cutoff,),
            ).fetchone()[0])
            if apply and proc_pruned:
                con.execute("DELETE FROM processed_events WHERE processed_at < ?", (proc_cutoff,))
        summary["outbox_published_pruned_gt_7d"] = outbox_pruned
        summary["processed_events_pruned_gt_14d"] = proc_pruned

        # 15. Read-only visibility reports (never auto-deleted)
        non_blr_active: list[dict[str, Any]] = []
        stale_180d_active: list[dict[str, Any]] = []
        enterpret_status: list[dict[str, Any]] = []
        if _table_exists(con, "job"):
            cutoff_180 = now_dt - timedelta(days=180)
            for j in con.execute(
                "SELECT id, company_name, location, jd_raw, status, date_posted FROM job WHERE is_active=1 ORDER BY id"
            ).fetchall():
                ok_loc, _conf = evaluate_location_match(str(j["location"] or ""), str(j["jd_raw"] or ""))
                if not ok_loc:
                    non_blr_active.append({"id": int(j["id"]), "company": j["company_name"], "location": j["location"] or "", "status": j["status"]})
                dp = _parse_iso(j["date_posted"])
                if dp is not None and dp < cutoff_180:
                    stale_180d_active.append({"id": int(j["id"]), "company": j["company_name"], "date_posted": str(j["date_posted"])[:10], "status": j["status"]})
        if _table_exists(con, "company"):
            for c in con.execute(
                "SELECT id, name, ats_type, board_slug, board_health FROM company WHERE id=195 OR lower(name)='enterpret'"
            ).fetchall():
                enterpret_status.append({
                    "id": int(c["id"]),
                    "name": c["name"],
                    "board_health": c["board_health"],
                    "note": "Live HTTP verified 200 (16 jobs); DO NOT quarantine — ready for re-sync.",
                })
        summary["report_non_blr_active"] = non_blr_active
        summary["report_gt_180d_active_count"] = len(stale_180d_active)
        summary["report_gt_180d_active"] = stale_180d_active[:25]
        summary["report_enterpret"] = enterpret_status

        if apply:
            con.commit()
    finally:
        con.close()

    # 16. Optional --rescore pass using SQLModel against the target DB only (never live unless --db-path is live)
    if rescore:
        if not apply:
            summary["rescore"] = {"requested": True, "executed": False, "note": "Pass --apply with --rescore to recompute scores."}
        else:
            from sqlmodel import Session, create_engine, select
            from app.models import Job, Profile
            from app.services.app_config import get_personal_config
            from app.services.company_catalog import refresh_company_catalog_cache
            from app.services.scoring import score_job

            eng = create_engine(f"sqlite:///{db_path.resolve().as_posix()}", connect_args={"check_same_thread": False})
            rescored = 0
            try:
                with Session(eng) as session:
                    refresh_company_catalog_cache(session)
                    pcfg = get_personal_config(session)
                    profile = session.get(Profile, 1)
                    if profile is None:
                        summary["rescore"] = {"requested": True, "executed": False, "error": "Profile id=1 missing."}
                    else:
                        active_jobs = session.exec(select(Job).where(Job.is_active == True)).all()  # noqa: E712
                        for job in active_jobs:
                            prev_meta: dict[str, Any] = {}
                            try:
                                parsed = json.loads(job.match_details_json or "{}")
                                if isinstance(parsed, dict):
                                    prev_meta = parsed
                            except json.JSONDecodeError:
                                pass
                            prev_enr: dict[str, Any] = {}
                            try:
                                parsed_e = json.loads(job.enrichment_json or "{}")
                                if isinstance(parsed_e, dict):
                                    prev_enr = parsed_e
                            except json.JSONDecodeError:
                                pass
                            enr_dict = build_job_enrichment(
                                company_name=job.company_name,
                                title=job.title,
                                jd_raw=job.jd_raw,
                                salary_text=job.salary_text,
                                date_posted=job.date_posted,
                                discovered_at=job.discovered_at,
                                repost_count=int(job.repost_count or 0),
                                seen_count=int(job.seen_count or 1),
                                existing=prev_enr,
                                ai_verdict=prev_meta.get("ai_verdict"),
                                cfg=pcfg,
                            )
                            prev_emb = prev_meta.get("embedding_sim")
                            sc, details = score_job(
                                profile,
                                company_name=job.company_name,
                                title=job.title,
                                location=job.location,
                                work_mode=job.work_mode,
                                jd_raw=job.jd_raw,
                                salary_text=job.salary_text,
                                date_posted=job.date_posted,
                                primary_apply_kind=job.primary_apply_kind or "board",
                                company_type=job.company_type or "unknown",
                                existing_ai_verdict=prev_meta.get("ai_verdict"),
                                cfg=pcfg,
                                comp_tier=str(enr_dict.get("comp_tier") or ""),
                                est_25l_plus=bool(enr_dict.get("est_25l_plus")),
                                embedding_sim=float(prev_emb) if prev_emb is not None else None,
                            )
                            job.match_score = sc
                            job.match_details_json = json.dumps(details)
                            job.enrichment_json = json.dumps(enr_dict)
                            session.add(job)
                            rescored += 1
                        session.commit()
                        summary["rescore"] = {"requested": True, "executed": True, "rescored_active_jobs": rescored}
            finally:
                eng.dispose()
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RoleSignal 2026-12-31 audit data-hygiene repair script.")
    parser.add_argument(
        "--db-path",
        type=Path,
        default=BACKEND_DIR / "data" / "job_applier.db",
        help="Path to SQLite database (defaults to backend/data/job_applier.db).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Report planned changes read-only (default).")
    parser.add_argument("--apply", action="store_true", help="Apply repairs to --db-path.")
    parser.add_argument("--restore-profile", action="store_true", help="Restore profile id=1 with confirmed 2026-12-31 values.")
    parser.add_argument("--rescope-xray", action="store_true", help="Reset serpapi_workday enabled queries to clean 8 batches.")
    parser.add_argument("--rescore", action="store_true", help="Re-score all active jobs after applying repairs.")
    parser.add_argument("--no-backup", action="store_true", help="Skip rolling backup creation (for temp/test DBs).")
    args = parser.parse_args(argv)

    summary = run_repair(
        args.db_path,
        apply=bool(args.apply),
        restore_profile=bool(args.restore_profile),
        rescope_xray=bool(args.rescope_xray),
        rescore=bool(args.rescore),
        no_backup=bool(args.no_backup),
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
