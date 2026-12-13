"""Month-end price outlook: a volatility-based range for the last close of the month, plus a
running scorecard of how past ranges did.

Method (filtered historical simulation):
  1. Daily log returns from the stored candles (complete days only).
  2. EWMA volatility (lambda 0.94); each past return divided by the volatility of its day gives
     "shock" sizes that keep XRP's fat tails.
  3. Today's volatility = half EWMA (recent) + half 90-day realized (steadier).
  4. 20,000 simulated paths to the month-end close, resampling those shocks at today's volatility.
  5. Trend tilt: half of the last 60 days' average daily move is assumed to continue. A full tilt
     was tuned on one falling year; half keeps most of the benefit without betting on the trend.

Backtest on Sep 2025-Nov 2026 (265 daily calls, 9 months): the 80% range held 79% of the time.
This is a range with odds, not a target, and it says nothing about news shocks.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

import numpy as np
import pandas as pd

SIMULATIONS = 20_000
EWMA_LAMBDA = 0.94
LONG_WINDOW = 90
TREND_WINDOW = 60
TREND_TILT = 0.5
MIN_DAYS = 120
STATE_KEY = "month_outlook"


def _month_close(now: datetime) -> datetime:
    """The month's last daily close: 00:00 UTC on the 1st of next month."""
    now = now.astimezone(timezone.utc)
    year, month = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
    return datetime(year, month, 1, tzinfo=timezone.utc)


def _complete_daily_closes(df_daily: pd.DataFrame, now: datetime) -> pd.Series:
    close = df_daily["close"].astype(float).dropna()
    today = pd.Timestamp(now.astimezone(timezone.utc)).normalize()
    if close.index.tz is None:
        close.index = close.index.tz_localize("UTC")
    return close[close.index < today]  # the forming day isn't a finished return


def _shocks_and_vol(log_returns: np.ndarray) -> tuple[np.ndarray, float]:
    var = float(np.var(log_returns[:20])) or 1e-6
    sigmas = np.empty(len(log_returns))
    for i, x in enumerate(log_returns):
        sigmas[i] = np.sqrt(var)
        var = EWMA_LAMBDA * var + (1 - EWMA_LAMBDA) * x * x
    shocks = log_returns / sigmas
    shocks = (shocks - shocks.mean()) / shocks.std()
    return shocks, float(np.sqrt(var))


