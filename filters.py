"""Stage 1 deterministic pre-filters personalized for Abhigyaan Singh (2027 B.Tech IT fresher).

All gates run BEFORE any LLM call to save tokens:
  1. Freshness (7 days)
  2. Paid-only gate
  3. Fresher-only seniority gate (hard exclusions + junior boosts)
  4. SWE/AI title relevance + non-engineering noise removal
  5. Strict geographic & work-mode policy:
       - India: Remote, Hybrid, or Onsite all allowed
       - Outside India: ONLY 100% Remote allowing Global/APAC/India (no region-only restrictions)
"""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta

from models import UnifiedJob

logger = logging.getLogger(__name__)

# Wider India window yields enough qualified openings for daily applications,
# while keeping the strict fresher / paid / geo gates intact.
MAX_AGE_DAYS = int(os.getenv("FRESHNESS_DAYS", "30"))
GLOBAL_MAX_AGE_DAYS = int(os.getenv("GLOBAL_FRESHNESS_DAYS", "21"))
INDIA_REGION = "India (Onsite/Hybrid/Remote)"
GLOBAL_REGION = "Global Remote"

_SWE_ROLES = (
    r"software|backend|back-end|frontend|front-end|full[- ]?stack|systems|distributed|"
    r"platform|infrastructure|devops|sre|site reliability|cloud|mobile|ios|android|web|"
    r"compiler|embedded|security|data engineer|python developer|javascript developer"
)
_AI_ROLES = (
    r"ai|artificial intelligence|machine learning|ml|deep learning|llm|generative ai|"
    r"genai|nlp|computer vision|mlops|ai infrastructure|research"
)
_JUNIOR_QUALIFIERS = (
    r"fresher|graduate|new grad|entry[- ]?level|junior|jr\.?|associate|sde[- ]?1|"
    r"engineer i\b|intern|trainee|2026|2027"
)

TITLE_INCLUSION_RE = re.compile(
    rf"\b(?:{_SWE_ROLES})\s+(?:engineer|developer|sde|intern)\b"
    rf"|\b(?:engineer|developer|sde)\s*,?\s*(?:{_SWE_ROLES})\b"
    rf"|\b(?:{_AI_ROLES})\s+(?:engineer|scientist|developer|sde|intern)\b"
    rf"|\b(?:engineer|scientist|developer|sde)\s*,?\s*(?:{_AI_ROLES})\b"
    rf"|\b(?:{_JUNIOR_QUALIFIERS})\s+(?:engineer|developer|scientist|sde|programmer)\b"
    rf"|\b(?:{_JUNIOR_QUALIFIERS})\b.*?\b(?:engineer|developer|sde|programmer|scientist|"
    rf"full[- ]?stack|backend|front[- ]?end|software)\b"
    rf"|\b(?:engineer|developer|sde)\s*,?\s*(?:{_JUNIOR_QUALIFIERS})\b"
    rf"|\b(?:swe|software|ai|ml|machine learning|backend|full[- ]?stack|frontend|data)\s+"
    rf"(?:engineering\s+)?intern(?:ship)?\b"
    rf"|\bintern(?:ship)?\b.*?\b(?:{_SWE_ROLES}|{_AI_ROLES}|swe|python|javascript|react|engineer|developer)\b"
    rf"|\b(?:ai|ml|software|backend|frontend|data|full[- ]?stack)\s+(?:[\w-]+\s+){{0,2}}"
    rf"(?:engineer|developer|intern)\b"
    rf"|\b(?:applied|research)\s+scientist\b",
    re.IGNORECASE,
)

