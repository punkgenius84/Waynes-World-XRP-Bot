# XRP Market Report Bot

Automated XRP market analysis and Discord reporting, including multi-timeframe structure, key levels, invalidation status, volume context, chart output, a backtested scalper signal, week-end and month-end outlooks, betting-market odds, and the **ATE daily signal** for XRP spot. News collection and X posting remain available as optional integrations and are disabled by default.

**Coins:** the bot currently reports **XRP only** (`coins_to_process` in `combined_xrp_intel_report.py`). The other coins listed under `"coins"` in `config.json` (BTC, ETH, ADA, SOL, HBAR, ZEC) and their old `history/` files are not processed right now.

**Each report is two Discord messages:**
1. **XRP Market Report:** structure, key levels, scores, volume, scalper signal, 7-day trend, and the chart.
2. **XRP Outlook & Odds:** the ATE daily signal first, then the week-end and month-end outlooks and the betting-market comparison.

On days the ATE signal flips, a third short message (an **ATE Indicator Alert**) is posted.

## How it runs

| Trigger | When | `RUN_MODE` | Does |
|---|---|---|---|
| cron-job.org → `xrp-empire-scheduled.yml` | Every 2 hours (the bot posts at most one report per 110 minutes even if triggered more often) | `report` | XRP market report to Discord; optional X/news integrations; saves `history/*.csv`, `last_alert.json`, and `surge_state.json` |
| Actions tab → **Run workflow** | On demand | `report` | Tick **force** to post right away; unticked it follows the 2-hour cap |

**Why cron-job.org:** GitHub's built-in `schedule:` trigger ran reports 1–2 hours late and sometimes skipped them. A free cron-job.org job now calls the GitHub API on time to start the workflow (`workflow_dispatch`). The GitHub schedule was removed so reports are not posted twice.

cron-job.org job settings:

- **URL:** `https://api.github.com/repos/punkgenius84/Waynes-World-XRP-Bot/actions/workflows/xrp-empire-scheduled.yml/dispatches`
- **Method:** POST, body `{"ref":"main"}`
- **Headers:** `Accept: application/vnd.github+json`, `Authorization: Bearer <fine-grained token with Actions: read & write on this repo>`, `X-GitHub-Api-Version: 2022-11-28`, `Content-Type: application/json`
- **A successful trigger returns HTTP 204.** If reports stop, check the job's history in cron-job.org first, then confirm the token hasn't expired.

The separate 12-minute surge workflow is **currently disabled**. Its file is kept as `.github/workflows/xrp-empire-surge.yml.disabled`, so GitHub Actions won't run it. If enabled, it would run five times an hour (`:06, :18, :30, :42, :54`) and check only for 60-minute price moves.

## Market data

Price data comes from **Coinbase's public market data API (XRP-USD)**. It needs no API key and has no monthly cap. Hourly candles (resampled to 4H and Daily), 15-minute and 5-minute candles, and the live price are all fetched from Coinbase first. **CryptoCompare is the backup** if Coinbase fails or doesn't list a pair. Hourly history is stored in `history/*.csv`, so each run only fetches recent candles.

## Structure and score interpretation

Daily and 4H swing structure are tracked independently. A confirmed swing-range break is recorded only from a completed 4H candle close; the report preserves the broken boundary, close, timestamp, and whether price remains beyond it or has reclaimed it. The rolling 20-day high/low range is a separate measurement and must not be confused with a Daily or 4H swing-pivot break.

Break records are dated to the candle that actually confirmed them. Each run checks every completed 4H close since the previous run (up to 7 days back), so a missed or late run can't shift a break to a later candle; catch-up candles must pass the same hourly-source check as the latest one. Levels within 0.2% of each other count as the same boundary, because two data feeds can print the same swing pivot fractions of a cent apart (for example $0.9141 vs $0.9139), and a feed switch must not re-record an old break with a new date.

Swing pivots need confirmation on both sides: 10 daily bars for a Daily pivot and 15 4H bars for a 4H pivot. A new low or high therefore becomes a confirmed pivot only after that many candles, so Daily boundaries can trail recent price action by up to about 10 days. While a newer Daily low or high is still inside that window, the report shows it as **Daily swing pending** with the date it confirms.

