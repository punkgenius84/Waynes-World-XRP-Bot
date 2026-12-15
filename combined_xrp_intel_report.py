#!/usr/bin/env python3
"""
combined_xrp_intel_report.py

Crypto Intelligence Report Bot — 2025/2026 Edition

Core philosophy unchanged:
- Position = Daily + 4H structure first. RSI/BB support only.
- Scalper = 1H > 15m > 5m EMA alignment.
- No buy/sell commands. Descriptive levels and conditions only.

2026-09 intelligence upgrades:
- Scalper confidence uses 15m RSI, not 4H RSI.
- 15m volume confirmation is reported separately from 4H volume.
- Missing 15m/5m data lowers scalper confidence instead of counting as Neutral.
- Compact Market Condition layer: TREND / RANGE / BREAKOUT / PULLBACK / REVERSAL WATCH.
- Key Levels from confirmed Daily/4H swings + descriptive break/loss language.

2026-09-23 price fixes:
- Live USD first; never treat 4H close as spot if 1H/1m exists.
- Histohour/histominute quote USD before USDT.
- Reject live ticks that diverge >4% from last candle close.
- 24h % uses the same spot vs hourly close ~24h ago.
- Coinbase public candles/ticker are the primary data source (no API key);
  CryptoCompare is the backup.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import tempfile
import time
from io import StringIO
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import pytz
import requests
import pandas as pd
from discord_webhook import DiscordWebhook, DiscordEmbed

import market_odds
import month_outlook
import scalper_signal

try:  # ATE daily signal (frozen indicator); the report must still post if this module fails to load
    import ate_signal
except Exception as _ate_exc:  # noqa: BLE001
    ate_signal = None
    print(f"⚠️  ATE signal module unavailable → {_ate_exc}")

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np              # noqa: E402
import tweepy                   # noqa: E402


CONFIG_FILE  = "config.json"
STATE_FILE   = "last_alert.json"
SURGE_STATE_FILE = "surge_state.json"
HISTORY_DIR  = "history"

DEFAULT_CONFIG: Dict[str, Any] = {
    "coins": ["XRP", "BTC", "ETH", "ADA", "SOL", "HBAR", "ZEC"],
    "scheduled_hours_est": [8, 12, 16, 21, 0, 4],
    "surge_threshold_pct": 5.0,
    "surge_cooldown_hours": 2,
    "history_max_rows": 10000,
    "post_reports_to_x": False,
    "enable_news": False,
    "tweet_on_force": True,
    "tweet_report_symbols": ["XRP", "BTC"],
    "news_pages_max": 6,
    "news_allowlist_domains": [
        "coindesk.com",
        "cointelegraph.com",
        "decrypt.co",
        "ambcrypto.com",
        "u.today",
        "theblock.co",
        "beincrypto.com",
        "cryptoslate.com",
        "bitcoinmagazine.com",
        "cryptonews.com",
    ],
    "news_max_per_coin": 5,
    "news_global_cap": 45,
    "xrp_tweet_charts_enabled": True,
    "xrp_tweet_chart_bars": {"Daily": 140, "4H": 220, "1H": 260, "15m": 260},
    "btc_tweet_charts_enabled": True,
    "btc_tweet_chart_bars": {"Daily": 140, "4H": 220, "1H": 260, "15m": 260},
    "histominute_limit_15m": 300,
    "histominute_limit_5m": 300,
}

CRYPTOCOMPARE_HISTOHOUR   = "https://min-api.cryptocompare.com/data/v2/histohour"
CRYPTOCOMPARE_HISTOMINUTE = "https://min-api.cryptocompare.com/data/v2/histominute"
CRYPTOCOMPARE_PRICE      = "https://min-api.cryptocompare.com/data/price"
NEWS_ENDPOINT             = "https://min-api.cryptocompare.com/data/v2/news/"

LIVE_VS_HOURLY_MAX_DIVERGENCE = 0.04

COINBASE_CANDLES_URL = "https://api.exchange.coinbase.com/products/{product_id}/candles"
COINBASE_TICKER_URL  = "https://api.exchange.coinbase.com/products/{product_id}/ticker"
_COINBASE_GRANULARITY_SEC = {1: 60, 5: 300, 15: 900, 60: 3600, 360: 21600, 1440: 86400}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(out.get(k), dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _load_config() -> Dict[str, Any]:
    cfg = {}
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                cfg = json.load(f) or {}
        except Exception as e:
            print(f"⚠️  Config load failed ({e}) → using defaults")

    cfg = _deep_merge(DEFAULT_CONFIG, cfg)
    _validate_config(cfg)

    if not os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "w") as f:
                json.dump(cfg, f, indent=2)
        except Exception:
            pass

    return cfg


def _validate_config(cfg: Dict[str, Any]) -> None:
    coins = cfg.get("coins")
    if isinstance(coins, str):
        coins = [c.strip().upper() for c in coins.split(",") if c.strip()]
    if not isinstance(coins, list):
        coins = []
    coins = [str(c).upper().strip() for c in coins if str(c).strip()]
    if not coins:
        print("⚠️  config.coins is empty/invalid → using DEFAULT_CONFIG.coins")
        coins = list(DEFAULT_CONFIG["coins"])
    cfg["coins"] = coins

    hrs = cfg.get("scheduled_hours_est")
    if not isinstance(hrs, list):
        hrs = []
    fixed_hrs: List[int] = []
    for h in hrs:
        try:
            fixed_hrs.append(int(h))
        except Exception:
            continue
    if not fixed_hrs:
        fixed_hrs = list(DEFAULT_CONFIG["scheduled_hours_est"])
    cfg["scheduled_hours_est"] = fixed_hrs

    for k in ["surge_threshold_pct", "surge_cooldown_hours"]:
        try:
            cfg[k] = float(cfg.get(k, DEFAULT_CONFIG[k]))
        except Exception:
            cfg[k] = float(DEFAULT_CONFIG[k])

    for k in ["history_max_rows", "news_pages_max", "news_max_per_coin", "news_global_cap"]:
        try:
            cfg[k] = int(cfg.get(k, DEFAULT_CONFIG[k]))
        except Exception:
            cfg[k] = int(DEFAULT_CONFIG[k])

    for k in ["histominute_limit_15m", "histominute_limit_5m"]:
        try:
            cfg[k] = int(cfg.get(k, DEFAULT_CONFIG[k]))
        except Exception:
            cfg[k] = int(DEFAULT_CONFIG[k])
        cfg[k] = max(50, min(cfg[k], 500))


def _load_state() -> Dict[str, Any]:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f) or {}
        except Exception:
            return {}
    return {}


def _ensure(root: dict, *keys: str, default: dict | list | None = None) -> dict:
    ref = root
    for k in keys[:-1]:
        ref = ref.setdefault(k, {})
    ref.setdefault(keys[-1], {} if default is None else default)
    return root


def _sanitize_state(st: Dict[str, Any]) -> Dict[str, Any]:
    st = dict(st or {})
    posted = st.get("news_posted")
    if isinstance(posted, dict):
        st["news_posted"] = {k: v for k, v in posted.items()
                             if isinstance(k, str) and k.startswith("http") and isinstance(v, str)}
    else:
        st["news_posted"] = {}
    for dead in ("news", "news_posted_24h"):
        st.pop(dead, None)
    return st


def _load_surge_state(legacy: Dict[str, Any]) -> Dict[str, Any]:
    surge: Dict[str, Any] = {}
    if os.path.exists(SURGE_STATE_FILE):
        try:
            with open(SURGE_STATE_FILE, "r") as f:
                surge = json.load(f) or {}
        except Exception:
            surge = {}
    for k in [k for k in list(legacy) if k.endswith("_last_surge")]:
        surge.setdefault(k, legacy[k])
        legacy.pop(k, None)
    return surge


config      = _load_config()
state       = _sanitize_state(_load_state())
surge_state = _load_surge_state(state)

eastern    = pytz.timezone("America/New_York")
now_est    = datetime.now(eastern)
today_key  = now_est.strftime("%Y-%m-%d")

COINS = {
    "XRP":  {"color": 0x9B59B6, "thumb": "https://cryptologos.cc/logos/xrp-xrp-logo.png"},
    "BTC":  {"color": 0xF7931A, "thumb": "https://cryptologos.cc/logos/bitcoin-btc-logo.png"},
    "ETH":  {"color": 0x627EEA, "thumb": "https://cryptologos.cc/logos/ethereum-eth-logo.png"},
    "ADA":  {"color": 0x0033AD, "thumb": "https://cryptologos.cc/logos/cardano-ada-logo.png"},
    "SOL":  {"color": 0x14F195, "thumb": "https://cryptologos.cc/logos/solana-sol-logo.png"},
    "HBAR": {"color": 0x222222, "thumb": "https://cryptologos.cc/logos/hedera-hashgraph-hbar-logo.png"},
    "ZEC":  {"color": 0xF4B728, "thumb": "https://cryptologos.cc/logos/zcash-zec-logo.png"},
}


@dataclass(frozen=True)
class TwitterClients:
    v2: tweepy.Client
    v1: tweepy.API


def get_twitter_clients() -> Optional[TwitterClients]:
    api_key      = os.getenv("X_API_KEY")
    api_secret   = os.getenv("X_API_SECRET")
    access_token = os.getenv("X_ACCESS_TOKEN")
    access_secret = os.getenv("X_ACCESS_SECRET")

    if not all([api_key, api_secret, access_token, access_secret]):
        print("⚠️  X: Missing credentials")
        return None

    try:
        v2 = tweepy.Client(
            consumer_key=api_key,
            consumer_secret=api_secret,
            access_token=access_token,
            access_token_secret=access_secret,
        )
        auth = tweepy.OAuth1UserHandler(api_key, api_secret, access_token, access_secret)
        v1   = tweepy.API(auth, wait_on_rate_limit=True)
        print("✓ X clients initialized (v2 + v1.1 media)")
        return TwitterClients(v2=v2, v1=v1)
    except Exception as e:
        print(f"❌ X setup failed: {e}")
        return None


# Only build X clients when X posting is on, so disabled runs don't log a credentials warning.
twitter_clients = get_twitter_clients() if bool(config.get("post_reports_to_x", False)) else None

pathlib.Path(HISTORY_DIR).mkdir(exist_ok=True)


_CONFLICT_RE = re.compile(r"^(<<<<<<<|=======|>>>>>>>)")
_HIST_COLS   = ["timestamp", "open", "high", "low", "close", "volume"]


def _read_history_csv(file_path: str) -> pd.DataFrame:
    with open(file_path, "r", encoding="utf-8", errors="replace") as f:
        lines = [ln for ln in f if not _CONFLICT_RE.match(ln)]
    return pd.read_csv(StringIO("".join(lines)), on_bad_lines="skip")


def _backup_corrupt(file_path: str) -> None:
    try:
        bak = f"{file_path}.corrupt-{int(time.time())}.bak"
        shutil.copy2(file_path, bak)
        print(f"   ↳ original kept as {bak}")
    except Exception:
        pass


def safe_load_history(coin: str) -> pd.DataFrame:
    file_path = os.path.join(HISTORY_DIR, f"{coin}.csv")
    empty = pd.DataFrame(columns=_HIST_COLS)
    if not os.path.exists(file_path):
        empty.to_csv(file_path, index=False)
        return empty
    try:
        df = _read_history_csv(file_path)
        if not set(_HIST_COLS).issubset(df.columns):
            print(f"⚠️  {coin}: CSV missing columns → starting fresh (original backed up)")
            _backup_corrupt(file_path)
            return empty
        df = df.dropna(subset=["timestamp", "close"], how="any")
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce", utc=True)
        df = df.dropna(subset=["timestamp"])
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df.dropna(subset=["close"])
        return df.sort_values("timestamp").drop_duplicates("timestamp")
    except Exception as e:
        print(f"⚠️  {coin}: CSV load error ({e}) → continuing without local history")
        _backup_corrupt(file_path)
        return empty


def safe_save_history(coin: str, df: pd.DataFrame) -> None:
    try:
        df = df.copy()
        df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
        df = df.sort_values("timestamp").drop_duplicates("timestamp")
        max_rows = int(config.get("history_max_rows", 10000))
        if len(df) > max_rows:
            df = df.iloc[-max_rows:]
        file_path = os.path.join(HISTORY_DIR, f"{coin}.csv")
        df.to_csv(file_path, index=False)
        print(f"✓ {coin}: Saved {len(df)} history rows")
    except Exception as e:
        print(f"❌ {coin}: Failed to save history: {e}")


def _cc_to_ohlcv_df(data_points: List[dict]) -> pd.DataFrame:
    df = pd.DataFrame(
        [
            {
                "timestamp": pd.to_datetime(d["time"], unit="s", utc=True),
                "open":      float(d["open"]),
                "high":      float(d["high"]),
                "low":       float(d["low"]),
                "close":     float(d["close"]),
                "volume":    float(d.get("volumeto", d.get("volumefrom", 0.0))),
            }
            for d in data_points
            if d.get("time", 0) > 0
        ]
    )
    if df.empty:
        return df
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
    return df.sort_values("timestamp").drop_duplicates("timestamp")


def _cc_get(url: str, params: Dict[str, Any], timeout: int = 20, tries: int = 3) -> requests.Response:
    headers = {}
    key = os.getenv("CRYPTOCOMPARE_API_KEY", "").strip()
    if key:
        headers["authorization"] = f"Apikey {key}"
    last_exc: Optional[Exception] = None
    for attempt in range(tries):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=timeout)
            if r.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {r.status_code}", response=r)
            r.raise_for_status()
            try:
                payload = r.json()
            except Exception:
                payload = None
            if isinstance(payload, dict):
                msg = str(payload.get("Message") or payload.get("message") or "")
                if payload.get("Response") == "Error" and "rate limit" in msg.lower():
                    raise requests.HTTPError(f"CryptoCompare rate limit: {msg}", response=r)
            return r
        except Exception as e:  # noqa: BLE001
            last_exc = e
            if attempt < tries - 1:
                time.sleep(2 * (attempt + 1))
    raise last_exc  # type: ignore[misc]


def _cc_points(r: requests.Response) -> List[dict]:
    payload = r.json()
    if isinstance(payload, dict) and payload.get("Response") == "Error":
        raise ValueError(payload.get("Message", "CryptoCompare error"))
    return (payload.get("Data") or {}).get("Data") or []


def _fetch_histohour_raw(coin: str, limit: int = 2000) -> List[dict]:
    for tsym in ("USD", "USDT"):
        try:
            r = _cc_get(CRYPTOCOMPARE_HISTOHOUR, {"fsym": coin, "tsym": tsym, "limit": int(limit)})
            data_points = _cc_points(r)
            if data_points:
                print(f"✓ {coin}: histohour tsym={tsym} ({len(data_points)} bars)")
                return data_points
        except Exception as e:
            print(f"⚠️  {coin}: histohour tsym={tsym} error → {e}")
    return []


def _coinbase_candles_request(
    coin: str,
    granularity: int,
    tsym: str = "USD",
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> Optional[pd.DataFrame]:
    product_id = f"{coin.upper()}-{tsym.upper()}"
    params: Dict[str, Any] = {"granularity": int(granularity)}
    if start is not None:
        params["start"] = start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if end is not None:
        params["end"] = end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        r = requests.get(
            COINBASE_CANDLES_URL.format(product_id=product_id),
            params=params,
            headers={"User-Agent": "CryptoIntelBot/2.0 (Coinbase)"},
            timeout=15,
        )
        if r.status_code == 404:
            return None
        r.raise_for_status()
        rows = r.json()
        if not rows:
            return pd.DataFrame(columns=_HIST_COLS)
        df = pd.DataFrame(rows, columns=["time", "low", "high", "open", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["time"], unit="s", utc=True)
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df.dropna(subset=["close"]).sort_values("timestamp").drop_duplicates("timestamp")
        return df[["timestamp", "open", "high", "low", "close", "volume"]]
    except Exception as e:
        print(f"⚠️  {coin}: Coinbase candles fetch failed (gran={granularity}) → {e}")
        return None


def fetch_coinbase_candles(coin: str, aggregate: int, tsym: str = "USD") -> Optional[pd.DataFrame]:
    granularity = _COINBASE_GRANULARITY_SEC.get(int(aggregate))
    if granularity is None:
        return None
    df = _coinbase_candles_request(coin, granularity, tsym=tsym)
    if df is None or df.empty:
        return None
    return df.set_index("timestamp")[["open", "high", "low", "close", "volume"]]


def fetch_coinbase_hourly(coin: str, lookback_hours: int = 1800, tsym: str = "USD") -> Optional[pd.DataFrame]:
    """Page Coinbase 1H candles. ~300 bars per call."""
    granularity = 3600
    max_per_call = 300
    end = datetime.now(timezone.utc)
    start_limit = end - timedelta(hours=int(lookback_hours))
    frames: List[pd.DataFrame] = []
    guard = 0
    while end > start_limit and guard < 12:
        guard += 1
        start = max(start_limit, end - timedelta(hours=max_per_call))
        df = _coinbase_candles_request(coin, granularity, tsym=tsym, start=start, end=end)
        if df is None:
            break
        if df.empty:
            end = start
            continue
        frames.append(df)
        oldest = df["timestamp"].min().to_pydatetime()
        if oldest.tzinfo is None:
            oldest = oldest.replace(tzinfo=timezone.utc)
        if oldest <= start_limit or len(df) < 2:
            break
        end = oldest - timedelta(seconds=1)
        time.sleep(0.15)
    if not frames:
        return None
    out = pd.concat(frames, ignore_index=True)
    out["timestamp"] = pd.to_datetime(out["timestamp"], utc=True)
    out = out.sort_values("timestamp").drop_duplicates("timestamp")
    print(f"✓ {coin}: Coinbase hourly ({len(out)} bars)")
    return out


# Which feed supplied this run's recent candles, so dollar volume can say whose volume it is.
HOURLY_SOURCE: Dict[str, str] = {}


def fetch_data(coin: str) -> Tuple[Optional[pd.DataFrame], Optional[pd.DataFrame], Optional[pd.DataFrame]]:
    history_df = safe_load_history(coin)
    HOURLY_SOURCE[coin.upper()] = "local history"
    hour_limit = 72 if len(history_df) >= 200 else 2000
    df_new = pd.DataFrame(columns=_HIST_COLS)

    # Coinbase public candles are the primary source (no API key, no monthly cap).
    # CryptoCompare is the backup if Coinbase is down or doesn't list the pair.
    cb = fetch_coinbase_hourly(coin, lookback_hours=hour_limit, tsym="USD")
    if cb is not None and not cb.empty:
        df_new = cb
        HOURLY_SOURCE[coin.upper()] = "Coinbase"
    else:
        print(f"⚠️  {coin}: Coinbase hourly empty — trying CryptoCompare")
        try:
            data_points = _fetch_histohour_raw(coin, limit=hour_limit)
            if data_points:
                df_new = _cc_to_ohlcv_df(data_points)
                HOURLY_SOURCE[coin.upper()] = "CryptoCompare aggregate"
        except Exception as e:
            print(f"⚠️  {coin}: histohour failed → {e}")

    if df_new is None or df_new.empty:
        print(f"⚠️  {coin}: no remote hourly — fallback local CSV only")
        if history_df.empty:
            return None, None, None
        combined = history_df
    else:
        combined = pd.concat([history_df, df_new], ignore_index=True)

    combined["timestamp"] = pd.to_datetime(combined["timestamp"], utc=True)
    combined = combined.sort_values("timestamp").drop_duplicates("timestamp")
    safe_save_history(coin, combined)

    hourly = combined.set_index("timestamp")[["open", "high", "low", "close", "volume"]]
    df_4h = hourly.resample("4h").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    ).dropna()
    df_daily = hourly.resample("1D").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    ).dropna()
    print(f"✓ {coin}: {len(hourly)} hourly bars | 4H {len(df_4h)} | Daily {len(df_daily)}")
    return hourly, df_4h, df_daily


def fetch_coinbase_live_price(coin: str, tsym: str = "USD") -> Optional[float]:
    """Last trade price from Coinbase's public ticker (no API key)."""
    try:
        r = requests.get(
            COINBASE_TICKER_URL.format(product_id=f"{coin.upper()}-{tsym.upper()}"),
            headers={"User-Agent": "CryptoIntelBot/2.0 (Coinbase)"},
            timeout=10,
        )
        if r.status_code == 404:
            return None
        r.raise_for_status()
        price = float(r.json().get("price"))
        if not np.isfinite(price) or price <= 0:
            raise ValueError(f"Invalid price {price}")
        return price
    except Exception as e:
        print(f"⚠️  {coin}: Coinbase live {tsym} fetch failed → {e}")
        return None


