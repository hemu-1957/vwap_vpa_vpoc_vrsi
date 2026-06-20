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
    url = f"{BASE_URL}/user/profile"
    r = requests.get(url, headers=HEADERS, timeout=10)
    if r.status_code == 200:
        print("✓ Token is valid")
        return True
    else:
        print("✗ Token invalid:", r.status_code, r.text)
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
    if not check_token():
        sys.exit(1)
    # run_scan() is your existing function from the uploaded file
    run_scan(demo=False)

if __name__=="__main__":
    main()
