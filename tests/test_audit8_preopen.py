"""1.155.18 — the sixth outside audit (12-09), the pre-open mode's cancels (preopen.py) and the Predict client's cooldowns:
P1-01 the kind of a 429 (a read's or a Trading one) shared along with the cooldown, so a read's 429 on one client of a key holds
no sibling's cancel (preopen.safe_api, live.LentApi, preopen.KeyLending; cancel_now / bulk_now on a further key);
P1-04 a withdrawn pair's other leg cancelled whatever a leg's final read does; P2-01 a leg Predict called removed but still
shows open is cancelled again; P2-05 the batch withdrawals' bookkeeping (bulk_slugs) and the halt/limit check's leftovers;
P2-06 a leg claimed final while its placing went unanswered, the stop's reads in a cooldown, a failed hand-over's unknown legs.
Offline.

Run: python tests/test_audit8_preopen.py
"""
import asyncio
import dataclasses
import json
import pathlib
import sys
import time
import types
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P

BASE_URL = "https://api.example/v1"


class Http:
    """m._http_get stood in for: ``refuse`` paths answer 429; a removal removes; anything else a market's details."""

    def __init__(self):
        self.sent, self.refuse = [], set()

    def __call__(self, url, payload=None, timeout=15, headers=None):
        path = url.split("/v1", 1)[-1]
        self.sent.append(path)
        if path in self.refuse:
            raise m.RemoteError("HTTP 429: Too Many Requests")
        if path == "/orders/remove":
            return json.dumps({"success": True, "data": {"removed": payload["data"]["ids"], "noop": []}}).encode()
        return json.dumps({"success": True, "data": {"id": 1, "outcomes": []}}).encode()


def signed(api):
    api.jwt, api.jwt_exp = "t", 0
    return api


def client(shared=None, key="k"):
    return signed(P.safe_api(BASE_URL, key, None, None, shared))


async def refused(call):
    try:
        await call
    except m.RemoteError:
        return
    raise AssertionError("no 429")


