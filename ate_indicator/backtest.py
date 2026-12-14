"""Backtest engine, metrics and walk-forward test.

Timing: a position decided at bar t's close earns bar t+1's return. Fees are charged on every change
in position. In perp mode longs pay and shorts receive the funding paid during the bar they hold.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .indicators import xpi_components
from .strategies import DEFAULTS, STRATEGIES


@dataclass
class Mode:
    name: str
    allow_short: bool
    fee: float          # per side, as a fraction (0.001 = 0.10%)
    slippage: float     # per side
    pay_funding: bool


MODES = {
    "spot": Mode("Spot long/flat", False, 0.0010, 0.0005, False),
    "perp": Mode("Perp long/short", True, 0.0005, 0.0005, True),
}


def run_positions(df: pd.DataFrame, pos: pd.Series, mode: Mode) -> pd.Series:
    pos = pos.reindex(df.index).fillna(0).astype(float)
    if not mode.allow_short:
        pos = pos.clip(lower=0)
    held = pos.shift(1).fillna(0)                    # position during bar t was set at close t-1
    r = df["close"].pct_change().fillna(0)
    if "gap" in df:                                   # no return across a hole in the data
        r = r.where(~df["gap"].astype(bool), 0.0)
    cost = (mode.fee + mode.slippage) * pos.diff().abs().shift(1).fillna(0)
    ret = held * r - cost
    if mode.pay_funding:
        ret = ret - held * df["funding"].fillna(0)
    return ret


def trade_stats(ret: pd.Series, held: pd.Series) -> tuple[int, float]:
    """Number of round trips and share of them that made money (fees included)."""
    h = np.sign(held.to_numpy())
    rv = ret.to_numpy()
    trades, wins = 0, 0
    cur, acc = 0.0, 1.0
    for i in range(len(h)):
        if h[i] != cur:
            if cur != 0:
                trades += 1
                wins += acc > 1
            cur, acc = h[i], 1.0
        if h[i] != 0:
            acc *= 1 + rv[i]
    if cur != 0:
        trades += 1
        wins += acc > 1
    return trades, (wins / trades if trades else float("nan"))


def metrics(ret: pd.Series, held: pd.Series, periods_per_year: float) -> dict:
    ret = ret.fillna(0)
    eq = (1 + ret).cumprod()
    years = len(ret) / periods_per_year
    total = eq.iloc[-1] - 1 if len(eq) else 0
    cagr = eq.iloc[-1] ** (1 / years) - 1 if years > 0 and eq.iloc[-1] > 0 else -1
    dd = (eq / eq.cummax() - 1).min()
    sd = ret.std()
    sharpe = ret.mean() / sd * np.sqrt(periods_per_year) if sd > 0 else 0.0
    dn = ret[ret < 0].std()
    sortino = ret.mean() / dn * np.sqrt(periods_per_year) if dn and dn > 0 else 0.0
    n, win = trade_stats(ret, held)
    return {
        "Total return %": 100 * total,
        "CAGR %": 100 * cagr,
        "Max drawdown %": 100 * dd,
        "Sharpe": sharpe,
        "Sortino": sortino,
        "Calmar": (cagr / abs(dd)) if dd < 0 else np.nan,
        "Trades": n,
        "Win rate %": 100 * win if n else np.nan,
        "Time in market %": 100 * (held != 0).mean(),
    }


def _ts(x, idx):
    t = pd.Timestamp(x)
    if idx.tz is not None and t.tzinfo is None:
        t = t.tz_localize(idx.tz)
    return t


def _score(ret: pd.Series, ppy: float) -> float:
    sd = ret.std()
    return ret.mean() / sd * np.sqrt(ppy) if sd > 0 else -9.0


def _positions_for(name, fn, params, df, comps_cache, bpd):
    extra = {"bars_per_day": bpd, "_comps": comps_cache} if name.startswith("XPI") else {}
    return fn(df, **params, **extra)


def walk_forward(df: pd.DataFrame, mode: Mode, start, train_bars: int, test_bars: int, ppy: float,
                 bpd: int = 1, strategies=STRATEGIES):
    """Rolling walk-forward. For each fold every strategy picks the parameter set with the best Sharpe on
    the training window, then trades the next unseen test window with it. Test windows are stitched
    together into one out-of-sample record per strategy."""
    comps = {tl: xpi_components(df, tl, bpd) for tl in {p["trend_len"] for p in strategies["XPI (custom)"][1]}}
    # Precompute positions and returns for every parameter set (indicators are causal, so this is safe).
    cache = {}
    for name, (fn, grid) in strategies.items():
        cache[name] = []
        for p in grid:
            pos = _positions_for(name, fn, p, df, comps, bpd)
            if not mode.allow_short:
                pos = pos.clip(lower=0)
            ret = run_positions(df, pos, mode)
            cache[name].append((p, pos, ret))

    idx = df.index
    i0 = idx.searchsorted(_ts(start, idx))
    first = i0 + train_bars
    stitched = {n: pd.Series(np.nan, index=idx) for n in strategies}
    picks = []
    i = first
    while i < len(idx):
        tr = slice(i - train_bars, i)
        te = slice(i, min(i + test_bars, len(idx)))
        fold = {"test_start": idx[te.start].date(), "test_end": idx[te.stop - 1].date()}
        for name, runs in cache.items():
            p, pos, _ = max(runs, key=lambda x: _score(x[2].iloc[tr], ppy))
            if i == first:
                stitched[name].iloc[i - 1] = pos.iloc[i - 1]   # what it would hold going into the test
            stitched[name].iloc[te] = pos.iloc[te].to_numpy()
            fold[name] = dict(p) if p else "-"
        picks.append(fold)
        i += test_bars
    # Re-run the stitched position path so a parameter switch at a fold boundary pays its fee too.
    out_ret, out_held = {}, {}
    sub = df.iloc[first - 1:]
    for name, sp in stitched.items():
        sp = sp.iloc[first - 1:]
        r = run_positions(sub, sp, mode)
        out_ret[name] = r.iloc[1:]
        out_held[name] = sp.shift(1).iloc[1:].clip(lower=None if mode.allow_short else 0)
    return out_ret, out_held, picks


def fixed_params(df: pd.DataFrame, mode: Mode, start, bpd: int = 1):
    """Textbook settings, no tuning, over the same out-of-sample period."""
    idx = df.index
    s = _ts(start, idx)
    rets, helds = {}, {}
    for name, (fn, _) in STRATEGIES.items():
        p = DEFAULTS[name]
        extra = {"bars_per_day": bpd} if name.startswith("XPI") else {}
        pos = fn(df, **p, **extra)
        if not mode.allow_short:
            pos = pos.clip(lower=0)
        r = run_positions(df, pos, mode)
        rets[name] = r[idx >= s]
        helds[name] = pos.shift(1).fillna(0)[idx >= s]
    return rets, helds


def block_bootstrap_prob(a: pd.Series, b: pd.Series, ppy: float, block: int = 20, n: int = 2000, seed: int = 7) -> float:
    """Probability that strategy a's Sharpe beats b's, resampling the same blocks of days for both
    (keeps their correlation and volatility clustering)."""
    rng = np.random.default_rng(seed)
    A, B = a.to_numpy(), b.to_numpy()
    L = len(A)
    nb = int(np.ceil(L / block))
    wins = 0
    for _ in range(n):
        starts = rng.integers(0, L - block, nb)
        ix = (starts[:, None] + np.arange(block)).ravel()[:L]
        sa, sb = A[ix], B[ix]
        ra = sa.mean() / sa.std() if sa.std() > 0 else 0
        rb = sb.mean() / sb.std() if sb.std() > 0 else 0
        wins += ra > rb
    return wins / n
