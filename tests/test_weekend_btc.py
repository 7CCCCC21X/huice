"""1.154.86 — PREOPEN_WEEKEND=btc (the owner: "加个周末可以只挂BTC的选项"): on the weekend (Saturday 00:00 to Monday 08:00 Beijing)
only BTC's cards are quoted — 15-minute, 5-minute, hourly and daily, those PREOPEN_MARKETS has on; the other cards' weekend windows
are not quoted (window_starts, candidate_problem) and resting ones are withdrawn at a settings change as a free withdrawal
(resumable); weekdays as ever. The control page's 周末也挂 has the third choice, /preopen weekend btc sets it.

Run: python tests/test_weekend_btc.py
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401
import main as m
import preopen as p
import test_preopen as tp  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)

SAT = tp.NOW + 15 * 3600_000  # Saturday 00:00 Beijing (NOW is Friday 09:00)
BTC = {"BTC-15M", "BTC-5M", "BTC-1H", "BTC-1D"}


class WeekendBtcTests(unittest.IsolatedAsyncioTestCase):
    def test_the_setting(self):
        cfg = lambda v: m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_WEEKEND": v}).preopen
        on, btc, off = cfg("on"), cfg("btc"), cfg("off")
        self.assertEqual((on.weekend, on.weekend_only), (True, frozenset()))
        self.assertEqual((btc.weekend, set(btc.weekend_only)), (True, BTC))
        self.assertEqual((off.weekend, off.weekend_only), (False, frozenset()))
        self.assertIn(["btc", "btc 周末只挂 BTC"], m.CONTROL_FORMS["PREOPEN_WEEKEND"]["options"])
        self.assertIn("btc = 周末只挂 BTC 的卡", dict((k, h) for k, _, h in m.CONTROL_KEYS)["PREOPEN_WEEKEND"])
        import types
        for value in ("on", "btc", "off"):  # the control page shows the value in force as it would be written
            c = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_WEEKEND": value})
            self.assertEqual(m.Bot.control_value(types.SimpleNamespace(config=c), "PREOPEN_WEEKEND"), value)

    def test_weekend_ok(self):
        btc, off, on = (m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_WEEKEND": v}).preopen for v in ("btc", "off", "on"))
        for key in ("BTC-15M", "BTC-5M", "BTC-1H", "BTC-1D"):
            self.assertTrue(p.weekend_ok(btc, key, SAT + 3600_000), key)
        for key in ("ETH-15M", "BNB-5M", "XAU-15M", "NVDA-15M"):
            self.assertFalse(p.weekend_ok(btc, key, SAT + 3600_000), key)
            self.assertTrue(p.weekend_ok(btc, key, tp.NOW + 3600_000), "a weekday: every card, as ever")
        self.assertTrue(p.weekend_ok(btc, "ETH-15M", SAT + 56 * 3600_000), "Monday 08:00 on: every card again")
        self.assertFalse(p.weekend_ok(btc, "ETH-15M", SAT + 56 * 3600_000 - 1), "Monday's first hours are the weekend's")
        self.assertFalse(p.weekend_ok(off, "BTC-15M", SAT), "off: none, BTC's neither")
        self.assertTrue(p.weekend_ok(on, "ETH-15M", SAT), "on: every card")
        self.assertEqual((p.weekend_words(btc), p.weekend_words(off), p.weekend_words(on)), ("周末只挂 BTC", "周末不挂", ""))

    async def test_windows_and_status(self):
        ctl, api, clock = tp.controller(PREOPEN_MARKETS="btc,eth", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_WEEKEND="btc")
        found = p.window_starts(tp.NOW, ctl.owner.config, ctl.settings)
        weekend = {(r.key, s) for r, s in found if p.on_weekend(s)}
        weekday = {r.key for r, s in found if not p.on_weekend(s)}
        self.assertTrue(weekend and {k for k, _ in weekend} == {"BTC-15M"}, weekend)
        self.assertEqual(weekday, {"BTC-15M", "ETH-15M"}, "Friday's windows: both cards")
        self.assertIn("周末只挂 BTC（北京时间周六 00:00 到周一 08:00 开始的场次只挂 BTC 的卡）", ctl.status())
        clock.ms = SAT + 3600_000
        self.assertIn("\n周末只挂 BTC：现在是周末，其他卡周一 08:00（北京时间）前开始的场次不挂；之后开始的照常提前挂，最早从周日 08:00 起\n", ctl.status() + "\n")
        eth = tp.market(stem="eth", at=SAT + 2 * 3600_000, mid=777)
        self.assertEqual(p.candidate_problem(eth, clock.ms, ctl.owner.config, ctl.settings), "周末只挂 BTC（PREOPEN_WEEKEND）")
        self.assertEqual(p.candidate_problem(tp.market(at=SAT + 2 * 3600_000, mid=778), clock.ms, ctl.owner.config, ctl.settings), "")
        ctl.ledger.close()

    async def test_a_resting_eth_weekend_pair_is_withdrawn_free_when_switched(self):
        eth = tp.market(stem="eth", at=SAT, mid=321)
        with tempfile.TemporaryDirectory() as folder:
            db = {"STATE_DB": str(Path(folder) / "state.sqlite3")}
            ctl, api, clock = tp.controller([eth], PREOPEN_MARKETS="btc,eth", PREOPEN_AHEAD_MINUTES="1440", **db)
            c = p.candidate(eth, tp.NOW, ctl.owner.config, ctl.settings)
            self.assertIsNotNone(c)
            await ctl.place_pair(c)
            self.assertEqual(ctl.ledger.rows[c["slug"]]["phase"], "active")
            ctl.keep_on_stop = True
            await ctl.on_stop()
            ctl.ledger.close()
            again, _, _ = tp.controller([eth], PREOPEN_MARKETS="btc,eth", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_WEEKEND="btc", **db)
            again.api = again.cancel_api = api
            api.ctl = again
            again.adopt()
            pair = again.ledger.rows[c["slug"]]
            self.assertEqual((pair["phase"], pair["reason"], pair.get("free")), ("closing", "设置不同，撤掉后重新报价", True))
            await again.cancel_pair(pair, pair["reason"])
            await asyncio.gather(*list(again.settling.values()), return_exceptions=True)
            again.ledger.close()


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(WeekendBtcTests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("WEEKEND_BTC_OK")
