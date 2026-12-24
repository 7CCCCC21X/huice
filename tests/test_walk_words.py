"""1.155.50 (the walkthrough of 1.155.49, its items 15–25 and 27–31): what the bot and its pages say; and how the process ends.

- 15: a reason said once ("…，暂不给建议，暂不给建议", "挂单：不挂单：…，不挂单"); 16: no daily loss line is 不限, not "≤$0";
- 17: /sim is the model trader's page, not a paper trade's of ten cents and a hundred shares; 18: 上证's return is at Shanghai's own
  opening when that comes before the A50's;
- 19: /live orders in words, the rows as Predict sends them only when asked for; 20: the test order's result once, not twice, in the chat
  that asked; 21: the answer to 全部撤单 begins with what was withdrawn; 22: the pre-open mode's last problem with its time, and the
  owner's own pause is none; 23: with the pre-open mode off, what of its day the figure leaves out;
- 24: dates typed the wrong way round; 25: 今天 is another day from midnight on; 27: a filter pressed before the first figures;
  28: the 强制刷新 a refused export points at is there; 29: the phone's filter bar keeps its ground; 30: "最后一小时" finds its settings;
- 31: /prob and /book by name; −0.0¢ and $+20303.99; a typed close's day and time; an unknown market in a list; a refusal names the page's
  own box; "raise the size" only where the size is what is small; /setexchange says what it does (what it does is as before);
- a stop: the process is over once the bot has stopped (run_out), not when the last request in a thread is.

Offline. Run: python tests/test_walk_words.py
"""
import asyncio
import datetime as dt
import json
import logging
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import types
import unittest
from decimal import Decimal as D
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P
import test_preopen as tp      # (its fakes: the controller, the API, a market)
import test_stall_watch as sw  # (Telegram, a bot signed in, the machine's clocks moved by hand)

ADMIN, hsi, WEI = sw.ADMIN, sw.hsi, L.WEI
NOW = sw.NOW


def bj(y: int, mo: int, d: int, h: int = 0, mi: int = 0) -> int:
    return int(dt.datetime(y, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)


def card(at: int, fair: float = 0.70, bids=(("0.55", "300"),), asks=(("0.58", "400"),), **kw):
    return hsi(fair, list(bids), list(asks), at, **kw)


async def ask(bot, text: str, chat: int = ADMIN) -> str:
    """A command as the owner sends it: its answer, notices left out (the messages after it, joined)."""
    before = len(bot.telegram.sent)
    await bot.process_message({"text": text, "chat": {"id": chat}, "from": {"id": ADMIN}, "date": time.time()})
    return "\n".join(said for _, said in bot.telegram.sent[before:])


class Case(unittest.IsolatedAsyncioTestCase):
    maxDiff = None

    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)


class SaidOnce(Case):
    """Items 15, 16, 17."""

    def test_no_advice(self):
        self.assertEqual(m.no_advice("期货锚点是近似值"), "期货锚点是近似值，暂不给建议")
        self.assertEqual(m.no_advice("期货锚点是近似值，暂不给建议"), "期货锚点是近似值，暂不给建议")
        odds = m.close_odds("恒生指数", D("100"), D("101"), 0.02, 1.0, dt.date(2026, 12, 28), D("0.01"), "昨收", "期货", "", "")
        for warn in ("报价 9 分钟前", "期货锚点是近似值，暂不给建议"):
            bad = m.dataclasses.replace(odds, warn=warn)
            book = m.PredictBook("HSI", "x", "1", "x", ((D("0.30"), D("500")),), ((D("0.95"), D("500")),), NOW, 200)
            lines = [x for x in m.book_lines(book, "", bad, NOW) if "暂不给建议" in x]
            self.assertEqual([x.count("暂不给建议") for x in lines], [1], lines)

    async def test_why_nothing_rests_here(self):
        """The odds page's line and its 为什么 part: 不挂单 once."""
        bot = await sw.ready()
        rests = lambda: [bot.sim_why(card(NOW), {}, NOW, taker=whole)["maker"]["text"] for whole in (True, False)]
        for gate, text in (("标的未开盘，不挂单", "不挂单：标的未开盘"), ("盘口过期", "不挂单：盘口过期")):
            with mock.patch.object(bot, "sim_maker_gate", lambda *a, **k: gate):
                self.assertEqual(rests(), [text, text])
        bot.apply_config(m.dataclasses.replace(bot.config, sim_ways="taker"))
        self.assertEqual(rests(), ["不挂单：“做哪种单”选的是只吃单（SIM_WAYS=taker）"] * 2)
        self.assertEqual(m.WEB_PAGE.count("notRest("), 3, "both of the page's places say it once: 挂单：不挂（…）")

    async def test_no_daily_loss_line_is_none(self):
        for cap, want, never in (("0", "日亏损 不限", "日亏损 ≤$0"), ("50", "日亏损 ≤$50", "日亏损 不限")):
            bot = await sw.ready(LIVE_MAX_DAILY_LOSS_USD=cap)
            told = "\n".join(bot.live.summary_lines())
            self.assertIn(want, told)
            self.assertNotIn(never, told)
            page = await ask(bot, "/live")
            self.assertIn("（亏损不设上限" if cap == "0" else "（上限 −$50", page)
            self.assertNotIn("上限 −$0", page)

    def test_what_sim_is(self):
        said = {c.name: c.description for c in m.COMMANDS}["sim"]
        self.assertEqual(said, "原策略按卡片建议的买卖：买入门槛和份数、持仓、成绩（LIVE=on 时真实下单，其他模式只记账）")
        self.assertIn('"（LIVE=on 时真实下单，其他模式只记账）。":"，只记账不下单。"', m.WEB_PAGE)


