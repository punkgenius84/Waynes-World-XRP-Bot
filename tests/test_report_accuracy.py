"""Report accuracy fixes (Dec 13, 2026): daily trend, post-break range, pending swing, volume source."""
import os
import sys
import unittest

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import combined_xrp_intel_report as r  # noqa: E402


def _daily(closes, start="2026-01-01"):
    idx = pd.date_range(start, periods=len(closes), freq="1D", tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"open": c.shift(1).fillna(c), "high": c * 1.01, "low": c * 0.99,
                         "close": c, "volume": 1.0})


def _wave_down():
    """Up, then a long decline in swings; an old lower high (2nd-to-last pair) breaks the
    strict three-in-a-row rule, like XRP's Jul/Aug/Sep 2026 highs."""
    t = np.arange(340)
    trend = np.concatenate([np.linspace(1.0, 1.2, 140), np.linspace(1.2, 1.7, 60), np.linspace(1.7, 0.7, 140)])
    return list(trend + 0.12 * np.sin(t / 7.0))


class DailyTrendTests(unittest.TestCase):
    def test_long_decline_reads_as_downtrend_on_daily(self):
        label = r.market_structure(_daily(_wave_down()), "Daily")
        self.assertIn("Bearish", label)
        self.assertIn("Downtrend", label)

    def test_four_hour_keeps_pivot_only_rule(self):
        # Same series as 4H bars: no EMA overlay, so it can't flip with every EMA50 cross.
        label = r.market_structure(_daily(_wave_down()), "4H")
        self.assertNotIn("EMA", label)

    def test_flat_market_stays_ranging(self):
        t = np.arange(300)
        label = r.market_structure(_daily(list(1.0 + 0.1 * np.sin(t / 6.0))), "Daily")
        self.assertIn("Ranging", label)

    def test_ema_trend_needs_200_bars(self):
        self.assertEqual(r._ema_trend(_daily([1.0] * 150)), "FLAT")


class PostBreakRangeTests(unittest.TestCase):
    def test_break_that_settled_into_a_newer_range_is_not_active(self):
        event = {"direction": "DOWNSIDE", "boundary": 0.9139}
        self.assertTrue(r._inside_post_break_range(event, 0.78, 0.65, 0.8341))
        self.assertFalse(r._inside_post_break_range(event, 0.60, 0.65, 0.8341))  # below the new range
        self.assertFalse(r._inside_post_break_range(event, 0.78, 0.65, 0.95))    # range still spans the boundary
        up = {"direction": "UPSIDE", "boundary": 1.0}
        self.assertTrue(r._inside_post_break_range(up, 1.2, 1.1, 1.3))

    def test_outlook_headline_drops_a_settled_4h_break(self):
        history = {"4H": {"last_range_break": {"direction": "DOWNSIDE", "boundary": 0.9139},
                          "active_range_low": 0.65, "active_range_high": 0.8341}}
        out = r.position_outlook("Ranging/Choppy — Sideways", "Ranging/Choppy — Sideways", 50,
                                 {"dist_pct": 50}, 50, price=0.78, invalidation_history=history)
        self.assertNotIn("4H DOWNSIDE BREAK", out["headline"])

    def test_daily_downtrend_with_4h_range_is_named_plainly(self):
        out = r.position_outlook("Bearish (LH+LL, below falling 50/200 EMA) — Downtrend",
                                 "Ranging/Choppy — Sideways", 50, {"dist_pct": 50}, 50, price=0.78)
        self.assertEqual(out["headline"], "BEARISH LEAN — Daily downtrend, 4H range")
        self.assertIn("Daily downtrend", out["trend"])

    def test_market_condition_names_daily_trend_and_4h_range(self):
        neutral = {"bias": "NEUTRAL ⚪", "signal": ""}
        frame = _daily([1.0] * 40)
        text = r.classify_market_condition("Bearish (LH+LL) — Downtrend", "Ranging/Choppy — Sideways",
                                           neutral, neutral, neutral, {"dist_pct": 50}, 50, 1.0, frame, frame)
        self.assertTrue(text.startswith("DAILY DOWNTREND + 4H RANGE"), text)


class PendingSwingTests(unittest.TestCase):
    def test_newer_low_inside_confirmation_window_is_shown(self):
        closes = [1.0] * 30 + [0.9] * 5 + [0.8, 0.7, 0.75, 0.78, 0.77]
        frame = _daily(closes)
        low_date = frame.index[10].strftime("%Y-%m-%d")
        text = r._pending_daily_swings(frame, 1.5, frame.index[5].strftime("%Y-%m-%d"), 0.95, low_date)
        expected_day = frame.index[-4]
        self.assertIn("newer low", text)
        self.assertIn(expected_day.strftime("%Y-%m-%d"), text)
        self.assertIn((expected_day + pd.Timedelta(days=10)).strftime("%Y-%m-%d"), text)

    def test_nothing_pending_when_confirmed_low_still_lowest(self):
        frame = _daily([1.0] * 40)
        self.assertEqual(r._pending_daily_swings(frame, 1.5, "2026-01-05", 0.5, "2026-01-10"), "")


class VolumeSourceTests(unittest.TestCase):
    def test_source_registry_exists_and_volume_line_names_it(self):
        self.assertIsInstance(r.HOURLY_SOURCE, dict)
        with open(r.__file__, encoding="utf-8") as handle:
            self.assertIn("HOURLY_SOURCE.get(coin.upper(), 'source unknown')} only)", handle.read())


if __name__ == "__main__":
    unittest.main()
