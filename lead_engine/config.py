import os
import json
from dotenv import load_dotenv

load_dotenv()

# --- Secrets (loaded from .env) ---
MONGODB_URI = os.getenv("MONGODB_URI")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
APIFY_API_TOKEN = os.getenv("APIFY_API_TOKEN")
LINKEDIN_USER_AGENT = os.getenv("LINKEDIN_USER_AGENT")
SIGNALHIRE_API_KEY = os.getenv("SIGNALHIRE_API_KEY")
GOOGLE_SHEET_ID = os.getenv("GOOGLE_SHEET_ID")
GOOGLE_SERVICE_ACCOUNT_JSON = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")

# --- LinkedIn cookies (stored as JSON string in env var / GitHub Actions secret) ---
def load_linkedin_cookies() -> list:
    raw = os.getenv("LINKEDIN_COOKIES_JSON")
    if not raw:
        raise ValueError("LINKEDIN_COOKIES_JSON environment variable is not set.")
    return json.loads(raw)

# --- Apify ---
APIFY_ACTOR_ID = "curious_coder/linkedin-sales-navigator-search-scraper"

# --- Models ---
SCORING_MODEL = "claude-sonnet-4-6"
WEIGHT_MODEL = "claude-haiku-4-5-20251001"

# --- Targets ---
TARGET_INDIAN = 20
TARGET_KERALA = 20
SCRAPE_COUNT = 100
MIN_ICP_SCORE = 30

# --- Google Sheet tab and columns ---
SHEET_TAB = "Leads"
SHEET_COLUMNS = [
    "date", "full_name", "location", "restaurant_name", "profile_url",
    "scraper_email", "scraper_phone", "signalhire_email", "signalhire_phone",
    "ethnicity", "icp_score", "match_reason", "3pd_platform", "profile_summary", "feedback",
]

# --- Feedback values ---
FEEDBACK_INTERESTED = "interested"
FEEDBACK_NOT_INTERESTED = "not interested"
FEEDBACK_NO_RESPONSE = "no response"

# --- Ethnicity labels ---
ETHNICITY_INDIAN = "indian"
ETHNICITY_KERALA = "kerala"

# --- Apify search URL rotation ---
# Each entry has a stable `id` (used as the key in scraper_state for page tracking),
# the actual `url`, and a `weight` controlling random selection probability.
# Higher weight = picked more often. To bias toward a URL, increase its weight.
# Default weight is 1 if omitted. To add more URLs, append a new dict with a unique id.
SEARCH_URLS = [
    {
        "id": "indian_keyword",
        "url": "https://www.linkedin.com/sales/search/people?query=(spellCorrectionEnabled%3Atrue%2CrecentSearchParam%3A(id%3A4345641913%2CdoLogHistory%3Atrue)%2Cfilters%3AList((type%3AINDUSTRY%2Cvalues%3AList((id%3A3195%2Ctext%3AFood%2520%2526%2520Beverages%2CselectionType%3AINCLUDED)%2C(id%3A32%2Ctext%3ARestaurants%2CselectionType%3AINCLUDED)%2C(id%3A34%2Ctext%3AFood%2520and%2520Beverage%2520Services%2CselectionType%3AINCLUDED)%2C(id%3A23%2Ctext%3AFood%2520and%2520Beverage%2520Manufacturing%2CselectionType%3AINCLUDED)))%2C(type%3ACURRENT_TITLE%2Cvalues%3AList((id%3A8%2Ctext%3AChief%2520Executive%2520Officer%2CselectionType%3AINCLUDED)%2C(id%3A35%2Ctext%3AFounder%2CselectionType%3AINCLUDED)%2C(id%3A103%2Ctext%3ACo-Founder%2CselectionType%3AINCLUDED)%2C(id%3A1%2Ctext%3AOwner%2CselectionType%3AINCLUDED)%2C(id%3A195%2Ctext%3ACo-Owner%2CselectionType%3AINCLUDED)%2C(id%3A154%2Ctext%3AManaging%2520Partner%2CselectionType%3AINCLUDED)%2C(id%3A16%2Ctext%3AManaging%2520Director%2CselectionType%3AINCLUDED)%2C(id%3A18%2Ctext%3APartner%2CselectionType%3AINCLUDED)%2C(id%3A11878%2Ctext%3ACo%2520Partner%2CselectionType%3AINCLUDED)%2C(text%3ACEO%2CselectionType%3AINCLUDED)))%2C(type%3AREGION%2Cvalues%3AList((id%3A103644278%2Ctext%3AUnited%2520States%2CselectionType%3AINCLUDED)%2C(id%3A102095887%2Ctext%3ACalifornia%252C%2520United%2520States%2CselectionType%3AINCLUDED)%2C(id%3A101318387%2Ctext%3AFlorida%252C%2520United%2520States%2CselectionType%3AINCLUDED)%2C(id%3A102221843%2Ctext%3ANorth%2520America%2CselectionType%3AINCLUDED)%2C(id%3A90000070%2Ctext%3ANew%2520York%2520City%2520Metropolitan%2520Area%2CselectionType%3AINCLUDED)%2C(id%3A105080838%2Ctext%3ANew%2520York%252C%2520United%2520States%2CselectionType%3AINCLUDED)%2C(id%3A102748797%2Ctext%3ATexas%252C%2520United%2520States%2CselectionType%3AINCLUDED)%2C(id%3A90000084%2Ctext%3ASan%2520Francisco%2520Bay%2520Area%2CselectionType%3AINCLUDED)%2C(id%3A90000049%2Ctext%3ALos%2520Angeles%2520Metropolitan%2520Area%2CselectionType%3AINCLUDED)))%2C(type%3APROFILE_LANGUAGE%2Cvalues%3AList((id%3Aen%2Ctext%3AEnglish%2CselectionType%3AINCLUDED))))%2Ckeywords%3AINDIAN%2520OR%2520SOUTH%2520INDIAN%2520OR%2520NORTH%2520INDIAN%2520OR%2520EAST%2520INDIAN%2520OR%2520WEST%2520INDIAN%2520OR%2520ASIAN)&sessionId=x%2B1WV68yT5ikEX0JLGCY%2FQ%3D%3D",
    },
]
