"""1.155.14 — an outside audit (12-07), the pre-open controller's items A1–A4 that held and were fixed.

- A1: cancel_pair walked a pair's sides in their order, and a side known by its hash alone (its placement's answer lost) was
  looked up first — a look-up that failed (a cooldown refuses every read, a 5xx, a timeout) or answered a record with no id
  (a KeyError) ended the pass before the other side's removal went out, the pair not booked. The sides with an id go first;
  a failed look-up is noted, the pass goes on and the pair is booked, the error raised at the end.
- A2: the cancellation loop awaited its windows' withdrawal at their cancel time (and a card's hold) inline, and more than
  BULK_MIN_IDS went patient: a cooldown waited out, a failed batch tried again and split — meanwhile no window in its last
  stretch was retried. One try each now; what that leaves, the loop's own paths take on.
- A3: a crashed controller's way out (on_stop) left an order known by its hash alone resting: cancel_all only started its
  reconcile, run() cancelled it at once — and with nothing else of the mode left with an id, on_stop returned before even
  that. Looked up and withdrawn on the way out (stop_unknown).
- A4: a losing settlement of this mode (or a fill read after one) was judged against the account's day loss cap only at the
  model trader's next step. Judged at once, as the rule taker judges its own.

Run: python tests/test_audit7_preopen_a.py
"""
import asyncio
import copy
import pathlib
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401
import main as m
import preopen as p
import test_preopen as tp  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)

NOW = tp.NOW  # 2026-11-06 09:00 Beijing, a Friday
COOLING = "Predict 接口限流冷却中（20 秒后重试）"  # what PredictApi.call raises for a request its cooldown holds back


async def finish(ctl) -> None:
    for task in ctl.settling.values():
        task.cancel()
    await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
    ctl.ledger.close()


async def until(cond, timeout: float = 3.0) -> bool:
    for _ in range(int(timeout / 0.01)):
        if cond():
            return True
        await asyncio.sleep(0.01)
    return cond()


async def answers_lost(ctl, api, sides: tuple = ("up",)) -> tuple[dict, BaseException | None]:
    """A pair placed whose ``sides``' answers went missing: each passed the gate and reached the book (a row on the fake's book,
    its id 77, 78), the answer a timeout — the other side confirmed meanwhile (send("up") goes first: gather). Returns the
    pair and what place_pair raised (the placement worker notes it)."""
    plain = api.create_order
    calls = []

    async def create_order(body):
        calls.append(1)
        side = "up" if len(calls) == 1 else "down"
        if side not in sides:
            return await plain(body)
        if why := ctl.before_send(body):
            raise p.NotSent(why)
        signed = body["data"]["order"]
        api.rows[signed["hash"]] = {"id": str(76 + len(calls)), "order": signed, "amount": signed["takerAmount"], "amountFilled": "0", "status": "OPEN"}
        await asyncio.sleep(0.05)
        raise m.RemoteError("网络错误 (TimeoutError)")
    api.create_order = create_order
    c = p.candidate(tp.market(), NOW, ctl.owner.config, ctl.settings)
    raised = None
    try:
        await ctl.place_pair(c)
    except Exception as error:
        raised = error
    api.create_order = plain
    return ctl.ledger.rows[c["slug"]], raised


def on_book(api) -> list[str]:
    return sorted(r["id"] for r in api.rows.values() if r["status"] == "OPEN")


