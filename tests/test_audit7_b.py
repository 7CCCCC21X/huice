"""1.155.14 — an outside audit (12-07), part B: the rule taker (rules.py). B1 the loss stop's sum judged on an order's way with
a settlement of the model trader's in it; B2 an order of the start's last two minutes withdrawn beside the tick, whatever the
tick waits for; B4 a rule order given up as never placed while its signature lasts is no order of the bot's own on the
account's list. (B3 asked for no change.) Offline: test_rules' taker and fake Predict, a bare LiveBot.

Run: python tests/test_audit7_b.py
"""
import asyncio
import pathlib
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import rules as R
import test_rules as TR  # (its taker, its fake Predict: a suite of its own, run only as __main__)

SLUG = f"xau-updown-15m-{TR.GOLD_0600 // 1000}"
TOMORROW = f"xau-updown-15m-{(TR.GOLD_0600 + m.DAY_MS) // 1000}"  # the same window a day on: probed for its listing in these minutes


async def until(done, seconds=2.0):
    """Real time for the tasks beside the tick (a guard looks every TAIL_GUARD_S) until ``done()``: its last value."""
    for _ in range(int(seconds / 0.005)):
        if got := done():
            return got
        await asyncio.sleep(0.005)
    return done()


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


class AuditSevenB(unittest.IsolatedAsyncioTestCase):
    def taker(self, **env):
        t, api, clock, x = TR.taker("on", **env)
        self.addCleanup(x.owner.store.close)
        return t, api, clock, x

    async def tail_order(self):
        """The taker's loop running (as run sets it), and an order of the start's last two minutes answered 20 s before the start:
        130 at the rule's price, 100 of them filled at once — the rest a bid until withdrawn. (t, api, clock, x, the order)."""
        t, api, clock, x = self.taker(RULE_GOLD_SHARES="200")
        api.markets["901"] = TR.gold_market(TR.GOLD_0600)
        api.listed.add(SLUG)
        api.books["901"] = {"bids": [], "asks": [[0.51, 130]]}
        api.fill[1] = 100.0
        clock.ms = TR.GOLD_0600 - 20_000
        t.running = True
        self.addCleanup(lambda: (setattr(t, "running", False), t.gc_guard(clock.ms)))  # (the collector never left held)
        await t.tick()
        api.books["901"] = {"bids": [], "asks": []}  # (somebody took the other 30)
        order = t.record(SLUG)["orders"][0]
        self.assertEqual((order["state"], order.get("tail"), order["id"], order["shares"]), ("open", True, "1", 130.0))
        return t, api, clock, x, order

    # --- B1 ---------------------------------------------------------------------------------------------------------------
    async def test_b1_a_settlement_since_the_last_sum_is_in_the_order_s_gate(self):
        """B1: the sum the loss stop goes by was taken as it stood for PNL_FRESH_MS, the day alone compared with what it was of —
        a loss the model trader settled a moment after it (LiveBot.sim_settle: live_pnl_epoch) was in no check of the orders
        that followed until the tick's end summed again, after them. Now the whole mark is compared: summed again — once."""
        t, api, clock, x = self.taker()  # LIVE_MAX_DAILY_LOSS_USD=100
        sums = []
        plain = x.owner.live_daily_pnl
        x.owner.live_daily_pnl = lambda trades, now: (sums.append(now), plain(trades, now))[1]
        x.state.day = -10.0
        self.assertEqual((t.day_pnl_now(), t.block(0.0), len(sums)), (-10.0, "", 1))
        x.state.day, x.owner.live_pnl_epoch = -150.0, 1  # a loss past the stop settled by the model trader, counted (sim_settle)
        clock.ms += 200
        self.assertEqual(t.day_pnl_now(), -150.0, "200 ms old, but of the settlements before this one")
        self.assertIn("今日已结算亏损", t.block(0.0))
        self.assertEqual(len(sums), 2, "summed once: the checks after it go by that sum")
        x.state.day = -170.0  # (nothing counted since: the sum in hand stands — no walk on an order's way)
        clock.ms += 200
        self.assertEqual((t.day_pnl_now(), len(sums)), (-150.0, 2))

    async def test_b1_no_order_goes_out_in_the_tick_after_a_settlement_past_the_stop(self):
        """B1, a whole order: the offer shows at the tick right after the model trader's settlement took the day past the stop,
        the sum in hand 2 s old (PNL_FRESH_MS is 3 s) and from before it. The order went out; the tick's end summed after it."""
        t, api, clock, x = self.taker(RULE_GOLD_SHARES="50")
        api.markets["901"] = TR.gold_market(TR.GOLD_0600)
        api.listed.add(SLUG)
        clock.ms = TR.GOLD_0600 - 10 * 60_000
        x.state.day = -10.0
        await t.tick()  # the market found, no offer yet; the tick's end sums -10
        self.assertEqual((api.sent, t.pnl_at[1]), ([], -10.0))
        x.state.day, x.owner.live_pnl_epoch = -150.0, 1
        api.books["901"] = {"bids": [], "asks": [[0.51, 30]]}
        clock.ms += 2_000  # the window's next look (FAST_S)
        await t.tick()
        self.assertEqual(api.sent, [], "no real order past the day's loss stop")
        self.assertEqual(t.day_pnl_now(), -150.0)

    # --- B2 ---------------------------------------------------------------------------------------------------------------
    async def test_b2_the_rest_is_withdrawn_while_the_tick_waits_on_a_read(self):
        """B2, the audit's case: the rest of an order of the start's last two minutes was withdrawn by follow alone, at the tick's
        end. The tick after its answer waited on a read that hung — tomorrow's window of the same time probed for its listing,
        due every PROBE_FAST_S in exactly these minutes; a read's timeout is 12 s — and the rest stood on the book into the
        window, there to be sold into at the rule's price. Its guard withdraws it on time, the tick still waiting."""
        t, api, clock, x = self.taker(RULE_GOLD_SHARES="200")
        api.markets["901"] = TR.gold_market(TR.GOLD_0600)
        api.listed.add(SLUG)
        api.books["901"] = {"bids": [], "asks": [[0.51, 130]]}
        api.fill[1] = 100.0
        hang, gate, probes = [], asyncio.Event(), []
        plain = api.call

        async def call(method, path, **kwargs):
            if path == f"/categories/{TOMORROW}" and hang:
                probes.append(clock.ms)
                await gate.wait()
                raise m.RemoteError("timeout")
            return await plain(method, path, **kwargs)
        api.call = call
        clock.ms = TR.GOLD_0600 - 20_000
        t.running = True  # (as run sets it)
        self.addCleanup(lambda: (gate.set(), setattr(t, "running", False), t.gc_guard(clock.ms)))
        await t.tick()
        order = t.record(SLUG)["orders"][0]
        self.assertEqual((order["state"], order.get("tail"), order["id"]), ("open", True, "1"))
        api.books["901"] = {"bids": [], "asks": []}
        clock.ms += 2_000  # its rest due to be withdrawn (FILL_READ_MS), tomorrow's probe due (PROBE_FAST_S)
        hang.append(True)
        tick = asyncio.ensure_future(t.tick())
        await until(lambda: api.removed)
        self.assertTrue(probes and not tick.done(), "the tick waits on the probe of tomorrow's window")
        self.assertEqual(api.removed, ["1"], "the rest asked to be withdrawn while the tick waits — before the start")
        self.assertTrue(order.get("removed") and order["state"] == "cancelling", order)
        clock.ms = TR.GOLD_0600 + 5_000  # the read hung for 23 s: at the open nothing of the order is there to be sold into
        self.assertEqual(api.rows[order["hash"]]["status"], "CANCELLED")
        gate.set()
        await tick
        clock.ms += R.FOLLOW_EVERY_MS
        await t.tick()
        self.assertEqual((order["state"], order["filled"], api.removed), ("closing", 100.0, ["1"]))
        self.assertEqual(await until(lambda: not t.tail_tasks), True, "its guard ended with the rest's removal")

    async def test_b2_the_guard_and_the_follow_up_never_withdraw_one_order_at_once(self):
        """The guard asks beside the tick's follow-up, both due at the order's first read: one withdrawal of an order at a time
        (withdraw_rest) — the read that finds it open while the guard's is out asks for none of its own; Predict's answer to
        the guard's then takes it off the book, and the next read finds it so."""
        t, api, clock, x, order = await self.tail_order()
        calls, gate = [], asyncio.Event()
        plain = api.remove_orders

        async def slow(ids):  # (Predict slow to answer a withdrawal)
            calls.append(list(ids))
            await gate.wait()
            return await plain(ids)
        api.remove_orders = slow
        with mock.patch.object(R, "TAIL_GUARD_S", 0.001):
            clock.ms += R.FILL_READ_MS
            await until(lambda: calls)
            self.assertEqual((calls, t.withdrawing), ([["1"]], {"1"}), "the guard's withdrawal out")
            await t.tick()  # follow: read, open, 100 filled — its withdrawal is the guard's, out already
            self.assertEqual((calls, order["state"], order["filled"]), ([["1"]], "open", 100.0))
            gate.set()
            await until(lambda: order.get("removed"))
            self.assertEqual(order["state"], "cancelling")
            clock.ms += R.FOLLOW_EVERY_MS
            await t.tick()
            self.assertEqual((order["state"], order["filled"], api.removed, calls), ("closing", 100.0, ["1"], [["1"]]))
            self.assertEqual(await until(lambda: not t.tail_tasks), True, "the guard ended: the rest off the book")
            self.assertEqual(t.withdrawing, set())

    async def test_b2_what_a_read_found_meanwhile_stands(self):
        """The guard's withdrawal out, follow's read finds the order filled in full: final. The withdrawal's answer that comes
        after leaves it final (it made it "cancelling" — read again — and a closing one waited LATE_FILL_MS more from then);
        the guard ends with it, nothing asked again."""
        t, api, clock, x, order = await self.tail_order()
        calls, gate = [], asyncio.Event()
        plain = api.remove_orders

        async def slow(ids):
            calls.append(list(ids))
            await gate.wait()
            return await plain(ids)
        api.remove_orders = slow
        with mock.patch.object(R, "TAIL_GUARD_S", 0.001):
            guard = next(iter(t.tail_tasks))
            clock.ms += R.FILL_READ_MS
            await until(lambda: calls)
            row = api.rows[order["hash"]]
            row.update(amountFilled=row["amount"], status="FILLED")  # the rest taken meanwhile
            await t.tick()
            self.assertEqual((order["state"], order["filled"]), ("final", 130.0))
            gate.set()  # ...and Predict's answer to the withdrawal comes ("removed": the fake's word for every id asked)
            self.assertEqual(await until(lambda: guard.done() and not t.tail_tasks), True)
            self.assertEqual((order["state"], order.get("removed"), order.get("left_ms"), order.get("noops")), ("final", None, None, None))
            self.assertEqual((calls, t.tail_tasks, t.withdrawing), ([["1"]], set(), set()))

    async def test_b2_a_failed_withdrawal_is_asked_again_and_the_guard_ends_with_the_signature(self):
        """A withdrawal that fails is noted on the order and asked again TAIL_AGAIN_MS on, nothing raised; past the order's signed
        expiry it can take nothing more, and its guard ends."""
        t, api, clock, x, order = await self.tail_order()
        tries = []

        async def failing(ids):
            tries.append(clock.ms)
            raise m.RemoteError("HTTP 503: Service Unavailable")
        api.remove_orders = failing
        with mock.patch.object(R, "TAIL_GUARD_S", 0.001):
            guard = next(iter(t.tail_tasks))
            clock.ms += R.FILL_READ_MS
            await until(lambda: tries)
            await asyncio.sleep(0.02)
            self.assertEqual(len(tries), 1, "not again before TAIL_AGAIN_MS")
            self.assertIn("503", await until(lambda: order.get("error")))
            self.assertEqual(order["state"], "open")
            clock.ms += R.TAIL_AGAIN_MS
            self.assertEqual(await until(lambda: len(tries) == 2), True)
            clock.ms = order["expires"] * 1000
            self.assertEqual(await until(lambda: guard.done() and not t.tail_tasks), True)
            self.assertIsNone(guard.exception())
            self.assertEqual((len(tries), t.tail_tasks, t.withdrawing), (2, set(), set()))

    async def test_b2_the_taker_s_end_ends_its_guards(self):
        """run's end: its last withdrawal (withdraw_all, LAST_WITHDRAW_S at most), then every task beside the loop ended — a
        guard whose withdrawal is still out among them, and nothing left marked as under way."""
        t, api, clock, x, order = await self.tail_order()
        calls = []

        async def unanswered(ids):
            calls.append(list(ids))
            await asyncio.Event().wait()
        api.remove_orders = unanswered

        async def no_stream():
            await asyncio.Event().wait()
        t.stream.run = no_stream
        with mock.patch.object(R, "TAIL_GUARD_S", 0.001), mock.patch.object(R, "LAST_WITHDRAW_S", 0.05):
            guard = next(iter(t.tail_tasks))
            clock.ms += R.FILL_READ_MS
            await until(lambda: calls)
            self.assertEqual(t.withdrawing, {"1"})
            t.stop.set()
            await asyncio.wait_for(t.run(), 5)
        self.assertTrue(guard.cancelled())
        self.assertEqual((t.tail_tasks, t.withdrawing, len(calls)), (set(), set(), 2), "the guard's withdrawal and the stop's")

    # --- B4 ---------------------------------------------------------------------------------------------------------------
    async def test_b4_an_order_given_up_as_never_placed_is_nobody_s_while_its_signature_lasts(self):
        """B4: the taker's orders are never the account's "unrecorded" ones (known_orders) — nor were those it had given up as
        never placed: a 409 whose reads by hash never found it (not_found), a refusal (rejected). One on the account all the
        same rested there, followed and withdrawn by nobody, to its signed expiry — five hours for an order of the makers'
        moment. Now told once and swept off the rule's market (LIVE_ORPHAN_GRACE_MS); an order the taker follows, or one past
        its signature, stays its own."""
        now = TR.NOW
        start = now + 5 * 3_600_000  # (an order of the makers' moment: signed to expire 5 s before its window's start)
        digest = "0x" + "ab" * 32
        row = {"id": "9001", "status": "OPEN", "amount": str(30 * 10 ** 18), "amountFilled": "0", "order": {"hash": digest, "tokenId": "1802"},
               "market": {"id": "901"}}

        def bot_with(**order):
            cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64, "PREDICT_API_KEY": "k"})
            bot = L.LiveBot(cfg, m.Store(":memory:"), FM(now), None)
            self.addCleanup(bot.store.close)
            removed, notes = [], []

            async def remove_orders(ids):
                removed.extend(ids)
                return {"removed": list(ids), "noop": []}
            bot.live.api = types.SimpleNamespace(remove_orders=remove_orders, blocked_until=0.0)
            bot.live_notify = lambda text, key="": notes.append(text)
            bot.store.put("rule:xau-updown-15m-x", {"slug": "xau-updown-15m-x", "mode": "on", "start_ms": start, "market_id": "901", "name": "黄金 15 分钟",
                                                    "orders": [{"hash": digest, "id": "", "expires": start // 1000 - 5, **order}]})
            return bot, removed, notes

        for order in ({"state": "not_found", "conflict": True, "misses": R.CONFLICT_MISSES}, {"state": "rejected"}):
            bot, removed, notes = bot_with(**order)
            self.assertEqual(R.known_orders(bot.rules_records(), now), (set(), set()), order)
            bot.live_note_unknown([row], now)
            self.assertEqual(([u["id"] for u in bot.live_unknown_open], len(notes)), (["9001"], 1), order)
            self.assertIn("本机器人没有记录的挂单（#9001）", notes[0])
            bot.live_note_unknown([row], now + 60_000)
            self.assertEqual(len(notes), 1, "told once")
            await bot.live_orphan_sweep(now + bot.LIVE_ORPHAN_GRACE_MS)
            self.assertEqual(removed, ["9001"], "swept off the rule's market")
        # an order the taker ended and whose signature is long over: its own, as ever — nothing told
        bot, removed, notes = bot_with(state="final", id="9001", expires=(now - 3_600_000) // 1000)
        bot.live_note_unknown([row], now)
        self.assertEqual((bot.live_unknown_open, notes), ([], []))
        self.assertEqual(R.known_orders(bot.rules_records(), now), ({"9001"}, {digest}))
        # ...and one given up whose signature is over: it can take nothing — a list that shows it a moment longer is no alarm
        bot, removed, notes = bot_with(state="not_found", expires=(now - 1_000) // 1000)
        bot.live_note_unknown([row], now)
        self.assertEqual((bot.live_unknown_open, notes), ([], []))
        # ...nor one the taker still follows
        bot, removed, notes = bot_with(state="unknown")
        bot.live_note_unknown([row], now)
        await bot.live_orphan_sweep(now + bot.LIVE_ORPHAN_GRACE_MS)
        self.assertEqual((bot.live_unknown_open, notes, removed), ([], [], []))


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(AuditSevenB))
    if not result.wasSuccessful(): raise SystemExit(1)
    print("AUDIT7_B_OK")
