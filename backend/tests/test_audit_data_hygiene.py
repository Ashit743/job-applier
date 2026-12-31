"""Targeted unit tests for 2026-12-31 audit data hygiene, parity, contracts, and repair script."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys

import httpx
import pytest
from pydantic import ValidationError
from sqlmodel import Session, SQLModel, create_engine, select
from sqlalchemy.pool import StaticPool

from app import database
from app.contracts import RawPosting
from app.models import (
    Application,
    AppSetting,
    Company,
    CompanyCatalogEntry,
    Job,
    JobSource,
    OutboxEvent,
    ProcessedEvent,
    Profile,
    RawIngestionEvent,
    SavedQuery,
    TimelineEvent,
    utcnow,
)
from app.services import alert_parser, alert_resolver, company_intel, ingestion, jd_enricher, jsonld_crawler
from app.services.app_config import PersonalConfig, save_personal_config


def _make_session_engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(eng)
    return eng


def test_database_migrations_indexes_sidecars_and_ttl_pruning(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "hygiene.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    # Create legacy schema missing application.channel and rawingestionevent.match_snippet
    with eng.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE application (id INTEGER PRIMARY KEY, job_id INTEGER, resume_variant_id INTEGER, notes TEXT DEFAULT '')")
        conn.exec_driver_sql("CREATE TABLE rawingestionevent (id INTEGER PRIMARY KEY, filter_reason TEXT)")
        conn.exec_driver_sql("CREATE TABLE syncrun (id INTEGER PRIMARY KEY, status TEXT, started_at DATETIME, company_id INTEGER)")
        conn.exec_driver_sql("CREATE TABLE outbox_events (id INTEGER PRIMARY KEY, event_id TEXT, status TEXT, created_at DATETIME, published_at DATETIME)")
        conn.exec_driver_sql("CREATE TABLE processed_events (event_id TEXT PRIMARY KEY, processed_at DATETIME)")
        conn.exec_driver_sql("CREATE TABLE job (id INTEGER PRIMARY KEY, company_id INTEGER, is_active BOOLEAN, company_type TEXT, date_posted DATETIME, jd_fingerprint TEXT, sub_source TEXT, source TEXT, ats_type TEXT, canonical_url TEXT)")
        conn.exec_driver_sql("CREATE TABLE jobsource (id INTEGER PRIMARY KEY, source_name TEXT, source_url TEXT, sub_source TEXT)")
        conn.exec_driver_sql("CREATE TABLE company (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE companycatalogentry (id INTEGER PRIMARY KEY, entry_type TEXT, key TEXT)")
        conn.exec_driver_sql("CREATE TABLE embeddingcache (cache_key TEXT PRIMARY KEY, entity_type TEXT, entity_id INTEGER)")

    monkeypatch.setattr(database, "DATABASE_URL", db_url)
    monkeypatch.setattr(database, "engine", eng)
    database._migrate_sqlite_columns()
    database._ensure_sqlite_indexes()
    # Idempotent second run
    database._migrate_sqlite_columns()
    database._ensure_sqlite_indexes()

    with eng.connect() as conn:
        app_cols = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(application)").fetchall()}
        raw_cols = {r[1] for r in conn.exec_driver_sql("PRAGMA table_info(rawingestionevent)").fetchall()}
        idx_names = {r[1] for r in conn.exec_driver_sql("SELECT type, name FROM sqlite_master WHERE type='index'").fetchall()}
    assert "channel" in app_cols
    assert "match_snippet" in raw_cols
    for expected in (
        "idx_application_job_id",
        "idx_application_resume_variant_id",
        "idx_syncrun_status_started",
        "idx_syncrun_company_id",
        "idx_outbox_status_created",
        "idx_processed_at",
    ):
        assert expected in idx_names

    # Orphaned backup sidecar cleanup
    bdir = tmp_path / "backups"
    bdir.mkdir()
    orphan_wal = bdir / "hygiene_20200101_000000.db-wal"
    orphan_shm = bdir / "hygiene_20200101_000000.db-shm"
    orphan_wal.write_bytes(b"wal")
    orphan_shm.write_bytes(b"shm")
    dest = database.backup_sqlite_db(keep=1)
    assert dest is not None and Path(dest).exists()
    assert not orphan_wal.exists()
    assert not orphan_shm.exists()
    eng.dispose()

    # TTL pruning helpers (never deletes pending/failed or fresh rows)
    eng2 = _make_session_engine()
    now = utcnow()
    with Session(eng2) as s:
        s.add_all([
            OutboxEvent(event_id="pub-old", topic="t", payload_json="{}", status="published", created_at=now - timedelta(days=10), published_at=now - timedelta(days=9)),
            OutboxEvent(event_id="pub-new", topic="t", payload_json="{}", status="published", created_at=now - timedelta(days=2), published_at=now - timedelta(days=1)),
            OutboxEvent(event_id="pend-old", topic="t", payload_json="{}", status="pending", created_at=now - timedelta(days=30)),
            OutboxEvent(event_id="fail-old", topic="t", payload_json="{}", status="failed", created_at=now - timedelta(days=30)),
            ProcessedEvent(event_id="p-old", topic="t", processed_at=now - timedelta(days=20)),
            ProcessedEvent(event_id="p-new", topic="t", processed_at=now - timedelta(days=3)),
        ])
        s.commit()
        assert database.prune_published_outbox_events(s, 7) == 1
        assert database.prune_processed_events(s, 14) == 1
        remaining_outbox = {r.event_id for r in s.exec(select(OutboxEvent)).all()}
        remaining_proc = {r.event_id for r in s.exec(select(ProcessedEvent)).all()}
        assert remaining_outbox == {"pub-new", "pend-old", "fail-old"}
        assert remaining_proc == {"p-new"}


def test_company_intel_zeta_boundaries_date_source_tracked_and_salary_parser() -> None:
    assert "referral_requested" in company_intel._TRACKED_STATUSES

    # Zeta vs Zeta Global canonical separation (and Inc. legal suffix stripping)
    assert company_intel.canonicalize_company_name("Zeta") == "zeta"
    assert company_intel.canonicalize_company_name("Zeta Inc.") == "zeta"
    assert company_intel.canonicalize_company_name("Zeta Global") == "zeta global"
    assert company_intel.canonicalize_company_name("Zeta Global Inc.") == "zeta global"

    # date_source 'none' upgrades to 'api' when date_posted becomes populated
    enr = company_intel.build_job_enrichment(
        company_name="Stripe",
        title="Backend Engineer",
        jd_raw="Build payments APIs in Bengaluru.",
        date_posted=datetime(2026, 12, 20, tzinfo=timezone.utc),
        existing={"date_source": "none"},
    )
    assert enr["date_source"] == "api"
    enr_keep = company_intel.build_job_enrichment(
        company_name="Stripe",
        title="Backend Engineer",
        jd_raw="Build payments APIs in Bengaluru.",
        date_posted=datetime(2026, 12, 20, tzinfo=timezone.utc),
        existing={"date_source": "jsonld"},
    )
    assert enr_keep["date_source"] == "jsonld"

    # Word-boundary matching prevents substring false positives
    assert company_intel.infer_company_domain("CreditScore Labs") != "fintech"
    assert company_intel.infer_company_domain("Advisory Group") != "fintech"
    assert company_intel.infer_company_domain("Rochester Systems") != "healthcare"
    assert company_intel.infer_company_domain("PlannerSoft") != "devtools"
    assert company_intel.infer_company_domain("GE HealthCare") == "healthcare"

    # Salary parser checks
    assert company_intel.parse_salary_range("₹14L–₹20L a year") == (1_400_000.0, 2_000_000.0, "INR")
    assert company_intel.parse_salary_range("₹30L – ₹50L • Offers Bonus") == (3_000_000.0, 5_000_000.0, "INR")
    assert company_intel.parse_salary_range("₹20,00,000 a year") == (2_000_000.0, 2_000_000.0, "INR")
    assert company_intel.parse_salary_range("₹40,000 - ₹50,000 a month") == (480_000.0, 600_000.0, "INR")
    assert company_intel.parse_salary_range("₹40,000 a month") == (480_000.0, 480_000.0, "INR")
    assert company_intel.parse_salary_range("$30K – $50K • Offers Equity") == (30_000.0, 50_000.0, "USD")
    assert company_intel.parse_salary_range("25 - 40 LPA") == (2_500_000.0, 4_000_000.0, "INR")
    # Apple #729 anomaly (>15x span) MUST be rejected
    assert company_intel.parse_salary_range("₹13,000 - ₹30,00,000 a month") == (None, None, "")


def test_alert_parser_and_catalog_seed_hygiene() -> None:
    for bad in (
        "C#",
        "C++",
        ".NET",
        "Golang",
        "Engineering L2",
        "Enterprise Apps",
        "India's Future Investors - Money Entertainment Reality Show",
    ):
        assert alert_parser._is_invalid_company_name(bad) is True, bad

    for good in ("Stripe", "Enterpret", "Radome Technologies and Services Pvt Ltd", "Zeta Global"):
        assert alert_parser._is_invalid_company_name(good) is False, good

    seed_path = Path(__file__).resolve().parent.parent / "app" / "data" / "company_catalog_seed.json"
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    assert seed["aliases"]["primetrace technologies"] == "primetrace"
    hints = set(seed["service_hint"])
    expected_hints = {
        "talent to opportunity",
        "sourcebae",
        "joinstartup",
        "kansal corporate solutions",
        "radome technologies and services pvt ltd",
        "sri krishna education trust",
        "10decoders",
        "cyberproof",
        "collegekampus",
    }
    assert expected_hints <= hints
    for other in ("gcc", "established_product", "healthcare"):
        assert not (expected_hints & set(seed[other])), other


def test_jsonld_crawler_india_word_boundary() -> None:
    urls = [
        "https://jobs.takeda.com/job/indiana/software-engineer-1",
        "https://jobs.takeda.com/job/indianapolis/backend-engineer-2",
        "https://jobs.takeda.com/job/bengaluru/software-engineer-3",
        "https://jobs.takeda.com/job/india/platform-engineer-4",
    ]
    kept = jsonld_crawler._prefilter_sitemap_job_urls(urls, wants_blr=True, existing_urls=set())
    assert kept == [
        "https://jobs.takeda.com/job/bengaluru/software-engineer-3",
        "https://jobs.takeda.com/job/india/platform-engineer-4",
    ]


def test_contracts_enum_constraints_preserve_empty_strings() -> None:
    ok = RawPosting(
        source_name="greenhouse",
        company_name="Acme",
        title="Backend Engineer",
        apply_url="https://example.com/1",
        work_mode="",
        primary_apply_kind="",
        location_confidence="",
    )
    assert ok.work_mode == ""
    with pytest.raises(ValidationError):
        RawPosting(
            source_name="greenhouse",
            company_name="Acme",
            title="Backend Engineer",
            apply_url="https://example.com/1",
            work_mode="telepathic",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        RawPosting(
            source_name="greenhouse",
            company_name="Acme",
            title="Backend Engineer",
            apply_url="https://example.com/1",
            location_confidence="maybe",  # type: ignore[arg-type]
        )


def test_ingestion_merge_company_lookup_date_changed_salary_and_snippet() -> None:
    eng = _make_session_engine()
    with Session(eng) as s:
        prof = Profile(
            id=1,
            years_experience=4.0,
            preferred_locations_json=json.dumps(["Bengaluru"]),
            skills_json=json.dumps(["Node.js", "TypeScript", "Python"]),
        )
        co = Company(name="Acme Corp", ats_type="greenhouse", board_slug="acme", is_watchlisted=True)
        s.add(prof)
        s.add(co)
        s.commit()
        s.refresh(co)

        save_personal_config(s, PersonalConfig(allow_remote_india=True, target_cities=["Bengaluru", "Bangalore", "BLR"]))

        p1 = ingestion.RawJobPosting(
            source_name="greenhouse",
            company_name="acme",
            title="Backend Engineer",
            location="India - Remote",
            apply_url="https://boards.greenhouse.io/acme/jobs/101",
            salary_text="₹25L–₹35L a year",
            jd_raw="Build distributed Node.js APIs.",
            primary_apply_kind="direct_ats",
        )
        res1 = ingestion.ingest_postings(s, [p1], profile=prof, source_label="ats_sync")
        assert res1["added"] == 1
        j = s.exec(select(Job)).first()
        assert j is not None
        assert j.company_id == co.id
        assert j.salary_min == 2_500_000 and j.salary_max == 3_500_000 and j.salary_currency == "INR"
        assert j.date_posted is None

        # Merge fills date_posted -> must set changed=True and update enrichment date_source='api'
        dt_posted = datetime(2026, 12, 25, tzinfo=timezone.utc)
        p2 = ingestion.RawJobPosting(
            source_name="greenhouse",
            company_name="ACME",
            title="Backend Engineer",
            location="India - Remote",
            apply_url="https://boards.greenhouse.io/acme/jobs/101",
            jd_raw="Build distributed Node.js APIs.",
            date_posted=dt_posted,
            primary_apply_kind="direct_ats",
        )
        res2 = ingestion.ingest_postings(s, [p2], profile=prof, source_label="ats_sync")
        assert res2["merged"] == 1
        s.refresh(j)
        assert j.date_posted is not None
        enr = json.loads(j.enrichment_json)
        assert enr["date_source"] == "api"

        # RejectionCollector PII sanitization + match_snippet extraction
        col = ingestion.RejectionCollector("serpapi_gjobs", "TestCo")
        snip = ingestion._extract_match_snippet(
            "yoe_ceiling",
            "Requires 8+ years (above your 6 yr stretch ceiling)",
            "Senior Backend Engineer",
            "Requirements:\nRequires 8+ years experience building distributed APIs. Contact hr@example.com or +91 9876543210.",
        )
        assert "hr@example.com" not in snip and "9876543210" not in snip and len(snip) <= 300
        col.add("yoe_ceiling", company_name="TestCo", title_raw="Senior BE", match_snippet=snip)
        assert col.samples[0]["match_snippet"] == snip


def test_alert_resolver_dedups_jobsource_and_jd_enricher_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(jd_enricher.PHENOM_BASES) >= 20
    assert jd_enricher._smartrecruiters_target("https://jobs.smartrecruiters.com/BoschGroup/744000167117062") == ("BoschGroup", "744000167117062")
    assert jd_enricher._oracle_target("https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/jobs/preview/210784897") == ("jpmc.fa.oraclecloud.com", "CX_1001", "210784897")
    assert jd_enricher._workable_shortcode("https://apply.workable.com/j/99549EF3C5/apply") == "99549EF3C5"

    # Phenom must NOT fall back to unrelated jobs[0] when reqId doesn't match
    def _phenom_mismatch(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "refineSearch": {"data": {"jobs": [{"reqId": "DIFFERENT-999", "jobSeqNo": "SEQ1"}]}}
        })

    with httpx.Client(transport=httpx.MockTransport(_phenom_mismatch)) as c:
        assert jd_enricher._enrich_phenom_job(c, "Cisco", "https://careers.cisco.com/job/R123", "R123") == ""

    # Liveness guard returns 'indeterminate' on malformed API payload instead of flagging closed
    def _bad_amazon_payload(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": True})

    with httpx.Client(transport=httpx.MockTransport(_bad_amazon_payload)) as c:
        assert jd_enricher._check_amazon_liveness(c, "https://www.amazon.jobs/en/jobs/123456/se", "123456") == "indeterminate"

    # Protect referral_requested from deactivation & recompute jd_fingerprint + work_mode
    eng = _make_session_engine()
    with Session(eng) as s:
        prof = Profile(id=1, skills_json=json.dumps(["Node.js"]), preferred_locations_json=json.dumps(["Bengaluru"]))
        j_ref = Job(
            company_name="RefCo",
            title="Backend Engineer",
            location="Bengaluru",
            work_mode="unknown",
            canonical_url="https://careers.refco.test/jobs/1",
            apply_url="https://careers.refco.test/jobs/1",
            dedup_hash="refco1",
            status="referral_requested",
            primary_apply_kind="direct_ats",
            is_active=True,
            jd_raw="short",
        )
        j_direct = Job(
            company_name="MatchCo",
            title="Backend Engineer",
            location="Bengaluru",
            canonical_url="https://boards.greenhouse.io/matchco/jobs/9",
            apply_url="https://boards.greenhouse.io/matchco/jobs/9",
            dedup_hash="matchco9",
            primary_apply_kind="direct_ats",
            company_type="established_product",
            is_active=True,
            jd_raw="Build scalable backend microservices in Bengaluru with Node.js and TypeScript. " * 8,
        )
        j_alert = Job(
            company_name="MatchCo",
            title="Backend Engineer",
            location="Bengaluru",
            canonical_url="https://www.linkedin.com/jobs/view/999",
            apply_url="https://www.linkedin.com/jobs/view/999",
            dedup_hash="matchco_alert",
            source="gmail_alert",
            status="discovered",
            is_active=True,
            jd_raw="short alert",
        )
        s.add_all([prof, j_ref, j_direct, j_alert])
        s.commit()
        s.refresh(j_ref)
        s.refresh(j_direct)
        s.refresh(j_alert)
        # Pre-insert matching JobSource so alert_resolver must reuse _attach_job_source instead of duplicating
        s.add(JobSource(job_id=j_direct.id, source_name="gmail_alert", source_url=j_alert.canonical_url))  # type: ignore[arg-type]
        s.commit()

        jd_enricher._mark_closed_listing(s, j_ref)
        s.commit()
        s.refresh(j_ref)
        assert j_ref.is_active is True

        full_jd = "This is a hybrid role based in Bengaluru. " + ("Build distributed Node.js and TypeScript APIs. " * 12)
        jd_enricher._apply_enriched_jd(j_ref, full_jd, "jsonld", prof, PersonalConfig())
        assert j_ref.jd_fingerprint != ""
        assert j_ref.work_mode == "hybrid"

        with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(404))) as c:
            alert_resolver.resolve_alert_jobs(s, prof, max_jobs=5, max_new_probes=0, client_override=c)
        src_rows = s.exec(
            select(JobSource).where(
                JobSource.job_id == j_direct.id,
                JobSource.source_name == "gmail_alert",
                JobSource.source_url == "https://www.linkedin.com/jobs/view/999",
            )
        ).all()
        assert len(src_rows) == 1


def test_repair_audit_script_dry_run_apply_and_idempotent(tmp_path: Path) -> None:
    scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    import repair_audit_20261231 as repair

    db_path = tmp_path / "temp_repair.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(eng)
    now = utcnow()
    with Session(eng) as s:
        s.add(Profile(id=1, skills_json='["Go","Python"]', years_experience=None, blocked_companies_json="[]"))
        s.add(Company(id=195, name="Enterpret", ats_type="greenhouse", board_slug="enterpret", board_health="slug_404"))
        s.add(Company(name="Honeywell", ats_type="custom", is_watchlisted=True))
        s.add(CompanyCatalogEntry(entry_type="service_hint", key="acme staffing", value="", is_active=True))
        s.add(AppSetting(key="enterprise_sitemap_cache", value_json=json.dumps({
            "https://jobs.example-enterprise.test/sitemap.xml": {"etag": "bad"},
            "https://jobs.intuit.com/sitemap.xml": {"etag": "good"},
        })))
        j_keep = Job(
            company_name="Honeywell", title="Software Engr II", location="Bengaluru",
            canonical_url="https://keep.test/1", dedup_hash="dup_hw",
            date_posted=now - timedelta(days=5),
            enrichment_json=json.dumps({"date_source": "none"}),
            salary_text="₹25L–₹35L a year",
            jd_raw="Full official JD " * 40,
            is_active=True, status="discovered",
        )
        j_lose = Job(
            company_name="Honeywell Aerospace", title="Software Engr II", location="Bengaluru",
            canonical_url="https://lose.test/1", dedup_hash="dup_hw",
            jd_raw="short stub",
            is_active=True, status="discovered",
        )
        j_junk = Job(
            company_name="C#", title="Dev", location="Bengaluru",
            canonical_url="https://junk.test/1", dedup_hash="junk1",
            company_type="early_or_unverified", source="gmail_alert",
            is_active=True, status="discovered",
        )
        j_anom = Job(
            company_name="Apple", title="SWE", location="Bengaluru",
            canonical_url="https://anom.test/1", dedup_hash="anom1",
            salary_text="₹13,000 - ₹30,00,000 a month",
            is_active=True, status="discovered",
        )
        s.add_all([j_keep, j_lose, j_junk, j_anom])
        s.commit()
        s.refresh(j_keep)
        s.add(JobSource(job_id=j_keep.id, source_name="greenhouse", source_url="https://x/1"))  # type: ignore[arg-type]
        s.add(JobSource(job_id=j_keep.id, source_name="greenhouse", source_url="https://x/1"))  # type: ignore[arg-type]
        s.add(TimelineEvent(job_id=99999, event_type="sync", summary="orphan"))
        s.add(Application(job_id=j_keep.id, notes="[Channel: Direct ATS] Submitted online"))  # type: ignore[arg-type]
        s.add(SavedQuery(id=45, provider="serpapi_workday", query='("Bengaluru") "LinkedIn" "Archer"', enabled=False))
        s.add(OutboxEvent(event_id="o-old", topic="t", payload_json="{}", status="published", created_at=now - timedelta(days=10), published_at=now - timedelta(days=10)))
        s.add(ProcessedEvent(event_id="p-old", topic="t", processed_at=now - timedelta(days=20)))
        s.commit()
    eng.dispose()

    # Dry-run MUST leave DB untouched
    dry = repair.run_repair(db_path, apply=False, restore_profile=True, rescope_xray=True, rescore=True)
    assert dry["fixture_sitemap_removed"] is True
    assert dry["orphan_timeline_deleted"] == 1
    assert dry["dup_jobsource_deleted"] == 1
    assert dry["dedup_hash_merges"] == 1
    assert dry["date_source_fixed"] == 1
    assert dry["salaries_parsed"] == 1
    assert len(dry["salaries_skipped_anomaly"]) == 1
    assert dry["application_channels_backfilled"] == 1
    assert dry["malformed_savedqueries_deleted"] == [45]
    assert dry["outbox_published_pruned_gt_7d"] == 1
    assert dry["processed_events_pruned_gt_14d"] == 1
    assert any(x["id"] == 195 for x in dry["report_enterpret"])

    # Apply + restore-profile + rescope-xray + rescore
    applied = repair.run_repair(db_path, apply=True, restore_profile=True, rescope_xray=True, rescore=True, no_backup=True)
    assert applied["profile_restore"]["updated"] is True
    assert applied["rescore"]["executed"] is True
    assert applied["xray_rescope"]["new_enabled_count"] == 8

    # Verify DB state via raw sqlite3
    con = sqlite3.connect(str(db_path))
    assert con.execute("SELECT years_experience, salary_min, notice_period FROM profile WHERE id=1").fetchone() == (4.0, 2500000, "")
    assert con.execute("SELECT channel, notes FROM application LIMIT 1").fetchone() == ("Direct ATS", "Submitted online")
    assert con.execute("SELECT COUNT(*) FROM timelineevent WHERE job_id=99999").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM savedquery WHERE provider='serpapi_workday' AND enabled=1").fetchone()[0] == 8
    assert con.execute("SELECT is_active FROM job WHERE company_name='C#'").fetchone()[0] == 0
    con.close()

    # Re-run MUST be idempotent (0 further changes)
    again = repair.run_repair(db_path, apply=True, restore_profile=False, rescope_xray=False, no_backup=True)
    assert again["fixture_sitemap_removed"] is False
    assert again["orphan_timeline_deleted"] == 0
    assert again["dup_jobsource_deleted"] == 0
    assert again["dedup_hash_merges"] == 0
    assert again["date_source_fixed"] == 0
    assert again["salaries_parsed"] == 0
    assert again["application_channels_backfilled"] == 0
    assert again["malformed_savedqueries_deleted"] == []
    assert again["service_hints_added"] == []
