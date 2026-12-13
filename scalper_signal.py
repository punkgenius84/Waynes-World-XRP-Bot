"""Scalper signal: the one rule that held up in backtesting, with a live scorecard.

Rules (completed candles only; judged by where price is 24 hours later):
  SHORT  Daily downtrend (close < EMA50 < EMA200, EMA50 falling over 10 days) and the 1H
         RSI(14) bounced above 60 while the 4H RSI(14) is still under 70: sell the bounce.
  WATCH  4H RSI(14) under 30 (oversold). Shown as a bounce watch, NOT a buy signal: it was a
         coin flip in testing.
  NONE   otherwise.

Replayed hour by hour through this exact code on Coinbase XRP-USD candles, Aug 2025-Dec 2026,
after 0.1% round-trip costs (first 60% / last 40% of the data):
  SHORT  91 signals, 55% paid after 24h, avg +0.59%  (61% / +0.84%, then 52% / +0.46%)
  WATCH 113 signals, 50% up after 24h,  avg -0.07%  (42% / -0.18%, then 60% / +0.09%)
Rules that failed and are NOT used: the plain 1H/15m/5m EMA bias (43% in the later period),
the same bias inverted (about 50% wins but lost money), band fades, and buying 1H dips in a
daily uptrend (21 signals, 24% wins). Uptrends were only 6% of the history, so there is no
tested long-side trend rule yet.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

HOLD_HOURS = 24
STATE_KEY = "scalper_signals"
TESTED = {
    "SHORT": "Tested: 55% of 91 past sell-the-bounce signals paid after 24h (avg +0.59% after costs)",
    "WATCH": "Tested: oversold bounces were a coin flip (50% of 113 up after 24h, avg −0.07%); not an entry",
}


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Same simple-average RSI the report and the backtest use (not Wilder smoothing)."""
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = gain / loss
    rsi = 100 - (100 / (1 + rs))
    rsi = rsi.where(~((loss == 0) & (gain > 0)), 100.0)
    return rsi.where(~((loss == 0) & (gain == 0)), 50.0)


def _completed(df: Optional[pd.DataFrame], hours: float, now: datetime) -> Optional[pd.DataFrame]:
    """Drop the still-forming candle (its open + length is after now)."""
    if df is None or df.empty:
        return None
    idx = df.index if df.index.tz is not None else df.index.tz_localize("UTC")
    done = idx + pd.Timedelta(hours=hours) <= pd.Timestamp(now)
    return df[done]


def daily_downtrend(df_daily: Optional[pd.DataFrame], now: datetime) -> Optional[bool]:
    d = _completed(df_daily, 24, now)
    if d is None or len(d) < 200:
        return None
    close = d["close"].astype(float)
    e50 = close.ewm(span=50, adjust=False).mean()
    e200 = close.ewm(span=200, adjust=False).mean()
    return bool(close.iloc[-1] < e50.iloc[-1] < e200.iloc[-1] and e50.iloc[-1] < e50.iloc[-11])


def compute_signal(hourly: pd.DataFrame, df_4h: pd.DataFrame, df_daily: pd.DataFrame,
                   now: Optional[datetime] = None) -> Dict[str, Any]:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    h1 = _completed(hourly, 1, now)
    h4 = _completed(df_4h, 4, now)
    if h1 is None or h4 is None or len(h1) < 30 or len(h4) < 30:
        return {"direction": "NONE", "reason": "not enough completed candles", "rsi_1h": None, "rsi_4h": None,
                "downtrend": None}
    rsi_1h = float(_rsi(h1["close"].astype(float)).iloc[-1])
    rsi_4h = float(_rsi(h4["close"].astype(float)).iloc[-1])
    down = daily_downtrend(df_daily, now)
    if down and rsi_1h > 60 and rsi_4h < 70:
        direction, reason = "SHORT", f"daily downtrend + 1H RSI {rsi_1h:.0f} bounce (sell the bounce)"
    elif rsi_4h < 30:
        direction, reason = "WATCH", f"4H RSI {rsi_4h:.0f} oversold — bounce watch, no tested edge"
    else:
        direction = "NONE"
        if down and rsi_1h > 60:
            reason = (f"daily downtrend, but the bounce is strong (4H RSI {rsi_4h:.0f} ≥ 70); "
                      "the tested setup stands aside here")
        elif down:
            reason = f"daily downtrend; waiting for a 1H bounce above RSI 60 to sell (1H RSI now {rsi_1h:.0f})"
        else:
            reason = "no tested setup outside a daily downtrend yet"
    return {"direction": direction, "reason": reason, "rsi_1h": rsi_1h, "rsi_4h": rsi_4h, "downtrend": down,
            "at": now.isoformat()}


