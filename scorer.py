"""LM Studio structured-output scoring personalized for Abhigyaan Singh, with offline fallback.

Candidate ground truth:
  B.Tech IT (Manipal Institute of Technology, 2027), CGPA 8.18/10.
  Target: Fresher / New Grad / Junior / Associate / SDE-1 / Paid SWE-AI Internship.
  Projects: Teleported (React/Node/Express/MongoDB/JWT/Vercel),
            Enterprise RAG Knowledge Assistant (FastAPI/LangChain/Gemini/ChromaDB/RBAC),
            Hisaab (Flutter/Dart/SQLite/SMS parsing),
            Vodafone Idea IT Intern (~6M Impala SQL telecom records, churn/cohort analytics).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any

import httpx
from openai import AsyncOpenAI

from filters import FRESHER_BOOST_RE, is_fresher_title
from models import UnifiedJob

logger = logging.getLogger(__name__)

DEFAULT_LM_STUDIO_URL = "http://localhost:1234/v1"
DEFAULT_LM_STUDIO_MODEL = "qwen2.5-3b"
DESCRIPTION_LIMIT = 2200
LLM_CONCURRENCY = 5

# Compact, strict JSON Schema for a 3B local model (guided decoding).
JOB_SCORE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "is_relevant_swe_or_ai": {"type": "boolean"},
        "role_category": {"type": "string"},
        "tech_stack": {"type": "array", "items": {"type": "string"}},
        "experience_required": {"type": "string"},
        "match_score": {"type": "integer"},
        "one_line_summary": {"type": "string"},
        "resume_fit_reason": {"type": "string"},
    },
    "required": [
        "is_relevant_swe_or_ai",
        "role_category",
        "tech_stack",
        "experience_required",
        "match_score",
        "one_line_summary",
        "resume_fit_reason",
    ],
    "additionalProperties": False,
}

CANDIDATE_PROFILE = (
    "Candidate: Abhigyaan Singh, B.Tech IT Manipal Institute of Technology 2027 (CGPA 8.18/10), "
    "seeking Fresher/New Grad/Junior/Associate/SDE-1/Paid SWE or AI Internship. "
    "Skills: Python, C/C++, Java, SQL, JavaScript, React.js, Node.js, Express.js, FastAPI, "
    "Flutter, Dart, REST APIs, MySQL, MongoDB, Impala SQL, SQLite, ChromaDB, LLMs, RAG, "
    "LangChain, Gemini API, Git/GitHub, CI/CD. "
    "Projects: (1) Enterprise RAG Knowledge Assistant (FastAPI, LangChain, Gemini API, "
    "ChromaDB, RBAC, PDF/DOCX/TXT QA); (2) Teleported full-stack travel platform "
    "(React, Node/Express, MongoDB Atlas, JWT, serverless Vercel, 41/41 integration tests); "
    "(3) Hisaab Flutter/Dart Android expense tracker with SQLite and SMS parsing; "
    "(4) Vodafone Idea IT Intern processing ~6M telecom records with Impala SQL for "
    "churn/cohort analytics."
)

SYSTEM_PROMPT = (
    "You are a strict technical recruiter scoring job postings ONLY for " + CANDIDATE_PROFILE + "\n"
    "Rules: (1) CRITICAL: if the description requires 2+ years of full-time professional "
    "experience, set match_score below 40 even if the title is not Senior. "
    "(2) Score 80-100 ONLY for entry-level/fresher/intern roles matching Python/FastAPI/"
    "GenAI/RAG, Full-Stack JS (React/Node), Backend/SQL data engineering, or Flutter. "
    "(3) Score 55-79 for other entry-level SWE/AI roles with partial stack overlap. "
    "(4) resume_fit_reason must be ONE sentence mapping the role to a specific project or "
    "skill above. Keep role_category short; one_line_summary under 140 characters. "
    "Return only the requested JSON object."
)

_ROLE_CATEGORIES = (
    (r"\b(ml research|research scientist|applied scientist|research engineer)\b", "ML Research"),
    (r"\b(ai|ml|ai/ml|machine learning|llm|rag|genai|mlops|nlp)\b", "AI/ML Engineer"),
    (r"\b(full[- ]?stack|frontend|front-end|web|react|node)\b", "Full-Stack"),
    (r"\b(flutter|dart|mobile|android|ios)\b", "Mobile Engineer"),
    (r"\b(data engineer|data analyst|analytics|sql|database)\b", "Data/Backend Engineer"),
    (r"\b(backend|back-end|distributed|systems|platform|infrastructure|devops|sre)\b", "Backend/Infra"),
)

# Candidate skill groups mapped to specific resume projects for fit explanations.
_SKILL_GROUPS: dict[str, tuple[tuple[str, ...], str]] = {
    "rag_genai": (
        ("fastapi", "langchain", "rag", "retrieval-augmented", "chromadb", "gemini",
         "llm", "genai", "generative ai", "embeddings", "vector database", "agentic", "prompt"),
        "Enterprise RAG Knowledge Assistant (FastAPI/LangChain/Gemini API/ChromaDB/RBAC)",
    ),
    "fullstack_js": (
        ("react", "node.js", "nodejs", "node", "express", "mongodb", "jwt",
         "javascript", "typescript", "next.js", "vercel", "rest api", "restful"),
        "Teleported full-stack platform (React/Node/Express/MongoDB/JWT/Vercel)",
    ),
    "backend_sql": (
        ("python", "sql", "impala", "mysql", "sqlite", "pl/sql", "java", "c++",
         "data processing", "cohort", "churn", "etl", "django", "flask", "backend"),
        "Vodafone Idea 6M-record Impala SQL churn/cohort analytics internship",
    ),
    "mobile": (
        ("flutter", "dart", "android", "mobile app", "sms parsing"),
        "Hisaab Flutter/Dart Android expense tracker with SQLite",
    ),
    "devops": (
        ("git", "github", "ci/cd", "docker", "aws", "cloud", "linux", "kubernetes"),
        "Git/GitHub and CI/CD workflows from deployed projects",
    ),
}

_TECH_KEYWORDS = (
    "Python", "C++", "Java", "SQL", "Impala", "MySQL", "SQLite", "MongoDB", "ChromaDB",
    "JavaScript", "TypeScript", "React", "Node.js", "Express.js", "FastAPI", "REST APIs",
    "Flutter", "Dart", "LangChain", "RAG", "Gemini API", "LLM", "GenAI", "Git", "CI/CD",
    "JWT", "Docker", "AWS", "PostgreSQL", "Spark", "FastEmbed", "Vercel", "RBAC",
)

_WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
_EXPERIENCE_YEARS_RE = re.compile(
    r"\b((?:[0-9]+\s*\+|[0-9]+\s*(?:-|–|to)\s*[0-9]+|[0-9]+|"
    r"[a-z]+\s*\+|[a-z]+\s*(?:-|–|to)\s*[a-z]+|[a-z]+)\s*years?)\s+"
    r"(?:of\s+)?(?:full[- ]?time\s+)?"
    r"(?:professional\s+|relevant\s+|industry\s+|hands[- ]?on\s+|work\s+)?experience",
    re.IGNORECASE,
)


def _parse_min_years(phrase: str) -> int | None:
    raw = phrase.lower()
    parts = re.findall(r"[0-9]+|[a-z]+", raw.split("years")[0])
    values = [_WORD_NUMBERS.get(p, None) or (int(p) if p.isdigit() else None) for p in parts]
    values = [v for v in values if v is not None]
    return values[0] if values else None


_UP_TO_YEARS_RE = re.compile(
    r"\b(?:up\s+to|at\s+most|less\s+than|no\s+more\s+than|maximum\s+of|max\.?)\s+"
    r"(?:[0-9]+|[a-z]+)\s*\+?\s*years?\b",
    re.IGNORECASE,
)


def _has_heavy_experience_requirement(job: UnifiedJob) -> tuple[bool, int | None]:
    """Detect 2+ years MINIMUM experience (ignoring 'up to two years' / 0-2 / 1-2 ranges)."""
    description = job.description_snippet or ""
    for match in _EXPERIENCE_YEARS_RE.finditer(description):
        prefix = description[max(0, match.start() - 45): match.start()]
        if _UP_TO_YEARS_RE.search(prefix + match.group(0)):
            continue
        years = _parse_min_years(match.group(1))
        if years is not None and years >= 2:
            return True, years
    return False, None


def detect_experience_required(job: UnifiedJob) -> str:
    heavy, years = _has_heavy_experience_requirement(job)
    if heavy:
        return f"{years}+ yrs (Overqualified)"
    lower = (job.description_snippet or "").lower()
    if re.search(r"\b1\s*[-–]\s*2\s*years?\b|\b1\+?\s*year\b", lower):
        return "1-2 yrs / Junior"
    if is_fresher_title(job) or re.search(
        r"\b(?:freshers?\s+welcome|no\s+(?:prior\s+)?experience\s+required|"
        r"0\s*[-–]\s*1\s*years?|0\s*[-–]\s*2\s*years?|entry[- ]level)\b",
        lower,
    ):
        return "0-1 yrs / Fresher"
    return "0-2 yrs / Unspecified"


def _resume_fit_from_groups(groups: list[str]) -> str:
    if not groups:
        return (
            "Entry-level SWE/AI role aligned with B.Tech IT (CGPA 8.18) and "
            "Python/React/SQL fundamentals."
        )
    projects = "; ".join(_SKILL_GROUPS[g][1] for g in groups[:2])
    return f"Maps directly to {projects}."


def _policy_fields(job: UnifiedJob) -> dict[str, Any]:
    return {
        "work_mode": job.work_mode or "Onsite",
        "region_bucket": job.region_bucket or "",
        "compensation_status": job.compensation_status or (
            "Paid (Salary Listed)" if (job.salary_min or job.salary_max) else "Paid (Unspecified)"
        ),
    }


def deterministic_score(job: UnifiedJob) -> dict[str, Any]:
    """Offline keyword-based score strictly against Abhigyaan Singh's resume."""
    title = job.title or ""
    text = f"{title} {(job.description_snippet or '')[:3000]}"
    lower = text.lower()
    title_lower = title.lower()

    junior_boost = bool(FRESHER_BOOST_RE.search(title_lower))
    heavy_exp, years = _has_heavy_experience_requirement(job)

    matched_groups: list[str] = []
    for group, (keywords, _) in _SKILL_GROUPS.items():
        if any(re.search(r"(?<![a-z])" + re.escape(kw) + r"(?![a-z])", lower) for kw in keywords):
            matched_groups.append(group)
    hits = [
        tech for tech in _TECH_KEYWORDS
        if re.search(r"(?<![a-z])" + re.escape(tech.lower()) + r"(?![a-z])", lower)
    ]

    score = 52
    if junior_boost:
        score += 15
    score += min(len(matched_groups) * 9, 27)
    score += min(len(hits) * 2, 14)
    if job.work_mode == "Remote":
        score += 5
    if job.salary_min or job.salary_max:
        score += 3

    # Strong, genuinely entry-level stack alignment lands in the 80-100 band.
    if junior_boost and not heavy_exp and (len(matched_groups) >= 2 or len(hits) >= 6):
        score += 8
    elif not junior_boost and not heavy_exp and len(matched_groups) >= 3:
        score += 5

    if heavy_exp:
        # Strict requirement: descriptions needing 2+ years full-time score < 40.
        score = min(score, 35)
    score = max(10 if heavy_exp else 45, min(score, 100))

    role_category = next(
        (label for pattern, label in _ROLE_CATEGORIES if re.search(pattern, title_lower)),
        "Software Engineer",
    )
    fit_reason = _resume_fit_from_groups(matched_groups)
    return {
        **_policy_fields(job),
        "is_relevant_swe_or_ai": True,
        "role_category": role_category,
        "tech_stack": hits[:8],
        "experience_required": detect_experience_required(job),
        "match_score": score,
        "one_line_summary": f"{job.title} at {job.company} ({role_category}, {job.location})"[:140],
        "resume_fit_reason": fit_reason,
        "scored_by": "fallback",
    }


