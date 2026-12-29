"""Workable/Recruitee auto-discovery probes stay Bengaluru-engineering gated."""
from __future__ import annotations

import httpx

from app.services.auto_discovery import _board_url, _has_blr_backend_role


def test_workable_probe_requires_blr_engineering_role() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "apply.workable.com/api/v1/widget/accounts/acme" in str(request.url)
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {"title": "Backend Engineer", "city": "Bengaluru", "state": "KA", "country": "India"},
                    {"title": "Sales Manager", "city": "Bengaluru", "state": "KA", "country": "India"},
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
        ok, cnt, sample = _has_blr_backend_role("workable", "acme", client)
    assert ok is True
    assert cnt == 1
    assert "Backend Engineer" in sample
    assert _board_url("workable", "acme") == "https://apply.workable.com/acme"


def test_recruitee_probe_requires_blr_engineering_role() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith("https://acme.recruitee.com/api/offers/")
        return httpx.Response(
            200,
            json={
                "offers": [
                    {"title": "Software Engineer", "city": "Bangalore", "country": "India", "location": "Bangalore, India"},
                    {"title": "Office Manager", "city": "Bangalore", "country": "India"},
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
        ok, cnt, sample = _has_blr_backend_role("recruitee", "acme", client)
    assert ok is True
    assert cnt == 1
    assert "Software Engineer" in sample
    assert _board_url("recruitee", "acme") == "https://acme.recruitee.com"


def test_workable_jobs_host_view_slug_is_ignored() -> None:
    from app.services.ats_discovery import detect_ats_from_html

    ats, slug = detect_ats_from_html(
        '<a href="https://apply.workable.com/blue-machines-ai/">Openings</a>',
        "https://jobs.workable.com/view/abc123/backend-engineer",
    )
    assert ats == "workable"
    assert slug == "blue-machines-ai"


def test_registry_skip_slugs_are_rejected() -> None:
    calls = 0

    def handler(_r: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500)

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
        assert _has_blr_backend_role("workable", "api", client) == (False, 0, "")
        assert _has_blr_backend_role("recruitee", "www", client) == (False, 0, "")
    assert calls == 0


def test_workable_and_recruitee_reject_non_blr_and_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "missing" in url:
            return httpx.Response(404, text="not found")
        if "workable.com" in url:
            return httpx.Response(
                200,
                json={"jobs": [{"title": "Backend Engineer", "city": "Hyderabad", "state": "TS", "country": "India"}]},
            )
        return httpx.Response(
            200,
            json={"offers": [{"title": "Software Engineer", "city": "Mumbai", "country": "India", "location": "Mumbai, India"}]},
        )

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
        assert _has_blr_backend_role("workable", "hydco", client) == (False, 0, "")
        assert _has_blr_backend_role("recruitee", "mumco", client) == (False, 0, "")
        assert _has_blr_backend_role("workable", "missing", client) == (False, 0, "")
        assert _has_blr_backend_role("recruitee", "missing", client) == (False, 0, "")