class SharedCooldownKinds(unittest.IsolatedAsyncioTestCase):
    """P1-01: a read's 429 on one client of a key holds no cancel on the others; a Trading 429 holds them all."""

    def setUp(self):
        self.http, self.real = Http(), m._http_get
        m._http_get = self.http

    def tearDown(self):
        m._http_get = self.real

    async def remove(self, api):
        return await L.remove_in_batches(api, ["55"], L.RemoveLimit(), workers=1, patient=False, deadline=time.monotonic() + 0.5)

    async def test_the_pre_open_modes_clients_on_one_key(self):
        # the mode's own key: its placements' client the root, the snapshot's and the cancels' sharing its cooldown
        root = client()
        snap, cancel, bulk = client(root), client(root), client(root)
        self.http.refuse.add("/markets/7")
        await refused(snap.market("7"))  # the snapshot's read meets the key's limit
        self.assertGreater(cancel.blocked_until - time.monotonic(), 15, "the cooldown is the key's: every client waits")
        for api in (root, cancel, bulk):
            self.assertLessEqual(L.cancel_cooling(api), 0, "a read's 429: no cancel held")
        self.http.sent.clear()
        out = await self.remove(cancel)
        self.assertEqual((out["removed"], self.http.sent), (["55"], ["/orders/remove"]))
        with self.assertRaisesRegex(m.RemoteError, "限流冷却中"):
            await cancel.market("8")  # ...a read still waits it out
        # an order's 429 on any of them holds every cancel
        root2 = client()
        place, cancel2 = client(root2), client(root2)
        self.http.refuse.add("/orders")
        await refused(place.create_order({"data": {"order": {"hash": "0xh"}}}))
        for api in (root2, place, cancel2):
            self.assertGreater(L.cancel_cooling(api), 15)
        self.http.sent.clear()
        out = await self.remove(cancel2)
        self.assertEqual((out["left"], self.http.sent), (["55"], []))

    async def test_the_borrowed_key(self):
        """The rule taker's key lent (KeyLending): the feed's 429 there, the pre-open mode's and the bot's clients on it."""
        taker_api = client(key="rule-key")
        owner = types.SimpleNamespace(rules=types.SimpleNamespace(api=taker_api, alive=True), config=types.SimpleNamespace())
        lending = P.KeyLending(owner)
        lending.off = lambda why, seconds=0: None  # (the lending's own pause: not what is looked at here)
        # the orderbook feed's read refused on the borrowed key (PredictFeed.lent_refusal → KeyLending.refused)
        lending.refused(time.monotonic() + 20)
        self.assertGreater(taker_api.blocked_until - time.monotonic(), 15)
        self.assertLessEqual(L.cancel_cooling(taker_api), 0, "the feed's reads: no cancel of the taker's held")
        # the pre-open mode's client on that key (safe_api shared with the lending) — a read's 429, then an order's
        taker2 = client(key="rule-key")
        owner.rules.api = taker2
        lent = client(lending, key="rule-key")
        self.http.refuse.add("/markets/7")
        await refused(lent.market("7"))
        self.assertGreater(taker2.blocked_until - time.monotonic(), 15)
        self.assertLessEqual(L.cancel_cooling(taker2), 0)
        owner.rules.api = taker2b = client(key="rule-key")  # (a key out of its cooldown: the order goes out, and meets the limit)
        lent2 = client(lending, key="rule-key")
        self.http.refuse.add("/orders")
        await refused(lent2.create_order({"data": {"order": {"hash": "0xh"}}}))
        self.assertIn("/orders", self.http.sent, "sent, and answered 429")
        self.assertGreater(L.cancel_cooling(taker2b), 15, "an order's 429 there holds the taker's cancels")
        # the bot's own client on the lent key (live.LentApi, ReadRelief)
        taker3 = client(key="rule-key")
        owner.rules.api = taker3
        bot_lent = signed(L.LentApi(BASE_URL, "rule-key", None, lending))
        await refused(bot_lent.market("7"))
        self.assertGreater(taker3.blocked_until - time.monotonic(), 15)
        self.assertLessEqual(L.cancel_cooling(taker3), 0)
        self.assertLessEqual(L.cancel_cooling(bot_lent), 0)
        # ...and a cooldown begun on the lender's side (the feed's read refused there): the bot's client there holds no cancel either
        owner.rules.api = client(key="rule-key")
        bot_lent2 = signed(L.LentApi(BASE_URL, "rule-key", None, lending))
        lending.refused(time.monotonic() + 20)
        self.assertGreater(bot_lent2.blocked_until - time.monotonic(), 15)
        self.assertLessEqual(L.cancel_cooling(bot_lent2), 0)

    async def test_a_cancel_on_a_further_key(self):
        """cancel_now / bulk_now: the first key in an order's cooldown, a further key whose reads cool down — its cancel goes."""
        home = client(key="pre-key")
        e2 = client(key="k2")
        c2 = client(e2, key="k2")
        ctl = types.SimpleNamespace(cancel_api=home, cancel_made=home, bulk_api=home, api=home, api_made=home, more=[e2],
                                    more_made=[e2], more_cancel={id(e2): c2}, more_off={})
        ctl.more_cancel_ready = types.MethodType(P.Controller.more_cancel_ready, ctl)
        ctl.bulk_client = types.MethodType(P.Controller.bulk_client, ctl)
        self.assertIs(P.Controller.cancel_now(ctl), home)
        self.http.refuse.update({"/orders", "/markets/7"})
        await refused(home.create_order({"data": {"order": {"hash": "0xh"}}}))  # the first key: an order's 429
        await refused(e2.market("7"))                                             # the further key: a read's
        self.assertEqual(ctl.more_cancel_ready(), [c2], "its cancel client: no cancel held there")
        self.assertIs(P.Controller.cancel_now(ctl), c2)
        self.assertIs(P.Controller.bulk_now(ctl), c2)
        # a read's 429 on the first key alone: the cancel stays there (it is not held)
        home2 = client(key="pre-key2")
        ctl.cancel_api = ctl.cancel_made = ctl.bulk_api = home2
        await refused(home2.market("7"))
        self.assertIs(P.Controller.cancel_now(ctl), home2)
        self.assertIs(P.Controller.bulk_now(ctl), home2)
        # the further key in an order's cooldown too: none ready, the first key's own (it waits, as before)
        e3 = client(key="k3")
        c3 = client(e3, key="k3")
        ctl.more, ctl.more_made, ctl.more_cancel = [e3], [e3], {id(e3): c3}
        ctl.cancel_api = ctl.cancel_made = ctl.bulk_api = home
        await refused(e3.create_order({"data": {"order": {"hash": "0xi"}}}))
        self.assertEqual(ctl.more_cancel_ready(), [])
        self.assertIs(P.Controller.cancel_now(ctl), home)


import test_preopen as T  # noqa: E402  (its controller, its fake Predict: a suite of its own, run only as __main__)


