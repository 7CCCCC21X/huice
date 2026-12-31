#!/usr/bin/env python3
"""1.155.47 (the read-only audit's P2-008): a slow Telegram command holds back none of the others.

The updates were acted on one after another, each wholly over before the next was looked at: a /live pause sent while /samples was made,
or while /live positions waited for a Predict that does not answer, took effect up to a minute and a half later. Now each is a task of
its own, begun in the order they were sent:
- what changes the trading takes effect at once, whatever runs, and the owner's last word stays the last one;
- the reports are made one at a time, in the order asked for, and nobody waits for them;
- a command past its limit is cut off and answered as before; a stop finishes what is under way, and leaves the reports whose turn had
  not come to the next process, as it does the updates it did not reach.

Run: python tests/test_command_lanes.py
"""
import asyncio
import contextlib
import json
import logging
import pathlib
import sys
import tempfile
import time
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L

# test_trading's fakes (make_bot, FakeApi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
ADMIN = 4242
m.LOG.setLevel(logging.CRITICAL)


class Chat:
    """Telegram: the updates of ``say`` are what the next getUpdates brings; ``sent``: (seconds since the first poll, text or file name)."""
    def __init__(self):
        self.updates, self.sent, self.seq, self.began, self.more, self.offsets = [], [], 0, time.monotonic(), asyncio.Event(), []

    def say(self, *texts, user=ADMIN, **extra):
        for text in texts:
            self.seq += 1
            self.updates.append({"update_id": self.seq, "message": {"text": text, "chat": {"id": user}, "from": {"id": user}, "date": time.time(), **extra}})
        self.more.set()

    async def call(self, method, payload=None, timeout=15):
        if method != "getUpdates":
            return {}
        self.offsets.append(payload["offset"])
        self.updates = [u for u in self.updates if u["update_id"] >= payload["offset"]]
        if not self.updates:
            self.more.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.more.wait(), 0.05)
        return list(self.updates)

    def note(self, what):
        self.sent.append((time.monotonic() - self.began, what))

    async def send(self, chat, thread, text, reply_markup=None, parse_mode=None):
        self.note(text)

    async def send_document(self, chat, thread, document):
        self.note(document.filename)

    def texts(self):
        return [text for _, text in self.sent]


async def until(true, seconds=5.0):
    """Wait until ``true()``; how long it took."""
    began = time.monotonic()
    while not true():
        assert time.monotonic() - began < seconds, "not within the time"
        await asyncio.sleep(0.005)
    return time.monotonic() - began


