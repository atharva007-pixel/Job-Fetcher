"""Personalized SWE & AI Job Fetcher Agent for Abhigyaan Singh (2027 Fresher).

Orchestrates Tier 1 / 2 / 3 connectors concurrently, applies deterministic
personalization gates, deduplicates via SQLite, enriches with LM Studio (or
deterministic fallback), exports formatted Excel reports, and prepares the
daily application review queue. ATS form submission stays disabled until
resumes + candidate details are supplied.
"""

from __future__ import annotations

import argparse
import asyncio
import configparser
import logging
import os
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from applications_db import ApplicationQueue
from applier import DAILY_LIMIT, WEEKLY_QUEUE_LIMIT, prepare_daily_batch
from ats_applier import run_daily_submissions
from connectors import tier1, tier2_optional, tier3_ats
from db import JobDatabase, canonical_url
from exporter import export_reports
from filters import apply_content_gates, filter_jobs
from models import UnifiedJob
from scorer import score_jobs

ROOT = Path(__file__).resolve().parent
ARCHIVE_DIR = ROOT / "archive"
logger = logging.getLogger("jobfetcher")


def _read_cfg_keyvals(path: Path) -> dict[str, str]:
    """Read key=value pairs from a .cfg file, with or without INI section headers."""
    result: dict[str, str] = {}
    text = path.read_text(encoding="utf-8")
    try:
        parser = configparser.ConfigParser()
        parser.read_string(text)
        for section in parser.sections():
            for key in ("ADZUNA_APP_ID", "ADZUNA_APP_KEY", "JOOBLE_API_KEY"):
                if parser.has_option(section, key):
                    result[key] = parser.get(section, key)
    except configparser.MissingSectionHeaderError:
        # Flat key=value file without section headers.
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k in ("ADZUNA_APP_ID", "ADZUNA_APP_KEY", "JOOBLE_API_KEY"):
                result[k] = v
    return result