class Shanghai(Case):
    """Item 18."""

    def test_the_next_opening(self):
        cn = m.CnIndex(True, m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}).holidays["sh"])
        for now, opens in ((bj(2026, 12, 24, 20), bj(2026, 12, 25, 9, 30)), (bj(2026, 12, 25, 9, 29), bj(2026, 12, 25, 9, 30)), (bj(2026, 12, 25, 9, 30), bj(2026, 12, 28, 9, 30)),
                           (bj(2026, 12, 25, 16), bj(2026, 12, 28, 9, 30)), (bj(2026, 9, 24, 16), bj(2026, 9, 28, 9, 30))):  # (09-25 is shut, then a weekend)
            self.assertEqual(cn.next_open(now), opens, m.stamp(now))

    def test_what_the_card_says(self):
        """12-24 in the evening: Singapore is shut until 12-28 09:00, Shanghai opens on 12-25 at 09:30 — and is priced off the index itself then."""
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), m.Store(":memory:"), types.SimpleNamespace(now_ms=lambda: 0, book={}, quotes={}), None)
        bot.cn.close = m.DailyClose(dt.date(2026, 12, 24), D("3850"), D("3840"), "腾讯日K", bj(2026, 12, 24, 15, 30))
        got = bot.sse_odds(bj(2026, 12, 24, 20))
        self.assertEqual(got, "A50 新加坡半日市休市（当晚无夜盘），12-25 09:30 上证开盘后恢复概率")
        bot.cn.close = m.DailyClose(dt.date(2026, 11, 13), D("3850"), D("3840"), "腾讯日K", bj(2026, 11, 13, 15, 30))  # a common weekend: the A50 is back first
        got = bot.sse_odds(bj(2026, 11, 14, 12))
        self.assertTrue(isinstance(got, str) and got.endswith("11-16 09:00 开盘后恢复概率"), got)


class RoundsOnce(Case):
    """/preopen check names a round once, not once for each of its levels."""

    async def test_the_lists_of_the_check(self):
        ctl, api, clock = tp.controller()
        ago = clock.ms - 20 * 60_000
        base = {"phase": "closing", "accounted": False, "cancel_ms": ago, "start_ms": ago, "end_ms": ago + 60_000, "price": "0.47", "reason": "到时撤单"}
        for window, word in (("btc-updown-15m-1", "08:00–08:15"), ("btc-updown-15m-2", "08:15–08:30")):
            for level in ("", "#1", "#2"):
                ctl.ledger.save({**base, "slug": window + level, "name": f"BTC 15分涨跌 {word}",
                                 "orders": {"up": {"state": "unknown", "hash": f"0x{window}{level}u", "filled": 0.0}, "down": {"state": "removed", "hash": f"0x{window}{level}d", "id": "9", "filled": 0.0}}})
        for level in ("", "#1", "#2"):
            ctl.ledger.save({**base, "slug": f"eth-updown-5m-3{level}", "name": "ETH 5分涨跌 08:00–08:05", "settle_wait": {"status": "PRICE_PROPOSED", "result": "", "since": ago},
                             "orders": {"up": {"state": "final", "hash": f"0xe{level}u", "id": "1", "filled": 5.0}, "down": {"state": "final", "hash": f"0xe{level}d", "id": "2", "filled": 0.0}}})
        c = P.candidate(tp.market(mid=77, stem="unitree"), tp.NOW, ctl.owner.config, ctl.settings)
        ctl.parked = {c["slug"] + "#1": (clock.ms + 9_000, c), c["slug"]: (clock.ms + 3_000, c), c["slug"] + "#2@1": (clock.ms + 9_000, c)}
        said = ctl.check().split("\n")
        line = lambda head: next(x for x in said if head in x)
        stuck = line("撤单后超过 15 分钟未结清：")
        self.assertIn("未结清：2 场 6 档：BTC 15分涨跌 08:00–08:15（unknown/removed，到时撤单）；BTC 15分涨跌 08:15–08:30（unknown/removed，到时撤单）", stuck)
        waiting = line("等 Predict 结算")
        self.assertTrue("）：1 场 3 档：ETH 5分涨跌 08:00–08:05（" in waiting and waiting.count("ETH") == 1 and "…" not in waiting, waiting)
        parked = line("新挂：")
        self.assertTrue("等候 1 场 3 档：" in parked and parked.count("等到") == 1 and P.hms(clock.ms + 3_000) in parked, parked)
        self.assertIn("状态未知的订单：6 张：BTC 15分涨跌 08:00–08:15 买涨 47.0¢；", line("状态未知的订单"))
        self.assertEqual([p["slug"] for p in P.one_a_round([{"slug": "a#1"}, {"slug": "b"}, {"slug": "a"}, {"slug": "b#2@3"}])], ["a#1", "b"])
        ctl.ledger.close()


