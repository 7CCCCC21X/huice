"""1.155.50 (the walkthrough of 1.155.49, its items 1, 3, 4, 5 and 11): what the owner is told, and what a wrong word does.

- The pre-open mode's read of the account takes 2,000 pages of open orders (600 before: 12-18 stood at 506). From 80% of them the
  owner is told, twice a day at the most and whatever LIVE_NOTIFY says; past them the hold says why nothing new is placed and what
  to do. The fields of an order nobody reads (its signature …) are not kept: some 80,000 orders are held.
- The day's loss stop, the pre-open mode's own line and a card's — their stops and their lifts — are told in the private chat after
  /pause, with LIVE_NOTIFY off and with no chat subscribed, as a part that stands still already was.
- What Telegram does not take is kept, in the store, and sent once it answers again, each line with the time it was of: two tries a
  few seconds apart were all a notice had, and an outage of a minute lost it.
- /live off, /live stop, /live puase, /preopen stop, /rules off: answered that there is no such command and nothing was done, with the
  command that does it — not with the status, which read as done.
- A value of the rule taker's that does not read, or is out of its range, is refused at once with the setting's name — with it switched
  off too, where it was answered 设置没有变化 and saved.

Run: python tests/test_walk_notices.py
"""
import asyncio
import dataclasses
import inspect
import json
import logging
import pathlib
import sys
import tempfile
import time
import types
import unittest
from unittest import mock
from urllib.parse import parse_qsl, urlsplit

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P
import test_preopen as tp      # (its fakes: the controller, the API, a market)
import test_stall_watch as sw  # (Telegram, a bot signed in, the machine's clocks moved by hand)

ADMIN, GROUP = sw.ADMIN, sw.GROUP
MIN = 60
HEAD = "📨 这几条当时没能发出去（Telegram 没连上、在限流，或机器人正好在重启），现在补发"


def said(bot, since: int = 0) -> list[tuple[int, str]]:
    return bot.telegram.sent[since:]


def clock(bot, back_s: float = 0.0) -> str:
    """The Beijing time of the bot's clock, ``back_s`` seconds ago, as a kept notice shows it."""
    return m.stamp(int(bot.market.now_ms() - back_s * 1000))[-8:]


def settled(slug: str, ms: int, pnl: float) -> dict:
    """A pre-open pair of BTC 15-minute's settled on the Beijing day of ``ms`` with ``pnl``."""
    orders = {side: {"hash": f"0x{slug}{side}", "id": f"{slug}-{side}", "state": "final", "index_set": index_set, "filled": 20.0 if side == "up" else 0.0,
                     "body": {"data": {"order": {"hash": f"0x{slug}{side}", "tokenId": f"{slug}{side}", "side": 0, "makerAmount": str(L.to_wei(9.8)), "takerAmount": str(L.to_wei(20))}}}}
              for side, index_set in (("up", 2), ("down", 1))}
    return {"slug": slug, "key": "BTC-15M", "window": slug, "level": 0, "attempt": 0, "price": "0.49", "shares": "20", "phase": "closed", "accounted": True,
            "accounted_day": m.beijing_day(ms / 1000), "result": "down", "pnl": pnl, "start_ms": ms - 3_600_000, "cancel_ms": ms - 3_620_000,
            "expiry_ms": ms - 3_610_000, "market_id": "777", "name": slug, "orders": orders}


def subscribe(bot, chat: int = ADMIN, active: bool = True) -> str:
    sub_id = m.subscription_key(chat, 0)
    subs = bot.subscriptions()
    subs[sub_id] = {"chat": chat, "thread": 0, "active": active}
    bot.store.put("subscriptions", subs)
    return sub_id


async def told(bot, text: str, key: str = "") -> bool:
    ok = bot.live_notify(text, key=key)
    await bot.drain_deliveries()
    return ok


async def looks(bot, seconds: float) -> None:
    """``seconds`` later: one look of the watchdog."""
    sw.later(bot, seconds)
    bot.stall_watch(bot.market.now_ms())
    await bot.drain_deliveries()


class Case(unittest.IsolatedAsyncioTestCase):
    maxDiff = None

    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)