**Trend labels.** A timeframe is a trend when its last three confirmed swing highs and lows all step the same way (HH+HL or LH+LL). On the **Daily** chart only, it is also a trend when the last two swings agree and price sits on the same side of both the 50- and 200-day EMAs, with the EMAs stacked in order and the 50-day sloping that way, so a long slide isn't labelled "sideways" because of one old swing. The 4H chart keeps the pivot-only rule, because price crosses its 50 EMA too often. A Daily trend with a ranging 4H reads as **BEARISH/BULLISH LEAN — Daily downtrend/uptrend, 4H range**.

**Post-break range.** After a Daily or 4H range break, once price settles into a newer confirmed range that formed entirely beyond the broken level, the status reads **POST-BREAK RANGE** instead of an active break.

Confirmed downside breaks can be shown as **potential resistance / broken swing support** while price remains below the level. This is a role-change candidate, not an assertion that resistance has already been retested or confirmed.

**Scalper Signal.** The scalper section leads with a backtested signal (`scalper_signal.py`), judged by where price is 24 hours later:
- **🔴 SHORT (sell the bounce):** the daily trend is down (close below a falling 50-day EMA, which is below the 200-day) and the 1H RSI bounces above 60 while the 4H RSI is still under 70. Replayed hour by hour on Aug 2025–Dec 2026 candles after 0.1% costs: 91 signals, 55% paid after 24h, average +0.59% (61%/+0.84% in the first 60% of the data, 52%/+0.46% in the last 40%, which was never used to pick the rule).
- **🟡 BOUNCE WATCH:** 4H RSI under 30. Shown for awareness only; it was a coin flip in testing (50% of 113, average −0.07%).
- **⚪ NO SIGNAL:** otherwise, with what it is waiting for.

Tested and rejected: the plain 1H/15m/5m EMA bias (43% in the later period), the same bias inverted (about 50% wins but it lost money), Bollinger band fades, and buying 1H dips in a daily uptrend (21 signals, 24%). Uptrends were only 6% of the history, so there is no tested long-side trend rule yet. The EMA alignment is still shown underneath as context. Every SHORT and WATCH is logged in `last_alert.json` and graded 24 hours later; the report shows the live record.

