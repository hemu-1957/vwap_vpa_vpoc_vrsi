"""
indicators.py — Shared indicator engine for all 3 screeners
VWAP · VPOC · VPA · VRSI · OHL · Signals
"""

import numpy as np
import pandas as pd

# ─────────────────────────────────────────
#  VWAP  (session cumulative)
# ─────────────────────────────────────────
def compute_vwap(df):
    tp    = (df["high"] + df["low"] + df["close"]) / 3
    cum_v = df["volume"].cumsum().replace(0, np.nan)
    if cum_v.isna().all():                          # index — no volume
        cum_v  = pd.Series(range(1, len(df)+1), index=df.index, dtype=float)
        tp_vol = tp
    else:
        tp_vol = tp * df["volume"]
    return (tp_vol.cumsum() / cum_v).ffill()

# ─────────────────────────────────────────
#  VPOC  (Volume Point of Control)
#  The single price level with the highest
#  cumulative volume for the session.
# ─────────────────────────────────────────
def compute_vpoc(df, bins=50):
    """
    Returns (vpoc_price, volume_profile_dict).
    vpoc_price : float — price with max volume
    profile    : list of (price, vol) sorted by price (for charting)
    """
    lo, hi = df["low"].min(), df["high"].max()
    if hi <= lo:
        return float(df["close"].iloc[-1]), []

    edges  = np.linspace(lo, hi, bins + 1)
    mids   = (edges[:-1] + edges[1:]) / 2
    vols   = np.zeros(bins)

    for _, row in df.iterrows():
        # Distribute bar volume proportionally across price bins it touches
        bar_lo, bar_hi = row["low"], row["high"]
        bar_vol = row["volume"]
        if bar_hi <= bar_lo or bar_vol <= 0:
            continue
        bar_range = bar_hi - bar_lo
        for i, (e0, e1) in enumerate(zip(edges[:-1], edges[1:])):
            overlap = max(0, min(bar_hi, e1) - max(bar_lo, e0))
            vols[i] += bar_vol * overlap / bar_range

    vpoc_idx   = int(np.argmax(vols))
    vpoc_price = float(mids[vpoc_idx])
    profile    = [(round(float(m),2), round(float(v),0))
                  for m, v in zip(mids, vols)]
    return vpoc_price, profile

# ─────────────────────────────────────────
#  VPA  (Volume Price Analysis)
#  Classifies each bar as:
#    STRONG_BUY   high vol + close in top 30% of range + up bar
#    BUY          moderate vol + up bar
#    STRONG_SELL  high vol + close in bottom 30% of range + down bar
#    SELL         moderate vol + down bar
#    CHURN        high vol + narrow range (absorption / indecision)
#    WEAK         low volume — no conviction
#
#  Returns the signal for the LAST bar.
# ─────────────────────────────────────────
def compute_vpa(df):
    if len(df) < 3:
        return "WEAK", 0.0

    # Handle NaN or missing volumes safely
    vol_series = df["volume"].fillna(0)
    vol_mean   = vol_series.mean()
    vol_std    = max(np.nan_to_num(vol_series.std(), nan=1.0), 1.0)

    last  = df.iloc[-1]
    vol   = last.get("volume", 0.0) or 0.0
    rng   = (last.get("high", 0.0) - last.get("low", 0.0)) or 0.0
    close = last.get("close", 0.0)
    open_ = last.get("open", 0.0)

    if rng <= 0:
        return "WEAK", float(vol)

    close_pos = (close - last["low"]) / rng if rng > 0 else 0.5
    is_up     = close >= open_
    vol_ratio = vol / vol_mean if vol_mean > 0 else 1.0

    # Average range of recent bars for spread comparison
    avg_rng = (df["high"] - df["low"]).mean()
    spread_ratio = rng / avg_rng if avg_rng > 0 else 1.0

    if vol_ratio >= 1.5:
        if spread_ratio < 0.6:
            signal = "CHURN"
        elif is_up and close_pos >= 0.7:
            signal = "STRONG_BUY"
        elif not is_up and close_pos <= 0.3:
            signal = "STRONG_SELL"
        elif is_up:
            signal = "BUY"
        else:
            signal = "SELL"
    elif vol_ratio >= 0.8:
        signal = "BUY" if is_up else "SELL"
    else:
        signal = "WEAK"

    return signal, round(float(vol_ratio), 2)


# ─────────────────────────────────────────
#  VRSI  (Volume-Weighted RSI)
#  Same as RSI but gains/losses are weighted
#  by volume before averaging.
# ─────────────────────────────────────────
def compute_vrsi(df, period=14):
    delta  = df["close"].diff()
    volume = df["volume"].replace(0, np.nan).fillna(1)

    gain_v = (delta.clip(lower=0) * volume)
    loss_v = ((-delta.clip(upper=0)) * volume)

    avg_gain = gain_v.ewm(com=period-1, min_periods=period).mean()
    avg_loss = loss_v.ewm(com=period-1, min_periods=period).mean()

    rs   = avg_gain / avg_loss.replace(0, np.nan)
    vrsi = (100 - 100 / (1 + rs)).fillna(50)
    return vrsi

# ─────────────────────────────────────────
#  ATR
# ─────────────────────────────────────────
def compute_atr(df, period=14):
    h, l, pc = df["high"], df["low"], df["close"].shift(1)
    tr  = pd.concat([(h-l), (h-pc).abs(), (l-pc).abs()], axis=1).max(axis=1)
    atr = tr.ewm(com=period-1, min_periods=period).mean()
    return atr.fillna(tr.expanding(min_periods=1).mean())

