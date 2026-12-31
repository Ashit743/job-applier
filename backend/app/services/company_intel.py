from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import math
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
_PROFILES_LOWER: dict[str, dict[str, Any]] = {}
_COMPILED_PROFILE_PATTERNS: tuple[tuple[re.Pattern[str], dict[str, Any]], ...] = ()


def set_company_intel_catalog(
    *,
    healthcare_names: list[str],
    team_domains: dict[str, str],
    aliases: dict[str, str],
    profiles: dict[str, dict[str, Any]],
) -> None:
    global HEALTHCARE_COMPANY_NAMES, TEAM_DOMAIN_OVERRIDES, COMPANY_ALIASES, _PROFILES, _PROFILES_LOWER, _COMPILED_PROFILE_PATTERNS
    HEALTHCARE_COMPANY_NAMES = tuple(healthcare_names)
    TEAM_DOMAIN_OVERRIDES = dict(team_domains)
    COMPANY_ALIASES = dict(aliases)
    _PROFILES = dict(profiles)
    _PROFILES_LOWER = {(k or "").strip().lower(): v for k, v in _PROFILES.items() if (k or "").strip()}
    # Precompile word-boundary patterns once (longest key first -> first match wins, ~100x faster than per-call re.compile).
    long_keys = sorted((kl for kl in _PROFILES_LOWER if len(kl) >= 4), key=len, reverse=True)
    _COMPILED_PROFILE_PATTERNS = tuple(
        (re.compile(rf"(?<![a-z0-9]){re.escape(kl)}(?![a-z0-9])"), _PROFILES_LOWER[kl])
        for kl in long_keys
    )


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


@lru_cache(maxsize=4096)
def _term_boundary_re(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])")


def _matches_term_boundary(term: str, text_low: str) -> bool:
    t = (term or "").strip().lower()
    if not t or not text_low:
        return False
    return bool(_term_boundary_re(t).search(text_low))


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
    if any(_matches_term_boundary(k, co_low) for k in HEALTHCARE_COMPANY_NAMES):
        hits.append("Healthcare/Pharma org")
    blob = f"{title}\n{(jd_raw or '')[:8000]}".lower()
    upper_terms = {"hl7", "fhir", "hipaa", "fda", "emr", "ehr", "gxp", "dicom"}
    for term in HEALTHCARE_JD_TERMS:
        if _matches_term_boundary(term, blob):
            hits.append(term.upper() if term in upper_terms else term)
    deduped: list[str] = []
    for h in hits:
        if h not in deduped:
            deduped.append(h)
    return bool(deduped), deduped[:6]


def infer_company_domain(company_name: str, notes: str = "") -> str:
    """Assign a lightweight domain tag to keep large watchlists organized."""
    blob = f"{company_name} {notes}".lower()
    if any(_matches_term_boundary(k, blob) for k in HEALTHCARE_COMPANY_NAMES):
        return "healthcare"
    for tag, kws in DOMAIN_KEYWORDS:
        if any(_matches_term_boundary(k, blob) for k in kws):
            return tag
    if any(_matches_term_boundary(k, blob) for k in ("health", "healthcare", "health care", "pharma", "pharmaceutical", "medtech", "biotech", "biotechnology", "life science", "life sciences")):
        return "healthcare"
    return "saas"


_CORP_SUFFIX_RE = re.compile(
    r"(?:,?\s+(?:inc\.?|incorporated|llc|llp|ltd\.?|limited|pvt\.?\s*ltd\.?|private\s+limited|corp\.?|corporation|plc|co\.?|technologies|technology|software|systems|solutions|india|global|careers|group))+$",
    re.I,
)
_LEGAL_SUFFIX_RE = re.compile(
    r"(?:,?\s+(?:inc\.?|incorporated|llc|llp|ltd\.?|limited|pvt\.?\s*ltd\.?|private\s+limited|corp\.?|corporation|plc|co\.?))+$",
    re.I,
)

