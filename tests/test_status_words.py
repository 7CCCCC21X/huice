"""1.155.52 — four lines of /preopen and /diag that said the wrong thing (the owner's texts of 12-26 01:00, a Saturday). Words alone: what is
placed, at what price, how much and when it is withdrawn is as before.

1. /preopen's limits: half an hour with nothing placed or withdrawn, and Predict's answers to the order READS (4,000 a minute) stood for the
   orders' limit (2,000 on its page) — "填的 Trading 2000 比 Predict 报的 4000 小，可以改大", which would have had orders refused.
2. the weekend by when a round starts, as the rule goes: "不挂新场次，周一 08:00 起恢复" — and Monday's rounds are placed from Sunday 08:00 on.
3. 29 cards each "还没见到已发布的场次" on a weekend, none of them with a round that was looked for: said as that, once.
4. /diag's takers' costs: "合计少 $543.60" read as so much more earned; and the orders whose matches never account for them as still to be read.

Run: python tests/test_status_words.py
"""
import asyncio
import datetime as dt
import logging
import pathlib
import re
import sys
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as p
import test_preopen as tp         # (its controller and stand-ins)
import test_predict_burst as tb   # (Predict's answers as they come: say())
import test_walk_figures as wf    # (a taker bought at its limit, its match events)

SAT = tp.NOW + 15 * 3600_000      # Saturday 00:00 Beijing (NOW is Friday 09:00)
HOUR = 3600_000
MON8 = SAT + 56 * HOUR            # Monday 08:00, the weekend's end


def quiet(key: str) -> None:
    """Half an hour with no order placed or withdrawn: the last answer to one is not today's word any more."""
    m.PREDICT_BUCKETS_SAID[key]["下单撤单"]["at"] -= m.BUCKET_FRESH_S + 1