def fetch_live_price(coin: str, tsym: str = "USD") -> Optional[float]:
    if tsym.upper() == "USD":
        price = fetch_coinbase_live_price(coin, "USD")
        if price is not None:
            return price
    try:
        r = _cc_get(CRYPTOCOMPARE_PRICE, {"fsym": coin, "tsyms": tsym})
        payload = r.json()
        if isinstance(payload, dict) and payload.get("Response") == "Error":
            raise ValueError(payload.get("Message", "CryptoCompare error"))
        value = payload.get(tsym)
        if value is None:
            raise ValueError(f"No {tsym} price returned")
        price = float(value)
        if not np.isfinite(price) or price <= 0:
            raise ValueError(f"Invalid {tsym} price {value}")
        return price
    except Exception as e:
        print(f"⚠️  {coin}: live {tsym} fetch failed → {e}")
        return None


def _last_close(df: Optional[pd.DataFrame]) -> Optional[float]:
    if df is None or df.empty or "close" not in df.columns:
        return None
    try:
        val = float(df["close"].iloc[-1])
    except Exception:
        return None
    if not np.isfinite(val) or val <= 0:
        return None
    return val


def resolve_spot_price(
    coin: str,
    hourly: Optional[pd.DataFrame],
    df_4h: Optional[pd.DataFrame] = None,
    minute_df: Optional[pd.DataFrame] = None,
) -> Tuple[float, str]:
    """Spot for Discord/X: live USD, else last 1H/1m close. 4H is last resort."""
    hourly_close = _last_close(hourly)
    minute_close = _last_close(minute_df)

    live = fetch_live_price(coin, "USD")
    if live is None:
        live = fetch_live_price(coin, "USDT")
        live_label = "live USDT"
    else:
        live_label = "live USD"

    ref = minute_close or hourly_close
    if live is not None and ref is not None:
        if abs(live / ref - 1.0) > LIVE_VS_HOURLY_MAX_DIVERGENCE:
            src = "1m close" if minute_close is not None else "1H close"
            print(f"⚠️  {coin}: {live_label} {live:.6f} vs {src} {ref:.6f} (>4%) — using {src}")
            return ref, src
        print(f"✓ {coin}: {live_label} {live:.6f} (ref {ref:.6f})")
        return live, live_label

    if live is not None:
        print(f"✓ {coin}: {live_label} {live:.6f} (no candle ref)")
        return live, live_label

    if minute_close is not None:
        print(f"⚠️  {coin}: live unavailable — using 1m close {minute_close:.6f}")
        return minute_close, "1m close"

    if hourly_close is not None:
        print(f"⚠️  {coin}: live unavailable — using 1H close {hourly_close:.6f}")
        return hourly_close, "1H close"

    four_close = _last_close(df_4h)
    if four_close is not None:
        print(f"⚠️  {coin}: live/1H unavailable — using 4H close {four_close:.6f}")
        return four_close, "4H close"

    raise ValueError(f"{coin}: no price source available")


def calc_change_24h(price: float, hourly: Optional[pd.DataFrame]) -> float:
    if hourly is None or len(hourly) < 25:
        return 0.0
    try:
        base = float(hourly["close"].iloc[-25])
    except Exception:
        return 0.0
    if not np.isfinite(base) or base <= 0 or not np.isfinite(price) or price <= 0:
        return 0.0
    return (price / base - 1.0) * 100.0


def fetch_histominute(coin: str, aggregate: int, limit: int, tsym: str = "USD") -> Optional[pd.DataFrame]:
    # Coinbase first (no key needed); CryptoCompare only as backup.
    df_cb = fetch_coinbase_candles(coin, aggregate, tsym="USD")
    if df_cb is not None and not df_cb.empty:
        out = df_cb.tail(int(limit)) if limit else df_cb
        print(f"✓ {coin}: histominute agg={aggregate} → Coinbase ({len(out)} bars)")
        return out
    print(f"⚠️  {coin}: Coinbase agg={aggregate} unavailable — trying CryptoCompare")

    last_err: Optional[Exception] = None
    quotes = list(dict.fromkeys([tsym, "USD", "USDT"]))
    for quote in quotes:
        try:
            r = _cc_get(
                CRYPTOCOMPARE_HISTOMINUTE,
                {"fsym": coin, "tsym": quote, "limit": int(limit), "aggregate": int(aggregate)},
            )
            data_points = _cc_points(r)
            df = _cc_to_ohlcv_df(data_points)
            if not df.empty:
                print(f"✓ {coin}: histominute agg={aggregate} → CryptoCompare {quote} ({len(df)} bars)")
                return df.set_index("timestamp")[["open", "high", "low", "close", "volume"]]
            raise ValueError("Empty histominute data")
        except Exception as e:
            last_err = e
            print(f"⚠️  {coin}: histominute agg={aggregate} tsym={quote} failed → {e}")

    print(f"⚠️  {coin}: histominute agg={aggregate} unavailable ({last_err})")
    return None


NEWS_RSS_FEEDS = [
    ("CoinDesk",         "https://www.coindesk.com/arc/outboundfeeds/rss/",  "coindesk.com"),
    ("CoinTelegraph",    "https://cointelegraph.com/rss",                     "cointelegraph.com"),
    ("Decrypt",          "https://decrypt.co/feed",                           "decrypt.co"),
    ("Bitcoin Magazine", "https://bitcoinmagazine.com/feed",                  "bitcoinmagazine.com"),
    ("BeInCrypto",       "https://beincrypto.com/feed/",                      "beincrypto.com"),
    ("CryptoSlate",      "https://cryptoslate.com/feed/",                     "cryptoslate.com"),
    ("CryptoNews",       "https://cryptonews.com/news/feed/",                 "cryptonews.com"),
    ("AMBCrypto",        "https://ambcrypto.com/feed/",                       "ambcrypto.com"),
    ("U.Today",          "https://u.today/rss",                               "u.today"),
    ("The Block",        "https://www.theblock.co/rss.xml",                   "theblock.co"),
]

COIN_KEYWORDS: Dict[str, List[str]] = {
    "XRP":  ["xrp", "ripple"],
    "BTC":  ["bitcoin", "btc"],
    "ETH":  ["ethereum", "eth"],
    "ADA":  ["cardano", "ada"],
    "SOL":  ["solana", "sol"],
    "HBAR": ["hedera", "hbar", "hashgraph"],
    "ZEC":  ["zcash", "zec"],
}


def _parse_rss(xml_text: str, source_name: str, source_domain: str) -> List[dict]:
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime

    articles = []
    try:
        root = ET.fromstring(xml_text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}

        items = root.findall(".//item")
        if not items:
            items = root.findall(".//atom:entry", ns)

        def _get_text(el_or_none) -> str:
            if el_or_none is None:
                return ""
            return (el_or_none.text or "").strip()

        def _find(item, rss_tag: str, atom_tag: str = "") -> str:
            el = item.find(rss_tag)
            if el is not None:
                return _get_text(el)
            if atom_tag:
                el = item.find(f"atom:{atom_tag}", ns)
                if el is not None:
                    return _get_text(el)
            return ""

        for item in items:
            title = _find(item, "title")
            url   = _find(item, "link")

            if not url:
                link_el = item.find("atom:link", ns)
                if link_el is not None:
                    url = link_el.attrib.get("href", "")

            if not url:
                link_el = item.find("link")
                if link_el is not None and link_el.tail:
                    url = link_el.tail.strip()

            pub_raw = _find(item, "pubDate") or _find(item, "published", "published") or _find(item, "updated", "updated")

            try:
                pub_ts = int(parsedate_to_datetime(pub_raw).timestamp())
            except Exception:
                try:
                    pub_ts = int(datetime.fromisoformat(pub_raw.replace("Z", "+00:00")).timestamp())
                except Exception:
                    pub_ts = 0

            description = _find(item, "description") or _find(item, "summary", "summary") or ""
            description = re.sub(r"<[^>]+>", "", description)[:300].strip()

            if title and url:
                articles.append({
                    "url":          url,
                    "title":        title,
                    "body":         description,
                    "published_on": pub_ts,
                    "source_info":  {"name": source_name},
                    "imageurl":     "",
                    "_domain":      source_domain,
                })
    except Exception as e:
        print(f"⚠️  RSS parse error ({source_name}): {e}")
    return articles


def _coin_match(article: dict, coins: List[str]) -> str:
    text = (article.get("title", "") + " " + article.get("body", "")).lower()
    for coin in coins:
        for kw in COIN_KEYWORDS.get(coin, [coin.lower()]):
            if re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text):
                return coin
    return "GENERAL"


def fetch_news(coins: List[str]) -> List[dict]:
    allowlist    = {d.lower() for d in config.get("news_allowlist_domains", [])}
    max_per_coin = int(config.get("news_max_per_coin", 5))
    global_cap   = int(config.get("news_global_cap", 45))

    seen_urls: set = set()
    collected: List[dict] = []
    coin_counts: Dict[str, int] = {c: 0 for c in coins}
    coin_counts["GENERAL"] = 0

    headers = {"User-Agent": "CryptoIntelBot/2.0 (RSS reader)"}

    for source_name, feed_url, domain in NEWS_RSS_FEEDS:
        if len(collected) >= global_cap:
            break
        if allowlist and domain not in allowlist:
            continue
        try:
            r = requests.get(feed_url, headers=headers, timeout=12)
            if r.status_code != 200:
                print(f"  [news] {source_name}: HTTP {r.status_code}")
                continue
            articles = _parse_rss(r.text, source_name, domain)
            added = 0
            for art in articles:
                if len(collected) >= global_cap:
                    break
                url = art.get("url", "")
                if not url or url in seen_urls or _news_already_posted(url):
                    seen_urls.add(url)
                    continue
                coin_tag = _coin_match(art, coins)
                cap = max_per_coin if coin_tag != "GENERAL" else global_cap
                if coin_counts.get(coin_tag, 0) >= cap:
                    continue
                seen_urls.add(url)
                art["_matched_coin"] = coin_tag
                collected.append(art)
                coin_counts[coin_tag] = coin_counts.get(coin_tag, 0) + 1
                added += 1
            print(f"  [news] {source_name}: {len(articles)} items → {added} new")
        except Exception as e:
            print(f"⚠️  RSS fetch {source_name}: {e}")

    print(f"  [news] {len(collected)} articles collected (allowlist={'active' if allowlist else 'disabled'})")
    collected.sort(key=lambda a: a.get("published_on", 0), reverse=True)
    return collected[:global_cap]


def _extract_domain(url: str) -> str:
    try:
        from urllib.parse import urlparse
        host = urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _news_already_posted(url: str) -> bool:
    posted = state.get("news_posted", {})
    return url in posted


def _mark_news_posted(url: str) -> None:
    _ensure(state, "news_posted", default={})
    state["news_posted"][url] = now_est.isoformat()
    posted = state["news_posted"]
    if len(posted) > 500:
        oldest_keys = sorted(posted, key=lambda k: str(posted[k]))[:len(posted) - 500]
        for k in oldest_keys:
            del posted[k]


def post_news_to_discord(articles: List[dict]) -> int:
    webhook_url = os.getenv("DISCORD_WEBHOOK_NEWS")
    if not webhook_url:
        print("⚠️  DISCORD_WEBHOOK_NEWS not set — skipping news post")
        return 0

    posted_count = 0
    for art in articles:
        url = art.get("url", "")
        if not url or _news_already_posted(url):
            continue

        title      = art.get("title", "No title")[:256]
        body       = art.get("body", "")[:300].strip()
        source     = art.get("source_info", {}).get("name", _extract_domain(url))
        pub_ts     = art.get("published_on", 0)
        coin_tag   = art.get("_matched_coin", "CRYPTO")
        img_url    = art.get("imageurl", "")

        color = COINS.get(coin_tag, {}).get("color", 0x7289DA)
        pub_dt = datetime.fromtimestamp(pub_ts, tz=timezone.utc) if pub_ts else now_est

        webhook = DiscordWebhook(url=webhook_url, rate_limit_retry=True)
        embed   = DiscordEmbed(
            title       = title,
            description = f"{body}{'...' if len(art.get('body','')) > 300 else ''}\n\n[Read more]({url})",
            color       = color,
            url         = url,
        )
        embed.set_author(name=f"📰 {source}  •  {coin_tag}")
        if img_url:
            embed.set_image(url=img_url)
        embed.set_footer(text=f"Crypto Intel News  •  {pub_dt.strftime('%b %d, %Y %I:%M %p UTC')}")
        embed.set_timestamp()
        webhook.add_embed(embed)

        try:
            resp = webhook.execute()
            ok   = hasattr(resp, "status_code") and 200 <= resp.status_code < 300
            if ok:
                _mark_news_posted(url)
                posted_count += 1
            else:
                status = getattr(resp, "status_code", "?")
                print(f"⚠️  News Discord post failed (HTTP {status}): {title[:60]}")
        except Exception as e:
            print(f"⚠️  News Discord post exception: {e}")

    print(f"✓ News: posted {posted_count} new articles to Discord")
    return posted_count


