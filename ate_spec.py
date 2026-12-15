"""ATE m+v spec and backtest sheet: what the indicator is, how it was tested, and every result.

Every number here is copied from the xrp-indicator research reports (walk-forward test of the frozen code,
Jan 5 2022 to Dec 13 2026). Nothing is re-estimated in the bot. If the research is re-run on new data,
update this file by hand.

Post it to Discord with:  python ate_spec.py --post   (uses DISCORD_WEBHOOK_ATE_SPEC, else DISCORD_WEBHOOK_XRP)
Write the Markdown copy:  python ate_spec.py --markdown > docs/ATE_SPEC.md
"""
from __future__ import annotations

import os
import sys
from typing import Dict, List, Tuple

COLOR = 0xF5C518

# Holdout coins, spot long/flat, walk-forward to Dec 13 2026. One look, after the design was frozen.
# (coin, start, ATE return %, ATE max drop %, trades, win %, best standard name, its return %, buy & hold %)
HOLDOUT_SPOT: List[Tuple[str, str, float, float, int, float, str, float, float]] = [
    ("AVAX", "Sep 2022", 156.4, -33.0, 36, 19.4, "Supertrend", 102.0, -65.3),
    ("DOGE", "Jan 2022", 87.4, -24.3, 30, 20.0, "RSI", 176.5, -71.6),
    ("XLM", "Jan 2022", 80.7, -24.4, 43, 20.9, "Donchian", 26.8, -55.8),
    ("DOT", "Aug 2022", 76.2, -33.9, 33, 24.2, "MACD", -26.1, -93.4),
    ("TRX", "Jan 2022", 61.1, -22.3, 34, 47.1, "MA cross", 162.1, 264.2),
    ("BNB", "Jan 2022", 60.5, -36.1, 33, 18.2, "Donchian", 60.9, -11.4),
    ("ADA", "Jan 2022", 25.6, -38.9, 47, 14.9, "Bollinger", -6.3, -90.6),
    ("LINK", "Jan 2022", 12.1, -45.3, 40, 20.0, "Supertrend", 29.4, -69.2),
    ("BCH", "Jan 2022", 10.1, -47.9, 46, 21.7, "Donchian", -10.6, -56.3),
    ("ETC", "Jan 2022", 0.7, -28.5, 35, 17.1, "Donchian", 47.8, -85.5),
    ("ATOM", "Jan 2022", -25.3, -33.3, 28, 21.4, "Donchian", -47.1, -97.7),
    ("LTC", "Jan 2022", -30.0, -48.4, 42, 16.7, "RSI", 9.9, -72.7),
]


def _coin_line(row) -> str:
    coin, start, ret, dd, trades, win, best, best_ret, hold = row
    since = "" if start == "Jan 2022" else f" (from {start})"
    return (f"**{coin}**{since}: {ret:+.1f}%, max drop {dd:.1f}%, {trades} trades, {win:.0f}% wins. "
            f"Best standard {best} {best_ret:+.1f}%, holding {hold:+.1f}%")


