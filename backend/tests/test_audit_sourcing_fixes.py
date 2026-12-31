"""Regression tests for Agent C sourcing, Eightfold pacing, collision guards, and quota defaults."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.models import Company, Job, SavedQuery, SyncRun
from app.services import app_config, ats_sync, auto_discovery, enterprise_sync, gmail_sync, source_coverage, source_resolve


def _make_engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(eng)
    return eng


def test_phenom_bases_and_disabled_portals() -> None:
    assert len(enterprise_sync.PHENOM_BASES) == 23
    disabled_keys = {(d["key"], d["company_name"]) for d in enterprise_sync.DISABLED_ENTERPRISE_PORTALS}
    assert ("jibe_official", "Booking.com") in disabled_keys
    assert ("jibe_official", "Schneider Electric") in disabled_keys
    assert ("atlassian_careers", "Atlassian") in disabled_keys

    portals = enterprise_sync.get_enterprise_portals()
    by_name = {p["company_name"]: p for p in portals}
    assert by_name["Qualcomm"]["sync_cadence"] == "weekly"
    assert by_name["AstraZeneca"]["sync_cadence"] == "weekly"
    assert by_name["AstraZeneca"].get("query") == ""
    assert "Booking.com" not in by_name
    assert "Schneider Electric" not in by_name
    assert by_name["Atlassian"]["enabled"] is False


def test_cold_board_auto_demotes_after_three_clean_syncs() -> None:
    eng = _make_engine()
    now = datetime.now(timezone.utc)
    with Session(eng) as s:
        co = Company(
            name="ColdCorp",
            ats_type="greenhouse",
            board_slug="coldcorp",
            is_watchlisted=True,
            sync_cadence="daily",
            roles_matched_ever=0,
            consecutive_empty_syncs=2,
            created_at=now - timedelta(days=20),
        )
        s.add(co)
        s.commit()
        s.refresh(co)
        # Seed 2 prior clean sync runs so current run is the 3rd clean sync
        s.add(SyncRun(source_name="greenhouse", company_id=co.id, status="ok"))
        s.add(SyncRun(source_name="greenhouse", company_id=co.id, status="ok"))
        s.commit()

        demoted = ats_sync._maybe_demote_cold_board(s, co, now=now, just_matched=False)
        assert demoted is True
        assert co.sync_cadence == "weekly"

        # Brand-new board (<14d) must NOT be demoted yet
        young = Company(
            name="FreshCorp",
            ats_type="greenhouse",
            board_slug="freshcorp",
            is_watchlisted=True,
            sync_cadence="daily",
            roles_matched_ever=0,
            consecutive_empty_syncs=5,
            created_at=now - timedelta(days=3),
        )
        s.add(young)
        s.commit()
        s.refresh(young)
        assert ats_sync._maybe_demote_cold_board(s, young, now=now, just_matched=False) is False
        assert young.sync_cadence == "daily"


def test_auto_discovery_collision_guard_blocks_archer_trap() -> None:
    assert auto_discovery._verify_org_name_strict("Archer", "Archer Veterinary Clinic", "archer") is False
    assert auto_discovery._verify_org_name_strict("Enterpret", "Enterpret", "enterpret") is True
    assert "boschgroup" in ats_sync.SR_MEGA_BOARDS


def test_source_coverage_xray_split_and_short_brand_tokens() -> None:
    eng = _make_engine()
    with Session(eng) as s:
        s.add(
            Job(
                company_name="BT Group",
                title="Backend Engineer",
                canonical_url="https://example.test/bt-1",
                dedup_hash="bt-1",
                source="gmail_alert",
                company_type="gcc",
                is_active=True,
            )
        )
        # Valid enabled query mentioning jobs.bt.com
        s.add(
            SavedQuery(
                provider="serpapi_workday",
                query='site:jobs.bt.com "Bengaluru" "Backend"',
                location="Bengaluru, India",
                enabled=True,
            )
        )
        # Broken query lacking site: and OR must be ignored
        s.add(
            SavedQuery(
                provider="serpapi_workday",
                query='("Bengaluru") "BT Group" "OtherCo"',
                location="Bengaluru, India",
                enabled=False,
            )
        )
        s.commit()

        report = source_coverage.build_source_coverage_report(s)
        assert report["workday_xray_enabled"] == 1
        assert len(report["xray_enabled"]) == 1
        assert report["xray_enabled"][0]["company_name"] == "BT Group"
        assert report["alert_only_unresolved_count"] == 0

    assert source_resolve._query_matches_company('site:jobs.bt.com "Bengaluru"', "BT Group") is True
    assert source_resolve._query_matches_company('site:example.com "Bengaluru"', "BT Group") is False


def test_quota_and_gmail_defaults() -> None:
    cfg = app_config.PersonalConfig()
    assert gmail_sync.MAX_PROCESSED_IDS == 1500
    assert cfg.gmail_max_messages == 200
    assert cfg.jsearch_date_posted == "week"
    assert cfg.jsearch_max_credits_per_sync == 6
    assert cfg.jsearch_reserve_buffer == 20
