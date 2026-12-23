"""1.155.44 — the read-only audit's P2-004 and P3-034: a cancel time's withdrawals go each on their own.

- The cancellation loop waited for the answers of the withdrawals it sent, one after the other: a request Predict left unanswered
  held it for the whole timeout (12 s). The windows reaching their cancel time meanwhile were not looked at, and the one that
  hung was not asked for again: their orders stood into the start, or to their signed expiry. Each withdrawal is a task beside
  the loop now; the loop waits for them no longer than it would sleep.
- A removal in its window's last stretch waits 4 s for its answer, not 12 — and is asked for again after 2 s without one.
- A batch Predict refuses whole (one id it will not take) is split at once, the other orders of it off the book in the
  same withdrawal; it used to be given up and the same batch sent again two seconds on. Both halves refused ends the splitting,
  never the other batches' one try.
- What the loop no longer waits for must not pile up: a stopped card's windows go one portion at a time, the next once the last is
  answered — queued all together at the key's pace they held another card's cancel time up by six seconds.

Run: python tests/test_cancel_apart.py
"""
import asyncio
import pathlib
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401
import live as L
import main as m
import preopen as p
import test_preopen as TP  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)

NOW = TP.NOW


def on_book(api) -> list[str]:
    return sorted(row["id"] for row in api.rows.values() if row["status"] == "OPEN")


