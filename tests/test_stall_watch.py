"""1.155.43 (the full review of 1.155.42, P2-011): a part of the bot that stands still while the process goes on is told.

The sign-in failing for hours, the real orders never read back, the trader's step or one of its cards failing at every turn, the
pre-open mode's records not written, its account or its listings not read: the log and /diag alone said so — and the notice of a
pre-open mode that ended by itself went with LIVE_NOTIFY=off. Now the watchdog looks twice a minute (LiveBot.stall_watch):
- a part out of order for its time (STALL_AFTER_S: one to five minutes) is told in the private chat whatever LIVE_NOTIFY says — the
  administrator's own when no chat is subscribed, never a group's;
- each kind once an hour at the most, the same failing cards once in six hours; everything due at one look in one message;
- once more when it goes on again — when something good was seen of it, not when its controller was only replaced; said again at the
  next look when no chat took it; and what stands still again after that is told within the hour, a quarter of an hour on;
- the pre-open mode's own end each time it had been said to run again, with how many there were within the hour;
- nothing while nothing needs the part: real trading paused, off or stopped for the day with no real order out.

Each part here fails as it does when Predict, the disk or the code does; the clocks are moved by hand.

Run: python tests/test_stall_watch.py
"""
import asyncio
import contextlib
import dataclasses
import logging
import pathlib
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P
import test_preopen as tp  # (its fakes: the controller, the API, a market)

# test_trading's fakes (FakeApi, make_bot, step, hsi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, step, hsi, NOW, PA = (T[k] for k in ("make_bot", "step", "hsi", "NOW", "PA"))
MIN, HOUR = 60, 3600
ADMIN, GROUP = 4242, -100200
JOB = "模拟交易"
MARKS = ("⚠️", "✅", "⏳")

# --- the machine's clocks: the real ones, moved on by hand (``gone`` seconds) --------------------------------------------------------
gone = [0.0]
_mono, _wall = time.monotonic, time.time
time.monotonic = lambda: _mono() + gone[0]
time.time = lambda: _wall() + gone[0]


class Chat:
    """Telegram: (chat, text) of each message that arrived; ``down``: every send is refused."""
    def __init__(self): self.sent, self.down, self.tried = [], False, 0

    async def send(self, chat, thread, text, reply_markup=None, parse_mode=None):
        self.tried += 1
        if self.down:
            raise m.RemoteError("Telegram: Bad Gateway")
        self.sent.append((chat, text))


async def ready(**env):
    """The real trader signed in, one 恒生 card on, the notices' switch off, no chat subscribed: the administrator's own is left."""
    env = {"SIM_WAYS": "maker", "LIVE_NOTIFY": "off", "ADMIN_USER_ID": str(ADMIN), **env}
    bot = make_bot(**env)
    bot.live_market_filter = False
    bot.telegram = Chat()
    await bot.live_prepare()
    return bot


def later(bot, seconds: float) -> int:
    """``seconds`` go by, on every clock."""
    gone[0] += seconds
    bot.market.now += int(seconds * 1000)
    if (mode := bot.preopen) is not None and hasattr(mode, "clock"):
        mode.clock.ms = bot.market.now
    return bot.market.now


async def job(bot, at: int, *markets) -> None:
    """The trader's job as its loop runs it (Bot.reference_loop): how the run ended kept in reference_state."""
    state = bot.reference_state.setdefault(JOB, {"ok_at": 0.0, "error": "", "error_at": 0.0, "ms": 0, "runs": 0, "running_since": 0.0, "status": ""})
    try:
        if await step(bot, at, *markets) is not False:
            bot.note_refresh(state, m.Refreshed("ok"))
    except Exception as error:
        bot.note_refresh(state, m.Refreshed("failed", m.clean_error(error) or type(error).__name__))


def card(at: int, fair: float = 0.70, bids=(("0.55", "300"),)):
    return hsi(fair, list(bids), [("0.58", "400")], at)


async def look(bot) -> list[str]:
    """One look of the watchdog: what of it reached the chat (the trader's own notices left out: 📤, ⛔ …)."""
    before = len(bot.telegram.sent)
    bot.stall_watch(bot.market.now_ms())
    await bot.drain_deliveries()
    return [text for _, text in bot.telegram.sent[before:] if text.startswith(MARKS)]


async def over(bot, minutes: float, run=None, every: float = 30.0) -> list[tuple[float, str]]:
    """``minutes`` go by, a look each ``every`` seconds after ``run(at)`` (the parts' own work then): (minutes in, what was told)."""
    said = []
    for turn in range(1, int(minutes * 60 / every) + 1):
        at = later(bot, every)
        if run is not None:
            await run(at)
        said += [(turn * every / 60, text) for text in await look(bot)]
    return said


async def refused(*_, **__):
    raise m.RemoteError("HTTP 401: Unauthorized")


