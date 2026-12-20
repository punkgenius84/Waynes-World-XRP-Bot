"""ATE daily signal: frozen code unchanged, same positions as the walk-forward test, safe fallbacks."""
import hashlib
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import ate_signal as A  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "ate_xrp_btc_daily.csv")
OHLCV = ["open", "high", "low", "close", "volume"]


def _fixture():
    fx = pd.read_csv(FIXTURE, index_col=0, parse_dates=True)
    return fx[OHLCV], fx[["btc_close"]].rename(columns={"btc_close": "close"}), fx["expected_pos"]


class FrozenCodeTests(unittest.TestCase):
    def test_indicator_files_match_the_frozen_hashes(self):
        with open(os.path.join(ROOT, "ate_indicator", "FROZEN_SHA256.txt")) as f:
            lines = [ln.split() for ln in f if ln.strip()]
        self.assertEqual(len(lines), 6)
        for digest, path in lines:
            with open(os.path.join(ROOT, path), "rb") as fh:
                self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), digest, f"{path} was changed")


class SignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.xrp, cls.btc, cls.expected = _fixture()

    def test_positions_match_the_walk_forward_backtest(self):
        """The fixture's expected_pos came from the research repo's walk-forward on Binance data."""
        pos = A.positions(self.xrp, self.btc["close"])
        exp = self.expected.dropna()
        self.assertGreater(len(exp), 700)
        self.assertGreater((exp > 0).sum(), 100)        # the window holds long and flat stretches
        np.testing.assert_allclose(pos.reindex(exp.index).to_numpy(), exp.to_numpy(), atol=1e-6)

    def test_latest_signal_does_not_use_later_days(self):
        exp = self.expected.dropna()
        for day in (exp[exp > 0].index[-1], exp.index[-200], exp.index[-1]):
            sig = A.compute_signal(self.xrp.loc[:day], self.btc.loc[:day])
            self.assertEqual(sig["date"], day.date().isoformat())
            self.assertAlmostEqual(sig["size"], float(exp[day]), places=6)
            self.assertTrue(0.0 <= sig["size"] <= 1.0)

    def test_btc_below_200_day_means_flat_with_that_reason(self):
        b = self.btc["close"]
        days = [d for d in self.expected.dropna().index if b.loc[:d].iloc[-1] < b.loc[:d].tail(200).mean()]
        day = days[-1]
        sig = A.compute_signal(self.xrp.loc[:day], self.btc.loc[:day])
        self.assertFalse(sig["btc_up"])
        self.assertEqual(sig["size"], 0.0)
        self.assertIn("BTC is below its 200-day average", A.reason(sig))

    def test_btc_trigger_is_the_close_that_lifts_btc_over_its_next_average(self):
        day = self.expected.dropna().index[-1]
        sig = A.compute_signal(self.xrp.loc[:day], self.btc.loc[:day])
        b = self.btc["close"].loc[:day]
        x = sig["btc_trigger"]
        for close, above in ((x * 1.0001, True), (x * 0.9999, False)):
            nxt = pd.concat([b, pd.Series([close], index=[b.index[-1] + pd.Timedelta(days=1)])])
            self.assertEqual(bool(nxt.iloc[-1] > nxt.tail(200).mean()), above)
        self.assertEqual(sig["votes_up"] + sig["votes_down"] <= sig["votes_n"], True)
        xrp = self.xrp["close"].loc[:day]
        self.assertEqual(sig["down_counts"], bool(xrp.iloc[-1] < xrp.tail(200).mean()))

    def test_xrp_levels_match_the_frozen_code_one_close_either_side(self):
        # On the latest fixture day, the level reported is where the frozen ATE flips, checked
        # directly by adding one close just past it and one just short of it.
        from ate_indicator.candidates import adaptive_trend_ensemble
        day = self.expected.dropna().index[-1]
        xrp = self.xrp.loc[:day]
        sig = A.compute_signal(xrp, self.btc.loc[:day])
        lv, full = sig["levels"], sig["full_size"]

        def passes(x):
            d = A._with_next_close(xrp, x)
            return float(adaptive_trend_ensemble(d, full).iloc[-1]) > 0

        key = "xrp_flat" if sig["size"] > 0 else "xrp_fire"
        level = lv.get(key)
        if level is None:
            # No level means the XRP side already passes (flat case) or no close in range flips it.
            last = float(xrp["close"].iloc[-1])
            edge = last * (1 + A.MAX_UP) if key == "xrp_fire" else last * (1 - A.MAX_DOWN)
            self.assertTrue(lv.get("xrp_ok") if key == "xrp_fire" and lv.get("xrp_ok") else
                            passes(edge) == (key == "xrp_flat"))
            return
        if key == "xrp_fire":
            self.assertTrue(passes(level * 1.0005))
            self.assertFalse(passes(level * 0.9995))
        else:
            self.assertFalse(passes(level * 0.9995))
            self.assertTrue(passes(level * 1.0005))

    def test_short_history_gives_no_signal(self):
        self.assertIsNone(A.compute_signal(self.xrp.tail(500), self.btc.tail(500)))


