"""
INTRADAY SCREENER → GOOGLE SHEETS
VWAP · VPOC · VPA · VRSI · OHL
Upstox 1-min candles → resampled to 5-min

GitHub Secrets required:
  UPSTOX_TOKEN        — Upstox access token
  GOOGLE_CREDENTIALS  — Google service account JSON (entire file contents)
  MY_SHEET            — Google Sheet ID

Sheet layout:
  Row 1       : Header
  Row 2–3     : NIFTY 50 + BANKNIFTY (index analysis)
  Row 4       : Section divider
  Row 5+      : F&O stocks sorted by score ↓
"""

import os, sys, time, json, datetime, warnings, csv
import requests
import pandas as pd
import numpy as np
import gspread
from gspread_formatting import (
    CellFormat, Color, TextFormat,
    set_frozen, set_column_width, batch_updater
)
from oauth2client.service_account import ServiceAccountCredentials

# ── shared indicator engine (must be in same repo folder) ──────────
from indicators import (
    compute_vwap, compute_vpoc, compute_vpa,
    compute_vrsi, compute_atr, compute_ohl_signal, build_signals
)
from fnostocks import FNO_STOCKS
warnings.filterwarnings("ignore")

# ════════════════════════════════════════════
#  CONFIG  (all from GitHub Secrets)
# ════════════════════════════════════════════
ACCESS_TOKEN = os.environ.get("UPSTOX_TOKEN", "")
SHEET_ID     = os.environ.get("MY_SHEET", "")
CREDS_JSON   = os.environ.get("GOOGLE_CREDENTIALS", "")

BASE_URL = "https://api.upstox.com/v2"
HEADERS  = {"Authorization": f"Bearer {ACCESS_TOKEN}", "Accept": "application/json"}
IST      = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
RESAMPLE = "5min"

# ════════════════════════════════════════════
#  COLOUR HELPERS
# ════════════════════════════════════════════
def rgb(r, g, b): return Color(r/255, g/255, b/255)

C = {
    "hdr_bg"    : rgb(15,  15,  25),
    "idx_bg"    : rgb(10,  30,  55),
    "sec_bg"    : rgb(18,  18,  18),
    "alt1"      : rgb(22,  22,  32),
    "alt2"      : rgb(16,  16,  24),
    "sbull_bg"  : rgb(0,   80,  0),
    "bull_bg"   : rgb(0,   55,  0),
    "brk_bg"    : rgb(75,  55,  0),
    "bear_bg"   : rgb(85,  0,   0),
    "sbear_bg"  : rgb(110, 0,   0),
    "neut_bg"   : rgb(38,  38,  38),
    "ohl_bull"  : rgb(0,   100, 40),
    "ohl_bear"  : rgb(110, 0,   0),
    "white"     : rgb(255, 255, 255),
    "green"     : rgb(0,   220, 90),
    "red"       : rgb(255, 75,  75),
    "yellow"    : rgb(255, 205, 0),
    "cyan"      : rgb(0,   195, 215),
    "teal"      : rgb(0,   210, 180),   # ← ADD THIS (was missing, caused KeyError)
    "orange"    : rgb(255, 159, 67),
    "gray"      : rgb(150, 150, 150),
    "muted"     : rgb(80,  80,  80),
}

SIG_BG = {
    "STRONG BULL": C["sbull_bg"], "BULLISH" : C["bull_bg"],
    "BREAKOUT"   : C["brk_bg"],  "NEUTRAL" : C["neut_bg"],
    "BEARISH"    : C["bear_bg"], "STRONG BEAR": C["sbear_bg"],
}

VPA_FG = {
    "STRONG_BUY" : C["green"],  "BUY"   : C["green"],
    "STRONG_SELL": C["red"],    "SELL"  : C["red"],
    "CHURN"      : C["yellow"], "WEAK"  : C["gray"],
}

def fmt(bg=None, fg=None, bold=False, size=9, italic=False):
    tf_kw = dict(fontSize=size, fontFamily="Roboto Mono", bold=bold, italic=italic)
    if fg: tf_kw["foregroundColor"] = fg
    kw = dict(textFormat=TextFormat(**tf_kw), wrapStrategy="CLIP")
    if bg: kw["backgroundColor"] = bg
    return CellFormat(**kw)

# REPLACE your current one-liner with this:
def col_letter(n):
    """Convert 0-based column index to A, B, ... Z, AA, AB, ..."""
    result = ""
    n += 1  # make 1-based
    while n > 0:
        n, remainder = divmod(n - 1, 26)
        result = chr(ord("A") + remainder) + result
    return result