# Required: exclude anything mentioning senior/staff/lead/.../level codes/3+ or 5+ years.
# Also exclude mid-level/intermediate and 2+ YOE/years in titles (never fresher roles).
SENIORITY_EXCLUSION_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:senior|sr\.?|staff|principal|lead|manager|director|vp|"
    r"head\s+of|architect|mid[- ]?level|intermediate|iii|iv|l[4-7])(?:$|[^a-z0-9])",
    re.IGNORECASE,
)
_YOE_IN_TITLE_RE = re.compile(
    r"\b(\d+)\s*(?:\+|[-–]\s*\d+)?\s*\)?\s*(?:years?|yrs?|yoe)\b",
    re.IGNORECASE,
)
# Description-level seniority hint (e.g. a mislabeled "Offshore" posting seeking a Senior engineer).
DESC_SENIOR_HINT_RE = re.compile(
    r"\b(?:we\s+are\s+seeking|hiring|looking\s+for)\s+(?:a|an)?\s*"
    r"(?:highly\s+(?:skilled|experienced)\s+)?(?:senior|staff|principal|lead)\s+"
    r"(?:full[- ]?stack|software|backend|frontend|data|ai|ml|engineer|developer)\b",
    re.IGNORECASE,
)

FRESHER_BOOST_RE = re.compile(rf"\b(?:{_JUNIOR_QUALIFIERS})\b", re.IGNORECASE)

TITLE_NOISE_RE = re.compile(
    r"\b(?:sales|account executive|recruiter|hr|marketing|customer support|"
    r"data entry|ai trainer|data annotator|prompt writer|mechanical|civil|electrical|"
    r"product manager|business analyst|recruiting)\b",
    re.IGNORECASE,
)

UNPAID_RE = re.compile(
    r"\b(?:unpaid|volunteer(?:ing|s)?|no compensation|non[- ]?paid|equity[- ]only|"
    r"academic credit only|college credit only|course credit only|for credit only|"
    r"commission[- ]only|no stipend|stipend only|without pay|no salary)\b",
    re.IGNORECASE,
)

INDIA_LOC_RE = re.compile(
    r"\b(?:india|bengaluru|bangalore|hyderabad|pune|gurgaon|gurugram|noida|"
    r"delhi(?:\s+ncr)?|new delhi|mumbai|chennai|kolkata|ahmedabad|jaipur|kochi|"
    r"coimbatore|indore|chandigarh|mohali|karnataka|maharashtra|telangana|"
    r"tamil nadu|haryana|uttar pradesh|gujarat|west bengal|andhra pradesh|kerala)\b"
    r"|,\s*IN\b",
    re.IGNORECASE,
)

NON_INDIA_COUNTRY_RE = re.compile(
    r"\b(?:usa|u\.s\.a?|united states|uk|u\.k\.|united kingdom|europe|eu|"
    r"germany|deutschland|france|netherlands|switzerland|sweden|canada|"
    r"australia|singapore|japan|brazil|latin america|latam|israel|poland|"
    r"spain|italy|ireland|indonesia|philippines|greece|mexico)\b",
    re.IGNORECASE,
)

RESTRICTED_LOCATION_RE = re.compile(
    r"\b(?:us|usa|u\.s\.a?|united states|uk|u\.k\.|united kingdom|eu|europe|"
    r"latam|latin america|canada|germany|france|netherlands|switzerland|sweden|"
    r"australia|singapore|japan|brazil|israel|poland|spain|italy|ireland)\s*"
    r"(?:only|-only|based\s+only|residents?\s+only|citizens?\s+only)\b"
    r"|\b(?:us|uk|eu|latam)\s+only\b",
    re.IGNORECASE,
)

CLEARANCE_OR_CITIZENSHIP_RE = re.compile(
    r"\b(?:security\s+clearance|clearance\s+required|us\s+citizenship\s+(?:is\s+)?required|"
    r"must\s+be\s+a\s+us\s+citizen|must\s+be\s+(?:based|located)\s+in\s+(?:the\s+)?"
    r"(?:us|u\.s\.|usa|united states|uk|europe|eu|canada)|"
    r"authorized\s+to\s+work\s+in\s+(?:the\s+)?(?:us|u\.s\.|usa|united states|uk)|"
    r"not\s+(?:available|open)\s+(?:to|for)\s+(?:india|indian|apac))\b",
    re.IGNORECASE,
)