class Apart(unittest.IsolatedAsyncioTestCase):
    ctl = None

    async def book(self, n: int, cancels: list[int] | None = None, **env):
        """``n`` resting pairs of two orders each on a real clock (the fake exchange's book), each with its cancel time ``cancels[k]``
        ms from now (none: an hour off, as placed)."""
        self.ctl, self.api, clock = TP.controller(PREOPEN_MARKETS="btc,skhynix", **env)
        ctl = self.ctl
        self.pairs = await TP.PreopenTests.book_of(self, ctl, self.api, n)
        began = time.monotonic()
        ctl.owner.market.now_ms = lambda: NOW + int((time.monotonic() - began) * 1000)
        for pair, ahead in zip(self.pairs, cancels or []):
            pair["cancel_ms"] = ctl.now() + ahead
        ctl.ledger.save_many(self.pairs)
        self.sent: list[tuple[int, set]] = []  # every removal request: when it left, its ids
        self.loop_task = None
        return ctl, self.api

    def ids(self, k: int) -> set:
        """The orders of pair ``k``, resting or not."""
        return {str(o["id"]) for o in self.pairs[k]["orders"].values()}

    def asks(self, k: int) -> list[int]:
        """When each removal request with an order of pair ``k`` left, in ms after its cancel time."""
        return [at - self.pairs[k]["cancel_ms"] for at, ids in self.sent if ids & self.ids(k)]

    def answer(self, how) -> None:
        """The exchange's removal endpoint: ``how(nth, ids)`` — a coroutine — answers the request, or returns None for the plain answer."""
        plain = self.api.remove_orders

        async def remove_orders(ids):
            self.sent.append((self.ctl.now(), set(ids)))
            got = await how(len(self.sent), set(ids))
            return await plain(ids) if got is None else got
        self.api.remove_orders = remove_orders

    def turn(self) -> asyncio.Task:
        self.loop_task = asyncio.create_task(self.ctl.cancellation_loop())
        return self.loop_task

    async def until(self, cond, timeout: float = 5.0) -> bool:
        for _ in range(int(timeout / 0.005)):
            if cond() or (self.loop_task is not None and self.loop_task.done()):
                break
            await asyncio.sleep(0.005)
        return bool(cond())

    async def asyncTearDown(self) -> None:
        if self.ctl is not None:
            await self.close()

    async def close(self) -> None:
        ctl, self.ctl = self.ctl, None
        ctl.stop.set()
        rest = [t for t in (self.loop_task, ctl.bulk_task) if t is not None]
        for task in rest[1:]:
            task.cancel()
        await asyncio.wait_for(asyncio.gather(*rest, return_exceptions=True), 5)
        await TP.PreopenTests.finish(None, ctl)
        left = [t.get_name() for t in asyncio.all_tasks() if t.get_name() == "preopen-withdraw"]
        self.assertEqual((ctl.asides, left), ({}, []), "no withdrawal of the loop's outlives it")

    # --- P2-004: a request without an answer -------------------------------------------------------------------------------------
    async def test_a_request_without_an_answer_holds_up_no_other_window(self):
        """The audit's own check: the first window's removal is never answered; the windows whose cancel time comes 400 and 800 ms
        later are withdrawn on time all the same."""
        ctl, api = await self.book(3, [100, 500, 900])
        never = asyncio.Event()

        async def how(nth, ids):
            if ids & self.ids(0):
                await never.wait()
        self.answer(how)
        self.turn()
        self.assertTrue(await self.until(lambda: self.ids(1) | self.ids(2) <= set(api.removed), 4.0),
                        f"the other windows' removals waited for the first one's answer: {[(at - NOW, sorted(ids)) for at, ids in self.sent]}")
        for k in (0, 1, 2):
            self.assertGreaterEqual(self.asks(k)[0], 0, "never before its cancel time")
            self.assertLess(self.asks(k)[0], 400, "each at its own cancel time")  # (milliseconds, as a rule: a busy machine's allowance)
        self.assertEqual({o["state"] for k in (1, 2) for o in self.pairs[k]["orders"].values()}, {"removed"})
        self.assertEqual({o["state"] for o in self.pairs[0]["orders"].values()}, {"open"}, "not known to be off the book")

    async def test_a_request_without_an_answer_is_asked_for_again(self):
        """Two seconds without an answer (SPRINT_MS; here 400 ms) and the removal is sent again beside the first — not after its
        timeout. The second one answered, the orders are off the book, whatever becomes of the first: its error undoes nothing,
        an answer of its own that late sets no new time."""
        for late in ("times out", "answered at last"):
            with self.subTest(late), patch.object(p, "SPRINT_MS", 400):
                ctl, api = await self.book(1, [50])
                pair, first = self.pairs[0], asyncio.Event()

                async def how(nth, ids):
                    if nth == 1:
                        await first.wait()
                        if late == "times out":
                            raise m.RemoteError("网络错误 (TimeoutError: The read operation timed out)")
                        return {"removed": sorted(ids), "noop": []}
                self.answer(how)
                self.turn()
                self.assertTrue(await self.until(lambda: {o["state"] for o in pair["orders"].values()} == {"removed"}, 4.0), self.sent)
                one, two = self.asks(0)
                self.assertGreaterEqual(two - one, 400, "not sent over and over while the first may still be answered")
                self.assertLess(two - one, 1500, "asked for again soon after, the first one's timeout not waited for")
                self.assertEqual(on_book(api), [])
                kept = {side: o["gone_ms"] for side, o in pair["orders"].items()}, pair["cancel_done_ms"]
                await asyncio.sleep(0.05)
                first.set()
                self.assertTrue(await self.until(lambda: not ctl.asides, 3.0))
                await asyncio.sleep(0.05)
                self.assertFalse(self.loop_task.done(), "the loop goes on")
                self.assertEqual({o["state"] for o in pair["orders"].values()}, {"removed"})
                self.assertEqual(({side: o["gone_ms"] for side, o in pair["orders"].items()}, pair["cancel_done_ms"]), kept,
                                 "off the book since the first answer that said so")
                self.assertEqual((ctl.asking, dict(ctl.bulk_slugs), len(self.sent)), ({}, {}, 2))
                await self.close()

    async def test_an_answer_slower_than_the_loops_turn_is_waited_for(self):
        """An answer 1.3 s in coming: the loop turns on meanwhile, and does not send the same removal again at every turn."""
        ctl, api = await self.book(1, [50])

        async def how(nth, ids):
            await asyncio.sleep(1.3)
        self.answer(how)
        turns, due = [], ctl.due
        ctl.due = lambda now_ms: (turns.append(now_ms), due(now_ms))[1]
        self.turn()
        self.assertTrue(await self.until(lambda: self.ids(0) <= set(api.removed), 4.0))
        at = ctl.now()
        self.assertGreaterEqual(len([t for t in turns if self.sent[0][0] < t < at]), 1, "the loop turned on while it waited")
        await asyncio.sleep(0.6)
        self.assertEqual(len(self.sent), 1, "asked for once")
        self.assertEqual({o["state"] for o in self.pairs[0]["orders"].values()}, {"removed"})

    async def test_a_quick_failure_is_asked_again_at_once(self):
        """As before 1.155.44: a removal in the last stretch that fails (a 503 in 50 ms) goes out again in the same turn."""
        ctl, api = await self.book(1, [50])

        async def how(nth, ids):
            await asyncio.sleep(0.05)
            if nth == 1:
                raise m.RemoteError("HTTP 503: upstream unavailable")
        self.answer(how)
        self.turn()
        self.assertTrue(await self.until(lambda: self.ids(0) <= set(api.removed), 4.0))
        asks = self.asks(0)
        self.assertLess(asks[1] - asks[0], 450, f"not a turn, nor two seconds, later: {asks}")

    async def test_a_rate_limit_told_late_is_taken_up_when_it_comes(self):
        """A 429 that comes after the loop has gone on (half a second and more): the removal goes out again there and then — the loop's
        sleep ends with the first of its withdrawals to end; another window's, never answered, does not keep it asleep."""
        ctl, api = await self.book(2, [50, 90])
        never, told = asyncio.Event(), []

        async def how(nth, ids):
            if ids & self.ids(0):
                await never.wait()
            if not told:
                await asyncio.sleep(0.56)
                told.append(ctl.now())
                raise m.RemoteError("HTTP 429: Too Many Requests", 1)
        self.answer(how)
        self.turn()
        self.assertTrue(await self.until(lambda: self.ids(1) <= set(api.removed), 4.0))
        again = [at for at, ids in self.sent if ids & self.ids(1)][1]
        self.assertLess(again - told[0], 250, "at once: the turn it slept to was 440 ms off")

    async def test_a_late_failure_is_asked_again_at_once(self):
        """A 503 after the loop has gone on (half a second and more): the removal goes out again there and then, both orders in it, as when
        the loop waited for it — not left to the pair's own reconcile, which asks for one order after the other: the first one's
        request without an answer, the second stood to its signed expiry. Once: the next try is the last stretch's own, 2 s on."""
        ctl, api = await self.book(1, [50])
        never = asyncio.Event()

        async def how(nth, ids):
            if len(ids) == 1:
                await never.wait()  # the reconcile's: one order at a time
            await asyncio.sleep(0.56 if nth == 1 else 0.05)
            if nth <= 3:
                raise m.RemoteError("HTTP 503: upstream unavailable")
        self.answer(how)
        self.turn()
        self.assertTrue(await self.until(lambda: len([1 for _, ids in self.sent if len(ids) == 2]) == 2, 3.0), self.sent)
        pairs = [at - self.pairs[0]["cancel_ms"] for at, ids in self.sent if len(ids) == 2]
        self.assertLess(pairs[1], 900)
        await asyncio.sleep(0.6)
        self.assertEqual(sorted(len(ids) for _, ids in self.sent), [1, 2, 2], "not at every turn")
        self.assertTrue(await self.until(lambda: self.ids(0) <= set(api.removed), 4.0), self.sent)

    async def test_a_withdrawal_that_ends_during_another_ones_wait(self):
        """A card's hold withdraws a window whose own requests are still out (due passes such a pair by: its placement withdraws it); they
        are answered, and the withdrawal — a 429 — with them, while the loop waits for another window's answer: taken up in that very
        turn, not lost till the pair's next try, fifteen seconds on."""
        ctl, api = await self.book(2, [1_800_000, 700])
        held = self.pairs[0]
        held.update(key="SKHYNIX-15M", start_ms=ctl.now() + 1_830_000)
        ctl.ledger.save(held)
        ctl.card_hold = lambda rolling: "停牌" if rolling.key == "SKHYNIX-15M" else ""
        ctl.placing.add(held["slug"])
        second = asyncio.Event()

        async def how(nth, ids):
            if ids & self.ids(1):
                second.set()
                await asyncio.sleep(0.15)
            elif nth == 1:
                await second.wait()
                await asyncio.sleep(0.05)
                ctl.placing.discard(held["slug"])
                raise m.RemoteError("HTTP 429: Too Many Requests", 1)
        self.answer(how)
        self.turn()
        self.assertTrue(await self.until(lambda: self.ids(0) | self.ids(1) <= set(api.removed), 4.0), self.sent)
        self.assertEqual([ids & self.ids(0) != set() for _, ids in self.sent], [True, False, True])

    async def test_the_last_stretchs_second_request_holds_up_nobody(self):
        """The removal asked for again in the last stretch (a 503 at once) is not answered either: the next window's cancel time is kept."""
        ctl, api = await self.book(2, [50, 500])
        never = asyncio.Event()

        async def how(nth, ids):
            if ids & self.ids(0):
                if nth > 1:
                    await never.wait()
                raise m.RemoteError("HTTP 503: upstream unavailable")
        self.answer(how)
        self.turn()
        self.assertTrue(await self.until(lambda: self.ids(1) <= set(api.removed), 4.0), "held up by the first window's second request")
        self.assertLess(self.asks(1)[0], 400)

    async def test_a_pair_is_taken_on_once(self):
        """An operator's pause met by a 429 within the turn: what it left goes in one batch, each pair in it once (withdrawn and ended in
        one turn, a pair is among the turn's due and among the ended withdrawal's)."""
        ctl, api = await self.book(3)
        ctl.manual_pause = True
        batches, plain = [], ctl.remove_pairs

        async def remove_pairs(pairs, **kw):
            batches.append([q["slug"] for q in pairs])
            return await plain(pairs, **kw)
        ctl.remove_pairs = remove_pairs

        async def how(nth, ids):
            if nth == 1:
                raise m.RemoteError("HTTP 429: Too Many Requests", 1)
        self.answer(how)
        self.turn()
        self.assertTrue(await self.until(lambda: not on_book(api), 6.0), on_book(api))
        self.assertEqual([sorted(b) for b in batches], [sorted(q["slug"] for q in self.pairs)] * 2)

    async def test_the_housekeeping_comes_after_the_cancels(self):
        """The hour's move into the archive (a disk's work, in the event loop) falls into the very turn of a cancel time: the removal is out
        before it."""
        ctl, api = await self.book(1, [60])
        seen: list = []
        ctl.archive = lambda now: (seen.append((now, len(self.sent))), setattr(ctl, "archived_ms", now))
        ctl.archived_ms = self.pairs[0]["cancel_ms"] - p.ARCHIVE_EVERY_MS

        async def how(nth, ids):
            await asyncio.sleep(0.05)
        self.answer(how)
        self.turn()
        self.assertTrue(await self.until(lambda: seen, 3.0))
        self.assertGreaterEqual(seen[0][0], self.pairs[0]["cancel_ms"])
        self.assertEqual(seen[0][1], 1)

    async def test_a_cards_hold_waits_for_nobody(self):
        """A stock card's hold withdraws its next hour's windows (check_cards) — that request unanswered, another card's window is still
        withdrawn at its cancel time."""
        ctl, api = await self.book(2)
        held, btc = self.pairs
        held["key"] = "SKHYNIX-15M"
        held["cancel_ms"] = ctl.now() + 1_800_000
        held["start_ms"] = ctl.now() + 1_830_000
        btc["cancel_ms"] = ctl.now() + 400
        ctl.ledger.save_many([held, btc])
        ctl.card_hold = lambda rolling: "SK 海力士 停牌" if rolling.key == "SKHYNIX-15M" else ""
        never = asyncio.Event()

        async def how(nth, ids):
            if ids & self.ids(0):
                await never.wait()
        self.answer(how)
        self.turn()
        self.assertTrue(await self.until(lambda: self.ids(1) <= set(api.removed), 4.0), "the card's hold held the other card's window up")
        self.assertLess(self.asks(1)[0], 400)
        self.assertEqual((held["phase"], held["reason"], len([1 for _, ids in self.sent if ids & self.ids(0)])), ("closing", "SK 海力士 停牌", 1))

    async def test_a_stopped_cards_windows_go_a_portion_at_a_time(self):
        """A card its own loss line stopped (due: a portion of its windows a turn): the next portion goes once the last one is answered, as when
        the loop waited for it — handed out at every turn they queued at the key's pace, and the windows of the other cards
        reaching their cancel time behind them. One that does is withdrawn on time meanwhile, in a request of its own."""
        for ahead in (700, 0):  # (its cancel time later on, or reached in the very turn the first portion goes)
            with self.subTest(ahead):
                ctl, api = await self.book(9, [1_800_000 + 60_000 * k for k in range(8)] + [ahead], PREOPEN_CARD_MAX_DAILY_LOSS_USD="50")
                limit = ctl.remove_limit()
                limit.ok, limit.cap, limit.at = 1, 2, NOW  # one id a request: a portion is two pairs (card_stop_batch)
                self.assertEqual(ctl.card_stop_batch(), 2)
                for k, pair in enumerate(self.pairs):
                    pair.update(key="BTC-15M" if k < 8 else "SKHYNIX-15M", start_ms=pair["cancel_ms"] + 20_000)
                ctl.ledger.save_many(self.pairs)
                ctl.card_stops = {"BTC-15M": {"day": ctl.beijing_day(), "line": 50.0, "pnl": -60.0, "at": ctl.now()}}
                ctl.mark_card_stops()
                ctl.card_checked_ms = ctl.now() + 10 ** 9  # (the stock cards' holds are not this test's)
                go = asyncio.Event()

                async def how(nth, ids):
                    if not ids & self.ids(8):
                        await go.wait()
                self.answer(how)
                self.turn()
                self.assertTrue(await self.until(lambda: self.ids(8) <= set(api.removed), 4.0), "held up by the stopped card's")
                self.assertLess(self.asks(8)[0], 400)
                self.assertTrue(await self.until(lambda: self.pairs[8]["phase"] == "closed", 1.0), "...and booked with its own answers")
                await asyncio.sleep(0.6)
                asked = set().union(*(ids for _, ids in self.sent)) - self.ids(8)
                self.assertEqual(asked, self.ids(0) | self.ids(1), "the soonest two windows: the first portion alone, two turns on")
                self.assertTrue(all(ids <= self.ids(8) or not ids & self.ids(8) for _, ids in self.sent))
                at = ctl.now()
                go.set()
                self.assertTrue(await self.until(lambda: not on_book(api), 6.0), on_book(api))
                self.assertLess(ctl.now() - at, 3000, "each portion on the heels of the last one's answer")
                firsts = {k: min(t for t, ids in self.sent if ids & self.ids(k)) for k in range(8)}
                self.assertEqual(sorted(firsts, key=lambda k: (firsts[k], k)), list(range(8)), "the soonest window first")
                await self.close()

    async def test_what_a_rate_limit_left_is_taken_on_when_its_answer_comes(self):
        """An operator's pause; the withdrawal's answer — a 429 — comes after the loop has gone on (700 ms): what it left goes in batches
        beside the loop at once, as when the loop waited for it, not at the pairs' retry fifteen seconds on."""
        ctl, api = await self.book(3)
        ctl.manual_pause = True

        async def how(nth, ids):
            if nth == 1:
                await asyncio.sleep(0.7)
                api.blocked_until = time.monotonic() + 0.3
                raise m.RemoteError("HTTP 429: Too Many Requests", 1)
        self.answer(how)
        self.turn()
        began = time.monotonic()
        self.assertTrue(await self.until(lambda: not on_book(api), 6.0), on_book(api))
        self.assertLess(time.monotonic() - began, 5.0)
        self.assertEqual(len(self.sent), 2, "one more request: the batch beside the loop")

    async def test_an_error_in_a_withdrawal_ends_the_loop_as_before(self):
        """A withdrawal that raises (a fault of the program's: Predict's refusals and a ledger that cannot be written are dealt with inside it)
        ends the loop with that error — the mode then stops, says so and starts again — and the ones still out end with it."""
        ctl, api = await self.book(2, [50, 250])
        never = asyncio.Event()

        async def how(nth, ids):
            await never.wait()
        self.answer(how)
        plain = ctl.remove_pairs

        async def remove_pairs(pairs, **kw):
            if pairs[0]["slug"] == self.pairs[1]["slug"]:
                await asyncio.sleep(0.02)
                raise RuntimeError("injected")
            return await plain(pairs, **kw)
        ctl.remove_pairs = remove_pairs
        with self.assertRaisesRegex(RuntimeError, "injected"):
            await asyncio.wait_for(self.turn(), 5)
        self.assertEqual(ctl.asides, {})

    async def test_the_loops_end_ends_its_withdrawals(self):
        for how_ended in ("stopped", "cancelled"):
            with self.subTest(how_ended):
                ctl, api = await self.book(1, [20])
                never = asyncio.Event()

                async def how(nth, ids):
                    await never.wait()
                self.answer(how)
                task = self.turn()
                self.assertTrue(await self.until(lambda: self.sent, 3.0))
                self.assertEqual((len(ctl.asides), ctl.rest_cleared(ctl.now())), (1, False), "a withdrawal under way: nothing is wound down yet")
                ctl.stop.set() if how_ended == "stopped" else task.cancel()
                await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 3)
                self.assertEqual((ctl.asides, ctl.asking, dict(ctl.bulk_slugs)), ({}, {}, {}))
                await self.close()

    async def test_a_wind_down_waits_for_the_withdrawals_under_way(self):
        ctl, api = await self.book(1)
        pair = self.pairs[0]
        for o in pair["orders"].values():
            o["state"] = "final"
        pair.update(phase="closed", accounted=True)
        ctl.ledger.save(pair)
        self.assertTrue(ctl.rest_cleared(ctl.now()), "nothing left")
        gate = asyncio.Event()
        task = ctl.beside(gate.wait(), [])
        self.assertFalse(ctl.rest_cleared(ctl.now()))
        gate.set()
        await task
        self.assertFalse(ctl.rest_cleared(ctl.now()), "its end still to be taken up")
        task2 = ctl.asides.pop(task)
        self.assertEqual(task2, [])
        self.assertTrue(ctl.rest_cleared(ctl.now()))

    async def test_a_second_withdrawals_mark_outlives_the_first(self):
        """asked_lately: the mark is the latest request's own — the first one's end does not take it off."""
        ctl, api = await self.book(1, [0])
        pair = self.pairs[0]
        ctl.launch_reconcile = lambda pair: None  # (what a failed removal goes on with: not this test's)
        gates = [asyncio.Event(), asyncio.Event(), asyncio.Event()]

        async def how(nth, ids):
            await gates[nth - 1].wait()
            raise m.RemoteError("HTTP 503: upstream unavailable")
        self.answer(how)
        self.assertFalse(ctl.asked_lately(pair))
        one = asyncio.create_task(ctl.remove_pairs([pair], patient=False))
        self.assertTrue(await self.until(lambda: len(self.sent) == 1))
        self.assertTrue(ctl.asked_lately(pair))
        two = asyncio.create_task(ctl.remove_pairs([pair], patient=False))
        self.assertTrue(await self.until(lambda: len(self.sent) == 2))
        gates[0].set()
        await one
        self.assertTrue(ctl.asked_lately(pair), "the second is still out")
        with patch.object(p, "SPRINT_MS", 0):
            self.assertFalse(ctl.asked_lately(pair), "...but not for ever: SPRINT_MS")
        gates[1].set()
        await two
        self.assertEqual((ctl.asked_lately(pair), ctl.asking), (False, {}))
        three = asyncio.create_task(ctl.remove_pairs([pair], patient=True))  # its turn may come late (a cooldown waited out): it marks nothing
        self.assertTrue(await self.until(lambda: len(self.sent) == 3))
        self.assertFalse(ctl.asked_lately(pair))
        three.cancel()
        await asyncio.gather(three, return_exceptions=True)

    # --- how long an answer is waited for ------------------------------------------------------------------------------------------
    def client(self, waits: list):
        """The real client (live.PredictApi), its signed-in requests answered here: (path, ids, timeout) noted in ``waits``."""
        api = L.PredictApi("https://api.predict.fun/v1", "key", None)

        async def authed(method, path, body=None, params=None, timeout=L.API_TIMEOUT, priority=False, **kw):
            ids = (body.get("data") or body)["ids"]
            waits.append((path, len(ids), timeout))
            return {"success": True, "data": {"removed": list(ids), "noop": []}}
        api.authed = authed
        return api

    async def test_a_removal_in_its_last_stretch_waits_four_seconds(self):
        ctl, api = await self.book(8, [0, 0, 0, 0])
        waits: list = []
        ctl.cancel_api = self.client(waits)
        near, far, v2 = self.pairs[:4], self.pairs[4:], self.pairs[1]
        self.assertEqual([ctl.in_sprint(pair) for pair in self.pairs], [True] * 4 + [False] * 4)
        v2["protocol"] = m.PREDICT_PROTOCOL
        await ctl.cancel_many([near[0]], "到时撤单或真实交易暂停", free=True, patient=False)
        await ctl.cancel_many([v2], "到时撤单或真实交易暂停", free=True, patient=False)
        await ctl.cancel_many([near[2], far[0]], "暂停", free=True, patient=False)  # a pause: one batch with an order in its last stretch in it
        self.assertEqual(waits, [("/orders/remove", 2, 4), ("/v2/orders/remove", 2, 4), ("/orders/remove", 4, 4)])
        waits.clear()
        await ctl.cancel_many([far[1]], "暂停", free=True, patient=False)  # hours ahead: Predict's time to answer as before
        await ctl.cancel_many([near[3]], "设置不同", free=True, patient=True)  # in batches beside the loop, patient: the same
        self.assertEqual(waits, [("/orders/remove", 2, L.API_TIMEOUT)] * 2)
        waits.clear()
        self.assertEqual((L.REMOVE_WAIT.get(), p.CANCEL_ANSWER_S, L.API_TIMEOUT), (None, 4, 12), "nothing of it left behind")
        # one order at a time (cancel_pair): the last stretch's the same, the others' as ever
        for pair, wait in ((far[2], L.API_TIMEOUT), (far[3], p.CANCEL_ANSWER_S)):
            if wait == p.CANCEL_ANSWER_S:
                pair["cancel_ms"] = ctl.now()
            await ctl.cancel_pair(pair, "撤单状态核对")
            self.assertEqual({w for _, _, w in waits}, {wait})
            waits.clear()
        self.assertIsNone(L.REMOVE_WAIT.get())

    async def test_a_big_batch_has_its_second_a_hundred(self):
        await self.book(1)
        self.assertEqual([L.remove_timeout(n) for n in (1, 20, 119, 120, 320)], [12, 12, 12, 13, 15], "as before")
        token = L.REMOVE_WAIT.set(4)
        try:
            self.assertEqual([L.remove_timeout(n) for n in (1, 20, 119, 120, 320)], [4, 4, 4, 5, 7])
        finally:
            L.REMOVE_WAIT.reset(token)
        # side by side, each request with its own wait: one worker's is not another's
        waits: list = []
        api, limit = self.client(waits), L.RemoveLimit(ok=2, cap=3, at=NOW)
        await L.remove_in_batches(api, [str(i) for i in range(8)], limit, workers=4, patient=False, now_ms=lambda: NOW,
                                  answer_s=lambda ids: 4 if "0" in ids or "5" in ids else None)
        self.assertEqual(sorted(w for _, _, w in waits), [4, 4, 12, 12])

    # --- who holds the cancel client's slots ----------------------------------------------------------------------------------------
    async def test_single_removals_and_reads_leave_a_cancel_time_its_slots(self):
        ctl, api = await self.book(12)
        self.assertGreaterEqual(p.CANCEL_SLOTS, 2 * p.CANCEL_PARALLEL + p.CANCEL_SINGLES + L.PredictApi.READ_PARALLEL,
                                "two rounds of a cancel time's batches beside the single orders and the reads, all unanswered")
        flying, most, go = [0], [0], asyncio.Event()

        async def how(nth, ids):
            flying[0] += 1
            most[0] = max(most[0], flying[0])
            await go.wait()
            flying[0] -= 1
        self.answer(how)
        tasks = [asyncio.create_task(ctl.cancel_pair(pair, "撤单状态核对")) for pair in self.pairs]
        self.assertTrue(await self.until(lambda: flying[0] >= p.CANCEL_SINGLES))
        await asyncio.sleep(0.05)
        self.assertEqual(most[0], p.CANCEL_SINGLES, "twelve pairs' removals: eight at a time")
        go.set()
        await asyncio.gather(*tasks)
        self.assertEqual((on_book(api), most[0]), ([], p.CANCEL_SINGLES))

    # --- P3-034: a batch refused whole ------------------------------------------------------------------------------------------------
    async def test_a_refused_batch_is_split_at_once(self):
        await self.book(1)
        ids = [str(i) for i in range(40)]
        api, limit = TP.BulkApi(bad={"7"}, slow=0.05), L.RemoveLimit(ok=40, at=NOW)
        r = await L.remove_in_batches(api, ids, limit, workers=4, patient=False)
        self.assertEqual((r["failed"], sorted(r["removed"], key=int), r["left"], r["halted"]), (["7"], [i for i in ids if i != "7"], [], ""))
        self.assertEqual([len(c) for c in api.calls][:3], [40, 20, 20], "its halves, side by side")
        self.assertGreaterEqual(api.most, 2)
        self.assertLessEqual(len(api.calls), 13, "down to the one id: two requests a halving")
        self.assertEqual((limit.cap, limit.soft), (0, 0), "one id's refusal says nothing of the size")
        self.assertIn("HTTP 400", r["errors"][-1])
        # both halves refused: the request itself — given up as before, nothing "left" (the caller's per-order path has them)
        api = TP.BulkApi(refuse_all="HTTP 400: maintenance")
        r = await L.remove_in_batches(api, ids, L.RemoveLimit(ok=40, at=NOW), workers=4, patient=False)
        self.assertEqual((sorted(r["failed"], key=int), r["left"], r["removed"], len(api.calls), r["halted"]), (ids, [], [], 3, ""))
        # too many ids at once: both halves go through — the size, noted for the next withdrawal
        api, limit = TP.BulkApi(cap=30), L.RemoveLimit(ok=40, at=NOW)
        r = await L.remove_in_batches(api, ids, limit, workers=4, patient=False)
        self.assertEqual((len(r["removed"]), [len(c) for c in api.calls], limit.soft), (40, [40, 20, 20], 40))

    async def test_one_windows_refused_orders_hold_no_other_batch_back(self):
        """A pause: every resting order in one withdrawal, both orders of one window refused by Predict, each in another half of its batch.
        The others' batches all get their one try — both halves refused used to leave every batch not sent yet for later, one
        pair's reconcile after the other, a minute and more on a big book — and only the refused batch's own are given up."""
        await self.book(1)
        ids = [str(i) for i in range(400)]
        for workers in (1, 4, 8):
            api = TP.BulkApi(bad={"49", "50"}, slow=0.002)
            r = await L.remove_in_batches(api, ids, L.RemoveLimit(ok=20, cap=21, at=NOW), workers=workers, patient=False)
            self.assertEqual((r["left"], r["halted"], r["unanswered"]), ([], "", []), workers)
            self.assertLessEqual({"49", "50"}, set(r["failed"]))
            self.assertLessEqual(set(r["failed"]), {str(i) for i in range(40, 60)}, "of that batch alone")
            self.assertEqual(len(r["removed"]) + len(r["failed"]), 400)
            self.assertLessEqual(len(api.calls), 20 + 4, "twenty batches, and what splitting the one took")
        # every request refused: no splitting of every batch of a big book down to its orders
        api = TP.BulkApi(refuse_all="HTTP 400: maintenance", slow=0.002)
        r = await L.remove_in_batches(api, ids, L.RemoveLimit(ok=20, cap=21, at=NOW), workers=4, patient=False)
        self.assertEqual((len(r["failed"]), r["left"], r["halted"]), (400, [], ""))
        self.assertLessEqual(len(api.calls), 20 + 2 * 4 + 2)
        # patient (a settings change, the mode switched off: in batches beside the loop, tried again): it stops there, as ever
        api = TP.BulkApi(refuse_all="HTTP 400: maintenance", slow=0.002)
        r = await L.remove_in_batches(api, ids, L.RemoveLimit(ok=20, cap=21, at=NOW), workers=1, patient=True)
        self.assertEqual((r["halted"], len(api.calls), len(r["left"]), r["failed"]), ("refused", 3, 400, []))

    async def test_every_batch_goes_out_before_a_refused_ones_halves(self):
        """A pause over a big book with a refusal in its first batch: what was never asked for comes first, at any number side by side —
        a rate limit, or the time running out, during the halving would have left whole batches on the book unasked."""
        await self.book(1)
        ids = [str(i) for i in range(200)]
        for workers in (1, 4):
            api = TP.BulkApi(bad={"3"}, slow=0.002)
            r = await L.remove_in_batches(api, ids, L.RemoveLimit(ok=20, cap=21, at=NOW), workers=workers, patient=False, now_ms=lambda: NOW)
            self.assertEqual((r["failed"], len(r["removed"]), r["left"]), (["3"], 199, []), workers)
            first = [tuple(c) for c in api.calls[:10]]
            self.assertEqual((sorted(len(c) for c in first), {i for c in first for i in c}), ([20] * 10, set(ids)), "each of the ten once, then the halves")
        # patient (tried again and again): a refused batch is seen through at once, as ever
        api = TP.BulkApi(bad={"3"}, slow=0.0)
        r = await L.remove_in_batches(api, ids, L.RemoveLimit(ok=20, cap=21, at=NOW), workers=1, patient=True, now_ms=lambda: NOW)
        self.assertEqual((r["failed"], len(r["removed"]), [len(c) for c in api.calls[:3]]), (["3"], 199, [20, 10, 10]))
        # every request refused: the twenty batches, two halves of one — and what waits to be split is given up unsent, refused whole
        # already. With one batch taken it is the ids: every refused one's halves have their try
        ids = [str(i) for i in range(400)]
        for bad, workers, most in (({}, 1, 20 + 2), ({}, 4, 20 + 2 * 4), (set(ids) - {str(i) for i in range(20)}, 1, 20 + 2 * 19 + 2)):
            api = TP.BulkApi(bad=bad, refuse_all="" if bad else "HTTP 400: maintenance", slow=0.001)
            r = await L.remove_in_batches(api, ids, L.RemoveLimit(ok=20, cap=21, at=NOW), workers=workers, patient=False, now_ms=lambda: NOW)
            self.assertEqual((len(r["failed"]), len(r["removed"]), r["left"], r["halted"]), (400 - 20 * bool(bad), 20 * bool(bad), [], ""))
            self.assertTrue(20 + 2 <= len(api.calls) <= most, (workers, len(api.calls)))
        api = TP.BulkApi(bad={*(str(i) for i in range(20, 40)), "45"}, slow=0.001)
        r = await L.remove_in_batches(api, ids, L.RemoveLimit(ok=20, cap=21, at=NOW), workers=1, patient=False, now_ms=lambda: NOW)
        self.assertEqual(sorted(r["failed"], key=int), [str(i) for i in range(20, 50)], "one window's orders and the half with the 45: the 50-59 went")

    async def test_what_is_not_a_refusal_has_its_one_try(self):
        await self.book(1)
        ids = [str(i) for i in range(40)]
        for text, failed, left, halted in (("网络错误 (TimeoutError)", ids, [], ""), ("HTTP 503: upstream unavailable", ids, [], ""),
                                           ("HTTP 403: forbidden", [], ids, "systemic")):
            api = TP.BulkApi(refuse_all=text)
            r = await L.remove_in_batches(api, ids, L.RemoveLimit(ok=40, at=NOW), workers=4, patient=False)
            self.assertEqual((sorted(r["failed"], key=int), sorted(r["left"], key=int), r["halted"], len(api.calls)), (failed, left, halted, 1), text)
        # a single id refused, or left out of the answer: given up at once, as before
        api = TP.BulkApi(bad={"7"})
        r = await L.remove_in_batches(api, ["7"], L.RemoveLimit(), workers=1, patient=False)
        self.assertEqual((r["failed"], r["left"], len(api.calls)), (["7"], [], 1))

    async def test_one_order_predict_will_not_take_keeps_no_other_on_the_book(self):
        """Six windows at one cancel time, one order of theirs refused by Predict (with it, the whole request): the other eleven are off
        the book in the same withdrawal — half a second, not the next try's two seconds on (which sent the same batch again)."""
        ctl, api = await self.book(6, [50] * 6)
        bad = sorted(self.ids(3))[0]

        async def how(nth, ids):
            await asyncio.sleep(0.02)
            if bad in ids:
                raise m.RemoteError("HTTP 400: order not cancellable")
        self.answer(how)
        self.turn()
        others = set().union(*(self.ids(k) for k in range(6))) - {bad}
        self.assertTrue(await self.until(lambda: others <= set(api.removed), 3.0), sorted(others - set(api.removed)))
        self.assertLess(self.ctl.now() - self.pairs[0]["cancel_ms"], 1500)
        self.assertEqual(on_book(api), [bad])
        self.assertTrue(all(int(pair.get("bulk_refused") or 0) == 0 for pair in self.pairs))


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(Apart))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("CANCEL_APART_OK")