def sheet() -> List[Dict]:
    """The sheet as Discord embeds: each item is one message (title, description, fields)."""
    return [
        {
            "title": "🧠 ATE m+v: what it is",
            "description": (
                "**ATE market+vol** (Adaptive Trend Ensemble with a BTC market filter and volatility sizing) is a "
                "daily trend-following indicator for **XRP spot**. It says either **LONG** (with a size from 0 to 100% "
                "of a full position) or **FLAT** (no position). It never shorts and never uses leverage."
            ),
            "fields": [
                ("⏱️ Timeframe", "**Daily (1D) candles only.** The signal is set on the UTC daily close and can change "
                                "at most once a day. It is not built or tested for minute or hour charts."),
                ("🪙 Market", "XRP spot, long or flat. Built and tested on Binance XRPUSDT daily data. The bot reads "
                             "Coinbase daily closes (CryptoCompare as backup). Not for futures or perps."),
                ("⚙️ How it decides",
                 "1. **12 trend votes:** 6 Donchian breakout settings + 6 MACD settings. A down vote only counts "
                 "while XRP is below its 200-day average.\n"
                 "2. **BTC filter:** longs only while BTC is above its 200-day average.\n"
                 "3. **Vol sizing:** size = target ÷ XRP's 30-day volatility, capped at 100%. Wild markets get a "
                 "smaller position.\n"
                 "4. **Self-tuning:** 6 versions (full or partial size × 40/60/80% vol target). Every 90 days since "
                 "Jan 5 2022 it switches to the version with the best risk-adjusted return over the previous 730 days."),
                ("📍 Where to see it", "The **XRP Outlook & Odds** post in every XRP report, an @ ping on the day it "
                                      "flips, and a TradingView Pine Script version for 1D BINANCE:XRPUSDT charts."),
            ],
        },
        {
            "title": "🧪 How it was tested",
            "fields": [
                ("📅 Test period", "**Jan 5 2022 to Dec 13 2026**, about 4.9 years of daily candles."),
                ("🔁 Walk-forward", "Each 90-day stretch was traded with settings picked only from the 730 days before "
                                   "it, so no stretch was scored with settings that saw its own data."),
                ("💸 Costs", "**0.10% fee + 0.05% slippage per side** (0.15%) on every position change. "
                            "The perp test also paid funding."),
                ("⚖️ Compared against", "MACD, RSI, Bollinger Bands, Donchian, Supertrend and MA cross, each with "
                                       "its own walk-forward picks and the same costs, plus buy & hold."),
                ("🎲 Luck test", "Block bootstrap (20-day blocks, 2,000 reshuffles of the test history). The % is how "
                                "often ATE's risk-adjusted return (Sharpe) still beat the best standard indicator. "
                                "The pass bar is **90%**."),
                ("🔒 Freeze", "The design was frozen on Dec 14 2026 (code hashes saved) before the 12-coin test below "
                             "was run, once."),
            ],
        },
        {
            "title": "📈 XRP results (spot, the version in use)",
            "fields": [
                ("Full test, Jan 2022 to Dec 13 2026",
                 "**ATE m+v:** +274.4%, max drop -18.0%, Sharpe 1.20\n"
                 "32 trades, 34.4% winning trades, in the market 30.4% of days, luck test **98%**\n"
                 "**MACD** (best standard): +137.6%, max drop -60.3%, Sharpe 0.56, 79 trades\n"
                 "**Buy & hold:** -4.5%, max drop -79.3%"),
                ("Last year only, Dec 14 2025 to Dec 13 2026 (held back until the design was frozen)",
                 "**ATE m+v:** +15.0%, max drop -7.3%, Sharpe 0.94\n"
                 "**MACD:** -11.3%, max drop -31.2%\n"
                 "**Buy & hold:** -61.2%, max drop -68.7%"),
                ("How it makes money",
                 "About 1 trade in 3 wins. It loses small on false starts, holds the big trends, and sits flat about "
                 "70% of the time."),
                ("Read this honestly",
                 "XRP data from 2022 to Dec 2025 was looked at while the indicator was designed, so the full-test "
                 "XRP numbers flatter it. The held-back year and the 12-coin test below are the clean checks."),
            ],
        },
        {
            "title": "🔀 Perp version (tested, not used)",
            "fields": [
                ("XRP perp, long or short, Jan 2022 to Dec 13 2026",
                 "+265.0%, max drop -34.6%, Sharpe 1.02, 63 trades, 33.3% wins, in the market 40.7%, luck test 90%\n"
                 "Best standard (Donchian): +164.3%, max drop -76.2%, Sharpe 0.62\n"
                 "Last year only: +55.1%, max drop -10.8% (Donchian +46.6%)"),
                ("12-coin clean test, perp",
                 "+57%, max drop -30%, Sharpe 0.51 vs RSI -1%, max drop -55%, Sharpe 0.18. "
                 "Luck test **64%**: it **failed** the 90% bar."),
                ("Why spot was chosen",
                 "Spot passed the luck test on XRP and on the 12 clean coins. The perp version failed on the clean "
                 "coins, had bigger drops, and adds funding costs and liquidation risk."),
            ],
        },
        {
            "title": "🧊 12-coin clean test (spot)",
            "description": (
                "12 coins that were never looked at while the indicator was designed, tested once after it was "
                "frozen. \"Best standard\" means the standard indicator with the best Sharpe on that coin. Equal weight across ADA, LINK, LTC, DOGE, BNB, TRX, ATOM, XLM, BCH, ETC, DOT and AVAX, "
                "Jan 2022 (later for newer coins) to Dec 13 2026."
            ),
            "fields": [
                ("Pooled result",
                 "**ATE m+v:** +48%, max drop -24%, Sharpe 0.57, luck test **90%** (passed)\n"
                 "**Donchian** (best standard): +1%, max drop -53%, Sharpe 0.15\n"
                 "**MACD:** -28%, max drop -65%   **Buy & hold:** -60%, max drop -79%\n"
                 "More money than MACD on 12 of 12 coins, and than Donchian on 9 of 12."),
                ("Each coin, spot (1/2)", "\n".join(_coin_line(r) for r in HOLDOUT_SPOT[:6])),
                ("Each coin, spot (2/2)", "\n".join(_coin_line(r) for r in HOLDOUT_SPOT[6:])),
                ("Where it lost",
                 "**LTC -30.0%** and **ATOM -25.3%** lost money, and ETC was flat (+0.7%). On 6 coins the best standard "
                 "indicator (by Sharpe) made more money (LINK, LTC, DOGE, BNB, TRX, ETC), and holding TRX beat everything. "
                 "Its edge is steadier results with smaller drops across many coins, not winning every coin. "
                 "Single coins rarely reach the 90% luck bar on their own; the pooled test is the real check."),
                ("Without the add-ons",
                 "The plain ensemble without the BTC filter and vol sizing did not hold up (spot +18%, perp -31%), "
                 "so those two parts carry the edge."),
            ],
        },
        {
            "title": "⚠️ Limits",
            "fields": [
                ("What this is", "A backtest. The signal has only been live since Dec 14 2026. "
                                 "**Past results do not predict future results.**"),
                ("What it is not", "Not for intraday, minute or hour charts. Not for futures, perps or leverage. "
                                   "Not a trade bot: it never places orders."),
                ("Not financial advice", "Research and education only. Do your own research and size your own risk."),
            ],
        },
    ]


