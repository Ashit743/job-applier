import html
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .ats import canonicalize_url, detect_ats_type

IGNORED_SUBSTRINGS = (
    "unsubscribe",
    "preferences",
    "notification",
    "privacy",
    "help.linkedin.com",
    "linkedin.com/comm/feed",
    "linkedin.com/comm/messaging",
    "linkedin.com/comm/mynetwork",
    "linkedin.com/comm/in/",
    "linkedin.com/comm/jobs/search",
    "linkedin.com/jobs/search",
    "linkedin.com/comm/jobs/alerts",
    "linkedin.com/jobs/alerts",
    "linkedin.com/comm/jobs/collections",
    "linkedin.com/help",
    "mailto:",
    "twitter.com",
    "facebook.com",
    "instagram.com",
    "youtube.com",
    "play.google.com",
    "apps.apple.com",
    "schemas.microsoft.com",
    "w3.org",
    "fonts.googleapis.com",
    "cdn.",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".css",
    ".js",
)

JOB_HINT_PATTERNS = (
    "/jobs/view/",
    "/comm/jobs/view/",
    "viewjob",
    "/rc/clk/dl",
    "/rc/clk?",
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "smartrecruiters.com",
    "workable.com",
    "recruitee.com",
    "myworkdayjobs.com",
    "icims.com",
    "instahyre.com/job-",
    "instahyre.com%2fjob-",
    "naukri.com/job-listings",
    "naukri.com/jd/job-listings",
    "wellfound.com/jobs/",
    "cutshort.io/job/",
    "/careers/",
    "/jobs/",
    "/job/",
    "/posting/",
)