class Watch(unittest.IsolatedAsyncioTestCase):
    maxDiff = None

    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)  # (its "took 30 s" of a clock moved by hand)

    async def trading(self, fair: float = 0.70, **env):
        """The trader running, a maker of it on the book (at ``fair`` 56¢: none) — and the turn its job makes."""
        bot = await ready(**env)
        self.assertTrue(bot.live.ready, bot.live.not_ready_why)

        async def run(at):
            await job(bot, at, card(at, fair))
        self.assertEqual(await over(bot, 3, run), [], "all in order: nothing told")
        self.assertEqual([t["live"]["state"] for t in bot.sim_trades().values()], ["open"] if fair > 0.6 else [])
        return bot, run

    # --- the sign-in -----------------------------------------------------------------------------------------------------------
    async def test_a_sign_in_that_fails_is_told_with_the_notices_off(self):
        """The audit's own case: LIVE_NOTIFY=off, nobody subscribed, the sign-in refused since the start."""
        bot = make_bot(SIM_WAYS="maker", LIVE_NOTIFY="off", ADMIN_USER_ID=str(ADMIN))
        bot.telegram = Chat()
        bot.live_market_filter = False
        fine, bot.live.api.ensure_auth = bot.live.api.ensure_auth, refused
        await bot.live_prepare()
        self.assertFalse(bot.live.ready)

        async def run(at):
            await job(bot, at, card(at))
        await look(bot)  # (the first look: the time is counted from it)
        said = await over(bot, 60, run)
        self.assertEqual([at for at, _ in said], [5.0], said)
        self.assertEqual(bot.telegram.sent[0][0], ADMIN)
        text = said[0][1]
        self.assertTrue(text.startswith("⚠️ Predict 登录已经 5 分钟没成功（HTTP 401: Unauthorized）。"), text)
        self.assertIn("登录好之前机器人不下新单，挂着的单可能撤不掉、成交可能读不到", text)
        self.assertNotIn("对上账", text, "the orders cannot be read back unsigned: the sign-in's line says it all")
        said = await over(bot, 8, run)
        self.assertEqual([at for at, _ in said], [5.0], "an hour on, once more")
        self.assertIn("Predict 登录已经 1 小时 5 分钟没成功", said[0][1])
        bot.live.api.ensure_auth = fine
        said = await over(bot, 4, run)
        self.assertEqual(len(said), 1, said)
        self.assertRegex(said[0][1], r"^✅ Predict 登录恢复了（前后约 1 小时 \d+ 分钟）$")
        self.assertEqual(await over(bot, 70, run), [])
        bot.store.close()

    async def test_the_notices_on_the_sign_in_says_itself_that_it_is_back(self):
        bot = make_bot(SIM_WAYS="maker", LIVE_NOTIFY="on", ADMIN_USER_ID=str(ADMIN))
        bot.telegram = Chat()
        bot.store.put("subscriptions", {"7:0": {"chat": 7, "thread": 0, "active": True}, "g": {"chat": GROUP, "thread": 0, "active": True}})
        fine, bot.live.api.ensure_auth = bot.live.api.ensure_auth, refused
        await bot.live_prepare()

        async def run(at):
            await job(bot, at)
        self.assertEqual(len(await over(bot, 6, run)), 1)
        bot.live.api.ensure_auth = fine
        said = await over(bot, 4, run)
        await bot.drain_deliveries()
        back = [text for _, text in bot.telegram.sent if text.startswith("✅")]
        self.assertEqual(back, ["✅ Predict 登录成功，真实交易就绪。"], "one line, not two")
        self.assertEqual({chat for chat, _ in bot.telegram.sent}, {7}, "the private chat alone: a group reads nothing of the real account")
        self.assertEqual(bot.stall_told, {}, said)
        bot.store.close()

    async def test_the_account_check_that_fails(self):
        """Signed in, the check of PREDICT_ACCOUNT on the chain not answered: nothing new goes out, the orders out are followed."""
        bot = make_bot(SIM_WAYS="maker", LIVE_NOTIFY="off", ADMIN_USER_ID=str(ADMIN), PREDICT_ACCOUNT=PA)
        bot.telegram = Chat()

        async def silent(account):
            raise m.RemoteError("RPC 错误：limit exceeded")
        bot.live.chain.account_owner = silent
        await bot.live_prepare()
        self.assertTrue(bot.live.signed_in and not bot.live.ready)

        async def run(at):
            await job(bot, at)
        await look(bot)
        said = await over(bot, 10, run)
        self.assertEqual([at for at, _ in said], [5.0], said)
        self.assertTrue(said[0][1].startswith("⚠️ 账户核对已经 5 分钟没通过（无法在链上核对 PREDICT_ACCOUNT 的控制钥匙：RPC 错误：limit exceeded）。"), said)
        self.assertIn("挂着的单照常核对、照常撤", said[0][1])
        bot.store.close()

    # --- the original strategy ---------------------------------------------------------------------------------------------------
    async def test_the_orders_not_read_back(self):
        bot, run = await self.trading()
        bot.live.api.fail_open = "HTTP 500: Internal Server Error"
        said = await over(bot, 30, run)
        self.assertEqual([at for at, _ in said], [3.0], said)
        self.assertTrue(said[0][1].startswith("⚠️ 原策略的真实订单已经 3 分钟没能跟 Predict 对上账（HTTP 500: Internal Server Error）。"), said)
        self.assertNotIn("登录", said[0][1])
        bot.live.api.fail_open = None
        said = await over(bot, 5, run)
        self.assertEqual([text for _, text in said], ["✅ 原策略的订单核对恢复了（前后约 30 分钟）"])
        self.assertEqual(bot.live_sync_why, "")
        # failing again soon after, within the hour of the first line: said to go on in between, so told — a quarter of an hour on
        bot.live.api.fail_open = "HTTP 500"
        said = await over(bot, 74, run)
        self.assertEqual([at for at, _ in said], [15.0], "and once an hour from there")
        self.assertEqual([at for at, _ in await over(bot, 2, run)], [1.0])
        bot.store.close()

    async def test_the_step_that_does_not_get_through(self):
        """The step raising at every turn, and one that hangs: the orders are read back, the step is told."""
        bot, run = await self.trading()

        async def broken(self, now_ms):
            raise TypeError("a field is None")
        with mock.patch.object(L.core.Bot, "sim_step", broken):
            said = await over(bot, 20, run)
        self.assertEqual([at for at, _ in said], [5.0], said)
        self.assertTrue(said[0][1].startswith("⚠️ 原策略的定时检查已经 5 分钟没有一轮做完（a field is None）"), said)
        self.assertNotIn("对上账", said[0][1], "the orders were read back all along")
        said = await over(bot, 3, run)
        self.assertEqual([text for _, text in said], ["✅ 原策略的定时检查恢复了（前后约 20 分钟）"])
        gone[0] += HOUR
        bot.market.now += HOUR * 1000
        await run(bot.market.now)

        async def hangs(at):  # a request that never answers: no turn ends at all, not even as failed
            bot.reference_state[JOB]["running_since"] = time.time()
        said = await over(bot, 6, hangs)
        self.assertEqual([at for at, _ in said], [3.0, 5.0], said)
        self.assertIn("对上账", said[0][1])
        self.assertIn("没有一轮做完", said[1][1])
        bot.store.close()

    async def test_a_card_that_fails_at_every_look(self):
        bot, run = await self.trading()
        bad = {"HSI": "恒生指数"}

        async def failing(at):
            await run(at)
            for key, name in bad.items():
                with bot.card_guard("概率", key, name):
                    raise TypeError("None")
        said = await over(bot, 59, failing)
        self.assertEqual([at for at, _ in said], [5.5], said)  # (five minutes from its first failure to the last)
        self.assertTrue(said[0][1].startswith("⚠️ 有 1 处反复出错，已单独跳过，别的照常：恒生指数（概率，5 分钟里 11 次：TypeError："), said)
        self.assertTrue(said[0][1].endswith("。跳过时它的这部分不做，原因看 /diag"), said)
        self.assertEqual(await over(bot, 5 * 60, failing), [], "the same card: not told every hour")
        bad["SSE"] = "上证指数"  # another one: told once it has failed as long (the hour of its kind is over)
        said = await over(bot, 20, failing)
        self.assertEqual([at for at, _ in said], [5.5], said)
        self.assertIn("有 2 处反复出错", said[0][1])
        said = await over(bot, 7 * 60, failing)
        self.assertEqual(len(said), 1, "six hours on, once more")
        bad.clear()
        said = await over(bot, 12, failing)
        self.assertEqual(said, [(5.0, "✅ 之前反复出错的卡已 5 分钟没再出错（前后约 13 小时 18 分钟）")], "from its first failure to its last")
        self.assertEqual(bot.stall_cards, {})
        bot.store.close()

    async def test_a_cards_trouble_counts_from_its_first_failure(self):
        bot, run = await self.trading()
        now = time.monotonic()
        bot.card_fault_rows = {("决策", "HSI"): {"part": "决策", "key": "HSI", "name": "恒生指数", "since": now - 400, "last": now - 90, "n": 5, "why": "x"},
                               ("决策", "SSE"): {"part": "决策", "key": "SSE", "name": "上证指数", "since": now - 380, "last": now - 90, "n": 5, "why": "x"}}
        kind, age, needed, words = bot.stall_trader(bot.market.now)[3]
        self.assertEqual((kind, round(age), needed), ("card", 400, True))
        self.assertTrue(words.startswith("⚠️ 有 1 处反复出错，已单独跳过，别的照常：恒生指数（决策，5 分钟里 5 次，最近一次 1 分钟前：x）。"), words)
        bot.store.close()

    async def test_a_card_that_passes_a_look_now_and_then(self):
        """It fails whenever it is decided on; while its quote is held it is not decided on at all, and that look passes: no recovery."""
        bot, run = await self.trading()
        turns = []

        async def mostly(at):
            await run(at)
            turns.append(at)
            with bot.card_guard("决策", "HSI", "恒生指数"):
                if len(turns) % 8:  # (every fourth minute: held)
                    raise TypeError("None")
        said = await over(bot, 58, mostly)
        self.assertEqual([at for at, _ in said], [5.5], said)
        self.assertIn("恒生指数（决策，5 分钟里 10 次：TypeError：", said[0][1])
        self.assertIn("恒生指数（决策，57 分钟里 102 次：TypeError：", next(line for line in bot.diag_state(bot.market.now) if "被单独跳过的" in line))

        async def seldom(at):  # one failure in four and a half minutes: still the same trouble, said as it is
            turns.append(at)
            with bot.card_guard("决策", "SSE", "上证指数"):
                if len(turns) % 9 == 0:
                    raise TypeError("None")
        gone[0] += HOUR
        later(bot, 0)
        turns.clear()
        self.assertEqual([text for _, text in await over(bot, 9, seldom) if "上证" in text], [], "twice in nine minutes: not long enough yet")
        said = [text for _, text in await over(bot, 5, seldom) if "上证" in text]
        self.assertEqual(len(said), 1, said)
        self.assertIn("上证指数（决策，9 分钟里 3 次：TypeError：", said[0])
        bot.store.close()

    async def test_a_price_that_stays_in_doubt(self):
        """1.155.49 (JumpGuard): a live price a second source does not bear out holds its card; said once it has lasted a minute."""
        bot, run = await self.trading()
        quote = lambda price, source: m.IndexQuote("x", m.D(price), None, None, None, None, bot.market.now, source, fetched_ms=bot.market.now)
        wild = [True]

        async def reading(at):  # (every 5 s: a doubt its source has not repeated for ten is over)
            await run(at)
            await bot.jumps.take("恒指现货", "恒指现货", "index", quote("25482" if wild[0] else "24741", "新浪"), m.D("24740"), lambda: self.answer([quote("24739", "腾讯")]))

        self.assertEqual(await over(bot, 1, reading, every=5), [], "seconds of it: the page and /diag say so")
        said = await over(bot, 30, reading, every=5)
        self.assertEqual([round(at * 60) for at, _ in said], [5], said)  # (first seen five seconds in, a minute ago now)
        self.assertEqual(said[0][1], "⚠️ 有行情突然跳得很大，已经 1 分钟没对上：恒指现货 新浪 报 25,482、腾讯 同时报 24,739，对不上，先不下单。"
                                     "这张卡挂着的单已撤，别的卡照常；对上了会自动接着做，好了会告诉你")
        wild[0] = False
        said = await over(bot, 2, reading, every=5)
        self.assertEqual(len(said), 1, said)
        self.assertTrue(said[0][1].startswith("✅ 之前对不上的行情又对上了"), said)
        self.assertEqual(bot.stall_trader(bot.market.now)[4][1:3], (0.0, True))
        # the two still apart as the session ends, nobody heard since: over a minute later — not told as open for an hour more
        wild[0] = True
        gone[0] += HOUR
        later(bot, 0)
        self.assertEqual(len(await over(bot, 4, reading, every=5)), 1)
        said = await over(bot, 70, run, every=30)
        self.assertEqual([text for _, text in said if "行情" in text], [
            "⏳ 之前对不上的行情现在没有新报价了（收盘、停牌，或者来源没应答），还没对上：恒指现货 新浪 报 25,482、腾讯 同时报 24,739，对不上，先不下单。有了新报价会接着核对"],
            "not 又对上了: its card, in the session, stays as it is")
        self.assertLessEqual(next(at for at, text in said if "行情" in text), 2, said)
        self.assertTrue(bot.jumps.doubts, "(the doubt itself stands: no price of it was borne out)")
        # ...said to be so in /diag as well, for as long as it holds its card (an hour: KEPT_S)
        await reading(later(bot, 5))
        later(bot, 61)
        self.assertIn("；没对上、现在没有新报价：恒指现货 新浪 报 25,482、", bot.jumps.line())
        self.assertNotIn("正在核对", bot.jumps.line())
        self.assertTrue(bot.jumps.why("恒指现货"))
        await reading(later(bot, 5))
        self.assertIn("；正在核对：恒指现货 新浪 报 25,482、", bot.jumps.line())
        self.assertNotIn("没有新报价", bot.jumps.line())
        # a source read every two minutes (QUOTE_REFRESH_SECONDS): a minute and a half after its last word that is no end of it
        for _ in range(2):
            await reading(later(bot, 5))
        later(bot, 90)
        for every, open_ in ((120, True), (1, False)):  # (in this order: a look that finds it in order is what the next counts from)
            bot.config = dataclasses.replace(bot.config, quote_refresh=every)
            self.assertEqual(bot.stall_trader(bot.market.now)[4][1] > 0, open_, every)
        # nothing real on: nobody is told
        bot.config = dataclasses.replace(bot.config, live_mode="off")
        for _, trade in list(bot.sim_trades().items()):
            trade.pop("live", None)
        wild[0] = True
        self.assertEqual(await over(bot, 70, reading, every=5), [])
        self.assertTrue(bot.jumps.longest()[1])
        bot.store.close()

    @staticmethod
    async def answer(quotes):
        return quotes

    async def test_a_card_waiting_for_its_hour_is_not_taken_as_told(self):
        """A second card fails soon after the first was told: its line waits for the hour of its kind — and is not lost when another
        part's trouble is told meanwhile."""
        bot, run = await self.trading()
        bad = {"HSI": "恒生指数"}

        async def failing(at):
            await run(at)
            for key, name in bad.items():
                with bot.card_guard("概率", key, name):
                    raise TypeError("None")
        self.assertEqual([at for at, _ in await over(bot, 10, failing)], [5.5])
        bad["SSE"] = "上证指数"
        self.assertEqual(await over(bot, 8, failing), [], "long enough, but within the hour")
        bot.live.api.fail_open = "HTTP 500"
        said = await over(bot, 12, failing)
        self.assertEqual(len(said), 1, said)
        self.assertIn("没能跟 Predict 对上账", said[0][1])
        self.assertIn("同步真实订单失败：HTTP 500", bot.live_errors[-1], "/live's list has it as well")
        bot.live.api.fail_open = None
        said = [text for _, text in await over(bot, 40, failing) if "上证指数" in text]
        self.assertEqual(len(said), 1, "the hour over: both named")
        self.assertIn("有 2 处反复出错", said[0])
        bot.store.close()

    async def test_nothing_needs_them_nothing_is_told(self):
        """Real trading off, or paused, with no real order out: neither the sign-in nor the orders' reads matter to anyone."""
        for off in ("LIVE=off", "paused", "killed", "SIM=off", "LIVE_TRADING_ALLOWED=off"):
            with self.subTest(off):
                bot, run = await self.trading(fair=0.56)
                if off == "LIVE=off":
                    bot.config = dataclasses.replace(bot.config, live_mode="off")
                elif off == "paused":
                    bot.store.put("live:paused", {"at": bot.market.now, "why": "手动暂停"})
                elif off == "killed":
                    bot.store.put("live:killed", {"day": m.beijing_day(bot.market.now / 1000), "why": "日亏损"})
                elif off == "LIVE_TRADING_ALLOWED=off":
                    bot.config = dataclasses.replace(bot.config, live_allowed=False)
                else:
                    bot.config = dataclasses.replace(bot.config, sim=False)
                bot.live.api.fail_open = "HTTP 500"
                if off != "SIM=off":
                    bot.live.ready_error = "HTTP 401"
                    bot.live.api.ensure_auth = refused

                async def failing(at):  # (a card raising at every look all the while)
                    with bot.card_guard("概率", "HSI", "恒生指数"):
                        raise TypeError("None")
                self.assertEqual(await over(bot, 30, failing), [], off)
                self.assertEqual([row["n"] for row in bot.card_faults()], [60], off)
                bot.store.close()

    async def test_paused_with_an_order_out_it_matters_still(self):
        bot, run = await self.trading()
        maker = next(t for t in bot.sim_trades().values() if t["status"] == "resting")
        self.assertEqual(maker["live"]["state"], "open")
        bot.store.put("live:paused", {"at": bot.market.now, "why": "手动暂停"})
        bot.live.api.fail_open = "HTTP 500"

        async def no_cancel(ids):
            raise m.RemoteError("HTTP 500")
        bot.live.api.remove_orders = no_cancel
        said = await over(bot, 10, run)
        self.assertEqual([at for at, _ in said], [3.0], said)
        self.assertIn("没能跟 Predict 对上账", said[0][1])
        # nothing of it is out any more (withdrawn by hand on the website, read back): no "恢复了" for what nobody needs
        bot.live.api.fail_open = None
        del bot.live.api.remove_orders
        bot.live.api.open.clear()
        with mock.patch.object(bot, "sim_trades", lambda: {}):
            self.assertEqual(await look(bot), [])
        self.assertEqual(bot.stall_told, {})
        bot.store.close()

    async def test_the_sign_in_matters_while_anything_real_is_out(self):
        """Real trading paused and the sign-in lost: told while an order of the original strategy's is out, or the pre-open mode has
        records not settled yet; a decision that was never sent (pending) is nothing out. With LIVE=off nobody signs in for the
        pre-open mode's records (it reads with its own client): only an order of the original strategy's matters."""
        for what, mode, told in (("open", "on", True), ("pending", "on", False), ("nothing", "on", False), ("pre-open records", "on", True),
                                 ("pre-open, all settled", "on", False), ("pre-open records", "pause", True), ("pre-open records", "off", False),
                                 ("open", "off", True)):
            with self.subTest(what, mode=mode):
                bot, run = await self.trading(0.70 if what in ("open", "pending") else 0.56)
                if what == "pending":
                    (maker,) = bot.sim_trades().values()
                    maker["live"]["state"] = "pending"
                elif what.startswith("pre-open"):
                    bot.preopen = types.SimpleNamespace(alive=False, ledger=types.SimpleNamespace(working={} if "settled" in what else {"x": {}}))
                bot.config = dataclasses.replace(bot.config, live_mode=mode)
                bot.store.put("live:paused", {"at": bot.market.now, "why": "手动暂停"})
                bot.live.ready_error = "HTTP 401"
                said = await over(bot, 10)
                self.assertEqual([at for at, _ in said], [5.0] if told else [], (what, mode, said))
                self.assertTrue(all(text.startswith("⚠️ Predict 登录已经 5 分钟没成功（HTTP 401）") for _, text in said), said)
                bot.preopen = None
                bot.store.close()

    # --- the pre-open mode -------------------------------------------------------------------------------------------------------
    async def quoting(self, folder: str = "", **env):
        """The real trader and a pre-open controller on it, quoting two BTC windows."""
        bot, run = await self.trading()
        markets = [tp.market(at=tp.NOW + k * 15 * 60_000, mid=200 + k) for k in range(1, 3)]
        ctl, api, clock = tp.controller(markets, **{"PREOPEN_MARKETS": "btc", "PREOPEN_AHEAD_MINUTES": "1440", "PREOPEN_SHARES": "10",
                                                    "PREOPEN_DB": str(pathlib.Path(folder) / "x.preopen.sqlite3") if folder else ":memory:", **env})
        ctl.alive, ctl.clock = True, clock
        clock.ms = bot.market.now = tp.NOW  # (the two on one clock from here: the watch's marks start again)
        bot.stall_fine.clear()
        bot.live_synced_at = tp.NOW
        bot.preopen, bot.sim_trades = ctl, lambda: {}
        bot.config = dataclasses.replace(bot.config, sim=False)  # (the mode alone: the trader's three are not asked)

        async def turn(at):
            """The mode's own loops, a turn of each."""
            for part in (ctl.account, ctl.discover):
                try:
                    await part()
                except Exception as error:
                    ctl.error = m.clean_error(error)
            ctl.write_again(at)
        await turn(clock.ms)
        self.assertEqual(await over(bot, 5, turn), [], "all in order: nothing told")
        return bot, ctl, api, turn

    async def close(self, bot, ctl):
        for task in ctl.settling.values():
            task.cancel()
        await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
        ctl.ledger.close()
        bot.store.close()

    async def test_the_records_not_written(self):
        with tempfile.TemporaryDirectory() as folder:
            bot, ctl, api, turn = await self.quoting(folder)
            ctl.ledger.conn.execute("PRAGMA query_only=ON")

            async def writes(at):
                await turn(at)
                if not ctl.unwritten_ms:
                    ctl.keep([{**next(iter(ctl.ledger.rows.values()), {"slug": "x", "phase": "closed", "orders": {}})}])
            said = await over(bot, 30, writes)
            self.assertEqual([at for at, _ in said], [1.5], said)
            self.assertTrue(said[0][1].startswith("⚠️ 预挂的记录已经 1 分钟写不进数据库（attempt to write a readonly database）。"), said)
            self.assertIn("挂着的单留着、到点照撤，先不挂新的", said[0][1])
            ctl.ledger.conn.execute("PRAGMA query_only=OFF")
            said = await over(bot, 3, turn)
            self.assertEqual([text[:12] for _, text in said], ["✅ 预挂的记录写入恢复了"], said)
            await self.close(bot, ctl)

    async def test_the_account_not_read(self):
        bot, ctl, api, turn = await self.quoting()
        good, api.orders = api.orders, refused
        said = await over(bot, 20, turn)
        self.assertEqual([at for at, _ in said], [3.0], said)
        self.assertTrue(said[0][1].startswith("⚠️ 预挂已经 3 分钟读不到账户的挂单和余额（HTTP 401: Unauthorized）"), said)
        api.orders = good
        said = await over(bot, 3, turn)
        self.assertEqual([text for _, text in said], ["✅ 预挂的账户读取恢复了（前后约 20 分钟）"])
        # with thousands of orders open a snapshot is every few minutes itself: late is twice what its own staleness allows
        ctl.account_stale_ms = lambda: 200_000
        gone[0] += HOUR
        later(bot, 0)
        ctl.account_at = bot.market.now
        api.orders = refused
        ctl.account = lambda: asyncio.sleep(0)  # (nothing read, nothing failed: ``account_at`` stands)
        said = await over(bot, 8, turn)
        self.assertEqual([at for at, _ in said], [7.0], said)
        await self.close(bot, ctl)

    async def test_a_starts_first_snapshot_has_ten_minutes(self):
        bot, ctl, api, turn = await self.quoting()
        ctl.snapshots_done, ctl.account_at, bot.stall_fine["snapshot"] = 0, 0, bot.market.now
        api.orders = refused
        said = await over(bot, 12, turn)
        self.assertEqual([at for at, _ in said], [10.0], said)
        self.assertIn("预挂已经 10 分钟读不到账户的挂单和余额", said[0][1])
        await self.close(bot, ctl)

    async def test_the_listings_not_answered(self):
        bot, ctl, api, turn = await self.quoting()
        good, api.call = api.call, refused
        before = ctl.scanned_ms
        said = await over(bot, 20, turn)
        self.assertEqual(ctl.scanned_ms, before, "no answer: not scanned")
        self.assertEqual([at for at, _ in said], [5.0], said)
        self.assertTrue(said[0][1].startswith("⚠️ 预挂已经 5 分钟读不到新场次（"), said)
        self.assertIn("HTTP 401: Unauthorized", said[0][1])
        api.call = good
        said = await over(bot, 3, turn)
        self.assertEqual([text for _, text in said], ["✅ 预挂的新场次读取恢复了（前后约 20 分钟）"])
        # why, in this order: what stopped the scan, the shared rate limit's cooldown, the mode's last error
        for stopped, left, error, words in (("新场次接口出错", 30.0, "x", "（新场次接口出错）"), ("", 30.0, "x", "（Predict 接口限流冷却中（"), ("", 0.0, "HTTP 502", "（HTTP 502）")):
            ctl.scan_state = dict(ctl.scan_state, stopped=stopped)
            ctl.api.blocked_until, ctl.error, bot.preopen = time.monotonic() + left if left else 0.0, error, ctl
            scan = next(look for look in bot.stall_preopen(ctl.scanned_ms + 400_000) if look[0] == "scan")
            self.assertIn(f"读不到新场次{words}", scan[3])
        ctl.api.blocked_until, ctl.error, ctl.scan_state = 0.0, "", dict(ctl.scan_state, stopped="")
        # nothing to ask (every window in the range known or quoted) is no silence
        ctl.owner.config = dataclasses.replace(ctl.owner.config)
        with mock.patch.object(P, "window_starts", lambda *a, **k: []):
            before = ctl.scanned_ms
            self.assertEqual(await over(bot, 10, turn), [])
            self.assertGreater(ctl.scanned_ms, before)
        await self.close(bot, ctl)

    async def test_the_mode_held_back_or_not_running_is_not_asked(self):
        bot, ctl, api, turn = await self.quoting()
        api.orders = api.call = refused
        ctl.owner.live_paused = lambda: "手动暂停"
        self.assertTrue(ctl.blocked())
        self.assertEqual(await over(bot, 30, turn), [], "paused: nothing goes out, nothing is asked")
        ctl.owner.live_paused = lambda: ""
        said = await over(bot, 4, turn)
        self.assertEqual([at for at, _ in said], [3.0], "counted from the look it was needed again")
        ctl.alive = False
        gone[0] += 2 * HOUR
        self.assertEqual(await over(bot, 30, turn), [], "not running: its end was told on its own")
        self.assertEqual(bot.stall_told, {})
        await self.close(bot, ctl)

    # --- the messages --------------------------------------------------------------------------------------------------------------
    async def test_one_outage_is_one_message(self):
        """Predict not answering at all: what is due at one look is in one message, not one each."""
        bot, ctl, api, turn = await self.quoting()
        bot.config = dataclasses.replace(bot.config, sim=True)
        bot.live.api.fail_open = "timed out"
        api.orders = api.call = refused
        at = bot.market.now
        bot.live_synced_at = ctl.account_at = ctl.scanned_ms = at
        bot.reference_state[JOB]["ok_at"] = time.time()

        async def out(at):
            await turn(at)
            bot.live_sync_why = "timed out"
            bot.reference_state[JOB]["ok_at"] = time.time()  # (the step itself goes on)
        said = await over(bot, 30, out)
        self.assertEqual([at for at, _ in said], [3.0, 5.0], said)
        self.assertEqual(said[0][1].count("⚠️"), 2, said[0][1])
        self.assertIn("没能跟 Predict 对上账（timed out）", said[0][1])
        self.assertIn("读不到账户的挂单和余额", said[0][1])
        self.assertIn("读不到新场次", said[1][1])
        await self.close(bot, ctl)

    async def test_a_message_no_chat_took_is_said_again(self):
        bot, run = await self.trading()
        bot.live.api.fail_open = "HTTP 500"
        bot.telegram.down = True
        self.assertEqual(await over(bot, 5, run), [])
        self.assertGreaterEqual(bot.telegram.tried, 3)
        self.assertEqual((bot.stall_told, bot.stall_noted), ({}, {}), "its hour is given back")
        bot.telegram.down = False
        said = await over(bot, 5, run)
        self.assertEqual([at for at, _ in said], [0.5], said)
        self.assertIn("已经 5 分钟没能跟 Predict 对上账", said[0][1])
        bot.live.api.fail_open = None
        self.assertEqual(len(await over(bot, 2, run)), 1)
        bot.store.close()

    async def test_a_line_of_return_no_chat_took_is_said_again(self):
        bot, run = await self.trading()
        bot.live.api.fail_open = "HTTP 500"
        self.assertEqual([at for at, _ in await over(bot, 5, run)], [3.0])
        bot.live.api.fail_open, bot.telegram.down = None, True
        self.assertEqual(await over(bot, 2, run), [])
        self.assertIn("sync", bot.stall_told)
        bot.telegram.down = False
        self.assertEqual([text.partition("（")[0] for _, text in await over(bot, 2, run)], ["✅ 原策略的订单核对恢复了"], "once")
        self.assertEqual(bot.stall_told, {})
        # nobody to give it to at all, for now (the administrator's chat blocked): the same
        bot.stall_told["sync"] = bot.market.now - 60_000 * 10
        with mock.patch.object(bot, "live_notify", lambda text, key="": False):
            self.assertEqual(await over(bot, 2, run), [])
        self.assertEqual(len(await over(bot, 2, run)), 1)
        # it stands still again before anyone read it: its own trouble goes on from there
        bot.stall_told["sync"] = bot.market.now - 60_000 * 10
        bot.telegram.down = True
        await run(later(bot, 30))
        bot.stall_watch(bot.market.now_ms())
        bot.stall_told["sync"] = 5
        await bot.drain_deliveries()
        self.assertEqual(bot.stall_told, {"sync": 5}, "what is told meanwhile stands")
        bot.store.close()

    async def test_said_to_go_on_and_standing_still_again(self):
        """Within the hour: told once it has stood still for a quarter of an hour, or the last word on it would be a wrong "恢复了" until
        the hour is over. Not told to go on again: once an hour, whatever its age."""
        bot, run = await self.trading()
        rows = []
        bot.stall_trader = lambda now_ms: list(rows)

        async def at_age(age: float, words: str = "⚠️ x") -> list[str]:
            rows[:] = [("step", age, True, words)]
            return await look(bot)
        self.assertEqual(await at_age(400.0), ["⚠️ x"])
        later(bot, 40 * MIN)
        self.assertEqual(await at_age(2800.0), [], "told, not said to go on: within the hour nothing")
        self.assertEqual(await at_age(0.0, ""), ["✅ 原策略的定时检查恢复了（前后约 46 分钟）"])
        later(bot, 14 * MIN)
        self.assertEqual(await at_age(899.0), [], "a quarter of an hour, not less")
        self.assertEqual(await at_age(900.0), ["⚠️ x"])
        self.assertEqual(await at_age(930.0), [], "told: the hour starts again")
        self.assertEqual(await at_age(0.0, ""), ["✅ 原策略的定时检查恢复了（前后约 15 分钟）"])
        later(bot, HOUR)
        self.assertEqual(await at_age(400.0), ["⚠️ x"], "the hour over: at its usual time")
        bot.store.close()

    async def test_no_return_is_said_before_something_good_was_seen(self):
        """A saved setting in the middle of an outage: the next controller has read and written nothing yet, and its first snapshot has
        ten minutes. That is no "恢复了" — it comes with the first snapshot read, the first write that got through."""
        with tempfile.TemporaryDirectory() as folder:
            bot, ctl, api, turn = await self.quoting(folder)
            good, api.orders = api.orders, refused
            ctl.ledger.conn.execute("PRAGMA query_only=ON")
            row = next(iter(ctl.ledger.rows.values()), None) or {"slug": "x", "phase": "closed", "orders": {}}

            async def refusing(at):
                if not ctl.unwritten_ms:
                    ctl.keep([row])
                await turn(at)
            said = await over(bot, 4, refusing)
            self.assertEqual([(at, text[:9]) for at, text in said], [(1.5, "⚠️ 预挂的记录已"), (3.0, "⚠️ 预挂已经 3")], said)
            new, _, _ = tp.controller(list(api.markets.values()), PREOPEN_MARKETS="btc", PREOPEN_AHEAD_MINUTES="1440", PREOPEN_SHARES="11",
                                      PREOPEN_DB=ctl.owner.config.preopen.db)
            new.api = new.cancel_api = api
            new.clock, new.alive = ctl.clock, True
            new.owner.market.now_ms = lambda: ctl.clock.ms
            new.ledger.conn.execute("PRAGMA query_only=ON")

            async def idle():
                await new.stop.wait()
            new.run, bot.preopen_factory = idle, lambda owner: new
            await bot.preopen_stop("设置改变", keep=True)
            bot.preopen_start()

            async def its_turn(at):
                for part in (new.account, new.discover):
                    with contextlib.suppress(Exception):
                        await part()
                new.write_again(at)
            self.assertEqual(await over(bot, 12, its_turn), [], "neither is back; both were told within the hour")
            self.assertEqual(set(bot.stall_told), {"ledger", "snapshot"})
            new.ledger.conn.execute("PRAGMA query_only=OFF")
            said = await over(bot, 2, its_turn)
            self.assertEqual([text for _, text in said], ["✅ 预挂的记录写入恢复了（前后约 16 分钟）"])
            api.orders = good
            said = await over(bot, 2, its_turn)
            self.assertEqual([text for _, text in said], ["✅ 预挂的账户读取恢复了（前后约 18 分钟）"])
            self.assertEqual(bot.stall_told, {})
            await bot.preopen_stop("end", keep=True)
            bot.preopen = None
            bot.store.close()

    async def test_told_twice_the_line_of_its_return_counts_from_the_first(self):
        """The same part told again an hour on for a trouble that began later (another card; the step failing afresh): its return
        says how long it was out in all."""
        bot, run = await self.trading()
        rows = []
        bot.stall_trader = lambda now_ms: list(rows)
        for age in (400.0, 310.0):
            rows[:] = [("step", age, True, "⚠️ x")]
            self.assertEqual(await look(bot), ["⚠️ x"])
            later(bot, HOUR)
        rows[:] = [("step", 0.0, True, "")]
        self.assertEqual(await look(bot), ["✅ 原策略的定时检查恢复了（前后约 2 小时 6 分钟）"])
        self.assertEqual(bot.stall_told, {})
        bot.store.close()

    async def test_stopping_says_nothing(self):
        bot, run = await self.trading()
        bot.live.api.fail_open = "HTTP 500"
        await over(bot, 2.5, run)
        bot.stopping.set()
        later(bot, 10 * MIN)
        before = dict(bot.stall_fine)
        self.assertEqual(await look(bot), [])
        self.assertEqual((bot.stall_told, bot.stall_fine), ({}, before), "nor looked at")
        bot.store.close()

    async def test_an_error_of_the_look_itself(self):
        """One half of the look raising: the other half is looked at, the log says so, the watchdog goes on."""
        bot, run = await self.trading()
        logged = []
        bot.log_limited = lambda key, text, *a, **k: logged.append((key, text))
        bot.live.api.fail_open = "HTTP 500"
        bot.preopen = types.SimpleNamespace(alive=True, ledger=None)  # (no blocked(): the pre-open half raises)
        said = await over(bot, 4, run)
        self.assertEqual([at for at, _ in said], [3.0], said)
        self.assertEqual({key for key, _ in logged if key.startswith("stall")}, {"stall:stall_preopen"})
        self.assertIn("停摆检查出错（stall_preopen）：", logged[-1][1])
        bot.preopen = None

        def broken(now_ms=0):
            raise ValueError("odd")
        # (1.155.51: nor do the notices sent from the same look hold the parts up)
        bot.live_notes_send = bot.live_protocol_note = broken
        logged.clear()
        self.assertEqual([at for at, _ in await over(bot, 70, run)], [59.0], "said an hour after the first, both of them raising")
        self.assertEqual({(key, text) for key, text in logged if key.startswith("stall")}, {("stall:补发提醒", "补发提醒出错：odd"), ("stall:新协议提醒", "新协议提醒出错：odd")})
        bot.stall_watch = broken
        bot.stopping.clear()
        bot.last_cycle_mono = bot.started_mono = time.monotonic()

        async def wait(seconds):
            await asyncio.sleep(0.005)
        bot.wait, logged[:] = wait, []
        task = asyncio.create_task(bot.watchdog())
        await asyncio.sleep(0.1)
        self.assertFalse(task.done(), "the watchdog goes on")
        self.assertEqual(logged[0], ("stall-watch", "停摆检查出错：odd"))
        looked = []
        bot.stall_watch = looked.append
        await asyncio.sleep(0.1)
        self.assertGreater(len(looked), 2)
        self.assertEqual(set(looked), {bot.market.now_ms()}, "on the bot's clock")
        bot.stopping.set()
        await asyncio.wait_for(task, 2)
        bot.store.close()

    def test_which_notices_go_out_whatever_the_switch_says(self):
        for key, pace in (("stall", 0), ("preopen:crash", 3600), ("preopen:start", 3600)):
            self.assertIn(key, L.LiveBot.LIVE_NOTE_MUST)
            self.assertEqual(L.LiveBot.LIVE_NOTE_EVERY[key], pace, key)
        self.assertIsNone(m.Bot.stall_watch(object(), 0), "the paper bot has nothing of it")
        self.assertEqual([L.LiveBot.stall_span(s) for s in (0, 59, 60, 359, 3600, 3660, 7325)],
                         ["1 分钟", "1 分钟", "1 分钟", "5 分钟", "1 小时", "1 小时 1 分钟", "2 小时 2 分钟"])

    # --- the pre-open mode's own end ---------------------------------------------------------------------------------------------
    async def test_a_mode_that_ended_is_told_and_its_new_start_too(self):
        bot, run = await self.trading()
        bot.config = dataclasses.replace(bot.config, sim=False, preopen=dataclasses.replace(bot.config.preopen, enabled=True))
        made = []

        def factory(owner):
            ctl, api, clock = tp.controller([tp.market()], PREOPEN_MARKETS="btc")
            ctl.owner.live_paused = lambda: "手动暂停"  # (it stands by: nothing to quote here)
            ctl.clock = clock
            clock.ms = bot.market.now
            if not made:
                async def cut():
                    raise OSError("disk I/O error")
                ctl.run = cut
                ctl.alive = True
            else:
                async def on():
                    ctl.alive = True
                    await ctl.stop.wait()
                    ctl.alive = False
                ctl.run = on
            made.append(ctl)
            return ctl
        bot.preopen_factory, bot.PREOPEN_RETRY_S = factory, 0.05
        bot.preopen_start()
        await asyncio.sleep(0.02)
        await bot.drain_deliveries()
        told = [text for _, text in bot.telegram.sent if "预挂" in text]
        self.assertEqual(told, ["⚠️ 开盘前预挂模式异常停止：disk I/O error（本模式的挂单已撤，0 秒后自动重新启动）"], "LIVE_NOTIFY=off: told all the same")
        for _ in range(200):
            if len(made) == 2 and bot.preopen is made[1]:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(len(made), 2)
        said = await over(bot, 5)
        self.assertEqual([text for _, text in said], ["✅ 开盘前预挂已自动重新启动，到现在连续运行了 2 分钟"])
        self.assertIn(said[0][0], (2.0, 2.5), "once it has run two minutes")
        await bot.preopen_stop("end", keep=True)
        for ctl in made:
            ctl.ledger.close()
        bot.store.close()

    async def test_a_mode_that_keeps_ending(self):
        """Each end after it was said to run again is told, however soon, with how many there were within the hour; said to run again only
        after it has run twice as long as the time before. One that ends before that: its last word stands, told again an hour on."""
        bot, run = await self.trading()
        bot.config = dataclasses.replace(bot.config, sim=False, preopen=dataclasses.replace(bot.config.preopen, enabled=True))
        made, waits = [], []

        def factory(owner):
            ctl, api, clock = tp.controller([tp.market()], PREOPEN_MARKETS="btc")
            ctl.owner.live_paused = lambda: "手动暂停"  # (it stands by: nothing to quote here)
            ctl.clock, ctl.ends = clock, asyncio.Event()
            clock.ms = bot.market.now

            async def on():
                ctl.alive = True
                await ctl.ends.wait()
                raise OSError("disk I/O error")
            ctl.run = on
            made.append(ctl)
            return ctl
        bot.preopen_factory, bot.preopen_retry = factory, lambda seconds, why: waits.append(seconds)

        async def ended() -> list[str]:
            before = len(bot.telegram.sent)
            made[-1].ends.set()
            await asyncio.sleep(0.01)
            await bot.drain_deliveries()
            return [text.partition("：")[0] for _, text in bot.telegram.sent[before:]]

        async def runs(minutes: float) -> list[tuple[float, str]]:
            later(bot, waits[-1])
            await bot.preopen_apply()
            return await over(bot, minutes)
        bot.preopen_start()
        self.assertEqual(await ended(), ["⚠️ 开盘前预挂模式异常停止"])
        self.assertEqual(await runs(3), [(2.0, "✅ 开盘前预挂已自动重新启动，到现在连续运行了 2 分钟")])
        self.assertEqual(await ended(), ["⚠️ 开盘前预挂模式异常停止（1 小时内第 2 次）"], "said to run since: told at once")
        self.assertEqual(await runs(3.5), [], "four minutes this time")
        self.assertEqual(await ended(), [], "not said to run since: the last word stands")
        self.assertEqual(await runs(9), [(8.0, "✅ 开盘前预挂已自动重新启动，到现在连续运行了 8 分钟")])
        self.assertEqual(await ended(), ["⚠️ 开盘前预挂模式异常停止（1 小时内第 4 次）"])
        self.assertEqual(waits, [45, 90, 180, 360])
        for _ in range(3):  # it ends at every start: nothing more within the hour of the last notice...
            later(bot, waits[-1])
            await bot.preopen_apply()
            await asyncio.sleep(0)
            self.assertEqual(await ended(), [])
        later(bot, 35 * MIN)
        await bot.preopen_apply()
        await asyncio.sleep(0)
        self.assertEqual(await ended(), ["⚠️ 开盘前预挂模式异常停止（1 小时内第 4 次）"], "...then once more, with the hour's count")
        # an hour in order: as at the first time
        later(bot, HOUR)
        self.assertEqual((await runs(3))[0][0], 2.0)
        self.assertEqual(await ended(), ["⚠️ 开盘前预挂模式异常停止"])
        await bot.preopen_stop("end", keep=True)
        for ctl in made:
            ctl.ledger.close()
        bot.store.close()

    async def test_the_mode_runs_again_and_no_chat_took_the_line(self):
        bot, run = await self.trading()
        bot.config = dataclasses.replace(bot.config, sim=False, preopen=dataclasses.replace(bot.config.preopen, enabled=True))
        bot.preopen = types.SimpleNamespace(alive=True, ledger=None, blocked=lambda: "关着")
        bot.stall_preopen = lambda now_ms: []
        bot.stall_mode_down("preopen:crash")
        bot.preopen_began, bot.telegram.down = time.monotonic() - 130, True
        self.assertEqual(await look(bot), [])
        self.assertIn("mode", bot.stall_told)
        bot.telegram.down = False
        self.assertEqual(await look(bot), ["✅ 开盘前预挂已自动重新启动，到现在连续运行了 2 分钟"])
        self.assertEqual((await look(bot), bot.stall_told), ([], {}))
        bot.preopen = None
        bot.store.close()

    # --- an operator's word to a mode that has no controller now ---------------------------------------------------------------------
    async def test_a_pause_or_resume_while_no_controller_could_be_made(self):
        """The mode is on, its start failed and is tried again: /preopen pause said the mode was off; a pause waits for the controller now.
        1.155.49: in the bot's own database too — the process gone before there is a controller, the next one's has it. A resume is not kept
        there: left behind by a deletion the disk never got, it undid a pause the ledger had since."""
        bot, run = await self.trading(fair=0.56)

        def waiting(paused=None):  # a word that waits, as this process keeps it (and none)
            bot.preopen_owed = {} if paused is None else {"paused": paused}
            bot.store.delete_keys([bot.PREOPEN_WORD])
            if paused:
                bot.store.put(bot.PREOPEN_WORD, {"paused": True})
        kept = lambda: bot.store.get(bot.PREOPEN_WORD)
        off = await bot.cmd_preopen(types.SimpleNamespace(args=["pause"]))
        self.assertTrue(off.startswith("开盘前预挂模式未启用（PREOPEN_15M=off）"), off)
        self.assertNotIn("预挂", await bot.live_cancel_command(["all"], bot.market.now))
        self.assertEqual((bot.preopen_owed, kept()), ({}, None), "off: nothing waits")
        bot.config = dataclasses.replace(bot.config, preopen=dataclasses.replace(bot.config.preopen, enabled=True))
        plain = await bot.cmd_preopen(types.SimpleNamespace(args=[]))
        self.assertTrue(plain.startswith("开盘前预挂模式开着，但现在没在跑（还没启动成功）"), plain)
        self.assertEqual(bot.preopen_owed, {})
        paused = "开盘前预挂现在没在跑（还没启动成功）：已记下暂停，启动后先不挂单"
        resumed = "开盘前预挂现在没在跑（还没启动成功）：已记下恢复，启动后照常挂单（在那之前机器人又重启的话，要再恢复一次）"
        self.assertEqual(await bot.cmd_preopen(types.SimpleNamespace(args=["pause"])), paused)
        self.assertEqual((bot.preopen_owed, kept()), ({"paused": True}, {"paused": True}))
        self.assertEqual(await bot.cmd_preopen(types.SimpleNamespace(args=["resume"])), resumed)
        self.assertEqual((bot.preopen_owed, kept()), ({"paused": False}, None))
        for word in ("all", "account"):
            waiting()
            said = await bot.live_cancel_command([word], bot.market.now)
            self.assertTrue(said.endswith("\n" + paused), said)
            self.assertEqual((bot.preopen_owed, kept()), ({"paused": True}, {"paused": True}), word)
        self.assertFalse(bot.live_cancel_failed(said), "nothing failed: no red on the page")
        # ...a database that does not take it says so, and a withdrawal's reply is no success over it
        why = mock.AsyncMock(return_value="数据库写入失败：disk full")
        with mock.patch.object(bot, "control_durable", why):
            for word, line in (("pause", "没有暂停的状态（会接着挂单）"), ("resume", "暂停的状态")):
                said = await bot.cmd_preopen(types.SimpleNamespace(args=[word]))
                self.assertTrue(said.startswith((paused if word == "pause" else resumed) + "\n⚠️"), said)
                self.assertIn(line, said)
                self.assertEqual("没有暂停的状态" in said, word == "pause", said)
            said = await bot.live_cancel_command(["all"], bot.market.now)
            self.assertIn(paused + "\n⚠️", said)
            self.assertTrue(bot.live_cancel_failed(said), "the next start may not know of it: red")
        self.assertEqual({call.kwargs["keys"] for call in why.await_args_list if call.kwargs.get("keys") == (bot.PREOPEN_WORD,)}, {(bot.PREOPEN_WORD,)})
        waiting()
        self.assertNotIn("预挂", await bot.live_cancel_command(["12345"], bot.market.now))
        self.assertEqual((bot.preopen_owed, kept()), ({}, None), "one order of the original strategy's: no pause")
        # what the last controller left (a loss line's trip its file never took) stays beside it
        trip = {P.LOSS_STOP_KEY: {"day": "2026-12-23", "pnl": -120.0}}
        bot.preopen_owed = dict(trip)
        self.assertEqual(await bot.cmd_preopen(types.SimpleNamespace(args=["pause"])), paused)
        self.assertEqual(bot.preopen_owed, {**trip, "paused": True})
        # the page's and /live's 恢复 lifts the pause that waits: this process's, one the last left, one a controller left owing (its file refused it)
        for here, stored in ((True, True), (False, True), (True, False)):
            waiting(True)
            if not here:
                bot.preopen_owed = {}
            if not stored:
                bot.store.delete_keys([bot.PREOPEN_WORD])
            said = await bot.live_action("resume", [], bot.market.now)
            self.assertTrue(said.startswith("▶️ 真实交易已恢复") and said.endswith("\n" + resumed), said)
            self.assertEqual((bot.preopen_owed, kept()), ({"paused": False}, None))
        # ...and with none waiting it says nothing of the mode and leaves nothing for its start (a pause on file is /preopen resume's to lift)
        waiting()
        said = await bot.live_action("resume", [], bot.market.now)
        self.assertTrue(said.startswith("▶️ 真实交易已恢复") and "预挂" not in said, said)
        self.assertEqual((bot.preopen_owed, kept()), ({}, None))
        ctl, api, clock = tp.controller([tp.market()], PREOPEN_MARKETS="btc")
        bot.preopen_factory = lambda owner: ctl
        for owed, here in ((True, True), (False, True), (None, True), (True, False), (None, False)):  # (here False: the last process's)
            before = ctl.manual_pause = not owed
            ctl.ledger.pause(before)
            ctl.stop.clear()
            waiting(owed)
            if not here:
                bot.preopen_owed = {}
                if owed is None:  # (a record of it that says no pause: no word at all)
                    bot.store.put(bot.PREOPEN_WORD, {"paused": False})

            async def idle():
                await ctl.stop.wait()
            ctl.run = idle
            bot.preopen_start()
            want = before if owed is None else owed
            self.assertEqual((ctl.manual_pause, ctl.ledger.pause(), bot.preopen_owed, kept()), (want, want, {}, None), (owed, here))
            with mock.patch.object(ctl.ledger, "close"):
                await bot.preopen_stop("end", keep=True)
        # a ledger that does not take the pause as the mode starts: the word stays until it does, or another is given
        waiting(True)
        ctl.ledger.pause(False)
        ctl.stop.clear()
        ctl.ledger.conn.execute("PRAGMA query_only=ON")
        bot.preopen_start()
        self.assertEqual((ctl.manual_pause, ctl.ledger.pause(), kept()), (True, False, {"paused": True}))
        await bot.cmd_preopen(types.SimpleNamespace(args=["resume"]))
        self.assertEqual((ctl.manual_pause, kept()), (False, None), "the last word, never an older one")
        ctl.ledger.conn.execute("PRAGMA query_only=OFF")
        await bot.cmd_preopen(types.SimpleNamespace(args=["pause"]))
        self.assertEqual((ctl.manual_pause, ctl.ledger.pause(), kept()), (True, True, None))
        with mock.patch.object(ctl.ledger, "close"):
            await bot.preopen_stop("end", keep=True)
        ctl.ledger.close()
        bot.store.close()

    async def test_a_start_that_failed_is_told_and_the_mode_running_again_too(self):
        """After a hand-over no controller could be made (preopen_start_failed): told, and once more when one runs — not while none does."""
        bot, run = await self.trading()
        bot.config = dataclasses.replace(bot.config, sim=False, preopen=dataclasses.replace(bot.config.preopen, enabled=True))
        asked = []
        bot.preopen_retry = lambda seconds, why: asked.append(why)

        async def nothing(until): pass
        bot.preopen_handed = types.SimpleNamespace(remove_unrecorded=nothing, stop_unknown=nothing)
        bot.preopen_left_said = lambda ctl: "本模式的挂单已撤"
        await bot.preopen_start_failed(OSError("disk I/O error"))
        await bot.drain_deliveries()
        self.assertEqual([text for _, text in bot.telegram.sent if text.startswith("⚠️")],
                         ["⚠️ 开盘前预挂模式重新启动失败：disk I/O error（本模式的挂单已撤，45 秒后自动再试）"], "LIVE_NOTIFY=off: told all the same")
        self.assertEqual(asked, ["重新启动失败：disk I/O error"])
        bot.preopen_began = time.monotonic() - 10 * MIN  # (the last one that ran: it stopped)
        for mode in (None, types.SimpleNamespace(alive=False, ledger=None, blocked=lambda: "")):
            bot.preopen = mode
            self.assertEqual(await over(bot, 5), [], "none runs yet")
        bot.preopen = types.SimpleNamespace(alive=True, ledger=None, blocked=lambda: "关着")
        bot.stall_preopen = lambda now_ms: []  # (its parts are asked elsewhere)
        self.assertEqual(await look(bot), ["✅ 开盘前预挂已自动重新启动，到现在连续运行了 20 分钟"])
        self.assertNotIn("mode", bot.stall_told)
        # said to run since: its next failed start is told however soon it comes
        before = len(bot.telegram.sent)
        await bot.preopen_start_failed(OSError("disk I/O error"))
        await bot.drain_deliveries()
        self.assertEqual([text.partition("：")[0] for _, text in bot.telegram.sent[before:]], ["⚠️ 开盘前预挂模式重新启动失败"])
        bot.preopen = None
        bot.store.close()

    async def test_the_modes_end_no_chat_took(self):
        """The notice of the end not delivered: kept (1.155.50; it was lost, and no line of a new start was said for it), sent once
        Telegram takes it — so the line of the new start has its beginning."""
        bot, run = await self.trading()
        bot.telegram.down = True
        bot.live_notify("⚠️ x", key="preopen:crash")
        bot.stall_mode_down("preopen:crash")
        self.assertIn("mode", bot.stall_told)
        await bot.drain_deliveries()
        self.assertIn("mode", bot.stall_told)
        self.assertEqual([row["text"] for row in bot.live_notes_kept[f"{ADMIN}:0"]["rows"]], ["⚠️ x"])
        # switched off meanwhile: nothing is waited for
        bot.telegram.down = False
        await look(bot)
        self.assertTrue(bot.telegram.sent[-1][1].startswith("📨 这几条当时没能发出去") and bot.telegram.sent[-1][1].endswith("　⚠️ x"), bot.telegram.sent[-1])
        bot.stall_mode_down("preopen:start")
        self.assertFalse(bot.config.preopen.enabled)
        self.assertEqual(await look(bot), [])
        self.assertNotIn("mode", bot.stall_told)
        bot.store.close()


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)  # (each part fails for hours here)
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(Watch))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("STALL_WATCH_OK")
