"""Scalper signal: rules, completed-candle use, live scorecard."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scalper_signal as ss  # noqa: E402

AGG = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}


def _hourly(closes, start="2026-01-01"):
    idx = pd.date_range(start, periods=len(closes), freq="1h", tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"open": c, "high": c * 1.002, "low": c * 0.998, "close": c, "volume": 1.0})


def _frames(h):
    return h, h.resample("4h").agg(AGG).dropna(), h.resample("1D").agg(AGG).dropna()


def _now(h):
    return (h.index[-1] + pd.Timedelta(hours=1)).to_pydatetime()


class RuleTests(unittest.TestCase):
    def test_downtrend_bounce_is_a_short(self):
        days = 260
        trend = np.linspace(2.0, 0.8, days * 24)              # long slide: daily downtrend
        bounce = np.linspace(0.8, 0.808, 8)                    # short 1H bounce; 4H RSI stays low
        h = _hourly(np.concatenate([trend, bounce]))
        sig = ss.compute_signal(*_frames(h), now=_now(h))
        self.assertTrue(sig["downtrend"])
        self.assertEqual(sig["direction"], "SHORT", sig)

    def test_strong_bounce_stands_aside(self):
        h = _hourly(np.concatenate([np.linspace(2.0, 0.8, 260 * 24), np.linspace(0.8, 0.88, 20)]))
        sig = ss.compute_signal(*_frames(h), now=_now(h))
        self.assertEqual(sig["direction"], "NONE")
        self.assertIn("stands aside", sig["reason"])

    def test_four_hour_oversold_is_a_watch_not_a_buy(self):
        flat = np.full(100 * 24, 1.0)
        dump = np.linspace(1.0, 0.7, 120)                      # steady 4H selling: 4H RSI low
        h = _hourly(np.concatenate([flat, dump]))
        sig = ss.compute_signal(*_frames(h), now=_now(h))
        self.assertEqual(sig["direction"], "WATCH")
        self.assertIn("BOUNCE WATCH", ss.format_signal(sig)[0])
        self.assertIn("coin flip", "\n".join(ss.format_signal(sig)))

    def test_no_setup_says_what_it_waits_for(self):
        h = _hourly(1.0 + 0.01 * np.sin(np.arange(300 * 24) / 9.0))
        sig = ss.compute_signal(*_frames(h), now=_now(h))
        self.assertEqual(sig["direction"], "NONE")
        self.assertIn("NO SIGNAL", ss.format_signal(sig)[0])

    def test_forming_candle_is_ignored(self):
        h = _hourly(np.full(50, 1.0))
        done = ss._completed(h, 1, h.index[-1].to_pydatetime() + timedelta(minutes=30))
        self.assertEqual(len(done), len(h) - 1)


class ScorecardTests(unittest.TestCase):
    def test_short_scored_after_24h_and_not_repeated_within_24h(self):
        h = _hourly(np.concatenate([np.full(10, 1.0), np.full(40, 0.9)]))
        state = {}
        t0 = h.index[5].to_pydatetime()
        ss.record_and_score(state, {"direction": "SHORT", "reason": "x"}, 1.0, h, now=t0)
        ss.record_and_score(state, {"direction": "SHORT", "reason": "x"}, 1.0, h, now=t0 + timedelta(hours=3))
        self.assertEqual(len(state["scalper_signals"]["calls"]), 1)
        rec = ss.record_and_score(state, {"direction": "NONE"}, 0.9, h, now=t0 + timedelta(hours=25))
        self.assertEqual((rec["SHORT"]["scored"], rec["SHORT"]["wins"]), (1, 1))
        self.assertAlmostEqual(rec["SHORT"]["avg"], 10.0, places=3)

    def test_watch_is_judged_as_a_long(self):
        h = _hourly(np.concatenate([np.full(10, 1.0), np.full(40, 0.9)]))
        state = {}
        t0 = h.index[5].to_pydatetime()
        ss.record_and_score(state, {"direction": "WATCH", "reason": "x"}, 1.0, h, now=t0)
        rec = ss.record_and_score(state, {"direction": "NONE"}, 0.9, h, now=t0 + timedelta(hours=25))
        self.assertEqual((rec["WATCH"]["scored"], rec["WATCH"]["wins"]), (1, 0))
        self.assertIn("Live: 0/1", "\n".join(ss.format_signal({"direction": "WATCH", "reason": "r"}, rec)))


if __name__ == "__main__":
    unittest.main()
