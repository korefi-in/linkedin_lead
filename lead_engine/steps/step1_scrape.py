import logging
import random
from apify_client import ApifyClient
from utils import db
from config import (
    APIFY_API_TOKEN, APIFY_ACTOR_ID,
    LINKEDIN_USER_AGENT, SCRAPE_COUNT, SEARCH_URLS,
    load_linkedin_cookies,
)

logger = logging.getLogger(__name__)

ACTOR_TIMEOUT_SECS = 10800  # 3 hours — worst case: 200 profiles × 45s max delay = 9000s
LINKEDIN_PAGE_SIZE = 25    # Sales Navigator shows 25 results per page
SALES_NAV_PAGE_LIMIT = 100 # LinkedIn caps browsing at 100 pages (~2500 results)


class ScraperException(Exception):
    pass


def _migrate_legacy_state():
    """One-time migration: old single-doc state with {last_url_index, last_page}
    becomes per-URL docs keyed by url_id."""
    col = db.get_collection("scraper_state")
    legacy = col.find_one({"last_url_index": {"$exists": True}}, {"_id": 1, "last_url_index": 1, "last_page": 1})
    if legacy is None:
        return
    # Map the legacy index to the new url_id. Index 0 was the broad URL.
    legacy_index = legacy.get("last_url_index", 0)
    legacy_page = legacy.get("last_page", 1)
    if 0 <= legacy_index < len(SEARCH_URLS):
        legacy_url_id = SEARCH_URLS[legacy_index]["id"]
        col.update_one(
            {"url_id": legacy_url_id},
            {"$set": {"url_id": legacy_url_id, "last_page": legacy_page}},
            upsert=True,
        )
        logger.info("Migrated legacy scraper state to url_id=%s, last_page=%d", legacy_url_id, legacy_page)
    col.delete_one({"_id": legacy["_id"]})


def _get_url_state(url_id: str) -> int:
    """Return the next page to scrape for a given URL id. Defaults to 1."""
    col = db.get_collection("scraper_state")
    doc = col.find_one({"url_id": url_id}, {"_id": 0, "last_page": 1})
    if doc is None:
        return 1
    page = doc.get("last_page", 1)
    if page > SALES_NAV_PAGE_LIMIT:
        logger.info("URL %s exceeded page limit (%d) — resetting to page 1.", url_id, page)
        return 1
    return page


def _save_url_state(url_id: str, page: int):
    col = db.get_collection("scraper_state")
    col.update_one(
        {"url_id": url_id},
        {"$set": {"url_id": url_id, "last_page": page}},
        upsert=True,
    )


