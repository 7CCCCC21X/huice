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
import rules as R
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
        # the gate's own words, whole
        base, first = bot.config, "“做哪种单”选的是只吃单（SIM_WAYS=taker）"
        for change, text in (({}, first), ({"sim_maker_after_hours": 0.05}, first + "（盘后挂单 / 低价挂单模式要先打开挂单）"), ({"sim_maker_deep": 0.05}, first + "（盘后挂单 / 低价挂单模式要先打开挂单）"),
                             ({"sim_markets": type(base.sim_markets)()}, "“做哪些市场”里没选这一类（SIM_MARKETS）")):
            bot.apply_config(m.dataclasses.replace(base, **{"sim_maker_after_hours": 0.0, "sim_maker_deep": 0.0, **change}))
            self.assertEqual(bot.sim_maker_gate(card(NOW), NOW), text)
        self.assertEqual(m.WEB_PAGE.count("notRest("), 3, "both of the page's places say it once: 挂单：不挂（…）")

    def test_the_closing_auctions_line(self):
        """The reminder of a card that holds back: the reason once."""
        costs = m.EdgeCosts(200, 100.0)
        book = m.PredictBook("K", "some-market", "1", "t", ((D("0.45"), D("1000")),), ((D("0.47"), D("1000")),), NOW - 5_000, 200)
        bot = types.SimpleNamespace(daily_book=lambda key, odds: (book, ""), predict_key=lambda title: "K", edge_need=lambda swing: 0.02, edge_costs=lambda: costs)
        odds = m.CloseOdds("X", dt.date(2026, 12, 24), D("100"), "", "", D("100"), 0.01, "", 0.5, 0.8, 0.0, 0.2)
        last = lambda odds: m.Bot.auction_text(bot, "港股收盘竞价", [("恒生指数", odds)], NOW).splitlines()[-1].lstrip("└ ")
        for warn in ("期货锚点是近似值", "期货锚点是近似值，暂不给建议"):
            self.assertEqual(last(m.dataclasses.replace(odds, warn=warn)), "Predict 买1 45.0¢｜卖1 47.0¢｜期货锚点是近似值，暂不给建议")
        self.assertIn("｜👉 ", last(odds))
        self.assertEqual(last(m.CloseOdds("X", dt.date(2026, 12, 24), D("100"), "", "", D("100"), 0.01, "", 0.5, 0.46, 0.0, 0.54)), "Predict 买1 45.0¢｜卖1 47.0¢｜扣除费用和模型误差后没有方向超过门槛 2.0¢")

    async def test_the_markouts_rows(self):
        bot = await sw.ready()
        bot.sim_trades = lambda: {"x": {"maker": True}}
        mark = {m.MARKOUT_HORIZONS[0][1]: {"n": 2, "avg": 0.01, "fair": -0.005}}
        rows = [{"name": "剩 10–15 分钟", "markout": mark, "settled": 3, "pnl": -1234.5}, {"name": "剩 5–10 分钟", "settled": 1, "pnl": None}, {"name": "剩 0–5 分钟", "settled": 0, "pnl": 9.0}]
        bot.journal_analysis = lambda flt: {"analysis": {"windows": {"left": rows}}}
        said = await bot.cmd_markout(m.Request("/markout", [], 1, 0, ADMIN))
        minutes = m.MARKOUT_HORIZONS[0][1][:-1]
        self.assertEqual(said.partition("15 分钟市场，按下单时离窗口结束：\n")[2].splitlines(),
                         [f"  剩 10–15 分钟：{minutes} 分钟 +1.0¢ / -0.5¢（2 笔）；已结算 3 笔，盈亏 −$1,234.50", "  剩 5–10 分钟：还没有标记；已结算 1 笔，盈亏 +$0.00", "  剩 0–5 分钟：还没有标记"])

    async def test_the_costs_in_diag(self):
        """/diag's line of the trader's step: the takers' real costs behind its times, nothing while there is nothing to say."""
        bot = await sw.ready()
        bot.reference_state = {"模拟交易": {"ok_at": time.time() - 2, "error": "", "error_at": 0, "ms": 900, "runs": 50}, "别的": {"ok_at": time.time() - 2, "error": "", "error_at": 0, "ms": 1, "runs": 1}}
        step = lambda: [x for x in bot.diag_state(bot.market.now_ms()) if "吃单成本" in x]
        self.assertEqual(step(), [])
        bot.live_cost_line = lambda: "吃单成本：3 笔已改"
        said = step()
        self.assertEqual((len(said), said[0].count("｜吃单成本：3 笔已改"), "模拟交易" in said[0]), (1, 1, True), said)
        bot.live_cost_line = lambda: ""
        self.assertFalse(any("｜｜" in x or x.endswith("｜") for x in bot.diag_state(bot.market.now_ms())))

    async def test_no_daily_loss_line_is_none(self):
        for cap, want, never in (("0", "日亏损 不限", "日亏损 ≤$0"), ("50", "日亏损 ≤$50", "日亏损 不限")):
            bot = await sw.ready(LIVE_MAX_DAILY_LOSS_USD=cap)
            told = "\n".join(bot.live.summary_lines())
            self.assertNotIn(never, told)
            c = bot.config
            line = f"风控：单笔 ≤${c.live_max_order_usd:g}｜持仓+挂单 ≤${c.live_max_open_usd:g}｜{want}｜吃单 封顶限价单，{c.live_taker_wait} 秒未成交撤单｜自动领取 "
            self.assertEqual([x[:len(line)] for x in bot.live.summary_lines() if x.startswith("风控")], [line])
            row = f"单笔 ≤${c.live_max_order_usd:g}，持仓+挂单 ≤${c.live_max_open_usd:g}，{want}，吃单封顶限价单 {c.live_taker_wait} 秒未成交撤单，自动领取"
            self.assertEqual([r["v"][:len(row)] for r in bot.live.summary_info() if r["k"] == "风控"], [row], "the control page's")
            page = await ask(bot, "/live")
            self.assertEqual([x for x in page.split("\n") if x.startswith("持仓+挂单 ")],
                             [f"持仓+挂单 $0.00 / ${c.live_max_open_usd:g}｜今日已结算盈亏 +$0.00（{'亏损不设上限' if cap == '0' else '上限 −$50'}）｜挂单中 0｜今日下单 0｜失败 0"])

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
        ctl.alive = True
        nothing = ctl.check().split("\n")
        for whole in ("新挂：正常；队列 0 场，等候 0 场", "撤单后超过 15 分钟未结清：0 场", "状态未知的订单：0 张"):
            self.assertIn(whole, nothing)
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
        self.assertTrue(parked.endswith(f"等候 1 场 3 档：{c['name']} 等到 {P.hms(clock.ms + 3_000)}") and c["name"], parked)
        ctl.alive = False  # (a mode that is not running is held by nothing: 正常)
        self.assertTrue(next(x for x in ctl.check().split("\n") if x.startswith("新挂：")).startswith("新挂：正常；队列 0 场，等候 1 场 3 档："))
        self.assertIn("状态未知的订单：6 张：BTC 15分涨跌 08:00–08:15 买涨 47.0¢；", line("状态未知的订单"))
        self.assertEqual([p["slug"] for p in P.one_a_round([{"slug": "a#1"}, {"slug": "b"}, {"slug": "a"}, {"slug": "b#2@3"}])], ["a#1", "b"])
        ctl.ledger.close()