class RealTrader(Case):
    """Items 19 to 23."""

    async def test_the_open_orders_in_words(self):
        bot = await sw.ready()
        api = bot.live.api
        self.assertEqual(await bot.live_action("orders", [], NOW), "Predict 上的开放订单：\n无")
        await sw.job(bot, sw.later(bot, 1), card(bot.market.now_ms()))
        await sw.job(bot, sw.later(bot, 1), card(bot.market.now_ms()))
        self.assertEqual(len(api.open), 1)
        (oid, row), = api.open.items()
        row["market"], row["amountFilled"] = {"id": "101"}, str(30 * WEI)
        api.open["900"] = {"id": "900", "status": "OPEN", "amount": str(50 * WEI), "amountFilled": "0", "market": {"id": "7777"},
                           "order": {"hash": "0xm", "side": 0, "makerAmount": str(20 * WEI), "takerAmount": str(50 * WEI)}}
        api.open["901"] = {"id": "901", "what": "a shape nobody reads"}
        said = (await bot.live_action("orders", [], NOW)).split("\n")
        self.assertEqual(said[0], "Predict 上的开放订单（读到 3 张）：")
        self.assertEqual(said[1], f"#{oid} 买涨 55.0¢×100 恒生指数（OPEN），已成交 30 份")  # (which outcome: by its record)
        self.assertEqual(said[2], "#900 买 40.0¢×50（OPEN）｜不是机器人做的市场（市场号 7777），可能是你手动挂的")
        self.assertEqual(said[3], '{"id": "901", "what": "a shape nobody reads"}', "not the shape it is read by: as it came")
        self.assertEqual(said[-1], "原始数据：/live orders raw")
        # the pre-open mode's: a round's two orders at one price are told apart — by the ledger's index, never by a walk of its records
        led = P.Ledger(":memory:")
        try:
            led.save({"slug": "btc-updown-15m-1#2", "name": "BTC 15分涨跌 08:00–08:15", "market_id": "55", "phase": "active", "accounted": False,
                      "orders": {"up": {"hash": "0xaa", "id": "910", "state": "open", "filled": 0.0}, "down": {"hash": "0xbb", "id": "911", "state": "open", "filled": 0.0}}})
            self.assertEqual([led.side_of(h) for h in ("0xaa", "0xbb", "0xcc", "")], ["up", "down", "", ""])
            led.holder = lambda digest: self.fail("a walk of every record for a word in a list")
            bot.preopen = types.SimpleNamespace(ledger=led)
            for i, digest in (("910", "0xAA"), ("911", "0xbb"), ("912", "0xcc")):
                api.open[i] = {"id": i, "status": "OPEN", "amount": str(50 * WEI), "amountFilled": "0", "market": {"id": "55"},
                               "order": {"hash": digest, "side": 0, "makerAmount": str(20 * WEI), "takerAmount": str(50 * WEI)}}
            said = (await bot.live_action("orders", [], NOW)).split("\n")
            self.assertEqual([x for x in said if x.startswith("#91")], ["#910 买涨 40.0¢×50 BTC 15分涨跌 08:00–08:15（OPEN）", "#911 买跌 40.0¢×50 BTC 15分涨跌 08:00–08:15（OPEN）",
                                                                        "#912 买 40.0¢×50 BTC 15分涨跌 08:00–08:15（OPEN）"])
        finally:
            bot.preopen = None
            led.close()
        # /live: a waiting order's number once
        text = bot.live_text(NOW)
        line = next(x for x in text.split("\n") if f"#{oid}" in x)
        self.assertEqual(line.count(f"#{oid}"), 1, line)
        raw = await bot.live_action("orders", ["raw"], NOW)
        self.assertIn('"takerAmount"', raw)
        self.assertNotIn("原始数据", raw)
        # many of them: the newest twenty, and how many there are; a list not read to its end says so
        api.open.clear()
        api.open.update({str(i): {"id": str(i), "status": "OPEN", "amount": str(50 * WEI), "amountFilled": "0", "market": {"id": "7777"},
                                  "order": {"side": 0, "makerAmount": str(20 * WEI), "takerAmount": str(50 * WEI)}} for i in range(1000, 1026)})
        api.orders_complete = False
        said = (await bot.live_action("orders", [], NOW)).split("\n")
        self.assertEqual((said[0], len(said)), ("Predict 上的开放订单（读到 26+ 张，列出最新的 20 张）：", 22))

    async def test_the_test_orders_result_once(self):
        """The chat that asked is answered with it; another of the owner's is given the notice; the control page's test tells both."""
        bot = await sw.ready(LIVE_NOTIFY="on")
        bot.store.put("subscriptions", {m.subscription_key(c, 0): {"chat": c, "thread": 0, "active": True} for c in (ADMIN, 8)})

        async def test_action(action, words, now_ms, **kw):
            return bot.live_test_done({"at": now_ms}, ["🧪 挂单测试", "✅ 通过"])
        bot.live_action = test_action
        before = len(bot.telegram.sent)
        await ask(bot, "/live test")
        await bot.drain_deliveries()
        sent = bot.telegram.sent[before:]
        self.assertEqual(sorted(chat for chat, _ in sent), [8, ADMIN], sent)
        before = len(bot.telegram.sent)
        await bot.live_action("test", [], NOW)  # (the page's)
        await bot.drain_deliveries()
        self.assertEqual(sorted(chat for chat, _ in bot.telegram.sent[before:]), [8, ADMIN])
        self.assertEqual(L.ANSWERED_CHAT.get(), 0)

    async def with_preopen(self, **env):
        bot = await sw.ready(PREOPEN_15M="on", PREOPEN_DB=":memory:", **env)
        ctl, api, _ = tp.controller()
        self.addCleanup(ctl.ledger.close)
        ctl.alive = True
        bot.preopen = ctl
        return bot, ctl, api

    async def test_a_withdrawal_of_everything_begins_with_what_went(self):
        bot, ctl, _ = await self.with_preopen()

        def no_page():
            raise AssertionError("the whole /preopen page is not part of the answer")
        ctl.status = no_page
        text = await bot.live_cancel_command(["all"], bot.market.now_ms())
        self.assertTrue(text.startswith("已请求撤销预挂单，预挂模式已暂停。"), text)
        self.assertIn("\n预挂的详情：/preopen；恢复预挂：/preopen resume\n", text)
        self.assertIn("\n原策略没有真实挂单可撤。", text)

    async def test_the_modes_last_problem_has_its_time(self):
        _, ctl, _ = await self.with_preopen()
        self.assertEqual(ctl.error_text(), "无")
        ctl.error = "扫描：HTTP 502"
        first = ctl.error_text()
        self.assertEqual(first, f"扫描：HTTP 502（{P.when(ctl.now(), ctl.now())}）")
        self.assertIn(f"最近问题：{first}", ctl.status())
        self.assertEqual(ctl.page_state()["error"] if hasattr(ctl, "page_state") else first, first)
        ctl.error = ""
        self.assertEqual((ctl.error_text(), ctl.error_ms), ("无", 0))

    async def test_what_of_the_modes_day_is_left_out(self):
        bot = await sw.ready(PREOPEN_15M="off")
        for day, want in ((1163.40, "预挂没在运行：它今天赚的 +$1,163.40 不算进这个数（止损线只计它的亏损）"), (-12.0, ""), (0.0, ""), (None, "")):
            bot.preopen_file_day = lambda day=day: day
            self.assertEqual(bot.preopen_day_note(), want)
        bot.preopen_file_day = lambda: 1163.40
        self.assertIn("预挂没在运行：它今天赚的 +$1,163.40", await ask(bot, "/live"))
        self.assertIn("day_note", bot.live_status(bot.market.now_ms()))
        self.assertIn('+(L.day_note?"；"+L.day_note:"")', m.CONTROL_PAGE)

        def broken():
            raise RuntimeError("no such table")
        bot.preopen_file_day = broken
        self.assertEqual(bot.preopen_day_note(), "", "(that it does not read is said elsewhere, and holds new orders)")