**Week-End and Month-End Outlook.** Each report includes a range for this week's Sunday close (00:00 UTC Monday; within 12 hours of it, next week's) and for the month's last daily close, rebuilt every run from the stored candles (`month_outlook.py`):
- volatility is half recent (EWMA, λ 0.94) and half 90-day realized; past days (close move plus that day's intraday high and low swings) are resampled at today's volatility, so XRP's fat tails are kept (20,000 simulated paths);
- the range assumes half of the last 60 days' average daily move continues (a full tilt was tuned on one falling year; half keeps most of the benefit without betting on the trend);
- it shows the middle (median) and the 50% and 80% ranges. Backtests on Sep 2025–Nov 2026: the month-end 80% range held 79% of 265 calls, and the week-end 80% range held 80% of 290.
- The month outlook also shows the odds of a **daily close beyond** the nearest support/resistance before month end, from an untilted run. Checked the same way: low odds were accurate (7% → 5%, 23% → 20%), and odds above ~40% ran high (40% → 29%, 57% → 41%), which the report says. Odds of the month-end close beyond a level, and of an intraday touch, had no skill in testing and are not shown.

The first call of each week and month is saved in `last_alert.json` and scored once the period closes; the live record replaces the backtest line once one has been scored.

**Betting markets vs us.** `market_odds.py` reads this month's XRP markets from Polymarket ("What price will XRP hit in <Month>?") and Kalshi ("How high/low will XRP get", series KXXRPMAXMON / KXXRPMINMON) through their public read-only APIs (no key). The report shows the two nearest contested levels on each side with the market's odds of any touch, the bot's odds of a daily close there, and the bot's 80% range. Each level gets a plain-English verdict. A touch is easier than a daily close, so the crowd running one notch higher than the bot (long shot / unlikely / toss-up / likely / near-sure) still counts as "we agree"; a gap of two notches or more says the crowd sees more upside or downside than the model. Neither side is "right" until the month closes. If either site is down or changes format, the line is left out.

**Trend (7-day).** Under the scalper signal: DOWN when the daily close is below a falling 50-day EMA that is below the 200-day (UP is the mirror). Replayed on Feb–Dec 2026: 24 week-long DOWN calls, 75% paid, average +1.47% after costs (75% in both halves). No UP call fired in that period, so the UP side has no record yet. **Daily bounce sell:** inside a downtrend, a 3-day gain over 4% — 7 of 9 paid over 3 days (small sample). Both are logged and graded live.

The report's HTF and scalper scores are heuristic conviction/alignment measures, **not probabilities or win rates**. Scalper directional alignment is reported separately from fresh-entry quality: highly extended conditions are marked **LOW — avoid chasing; wait for a reset/retest**, while elevated conditions call for a pullback/retest and defined risk. Even normal extension is only **CONDITIONAL**; directional alignment is not an entry trigger. A neutral pivot-range classification starts at a neutral baseline rather than receiving an artificially elevated score.

Dollar volume is from the feed that supplied the candles, normally **Coinbase only** (shown in the report), not the whole market; the ×-average ratios compare that same feed with itself. Volume comparisons use the most recent **completed** candle for each timeframe, not a still-forming candle with only partial elapsed volume. The latest completed 4H candle is checked against its four underlying hourly candles for coverage, OHLCV consistency, and unusually large close-to-close moves. A large but internally consistent move is flagged for source verification; missing or inconsistent source data is marked **UNVERIFIED** and cannot create a new Daily/4H structural-break record.

## ATE daily signal (XRP spot)

The XRP report's second message ("XRP Outlook & Odds") opens with the **ATE Daily Signal**: the frozen ATE m+v indicator
from the xrp-indicator research project. It is a daily trend-following indicator for XRP spot: it blends several trend
signals into one vote, only buys when the wider crypto market is in good shape, sizes each position to the risk at the
time, and re-tunes itself on past data at set intervals. The field shows the spot position (long with a size from 0 to
100%, or flat), how long it has held that, and a one-line reason.

- Code: `ate_indicator/` is a byte-for-byte copy of the frozen research code (hashes in `ate_indicator/FROZEN_SHA256.txt`,
  checked by the tests). `ate_signal.py` fetches daily candles from Coinbase (CryptoCompare as backup) and keeps
  finished UTC days only.
- `tests/test_ate_signal.py` checks the bot's positions match the research walk-forward on 799 days of real data.
- XRP only. `"ate_signal_coins"` in config.json (default `["XRP"]`) controls which reported coins show it, but the bot
  reports XRP only right now, and ATE has only been validated as an XRP spot signal.
- The signal changes once a day, after the UTC daily close. If daily candles can't be fetched, the field says so and the
  report still posts. Backtested, not live-proven; spot only; not financial advice. The bot never places trades.

### How ATE was tested

Every result below is a walk-forward test: the indicator picks its settings on the past 2 years only, then trades the next
90 days it has never seen, rolled forward from January 2022 to December 13 2026. Costs are 0.10% fee plus 0.05% slippage
on every buy and sell. Long or flat, spot only. The design was frozen (code hashes saved) on December 14 2026, before any
of the clean coin sets below were opened. "Luck test" means the share of 2,000 reshuffled runs in which ATE still came
out ahead; 90% is the bar.

$1,000 at the start of the test:

| Test | ATE | Worst drop | Best standard indicator | Holding |
|---|---|---|---|---|
| XRP | $3,744 (+274%) | -18% | MACD $2,376 | $955, worst drop -79% |
| 12 clean coins, set 1 (ADA to AVAX), pooled | $1,485 (+48%) | -24% | Donchian $1,010 | $400, worst drop -79% |
| 12 clean coins, set 2 (NEAR to MANA), pooled | $2,267 (+127%) | -21% | Supertrend $1,856 | $90, worst drop -91% |
| 12 clean coins, set 3 (INJ to ENJ), pooled | $2,063 (+106%) | -25% | RSI $1,615 | $136, worst drop -87% |

- **Luck test:** ATE passed on XRP (98%) and on set 1. On set 2 it beat every standard indicator (94% vs RSI, 96% vs
  Supertrend, 100% vs MACD). On set 3 it beat MACD (97%) and holding (99%) but only 75% vs RSI, short of the bar.
- **Coin by coin (sets 2 and 3):** ATE made money on 21 of the 24 coins, with worst drops from -20% to -49%. It made more
  than MACD on 23 of 24 and more than RSI on 17 of 24. On any single coin some standard indicator often did better, but no
  single one did it across the board.
- **Set 1 coin list:** ADA, LINK, LTC, DOGE, BNB, TRX, ATOM, XLM, BCH, ETC, DOT, AVAX. **Set 2:** NEAR, FIL, UNI, AAVE,
  ALGO, VET, HBAR, ICP, XTZ, THETA, SAND, MANA. **Set 3:** INJ, RUNE, GRT, CRV, SNX, COMP, EGLD, KSM, ZEC, NEO, CHZ, ENJ.

### ATE's limits

- **No live track record yet.** Every number above is a backtest. The live signal started on December 14 2026.
  Past results do not predict future results.
- **It lags holding in big rallies.** It sizes down when XRP gets wild and waits for its trend signals to agree, so it
  gets in late and small. Nov 4 2024 to Jan 16 2025: ATE +116%, holding XRP +545%. July 12 to 20 2023 (court ruling
  pump, a one-day jump): ATE 0%, holding +69%.
- **Most trades lose.** About 1 trade in 3 wins on XRP (34%) and about 1 in 4 on the clean coins (26%).
  Small losses are cut fast and a few big trends pay for them. Expect long flat stretches and runs of small losses.
- **The test years were mostly falling markets** for altcoins, which suits a long-or-flat indicator. Its edge in a long
  sideways or steady bull market is less proven.
- **Spot only.** A perp (futures) version failed the clean coin test and is not used.
- **Tried and not added (Dec 2026 research):** pairing ATE with the bot's daily bounce sell made it worse, and a "bull
  booster" that went full size in bull markets caught more of the rallies but ended with the same money and a deeper
  worst drop (-40% vs -25%) on set 3. ATE stays on its own.

### ATE Indicator Alerts

On the day the ATE signal flips (flat to long, long to flat) or its size moves by 10 points or more, the bot posts a
separate short **ATE Indicator Alert** that @mentions one person. Quiet days get no alert, and each change alerts once
(the last daily close it checked is kept in `last_alert.json` under `"ate_ping"`). The very first run only records a
starting point. If an alert fails to post, it tries again on the next run.

- `DISCORD_PING_USER_ID` (GitHub Actions secret): the numeric Discord user ID to mention. Without it the message still
  posts, just with no @mention.
- `DISCORD_WEBHOOK_ATE_ALERTS` (optional GitHub Actions secret): the webhook URL of the channel the alerts should post in
  (for example an #ate-indicator-alerts channel). Without it the alerts post in the XRP report's channel.
  To set it up: in Discord, open that channel's settings > Integrations > Webhooks > New Webhook > Copy Webhook URL.
  In GitHub, open this repo's Settings > Secrets and variables > Actions > New repository secret, name it
  `DISCORD_WEBHOOK_ATE_ALERTS`, and paste the URL.
- config.json: `"ate_ping_enabled"` (default true) and `"ate_ping_size_change"` (default 0.10 = 10 points). These
  keys keep their original names so existing settings keep working.

### Spec and backtest sheet

`ate_spec.py` holds the full, plain-language ATE m+v sheet: what it is for (daily candles, XRP spot, long or flat),
how it decides, how it was tested, every backtest result (XRP spot and perp, the 12-coin clean test pooled and per
coin, including the coins it lost on) and its limits. The numbers are copied from the research reports, not
recomputed. A Markdown copy is in `docs/ATE_SPEC.md` (a test keeps it in sync).

To post it to the XRP channel (9 messages, ready to pin), run **Post ATE spec sheet** from the Actions tab.
It uses `DISCORD_WEBHOOK_XRP`, or `DISCORD_WEBHOOK_ATE_SPEC` if you want it in a different channel.

## Optional integrations and secrets

`DISCORD_WEBHOOK_XRP` is used for the market report. Optional integrations: set `enable_news: true` and configure `DISCORD_WEBHOOK_NEWS` to enable news collection/posting; set `post_reports_to_x: true` and configure `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, and `X_ACCESS_SECRET` to enable X posting. Both integrations are disabled by default.

To enable the optional integrations later, users can change `enable_news` or `post_reports_to_x` in `config.json` and configure their respective credentials. Leave both settings `false` to keep the bot focused on XRP market reports only.

Optional: `CRYPTOCOMPARE_API_KEY`, used only for the CryptoCompare backup data source.
Optional: `GH_PAT` (the workflows fall back to the built-in token).
