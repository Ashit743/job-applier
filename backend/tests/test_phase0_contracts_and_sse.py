"""Offline tests for Phase 0 Steps 0.4 & 0.5 (contracts/v1, ETag cache, dispatcher, GET /api/events)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

import httpx
import pytest

_TMPDIR = tempfile.mkdtemp(prefix="job_applier_phase0_contracts_")
os.environ["DATA_DIR"] = _TMPDIR
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_TMPDIR) / 'test_contracts.db').as_posix()}"

from fastapi.testclient import TestClient  # noqa: E402
from sqlmodel import Session, SQLModel, create_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.contracts import (  # noqa: E402
    CONTRACT_MODELS,
    CONTRACT_VERSION,
    FetchBatchRequest,
    FetchBatchResult,
    FetchTarget,
    RawPosting,
)
from app.main import app  # noqa: E402
from app.services import enterprise_sync, ingestion, sync_dispatcher  # noqa: E402
from app.services.app_config import get_setting  # noqa: E402


def _make_engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(eng)
    return eng

_CONTRACTS_DIR = Path(__file__).resolve().parent.parent.parent / "contracts" / "v1"


def test_contracts_v1_schemas_match_models_and_raw_posting_parity() -> None:
    # Every RawJobPosting field must exist on wire contract RawPosting
    wire_fields = set(RawPosting.model_fields.keys())
    internal_fields = set(ingestion.RawJobPosting.model_fields.keys())
    assert internal_fields <= wire_fields

    for model in CONTRACT_MODELS:
        schema_path = _CONTRACTS_DIR / f"{model.__name__}.schema.json"
        assert schema_path.exists(), f"Missing exported schema: {schema_path}"
        on_disk = json.loads(schema_path.read_text(encoding="utf-8"))
        expected = model.model_json_schema()
        expected["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        expected["$id"] = f"https://rolesignal.local/contracts/v1/{model.__name__}.schema.json"
        assert on_disk == expected, f"Schema drift detected in {schema_path.name}"


def test_sitemap_batch_restores_etag_known_urls_and_304(monkeypatch: pytest.MonkeyPatch) -> None:
    sm_url = "https://jobs.example-enterprise.test/sitemap.xml"
    seen_headers: list[dict[str, str]] = []
    seen_urls: list[str] = []
    mode = ["304"]

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        seen_headers.append(dict(request.headers))
        if str(request.url) == sm_url:
            if mode[0] == "304":
                return httpx.Response(304)
            xml = (
                "<urlset>"
                "<url><loc>https://jobs.example-enterprise.test/job/bengaluru-software-engineer-1</loc></url>"
                "<url><loc>https://jobs.example-enterprise.test/job/bengaluru-backend-engineer-2</loc></url>"
                "</urlset>"
            )
            return httpx.Response(
                200,
                text=xml,
                headers={"ETag": '"v2-etag"', "Last-Modified": "Sun, 27 Dec 2026 02:00:00 GMT"},
            )
        html = (
            '<html><head><script type="application/ld+json">'
            '{"@type":"JobPosting","title":"Backend Engineer","description":"Build scalable APIs in Bengaluru."}'
            "</script></head></html>"
        )
        return httpx.Response(200, text=html)

    real_client = httpx.Client

    def _mock_client(*args, **kwargs) -> httpx.Client:
        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(enterprise_sync.httpx, "Client", _mock_client)
    monkeypatch.setattr("app.services.http_utils.ensure_public_http_url", None, raising=False)
    monkeypatch.setattr(ingestion, "ensure_public_http_url", lambda u: u)

    portal = {
        "key": "sitemap_jsonld",
        "company_name": "ExampleEnt",
        "host": "jobs.example-enterprise.test",
        "sitemap_url": sm_url,
        "max_pages": 5,
        "label": "ExampleEnt · Sitemap JSON-LD",
        "fetcher": lambda col=None, s=None, **kw: enterprise_sync._fetch_sitemap_jsonld(
            "ExampleEnt", sm_url, max_pages=5, session=s, **kw
        ),
    }

    # 1. Conditional GET returns 304 when ETag matches
    batch_304 = enterprise_sync.fetch_enterprise_portal_batch(
        portal,
        cooldown_map={},
        sitemap_cache={sm_url: {"etag": '"v1-etag"', "last_modified": "Sat, 26 Dec 2026 00:00:00 GMT"}},
        known_urls=set(),
    )
    assert batch_304["status"] == "not_modified"
    assert seen_headers[0].get("if-none-match") == '"v1-etag"'
    assert seen_headers[0].get("if-modified-since") == "Sat, 26 Dec 2026 00:00:00 GMT"

    eng = _make_engine()
    with Session(eng) as session:
        res_304 = enterprise_sync.apply_enterprise_portal_batch(session, batch_304, profile=None)
        assert res_304["not_modified"] is True
        assert res_304["error"] is None

    # 2. HTTP 200 skips known_urls and persists new ETag via single writer thread
    mode[0] = "200"
    seen_urls.clear()
    known = {"https://jobs.example-enterprise.test/job/bengaluru-software-engineer-1"}
    batch_200 = enterprise_sync.fetch_enterprise_portal_batch(
        portal,
        cooldown_map={},
        sitemap_cache={},
        known_urls=known,
    )
    assert batch_200["status"] == "ok"
    assert "https://jobs.example-enterprise.test/job/bengaluru-software-engineer-1" not in seen_urls
    assert "https://jobs.example-enterprise.test/job/bengaluru-backend-engineer-2" in seen_urls
    assert batch_200["new_sitemap_meta"]["etag"] == '"v2-etag"'

    with Session(eng) as session:
        enterprise_sync.apply_enterprise_portal_batch(session, batch_200, profile=None)
        saved_cache = get_setting(session, "enterprise_sitemap_cache", {})
        assert saved_cache[sm_url]["etag"] == '"v2-etag"'


def test_sync_dispatcher_python_go_http_fallback_and_kafka_seam() -> None:
    req = FetchBatchRequest(
        command_id="cmd-1",
        run_id="run-1",
        targets=[
            FetchTarget(
                command_id="cmd-t1",
                target_type="ats_board",
                source_name="greenhouse",
                company_name="Acme",
                host="boards-api.greenhouse.io",
                slug="acme",
            )
        ],
    )
    sample_result = FetchBatchResult(
        command_id="cmd-t1",
        run_id="run-1",
        target_type="ats_board",
        source_name="greenhouse",
        company_name="Acme",
        host="boards-api.greenhouse.io",
        status="ok",
        raw_fetched=1,
        postings=[
            RawPosting(
                command_id="cmd-t1",
                source_name="greenhouse",
                company_name="Acme",
                title="Backend Engineer",
                apply_url="https://boards.greenhouse.io/acme/jobs/1",
            )
        ],
    )

    # Python default
    py_disp = sync_dispatcher.build_sync_dispatcher("python", python_runner=lambda _r: [sample_result])
    assert py_disp.backend_name == "python"
    assert py_disp.fetch_batch(req)[0].schema_version == CONTRACT_VERSION

    # Go HTTP happy path
    def _ok_go(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/fetch-batch"
        assert request.headers.get("x-command-id") == "cmd-1"
        body = json.loads(request.content.decode("utf-8"))
        assert body["targets"][0]["slug"] == "acme"
        return httpx.Response(200, json={"results": [sample_result.model_dump(mode="json")]})

    go_disp = sync_dispatcher.build_sync_dispatcher(
        "go_http",
        python_runner=lambda _r: [],
        go_base_url="http://127.0.0.1:8090",
        go_transport=httpx.MockTransport(_ok_go),
    )
    got = go_disp.fetch_batch(req)
    assert len(got) == 1 and got[0].postings[0].title == "Backend Engineer"

    # Go HTTP 503 fails loudly by default (NO silent fallback to Python)
    go_fail = sync_dispatcher.build_sync_dispatcher(
        "go_http",
        python_runner=lambda _r: [sample_result],
        go_base_url="http://127.0.0.1:8090",
        go_transport=httpx.MockTransport(lambda _req: httpx.Response(503)),
    )
    with pytest.raises(httpx.HTTPStatusError):
        go_fail.fetch_batch(req)

    # Kafka dispatcher is async outbox-based (sync fetch_batch explicitly disallowed)
    kafka_disp = sync_dispatcher.build_sync_dispatcher("go_kafka")
    with pytest.raises(RuntimeError):
        kafka_disp.fetch_batch(req)


def test_get_api_events_sse_stream() -> None:
    with TestClient(app) as client:
        with client.stream("GET", "/api/events?max_events=2&interval_secs=0.05") as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers.get("content-type", "")
            body = "".join(resp.iter_text())
    assert "event: task_snapshot" in body
    assert '"sync"' in body and '"gemini"' in body
