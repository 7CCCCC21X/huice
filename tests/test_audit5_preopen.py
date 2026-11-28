"""1.154.85 — an outside audit of the pre-open mode (11-28): the findings that held and were fixed.

- B-01 / NEW-05: a pair another pass began to withdraw while its two requests waited their turn (a card's hold, an operator's
  stop, its market's status), their gate then refusing both, was deleted by place_pair (nothing of it placed) while that pass
  still held it — a reconcile waiting behind a big withdrawal's. The window was placed again under the same key, and the
  reconcile's save wrote the old record over the new pair's, in memory and in the file: the new orders rested on Predict with
  nothing to withdraw them at their cancel time and their money not reserved. Now the record is kept (closed, released) and the
  window quoted again under a new attempt; the old pass's late save lands under the record's own new key.
- X09: the send gate (before_send) asked the snapshot's age and the mode's own cap again, not the balance: a snapshot applied
  while the requests waited their turn (the balance down to 0) let a $49 pair go out for Predict to refuse. Now not sent.
- C-03: with PREOPEN_API_KEYS, the first key's cooldown refused every order at that gate, the pairs hold() let through on another
  key included. Now only while no further key is ready: the order goes out on a ready one, never on the cooling key (its own
  client refuses it), and a cancel is no business of that gate.
- #10: a controller that went fast after its start (the limits said by Predict's first answers) took a 429 already on the key
  for a refusal at its new paces: the pace cut to its floor for the rest of the process, and a false notice. Now only later ones.
- N01: an order the account's list shows that its record knows by hash alone takes its id from the snapshot (the withdrawals go
  by id), and withdraw_all's reply names the id-less orders that may still rest as 结果未知.

Run: python tests/test_audit5_preopen.py
"""
import asyncio
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401
import main as m
import preopen as p
import test_fast as tf  # (its pacer tables' keeping and the key's limits as Predict's answers say them)
import test_morekeys as tk  # (its further keys' stand-ins and their tokens)
import test_preopen as tp  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)


async def held(ctl, slug: str) -> dict:
    """The pair once place_pair has saved it and its two requests wait their turn (the Api's ``before``)."""
    for _ in range(200):
        await asyncio.sleep(0)
        pair = ctl.ledger.rows.get(slug)
        if pair is not None and all(o["state"] == "placing" for o in pair["orders"].values()):
            return pair
    raise AssertionError("the pair never got to its requests")


