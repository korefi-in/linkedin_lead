"""
One-off script: resume pipeline from an existing Apify dataset run.
Usage: python resume_from_dataset.py <run_id>
"""
import sys
import os
import logging
import traceback

sys.path.insert(0, os.path.dirname(__file__))

from apify_client import ApifyClient
from steps import step2_preprocess, step3_ethnicity, step3b_verify_3pd, step4_score, step5_signalhire, step6_sheets
from utils import db
from config import APIFY_API_TOKEN, ETHNICITY_INDIAN, ETHNICITY_KERALA, MIN_ICP_SCORE

log_formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
stream_handler = logging.StreamHandler(sys.stdout)
stream_handler.setFormatter(log_formatter)
root_logger.addHandler(stream_handler)
file_handler = logging.FileHandler("pipeline.log", encoding="utf-8")
file_handler.setFormatter(log_formatter)
root_logger.addHandler(file_handler)

logger = logging.getLogger("resume")


def main(run_id: str):
    logger.info("Fetching dataset from Apify run: %s", run_id)
    client = ApifyClient(APIFY_API_TOKEN)

    run_info = client.run(run_id).get()
    dataset_id = (run_info or {}).get("defaultDatasetId")
    if not dataset_id:
        logger.error("Could not find defaultDatasetId for run %s", run_id)
        sys.exit(1)

    raw_items = list(client.dataset(dataset_id).iterate_items())
    logger.info("Fetched %d raw profiles from dataset.", len(raw_items))

    if not raw_items:
        logger.error("Dataset is empty.")
        sys.exit(1)

    # Step 2
    preprocessed = step2_preprocess.run(raw_items)
    if not preprocessed:
        logger.info("No valid profiles after preprocessing.")
        sys.exit(0)

    # Step 3
    indian_profiles, kerala_profiles = step3_ethnicity.run(preprocessed)
    for p in indian_profiles:
        p["ethnicity"] = ETHNICITY_INDIAN
    for p in kerala_profiles:
        p["ethnicity"] = ETHNICITY_KERALA

    # Step 3b
    all_ethnic = indian_profiles + kerala_profiles
    step3b_verify_3pd.run(all_ethnic)

    # Persist all ethnicity-matched profiles so they can be recovered without the Apify run ID
    for p in all_ethnic:
        try:
            db.save_scraped_profile(p)
        except Exception as e:
            logger.warning("Pre-save failed for %s: %s", p.get("profile_url"), e)
    logger.info("Pre-saved %d ethnicity-matched profiles to DB.", len(all_ethnic))

    # Cooldown — web search in step 3b injects large page content (~150k+ tokens).
    # At 30k TPM, need ~5 minutes for the window to clear before scoring.
    import time
    logger.info("Waiting 5 minutes for rate limit window to reset before scoring.")
    time.sleep(300)

    # Step 4
    top_indian, top_kerala = step4_score.run(indian_profiles, kerala_profiles)
    all_shortlisted = top_indian + top_kerala
    if not all_shortlisted:
        logger.info("No profiles met the scoring threshold.")
        sys.exit(0)

    # Step 5
    all_shortlisted = step5_signalhire.run(all_shortlisted)

    # Persist
    for p in all_shortlisted:
        try:
            db.save_scraped_profile(p)
        except Exception as e:
            logger.warning("Failed to save profile %s: %s", p.get("profile_url"), e)

    # Step 6
    step6_sheets.run(all_shortlisted)

    logger.info(
        "Done. Delivered %d profiles (%d Indian, %d Kerala).",
        len(all_shortlisted), len(top_indian), len(top_kerala),
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python resume_from_dataset.py <apify_run_id>")
        sys.exit(1)
    main(sys.argv[1])