# ---------------------------------------------------------------------- live scorecard

def record_and_score(state: Dict[str, Any], signal: Dict[str, Any], price: float, hourly: pd.DataFrame,
                     now: Optional[datetime] = None) -> Dict[str, Any]:
    """Log a new signal (at most one per direction per 24h) and grade signals 24h after they fired."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    book = state.setdefault(STATE_KEY, {})
    calls: List[Dict[str, Any]] = book.setdefault("calls", [])
    if signal.get("direction") in ("SHORT", "WATCH") and price:
        recent = [c for c in calls if c["direction"] == signal["direction"]
                  and now - datetime.fromisoformat(c["at"]) < timedelta(hours=HOLD_HOURS)]
        if not recent:
            calls.append({"at": now.isoformat(), "direction": signal["direction"], "price": float(price),
                          "reason": signal.get("reason", "")})
    close = hourly["close"].astype(float)
    idx = close.index if close.index.tz is not None else close.index.tz_localize("UTC")
    close = pd.Series(close.values, index=idx)
    for call in calls:
        if "result" in call:
            continue
        due = datetime.fromisoformat(call["at"]) + timedelta(hours=HOLD_HOURS)
        if now < due:
            continue
        after = close[close.index >= pd.Timestamp(due).floor("h")]
        if after.empty:
            continue
        exit_price = float(after.iloc[0])
        move = exit_price / call["price"] - 1
        signed = -move if call["direction"] == "SHORT" else move  # WATCH is judged as a long
        call.update({"exit_price": exit_price, "result": round(signed * 100, 3), "win": signed > 0})
    del calls[:-300]
    out: Dict[str, Any] = {}
    for kind in ("SHORT", "WATCH"):
        scored = [c for c in calls if c["direction"] == kind and "result" in c]
        out[kind] = {"scored": len(scored), "wins": sum(bool(c["win"]) for c in scored),
                     "avg": (sum(c["result"] for c in scored) / len(scored)) if scored else 0.0,
                     "open": sum(1 for c in calls if c["direction"] == kind and "result" not in c)}
    return out


def format_signal(signal: Dict[str, Any], record: Optional[Dict[str, Any]] = None) -> List[str]:
    kind = signal["direction"]
    head = {"SHORT": "🔴 SHORT", "WATCH": "🟡 BOUNCE WATCH", "NONE": "⚪ NO SIGNAL"}[kind]
    lines = [f"**Signal: {head}** — {signal['reason']}"]
    if kind == "SHORT":
        lines.append(f"Hold: about {HOLD_HOURS}h (how it was tested)")
    lines.append(TESTED["WATCH" if kind == "WATCH" else "SHORT"])
    live = (record or {}).get("WATCH" if kind == "WATCH" else "SHORT") or {}
    if live.get("scored"):
        lines.append(f"Live: {live['wins']}/{live['scored']} paid, avg {live['avg']:+.2f}% per signal"
                     + (f" • {live['open']} open" if live.get("open") else ""))
    elif live.get("open"):
        lines.append(f"Live: {live['open']} open, graded 24h after the signal")
    return lines


# ---------------------------------------------------------------------- daily trend signal

TREND_HOLD_HOURS = 7 * 24
BOUNCE_HOLD_HOURS = 3 * 24
TREND_STATE_KEY = "trend_signals"
TREND_TESTED = {
    "DOWN": "Tested: 75% of 24 week-long DOWN calls paid (Feb–Dec 2026), avg +1.47% after costs",
    "UP": "No UP call ever fired in the tested history (Feb–Dec 2026); no record for this side yet",
    "BOUNCE": "Tested: 7 of 9 paid over 3 days, avg +6.2% after costs (small sample)",
}


def daily_trend(df_daily: Optional[pd.DataFrame], now: datetime) -> Optional[int]:
    """-1 downtrend / +1 uptrend / 0 none, from completed daily candles (EMA 50/200 stack + slope)."""
    d = _completed(df_daily, 24, now)
    if d is None or len(d) < 200:
        return None
    close = d["close"].astype(float)
    e50 = close.ewm(span=50, adjust=False).mean()
    e200 = close.ewm(span=200, adjust=False).mean()
    last, fast, slow, before = float(close.iloc[-1]), float(e50.iloc[-1]), float(e200.iloc[-1]), float(e50.iloc[-11])
    if last < fast < slow and fast < before:
        return -1
    if last > fast > slow and fast > before:
        return 1
    return 0


def compute_trend_signal(df_daily: pd.DataFrame, now: Optional[datetime] = None) -> Dict[str, Any]:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    trend = daily_trend(df_daily, now)
    out: Dict[str, Any] = {"trend": trend, "bounce": False, "at": now.isoformat()}
    d = _completed(df_daily, 24, now)
    if trend == -1 and d is not None and len(d) > 4:
        pop = float(d["close"].iloc[-1]) / float(d["close"].iloc[-4]) - 1
        out["bounce"] = pop > 0.04
        out["pop"] = pop
    return out


def _grade(calls: List[Dict[str, Any]], close: pd.Series, now: datetime) -> None:
    for call in calls:
        if "result" in call:
            continue
        due = datetime.fromisoformat(call["at"]) + timedelta(hours=call["hold_hours"])
        if now < due:
            continue
        after = close[close.index >= pd.Timestamp(due).floor("h")]
        if after.empty:
            continue
        move = float(after.iloc[0]) / call["price"] - 1
        signed = -move if call["side"] == "SHORT" else move
        call.update({"result": round(signed * 100, 3), "win": signed > 0})


def record_and_score_trend(state: Dict[str, Any], signal: Dict[str, Any], price: float, hourly: pd.DataFrame,
                           now: Optional[datetime] = None) -> Dict[str, Any]:
    """One open trend call at a time (7-day hold); daily bounce sells separately (3-day hold)."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    calls: List[Dict[str, Any]] = state.setdefault(TREND_STATE_KEY, {}).setdefault("calls", [])
    open_kinds = {c["kind"] for c in calls if "result" not in c
                  and now < datetime.fromisoformat(c["at"]) + timedelta(hours=c["hold_hours"])}
    if price and signal.get("trend") in (-1, 1) and "TREND" not in open_kinds:
        calls.append({"kind": "TREND", "side": "SHORT" if signal["trend"] == -1 else "LONG",
                      "at": now.isoformat(), "price": float(price), "hold_hours": TREND_HOLD_HOURS})
    if price and signal.get("bounce") and "BOUNCE" not in open_kinds:
        calls.append({"kind": "BOUNCE", "side": "SHORT", "at": now.isoformat(), "price": float(price),
                      "hold_hours": BOUNCE_HOLD_HOURS})
    close = hourly["close"].astype(float)
    idx = close.index if close.index.tz is not None else close.index.tz_localize("UTC")
    _grade(calls, pd.Series(close.values, index=idx), now)
    del calls[:-200]
    out: Dict[str, Any] = {}
    for kind in ("TREND", "BOUNCE"):
        scored = [c for c in calls if c["kind"] == kind and "result" in c]
        out[kind] = {"scored": len(scored), "wins": sum(bool(c["win"]) for c in scored),
                     "avg": (sum(c["result"] for c in scored) / len(scored)) if scored else 0.0}
    return out