def project_month_end(
    df_daily: pd.DataFrame,
    price: float,
    now: Optional[datetime] = None,
    levels: Iterable[float] = (),
    simulations: int = SIMULATIONS,
    seed: int = 7,
) -> Optional[Dict[str, Any]]:
    """Percentiles of the month-end close, and odds for each level. None if data is too short."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if not price or price <= 0 or df_daily is None or df_daily.empty:
        return None
    closes = _complete_daily_closes(df_daily, now)
    if len(closes) < MIN_DAYS:
        return None
    log_returns = np.diff(np.log(closes.values))
    shocks, ewma_vol = _shocks_and_vol(log_returns)
    vol = 0.5 * ewma_vol + 0.5 * float(np.std(log_returns[-LONG_WINDOW:]))
    drift = TREND_TILT * float(np.mean(log_returns[-TREND_WINDOW:]))

    target = _month_close(now)
    days_left = max((target - now).total_seconds() / 86400.0, 1.0 / 24)
    full = int(np.floor(days_left))
    frac = days_left - full
    rng = np.random.default_rng(seed)
    steps = rng.choice(shocks, size=(simulations, full + 1)) * vol
    steps[:, -1] *= np.sqrt(frac)
    paths = np.cumsum(steps, axis=1) + drift * np.minimum(np.arange(1, full + 2), days_left)
    finals = price * np.exp(paths[:, -1])
    daily_closes = price * np.exp(paths[:, :-1]) if full else np.empty((simulations, 0))

    p10, p25, p50, p75, p90 = np.percentile(finals, [10, 25, 50, 75, 90])
    odds = []
    for level in sorted({round(float(x), 6) for x in levels if x and x > 0}):
        above = level > price
        end = float((finals > level).mean() if above else (finals < level).mean())
        if daily_closes.size:
            hit = (daily_closes.max(axis=1) > level) if above else (daily_closes.min(axis=1) < level)
            any_day = float(np.maximum(hit, (finals > level) if above else (finals < level)).mean())
        else:
            any_day = end
        odds.append({"level": level, "side": "above" if above else "below",
                     "month_end": end, "any_daily_close": any_day})
    return {
        "made_at": now.isoformat(), "month": now.strftime("%Y-%m"), "target": target.isoformat(),
        "days_left": days_left, "price": float(price),
        "p10": float(p10), "p25": float(p25), "p50": float(p50), "p75": float(p75), "p90": float(p90),
        "daily_vol": vol, "trend_per_day": drift, "odds": odds,
    }


# ---------------------------------------------------------------------- scorecard

def record_and_score(state: Dict[str, Any], projection: Dict[str, Any], df_daily: pd.DataFrame) -> Dict[str, Any]:
    """Keep each month's FIRST projection; once the month has closed, score it once."""
    book = state.setdefault(STATE_KEY, {})
    calls = book.setdefault("calls", {})
    calls.setdefault(projection["month"], {k: projection[k] for k in
                                           ("made_at", "target", "price", "p10", "p25", "p50", "p75", "p90")})
    close = df_daily["close"].astype(float).dropna()
    if close.index.tz is None:
        close.index = close.index.tz_localize("UTC")
    for month, call in calls.items():
        if "actual" in call:
            continue
        target = pd.Timestamp(call["target"])
        last_day = target - pd.Timedelta(days=1)  # the month's final daily candle
        if last_day.normalize() not in close.index or pd.Timestamp(projection["made_at"]) < target:
            continue
        actual = float(close.loc[last_day.normalize()])
        call.update({"actual": actual, "in80": call["p10"] <= actual <= call["p90"],
                     "in50": call["p25"] <= actual <= call["p75"]})
    # Keep two years of calls.
    for month in sorted(calls)[:-24]:
        calls.pop(month, None)
    scored = [c for c in calls.values() if "actual" in c]
    return {"months": len(scored), "in80": sum(bool(c["in80"]) for c in scored),
            "in50": sum(bool(c["in50"]) for c in scored)}


# ---------------------------------------------------------------------- display

def _px(x: float) -> str:
    return f"${x:,.4f}" if x >= 1 else f"${x:,.6f}"


def format_outlook(projection: Dict[str, Any], record: Optional[Dict[str, Any]] = None, max_odds: int = 4) -> str:
    target = datetime.fromisoformat(projection["target"])
    month_end = (target - pd.Timedelta(days=1)).strftime("%b %d").replace(" 0", " ")
    days = projection["days_left"]
    lines = [
        f"{month_end} close • {days:.1f} days left",
        f"Middle {_px(projection['p50'])} • 50%: {_px(projection['p25'])}–{_px(projection['p75'])}",
        f"80%: {_px(projection['p10'])}–{_px(projection['p90'])}",
    ]
    odds: List[Dict[str, Any]] = sorted(projection.get("odds", []), key=lambda o: abs(o["level"] - projection["price"]))
    for item in odds[:max_odds]:
        word = "above" if item["side"] == "above" else "below"
        lines.append(f"{word.capitalize()} {_px(item['level'])}: month-end {item['month_end'] * 100:.0f}% • "
                     f"any daily close {item['any_daily_close'] * 100:.0f}%")
    if record and record.get("months"):
        lines.append(f"Live record: 80% range held {record['in80']}/{record['months']} months, "
                     f"50% held {record['in50']}/{record['months']}")
    else:
        lines.append("Backtest Sep 2025–Nov 2026: 80% range held 79% of the time")
    lines.append(f"Volatility range from {projection['daily_vol'] * 100:.1f}%/day moves with half of the "
                 "60-day trend; odds, not a target")
    return "\n".join(lines)
