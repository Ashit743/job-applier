import re
from ..models import Company, Profile
from .scoring import _contains_phrase, _load_list


def _compact_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _matches_company_token(comp_low: str, token: str) -> bool:
    t = (token or "").strip().lower()
    if not t:
        return False
    if re.match(r"^[a-z0-9]+(?:[ .'+&/-][a-z0-9]+)*$", t):
        if re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", comp_low):
            return True
        # Catch spaced/punctuated variants like "H R FACTOR" vs "hr factor" or "Citius Tech" vs "citiustech"
        # Safe length guard (>=6 compact chars) prevents short acronyms ("it", "hr", "ust") matching substrings.
        t_compact = _compact_alnum(t)
        if len(t_compact) >= 6:
            c_compact = _compact_alnum(comp_low)
            if t_compact == c_compact:
                return True
            # Also match whole-word-group spans collapsed (e.g. "H R Factor Labs" -> token "hr factor")
            words = [w for w in re.split(r"[^a-z0-9]+", comp_low) if w]
            for i in range(len(words)):
                acc = ""
                for j in range(i, len(words)):
                    acc += words[j]
                    if acc == t_compact:
                        return True
                    if len(acc) > len(t_compact):
                        break
        return False
    return _contains_phrase(comp_low, t)

# Generic tokens that match real GCC/product names (IBM Consulting) if applied as company hints.
_GENERIC_SERVICE_HINTS = {"consulting", "consultancy", "staffing", "recruiting", "recruitment"}

# Unambiguous third-party/agency JD phrases checked before catalog tiers so staffing posts
# naming a GCC/product client cannot bypass as gcc / established_product.
_STRONG_AGENCY_JD_SIGNALS = (
    "client site",
    "at client location",
    "deployed at client",
    "deploying to client",
    "third-party payroll",
    "third party payroll",
    "staffing agency",
    "staffing firm",
    "our client is a",
    "hiring for our client",
    "on behalf of our client",
    "payroll of",
    "deputed to",
)

# Generic JD-level consulting / staffing / agency phrases (not company names)
SERVICE_JD_SIGNALS = (
    "client site",
    "at client location",
    "deployed at client",
    "deploying to client",
    "contract to hire",
    "contract-to-hire",
    "c2h",
    "third-party payroll",
    "third party payroll",
    "multiple enterprise clients",
    "staffing agency",
    "staffing firm",
    "it consulting firm",
    "outsourcing company",
    "our client is a",
    "hiring for our client",
    "on behalf of our client",
    "tier 1 college only",
    "body shop",
    "payroll of",
    "deputed to",
)

ANONYMOUS_OR_EARLY_HINTS = (
    "us-headquartered",
    "stealth",
    "confidential",
    "leading fintech",
    "leading client",
    "unnamed",
    "pre-seed",
    "seed stage",
    "early-stage",
    "early stage",
)

# Populated strictly from SQLite via company_catalog.refresh_company_catalog_cache()
GCC_COMPANIES: tuple[str, ...] = ()
ESTABLISHED_PRODUCT_COMPANIES: tuple[str, ...] = ()
BUILTIN_SERVICE_COMPANY_HINTS: tuple[str, ...] = ()
_RUNTIME_ALLOWLIST: set[str] = set()
_RUNTIME_EXTRA_JD_SIGNALS: tuple[str, ...] = ()


def set_classifier_catalog(
    *,
    gcc: list[str],
    established_product: list[str],
    service_hints: list[str],
) -> None:
    global GCC_COMPANIES, ESTABLISHED_PRODUCT_COMPANIES, BUILTIN_SERVICE_COMPANY_HINTS
    GCC_COMPANIES = tuple(gcc)
    ESTABLISHED_PRODUCT_COMPANIES = tuple(established_product)
    BUILTIN_SERVICE_COMPANY_HINTS = tuple(service_hints)


def get_service_company_hints() -> tuple[str, ...]:
    return BUILTIN_SERVICE_COMPANY_HINTS