class PairWithdrawal(unittest.IsolatedAsyncioTestCase):
    """P1-04 / P2-01: cancel_pair withdraws every side it can whatever a final read does; a removal that did not take is sent again."""

    async def asyncSetUp(self):
        self.ctl, self.api, self.clock = T.controller()
        c = P.candidate(T.market(), T.NOW, self.ctl.owner.config, self.ctl.settings)
        self.assertEqual(await self.ctl.place_pair({**c, "market": T.market(), "read_ms": T.NOW}), "")
        self.pair = self.ctl.ledger.rows[c["slug"]]
        self.up, self.down = self.pair["orders"]["up"], self.pair["orders"]["down"]
        self.assertEqual((self.up["state"], self.down["state"]), ("open", "open"))
        self.events, real_order, real_remove = [], self.api.order, self.api.remove_orders
        self.fail_reads = set()

        async def order(oid, digest=""):
            self.events.append(("read", digest))
            if digest in self.fail_reads:
                raise m.RemoteError("Predict 接口限流冷却中（20 秒后重试）", 20)
            return await real_order(oid, digest)

        async def remove_orders(ids):
            self.events.append(("remove", tuple(ids)))
            return await real_remove(ids)
        self.api.order, self.api.remove_orders = order, remove_orders

    async def asyncTearDown(self):
        await T.PreopenTests.finish(None, self.ctl)

    def removed_earlier(self, side):
        """The side withdrawn a while ago, its removal confirmed (off_book), its final read due."""
        order = self.pair["orders"][side]
        order.update(state="removed", gone_ms=self.clock.ms - P.LATE_FILL_MS - 10_000)
        self.api.rows[order["hash"]]["status"] = "CANCELLED"

    async def test_a_removed_sides_read_that_fails(self):
        self.removed_earlier("up")
        self.fail_reads.add(self.up["hash"])
        with self.assertRaisesRegex(m.RemoteError, "限流冷却中"):
            await self.ctl.cancel_pair(self.pair, "测试")  # (the failure raised at the end, for the caller to note)
        self.assertIn(("remove", (self.down["id"],)), self.events, "the open side withdrawn all the same")
        self.assertEqual(self.down["state"], "removed")
        self.assertLess(self.events.index(("remove", (self.down["id"],))), self.events.index(("read", self.up["hash"])),
                        "the removal first, the read of the side already off the book last")
        self.assertGreater(self.pair["retry_ms"], 0, "the next try booked")

    async def test_the_read_after_a_nothing_to_remove(self):
        self.api.stuck.add(self.up["id"])        # Predict answers "nothing to remove" for Up...
        self.fail_reads.add(self.up["hash"])     # ...and the read that follows fails
        with self.assertRaises(m.RemoteError):
            await self.ctl.cancel_pair(self.pair, "测试")
        self.assertIn(("remove", (self.down["id"],)), self.events)
        self.assertEqual(self.down["state"], "removed")

    async def test_the_reads_order_when_they_go_well(self):
        self.removed_earlier("up")
        await self.ctl.cancel_pair(self.pair, "测试")
        self.assertEqual([e[0] for e in self.events], ["remove", "read"], self.events)
        self.assertEqual((self.up["state"], self.down["state"]), ("final", "removed"))

    async def test_a_removal_that_did_not_take(self):
        """P2-01: Up's removal confirmed a while ago, its record still OPEN at its final read: withdrawn again, in the same pass."""
        self.removed_earlier("up")
        self.api.rows[self.up["hash"]]["status"] = "OPEN"
        self.removed_earlier("down")
        with self.assertLogs(P.LOG, "WARNING") as logged:
            await self.ctl.cancel_pair(self.pair, "测试")
        self.assertIn(("remove", (self.up["id"],)), self.events, "sent again")
        self.assertEqual(self.up["state"], "removed")
        self.assertEqual(self.up["gone_ms"], self.clock.ms, "off the book from this removal: its final read a minute on")
        self.assertEqual(self.down["state"], "final")
        self.assertTrue(any("重新撤单" in line for line in logged.output))
        self.assertEqual(self.pair["retry_ms"], 0, "and looked at again at once (recancel)")
        # ...and a record still OPEN before the final read is due: left as it is (the minute a record may lag)
        self.events.clear()
        self.api.rows[self.up["hash"]]["status"] = "OPEN"
        await self.ctl.cancel_pair(self.pair, "测试")
        self.assertNotIn(("remove", (self.up["id"],)), self.events)

    async def test_following_lets_the_command_take_a_removal_that_did_not_take(self):
        self.removed_earlier("up")
        ids, _ = self.ctl.following()
        self.assertIn(self.up["id"], ids, "its final read only just due: still the mode's to confirm")
        self.up["gone_ms"] = self.clock.ms - 2 * P.LATE_FILL_MS - 10_000
        ids, hashes = self.ctl.following()
        self.assertNotIn(self.up["id"], ids, "a minute past it: /live cancel account withdraws it if the account still lists it")
        self.assertIn(self.down["id"], ids)


