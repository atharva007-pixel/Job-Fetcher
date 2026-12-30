"""SQLite persistence for seen job hashes, canonical URLs, enrichments, and export state."""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

from models import UnifiedJob

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
DEFAULT_DB_PATH = ROOT / "jobs.db"


def canonical_url(url: str) -> str:
    """Drop tracking query params/fragments for URL-based deduplication."""
    parts = urlsplit(str(url))
    return parts._replace(query="", fragment="").geturl().rstrip("/")


def _now_iso() -> str:
    return datetime.utcnow().isoformat(timespec="seconds")


class JobDatabase:
    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    title TEXT NOT NULL,
                    company TEXT NOT NULL,
                    location TEXT NOT NULL,
                    is_remote INTEGER NOT NULL DEFAULT 0,
                    remote_scope TEXT,
                    url TEXT NOT NULL,
                    posted_at TEXT,
                    salary_min REAL,
                    salary_max REAL,
                    currency TEXT,
                    description_snippet TEXT,
                    work_mode TEXT,
                    region_bucket TEXT,
                    compensation_status TEXT,
                    is_relevant_swe_or_ai INTEGER,
                    role_category TEXT,
                    seniority TEXT,
                    tech_stack TEXT,
                    match_score INTEGER NOT NULL DEFAULT 0,
                    one_line_summary TEXT,
                    resume_fit_reason TEXT,
                    experience_required TEXT,
                    visa_sponsorship TEXT,
                    salary_normalized_usd TEXT,
                    scored_by TEXT,
                    exported INTEGER NOT NULL DEFAULT 0,
                    first_seen_at TEXT NOT NULL,
                    last_exported_at TEXT
                );
                CREATE TABLE IF NOT EXISTS seen_urls (
                    url TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    first_seen_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_exported ON jobs(exported);
                CREATE INDEX IF NOT EXISTS idx_jobs_ranking ON jobs(match_score DESC, posted_at DESC);
                """
            )
            # Add newly introduced personalization columns to pre-existing databases.
            existing = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
            for column, ddl in (
                ("work_mode", "TEXT"),
                ("region_bucket", "TEXT"),
                ("compensation_status", "TEXT"),
                ("experience_required", "TEXT"),
                ("resume_fit_reason", "TEXT"),
            ):
                if column not in existing:
                    conn.execute(f"ALTER TABLE jobs ADD COLUMN {column} {ddl}")

    def load_known_keys(self) -> tuple[set[str], set[str]]:
        with self._connect() as conn:
            ids = {row[0] for row in conn.execute("SELECT job_id FROM jobs")}
            urls = {row[0] for row in conn.execute("SELECT url FROM seen_urls")}
        return ids, urls

    def filter_unseen(self, jobs: Iterable[UnifiedJob]) -> list[UnifiedJob]:
        """Return only jobs whose SHA-256 hash and canonical URL are both new."""
        known_ids, known_urls = self.load_known_keys()
        unseen: list[UnifiedJob] = []
        for job in jobs:
            url = canonical_url(str(job.url))
            if job.job_id in known_ids or url in known_urls:
                continue
            known_ids.add(job.job_id)
            known_urls.add(url)
            unseen.append(job)
        return unseen

    def insert_jobs(self, jobs: Iterable[UnifiedJob]) -> int:
        now = _now_iso()
        rows = []
        url_rows = []
        for job in jobs:
            rows.append(
                (
                    job.job_id, job.source, job.title, job.company, job.location,
                    int(job.is_remote), job.remote_scope, str(job.url),
                    job.posted_at.isoformat() if job.posted_at else None,
                    job.salary_min, job.salary_max, job.currency, job.description_snippet,
                    job.work_mode, job.region_bucket, job.compensation_status,
                    None, job.role_category, job.seniority, json.dumps(job.tech_stack),
                    job.match_score, job.one_line_summary, job.resume_fit_reason,
                    job.experience_required, job.visa_sponsorship,
                    job.salary_normalized_usd, job.scored_by, 0, now, None,
                )
            )
            url_rows.append((canonical_url(str(job.url)), job.job_id, now))
        if not rows:
            return 0
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO jobs (
                    job_id, source, title, company, location, is_remote, remote_scope, url,
                    posted_at, salary_min, salary_max, currency, description_snippet,
                    work_mode, region_bucket, compensation_status,
                    is_relevant_swe_or_ai, role_category, seniority, tech_stack,
                    match_score, one_line_summary, resume_fit_reason, experience_required,
                    visa_sponsorship, salary_normalized_usd, scored_by,
                    exported, first_seen_at, last_exported_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                rows,
            )
            conn.executemany(
                "INSERT OR IGNORE INTO seen_urls (url, job_id, first_seen_at) VALUES (?,?,?)",
                url_rows,
            )
        return len(rows)

    def update_enrichments(self, enrichments: dict[str, dict[str, Any]]) -> None:
        if not enrichments:
            return
        rows = []
        for job_id, data in enrichments.items():
            relevant = data.get("is_relevant_swe_or_ai")
            rows.append(
                (
                    None if relevant is None else int(bool(relevant)),
                    data.get("role_category"),
                    data.get("seniority"),
                    json.dumps(data.get("tech_stack") or []),
                    int(data.get("match_score") or 0),
                    data.get("one_line_summary"),
                    data.get("resume_fit_reason"),
                    data.get("experience_required"),
                    data.get("compensation_status"),
                    data.get("work_mode"),
                    data.get("region_bucket"),
                    data.get("visa_sponsorship"),
                    data.get("salary_normalized_usd"),
                    data.get("scored_by"),
                    job_id,
                )
            )
        with self._connect() as conn:
            conn.executemany(
                """
                UPDATE jobs SET
                    is_relevant_swe_or_ai = ?,
                    role_category = ?,
                    seniority = ?,
                    tech_stack = ?,
                    match_score = ?,
                    one_line_summary = ?,
                    resume_fit_reason = ?,
                    experience_required = ?,
                    compensation_status = ?,
                    work_mode = ?,
                    region_bucket = ?,
                    visa_sponsorship = ?,
                    salary_normalized_usd = ?,
                    scored_by = ?
                WHERE job_id = ?
                """,
                rows,
            )

    def _rows_to_dicts(self, rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["tech_stack"] = json.loads(item.get("tech_stack") or "[]")
            except json.JSONDecodeError:
                item["tech_stack"] = []
            result.append(item)
        return result

    def get_unexported_relevant(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                WHERE exported = 0 AND (is_relevant_swe_or_ai IS NULL OR is_relevant_swe_or_ai = 1)
                ORDER BY match_score DESC, posted_at DESC
                """
            ).fetchall()
        return self._rows_to_dicts(rows)

    def get_all_relevant(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM jobs
                WHERE (is_relevant_swe_or_ai IS NULL OR is_relevant_swe_or_ai = 1)
                ORDER BY match_score DESC, posted_at DESC
                """
            ).fetchall()
        return self._rows_to_dicts(rows)

    def mark_exported(self, job_ids: Iterable[str]) -> None:
        ids = list(job_ids)
        if not ids:
            return
        now = _now_iso()
        with self._connect() as conn:
            conn.executemany(
                "UPDATE jobs SET exported = 1, last_exported_at = ? WHERE job_id = ?",
                [(now, job_id) for job_id in ids],
            )

    def stats(self) -> dict[str, int]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            exported = conn.execute("SELECT COUNT(*) FROM jobs WHERE exported = 1").fetchone()[0]
            relevant = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE is_relevant_swe_or_ai IS NULL OR is_relevant_swe_or_ai = 1"
            ).fetchone()[0]
            urls = conn.execute("SELECT COUNT(*) FROM seen_urls").fetchone()[0]
        return {"total_jobs": total, "exported": exported, "relevant": relevant, "seen_urls": urls}
