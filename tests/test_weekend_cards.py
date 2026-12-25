"""1.154.87 — PREOPEN_WEEKEND_MARKETS, 周末挂哪几张卡 (the owner: "周末只挂 BTC 可以细分5分钟 15分钟这些的"): on the weekend (Saturday
00:00 to Monday 08:00 Beijing) only the cards picked here are quoted, named as PREOPEN_MARKETS's (all = every card, the default;
none = none) — and of them those PREOPEN_MARKETS has on; PREOPEN_WEEKEND=btc keeps BTC's of them, off none at all. The other cards'
weekend windows are not quoted (window_starts, candidate_problem) and resting ones are withdrawn at the change as a free withdrawal
(resumable); weekdays as ever. The control page has a multi-choice card of the same chips with its own 一键全关, /preopen weekend
cards btc5,btc sets it from Telegram.

Run: python tests/test_weekend_cards.py
"""
import asyncio
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401
import main as m
import preopen as p
import test_preopen as tp  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)

SAT = tp.NOW + 15 * 3600_000  # Saturday 00:00 Beijing (NOW is Friday 09:00)


def settings(**env):
    return m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", **env}).preopen


def shown(**env):
    bot = types.SimpleNamespace(config=m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", **env}))
    return m.Bot.control_value(bot, "PREOPEN_WEEKEND"), m.Bot.control_value(bot, "PREOPEN_WEEKEND_MARKETS")


class WeekendCardsTests(unittest.IsolatedAsyncioTestCase):
    def test_the_setting(self):
        s = settings()
        self.assertEqual((s.weekend, s.weekend_only, s.weekend_mode, s.weekend_pick), (True, frozenset(), "on", None), "all by default: as ever")
        s = settings(PREOPEN_WEEKEND_MARKETS="btc,btc5")
        self.assertEqual((s.weekend, set(s.weekend_only), set(s.weekend_pick)), (True, {"BTC-15M", "BTC-5M"}, {"BTC-15M", "BTC-5M"}))
        s = settings(PREOPEN_WEEKEND_MARKETS="BTC5， eth")  # (any case, the full-width comma)
        self.assertEqual(set(s.weekend_only), {"BTC-5M", "ETH-15M"})
        s = settings(PREOPEN_WEEKEND="btc", PREOPEN_WEEKEND_MARKETS="btc5,eth5")
        self.assertEqual((s.weekend, set(s.weekend_only)), (True, {"BTC-5M"}), "btc: BTC's of the cards picked")
        s = settings(PREOPEN_WEEKEND="btc", PREOPEN_WEEKEND_MARKETS="eth5")
        self.assertEqual((s.weekend, s.weekend_only), (False, frozenset()), "btc and no BTC card picked: no card on the weekend")
        s = settings(PREOPEN_WEEKEND_MARKETS="none")
        self.assertEqual((s.weekend, s.weekend_only, s.weekend_pick), (False, frozenset(), frozenset()), "none: no card on the weekend")
        s = settings(PREOPEN_WEEKEND="off", PREOPEN_WEEKEND_MARKETS="btc5")
        self.assertEqual((s.weekend, s.weekend_only, s.weekend_mode), (False, frozenset(), "off"), "off: the picked cards do not matter")
        self.assertEqual(settings(PREOPEN_WEEKEND_MARKETS="all").weekend_pick, None)
        with self.assertRaisesRegex(ValueError, r"PREOPEN_WEEKEND_MARKETS（周末挂哪几张卡）只能是 .*all 或 none"):
            m.PreopenSettings.from_env({"PREOPEN_15M": "on", "PREOPEN_WEEKEND_MARKETS": "btc,nope"})
        # the control page shows each as it would be written — PREOPEN_WEEKEND as given, the cards picked by their names
        self.assertEqual(shown(), ("on", "all"))
        self.assertEqual(shown(PREOPEN_WEEKEND="btc", PREOPEN_WEEKEND_MARKETS="btc5,btc"), ("btc", "btc,btc5"))
        self.assertEqual(shown(PREOPEN_WEEKEND_MARKETS="none"), ("on", "none"), "none turns the weekend off, not PREOPEN_WEEKEND")
        self.assertEqual(shown(PREOPEN_WEEKEND="off"), ("off", "all"))
        self.assertEqual(shown(PREOPEN_WEEKEND="yes"), ("on", "all"), "an unknown word is on, as it always was")

    def test_the_control_page(self):
        form = m.CONTROL_FORMS["PREOPEN_WEEKEND_MARKETS"]
        self.assertEqual((form["kind"], form["group"], form["none"]), ("multi", "预挂", "none"))
        self.assertEqual(form["options"], m.CONTROL_FORMS["PREOPEN_MARKETS"]["options"], "the same chips as 预挂哪几张卡")
        self.assertTrue(form["nonecap"].startswith("无（周末一张都不挂") and "周六 00:00 到周一 08:00" in form["offask"])
        keys = [k for k, _, _ in m.CONTROL_KEYS]
        self.assertEqual(keys.index("PREOPEN_WEEKEND_MARKETS"), keys.index("PREOPEN_WEEKEND") + 1, "right under 周末也挂")
        label, hint = next((l, h) for k, l, h in m.CONTROL_KEYS if k == "PREOPEN_WEEKEND_MARKETS")
        self.assertEqual(label, "周末挂哪几张卡")
        for want in ("先点“一键全关”，再点亮 BTC 和 BTC 5分", "“周末也挂”选 btc 时只算这里点亮的 BTC 卡", "不算再报价次数"):
            self.assertIn(want, hint)
        self.assertIn("只挂下面“周末挂哪几张卡”点亮的", dict((k, h) for k, _, h in m.CONTROL_KEYS)["PREOPEN_WEEKEND"])
        page = m.CONTROL_PAGE
        # (1.155.10: one wording for a card's own value and one in force — sayValue, card()'s own until 1.155.44's question says it too)
        self.assertIn('s.none&&v===s.none?(s.nonecap||"无（一键全关）")', page)
        self.assertIn("const inf=s.inforce,cur=sayValue(s,inf?inf.value:s.value);", page)
        self.assertIn('if(await ask(s.offask||"一键全关：预挂不再挂任何卡', page)  # (1.154.89: asked in the page, not with confirm())
        for value in ("all", "none", "btc5", ",".join(o[0] for o in form["options"])):  # every value the page can save parses
            m.PreopenSettings.from_env({"PREOPEN_15M": "on", "PREOPEN_WEEKEND_MARKETS": value})

    def test_weekend_ok_and_words(self):
        s = settings(PREOPEN_MARKETS="btc,btc5,btc1h,eth", PREOPEN_WEEKEND_MARKETS="btc5,btc")
        for key, ok in (("BTC-5M", True), ("BTC-15M", True), ("BTC-1H", False), ("ETH-15M", False)):
            self.assertEqual(p.weekend_ok(s, key, SAT + 3600_000), ok, key)
            self.assertTrue(p.weekend_ok(s, key, tp.NOW + 3600_000), "a weekday: every card, as ever")
        self.assertTrue(p.weekend_ok(s, "ETH-15M", SAT + 56 * 3600_000), "Monday 08:00 on: every card again")
        self.assertEqual(p.weekend_words(s), "周末只挂 BTC 15分、BTC 5分", "in the control page's order")
        self.assertEqual(p.weekend_knob(s), "PREOPEN_WEEKEND_MARKETS")
        self.assertEqual(p.weekend_cards(settings()), None)
        lit = settings(PREOPEN_MARKETS="btc", PREOPEN_WEEKEND_MARKETS="btc5")  # picked, but not lit in PREOPEN_MARKETS
        self.assertEqual(p.weekend_cards(lit), [])
        self.assertTrue(p.weekend_words(lit).startswith("周末一张都不挂（“周末挂哪几张卡”点亮的卡都没在“预挂哪几张卡”里点亮"))
        self.assertEqual((p.weekend_words(settings(PREOPEN_WEEKEND="btc")), p.weekend_knob(settings(PREOPEN_WEEKEND="btc"))), ("周末只挂 BTC", "PREOPEN_WEEKEND"))
        none = settings(PREOPEN_WEEKEND_MARKETS="none")
        self.assertEqual((p.weekend_words(none), p.weekend_knob(none)), ("周末不挂", "PREOPEN_WEEKEND_MARKETS"))
        off = settings(PREOPEN_WEEKEND="off", PREOPEN_WEEKEND_MARKETS="btc5")
        self.assertEqual((p.weekend_words(off), p.weekend_knob(off)), ("周末不挂", "PREOPEN_WEEKEND"))

    async def test_windows_status_and_new_listings(self):
        ctl, api, clock = tp.controller(PREOPEN_MARKETS="btc,btc5,eth", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_WEEKEND_MARKETS="btc5")
        found = p.window_starts(tp.NOW, ctl.owner.config, ctl.settings)
        weekend = {r.key for r, s in found if p.on_weekend(s)}
        weekday = {r.key for r, s in found if not p.on_weekend(s)}
        self.assertEqual(weekend, {"BTC-5M"}, "Saturday's windows: BTC 5-minute's alone")
        self.assertEqual(weekday, {"BTC-15M", "BTC-5M", "ETH-15M"}, "Friday's: every card")
        self.assertIn("；周末只挂 BTC 5分（北京时间周六 00:00 到周一 08:00 开始的场次只挂这几张卡）", ctl.status())
        self.assertNotIn("现在是周末", ctl.status())
        clock.ms = SAT + 3600_000
        self.assertIn("\n周末只挂 BTC 5分：现在是周末，其他卡周一 08:00（北京时间）前开始的场次不挂；之后开始的照常提前挂，最早从周日 08:00 起\n", ctl.status() + "\n")
        btc15 = tp.market(stem="btc", at=SAT + 2 * 3600_000, mid=777)
        self.assertEqual(p.candidate_problem(btc15, clock.ms, ctl.owner.config, ctl.settings), "周末只挂 BTC 5分（PREOPEN_WEEKEND_MARKETS）")
        btc5 = tp.market(stem="btc", at=SAT + 2 * 3600_000, mid=778, minutes=5)
        self.assertEqual(p.candidate_problem(btc5, clock.ms, ctl.owner.config, ctl.settings), "")
        ctl.ledger.close()
        # none of the picked cards lit: the weekend quotes nothing, and says so
        ctl, api, clock = tp.controller(PREOPEN_MARKETS="btc", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_WEEKEND_MARKETS="eth5")
        self.assertFalse(any(p.on_weekend(s) for _, s in p.window_starts(tp.NOW, ctl.owner.config, ctl.settings)))
        self.assertIn("；周末一张都不挂（北京时间周六 00:00 到周一 08:00 开始的场次：“周末挂哪几张卡”点亮的卡都没在“预挂哪几张卡”里点亮）", ctl.status())
        clock.ms = SAT + 3600_000
        self.assertIn("\n周末一张都不挂：现在是周末，周一 08:00（北京时间）前开始的场次不挂；之后开始的照常提前挂，最早从周日 08:00 起\n", ctl.status() + "\n")
        ctl.ledger.close()
        # none: as PREOPEN_WEEKEND=off
        ctl, api, clock = tp.controller(PREOPEN_MARKETS="btc", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_WEEKEND_MARKETS="none")
        self.assertIn("；周末不挂（北京时间周六 00:00 到周一 08:00 开始的场次）", ctl.status())
        self.assertEqual(p.candidate_problem(tp.market(at=SAT + 2 * 3600_000, mid=779), tp.NOW, ctl.owner.config, ctl.settings),
                         "周末不挂（PREOPEN_WEEKEND_MARKETS）")
        ctl.ledger.close()

    async def test_a_resting_btc15_weekend_pair_is_withdrawn_free_when_switched(self):
        btc15 = tp.market(stem="btc", at=SAT, mid=321)
        with tempfile.TemporaryDirectory() as folder:
            db = {"STATE_DB": str(Path(folder) / "state.sqlite3")}
            ctl, api, clock = tp.controller([btc15], PREOPEN_MARKETS="btc,btc5", PREOPEN_AHEAD_MINUTES="1440", **db)
            c = p.candidate(btc15, tp.NOW, ctl.owner.config, ctl.settings)
            self.assertIsNotNone(c)
            await ctl.place_pair(c)
            self.assertEqual(ctl.ledger.rows[c["slug"]]["phase"], "active")
            ctl.keep_on_stop = True
            await ctl.on_stop()
            ctl.ledger.close()
            again, _, _ = tp.controller([btc15], PREOPEN_MARKETS="btc,btc5", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_WEEKEND_MARKETS="btc5", **db)
            again.api = again.cancel_api = api
            api.ctl = again
            again.adopt()
            pair = again.ledger.rows[c["slug"]]
            self.assertEqual((pair["phase"], pair["reason"], pair.get("free")), ("closing", "设置不同，撤掉后重新报价", True))
            await again.cancel_pair(pair, pair["reason"])
            await asyncio.gather(*list(again.settling.values()), return_exceptions=True)
            again.ledger.close()
            # ...while a BTC 15-minute weekday window rests on: the pick is the weekend's alone
            friday = tp.market(stem="btc", at=tp.NOW + 4 * 3600_000, mid=322)
            ctl, api, clock = tp.controller([friday], PREOPEN_MARKETS="btc,btc5", PREOPEN_AHEAD_MINUTES="1440", **db)
            c = p.candidate(friday, tp.NOW, ctl.owner.config, ctl.settings)
            await ctl.place_pair(c)
            ctl.keep_on_stop = True
            await ctl.on_stop()
            ctl.ledger.close()
            again, _, _ = tp.controller([friday], PREOPEN_MARKETS="btc,btc5", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_WEEKEND_MARKETS="btc5", **db)
            again.api = again.cancel_api = api
            api.ctl = again
            again.adopt()
            self.assertEqual(again.ledger.rows[c["slug"]]["phase"], "active", "a weekday's window: kept")
            again.keep_on_stop = True
            await again.on_stop()
            again.ledger.close()

    # (/preopen weekend cards …: tests/test_audit_control.py, on a live bot's control record)


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(WeekendCardsTests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("WEEKEND_CARDS_OK")
