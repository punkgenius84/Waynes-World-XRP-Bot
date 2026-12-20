"""ATE daily signal (spot) for the XRP report.

"ATE market+vol" is the Adaptive Trend Ensemble with a BTC 200-day filter and volatility sizing, frozen on
Dec 14 2026 after its walk-forward and holdout tests. Its code lives unchanged in ate_indicator/ (checked
against ate_indicator/FROZEN_SHA256.txt by the tests). This module only fetches daily candles, picks the
setting exactly as the walk-forward test did, and words the result. It never places a trade.

Setting choice (same as the test): the walk-forward re-picked its setting every 90 days, starting
2022-01-05, by the best Sharpe over the 730 days before each re-pick date.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional

import numpy as np
import pandas as pd
import requests

from ate_indicator import backtest as BT
from ate_indicator import indicators as ind
from ate_indicator import round4 as R4
from ate_indicator import strategies as S
from ate_indicator.candidates import CANDIDATES, adaptive_trend_ensemble

DESIGN = "ATE market+vol"
FOLD_ANCHOR = pd.Timestamp("2022-01-05", tz="UTC")
REPICK_DAYS, TRAIN_DAYS = 90, 730
HISTORY_DAYS = 1500          # enough for a 730-day training window plus warm-up before the last re-pick
COINBASE_URL = "https://api.exchange.coinbase.com/products/{pid}/candles"
CC_HISTODAY = "https://min-api.cryptocompare.com/data/v2/histoday"
NFA = "Backtested daily signal, not live-proven • spot only • not financial advice • DYOR"


# --------------------------------------------------------------------------- data
def _closed_days(df: pd.DataFrame, now: datetime) -> pd.DataFrame:
    """Keep only finished UTC days (today's candle is still forming)."""
    today = pd.Timestamp(now.astimezone(timezone.utc).date(), tz="UTC")
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df[df.index < today]


def fetch_coinbase_daily(coin: str, days: int = HISTORY_DAYS, get=requests.get) -> Optional[pd.DataFrame]:
    """Coinbase public daily candles, 300 per call, no key needed."""
    end = datetime.now(timezone.utc)
    stop = end - timedelta(days=days)
    rows = []
    for _ in range(int(days / 300) + 2):
        start = max(stop, end - timedelta(days=299))
        try:
            r = get(COINBASE_URL.format(pid=f"{coin.upper()}-USD"),
                    params={"granularity": 86400, "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "end": end.strftime("%Y-%m-%dT%H:%M:%SZ")},
                    headers={"User-Agent": "CryptoIntelBot/2.0 (Coinbase)"}, timeout=15)
            if r.status_code != 200:
                break
            batch = r.json()
        except Exception as exc:  # noqa: BLE001
            print(f"⚠️  ATE: Coinbase daily {coin} failed → {exc}")
            break
        if not batch:
            break
        rows += batch
        end = start - timedelta(seconds=1)
        if end <= stop:
            break
        time.sleep(0.15)
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["time", "low", "high", "open", "close", "volume"])
    df.index = pd.to_datetime(df["time"], unit="s", utc=True)
    return df[["open", "high", "low", "close", "volume"]].astype(float).sort_index()


def fetch_cryptocompare_daily(coin: str, days: int = HISTORY_DAYS, api_key: str = "", get=requests.get) -> Optional[pd.DataFrame]:
    try:
        headers = {"authorization": f"Apikey {api_key}"} if api_key else {}
        r = get(CC_HISTODAY, params={"fsym": coin.upper(), "tsym": "USD", "limit": min(int(days), 2000)},
                headers=headers, timeout=20)
        payload = r.json()
        pts = (payload.get("Data") or {}).get("Data") or [] if payload.get("Response") != "Error" else []
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️  ATE: CryptoCompare daily {coin} failed → {exc}")
        return None
    pts = [p for p in pts if float(p.get("close") or 0) > 0]
    if not pts:
        return None
    df = pd.DataFrame(pts)
    df.index = pd.to_datetime(df["time"], unit="s", utc=True)
    df = df.rename(columns={"volumefrom": "volume"})
    return df[["open", "high", "low", "close", "volume"]].astype(float).sort_index()


def fetch_daily(coin: str, api_key: str = "", now: Optional[datetime] = None,
                fetchers: Optional[list[Callable[[], Optional[pd.DataFrame]]]] = None) -> tuple[Optional[pd.DataFrame], str]:
    """Coinbase first, CryptoCompare as backup. Returns closed days only and the source name."""
    now = now or datetime.now(timezone.utc)
    fetchers = fetchers or [("Coinbase", lambda: fetch_coinbase_daily(coin)),
                            ("CryptoCompare", lambda: fetch_cryptocompare_daily(coin, api_key=api_key))]
    for name, fn in fetchers:
        df = fn()
        if df is not None and len(df):
            df = _closed_days(df, now)
            if len(df) >= TRAIN_DAYS + 300:
                return df, name
            print(f"⚠️  ATE: {name} gave only {len(df)} daily bars for {coin}")
    return None, ""


# --------------------------------------------------------------------------- signal
def last_repick_date(day: pd.Timestamp) -> pd.Timestamp:
    k = max(0, int((day - FOLD_ANCHOR).days // REPICK_DAYS))
    return FOLD_ANCHOR + pd.Timedelta(days=REPICK_DAYS * k)


def pick_setting(df: pd.DataFrame, as_of: pd.Timestamp) -> Optional[dict]:
    """The setting the walk-forward would be trading on `as_of`."""
    fn, grid = CANDIDATES[DESIGN]
    mode = BT.MODES["spot"]
    i = int(df.index.searchsorted(last_repick_date(as_of)))
    if i < TRAIN_DAYS:
        return None
    best, best_score = None, -np.inf
    for p in grid:
        pos = fn(df, **p).clip(lower=0)
        score = BT._score(BT.run_positions(df, pos, mode).iloc[i - TRAIN_DAYS:i], 365)
        if score > best_score:
            best, best_score = p, score
    return best


def positions(df: pd.DataFrame, btc_close: pd.Series) -> pd.Series:
    """Spot position (0..1) for every day, setting re-picked on the test's 90-day calendar."""
    R4._btc_cache["s"] = btc_close
    fn, _ = CANDIDATES[DESIGN]
    out = pd.Series(np.nan, index=df.index)
    for start in sorted({last_repick_date(d) for d in df.index if d >= FOLD_ANCHOR}):
        p = pick_setting(df, start)
        if p is None:
            continue
        seg = (df.index >= start) & (df.index < start + pd.Timedelta(days=REPICK_DAYS))
        out[seg] = fn(df, **p).clip(lower=0)[seg]
    return out


MAX_UP, MAX_DOWN = 2.0, 0.9     # search a next close from +200% to -90% of the last close


def _with_next_close(xrp: pd.DataFrame, x: float) -> pd.DataFrame:
    """XRP history plus one hypothetical next day that opens, trades and closes at x."""
    d = xrp.copy()
    d.loc[d.index[-1] + pd.Timedelta(days=1)] = [x, x, x, x, float(d["volume"].iloc[-1])]
    return d


def _xrp_side(xrp: pd.DataFrame, setting: dict, x: float) -> tuple[bool, float]:
    """For a next close x: do the XRP votes pass the setting's threshold, and what size would the
    frozen ATE take with the BTC filter on (votes x volatility sizing)."""
    d = _with_next_close(xrp, x)
    ens = float(adaptive_trend_ensemble(d, setting["full_size"]).iloc[-1])
    size = max(0.0, ens) * float(R4.vol_scale(d, setting["target"]).iloc[-1])
    return ens > 0, size


def _first_close(xrp: pd.DataFrame, setting: dict, want: bool, up: bool) -> Optional[float]:
    """Nearest next close (moving up or down from the last close) where the XRP side passes == want.
    A 1% scan then a bisection to about 0.01%. None if no close in the search range does it."""
    last = float(xrp["close"].iloc[-1])
    steps = np.arange(1, int((MAX_UP if up else MAX_DOWN) * 100) + 1)
    prev = last
    for k in steps:
        x = last * (1 + k / 100) if up else last * (1 - k / 100)
        if _xrp_side(xrp, setting, x)[0] == want:
            lo, hi = prev, x
            for _ in range(20):
                mid = (lo + hi) / 2
                if _xrp_side(xrp, setting, mid)[0] == want:
                    hi = mid
                else:
                    lo = mid
            return float(hi)
        prev = x
    return None


def trigger_levels(xrp: pd.DataFrame, setting: dict, btc_trigger: float, long_now: bool) -> Dict[str, Any]:
    """What the next daily close would have to be to change the signal, from the frozen ATE code.
    Flat: the lowest XRP close whose votes pass the setting's threshold, and the size it would take.
    Long: the highest XRP close whose votes would fail it (the BTC level is the same 200-day line)."""
    last = float(xrp["close"].iloc[-1])
    xrp_ok, size_now = _xrp_side(xrp, setting, last)
    out: Dict[str, Any] = {"xrp_last": last, "xrp_ok": xrp_ok, "btc_level": btc_trigger}
    if long_now:
        out["xrp_flat"] = _first_close(xrp, setting, want=False, up=False)
    else:
        fire = None if xrp_ok else _first_close(xrp, setting, want=True, up=True)
        out["xrp_fire"] = fire
        out["size_if_fired"] = size_now if xrp_ok else (_xrp_side(xrp, setting, fire)[1] if fire else None)
    return out


def compute_signal(xrp: pd.DataFrame, btc: pd.DataFrame) -> Optional[Dict[str, Any]]:
    """Latest daily ATE signal plus the facts behind it. None if there isn't enough history."""
    btc_close = btc["close"]
    R4._btc_cache["s"] = btc_close
    as_of = xrp.index[-1]
    p = pick_setting(xrp, as_of)
    if p is None:
        return None
    fn, _ = CANDIDATES[DESIGN]
    pos = fn(xrp, **p).clip(lower=0)
    size = float(pos.iloc[-1])
    held = pos > 0
    changed = held.ne(held.shift()).cumsum()
    since = pos.index[changed == changed.iloc[-1]][0]

    votes = [S.s_donchian(xrp, **q) for q in S.STRATEGIES["Donchian"][1]] + \
            [S.s_macd(xrp, **q) for q in S.STRATEGIES["MACD"][1]]       # the same votes the ensemble counts
    votes_up = sum(int(v.iloc[-1] > 0) for v in votes)
    votes_down = sum(int(v.iloc[-1] < 0) for v in votes)
    xrp_sma200 = float(ind.sma(xrp["close"], 200).iloc[-1])
    b = R4._btc_close(xrp.index)
    b_sma = ind.sma(b, 200)
    btc_up = bool(b.iloc[-1] > b_sma.iloc[-1])
    # The next daily close X turns the filter on when X > (sum of the last 199 closes + X) / 200,
    # that is when X > the average of the last 199 closes.
    btc_trigger = float(b.iloc[-199:].mean())
    vol = float(xrp["close"].pct_change().rolling(30).std().iloc[-1] * np.sqrt(365))
    return {
        "date": as_of.date().isoformat(), "size": size, "since": since.date().isoformat(),
        "setting": p, "votes_up": votes_up, "votes_n": len(votes), "btc_up": btc_up, "btc": float(b.iloc[-1]),
        "btc_sma200": float(b_sma.iloc[-1]), "vol": vol, "target": float(p["target"]),
        "full_size": bool(p["full_size"]), "votes_down": votes_down,
        "down_counts": bool(xrp["close"].iloc[-1] < xrp_sma200), "xrp_sma200": xrp_sma200,
        "btc_trigger": btc_trigger,
        "levels": trigger_levels(xrp, p, btc_trigger, size > 0),
    }


def reason(sig: Dict[str, Any]) -> str:
    votes = f"{sig['votes_up']} of {sig['votes_n']} trend votes up"
    if sig["size"] <= 0:
        if not sig["btc_up"]:
            return f"Flat: BTC is below its 200-day average, so longs are off ({votes} on XRP)."
        need = "over half" if sig["full_size"] else "more up than down"
        return f"Flat: not enough XRP trend votes to buy ({votes}, needs {need})."
    cut = sig["vol"] > sig["target"]
    size_txt = (f"size cut because XRP's 30-day volatility is {sig['vol']:.0%} vs a {sig['target']:.0%} target"
                if cut else "full size, volatility under target")
    return f"Long: {votes}, BTC above its 200-day average, {size_txt}."


def _price(x: float) -> str:
    return f"{x:,.0f}" if x >= 1000 else f"{x:,.2f}" if x >= 10 else f"{x:.4f}"


def _pct(x: float, ref: float) -> str:
    return f"{x / ref - 1:+.1%}"


def _dollars(size: float) -> str:
    return f"{size:.0%} (${size * 100:,.0f} of $100, ${size * 1000:,.0f} of $1,000)"


def trigger_line(sig: Dict[str, Any]) -> str:
    """A few short lines on what it would take to fire (or to go flat), the size, and the votes.
    Empty for an older signal dict that lacks the vote and trigger details."""
    lv = sig.get("levels")
    if "votes_down" not in sig or "btc_trigger" not in sig or not isinstance(lv, dict):
        return ""
    n, up, down = int(sig["votes_n"]), int(sig["votes_up"]), int(sig["votes_down"])
    net = up - (down if sig.get("down_counts") else 0)
    need = (f"needs up minus down of {n // 2 + 1}+ (full-size setting)" if sig["full_size"]
            else "needs up minus down above 0 (partial-size setting)")
    downs = (f"down votes count while XRP is under its 200-day avg (${_price(float(sig.get('xrp_sma200', 0)))})"
             if sig.get("down_counts") else "down votes don't count (XRP is above its 200-day avg)")
    neutral = max(n - up - down, 0)                     # votes sitting at 0 (neither up nor down)
    votes = f"Votes: {up} up, {down} down, {neutral} neutral of {n}, {downs}; {need}, now {net:+d}"
    last, btc, level = float(lv["xrp_last"]), float(sig["btc"]), float(sig["btc_trigger"])
    if sig["size"] > 0:
        flat = lv.get("xrp_flat")
        x_txt = (f"XRP at or below ${_price(flat)} ({_pct(flat, last)})" if flat
                 else "no single XRP close down to -90% does it")
        return (f"🎯 Holding {_dollars(float(sig['size']))}\n"
                f"Goes flat on a daily close of {x_txt}, or BTC below ${_price(level)} ({_pct(level, btc)})\n"
                f"{votes}")
    btc_txt = (f"BTC filter ON (BTC ${_price(btc)}, needs to stay above ${_price(level)})" if sig["btc_up"]
               else f"BTC above ${_price(level)} ({_pct(level, btc)}), filter OFF")
    fire = lv.get("xrp_fire")
    if lv.get("xrp_ok"):
        xrp_txt = "XRP votes already pass"
    elif fire:
        xrp_txt = f"XRP at or above ${_price(fire)} ({_pct(fire, last)})"
    else:
        xrp_txt = "no single XRP close up to +200% does it (votes must build over days)"
    blockers = [name for name, ok in (("XRP", lv.get("xrp_ok")), ("BTC", sig["btc_up"])) if not ok]
    blocked = {2: "blocked by both", 1: f"blocked by {blockers[0] if blockers else ''}"}.get(len(blockers), "")
    size = lv.get("size_if_fired")
    size_txt = f"If it fired: {_dollars(float(size))}" if size else ""
    return "\n".join(x for x in (
        f"🎯 To fire (next daily close): {xrp_txt} • {btc_txt} • {blocked}".rstrip(" •"),
        size_txt, votes) if x)


def format_field(sig: Optional[Dict[str, Any]], source: str = "") -> tuple[str, str]:
    name = "🧠 ATE Daily Signal (XRP spot)"
    if sig is None:
        return name, f"Not available this run (daily candles could not be fetched).\n{NFA}"
    since = datetime.fromisoformat(sig["since"]).strftime("%b %d").replace(" 0", " ")
    state = f"**LONG {sig['size']:.0%}** of a full position" if sig["size"] > 0 else "**FLAT** (no position)"
    gap = sig["btc"] / sig["btc_sma200"] - 1
    filt = (f"BTC 200-day filter: {'ON (longs allowed)' if sig['btc_up'] else 'OFF (longs blocked)'} — "
            f"BTC {gap:+.1%} vs its 200-day avg")
    src = f" • {source} daily closes" if source else ""
    trig = trigger_line(sig)
    trig = f"{trig}\n" if trig else ""
    return name, (f"{state} since {since}\n{filt}\n{reason(sig)}\n{trig}"
                  f"Close of {sig['date']} UTC{src}\n{NFA}")[:1024]


def build_report(api_key: str = "") -> tuple[str, str, Optional[Dict[str, Any]]]:
    """Fetch, compute and word the field, and hand back the signal too (None if unavailable).
    Never raises: the report must go out regardless."""
    try:
        xrp, src = fetch_daily("XRP", api_key)
        btc, _ = fetch_daily("BTC", api_key)
        if xrp is None or btc is None:
            return (*format_field(None), None)
        sig = compute_signal(xrp, btc)
        if sig:
            print(f"✓ ATE: XRP spot {sig['size']:.0%} as of {sig['date']} ({src})")
        return (*format_field(sig, src), sig)
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️  ATE signal skipped → {exc}")
        return (*format_field(None), None)


def build_field(api_key: str = "") -> tuple[str, str]:
    name, text, _ = build_report(api_key)
    return name, text


# ---------- ATE Indicator Alerts ----------
# A separate Discord message (shown to members as "ATE Indicator Alert") that @mentions one person, only on the day the signal flips
# flat -> long, long -> flat, or changes size by at least `size_step` (0.10 = 10 points,
# the same default as the TradingView alert). State lives in last_alert.json under "ate_ping"
# (the internal key keeps its old name so the saved baseline carries over).

PING_STATE_KEY = "ate_ping"
_USER_ID = re.compile(r"^\d{15,22}$")


def ping_user_id(raw: Optional[str]) -> Optional[str]:
    """A Discord user ID is 15-22 digits. Anything else (a username, blank) gives None."""
    raw = (raw or "").strip().strip("<@!>")
    return raw if _USER_ID.match(raw) else None


def flip_event(prev: Optional[Dict[str, Any]], sig: Optional[Dict[str, Any]],
               size_step: float = 0.10) -> Optional[str]:
    """'long', 'flat', 'resize' or None, comparing today's close with the last recorded close."""
    if not sig or not isinstance(prev, dict) or "date" not in prev or "size" not in prev:
        return None
    if str(sig["date"]) <= str(prev["date"]):   # same day (reports run every 2 hours) or older data
        return None
    was, now = float(prev["size"]), float(sig["size"])
    if was <= 0 < now:
        return "long"
    if was > 0 >= now:
        return "flat"
    if was > 0 and now > 0 and abs(now - was) >= size_step - 1e-9:
        return "resize"
    return None


def ping_record(sig: Dict[str, Any]) -> Dict[str, Any]:
    return {"date": str(sig["date"]), "size": round(float(sig["size"]), 6)}


def ping_text(kind: str, sig: Dict[str, Any], prev: Dict[str, Any], user_id: Optional[str] = None) -> str:
    day = datetime.fromisoformat(sig["date"]).strftime("%b %d").replace(" 0", " ")
    was = float(prev["size"])
    head = {
        "long":   f"🟢 **ATE Indicator Alert: XRP spot went LONG {sig['size']:.0%}** (was flat)",
        "flat":   f"🔴 **ATE Indicator Alert: XRP spot went FLAT** (was long {was:.0%})",
        "resize": f"🟡 **ATE Indicator Alert: XRP spot size change, now LONG {sig['size']:.0%}** (was {was:.0%})",
    }[kind]
    mention = f"<@{user_id}> " if user_id else ""
    return f"{mention}{head} on the {day} UTC daily close.\n{reason(sig)}\n{NFA}"[:2000]


def plan_ping(state: Dict[str, Any], sig: Optional[Dict[str, Any]], size_step: float = 0.10,
              user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Decide what to do this run. Returns None when nothing changes, else
    {"record": new state, "content": message or None, "user_id": ...}.
    The caller saves "record" only after a ping (if any) went out, so a failed post retries next run.
    The first run ever only records a baseline, so turning this on never pings by itself."""
    if not sig:
        return None
    prev = state.get(PING_STATE_KEY) if isinstance(state, dict) else None
    if not isinstance(prev, dict) or "date" not in prev or "size" not in prev:
        return {"record": ping_record(sig), "content": None, "user_id": user_id}
    if str(sig["date"]) <= str(prev["date"]):
        return None
    kind = flip_event(prev, sig, size_step)
    content = ping_text(kind, sig, prev, user_id) if kind else None
    return {"record": ping_record(sig), "content": content, "user_id": user_id, "kind": kind}
