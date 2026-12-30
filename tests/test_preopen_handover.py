"""1.155.55 — a saved setting of the pre-open mode goes on with the records as they are in memory (the walk-through of 12-30).

Every setting of the mode saved on the control page (a level, a price, a size, a cancel time, a card lit) starts its controller afresh,
and the new one read the whole ledger again, on the event loop: 2.9 s at the owner's 70,000 records with nothing else running — a save
seconds before a round's start had that round's orders withdrawn at the start itself, not at their cancel time — and the old copy, out
of the collector's way since the start (GcWatch.settle), stayed in memory till the next day: 570 MB a save. Now:

- the controller that stops of its own accord, everything written, leaves its ledger open for the next one, which takes it as it is:
  the same records, the same connection, nothing read (LiveBot.preopen_hand_over);
- anything else — a crash, a stop cut short, a write owed, another file — is closed and read afresh, as ever;
- what a stopped controller held is let go of — its lists at once, its records two minutes on, a few at a time (preopen_let_go,
  Ledger.empty): a command that began with it counts by them to its end, and a stop withdraws from the one there is by then;
- a start looks at the resting pairs in steps, the event loop's turn between any two, and levels that change their place move by whole
  rounds (Controller.adopting, relevel);
- /preopen and /live work out what goes through the records a part at a time (Controller.status_ready), and those parts look at the
  records they need: the same text (checked here against the walks they replace);
- /diag says how much memory the process holds (memory_line).

Offline. Run: python tests/test_preopen_handover.py
"""
import asyncio
import contextlib
import copy
import gc
import json
import logging
import pathlib
import random
import sqlite3
import sys
import tempfile
import types
import unittest
import weakref
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import live as L
import main as m
import preopen as P
import test_ledger_writes as LW
import test_preopen as TP

NOW, MIN = TP.NOW, 60_000
until, resting = LW.until, LW.resting
logging.disable(logging.CRITICAL)


class Row(dict):
    """A record that can be watched: a plain dict takes no weak reference."""
    __slots__ = ("__weakref__",)


def closed(ledger) -> bool:
    try:
        ledger.conn.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        return True
    return False


def indexes(ledger) -> dict:
    """What the ledger's walks go by, as they stand."""
    return {name: copy.deepcopy(getattr(ledger, name)) for name in ("by_hash", "tries", "tries_key", "ids", "hashes", "windows", "markets", "tokens",
                                                                      "market_name", "token_name", "scored_day")} | {
        name: list(getattr(ledger, name)) for name in ("rows", "working", "struck", "unsure", "filled")}


def on_file(path) -> dict:
    with contextlib.closing(sqlite3.connect(path)) as conn:
        return {slug: json.loads(body) for slug, body in conn.execute("SELECT slug, body FROM pairs")}