class Audit5PreopenTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_record_another_pass_withdraws_is_never_written_over_the_windows_next_pair(self):
        folder = tempfile.mkdtemp()
        mk = tp.market()
        ctl, api, clock = tp.controller([mk], STATE_DB=str(Path(folder) / "s.sqlite3"))
        c = p.candidate(mk, tp.NOW, ctl.owner.config, ctl.settings)
        key = c["slug"]
        turn = asyncio.Event()

        async def waiting():
            await turn.wait()
        api.before = waiting  # both requests wait for a token of the key's pace
        ctl.reconcile_gate = asyncio.Semaphore(0)  # ...and the reconciles theirs, behind a big withdrawal's
        ctl.placing.add(key)  # (as the placement worker marks it)
        placing = asyncio.create_task(ctl.place_pair(c))
        old = await held(ctl, key)
        # a card's hold withdraws its near windows meanwhile (check_cards): the pair is closing, its reconcile queued
        await ctl.cancel_many([old], "BTC 现价 1.00 距涨停 1.00 不足 1%", free=True)
        turn.set()
        self.assertEqual(await placing, "")
        ctl.placing.discard(key)
        self.assertEqual(api.sent, [], "their gate refused both: nothing went out")
        # the hold lifted: the discovery quotes the window again (the old record, kept, steps aside: a new attempt, a new salt)
        strikes, st = ctl.ledger.strikes(), {"pending": 0, "found": 0}
        wanted = [w for w in ctl.wanted_levels(key, c["start_ms"], strikes, st, c["key"]) if w[0] == key]
        self.assertEqual(len(wanted), 1)
        ctl.enqueue(mk, key, wanted, p.Attempts(ctl.ledger), st)
        _, _, item = ctl.queue.get_nowait()
        api.before = None
        self.assertEqual(await ctl.place_pair(item), "")
        new = ctl.ledger.rows[key]
        self.assertIsNot(new, old)
        self.assertEqual({o["state"] for o in new["orders"].values()}, {"open"})
        # ...and the old pass gets its turn at last: never written over the new pair
        ctl.reconcile_gate.release()
        ctl.reconcile_gate.release()
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
        self.assertIs(ctl.ledger.rows[key], new, "the window's record is the pair resting on Predict")
        conn = sqlite3.connect(ctl.settings.db)
        body = json.loads(conn.execute("SELECT body FROM pairs WHERE slug=?", (key,)).fetchone()[0])
        conn.close()
        self.assertEqual({o["id"] for o in body["orders"].values()}, {o["id"] for o in new["orders"].values()}, "the file holds the new pair")
        self.assertGreater(ctl.risk(), 0, "its money reserved")
        # its cancel time: withdrawn as any pair
        clock.ms = new["cancel_ms"]
        self.assertIn(new, ctl.due(clock.ms))
        await ctl.cancel_many([new], "到时撤单或真实交易暂停", free=True)
        self.assertEqual(sorted(api.removed), sorted(o["id"] for o in new["orders"].values()))
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
        # the old record: kept under its own new key, closed and released, the hold's doing (no strike); the new pair its next attempt
        self.assertIs(ctl.ledger.rows[f"{key}@0"], old)
        self.assertTrue(old["accounted"] and old["phase"] == "closed" and old.get("free"), old)
        self.assertFalse(p.counts_against(old), "the hold's doing, not the window's")
        self.assertEqual((item["attempt"], new["attempt"]), (1, 1))
        ctl.ledger.close()

    async def test_no_pair_goes_out_past_the_balance_a_snapshot_found_on_its_way(self):
        mk = tp.market()
        ctl, api, clock = tp.controller([mk])
        c = p.candidate(mk, tp.NOW, ctl.owner.config, ctl.settings)
        turn = asyncio.Event()

        async def waiting():
            await turn.wait()
        api.before = waiting
        placing = asyncio.create_task(ctl.place_pair(c))
        pair = await held(ctl, c["slug"])
        price, shares = p.pair_quote(pair)
        # the account snapshot applied while the requests waited: a fill elsewhere took the USDT
        ctl.balance, ctl.account_at = 0.0, clock.ms
        turn.set()
        self.assertEqual(await placing, "")
        self.assertEqual(api.sent, [], "not one side sent")
        self.assertNotIn(c["slug"], ctl.ledger.rows, "nothing of it placed: no record, the window placed afresh later")
        self.assertEqual(ctl.error, f"可用USDT 0.00U 不够一场双边（{2 * price * shares:g}U），不再发送")
        # a pair's worth is enough, as under the lock (budget_problem): sent
        api.before = None
        ctl.balance = 2 * price * shares
        self.assertEqual(ctl.budget_problem(2 * price * shares, price * shares), "")
        self.assertEqual(await ctl.place_pair(c), "")
        self.assertEqual(len(api.sent), 2)
        self.assertEqual({o["state"] for o in ctl.ledger.rows[c["slug"]]["orders"].values()}, {"open"})
        ctl.ledger.close()


    async def test_an_order_known_by_hash_alone_takes_its_id_from_the_account_list(self):
        """N01 (a): the withdrawals go by id; an order whose answer went missing had none and was in no batch."""
        folder = tempfile.mkdtemp()
        mk = tp.market()
        ctl, api, clock = tp.controller([mk], STATE_DB=str(Path(folder) / "s.sqlite3"))
        c = p.candidate(mk, tp.NOW, ctl.owner.config, ctl.settings)
        await ctl.place_pair(c)
        pair = ctl.ledger.rows[c["slug"]]
        down = pair["orders"]["down"]
        oid = down["id"]
        down.update(id="", api_hash="", state="unknown")  # (its answer went missing: the order rests, its record knows its hash alone)
        pair["phase"] = "closing"
        ctl.ledger.save(pair)
        self.assertEqual(sorted(p.removable_ids(pair)), [pair["orders"]["up"]["id"]])
        await ctl.account()  # the account's list shows it, open, with its id
        self.assertEqual((down["id"], down["state"]), (oid, "unknown"))
        conn = sqlite3.connect(ctl.settings.db)
        body = json.loads(conn.execute("SELECT body FROM pairs WHERE slug=?", (c["slug"],)).fetchone()[0])
        conn.close()
        self.assertEqual(body["orders"]["down"]["id"], oid, "saved with the pair")
        # the emergency stop's withdrawal: both in its batch, nothing left to name
        self.assertEqual(await ctl.withdraw_all("紧急停止"), "")
        self.assertEqual(sorted(api.removed), sorted([pair["orders"]["up"]["id"], oid]))
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
        ctl.ledger.close()

    async def test_an_order_with_no_id_that_may_rest_is_named_by_the_withdrawal(self):
        """N01 (b): counted by their ids alone, such orders left the reply empty — the emergency stop's ✅ — while one could rest."""
        for alive in (True, False):
            mk, other = tp.market(), tp.market(at=tp.NOW + 2_700_000, mid=124)
            ctl, api, clock = tp.controller([mk, other])
            pairs = []
            for market in (mk, other):
                c = p.candidate(market, tp.NOW, ctl.owner.config, ctl.settings)
                await ctl.place_pair(c)
                pairs.append(ctl.ledger.rows[c["slug"]])
            lost, flying = pairs[0]["orders"]["down"], pairs[1]["orders"]["up"]
            for row in list(api.rows.values()):
                if row["id"] in (lost["id"], flying["id"]):
                    del api.rows[row["order"]["hash"]]  # (not on the account's list, nor found by its hash yet)
            lost.update(id="", api_hash="", state="unknown")  # its answer went missing
            flying.update(id="", api_hash="", state="placing")  # its answer still on its way
            for pair in pairs:
                ctl.ledger.save(pair)
            ctl.alive = alive
            line = await ctl.withdraw_all("紧急停止")
            self.assertIn("2 张下单结果未知（没有订单号，这次撤不到：可能没下成，也可能还挂着；", line)
            self.assertTrue(line.startswith("预挂单有 2 张" if alive else "预挂模式已停止：2 张"), line)
            self.assertEqual(len(api.removed), 2, "the two with an id withdrawn, as before")
            await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
            # past their signed expiry neither can rest: not named
            clock.ms = max(pr["expires"] for pr in pairs) * 1000
            self.assertEqual(ctl.unknown_orders(clock.ms), 0)
            ctl.ledger.close()


