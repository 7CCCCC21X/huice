"""1.155.44 — the read-only audit's P2-007: /live cancel account withdraws by the bot's own records first, and says what it did.

- The command read the account's whole open list before anything else, and asked for a sign-in before that: with either not to be
  had the reply was an error, the model trader's orders all left resting, and not a word of the pre-open mode it had paused.
  Its own records' orders are withdrawn by their ids now, before any list is asked for; the account's list is read after them, for
  the orders nobody here has a record of.
- A part that fails (that list, the pre-open mode's withdrawal, the model trader's) is said in the reply beside what the others did.
- An order somebody here withdrew a moment ago, or placed since, is no stray for a list that still shows it.
- Requests that hang (Predict's sign-in: twelve seconds a try, each order's removal trying for itself) hold the pre-open mode's
  withdrawal back five seconds at the most; it used to be asked for after them, never once the command was cut off at ninety.
- 1.155.46, the tenth outside review. P1-003: whatever the command — all (the emergency stop's), account, one order's id — every order
  whose id is known is asked to be withdrawn before any list, one of unknown state with it: that one waited for the list under every
  form, "all" for every order. P1-004: each protocol's list is whole, or the reply says it is not; the pre-open mode's snapshot fills
  in the new protocol's only when that mode read it. OPT-001: the ids an answer names are gone through once, not again for every order
  on the account. OPT-003: "all" and "account" are no order's id — the pre-open mode's records are not looked through for one.
- 1.155.46 as well, two independent readings of it: a removal by its id that got no answer is asked for once more by the same command, not
  twice, and counted as what it is; with requests that hang the command ends in about a minute (it is cut off at a minute and a half): its
  first pass's removals the whole of what waits for them, a list after them waited for twelve seconds, a pass over it cut at forty-five.
  And a lock on the pre-open ledger gone within seconds is no pause that "没写进数据库", nor a stop that failed.

- 1.155.57, the outside audit of 12-30 (P1-01): not signed in is what a sign-in says as the command asks, not what the last one this process
  made said: with LIVE=off there was none, and one that failed at the start is made again a minute later.

Offline. Run: python tests/test_cancel_account.py
"""
import asyncio
import copy
import dataclasses
import pathlib
import sys
import time
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402
import test_preopen as TP  # noqa: E402  (its controller, market and Api stand-ins: a suite of its own, run only as __main__)

# test_trading's fakes (make_bot, FakeApi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, hsi, NOW, HSI_SLUG, world = T["make_bot"], T["hsi"], T["NOW"], T["HSI_SLUG"], T["world"]

SLOT = f"{HSI_SLUG}|up|挂"
NOT_LOOKED = "没有本地记录的挂单（手动单、旧版本留下的）这次没撤"


def stray(oid: str, digest: str = "0xmanual") -> dict:
    """An open order nobody here has a record of, as Predict's list shows it."""
    return {"id": oid, "status": "OPEN", "amount": str(100 * L.WEI), "amountFilled": "0", "market": {"id": "9999"}, "order": {"hash": digest}}


def wire(api) -> list[str]:
    """The account's requests as they go, in order: "remove 101" / "orders" (the whole list) / "orders+" (a bounded read)."""
    log: list[str] = []
    orders, remove = api.orders, api.remove_orders

    async def spy_orders(status="OPEN", **params):
        log.append("orders+" if params else "orders")
        return await orders(status, **params)

    async def spy_remove(ids):
        log.append("remove " + ",".join(sorted(ids)))
        return await remove(ids)
    api.orders, api.remove_orders = spy_orders, spy_remove
    return log


class Walked(list):
    """A list that counts how often it is gone through."""
    walks = 0

    def __iter__(self):
        self.walks += 1
        return super().__iter__()


class CountedId(str):
    """An order's id, counting how often one is looked up in (or put into) a set or a dict."""
    hashes = 0

    def __hash__(self):
        CountedId.hashes += 1
        return super().__hash__()


class Rows(dict):
    """The pre-open mode's records, noting which function goes through all of them."""
    def __init__(self, rows):
        super().__init__(rows)
        self.by: list[str] = []

    def values(self):
        self.by.append(sys._getframe(1).f_code.co_name)
        return super().values()