class FormatTests(unittest.TestCase):
    def _sig(self, **kw):
        base = {"date": "2026-12-12", "size": 0.54, "since": "2026-12-01", "setting": {}, "votes_up": 9,
                "votes_n": 12, "btc_up": True, "btc": 110.0, "btc_sma200": 100.0, "vol": 0.9,
                "target": 0.6, "full_size": True}
        return {**base, **kw}

    def test_long_field_has_size_filter_reason_and_disclaimer(self):
        name, text = A.format_field(self._sig(), "Coinbase")
        self.assertIn("XRP spot", name)
        self.assertIn("**LONG 54%**", text)
        self.assertIn("since Dec 1", text)
        self.assertIn("BTC 200-day filter: ON", text)
        self.assertIn("+10.0%", text)
        self.assertIn("9 of 12 trend votes up", text)
        self.assertIn("volatility is 90% vs a 60% target", text)
        self.assertIn("not financial advice", text)
        self.assertLessEqual(len(text), 1024)

    def test_flat_on_weak_votes(self):
        _, text = A.format_field(self._sig(size=0.0, votes_up=5))
        self.assertIn("**FLAT**", text)
        self.assertIn("not enough XRP trend votes", text)

    def _flat_sig(self, **lv):
        levels = {"xrp_last": 0.7701, "xrp_ok": False, "btc_level": 69133.0, "xrp_fire": 0.9642,
                  "size_if_fired": 0.3513}
        levels.update(lv)
        return self._sig(size=0.0, votes_up=6, votes_down=6, down_counts=True, xrp_sma200=1.1689,
                         btc_up=False, btc=47601.21, btc_sma200=69121.3, btc_trigger=69133.0,
                         target=0.4, full_size=True, levels=levels)

    def test_flat_trigger_lines_give_both_levels_blocker_size_and_votes(self):
        _, text = A.format_field(self._flat_sig(), "Coinbase")
        self.assertIn("🎯 To fire (next daily close): XRP at or above $0.9642 (+25.2%)", text)
        self.assertIn("BTC above $69,133 (+45.2%), filter OFF • blocked by both", text)
        self.assertIn("If it fired: 35% ($35 of $100, $351 of $1,000)", text)
        self.assertIn("Votes: 6 up, 6 down, 0 neutral of 12, down votes count while XRP is under its 200-day avg ($1.1689)", text)
        self.assertIn("needs up minus down of 7+ (full-size setting), now +0", text)
        self.assertIn("not financial advice", text)
        self.assertLessEqual(len(text), 1024)

    def test_vote_line_counts_neutral_votes(self):
        line = A.trigger_line(self._flat_sig() | {"votes_down": 4})
        self.assertIn("Votes: 6 up, 4 down, 2 neutral of 12", line)
        self.assertIn("now +2", line)

    def test_flat_with_xrp_ready_is_blocked_by_btc_only(self):
        line = A.trigger_line(self._flat_sig(xrp_ok=True, xrp_fire=None, size_if_fired=0.58))
        self.assertIn("XRP votes already pass", line)
        self.assertIn("blocked by BTC", line)
        self.assertNotIn("blocked by both", line)
        self.assertIn("If it fired: 58% ($58 of $100, $580 of $1,000)", line)

    def test_flat_with_btc_on_is_blocked_by_xrp_only(self):
        sig = self._flat_sig()
        sig.update(btc_up=True, btc=110.0, btc_trigger=99.0, down_counts=False)
        line = A.trigger_line(sig)
        self.assertIn("BTC filter ON (BTC $110.00, needs to stay above $99.00)", line)
        self.assertIn("blocked by XRP", line)
        self.assertIn("down votes don't count", line)

    def test_long_shows_holding_size_and_flat_levels(self):
        sig = self._sig(size=0.58, votes_up=9, votes_down=0, down_counts=False, btc_trigger=99.0,
                        levels={"xrp_last": 1.0, "xrp_ok": True, "btc_level": 99.0, "xrp_flat": 0.88})
        line = A.trigger_line(sig)
        self.assertIn("🎯 Holding 58% ($58 of $100, $580 of $1,000)", line)
        self.assertIn("Goes flat on a daily close of XRP at or below $0.8800 (-12.0%), or BTC below $99.00 (-10.0%)", line)
        self.assertIn("needs up minus down of 7+ (full-size setting), now +9", line)

    def test_old_signal_without_details_has_no_trigger_line(self):
        self.assertEqual(A.trigger_line(self._sig()), "")
        _, text = A.format_field(self._sig())
        self.assertNotIn("🎯", text)

    def test_missing_data_still_says_not_financial_advice(self):
        _, text = A.format_field(None)
        self.assertIn("Not available this run", text)
        self.assertIn("not financial advice", text)

    def test_build_field_never_raises(self):
        with mock.patch.object(A, "fetch_daily", side_effect=RuntimeError("boom")):
            name, text = A.build_field()
        self.assertIn("Not available", text)


