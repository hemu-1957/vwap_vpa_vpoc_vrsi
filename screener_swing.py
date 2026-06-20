"""
HYBRID SWING Screener — VWAP · VPOC · VPA · VRSI
- Token check (v2 /user/profile)
- Indices via v3 OHLC
- Equities via v2 historical candles
Writes results into Google Sheet ("swing" tab)
"""

import os, sys, json, time, warnings, requests, datetime
import pandas as pd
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

HEADERS  = {"Authorization": f"Bearer {ACCESS_TOKEN}", "Accept": "application/json"}
IST      = datetime.timezone(datetime.timedelta(hours=5, minutes=30))

# ── Stock list ─────────────────────────────
FNO_STOCKS = {
    "RELIANCE":("NSE_EQ|INE002A01018","Oil & Gas"),
    "TCS":("NSE_EQ|INE467B01029","IT"),
    "HDFCBANK":("NSE_EQ|INE040A01034","Banking"),
    "INFY":("NSE_EQ|INE009A01021","IT"),
    "ICICIBANK":("NSE_EQ|INE090A01021","Banking"),
    "SBIN":("NSE_EQ|INE062A01020","Banking"),
    "IRFC":("NSE_EQ|INE053F01010","Finance"),
}

INDEX_ANALYSIS = {
    "NIFTY 50":"NSE_INDEX|Nifty 50",
    "BANKNIFTY":"NSE_INDEX|Nifty Bank",
}

# ── Google Sheets connection ───────────────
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

# ── Token check (v2 profile) ───────────────
def check_token():
    url="https://api.upstox.com/v2/user/profile"
    r=requests.get(url,headers=HEADERS,timeout=10)
    if r.status_code==200:
        print("✓ Token is valid")
        return True
    else:
        print("✗ Token invalid:",r.status_code,r.text)
        return False

def fetch_with_fallback(symbol, ikey, sector):
    """
    Try v3 OHLC first. If NO_DATA or HTTP error, fall back to v2 historical candles.
    Returns (result_dict, status)
    """

    # --- Try v3 OHLC ---
    try:
        url_v3 = "https://api.upstox.com/v3/market-quote/ohlc"
        params = {"instrument_key": ikey, "interval": "1d"}
        r = requests.get(url_v3, headers=HEADERS, params=params, timeout=15)
        if r.status_code == 200:
            ohlc = r.json().get("data", {}).get(ikey, {}).get("ohlc", {})
            if ohlc:
                df = pd.DataFrame([ohlc])
                df["open"]=pd.to_numeric(df["open"]); df["high"]=pd.to_numeric(df["high"])
                df["low"]=pd.to_numeric(df["low"]); df["close"]=pd.to_numeric(df["close"])
                df["volume"]=pd.to_numeric(df.get("volume",0))
                df["vwap"]=compute_vwap(df); df["vrsi"]=compute_vrsi(df); df["atr"]=compute_atr(df)
                vpoc_price,_=compute_vpoc(df); vpa_sig,vpa_ratio=compute_vpa(df)
                last=df.iloc[-1]; price=float(last["close"])
                sig=build_signals(price=price,vwap=last["vwap"],vpoc=vpoc_price,
                                  vrsi=last["vrsi"],vpa_sig=vpa_sig,
                                  atr_pct=last["atr"]/price*100 if price>0 else 0,
                                  change=(price-df.iloc[0]["open"])/df.iloc[0]["open"]*100,
                                  atr_abs=last["atr"],include_ohl=False)
                return {
                    "s":symbol,"sec":sector,"price":round(price,2),
                    "change":round((price-df.iloc[0]["open"])/df.iloc[0]["open"]*100,2),
                    "vwap":round(last["vwap"],2),"vrsi":round(last["vrsi"],1),
                    "atrAbs":round(last["atr"],2),"vpoc":round(vpoc_price,2),
                    "vpaSig":vpa_sig,"signal":sig["overall"],"score":sig["score"]
                }, "ok"
    except Exception as e:
        print(f"{symbol}: v3 error {e}")

    # --- Fall back to v2 historical ---
    try:
        to_d = datetime.date.today()
        from_d = to_d - datetime.timedelta(days=5)
        url_v2 = f"https://api.upstox.com/v2/historical-candle/{ikey}/day/{from_d.isoformat()}/{to_d.isoformat()}"
        r = requests.get(url_v2, headers=HEADERS, timeout=15)
        if r.status_code == 200:
            candles = r.json().get("data", {}).get("candles", [])
            if candles:
                df = pd.DataFrame(candles, columns=["ts","open","high","low","close","volume","oi"])
                df["open"]=pd.to_numeric(df["open"]); df["high"]=pd.to_numeric(df["high"])
                df["low"]=pd.to_numeric(df["low"]); df["close"]=pd.to_numeric(df["close"])
                df["volume"]=pd.to_numeric(df["volume"])
                df["vwap"]=compute_vwap(df); df["vrsi"]=compute_vrsi(df); df["atr"]=compute_atr(df)
                vpoc_price,_=compute_vpoc(df); vpa_sig,vpa_ratio=compute_vpa(df)
                last=df.iloc[-1]; price=float(last["close"])
                sig=build_signals(price=price,vwap=last["vwap"],vpoc=vpoc_price,
                                  vrsi=last["vrsi"],vpa_sig=vpa_sig,
                                  atr_pct=last["atr"]/price*100 if price>0 else 0,
                                  change=(price-df.iloc[0]["open"])/df.iloc[0]["open"]*100,
                                  atr_abs=last["atr"],include_ohl=False)
                return {
                    "s":symbol,"sec":sector,"price":round(price,2),
                    "change":round((price-df.iloc[0]["open"])/df.iloc[0]["open"]*100,2),
                    "vwap":round(last["vwap"],2),"vrsi":round(last["vrsi"],1),
                    "atrAbs":round(last["atr"],2),"vpoc":round(vpoc_price,2),
                    "vpaSig":vpa_sig,"signal":sig["overall"],"score":sig["score"]
                }, "ok"
    except Exception as e:
        print(f"{symbol}: v2 error {e}")

    return None, "NO_DATA"

