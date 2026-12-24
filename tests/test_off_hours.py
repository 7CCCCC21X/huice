"""1.155.48 — PREOPEN_OFF_HOURS, 每天哪些时间段不挂 (the owner, 12-24: "预挂指定时间段关闭的"): the pre-open quotes keep out of these
hours of the Beijing day — no window starting in them is quoted, whatever the card and the day, and what already rests in one is
withdrawn when the hours are set (a free withdrawal: it is quoted again as soon as they no longer cover it). Written as
RULE_FAST_HOURS is: 00:00-06:00, several with commas, over midnight too; a span's beginning in, its end out. None by default.

Run: python tests/test_off_hours.py
"""
import asyncio
import datetime as dt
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

MIN = 60_000
HOUR = 60 * MIN  # tp.NOW is Friday 11-06 09:00 Beijing
AT = lambda h, mi=0, d=6: int(dt.datetime(2026, 11, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
CLOCK = lambda ms: dt.datetime.fromtimestamp(ms / 1000, m.BEIJING).strftime("%H:%M")


def settings(**env):
    return m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", **env}).preopen


def shown(**env):
    return m.Bot.control_value(types.SimpleNamespace(config=m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", **env})), "PREOPEN_OFF_HOURS")


class OffHoursTests(unittest.IsolatedAsyncioTestCase):
    def test_the_setting(self):
        self.assertEqual((settings().off_hours, m.PreopenSettings.__dataclass_fields__["off_hours"].default, shown()), ((), (), "off"), "none by default")
        for written, spans, back in (("00:00-06:00", ((0, 360),), "00:00-06:00"), ("0-6", ((0, 360),), "00:00-06:00"),
                                     ("23:00-02:00", ((1380, 120),), "23:00-02:00"), ("01:00-02:30，13:15～14:00", ((60, 150), (795, 840)), "01:00-02:30,13:15-14:00"),
                                     ("22:00-24:00", ((1320, 1440),), "22:00-24:00"), ("22:00-00:00", ((1320, 1440),), "22:00-24:00"),
                                     ("off", (), "off"), ("关", (), "off"), ("", (), "off")):
            self.assertEqual((settings(PREOPEN_OFF_HOURS=written).off_hours, shown(PREOPEN_OFF_HOURS=written)), (spans, back), written)
        self.assertEqual(settings(PREOPEN_OFF_HOURS="00:00-24:00").off_hours, ((0, 1440),), "the whole day, written out")
        # (00:00-00:00 read as the whole day too: every quote off the book for a span that looks like none)
        for bad in ("夜里", "00:00", "06:00-06:00", "00:00-00:00", "0-0", "01:00-02:00,00:00-00:00", "25:00-26:00", "00:70-06:00", "0:00-6:00-7:00"):
            with self.assertRaisesRegex(ValueError, "PREOPEN_OFF_HOURS（预挂每天不挂的时间段）", msg=bad):
                m.PreopenSettings.from_env({"PREOPEN_15M": "on", "PREOPEN_OFF_HOURS": bad})
        with self.assertRaisesRegex(ValueError, r"off = 每天都挂），现在是“夜里”"):
            m.PreopenSettings.from_env({"PREOPEN_15M": "on", "PREOPEN_OFF_HOURS": "夜里"})
        # the rule taker's hours are written and refused in their own words, as before
        self.assertEqual([m.day_spans(x) for x in ("01:00-07:00", "00:00-00:00", "00:00-24:00")], [((60, 420),), ((0, 1440),), ((0, 1440),)])
        with self.assertRaisesRegex(ValueError, r"RULE_FAST_HOURS 写成 .*off = 不做），现在是“夜里”"):
            m.day_spans("夜里")

    def test_the_span(self):
        hours = settings(PREOPEN_OFF_HOURS="00:00-06:00,13:00-13:30")
        for at, off in ((AT(23, 59), False), (AT(0), True), (AT(5, 59), True), (AT(6), False), (AT(12, 55), False), (AT(13), True), (AT(13, 25), True), (AT(13, 30), False)):
            self.assertEqual(p.off_hour(hours, at), off, CLOCK(at))
        over = settings(PREOPEN_OFF_HOURS="23:00-02:00")
        for at, off in ((AT(22, 55), False), (AT(23), True), (AT(0, 0, 7), True), (AT(1, 55, 7), True), (AT(2, 0, 7), False)):
            self.assertEqual(p.off_hour(over, at), off, CLOCK(at))
        self.assertTrue(all(p.off_hour(settings(PREOPEN_OFF_HOURS="00:00-24:00"), AT(h)) for h in range(24)), "the whole day")
        self.assertFalse(any(p.off_hour(settings(), AT(h)) for h in range(24)))
        self.assertFalse(p.off_hour(types.SimpleNamespace(), AT(3)), "settings without the field (a stand-in's): none")
        # RULE_FAST_HOURS reads its spans the same way as before (one helper now)
        rule = m.RuleSettings(fast=((1380, 120), (600, 660)))
        self.assertEqual([rule.fast_at(AT(h, mi)) for h, mi in ((22, 59), (23, 0), (1, 59), (2, 0), (9, 59), (10, 0), (10, 59), (11, 0))],
                         [False, True, True, False, False, True, True, False])

    def test_the_control_page(self):
        keys = [k for k, _, _ in m.CONTROL_KEYS]
        self.assertEqual(keys.index("PREOPEN_OFF_HOURS"), keys.index("PREOPEN_MARKETS") + 1, "right under 预挂哪几张卡")
        label, hint = next((l, h) for k, l, h in m.CONTROL_KEYS if k == "PREOPEN_OFF_HOURS")
        self.assertEqual(label, "每天哪些时间段不挂（北京时间）")
        for want in ("按场次的开始时间算", "06:00 开始的照挂", "已经挂着的单会撤掉", "不算再报价次数", "预挂按开始小时",
                     "已经成交了一边的，另一边也撤、之后不再补挂", "BTC 日、ETH 日、BNB 日每天只有一场，北京时间 01:00（美国夏令时 00:00）开始"):
            self.assertIn(want, hint)
        form = m.CONTROL_FORMS["PREOPEN_OFF_HOURS"]
        self.assertEqual((form["kind"], form["group"], form["captions"]), ("text", "预挂", {"off": "每天都挂"}))
        self.assertEqual(form["presets"], ["off", "00:00-06:00", "00:00-08:00", "05:00-08:00"])
        for preset in form["presets"]:  # each reads back as it is written on its button
            self.assertEqual(shown(PREOPEN_OFF_HOURS=preset), preset)

    async def test_set_on_the_page(self):
        with tempfile.TemporaryDirectory() as folder:
            bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREOPEN_15M": "on", "WEB_CONTROL_KEY": "k" * 24}),
                        m.Store(str(Path(folder) / "state.sqlite3")), types.SimpleNamespace(now_ms=lambda: tp.NOW), None)
            value = lambda: next(x["value"] for x in bot.control_payload()["settings"] if x["key"] == "PREOPEN_OFF_HOURS")
            self.assertEqual(value(), "off")
            self.assertTrue(bot.control_set({"PREOPEN_OFF_HOURS": "0:00-6:00"})["ok"])
            self.assertEqual((bot.config.preopen.off_hours, value()), (((0, 360),), "00:00-06:00"))
            for same in ("6:00-6:00", "0:00-0:00"):
                refused = bot.control_set({"PREOPEN_OFF_HOURS": same})
                self.assertFalse(refused["ok"], same)
                self.assertIn("开始和结束不能相同", str(refused))
                self.assertEqual(value(), "00:00-06:00", "a refused one changes nothing")
            self.assertTrue(bot.control_set({"PREOPEN_OFF_HOURS": None})["ok"])
            self.assertEqual((bot.config.preopen.off_hours, value()), ((), "off"))
            bot.store.close()

    async def test_windows_of_every_card(self):
        """window_starts, a day ahead with every card on: exactly the windows starting outside the hours stay."""
        cards = {"PREOPEN_MARKETS": "all", "PREOPEN_AHEAD_MINUTES": "1440"}
        ctl, api, clock = tp.controller(**cards)
        every = p.window_starts(tp.NOW, ctl.owner.config, ctl.settings)
        self.assertNotIn("每天北京时间", ctl.status())
        ctl.ledger.close()
        for written, inside in (("00:00-06:00", lambda t: "00:00" <= t < "06:00"), ("23:00-02:00", lambda t: t >= "23:00" or t < "02:00")):
            ctl, api, clock = tp.controller(PREOPEN_OFF_HOURS=written, **cards)
            self.assertEqual(p.window_starts(tp.NOW, ctl.owner.config, ctl.settings), [(r, s) for r, s in every if not inside(CLOCK(s))])
            gone = {r.key for r, s in every if inside(CLOCK(s))}
            # five-minute, quarter-hour, hourly, daily (noon in New York: 01:00 in Beijing), gold, a US stock's night windows
            self.assertTrue({"BTC-5M", "BTC-15M", "ETH-15M", "BTC-1H", "BTC-1D", "XAU-15M", "NVDA-15M"} <= gone, gone)
            self.assertIn(f"；每天北京时间 {written} 开始的场次不挂", ctl.status())
            # a listing in those hours is turned down with the reason; the first one after them is quoted
            night = tp.market(at=AT(1, 0, 7), mid=901)
            self.assertEqual(p.candidate_problem(night, tp.NOW, ctl.owner.config, ctl.settings), f"每天 {written} 开始的场次不挂（PREOPEN_OFF_HOURS，北京时间）")
            self.assertIsNone(p.candidate(night, tp.NOW, ctl.owner.config, ctl.settings))
            morning = tp.market(at=AT(6, 0, 7), mid=902)
            self.assertEqual(p.candidate_problem(morning, tp.NOW, ctl.owner.config, ctl.settings), "")
            ctl.ledger.close()

    async def test_the_kept_verdicts_follow_a_change(self):
        """window_starts keeps a window's verdict between its calls: the hours set, changed or cleared are in force at the next."""
        ctl, api, clock = tp.controller(PREOPEN_MARKETS="btc", PREOPEN_AHEAD_MINUTES="1440")
        kept: dict = {}
        look = lambda s: [CLOCK(x) for _, x in p.window_starts(tp.NOW, ctl.owner.config, s, kept)]
        plain, hours = ctl.settings, m.dataclasses.replace(ctl.settings, off_hours=((0, 360),))
        self.assertIn("00:15", look(plain))
        self.assertNotIn("00:15", look(hours))
        self.assertIn("06:00", look(hours))
        self.assertIn("00:15", look(plain))
        ctl.ledger.close()

    async def test_a_resting_pair_is_withdrawn_free_when_the_hours_are_set(self):
        """Set while pairs rest: the ones starting in the hours go (PREOPEN_KEEP_PLACED on or off), as a free withdrawal; the others stay."""
        night, day = tp.market(at=tp.NOW + 16 * HOUR, mid=321), tp.market(at=tp.NOW + 4 * HOUR, mid=322)  # Saturday 01:00, today 13:00
        for keep in ("off", "on"):
            with tempfile.TemporaryDirectory() as folder:
                env = {"STATE_DB": str(Path(folder) / "state.sqlite3"), "PREOPEN_MARKETS": "btc", "PREOPEN_AHEAD_MINUTES": "1440", "PREOPEN_KEEP_PLACED": keep}
                ctl, api, clock = tp.controller([night, day], **env)
                slugs = []
                for market in (night, day):
                    c = p.candidate(market, tp.NOW, ctl.owner.config, ctl.settings)
                    await ctl.place_pair(c)
                    slugs.append(c["slug"])
                self.assertEqual([ctl.ledger.rows[s]["phase"] for s in slugs], ["active", "active"])
                ctl.keep_on_stop = True
                await ctl.on_stop()
                ctl.ledger.close()
                again, _, _ = tp.controller([night, day], PREOPEN_OFF_HOURS="00:00-06:00", **env)
                again.api = again.cancel_api = api
                api.ctl = again
                again.adopt()
                rows = [again.ledger.rows[s] for s in slugs]
                self.assertEqual([r["phase"] for r in rows], ["closing", "active"], keep)
                self.assertEqual((rows[0]["reason"], rows[0].get("free")), ("设置不同，撤掉后重新报价", True))
                await again.cancel_pair(rows[0], rows[0]["reason"])
                await asyncio.gather(*list(again.settling.values()), return_exceptions=True)
                again.keep_on_stop = True
                await again.on_stop()
                again.ledger.close()


    async def test_a_level_filled_before_the_hours_is_not_said_to_wait(self):
        """The hours set and lifted again: a level withdrawn with one side filled is that position's, not quoted again — and not counted
        as listed and not placed (已发布未挂…补挂中) to its window's start; one withdrawn unfilled is, until it is back."""
        filled, bare = tp.market(at=AT(1, 0, 7), mid=331), tp.market(at=AT(2, 0, 7), mid=332)
        with tempfile.TemporaryDirectory() as folder:
            env = {"STATE_DB": str(Path(folder) / "state.sqlite3"), "PREOPEN_MARKETS": "btc", "PREOPEN_AHEAD_MINUTES": "1440"}

            async def left(ctl):
                ctl.keep_on_stop = True
                await ctl.on_stop()
                ctl.ledger.close()

            ctl, api, clock = tp.controller([filled, bare], **env)
            slugs = []
            for market in (filled, bare):
                c = p.candidate(market, tp.NOW, ctl.owner.config, ctl.settings)
                await ctl.place_pair(c)
                slugs.append(c["slug"])
            pair, up = ctl.ledger.rows[slugs[0]], ctl.ledger.rows[slugs[0]]["orders"]["up"]
            ctl.apply_fill(up, {"id": up["id"], "status": "FILLED", "amount": "30000000000000000000", "amountFilled": "30000000000000000000"}, pair)
            up["state"] = "final"
            api.rows[up["hash"]].update(status="FILLED", amountFilled="30000000000000000000")
            ctl.ledger.save(pair)
            await left(ctl)
            closed, _, clock = tp.controller([filled, bare], PREOPEN_OFF_HOURS="00:00-06:00", **env)
            closed.api = closed.cancel_api = api
            api.ctl = closed
            closed.adopt()
            for slug in slugs:
                self.assertEqual(closed.ledger.rows[slug]["phase"], "closing", slug)
                await closed.cancel_pair(closed.ledger.rows[slug], closed.ledger.rows[slug]["reason"])
            await asyncio.gather(*list(closed.settling.values()), return_exceptions=True)
            closed.listed_by_card["BTC-15M"] = AT(2, 0, 7)
            self.assertEqual(closed.unplaced()[1] - sum(1 for r, s in p.window_starts(tp.NOW, closed.owner.config, closed.settings) if s <= AT(2, 0, 7)), 0,
                             "in the hours: neither is among the windows looked at")
            await left(closed)
            again, _, clock = tp.controller([filled, bare], **env)
            again.api = again.cancel_api = api
            api.ctl = again
            again.adopt()
            again.listed_by_card["BTC-15M"] = AT(2, 0, 7)
            self.assertTrue(p.has_fill(again.ledger.rows[slugs[0]]) and not p.has_fill(again.ledger.rows[slugs[1]]))
            self.assertEqual([again.ledger.rows[s]["phase"] == "active" for s in slugs], [False, False])
            listed = sum(1 for r, s in p.window_starts(tp.NOW, again.owner.config, again.settings) if s <= AT(2, 0, 7))
            self.assertEqual(again.unplaced()[:2], (listed - 1, listed - 1), "all the listed windows but the filled one's")
            held = again.ledger.rows[slugs[0]]
            again.ledger.rows[slugs[0]] = {**held, "orders": {side: {**o, "filled": 0} for side, o in held["orders"].items()}}
            self.assertEqual(again.unplaced()[1], listed, "(with nothing filled it would wait like the other)")
            again.ledger.rows[slugs[0]] = held
            await left(again)

    async def test_the_probe_and_the_listing_time_after_the_hours(self):
        """/preopen probe says the hours when they leave nothing to look at; the first listing seen after them is no measure of how
        well the listing time is foreseen (the windows were not looked for meanwhile: it came six hours "late")."""
        for hours, words in (("", "2 小时内没有要看的场次（不在交易时段）"), ("08:00-24:00", "2 小时内没有要看的场次（不在交易时段，或在每天不挂的 08:00-24:00 里）")):
            ctl, api, clock = tp.controller(PREOPEN_MARKETS="unitree" if not hours else "btc", **({"PREOPEN_OFF_HOURS": hours} if hours else {}))
            at = tp.NOW + (24 * HOUR if not hours else 0)  # Saturday 09:00 (no 宇树 session), today 09:00
            self.assertIn(words, "\n".join(await p.probe(api, ctl.owner.config, ctl.settings, at)))
            ctl.ledger.close()
        ctl, api, clock = tp.controller(PREOPEN_MARKETS="btc")
        card = next(r for r in m.preopen_cards() if r.key == "BTC-15M")
        seen = AT(0, 0, 7)
        for came, kept in ((3_000, [3_000]), (-2_000, [3_000, -2_000]), (card.cycle_ms - 1, [3_000, -2_000, card.cycle_ms - 1]),
                           (card.cycle_ms, [3_000, -2_000, card.cycle_ms - 1]), (6 * HOUR, [3_000, -2_000, card.cycle_ms - 1])):
            ctl.listed_at[card.key] = seen
            clock.ms = seen + card.cycle_ms + came
            ctl.note_listing(card, clock.ms + 24 * HOUR, {card.key: seen})
            self.assertEqual((list(ctl.listing_deltas), ctl.listed_at[card.key]), (kept, clock.ms), "the rhythm's anchor moves in any case")
        ctl.ledger.close()


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(OffHoursTests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("OFF_HOURS_OK")
