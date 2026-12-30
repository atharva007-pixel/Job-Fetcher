# Personalized SWE & AI Job Fetcher Agent — Abhigyaan Singh

An async Python 3.11+ job fetcher tailored for **Abhigyaan Singh** (B.Tech IT, Manipal Institute of Technology 2027, CGPA 8.18/10; Fresher / New Grad / Junior / SDE-1 / Paid SWE-AI Internships). It aggregates roles from free public APIs and direct company ATS feeds, applies strict deterministic pre-filters before any LLM call, deduplicates via SQLite, scores against Abhigyaan's resume with a local free LLM (or deterministic fallback), and writes formatted Excel reports.

## Quick Start

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1        # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

Every discovery run creates/updates:

| File | Contents |
| :--- | :--- |
| `jobs_report.xlsx` | Main formatted report (full history; always populated) |
| `jobs_report_latest.xlsx` | Only newly discovered, unexported jobs from this run |
| `jobs_report_all.xlsx` | Full job history |
| `jobs.db` | SQLite store of seen SHA-256 job hashes, canonical URLs, enriched fields, and export flags |
| `applications.db` | Idempotent application queue (unique role key + 90-day company cooldown) |
| `applications_report.xlsx` | Daily 20-row review batch with selected resume and application status |
| `archive/jobs_report_YYYY-Www.xlsx` | Dated weekly snapshot (created by `--mode weekly`) |

### Run Modes & Scheduling

```powershell
.\.venv\Scripts\python.exe main.py --mode weekly   # discovery + weekly archive + daily queue
.\.venv\Scripts\python.exe main.py --mode queue    # no network; rebuild daily review sheet
.\.venv\Scripts\python.exe main.py --mode discover # discovery only (default)
```

`scripts/run_weekly.ps1` and `scripts/run_daily.ps1` wrap those commands. In Windows Task Scheduler, point a weekly Sunday task at `scripts/run_weekly.ps1` and a daily task at `scripts/run_daily.ps1`. Environment overrides: `FRESHNESS_DAYS` (default `30`), `GLOBAL_FRESHNESS_DAYS` (default `21`), `DAILY_APPLICATION_LIMIT` (default `20`), `WEEKLY_QUEUE_LIMIT` (default `120`).

### Resume & ATS Submission (Pending Your Input)

ATS form submission is **intentionally disabled** until role-specific resume PDFs and truthful candidate details are supplied:

1. Copy `resumes.yaml.example` → `resumes.yaml`, place your 4–5 PDFs in `resumes/`, and adjust role families / keywords.
2. Copy `candidate.yaml.example` → `candidate.yaml` and fill `full_name`, `email`, `phone`, links, city, work authorization, notice period, and expected CTC.
3. Once both exist, `applier.py` auto-matches the best resume variant per queued job via `select_resume()` and marks the batch ready. No cold email or sender account is used — the plan is official ATS forms only.

Reports are sorted by `Match Score` descending, then `Posted At` descending, with frozen headers, auto-filter, auto-sized columns, clickable **Apply URL** hyperlinks, and green (`>=80`) / yellow (`60-79`) score fills.

## Candidate Ground Truth & Policy

- **Target roles:** Fresher / New Grad / Junior / Associate / SDE-1 / Graduate Engineer / Paid SWE & AI Internships (2026/2027).
- **Core stack:** Python, C/C++, Java, SQL, JavaScript, React.js, Node.js, Express.js, FastAPI, Flutter, Dart, REST APIs, MySQL, MongoDB, Impala SQL, SQLite, ChromaDB, LLMs, RAG, LangChain, Gemini API, Git/GitHub, CI/CD.
- **Resume projects:** Vodafone Idea IT Intern (~6M telecom records with Impala SQL churn/cohort analytics), Teleported full-stack React/Node/Express/MongoDB/JWT/Vercel platform, Enterprise RAG knowledge assistant (FastAPI/LangChain/Gemini/ChromaDB/RBAC), Hisaab Flutter/Dart/SQLite Android expense tracker with SMS parsing.
- **Stage 1 hard gates (before any LLM call):**
  - Freshness: 30 days for India roles, 21 days for Global Remote (overridable); paid-only (drops unpaid / volunteer / equity-only / commission-only / academic-credit-only).
  - Excludes senior/staff/principal/lead/manager/director/VP/head of/architect/mid-level/intermediate/III/IV/L4–L7 titles, `3+`/`5+ years`, and `(5-7) YOE` patterns; boosts `fresher`, `graduate`, `new grad`, `entry level`, `junior`, `associate`, `sde-1`, `intern`, `trainee`, `2026`, `2027`.
  - **Location policy:** India (Remote/Hybrid/Onsite across Bangalore, Hyderabad, Pune, Gurgaon, Noida, Delhi NCR, Mumbai, Chennai, etc.) = keep. Outside India = **only 100% Remote** explicitly allowing Worldwide/Global/Anywhere/APAC/India remote; drops Hybrid/Onsite, US/EU/UK/LATAM-only, and US-citizenship/clearance roles.
- **Stage 2 scoring:** LM Studio strict JSON Schema or offline deterministic fallback scores alignment with Abhigyaan's projects, applies `<40` penalty for `2+ years` full-time experience requirements, and reserves `80–100` for entry-level Python/FastAPI/GenAI/RAG, Full-Stack JS, Backend/SQL, and Flutter matches.

