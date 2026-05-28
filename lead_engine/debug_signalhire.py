"""
Debug script: test SignalHire API response for a specific LinkedIn URL.
Usage: python debug_signalhire.py [linkedin_url]
"""
import sys
import os
import json
import requests

sys.path.insert(0, os.path.dirname(__file__))
from config import SIGNALHIRE_API_KEY

SIGNALHIRE_URL = "https://www.signalhire.com/api/v1/candidate/search"

def test_url(profile_url: str, waterfall: bool):
    headers = {
        "apikey": SIGNALHIRE_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {"items": [profile_url], "withoutWaterfall": waterfall}
    print(f"\n--- withoutWaterfall={waterfall} ---")
    print(f"URL: {profile_url}")
    print(f"Payload: {json.dumps(payload, indent=2)}")

    resp = requests.post(SIGNALHIRE_URL, json=payload, headers=headers, timeout=30)
    print(f"HTTP status: {resp.status_code}")
    print(f"Raw response:\n{json.dumps(resp.json(), indent=2)}")


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "https://www.linkedin.com/in/aiswaryashankar"

    # Test both modes so we can compare
    test_url(url, waterfall=True)   # withoutWaterfall=True  → cache only
    test_url(url, waterfall=False)  # withoutWaterfall=False → full search (no callback)