class WhatStayed(Case):
    """A withdrawal's answer: what stayed on the book, how many, why (the whole status page under it used to carry the reason)."""

    async def test_said_whole(self):
        ctl, api, clock = tp.controller()
        of = lambda failed=0, left=0, unanswered=0, errors=(): {"failed": ["x"] * failed, "left": ["x"] * left, "unanswered": ["x"] * unanswered, "errors": list(errors), "removed": 0}
        on, off = "本模式的撤单循环稍后接着撤", "各自到期前仍挂着；重新打开预挂会接着撤，或再发一次）"
        unsure = " 张结果未知（Predict 的应答里没有它们：可能已撤，也可能还挂着；"
        maybe = "各自到期前仍可能挂着；重新打开预挂会接着撤，或再发一次）"
        for alive, result, said in (
                (True, of(), ""), (False, of(), ""),
                (True, of(unanswered=1), f"预挂单有 1{unsure}{on}）"), (False, of(unanswered=2), f"预挂模式已停止：2{unsure}{maybe}"),
                (True, of(2, 3, errors=("旧的", "HTTP 500")), f"预挂单还有 5 张没撤成（HTTP 500）：{on}"), (True, of(0, 1), f"预挂单还有 1 张没撤成（没发出）：{on}"),
                (True, of(1, 0, 4, ("HTTP 500",)), f"预挂单还有 1 张没撤成（HTTP 500）：{on}；4{unsure}{on}）"),
                (False, of(1, 1, errors=("HTTP 500",)), f"预挂模式已停止：还有 2 张没撤成（HTTP 500；{off}"), (False, of(0, 1), f"预挂模式已停止：还有 1 张没撤成（没发出；{off}"),
                (False, of(1, 0, 2, ("HTTP 500",)), f"预挂模式已停止：还有 1 张没撤成（HTTP 500；{off}；2{unsure}{maybe}")):
            ctl.alive = alive
            self.assertEqual(ctl.left_said(result), said)
        # a bigger book on a stopped controller, nobody's loop to leave it to: a try of its own, what went and what did not
        ago = {"phase": "active", "accounted": False, "cancel_ms": clock.ms + 60_000, "start_ms": clock.ms + 90_000, "end_ms": clock.ms + 990_000, "price": "0.47", "name": "BTC"}
        n = P.BULK_MIN_IDS + 2
        for i in range(n // 2):
            ctl.ledger.save({**ago, "slug": f"btc-updown-15m-{i}", "orders": {side: {"state": "open", "hash": f"0x{i}{side}", "id": f"{i}{side}", "filled": 0.0} for side in ("up", "down")}})
        ctl.alive, asked = False, []
        for result, said in ((of(), f"预挂模式已停止：{n} 张预挂单已撤"), (of(1, 2, errors=("HTTP 500",)), f"预挂模式已停止：{P.DEAD_WITHDRAW_S} 秒内撤了 {n - 3} 张，还有 3 张没撤成（HTTP 500；{off}"),
                             (of(0, 1), f"预挂模式已停止：{P.DEAD_WITHDRAW_S} 秒内撤了 {n - 1} 张，还有 1 张没撤成（没发出；{off}"),
                             (of(0, 0, 4), f"预挂模式已停止：{P.DEAD_WITHDRAW_S} 秒内撤了 {n - 4} 张；4{unsure}{maybe}"),
                             (of(1, 0, 4, ("HTTP 500",)), f"预挂模式已停止：{P.DEAD_WITHDRAW_S} 秒内撤了 {n - 5} 张，还有 1 张没撤成（HTTP 500；{off}；4{unsure}{maybe}")):
            async def cancel_all(reason, free=False, deadline_s=None):
                asked.append((reason, deadline_s))
                return result
            ctl.cancel_all = cancel_all
            self.assertEqual(await ctl.withdraw_all("管理员撤单"), said)
        self.assertEqual(set(asked), {("管理员撤单", P.DEAD_WITHDRAW_S)})
        ctl.ledger.close()

    async def test_the_operators_stop_is_no_problem_of_the_modes(self):
        """An order that met the owner's pause at its gate leaves no 最近问题 behind; one that met anything else does."""
        for word, kept in (("管理员暂停", True), ("", False)):
            ctl, api, clock = tp.controller()
            ctl.error, live = "上一个问题", {"ready": True}

            async def meanwhile():
                if word:
                    ctl.owner.live_paused = lambda: word
                else:
                    ctl.owner.live.ready = False
            api.before = meanwhile
            c = P.candidate(tp.market(), tp.NOW, ctl.owner.config, ctl.settings)
            self.assertEqual(await ctl.place_pair({**c, "market": tp.market(), "read_ms": tp.NOW}), "")
            self.assertEqual((api.sent, ctl.ledger.rows), ([], {}), "nothing went out, nothing is kept")
            self.assertEqual(ctl.error, "上一个问题" if kept else "账户未就绪")
            self.assertEqual(ctl.stop_words, ctl.withdrawing() if kept else "")
            await tp.PreopenTests.finish(None, ctl)

    async def test_limits_written_out(self):
        """The mode's own cap and the per-order one in the millions, as the pair's price: $1e+06 stood there."""
        ctl, api, clock = tp.controller()
        ctl.balance = 9e9
        ctl.settings = m.dataclasses.replace(ctl.settings, max_open_usd=2_345_678.0)
        ctl.risk = lambda: 2_000_000.0
        self.assertEqual(ctl.budget_problem(pair_usd=1_234_567.0, side_usd=617_283.5), "预挂资金上限不足：已预留 2000000.00U，再挂一场双边要 1234567U，限额 2345678U（PREOPEN_MAX_OPEN_USD）")
        self.assertIn("本模式预留 2000000.00U（限额 2345678U）", ctl.check())
        self.assertIn("预留 2000000.00U / 限额 2345678U（", ctl.status())
        ctl.settings = m.dataclasses.replace(ctl.settings, max_open_usd=0.0)
        self.assertIn("本模式预留 2000000.00U（不设上限）", ctl.check())
        self.assertIn("预留 2000000.00U，不设上限（", ctl.status())
        ctl.owner.config = m.dataclasses.replace(ctl.owner.config, live_max_order_usd=1_234_567.0)
        self.assertEqual(ctl.budget_problem(pair_usd=2_469_136.0, side_usd=1_234_568.0), "LIVE_MAX_ORDER_USD 小于每边 1234568U")
        self.assertEqual(ctl.budget_problem(pair_usd=2_469_134.0, side_usd=1_234_567.0), "")
        ctl.balance = 12.0
        self.assertEqual(ctl.budget_problem(pair_usd=2_469_134.0, side_usd=1_234_567.0), "可用USDT 12.00U 不够一场双边（2469134U）")
        ctl.ledger.close()

    async def test_rounds_at_the_end(self):
        """Switched off: the rounds whose fills are still unread; the process stopping: the rounds left on the book."""
        ctl, api, clock = tp.controller()
        base = {"phase": "closed", "accounted": False, "cancel_ms": clock.ms - 60_000, "start_ms": clock.ms - 30_000, "end_ms": clock.ms + 870_000, "expires": (clock.ms + 870_000) // 1000, "price": "0.47", "name": "BTC"}
        rows = [f"btc-updown-15m-{i}{level}" for i in (1, 2) for level in ("", "#1", "#2")]
        for slug in rows:
            ctl.ledger.save({**base, "slug": slug, "orders": {side: {"state": "removed", "hash": f"0x{slug}{side}", "id": slug + side, "filled": 0.0} for side in ("up", "down")}})
        told: list = []
        ctl.notify = lambda text, key="", **kw: told.append(text)
        ctl.rest_cleared, ctl.results_awaited = (lambda now: True), (lambda now: 0)
        ctl.wind_down("预挂模式已关闭")
        await asyncio.wait_for(ctl.cancellation_loop(), 5)
        self.assertEqual(told, ["✅ 开盘前预挂已关闭：本模式的挂单已全部撤完（2 场 6 档的成交还没核对完，下次开启时接着核对）"])
        for slug in rows:
            ctl.ledger.rows[slug]["phase"] = "active" if slug != rows[5] else "closed"
        ctl.owner.stopping.set()
        with mock.patch.object(P.LOG, "info") as log:
            await ctl.on_stop()
        self.assertEqual([c.args[0] % c.args[1:] for c in log.call_args_list], ["开盘前预挂：2 场 5 档挂单留在簿上（签名到期兜底，重启后接管）"])
        await tp.PreopenTests.finish(None, ctl)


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
        # a paper record beside the real ones, one whose order has no number yet; a row with no figures, one very long
        ours = dict(bot.sim_trades())
        bot.sim_trades = lambda: {**ours, "paper": {"market": "1", "label": "吃跌"}, "sending": {"market": "2", "label": "挂跌", "live": {"order_id": None}}}
        none = {"id": "902", "order": {"side": 0, "makerAmount": "0", "takerAmount": "0"}}
        api.open["902"], api.open["903"] = none, {"id": "903", "what": "x" * 400}
        said = (await bot.live_action("orders", [], NOW)).split("\n")
        self.assertEqual(said[1], f"#{oid} 买涨 55.0¢×100 恒生指数（OPEN），已成交 30 份")
        self.assertEqual((said[4], len(said[5]), said[5][-1]), (json.dumps(none), 300, "…"))
        # the market's number wherever the row has it; nowhere: none said
        api.open["902"] = {**api.open["900"], "id": "902", "marketId": 8888}
        api.open["903"] = {**api.open["900"], "id": "903"}
        api.open["904"] = {**api.open["900"], "id": "904", "market": {"id": "7777", "title": "Somebody else's"}, "amountFilled": str(WEI // 2)}  # (Predict's own title; half a share)
        del api.open["902"]["market"], api.open["903"]["market"]
        said = (await bot.live_action("orders", [], NOW)).split("\n")
        self.assertEqual(said[6], "#904 买 40.0¢×50 Somebody else's（OPEN），已成交 0.5 份｜不是机器人做的市场（市场号 7777），可能是你手动挂的")
        self.assertEqual(said[4:6], ["#902 买 40.0¢×50（OPEN）｜不是机器人做的市场（市场号 8888），可能是你手动挂的", "#903 买 40.0¢×50（OPEN）｜不是机器人做的市场，可能是你手动挂的"])
        del bot.sim_trades, api.open["902"], api.open["903"], api.open["904"]
        # in a few words (/preopen check's): a sale, one with no price
        sale = {"id": 7, "status": "OPEN", "amount": str(50 * WEI), "order": {"side": 1, "makerAmount": str(50 * WEI), "takerAmount": str(30 * WEI)}}
        self.assertEqual((P.order_brief(sale), P.order_brief(sale, "涨")), ("#7 卖 60.0¢×50（OPEN）", "#7 卖涨 60.0¢×50（OPEN）"))
        self.assertEqual(P.order_brief({"id": 8, "amount": str(5 * WEI), "order": {"side": 0, "makerAmount": "0", "takerAmount": str(5 * WEI)}}), "#8 买 ?×5（?）")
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
        # ...and how far a settled one's result is confirmed, its number behind it; one with no number yet: its state
        (tid, t), = bot.sim_trades().items()
        head = f"{m.stamp(t['opened'], seconds=False)} 恒生指数 挂涨 55.0¢×100 → "
        for change, words in (({"status": "settled", "payout": 1.0, "shares": 100.0, "confirm": "confirmed"}, f"赢 +$45.00·已确认（#{oid}）"),
                              ({"status": "settled", "payout": 0.0, "shares": 100.0}, f"输 −$55.00·预结算（#{oid}）"), ({"status": "filled", "shares": 100.0}, f"持仓（#{oid}）"),
                              ({"status": "cancelled", "live": {**t["live"], "order_id": None, "state": "done"}}, "已撤单（done）")):
            bot.sim_trades = lambda: {tid: {**t, **change}}
            self.assertEqual([x for x in bot.live_text(NOW).split("\n") if " 挂涨 55.0¢×100 → " in x], [head + words])
        del bot.sim_trades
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
        # one without its figures: as it came
        api.open.clear()
        api.open["77"] = {"id": "77", "status": "OPEN", "amount": str(50 * WEI), "amountFilled": "0", "market": {"id": "7777"}, "order": {"side": 0, "takerAmount": str(50 * WEI)}}
        said = (await bot.live_action("orders", [], NOW)).split("\n")
        self.assertEqual(json.loads(said[1]), api.open["77"], said)
        # the new protocol's own list after it, in the same words; as it came when asked for; none at all: no word of the raw ones
        api.open.clear()
        rows = [{"id": str(i), "what": "a shape nobody reads"} for i in range(3)]

        async def predict_orders(status, max_pages=0):
            return rows
        api.predict_orders, api.orders_complete, api.predict_orders_complete = predict_orders, True, False
        as_sent = "".join(f'\n{{"id": "{i}", "what": "a shape nobody reads"}}' for i in range(3))
        both = "Predict 上的开放订单：\n无\n新协议（/v2）的开放订单"
        self.assertEqual(await bot.live_action("orders", [], NOW), f"{both}（读到 3+ 张）：{as_sent}\n原始数据：/live orders raw")
        self.assertEqual(await bot.live_action("orders", ["raw"], NOW), f"{both}（读到 3+ 张）：{as_sent}")
        api.predict_orders_complete = True
        self.assertEqual(await bot.live_action("orders", [], NOW), f"{both}（读到 3 张）：{as_sent}\n原始数据：/live orders raw")
        rows.clear()
        self.assertEqual(await bot.live_action("orders", [], NOW), f"{both}：\n无")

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
        self.assertEqual(text, "已请求撤销预挂单，预挂模式已暂停。\n预挂的详情：/preopen；恢复预挂：/preopen resume\n原策略没有真实挂单可撤。")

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
        for day, want in ((1163.40, "预挂没在运行：它今天赚的 +$1,163.40 不算进这个数（止损线只计它的亏损；复盘页的“今天”算了它）"), (-12.0, ""), (0.0, ""), (None, "")):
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

    async def test_the_modes_day_while_it_runs_and_while_it_winds_down(self):
        """Running: its gain is in the sum, nothing to say. Winding down, or stopped with its records still in memory: left out, off those records."""
        bot, ctl, _ = await self.with_preopen()
        bot.preopen_file_day = lambda: 7.0  # (never the file while the mode's own records are here)
        ctl.daily_pnl = lambda: 25.0
        note = "预挂没在运行：它今天赚的 +$25.00 不算进这个数（止损线只计它的亏损；复盘页的“今天”算了它）"
        self.assertEqual((bot.preopen_day_note(), bot.preopen_pnl()), ("", 25.0))
        ctl.winding = "关闭中"
        self.assertEqual((bot.preopen_day_note(), bot.preopen_pnl()), (note, 0.0))
        ctl.winding, ctl.alive = "", False
        self.assertEqual((bot.preopen_day_note(), bot.preopen_pnl()), (note, 0.0))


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
        rows = {key: (name, text) for key, name, text in m.CONTROL_KEYS}
        for key, name, begins in (("SIM_LATE_EDGE_CENTS", "收盘前最后一段的门槛（¢/份）", "0～50：指数、个股日涨跌的卡（"), ("SIM_LATE_MINUTES", "收盘前最后一段是多少分钟", "0～1440：上一项管收盘前多长时间，默认 60（最后一小时）。"),
                                  ("LIVE_NOTIFY", "真实订单的 Telegram 通知", "开 = 真实下单、成交、撤单、失败都发 Telegram 通知。关了、发过 /pause 或没有订阅，这些大事也照样私聊管理员：")):
            self.assertEqual((rows[key][0], rows[key][1][:len(begins)]), (name, begins))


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
        for money in (L.money, R.money):
            self.assertEqual([money(x) for x in (1234.5, -5.0, -0.004, 0.004, -0.006, 0.0)], ["+$1,234.50", "−$5.00", "+$0.00", "+$0.00", "−$0.01", "+$0.00"])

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
        self.assertTrue(said.endswith("\n不带货币时价格须与币安显示值同口径；不自动换汇"), said)
        answer = await ask(bot, example)
        self.assertEqual(answer.count("✅"), 2, answer)
        for name in ("setclose", "setexchange"):
            line = next(c for c in m.COMMANDS if c.name == name)
            self.assertTrue("MM-DD" in line.example and "换成收盘那天" in line.note and "09-17" not in line.example + line.note)

    async def test_a_command_answered_with_its_usage_is_no_change(self):
        """/live log: what was changed from Telegram — one answered with how it is written changed nothing (it stood among the changes)."""
        bot = await sw.ready()
        kept = lambda: [(e["action"], e.get("ok", True)) for e in bot.store.get("control:log") or []]
        self.assertTrue((await ask(bot, "/live mode abc")).startswith("用法："))
        self.assertEqual(kept(), [])
        await ask(bot, "/live pause")
        self.assertEqual(kept(), [("/live pause", True)])
        await ask(bot, "/live resume")
        self.assertEqual(kept(), [("/live pause", True), ("/live resume", True)])
        await ask(bot, "/live")  # (a look is none either)
        self.assertEqual(len(kept()), 2)

    async def test_a_typed_close_far_off_the_feeds(self):
        """1.155.51: noughts too few are taken (too many are refused) — said at once, by how much and against what; what is typed stands."""
        bot = await sw.ready(SYMBOLS="SKHYNIXUSDT,UNITREEUSDT,HK0625USDT")
        now = bot.market.now_ms()
        last = m.beijing_day(now / 1000 - 86_400)[5:]
        close_ms = int(dt.datetime.fromisoformat(f"{m.beijing_day(now / 1000 - 86_400)}T14:30").replace(tzinfo=m.BEIJING).timestamp() * 1000)
        feed = lambda symbol, value, currency, source: bot.stocks.closes.__setitem__(symbol, m.Baseline(D(value), "k", "l", 0, close_ms, currency, source))
        doubt = lambda text: [x for x in text.split("\n") if "是不是填错了" in x]
        self.assertEqual(doubt(await ask(bot, f"/setexchange SKHYNIX 1.178 KRW {last} 14:30")), [], "nothing to compare it with")
        feed("SKHYNIXUSDT", "1178000", "KRW", "韩交所000660·Yahoo")
        said = f"⚠️ SKHYNIXUSDT 行情源的收盘价是 1,178,000 KRW（{last} 14:30·Yahoo），你填的"
        for typed, words in (("1.178", "只有它的 1,000,000 分之一"), ("589000", "只有它的 2 分之一"), ("600000", "和它差 49%"), ("930000", "和它差 21%"),
                             ("1430000", "和它差 21%"), ("2356000", "是它的 2 倍"), ("11780000", "是它的 10 倍")):
            text = await ask(bot, f"/setexchange SKHYNIX {typed} KRW {last} 14:30")
            self.assertEqual(doubt(text), [said + words + "：是不是填错了？"], typed)
            self.assertTrue(text.startswith("✅ SKHYNIXUSDT 证券交易所收盘价：") and text.split("\n")[1] == doubt(text)[0], text)
        self.assertEqual(bot.store.get(f"exchange:SKHYNIXUSDT:{m.beijing_day(now / 1000)}")["value"], "11780000", "what is typed stands")
        for near in ("1178000", "960000", "1400000"):
            self.assertEqual(doubt(await ask(bot, f"/setexchange SKHYNIX {near} KRW {last} 14:30")), [], near)
        # ...in another currency, and in none (the contract's own unit: US dollars, or the Hong Kong dollars SHEIN's is quoted in)
        self.assertEqual(doubt(await ask(bot, f"/setexchange SKHYNIX 8.47 USD {last} 14:30")), [], "no rate for the won")
        bot.fx.rates = {"KRW": D("1390"), "HKD": D("7.8")}
        self.assertEqual(doubt(await ask(bot, f"/setexchange SKHYNIX 847 USD {last} 14:30")), [])
        self.assertEqual(doubt(await ask(bot, f"/setexchange SKHYNIX 8.47 USD {last} 14:30")), [said + "只有它的 100 分之一：是不是填错了？"])
        # (none typed: the odds take it in won, 相对交易所 in dollars — said is what it comes nearest to, and which that is)
        for typed, words in (("8.47", "（没写币种，按美元算）只有它的 100 分之一"), ("1700", "（没写币种，按美元算）是它的 2 倍"),
                             ("11780000", "（没写币种，按 KRW 算）是它的 10 倍"), ("117800", "（没写币种，按 KRW 算）只有它的 10 分之一")):
            self.assertEqual(doubt(await ask(bot, f"/setexchange SKHYNIX {typed} {last} 14:30")), [said + words + "：是不是填错了？"], typed)
        for rates in (bot.fx.rates, {}):  # ...right in won, the won not said: 1,400 times too high it was called
            bot.fx.rates, kept = rates, bot.fx.rates
            text = await ask(bot, f"/setexchange SKHYNIX 1178000 {last} 14:30")
            self.assertEqual(text.split("\n")[1], said + "对得上，但没写币种，“相对交易所”会拿它当美元比：请在价格后面加上 KRW 再发一次", text)
            self.assertEqual(doubt(text), [])
            for near in ("847", "1178000 KRW"):
                self.assertNotIn("行情源的收盘价是", await ask(bot, f"/setexchange SKHYNIX {near} {last} 14:30"), (near, rates))
            bot.fx.rates = kept
        feed("HK0625USDT", "35.56", "", "港交所00625·新浪")
        self.assertEqual(doubt(await ask(bot, f"/setexchange SHEIN 35.6 {last} 16:00")) + doubt(await ask(bot, f"/setexchange SHEIN 35.6 HKD {last} 16:00")), [])
        self.assertEqual(doubt(await ask(bot, f"/setexchange SHEIN 3.56 {last} 16:00")),
                         [f"⚠️ HK0625USDT 行情源的收盘价是 35.56（{last} 14:30·新浪），你填的只有它的 10 分之一：是不是填错了？"])
        # ...each of a batch under its own line; a reference for the alerts (/setclose) is measured against Binance's price, not this one
        lines = (await ask(bot, f"/setexchange {last} 14:30\nSKHYNIX 1178 KRW\nSHEIN 35.5")).split("\n")
        self.assertTrue(lines[0].startswith("✅ SKHYNIXUSDT") and "分之一" in lines[1] and lines[2].startswith("✅ HK0625USDT") and "是不是填错了" not in lines[3], lines)
        self.assertEqual(doubt(await ask(bot, f"/setclose SKHYNIX 8.47 {last} 14:30")), [])

    async def test_what_the_answer_says(self):
        bot = await sw.ready(SYMBOLS="UNITREEUSDT")
        now = bot.market.now_ms()
        today, last = m.beijing_day(now / 1000), m.beijing_day(now / 1000 - 86_400)
        text = await ask(bot, f"/setexchange UNITREE 75 CNY {last[5:]} 15:00")
        self.assertIn(f"✅ UNITREEUSDT 证券交易所收盘价：75 CNY｜适用日 {today}（北京时间）｜收盘 {last[5:]} 15:00（北京时间）\n", text)
        self.assertIn("⚠️ 适用日当天，这张卡的概率按你填的价当昨收算，下单会跟着变（只有盘中和行情源的昨收差 20% 以上时不用它，收盘后不管差多少都用）；填错了照原样再发一次对的。", text)
        for untrue in ("仅作对照显示", "不参与触发判断"):
            self.assertNotIn(untrue, text)
        self.assertNotIn("这一天已经过去", text)
        self.assertEqual(json.loads(json.dumps(bot.store.get(f"exchange:UNITREEUSDT:{today}")))["value"], "75")
        text = await ask(bot, f"/setexchange UNITREE 75 CNY {last[5:]} 15:00 {last}")
        self.assertIn("⚠️ 这一天已经过去，用不上（适用日不是收盘那天；不写就是今天）", text)
        about = next(c for c in m.COMMANDS if c.name == "setexchange")
        self.assertTrue("按它当昨收算，下单跟着变" in about.description and "对照显示" not in about.description + about.note)
        of = {c.name: (c.description, c.note) for c in m.COMMANDS}
        self.assertEqual(of["setexchange"], ("手填证券交易所收盘价（通常不用填）：当天这张卡的概率按它当昨收算，下单跟着变",
                                             "货币和收盘时间（北京，MM-DD 换成收盘那天）都要写（没写时间的不用来算，这张卡当天还可能没有概率）"))
        self.assertEqual((of["setclose"][0], of["setclose"][1].split("\n")[0]), ("设置手动参考价，可一次发多条", "示例：75 是基准，MM-DD 16:00 是它的收盘时间（北京，可省略），MM-DD 换成收盘那天"))
        self.assertEqual(of["setclose"][1].split("\n")[1:], ["  末尾再写 YYYY-MM-DD 可指定适用日（默认今天）；批量：每行一组，首行可写统一适用日"])
        self.assertEqual((of["prob"], of["book"]), (("查看各标的下个收盘涨跌概率及计算过程", "不写名字就全列；可以写几个，如 /prob 恒指 宇树"),
                                                    ("对比 Predict 订单簿和模型公平价，看挂涨还是挂跌优势大", "不写名字就全列；可以写几个")))
        self.assertTrue((await ask(bot, "/edge off")).startswith("ℹ️ 默认门槛取消不了，只能改（/edge 6）。不想收优势提醒：这里的提醒全停发 /pause，只关优势提醒在部署变量里设 EDGE_ALERT=off。\n"))


class SettingsWords(Case):
    """Item 31: the refusals and the lists of the control page."""

    async def test_a_refusal_names_the_box(self):
        bot = await sw.ready()
        for wrong, why in (({"LIVE_MAX_OPEN_USD": "0"}, "LIVE_MAX_OPEN_USD 必须在 1～100000000 之间（就是“"), ({"SIM_MAKER_MIN_BID": "-1"}, "SIM_MAKER_MIN_BID 必须在 0～10000000 之间（就是“")):
            self.assertTrue(bot.control_set(wrong)["message"].startswith(why), bot.control_set(wrong))  # (it said 1～1e+08)
        self.assertEqual(bot.control_set({"SIM_SHARES": "1" * 201})["message"], f"SIM_SHARES 太长（就是“{m.CONTROL_NAMES['SIM_SHARES']}”这一项）")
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

    async def test_letters_where_a_number_belongs(self):
        """1.155.55 (the fifth walk): one box — 股票卡距涨跌停不足几 % 时不挂 — answered letters "could not convert string to float: 'abc'"."""
        bot = await sw.ready()
        key = "PREOPEN_LIMIT_GAP_PCT"
        named = f"（就是“{m.CONTROL_NAMES[key]}”这一项）"
        for typed in ("abc", "2%", "1.5.5", "二", "$2", "x" * 60):
            self.assertEqual(bot.control_set({key: typed}), {"ok": False, "message": m.control_named(f"{key} 要填数字（0～20，不带单位），现在是“{typed[:24]}”")}, typed)
            self.assertIn(named, bot.control_set({key: typed})["message"])
        for typed in ("30", "-1", "nan", "inf"):
            self.assertEqual(bot.control_set({key: typed})["message"], m.control_named(f"{key} 0～20（0 = 不管涨跌停和临停）"), typed)
        for typed, held in (("3", 3.0), ("1.5", 1.5), (" 2.5 ", 2.5), ("0", 0.0), ("20", 20.0)):
            self.assertTrue(bot.control_set({key: typed})["ok"], typed)
            self.assertEqual(bot.config.preopen.limit_gap_pct, held)
        env = {"TELEGRAM_BOT_TOKEN": "1:x"}
        self.assertEqual((m.Config.from_env(env).preopen.limit_gap_pct, m.Config.from_env({**env, key: ""}).preopen.limit_gap_pct), (2.0, 0.0), "unset, and set to nothing: as before")

    def test_no_setting_answers_in_a_programs_words(self):
        """Every setting of the control page, given what is no number: taken, or refused in words that name it."""
        env = {"TELEGRAM_BOT_TOKEN": "1:x", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k", "PREOPEN_15M": "on", "PREOPEN_OWN_MARKETS": "all"}
        refused = 0
        for key, _, _ in m.CONTROL_KEYS:
            for typed in ("abc", "1.5.5", "5%", "二", "--5", "1,5"):
                try:
                    m.Config.from_env({**env, key: typed})
                except ValueError as error:
                    refused += 1
                    said = str(error)
                    self.assertRegex(said, "[\u4e00-\u9fff]", (key, typed))
                    self.assertNotRegex(said, "(?i)could not convert|invalid literal|unpack|NoneType|ConversionSyntax|InvalidOperation", (key, typed))
        self.assertGreater(refused, len(m.CONTROL_KEYS) * 3)

    async def test_a_market_nobody_knows(self):
        bot = await sw.ready()
        said = bot.control_set({"SIM_SKIP": "abc,HSI"})
        self.assertTrue(said["ok"])
        self.assertIn("⚠️ 现在没有这些市场：ABC（代码写错了？照存了，但不起作用）", said["message"])
        self.assertEqual(bot.config.sim_skip, frozenset({"ABC", "HSI"}) if isinstance(bot.config.sim_skip, frozenset) else bot.config.sim_skip)
        self.assertNotIn("现在没有这些市场", bot.control_set({"SIM_SHARES": "120"})["message"], "another setting saved: that list was not this save's")
        for names, shown in ((("ABC", "BCD", "CDE", "DEF", "EFG"), "ABC、BCD、CDE、DEF、EFG（"), (("ABC", "BCD", "CDE", "DEF", "EFG", "FGH", "HSI"), "ABC、BCD、CDE、DEF、EFG…（")):
            bot.control_set({"SIM_SKIP": "HSI"})
            self.assertIn("⚠️ 现在没有这些市场：" + shown, bot.control_set({"SIM_SKIP": ",".join(names)})["message"])
        # 1.155.51: named there before this save — a card taken off since, or one said at its own save: not asked about again; another is
        self.assertNotIn("现在没有这些市场", bot.control_set({"SIM_SKIP": "ABC,HSI"})["message"])
        self.assertIn("⚠️ 现在没有这些市场：NEW（", bot.control_set({"SIM_SKIP": "ABC,HSI,NEW"})["message"])
        self.assertIn("现在没有这些市场：ABC（", bot.control_set({"SIM_MAKER_FLOOR_MARKETS": "ABC"})["message"], "in another list: as new there")
        self.assertNotIn("现在没有这些市场", bot.control_set({"SIM_SKIP": "HSI,UNITREEUSDT"})["message"])
        self.assertNotIn("现在没有这些市场", bot.control_set({"SIM_SKIP": ",".join(m.DEFAULT_SIM_SKIP) or "HSI"})["message"])
        self.assertNotIn("现在没有这些市场", bot.control_set({"SIM_SKIP": ""})["message"])
        for key, value in (("SIM_MARKET_BLEND", "XYZ:0.5"), ("SIM_MAKER_DEEP_MARKETS", "XYZ")):
            self.assertIn("现在没有这些市场：XYZ", bot.control_set({key: value})["message"], key)
        for field in bot.MARKET_LISTS.values():
            self.assertTrue(hasattr(bot.config, field), field)
        self.assertLessEqual(set(bot.MARKET_LISTS), set(m.CONTROL_KEY_SET))

    def test_an_alerts_reason(self):
        """1.155.51: the first alert of a new baseline — every day's, after the close — and of a new threshold said the price had come back
        within 80% of the threshold before."""
        D, one = m.D, m.D(1)
        plan = lambda state, change, now=1000.0, key="b", threshold=one, gap=30: m.alert_plan(state, key, D(change), now, threshold, 300, one, gap)
        new, back = "超过阈值（刚换了基准价，或改了阈值 / 基准模式）", "重新超过阈值（曾回到阈值 80% 以内）"
        passive, first = plan({}, "1.5")
        self.assertEqual((first.reason, "anew" in passive, first.next_state), ("首次超过阈值", True, {"baseline_key": "b", "side": 1, "highest_tier": 1, "last_sent": 1000.0}))
        self.assertIsNone(plan(first.next_state, "1.5", 1100.0)[1])
        self.assertEqual(plan(first.next_state, "1.5", 1300.0)[1].reason, "持续超标提醒")
        self.assertEqual(plan(first.next_state, "2.5", 1100.0)[1].reason, "偏离继续扩大")
        self.assertEqual(plan(first.next_state, "-1.5", 1100.0)[1].reason, "方向反转并超过阈值")
        # back within 80%, and over it again
        passive, none = plan(first.next_state, "0.8", 1100.0)
        self.assertEqual((none, passive["side"], "anew" in passive), (None, 0, False))
        self.assertEqual(plan(passive, "1.5", 1200.0)[1].reason, back)
        # another baseline; a new threshold leaves the time of the last alert alone (reset_alerts)
        for state in (first.next_state, {"last_sent": 1000.0}):
            passive, again = plan(state, "1.5", 1100.0, "c")
            self.assertEqual((again.reason, again.next_state), (new, {"baseline_key": "c", "side": 1, "highest_tier": 1, "last_sent": 1100.0}))
            # ...too soon after the last one, or a little under the threshold at first: said so when it comes
            for early in (plan(state, "1.5", 1010.0, "c"), plan(state, "0.9", 1100.0, "c")):
                self.assertIsNone(early[1])
                self.assertEqual(plan(early[0], "1.5", 1100.0, "c")[1].reason, new)
            # ...within 80% of it first: that one did come back
            passive, none = plan(state, "0.5", 1100.0, "c")
            self.assertEqual((none, plan(passive, "1.5", 1200.0, "c")[1].reason), (None, back))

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
        self.assertEqual(bot.live_small_why(shut, 5, False), "额度只剩 5 份，不是每次份数设小了", "a resting order asks for the general count")
        # (by which kind the order asked about is: a taker's own count, a resting one's)
        self.assertTrue(why(5, 0.1, {"cap": None}).endswith("（把“" + m.CONTROL_NAMES["SIM_TAKER_SHARES"] + "”调大：SIM_TAKER_SHARES）"), why(5, 0.1, {"cap": None}))
        self.assertTrue(why(5).endswith("（额度只剩 5 份，不是每次份数设小了）"), why(5))
        bot.apply_config(m.dataclasses.replace(bot.config, sim_taker_shares=1, sim_taker_after_hours_shares=1))  # (a share is a count too)
        self.assertTrue(bot.live_small_why(shut, 1, True).endswith("SIM_TAKER_AFTER_HOURS_SHARES") and bot.live_small_why(mk, 1, True).endswith("SIM_TAKER_SHARES"))
        bot.apply_config(m.dataclasses.replace(bot.config, sim_taker_shares=5, sim_taker_after_hours_shares=4))
        self.assertTrue(bot.live_small_why(shut, 300, False).endswith("调大：SIM_SHARES"), "a resting order's count is neither of them")
        bot.apply_config(m.dataclasses.replace(bot.config, sim_taker_after_hours_shares=0))
        self.assertTrue(bot.live_small_why(shut, 5, True).endswith("调大：SIM_TAKER_SHARES"), "none of its own after hours: the taker's")
        bot.apply_config(m.dataclasses.replace(bot.config, sim_taker_shares=0))
        self.assertTrue(bot.live_small_why(mk, 300, True).endswith("调大：SIM_SHARES"), "none of its own for takers: the general one")
        # a card with a count of its own (15 分钟涨跌): that one, where it is what binds
        bot.apply_config(m.dataclasses.replace(bot.config, sim_crypto_15m_shares=8, sim_shares=300))
        window = types.SimpleNamespace(settle={"window": 1}, in_session=None)
        self.assertEqual(bot.live_small_why(window, 8, False), f"把“{m.CONTROL_NAMES['SIM_CRYPTO_15M_SHARES']}”调大：SIM_CRYPTO_15M_SHARES")
        self.assertEqual(bot.live_small_why(window, 7, False), "额度只剩 7 份，不是每次份数设小了")
        bot.apply_config(m.dataclasses.replace(bot.config, sim_shares=5))
        self.assertTrue(bot.live_small_why(window, 5, False).endswith("调大：SIM_SHARES"), "the general one is the smaller: that one")

    async def test_a_limit_in_the_millions_is_written_out(self):
        """$1e+06 stood in the refusals: every place a limit is named."""
        bot = await sw.ready(SIM_WAYS="maker")
        mk = card(NOW)
        big = m.dataclasses.replace(bot.config, live_max_order_usd=1_234_567.0, live_max_open_usd=2_345_678.0)
        bot.apply_config(big)
        self.assertEqual(bot.live_room({}, mk, "up", 0.5, 2_500_000), "单笔 $1,250,000.00 超过 LIVE_MAX_ORDER_USD $1234567")
        bot.live_exposure = lambda trades: 2_000_000.0
        self.assertEqual(bot.live_room({}, mk, "up", 0.5, 1_000_000), "持仓+挂单 $2,000,000.00 加本单 $500,000.00 超过 LIVE_MAX_OPEN_USD $2345678")
        bot.live_exposure = lambda trades: 2_345_677.5
        self.assertEqual(bot.live_fit_why({}, 0.5), "持仓+挂单 $2,345,677.50 已占满 LIVE_MAX_OPEN_USD $2345678（剩 $0.50，不够一份）")
        self.assertEqual("\n".join(bot.live.summary_lines()).count("≤$1234567｜持仓+挂单 ≤$2345678｜"), 1)
        # the last look before an order is sent
        bot.live_exposure, bot.live_reserved = (lambda trades: 0.0), (lambda trade: 0.0)
        bot.live.usd = lambda: 5_000_000.0
        order = {"market": "x", "maker": True, "price": 0.5, "order": 10.0, "opened": NOW, "settle": {}, "live": {"want": {"price": 0.5, "shares": 3_000_000.0}, "events": [{"at": NOW}]}}
        self.assertEqual(bot.live_send_block(order, {}, NOW), "单笔最多 $1,500,000.00 超过 LIVE_MAX_ORDER_USD $1234567")
        order["live"]["want"]["shares"] = 2_000_000.0
        bot.live_exposure = lambda trades: 2_000_000.0
        self.assertEqual(bot.live_send_block(order, {}, NOW), "持仓+挂单 $2,000,000.00 加本单 $1,000,000.00 超过 LIVE_MAX_OPEN_USD $2345678")
        bot.live_exposure = lambda trades: 0.0
        self.assertEqual(bot.live_send_block(order, {}, NOW), "", "within both: sent")
        # ...and a test order at a price that may trade
        bot.live_exposure = lambda trades: 2_345_677.5
        self.assertEqual(bot.live_test_hold(1.0), "持仓+挂单 $2,345,677.50 加本单 $1.00 超过 LIVE_MAX_OPEN_USD $2345678")
        self.assertEqual(bot.live_test_hold(0.5), "")
        bot.live_exposure = lambda trades: 0.0
        # the day's loss line, the group's cap, a 15-minute card's unsettled windows, the amount a taker is priced for
        bot.apply_config(m.dataclasses.replace(big, live_max_daily_loss_usd=1_000_000.0, sim_crypto_15m_open_usd=1_000_000.0, predict_trade_usd=1_000_000.0, sim_group_usd=1_000_000.0))
        bot.live_daily_pnl = lambda *a, **k: -1_000_000.0
        self.assertEqual(bot.live_send_block(order, {}, NOW), "今日已结算亏损 −$1,000,000.00 已达 LIVE_MAX_DAILY_LOSS_USD $1000000")
        held, window = [0.0], types.SimpleNamespace(settle={"window": 1}, key="BTC-15M")
        bot.sim_window_open_usd = lambda trades, key: held[0]
        whole = "这张卡未结算的窗口持仓加挂单已有 "
        for held[0], left in ((1_000_000.0, (0.0, whole + "$1,000,000.00，达到15 分钟涨跌未结算窗口总资金上限 $1000000（内测，SIM_CRYPTO_15M_OPEN_USD）")),
                              (1_000_100.0, (0.0, whole + "$1,000,100.00，达到15 分钟涨跌未结算窗口总资金上限 $1000000（内测，SIM_CRYPTO_15M_OPEN_USD）")),
                              (999_999.6, (0.0, whole + "$999,999.60，离15 分钟涨跌未结算窗口总资金上限 $1000000 只剩 $0.40，不够一单（内测，SIM_CRYPTO_15M_OPEN_USD）")), (999_990.0, (20.0, ""))):
            self.assertEqual(bot.sim_window_usd_room({}, window, 0.5), left)
        best = m.BookEdge("涨", False, 0.58, 0.12, 400)
        said = bot.edge_alert_text("appear", "up", mk, [best], {"up": best, "down": None}, best, None)
        self.assertIn("吃单：按 $1000000 计，已扣手续费和盘口深度", said)
        self.assertIn("吃单再扣手续费（2%×min(p,1−p)）和按 $1000000 吃到的深度（每份，¢）；", bot.cmd_book(None).text)
        odds = m.CloseOdds("X", dt.date(2026, 12, 24), D("100"), "", "", D("100"), 0.01, "", 0.5, 0.8, 0.0, 0.2)
        fine = m.PredictBook("K", "some-market", "1", "t", ((D("0.45"), D("1000")),), ((D("0.47"), D("9000000")),), NOW - 5_000, 200)
        lines = m.book_lines(fine, "", odds, NOW, "", m.EdgeCosts(200, 1_000_000.0), 0.02)
        self.assertEqual(sum("（按 $1000000 吃单：含深度与手续费）" in x for x in lines), 1, lines)
        self.assertEqual(sum("，$1000000 约 2," in x for x in lines), 1, lines)
        self.assertRegex(bot.sim_group_room({}, mk, "up", 0.5, 2_500_000), "时这组仓位合计将亏 \\$1,250,000.00，超过组上限 \\$1000000（.* 已有 0 笔，SIM_GROUP_USD 调整）$")
        bot.updown_windows = {"x": types.SimpleNamespace(coin="BTC")}
        bot.apply_config(m.dataclasses.replace(bot.config, sim_markets=type(bot.config.sim_markets)({*bot.config.sim_markets, "updown"})))
        self.assertIn("，每张卡未结算窗口的持仓加挂单合计不超过 $1000000，", bot.sim_text())
        bot.updown_windows = {}
        # the day's stop as it trips
        bot.side_pnl = lambda: 0.0
        bot.live_check_kill({}, NOW)
        self.assertEqual(bot.live_killed(), "今日已结算亏损 −$1,000,000.00 达到 LIVE_MAX_DAILY_LOSS_USD $1000000")
        bot.apply_config(m.dataclasses.replace(big, live_max_order_usd=0.5))
        self.assertEqual(bot.live_fit_why({}, 0.5), "LIVE_MAX_ORDER_USD $0.5 不够一份")


class Over(Case):
    """1.155.51 (its walk-through): a market past its end takes its suggestion back for that reason."""

    async def test_an_ended_market_says_so(self):
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), m.Store(":memory:"), types.SimpleNamespace(now_ms=lambda: NOW, book={}, quotes={}), None)
        end = NOW + 10 * 60_000
        asks = ((D("0.47"), D("9000")),)
        book = lambda bids=((D("0.45"), D("1000")),), at=NOW: m.PredictBook("K", "some-ladder", "7", "t", bids, asks, at, 200)
        make = lambda settle, b: m.SimMarket("some-ladder#7", "BTC 2027前价格 ↓ $53k", "range", "K", 0.99, b, 0.10, "", ("Yes", "No"), settle, maker_alerts=True)
        for settle in ({"end": end}, {"deadline": end}, {"close_ms": end}):
            for maker_only in (False, True):
                state, t = {}, NOW
                mk = make(settle, book(at=end + 5 * 60_000))
                watch = lambda at: bot.edge_observe(state, "k", mk, bot.edge_costs(), 0.10, at, maker_only=maker_only)
                while not (state.get("k") or {}).get("alert"):
                    watch(t)
                    t += 30_000
                self.assertEqual(state["k"]["alert"]["kind"], "appear")
                step = bot.config.edge_alert_confirm * 1000
                for at in range(end, end + 3 * step + 1, step):
                    watch(at)
                alert = state["k"]["alert"]
                said = alert["text"].replace(m.B0, "").replace(m.B1, "").splitlines()
                self.assertEqual((alert["kind"], said[0], said[2]), ("gone", "⚪ 建议失效｜BTC 2027前价格 ↓ $53k", f"市场已经结束（{m.stamp(end, seconds=False)}），不再建议"), said)
                self.assertEqual(said[3], "⚠️ 如果按之前的提醒挂了单、还没成交，请撤掉", said)
                self.assertTrue(said[1].startswith("之前提醒：") and said[-1].startswith("https://predict.fun/") and len(said) == 5, said)
                if maker_only:  # (a maker's stream is worded again as it is sent)
                    with mock.patch.object(bot, "sim_markets", lambda now: [mk]):
                        again = bot.edge_maker_text({**alert, "market": mk.market}, end + 3 * step)
                    self.assertIn(f"市场已经结束（{m.stamp(end, seconds=False)}），不再建议", again)
        # not over: what is on that side now, and the reader's own order, as ever
        said = bot.edge_alert_text("gone", "up", make({"end": end}, book()), [], {"up": None, "down": None}, None, None, now_ms=end - 1)
        self.assertIn("现在这一边没有挂单可比，不到建议门槛 10.0¢，不再建议\n⚠️ 如果按之前的提醒挂了单，请检查是否撤单或改价", said)
        for settle, at in (({"end": end}, None), ({}, end), (None, end)):  # (no time known: never said to be over)
            self.assertIn("现在这一边没有挂单可比", bot.edge_alert_text("gone", "up", make(settle, book()), [], {"up": None, "down": None}, None, None, now_ms=at))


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
        # nothing left at all: over just the same
        class Alone:
            async def run(self):
                return 4
        with mock.patch.object(m, "LEAVE", lambda code: None), mock.patch.object(asyncio, "all_tasks", lambda: {asyncio.current_task()}):
            self.assertEqual(await m.run_out(Alone(), ended.append), 4)
        self.assertEqual(ended, [3, 4])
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
                    print("stopped")
                    return 5
                m.Bot.run = run
                m.LEAVE = os._exit
                raise SystemExit(m.main())
            """), encoding="utf-8")
            db = pathlib.Path(tmp) / "bot.sqlite3"
            env = {**os.environ, "TELEGRAM_BOT_TOKEN": "123456789:" + "a" * 35, "STATE_DB": str(db), "SYMBOLS": "UNITREEUSDT", "PYTHONDONTWRITEBYTECODE": "1"}
            for key in ("LIVE", "PREDICT_PRIVATE_KEY", "WEB_PORT", "PORT", "PREOPEN_15M", "RULE_TAKER", "PYTHONUNBUFFERED"):  # (...so its last words wait in a buffer)
                env.pop(key, None)
            began = time.monotonic()
            done = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True, timeout=60)
            took = time.monotonic() - began
            self.assertEqual((done.returncode, "stopped" in done.stdout), (5, True), done.stderr[-2_000:])
            self.assertLess(took, 20, "it waited for the request in the thread")
            self.assertEqual(sorted(p.name for p in pathlib.Path(tmp).glob("bot.sqlite3*")), ["bot.sqlite3"], "closed: no log left beside it")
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
            return {right:last.right,wide:innerWidth,left:b.scrollLeft,over:parseFloat(getComputedStyle(b).columnGap)+parseFloat(getComputedStyle(b,'::after').marginLeft)}}""")
        assert got["left"] > 0 and got["right"] <= got["wide"] - 12 and got["over"] >= 0, got
        # 24: a maker's reason that begins with 不挂单 says it once after 挂单：, any other as it is
        assert await page.evaluate("""['不挂单：盘口太薄','挂涨 55¢','先不挂单：等行情'].map(notRest)""") == ["不挂（盘口太薄）", "挂涨 55¢", "先不挂单：等行情"]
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
            plan(120000,60000);const night=[ms,freshAt-at];Date.now=()=>Date.UTC(2026,11,24,4);plan(120000,60000);const noon=ms;plan(5000);const again=[ms,freshAt-Date.now()];window.setTimeout=old;Date.now=real;return [night,noon,again]}""")
        assert got == [[32_500, 32_500], 120_000, [5_000, 5_000]], got
        # 7: a trade's cost, as its details say it: at the limit until its price is read; what was read, and what the limit had made of it
        got = await page.evaluate("""()=>{const base={id:"x|up|吃",market:"x",side:"up",label:"吃涨",opened:1,order:100,shares:98,price:.459183673,avg:.45,fills:[],live:{state:"done",events:[]}};
            const says=more=>{const d=detail({...base,...more});return [...d.querySelectorAll("dt")].filter(x=>x.textContent==="成本").map(x=>x.nextSibling.textContent)};
            return [says({cost_confirmed:false}),says({cost_confirmed:false,shares:0}),says({cost_confirmed:true,cost_read:{at:2,avg_was:.5,cost_was:50}}),
                    says({cost_confirmed:true,avg:.5,price:.510204082,cost_read:{at:2,avg_was:.5,cost_was:50}}),says({cost_confirmed:true})]}""")
        assert got == [["待对账：先按限价计，一两分钟内按 Predict 成交记录改成实际值"], [], ["按 Predict 成交记录：均价 45.0¢（限价 50.0¢），共 $45.00，原来按限价记 $50.00"],
                       ["按 Predict 成交记录：均价就是限价 50.0¢"], []], got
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