GLOBAL_REMOTE_RE = re.compile(
    r"\b(?:worldwide|global|anywhere|apac|asia[- ]pacific|"
    r"remote\s*-\s*india|india\s+remote|"
    r"remote\s*\([^)]*(?:india|apac|worldwide|global)[^)]*\))",
    re.IGNORECASE,
)

# Specific non-India countries/regions/cities. Outside India, a listing is ONLY
# admissible when it explicitly allows worldwide/global/anywhere/APAC/India remote
# AND does not name any of these restricted geographies.
FOREIGN_GEO_RE = re.compile(
    r"\b(?:usa|u\.s\.a?|us|united states|uk|u\.k\.|united kingdom|great britain|"
    r"canada|europe|eu|emea|latam|latin america|brazil|poland|israel|"
    r"germany|deutschland|france|netherlands|switzerland|zürich|zurich|"
    r"sweden|norway|denmark|finland|australia|new zealand|singapore|"
    r"japan|south korea|china|hong kong|indonesia|philippines|greece|"
    r"spain|italy|ireland|mexico|argentina|colombia|chile|costa rica|peru|"
    r"africa|middle east|california|san francisco|new york|texas|seattle|boston|"
    r"toronto|vancouver|london|berlin|paris|amsterdam|dublin|warsaw|tel aviv|sydney)\b",
    re.IGNORECASE,
)

# Only bare "Remote" (optionally qualified as 100% / anywhere / global / worldwide)
# counts as globally admissible. "Remote - <specific place>" must be rejected.
UNQUALIFIED_REMOTE_RE = re.compile(
    r"^\s*(?:100%\s*)?remote(?:\s*[-–]\s*(?:anywhere|global|worldwide))?\s*$",
    re.IGNORECASE,
)

EXPLICIT_ONSITE_DESC_RE = re.compile(
    r"work\s+mode\s*:\s*(?:on[- ]?site|in[- ]?office)|\b(?:on[- ]?site|in[- ]?office)\s+"
    r"(?:work|role|position|schedule|only)\b",
    re.IGNORECASE,
)
EXPLICIT_HYBRID_DESC_RE = re.compile(
    r"work\s+mode\s*:\s*hybrid|\bhybrid\s+(?:work|role|position|schedule)\b",
    re.IGNORECASE,
)


def is_fresh(
    posted_at: datetime | None, now: datetime | None = None, max_age_days: int = MAX_AGE_DAYS
) -> bool:
    """Unknown publish dates are kept; known dates older than max_age_days are dropped."""
    if posted_at is None:
        return True
    reference = now or datetime.utcnow()
    return posted_at >= reference - timedelta(days=max_age_days) and posted_at <= reference + timedelta(days=1)


def paid_allowed(job: UnifiedJob) -> bool:
    text = f"{job.title} {(job.description_snippet or '')[:2000]}"
    return not UNPAID_RE.search(text)


def seniority_allowed(job: UnifiedJob) -> bool:
    title = job.title or ""
    if SENIORITY_EXCLUSION_RE.search(title):
        return False
    match = _YOE_IN_TITLE_RE.search(title)
    if match and int(match.group(1)) >= 2:
        return False
    return not DESC_SENIOR_HINT_RE.search((job.description_snippet or "")[:700])


def title_allowed(job: UnifiedJob) -> bool:
    title = job.title or ""
    return bool(TITLE_INCLUSION_RE.search(title)) and not TITLE_NOISE_RE.search(title)


def is_fresher_title(job: UnifiedJob) -> bool:
    return bool(FRESHER_BOOST_RE.search(job.title or ""))


def classify_work_mode(job: UnifiedJob) -> str:
    loc = f"{job.location} {job.remote_scope or ''}"
    low = loc.lower()
    desc = (job.description_snippet or "")[:900]
    if EXPLICIT_ONSITE_DESC_RE.search(desc) or re.search(
        r"\b(?:on[- ]?site|in[- ]?office|on premises)\b", low
    ):
        return "Onsite"
    if EXPLICIT_HYBRID_DESC_RE.search(desc) or re.search(r"\bhybrid\b", low):
        return "Hybrid"
    if job.is_remote or "remote" in low:
        return "Remote"
    return "Onsite"


