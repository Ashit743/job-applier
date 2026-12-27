"""Phase 1.6 integration test: Python GoHttpSyncDispatcher <-> real compiled fetcher.exe."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

import httpx
import pytest

_TMPDIR = tempfile.mkdtemp(prefix="job_applier_phase1_int_")
os.environ["DATA_DIR"] = _TMPDIR
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_TMPDIR) / 'test_p1.db').as_posix()}"

from sqlmodel import Session, SQLModel, create_engine, select  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.contracts import CONTRACT_VERSION, FetchBatchResult, RawPosting  # noqa: E402
from app.models import Company, Job, Profile  # noqa: E402
from app.services import ats_sync, sync_dispatcher  # noqa: E402


def _make_engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(eng)
    return eng

_FETCHER_BIN = (
    Path(__file__).resolve().parent.parent.parent / "services" / "fetcher-go" / "bin" / "fetcher.exe"
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.skipif(not _FETCHER_BIN.exists(), reason="fetcher.exe not built yet")
def test_python_calls_real_go_fetcher_binary_loopback() -> None:
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "FETCHER_ADDR": f"127.0.0.1:{port}", "FETCHER_MAX_WORKERS": "4"}
    proc = subprocess.Popen(
        [str(_FETCHER_BIN)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        # Wait up to 5s for /healthz
        deadline = time.monotonic() + 5.0
        healthy = False
        while time.monotonic() < deadline:
            try:
                r = httpx.get(f"{base_url}/healthz", timeout=0.5)
                if r.status_code == 200:
                    assert r.json()["service"] == "fetcher-go"
                    assert r.json()["contracts_version"] == CONTRACT_VERSION
                    healthy = True
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        assert healthy, "Go fetcher binary did not become healthy in time"

        # Send a real batch that exercises cooldown, invalid slug, and blocked host (ZERO internet calls!)
        snaps = [
            {"id": 1, "name": "CoolCo", "ats_type": "greenhouse", "board_slug": "coolco"},
            {"id": 2, "name": "BadSlugCo", "ats_type": "lever", "board_slug": "../evil"},
            {"id": 3, "name": "BlockedCo", "ats_type": "workday", "board_slug": "acme"},
        ]
        req = sync_dispatcher.ats_snaps_to_request(
            "run-int-1",
            snaps,
            {"boards-api.greenhouse.io": "2026-12-27T12:00:00Z"},
        )
        disp = sync_dispatcher.build_sync_dispatcher("go_http", go_base_url=base_url)
        results = disp.fetch_batch(req)
        assert len(results) == 3
        assert results[0].status == "cooldown"
        assert results[0].run_id == "run-int-1"
        assert results[1].status == "error" and results[1].error_type == "invalid_target"
        assert results[2].status == "error" and results[2].error_type == "invalid_target"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_go_result_ingests_cleanly_into_sqlite() -> None:
    eng = _make_engine()
    with Session(eng) as session:
        profile = Profile(
            id=1,
            target_roles_json='["Backend Engineer"]',
            skills_json='["Go", "Python"]',
            preferred_locations_json='["Bengaluru"]',
        )
        session.merge(profile)
        co = Company(name="GoWireCo", ats_type="greenhouse", board_slug="gowireco", is_watchlisted=True)
        session.add(co)
        session.commit()
        session.refresh(co)
        profile = session.get(Profile, 1)

        snap = {"id": co.id, "name": co.name, "ats_type": "greenhouse", "board_slug": "gowireco"}
        go_res = FetchBatchResult(
            command_id="cmd-1",
            run_id="run-1",
            target_type="ats_board",
            source_name="greenhouse",
            company_name="GoWireCo",
            host="boards-api.greenhouse.io",
            status="ok",
            raw_fetched=1,
            postings=[
                RawPosting(
                    command_id="cmd-1",
                    source_name="greenhouse",
                    external_id="gw-42",
                    company_name="GoWireCo",
                    title="Backend Engineer II",
                    location="Bengaluru, India",
                    work_mode="hybrid",
                    apply_url="https://boards.greenhouse.io/gowireco/jobs/42",
                    source_url="https://boards.greenhouse.io/gowireco/jobs/42",
                    jd_raw="Build scalable distributed backend services in Go and Python.",
                    ats_type="greenhouse",
                    primary_apply_kind="direct_ats",
                )
            ],
        )
        batch = sync_dispatcher.result_to_ats_batch(snap, go_res)
        stats = ats_sync.apply_company_board_batch(session, co, batch, profile=profile)
        assert stats["added"] == 1
        saved = session.exec(select(Job).where(Job.company_name == "GoWireCo")).first()
        assert saved is not None and saved.external_id == "gw-42"