# Preserve multi-word names when stripping suffixes would collapse distinct companies
# (e.g. "Rocket Software" vs "Rocket India", "Zeta" vs "Zeta Global") or leave ultra-short ambiguous stems.
_PRESERVE_MULTIWORD_STEMS: set[str] = {
    "rocket",
    "zeta",
    "bt",
    "fm",
    "asm",
    "tmf",
    "rarr",
    "igt",
    "hid",
    "o9",
}


def canonicalize_company_name(name: str) -> str:
    """Resolve aliases & strip corporate suffixes for consistent entity resolution and dedup."""
    raw = re.sub(r"\s+", " ", (name or "").strip()).lower()
    raw = re.sub(r"[^a-z0-9.&+ -]", "", raw).strip(" .,-&/")
    if not raw:
        return ""
    if raw in COMPANY_ALIASES:
        return COMPANY_ALIASES[raw]
    stripped = _CORP_SUFFIX_RE.sub("", raw).strip(" .,-&/")
    if stripped in COMPANY_ALIASES:
        return COMPANY_ALIASES[stripped]
    if stripped and stripped != raw and stripped in _PRESERVE_MULTIWORD_STEMS:
        legal_stripped = _LEGAL_SUFFIX_RE.sub("", raw).strip(" .,-&/")
        return legal_stripped or raw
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
    if low in _PROFILES_LOWER:
        return _PROFILES_LOWER[low]
    canon = canonicalize_company_name(company_name)
    if canon and canon in _PROFILES_LOWER:
        return _PROFILES_LOWER[canon]
    if canon and canon != low:
        for pat, val in _COMPILED_PROFILE_PATTERNS:
            if pat.search(low) or pat.search(canon):
                return val
    else:
        for pat, val in _COMPILED_PROFILE_PATTERNS:
            if pat.search(low):
                return val
    return None


VALID_COMP_TIERS: frozenset[str] = frozenset({
    "tier1_35_plus",
    "strong_tier2_25_42",
    "tier2_25_45",
    "mid_18_30",
    "unverified_small",
    "unverified",
})
_HIGH_COMP_TIERS: frozenset[str] = frozenset({
    "tier1_35_plus",
    "strong_tier2_25_42",
    "tier2_25_45",
})
_COMP_TIER_ALIASES: dict[str, str] = {
    "tier1_40_plus": "tier1_35_plus",
    "tier1_25l_plus": "tier1_35_plus",
    "35-60l_est": "tier1_35_plus",
    "40-80l": "tier1_35_plus",
    "45-85l": "tier1_35_plus",
    "high_25l_plus": "strong_tier2_25_42",
    "25-45l": "strong_tier2_25_42",
    "28-50l": "strong_tier2_25_42",
    "30-55l": "strong_tier2_25_42",
    "35-65l": "strong_tier2_25_42",
    "35-70l": "strong_tier2_25_42",
    "30l-55l": "strong_tier2_25_42",
    "25l-45l": "strong_tier2_25_42",
    "28l-50l": "strong_tier2_25_42",
    "28l-55l": "strong_tier2_25_42",
    "mid_high_20_35l": "mid_18_30",
    "20l-38l": "mid_18_30",
    "22l-40l": "mid_18_30",
    "20l-35l": "mid_18_30",
    "22-38l": "mid_18_30",
    "24l-40l": "mid_18_30",
    "24l-42l": "mid_18_30",
    "18-32l": "mid_18_30",
    "18-30l": "mid_18_30",
    "18-28l": "mid_18_30",
    "16l-28l": "mid_18_30",
    "tier2_18_25l": "mid_18_30",
    "other_gcc": "mid_18_30",
    "other_product": "mid_18_30",
    "mid_15_25l": "mid_18_30",
    "low_under_20l": "unverified_small",
    "12-22l": "unverified_small",
    "15-28l": "unverified_small",
}
_LAKH_RANGE_RE = re.compile(
    r"(?:inr|rs\.?|₹)?\s*(\d{1,3}(?:\.\d+)?)\s*(?:lpa|lakhs?|l)?(?:\s*[-–]\s*|\s+to\s+)(\d{1,3}(?:\.\d+)?)\s*(?:lpa|lakhs?|l)(?![a-z0-9])",
    re.I,
)
_LAKH_PLUS_RE = re.compile(
    r"(?:inr|rs\.?|₹)?\s*(\d{1,3}(?:\.\d+)?)\s*(?:lpa|lakhs?|l)\s*\+",
    re.I,
)


