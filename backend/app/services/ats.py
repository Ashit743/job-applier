import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "gh_src",
    "lever-source",
    "lever-origin",
    "ref",
    "refid",
    "trackingid",
    "trk",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "source",
    "src",
    "midtoken",
    "mideid",
    "lipi",
    "lg",
    "euid",
    "oga",
}


def detect_ats_type(url: str) -> str:
    """Classify a job URL into a supported ATS or job-board identifier."""
    low = (url or "").strip().lower()
    if "greenhouse.io" in low or "boards-api.greenhouse.io" in low:
        return "greenhouse"
    if "lever.co" in low:
        return "lever"
    if "ashbyhq.com" in low:
        return "ashby"
    if "smartrecruiters.com" in low:
        return "smartrecruiters"
    if "workable.com" in low:
        return "workable"
    if "recruitee.com" in low:
        return "recruitee"
    if "teamtailor.com" in low:
        return "teamtailor"
    if "breezy.hr" in low:
        return "breezy"
    if "jobs.personio." in low:
        return "personio"
    if "bamboohr.com" in low:
        return "bamboohr"
    if "freshteam.com" in low:
        return "freshteam"
    if "myworkdayjobs.com" in low or "myworkday.com" in low or "workday.com" in low:
        return "workday"
    if "icims.com" in low:
        return "icims"
    if "linkedin.com" in low:
        return "linkedin"
    if "indeed." in low:
        return "indeed"
    if "instahyre.com" in low:
        return "instahyre"
    if "naukri.com" in low:
        return "naukri"
    if "wellfound.com" in low or "angel.co" in low:
        return "wellfound"
    if "cutshort.io" in low:
        return "cutshort"
    return "custom"


def canonicalize_url(raw_url: str) -> str:
    """Normalize a job URL and strip noisy tracking query parameters."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return ""
    if not re.match(r"^https?://", cleaned, flags=re.IGNORECASE):
        cleaned = "https://" + cleaned

    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    if netloc.startswith("www.") and any(
        d in netloc for d in ("greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com", "workable.com")
    ):
        netloc = netloc[4:]

    path = re.sub(r"/+", "/", parts.path).rstrip("/")
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    ]
    kept_params.sort()
    query = urlencode(kept_params)
    return urlunsplit((scheme, netloc, path, query, ""))


def _normalize_token(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def strip_title_job_id(title: str) -> str:
    """Strip trailing requisition/Job ID suffixes so reposts merge cleanly (e.g. '- Job ID: 10621188')."""
    t = (title or "").strip()
    t = re.sub(r"\s*[-|–]\s*job\s*id\s*:?\s*\d*\s*$", "", t, flags=re.I)
    t = re.sub(r"\s*\(\s*job\s*id\s*:?\s*\d+\s*\)\s*$", "", t, flags=re.I)
    return re.sub(r"\s{2,}", " ", t).strip()


def normalize_bengaluru_location(location: str) -> str:
    """Canonicalize all Bengaluru / Bangalore / BLR strings to 'Bengaluru, India'."""
    raw = re.sub(r"\s*,\s*,+", ", ", (location or "").strip())
    raw = re.sub(r"\s{2,}", " ", raw).strip(" ,")
    if not raw:
        return ""
    low = raw.lower()
    if "bengaluru" in low or "bangalore" in low or re.search(r"\bblr\b", low):
        return "Bengaluru, India"
    return raw


def compute_dedup_hash(company_name: str, title: str, location: str = "") -> str:
    """Fallback fingerprint for detecting the same role posted across multiple boards."""
    norm_loc = normalize_bengaluru_location(location)
    payload = "|".join([
        _normalize_token(company_name),
        _normalize_token(strip_title_job_id(title)),
        _normalize_token(norm_loc),
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def infer_work_mode(location: str = "", jd_raw: str = "") -> str:
    """Infer remote / hybrid / onsite across location AND full JD text (Indian + global phrasing)."""
    loc = (location or "").lower()
    jd = (jd_raw or "").lower()[:12000]
    # 1. Explicit location signals first
    if re.search(r"\b(fully remote|remote-first|remote only|100% remote|work from home|wfh|remote)\b", loc):
        return "hybrid" if "hybrid" in loc else "remote"
    if "hybrid" in loc:
        return "hybrid"
    if re.search(r"\b(on-site|onsite|in-office|in office|wfo|work from office)\b", loc):
        return "onsite"
    # 2. Full JD body signals (handles '3 days in office', 'hybrid work model', 'work from office', etc.)
    if re.search(
        r"\b(hybrid\s*(?:work|model|environment|role|schedule|working|policy|mode|approach|setup|arrangement)?|"
        r"(?:1|2|3|4|two|three|four)\s*(?:[-–to ]+\s*(?:2|3|4|four))?\s*days?\s*(?:a\s+week|per\s+week|/week)?\s*(?:in[- ]?office|on[- ]?site|from\s+the?\s*office)|"
        r"blend\s+of\s+(?:remote|in[- ]?office)|flexible\s+(?:hybrid|in[- ]?office)|"
        r"in[- ]?person\s+(?:several|multiple|some|2|3)\s+days)\b",
        jd,
    ):
        return "hybrid"
    if re.search(r"\b(fully remote|100% remote|remote[- ]first|work from home|work from anywhere|distributed[- ]first|permanently remote)\b", jd):
        return "remote"
    if re.search(
        r"\b(on[- ]?site\s+(?:role|position|requirement|at\s+our|in\s+our|only|environment|work|in\s+bengaluru|in\s+bangalore)|"
        r"work\s+from\s+office|\bwfo\b|5\s*days?\s*(?:a\s+week|per\s+week)?\s*(?:in[- ]?office|on[- ]?site)|"
        r"in[- ]?office\s+(?:role|expectation|requirement|presence|collaboration|full[- ]?time|position)|"
        r"expected\s+to\s+(?:work|be)\s+(?:from|in)\s+(?:the\s+)?office|"
        r"required\s+to\s+work\s+(?:on[- ]?site|from\s+(?:the\s+)?office))\b",
        jd,
    ):
        return "onsite"
    # Broad fallback phrase check
    if "remote" in jd and not re.search(r"(no remote|not remote|non-remote|remote\s+(?:work|option)\s+is\s+not|remote\s+debugging|remote\s+servers?|remote\s+procedure)", jd):
        if re.search(r"\b(remote\s+(?:role|position|work|friendly|opportunity|option|days?|flexibility)|option\s+to\s+work\s+remotely|work\s+remotely)\b", jd):
            return "hybrid" if re.search(r"\b(office|bengaluru|bangalore|in[- ]?person)\b", jd) else "remote"
    if re.search(r"\b(in[- ]?office|onsite|on[- ]?site)\b", jd):
        return "onsite"
    return "unknown"