# ════════════════════════════════════════════
#  GOOGLE SHEETS CONNECTION
# ════════════════════════════════════════════
def get_worksheet():
    if not CREDS_JSON or not SHEET_ID:
        print("ERROR: GOOGLE_CREDENTIALS or MY_SHEET secret missing.")
        sys.exit(1)
    creds_dict = json.loads(CREDS_JSON)
    scope  = ["https://www.googleapis.com/auth/spreadsheets",
              "https://www.googleapis.com/auth/drive"]
    creds  = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
    client = gspread.authorize(creds)
    wb     = client.open_by_key(SHEET_ID)
    try:
        ws = wb.worksheet("Intraday_5min")
    except gspread.exceptions.WorksheetNotFound:
        ws = wb.add_worksheet(title="Intraday_5min", rows=300, cols=30)
    return ws
"""
# ════════════════════════════════════════════
#  STOCKS
# ════════════════════════════════════════════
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
"""
INDEX_ANALYSIS = {
    "NIFTY 50"  : "NSE_INDEX|Nifty 50",
    "BANKNIFTY" : "NSE_INDEX|Nifty Bank",
}

# ════════════════════════════════════════════
#  MARKET STATUS
# ════════════════════════════════════════════
def market_status():
    now = datetime.datetime.now(IST)
    if now.weekday() >= 5:                   return False, "CLOSED (Weekend)"
    t = now.time()
    if t < datetime.time(9, 15):            return False, "PRE-MARKET"
    if t > datetime.time(15, 30):           return False, "CLOSED (after 15:30 IST)"
    return True, f"LIVE {now.strftime('%H:%M IST')}"