class DataTests(unittest.TestCase):
    def test_todays_forming_candle_is_dropped(self):
        idx = pd.date_range("2026-12-10", periods=4, freq="1D", tz="UTC")
        df = pd.DataFrame({c: 1.0 for c in OHLCV}, index=idx)
        out = A._closed_days(df, datetime(2026, 12, 13, 15, tzinfo=timezone.utc))
        self.assertEqual(out.index[-1].date().isoformat(), "2026-12-12")

    def test_falls_back_to_second_source(self):
        xrp, _, _ = _fixture()
        now = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
        df, src = A.fetch_daily("XRP", now=now, fetchers=[("Coinbase", lambda: None), ("CryptoCompare", lambda: xrp)])
        self.assertEqual(src, "CryptoCompare")
        self.assertEqual(len(df), len(xrp))

    def test_too_little_history_is_rejected(self):
        xrp, _, _ = _fixture()
        df, src = A.fetch_daily("XRP", fetchers=[("Coinbase", lambda: xrp.tail(300))])
        self.assertIsNone(df)

    def test_coinbase_pages_and_parses(self):
        calls = []

        def fake_get(url, params, headers, timeout):
            calls.append(params)
            end = pd.Timestamp(params["end"])
            days = pd.date_range(end=end.floor("D"), periods=300, freq="1D")
            rows = [[int(d.timestamp()), 1.0, 2.0, 1.5, 1.8, 10.0] for d in days][::-1]
            return mock.Mock(status_code=200, json=lambda: rows)

        df = A.fetch_coinbase_daily("XRP", days=700, get=fake_get)
        self.assertGreaterEqual(len(calls), 3)
        self.assertEqual(list(df.columns), OHLCV)
        self.assertTrue(df.index.is_monotonic_increasing)
        self.assertEqual(df["close"].iloc[0], 1.8)

    def test_cryptocompare_parses(self):
        pts = [{"time": 1700000000 + 86400 * i, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volumefrom": 3}
               for i in range(5)] + [{"time": 1, "open": 0, "high": 0, "low": 0, "close": 0, "volumefrom": 0}]
        fake = mock.Mock(return_value=mock.Mock(json=lambda: {"Response": "Success", "Data": {"Data": pts}}))
        df = A.fetch_cryptocompare_daily("XRP", get=fake)
        self.assertEqual(len(df), 5)
        self.assertEqual(df["volume"].iloc[0], 3)


if __name__ == "__main__":
    unittest.main()


class ReportWiringTests(unittest.TestCase):
    """The XRP report's second message carries the ATE field first; other coins don't get it."""

    def _run(self, coin, sig=None, st=None, env=None):
        import combined_xrp_intel_report as r
        sent = []
        hooks = []

        class FakeHook:
            def __init__(self, url, rate_limit_retry=True, **kw):
                self.url = url
                self.embeds = []
                self.kw = kw
                hooks.append(self)

            def add_embed(self, e):
                self.embeds.append(e)

            def add_file(self, file, filename):
                pass

            def execute(self):
                sent.append(self.embeds)
                return mock.Mock(status_code=200)

        idx = pd.date_range("2026-10-01", periods=1500, freq="1h", tz="UTC")
        c = pd.Series(1 + 0.1 * np.sin(np.arange(1500) / 30), index=idx)
        hourly = pd.DataFrame({"open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": 1000.0})
        agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
        df_4h, df_d = hourly.resample("4h").agg(agg), hourly.resample("1D").agg(agg)
        field = ("🧠 ATE Daily Signal (XRP spot)", "**FLAT** test • not financial advice")
        envs = {f"DISCORD_WEBHOOK_{coin}": "https://example.invalid/hook", "DISCORD_PING_USER_ID": ""}
        envs.update(env or {})
        st = {} if st is None else st
        with mock.patch.dict(os.environ, envs), \
                mock.patch.object(r, "state", st), \
                mock.patch.object(r, "DiscordWebhook", FakeHook), \
                mock.patch.object(r, "fetch_histominute", return_value=None), \
                mock.patch.object(r, "resolve_spot_price", return_value=(float(c.iloc[-1]), "test")), \
                mock.patch.object(r, "build_discord_chart_images", return_value=[]), \
                mock.patch.object(r, "outlook_fields", return_value=[("📅 Week-End Outlook", "x")]), \
                mock.patch.object(r.ate_signal, "build_report", return_value=(*field, sig)) as bf:
            r.send_report(coin, hourly, df_4h, df_d)
        self.hooks, self.state = hooks, st
        return sent, bf

    def test_xrp_gets_the_field_first_in_the_outlook_post(self):
        sent, bf = self._run("XRP")
        bf.assert_called_once()
        outlook = sent[-1][0]
        self.assertEqual(outlook.fields[0]["name"], "🧠 ATE Daily Signal (XRP spot)")

    def test_other_coins_are_unchanged(self):
        sent, bf = self._run("BTC")
        bf.assert_not_called()
        for msg in sent:
            for e in msg:
                self.assertNotIn("ATE", " ".join(f["name"] for f in e.fields))


def _ping_sig(date="2026-12-14", size=0.52, **kw):
    base = {"date": date, "size": size, "since": date, "setting": {}, "votes_up": 9, "votes_n": 12,
            "btc_up": True, "btc": 110.0, "btc_sma200": 100.0, "vol": 0.9, "target": 0.6, "full_size": True}
    base.update(kw)
    return base


class FlipPingTests(unittest.TestCase):
    def test_flip_events(self):
        prev = {"date": "2026-12-13", "size": 0.0}
        self.assertEqual(A.flip_event(prev, _ping_sig(size=0.52)), "long")
        self.assertEqual(A.flip_event({"date": "2026-12-13", "size": 0.5}, _ping_sig(size=0.0)), "flat")
        self.assertEqual(A.flip_event({"date": "2026-12-13", "size": 0.5}, _ping_sig(size=0.61)), "resize")
        self.assertEqual(A.flip_event({"date": "2026-12-13", "size": 0.5}, _ping_sig(size=0.60)), "resize")
        self.assertIsNone(A.flip_event({"date": "2026-12-13", "size": 0.5}, _ping_sig(size=0.55)))
        self.assertIsNone(A.flip_event(prev, _ping_sig(size=0.0)))

    def test_same_day_never_pings_twice(self):
        st = {A.PING_STATE_KEY: {"date": "2026-12-13", "size": 0.0}}
        plan = A.plan_ping(st, _ping_sig(size=0.52))
        self.assertIn("LONG 52%", plan["content"])
        st[A.PING_STATE_KEY] = plan["record"]
        self.assertIsNone(A.plan_ping(st, _ping_sig(size=0.52)))      # 2 hours later, same close
        self.assertIsNone(A.plan_ping(st, _ping_sig(date="2026-12-12", size=0.0)))  # older data

    def test_first_run_only_records_a_baseline(self):
        plan = A.plan_ping({}, _ping_sig(size=0.52))
        self.assertIsNone(plan["content"])
        self.assertEqual(plan["record"], {"date": "2026-12-14", "size": 0.52})

    def test_quiet_day_moves_the_baseline(self):
        plan = A.plan_ping({A.PING_STATE_KEY: {"date": "2026-12-13", "size": 0.5}}, _ping_sig(size=0.55))
        self.assertIsNone(plan["content"])
        self.assertEqual(plan["record"]["date"], "2026-12-14")

    def test_user_id_parsing(self):
        self.assertEqual(A.ping_user_id(" 123456789012345678 "), "123456789012345678")
        self.assertEqual(A.ping_user_id("<@123456789012345678>"), "123456789012345678")
        self.assertIsNone(A.ping_user_id("@wayne"))
        self.assertIsNone(A.ping_user_id(""))

    def test_text_mentions_only_when_id_given(self):
        prev = {"date": "2026-12-13", "size": 0.5}
        t = A.ping_text("flat", _ping_sig(size=0.0, btc_up=False), prev, "123456789012345678")
        self.assertTrue(t.startswith("<@123456789012345678> "))
        self.assertIn("went FLAT", t)
        self.assertIn("ATE Indicator Alert", t)
        self.assertIn("not financial advice", t)
        self.assertNotIn("<@", A.ping_text("flat", _ping_sig(size=0.0), prev))


class FlipPingWiringTests(ReportWiringTests):
    UID = "123456789012345678"

    def test_xrp_flip_sends_a_separate_mention_post(self):
        st = {A.PING_STATE_KEY: {"date": "2026-12-13", "size": 0.0}}
        self._run("XRP", sig=_ping_sig(size=0.52), st=st, env={"DISCORD_PING_USER_ID": self.UID})
        pings = [h for h in self.hooks if h.kw.get("content")]
        self.assertEqual(len(pings), 1)
        self.assertTrue(pings[0].kw["content"].startswith(f"<@{self.UID}>"))
        self.assertEqual(pings[0].kw["allowed_mentions"], {"parse": [], "users": [self.UID]})
        self.assertEqual(self.state[A.PING_STATE_KEY], {"date": "2026-12-14", "size": 0.52})

    def test_alert_goes_to_the_report_channel_by_default(self):
        st = {A.PING_STATE_KEY: {"date": "2026-12-13", "size": 0.0}}
        self._run("XRP", sig=_ping_sig(size=0.52), st=st, env={"DISCORD_WEBHOOK_ATE_ALERTS": ""})
        pings = [h for h in self.hooks if h.kw.get("content")]
        self.assertEqual([h.url for h in pings], ["https://example.invalid/hook"])

    def test_alert_uses_its_own_channel_when_set(self):
        st = {A.PING_STATE_KEY: {"date": "2026-12-13", "size": 0.0}}
        self._run("XRP", sig=_ping_sig(size=0.52), st=st,
                  env={"DISCORD_WEBHOOK_ATE_ALERTS": "https://example.invalid/alerts"})
        pings = [h for h in self.hooks if h.kw.get("content")]
        self.assertEqual([h.url for h in pings], ["https://example.invalid/alerts"])
        self.assertTrue(all(h.url == "https://example.invalid/hook" for h in self.hooks if not h.kw.get("content")))

    def test_no_flip_no_ping(self):
        st = {A.PING_STATE_KEY: {"date": "2026-12-13", "size": 0.0}}
        self._run("XRP", sig=_ping_sig(size=0.0), st=st, env={"DISCORD_PING_USER_ID": self.UID})
        self.assertFalse([h for h in self.hooks if h.kw.get("content")])
        self.assertEqual(self.state[A.PING_STATE_KEY]["date"], "2026-12-14")

    def test_failed_ping_keeps_the_old_baseline(self):
        import combined_xrp_intel_report as r
        st = {A.PING_STATE_KEY: {"date": "2026-12-13", "size": 0.0}}

        class FailHook:
            def __init__(self, url, **kw):
                self.kw = kw

            def execute(self):
                return mock.Mock(status_code=500)

        with mock.patch.dict(os.environ, {"DISCORD_PING_USER_ID": self.UID}), \
                mock.patch.object(r, "state", st), mock.patch.object(r, "DiscordWebhook", FailHook):
            self.assertFalse(r.send_ate_ping("XRP", "https://example.invalid/hook", _ping_sig(size=0.52)))
        self.assertEqual(st[A.PING_STATE_KEY], {"date": "2026-12-13", "size": 0.0})
