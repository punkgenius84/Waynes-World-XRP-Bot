"""Round 4 designs (Dec 14 2026). Developed on XRP (holdout year cut), BTC, ETH, SOL only.
Builds on the Adaptive Trend Ensemble (ATE): size it by volatility, and gate it by the whole market's trend."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from . import indicators as ind
from .candidates import CANDIDATES, adaptive_trend_ensemble

DATA = Path(__file__).resolve().parent.parent / "data"
_btc_cache: dict = {}


def _btc_close(index) -> pd.Series:
    """BTC daily close on the given dates (market leader). Causal: same-day close only."""
    if "s" not in _btc_cache:
        p = DATA / "btcusdt_1d.csv"
        _btc_cache["s"] = pd.read_csv(p, index_col=0, parse_dates=True)["close"]
    return _btc_cache["s"].reindex(index).ffill()


def vol_scale(df, target: float, win: int = 30) -> pd.Series:
    vol = df["close"].pct_change().rolling(win).std() * np.sqrt(365)
    return (target / vol).clip(upper=1.0).fillna(0.0)


def ate_vol(df, full_size=True, target=0.6, **_):
    """ATE sized down when the coin is wilder than `target` annual volatility (never above 1x)."""
    return adaptive_trend_ensemble(df, full_size) * vol_scale(df, target)


def market_gate(df, pos: pd.Series) -> pd.Series:
    """Longs only while BTC is above its 200-day average; shorts only while it is below."""
    b = _btc_close(df.index)
    up = b > ind.sma(b, 200)
    return pos.where(pos <= 0, pos * up).where(pos >= 0, pos * ~up)


def ate_market(df, full_size=True, **_):
    return market_gate(df, adaptive_trend_ensemble(df, full_size))


def ate_market_vol(df, full_size=True, target=0.6, **_):
    return market_gate(df, adaptive_trend_ensemble(df, full_size)) * vol_scale(df, target)


R4 = {
    "ATE vol-sized": (ate_vol, [dict(full_size=f, target=t) for f in (True, False) for t in (0.4, 0.6, 0.8)]),
    "ATE market-gated": (ate_market, [dict(full_size=f) for f in (True, False)]),
    "ATE market+vol": (ate_market_vol, [dict(full_size=f, target=t) for f in (True, False) for t in (0.4, 0.6, 0.8)]),
}
CANDIDATES.update(R4)
