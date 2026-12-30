"""ATS form auto-submitter using Playwright (official company forms only).

Submits the daily queued application batch through each company's official
application page. Safety-first: dry-run by default, never bypasses CAPTCHA,
never fabricates answers, flags anything ambiguous as `needs_manual`.

Requires `resumes.yaml` + `candidate.yaml` to be present.
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    async_playwright,
)

from applications_db import ApplicationQueue

logger = logging.getLogger("ats_applier")

ROOT = Path(__file__).resolve().parent
RESUMES_CONFIG = ROOT / "resumes.yaml"
CANDIDATE_CONFIG = ROOT / "candidate.yaml"
SCREENSHOT_DIR = ROOT / "application_screenshots"
DAILY_LIMIT = int(os.getenv("DAILY_APPLICATION_LIMIT", "20"))
DRY_RUN = os.getenv("ATS_DRY_RUN", "true").lower() in ("1", "true", "yes")

# Field-label -> candidate key mappings (case-insensitive substring match).
FIELD_MAP: list[tuple[str, str]] = [
    ("first name", "first_name"),
    ("given name", "first_name"),
    ("last name", "last_name"),
    ("family name", "last_name"),
    ("surname", "last_name"),
    ("email", "email"),
    ("e-mail", "email"),
    ("work email", "email"),
    ("phone", "phone"),
    ("mobile", "phone"),
    ("cell", "phone"),
    ("telephone", "phone"),
    ("linkedin", "linkedin"),
    ("linkedin url", "linkedin"),
    ("github", "github"),
    ("github url", "github"),
    ("portfolio", "portfolio"),
    ("website", "portfolio"),
    ("personal website", "portfolio"),
    ("location", "location"),
    ("city", "location"),
    ("current location", "location"),
    ("where are you located", "location"),
    ("work authorization", "work_authorization"),
    ("authorized to work", "work_authorization"),
    ("visa", "work_authorization"),
    ("sponsorship", "work_authorization"),
    ("notice period", "notice_period"),
    ("expected ctc", "expected_ctc"),
    ("ctc", "expected_ctc"),
    ("salary expectation", "expected_ctc"),
    ("salary", "expected_ctc"),
    ("graduation", "graduation_year"),
    ("graduation year", "graduation_year"),
    ("expected graduation", "graduation_year"),
    ("college", "college"),
    ("university", "college"),
    ("school", "college"),
    ("cgpa", "cgpa"),
    ("degree", "degree"),
]


def load_config() -> tuple[dict[str, Any], dict[str, Any]]:
    if not RESUMES_CONFIG.exists():
        raise FileNotFoundError(f"{RESUMES_CONFIG} not found — add resumes.yaml first.")
    if not CANDIDATE_CONFIG.exists():
        raise FileNotFoundError(f"{CANDIDATE_CONFIG} not found — add candidate.yaml first.")
    resumes = yaml.safe_load(RESUMES_CONFIG.read_text(encoding="utf-8")) or {}
    candidate = yaml.safe_load(CANDIDATE_CONFIG.read_text(encoding="utf-8")) or {}
    return resumes, candidate


def candidate_full_name(candidate: dict[str, Any]) -> tuple[str, str]:
    name = str(candidate.get("full_name", "")).strip()
    parts = name.split(" ", 1)
    return parts[0], parts[1] if len(parts) > 1 else ""


async def detect_ats(page: Page, url: str) -> str:
    low_url = url.lower()
    html = (await page.content() or "").lower()
    if "greenhouse" in low_url or "boards-api.greenhouse" in html:
        return "greenhouse"
    if "lever.co" in low_url or ("lever" in html and "apply" in low_url):
        return "lever"
    if "ashbyhq" in low_url or "ashby" in html:
        return "ashby"
    if "smartrecruiters" in low_url or "smartrecruiters" in html:
        return "smartrecruiters"
    if "myworkdayjobs" in low_url or "workday" in html:
        return "workday"
    return "generic"


async def _fill_text_input(page: Page, label: str, value: str) -> bool:
    if not value:
        return False
    selectors = [
        f'input:near(label:has-text("{label}"))',
        f'input[aria-label*="{label}" i]',
        f'input[placeholder*="{label}" i]',
        f'input[name*="{label}" i]',
        f'input[id*="{label}" i]',
    ]
    for sel in selectors:
        try:
            el = page.locator(sel).first
            if await el.count() and await el.is_visible():
                await el.fill(value)
                return True
        except Exception:
            continue
    return False


async def _fill_textarea(page: Page, label: str, value: str) -> bool:
    if not value:
        return False
    selectors = [
        f'textarea:near(label:has-text("{label}"))',
        f'textarea[aria-label*="{label}" i]',
        f'textarea[placeholder*="{label}" i]',
    ]
    for sel in selectors:
        try:
            el = page.locator(sel).first
            if await el.count() and await el.is_visible():
                await el.fill(value)
                return True
        except Exception:
            continue
    return False


async def _select_dropdown(page: Page, label: str, value: str) -> bool:
    if not value:
        return False
    selectors = [
        f'select:near(label:has-text("{label}"))',
        f'select[aria-label*="{label}" i]',
        f'select[id*="{label}" i]',
    ]
    for sel in selectors:
        try:
            el = page.locator(sel).first
            if await el.count() and await el.is_visible():
                await el.select_option(label=value)
                return True
        except Exception:
            continue
    return False


async def _upload_resume(page: Page, resume_path: str) -> bool:
    selectors = [
        'input[type="file"]:near(label:has-text("resume"))',
        'input[type="file"]:near(label:has-text("cv"))',
        'input[type="file"][accept*="pdf" i]',
        'input[type="file"]',
    ]
    for sel in selectors:
        try:
            el = page.locator(sel).first
            if await el.count() and await el.is_visible():
                await el.set_input_files(resume_path)
                return True
        except Exception:
            continue
    return False


async def _click_submit(page: Page) -> bool:
    selectors = [
        'button:has-text("Submit")',
        'button:has-text("Apply")',
        'button:has-text("Send application")',
        'input[type="submit"]',
        'button[type="submit"]',
    ]
    for sel in selectors:
        try:
            el = page.locator(sel).first
            if await el.count() and await el.is_visible() and await el.is_enabled():
                await el.click()
                return True
        except Exception:
            continue
    return False


async def _detect_captcha(page: Page) -> bool:
    html = (await page.content() or "").lower()
    return any(
        k in html
        for k in ("captcha", "recaptcha", "h-captcha", "turnstile", "cloudflare")
    )


async def _check_confirmation(page: Page) -> str:
    html = (await page.content() or "").lower()
    for k in ("thank you", "application submitted", "successfully applied",
              "application received", "confirmation", "submitted successfully"):
        if k in html:
            return k
    return ""


async def _wait_for_navigation(page: Page, timeout_ms: int = 15000) -> None:
    try:
        await page.wait_for_load_state("networkidle", timeout=timeout_ms)
    except Exception:
        pass


async def submit_application(
    row: dict[str, Any],
    candidate: dict[str, Any],
    resume_path: str,
    browser: Browser,
) -> dict[str, Any]:
    """Submit one job application through its official ATS form."""
    result = dict(row)
    result["attempt_count"] = int(result.get("attempt_count", 0)) + 1
    result["notes"] = result.get("notes") or ""

    url = row["apply_url"]
    context: BrowserContext | None = None
    page: Page | None = None

    try:
        if DRY_RUN:
            logger.info("[DRY-RUN] Would open %s", url)
            result["status"] = "queued"
            result["notes"] = (result["notes"] + " | DRY-RUN: not submitted").strip(" |")
            return result

        context = await browser.new_context(
            accept_downloads=True,
            viewport={"width": 1280, "height": 800},
        )
        page = await context.new_page()

        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await _wait_for_navigation(page)

        if await _detect_captcha(page):
            logger.warning("CAPTCHA detected on %s", url)
            result["status"] = "needs_manual"
            result["notes"] = "CAPTCHA detected — manual apply required"
            SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
            screenshot = SCREENSHOT_DIR / f"{row['job_id']}_captcha.png"
            await page.screenshot(path=str(screenshot), full_page=True)
            result["screenshot"] = str(screenshot)
            return result

        ats = detect_ats(page, url)
        logger.info("Detected ATS=%s for %s", ats, url)

        first_name, last_name = candidate_full_name(candidate)

        filled = 0
        for label, key in FIELD_MAP:
            value = str(candidate.get(key, "") or "").strip()
            if not value:
                continue
            if key == "first_name":
                if await _fill_text_input(page, label, first_name):
                    filled += 1
            elif key == "last_name":
                if await _fill_text_input(page, label, last_name):
                    filled += 1
            else:
                if await _fill_text_input(page, label, value):
                    filled += 1
                elif await _fill_textarea(page, label, value):
                    filled += 1

        uploaded = await _upload_resume(page, str(Path(resume_path).resolve()))
        if uploaded:
            filled += 1
        logger.info("Filled %d fields on %s", filled, url)

        required_empty = await page.locator(
            'input[required]:not(:filled), textarea[required]:not(:filled)'
        ).count()
        if required_empty > 0:
            logger.warning("%d required fields still empty on %s", required_empty, url)
            result["notes"] = (result["notes"] + f" | {required_empty} required fields unfilled").strip(" |")

        submitted = await _click_submit(page)
        if not submitted:
            logger.warning("No submit button found on %s", url)
            result["status"] = "needs_manual"
            result["notes"] = "No submit button found — manual apply required"
            return result

        await _wait_for_navigation(page)

        confirmation = await _check_confirmation(page)
        if confirmation:
            result["status"] = "submitted"
            result["submitted_at"] = datetime.utcnow().isoformat(timespec="seconds")
            result["confirmation"] = confirmation
            result["notes"] = f"Submitted via {ats} ATS ({confirmation})"
        else:
            result["status"] = "needs_manual"
            result["notes"] = "Submitted but no confirmation detected — verify manually"

        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        screenshot = SCREENSHOT_DIR / f"{row['job_id']}_after_submit.png"
        await page.screenshot(path=str(screenshot), full_page=True)
        result["screenshot"] = str(screenshot)

    except Exception as exc:
        logger.exception("Failed to submit %s: %s", url, exc)
        result["status"] = "failed"
        result["notes"] = (result["notes"] + f" | error: {exc}").strip(" |")
    finally:
        if page:
            try:
                await page.close()
            except Exception:
                pass
        if context:
            try:
                await context.close()
            except Exception:
                pass

    return result


async def run_daily_submissions(limit: int = DAILY_LIMIT) -> dict[str, Any]:
    """Pick up to `limit` queued jobs and submit them via ATS forms."""
    resumes_cfg, candidate = load_config()
    variants = resumes_cfg.get("resumes") or []
    ready_pdfs: dict[str, str] = {}
    for v in variants:
        f = Path(v["file"])
        if not f.is_absolute():
            f = ROOT / f
        if f.exists():
            ready_pdfs[v["name"]] = str(f)

    if not ready_pdfs:
        raise FileNotFoundError("No resume PDFs found in resumes.yaml — add them first.")

    queue = ApplicationQueue()
    batch = queue.get_batch(limit=limit, status="queued")

    if not batch:
        logger.info("No queued applications to submit.")
        return {"submitted": 0, "failed": 0, "needs_manual": 0, "queued": 0, "rows": []}

    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

    counts = {"submitted": 0, "failed": 0, "needs_manual": 0, "queued": 0}
    results: list[dict[str, Any]] = []

    headless = os.getenv("ATS_HEADLESS", "true").lower() in ("1", "true", "yes")
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        try:
            for row in batch:
                resume_name = row.get("selected_resume") or ""
                # Strip .pdf and path to match variant name.
                resume_key = Path(resume_name).stem if resume_name else ""
                resume_path = ready_pdfs.get(resume_key) or next(iter(ready_pdfs.values()))
                result = await submit_application(row, candidate, resume_path, browser)
                queue.update_status(
                    row["job_id"],
                    result["status"],
                    selected_resume=resume_name,
                    notes=result.get("notes"),
                    confirmation=result.get("confirmation"),
                    screenshot=result.get("screenshot"),
                    attempt_count=result.get("attempt_count", 0),
                )
                if result["status"] == "submitted":
                    counts["submitted"] += 1
                elif result["status"] == "failed":
                    counts["failed"] += 1
                elif result["status"] == "needs_manual":
                    counts["needs_manual"] += 1
                else:
                    counts["queued"] += 1
                results.append(result)
                await _async_sleep(3 + (hash(row["job_id"]) % 5))
        finally:
            await browser.close()

    logger.info(
        "Daily submissions complete: submitted=%d failed=%d needs_manual=%d queued=%d",
        counts["submitted"], counts["failed"], counts["needs_manual"], counts["queued"],
    )
    return {"counts": counts, "rows": results}


async def _async_sleep(seconds: float) -> None:
    import asyncio
    await asyncio.sleep(seconds)