class LossLineLatch(unittest.IsolatedAsyncioTestCase):
    """P2-07 a: a pre-open loss booked past the mode's own line is kept at once (loss_booked → check_loss_stop) — judged at the
    cancellation loop's next turn only, a win settled beside it brought the day back above the line first: crossed, never kept."""

    async def test_a_loss_past_the_line_is_kept_at_once(self):
        import dataclasses
        import datetime as dt
        ctl, api, clock = T.controller(LIVE_MAX_DAILY_LOSS_USD="0")
        ctl.owner.config = dataclasses.replace(ctl.owner.config, preopen_max_daily_loss_usd=50.0)
        ctl.owner.live_notify = lambda text, key="": True
        day = dt.datetime.fromtimestamp(clock.ms / 1000, m.BEIJING).date().isoformat()

        def settled(slug, pnl):
            orders = {side: {"hash": f"0x{slug}{side}", "id": f"{slug}-{side}", "state": "final", "index_set": j, "filled": 20.0 if side == "up" else 0.0}
                      for side, j in (("up", 2), ("down", 1))}
            return {"slug": slug, "key": "BTC-15M", "window": slug, "level": 0, "attempt": 0, "price": "0.49", "shares": "20", "phase": "closed",
                    "accounted": True, "accounted_day": day, "result": "down", "pnl": pnl, "start_ms": clock.ms - 3_600_000,
                    "cancel_ms": clock.ms - 3_620_000, "expiry_ms": clock.ms - 3_610_000, "market_id": "777", "name": slug, "orders": orders}
        try:
            ctl.ledger.save(settled("lossy", -60.0))
            ctl.loss_booked(-60.0)  # (settle_pair's call, as its record is written)
            self.assertTrue(ctl.loss_stop(), "kept at once")
            ctl.ledger.save(settled("winner", 30.0))  # the win settled beside it, half a second later
            ctl.check_loss_stop(clock.ms)
            self.assertTrue(ctl.loss_stop(), "a win after the trip does not lift it")
            self.assertAlmostEqual(ctl.daily_pnl(), -30.0)
        finally:
            await T.PreopenTests.finish(None, ctl)


async def until(cond, seconds: float = 3.0) -> bool:
    for _ in range(int(seconds / 0.01)):
        if cond():
            return True
        await asyncio.sleep(0.01)
    return bool(cond())


class Batches(unittest.IsolatedAsyncioTestCase):
    """P2-05: the batch withdrawals' hold counted; a window in its last stretch withdrawn whatever batch holds it; a halt's leftovers
    sent in batches at once."""

    async def asyncSetUp(self):
        self.ctl, self.api, self.clock = T.controller()

    async def asyncTearDown(self):
        self.ctl.stop.set()
        await T.PreopenTests.finish(None, self.ctl)

    async def test_two_withdrawals_over_one_pair(self):
        ctl, api = self.ctl, self.api
        pair = (await T.PreopenTests.book_of(self, ctl, api, 1))[0]
        gate, calls, plain = asyncio.Event(), {"n": 0}, api.remove_orders

        async def remove(ids):
            calls["n"] += 1
            if calls["n"] == 1:
                await gate.wait()
            return await plain(ids)
        api.remove_orders = remove
        slow = asyncio.create_task(ctl.remove_pairs([pair], patient=False))
        self.assertTrue(await until(lambda: calls["n"] == 1))
        await ctl.remove_pairs([pair], patient=False)  # a second one over the same pair, done first
        self.assertIn(pair["slug"], ctl.bulk_slugs, "still held by the first, under way")
        gate.set()
        await slow
        self.assertNotIn(pair["slug"], ctl.bulk_slugs)

    async def run_loop(self, cond, seconds=2.0):
        loop = asyncio.create_task(self.ctl.cancellation_loop())
        try:
            return await until(cond, seconds)
        finally:
            self.ctl.stop.set()
            await asyncio.wait_for(asyncio.gather(loop, return_exceptions=True), 5)

    async def test_the_last_stretch_whatever_batch_holds_it(self):
        ctl, api, clock = self.ctl, self.api, self.clock
        pair = (await T.PreopenTests.book_of(self, ctl, api, 1))[0]
        pair.update(phase="closing", reason="到时撤单或真实交易暂停", retry_ms=0, cancel_ms=clock.ms - 1000)
        ctl.ledger.save(pair)
        self.assertTrue(ctl.in_sprint(pair))
        ctl.bulk_slugs[pair["slug"]] += 1  # a batch beside the loop holds it — waiting out its key's cooldown
        ids = set(P.removable_ids(pair))
        self.assertTrue(await self.run_loop(lambda: ids <= set(api.removed)), "withdrawn in its last stretch all the same")

    async def test_a_halts_leftovers_go_in_batches_at_once(self):
        ctl, api, clock = self.ctl, self.api, self.clock
        pair = (await T.PreopenTests.book_of(self, ctl, api, 1))[0]
        # (a stock card's window in half an hour, its card halted; the clock stands still: the pair's own retry, 15 s on, never comes)
        ctl.settings = dataclasses.replace(ctl.settings, markets=frozenset({*ctl.settings.markets, "SKHYNIX-15M"}))
        pair.update(key="SKHYNIX-15M", start_ms=clock.ms + 1_800_000, cancel_ms=clock.ms + 1_770_000)
        ctl.ledger.save(pair)
        ctl.card_hold = lambda rolling: "停牌" if rolling.key == "SKHYNIX-15M" else ""
        ids = set(P.removable_ids(pair))
        answer, asked = api.remove_orders, []

        async def remove(some):  # the halt's own withdrawal meets a rate limit: nothing of it sent
            asked.append(set(some))
            if len(asked) == 1:
                raise m.RemoteError("HTTP 429: Too Many Requests", 1)
            return await answer(some)
        api.remove_orders = remove
        batches, plain = [], ctl.remove_pairs

        async def remove_pairs(pairs, patient=None, deadline_s=None):
            if patient:
                batches.append([p["slug"] for p in pairs])
            return await plain(pairs, patient=patient, deadline_s=deadline_s)
        ctl.remove_pairs = remove_pairs
        self.assertTrue(await self.run_loop(lambda: ids <= set(api.removed)), "the rate limit's leftovers sent at once, not at the pair's retry")
        # ...in batches, which wait a cooldown out — not each by its own reconcile, failing in the cooldown and waiting its retry
        self.assertIn([pair["slug"]], batches)