def normalize_comp_tier(raw_tier: str, raw_band: str = "") -> tuple[str, str, bool]:
    """Normalize free-text compensation tier labels into strict enums while preserving display bands."""
    tier_raw = (raw_tier or "").strip()
    band = (raw_band or "").strip()
    if not tier_raw:
        return "unverified", band, False
    tl = re.sub(r"\s+", " ", tier_raw.lower())
    if tl in VALID_COMP_TIERS:
        return tl, band, (tl in _HIGH_COMP_TIERS)

    eff_band = band or tier_raw
    tl_compact = tl.replace(" ", "")
    mapped = _COMP_TIER_ALIASES.get(tl) or _COMP_TIER_ALIASES.get(tl_compact)
    if mapped:
        return mapped, eff_band, (mapped in _HIGH_COMP_TIERS)

    m_range = _LAKH_RANGE_RE.search(tl)
    if m_range:
        lo = float(m_range.group(1))
        hi = float(m_range.group(2))
        if 1.0 <= lo <= 300.0 and lo <= hi <= 500.0:
            if lo >= 40.0:
                norm = "tier1_35_plus"
            elif lo >= 25.0:
                norm = "strong_tier2_25_42"
            elif lo >= 16.0:
                norm = "mid_18_30"
            else:
                norm = "unverified_small"
            return norm, eff_band, (norm in _HIGH_COMP_TIERS)

    m_plus = _LAKH_PLUS_RE.search(tl)
    if m_plus:
        lo = float(m_plus.group(1))
        if 1.0 <= lo <= 300.0:
            if lo >= 40.0:
                norm = "tier1_35_plus"
            elif lo >= 25.0:
                norm = "strong_tier2_25_42"
            elif lo >= 16.0:
                norm = "mid_18_30"
            else:
                norm = "unverified_small"
            return norm, eff_band, (norm in _HIGH_COMP_TIERS)

    if tl.startswith("tier1") or tl.startswith("tier 1"):
        return "tier1_35_plus", eff_band, True
    if "low" in tl or "under_20" in tl or "under 20" in tl:
        return "unverified_small", eff_band, False
    if tl.startswith("mid") or "other_gcc" in tl or "other_product" in tl:
        return "mid_18_30", eff_band, False
    return "unverified", eff_band, False


_SALARY_RANGE_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(cr(?:ores?)?|lpa|lakhs?|l|k)?\s*(?:[-–—]|\bto\b)\s*(?:₹|rs\.?|inr|\$|usd|€|eur|£|gbp)?\s*(\d[\d,]*(?:\.\d+)?)\s*(cr(?:ores?)?|lpa|lakhs?|l|k)?(?![a-z])",
    re.I,
)
_SALARY_SINGLE_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(cr(?:ores?)?|lpa|lakhs?|l|k)?(?![a-z])",
    re.I,
)
_SALARY_MONTHLY_RE = re.compile(r"\b(?:a|per|/)\s*month\b|\bmonthly\b|\bp\.?\s*m\.?\b", re.I)


def _salary_unit_mult(unit: str) -> float:
    u = (unit or "").strip().lower()
    if u.startswith("cr"):
        return 10_000_000.0
    if u in {"lpa", "lakh", "lakhs", "l"}:
        return 100_000.0
    if u == "k":
        return 1_000.0
    return 1.0


