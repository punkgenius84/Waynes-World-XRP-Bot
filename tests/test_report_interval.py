import unittest
from datetime import datetime, timedelta, timezone

import combined_xrp_intel_report as bot


class ReportIntervalTests(unittest.TestCase):
    now = datetime(2026, 12, 10, 4, 0, tzinfo=timezone.utc)

    def due(self, minutes_ago, manual=False, interval=110):
        state = {} if minutes_ago is None else {
            "last_full_report_utc": (self.now - timedelta(minutes=minutes_ago)).isoformat()}
        return bot.report_due(state, self.now, interval, manual)[0]

    def test_first_report_posts(self):
        self.assertTrue(self.due(None))

    def test_every_15_minute_trigger_posts_once_per_two_hours(self):
        self.assertFalse(self.due(15))
        self.assertFalse(self.due(105))
        self.assertTrue(self.due(110))
        self.assertTrue(self.due(120))

    def test_manual_force_always_posts(self):
        self.assertTrue(self.due(5, manual=True))

    def test_zero_interval_disables_the_cap(self):
        self.assertTrue(self.due(1, interval=0))

    def test_bad_timestamp_does_not_block_reports(self):
        self.assertTrue(bot.report_due({"last_full_report_utc": "garbage"}, self.now, 110, False)[0])


if __name__ == "__main__":
    unittest.main()
