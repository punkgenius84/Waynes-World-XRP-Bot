# ATE m+v spec and backtest sheet

_Generated from `ate_spec.py`. Numbers come from the xrp-indicator research reports._

## 🔥 Why ATE m+v stands out

🍽️ **The market bled. ATE ate.**
🐻 **While the bears feasted on everyone else, ATE ate.**
🧠 **Adaptive. Trend. Ensemble. It ATE while the market starved.**
🎯 **Hungry for trends, full on protection.**
🦈 **Others got eaten. ATE ate.**

💰 **It made money while the market bled.** On 12 coins it had never seen, it finished **+48%** while just holding them lost **-60%**. $1,000 spread across them grew to about **$1,480**; holding shrank it to about $400.

🥊 **It beat MACD on every single coin.** More money than MACD on **12 of 12** coins, and more than Donchian on 9 of 12.

🛡️ **It protects your stack.** Its worst drop was **-24%**, against -53% for the best standard indicator (Donchian), -65% for MACD and -79% for holding. In dollars: at its worst, $1,000 dipped to about $760. Holding sank it to about $210.

🚀 **On XRP: +274.4% with a worst drop of only -18.0%.** $1,000 became about **$3,744**. MACD made it about $2,376, and holding XRP left you with about $955. That's double MACD's money with less than a third of the pain.

📈 **Last year, while XRP fell 61%, it was up 15%.** $1,000 became $1,150. Holding fell to about $388 and MACD to about $887.

🎲 **Not luck.** It passed a strict 2,000-run luck test on XRP (**98%**) and on the 12 unseen coins (**90%**, right at the bar).

**The short version:** its superpower is protection, not moonshots. It's a real edge, not a guaranteed money printer. Full numbers and the honest fine print are below.

## 🧠 ATE m+v: what it is

**ATE m+v** is a daily trend-following indicator for **XRP spot**. It says either **LONG** (with a size from 0 to 100% of a full position) or **FLAT** (no position). It never shorts and never uses leverage.

**🗣️ In plain English**

Once a day it answers one question: should I be holding XRP right now, and how much? When the trend is up and the wider market is healthy, it buys. When it isn't, it sits in cash and waits.

**⏱️ Timeframe**

**Daily (1D) candles only.** The signal is set on the UTC daily close and can change at most once a day. It is not built or tested for minute or hour charts.

**🪙 Market**

XRP spot, long or flat. Built and tested on Binance XRPUSDT daily data. The bot reads Coinbase daily closes (CryptoCompare as backup). Not for futures or perps.

**⚙️ How it works**

It blends several trend signals into one vote, only buys when the wider crypto market is in good shape, sizes each position to the risk at the time, and re-tunes itself on past data at set intervals. The exact recipe is private.

**📍 Where to see it**

The **XRP Outlook & Odds** post in every XRP report, an @ ping on the day it flips, and a TradingView Pine Script version for 1D BINANCE:XRPUSDT charts.

## 📖 What the numbers mean

**Return**

How much the money grew or shrank over the test. +100% means $1,000 became $2,000.

**Max drop**

The worst fall from a high point to a low point along the way. -18% means a $1,000 high dipped to $820 at its worst. Smaller is easier to sit through.

**Sharpe**

Return for the bumpiness of the ride. Higher means smoother gains; around 1 or above is strong, and under 0.5 is a rough ride for what you get.

**Win rate**

The share of trades that made money. Trend tools win less than half the time on purpose: lots of small losses on false starts, a few big wins that pay for them.

**In the market**

How many days it held a position. 30% means about 3 days in 10, in cash the rest.

**Best standard**

Of the well-known indicators we tested, the one with the best Sharpe on that coin.

## 🧪 How it was tested

**📅 Test period**

**Jan 5 2022 to Dec 13 2026**, about 4.9 years of daily candles, through the 2022 crash, the recovery and this year's drop.

**🔁 Walk-forward**

Settings were always picked from earlier data only, then traded on later data they had never seen, so no stretch was scored with settings that saw its own data. Think of it as taking the test without the answer key.

**💸 Costs**

**0.10% fee + 0.05% slippage per side** (0.15%) on every position change. The perp test also paid funding. All results are after costs.

**⚖️ Compared against**

MACD, RSI, Bollinger Bands, Donchian, Supertrend and MA cross, each with its own walk-forward picks and the same costs, plus buy & hold.

**🎲 Luck test**

Block bootstrap (20-day blocks, 2,000 reshuffles of the test history). In plain English: we shuffled the order of good and bad stretches 2,000 times and counted how often ATE's Sharpe still beat the best standard indicator. The pass bar is **90%**, so it has to win at least 9 shuffles in 10.

**🔒 Freeze**

The design was frozen on Dec 14 2026 (code hashes saved) before the 12-coin test below was run, once. No tweaking after seeing those results.

## 📈 XRP results (spot, the version in use)

**Full test, Jan 2022 to Dec 13 2026**

**ATE m+v:** +274.4% ($1,000 → $3,744), max drop -18.0%, Sharpe 1.20
32 trades, 34.4% winning trades, in the market 30.4% of days, luck test **98%**
**MACD** (best standard): +137.6% ($1,000 → $2,376), max drop -60.3%, Sharpe 0.56, 79 trades
**Buy & hold:** -4.5% ($1,000 → $955), max drop -79.3%