class Mode(unittest.IsolatedAsyncioTestCase):
    """The bot's own start, stop and saved settings of the mode, with the real controller on a ledger file; Predict is the suites' fake."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(pathlib.Path(folder.name) / "x.preopen.sqlite3")
        self.made: list = []
        self.breaks = ""  # where the next controller's making fails: "before" / "after" it took the ledger
        self.bot = None

    async def asyncTearDown(self):
        if self.bot is not None:
            for task in (getattr(self.bot, "preopen_retry_task", None), getattr(self.bot, "preopen_task", None)):
                if task is not None:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            await self.bot.preopen_stop("end", keep=True)
            self.bot.preopen_unopened()
        for ctl in self.made:
            for task in ctl.settling.values():
                task.cancel()
            await asyncio.gather(*ctl.settling.values(), return_exceptions=True)

    def configured(self, **env) -> m.Config:
        self.env = {**getattr(self, "env", {"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "STATE_DB": ":memory:", "LIVE": "on",
                                            "PREDICT_PRIVATE_KEY": "a" * 64, "LIVE_MAX_OPEN_USD": "7000", "PREOPEN_OPEN_QUIET_MINUTES": "0",
                                            "PREOPEN_MARKETS": "btc", "PREOPEN_AHEAD_MINUTES": "1440", "PREOPEN_SHARES": "10", "PREOPEN_DB": self.path}), **env}
        return m.Config.from_env(self.env)

    def factory(self, owner):
        breaks, self.breaks = self.breaks, ""
        if breaks == "before":
            raise sqlite3.OperationalError("unable to open database file")
        ctl = P.Controller(owner)
        ctl.api = ctl.cancel_api = self.api
        self.api.ctl = ctl
        self.made.append(ctl)
        if breaks == "after":
            raise RuntimeError("no such thing")
        return ctl

    async def begin(self, n: int = 3, **env):
        """The mode running, ``n`` rounds quoted by it, one more it does not find (not listed)."""
        markets = LW.windows(n + 1)
        fake, _, self.clock = TP.controller(markets)  # (for what an owner needs beside the bot's own)
        fake.ledger.close()
        self.api = TP.Api(None, markets)
        self.api.unlisted.add(markets[n]["categorySlug"])
        self.fourth = markets[n]
        bot = self.bot = LW.bot_with(fake, self.factory)
        bot.PREOPEN_LET_GO_S = 0.0  # (two minutes: StopTests)
        bot.config = self.configured(**env)
        bot.live, bot.errors = fake.owner.live, []
        for name in ("live_paused", "live_killed", "live_exposure", "sim_trades", "live_daily_pnl"):
            setattr(bot, name, getattr(fake.owner, name))
        await bot.preopen_apply()
        first = bot.preopen
        await until(lambda: resting(self.api) == 2 * n and all(row.get("placed_ms") for row in first.ledger.rows.values()))
        return first

    async def save(self, **env) -> None:
        self.bot.config = self.configured(**env)
        await self.bot.preopen_apply()

    @staticmethod
    def refused_last(ctl) -> None:
        """``ctl`` ends with a write refused and none taken since."""
        async def on_stop():
            ctl.unwritten_ms, ctl.unwritten_why = NOW, LW.WHY
        ctl.on_stop = on_stop

    def counted(self) -> list:
        """The ledgers opened from now on."""
        opened, real = [], P.Ledger.__init__

        def init(ledger, *args, **kw):
            opened.append(args)
            real(ledger, *args, **kw)
        patch = mock.patch.object(P.Ledger, "__init__", init)
        patch.start()
        self.addCleanup(patch.stop)
        return opened


class GoesOnTests(Mode):
    async def test_a_saved_setting_goes_on_with_the_records(self):
        first = await self.begin()
        ledger, rows, at = first.ledger, dict(first.ledger.rows), first.ledger.archived_at
        opened = self.counted()
        self.assertFalse(ledger.held, "begun on an empty file")
        with mock.patch.object(P.Ledger, "archive_old", side_effect=AssertionError("the pass a start makes: made already, the next one due by the clock")):
            for n, env in enumerate(({"PREOPEN_CANCEL_SECONDS": "15"}, {"PREOPEN_AHEAD_MINUTES": "1200"}, {"PREOPEN_MARKETS": "btc,eth"}), 2):
                await self.save(**env)
                now = self.bot.preopen
                self.assertEqual((len(self.made), now, now.ledger, opened, self.bot.preopen_opened), (n, self.made[-1], ledger, [], None))
        self.assertTrue(now.archived_ms == at > 0)
        self.assertTrue(ledger.held, "...which holds records now, as one opened now would say")
        self.assertEqual({k: id(row) for k, row in now.ledger.rows.items()}, {k: id(row) for k, row in rows.items()}, "the very same records")
        self.assertEqual((resting(self.api), self.api.removed), (6, []), "the orders rest on")
        self.assertEqual({row["cancel_ms"] - row["start_ms"] for row in rows.values()}, {-15_000}, "...and leave when the settings say now")
        self.assertEqual(on_file(self.path), json.loads(json.dumps(rows)), "the file is as memory is")
        # the new one writes it as the first did: a round found a moment later
        self.api.unlisted.clear()
        c = P.candidate(self.fourth, NOW, self.bot.config, now.settings)
        await until(lambda: now.account_at)
        await now.place_pair(c)
        await until(lambda: resting(self.api) == 8)
        self.assertEqual(sorted(on_file(self.path)), sorted([*rows, c["slug"]]))
        self.assertTrue(now.ledger.in_step())
        fresh = P.Ledger(self.path)
        self.addCleanup(fresh.close)
        self.assertEqual(indexes(fresh), indexes(now.ledger), "as a start reads it")
        await self.bot.preopen_stop("进程停止", keep=True)
        self.assertEqual((closed(ledger), self.bot.preopen_opened), (True, None), "the process's end closes it, as ever")

    async def test_a_page_being_made_meanwhile_stands(self):
        """The review page's figures are made in slices (live.ReviewWarm); each save under them had them given up, twice, and then made in
        one piece on the event loop."""
        first = await self.begin()
        stamp = self.bot.review_stamp()
        await self.save(PREOPEN_CANCEL_SECONDS="15")
        self.assertIsNot(self.bot.preopen, first)
        self.assertEqual((self.bot.review_stamp(), first.ledger.taken_off), (stamp, 0))
        await self.save(PREOPEN_PRICE_CENTS="48")
        await until(lambda: self.bot.preopen.ledger.taken_off)
        self.assertEqual((self.bot.review_stamp(), first.ledger.taken_off), (stamp, 3), "three pairs withdrawn as it began: counted by themselves (live.ReviewWarm.fits)")
        self.bot.preopen.ledger.levels_moved += 3
        self.assertNotEqual(self.bot.review_stamp(), stamp, "levels moved to another place as it began: made again")
        with mock.patch.object(L.LiveBot, "preopen_hand_over", return_value=False):
            await self.save(PREOPEN_CANCEL_SECONDS="16")
        self.assertNotEqual(self.bot.review_stamp(), stamp, "read afresh: other records")
        stamp = self.bot.review_stamp()
        await self.bot.preopen_stop("off", keep=True)
        self.assertNotEqual(self.bot.review_stamp(), stamp)

    async def test_pause_and_loss_line_go_with_it(self):
        """What the controller reads off the ledger's settings: as after a start."""
        first = await self.begin()
        self.bot.preopen_pause_now(first, True)
        first.loss_rec = {"day": "2026-11-06", "limit": 5.0}
        first.ledger.kept(P.LOSS_STOP_KEY, first.loss_rec)
        await self.save(PREOPEN_CANCEL_SECONDS="15")
        now = self.bot.preopen
        self.assertIsNot(now, first)
        self.assertEqual((now.manual_pause, now.loss_rec), (True, first.loss_rec))

    async def test_switched_on_again_while_it_winds_down(self):
        first = await self.begin()
        gate = asyncio.Event()

        async def later(ids):
            await gate.wait()
            return {"removed": [], "noop": []}
        self.api.remove_orders = later
        opened = self.counted()
        await self.save(PREOPEN_15M="off")
        self.assertIs(self.bot.preopen, first)
        self.assertTrue(first.winding)
        del self.api.remove_orders
        gate.set()
        await self.save(PREOPEN_15M="on")
        now = self.bot.preopen
        self.assertTrue(now is self.made[1] and now is not first and now.ledger is first.ledger and not now.winding)
        self.assertEqual(opened, [])
        self.assertIsNone(self.bot.preopen_handed)

    async def test_a_placement_cut_short(self):
        """A save while a pair's requests are out: its record is handed over as the file has it — the signature is the request's alone —
        and the request keeps its own."""
        first = await self.begin()
        gate, out = asyncio.Event(), []

        async def before():
            await gate.wait()
        real = self.api.create_order

        async def create_order(body):
            out.append(body)
            return await real(body)
        self.api.before, self.api.create_order = before, create_order
        self.api.unlisted.clear()
        c = P.candidate(self.fourth, NOW, self.bot.config, first.settings)
        await until(lambda: len(out) == 2)
        row = first.ledger.rows[c["slug"]]
        self.assertEqual({o["state"] for o in row["orders"].values()}, {"placing"})
        self.assertTrue(all(P.unsigned(o) is not o for o in row["orders"].values()), "signed, for the request")
        await self.save(PREOPEN_CANCEL_SECONDS="15")
        now = self.bot.preopen
        self.assertIs(now.ledger.rows[c["slug"]], row)
        self.assertTrue(all(P.unsigned(o) is o for o in row["orders"].values()))
        self.assertTrue(all("signature" in P.signed_of(body) for body in out), "what was being sent is as it was")
        self.assertEqual(on_file(self.path), json.loads(json.dumps(now.ledger.rows)))
        self.api.before = None
        gate.set()


