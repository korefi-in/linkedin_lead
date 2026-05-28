import logging
from pymongo import MongoClient, errors
from config import MONGODB_URI

logger = logging.getLogger(__name__)

_client = None


def _get_client() -> MongoClient:
    global _client
    if _client is None:
        try:
            _client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=10000)
            _client.admin.command("ping")
            logger.info("MongoDB connection established.")
        except errors.ConnectionFailure as e:
            raise ConnectionError(f"Could not connect to MongoDB: {e}")
    return _client


def get_collection(name: str):
    client = _get_client()
    db = client["korefi_lead_engine"]
    return db[name]


def upsert_profile(collection_name: str, profile: dict, key: str = "profile_url"):
    col = get_collection(collection_name)
    try:
        col.update_one({key: profile[key]}, {"$set": profile}, upsert=True)
    except errors.PyMongoError as e:
        logger.error("upsert_profile failed for %s: %s", collection_name, e)
        raise


def get_all(collection_name: str) -> list:
    col = get_collection(collection_name)
    try:
        return list(col.find({}, {"_id": 0}))
    except errors.PyMongoError as e:
        logger.error("get_all failed for %s: %s", collection_name, e)
        raise


_DEFAULT_EQUAL_WEIGHTS = {
    "age_under_45": 0.05,
    "location_tier1_city": 0.07,
    "restaurant_owner_title": 0.20,
    "third_party_delivery_listed": 0.07,
    "small_business_scale": 0.10,
    "tech_savvy_signals": 0.10,
    "growth_mindset_signals": 0.15,
    "indian_or_kerala_origin": 0.13,
    "connections_count": 0.03,
    "industry_food_and_beverage": 0.10,
}


def get_weights(collection_name: str) -> dict:
    col = get_collection(collection_name)
    try:
        doc = col.find_one({}, {"_id": 0})
        if doc is None:
            logger.warning(
                "No weights found in %s — using equal default weights.", collection_name
            )
            return dict(_DEFAULT_EQUAL_WEIGHTS)
        return doc
    except errors.PyMongoError as e:
        logger.error("get_weights failed for %s: %s", collection_name, e)
        raise


def set_weights(collection_name: str, weights: dict):
    total = round(sum(weights.values()), 6)
    if abs(total - 1.0) > 1e-4:
        raise ValueError(
            f"Weights must sum to 1.0, got {total} for {collection_name}"
        )
    col = get_collection(collection_name)
    try:
        col.replace_one({}, weights, upsert=True)
        logger.info("Weights updated in %s.", collection_name)
    except errors.PyMongoError as e:
        logger.error("set_weights failed for %s: %s", collection_name, e)
        raise


def is_seen(profile_url: str) -> bool:
    col = get_collection("seen_profiles")
    return col.find_one({"profile_url": profile_url}) is not None


def mark_seen(profile_url: str):
    col = get_collection("seen_profiles")
    try:
        col.update_one(
            {"profile_url": profile_url},
            {"$set": {"profile_url": profile_url}},
            upsert=True,
        )
    except errors.PyMongoError as e:
        logger.error("mark_seen failed for %s: %s", profile_url, e)
        raise


def is_delivered(profile_url: str) -> bool:
    col = get_collection("delivered_profiles")
    return col.find_one({"profile_url": profile_url}) is not None


def mark_delivered(profile_url: str, date: str):
    col = get_collection("delivered_profiles")
    try:
        col.update_one(
            {"profile_url": profile_url},
            {"$set": {"profile_url": profile_url, "date": date}},
            upsert=True,
        )
    except errors.PyMongoError as e:
        logger.error("mark_delivered failed for %s: %s", profile_url, e)
        raise


def add_to_reference(ethnicity: str, profile: dict):
    collection_name = f"{ethnicity}_reference"
    upsert_profile(collection_name, profile)
    logger.info("Added profile %s to %s.", profile.get("profile_url"), collection_name)


def save_scraped_profile(profile: dict):
    upsert_profile("scraped_profiles", profile, key="profile_url")
    logger.debug("Saved scraped profile: %s", profile.get("profile_url"))


def get_scraped_profile(profile_url: str) -> dict | None:
    col = get_collection("scraped_profiles")
    try:
        return col.find_one({"profile_url": profile_url}, {"_id": 0})
    except errors.PyMongoError as e:
        logger.error("get_scraped_profile failed for %s: %s", profile_url, e)
        raise


def is_in_reference(ethnicity: str, profile_url: str) -> bool:
    col = get_collection(f"{ethnicity}_reference")
    try:
        return col.find_one({"profile_url": profile_url}, {"_id": 1}) is not None
    except errors.PyMongoError as e:
        logger.error("is_in_reference failed for %s: %s", profile_url, e)
        raise
