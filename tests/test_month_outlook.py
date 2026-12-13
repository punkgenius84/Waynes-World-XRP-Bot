"""Month-end outlook: range math, odds, scorecard."""
import os
import sys
import unittest
from datetime import datetime, timezone

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import month_outlook as mo  # noqa: E402


def _daily(n=300, start="2026-02-01", drift=0.0, vol=0.03, seed=1, end_price=1.0):
    rng = np.random.default_rng(seed)
    steps = rng.normal(drift, vol, n)
    close = end_price * np.exp(np.cumsum(steps) - np.cumsum(steps)[-1])
    idx = pd.date_range(start, periods=n, freq="1D", tz="UTC")
    return pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99, "close": close, "volume": 1.0}, index=idx)


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.df = _daily()
        self.now = (self.df.index[-1] + pd.Timedelta(hours=12)).to_pydatetime()

    def test_percentiles_are_ordered_and_days_left_is_to_next_month(self):
        p = mo.project_month_end(self.df, 1.0, now=self.now, levels=[1.1, 0.9])
        self.assertLess(p["p10"], p["p25"]); self.assertLess(p["p25"], p["p50"])
        self.assertLess(p["p50"], p["p75"]); self.assertLess(p["p75"], p["p90"])
        target = datetime.fromisoformat(p["target"])
        self.assertEqual((target.day, target.hour), (1, 0))
        self.assertAlmostEqual(p["days_left"], (target - self.now.astimezone(timezone.utc)).total_seconds() / 86400, places=3)

    def test_odds_shrink_with_distance_and_any_day_is_at_least_month_end(self):
        p = mo.project_month_end(self.df, 1.0, now=self.now, levels=[1.05, 1.2, 0.95, 0.8])
        odds = {o["level"]: o for o in p["odds"]}
        self.assertGreater(odds[1.05]["month_end"], odds[1.2]["month_end"])
        self.assertGreater(odds[0.95]["month_end"], odds[0.8]["month_end"])
        for o in p["odds"]:
            self.assertGreaterEqual(o["any_daily_close"] + 1e-9, o["month_end"])

    def test_wider_volatility_widens_the_range(self):
        calm = mo.project_month_end(_daily(vol=0.01), 1.0, now=self.now)
        wild = mo.project_month_end(_daily(vol=0.06), 1.0, now=self.now)
        self.assertGreater(wild["p90"] / wild["p10"], calm["p90"] / calm["p10"])

    def test_too_little_history_returns_none(self):
        self.assertIsNone(mo.project_month_end(_daily(n=60), 1.0, now=self.now))

    def test_forming_day_is_excluded(self):
        closes = mo._complete_daily_closes(self.df, self.now)
        self.assertLess(closes.index[-1], pd.Timestamp(self.now).normalize())


class ScorecardTests(unittest.TestCase):
    def test_first_call_kept_and_scored_after_month_closes(self):
        df = _daily(n=300, start="2026-01-01")  # through Oct 27
        state = {}
        early = mo.project_month_end(df.loc[:"2026-09-10"], float(df.close.loc["2026-09-10"]),
                                     now=datetime(2026, 9, 10, 12, tzinfo=timezone.utc))
        mo.record_and_score(state, early, df.loc[:"2026-09-10"])
        later = mo.project_month_end(df.loc[:"2026-09-20"], float(df.close.loc["2026-09-20"]),
                                     now=datetime(2026, 9, 20, 12, tzinfo=timezone.utc))
        mo.record_and_score(state, later, df.loc[:"2026-09-20"])
        self.assertEqual(state["month_outlook"]["calls"]["2026-09"]["made_at"], early["made_at"])  # first call kept
        october = mo.project_month_end(df.loc[:"2026-10-05"], float(df.close.loc["2026-10-05"]),
                                       now=datetime(2026, 10, 5, 12, tzinfo=timezone.utc))
        record = mo.record_and_score(state, october, df.loc[:"2026-10-05"])
        call = state["month_outlook"]["calls"]["2026-09"]
        self.assertAlmostEqual(call["actual"], float(df.close.loc["2026-09-30"]))
        self.assertEqual(record["months"], 1)
        self.assertIn("Live record", mo.format_outlook(october, record))


if __name__ == "__main__":
    unittest.main()
