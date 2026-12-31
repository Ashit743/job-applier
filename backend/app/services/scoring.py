from datetime import datetime, timezone
import json
import math
import re
from typing import TYPE_CHECKING, Any

from ..models import Profile

if TYPE_CHECKING:
    from .app_config import PersonalConfig

_ACTIVE_PERSONAL_CONFIG: "PersonalConfig | None" = None


def set_active_personal_config(cfg: "PersonalConfig | None") -> None:
    global _ACTIVE_PERSONAL_CONFIG
    _ACTIVE_PERSONAL_CONFIG = cfg


def _eff_cfg(cfg: "PersonalConfig | None" = None) -> "PersonalConfig | None":
    return cfg if cfg is not None else _ACTIVE_PERSONAL_CONFIG


def _compile_regex_list(items: list[dict[str, str]] | None) -> list[tuple[str, str, re.Pattern[str]]]:
    out: list[tuple[str, str, re.Pattern[str]]] = []
    for item in items or []:
        pat = str((item or {}).get("pattern") or "").strip()
        lbl = str((item or {}).get("label") or pat).strip()[:120]
        if not pat:
            continue
        try:
            out.append((pat, lbl, re.compile(pat, re.I)))
        except re.error:
            continue
    return out


def _compile_competing_langs_re(cfg: "PersonalConfig | None" = None) -> re.Pattern[str]:
    eff = _eff_cfg(cfg)
    if eff is None:
        return COMPETING_JD_LANGS_RE
    terms: list[str] = []
    for s in list(eff.blocked_competing_stacks or []) + list(eff.future_track_skills or []):
        sl = s.strip().lower()
        if not sl:
            continue
        if sl == "go":
            terms.append(r"go\s+developer")
        elif sl == "golang":
            terms.append(r"golang")
        elif sl == ".net":
            terms.append(r"\.net")
        elif sl == "c#":
            terms.append(r"c#")
        elif sl == "c++":
            terms.append(r"c\+\+")
        else:
            terms.append(re.escape(sl).replace(r"\ ", r"\s*"))
    if not terms:
        return re.compile(r"(?!)")
    return re.compile(r"\b(" + "|".join(terms) + r")\b")

NODE_PRIMARY_SKILLS = {"node.js", "nodejs", "typescript", "javascript", "fastify", "express.js", "express"}
PYTHON_BACKEND_SKILLS = {"python", "fastapi", "django", "flask"}
HIGH_PRIORITY_SKILLS = NODE_PRIMARY_SKILLS | PYTHON_BACKEND_SKILLS | {
    "redis", "dynamodb", "microservices", "rest api", "rest apis", "distributed systems",
    "kubernetes", "docker", "aws", "gcp", "azure", "mongodb", "mysql", "postgresql",
    "streaming", "worker threads", "async queues", "event-driven systems", "concurrency",
    "production reliability", "circuit breaker", "kafka", "rabbitmq", "graphql",
}

RESUME_ARCHITECTURE_TERMS = (
    "microservices", "streaming", "concurrency", "worker thread", "worker pool",
    "async queue", "redis", "dynamodb", "azure blob", "kubernetes", "openshift",
    "docker", "rate limit", "circuit breaker", "semaphore", "exponential backoff",
    "health check", "health-check", "low latency", "high throughput", "distributed",
    "rest api", "restful", "cron", "batch", "caching", "cache", "event-driven",
)

SKILL_ALIASES: dict[str, tuple[str, ...]] = {
    "node.js": ("nodejs", "node js", "node"),
    "express.js": ("express", "expressjs"),
    "rest api": ("rest apis", "restful", "rest"),
    "kubernetes": ("k8s",),
    "mongodb": ("mongo",),
    "postgresql": ("postgres",),
    "event-driven systems": ("event-driven", "event driven"),
    "next.js": ("nextjs",),
    "vue.js": ("vuejs", "vue"),
    "javascript": ("ecmascript",),
    "github actions": ("ci/cd", "cicd"),
}

# Stable, deterministic Scoring v6 rubric — do not ad-hoc tune weights without updating regression tests.
SCORING_VERSION = "6.0"

# Hard ceiling: >= 7 years minimum rejected; 6y is kept as a visible Stretch (referral recommended).
HARD_MAX_MIN_YOE = 7

# DB-backed runtime regex overrides (populated via app_config.sync_runtime_overrides)
_CUSTOM_TITLE_MISMATCH_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = []
_CUSTOM_JD_DISQUALIFIERS: list[tuple[str, str, re.Pattern[str]]] = []
_DISABLED_BUILTIN_TITLE_PATTERNS: set[str] = set()
_DISABLED_BUILTIN_JD_PATTERNS: set[str] = set()


def set_hard_max_min_yoe(val: int) -> None:
    global HARD_MAX_MIN_YOE
    HARD_MAX_MIN_YOE = max(2, min(20, int(val)))


def set_regex_overrides(
    *,
    custom_title: list[dict[str, str]] | None = None,
    custom_jd: list[dict[str, str]] | None = None,
    disabled_builtin_title: list[str] | None = None,
    disabled_builtin_jd: list[str] | None = None,
) -> None:
    global _CUSTOM_TITLE_MISMATCH_PATTERNS, _CUSTOM_JD_DISQUALIFIERS
    global _DISABLED_BUILTIN_TITLE_PATTERNS, _DISABLED_BUILTIN_JD_PATTERNS
    if custom_title is not None:
        compiled_t: list[tuple[str, str, re.Pattern[str]]] = []
        for item in custom_title:
            pat = str((item or {}).get("pattern") or "").strip()
            lbl = str((item or {}).get("label") or pat).strip()[:120]
            if not pat:
                continue
            try:
                compiled_t.append((pat, lbl, re.compile(pat, re.I)))
            except re.error:
                continue
        _CUSTOM_TITLE_MISMATCH_PATTERNS = compiled_t
    if custom_jd is not None:
        compiled_j: list[tuple[str, str, re.Pattern[str]]] = []
        for item in custom_jd:
            pat = str((item or {}).get("pattern") or "").strip()
            lbl = str((item or {}).get("label") or pat).strip()[:120]
            if not pat:
                continue
            try:
                compiled_j.append((pat, lbl, re.compile(pat, re.I)))
            except re.error:
                continue
        _CUSTOM_JD_DISQUALIFIERS = compiled_j
    if disabled_builtin_title is not None:
        _DISABLED_BUILTIN_TITLE_PATTERNS = {str(p) for p in disabled_builtin_title if str(p)}
    if disabled_builtin_jd is not None:
        _DISABLED_BUILTIN_JD_PATTERNS = {str(p) for p in disabled_builtin_jd if str(p)}


def get_builtin_regex_catalog() -> dict[str, list[dict[str, str]]]:
    return {
        "title": [{"pattern": p, "label": l} for p, l in TRACK_MISMATCH_PATTERNS],
        "jd": [{"pattern": p, "label": l} for p, l in JD_BODY_DISQUALIFIERS],
    }

TRACK_MISMATCH_PATTERNS: list[tuple[str, str]] = [
    (r"\b(in test|sdet|qa\b|quality engineering|quality automation|ui test|test engineer|automation test|automation engineer|playwright)", "QA / SDET / Test / Automation role"),
    (r"\b(machine learning|ml engineer|data scientist|applied scientist|research scientist|deep learning|ai\s*ml\s*ops|mlops|ai engineer)\b", "ML / MLOps / AI Engineer / Scientist role"),
    (r"\b(data engineer|data engineering|etl engineer|analytics engineer|bi developer|databricks)\b", "Data Engineer / ETL role"),
    (r"\b(devops|sre\b|site reliability|terraform)\b", "DevOps / SRE / IaC role"),
    (r"\b(product manager|technical program manager|program manager|project manager|fraud strategy|market risk|external reporting|controllers)\b", "PM / Finance / Strategy role"),
    (r"\b(marketer|marketing|growth hacker|account executive|customer success|recruiter|recruiting)\b", "Non-engineering (Marketing / Sales / Recruiting) role"),
    (r"\b(architect|principal|staff\s+(?:\w+\s+)?(?:software|backend|engineer|developer|platform|frontend|swe|sde)|director|vice president|vp\b|head of|engineering manager|senior manager|snr\.?\s*manager)\b|,\s*staff\b", "Over-level / Architect / Management role"),
    (r"(?:[-–]\s*manager\b|\bdevelopment\s+manager\b)", "Manager-level role"),
    (r"\b(lead engineer|lead backend|backend lead|lead software|software engineer lead|lead developer|lead full[- ]?stack|senior\s+lead|senior/lead|engineering lead|lead senior engineer|tech lead)\b", "Lead-level role"),
    (r"\b(lmts|pmts|sr\.?\s*consultant|senior\s+consultant|sr\.?\s*mgr|manager,\s*(?:software|application)|portworx)\b", "Over-level / Lead / Manager / Consultant title"),
    (r"\b(capacity management|it software engineer|mobile platform)\b", "Non-SDE / IT / Mobile / Analyst role"),
    (r"\b(new grad|associate sde|junior\b|intern\b|sde\s*[-–]?\s*(?:i|1)(?!\s*(?:[/&–-]\s*(?:ii|2)\b|\bor\s+(?:ii|2)\b))\b|(?<!senior\s)(?<!sr\.\s)(?<!sr\s)software (?:engineer|engr)\s*[-–]?\s*(?:i|1)(?!\s*(?:[/&–-]\s*(?:ii|2)\b|\bor\s+(?:ii|2)\b))\b|(?<!senior\s)(?<!sr\.\s)(?<!sr\s)software dev(?:elopment|eloper)?(?: engineer)?\s*[-–,]?\s*(?:i|1)(?!\s*(?:[/&–-]\s*(?:ii|2)\b|\bor\s+(?:ii|2)\b))\b|l4\b|university talent acquisition|graduates only|ftc\b|fixed[- ]term\s+contract|contract\b)\b", "Entry / Junior / Contract role"),
    (r"\b((?:sde|mts|software\s+(?:engineer|dev(?:eloper)?|development\s+engineer)|full[- ]?stack\s+(?:engineer|developer)|backend\s+(?:engineer|developer))\s*[-–]?\s*(iii|iv|3|4)|mts[-–\s]*[34]|[7-9]\s*[-–]\s*\d+\s*yrs?|[7-9]\+\s*yrs?|1\d\+?\s*yrs?|[-–]\s*(?:1\d|[7-9])\s*$)\b", "Over-level (III/IV) or requires 7+ years"),
    (r"(?:\.\s*net(?![a-z0-9])|\bc#(?![a-z0-9])|\b(netsuite|salesforce|react native|ios|android|sap abap|php|ruby on rails)\b)", "Different platform/ecosystem"),
    (r"\b(frontend|front-end)\b", "Frontend-only role"),
    (r"\b(java developer|java\s+heavy|java\s*\+\s*react|java\s*/\s*spring|backend dev\s*-\s*c\b|c/c\+\+|c\+\+|rust\s*/\s*go)(?![a-z0-9])", "Different primary backend language"),
    (r"\b(mechanical|advanced threat|threat protection|cybersecurity|security research|embedded|kernel|firmware|asic|fpga|power architecture|memory subsystem|design engineer|drive software|\bdft\b|verification engineer|fusion adapters|performance engineering|manufacturing technologies)\b", "Non-target specialty domain"),
    (r"\b(l2/l3|data plane|datapath|diagnostics|packet forwarding|dwdm|optical networking|vxlan|mpls|srv6|libfabric|slingshot|routing platforms?|wireless|cpu software|silicon|av platform|robotics|autonomous vehicles?|driveav|gurobi|reltio|customer master|tool testing|pytest|swig|validation\s*&\s*automation|network virtualization|python scripting|rag,\s*llm|snowflake)\b", "Networking / Hardware / Test / Non-backend specialty"),
    (r"(?:-\s*test\b|\(test,|\btesting\b)", "QA / Testing role"),
]

