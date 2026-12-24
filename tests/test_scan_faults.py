"""1.155.47 — the read-only audit's P2-032: a window that cannot be read keeps nothing else off the book.

The discovery asks each card's windows in start order. A read that failed ended the whole pass: the card's later windows were not
asked, the other cards' passes were cut short, no known window was read again — and the next pass came to the same window first. One
market Predict could not answer for so kept its card's later windows, and every level waiting to be quoted again, off the book until
it had begun.

Here: a pass goes past a window whose last read failed, which is asked beside the passes — 0.4 s after a failure at first, then after a
twentieth of the time it has failed for, a minute at the most; nothing waits for its answer, however long it hangs. It is the window's
own trouble once another window's read has been answered between two of its failures. While nobody is answered it is Predict's: the
passes ask for the first window and end there, as before, but for one every half minute that goes past what failed; no known window is
read again. A rate limit ends the pass, as before. Entirely offline.

Run: python tests/test_scan_faults.py
"""
import asyncio
import collections
import pathlib
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401
import main as m
import preopen as p
import test_preopen as TP  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)

NOW, MIN = TP.NOW, 60_000
QUARTER = 15 * MIN
FAST = {"PREDICT_API_KEY": "main-key", "PREOPEN_API_KEY": "pre-key", "RULE_API_KEY": "rule-key",
        "PREOPEN_APP_TRADING_PER_MIN": "10000", "PREOPEN_APP_GENERAL_PER_MIN": "5000"}
BOOM = m.RemoteError("HTTP 500: boom")


def slug(n: int, stem: str = "btc") -> str:
    """The ``n``-th quarter from now."""
    return f"{stem}-updown-15m-{(NOW + n * QUARTER) // 1000}"