def set_classifier_overrides(*, allowlist: list[str] | None = None, extra_jd_signals: list[str] | None = None) -> None:
    global _RUNTIME_ALLOWLIST, _RUNTIME_EXTRA_JD_SIGNALS
    _RUNTIME_ALLOWLIST = {x.strip().lower() for x in (allowlist or []) if x.strip()}
    _RUNTIME_EXTRA_JD_SIGNALS = tuple(x.strip().lower() for x in (extra_jd_signals or []) if x.strip())


def get_classifier_overrides() -> tuple[list[str], list[str]]:
    return sorted(_RUNTIME_ALLOWLIST), list(_RUNTIME_EXTRA_JD_SIGNALS)


def classify_company(
    profile: Profile | None,
    *,
    company_name: str,
    jd_raw: str = "",
    watchlisted_company: Company | None = None,
) -> tuple[str, str]:
    """Classify company tier: gcc | established_product | early_or_unverified | service."""
    from .company_intel import canonicalize_company_name

    comp_low = (company_name or "").strip().lower()
    comp_canon = canonicalize_company_name(company_name)
    comp_candidates = [comp_low] if not comp_canon or comp_canon == comp_low else [comp_low, comp_canon]
    jd_low = (jd_raw or "").lower()

    # 1. Explicit DB blocklist wins (word-boundary matched across raw + canonical/alias name)
    if profile:
        for b in _load_list(profile.blocked_companies_json):
            if b and any(_matches_company_token(c, b) for c in comp_candidates):
                return "service", f"Matched blocked company '{b}'."

    # 2. Named service firms first so "IBM Consulting" / Infosys stay service even though IBM is a GCC.
    # Generic tokens like "consulting" are skipped; they match product/GCC names too broadly.
    for hint in BUILTIN_SERVICE_COMPANY_HINTS:
        if hint in _RUNTIME_ALLOWLIST or hint in _GENERIC_SERVICE_HINTS:
            continue
        if any(_matches_company_token(c, hint) for c in comp_candidates):
            return "service", f"Company matches service/staffing list: '{hint}'."

    # 2b. Strong agency/staffing JD phrasing wins over catalog tiers so posts naming a client
    # ("on behalf of our client", "client site", "third-party payroll") cannot bypass as GCC/product.
    if jd_low:
        for signal in _STRONG_AGENCY_JD_SIGNALS:
            if signal in jd_low:
                return "service", f"JD contains consulting/staffing phrase: '{signal}'."

    # 3. Verified GCC tier (SQLite companycatalogentry; word-boundary matched to block substring bugs like intel->intelligence)
    for gcc in GCC_COMPANIES:
        if any(_matches_company_token(c, gcc) for c in comp_candidates):
            return "gcc", f"Verified Bengaluru GCC / enterprise tech center ({gcc.title()})."

    # 4. Verified Established Product / Unicorn / Public SaaS tier
    for prod in ESTABLISHED_PRODUCT_COMPANIES:
        if any(_matches_company_token(c, prod) for c in comp_candidates):
            return "established_product", f"Verified established product company ({prod.title()})."

    # 5. Consulting / staffing / agency JD heuristics (built-in + custom DB signals)
    if jd_low:
        for signal in SERVICE_JD_SIGNALS + _RUNTIME_EXTRA_JD_SIGNALS:
            if signal in jd_low:
                return "service", f"JD contains consulting/staffing phrase: '{signal}'."

    if watchlisted_company is not None and watchlisted_company.is_watchlisted:
        return "established_product", "On your target product-company watchlist."

    # 6. Flag anonymous or early-stage startups explicitly
    for hint in ANONYMOUS_OR_EARLY_HINTS:
        if hint in comp_low or hint in jd_low[:400]:
            return "early_or_unverified", f"Anonymous or early-stage signal: '{hint}'."

    return "early_or_unverified", "Not in verified GCC / established product registry."