def format_trend(signal: Dict[str, Any], record: Optional[Dict[str, Any]] = None) -> List[str]:
    trend = signal.get("trend")
    if trend is None:
        return ["**Trend (7-day): ⚪ n/a** — not enough daily history"]
    if trend == -1:
        lines = ["**Trend (7-day): 🔴 DOWN** — daily close below a falling 50 EMA, below the 200 EMA",
                 TREND_TESTED["DOWN"]]
    elif trend == 1:
        lines = ["**Trend (7-day): 🟢 UP** — daily close above a rising 50 EMA, above the 200 EMA",
                 TREND_TESTED["UP"]]
    else:
        lines = ["**Trend (7-day): ⚪ NONE** — the 50/200 EMAs aren't lined up with price"]
    if signal.get("bounce"):
        lines.append(f"**Daily bounce sell: 🔴 ON** — up {signal['pop'] * 100:.1f}% in 3 days inside the downtrend "
                     "(3-day hold)")
        lines.append(TREND_TESTED["BOUNCE"])
    live = (record or {}).get("TREND") or {}
    if live.get("scored"):
        lines.append(f"Trend live: {live['wins']}/{live['scored']} paid, avg {live['avg']:+.2f}%")
    bounce = (record or {}).get("BOUNCE") or {}
    if bounce.get("scored"):
        lines.append(f"Bounce live: {bounce['wins']}/{bounce['scored']} paid, avg {bounce['avg']:+.2f}%")
    return lines