def market_structure(df: pd.DataFrame, timeframe: str) -> str:
    try:
        if df is None or len(df) < 50:
            return "No Data"
        window    = 10 if timeframe == "Daily" else 15
        high_roll = df["high"].rolling(2 * window + 1, center=True).max()
        low_roll  = df["low"].rolling(2 * window + 1, center=True).min()
        highs     = df["high"][df["high"] == high_roll].dropna().tail(4)
        lows      = df["low"][df["low"] == low_roll].dropna().tail(4)
        if len(highs) < 3 or len(lows) < 3:
            return "Ranging/Choppy — No clear trend, price is sideways"
        h1, h2, h3 = highs.iloc[-1], highs.iloc[-2], highs.iloc[-3]
        l1, l2, l3 = lows.iloc[-1], lows.iloc[-2], lows.iloc[-3]
        if h1 > h2 > h3 and l1 > l2 > l3:
            return "Bullish (HH+HL) — Uptrend"
        if h1 < h2 < h3 and l1 < l2 < l3:
            return "Bearish (LH+LL) — Downtrend"
        # Three-in-a-row pivots are rare on the daily chart: one old swing can keep a
        # 60% slide labelled "sideways". Also call a trend when the last two swings
        # agree AND price sits on the same side of both 50/200 EMAs with the 50 sloping
        # that way and the 50/200 stacked in order.
        # Daily only: on 4H, price crosses its 50 EMA too often and the label would flip.
        ema_trend = _ema_trend(df) if timeframe == "Daily" else "FLAT"
        if ema_trend == "DOWN" and h1 < h2 and l1 < l2:
            return "Bearish (LH+LL, below falling 50/200 EMA) — Downtrend"
        if ema_trend == "UP" and h1 > h2 and l1 > l2:
            return "Bullish (HH+HL, above rising 50/200 EMA) — Uptrend"
        return "Ranging/Choppy — Sideways"
    except Exception:
        return "Unavailable"


def _ema_trend(df: pd.DataFrame, slope_bars: int = 10) -> str:
    """UP / DOWN when close, EMA50 and EMA200 are stacked and EMA50 slopes that way; else FLAT."""
    try:
        close = df["close"].astype(float)
        if len(close) < 200:
            return "FLAT"
        e50 = close.ewm(span=50, adjust=False).mean()
        e200 = close.ewm(span=200, adjust=False).mean()
        last, fast, slow = float(close.iloc[-1]), float(e50.iloc[-1]), float(e200.iloc[-1])
        fast_before = float(e50.iloc[-1 - slope_bars])
        if last < fast < slow and fast < fast_before:
            return "DOWN"
        if last > fast > slow and fast > fast_before:
            return "UP"
        return "FLAT"
    except Exception:
        return "FLAT"


def _fmt_px(price: float) -> str:
    p = float(price)
    if p >= 1000:
        return f"${p:,.0f}"
    if p >= 100:
        return f"${p:,.2f}"
    if p >= 1:
        return f"${p:,.4f}"
    return f"${p:,.6f}"


def _pct_from(price: float, level: float) -> str:
    if not level or level == 0 or not np.isfinite(level):
        return "n/a"
    diff = (price - level) / level * 100.0
    return f"{diff:+.2f}%"


def _last_swings(df: Optional[pd.DataFrame], timeframe: str) -> Tuple[Optional[float], Optional[float]]:
    if df is None or len(df) < 30:
        return None, None
    window = 10 if timeframe == "Daily" else 15
    try:
        high_roll = df["high"].rolling(2 * window + 1, center=True).max()
        low_roll  = df["low"].rolling(2 * window + 1, center=True).min()
        highs = df["high"][df["high"] == high_roll].dropna()
        lows  = df["low"][df["low"] == low_roll].dropna()
        sh = float(highs.iloc[-1]) if len(highs) else None
        sl = float(lows.iloc[-1]) if len(lows) else None
        if sh is not None and sl is not None and sl > sh:
            sh, sl = max(sh, sl), min(sh, sl)
        return sh, sl
    except Exception:
        return None, None


def _recent_daily_range(
    df_daily: Optional[pd.DataFrame], lookback: int = 20
) -> Tuple[Optional[float], Optional[float]]:
    """Return the high/low over the latest daily bars, independent of older swing pivots."""
    if df_daily is None or df_daily.empty or not {"high", "low"}.issubset(df_daily.columns):
        return None, None
    try:
        recent = df_daily.tail(max(1, int(lookback)))
        highs = pd.to_numeric(recent["high"], errors="coerce").dropna()
        lows = pd.to_numeric(recent["low"], errors="coerce").dropna()
        if highs.empty or lows.empty:
            return None, None
        high, low = float(highs.max()), float(lows.min())
        return (high, low) if high > low else (None, None)
    except Exception:
        return None, None


def _range_width_pct(high: float, low: float) -> float:
    """Range width as a percentage of the range midpoint."""
    if not np.isfinite(high) or not np.isfinite(low) or high <= low:
        return 0.0
    midpoint = (high + low) / 2.0
    return ((high - low) / midpoint) * 100.0 if midpoint > 0 else 0.0


def _structural_validation_lines(
    daily_struct: str,
    daily_high: Optional[float],
    daily_low: Optional[float],
) -> List[str]:
    """Describe trend invalidation or range breaks using confirmed Daily pivots."""
    if daily_high is None or daily_low is None or daily_high <= daily_low:
        return []
    if "Bullish" in (daily_struct or ""):
        return [
            f"Bullish Daily structure invalidates on a 4H close below Daily swing low {_fmt_px(daily_low)}"
        ]
    if "Bearish" in (daily_struct or ""):
        return [
            f"Bearish Daily structure invalidates on a 4H close above Daily swing high {_fmt_px(daily_high)}"
        ]
    return [
        f"Daily swing-structure boundary: 4H close below Daily swing low {_fmt_px(daily_low)} "
        f"breaks lower / above Daily swing high {_fmt_px(daily_high)} breaks higher"
    ]


def _structure_direction(label: str) -> str:
    if "Bullish" in (label or ""): return "BULLISH"
    if "Bearish" in (label or ""): return "BEARISH"
    if "Ranging" in (label or "") or "Choppy" in (label or ""): return "RANGE"
    return "UNKNOWN"


# Two feeds can print the same swing pivot a few hundredths of a cent apart
# (CryptoCompare $0.9141 vs Coinbase $0.9139). Treat levels this close as the
# same boundary so a data-source switch can't re-record an old break.
SAME_LEVEL_TOLERANCE = 0.002  # 0.2% of price

# How far back a run looks for 4H closes it didn't see (missed/late runs).
MAX_CATCH_UP_CANDLES = 42  # 7 days of 4H candles


def _same_level(a: Any, b: Any, tolerance: float = SAME_LEVEL_TOLERANCE) -> bool:
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return False
    if not (np.isfinite(a) and np.isfinite(b)):
        return False
    return abs(a - b) <= max(1e-10, tolerance * max(abs(a), abs(b)))


def _frame_close_stamp(
    df: Optional[pd.DataFrame], interval_minutes: int,
) -> Tuple[Optional[float], str]:
    """Return the close and its confirmation time (index timestamps are candle opens)."""
    if df is None or df.empty or "close" not in df.columns:
        return None, "unavailable"
    try:
        close = float(df["close"].iloc[-1])
        if not isinstance(df.index, pd.DatetimeIndex):
            return close, "time unavailable"
        close_time = pd.Timestamp(df.index[-1]) + pd.Timedelta(minutes=interval_minutes)
        stamp = close_time.strftime("%Y-%m-%d %H:%M UTC")
        return close, stamp
    except Exception:
        return None, "unavailable"


def _format_candle_confirmation(
    stamp: str, interval_minutes: int, timestamp_is_close: bool = True,
) -> str:
    """Label candle-open and confirmation-close times, including legacy open-time records."""
    try:
        recorded_time = pd.to_datetime(stamp, utc=True)
        close_time = (
            recorded_time if timestamp_is_close
            else recorded_time + pd.Timedelta(minutes=interval_minutes)
        )
        open_time = close_time - pd.Timedelta(minutes=interval_minutes)
        close_local = close_time.tz_convert("America/New_York")
        open_local = open_time.tz_convert("America/New_York")
        return (
            f"confirmation close {close_local.strftime('%Y-%m-%d %H:%M %Z')} "
            f"(candle opened {open_local.strftime('%Y-%m-%d %H:%M %Z')})"
        )
    except Exception:
        return f"confirmation close {stamp}"



def validate_4h_candle_integrity(
    hourly: Optional[pd.DataFrame],
    df_4h: Optional[pd.DataFrame],
    max_move_pct: float = 4.0,
    volume_ratio: Optional[float] = None,
) -> Dict[str, Any]:
    """Validate the latest completed 4H bar against its four 1H source bars."""
    result: Dict[str, Any] = {
        "status": "NO DATA",
        "note": "4H candle integrity unavailable (insufficient hourly history)",
        "move_pct": None,
    }
    required = {"open", "high", "low", "close", "volume"}
    if (hourly is None or hourly.empty or df_4h is None or df_4h.empty
            or not required.issubset(hourly.columns)
            or not required.issubset(df_4h.columns)
            or not isinstance(hourly.index, pd.DatetimeIndex)
            or not isinstance(df_4h.index, pd.DatetimeIndex)):
        return result
    try:
        hourly = hourly.copy()
        hourly.index = pd.to_datetime(hourly.index, utc=True)
        four_hour = df_4h.copy()
        four_hour.index = pd.to_datetime(four_hour.index, utc=True)
        now = pd.Timestamp.now(tz="UTC")
        completed = four_hour.loc[four_hour.index + pd.Timedelta(hours=4) <= now]
        if len(completed) < 2:
            return result
        stamp = completed.index[-1]
        candle = completed.iloc[-1]
        previous = completed.iloc[-2]
        source = hourly.loc[(hourly.index >= stamp) & (hourly.index < stamp + pd.Timedelta(hours=4))]
        expected = pd.date_range(stamp, periods=4, freq="1h")
        if len(source) != 4 or not source.index.equals(expected):
            result.update(status="UNVERIFIED", note=f"4H source coverage incomplete ({len(source)}/4 hourly candles); verify feed before relying on the break")
            return result
        values = source[["open", "high", "low", "close", "volume"]].apply(pd.to_numeric, errors="coerce")
        if (not np.isfinite(values.to_numpy()).all()
                or (values[["open", "high", "low", "close"]] <= 0).any().any()
                or (values["volume"] < 0).any()
                or (values["high"] < values[["open", "close", "low"]].max(axis=1)).any()
                or (values["low"] > values[["open", "close", "high"]].min(axis=1)).any()):
            result.update(status="UNVERIFIED", note="4H source candles contain invalid OHLCV values; verify feed before relying on the break")
            return result
        aggregate = {
            "open": float(values["open"].iloc[0]),
            "high": float(values["high"].max()),
            "low": float(values["low"].min()),
            "close": float(values["close"].iloc[-1]),
            "volume": float(values["volume"].sum()),
        }
        for field, expected_value in aggregate.items():
            actual = float(candle[field])
            tolerance = max(1e-8, abs(expected_value) * 1e-5)
            if not np.isfinite(actual) or abs(actual - expected_value) > tolerance:
                result.update(status="UNVERIFIED", note=f"4H {field} does not match its four 1H source candles; verify feed before relying on the break")
                return result
        prior_close, current_close = float(previous["close"]), float(candle["close"])
        if prior_close <= 0 or current_close <= 0:
            result.update(status="UNVERIFIED", note="4H close is invalid; verify feed before relying on the break")
            return result
        move_pct = (current_close - prior_close) / prior_close * 100.0
        result["move_pct"] = round(move_pct, 2)
        if abs(move_pct) >= float(max_move_pct):
            low_volume_note = (
                f"; reported 4H volume is only {volume_ratio:.2f}x average"
                if volume_ratio is not None and np.isfinite(volume_ratio) and volume_ratio < 0.25
                else ""
            )
            result.update(status="FLAG", note=f"unusually large 4H close-to-close move ({move_pct:+.2f}%){low_volume_note}; check source data before treating the break as fully verified")
        else:
            result.update(status="OK", note=f"4H OHLCV matches four hourly candles; close-to-close move {move_pct:+.2f}%")
        return result
    except Exception as exc:
        return {"status": "UNVERIFIED", "note": f"4H integrity check failed ({type(exc).__name__}); verify feed before relying on the break", "move_pct": None}