class AfreshTests(Mode):
    """Read again, whole, as it was: the records in memory are not known to be the file's."""

    async def same_records(self, first, opened, n=1):
        now = self.bot.preopen
        self.assertTrue(now is not None and now is not first and now.ledger is not first.ledger)
        self.assertEqual((len(opened), closed(first.ledger), self.bot.preopen_opened), (n, True, None))
        self.assertEqual(sorted(now.ledger.rows), sorted(on_file(self.path)))
        await until(lambda: self.bot.preopen_emptying.done())
        self.assertEqual((first.ledger.rows, first.ledger.pending(), first.account_rows, first.listed_ids, first.details), ({}, [], [], set(), {}), "the old copy is let go of")
        self.assertTrue(now.ledger.rows)

    async def test_after_a_crash(self):
        first = await self.begin()
        first.check_loss_stop = None  # (the cancellation loop's next turn ends the mode)
        await until(lambda: not first.alive)
        opened = self.counted()
        await self.bot.preopen_apply()
        await self.same_records(first, opened)

    async def test_a_stop_cut_short(self):
        first = await self.begin()

        async def never():
            await asyncio.sleep(60)
        first.on_stop = never
        stop, opened = self.bot.preopen_stop, self.counted()
        self.bot.preopen_stop = lambda why, keep=False, timeout=20.0, hand=False: stop(why, keep, 0.05, hand)
        await self.save(PREOPEN_CANCEL_SECONDS="15")
        del self.bot.preopen_stop
        await self.same_records(first, opened)

    async def test_one_that_ended_in_an_error_as_it_was_stopped(self):
        first = await self.begin()

        async def broken():
            raise RuntimeError("on the way out")
        first.on_stop = broken
        opened = self.counted()
        await self.save(PREOPEN_CANCEL_SECONDS="15")
        await self.same_records(first, opened)

    async def test_with_a_write_owed(self):
        first = await self.begin()
        LW.refuse(first)
        row = next(iter(first.ledger.rows.values()))
        row["reason"] = "没写进文件的改动"
        self.assertFalse(first.keep(row))
        opened = self.counted()
        await self.save(PREOPEN_CANCEL_SECONDS="15")
        await self.same_records(first, opened)
        self.assertEqual(self.bot.preopen.ledger.rows[row["slug"]]["reason"], "没写进文件的改动", "(handed over by itself, as ever: Ledger.inherit)")

    async def test_a_setting_the_file_did_not_take(self):
        first = await self.begin()
        LW.refuse(first)
        self.bot.preopen_pause_now(first, True)
        self.assertEqual(first.ledger.owed, {"paused": True})
        opened = self.counted()
        await self.save(PREOPEN_CANCEL_SECONDS="15")
        await self.same_records(first, opened)
        self.assertTrue(self.bot.preopen.manual_pause)

    async def test_a_file_that_refused_a_moment_ago(self):
        """Nothing of it is owed as the controller ends, but it has not seen the file take a write since: read afresh."""
        first = await self.begin()
        self.refused_last(first)
        opened = self.counted()
        await self.save(PREOPEN_CANCEL_SECONDS="15")
        await self.same_records(first, opened)

    async def test_another_file(self):
        first = await self.begin()
        other = str(pathlib.Path(self.path).with_name("other.sqlite3"))
        opened = self.counted()
        await self.save(PREOPEN_DB=other)
        now = self.bot.preopen
        self.assertEqual((now.ledger.path, opened, closed(first.ledger), self.bot.preopen_opened), (other, [(other,)], True, None))
        self.assertEqual(sorted(on_file(self.path)), sorted({P.window_of(row) for row in on_file(self.path).values()}), "the first file as it was left")

    async def test_in_memory_alone(self):
        first = await self.begin(PREOPEN_DB=":memory:")
        opened = self.counted()
        await self.save(PREOPEN_CANCEL_SECONDS="15")
        self.assertEqual((opened, self.bot.preopen.ledger is first.ledger, closed(first.ledger)), ([(":memory:",)], False, True))

    async def test_one_waits_already(self):
        """Never two of them open: the one that waits is the next controller's."""
        first = await self.begin()
        waiting = self.bot.preopen_opened = P.Ledger(self.path)
        self.assertFalse(self.bot.preopen_hand_over(first, self.bot.preopen_task))
        await self.save(PREOPEN_CANCEL_SECONDS="15")
        self.assertEqual((self.bot.preopen.ledger is waiting, closed(first.ledger), closed(waiting)), (True, True, False))

    async def test_a_ledger_of_another_kind(self):
        """The suites' stand-ins, and a controller with none."""
        await self.begin()
        done = asyncio.get_running_loop().create_future()
        done.set_result(None)
        for ledger in (None, types.SimpleNamespace(path=self.path, rows={}, owes=False)):
            self.assertFalse(self.bot.preopen_hand_over(types.SimpleNamespace(ledger=ledger), done))
        self.assertIsNone(self.bot.preopen_opened)
        self.bot.preopen_let_go(None)
        self.bot.preopen_let_go(types.SimpleNamespace(ledger=None))


class EndTests(Mode):
    async def test_a_start_that_fails(self):
        """The next controller cannot be made: the ledger is closed, whether the one that failed had taken it or not; what rests is withdrawn,
        and the next try reads the file."""
        for when in ("before", "after"):
            with self.subTest(when=when):
                first = await self.begin()
                opened, self.breaks, again = self.counted(), when, []
                self.bot.preopen_retry = lambda wait, why: again.append(why)
                await self.save(PREOPEN_CANCEL_SECONDS="15")
                self.assertIsNone(self.bot.preopen)
                self.assertEqual((closed(first.ledger), self.bot.preopen_opened, self.bot.preopen_handed, resting(self.api), opened), (True, None, first, 0, []))
                self.assertEqual(len(again), 1)
                self.assertTrue(first.ledger.rows, "...its records are what the withdrawal goes by: kept until a controller is made")
                await self.bot.preopen_apply()
                now = self.bot.preopen
                self.assertEqual((len(opened), now.ledger is first.ledger, self.bot.preopen_handed), (1, False, None))
                await until(lambda: self.bot.preopen_emptying.done())
                self.assertEqual(first.ledger.rows, {})
                await self.asyncTearDown()
                self.made.clear()
                self.path += ".next"
                del self.env

    async def test_the_process_ends_meanwhile(self):
        """Stopped for a saved setting, and no next one made: closed by the run's end (LiveBot.run: preopen_unopened)."""
        first = await self.begin()
        stop = self.bot.preopen_stop

        async def and_the_process(*args, **kw):
            await stop(*args, **kw)
            self.bot.stopping.set()
        self.bot.preopen_stop = and_the_process
        await self.save(PREOPEN_CANCEL_SECONDS="15")
        del self.bot.preopen_stop
        self.assertEqual((self.bot.preopen, self.bot.preopen_opened is first.ledger, closed(first.ledger), resting(self.api)), (None, True, False, 6))
        self.bot.preopen_unopened()
        self.assertEqual((self.bot.preopen_opened, closed(first.ledger)), (None, True))

    async def test_switched_off(self):
        """Wound down to its end: closed, and nothing of it kept."""
        first = await self.begin()
        await self.save(PREOPEN_15M="off")
        for _ in range(200):
            self.clock.ms += 5 * MIN
            await asyncio.sleep(0.02)
            if self.bot.preopen is None:
                break
        self.assertEqual((self.bot.preopen, resting(self.api), closed(first.ledger)), (None, 0, True))
        await until(lambda: self.bot.preopen_emptying.done())
        self.assertEqual((first.ledger.rows, first.account_rows, first.details), ({}, [], {}))
        self.assertEqual(len(on_file(self.path)), 3, "the file has them")

    async def test_the_records_go_without_the_collector(self):
        """A stopped controller is a ring of objects set aside from the collector: what it held goes all the same, the records a few at a
        time — and nothing of what the next one goes on with."""
        first = await self.begin()
        ledger = first.ledger
        watched = {}
        for slug, row in list(ledger.rows.items()):
            ledger.rows[slug] = row = Row(row)
            ledger.save(row)
            watched[slug] = weakref.ref(row)
        del row
        before = gc.isenabled()
        gc.collect()
        gc.disable()
        try:
            await self.save(PREOPEN_CANCEL_SECONDS="15")
            now = self.bot.preopen
            self.assertTrue(now.ledger is ledger and all(ref() is not None for ref in watched.values()), "taken over")
            self.assertFalse(hasattr(self.bot, "preopen_emptying"))
            self.refused_last(now)  # (the next one reads the file)
            for task in now.settling.values():
                task.cancel()
            await self.save(PREOPEN_CANCEL_SECONDS="20")
            self.assertIsNot(self.bot.preopen.ledger, ledger)
            await until(lambda: self.bot.preopen_emptying.done())
            self.assertEqual([slug for slug, ref in watched.items() if ref() is not None], [])
        finally:
            if before:
                gc.enable()

    async def test_let_go_a_few_at_a_time(self):
        ledger = P.Ledger(":memory:")
        rows = [Row(slug=f"r{i}", key="BTC-5M", phase="closed", accounted=True, orders={}, start_ms=NOW) for i in range(1050)]
        for row in rows:
            ledger.rows[row["slug"]] = row
        ledger.reindex()
        refs, table = [weakref.ref(row) for row in rows], ledger.rows
        ledger.close()
        rows.clear()
        del row
        task, left = asyncio.ensure_future(ledger.empty()), []
        await asyncio.sleep(0)
        self.assertEqual((ledger.rows, ledger.pending(), len(table)), ({}, [], 1050), "gone from the ledger at once; whoever walks the table still has it whole")
        table = None
        while not task.done():
            left.append(sum(ref() is not None for ref in refs))
            await asyncio.sleep(0)
        self.assertEqual(sum(ref() is not None for ref in refs), 0)
        self.assertGreaterEqual(len(set(left)), 4, "the event loop has its turns in between")


