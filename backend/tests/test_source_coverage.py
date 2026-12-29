"""Read-only source coverage report coverage."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.database import engine, init_db
from app.main import app
from app.models import Company, CompanyAlias, CompanyCatalogEntry, Job, SavedQuery
from app.services.company_catalog import ensure_coverage_aliases, refresh_company_catalog_cache
from app.services.source_coverage import build_source_coverage_report
from app.services.source_resolve import (
    _coverage_xray_query_for_names,
    enable_shortlist_xray,
    ensure_unresolved_alert_xray_queries,
)


def _make_engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(eng)
    return eng


def test_source_coverage_flags_unfetchable_alert_only_and_csv_gaps(tmp_path: Path) -> None:
    eng = _make_engine()
    csv_path = tmp_path / "corridor.csv"
    csv_path.write_text(
        "company_name,action,ats_or_channel,slug_or_url,sync_cadence\n"
        "MissingBoard,TRACK_DIRECT_ATS,greenhouse,missingboard,weekly\n"
        "AlreadyOnBoard,TRACK_DIRECT_ATS,ashby,alreadyonboard,daily\n",
        encoding="utf-8",
    )
    missing_csv = tmp_path / "does_not_exist.csv"
    with Session(eng) as session:
        session.add(
            Company(
                name="AlreadyOnBoard",
                ats_type="ashby",
                board_slug="alreadyonboard",
                is_watchlisted=True,
            )
        )
        session.add(
            Company(
                name="SprinklrCoverage",
                ats_type="workday",
                board_slug="sprinklr",
                is_watchlisted=True,
            )
        )
        session.add(
            CompanyCatalogEntry(entry_type="gcc", key="goldman coverage co", is_active=True)
        )
        session.add(
            Job(
                company_name="Goldman Coverage Co",
                title="Backend Engineer",
                location="Bengaluru, India",
                canonical_url="https://example.com/goldman-coverage",
                apply_url="https://example.com/goldman-coverage",
                dedup_hash="coverage_goldman",
                source="gmail_alert",
                company_type="gcc",
                jd_raw="Build backend APIs in Bengaluru.",
                status="discovered",
            )
        )
        session.add(
            SavedQuery(
                provider="serpapi_workday",
                query="site:myworkdayjobs.com Goldman",
                enabled=False,
            )
        )
        session.commit()
        report = build_source_coverage_report(session, csv_path=csv_path)
        missing_report = build_source_coverage_report(session, csv_path=missing_csv)

    assert report["csv_found"] is True
    assert missing_report["csv_found"] is False
    assert missing_report["csv_direct_ats_total"] == 0
    names = {row["name"] for row in report["unfetchable_watchlist"]}
    assert "SprinklrCoverage" in names
    assert any(row["company_name"] == "Goldman Coverage Co" for row in report["alert_only_companies"])
    assert any(row["company_name"] == "MissingBoard" for row in report["csv_direct_ats_missing"])
    assert not any(row["company_name"] == "AlreadyOnBoard" for row in report["csv_direct_ats_missing"])
    assert report["workday_xray_enabled"] == 0

    init_db()
    with TestClient(app) as client:
        res = client.get("/api/sourcing/coverage")
        assert res.status_code == 200
        payload = res.json()
        assert "unfetchable_watchlist" in payload
        assert "alert_only_companies" in payload
        assert "alert_only_unresolved" in payload
        assert isinstance(payload.get("csv_found"), bool)


def test_coverage_aliases_and_capped_xray() -> None:
    eng = _make_engine()
    with Session(eng) as session:
        added = ensure_coverage_aliases(session)
        assert added > 0
        assert ensure_coverage_aliases(session) == 0  # idempotent on second run
        refresh_company_catalog_cache(session)
        aliases = {row.alias: row.canonical for row in session.exec(select(CompanyAlias)).all()}
        assert aliases.get("aws") == "amazon"
        assert aliases.get("thermo fisher scientific") == "thermo fisher"
        session.add(
            SavedQuery(
                provider="serpapi_workday",
                query="site:visa.wd5.myworkdayjobs.com Bengaluru Software Engineer",
                enabled=False,
            )
        )
        session.add(
            SavedQuery(
                provider="serpapi_workday",
                query="site:example.wd1.myworkdayjobs.com OtherCo",
                enabled=False,
            )
        )
        session.commit()
        result = enable_shortlist_xray(session, ["Visa"], max_queries=1)
        assert result["enabled_total"] == 1
        assert result["cap"] == 1
        assert "Visa" in result["matched_companies"]
        enabled = [q for q in session.exec(select(SavedQuery)).all() if q.enabled]
        assert len(enabled) == 1
        assert "visa" in (enabled[0].query or "").lower()

    # Verify site: scoping and empty-name rejection.
    with pytest.raises(ValueError):
        _coverage_xray_query_for_names([])
    scoped_q = _coverage_xray_query_for_names(["ExampleCo"])
    assert scoped_q.startswith("site:myworkdayjobs.com ")

    # Exercise API endpoint with snapshot/restore so shared session DB SavedQuery rows stay intact.
    init_db()
    with Session(engine) as session:
        orig_enabled = {q.id: q.enabled for q in session.exec(select(SavedQuery)).all()}
        orig_ids = set(orig_enabled.keys())
    try:
        with TestClient(app) as client:
            xray = client.post("/api/sourcing/coverage/xray")
            assert xray.status_code == 200
            body = xray.json()
            assert "enabled_query_ids" in body
            assert body["cap"] == 8
            assert body["enabled_total"] <= 8
    finally:
        with Session(engine) as session:
            for q in session.exec(select(SavedQuery)).all():
                if q.id not in orig_ids:
                    session.delete(q)
                elif q.enabled != orig_enabled[q.id]:
                    q.enabled = orig_enabled[q.id]
                    session.add(q)
            session.commit()


def test_unresolved_alert_companies_get_disabled_xray_docs(tmp_path: Path) -> None:
    eng = _make_engine()
    empty_csv = tmp_path / "empty.csv"
    with Session(eng) as session:
        session.add(
            Job(
                company_name="Coverage Fallback Co",
                title="Backend Engineer",
                location="Bengaluru, India",
                canonical_url="https://example.com/coverage-fallback",
                apply_url="https://example.com/coverage-fallback",
                dedup_hash="coverage_fallback_co",
                source="gmail_alert",
                company_type="gcc",
                jd_raw="Build backend APIs in Bengaluru.",
                status="discovered",
            )
        )
        session.commit()
        added = ensure_unresolved_alert_xray_queries(session)
        report = build_source_coverage_report(session, csv_path=empty_csv)
        docs = [
            q
            for q in session.exec(select(SavedQuery)).all()
            if q.provider == "serpapi_workday" and "Coverage Fallback Co" in (q.query or "")
        ]
    assert added == 1
    assert len(docs) == 1
    assert docs[0].enabled is False
    assert (docs[0].query or "").startswith("site:myworkdayjobs.com ")
    assert any(row["company_name"] == "Coverage Fallback Co" for row in report["alert_only_xray_fallback"])
    assert not any(row["company_name"] == "Coverage Fallback Co" for row in report["alert_only_unresolved"])
