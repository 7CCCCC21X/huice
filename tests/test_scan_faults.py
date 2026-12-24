"""1.155.47 — the read-only audit's P2-032: a window that cannot be read keeps nothing else off the book.

The discovery asks each card's windows in start order. A read that failed ended the whole pass: the card's later windows were not
asked, the other cards' passes were cut short, no known window was read again — and the next pass came to the same window first. One
market Predict could not answer for so kept its card's later windows, and every level waiting to be quoted again, off the book until
it had begun.

Here: a failure is the window's own once another window's read has been answered between two of its failures; the passes then go
past it and it is asked beside them — at every pass at first, then up to once a minute; nothing waits for its answer, however long
it hangs. While nobody is answered it is Predict that is down: nothing is put off, no known window is read again, as before. A rate
limit ends the pass, as before. Entirely offline.

Run: python tests/test_scan_faults.py
"""
import asyncio
import pathlib
import sys
import time
import unittest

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
        return list(self.asked)

    async def beside(self) -> None:
        if self.ctl.reads_apart:
            await asyncio.wait(self.ctl.reads_apart.values(), timeout=0.05)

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
        """Three bad windows one after the other. With another card answered each pass gets one further; a card alone, where a pass goes
        past one on a doubt and no more, gets beyond them with the minute's full scans."""
        ctl = self.scan(stems=("btc", "eth"))
        self.bad.update({slug(n): BOOM for n in (1, 2, 3)})
        self.api.unlisted |= {slug(n, "eth") for n in range(3, 25)}  # (its next listing awaited: a "not listed" at every pass is an answer)
        for _ in range(6):
            await self.step(500)
        self.assertEqual(self.queued(), {slug(n) for n in range(4, 25)} | {slug(1, "eth"), slug(2, "eth")})
        await self.asyncTearDown()
        ctl = self.scan()
        self.bad.update({slug(n): BOOM for n in (1, 2, 3)})
        for _ in range(3):
            self.assertLessEqual(len(await self.step(500)), 2, "nobody answered: two windows a card and pass, no more")
        self.assertEqual(self.queued(), set())
        for _ in range(2):
            ctl.full_scan_ms = 0
            await self.step(500)
        self.assertEqual(self.queued(), {slug(n) for n in range(4, 25)})
        for _ in range(4):
            await self.step(6_000)
        self.assertEqual([ctl.faulty(slug(n)) for n in (1, 2, 3)], [True] * 3)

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
        """At every pass at first — a listing Predict is still putting together is found no later than before — then two seconds after
        a failure, twice as long each time, a minute at the most."""
        ctl = self.scan(1, stems=("btc", "eth"))
        self.bad[slug(1)] = BOOM
        times = []
        for _ in range(700):
            if slug(1) in await self.step(500, probe_only=True):
                times.append(self.clock.ms)
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertEqual((gaps[:11], gaps[11:]), ([500] * 11, [2_000, 4_000, 8_000, 16_000, 32_000] + [60_000] * (len(gaps) - 16)), "ten tries as its own, the one before told nothing")
        self.assertGreaterEqual(gaps.count(60_000), 3)
        self.assertTrue(ctl.faulty(slug(1)))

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
        ctl = self.scan()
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
        ctl.read_faults[slug(1)] = {"own": 1, "answered": 0, "until": 0, "at": NOW, "start": NOW + QUARTER, "why": "w", "name": "n"}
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
        """No read answered at all: the sentinel's next window and the one after it asked at every pass — in the minute's full scan every
        card's, up to MISS_STOP windows further — no known window read again, and all of it is found by the first passes answered."""
        cards = ("btc", "eth", "bnb")
        ctl = self.scan(stems=cards, known=4)
        self.bad["*"] = m.RemoteError("HTTP 502: Bad Gateway")
        most = 0
        for _ in range(120):
            full = self.clock.ms + 2_000 - ctl.full_scan_ms >= p.FULL_SCAN_MS
            asked = await self.step(2_000)
            self.assertLessEqual(len(asked), len(cards) * (p.MISS_STOP + 1) if full else 2, asked)
            most = max(most, len(asked))
            self.assertFalse(set(asked) & {slug(k, s) for s in cards for k in range(1, 5)}, "a known window read while nothing is answered")
            self.assertIn("；停在 ", ctl.scan_note)
        self.assertGreater(most, 2)
        self.assertEqual((set(f["until"] for f in ctl.read_faults.values()), ctl.faults_line()), ({0}, ""))
        self.bad.clear()
        await self.step(2_000)
        await self.step(2_000)
        self.assertLessEqual({slug(k, s) for s in cards for k in range(1, 25)}, self.queued())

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
        """A window that failed on its own, then nobody answered: its failures count no further — it is not put off for them, and is found
        by the first pass answered."""
        ctl = self.scan(1, stems=("btc", "eth"))
        self.bad[slug(1)] = BOOM
        for _ in range(3):
            await self.step(500)
        self.bad["*"] = m.RemoteError("HTTP 502: Bad Gateway")
        await self.step(500)
        own = ctl.read_faults[slug(1)]["own"]
        for _ in range(3 * p.READ_APART_TRIES):
            self.assertIn(slug(1), await self.step(500))
        self.assertEqual((ctl.read_faults[slug(1)]["own"], ctl.read_faults[slug(1)]["until"]), (own, 0))
        self.bad.clear()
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
            ctl.read_failed(next(r for r, _ in p.window_starts(NOW, ctl.owner.config, ctl.settings)), NOW + 7 * QUARTER, slug(7), BOOM, st)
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
        """Two failures in a row one after the other, a whole group's side by side: Predict's trouble, the rest left for the next pass."""
        for env, first in (({}, 2), (FAST, p.FAST_REREAD_SIDE)):
            with self.subTest(fast=bool(env)):
                ctl = self.scan(known=24, **env)
                self.bad.update({slug(n): BOOM for n in range(1, 25)})
                asked = await self.step(6_000)
                self.assertEqual(asked, [slug(n) for n in range(1, first + 1)])
                self.assertIn("；停在 ", ctl.scan_note)
                # one answered between two failures: neither ends it
                self.bad.clear()
                self.bad.update({slug(1): BOOM, slug(3): BOOM})
                ctl.read_faults.clear()
                await self.step(6_000)
                self.assertNotIn("停在", ctl.scan_note)
                self.assertEqual(len(self.queued()), 6 if not env else 22)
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
            ctl.read_faults[slug(n)] = {"own": 1, "answered": 0, "until": 0, "at": self.clock.ms, "start": NOW + n * QUARTER, "why": f"w{n}", "name": f"n{n}"}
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
        ctl.read_faults[slug(1)] = {"own": 1, "answered": 0, "until": 0, "at": self.clock.ms, "start": NOW + QUARTER, "why": "w", "name": "n"}
        ctl.faults_over()
        self.assertIn(slug(1), ctl.read_faults)
        ctl.read_faults[slug(1)]["at"] = NOW + QUARTER
        await self.step(NOW + QUARTER - self.clock.ms)
        self.assertEqual(ctl.read_faults, {}, "begun: the first pass after that forgets it")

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