**Last year only, Dec 14 2025 to Dec 13 2026 (held back until the design was frozen)**

**ATE m+v:** +15.0% ($1,000 → $1,150), max drop -7.3%, Sharpe 0.94
**MACD:** -11.3% ($1,000 → $887), max drop -31.2%
**Buy & hold:** -61.2% ($1,000 → $388), max drop -68.7%

**How it makes money**

About 1 trade in 3 wins. It loses small on false starts, holds the big trends, and sits flat about 70% of the time. Being in cash when XRP falls is where most of the edge comes from.

**Read this honestly**

XRP data from 2022 to Dec 2025 was looked at while the indicator was designed, so the full-test XRP numbers flatter it. The held-back year and the 12-coin test below are the clean checks.

## 🔀 Perp version (tested, not used)

**XRP perp, long or short, Jan 2022 to Dec 13 2026**

+265.0% ($1,000 → $3,650), max drop -34.6%, Sharpe 1.02, 63 trades, 33.3% wins, in the market 40.7%, luck test 90%
Best standard (Donchian): +164.3%, max drop -76.2%, Sharpe 0.62
Last year only: +55.1%, max drop -10.8% (Donchian +46.6%)

**12-coin clean test, perp**

+57%, max drop -30%, Sharpe 0.51 vs RSI -1%, max drop -55%, Sharpe 0.18. Luck test **64%**: it **failed** the 90% bar.

**Why spot was chosen**

Spot passed the luck test on XRP and on the 12 clean coins. The perp version failed on the clean coins, had bigger drops, and adds funding costs and liquidation risk. Spot is the one we trust.

## 🧊 12-coin clean test (spot)

12 coins that were never looked at while the indicator was designed, tested once after it was frozen. This is the real exam. Equal weight across ADA, LINK, LTC, DOGE, BNB, TRX, ATOM, XLM, BCH, ETC, DOT and AVAX, Jan 2022 (later for newer coins) to Dec 13 2026.

**Pooled result**

**ATE m+v:** +48% ($1,000 → $1,480), max drop -24%, Sharpe 0.57, luck test **90%** (passed)
**Donchian** (best standard): +1% ($1,000 → $1,010), max drop -53%, Sharpe 0.15
**MACD:** -28% ($1,000 → $720), max drop -65%
**Buy & hold:** -60% ($1,000 → $400), max drop -79%
More money than MACD on 12 of 12 coins, and than Donchian on 9 of 12.

**Where it lost**

**LTC -30.0%** and **ATOM -25.3%** lost money, and ETC was flat (+0.7%). On 6 coins the best standard indicator (by Sharpe) made more money (LINK, LTC, DOGE, BNB, TRX, ETC), and holding TRX beat everything. Its edge is steadier results with smaller drops across many coins, not winning every coin. Single coins rarely reach the 90% luck bar on their own; the pooled test is the real check.

## 🧊 12-coin clean test: each coin (spot)

**Top 6**

**AVAX** (from Sep 2022): +156.4% ($1,000 → $2,564), max drop -33.0%, 36 trades, 19% wins. Best standard Supertrend +102.0%, holding -65.3%
**DOGE**: +87.4% ($1,000 → $1,874), max drop -24.3%, 30 trades, 20% wins. Best standard RSI +176.5%, holding -71.6%
**XLM**: +80.7% ($1,000 → $1,807), max drop -24.4%, 43 trades, 21% wins. Best standard Donchian +26.8%, holding -55.8%
**DOT** (from Aug 2022): +76.2% ($1,000 → $1,762), max drop -33.9%, 33 trades, 24% wins. Best standard MACD -26.1%, holding -93.4%
**TRX**: +61.1% ($1,000 → $1,611), max drop -22.3%, 34 trades, 47% wins. Best standard MA cross +162.1%, holding +264.2%
**BNB**: +60.5% ($1,000 → $1,605), max drop -36.1%, 33 trades, 18% wins. Best standard Donchian +60.9%, holding -11.4%

**Bottom 6**

**ADA**: +25.6% ($1,000 → $1,256), max drop -38.9%, 47 trades, 15% wins. Best standard Bollinger -6.3%, holding -90.6%
**LINK**: +12.1% ($1,000 → $1,121), max drop -45.3%, 40 trades, 20% wins. Best standard Supertrend +29.4%, holding -69.2%
**BCH**: +10.1% ($1,000 → $1,101), max drop -47.9%, 46 trades, 22% wins. Best standard Donchian -10.6%, holding -56.3%
**ETC**: +0.7% ($1,000 → $1,007), max drop -28.5%, 35 trades, 17% wins. Best standard Donchian +47.8%, holding -85.5%
**ATOM**: -25.3% ($1,000 → $747), max drop -33.3%, 28 trades, 21% wins. Best standard Donchian -47.1%, holding -97.7%
**LTC**: -30.0% ($1,000 → $700), max drop -48.4%, 42 trades, 17% wins. Best standard RSI +9.9%, holding -72.7%

## ⚠️ Limits

**What this is**

A backtest. The signal has only been live since Dec 14 2026. **Past results do not predict future results.**

**What it is not**

Not for intraday, minute or hour charts. Not for futures, perps or leverage. Not a trade bot: it never places orders.

**Not financial advice**

Research and education only. Do your own research and size your own risk.
