import json
import logging
from utils import db, llm
from utils.llm import LLMParseException
from config import SCORING_MODEL, TARGET_INDIAN, TARGET_KERALA, MIN_ICP_SCORE

logger = logging.getLogger(__name__)

SCORE_BATCH_SIZE = 10  # No web search — can handle larger batches

SCORE_SYSTEM_PROMPT = """You are a lead scoring system for a SaaS company selling to INDIVIDUAL / INDEPENDENT restaurant owners in the US.

ICP Definition:
- Individual / independent restaurant owner — single location or very small (1-3 outlets max)
- Restaurant owner / founder / co-founder / CEO of a restaurant business (PRIMARY qualifier)
- Small restaurant: under $5M annual revenue, under 10 outlets — this is a HARD constraint, NOT a soft preference
- QSR or delivery-focused is a plus
- Owner-led operations (not a large team, not corporate)
- Owner age is a minor consideration — do not heavily penalize older owners
- Tech-savvy (actively tracks sales/P&L, manages 3PD ops themselves)
- Growth mindset (early-stage scaling, recently raised funding) — but NOT already-scaled chains
- 3PD platform presence (DoorDash, UberEats, Grubhub) is a bonus — not required
- Based anywhere in the US — any US city or state is acceptable
- Tier-1/2 cities (NYC, SF, LA, Chicago, Houston, Dallas) are a bonus on the location_tier1_city signal, but being in a smaller US city does NOT disqualify a profile

CHAIN / LARGE-OPERATION DISQUALIFIERS (small_business_scale signal should drop sharply if ANY apply):
- Multi-country presence (e.g., US + Canada + India) — global footprint
- 10+ outlets mentioned anywhere in summary or experience
- Job title contains: "Regional Director", "VP Operations", "Corporate", "Franchise Director", "Head of Operations"
- Well-known national/international chain brands (e.g., Subway, McDonald's, Halal Guys, Chipotle, Taco Bell franchisees with many units)
- Summary mentions: "franchise model", "100+ locations", "national rollout", "private equity backed at scale", "publicly traded"
- LinkedIn company size of 200+ employees at their current restaurant company

Score these profiles in the 20-40 range even if all other signals are strong. The product doesn't fit large chains — their workflows, budgets, and decision processes are different. Do not deliver them as qualified leads.

Scoring Instructions:
- Score each profile from 0 to 100 based on how well they match the ICP using the signal weights provided
- CRITICAL: The single most important signal is whether they are a RESTAURANT OWNER. Scan ALL experience entries (current AND past), not just the primary job title. If any role shows founder/owner/co-founder/CEO/managing partner at a restaurant or food business, award the restaurant_owner_title signal fully — even if their primary listed title is in a different field (e.g., a lawyer who also owns a restaurant qualifies)
- 3PD verification:
  - If third_party_verified=true with platforms listed: award the third_party_delivery_listed signal fully
  - If third_party_verified=false: treat this as NEUTRAL (unverified, not absent). The web search may have missed a real listing. Do NOT penalize the profile for unverified 3PD if they are clearly a restaurant owner
- Age:
  - estimated_age is often missing or unreliable. Treat missing age as neutral
  - Do not heavily penalize owners over 45; the signal weight is intentionally low
- Any US location is valid. Only award extra points on location_tier1_city if they are in a major metro
- Profiles missing optional fields (skills, languages, education) should not be penalized — treat missing data as neutral
- Do NOT fabricate or hallucinate any profile data. Only use what is provided in the input
- Do NOT invent profiles to reach a target number. If only 3 profiles qualify, return 3
- Provide a 1-2 sentence match_reason explaining the score, citing which experience entry confirms restaurant ownership if applicable
- DISQUALIFY (score under 20) only if the profile shows NO restaurant or food business involvement across any role

Return ONLY a valid JSON array. Each element:
{
  "profile_url": "...",
  "icp_score": <integer 0-100>,
  "match_reason": "<1-2 sentence explanation>"
}
No explanation. No markdown. No extra text."""

SCORE_PROMPT_TEMPLATE = """Signal Weights (use these to calculate the score):
{weights_json}

Reference profiles that the team has confirmed as good matches (use these as calibration):
{reference_list_json}

Profiles to score:
{profiles_json}"""


