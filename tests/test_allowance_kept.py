"""1.155.32 — the pre-open mode's exchange allowance (preopen.Controller.place_pair, allowance_refresh): a reading kept no longer
than ALLOWANCE_STALE_MS that covers the pair is placed on as it is and read again beside it once it is past ALLOWANCE_MS — the
placement no longer waits for the chain read (an eth_call) there, nor fails with it when the node is out of reach; none kept, one
kept too long, or one short of the pair is read and waited for, as before; a read beside that fails leaves the kept reading,
says so in /preopen and the log; the reads beside end with the mode. Offline.

Run: python tests/test_allowance_kept.py
"""
import asyncio
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P
import test_preopen as T  # (its controller, its fake Predict: a suite of its own, run only as __main__)


class KeptAllowance(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.markets = [T.market(at=T.NOW + k * 900_000, mid=200 + k) for k in (1, 2, 3, 4)]  # four BTC windows, 15 to 60 minutes on
        self.ctl, self.api, self.clock = T.controller(self.markets)
        self.reads = []

    async def asyncTearDown(self):
        for task in [*self.ctl.allowance_tasks, *self.ctl.settling.values()]:
            task.cancel()
        await asyncio.gather(*self.ctl.allowance_tasks, *self.ctl.settling.values(), return_exceptions=True)
        self.ctl.ledger.close()

    def chain(self, answer=10 ** 30, gate=None, error=None):
        """The chain's allowance read stood in for: counted, held on ``gate`` until it is set, then ``error`` raised or ``answer``."""
        async def allowance(key, owner=None):
            self.reads.append(key)
            if gate is not None:
                await gate.wait()
            if error is not None:
                raise error
            return answer
        self.ctl.owner.live.chain.allowance = allowance

    def pair(self, k):
        return P.candidate(self.markets[k], self.clock.ms, self.ctl.owner.config, self.ctl.settings)

    async def until(self, cond, timeout=3.0):
        for _ in range(int(timeout / 0.01)):
            if cond():
                return
            await asyncio.sleep(0.01)
        self.fail(f"waited {timeout:g}s")

    async def first(self):
        """The first pair, nothing kept: its read waited for (no order out before it answers). The exchange's key."""
        gate = asyncio.Event()
        self.chain(gate=gate)
        task = asyncio.create_task(self.ctl.place_pair(self.pair(0)))
        await self.until(lambda: len(self.reads) == 1)
        await asyncio.sleep(0.05)
        self.assertEqual((task.done(), self.api.sent), (False, []), "nothing kept: the read is waited for")
        gate.set()
        self.assertEqual(await asyncio.wait_for(task, 2), "")
        self.assertEqual(len(self.api.sent), 2)
        (exchange, kept), = self.ctl.allowance_cache.items()
        self.assertEqual(kept, (self.clock.ms, 10 ** 30))
        return exchange

    async def test_a_kept_reading_is_placed_on_and_read_again_beside(self):
        exchange = await self.first()
        self.ctl.allowance_cache[exchange] = (self.clock.ms - P.ALLOWANCE_MS - 1_000, 10 ** 30)  # past the minute
        gate = asyncio.Event()
        self.chain(answer=10 ** 31, gate=gate)
        await asyncio.wait_for(self.ctl.place_pair(self.pair(1)), 2)  # placed on the kept reading: the chain not waited for
        self.assertEqual(len(self.api.sent), 4)
        await self.until(lambda: len(self.reads) == 2)  # ...and one read begun beside it
        await asyncio.wait_for(self.ctl.place_pair(self.pair(2)), 2)  # another meanwhile: no second read
        await asyncio.sleep(0.05)
        self.assertEqual((len(self.reads), len(self.api.sent), len(self.ctl.allowance_tasks)), (2, 6, 1))
        gate.set()
        await self.until(lambda: not self.ctl.allowance_tasks)
        self.assertEqual((self.ctl.allowance_cache[exchange], self.ctl.allowance_note), ((self.clock.ms, 10 ** 31), ""))
        await self.ctl.place_pair(self.pair(3))  # read just now: nothing read again
        await asyncio.sleep(0.05)
        self.assertEqual((len(self.reads), len(self.api.sent)), (2, 8))

    async def test_a_reading_kept_too_long_is_waited_for(self):
        exchange = await self.first()
        self.ctl.allowance_cache[exchange] = (self.clock.ms - P.ALLOWANCE_STALE_MS - 1_000, 10 ** 30)
        gate = asyncio.Event()
        self.chain(gate=gate)
        task = asyncio.create_task(self.ctl.place_pair(self.pair(1)))
        await self.until(lambda: len(self.reads) == 2)
        await asyncio.sleep(0.05)
        self.assertEqual((task.done(), len(self.api.sent)), (False, 2), "kept past ALLOWANCE_STALE_MS: the chain first")
        gate.set()
        await asyncio.wait_for(task, 2)
        self.assertEqual((len(self.api.sent), self.ctl.allowance_cache[exchange]), (4, (self.clock.ms, 10 ** 30)))
        self.assertEqual(self.ctl.allowance_tasks, set())

    async def test_a_reading_short_of_the_pair_is_read_again_and_waited_for(self):
        exchange = await self.first()
        self.ctl.allowance_cache[exchange] = (self.clock.ms - 1_000, 1)  # fresh, but one wei
        gate = asyncio.Event()
        self.chain(gate=gate)
        task = asyncio.create_task(self.ctl.place_pair(self.pair(1)))
        await self.until(lambda: len(self.reads) == 2)
        await asyncio.sleep(0.05)
        self.assertEqual((task.done(), len(self.api.sent)), (False, 2), "short of the pair: perhaps raised since — the chain first")
        gate.set()
        await asyncio.wait_for(task, 2)
        self.assertEqual(len(self.api.sent), 4)
        self.ctl.allowance_cache[exchange] = (self.clock.ms - 1_000, 1)
        self.chain(answer=1)  # ...and still short by the chain's own word: refused, nothing sent
        with self.assertRaisesRegex(m.RemoteError, "授权额度不足"):
            await self.ctl.place_pair(self.pair(2))
        self.assertEqual((len(self.reads), len(self.api.sent)), (3, 4))

    async def test_a_read_beside_that_fails_keeps_placing_and_says_so(self):
        exchange = await self.first()
        kept_at = self.clock.ms - 5 * 60_000
        self.ctl.allowance_cache[exchange] = (kept_at, 10 ** 30)
        self.chain(error=m.RemoteError("RPC timeout"))
        with self.assertLogs(P.LOG, "WARNING") as logs:
            self.assertEqual(await asyncio.wait_for(self.ctl.place_pair(self.pair(1)), 2), "")
            await self.until(lambda: not self.ctl.allowance_tasks)
        self.assertEqual(len(self.api.sent), 4, "the node out of reach: placed all the same")
        self.assertEqual(self.ctl.allowance_cache[exchange], (kept_at, 10 ** 30), "the kept reading as it was")
        self.assertIn(f"授权额度：{m.stamp(self.clock.ms)} 后台重读没成（RPC timeout），先按 5 分钟前读到的挂", self.ctl.allowance_note)  # (with its day: 1.155.51)
        self.assertIn(f"超过 {P.ALLOWANCE_STALE_MS // 60_000} 分钟还没读成", self.ctl.allowance_note)
        self.assertIn("RPC timeout", "\n".join(logs.output))
        self.assertIn("\n" + self.ctl.allowance_note, self.ctl.status(), "/preopen says it")
        self.chain()  # the node back: the next placement past the minute reads again, and the word goes
        await self.ctl.place_pair(self.pair(2))
        await self.until(lambda: not self.ctl.allowance_tasks)
        self.assertEqual((len(self.reads), self.ctl.allowance_note, self.ctl.allowance_cache[exchange]), (3, "", (self.clock.ms, 10 ** 30)))
        self.assertNotIn("后台重读", self.ctl.status())

    async def test_any_read_that_succeeds_takes_its_exchange_word_back(self):
        exchange = await self.first()
        self.ctl.allowance_cache[exchange] = (self.clock.ms - 5 * 60_000, 10 ** 30)
        self.chain(error=m.RemoteError("RPC timeout"))
        with self.assertLogs(P.LOG, "WARNING"):
            await self.ctl.place_pair(self.pair(1))
            await self.until(lambda: not self.ctl.allowance_tasks)
        self.ctl.allowance_notes["other"] = "授权额度：另一个交易所的"  # another exchange's word: not this one's to take back
        self.assertIn("后台重读没成", self.ctl.allowance_note)
        self.ctl.allowance_cache[exchange] = (self.clock.ms - P.ALLOWANCE_STALE_MS - 1_000, 10 ** 30)  # kept too long: waited for
        self.chain()
        await self.ctl.place_pair(self.pair(2))  # a read waited for, no read beside — and it succeeds
        self.assertEqual((len(self.ctl.allowance_tasks), len(self.api.sent)), (0, 6))
        self.assertEqual(self.ctl.allowance_note, "授权额度：另一个交易所的")
        self.assertIn("\n授权额度：另一个交易所的", self.ctl.status())
        self.assertNotIn("后台重读", self.ctl.status())


class AllowanceWayOut(unittest.IsolatedAsyncioTestCase):
    async def test_a_read_beside_ends_with_the_mode(self):
        """The mode stopping while a read beside is under way: the read is cancelled with its other tasks, quietly (its callback
        takes a cancellation for what it is: nothing said, nothing raised on the loop)."""
        ctl, api, clock = T.controller()
        gate, said = asyncio.Event(), []
        asyncio.get_running_loop().set_exception_handler(lambda loop, context: said.append(context))

        async def allowance(key, owner=None):
            await gate.wait()
            return 10 ** 30
        ctl.owner.live.chain.allowance = allowance
        ctl.allowance_refresh("std")
        (read,) = ctl.allowance_tasks
        await asyncio.sleep(0.05)
        ctl.stop.set()
        try:
            await asyncio.wait_for(ctl.run(), 10)
            await asyncio.sleep(0.05)
        finally:
            gate.set()
            ctl.ledger.close()
        self.assertTrue(read.cancelled(), read)
        self.assertEqual((ctl.allowance_tasks, ctl.allowance_note, said), (set(), "", []))


if __name__ == "__main__":
    suite = unittest.TestSuite()
    for case in (KeptAllowance, AllowanceWayOut):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(case))
    result = unittest.TextTestRunner().run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("ALLOWANCE_KEPT_OK")
