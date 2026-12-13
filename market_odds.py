"""Betting-market odds for XRP this month (Polymarket, Kalshi), shown next to the bot's own numbers.

Both are public, read-only APIs with no key:
  Polymarket Gamma API  GET https://gamma-api.polymarket.com/events/slug/<slug>
                        event "What price will XRP hit in <Month>?" (any touch during the month)
  Kalshi Trade API v2   GET https://api.elections.kalshi.com/trade-api/v2/markets?series_ticker=...
                        "How high/low will XRP get in <Month>?" (any touch during the month)

Anything unexpected (site down, format change, no market this month) returns nothing and the
report goes out without this line. Prices are the market's implied odds of the level being
touched at any moment before month end; they are not the bot's forecast.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import requests

POLYMARKET_EVENT = "https://gamma-api.polymarket.com/events/slug/{slug}"
KALSHI_MARKETS = "https://api.elections.kalshi.com/trade-api/v2/markets"
KALSHI_SERIES = (("KXXRPMAXMON", "above"), ("KXXRPMINMON", "below"))
HEADERS = {"User-Agent": "WaynesWorldXRPBot/1.0 (market odds cross-check)", "Accept": "application/json"}
TIMEOUT = 8
_NUMBER = re.compile(r"\$?\s*(\d+(?:\.\d+)?)")


def _month_words(now: datetime) -> tuple[str, int]:
    return now.strftime("%B").lower(), now.year


def _yes_price(market: Dict[str, Any]) -> Optional[float]:
    raw = market.get("outcomePrices")
    try:
        prices = json.loads(raw) if isinstance(raw, str) else raw
        outcomes = market.get("outcomes")
        outcomes = json.loads(outcomes) if isinstance(outcomes, str) else outcomes
        if isinstance(prices, list) and prices:
            index = 0
            if isinstance(outcomes, list) and "Yes" in outcomes:
                index = outcomes.index("Yes")
            value = float(prices[index])
            return value if 0 <= value <= 1 else None
    except (ValueError, TypeError, json.JSONDecodeError):
        return None
    return None


def parse_polymarket_event(event: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Levels from "What price will XRP hit in <Month>?": ↑ = reach, ↓ = dip."""
    out = []
    for market in event.get("markets") or []:
        if not isinstance(market, dict) or market.get("closed") or market.get("active") is False:
            continue
        label = str(market.get("groupItemTitle") or "")
        question = str(market.get("question") or "")
        text = label or question
        match = _NUMBER.search(text.replace(",", ""))
        price = _yes_price(market)
        if not match or price is None:
            continue
        lowered = (label + " " + question).casefold()
        if "↓" in label or any(word in lowered for word in ("dip", "fall", "drop", "below")):
            side = "below"
        elif "↑" in label or any(word in lowered for word in ("reach", "hit", "above", "rise")):
            side = "above"
        else:
            continue
        out.append({"venue": "Polymarket", "level": float(match.group(1)), "side": side, "odds": price})
    return out


def fetch_polymarket(now: datetime, session: Any = requests) -> List[Dict[str, Any]]:
    month, year = _month_words(now)
    for slug in (f"what-price-will-xrp-hit-in-{month}-{year}", f"what-price-will-xrp-hit-in-{month}"):
        try:
            response = session.get(POLYMARKET_EVENT.format(slug=slug), headers=HEADERS, timeout=TIMEOUT)
            if response.status_code != 200:
                continue
            event = response.json()
            end = str(event.get("endDate") or "")
            if end and not end.startswith(f"{year}-{now.month:02d}") and not end.startswith(
                    f"{year + (now.month == 12)}-{(now.month % 12) + 1:02d}-01"):
                continue  # a stale event from another year
            levels = parse_polymarket_event(event)
            if levels:
                return levels
        except (requests.RequestException, ValueError, AttributeError):
            continue
    return []


def _kalshi_yes(market: Dict[str, Any]) -> Optional[float]:
    def dollars(key_dollars: str, key_cents: str) -> Optional[float]:
        value = market.get(key_dollars)
        if value not in (None, ""):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
        value = market.get(key_cents)
        if isinstance(value, (int, float)) and value > 0:
            return float(value) / 100
        return None

    bid, ask = dollars("yes_bid_dollars", "yes_bid"), dollars("yes_ask_dollars", "yes_ask")
    if bid is not None and ask is not None and 0 < ask <= 1 and bid <= ask and ask - bid <= 0.15:
        return (bid + ask) / 2
    last = dollars("last_price_dollars", "last_price")
    return last if last is not None and 0 <= last <= 1 else None