ANCHOR_RE = re.compile(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
PLAIN_URL_RE = re.compile(r'https?://[^\s<>"\'\)]+', re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
NAUKRI_SLUG_RE = re.compile(
    r"job-listings-(.+?)-([a-z0-9-]+?)-(\d+)-to-(\d+)-years-(\d+)",
    re.IGNORECASE,
)
CITY_TOKENS = (
    "bengaluru", "bangalore", "hyderabad", "pune", "chennai", "mumbai",
    "gurugram", "gurgaon", "noida", "delhi", "kolkata", "ahmedabad", "kochi",
)


def _is_likely_job_url(url: str) -> bool:
    low = url.lower()
    if any(bad in low for bad in IGNORED_SUBSTRINGS):
        return False
    return any(hint in low for hint in JOB_HINT_PATTERNS)


def _clean_text(raw: str) -> str:
    # Strip trailing truncated HTML tag fragments (e.g. '<td style="') and decode HTML entities cleanly
    s = re.sub(r"<[^>]*$", " ", raw or "")
    s = html.unescape(TAG_RE.sub(" ", s))
    s = re.sub(r"<[^>]*$", " ", s)
    return re.sub(r"\s+", " ", s).strip()


TITLE_FRAGMENT_COMPANIES = {
    "ii", "iii", "iv", "i", "v", "vi", "sr", "jr", "senior", "junior", "lead", "staff", "principal",
    "backend", "back-end", "back end", "frontend", "front-end", "front end",
    "fullstack", "full stack", "full-stack", "applications",
    "application", "platform", "systems", "software", "engineer", "engineering",
    "developer", "development", "sde", "sde i", "sde ii", "sde iii", "sde 1", "sde 2", "sde 3",
    "swe", "swe i", "swe ii", "mts", "node", "node.js", "nodejs", "python", "java",
    "typescript", "react", "aws", "cloud", "data", "data engineer", "analytics engineer",
    "ml engineer", "devops", "sre", "sre tools", "site reliability", "qa", "qa automation",
    "sdet", "security", "network automation", "mobile", "gtm", "remote", "hybrid", "onsite",
    "india", "karnataka", "bengaluru", "bangalore", "ftc", "advertising", "ecosystem",
    "stack developer", "joiners only", "developer for", "wwe champions",
    "cdh applications", "aem fullstack", "finance data and technology",
}

_INVALID_COMPANY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^[ivx]+$", re.I),
    re.compile(r"^(?:sde|swe|mts|l|e)\s*[-_ ]?\s*(?:i{1,3}|iv|[1-6])$", re.I),
    re.compile(r"^(?:senior|sr\.?|junior|jr\.?|lead|staff|principal|director|manager|head|architect)\s*[-–:/]", re.I),
    re.compile(r"^(?:back[- ]?end|front[- ]?end|full[- ]?stack|stack\s+developer|software\s+(?:engineer|developer|dev)|qa\s+automation|sre\s+tools|network\s+automation)\b", re.I),
    re.compile(r"^(?:engineering|platform|backend|frontend|systems|software|data|product|cloud)\s+l\s*[1-6]$", re.I),
    re.compile(r"^(?:enterprise|internal|consumer|core)\s+apps?$", re.I),
    re.compile(r"^(?:c\+\+|c#|\.net|dotnet|golang|go|python|java|javascript|typescript|rust|ruby|php|kotlin|scala|swift|sql|html|css|react|angular|vue\.?js|django|flask|node\.?js|spring\s+boot)$", re.I),
    re.compile(r"^(?:node\.?js|react|python|java|golang|typescript|genai)\s*[/|,&+-]\s*(?:node\.?js|react|python|java|golang|typescript|genai|ai)\b", re.I),
    re.compile(r"\b(?:joiners?\s+only|immediate\s+joiner|hiring\s+alert|walk[- ]?in|developer\s+for|engineer\s+for)\b", re.I),
    re.compile(r"\b(?:reality\s+show|entertainment\s+show|money\s+entertainment)\b", re.I),
    re.compile(r"\b(?:fdt|gtm)\)\s*$", re.I),
)


def _is_invalid_company_name(val: str) -> bool:
    """Deterministic guard rejecting role fragments, seniority levels, and alert UI boilerplate as company names."""
    raw_s = re.sub(r"\s+", " ", (val or "").strip(" ·|-•\t,:;"))
    if raw_s.lower() == ".net":
        return True
    s = raw_s.strip(".")
    if not s or len(s) <= 1:
        return True
    low = s.lower()
    if low in {"unknown", "unknown company", "n/a", "none", "tbd"}:
        return True
    if low in TITLE_FRAGMENT_COMPANIES:
        return True
    base = re.sub(r"\s*\([^)]*\)\s*$", "", low).strip()
    if not base or base in TITLE_FRAGMENT_COMPANIES:
        return True
    if any(rx.search(s) for rx in _INVALID_COMPANY_PATTERNS):
        return True
    return False


def _is_title_fragment_company(val: str) -> bool:
    return _is_invalid_company_name(val)


def recover_company_from_alert_context(jd_raw: str, apply_url: str = "") -> str:
    """Best-effort recovery of the real employer from Gmail alert header text or Naukri/Instahyre URL slugs."""
    text = jd_raw or ""
    # 1. LinkedIn alert snippet trailing card FIRST (most accurate per-card company): "). <Company> · Bengaluru"
    m_card = re.search(r"\)\.\s*([A-Za-z0-9][A-Za-z0-9 .&'()+/-]{1,65}?)\s*·\s*(?:Bengaluru|Bangalore|BLR|India)", text, re.I)
    if m_card:
        cand = m_card.group(1).strip(" ·|-")
        if cand and not _is_invalid_company_name(cand):
            return cand[:120]
    # 2. LinkedIn alert header fallback: "You may be a fit for <Company>’s ..."
    m_fit = re.search(r"You may be a fit for\s+([^'’]+?)[’']s\s+(?:Software|Senior|Backend|Full|Staff|Lead|SDE|MTS|Frontend|Principal)", text, re.I)
    if m_fit:
        cand = m_fit.group(1).strip(" ·|-")
        if cand and not _is_invalid_company_name(cand):
            return cand[:120]
    # 3. LinkedIn subject pattern: "job at <Company>" or "is hiring: ... <Company>"
    m_at = re.search(r"\bjob\s+at\s+([A-Za-z0-9][A-Za-z0-9 .&'()+-]{1,50}?)(?:\s*[·|).,\n]|\s+in\s+Bengaluru|\s+in\s+Bangalore)", text, re.I)
    if m_at:
        cand = m_at.group(1).strip(" ·|-")
        if cand and not _is_invalid_company_name(cand):
            return cand[:120]
    # 4. Naukri URL slug: ...-<company>-bengaluru-<x>-to-<y>-years-...
    url_low = (apply_url or "").lower()
    if "naukri.com/" in url_low and "job-listings-" in url_low:
        m_nk = re.search(r"-(?:bangalore|bengaluru|wfh-only|only|bi-bfbdi)-([a-z0-9-]+?)-(?:bengaluru|bangalore)-\d+-to-\d+-years", url_low)
        if m_nk:
            slug_co = re.sub(r"-(?:private-limited|pvt-ltd|india|limited|ltd|l-t)$", "", m_nk.group(1)).strip("-")
            if slug_co and len(slug_co) >= 3:
                cand = slug_co.replace("-", " ").title()
                if not _is_invalid_company_name(cand):
                    return cand[:120]
    # 5. Instahyre URL slug: ...-at-<company>-bangalore
    if "instahyre.com/job-" in url_low:
        _t, s_co = _parse_instahyre_slug(apply_url)
        s_co = re.sub(r"\s+(?:bangalore|bengaluru)$", "", s_co, flags=re.I).strip()
        if s_co and not _is_invalid_company_name(s_co):
            return s_co[:120]
    return ""


def _parse_trailing_company_location(trailing_html: str) -> tuple[str, str, str]:
    """Best-effort extract (company, location, snippet) immediately following a job card link."""
    # Remove any incomplete trailing HTML tag BEFORE splitting cells so '<td style="' never leaks
    cleaned_html = re.sub(r"<[^>]*$", "", trailing_html or "")
    text = re.sub(r"</?(?:td|tr|div|p|br|span|li)[^>]*>", "\n", cleaned_html, flags=re.I)
    text = html.unescape(TAG_RE.sub(" ", text))
    lines = [re.sub(r"\s+", " ", ln).strip(" ·|-•\t") for ln in text.splitlines()]
    lines = [ln for ln in lines if ln and len(ln) <= 120]
    company = ""
    location = ""
    for ln in lines[:10]:
        low = ln.lower()
        if any(skip in low for skip in ("actively hiring", "connection", "easy apply", "posted", "view job", "apply", "based on your alert")):
            continue
        if "·" in ln:
            parts = [p.strip() for p in ln.split("·") if p.strip()]
            if parts and not company and len(parts[0]) <= 80 and not _is_title_fragment_company(parts[0]):
                company = parts[0]
            if len(parts) >= 2 and not location:
                location = parts[1][:100]
            if company and location:
                break
        elif not company and not _is_title_fragment_company(ln) and not any(c in low for c in CITY_TOKENS) and not re.search(r"\d+\s*[-–to]+\s*\d+\s*yr", low) and len(ln) <= 70:
            company = ln
        elif not location and (any(c in low for c in CITY_TOKENS) or "india" in low or "remote" in low):
            location = ln[:100]
        if company and location:
            break
    snippet = " · ".join(lines[:6])[:300]
    return company.rstrip(".").strip(), location.strip(), snippet


def _parse_naukri_slug(url: str, anchor_text: str) -> tuple[str, str, str, str]:
    """Extract (title, company, location, yoe_hint) from Naukri job-listings URL slug."""
    path = urlsplit(url).path.strip("/")
    m = re.search(r"job-listings-(.+)-(\d+)-to-(\d+)-years-\d+", path, re.I)
    title = _clean_text(anchor_text)
    company = ""
    location = ""
    yoe_hint = ""
    if m:
        body = m.group(1).lower()
        yoe_hint = f"{m.group(2)}-{m.group(3)} years"
        found_cities = [c.title() for c in CITY_TOKENS if re.search(rf"(?:^|-){c}(?:-|$)", body)]
        if found_cities:
            location = ", ".join(found_cities[:3])
            # Remove trailing city segment(s) to isolate title-company
            first_city_pos = min(body.find(f"-{c.lower()}") for c in found_cities if body.find(f"-{c.lower()}") >= 0)
            title_co = body[:first_city_pos]
        else:
            title_co = body
        # Remove title slug prefix if we have clean anchor text
        if title:
            t_slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
            if t_slug and title_co.startswith(t_slug + "-"):
                co_slug = title_co[len(t_slug) + 1 :]
                co_slug = re.sub(r"-(?:private-limited|pvt-ltd|india|limited|ltd|inc|llc)$", "", co_slug)
                company = co_slug.replace("-", " ").title().strip()
        if not company:
            # Fallback: strip trailing corporate suffixes
            parts = [p for p in title_co.split("-") if p]
            if len(parts) >= 2:
                company = " ".join(parts[-2:]).title()
    return (title[:160] or "Job Posting (Naukri)"), company[:120], location, yoe_hint


def _guess_title_and_company(url: str, anchor_text: str) -> tuple[str, str]:
    clean_text = _clean_text(anchor_text)
    if clean_text and len(clean_text) >= 4 and not clean_text.lower().startswith(("http", "view job", "apply now", "see job")):
        if " at " in clean_text:
            left, right = clean_text.split(" at ", 1)
            r_clean = right.strip()[:120]
            return left.strip()[:160], ("" if _is_invalid_company_name(r_clean) else r_clean)
        if " - " in clean_text:
            parts = [p.strip() for p in clean_text.split(" - ") if p.strip()]
            if len(parts) >= 2:
                # Never treat role/level/location suffixes like "Frontend", "II", "Remote", "Java Full Stack" as company
                if _is_invalid_company_name(parts[1]) or re.search(r"\b(java|python|node|react|vue|full[- ]?stack|backend|frontend|mobile|platform|cloud|data)\b", parts[1], re.I):
                    return clean_text[:160], ""
                return parts[0][:160], parts[1][:120]
        return clean_text[:160], ""

    parts = urlsplit(url)
    host = parts.netloc.lower()
    path_bits = [b for b in parts.path.split("/") if b]
    company = ""
    if "greenhouse.io" in host and path_bits:
        company = path_bits[0].replace("-", " ").title()
    elif "lever.co" in host and path_bits:
        company = path_bits[0].replace("-", " ").title()
    elif "ashbyhq.com" in host and path_bits:
        company = path_bits[0].replace("-", " ").title()
    elif "smartrecruiters.com" in host and path_bits:
        company = path_bits[0].replace("-", " ").title()
    elif "recruitee.com" in host:
        company = host.split(".")[0].replace("-", " ").title()
    elif "myworkdayjobs.com" in host:
        company = host.split(".")[0].replace("-", " ").title()

    slug = path_bits[-1] if path_bits else ""
    slug_clean = re.sub(r"[-_]+", " ", slug).strip()
    title = slug_clean.title()[:160] if slug_clean and not slug_clean.isdigit() else "Job Posting (Imported)"
    return title, company or "Unknown Company"


def _parse_subject_hint(subject: str) -> tuple[str, str, str]:
    """Extract (title, company, location) hints from Instahyre / Indeed single-job alert subjects."""
    subj = _clean_text(subject)
    if not subj:
        return "", "", ""
    # Instahyre: "Job | Product-Minded Software Engineer at BrightChamps (Bangalore)"
    m_ih = re.match(r"^Job\s*\|\s*(.+?)\s+at\s+(.+?)\s*\(([^)]+)\)\s*$", subj, re.I)
    if m_ih:
        return m_ih.group(1).strip()[:160], m_ih.group(2).strip()[:120], m_ih.group(3).strip()[:100]
    # Indeed: "vue.js in Bangalore, Karnataka: Lead UI Engineer at Apple"
    # or "Lead UI Engineer at Apple. 1 vue.js job in Bangalore, Karnataka"
    loc = ""
    if re.search(r"\b(bengaluru|bangalore)\b", subj, re.I):
        loc = "Bengaluru, India"
    m_ind1 = re.search(r":\s*(.+?)\s+at\s+([^.|]+?)(?:\s+and\s+\d+|$)", subj, re.I)
    if m_ind1:
        return m_ind1.group(1).strip()[:160], m_ind1.group(2).strip()[:120], loc
    m_ind2 = re.match(r"^(.+?)\s+at\s+([^.|]+?)(?:\.|,\s*\d|\s+and\s+\d+|$)", subj, re.I)
    if m_ind2 and len(m_ind2.group(1)) <= 120:
        return m_ind2.group(1).strip()[:160], m_ind2.group(2).strip()[:120], loc
    return "", "", loc


def _infer_sub_source(url: str, ats_type: str = "") -> str | None:
    if ats_type in {"indeed", "linkedin", "naukri", "instahyre", "wellfound", "cutshort"}:
        return ats_type
    low = (url or "").lower()
    for plat in ("indeed", "linkedin", "naukri", "instahyre", "wellfound", "cutshort"):
        if f"{plat}." in low:
            return plat
    return None


def _extract_inr_salary(text: str) -> str:
    """Extract INR salary clues from Indeed India cards (e.g. '₹18,00,000 - ₹32,00,000 a year', '25 - 40 LPA')."""
    if not text:
        return ""
    m = re.search(
        r"(?:₹|rs\.?\s*|inr\s*)\s*\d[\d,]*(?:\.\d+)?\s*(?:lpa|lakhs?|l\b|k)?\s*(?:[-–to]+\s*(?:₹|rs\.?\s*|inr\s*)?\s*\d[\d,]*(?:\.\d+)?\s*(?:lpa|lakhs?|l\b|k)?)?(?:\s*(?:a|per)\s*(?:year|annum|month))?",
        text,
        re.I,
    )
    if m:
        return re.sub(r"\s+", " ", m.group(0)).strip()[:80]
    m_lpa = re.search(r"\b\d{1,2}(?:\.\d+)?\s*(?:[-–to]+\s*\d{1,2}(?:\.\d+)?)?\s*lpa\b", text, re.I)
    return m_lpa.group(0).strip()[:80] if m_lpa else ""


def _unwrap_indeed_jk(raw_url: str) -> str:
    """Recursively URL-decode Indeed redirect links (up to 2 passes) to extract jk= cleanly."""
    cur = html.unescape(raw_url or "").strip().rstrip(".,;:")
    for _pass in range(3):
        low = cur.lower()
        if "indeed." not in low:
            break
        if "viewjob" in low or "/rc/clk" in low or "clk?" in low:
            qs = parse_qs(urlsplit(cur).query)
            jk = (qs.get("jk") or qs.get("vjk") or [""])[0].strip()
            if re.match(r"^[0-9a-f]{10,24}$", jk, re.I):
                return f"https://in.indeed.com/viewjob?jk={jk}"
            # Nested redirect query param (e.g. url=, next=, redirect=, u=)
            nested = ""
            for key in ("url", "u", "next", "redirect", "dest"):
                val = (qs.get(key) or [""])[0]
                if val:
                    nested = val
                    break
            if nested:
                cur = unquote(nested)
                continue
        decoded = unquote(cur)
        if decoded == cur:
            break
        cur = decoded
    m_jk = re.search(r"[?&](?:v?jk)=([0-9a-f]{10,24})\b", cur, re.I)
    if m_jk:
        return f"https://in.indeed.com/viewjob?jk={m_jk.group(1)}"
    return raw_url


def _parse_indeed_email(raw_html: str, text_body: str = "", subject: str = "") -> list[dict[str, Any]]:
    """Dedicated Indeed India alert parser with 2-pass jk= decoding and strict per-card isolation."""
    subj_title, subj_co, subj_loc = _parse_subject_hint(subject)
    blob = f"{raw_html or ''}\n{text_body or ''}"
    anchors = list(ANCHOR_RE.finditer(blob))
    by_url: dict[str, dict[str, Any]] = {}

    indeed_anchors = [
        (i, m)
        for i, m in enumerate(anchors)
        if any(h in html.unescape(m.group(1)).lower() for h in ("indeed.com/rc/clk", "r.indeed.com", "click.indeed.com", "in.indeed.com/viewjob", "indeed.com/viewjob"))
    ]
    for pos, (orig_idx, m) in enumerate(indeed_anchors):
        raw_href = html.unescape(m.group(1)).strip().rstrip(".,;:")
        canon = _unwrap_indeed_jk(raw_href)
        if "in.indeed.com/viewjob?jk=" not in canon.lower():
            continue
        # Isolate strictly between this anchor and the next distinct Indeed job card!
        end_pos = min(len(blob), m.end() + 1800)
        for _ni, nm in indeed_anchors[pos + 1 :]:
            nm_canon = _unwrap_indeed_jk(html.unescape(nm.group(1)).strip())
            if nm.start() >= end_pos:
                break
            if nm_canon != canon:
                end_pos = nm.start()
                break
        trailing = blob[m.end() : end_pos]
        label_txt = _clean_text(m.group(2))
        if label_txt.lower() in {"view job", "apply", "apply now", "see job", "read more", ""}:
            label_txt = ""
        t_guess, c_guess = _guess_title_and_company(canon, label_txt)
        title = t_guess if (label_txt and not t_guess.startswith("Job Posting (")) else (subj_title or "")
        company = c_guess if (c_guess and c_guess != "Unknown Company") else ""
        t_co, t_loc, snippet = _parse_trailing_company_location(trailing)
        comp_hint = _extract_inr_salary(re.sub(r"<[^>]+>", " ", html.unescape(trailing)))
        if not company and t_co and "<" not in t_co and not _is_title_fragment_company(t_co):
            company = t_co
        if not company and subj_co:
            company = subj_co
        location = t_loc if (t_loc and "<" not in t_loc) else subj_loc

        prev = by_url.get(canon)
        if prev:
            if not prev["title"] and title:
                prev["title"] = title
            if (not prev["company_name"] or prev["company_name"] == "Unknown Company") and company:
                prev["company_name"] = company
            if not prev["location"] and location:
                prev["location"] = location
            if not prev["comp_hint"] and comp_hint:
                prev["comp_hint"] = comp_hint
            if not prev["snippet"] and snippet:
                prev["snippet"] = snippet
            continue

        by_url[canon] = {
            "url": canon,
            "ats_type": "indeed",
            "sub_source": "indeed",
            "title": title[:160],
            "company_name": (company or "Unknown Company")[:120],
            "location": (location or "")[:100],
            "yoe_hint": "",
            "comp_hint": comp_hint,
            "snippet": snippet,
        }

    # Catch plain-text Indeed URLs missed by <a> tags
    for plain in PLAIN_URL_RE.findall(blob):
        pl_low = plain.lower()
        if any(h in pl_low for h in ("indeed.com/rc/clk", "r.indeed.com", "click.indeed.com", "in.indeed.com/viewjob", "indeed.com/viewjob")):
            canon = _unwrap_indeed_jk(plain)
            if "in.indeed.com/viewjob?jk=" in canon.lower() and canon not in by_url and subj_title:
                by_url[canon] = {
                    "url": canon,
                    "ats_type": "indeed",
                    "sub_source": "indeed",
                    "title": subj_title[:160],
                    "company_name": (subj_co or "Unknown Company")[:120],
                    "location": subj_loc,
                    "yoe_hint": "",
                    "comp_hint": _extract_inr_salary(blob),
                    "snippet": "",
                }

    return [c for c in by_url.values() if c.get("title") and not str(c["title"]).startswith("Job Posting (")]


def _unwrap_alert_url(raw_url: str) -> str:
    """Decode Instahyre SES click-tracking wrappers & normalize LinkedIn/Indeed alert URLs strictly locally."""
    u = html.unescape(raw_url).strip().rstrip(".,;:")
    low = u.lower()
    # 1. Instahyre SES click tracker: https://click4.instahyre.com/CL0/https:%2F%2Fwww.instahyre.com%2Fjob-123-.../1/...
    m_ih = re.search(r"click\d*\.instahyre\.com/CL\d+/(https?(?:%3A|:)(?:%2F|/){2}[^/\s]+)", u, re.I)
    if m_ih:
        decoded = unquote(m_ih.group(1)).split("?", 1)[0]
        if "instahyre.com/job-" in decoded.lower():
            return decoded
    if "instahyre.com%2fjob-" in low:
        dec_full = unquote(u)
        m_job = re.search(r"(https?://(?:www\.)?instahyre\.com/job-[^/\s?\"']*/?)", dec_full, re.I)
        if m_job:
            return m_job.group(1)
    # 2. LinkedIn email comm job-view links -> clean canonical job-view URL
    comm_match = re.search(r"linkedin\.com/(?:comm/)?jobs/view/(\d+)", u, re.IGNORECASE)
    if comm_match:
        return f"https://www.linkedin.com/jobs/view/{comm_match.group(1)}"
    # 3. Indeed alert click link -> local viewjob?jk=<HEX> extraction (up to 2 decode passes, zero outbound requests!)
    if "indeed." in low and ("/rc/clk" in low or "r.indeed.com" in low or "click.indeed.com" in low):
        unwrapped = _unwrap_indeed_jk(u)
        if "viewjob?jk=" in unwrapped.lower():
            return unwrapped
    return u


def _parse_instahyre_slug(url: str) -> tuple[str, str]:
    """Extract (title, company) from https://www.instahyre.com/job-499846-product-minded-software-engineer-at-brightchamps/"""
    m = re.search(r"/job-\d+-([^/?#]+)", url, re.I)
    if not m:
        return "", ""
    slug = m.group(1).strip("-").lower()
    if "-at-" in slug:
        t_part, c_part = slug.rsplit("-at-", 1)
        return t_part.replace("-", " ").title().strip()[:160], c_part.replace("-", " ").title().strip()[:120]
    return slug.replace("-", " ").title().strip()[:160], ""


def extract_job_candidates_from_alert(raw_content: str, subject: str = "") -> list[dict[str, Any]]:
    """Extract deduplicated real job links + company/location metadata from alert emails."""
    if not raw_content or not raw_content.strip():
        return []

    low_blob = raw_content.lower()
    if any(k in low_blob for k in ("r.indeed.com/rc/clk", "click.indeed.com", "in.indeed.com/rc/clk", "jobalert.indeed.com", "indeedemail.com")):
        indeed_cands = _parse_indeed_email(raw_content, "", subject=subject)
        if indeed_cands:
            return indeed_cands[:100]

    subj_title, subj_co, subj_loc = _parse_subject_hint(subject)
    by_url: dict[str, dict[str, Any]] = {}

    def _consider(raw_url: str, label: str = "", trailing_html: str = "") -> None:
        raw_clean = html.unescape(raw_url).strip().rstrip(".,;:")
        if not raw_clean.lower().startswith(("http://", "https://")):
            return
        if not _is_likely_job_url(raw_clean):
            return
        unescaped = _unwrap_alert_url(raw_clean)
        canon = canonicalize_url(unescaped)
        if not canon:
            return
        # Preserve Indeed jk param (canonicalize_url may strip query params depending on rules)
        if "indeed." in unescaped.lower() and "viewjob?jk=" in unescaped.lower():
            canon = unescaped
        # Strip Naukri/Instahyre tracking query params for clean dedup
        if ("naukri.com/" in canon.lower() or "instahyre.com/" in canon.lower()) and "?" in canon:
            canon = canon.split("?", 1)[0]

        clean_lbl = _clean_text(label)
        ats = detect_ats_type(canon)
        location = ""
        yoe_hint = ""
        snippet = ""

        if ats == "naukri" and "job-listings-" in canon.lower():
            title, company, location, yoe_hint = _parse_naukri_slug(canon, label)
            t_co, t_loc, snippet = _parse_trailing_company_location(trailing_html)
            if not company and t_co:
                company = t_co
            if not location and t_loc:
                location = t_loc
        elif ats == "instahyre" and "/job-" in canon.lower():
            s_t, s_co = _parse_instahyre_slug(canon)
            title = (clean_lbl if len(clean_lbl) >= 6 and not clean_lbl.lower().startswith(("view job", "apply", "see")) else "") or subj_title or s_t or "Job Posting (Instahyre)"
            company = subj_co or s_co or "Unknown Company"
            location = subj_loc or ""
        elif ats == "indeed" and "viewjob?jk=" in canon.lower():
            t_guess, c_guess = _guess_title_and_company(canon, label)
            title = t_guess if not t_guess.startswith("Job Posting (") else (subj_title or t_guess)
            company = c_guess if (c_guess and c_guess != "Unknown Company") else (subj_co or "Unknown Company")
            location = subj_loc or ""
            if trailing_html and (company == "Unknown Company" or not location):
                t_co, t_loc, snippet = _parse_trailing_company_location(trailing_html)
                if company == "Unknown Company" and t_co and "<" not in t_co:
                    company = t_co
                if not location and t_loc and "<" not in t_loc:
                    location = t_loc
        else:
            title, company = _guess_title_and_company(canon, label)
            if trailing_html and (not company or company == "Unknown Company" or not location):
                t_co, t_loc, snippet = _parse_trailing_company_location(trailing_html)
                if (not company or company == "Unknown Company") and t_co:
                    company = t_co
                if not location and t_loc:
                    location = t_loc

        if company and _is_invalid_company_name(company):
            company = ""
        if (not company or company == "Unknown Company") and snippet:
            recovered = recover_company_from_alert_context(f"{subject} · {snippet}", canon)
            if recovered:
                company = recovered
        # Prefer rich text anchor over empty logo/thumbnail anchor sharing the same job URL!
        existing = by_url.get(canon)
        is_generic_title = title.startswith("Job Posting (")
        if existing:
            prev_generic = existing["title"].startswith("Job Posting (")
            if prev_generic and not is_generic_title and clean_lbl:
                existing["title"] = title
            if (not existing["company_name"] or existing["company_name"] == "Unknown Company") and company and company != "Unknown Company":
                existing["company_name"] = company
            if not existing.get("location") and location:
                existing["location"] = location
            if not existing.get("snippet") and snippet:
                existing["snippet"] = snippet
            if not existing.get("yoe_hint") and yoe_hint:
                existing["yoe_hint"] = yoe_hint
            return

        by_url[canon] = {
            "url": canon,
            "ats_type": ats,
            "sub_source": _infer_sub_source(canon, ats),
            "title": title,
            "company_name": company or "Unknown Company",
            "location": location,
            "yoe_hint": yoe_hint,
            "comp_hint": _extract_inr_salary(snippet) if ats == "indeed" else "",
            "snippet": snippet,
        }

    anchors = list(ANCHOR_RE.finditer(raw_content))
    for idx, m in enumerate(anchors):
        href, label = m.group(1), m.group(2)
        window = 1600 if "indeed." in href.lower() else 550
        end_pos = m.end() + window
        # Stop trailing snippet at the next distinct job-card link so adjacent cards never bleed together
        for nm in anchors[idx + 1 :]:
            if nm.start() >= end_pos:
                break
            if _is_likely_job_url(html.unescape(nm.group(1))) and _unwrap_alert_url(nm.group(1)) != _unwrap_alert_url(href):
                end_pos = nm.start()
                break
        trailing = raw_content[m.end() : end_pos]
        _consider(href, label, trailing)

    for plain in PLAIN_URL_RE.findall(raw_content):
        _consider(plain, "", "")

    # Filter out LinkedIn/Naukri empty thumbnail links that had zero readable title
    return [
        c for c in by_url.values()
        if (c.get("title") or "").strip() and not str(c.get("title") or "").startswith("Job Posting (")
    ][:100]
