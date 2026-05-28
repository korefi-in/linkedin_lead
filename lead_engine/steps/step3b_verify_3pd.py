import json
import time
import logging
from utils import llm
from utils.llm import LLMParseException
from config import SCORING_MODEL

logger = logging.getLogger(__name__)

BATCH_SIZE = 10

VERIFY_SYSTEM_PROMPT = """You have access to a web search tool.
For each restaurant in the list, search for its presence on DoorDash, UberEats, and Grubhub.

Search query per restaurant — ALWAYS include both the restaurant name AND the location to disambiguate:
"<restaurant_name>" "<city>" site:doordash.com OR site:ubereats.com OR site:grubhub.com

Verification rules:
- Only mark third_party_verified=true if the listing you find is clearly the SAME restaurant (matching name AND matching city/region from the input)
- A restaurant in a different city with the same name does NOT count as verified
- If the input location is broad (e.g., "New York City Metropolitan Area"), accept listings in NYC boroughs or nearby suburbs
- If unsure, mark third_party_verified=false rather than guessing

Return ONLY a valid JSON array. Each element:
{"profile_url": "...", "third_party_verified": true|false, "third_party_platforms": ["DoorDash", "UberEats"]}
No explanation. No markdown. No extra text."""


def _verify_batch(batch: list) -> dict:
    restaurants = [
        {
            "profile_url": p["profile_url"],
            "restaurant_name": p.get("company_name", ""),
            "location": p.get("location", ""),
        }
        for p in batch
    ]

    prompt = f"Verify 3PD platform presence for these restaurants:\n\n{json.dumps(restaurants, indent=2)}"

    raw = llm.call_llm_with_web_search(prompt, system_prompt=VERIFY_SYSTEM_PROMPT, model=SCORING_MODEL)

    try:
        results = json.loads(llm.extract_json(raw))
    except json.JSONDecodeError:
        raise LLMParseException(f"3PD verification LLM returned invalid JSON: {raw}")

    if not isinstance(results, list):
        raise LLMParseException(f"3PD verification LLM returned non-list: {raw}")

    input_urls = {p["profile_url"] for p in batch}
    return {
        r["profile_url"]: r
        for r in results
        if r.get("profile_url") in input_urls
    }


def run(profiles: list) -> list:
    logger.info("[Step 3b] Starting 3PD verification for %d profiles.", len(profiles))

    result_map = {}
    for i in range(0, len(profiles), BATCH_SIZE):
        if i > 0:
            logger.info("Waiting 65s between 3PD verification batches to respect rate limit.")
            time.sleep(65)
        batch = profiles[i: i + BATCH_SIZE]
        logger.info("Verifying 3PD batch %d–%d.", i + 1, i + len(batch))
        try:
            batch_result = _verify_batch(batch)
            result_map.update(batch_result)
        except Exception as e:
            logger.warning(
                "3PD verification failed for batch %d–%d: %s — defaulting to unverified.",
                i + 1, i + len(batch), e,
            )

    for p in profiles:
        url = p["profile_url"]
        result = result_map.get(url)
        if result:
            p["third_party_verified"] = result.get("third_party_verified", False)
            p["third_party_platforms"] = result.get("third_party_platforms", [])
        else:
            p.setdefault("third_party_verified", False)
            p.setdefault("third_party_platforms", [])
            logger.warning("No 3PD result for %s — defaulting to unverified.", url)

    verified = sum(1 for p in profiles if p.get("third_party_verified"))
    logger.info(
        "[Step 3b] Done. %d/%d restaurants verified on at least one platform.",
        verified, len(profiles),
    )
    return profiles