class AdoptTests(Mode):
    """A start's look at the records it finds (Controller.adopting): a round's rules once a round, the event loop's turn in between."""

    async def left(self, n: int = 5, below: tuple = ("0.47", "0.45"), **env) -> P.Controller:
        """A controller on what the one before left: ``n`` rounds resting, 49¢ and two deeper levels each (``below``), its settings changed by ``env``."""
        ctl = await self.begin(n)
        await self.bot.preopen_stop("test", keep=True)
        for slug, row in list(on_file(self.path).items()):
            for level, price in enumerate(below, 1):
                deep = copy.deepcopy(row)
                deep.update(slug=f"{slug}#{level}", level=level, price=price)
                for side, order in deep["orders"].items():
                    amounts = L.limit_amounts(True, L.to_wei(price), L.to_wei(10))
                    P.signed_of(order["body"]).update(makerAmount=str(amounts["maker"]), takerAmount=str(amounts["taker"]))
                    order.update(id=f"{order['id']}-{level}", hash=f"{order['hash']}{level}")
                with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:
                    conn.execute("INSERT INTO pairs VALUES (?,?)", (deep["slug"], json.dumps(deep)))
        self.bot.config = self.configured(**{"PREOPEN_PRICE_CENTS": "49", "PREOPEN_LEVELS": "47x10,45x10", **env})
        ctl = P.Controller(types.SimpleNamespace(**{**vars(ctl.owner), "config": self.bot.config}) if not isinstance(ctl.owner, L.LiveBot) else self.bot)
        self.addCleanup(ctl.ledger.close)
        self.assertEqual(len(ctl.ledger.rows), (1 + len(below)) * n)
        starts = [row["start_ms"] for row in ctl.ledger.rows.values()]
        self.assertEqual((ctl.listed_until_ms, ctl.listed_by_card, min(starts) < max(starts)), (max(starts), {"BTC-15M": max(starts)}, True), "how far it was listed")
        return ctl

    async def test_how_far_it_was_listed(self):
        """The latest round on record, over all cards and card by card, as a controller begins (the status's 发布到, the discovery's horizon)."""
        ctl = await self.left(2)
        row = max(ctl.ledger.rows.values(), key=lambda r: r["start_ms"])
        for key, by in (("ETH-15M", 900_000), ("BNB-15M", -900_000)):
            ctl.ledger.save({**copy.deepcopy(row), "slug": f"{key}-{by}", "key": key, "start_ms": row["start_ms"] + by})
        again = P.Controller(ctl.owner)
        self.addCleanup(again.ledger.close)
        at = row["start_ms"]
        self.assertEqual((again.listed_until_ms, again.listed_by_card), (at + 900_000, {"BTC-15M": at, "ETH-15M": at + 900_000, "BNB-15M": at - 900_000}))

    async def test_a_round_judged_once(self):
        ctl = await self.left()
        asked, real = [], ctl.round_rules
        ctl.round_rules = lambda *at: asked.append(at) or real(*at)
        ctl.adopt()
        self.assertEqual((ctl.resumed, len(asked), len(set(asked))), (15, 5, 5), asked)
        # asked for alone it looks them up itself
        row = next(iter(ctl.ledger.rows.values()))
        self.assertEqual((ctl.differs(row), len(asked)), ("", 6))
        rounds: dict = {}
        self.assertEqual((ctl.differs(row, rounds), ctl.resumable(row, rounds), len(asked)), ("", True, 7))
        rounds[(row["key"], row["start_ms"])] = None
        self.assertIsNone(ctl.differs(row, rounds), "a round the rules keep out, whatever its orders say")

    async def test_the_loops_turn_in_between(self):
        whole = await self.left(PREOPEN_CANCEL_SECONDS="20", PREOPEN_KEEP_PLACED="on", PREOPEN_LEVELS="47x10,44x10")
        whole.adopt()
        want, file = json.dumps(whole.ledger.rows), on_file(self.path)
        self.assertEqual((whole.resumed, len(whole.kept)), (15, 5))
        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:  # as it was before
            for slug, row in file.items():
                conn.execute("UPDATE pairs SET body=? WHERE slug=?", (json.dumps({**row, "cancel_ms": row["start_ms"] - 10_000}), slug))
        ctl, turns = P.Controller(whole.owner), []
        self.addCleanup(ctl.ledger.close)
        with mock.patch.object(P, "ADOPT_SLICE_S", 0), mock.patch.object(P, "ADOPT_CHUNK", 4):
            steps = ctl.adopting()
            for _ in steps:
                turns.append(ctl.resumed)
        self.assertGreaterEqual(len(turns), 15 + 3, "one after each record, one after each lot saved")
        self.assertEqual((json.dumps(ctl.ledger.rows), on_file(self.path), ctl.resumed, ctl.kept, ctl.frozen, ctl.listed_by_card),
                         (want, file, 15, whole.kept, whole.frozen, whole.listed_by_card))

    async def test_stopped_in_the_middle(self):
        """What was changed so far is saved — the run is cut short at a turn of the loop — and nothing else."""
        ctl = await self.left(PREOPEN_CANCEL_SECONDS="15")
        with mock.patch.object(P, "ADOPT_SLICE_S", 0), mock.patch.object(P, "ADOPT_CHUNK", 2):
            with contextlib.closing(ctl.adopting()) as steps:
                for _ in steps:
                    if ctl.resumed == 7:
                        break
        file = on_file(self.path)
        self.assertEqual([row["cancel_ms"] - row["start_ms"] for row in file.values()], [-15_000] * 7 + [-20_000] * 8)
        self.assertEqual(file, json.loads(json.dumps(ctl.ledger.rows)))

    async def test_the_levels_move_round_by_round(self):
        """A level taken out of the ladder: those below it move to the place before in every round — some rounds a transaction, the event
        loop's turn after each, no round half written; cut off between two, the next start moves the rest."""
        ctl = await self.left(below=("0.47", "0.45", "0.43"), PREOPEN_LEVELS="45x10,43x10")
        before = on_file(self.path)
        rounds = sorted(slug for slug in before if "#" not in slug)
        self.assertEqual(len(rounds), 5)

        def moved(rows: dict) -> list[str]:
            """The rounds moved — every round as it was or moved whole."""
            out = []
            for slug in rounds:
                mine = {key[len(slug):]: (row["price"], row["level"], row["phase"], row["orders"]["up"]["id"]) for key, row in rows.items() if key.startswith(slug)}
                was = {key[len(slug):]: (row["price"], row["level"], row["phase"], row["orders"]["up"]["id"]) for key, row in before.items() if key.startswith(slug)}
                if mine != was:
                    self.assertEqual(mine, {"": was[""], "#1@0": was["#1"], "#1": ("0.45", 1, "active", was["#2"][3]), "#2": ("0.43", 2, "active", was["#3"][3])}, slug)
                    out.append(slug)
            return out
        seen = []
        with mock.patch.object(P, "RELEVEL_CHUNK", 4):  # (a round writes three: the one that steps aside, the two that move)
            for _ in ctl.relevel({}):
                self.assertEqual(moved(on_file(self.path)), moved(ctl.ledger.rows), "on file as in memory, at each turn of the loop")
                seen.append(len(moved(ctl.ledger.rows)))
        self.assertEqual((seen, len(moved(on_file(self.path))), ctl.relevelled, ctl.ledger.levels_moved), ([2, 4], 5, 10, 10))
        self.assertTrue(ctl.ledger.in_step())
        whole = P.Controller(ctl.owner)
        self.addCleanup(whole.ledger.close)
        whole.adopt()
        want = on_file(self.path)
        self.assertEqual((whole.relevelled, whole.resumed, sum(row["phase"] == "closing" for row in want.values())), (0, 15, 5))

        with contextlib.closing(sqlite3.connect(self.path)) as conn, conn:  # as it was before
            conn.execute("DELETE FROM pairs")
            conn.executemany("INSERT INTO pairs VALUES (?,?)", [(slug, json.dumps(row)) for slug, row in before.items()])
        cut = P.Controller(ctl.owner)
        self.addCleanup(cut.ledger.close)
        with mock.patch.object(P, "RELEVEL_CHUNK", 4), contextlib.closing(cut.adopting()) as steps:
            next(steps)
        self.assertEqual((len(moved(on_file(self.path))), cut.relevelled), (2, 4))
        rest = P.Controller(ctl.owner)
        self.addCleanup(rest.ledger.close)
        rest.adopt()
        self.assertEqual((rest.relevelled, rest.resumed, on_file(self.path)), (6, 15, want))

    async def test_a_level_put_in_moves_the_others_round_by_round(self):
        """...and one put into the ladder: those below it move to the place after, the deepest first, as many rounds a transaction."""
        ctl = await self.left(PREOPEN_LEVELS="48x10,47x10,45x10")
        rounds, seen = sorted(slug for slug in ctl.ledger.rows if "#" not in slug), []
        with mock.patch.object(P, "RELEVEL_CHUNK", 4):  # (a round writes two)
            for _ in ctl.relevel({}):
                file = on_file(self.path)
                self.assertEqual(file, json.loads(json.dumps(ctl.ledger.rows)), "on file as in memory, at each turn of the loop")
                seen.append(sum(f"{slug}#3" in file for slug in rounds))
        self.assertEqual((seen, ctl.relevelled), ([2, 4], 10))
        self.assertEqual({key: (row["price"], row["level"]) for key, row in on_file(self.path).items()},
                         {f"{slug}{tail}": at for slug in rounds for tail, at in (("", ("0.49", 0)), ("#2", ("0.47", 2)), ("#3", ("0.45", 3)))})

    async def test_what_stands_on_the_place_steps_aside(self):
        """A record on the key a level moves to — withdrawn, its final reads still to come — steps aside, in its own round alone; under the
        next attempt's name where that of its own is taken. Nothing is written over."""
        ctl = await self.left(4, PREOPEN_LEVELS="48x10,47x10,45x10")
        first, second, third, last = sorted(slug for slug in ctl.ledger.rows if "#" not in slug)
        at = {key: row["orders"]["up"]["id"] for key, row in ctl.ledger.rows.items()}
        for slug, name in ((first, f"{first}#3"), (second, f"{second}#3"), (second, f"{second}#3@0"), (second, f"{second}#3@4")):
            row = copy.deepcopy(ctl.ledger.rows[f"{slug}#2"])
            row.update(slug=name, level=3, attempt=int(name.partition("@")[2] or 0), phase="closing")
            for side, order in row["orders"].items():
                order.update(id=f"{name}-{side}", hash=f"0x{name}-{side}")
            ctl.ledger.save(row)
            at[name] = row["orders"]["up"]["id"]
        ctl.adopt()
        self.assertEqual({key: (row["orders"]["up"]["id"], row["phase"]) for key, row in ctl.ledger.rows.items() if "#3" in key},
                         {f"{first}#3@0": (at[f"{first}#3"], "closing"), f"{first}#3": (at[f"{first}#2"], "active"),
                          f"{second}#3@0": (at[f"{second}#3@0"], "closing"), f"{second}#3@4": (at[f"{second}#3@4"], "closing"),
                          f"{second}#3@5": (at[f"{second}#3"], "closing"), f"{second}#3": (at[f"{second}#2"], "active"),
                          f"{third}#3": (at[f"{third}#2"], "active"), f"{last}#3": (at[f"{last}#2"], "active")})
        self.assertEqual((ctl.ledger.rows[f"{second}#3@5"]["attempt"], len(ctl.ledger.rows), ctl.ledger.in_step()), (5, 16, True))
        self.assertEqual(ctl.ledger.taken_off, 0, "none withdrawn by this start: those four were before it")
        self.assertEqual(on_file(self.path), json.loads(json.dumps(ctl.ledger.rows)))

    async def test_one_being_withdrawn_as_it_moves(self):
        """/live cancel <id> between two portions of a move: what says the pair is being withdrawn goes with its record. Left on the old key,
        the level that stands there now was passed over by every retry and read until the next start."""
        ctl = await self.left(below=("0.47", "0.45", "0.43"), PREOPEN_LEVELS="45x10,43x10")
        rounds = sorted(slug for slug in ctl.ledger.rows if "#" not in slug)
        rows = {key: ctl.ledger.rows[f"{rounds[-1]}#{key}"] for key in (1, 2, 3)}
        gate, asked = asyncio.Event(), []

        async def refused(ids):
            asked.append(ids)
            await gate.wait()
            raise m.RemoteError("HTTP 502: Bad Gateway")
        self.api.remove_orders = refused
        ctl.api = ctl.cancel_api = self.api
        with mock.patch.object(P, "RELEVEL_CHUNK", 1):
            steps = ctl.relevel({})
            next(steps)
            passes = [asyncio.ensure_future(ctl.cancel_pair(rows[key], "管理员撤单")) for key in (1, 2)]
            await until(lambda: len(asked) == 2)
            self.assertEqual(ctl.cancelling, {f"{rounds[-1]}#1", f"{rounds[-1]}#2"})
            for _ in steps:
                pass
        self.assertEqual([rows[key]["slug"] for key in (1, 2, 3)], [f"{rounds[-1]}#1@0", f"{rounds[-1]}#1", f"{rounds[-1]}#2"])
        self.assertEqual(ctl.cancelling, {f"{rounds[-1]}#1@0", f"{rounds[-1]}#1"}, "each under its key now, the one between them not")
        gate.set()
        self.assertEqual([str(e) for e in await asyncio.gather(*passes, return_exceptions=True)], ["HTTP 502: Bad Gateway"] * 2)
        self.assertEqual(ctl.cancelling, set())

    async def test_the_levels_moved_and_moved_back(self):
        """The count the review page's sliced figures go by (LiveBot.review_stamp) is the ledger's, over every start: as many moved back are no
        less moved."""
        ctl = await self.left(PREOPEN_LEVELS="45x10")
        ctl.adopt()
        ledger, had = ctl.ledger, ctl.relevelled
        self.bot.config = self.configured(PREOPEN_PRICE_CENTS="49", PREOPEN_LEVELS="46x10,45x10")
        self.bot.preopen_opened = ledger
        again = P.Controller(self.bot)
        self.assertIs(again.ledger, ledger)
        again.adopt()
        self.assertEqual((had, again.relevelled, ledger.levels_moved), (5, 5, 10))

    async def test_the_modes_own_run(self):
        """run gives the loop its turn between two steps — and stopped there, by its stop or cut off, ends as at any other time."""
        ctl = await self.begin()
        await self.bot.preopen_stop("test", keep=True)
        for how, cancel_s in (("on", 15), ("stop", 16), ("cancel", 17)):
            self.bot.config = self.configured(PREOPEN_CANCEL_SECONDS=str(cancel_s))
            ctl = P.Controller(self.bot)
            ctl.api = ctl.cancel_api = self.api
            self.api.ctl, ctl.keep_on_stop = ctl, True
            seen, judged, real = [], [], ctl.differs
            ctl.differs = lambda pair, rounds=None, real=real, judged=judged: judged.append(pair["slug"]) or real(pair, rounds)
            with mock.patch.object(P, "ADOPT_SLICE_S", 0):
                task = asyncio.ensure_future(ctl.run())
                while len(judged) < 3 and not task.done():
                    await asyncio.sleep(0)
                    seen.append(len(judged))
                    if len(judged) == 2 and how == "stop":
                        ctl.stop.set()
                    if len(judged) == 2 and how == "cancel":
                        task.cancel()
                self.assertTrue({1, 2} <= set(seen), (how, seen))
                if how == "on":
                    await until(lambda: ctl.account_at)
                    ctl.stop.set()
                await asyncio.wait([task], timeout=5)
            self.assertEqual((task.cancelled(), ctl.resumed, ctl.alive), (how == "cancel", 2 if how == "cancel" else 3, False), how)
            self.assertEqual({row["phase"] for row in ctl.ledger.rows.values()}, {"active"}, how)
            self.assertEqual(self.api.removed, [], "left resting for the next one")
            self.assertEqual([(row["start_ms"] - row["cancel_ms"]) // 1000 for row in on_file(self.path).values()], [17, 17, 16] if how == "cancel" else [cancel_s] * 3,
                             "what it had changed by then is on file as it ends")
            ctl.ledger.close()


class StopTests(Mode):
    """An operator's withdrawal that began with a controller no longer there as it is made, or as it is answered (LiveBot.live_cancel_both,
    preopen_let_go): what still rests is said, the stop no success over it."""

    async def crashed(self) -> P.Controller:
        """Three rounds resting, the mode ended by an error, every removal refused by Predict."""
        first = await self.begin()

        async def refused(ids):
            await self.answers.wait()
            raise m.RemoteError("HTTP 503: service unavailable")
        self.answers = asyncio.Event()
        self.answers.set()
        self.api.remove_orders = refused
        first.check_loss_stop = None  # (the cancellation loop's next turn ends the mode)
        await until(lambda: not first.alive)
        self.bot.live_cancel_lines, self.bot.preopen_share_line = {}, lambda: ""
        self.assertEqual(resting(self.api), 6)
        return first

    async def test_the_controller_there_is_by_now(self):
        """The stop waits for the model trader's part; meanwhile the crash's own retry, or a setting saved, makes the next controller."""
        for how, whose in (("alone", "预挂模式已停止：还有 6 张没撤成（HTTP 503"), ("retry", "预挂单还有 6 张没撤成（HTTP 503"), ("save", "预挂单还有 6 张没撤成（HTTP 503")):
            with self.subTest(how=how):
                first = await self.crashed()
                gate = asyncio.Event()

                async def own(words, now_ms):
                    await gate.wait()
                    return "没有真实挂单可撤。"
                self.bot.live_cancel_own = own
                asked = asyncio.ensure_future(self.bot.live_cancel_both(["all"], self.bot.market.now_ms()))
                await asyncio.sleep(0)
                if how == "retry":
                    await self.bot.preopen_apply()
                if how == "save":
                    await self.save(PREOPEN_CANCEL_SECONDS="15")
                if how != "alone":
                    self.assertIsNot(self.bot.preopen, first)
                    await until(lambda: self.bot.preopen_emptying.done())
                gate.set()
                text = await asked
                self.assertIn(whose, text)
                self.assertTrue(text.endswith("\n原策略没有真实挂单可撤。"), text)
                self.assertTrue(self.bot.live_cancel_failed(text), "no success: they rest on")
                self.assertEqual((resting(self.api), self.bot.preopen.manual_pause), (6, True))
                await self.asyncTearDown()
                self.made.clear()
                self.path += ".next"
                del self.env

    async def test_its_records_stand_two_minutes_on(self):
        """Whoever began with the crashed controller counts by its records to the end: they are dropped a while after the next one is made
        (at once, a withdrawal asked of it found nothing left: a success over six orders on the book)."""
        self.assertEqual(L.LiveBot.PREOPEN_LET_GO_S, 120.0)
        for wait_s, said in ((0.0, ""), (0.5, "预挂模式已停止：还有 6 张没撤成（HTTP 503: service unavailable；各自到期前仍挂着；重新打开预挂会接着撤，或再发一次）")):
            with self.subTest(wait_s=wait_s):
                first = await self.crashed()
                self.bot.PREOPEN_LET_GO_S = wait_s
                await self.bot.preopen_apply()
                self.assertIsNot(self.bot.preopen, first)
                self.assertEqual((first.account_rows, first.details), ([], {}), "the rest at once")
                await asyncio.sleep(0.05)
                self.assertEqual((len(first.ledger.rows), self.bot.preopen_emptying.done()), (3, False) if said else (0, True))
                self.assertEqual(await first.withdraw_all("管理员撤单"), said)
                await until(lambda: self.bot.preopen_emptying.done())
                self.assertEqual((first.ledger.rows, len(self.bot.preopen.ledger.rows)), ({}, 3))
                await self.asyncTearDown()
                self.made.clear()
                self.path += ".next"
                del self.env

    async def test_the_pause_shows_the_controller_there_is(self):
        first = await self.crashed()
        self.answers.clear()
        asked = asyncio.ensure_future(self.bot.cmd_preopen(m.Request("/preopen", ["pause"], 1, 0, 1)))
        await asyncio.sleep(0)
        await self.bot.preopen_apply()
        await until(lambda: self.bot.preopen_emptying.done())
        self.answers.set()
        text = await asked
        self.assertTrue(text.startswith("预挂模式已停止：还有 6 张没撤成（HTTP 503"), text)
        self.assertTrue(self.bot.preopen is not first and self.bot.preopen.manual_pause)
        self.assertIn("已记录 3 场", text)
        self.assertNotIn("预挂模式已停止", text.partition("\n")[2], "the status of the one that runs")


class StatusTests(Mode):
    async def test_the_parts_ahead_of_it(self):
        ctl = await self.begin()
        await self.bot.preopen_stop("test", keep=True)
        ctl.alive = True
        ctl.ledger = P.Ledger(self.path)
        self.addCleanup(ctl.ledger.close)
        whole, calls, turns = ctl.status(), [], [0]
        for name in ctl.STATUS_PARTS:
            real = getattr(ctl, name)
            setattr(ctl, name, lambda *args, real=real, name=name: calls.append((name, turns[0])) or real(*args))

        async def others():
            while True:
                turns[0] += 1
                await asyncio.sleep(0)
        beside = asyncio.ensure_future(others())
        try:
            await ctl.status_ready()
            self.assertEqual([name for name, _ in calls], list(ctl.STATUS_PARTS))
            self.assertEqual(len({turn for _, turn in calls}), len(calls), "a turn of the event loop each")
            self.assertEqual(ctl.status(), whole)
            self.assertEqual(len(calls), len(ctl.STATUS_PARTS), "not worked out twice")
            self.assertEqual(ctl.status(), whole)
            self.assertEqual(len(calls), 2 * len(ctl.STATUS_PARTS), "for the one status after it alone: the next is worked out as it is asked for")
        finally:
            beside.cancel()

    async def test_the_commands(self):
        ctl = await self.begin()
        self.bot.PREOPEN_SAID = None
        ready, order = ctl.status_ready, []

        async def noted():
            order.append("ready")
            await ready()
        ctl.status_ready = noted
        real = ctl.status
        ctl.status = lambda: order.append("status") or real()
        said = await self.bot.preopen_said()
        self.assertEqual((said, order), (real(), ["ready", "status"]))
        # every answer of /preopen with the status in it
        bot, took = self.bot, []

        async def kept(result):
            return result

        async def applied():
            took.append("applied")

        async def withdrawn(why):
            return "撤了 6 张"
        bot.control_set = lambda values: took.append(values) or {"ok": True, "message": "存好了"}
        bot.control_kept, bot.preopen_apply, ctl.withdraw_all = kept, applied, withdrawn
        for words, first in (([], real()), (["status"], real()), (["on"], "存好了"), (["weekend", "off"], "存好了"), (["weekend", "cards", "btc"], "存好了"),
                             (["resume"], real()), (["pause"], "撤了 6 张")):
            order.clear()
            answer = await bot.cmd_preopen(m.Request("/preopen", words, 1, 0, 1))
            self.assertEqual(order, ["ready", "status"], words)
            self.assertTrue(answer.startswith(first.split("\n")[0]) and real().split("\n")[0] in answer, (words, answer[:300]))
        self.assertEqual(took, [{"PREOPEN_15M": "on"}, "applied", {"PREOPEN_WEEKEND": "off"}, "applied", {"PREOPEN_WEEKEND_MARKETS": "btc"}, "applied"])
        # switched off while its parts were worked out
        async def off():
            self.bot.preopen = None
        ctl.status_ready = off
        self.assertEqual(await self.bot.preopen_said(), "开盘前预挂模式已关闭")
        self.bot.preopen = ctl
        # a stand-in without parts
        await L.LiveBot.preopen_ready(types.SimpleNamespace())
        await L.LiveBot.preopen_ready(None)
        # /live alone: its text has the status in it, the parts are worked out first
        order.clear()

        async def ahead(mode):
            order.append(mode)
        owner = types.SimpleNamespace(preopen=ctl, preopen_ready=ahead, LIVE_WORDS=L.LiveBot.LIVE_WORDS, live_text=lambda now: order.append("text") or "…")
        reply = await L.LiveBot.live_action(owner, "", [], NOW)
        self.assertEqual((reply.text, order), ("…", [ctl, "text"]))


CARDS = {"BTC-5M": ("btc-updown-5m-", 300), "BTC-15M": ("btc-updown-15m-", 900), "ETH-15M": ("eth-updown-15m-", 900)}


def random_rows(rng, now: int, calm: bool) -> list[dict]:
    """Records of rounds before and after ``now``, up to three levels and five attempts each, in every state one can be in (``calm``: no
    refusal among them — a round's tries run out)."""
    states = ["final", "not_sent", "not_found"] if calm else ["open", "final", "final", "final", "removed", "rejected", "rejected", "not_sent", "not_found", "unknown"]

    def order(state=None):
        state = state or rng.choice(states)
        o = {"state": state, "filled": rng.choice([0, 0, 0, 20]) if state == "final" else 0, "hash": f"0x{rng.getrandbits(64):016x}", "index_set": 1}
        if state == "rejected":
            o["error"] = rng.choice(["post only would cross", "insufficient collateral"])
        return o
    out = []
    for key, (stem, step) in CARDS.items():
        for k in range(rng.randint(-26, 0), rng.randint(1, 12)):
            start = (now // 1000 // step + k) * step * 1000
            for level in range(rng.randint(1, 3)):
                tries = rng.choice([1, 1, 2, 3, 4, *([4, 5] if calm else [])])
                for a in range(tries):
                    if rng.random() < .1:
                        continue
                    last, cancel = a == tries - 1, start - rng.choice([3000, 5000])
                    row = {"slug": f"{stem}{start // 1000}" + (f"#{level}" if level else "") + ("" if last else f"@{a}"), "key": key, "name": f"{key} {k}",
                           "market_id": str(start // 1000 + len(key)), "level": level, "attempt": a if rng.random() < .9 else max(0, a - 1), "start_ms": start,
                           "cancel_ms": cancel, "expires": start // 1000 - 1, "price": "0.49", "shares": "20", "phase": "closed", "reason": "",
                           "orders": {"up": order(), "down": order()}}
                    if last and rng.random() < (.6 if start > now else .1):
                        row.update(phase="active", orders={"up": order("open"), "down": order("open")})
                    elif all(o["state"] in P.TERMINAL and P.order_verified(o) for o in row["orders"].values()):
                        if rng.random() < .9:
                            row.update(accounted=True, accounted_day="2026-11-06", pnl=rng.choice([0.0, 4.2, -9.6]))
                    if rng.random() < .8:
                        row["created_ms"] = start - rng.randint(60, 86_000) * 1000
                        row.update(seen_ms=row["created_ms"] - 500, placed_ms=row["created_ms"] + rng.randint(0, 9000))
                    if start <= now and rng.random() < .8:
                        row["open_seen_ms"] = start - rng.randint(1, 60) * 1000
                    if cancel <= now and rng.random() < .8:
                        row["cancel_sent_ms"] = cancel + rng.choice([0, 0, -900, -1000, -1001, -50_000])
                        row["cancel_done_ms"] = row["cancel_sent_ms"] + rng.randint(80, 2500)
                    out.append(row)
    if rng.random() < .3:
        rng.shuffle(out)
    return out


def last_rounds_walked(pairs: list[dict], n: int) -> tuple[list[dict], int]:
    """As it was until 1.155.54: every record gone through."""
    rounds, out = set(), []
    for p in reversed(pairs):
        name = P.window_of(p)
        if name in rounds or len(rounds) < n:
            rounds.add(name)
            out.append(p)
    return out[::-1], len(rounds)


def unquotable_walked(ctl) -> tuple[list, list, list]:
    """As it was until 1.155.54: the latest record of every level there is."""
    strikes, latest, now = ctl.ledger.strikes(), {}, ctl.now()
    for p in ctl.ledger.rows.values():
        if int(p.get("start_ms") or 0) <= now:
            continue
        k = P.record_key(p)
        if k not in latest or int(p.get("attempt") or 0) > int(latest[k].get("attempt") or 0):
            latest[k] = p
    spent, refused, again = [], [], []
    for k, p in latest.items():
        cutoff = ctl.now() + ctl.settings.timing(str(p.get("key") or "")).entry_cutoff * 1000
        if p["phase"] == "active" or not p.get("accounted") or int(p.get("start_ms") or 0) <= cutoff:
            continue
        if P.refused_pair(p):
            later = strikes.get(k, 0) < P.MAX_ATTEMPTS and int(p["start_ms"]) - ctl.now() >= P.REFUSED_RETRY_AHEAD_MS
            (again if later else refused).append(p)
        elif strikes.get(k, 0) >= P.MAX_ATTEMPTS:
            spent.append(p)
    return tuple(sorted(ps, key=lambda p: int(p.get("start_ms") or 0)) for ps in (spent, refused, again))


class RecordTests(unittest.TestCase):
    """The readers that no longer go through every record, against the walks they replace."""

    def test_on_ledgers_made_at_random(self):
        ctl, _, clock = TP.controller(PREOPEN_MARKETS="btc,btc5,eth", PREOPEN_AHEAD_MINUTES="1440")
        self.addCleanup(ctl.ledger.close)
        found = [0, 0, 0, 0]
        for seed in range(100):
            rng = random.Random(seed)
            clock.ms = NOW + rng.randint(0, 86_400_000)
            ctl.ledger.rows = {row["slug"]: row for row in random_rows(rng, clock.ms, seed % 3 == 0)}
            ctl.ledger.reindex()
            rows = sorted(ctl.ledger.rows.values(), key=lambda p: p["cancel_ms"])
            for n in (1, 5, 20):
                for wanted in (lambda p: p.get("cancel_sent_ms") and p.get("cancel_done_ms") and p["cancel_sent_ms"] >= p["cancel_ms"] - 1000,
                               lambda p: p.get("open_seen_ms"), lambda p: p.get("created_ms"), lambda p: False):
                    got, rounds = ctl.ledger.last_rounds(rows, n, wanted)
                    want, count = last_rounds_walked([p for p in rows if wanted(p)], n)
                    self.assertEqual((rounds, sorted(p["slug"] for p in got)), (count, sorted(p["slug"] for p in want)), seed)
                    found[3] += len(got)
            got, want = ctl.unquotable(), unquotable_walked(ctl)
            for i, (a, b) in enumerate(zip(got, want)):
                self.assertEqual([p["slug"] for p in a], [p["slug"] for p in b], seed)
                self.assertTrue(all(x is y for x, y in zip(a, b)))
                found[i] += len(a)
        self.assertTrue(all(n > 20 for n in found), found)

    def test_the_walk_ends_at_the_last_round_wanted(self):
        ledger = P.Ledger(":memory:")
        self.addCleanup(ledger.close)
        for k in range(300):
            for level in range(3):
                slug = f"btc-updown-5m-{NOW // 1000 + 300 * k}" + (f"#{level}" if level else "")
                ledger.rows[slug] = {"slug": slug, "level": level, "phase": "closed", "orders": {}, "start_ms": NOW + 300_000 * k}
        ledger.reindex()
        asked = []
        got, n = ledger.last_rounds(list(ledger.rows.values()), 20, lambda p: asked.append(p["slug"]) or True)
        self.assertEqual((n, len(got)), (20, 60))
        self.assertLess(len(asked), 140, "of 900")


    def test_how_soon_the_newest_twenty_rested(self):
        """发现→挂上 speaks of the last twenty first levels quoted — of no older one, and of no deeper level (those wait on purpose)."""
        ctl, _, clock = TP.controller(PREOPEN_MARKETS="btc5")
        self.addCleanup(ctl.ledger.close)
        for k in range(30):
            start = NOW + 300_000 * (k + 1)
            for level, took in ((0, 90_000 if k < 10 else 1_500), (1, 4_600)):
                slug = f"btc-updown-5m-{start // 1000}" + ("#1" if level else "")
                ctl.ledger.rows[slug] = {"slug": slug, "level": level, "phase": "active", "orders": {}, "start_ms": start, "cancel_ms": start - 3000,
                                         "seen_ms": NOW, "created_ms": NOW + 100, "placed_ms": NOW + took}
        ctl.ledger.reindex()
        self.assertIn("发现→挂上中位 1.5 秒（最长 1.5；20 场）", ctl.timing_line())


class MemoryLineTests(unittest.TestCase):
    def test_the_words(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "status"
            path.write_text("Name:\tpython\nVmPeak:\t 9999999 kB\nVmHWM:\t 2411724 kB\nVmRSS:\t 1187020 kB\nThreads:\t12\n")
            self.assertEqual(m.memory_line(str(path)), "占用 1,159 MB（本次启动后最高 2,355 MB）")
            for text in ("", "VmRSS:\t12 kB\n", "VmHWM:\t12 kB\n", "VmRSS:\tmuch kB\nVmHWM:\tmore kB\n"):
                path.write_text(text)
                self.assertEqual(m.memory_line(str(path)), "", repr(text))
            self.assertEqual(m.memory_line(str(path) + ".none"), "", "a system without it: no line")


if __name__ == "__main__":
    result = unittest.main(verbosity=1, exit=False).result
    if not result.wasSuccessful():
        sys.exit(1)
    print("PREOPEN_HANDOVER_OK")