def location_allowed(job: UnifiedJob) -> tuple[bool, str, str]:
    """Return (allowed, region_bucket, work_mode) under the strict India/Global-Remote policy."""
    work_mode = classify_work_mode(job)
    loc = f"{job.location} {job.remote_scope or ''}"
    desc = (job.description_snippet or "")[:1500]

    if RESTRICTED_LOCATION_RE.search(loc) or CLEARANCE_OR_CITIZENSHIP_RE.search(desc):
        return False, "", work_mode

    is_india = bool(INDIA_LOC_RE.search(job.location or "")) or job.source.startswith("adzuna_in")
    if is_india:
        return True, INDIA_REGION, work_mode

    # Outside India: 100% Remote AND explicitly worldwide/global/anywhere/APAC/India remote,
    # with no foreign country/region-only restriction in the location field.
    if work_mode != "Remote":
        return False, "", work_mode
    if FOREIGN_GEO_RE.search(job.location or ""):
        return False, "", work_mode
    if GLOBAL_REMOTE_RE.search(job.location or ""):
        return True, GLOBAL_REGION, work_mode
    if UNQUALIFIED_REMOTE_RE.match(job.location or "") and not FOREIGN_GEO_RE.search(desc):
        # Unqualified "Remote" (e.g. jobicy/remotive) with no region-only restriction.
        return True, GLOBAL_REGION, work_mode
    return False, "", work_mode


def annotate_job(job: UnifiedJob) -> None:
    """Set deterministic policy fields on a job that passed all Stage 1 gates."""
    _, region_bucket, work_mode = location_allowed(job)
    job.work_mode = work_mode
    job.region_bucket = region_bucket
    job.compensation_status = (
        "Paid (Salary Listed)" if (job.salary_min or job.salary_max) else "Paid (Unspecified)"
    )


def apply_content_gates(jobs: list[UnifiedJob]) -> list[UnifiedJob]:
    """Re-run description-dependent gates after Greenhouse hydration, before LLM scoring."""
    stats = {"checked": len(jobs), "unpaid": 0, "geo": 0}
    passed: list[UnifiedJob] = []
    for job in jobs:
        if not paid_allowed(job):
            stats["unpaid"] += 1
            continue
        allowed, _, _ = location_allowed(job)
        if not allowed:
            stats["geo"] += 1
            continue
        annotate_job(job)
        passed.append(job)
    logger.info("Stage 1 content gates (post-hydration): %s -> %d kept", stats, len(passed))
    return passed


def filter_jobs(
    jobs: list[UnifiedJob], max_age_days: int | None = None
) -> list[UnifiedJob]:
    """Apply all deterministic gates and return surviving personalized jobs."""
    now = datetime.utcnow()
    stats = {
        "total": len(jobs),
        "stale": 0,
        "unpaid": 0,
        "seniority": 0,
        "noise": 0,
        "title_missed": 0,
        "geo": 0,
    }
    passed: list[UnifiedJob] = []
    for job in jobs:
        allowed, region_bucket, _ = location_allowed(job)
        max_age = max_age_days if max_age_days is not None else (
            MAX_AGE_DAYS if region_bucket == INDIA_REGION else GLOBAL_MAX_AGE_DAYS
        )
        if not is_fresh(job.posted_at, now, max_age):
            stats["stale"] += 1
            continue
        if not paid_allowed(job):
            stats["unpaid"] += 1
            continue
        if not seniority_allowed(job):
            stats["seniority"] += 1
            continue
        if TITLE_NOISE_RE.search(job.title or ""):
            stats["noise"] += 1
            continue
        if not TITLE_INCLUSION_RE.search(job.title or ""):
            stats["title_missed"] += 1
            continue
        if not allowed:
            stats["geo"] += 1
            continue
        annotate_job(job)
        passed.append(job)
    logger.info("Stage 1 personalization filter: %s -> %d kept", stats, len(passed))
    return passed
