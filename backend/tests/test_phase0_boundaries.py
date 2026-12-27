"""Offline architectural boundary tests for Phase 0 Step 0.2."""
from __future__ import annotations

import ast
import os
from pathlib import Path
import tempfile

_TMPDIR = tempfile.mkdtemp(prefix="job_applier_phase0_bounds_")
os.environ["DATA_DIR"] = _TMPDIR
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_TMPDIR) / 'test_bounds.db').as_posix()}"

from fastapi.testclient import TestClient  # noqa: E402
from sqlmodel import Session, select  # noqa: E402

from app.database import engine, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Company, Job, Profile  # noqa: E402
from app.services import alert_resolver, ingestion  # noqa: E402

_APP_ROOT = Path(__file__).resolve().parent.parent / "app"


def _imported_modules(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name)
    return mods


def test_no_cross_router_imports() -> None:
    routers_dir = _APP_ROOT / "routers"
    router_names = {p.stem for p in routers_dir.glob("*.py") if p.stem != "__init__"}
    for py_file in routers_dir.glob("*.py"):
        if py_file.stem == "__init__":
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module in router_names:
                raise AssertionError(f"{py_file.name} must not import sibling router '.{node.module}'")
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app.routers."):
                raise AssertionError(f"{py_file.name} must not import sibling router '{node.module}'")


def test_serializers_is_leaf_and_services_do_not_import_alert_resolver() -> None:
    ser_mods = _imported_modules(_APP_ROOT / "serializers.py")
    assert not any("routers" in m for m in ser_mods)

    for rel in ("services/ingestion.py", "services/aggregators.py"):
        mods = _imported_modules(_APP_ROOT / rel)
        assert "alert_resolver" not in mods and not any(m.endswith(".alert_resolver") for m in mods), (
            f"{rel} must not import alert_resolver directly"
        )


def test_post_ingest_ats_hook_and_lifespan_wiring() -> None:
    init_db()
    calls: list[tuple[str, str]] = []
    prev_hook = ingestion._POST_INGEST_ATS_HOOK
    try:
        with Session(engine) as session:
            co = Company(name="HookCo", ats_type="greenhouse", board_slug="hookco", is_watchlisted=True)
            session.add(co)
            session.commit()
            session.refresh(co)

            def _fake_hook(_session: Session, url: str, company_name: str, _profile: Profile | None) -> Company:
                calls.append((url, company_name))
                return co

            ingestion.register_post_ingest_ats_hook(_fake_hook)
            profile = Profile(
                id=1,
                target_roles_json='["Backend Engineer"]',
                skills_json='["Python"]',
                preferred_locations_json='["Bengaluru"]',
            )
            session.merge(profile)
            session.commit()
            profile = session.get(Profile, 1)

            stats = ingestion.ingest_postings(
                session,
                [
                    ingestion.RawJobPosting(
                        source_name="serpapi_gjobs",
                        external_id="hk-1",
                        company_name="HookCo",
                        title="Backend Engineer",
                        location="Bengaluru, India",
                        apply_url="https://boards.greenhouse.io/hookco/jobs/42",
                        source_url="https://boards.greenhouse.io/hookco/jobs/42",
                        jd_raw="Build distributed Python backend services and REST APIs.",
                        primary_apply_kind="direct_ats",
                    )
                ],
                profile=profile,
                source_label="serpapi_gjobs",
            )
            assert stats["added"] == 1
            assert len(calls) == 1
            assert "hookco" in calls[0][0]
            saved = session.exec(select(Job).where(Job.company_name == "HookCo")).first()
            assert saved is not None and saved.company_id == co.id

        # FastAPI lifespan (composition root) wires passive_register_ats_board
        ingestion.register_post_ingest_ats_hook(None)
        with TestClient(app):
            assert ingestion._POST_INGEST_ATS_HOOK is alert_resolver.passive_register_ats_board
    finally:
        ingestion.register_post_ingest_ats_hook(prev_hook)
