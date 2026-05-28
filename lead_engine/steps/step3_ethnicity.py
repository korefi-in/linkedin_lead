import json
import logging
from utils import llm
from utils.llm import LLMParseException
from config import WEIGHT_MODEL, ETHNICITY_INDIAN, ETHNICITY_KERALA

logger = logging.getLogger(__name__)

BATCH_SIZE = 20

ETHNICITY_SYSTEM_PROMPT = """You are an origin classifier for a lead generation system.
Your job is to determine whether each person is of South Indian or broader Indian origin based on their background and heritage — NOT their current location.

These profiles are all people currently living and working in the US. We are looking for members of the Indian diaspora in the US — people who were born in or originally from India, now running restaurants in the US.

Definitions:
- "kerala": Person is from South India — with highest priority given to Kerala origin, but also includes Tamil Nadu, Andhra Pradesh, Telangana, and Karnataka origin.
  Kerala-specific signals (strongest): Malayalam listed as a language, schools in Thiruvananthapuram/Kochi/Kozhikode/Thrissur/Kannur/Calicut, typical Malayali names (Rajan, Sajan, Biju, Reji, Shyju, Anoop, Nisha, Priya, surnames like Kalathil/Menon/Nair/Pillai/Iyer), references to Kerala in bio, prior work in Kerala, restaurant serving Kerala/Malayali cuisine.
  Broader South Indian signals (also qualifies): Schools or universities in Tamil Nadu (Chennai, Coimbatore, Madurai, Trichy), Andhra Pradesh (Vijayawada, Hyderabad, Tirupati), Telangana, or Karnataka (Bangalore, Mysore); Telugu/Tamil/Kannada names; South Indian cuisine references (Ugadi, Pongal, Dosa, Idli); prior work history in South Indian cities.
  Label as "kerala" if ANY of the above South Indian signals are present — Kerala signals just carry more weight in confirming the classification.

- "indian": Person is of Indian origin from North or Central India — NOT from South India — now living in the US (signals: names and institutions from Punjab, Gujarat, Rajasthan, Maharashtra, UP, Delhi, Bengal, etc.; Hindi-belt cultural indicators; North/Central Indian cuisine).

- "other": Person does not appear to be of Indian origin, OR their current location is not in the US.

Rules:
- Current location must be in the US. If the profile's current location is in India or any non-US country, return "other".
- We are classifying origin/heritage, not current nationality or passport.
- South Indian origin (any of the 5 states: Kerala, Tamil Nadu, Andhra Pradesh, Telangana, Karnataka) = "kerala".
- North/Central Indian origin = "indian".
- Kerala takes the highest priority within South India — if Kerala signals are present alongside other South Indian signals, still label "kerala".
- If you see signals from both South and North India, lean toward whichever is stronger.
- Be conservative. If you cannot determine Indian origin at all, label as "other".
- Use all available signals: name, past education institutions, languages spoken, bio/summary, prior work history locations, cuisine type.
- Do not classify based on name alone if other signals are absent or contradictory.
- Do NOT fabricate or hallucinate any data. Only use information explicitly provided in the input.

Examples:
- Malayalam-speaking person, schooled in Kochi, owns Kerala restaurant in NYC = "kerala" (strong Kerala signals)
- Person with Telugu name, SVCR Engineering Vijayawada, owns South Indian restaurant in Tennessee = "kerala" (South Indian / Andhra signals)
- Person schooled in Chennai, owns dosa restaurant in Houston = "kerala" (South Indian / Tamil Nadu signals)
- Person from Gujarat, owns North Indian restaurant in Chicago = "indian"
- Person with Punjabi name, educated in Delhi = "indian"

Return ONLY a valid JSON array. Each element: { "profile_url": "...", "ethnicity": "kerala" | "indian" | "other" }
No explanation. No markdown. No extra text."""

US_INDICATORS = [
    "united states", " us ", "u.s.", "u.s.a", "usa",
    "new york", "nyc", "los angeles", "la,", "chicago",
    "san francisco", "houston", "dallas", "seattle", "boston",
    "miami", "atlanta", "denver", "phoenix", "philadelphia",
    "california", "texas", "florida", "illinois", "new jersey",
    "new york, ny", "brooklyn", "queens", "manhattan",
]


def _is_us_location(location: str) -> bool:
    loc = location.lower()
    return any(indicator in loc for indicator in US_INDICATORS)


def _build_llm_input(profile: dict) -> dict:
    return {
        "profile_url": profile["profile_url"],
        "full_name": profile.get("full_name", ""),
        "location": profile.get("location", ""),
        "ug_school_name": profile.get("ug_school_name", ""),
        "languages": profile.get("languages", []),
        "raw_summary": profile.get("raw_summary", ""),
    }


def _classify_batch(batch: list) -> dict:
    payload = json.dumps([_build_llm_input(p) for p in batch], indent=2)
    prompt = f"Classify the ethnicity/origin of each profile below:\n\n{payload}"

    raw = llm.call_llm(prompt, system_prompt=ETHNICITY_SYSTEM_PROMPT, model=WEIGHT_MODEL)

    try:
        results = json.loads(llm.extract_json(raw))
    except json.JSONDecodeError:
        raise LLMParseException(f"Ethnicity LLM returned invalid JSON: {raw}")

    if not isinstance(results, list):
        raise LLMParseException(f"Ethnicity LLM returned non-list: {raw}")

    input_urls = {p["profile_url"] for p in batch}
    return {
        r["profile_url"]: r["ethnicity"]
        for r in results
        if "profile_url" in r and "ethnicity" in r and r["profile_url"] in input_urls
    }


def run(profiles: list) -> tuple:
    logger.info("[Step 3] Starting ethnicity detection for %d profiles.", len(profiles))

    # Pre-LLM filter: US location only
    us_profiles = []
    non_us_count = 0
    for p in profiles:
        if _is_us_location(p.get("location", "")):
            us_profiles.append(p)
        else:
            non_us_count += 1
            logger.debug("Discarded non-US profile: %s (%s)", p.get("full_name"), p.get("location"))

    logger.info(
        "Pre-filter: %d US profiles kept, %d non-US discarded.",
        len(us_profiles), non_us_count,
    )

    # Batch LLM classification
    ethnicity_map = {}
    for i in range(0, len(us_profiles), BATCH_SIZE):
        batch = us_profiles[i: i + BATCH_SIZE]
        logger.info("Classifying ethnicity batch %d–%d.", i + 1, i + len(batch))
        try:
            batch_result = _classify_batch(batch)
            ethnicity_map.update(batch_result)
        except Exception as e:
            logger.error("Ethnicity classification failed for batch %d–%d: %s", i + 1, i + len(batch), e)
            raise

    indian_profiles = []
    kerala_profiles = []

    for p in us_profiles:
        url = p["profile_url"]
        ethnicity = ethnicity_map.get(url)
        if ethnicity is None:
            logger.warning("LLM returned no classification for %s — treating as 'other'.", url)
            ethnicity = "other"

        if ethnicity == ETHNICITY_KERALA:
            kerala_profiles.append(p)
        elif ethnicity == ETHNICITY_INDIAN:
            indian_profiles.append(p)
        else:
            logger.debug("Discarded profile classified as 'other': %s", url)

    logger.info(
        "Ethnicity results: %d indian, %d kerala.", len(indian_profiles), len(kerala_profiles)
    )

    logger.info("[Step 3] Ethnicity classification complete.")
    return indian_profiles, kerala_profiles
