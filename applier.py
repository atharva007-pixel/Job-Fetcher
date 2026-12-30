"""Prepare the daily application batch and its review sheet.

Resume matching activates automatically once `resumes.yaml` + the referenced PDFs
exist; until then the batch is exported with a clear PENDING marker. ATS form
submission is intentionally not enabled here (requires resumes + candidate details).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import yaml

from applications_db import ApplicationQueue
from exporter import export_application_queue

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
RESUMES_CONFIG = ROOT / "resumes.yaml"
CANDIDATE_CONFIG = ROOT / "candidate.yaml"
DAILY_LIMIT = int(__import__("os").getenv("DAILY_APPLICATION_LIMIT", "20"))
WEEKLY_QUEUE_LIMIT = int(__import__("os").getenv("WEEKLY_QUEUE_LIMIT", "120"))


def load_resume_variants(path: Path = RESUMES_CONFIG) -> list[dict[str, Any]]:
    """Return configured resume variants, validating referenced PDF files exist."""
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    variants = data.get("resumes") or []
    ready: list[dict[str, Any]] = []
    for item in variants:
        file_name = str(item.get("file") or "")
        pdf = (ROOT / file_name) if not Path(file_name).is_absolute() else Path(file_name)
        if not pdf.exists():
            logger.warning("resume PDF missing, skipping variant: %s", pdf)
            continue
        ready.append({**item, "path": str(pdf)})
    return ready


def candidate_ready(path: Path = CANDIDATE_CONFIG) -> bool:
    if not path.exists():
        return False
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    required = ("full_name", "email", "phone")
    missing = [k for k in required if not str(data.get(k) or "").strip()]
    if missing:
        logger.warning("candidate.yaml incomplete (missing %s); ATS auto-fill stays disabled", ", ".join(missing))
        return False
    return True


def select_resume(row: dict[str, Any], variants: list[dict[str, Any]]) -> str:
    """Pick the best resume variant by keyword overlap with the role + detected stack."""
    if not variants:
        return "PENDING (add resumes.yaml + PDFs)"
    text = " ".join(
        str(row.get(k) or "")
        for k in ("title", "tech_stack", "resume_fit_reason", "role_category")
    ).lower()
    tech = row.get("tech_stack") or []
    if isinstance(tech, str):
        tech = [tech]
    text += " " + " ".join(str(t).lower() for t in tech)

    best_name, best_hits = variants[0]["name"], -1
    for variant in variants:
        keywords = [str(k).lower() for k in (variant.get("keywords") or [])]
        hits = sum(1 for kw in keywords if kw and re.search(r"(?<![a-z])" + re.escape(kw) + r"(?![a-z])", text))
        bonus = 2 if variant.get("family") and variant["family"].lower() in text else 0
        total = hits + bonus
        if total > best_hits:
            best_hits, best_name = total, variant["name"]
    return str(variants[0].get("file") if best_hits <= 0 else next(
        v["file"] for v in variants if v["name"] == best_name
    ))


def prepare_daily_batch(
    queue: ApplicationQueue | None = None,
    limit: int = DAILY_LIMIT,
    output_dir: Path = ROOT,
) -> dict[str, Any]:
    """Assign resume variants (when available) and export the review sheet."""
    queue = queue or ApplicationQueue()
    variants = load_resume_variants()
    ready = bool(variants) and candidate_ready()
    batch = queue.get_batch(limit=limit, status="queued")

    for row in batch:
        chosen = select_resume(row, variants)
        note = None if ready else "Awaiting resumes.yaml + PDFs and candidate.yaml before ATS submission"
        queue.update_status(
            row["job_id"],
            "queued",
            selected_resume=chosen,
            notes=note,
        )
        row["selected_resume"] = chosen
        row["notes"] = note

    path = export_application_queue(batch, output_dir / "applications_report.xlsx")
    logger.info(
        "Prepared daily batch: %d rows | resume+candidate ready=%s | %s",
        len(batch), ready, path,
    )
    return {"rows": batch, "ready": ready, "path": path, "variants": len(variants)}