def parse_salary_range(text: str) -> tuple[float | None, float | None, str]:
    """Parse INR LPA / annual / monthly / USD salary ranges with sanity guard (rejects max/min > 15x)."""
    raw = (text or "").strip()
    if not raw:
        return None, None, ""
    low = raw.lower()

    currency = ""
    if "₹" in raw or re.search(r"\b(?:inr|rs\.?|lpa|lakhs?)\b", low):
        currency = "INR"
    elif "$" in raw or re.search(r"\busd\b", low):
        currency = "USD"
    elif "€" in raw or re.search(r"\beur\b", low):
        currency = "EUR"
    elif "£" in raw or re.search(r"\bgbp\b", low):
        currency = "GBP"
    if not currency:
        return None, None, ""

    is_monthly = bool(_SALARY_MONTHLY_RE.search(low))
    m_range = _SALARY_RANGE_RE.search(raw)
    if m_range:
        n1_s, u1, n2_s, u2 = m_range.group(1), m_range.group(2) or "", m_range.group(3), m_range.group(4) or ""
        try:
            n1 = float(n1_s.replace(",", ""))
            n2 = float(n2_s.replace(",", ""))
        except ValueError:
            return None, None, ""
        # Inherit trailing suffix when omitted on first bound (e.g. "25 - 40 LPA", "14 - 20 lakhs")
        eff_u2 = u2 or u1
        eff_u1 = u1 or u2
        # Never inherit "k"/"l" onto an already full comma-grouped amount like "13,000 - 30L"
        if not u1 and n1 >= 1000 and eff_u1.lower() in {"l", "lpa", "lakh", "lakhs", "cr", "crore", "crores", "k"}:
            eff_u1 = ""
        mn = n1 * _salary_unit_mult(eff_u1)
        mx = n2 * _salary_unit_mult(eff_u2)
    else:
        # Strip non-salary currency marker prefix mismatch by searching near the currency symbol/code first
        m_single = _SALARY_SINGLE_RE.search(raw)
        if not m_single:
            return None, None, ""
        n1_s, u1 = m_single.group(1), m_single.group(2) or ""
        try:
            val = float(n1_s.replace(",", "")) * _salary_unit_mult(u1)
        except ValueError:
            return None, None, ""
        mn = mx = val

    if is_monthly and not re.search(r"\blpa\b", low):
        mn *= 12.0
        mx *= 12.0

    if mn <= 0 or mx <= 0 or mx < mn:
        return None, None, ""
    if (mx / mn) > 15.0:
        return None, None, ""
    if currency == "INR" and (mn < 10_000.0 or mx > 500_000_000.0):
        return None, None, ""
    if currency in {"USD", "EUR", "GBP"} and (mn < 5_000.0 or mx > 5_000_000.0):
        return None, None, ""
    return mn, mx, currency


_TRACKED_STATUSES: frozenset[str] = frozenset({"applied", "interview", "offer", "shortlisted", "referral_requested"})


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        fx = float(x)
        fy = float(y)
        dot += fx * fy
        na += fx * fx
        nb += fy * fy
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    sim = dot / (math.sqrt(na) * math.sqrt(nb))
    return sim if math.isfinite(sim) else 0.0


def _normalize_stub_title(title: str) -> str:
    from .ats import strip_title_job_id

    cleaned = strip_title_job_id(title or "")
    return re.sub(r"[^a-z0-9]+", " ", cleaned.lower()).strip()


