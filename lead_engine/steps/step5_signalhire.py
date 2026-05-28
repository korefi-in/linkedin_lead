import time
import logging
import requests
from config import SIGNALHIRE_API_KEY

logger = logging.getLogger(__name__)

SIGNALHIRE_URL = "https://www.signalhire.com/api/v1/candidate/search"
RATE_LIMIT_DELAY = 1.0  # seconds between calls


def _fetch_contact(profile_url: str) -> tuple:
    headers = {
        "apikey": SIGNALHIRE_API_KEY,
        "Content-Type": "application/json",
    }
    # withoutWaterfall=True returns results synchronously instead of via callback URL
    payload = {
        "items": [profile_url],
        "withoutWaterfall": True,
    }
    try:
        resp = requests.post(SIGNALHIRE_URL, json=payload, headers=headers, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        # withoutWaterfall returns an array: [{item, status, candidate}, ...]
        if not isinstance(data, list) or not data:
            logger.warning("SignalHire unexpected response shape for %s: %s", profile_url, data)
            return "", ""

        result = data[0]
        status = result.get("status")

        if status == "credits_are_over":
            logger.error("SignalHire credits exhausted — no more enrichment possible.")
            raise RuntimeError("credits_are_over")

        if status != "success":
            logger.debug("SignalHire status '%s' for %s — no contact data.", status, profile_url)
            return "", ""

        candidate = result.get("candidate") or {}
        contacts = candidate.get("contacts") or []

        emails = [c.get("value", "") for c in contacts if c.get("type") == "email" and c.get("value")]
        phones = [c.get("value", "") for c in contacts if c.get("type") == "phone" and c.get("value")]

        email = emails[0] if emails else ""
        phone = phones[0] if phones else ""
        return str(email), str(phone)

    except requests.HTTPError as e:
        logger.warning("SignalHire HTTP error for %s: %s", profile_url, e)
        return "", ""
    except requests.RequestException as e:
        logger.warning("SignalHire request failed for %s: %s", profile_url, e)
        return "", ""
    except (KeyError, IndexError, ValueError) as e:
        logger.warning("SignalHire response parse error for %s: %s", profile_url, e)
        return "", ""


def run(profiles: list) -> list:
    logger.info("[Step 5] Starting SignalHire enrichment for %d profiles.", len(profiles))

    for i, profile in enumerate(profiles):
        url = profile.get("profile_url", "")
        try:
            email, phone = _fetch_contact(url)
        except RuntimeError as e:
            if str(e) == "credits_are_over":
                logger.error("Stopping enrichment — SignalHire credits exhausted at profile %d/%d.", i + 1, len(profiles))
                break
            raise
        profile["signalhire_email"] = email
        profile["signalhire_phone"] = phone

        contact_found = []
        if email:
            contact_found.append(f"email={email}")
        if phone:
            contact_found.append(f"phone={phone}")
        logger.info(
            "Profile %d/%d %s — %s",
            i + 1, len(profiles), profile.get("full_name", url),
            ", ".join(contact_found) if contact_found else "no contact found",
        )

        if i < len(profiles) - 1:
            time.sleep(RATE_LIMIT_DELAY)

    found_email = sum(1 for p in profiles if p.get("signalhire_email"))
    found_phone = sum(1 for p in profiles if p.get("signalhire_phone"))
    logger.info(
        "[Step 5] Enrichment complete. SignalHire emails: %d, phones: %d.",
        found_email, found_phone,
    )
    return profiles
