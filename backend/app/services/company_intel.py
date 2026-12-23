from datetime import datetime, timezone
import hashlib
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from .scoring import parse_structured_requirements

if TYPE_CHECKING:
    from .app_config import PersonalConfig

# Populated strictly from SQLite via company_catalog.refresh_company_catalog_cache()
HEALTHCARE_COMPANY_NAMES: tuple[str, ...] = ()
TEAM_DOMAIN_OVERRIDES: dict[str, str] = {}
COMPANY_ALIASES: dict[str, str] = {}
_PROFILES: dict[str, dict[str, Any]] = {}


def set_company_intel_catalog(
    *,
    healthcare_names: list[str],
    team_domains: dict[str, str],
    aliases: dict[str, str],
    profiles: dict[str, dict[str, Any]],
) -> None:
    global HEALTHCARE_COMPANY_NAMES, TEAM_DOMAIN_OVERRIDES, COMPANY_ALIASES, _PROFILES
    HEALTHCARE_COMPANY_NAMES = tuple(healthcare_names)
    TEAM_DOMAIN_OVERRIDES = dict(team_domains)
    COMPANY_ALIASES = dict(aliases)
    _PROFILES = dict(profiles)


HEALTHCARE_JD_TERMS: tuple[str, ...] = (
    "hl7", "fhir", "hipaa", "gxp", "fda", "21 cfr", "clinical trial", "clinical data",
    "emr", "ehr", "electronic health", "electronic medical", "medical device", "medtech",
    "medical diagnostics", "clinical diagnostics", "pharma", "pharmaceutical", "biotech",
    "biopharma", "life sciences", "oncology", "genomics", "telehealth", "telemedicine",
    "patient monitoring", "digital health", "healthtech", "dicom",
)

DOMAIN_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("gaming", ("scopely", "take-two", "gameskraft", "zynga", "roblox", "unity", "dream11")),
    ("fintech", ("stripe", "razorpay", "phonepe", "cred", "groww", "paytm", "paypal", "visa", "mastercard", "airwallex", "bureau", "juspay", "zeta", "nium", "payoneer", "earnin", "fampay", "coinbase", "jpmorgan", "morgan stanley", "point72", "goldman sachs", "aiprise")),
    ("devtools", ("coderabbit", "gitlab", "harness", "kong", "jfrog", "twilio", "vonage", "temporal", "clickhouse", "n8n", "plane", "composio", "postman", "browserstack", "karat", "zapier")),
    ("ai", ("openai", "anthropic", "together ai", "cognition", "glean", "sarvam ai", "harvey", "observe.ai", "kognitos", "avoca", "nvidia")),
    ("security", ("okta", "zscaler", "netskope", "rubrik", "wiz", "ping identity", "onetrust", "recorded future", "blackduck", "commvault")),
    ("data_cloud", ("databricks", "snowflake", "datadog", "new relic", "sumo logic", "elastic", "mongodb", "neo4j", "yugabyte", "starburst", "fivetran", "hevo data", "celonis", "mixpanel")),
    ("commerce", ("amazon", "swiggy", "zepto", "meesho", "grab", "coupang", "booking", "airbnb", "navan", "headout", "toast", "roku", "duolingo", "tekion", "pubmatic")),
)


def detect_healthcare_edge(
    company_name: str,
    title: str = "",
    jd_raw: str = "",
    *,
    enabled: bool | None = None,
    cfg: "PersonalConfig | None" = None,
) -> tuple[bool, list[str]]:
    """Badge-only detector for Healthcare / Pharma / MedTech domain alignment (zero score impact)."""
    hc_on = enabled if enabled is not None else (cfg.healthcare_badge_enabled if cfg is not None else True)
    if not hc_on:
        return False, []
    co_low = (company_name or "").strip().lower()
    hits: list[str] = []
    if any(k in co_low for k in HEALTHCARE_COMPANY_NAMES):
        hits.append("Healthcare/Pharma org")
    blob = f"{title}\n{(jd_raw or '')[:8000]}".lower()
    upper_terms = {"hl7", "fhir", "hipaa", "fda", "emr", "ehr", "gxp", "dicom"}
    for term in HEALTHCARE_JD_TERMS:
        if len(term) <= 4:
            if re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", blob):
                hits.append(term.upper() if term in upper_terms else term)
        elif term in blob:
            hits.append(term.upper() if term in upper_terms else term)
    deduped: list[str] = []
    for h in hits:
        if h not in deduped:
            deduped.append(h)
    return bool(deduped), deduped[:6]


