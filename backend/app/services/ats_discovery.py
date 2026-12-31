import re
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser
import httpx
from sqlmodel import Session

from ..models import Company
from .http_utils import NEVER_FETCH_HOSTS, safe_http_get
from .ingestion import ensure_public_http_url, is_domain_in_cooldown, trip_domain_cooldown

ATS_LINK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:-api)?\.greenhouse\.io/(?:v1/boards/)?([a-zA-Z0-9._-]+)", re.I)),
    ("lever", re.compile(r"jobs\.lever\.co/([a-zA-Z0-9._-]+)", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([a-zA-Z0-9._-]+)", re.I)),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([a-zA-Z0-9._-]+)", re.I)),
    ("workable", re.compile(r"(?:apply|jobs)\.workable\.com/(?:api/v1/widget/accounts/)?([a-zA-Z0-9._-]+)", re.I)),
    ("recruitee", re.compile(r"([a-zA-Z0-9-]+)\.recruitee\.com", re.I)),
    ("teamtailor", re.compile(r"([a-zA-Z0-9-]+)\.teamtailor\.com", re.I)),
    ("breezy", re.compile(r"([a-zA-Z0-9-]+)\.breezy\.hr", re.I)),
    ("personio", re.compile(r"([a-zA-Z0-9-]+)\.jobs\.personio\.(?:de|com)", re.I)),
    ("bamboohr", re.compile(r"([a-zA-Z0-9-]+)\.bamboohr\.com/careers", re.I)),
    ("freshteam", re.compile(r"([a-zA-Z0-9-]+)\.freshteam\.com", re.I)),
    ("workday", re.compile(r"([a-zA-Z0-9-]+\.wd\d+\.myworkdayjobs\.com/[a-zA-Z0-9_-]+)", re.I)),
]


def probe_secondary_ats_slug(slug: str, client: httpx.Client) -> list[tuple[str, int, str]]:
    """Probe public unauthenticated feeds for teamtailor, breezy, personio, bamboohr, and freshteam."""
    s = (slug or "").strip().lower()
    if not s or not re.match(r"^[a-z0-9][a-z0-9-]{1,60}$", s):
        return []
    probes = (
        ("freshteam", f"https://{s}.freshteam.com/api/job_postings"),
        ("breezy", f"https://{s}.breezy.hr/json"),
        ("personio", f"https://{s}.jobs.personio.de/xml"),
        ("teamtailor", f"https://{s}.teamtailor.com/jobs.rss"),
        ("bamboohr", f"https://{s}.bamboohr.com/careers/list"),
    )
    found: list[tuple[str, int, str]] = []
    for ats, url in probes:
        try:
            r = safe_http_get(
                client,
                url,
                max_redirects=0,
                blocked_hosts=NEVER_FETCH_HOSTS,
                url_validator=ensure_public_http_url,
                timeout=5.0,
            )
            if r.status_code != 200:
                continue
            cnt = 0
            if ats in {"freshteam", "breezy"} and r.text.strip().startswith("["):
                cnt = len(r.json())
            elif ats == "personio":
                cnt = r.text.count("<position>")
            elif ats == "teamtailor":
                cnt = r.text.count("<item>")
            elif ats == "bamboohr" and r.text.strip().startswith("{"):
                cnt = len(r.json().get("result") or [])
            if cnt > 0:
                found.append((ats, cnt, url))
        except (httpx.HTTPError, ValueError):
            continue
    return found


def detect_ats_from_html(html_text: str, page_url: str = "") -> tuple[str, str]:
    """Scan a careers page URL + HTML for known ATS links/iframes and return (ats_type, board_slug)."""
    blob = f"{page_url}\n{html_text or ''}"
    skip = {"embed", "api", "v1", "jobs", "careers", "www", "view", "j", "job", "apply"}
    for ats_type, pattern in ATS_LINK_PATTERNS:
        for m in pattern.finditer(blob):
            slug = m.group(1).strip().strip("/")
            if slug.lower() not in skip:
                return ats_type, slug
    return "custom", ""