def run() -> list:
    logger.info("[Step 1] Starting Apify scrape.")

    if not SEARCH_URLS:
        raise ScraperException("SEARCH_URLS is empty. Add Sales Navigator URLs to config.py.")
    for entry in SEARCH_URLS:
        if not isinstance(entry, dict) or "id" not in entry or "url" not in entry:
            raise ScraperException(
                "SEARCH_URLS entries must be dicts with 'id' and 'url' keys."
            )

    _migrate_legacy_state()

    # Pick a URL for this run, weighted by each entry's `weight` field (default 1)
    weights = [entry.get("weight", 1) for entry in SEARCH_URLS]
    selected = random.choices(SEARCH_URLS, weights=weights, k=1)[0]
    url_id = selected["id"]
    selected_url = selected["url"]
    page = _get_url_state(url_id)

    logger.info(
        "Selected URL id=%s (weight=%d), page=%d: %s",
        url_id, selected.get("weight", 1), page, selected_url,
    )

    try:
        cookies = load_linkedin_cookies()
    except Exception as e:
        raise ScraperException(f"Failed to load LinkedIn cookies: {e}")

    client = ApifyClient(APIFY_API_TOKEN)

    actor_input = {
        "searchUrl": selected_url,
        "cookie": cookies,
        "userAgent": LINKEDIN_USER_AGENT,
        "deepScrape": True,
        "count": SCRAPE_COUNT,
        "startPage": page,
        "minDelay": 8,
        "maxDelay": 45,
        "stopOnRateLimit": False,
        "timeoutSecs": ACTOR_TIMEOUT_SECS,  # Pass timeout via input as a fallback
        "proxy": {
            "useApifyProxy": True,
            "apifyProxyGroups": ["RESIDENTIAL"],
        },
    }

    # Start actor and block until completion (up to ACTOR_TIMEOUT_SECS)
    logger.info("Starting Apify actor (timeout: %ds).", ACTOR_TIMEOUT_SECS)
    try:
        try:
            run_info = client.actor(APIFY_ACTOR_ID).call(
                run_input=actor_input,
                timeout_secs=ACTOR_TIMEOUT_SECS,
            )
        except TypeError as te:
            # Newer apify-client versions don't accept timeout_secs on call().
            # Fall back to calling without it — the actor's server-side default timeout applies.
            if "timeout_secs" in str(te) or "unexpected keyword" in str(te):
                logger.warning(
                    "apify-client doesn't accept timeout_secs — calling without it. "
                    "Actor will use its default Apify timeout."
                )
                run_info = client.actor(APIFY_ACTOR_ID).call(run_input=actor_input)
            else:
                raise
    except Exception as e:
        raise ScraperException(f"Apify actor call failed: {e}")

    # Normalize Pydantic Run object → dict so we can use dict access consistently.
    # Newer apify-client returns Pydantic models; older versions return dicts.
    if run_info is None:
        run_dict = {}
    elif hasattr(run_info, "model_dump"):
        run_dict = run_info.model_dump(by_alias=True)  # Pydantic v2
    elif hasattr(run_info, "dict"):
        run_dict = run_info.dict(by_alias=True)  # Pydantic v1
    elif isinstance(run_info, dict):
        run_dict = run_info
    else:
        run_dict = {}

    status = run_dict.get("status", "UNKNOWN")
    logger.info("Actor finished with status: %s. Run ID: %s", status, run_dict.get("id"))

    if status == "TIMED-OUT":
        logger.warning("Actor timed out — fetching partial results from dataset.")
    elif status != "SUCCEEDED":
        error_msg = run_dict.get("errorMessage") or run_dict.get("statusMessage") or "No error message."
        raise ScraperException(f"Actor run did not succeed. Status: {status}. Error: {error_msg}")

    # Fetch results
    dataset_id = run_dict.get("defaultDatasetId") or run_dict.get("default_dataset_id")
    if not dataset_id:
        raise ScraperException("Actor run returned no defaultDatasetId.")

    try:
        raw_items = list(client.dataset(dataset_id).iterate_items())
    except Exception as e:
        raise ScraperException(f"Failed to fetch dataset: {e}")

    logger.info("Actor returned %d raw profiles.", len(raw_items))

    if not raw_items:
        if page >= SALES_NAV_PAGE_LIMIT:
            logger.info("0 profiles returned at page %d for %s — page limit reached. Resetting to page 1.", page, url_id)
            _save_url_state(url_id, 1)
            return []
        raise ScraperException(
            "Actor succeeded but returned 0 profiles. "
            "Check li_at cookie validity and search URL."
        )

    # Dedup against seen_profiles
    new_profiles = []
    for item in raw_items:
        url = item.get("publicUrl") or item.get("profileUrl") or ""
        if not url:
            logger.warning("Skipping profile with no URL.")
            continue
        if db.is_seen(url):
            logger.debug("Skipping already-seen profile: %s", url)
            continue
        db.mark_seen(url)
        new_profiles.append(item)

    logger.info(
        "%d new profiles after dedup (%d already-seen skipped).",
        len(new_profiles), len(raw_items) - len(new_profiles),
    )

    pages_per_run = max(1, SCRAPE_COUNT // LINKEDIN_PAGE_SIZE)
    next_page = page + pages_per_run
    if next_page > SALES_NAV_PAGE_LIMIT:
        next_page = 1
        logger.info("URL %s reached page limit — resetting to page 1 for next cycle.", url_id)

    if not new_profiles:
        logger.warning("All fetched profiles for %s were duplicates. Advancing page anyway.", url_id)
        _save_url_state(url_id, next_page)
        return []

    # Advance this URL's page state only after a successful run with new results
    _save_url_state(url_id, next_page)

    logger.info("[Step 1] Scrape complete for %s. Returning %d new profiles.", url_id, len(new_profiles))
    return new_profiles