class ReviewPage(Case):
    """Items 24, 25, 27, 28 (the browser's part: the_pages)."""

    def test_dates_the_wrong_way_round(self):
        today = dt.date(2026, 12, 24)
        days = lambda *a: m.journal_days(*a, today, 31)
        want = (dt.date(2026, 12, 18), dt.date(2026, 12, 22))
        self.assertEqual(days("2026-12-18", "2026-12-22", ""), want)
        self.assertEqual(days("2026-12-22", "2026-12-18", ""), want)
        self.assertEqual(days("", "2026-12-18", ""), (dt.date(2026, 12, 18),) * 2, "one box alone is its one day")
        self.assertEqual(days("2026-12-26", "2026-12-20", ""), (dt.date(2026, 12, 20), today), "never past today")

    def test_nothing_of_today_is_kept_over_midnight(self):
        clock = types.SimpleNamespace(now=bj(2026, 12, 24, 23, 59))
        bot = types.SimpleNamespace(market=types.SimpleNamespace(now_ms=lambda: clock.now), config=m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}))
        web = m.WebServer(bot, 0, "t" * 24)
        web.starting = lambda: False
        self.assertAlmostEqual(web.day_left(), 60.0)
        heavy, light = next(iter(web.HEAVY)), "data.json"
        now = time.monotonic()
        for name, at_most in ((heavy, 61), (heavy + "?days=1", 61), (light, 10**9)):
            until, _ = web.keep(name, b"{}", 5.0, 5.0)
            self.assertLess(until - now, at_most, name)
        clock.now = bj(2026, 12, 24, 12)
        until, _ = web.keep(heavy, b"{}", 5.0, 5.0)
        self.assertGreater(until - now, 61, "by day as before")
        del bot.market
        self.assertEqual(web.day_left(), 86_400.0)


class LateHour(Case):
    """Item 30: the words the owner uses find the settings (the page's search goes over names and texts)."""

    def test_the_last_hour(self):
        plain = lambda text: re.sub(r"\s+", "", text)
        for word in ("最后一小时", "最后一段"):
            found = {key for key, name, text in m.CONTROL_KEYS if word in plain(name + text)}
            self.assertLessEqual({"SIM_LATE_EDGE_CENTS", "SIM_LATE_MINUTES"}, found, word)


class ByName(Case):
    """Item 31: /prob 恒指, /book 上证."""

    async def test_which_cards_a_name_means(self):
        bot = await sw.ready(SYMBOLS="UNITREEUSDT,CXMTUSDT,SKHYNIXUSDT,HK0625USDT,ZHIPUUSDT")
        name = lambda words: [t.partition("｜")[0] for t in sorted(bot.daily_named(words.split())[0] or [])]
        self.assertEqual(bot.daily_named([]), (None, ""))
        self.assertEqual(bot.daily_named(["，"]), (None, ""))
        every = {t.partition("｜")[0] for _, t, _ in m.PREDICT_ITEMS}
        for words, want in (("恒指", "恒生指数"), ("恒生", "恒生指数"), ("上证", "上证指数"), ("沪指", "上证指数"), ("HSI", "恒生指数"), ("hsi", "恒生指数")):
            got = name(words)
            self.assertTrue(len(got) == 1 and want[:2] in got[0], (words, got))
            self.assertLessEqual(set(got), every)
        for words, symbol in (("宇树", "UNITREEUSDT"), ("unitree", "UNITREEUSDT"), ("长鑫", "CXMTUSDT"), ("海力士", "SKHYNIXUSDT"), ("SK 海力士", "SKHYNIXUSDT"), ("希音", "HK0625USDT")):
            self.assertEqual([t.rpartition("｜")[2] for t in bot.daily_named(words.split())[0]], [symbol], words)
        self.assertEqual(len(bot.daily_named(["恒指", "宇树"])[0]), 2)
        for words in (["恒指，", "上证、宇树"], ["恒指,上证,宇树"], ["恒指，上证，宇树"]):  # (the review of 12-24: joined with no space between)
            self.assertEqual(bot.daily_named(words)[0], bot.daily_named(["恒指", "上证", "宇树"])[0], words)
            self.assertEqual(len(bot.daily_named(words)[0]), 3, words)
        for word in ("all", "ALL", "全部", "所有"):
            self.assertEqual(bot.daily_named([word]), (None, ""), word)
        got, why = bot.daily_named(["恒指", "茅台"])
        self.assertEqual(got, frozenset())
        self.assertTrue(why.startswith("没有叫“茅台”的日涨跌卡。有这些：") and "宇树" in why and "恒生" in why, why)

    async def test_the_two_commands(self):
        bot = await sw.ready(SYMBOLS="UNITREEUSDT")
        whole = await ask(bot, "/prob")
        self.assertIn("宇树", whole)
        self.assertIn("上证", whole)
        one = await ask(bot, "/prob 宇树")
        self.assertIn("宇树", one)
        self.assertNotIn("上证", one)
        for command in ("/prob", "/book"):
            self.assertIn("没有叫“茅台”的日涨跌卡", await ask(bot, f"{command} 茅台"))
        asked: list = []
        bot.predict.slugs = {bot.predict_key(t): t for t in ("恒生指数", "上证指数")}
        bot.predict.books, bot.predict.book_errors = {}, {}
        both, one = await ask(bot, "/book"), await ask(bot, "/book 恒指")
        self.assertIn("恒生指数", one)
        self.assertNotIn("上证指数", one)
        self.assertGreaterEqual(both.count("📍"), one.count("📍"), asked)
        for command in ("prob", "book"):
            line = next(c for c in m.COMMANDS if c.name == command)
            self.assertTrue(line.example and "不写名字就全列" in line.note)