def parse_kalshi_markets(payload: Dict[str, Any], side: str, now: datetime) -> List[Dict[str, Any]]:
    out = []
    for market in payload.get("markets") or []:
        if not isinstance(market, dict):
            continue
        close = str(market.get("close_time") or market.get("expiration_time") or "")
        if close and not (close.startswith(f"{now.year}-{now.month:02d}")
                          or close.startswith(f"{now.year + (now.month == 12)}-{(now.month % 12) + 1:02d}-01")):
            continue
        strike = market.get("floor_strike") if side == "above" else market.get("cap_strike")
        if not isinstance(strike, (int, float)):
            match = _NUMBER.search(str(market.get("yes_sub_title") or market.get("subtitle") or "").replace(",", ""))
            strike = float(match.group(1)) if match else None
        odds = _kalshi_yes(market)
        if strike is None or odds is None:
            continue
        out.append({"venue": "Kalshi", "level": float(strike), "side": side, "odds": odds})
    return out


def fetch_kalshi(now: datetime, session: Any = requests) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for series, side in KALSHI_SERIES:
        try:
            response = session.get(KALSHI_MARKETS, params={"series_ticker": series, "status": "open", "limit": 100},
                                   headers=HEADERS, timeout=TIMEOUT)
            if response.status_code == 200:
                out.extend(parse_kalshi_markets(response.json(), side, now))
        except (requests.RequestException, ValueError, AttributeError):
            continue
    return out


def fetch_month_odds(now: Optional[datetime] = None, session: Any = requests) -> List[Dict[str, Any]]:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    odds = fetch_polymarket(now, session) + fetch_kalshi(now, session)
    print(f"Market odds: Polymarket {sum(o['venue'] == 'Polymarket' for o in odds)} level(s), "
          f"Kalshi {sum(o['venue'] == 'Kalshi' for o in odds)} level(s)")
    return odds


def pick_levels(odds: List[Dict[str, Any]], price: float, per_side: int = 2) -> List[Dict[str, Any]]:
    """The most informative levels: nearest to price on each side, contested odds preferred."""
    picked: List[Dict[str, Any]] = []
    for side in ("above", "below"):
        rows = [o for o in odds if o["side"] == side and 0.02 <= o["odds"] <= 0.98
                and ((o["level"] > price) if side == "above" else (o["level"] < price))]
        rows.sort(key=lambda o: abs(o["level"] - price))
        seen = set()
        for row in rows:
            key = round(row["level"], 4)
            if key in seen:
                continue
            seen.add(key)
            picked.append(row)
            if len([p for p in picked if p["side"] == side]) >= per_side:
                break
    return picked


_BUCKETS = ((0.10, "long shot"), (0.35, "unlikely"), (0.65, "toss-up"), (0.90, "likely"), (1.01, "near-sure"))


def _bucket(p: float) -> int:
    for i, (edge, _) in enumerate(_BUCKETS):
        if p < edge:
            return i
    return len(_BUCKETS) - 1


def verdict(crowd: float, mine: float, side: str = "above") -> str:
    """Plain-English read of one level. A touch is easier than a close, so the crowd
    running one notch higher than us still counts as agreeing."""
    c, m = _bucket(crowd), _bucket(mine)
    if abs(c - m) <= 1:
        if max(crowd, mine) < 0.35:
            return "we agree: unlikely"
        if min(crowd, mine) >= 0.60:
            return "we agree: likely"
        return "we agree: could go either way"
    if c > m:
        return "crowd sees more upside than us" if side == "above" else "crowd sees more downside than us"
    return "we're more confident than the crowd"


def format_comparison(picked: List[Dict[str, Any]], ours: Dict[float, float], month_label: str,
                      range80: Optional[tuple] = None) -> str:
    if not picked:
        return ""
    lines = ["Bettors on Polymarket/Kalshi wager on XRP *touching* a price any time this month "
             "(a quick wick counts). Our number is for a *daily close* there, which is harder, "
             "so ours should read lower. Nobody wins or loses until the month ends.", ""]
    for row in picked:
        arrow = "⬆️" if row["side"] == "above" else "⬇️"
        level = f"${row['level']:,.2f}"
        crowd = row["odds"]
        mine = ours.get(round(row["level"], 6))
        if mine is None:
            lines.append(f"{arrow} {level}: crowd {crowd * 100:.0f}% ({row['venue']})")
            continue
        lines.append(f"{arrow} {level}: crowd {crowd * 100:.0f}% • us {mine * 100:.0f}% → {verdict(crowd, mine, row['side'])}")
    if range80:
        lines.append("")
        lines.append(f"Our best guess for the {month_label} close: ${range80[0]:,.4f}–${range80[1]:,.4f} "
                     "(lands inside this range about 8 times in 10)")
    lines.append("Big gaps mean the crowd expects wilder swings than our model does.")
    return "\n".join(lines)