class AlwaysTold(Case):
    """Item 3: a stop is told whatever the alerts say."""

    async def test_the_days_stop(self):
        for name, env, sub in (("the notices off", {"LIVE_NOTIFY": "off"}, True), ("/pause", {"LIVE_NOTIFY": "on"}, False), ("no chat subscribed", {"LIVE_NOTIFY": "on"}, None)):
            with self.subTest(name):
                bot = await sw.ready(LIVE_MAX_DAILY_LOSS_USD="100", PREOPEN_15M="on", PREOPEN_DB=":memory:", **env)
                if sub is not None:
                    subscribe(bot, active=sub)
                    subscribe(bot, GROUP)
                bot.preopen = P.Controller(bot)
                bot.preopen.ledger.save(settled("s1", bot.market.now_ms(), -105.0))
                bot.live_check_kill(bot.sim_trades(), bot.market.now_ms())
                await bot.drain_deliveries()
                self.assertEqual([(chat, text[:2]) for chat, text in said(bot)], [(ADMIN, "🛑 ")], "the private chat, never the group")
                self.assertIn("今日已结算亏损 −$105.00", said(bot)[0][1])
                self.assertIn("今天不再开新仓，已请求撤掉挂单", said(bot)[0][1])
                bot.preopen.ledger.close()

    async def test_the_pre_open_modes_own_line_and_a_cards(self):
        """Their stop and their lift, after /pause and with the notices off."""
        bot = await sw.ready(LIVE_MAX_DAILY_LOSS_USD="1000", PREOPEN_15M="on", PREOPEN_DB=":memory:", PREOPEN_MAX_DAILY_LOSS_USD="100", PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
        subscribe(bot, active=False)
        ctl = bot.preopen = P.Controller(bot)
        ctl.notify = lambda text, key="": bot.live_notify(text, key=key)
        ctl.ledger.save(settled("s1", bot.market.now_ms(), -60.0))
        ctl.check_card_stops(bot.market.now_ms())
        await bot.drain_deliveries()
        self.assertEqual([chat for chat, _ in said(bot)], [ADMIN])
        self.assertRegex(said(bot)[0][1], "^🛑 .*BTC.*今天")
        ctl.ledger.save(settled("s2", bot.market.now_ms(), -50.0))
        ctl.check_loss_stop(bot.market.now_ms())
        await bot.drain_deliveries()
        self.assertRegex(said(bot)[1][1], "^🛑 .*预挂")
        bot.apply_config(dataclasses.replace(bot.config, preopen_max_daily_loss_usd=0.0))
        ctl.check_loss_stop(bot.market.now_ms())
        await bot.drain_deliveries()
        self.assertEqual(len(said(bot)), 3)
        self.assertRegex(said(bot)[2][1], "^▶️ .*预挂")
        ctl.ledger.close()

    async def test_what_stays_an_ordinary_notice(self):
        """/pause and LIVE_NOTIFY=off still silence the orders and fills."""
        for env, sub in (({"LIVE_NOTIFY": "on"}, False), ({"LIVE_NOTIFY": "off"}, True)):
            bot = await sw.ready(**env)
            subscribe(bot, active=sub)
            for text, key in (("✅ 成交", ""), ("⚠️ x", "unknown"), ("⚠️ y", "preopen:error:扫描")):
                self.assertFalse(await told(bot, text, key), key)
            self.assertEqual(said(bot), [])
            self.assertTrue(await told(bot, "🛑 停机", "kill"))
            self.assertTrue(await told(bot, "🛑 卡", "preopen:card:stop:BTC-15M:1"))
            self.assertTrue(await told(bot, "▶️ 线", "preopen:loss:lift:1"))
            self.assertTrue(await told(bot, "⚠️ 今天的盈亏读不到", "preopen:unread"))
            self.assertEqual([chat for chat, _ in said(bot)], [ADMIN] * 4)


class Kept(Case):
    """Item 4: what Telegram did not take is sent once it answers again."""

    async def test_an_outage_caught_up(self):
        bot = await sw.ready(LIVE_NOTIFY="on")
        sub_id = subscribe(bot)
        bot.telegram.down = True
        await told(bot, "📤 挂单 1")
        await told(bot, "✅ 成交 1")
        first = clock(bot)
        sw.later(bot, 20)
        await told(bot, "🛑 停机", "kill")
        second = clock(bot)
        self.assertEqual(said(bot), [])
        self.assertEqual([(r["text"], r["must"]) for r in bot.live_notes_kept[sub_id]["rows"]], [("📤 挂单 1", False), ("✅ 成交 1", False), ("🛑 停机", True)])
        bot.telegram.down = False
        await looks(bot, 10)
        self.assertEqual(said(bot), [(ADMIN, f"{HEAD}。前面是当时的北京时间：\n\n{first}　📤 挂单 1\n\n{first}　✅ 成交 1\n\n{second}　🛑 停机")])
        self.assertEqual((bot.live_notes_kept, bot.store.get(bot.LIVE_NOTES_KEPT)), ({}, None))
        await looks(bot, 60)
        self.assertEqual(len(said(bot)), 1, "once")

    async def test_a_restart_has_them(self):
        """The outage and a deploy: the next run sends them, the file its only link to this one."""
        with tempfile.TemporaryDirectory() as folder:
            path = str(pathlib.Path(folder) / "bot.sqlite3")
            bot = await sw.ready(LIVE_NOTIFY="off")
            store = m.Store(path)
            one = L.LiveBot(bot.config, store, bot.market, None)
            one.telegram = sw.Chat()
            one.telegram.down = True
            await told(one, "🛑 停机", "kill")
            await told(one, "⚠️ 预挂异常停止", "preopen:crash")
            at = clock(one)
            self.assertTrue(store.flush(5))
            store.close()
            sw.later(bot, 90)
            store = m.Store(path)
            two = L.LiveBot(bot.config, store, bot.market, None)
            two.telegram = sw.Chat()
            two.stall_watch(two.market.now_ms())
            await two.drain_deliveries()
            self.assertEqual(said(two), [(ADMIN, f"{HEAD}。前面是当时的北京时间：\n\n{at}　🛑 停机\n\n{at}　⚠️ 预挂异常停止")])
            store.flush(5)
            store.close()
            store = m.Store(path)
            self.assertIsNone(store.get(two.LIVE_NOTES_KEPT), "and not a third time")
            # a record written by hand, or by a later version: what does not read is left out, the rest sent
            good = {"chat": ADMIN, "thread": 0, "dropped": 0, "rows": [{"at": two.market.now_ms(), "text": "x", "must": True, "key": ""}]}
            store.put(two.LIVE_NOTES_KEPT, {"a": good, "b": {"chat": "?"}, "c": [], "d": {**good, "rows": [{"at": 1}]}, "e": None})
            self.assertEqual(L.LiveBot(bot.config, store, bot.market, None).live_notes_kept, {"a": good})
            store.put(two.LIVE_NOTES_KEPT, [1])
            self.assertEqual(L.LiveBot(bot.config, store, bot.market, None).live_notes_kept, {})
            store.close()

    async def test_the_pace_of_the_tries(self):
        """30 s after a failed one, then twice as long, up to five minutes; at once when Telegram answers again."""
        bot = await sw.ready(LIVE_NOTIFY="off")
        bot.telegram.down = True
        await told(bot, "🛑 停机", "kill")
        self.assertEqual(bot.telegram.tried, bot.LIVE_NOTE_TRIES)
        tries, asked, tell = [], [], bot.tell

        async def counted(chat, thread, text, **kwargs):
            asked.append(text)
            return await tell(chat, thread, text, **kwargs)
        bot.tell = counted
        for turn in range(1, 61):  # half an hour of it (the standstills' own notices beside it)
            asked.clear()
            await looks(bot, 30)
            if count := sum(text.startswith(HEAD) for text in asked):
                self.assertEqual(count, 1)
                tries.append(turn * 30)
        self.assertEqual(tries[:4], [30, 60, 120, 240])
        self.assertTrue(all(b - a in {240, 300, 330} for a, b in zip(tries[3:], tries[4:])), tries)
        bot.telegram.down = False
        ours = lambda: [text for _, text in said(bot) if text.startswith(HEAD)]
        await looks(bot, 1)
        self.assertEqual(ours(), [], "not due yet")
        bot.telegram_back()
        await bot.drain_deliveries()
        self.assertEqual(len(ours()), 1)
        # the next outage: from the shortest wait again
        bot.telegram.down = True
        await told(bot, "⚠️ 预挂异常停止", "preopen:crash")
        tries.clear()
        for turn in range(1, 9):
            asked.clear()
            await looks(bot, 30)
            tries += [turn * 30] * sum(text.startswith(HEAD) for text in asked)
        self.assertEqual(tries, [30, 60, 120, 240])

    async def test_the_poll_says_when_telegram_answers_again(self):
        """Bot.updates_loop: after requests that failed, the first that answers — and none before a failure."""
        bot = await sw.ready()
        answers = [[], m.RemoteError("HTTP 502"), m.RemoteError("timeout"), [], [], m.RemoteError("HTTP 502"), "?", []]
        back, seen = [], []

        async def call(method, body, timeout=0):
            answer = answers.pop(0)
            seen.append(answer)
            if not answers:
                bot.stopping.set()
            if isinstance(answer, Exception):
                raise answer
            return answer
        bot.telegram.call = call
        bot.telegram_back = lambda: back.append(len(seen))

        async def wait(seconds):
            return None
        bot.wait = wait
        await asyncio.wait_for(bot.updates_loop(), 10)
        self.assertEqual(back, [4, 8])
        self.assertIsNone(m.Bot.telegram_back(bot), "on paper: nothing")

    async def test_the_older_lines_give_way(self):
        bot = await sw.ready(LIVE_NOTIFY="on")
        sub_id = subscribe(bot)
        bot.telegram.down = True
        await told(bot, "🛑 停机", "kill")
        for n in range(70):
            await told(bot, f"✅ 成交 {n}")
        kept = bot.live_notes_kept[sub_id]
        self.assertEqual((len(kept["rows"]), kept["dropped"]), (60, 11))
        self.assertEqual([r["text"] for r in kept["rows"]], ["🛑 停机"] + [f"✅ 成交 {n}" for n in range(11, 70)], "the stop stays")
        bot.telegram.down = False
        await looks(bot, 30)
        self.assertTrue(said(bot)[0][1].startswith(HEAD + "（另有 11 条较早的没有保留）。前面是当时的北京时间：\n\n"), said(bot)[0][1][:80])
        self.assertEqual("".join(text for _, text in said(bot)).count("✅ 成交 "), 59)

    async def test_to_the_topic_it_was_for_with_what_was_left_out(self):
        """A chat's topic kept with its notices; the lines a full buffer had dropped before are among those said to be missing."""
        bot = await sw.ready(LIVE_NOTIFY="on")
        sub_id, sent = subscribe(bot, 777), []

        async def tell(chat, thread, text, **kwargs):
            sent.append((chat, thread, text))
            return True
        bot.tell = tell
        for sub, thread in (({"chat": 777, "thread": 7}, 7), ({"chat": 777}, 0), ({"chat": "777", "thread": None}, 0)):
            sent.clear()
            bot.live_note_keep(sub_id, sub, bot.market.now_ms(), ["✅ 成交 1"], False, dropped=3)
            bot.live_note_keep(sub_id, sub, bot.market.now_ms(), ["✅ 成交 2", ""], False, dropped=2)
            bot.live_notes_send(now=True)
            await bot.drain_deliveries()
            at = clock(bot)
            self.assertEqual(sent, [(777, thread, f"{HEAD}（另有 5 条较早的没有保留）。前面是当时的北京时间：\n\n{at}　✅ 成交 1\n\n{at}　✅ 成交 2")])
            self.assertEqual(bot.live_notes_kept, {})
        # no longer subscribed: the administrator's own chat, no topic of the other's
        sent.clear()
        subscribe(bot, 777, active=False)
        bot.live_note_keep(sub_id, {"chat": 777, "thread": 7}, bot.market.now_ms(), ["🛑 停机"], True)
        bot.live_notes_send(now=True)
        await bot.drain_deliveries()
        self.assertEqual([(chat, thread) for chat, thread, _ in sent], [(ADMIN, 0)])

    async def test_long_ones_in_several_messages(self):
        bot = await sw.ready(LIVE_NOTIFY="on")
        subscribe(bot)
        bot.telegram.down = True
        for n in range(4):
            await told(bot, f"{n}" * 1400)
        await told(bot, "9" * 5000)
        bot.telegram.down = False
        await looks(bot, 30)
        self.assertEqual([[c for c in "01239" if c * 1000 in text] for _, text in said(bot)], [["0", "1"], ["2", "3"], ["9"]], "whole notices, as many as fit")
        self.assertEqual(bot.live_notes_kept, {})

    async def test_telegram_going_again_in_the_middle(self):
        """The first message taken, the second refused: only the rest is sent again."""
        bot = await sw.ready(LIVE_NOTIFY="on")
        subscribe(bot)
        bot.telegram.down = True
        for n in range(4):
            await told(bot, f"{n}" * 1400)
        chat, send, sent = bot.telegram, bot.telegram.send, []

        async def once(*args, **kwargs):
            chat.down = len(sent) >= 1
            await send(*args, **kwargs)
            sent.append(args)
        chat.send = once
        await looks(bot, 30)
        self.assertEqual([len(said(bot)), [r["text"][0] for r in next(iter(bot.live_notes_kept.values()))["rows"]]], [1, ["2", "3"]])
        self.assertEqual([r["text"][0] for r in next(iter(bot.store.get(bot.LIVE_NOTES_KEPT).values()))["rows"]], ["2", "3"], "a restart now: not the first two again")
        chat.send, chat.down = send, False
        await looks(bot, 30)
        self.assertTrue("2222" in said(bot)[1][1] and "3333" in said(bot)[1][1] and "0000" not in said(bot)[1][1])

    async def test_yesterdays_with_their_date_and_older_not_at_all(self):
        bot = await sw.ready(LIVE_NOTIFY="off")
        bot.telegram.down = True
        await told(bot, "🛑 停机", "kill")
        stamp = m.stamp(bot.market.now_ms())
        sw.later(bot, 23 * 3600)
        await told(bot, "🛑 卡", "preopen:card:stop:BTC-15M:1")
        bot.telegram.down = False
        await looks(bot, 30)
        lines = said(bot)[0][1].split("\n\n")
        self.assertEqual(lines[1:], [f"{stamp}　🛑 停机", f"{clock(bot, 30)}　🛑 卡"], "of another day: its date too")
        bot.telegram.down = True
        await told(bot, "🛑 停机", "preopen:loss:stop:2")
        bot.telegram.down = False
        await looks(bot, 24 * 3600 + 1)
        self.assertEqual([text for _, text in said(bot, 1) if text.startswith(HEAD)], [], "a day old: no news any more")
        self.assertEqual(bot.live_notes_kept, {})

    async def test_after_pause_the_stops_alone(self):
        """Unsubscribed since: the orders' lines are not wanted; the stop goes to the administrator's own chat, whichever chat had failed."""
        bot = await sw.ready(LIVE_NOTIFY="on")
        other = 777
        subscribe(bot, other)
        bot.telegram.down = True
        await told(bot, "✅ 成交")
        await told(bot, "🛑 停机", "kill")
        subscribe(bot, other, active=False)
        bot.telegram.down = False
        await looks(bot, 30)
        self.assertEqual([(chat, "停机" in text, "成交" in text) for chat, text in said(bot)], [(ADMIN, True, False)])
        # the notices switched off meanwhile: likewise, to the chat they were for
        subscribe(bot, other)
        bot.telegram.down = True
        await told(bot, "✅ 成交")
        await told(bot, "🛑 停机", "preopen:loss:stop:1")
        bot.apply_config(dataclasses.replace(bot.config, live_notify=False))
        bot.telegram.down = False
        await looks(bot, 30)
        self.assertEqual([(chat, "停机" in text, "成交" in text) for chat, text in said(bot, 1)], [(other, True, False)])
        # nothing but order lines, and nobody to send them to: dropped, nothing sent
        bot.apply_config(dataclasses.replace(bot.config, live_notify=True))
        bot.telegram.down = True
        await told(bot, "✅ 成交")
        subscribe(bot, other, active=False)
        bot.telegram.down = False
        await looks(bot, 30)
        self.assertEqual((len(said(bot)), bot.live_notes_kept), (2, {}))

    async def test_those_said_again_by_themselves(self):
        """A standstill and the redeem's failures: their clocks given back, as before, and not kept as well — they would be told twice."""
        bot = await sw.ready(LIVE_NOTIFY="off")
        bot.telegram.down = True
        for key in ("stall", "redeem:gas", "redeem:fail", "redeem:fields", "redeem:out", "preopen:pages"):
            self.assertTrue(await told(bot, "⚠️ x", key))
            self.assertNotIn(key, bot.live_noted, key)
        self.assertEqual(bot.live_notes_kept, {})
        self.assertLessEqual(bot.LIVE_NOTE_AGAIN, bot.LIVE_NOTE_MUST)

    async def test_the_last_word_of_an_ordinary_one(self):
        """An error said every ten minutes through an outage: its last line, not each of them; two errors, both."""
        bot = await sw.ready(LIVE_NOTIFY="on")
        sub_id = subscribe(bot)
        bot.telegram.down = True
        for n in range(3):
            await told(bot, f"⚠️ 下单失败 {n}", "place:101")
            self.assertEqual(bot.telegram.tried, n + 1, "one try each: the three are a must-notice's")
            sw.later(bot, 3600)
        await told(bot, "⚠️ 别的", "place:102")
        self.assertEqual([r["text"] for r in bot.live_notes_kept[sub_id]["rows"]], ["⚠️ 下单失败 2", "⚠️ 别的"])

    async def test_cut_off_by_a_stop(self):
        """The process stops while a message waits for Telegram: what was on its way is kept for the next run, the lines behind it too."""
        bot = await sw.ready(LIVE_NOTIFY="on")
        sub_id = subscribe(bot)
        hold = asyncio.Event()

        async def never(*_, **__):
            await hold.wait()
        bot.telegram.send = never
        bot.live_notify("🛑 停机", key="kill")
        bot.live_notify("⚠️ 停摆", key="stall")
        bot.live_notify("⚠️ 下单失败", key="place:101")  # (an ordinary one with a key: its caller does not say it again)
        bot.live_notify("✅ 成交 1")
        await asyncio.sleep(0.01)
        bot.live_notify("✅ 成交 2")
        bot.stopping.set()
        tasks = [t for t in bot.deliveries.values() if not t.done()]
        self.assertEqual(len(tasks), 4)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual(sorted(r["text"] for r in bot.store.get(bot.LIVE_NOTES_KEPT)[sub_id]["rows"]), ["⚠️ 下单失败", "✅ 成交 1", "✅ 成交 2", "🛑 停机"])
        bot.live_notes_send(now=True)
        self.assertFalse(any(k.startswith("live:kept") for k in bot.deliveries), "nothing more is sent by a run that stops")
        # ...in the second of its tries, the first refused: kept once
        bot = await sw.ready(LIVE_NOTIFY="on")
        sub_id, tries = subscribe(bot), []

        async def refused_then_never(*_, **__):
            tries.append(1)
            if len(tries) == 1:
                raise m.RemoteError("Telegram: Bad Gateway")
            await hold.wait()
        bot.telegram.send = refused_then_never
        bot.live_notify("🛑 停机", key="kill")
        await asyncio.sleep(0.01)
        self.assertEqual(len(tries), 2)
        bot.stopping.set()
        (task,) = [t for t in bot.deliveries.values() if not t.done()]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.assertEqual([r["text"] for r in bot.store.get(bot.LIVE_NOTES_KEPT)[sub_id]["rows"]], ["🛑 停机"])

    async def test_a_stop_while_telegram_says_slow_down(self):
        """1.155.51: a chat cooling down for longer than the stop's grace (429): nothing waits for it — the stop finds no delivery left — and
        what has to be told is kept once, the lines too, for the next run to send."""
        bot = await sw.ready(LIVE_NOTIFY="on")
        sub_id, asked = subscribe(bot), []

        class Flooded(m.Telegram):
            async def call(self, method, payload=None, timeout=15):
                asked.append(payload["text"])
                raise m.RemoteError("HTTP 429: Too Many Requests: retry after 20", 20)
        bot.telegram = Flooded("1:x")
        bot.telegram.stopping = bot.stopping
        bot.live_notify("🛑 停机", key="kill")
        bot.live_notify("⚠️ 停摆", key="stall")
        bot.live_notify("✅ 成交 1")
        await asyncio.sleep(0.05)
        bot.live_notify("✅ 成交 2")
        self.assertEqual(len([t for t in bot.deliveries.values() if not t.done()]), 3)
        bot.stopping.set()
        done, waiting = await asyncio.wait(bot.deliveries.values(), timeout=1)
        self.assertEqual((len(waiting), len(asked)), (0, 1), "all given up at once, nothing asked of Telegram again")
        self.assertEqual(sorted(r["text"] for r in bot.store.get(bot.LIVE_NOTES_KEPT)[sub_id]["rows"]), ["✅ 成交 1", "✅ 成交 2", "🛑 停机"])

    async def test_a_long_slow_down(self):
        """1.155.51: a chat told to wait longer than LIVE_NOTE_WAIT_S. Its notices stood in this process's memory for as long, and arrived
        with nothing to say how old they were. In the store at once; sent later, each with the time it was of. A command's answer waits, as before."""
        for behind in (True, False):  # behind a command's answer that waits the cool-down out, or the first the chat refuses
            with self.subTest(behind=behind):
                bot = await sw.ready(LIVE_NOTIFY="on")
                sub_id, asked, sent = subscribe(bot), [], []

                class Flooded(m.Telegram):
                    async def call(self, method, payload=None, timeout=15):
                        asked.append(payload["text"])
                        if len(asked) == 1:
                            raise m.RemoteError("HTTP 429: Too Many Requests: retry after 2400", 2400)
                        sent.append(payload["text"])
                bot.telegram = Flooded("1:x")
                bot.telegram.stopping = bot.stopping
                answer = asyncio.create_task(bot.tell(ADMIN, 0, "the answer")) if behind else None
                await asyncio.sleep(0.02)
                bot.live_notify("🛑 停机", key="kill")
                bot.live_notify("⚠️ 停摆", key="stall")
                bot.live_notify("✅ 成交 1")
                first = clock(bot)
                await asyncio.sleep(0.05)
                self.assertEqual([k for k, t in bot.deliveries.items() if not t.done()], [])
                self.assertEqual(sorted(r["text"] for r in bot.store.get(bot.LIVE_NOTES_KEPT)[sub_id]["rows"]), ["✅ 成交 1", "🛑 停机"])
                self.assertNotIn("stall", bot.live_noted, "its caller says it again")
                sw.later(bot, 1200)
                bot.live_notify("✅ 成交 2")
                second = clock(bot)
                await asyncio.sleep(0.05)
                self.assertEqual((len(asked), sent), (1, []), "nothing more asked of Telegram")
                sw.later(bot, 1201)
                bot.live_notes_send(now=True)
                await bot.drain_deliveries()
                if behind:
                    self.assertTrue(await answer)
                    self.assertEqual(sent.pop(0), "the answer")
                (one,) = sent
                rows = {f"{first}　🛑 停机", f"{first}　✅ 成交 1", f"{second}　✅ 成交 2"}
                self.assertEqual((one.split("\n\n")[0], set(one.split("\n\n")[1:])), (f"{HEAD}。前面是当时的北京时间：", rows))
                self.assertIsNone(bot.store.get(bot.LIVE_NOTES_KEPT))

    async def test_what_comes_while_the_process_stops(self):
        """1.155.51: an order answered, a loss booked in a stop's last seconds: the lines, which nobody sent though they were said to be given,
        and the loss lines' stops are kept for the next run; what its caller tells again then is not given."""
        bot = await sw.ready(LIVE_NOTIFY="on")
        sub_id = subscribe(bot)
        bot.stopping.set()
        for text, key in (("✅ 成交", ""), ("🛑 停机", "kill"), ("🛑 预挂停机", "preopen:loss:stop:1"), ("🛑 BTC 停", "preopen:card:BTC-5M:1")):
            self.assertTrue(bot.live_notify(text, key=key), text)
        for key in ("stall", "redeem:gas", "unlisted", "predict:protocol", "preopen:taken-off", "preopen:reconcile", "preopen:crash", "place:101"):
            self.assertFalse(bot.live_notify("⚠️ x", key=key), key)
        self.assertEqual((bot.deliveries, bot.live_note_buffer, bot.live_noted), ({}, {}, {}))
        kept = bot.store.get(bot.LIVE_NOTES_KEPT)[sub_id]["rows"]
        self.assertEqual([(r["text"], r["must"], r["key"]) for r in kept],
                         [("✅ 成交", False, ""), ("🛑 停机", True, "kill"), ("🛑 预挂停机", True, "preopen:loss:stop:1"), ("🛑 BTC 停", True, "preopen:card:BTC-5M:1")])
        self.assertEqual({r["at"] for r in kept}, {bot.market.now_ms()})
        # nobody to tell: as before
        bot = await sw.ready(LIVE_NOTIFY="off")
        bot.stopping.set()
        self.assertFalse(bot.live_notify("✅ 成交"))
        self.assertTrue(bot.live_notify("🛑 停机", key="kill"), "the administrator's chat")
        self.assertEqual([r["text"] for r in bot.live_notes_kept[f"{ADMIN}:0"]["rows"]], ["🛑 停机"])

    async def test_what_came_while_a_message_waited(self):
        """One batch a chat at a time: the lines behind a message go in the next one — at once, that one refused or taken; past the
        buffer's size the oldest are counted. What was taken is not kept."""
        bot = await sw.ready(LIVE_NOTIFY="on")
        sub_id, tries, sent = subscribe(bot), [], []
        bot.LIVE_NOTE_BUFFER = 3

        async def send(chat, thread, text, *_, **__):
            go = asyncio.Event()
            tries.append(go)
            await go.wait()
            if refuse:
                raise m.RemoteError("Telegram: Bad Gateway")
            sent.append(text)
        bot.telegram.send = send
        refuse = True
        bot.live_notify("✅ 1")
        await asyncio.sleep(0.01)
        bot.live_notify("✅ 2")
        tries[0].set()
        await asyncio.sleep(0.01)
        self.assertEqual(([r["text"] for r in bot.live_notes_kept[sub_id]["rows"]], len(tries)), (["✅ 1"], 2), "the first kept, the second on its way")
        refuse = False
        for n in range(3, 8):
            bot.live_notify(f"✅ {n}")
        tries[1].set()
        await asyncio.sleep(0.01)
        tries[2].set()
        await bot.drain_deliveries()
        self.assertEqual(sent, ["✅ 2", "（另有 2 条较早的真实交易通知未单独发送）\n\n✅ 5\n\n✅ 6\n\n✅ 7"])
        self.assertEqual([r["text"] for r in bot.live_notes_kept[sub_id]["rows"]], ["✅ 1"], "what Telegram took is not kept")

    async def test_a_subscription_without_a_private_chat(self):
        """A group's, or a record with no chat in it: none of the real account's lines; the stops go to the administrator."""
        bot = await sw.ready(LIVE_NOTIFY="on")
        for n, chat in enumerate((0, None, -100123)):
            bot.store.put("subscriptions", {"x": {"chat": chat, "thread": 0, "active": True}})
            self.assertFalse(await told(bot, "✅ 成交"), chat)
            self.assertTrue(await told(bot, f"🛑 停机 {n}", f"preopen:loss:stop:{n}"), chat)
        self.assertEqual(said(bot), [(ADMIN, f"🛑 停机 {n}") for n in range(3)])


class Words(Case):
    """Item 5: a word a trading command does not know; item 3's answers of /pause."""

    async def ask(self, bot, text: str):
        command, *args = text.split()
        answer = bot.handlers[command](m.Request(command, args, ADMIN, 0, ADMIN))
        if inspect.isawaitable(answer):
            answer = await answer
        return answer.text if isinstance(answer, m.Reply) else answer

    async def test_live(self):
        bot = await sw.ready()
        bot.live_notify = lambda *a, **k: self.fail("nothing is told")
        card = await self.ask(bot, "/live")
        for word in ("off", "stop", "puase", "关闭", "resme", "xyz"):
            answer = await self.ask(bot, f"/live {word}")
            self.assertTrue(answer.startswith(f"❌ 没有“/live {word}”这个命令，什么都没做。\n停止下单：/live pause（恢复：/live resume）\n撤掉全部挂单：/live cancel all\n"), answer)
            self.assertEqual((bot.live_paused(), bot.config.live_mode), ("", "on"))
        self.assertTrue((await self.ask(bot, "/live " + "x" * 500)).startswith("❌ 没有“/live " + "x" * 19 + "…”这个命令，什么都没做。\n"))
        for word in ("status", "状态"):
            self.assertEqual((await self.ask(bot, f"/live {word}"))[:40], card[:40])
        self.assertTrue(card.startswith("💵") or "真实交易" in card, card[:60])
        self.assertIn("没有订单号为 al 的真实挂单", await self.ask(bot, "/live cancel al"))

    async def test_a_resume_says_the_pre_opens_pause_went_with_it(self):
        """1.155.55 (the fifth walk): /live resume lifts /preopen pause as well (1.154.85) — the page's question names it, the command's
        answer said nothing, and the pairs were back on the book. Said with what still holds the mode back, each reason once."""
        head, went = "▶️ 真实交易已恢复：满足条件的建议会重新下单", "；开盘前预挂的手动暂停也一起解除了"
        env = dict(PREOPEN_15M="on", PREOPEN_DB=":memory:", LIVE_MAX_DAILY_LOSS_USD="1000")

        async def mode(**more):
            bot = await sw.ready(**{**env, **more})
            bot.preopen = P.Controller(bot)
            self.addCleanup(bot.preopen.ledger.close)
            return bot, bot.preopen
        bot, ctl = await mode()
        self.assertEqual(await self.ask(bot, "/live resume"), head + "。", "no pause of the mode's stood: nothing of it")
        for first in ("/preopen pause", "/live cancel all"):  # (both pause it)
            await self.ask(bot, first)
            self.assertTrue(ctl.manual_pause, first)
            self.assertEqual(await self.ask(bot, "/live resume"), head + went + "，会重新挂单。", first)
            self.assertEqual((ctl.manual_pause, ctl.ledger.pause(), ctl.withdrawing()), (False, False, ""))
            self.assertEqual(await self.ask(bot, "/live resume"), head + "。", "told once")
        # the model trader's own pause alone, beside a mode that goes on: not this
        await self.ask(bot, "/live pause")
        self.assertEqual(await self.ask(bot, "/live resume"), head + "。")
        # a pause the file did not take back: resumed in this run, and the warning beside it
        await self.ask(bot, "/preopen pause")
        with mock.patch.object(ctl.ledger, "pause", side_effect=OSError("disk full")):
            said_now = await self.ask(bot, "/live resume")
        self.assertTrue(said_now.startswith(head + went + "，会重新挂单。\n⚠️ 预挂的恢复没写进数据库（"), said_now)
        self.assertFalse(ctl.manual_pause)
        # the mode's own loss line holds it still: both, the reason once
        bot, ctl = await mode(PREOPEN_MAX_DAILY_LOSS_USD="100")
        ctl.ledger.save(settled("s1", bot.market.now_ms(), -105.0))
        await self.ask(bot, "/preopen pause")
        said_now, why = await self.ask(bot, "/live resume"), ctl.loss_stop()
        self.assertTrue(why)
        self.assertEqual(said_now, head + went + "；开盘前预挂模式仍不挂单：" + why + "。")
        # the day's stop of all three lifted with it: the mode quotes again, and both are said
        bot, ctl = await mode(LIVE_MAX_DAILY_LOSS_USD="100")
        ctl.ledger.save(settled("s1", bot.market.now_ms(), -105.0))
        bot.live_check_kill(bot.sim_trades(), bot.market.now_ms())
        await self.ask(bot, "/preopen pause")
        said_now = await self.ask(bot, "/live resume")
        still = ctl.withdrawing()  # (its own look at the same cap: not lifted by the command, and said by its line)
        self.assertEqual(still, "已达到今日真实亏损上限")
        self.assertEqual(said_now, head + went + "；同时解除了今日亏损停机：今日已结算 −$105.00，再亏到 −$205.00 会再次停机。开盘前预挂模式仍不挂单：" + still + "。")
        # ...lifted earlier today, paused since: no other line says why the mode stays off, so this one does
        await self.ask(bot, "/preopen pause")
        self.assertEqual(await self.ask(bot, "/live resume"), head + went + "，但仍不挂单：" + still + "。")
        # LIVE=pause: no new orders — said too
        bot, ctl = await mode()
        await self.ask(bot, "/preopen pause")
        bot.apply_config(dataclasses.replace(bot.config, live_mode="pause"))
        self.assertEqual(await self.ask(bot, "/live resume"), head + went + "，但仍不挂单：真实交易未开启。")
        # a mode whose loop has ended (it starts again by itself): lifted, nothing promised
        bot, ctl = await mode()
        await self.ask(bot, "/preopen pause")
        ctl.alive = False
        self.assertEqual(await self.ask(bot, "/live resume"), head + went + "。")

    async def test_the_words_named_do_what_they_say(self):
        """Every command the answer names is one."""
        bot = await sw.ready()
        for word in ("check", "test", "orders", "positions", "fills", "redeem", "approve check", "release", "log", "cancel all", "mode x"):
            answer = await self.ask(bot, f"/live {word}")
            self.assertNotIn("这个命令，什么都没做", str(answer), word)
        await bot.drain_deliveries()

    async def test_the_weekend(self):
        """/preopen weekend: alone it says what is in force and how to change it (it was refused as no command — and named as one right under)."""
        bot = await sw.ready()
        how = ("\n改：/preopen weekend on（照挂）｜/preopen weekend btc（只挂 BTC 的卡）｜/preopen weekend off（不挂）"
               "\n只挂几张卡：/preopen weekend cards btc,btc5（all = 跟平时一样，none = 一张都不挂）")
        saved = dict(bot.store.get("control:env") or {})
        for text in ("/preopen weekend", "/preopen weekend cards", "/preopen weekend 卡"):
            answer = await self.ask(bot, text)
            self.assertTrue(answer.startswith("现在：周末") and answer.endswith(how), answer)
        self.assertEqual(await self.ask(bot, "/preopen weekend abc"), "❌ 没有“/preopen weekend abc”这个命令，什么都没做。" + how)
        self.assertEqual(dict(bot.store.get("control:env") or {}), saved, "nothing was changed")
        self.assertIn("周末不挂", await self.ask(bot, "/preopen weekend off"))
        self.assertTrue((await self.ask(bot, "/preopen weekend")).startswith("现在：周末不挂："))
        self.assertIn("周末只挂 BTC", await self.ask(bot, "/preopen weekend btc"))
        self.assertTrue((await self.ask(bot, "/preopen weekend")).startswith("现在：周末只挂 BTC："))

    async def test_the_words_named_for_preopen(self):
        """Every word the answer names for /preopen is one."""
        ctl, api, _ = tp.controller()
        kept: list = []

        async def later(req, text):
            kept.append(text)
        bot = await sw.ready()
        bot.preopen, bot.reply = ctl, later
        try:
            words = (await self.ask(bot, "/preopen xyz")).rsplit("其他：/preopen ", 1)[1].split("｜")
            self.assertEqual(words, ["check", "probe", "weekend", "测速", "排队"])
            for word in (*words, "pause", "resume"):
                self.assertNotIn("这个命令，什么都没做", str(await self.ask(bot, f"/preopen {word}")), word)
            await self.ask(bot, "/preopen 测速 停")
        finally:
            for task in asyncio.all_tasks():
                if task is not asyncio.current_task() and task.get_name() in {"preopen-probe", "preopen-speed"}:
                    task.cancel()
            bot.preopen = None
            ctl.ledger.close()

    async def test_preopen_and_rules(self):
        ctl, api, _ = tp.controller()
        bot = types.SimpleNamespace(preopen=ctl, preopen_share_line=lambda: "", reply=None, preopen_ready=L.LiveBot.preopen_ready)
        bot.preopen_said = lambda: L.LiveBot.preopen_said(bot)  # (1.155.55)
        for word in ("stop", "关掉", "paus"):
            answer = await L.LiveBot.cmd_preopen(bot, m.Request("/preopen", [word], 1, 0, 42))
            self.assertTrue(answer.startswith(f"❌ 没有“/preopen {word}”这个命令，什么都没做。\n停止挂单并撤掉挂着的：/preopen pause（恢复：/preopen resume）\n"), answer)
        self.assertFalse(ctl.manual_pause)
        plain = await L.LiveBot.cmd_preopen(bot, m.Request("/preopen", [], 1, 0, 42))
        for word in ("status", "状态"):
            self.assertEqual(await L.LiveBot.cmd_preopen(bot, m.Request("/preopen", [word], 1, 0, 42)), plain, word)
        ctl.ledger.close()
        bot = types.SimpleNamespace(rules=types.SimpleNamespace(status=lambda: "规则吃单：关"))
        self.assertEqual(L.LiveBot.cmd_rules(bot, m.Request("/rules", [], 1, 0, 42)), "规则吃单：关")
        self.assertEqual(L.LiveBot.cmd_rules(bot, None), "规则吃单：关")
        self.assertEqual(L.LiveBot.cmd_rules(bot, m.Request("/rules", ["off"], 1, 0, 42)),
                         "❌ 没有“/rules off”这个命令，什么都没做。\n/rules 只看状态；开关、价格和份数在控制台“规则吃单”一组里改。\n停止下单：/live pause")

    async def test_pause_says_what_goes_on(self):
        bot = await sw.ready()
        subscribe(bot)
        note = "\n这只是不再发提醒，机器人照常下单、撤单。要停止下单，发 /live pause。\n到止损线停下、哪一部分停住不动这类大事，仍会私聊管理员。"
        self.assertEqual(await self.ask(bot, "/pause"), "⏸ 当前订阅已暂停；/resume 可以恢复。" + note)
        self.assertEqual((bot.live_paused(), bot.config.live_mode), ("", "on"), "the orders go on")
        self.assertEqual(await self.ask(bot, "/pause"), "ℹ️ 当前订阅已经是暂停状态；/resume 可以恢复。" + note)
        await self.ask(bot, "/live pause")
        for start in ("✅ 当前订阅已恢复。\n", "ℹ️ 当前订阅本来就在运行中，无需恢复。\n"):
            answer = await self.ask(bot, "/resume")
            self.assertTrue(answer.startswith(start) and answer.endswith("\n真实交易还暂停着：要恢复下单，发 /live resume。"), answer)
        self.assertTrue(bot.live_paused())
        await self.ask(bot, "/live resume")
        self.assertNotIn("/live", (await self.ask(bot, "/resume")).splitlines()[-1])
        self.assertEqual(await self.ask(bot, "/unsubscribe"), "✅ 已取消当前私聊/话题的订阅。" + note)
        # nothing real is traded: nothing is said of it
        bot = await sw.ready(LIVE="off")
        subscribe(bot)
        self.assertEqual(await self.ask(bot, "/pause"), "⏸ 当前订阅已暂停；/resume 可以恢复。")

    def test_the_menu_and_the_switchs_text(self):
        self.assertEqual({c.name: c.description for c in m.COMMANDS}["pause"], "暂停当前订阅的提醒（不影响下单；停止下单是 /live pause）")
        text = {key: hint for key, _, hint in m.CONTROL_KEYS}["LIVE_NOTIFY"]
        for part in ("到止损线停下和解除", "没 gas", "停住不动", "Telegram 连不上、在限流，或机器人正好在重启时没发出去的先存着，能发了再补发"):
            self.assertIn(part, text)


class RuleValues(Case):
    """Item 11."""
    WRONG = (("RULE_MAX_DAY_USD", "abc", "RULE_MAX_DAY_USD 要填数字，现在是“abc”"),
             ("RULE_MAX_DAY_USD", "-5", "RULE_MAX_DAY_USD 是 0～1000000（每天最多花多少美元，0 = 不限），现在是 -5"),
             ("RULE_MAX_DAY_USD", "nan", "RULE_MAX_DAY_USD 是 0～1000000（每天最多花多少美元，0 = 不限），现在是 nan"),
             ("RULE_MAX_DAY_USD", "2000000", "RULE_MAX_DAY_USD 是 0～1000000（每天最多花多少美元，0 = 不限），现在是 2000000"),
             ("RULE_GOLD_SHARES", "1.5", "RULE_GOLD_SHARES 要填整数，现在是“1.5”"),
             ("RULE_OIL_SHARES", "0", "RULE_OIL_SHARES 是每场最多买 1～100000 份，现在是 0"),
             ("RULE_GOLD", "maybe", "RULE_GOLD 只能是 on 或 off，现在是“maybe”"),
             ("RULE_LEAD_MINUTES", "x", "RULE_LEAD_MINUTES 要填整数，现在是“x”"))

    async def test_refused_at_once_with_the_settings_name(self):
        for mode in ("off", "on"):
            bot = await sw.ready(RULE_TAKER=mode)
            for key, value, why in self.WRONG:
                with self.subTest(mode=mode, key=key, value=value):
                    self.assertEqual(bot.control_set({key: value}), {"ok": False, "message": m.control_named(why)})
            first = next(iter(m.RULE_SETTING_KEYS.values()))
            self.assertEqual(bot.control_set({first: "96"})["message"], m.control_named(f"{first} 是 0（不做这条规则）或 1～95（¢，最高买价），现在是 96"))
            live = next(iter(m.RULE_LIVE_KEYS.values()))
            self.assertEqual(bot.control_set({live: "98"})["message"], m.control_named(f"{live} 是 0（盘中不做）或 1～97（¢，开场后的最高买价），现在是 98"))
            self.assertEqual(bot.store.get("control:env") or {}, {}, "none of them saved")
            answer = bot.control_set({"RULE_GOLD_SHARES": "70"})
            self.assertTrue(answer["ok"] and "RULE_GOLD_SHARES=70（原 50）" in answer["message"], answer)

    async def test_what_the_environment_has_wrong_blocks_nothing(self):
        """RULE_GOLD_SHARES wrong on Railway with the rule taker off: another setting of it saves as before."""
        bot = await sw.ready(RULE_TAKER="off", RULE_GOLD_SHARES="abc")
        self.assertTrue(bot.control_set({"RULE_OIL_SHARES": "60"})["ok"])
        self.assertTrue(bot.control_set({"SIM_SHARES": "120"})["ok"])
        self.assertFalse(bot.control_set({"RULE_TAKER": "on"})["ok"], "switched on: it is read")

    def test_the_ends_of_each_range(self):
        """The first and the last value a box takes, and those just past them; an empty box is 0 where there is no 0 of its own; a long word cut."""
        E = {"RULE_TAKER": "on"}
        read = lambda **more: m.RuleSettings.from_env({**E, **more})

        def refused(**more) -> bool:
            try:
                read(**more)
            except ValueError:
                return True
            return False
        shares = {name: (1, 100_000) for _, name in m.RULE_MARKET_KEYS.values()}
        for ends in ({name: (1, 97) for name in m.RULE_LIVE_KEYS.values()}, {name: (1, 95) for name in m.RULE_SETTING_KEYS.values()}, shares):
            for name, (low, high) in ends.items():
                with self.subTest(name=name):
                    self.assertEqual([refused(**{name: str(v)}) for v in (-1, 0, low, high, high + 1)], [True, name in shares, False, False, True])
        self.assertEqual([refused(RULE_MAX_DAY_USD=v) for v in ("0", "1000000", "1000000.5")], [False, False, True])
        self.assertEqual([refused(RULE_LEAD_MINUTES=v) for v in ("-1", "0", "1440", "1441")], [True, False, False, True])
        self.assertEqual((read(RULE_MAX_DAY_USD="").max_day_usd, dict(read(**{name: "" for name in m.RULE_LIVE_KEYS.values()}).live)), (0.0, dict.fromkeys(m.RULE_LIVE_KEYS, 0)))
        for name, kind in (("RULE_GOLD_SHARES", "要填整数"), ("RULE_GOLD", "只能是 on 或 off")):
            with self.assertRaises(ValueError) as caught:
                read(**{name: "x" * 31})
            self.assertEqual(str(caught.exception), f"{name} {kind}，现在是“{'x' * 29}…”")

    def test_the_shares_shared_default(self):
        with self.assertRaisesRegex(ValueError, "^RULE_SHARES 要填整数，现在是“abc”$"):
            m.RuleSettings.from_env({"RULE_TAKER": "on", "RULE_SHARES": "abc"})
        self.assertEqual(m.RuleSettings.from_env({"RULE_TAKER": "on", "RULE_SHARES": "70"}).shares, (("gold", 70), ("oil", 70)))


class Listed:
    """Predict's list of open orders as the client pages it: ``n`` orders, ``gives`` a page at the most."""
    ORDERS_PAGES_MAX, ORDERS_UNREAD, blocked_until, predict_orders_complete = 10, (), 0.0, True
    paged, orders, rows = L.PredictApi.paged, L.PredictApi.orders, staticmethod(L.PredictApi.rows)

    def __init__(self, n: int, page: int = 100, gives: int = 150):
        self.ORDERS_PAGE, self.gives, self.asked = page, gives, 0
        self.list = [{"id": f"o{i}", "status": "OPEN", "amount": str(10 * L.WEI), "amountFilled": "0", "marketId": str(i // 2),
                      "order": {"hash": f"0x{i:064x}", "salt": "1" * 77, "maker": "0x" + "1" * 40, "signer": "0x" + "1" * 40, "taker": "0x" + "0" * 40,
                                "tokenId": f"77{i}", "makerAmount": str(49 * L.WEI // 10), "takerAmount": str(10 * L.WEI), "expiration": "1", "nonce": "0",
                                "feeRateBps": "200", "side": 0, "signatureType": 0, "signature": "0x" + "ab" * 65}} for i in range(n)]

    async def authed(self, method, path, *args, **kwargs):
        q = dict(parse_qsl(urlsplit(path).query))
        size, start = min(int(q["first"]), self.gives), int(q.get("after") or 0)
        self.asked += 1
        return json.loads(json.dumps({"success": True, "data": self.list[start:start + size], "cursor": str(start + size) if start + size < len(self.list) else None}))


class Pages(Case):
    """Item 1: more open orders than one read of the account takes."""

    async def reading(self, client):
        ctl, _, clock_ = tp.controller()
        ctl.snapshot_lane = ctl.snapshot_client = lambda: client
        notes: list[tuple[str, str]] = []
        ctl.notify = lambda text, key="": notes.append((key, text))
        try:
            await ctl.account()
            error = ""
        except m.RemoteError as why:
            error = str(why)
        return ctl, notes, error

    async def test_the_real_clients_limit(self):
        ctl, _, _ = tp.controller(LIVE_ORDERS_PAGE="100")
        fresh = P.Controller(ctl.owner)
        self.assertEqual((fresh.api.ORDERS_PAGES_MAX, fresh.api.ORDERS_PAGE), (2000, 100), "200,000 orders at a hundred a page")
        self.assertEqual(L.PredictApi.ORDERS_PAGES_MAX, 20, "the model trader's own reads as they were")
        self.assertEqual(L.PredictApi.ORDERS_UNREAD, ())
        fresh.ledger.close(); ctl.ledger.close()

    async def test_told_ahead_of_it(self):
        ctl, notes, error = await self.reading(Listed(690))
        self.assertEqual((error, notes, ctl.pages_near, ctl.account_pages, len(ctl.account_rows)), ("", [], 0, 7, 690))
        self.assertNotIn("快到一次能读完的", ctl.status())
        ctl.ledger.close()
        ctl, notes, error = await self.reading(Listed(800))  # eight pages of ten: from there on
        self.assertEqual((ctl.account_pages, ctl.pages_near, len(notes)), (8, 10, 1))
        ctl.ledger.close()
        ctl, notes, error = await self.reading(Listed(1000))
        self.assertEqual((error, ctl.pages_near, len(ctl.account_rows), ctl.hold()), ("", 10, 1000, ""), "read whole, orders placed as ever")
        self.assertEqual(notes, [("preopen:pages", "⚠️ 开盘前预挂：账户挂单已有 1,000 张、10 页，快到一次能读完的 10 页了。超过以后读不完账户，就不再挂新单（挂着的照样到点撤）。"
                                                   "现在就能做的：把 Railway 的 LIVE_ORDERS_PAGE 从 100 改成 150，或者少开几张卡、少几档")])
        self.assertIn("（10 页挂单，每页 100 张，⚠️ 快到一次能读完的 10 页，超过就不能挂新单）", ctl.status())
        # fewer again: the line goes
        ctl.snapshot_lane = ctl.snapshot_client = lambda: Listed(300)
        await ctl.account()
        self.assertEqual((ctl.pages_near, len(notes)), (0, 1))
        self.assertNotIn("快到一次能读完的", ctl.status())
        ctl.ledger.close()

    async def test_the_new_protocols_list_too(self):
        """Its open orders are a list of their own (GET /v2/orders), read whole or not at all as the legacy one is."""
        for v1, v2, near in ((690, 1000, "新协议的"), (1000, 10, ""), (1000, 1000, "新协议的"), (690, 690, None)):
            client, other = Listed(v1), Listed(v2)

            async def predict_orders(status, client=client, other=other):
                rows, client.predict_orders_complete = await other.paged("/v2/orders", {"status": status})
                client.paged_stats = {**client.paged_stats, **other.paged_stats}
                return [{**r["order"], **{k: r[k] for k in ("id", "status", "amount", "amountFilled")}, "hash": "0xf" + r["order"]["hash"][3:], "side": "BID"} for r in rows]
            client.predict_orders = predict_orders
            ctl, _, _ = tp.controller()
            ctl.snapshot_lane = ctl.snapshot_client = lambda c=client: c
            ctl.v2_reads = lambda: True
            notes: list[str] = []
            ctl.notify = lambda text, key="": notes.append(text)
            await ctl.account()
            self.assertEqual(ctl.pages_near, 0 if near is None else 10, (v1, v2))
            self.assertEqual([n.partition("挂单已有")[0] for n in notes], [] if near is None else ["⚠️ 开盘前预挂：账户"] * (v1 >= 800) + [f"⚠️ 开盘前预挂：账户{near}"] * (near != ""))
            ctl.ledger.close()

    async def test_past_it(self):
        ctl, notes, error = await self.reading(Listed(1001))
        self.assertEqual(error, "挂单太多，一次读不完，先不挂新单：读了 1,000 张、10 页（最多 10 页）还没到底。把 Railway 的 LIVE_ORDERS_PAGE 从 100 改成 150，或者少开几张卡、少几档")
        self.assertEqual((ctl.account_at, ctl.hold()), (0, f"账户快照上次读取失败（{error}），正在重读"))
        self.assertLessEqual(len(error), 120, "the standstill's notice quotes 120 characters")
        ctl.ledger.close()

    async def test_the_remedy_is_one_that_helps(self):
        """No larger page to have: at 150, or Predict giving fewer than asked — fewer orders are what is left."""
        for client in (Listed(1600, page=150), Listed(600, page=100, gives=50)):
            ctl, notes, error = await self.reading(client)
            self.assertTrue(error.endswith("还没到底。少开几张卡、少几档"), error)
            ctl.ledger.close()

    async def test_the_new_protocols_list(self):
        client = Listed(10)

        async def listed(status):
            client.paged_stats = {**client.paged_stats, "/v2/orders": (10, 100)}
            client.predict_orders_complete = False
            return [{}] * 1000
        client.predict_orders = listed
        ctl, _, _ = tp.controller()
        ctl.snapshot_lane = ctl.snapshot_client = lambda: client
        ctl.v2_reads = lambda: True
        with self.assertRaisesRegex(m.RemoteError, "^新协议的挂单太多，一次读不完，先不挂新单：读了 1,000 张、10 页（最多 10 页）还没到底。"):
            await ctl.account()
        ctl.ledger.close()

    async def test_told_twice_a_day_whatever_the_alerts_say(self):
        bot = await sw.ready(LIVE_NOTIFY="off")
        for hours, count in ((0, 1), (1, 1), (10.9, 1), (0.2, 2)):
            sw.later(bot, hours * 3600)
            await told(bot, "⚠️ 开盘前预挂：账户挂单已有 …", "preopen:pages")
            self.assertEqual([chat for chat, _ in said(bot)], [ADMIN] * count, hours)

    async def test_the_fields_nobody_reads_are_not_kept(self):
        client = Listed(3)
        client.ORDERS_UNREAD = P.Controller(tp.controller()[0].owner).api.ORDERS_UNREAD
        rows = await client.orders("OPEN")
        self.assertEqual([sorted(r["order"]) for r in rows], [["expiration", "hash", "makerAmount", "side", "takerAmount", "tokenId"]] * 3)
        self.assertEqual([(r["id"], r["order"]["hash"], r["amount"], r["marketId"]) for r in rows], [(r["id"], r["order"]["hash"], r["amount"], r["marketId"]) for r in client.list])
        self.assertIn("signature", client.list[0]["order"])
        client.ORDERS_UNREAD = ()
        self.assertEqual(await client.orders("OPEN"), client.list, "whole where nothing is named")
        for odd in ({"id": "1"}, {"id": "1", "order": None}, {"id": "1", "order": "x"}, {}):
            self.assertEqual(L.row_without(odd, ("signature",)), odd)


class Overspent(Case):
    """(the second walkthrough) The balance is read once a snapshot — minutes, with thousands of orders open — and the fills learned
    since are taken off it: past what it read, 可用USDT -30.25U and 超过余额 $-30 were said."""

    async def test_never_below_zero_in_words(self):
        ctl, api, _ = tp.controller()
        ctl.balance, ctl.balance_wall = 602.37, time.time() * 1000 - 5_000
        ctl.spent_log.append((time.time() * 1000, 500.0))
        self.assertEqual(ctl.budget_problem(pair_usd=128.0), "可用USDT 102.37U 不够一场双边（128U）")
        c = P.candidate(tp.market(), tp.NOW, ctl.owner.config, ctl.settings)
        self.assertEqual(ctl.room_problem(c, 180.0), "这一场挂单合计会到 $180，超过余额 $102")
        ctl.spent_log.append((time.time() * 1000, 132.62))
        self.assertAlmostEqual(ctl.usable_balance(), -30.25)
        self.assertEqual(ctl.budget_problem(pair_usd=128.0), "可用USDT 0.00U（上次读到 602.37U，之后的成交又用掉 632.62U，读到新余额再挂） 不够一场双边（128U）")
        self.assertEqual(ctl.room_problem(c, 180.0), "这一场挂单合计会到 $180，超过余额 $0（上次读到 $602，之后的成交又用掉 $633，读到新余额再挂）")
        # ...and at the send, the fills learned while the requests waited their turn
        ctl.balance, ctl.balance_wall = 10_000.0, time.time() * 1000 - 5_000
        ctl.spent_log.clear()

        async def spent_meanwhile():
            ctl.spent_log.append((time.time() * 1000, 10_020.0))
        api.before = spent_meanwhile
        self.assertEqual(await ctl.place_pair({**c, "market": tp.market(), "read_ms": tp.NOW}), "")
        self.assertEqual(api.sent, [])
        self.assertIn("可用USDT 0.00U（上次读到 10000.00U，之后的成交又用掉 10020.00U，读到新余额再挂） 不够一场双边（", ctl.error)
        await tp.PreopenTests.finish(None, ctl)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__]))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("WALK_NOTICES_OK")