class CancelAccount(unittest.IsolatedAsyncioTestCase):
    ctl = None

    async def asyncTearDown(self):
        await self.close()

    async def close(self):
        if self.ctl is not None:
            for task in self.ctl.settling.values():
                task.cancel()
            await asyncio.gather(*self.ctl.settling.values(), return_exceptions=True)
            self.ctl.ledger.close()

    async def bot(self, order: bool = True, preopen: bool = False, **env):
        """A bot signed in, with one resting maker of the model trader's on the book (``order``) and — ``preopen`` — a pre-open controller
        with two windows of two orders each beside it (its own client and book)."""
        bot = make_bot(SIM_WAYS="maker", SIM_MAKER_MIN_BID="100", **env)
        await bot.live_prepare()
        self.api = bot.live.api
        world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)] if order else []
        if order:
            await bot.live_prefetch(NOW)
            await bot.sim_express("HSI")
            self.rec = bot.sim_trades()[SLOT]
            self.oid = str(self.rec["live"]["order_id"])
            self.assertEqual((self.rec["live"]["state"], sorted(self.api.open)), ("open", [self.oid]))
        if preopen:
            self.ctl, self.book, _ = TP.controller()
            self.pairs = await TP.PreopenTests.book_of(self, self.ctl, self.book, 2)
            self.ctl.alive = True
            bot.preopen = self.ctl
        return bot

    def list_down(self, error: Exception | None = None) -> None:
        """The account's open list cannot be read, whichever way it is asked for."""
        async def orders(status="OPEN", **params):
            raise error or m.RemoteError("HTTP 503: unavailable")
        self.api.orders = orders

    def quoted(self) -> list[str]:
        """The pre-open mode's orders on its book."""
        return sorted(row["id"] for row in self.book.rows.values() if row["status"] == "OPEN")

    # --- the list cannot be read ----------------------------------------------------------------------------------------------
    async def test_an_unreadable_list_leaves_no_order_of_its_own_resting(self):
        bot = await self.bot(preopen=True)
        self.api.open["778"] = stray("778")
        self.list_down()
        log = wire(self.api)
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(sorted(self.api.open), ["778"], "its own order off the book; the manual one could not be looked for")
        self.assertEqual(log[0], f"remove {self.oid}", "by its id, before any list is asked for")
        self.assertEqual(self.rec["live"]["state"], "done")
        head = text.split("\n")
        self.assertEqual(head[0], "❌ 策略挂单 1 笔：Predict 确认撤掉 1 笔；账户挂单列表没读到（HTTP 503: unavailable）：" + NOT_LOOKED + "，再发一次 /live cancel account")
        self.assertEqual(head[1:3], ["恒生指数 挂涨", "已请求撤销预挂单，预挂模式已暂停。"], "what was done, and that the pre-open mode is paused")
        self.assertTrue(self.ctl.manual_pause)
        self.assertEqual(self.quoted(), [], "and its orders withdrawn")
        self.assertTrue(bot.live_cancel_failed(text), "no green toast: the account was not looked at")

    async def test_a_list_that_hangs_holds_no_removal(self):
        bot = await self.bot()
        gate = asyncio.Event()

        async def orders(status="OPEN", **params):
            await gate.wait()
            raise m.RemoteError("timed out")
        self.api.orders = orders
        log = wire(self.api)
        task = asyncio.create_task(bot.live_cancel_command(["account"], NOW + 1_000))
        for _ in range(400):
            if "orders" in log or "orders+" in log or task.done():
                break
            await asyncio.sleep(0.005)
        self.assertEqual((log[0], sorted(self.api.open), task.done()), (f"remove {self.oid}", [], False), "withdrawn while the list is waited for")
        gate.set()
        text = await task
        self.assertTrue(text.startswith("❌ 策略挂单 1 笔：Predict 确认撤掉 1 笔；账户挂单列表没读到（timed out）"), text)

    async def test_the_page_says_it_was_not_a_success(self):
        bot = await self.bot(preopen=True)
        self.list_down()
        got = await bot.live_control("cancel", {"id": "account"})
        self.assertFalse(got["ok"])
        self.assertIn("Predict 确认撤掉 1 笔", got["message"])
        self.assertIn("已请求撤销预挂单，预挂模式已暂停。", got["message"])

    async def test_nothing_of_its_own_and_no_list(self):
        bot = await self.bot(order=False)
        self.list_down()
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(text, "❌ 本地记录里没有原策略的挂单；账户挂单列表没读到（HTTP 503: unavailable）：" + NOT_LOOKED + "，再发一次 /live cancel account")

    async def test_an_order_whose_removal_failed_is_asked_again_by_the_same_command(self):
        """The first request by its id got no answer: the pass over the records that follows sends a second one."""
        bot = await self.bot()
        remove, tries = self.api.remove_orders, []

        async def flaky(ids):
            tries.append(list(ids))
            if len(tries) == 1:
                raise m.RemoteError("timed out")
            return await remove(ids)
        self.api.remove_orders = flaky
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual((tries, sorted(self.api.open)), ([[self.oid], [self.oid]], []))
        self.assertTrue(text.startswith("✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔"), text)

    async def test_no_removal_answered_and_no_list(self):
        """Predict down altogether: nothing is said to be withdrawn, and the record goes on asking (cancelling, its cancel unsent)."""
        bot = await self.bot()
        self.list_down()

        async def down(ids):
            raise m.RemoteError("HTTP 503: unavailable")
        self.api.remove_orders = down
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(sorted(self.api.open), [self.oid])
        self.assertEqual((self.rec["live"]["state"], bool(self.rec["live"].get("cancel_sent"))), ("cancelling", False))
        self.assertEqual(text, "❌ 策略挂单 1 笔：Predict 确认撤掉 0 笔，1 笔撤单请求尚未发出（下一轮重试，额度仍占用），1 笔出错（HTTP 503: unavailable）；"
                               "账户挂单列表没读到（HTTP 503: unavailable）：" + NOT_LOOKED + "，再发一次 /live cancel account\n恒生指数 挂涨", "the list said once")

    # --- not signed in --------------------------------------------------------------------------------------------------------
    def refused(self, bot, error: Exception) -> None:
        """Not signed in, and a sign-in fails with ``error`` now."""
        async def ensure_auth(patient=False):
            raise error
        self.api.ensure_auth, bot.live.ready_error = ensure_auth, "尚未登录 Predict"
        self.assertFalse(bot.live.signed_in)

    async def test_not_signed_in_the_records_are_tried_and_the_rest_is_said(self):
        bot = await self.bot(preopen=True)
        self.api.open["778"] = stray("778")
        self.refused(bot, m.RemoteError("Predict 登录失败：HTTP 401"))
        log = wire(self.api)
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(sorted(self.api.open), ["778"])
        self.assertNotIn("orders", log, "the account's list is not asked for")
        self.assertTrue(text.startswith("❌ 策略挂单 1 笔：Predict 确认撤掉 1 笔；没登录上 Predict（Predict 登录失败：HTTP 401）：" + NOT_LOOKED
                                        + "，登录上后再发一次 /live cancel account\n恒生指数 挂涨\n"), text)
        self.assertIn("已请求撤销预挂单，预挂模式已暂停。", text)
        self.assertEqual(self.quoted(), [])
        self.assertTrue(bot.live_cancel_failed(text))

    async def test_not_signed_in_with_no_order_of_its_own(self):
        bot = await self.bot(order=False)
        self.refused(bot, m.RemoteError("Predict 登录失败：HTTP 401"))
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(text, "❌ 本地记录里没有原策略的挂单；没登录上 Predict（Predict 登录失败：HTTP 401）：" + NOT_LOOKED + "，登录上后再发一次 /live cancel account")

    async def test_a_sign_in_that_works_now_is_enough(self):
        """The mark is the last sign-in this process made for its steps: none with LIVE=off, or one that failed a moment ago."""
        for env, own in (({}, True), ({"LIVE": "off"}, False)):
            bot = await self.bot(order=own, **env)
            self.api.open["778"] = stray("778")
            bot.live.ready_error = "尚未登录 Predict"
            asked, real = [], self.api.ensure_auth

            async def ensure_auth(patient=False):
                asked.append(patient)
                return await real()
            self.api.ensure_auth = ensure_auth
            text = await bot.live_cancel_command(["account"], NOW + 1_000)
            self.assertEqual((self.api.open, asked.count(True)), ({}, 0), "a sign-in somebody waits for")
            self.assertTrue(asked)
            self.assertTrue(text.startswith(("✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔；" if own else "✅ ") + "账户上无记录的挂单 1 张：Predict 确认撤掉 1 张"), text)

    async def test_a_sign_in_that_hangs_is_waited_for_so_long(self):
        bot = await self.bot(order=False)
        self.api.open["778"] = stray("778")
        self.refused(bot, m.RemoteError("x"))
        self.api.ensure_auth = lambda patient=False: asyncio.sleep(30)
        bot.LIVE_CANCEL_SIGN_IN_S, began = 0.05, time.monotonic()
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(text, "❌ 本地记录里没有原策略的挂单；没登录上 Predict（没等到应答）：" + NOT_LOOKED + "，登录上后再发一次 /live cancel account")
        self.assertEqual(sorted(self.api.open), ["778"])

    async def test_signed_in_alone_is_enough(self):
        """The on-chain check of the account not done (a BNB node that times out): no new orders — the open list and the removals go
        through Predict's API, and are not refused for it."""
        bot = await self.bot()
        self.api.open["778"] = stray("778")
        bot.live.account_error, bot.live.account_checked = "无法在链上核对 PREDICT_ACCOUNT 的控制钥匙：timed out", False
        self.assertEqual((bot.live.ready, bot.live.signed_in), (False, True))
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(self.api.open, {})
        self.assertTrue(text.startswith("✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔；账户上无记录的挂单 1 张：Predict 确认撤掉 1 张"), text)

    # --- a part that fails ----------------------------------------------------------------------------------------------------
    async def test_an_error_in_the_model_traders_part_is_said_and_the_pre_open_mode_withdrawn(self):
        for word in ("account", "all"):
            bot = await self.bot(preopen=True)

            async def broken(words, now_ms):
                raise RuntimeError("boom")
            bot._live_cancel_command = broken
            with self.assertLogs(L.LOG, "ERROR"):
                text = await bot.live_cancel_command([word], NOW + 1_000)
            self.assertTrue(text.startswith("❌ 原策略的撤单中途出错（boom），可能没撤完：/live 看还有没有挂着的，再发一次\n已请求撤销预挂单，预挂模式已暂停。"), text)
            self.assertEqual(self.quoted(), [], word)
            self.assertTrue(bot.live_cancel_failed(text))
            await self.asyncTearDown()
            self.ctl = None

    async def test_an_error_in_the_model_traders_part_with_no_pre_open_mode_running(self):
        """The mode switched on but not running (its start failed) and the mode off: the reply names the error the same way."""
        said = "❌ 原策略的撤单中途出错（boom），可能没撤完：/live 看还有没有挂着的，再发一次"

        async def broken(words, now_ms):
            raise RuntimeError("boom")
        for enabled in (True, False):
            bot = await self.bot(order=False)
            self.assertIsNone(getattr(bot, "preopen", None))
            bot.config = dataclasses.replace(bot.config, preopen=dataclasses.replace(bot.config.preopen, enabled=enabled))
            bot._live_cancel_command = broken
            with self.assertLogs(L.LOG, "ERROR"):
                text = await bot.live_cancel_command(["account"], NOW + 1_000)
            self.assertEqual(text, said + ("\n开盘前预挂现在没在跑（还没启动成功）：已记下暂停，启动后先不挂单" if enabled else ""), enabled)
            self.assertTrue(bot.live_cancel_failed(text))

    async def test_an_error_in_the_pre_open_part_is_said_beside_what_was_done(self):
        bot = await self.bot(preopen=True)

        async def broken(why):
            raise RuntimeError("ledger gone")

        def no_status():
            raise AssertionError("the whole /preopen page is not part of the answer (1.155.50)")
        self.ctl.withdraw_all, self.ctl.status = broken, no_status
        for alive, goes_on in ((True, "本模式的撤单循环接着撤"), (False, "再发一次")):
            self.ctl.alive = alive
            with self.assertLogs(L.LOG, "ERROR"):
                text = await bot.live_cancel_command(["account"], NOW + 1_000)
            self.assertIn(f"已请求撤销预挂单，预挂模式已暂停。\n预挂单没撤成（ledger gone）：{goes_on}\n预挂的详情：/preopen；恢复预挂：/preopen resume", text)
            self.assertTrue(bot.live_cancel_failed(text))
        self.assertEqual(sorted(self.api.open), [], "the model trader's order was withdrawn")

    async def test_an_error_in_the_accounts_part_leaves_the_records_word(self):
        bot = await self.bot()
        self.api.open["778"] = stray("778")

        async def broken(*a, **k):
            raise RuntimeError("boom")
        bot.live_remove_unrecorded = broken
        with self.assertLogs(L.LOG, "ERROR"):
            text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(text, "❌ 策略挂单 1 笔：Predict 确认撤掉 1 笔；撤账户上没有本地记录的挂单时出错（boom），可能没撤完，再发一次 /live cancel account\n恒生指数 挂涨")
        with self.assertLogs(L.LOG, "ERROR"):  # (nothing of its own left)
            text = await bot.live_cancel_command(["account"], NOW + 2_000)
        self.assertEqual(text, "❌ 本地记录里没有原策略的挂单；撤账户上没有本地记录的挂单时出错（boom），可能没撤完，再发一次 /live cancel account")

    async def test_an_error_in_the_pre_open_ledger_holds_back_no_order_of_the_model_traders(self):
        """The ids left to the pre-open mode cannot be told: the model trader's order is withdrawn all the same, and nothing else is —
        an order of that mode's could be taken for a stray."""
        bot = await self.bot(preopen=True)
        self.api.open["778"] = stray("778")

        def broken():
            raise RuntimeError("ledger gone")
        self.ctl.following = broken
        with self.assertLogs(L.LOG, "ERROR"):
            text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(sorted(self.api.open), ["778"])
        self.assertTrue(text.startswith("❌ 策略挂单 1 笔：Predict 确认撤掉 1 笔；撤账户上没有本地记录的挂单时出错（ledger gone），可能没撤完"), text)

    # --- the list read: its own first, the rest by it -------------------------------------------------------------------------
    async def test_its_own_first_then_the_accounts_other_orders(self):
        bot = await self.bot()
        self.api.open["778"] = stray("778")
        log = wire(self.api)
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(log, [f"remove {self.oid}", "orders", "remove 778"])
        self.assertEqual(self.api.open, {})
        self.assertEqual(text, "✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔；账户上无记录的挂单 1 张：Predict 确认撤掉 1 张\n恒生指数 挂涨")
        self.assertFalse(bot.live_cancel_failed(text))

    async def test_a_stray_predict_says_nothing_of_is_no_success(self):
        bot = await self.bot()
        self.api.open["778"] = stray("778")
        remove = self.api.remove_orders

        async def silent(ids):  # (its answer names the bot's own order alone)
            return await remove(ids) if "778" not in ids else {"removed": [], "noop": []}
        self.api.remove_orders = silent
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(sorted(self.api.open), ["778"])
        self.assertEqual(text, "❌ 策略挂单 1 笔：Predict 确认撤掉 1 笔；账户上无记录的挂单 1 张：Predict 确认撤掉 0 张，1 张没撤成（Predict 的应答里没有它们），"
                               "再发一次 /live cancel account\n恒生指数 挂涨", "said once")
        self.assertTrue(bot.live_cancel_failed(text))

    async def test_nothing_on_the_account(self):
        bot = await self.bot(order=False)
        self.assertEqual(await bot.live_cancel_command(["account"], NOW + 1_000), "没有真实挂单可撤。")

    async def test_a_list_that_lags_names_no_stray(self):
        """The list still shows the order this command has just withdrawn, one the rule taker withdrew beside it, one that taker has
        placed since, and the pre-open mode's: all of them somebody's here — not sent again, not said to be orders without a record."""
        bot = await self.bot(preopen=True)
        shown = [copy.deepcopy(self.api.open[self.oid]), stray("9200", "0xrule"), stray("9300", "0xlater"), stray("0u", "0x0000up"), stray("778")]
        self.api.open["778"] = stray("778")
        rule = {"state": "open", "id": "9200", "hash": "0xrule", "shares": 10, "limit": 0.5}
        recs = {"w|on": {"mode": "on", "slug": "w", "orders": [rule]}}

        async def lagging(status="OPEN", **params):
            rule.update(removed=NOW, state="cancelling")  # (the taker's own removal confirmed while the list is read, its next order out)
            recs["x|on"] = {"mode": "on", "slug": "x", "orders": [{"state": "open", "id": "9300", "hash": "0xlater", "shares": 10, "limit": 0.5}]}
            self.api.orders_complete = True
            return copy.deepcopy(shown)
        self.api.orders = lagging

        async def withdraw_all(why):
            return "规则吃单：撤掉 1 张。"
        bot.rules = types.SimpleNamespace(withdraw_all=withdraw_all, running=False, recs=recs)
        log = wire(self.api)
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(log, [f"remove {self.oid}", "orders", "remove 778"])
        self.assertTrue(text.startswith("✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔；账户上无记录的挂单 1 张：Predict 确认撤掉 1 张\n"), text)

    async def test_an_order_placed_since_is_no_stray(self):
        """The slot just freed is quoted again while the list is read: that order has a record of its own — by its id, or, its answer
        still on the way, by the hash it was signed with — and stays."""
        for state, listed_by in (("open", "id"), ("placing", "hash")):
            bot = await self.bot()
            fresh = copy.deepcopy(self.rec)
            fresh["live"].update(state=state, order_id="900" if state == "open" else None, hash="0xFRESH", events=[])

            async def orders(status="OPEN", **params):
                bot.sim_rekey(SLOT, self.rec)
                bot.sim_save([(SLOT, fresh)])
                self.api.open["900"] = stray("900", "0xfresh" if listed_by == "hash" else "")
                self.api.orders_complete = True
                return [dict(r) for r in self.api.open.values()]
            self.api.orders = orders
            text = await bot.live_cancel_command(["account"], NOW + 1_000)
            self.assertEqual(sorted(self.api.open), ["900"], state)
            self.assertIs(bot.sim_trades()[SLOT], fresh)
            self.assertEqual(text, "✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔\n恒生指数 挂涨", "its own one, not the fresh order at its key")

    async def test_its_own_order_without_an_id_goes_by_the_one_the_list_gives(self):
        """A record whose order's answer was lost (unknown, its hash alone known) and that no read by the hash finds yet: the account's
        list, read after those, names it — withdrawn by that id, as before, not passed over as an order somebody has a record of."""
        bot = await self.bot()
        row = self.api.open[self.oid]
        self.rec["live"].update(state="unknown", order_id=None, hash=row["order"]["hash"])
        bot.sim_save([(SLOT, self.rec)])

        async def orders(status="OPEN", **params):
            self.api.orders_complete = True
            return [] if params else [dict(r) for r in self.api.open.values()]  # (the bounded read, a moment before: Predict's lags)

        async def order(oid, hash_=""):
            return None
        self.api.orders, self.api.order = orders, order
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(self.api.open, {})
        self.assertIn("；账户上无记录的挂单 1 张：Predict 确认撤掉 1 张", text)

    async def test_an_ended_records_order_still_listed_is_a_stray_as_before(self):
        bot = await self.bot()
        self.rec["live"]["state"] = "done"
        self.rec["status"] = "cancelled"
        bot.sim_save([(SLOT, self.rec)])
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(self.api.open, {})
        self.assertEqual(text, "✅ 账户上无记录的挂单 1 张：Predict 确认撤掉 1 张")

    # --- the pre-open mode's snapshot of the account, and the new protocol's list ---------------------------------------------
    async def test_the_snapshot_stands_in_for_a_list_not_read(self):
        bot = await self.bot(preopen=True)
        self.api.open.update({"778": stray("778"), "0u": stray("0u", "0x0000up")})
        self.list_down()
        self.ctl.account_rows, self.ctl.account_at = [stray("778"), stray("0u", "0x0000up"), copy.deepcopy(self.api.open[self.oid])], NOW - 30_000
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(sorted(self.api.open), ["0u"], "the manual order by the snapshot; the pre-open mode's left to it")
        self.assertIn("账户上无记录的挂单 1 张（其中 1 张是按预挂 31 秒前的账户快照补上的）：Predict 确认撤掉 1 张", text)
        self.assertIn("账户挂单列表没读到（HTTP 503: unavailable）：没有本地记录的挂单只按预挂 31 秒前的账户快照找，之后挂上的可能没撤到，再发一次 /live cancel account", text)
        self.assertTrue(text.startswith("❌ 策略挂单 1 笔：Predict 确认撤掉 1 笔"), text)

    async def test_a_snapshot_read_since_the_command_began_counts(self):
        """The requests before the account's list take their time: a snapshot the pre-open mode reads meanwhile is the newest there is
        (its stamp is later than the command's start: that once read as none)."""
        bot = await self.bot(preopen=True)
        self.api.open["778"] = stray("778")
        remove = self.api.remove_orders

        async def slow(ids):
            await asyncio.sleep(0.06)
            self.ctl.account_rows, self.ctl.account_at = [stray("778")], NOW + 1_000 + 40
            return await remove(ids)
        self.api.remove_orders = slow

        async def cut(status="OPEN", **params):
            self.api.orders_complete = False
            return []
        self.api.orders = cut
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(sorted(self.api.open), [])
        self.assertTrue(text.startswith("✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔；账户上无记录的挂单 1 张（其中 1 张是按预挂 0 秒前的账户快照补上的）"), text)

    async def test_the_new_protocols_list_is_read_without_the_old_one(self):
        """/v1's list not read, /v2's read: the new protocol's strays are withdrawn, and the reply says which list was not read. Neither
        read: both are named."""
        bot = await self.bot(order=False)
        self.list_down()
        row = {"id": "7310000000000000123", "hash": "0x" + "ab" * 32, "marketId": 5001, "positionId": str((7 << 16) | 1), "side": "BID",
               "price": str(45 * L.WEI // 100), "amount": str(100 * L.WEI), "amountFilled": "0", "amountRemaining": str(100 * L.WEI), "status": "OPEN"}
        gone: list[str] = []

        async def predict_orders(status="OPEN", max_pages=None):
            self.api.predict_orders_complete = True
            return [] if gone else [dict(row)]

        async def remove_predict_orders(ids):
            gone.extend(ids)
            return {"removed": list(ids), "noop": [], "rejected": [], "pending": []}
        self.api.predict_orders, self.api.remove_predict_orders = predict_orders, remove_predict_orders
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(gone, ["7310000000000000123"])
        self.assertTrue(text.startswith("❌ 账户上无记录的挂单 1 张：Predict 确认撤掉 1 张；账户挂单列表没读到（HTTP 503: unavailable）"), text)
        text = await bot.live_cancel_command(["account"], NOW + 2_000)
        self.assertTrue(text.startswith("❌ 读到的挂单里没有要撤的，但账户挂单列表没读到（HTTP 503: unavailable）"), text)

        async def down(status="OPEN", max_pages=None):
            raise m.RemoteError("HTTP 500: v2")
        self.api.predict_orders = down
        text = await bot.live_cancel_command(["account"], NOW + 3_000)
        self.assertTrue(text.startswith("❌ 本地记录里没有原策略的挂单；账户挂单列表没读到（HTTP 503: unavailable）"), text)
        self.assertIn("；新协议（/v2）的挂单列表没读到（HTTP 500: v2）", text)

    # --- each protocol's list whole, or said not to be (1.155.46, the tenth outside review, P1-004) -------------------------------
    def new_protocol(self, *ids, listed=None, error=None):
        """The new protocol's orders ``ids`` resting; its list gives the first ``listed`` of them and says it was cut (None: all of
        them, whole; ``error``: it cannot be read). The rows, as the pre-open mode's snapshot holds them."""
        import preopen as P
        def row(oid):
            return {"id": oid, "hash": "0x" + oid[-2:] * 32, "marketId": 5001, "positionId": str((7 << 16) | 1), "side": "BID", "status": "OPEN",
                    "price": str(45 * L.WEI // 100), "amount": str(100 * L.WEI), "amountFilled": "0", "amountRemaining": str(100 * L.WEI)}
        self.resting = {oid: row(oid) for oid in ids}

        async def predict_orders(status="OPEN", max_pages=None):
            if error is not None:
                raise error
            self.api.predict_orders_complete = listed is None
            return [dict(r) for r in list(self.resting.values())[:listed]]

        async def remove_predict_orders(asked):
            gone = [i for i in asked if self.resting.pop(i, None)]
            return {"removed": gone, "noop": [i for i in asked if i not in gone], "rejected": [], "pending": []}
        self.api.predict_orders, self.api.remove_predict_orders = predict_orders, remove_predict_orders
        return [P.v2_row(row(oid)) for oid in ids]

    def snapshot(self, rows, v2: bool, age_s: int = 5):
        self.ctl.account_rows, self.ctl.account_at, self.ctl.account_v2 = rows, NOW + 1_000 - age_s * 1000, v2

    async def test_a_snapshot_of_the_old_protocol_fills_in_nothing_of_the_new(self):
        """The review's case: /v2's list stops short of its second order; the pre-open mode's snapshot, five seconds old, never read
        /v2 (its switch off, no record of that protocol). It was taken for the whole account: "✅ … 确认撤掉 1 张", the other resting."""
        bot = await self.bot(order=False, preopen=True)
        self.new_protocol("901", "902", listed=1)
        self.snapshot([], v2=False)
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(sorted(self.resting), ["902"])
        self.assertTrue(text.startswith("❌ 账户上无记录的挂单 1 张：Predict 确认撤掉 1 张；新协议（/v2）的挂单列表没读完整，这次只读到前 1 张："
                                        "排在后面的没有撤到，再发一次 /live cancel account"), text)
        self.assertTrue(bot.live_cancel_failed(text), "no green toast")
        text = await bot.live_cancel_command(["account"], NOW + 2_000)
        self.assertEqual(self.resting, {}, "sent once more, the next one is on the list")

    async def test_a_snapshot_that_read_the_new_protocol_fills_it_in(self):
        bot = await self.bot(order=False, preopen=True)
        self.snapshot(self.new_protocol("901", "902", listed=1), v2=True)
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(self.resting, {})
        self.assertTrue(text.startswith("✅ 账户上无记录的挂单 2 张（其中 1 张是按预挂 5 秒前的账户快照补上的）：Predict 确认撤掉 2 张"), text)

    async def test_the_new_protocols_list_not_read_the_snapshot_that_has_it(self):
        bot = await self.bot(order=False, preopen=True)
        rows = self.new_protocol("901", "902", error=m.RemoteError("HTTP 500: v2"))
        self.snapshot(rows, v2=True)
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(self.resting, {})
        self.assertTrue(text.startswith("❌ 账户上无记录的挂单 2 张（其中 2 张是按预挂 5 秒前的账户快照补上的）：Predict 确认撤掉 2 张；"
                                        "新协议（/v2）的挂单列表没读到（HTTP 500: v2）：那边没有记录的挂单只按预挂 5 秒前的账户快照找，"
                                        "之后挂上的可能没撤到，再发一次 /live cancel account"), text)

    async def test_each_list_is_judged_by_itself(self):
        """/v1's list cut beside the pre-open mode's thousands, /v2's whole: the snapshot fills in the old protocol's alone — an order of
        the new one that only the snapshot still names has gone since. Both cut: the snapshot has the one, the reply says the other.
        No snapshot at all: both said."""
        async def cut(status="OPEN", **params):
            self.api.orders_complete = False
            return []
        bot = await self.bot(order=False, preopen=True)
        self.api.open["778"], self.api.orders = stray("778"), cut
        rows = self.new_protocol("901")
        gone = self.new_protocol("905") and rows  # (901 has gone since the snapshot: /v2's list, whole, holds 905 alone)
        self.snapshot([stray("778"), *gone], v2=True)
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual((self.api.open, self.resting), ({}, {}))
        self.assertTrue(text.startswith("✅ 账户上无记录的挂单 2 张（其中 1 张是按预挂 5 秒前的账户快照补上的）：Predict 确认撤掉 2 张"), text)
        bot = await self.bot(order=False, preopen=True)
        self.api.open["778"], self.api.orders = stray("778"), cut
        self.new_protocol("901", "902", listed=1)
        self.snapshot([stray("778")], v2=False)
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual((self.api.open, sorted(self.resting)), ({}, ["902"]))
        self.assertTrue(text.startswith("❌ 账户上无记录的挂单 2 张（其中 1 张是按预挂 5 秒前的账户快照补上的）：Predict 确认撤掉 2 张；新协议（/v2）的挂单列表没读完整"), text)
        self.assertNotIn("账户挂单太多", text, "/v1's part is filled in")
        self.api.open["778"] = stray("778")
        self.new_protocol("901", "902", listed=1)
        self.ctl.account_at = 0
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertIn("；账户挂单太多，这次只读到前 0 张", text)
        self.assertIn("；新协议（/v2）的挂单列表没读完整，这次只读到前 1 张", text)

    # --- requests that hang -----------------------------------------------------------------------------------------------------
    async def test_the_pre_open_mode_does_not_wait_for_requests_that_hang(self):
        """/live cancel account, /live cancel all, the emergency stop: the model trader's part is given its time, then the pre-open mode's
        orders go beside it; the reply waits for both and reads as ever."""
        for words in (["account"], ["all"]):
            with self.subTest(words[0]):
                bot = await self.bot(preopen=True)
                gate, remove = asyncio.Event(), self.api.remove_orders

                async def hangs(ids):
                    await gate.wait()
                    return await remove(ids)
                self.api.remove_orders = hangs
                bot.LIVE_CANCEL_OWN_S = 0.3
                began = asyncio.get_running_loop().time()
                task = asyncio.create_task(bot.live_cancel_command(words, NOW + 1_000))
                for _ in range(400):
                    if not self.quoted() or task.done():
                        break
                    await asyncio.sleep(0.005)
                took = asyncio.get_running_loop().time() - began
                self.assertEqual((self.quoted(), task.done(), sorted(self.api.open)), ([], False, [self.oid]))
                self.assertGreater(took, 0.25, "the model trader's few first, as ever")
                gate.set()
                text = await task
                self.assertEqual(sorted(self.api.open), [])
                self.assertEqual(text.split("\n")[:3], ["✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔", "恒生指数 挂涨", "已请求撤销预挂单，预挂模式已暂停。"])
                await self.asyncTearDown()
                self.ctl = None

    async def test_a_command_cut_off_leaves_no_part_of_it_running(self):
        self.assertEqual((L.LiveBot.LIVE_CANCEL_OWN_S, L.LiveBot.LIVE_CANCEL_SIGN_IN_S), (5.0, 10.0))
        for own_s in (0.05, 30.0):  # (cut off with the pre-open mode's orders gone too, and while the model trader's part is still given its time)
            with self.subTest(own_s):
                bot = await self.bot(preopen=True)
                ended, quoted = [], self.quoted()

                async def hangs(ids):
                    try:
                        await asyncio.Event().wait()
                    finally:
                        ended.append(ids)
                self.api.remove_orders = hangs
                bot.LIVE_CANCEL_OWN_S = own_s
                with self.assertRaises(asyncio.TimeoutError):
                    await asyncio.wait_for(bot.live_cancel_command(["account"], NOW + 1_000), 0.5)
                await asyncio.sleep(0.02)
                self.assertEqual((ended, self.quoted()), ([[self.oid]], [] if own_s < 0.5 else quoted))
                self.assertFalse([t for t in asyncio.all_tasks() if t.get_name() == "live-cancel-own"])
                await self.asyncTearDown()
                self.ctl = None

    async def test_one_command_signs_in_for_ten_seconds_at_the_most(self):
        """Every request of the command signed in for itself, one after the other. Past its time none asks again, each failing with the
        last try's words; a try under way is finished, and nobody else's requests are held to it."""
        api = L.PredictApi("https://api.predict.fun/v1", "k", types.SimpleNamespace(maker="0x" + "11" * 20))
        clock, tries = [1000.0], []

        async def sign_in():
            tries.append(clock[0])
            clock[0] += took
            raise m.RemoteError(f"timed out {len(tries)}")
        api._sign_in = sign_in
        real, L.time = L.time, types.SimpleNamespace(**{**vars(L.time), "monotonic": lambda: clock[0]})
        self.addCleanup(setattr, L, "time", real)

        async def request():
            try:
                await api.ensure_auth()
            except m.RemoteError as error:
                return str(error)
        seen = {}

        async def command(words, now_ms):
            seen["mark"] = dict(L.SIGN_IN_TRIES.get())
            return "|".join(await asyncio.gather(*(request() for _ in range(4))))
        bot = await self.bot(order=False)
        bot._live_cancel_command = command
        took = 12.0
        self.assertEqual(await bot.live_cancel_own(["account"], NOW), "|".join(["timed out 1"] * 4))
        self.assertEqual((tries, seen["mark"]), ([1000.0], {"until": 1010.0, "error": None}))
        took = 4.0  # (failing sooner: asked again as before, until the time is up)
        self.assertEqual(await bot.live_cancel_own(["account"], NOW), "timed out 2|timed out 3|timed out 4|timed out 4")
        self.assertIsNone(L.SIGN_IN_TRIES.get(), "the command's own")
        self.assertEqual([await request(), await request()], ["timed out 5", "timed out 6"], "nobody else's")

    async def test_its_lists_are_reads_a_withdrawal_waits_on(self):
        """1.155.47: after a sign-in that failed, what can wait asks for no other for some seconds. Not the account's two lists: the orders
        on them are withdrawn once they are read (READ_URGENT), so they ask for a sign-in themselves."""
        bot = await self.bot(order=False)
        self.new_protocol("7310000000000000123")
        self.api.open = {"900": stray("900")}
        asked = []

        def spied(name):
            real = getattr(self.api, name)

            async def read(status="OPEN", *args, **params):
                asked.append((name, L.READ_URGENT.get()))
                return await real(status, *args, **params)
            setattr(self.api, name, read)
        spied("orders")
        spied("predict_orders")
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual((sorted(asked)[:2], self.resting, self.api.open), ([("orders", True), ("predict_orders", True)], {}, {}), text)
        self.assertEqual((all(urgent for _, urgent in asked), L.READ_URGENT.get()), (True, False), asked)

    # --- whatever the command: by the ids first (1.155.46, the tenth outside review, P1-003) ------------------------------------
    def list_hangs(self) -> asyncio.Event:
        """The account's open list does not answer until the event is set (then it times out)."""
        gate = asyncio.Event()

        async def orders(status="OPEN", **params):
            await gate.wait()
            raise m.RemoteError("timed out")
        self.api.orders = orders
        return gate

    async def lost(self, **env):
        """A bot whose order was withdrawn, the removal not confirmed: its record of unknown state, the order still on the book."""
        bot = await self.bot(**env)
        self.rec["live"].update(state="unknown", cancel_sent=NOW, cancel_confirmed=False, events=[])
        self.rec["status"] = "cancelled"
        bot.sim_save([(SLOT, self.rec)])
        return bot

    async def test_an_order_of_unknown_state_goes_by_its_id_before_any_list(self):
        for word in ("account", "all", "its id"):
            bot = await self.lost()
            gate = self.list_hangs()
            log = wire(self.api)
            task = asyncio.create_task(bot.live_cancel_command([self.oid if word == "its id" else word], NOW + 1_000))
            for _ in range(400):
                if task.done() or "orders" in log or "orders+" in log:
                    break
                await asyncio.sleep(0.005)
            self.assertEqual((log[0], self.api.open), (f"remove {self.oid}", {}), word)
            self.assertEqual(self.rec["live"]["state"], "done", word)
            self.assertEqual([e["what"] for e in self.rec["live"]["events"]].count("管理员撤单：状态未知、有订单号的订单，按订单号直接撤"), 1, word)
            self.assertEqual(task.done(), word != "account", "answered: nothing of its own is left to look for on that list")
            self.assertEqual(log[1:], ["orders"] if word == "account" else [], word)
            gate.set()
            text = await task
            said = "策略挂单 1 笔（其中 1 笔之前已在撤单、撤单未获确认或状态未知）：Predict 确认撤掉 1 笔"
            if word == "account":
                self.assertTrue(text.startswith(f"❌ {said}；账户挂单列表没读到（timed out）"), text)
            else:
                self.assertEqual(text, f"✅ {said}\n恒生指数 挂涨")

    async def test_the_stop_waits_for_no_list(self):
        """The emergency stop (and the page's 撤掉本策略全部挂单), Predict's list not answering: the order is off the book and the stop
        answers — it waited for that list before it asked for a single removal."""
        for action, data in (("stop", {}), ("cancel", {"id": "all"})):
            bot = await self.bot()
            gate = self.list_hangs()
            log = wire(self.api)
            got = await asyncio.wait_for(bot.live_control(action, data), 20)
            self.assertEqual((log, self.api.open), ([f"remove {self.oid}"], {}), action)
            self.assertTrue(got["ok"], got)
            self.assertIn("✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔\n恒生指数 挂涨", got["message"])
            self.assertNotIn("读取失败", got["message"], "no list was needed: none is said to be missing")
            gate.set()

    async def test_one_predict_does_not_confirm_is_looked_for_on_the_list(self):
        """Asked for by its id, Predict has "nothing to remove" and does not know the order (its reads lag): the list, read next, shows
        it resting — asked for once more, by the same command."""
        for word in ("account", "all"):
            bot = await self.lost()
            remove, order, n = self.api.remove_orders, self.api.order, []

            async def early(ids):
                n.append(ids)
                return await remove(ids) if len(n) > 1 else {"removed": [], "noop": list(ids)}

            async def not_yet(oid, hash_=""):
                return await order(oid, hash_) if len(n) > 1 else None
            self.api.remove_orders, self.api.order = early, not_yet
            log = wire(self.api)
            text = await bot.live_cancel_command([word], NOW + 1_000)
            sent = [i for i, line in enumerate(log) if line == f"remove {self.oid}"]
            self.assertEqual((sent[0], len(sent)), (0, 2), f"{word}: {log}")
            self.assertTrue(all(line == "orders+" for line in log[1:sent[1]]) and sent[1] > 1, f"{word}, the list between the two: {log}")
            self.assertEqual((self.api.open, self.rec["live"]["state"]), ({}, "done"), word)
            self.assertTrue(text.startswith("✅ 策略挂单 1 笔（其中 1 笔之前已在撤单、撤单未获确认或状态未知）：Predict 确认撤掉 1 笔"), text)

    async def test_one_predict_knows_nothing_of_is_asked_for_once_and_named(self):
        bot = await self.lost()
        self.api.open.clear()

        async def nothing(ids):
            return {"removed": [], "noop": list(ids)}

        async def order(oid, hash_=""):
            return None
        self.api.remove_orders, self.api.order = nothing, order
        log = wire(self.api)
        text = await bot.live_cancel_command(["all"], NOW + 1_000)
        self.assertEqual(log, [f"remove {self.oid}", "orders+"], "one removal")
        self.assertEqual(self.rec["live"]["state"], "unknown")
        self.assertTrue(text.startswith("❌ 策略挂单 1 笔") and "，1 笔状态未知（下单或撤单是否生效未知" in text, text)

    async def test_one_with_no_id_is_looked_for_first(self):
        """Predict never gave it an id: nothing to ask by, nothing said of one — the list, by its hash, names it, and it goes by that."""
        bot = await self.lost()
        self.rec["live"].update(order_id=None)
        self.assertTrue(self.rec["live"].get("hash"))
        bot.sim_save([(SLOT, self.rec)])
        log = wire(self.api)
        text = await bot.live_cancel_command(["all"], NOW + 1_000)
        self.assertEqual((log[0], log[-1], self.api.open), ("orders+", f"remove {self.oid}", {}), log)
        events = [e["what"] for e in self.rec["live"]["events"]]
        self.assertFalse([what for what in events if "按订单号直接撤" in what], events)
        self.assertTrue([what for what in events if "又找到了" in what], events)
        self.assertTrue(text.startswith("✅ 策略挂单 1 笔"), text)

    async def test_a_request_already_out_is_left_to_its_path(self):
        """Its removal on its way on another path: none beside it; that one through and the order still unknown, it is asked for after
        the list. Its placement still on its way: none at all — the answer withdraws it."""
        bot = await self.lost()
        bot.live_cancels.add(self.oid)
        real, held = self.api.orders, []

        async def orders(status="OPEN", **params):
            held.append((self.rec["live"]["state"], [e["what"] for e in self.rec["live"]["events"]]))
            bot.live_cancels.discard(self.oid)
            await real(status, **params)
            return []

        async def order(oid, hash_=""):
            return None
        self.api.orders, self.api.order = orders, order
        log = wire(self.api)
        await bot.live_cancel_command(["all"], NOW + 1_000)
        self.assertEqual(log, ["orders+", f"remove {self.oid}"], "after the list, the other path's request gone")
        self.assertEqual((held, self.api.open), ([("unknown", [])], {}), "its record as that path has it, until then")
        bot = await self.lost()
        self.api.order = order
        bot.live_placing.add(SLOT)
        log = wire(self.api)

        async def empty(status="OPEN", **params):
            log.append("orders+")
            return []
        self.api.orders = empty
        text = await bot.live_cancel_command(["all"], NOW + 1_000)
        self.assertEqual((log, sorted(self.api.open), self.rec["live"]["state"]), (["orders+"], [self.oid], "unknown"))
        self.assertIn("1 笔状态未知", text)

    async def test_cancel_all_asks_for_the_strategys_orders_alone(self):
        bot = await self.bot()
        self.api.open["778"] = stray("778")
        log = wire(self.api)
        text = await bot.live_cancel_command(["all"], NOW + 1_000)
        self.assertEqual(log, [f"remove {self.oid}"], "by its id, no list read")
        self.assertEqual(sorted(self.api.open), ["778"], "the strategy's orders alone")
        self.assertEqual(text, "✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔\n恒生指数 挂涨")
        self.assertEqual(await bot.live_cancel_command(["all"], NOW + 2_000), "没有真实挂单可撤。")
        self.assertEqual(await bot.live_cancel_command([self.oid], NOW + 2_000), f"没有订单号为 {self.oid} 的真实挂单（/live 查看）")

    # --- how long it takes while Predict does not answer (1.155.46) -------------------------------------------------------------------
    def hang(self, what: str) -> list[str]:
        """The account's requests of a kind hang: "removals" — the first of them fails after 0.4 s, as one of the client's own does after its
        twelve, any later one stands for good —, "lists" — for good. The requests as they go out."""
        seen = []
        remove, orders = self.api.remove_orders, self.api.orders

        async def removals(ids):
            seen.append("remove " + ",".join(ids))
            if "removals" in what:
                await asyncio.sleep(0.4 if len([w for w in seen if w != "list"]) == 1 else 60)
                raise m.RemoteError("timed out")
            return await remove(ids)

        async def lists(status="OPEN", **params):
            seen.append("list")
            if "lists" in what:
                await asyncio.sleep(60)
            return await orders(status, **params)
        self.api.remove_orders, self.api.orders = removals, lists
        return seen

    def quick(self, bot, again: float = 0.2, lists: float = 0.3, whole: float = 0.8) -> None:
        """The command's times in tenths of a second (what hangs for good is a minute: a pass that is not cut is no matter of a slow machine)."""
        bot.LIVE_CANCEL_AGAIN_S, bot.LIVE_CANCEL_LIST_S, bot.LIVE_CANCEL_PASS_S = again, lists, whole

    async def test_nothing_answers_each_removal_goes_out_once(self):
        """Every request hangs: the removals by their ids, then a list waited for LIVE_CANCEL_LIST_S — and no removal after it. They were sent
        again over a list not read: twice the time, and the command cut off without a word of what it did."""
        cls = L.LiveBot
        self.assertEqual((cls.LIVE_CANCEL_AGAIN_S, cls.LIVE_CANCEL_LIST_S, cls.LIVE_CANCEL_PASS_S), (5.0, 12.0, 45.0))
        for word in ("all", "account", "its id"):
            for unknown in (False, True):
                with self.subTest(word, unknown=unknown):
                    bot = await (self.lost() if unknown else self.bot())
                    self.quick(bot)
                    seen = self.hang("removals lists")
                    text = await asyncio.wait_for(bot.live_cancel_command([self.oid if word == "its id" else word], NOW + 1_000), 20)
                    self.assertEqual([what for what in seen if what != "list"], [f"remove {self.oid}"])
                    self.assertEqual("list" in seen, True, "looked for on the list, for its time")
                    self.assertTrue(text.startswith("❌ 策略挂单 1 笔") and "Predict 确认撤掉 0 笔，1 笔撤单请求尚未发出（下一轮重试" in text, text)
                    self.assertIn("没等到应答", text, "the list, cut short: said in words")
                    self.assertNotIn("状态未知（下单或撤单", text)
                    live = bot.sim_trades()[SLOT]["live"]
                    self.assertEqual((live["state"], bool(live.get("cancel_sent")), bot.live_cancels), ("cancelling", False, set()), "the step sends it again")
                    events = [e["what"] for e in live["events"]]
                    self.assertFalse([what for what in events if "又找到了" in what], "asked for by its id and not answered: not an order found again")

    async def test_refused_at_once_it_is_sent_again_over_a_list_not_read(self):
        """The removal refused at once (a rate limit, a 502) and the list not to be read either: sent once more, as ever — it is the wait that a
        second round is spared, not the second try."""
        for unknown in (False, True):
            bot = await (self.lost() if unknown else self.bot())
            self.quick(bot)
            remove, tries = self.api.remove_orders, []

            async def flaky(ids):
                tries.append(list(ids))
                if len(tries) == 1:
                    raise m.RemoteError("HTTP 502: bad gateway")
                return await remove(ids)
            self.api.remove_orders = flaky
            self.list_down()
            text = await bot.live_cancel_command(["all"], NOW + 1_000)
            self.assertEqual((tries, self.api.open), ([[self.oid], [self.oid]], {}), unknown)
            self.assertIn("Predict 确认撤掉 1 笔", text)
            self.assertEqual([e["what"] for e in self.rec["live"]["events"]].count("管理员撤单：状态未知的订单又找到了，随即撤单"), 0, unknown)

    async def test_the_removals_alone_hang_and_the_second_round_is_cut(self):
        """The list answers, no removal does: the pass over it asks for each once more, and is cut LIVE_CANCEL_PASS_S after the command's first
        request — what the list showed filled is on file, nothing is left marked as on its way, the reply says what is not withdrawn."""
        for word in ("all", "account"):
            with self.subTest(word):
                bot = await self.bot()
                self.quick(bot)
                self.api.open[self.oid]["amountFilled"] = str(3 * L.WEI)
                seen = self.hang("removals")
                text = await asyncio.wait_for(bot.live_cancel_command([word], NOW + 1_000), 20)
                self.assertEqual([what for what in seen if what != "list"], [f"remove {self.oid}"] * 2, "asked for once more")
                self.assertTrue(text.startswith("❌ 策略挂单 1 笔") and "Predict 确认撤掉 0 笔，1 笔撤单请求尚未发出" in text, text)
                self.assertEqual(bot.live_cancels, set())
                saved = bot.store.get(f"sim:{SLOT}")
                self.assertEqual((saved["shares"], [f["shares"] for f in saved["fills"]], saved["live"]["state"], bool(saved["live"].get("cancel_sent"))),
                                 (3.0, [3.0], "cancelling", False), "on file")

    async def test_the_pass_has_its_time_from_the_commands_first_request(self):
        """LIVE_CANCEL_PASS_S counts from there — a first round that took all of it leaves the second one a list's time."""
        for whole, least in ((3.0, 2.95), (0.1, 0.65)):  # (0.4 s of the first round and 0.3 of a list: 0.7)
            bot = await self.bot()
            self.quick(bot, whole=whole)
            self.hang("removals")
            began = time.monotonic()
            await asyncio.wait_for(bot.live_cancel_command(["all"], NOW + 1_000), 20)
            took = time.monotonic() - began
            self.assertGreater(took, least, whole)

    async def test_a_first_round_answered_in_time_is_followed_by_an_unhurried_pass(self):
        """Predict answers, if slowly: nothing is cut — a list that takes longer than LIVE_CANCEL_LIST_S is waited for as ever."""
        bot = await self.lost()
        self.rec["live"].update(order_id=None)  # (no id: the list has to be asked)
        bot.sim_save([(SLOT, self.rec)])
        self.quick(bot, again=0.2, lists=0.05, whole=0.1)
        orders = self.api.orders

        async def slow(status="OPEN", **params):
            await asyncio.sleep(0.3)
            return await orders(status, **params)
        self.api.orders = slow
        text = await bot.live_cancel_command(["all"], NOW + 1_000)
        self.assertEqual(self.api.open, {})
        self.assertTrue(text.startswith("✅ 策略挂单 1 笔"), text)

    async def test_the_accounts_two_lists_are_waited_for_as_long_each(self):
        """/live cancel account: after removals that hung, the old protocol's list and the new one's are given LIVE_CANCEL_LIST_S each, and the
        reply names the one that did not answer; after removals that were answered each takes as long as it takes."""
        async def slow(plain, seconds):
            await asyncio.sleep(seconds)
            return await plain("OPEN")
        for hung, old_s, new_s, unread in ((True, 60.0, 0.0, ["账户"]), (True, 0.0, 60.0, ["新协议"]), (True, 60.0, 60.0, ["账户", "新协议"]), (False, 0.4, 0.4, [])):
            with self.subTest(hung=hung, unread=unread):
                bot = await self.bot(preopen=True)
                self.quick(bot, lists=0.3 if hung else 0.05)
                self.new_protocol("901")
                self.ctl.account_at = 0  # (no snapshot to fill a list in)
                if hung:
                    self.hang("removals")
                whole, new, wanted = self.api.orders, self.api.predict_orders, []

                async def orders(status="OPEN", **params):
                    if params:  # (the pass over the records: its own read)
                        return await whole(status, **params)
                    wanted.append("old")
                    return await slow(whole, old_s)  # (sixty seconds: cut, or the command below is)

                async def predict_orders(status="OPEN", max_pages=None):
                    wanted.append("new")
                    return await slow(new, new_s)
                self.api.orders, self.api.predict_orders = orders, predict_orders
                began = time.monotonic()
                text = await asyncio.wait_for(bot.live_cancel_command(["account"], NOW + 1_000), 20)
                took = time.monotonic() - began
                self.assertEqual(wanted, ["old", "new"])
                self.assertEqual("账户挂单列表没读到（没等到应答）" in text, "账户" in unread, text)
                self.assertEqual("新协议（/v2）的挂单列表没读到（没等到应答）" in text, "新协议" in unread, text)
                self.assertEqual(sorted(self.resting), ["901"] if "新协议" in unread else [], "what the lists show is withdrawn")
                if not hung:
                    self.assertGreater(took, 0.75)
                    self.assertTrue(text.startswith("✅ 策略挂单 1 笔"), text)
                await self.close()
                self.ctl = None

    # --- what is looked through, and how often (OPT-001, OPT-003) ---------------------------------------------------------------
    @staticmethod
    def counted(bot) -> list:
        """The withdrawal of orders without a record, its answers' "removed" counting how often each is gone through."""
        real, answers = bot.live_remove_unrecorded, []

        async def spy(ids, v2, **how):
            result = await real(ids, v2, **how)
            result["removed"] = Walked(result["removed"])
            answers.append(result["removed"])
            return result
        bot.live_remove_unrecorded = spy
        return answers

    async def test_the_accounts_other_orders_are_dropped_by_one_pass_over_the_answer(self):
        """A set of the whole answer was made for every order still listed: three thousand held the bot 0.1–0.3 s."""
        walks = []
        for n in (4, 60):
            bot = await self.bot(order=False)
            rows = [stray(str(9_000 + k), f"0x{9_000 + k:x}") for k in range(n)]
            self.api.open.update({r["id"]: r for r in rows})
            bot.live_note_unknown(rows, NOW)
            self.assertEqual(len(bot.live_unknown_open), n)
            remove = self.api.remove_orders

            async def one_stays(ids, remove=remove):
                got = await remove([i for i in ids if i != "9000"])
                return {"removed": got["removed"], "noop": [*got.get("noop", []), *(i for i in ids if i == "9000")]}
            self.api.remove_orders = one_stays
            answers = self.counted(bot)
            text = await bot.live_cancel_command(["account"], NOW + 1_000)
            self.assertIn(f"账户上无记录的挂单 {n} 张：Predict 确认撤掉 {n - 1} 张，1 张称无需撤", text)
            self.assertEqual([u["id"] for u in bot.live_unknown_open], ["9000"], "those withdrawn off the list, the other kept")
            walks.append(answers[0].walks)
        self.assertEqual(walks[0], walks[1], "as often for sixty orders as for four")

    async def test_the_sweep_goes_through_its_answer_and_its_ids_once(self):
        walks, looked = [], []
        for n in (5, 40):
            bot = await self.bot(order=False)
            row = lambda k, mid: {"id": str(k), "status": "OPEN", "amount": "1", "market": {"id": mid}, "order": {"tokenId": "1011", "hash": f"0x{k:x}"}}
            rows = [row(7_000 + k, "101") for k in range(n)] + [row(8_000 + k, "555") for k in range(n)]  # (the second half: another market's, a manual order's)
            bot.live_known_markets = lambda: ({"101": "恒生指数"}, {})
            notes = []
            bot.live_notify = lambda text, key="", notes=notes: notes.append(text)
            bot.live_note_unknown(rows, NOW - 200_000)
            bot.live_unknown_first = {CountedId(i): at for i, at in bot.live_unknown_first.items()}
            gone = {str(7_000 + k) for k in range(0, n, 5)}

            async def remove(ids, gone=gone):
                return {"removed": [i for i in ids if i in gone], "noop": [i for i in ids if i not in gone]}
            self.api.remove_orders = remove
            answers, CountedId.hashes = self.counted(bot), 0
            await bot.live_orphan_sweep(NOW)
            looked.append(CountedId.hashes / n)
            walks.append(answers[0].walks)
            left = [str(8_000 + k) for k in range(n)]
            self.assertEqual(([u["id"] for u in bot.live_unknown_open], [str(i) for i in bot.live_unknown_first]), (left, left), "answered either way: off both lists")
            self.assertEqual([o["id"] for o in bot.live_orphans], sorted(gone))
            self.assertIn(f"撤掉 {len(gone)} 张", notes[-1])
            self.assertIn(f"Predict 称 {n - len(gone)} 张无需撤", notes[-1])
        self.assertEqual(walks[0], walks[1], "the answer: as often for forty orders as for five")
        self.assertLess(looked[1], 1.5 * looked[0], "each id: as often for forty orders as for five")

    async def test_all_and_account_are_no_orders_id(self):
        """Each looked through every record of the pre-open mode (tens of thousands) for an order called "all"; an order's id still
        finds its window, and withdraws that window's two."""
        for word in ("all", "account"):
            bot = await self.bot(order=False, preopen=True)
            self.ctl.ledger.rows = asked = Rows(self.ctl.ledger.rows)
            text = await bot.live_cancel_command([word], NOW + 1_000)
            self.assertNotIn("live_cancel_both", asked.by, word)
            self.assertIn("已请求撤销预挂单，预挂模式已暂停。", text)
            self.assertEqual((self.quoted(), self.ctl.manual_pause), ([], True), word)
            await self.close()
        bot = await self.bot(order=False, preopen=True)
        self.ctl.ledger.rows = asked = Rows(self.ctl.ledger.rows)
        mine = sorted(str(o["id"]) for o in self.pairs[1]["orders"].values())
        others = sorted(str(o["id"]) for o in self.pairs[0]["orders"].values())
        self.assertEqual(self.quoted(), sorted(mine + others))
        text = await bot.live_cancel_command([mine[0]], NOW + 1_000)
        self.assertEqual(asked.by.count("live_cancel_both"), 1)
        self.assertTrue(text.startswith("已请求撤销该场双边预挂单，预挂模式已暂停。\n"), text)
        self.assertEqual((self.quoted(), self.ctl.manual_pause), (others, True), "that window's two, and no other's")
        self.assertNotIn("没撤成", text)
        self.assertFalse(bot.live_cancel_failed(text), "both withdrawn: green")

    async def test_one_order_that_stays_is_said(self):
        """1.155.50: the answer to /live cancel <a pre-open order> ended with the whole /preopen page, whose 最近问题 was the only word of a
        removal that failed. The page is gone from the answer: it says itself what stayed, and why — and the page's toast is red."""
        for alive, want in ((True, "预挂单还有 2 张没撤成（HTTP 500: internal error）：本模式的撤单循环稍后接着撤"),
                            (False, "预挂模式已停止：还有 2 张没撤成（HTTP 500: internal error；各自到期前仍挂着；重新打开预挂会接着撤，或再发一次）")):
            bot = await self.bot(order=False, preopen=True)
            self.ctl.alive = alive
            before = self.quoted()

            async def fails(ids):
                raise m.RemoteError("HTTP 500: internal error")
            self.book.remove_orders = fails
            text = await bot.live_cancel_command([str(next(iter(self.pairs[1]["orders"].values()))["id"])], NOW + 1_000)
            self.assertEqual(text, f"已请求撤销该场双边预挂单，预挂模式已暂停。\n{want}\n预挂的详情：/preopen；恢复预挂：/preopen resume")
            self.assertTrue(bot.live_cancel_failed(text), "still on the book: no green toast")
            self.assertEqual((self.quoted(), self.ctl.manual_pause), (before, True))
            self.assertEqual([p.get("reason") for p in self.pairs], [None, "管理员撤单"] + [None] * (len(self.pairs) - 2), "its record says who withdrew it")
            await self.close()
        # an answer that names neither of them: 结果未知, no "withdrawn"
        bot = await self.bot(order=False, preopen=True)

        async def says_nothing(ids):
            return {"removed": [], "noop": []}
        self.book.remove_orders = says_nothing
        text = await bot.live_cancel_command([str(next(iter(self.pairs[1]["orders"].values()))["id"])], NOW + 1_000)
        self.assertIn("\n预挂单有 2 张结果未知（Predict 的应答里没有它们：可能已撤，也可能还挂着；本模式的撤单循环稍后接着撤）\n", text)
        self.assertTrue(bot.live_cancel_failed(text))


if __name__ == "__main__":
    result = unittest.main(exit=False, argv=[sys.argv[0]]).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("CANCEL_ACCOUNT_OK")