async def lm_studio_is_reachable(base_url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            response = await client.get(base_url.rstrip("/") + "/models")
            return response.status_code == 200
    except Exception as exc:
        logger.debug("LM Studio probe failed: %s", exc)
        return False


def _parse_llm_json(content: str) -> dict[str, Any] | None:
    text = (content or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    if any(key not in data for key in JOB_SCORE_SCHEMA["required"]):
        return None
    return data


def _normalize_llm_result(parsed: dict[str, Any], job: UnifiedJob) -> dict[str, Any]:
    try:
        score = int(parsed["match_score"])
    except (TypeError, ValueError):
        score = 0
    tech = parsed["tech_stack"]
    if not isinstance(tech, list):
        tech = []
    heavy, years = _has_heavy_experience_requirement(job)
    if heavy:
        score = min(score, 35)  # Enforce the <40 penalty even if the LLM ignores it.
    score = max(0, min(score, 100))
    fit_reason = str(parsed["resume_fit_reason"] or "").strip()[:220]
    if not fit_reason:
        fit_reason = _resume_fit_from_groups([])
    return {
        **_policy_fields(job),
        "is_relevant_swe_or_ai": bool(parsed["is_relevant_swe_or_ai"]),
        "role_category": str(parsed["role_category"])[:60],
        "tech_stack": [str(t)[:40] for t in tech if str(t).strip()][:10],
        "experience_required": (
            f"{years}+ yrs (Overqualified)" if heavy
            else str(parsed["experience_required"] or detect_experience_required(job))[:60]
        ),
        "match_score": score,
        "one_line_summary": str(parsed["one_line_summary"])[:180],
        "resume_fit_reason": fit_reason,
        "scored_by": "lm_studio",
    }


async def _score_with_llm(
    client: AsyncOpenAI, model: str, job: UnifiedJob
) -> dict[str, Any] | None:
    snippet = (job.description_snippet or "")[:DESCRIPTION_LIMIT]
    user_prompt = (
        f"Title: {job.title}\nCompany: {job.company}\nLocation: {job.location}\n"
        f"Work Mode: {job.work_mode}\nRegion Bucket: {job.region_bucket}\n"
        f"Compensation: {job.compensation_status} ({job.salary_min or 'N/A'} - "
        f"{job.salary_max or 'N/A'} {job.currency or ''})\n"
        f"Description:\n{snippet}"
    )
    response = await client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "job_score", "strict": True, "schema": JOB_SCORE_SCHEMA},
        },
        temperature=0.1,
        max_tokens=320,
    )
    content = response.choices[0].message.content if response.choices else None
    parsed = _parse_llm_json(content or "")
    return _normalize_llm_result(parsed, job) if parsed else None