class FurtherKeysTests(unittest.IsolatedAsyncioTestCase):
    """C-03 — the stand-ins of test_morekeys for the mode's keys (its pacer tables kept as it keeps them)."""
    setUp, tearDown = tk.MoreKeys.setUp, tk.MoreKeys.tearDown

    async def test_a_pair_goes_out_on_a_ready_key_while_the_first_cools_down(self):
        ctl, api, clock = tp.controller(**tk.KEYS)
        api.api_key, api.low = "pre-key", True
        e2, e3 = tk.stand_in(ctl, api, "k2"), tk.stand_in(ctl, api, "k3")
        ctl.more, ctl.lent_api = [e2, e3], None
        c2 = tk.stand_in(ctl, api, "k2")  # (key 2's cancel client)
        ctl.more_cancel, ctl.cancel_made = {id(e2): c2}, ctl.cancel_api
        tk.bucket("pre-key", 8.0), tk.bucket("k2", 8.0), tk.bucket("k3", 8.0)
        api.blocked_until = time.monotonic() + 20  # the first key waits out a 429
        self.assertEqual(ctl.hold(), "", "another of the mode's keys carries the pairs")
        mk = tp.market()
        c = p.candidate(mk, tp.NOW, ctl.owner.config, ctl.settings)
        self.assertEqual(await ctl.place_pair({**c, "market": mk, "read_ms": tp.NOW}), "")
        self.assertEqual((len(e2.sent), len(api.sent), len(e3.sent)), (2, 0, 0), "both on the ready key, none on the cooling one")
        pair = ctl.ledger.rows[c["slug"]]
        self.assertEqual((pair["phase"], {o["state"] for o in pair["orders"].values()}), ("active", {"open"}))
        body = pair["orders"]["up"]["body"]
        # none of the further keys ready: the first key's cooldown refuses, as before
        e2.blocked_until = e3.blocked_until = time.monotonic() + 20
        self.assertIn("Predict 接口限流冷却中", ctl.before_send(body))
        e2.blocked_until = e3.blocked_until = 0.0
        self.assertEqual(ctl.before_send(body), "")
        # a request on the cooling key itself is refused by that key's own client, whatever this gate says: nothing goes out there
        own = p.safe_api("https://predict.invalid", "pre-key", ctl.owner.live.wallet, ctl.before_send)
        own.jwt, own.blocked_until = "t", time.monotonic() + 20
        with self.assertRaisesRegex(m.RemoteError, "限流冷却中"):
            await own.create_order(body)
        self.assertEqual(own.calls, 0)
        # its cancel at the cancel time, the first key still cooling: on key 2's cancel client (a cancel never passes that gate)
        c2.rows = e2.rows
        clock.ms = pair["cancel_ms"]
        result = await ctl.cancel_many([pair], "到时撤单或真实交易暂停", free=True)
        ids = sorted(o["id"] for o in pair["orders"].values())
        self.assertEqual((sorted(c2.removed), api.removed, sorted(result["removed"])), (ids, [], ids))
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
        ctl.ledger.close()