def cluster_near_duplicates(
    jobs: list[dict[str, Any]],
    *,
    jaccard_threshold: float = 0.75,
    embedding_map: dict[int, list[float]] | None = None,
    cosine_threshold: float = 0.92,
) -> dict[int, int]:
    """Cluster near-duplicate JDs within each canonical company (including <350c stubs lacking jd_fingerprint) and map duplicate IDs to one canonical representative."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for job in jobs:
        if job is None or job.get("id") is None:
            continue
        co = canonicalize_company_name(str(job.get("canonical_company") or job.get("company_name") or ""))
        if not co:
            continue
        groups.setdefault(co, []).append(job)

    def _rep_sort_key(job: dict[str, Any]) -> tuple[int, int, float, int]:
        status = str(job.get("status") or "").strip().lower()
        is_tracked = 1 if status in _TRACKED_STATUSES else 0
        jd_len = len(str(job.get("jd_raw") or "").strip())
        match_score = float(job.get("match_score") or 0.0)
        return (-is_tracked, -jd_len, -match_score, int(job["id"]))

    dup_to_rep: dict[int, int] = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        n = len(group)
        shingles = [compute_jd_shingles(str(j.get("jd_raw") or "")) for j in group]
        is_stub = [
            (not str(j.get("jd_fingerprint") or "").strip())
            and len(str(j.get("jd_raw") or "").strip()) < 350
            for j in group
        ]
        norm_titles = [_normalize_stub_title(str(j.get("title") or "")) for j in group]
        ids = [int(j["id"]) for j in group]
        parent = list(range(n))

        def _find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def _union(x: int, y: int) -> None:
            rx, ry = _find(x), _find(y)
            if rx != ry:
                parent[ry] = rx

        for i in range(n):
            sa = shingles[i]
            id_a = ids[i]
            emb_a = embedding_map.get(id_a) if embedding_map else None
            for j in range(i + 1, n):
                is_dup = False
                sb = shingles[j]
                if sa and sb:
                    union_sz = len(sa | sb)
                    if union_sz and (len(sa & sb) / union_sz) >= jaccard_threshold:
                        is_dup = True
                if not is_dup and emb_a is not None and embedding_map:
                    emb_b = embedding_map.get(ids[j])
                    if emb_b is not None and _cosine_similarity(emb_a, emb_b) >= cosine_threshold:
                        is_dup = True
                if (
                    not is_dup
                    and is_stub[i]
                    and is_stub[j]
                    and len(norm_titles[i]) >= 3
                    and norm_titles[i] == norm_titles[j]
                ):
                    is_dup = True
                if is_dup:
                    _union(i, j)

        clusters: dict[int, list[dict[str, Any]]] = {}
        for idx, job in enumerate(group):
            clusters.setdefault(_find(idx), []).append(job)
        for cluster in clusters.values():
            if len(cluster) < 2:
                continue
            rep = min(cluster, key=_rep_sort_key)
            rep_id = int(rep["id"])
            for member in cluster:
                mid = int(member["id"])
                if mid != rep_id:
                    dup_to_rep[mid] = rep_id

    return dup_to_rep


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
    raw_tier = ""
    comp_source = "none"
    if salary_text and salary_text.strip():
        comp_band = salary_text.strip()
        comp_source = "jd_listed"
        if cp and cp.get("comp_tier"):
            raw_tier = str(cp.get("comp_tier") or "")
        elif base.get("comp_tier"):
            raw_tier = str(base.get("comp_tier") or "")
        else:
            raw_tier = comp_band
    elif cp:
        comp_band = str(cp.get("band") or "")
        raw_tier = str(cp.get("comp_tier") or "unverified")
        comp_source = "est_band"
    elif base.get("comp_tier") or base.get("comp_band_lpa"):
        comp_band = str(base.get("comp_band_lpa") or "")
        raw_tier = str(base.get("comp_tier") or "")
        comp_source = str(base.get("comp_source") or "none")

    comp_tier, comp_band, est_25l_plus = normalize_comp_tier(raw_tier, comp_band)
    if comp_source == "jd_listed" and salary_text and salary_text.strip():
        comp_band = salary_text.strip()
        if comp_tier == "unverified" and raw_tier != comp_band:
            inferred_tier, _unused_band, inferred_25l = normalize_comp_tier(comp_band, comp_band)
            if inferred_tier != "unverified":
                comp_tier = inferred_tier
                est_25l_plus = inferred_25l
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
    override_domain = next((v for k, v in TEAM_DOMAIN_OVERRIDES.items() if _matches_term_boundary(k, co_low)), "")
    team_domain = override_domain or (ai_verdict or {}).get("team_domain") or base.get("team_domain", "")
    prev_date_source = str(base.get("date_source") or "")
    if prev_date_source == "none":
        prev_date_source = ""
    eff_date_source = date_source or prev_date_source or ("api" if date_posted is not None else "none")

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
        "date_source": eff_date_source,
        "evergreen_risk": evergreen_risk,
        "evergreen_reason": evergreen_reason,
        "referral_search_url": build_referral_search_url(company_name),
    }
