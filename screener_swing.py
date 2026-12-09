"""Swing screener using Upstox 30-minute candles and Google Sheets.sheet vwap_vpa_vrsi_vpoc and tab swing"""

import datetime
import json
import os
import sys
import time
import warnings
from urllib.parse import quote

import gspread
import pandas as pd
import requests
from oauth2client.service_account import ServiceAccountCredentials

from fnostocks import FNO_STOCKS
from indicators import (
    build_signals,
    compute_atr,
    compute_vpa,
    compute_vpoc,
    compute_vrsi,
    compute_vwap,
)

warnings.filterwarnings("ignore")

ACCESS_TOKEN = os.environ.get("UPSTOX_TOKEN", "")
SHEET_ID = os.environ.get("MY_SHEET", "")
CREDS_JSON = os.environ.get("GOOGLE_CREDENTIALS", "")
BASE_URL = "https://api.upstox.com/v2"
HEADERS = {"Authorization": f"Bearer {ACCESS_TOKEN}", "Accept": "application/json"}
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
CANDLE_INTERVAL = "30minute"
LOOKBACK_DAYS = 5

INDEX_ANALYSIS = {
    "NIFTY 50": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
}


def candle_url(instrument_key, to_date, from_date):
    encoded_key = quote(instrument_key, safe="")
    return (
        f"{BASE_URL}/historical-candle/{encoded_key}/"
        f"{CANDLE_INTERVAL}/{to_date}/{from_date}"
    )


def check_token():
    """Check auth against the historical-candle API used by this screener."""
    if not ACCESS_TOKEN:
        print("ERROR: UPSTOX_TOKEN secret is not set.")
        return False

    today = datetime.datetime.now(IST).date()
    start = today - datetime.timedelta(days=LOOKBACK_DAYS)
    url = candle_url(INDEX_ANALYSIS["NIFTY 50"], today.isoformat(), start.isoformat())
    try:
        response = requests.get(url, headers=HEADERS, timeout=15)
    except requests.RequestException as exc:
        print(f"ERROR: Could not reach Upstox historical-candle API: {exc}")
        return False

    if response.status_code == 200:
        print("✓ Upstox historical-candle API accepted the request")
        return True

    print(f"✗ Upstox historical-candle check failed: HTTP {response.status_code}")
    try:
        payload = response.json()
        errors = payload.get("errors", [])
        if errors:
            for error in errors:
                print("  API error:", error.get("message", error))
        else:
            print("  Response:", response.text[:500])
    except ValueError:
        print("  Response:", response.text[:500])
    return False


def get_candles(instrument_key):
    """Fetch, normalize, and validate recent 30-minute candles."""
    today = datetime.datetime.now(IST).date()
    start = today - datetime.timedelta(days=LOOKBACK_DAYS)
    url = candle_url(instrument_key, today.isoformat(), start.isoformat())

    try:
        response = requests.get(url, headers=HEADERS, timeout=20)
    except requests.RequestException as exc:
        return None, f"REQUEST_ERROR: {exc}"

    if response.status_code != 200:
        try:
            payload = response.json()
            messages = [str(error.get("message", error))
                        for error in payload.get("errors", [])]
            detail = "; ".join(messages) or response.text[:300]
        except ValueError:
            detail = response.text[:300]
        return None, f"HTTP_{response.status_code}: {detail}"

    try:
        candles = response.json().get("data", {}).get("candles", [])
    except (ValueError, AttributeError) as exc:
        return None, f"INVALID_RESPONSE: {exc}"

    if not candles:
        return None, "NO_CANDLES"

    df = pd.DataFrame(
        candles,
        columns=["timestamp", "open", "high", "low", "close", "volume", "oi"],
    )
    for column in ("open", "high", "low", "close", "volume"):
        df[column] = pd.to_numeric(df[column], errors="coerce")
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df = (df.dropna(subset=["timestamp", "open", "high", "low", "close"])
            .sort_values("timestamp")
            .reset_index(drop=True))

    if df.empty:
        return None, "NO_VALID_CANDLES"
    df["volume"] = df["volume"].fillna(0)
    return df, "ok"


