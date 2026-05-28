"""
Manually seed the indian_reference or kerala_reference collections in MongoDB.

Usage:
    python seed_reference.py indian  path/to/indian_profiles.json
    python seed_reference.py kerala  path/to/kerala_profiles.json

The JSON file must be a list of profile objects. See README or docs for required fields.
Minimum required per profile: profile_url, ethnicity, full_name, location, job_title,
company_name, third_party_verified, raw_summary.
"""
import sys
import os
import json

sys.path.insert(0, os.path.dirname(__file__))

from utils import db

REQUIRED_FIELDS = ["profile_url", "ethnicity", "full_name", "location", "job_title", "company_name"]
VALID_ETHNICITIES = ("indian", "kerala")

DEFAULTS = {
    "industry": "",
    "connections": 0,
    "languages": [],
    "skills": [],
    "estimated_age": None,
    "third_party_verified": False,
    "third_party_platforms": [],
    "raw_summary": "",
    "icp_score": "",
}


def validate_and_fill(profile: dict, expected_ethnicity: str) -> dict | None:
    for field in REQUIRED_FIELDS:
        if not profile.get(field):
            print(f"  ⚠  Skipping profile — missing required field '{field}': {profile.get('profile_url', '(no url)')}")
            return None

    ethnicity = str(profile.get("ethnicity", "")).strip().lower()
    if ethnicity != expected_ethnicity:
        print(f"  ⚠  Skipping profile — ethnicity '{ethnicity}' does not match target '{expected_ethnicity}': {profile['profile_url']}")
        return None

    if ethnicity not in VALID_ETHNICITIES:
        print(f"  ⚠  Skipping profile — ethnicity must be 'indian' or 'kerala', got '{ethnicity}'.")
        return None

    # Fill in defaults for optional fields
    filled = {**DEFAULTS, **profile}
    filled["ethnicity"] = ethnicity
    return filled


def seed(ethnicity: str, filepath: str):
    if not os.path.exists(filepath):
        print(f"❌ File not found: {filepath}")
        sys.exit(1)

    with open(filepath, "r", encoding="utf-8") as f:
        try:
            profiles = json.load(f)
        except json.JSONDecodeError as e:
            print(f"❌ Invalid JSON in {filepath}: {e}")
            sys.exit(1)

    if not isinstance(profiles, list):
        print("❌ JSON file must contain a list of profile objects at the top level.")
        sys.exit(1)

    collection_name = f"{ethnicity}_reference"
    print(f"\nSeeding {len(profiles)} profile(s) into '{collection_name}'...")

    added = 0
    skipped = 0
    for profile in profiles:
        filled = validate_and_fill(profile, ethnicity)
        if filled is None:
            skipped += 1
            continue
        try:
            db.upsert_profile(collection_name, filled, key="profile_url")
            print(f"  ✓ Upserted: {filled['full_name']} ({filled['profile_url']})")
            added += 1
        except Exception as e:
            print(f"  ❌ Failed to upsert {filled.get('profile_url')}: {e}")
            skipped += 1

    print(f"\nDone. {added} upserted, {skipped} skipped.")
    print(f"Collection '{collection_name}' now has {db.get_collection(collection_name).count_documents({})} total profile(s).")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python seed_reference.py <indian|kerala> <path/to/profiles.json>")
        sys.exit(1)

    ethnicity_arg = sys.argv[1].strip().lower()
    if ethnicity_arg not in VALID_ETHNICITIES:
        print(f"❌ First argument must be 'indian' or 'kerala', got '{ethnicity_arg}'.")
        sys.exit(1)

    seed(ethnicity_arg, sys.argv[2])
