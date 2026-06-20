"""
SWING Screener — VWAP · VPOC · VPA · VRSI
Upstox v3 OHLC endpoint → 1-day candles
Writes results into Google Sheet ("swing" tab)
"""

import os, sys, json, time, datetime, warnings, requests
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

BASE_URL = "https://api.upstox.com/v3/market-quote/ohlc"
HEADERS  = {"Authorization": f"Bearer {ACCESS_TOKEN}", "Accept": "application/json"}

# ── Stock list ─────────────────────────────
FNO_STOCKS = {
    "RELIANCE"   : ("NSE_EQ|INE002A01018", "Oil & Gas"),
    "TCS"        : ("NSE_EQ|INE467B01029", "IT"),
    "HDFCBANK"   : ("NSE_EQ|INE040A01034", "Banking"),
    "INFY"       : ("NSE_EQ|INE009A01021", "IT"),
    "ICICIBANK"  : ("NSE_EQ|INE090A01021", "Banking"),
    "SBIN"       : ("NSE_EQ|INE062A01020", "Banking"),
    "BHARTIARTL" : ("NSE_EQ|INE397D01024", "Telecom"),
    "KOTAKBANK"  : ("NSE_EQ|INE237A01028", "Banking"),
    "AXISBANK"   : ("NSE_EQ|INE238A01034", "Banking"),
    "LT"         : ("NSE_EQ|INE018A01030", "Infra"),
    "WIPRO"      : ("NSE_EQ|INE075A01022", "IT"),
    "HCLTECH"    : ("NSE_EQ|INE860A01027", "IT"),
    "MARUTI"     : ("NSE_EQ|INE585B01010", "Auto"),
    "SUNPHARMA"  : ("NSE_EQ|INE044A01036", "Pharma"),
    "BAJFINANCE" : ("NSE_EQ|INE296A01024", "NBFC"),
    "TITAN"      : ("NSE_EQ|INE280A01028", "Consumer"),
    "TATAMOTORS" : ("NSE_EQ|INE155A01022", "Auto"),
    "TECHM"      : ("NSE_EQ|INE669C01036", "IT"),
    "NTPC"       : ("NSE_EQ|INE733E01010", "Utilities"),
    "ONGC"       : ("NSE_EQ|INE213A01029", "Oil & Gas"),
    "ADANIPORTS" : ("NSE_EQ|INE742F01042", "Logistics"),
    "DRREDDY"    : ("NSE_EQ|INE089A01023", "Pharma"),
    "CIPLA"      : ("NSE_EQ|INE059A01026", "Pharma"),
    "EICHERMOT"  : ("NSE_EQ|INE066A01021", "Auto"),
    "HEROMOTOCO" : ("NSE_EQ|INE158A01026", "Auto"),
    "BPCL"       : ("NSE_EQ|INE029A01011", "Oil & Gas"),
    "HINDALCO"   : ("NSE_EQ|INE038A01020", "Metals"),
    "TATASTEEL"  : ("NSE_EQ|INE081A01012", "Metals"),
    "JSWSTEEL"   : ("NSE_EQ|INE019A01038", "Metals"),
    "DLF"        : ("NSE_EQ|INE271C01023", "Realty"),
    "INDUSINDBK" : ("NSE_EQ|INE095A01012", "Banking"),
    "HAVELLS"    : ("NSE_EQ|INE176B01034", "Electricals"),
    "COALINDIA"  : ("NSE_EQ|INE522F01014", "Mining"),
    "GRASIM"     : ("NSE_EQ|INE047A01021", "Cement"),
    "ULTRACEMCO" : ("NSE_EQ|INE481G01011", "Cement"),
    "POWERGRID"  : ("NSE_EQ|INE752E01010", "Utilities"),
    "VEDL"       : ("NSE_EQ|INE205A01025", "Metals"),
    "ZOMATO"     : ("NSE_EQ|INE758T01015", "Consumer Tech"),
    "HAL"        : ("NSE_EQ|INE066F01020", "Defence"),
    "BEL"        : ("NSE_EQ|INE263A01024", "Defence"),
    "IDFCFIRSTB" : ("NSE_EQ|INE092T01019", "Banking"),
    "BANDHANBNK" : ("NSE_EQ|INE545U01014", "Banking"),
    "PNB"        : ("NSE_EQ|INE160A01022", "Banking"),
    "CANBK"      : ("NSE_EQ|INE476A01022", "Banking"),
    "RECLTD"     : ("NSE_EQ|INE020B01018", "Finance"),
    "IRFC"       : ("NSE_EQ|INE053F01010", "Finance"),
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

# ── Fetch OHLC data from Upstox v3 ─────────
def fetch_daily_ohlc(ikeys):
    params={"instrument_key":",".join(ikeys),"interval":"1d"}
    r=requests.get(BASE_URL,headers=HEADERS,params=params,timeout=15)
    if r.status_code!=200:
        return None,f"HTTP_{r.status_code}"
    return r.json(),"ok"
def analyse(symbol,ikey,sector,data):
    # Upstox v3 OHLC returns dict keyed by instrument_key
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
        "s":symbol,"sec":sector,"price":round(price,2),
        "change":round((price-df.iloc[0]["open"])/df.iloc[0]["open"]*100,2),
        "vwap":round(last["vwap"],2),"vrsi":round(last["vrsi"],1),
        "atrAbs":round(last["atr"],2),"vpoc":round(vpoc_price,2),
        "vpaSig":vpa_sig,"signal":sig["overall"],"score":sig["score"]
    },"ok"

def write_to_sheets(results):
    ws=get_worksheet()
    rows=[["Symbol","Sector","Price","Change%","VWAP","VRSI","ATR","VPOC","VPA_Sig","Signal","Score"]]
    for r in results:
        rows.append([r["s"],r["sec"],r["price"],r["change"],r["vwap"],r["vrsi"],
                     r["atrAbs"],r["vpoc"],r["vpaSig"],r["signal"],r["score"]])
    ws.clear(); ws.update(values=rows,range_name="A1")
    print("✓ Data written to Google Sheet (swing tab)")

def run_scan():
    keys=[ikey for ikey,_ in FNO_STOCKS.values()]
    data,status=fetch_daily_ohlc(keys)
    if status!="ok": print("Fetch error:",status); return
    results=[]
    for sym,(ikey,sec) in FNO_STOCKS.items():
        res,st=analyse(sym,ikey,sec,data)
        if res: results.append(res); print(f"{sym}: {res['signal']} Score={res['score']}")
        else: print(f"{sym}: {st}")
        time.sleep(0.2)
    if results: write_to_sheets(results)
    else: print("No results.")

def main():
    run_scan()

if __name__=="__main__": main()
