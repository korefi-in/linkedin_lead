import json
import logging
from utils import db, sheets, llm
from config import (
    WEIGHT_MODEL, FEEDBACK_INTERESTED,
    ETHNICITY_INDIAN, ETHNICITY_KERALA,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Weight update
# ---------------------------------------------------------------------------

WEIGHT_SYSTEM_PROMPT = (
    "You are updating signal weights for a lead scoring system that identifies "
    "South Indian restaurant owners in the US who are good ICP matches. "
    "The 'kerala' category includes owners from Kerala (highest priority), Tamil Nadu, "
    "Andhra Pradesh, Telangana, and Karnataka. The 'indian' category covers North and "
    "Central Indian origin (Punjab, Gujarat, Maharashtra, UP, Delhi, Bengal, etc.)."
)

WEIGHT_PROMPT_TEMPLATE = """Here is the current reference list of profiles that the team has marked as "interested" (good matches):
{reference_list_json}

Based on patterns in these profiles, assign a weight (0.0 to 1.0) to each of the following signals.
Signals that appear more consistently in these profiles should get higher weights.
Weights must sum exactly to 1.0.

Important note on location_tier1_city: All profiles in this system are already filtered to be US-based.
The location_tier1_city signal only measures whether they are in a major metro (NYC, SF, LA, Chicago, Houston, Dallas).
Do NOT assign a high weight to this signal simply because good matches happen to be in major cities —
being in a smaller US city is equally acceptable and should not be treated as a negative signal.

Signals:
- age_under_45
- location_tier1_city
- restaurant_owner_title
- third_party_delivery_listed
- small_business_scale
- tech_savvy_signals
- growth_mindset_signals
- indian_or_kerala_origin
- connections_count
- industry_food_and_beverage

Do NOT fabricate or hallucinate any data. Only use information explicitly provided in the input.
Return ONLY a valid JSON object with these exact keys and float values. No explanation. No markdown. No extra text."""

SIGNAL_KEYS = [
    "age_under_45", "location_tier1_city", "restaurant_owner_title",
    "third_party_delivery_listed", "small_business_scale", "tech_savvy_signals",
    "growth_mindset_signals", "indian_or_kerala_origin", "connections_count",
    "industry_food_and_beverage",
]

# Hard ceilings applied AFTER the LLM returns weights. Prevents over-fitting on
# signals that happen to be common in the reference list but should stay low-impact.
# Reference profiles all have verified 3PD and tend to be younger — without these
# caps, the LLM keeps pushing 3PD and age weights up on every run.
WEIGHT_CAPS = {
    "third_party_delivery_listed": 0.08,
    "age_under_45": 0.05,
}


def _clamp_weights(weights: dict) -> dict:
    """Cap specific signals at their max value; redistribute excess to uncapped signals."""
    clamped = dict(weights)
    excess = 0.0

    for signal, cap in WEIGHT_CAPS.items():
        original = clamped.get(signal, 0)
        if original > cap:
            excess += original - cap
            clamped[signal] = cap
            logger.info("Clamped '%s' from %.4f to %.4f (cap).", signal, original, cap)

    if excess > 0:
        uncapped_signals = [s for s in SIGNAL_KEYS if s not in WEIGHT_CAPS]
        uncapped_total = sum(clamped[s] for s in uncapped_signals)
        if uncapped_total > 0:
            for s in uncapped_signals:
                clamped[s] += excess * (clamped[s] / uncapped_total)
            logger.info("Redistributed %.4f excess weight to %d uncapped signals.", excess, len(uncapped_signals))

    return clamped


def _update_weights_for_ethnicity(ethnicity: str):
    collection_name = f"{ethnicity}_reference"
    weights_collection = f"{ethnicity}_weights"

    reference = db.get_all(collection_name)
    if not reference:
        logger.info("Reference list for '%s' is empty — skipping weight update.", ethnicity)
        return

    capped = reference[-25:]
    if len(reference) > 25:
        logger.info("Reference list capped at 25 (total: %d) for weight update.", len(reference))

    prompt = WEIGHT_PROMPT_TEMPLATE.format(
        reference_list_json=json.dumps(capped, indent=2)
    )

    raw = llm.call_llm(prompt, system_prompt=WEIGHT_SYSTEM_PROMPT, model=WEIGHT_MODEL)

    try:
        weights = json.loads(llm.extract_json(raw))
    except json.JSONDecodeError:
        from utils.llm import LLMParseException
        raise LLMParseException(f"Weight update LLM returned invalid JSON: {raw}")

    missing = [k for k in SIGNAL_KEYS if k not in weights]
    if missing:
        from utils.llm import LLMParseException
        raise LLMParseException(f"Weight response missing keys: {missing}")

    total = sum(weights[k] for k in SIGNAL_KEYS)
    if abs(total - 1.0) > 0.05:
        from utils.llm import LLMParseException
        raise LLMParseException(f"Weight total too far from 1.0: {total}")

    # Normalise to sum exactly to 1.0, then apply caps + redistribute excess
    normalised = {k: weights[k] / total for k in SIGNAL_KEYS}
    clamped = _clamp_weights(normalised)
    final = {k: round(clamped[k], 6) for k in SIGNAL_KEYS}

    db.set_weights(weights_collection, final)
    logger.info("Weights updated for '%s': %s", ethnicity, final)


# ---------------------------------------------------------------------------
# Reference entry builder
# ---------------------------------------------------------------------------

SUMMARY_SYSTEM_PROMPT = (
    "You generate calibration summaries for a B2B lead scoring system targeting "
    "South Indian restaurant owners in the US. Each summary is used as a few-shot "
    "reference for an AI scorer. Be factual, dense, and specific — no filler. "
    "Only use information provided. Do not fabricate."
)

SUMMARY_PROMPT_TEMPLATE = """Write a 100-150 word calibration summary for this restaurant owner profile.

Cover in order:
1. Restaurant concept, location, and number of outlets
2. Founder background — education and prior career most relevant to tech or business scale
3. Third-party delivery presence ({platforms})
4. Key growth or achievement signals (press, awards, revenue, expansion)
5. One closing sentence explaining why the icp_score is {icp_score}

Profile data:
{profile_json}

Return ONLY the summary text. No JSON. No markdown. No labels."""


def _resolve_platforms(row: dict, scraped: dict) -> tuple[bool, list]:
    """Parse 3pd_platform from the sheet row; fall back to scraped data."""
    platform_str = str(row.get("3pd_platform", "")).strip()
    if platform_str and platform_str.lower() != "not verified":
        platforms = [p.strip() for p in platform_str.split(",") if p.strip()]
        return True, platforms
    return scraped.get("third_party_verified", False), scraped.get("third_party_platforms", [])


def _generate_raw_summary(profile: dict, platforms: list) -> str:
    platforms_str = ", ".join(platforms) or "none confirmed"
    profile_json = json.dumps({
        "full_name": profile.get("full_name", ""),
        "location": profile.get("location", ""),
        "job_title": profile.get("job_title", ""),
        "company_name": profile.get("company_name", ""),
        "industry": profile.get("industry", ""),
        "connections": profile.get("connections", 0),
        "languages": profile.get("languages", []),
        "skills": profile.get("skills", []),
        "estimated_age": profile.get("estimated_age"),
        "ug_school_name": profile.get("ug_school_name", ""),
        "third_party_platforms": platforms,
        "icp_score": profile.get("icp_score", ""),
        "match_reason": profile.get("match_reason", ""),
        "linkedin_about": profile.get("raw_summary", ""),
        "current_position_description": profile.get("current_position_description", ""),
    }, indent=2)

    prompt = SUMMARY_PROMPT_TEMPLATE.format(
        platforms=platforms_str,
        icp_score=profile.get("icp_score", ""),
        profile_json=profile_json,
    )
    return llm.call_llm(prompt, system_prompt=SUMMARY_SYSTEM_PROMPT, model=WEIGHT_MODEL, temperature=0.3)


def _build_reference_entry(scraped: dict, row: dict) -> dict:
    ethnicity = str(row.get("ethnicity", "")).strip().lower() or scraped.get("ethnicity", "")
    third_party_verified, platforms = _resolve_platforms(row, scraped)

    return {
        "profile_url": scraped.get("profile_url", ""),
        "ethnicity": ethnicity,
        "full_name": scraped.get("full_name", ""),
        "location": scraped.get("location", ""),
        "job_title": scraped.get("job_title", ""),
        "company_name": scraped.get("company_name", ""),
        "industry": scraped.get("industry", ""),
        "connections": scraped.get("connections", 0),
        "languages": scraped.get("languages", []),
        "skills": scraped.get("skills", []),
        "estimated_age": scraped.get("estimated_age"),
        "third_party_verified": third_party_verified,
        "third_party_platforms": platforms,
        "raw_summary": _generate_raw_summary(scraped, platforms),
        "icp_score": scraped.get("icp_score", ""),
    }


# ---------------------------------------------------------------------------
# Main run
# ---------------------------------------------------------------------------

def run():
    logger.info("[Step 0] Starting feedback sync.")

    try:
        rows = sheets.get_all_rows_by_feedback(FEEDBACK_INTERESTED)
    except Exception as e:
        logger.error("Could not read feedback sheet: %s", e)
        raise

    logger.info("Found %d 'interested' row(s) in sheet.", len(rows))

    for row in rows:
        profile_url = str(row.get("profile_url", "")).strip()
        ethnicity = str(row.get("ethnicity", "")).strip().lower()

        if not profile_url:
            logger.warning("Skipping row with no profile_url.")
            continue

        if ethnicity not in (ETHNICITY_INDIAN, ETHNICITY_KERALA):
            logger.warning(
                "Skipping row with unknown ethnicity '%s': %s", ethnicity, profile_url
            )
            continue

        if db.is_in_reference(ethnicity, profile_url):
            logger.debug("Already in %s_reference — skipping: %s", ethnicity, profile_url)
            continue

        scraped = db.get_scraped_profile(profile_url)
        if scraped is None:
            logger.warning(
                "Profile %s marked interested but not in scraped_profiles — skipping.",
                profile_url,
            )
            continue

        try:
            entry = _build_reference_entry(scraped, row)
        except Exception as e:
            logger.error("Failed to build reference entry for %s: %s", profile_url, e)
            continue

        db.add_to_reference(ethnicity, entry)
        logger.info("Added %s to %s_reference.", profile_url, ethnicity)

    for ethnicity in (ETHNICITY_INDIAN, ETHNICITY_KERALA):
        try:
            _update_weights_for_ethnicity(ethnicity)
        except Exception as e:
            logger.warning(
                "Weight update failed for '%s' — keeping existing weights. Error: %s",
                ethnicity, e,
            )

    logger.info("[Step 0] Feedback sync complete.")
