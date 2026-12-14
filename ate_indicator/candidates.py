"""Round 2 candidate indicators. Each returns a target position in [-1, 1] at the bar close.
Fractional positions mean partial size (never leverage), so the comparison with the +1/0/-1 benchmarks stays fair.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import indicators as ind
from . import strategies as S


# ---------------------------------------------------------------------------- building blocks
def tsmom(close: pd.Series, horizons=(10, 20, 40, 80, 160)) -> pd.Series:
    """Time-series momentum vote: average sign of the return over several lookbacks, -1..+1."""
    votes = [np.sign(close / close.shift(h) - 1) for h in horizons]
    out = pd.concat(votes, axis=1).mean(axis=1)
    return out.where(close.shift(max(horizons)).notna(), 0.0)


def vol_scale(close: pd.Series, target: float, ppy: int = 365, span: int = 30) -> pd.Series:
    """Size so that expected annual volatility is about `target`, never above 1x."""
    rv = close.pct_change().ewm(span=span, min_periods=span).std() * np.sqrt(ppy)
    return (target / rv).clip(upper=1.0).fillna(0.0)


def funding_z(df: pd.DataFrame, bpd: int = 1) -> pd.Series:
    f3 = df["funding"].rolling(3 * bpd, min_periods=1).sum()
    return ind.zscore(f3, 90 * bpd).fillna(0.0)


def oi_z(df: pd.DataFrame, bpd: int = 1, k: int = 3) -> pd.Series:
    oi = df["oi"]
    if oi.notna().sum() < 60:
        return pd.Series(0.0, index=df.index)
    return ind.zscore(np.log(oi.where(oi > 0)).diff(k * bpd), 60 * bpd).fillna(0.0)


def crowd_filter(pos: pd.Series, fz: pd.Series, thr: float, cut: float) -> pd.Series:
    """Shrink longs when longs pay unusually high funding, shrink shorts when shorts do."""
    p = pos.copy()
    p[(p > 0) & (fz > thr)] *= cut
    p[(p < 0) & (fz < -thr)] *= cut
    return p


def consensus(df: pd.DataFrame) -> pd.Series:
    """Average vote of the classic trend signals at textbook settings."""
    votes = [S.s_macd(df), S.s_ma_cross(df, 20, 100), S.s_donchian(df, 20, 10), S.s_supertrend(df, 10, 3.0),
             tsmom(df["close"])]
    return pd.concat(votes, axis=1).fillna(0).mean(axis=1)


# ---------------------------------------------------------------------------- candidates
def c_tsmom(df, **_):
    return tsmom(df["close"])


def c_tsmom_vol(df, target=0.6, **_):
    return tsmom(df["close"]) * vol_scale(df["close"], target)


def c_tsmom_crowd(df, thr=1.5, cut=0.0, **_):
    return crowd_filter(tsmom(df["close"]), funding_z(df), thr, cut)


def c_xpi_ensemble(df, bars_per_day=1, **_):
    """XPI with every one of its settings averaged instead of picking one."""
    grid = S.STRATEGIES["XPI (custom)"][1]
    comps = {tl: ind.xpi_components(df, tl, bars_per_day) for tl in {g["trend_len"] for g in grid}}
    ps = [S.s_xpi(df, **g, bars_per_day=bars_per_day, _comps=comps) for g in grid]
    return pd.concat(ps, axis=1).mean(axis=1)


def c_consensus(df, **_):
    return consensus(df)


def c_consensus_plus(df, target=0.8, thr=1.5, cut=0.0, short_gate=True, **_):
    """Consensus trend vote, trimmed when funding shows a crowded side, sized by volatility.
    Shorts only count when open interest is rising (new shorts opening), not on quiet drift."""
    p = consensus(df)
    p = crowd_filter(p, funding_z(df), thr, cut)
    if short_gate:
        oz = oi_z(df)
        p = p.where((p >= 0) | (oz > 0) | (df["oi"].isna()), 0.0)
    return p * vol_scale(df["close"], target)


CANDIDATES = {
    "TSMOM": (c_tsmom, [{}]),
    "TSMOM vol-sized": (c_tsmom_vol, [dict(target=t) for t in (0.5, 0.8)]),
    "TSMOM + crowding": (c_tsmom_crowd, [dict(thr=t, cut=c) for t in (1.0, 1.5, 2.0) for c in (0.0, 0.5)]),
    "XPI ensemble": (c_xpi_ensemble, [{}]),
    "Consensus": (c_consensus, [{}]),
    "Consensus+": (c_consensus_plus, [dict(target=t, thr=h) for t in (0.6, 1.0) for h in (1.5, 2.0)]),
}


# ---------------------------------------------------------------------------- round 2
# Lessons from round 1 (development data only): shorting XRP lost money for almost every signal, and
# volatility sizing hurt because XRP's gains come in short, violent high-volatility pumps.
def _xpi_ens_cached(df):
    key = (id(df), len(df), float(df["close"].iloc[0]), float(df["close"].iloc[-1]), str(df.index[-1]))
    if _xpi_ens_cached.key != key:
        _xpi_ens_cached.key, _xpi_ens_cached.val = key, c_xpi_ensemble(df)
    return _xpi_ens_cached.val


_xpi_ens_cached.key, _xpi_ens_cached.val = None, None


def squeeze(df, thr=1.5, hold=10):
    """Shorts crowded (funding far below normal) -> go long for `hold` bars to catch the squeeze."""
    trig = (funding_z(df) < -thr).astype(float)
    return trig.rolling(hold, min_periods=1).max()


def breakout_flow(df, n=20, m=4.0, **_):
    """Long when price closes above its n-day high on heavy, buyer-led volume.
    Exit on a chandelier stop: close falls m ATRs below the highest close since entry."""
    c, h = df["close"].to_numpy(), df["high"].rolling(n).max().shift(1).to_numpy()
    vz = ind.zscore(np.log(df["volume"].replace(0, np.nan)), 60).to_numpy()
    bz = ind.zscore(df["taker_buy_base"] / df["volume"].replace(0, np.nan), 60).to_numpy()
    a = ind.atr(df, 14).to_numpy()
    pos = np.zeros(len(c))
    inpos, peak = False, 0.0
    for i in range(len(c)):
        if not inpos:
            if c[i] > h[i] and vz[i] > 0.5 and bz[i] > 0:
                inpos, peak = True, c[i]
        else:
            peak = max(peak, c[i])
            if c[i] < peak - m * a[i]:
                inpos = False
        pos[i] = 1.0 if inpos else 0.0
    return pd.Series(pos, index=df.index)


def c_xpi_ens_longbias(df, short_mult=0.0, **_):
    p = _xpi_ens_cached(df)
    return p.where(p >= 0, p * short_mult)


def c_xpi_ens_squeeze(df, thr=1.5, hold=10, short_mult=0.0, **_):
    p = _xpi_ens_cached(df)
    p = p.where(p >= 0, p * short_mult)
    return np.maximum(p, squeeze(df, thr, hold))


def c_breakout_flow(df, n=20, m=4.0, **_):
    return breakout_flow(df, n, m)


CANDIDATES.update({
    "XPI ens long-bias": (c_xpi_ens_longbias, [dict(short_mult=s) for s in (0.0, 0.5)]),
    "XPI ens + squeeze": (c_xpi_ens_squeeze, [dict(thr=t, hold=h) for t in (1.0, 1.5) for h in (5, 10)]),
    "Breakout + flow": (c_breakout_flow, [dict(n=n, m=m) for n in (20, 55) for m in (3.0, 5.0)]),
})


# ---------------------------------------------------------------------------- round 3
def c_xpi_ens_wide(df, short_mult=0.0, **_):
    """Broader XPI ensemble: 5 trend lengths x 3 thresholds x 3 weight sets, averaged. Long-biased."""
    comps = {tl: ind.xpi_components(df, tl, 1) for tl in (10, 20, 30, 50, 80)}
    ps = [S.s_xpi(df, w=w, trend_len=tl, thr=t, _comps=comps)
          for tl in comps for t in (0.1, 0.2, 0.3) for w in S.XPI_WEIGHTS]
    p = pd.concat(ps, axis=1).mean(axis=1)
    return p.where(p >= 0, p * short_mult)


def c_xpi_ens_macd(df, short_mult=0.0, **_):
    """Half XPI ensemble, half MACD(12,26,9), long-biased."""
    p = 0.5 * _xpi_ens_cached(df) + 0.5 * S.s_macd(df)
    return p.where(p >= 0, p * short_mult)


CANDIDATES.update({
    "XPI ens wide": (c_xpi_ens_wide, [dict(short_mult=s) for s in (0.0, 0.5)]),
    "XPI ens + MACD": (c_xpi_ens_macd, [dict(short_mult=s) for s in (0.0, 0.5)]),
})


# ---------------------------------------------------------------------------- round 3: Adaptive Regime Trend
# Built from the analysis of why MACD and Donchian win (reports/why_winners_win.txt):
#  - nearly all profit comes from a few huge trend legs; winners must be held at full size and given room
#  - about 70% of days are chop, where every trend signal bleeds; the edge is losing less there
#  - Donchian's shorts paid in bear trends (price under the 200-day average); shorts elsewhere lost
def adaptive_regime_trend(df, n=20, m=4.0, er_min=0.25, **_):
    c = df["close"]
    hi = df["high"].rolling(n).max().shift(1).to_numpy()
    lo = df["low"].rolling(n).min().shift(1).to_numpy()
    ma200 = ind.sma(c, 200).to_numpy()
    er = ind.efficiency_ratio(c, 30).to_numpy()
    a = ind.atr(df, 14).to_numpy()
    fz = funding_z(df).to_numpy()
    cv = c.to_numpy()
    pos = np.zeros(len(cv))
    p, ext = 0, 0.0
    for i in range(len(cv)):
        if np.isnan(a[i]) or np.isnan(hi[i]):
            continue
        trending = er[i] > er_min
        if p == 1:
            ext = max(ext, cv[i])
            if cv[i] < ext - m * a[i]:
                p = 0
        elif p == -1:
            ext = min(ext, cv[i])
            if cv[i] > ext + m * a[i]:
                p = 0
        if p == 0:
            if cv[i] > hi[i] and trending:
                p, ext = 1, cv[i]
            elif (cv[i] < lo[i] and trending and not np.isnan(ma200[i]) and cv[i] < ma200[i]
                  and fz[i] > -1.5):          # no new shorts into crowded-short funding
                p, ext = -1, cv[i]
        pos[i] = p
    return pd.Series(pos, index=df.index)


CANDIDATES.update({
    "Adaptive Regime Trend": (adaptive_regime_trend,
                              [dict(n=n, m=m, er_min=e) for n in (20, 55) for m in (3.0, 5.0) for e in (0.2, 0.3)]),
})


def adaptive_trend_ensemble(df, full_size=True, **_):
    """Adaptive Trend Ensemble (ATE).
    Votes from the two winners across their whole setting range (8 Donchian channels, 6 MACDs), so no single
    lookback has to be picked. Shorts only count in a bear regime (price under its 200-day average), where
    Donchian's shorts made money; elsewhere short votes are ignored. full_size: go all-in once most votes
    agree (holds big trend legs at full size); otherwise size by the share of votes."""
    votes = [S.s_donchian(df, **p) for p in S.STRATEGIES["Donchian"][1]] + \
            [S.s_macd(df, **p) for p in S.STRATEGIES["MACD"][1]]
    v = pd.concat(votes, axis=1).fillna(0)
    bear = df["close"] < ind.sma(df["close"], 200)
    v = v.where(v >= 0, v.mul(bear, axis=0))          # drop short votes outside bear regime
    score = v.mean(axis=1)
    if full_size:
        return np.sign(score).where(score.abs() > 0.5, 0.0)
    return score


CANDIDATES.update({
    "Adaptive Trend Ensemble": (adaptive_trend_ensemble, [dict(full_size=f) for f in (True, False)]),
})
