"""Week-end and month-end price outlook: a volatility-based range for a future close, odds at
key levels, and running scorecards of how past ranges did.

Method (filtered historical simulation):
  1. Daily candles from the stored history (complete days only).
  2. EWMA volatility (lambda 0.94); each past day's close-to-close move AND its intraday high/low
     swings are divided by that day's volatility, giving "shock" days that keep XRP's fat tails.
  3. Today's volatility = half EWMA (recent) + half 90-day realized (steadier).
  4. 20,000 simulated paths to the target close, resampling whole shock days at today's volatility,
     so both closes and intraday touches are simulated.
  5. Trend tilt: half of the last 60 days' average daily move is assumed to continue. A full tilt
     was tuned on one falling year; half keeps most of the benefit without betting on the trend.

Backtests on Sep 2025-Nov 2026 data: month-end 80% range held 79% of 265 daily calls; week-end
(7-day) 80% range held 80% of 290. Ranges with odds, not targets; they cannot see news shocks.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

import numpy as np
import pandas as pd

SIMULATIONS = 20_000
EWMA_LAMBDA = 0.94
LONG_WINDOW = 90
TREND_WINDOW = 60
TREND_TILT = 0.5
MIN_DAYS = 120
# Level odds (closing a day beyond a level) checked out best with no trend tilt: Brier 0.167 vs
# 0.176 for always guessing the average. Low odds were accurate (7% -> 5%, 23% -> 20%); odds above
# ~40% ran high (40% -> 29%, 57% -> 41%). "Month-end beyond a level" and intraday-touch odds had no
# skill and are not shown.
LEVEL_ODDS_TILT = 0.0
STATE_KEY = "month_outlook"
WEEK_STATE_KEY = "week_outlook"


# ---------------------------------------------------------------------- targets

def _month_close(now: datetime) -> datetime:
    """The month's last daily close: 00:00 UTC on the 1st of next month."""
    now = now.astimezone(timezone.utc)
    year, month = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
    return datetime(year, month, 1, tzinfo=timezone.utc)