class Figures(Case):
    """Item 31: −0.0¢, $+20303.99."""

    def test_nothing_has_no_sign(self):
        self.assertEqual([m.cents(x, True) for x in (-0.0004, 0.0004, 0.0, -0.0006, 0.012)], ["+0.0¢", "+0.0¢", "+0.0¢", "-0.1¢", "+1.2¢"])
        self.assertEqual([m.cents(x) for x in (-0.0004, 0.0, -0.0006, 0.555)], ["0.0¢", "0.0¢", "-0.1¢", "55.5¢"])
        self.assertEqual([m.signed_usd(x) for x in (20303.99, -5.0, -0.001)], ["+$20,303.99", "−$5.00", "+$0.00"])

    def test_the_pages_the_same(self):
        node = next((p for p in ("/opt/node22/bin/node", "/usr/bin/node", "/usr/local/bin/node") if os.path.exists(p)), "")
        if not node:
            print("node missing: the pages' own figures not checked")
            return
        for page in (m.WEB_PAGE, m.JOURNAL_PAGE):
            line = re.search(r'cent=x=>.*?\+"¢"(:"—")?', page).group(0)
            out = subprocess.run([node, "-e", f"const fin=x=>typeof x==='number'&&isFinite(x);const {line};console.log(JSON.stringify([-0.0004,0,-0.0006,-0.5,0.555,-10.0].map(x=>cent(x))))"],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(json.loads(out.stdout), ["0.0¢", "0.0¢", "-0.1¢", "-50.0¢", "55.5¢", "-1000.0¢"], out.stderr)


class TypedCloses(Case):
    """Item 31: a typed close's time and day; and item 2's text (what it does is as before)."""

    def test_the_time_of_the_close(self):
        now = bj(2026, 12, 24, 20)
        self.assertEqual(m.parse_close_time("12-24", "15:00", now), "2026-12-24T15:00")
        self.assertEqual(m.parse_close_time("2026-12-10", "15:00", now), "2026-12-10T15:00", "fourteen days")
        self.assertEqual(m.parse_close_time("12-24", "20:04", now), "2026-12-24T20:04", "(a clock five minutes off)")
        for day, hour, why in (("12-25", "16:00", "收盘时间不能晚于当前时间：12-25 16:00"), ("12-31", "15:00", "收盘时间不能晚于当前时间：12-31 15:00"),
                               ("12-24", "20:06", "收盘时间不能晚于当前时间：12-24 20:06"), ("2027-01-04", "15:00", "收盘时间不能晚于当前时间：2027-01-04 15:00"),
                               ("09-17", "15:00", "收盘时间太早了：09-17 15:00，离现在 98 天；不写年份只收最近 14 天内的收盘（停牌很久的，写上年份再发：2026-09-17 15:00）"),
                               ("12-09", "15:00", "收盘时间太早了：12-09 15:00，离现在 15 天；"),
                               ("2025-12-22", "15:00", "收盘时间太早了：2025-12-22 15:00，离现在 367 天；最多收一年内的收盘"),
                               ("12-32", "15:00", "收盘时间格式应为"), ("02-30", "15:00", "收盘时间格式应为"), ("12-24", "25:00", "收盘时间格式应为")):
            with self.assertRaises(ValueError) as got:
                m.parse_close_time(day, hour, now)
            self.assertTrue(str(got.exception).startswith(why), (day, str(got.exception)))
        self.assertEqual(m.parse_close_time("2026-09-17", "15:00", now), "2026-09-17T15:00", "a stock not traded for months: meant, with its year")
        self.assertEqual(m.parse_close_time("2025-12-23", "15:00", now), "2025-12-23T15:00")
        early = bj(2027, 1, 4, 8)  # early January: last year's days, without the year
        self.assertEqual(m.parse_close_time("12-31", "15:00", early), "2026-12-31T15:00")
        self.assertEqual(m.parse_close_time("12-21", "15:00", early), "2026-12-21T15:00")
        with self.assertRaisesRegex(ValueError, "收盘时间太早了：12-19 15:00，离现在 16 天"):
            m.parse_close_time("12-19", "15:00", early)
        with self.assertRaisesRegex(ValueError, "收盘时间不能晚于当前时间：12-01"):
            m.parse_close_time("12-01", "15:00", early)

    async def test_the_example_is_taken_as_it_stands(self):
        """The usage's own example, copied: its closes were 09-17's, refused as too old since a typed close has an age."""
        bot = await sw.ready(SYMBOLS="UNITREEUSDT,HK0625USDT")
        said = await ask(bot, "/setclose")
        example = said.partition("例如\n")[2].split("\n不带货币")[0]
        self.assertEqual(example.count("16:00"), 2, said)
        answer = await ask(bot, example)
        self.assertEqual(answer.count("✅"), 2, answer)
        for name in ("setclose", "setexchange"):
            line = next(c for c in m.COMMANDS if c.name == name)
            self.assertTrue("MM-DD" in line.example and "换成收盘那天" in line.note and "09-17" not in line.example + line.note)

    async def test_what_the_answer_says(self):
        bot = await sw.ready(SYMBOLS="UNITREEUSDT")
        now = bot.market.now_ms()
        today, last = m.beijing_day(now / 1000), m.beijing_day(now / 1000 - 86_400)
        text = await ask(bot, f"/setexchange UNITREE 75 CNY {last[5:]} 15:00")
        self.assertIn("✅ UNITREEUSDT 证券交易所收盘价：75 CNY", text)
        self.assertIn("⚠️ 适用日当天，这张卡的概率按你填的价当昨收算，下单会跟着变（和行情源的昨收差 20% 以上时不用）；填错了照原样再发一次对的。", text)
        for untrue in ("仅作对照显示", "不参与触发判断"):
            self.assertNotIn(untrue, text)
        self.assertNotIn("这一天已经过去", text)
        self.assertEqual(json.loads(json.dumps(bot.store.get(f"exchange:UNITREEUSDT:{today}")))["value"], "75")
        text = await ask(bot, f"/setexchange UNITREE 75 CNY {last[5:]} 15:00 {last}")
        self.assertIn("⚠️ 这一天已经过去，用不上（适用日不是收盘那天；不写就是今天）", text)
        about = next(c for c in m.COMMANDS if c.name == "setexchange")
        self.assertTrue("按它当昨收算，下单跟着变" in about.description and "对照显示" not in about.description + about.note)
        self.assertIn("只能改（/edge 6）", await ask(bot, "/edge off"))


class SettingsWords(Case):
    """Item 31: the refusals and the lists of the control page."""

    async def test_a_refusal_names_the_box(self):
        bot = await sw.ready()
        for wrong, why in (({"LIVE_MAX_OPEN_USD": "0"}, "LIVE_MAX_OPEN_USD 必须在 1～100000000 之间（就是“"), ({"SIM_MAKER_MIN_BID": "-1"}, "SIM_MAKER_MIN_BID 必须在 0～10000000 之间（就是“")):
            self.assertTrue(bot.control_set(wrong)["message"].startswith(why), bot.control_set(wrong))  # (it said 1～1e+08)
        self.assertEqual(bot.control_set({"SIM_SHARES": "0"}), {"ok": False, "message": "SIM_SHARES 必须在 1～1000000 之间（就是“每次最多买多少份”这一项）"})
        self.assertIn("（就是“", bot.control_set({"SIM_SKIP": "x" * 2_001})["message"])
        self.assertIn("（就是“", bot.control_set({"PREOPEN_SHARES": "abc"})["message"])
        name = m.CONTROL_NAMES["SIM_SHARES"]
        self.assertEqual(m.control_named("SIM_SHARES（" + name + "）太小"), "SIM_SHARES（" + name + "）太小", "named already")
        self.assertEqual(m.control_named("没有写变量名"), "没有写变量名")
        self.assertEqual(m.control_named("NO_SUCH_THING 不对"), "NO_SUCH_THING 不对")
        two = m.control_named("SIM_SHARES 和 SIM_GROUP_USD 不能一起用")
        self.assertTrue(two.endswith(f"（SIM_SHARES 就是“{name}”，SIM_GROUP_USD 就是“{m.CONTROL_NAMES['SIM_GROUP_USD']}”）"), two)
        self.assertEqual(set(m.CONTROL_NAMES), set(m.CONTROL_KEY_SET))

    async def test_a_market_nobody_knows(self):
        bot = await sw.ready()
        said = bot.control_set({"SIM_SKIP": "abc,HSI"})
        self.assertTrue(said["ok"])
        self.assertIn("⚠️ 现在没有这些市场：ABC（代码写错了？照存了，但不起作用）", said["message"])
        self.assertEqual(bot.config.sim_skip, frozenset({"ABC", "HSI"}) if isinstance(bot.config.sim_skip, frozenset) else bot.config.sim_skip)
        self.assertNotIn("现在没有这些市场", bot.control_set({"SIM_SKIP": "HSI,UNITREEUSDT"})["message"])
        self.assertNotIn("现在没有这些市场", bot.control_set({"SIM_SKIP": ",".join(m.DEFAULT_SIM_SKIP) or "HSI"})["message"])
        self.assertNotIn("现在没有这些市场", bot.control_set({"SIM_SKIP": ""})["message"])
        for key, value in (("SIM_MARKET_BLEND", "XYZ:0.5"), ("SIM_MAKER_DEEP_MARKETS", "XYZ")):
            self.assertIn("现在没有这些市场：XYZ", bot.control_set({key: value})["message"], key)
        for field in bot.MARKET_LISTS.values():
            self.assertTrue(hasattr(bot.config, field), field)
        self.assertLessEqual(set(bot.MARKET_LISTS), set(m.CONTROL_KEY_SET))

    def test_no_reason_by_a_variable_alone(self):
        for text, name in ((m.SIM_UNPICKED, m.CONTROL_NAMES["SIM_MARKETS"]), (m.SIM_TAKERS_ONLY, m.CONTROL_NAMES["SIM_WAYS"]), (m.SIM_MAKERS_ONLY, m.CONTROL_NAMES["SIM_WAYS"])):
            self.assertIn(f"“{name}”", text, "the control page's own name for it")

    async def test_the_size_only_where_it_is_what_is_small(self):
        """An order under Predict's $1: raise the count — but where the room a cap leaves is what is small, that is what is said."""
        bot = await sw.ready(SIM_SHARES="300")
        mk = card(NOW)
        why = lambda shares, price=0.10, taker=None: bot.live_room({}, mk, "up", price, shares, taker)
        self.assertEqual(why(6), "本单 $0.60 低于 Predict 最低订单金额 $1（额度只剩 6 份，不是每次份数设小了）")
        bot.apply_config(m.dataclasses.replace(bot.config, sim_shares=6))
        self.assertEqual(why(6), "本单 $0.60 低于 Predict 最低订单金额 $1（把“每次最多买多少份”调大：SIM_SHARES）")
        bot.apply_config(m.dataclasses.replace(bot.config, sim_taker_shares=5, sim_shares=300))
        self.assertEqual(bot.live_small_why(mk, 5, True), f"把“{m.CONTROL_NAMES['SIM_TAKER_SHARES']}”调大：SIM_TAKER_SHARES")
        self.assertEqual(bot.live_small_why(mk, 3, True), "额度只剩 3 份，不是每次份数设小了")
        bot.apply_config(m.dataclasses.replace(bot.config, sim_taker_after_hours_shares=4))
        shut = m.dataclasses.replace(mk, in_session=False)
        self.assertEqual(bot.live_small_why(shut, 4, True), f"把“{m.CONTROL_NAMES['SIM_TAKER_AFTER_HOURS_SHARES']}”调大：SIM_TAKER_AFTER_HOURS_SHARES")
        self.assertIn("SIM_TAKER_SHARES", bot.live_small_why(mk, 5, True), "in session the other")


class Ending(Case):
    """The process is over once the bot has stopped."""

    async def test_what_is_left_is_cancelled_and_the_process_ended(self):
        ended: list = []
        unwound: list = []

        async def poll():
            try:
                await asyncio.sleep(60)
            finally:
                unwound.append("poll")

        async def deaf():  # one that does not come back when cancelled: waited for LEAVE_TASKS_S, no longer
            while True:
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    if unwound.count("deaf"):
                        raise
                    unwound.append("deaf")

        class Done:
            async def run(self):
                tasks.extend([asyncio.create_task(poll()), asyncio.create_task(deaf())])
                await asyncio.sleep(0)
                return 3
        tasks: list = []
        with mock.patch.object(m, "LEAVE", lambda code: None), mock.patch.object(m, "LEAVE_TASKS_S", 0.1):
            began = time.monotonic()
            self.assertEqual(await m.run_out(Done(), ended.append), 3)
            self.assertLess(time.monotonic() - began, 2.0)
        self.assertEqual((ended, sorted(unwound)), ([3], ["deaf", "poll"]))
        tasks[1].cancel()
        # not the program itself (a test, a tool): the interpreter's own way, nothing cancelled
        ended.clear(); tasks.clear(); unwound.clear()
        self.assertIsNone(m.LEAVE)
        self.assertEqual(await m.run_out(Done(), ended.append), 3)
        self.assertEqual((ended, [t.cancelled() or t.done() for t in tasks]), ([], [False, False]))
        for t in tasks:
            t.cancel(); t.cancel()

    async def test_an_error_goes_the_interpreters_way(self):
        class Broken:
            async def run(self):
                raise m.RemoteError("x")
        ended: list = []
        with mock.patch.object(m, "LEAVE", lambda code: None):
            with self.assertRaises(m.RemoteError):
                await m.run_out(Broken(), ended.append)
        self.assertEqual(ended, [])

    def test_the_program(self):
        """main() as the container runs it, with a request that hangs in a thread as the bot stops: the store closed (its writes in the
        file), the code the bot's own, and the process gone at once — it stayed until the request came back."""
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp) / "one_run.py"
            script.write_text(textwrap.dedent(f"""
                import asyncio, os, sys, threading, time
                sys.path[:0] = [{str(ROOT)!r}, {str(ROOT / 'tests')!r}]
                import offline
                import main as m
                async def run(self):
                    self.store.put("left", "written")
                    asyncio.get_running_loop().run_in_executor(None, time.sleep, 30)
                    asyncio.create_task(asyncio.sleep(30))
                    await asyncio.sleep(0.05)
                    print("stopped", flush=True)
                    return 5
                m.Bot.run = run
                m.LEAVE = os._exit
                raise SystemExit(m.main())
            """), encoding="utf-8")
            db = pathlib.Path(tmp) / "bot.sqlite3"
            env = {**os.environ, "TELEGRAM_BOT_TOKEN": "123456789:" + "a" * 35, "STATE_DB": str(db), "SYMBOLS": "UNITREEUSDT", "PYTHONDONTWRITEBYTECODE": "1"}
            for key in ("LIVE", "PREDICT_PRIVATE_KEY", "WEB_PORT", "PORT", "PREOPEN_15M", "RULE_TAKER"):
                env.pop(key, None)
            began = time.monotonic()
            done = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True, timeout=60)
            took = time.monotonic() - began
            self.assertEqual((done.returncode, "stopped" in done.stdout), (5, True), done.stderr[-2_000:])
            self.assertLess(took, 20, "it waited for the request in the thread")
            store = m.Store(str(db))
            self.assertEqual(store.get("left"), "written")
            store.close()


