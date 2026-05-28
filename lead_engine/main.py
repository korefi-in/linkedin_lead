"""
Orchestrator — runs the full lead generation pipeline steps 0–6 in sequence.
"""
import sys
import os
import logging
import traceback

# Allow all step/util imports to find config and siblings
sys.path.insert(0, os.path.dirname(__file__))

from steps import (
    step0_feedback,
    step1_scrape,
    step2_preprocess,
    step3_ethnicity,
    step3b_verify_3pd,
    step4_score,
    step5_signalhire,
    step6_sheets,
)
from steps.step1_scrape import ScraperException
from utils import db
from config import ETHNICITY_INDIAN, ETHNICITY_KERALA, MIN_ICP_SCORE

# --- Logging setup ---
log_formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)

file_handler = logging.FileHandler("pipeline.log", encoding="utf-8")
file_handler.setFormatter(log_formatter)
root_logger.addHandler(file_handler)

stream_handler = logging.StreamHandler(sys.stdout)
stream_handler.setFormatter(log_formatter)
root_logger.addHandler(stream_handler)

logger = logging.getLogger("main")


def _get_fallback_profiles() -> list:
    """Pull previously scored, undelivered profiles from scraped_profiles."""
    logger.info("Fetching fallback profiles (previously scored, not yet delivered).")
    delivered_col = db.get_collection("delivered_profiles")
    delivered_urls = {d["profile_url"] for d in delivered_col.find({}, {"profile_url": 1})}

    all_scraped = list(db.get_collection("scraped_profiles").find({}, {"_id": 0}))
    fallback = [
        p for p in all_scraped
        if p.get("profile_url") not in delivered_urls
        and p.get("icp_score", 0) >= MIN_ICP_SCORE
        and p.get("ethnicity") in (ETHNICITY_INDIAN, ETHNICITY_KERALA)
    ]
    fallback.sort(key=lambda x: x.get("icp_score", 0), reverse=True)
    logger.info(
        "Fallback pool: %d previously scored, undelivered profiles (score >= %d).",
        len(fallback), MIN_ICP_SCORE,
    )
    return fallback


def _deliver_fallback():
    profiles = _get_fallback_profiles()
    if not profiles:
        logger.info("No fallback profiles available. Nothing to deliver today.")
        return

    # Re-enrich only profiles that had no contact data on the first run
    needs_enrichment = [
        p for p in profiles
        if not p.get("signalhire_email") and not p.get("signalhire_phone")
    ]
    if needs_enrichment:
        logger.info(
            "Re-enriching %d fallback profiles with no prior contact data.",
            len(needs_enrichment),
        )
        try:
            step5_signalhire.run(needs_enrichment)
        except Exception as e:
            logger.warning("Fallback SignalHire enrichment failed: %s", e)

    try:
        step6_sheets.run(profiles)
    except Exception as e:
        logger.error("Fallback delivery failed: %s\n%s", e, traceback.format_exc())


def run_pipeline():
    logger.info("=" * 60)
    logger.info("Pipeline run started.")

    # Step 0 — Feedback sync + weight update (skippable via --skip-step0)
    if "--skip-step0" in sys.argv:
        logger.info("Skipping Step 0 (feedback + weight update) — manual weights will be preserved.")
    else:
        try:
            step0_feedback.run()
        except Exception as e:
            logger.error("Step 0 (feedback) failed: %s\n%s", e, traceback.format_exc())
            sys.exit(1)

    # Step 1 — Scrape
    try:
        raw_profiles = step1_scrape.run()
    except ScraperException as e:
        logger.warning("Scraper failed: %s. Attempting fallback delivery.", e)
        _deliver_fallback()
        return

    if not raw_profiles:
        logger.info("No new profiles after scrape. Exiting.")
        sys.exit(0)

    # Step 2 — Preprocess
    try:
        preprocessed = step2_preprocess.run(raw_profiles)
    except Exception as e:
        logger.error("Step 2 (preprocess) failed: %s\n%s", e, traceback.format_exc())
        sys.exit(1)

    if not preprocessed:
        logger.info("No valid profiles after preprocessing. Exiting.")
        sys.exit(0)

    # Step 3 — Ethnicity + 3PD
    try:
        indian_profiles, kerala_profiles = step3_ethnicity.run(preprocessed)
    except Exception as e:
        logger.error("Step 3 (ethnicity) failed: %s\n%s", e, traceback.format_exc())
        sys.exit(1)

    # Attach ethnicity label so step6 can write it to the sheet
    for p in indian_profiles:
        p["ethnicity"] = ETHNICITY_INDIAN
    for p in kerala_profiles:
        p["ethnicity"] = ETHNICITY_KERALA

    # Step 3b — Verify 3PD platform presence
    all_ethnic = indian_profiles + kerala_profiles
    try:
        step3b_verify_3pd.run(all_ethnic)
    except Exception as e:
        logger.error("Step 3b (3PD verify) failed: %s\n%s", e, traceback.format_exc())
        sys.exit(1)

    # Persist all ethnicity-matched profiles now so they can be recovered later
    # even if they score below the threshold. Enriched data is upserted on top later.
    _pre_saved = 0
    for p in all_ethnic:
        try:
            db.save_scraped_profile(p)
            _pre_saved += 1
        except Exception as e:
            logger.warning("Pre-save failed for %s: %s", p.get("profile_url"), e)
    logger.info("Pre-saved %d ethnicity-matched profiles to DB.", _pre_saved)

    # Cooldown — web search in step 3b injects large page content (~150k+ tokens).
    # At 30k TPM, need ~5 minutes for the window to clear before scoring.
    import time
    logger.info("Waiting 5 minutes for rate limit window to reset before scoring.")
    time.sleep(300)

    # Step 4 — Score + Shortlist
    try:
        top_indian, top_kerala = step4_score.run(indian_profiles, kerala_profiles)
    except Exception as e:
        logger.error("Step 4 (scoring) failed: %s\n%s", e, traceback.format_exc())
        sys.exit(1)

    all_shortlisted = top_indian + top_kerala
    if not all_shortlisted:
        logger.info("No profiles met the scoring threshold. Exiting.")
        sys.exit(0)

    # Step 5 — Enrich with SignalHire
    try:
        all_shortlisted = step5_signalhire.run(all_shortlisted)
    except Exception as e:
        logger.error("Step 5 (signalhire) failed: %s\n%s", e, traceback.format_exc())
        sys.exit(1)

    # Persist shortlisted profiles so the feedback loop can retrieve full data
    _saved, _failed = 0, 0
    for p in all_shortlisted:
        try:
            db.save_scraped_profile(p)
            _saved += 1
        except Exception as e:
            _failed += 1
            logger.warning("Failed to save scraped profile %s: %s", p.get("profile_url"), e)
    if _failed:
        logger.warning("Scraped profile persistence: %d saved, %d failed.", _saved, _failed)
    else:
        logger.info("Scraped profile persistence: %d saved.", _saved)

    # Step 6 — Write to Google Sheet
    try:
        step6_sheets.run(all_shortlisted)
    except Exception as e:
        logger.error("Step 6 (sheets) failed: %s\n%s", e, traceback.format_exc())
        sys.exit(1)

    logger.info(
        "Pipeline complete. Delivered %d profiles (%d Indian, %d Kerala).",
        len(all_shortlisted), len(top_indian), len(top_kerala),
    )
    logger.info("=" * 60)


if __name__ == "__main__":
    run_pipeline()
