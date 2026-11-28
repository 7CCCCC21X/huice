"""1.154.83 — PREOPEN_BALANCE_CAP. The owner, with BTC 5-minute and 15-minute windows missing levels on Predict ("好多没挂上"):
2,775 levels invalidated by Predict, 15 refused outright "余额不足", BTC 5-minute's ladder $1,296 a market against a balance of
$830–1,260 — and three refusals ended a level for its window. Chose 改代码:

- a level whose market's bids (this mode's, both sides, every level, its own pair included) would pass the USDT balance of the
  latest account snapshot is held back ("balance": parked BALANCE_RETRY_MS) and placed once the market has room — the levels
  nearest the market first; the status says how many wait and why;
- a refusal of Predict's with the market's bids past the balance then (balance_refused) does not count against MAX_ATTEMPTS — the
  refusals since 1.154.81 too, read off their own figures — and is quoted again REFUSED_RETRY_MS on, room permitting;
- PREOPEN_BALANCE_CAP=off: placed as before, and such a refusal counts as before (cap_off).

Run: python tests/test_balance_cap.py
"""
import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401
import main as m
import preopen as p
import test_preopen as tp  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)


def levels_of(ctl, mk):
    """The window's candidates level by level: 49¢ (the first), 48¢ and 47¢ × 50 a side — $49, $48, $47 a pair."""
    c0 = p.candidate(mk, tp.NOW, ctl.owner.config, ctl.settings)
    assert c0, p.candidate_problem(mk, tp.NOW, ctl.owner.config, ctl.settings)
    return [c0 if not level else {**c0, "slug": f"{c0['slug']}#{level}", "window": c0["slug"], "level": level, "price": price, "shares": "50"}
            for level, price in ((0, None), (1, "0.48"), (2, "0.47"))]


class BalanceCapTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_level_past_the_balance_waits_for_room(self):
        mk, other = tp.market(), tp.market(at=tp.NOW + 2_700_000, mid=124)
        ctl, api, clock = tp.controller([mk, other])
        assert ctl.settings.balance_cap is True, "on by default"
        ctl.balance = 100.0  # the first two levels fit ($49 + $48 = $97), the third would make $144
        c0, c1, c2 = levels_of(ctl, mk)
        self.assertEqual(await ctl.place_pair(c0), "")
        self.assertEqual(await ctl.place_pair(c1), "")
        self.assertEqual(await ctl.place_pair(c2), "balance")
        self.assertNotIn(c2["slug"], ctl.ledger.rows, "nothing sent for it")
        self.assertEqual(ctl.market_bids(ctl.ledger.rows[c0["slug"]]), 97.0)
        why = ctl.room_held[c2["slug"]][1]
        self.assertEqual(why, "这一场挂单合计会到 $144，超过余额 $100")
        ctl.parked[c2["slug"]] = (clock.ms + p.BALANCE_RETRY_MS, c2)  # (as placement_worker parks it)
        line = ctl.room_line()
        self.assertIn("等余额：1 档先不挂", line)
        self.assertIn("这一场挂单合计会到 $144，超过余额 $100", line)
        self.assertIn(ctl.room_line(), ctl.status())
        # another market has its own room: the balance is not shared out between markets
        d0, d1, _ = levels_of(ctl, other)
        self.assertEqual([await ctl.place_pair(c) for c in (d0, d1)], ["", ""])
        # the balance up: placed
        ctl.balance = 200.0
        del ctl.parked[c2["slug"]]
        self.assertEqual(await ctl.place_pair(c2), "")
        self.assertIn(c2["slug"], ctl.ledger.rows)
        self.assertEqual(ctl.room_line(), "", "no longer waiting")
        ctl.ledger.close()

    async def test_the_worker_parks_it_a_minute(self):
        mk = tp.market()
        ctl, api, clock = tp.controller([mk])
        ctl.balance = 60.0
        c0, c1, _ = levels_of(ctl, mk)
        self.assertEqual(await ctl.place_pair(c0), "")
        ctl.queued.add(c1["slug"])
        ctl.queue.put_nowait((p.queue_rank(c1), c1["slug"], c1))
        worker = asyncio.create_task(ctl.placement_worker())
        for _ in range(50):
            await asyncio.sleep(0)
            if c1["slug"] in ctl.parked:
                break
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        at, _ = ctl.parked[c1["slug"]]
        self.assertEqual(at, clock.ms + p.BALANCE_RETRY_MS)
        ctl.ledger.close()

    async def test_off_places_as_before(self):
        mk = tp.market()
        ctl, api, clock = tp.controller([mk], PREOPEN_BALANCE_CAP="off")
        ctl.balance = 100.0
        got = [await ctl.place_pair(c) for c in levels_of(ctl, mk)]
        self.assertEqual(got, ["", "", ""])
        self.assertTrue(ctl.ledger.rows[levels_of(ctl, mk)[2]["slug"]].get("cap_off"))
        ctl.ledger.close()

    def test_a_refusal_past_the_balance_is_not_the_windows(self):
        over = {"refused": True, "refused_ctx": {"usd": 1296.4, "balance": 1225.0}}
        under = {"refused": True, "refused_ctx": {"usd": 616.4, "balance": 1225.0}}
        crossing = {"refused": True, "refused_ctx": {"usd": 1296.4, "balance": 1225.0, "crossing": True}}
        pair = lambda o, **kw: {"orders": {"up": o, "down": {"state": "final", "filled": 0.0}}, "reason": "一边未成交即结束，撤掉另一边", **kw}
        self.assertTrue(p.balance_refused(pair(over)))
        self.assertFalse(p.counts_against(pair(over)), "the balance's doing: not one of the window's three")
        self.assertTrue(p.counts_against(pair(under)), "under the balance: the window's, as before")
        self.assertTrue(p.counts_against(pair(crossing)), "a post-only crossing Predict named: the window's")
        self.assertTrue(p.counts_against(pair(over, cap_off=True)), "placed with the cap off: counted, as before")
        self.assertFalse(p.balance_refused(pair({"refused": True})), "a refusal before 1.154.81 (no figures): counted, as before")
        self.assertIn("当时这一场两边挂单合计超过余额，不算次数", p.refusal_words(pair({**over, "refused_why": "INVALIDATED"})))
        self.assertIn("多半是 post-only 会吃单", p.refusal_words(pair({**under, "refused_why": "INVALIDATED"})))

    async def test_three_refusals_past_the_balance_leave_the_level_open(self):
        mk = tp.market()
        ctl, api, clock = tp.controller([mk])
        c0 = levels_of(ctl, mk)[0]
        self.assertEqual(await ctl.place_pair(c0), "")
        pair = ctl.ledger.rows[c0["slug"]]
        up = pair["orders"]["up"]
        ctl.balance = 30.0  # fills elsewhere took the USDT: the market's $49 is past it now
        api.rows[up["hash"]].update(status="INVALIDATED")
        clock.ms += 10_000
        ctl.account_at, ctl.listed_ids = clock.ms, set()
        await ctl.monitor_pair(pair)
        await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
        self.assertTrue(p.balance_refused(pair), up.get("refused_ctx"))
        key = p.record_key(pair)
        self.assertEqual(ctl.ledger.strikes().get(key, 0), 0, "no strike")
        # three refused records of one level, as the ledger keeps them: under the balance each is a strike — the level ends there —,
        # past it none (the refusals since 1.154.81 alike: read off their own figures)
        def record(n, usd):
            return {**pair, "slug": f"{c0['slug']}@{n}", "attempt": n, "phase": "closed", "accounted": True, "reason": "一边未成交即结束，撤掉另一边",
                    "orders": {"up": {**up, "state": "final", "refused": True, "refused_ctx": {"usd": usd, "balance": 30.0}},
                               "down": {**pair["orders"]["down"], "state": "final"}}}
        for n in (1, 2, 3):
            ctl.ledger.save(record(n, 20.0))
        self.assertEqual(ctl.ledger.strikes().get(key, 0), 3, "under the balance: the window's own, as before")
        for n in (1, 2, 3):
            ctl.ledger.save(record(n, 49.0))
        self.assertEqual(ctl.ledger.strikes().get(key, 0), 0, "past the balance: none")
        ctl.ledger.close()


    async def test_five_tries_a_level(self):
        """1.154.84 (the owner: "加多次数 改成5次，部署后前面的会重新挂"): a level's quotes that ended by its own failure, five at the
        most (three before) — a level that had used its three is quoted again."""
        self.assertEqual(p.MAX_ATTEMPTS, 5)
        mk = tp.market()
        ctl, api, clock = tp.controller([mk])
        c0 = levels_of(ctl, mk)[0]
        self.assertEqual(await ctl.place_pair(c0), "")
        pair = ctl.ledger.rows[c0["slug"]]
        withdrawn = {**pair, "phase": "closed", "accounted": True, "reason": "一边被撤，撤掉另一边",
                     "orders": {side: {**o, "state": "final", "filled": 0.0} for side, o in pair["orders"].items()}}
        self.assertTrue(ctl.supersedable(withdrawn, 3), "three used: two left")
        self.assertTrue(ctl.supersedable(withdrawn, 4))
        self.assertFalse(ctl.supersedable(withdrawn, 5), "five: no more")
        ctl.ledger.close()

if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(BalanceCapTests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("BALANCE_CAP_OK")