def to_markdown() -> str:
    out = ["# ATE m+v spec and backtest sheet", "",
           "_Generated from `ate_spec.py`. Numbers come from the xrp-indicator research reports._", ""]
    for msg in sheet():
        out += [f"## {msg['title']}", ""]
        if msg.get("description"):
            out += [msg["description"], ""]
        for name, value in msg.get("fields", []):
            out += [f"**{name}**", "", value, ""]
    return "\n".join(out).rstrip() + "\n"


def embed_size(msg: Dict) -> int:
    return len(msg["title"]) + len(msg.get("description", "")) + sum(len(n) + len(v) for n, v in msg.get("fields", []))


def post(webhook_url: str) -> bool:
    from discord_webhook import DiscordEmbed, DiscordWebhook

    ok = True
    for msg in sheet():
        embed = DiscordEmbed(title=msg["title"], description=msg.get("description") or None, color=COLOR)
        for name, value in msg.get("fields", []):
            embed.add_embed_field(name=name, value=value, inline=False)
        embed.set_footer(text="Backtested, not live-proven • spot only • not financial advice • DYOR")
        hook = DiscordWebhook(url=webhook_url, rate_limit_retry=True, allowed_mentions={"parse": []})
        hook.add_embed(embed)
        resp = hook.execute()
        sent = hasattr(resp, "status_code") and 200 <= resp.status_code < 300
        print(f"{'✓' if sent else '⚠️ '} {msg['title']}: {'sent' if sent else 'HTTP ' + str(getattr(resp, 'status_code', '?'))}")
        ok = ok and sent
    return ok


if __name__ == "__main__":
    if "--markdown" in sys.argv:
        sys.stdout.write(to_markdown())
    elif "--post" in sys.argv:
        url = os.getenv("DISCORD_WEBHOOK_ATE_SPEC") or os.getenv("DISCORD_WEBHOOK_XRP")
        if not url:
            sys.exit("Set DISCORD_WEBHOOK_ATE_SPEC or DISCORD_WEBHOOK_XRP")
        sys.exit(0 if post(url) else 1)
    else:
        print(__doc__)