def build_invalidation_status(state_data, df_daily, df_4h, hourly, df_15m, df_5m,
                              daily_struct, h4_struct, bias_1h, bias_15m, bias_5m,
                              data_integrity: Optional[Dict[str, Any]] = None) -> str:
    """Track confirmed boundary breaks and EMA shifts without promoting missing data."""
    history = state_data.setdefault("invalidation_history", {})
    if not isinstance(history, dict):
        history = {}
        state_data["invalidation_history"] = history
    integrity = data_integrity if isinstance(data_integrity, dict) else {}
    integrity_status = str(integrity.get("status", "NO DATA")).upper()

    def close_and_stamp(frame, interval_minutes):
        # Do not promote a Daily/4H break from a candle whose source data
        # failed validation. Preserve the previous structural event instead.
        if interval_minutes == 240 and integrity_status == "UNVERIFIED":
            return None, None
        # Exchange candle timestamps mark candle opens. Exclude the currently
        # forming candle so only a completed close can confirm a boundary break.
        if frame is None or frame.empty or not isinstance(frame.index, pd.DatetimeIndex):
            return None, None
        try:
            utc_index = pd.to_datetime(frame.index, utc=True)
            closed_mask = utc_index + pd.to_timedelta(interval_minutes, unit="m") <= pd.Timestamp.now(tz="UTC")
            completed = frame.loc[closed_mask]
            if completed.empty:
                return None, None
            close, stamp = _frame_close_stamp(completed, interval_minutes)
        except Exception:
            return None, None
        if close is None or not np.isfinite(close) or close <= 0 or stamp == "unavailable":
            return None, None
        return float(close), stamp

    def catch_up_closes(frame, last_checked):
        """Completed 4H closes after the previous run's last checked candle,
        oldest first, excluding the latest (close_and_stamp handles that one).

        A run only ever sees its latest completed candle, so without this a
        missed or late run would date a break to whichever candle the next run
        happened to see. Candles whose four hourly source bars don't verify are
        skipped, the same rule the latest candle follows."""
        if (frame is None or frame.empty or not isinstance(frame.index, pd.DatetimeIndex)
                or not isinstance(last_checked, str)):
            return []
        try:
            last_dt = pd.to_datetime(last_checked.replace(" UTC", ""), utc=True)
        except (ValueError, TypeError):
            return []
        if pd.isna(last_dt):
            return []
        try:
            utc_index = pd.to_datetime(frame.index, utc=True)
            close_times = utc_index + pd.Timedelta(minutes=240)
            mask = (close_times > last_dt) & (close_times <= pd.Timestamp.now(tz="UTC"))
            positions = [i for i, keep in enumerate(mask) if keep][:-1][-MAX_CATCH_UP_CANDLES:]
        except Exception:
            return []
        found = []
        for pos in positions:
            try:
                check = validate_4h_candle_integrity(hourly, frame.iloc[: pos + 1])
                if str(check.get("status", "")).upper() == "UNVERIFIED":
                    continue
                close = float(frame["close"].iloc[pos])
                if not np.isfinite(close) or close <= 0:
                    continue
                stamp = close_times[pos].strftime("%Y-%m-%d %H:%M UTC")
                found.append((close, stamp))
            except Exception:
                continue
        return found

    def update_structure(name, pivot_frame, confirmation_frame, label, confirm_rule):
        direction = _structure_direction(label)
        close, stamp = close_and_stamp(confirmation_frame, 240)
        if direction == "UNKNOWN" or close is None:
            prior = history.get(name, {})
            prior = prior if isinstance(prior, dict) else {}
            history[name] = prior
            return f"{name}: status unavailable (insufficient confirmed data); previous history preserved"

        high, low = _last_swings(pivot_frame, name)
        prior = history.get(name, {})
        if not isinstance(prior, dict):
            prior = {}

        old_direction = prior.get("direction", "UNKNOWN")
        old_boundary = prior.get("active_boundary")
        last_event = prior.get("last_invalidation")
        last_range_break = prior.get("last_range_break")
        last_change = prior.get("last_structure_change")
        already_checked = prior.get("last_checked_candle") == stamp
        old_range_low = prior.get("active_range_low")
        old_range_high = prior.get("active_range_high")
        # Every completed close since the last run, oldest first, so a break is
        # dated to the candle that actually confirmed it.
        candidates = (catch_up_closes(confirmation_frame, prior.get("last_checked_candle"))
                      + [(close, stamp)])

        # Test the preceding run's confirmed boundaries, never a pivot first
        # discovered on this same candle. RANGE breaks are tracked separately
        # from directional trend invalidations.
        breached = False
        breach_close, breach_stamp = close, stamp
        same_boundary_already_recorded = (
            isinstance(last_event, dict)
            and last_event.get("from") == old_direction
            and isinstance(old_boundary, (int, float))
            and isinstance(last_event.get("boundary"), (int, float))
            and _same_level(last_event["boundary"], old_boundary)
        )
        if (not already_checked and not same_boundary_already_recorded
                and old_direction in ("BULLISH", "BEARISH")
                and isinstance(old_boundary, (int, float))):
            for c_close, c_stamp in candidates:
                if (c_close < float(old_boundary) if old_direction == "BULLISH"
                        else c_close > float(old_boundary)):
                    breached, breach_close, breach_stamp = True, c_close, c_stamp
                    break

        if breached:
            last_event = {
                "from": old_direction,
                "to": direction,
                "boundary": float(old_boundary),
                "close": breach_close,
                "at": breach_stamp,
                "timestamp_basis": "close",
                "confirmation": confirm_rule,
            }
        elif old_direction not in ("UNKNOWN", direction) and not already_checked:
            last_change = {
                "from": old_direction, "to": direction, "at": stamp,
                "timestamp_basis": "close",
                "close": close, "note": "label transition; prior boundary not breached",
            }

        range_break = None
        same_range_break_already_recorded = (
            isinstance(last_range_break, dict)
            and isinstance(last_range_break.get("boundary"), (int, float))
            and isinstance(old_range_low, (int, float))
            and isinstance(old_range_high, (int, float))
            and (
                (last_range_break.get("direction") == "DOWNSIDE"
                 and _same_level(last_range_break["boundary"], old_range_low))
                or
                (last_range_break.get("direction") == "UPSIDE"
                 and _same_level(last_range_break["boundary"], old_range_high))
            )
        )
        # Track the confirmed swing range independently for Daily and 4H.
        # On first use (including migration from older state files), seed the
        # prior boundary from the latest confirmed pivots so an already-broken
        # level is not silently treated as an intact range.
        if name in ("Daily", "4H") and old_direction == "RANGE":
            range_low = old_range_low if isinstance(old_range_low, (int, float)) else low
            range_high = old_range_high if isinstance(old_range_high, (int, float)) else high
            if (not already_checked and not same_range_break_already_recorded
                    and isinstance(range_low, (int, float))
                    and isinstance(range_high, (int, float))):
                for c_close, c_stamp in candidates:
                    if c_close < float(range_low):
                        range_break = {
                            "direction": "DOWNSIDE", "boundary": float(range_low),
                            "close": c_close, "at": c_stamp, "timestamp_basis": "close",
                            "confirmation": confirm_rule,
                        }
                    elif c_close > float(range_high):
                        range_break = {
                            "direction": "UPSIDE", "boundary": float(range_high),
                            "close": c_close, "at": c_stamp, "timestamp_basis": "close",
                            "confirmation": confirm_rule,
                        }
                    if range_break is not None:
                        break
        if range_break is not None:
            last_range_break = range_break

        if direction == "BULLISH":
            boundary_value = low
            boundary_text = (f"active invalidation: {confirm_rule} below {_fmt_px(low)}"
                             if low is not None else "active invalidation boundary unavailable (no confirmed swing low)")
        elif direction == "BEARISH":
            boundary_value = high
            boundary_text = (f"active invalidation: {confirm_rule} above {_fmt_px(high)}"
                             if high is not None else "active invalidation boundary unavailable (no confirmed swing high)")
        elif direction == "RANGE":
            boundary_value = None
            boundary_text = (f"confirmed {name} swing-pivot break boundaries: {confirm_rule} below {_fmt_px(low)} / above {_fmt_px(high)}"
                             if high is not None and low is not None else
                             f"confirmed {name} swing-pivot break boundaries unavailable (insufficient pivots)")
        else:
            boundary_value = None
            boundary_text = "active boundary unavailable"

        # Keep the last directional boundary while ranging/unknown so the
        # historical invalidation record remains auditable.
        if boundary_value is None and direction == "RANGE":
            stored_boundary = old_boundary
        else:
            stored_boundary = boundary_value

        history_entry = {
            "direction": direction,
            "active_boundary": stored_boundary,
            "last_invalidation": last_event,
            "last_structure_change": last_change,
            "last_checked_candle": stamp,
        }
        if name in ("Daily", "4H"):
            # Keep each timeframe's prior confirmed range while testing its
            # next completed candle, then roll forward to confirmed pivots.
            history_entry["active_range_low"] = low if low is not None else old_range_low
            history_entry["active_range_high"] = high if high is not None else old_range_high
            history_entry["last_range_break"] = last_range_break
        history[name] = history_entry

        if last_event:
            last_text = (
                f"last confirmed invalidation: {last_event['from']} boundary "
                f"{_fmt_px(last_event['boundary'])} broken {last_event['confirmation']} "
                f"{_format_candle_confirmation(last_event['at'], 240, last_event.get('timestamp_basis') == 'close')} "
                f"(close {_fmt_px(last_event['close'])})"
            )
        else:
            last_text = "last confirmed invalidation: none recorded"
        if last_change and (not last_event or last_change.get("at", "") > last_event.get("at", "")):
            last_text += (
                f"; last label transition: {last_change['from']} → {last_change['to']} "
                f"{_format_candle_confirmation(last_change['at'], 240, last_change.get('timestamp_basis') == 'close')} (boundary not breached)"
            )
        if name in ("Daily", "4H") and (direction == "RANGE" or last_range_break):
            if last_range_break:
                range_text = (
                    f"last close-confirmed swing-range break: {last_range_break['direction']} "
                    f"{_format_candle_confirmation(last_range_break['at'], 240, last_range_break.get('timestamp_basis') == 'close')} "
                    f"(broken boundary {_fmt_px(last_range_break['boundary'])}; "
                    f"{last_range_break['confirmation']} {_fmt_px(last_range_break['close'])})"
                )
                if _inside_post_break_range(last_range_break, close, low, high):
                    range_text = (
                        f"POST-BREAK RANGE — price inside a newer {name} range {_fmt_px(low)}–{_fmt_px(high)} "
                        f"that formed after the {last_range_break['direction'].lower()} break; " + range_text
                    )
                elif last_range_break["direction"] == "DOWNSIDE" and close < float(last_range_break["boundary"]):
                    range_text = "ACTIVE DOWNSIDE BREAK — " + range_text + "; price remains below broken boundary"
                elif last_range_break["direction"] == "UPSIDE" and close > float(last_range_break["boundary"]):
                    range_text = "ACTIVE UPSIDE BREAK — " + range_text + "; price remains above broken boundary"
                else:
                    range_text += "; boundary has since been reclaimed"
            else:
                range_text = "no confirmed swing-range break recorded"
            if direction == "RANGE":
                return f"{name} pivot pattern: RANGE/CHOPPY; directional break status: {range_text}; {boundary_text}"
            return f"{name} {direction}: {range_text}; {boundary_text}"
        return f"{name} {direction}: {last_text}; {boundary_text}"

    lines = [
        update_structure("Daily", df_daily, df_4h, daily_struct, "4H candle close"),
        update_structure("4H", df_4h, df_4h, h4_struct, "4H candle close"),
    ]
    if integrity_status in ("FLAG", "UNVERIFIED"):
        note = integrity.get("note", "verification required")
        lines[0] += f"; 4H source integrity {integrity_status}: {note}"
        lines[1] += f"; candle integrity {integrity_status}: {note}"

    for name, frame, bias in (
        ("1H", hourly, bias_1h),
        ("15m", df_15m, bias_15m),
        ("5m", df_5m, bias_5m),
    ):
        interval_minutes = {"1H": 60, "15m": 15, "5m": 5}[name]
        close, stamp = close_and_stamp(frame, interval_minutes)
        raw_bias = str((bias or {}).get("bias", "No Data")).strip().upper()
        direction = _bias_kind(raw_bias)
        if close is None or raw_bias in ("", "NO DATA", "N/A", "UNKNOWN") or direction not in ("BULLISH", "BEARISH", "NEUTRAL"):
            prior = history.get(name, {})
            if not isinstance(prior, dict):
                prior = {}
            history[name] = prior
            lines.append(f"{name}: bias unavailable (missing/invalid candle data); previous history preserved")
            continue

        prior = history.get(name, {})
        if not isinstance(prior, dict):
            prior = {}
        old = prior.get("direction", "UNKNOWN")
        last_shift = prior.get("last_bias_shift")
        if old not in ("UNKNOWN", direction) and prior.get("last_checked_candle") != stamp:
            last_shift = {"from": old, "to": direction, "at": stamp, "timestamp_basis": "close", "close": close}
        history[name] = {
            "direction": direction,
            "last_bias_shift": last_shift,
            "last_checked_candle": stamp,
        }
        last_text = (
            f"last bias shift: {last_shift['from']} → {last_shift['to']} "
            f"{_format_candle_confirmation(last_shift['at'], interval_minutes, last_shift.get('timestamp_basis') == 'close')} "
            f"(confirmation candle close {_fmt_px(last_shift['close'])})"
            if last_shift and isinstance(last_shift.get("close"), (int, float))
            else (
                f"last bias shift: {last_shift['from']} → {last_shift['to']} "
                f"{_format_candle_confirmation(last_shift['at'], interval_minutes, last_shift.get('timestamp_basis') == 'close')}"
                if last_shift else "last bias shift: none recorded"
            )
        )
        lines.append(f"{name} EMA bias {direction}: {last_text}; EMA shift only, not a structural invalidation")

    # Separate each timeframe into its own readable paragraph in the Discord embed.
    return "\n\n".join(lines)

def _weekly_levels(hourly: Optional[pd.DataFrame]) -> Dict[str, Optional[float]]:
    empty = {"week_high": None, "week_low": None, "prev_high": None, "prev_low": None, "prev_close": None}
    if hourly is None or hourly.empty:
        return empty
    try:
        weekly = hourly.resample("1W").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last"}
        ).dropna()
        if weekly.empty:
            return empty
        this = weekly.iloc[-1]
        prev = weekly.iloc[-2] if len(weekly) >= 2 else None
        return {
            "week_high": float(this["high"]),
            "week_low": float(this["low"]),
            "prev_high": float(prev["high"]) if prev is not None else None,
            "prev_low": float(prev["low"]) if prev is not None else None,
            "prev_close": float(prev["close"]) if prev is not None else None,
        }
    except Exception:
        return empty


def _range_location(price: float, high: Optional[float], low: Optional[float]) -> str:
    if high is None or low is None or high <= low:
        return "Location unknown"
    mid = (high + low) / 2.0
    span = high - low
    if price >= high:
        return "Above range high"
    if price <= low:
        return "Below range low"
    if abs(price - mid) <= span * 0.12:
        return "At mid-range"
    if price > mid:
        return "Upper half of range"
    return "Lower half of range"


def _uniq_levels(vals: List[Optional[float]], price: float, side: str) -> List[float]:
    """Return correctly sided, distinct levels: resistance ascending, support descending."""
    cleaned: List[float] = []
    for v in vals:
        if v is None or not np.isfinite(v):
            continue
        # Do not label a below-spot level as resistance or an above-spot level as support.
        if side == "res" and v < price:
            continue
        if side == "sup" and v > price:
            continue
        if any(abs(v - x) / max(x, 1e-9) < 0.004 for x in cleaned):
            continue
        cleaned.append(float(v))
    # The first level drives the "Break above" / "Loss of" guidance below.
    cleaned.sort(reverse=(side == "sup"))
    return cleaned[:2]


def _last_swing_dates(
    df: Optional[pd.DataFrame], timeframe: str
) -> Tuple[Optional[str], Optional[str]]:
    """Return the dates of the latest confirmed swing high and low."""
    if df is None or len(df) < 30 or not isinstance(df.index, pd.DatetimeIndex):
        return None, None
    window = 10 if timeframe == "Daily" else 15
    try:
        high_roll = df["high"].rolling(2 * window + 1, center=True).max()
        low_roll = df["low"].rolling(2 * window + 1, center=True).min()
        highs = df.index[(df["high"] == high_roll).fillna(False)]
        lows = df.index[(df["low"] == low_roll).fillna(False)]
        high_date = pd.Timestamp(highs[-1]).strftime("%Y-%m-%d") if len(highs) else None
        low_date = pd.Timestamp(lows[-1]).strftime("%Y-%m-%d") if len(lows) else None
        return high_date, low_date
    except Exception:
        return None, None


def _pending_daily_swings(
    df_daily: Optional[pd.DataFrame],
    high: Optional[float], high_date: Optional[str],
    low: Optional[float], low_date: Optional[str],
    window: int = 10,
) -> str:
    """A newer Daily extreme beyond the confirmed swing but still inside its
    confirmation window (a Daily pivot needs `window` days on each side). Without this,
    the report keeps quoting an older swing low while price trades well below it."""
    if df_daily is None or len(df_daily) < window + 1 or not isinstance(df_daily.index, pd.DatetimeIndex):
        return ""
    parts = []
    try:
        recent = df_daily.tail(window)  # bars that can't be confirmed pivots yet
        for kind, level, level_date, column, better in (
            ("low", low, low_date, "low", lambda a, b: a < b),
            ("high", high, high_date, "high", lambda a, b: a > b),
        ):
            if level is None or not level_date:
                continue
            after = df_daily[df_daily.index > pd.Timestamp(level_date, tz=df_daily.index.tz)]
            if after.empty:
                continue
            stamp = after[column].idxmin() if kind == "low" else after[column].idxmax()
            value = float(after[column].loc[stamp])
            if not better(value, float(level)) or stamp not in recent.index:
                continue
            confirms = (pd.Timestamp(stamp) + pd.Timedelta(days=window)).strftime("%Y-%m-%d")
            verb = "undercut" if kind == "low" else "exceeded"
            parts.append(
                f"newer {kind} {_fmt_px(value)} ({pd.Timestamp(stamp).strftime('%Y-%m-%d')}), "
                f"confirms after the {confirms} UTC daily close if not {verb}"
            )
    except Exception:
        return ""
    return ("Daily swing pending: " + " / ".join(parts)) if parts else ""


def _format_swing_pair(
    high: Optional[float],
    high_date: Optional[str],
    low: Optional[float],
    low_date: Optional[str],
) -> str:
    """Format swing pivot prices with their dates so the levels are auditable."""
    parts = []
    if high is not None or high_date:
        value = _fmt_px(high) if high is not None else "n/a"
        parts.append(f"high {value} ({high_date or 'date unavailable'})")
    if low is not None or low_date:
        value = _fmt_px(low) if low is not None else "n/a"
        parts.append(f"low {value} ({low_date or 'date unavailable'})")
    return " / ".join(parts)


def build_volume_profile(
    hourly: Optional[pd.DataFrame],
    lookback_days: int = 60,
    n_bins: int = 48,
    va_pct: float = 0.70,
) -> Dict[str, Any]:
    empty = {"ok": False, "poc": None, "vah": None, "val": None, "days": lookback_days}
    if hourly is None or hourly.empty or "volume" not in hourly.columns:
        return empty
    try:
        df = hourly.copy()
        if not isinstance(df.index, pd.DatetimeIndex):
            return empty
        cutoff = df.index.max() - pd.Timedelta(days=int(lookback_days))
        df = df[df.index >= cutoff]
        df = df.dropna(subset=["high", "low", "volume"])
        if len(df) < 48:
            return empty

        px_low = float(df["low"].min())
        px_high = float(df["high"].max())
        if not np.isfinite(px_low) or not np.isfinite(px_high) or px_high <= px_low:
            return empty

        edges = np.linspace(px_low, px_high, int(n_bins) + 1)
        vol = np.zeros(int(n_bins), dtype=float)

        lows = df["low"].to_numpy(dtype=float)
        highs = df["high"].to_numpy(dtype=float)
        vols = df["volume"].to_numpy(dtype=float)
        for lo, hi, v in zip(lows, highs, vols):
            if not np.isfinite(v) or v <= 0 or not np.isfinite(lo) or not np.isfinite(hi):
                continue
            if hi < lo:
                lo, hi = hi, lo
            if hi == lo:
                idx = int(np.clip(np.searchsorted(edges, lo, side="right") - 1, 0, n_bins - 1))
                vol[idx] += v
                continue
            left = int(np.clip(np.searchsorted(edges, lo, side="right") - 1, 0, n_bins - 1))
            right = int(np.clip(np.searchsorted(edges, hi, side="right") - 1, 0, n_bins - 1))
            span = right - left + 1
            vol[left:right + 1] += v / span

        if vol.sum() <= 0:
            return empty

        poc_i = int(np.argmax(vol))
        mids = (edges[:-1] + edges[1:]) / 2.0
        poc = float(mids[poc_i])

        target = float(vol.sum()) * float(va_pct)
        lo_i = hi_i = poc_i
        captured = vol[poc_i]
        while captured < target and (lo_i > 0 or hi_i < len(vol) - 1):
            take_lo = vol[lo_i - 1] if lo_i > 0 else -1.0
            take_hi = vol[hi_i + 1] if hi_i < len(vol) - 1 else -1.0
            if take_hi > take_lo:
                hi_i += 1
                captured += vol[hi_i]
            else:
                lo_i -= 1
                captured += vol[lo_i]

        return {
            "ok": True,
            "poc": poc,
            "val": float(edges[lo_i]),
            "vah": float(edges[hi_i + 1]),
            "days": lookback_days,
            "bars": int(len(df)),
        }
    except Exception:
        return empty


