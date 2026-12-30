"""Formatted Excel export (pandas + openpyxl) with hyperlinks, filters, and score fills."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
COLUMNS = [
    "Match Score",
    "Role Category",
    "Title",
    "Company",
    "Location",
    "Work Mode",
    "Region Bucket",
    "Experience Required",
    "Compensation Status",
    "Resume Fit Reason",
    "Selected Resume",
    "Application Status",
    "Is Remote",
    "Remote Scope",
    "Apply URL",
    "Source",
    "Posted At",
    "Tech Stack",
    "One Line Summary",
    "Salary Min",
    "Salary Max",
    "Currency",
    "Job ID",
    "Scored By",
    "First Seen At",
]

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(color="FFFFFF", bold=True)
GREEN_FILL = PatternFill("solid", fgColor="C6EFCE")
YELLOW_FILL = PatternFill("solid", fgColor="FFEB9C")
RED_FILL = PatternFill("solid", fgColor="FFC7CE")
LINK_FONT = Font(color="0563C1", underline="single")

WIDTH_CAPS = {
    "Apply URL": 48,
    "One Line Summary": 70,
    "Resume Fit Reason": 80,
    "Selected Resume": 34,
    "Application Status": 22,
    "Region Bucket": 28,
    "Compensation Status": 22,
    "Experience Required": 24,
    "Job ID": 20,
    "Tech Stack": 45,
    "Title": 50,
    "Location": 42,
}


def _to_datetime(value: Any) -> pd.Timestamp | pd.NaT:
    if not value:
        return pd.NaT
    try:
        ts = pd.to_datetime(value)
        return ts.tz_localize(None) if getattr(ts, "tzinfo", None) else ts
    except (TypeError, ValueError):
        return pd.NaT


def build_dataframe(rows: list[dict[str, Any]]) -> pd.DataFrame:
    records = []
    for row in rows:
        tech = row.get("tech_stack") or []
        if isinstance(tech, str):
            tech = [tech]
        records.append(
            {
                "Match Score": int(row.get("match_score") or 0),
                "Role Category": row.get("role_category") or "",
                "Title": row.get("title") or "",
                "Company": row.get("company") or "",
                "Location": row.get("location") or "",
                "Work Mode": row.get("work_mode") or "Onsite",
                "Region Bucket": row.get("region_bucket") or "",
                "Experience Required": row.get("experience_required") or "",
                "Compensation Status": row.get("compensation_status") or "Paid (Unspecified)",
                "Resume Fit Reason": row.get("resume_fit_reason") or "",
                "Selected Resume": row.get("selected_resume") or "PENDING (add resumes.yaml + PDFs)",
                "Application Status": row.get("application_status") or row.get("status") or "Not queued",
                "Is Remote": "Yes" if row.get("is_remote") else "No",
                "Remote Scope": row.get("remote_scope") or "",
                "Apply URL": str(row.get("url") or ""),
                "Source": row.get("source") or "",
                "Posted At": _to_datetime(row.get("posted_at")),
                "Tech Stack": ", ".join(str(t) for t in tech),
                "One Line Summary": row.get("one_line_summary") or "",
                "Salary Min": row.get("salary_min"),
                "Salary Max": row.get("salary_max"),
                "Currency": row.get("currency") or "",
                "Job ID": row.get("job_id") or "",
                "Scored By": row.get("scored_by") or "",
                "First Seen At": _to_datetime(row.get("first_seen_at")),
            }
        )
    df = pd.DataFrame(records, columns=COLUMNS)
    if not df.empty:
        df = df.sort_values(
            by=["Match Score", "Posted At"], ascending=[False, False], na_position="last"
        ).reset_index(drop=True)
    return df


def _format_sheet(ws: Any) -> None:
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.sheet_view.showGridLines = True
    ws.row_dimensions[1].height = 24

    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center", horizontal="left")

    headers = [cell.value for cell in ws[1]]
    url_col = headers.index("Apply URL") + 1 if "Apply URL" in headers else -1
    score_col = headers.index("Match Score") + 1 if "Match Score" in headers else -1
    date_cols = {
        headers.index(name) + 1
        for name in ("Posted At", "First Seen At", "Queued At", "Submitted At")
        if name in headers
    }

    for row_idx in range(2, ws.max_row + 1):
        for col_idx in range(1, ws.max_column + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.alignment = Alignment(vertical="top", wrap_text=False)
            if col_idx in date_cols and isinstance(cell.value, datetime):
                cell.number_format = "yyyy-mm-dd hh:mm"
            if col_idx == url_col and isinstance(cell.value, str) and cell.value.startswith(("http://", "https://")):
                cell.hyperlink = cell.value
                cell.font = LINK_FONT
        if score_col > 0:
            score_cell = ws.cell(row=row_idx, column=score_col)
            try:
                score = int(score_cell.value or 0)
            except (TypeError, ValueError):
                score = 0
            if score >= 80:
                score_cell.fill = GREEN_FILL
            elif score >= 60:
                score_cell.fill = YELLOW_FILL
            else:
                score_cell.fill = RED_FILL
            score_cell.font = Font(bold=True)
        if "Application Status" in headers:
            status_cell = ws.cell(row=row_idx, column=headers.index("Application Status") + 1)
            status = str(status_cell.value or "").lower()
            if status == "submitted":
                status_cell.fill = GREEN_FILL
            elif status in ("queued", "approved"):
                status_cell.fill = YELLOW_FILL
            elif status in ("failed", "needs_manual"):
                status_cell.fill = RED_FILL

    for col_idx, header in enumerate(headers, start=1):
        cap = WIDTH_CAPS.get(header, 30)
        longest = len(str(header or ""))
        for row_idx in range(2, min(ws.max_row + 1, 300)):
            value = ws.cell(row=row_idx, column=col_idx).value
            if value is not None:
                longest = max(longest, len(str(value)))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(longest + 3, 11), cap)


def export_report(rows: list[dict[str, Any]], path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df = build_dataframe(rows)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Jobs")
        _format_sheet(writer.sheets["Jobs"])
    logger.info("Exported %d rows -> %s", len(df), path)
    return path


def export_reports(
    latest_rows: list[dict[str, Any]],
    all_rows: list[dict[str, Any]],
    output_dir: Path | str = ROOT,
) -> dict[str, Path]:
    out = Path(output_dir)
    return {
        "latest": export_report(latest_rows, out / "jobs_report_latest.xlsx"),
        "all": export_report(all_rows, out / "jobs_report_all.xlsx"),
        "main": export_report(all_rows, out / "jobs_report.xlsx"),
    }


QUEUE_COLUMNS = [
    "Match Score",
    "Title",
    "Company",
    "Location",
    "Work Mode",
    "Region Bucket",
    "Experience Required",
    "Selected Resume",
    "Application Status",
    "Apply URL",
    "Source",
    "Queued At",
    "Submitted At",
    "Notes",
    "Job ID",
]


def export_application_queue(rows: list[dict[str, Any]], path: Path | str) -> Path:
    """Export the daily application review log with clickable Apply URLs."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    records = []
    for row in rows:
        records.append(
            {
                "Match Score": int(row.get("match_score") or 0),
                "Title": row.get("title") or "",
                "Company": row.get("company") or "",
                "Location": row.get("location") or "",
                "Work Mode": row.get("work_mode") or "",
                "Region Bucket": row.get("region_bucket") or "",
                "Experience Required": row.get("experience_required") or "",
                "Selected Resume": row.get("selected_resume") or "PENDING (add resumes.yaml + PDFs)",
                "Application Status": row.get("status") or "queued",
                "Apply URL": str(row.get("apply_url") or ""),
                "Source": row.get("source") or "",
                "Queued At": _to_datetime(row.get("queued_at")),
                "Submitted At": _to_datetime(row.get("submitted_at")),
                "Notes": row.get("notes") or "",
                "Job ID": row.get("job_id") or "",
            }
        )
    df = pd.DataFrame(records, columns=QUEUE_COLUMNS)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Application Queue")
        _format_sheet(writer.sheets["Application Queue"])
    logger.info("Exported %d queued applications -> %s", len(df), path)
    return path