New reporting columns: `Work Mode`, `Region Bucket`, `Experience Required`, `Compensation Status`, and `Resume Fit Reason` (one sentence mapping the role to a specific project/skill).

## Data Sources

- **Tier 1 (zero-auth):** Himalayas (`/jobs/api/search` with `country=IN`, `worldwide=true`, `seniority=Entry-level` and fresher keywords, plus cursor-paginated main feed), Arbeitnow, Remotive, Jobicy, RemoteOK, Working Nomads, The Muse (skipped gracefully if Cloudflare-blocked) — with `httpx` + `tenacity` retries and BeautifulSoup HTML cleaning.
- **Tier 2 (optional keys):** Adzuna (defaults to `country="in"` with fresher/junior/graduate keywords, 2 pages/query; expandable via `ADZUNA_COUNTRIES`) and Jooble. Silently skipped when keys are unset.
- **Tier 3 (direct ATS):** 100+ live-probed India-hiring and global tech companies across Greenhouse, Lever, Ashby, SmartRecruiters, and Workday CXS in `companies.yaml`, throttled with `asyncio.Semaphore(5)`. Greenhouse board listings use `content=false`; full descriptions are hydrated only for shortlisted candidates, after which paid-only and geo/work-mode gates are re-run before scoring.

### Optional: Add Free Adzuna / Jooble Keys

Copy `.env.example` to `.env` and fill in keys:

```ini
ADZUNA_APP_ID=your_app_id
ADZUNA_APP_KEY=your_app_key
JOOBLE_API_KEY=your_jooble_key
```

- Adzuna: register at <https://developer.adzuna.com/> (free tier: 250 requests/day).
- Jooble: request a free key at <https://jooble.org/api/about>.
- `python-dotenv` loads `.env` automatically at startup.

### Optional: Connect LM Studio (Qwen 2.5 3B)

1. Install LM Studio (<https://lmstudio.ai/>) and download **Qwen2.5 3B Instruct (GGUF)**.
2. Start the local server on port `1234` (Developer → Start Server).
3. Set in `.env` (these are the defaults):

```ini
LM_STUDIO_URL=http://localhost:1234/v1
LM_STUDIO_MODEL=qwen2.5-3b
```

`scorer.py` sends each description (truncated to 2,200 characters) with Abhigyaan's full candidate profile to the OpenAI-compatible `/v1/chat/completions` endpoint with `api_key="lm-studio"` and a strict JSON Schema `response_format` returning:

```json
{
  "is_relevant_swe_or_ai": true,
  "role_category": "AI/ML Engineer",
  "tech_stack": ["Python", "FastAPI", "LangChain"],
  "experience_required": "0-1 yrs / Fresher",
  "match_score": 92,
  "one_line_summary": "Entry-level RAG/LLM backend role using FastAPI and Python.",
  "resume_fit_reason": "Maps directly to Enterprise RAG Knowledge Assistant (FastAPI/LangChain/Gemini API/ChromaDB/RBAC)."
}
```

If LM Studio is offline, unreachable, or rejects structured output, scoring falls back automatically to a deterministic resume-keyword score — `main.py` never crashes.

## Pipeline

1. **Concurrent ingestion** — all Tier 1 / Tier 2 / Tier 3 connectors run together via `asyncio.gather`.
2. **Stage 1 deterministic filter** (`filters.py`) — freshness, paid-only, fresher-only seniority boost/exclusions, SWE/AI title inclusion, noise removal, and strict India/Global-Remote work-mode & geography gates.
3. **Deduplication** (`models.py`, `db.py`) — SHA-256 of normalized `company + title + primary location`, plus canonical URL tracking across runs in `jobs.db`.
4. **Description hydration + content gates** — Greenhouse full descriptions fetched for shortlisted jobs, then paid-only and geo/work-mode gates re-run before any LLM call.
5. **Scoring** (`scorer.py`) — LM Studio structured JSON or offline deterministic fallback against Abhigyaan's resume.
6. **Queue sync** (`applications_db.py`) — roles scoring `>=40` are queued by match score with role deduplication and a 90-day company cooldown.
7. **Daily batch** (`applier.py`) — picks up to 20 queued rows, attaches the best resume variant (when configured), and exports `applications_report.xlsx` for review. ATS submission remains off pending resumes + candidate details.
8. **Export** (`exporter.py`) — Excel delivery and export-state tracking in SQLite.

## Customizing Companies

Edit `companies.yaml` to add or remove boards:

```yaml
greenhouse:
  razorpaysoftwareprivatelimited: Razorpay
  databricks: Databricks
lever:
  meesho: Meesho
ashby:
  atlan: Atlan
smartrecruiters:
  SWIGGY: Swiggy
workday:
  postman: "https://postman.wd108.myworkdayjobs.com/wday/cxs/postman/careers/jobs"
```

Values are display names; keys are the public board slugs. Invalid or retired slugs are skipped with a warning.

## Attribution

Free-tier terms require credit/links back to [Himalayas](https://himalayas.app), [Arbeitnow](https://www.arbeitnow.com), [Remotive](https://remotive.com), [Jobicy](https://jobicy.com), [RemoteOK](https://remoteok.com), [Working Nomads](https://www.workingnomads.com), [The Muse](https://www.themuse.com), and [Adzuna](https://adzuna.com) when enabled. The `Source` column and `Apply URL` links preserve those attributions.
