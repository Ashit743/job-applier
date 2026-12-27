"""Offline regression tests for Phase 0 Step 0.1 safety & concurrency invariants."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace

import httpx
import pytest

_TMPDIR = tempfile.mkdtemp(prefix="job_applier_phase0_test_")
os.environ["DATA_DIR"] = _TMPDIR
os.environ["DATABASE_URL"] = f"sqlite:///{(Path(_TMPDIR) / 'test_phase0.db').as_posix()}"

from sqlmodel import Session  # noqa: E402

from app.database import engine, init_db  # noqa: E402
from app.models import Job, Profile  # noqa: E402
from app.services import aggregators, ats_discovery, auto_discovery, enterprise_sync, jd_enricher, tailoring  # noqa: E402
from app.services.http_utils import SyncHostPacer, eightfold_portal_target, is_eightfold_host  # noqa: E402
from app.services.ingestion import clear_domain_cooldown, is_domain_in_cooldown, trip_domain_cooldown  # noqa: E402


def _dummy_profile() -> Profile:
    return Profile(
        id=1,
        full_name="Test Candidate",
        current_title="Backend Engineer",
        current_company="Acme",
        years_experience=4,
        summary="Builds scalable APIs.",
        notice_period="30 days",
    )


def _dummy_job(apply_url: str = "https://jobs.kraftheinz.com/careers/job/12345") -> Job:
    return Job(
        id=1,
        company_name="Kraft Heinz",
        title="Backend Engineer",
        location="Bengaluru, India",
        work_mode="hybrid",
        apply_url=apply_url,
        canonical_url=apply_url,
        dedup_hash=f"dedup-{apply_url}",
        primary_apply_kind="direct_ats",
        source="eightfold_pcsx",
        external_id="12345",
        jd_raw="Short stub.",
    )


def test_tailoring_gemini_uses_rate_limit_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    events: list[str] = []
    real_client = httpx.Client

    def _deny_slot() -> bool:
        events.append("slot_denied")
        return False

    class _ExplodingClient:
        def __init__(self, *args, **kwargs) -> None:
            events.append("http_called")
            raise AssertionError("HTTP client must not be called when Gemini slot is denied")

    monkeypatch.setattr(tailoring, "acquire_gemini_slot", _deny_slot)
    monkeypatch.setattr(tailoring.httpx, "Client", _ExplodingClient)

    res = tailoring._call_llm_tailor(
        {"provider": "gemini"},
        profile=_dummy_profile(),
        job=_dummy_job(),
        bullets=["Scaled API throughput 3x"],
        matched=["Python"],
        missing=[],
    )
    assert res is None
    assert events == ["slot_denied"]

    events.clear()

    def _allow_slot() -> bool:
        events.append("slot_acquired")
        return True

    def _handler(request: httpx.Request) -> httpx.Response:
        events.append("http_called")
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": '{"tailored_summary":"Summary.","cover_letter":"Letter.","highlighted_bullets":["Scaled API"]}'
                                }
                            ]
                        }
                    }
                ]
            },
        )

    def _mock_client(*args, **kwargs) -> httpx.Client:
        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(tailoring, "acquire_gemini_slot", _allow_slot)
    monkeypatch.setattr(tailoring.httpx, "Client", _mock_client)

    res2 = tailoring._call_llm_tailor(
        {"provider": "gemini"},
        profile=_dummy_profile(),
        job=_dummy_job(),
        bullets=["Scaled API throughput 3x"],
        matched=["Python"],
        missing=[],
    )
    assert res2 is not None
    assert res2["tailored_summary"] == "Summary."
    assert events == ["slot_acquired", "http_called"]


def test_auto_discovery_blocks_ssrf_redirect_and_respects_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    init_db()
    requested_urls: list[str] = []

    def _public_stub(url: str) -> str:
        if "127.0.0.1" in url or "localhost" in url:
            raise ValueError("Blocked non-public URL")
        return url

    monkeypatch.setattr(auto_discovery, "ensure_public_http_url", _public_stub)

    def _redirect_handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/internal"})

    with httpx.Client(transport=httpx.MockTransport(_redirect_handler), follow_redirects=False) as client:
        ok, cnt, sample = auto_discovery._has_blr_backend_role("greenhouse", "acme", client)
    assert (ok, cnt, sample) == (False, 0, "")
    assert len(requested_urls) == 1
    assert "127.0.0.1" not in requested_urls[0]

    # 429 trips cooldown and subsequent probe skips network completely
    requested_urls.clear()
    with Session(engine) as session:
        clear_domain_cooldown(session, "boards-api.greenhouse.io")

        def _rl_handler(request: httpx.Request) -> httpx.Response:
            requested_urls.append(str(request.url))
            return httpx.Response(429)

        with httpx.Client(transport=httpx.MockTransport(_rl_handler), follow_redirects=False) as client:
            assert auto_discovery._has_blr_backend_role("greenhouse", "acme", client, session=session) == (False, 0, "")
            assert is_domain_in_cooldown(session, "boards-api.greenhouse.io") is not None
            assert len(requested_urls) == 1
            assert auto_discovery._has_blr_backend_role("greenhouse", "acme", client, session=session) == (False, 0, "")
            assert len(requested_urls) == 1

        clear_domain_cooldown(session, "boards-api.greenhouse.io")

        # auto_audit_registries also honors cooldown & blocks SSRF redirect
        trip_domain_cooldown(session, "raw.githubusercontent.com", status_code=429, hours=1, reason="test")
        skipped = auto_discovery.auto_audit_registries(session, _dummy_profile(), force=True)
        assert skipped["skipped"] is True
        clear_domain_cooldown(session, "raw.githubusercontent.com")

        real_client = httpx.Client

        def _mock_reg_client(*args, **kwargs) -> httpx.Client:
            kwargs["transport"] = httpx.MockTransport(_redirect_handler)
            return real_client(*args, **kwargs)

        monkeypatch.setattr(auto_discovery.httpx, "Client", _mock_reg_client)
        requested_urls.clear()
        blocked = auto_discovery.auto_audit_registries(session, _dummy_profile(), force=True)
        assert blocked["skipped"] is True
        assert len(requested_urls) == 1
        assert "127.0.0.1" not in requested_urls[0]


def test_probe_secondary_ats_slug_validates_url_and_blocks_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def _validator(url: str) -> str:
        if "freshteam" in url:
            raise ValueError("blocked by SSRF validator")
        return url

    def _handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if "breezy.hr" in str(request.url):
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/admin"})
        if "teamtailor.com" in str(request.url):
            return httpx.Response(200, text="<rss><item>Backend Engineer</item></rss>")
        return httpx.Response(404)

    monkeypatch.setattr(ats_discovery, "ensure_public_http_url", _validator)
    with httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=False) as client:
        found = ats_discovery.probe_secondary_ats_slug("acme", client)

    assert all("freshteam" not in u for u in seen)
    assert all("127.0.0.1" not in u for u in seen)
    assert [(ats, cnt) for ats, cnt, _url in found] == [("teamtailor", 1)]


def test_serpapi_quota_uses_safe_get_and_respects_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    init_db()
    monkeypatch.setenv("SERPAPI_API_KEY", "test-serp-key")
    with aggregators._SERPAPI_QUOTA_LOCK:
        aggregators._SERPAPI_QUOTA_CACHE.update({"fetched_at": 0.0, "used": None, "limit": 250, "reset_at": None})

    calls: list[str] = []

    def _redirect_handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/secret"})

    real_client = httpx.Client

    def _mock_client(*args, **kwargs) -> httpx.Client:
        kwargs["transport"] = httpx.MockTransport(_redirect_handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(aggregators, "ensure_public_http_url", lambda u: (_ for _ in ()).throw(ValueError("non-public")) if "127.0.0.1" in u else u)
    monkeypatch.setattr(aggregators.httpx, "Client", _mock_client)

    with Session(engine) as session:
        trip_domain_cooldown(session, "serpapi.com", status_code=429, hours=1, reason="test")
        aggregators._get_real_serpapi_quota(session)
        assert calls == []

        clear_domain_cooldown(session, "serpapi.com")
        aggregators._get_real_serpapi_quota(session)
        assert len(calls) == 1
        assert "127.0.0.1" not in calls[0]


def test_jsearch_quota_cache_thread_safety() -> None:
    errors: list[Exception] = []
    barrier = threading.Barrier(8)

    def _worker(tid: int) -> None:
        try:
            barrier.wait()
            for i in range(150):
                limit = 200 + (tid % 3) * 50
                remaining = (i + tid) % (limit + 1)
                fake_resp = SimpleNamespace(
                    headers={
                        "x-ratelimit-requests-remaining": str(remaining),
                        "x-ratelimit-requests-limit": str(limit),
                    }
                )
                aggregators._record_jsearch_headers(fake_resp, session=None)  # type: ignore[arg-type]
                with aggregators._JSEARCH_QUOTA_LOCK:
                    snap = dict(aggregators._JSEARCH_QUOTA_CACHE)
                assert snap["used"] is not None and snap["remaining"] is not None
                assert snap["used"] + snap["remaining"] == snap["limit"]
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(idx,)) for idx in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []


def test_eightfold_registry_parity_and_sync_jitter() -> None:
    portals = enterprise_sync.get_enterprise_portals()
    eightfold_portals = [p for p in portals if p["key"] == "eightfold_pcsx"]
    assert len(eightfold_portals) >= 12
    for p in eightfold_portals:
        host = p["host"]
        company = p["company_name"]
        assert is_eightfold_host(host), f"Missing from EIGHTFOLD_HOSTS: {host}"
        target = eightfold_portal_target(f"https://{host}/careers/job/12345", company)
        assert target is not None, f"Missing from EIGHTFOLD_PORTAL_DOMAINS: {host} ({company})"
        if company == "Qualitrol":
            assert target[1] == "ralliant.com"

    # Deterministic SyncHostPacer test (fake clock + sleep recorder)
    now = [100.0]
    sleeps: list[float] = []

    def _clock() -> float:
        return now[0]

    def _sleep(secs: float) -> None:
        sleeps.append(secs)
        now[0] += secs

    pacer = SyncHostPacer(
        eightfold_pace_range=(2.5, 4.5),
        sleep_fn=_sleep,
        clock_fn=_clock,
        rand_fn=lambda lo, hi: 3.25,
    )
    with pacer.acquire("jobs.kraftheinz.com"):
        now[0] += 0.1
    with pacer.acquire("jobs.kraftheinz.com"):
        now[0] += 0.1
    with pacer.acquire("paypal.eightfold.ai"):
        now[0] += 0.1
    assert sleeps == [pytest.approx(3.25)]

    # Verify try_enrich_single_job paces jobs.kraftheinz.com and resolves its domain
    init_db()
    requested: list[str] = []
    sleeps.clear()
    now[0] = 200.0

    def _ef_handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, json={"data": {"jobDescription": "<p>" + ("Great backend role " * 15) + "</p>"}})

    with Session(engine) as session:
        with httpx.Client(transport=httpx.MockTransport(_ef_handler)) as client:
            j1 = _dummy_job("https://jobs.kraftheinz.com/careers/job/111")
            j1.id = None
            j1.external_id = "111"
            j2 = _dummy_job("https://jobs.kraftheinz.com/careers/job/222")
            j2.id = None
            j2.external_id = "222"
            jd_enricher.try_enrich_single_job(session, j1, _dummy_profile(), client_override=client, pacer=pacer)
            jd_enricher.try_enrich_single_job(session, j2, _dummy_profile(), client_override=client, pacer=pacer)
    assert len(requested) == 2
    assert all("domain=kraftheinz.com" in u for u in requested)
    assert len(sleeps) == 1
    assert 2.5 <= sleeps[0] <= 4.5