async def score_jobs(jobs: list[UnifiedJob]) -> list[dict[str, Any]]:
    """Score all jobs with LM Studio when available, otherwise deterministic fallback."""
    if not jobs:
        return []

    base_url = os.getenv("LM_STUDIO_URL", DEFAULT_LM_STUDIO_URL).strip() or DEFAULT_LM_STUDIO_URL
    model = os.getenv("LM_STUDIO_MODEL", DEFAULT_LM_STUDIO_MODEL).strip() or DEFAULT_LM_STUDIO_MODEL
    reachable = await lm_studio_is_reachable(base_url)
    if not reachable:
        logger.info("LM Studio unreachable at %s; using deterministic resume-match fallback", base_url)
        return [deterministic_score(job) for job in jobs]

    logger.info("LM Studio reachable at %s (model=%s); scoring %d jobs", base_url, model, len(jobs))
    client = AsyncOpenAI(base_url=base_url, api_key="lm-studio", timeout=20.0, max_retries=0)
    sem = asyncio.Semaphore(LLM_CONCURRENCY)
    consecutive_failures = 0

    async def one(job: UnifiedJob) -> dict[str, Any]:
        nonlocal consecutive_failures
        if consecutive_failures >= 5:
            return deterministic_score(job)
        async with sem:
            try:
                result = await _score_with_llm(client, model, job)
                if result:
                    consecutive_failures = 0
                    return result
                consecutive_failures += 1
            except Exception as exc:
                consecutive_failures += 1
                logger.debug("LM Studio scoring failed for %s: %s", job.title[:50], exc)
        return deterministic_score(job)

    try:
        results = await asyncio.gather(*(one(job) for job in jobs))
        llm_count = sum(1 for r in results if r["scored_by"] == "lm_studio")
        logger.info("Scoring complete: %d LM Studio / %d fallback", llm_count, len(results) - llm_count)
        return list(results)
    finally:
        await client.close()