class Audit7PreopenATests(unittest.IsolatedAsyncioTestCase):
    # --- A1 ---------------------------------------------------------------------------------------------------------------------
    async def test_a1_a_failed_look_up_by_hash_no_longer_keeps_the_confirmed_side_on_the_book(self):
        ctl, api, clock = tp.controller()
        record, refused = api.order, {"on": True}

        async def order(oid, digest=""):
            if refused["on"]:
                raise m.RemoteError(COOLING, 20)  # (a read during any cooldown of the key: refused before it is sent)
            return await record(oid, digest)
        api.order = order
        pair, raised = await answers_lost(ctl, api)
        up, down = pair["orders"]["up"], pair["orders"]["down"]
        self.assertEqual((up["state"], bool(up.get("id")), down["state"]), ("unknown", False, "removed"))
        self.assertEqual(api.removed, [down["id"]], "the confirmed side withdrawn in the same pass, the look-up failing")
        self.assertEqual(on_book(api), ["77"], "Up's answer lost: still on the book, looked up again at the next try")
        self.assertIsInstance(raised, m.RemoteError, "the failed look-up still raised at the end — the placement worker notes it")
        self.assertIn("限流冷却中", str(raised))
        self.assertGreater(int(pair["retry_ms"]), clock.ms, "and the pair booked (bookkeep): its next try")
        # that try, as the loop makes it (due, book_due, the reconcile), the look-up answering: Up found by its hash and withdrawn
        refused["on"] = False
        clock.ms = int(pair["retry_ms"])
        self.assertIn(pair, ctl.due(clock.ms))
        ctl.book_due([pair])
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
        self.assertEqual((up["id"], up["state"]), ("77", "removed"))
        self.assertEqual((sorted(api.removed), on_book(api)), (sorted([down["id"], "77"]), []))
        await finish(ctl)

    async def test_a1_a_record_found_by_hash_with_no_id_is_noted_not_a_key_error(self):
        ctl, api, clock = tp.controller()
        record, bare = api.order, {"on": True}

        async def order(oid, digest=""):
            row = await record(oid, digest)
            if bare["on"] and row is not None:
                row.pop("id", None)  # (PredictApi.order passes a record with its "order" or "status" alone: live.py)
            return row
        api.order = order
        pair, raised = await answers_lost(ctl, api)
        up, down = pair["orders"]["up"], pair["orders"]["down"]
        self.assertNotIsInstance(raised, KeyError)
        self.assertIsInstance(raised, m.RemoteError)
        self.assertIn("没有订单号", str(raised))
        self.assertEqual((up["state"], bool(up.get("id")), down["state"], api.removed), ("unknown", False, "removed", [down["id"]]))
        self.assertGreater(int(pair["retry_ms"]), clock.ms)
        # the next try still finds no id: noted in the status by the reconcile (as the code notes its other errors), booked again
        clock.ms = int(pair["retry_ms"])
        ctl.book_due([pair])
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
        self.assertIn("没有订单号", ctl.error)
        self.assertGreater(int(pair["retry_ms"]), clock.ms)
        # with the id in the answer: withdrawn
        bare["on"] = False
        clock.ms = int(pair["retry_ms"])
        ctl.book_due([pair])
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
        self.assertEqual((up["id"], up["state"], on_book(api)), ("77", "removed", []))
        await finish(ctl)

    # --- A2 ---------------------------------------------------------------------------------------------------------------------
    async def test_a2_a_big_withdrawal_at_its_cancel_time_does_not_hold_a_window_in_its_last_stretch(self):
        """25 pairs at one cancel time (50 ids, more than BULK_MIN_IDS) and a pair in its last stretch (in_sprint): the batches
        fail (Predict's gateway under load), a pair's own one or two ids go through. Patient, those batches were tried again
        (1 s, then 2 s on) with the loop waiting on them, the last-stretch pair's removal behind them; one try each now — that
        pair is withdrawn at once (the sprint's batch failing too, by its own reconcile), and so is every pair of the big
        withdrawal. (A request that hangs held the loop up to its timeout until 1.155.44: tests/test_cancel_apart.py.)"""
        ctl, api, clock = tp.controller()
        pairs = await tp.PreopenTests.book_of(self, ctl, api, 26)
        sprinter, active = pairs[0], pairs[1:]
        sprinter.update(phase="closing", reason="到时撤单或真实交易暂停", retry_ms=0, cancel_ms=clock.ms - 1000)
        for pair in active:
            pair["cancel_ms"] = clock.ms  # the hour's windows: all due now
        for pair in pairs:
            ctl.ledger.save(pair)
        self.assertTrue(ctl.in_sprint(sprinter))
        big = [i for pair in active for i in p.removable_ids(pair)]
        self.assertGreater(len(big), p.BULK_MIN_IDS)
        last = set(p.removable_ids(sprinter))
        sent, plain, began = [], api.remove_orders, time.monotonic()

        async def remove_orders(ids):
            sent.append((time.monotonic() - began, list(ids)))
            if len(ids) > 2:
                raise m.RemoteError("HTTP 503: upstream unavailable")
            return await plain(ids)
        api.remove_orders = remove_orders
        loop = asyncio.create_task(ctl.cancellation_loop())
        try:
            served = await until(lambda: last <= set(api.removed), 1.0)
            self.assertTrue(served, f"the last-stretch pair's removal waited behind the big batches: {[(round(t, 2), len(ids)) for t, ids in sent]}")
            self.assertTrue(await until(lambda: set(big) <= set(api.removed), 10.0), "every id of the big withdrawal removed")
            self.assertEqual((set(ctl.bulk_slugs), on_book(api)), (set(), []))
        finally:
            ctl.stop.set()
            await asyncio.wait_for(asyncio.gather(loop, return_exceptions=True), 5)
            await finish(ctl)

    async def test_a2_a_big_withdrawal_hit_by_a_cooldown_mid_way_still_ends_with_every_id_removed(self):
        """An operator's pause with 40 pairs resting (80 ids): the loop withdraws them, one try each now. The second batch meets a
        429 — the key cools down, and the client refuses every removal while it lasts (as PredictApi.call does) — so the rest is
        left (never sent), and no pair is counted against BULK_REFUSED_MAX (only a refusal of the request counts there). The
        loop goes on turning through the cooldown (patient, it waited it out inside the withdrawal); the pairs left, closing
        now, are taken on in batches beside it (bulk_task, a cooldown waited out there) — every id removed."""
        ctl, api, clock = tp.controller()
        pairs = await tp.PreopenTests.book_of(self, ctl, api, 40)
        ids = [i for pair in pairs for i in p.removable_ids(pair)]
        self.assertEqual(len(ids), 80)
        plain, big, cool_s = api.remove_orders, [], 1.5

        async def remove_orders(ids):
            left = api.blocked_until - time.monotonic()
            if left > 0:
                raise m.RemoteError(f"Predict 接口限流冷却中（{int(left) + 1} 秒后重试）", int(left) + 1)
            if len(ids) > 2:
                big.append(len(ids))
                if len(big) == 2:
                    api.blocked_until = time.monotonic() + cool_s
                    raise m.RemoteError("HTTP 429: Too Many Requests", 2)
            return await plain(ids)
        api.remove_orders = remove_orders
        turns, due = [], ctl.due

        def counted(now_ms):
            turns.append(time.monotonic())
            return due(now_ms)
        ctl.due = counted
        ctl.manual_pause = True  # (/preopen pause: withdrawing — every resting pair due)
        loop = asyncio.create_task(ctl.cancellation_loop())
        try:
            self.assertTrue(await until(lambda: len(big) >= 2 and ctl.bulk_last, 3.0))  # (its end too: the second batch is refused a
            limited = time.monotonic()                                                  # few turns of the loop before the figures below)
            first = set(api.removed)
            self.assertTrue(0 < len(first) < len(ids), f"one try: a part removed, the rest left by the cooldown ({len(first)} of {len(ids)})")
            last = ctl.bulk_last  # (the status's batch line says it, as it did when it went patient)
            self.assertEqual((last.get("orders"), last.get("removed"), last.get("missed"), last.get("limited")), (80, len(first), 80 - len(first), 1))
            self.assertTrue(await until(lambda: all(pr["phase"] != "active" for pr in pairs), 3.0))
            self.assertTrue(all(int(pr.get("bulk_refused") or 0) == 0 for pr in pairs), "a cooldown's leftovers are no refusal")
            self.assertTrue(await until(lambda: set(ids) <= set(api.removed), 10.0), f"left on the book: {sorted(set(ids) - set(api.removed))}")
            during = [t for t in turns if limited < t < limited + cool_s]
            self.assertGreaterEqual(len(during), 2, "the loop turned on through the cooldown")
            self.assertTrue(all(o["state"] != "open" for pr in pairs for o in pr["orders"].values()))
            self.assertTrue(all(int(pr.get("bulk_refused") or 0) == 0 for pr in pairs))
            self.assertEqual(on_book(api), [])
        finally:
            ctl.stop.set()
            await asyncio.wait_for(asyncio.gather(loop, return_exceptions=True), 5)
            if ctl.bulk_task is not None:
                ctl.bulk_task.cancel()
                await asyncio.gather(ctl.bulk_task, return_exceptions=True)
            await finish(ctl)

    # --- A3 ---------------------------------------------------------------------------------------------------------------------
    async def crashed(self, sides: tuple, answering: bool = True, ledger: bool = True):
        """A pair whose ``sides``' answers were lost (each resting on the book, its look-ups refused meanwhile), then a crash of the
        controller (a loop's job raising) while the account snapshot under way has not completed (thousands of orders: minutes
        a read) — run()'s way out. ``answering``: Predict answers the look-ups by hash by then. ``ledger`` False: every write to
        the ledger raises from the crash on (a full disk, a read-only volume)."""
        ctl, api, clock = tp.controller()
        record, refused = api.order, {"on": True}
        looked = []

        async def order(oid, digest=""):
            looked.append(digest)
            if refused["on"]:
                raise m.RemoteError(COOLING, 20)
            return await record(oid, digest)
        api.order = order
        pair, _ = await answers_lost(ctl, api, sides)
        self.assertEqual(sum(1 for o in pair["orders"].values() if not o.get("id")), len(sides))
        self.assertEqual(ctl.unknown_orders(clock.ms), len(sides))
        refused["on"] = not answering
        looked.clear()
        if not ledger:
            def broken(*args, **kwargs):
                raise RuntimeError("disk I/O error (injected)")
            ctl.ledger.save = ctl.ledger.save_many = broken

        def check_loss_stop(now):
            raise RuntimeError("disk I/O error (injected)")
        ctl.check_loss_stop = check_loss_stop

        async def account():  # (never completes: no snapshot gives the lost sides their ids)
            await asyncio.sleep(3600)
        ctl.account = account
        with self.assertRaisesRegex(RuntimeError, "injected"):
            await asyncio.wait_for(ctl.run(), 10)
        self.assertFalse(ctl.alive)
        self.assertTrue(all(task.done() for task in ctl.settling.values()), "run()'s way out went on to its end")
        return ctl, api, pair, looked

    async def test_a3_a_crash_withdraws_a_side_known_by_its_hash_alone(self):
        ctl, api, pair, looked = await self.crashed(("up",))
        self.assertEqual(looked, [pair["orders"]["up"]["hash"]], "looked up by its hash on the way out")
        self.assertEqual((pair["orders"]["up"]["id"], pair["orders"]["up"]["state"]), ("77", "removed"))
        self.assertEqual(on_book(api), [], "nothing of the mode left resting")
        ctl.ledger.close()

    async def test_a3_a_crash_with_both_sides_known_by_hash_alone_withdraws_both(self):
        """Nothing of the mode with an id left: on_stop returned before withdrawing anything."""
        ctl, api, pair, looked = await self.crashed(("up", "down"))
        self.assertEqual(sorted(looked), sorted(o["hash"] for o in pair["orders"].values()))
        self.assertEqual(sorted(api.removed), ["77", "78"])
        self.assertEqual(on_book(api), [])
        ctl.ledger.close()

    async def test_a3_a_look_up_still_refused_on_the_way_out_ends_the_stop_all_the_same(self):
        with self.assertLogs("preopen", level="WARNING") as logs:
            ctl, api, pair, looked = await self.crashed(("up", "down"), answering=False)
        self.assertEqual(len(looked), 2, "both tried once")
        self.assertEqual(on_book(api), ["77", "78"], "(still resting: their signed expiry the backstop, as the crash notice says)")
        self.assertTrue(any("下单结果未知" in line for line in logs.output), logs.output)
        ctl.ledger.close()

    # --- A4 ---------------------------------------------------------------------------------------------------------------------
    async def settled(self, won: str, cap: str = "50"):
        """A pair whose Up side filled whole (50 at 49¢) and was withdrawn, settled on ``won``'s result, the owner's
        live_check_kill recorded with the day's figure it would read."""
        ctl, api, clock = tp.controller(LIVE_MAX_DAILY_LOSS_USD=cap)
        calls = []
        ctl.owner.live_check_kill = lambda trades, now: calls.append((now, ctl.daily_pnl()))
        c = p.candidate(tp.market(), NOW, ctl.owner.config, ctl.settings)
        await ctl.place_pair(c)
        pair = ctl.ledger.rows[c["slug"]]
        row = api.rows[pair["orders"]["up"]["hash"]]
        row["amountFilled"] = str(int(row["amount"]) * 20 // 50)  # 20 of Up's 50 filled before the cancel
        await ctl.cancel_many([pair], "到时撤单或真实交易暂停", free=True)
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
        clock.ms = c["start_ms"] + 20 * 60_000
        api.markets["123"]["outcomes"][0 if won == "down" else 1]["status"] = "WON"
        api.markets["123"]["status"] = "RESOLVED"
        await ctl.settle_pair(pair)
        self.assertTrue(pair["accounted"])
        return ctl, api, clock, pair, calls

    async def test_a4_a_losing_settlement_judges_the_day_loss_cap_at_once(self):
        ctl, api, clock, pair, calls = await self.settled("down")
        self.assertAlmostEqual(pair["pnl"], -9.8)
        self.assertEqual(len(calls), 1, "one look at the account's day loss cap")
        self.assertEqual(calls[0][0], clock.ms)
        self.assertAlmostEqual(calls[0][1], -9.8, msg="with the loss in the figure it reads (saved first)")
        self.assertEqual(ctl.owner.__dict__.get("live_pnl_epoch"), 1, "the rule taker sums its day figure again (pnl_mark)")
        await finish(ctl)

    async def test_a4_a_winning_settlement_or_no_cap_asks_nothing(self):
        ctl, api, clock, pair, calls = await self.settled("up")
        self.assertAlmostEqual(pair["pnl"], 0.51 * 20)
        self.assertEqual((calls, ctl.owner.__dict__.get("live_pnl_epoch")), ([], None))
        await finish(ctl)
        ctl, api, clock, pair, calls = await self.settled("down", cap="0")  # no cap set: nothing to judge (the count still moves)
        self.assertEqual(calls, [])
        await finish(ctl)

    async def test_a4_a_fill_read_after_the_settlement_judges_the_cap_with_the_change_in_the_days_figure(self):
        ctl, api, clock, pair, calls = await self.settled("down")
        up = pair["orders"]["up"]
        calls.clear()
        clock.ms += m.DAY_MS  # learned the next day: its change is that day's (late), the pair's own day keeps its −9.80
        row = copy.deepcopy(api.rows[up["hash"]])
        row["amountFilled"] = str(int(row["amount"]) * 30 // 50)  # the account snapshot's row: 30 filled, not 20
        ctl.apply_fill(up, row, pair)
        self.assertAlmostEqual(pair["pnl"], -0.49 * 30)
        self.assertEqual(len(calls), 1)
        self.assertAlmostEqual(calls[0][1], -0.49 * 10, msg="today's figure has the change in it when the cap is judged (before the caller's save)")
        # a fill read late on the winning side raises the P&L: nothing to judge
        ctl2, api2, clock2, pair2, calls2 = await self.settled("up")
        calls2.clear()
        row2 = copy.deepcopy(api2.rows[pair2["orders"]["up"]["hash"]])
        row2["amountFilled"] = str(int(row2["amount"]) * 30 // 50)
        ctl2.apply_fill(pair2["orders"]["up"], row2, pair2)
        self.assertAlmostEqual(pair2["pnl"], 0.51 * 30)
        self.assertEqual(calls2, [])
        await finish(ctl)
        await finish(ctl2)


    # --- the independent re-check (12-08) ---------------------------------------------------------------------------------------
    async def paused_into_a_429(self, n: int):
        """``n`` resting pairs and an operator's pause: the loop's withdrawal (one try each) meets a 429 on its second batch, the
        key cooling down a second — the client refusing every removal while it lasts, as PredictApi.call does."""
        ctl, api, clock = tp.controller()
        pairs = await tp.PreopenTests.book_of(self, ctl, api, n)
        for k, pair in enumerate(pairs):  # one window at its cancel time half a minute on, the rest ten minutes on and later
            pair["cancel_ms"] = clock.ms + (30_000 if k == n // 3 else 10 * 60_000 + k * 60_000)
            pair["start_ms"] = pair["cancel_ms"] + 30_000
            pair["expires"] = (pair["start_ms"] - 2_000) // 1000
            ctl.ledger.save(pair)
        ids = [i for pair in pairs for i in p.removable_ids(pair)]
        plain, big = api.remove_orders, []

        async def remove_orders(batch):
            left = api.blocked_until - time.monotonic()
            if left > 0:
                raise m.RemoteError(f"Predict 接口限流冷却中（{int(left) + 1} 秒后重试）", int(left) + 1)
            if len(batch) > 2:
                big.append(len(batch))
                if len(big) == 2:
                    api.blocked_until = time.monotonic() + 1.0
                    raise m.RemoteError("HTTP 429: Too Many Requests", 2)
            return await plain(batch)
        api.remove_orders = remove_orders
        reconciled, plain_pass = [], ctl.cancel_pair

        async def cancel_pair(pair, reason, **kwargs):
            reconciled.append(pair["slug"])
            return await plain_pass(pair, reason, **kwargs)
        ctl.cancel_pair = cancel_pair
        ctl.manual_pause = True
        return ctl, api, ids, big, reconciled

    async def test_recheck_a2_what_a_429_left_of_the_loops_withdrawal_goes_in_batches_at_once(self):
        """The independent re-check of A2 (12-08): what a rate limit left of the loop's own withdrawal (one try each since A2) got a
        reconcile each, failing in the cooldown; book_due put each such pair's try RETRY_MAX_MS on while its reconcile waited, and
        the reconcile, failing before its booking, left it there — a window whose cancel time came meanwhile rested through its
        last stretch (the reviewer's: removed 120 s after the pause, its start 60 s after it). Patient, the withdrawal had waited
        the cooldown out. The rest goes to the batch withdrawal at once now (bulk_task: the cooldown waited out there), however
        few — 20 pairs (40 ids, not more than BULK_MIN_IDS) waited the same 120 s before A2 too — and no reconcile is started for
        an order never sent."""
        for n in (30, 20):
            ctl, api, ids, big, reconciled = await self.paused_into_a_429(n)
            loop = asyncio.create_task(ctl.cancellation_loop())
            try:
                self.assertTrue(await until(lambda: len(big) >= 2, 3.0))
                self.assertTrue(await until(lambda: set(ids) <= set(api.removed), 5.0), f"{n} pairs, left on the book: {sorted(set(ids) - set(api.removed))}")
                self.assertEqual(on_book(api), [])
                self.assertEqual(reconciled, [], "no reconcile for an order the 429 left unsent")
            finally:
                ctl.stop.set()
                await asyncio.wait_for(asyncio.gather(loop, return_exceptions=True), 5)
                if ctl.bulk_task is not None:
                    ctl.bulk_task.cancel()
                    await asyncio.gather(ctl.bulk_task, return_exceptions=True)
                await finish(ctl)

    async def test_recheck_a2_a_closing_pair_with_an_order_out_is_tried_again_by_its_cancel_time(self):
        """The independent re-check of A2 (12-08): while an order of a closing pair may rest, its next try comes no later than its
        cancel time, and every SPRINT_MS in its last stretch (try_by) — pushed by book_due while its reconcile waits its turn
        (RETRY_MAX_MS on before: past the whole last stretch), and kept by a reconcile that failed before its booking."""
        ctl, api, clock = tp.controller()
        c = p.candidate(tp.market(), NOW, ctl.owner.config, ctl.settings)
        await ctl.place_pair(c)
        pair = ctl.ledger.rows[c["slug"]]
        t0 = clock.ms
        pair.update(phase="closing", cancel_ms=t0 + 30_000, expires=(t0 + 60_000) // 1000)
        waiting = asyncio.get_running_loop().create_future()  # its reconcile, waiting for its turn (reconcile_gate)
        ctl.settling["cancel:" + pair["slug"]] = waiting
        ctl.book_due([pair])
        self.assertEqual(pair["retry_ms"], pair["cancel_ms"])
        clock.ms = pair["cancel_ms"] + 1_000  # its last stretch
        ctl.book_due([pair])
        self.assertEqual(pair["retry_ms"] - clock.ms, p.SPRINT_MS)
        waiting.cancel()
        ctl.settling.clear()
        clock.ms, pair["retry_ms"] = t0, t0 + p.RETRY_MAX_MS
        save = ctl.ledger.save

        def broken(row):
            raise RuntimeError("disk I/O error (injected)")
        ctl.ledger.save = broken  # the reconcile's first save fails: nothing booked by it
        ctl.launch_reconcile(pair)
        await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
        ctl.ledger.save = save
        self.assertIn("injected", ctl.error)
        self.assertEqual(pair["retry_ms"], pair["cancel_ms"])
        await finish(ctl)

    async def test_recheck_a1_a_removal_that_fails_no_longer_ends_the_pass(self):
        """The independent re-check of A1 (12-08): a removal that failed (a cooldown, a 5xx, a timeout) raised out of cancel_pair —
        the pair's other side not withdrawn, the pair not booked (its try where book_due had pushed it: RETRY_MAX_MS on). Noted
        now as a failed look-up is: the other side withdrawn, the pair booked, the error raised at the end."""
        ctl, api, clock = tp.controller()
        c = p.candidate(tp.market(), NOW, ctl.owner.config, ctl.settings)
        await ctl.place_pair(c)
        pair = ctl.ledger.rows[c["slug"]]
        first, second = [o["id"] for o in pair["orders"].values()]  # (the pass's order: both have an id)
        plain = api.remove_orders

        async def remove_orders(ids):
            if first in ids:
                raise m.RemoteError("HTTP 503: upstream unavailable")
            return await plain(ids)
        api.remove_orders = remove_orders
        pair.update(phase="closing", retry_ms=clock.ms + p.RETRY_MAX_MS)  # (book_due's push while its reconcile waited)
        with self.assertRaisesRegex(m.RemoteError, "503"):
            await ctl.cancel_pair(pair, "到时撤单或真实交易暂停")
        self.assertEqual(on_book(api), [first], "the other side withdrawn all the same")
        self.assertLessEqual(pair["retry_ms"] - clock.ms, p.RETRY_MS, "booked: its next try")
        await finish(ctl)

    async def test_recheck_a3_a_crash_on_a_ledger_it_cannot_write_still_withdraws_the_sides_known_by_hash(self):
        """The independent re-check of A3 (12-08): the crash on_stop's own comment names — a ledger it cannot write (a full disk, a
        read-only volume) — and stop_unknown's cancel_pair saved first: it raised before any look-up. Nothing is written as the
        pass goes on the way out now (one save at the end, if the ledger takes it)."""
        ctl, api, pair, looked = await self.crashed(("up", "down"), ledger=False)
        self.assertEqual(sorted(looked), sorted(o["hash"] for o in pair["orders"].values()))
        self.assertEqual(sorted(api.removed), ["77", "78"])
        self.assertEqual(on_book(api), [])
        ctl.ledger.close()

    # --- the second re-check (12-08) --------------------------------------------------------------------------------------------
    async def test_recheck2_a_reconcile_that_fails_counts_its_try_once(self):
        """The second re-check (12-08): book_due counts a pair's try as it books it (bookkeep), and the reconcile it starts booked
        the next one at its end — counting it again since a failed pass no longer raises out before that booking (A1): the next
        try came 30 s on, then 120 s, not 15, 30, 60 (a pause met by a 20-second cooldown withdrew its last pairs at 75 s, not
        45). Counted once now (cancel_pair(counted=True) from launch_reconcile)."""
        ctl, api, clock = tp.controller()
        c = p.candidate(tp.market(), NOW, ctl.owner.config, ctl.settings)
        await ctl.place_pair(c)
        pair = ctl.ledger.rows[c["slug"]]
        pair.update(phase="closing", tries=0, cancel_ms=clock.ms + 3_600_000, start_ms=clock.ms + 3_630_000,
                    expires=(clock.ms + 3_628_000) // 1000)  # far off: the backoff decides, not the last stretch

        async def refused(ids):
            raise m.RemoteError("HTTP 503: upstream unavailable")
        api.remove_orders = refused
        waits = []
        for _ in range(4):
            ctl.book_due([pair])
            await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
            waits.append(pair["retry_ms"] - clock.ms)
            clock.ms = pair["retry_ms"]
        self.assertEqual(waits, [p.RETRY_MS, 2 * p.RETRY_MS, 4 * p.RETRY_MS, p.RETRY_MAX_MS])
        self.assertEqual(pair["tries"], 4)
        self.assertIn("503", ctl.error)
        await finish(ctl)

    async def test_recheck2_a_cooldown_met_before_the_first_batch_is_a_rate_limit_not_a_reconcile_each(self):
        """The second re-check (12-08): a withdrawal that found the key cooling already (another client's 429) sent nothing and
        said so in its errors alone — not "limited", as a 429 met mid-way says. Its caller started a reconcile for every pair,
        each failing in the same cooldown. Read as the rate limit it is now: what is unsent is left to the loop's batches."""
        ctl, api, clock = tp.controller()
        pairs = await tp.PreopenTests.book_of(self, ctl, api, 5)
        ids = sorted(i for pair in pairs for i in p.removable_ids(pair))
        reconciled, plain_pass = [], ctl.cancel_pair

        async def cancel_pair(pair, reason, **kwargs):
            reconciled.append(pair["slug"])
            return await plain_pass(pair, reason, **kwargs)
        ctl.cancel_pair = cancel_pair
        api.blocked_until = time.monotonic() + 5.0  # cooling already
        result = await ctl.remove_pairs(pairs, patient=False)
        await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
        self.assertEqual(result.get("halted"), "limited")
        self.assertEqual(sorted(result["left"]), ids)
        self.assertEqual(reconciled, [], "no reconcile for an order the cooldown left unsent")
        self.assertEqual(sorted(on_book(api)), ids)
        await finish(ctl)


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(Audit7PreopenATests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("AUDIT7_PREOPEN_A_OK")
