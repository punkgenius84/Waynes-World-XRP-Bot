# ATE m+v spec and backtest sheet

_Generated from `ate_spec.py`. Numbers come from the xrp-indicator research reports._

## 🧠 ATE m+v: what it is

**ATE market+vol** (Adaptive Trend Ensemble with a BTC market filter and volatility sizing) is a daily trend-following indicator for **XRP spot**. It says either **LONG** (with a size from 0 to 100% of a full position) or **FLAT** (no position). It never shorts and never uses leverage.

**⏱️ Timeframe**

**Daily (1D) candles only.** The signal is set on the UTC daily close and can change at most once a day. It is not built or tested for minute or hour charts.

**🪙 Market**

XRP spot, long or flat. Built and tested on Binance XRPUSDT daily data. The bot reads Coinbase daily closes (CryptoCompare as backup). Not for futures or perps.

**⚙️ How it decides**

1. **12 trend votes:** 6 Donchian breakout settings + 6 MACD settings. A down vote only counts while XRP is below its 200-day average.
2. **BTC filter:** longs only while BTC is above its 200-day average.
3. **Vol sizing:** size = target ÷ XRP's 30-day volatility, capped at 100%. Wild markets get a smaller position.
4. **Self-tuning:** 6 versions (full or partial size × 40/60/80% vol target). Every 90 days since Jan 5 2022 it switches to the version with the best risk-adjusted return over the previous 730 days.

**📍 Where to see it**

The **XRP Outlook & Odds** post in every XRP report, an @ ping on the day it flips, and a TradingView Pine Script version for 1D BINANCE:XRPUSDT charts.

## 🧪 How it was tested

**📅 Test period**

**Jan 5 2022 to Dec 13 2026**, about 4.9 years of daily candles.

**🔁 Walk-forward**

Each 90-day stretch was traded with settings picked only from the 730 days before it, so no stretch was scored with settings that saw its own data.

**💸 Costs**

**0.10% fee + 0.05% slippage per side** (0.15%) on every position change. The perp test also paid funding.

**⚖️ Compared against**

MACD, RSI, Bollinger Bands, Donchian, Supertrend and MA cross, each with its own walk-forward picks and the same costs, plus buy & hold.

**🎲 Luck test**

Block bootstrap (20-day blocks, 2,000 reshuffles of the test history). The % is how often ATE's risk-adjusted return (Sharpe) still beat the best standard indicator. The pass bar is **90%**.

**🔒 Freeze**

The design was frozen on Dec 14 2026 (code hashes saved) before the 12-coin test below was run, once.

## 📈 XRP results (spot, the version in use)

**Full test, Jan 2022 to Dec 13 2026**

**ATE m+v:** +274.4%, max drop -18.0%, Sharpe 1.20
32 trades, 34.4% winning trades, in the market 30.4% of days, luck test **98%**
**MACD** (best standard): +137.6%, max drop -60.3%, Sharpe 0.56, 79 trades
**Buy & hold:** -4.5%, max drop -79.3%

**Last year only, Dec 14 2025 to Dec 13 2026 (held back until the design was frozen)**

**ATE m+v:** +15.0%, max drop -7.3%, Sharpe 0.94
**MACD:** -11.3%, max drop -31.2%
**Buy & hold:** -61.2%, max drop -68.7%

**How it makes money**

About 1 trade in 3 wins. It loses small on false starts, holds the big trends, and sits flat about 70% of the time.

**Read this honestly**

XRP data from 2022 to Dec 2025 was looked at while the indicator was designed, so the full-test XRP numbers flatter it. The held-back year and the 12-coin test below are the clean checks.

## 🔀 Perp version (tested, not used)

**XRP perp, long or short, Jan 2022 to Dec 13 2026**

+265.0%, max drop -34.6%, Sharpe 1.02, 63 trades, 33.3% wins, in the market 40.7%, luck test 90%
Best standard (Donchian): +164.3%, max drop -76.2%, Sharpe 0.62
Last year only: +55.1%, max drop -10.8% (Donchian +46.6%)

