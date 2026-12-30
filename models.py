"""Unified job schema with deterministic SHA-256 deduplication fingerprint."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, HttpUrl, model_validator

_CORPORATE_SUFFIXES = re.compile(
    r"\b(?:inc\.?|incorporated|ltd\.?|limited|llc|l\.l\.c\.?|corp\.?|corporation|"
    r"gmbh|co\.?|company|plc|s\.?a\.?|b\.?v\.?|pty)\b",
    flags=re.IGNORECASE,
)
_NON_ALNUM = re.compile(r"[^a-z0-9\s]+")
_WHITESPACE = re.compile(r"\s+")


def normalize_text(value: str) -> str:
    """Lowercase, strip corporate suffixes/punctuation, and collapse whitespace."""
    text = (value or "").lower()
    text = _CORPORATE_SUFFIXES.sub(" ", text)
    text = _NON_ALNUM.sub(" ", text)
    return _WHITESPACE.sub(" ", text).strip()


def normalize_location(value: str) -> str:
    """Keep the primary location only (feeds often list 'NYC; SF | Remote')."""
    primary = re.split(r"[;|/]", value or "", maxsplit=1)[0]
    return _WHITESPACE.sub(" ", primary).strip().lower()


def compute_job_id(company: str, title: str, location: str) -> str:
    """SHA-256 fingerprint of normalized company + title + primary location."""
    fingerprint = (
        f"{normalize_text(company)}|{normalize_text(title)}|{normalize_location(location)}"
    )
    return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()


class UnifiedJob(BaseModel):
    job_id: str = ""  # SHA-256 fingerprint, computed automatically
    source: str  # e.g. "himalayas", "adzuna_us", "greenhouse_anthropic"
    title: str
    company: str
    location: str
    is_remote: bool = False
    remote_scope: Optional[str] = None
    url: HttpUrl
    posted_at: Optional[datetime] = None
    salary_min: Optional[float] = None
    salary_max: Optional[float] = None
    currency: Optional[str] = None
    description_snippet: str = ""
    # Deterministic Stage 1 policy annotations
    work_mode: Optional[str] = None  # "Remote" | "Hybrid" | "Onsite"
    region_bucket: Optional[str] = None  # "India (Onsite/Hybrid/Remote)" | "Global Remote"
    compensation_status: Optional[str] = None  # "Paid (Salary Listed)" | "Paid (Unspecified)"
    # Enriched by LLM (or deterministic fallback) against Abhigyaan Singh's resume
    is_relevant_swe_or_ai: Optional[bool] = None
    role_category: Optional[str] = None
    seniority: Optional[str] = None
    tech_stack: List[str] = Field(default_factory=list)
    experience_required: Optional[str] = None
    match_score: int = 0
    one_line_summary: Optional[str] = None
    resume_fit_reason: Optional[str] = None
    visa_sponsorship: Optional[str] = None
    salary_normalized_usd: Optional[str] = None
    scored_by: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def assign_job_id(cls, data: object) -> object:
        if isinstance(data, dict) and not data.get("job_id"):
            data = dict(data)
            data["job_id"] = compute_job_id(
                str(data.get("company") or ""),
                str(data.get("title") or ""),
                str(data.get("location") or ""),
            )
        return data