def infer_company_domain(company_name: str, notes: str = "") -> str:
    """Assign a lightweight domain tag to keep large watchlists organized."""
    blob = f"{company_name} {notes}".lower()
    if any(k in blob for k in HEALTHCARE_COMPANY_NAMES):
        return "healthcare"
    for tag, kws in DOMAIN_KEYWORDS:
        if any(k in blob for k in kws):
            return tag
    if any(k in blob for k in ("health", "pharma", "medtech", "biotech", "life science")):
        return "healthcare"
    return "saas"


_CORP_SUFFIX_RE = re.compile(
    r"(?:,?\s+(?:inc\.?|incorporated|llc|llp|ltd\.?|limited|pvt\.?\s*ltd\.?|private\s+limited|corp\.?|corporation|plc|co\.?|technologies|technology|software|systems|solutions|india|global|careers|group))+$",
    re.I,
)


def canonicalize_company_name(name: str) -> str:
    """Resolve aliases & strip corporate suffixes for consistent entity resolution and dedup."""
    raw = re.sub(r"\s+", " ", (name or "").strip()).lower()
    raw = re.sub(r"[^a-z0-9.&+ -]", "", raw).strip()
    if not raw:
        return ""
    if raw in COMPANY_ALIASES:
        return COMPANY_ALIASES[raw]
    stripped = _CORP_SUFFIX_RE.sub("", raw).strip(" .,-")
    if stripped in COMPANY_ALIASES:
        return COMPANY_ALIASES[stripped]
    return stripped or raw