# ─────────────────────────────────────────
#  OHL  (Open = Low / High)  — intraday only
# ─────────────────────────────────────────
OHL_TOL = 0.0005   # 0.05%

def compute_ohl_signal(df):
    first_open = float(df.iloc[0]["open"])
    if first_open <= 0:
        return "NONE"
    day_low  = float(df["low"].min())
    day_high = float(df["high"].max())
    if abs(first_open - day_low)  / first_open <= OHL_TOL:
        return "OHL_BULL"
    if abs(first_open - day_high) / first_open <= OHL_TOL:
        return "OHL_BEAR"
    return "NONE"

# ─────────────────────────────────────────
#  MASTER SIGNAL BUILDER
# ─────────────────────────────────────────
def build_signals(price, vwap, vpoc, vrsi, vpa_sig, atr_pct,
                  change, atr_abs=0, include_ohl=False, ohl_sig="NONE"):
    """
    Combines VWAP, VPOC, VRSI, VPA into a single score + direction.

    Scoring (0–12, normalised to 0–9):
      VWAP position  : 0–3
      VPOC position  : 0–2
      VRSI           : −2 to +2
      VPA            : −2 to +2
      Change%        : −2 to +2
      OHL (optional) : 0 or +1
    """
    # VWAP
    vwap_diff = (price - vwap) / vwap * 100 if vwap else 0
    vwap_sig  = ("ABOVE" if vwap_diff >  0.2 else
                 "BELOW" if vwap_diff < -0.2 else "CROSS")

    # VPOC
    vpoc_diff = (price - vpoc) / vpoc * 100 if vpoc else 0
    vpoc_sig  = ("ABOVE" if vpoc_diff >  0.3 else
                 "BELOW" if vpoc_diff < -0.3 else "AT")

    # VRSI
    vrsi_sig  = ("OVERBOUGHT" if vrsi > 70 else
                 "BULLISH"    if vrsi > 55 else
                 "OVERSOLD"   if vrsi < 30 else
                 "BEARISH"    if vrsi < 45 else "NEUTRAL")

    # ATR
    atr_sig = "HIGH" if atr_pct > 1.5 else ("MED" if atr_pct > 0.7 else "LOW")

    # Score
    score  = 0
    score += {"ABOVE": 3, "CROSS": 1, "BELOW": 0}[vwap_sig]
    score += {"ABOVE": 2, "AT": 1,    "BELOW": 0}[vpoc_sig]
    score += {"BULLISH": 2, "OVERBOUGHT": 1, "NEUTRAL": 0,
              "BEARISH": -1, "OVERSOLD": -2}[vrsi_sig]
    score += {"STRONG_BUY": 2, "BUY": 1, "CHURN": 0,
              "SELL": -1, "STRONG_SELL": -2, "WEAK": 0}[vpa_sig]
    score += 2 if change > 1.5 else (-2 if change < -1.5 else 0)
    if include_ohl:
        score += 1 if ohl_sig == "OHL_BULL" else (-1 if ohl_sig == "OHL_BEAR" else 0)

    # Normalise raw score (range −5 … +11) → 0–9
    raw_min, raw_max = -5, 11
    score_norm = int(round((score - raw_min) / (raw_max - raw_min) * 9))
    score_norm = max(0, min(9, score_norm))

    # Overall signal
    if score_norm >= 7:
        overall = "STRONG BULL" if vwap_sig == "ABOVE" else "STRONG BEAR"
    elif vwap_sig == "CROSS" and atr_sig == "HIGH":
        overall = "BREAKOUT"
    elif score_norm >= 5:
        overall = "BULLISH"
    elif score_norm <= 3:
        overall = "BEARISH"
    else:
        overall = "NEUTRAL"

    sig_type = {"STRONG BULL":"bullish","BULLISH":"bullish","BREAKOUT":"breakout",
                "BEARISH":"bearish","STRONG BEAR":"bearish","NEUTRAL":"neutral"}[overall]

    # ATR-based trade levels
    atr_val  = atr_abs if atr_abs > 0 else price * atr_pct / 100
    is_long  = overall in ("STRONG BULL","BULLISH","BREAKOUT")
    is_short = overall in ("STRONG BEAR","BEARISH")

    if is_long:
        side="BUY";  sl=round(price-atr_val,2); t1=round(price+1.5*atr_val,2); t2=round(price+2.5*atr_val,2); rr="1:1.5/2.5"
    elif is_short:
        side="SELL"; sl=round(price+atr_val,2); t1=round(price-1.5*atr_val,2); t2=round(price-2.5*atr_val,2); rr="1:1.5/2.5"
    else:
        side="WAIT"; sl=round(price-atr_val,2); t1=round(price+atr_val,2);     t2=round(price+1.5*atr_val,2); rr="—"

    return dict(
        vwap_diff=round(vwap_diff,3), vwap_sig=vwap_sig,
        vpoc_diff=round(vpoc_diff,3), vpoc_sig=vpoc_sig,
        vrsi_sig=vrsi_sig, vpa_sig=vpa_sig,
        atr_sig=atr_sig, score=score_norm,
        overall=overall, sig_type=sig_type, side=side,
        entry=round(price,2), sl=sl, target1=t1, target2=t2, rr=rr,
        sl_pct=round(abs(price-sl)/price*100,2),
        t1_pct=round(abs(t1-price)/price*100,2),
        t2_pct=round(abs(t2-price)/price*100,2),
    )
