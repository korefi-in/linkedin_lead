"""
One-off: manually correct 3PD data for a profile, re-score, enrich, and deliver.
Usage: python recover_profile.py <linkedin_url> [platform1 ...] [--run-id <apify_run_id>]
Examples:
  python recover_profile.py https://www.linkedin.com/in/vivek-jain-4735b4b DoorDash --run-id abc123
  python recover_profile.py https://www.linkedin.com/in/rikesshpatel --run-id abc123
"""
import sys
import os
import logging

sys.path.insert(0, os.path.dirname(__file__))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("recover")

from utils import db
from steps import step2_preprocess, step3_ethnicity, step4_score, step5_signalhire, step6_sheets
from config import APIFY_API_TOKEN, ETHNICITY_INDIAN, ETHNICITY_KERALA


def _fetch_from_apify(run_id: str, profile_url: str) -> dict | None:
    from apify_client import ApifyClient
    client = ApifyClient(APIFY_API_TOKEN)
    run_info = client.run(run_id).get()
    if hasattr(run_info, "default_dataset_id"):
        dataset_id = run_info.default_dataset_id
    elif isinstance(run_info, dict):
        dataset_id = run_info.get("defaultDatasetId")
    else:
        dataset_id = None
    if not dataset_id:
        logger.error("Could not find dataset for run %s", run_id)
        return None
    logger.info("Searching dataset %s for %s ...", dataset_id, profile_url)
    for item in client.dataset(dataset_id).iterate_items():
        url = (
            item.get("publicUrl")
            or item.get("linkedInUrl")
            or item.get("profile_url")
            or item.get("profileUrl")
            or item.get("url")
            or ""
        )
        if url.rstrip("/") == profile_url.rstrip("/"):
            return item
    return None


def main(profile_url: str, platforms: list, run_id: str | None):
    col = db.get_collection("scraped_profiles")
    profile = col.find_one({"profile_url": profile_url}, {"_id": 0})

    if not profile:
        if not run_id:
            logger.error(
                "Profile not found in scraped_profiles. "
                "Re-run with --run-id <apify_run_id> to fetch from the original dataset."
            )
            sys.exit(1)

        raw = _fetch_from_apify(run_id, profile_url)
        if not raw:
            logger.error("Profile not found in Apify dataset either.")
            sys.exit(1)

        preprocessed = step2_preprocess.run([raw])
        if not preprocessed:
            logger.error("Profile failed preprocessing.")
            sys.exit(1)

        indian, kerala = step3_ethnicity.run(preprocessed)
        if indian:
            profile = indian[0]
            profile["ethnicity"] = ETHNICITY_INDIAN
        elif kerala:
            profile = kerala[0]
            profile["ethnicity"] = ETHNICITY_KERALA
        else:
            # Ethnicity not detected — assume indian and proceed
            profile = preprocessed[0]
            profile["ethnicity"] = ETHNICITY_INDIAN
            logger.warning("Ethnicity not detected — defaulting to indian.")

        logger.info("Fetched from Apify: %s (%s)", profile.get("full_name"), profile_url)

    logger.info("Found: %s (%s)", profile.get("full_name"), profile_url)

    # Ensure 3PD fields exist so scoring doesn't KeyError on missing keys
    profile.setdefault("third_party_verified", False)
    profile.setdefault("third_party_platforms", [])

    # Always persist the full profile so step 0 can find it if marked interested
    db.save_scraped_profile(profile)

    # Update 3PD data if platforms were specified; otherwise leave existing values
    if platforms:
        profile["third_party_verified"] = True
        profile["third_party_platforms"] = platforms
        col.update_one({"profile_url": profile_url}, {"$set": {
            "third_party_verified": True,
            "third_party_platforms": platforms,
        }}, upsert=True)
        logger.info("Updated 3PD: verified=True, platforms=%s", platforms)
    else:
        logger.info("No platforms specified — keeping existing 3PD data and forcing delivery.")

    # Remove from delivered so it can be re-scored and re-delivered
    db.get_collection("delivered_profiles").delete_one({"profile_url": profile_url})

    # Re-score
    ethnicity = profile.get("ethnicity", "indian")
    if ethnicity == "kerala":
        _, top = step4_score.run([], [profile])
    else:
        top, _ = step4_score.run([profile], [])

    if not top:
        logger.warning("Profile did not meet scoring threshold after correction. Forcing delivery anyway.")
        top = [profile]

    logger.info("Score after 3PD correction: %d", top[0].get("icp_score", 0))

    # Enrich
    top = step5_signalhire.run(top)

    # Deliver
    step6_sheets.run(top)
    logger.info("Done. Profile delivered to sheet.")


if __name__ == "__main__":
    args = sys.argv[1:]
    run_id = None
    if "--run-id" in args:
        idx = args.index("--run-id")
        if idx + 1 >= len(args):
            print("--run-id requires a value")
            sys.exit(1)
        run_id = args[idx + 1]
        args = args[:idx] + args[idx + 2:]

    if len(args) < 1:
        print("Usage: python recover_profile.py <linkedin_url> [platform1 ...] [--run-id <apify_run_id>]")
        sys.exit(1)

    main(args[0], args[1:], run_id)
