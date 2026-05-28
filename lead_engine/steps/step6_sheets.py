import logging
from datetime import date
from utils import db, sheets

logger = logging.getLogger(__name__)

PROFILE_SUMMARY_MAX_LEN = 300


def _build_row(profile: dict, today: str) -> list:
    platforms = profile.get("third_party_platforms") or []
    platform_str = ", ".join(platforms) if platforms else "Not verified"
    summary = (profile.get("raw_summary") or "")[:PROFILE_SUMMARY_MAX_LEN]

    return [
        today,
        profile.get("full_name", ""),
        profile.get("location", ""),
        profile.get("company_name", ""),
        profile.get("profile_url", ""),
        profile.get("scraper_email", ""),
        profile.get("scraper_phone", ""),
        profile.get("signalhire_email", ""),
        profile.get("signalhire_phone", ""),
        profile.get("ethnicity", ""),
        profile.get("icp_score", ""),
        profile.get("match_reason", ""),
        platform_str,
        summary,
        "",  # feedback — filled manually by sales team
    ]


def run(profiles: list):
    logger.info("[Step 6] Writing %d profiles to Google Sheet.", len(profiles))
    today = date.today().strftime("%Y-%m-%d")

    # Attach ethnicity label (propagated from step3/step4 via the combined list)
    # The list from main.py is top_indian + top_kerala; ethnicity must already be set.
    rows = []
    delivered = []
    for profile in profiles:
        if not profile.get("ethnicity"):
            logger.warning(
                "Profile %s missing 'ethnicity' field — skipping sheet write.",
                profile.get("profile_url"),
            )
            continue
        rows.append(_build_row(profile, today))
        delivered.append(profile["profile_url"])

    if rows:
        sheets.append_rows(rows)

    for url in delivered:
        db.mark_delivered(url, today)

    logger.info(
        "[Step 6] Done. %d profiles written to sheet and marked delivered.", len(rows)
    )