import test_audit7_preopen_a as A7  # noqa: E402  (answers_lost: a pair whose sides' answers went missing)


class PlacingAndStopping(unittest.IsolatedAsyncioTestCase):
    """P2-06: a placement's answer that failed keeps what another pass settled meanwhile; the way out's look-ups by hash wait a
    cooldown out; a hand-over whose new controller cannot be made looks up the orders known by their hash alone; a market's
    read takes over no pair another pass took while it was out."""

    async def asyncSetUp(self):
        self.ctl, self.api, self.clock = T.controller()

    async def asyncTearDown(self):
        await T.PreopenTests.finish(None, self.ctl)

    async def test_a_failed_answer_keeps_what_another_pass_settled(self):
        ctl, api = self.ctl, self.api
        plain, calls, seen = api.create_order, [], {}

        async def create_order(body):
            calls.append(1)
            got = await plain(body)
            if len(calls) == 1:  # Up: on the book — and found by its hash meanwhile by another pass, which settled it
                digest = body["data"]["order"]["hash"]
                for pair in ctl.ledger.rows.values():
                    for o in pair["orders"].values():
                        if o.get("hash") == digest:
                            o.update(state="final", id=got["order_id"], note="另一路核对完")
                await asyncio.sleep(0.05)  # (Down answered meanwhile: confirmed, as in answers_lost)
                raise m.RemoteError("网络错误 (TimeoutError)")
            return got
        api.create_order = create_order

        async def cancel_pair(pair, reason, **kw):  # (the withdrawal that follows: what the answers left, seen as it starts)
            seen.update({s: o["state"] for s, o in pair["orders"].items()})
        ctl.cancel_pair = cancel_pair
        c = P.candidate(T.market(), T.NOW, ctl.owner.config, ctl.settings)
        with self.assertLogs("preopen", level="WARNING") as logs:
            self.assertEqual(await ctl.place_pair({**c, "market": T.market(), "read_ms": T.NOW}), "")
        self.assertEqual(seen, {"up": "final", "down": "open"}, "the settled side not written over with unknown")
        up = ctl.ledger.rows[c["slug"]]["orders"]["up"]
        self.assertEqual((up["state"], up.get("note"), up.get("error")), ("final", "另一路核对完", None))
        self.assertTrue(any("另一路核对为 final" in line for line in logs.output), logs.output)

    async def unknown_up(self):
        """Up's answer lost (its id 77 on the book), Down confirmed and withdrawn: a pair with an order known by its hash alone —
        the placement's own look-up by hash refused meanwhile (a cooldown)."""
        api, plain = self.api, self.api.order

        async def refused(oid, digest=""):
            raise m.RemoteError(A7.COOLING, 20)
        api.order = refused
        try:
            pair, _ = await A7.answers_lost(self.ctl, api, ("up",))
        finally:
            api.order = plain
        self.assertEqual((pair["orders"]["up"]["state"], bool(pair["orders"]["up"].get("id"))), ("unknown", False))
        self.assertIn("77", A7.on_book(api))
        return pair, None

    async def test_the_way_outs_look_ups_wait_a_cooldown_out(self):
        ctl, api = self.ctl, self.api
        pair, _ = await self.unknown_up()
        plain, looked = api.order, []

        async def order(oid, digest=""):
            looked.append(round(api.blocked_until - time.monotonic(), 2))
            if time.monotonic() < api.blocked_until:
                raise m.RemoteError(A7.COOLING, 20)
            return await plain(oid, digest)
        api.order = order
        api.blocked_until = time.monotonic() + 0.3  # a read's 429 a moment ago: its cooldown
        await ctl.stop_unknown(time.monotonic() + 5)
        self.assertEqual(len(looked), 1, "looked up once, after the cooldown")
        self.assertLessEqual(looked[0], 0)
        self.assertEqual((pair["orders"]["up"]["id"], pair["orders"]["up"]["state"]), ("77", "removed"))
        self.assertNotIn("77", A7.on_book(api))

    async def test_a_cooldown_past_the_budget_ends_the_look_ups(self):
        ctl, api = self.ctl, self.api
        pair, _ = await self.unknown_up()
        looked = []

        async def order(oid, digest=""):
            looked.append(digest)
            raise m.RemoteError(A7.COOLING, 20)
        api.order = order
        api.blocked_until = time.monotonic() + 20
        began = time.monotonic()
        with self.assertLogs("preopen", level="WARNING") as logs:
            await ctl.stop_unknown(time.monotonic() + 0.5)
        self.assertLess(time.monotonic() - began, 0.4, "not waited for nothing")
        self.assertEqual(looked, [])
        self.assertTrue(any("冷却还要" in line for line in logs.output), logs.output)
        self.assertEqual(pair["orders"]["up"]["state"], "unknown")

    async def test_a_failed_hand_over_looks_up_the_orders_known_by_hash(self):
        ctl, api = self.ctl, self.api
        pair, _ = await self.unknown_up()
        notes = []
        bot = types.SimpleNamespace(preopen_handed=ctl, preopen_start_tries=0, PREOPEN_RETRY_S=45.0,
                                    live_note_error=lambda text: notes.append(("error", text)),
                                    live_notify=lambda text, key=None: notes.append(("notify", text)),
                                    preopen_left_said=L.LiveBot.preopen_left_said, preopen_blind_note=lambda held: None,
                                    preopen_retry=lambda seconds, why: notes.append(("retry", why)))
        with self.assertLogs(L.LOG, level="ERROR"):
            await L.LiveBot.preopen_start_failed(bot, RuntimeError("disk I/O error"))
        self.assertEqual(A7.on_book(api), [], "both sides withdrawn: the one with an id and the one known by its hash")
        self.assertEqual(pair["orders"]["up"]["id"], "77")
        self.assertIn("本模式的挂单已撤", next(text for kind, text in notes if kind == "notify"))

    async def test_a_market_read_takes_over_no_pair_taken_meanwhile(self):
        ctl, api, clock = self.ctl, self.api, self.clock
        c = P.candidate(T.market(), T.NOW, ctl.owner.config, ctl.settings)
        self.assertEqual(await ctl.place_pair({**c, "market": T.market(), "read_ms": T.NOW}), "")
        pair = ctl.ledger.rows[c["slug"]]
        pair["meta_ms"] = 0
        plain = api.market

        async def market(mid):
            got = await plain(mid)
            # its cancel time came while the read was out: the loop withdrew it, free
            pair.update(phase="closing", reason="到时撤单或真实交易暂停", free=True)
            return {**got, "status": "RESOLVED"}
        api.market = market
        await ctl.refresh_active()
        self.assertEqual((pair["phase"], pair["reason"], pair.get("free")), ("closing", "到时撤单或真实交易暂停", True))