def format_volume_profile(price: float, vp: Dict[str, Any]) -> str:
    if not vp or not vp.get("ok"):
        return "Volume Profile: not enough history"
    poc, val, vah = vp["poc"], vp["val"], vp["vah"]
    if price > vah:
        loc = "above value"
    elif price < val:
        loc = "below value"
    elif abs(price - poc) / poc <= 0.01:
        loc = "at POC"
    else:
        loc = "inside value"
    return (
        f"POC {_fmt_px(poc)} • VA {_fmt_px(val)}–{_fmt_px(vah)}\n"
        f"{vp['days']}d hourly estimate (OHLC-range allocation) • spot {loc} ({_pct_from(price, poc)} vs POC)"
    )


def _range_floor_watch_line(price: float, range_low: float) -> Optional[str]:
    """Describe a nearby/breached 20D floor without treating spot alone as confirmation."""
    try:
        price_value, floor_value = float(price), float(range_low)
        if not np.isfinite(price_value) or not np.isfinite(floor_value) or floor_value <= 0:
            return None
        if price_value < floor_value:
            return (
                f"20D range-floor breach watch: spot is below {_fmt_px(floor_value)}; "
                "a completed 4H close below it is needed to confirm acceptance beneath the floor"
            )
        distance_pct = (price_value - floor_value) / floor_value * 100.0
        if distance_pct <= 0.5:
            return (
                f"20D range-floor test: {_fmt_px(floor_value)}; "
                "watch for a completed 4H close below this level before treating it as a confirmed break"
            )
        return None
    except (TypeError, ValueError):
        return None


def scalper_signal_lines(state: Dict[str, Any], hourly: pd.DataFrame, df_4h: pd.DataFrame,
                         df_daily: pd.DataFrame, price: float) -> List[str]:
    """The backtested scalper signal plus its live record; never blocks the report."""
    try:
        signal = scalper_signal.compute_signal(hourly, df_4h, df_daily)
        record = scalper_signal.record_and_score(state, signal, price, hourly) if isinstance(state, dict) else None
        lines = scalper_signal.format_signal(signal, record)
        trend = scalper_signal.compute_trend_signal(df_daily)
        trend_record = (scalper_signal.record_and_score_trend(state, trend, price, hourly)
                        if isinstance(state, dict) else None)
        return lines + scalper_signal.format_trend(trend, trend_record)
    except Exception as exc:
        print(f"⚠️  Scalper signal skipped → {exc}")
        return []


EMBED_LIMIT = 5900  # Discord rejects an embed over 6,000 characters (the whole post fails)
_DROP_FIRST = ("⚡ EMA Bias (context)", "📦 Estimated Volume Profile", "🎲 Betting Markets vs Us (this month)",
               "📅 Week-End Outlook")  # last-resort trims if a single message still runs over


def _embed_size(embed: Any) -> int:
    footer = getattr(embed, "footer", None) or {}
    return (len(getattr(embed, "title", "") or "") + len(getattr(embed, "description", "") or "")
            + len(footer.get("text", "") if isinstance(footer, dict) else "")
            + sum(len(f.get("name", "")) + len(f.get("value", "")) for f in getattr(embed, "fields", []) or []))


def fit_embed(embed: Any, limit: int = EMBED_LIMIT) -> None:
    """Drop the least important sections until the embed fits Discord's limit."""
    fields = getattr(embed, "fields", None)
    if not isinstance(fields, list):
        return
    for name in _DROP_FIRST:
        if _embed_size(embed) <= limit:
            return
        for field in list(fields):
            if field.get("name") == name:
                fields.remove(field)
                print(f"⚠️  Report over Discord's size limit; dropped section {name!r}")
    while _embed_size(embed) > limit and fields:
        longest = max(fields, key=lambda f: len(f.get("value", "")))
        longest["value"] = longest["value"][: max(100, len(longest["value"]) - (_embed_size(embed) - limit) - 3)] + "…"


def outlook_fields(state: Dict[str, Any], df_daily: pd.DataFrame, df_4h: pd.DataFrame,
                   hourly: pd.DataFrame, price: float) -> List[Tuple[str, str]]:
    """Week-end and month-end outlooks plus the betting-market cross-check; never blocks the report."""
    fields: List[Tuple[str, str]] = []
    try:
        d_hi, d_lo = _last_swings(df_daily, "Daily")
        h_hi, h_lo = _last_swings(df_4h, "4H")
        week = _weekly_levels(hourly)
        res = _uniq_levels([h_hi, d_hi, week.get("week_high"), week.get("prev_high")], price, "res")
        sup = _uniq_levels([h_lo, d_lo, week.get("week_low"), week.get("prev_low")], price, "sup")
        key_levels = [float(x) for x in list(res[:2]) + list(sup[:2])]
        try:
            market = market_odds.pick_levels(market_odds.fetch_month_odds(), price)
        except Exception as exc:  # third-party sites must never block the report
            print(f"⚠️  Market odds skipped → {exc}")
            market = []

        weekly = month_outlook.project_week_end(df_daily, price)
        if weekly:
            week_record = month_outlook.record_and_score_week(state, weekly, df_daily) if isinstance(state, dict) else None
            fields.append(("📅 Week-End Outlook", month_outlook.format_week(weekly, week_record)))

        projection = month_outlook.project_month_end(
            df_daily, price, levels=key_levels + [m["level"] for m in market])
        if projection:
            record = month_outlook.record_and_score(state, projection, df_daily) if isinstance(state, dict) else None
            all_odds = projection.get("odds", [])
            keys = {round(x, 6) for x in key_levels}
            shown = dict(projection, odds=[o for o in all_odds if round(o["level"], 6) in keys])
            fields.append(("📅 Month-End Outlook", month_outlook.format_outlook(shown, record)))
            if market:
                ours = {round(o["level"], 6): o["any_daily_close"] for o in all_odds}
                label = month_outlook._close_label(projection).split(" ", 1)[1]
                text = market_odds.format_comparison(market, ours, label, (projection["p10"], projection["p90"]))
                if text:
                    fields.append(("🎲 Betting Markets vs Us (this month)", text))
    except Exception as exc:
        print(f"⚠️  Outlook skipped → {exc}")
    return fields


def build_levels_block(
    price: float,
    df_daily: pd.DataFrame,
    df_4h: pd.DataFrame,
    hourly: pd.DataFrame,
    daily_struct: str,
    h4_struct: str,
    bias_1h: Dict[str, str],
    bias_15m: Dict[str, str],
    bias_5m: Dict[str, str],
) -> str:
    d_hi, d_lo = _last_swings(df_daily, "Daily")
    h_hi, h_lo = _last_swings(df_4h, "4H")
    week = _weekly_levels(hourly)

    res = _uniq_levels([h_hi, d_hi, week.get("week_high"), week.get("prev_high")], price, "res")
    sup = _uniq_levels([h_lo, d_lo, week.get("week_low"), week.get("prev_low")], price, "sup")

    lines: List[str] = []
    if res:
        lines.append("Resistance: " + " / ".join(_fmt_px(x) for x in res))
    else:
        lines.append("Resistance: none nearby")
    if sup:
        lines.append("Support: " + " / ".join(_fmt_px(x) for x in sup))
    else:
        lines.append("Support: none nearby")

    range_hi, range_lo = _recent_daily_range(df_daily, lookback=20)
    if range_hi is not None and range_lo is not None:
        mid = (range_hi + range_lo) / 2.0
        span_pct = _range_width_pct(range_hi, range_lo)
        lines.append(
            f"20D range {_fmt_px(range_lo)}–{_fmt_px(range_hi)} • mid {_fmt_px(mid)} "
            f"• width {span_pct:.1f}% of mid • {_range_location(price, range_hi, range_lo)}"
        )
        floor_watch = _range_floor_watch_line(price, range_lo)
        if floor_watch:
            lines.append(floor_watch)
    if h_hi is not None and h_lo is not None:
        lines.append(f"4H confirmed swing pivots (low / high): {_fmt_px(h_lo)} / {_fmt_px(h_hi)}")

    d_hi_date, d_lo_date = _last_swing_dates(df_daily, "Daily")
    h_hi_date, h_lo_date = _last_swing_dates(df_4h, "4H")
    daily_swing_label = _format_swing_pair(d_hi, d_hi_date, d_lo, d_lo_date)
    h4_swing_label = _format_swing_pair(h_hi, h_hi_date, h_lo, h_lo_date)
    if daily_swing_label:
        lines.append("Daily swing pivots: " + daily_swing_label)
    pending = _pending_daily_swings(df_daily, d_hi, d_hi_date, d_lo, d_lo_date)
    if pending:
        lines.append(pending)
    if h4_swing_label:
        lines.append("4H swing pivots: " + h4_swing_label)

    if res:
        lines.append(f"Break above {_fmt_px(res[0])} → structure improving")
    if sup:
        lines.append(f"Loss of {_fmt_px(sup[0])} → short-term weakness increases")

    lines.extend(_structural_validation_lines(daily_struct, d_hi, d_lo))
    history = state.get("invalidation_history", {}) if isinstance(state, dict) else {}
    broken_supports = []
    if isinstance(history, dict):
        for timeframe in ("Daily", "4H"):
            entry = history.get(timeframe, {})
            event = entry.get("last_range_break") if isinstance(entry, dict) else None
            if isinstance(event, dict) and event.get("direction") == "DOWNSIDE":
                boundary = event.get("boundary")
                if isinstance(boundary, (int, float)) and price < float(boundary):
                    broken_supports.append((
                        float(boundary), timeframe, event.get("at", ""),
                        event.get("timestamp_basis") == "close",
                    ))
    if broken_supports:
        unique = []
        seen = set()
        for level, timeframe, stamp, timestamp_is_close in sorted(
            broken_supports, key=lambda item: item[0], reverse=True
        ):
            key = round(level, 10)
            if key in seen:
                continue
            seen.add(key)
            confirmation_time = _format_candle_confirmation(
                str(stamp), 240, timestamp_is_close=timestamp_is_close,
            )
            unique.append(f"{_fmt_px(level)} ({timeframe}, {confirmation_time})")
        lines.append("Potential resistance — confirmed broken swing support: " + " / ".join(unique))

    ranging = ("Ranging" in (daily_struct or "") or "Choppy" in (daily_struct or "")) and (
        "Ranging" in (h4_struct or "") or "Choppy" in (h4_struct or "")
    )
    k1 = _bias_kind(bias_1h.get("bias", ""))
    k15 = _bias_kind(bias_15m.get("bias", ""))
    k5 = _bias_kind(bias_5m.get("bias", ""))
    if ranging:
        short = []
        for timeframe, bias, kind in (
            ("1H", bias_1h, k1), ("15m", bias_15m, k15), ("5m", bias_5m, k5),
        ):
            raw_bias = str((bias or {}).get("bias", "")).strip().upper()
            status = "no data" if not raw_bias or "NO DATA" in raw_bias else kind.lower()
            short.append(f"{timeframe} {status}")
        lines.append(
            "Note: Daily/4H pivot pattern is choppy; short TF "
            + " / ".join(short) + "."
        )

    return "\n".join(lines)


def classify_market_condition(
    daily_struct: str,
    h4_struct: str,
    bias_1h: Dict[str, str],
    bias_15m: Dict[str, str],
    bias_5m: Dict[str, str],
    bb: dict,
    rsi_4h: int,
    price: float,
    df_daily: pd.DataFrame,
    df_4h: pd.DataFrame,
) -> str:
    k1 = _bias_kind(bias_1h.get("bias", ""))
    k15 = _bias_kind(bias_15m.get("bias", ""))
    k5 = _bias_kind(bias_5m.get("bias", ""))
    sig1 = bias_1h.get("signal", "")
    ranging = ("Ranging" in (daily_struct or "") or "Choppy" in (daily_struct or "")) and (
        "Ranging" in (h4_struct or "") or "Choppy" in (h4_struct or "")
    )
    both_bull = "Bullish" in (daily_struct or "") and "Bullish" in (h4_struct or "")
    both_bear = "Bearish" in (daily_struct or "") and "Bearish" in (h4_struct or "")
    d_hi, d_lo = _last_swings(df_daily, "Daily")
    range_hi, range_lo = _recent_daily_range(df_daily, lookback=20)
    loc = _range_location(price, range_hi, range_lo)
    bo = (bb or {}).get("breakout", "")
    dist = float((bb or {}).get("dist_pct", 50) or 50)

    if "BULLISH BREAKOUT" in str(bo):
        return "BREAKOUT — 4H upper-band event"
    if "BEARISH BREAKOUT" in str(bo):
        return "BREAKOUT — 4H lower-band event"

    if ranging and loc == "Above range high":
        return "BREAKOUT WATCH — Daily range high"
    if ranging and loc == "Below range low":
        return "BREAKOUT WATCH — Daily range low"

    if ranging and rsi_4h >= 70 and dist >= 100 and (k15 == "BEARISH" or k5 == "BEARISH"):
        return "REVERSAL WATCH — extended range high + short-term pressure"
    if ranging and rsi_4h <= 30 and dist <= 10 and (k15 == "BULLISH" or k5 == "BULLISH"):
        return "REVERSAL WATCH — extended range low + short-term bounce"

    if both_bull and "Pullback" in sig1:
        return "TREND + PULLBACK — higher TF up, 1H digesting"
    if both_bear and "Bounce" in sig1:
        return "TREND + PULLBACK — higher TF down, 1H bouncing"
    if both_bull:
        return "TREND — Daily/4H bullish"
    if both_bear:
        return "TREND — Daily/4H bearish"

    short_bear = sum(x == "BEARISH" for x in (k1, k15, k5))
    short_bull = sum(x == "BULLISH" for x in (k1, k15, k5))
    h4_ranging = "Ranging" in (h4_struct or "") or "Choppy" in (h4_struct or "")
    for word, label in (("Bearish", "DOWNTREND"), ("Bullish", "UPTREND")):
        if word in (daily_struct or "") and h4_ranging:
            tail = (" — short-term bounce" if short_bull >= 2 else
                    " — short-term pressure" if short_bear >= 2 else "")
            return f"DAILY {label} + 4H RANGE{tail}"
    if ranging and short_bear >= 2:
        return "RANGE + SHORT-TERM BEARISH PRESSURE"
    if ranging and short_bull >= 2:
        return "RANGE + SHORT-TERM BULLISH PRESSURE"
    if ranging and "Pullback" in sig1:
        return "RANGE + PULLBACK"
    if ranging:
        return "RANGE — no confirmed higher-TF trend"

    return "MIXED — timeframes disagree"


