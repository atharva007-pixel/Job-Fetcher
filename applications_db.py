"""SQLite queue for daily job applications with idempotency and company cooldown.

This module stores *prepared* applications only. Actual ATS form submission is
handled separately by applier.py and stays disabled until resumes + candidate
details are provided.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
DEFAULT_DB_PATH = ROOT / "applications.db"
COMPANY_COOLDOWN_DAYS = 90

STATUSES = ("queued", "approved", "submitted", "needs_manual", "failed", "skipped")


def _now_iso() -> str:
    return datetime.utcnow().isoformat(timespec="seconds")


def company_key(company: str) -> str:
    return " ".join(str(company or "").lower().split())


def role_key(company: str, title: str) -> str:
    return f"{company_key(company)}|{' '.join(str(title or '').lower().split())}"


class ApplicationQueue:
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
                CREATE TABLE IF NOT EXISTS applications (
                    job_id TEXT PRIMARY KEY,
                    role_key TEXT NOT NULL UNIQUE,
                    company_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    company TEXT NOT NULL,
                    apply_url TEXT NOT NULL,
                    source TEXT,
                    match_score INTEGER NOT NULL DEFAULT 0,
                    region_bucket TEXT,
                    work_mode TEXT,
                    selected_resume TEXT,
                    status TEXT NOT NULL DEFAULT 'queued',
                    queued_at TEXT NOT NULL,
                    approved_at TEXT,
                    submitted_at TEXT,
                    notes TEXT,
                    confirmation TEXT,
                    screenshot TEXT,
                    attempt_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS company_cooldown (
                    company_key TEXT PRIMARY KEY,
                    last_submitted_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_applications_status ON applications(status, match_score DESC);
                """
            )

    def enqueue_rows(
        self, rows: Iterable[dict[str, Any]], limit: int = 120
    ) -> tuple[int, int, int]:
        """Queue top-ranked new rows. Returns (queued, dup_roles, cooldown_skipped)."""
        ordered = sorted(
            rows,
            key=lambda r: (int(r.get("match_score") or 0), str(r.get("posted_at") or "")),
            reverse=True,
        )
        with self._connect() as conn:
            existing_roles = {r[0] for r in conn.execute("SELECT role_key FROM applications")}
            cutoff = (datetime.utcnow() - timedelta(days=COMPANY_COOLDOWN_DAYS)).isoformat(timespec="seconds")
            cooling = {
                r[0] for r in conn.execute(
                    "SELECT company_key FROM company_cooldown WHERE last_submitted_at >= ?", (cutoff,)
                )
            }
            now = _now_iso()
            queued = dup = cool = 0
            insert_rows = []
            for row in ordered:
                if queued >= limit:
                    break
                rk = role_key(row.get("company"), row.get("title"))
                ck = company_key(row.get("company"))
                if rk in existing_roles:
                    dup += 1
                    continue
                if ck in cooling:
                    cool += 1
                    continue
                existing_roles.add(rk)
                insert_rows.append(
                    (
                        row.get("job_id"),
                        rk,
                        ck,
                        row.get("title") or "",
                        row.get("company") or "",
                        row.get("url") or "",
                        row.get("source") or "",
                        int(row.get("match_score") or 0),
                        row.get("region_bucket"),
                        row.get("work_mode"),
                        row.get("selected_resume"),
                        "queued",
                        now,
                    )
                )
                queued += 1
            if insert_rows:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO applications (
                        job_id, role_key, company_key, title, company, apply_url, source,
                        match_score, region_bucket, work_mode, selected_resume, status, queued_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    insert_rows,
                )
        return queued, dup, cool

    def get_batch(self, limit: int = 20, status: str = "queued") -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM applications
                WHERE status = ?
                ORDER BY match_score DESC, queued_at ASC
                LIMIT ?
                """,
                (status, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def update_status(self, job_id: str, status: str, **fields: Any) -> None:
        if status not in STATUSES:
            raise ValueError(f"Unknown application status: {status}")
        allowed = {
            "selected_resume", "approved_at", "submitted_at", "notes",
            "confirmation", "screenshot", "attempt_count",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        updates["status"] = status
        now = _now_iso()
        if status == "approved":
            updates.setdefault("approved_at", now)
        if status == "submitted":
            updates.setdefault("submitted_at", now)
        assignments = ", ".join(f"{k} = ?" for k in updates)
        with self._connect() as conn:
            conn.execute(
                f"UPDATE applications SET {assignments} WHERE job_id = ?",
                (*updates.values(), job_id),
            )
            if status == "submitted":
                row = conn.execute(
                    "SELECT company_key FROM applications WHERE job_id = ?", (job_id,)
                ).fetchone()
                if row:
                    conn.execute(
                        """
                        INSERT INTO company_cooldown (company_key, last_submitted_at)
                        VALUES (?, ?)
                        ON CONFLICT(company_key) DO UPDATE SET last_submitted_at = excluded.last_submitted_at
                        """,
                        (row["company_key"], now),
                    )

    def get_all(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM applications ORDER BY match_score DESC, queued_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict[str, int]:
        with self._connect() as conn:
            counts = {
                row["status"]: row["n"]
                for row in conn.execute("SELECT status, COUNT(*) n FROM applications GROUP BY status")
            }
            counts["total"] = sum(counts.values())
            counts["cooldown_companies"] = conn.execute(
                "SELECT COUNT(*) FROM company_cooldown"
            ).fetchone()[0]
        return counts