def _robots_allowed(client: httpx.Client, url: str) -> bool:
    parts = urlsplit(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    try:
        r = safe_http_get(client, robots_url, max_redirects=3, timeout=6.0)
        if r.status_code != 200:
            return True
        rp = RobotFileParser()
        rp.parse(r.text.splitlines())
        return rp.can_fetch("JobApplierLocal", url)
    except (httpx.HTTPError, ValueError):
        return True


def is_slug_plausible_for_company(company_name: str, slug: str, api_org_name: str = "") -> bool:
    """Reject third-party/vendor ATS slugs that bear no canonical similarity to the target company."""
    def _clean(s: str) -> str:
        c = re.sub(r"[^a-z0-9]+", "", (s or "").lower())
        return re.sub(r"(?:global|solution|solutions|center|centre|india|inc|ltd|limited|llc|corp|pvt|private|jobboard|careers|technologies|technology|software)$", "", c) or c
    a = _clean(company_name)
    b = _clean(api_org_name or slug)
    if not a or not b:
        return False
    if a == b:
        return True
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) >= 4 and shorter in longer and (len(shorter) / max(len(longer), 1)) >= 0.45:
        return True
    aw = [w for w in re.split(r"[^a-z0-9]+", (company_name or "").lower()) if w and len(w) >= 3]
    bw = [w for w in re.split(r"[^a-z0-9]+", (api_org_name or slug or "").lower()) if w and len(w) >= 3]
    if aw and bw and aw[0] == bw[0] and aw[0] not in {"the", "new", "one", "get", "my", "our", "global", "tech", "india"}:
        return True
    return False


def discover_company_ats(session: Session, company: Company) -> dict[str, object]:
    """Inspect a company's public careers URL (once, respecting robots.txt) to detect its ATS & slug."""
    target_url = (company.careers_url or company.website or "").strip()
    if not target_url:
        return {"detected": False, "ats_type": company.ats_type, "board_slug": company.board_slug, "message": "Add a careers URL or website first."}

    # Direct URL check first (no network needed!)
    ats_type, slug = detect_ats_from_html("", target_url)
    if ats_type != "custom" and slug:
        company.ats_type = ats_type
        company.board_slug = slug
        session.add(company)
        session.commit()
        return {"detected": True, "ats_type": ats_type, "board_slug": slug, "message": f"Detected {ats_type} (slug: {slug}) from URL."}

    try:
        safe_url = ensure_public_http_url(target_url)
    except ValueError as exc:
        return {"detected": False, "ats_type": company.ats_type, "board_slug": company.board_slug, "message": str(exc)}

    host = urlsplit(safe_url).netloc.lower()
    cd = is_domain_in_cooldown(session, host)
    if cd:
        return {"detected": False, "ats_type": company.ats_type, "board_slug": company.board_slug, "message": f"Domain '{host}' is in cooldown until {cd.cooldown_until.isoformat()}."}

    try:
        with httpx.Client(timeout=12.0, follow_redirects=False, headers={"User-Agent": "JobApplierLocal/1.0"}) as client:
            if not _robots_allowed(client, safe_url):
                return {"detected": False, "ats_type": company.ats_type, "board_slug": company.board_slug, "message": f"robots.txt disallows fetching {safe_url}."}
            resp = safe_http_get(client, safe_url, max_redirects=4)
            if resp.status_code in (429, 403):
                trip_domain_cooldown(session, host, status_code=resp.status_code, hours=12, reason=f"HTTP {resp.status_code}")
                return {"detected": False, "ats_type": company.ats_type, "board_slug": company.board_slug, "message": f"Site returned HTTP {resp.status_code}; added cooldown and stopped."}
            resp.raise_for_status()
            ats_type, slug = detect_ats_from_html(resp.text[:250_000], str(resp.url))
    except (httpx.HTTPError, ValueError) as exc:
        return {"detected": False, "ats_type": company.ats_type, "board_slug": company.board_slug, "message": f"Could not inspect {safe_url}: {exc}"}

    if ats_type != "custom" and slug:
        if ats_type in {"greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee"} and not is_slug_plausible_for_company(company.name, slug):
            return {
                "detected": False,
                "ats_type": company.ats_type,
                "board_slug": company.board_slug,
                "message": f"Ignored {ats_type} link '{slug}' because it does not match company '{company.name}'.",
            }
        company.ats_type = ats_type
        company.board_slug = slug
        session.add(company)
        session.commit()
        return {"detected": True, "ats_type": ats_type, "board_slug": slug, "message": f"Detected {ats_type} (slug: {slug})."}

    return {
        "detected": False,
        "ats_type": "custom",
        "board_slug": "",
        "message": "No known ATS link found on landing page — try the polite JSON-LD sitemap crawl or Google Jobs aggregator.",
    }
