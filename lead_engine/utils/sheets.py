import json
import logging
import gspread
from google.oauth2.service_account import Credentials
from config import GOOGLE_SERVICE_ACCOUNT_JSON, GOOGLE_SHEET_ID, SHEET_TAB, SHEET_COLUMNS

logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

_sheet_client = None


def get_sheet_client() -> gspread.Client:
    global _sheet_client
    if _sheet_client is None:
        if not GOOGLE_SERVICE_ACCOUNT_JSON:
            raise ValueError("GOOGLE_SERVICE_ACCOUNT_JSON environment variable is not set.")
        service_account_info = json.loads(GOOGLE_SERVICE_ACCOUNT_JSON)
        creds = Credentials.from_service_account_info(service_account_info, scopes=SCOPES)
        _sheet_client = gspread.authorize(creds)
        logger.info("Google Sheets client initialised.")
    return _sheet_client


def _get_worksheet() -> gspread.Worksheet:
    client = get_sheet_client()
    spreadsheet = client.open_by_key(GOOGLE_SHEET_ID)
    return spreadsheet.worksheet(SHEET_TAB)


def append_rows(rows: list):
    ws = _get_worksheet()
    ws.append_rows(rows, value_input_option="USER_ENTERED")
    logger.info("Appended %d row(s) to Google Sheet.", len(rows))


def get_rows_by_date_and_feedback(date: str, feedback: str) -> list:
    ws = _get_worksheet()
    all_records = ws.get_all_records()
    matched = [
        r for r in all_records
        if str(r.get("date", "")).strip() == date
        and str(r.get("feedback", "")).strip().lower() == feedback.lower()
    ]
    logger.info(
        "Found %d row(s) with date=%s, feedback=%s.", len(matched), date, feedback
    )
    return matched


def get_all_rows_by_feedback(feedback: str) -> list:
    ws = _get_worksheet()
    all_records = ws.get_all_records()
    matched = [
        r for r in all_records
        if str(r.get("feedback", "")).strip().lower() == feedback.lower()
    ]
    logger.info("Found %d row(s) with feedback=%s.", len(matched), feedback)
    return matched


def ensure_leads_tab() -> None:
    client = get_sheet_client()
    spreadsheet = client.open_by_key(GOOGLE_SHEET_ID)
    titles = [ws.title for ws in spreadsheet.worksheets()]
    if SHEET_TAB not in titles:
        spreadsheet.worksheets()[0].update_title(SHEET_TAB)
        logger.info("Renamed first worksheet to '%s'.", SHEET_TAB)


def write_headers(headers: list):
    ensure_leads_tab()
    ws = _get_worksheet()
    ws.update("A1", [headers])
    logger.info("Written %d headers to row 1.", len(headers))


def create_sheet_with_headers(headers: list) -> str:
    client = get_sheet_client()
    spreadsheet = client.create("Korefi Leads")
    ws = spreadsheet.sheet1
    ws.update_title(SHEET_TAB)
    ws.append_row(headers)
    sheet_id = spreadsheet.id
    logger.info("Created Google Sheet with ID: %s", sheet_id)
    return sheet_id