class Limits(unittest.TestCase):
    def setUp(self):
        self.kept = [dict(t) for t in tb.TABLES]
        for t in tb.TABLES:
            t.clear()
        m.KEYS_APART.clear()
        tb.say("k", "GET", "/v1/orders?status=OPEN", tb.READS)    # 4,000 a minute
        tb.say("k", "GET", "/v1/markets/1", tb.MARKETS)           # 2,000 a minute
        self.line = lambda *app: m.predict_buckets_line("k", app)

    def tearDown(self):
        for t, was in zip(tb.TABLES, self.kept):
            t.clear(); t.update(was)
        m.KEYS_APART.clear()

    def test_the_order_reads_limit_is_not_the_orders(self):
        """The owner's line of 12-26 01:00:30, its advice left out: 2,000 is what Predict's page gives the app for orders."""
        line = self.line(2000, 2000)
        self.assertIn("；Trading（读订单）每分钟 4000 次——", line)
        self.assertRegex(line, r"那次（读订单）已算 330 次、剩 3670、18 秒后重置；同期这把 Key 发了 \d+ 次下单、撤单和读订单")
        self.assertTrue(line.endswith("。→ 填的 Trading 2000 照跑：报的 4000 是读订单的限额，下单撤单的近半小时没报"), line)
        self.assertNotIn("可以改大", line)
        # what the bot goes by is as it was: the figure given
        config = m.Config.from_env({**tb.BASE, "PREOPEN_API_KEY": "k"})
        self.assertEqual((m.preopen_app_capped(config), m.preopen_app_limits(config)), ([], (2000, 2000, "后台")))

    def test_an_order_answered_lately(self):
        tb.say("k", "POST", "/v1/orders", tb.BURST)
        self.assertTrue(self.line(2000, 2000).endswith("。→ 填的 Trading 2000 照跑：Predict 应答里下单撤单只报了每秒 320 次的突发上限，不是每分钟的"))
        quiet("k")  # ...and then nothing for half an hour, as on a weekend
        self.assertTrue(self.line(2000, 2000).endswith("。→ 填的 Trading 2000 照跑：报的 4000 是读订单的限额，下单撤单的近半小时没报"), self.line(2000, 2000))
        # the orders' own answers saying more a minute: that is a figure to raise a lower one to, as ever
        tb.say("k", "POST", "/v1/orders", {**tb.BURST, "ratelimit-policy": '"rpm";q=5000;w=60, "burst";q=320;w=1'})
        self.assertTrue(self.line(2000, 2000).endswith("。→ 填的 Trading 2000 比 Predict 报的 4000 小，可以改大"), self.line(2000, 2000))  # (the lower of the two)

    def test_every_way_the_two_are_given(self):
        for app, end in (((0, 0), "。→ “Predict 限额”的 General 可以填 2000；Trading 等下单的应答带回来再看（下一次挂单后）"),  # it offered 4,000 to fill in
                         ((0, 2000), "。→ 还没填 Trading（两项都填了才生效）"),
                         ((2000, 0), "。→ 还没填 General（两项都填了才生效），Predict 报的是 2000"),          # neither in force: nothing 照跑
                         ((2000, 1000), "。→ 填的 Trading 2000 照跑：报的 4000 是读订单的限额，下单撤单的近半小时没报；填的 General 1000 比 Predict 报的 2000 小，可以改大"),
                         ((3999, 2000), "。→ 填的 Trading 3999 照跑：报的 4000 是读订单的限额，下单撤单的近半小时没报"),
                         ((5000, 2000), "。→ 填的 Trading 5000 比 Predict 报的 4000 大——按 Predict 报的 4000 跑（两项都清成 0 就全照 Predict 报的自动跑）")):
            self.assertTrue(self.line(*app).endswith(end), (app, self.line(*app)))
        self.assertNotIn("。→ ", self.line(4000, 2000), "as said: nothing to say")
        # ...and that last one is what the mode does: held to the order reads' figure while it knows no other
        config = m.Config.from_env({**tb.BASE, "PREOPEN_API_KEY": "k", "PREOPEN_APP_TRADING_PER_MIN": "5000"})
        self.assertEqual(m.preopen_app_capped(config), [("Trading", 5000, 4000)])

    def test_what_there_is_to_fill_in(self):
        """Nothing typed: the two offered where the answers said both of a minute — the orders' own, not the reads'."""
        minute = {**tb.BURST, "ratelimit-policy": '"rpm";q=2000;w=60, "burst";q=320;w=1'}
        tb.say("k", "POST", "/v1/orders", minute)
        self.assertTrue(self.line(0, 0).endswith("。→ 控制台“开盘前预挂”里的“Predict 限额”两项可以照这个填：Trading 2000、General 2000"), self.line(0, 0))
        tb.say("alone", "POST", "/v1/orders", minute)  # (no market read answered yet: no General to offer, and not 0)
        self.assertNotIn("→ ", m.predict_buckets_line("alone", (0, 0)))

    def test_diag_says_which_of_the_two(self):
        self.assertEqual(m.predict_buckets_short("k"), "Predict 报：General 每分钟 2000 次（剩 1883）、Trading（读订单） 每分钟 4000 次（剩 3670）")
        tb.say("k", "POST", "/v1/orders", tb.BURST)
        self.assertTrue(m.predict_buckets_short("k").endswith("、Trading（下单撤单） 每秒 320 次（突发上限，不是每分钟的）（剩 317）"), m.predict_buckets_short("k"))
        quiet("k")
        self.assertTrue(m.predict_buckets_short("k").endswith("、Trading（读订单） 每分钟 4000 次（剩 3670）"))
        self.assertEqual([m.bucket_name(g) for g in ("订单", "下单撤单", "市场", "盘口")], ["读订单", "下单撤单", "市场", "盘口"])