# Specialty disqualifiers checked inside JD body (fixes AUTOSAR, silicon, docs sites, Salesforce Apex, IAM/crypto, storage perf, Data Warehouse, MLOps, factory automation)
JD_BODY_DISQUALIFIERS: list[tuple[str, str]] = [
    (r"\b(autosar|misra|mcal|\becu\b)\b", "Automotive embedded (AUTOSAR/ECU)"),
    (r"\b(systemverilog|\buvm\b|dft engineer|verilog)\b", "Hardware/silicon verification"),
    (r"\b(dita|redocly|vuepress|jamstack)\b", "Documentation site engineering"),
    (r"\b(salesforce development|soql|\blwc\b|apex,?\s+lightning)\b", "Salesforce Apex/LWC role"),
    (r"\b(active directory|fido2|saml\s*2\.0|applied cryptography|x\.509)\b", "IAM/Cryptography specialist"),
    (r"\b(nfs,\s*smb|iops|storage filesystems|storage engine internals)\b", "Low-level storage/DB internals"),
    (r"\b(analytical query engines|data warehouse(?:s|ing)|pyspark|apache spark)\b", "Data engineering / warehouse focus"),
    (r"\b(production-deployed ai agent|llm orchestration|kubeflow|mlflow|feature store)\b", "MLOps / deployed LLM agent role"),
    (r"\b(factory automation|manufacturing execution|scada|plc programming)\b", "Factory / manufacturing automation"),
    (r"\b(university talent acquisition|(?:fresh|recent|new|202\d)\s+graduates\s+only)\b", "Entry-level / University / Graduates-only role"),
]

COMPETING_JD_LANGS_RE = re.compile(
    r"\b(java|spring\s*boot|spring framework|scala|c\+\+|kotlin|ruby|golang|go\s+developer|c#|\.net|rust)\b"
)

# Unified engineering title filter keywords shared across ATS sync, GCC portals, X-Ray & discovery.
ENG_TITLE_KEYWORDS: tuple[str, ...] = (
    "software engineer",
    "sw engineer",
    "software dev",
    "software developer",
    "software development engineer",
    "software engr",
    "sde",
    "sde 2",
    "sde-2",
    "sde ii",
    "sde2",
    "backend",
    "back-end",
    "back end",
    "api engineer",
    "systems engineer",
    "platform engineer",
    "distributed",
    "node",
    "typescript",
    "python",
    "full stack",
    "full-stack",
    "fullstack",
    "member of technical staff",
    "mts",
)

ROLE_BONUS_TERMS = (
    "backend", "back-end", "back end", "distributed", "api", "api engineer",
    "systems engineer", "platform", "node", "typescript", "python",
    "sde ii", "sde 2", "sde-2", "sde2", "software engineer ii", "software engineer 2",
    "software dev engineer ii", "software development engineer", "software engr ii",
    "member of technical staff", "mts",
)

NON_BLR_INDIA_CITIES_RE = re.compile(
    r"\b(hyderabad|hyd|pune|chennai|mumbai|bombay|gurugram|gurgaon|noida|delhi|new delhi|ncr|kolkata|calcutta|ahmedabad|jaipur|kochi|cochin|thiruvananthapuram|trivandrum|indore|coimbatore|nagpur|chandigarh|bhopal|lucknow)\b"
)
REVIEW_LOCATION_RE = re.compile(
    r"(?:^\s*india\s*$|\bkarnataka\b|\bindia\s*[-–/(),]?\s*remote\b|\bremote\s*[-–/(),]?\s*india\b|\bindia\s*\(\s*remote\s*\)|\bremote\s*\(\s*india\s*\))"
)
BLR_NEIGHBORHOOD_RE = re.compile(
    r"\b(electronic city|whitefield|marathahalli|bellandur|manyata|koramangala|hsr layout|hsr|indiranagar|jayanagar|jp nagar|hebbal|yelahanka|kr puram|mahadevapura|sarjapur|brookefield|kadubeesanahalli|cv raman nagar|domlur|btm layout|banashankari)\b"
)
_FOREIGN_WHITEFIELD_RE = re.compile(
    r"\b(?:uk|united kingdom|england|scotland|manchester|bury|london|usa|united states|us|new hampshire|nh|maine|me|oklahoma|ok|canada|australia)\b"
)
_GLOBAL_NON_BLR_CITIES_RE = re.compile(
    r"\b(?:san francisco|new york|nyc|seattle|london|uk|united kingdom|england|scotland|manchester|berlin|singapore|dubai|toronto|sydney|tokyo|austin|boston|chicago|los angeles|amsterdam|dublin|zurich|munich|paris|usa|united states)\b"
)
_INDIA_CONTEXT_RE = re.compile(r"\b(?:india|karnataka|bengaluru|bangalore|blr)\b")
_GO_FALSE_PHRASES_RE = re.compile(
    r"\b(?:go[\s-]+to[\s-]+market|go[\s-]+live|go[\s-]+forward|on[\s-]+the[\s-]+go|go[\s-]+no[\s-]+go)\b"
)
_GO_LANG_CONTEXT_RE = re.compile(
    r"(?:\bgolang\b"
    r"|\bgo\s+(?:engineer|developer|backend|microservices?|sdk|programming|language|services?|apis?|routines?|modules?|concurrency|runtime|stack|codebase)\b"
    r"|\b(?:in|using|with|proficiency\s+in|experience\s+(?:in|with)|proficient\s+in|expertise\s+in|strong|solid)\s+(?:[a-z0-9+#./,-]+\s+){0,3}go(?=\s*(?:[,/|)]|\s+(?:is|are|or|and|preferred|required|plus)\b|\s*$))"
    r"|\bgo\s*[/,]\s*(?:python|node(?:\.js|js)?|typescript|java|rust|c\+\+|scala|kotlin|kubernetes|k8s|docker|aws|gcp|grpc|kafka|redis|postgres(?:ql)?|sql|microservices?)\b"
    r"|\b(?:python|node(?:\.js|js)?|typescript|java|rust|c\+\+|scala|kotlin)\s*(?:[/,]|\s+(?:or|and)\s+)\s*go\b"
    r"|\bgo\s+(?:or|and)\s+(?:python|node(?:\.js|js)?|typescript|java|rust|c\+\+|scala|kotlin)\b"
    r"|\(\s*go\s*\)"
    r"|[-–—|/,:]\s*go\b(?=\s*(?:$|[,)\]/|]|engineer|developer|backend|sde)))",
    re.I,
)
_ASSOCIATE_SWE_RE = re.compile(
    r"\bassociate[\s-]+software[\s-]+(?:engineer|engineering|developer|dev)\b(?!\s*[-–]?\s*(?:ii|iii|2|3)\b)"
)
_BACKEND_AI_OVERRIDE_RE = re.compile(
    r"\b(?:backend|back-end|back end|fastapi|node(?:\.js|js)?|django|flask|api|full[\s-]?stack)\b"
)
_BROAD_LOCATION_KEYWORDS = {
    "india",
    "in",
    "remote",
    "india remote",
    "remote india",
    "india - remote",
    "remote - india",
}
_REMOTE_INDIA_EXPLICIT_RE = re.compile(
    r"(?:\bindia\s*[-–/(),]?\s*remote\b|\bremote\s*[-–/(),]?\s*india\b|\bindia\s*\(\s*remote\s*\)|\bremote\s*\(\s*india\s*\))"
)