def week_close(now: datetime, min_hours: float = 12.0) -> datetime:
    """Sunday's daily close (00:00 UTC Monday). Within `min_hours` of it, use next week's."""
    now = now.astimezone(timezone.utc)
    monday = (now + timedelta(days=7 - now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    if (monday - now).total_seconds() < min_hours * 3600:
        monday += timedelta(days=7)
    return monday


# ---------------------------------------------------------------------- engine

def _complete_days(df_daily: pd.DataFrame, now: datetime) -> pd.DataFrame:
    d = df_daily[["high", "low", "close"]].astype(float).dropna()
    if d.index.tz is None:
        d = d.tz_localize("UTC")
    today = pd.Timestamp(now.astimezone(timezone.utc)).normalize()
    return d[d.index < today]  # the forming day isn't a finished day


def _shock_days(days: pd.DataFrame) -> tuple[np.ndarray, float, np.ndarray]:
    """Standardized (close move, high swing, low swing) per day, today's EWMA vol, raw returns."""
    close = days["close"].values
    prev = close[:-1]
    ret = np.log(close[1:] / prev)
    up = np.log(np.maximum(days["high"].values[1:], close[1:]) / prev)
    down = np.log(np.minimum(days["low"].values[1:], close[1:]) / prev)
    var = float(np.var(ret[:20])) or 1e-6
    sig = np.empty(len(ret))
    for i, x in enumerate(ret):
        sig[i] = np.sqrt(var)
        var = EWMA_LAMBDA * var + (1 - EWMA_LAMBDA) * x * x
    mean, std = (ret / sig).mean(), (ret / sig).std()
    shocks = np.column_stack([(ret / sig - mean) / std, up / sig / std, down / sig / std])
    return shocks, float(np.sqrt(var)), ret


def project_close(
    df_daily: pd.DataFrame,
    price: float,
    target: datetime,
    now: Optional[datetime] = None,
    levels: Iterable[float] = (),
    touched_high: Optional[float] = None,
    touched_low: Optional[float] = None,
    simulations: int = SIMULATIONS,
    seed: int = 7,
    tilt: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Percentiles of the close at `target`, and odds for each level.

    `touched_high` / `touched_low` are the extremes already printed in the current period (for
    "will it hit X this month" questions a level already reached counts as hit).
    """
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if not price or price <= 0 or df_daily is None or df_daily.empty:
        return None
    days = _complete_days(df_daily, now)
    if len(days) < MIN_DAYS:
        return None
    shocks, ewma_vol, ret = _shock_days(days)
    vol = 0.5 * ewma_vol + 0.5 * float(np.std(ret[-LONG_WINDOW:]))
    drift = (TREND_TILT if tilt is None else tilt) * float(np.mean(ret[-TREND_WINDOW:]))

    days_left = max((target - now).total_seconds() / 86400.0, 1.0 / 24)
    steps = int(np.ceil(days_left))
    scale = np.ones(steps)
    scale[-1] = days_left - (steps - 1)  # last, partial day
    rng = np.random.default_rng(seed)
    pick = shocks[rng.integers(0, len(shocks), size=(simulations, steps))]
    step_sd = vol * np.sqrt(scale)
    moves = pick[:, :, 0] * step_sd + drift * scale
    before = np.cumsum(moves, axis=1) - moves  # log level at each day's open
    log_close = before[:, -1] + moves[:, -1]
    path_high = np.max(before + np.maximum(pick[:, :, 1] * step_sd + drift * scale, moves), axis=1)
    path_low = np.min(before + np.minimum(pick[:, :, 2] * step_sd + drift * scale, moves), axis=1)
    finals = price * np.exp(log_close)
    highs, lows = price * np.exp(path_high), price * np.exp(path_low)
    daily = price * np.exp(np.cumsum(moves, axis=1)[:, :-1]) if steps > 1 else np.empty((simulations, 0))

    p10, p25, p50, p75, p90 = np.percentile(finals, [10, 25, 50, 75, 90])
    odds = []
    for level in sorted({round(float(x), 6) for x in levels if x and x > 0}):
        above = level > price
        end = float((finals > level).mean() if above else (finals < level).mean())
        if daily.size:
            hit_day = (daily.max(axis=1) > level) if above else (daily.min(axis=1) < level)
            any_close = float((hit_day | ((finals > level) if above else (finals < level))).mean())
        else:
            any_close = end
        touch = float((highs >= level).mean() if above else (lows <= level).mean())
        if above and touched_high is not None and touched_high >= level:
            touch = 1.0
        if not above and touched_low is not None and touched_low <= level:
            touch = 1.0
        odds.append({"level": level, "side": "above" if above else "below",
                     "month_end": end, "any_daily_close": any_close, "touch": touch})
    return {
        "made_at": now.isoformat(), "month": now.strftime("%Y-%m"), "target": target.isoformat(),
        "days_left": days_left, "price": float(price),
        "p10": float(p10), "p25": float(p25), "p50": float(p50), "p75": float(p75), "p90": float(p90),
        "daily_vol": vol, "trend_per_day": drift, "odds": odds,
    }


def project_month_end(df_daily: pd.DataFrame, price: float, now: Optional[datetime] = None,
                      levels: Iterable[float] = (), **kwargs) -> Optional[Dict[str, Any]]:
    """Range with the trend tilt; level odds from an untilted run (they checked out better)."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    projection = project_close(df_daily, price, _month_close(now), now=now, **kwargs)
    if projection and levels:
        untilted = project_close(df_daily, price, _month_close(now), now=now, levels=levels,
                                 tilt=LEVEL_ODDS_TILT, **kwargs)
        projection["odds"] = untilted["odds"] if untilted else []
    return projection


def project_week_end(df_daily: pd.DataFrame, price: float, now: Optional[datetime] = None,
                     **kwargs) -> Optional[Dict[str, Any]]:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    projection = project_close(df_daily, price, week_close(now), now=now, **kwargs)
    if projection:
        target = datetime.fromisoformat(projection["target"]) - timedelta(days=1)
        projection["week"] = f"{target.isocalendar().year}-W{target.isocalendar().week:02d}"
    return projection


# ---------------------------------------------------------------------- scorecards

def _score(book: Dict[str, Any], period: str, projection: Dict[str, Any], df_daily: pd.DataFrame,
           keep: int) -> Dict[str, Any]:
    calls = book.setdefault("calls", {})
    calls.setdefault(period, {k: projection[k] for k in
                              ("made_at", "target", "price", "p10", "p25", "p50", "p75", "p90")})
    close = df_daily["close"].astype(float).dropna()
    if close.index.tz is None:
        close.index = close.index.tz_localize("UTC")
    now = pd.Timestamp(projection["made_at"])
    for call in calls.values():
        if "actual" in call:
            continue
        target = pd.Timestamp(call["target"])
        last_day = (target - pd.Timedelta(days=1)).normalize()  # the period's final daily candle
        if now < target or last_day not in close.index:
            continue
        actual = float(close.loc[last_day])
        call.update({"actual": actual, "in80": call["p10"] <= actual <= call["p90"],
                     "in50": call["p25"] <= actual <= call["p75"]})
    for old in sorted(calls)[:-keep]:
        calls.pop(old, None)
    scored = [c for c in calls.values() if "actual" in c]
    return {"months": len(scored), "periods": len(scored), "in80": sum(bool(c["in80"]) for c in scored),
            "in50": sum(bool(c["in50"]) for c in scored)}


def record_and_score(state: Dict[str, Any], projection: Dict[str, Any], df_daily: pd.DataFrame) -> Dict[str, Any]:
    """Keep each month's FIRST projection; once the month has closed, score it once."""
    return _score(state.setdefault(STATE_KEY, {}), projection["month"], projection, df_daily, keep=24)


def record_and_score_week(state: Dict[str, Any], projection: Dict[str, Any], df_daily: pd.DataFrame) -> Dict[str, Any]:
    """Keep each week's FIRST projection; once Sunday's close is in, score it once."""
    return _score(state.setdefault(WEEK_STATE_KEY, {}), projection["week"], projection, df_daily, keep=104)


# ---------------------------------------------------------------------- display

def _px(x: float) -> str:
    return f"${x:,.4f}" if x >= 1 else f"${x:,.6f}"


def _close_label(projection: Dict[str, Any]) -> str:
    target = datetime.fromisoformat(projection["target"])
    return (target - timedelta(days=1)).strftime("%a %b %d").replace(" 0", " ")


def format_outlook(projection: Dict[str, Any], record: Optional[Dict[str, Any]] = None, max_odds: int = 4) -> str:
    lines = [
        f"{_close_label(projection)} close • {projection['days_left']:.1f} days left",
        f"Middle {_px(projection['p50'])} • 50%: {_px(projection['p25'])}–{_px(projection['p75'])}",
        f"80%: {_px(projection['p10'])}–{_px(projection['p90'])}",
    ]
    odds: List[Dict[str, Any]] = sorted(projection.get("odds", []), key=lambda o: abs(o["level"] - projection["price"]))
    by = _close_label(projection).split(" ", 1)[1]
    for item in odds[:max_odds]:
        word = "above" if item["side"] == "above" else "below"
        lines.append(f"A daily close {word} {_px(item['level'])} by {by}: {item['any_daily_close'] * 100:.0f}%")
    if odds:
        lines.append("(level odds: low ones tested accurate; above ~40% they ran high)")
    if record and record.get("months"):
        lines.append(f"Live record: 80% range held {record['in80']}/{record['months']} months, "
                     f"50% held {record['in50']}/{record['months']}")
    else:
        lines.append("Backtest Sep 2025–Nov 2026: 80% range held 79% of the time")
    lines.append(f"Volatility range from {projection['daily_vol'] * 100:.1f}%/day moves with half of the "
                 "60-day trend; odds, not a target")
    return "\n".join(lines)


def format_week(projection: Dict[str, Any], record: Optional[Dict[str, Any]] = None, max_odds: int = 2) -> str:
    lines = [
        f"{_close_label(projection)} close (Sunday) • {projection['days_left']:.1f} days left",
        f"Middle {_px(projection['p50'])} • 50%: {_px(projection['p25'])}–{_px(projection['p75'])} • "
        f"80%: {_px(projection['p10'])}–{_px(projection['p90'])}",
    ]
    if record and record.get("periods"):
        lines.append(f"Live record: 80% range held {record['in80']}/{record['periods']} weeks")
    else:
        lines.append("Backtest: 80% weekly range held 80% of 290 calls")
    return "\n".join(lines)