class Weekend(unittest.IsolatedAsyncioTestCase):
    maxDiff = None

    def status_line(self, ctl, start: str) -> str:
        return next((x for x in ctl.status().split("\n") if x.startswith(start)), "")

    async def test_by_the_rounds_starts(self):
        held = "周一 08:00（北京时间）前开始的场次不挂；之后开始的照常提前挂，最早从{} 起"
        for env, words, first in (
                ({"PREOPEN_WEEKEND": "off"}, "周末不挂：现在是周末，" + held.format("周日 08:00"), MON8 - 24 * HOUR),
                ({"PREOPEN_WEEKEND_MARKETS": "none"}, "周末不挂：现在是周末，" + held.format("周日 08:00"), MON8 - 24 * HOUR),
                ({"PREOPEN_WEEKEND": "off", "PREOPEN_AHEAD_MINUTES": "60"}, "周末不挂：现在是周末，" + held.format("周一 07:00"), MON8 - HOUR),
                ({"PREOPEN_WEEKEND": "off", "PREOPEN_AHEAD_MINUTES": "485"}, "周末不挂：现在是周末，" + held.format("周日 23:55"), MON8 - 485 * 60_000),
                # the furthest of the cards held back, each by its own: BTC 5-minute's two hours; the other two's day
                ({"PREOPEN_WEEKEND": "off", "PREOPEN_MARKETS": "btc5", "PREOPEN_BTC5_AHEAD_MINUTES": "120"}, "周末不挂：现在是周末，" + held.format("周一 06:00"), MON8 - 2 * HOUR),
                ({"PREOPEN_WEEKEND": "off", "PREOPEN_BTC5_AHEAD_MINUTES": "120"}, "周末不挂：现在是周末，" + held.format("周日 08:00"), MON8 - 24 * HOUR),
                ({"PREOPEN_WEEKEND_MARKETS": "btc,eth", "PREOPEN_BTC5_AHEAD_MINUTES": "120"},  # (the two placed on the weekend do not count: held back is BTC 5-minute)
                 "周末只挂 BTC 15分、ETH 15分：现在是周末，其他卡" + held.format("周一 06:00"), MON8 - 2 * HOUR),
                ({"PREOPEN_WEEKEND_MARKETS": "bnb"}, "周末一张都不挂：现在是周末，" + held.format("周日 08:00"), MON8 - 24 * HOUR)):
            ctl, api, clock = tp.controller(**{"PREOPEN_MARKETS": "btc,btc5,eth", "PREOPEN_AHEAD_MINUTES": "1440", **env})
            for at in (SAT, SAT + HOUR, SAT + 33 * HOUR, MON8 - 60_000):
                clock.ms = at
                self.assertEqual(ctl.weekend_now(), "\n" + words, (env, at))
                self.assertIn("\n" + words + "\n", ctl.status() + "\n")
            for at in (SAT - 60_000, MON8):
                clock.ms = at
                self.assertEqual(ctl.weekend_now(), "", (env, at))
            # ...and so it is: the first round of the week is looked for from that moment on, and none before (the weekend's own left aside)
            placed_then = [r.key for r, s in p.window_starts(first, ctl.owner.config, ctl.settings) if s >= MON8]
            before = [r.key for r, s in p.window_starts(first - 60_000, ctl.owner.config, ctl.settings) if s >= MON8 and not p.weekend_ok(ctl.settings, r.key, SAT)]
            self.assertTrue(placed_then and not before, (env, placed_then, before))
            ctl.ledger.close()

    async def test_nothing_held_back_or_no_card(self):
        for env in ({}, {"PREOPEN_WEEKEND": "on", "PREOPEN_WEEKEND_MARKETS": "all"}, {"PREOPEN_WEEKEND": "off", "PREOPEN_MARKETS": "none"},
                    {"PREOPEN_WEEKEND_MARKETS": "btc,btc5,eth"}, {"PREOPEN_WEEKEND": "btc"}):  # (every card lit is among those of the weekend)
            ctl, api, clock = tp.controller(**{"PREOPEN_MARKETS": "btc", "PREOPEN_AHEAD_MINUTES": "1440", **env})
            clock.ms = SAT + HOUR
            self.assertEqual(ctl.weekend_now(), "", env)
            self.assertNotIn("现在是周末", ctl.status())
            ctl.ledger.close()

    def test_the_other_places_that_said_it(self):
        """The control page's two explanations and /preopen weekend's answer (its other words: tests/test_audit_control.py)."""
        hints = {k: h for k, _, h in m.CONTROL_KEYS}
        self.assertIn("周末里已挂的按“设置不同”撤掉（不算再报价次数）；周一 08:00 及以后开始的场次照常提前挂（默认提前 24 小时，周日 08:00 起就会陆续挂上）。", hints["PREOPEN_WEEKEND"])
        self.assertIn("选 off 时这里不起作用。没点亮的卡在这段时间里开始的场次不挂、已挂的按“设置不同”撤掉（不算再报价次数）；周一 08:00 及以后开始的场次照常（", hints["PREOPEN_WEEKEND_MARKETS"])
        span, back = "北京时间周六 00:00 到周一 08:00 开始的场次", "；周一 08:00 及以后开始的场次照常挂"
        for env, words in (({"PREOPEN_WEEKEND": "off"}, f"周末不挂：{span}不挂，已挂的撤掉{back}"),
                           ({"PREOPEN_WEEKEND": "btc"}, f"周末只挂 BTC：{span}只挂 BTC 的卡，其他卡已挂的撤掉{back}"),
                           ({"PREOPEN_WEEKEND_MARKETS": "btc5"}, f"周末只挂 BTC 5分：{span}只挂这几张卡（周末挂哪几张卡），其他卡已挂的撤掉{back}"),
                           ({"PREOPEN_WEEKEND_MARKETS": "bnb"}, f"周末一张都不挂：“周末挂哪几张卡”点亮的卡都没在“预挂哪几张卡”里点亮，{span}不挂"),
                           ({}, "周末照挂（跟平时挂一样的卡）")):
            bot = type("Bot", (), {"config": m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_MARKETS": "btc,btc5,eth", **env})})()
            self.assertEqual(L.LiveBot.preopen_weekend_said(bot), words)
        guide = ROOT / "PREOPEN.md"  # (the image holds the code and the tests alone: its build runs this suite without the guide)
        for text in (*hints.values(), *([guide.read_text(encoding="utf-8")] if guide.exists() else [])):
            self.assertNotIn("周一 08:00 起恢复", text)
            self.assertNotIn("周一 08:00 起照常", text)


class Listed(unittest.IsolatedAsyncioTestCase):
    maxDiff = None

    def line(self, ctl) -> str:
        """The part of the status on how far the cards' rounds are listed."""
        row = next(x for x in ctl.status().split("\n") if x.startswith("已记录 "))
        return row.split("；", 1)[1]

    async def test_the_owners_weekend(self):
        """12-26 01:00: every card lit, the weekend not quoted. Nothing is looked for, so nothing is missing."""
        ctl, api, clock = tp.controller(PREOPEN_MARKETS="all", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_WEEKEND="off")
        cards = len(ctl.settings.markets)
        self.assertGreater(cards, 20)
        clock.ms = SAT + HOUR
        self.assertEqual(self.line(ctl), "各卡：眼下都没有要挂的场次")
        clock.ms = tp.NOW - m.DAY_MS  # Thursday: they are looked for, and none has been seen — that is said, once
        self.assertEqual(self.line(ctl), "各卡：都还没见到已发布的场次")
        clock.ms = tp.NOW  # Friday: the daily cards' next round starts on Saturday at 01:00 — the weekend's
        self.assertTrue(self.line(ctl).endswith(" 还没见到已发布的场次；BNB-1D、BTC-1D、ETH-1D 眼下没有要挂的场次"), self.line(ctl))
        # Sunday 09:00: Monday's rounds from 08:00 on are looked for, the crypto cards'; the exchanges' cards have none within the day yet
        clock.ms = SAT + 33 * HOUR
        due = {r.key for r, _ in p.window_starts(clock.ms, ctl.owner.config, ctl.settings)}
        self.assertTrue({"BTC-5M", "BTC-15M", "ETH-1H"} <= due < set(ctl.settings.markets), due)
        self.assertEqual(self.line(ctl), "各卡：" + "、".join(sorted(due)) + f" 还没见到已发布的场次；其余 {cards - len(due)} 张眼下没有要挂的场次")
        # one of them found: said as before, the others after it
        ctl.listed_by_card["BTC-15M"] = MON8 + 45 * 60_000
        rest = sorted(due - {"BTC-15M"})
        self.assertEqual(self.line(ctl), "各卡：BTC-15M 发布到 11-09 08:45（开场前 1425 分钟）；" + "、".join(rest) + f" 还没见到已发布的场次；其余 {cards - len(due)} 张眼下没有要挂的场次")
        ctl.ledger.close()

    async def test_a_few_are_named(self):
        """Two or three with nothing to look for are named, more are counted; a card with a quote resting is never among them."""
        stocks = ("nvda", "mu", "sndk", "meta")
        names = {"nvda": "NVDA-15M", "mu": "MU-15M", "sndk": "SNDK-15M", "meta": "META-15M"}
        for n, said in ((1, "NVDA-15M 眼下没有要挂的场次"), (3, "MU-15M、NVDA-15M、SNDK-15M 眼下没有要挂的场次"), (4, "其余 4 张眼下没有要挂的场次")):
            ctl, api, clock = tp.controller(PREOPEN_MARKETS=",".join(("btc", *stocks[:n])), PREOPEN_AHEAD_MINUTES="60")
            clock.ms = SAT + 12 * HOUR  # Saturday noon, the weekend quoted: BTC's rounds alone, the US exchanges shut
            self.assertEqual({r.key for r, _ in p.window_starts(clock.ms, ctl.owner.config, ctl.settings)}, {"BTC-15M"})
            self.assertEqual(self.line(ctl), f"各卡：BTC-15M 还没见到已发布的场次；{said}")
            quoted = {names[stocks[0]]: MON8 + 20 * HOUR}  # a quote resting on one of them: said by itself, whatever is looked for
            got = ctl.listed_line(quoted, {"BTC-15M"})
            self.assertTrue(got.startswith("各卡：NVDA-15M 还没见到已发布的场次，挂到 11-10 04:00:00；BTC-15M 还没见到已发布的场次"), got)
            self.assertEqual(got.count("NVDA-15M"), 1, got)
            ctl.listed_by_card["BTC-15M"] = clock.ms + 15 * 60_000
            self.assertEqual(self.line(ctl), f"各卡：BTC-15M 发布到 12:15（开场前 15 分钟）；{said}")
            ctl.ledger.close()

    async def test_a_round_that_has_begun_is_no_listing_to_come(self):
        ctl, api, clock = tp.controller(PREOPEN_MARKETS="btc,eth", PREOPEN_AHEAD_MINUTES="60")
        for listed, said in ((clock.ms - 1, "都还没见到已发布的场次"), (clock.ms, "都还没见到已发布的场次"),
                             (clock.ms + 60_000, "BTC-15M 发布到 09:01（开场前 1 分钟）；ETH-15M 还没见到已发布的场次")):
            ctl.listed_by_card["BTC-15M"] = listed
            self.assertEqual(self.line(ctl), "各卡：" + said)
        ctl.ledger.close()

    async def test_one_card(self):
        """One card lit: "已发布到 还没见到已发布的场次" was the line while none had been seen."""
        ctl, api, clock = tp.controller(PREOPEN_MARKETS="btc", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_WEEKEND="off")
        self.assertEqual(self.line(ctl), "还没见到已发布的场次")
        clock.ms = SAT + HOUR
        self.assertEqual(self.line(ctl), "眼下没有要挂的场次")
        ctl.listed_until_ms = clock.ms
        self.assertEqual(self.line(ctl), "眼下没有要挂的场次")
        ctl.listed_until_ms = clock.ms + 30 * 60_000
        self.assertEqual(self.line(ctl), "已发布到 01:30（开场前 30 分钟）")
        self.assertEqual(ctl.listed_line({"BTC-15M": clock.ms + 15 * 60_000}, set()), "已发布到 01:30（开场前 30 分钟），挂到 01:15:00")
        ctl.listed_until_ms = 0
        self.assertEqual(ctl.listed_line({"BTC-15M": clock.ms + 15 * 60_000}, set()), "还没见到已发布的场次，挂到 01:15:00")
        ctl.ledger.close()
        ctl, api, clock = tp.controller(PREOPEN_MARKETS="none")
        self.assertEqual(self.line(ctl), "没选卡：不挂新场次（控制台“预挂哪几张卡”一键全关；再点亮一张就恢复）")
        ctl.ledger.close()

    async def test_the_count_beside_it_is_the_same(self):
        """The status reads the rounds to look for once, for this line and for 已发布未挂: the same count as asked alone."""
        ctl, api, clock = tp.controller(PREOPEN_MARKETS="btc,eth", PREOPEN_AHEAD_MINUTES="1440")
        ctl.listed_by_card.update({"BTC-15M": tp.NOW + 2 * HOUR, "ETH-15M": tp.NOW + HOUR})
        asked = []
        real = p.window_starts

        def counted(*args, **kw):
            if len(args) > 3:  # (the tests' own second look, to compare the kept verdicts with, is asked without them)
                asked.append(args[0])
            return real(*args, **kw)
        p.window_starts = counted
        try:
            text = ctl.status()
        finally:
            p.window_starts = real
        self.assertEqual(asked, [tp.NOW])
        alone = ctl.unplaced()
        self.assertEqual(alone, ctl.unplaced(real(tp.NOW, ctl.owner.config, ctl.settings)))
        self.assertEqual(alone[0], 12)  # 2 hours of BTC's quarters and one of ETH's
        self.assertIn(f"\n已发布未挂：{alone[0]} 场", text)
        self.assertEqual(ctl.unplaced([]), (0, 0, 0.0), "none to look for: none waiting")
        ctl.ledger.close()


class Costs(unittest.IsolatedAsyncioTestCase):
    maxDiff = None

    async def test_the_line(self):
        bot, t, digest = await wf.bought(100)
        head = "吃单成本：1,284 笔已按 Predict 成交记录改成真实成交价（合计少 $543.60"
        fee = "，其中 1,160 笔的手续费原来算在成本里、现在从份数里扣"
        for kept, left, apart, line in (
                # the owner's own of 12-26, with what the store has beside it
                ({"n": 1284, "less": 543.6, "pnl": 17.24, "fees": 1160, "told": True}, 16, 16,
                 head + fee + "；复盘页的累计盈亏因此多了 $17.24），还有 16 笔和成交记录对不上，先按限价记，每 6 小时再读一次"),
                ({"n": 1284, "less": 543.6, "pnl": -76.24, "fees": 1160}, 0, 0, head + fee + "；复盘页的累计盈亏因此少了 $76.24）"),
                ({"n": 1284, "less": 543.6, "pnl": 0.004, "fees": 0}, 3, 0, head + "），还有 3 笔按限价记、等读成交记录"),
                ({"n": 1284, "less": 543.6, "pnl": 0.005, "fees": 0}, 0, 0, head + "；复盘页的累计盈亏因此多了 $0.01）"),
                ({"n": 1284, "less": 543.6, "pnl": -0.005, "fees": 0}, 0, 0, head + "；复盘页的累计盈亏因此少了 $0.01）"),
                ({"n": 1284, "less": 543.6}, 18, 16, head + "），还有 2 笔按限价记、等读成交记录，另有 16 笔和成交记录对不上，先按限价记，每 6 小时再读一次"),
                # (some booked since the last look: never more said to be apart than are left)
                ({"n": 1284, "less": 543.6}, 2, 16, head + "），还有 2 笔和成交记录对不上，先按限价记，每 6 小时再读一次"),
                (None, 2, 1, "吃单成本：0 笔已按 Predict 成交记录改成真实成交价（合计少 $0.00），还有 1 笔按限价记、等读成交记录，另有 1 笔和成交记录对不上，先按限价记，每 6 小时再读一次"),
                (None, 0, 0, "")):
            bot.store.delete_keys([bot.LIVE_COST_KEY])
            if kept is not None:
                bot.store.put(bot.LIVE_COST_KEY, kept)
            bot.live_cost_open_n, bot.live_cost_apart_n = left, apart
            self.assertEqual(bot.live_cost_line(), line)
        self.assertEqual(bot.LIVE_COST_WAITS_MS[-1], 6 * HOUR, "the words' six hours")

    async def test_which_do_not_account_for_it(self):
        """An order an hour old and asked already: its matches were listed long ago. A fresh one, or one not asked since the start: still to be read."""
        bot, t, digest = await wf.bought(100)
        opened = int(t["opened"])
        apart = "还有 1 笔和成交记录对不上，先按限价记，每 6 小时再读一次"
        waiting = "还有 1 笔按限价记、等读成交记录"
        wf.matched(bot, wf.event(wf.leg(digest, 60, 0.45, 1.2)))  # 60 of its 100
        self.assertEqual(bot.live_cost_apart_n, 0)
        at = opened + 200_000
        await wf.read(bot, at)              # asked once: too young to say so
        self.assertEqual(bot.live_cost_waits[digest][0], 1)
        await wf.read(bot, at + 61_000)
        self.assertTrue(bot.live_cost_line().endswith(waiting), bot.live_cost_line())
        bot.live_cost_waits.clear()         # (a restart: what was asked is not remembered)
        await wf.read(bot, opened + HOUR)
        self.assertEqual((bot.live_cost_open_n, bot.live_cost_apart_n), (1, 0), "old, not asked since the start")
        self.assertTrue(bot.live_cost_line().endswith(waiting), bot.live_cost_line())
        bot.live_cost_waits[digest] = (1, opened + 9 * HOUR)   # asked, its next turn hours away
        for late, n in ((HOUR - 1, 0), (HOUR, 1), (2 * HOUR, 1)):
            await wf.read(bot, opened + late)
            self.assertEqual((bot.live_cost_open_n, bot.live_cost_apart_n), (1, n), late)
        self.assertTrue(bot.live_cost_line().endswith(apart), bot.live_cost_line())
        # its matches add up at last: booked, and said no more
        wf.matched(bot, wf.event(wf.leg(digest, 100, 0.48, 2.0)))
        await wf.read(bot, opened + 10 * HOUR)
        self.assertIs(t["cost_confirmed"], True)
        self.assertNotIn("还有", bot.live_cost_line())
        await wf.read(bot, opened + 11 * HOUR)
        self.assertEqual((bot.live_cost_open_n, bot.live_cost_apart_n), (0, 0))


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    program = unittest.main(exit=False, verbosity=1)
    if not program.result.wasSuccessful():
        raise SystemExit(1)
    print("STATUS_WORDS_OK")
