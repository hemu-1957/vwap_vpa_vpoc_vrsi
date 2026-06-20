"""
SWING / BTST SCREENER — VWAP · VPOC · VPA · VRSI
Upstox historical candles → 30-min → resampled to 1-hr
Writes: screener_swing.json + Google Sheet ("swing" tab)
"""

import os, sys, time, json, datetime, warnings
import threading, argparse, random, requests
import pandas as pd
import numpy as np
import gspread
from oauth2client.service_account import ServiceAccountCredentials

from indicators import (
    compute_vwap, compute_vpoc, compute_vpa,
    compute_vrsi, compute_atr, build_signals
)

warnings.filterwarnings("ignore")

# ── Secrets from GitHub Actions ─────────────
ACCESS_TOKEN = os.environ.get("UPSTOX_TOKEN", "")
SHEET_ID     = os.environ.get("MY_SHEET", "")
CREDS_JSON   = os.environ.get("GOOGLE_CREDENTIALS", "")

BASE_URL   = "https://api.upstox.com/v2"
HEADERS    = {"Authorization": f"Bearer {ACCESS_TOKEN}", "Accept": "application/json"}
JSON_FILE  = os.path.join(os.path.dirname(os.path.abspath(__file__)), "screener_swing.json")
IST        = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
MODE       = "SWING"
RESAMPLE   = "60min"     # 30-min candles → 1-hr bars
CANDLE_INT = "30minute"  # Upstox interval for historical endpoint
LOOKBACK_DAYS = 5
FNO_STOCKS = {
    "RELIANCE":("NSE_EQ|INE002A01018","Oil & Gas"),
    "TCS":("NSE_EQ|INE467B01029","IT"),
    "HDFCBANK":("NSE_EQ|INE040A01034","Banking"),
    # … keep full list from your file …
    "IRFC":("NSE_EQ|INE053F01010","Finance"),
}

INDEX_ANALYSIS = {
    "NIFTY 50":"NSE_INDEX|Nifty 50",
    "BANKNIFTY":"NSE_INDEX|Nifty Bank",
}

def fetch_and_resample(ikey):
    now  = datetime.datetime.now(IST)
    to_d = now.date()
    from_d = to_d - datetime.timedelta(days=LOOKBACK_DAYS*2)

    url = f"{BASE_URL}/historical-candle/{ikey}/{CANDLE_INT}/{from_d.isoformat()}/{to_d.isoformat()}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
    except requests.exceptions.ConnectionError:
        return None, "NO_INTERNET"
    if r.status_code == 401: return None, "TOKEN_EXPIRED"
    if r.status_code != 200: return None, f"HTTP_{r.status_code}"

    candles = r.json().get("data", {}).get("candles", [])
    if not candles: return None, "NO_DATA"

    df = pd.DataFrame(candles, columns=["timestamp","open","high","low","close","volume","oi"])
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    for col in ["open","high","low","close","volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna().sort_values("timestamp").set_index("timestamp")

    df1h = df.resample(RESAMPLE).agg({"open":"first","high":"max","low":"min","close":"last","volume":"sum"})
    df1h = df1h.dropna().reset_index()
    return (None, "TOO_FEW_BARS") if len(df1h) < 3 else (df1h, "ok")

def analyse(symbol,ikey,sector):
    df,err=fetch_and_resample(ikey)
    if df is None: return None,err
    df["vwap"]=compute_vwap(df); df["vrsi"]=compute_vrsi(df); df["atr"]=compute_atr(df)
    vpoc_price,_=compute_vpoc(df); vpa_sig,vpa_ratio=compute_vpa(df)
    last=df.iloc[-1]; price=float(last["close"])
    sig=build_signals(price=price,vwap=last["vwap"],vpoc=vpoc_price,
                      vrsi=last["vrsi"],vpa_sig=vpa_sig,
                      atr_pct=last["atr"]/price*100,change=(price-df.iloc[0]["open"])/df.iloc[0]["open"]*100,
                      atr_abs=last["atr"],include_ohl=False)
    return {
        "s":symbol,"sec":sector,"price":round(price,2),"change":round((price-df.iloc[0]["open"])/df.iloc[0]["open"]*100,2),
        "vwap":round(last["vwap"],2),"vrsi":round(last["vrsi"],1),"atrAbs":round(last["atr"],2),
        "vpoc":round(vpoc_price,2),"vpaSig":vpa_sig,"score":sig["score"],"signal":sig["overall"]
    },"ok"
def get_worksheet():
    if not CREDS_JSON or not SHEET_ID:
        print("ERROR: GOOGLE_CREDENTIALS or MY_SHEET secret missing."); sys.exit(1)
    creds_dict=json.loads(CREDS_JSON)
    scope=["https://www.googleapis.com/auth/spreadsheets","https://www.googleapis.com/auth/drive"]
    creds=ServiceAccountCredentials.from_json_keyfile_dict(creds_dict,scope)
    client=gspread.authorize(creds); wb=client.open_by_key(SHEET_ID)
    try: ws=wb.worksheet("swing")
    except gspread.exceptions.WorksheetNotFound:
        ws=wb.add_worksheet(title="swing",rows=300,cols=30)
    return ws

def write_to_sheets(results):
    ws=get_worksheet()
    rows=[["Symbol","Sector","Price","Change%","VWAP","VRSI","ATR","VPOC","VPA_Sig","Signal","Score"]]
    for r in results:
        rows.append([r["s"],r["sec"],r["price"],r["change"],r["vwap"],r["vrsi"],r["atrAbs"],r["vpoc"],r["vpaSig"],r["signal"],r["score"]])
    ws.clear(); ws.update(values=rows,range_name="A1")
    print("✓ Data written to Google Sheet (swing tab)")

def run_scan():
    results=[]
    for sym,(ikey,sec) in FNO_STOCKS.items():
        res,status=analyse(sym,ikey,sec)
        if res: results.append(res); print(f"{sym}: {res['signal']} Score={res['score']}")
        else: print(f"{sym}: {status}")
        time.sleep(0.3)
    if results: write_to_sheets(results)
    else: print("No results.")

def main():
    run_scan()

if __name__=="__main__": main()

