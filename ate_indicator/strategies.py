"""Strategies: each turns indicator values into a target position at each bar close.

Position values: +1 long, -1 short, 0 flat. In spot mode shorts are turned into flat by the engine.
Every strategy gets a small parameter grid of similar size, and the walk-forward picks from it using
training data only, so no strategy gets more tuning room than another.
"""
from __future__ import annotations

import itertools

import numpy as np
import pandas as pd

from . import indicators as ind


def _state_machine(long_in, long_out, short_in, short_out) -> np.ndarray:
    """Generic enter/exit loop over boolean arrays."""
    n = len(long_in)
    pos = np.zeros(n)
    p = 0
    for i in range(n):
        if p == 0:
            if long_in[i]:
                p = 1
            elif short_in[i]:
                p = -1
        elif p == 1:
            if short_in[i]:
                p = -1
            elif long_out[i]:
                p = 0
        else:
            if long_in[i]:
                p = 1
            elif short_out[i]:
                p = 0
        pos[i] = p
    return pos


def s_buyhold(df, **_):
    return pd.Series(1.0, index=df.index)


def s_rsi(df, n=14, lo=30, exit_mid=True, **_):
    r = ind.rsi(df["close"], n).to_numpy()
    hi = 100 - lo
    ex_l = r > 50 if exit_mid else r > hi
    ex_s = r < 50 if exit_mid else r < lo
    pos = _state_machine(r < lo, ex_l, r > hi, ex_s)
    pos[np.isnan(r)] = 0
    return pd.Series(pos, index=df.index)


def s_macd(df, fast=12, slow=26, signal=9, **_):
    line, sig = ind.macd(df["close"], fast, slow, signal)
    return np.sign(line - sig).fillna(0)


def s_ma_cross(df, fast=50, slow=200, **_):
    return np.sign(ind.sma(df["close"], fast) - ind.sma(df["close"], slow)).fillna(0)


def s_bollinger(df, n=20, k=2.0, **_):
    c = df["close"]
    m = ind.sma(c, n)
    sd = c.rolling(n, min_periods=n).std()
    up, lo = (m + k * sd).to_numpy(), (m - k * sd).to_numpy()
    cv, mv = c.to_numpy(), m.to_numpy()
    pos = _state_machine(cv < lo, cv > mv, cv > up, cv < mv)
    pos[np.isnan(mv)] = 0
    return pd.Series(pos, index=df.index)


def s_donchian(df, entry=20, exit=10, **_):
    c = df["close"]
    hh = df["high"].rolling(entry).max().shift(1).to_numpy()
    ll = df["low"].rolling(entry).min().shift(1).to_numpy()
    xh = df["high"].rolling(exit).max().shift(1).to_numpy()
    xl = df["low"].rolling(exit).min().shift(1).to_numpy()
    cv = c.to_numpy()
    with np.errstate(invalid="ignore"):
        pos = _state_machine(cv > hh, cv < xl, cv < ll, cv > xh)
    return pd.Series(pos, index=df.index)


def s_supertrend(df, n=10, mult=3.0, **_):
    return ind.supertrend_dir(df, n, mult)


def s_xpi(df, w=(0.5, 0.2, 0.15, 0.15), trend_len=30, thr=0.2, bars_per_day=1, _comps=None, **_):
    """Long above +thr, short below -thr, hold until the score crosses back through zero."""
    comps = _comps.get(trend_len) if _comps else None
    x = ind.xpi(df, w, trend_len, bars_per_day, comps=comps).to_numpy()
    xx = np.nan_to_num(x)
    pos = _state_machine(xx > thr, xx < 0, xx < -thr, xx > 0)
    pos[np.isnan(x)] = 0
    return pd.Series(pos, index=df.index)


def _grid(**axes):
    keys = list(axes)
    return [dict(zip(keys, v)) for v in itertools.product(*axes.values())]


# Weight sets for XPI: trend-led, balanced, flow/crowding-led. Weights = (T, F, C, O)
XPI_WEIGHTS = [(0.5, 0.2, 0.15, 0.15), (0.35, 0.25, 0.2, 0.2), (0.25, 0.25, 0.25, 0.25)]

STRATEGIES = {
    "Buy & hold": (s_buyhold, [{}]),
    "RSI": (s_rsi, _grid(n=[7, 14, 21], lo=[25, 30, 35], exit_mid=[True, False])),
    "MACD": (s_macd, [dict(fast=f, slow=s, signal=g) for f, s, g in
                      [(12, 26, 9), (8, 21, 5), (5, 35, 5), (19, 39, 9), (8, 17, 9), (24, 52, 9)]]),
    "MA cross": (s_ma_cross, [dict(fast=f, slow=s) for f, s in
                              [(10, 30), (20, 50), (20, 100), (50, 100), (50, 200), (10, 50)]]),
    "Bollinger": (s_bollinger, _grid(n=[20, 30, 50], k=[1.5, 2.0, 2.5])),
    "Donchian": (s_donchian, [dict(entry=e, exit=x) for e, x in
                              [(20, 10), (20, 5), (55, 20), (55, 10), (30, 15), (10, 5)]]),
    "Supertrend": (s_supertrend, _grid(n=[7, 10, 14], mult=[2.0, 3.0, 4.0])),
    "XPI (custom)": (s_xpi, _grid(w=XPI_WEIGHTS, trend_len=[20, 50], thr=[0.15, 0.3])),
}

# The textbook settings most people actually trade, no tuning at all.
DEFAULTS = {
    "Buy & hold": {},
    "RSI": dict(n=14, lo=30, exit_mid=False),
    "MACD": dict(fast=12, slow=26, signal=9),
    "MA cross": dict(fast=50, slow=200),
    "Bollinger": dict(n=20, k=2.0),
    "Donchian": dict(entry=20, exit=10),
    "Supertrend": dict(n=10, mult=3.0),
    "XPI (custom)": dict(w=XPI_WEIGHTS[0], trend_len=30, thr=0.2),
}
