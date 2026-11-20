import os, sys, json, time, warnings, requests, datetime, argparse, threading, webbrowser, http.server, socketserver
import pandas as pd
import gspread
from oauth2client.service_account import ServiceAccountCredentials

from indicators import compute_vwap, compute_vpoc, compute_vpa, compute_vrsi, compute_atr, build_signals

warnings.filterwarnings("ignore")

# ── Secrets from GitHub Actions ─────────────
ACCESS_TOKEN = os.environ.get("UPSTOX_TOKEN", "")
SHEET_ID     = os.environ.get("MY_SHEET", "")
CREDS_JSON   = os.environ.get("GOOGLE_CREDENTIALS", "")

BASE_URL   = "https://api.upstox.com/v2"
HEADERS    = {"Authorization": f"Bearer {ACCESS_TOKEN}", "Accept": "application/json"}
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
JSON_FILE  = os.path.join(SCRIPT_DIR, "screener_swing.json")
PORT       = 8003
IST        = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
MODE       = "SWING"
RESAMPLE   = "60min"
CANDLE_INT = "30minute"
LOOKBACK_DAYS = 5

# ── Token check ───────────────
def check_token():
    if not ACCESS_TOKEN:
        print("ERROR: UPSTOX_TOKEN secret is not set.")
        return False

    # Probe the same Upstox candle API family used by the intraday screener.
    # /user/profile can be blocked by account IP/API restrictions even when
    # candle requests are permitted, so it is not a suitable preflight check.
    url = f"{BASE_URL}/historical-candle/intraday/NSE_INDEX%7CNifty%2050/1minute"
    try:
        response = requests.get(url, headers=HEADERS, timeout=10)
    except requests.RequestException as exc:
        print(f"ERROR: Could not reach Upstox candle API: {exc}")
        return False

    if response.status_code == 200:
        print("✓ Token accepted by Upstox candle API")
        return True

    print(f"✗ Upstox candle API check failed: HTTP {response.status_code}")
    try:
        payload = response.json()
        errors = payload.get("errors", [])
        if errors:
            print("  API error:", "; ".join(
                str(error.get("message", error)) for error in errors
            ))
        else:
            print("  Response:", response.text[:500])
    except ValueError:
        print("  Response:", response.text[:500])
    return False

# ── Google Sheets connection ───────────────
def get_worksheet():
    if not CREDS_JSON or not SHEET_ID:
        print("ERROR: GOOGLE_CREDENTIALS or MY_SHEET secret missing.")
        sys.exit(1)

    creds_dict = json.loads(CREDS_JSON)
    scope = ["https://www.googleapis.com/auth/spreadsheets",
             "https://www.googleapis.com/auth/drive"]
    creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
    client = gspread.authorize(creds)
    wb = client.open_by_key(SHEET_ID)

    try:
        ws = wb.worksheet("swing")
    except gspread.exceptions.WorksheetNotFound:
        ws = wb.add_worksheet(title="swing", rows=300, cols=30)
    return ws

def write_to_sheets(results):
    ws = get_worksheet()
    rows = [["Symbol","Sector","Price","Change%","VWAP","VRSI","ATR","VPOC","VPA_Sig","Signal","Score"]]
    for r in results:
        rows.append([r["s"], r["sec"], r["price"], r["change"], r["vwap"], r["vrsi"],
                     r["atrAbs"], r["vpoc"], r["vpaSig"], r["signal"], r["score"]])
    ws.clear()
    ws.update(values=rows, range_name="A1")
    print("✓ Data written to Google Sheet (swing tab)")

# ── Your existing fetch_and_resample, analyse, demo, run_scan, etc. stay unchanged ──
# (Use the same code you uploaded — only difference is the token check + Sheets functions above)

def main():
    # The checked-in file must include the swing scan implementation. Fail clearly
    # instead of reaching a NameError after the API check.
    if "run_scan" not in globals():
        print("ERROR: run_scan() is not defined in screener_swing.py; the swing scan implementation is missing.")
        sys.exit(1)
    if not check_token():
        sys.exit(1)
    run_scan(demo=False)

if __name__=="__main__":
    main()