class Lanes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.store = m.Store(str(pathlib.Path(self.dir.name) / "bot.db"))
        self.loops: list[asyncio.Task] = []
        self.bot = await self.new_bot(self.store)

    async def asyncTearDown(self):
        self.bot.stopping.set()
        for loop in self.loops:
            loop.cancel()
        await asyncio.gather(*self.loops, return_exceptions=True)
        self.store.close()

    async def new_bot(self, store):
        made = T["make_bot"](ADMIN_USER_ID=str(ADMIN), PREOPEN_15M="off", RULE_TAKER="off")
        bot = L.LiveBot(made.config, store, made.market, Chat())
        bot.live.api, bot.live.chain = made.live.api, made.live.chain
        bot.live.api.markets.setdefault("101", T["market_json"]("101"))
        bot.sim_markets = lambda now: []
        bot.telegram_ok = True
        await bot.live_prepare()
        assert bot.live.ready, bot.live.not_ready_why
        self.addCleanup(L.orders_shut, "")
        return bot

    def begin(self, bot=None):
        loop = asyncio.create_task((bot or self.bot).commands_loop())
        self.loops.append(loop)
        return loop

    def slow_samples(self, bot=None):
        """/samples made for as long as the event returned is not set: (begun, go on)."""
        begun, go = asyncio.Event(), asyncio.Event()

        async def samples_file():
            begun.set()
            await go.wait()
            return b"a,b\n1,2\n", 1, 1, 1
        (bot or self.bot).samples_file = samples_file
        return begun, go

    # --- what changes the trading ----------------------------------------------------------------------------------------------
    async def test_a_pause_is_in_force_at_once_while_a_report_is_made(self):
        bot, (begun, go) = self.bot, self.slow_samples()
        self.begin()
        bot.telegram.say("/samples")
        await asyncio.wait_for(begun.wait(), 2)
        self.assertEqual(bot.live_paused(), "")
        bot.telegram.say("/live pause 要停")
        took = await until(lambda: bot.live_paused())
        self.assertLess(took, 1.0, "the pause waits for no report")
        self.assertEqual(bot.live_paused(), "要停")
        await until(lambda: bot.telegram.sent)
        self.assertTrue(bot.telegram.texts()[0].startswith("⏸ 真实交易已暂停（要停）"), bot.telegram.texts())
        go.set()
        await until(lambda: len(bot.telegram.sent) == 2)
        self.assertTrue(bot.telegram.texts()[1].startswith("model-samples-"), "the report comes all the same, after it")

    async def test_a_pause_waits_a_second_at_the_most_for_a_command_that_hangs(self):
        """Not a report: a read of Predict that gets no answer — the next command waits COMMAND_HOLD_S for it, not its minute and a half."""
        bot, hung = self.bot, asyncio.Event()

        async def positions():
            hung.set()
            await asyncio.sleep(3600)
        bot.live.api.positions = positions
        self.begin()
        bot.telegram.say("/live positions", "/live pause")
        await asyncio.wait_for(hung.wait(), 2)
        took = await until(lambda: bot.live_paused())
        self.assertLess(took, m.Bot.COMMAND_HOLD_S + 0.6)
        self.assertLess(m.Bot.COMMAND_HOLD_S, 2.0, "the audit's own mark: in force within two seconds")

    async def test_the_last_word_stands_whatever_waits(self):
        """A resume, then a pause, in one batch or two, and the other way round: what a command changes it changes as it begins, and they begin in order."""
        bot = self.bot
        self.begin()
        for words, paused in ((("/live pause", "/live resume"), False), (("/live resume", "/live pause"), True), (("/live pause", "/live resume", "/live pause", "/live resume"), False)):
            bot.telegram.say(*words)
            before = len(bot.telegram.sent)
            await until(lambda: len(bot.telegram.sent) == before + len(words))
            self.assertEqual(bool(bot.live_paused()), paused, words)
            self.assertEqual([t[0] for t in bot.telegram.texts()[before:]], ["⏸" if w.endswith("pause") else "▶" for w in words], "quick ones answered in their order")
            self.assertFalse(any("以后发的为准" in t for t in bot.telegram.texts()[before:]))

    async def test_an_overtaken_answer_says_which_command_stands(self):
        """The resume's answer waits for something (its write): the pause sent meanwhile is in force and answered first, and the resume's
        answer, coming last, does not read as the last word."""
        bot, go = self.bot, asyncio.Event()

        async def kept(preopen, unsaved):
            await go.wait()
            return unsaved
        bot.preopen_pause_kept = kept
        self.begin()
        bot.telegram.say("/live resume", "/live pause")
        await until(lambda: bot.live_paused())
        await until(lambda: len(bot.telegram.sent) == 1)
        self.assertTrue(bot.telegram.texts()[0].startswith("⏸"))
        go.set()
        await until(lambda: len(bot.telegram.sent) == 2)
        said = bot.telegram.texts()[1]
        self.assertTrue(said.startswith("▶️ 真实交易已恢复"), said)
        self.assertTrue(said.endswith("（这条做完之前你又发了 /live pause，那条已经在执行：以后发的为准）"), said)
        self.assertTrue(bot.live_paused())
        self.assertEqual([(e["action"], "以后发的" in e["message"]) for e in self.store.get("control:log")], [("/live pause", False), ("/live resume", False)])

    async def test_a_command_that_changes_nothing_overtakes_nothing(self):
        """...and one that only asked, answered meanwhile, puts no doubt on it."""
        bot, go = self.bot, asyncio.Event()

        async def kept(preopen, unsaved):
            await go.wait()
            return unsaved
        bot.preopen_pause_kept = kept
        self.begin()
        bot.telegram.say("/live resume", "/id", "/live")
        await until(lambda: len(bot.telegram.sent) == 2)
        go.set()
        await until(lambda: len(bot.telegram.sent) == 3)
        said = bot.telegram.texts()[2]
        self.assertTrue(said.startswith("▶️ 真实交易已恢复") and "以后发的" not in said, said)

    # --- the reports -----------------------------------------------------------------------------------------------------------
    async def test_reports_are_made_one_at_a_time_in_their_order(self):
        bot, order, now = self.bot, [], []

        def report(name):
            async def made(req):
                now.append(name)
                assert len(now) == 1, f"two at once: {now}"
                order.append(name)
                await asyncio.sleep(0.05)
                now.remove(name)
                return name
            return made
        self.assertEqual(sorted(bot.COMMAND_REPORTS), ["/calib", "/export", "/journal", "/markout", "/samples", "/summary", "/tally"])
        for name in bot.COMMAND_REPORTS:
            self.assertIn(name, bot.handlers)
            bot.handlers[name] = report(name)
        asked = ["/samples", "/calib", "/journal", "/samples", "/export", "/tally", "/markout", "/summary"]
        self.begin()
        bot.telegram.say(*asked[:5])
        await until(lambda: order)
        bot.telegram.say(*asked[5:], "/id")
        await until(lambda: len(bot.telegram.sent) == len(asked) + 1)
        self.assertEqual(order, asked)
        self.assertEqual([t for t in bot.telegram.texts() if t.startswith("/")], asked)
        self.assertLess(next(i for i, t in enumerate(bot.telegram.texts()) if not t.startswith("/")), len(asked), "…and a command among them is not kept waiting")
        self.assertEqual(self.store.get(bot.REPORTS_DUE), [])

    async def test_a_reports_wait_is_no_part_of_its_time(self):
        """The limit is a report's own (COMMAND_TIMEOUT_S): three of 0.2 s each pass a limit of 0.4 s; one that hangs is cut off and said so, and the next is made."""
        bot, hang = self.bot, []

        async def report(req):
            await asyncio.sleep(3600 if hang else 0.2)
            return req.command
        for name in ("/samples", "/calib", "/journal"):
            bot.handlers[name] = report
        bot.COMMAND_TIMEOUT_S = 0.4
        self.begin()
        bot.telegram.say("/samples", "/calib", "/journal")
        await until(lambda: len(bot.telegram.sent) == 3)
        self.assertEqual(bot.telegram.texts(), ["/samples", "/calib", "/journal"])
        hang.append(1)
        bot.telegram.say("/samples 强制")
        await asyncio.sleep(0.1)
        hang.clear()
        bot.telegram.say("/calib")
        await until(lambda: len(bot.telegram.sent) == 5)
        self.assertEqual(bot.telegram.texts()[3:], ["⌛ /samples 强制 处理超过 0.4 秒，已中止（可能只做了一部分）。请稍后重发。", "/calib"])

    async def test_only_the_administrators_reports_wait_their_turn(self):
        """Anyone can write to the bot: another's /samples is ignored as ever, and takes no place in the line (nor in the database)."""
        bot, (begun, go) = self.bot, self.slow_samples()
        self.begin()
        bot.telegram.say("/samples")
        await asyncio.wait_for(begun.wait(), 2)
        bot.telegram.say(*["/samples"] * 5, user=99)
        bot.telegram.say("/samples@SomeOtherBot", "hello", "/samples_x")
        bot.username = "thisbot"
        await until(lambda: self.store.get("telegram_offset") == 10)
        self.assertEqual(bot.reports_due, [])
        self.assertEqual(self.store.get(bot.REPORTS_DUE), [])
        for update in ({"update_id": 1}, {"message": None}, {"message": {"from": {"id": ADMIN}}}, {"message": {"from": {"id": ADMIN}, "text": "/samples"}}, {"callback_query": {"id": "1"}}):
            bot.command_report(update)  # (none of them raises)
        go.set()

    # --- the stop --------------------------------------------------------------------------------------------------------------
    async def test_a_stop_finishes_what_is_under_way_and_leaves_the_rest_to_the_next_process(self):
        bot, (begun, go) = self.bot, self.slow_samples()
        loop = self.begin()
        bot.telegram.say("/samples")
        await asyncio.wait_for(begun.wait(), 2)
        bot.telegram.say("/journal 甲", "/calib 文字")
        await until(lambda: self.store.get("telegram_offset") == 4)
        self.assertEqual([u["message"]["text"] for u in self.store.get(bot.REPORTS_DUE)], ["/journal 甲", "/calib 文字"], "kept as they come: a stop may come before the next is begun")
        bot.stopping.set()
        await asyncio.sleep(0.2)
        self.assertFalse(loop.done(), "the one under way is waited for")
        go.set()
        await asyncio.wait_for(loop, 2)
        self.assertEqual([t[:14] for t in bot.telegram.texts()], ["model-samples-"])
        self.assertEqual([u["message"]["text"] for u in self.store.get(bot.REPORTS_DUE)], ["/journal 甲", "/calib 文字"])
        self.assertEqual(self.store.get("telegram_offset"), 4)
        # the next process: those two, once each, in their order — nothing asked of Telegram again
        self.store.close()
        self.store = m.Store(self.store.path)
        again = await self.new_bot(self.store)
        self.bot, made = again, []

        async def report(req):
            made.append(" ".join([req.command, *req.args]))
            assert again.REPORTS_DUE and [u["message"]["text"] for u in self.store.get(again.REPORTS_DUE)] == ["/journal 甲", "/calib 文字"][len(made):], "off the list before it is begun"
            return "好"
        again.handlers["/journal"] = again.handlers["/calib"] = report
        self.begin(again)
        await until(lambda: len(again.telegram.sent) == 2)
        self.assertEqual(made, ["/journal 甲", "/calib 文字"])
        self.assertEqual(self.store.get(again.REPORTS_DUE), [])
        await until(lambda: again.telegram.offsets)
        self.assertEqual(again.telegram.offsets[0], 4)

    async def test_a_report_is_on_its_list_with_the_write_that_acknowledges_it(self):
        """One transaction for the two: a process killed at any moment neither loses it nor makes it twice."""
        bot, (begun, go), write, seen = self.bot, self.slow_samples(), self.store._write, []

        def noted(rows):
            if "telegram_offset" in (kept := dict(rows)):
                due = kept.get(bot.REPORTS_DUE)
                seen.append((int(kept["telegram_offset"]), None if due is None else [u["update_id"] for u in json.loads(due)]))
            write(rows)
        self.store._write = noted
        self.begin()
        bot.telegram.say("/samples")
        await asyncio.wait_for(begun.wait(), 2)
        bot.telegram.say("/journal", "/calib 文字", "/id")
        await until(lambda: len(seen) == 4)
        self.assertEqual(seen, [(2, [1]), (3, [2]), (4, [2, 3]), (5, None)])
        go.set()

    async def test_the_loop_cut_off_takes_its_commands_with_it(self):
        """run()'s grace over: the loop is cancelled, and every command with it (none runs on into the closing of the pools)."""
        bot, ended = self.bot, []

        def hangs(name):
            async def handler(req):
                try:
                    await asyncio.sleep(3600)
                finally:
                    ended.append(name)
            return handler
        bot.handlers["/market"], bot.handlers["/samples"] = hangs("/market"), hangs("/samples")
        loop = self.begin()
        bot.telegram.say("/samples", "/market x", "/market y")
        await until(lambda: len(getattr(bot, "commands_out", ())) == 3)
        await asyncio.sleep(0.05)
        loop.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await loop
        self.assertEqual(sorted(ended), ["/market", "/market", "/samples"])
        self.assertEqual(bot.commands_out, set())
        self.assertEqual(self.store.get("telegram_offset"), 4, "none of them is run again")
        self.assertEqual(self.store.get(bot.REPORTS_DUE), [])

    async def test_a_list_that_does_not_read_holds_nothing(self):
        for wrong in (None, "x", {"a": 1}, [None, 3, {"update_id": 1}, {"message": {"text": 5}}]):
            self.store.put(self.bot.REPORTS_DUE, wrong)
            loop = self.begin()
            before = len(self.bot.telegram.sent)
            self.bot.telegram.say("/id", "/calib 文字")
            await until(lambda: len(self.bot.telegram.sent) == before + 2)  # (the report asked for now too)
            self.assertEqual(self.store.get(self.bot.REPORTS_DUE), [])
            self.bot.stopping.set()
            await asyncio.wait_for(loop, 2)
            self.bot.stopping.clear()

    async def test_the_mode_switched_off_while_a_pause_of_it_is_answered(self):
        """/preopen off sent behind /preopen pause (or the control page): the mode is gone by the time the pause has withdrawn what rested.
        Said so in either answer (1.155.55; until then the one with a count went on with the status of the mode that is gone: "已暂停")."""
        bot, line = self.bot, ""

        class Mode:
            manual_pause = False
            ledger = types.SimpleNamespace(pause=lambda value=None: bool(value))

            async def withdraw_all(self, why):
                bot.preopen = None
                return line

            def status(self):
                return "开盘前预挂：已暂停"
        try:
            for line, says in (("", "开盘前预挂模式已关闭"), ("预挂单已撤 2 张", "预挂单已撤 2 张\n开盘前预挂模式已关闭")):
                bot.preopen = Mode()
                self.assertEqual(await bot.cmd_preopen(m.Request("/preopen", ["pause"], ADMIN, 0, ADMIN)), says)
        finally:
            bot.preopen = None

    # --- one that fails ----------------------------------------------------------------------------------------------------------
    async def test_one_that_raises_ends_nothing(self):
        bot, process = self.bot, self.bot.process_update

        async def raises(update):
            if update["message"]["text"] in ("/bad", "/samples"):
                raise RuntimeError("no")
            await process(update)
        bot.process_update = raises
        loop = self.begin()
        bot.telegram.say("/bad", "/samples", "/live pause")
        await until(lambda: bot.live_paused())
        await until(lambda: len(bot.telegram.sent) == 1)
        self.assertFalse(loop.done())
        self.assertEqual(self.store.get("telegram_offset"), 4)

    async def test_a_report_that_raises_leaves_the_ones_after_it(self):
        bot, process, begun, go = self.bot, self.bot.process_update, asyncio.Event(), asyncio.Event()

        async def raises(update):
            if update["message"]["text"] == "/samples":
                begun.set()
                await go.wait()
                raise RuntimeError("no")
            await process(update)
        bot.process_update = raises
        self.begin()
        bot.telegram.say("/samples")
        await asyncio.wait_for(begun.wait(), 2)
        bot.telegram.say("/calib 文字", "/id")
        await until(lambda: len(bot.telegram.sent) == 1)
        go.set()
        await until(lambda: len(bot.telegram.sent) == 2)
        self.assertEqual(self.store.get(bot.REPORTS_DUE), [])

    async def test_the_real_samples_file_is_made_in_its_lane(self):
        """Not a stand-in: /samples with samples in the database, and /journal, /summary, /markout, /calib without any — each answered."""
        self.store.put_many([(f"wsample:x-{i}:1", {"k": "x"}) for i in range(3)])
        self.begin()
        self.bot.telegram.say("/samples", "/journal", "/summary", "/markout", "/calib 文字")
        await until(lambda: len(self.bot.telegram.sent) >= 5, 20)
        self.assertFalse(any("命令执行失败" in t for t in self.bot.telegram.texts()), self.bot.telegram.texts())


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    if result.wasSuccessful():
        print("COMMAND_LANES_OK")
    sys.exit(not result.wasSuccessful())