def load_cfg_keys(root: Path) -> None:
    """Load ADZUNA_APP_ID / ADZUNA_APP_KEY from any .cfg file under root.

    Recursively searches for *.cfg files (e.g. inside a .env/ folder) and sets
    missing env vars. Supports both INI-style sections and flat key=value files.
    """
    found = False
    for cfg_path in root.rglob("*.cfg"):
        try:
            keyvals = _read_cfg_keyvals(cfg_path)
            if keyvals:
                found = True
                for key, value in keyvals.items():
                    os.environ.setdefault(key, value)
        except Exception as exc:
            logger.warning("Failed to read %s: %s", cfg_path, exc)
    if found:
        logger.info("Loaded API keys from .cfg file")


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)-7s %(name)s: %(message)s",
    )
    for noisy in ("httpx", "httpcore", "openai", "asyncio", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def deduplicate_in_memory(jobs: list[UnifiedJob]) -> list[UnifiedJob]:
    """Deduplicate a single run by SHA-256 hash and canonical URL (first occurrence wins)."""
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    unique: list[UnifiedJob] = []
    for job in jobs:
        url = canonical_url(str(job.url))
        if job.job_id in seen_ids or url in seen_urls:
            continue
        seen_ids.add(job.job_id)
        seen_urls.add(url)
        unique.append(job)
    return unique


async def collect_jobs() -> tuple[list[UnifiedJob], dict[str, int]]:
    # Direct ATS first so canonical ATS links win over aggregator copies in this run.
    t3, t1, t2 = await asyncio.gather(
        tier3_ats.fetch_all_tier3_ats(),
        tier1.fetch_all_tier1(),
        tier2_optional.fetch_all_tier2_optional(),
        return_exceptions=True,
    )
    buckets: dict[str, list[UnifiedJob]] = {}
    for name, result in (("tier3_ats", t3), ("tier1", t1), ("tier2_optional", t2)):
        if isinstance(result, BaseException):
            logger.warning("%s collection failed: %s", name, result)
            buckets[name] = []
        else:
            buckets[name] = result
    counts = {name: len(jobs) for name, jobs in buckets.items()}
    return buckets["tier3_ats"] + buckets["tier1"] + buckets["tier2_optional"], counts


def _decorate_with_queue_state(rows: list[dict], queue: ApplicationQueue) -> list[dict]:
    """Attach current application status + chosen resume to export rows."""
    by_id = {r["job_id"]: r for r in queue.get_all()}
    decorated = []
    for row in rows:
        q = by_id.get(row.get("job_id"))
        item = dict(row)
        item["application_status"] = q["status"] if q else "Not queued"
        item["selected_resume"] = q["selected_resume"] if q else "PENDING (add resumes.yaml + PDFs)"
        decorated.append(item)
    return decorated


def archive_weekly_report(all_rows: list[dict], queue: ApplicationQueue) -> Path:
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    iso_year, iso_week, _ = datetime.utcnow().isocalendar()
    path = ARCHIVE_DIR / f"jobs_report_{iso_year}-W{iso_week:02d}.xlsx"
    export_reports(
        [],
        _decorate_with_queue_state(all_rows, queue),
        ARCHIVE_DIR,
    )
    # Keep a clean single weekly snapshot filename alongside latest/all mirrors.
    shutil.copyfile(ARCHIVE_DIR / "jobs_report_all.xlsx", path)
    for tmp in ("jobs_report_all.xlsx", "jobs_report.xlsx", "jobs_report_latest.xlsx"):
        (ARCHIVE_DIR / tmp).unlink(missing_ok=True)
    logger.info("Weekly archive written -> %s", path)
    return path


async def run(mode: str = "discover", limit: int = DAILY_LIMIT, queue_limit: int = WEEKLY_QUEUE_LIMIT) -> None:
    load_cfg_keys(ROOT)
    load_dotenv(ROOT / ".env")
    setup_logging()

    db = JobDatabase(ROOT / "jobs.db")
    queue = ApplicationQueue()

    print("=" * 78)
    print("Global SWE & AI Job Fetcher - Personalized for Abhigyaan Singh (2027 Fresher)")
    print(f"Mode: {mode}")
    print("=" * 78)

    latest_rows: list[dict] = []
    all_rows: list[dict] = []
    tier_counts: dict[str, int] = {}
    unique_count = filtered_count = new_count = 0
    enrichments_list: list[dict] = []

    if mode != "queue" and mode != "submit":
        raw_jobs, tier_counts = await collect_jobs()
        unique_jobs = deduplicate_in_memory(raw_jobs)
        unique_count = len(unique_jobs)
        filtered = filter_jobs(unique_jobs)
        filtered_count = len(filtered)

        new_jobs = db.filter_unseen(filtered)
        db.insert_jobs(new_jobs)
        new_count = len(new_jobs)

        # Fetch full descriptions only for new Greenhouse candidates that passed the regex gate.
        await tier3_ats.hydrate_greenhouse_descriptions(new_jobs)

        # Re-run description-dependent paid-only and geo/work-mode gates BEFORE any LLM call.
        new_jobs = apply_content_gates(new_jobs)

        enrichments_list = await score_jobs(new_jobs)
        enrichments = {job.job_id: data for job, data in zip(new_jobs, enrichments_list)}
        db.update_enrichments(enrichments)

        all_rows = db.get_all_relevant()
        # Skip roles the scorer flagged as overqualified (<40) before queueing.
        eligible = [r for r in all_rows if int(r.get("match_score") or 0) >= 40]
        enqueued, dups, cooling = queue.enqueue_rows(eligible, limit=queue_limit)
        logger.info("Application queue sync: +%d queued, %d duplicate roles, %d cooldown skips", enqueued, dups, cooling)

        latest_rows = _decorate_with_queue_state(db.get_unexported_relevant(), queue)
        all_rows = _decorate_with_queue_state(all_rows, queue)
        paths = export_reports(latest_rows, all_rows, ROOT)
        db.mark_exported(row["job_id"] for row in latest_rows)
    else:
        all_rows = _decorate_with_queue_state(db.get_all_relevant(), queue)
        eligible = [r for r in all_rows if int(r.get("match_score") or 0) >= 40]
        enqueued, dups, cooling = queue.enqueue_rows(eligible, limit=queue_limit)
        logger.info("Queue/submit mode: +%d queued, %d duplicate roles, %d cooldown skips", enqueued, dups, cooling)
        all_rows = _decorate_with_queue_state(db.get_all_relevant(), queue)
        paths = {}
        logger.info("Queue/submit mode: skipping network collection")

    batch = prepare_daily_batch(queue=queue, limit=limit, output_dir=ROOT)
    archive_path = None
    if mode == "weekly":
        archive_path = archive_weekly_report(all_rows, queue)

    if mode == "submit":
        submission = await run_daily_submissions(limit=limit)
        counts = submission["counts"]
        print("\n--- ATS Submission Summary ---")
        print(f"  submitted : {counts['submitted']}")
        print(f"  failed    : {counts['failed']}")
        print(f"  needs_manual : {counts['needs_manual']}")
        print(f"  queued    : {counts['queued']}")
        print(f"  screenshots: {ROOT / 'application_screenshots'}")

    print("\n--- Run Summary ---")
    if mode == "discover" or mode == "weekly":
        print(f"Fetched: Tier 1={tier_counts.get('tier1', 0)}, "
              f"Tier 2={tier_counts.get('tier2_optional', 0)}, "
              f"Tier 3 ATS={tier_counts.get('tier3_ats', 0)}")
        print(f"After in-run dedup: {unique_count} | Stage 1 filter: {filtered_count} "
              f"| Post-hydration gates: {len(new_jobs)}")
        print(f"New jobs stored & scored: {new_count} | Scorer: "
              + (", ".join(f"{k}={v}" for k, v in Counter(e.get('scored_by') for e in enrichments_list).items()) or "none"))
        print(f"Exported now: {len(latest_rows)} | Full history: {len(all_rows)}")
    else:
        print(f"Full history: {len(all_rows)}")
    print(f"SQLite jobs: {db.stats()} | Application queue: {queue.stats()}")
    print(f"Daily batch prepared: {len(batch['rows'])} (resume+candidate ready: {batch['ready']})")

    if batch["rows"]:
        print("\n--- Daily Application Queue (Top) ---")
        for row in batch["rows"][:12]:
            score = int(row.get("match_score") or 0)
            title = str(row.get("title") or "")[:44]
            company = str(row.get("company") or "")[:18]
            resume = str(row.get("selected_resume") or "")[:28]
            print(f"  {score:>3} | {title:<44} | {company:<18} | {resume}")

    print("\n--- Outputs ---")
    for label, path in (paths or {}).items():
        print(f"  {label:<6}: {path}")
    print(f"  queue  : {batch['path']}")
    print(f"  sqlite : {ROOT / 'jobs.db'}, {ROOT / 'applications.db'}")
    if archive_path:
        print(f"  archive: {archive_path}")
    print("\nAttribution: Himalayas, Arbeitnow, Remotive, Jobicy, The Muse, RemoteOK, "
          "Working Nomads, Adzuna (when enabled).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Personalized job discovery + daily application queue")
    parser.add_argument(
        "--mode",
        choices=("discover", "weekly", "queue", "submit"),
        default="discover",
        help="discover=full run; weekly=full run + dated archive; queue=rebuild review sheet only; submit=auto-submit daily batch via ATS forms",
    )
    parser.add_argument("--limit", type=int, default=DAILY_LIMIT, help="Max jobs in daily review batch")
    parser.add_argument("--queue-limit", type=int, default=WEEKLY_QUEUE_LIMIT, help="Max total queued jobs")
    args = parser.parse_args()
    try:
        asyncio.run(run(mode=args.mode, limit=args.limit, queue_limit=args.queue_limit))
    except KeyboardInterrupt:
        print("\nInterrupted.")


if __name__ == "__main__":
    main()