def compute_jd_shingles(jd_raw: str, n: int = 5) -> set[str]:
    """Token n-gram shingles over normalized substantive JDs (>=350 chars) for near-duplicate clustering."""
    tokens = re.findall(r"[a-z0-9]+", (jd_raw or "").lower())
    if len(tokens) < 55:
        return set()
    return {" ".join(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def jd_jaccard_similarity(jd_a: str, jd_b: str, *, n: int = 5) -> float:
    sa = compute_jd_shingles(jd_a, n=n)
    sb = compute_jd_shingles(jd_b, n=n)
    if not sa or not sb:
        return 0.0
    union = len(sa | sb)
    return (len(sa & sb) / union) if union else 0.0


def compute_jd_fingerprint(company_name: str, jd_raw: str) -> str:
    """Normalized SHA-256 prefix over the full substantive JD (>=350 chars) so shared 'About us' intros never collide."""
    body = re.sub(r"[^a-z0-9]+", " ", (jd_raw or "").lower()).strip()
    if len(body) < 350:
        return ""
    co_norm = re.sub(r"[^a-z0-9]+", "", canonicalize_company_name(company_name))
    return hashlib.sha256(f"{co_norm}|{body}".encode("utf-8")).hexdigest()[:24]

def lookup_company_profile(company_name: str) -> dict[str, Any] | None:
    low = (company_name or "").strip().lower()
    if not low:
        return None
    if low in _PROFILES:
        return _PROFILES[low]
    for key, val in _PROFILES.items():
        if key in low:
            return val
    return None


def classify_jd_completeness(jd_raw: str, *, min_full_stub_chars: int = 300) -> str:
    n = len((jd_raw or "").strip())
    if n < min_full_stub_chars:
        return "short"
    if n < 1000:
        return "teaser"
    return "full"


def compute_freshness_flag(
    date_posted: datetime | None,
    discovered_at: datetime | None = None,
    *,
    fresh_days: int = 3,
    evergreen_days: int = 60,
) -> str:
    """Honest posting age flag (never fabricates date_posted)."""
    if date_posted is None:
        return "undated"
    dt = date_posted if date_posted.tzinfo else date_posted.replace(tzinfo=timezone.utc)
    age_days = max(0, (datetime.now(timezone.utc) - dt).days)
    if age_days <= fresh_days:
        return "fresh_3d"
    if age_days <= 7:
        return "recent_7d"
    if age_days <= 21:
        return "active_21d"
    if age_days <= evergreen_days:
        return "aging_60d"
    return "evergreen_60d_plus"


def detect_notice_flag(jd_raw: str) -> str:
    low = (jd_raw or "").lower()
    if re.search(
        r"(immediate joiner|join immediately|immediate\s*[-–]?\s*15\s*days|max(?:imum)?\s*(?:15|30)\s*days|0\s*[-–]\s*(?:15|30)\s*days|notice.{0,25}(?:15|30)\s*days)",
        low,
    ):
        return "immediate_30d"
    if re.search(r"(60\s*days?|90\s*days?|notice period.{0,20}(?:60|90))", low):
        return "standard_60d_ok"
    return "not_stated"


def build_referral_search_url(company_name: str) -> str:
    clean_co = (company_name or "").strip().replace('"', "")
    query = f'"{clean_co}" Bengaluru ("Software Engineer" OR "Engineering Manager")'
    return f"https://www.linkedin.com/search/results/people/?keywords={quote(query, safe='')}&origin=SWITCH_SEARCH_VERTICAL"


def build_job_enrichment(
    *,
    company_name: str,
    jd_raw: str,
    salary_text: str = "",
    title: str = "",
    date_posted: datetime | None = None,
    discovered_at: datetime | None = None,
    location_confidence: str = "",
    date_source: str = "",
    repost_count: int = 0,
    seen_count: int = 1,
    existing: dict[str, Any] | None = None,
    ai_verdict: dict[str, Any] | None = None,
    cfg: "PersonalConfig | None" = None,
) -> dict[str, Any]:
    """Assemble structured company/comp/notice/freshness/requirements enrichment without touching Scoring v5."""
    base = dict(existing or {})
    cp = lookup_company_profile(company_name)
    min_jd_chars = int(cfg.min_jd_chars_for_ai) if cfg is not None else 300
    fresh_days = int(cfg.fresh_days) if cfg is not None else 3
    evergreen_days = int(cfg.direct_ats_ttl_days) if cfg is not None else 60
    completeness = classify_jd_completeness(jd_raw, min_full_stub_chars=min_jd_chars)
    notice = (ai_verdict or {}).get("notice_flag") or base.get("notice_flag") or detect_notice_flag(jd_raw)
    if notice not in {"immediate_30d", "standard_60d_ok", "not_stated"}:
        notice = detect_notice_flag(jd_raw)

    comp_band = ""
    comp_tier = "unverified"
    comp_source = "none"
    if salary_text and salary_text.strip():
        comp_band = salary_text.strip()
        comp_source = "jd_listed"
    elif cp:
        comp_band = str(cp.get("band") or "")
        comp_tier = str(cp.get("comp_tier") or "unverified")
        comp_source = "est_band"
    if cp and comp_source == "jd_listed":
        comp_tier = str(cp.get("comp_tier") or "unverified")

    est_25l_plus = comp_tier in {"tier1_35_plus", "strong_tier2_25_42", "tier2_25_45"}
    freshness = (
        compute_freshness_flag(date_posted, discovered_at, fresh_days=fresh_days, evergreen_days=evergreen_days)
        if (date_posted is not None or "freshness_flag" not in base)
        else str(base.get("freshness_flag") or "undated")
    )
    eff_repost = int(repost_count or 0)
    evergreen_risk = False
    evergreen_reason = ""
    if eff_repost >= 2:
        evergreen_risk = True
        evergreen_reason = f"Reposted {eff_repost}×"
    elif freshness == "evergreen_60d_plus":
        evergreen_risk = True
        evergreen_reason = f"Open >{evergreen_days} days"
    parsed_req = parse_structured_requirements(title, jd_raw, ai_verdict) if (title or jd_raw) else (base.get("parsed_requirements") or {})
    hc_edge, hc_terms = detect_healthcare_edge(company_name, title, jd_raw, cfg=cfg)
    co_low = (company_name or "").strip().lower()
    override_domain = next((v for k, v in TEAM_DOMAIN_OVERRIDES.items() if k in co_low), "")
    team_domain = override_domain or (ai_verdict or {}).get("team_domain") or base.get("team_domain", "")

    return {
        **base,
        "jd_completeness": completeness,
        "jd_chars": len((jd_raw or "").strip()),
        "freshness_flag": freshness,
        "comp_tier": comp_tier,
        "comp_band_lpa": comp_band,
        "comp_source": comp_source,
        "est_25l_plus": est_25l_plus,
        "known_stacks": (cp or {}).get("stacks", []),
        "interview_style": (cp or {}).get("style", ""),
        "notice_flag": notice,
        "apply_timing": (ai_verdict or {}).get("apply_timing") or base.get("apply_timing", ""),
        "team_domain": team_domain,
        "healthcare_edge": hc_edge,
        "healthcare_terms": hc_terms,
        "comp_hint": (ai_verdict or {}).get("comp_hint") or base.get("comp_hint", ""),
        "must_have_skills": (ai_verdict or {}).get("must_have_skills") or base.get("must_have_skills", []),
        "dealbreakers": (ai_verdict or {}).get("dealbreakers") or base.get("dealbreakers", []),
        "best_resume_story": (ai_verdict or {}).get("best_resume_story") or base.get("best_resume_story", ""),
        "parsed_requirements": parsed_req,
        "location_confidence": location_confidence or str(base.get("location_confidence") or ""),
        "date_source": date_source or str(base.get("date_source") or ("api" if date_posted is not None else "none")),
        "evergreen_risk": evergreen_risk,
        "evergreen_reason": evergreen_reason,
        "referral_search_url": build_referral_search_url(company_name),
    }
