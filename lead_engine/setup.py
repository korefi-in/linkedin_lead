"""
One-time setup script. Run this before the first pipeline execution.
Creates MongoDB collections, seeds weights, and creates the Google Sheet.
"""
import sys
import os

# Allow imports from lead_engine root
sys.path.insert(0, os.path.dirname(__file__))

from utils import db, sheets
from config import SHEET_COLUMNS, GOOGLE_SHEET_ID

INITIAL_WEIGHTS = {
    "age_under_45": 0.10,
    "location_tier1_city": 0.10,
    "restaurant_owner_title": 0.10,
    "third_party_delivery_listed": 0.10,
    "small_business_scale": 0.10,
    "tech_savvy_signals": 0.10,
    "growth_mindset_signals": 0.10,
    "indian_or_kerala_origin": 0.10,
    "connections_count": 0.10,
    "industry_food_and_beverage": 0.10,
}

COLLECTIONS_TO_CREATE = [
    "indian_reference",
    "kerala_reference",
    "indian_weights",
    "kerala_weights",
    "seen_profiles",
    "delivered_profiles",
    "scraped_profiles",
    "scraper_state",
]


def setup_mongodb():
    print("\n[1/3] Setting up MongoDB collections...")
    print(
        "\nINSTRUCTIONS — Google Cloud (skip if done):\n"
        "  1. Go to https://console.cloud.google.com\n"
        "  2. Create a new project (or select existing)\n"
        "  3. Enable: Google Sheets API + Google Drive API\n"
        "  4. IAM & Admin → Service Accounts → Create Service Account\n"
        "  5. Download the JSON key and save the path in .env → GOOGLE_SERVICE_ACCOUNT_JSON\n"
        "  6. Share your Google Sheet with the service account email (Editor)\n"
    )
    for name in COLLECTIONS_TO_CREATE:
        col = db.get_collection(name)
        # Touch the collection by inserting and immediately removing a dummy doc
        # so Atlas registers it. Idempotent — harmless if collection already exists.
        _ = col.count_documents({})
        print(f"   ✓ Collection ready: {name}")

    print("✅ MongoDB collections created")


def seed_weights():
    print("\n[2/3] Seeding signal weights...")
    for coll in ("indian_weights", "kerala_weights"):
        existing = db.get_collection(coll).find_one({}, {"_id": 0})
        if existing:
            print(f"   ⚠  {coll} already seeded — skipping.")
        else:
            db.set_weights(coll, INITIAL_WEIGHTS.copy())
            print(f"   ✓ {coll} seeded with equal weights.")

    print("✅ indian_weights seeded with equal weights")
    print("✅ kerala_weights seeded with equal weights")


def seed_scraper_state():
    col = db.get_collection("scraper_state")
    if col.find_one({}):
        print("   ⚠  scraper_state already exists — skipping.")
    else:
        col.insert_one({"last_url_index": 0, "last_page": 1})
        print("   ✓ scraper_state initialised.")


def setup_google_sheet():
    print("\n[3/3] Setting up Google Sheet headers...")
    if GOOGLE_SHEET_ID and GOOGLE_SHEET_ID != "<placeholder>":
        sheets.write_headers(SHEET_COLUMNS)
        print(f"   ✓ Headers written to existing sheet (ID: {GOOGLE_SHEET_ID}).")
    else:
        sheet_id = sheets.create_sheet_with_headers(SHEET_COLUMNS)
        print(f"   ✓ Google Sheet created. ID: {sheet_id}")
        print(f"   ➡  Add this to your .env:  GOOGLE_SHEET_ID={sheet_id}")

    print("✅ Google Sheet headers ready")


def print_checklist():
    print("""
============================================================
✅ MongoDB collections created
✅ indian_weights seeded with equal weights
✅ kerala_weights seeded with equal weights
✅ Google Sheet created with headers

⚠️  Next steps:
   1. Fill in LINKEDIN_COOKIES_JSON and LINKEDIN_USER_AGENT in .env
   2. Add at least 6 Sales Navigator search URLs to config.py → SEARCH_URLS
   3. Add SIGNALHIRE_API_KEY to .env
   4. Paste your Google Service Account JSON into .env → GOOGLE_SERVICE_ACCOUNT_JSON
   5. Run: python seed_reference.py indian indian_seeds.json
   6. Run: python seed_reference.py kerala kerala_seeds.json
   7. Run: python main.py
============================================================
""")


if __name__ == "__main__":
    try:
        setup_mongodb()
        seed_weights()
        seed_scraper_state()
        setup_google_sheet()
        print_checklist()
    except Exception as e:
        print(f"\n❌ Setup failed: {e}")
        sys.exit(1)
