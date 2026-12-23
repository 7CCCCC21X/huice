"""1.155.44 — the read-only audit's P2-007: /live cancel account withdraws by the bot's own records first, and says what it did.

- The command read the account's whole open list before anything else, and asked for a sign-in before that: with either not to be
  had the reply was an error, the model trader's orders all left resting, and not a word of the pre-open mode it had paused.
  Its own records' orders are withdrawn by their ids now, before any list is asked for; the account's list is read after them, for
  the orders nobody here has a record of.
- A part that fails (that list, the pre-open mode's withdrawal, the model trader's) is said in the reply beside what the others did.
- An order somebody here withdrew a moment ago, or placed since, is no stray for a list that still shows it.
- Requests that hang (Predict's sign-in: twelve seconds a try, each order's removal trying for itself) hold the pre-open mode's
  withdrawal back five seconds at the most; it used to be asked for after them, never once the command was cut off at ninety.

Offline. Run: python tests/test_cancel_account.py
"""
import asyncio
import copy
import dataclasses
import pathlib
import sys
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


class CancelAccount(unittest.IsolatedAsyncioTestCase):
    ctl = None

    async def asyncTearDown(self):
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
    async def test_not_signed_in_the_records_are_tried_and_the_rest_is_said(self):
        bot = await self.bot(preopen=True)
        self.api.open["778"] = stray("778")
        bot.live.ready_error = "Predict 登录失败：HTTP 401"
        self.assertFalse(bot.live.signed_in)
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
        bot.live.ready_error = "Predict 登录失败：HTTP 401"
        text = await bot.live_cancel_command(["account"], NOW + 1_000)
        self.assertEqual(text, "❌ 本地记录里没有原策略的挂单；没登录上 Predict（Predict 登录失败：HTTP 401）：" + NOT_LOOKED + "，登录上后再发一次 /live cancel account")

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
            raise RuntimeError("no such column")
        self.ctl.withdraw_all, self.ctl.status = broken, no_status
        for alive, goes_on in ((True, "本模式的撤单循环接着撤"), (False, "再发一次")):
            self.ctl.alive = alive
            with self.assertLogs(L.LOG, "ERROR"):
                text = await bot.live_cancel_command(["account"], NOW + 1_000)
            self.assertIn(f"\n已请求撤销预挂单，预挂模式已暂停。\n预挂单没撤成（ledger gone）：{goes_on}\n预挂的状态没读出来（no such column）：/preopen 查看", text)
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

    # --- the other forms are as they were -------------------------------------------------------------------------------------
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

    async def test_cancel_all_reads_its_orders_first_as_before(self):
        bot = await self.bot()
        self.api.open["778"] = stray("778")
        log = wire(self.api)
        text = await bot.live_cancel_command(["all"], NOW + 1_000)
        self.assertEqual([line for line in log if not line.startswith("orders")], [f"remove {self.oid}"])
        self.assertEqual(log[-1], f"remove {self.oid}", "after its reads")
        self.assertEqual(sorted(self.api.open), ["778"], "the strategy's orders alone")
        self.assertEqual(text, "✅ 策略挂单 1 笔：Predict 确认撤掉 1 笔\n恒生指数 挂涨")
        self.assertEqual(await bot.live_cancel_command(["all"], NOW + 2_000), "没有真实挂单可撤。")
        self.assertEqual(await bot.live_cancel_command([self.oid], NOW + 2_000), f"没有订单号为 {self.oid} 的真实挂单（/live 查看）")


if __name__ == "__main__":
    result = unittest.main(exit=False, argv=[sys.argv[0]]).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("CANCEL_ACCOUNT_OK")