class FastTests(unittest.IsolatedAsyncioTestCase):
    """#10 — at Predict's limits (test_fast's pacer tables kept as it keeps them)."""
    setUp, tearDown = tf.Fast.setUp, tf.Fast.tearDown

    async def test_a_429_from_before_the_mode_went_fast_cuts_nothing(self):
        m.PREDICT_PACING = True
        ctl, api, clock = tp.controller(**tf.KEYS)
        m.set_predict_rates(ctl.owner.config)
        api.api_key = "pre-key"  # (the tests' stand-in for the mode's client, on its key)
        self.assertEqual((ctl.fast(), ctl.auto_pending(), ctl.refusals_seen), (False, True, {}))
        # 429s already on the key: one at the usual pace, one in the orders' bucket a controller before this one met at its pace
        m.predict_pacer("pre-key").note_429()
        m.PREDICT_TRADE_PACERS["pre-key"] = m.PredictPacer(1000.0)
        m.PREDICT_TRADE_PACERS["pre-key"].note_429()
        tf.Fast.said("pre-key")  # the first answers say the key's limits: the mode goes fast
        await asyncio.wait_for(ctl.auto_limits(), 3)
        self.assertTrue(ctl.fast())
        paces, told = (ctl.trade_pace, ctl.read_pace), []
        ctl.owner.live_notify = lambda text, key="": told.append(text)
        ctl.fast_watch()
        self.assertEqual(((ctl.trade_pace, ctl.read_pace), told), (paces, []), "not refusals at these paces: no cut, no notice")
        # one at these paces is answered as ever
        time.sleep(0.002)
        m.predict_pacer("pre-key").note_429()
        with self.assertLogs(p.LOG, "WARNING"):
            ctl.fast_watch()
        self.assertEqual(ctl.trade_pace, paces[0])
        self.assertLess(ctl.read_pace, paces[1])
        self.assertEqual(len(told), 1)
        for task in ctl.extra_workers:
            task.cancel()
        await asyncio.gather(*ctl.extra_workers, return_exceptions=True)
        ctl.ledger.close()


if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(case) for case in (Audit5PreopenTests, FurtherKeysTests, FastTests))
    result = unittest.TextTestRunner().run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("AUDIT5_PREOPEN_OK")