def _rsi_from_close(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain  = delta.clip(lower=0).rolling(period).mean()
    loss  = (-delta.clip(upper=0)).rolling(period).mean()
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = gain / loss
    rsi = 100 - (100 / (1 + rs))
    rsi = rsi.where(~((loss == 0) & (gain > 0)), 100.0)
    rsi = rsi.where(~((loss == 0) & (gain == 0)), 50.0)
    return rsi


def rsi_from_frame(df: Optional[pd.DataFrame]) -> Tuple[Optional[int], str]:
    if df is None or len(df) < 15:
        return None, "No Data"
    try:
        raw = _rsi_from_close(df["close"], 14).iloc[-1]
        if not np.isfinite(raw):
            return None, "No Data"
        rsi_val = int(raw)
        return rsi_val, f"{rsi_val} → {rsi_stance(rsi_val)}"
    except Exception:
        return None, "Error"


def calculate_rsi(df_4h: pd.DataFrame) -> Tuple[int, str]:
    val, label = rsi_from_frame(df_4h)
    if val is None:
        return 50, label
    return val, label


def bollinger_analysis(df_4h: pd.DataFrame) -> Dict[str, object]:
    if df_4h is None or len(df_4h) < 20:
        return {"dist_pct": 50, "squeeze": "No Data", "breakout": "No Data"}
    df        = df_4h.copy()
    df["mid"] = df["close"].rolling(20).mean()
    df["std"] = df["close"].rolling(20).std()
    df["upper"] = df["mid"] + df["std"] * 2
    df["lower"] = df["mid"] - df["std"] * 2
    df["distance_from_lower"] = (df["close"] - df["lower"]) / (df["upper"] - df["lower"])
    latest  = df.iloc[-1]
    prev    = df.iloc[-2]
    dist_raw = float(latest["distance_from_lower"])
    dist_pct = round(dist_raw * 100, 2) if np.isfinite(dist_raw) else 50.0

    squeeze = "No Data"
    if len(df) >= 100:
        bb_width         = float(latest["upper"] - latest["lower"])
        historical_width = float((df["upper"] - df["lower"]).rolling(100).quantile(0.1).iloc[-1])
        squeeze          = "SQUEEZE ACTIVE" if bb_width < historical_width else "No Squeeze"

    if prev["close"] <= prev["upper"] and latest["close"] > latest["upper"]:
        breakout = "BULLISH BREAKOUT"
    elif prev["close"] >= prev["lower"] and latest["close"] < latest["lower"]:
        breakout = "BEARISH BREAKOUT"
    else:
        breakout = "No breakout"

    return {"dist_pct": dist_pct, "squeeze": squeeze, "breakout": breakout}


def _fmt_compact_usd(n: float) -> str:
    n = float(n)
    sign = "-" if n < 0 else ""
    n = abs(n)
    if n >= 1_000_000_000:
        return f"{sign}${n / 1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"{sign}${n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{sign}${n / 1_000:.1f}K"
    return f"{sign}${n:,.0f}"


def volume_analysis(
    df: Optional[pd.DataFrame], lookback: int = 20,
    interval_minutes: Optional[int] = None,
) -> Dict[str, Any]:
    empty = {"last": 0.0, "avg": 0.0, "ratio": 1.0, "label": "No Data",
              "direction": "Flat", "read": "No Data"}
    if df is None or df.empty or "volume" not in df.columns:
        return empty
    work = df
    # Compare like-for-like completed candles. A forming 4H candle sampled
    # 20 minutes after its open must never be called 0.1x-average participation.
    if interval_minutes and isinstance(df.index, pd.DatetimeIndex):
        try:
            utc_index = pd.to_datetime(df.index, utc=True)
            completed_mask = utc_index + pd.to_timedelta(interval_minutes, unit="m") <= pd.Timestamp.now(tz="UTC")
            work = df.loc[completed_mask]
        except Exception:
            return empty
    if len(work) < lookback + 1:
        return empty

    vol  = work["volume"]
    last = float(vol.iloc[-1])
    avg  = float(vol.iloc[-(lookback + 1):-1].mean())

    if not np.isfinite(avg) or avg <= 0:
        return {**empty, "last": last}

    ratio = last / avg
    if ratio >= 2.0:
        label = "Very High"
    elif ratio >= 1.4:
        label = "High"
    elif ratio >= 0.7:
        label = "Average"
    elif ratio >= 0.4:
        label = "Low"
    else:
        label = "Very Low"

    last_open  = float(work["open"].iloc[-1])
    last_close = float(work["close"].iloc[-1])
    if last_close > last_open:
        direction = "Up"
    elif last_close < last_open:
        direction = "Down"
    else:
        direction = "Flat"

    high_vol = ratio >= 1.4
    low_vol  = ratio < 0.7
    if direction == "Flat":
        read = "No Clear Move"
    elif high_vol:
        read = f"{direction} Move — Volume Confirms"
    elif low_vol:
        read = f"{direction} Move — Weak participation"
    else:
        read = f"{direction} Move — Normal Volume"

    return {"last": last, "avg": avg, "ratio": round(ratio, 2), "label": label,
             "direction": direction, "read": read, "basis": "last completed candle"}


def calculate_market_confidence(bb: dict, rsi_val: int, daily_struct: str, h4_struct: str) -> int:
    """Heuristic conviction in the higher-timeframe outlook, not a win probability."""
    labels = (daily_struct or "", h4_struct or "")
    bullish = sum("Bullish" in label for label in labels)
    bearish = sum("Bearish" in label for label in labels)
    ranging = sum("Ranging" in label or "Choppy" in label for label in labels)
    if bullish == 2 or bearish == 2:
        score, direction = 86.0, ("BULLISH" if bullish == 2 else "BEARISH")
    elif (bullish == 1 or bearish == 1) and ranging == 1:
        score, direction = 62.0, ("BULLISH" if bullish == 1 else "BEARISH")
    elif bullish == 1 and bearish == 1:
        score, direction = 35.0, "MIXED"
    elif ranging == 2:
        # A range label is low directional conviction, not a high-confidence setup.
        score, direction = 50.0, "RANGE"
    else:
        score, direction = 40.0, "UNKNOWN"
    if direction == "BULLISH":
        if 52 <= rsi_val <= 68: score += 4
        elif rsi_val < 48 or rsi_val > 75: score -= 4
    elif direction == "BEARISH":
        if 32 <= rsi_val < 48: score += 4
        elif rsi_val >= 52 or rsi_val < 25: score -= 4
    dist = float((bb or {}).get("dist_pct", 50))
    if not np.isfinite(dist): dist = 50.0
    if dist > 100: score -= min(8, (dist - 100) * 0.20)
    return int(max(5, min(95, round(score))))


def calculate_scalper_confidence(
    bias_1h: Dict[str, str], bias_15m: Dict[str, str], bias_5m: Dict[str, str],
    rsi_15m: Optional[int], bb: dict,
    has_15m: bool, has_5m: bool,
) -> Tuple[int, str]:
    """Score setup conviction independent of direction; this is not a win probability."""
    kinds = [
        _bias_kind((bias_1h or {}).get("bias", "")),
        _bias_kind((bias_15m or {}).get("bias", "")),
        _bias_kind((bias_5m or {}).get("bias", "")),
    ]
    bullish, bearish = kinds.count("BULLISH"), kinds.count("BEARISH")
    neutral = kinds.count("NEUTRAL")
    if bullish == 3 or bearish == 3:
        score, direction = 85.0, ("BULLISH" if bullish == 3 else "BEARISH")
    elif max(bullish, bearish) == 2:
        direction = "BULLISH" if bullish == 2 else "BEARISH"
        score = 68.0 if neutral == 1 else 58.0
    elif bullish == 1 and bearish == 1:
        score, direction = 35.0, "MIXED"
    elif bullish == 1 or bearish == 1:
        score, direction = 45.0, ("BULLISH" if bullish == 1 else "BEARISH")
    else:
        score, direction = 25.0, "NEUTRAL"
    if rsi_15m is not None:
        if direction == "BULLISH":
            if 52 <= rsi_15m <= 68: score += 5
            elif rsi_15m < 48 or rsi_15m > 75: score -= 5
        elif direction == "BEARISH":
            if 32 <= rsi_15m < 48: score += 5
            elif rsi_15m >= 52 or rsi_15m < 25: score -= 5
    dist = float((bb or {}).get("dist_pct", 50))
    if not np.isfinite(dist): dist = 50.0
    if dist > 100: score -= min(8, (dist - 100) * 0.20)
    notes: List[str] = []
    if not has_15m:
        score -= 12
        notes.append("15m data unavailable")
    if not has_5m:
        score -= 8
        notes.append("5m data unavailable")
    conf = int(max(5, min(95, round(score))))
    qualifier = " — " + "; ".join(notes) if notes else ""
    return conf, qualifier


def _ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def _aligned_bull(row: pd.Series) -> bool:
    return bool(row["close"] > row["e9"] > row["e21"])


def _aligned_bear(row: pd.Series) -> bool:
    return bool(row["close"] < row["e9"] < row["e21"])


def run_scalper_ema(df: pd.DataFrame) -> Dict[str, str]:
    if df is None or len(df) < 21:
        return {"bias": "No Data", "signal": "Need 21+ bars"}
    d        = df.copy()
    d["e9"]  = _ema(d["close"], 9)
    d["e21"] = _ema(d["close"], 21)
    last     = d.iloc[-1]
    prev     = d.iloc[-2] if len(d) >= 22 else last

    if _aligned_bull(last):
        return {"bias": "BULLISH 🔼", "signal": "Confirmed — Price Above Both EMAs"}
    if _aligned_bear(last):
        return {"bias": "BEARISH 🔽", "signal": "Confirmed — Price Below Both EMAs"}

    close, e9, e21 = float(last["close"]), float(last["e9"]), float(last["e21"])
    was_bull = _aligned_bull(prev)
    was_bear = _aligned_bear(prev)
    gap_pct  = abs(e9 - e21) / e21 * 100 if e21 else 0.0

    if gap_pct < 0.05:
        return {"bias": "NEUTRAL ⚪", "signal": "EMA Compression — EMA9 ≈ EMA21"}

    if e9 >= e21:
        if close < e21:
            detail = "Collapse — Price Below Both EMAs (EMA9 > EMA21 intact)"
        else:
            detail = "Pullback — Price Below EMA9, Above EMA21"
        prefix = "Confirmation Lost — " if was_bull else ""
        return {"bias": "NEUTRAL ⚪", "signal": prefix + detail}

    if close > e21:
        detail = "Reclaim — Price Above Both EMAs (EMA9 < EMA21 intact)"
    else:
        detail = "Bounce — Price Above EMA9, Below EMA21"
    prefix = "Confirmation Lost — " if was_bear else ""
    return {"bias": "NEUTRAL ⚪", "signal": prefix + detail}


def _bias_kind(bias: str) -> str:
    b = bias or ""
    if "BULLISH" in b:
        return "BULLISH"
    if "BEARISH" in b:
        return "BEARISH"
    return "NEUTRAL"


def extension_level(rsi_val: int, bb: dict) -> str:
    dist = float((bb or {}).get("dist_pct", 50) or 50)
    if not np.isfinite(dist):
        dist = 50.0
    if rsi_val >= 75 or dist >= 110 or rsi_val <= 25 or dist <= 0:
        return "High"
    if rsi_val >= 70 or dist >= 100 or rsi_val <= 30 or dist <= 10:
        return "Elevated"
    return "Normal"


def _inside_post_break_range(event: Any, price: Any, range_low: Any, range_high: Any) -> bool:
    """True when, after a range break, price now trades inside a newer confirmed range
    that formed entirely beyond the broken boundary (the break has played out into a new
    range, so calling it an "active" break is stale)."""
    try:
        boundary = float(event["boundary"])
        low, high, close = float(range_low), float(range_high), float(price)
    except (TypeError, ValueError, KeyError):
        return False
    if not low <= close <= high:
        return False
    if event.get("direction") == "DOWNSIDE":
        return high < boundary
    if event.get("direction") == "UPSIDE":
        return low > boundary
    return False


def position_outlook(
    daily_struct: str, h4_struct: str, rsi_val: int, bb: dict, confidence: int,
    price: Optional[float] = None, invalidation_history: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    ranging_count = sum("Ranging" in (s or "") or "Choppy" in (s or "") for s in (daily_struct, h4_struct))
    bull_count = sum("Bullish" in (s or "") for s in (daily_struct, h4_struct))
    bear_count = sum("Bearish" in (s or "") for s in (daily_struct, h4_struct))
    ext = extension_level(rsi_val, bb)

    if bull_count == 2:
        headline, trend, stance = "BULLISH — Daily/4H Aligned", "Confirmed uptrend", "BULLISH"
        if ext in ("High", "Elevated"):
            headline = "BULLISH — EXTENDED"
    elif bear_count == 2:
        headline, trend, stance = "BEARISH — Daily/4H Aligned", "Confirmed downtrend", "BEARISH"
        if ext in ("High", "Elevated"):
            headline = "BEARISH — EXTENDED"
    elif ranging_count == 2:
        headline, trend, stance = "NEUTRAL — Daily/4H Pivot Range", "No aligned higher-timeframe trend", "NEUTRAL"
        history = invalidation_history if isinstance(invalidation_history, dict) else {}
        active_breaks = []
        for timeframe in ("Daily", "4H"):
            entry = history.get(timeframe, {})
            event = entry.get("last_range_break") if isinstance(entry, dict) else None
            if not isinstance(event, dict) or not isinstance(price, (int, float)):
                continue
            boundary = event.get("boundary")
            if not isinstance(boundary, (int, float)):
                continue
            still_broken = (
                event.get("direction") == "DOWNSIDE" and price < float(boundary)
            ) or (
                event.get("direction") == "UPSIDE" and price > float(boundary)
            )
            if still_broken and _inside_post_break_range(
                    event, price, entry.get("active_range_low"), entry.get("active_range_high")):
                still_broken = False  # the break already settled into a newer range
            if still_broken:
                active_breaks.append(f"{timeframe} {event['direction'].lower()} break")
        if active_breaks:
            headline = "NEUTRAL BIAS — ACTIVE " + " / ".join(active_breaks).upper()
        if ext in ("High", "Elevated"):
            headline += " — EXTENDED"
    elif ranging_count == 1 and (bull_count == 1 or bear_count == 1):
        side = "BEARISH" if bear_count else "BULLISH"
        daily_trending = ("Bearish" in (daily_struct or "")) or ("Bullish" in (daily_struct or ""))
        if daily_trending:
            word = "downtrend" if side == "BEARISH" else "uptrend"
            headline = f"{side} LEAN — Daily {word}, 4H range"
            trend = f"Daily {word}; 4H ranging (not confirming)"
        else:
            word = "down" if side == "BEARISH" else "up"
            headline = f"MIXED — 4H trending {word}, Daily range"
            trend = f"4H trend {word}; Daily ranging"
        stance = "MIXED"
        if ext in ("High", "Elevated"):
            headline += " — EXTENDED"
    elif bull_count == 1 or bear_count == 1:
        headline, trend, stance = "MIXED — Partial Higher-TF Trend", "Partially confirmed", "MIXED"
    else:
        headline, trend, stance = "NEUTRAL — No Daily/4H Trend", "Unconfirmed", "NEUTRAL"

    return {
        "headline": headline,
        "trend": trend,
        "extension": ext,
        "stance": stance,
        "confidence": confidence,
    }


def scalper_outlook(
    bias_1h: Dict[str, str], bias_15m: Dict[str, str], bias_5m: Dict[str, str],
    rsi_val: Optional[int], bb: dict, confidence: int,
) -> Dict[str, Any]:
    k1 = _bias_kind(bias_1h.get("bias", ""))
    k15 = _bias_kind(bias_15m.get("bias", ""))
    k5 = _bias_kind(bias_5m.get("bias", ""))
    ext = extension_level(rsi_val if rsi_val is not None else 50, bb)
    sig5 = bias_5m.get("signal", k5)

    if k1 == "BULLISH" and k15 == "BULLISH" and k5 == "BULLISH":
        headline = "BULLISH — ALIGNED"
        align = "1H/15m/5m: Aligned"
        five = "Confirmed"
        if ext in ("High", "Elevated"):
            headline = "BULLISH — EXTENDED"
    elif k1 == "BEARISH" and k15 == "BEARISH" and k5 == "BEARISH":
        headline = "BEARISH — ALIGNED"
        align = "1H/15m/5m: Aligned"
        five = "Confirmed"
        if ext in ("High", "Elevated"):
            headline = "BEARISH — EXTENDED"
    elif k1 == "BULLISH" and k15 == "BULLISH":
        align = "1H/15m: Aligned"
        five = "Confirmation lost" if k5 != "BULLISH" else "Confirmed"
        if ext in ("High", "Elevated") and k5 != "BULLISH":
            headline = "BULLISH — EXTENDED / 5M UNCONFIRMED"
        elif ext in ("High", "Elevated"):
            headline = "BULLISH — EXTENDED"
        else:
            headline = "BULLISH — 5M UNCONFIRMED"
    elif k1 == "BEARISH" and k15 == "BEARISH":
        align = "1H/15m: Aligned"
        five = "Confirmation lost" if k5 != "BEARISH" else "Confirmed"
        if ext in ("High", "Elevated") and k5 != "BEARISH":
            headline = "BEARISH — EXTENDED / 5M UNCONFIRMED"
        elif ext in ("High", "Elevated"):
            headline = "BEARISH — EXTENDED"
        else:
            headline = "BEARISH — 5M UNCONFIRMED"
    else:
        headline = "MIXED — SHORT-TERM"
        align = f"1H: {k1} • 15m: {k15}"
        if k5 == "BULLISH":
            if k1 == "BEARISH":
                five = "Bullish — countertrend to 1H"
            elif k15 == "BEARISH":
                five = "Bullish — countertrend to 15m"
            elif k1 == "BULLISH" or k15 == "BULLISH":
                five = "Bullish — partial alignment"
            else:
                five = "Bullish — 5m only"
        elif k5 == "BEARISH":
            if k1 == "BULLISH":
                five = "Bearish — countertrend to 1H"
            elif k15 == "BULLISH":
                five = "Bearish — countertrend to 15m"
            elif k1 == "BEARISH" or k15 == "BEARISH":
                five = "Bearish — partial alignment"
            else:
                five = "Bearish — 5m only"
        else:
            five = sig5 or "Neutral"

    # Direction can remain bearish/bullish while a stretched move is a poor
    # fresh entry. Keep that execution-quality judgment separate from bias.
    if ext == "High":
        entry_quality = "LOW — highly extended; avoid chasing, wait for a reset/retest"
    elif ext == "Elevated":
        entry_quality = "CAUTIOUS — extended; wait for pullback/retest and defined risk"
    else:
        entry_quality = "CONDITIONAL — alignment is not an entry trigger; wait for a valid setup"

    return {
        "headline": headline,
        "align": align,
        "five": five,
        "extension": ext,
        "confidence": confidence,
        "entry_quality": entry_quality,
    }


def check_surge(
    coin: str,
    hourly_df: pd.DataFrame,
    minute_df: Optional[pd.DataFrame] = None,
) -> Tuple[bool, float, float, str]:
    if minute_df is not None and len(minute_df) >= 30:
        current_price  = float(minute_df["close"].iloc[-1])
        hour_ago_price = float(minute_df["close"].iloc[0])
    elif hourly_df is not None and len(hourly_df) >= 2:
        current_price  = float(hourly_df["close"].iloc[-1])
        hour_ago_price = float(hourly_df["close"].iloc[-2])
    else:
        return False, 0.0, 0.0, "neutral"

    if hour_ago_price <= 0:
        return False, 0.0, current_price, "neutral"
    surge_pct = ((current_price - hour_ago_price) / hour_ago_price) * 100.0
    direction = "up" if surge_pct > 0 else "down"

    last_alert_time = surge_state.get(f"{coin}_last_surge")
    if last_alert_time:
        try:
            last_time = datetime.fromisoformat(last_alert_time)
            if last_time.tzinfo is None:
                last_time = eastern.localize(last_time)
        except Exception:
            last_time = now_est - timedelta(hours=999)
        cooldown_hours = float(config.get("surge_cooldown_hours", 2))
        if (now_est - last_time) < timedelta(hours=cooldown_hours):
            return False, surge_pct, current_price, direction

    threshold = float(config.get("surge_threshold_pct", 5.0))
    if abs(surge_pct) >= threshold:
        print(f"🚨 {coin}: SURGE {surge_pct:+.2f}%")
        return True, surge_pct, current_price, direction

    return False, surge_pct, current_price, direction


def send_surge_alert(coin: str, surge_pct: float, price: float, direction: str) -> bool:
    webhook_url = os.getenv(f"DISCORD_WEBHOOK_{coin}")
    if not webhook_url:
        return False

    webhook = DiscordWebhook(url=webhook_url, rate_limit_retry=True)
    title   = f"🚀 SURGE UP — {coin} Alert" if direction == "up" else f"📉 SURGE DOWN — {coin} Alert"
    color   = 0x00FF00 if direction == "up" else 0xFF0000
    embed   = DiscordEmbed(title=title, description=f"**{surge_pct:+.2f}%** in last hour", color=color)
    embed.set_thumbnail(url=COINS[coin]["thumb"])
    embed.add_embed_field(name="Price", value=_fmt_px(price), inline=True)
    embed.set_footer(text=f"Surge Alert • {now_est.strftime('%I:%M %p %Z')}")
    embed.set_timestamp()
    webhook.add_embed(embed)

    resp = webhook.execute()
    ok   = hasattr(resp, "status_code") and 200 <= resp.status_code < 300
    if ok:
        surge_state[f"{coin}_last_surge"] = now_est.isoformat()
    return ok


def rsi_stance(rsi: int) -> str:
    if rsi >= 70:
        return "Overbought / Extended"
    if rsi <= 30:
        return "Oversold"
    if rsi >= 55:
        return "Bullish Momentum"
    if rsi <= 45:
        return "Bearish Momentum"
    return "Neutral"


def bb_squeeze_flag(bb: dict) -> str:
    return "On" if (bb or {}).get("squeeze") == "SQUEEZE ACTIVE" else "Off"

def bb_breakout_code(bb: dict) -> int:
    bo = (bb or {}).get("breakout", "No breakout")
    if bo == "BULLISH BREAKOUT":  return 1
    if bo == "BEARISH BREAKOUT":  return -1
    return 0

def bb_stance_simple(bb: dict) -> str:
    bo = bb_breakout_code(bb)
    if bo == 1:  return "Bull BO"
    if bo == -1: return "Bear BO"
    if (bb or {}).get("squeeze") == "SQUEEZE ACTIVE": return "Wait"
    return "Neutral"

def bias_sig(bias_label: str) -> str:
    if "BULLISH" in (bias_label or ""): return "Long"
    if "BEARISH" in (bias_label or ""): return "Short"
    return "Wait"

def prob_stance(prob: int) -> str:
    if prob >= 60: return "Lean long"
    if prob <= 39: return "Lean short"
    return "Neutral"

def _trend_short(struct: str) -> str:
    if "Bullish" in (struct or ""): return "Bull"
    if "Bearish" in (struct or ""): return "Bear"
    return "Range"

def _x_weight(ch: str) -> int:
    cp = ord(ch)
    if cp <= 4351 or 8192 <= cp <= 8205 or 8208 <= cp <= 8223 or 8242 <= cp <= 8247:
        return 1
    return 2


def x_length(text: str) -> int:
    return sum(_x_weight(c) for c in text)


def trim_to_277(text: str) -> str:
    if x_length(text) <= 277:
        return text
    lines = text.split("\n")
    while len(lines) > 1 and x_length("\n".join(lines)) > 277:
        lines.pop(-2)
    out = "\n".join(lines)
    while x_length(out) > 277:
        out = out[:-1]
    return out

def tweet_hashtags(coin: str) -> str:
    if coin == "BTC": return "#BTC #Bitcoin #Crypto #Trading"
    if coin == "XRP": return "#XRP #Crypto #Trading"
    return f"#{coin} #Crypto #Trading"


def _charts_available() -> bool:
    """Return chart dependency availability and report the real import failure."""
    try:
        import mplfinance  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception as exc:
        print(
            "⚠️  Chart dependency check failed: "
            f"{type(exc).__name__}: {exc}"
        )
        return False


def _to_mpf(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d.index = pd.to_datetime(d.index, utc=True)
    d = d.rename(columns={"open": "Open", "high": "High", "low": "Low",
                           "close": "Close", "volume": "Volume"})
    return d[["Open", "High", "Low", "Close", "Volume"]]


def rsi_series(close: pd.Series, period: int = 14) -> pd.Series:
    return _rsi_from_close(close, period)


def add_indicator_columns(d: pd.DataFrame) -> pd.DataFrame:
    out = d.copy()
    out["EMA9"]  = out["Close"].ewm(span=9,  adjust=False).mean()
    out["EMA21"] = out["Close"].ewm(span=21, adjust=False).mean()
    mid          = out["Close"].rolling(20).mean()
    std          = out["Close"].rolling(20).std()
    out["BB_MID"] = mid
    out["BB_UP"]  = mid + 2 * std
    out["BB_LO"]  = mid - 2 * std
    out["RSI14"]  = rsi_series(out["Close"], 14)
    return out


def render_single_timeframe_chart(df: pd.DataFrame, title: str, out_path: str) -> str:
    import mplfinance as mpf

    mpf_df = add_indicator_columns(_to_mpf(df)).dropna().copy()
    if len(mpf_df) < 50:
        mpf_df = _to_mpf(df).dropna().copy()

    last_price = float(mpf_df["Close"].iloc[-1])

    style = mpf.make_mpf_style(
        base_mpf_style="nightclouds",
        marketcolors=mpf.make_marketcolors(
            up="#22c55e", down="#ef4444", edge="inherit", wick="inherit",
            volume="inherit", ohlc="inherit"
        ),
        gridstyle=":",
        gridcolor="#334155",
        facecolor="#0b1220",
        figcolor="#0b1220",
        rc={"font.size": 9, "axes.labelcolor": "#e5e7eb", "xtick.color": "#94a3b8", "ytick.color": "#94a3b8"},
    )

    addplots = []
    if "EMA9" in mpf_df.columns:
        addplots.append(mpf.make_addplot(mpf_df["EMA9"], color="#facc15", width=1.15))
    if "EMA21" in mpf_df.columns:
        addplots.append(mpf.make_addplot(mpf_df["EMA21"], color="#38bdf8", width=1.15))
    if "BB_UP" in mpf_df.columns:
        addplots.append(mpf.make_addplot(mpf_df["BB_UP"], color="#a78bfa", width=0.85))
        addplots.append(mpf.make_addplot(mpf_df["BB_MID"], color="#94a3b8", width=0.75, linestyle="--"))
        addplots.append(mpf.make_addplot(mpf_df["BB_LO"], color="#a78bfa", width=0.85))
    if "RSI14" in mpf_df.columns:
        addplots.append(mpf.make_addplot(mpf_df["RSI14"], panel=2, color="#fb923c", width=1.0, secondary_y=False))
        addplots.append(mpf.make_addplot(pd.Series(70.0, index=mpf_df.index), panel=2, color="#64748b", width=0.65, linestyle="--", secondary_y=False))
        addplots.append(mpf.make_addplot(pd.Series(30.0, index=mpf_df.index), panel=2, color="#64748b", width=0.65, linestyle="--", secondary_y=False))

    fig, axes = mpf.plot(
        mpf_df,
        type="candle",
        addplot=addplots if addplots else None,
        volume="Volume" in mpf_df.columns,
        title=f"{title}   |   {_fmt_px(last_price)}",
        ylabel="Price",
        ylabel_lower="Volume",
        panel_ratios=(5, 2, 2),
        hlines=dict(hlines=[last_price], colors=["#f8fafc"], linestyle="-.", linewidths=0.8),
        returnfig=True,
        figsize=(10.0, 6.0),
        tight_layout=True,
        style=style,
        xrotation=0,
        datetime_format="%m-%d %H:%M",
        warn_too_much_data=10000,
    )

    try:
        axes[-1].set_ylabel("RSI", color="#e5e7eb")
        axes[-1].set_ylim(0, 100)
    except Exception:
        pass

    fig.savefig(out_path, dpi=180, facecolor="#0b1220", bbox_inches="tight")
    plt.close(fig)
    return out_path


def stitch_2x2(img_paths: List[str], out_path: str) -> str:
    from PIL import Image
    imgs     = [Image.open(p).convert("RGB") for p in img_paths]
    w        = max(i.width  for i in imgs)
    h        = max(i.height for i in imgs)
    canvas   = Image.new("RGB", (w * 2, h * 2), "white")
    positions = [(0, 0), (w, 0), (0, h), (w, h)]
    for im, pos in zip(imgs, positions):
        canvas.paste(im.resize((w, h)), pos)
    canvas.save(out_path, format="PNG", optimize=True)
    return out_path


def get_chart_cfg(coin: str) -> Tuple[bool, Dict[str, int]]:
    key_enabled = f"{coin.lower()}_tweet_charts_enabled"
    key_bars    = f"{coin.lower()}_tweet_chart_bars"
    enabled     = bool(config.get(key_enabled, False))
    bars        = config.get(key_bars, {}) or {}
    return enabled, {str(k): int(v) for k, v in bars.items()}


def build_discord_chart_images(
    coin: str,
    df_daily: pd.DataFrame,
    df_4h: pd.DataFrame,
    hourly: pd.DataFrame,
    df_15m: Optional[pd.DataFrame],
) -> List[str]:
    enabled, bars_cfg = get_chart_cfg(coin)
    if not enabled:
        return []
    if not _charts_available():
        print("ℹ️  Charts skipped (mplfinance/Pillow missing)")
        return []

    pathlib.Path("charts").mkdir(exist_ok=True)
    pathlib.Path("charts", "discord").mkdir(parents=True, exist_ok=True)

    def tail(df: Optional[pd.DataFrame], n: int) -> Optional[pd.DataFrame]:
        if df is None or df.empty or n <= 0:
            return None
        return df.iloc[-n:]

    d_daily = tail(df_daily, bars_cfg.get("Daily", 140))
    d_4h    = tail(df_4h,    bars_cfg.get("4H",    220))
    d_1h    = tail(hourly,   bars_cfg.get("1H",    260))
    d_15    = tail(df_15m,   bars_cfg.get("15m",   260))

    out_dir = pathlib.Path("charts", "discord")
    paths = [
        (d_daily, "Daily", out_dir / f"{coin.lower()}_daily.png"),
        (d_4h,    "4H",    out_dir / f"{coin.lower()}_4h.png"),
        (d_1h,    "1H",    out_dir / f"{coin.lower()}_1h.png"),
        (d_15,    "15m",   out_dir / f"{coin.lower()}_15m.png"),
    ]

    results: List[str] = []
    for df, timeframe, out_path in paths:
        if df is None or df.empty:
            continue
        results.append(render_single_timeframe_chart(df, f"{coin} — {timeframe}", str(out_path)))
    return results


def build_tweet_chart_image(
    coin: str,
    df_daily: pd.DataFrame,
    df_4h: pd.DataFrame,
    hourly: pd.DataFrame,
    df_15m: Optional[pd.DataFrame],
) -> Optional[str]:
    enabled, bars_cfg = get_chart_cfg(coin)
    if not enabled:
        return None
    if not _charts_available():
        print("ℹ️  Charts skipped (mplfinance/Pillow missing)")
        return None

    pathlib.Path("charts").mkdir(exist_ok=True)

    def tail(df: Optional[pd.DataFrame], n: int) -> Optional[pd.DataFrame]:
        if df is None or df.empty or n <= 0:
            return None
        return df.iloc[-n:]

    d_daily = tail(df_daily, bars_cfg.get("Daily", 140))
    d_4h    = tail(df_4h,    bars_cfg.get("4H",    220))
    d_1h    = tail(hourly,   bars_cfg.get("1H",    260))
    d_15    = tail(df_15m,   bars_cfg.get("15m",   260))

    if any(x is None or x.empty for x in [d_daily, d_4h, d_1h, d_15]):
        return None

    with tempfile.TemporaryDirectory() as td:
        p1 = render_single_timeframe_chart(d_daily, f"{coin} — Daily", os.path.join(td, "daily.png"))
        p2 = render_single_timeframe_chart(d_4h,    f"{coin} — 4H",    os.path.join(td, "4h.png"))
        p3 = render_single_timeframe_chart(d_1h,    f"{coin} — 1H",    os.path.join(td, "1h.png"))
        p4 = render_single_timeframe_chart(d_15,    f"{coin} — 15m",   os.path.join(td, "15m.png"))
        out_path = os.path.join("charts", f"{coin.lower()}_tweet.png")
        return stitch_2x2([p1, p2, p3, p4], out_path)


def upload_media_and_tweet(coin: str, text: str, image_path: Optional[str]) -> bool:
    if not twitter_clients:
        return False
    try:
        media_ids = None
        if image_path and os.path.exists(image_path):
            try:
                media     = twitter_clients.v1.media_upload(filename=image_path)
                media_ids = [int(media.media_id)]
            except Exception as e:
                print(f"⚠️  {coin}: X media upload failed → posting text-only ({e})")
        resp = twitter_clients.v2.create_tweet(text=text, media_ids=media_ids)
        ok   = bool(resp and getattr(resp, "data", None))
        if ok:
            print(f"✓ {coin}: Posted to X (ID: {resp.data.get('id')})")
        return ok
    except Exception as e:
        print(f"⚠️  {coin}: X post failed → {e}")
        return False


def send_report(coin: str, hourly: pd.DataFrame, df_4h: pd.DataFrame, df_daily: pd.DataFrame) -> bool:
    webhook_url = os.getenv(f"DISCORD_WEBHOOK_{coin}")
    if not webhook_url or df_4h is None or df_4h.empty:
        return False

    limit_15m = int(config.get("histominute_limit_15m", 300))
    limit_5m  = int(config.get("histominute_limit_5m", 300))
    df_15m = fetch_histominute(coin, aggregate=15, limit=limit_15m)
    time.sleep(0.4)
    df_5m = fetch_histominute(coin, aggregate=5, limit=limit_5m)

    price, price_src = resolve_spot_price(coin, hourly, df_4h=df_4h, minute_df=df_15m)
    change_24h = calc_change_24h(price, hourly)
    print(f"✓ {coin}: report price {price:.6f} ({price_src})  24h {change_24h:+.2f}%")

    bb           = bollinger_analysis(df_4h)
    vol_4h       = volume_analysis(df_4h, interval_minutes=240)
    rsi_4h, rsi_4h_label = rsi_from_frame(df_4h)
    if rsi_4h is None:
        rsi_4h = 50
        rsi_4h_label = "No Data"
    daily_struct = market_structure(df_daily, "Daily")
    h4_struct    = market_structure(df_4h, "4H")
    bias_1h      = run_scalper_ema(hourly)

    has_15m = df_15m is not None and not df_15m.empty and len(df_15m) >= 21
    has_5m  = df_5m is not None and not df_5m.empty and len(df_5m) >= 21

    if not has_15m:
        bias_15m = {"bias": "No Data", "signal": "15m feed unavailable"}
    else:
        bias_15m = run_scalper_ema(df_15m)

    if not has_5m:
        bias_5m = {"bias": "No Data", "signal": "5m feed unavailable"}
    else:
        bias_5m = run_scalper_ema(df_5m)

    rsi_15m, rsi_15m_label = rsi_from_frame(df_15m if has_15m else None)
    vol_15m = volume_analysis(df_15m if has_15m else None, interval_minutes=15)

    position_confidence = calculate_market_confidence(bb, rsi_4h, daily_struct, h4_struct)
    scalper_confidence, scalp_note = calculate_scalper_confidence(
        bias_1h, bias_15m, bias_5m, rsi_15m, bb, has_15m, has_5m,
    )
    scalp_out = scalper_outlook(bias_1h, bias_15m, bias_5m, rsi_15m, bb, scalper_confidence)
    data_integrity = validate_4h_candle_integrity(
        hourly, df_4h, volume_ratio=vol_4h.get("ratio") if vol_4h.get("label") != "No Data" else None,
    )
    invalidation_text = build_invalidation_status(
        state, df_daily, df_4h, hourly, df_15m if has_15m else None,
        df_5m if has_5m else None, daily_struct, h4_struct, bias_1h, bias_15m, bias_5m,
        data_integrity=data_integrity,
    )
    # Build Position Outlook after invalidation tracking so a newly confirmed
    # break appears in this report rather than waiting for the next run.
    pos_out = position_outlook(
        daily_struct, h4_struct, rsi_4h, bb, position_confidence,
        price=price, invalidation_history=state.get("invalidation_history", {}),
    )
    levels_text = build_levels_block(
        price, df_daily, df_4h, hourly, daily_struct, h4_struct, bias_1h, bias_15m, bias_5m,
    )
    vp = build_volume_profile(hourly, lookback_days=60)
    vp_text = format_volume_profile(price, vp)
    condition = classify_market_condition(
        daily_struct, h4_struct, bias_1h, bias_15m, bias_5m, bb, rsi_4h, price, df_daily, df_4h,
    )

    webhook = DiscordWebhook(url=webhook_url, rate_limit_retry=True)
    embed   = DiscordEmbed(title=f"{coin} Market Report", color=COINS[coin]["color"])
    embed.set_thumbnail(url=COINS[coin]["thumb"])
    embed.add_embed_field(
        name="💰 Price",
        value=f"{_fmt_px(price)}\n24H: `{change_24h:+.2f}%`",
        inline=True,
    )
    embed.add_embed_field(name="📊 RSI",        value=f"4H: {rsi_4h_label}\n15m: {rsi_15m_label}", inline=True)
    embed.add_embed_field(name="📈 Volatility", value=f"BB Pos: {bb['dist_pct']:.1f}%\n{bb['squeeze']}\n{bb['breakout']}", inline=True)
    if vol_4h["label"] != "No Data":
        embed.add_embed_field(
            name="📊 Volume (4H)",
            value=(f"{_fmt_compact_usd(vol_4h['last'])} ({HOURLY_SOURCE.get(coin.upper(), 'source unknown')} only)\n"
                   f"{vol_4h['ratio']:.2f}x avg — {vol_4h['label']}\n{vol_4h['read']}\nLast completed 4H candle"),
            inline=True,
        )
    if vol_15m["label"] != "No Data":
        embed.add_embed_field(
            name="📊 Volume (15m)",
            value=f"{vol_15m['ratio']:.2f}x avg — {vol_15m['label']}\n{vol_15m['read']}\nLast completed 15m candle",
            inline=True,
        )
    embed.add_embed_field(name="🧭 Market Condition", value=condition, inline=False)
    if data_integrity.get("status") in ("FLAG", "UNVERIFIED"):
        embed.add_embed_field(
            name=f"⚠️ 4H Data Integrity — {data_integrity['status']}",
            value=str(data_integrity.get("note", "4H candle requires verification"))[:1024],
            inline=False,
        )
    embed.add_embed_field(name="📐 Structure",  value=f"Daily: {daily_struct}\n4H: {h4_struct}",    inline=False)
    embed.add_embed_field(name="📍 Key Levels", value=levels_text[:1024], inline=False)
    # Give every timeframe its own full-width Discord field so spacing is
    # preserved visually instead of relying on blank lines inside one field.
    for status_line in invalidation_text.split("\n\n"):
        timeframe = status_line.split(" ", 1)[0]
        embed.add_embed_field(
            name=f"🧭 {timeframe} Structure Status",
            value=status_line[:1024],
            inline=False,
        )
    embed.add_embed_field(name="📦 Estimated Volume Profile", value=vp_text[:1024], inline=False)
    # Week/month outlooks and betting-market odds go in a second message: Discord caps one
    # message at 6,000 characters across all its embeds, and the full report no longer fits.
    outlook_embed = DiscordEmbed(title=f"{coin} Outlook & Odds", color=COINS[coin]["color"])
    ate_sig = None
    # ATE daily signal (XRP spot only). It goes first in this second message so it never crowds the main report.
    if ate_signal is not None and coin.upper() in {str(c).upper() for c in (config.get("ate_signal_coins") or ["XRP"])}:
        ate_name, ate_text, ate_sig = ate_signal.build_report(os.getenv("CRYPTOCOMPARE_API_KEY", "").strip())
        outlook_embed.add_embed_field(name=ate_name, value=ate_text[:1024], inline=False)
    for field_name, field_text in outlook_fields(state, df_daily, df_4h, hourly, price):
        outlook_embed.add_embed_field(name=field_name, value=field_text[:1024], inline=False)
    outlook_embed.set_footer(text="Ranges and odds from backtested models • not financial advice • DYOR")
    embed.add_embed_field(
        name="🎯 Position Outlook",
        value=(
            f"**{pos_out['headline']}**\n"
            f"HTF Conviction (heuristic, not probability): {position_confidence}/100\n"
            f"Trend: {pos_out['trend']}\n"
            f"Extension: {pos_out['extension']}"
        ),
        inline=True,
    )
    signal_lines = scalper_signal_lines(state, hourly, df_4h, df_daily, price)
    embed.add_embed_field(
        name="⚡ Scalper Signal",
        value="\n".join(signal_lines + [
            f"EMA alignment (context, not the signal): {scalp_out['headline']} • {scalp_out['align']}",
            f"Fresh-entry quality: {scalp_out['entry_quality']} • Extension: {scalp_out['extension']}",
        ])[:1024],
        inline=False,
    )
    embed.add_embed_field(
        name="⚡ EMA Bias (context)",
        value=(
            f"1H: {bias_1h['bias']} — {bias_1h['signal']}\n"
            f"15m: {bias_15m['bias']} — {bias_15m['signal']}\n"
            f"5m: {bias_5m['bias']} — {bias_5m['signal']}"
        ),
        inline=False,
    )
    embed.set_footer(text="⚠️ Not financial advice • Technical indicators only, not predictions • DYOR")
    embed.set_timestamp()

    discord_chart_paths = build_discord_chart_images(coin, df_daily, df_4h, hourly, df_15m)
    chart_files = []
    if discord_chart_paths:
        try:
            for chart_path in discord_chart_paths:
                if chart_path and os.path.exists(chart_path):
                    chart_file = open(chart_path, "rb")
                    chart_files.append(chart_file)
                    webhook.add_file(file=chart_file, filename=os.path.basename(chart_path))
            print(f"✓ {coin}: Discord charts prepared → {len(chart_files)} separate images")
        except Exception as e:
            print(f"⚠️  {coin}: Discord chart attachment failed → {e}")

    fit_embed(embed)
    webhook.add_embed(embed)
    try:
        resp = webhook.execute()
    finally:
        for chart_file in chart_files:
            try:
                chart_file.close()
            except Exception:
                pass
    discord_success = hasattr(resp, "status_code") and 200 <= resp.status_code < 300
    if discord_success:
        print(f"✓ {coin}: Discord report sent")
    else:
        status = getattr(resp, "status_code", "?")
        print(f"⚠️  {coin}: Discord report failed (HTTP {status})")
    if discord_success and getattr(outlook_embed, "fields", None):
        try:
            fit_embed(outlook_embed)
            follow = DiscordWebhook(url=webhook_url, rate_limit_retry=True)
            follow.add_embed(outlook_embed)
            follow_resp = follow.execute()
            ok = hasattr(follow_resp, "status_code") and 200 <= follow_resp.status_code < 300
            print(f"{'✓' if ok else '⚠️ '} {coin}: Outlook & Odds post "
                  f"{'sent' if ok else 'failed (HTTP ' + str(getattr(follow_resp, 'status_code', '?')) + ')'}")
        except Exception as exc:  # the main report already went out; never fail the run over this
            print(f"⚠️  {coin}: Outlook & Odds post failed → {exc}")
    if discord_success and ate_sig is not None:
        send_ate_ping(coin, webhook_url, ate_sig)

    twitter_success = False
    tweet_symbols   = {s.upper() for s in (config.get("tweet_report_symbols") or [])}
    if twitter_clients and bool(config.get("post_reports_to_x", True)) and coin.upper() in tweet_symbols:
        if os.getenv("FORCE_FULL_REPORT") == "true" and not bool(config.get("tweet_on_force", True)):
            print(f"🛑 {coin}: Skipping X tweet on FORCE (tweet_on_force=False in config)")
        else:
            tweet_time = now_est.strftime("%I:%M%p").lstrip("0")
            tweet = (
                f"📊 ${coin} {tweet_time}\n"
                f"💰 {_fmt_px(price)} ({change_24h:+.2f}%)\n"
                f"🧭 {condition}\n"
                f"🎯 {pos_out['headline']} (HTF heuristic {position_confidence}/100)\n"
                f"⚡ {scalp_out['headline']} (setup heuristic {scalper_confidence}/100)\n"
                f"1H:{bias_1h['bias']} 15m:{bias_15m['bias']} 5m:{bias_5m['bias']}\n"
                f"{tweet_hashtags(coin)}"
            )
            tweet_text      = trim_to_277(tweet)
            chart_path      = build_tweet_chart_image(coin, df_daily, df_4h, hourly, df_15m)
            twitter_success = upload_media_and_tweet(coin, tweet_text, chart_path)

    return discord_success or twitter_success


def send_ate_ping(coin: str, webhook_url: str, sig: Dict[str, Any]) -> bool:
    """ATE Indicator Alert: a separate @mention post on the day the ATE signal flips or changes size a lot.
    Never raises. Saves the new baseline in state only after the ping (if any) went out."""
    try:
        if not bool(config.get("ate_ping_enabled", True)):
            return False
        step = float(config.get("ate_ping_size_change", 0.10))
        raw_id = os.getenv("DISCORD_PING_USER_ID") or str(config.get("ate_ping_user_id") or "")
        user_id = ate_signal.ping_user_id(raw_id)
        plan = ate_signal.plan_ping(state, sig, step, user_id)
        if plan is None:
            return False
        if plan["content"]:
            if not user_id:
                print("⚠️  ATE Indicator Alert: DISCORD_PING_USER_ID not set, posting without an @mention")
            # Its own channel when DISCORD_WEBHOOK_ATE_ALERTS is set, otherwise the XRP report channel.
            url = os.getenv("DISCORD_WEBHOOK_ATE_ALERTS", "").strip() or webhook_url
            hook = DiscordWebhook(
                url=url, rate_limit_retry=True, content=plan["content"],
                allowed_mentions={"parse": [], "users": [user_id] if user_id else []},
            )
            resp = hook.execute()
            if not (hasattr(resp, "status_code") and 200 <= resp.status_code < 300):
                print(f"⚠️  {coin}: ATE Indicator Alert failed (HTTP {getattr(resp, 'status_code', '?')}), will retry next run")
                return False
            print(f"✓ {coin}: ATE Indicator Alert sent ({plan.get('kind')})")
        state[ate_signal.PING_STATE_KEY] = plan["record"]
        return bool(plan["content"])
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️  {coin}: ATE Indicator Alert skipped → {exc}")
        return False


def report_due(state: dict, now_utc: datetime, min_interval_minutes: float, manual_force: bool) -> tuple[bool, str]:
    """Whether a triggered run should post a full report.

    cron-job.org may fire more often than reports should go out; this caps posting to one report per
    `min_interval_minutes`. A manual run with the `force` box ticked always posts.
    """
    if manual_force or min_interval_minutes <= 0:
        return True, "forced by hand" if manual_force else "no minimum interval"
    last = state.get("last_full_report_utc")
    if not last:
        return True, "no previous report recorded"
    try:
        last_dt = datetime.fromisoformat(str(last).replace("Z", "+00:00"))
    except ValueError:
        return True, "unreadable last-report time"
    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=timezone.utc)
    minutes = (now_utc - last_dt).total_seconds() / 60
    if minutes < min_interval_minutes:
        return False, f"last report {minutes:.0f} min ago (< {min_interval_minutes:.0f} min)"
    return True, f"last report {minutes:.0f} min ago"


if __name__ == "__main__":
    print("=" * 60)
    print(f"🚀 XRP MARKET REPORT BOT — {now_est.strftime('%I:%M %p %Z')}")
    print("=" * 60)

    github_event = os.getenv("GITHUB_EVENT_NAME", "")
    is_forced    = os.getenv("FORCE_FULL_REPORT") == "true"
    is_scheduled = github_event == "schedule"

    surge_only = os.getenv("RUN_MODE", "").strip().lower() == "surge"
    if surge_only:
        is_scheduled = False
        is_forced    = False

    if not github_event:
        scheduled_hours = config.get("scheduled_hours_est", DEFAULT_CONFIG["scheduled_hours_est"])
        is_scheduled = now_est.hour in scheduled_hours or (now_est.hour - 1) % 24 in scheduled_hours

    coins_to_process = ["XRP"]

    manual_force = os.getenv("MANUAL_FORCE", "").strip().lower() == "true"
    try:
        min_interval = float(os.getenv("REPORT_MIN_INTERVAL_MINUTES", "110"))
    except ValueError:
        min_interval = 110.0
    report_allowed = True
    if is_forced and not surge_only:
        report_allowed, why = report_due(state, datetime.now(timezone.utc), min_interval, manual_force)
        print(f"Report interval check: {'POST' if report_allowed else 'SKIP'} ({why})")

    print(f"GITHUB_EVENT={github_event!r} | mode={'surge' if surge_only else 'report'} | forced={is_forced} | scheduled={is_scheduled}")
    # Report configuration status without exposing the secret itself.
    print(
        "CryptoCompare API key: "
        + ("configured (value hidden)" if os.getenv("CRYPTOCOMPARE_API_KEY", "").strip() else "MISSING")
    )
    print(f"coins={coins_to_process} (count={len(coins_to_process)})")
    print("-" * 60)

    _ensure(state, "news_posted", default={})

    for coin in coins_to_process:
        print(f"\n[{coin}]")
        try:
            if surge_only:
                minute_df = fetch_histominute(coin, aggregate=1, limit=60)
                small = _cc_to_ohlcv_df(_fetch_histohour_raw(coin, limit=3)) if minute_df is None else None
                hourly = small.set_index("timestamp") if (small is not None and not small.empty) else None
                if hourly is None:
                    cb = fetch_coinbase_hourly(coin, lookback_hours=6, tsym="USD")
                    if cb is not None and not cb.empty:
                        hourly = cb.set_index("timestamp")[["open", "high", "low", "close", "volume"]]
                if minute_df is None and hourly is None:
                    print(f"⚠️  {coin}: No data, skipping")
                    continue
                is_surge, surge_pct, price, direction = check_surge(coin, hourly, minute_df)
                if is_surge:
                    send_surge_alert(coin, surge_pct, price, direction)
                else:
                    print(f"  {coin}: {surge_pct:+.2f}% (1h)")
                continue

            hourly, df_4h, df_daily = fetch_data(coin)
            if hourly is None or hourly.empty:
                print(f"⚠️  {coin}: No data, skipping")
                continue

            is_surge, surge_pct, price, direction = check_surge(coin, hourly)
            if is_surge:
                send_surge_alert(coin, surge_pct, price, direction)

            if (is_forced or is_scheduled) and report_allowed:
                if send_report(coin, hourly, df_4h, df_daily):
                    state["last_full_report_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

        except Exception as e:
            print(f"❌ {coin}: Unexpected error → {e}")
            import traceback
            traceback.print_exc()

    if (is_forced or is_scheduled) and not surge_only and report_allowed:
        if bool(config.get("enable_news", False)):
            print("\n[NEWS — OPTIONAL INTEGRATION]")
            try:
                articles = fetch_news(coins_to_process)
                print(f"✓ News: fetched {len(articles)} articles (after domain filter + dedup)")
                post_news_to_discord(articles)
            except Exception as e:
                print(f"❌ News fetch/post failed → {e}")
                import traceback
                traceback.print_exc()
        else:
            print("\n[NEWS] Disabled by config (enable_news=false); market report only.")

    try:
        with open(SURGE_STATE_FILE, "w") as f:
            json.dump(surge_state, f, indent=2, sort_keys=True)
        if not surge_only:
            with open(STATE_FILE, "w") as f:
                json.dump(state, f, indent=2)
        print("\n✓ State saved successfully")
    except Exception as e:
        print(f"⚠️  Failed to save state: {e}")

    print("✓ Run complete — XRP Market Report Bot: ONLINE")