# ── Analyse functions ───────────────
def analyse_equity(symbol,ikey,sector):
    df,status=fetch_equity_daily(ikey)
    if df is None: return None,status
    df["vwap"]=compute_vwap(df); df["vrsi"]=compute_vrsi(df); df["atr"]=compute_atr(df)
    vpoc_price,_=compute_vpoc(df); vpa_sig,vpa_ratio=compute_vpa(df)
    last=df.iloc[-1]; price=float(last["close"])
    sig=build_signals(price=price,vwap=last["vwap"],vpoc=vpoc_price,
                      vrsi=last["vrsi"],vpa_sig=vpa_sig,
                      atr_pct=last["atr"]/price*100 if price>0 else 0,
                      change=(price-df.iloc[0]["open"])/df.iloc[0]["open"]*100,
                      atr_abs=last["atr"],include_ohl=False)
    return {
        "s":symbol,"sec":sector,"price":round(price,2),
        "change":round((price-df.iloc[0]["open"])/df.iloc[0]["open"]*100,2),
        "vwap":round(last["vwap"],2),"vrsi":round(last["vrsi"],1),
        "atrAbs":round(last["atr"],2),"vpoc":round(vpoc_price,2),
        "vpaSig":vpa_sig,"signal":sig["overall"],"score":sig["score"]
    },"ok"

def analyse_index(symbol,ikey):
    data,status=fetch_index_ohlc(ikey)
    if status!="ok": return None,status
    ohlc=data.get("data",{}).get(ikey,{}).get("ohlc",{})
    if not ohlc: return None,"NO_DATA"
    df=pd.DataFrame([ohlc])
    df["open"]=pd.to_numeric(df["open"]); df["high"]=pd.to_numeric(df["high"])
    df["low"]=pd.to_numeric(df["low"]); df["close"]=pd.to_numeric(df["close"])
    df["volume"]=pd.to_numeric(df.get("volume",0))
    df["vwap"]=compute_vwap(df); df["vrsi"]=compute_vrsi(df); df["atr"]=compute_atr(df)
    vpoc_price,_=compute_vpoc(df); vpa_sig,vpa_ratio=compute_vpa(df)
    last=df.iloc[-1]; price=float(last["close"])
    sig=build_signals(price=price,vwap=last["vwap"],vpoc=vpoc_price,
                      vrsi=last["vrsi"],vpa_sig=vpa_sig,
                      atr_pct=last["atr"]/price*100 if price>0 else 0,
                      change=(price-df.iloc[0]["open"])/df.iloc[0]["open"]*100,
                      atr_abs=last["atr"],include_ohl=False)
    return {
        "s":symbol,"sec":"Index","price":round(price,2),
        "change":round((price-df.iloc[0]["open"])/df.iloc[0]["open"]*100,2),
        "vwap":round(last["vwap"],2),"vrsi":round(last["vrsi"],1),
        "atrAbs":round(last["atr"],2),"vpoc":round(vpoc_price,2),
        "vpaSig":vpa_sig,"signal":sig["overall"],"score":sig["score"]
    },"ok"

# ── Write to Google Sheets ───────────────
def write_to_sheets(results):
    ws=get_worksheet()
    rows=[["Symbol","Sector","Price","Change%","VWAP","VRSI","ATR","VPOC","VPA_Sig","Signal","Score"]]
    for r in results:
        rows.append([r["s"],r["sec"],r["price"],r["change"],r["vwap"],r["vrsi"],
                     r["atrAbs"],r["vpoc"],r["vpaSig"],r["signal"],r["score"]])
    ws.clear()
    ws.update(values=rows, range_name="A1")
    print("✓ Data written to Google Sheet (swing tab)")

def run_scan():
    # 1. Check token validity
    if not check_token():
        return

    results=[]

    # 2. Indices (use fallback)
    for sym,ikey in INDEX_ANALYSIS.items():
        res,st = fetch_with_fallback(sym, ikey, "Index")
        if res:
            results.append(res)
            print(f"{sym}: {res['signal']} Score={res['score']}")
        else:
            print(f"{sym}: {st}")
        time.sleep(0.2)

    # 3. Equities (use fallback)
    for sym,(ikey,sec) in FNO_STOCKS.items():
        res,st = fetch_with_fallback(sym, ikey, sec)
        if res:
            results.append(res)
            print(f"{sym}: {res['signal']} Score={res['score']}")
        else:
            print(f"{sym}: {st}")
        time.sleep(0.2)

    # 4. Write to Google Sheets
    if results:
        write_to_sheets(results)
    else:
        print("No results.")

def main():
    run_scan()

if __name__=="__main__":
    main()

