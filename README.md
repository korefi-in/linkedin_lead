# Korefi Lead Generation Engine

Automated pipeline that discovers Indian and Kerala-origin restaurant owners in the US, scores them against an Ideal Customer Profile (ICP), enriches with contact data, and delivers qualified leads to a Google Sheet — every day, hands-free.

---

## Table of Contents

- [How It Works](#how-it-works)
- [Architecture](#architecture)
- [Pipeline Steps](#pipeline-steps)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Setup Guide](#setup-guide)
- [Configuration Reference](#configuration-reference)
- [Running the Pipeline](#running-the-pipeline)
- [Utility Scripts](#utility-scripts)
- [GitHub Actions (CI/CD)](#github-actions-cicd)
- [Database Collections](#database-collections)
- [Scoring System](#scoring-system)
- [Troubleshooting](#troubleshooting)
- [Build Prompt](#build-prompt)

---

## How It Works

Every run follows this flow:

1. **Scrape** 200 LinkedIn profiles of restaurant owners from Sales Navigator via Apify
2. **Preprocess** raw data — extract names, titles, education, estimate age
3. **Classify ethnicity** — separate Indian-origin vs Kerala/South Indian-origin vs other
4. **Verify 3PD presence** — search DoorDash, UberEats, Grubhub for each restaurant
5. **Score against ICP** — Claude scores 0–100 using learned signal weights
6. **Enrich contacts** — fetch email + phone via SignalHire API
7. **Deliver** — write qualified leads to Google Sheets for the sales team

A **feedback loop** runs at the start of each pipeline: profiles the sales team marks "interested" in the sheet get added to a reference list, and signal weights are recalibrated so scoring improves over time.

The pipeline runs **3 times daily** via GitHub Actions (02:00 IST, then 1 hour after each run completes), scraping different US regions each time with automatic deduplication.

---

## Architecture

```
                    ┌──────────────┐
                    │  LinkedIn    │
                    │  Sales Nav   │
                    └──────┬───────┘
                           │ Apify actor
                           ▼
┌─────────┐    ┌──────────────────────┐    ┌──────────────┐
│ MongoDB │◄──►│    Lead Engine        │───►│ Google Sheet  │
│  Atlas  │    │                       │    │  (Leads tab)  │
└─────────┘    │  Step 0: Feedback     │    └──────────────┘
               │  Step 1: Scrape       │
               │  Step 2: Preprocess   │    ┌──────────────┐
               │  Step 3: Ethnicity    │───►│  Claude API   │
               │  Step 3b: 3PD Verify  │    │  (Anthropic)  │
               │  Step 4: Score        │    └──────────────┘
               │  Step 5: Enrich       │
               │  Step 6: Deliver      │    ┌──────────────┐
               └──────────┬───────────┘    │  SignalHire   │
                          │                │  API          │
                          └───────────────►└──────────────┘
```

---

## Pipeline Steps

### Step 0 — Feedback Sync & Weight Update

Reads the Google Sheet for rows marked `interested` in the feedback column. For each:
- Looks up the full profile from `scraped_profiles` in MongoDB
- Generates a calibration summary using Claude (Haiku)
- Adds it to the appropriate reference collection (`indian_reference` or `kerala_reference`)
- Recalculates all 10 signal weights based on patterns in the reference profiles

Skips profiles already in the reference list (no duplicates). If weight recalculation fails, keeps existing weights.

### Step 1 — Scrape

- Randomly selects one of 10 regional Sales Navigator search URLs
- Each URL tracks its own page progression in MongoDB (`scraper_state` collection)
- Calls the Apify LinkedIn scraper actor with residential proxies
- Returns up to 200 raw profiles per run
- Deduplicates against `seen_profiles` — profiles scraped in any previous run are skipped
- Handles actor timeouts gracefully by fetching partial results

**Search URL regions:** Broad US, California, Texas, New York, IL/NJ/VA, FL/PA/GA/WA, MD/NC/MI/AZ/OH, CO/MA/CT/NV/IN, MN/OR/TN/MO/WI/KS/UT/SC, remaining 20 smaller states.

### Step 2 — Preprocess

Normalizes raw Apify data into a clean profile format:
- Extracts current job title, company name, position description
- Parses education history — identifies undergraduate school and graduation year
- Estimates age from graduation year (graduation year + 22)
- Normalizes languages and skills to flat string lists
- Extracts scraper-provided email/phone if available

### Step 3 — Ethnicity Classification

Uses Claude (Haiku) to classify each profile's origin/heritage:
- **`kerala`**: South Indian origin — Kerala (highest priority), Tamil Nadu, Andhra Pradesh, Telangana, Karnataka
- **`indian`**: North/Central Indian origin — Punjab, Gujarat, Maharashtra, UP, Delhi, Bengal, etc.
- **`other`**: Not of Indian origin, or not US-based

Signals used: full name patterns, languages (Malayalam is strongest Kerala signal), undergraduate school location, LinkedIn About section. Processes in batches of 20. Pre-filters non-US profiles before sending to the LLM.

### Step 3b — 3PD Platform Verification

Uses Claude (Sonnet) with **web search** enabled to check if each restaurant is listed on DoorDash, UberEats, or Grubhub.

- Searches by restaurant name + city to disambiguate common names
- Only marks `verified=true` if the listing matches both name AND location
- Errs on the side of `unverified` rather than false positives
- Batch size: 10 restaurants per LLM call, 65s delay between batches (rate limiting)

After this step, all ethnicity-matched profiles are saved to `scraped_profiles` in MongoDB for future recovery.

### Step 4 — ICP Scoring

Uses Claude (Sonnet) to score each profile 0–100 against the ICP, using the signal weights from MongoDB.

**ICP definition:**
- Individual/independent restaurant owner (1–3 outlets max, under $5M revenue)
- Owner/founder/CEO title at a restaurant business (PRIMARY qualifier)
- US-based, any city
- 3PD presence is a bonus, not required (unverified = neutral)
- Age is a minor signal (low weight)
- Tech-savvy, growth-mindset signals are positive
- Profiles with NO restaurant involvement across any role score < 20

**Chain disqualifiers** (score capped at 20–40):
- Multi-country presence, 10+ outlets, franchise model
- Corporate titles (Regional Director, VP Operations)
- 200+ employees at current restaurant company

Scans ALL experience entries (up to 8 most recent), not just the current title — catches restaurant owners who also work in other fields (e.g., a lawyer who owns a restaurant).

Profiles scoring >= `MIN_ICP_SCORE` (30) are shortlisted. Returns top `TARGET_INDIAN` (20) and top `TARGET_KERALA` (20) by score.

### Step 5 — SignalHire Enrichment

Calls the SignalHire API for each shortlisted profile to fetch:
- Email (first match from `contacts` array where `type == "email"`)
- Phone (first match where `type == "phone"`)

Uses synchronous mode (`withoutWaterfall: True`). 1-second delay between calls. Stops immediately if credits are exhausted.

### Step 6 — Sheet Delivery

Writes shortlisted profiles to the `Leads` tab in Google Sheets with these columns:

| Column | Source |
|--------|--------|
| date | Today's date |
| full_name | LinkedIn name |
| location | LinkedIn location |
| restaurant_name | company_name |
| profile_url | LinkedIn URL |
| scraper_email | From Apify actor |
| scraper_phone | From Apify actor |
| signalhire_email | From SignalHire |
| signalhire_phone | From SignalHire |
| ethnicity | `indian` or `kerala` |
| icp_score | 0–100 |
| match_reason | 1–2 sentence explanation |
| 3pd_platform | "DoorDash, UberEats" or "Not verified" |
| profile_summary | First 300 chars of LinkedIn About |
| feedback | Blank — filled by sales team |

Marks each delivered profile in `delivered_profiles` collection to prevent re-delivery.

---

## Tech Stack

| Component | Technology |
|-----------|-----------|
| Language | Python 3.12 |
| LLM (scoring, ethnicity) | Claude Sonnet 4.6 (Anthropic API) |
| LLM (weight updates) | Claude Haiku 4.5 (Anthropic API) |
| Web search | Claude built-in web search tool |
| Database | MongoDB Atlas |
| LinkedIn scraping | Apify (linkedin-sales-navigator-search-scraper actor) |
| Contact enrichment | SignalHire API |
| Output | Google Sheets (gspread + Google Service Account) |
| CI/CD | GitHub Actions |
| Secrets management | Environment variables (.env locally, GitHub Secrets in CI) |

---

## Project Structure

```
lead_gen/
├── .github/
│   └── workflows/
│       └── lead_pipeline.yml     # 3x daily scheduled pipeline
├── .gitignore
├── README.md
├── lead_engine/
│   ├── config.py                 # All configuration constants and env vars
│   ├── main.py                   # Pipeline orchestrator (steps 0–6)
│   ├── setup.py                  # One-time MongoDB + Google Sheet setup
│   ├── seed_reference.py         # Seed reference lists from JSON files
│   ├── resume_from_dataset.py    # Resume from an existing Apify dataset
│   ├── recover_profile.py        # Manually recover/force-deliver a profile
│   ├── debug_signalhire.py       # Debug SignalHire API responses
│   ├── requirements.txt          # Python dependencies
│   ├── indian_seeds.json         # Initial Indian reference profiles
│   ├── kerala_seeds.json         # Initial Kerala reference profiles
│   ├── steps/
│   │   ├── __init__.py
│   │   ├── step0_feedback.py     # Feedback sync + weight recalculation
│   │   ├── step1_scrape.py       # Apify LinkedIn scraping
│   │   ├── step2_preprocess.py   # Profile data normalization
│   │   ├── step3_ethnicity.py    # LLM ethnicity classification
│   │   ├── step3b_verify_3pd.py  # LLM web search for 3PD presence
│   │   ├── step4_score.py        # LLM ICP scoring
│   │   ├── step5_signalhire.py   # SignalHire contact enrichment
│   │   └── step6_sheets.py       # Google Sheets delivery
│   └── utils/
│       ├── __init__.py
│       ├── db.py                 # MongoDB operations
│       ├── llm.py                # Anthropic API wrapper (retry, JSON parsing)
│       └── sheets.py             # Google Sheets API wrapper
```

---

## Setup Guide

### Prerequisites

- Python 3.12+
- MongoDB Atlas account (free tier works)
- Anthropic API key (Claude Sonnet 4.6 + Haiku 4.5)
- Apify account with the `curious_coder/linkedin-sales-navigator-search-scraper` actor approved
- LinkedIn Sales Navigator subscription (for cookies)
- SignalHire API key
- Google Cloud project with Sheets API + Drive API enabled
- Google Service Account with JSON key

### 1. Clone and install

```bash
cd lead_gen/lead_engine
python -m venv venv
# Windows: .\venv\Scripts\activate
# Linux/Mac: source venv/bin/activate
pip install -r requirements.txt
```

### 2. Create `.env` file

Create `lead_engine/.env` with:

```env
MONGODB_URI=mongodb+srv://<user>:<pass>@<cluster>.mongodb.net/?retryWrites=true&w=majority
ANTHROPIC_API_KEY=sk-ant-...
APIFY_API_TOKEN=apify_api_...
LINKEDIN_USER_AGENT=<your browser user agent string>
SIGNALHIRE_API_KEY=<your signalhire api key>
GOOGLE_SHEET_ID=<your google sheet id>
GOOGLE_SERVICE_ACCOUNT_JSON=<paste entire JSON key content here as one line>
LINKEDIN_COOKIES_JSON=[{"name":"li_at","value":"<your li_at cookie>","domain":".linkedin.com"}]
```

**Getting `LINKEDIN_COOKIES_JSON`:** Log into LinkedIn Sales Navigator in Chrome, open DevTools → Application → Cookies → `.linkedin.com` → copy the `li_at` cookie value.

**Getting `GOOGLE_SERVICE_ACCOUNT_JSON`:** Create a service account in Google Cloud Console, download the JSON key, paste its entire content as the env var value. Share your Google Sheet with the service account email (Editor access).

### 3. Run setup

```bash
cd lead_engine
python setup.py
```

This creates MongoDB collections, seeds initial equal weights, and writes headers to the Google Sheet.

### 4. Seed reference lists

```bash
python seed_reference.py indian indian_seeds.json
python seed_reference.py kerala kerala_seeds.json
```

### 5. First pipeline run

```bash
python main.py
```

The first run will:
- Recalculate weights from seed reference profiles (step 0)
- Scrape 200 LinkedIn profiles (step 1) — takes 1–3 hours
- Process through ethnicity → 3PD → scoring → enrichment → delivery

---

## Configuration Reference

Key constants in `config.py`:

| Constant | Default | Description |
|----------|---------|-------------|
| `SCORING_MODEL` | `claude-sonnet-4-6` | Model for scoring, ethnicity, 3PD verification |
| `WEIGHT_MODEL` | `claude-haiku-4-5-20251001` | Model for weight recalculation and summaries |
| `TARGET_INDIAN` | 20 | Max Indian profiles to deliver per run |
| `TARGET_KERALA` | 20 | Max Kerala profiles to deliver per run |
| `SCRAPE_COUNT` | 200 | Profiles to scrape per Apify run |
| `MIN_ICP_SCORE` | 30 | Minimum score to qualify for delivery |

### Signal Weights (10 signals, sum to 1.0)

| Signal | Description |
|--------|-------------|
| `restaurant_owner_title` | Owner/founder/CEO of a restaurant (highest weight) |
| `growth_mindset_signals` | Scaling, funding, expansion indicators |
| `indian_or_kerala_origin` | Confirmed Indian/Kerala heritage |
| `small_business_scale` | Under $5M revenue, under 10 outlets |
| `tech_savvy_signals` | POS, analytics, delivery management tools |
| `industry_food_and_beverage` | F&B industry classification |
| `third_party_delivery_listed` | DoorDash/UberEats/Grubhub presence |
| `location_tier1_city` | Major US metro (bonus, not required) |
| `age_under_45` | Owner age (minor signal) |
| `connections_count` | LinkedIn connections (minor signal) |

Weights are automatically recalculated by step 0 based on the reference list. Can be manually overridden via:

```bash
python -c "
import sys; sys.path.insert(0, '.')
from utils import db
w = {'age_under_45': 0.05, 'location_tier1_city': 0.07, 'restaurant_owner_title': 0.20,
     'third_party_delivery_listed': 0.07, 'small_business_scale': 0.10, 'tech_savvy_signals': 0.10,
     'growth_mindset_signals': 0.15, 'indian_or_kerala_origin': 0.13, 'connections_count': 0.03,
     'industry_food_and_beverage': 0.10}
db.set_weights('indian_weights', w)
db.set_weights('kerala_weights', w)
print('Done.')
"
```

Use `python main.py --skip-step0` to prevent automatic weight recalculation for a single run.

---

## Running the Pipeline

### Full pipeline run
```bash
python main.py
```

### Skip feedback/weight update (preserve manual weights)
```bash
python main.py --skip-step0
```

### Resume from an existing Apify dataset
```bash
python resume_from_dataset.py <apify_run_id>
```

### Recover a specific profile manually
```bash
# From scraped_profiles DB
python recover_profile.py "https://www.linkedin.com/in/username"

# From Apify dataset (if not in DB yet)
python recover_profile.py "https://www.linkedin.com/in/username" --run-id <apify_run_id>

# With manual 3PD correction
python recover_profile.py "https://www.linkedin.com/in/username" DoorDash UberEats --run-id <apify_run_id>
```

---

## Utility Scripts

| Script | Purpose |
|--------|---------|
| `setup.py` | One-time setup: create MongoDB collections, seed weights, write sheet headers |
| `seed_reference.py` | Seed reference lists from JSON: `python seed_reference.py indian indian_seeds.json` |
| `resume_from_dataset.py` | Resume pipeline from an Apify run ID (skips step 1) |
| `recover_profile.py` | Manually re-score, enrich, and deliver a specific profile |
| `debug_signalhire.py` | Test SignalHire API for a LinkedIn URL |

---

## GitHub Actions (CI/CD)

The workflow (`.github/workflows/lead_pipeline.yml`) runs the pipeline **10 times daily** (100 profiles per run = 1000 profiles/day total):

| Run | Schedule | Approx. start (IST) |
|-----|----------|------|
| Run 1 | Cron trigger | 00:05 AM |
| Run 2 | 5 min after Run 1 | ~01:35 AM |
| Run 3 | 5 min after Run 2 | ~03:05 AM |
| Run 4 | 5 min after Run 3 | ~04:35 AM |
| Run 5 | 5 min after Run 4 | ~06:05 AM |
| Run 6 | 5 min after Run 5 | ~07:35 AM |
| Run 7 | 5 min after Run 6 | ~09:05 AM |
| Run 8 | 5 min after Run 7 | ~10:35 AM |
| Run 9 | 5 min after Run 8 | ~12:05 PM |
| Run 10 | 5 min after Run 9 | ~01:35 PM |

If any run fails (after 2 retry attempts), subsequent runs are skipped. Each run wraps `python main.py` with `nick-fields/retry@v3` — if the pipeline fails, it retries once automatically (per-attempt timeout: 165 min). Each run's `pipeline.log` is uploaded as a GitHub artifact (14-day retention).

### Required GitHub Secrets

Add these in **Settings > Secrets and variables > Actions**:

| Secret | Value |
|--------|-------|
| `MONGODB_URI` | MongoDB Atlas connection string |
| `ANTHROPIC_API_KEY` | Anthropic API key |
| `APIFY_API_TOKEN` | Apify API token |
| `LINKEDIN_USER_AGENT` | Browser user agent string |
| `SIGNALHIRE_API_KEY` | SignalHire API key |
| `GOOGLE_SHEET_ID` | Google Sheet ID |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Entire JSON key content (not a file path) |
| `LINKEDIN_COOKIES_JSON` | LinkedIn cookies as JSON array |

### Manual trigger

Go to **Actions > Lead Generation Pipeline > Run workflow** in the GitHub repo to trigger manually.

---

## Database Collections

All stored in the `korefi_lead_engine` MongoDB database:

| Collection | Purpose | Key Fields |
|------------|---------|------------|
| `indian_reference` | Confirmed good Indian-origin leads (calibration) | `profile_url`, `full_name`, `icp_score`, `raw_summary` |
| `kerala_reference` | Confirmed good Kerala-origin leads (calibration) | Same as above |
| `indian_weights` | Current Indian signal weights (10 floats summing to 1.0) | Signal name → float |
| `kerala_weights` | Current Kerala signal weights | Same as above |
| `seen_profiles` | All scraped profile URLs (deduplication) | `profile_url` |
| `delivered_profiles` | Profiles already written to Google Sheet | `profile_url`, `date` |
| `scraped_profiles` | Full profile data for all ethnicity-matched profiles | All profile fields |
| `scraper_state` | Per-URL pagination state | `url_id`, `last_page` |

---

## Scoring System

### How scores work

Each profile gets scored 0–100 by Claude using the current signal weights. The score is a weighted sum across 10 signals. Example:

```
restaurant_owner_title: 0.20 × (1.0 if owner/founder) = 20 points
indian_or_kerala_origin: 0.13 × (1.0 if confirmed)    = 13 points
growth_mindset_signals:  0.15 × (0.5 moderate)         =  7.5 points
...
Total: ~55 → qualifies (above MIN_ICP_SCORE of 30)
```

### The feedback loop

1. Sales team marks a lead as "interested" in the Google Sheet `feedback` column
2. Next pipeline run (step 0) picks it up
3. Profile gets added to the reference list with a Claude-generated summary
4. Weights are recalibrated: signals that are common across "interested" profiles get higher weights
5. Future scoring shifts to favor profiles similar to confirmed good leads

This makes the system **self-improving** — the more feedback the sales team provides, the better the scoring becomes.

---

## Troubleshooting

### Anthropic API 529 (Overloaded)
The pipeline retries 3 times with 30s/60s/90s backoff. If all 3 fail, re-run later:
```bash
python resume_from_dataset.py <run_id>
```
Check [status.anthropic.com](https://status.anthropic.com) for ongoing incidents.

### Anthropic API 429 (Rate Limit)
Pipeline retries with 65s/130s/195s backoff. A 5-minute cooldown is built in between step 3b (web search) and step 4 (scoring). For persistent issues, upgrade to Tier 2 ($40 spend = 80k TPM).

### Apify actor times out
Actor timeout is set to 3 hours (10800s). If it times out, partial results are fetched from the dataset. If it fails entirely, the pipeline falls back to delivering previously scored undelivered profiles.

### SignalHire returns no contacts
The API uses `withoutWaterfall: True` (cache-only lookup). If a profile has contacts in the web UI but not via API, the data may not be cached yet. Re-run enrichment later.

### LLM returns invalid JSON
The `extract_json()` utility handles JSON wrapped in markdown fences or reasoning text. If parsing still fails, the batch is retried. Persistent failures are logged and the batch is skipped.

### Google Sheet rows disappear
Check **File > Version history** to restore. The pipeline only appends rows (never deletes). Protect the data range via **Data > Protect sheets and ranges**.

### Pipeline finds 0 new profiles after dedup
All profiles from the selected URL have been seen before. The page automatically advances for next run. To get fresh profiles faster, add more search URLs to `SEARCH_URLS` in `config.py`.

---

## Build Prompt

Use the following prompt to rebuild this system from scratch with an AI coding assistant:

---

**Build a Python-based automated lead generation pipeline for a B2B SaaS company targeting Indian and Kerala-origin independent restaurant owners in the US. The system runs daily via GitHub Actions and delivers scored, enriched leads to a Google Sheet.**

### Core Pipeline (6 steps, executed sequentially)

**Step 0 — Feedback Sync:**
- Read a Google Sheet for rows where the `feedback` column is "interested"
- Look up each profile's full data from a `scraped_profiles` MongoDB collection
- Skip profiles already in the reference list (check `is_in_reference()`)
- Generate a 100-150 word calibration summary for each using Claude Haiku (temperature 0.3)
- Add the profile + summary to `indian_reference` or `kerala_reference` collection based on ethnicity
- Use Claude Haiku to recalculate 10 signal weights based on patterns in the reference list (cap reference at 25 most recent for token efficiency)
- Signal weights must sum to 1.0; normalize if LLM output is off. If recalculation fails, keep existing weights (warn, don't crash)
- Signals: age_under_45, location_tier1_city, restaurant_owner_title, third_party_delivery_listed, small_business_scale, tech_savvy_signals, growth_mindset_signals, indian_or_kerala_origin, connections_count, industry_food_and_beverage

**Step 1 — Scrape:**
- Maintain a list of 10 LinkedIn Sales Navigator search URLs in config, each with a unique string ID
- Each URL tracks its own page state in a `scraper_state` MongoDB collection: `{url_id: "...", last_page: N}`
- Each run picks a RANDOM URL (not sequential rotation)
- Call the Apify `curious_coder/linkedin-sales-navigator-search-scraper` actor with residential proxies, deep scrape enabled, 200 count, configurable start page
- Handle TIMED-OUT status by fetching partial results from the dataset
- Deduplicate against a `seen_profiles` MongoDB collection (mark URLs as seen after each scrape)
- Advance the selected URL's page by `SCRAPE_COUNT / 25` after each run. Reset to page 1 if page exceeds 100 (LinkedIn Sales Navigator cap)
- If all profiles are duplicates, advance the page anyway

**Step 2 — Preprocess:**
- Normalize raw Apify output into a clean dict: full_name, profile_url, location, job_title, company_name, industry, connections, languages, skills, ug_school_name, ug_graduation_year, estimated_age, raw_education, raw_summary, current_position_description, scraper_email, scraper_phone
- Estimate age from undergraduate graduation year (year + 22). Filter postgrad/high school entries
- Handle multiple possible field names from the Apify actor (e.g., `publicUrl` vs `profileUrl`, `fullName` vs `full_name`)

**Step 3 — Ethnicity Classification:**
- Pre-filter: only keep profiles with US location (keyword match against US cities/states)
- Use Claude Haiku to classify each profile as "kerala" (South Indian: Kerala, Tamil Nadu, AP, Telangana, Karnataka), "indian" (North/Central India), or "other"
- Send these fields per profile: profile_url, full_name, location, ug_school_name, languages, raw_summary
- Batch size: 20 profiles per LLM call
- Cross-validate: only accept results where the profile_url was in the input batch
- Use `extract_json()` to handle LLM responses wrapped in markdown fences
- Attach `ethnicity` label ("indian" or "kerala") to each profile

**Step 3b — 3PD Platform Verification:**
- Use Claude Sonnet with the web search tool enabled to check DoorDash, UberEats, Grubhub presence
- Search query must include BOTH restaurant name AND city for disambiguation
- Only mark verified=true if the listing matches name AND location. If unsure, default to unverified
- Batch size: 10 restaurants per call, 65s delay between batches
- Attach `third_party_verified` (bool) and `third_party_platforms` (list) to each profile
- After 3PD verification, persist ALL ethnicity-matched profiles to `scraped_profiles` MongoDB (not just shortlisted ones — enables future recovery)
- Wait 5 minutes after all 3PD batches complete before proceeding to scoring (rate limit cooldown)

**Step 4 — ICP Scoring:**
- Use Claude Sonnet (no web search) to score each profile 0–100
- Pass per profile: profile_url, full_name, location, job_title, company_name, industry, connections, languages, skills, estimated_age, raw_summary (first 500 chars), experience (up to 8 entries: position + company + current flag), third_party_verified, third_party_platforms
- Also pass: current signal weights, up to 10 reference profiles for calibration
- Score batch size: 10 profiles per LLM call
- Scoring emphasis: restaurant ownership is the PRIMARY qualifier — scan ALL experience entries. Unverified 3PD is neutral (not negative). Age is a minor signal. Chain/franchise owners (10+ outlets, multi-country, corporate titles) should score 20-40 regardless of other signals
- Filter by MIN_ICP_SCORE (30), filter already-delivered profiles, sort by score descending, return top TARGET_INDIAN (20) and top TARGET_KERALA (20)

**Step 5 — SignalHire Enrichment:**
- Call SignalHire API (`/api/v1/candidate/search`) with `withoutWaterfall: True` for each profile
- Parse `candidate.contacts[]` array — filter by `type == "email"` and `type == "phone"` to extract first match of each
- 1-second delay between calls. If `credits_are_over` status, stop immediately
- Attach `signalhire_email` and `signalhire_phone` to each profile

**Step 6 — Google Sheets Delivery:**
- Write profiles to a "Leads" tab with columns: date, full_name, location, restaurant_name, profile_url, scraper_email, scraper_phone, signalhire_email, signalhire_phone, ethnicity, icp_score, match_reason, 3pd_platform, profile_summary, feedback
- Use gspread `append_rows()` — never overwrite existing data
- Mark each profile in `delivered_profiles` MongoDB collection

### LLM Utility Module

- Wrapper for Anthropic API with retry logic:
  - Rate limit (429): retry 3× with 65s/130s/195s waits
  - Overloaded (529): retry 3× with 30s/60s/90s waits
  - Other API errors: raise immediately
- `extract_json()`: regex to find JSON inside markdown fences (` ```json ... ``` `) or return raw string
- Two functions: `call_llm()` (basic) and `call_llm_with_web_search()` (beta endpoint with web search tool)
- Temperature 0.0 for all structured JSON tasks, 0.3 for prose generation

### Database Module

- MongoDB wrapper with lazy connection (connect on first use, ping to verify)
- Database name: `korefi_lead_engine`
- Functions: get_collection, upsert_profile, get_all, get_weights, set_weights, is_seen, mark_seen, is_delivered, mark_delivered, add_to_reference, save_scraped_profile, get_scraped_profile, is_in_reference
- Default equal weights (all 0.10) as fallback if no weights document exists

### Sheets Module

- Google Sheets via gspread + Google Service Account credentials
- Functions: get_sheet_client, append_rows, get_all_rows_by_feedback, write_headers, ensure_leads_tab, create_sheet_with_headers
- `GOOGLE_SERVICE_ACCOUNT_JSON` env var contains the raw JSON content (not a file path) — parse with `json.loads()`

### Configuration

- All secrets from environment variables (loaded via python-dotenv)
- Scoring model: Claude Sonnet 4.6, Weight model: Claude Haiku 4.5
- 10 Sales Navigator search URLs with string IDs for independent page tracking
- Targets: 20 Indian + 20 Kerala per run, 200 profiles scraped per run, minimum ICP score 30

### Error Handling

- Step 0 weight failure: warn and keep existing weights (don't crash)
- Step 1 scraper failure: fall back to delivering previously scored undelivered profiles from `scraped_profiles`
- Step 1 actor timeout: fetch partial results from dataset
- Each step wraps in try/except with traceback logging. Fatal steps call sys.exit(1)
- LLM JSON parsing: always use `extract_json()` before `json.loads()` to handle markdown fences

### Fallback Delivery

If the scraper fails entirely (ScraperException), the pipeline attempts fallback delivery:
- Pull all profiles from `scraped_profiles` where score >= MIN_ICP_SCORE and ethnicity is indian/kerala and not in `delivered_profiles`
- Re-enrich profiles that had no SignalHire data on first run
- Write to Google Sheet

### GitHub Actions Workflow

- Scheduled at 20:30 UTC daily (02:00 IST)
- 3 sequential jobs: run-1, run-2 (needs run-1 + 1hr sleep), run-3 (needs run-2 + 1hr sleep)
- Each job: checkout, setup Python 3.12, install requirements, run main.py
- All secrets passed as environment variables
- Upload pipeline.log as artifact (14-day retention) for each run, even on failure
- Timeout: 300 minutes for run-1, 360 minutes for run-2 and run-3 (includes sleep)

### Utility Scripts

- `setup.py`: One-time MongoDB collection creation + weight seeding + Google Sheet header setup
- `seed_reference.py`: CLI to seed reference collections from JSON files
- `resume_from_dataset.py`: Resume pipeline from step 2 onwards using an existing Apify run ID
- `recover_profile.py`: Manually fetch a profile from DB or Apify dataset, optionally correct 3PD data, re-score, enrich, and force-deliver to sheet. Supports `--run-id` flag to fetch from Apify if not in DB

### Key Design Decisions

- Ethnicity classification and scoring are separate LLM calls to keep prompts focused and reduce hallucination
- 3PD verification is a separate step (step 3b) from scoring (step 4) to minimize token usage — web search injects ~150k tokens per call
- 5-minute cooldown between step 3b and step 4 to clear the Anthropic rate limit window (30k TPM at Tier 1)
- All ethnicity-matched profiles are saved to DB after step 3b (not just shortlisted) so they can be recovered without the Apify run ID
- Signal weights are recalculated from the reference list every run, creating a self-improving feedback loop
- Search URLs use random selection with per-URL page tracking — avoids sequential exhaustion and provides geographic diversity across runs

---
