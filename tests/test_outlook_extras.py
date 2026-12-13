"""Weekly outlook, daily trend/bounce signal, betting-market odds, embed size guard."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import market_odds as mk  # noqa: E402
import month_outlook as mo  # noqa: E402
import scalper_signal as ss  # noqa: E402

AGG = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
NOW = datetime(2026, 12, 13, 18, tzinfo=timezone.utc)


def _hourly(closes, start="2026-01-01"):
    idx = pd.date_range(start, periods=len(closes), freq="1h", tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"open": c, "high": c * 1.003, "low": c * 0.997, "close": c, "volume": 1.0})


class WeekTests(unittest.TestCase):
    def test_week_close_is_next_monday_utc_and_rolls_near_the_end(self):
        self.assertEqual(mo.week_close(datetime(2026, 12, 9, 12, tzinfo=timezone.utc)),
                         datetime(2026, 12, 14, tzinfo=timezone.utc))
        self.assertEqual(mo.week_close(NOW), datetime(2026, 12, 21, tzinfo=timezone.utc))  # <12h left

    def test_week_projection_and_scorecard(self):
        h = _hourly(1.0 + 0.05 * np.sin(np.arange(200 * 24) / 30.0))
        d = h.resample("1D").agg(AGG).dropna()
        now = (d.index[-1] + pd.Timedelta(hours=10)).to_pydatetime()
        p = mo.project_week_end(d, float(d.close.iloc[-1]), now=now)
        self.assertLess(p["p10"], p["p90"])
        self.assertRegex(p["week"], r"^\d{4}-W\d{2}$")
        state = {}
        rec = mo.record_and_score_week(state, p, d)
        self.assertEqual(rec["periods"], 0)
        self.assertIn("Sunday", mo.format_week(p, rec))


class TrendTests(unittest.TestCase):
    def _down(self, pop=0.0):
        closes = np.linspace(2.0, 0.8, 260 * 24)
        if pop:
            closes = np.concatenate([closes, np.linspace(0.8, 0.8 * (1 + pop), 72)])
        return _hourly(closes)

    def test_downtrend_and_bounce(self):
        h = self._down(pop=0.06)
        d = h.resample("1D").agg(AGG).dropna()
        now = (h.index[-1] + pd.Timedelta(days=1)).normalize().to_pydatetime() + timedelta(minutes=5)
        sig = ss.compute_trend_signal(d, now=now)
        self.assertEqual(sig["trend"], -1)
        self.assertTrue(sig["bounce"])
        text = "\n".join(ss.format_trend(sig))
        self.assertIn("DOWN", text)
        self.assertIn("Daily bounce sell", text)

    def test_trend_calls_are_held_a_week_and_graded(self):
        h = _hourly(np.concatenate([np.full(24, 1.0), np.full(24 * 9, 0.9)]))
        state = {}
        t0 = h.index[10].to_pydatetime()
        ss.record_and_score_trend(state, {"trend": -1}, 1.0, h, now=t0)
        ss.record_and_score_trend(state, {"trend": -1}, 1.0, h, now=t0 + timedelta(days=2))
        self.assertEqual(len(state["trend_signals"]["calls"]), 1)  # one open call at a time
        rec = ss.record_and_score_trend(state, {"trend": 0}, 0.9, h, now=t0 + timedelta(days=7, hours=1))
        self.assertEqual((rec["TREND"]["scored"], rec["TREND"]["wins"]), (1, 1))


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class _Session:
    def __init__(self, routes):
        self.routes = routes

    def get(self, url, params=None, headers=None, timeout=None):
        for key, value in self.routes.items():
            if key in url or (params and params.get("series_ticker") == key):
                return _Resp(200, value)
        return _Resp(404, {})


POLY = {"endDate": "2027-01-01T05:00:00Z", "markets": [
    {"groupItemTitle": "↑ 1.00", "question": "Will XRP reach $1.00 in December?",
     "outcomes": '["Yes", "No"]', "outcomePrices": '["0.255", "0.745"]', "active": True, "closed": False},
    {"groupItemTitle": "↓ 0.60", "question": "Will XRP dip to $0.60 in December?",
     "outcomes": '["Yes", "No"]', "outcomePrices": '["0.455", "0.545"]', "active": True, "closed": False},
    {"groupItemTitle": "↑ 0.80", "outcomePrices": '["1", "0"]', "closed": True},
    {"groupItemTitle": "garbage", "outcomePrices": "not json"},
]}
KALSHI_HIGH = {"markets": [
    {"floor_strike": 0.9, "yes_bid": 29, "yes_ask": 33, "close_time": "2027-01-01T04:59:00Z"},
    {"floor_strike": 1.5, "yes_bid_dollars": "0.01", "yes_ask_dollars": "0.03", "close_time": "2026-12-31T23:59:00Z"},
    {"floor_strike": 2.0, "last_price": 5, "close_time": "2027-06-30T00:00:00Z"},  # other month: ignored
]}


class MarketTests(unittest.TestCase):
    def test_parses_polymarket_and_kalshi_and_skips_junk(self):
        session = _Session({"what-price-will-xrp-hit-in-december-2026": POLY, "KXXRPMAXMON": KALSHI_HIGH})
        odds = mk.fetch_polymarket(NOW, session) + mk.fetch_kalshi(NOW, session)
        got = {(o["venue"], o["level"], o["side"]): round(o["odds"], 3) for o in odds}
        self.assertEqual(got[("Polymarket", 1.0, "above")], 0.255)
        self.assertEqual(got[("Polymarket", 0.6, "below")], 0.455)
        self.assertEqual(got[("Kalshi", 0.9, "above")], 0.31)
        self.assertNotIn(("Polymarket", 0.8, "above"), got)   # closed market
        self.assertNotIn(("Kalshi", 2.0, "above"), got)       # a different month

    def test_site_down_returns_nothing(self):
        self.assertEqual(mk.fetch_polymarket(NOW, _Session({})), [])
        self.assertEqual(mk.fetch_kalshi(NOW, _Session({})), [])

    def test_pick_and_format(self):
        odds = [{"venue": "Polymarket", "level": 1.0, "side": "above", "odds": 0.26},
                {"venue": "Polymarket", "level": 0.6, "side": "below", "odds": 0.46},
                {"venue": "Kalshi", "level": 1.5, "side": "above", "odds": 0.01}]   # too lopsided to show
        picked = mk.pick_levels(odds, 0.79)
        self.assertEqual({p["level"] for p in picked}, {1.0, 0.6})
        text = mk.format_comparison(picked, {1.0: 0.08, 0.6: 0.08}, "Dec 31", (0.59, 0.88))
        self.assertIn("⬇️ $0.60: crowd 46% • us 8% → crowd sees more downside than us", text)
        self.assertIn("⬆️ $1.00: crowd 26% • us 8% → we agree: unlikely", text)
        self.assertIn("about 8 times in 10", text)

    def test_verdicts_read_plainly(self):
        self.assertEqual(mk.verdict(0.94, 0.81), "we agree: likely")
        self.assertEqual(mk.verdict(0.17, 0.08), "we agree: unlikely")
        self.assertEqual(mk.verdict(0.09, 0.02), "we agree: unlikely")
        self.assertEqual(mk.verdict(0.50, 0.40), "we agree: could go either way")
        self.assertEqual(mk.verdict(0.70, 0.20), "crowd sees more upside than us")
        self.assertEqual(mk.verdict(0.70, 0.20, "below"), "crowd sees more downside than us")


class EmbedGuardTests(unittest.TestCase):
    def test_drops_low_priority_sections_first(self):
        import combined_xrp_intel_report as r

        class E:
            title, description, footer = "XRP Market Report", "", {"text": "x"}
            fields = [{"name": "📍 Key Levels", "value": "k" * 3000},
                      {"name": "⚡ EMA Bias (context)", "value": "e" * 2500},
                      {"name": "📅 Week-End Outlook", "value": "w" * 900}]
        r.fit_embed(E)
        names = [f["name"] for f in E.fields]
        self.assertNotIn("⚡ EMA Bias (context)", names)
        self.assertIn("📍 Key Levels", names)
        self.assertLessEqual(r._embed_size(E), r.EMBED_LIMIT)


if __name__ == "__main__":
    unittest.main()
