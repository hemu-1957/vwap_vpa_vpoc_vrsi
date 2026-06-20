import os, sys, json, requests, datetime, pandas as pd, gspread
from oauth2client.service_account import ServiceAccountCredentials

# Import stock list and indicators from your main screener
from screener_intraday_sheets import FNO_STOCKS, INDEX_ANALYSIS
from indicators import compute_vwap, compute_vpoc, compute_vpa, compute_vrsi, compute_atr, compute_ohl_signal, build_signals

ACCESS_TOKEN = os.environ.get("UPSTOX_TOKEN", "")
SHEET_ID     = os.environ.get("MY_SHEET", "")
CREDS_JSON   = os.environ.get("GOOGLE_CREDENTIALS", "")

BASE_URL = "https://api.upstox.com/v2"
HEADERS  = {"Authorization": f"Bearer {ACCESS_TOKEN}", "Accept": "application/json"}

def get_worksheet():
    creds_dict = json.loads(CREDS_JSON)
    scope  = ["https://www.googleapis.com/auth/spreadsheets",
              "https://www.googleapis.com/auth/drive"]
    creds  = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
    client = gspread.authorize(creds)
    wb     = client.open_by_key(SHEET_ID)
    try:
        ws = wb.worksheet("Intraday_Test")
    except gspread.exceptions.WorksheetNotFound:
        ws = wb.add_worksheet(title="Intraday_Test", rows=300, cols=30)
    return ws

def fetch_historical(ikey, start_date, end_date, interval="minute"):
    url = f"{BASE_URL}/historical-candle/{ikey}/{interval}/{start_date}/{end_date}"
    r = requests.get(url, headers=HEADERS, timeout=12)
    if r.status_code != 200:
        print(f"Error {r.status_code} for {ikey}")
        return None
    candles = r.json().get("data", {}).get("candles", [])
    df = pd.DataFrame(candles, columns=["timestamp","open","high","low","close","volume","oi"])
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    for col in ["open","high","low","close","volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.dropna()

def analyse(symbol, ikey, sector, start_date, end_date):
    df = fetch_historical(ikey, start_date, end_date, interval="minute")
    if df is None or df.empty:
        return None
    df = df.resample("5min", on="timestamp").agg(
        {"open":"first","high":"max","low":"min","close":"last","volume":"sum"}
    ).dropna().reset_index()

    df["vwap"] = compute_vwap(df)
    df["vrsi"] = compute_vrsi(df)
    df["atr"]  = compute_atr(df)
    vpoc_price, _ = compute_vpoc(df)
    vpa_sig, vpa_ratio = compute_vpa(df)
    ohl_sig = compute_ohl_signal(df)

    last = df.iloc[-1]
    sig = build_signals(
        price=last["close"], vwap=last["vwap"], vpoc=vpoc_price,
        vrsi=last["vrsi"], vpa_sig=vpa_sig, atr_pct=last["atr"]/last["close"]*100,
        change=(last["close"]-df.iloc[0]["open"])/df.iloc[0]["open"]*100,
        atr_abs=last["atr"], include_ohl=True, ohl_sig=ohl_sig,
    )

    return {
        "Symbol": symbol, "Sector": sector,
        "Price": round(last["close"],2),
        "VWAP": round(last["vwap"],2),
        "VRSI": round(last["vrsi"],1),
        "ATR": round(last["atr"],2),
        "VPOC": round(vpoc_price,2),
        "VPA_Sig": vpa_sig,
        "Signal": sig["overall"],
        "Score": sig["score"],
    }

def main():
    ws = get_worksheet()
    # Example: last week’s data
    start_date = "2024-06-10"
    end_date   = "2024-06-14"
    rows = [["Symbol","Sector","Price","VWAP","VRSI","ATR","VPOC","VPA_Sig","Signal","Score"]]
    for sym,(ikey,sec) in FNO_STOCKS.items():
        print(f"Testing {sym}...")
        result = analyse(sym, ikey, sec, start_date, end_date)
        if result:
            rows.append(list(result.values()))
    ws.clear()
    ws.update(values=rows, range_name="A1")
    print("✓ Historical test data written to Intraday_Test sheet")

if __name__ == "__main__":
    main()