**12-coin clean test, perp**

+57%, max drop -30%, Sharpe 0.51 vs RSI -1%, max drop -55%, Sharpe 0.18. Luck test **64%**: it **failed** the 90% bar.

**Why spot was chosen**

Spot passed the luck test on XRP and on the 12 clean coins. The perp version failed on the clean coins, had bigger drops, and adds funding costs and liquidation risk.

## 🧊 12-coin clean test (spot)

12 coins that were never looked at while the indicator was designed, tested once after it was frozen. "Best standard" means the standard indicator with the best Sharpe on that coin. Equal weight across ADA, LINK, LTC, DOGE, BNB, TRX, ATOM, XLM, BCH, ETC, DOT and AVAX, Jan 2022 (later for newer coins) to Dec 13 2026.

**Pooled result**

**ATE m+v:** +48%, max drop -24%, Sharpe 0.57, luck test **90%** (passed)
**Donchian** (best standard): +1%, max drop -53%, Sharpe 0.15
**MACD:** -28%, max drop -65%   **Buy & hold:** -60%, max drop -79%
More money than MACD on 12 of 12 coins, and than Donchian on 9 of 12.

**Each coin, spot (1/2)**

**AVAX** (from Sep 2022): +156.4%, max drop -33.0%, 36 trades, 19% wins. Best standard Supertrend +102.0%, holding -65.3%
**DOGE**: +87.4%, max drop -24.3%, 30 trades, 20% wins. Best standard RSI +176.5%, holding -71.6%
**XLM**: +80.7%, max drop -24.4%, 43 trades, 21% wins. Best standard Donchian +26.8%, holding -55.8%
**DOT** (from Aug 2022): +76.2%, max drop -33.9%, 33 trades, 24% wins. Best standard MACD -26.1%, holding -93.4%
**TRX**: +61.1%, max drop -22.3%, 34 trades, 47% wins. Best standard MA cross +162.1%, holding +264.2%
**BNB**: +60.5%, max drop -36.1%, 33 trades, 18% wins. Best standard Donchian +60.9%, holding -11.4%

**Each coin, spot (2/2)**

**ADA**: +25.6%, max drop -38.9%, 47 trades, 15% wins. Best standard Bollinger -6.3%, holding -90.6%
**LINK**: +12.1%, max drop -45.3%, 40 trades, 20% wins. Best standard Supertrend +29.4%, holding -69.2%
**BCH**: +10.1%, max drop -47.9%, 46 trades, 22% wins. Best standard Donchian -10.6%, holding -56.3%
**ETC**: +0.7%, max drop -28.5%, 35 trades, 17% wins. Best standard Donchian +47.8%, holding -85.5%
**ATOM**: -25.3%, max drop -33.3%, 28 trades, 21% wins. Best standard Donchian -47.1%, holding -97.7%
**LTC**: -30.0%, max drop -48.4%, 42 trades, 17% wins. Best standard RSI +9.9%, holding -72.7%

**Where it lost**

**LTC -30.0%** and **ATOM -25.3%** lost money, and ETC was flat (+0.7%). On 6 coins the best standard indicator (by Sharpe) made more money (LINK, LTC, DOGE, BNB, TRX, ETC), and holding TRX beat everything. Its edge is steadier results with smaller drops across many coins, not winning every coin. Single coins rarely reach the 90% luck bar on their own; the pooled test is the real check.

**Without the add-ons**

The plain ensemble without the BTC filter and vol sizing did not hold up (spot +18%, perp -31%), so those two parts carry the edge.

## ⚠️ Limits

**What this is**

A backtest. The signal has only been live since Dec 14 2026. **Past results do not predict future results.**

**What it is not**

Not for intraday, minute or hour charts. Not for futures, perps or leverage. Not a trade bot: it never places orders.

**Not financial advice**

Research and education only. Do your own research and size your own risk.
