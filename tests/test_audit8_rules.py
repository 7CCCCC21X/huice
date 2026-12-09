"""1.155.18 — the sixth outside audit (12-09), the rule taker (rules.py) and the model trader's withdrawals beside it:
P2-01 a rule order whose removal Predict confirmed but whose record still shows it open LATE_FILL_MS on is withdrawn again, not
made final; a final order whose signature lasts is no longer known as the taker's (the orphan sweep's); P2-08 an order of the
start's last two minutes gets its guard when a read brings its id and at a start, withdraw_all's ids are marked as being
withdrawn, a settled market's unknown order sends its removal at once, and the emergency stop sends one for an unknown order
with an id when the open list cannot be read. Offline: test_rules' taker and fake Predict; test_trading's bot and fake.

Run: python tests/test_audit8_rules.py
"""
import asyncio
import pathlib
import sys
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import rules as R
import test_rules as TR  # (its taker, its fake Predict: a suite of its own, run only as __main__)

SLUG = f"xau-updown-15m-{TR.GOLD_0600 // 1000}"


class RuleOrders(unittest.IsolatedAsyncioTestCase):
    def taker(self, **env):
        t, api, clock, x = TR.taker("on", **env)
        self.addCleanup(x.owner.store.close)
        return t, api, clock, x

    async def tail_order(self):
        """An order of the start's last two minutes answered 20 s before the start, 100 of its 130 filled: (t, api, clock, x, order)."""
        t, api, clock, x = self.taker(RULE_GOLD_SHARES="200")
        api.markets["901"] = TR.gold_market(TR.GOLD_0600)
        api.listed.add(SLUG)
        api.books["901"] = {"bids": [], "asks": [[0.51, 130]]}
        api.fill[1] = 100.0
        clock.ms = TR.GOLD_0600 - 20_000
        t.running = True
        self.addCleanup(lambda: (setattr(t, "running", False), t.gc_guard(clock.ms)))
        await t.tick()
        api.books["901"] = {"bids": [], "asks": []}
        order = t.record(SLUG)["orders"][0]
        self.assertEqual((order["state"], order.get("tail"), order["id"]), ("open", True, "1"))
        return t, api, clock, x, order

    async def finish(self, t):
        for task in list(t.tail_tasks):
            task.cancel()
        await asyncio.gather(*t.tail_tasks, return_exceptions=True)

    async def test_a_removal_that_did_not_take(self):
        """P2-01: Predict answers "removed", the record still OPEN a minute on: withdrawn again — it was made final, and rested on."""
        t, api, clock, x, order = await self.tail_order()
        await self.finish(t)
        rec = t.record(SLUG)
        clock.ms += 2_000
        await t.follow_order(rec, order, clock.ms)  # its read: still open — its rest withdrawn (removed on Predict's word)
        self.assertTrue(order.get("removed"))
        api.rows[order["hash"]]["status"] = "OPEN"  # ...but the removal did not take
        clock.ms += R.LATE_FILL_MS + 1_000
        sent = len(api.removed)
        with self.assertLogs(R.LOG, "WARNING") as logged:
            await t.follow_order(rec, order, clock.ms)
        self.assertNotEqual(order["state"], "final")
        self.assertEqual(len(api.removed), sent + 1, "asked to be withdrawn again")
        self.assertTrue(any("重新撤单" in line for line in logged.output))
        # ...a record that says it ended: final, as ever (a minute after it left)
        clock.ms += R.LATE_FILL_MS + 1_000
        await t.follow_order(rec, order, clock.ms)
        self.assertEqual(order["state"], "final")

    def test_a_final_order_is_the_sweeps_while_its_signature_lasts(self):
        now = TR.GOLD_0600
        rec = {"mode": "on", "start_ms": now, "orders": [{"id": "7", "hash": "0xabc", "state": "final", "expires": now // 1000 + 60}]}
        ids, hashes = R.known_orders({SLUG: rec}, now)
        self.assertEqual((ids, hashes), (set(), set()))
        rec["orders"][0]["expires"] = now // 1000 - 1
        self.assertEqual(R.known_orders({SLUG: rec}, now), ({"7"}, {"0xabc"}), "past its signature: known, as before")
        rec["orders"][0].update(state="open", expires=now // 1000 + 60)
        self.assertEqual(R.known_orders({SLUG: rec}, now)[0], {"7"})

    async def test_the_guard_when_a_read_brings_the_id(self):
        """P2-08: an order of the start's last two minutes whose answer went missing: the read that finds it starts its guard."""
        t, api, clock, x, order = await self.tail_order()
        await self.finish(t)
        t.tail_guarded.clear()
        rec = t.record(SLUG)
        order.update(state="unknown")
        oid = order.pop("id")
        api.rows[order["hash"]]["status"] = "OPEN"
        clock.ms += 1_000
        await t.follow_order(rec, order, clock.ms)
        self.assertEqual(order["id"], oid)
        self.assertIn(order["hash"], t.tail_guarded, "guarded from this read on")
        await self.finish(t)

    async def test_the_guard_at_a_start(self):
        """P2-08: such an order left by an earlier run gets its guard as the loop starts."""
        t, api, clock, x, order = await self.tail_order()
        await self.finish(t)
        t.tail_guarded.clear()
        t.running = False
        seen = {}

        async def idle():
            await asyncio.sleep(3600)

        async def tick():
            seen["guarded"] = set(t.tail_guarded)
            t.stop.set()

        async def rest():
            pass
        t.stream.run, t.lag_loop, t.tick, t.rest = idle, idle, tick, rest
        t.withdraw_all = lambda why: asyncio.sleep(0, "")
        await t.run()
        self.assertIn(order["hash"], seen["guarded"])

    async def test_withdraw_all_marks_its_ids(self):
        t, api, clock, x, order = await self.tail_order()
        await self.finish(t)
        during = []
        plain = api.remove_orders

        async def remove(ids):
            during.append(set(t.withdrawing))
            return await plain(ids)
        api.remove_orders = remove
        await t.withdraw_all("测试")
        self.assertEqual(during, [{"1"}], "marked while its request was out")
        self.assertEqual(t.withdrawing, set())


# --- the model trader's side: test_trading's bot and fake --------------------------------------------------------------------------
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
TNOW, HSI_SLUG = T["NOW"], T["HSI_SLUG"]
TID = f"{HSI_SLUG}|up|吃"


async def taker_bot():
    card = lambda at: T["hsi"](0.70, [("0.45", "300")], [("0.50", "400")], at)
    bot = T["make_bot"](SIM_WAYS="taker")
    await bot.live_prepare()
    T["world"]["markets"] = [card(TNOW)]
    await bot.live_prefetch(TNOW)
    await T["step"](bot, TNOW, card(TNOW))
    return bot, bot.sim_trades()[TID]


class ModelWithdrawals(unittest.IsolatedAsyncioTestCase):
    async def test_a_settled_markets_unknown_order_sends_its_removal_at_once(self):
        bot, t = await taker_bot()
        st = t["live"]
        st.update(state="unknown", cancel_sent=TNOW, cancel_confirmed=False)  # (the removal that made it unknown, answered "noop")
        bot.sim_settle(t, 1.0, "test", TNOW + 60_000, "Predict 最终结果")
        self.assertEqual((st["state"], st["cancel_sent"]), ("cancelling", 0), "its removal goes out at once, not 30 s on")

    async def test_the_stop_withdraws_an_unknown_order_by_its_id_when_the_list_fails(self):
        bot, t = await taker_bot()
        api, st = bot.live.api, t["live"]
        oid = st["order_id"]
        t.update(status="cancelled")  # (withdrawn already: not one of the stop's own withdrawals — its "again" records)
        st.update(state="unknown", unknown_since=TNOW, cancel_sent=0)
        bot.sim_save([(TID, t)])
        api.fail_open = "HTTP 503: unavailable"
        removed = []
        plain = api.remove_orders

        async def remove(ids):
            removed.extend(ids)
            return await plain(ids)
        api.remove_orders = remove
        await bot.live_cancel_command(["all"], TNOW + 60_000)
        self.assertIn(oid, removed, "its removal sent by its id")


if __name__ == "__main__":
    suite = unittest.TestSuite()
    for case in (RuleOrders, ModelWithdrawals):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(case))
    result = unittest.TextTestRunner().run(suite)
    if not result.wasSuccessful(): raise SystemExit(1)
    print("AUDIT8_RULES_OK")
