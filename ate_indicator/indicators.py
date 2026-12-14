"""Indicators. Every function is causal: the value at bar t uses data up to and including bar t's close."""
from __future__ import annotations

import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100.0).where(up.notna())


def macd(close: pd.Series, fast=12, slow=26, signal=9):
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    return line, sig


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift()
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def supertrend_dir(df: pd.DataFrame, n=10, mult=3.0) -> pd.Series:
    a = atr(df, n).to_numpy()
    h, l, c = df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()
    mid = (h + l) / 2
    ub, lb = mid + mult * a, mid - mult * a
    fub, flb = np.full(len(c), np.nan), np.full(len(c), np.nan)
    d = np.zeros(len(c))
    for i in range(len(c)):
        if np.isnan(a[i]):
            continue
        if i == 0 or np.isnan(fub[i - 1]):
            fub[i], flb[i], d[i] = ub[i], lb[i], 1
            continue
        fub[i] = ub[i] if (ub[i] < fub[i - 1] or c[i - 1] > fub[i - 1]) else fub[i - 1]
        flb[i] = lb[i] if (lb[i] > flb[i - 1] or c[i - 1] < flb[i - 1]) else flb[i - 1]
        if d[i - 1] == 1:
            d[i] = -1 if c[i] < flb[i] else 1
        else:
            d[i] = 1 if c[i] > fub[i] else -1
    return pd.Series(d, index=df.index)


def efficiency_ratio(close: pd.Series, n: int) -> pd.Series:
    """Kaufman: net move / sum of absolute moves. 1 = clean trend, 0 = chop."""
    net = (close - close.shift(n)).abs()
    path = close.diff().abs().rolling(n, min_periods=n).sum()
    return (net / path.replace(0, np.nan)).fillna(0)


def zscore(s: pd.Series, n: int, minp: int | None = None) -> pd.Series:
    minp = minp or max(10, n // 3)
    m = s.rolling(n, min_periods=minp).mean()
    sd = s.rolling(n, min_periods=minp).std()
    return (s - m) / sd.replace(0, np.nan)


# ----------------------------------------------------------------------------------------------
# The custom indicator: XRP Pressure Index (XPI)
# ----------------------------------------------------------------------------------------------
def xpi_components(df: pd.DataFrame, trend_len: int = 30, bars_per_day: int = 1) -> pd.DataFrame:
    """Four components, each squashed to roughly [-1, 1].

    T  trend quality   : how far price sits above/below its EMA, in ATR units, times Kaufman efficiency.
                         Strong only when the move is clean, near zero in chop.
    F  order flow      : z-score of the share of volume that was aggressive market BUYS (taker buy / total).
                         Rising = buyers lifting offers, the closest free proxy to exchange flow.
    C  crowding        : contrarian on funding. 3-day funding sum vs its 90-day history. When longs are paying
                         unusually high funding the trade is crowded, so this pulls the score DOWN (and up when
                         shorts are crowded). Only bites when the z-score is beyond 1.
    O  positioning     : open-interest change with price direction. Price up with OI up = new longs (confirms),
                         price down with OI up = new shorts (bearish). OI falling = covering, weak signal.
    """
    c = df["close"]
    e = ema(c, trend_len)
    a = atr(df, 14)
    er = efficiency_ratio(c, trend_len)
    T = np.tanh(((c - e) / a) / 2.0) * er * 2.0  # er rarely exceeds 0.5, so rescale
    T = T.clip(-1, 1)

    vol = df["volume"].replace(0, np.nan)
    buy_share = (df["taker_buy_base"] / vol).clip(0, 1)
    F = np.tanh(ema(zscore(buy_share, 30 * bars_per_day), 5 * bars_per_day) / 1.5)

    fund = df["funding"]
    f3 = fund.rolling(3 * bars_per_day, min_periods=1).sum()
    fz = zscore(f3, 90 * bars_per_day)
    excess = np.sign(fz) * (fz.abs() - 1).clip(lower=0)
    C = -np.tanh(excess)

    oi = df["oi"]
    if oi.notna().sum() > 60:
        oich = np.log(oi.where(oi > 0)).diff(3 * bars_per_day)
        pch = np.log(c).diff(3 * bars_per_day)
        oz = zscore(oich, 60 * bars_per_day)
        O = np.tanh(oz.clip(lower=0) / 1.5) * np.sign(pch)  # only rising OI carries direction
    else:
        O = pd.Series(np.nan, index=df.index)

    return pd.DataFrame({"T": T, "F": F, "C": C, "O": O}).fillna({"C": 0.0, "O": 0.0, "F": 0.0})


def xpi(df: pd.DataFrame, w=(0.5, 0.2, 0.15, 0.15), trend_len: int = 30, bars_per_day: int = 1,
        comps: pd.DataFrame | None = None) -> pd.Series:
    comps = xpi_components(df, trend_len, bars_per_day) if comps is None else comps
    w = np.asarray(w, float)
    score = comps["T"] * w[0] + comps["F"] * w[1] + comps["C"] * w[2] + comps["O"] * w[3]
    score = score / w.sum()
    return score.where(comps["T"].notna())