# ════════════════════════════════════════════
#  FETCH 1-MIN → RESAMPLE TO 5-MIN
# ════════════════════════════════════════════
def fetch_and_resample(ikey):
    url = f"{BASE_URL}/historical-candle/intraday/{ikey}/1minute"
    try:
        r = requests.get(url, headers=HEADERS, timeout=12)
    except requests.exceptions.ConnectionError:
        return None, "NO_INTERNET"
    except Exception as e:
        return None, f"FETCH_ERR:{e}"

    if r.status_code == 401: return None, "TOKEN_EXPIRED"
    if r.status_code != 200: return None, f"HTTP_{r.status_code}"

    try:
        candles = r.json().get("data", {}).get("candles", [])
    except Exception:
        return None, "JSON_ERR"

    if not candles: return None, "NO_DATA"

    candles = list(reversed(candles))
    df = pd.DataFrame(candles,
                      columns=["timestamp","open","high","low","close","volume","oi"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=False)
    for col in ["open","high","low","close","volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = (df.dropna(subset=["open","high","low","close"])
            .sort_values("timestamp")
            .set_index("timestamp"))

    df5 = df.resample(RESAMPLE, closed="left", label="left").agg(
        {"open":"first","high":"max","low":"min","close":"last","volume":"sum"})
    df5 = df5.dropna(subset=["open","close"])
    df5 = df5[df5["volume"] >= 0].reset_index()

    return (None, "TOO_FEW_BARS") if len(df5) < 2 else (df5, "ok")

# ════════════════════════════════════════════
#  KEY RESOLVER
# ════════════════════════════════════════════
_KEY_CACHE = {}

def get_key(symbol, isin_key):
    if symbol not in _KEY_CACHE:
        try:
            url = f"{BASE_URL}/market-quote/ltp?instrument_key={isin_key.replace('|','%7C')}"
            if requests.get(url, headers=HEADERS, timeout=8).status_code == 200:
                _KEY_CACHE[symbol] = isin_key
                return isin_key
        except Exception:
            pass
        _KEY_CACHE[symbol] = isin_key
    return _KEY_CACHE[symbol]

# ════════════════════════════════════════════
#  ANALYSE ONE INSTRUMENT
# ════════════════════════════════════════════
def analyse(symbol, ikey, sector, is_index=False):
    rkey = ikey if is_index else get_key(symbol, ikey)
    df, err = fetch_and_resample(rkey)

    if err in ("TOKEN_EXPIRED","NO_INTERNET"): return None, err
    if df is None: return None, err

    df["vwap"] = compute_vwap(df)
    df["vrsi"] = compute_vrsi(df)
    df["atr"]  = compute_atr(df)

    vpoc_price, _ = compute_vpoc(df)
    vpa_sig, vpa_ratio = compute_vpa(df)
    ohl_sig = compute_ohl_signal(df) if not is_index else "NONE"

    last    = df.iloc[-1]
    price   = float(last["close"])
    vwap    = float(last["vwap"])
    vrsi    = float(last["vrsi"])
    atr_abs = float(last["atr"])
    atr_pct = atr_abs / price * 100 if price > 0 else 0
    open_px = float(df.iloc[0]["open"])
    change  = (price - open_px) / open_px * 100 if open_px > 0 else 0
    volume  = int(df["volume"].sum())
    ctime   = pd.Timestamp(last["timestamp"]).strftime("%H:%M")

    sig = build_signals(
        price=price, vwap=vwap, vpoc=vpoc_price,
        vrsi=vrsi, vpa_sig=vpa_sig, atr_pct=atr_pct,
        change=change, atr_abs=atr_abs,
        include_ohl=not is_index, ohl_sig=ohl_sig,
    )

    return {
        "Symbol"    : symbol,
        "Sector"    : sector,
        "Price"     : round(price, 2),
        "Change%"   : round(change, 2),
        "VWAP"      : round(vwap, 2),
        "VWAP_Diff" : sig["vwap_diff"],
        "VWAP_Sig"  : sig["vwap_sig"],
        "VPOC"      : round(vpoc_price, 2),
        "VPOC_Diff" : sig["vpoc_diff"],
        "VPOC_Sig"  : sig["vpoc_sig"],
        "VRSI"      : round(vrsi, 1),
        "VRSI_Sig"  : sig["vrsi_sig"],
        "VPA_Sig"   : vpa_sig,
        "VPA_Ratio" : vpa_ratio,
        "ATR%"      : round(atr_pct, 2),
        "ATR_Abs"   : round(atr_abs, 2),
        "ATR_Sig"   : sig["atr_sig"],
        "Score"     : sig["score"],
        "Signal"    : sig["overall"],
        "Side"      : sig["side"],
        "Entry"     : sig["entry"],
        "StopLoss"  : sig["sl"],
        "SL%"       : sig["sl_pct"],
        "Target1"   : sig["target1"],
        "Target2"   : sig["target2"],
        "T1%"       : sig["t1_pct"],
        "T2%"       : sig["t2_pct"],
        "RR"        : sig["rr"],
        "OHL_Sig"   : ohl_sig,
        "Volume"    : volume,
        "LastCandle": ctime,
        "Bars"      : len(df),
    }, "ok"

# ════════════════════════════════════════════
#  COLUMN LAYOUT
# ════════════════════════════════════════════
COLS = [
    "Symbol","Sector","Price","Change%",
    "VWAP","VWAP_Diff","VWAP_Sig",
    "VPOC","VPOC_Diff","VPOC_Sig",
    "VRSI","VRSI_Sig",
    "VPA_Sig","VPA_Ratio",
    "ATR%","ATR_Abs","ATR_Sig",
    "Score","Signal","Side",
    "Entry","StopLoss","SL%",
    "Target1","Target2","T1%","T2%","RR",
    "OHL_Sig",
    "Volume","LastCandle","Bars","ScanTime",
]

COL_WIDTHS = [
    90, 80, 65, 55,           # Symbol Sector Price Change%
    65, 55, 55,               # VWAP VWAP_Diff VWAP_Sig
    65, 55, 55,               # VPOC VPOC_Diff VPOC_Sig
    45, 75,                   # VRSI VRSI_Sig
    75, 50,                   # VPA_Sig VPA_Ratio
    45, 55, 45,               # ATR% ATR_Abs ATR_Sig
    45, 80, 45,               # Score Signal Side
    65, 65, 45,               # Entry StopLoss SL%
    65, 65, 45, 45, 60,       # Target1 Target2 T1% T2% RR
    65,                       # OHL_Sig
    80, 55, 40, 140,          # Volume LastCandle Bars ScanTime
]

# ════════════════════════════════════════════
#  WRITE + FORMAT  (single batch call)
# ════════════════════════════════════════════

# ════════════════════════════════════════════
#  WRITE + FORMAT  (single batch call)
# ════════════════════════════════════════════

def write_to_sheets(ws, stock_results, index_results, scan_time):
# Replace ws with your actual worksheet object
#def write_to_sheets(ws, mock_stock_results, mock_index_results, scan_time="TEST"):


    rows     = []
    row_meta = []

    rows.append(COLS)
    row_meta.append(("header",))

    def build_row(r):
        return [r["Symbol"], r["Sector"], r["Price"], r["Change%"],
                r["VWAP"], r["VWAP_Diff"], r["VWAP_Sig"],
                r["VPOC"], r["VPOC_Diff"], r["VPOC_Sig"],
                r["VRSI"], r["VRSI_Sig"],
                r["VPA_Sig"], r["VPA_Ratio"],
                r["ATR%"], r["ATR_Abs"], r["ATR_Sig"],
                r["Score"], r["Signal"], r["Side"],
                r["Entry"], r["StopLoss"], r["SL%"],
                r["Target1"], r["Target2"], r["T1%"], r["T2%"], r["RR"],
                r["OHL_Sig"],
                r["Volume"], r["LastCandle"], r["Bars"], scan_time]

    if index_results:
        rows.append(["━━ INDEX SIGNALS  (VWAP · VPOC · VPA · VRSI — 5-min candles) ━━"]
                    + [""] * (len(COLS) - 1))
        row_meta.append(("section",))
        for r in index_results:
            rows.append(build_row(r))
            row_meta.append(("index", r["Signal"], r["Change%"], r["VRSI"],
                             r["Score"], r["VWAP_Sig"], r["VPA_Sig"], r["OHL_Sig"]))

    rows.append(["━━ F&O STOCKS  (sorted by score ↓)  ·  VWAP · VPOC · VPA · VRSI · OHL ━━"]
                + [""] * (len(COLS) - 1))
    row_meta.append(("section",))

    sorted_stocks = sorted(stock_results, key=lambda x: x["Score"], reverse=True)
    for i, r in enumerate(sorted_stocks):
        rows.append(build_row(r))
        row_meta.append(("stock", r["Signal"], r["Change%"], r["VRSI"],
                         r["Score"], r["VWAP_Sig"], r["VPA_Sig"], r["OHL_Sig"], i))

    ws.clear()
    ws.update(values=rows, range_name="A1")
    print(f"  ✓ Data written  ({len(rows)} rows)")

    try:
        for idx, width in enumerate(COL_WIDTHS):
            set_column_width(ws, col_letter(idx), width)
        print("  ✓ Column widths set")
    except Exception as e:
        print(f"  Column width warning: {e}")

    try:
        set_frozen(ws, rows=1)
    except Exception as e:
        print(f"  Freeze warning: {e}")

    CI = {col: idx for idx, col in enumerate(COLS)}
    n  = len(COLS) - 1

    # ── Formatting ───────────────────────────
    print("  Applying formatting (single batch)...")
    try:
        with batch_updater(ws.spreadsheet) as b:
            for row_idx, meta in enumerate(row_meta, start=1):
                try:
                    kind = meta[0]
                    full = f"A{row_idx}:{col_letter(n)}{row_idx}"

                    if kind == "header":
                        b.format_cell_range(ws, full,
                            fmt(bg=C["hdr_bg"], fg=C["cyan"], bold=True))

                    elif kind == "section":
                        b.format_cell_range(ws, full,
                            fmt(bg=C["sec_bg"], fg=C["gray"], bold=True, size=8))

                    elif kind in ("index", "stock"):
                        signal   = meta[1]
                        chg      = meta[2]
                        vrsi_val = meta[3]
                        score    = meta[4]
                        vwap_sig = meta[5]
                        vpa_sig  = meta[6]
                        ohl_sig  = meta[7]

                        if kind == "index":
                            base_bg  = C["idx_bg"]
                            base_fg  = C["cyan"]
                            bold_row = True
                        else:
                            i_stock  = meta[8]
                            base_bg  = C["alt1"] if i_stock % 2 == 0 else C["alt2"]
                            base_fg  = C["white"]
                            bold_row = False

                        # Base row
                        b.format_cell_range(ws, full,
                            fmt(bg=base_bg, fg=base_fg, bold=bold_row))

                        # Signal cell
                        b.format_cell_range(ws,
                            f"{col_letter(CI['Signal'])}{row_idx}",
                            fmt(bg=SIG_BG.get(signal, C["neut_bg"]),
                                fg=C["white"], bold=True))

                        # Side cell
                        side_fg = (C["green"] if signal in ("STRONG BULL", "BULLISH", "BREAKOUT")
                                   else C["red"] if signal in ("STRONG BEAR", "BEARISH")
                                   else C["yellow"])
                        b.format_cell_range(ws,
                            f"{col_letter(CI['Side'])}{row_idx}",
                            fmt(bg=base_bg, fg=side_fg, bold=True))

                        # Change% cell
                        chg_fg = C["green"] if chg >= 0 else C["red"]
                        b.format_cell_range(ws,
                            f"{col_letter(CI['Change%'])}{row_idx}",
                            fmt(bg=base_bg, fg=chg_fg, bold=True))

                        # VRSI cell
                        vrsi_fg = (C["green"] if vrsi_val > 60 else
                                   C["red"] if vrsi_val < 40 else
                                   C["yellow"])
                        b.format_cell_range(ws,
                            f"{col_letter(CI['VRSI'])}{row_idx}",
                            fmt(bg=base_bg, fg=vrsi_fg, bold=True))

                        # Score cell
                        score_fg = (C["green"] if score >= 7 else
                                    C["yellow"] if score >= 5 else
                                    C["red"])
                        b.format_cell_range(ws,
                            f"{col_letter(CI['Score'])}{row_idx}",
                            fmt(bg=base_bg, fg=score_fg, bold=True))

                        # VWAP_Sig cell
                        vsig_fg = (C["green"] if vwap_sig == "ABOVE" else
                                   C["red"] if vwap_sig == "BELOW" else
                                   C["yellow"])
                        b.format_cell_range(ws,
                            f"{col_letter(CI['VWAP_Sig'])}{row_idx}",
                            fmt(bg=base_bg, fg=vsig_fg, bold=True))

                        # VPOC_Sig cell
                        vpoc_sig_val = rows[row_idx - 1][CI["VPOC_Sig"]]
                        vpsig_fg = (C["teal"] if vpoc_sig_val == "ABOVE" else
                                    C["red"] if vpoc_sig_val == "BELOW" else
                                    C["orange"])
                        b.format_cell_range(ws,
                            f"{col_letter(CI['VPOC_Sig'])}{row_idx}",
                            fmt(bg=base_bg, fg=vpsig_fg, bold=True))

                        # VPA_Sig cell
                        vpa_fg = VPA_FG.get(vpa_sig, C["gray"])
                        b.format_cell_range(ws,
                            f"{col_letter(CI['VPA_Sig'])}{row_idx}",
                            fmt(bg=base_bg, fg=vpa_fg, bold=True))

                        # OHL_Sig cell
                        if ohl_sig == "OHL_BULL":
                            b.format_cell_range(ws,
                                f"{col_letter(CI['OHL_Sig'])}{row_idx}",
                                fmt(bg=C["ohl_bull"], fg=C["green"], bold=True))
                        elif ohl_sig == "OHL_BEAR":
                            b.format_cell_range(ws,
                                f"{col_letter(CI['OHL_Sig'])}{row_idx}",
                                fmt(bg=C["ohl_bear"], fg=C["red"], bold=True))
                        else:
                            b.format_cell_range(ws,
                                f"{col_letter(CI['OHL_Sig'])}{row_idx}",
                                fmt(bg=base_bg, fg=C["muted"]))
                except Exception as row_err:
                    print(f"  Row {row_idx} format error: {row_err}  meta={meta}")
                    continue
        print("  ✓ Formatting applied")
    except Exception as e:
        import traceback
        print(f"  Formatting error: {e}")
        traceback.print_exc()
        print("  (Data still written — only colours affected)")
"""
def write_to_sheets_old(ws, stock_results, index_results, scan_time):

    rows     = []
    row_meta = []   # (kind, signal, chg, vrsi, score, vwap_sig, vpa_sig, ohl_sig, row_i)

    # ── Header ────────────────────────────────────────────────────
    rows.append(COLS)
    row_meta.append(("header",))

    def build_row(r):
        return [r["Symbol"],r["Sector"],r["Price"],r["Change%"],
                r["VWAP"],r["VWAP_Diff"],r["VWAP_Sig"],
                r["VPOC"],r["VPOC_Diff"],r["VPOC_Sig"],
                r["VRSI"],r["VRSI_Sig"],
                r["VPA_Sig"],r["VPA_Ratio"],
                r["ATR%"],r["ATR_Abs"],r["ATR_Sig"],
                r["Score"],r["Signal"],r["Side"],
                r["Entry"],r["StopLoss"],r["SL%"],
                r["Target1"],r["Target2"],r["T1%"],r["T2%"],r["RR"],
                r["OHL_Sig"],
                r["Volume"],r["LastCandle"],r["Bars"],scan_time]

    # ── Index rows (NIFTY / BANKNIFTY) ───────────────────────────
    if index_results:
        rows.append(["━━ INDEX SIGNALS  (VWAP · VPOC · VPA · VRSI — 5-min candles) ━━"]
                    + [""]*(len(COLS)-1))
        row_meta.append(("section",))
        for r in index_results:
            rows.append(build_row(r))
            row_meta.append(("index", r["Signal"], r["Change%"], r["VRSI"],
                             r["Score"], r["VWAP_Sig"], r["VPA_Sig"], r["OHL_Sig"]))

    # ── Stock rows (sorted by score) ──────────────────────────────
    rows.append(["━━ F&O STOCKS  (sorted by score ↓)  ·  VWAP · VPOC · VPA · VRSI · OHL ━━"]
                + [""]*(len(COLS)-1))
    row_meta.append(("section",))

    sorted_stocks = sorted(stock_results, key=lambda x: x["Score"], reverse=True)
    for i, r in enumerate(sorted_stocks):
        rows.append(build_row(r))
        row_meta.append(("stock", r["Signal"], r["Change%"], r["VRSI"],
                         r["Score"], r["VWAP_Sig"], r["VPA_Sig"], r["OHL_Sig"], i))

    # ── Write data ────────────────────────────────────────────────
    ws.clear()
    ws.update(values=rows, range_name="A1")
    print(f"  ✓ Data written  ({len(rows)} rows)")

    # ── Column widths ─────────────────────────────────────────────
    try:
        for idx, width in enumerate(COL_WIDTHS):
            set_column_width(ws, col_letter(idx), width)
        print("  ✓ Column widths set")
    except Exception as e:
        print(f"  Column width warning: {e}")

    # ── Freeze header ─────────────────────────────────────────────
    try:
        set_frozen(ws, rows=1)
        set_frozen(ws, columns=1)
    except Exception as e:
        print(f"  Freeze warning: {e}")

    # ── All formatting in one batch call ──────────────────────────
    CI  = {col: idx for idx, col in enumerate(COLS)}
    n   = len(COLS) - 1

    print("  Applying formatting (single batch)...")
    try:
        with batch_updater(ws.spreadsheet) as b:
            for row_idx, meta in enumerate(row_meta, start=1):
                kind = meta[0]
                full = f"A{row_idx}:{col_letter(n)}{row_idx}"

                if kind == "header":
                    b.format_cell_range(ws, full,
                        fmt(bg=C["hdr_bg"], fg=C["cyan"], bold=True))

                elif kind == "section":
                    b.format_cell_range(ws, full,
                        fmt(bg=C["sec_bg"], fg=C["gray"], bold=True, size=8))

                elif kind in ("index", "stock"):
                    signal   = meta[1]
                    chg      = meta[2]
                    vrsi_val = meta[3]
                    score    = meta[4]
                    vwap_sig = meta[5]
                    vpa_sig  = meta[6]
                    ohl_sig  = meta[7]

                    if kind == "index":
                        base_bg  = C["idx_bg"]
                        base_fg  = C["cyan"]
                        bold_row = True
                    else:
                        i_stock  = meta[8]
                        base_bg  = C["alt1"] if i_stock % 2 == 0 else C["alt2"]
                        base_fg  = C["white"]
                        bold_row = False

                    # Full row base
                    b.format_cell_range(ws, full,
                        fmt(bg=base_bg, fg=base_fg, bold=bold_row))

                    # Signal cell
                    b.format_cell_range(ws,
                        f"{col_letter(CI['Signal'])}{row_idx}",
                        fmt(bg=SIG_BG.get(signal, C["neut_bg"]), fg=C["white"], bold=True))

                    # Side cell
                    side_fg = (C["green"]  if signal in ("STRONG BULL","BULLISH","BREAKOUT")
                               else C["red"]   if signal in ("STRONG BEAR","BEARISH")
                               else C["yellow"])
                    b.format_cell_range(ws,
                        f"{col_letter(CI['Side'])}{row_idx}",
                        fmt(bg=base_bg, fg=side_fg, bold=True))

                    # Change% cell
                    b.format_cell_range(ws,
                        f"{col_letter(CI['Change%'])}{row_idx}",
                        fmt(bg=base_bg, fg=C["green"] if chg >= 0 else C["red"], bold=True))

                    # VRSI cell
                    vrsi_fg = (C["green"] if vrsi_val > 60 else
                               C["red"]   if vrsi_val < 40 else C["yellow"])
                    b.format_cell_range(ws,
                        f"{col_letter(CI['VRSI'])}{row_idx}",
                        fmt(bg=base_bg, fg=vrsi_fg, bold=True))

                    # Score cell
                    score_fg = (C["green"]  if score >= 7 else
                                C["yellow"] if score >= 5 else C["red"])
                    b.format_cell_range(ws,
                        f"{col_letter(CI['Score'])}{row_idx}",
                        fmt(bg=base_bg, fg=score_fg, bold=True))

                    # VWAP_Sig cell
                    vsig_fg = (C["green"]  if vwap_sig == "ABOVE" else
                               C["red"]    if vwap_sig == "BELOW"  else C["yellow"])
                    b.format_cell_range(ws,
                        f"{col_letter(CI['VWAP_Sig'])}{row_idx}",
                        fmt(bg=base_bg, fg=vsig_fg, bold=True))

                    # VPOC_Sig cell
                    vpsig_fg = (C["green"]  if meta[5]  == "ABOVE" else   # reuse vwap logic
                                C["red"]    if meta[5]  == "BELOW"  else C["orange"])
                    # (VPOC_Sig stored separately — use direct check)
                    vpoc_sig_val = rows[row_idx-1][CI["VPOC_Sig"]]
                    vpsig_fg = (C["green"]  if vpoc_sig_val == "ABOVE" else
                                C["red"]    if vpoc_sig_val == "BELOW"  else C["orange"])
                    b.format_cell_range(ws,
                        f"{col_letter(CI['VPOC_Sig'])}{row_idx}",
                        fmt(bg=base_bg, fg=vpsig_fg, bold=True))

                    # VPA_Sig cell
                    vpa_fg = VPA_FG.get(vpa_sig, C["gray"])
                    b.format_cell_range(ws,
                        f"{col_letter(CI['VPA_Sig'])}{row_idx}",
                        fmt(bg=base_bg, fg=vpa_fg, bold=True))

                    # OHL_Sig cell
                    if ohl_sig == "OHL_BULL":
                        b.format_cell_range(ws,
                            f"{col_letter(CI['OHL_Sig'])}{row_idx}",
                            fmt(bg=C["ohl_bull"], fg=C["green"], bold=True))
                    elif ohl_sig == "OHL_BEAR":
                        b.format_cell_range(ws,
                            f"{col_letter(CI['OHL_Sig'])}{row_idx}",
                            fmt(bg=C["ohl_bear"], fg=C["red"], bold=True))
                    else:
                        b.format_cell_range(ws,
                            f"{col_letter(CI['OHL_Sig'])}{row_idx}",
                            fmt(bg=base_bg, fg=C["muted"]))

        print("  ✓ Formatting applied")

    except Exception as e:
        print(f"  Formatting error: {e}")
        print("  (Data still written — only colours affected)")
"""
# ════════════════════════════════════════════
#  MAIN
# ════════════════════════════════════════════
def main():
    if not ACCESS_TOKEN:
        print("ERROR: UPSTOX_TOKEN secret not set.")
        sys.exit(1)

    mkt_open, mkt_str = market_status()
    scan_time = datetime.datetime.now(IST).strftime("%d %b %Y  %H:%M IST")

    print("=" * 65)
    print("  INTRADAY SCREENER  |  GitHub Actions → Google Sheets")
    print("  VWAP · VPOC · VPA · VRSI · OHL  |  1-min → 5-min")
    print("=" * 65)
    print(f"  Time   : {scan_time}")
    print(f"  Market : {mkt_str}")

    if not mkt_open:
        print("  Market closed — exiting.")
        sys.exit(0)

    print("\n  Connecting to Google Sheets...")
    ws = get_worksheet()
    print("  ✓ Connected to sheet: Intraday_5min")

    # ── Index analysis: Nifty + BankNifty ────────────────────────
    print("\n  Analysing indices (NIFTY / BANKNIFTY)...")
    index_results = []
    for nm, ik in INDEX_ANALYSIS.items():
        print(f"    {nm}...", end="  ", flush=True)
        result, status = analyse(nm, ik, "Index", is_index=True)
        if status == "TOKEN_EXPIRED":
            print("\n  ERROR: Token expired!"); sys.exit(1)
        if status == "NO_INTERNET":
            print("\n  ERROR: No internet."); sys.exit(1)
        if result:
            index_results.append(result)
            print(f"₹{result['Price']:,.2f}  VRSI:{result['VRSI']}  "
                  f"VPA:{result['VPA_Sig']:<12}  {result['Signal']}")
        else:
            print(f"SKIP — {status}")
        time.sleep(0.4)

    # ── Stock scan ────────────────────────────────────────────────
    print(f"\n  Scanning {len(FNO_STOCKS)} F&O stocks...\n")
    results, failed, err_counts = [], [], {}

    for i, (sym, (ikey, sec)) in enumerate(FNO_STOCKS.items(), 1):
        print(f"  [{i:>2}/{len(FNO_STOCKS)}]  {sym:<14}", end="  ", flush=True)
        result, status = analyse(sym, ikey, sec)

        if status == "TOKEN_EXPIRED":
            print("\n  ERROR: Token expired!"); sys.exit(1)
        if status == "NO_INTERNET":
            print("\n  ERROR: No internet.");   sys.exit(1)

        if result:
            results.append(result)
            print(f"₹{result['Price']:.1f}  VRSI:{result['VRSI']:.0f}  "
                  f"VPA:{result['VPA_Sig']:<12}  "
                  f"{result['Signal']:<12}  {result['Side']}  OHL:{result['OHL_Sig']}")
        else:
            err_counts[status] = err_counts.get(status, 0) + 1
            failed.append(f"{sym}({status})")
            print(f"SKIP — {status}")
        time.sleep(0.35)

    # ── Summary ───────────────────────────────────────────────────
    print("\n" + "=" * 65)
    bull     = sum(1 for r in results if "BULL"       in r["Signal"])
    bear     = sum(1 for r in results if "BEAR"       in r["Signal"])
    brk      = sum(1 for r in results if "BREAK"      in r["Signal"])
    sb       = sum(1 for r in results if r["VPA_Sig"] == "STRONG_BUY")
    ss       = sum(1 for r in results if r["VPA_Sig"] == "STRONG_SELL")
    ohl_b    = sum(1 for r in results if r["OHL_Sig"] == "OHL_BULL")
    ohl_br   = sum(1 for r in results if r["OHL_Sig"] == "OHL_BEAR")
    top      = [r["Symbol"] for r in sorted(results, key=lambda x: x["Score"], reverse=True)
                if r["Score"] >= 7]

    print(f"  Scanned : {len(results)}  Bull:{bull}  Bear:{bear}  Breakout:{brk}")
    print(f"  VPA     : StrongBuy:{sb}  StrongSell:{ss}")
    print(f"  OHL     : O=L(Bull):{ohl_b}  O=H(Bear):{ohl_br}")
    if top:        print(f"  TOP (≥7): {', '.join(top[:10])}")
    if failed:     print(f"  Skipped : {', '.join(failed[:8])}")
    if err_counts: print(f"  Errors  : {err_counts}")

    if not results:
        print("  No results — exiting.")
        sys.exit(1)

    print("\n  Writing to Google Sheets...")
    write_to_sheets(ws, results, index_results, scan_time)
    print("\n  ✓ Done.\n")
    # NEW: also save to CSV archive
    save_to_csv(results, index_results, scan_time)

    print("\n  ✓ Done.\n")
  
def save_to_csv(stock_results, index_results, scan_time):
    ts = datetime.datetime.now(IST).strftime("%Y%m%d_%H%M")
    os.makedirs("output", exist_ok=True)
    filename = f"output/screener_{ts}.csv"

    # Build rows same as Google Sheets
    rows = []
    rows.append(COLS)

    def build_row(r):
        return [r["Symbol"], r["Sector"], r["Price"], r["Change%"],
                r["VWAP"], r["VWAP_Diff"], r["VWAP_Sig"],
                r["VPOC"], r["VPOC_Diff"], r["VPOC_Sig"],
                r["VRSI"], r["VRSI_Sig"],
                r["VPA_Sig"], r["VPA_Ratio"],
                r["ATR%"], r["ATR_Abs"], r["ATR_Sig"],
                r["Score"], r["Signal"], r["Side"],
                r["Entry"], r["StopLoss"], r["SL%"],
                r["Target1"], r["Target2"], r["T1%"], r["T2%"], r["RR"],
                r["OHL_Sig"],
                r["Volume"], r["LastCandle"], r["Bars"], scan_time]

    if index_results:
        for r in index_results:
            rows.append(build_row(r))

    for r in sorted(stock_results, key=lambda x: x["Score"], reverse=True):
        rows.append(build_row(r))

    # Write CSV
    with open(filename, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerows(rows)

    print(f"  ✓ Local archive written: {filename}")
    
if __name__ == "__main__":
    main()
    
"""
if __name__ == "__main__":
    # Detect market closed (or just force test mode)
    market_closed = True   # set manually for testing

    if market_closed:
        # ── Mock test block ───────────────────────────────
        mock_index_results = [
            {
                "Symbol": "NIFTY", "Sector": "Index", "Price": 22000,
                "Change%": 0.85, "VWAP": 21950, "VWAP_Diff": 50, "VWAP_Sig": "ABOVE",
                "VPOC": 21980, "VPOC_Diff": 20, "VPOC_Sig": "ABOVE",
                "VRSI": 65, "VRSI_Sig": "STRONG",
                "VPA_Sig": "STRONG", "VPA_Ratio": 1.2,
                "ATR%": 0.5, "ATR_Abs": 110, "ATR_Sig": "HIGH",
                "Score": 8, "Signal": "BULLISH", "Side": "BUY",
                "Entry": 22000, "StopLoss": 21850, "SL%": 0.7,
                "Target1": 22100, "Target2": 22200, "T1%": 0.45, "T2%": 0.9,
                "RR": "1:2", "OHL_Sig": "OHL_BULL",
                "Volume": 1000000, "LastCandle": "15:30", "Bars": 50
            }
        ]

        mock_stock_results = [
            {
                "Symbol": "RELIANCE", "Sector": "Oil & Gas", "Price": 1320.7,
                "Change%": -0.62, "VWAP": 1327.0, "VWAP_Diff": -0.47, "VWAP_Sig": "BELOW",
                "VPOC": 1327.67, "VPOC_Diff": -0.52, "VPOC_Sig": "BELOW",
                "VRSI": 24.5, "VRSI_Sig": "OVERSOLD",
                "VPA_Sig": "WEAK", "VPA_Ratio": 0.76,
                "ATR%": 0.16, "ATR_Abs": 2.07, "ATR_Sig": "LOW",
                "Score": 3, "Signal": "BEARISH", "Side": "SELL",
                "Entry": 1320.7, "StopLoss": 1322.77, "SL%": 0.16,
                "Target1": 1317.59, "Target2": 1315.52, "T1%": 0.24, "T2%": 0.39,
                "RR": "1:1.5/2.5", "OHL_Sig": "OHL_BEAR",
                "Volume": 5354983, "LastCandle": "12:20", "Bars": 38
            }
        ]

        # Call your function directly with mock data
        write_to_sheets(ws, mock_stock_results, mock_index_results, scan_time="TEST")

    else:
        # Normal live run
        stock_results, index_results = get_live_data()
        write_to_sheets(ws, stock_results, index_results, scan_time="LIVE")
"""