class Scan(unittest.IsolatedAsyncioTestCase):
    ctl = None

    def scan(self, *listed, known: int = 0, stems=("btc",), **env):
        """A controller whose cards (``stems``) have their next quarters ``listed`` (numbers; every one of 1–24 when none is given),
        the first ``known`` of them known listed and not quoted."""
        numbers = listed or range(1, 25)
        rows = [TP.market(stem, at=NOW + n * QUARTER, mid=1000 * k + n) for k, stem in enumerate(stems, 1) for n in numbers]
        self.ctl, self.api, self.clock = TP.controller(rows, **{"PREOPEN_MARKETS": ",".join(stems), "PREOPEN_AHEAD_MINUTES": "360", **env})
        ctl = self.ctl
        if known:
            for stem in stems:
                ctl.listed_by_card[f"{stem.upper()}-15M"] = NOW + known * QUARTER
        ctl.full_scan_ms = NOW  # (between the minute's full scans, unless the test asks for one)
        self.bad: dict[str, object] = {}  # slug -> what its read does: an exception raised, or a coroutine function awaited first
        self.asked: list[str] = []
        real = self.api.call

        async def call(method, path, **kw):
            name = path.removeprefix("/categories/")
            self.asked.append(name)
            await asyncio.sleep(0)
            how = self.bad.get(name, self.bad.get("*"))
            if callable(how):
                await how()
            elif how is not None:
                raise how
            return await real(method, path, **kw)
        self.api.call = call
        return ctl

    def fault(self, n: int, stem: str = "btc", **more) -> dict:
        """What read_faults holds of a window that failed on its own (asked beside the passes at once, unless said otherwise)."""
        rolling = next(r for r, _ in p.window_starts(self.clock.ms, self.ctl.owner.config, self.ctl.settings) if r.key == f"{stem.upper()}-15M")
        return {"own": 1, "answered": 0, "since": self.clock.ms, "rolling": rolling, "start": NOW + n * QUARTER, "probe": True, "met": 0, "until": 0,
                "at": self.clock.ms, "why": "w", "name": "n", **more}

    async def asyncTearDown(self):
        if self.ctl is not None:
            for task in list(self.ctl.reads_apart.values()):
                task.cancel()
            await asyncio.gather(*self.ctl.reads_apart.values(), return_exceptions=True)
            await TP.PreopenTests.finish(self, self.ctl)

    async def step(self, ms: int = 2_000, probe_only: bool = False) -> list[str]:
        """A pass ``ms`` after the last (the reads beside it answered too): what it asked."""
        self.clock.ms += ms
        self.ctl.account_at = self.clock.ms
        self.asked.clear()
        await self.ctl.discover(probe_only=probe_only)
        await self.beside()
        await asyncio.sleep(0)
        self.assertEqual([t for t in asyncio.all_tasks() if t.get_name() == "preopen-read-turns"], [], "over with the pass, and none begun after it")
        return list(self.asked)

    async def beside(self) -> None:
        if self.ctl.reads_apart:
            await asyncio.wait(self.ctl.reads_apart.values(), timeout=0.05)

    def slow(self, *then, secs: float = 0.02, ms: int = 100, times: int = 1):
        """A window's read that takes a while, ``ms`` on the clock with each of the ``times`` it waits ``secs``. ``then``: what each try comes
        to — an exception raised, None answered —, the last one from then on."""
        left = list(then)

        async def read():
            for _ in range(times):
                self.clock.ms += ms
                await asyncio.sleep(secs)
            how = left.pop(0) if len(left) > 1 else left[0] if left else None
            if how is not None:
                raise how
        return read

    def out(self, name: str) -> None:
        """A read beside the passes that does not come back."""
        self.ctl.reads_apart[name] = asyncio.create_task(asyncio.sleep(30))

    def levels(self) -> list[str]:
        """The levels waiting to be placed, one by one."""
        return [key for _, key, _ in self.ctl.queue._queue] + list(self.ctl.parked)

    def queued(self) -> set[str]:
        return {key for key in self.ctl.queued if "#" not in key}

    # --- the next listings ------------------------------------------------------------------------------------------------------
    async def test_the_cards_later_windows_are_found_past_a_bad_one(self):
        """Three cards, one window of one of them never answered: every other window of the day is found within a few passes."""
        ctl = self.scan(stems=("btc", "eth", "bnb"))
        self.bad[slug(1, "eth")] = BOOM
        for _ in range(4):
            await self.step(500)
        want = {slug(n, s) for s in ("btc", "eth", "bnb") for n in range(1, 25)} - {slug(1, "eth")}
        self.assertEqual(want - self.queued(), set())
        self.assertNotIn(slug(1, "eth"), self.queued())
        self.assertTrue(ctl.faulty(slug(1, "eth")))
        # answered at last: on the book like any other, its failures over
        self.bad.clear()
        await self.step(500)
        self.assertEqual((want | {slug(1, "eth")}) - self.queued(), set())
        self.assertEqual((ctl.read_faults, ctl.faults_line()), ({}, ""))

    async def test_a_card_alone(self):
        """One card: no other is answered beside it, so its own next window is what tells the window's fault from Predict's."""
        ctl = self.scan()
        self.bad[slug(1)] = BOOM
        self.assertEqual(await self.step(500), [slug(1)])
        self.assertEqual((ctl.faulty(slug(1)), ctl.scan_note.endswith(f"；停在 {slug(1).rsplit('-', 1)[-1]}：HTTP 500: boom")), (False, True), ctl.scan_note)
        asked = await self.step(500)
        self.assertEqual((asked.count(slug(1)), asked.count(slug(2)), len(self.queued())), (1, 1, 23))
        self.assertNotIn("停在", ctl.scan_note)
        await self.step(500)
        self.assertTrue(ctl.faulty(slug(1)))

    async def test_several_bad_ones_in_a_row(self):
        """Three bad windows one after the other. With another card answered each pass gets one further. A card alone, where two failures
        in a row are Predict's trouble for all it knows, gets one further every half minute — and then to the day's end at once."""
        ctl = self.scan(stems=("btc", "eth"))
        self.bad.update({slug(n): BOOM for n in (1, 2, 3)})
        self.api.unlisted |= {slug(n, "eth") for n in range(3, 25)}  # (its next listing awaited: a "not listed" at every pass is an answer)
        for _ in range(6):
            await self.step(500)
        self.assertEqual(self.queued(), {slug(n) for n in range(4, 25)} | {slug(1, "eth"), slug(2, "eth")})
        await self.asyncTearDown()
        ctl = self.scan()
        self.bad.update({slug(n): BOOM for n in (1, 2, 3)})
        began, passes = self.clock.ms, []
        while not self.queued() and self.clock.ms - began < 5 * p.READ_DOUBT_MS:
            passes.append(await self.step(500))
        self.assertEqual(self.queued(), {slug(n) for n in range(4, 25)})
        self.assertLessEqual(self.clock.ms - began, 2 * p.READ_DOUBT_MS + 2_000)
        self.assertEqual([len(asked) for asked in passes[2:-1]], [1] * (len(passes) - 3), "nobody answered: a window a pass, no more")
        self.assertEqual([asked[0] for asked in passes[2:-1] if asked[0] != slug(1)], [slug(3)], "...the first one, but for the pass that goes past it")
        for _ in range(4):
            await self.step(6_000)
        self.assertEqual([ctl.faulty(slug(n)) for n in (1, 2, 3)], [True] * 3)

    async def test_one_failure_at_a_start(self):
        """A day of every card to read is minutes of one pass, and one failure ends its card's part of it: the card is taken up again while
        the others are read for, the window itself asked again beside them — neither left to the pass after this one. So too when
        nobody was answered as the pass began, and is."""
        for silent in (False, True):
            with self.subTest(silent=silent):
                ctl = self.scan(stems=("btc", "eth"))
                ctl.full_scan_ms = 0  # (every card read for by itself)
                if silent:
                    ctl.reads_unanswered, ctl.read_doubt_ms = 2, NOW + 60 * MIN
                self.bad.update({slug(1): self.slow(BOOM, None, secs=0.03), **{slug(n, "eth"): self.slow() for n in range(1, 25)}})
                with mock.patch.multiple(p, READ_AGAIN_S=0.06, READ_APART_S=0.03):
                    asked = await self.step(500)
                self.assertEqual((len(self.queued()), asked.count(slug(1)), len(asked)), (48, 2, 49))
                others = asked.index(slug(18, "eth"))
                self.assertLess(asked.index(slug(24)), others)
                self.assertLess(len(asked) - 1 - asked[::-1].index(slug(1)), others)
                await self.asyncTearDown()
                self.ctl = None

    async def test_failures_among_the_cards_that_follow(self):
        """The cards read once their sentinel's window is listed are taken up again too, each as often as it fails while others are being
        read — though the sentinel's own part of the pass had ended with nobody else to wait for."""
        ctl = self.scan(stems=("btc", "eth", "bnb"))
        ctl.probe_turn = 0  # (the sentinel: BTC)
        self.bad.update({slug(2): BOOM, slug(1, "bnb"): self.slow(BOOM, None), slug(3, "bnb"): self.slow(BOOM, None)})
        self.bad.update({slug(n, "eth"): self.slow() for n in range(1, 25)})
        with mock.patch.multiple(p, READ_AGAIN_S=0.04, READ_APART_S=0.03):
            asked = await self.step(500)
        self.assertEqual({s for s in asked if s.startswith("btc")}, {slug(1), slug(2)})
        self.assertLessEqual({slug(n, s) for n in range(1, 25) for s in ("eth", "bnb")}, self.queued())
        self.assertLess(asked.index(slug(24, "bnb")), asked.index(slug(24, "eth")))

    async def test_a_pass_is_over_when_nobody_else_is_read_for(self):
        """...but with no other card left to read for, the pass is over at once — the next one begins with that card —, whether it is the
        sentinel's read that failed, that of a card that follows it, the last of two that do, or one of a full scan's cards, each its own."""
        later = self.slow(BOOM, secs=0.05)
        for stems, turn, full, unlisted, bad, want in (
                (("btc", "eth"), 1, False, (), {slug(1): BOOM}, [slug(1)]),
                (("btc", "eth"), 0, False, (), {slug(1): BOOM}, [slug(1, "eth"), slug(2, "eth"), slug(1)]),
                (("btc", "eth", "bnb"), 0, False, (), {slug(1, "eth"): later}, [slug(1), slug(2), slug(1, "bnb"), slug(1, "eth"), slug(2, "bnb")]),
                (("btc", "eth"), 0, True, (slug(1), slug(2)), {slug(1, "eth"): later}, [slug(1), slug(1, "eth"), slug(2)])):
            with self.subTest(want=want):
                ctl = self.scan(1, 2, stems=stems, PREOPEN_AHEAD_MINUTES="40")
                ctl.probe_turn = turn
                self.api.unlisted |= set(unlisted)
                self.bad.update(bad)
                if full:
                    ctl.full_scan_ms = 0
                began = time.monotonic()
                asked = await self.step(500, probe_only=True)
                self.assertLess(time.monotonic() - began, p.READ_AGAIN_S / 2)
                self.assertEqual(sorted(asked), sorted(want))
                await self.asyncTearDown()
                self.ctl = None

    async def test_what_failed_once_is_asked_again_beside_the_same_pass(self):
        """A known window: the pass goes on to the ones behind it, and it is asked again beside them. Nor is it asked for by a pass that
        is for the listings alone (a long queue waits, or a listing is expected)."""
        ctl = self.scan(*range(1, 9), known=8, PREOPEN_AHEAD_MINUTES="120")
        self.bad.update({slug(1): self.slow(BOOM, None), **{slug(n): self.slow() for n in range(2, 9)}})
        with mock.patch.multiple(p, READ_APART_S=0.02):
            asked = await self.step(6_000)
        self.assertEqual((self.queued(), asked.count(slug(1))), ({slug(n) for n in range(1, 9)}, 2))
        self.assertLess(len(asked) - 1 - asked[::-1].index(slug(1)), asked.index(slug(8)))
        await self.asyncTearDown()
        ctl = self.scan(known=24)
        self.bad[slug(3)] = BOOM
        await self.step(6_000)
        self.assertFalse(ctl.read_faults[slug(3)]["probe"])
        self.assertEqual(await self.step(6_000, probe_only=True), [])

    async def test_the_turns_beside_a_pass(self):
        """While a pass lasts, what it left to a read beside it is asked as it is due again: the one due the longest first, one under way
        left alone. Not what no pass comes to any more (its card stopped for the day), nor once a rate limit has ended the pass."""
        ctl = self.scan(stems=("btc", "eth"))
        ctl.fast_reads = lambda: 8
        ctl.full_scan_ms = 0
        ctl.read_faults.update({slug(1): self.fault(1, until=NOW + 600), slug(2): self.fault(2, until=NOW + 900), slug(3): self.fault(3, until=NOW + 1_100)})
        self.bad.update({slug(1): asyncio.Event().wait, slug(2): BOOM, slug(3): BOOM, **{slug(n, "eth"): self.slow() for n in range(1, 25)}})
        with mock.patch.multiple(p, READ_APART_S=0.16):  # (800 ms on the clock)
            asked = await self.step(500)
        self.assertEqual([s for s in asked if s in {slug(1), slug(2), slug(3)}][:3], [slug(1), slug(2), slug(3)])
        self.assertEqual(asked.count(slug(1)), 1)
        await self.asyncTearDown()
        ctl = self.scan(stems=("btc", "eth"))
        ctl.read_faults[slug(1)] = self.fault(1)
        ctl.card_stop_until["BTC-15M"] = NOW + 24 * 60 * MIN
        self.bad.update({slug(n, "eth"): self.slow(secs=0.01) for n in range(1, 25)})
        with mock.patch.multiple(p, READ_APART_S=0.02):
            asked = await self.step(500)
        self.assertEqual(sorted(asked), sorted(slug(n, "eth") for n in range(1, 25)))
        await self.asyncTearDown()
        ctl = self.scan(1, stems=("btc", "eth", "bnb"), PREOPEN_AHEAD_MINUTES="20")
        ctl.full_scan_ms = 0
        ctl.read_faults[slug(1)] = self.fault(1, until=NOW + 800)
        self.bad.update({slug(1, "eth"): m.RemoteError("HTTP 429: too many requests"), slug(1, "bnb"): self.slow(times=10)})
        with mock.patch.multiple(p, READ_APART_S=0.02):
            self.assertEqual(sorted(await self.step(500)), sorted([slug(1, "eth"), slug(1, "bnb")]))

    async def test_a_pass_that_asks_itself_is_not_helped(self):
        """No room beside the passes for one more window that failed: the pass asks for it itself, and it is not asked beside it as well
        once there is."""
        for known, env in ((0, {}), (24, {}), (24, FAST)):
            with self.subTest(known=known, fast=bool(env)):
                ctl = self.scan(known=known, **env)
                ctl.queued |= {slug(n) for n in range(2, 25)}
                ctl.fast_reads = lambda: 3
                self.out("another")
                asyncio.get_running_loop().call_later(0.03, lambda task=ctl.reads_apart["another"]: (task.cancel(), ctl.reads_apart.pop("another")))
                ctl.read_faults[slug(1)] = self.fault(1, own=0, probe=not known)
                self.bad[slug(1)] = self.slow(times=8)
                with mock.patch.multiple(p, READ_APART_S=0.02):
                    self.assertEqual(await self.step(6_000), [slug(1)])
                self.assertIn(slug(1), self.levels())
                await self.asyncTearDown()
                self.ctl = None

    async def test_an_ordinary_pass_judges_a_window_once(self):
        """(What is wanted of it is looked at again after its answer only if it may have been queued meanwhile: one that failed before.)"""
        for known, env in ((0, {}), (24, {}), (24, FAST)):
            with self.subTest(known=known, fast=bool(env)):
                ctl = self.scan(stems=("btc", "eth"), known=known, **env)
                judged, real = collections.Counter(), ctl.wanted_levels
                ctl.wanted_levels = lambda slug, *args: (judged.update([slug]), real(slug, *args))[1]
                await self.step(6_000)
                self.assertEqual((len(judged), set(judged.values())), (48, {1}))
                await self.asyncTearDown()
                self.ctl = None

    async def test_a_listing_that_failed_is_asked_for_with_the_listings(self):
        """Later ones of its card found since, it is no window beyond the card's known listing any more. It is asked for with the listings
        all the same — the known windows are not read while a long queue waits, or a listing is expected —, and is one when answered."""
        ctl = self.scan(stems=("btc", "eth"))
        self.bad[slug(2)] = BOOM
        for _ in range(4):
            await self.step(500)
        self.assertEqual((ctl.listed_by_card["BTC-15M"], self.queued() >= {slug(1), slug(24)}), (NOW + 24 * QUARTER, True))
        self.assertEqual(await self.step(500, probe_only=True), [slug(2)])
        self.assertTrue(ctl.read_faults[slug(2)]["probe"])
        # not while its card is held near the start, nor for a day the card is stopped
        for held in (ctl.card_holds, ctl.card_stop_until):
            held["BTC-15M"] = "x" if held is ctl.card_holds else NOW + 24 * 60 * MIN
            near, p.CARD_HOLD_NEAR_MS = p.CARD_HOLD_NEAR_MS, 60 * MIN
            try:
                self.assertEqual(await self.step(500, probe_only=True), [])
            finally:
                p.CARD_HOLD_NEAR_MS = near
                del held["BTC-15M"]
        self.bad.clear()
        self.assertEqual(await self.step(500, probe_only=True), [slug(2)])
        self.assertTrue(next(c for _, key, c in ctl.queue._queue if key == slug(2))["fresh"])
        self.assertEqual(await self.step(500, probe_only=True), [])

    async def test_it_is_not_queued_twice(self):
        """Nobody answered: the pass asks for the window itself. Somebody is, meanwhile, and it is asked for beside the pass at once as well:
        the two answers queue its levels once, whichever comes first."""
        for known, env, (n, k) in ((0, {}, (1, 9)), (24, {}, (2, 1)), (24, FAST, (2, 1))):
            for waits in ([0.25, 0.02], [0.12, 0.25]):
                with self.subTest(known=known, fast=bool(env), waits=waits):
                    ctl = self.scan(stems=("btc", "eth"), known=known, **env)
                    ctl.full_scan_ms = 0
                    first, other, left = slug(n), slug(k, "eth"), list(waits)
                    if known:  # (nothing left to quote but these two; the other one, sooner, begun beside the pass before it comes to the first)
                        ctl.queued |= {slug(i, s) for i in range(1, 25) for s in ("btc", "eth")} - {first, other}

                    async def slow():
                        await asyncio.sleep(left.pop(0))
                    self.bad.update({first: slow})
                    ctl.reads_unanswered, ctl.read_doubt_ms = 2, NOW + 60 * MIN
                    ctl.read_faults.update({first: self.fault(n, own=0, probe=not known, until=NOW + MIN), other: self.fault(k, "eth", probe=not known)})
                    ctl.fast_reads = lambda: 8  # (room for the two beside the pass)
                    was, p.READ_APART_S = p.READ_APART_S, 0.02
                    try:
                        await self.step(6_000)
                        await asyncio.sleep(0.2)
                    finally:
                        p.READ_APART_S = was
                    self.assertEqual((self.asked.count(first), left), (2, []))
                    keys = [k for k in self.levels() if k.split("#")[0] == first]
                    self.assertEqual((len(keys), len(set(keys))), (len(set(keys)), len(keys)))
                    self.assertIn(first, keys)
                    await self.asyncTearDown()
                    self.ctl = None

    async def test_many_that_failed_in_an_outage_are_read_by_the_passes(self):
        """Predict back: what failed meanwhile, a window or a hundred, is read by the passes at their pace again, not one after the other
        beside them."""
        ctl = self.scan(stems=("btc", "eth"))
        for n in range(1, 25):
            ctl.read_faults[slug(n)] = self.fault(n, own=0, until=NOW + MIN)
        ctl.reads_unanswered, ctl.read_doubt_ms = 60, NOW + 60 * MIN
        await self.step(500)
        await self.step(500)
        self.assertEqual((len(self.queued()), ctl.read_faults), (48, {}))

    async def test_the_known_windows_are_read_again_beside_a_bad_listing(self):
        """The levels waiting to be quoted again (known windows) came last in a pass: a bad listing kept every one of them waiting."""
        for env in ({}, FAST):
            with self.subTest(fast=bool(env)):
                self.scan(known=6, stems=("btc", "eth"), **env)
                self.bad[slug(7)] = BOOM
                for _ in range(2):
                    await self.step(6_000)
                self.assertLessEqual({slug(n, s) for s in ("btc", "eth") for n in range(1, 7)}, self.queued())
                await self.asyncTearDown()
                self.ctl = None

    async def test_how_often_it_is_asked(self):
        """At every pass at first — a listing Predict is still putting together is found no later than before — then after a twentieth of
        the time it has failed for, a minute at the most: found that much late at the worst."""
        ctl = self.scan(1, 2, 3, 4, stems=("btc", "eth"), known=3)
        self.bad[slug(4)] = BOOM
        times = []
        for pace, many in ((500, 60), (5_000, 540)):
            for _ in range(many):
                if slug(4) in await self.step(pace, probe_only=True):
                    times.append((self.clock.ms, pace))
        began, gaps = times[0][0], [(a, b - a, pace) for (a, _), (b, pace) in zip(times, times[1:])]
        for at, gap, pace in gaps:
            wait = min(p.SKIP_RETRY_MS, max(p.READ_APART_MS, (at - began) // 20))
            self.assertTrue(wait <= gap < wait + pace, (at - began, wait, gap))
        self.assertEqual([gap for _, gap, _ in gaps[:19]], [500] * 19)
        self.assertGreaterEqual([gap for _, gap, _ in gaps].count(p.SKIP_RETRY_MS), 5)
        self.assertTrue(ctl.faulty(slug(4)))
        await self.asyncTearDown()
        self.scan(1, 2, 3, 4, stems=("btc", "eth"), known=3)  # (and no sooner, however fast the passes follow one another)
        self.bad[slug(4)] = BOOM
        for _ in range(3):
            await self.step(500, probe_only=True)
        self.assertEqual([slug(4) in await self.step(100, probe_only=True) for _ in range(8)], [False, False, False, True] * 2)

    async def test_an_outage_is_no_failing_of_its_own(self):
        """The time nobody was answered counts for nobody: what failed then is asked for at once, and as often as at first."""
        ctl = self.scan(1, 2, 3, 4, stems=("btc", "eth"), known=3)
        self.bad["*"] = BOOM
        for _ in range(100):
            await self.step(2_000)
        self.bad.clear()
        self.bad[slug(4)] = BOOM
        times = []
        for _ in range(20):
            if slug(4) in await self.step(500):
                times.append(self.clock.ms)
        self.assertEqual([b - a for a, b in zip(times, times[1:])], [500] * (len(times) - 1))
        self.assertGreaterEqual(len(times), 19)
        self.assertEqual((ctl.silent(), ctl.faulty(slug(4))), (False, True))

    async def test_one_that_failed_through_an_outage(self):
        """One known to fail on its own before the outage: its wait goes on growing in it, and it is asked for at once when that is over."""
        ctl = self.scan(1, 2, 3, 4, stems=("btc", "eth"), known=3)
        self.bad[slug(4)] = BOOM
        for _ in range(4):
            await self.step(500)
        self.bad["*"] = m.RemoteError("HTTP 502: Bad Gateway")
        for _ in range(300):
            await self.step(2_000)
        fault = ctl.read_faults[slug(4)]
        self.assertGreater(fault["until"] - fault["at"], 25_000)
        fault["until"] = self.clock.ms + 60_000
        self.bad.clear()
        await self.step(500)
        self.assertEqual(ctl.read_faults.get(slug(4), {"until": 0})["until"], 0, "asked for again as the first answer is there")
        await self.step(500)
        self.assertIn(slug(4), self.queued())

    async def test_a_listing_half_made_is_found_as_soon_as_it_answers(self):
        """The first seconds of a listing, Predict answering an error for it: found by the first pass after they are over."""
        ctl = self.scan(1, stems=("btc", "eth"))
        self.bad[slug(1)] = BOOM
        for _ in range(8):
            await self.step(500, probe_only=True)
        self.bad.clear()
        await self.step(500, probe_only=True)
        self.assertIn(slug(1), self.queued())
        item = next(c for _, key, c in ctl.queue._queue if key == slug(1))
        self.assertTrue(item["fresh"], "ahead of the backlog, as a new listing")
        self.assertEqual(ctl.listed_by_card["BTC-15M"], NOW + QUARTER)

    async def test_nothing_waits_for_one_that_hangs(self):
        """A read that never comes back: the first holds its pass (as long as the client lets it, 12 s) — each pass was held by it,
        and stopped there. The passes after it go past it, one read of it under way whatever passes meanwhile."""
        for room in (3, 8):
            with self.subTest(room=room):
                await self.one_that_hangs(room)
                await self.asyncTearDown()
                self.ctl = None

    async def one_that_hangs(self, room: int) -> None:
        ctl = self.scan()
        ctl.fast_reads = lambda: room
        limit = [0.4]

        async def hangs():
            await asyncio.sleep(limit[0])
            raise m.RemoteError("网络超时")
        self.bad[slug(1)] = hangs
        took = []
        for _ in range(4):
            limit = [0.4 if not took else 30]
            self.clock.ms += 500
            began = time.monotonic()
            await ctl.discover(probe_only=True)
            took.append(time.monotonic() - began >= 0.35)
            await asyncio.sleep(0.01)
        self.assertEqual(took, [True, False, False, False])
        self.assertEqual((list(ctl.reads_apart), self.asked.count(slug(1))), ([slug(1)], 2))
        self.assertEqual(self.queued(), {slug(n) for n in range(2, 25)})

    async def alone(self, how, **env):
        """A card with one window in the range, that one known to fail on its own, and what its read does now."""
        ctl = self.scan(1, PREOPEN_AHEAD_MINUTES="20", **env)
        ctl.read_faults[slug(1)] = self.fault(1)
        if how is not None:
            self.bad[slug(1)] = how
        return ctl

    async def test_passes_with_nothing_else_to_ask_wait_for_it(self):
        """The discovery's own mark (scanned_ms: what the stall watch reads) moves by an answer, or with nothing left to ask — a window
        asked beside the passes is something asked, and its answer an answer."""
        there = asyncio.Event()
        ctl = await self.alone(there.wait)
        before, went = ctl.scanned_ms, []
        real_first, ctl.first = ctl.first, lambda: (went.append(1), real_first())[1]
        self.assertEqual(await self.step(500), [slug(1)])
        self.assertEqual((ctl.scanned_ms, len(went), ctl.scan_state["asked"]), (before, 1, 1), "asked as a listing's probe is: ahead of the mode's low traffic")
        there.set()
        await self.beside()
        self.assertEqual((ctl.scanned_ms, self.queued()), (self.clock.ms, {slug(1)}))
        await self.step(500)
        self.assertEqual(ctl.scanned_ms, self.clock.ms, "nothing left to ask")

    async def test_it_is_not_listed_at_last(self):
        """Beside the passes as in them: when it was asked is kept — the listing came after that (miss_ms)."""
        ctl = await self.alone(None)
        self.api.unlisted.add(slug(1))
        await self.step(500, probe_only=True)
        self.assertEqual((ctl.listing_miss, ctl.read_faults, ctl.skipped), ({slug(1): self.clock.ms}, {}, {}))

    async def test_what_is_no_longer_wanted_is_not_queued(self):
        """Its card stopped for the day while the read was out: the answer queues nothing."""
        there = asyncio.Event()
        ctl = await self.alone(there.wait)
        await self.step(500)
        ctl.card_stop_until["BTC-15M"] = NOW + 24 * 60 * MIN
        there.set()
        await self.beside()
        self.assertEqual((self.queued(), ctl.reads_apart, ctl.error), (set(), {}, ""))

    async def test_the_modes_end_ends_them(self):
        ctl = self.scan(1, stems=("btc", "eth"))

        async def hangs():
            await asyncio.sleep(30)
        self.bad[slug(1)] = BOOM
        for _ in range(3):
            await self.step(500)
        self.bad[slug(1)] = hangs
        ctl.read_faults[slug(1)]["until"] = 0  # (due: the test's clock stands still while the mode runs)
        run = asyncio.create_task(ctl.run())
        try:
            for _ in range(500):
                if ctl.reads_apart:
                    break
                await asyncio.sleep(0.01)
            (task,) = ctl.reads_apart.values()
            ctl.stop.set()
            await asyncio.wait_for(run, 10)
            self.assertTrue(task.cancelled())
            self.assertEqual(ctl.reads_apart, {})
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
        self.ctl = None  # (its ledger is closed)

    async def test_the_sentinel_is_a_card_that_can_be_read(self):
        """The cards whose next windows start together are asked by one of them: not the one whose window failed the last time."""
        ctl = self.scan(1, 2, stems=("btc", "eth", "bnb"), known=1)
        for s in ("btc", "eth", "bnb"):
            self.api.unlisted.add(slug(2, s))
        self.bad[slug(2, "eth")] = BOOM
        for turn in range(3):
            ctl.probe_turn = turn
            await self.step(500, probe_only=True)
        self.assertIn(slug(2, "eth"), ctl.read_faults)
        leaders = set()
        for turn in range(6):
            ctl.probe_turn = turn
            leaders |= set(await self.step(500, probe_only=True))
        self.assertEqual(leaders, {slug(2, "btc"), slug(2, "bnb")})
        # listed: the sentinel finds it, the others are read at once — the bad one beside them
        self.api.unlisted.clear()
        self.assertEqual(set(await self.step(500, probe_only=True)) & {slug(2, s) for s in ("btc", "eth", "bnb")}, {slug(2, s) for s in ("btc", "eth", "bnb")})
        self.assertLessEqual({slug(2, "btc"), slug(2, "bnb")}, self.queued())

    async def test_what_the_card_waits_for_stays(self):
        """A single failure of the next listing's probe: the fast probes go on for it (awaiting), whatever the window after it answers."""
        for ahead in (30, 45):  # (the window after it not in the range yet; in it, and not listed either)
            with self.subTest(ahead=ahead):
                await self.waits_on(ahead)
                await self.asyncTearDown()
                self.ctl = None

    async def waits_on(self, ahead: int) -> None:
        ctl = self.scan(1, 2, 3, known=1, PREOPEN_AHEAD_MINUTES=str(ahead))
        self.api.unlisted |= {slug(2), slug(3)}
        self.clock.ms = NOW + 30_000
        await self.step(500, probe_only=True)
        entered = NOW + 2 * QUARTER - ahead * MIN
        self.assertEqual(ctl.awaiting, {"BTC-15M": entered})
        self.bad[slug(2)] = BOOM
        await self.step(500, probe_only=True)
        self.bad.clear()
        self.assertEqual((ctl.awaiting, slug(2) in ctl.read_faults), ({"BTC-15M": entered}, True))
        await self.step(500, probe_only=True)
        self.assertEqual((ctl.awaiting, ctl.read_faults), ({"BTC-15M": entered}, {}))
        self.assertIn(slug(2), ctl.listing_miss)
        self.api.unlisted.clear()
        await self.step(500, probe_only=True)
        self.assertIn(slug(2), self.queued())
        lag = self.clock.ms - entered
        self.assertEqual(list(ctl.listing_lags), [lag] if lag <= 600_000 else [])

    async def test_a_late_answer_leaves_a_later_wait_alone(self):
        """A window bad on its own is no wait of its card's: the next one is, probed fast as it enters the range — and goes on being so
        when the bad one is answered at last."""
        ctl = self.scan(1, 2, 3, stems=("btc", "eth"), known=1, PREOPEN_AHEAD_MINUTES="30")
        self.api.unlisted |= {slug(3), slug(1, "eth"), slug(2, "eth"), slug(3, "eth")}
        del ctl.listed_by_card["ETH-15M"]  # (a card answered "not listed" at every pass, in a group of its own)
        self.bad[slug(2)] = BOOM
        self.clock.ms = NOW + 30_000
        for _ in range(4):
            await self.step(500, probe_only=True)
        self.assertTrue(ctl.faulty(slug(2)))
        self.assertNotIn("BTC-15M", ctl.awaiting)
        while self.clock.ms < NOW + QUARTER:  # ...until the window after it has entered the range
            await self.step(60_000, probe_only=True)
        ctl.listed_by_card["ETH-15M"] = NOW + 3 * QUARTER  # (nothing of the other card's to ask for)
        self.bad[slug(2)] = m.RemoteError("HTTP 503: still")
        await self.step(500, probe_only=True)
        later = NOW + 3 * QUARTER - 30 * MIN
        self.assertEqual((ctl.awaiting["BTC-15M"], ctl.poll_wait()), (later, p.FAST_POLL_S))
        self.bad.clear()
        await self.step(p.SKIP_RETRY_MS, probe_only=True)
        self.assertIn(slug(2), self.queued())
        self.assertEqual(ctl.awaiting["BTC-15M"], later)

    # --- Predict down, or the key held back -------------------------------------------------------------------------------------
    async def test_predict_down_puts_nothing_off(self):
        """No read answered at all: a pass asks for the first window alone — in the minute's full scan for every card's — and ends there, as it
        did; once every half minute one goes past what failed and asks for the next. No known window is read again, one trouble is said
        once, and all of it is found by the first passes answered."""
        cards = ("btc", "eth", "bnb")
        ctl = self.scan(stems=cards, known=4)
        self.bad["*"] = m.RemoteError("HTTP 502: Bad Gateway")
        past = collections.Counter()
        for turn in range(120):
            full = self.clock.ms + 2_000 - ctl.full_scan_ms >= p.FULL_SCAN_MS
            asked = await self.step(2_000)
            self.assertEqual(len(asked), len(cards) if full else 1, (turn, asked))
            self.assertFalse(set(asked) & {slug(k, s) for s in cards for k in range(1, 5)}, "a known window read while nothing is answered")
            self.assertIn("；停在 ", ctl.scan_note)
            past.update(s for s in asked if s not in {slug(5, c) for c in cards})
        self.assertTrue(240_000 // p.READ_DOUBT_MS - 2 <= sum(past.values()) <= 240_000 // p.READ_DOUBT_MS + 2, past)
        self.assertEqual(max(past.values()), 1, "a further one each time")
        self.assertEqual((ctl.faults_line(), len(ctl.errors)), ("", 1))
        self.bad.clear()
        await self.step(2_000)
        await self.step(2_000)
        self.assertLessEqual({slug(k, s) for s in cards for k in range(1, 25)}, self.queued())

    async def test_predict_down_with_a_card_that_hangs(self):
        """Nobody answered, and one card's read takes long to say so: the others are not taken up again meanwhile, nor asked beside it."""
        ctl = self.scan(stems=("btc", "eth", "bnb"))
        ctl.full_scan_ms = 0
        self.bad.update({"*": BOOM, slug(1, "bnb"): self.slow(BOOM, times=10)})
        with mock.patch.multiple(p, READ_AGAIN_S=0.04, READ_APART_S=0.03):
            asked = await self.step(500)
        self.assertEqual(sorted(asked), sorted(slug(1, s) for s in ("btc", "eth", "bnb")))

    async def test_what_a_pass_asks_for_while_nobody_is_answered(self):
        """A card's first window that failed; nothing of the card with its read beside the passes still out; the one behind, of one known
        to fail on its own; and in the pass that is to find out (goes_past) the first that has not failed yet, whatever is under way."""
        for doubt, faults, out, want in ((False, (0, 0), (), [slug(1)]), (False, (0, 0), (slug(1),), []), (False, (1, 0), (), [slug(2)]),
                                         (False, (1, 1), (), [slug(3)]), (True, (0, 0), (), [slug(3)]), (True, (0, 0), (slug(1),), [slug(3)]),
                                         (True, (0, 0), ("another",), [slug(3)])):
            with self.subTest(doubt=doubt, faults=faults, out=out):
                ctl = self.scan()
                self.bad["*"] = BOOM
                ctl.reads_unanswered, ctl.read_doubt_ms = 2, 0 if doubt else NOW + 60 * MIN
                ctl.read_faults.update({slug(n): self.fault(n, own=own, until=NOW + 60 * MIN if own else 0) for n, own in enumerate(faults, 1)})
                for name in out:
                    self.out(name)
                self.assertEqual(await self.step(500), want)
                await self.asyncTearDown()
                self.ctl = None

    async def test_another_trouble_in_an_outage_is_said(self):
        ctl = self.scan()
        for error, many in ((BOOM, 3), (m.RemoteError("HTTP 502: Bad Gateway"), 3), (BOOM, 3)):
            self.bad["*"] = error
            for _ in range(many):
                await self.step(500)
        tail = slug(1).rsplit("-", 1)[-1]
        self.assertEqual([text for _, text in ctl.errors], [f"扫描 {tail}：HTTP 500: boom", f"扫描 {tail}：HTTP 502: Bad Gateway", f"扫描 {tail}：HTTP 500: boom"])

    async def test_an_outage_without_an_answer(self):
        """Each read hanging until the client gives it up: the discovery's own mark (scanned_ms) stays where the last answer left it — with
        every window left to a read beside the pass too — for the owner is told by it that no new window can be read."""
        ctl = self.scan(1, 2, PREOPEN_AHEAD_MINUTES="30")
        await self.step(500)
        self.api.unlisted |= {slug(1), slug(2)}
        ctl.listed_by_card.clear()
        ctl.queued.clear()
        while not ctl.queue.empty():
            ctl.queue.get_nowait()
        mark = ctl.scanned_ms
        self.bad["*"] = m.RemoteError("timeout: 12 s")
        for _ in range(60):
            await self.step(12_000)
        self.assertEqual((ctl.scanned_ms, ctl.silent()), (mark, True))

    async def test_predict_down_between_two_answered_passes(self):
        """Down after a pass that was answered: judged by the pass itself — the known windows are left alone, the note says where it stopped."""
        ctl = self.scan(stems=("btc", "eth"), known=4)
        self.api.unlisted |= {slug(n, s) for n in range(5, 25) for s in ("btc", "eth")}
        await self.step(500, probe_only=True)
        self.assertNotIn("停在", ctl.scan_note)
        self.bad["*"] = m.RemoteError("HTTP 502: Bad Gateway")
        asked = await self.step(6_000)
        self.assertFalse(set(asked) & {slug(n, s) for n in range(1, 5) for s in ("btc", "eth")}, asked)
        self.assertIn("；停在 ", ctl.scan_note)

    async def test_predict_down_says_nothing_more_of_a_bad_one(self):
        """A window that failed on its own, then nobody answered: its failures count no further, and it is found once somebody is."""
        ctl = self.scan(1, stems=("btc", "eth"))
        self.bad[slug(1)] = BOOM
        for _ in range(3):
            await self.step(500)
        self.bad["*"] = m.RemoteError("HTTP 502: Bad Gateway")
        await self.step(500)
        own = ctl.read_faults[slug(1)]["own"]
        for _ in range(30):
            await self.step(500)
        self.assertEqual(ctl.read_faults[slug(1)]["own"], own)
        self.bad.clear()
        for _ in range(2):
            await self.step(500)
        self.assertIn(slug(1), self.queued())

    async def test_a_rate_limit_ends_the_pass(self):
        """A 429, or the wait after one: the key's, not the window's — the pass ends, nothing is noted on the window."""
        for error in (m.RemoteError("HTTP 429: too many requests"), m.RemoteError("Predict 接口限流冷却中（20 秒后重试）", 20)):
            ctl = self.scan(known=6)
            self.bad[slug(7)] = error
            asked = await self.step(6_000)
            self.assertEqual((asked, ctl.read_faults, ctl.error), ([slug(7)], {}, f"扫描 {slug(7).rsplit('-', 1)[-1]}：{error}"))
            await self.asyncTearDown()
            # the same met by a known window's read
            for env in ({}, FAST):
                ctl = self.scan(known=24, **env)
                self.bad[slug(3)] = error
                asked = await self.step(6_000)
                self.assertEqual((len(asked), ctl.read_faults), (p.FAST_REREAD_SIDE if env else 3, {}))
                self.assertIn(f"；停在 {slug(3).rsplit('-', 1)[-1]}", ctl.scan_note)
                await self.asyncTearDown()
        ctl = self.scan(known=6)
        self.bad[slug(7)] = BOOM
        await self.step(500)
        ctl.api.blocked_until = time.monotonic() + 10  # (a hold that began while the read was out)
        try:
            ctl.read_faults.clear()
            st = dict(ctl.scan_state, stopped="")
            ctl.read_failed(self.fault(7)["rolling"], NOW + 7 * QUARTER, slug(7), BOOM, st)
            self.assertEqual((bool(st["stopped"]), ctl.read_faults), (True, {}))
        finally:
            ctl.api.blocked_until = 0.0

    # --- the known windows ------------------------------------------------------------------------------------------------------
    async def test_a_known_window_that_cannot_be_read(self):
        """The soonest known window bad: the ones behind it are read again in the same pass, and it is asked beside them from then on."""
        for env in ({}, FAST):
            with self.subTest(fast=bool(env)):
                ctl = self.scan(known=24, **env)
                self.bad[slug(1)] = BOOM
                for _ in range(5):
                    await self.step(6_000)
                self.assertEqual(self.queued(), {slug(n) for n in range(2, 25)})
                self.assertTrue(ctl.faulty(slug(1)))
                self.bad.clear()
                await self.step(6_000)
                self.assertIn(slug(1), self.queued())
                self.assertFalse(next(c for _, key, c in ctl.queue._queue if key == slug(1))["fresh"])
                await self.asyncTearDown()
                self.ctl = None

    async def test_no_known_window_answered_ends_the_pass(self):
        """Two failures in a row one after the other, a whole group's side by side: Predict's trouble, the rest left for the next pass —
        and the one after that asks for the first alone, until somebody is answered."""
        for env, first in (({}, 2), (FAST, p.FAST_REREAD_SIDE)):
            with self.subTest(fast=bool(env)):
                ctl = self.scan(known=24, **env)
                self.bad.update({slug(n): BOOM for n in range(1, 25)})
                self.assertEqual(await self.step(6_000), [slug(n) for n in range(1, first + 1)])
                self.assertIn("；停在 ", ctl.scan_note)
                self.assertEqual(await self.step(6_000), [slug(n) for n in range(1, 2 if not env else first + 1)])
                self.assertEqual((ctl.faults_line(), len(ctl.errors)), ("", 1))
                self.bad.clear()
                for _ in range(8):
                    await self.step(6_000)
                self.assertEqual(self.queued(), {slug(n) for n in range(1, 25)})
                await self.asyncTearDown()
                # one answered between two failures: neither ends it
                ctl = self.scan(known=24, **env)
                self.bad.update({slug(1): BOOM, slug(3): BOOM})
                await self.step(6_000)
                self.assertNotIn("停在", ctl.scan_note)
                self.assertEqual(len(self.queued()), p.DISCOVER_READS - 2 if not env else 22)
                await self.asyncTearDown()
                self.ctl = None

    async def test_a_known_window_that_hangs(self):
        """No answer within REREAD_WAIT_S ends the pass, as before — once: the next pass leaves that window to a read beside it."""
        for env in ({}, FAST):
            with self.subTest(fast=bool(env)):
                ctl = self.scan(stems=("btc", "eth"), known=20, **env)

                async def hangs():
                    await asyncio.sleep(30)
                self.bad[slug(1)] = hangs
                was, p.REREAD_WAIT_S = p.REREAD_WAIT_S, 0.05
                held = 0
                try:
                    for _ in range(8):
                        self.clock.ms += 6_000
                        ctl.account_at = self.clock.ms
                        await ctl.discover()
                        held += "没等到" in ctl.scan_note
                finally:
                    p.REREAD_WAIT_S = was
                self.assertEqual({slug(n, s) for s in ("btc", "eth") for n in range(1, 25)} - self.queued(), {slug(1)})
                self.assertEqual((held, ctl.error, list(ctl.reads_apart), ctl.faults_line()), (1, "", [slug(1)], ""))
                self.assertEqual(self.asked.count(slug(1)), 2, "one read of it under way beside them, whatever passes meanwhile")
                await self.asyncTearDown()
                self.ctl = None

    async def test_a_key_short_of_requests(self):
        """The known windows' reads wait for the key's requests, the next listings' go ahead of them and are answered: no window is
        said to fail for that, however long it lasts — the passes end as before, and all is read once the requests are there."""
        for env in ({}, FAST):
            with self.subTest(fast=bool(env)):
                ctl = self.scan(stems=("btc", "eth"), known=22, **env)
                self.api.unlisted |= {slug(n, s) for n in (23, 24) for s in ("btc", "eth")}
                there = asyncio.Event()
                self.bad.update({slug(n, s): there.wait for n in range(1, 23) for s in ("btc", "eth")})
                was, p.REREAD_WAIT_S = p.REREAD_WAIT_S, 0.02
                try:
                    for _ in range(30):
                        self.clock.ms += 6_000
                        ctl.account_at = self.clock.ms
                        await ctl.discover()
                        self.assertIn("秒没等到（请求额度紧），下次再读", ctl.scan_note)
                    self.assertEqual(([f["own"] for f in ctl.read_faults.values() if f["own"]], ctl.faults_line(), ctl.error), ([], "", ""))
                    self.assertLessEqual(len(ctl.reads_apart), max(1, ctl.fast_reads() // 2))
                finally:
                    p.REREAD_WAIT_S = was
                there.set()
                for _ in range(8):
                    await self.step(6_000)
                self.assertEqual(self.queued(), {slug(n, s) for s in ("btc", "eth") for n in range(1, 23)})
                self.assertEqual(ctl.read_faults.keys() & self.queued(), set())
                await self.asyncTearDown()
                self.ctl = None

    async def test_one_no_longer_listed(self):
        """A bad known window answered "not listed" at last: left for a minute, said so — as one read in its turn."""
        ctl = self.scan(known=24)
        self.bad[slug(1)] = BOOM
        for _ in range(3):
            await self.step(6_000)
        self.bad.clear()
        self.api.unlisted.add(slug(1))
        await self.step(6_000)
        self.assertEqual((ctl.skipped.get(slug(1)), ctl.read_faults), ("已发布的场次读不到（404）", {}))
        self.assertNotIn(slug(1), await self.step(6_000))

    async def test_no_more_than_half_the_reads_beside(self):
        """Many bad windows at a time: those asked beside the passes never fill the client's reads (three where not fast: one)."""
        ctl = self.scan(stems=("btc", "eth"), known=20)
        waiting = [slug(n) for n in range(1, 6)]
        self.bad.update({s: BOOM for s in waiting})
        for _ in range(8):
            await self.step(6_000)
        self.assertEqual({s for s in waiting if ctl.faulty(s)}, set(waiting))

        async def hangs():
            await asyncio.sleep(30)
        self.bad.update({s: hangs for s in waiting})
        for f in ctl.read_faults.values():
            f["until"] = 0
        await self.step(6_000)
        self.assertEqual((ctl.fast_reads(), len(ctl.reads_apart)), (3, 1))
        ctl.fast_reads = lambda: 8
        await self.step(6_000)
        self.assertEqual(len(ctl.reads_apart), 4)

    # --- what the operator sees -------------------------------------------------------------------------------------------------
    async def test_what_is_said(self):
        ctl = self.scan(stems=("btc", "eth"))
        notes = []
        ctl.notify = lambda text, key="": notes.append(text)
        self.bad[slug(1)] = BOOM
        tail = slug(1).rsplit("-", 1)[-1]
        for _ in range(6):
            await self.step(500)
        self.assertEqual(notes, [f"⚠️ 开盘前预挂：扫描 {tail}：HTTP 500: boom",
                                 f"⚠️ 开盘前预挂：扫描 {tail}：HTTP 500: boom（别的场次读得到，只有这一场不行：单独重试，别的场次照常）"])
        self.assertEqual(len(ctl.errors), 2, "said as it begins, not at every try")
        line = f"\n⚠️ 单独读不到的场次：1 场（BTC 15分 {p.when(NOW + QUARTER, NOW)}：HTTP 500: boom）——单独重试，最长每 60 秒一次，读到就挂；别的场次照常\n最近问题："
        self.assertIn(line, ctl.status())
        for n in (2, 3, 4):
            ctl.read_faults[slug(n)] = self.fault(n, why=f"w{n}", name=f"n{n}")
        self.assertTrue(ctl.faults_line().startswith("\n⚠️ 单独读不到的场次：4 场（BTC 15分 ") and "；n2：w2；n3：w3；…）" in ctl.faults_line(), ctl.faults_line())

    async def test_two_of_them_are_said_once_each(self):
        """(The words of the one are not the words said last: two in turn would be said at every try of either.)"""
        ctl = self.scan(stems=("btc", "eth"))
        self.api.unlisted |= {slug(n, "eth") for n in range(3, 25)}  # (its next listing awaited: an answer at every pass)
        self.bad.update({slug(1): BOOM, slug(2): m.RemoteError("HTTP 500: two")})
        for _ in range(8):
            await self.step(500)
        said = len(ctl.errors)
        for _ in range(4):
            await self.step(500)
        self.assertEqual((said, len(ctl.errors), sorted(ctl.read_faults)), (4, 4, [slug(1), slug(2)]))

    async def test_a_window_begun_or_no_longer_wanted_is_forgotten(self):
        ctl = self.scan(stems=("btc", "eth"))
        self.bad[slug(1)] = BOOM
        for _ in range(4):
            await self.step(500)
        self.assertIn(slug(1), ctl.read_faults)
        ctl.settings = p.dataclasses.replace(ctl.settings, markets=frozenset({"ETH-15M"})) if hasattr(p, "dataclasses") else ctl.settings
        self.bad.clear()
        self.clock.ms += 5 * p.SKIP_RETRY_MS + 1_000
        ctl.faults_over()
        self.assertEqual(ctl.read_faults, {}, "nobody asked for five minutes")
        ctl.read_faults[slug(1)] = {"start": NOW + QUARTER, "at": self.clock.ms}
        ctl.faults_over()
        self.assertIn(slug(1), ctl.read_faults)
        ctl.read_faults[slug(1)]["at"] = NOW + QUARTER
        await self.step(NOW + QUARTER - self.clock.ms)
        self.assertNotIn(slug(1), ctl.read_faults, "begun: the first pass after that forgets it")

    async def test_a_trouble_after_the_answer_is_noted(self):
        """The answer beside the passes sets a write going that is refused: noted as the discovery's own trouble, nothing left hanging."""
        ctl = self.scan(1, stems=("btc", "eth"))
        self.bad[slug(1)] = BOOM
        for _ in range(3):
            await self.step(500)
        self.bad.clear()

        def refuses(*args, **kwargs):
            raise RuntimeError("no room")
        ctl.enqueue, real = refuses, ctl.enqueue
        await self.step(500, probe_only=True)
        self.assertEqual((ctl.error, ctl.reads_apart, ctl.read_faults), ("no room", {}, {}))
        ctl.enqueue = real


if __name__ == "__main__":
    unittest.main(exit=False, verbosity=1, argv=[sys.argv[0]]).result.wasSuccessful() or sys.exit(1)
    print("SCAN_FAULTS_OK")