def analyse(symbol, instrument_key, sector):
    df, status = get_candles(instrument_key)
    if df is None:
        return None, status

    df["vwap"] = compute_vwap(df)
    df["vrsi"] = compute_vrsi(df)
    df["atr"] = compute_atr(df)
    vpoc_price, _ = compute_vpoc(df)
    vpa_signal, _ = compute_vpa(df)

    last = df.iloc[-1]
    price = float(last["close"])
    first_open = float(df.iloc[0]["open"])
    change = (price - first_open) / first_open * 100 if first_open else 0.0
    vwap = float(last["vwap"])
    vrsi = float(last["vrsi"])
    atr_abs = float(last["atr"])
    atr_pct = atr_abs / price * 100 if price > 0 else 0.0

    signals = build_signals(
        price=price,
        vwap=vwap,
        vpoc=vpoc_price,
        vrsi=vrsi,
        vpa_sig=vpa_signal,
        atr_pct=atr_pct,
        change=change,
        atr_abs=atr_abs,
        include_ohl=False,
    )

    return {
        "s": symbol,
        "sec": sector,
        "price": round(price, 2),
        "change": round(change, 2),
        "vwap": round(vwap, 2),
        "vrsi": round(vrsi, 1),
        "atrAbs": round(atr_abs, 2),
        "vpoc": round(float(vpoc_price), 2),
        "vpaSig": vpa_signal,
        "signal": signals["overall"],
        "score": signals["score"],
    }, "ok"


def get_worksheet():
    if not CREDS_JSON or not SHEET_ID:
        raise RuntimeError("GOOGLE_CREDENTIALS or MY_SHEET secret is missing")

    creds_dict = json.loads(CREDS_JSON)
    scope = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
    client = gspread.authorize(creds)
    workbook = client.open_by_key(SHEET_ID)
    try:
        return workbook.worksheet("swing")
    except gspread.exceptions.WorksheetNotFound:
        return workbook.add_worksheet(title="swing", rows=300, cols=30)


def write_to_sheets(results):
    worksheet = get_worksheet()
    rows = [[
        "Symbol", "Sector", "Price", "Change%", "VWAP", "VRSI",
        "ATR", "VPOC", "VPA_Sig", "Signal", "Score",
    ]]
    for result in sorted(results, key=lambda row: row["score"], reverse=True):
        rows.append([
            result["s"], result["sec"], result["price"], result["change"],
            result["vwap"], result["vrsi"], result["atrAbs"], result["vpoc"],
            result["vpaSig"], result["signal"], result["score"],
        ])
    worksheet.clear()
    worksheet.update(values=rows, range_name="A1")
    print(f"✓ Wrote {len(results)} results to Google Sheet (swing tab)")


def run_scan():
    if not check_token():
        return False

    results = []
    instruments = [(name, key, "Index") for name, key in INDEX_ANALYSIS.items()]
    instruments.extend(
        (symbol, key, sector) for symbol, (key, sector) in FNO_STOCKS.items()
    )

    print(f"Scanning {len(instruments)} instruments with {CANDLE_INTERVAL} candles...")
    for index, (symbol, instrument_key, sector) in enumerate(instruments, start=1):
        result, status = analyse(symbol, instrument_key, sector)
        if result:
            results.append(result)
            print(f"[{index}/{len(instruments)}] {symbol}: {result['signal']} Score={result['score']}")
        else:
            print(f"[{index}/{len(instruments)}] {symbol}: skipped ({status})")
        time.sleep(0.15)

    if not results:
        print("ERROR: No instrument data was retrieved; nothing was written to Sheets.")
        return False

    write_to_sheets(results)
    return True


def main():
    try:
        if not run_scan():
            sys.exit(1)
    except (gspread.exceptions.GSpreadException, json.JSONDecodeError, KeyError, ValueError) as exc:
        print(f"ERROR: Screener failed: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