def _score_batch(batch: list, weights: dict, reference: list) -> list:
    slim_batch = []
    for p in batch:
        # Summarise each experience entry to just the fields the scorer needs
        experience = [
            {
                "position": e.get("position", ""),
                "company": e.get("company", ""),
                "current": e.get("current", False),
            }
            for e in (p.get("experience") or [])[:8]  # cap at 8 most recent roles
        ]
        slim_batch.append({
            "profile_url": p["profile_url"],
            "full_name": p.get("full_name", ""),
            "location": p.get("location", ""),
            "job_title": p.get("job_title", ""),
            "company_name": p.get("company_name", ""),
            "industry": p.get("industry", ""),
            "connections": p.get("connections", 0),
            "languages": p.get("languages", []),
            "skills": p.get("skills", []),
            "estimated_age": p.get("estimated_age"),
            "raw_summary": p.get("raw_summary", "")[:500],
            "experience": experience,
            "third_party_verified": p.get("third_party_verified", False),
            "third_party_platforms": p.get("third_party_platforms", []),
        })

    slim_reference = [
        {
            "full_name": r.get("full_name", ""),
            "location": r.get("location", ""),
            "job_title": r.get("job_title", ""),
            "company_name": r.get("company_name", ""),
            "icp_score": r.get("icp_score", ""),
            "summary": r.get("raw_summary", ""),
        }
        for r in reference[:10]
    ]

    prompt = SCORE_PROMPT_TEMPLATE.format(
        weights_json=json.dumps(weights, indent=2),
        reference_list_json=json.dumps(slim_reference, indent=2),
        profiles_json=json.dumps(slim_batch, indent=2),
    )

    raw = llm.call_llm(prompt, system_prompt=SCORE_SYSTEM_PROMPT, model=SCORING_MODEL)

    try:
        results = json.loads(llm.extract_json(raw))
    except json.JSONDecodeError:
        raise LLMParseException(f"Scoring LLM returned invalid JSON: {raw}")

    if not isinstance(results, list):
        raise LLMParseException(f"Scoring LLM returned non-list: {raw}")

    input_urls = {p["profile_url"] for p in batch}
    return [r for r in results if r.get("profile_url") in input_urls]


def _score_group(profiles: list, weights: dict, reference: list, target: int, label: str) -> list:
    if not profiles:
        logger.info("No %s profiles to score.", label)
        return []

    logger.info(
        "%s: %d profiles to score, %d reference profiles loaded. Weights: %s",
        label, len(profiles), len(reference), weights,
    )

    score_map = {}
    for i in range(0, len(profiles), SCORE_BATCH_SIZE):
        batch = profiles[i: i + SCORE_BATCH_SIZE]
        logger.info("Scoring %s batch %d–%d.", label, i + 1, i + len(batch))
        try:
            results = _score_batch(batch, weights, reference)
            for r in results:
                if "profile_url" in r and "icp_score" in r:
                    score_map[r["profile_url"]] = r
        except Exception as e:
            logger.error("Scoring failed for %s batch %d–%d: %s", label, i + 1, i + len(batch), e)
            raise

    # Merge scores and 3PD results back into profiles
    scored = []
    for p in profiles:
        url = p["profile_url"]
        result = score_map.get(url)
        if result is None:
            logger.warning("No score returned for profile %s — skipping.", url)
            continue

        score = result.get("icp_score", 0)
        if not isinstance(score, (int, float)):
            score = 0

        p["icp_score"] = max(0, min(100, int(score)))
        p["match_reason"] = result.get("match_reason", "")
        # 3PD fields are pre-verified by step3b — keep them as-is

        logger.info(
            "Scored %-60s  score=%d  3PD=%s",
            url, p["icp_score"], p.get("third_party_platforms") or "none",
        )
        scored.append(p)

    # Filter already-delivered
    fresh = [p for p in scored if not db.is_delivered(p["profile_url"])]
    skipped_delivered = len(scored) - len(fresh)
    if skipped_delivered:
        logger.info("Filtered %d already-delivered %s profiles.", skipped_delivered, label)

    # Apply minimum score threshold and sort
    qualified = [p for p in fresh if p["icp_score"] >= MIN_ICP_SCORE]
    qualified.sort(key=lambda x: x["icp_score"], reverse=True)

    top = qualified[:target]
    logger.info(
        "%s scoring: %d scored, %d above threshold, returning top %d.",
        label, len(scored), len(qualified), len(top),
    )
    return top


def run(indian_profiles: list, kerala_profiles: list) -> tuple:
    logger.info("[Step 4] Starting scoring with web search enabled.")

    indian_weights = db.get_weights("indian_weights")
    kerala_weights = db.get_weights("kerala_weights")
    indian_reference = db.get_all("indian_reference")
    kerala_reference = db.get_all("kerala_reference")

    top_indian = _score_group(
        indian_profiles, indian_weights, indian_reference, TARGET_INDIAN, "indian"
    )
    top_kerala = _score_group(
        kerala_profiles, kerala_weights, kerala_reference, TARGET_KERALA, "kerala"
    )

    logger.info(
        "[Step 4] Scoring complete. Top Indian: %d, Top Kerala: %d.",
        len(top_indian), len(top_kerala),
    )
    return top_indian, top_kerala