class OneWallet(unittest.IsolatedAsyncioTestCase):
    """P2-10: the balance this mode judges by is its snapshot's less what fills took since it was read — its own and the other
    strategies'; the send judges the per-order cap and the market's bids against it again, as the queue did."""

    async def asyncSetUp(self):
        self.ctl, self.api, self.clock = T.controller()
        self.c = P.candidate(T.market(), T.NOW, self.ctl.owner.config, self.ctl.settings)
        self.others = 0.0
        self.ctl.owner.live_spent_besides = lambda engine, since: self.others if engine == "preopen" else 0.0

    async def asyncTearDown(self):
        await T.PreopenTests.finish(None, self.ctl)

    def place(self):
        return self.ctl.place_pair({**self.c, "market": T.market(), "read_ms": T.NOW})

    async def test_the_balance_less_the_fills_since_its_read(self):
        ctl = self.ctl
        ctl.balance, ctl.balance_wall = 100.0, time.time() * 1000 - 5_000
        self.assertEqual(ctl.usable_balance(), 100.0)
        self.others = 30.0  # the model trader's and the rule taker's fills since the read
        self.assertEqual(ctl.usable_balance(), 70.0)
        ctl.spent_log.append((time.time() * 1000 - 10_000, 99.0))  # one of its own before the read: in the balance already
        ctl.spent_log.append((time.time() * 1000, 20.0))  # ...and one after it
        self.assertEqual((ctl.spent_since(ctl.balance_wall), ctl.usable_balance()), (20.0, 50.0))
        self.assertEqual(ctl.budget_problem(pair_usd=60.0), "可用USDT 50.00U 不够一场双边（60U）")
        ctl.balance_wall = 0.0  # a balance whose read time is not known: as it is
        self.assertEqual(ctl.usable_balance(), 100.0)

    async def test_the_markets_room_takes_the_spent_off(self):
        ctl = self.ctl
        ctl.balance, ctl.balance_wall = 100.0, time.time() * 1000 - 5_000
        self.assertEqual(ctl.room_problem(dict(self.c), 80.0), "")  # (no bids of this mode on the market yet)
        self.others = 30.0
        self.assertEqual(ctl.room_problem(dict(self.c), 80.0), "这一场挂单合计会到 $80，超过余额 $70")

    async def test_a_fill_is_logged_with_what_it_took(self):
        ctl, api = self.ctl, self.api
        self.assertEqual(await self.place(), "")
        pair = ctl.ledger.rows[self.c["slug"]]
        up = pair["orders"]["up"]
        row = api.rows[up["hash"]]
        row["amountFilled"] = str(int(row["amount"]) * 20 // 50)  # 20 of Up's 50
        before = time.time() * 1000 - 1
        ctl.apply_fill(up, row, pair)
        price = P.pair_quote(pair)[0]
        self.assertAlmostEqual(ctl.spent_since(before), 20 * price)
        ctl.apply_fill(up, row, pair)  # the same fill read again: nothing more
        self.assertAlmostEqual(ctl.spent_since(before), 20 * price)

    async def test_the_send_judges_the_market_and_the_cap_again(self):
        ctl, api = self.ctl, self.api
        ctl.balance, ctl.balance_wall = 10_000.0, time.time() * 1000 - 5_000

        async def spent_meanwhile():  # while the requests waited their turn, another strategy's fills took most of the balance
            self.others = 9_990.0
        api.before = spent_meanwhile
        with self.assertLogs("preopen", level="WARNING"):
            self.assertEqual(await self.place(), "")
        self.assertEqual(api.sent, [], "the balance less what the others spent since its read: not a pair's worth any more")
        self.assertNotIn(self.c["slug"], ctl.ledger.rows)
        self.assertIn("可用USDT 10.00U 不够一场双边", ctl.error)
        # the market's bids past the balance while they waited (room_problem, as the queue judged it)
        api.before, self.others = None, 0.0

        async def bids_past_the_balance():
            ctl.room_problem = lambda c, usd: "这一场挂单合计会到 $120，超过余额 $100"
        api.before = bids_past_the_balance
        try:
            with self.assertLogs("preopen", level="WARNING"):
                self.assertEqual(await self.place(), "")
        finally:
            del ctl.room_problem  # (the class's own again)
        self.assertEqual(api.sent, [], "nothing sent into Predict's invalidation of the market's bids past the balance")
        self.assertIn("超过余额 $100，不再发送", ctl.error)
        # the per-order cap lowered while they waited
        api.before = None

        async def lowered():
            ctl.owner.config = types.SimpleNamespace(**{**vars(ctl.owner.config), "live_max_order_usd": 5.0})
        api.before = lowered
        plain = ctl.owner.config
        try:
            with self.assertLogs("preopen", level="WARNING"):
                self.assertEqual(await self.place(), "")
        finally:
            ctl.owner.config = plain
        self.assertEqual(api.sent, [])
        self.assertIn("超过 LIVE_MAX_ORDER_USD 5U，不再发送", ctl.error)


class SignInAndDisk(unittest.IsolatedAsyncioTestCase):
    """P2-13: a sign-in goes past the reads' gate (an emergency cancel waits on it after a 401); one allowance read for every placement
    that finds the kept one out of date; the ledger commits without waiting for the disk at each (WAL, NORMAL)."""

    async def test_a_sign_in_past_three_slow_reads(self):
        hold, sent = asyncio.Event(), []

        async def send(self, method, path, payload, timeout):
            sent.append(path)
            if path.startswith("/orders/0x"):
                await hold.wait()  # an account read that takes its time
                return b'{"success": true, "data": null}'
            if path == "/auth/message":
                return json.dumps({"success": True, "data": {"message": "sign me"}}).encode()
            if path == "/auth":
                return json.dumps({"success": True, "data": {"token": "a.b.c"}}).encode()
            return b'{"success": true}'
        wallet = types.SimpleNamespace(maker="0x" + "1" * 40, sign_text=lambda message: "0xsig")
        api = L.PredictApi(BASE_URL, "k", wallet)
        api.jwt, api.jwt_exp = "old", int(time.time()) + 3600  # signed in a while ago
        real, L.PredictApi.send = L.PredictApi.send, send
        try:
            reads = [asyncio.create_task(api.order("", f"0x{i}")) for i in range(L.PredictApi.READ_PARALLEL)]
            await asyncio.sleep(0.05)
            self.assertEqual(len(sent), L.PredictApi.READ_PARALLEL)  # the reads' slots all held
            api.jwt_exp = int(time.time()) - 1  # ...and its token gone now (expired): the next request signs in first
            await asyncio.wait_for(api.ensure_auth(), 2)  # (before: queued behind them, as long as they took)
            self.assertEqual((api.jwt, sent[-2:]), ("a.b.c", ["/auth/message", "/auth"]))
        finally:
            hold.set()
            await asyncio.gather(*reads, return_exceptions=True)
            L.PredictApi.send = real

    async def test_one_allowance_read_for_many(self):
        ctl, api, clock = T.controller()
        try:
            calls = []

            async def allowance(key, owner=None):
                calls.append(key)
                await asyncio.sleep(0.05)
                return 10 ** 30
            ctl.owner.live.chain.allowance = allowance
            got = await asyncio.gather(*(ctl.allowance_read("std") for _ in range(20)))
            self.assertEqual((len(calls), {g[1] for g in got}), (1, {10 ** 30}))
            self.assertEqual(ctl.allowance_cache["std"][1], 10 ** 30)
            await ctl.allowance_read("std")  # (asked again once it is in: a read of its own — place_pair asks only when out of date)
            self.assertEqual(len(calls), 2)

            async def failing(key, owner=None):
                calls.append(key)
                await asyncio.sleep(0.01)
                raise m.RemoteError("RPC timeout")
            ctl.owner.live.chain.allowance = failing
            answers = await asyncio.gather(*(ctl.allowance_read("neg") for _ in range(5)), return_exceptions=True)
            self.assertTrue(all(isinstance(a, m.RemoteError) for a in answers) and len(calls) == 3, (answers, calls))
            self.assertEqual(ctl.allowance_reads, {}, "nothing left under way")
        finally:
            ctl.ledger.close()

    async def test_the_ledger_commits_without_waiting_for_the_disk(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            ledger = P.Ledger(str(pathlib.Path(folder) / "x.sqlite3"))
            try:
                mode = ledger.conn.execute("PRAGMA synchronous").fetchone()[0]
                journal = ledger.conn.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual((mode, journal), (1, "wal"))  # NORMAL (FULL: 2) — under WAL, kept through a crash of the process
            finally:
                ledger.close()


class LongRun(unittest.TestCase):
    """P2-16: a new ledger file hands the pages a purge freed back to the disk; the windows not placed are kept to SKIPPED_KEEP."""

    def test_the_freed_pages_go_back(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = str(pathlib.Path(folder) / "x.sqlite3")
            ledger = P.Ledger(path)
            try:
                self.assertEqual(ledger.conn.execute("PRAGMA auto_vacuum").fetchone()[0], 2)
                with ledger.conn:
                    ledger.conn.execute("CREATE TABLE IF NOT EXISTS archive (slug TEXT PRIMARY KEY, body TEXT NOT NULL)")
                    ledger.conn.executemany("INSERT INTO archive VALUES (?,?)", ((f"s{i}", "x" * 3000) for i in range(2000)))
                with ledger.conn:
                    ledger.conn.execute("DELETE FROM archive")
                free = ledger.conn.execute("PRAGMA freelist_count").fetchone()[0]
                self.assertGreater(free, 1000)
                self.assertEqual(ledger.release_space(), min(free, P.Ledger.RELEASE_PAGES))
                self.assertLess(ledger.conn.execute("PRAGMA freelist_count").fetchone()[0], free)
            finally:
                ledger.close()
            again = P.Ledger(path)  # (a file made before keeps its own setting: here the new one's)
            try:
                self.assertEqual(again.conn.execute("PRAGMA auto_vacuum").fetchone()[0], 2)
            finally:
                again.close()

    def test_the_windows_not_placed_are_kept_to_a_bound(self):
        ctl, api, clock = T.controller()
        try:
            for i in range(P.SKIPPED_KEEP + 1):
                ctl.note_skipped(f"w{i}", "不在挂单时段")
            self.assertEqual(len(ctl.skipped), P.SKIPPED_KEEP // 2)
            self.assertIn(f"w{P.SKIPPED_KEEP}", ctl.skipped)  # (the newest kept)
            self.assertNotIn("w0", ctl.skipped)
            self.assertEqual(set(ctl.skipped), set(ctl.skipped_at))
            for i in range(P.SKIPPED_KEEP + 1):  # 1.155.51: hung after all, its reason goes and its time stays (when it was last asked): kept to as many
                ctl.note_skipped(f"hung{i}", "x")
                ctl.skipped.pop(f"hung{i}", None)
                self.assertIn(f"hung{i}", ctl.skipped_at)  # (the oldest go, not this one)
            self.assertLessEqual(len(ctl.skipped_at), P.SKIPPED_KEEP)
        finally:
            ctl.ledger.close()


class WayOut(unittest.IsolatedAsyncioTestCase):
    """P2-12: the further keys' sign-ins (more_warm) are cancelled with the controller's other tasks on its way out."""

    async def test_the_further_keys_warm_up_is_cancelled(self):
        ctl, api, clock = T.controller()
        warm = ctl.more_warm = asyncio.create_task(asyncio.sleep(3600))
        ctl.stop.set()
        try:
            await asyncio.wait_for(ctl.run(), 10)
        finally:
            ctl.ledger.close()
        self.assertTrue(warm.cancelled(), warm)


if __name__ == "__main__":
    suite = unittest.TestSuite()
    for case in (SharedCooldownKinds, PairWithdrawal, LossLineLatch, Batches, PlacingAndStopping, OneWallet, SignInAndDisk, LongRun, WayOut):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(case))
    result = unittest.TextTestRunner().run(suite)
    if not result.wasSuccessful(): raise SystemExit(1)
    print("AUDIT8_PREOPEN_OK")