# --- the pages, in a browser ----------------------------------------------------------------------------------------------------------
LINK = "t" * 24


async def the_pages() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((x for x in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"] if x and os.path.exists(x)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "WEB_CONTROL_KEY": "c" * 24}), m.Store(":memory:"),
                types.SimpleNamespace(now_ms=lambda: int(time.time() * 1000), book={}, quotes={}), None)
    bot.sim_markets = lambda now: []
    items = [{"name": f"卡 {i}", "symbol": f"C{i}", "group": "index", "missing": "等待行情", "predict": {"url": "https://predict.fun/zh-cn/market/x", "error": "盘口未取得"}} for i in range(14)]
    bot.odds_payload = lambda *a, **kw: {"items": items, "server_ms": int(time.time() * 1000), "note": "", "version": m.VERSION}
    web = m.WebServer(bot, 0, LINK)
    web.CACHE_SECONDS = {}
    base = f"http://127.0.0.1:{await web.start()}/p/{LINK}"

    async def holds(page, what: str) -> None:
        end = time.monotonic() + 10
        while not await page.evaluate(what):
            assert time.monotonic() < end, what
            await asyncio.sleep(0.02)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
        # 29: a phone; the page scrolled until the filter bar sticks to the top. What is under its right end is the bar's own ground: the
        # cards pass beneath it and never show through (it faded out there, its ground with it)
        page = await browser.new_page(viewport={"width": 390, "height": 700})
        errors: list = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.goto(base)
        await holds(page, "!!document.querySelector('.fbar')&&document.querySelectorAll('.card').length>5")
        look = """()=>{const b=document.querySelector('.fbar'),s=getComputedStyle(b),a=getComputedStyle(b,'::after');
            return {mask:s.webkitMaskImage||s.maskImage,ground:s.backgroundColor,strip:a.content,fade:a.webkitMaskImage||a.maskImage,pos:a.position,colour:a.backgroundColor,
                    wide:document.documentElement.scrollWidth-innerWidth,over:b.scrollWidth-b.clientWidth}}"""
        got = await page.evaluate(look)
        assert got["mask"] == "none" and got["strip"] == '""' and "gradient" in got["fade"] and got["pos"] == "sticky" and got["colour"] == got["ground"], got
        assert got["wide"] <= 0 < got["over"], ("the bar scrolls within itself, the page not at all", got)
        # its last control whole once scrolled to the end: the strip lies past it
        got = await page.evaluate("""()=>{const b=document.querySelector('.fbar');b.scrollLeft=1e6;const kids=[...b.children].filter(x=>x.offsetWidth),last=kids[kids.length-1].getBoundingClientRect();
            return {right:last.right,wide:innerWidth,left:b.scrollLeft}}""")
        assert got["left"] > 0 and got["right"] <= got["wide"] - 12, got
        await page.evaluate("()=>{const st=document.createElement('style');document.documentElement.style.scrollBehavior='auto';scrollTo(0,500)}")
        await asyncio.sleep(0.1)
        png = await page.screenshot(clip={"x": 0, "y": 0, "width": 390, "height": 60})
        assert png and not errors, errors
        await page.close()
        # 27: a filter pressed before the first figures came; 28: the button a refused export points at; 24: the words of the two dates
        page = await browser.new_page(viewport={"width": 390, "height": 900})
        await page.add_init_script(f"sessionStorage.setItem('ctlkey',{'c' * 24!r})")  # (an export with the key is fetched by the page, its refusal said in it)
        errors.clear()
        page.on("pageerror", lambda e: errors.append(str(e)))
        hang = asyncio.Event()

        async def late(route) -> None:
            await hang.wait()
            await route.continue_()
        await page.route(lambda u: "/journal.json" in u, late)
        await page.goto(base + "/journal")
        await holds(page, "typeof summary==='function'")
        await page.evaluate("()=>{summary();analysis()}")
        assert not errors, errors
        hang.set()
        await holds(page, "!!data")
        assert not await page.evaluate("!!document.getElementById('forcebtn')")
        busy = {"ok": False, "busy": True, "message": "预挂 40 秒后到撤单时间，这会儿不做导出"}
        await page.route(lambda u: "/journal.csv" in u, lambda route: route.fulfill(status=503, content_type="application/json", body=json.dumps(busy, ensure_ascii=False)))
        await page.evaluate("document.getElementById('csv').click()")
        await holds(page, "!!document.getElementById('forcebtn')")
        assert "强制刷新" in await page.evaluate("document.getElementById('forcebtn').textContent") and not errors, errors
        # 25: the next read is due no later than just past the Beijing midnight
        got = await page.evaluate("""()=>{const real=Date.now,at=Date.UTC(2026,11,24,15,59,30);Date.now=()=>at;const old=window.setTimeout;let ms=0;window.setTimeout=(f,t)=>{ms=t;return 0};
            plan(120000,60000);const night=[ms,freshAt-at];Date.now=()=>Date.UTC(2026,11,24,4);plan(120000,60000);const noon=ms;plan(5000);window.setTimeout=old;Date.now=real;return [night,noon,ms]}""")
        assert got == [[32_500, 32_500], 120_000, 5_000], got
        await browser.close()
    await web.stop() if hasattr(web, "stop") else None
    print("pages ok")


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    program = unittest.main(exit=False, verbosity=1)
    if not program.result.wasSuccessful():
        raise SystemExit(1)
    asyncio.run(the_pages())
    print("WALK_WORDS_OK")