BAD_APPLY_DOMAINS = (
    "myinternships.in",
    "softwarejobs4me.in",
    "in.talent.com",
    "kitjob.in",
    "talent.com",
    "jooble.org",
    "jobleads.com",
    "shine.com",
    "foundit.in",
    "careerfit.ai",
    "huntingcube.ai",
    "nexthireconsulting.com",
    "adzuna.in",
    "bebee.com",
    "trabajo.org",
    "expertini.com",
    "jobrapido.com",
    "hyrezy.com",
    "9am.careers",
    "google.com/search",
    "simplyhired",
    "freshersworld",
    "apna.co",
    "internshala",
    "workindia",
    "quikr.com",
    "timesjobs.com",
    "monsterindia.com",
)


def is_bad_apply_domain(url: str, *, cfg: "PersonalConfig | None" = None) -> bool:
    low = (url or "").lower()
    eff = _eff_cfg(cfg)
    domains = eff.bad_apply_domains if eff is not None else BAD_APPLY_DOMAINS
    return any(d.lower() in low for d in domains)


def is_bengaluru_location(location: str, *, cfg: "PersonalConfig | None" = None) -> bool:
    loc = (location or "").strip().lower()
    if not loc:
        return False
    eff = _eff_cfg(cfg)
    if eff is not None and eff.target_city_regex:
        try:
            if re.search(eff.target_city_regex, loc, re.I):
                return True
        except re.error:
            pass
    if eff is not None and eff.target_cities:
        for city in eff.target_cities:
            cl = city.strip().lower()
            if not cl:
                continue
            if len(cl) <= 3:
                if re.search(rf"\b{re.escape(cl)}\b", loc):
                    return True
            elif cl in loc:
                return True
    if "bengaluru" in loc or "bangalore" in loc or bool(re.search(r"\bblr\b", loc)):
        return True
    m_nb = BLR_NEIGHBORHOOD_RE.search(loc)
    if not m_nb:
        return False
    if m_nb.group(1) == "whitefield" and _FOREIGN_WHITEFIELD_RE.search(loc) and not _INDIA_CONTEXT_RE.search(loc):
        return False
    return True


def _location_keyword_hit(loc_low: str, keyword: str) -> bool:
    kw = (keyword or "").strip().lower()
    if not kw:
        return False
    return bool(re.search(rf"\b{re.escape(kw)}\b", loc_low))


def is_review_location(location: str, jd_raw: str = "", *, cfg: "PersonalConfig | None" = None) -> bool:
    """Accept 'India Remote' / 'India - Remote' / 'Karnataka, India' for review.

    Matches PersonalConfig default (allow_remote_india=True) and Go location.go:
    explicit India-Remote labels (without non-BLR cities) are accepted for review
    even when cfg=None or JD omits 'Bengaluru'. Passing allow_remote_india=False
    strictly disables this. Bare 'India' always requires target city mention in JD.
    """
    eff = _eff_cfg(cfg)
    if eff is not None and not eff.allow_remote_india:
        return False
    loc = (location or "").strip().lower()
    if not loc or is_bengaluru_location(loc, cfg=eff):
        return False
    if NON_BLR_INDIA_CITIES_RE.search(loc):
        return False
    if not REVIEW_LOCATION_RE.search(loc):
        return False
    allow_remote_india = eff.allow_remote_india if eff is not None else True
    if allow_remote_india and _REMOTE_INDIA_EXPLICIT_RE.search(loc):
        return True
    return is_bengaluru_location(jd_raw or "", cfg=eff)


