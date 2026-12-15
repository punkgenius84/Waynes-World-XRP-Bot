import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import ate_spec  # noqa: E402


class SheetTests(unittest.TestCase):
    def test_fits_discord_limits(self):
        for msg in ate_spec.sheet():
            self.assertLessEqual(len(msg["title"]), 256)
            self.assertLessEqual(len(msg.get("description", "")), 4096)
            self.assertLessEqual(len(msg["fields"]), 25)
            for name, value in msg["fields"]:
                self.assertLessEqual(len(name), 256, name)
                self.assertLessEqual(len(value), 1024, name)
            self.assertLess(ate_spec.embed_size(msg) + 100, 6000, msg["title"])   # +100 for the footer
            self.assertLessEqual(ate_spec.embed_size(msg) + 100, 2000, msg["title"])   # pinnable, one screen

    def test_dollar_examples_follow_the_returns(self):
        self.assertEqual(ate_spec._usd(274.4), "$3,744")
        self.assertEqual(ate_spec._usd(-61.2), "$388")
        text = ate_spec.to_markdown()
        for must in ("$1,000 became about **$3,744**", "+274.4% ($1,000 → $3,744)", "+48% ($1,000 → $1,480)",
                     "-60% ($1,000 → $400)", "+15.0% ($1,000 → $1,150)", "-61.2% ($1,000 → $388)"):
            self.assertIn(must, text)

    def test_states_scope_and_key_results(self):
        text = ate_spec.to_markdown()
        for must in ("Daily (1D) candles only", "XRP spot", "Binance XRPUSDT", "never shorts",
                     "0.10% fee + 0.05% slippage", "Jan 5 2022 to Dec 13 2026", "+274.4%", "34.4% winning trades",
                     "32 trades", "30.4%", "+15.0%", "+265.0%", "64%", "+48%", "LTC -30.0%", "ATOM -25.3%",
                     "Past results do not predict future results", "Not financial advice",
                     "Why ATE m+v stands out", "What the numbers mean", "12 of 12"):
            self.assertIn(must, text)

    def test_taglines_stay_out_of_the_sheet(self):
        self.assertNotIn("ATE ate", ate_spec.to_markdown())

    def test_does_not_give_away_the_recipe(self):
        text = ate_spec.to_markdown()
        for secret in ("200-day", "30-day", "730", "90-day", "90 days", "40/60/80", "Donchian breakout",
                       "6 MACD", "12 trend votes", "BTC filter", "vol target", "Without the add-ons"):
            self.assertNotIn(secret, text)

    def test_all_twelve_holdout_coins_listed(self):
        text = ate_spec.to_markdown()
        self.assertEqual(len(ate_spec.HOLDOUT_SPOT), 12)
        for row in ate_spec.HOLDOUT_SPOT:
            self.assertIn(f"**{row[0]}**", text)

    def test_markdown_copy_is_in_sync(self):
        with open(os.path.join(ROOT, "docs", "ATE_SPEC.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), ate_spec.to_markdown(),
                             "Run: python ate_spec.py --markdown > docs/ATE_SPEC.md")

    def test_post_sends_each_message_without_mentions(self):
        sent = []

        class FakeHook:
            def __init__(self, url, **kw):
                self.kw, self.embeds = kw, []

            def add_embed(self, e):
                self.embeds.append(e)

            def execute(self):
                sent.append(self)
                return mock.Mock(status_code=200)

        import discord_webhook
        with mock.patch.object(discord_webhook, "DiscordWebhook", FakeHook):
            self.assertTrue(ate_spec.post("https://example.invalid/hook"))
        self.assertEqual(len(sent), len(ate_spec.sheet()))
        self.assertTrue(all(h.kw["allowed_mentions"] == {"parse": []} for h in sent))


if __name__ == "__main__":
    unittest.main()