def classify_india_remote_review(
    company_name: str,
    location: str,
    catalog: set[str] | frozenset[str] | dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Flag bare 'India' or 'India Remote' at a known BLR catalog GCC/product company for manual review."""
    loc = (location or "").strip().lower()
    if not loc or is_bengaluru_location(loc):
        return False, ""
    if NON_BLR_INDIA_CITIES_RE.search(loc) or _GLOBAL_NON_BLR_CITIES_RE.search(loc):
        return False, ""
    if not REVIEW_LOCATION_RE.search(loc):
        return False, ""
    if catalog is None:
        from . import classifier, company_intel

        canon = company_intel.canonicalize_company_name(company_name or "")
        raw_low = (company_name or "").strip().lower()
        known_tiers = {k.strip().lower() for k in classifier.GCC_COMPANIES} | {
            k.strip().lower() for k in classifier.ESTABLISHED_PRODUCT_COMPANIES
        }
        in_catalog = (
            company_intel.lookup_company_profile(company_name) is not None
            or raw_low in known_tiers
            or (bool(canon) and canon in known_tiers)
        )
    else:
        from .company_intel import canonicalize_company_name

        raw_low = (company_name or "").strip().lower()
        canon = canonicalize_company_name(company_name or "")
        if isinstance(catalog, dict):
            keys_low = {str(k).strip().lower() for k in catalog.keys()}
        else:
            keys_low = {str(k).strip().lower() for k in catalog}
        in_catalog = raw_low in keys_low or (bool(canon) and canon in keys_low)
    if in_catalog:
        return True, "catalog_blr_bare_india_review"
    return False, ""


def _is_non_blr_hard_fail(
    location: str,
    work_mode: str,
    jd_raw: str,
    preferred_locs: list[str],
    *,
    cfg: "PersonalConfig | None" = None,
) -> bool:
    """True when location names an exact non-BLR city (or non-India remote city) while user targets Bengaluru."""
    if not preferred_locs:
        return False
    pref_expanded = {pl.strip().lower() for pl in preferred_locs if pl and pl.strip()}
    if not any(k in pref_expanded for k in ("bengaluru", "bangalore", "blr")):
        return False
    loc_low = (location or "").strip().lower()
    if not loc_low:
        return False
    if is_bengaluru_location(loc_low, cfg=cfg):
        return False
    if is_review_location(loc_low, jd_raw, cfg=cfg):
        return False
    wm = (work_mode or "unknown").strip().lower()
    if _GLOBAL_NON_BLR_CITIES_RE.search(loc_low) and not (
        wm == "remote" and "india" in loc_low and not _FOREIGN_WHITEFIELD_RE.search(loc_low)
    ):
        return True
    if NON_BLR_INDIA_CITIES_RE.search(loc_low) and wm != "remote":
        return True
    return False


def evaluate_location_match(
    location: str,
    jd_raw: str = "",
    location_keywords: list[str] | None = None,
    *,
    cfg: "PersonalConfig | None" = None,
) -> tuple[bool, str]:
    """Return (accepted, confidence) where confidence in {'exact', 'review', 'rejected', 'any'}."""
    eff = _eff_cfg(cfg)
    if location_keywords is not None and not location_keywords:
        return True, "any"
    loc_low = (location or "").strip().lower()
    if location_keywords:
        expanded = {k.strip().lower() for k in location_keywords if k and k.strip()}
        if not expanded:
            return True, "any"
        wants_blr = any(x in expanded for x in ("bengaluru", "bangalore", "blr"))
        if wants_blr:
            # India/Remote are review labels, not exact Bengaluru matches.
            match_kws = {k for k in expanded if k not in _BROAD_LOCATION_KEYWORDS}
            match_kws.update({"bengaluru", "bangalore"})
        else:
            match_kws = expanded
        if any(_location_keyword_hit(loc_low, kw) for kw in match_kws) or (
            wants_blr and bool(re.search(r"\bblr\b", loc_low))
        ):
            return True, "exact"
        if wants_blr and is_review_location(location, jd_raw, cfg=cfg):
            return True, "review"
        if wants_blr and is_bengaluru_location(location, cfg=cfg):
            return True, "exact"
        return False, "rejected"

    if is_bengaluru_location(location, cfg=eff):
        return True, "exact"
    if is_review_location(location, jd_raw, cfg=cfg):
        return True, "review"
    return False, "rejected"


def matches_eng_title(
    title: str,
    keywords: tuple[str, ...] | list[str] | None = None,
    *,
    cfg: "PersonalConfig | None" = None,
) -> bool:
    """Match engineering title keywords safely (word boundaries for short tokens & 'systems engineer' / 'api engineer')."""
    tl = (title or "").lower()
    if not tl:
        return False
    eff = _eff_cfg(cfg)
    if keywords is None:
        keywords = eff.eng_title_keywords if (eff is not None and eff.eng_title_keywords) else ENG_TITLE_KEYWORDS
    wb_exact = {"sde", "mts", "systems engineer", "api engineer", "sde 2", "sde-2", "sde ii"}
    for kw in keywords:
        k = (kw or "").strip().lower()
        if not k:
            continue
        if (len(k) <= 3 and re.match(r"^[a-z0-9]+$", k)) or k in wb_exact:
            if re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", tl):
                return True
        elif k in tl:
            return True
    if eff is not None and eff.include_title_regexes:
        for _p, _l, comp in _compile_regex_list(eff.include_title_regexes):
            if comp.search(tl):
                return True
    return False


def is_go_role(
    title: str,
    jd_raw: str = "",
    ai_verdict: dict[str, Any] | None = None,
    *,
    cfg: "PersonalConfig | None" = None,
) -> bool:
    """Detect Go/Golang (or configured future-track) backend roles so they stay preserved on the Future Track."""
    eff = _eff_cfg(cfg)
    future_low = {s.strip().lower() for s in (eff.future_track_skills if eff is not None else ["Go", "Golang"]) if s.strip()}
    if not future_low:
        return False
    if isinstance(ai_verdict, dict):
        lang = str(ai_verdict.get("primary_backend_lang") or "").lower()
        if ("go" in future_low or "golang" in future_low) and re.search(r"\bgo(?:lang)?\b", lang):
            return True
    tl = _GO_FALSE_PHRASES_RE.sub(" ", (title or "").lower())
    if ("go" in future_low or "golang" in future_low) and re.search(
        r"\b(?:golang|go\s+(?:developer|engineer|backend|software\s+engineer|sde)|go\s*/\s*(?:python|node|java|rust|typescript)|(?:python|node|java|rust|typescript)\s*/\s*go)\b|\(\s*go\s*\)|[-–—|/,:]\s*go\b(?=\s*(?:$|[,)\]/|]|engineer|developer|backend))",
        tl,
    ):
        return True
    req_sec = extract_requirements_section(jd_raw).lower()
    if ("go" in future_low or "golang" in future_low) and re.search(r"\b(golang|go\s+sdk|go\s+microservices|proficiency in go|experience in go)\b", req_sec):
        return True
    extra_skills = [s for s in future_low if s not in {"go", "golang"}]
    return any(_contains_phrase(f"{tl}\n{req_sec}", sk) for sk in extra_skills)


_REQ_SKILL_CATALOG = (
    "Node.js", "TypeScript", "JavaScript", "Fastify", "Express.js", "NestJS",
    "Python", "FastAPI", "Django", "Flask", "Go", "Java", "Spring Boot", "C++", "C#", "Rust", "Scala",
    "Redis", "DynamoDB", "PostgreSQL", "MySQL", "MongoDB", "Kafka", "RabbitMQ", "Elasticsearch",
    "Docker", "Kubernetes", "OpenShift", "AWS", "GCP", "Azure", "Terraform", "GraphQL", "gRPC",
    "REST API", "Microservices", "React", "Next.js", "Angular", "CI/CD", "GitHub Actions",
)


def parse_structured_requirements(title: str, jd_raw: str, ai_verdict: dict[str, Any] | None = None) -> dict[str, Any]:
    """Deterministically extract required/preferred skills, YOE range, primary lang, education, and on-call flag."""
    jd = jd_raw or ""
    low = f"{title}\n{jd}".lower()
    pref_idx = -1
    for m in ("preferred qualifications", "nice to have", "bonus points", "good to have", "desired skills"):
        pos = jd.lower().find(m)
        if pos >= 0 and (pref_idx == -1 or pos < pref_idx):
            pref_idx = pos
    pref_sec = jd[pref_idx : pref_idx + 1500].lower() if pref_idx >= 0 else ""

    req_sec = extract_requirements_section(jd)
    if pref_idx >= 0:
        req_low_full = req_sec.lower()
        for m in ("preferred qualifications", "nice to have", "bonus points", "good to have", "desired skills"):
            cut = req_low_full.find(m)
            if cut > 0:
                req_sec = req_sec[:cut]
                req_low_full = req_sec.lower()
    req_sec_low = req_sec.lower()

    skills_required = [s for s in _REQ_SKILL_CATALOG if _matches_skill(f"{title}\n{req_sec_low}".lower(), s)][:10]
    skills_preferred = [s for s in _REQ_SKILL_CATALOG if pref_sec and _matches_skill(pref_sec, s) and s not in skills_required][:8]

    yoe_min = (ai_verdict or {}).get("min_yoe")
    yoe_max = (ai_verdict or {}).get("max_yoe")
    if yoe_min is None:
        yoe_min = extract_min_yoe(jd, title)
    if yoe_max is None:
        rng = re.search(r"\b(\d{1,2})\s*[-–to]+\s*(\d{1,2})\s*(?:years?|yrs?)\b", req_sec_low)
        if rng and int(rng.group(2)) >= int(rng.group(1)):
            yoe_max = int(rng.group(2))

    primary_lang = str((ai_verdict or {}).get("primary_backend_lang") or "")
    if not primary_lang:
        for cand in ("Node.js", "TypeScript", "Python", "Go", "Java", "C++", "C#", "Rust"):
            if cand in skills_required:
                primary_lang = cand
                break

    if re.search(r"\b(tier[- ]?1 college|iit\s*/\s*nit\s*only|only from iit)\b", low):
        education_req = "tier1_restricted"
    elif re.search(r"\b(b\.?tech|b\.?e\.?|bachelor'?s?|computer science|engineering degree)\b", low):
        education_req = "btech_cs"
    else:
        education_req = "not_stated"

    if re.search(r"\b(on[- ]?call\s+rotation|participate\s+in\s+on[- ]?call|24\s*[x×]\s*7\s*(?:support|pager|on[- ]?call)|pagerduty)\b", low):
        oncall_flag = "yes"
    elif re.search(r"\b(on[- ]?call|production\s+support|incident\s+response)\b", low):
        oncall_flag = "possible"
    else:
        oncall_flag = "no"

    return {
        "yoe_min": yoe_min,
        "yoe_max": yoe_max,
        "primary_lang": primary_lang,
        "skills_required": skills_required,
        "skills_preferred": skills_preferred,
        "education_req": education_req,
        "oncall_flag": oncall_flag,
    }


def _load_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if str(x).strip()]
    except (json.JSONDecodeError, TypeError):
        pass
    return []


def _contains_phrase(haystack: str, phrase: str) -> bool:
    p = phrase.strip().lower()
    if not p:
        return False
    if p == "go":
        cleaned = _GO_FALSE_PHRASES_RE.sub(" ", haystack)
        return bool(_GO_LANG_CONTEXT_RE.search(cleaned))
    if len(p) <= 4 and re.match(r"^[a-z0-9+#.]+$", p):
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(p)}(?![a-z0-9])", haystack))
    return p in haystack


def _matches_skill(haystack: str, skill: str) -> bool:
    if _contains_phrase(haystack, skill):
        return True
    for alias in SKILL_ALIASES.get(skill.strip().lower(), ()):
        if _contains_phrase(haystack, alias):
            return True
    return False


_REQ_HEADING_RE = re.compile(
    r"(?im)^[ \t#*•-]{0,4}(?:what you bring|what we(?:'re| are) looking for|"
    r"skills\s*(?:&|and)\s*(?:experience|abilities|qualifications)|"
    r"skills,\s*attitude and knowledge|skills,\s*and abilities|"
    r"required qualifications|basic qualifications|minimum qualifications|"
    r"must[- ]have(?:s)?|qualifications|requirements)\b[^\n]{0,40}:?\s*$"
)


def extract_requirements_section(jd_raw: str) -> str:
    """Isolate Qualifications / Requirements / What You Bring section so marketing fluff doesn't fool scoring."""
    text = jd_raw or ""
    if len(text) < 400:
        return text
    heading_match = _REQ_HEADING_RE.search(text)
    if heading_match is not None:
        return text[heading_match.start() : heading_match.start() + 3500]
    low = text.lower()
    markers = (
        "what you bring",
        "what we are looking for",
        "what we're looking for",
        "skills & experience",
        "skills, attitude and knowledge",
        "skills, and abilities",
        "skills and abilities",
        "required qualifications",
        "basic qualifications",
        "minimum qualifications",
        "must-haves",
        "must haves",
        "must-have",
        "must have",
        "qualifications:",
        "qualifications",
        "requirements:",
        "requirements",
    )
    best_idx = -1
    for m in markers:
        idx = low.find(m)
        if idx >= 0 and (best_idx == -1 or idx < best_idx):
            best_idx = idx
    if best_idx >= 0:
        return text[best_idx : best_idx + 3500]
    return text[:2500]


_PREFERRED_YOE_CLAUSE_TERMS = (
    "preferred",
    "bonus",
    "nice to have",
    "nice-to-have",
    "a plus",
    "plus if",
    "ideally",
)
_OVERALL_YOE_CLAUSE_TERMS = (
    "years of experience",
    "years of relevant",
    "years of industry",
    "years of software",
    "years leading",
    "total experience",
    "overall experience",
    "software engineering",
    "software development",
    "engineering experience",
    "industry experience",
    "professional experience",
    "relevant experience",
    "overall",
    "total",
    "leading",
    "design or architecture",
    "shipping",
    "building",
    "designing",
    "full-stack",
    "full stack",
    "fullstack",
)
_GLUED_YOE_RANGE_RE = re.compile(
    r"(?<![0-9])([3-9]|1[0-5])(1[0-9]|2[0-5]|[6-9])\s*\+\s*(?:years?|yrs?)\b",
    re.I,
)
_YOE_CONTEXT_TERMS = (
    "experience", "exp", "software", "development", "engineering", "industry",
    "relevant", "programming", "yrs", "requirements", "qualifications", "minimum",
    "at least", "must have", "node", "python", "java", "golang", "backend",
    "full stack", "full-stack", "fullstack", "distributed", "building", "shipping",
    "designing", "leading", "architecting", "developing", "delivering",
)


def _normalize_glued_yoe_ranges(text: str) -> str:
    """Fix JD typo-ranges like '1015+ years' -> '10-15+ years' and '610+ years' -> '6-10+ years'."""
    def _repl(m: re.Match[str]) -> str:
        full = m.group(0)
        lo_s, hi_s = m.group(1), m.group(2)
        if re.match(r"^(?:19|20)\d{2}", full):
            return full
        lo, hi = int(lo_s), int(hi_s)
        if 1 <= lo <= 15 and lo < hi <= 25 and (hi - lo) <= 8:
            return f"{lo}-{hi}+ years"
        return full

    return _GLUED_YOE_RANGE_RE.sub(_repl, text)


def extract_min_yoe(jd_raw: str, title: str = "") -> int | None:
    """Parse minimum required years of experience across the full JD (ignores history and preferred/bonus clauses)."""
    blob = f"{title}\n{jd_raw or ''}"[:12000]
    low = _normalize_glued_yoe_ranges(blob.lower().replace("\xa0", " "))
    overall_candidates: list[int] = []
    other_candidates: list[int] = []
    # Match "minimum 6 years", "at least 14 years", "discipline10+ years", "_7+ years", "10 or more years", "6-8 years"
    pattern = re.compile(
        r"(?:minimum(?: experience)?(?: of)?(?: at least)?|at least|have|(?<![0-9]))"
        r"(\d{1,2})\s*(?:[-–]\s*\d{1,2}\s*\+?|\bto\s*\d{1,2}\s*\+?|\s+or\s+(?:more|above)|\+)?\s*(?:years?|yrs?)\s*"
        r"(?:of\s+)?(?:[\w/, -]{0,28})?(?:experience|exp\b|development|engineering|hands-on|software|programming|industry|relevant|proven|building|shipping|designing|leading)?",
        re.I,
    )
    for m in pattern.finditer(low):
        n = int(m.group(1))
        if not (1 <= n <= 20):
            continue
        # Inspect only the enclosing sentence/clause so adjacent "50 years of innovation." doesn't mask "5+ years exp"
        left_raw = low[max(0, m.start() - 60) : m.start()]
        right_raw = low[m.end() : min(len(low), m.end() + 60)]
        left_clause = re.split(r"\.\s+|[;\n•·]", left_raw)[-1]
        right_clause = re.split(r"\.\s+|[;\n•·]", right_raw)[0]
        span = f"{left_clause} {m.group(0)} {right_clause}"
        if any(bad in span for bad in ("founded", "history", "celebrat", "innovation", "ago", "in business")):
            continue
        if any(pref in span for pref in _PREFERRED_YOE_CLAUSE_TERMS):
            continue
        if any(ok in span for ok in _YOE_CONTEXT_TERMS):
            if any(ov in span for ov in _OVERALL_YOE_CLAUSE_TERMS):
                overall_candidates.append(n)
            else:
                other_candidates.append(n)
    if overall_candidates:
        return max(overall_candidates)
    if other_candidates:
        return max(other_candidates)
    return None


def is_hard_mismatch_title(title: str, *, cfg: "PersonalConfig | None" = None) -> tuple[bool, str]:
    t = (title or "").lower()
    eff = _eff_cfg(cfg)
    disabled_t = set(eff.disabled_builtin_title_regexes) if cfg is not None else _DISABLED_BUILTIN_TITLE_PATTERNS
    custom_t = _compile_regex_list(cfg.custom_title_regexes) if cfg is not None else _CUSTOM_TITLE_MISMATCH_PATTERNS
    for pat, label in TRACK_MISMATCH_PATTERNS:
        if pat in disabled_t:
            continue
        if re.search(pat, t):
            if "ai engineer" in pat and re.search(r"\bai engineer\b", t) and not re.search(
                r"\b(machine learning|ml engineer|data scientist|applied scientist|research scientist|deep learning|ai\s*ml\s*ops|mlops)\b",
                t,
            ) and _BACKEND_AI_OVERRIDE_RE.search(t):
                continue
            return True, label
    for _pat, label, compiled in custom_t:
        if compiled.search(t):
            return True, f"Custom: {label}"
    return False, ""


def is_competing_backend_language(
    title: str,
    jd_raw: str,
    *,
    cfg: "PersonalConfig | None" = None,
) -> tuple[bool, str]:
    """Deterministically reject Java/Spring/Go/C++/Rust/.NET backends (including TS+React UI + Java backend)."""
    if len(jd_raw or "") <= 100:
        return False, ""
    eff = _eff_cfg(cfg)
    req_hay = f"{title}\n{extract_requirements_section(jd_raw)}".lower()
    node_skills = tuple(eff.primary_skills) if (eff is not None and eff.primary_skills) else ("Node.js", "Fastify", "Express.js")
    py_skills = tuple(eff.allowed_backend_skills) if (eff is not None and eff.allowed_backend_skills) else ("Python", "FastAPI", "Django", "Flask")
    has_node_backend = any(_matches_skill(req_hay, s) for s in node_skills if s.lower() not in {"typescript", "javascript"})
    has_ts_req = _matches_skill(req_hay, "TypeScript")
    has_react_ui = bool(re.search(r"\b(react|angular|next\.js|vue)\b", req_hay))
    has_py_req = any(_matches_skill(req_hay, s) for s in py_skills)
    has_competing = bool(_compile_competing_langs_re(eff).search(req_hay))
    if not has_competing:
        return False, ""
    if has_ts_req and has_react_ui and not has_node_backend:
        return True, "TypeScript tied to React UI while backend requires Java/Go/Spring"
    if not has_node_backend and re.search(r"\b(java\s+and\s+(?:spring|go)|go\s+and\s+java|golang,\s*(?:kubernetes|openshift))\b", req_hay) and not any(
        _matches_skill(req_hay, s) for s in py_skills if s.lower() != "python"
    ):
        return True, "Requirements mandate Java/Spring/Go as primary backend language"
    if not has_node_backend and not has_py_req and not (has_ts_req and not has_react_ui):
        return True, "Requirements emphasize Java/C++/Scala/Go/Rust/.NET without Node.js/Python backend"
    return False, ""


def hard_mismatch_code(
    title: str,
    jd_raw: str,
    *,
    cfg: "PersonalConfig | None" = None,
) -> tuple[bool, str, str]:
    """Combined deterministic hard gate returning (is_mismatch, human_reason, filter_reason_code)."""
    eff = _eff_cfg(cfg)
    bad, reason = is_hard_mismatch_title(title, cfg=cfg)
    if bad:
        return True, reason, "hard_mismatch_title"

    disabled_j = set(eff.disabled_builtin_jd_regexes) if cfg is not None else _DISABLED_BUILTIN_JD_PATTERNS
    custom_j = _compile_regex_list(cfg.custom_jd_regexes) if cfg is not None else _CUSTOM_JD_DISQUALIFIERS
    req_sec = extract_requirements_section(jd_raw).lower()
    for pat, label in JD_BODY_DISQUALIFIERS:
        if pat in disabled_j:
            continue
        if re.search(pat, req_sec):
            return True, label, "hard_mismatch_jd"
    for _pat, label, compiled in custom_j:
        if compiled.search(req_sec):
            return True, f"Custom: {label}", "hard_mismatch_jd"

    max_yoe_gate = int(eff.hard_max_min_yoe) if cfg is not None else HARD_MAX_MIN_YOE
    stretch_lbl = int(eff.stretch_yoe) if eff is not None else max(1, max_yoe_gate - 1)
    min_yoe = extract_min_yoe(jd_raw, title)
    if min_yoe is not None and min_yoe >= max_yoe_gate:
        return True, f"Requires {min_yoe}+ years (above your {stretch_lbl} yr stretch ceiling)", "yoe_ceiling"

    # Associate Software Engineer (without II/2 and without >=2y requirement) is entry/junior.
    if _ASSOCIATE_SWE_RE.search((title or "").lower()) and (min_yoe is None or min_yoe < 2):
        return True, "Entry / Associate Software Engineer role (<2 yrs or unstated)", "hard_mismatch_title"

    lang_bad, lang_reason = is_competing_backend_language(title, jd_raw, cfg=cfg)
    if lang_bad:
        return True, lang_reason, "competing_lang"

    return False, "", ""


def is_hard_mismatch_jd(
    title: str,
    jd_raw: str,
    *,
    cfg: "PersonalConfig | None" = None,
) -> tuple[bool, str]:
    """Combined deterministic title + JD-body specialty + YOE ceiling + backend-language hard gate."""
    bad, reason, _code = hard_mismatch_code(title, jd_raw, cfg=cfg)
    return bad, reason


def _parse_max_salary_inr(salary_text: str) -> int | None:
    if not salary_text:
        return None
    low = salary_text.lower().replace(",", "")
    if "l" in low or "lakh" in low or "lpa" in low:
        nums = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*(?:l\b|lakh|lakhs|lpa)", low)]
        if nums:
            return int(max(nums) * 100_000)
    return None


_YOE_CLAIM_RE = re.compile(
    r"\b(?:meets?|satisf(?:y|ies)|matches?|fits?|fulfills?|exceeds?|comfortably\s+(?:meets?|fits?)|has|with\s+your|your)\s+"
    r"(?:the\s+|this\s+|all\s+)?(?:minimum\s+|required\s+|stated\s+|role's\s+)?(?:(?:>=|≥)\s*|at\s+least\s+)?"
    r"(\d{1,2}(?:\.\d+)?)\s*\+?\s*(?:(?:[-–]|\s+to\s+)\s*\d{1,2}(?:\.\d+)?\s*\+?\s*)?[-\s]*(?:years?|yrs?|y\b)",
    re.I,
)
_YOE_RANGE_FIT_RE = re.compile(
    r"\b(?:fits?|within)\s+(?:the\s+)?(?:(?:>=|≥)\s*|at\s+least\s+)?"
    r"(\d{1,2}(?:\.\d+)?)\s*(?:[-–]|\s+to\s+)\s*\d{1,2}(?:\.\d+)?[-\s]*(?:years?|yrs?|y\b)",
    re.I,
)
_YOE_NEGATION_RE = re.compile(
    r"\b(?:not|never|doesn'?t|does\s+not|didn'?t|did\s+not|don'?t|do\s+not|cannot|can'?t|"
    r"fails?\s+to|failed\s+to|unable\s+to|below|under|short\s+of|hardly|barely)\b[^,.;!?]{0,16}$",
    re.I,
)


def flag_ai_yoe_hallucination(
    ai_verdict: dict[str, Any] | None,
    candidate_yoe: float,
) -> dict[str, Any] | None:
    """Annotate Gemini verdicts that claim the candidate meets >= (candidate_yoe + 1.0) years."""
    if not isinstance(ai_verdict, dict):
        return ai_verdict
    verdict_text = str(ai_verdict.get("verdict") or "")
    if not verdict_text:
        return ai_verdict
    try:
        yoe = float(candidate_yoe)
    except (TypeError, ValueError):
        return ai_verdict
    claimed: float | None = None
    for pat in (_YOE_CLAIM_RE, _YOE_RANGE_FIT_RE):
        for m in pat.finditer(verdict_text):
            left = verdict_text[max(0, m.start() - 32) : m.start()]
            if _YOE_NEGATION_RE.search(left):
                continue
            try:
                val = float(m.group(1))
            except ValueError:
                continue
            if val >= yoe + 1.0 and (claimed is None or val > claimed):
                claimed = val
    if claimed is None:
        return ai_verdict
    updated = dict(ai_verdict)
    note = f" [Note: verify YOE — your profile is {yoe:g}y]"
    updated["yoe_warning"] = f"Verdict claims candidate meets {claimed:g}+y, but profile is {yoe:g}y."
    if "[Note: verify YOE" not in verdict_text and "[Note: candidate has" not in verdict_text:
        updated["verdict"] = f"{verdict_text.rstrip()}{note}"
    return updated


def _capped_acceptability(
    *,
    base_floor: int,
    ceiling: int,
    rule_score: int,
    ai_fit: float | None = None,
    penalty: float = 0.0,
) -> int:
    """Continuous deterministic ordering inside a hard cap (e.g. [5..25]) so near-misses outrank hard rejects."""
    sig = (0.4 * float(rule_score) + 0.6 * float(ai_fit)) if ai_fit is not None else float(rule_score)
    sig = max(0.0, min(100.0, sig))
    val = float(base_floor) + float(ceiling - base_floor) * (sig / 100.0) - float(penalty)
    return max(5, min(ceiling, round(val)))


def _compute_acceptability(
    profile: Profile,
    *,
    match_score: int,
    title: str,
    jd_raw: str,
    salary_text: str,
    date_posted: datetime | None,
    primary_apply_kind: str,
    company_type: str,
    mismatch_hit: bool,
    min_yoe: int | None,
    ai_verdict: dict[str, Any] | None = None,
    cfg: "PersonalConfig | None" = None,
    comp_tier: str = "",
    est_25l_plus: bool = False,
    rule_score: int | None = None,
    non_blr_hard_fail: bool = False,
    bare_india_review: bool = False,
) -> tuple[int, list[str]]:
    eff = _eff_cfg(cfg)
    ai_cap = int(eff.ai_mismatch_score_cap) if eff is not None else 25
    fresh_days = int(eff.fresh_days) if eff is not None else 3
    sig_rule = int(rule_score if rule_score is not None else match_score)
    ai_fit_val = (
        float(ai_verdict["fit_score"])
        if isinstance(ai_verdict, dict) and isinstance(ai_verdict.get("fit_score"), (int, float))
        else None
    )
    if company_type == "service":
        return (
            _capped_acceptability(base_floor=5, ceiling=12, rule_score=sig_rule, ai_fit=ai_fit_val),
            ["Service/staffing company — capped <=25%."],
        )
    if mismatch_hit:
        max_yoe_gate = int(eff.hard_max_min_yoe) if eff is not None else HARD_MAX_MIN_YOE
        if min_yoe is not None and min_yoe >= max_yoe_gate:
            extra_yoe_pen = max(0.0, min(8.0, float(min_yoe - max_yoe_gate) * 1.1))
            cap_val = _capped_acceptability(
                base_floor=8, ceiling=20, rule_score=sig_rule, ai_fit=ai_fit_val, penalty=extra_yoe_pen
            )
            return cap_val, [f"Blocked company or hard YOE mismatch ({min_yoe}+ yrs) — capped <=25%."]
        return (
            _capped_acceptability(base_floor=5, ceiling=18, rule_score=sig_rule, ai_fit=ai_fit_val),
            ["Blocked company or hard JD/YOE mismatch — capped <=25%."],
        )
    if non_blr_hard_fail:
        return (
            _capped_acceptability(base_floor=6, ceiling=22, rule_score=sig_rule, ai_fit=ai_fit_val),
            ["Exact non-Bengaluru location — hard-capped <=25%."],
        )
    if isinstance(ai_verdict, dict) and ai_verdict.get("is_true_match") is False:
        return (
            _capped_acceptability(base_floor=8, ceiling=min(25, ai_cap), rule_score=sig_rule, ai_fit=ai_fit_val),
            ["Gemini flagged AI: Mismatch — capped acceptability chance."],
        )

    pts = 0.0
    reasons: list[str] = []
    jd_low = f"{title}\n{jd_raw}".lower()

    pts += (match_score / 100.0) * 38.0

    if date_posted:
        dt = date_posted if date_posted.tzinfo else date_posted.replace(tzinfo=timezone.utc)
        age_days = max(0, (datetime.now(timezone.utc) - dt).days)
        if age_days <= fresh_days:
            pts += 16.0
            reasons.append(f"Very fresh ({age_days}d old).")
        elif age_days <= 7:
            pts += 13.0
            reasons.append(f"Recent ({age_days}d old).")
        elif age_days <= 14:
            pts += 9.0
        elif age_days <= 21:
            pts += 6.0
        elif age_days <= 45:
            pts += 3.0
        elif age_days <= 60:
            pts += 0.0
            reasons.append(f"Older posting ({age_days}d old).")
        else:
            pts -= 4.0
            reasons.append(f"Evergreen/older posting ({age_days}d old).")
    else:
        pts += 4.0

    if primary_apply_kind == "direct_ats":
        pts += 14.0
        reasons.append("Direct company ATS apply.")
    elif primary_apply_kind == "board":
        pts += 8.0
    else:
        pts += 4.0

    if company_type in {"gcc", "established_product"}:
        pts += 14.0
        reasons.append("Verified GCC." if company_type == "gcc" else "Verified established product company.")
    elif company_type == "early_or_unverified":
        pts -= 16.0
        reasons.append("Unverified or early-stage company.")

    cand_yoe = (
        float(profile.years_experience)
        if profile.years_experience is not None
        else float(eff.candidate_yoe if eff is not None else 4.0)
    )
    if min_yoe is not None:
        yoe_gap = min_yoe - cand_yoe
        if yoe_gap <= 0:
            pts += 14.0
            reasons.append(f"YOE ({min_yoe}+ yrs) squarely matches your {cand_yoe:g} yrs.")
        elif yoe_gap <= 1.0:
            pts += 8.0
            reasons.append(f"YOE ({min_yoe}+ yrs) is a slight +{yoe_gap:g} yr stretch.")
        elif yoe_gap <= 2.0:
            pts -= 6.0
            reasons.append(f"Stretch ({min_yoe}+ yrs vs your {cand_yoe:g} yrs — best via referral).")
        else:
            pts -= 18.0
            reasons.append(f"Requires {min_yoe}+ yrs.")
    else:
        pts += 8.0

    notice_low = (profile.notice_period or "").lower()
    if ("60" in notice_low or "90" in notice_low) and re.search(
        r"(immediate joiner|join immediately|max(?:imum)?\s*(?:15|30)\s*days|0\s*[-–]\s*(?:15|30)\s*days|notice.{0,20}(?:15|30)\s*days)",
        jd_low,
    ):
        pts -= 22.0
        reasons.append("JD requests immediate / ≤30d joiner (your notice: 90→60d).")

    if re.search(r"(tier[- ]?1 college|iit\s*/\s*nit\s*only|only from iit)", jd_low):
        pts -= 25.0
        reasons.append("JD mentions Tier-1/IIT college restriction.")

    parsed_max = _parse_max_salary_inr(salary_text)
    min_sal_floor = profile.salary_min or (eff.target_min_lpa * 100_000 if eff is not None else None)
    if min_sal_floor and (profile.salary_currency or "INR").upper() == "INR":
        if parsed_max and parsed_max < min_sal_floor:
            pts -= 25.0
            reasons.append(
                f"Listed max comp (₹{parsed_max/100_000:.0f}L) is below ₹{min_sal_floor/100_000:.0f}L floor."
            )
    if (not (salary_text or "").strip() or parsed_max is None) and (
        est_25l_plus or comp_tier in {"tier1_35_plus", "strong_tier2_25_42", "tier2_25_45"}
    ):
        # Keep est_25l_plus metadata honest for UI display ("Seed Est.") without silently inflating score.
        reasons.append("Seed Est. ≥₹25L comp tier (unverified).")

    min_jd_chars = int(eff.min_jd_chars_for_ai) if eff is not None else 300
    if len((jd_raw or "").strip()) < min_jd_chars:
        pts = min(pts, 55.0)
        reasons.append(f"Snippet-only (<{min_jd_chars}c) — enrich JD for confident rank")
    if bare_india_review:
        pts = min(pts, 60.0)
        reasons.append("Bare 'India' location — confirm Bengaluru hub before prioritizing.")

    return max(0, min(100, round(pts))), reasons


def score_job(
    profile: Profile | None,
    *,
    company_name: str,
    title: str,
    location: str = "",
    work_mode: str = "unknown",
    jd_raw: str = "",
    salary_text: str = "",
    date_posted: datetime | None = None,
    primary_apply_kind: str = "board",
    company_type: str = "unknown",
    existing_ai_verdict: dict[str, Any] | None = None,
    cfg: "PersonalConfig | None" = None,
    comp_tier: str = "",
    est_25l_plus: bool = False,
    embedding_sim: float | None = None,
) -> tuple[int, dict[str, Any]]:
    """Scoring v6: Heading-anchored requirements + gap-based YOE + smooth freshness + bounded embedding signal."""
    eff = _eff_cfg(cfg)
    emb_out = round(float(embedding_sim), 4) if embedding_sim is not None else None
    if not profile:
        return 0, {
            "matched_skills": [],
            "missing_skills": [],
            "reasons": ["Complete your Profile in Vault to enable match scoring."],
            "blocked": False,
            "acceptance_score": 0,
            "acceptance_reasons": [],
            "min_yoe": None,
            "ai_verdict": existing_ai_verdict,
            "rule_score": 0,
            "score_version": "v6",
            "yoe_gap": None,
            "comp_tier": comp_tier,
            "est_25l_plus": bool(est_25l_plus),
            "embedding_sim": emb_out,
        }

    blocked_companies = [c for c in _load_list(profile.blocked_companies_json) if c]
    comp_low = (company_name or "").strip().lower()
    if blocked_companies:
        from .classifier import _matches_company_token
        from .company_intel import canonicalize_company_name

        comp_canon = canonicalize_company_name(company_name)
        comp_candidates = [comp_low] if not comp_canon or comp_canon == comp_low else [comp_low, comp_canon]
        for b in blocked_companies:
            if any(_matches_company_token(c, b) for c in comp_candidates):
                return 0, {
                    "matched_skills": [],
                    "missing_skills": [],
                    "reasons": [f"Company '{company_name}' matches blocked entry '{b}'."],
                    "blocked": True,
                    "acceptance_score": 0,
                    "acceptance_reasons": ["Blocked company."],
                    "min_yoe": None,
                    "ai_verdict": existing_ai_verdict,
                    "rule_score": 0,
                    "score_version": "v6",
                    "yoe_gap": None,
                    "comp_tier": comp_tier,
                    "est_25l_plus": bool(est_25l_plus),
                    "embedding_sim": emb_out,
                }

    skills = _load_list(profile.skills_json)
    target_roles = _load_list(profile.target_roles_json)
    preferred_locs = _load_list(profile.preferred_locations_json)
    work_modes = [w.lower() for w in _load_list(profile.work_modes_json)]

    if not skills and not target_roles and not preferred_locs:
        return 50, {
            "matched_skills": [],
            "missing_skills": [],
            "reasons": ["Add target roles, skills, or preferred locations in Vault."],
            "blocked": False,
            "acceptance_score": 50,
            "acceptance_reasons": [],
            "min_yoe": None,
            "ai_verdict": existing_ai_verdict,
            "rule_score": 50,
            "score_version": "v6",
            "yoe_gap": None,
            "comp_tier": comp_tier,
            "est_25l_plus": bool(est_25l_plus),
            "embedding_sim": emb_out,
        }

    req_sec = extract_requirements_section(jd_raw)
    req_hay = f"{title}\n{req_sec}".lower()
    full_hay = f"{title}\n{jd_raw}".lower()
    skill_hay = req_hay if len((jd_raw or "").strip()) >= 400 else full_hay
    loc_low = (location or "").lower()
    title_low = (title or "").lower()
    reasons: list[str] = []

    min_yoe = extract_min_yoe(jd_raw, title)
    mismatch_hit, mismatch_reason = is_hard_mismatch_jd(title, jd_raw, cfg=cfg)

    # 1. Title Alignment (25 pts) — word-boundary match so "Software Engineer II" never hits "Software Engineer III"
    role_pts = 0.0
    if target_roles:
        role_hit = None
        for role in target_roles:
            rl = role.lower().strip()
            if not rl:
                continue
            exact_wb = bool(re.search(rf"(?<![a-z0-9]){re.escape(rl)}(?![a-z0-9])", title_low))
            toks = [w for w in re.split(r"\s+", rl) if len(w) > 2 or w in {"ii", "2", "3", "iv"}]
            all_toks_wb = bool(toks) and all(
                bool(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", title_low)) for w in toks
            )
            if exact_wb or all_toks_wb:
                role_hit = role
                break
        if role_hit:
            role_pts = 20.0
            reasons.append(f"Title matches '{role_hit}'.")
        elif matches_eng_title(title_low, ("software engineer", "software dev", "software development engineer", "software engr", "sde", "backend", "api engineer", "systems engineer", "platform engineer", "member of technical staff", "mts")):
            role_pts = 14.0
            reasons.append("Core software/backend title.")
    else:
        role_pts = 12.0

    if any(re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", title_low) for t in ROLE_BONUS_TERMS):
        role_pts = min(25.0, role_pts + 5.0)
    if mismatch_hit:
        role_pts = 0.0
        reasons.append(f"Hard mismatch: {mismatch_reason}.")

    # 2. Backend Language Gate inside REQUIREMENTS section only (30 pts)
    # Prevents "TypeScript/React UI + Java/Spring Boot backend" from looking like a Node/TS backend job!
    profile_skills_low = {s.lower() for s in skills}
    user_has_node_profile = any(k in profile_skills_low for k in ("node.js", "nodejs", "typescript", "fastify"))
    has_node_backend = any(_matches_skill(req_hay, s) for s in (eff.primary_skills if (eff is not None and eff.primary_skills) else ("Node.js", "Fastify", "Express.js")) if s.lower() not in {"typescript", "javascript"})
    has_ts_req = _matches_skill(req_hay, "TypeScript")
    has_react_ui = bool(re.search(r"\b(react|angular|next\.js|vue)\b", req_hay))
    has_py_req = any(_matches_skill(req_hay, s) for s in (eff.allowed_backend_skills if (eff is not None and eff.allowed_backend_skills) else ("Python", "FastAPI", "Django", "Flask")))
    has_competing = bool(_compile_competing_langs_re(eff).search(req_hay))
    # TypeScript paired ONLY with React + Java/Spring Boot/Go is a frontend mention, not a Node/TS backend!
    ts_only_frontend = has_ts_req and has_react_ui and not has_node_backend and has_competing

    lang_pts = 0.0
    if user_has_node_profile:
        if has_node_backend:
            lang_pts = 30.0
            reasons.append("Direct Node.js / Fastify / Express backend evidence in requirements.")
        elif has_ts_req and not ts_only_frontend and not has_competing:
            lang_pts = 26.0
            reasons.append("TypeScript backend evidence in requirements.")
        elif has_py_req and not has_competing:
            lang_pts = 24.0
            reasons.append("Python backend evidence in requirements.")
        elif has_py_req and has_competing:
            lang_pts = 14.0
            reasons.append("Python listed alongside Java/Go/C++ in requirements.")
        elif ts_only_frontend:
            lang_pts = -18.0
            reasons.append("TypeScript appears tied to React UI while backend requires Java/Go/Spring.")
        elif len(jd_raw or "") > 100 and has_competing:
            lang_pts = -22.0
            reasons.append("Requirements emphasize Java/C++/Scala/Go/Rust/.NET without Node.js/Python backend.")
        elif len(jd_raw or "") > 100:
            lang_pts = 4.0
            reasons.append("No Node.js, TypeScript, or Python backend required in qualifications.")
        else:
            lang_pts = 10.0
            reasons.append("Short snippet — enrich full JD before trusting score.")
    else:
        if any(_matches_skill(req_hay, s) for s in skills[:6]):
            lang_pts = 30.0
            reasons.append("Primary profile stack found in requirements.")

    # 3. Supporting Skills & Resume Architecture Concepts (25 pts) — scoped to req_hay (fallback full_hay for <400c JDs)
    matched_skills: list[str] = []
    missing_skills: list[str] = []
    for skill in skills:
        if _matches_skill(skill_hay, skill):
            matched_skills.append(skill)
        elif skill.lower() in HIGH_PRIORITY_SKILLS:
            missing_skills.append(skill)

    arch_hits = [t for t in RESUME_ARCHITECTURE_TERMS if t in skill_hay]
    if len(skills) <= 6:
        skill_pts = 25.0 * min(1.0, len(matched_skills) / max(1, len(skills)))
    else:
        # Orthogonalize: collapse primary language aliases (Node/TS/JS/Fastify/Express/Python/FastAPI...)
        # into at most 1 slot when lang_pts already rewarded the primary backend language.
        primary_lang_pool = NODE_PRIMARY_SKILLS | PYTHON_BACKEND_SKILLS
        if lang_pts > 0:
            non_lang_matched = [s for s in matched_skills if s.lower() not in primary_lang_pool]
            has_any_lang_match = any(s.lower() in primary_lang_pool for s in matched_skills)
            ortho_count = len(non_lang_matched) + (1 if has_any_lang_match else 0)
            skill_pts = 13.0 * min(1.0, ortho_count / 5.0)
        else:
            skill_pts = 13.0 * min(1.0, len(matched_skills) / 6.0)
        skill_pts += 12.0 * min(1.0, len(arch_hits) / 4.0)

    parsed_req = parse_structured_requirements(title, jd_raw, existing_ai_verdict)
    pref_skills = parsed_req.get("skills_preferred") or []
    pref_matched = [
        s for s in pref_skills
        if any(
            ps.lower() == s.lower()
            or _matches_skill(ps.lower(), s)
            or _matches_skill(s.lower(), ps)
            for ps in skills
        )
    ]
    if pref_matched:
        skill_pts = min(25.0, skill_pts + min(3.0, float(len(pref_matched))))
        reasons.append(f"Preferred skills match: {', '.join(pref_matched[:4])}.")
    skill_pts = min(25.0, skill_pts)
    if lang_pts > 0:
        # Prevent unverified roles from stacking lang_pts=30 + skill_pts=25 to saturate at 100.
        combined_cap = 50.0 if pref_matched else 48.0
        if (lang_pts + skill_pts) > combined_cap:
            skill_pts = max(0.0, combined_cap - lang_pts)
    if arch_hits:
        reasons.append(f"Resume concepts: {', '.join(arch_hits[:5])}.")

    # 4. Strict City Location & Work Mode (20 pts)
    loc_pts = 0.0
    if work_mode != "unknown" and work_modes:
        loc_pts += 8.0 if work_mode.lower() in work_modes else 0.0
    else:
        loc_pts += 5.0

    non_blr_hard_fail = False
    bare_india_review = False
    if preferred_locs:
        pref_expanded = set(pl.lower() for pl in preferred_locs)
        if "bengaluru" in pref_expanded or "bangalore" in pref_expanded or "blr" in pref_expanded:
            pref_expanded.update({"bengaluru", "bangalore"})
        strict_pref = {pl for pl in pref_expanded if pl not in {"remote", "india"}}
        if any(pl in loc_low for pl in strict_pref) or (
            ("bengaluru" in pref_expanded) and bool(re.search(r"\bblr\b", loc_low))
        ):
            loc_pts += 12.0
        elif "bengaluru" in pref_expanded and is_review_location(location, jd_raw, cfg=eff):
            loc_pts += 6.0
            reasons.append(f"Location '{location}' flagged for review (JD mentions Bengaluru/Bangalore).")
        elif "bengaluru" in pref_expanded and classify_india_remote_review(company_name, location)[0]:
            bare_india_review = True
            loc_pts += 4.0
            reasons.append(f"Bare 'India' location '{location}' at known BLR catalog company — flagged for review.")
        elif "bengaluru" in pref_expanded:
            non_blr_hard_fail = _is_non_blr_hard_fail(location, work_mode, jd_raw, preferred_locs, cfg=eff)
            loc_pts = max(0.0, loc_pts - 8.0)
            reasons.append(f"Location '{location}' is not strictly Bengaluru/Bangalore.")
    else:
        loc_pts += 12.0

    has_competing_cap = (
        user_has_node_profile
        and len(jd_raw or "") > 100
        and (
            ts_only_frontend
            or (has_competing and not (has_node_backend or has_py_req or (has_ts_req and not ts_only_frontend)))
        )
    )
    embed_pts = 0.0
    if (
        embedding_sim is not None
        and not mismatch_hit
        and not non_blr_hard_fail
        and company_type != "service"
        and not has_competing_cap
        and (lang_pts == 4.0 or (len(jd_raw or "") >= 300 and lang_pts >= 0.0))
    ):
        sim_val = float(embedding_sim)
        if math.isfinite(sim_val):
            embed_pts = max(0.0, min(8.0, ((sim_val - 0.35) / 0.50) * 8.0))
            if embed_pts > 0.0:
                reasons.append(f"Semantic similarity +{embed_pts:.1f} pts ({sim_val:.2f}).")

    final_score = max(0, min(100, round(role_pts + lang_pts + skill_pts + loc_pts + embed_pts)))
    if mismatch_hit:
        final_score = min(final_score, 32)
    elif has_competing_cap or non_blr_hard_fail:
        final_score = min(final_score, 40)

    rule_score = final_score

    cand_yoe = (
        float(profile.years_experience)
        if profile.years_experience is not None
        else float(eff.candidate_yoe if eff is not None else 4.0)
    )
    annotated_verdict = flag_ai_yoe_hallucination(existing_ai_verdict, cand_yoe)

    # If a Gemini AI verifier verdict exists, blend/surface it explicitly!
    if annotated_verdict and isinstance(annotated_verdict.get("fit_score"), (int, float)):
        ai_fit = int(annotated_verdict["fit_score"])
        if annotated_verdict.get("is_true_match") is False:
            final_score = min(final_score, ai_fit, 40)
        else:
            final_score = round(final_score * 0.35 + ai_fit * 0.65)

    # Enforce deterministic hard caps AFTER AI blending so Gemini cannot override blocked/mismatch/non-BLR gates.
    if company_type == "service":
        final_score = min(final_score, 25)
        reasons.append("Service/staffing company — capped <=25%.")
    if mismatch_hit:
        final_score = min(final_score, 32)
    if non_blr_hard_fail:
        final_score = min(final_score, 40)
        reasons.append("Exact non-Bengaluru location — hard-capped <=40% fit / <=25% chance.")

    acc_score, acc_reasons = _compute_acceptability(
        profile,
        match_score=final_score,
        title=title,
        jd_raw=jd_raw,
        salary_text=salary_text,
        date_posted=date_posted,
        primary_apply_kind=primary_apply_kind,
        company_type=company_type,
        mismatch_hit=mismatch_hit,
        min_yoe=min_yoe,
        ai_verdict=annotated_verdict,
        cfg=eff,
        comp_tier=comp_tier,
        est_25l_plus=est_25l_plus,
        rule_score=rule_score,
        non_blr_hard_fail=non_blr_hard_fail,
        bare_india_review=bare_india_review,
    )

    return final_score, {
        "matched_skills": matched_skills,
        "missing_skills": missing_skills[:6],
        "reasons": reasons,
        "blocked": False,
        "acceptance_score": acc_score,
        "acceptance_reasons": acc_reasons,
        "min_yoe": min_yoe,
        "ai_verdict": annotated_verdict,
        "rule_score": rule_score,
        "score_version": "v6",
        "yoe_gap": round(min_yoe - cand_yoe, 1) if min_yoe is not None else None,
        "comp_tier": comp_tier,
        "est_25l_plus": bool(est_25l_plus),
        "embedding_sim": emb_out,
    }


def is_profile_sanity_ok(profile: Profile | None) -> tuple[bool, str]:
    """Guard rescore operations against corrupted/empty profiles (e.g. years_experience=None or <3 skills)."""
    if profile is None:
        return False, "Profile is missing."
    if profile.years_experience is None:
        return False, "Profile years_experience is unset (None); verify profile before rescoring."
    skills = _load_list(profile.skills_json)
    if len(skills) < 3:
        return False, f"Profile has only {len(skills)} skill(s) (expected >= 3); verify profile before rescoring."
    return True, "ok"


def score_job_record(
    job: Any,
    profile: Profile | None,
    *,
    cfg: "PersonalConfig | None" = None,
    existing_ai_verdict: dict[str, Any] | None = None,
    comp_tier: str | None = None,
    est_25l_plus: bool | None = None,
    embedding_sim: float | None = None,
) -> tuple[int, dict[str, Any]]:
    """Consistent wrapper forwarding job fields, enrichment comp_tier/est_25l_plus, AI verdict, and cfg to score_job."""
    try:
        prev_meta = json.loads(getattr(job, "match_details_json", None) or "{}")
        if not isinstance(prev_meta, dict):
            prev_meta = {}
    except (json.JSONDecodeError, TypeError):
        prev_meta = {}
    try:
        prev_enr = json.loads(getattr(job, "enrichment_json", None) or "{}")
        if not isinstance(prev_enr, dict):
            prev_enr = {}
    except (json.JSONDecodeError, TypeError):
        prev_enr = {}

    eff_av = existing_ai_verdict if existing_ai_verdict is not None else prev_meta.get("ai_verdict")
    if not isinstance(eff_av, dict):
        eff_av = None
    eff_comp_tier = str(comp_tier if comp_tier is not None else (prev_enr.get("comp_tier") or prev_meta.get("comp_tier") or ""))
    eff_est_25l = bool(
        est_25l_plus
        if est_25l_plus is not None
        else prev_enr.get("est_25l_plus", prev_meta.get("est_25l_plus", False))
    )
    eff_emb = embedding_sim if embedding_sim is not None else prev_meta.get("embedding_sim")
    if eff_emb is not None:
        try:
            eff_emb = float(eff_emb)
        except (TypeError, ValueError):
            eff_emb = None

    return score_job(
        profile,
        company_name=str(getattr(job, "company_name", "") or ""),
        title=str(getattr(job, "title", "") or ""),
        location=str(getattr(job, "location", "") or ""),
        work_mode=str(getattr(job, "work_mode", "unknown") or "unknown"),
        jd_raw=str(getattr(job, "jd_raw", "") or ""),
        salary_text=str(getattr(job, "salary_text", "") or ""),
        date_posted=getattr(job, "date_posted", None),
        primary_apply_kind=str(getattr(job, "primary_apply_kind", "board") or "board"),
        company_type=str(getattr(job, "company_type", "unknown") or "unknown"),
        existing_ai_verdict=eff_av,
        cfg=cfg,
        comp_tier=eff_comp_tier,
        est_25l_plus=eff_est_25l,
        embedding_sim=eff_emb,
    )
