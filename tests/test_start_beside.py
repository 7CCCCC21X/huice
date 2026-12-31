"""1.155.49 — a start reads its old records beside the event loop (/diag, 12-24 14:09, minutes after a deploy: the web pages open 17 s after the
process began, the loops running at 84 s, and the event loop held 0.4–2.5 s at a time in the minutes after — nearly all of it waits for the
data disk, one page after another).

- another thread reads the bot's records as the bot itself would, what waits to be written included, and writes nothing (Store.reader);
- the files are brought into the system's memory side by side before the start comes to them (ReadAhead): nothing waits for it, nothing rests on it;
- the trades, the snapshots' factors and the samples' are read by the same code in a thread and put in place on the event loop: the same
  figures; a write or a read meanwhile, or an error: read where it is first asked for, as before;
- the pre-open ledger opened, read and tidied in a thread, then the controller's; a stop pressed meanwhile withdraws everything as soon as it is read;
- the archive's counts brought up to date in a thread, on a copy; nothing asked of the file while they are current;
- the ledger's log folded into the file a little at a time; the positions' records found in one pass; the collector held from any thread.

1.155.57 (the outside audit of 12-30): a stop asked for while the start is under way (P2-04: SIGTERM, at the next deploy) ends it at once, as a
stop; snapshots that do not read are said in the log (P2-09).

Offline. Run: python tests/test_start_beside.py
"""
import asyncio
import contextlib
import dataclasses
import datetime as dt
import functools
import gc
import inspect
import json
import logging
import os
import pathlib
import shutil
import signal
import sqlite3
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as P
import rules as R
import test_preopen as TP
import test_share as TS
import test_start_page as SP


def helpers(name: str, run: str) -> types.SimpleNamespace:
    """What the suite ``name`` defines, without its run: its text up to its own first call, ``run``."""
    source, found, _ = (ROOT / "tests" / f"{name}.py").read_text(encoding="utf-8").partition(f"\n{run}\n")
    assert found, (name, run)
    space: dict = {"__file__": str(ROOT / "tests" / f"{name}.py"), "__name__": name}
    exec(compile(source, name, "exec"), space)
    return types.SimpleNamespace(**space)


CG, SL = helpers("test_calib_gates", "the_index_gate()"), helpers("test_slices", "store_page()")
until = SP.until
logging.disable(logging.CRITICAL)


def in_thread(fn, *args):
    """``fn`` in a thread of its own: what it returned, or raised."""
    out = []

    def run():
        try:
            out.append((fn(*args), None))
        except BaseException as error:
            out.append((None, error))
    thread = threading.Thread(target=run)
    thread.start()
    thread.join(30)
    if out[0][1] is not None:
        raise out[0][1]
    return out[0][0]


@contextlib.contextmanager
def held(path):
    """Another program in the middle of a write on the file: the store's own writer waits."""
    other = sqlite3.connect(path)
    other.execute("BEGIN IMMEDIATE")
    try:
        yield
    finally:
        other.rollback()
        other.close()


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        self.path, self.ledger = str(self.folder / "s.sqlite3"), str(self.folder / "p.sqlite3")

    def store(self, path=None) -> m.Store:
        store = m.Store(path or self.path)
        self.addCleanup(store.close)
        return store


class ReaderTests(Folder):
    @staticmethod
    def everything(s) -> list:
        return [s.items("a:"), s.items(""), s.keys("a:"), list(s.each("a:", "a:003")), s.page("a:", "a:250", 20), s.count("b:"),
                *(s.get(k, "none") for k in ("a:005", "a:007", "a:010", "a:9", "b:1", "c:1", "nothing"))]

    def test_the_records_as_the_store_itself_has_them(self):
        store = self.store()
        store.put_many((f"a:{i:03d}", {"n": i, "text": "写"}) for i in range(300))
        store.put("b:1", "x")
        self.assertTrue(store.flush())
        with held(self.path):  # (nothing of what follows reaches the table)
            store.put("a:005", {"n": "new"})
            store.put("a:9", {"n": "after them all"})
            store.delete_keys(["a:007"])
            store.replace(["a:010"], [("c:1", {"moved": True})])
            reader = store.reader()
            here = self.everything(store)
            self.assertEqual(here[6:], [{"n": "new"}, "none", "none", {"n": "after them all"}, "x", {"moved": True}, "none"])
            self.assertEqual(in_thread(self.everything, reader), here)
            store.put("a:011", {"n": "written while it is open"})
            self.assertEqual(in_thread(reader.get, "a:011"), {"n": "written while it is open"})
            self.assertFalse(in_thread(reader.flush, 0.05), "what waits is not on disk yet: the store's own word on it")
            came = []  # (never between two changes of what waits: under the store's own lock)
            with store.lock:
                thread = threading.Thread(target=lambda: came.append(reader.get("a:011")), daemon=True)
                thread.start()
                thread.join(0.1)
                self.assertEqual(came, [])
            thread.join(30)
            self.assertEqual(came, [{"n": "written while it is open"}])
        self.assertTrue(store.flush())
        self.assertEqual((store.pending, in_thread(self.everything, reader)), ({}, self.everything(store)))  # (on disk now: read there)
        self.assertEqual((reader.wrote, reader.flush(1.0)), ([], True))
        in_thread(reader.close)
        with self.assertRaises(sqlite3.ProgrammingError):
            in_thread(reader.get, "a:005")
        self.assertEqual(store.get("a:005"), {"n": "new"})

    def test_a_log_an_earlier_run_left(self):
        """Killed before its writes were folded into the file (a redeploy): they are in the log beside it."""
        with contextlib.closing(sqlite3.connect(self.path)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE records (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            conn.executemany("INSERT INTO records VALUES (?,?)", ((f"a:{i}", str(i)) for i in range(50)))
            conn.commit()
            killed = str(self.folder / "k.sqlite3")
            for end in ("", "-wal"):
                shutil.copy(self.path + end, killed + end)
        with contextlib.closing(sqlite3.connect(f"file:{killed}?mode=ro&immutable=1", uri=True)) as conn:
            self.assertRaises(sqlite3.OperationalError, conn.execute, "SELECT COUNT(*) FROM records")  # (not even the table in the file itself)
        reader = self.store(killed).reader()
        self.assertEqual(in_thread(reader.items, "a:"), sorted((f"a:{i}", i) for i in range(50)))
        reader.close()

    def test_it_writes_nothing(self):
        store = self.store()
        store.put("a:1", 1)
        store.flush()
        touched, reader = dict(store.touched), store.reader()
        self.addCleanup(reader.close)
        reader.put("a:1", 2)
        reader.put_many([("a:2", {"n": 2}), ("a:3", 3)])
        self.assertEqual(reader.wrote, [("a:1", 2), ("a:2", {"n": 2}), ("a:3", 3)])
        for write in (lambda: reader.delete_keys(["a:1"]), lambda: reader.delete_prefix("a:"), lambda: reader.replace(["a:1"], [("a:4", 4)])):
            self.assertRaises(TypeError, write)
        with self.assertRaises(sqlite3.OperationalError):
            reader.conn.execute("DELETE FROM records")
        self.assertEqual((store.items(""), store.touched, store.pending), ([("a:1", 1)], touched, {}))

    def test_none_where_nothing_is_to_be_read_so(self):
        memory = m.Store(":memory:")
        self.assertIsNone(memory.reader())
        self.store().put("a:1", 1)
        report = m.Store(self.path, persist=False)  # (--calib: its writes stay in its memory)
        self.assertIsNone(report.reader())
        report.close(), memory.close()


class AheadTests(Folder):
    def run_ahead(self, store, ledger, **own) -> m.ReadAhead:
        ahead = m.ReadAhead(store, ledger)
        for name, value in own.items():
            setattr(ahead, name, value)
        self.assertIsNone(ahead.took)
        self.assertTrue(ahead.start().done.wait(30))
        self.assertEqual((ahead.left, ahead.took >= 0), (0, True))
        return ahead

    def built(self) -> None:
        """A database of some 9 MB (more than one piece) and a ledger with an archive."""
        store = self.store()
        store.put_many((f"a:{i:05d}", "x" * 9_000) for i in range(1_100))
        store.flush()
        led, _, moved = TS.build(self.ledger, windows=40)
        self.addCleanup(led.close)
        self.assertTrue(moved)
        for conn in (store.conn, led.conn):
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def test_everything_a_start_reads_once(self):
        self.built()
        read, real, lock = [], os.pread, threading.Lock()

        def pread(fd, n, at):
            data = real(fd, n, at)
            with lock:
                read.append((at, len(data), threading.current_thread() is threading.main_thread()))
            return data
        with mock.patch.object(m.os, "pread", pread):
            ahead = self.run_ahead(self.path, self.ledger)
        got = sorted((at, at + n) for at, n, _ in read if n)
        self.assertEqual((got[0][0], got[-1][1]), (0, os.path.getsize(self.path)))
        self.assertTrue(all(a[1] == b[0] for a, b in zip(got, got[1:])), "every byte, none twice")
        self.assertFalse(any(here for _, _, here in read))
        os.fstat(ahead.fd)  # (kept open: a descriptor of the file closed takes every lock of this process on it along)
        conn = ahead.connect()
        self.addCleanup(conn.close)
        pieces = {what: m.ReadAhead(self.path, self.ledger).split(what, conn) for what in ("file", "pairs", "archive")}
        self.assertEqual(ahead.pieces, sum(map(len, pieces.values())))
        self.assertEqual(len(pieces["file"]), -(-os.path.getsize(self.path) // ahead.PIECE))
        for what, where in (("pairs", "rowid"), ("archive", "slug")):  # each record in one piece, and in one only
            parts, count = pieces[what], conn.execute(f"SELECT COUNT(*) FROM {what}").fetchone()[0]
            self.assertTrue(all(a[1] == b[0] for a, b in zip(parts, parts[1:])))
            self.assertEqual(sum(conn.execute(f"SELECT COUNT(*) FROM {what} WHERE {where} >= ? AND {where} < ?", part).fetchone()[0] for part in parts), count)
            self.assertGreater(len(parts), 20, what)

    def test_files_that_are_not_there(self):
        with mock.patch.object(m, "LOG") as log:
            for store, ledger in ((self.path, self.ledger), (":memory:", ":memory:"), (":memory:", "")):
                ahead = self.run_ahead(store, ledger)
                self.assertEqual((ahead.pieces, ahead.fd), (0, -1))
        self.assertEqual((list(self.folder.iterdir()), log.mock_calls), ([], []), "nothing made of them, nothing said")

    def test_new_and_damaged_files(self):
        """A ledger with no archive yet, an empty one, one that is no database: the store is read all the same, and no thread ends in an error."""
        store = self.store()
        store.put("a:1", 1)
        store.flush()
        ended = []
        with mock.patch.object(threading, "excepthook", ended.append), mock.patch.object(m, "LOG") as log:
            P.Ledger(self.ledger).close()
            self.assertEqual(self.run_ahead(self.path, self.ledger).pieces, 1)
            (text, why), = (call.args for call in log.info.call_args_list)  # (no record in it is nothing to say; no archive ends one thread)
            self.assertIn("启动预读有一路停了", text)
            self.assertIn("no such table: archive", why)
            pathlib.Path(self.ledger).write_bytes(b"not a database " * 1000)
            self.assertEqual(self.run_ahead(self.path, self.ledger).pieces, 1)
        self.assertEqual(ended, [])

    def test_its_connections_are_closed(self):
        self.built()
        closed = []

        class Seen(sqlite3.Connection):
            def close(self):
                closed.append(threading.current_thread().name)
                super().close()
        with mock.patch.object(m.sqlite3, "connect", functools.partial(sqlite3.connect, factory=Seen)):
            ahead = self.run_ahead(self.path, self.ledger)
        self.assertEqual(sorted(closed), sorted(f"read-ahead-{i}" for i in range(ahead.THREADS)), "each thread's own, before the last one is done")

    def test_a_store_past_the_size_is_left_to_the_start(self):
        self.built()
        ahead = self.run_ahead(self.path, self.ledger, STORE_MAX=1_000_000)
        self.assertGreater(ahead.pieces, 40)  # (the ledger's)
        with mock.patch.object(m.os, "pread", side_effect=AssertionError("read")):
            self.assertEqual(self.run_ahead(self.path, "", STORE_MAX=1_000_000).pieces, 0)

    def test_stopped(self):
        self.built()
        ahead = m.ReadAhead(self.path, self.ledger)
        ahead.stop()
        self.assertTrue(ahead.start().done.wait(30))
        self.assertEqual(ahead.pieces, 0)
        ahead, gate, came = m.ReadAhead(self.path, self.ledger), threading.Event(), threading.Event()
        read = ahead.read
        ahead.read = lambda *a: (came.set(), gate.wait(30), read(*a))
        ahead.start()
        self.assertTrue(came.wait(30))
        self.assertFalse(ahead.done.is_set())
        ahead.stop()
        gate.set()
        self.assertTrue(ahead.done.wait(30))
        self.assertLessEqual(ahead.pieces, ahead.THREADS, "no piece begun after the stop")


class BesideTests(unittest.IsolatedAsyncioTestCase):
    async def test_in_a_thread_and_back(self):
        here, errors = threading.get_ident(), []
        asyncio.get_running_loop().set_exception_handler(lambda loop, context: errors.append(context))
        self.assertEqual(await m.beside(lambda a, b: (a + b, threading.get_ident() == here), 1, 2), (3, False))

        def fails():
            raise ValueError("no")
        with self.assertRaisesRegex(ValueError, "^no$"):
            await asyncio.wait_for(m.beside(fails), 10)
        gate = threading.Event()  # the loop's turns meanwhile
        task = asyncio.ensure_future(m.beside(gate.wait, 30))
        for _ in range(50):
            await asyncio.sleep(0)
        self.assertFalse(task.done())
        gate.set()
        self.assertTrue(await task)
        gate.clear()  # nobody waits any more
        for end in (lambda: gate.wait(30), lambda: (gate.wait(30), fails())):
            task = asyncio.ensure_future(m.beside(end))
            await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        gate.set()
        await until(lambda: not [t for t in threading.enumerate() if t.name == "beside"])
        await asyncio.sleep(0)
        gc.collect()
        self.assertEqual(errors, [])


class ThreadTests(unittest.TestCase):
    def test_the_loop_over_before_the_read(self):
        gate, ended = threading.Event(), []

        async def run():
            asyncio.ensure_future(m.beside(gate.wait, 30))
            await asyncio.sleep(0.01)
        with mock.patch.object(threading, "excepthook", ended.append):
            asyncio.run(run())
            left = [t for t in threading.enumerate() if t.name == "beside"]
            self.assertTrue(left and all(t.daemon for t in left), "the process does not wait for it")
            gate.set()
            for t in left:
                t.join(10)
        self.assertEqual(ended, [])

    def test_the_collector_held_from_any_thread(self):
        watch, was = m.GcWatch(), sys.getswitchinterval()
        self.assertTrue(gc.isenabled())

        def many():
            for _ in range(3_000):
                watch.hold(False)
                watch.release()
        sys.setswitchinterval(1e-6)
        try:
            threads = [threading.Thread(target=many) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
        finally:
            sys.setswitchinterval(was)
        self.assertEqual((watch.holders, gc.isenabled()), (0, True))
        watch.hold(), watch.hold(), watch.release()
        self.assertFalse(gc.isenabled(), "one still holds it")
        for change, holders in ((watch.hold, 2), (watch.release, 1), (watch.release, 0)):  # (each waits for the one another thread is in the middle of)
            before = watch.holders
            with watch.lock:
                thread = threading.Thread(target=change)
                thread.start()
                thread.join(0.05)
                self.assertEqual(watch.holders, before)
            thread.join(30)
            self.assertEqual(watch.holders, holders)
        self.assertEqual((watch.holders, watch.held, gc.isenabled()), (0, 3, True))


class FactorTests(Folder, unittest.IsolatedAsyncioTestCase):
    """The bot's own bulk reads: by the same code in a thread, put in place on the event loop."""

    def setUp(self):
        super().setUp()
        self.warned = []
        catch = mock.patch.object(m.LOG, "warning", lambda text, *a: self.warned.append(text % a if a else text))
        catch.start()
        self.addCleanup(catch.stop)

    @contextlib.contextmanager
    def gated(self, cls, name):
        """``cls.name`` as it is, but its first call stands still until the gate opens: (the gate, the threads that called it — True: the loop's)."""
        real, gate, calls = getattr(cls, name), threading.Event(), []

        def call(*a, **kw):
            calls.append(threading.current_thread() is threading.main_thread())
            if len(calls) == 1:
                assert gate.wait(30), "the gate never opened"
            return real(*a, **kw)
        with mock.patch.object(cls, name, staticmethod(call) if isinstance(inspect.getattr_static(cls, name), staticmethod) else call):
            try:
                yield gate, calls
            finally:
                gate.set()

    # --- the trades
    TRADES = [("a", {"v": 2, "status": "filled", "market": "u1", "side": "up", "fair": 0.6, "price": 0.5, "shares": 10.0, "order": 10.0, "opened": 1, "fills": [], "revisions": []}),
              ("b", {"v": 2, "status": "resting", "market": "u1", "side": "down", "fair": 0.6, "price": 0.5, "shares": 0.0, "order": 10.0, "opened": 2, "fills": [], "revisions": [],
                     "live": {"order_id": "77", "hash": "0xAB", "state": "open"}}),
              ("b#2", {"v": 2, "status": "settled", "market": "u2", "side": "down", "fair": 0.6, "price": 0.5, "shares": 10.0, "order": 10.0, "opened": 3, "settled": 9, "pnl": 1.0,
                       "payout": 1.0, "final": True, "fills": [], "revisions": [], "live": {"order_id": "78", "hash": "0xCD", "state": "filled", "synced": 9}}),
              ("old", {"status": "settled", "market": "u3", "side": "up", "fair": 0.6, "price": 0.5, "shares": 10.0, "opened": 3, "settled": 9, "pnl": 1.0, "payout": 1.0, "final": True})]

    def trades(self) -> m.Store:
        store = self.store()
        store.put_many([*((f"sim:{tid}", trade) for tid, trade in self.TRADES), ("sim:odd", "no record"), ("sim:halt", {"day": "x"})])
        store.flush()
        return store

    @staticmethod
    def index_of(bot) -> dict:
        index = bot.sim_kept()
        return {name: getattr(index, name) for name in ("records", "market", "driver", "where", "counting", "seq", "tick", "open", "orders", "by_order", "by_hash", "numbers", "settled")}

    async def test_the_trades(self):
        store = self.trades()
        plain, bot = SL.make_bot(store), SL.make_bot(store)
        expect = self.index_of(plain)
        self.assertEqual((sorted(expect["records"]), expect["open"], expect["by_order"]["77"], expect["records"]["old"]["v"]), (["a", "b", "b#2", "old"], {"a", "b", "b#2"}, ["b"], 2))
        with self.gated(m.TradeIndex, "__init__") as (gate, calls):
            task = asyncio.ensure_future(bot.start_trades())
            await until(lambda: calls)
            self.assertEqual((bot.sim_cache, bot.store is store, task.done()), (None, True, False))
            gate.set()
            await task
            self.assertEqual((calls, bot.store is store), ([False], True))
        with mock.patch.object(m.Store, "items", side_effect=AssertionError("read again")), mock.patch.object(m.TradeIndex, "__init__", side_effect=AssertionError("indexed again")):
            self.assertEqual(self.index_of(bot), expect)
            self.assertEqual(bot.sim_trades().taken, (1, store.touched["sim"]))
        bot.sim_save([("new", {**self.TRADES[0][1], "opened": 5})])  # (kept current from here on, as ever)
        self.assertEqual((len(bot.sim_trades()), bot.sim_built, store.get("sim:new")["opened"]), (5, 1, 5))
        with mock.patch.object(m, "beside", side_effect=AssertionError("in memory already")):
            await bot.start_trades()
        self.assertEqual((bot.sim_built, bot.start_reads["交易记录"] >= 0, self.warned), (1, True, []))

    async def test_the_readers_connection_is_closed(self):
        store, made, real = self.trades(), [], m.Store.reader

        def reader(own):
            made.append(real(own))
            return made[-1]
        with mock.patch.object(m.Store, "reader", reader):
            await SL.make_bot(store).start_trades()
            with mock.patch.object(m.StoreReader, "items", side_effect=ValueError("odd")):
                await SL.make_bot(store).start_trades()
        self.assertEqual((len(made), len(self.warned)), (2, 1))
        for one in made:
            with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
                one.conn.execute("SELECT 1")

    async def test_the_trades_when_something_happens_meanwhile(self):
        # a record written while they are read: not what was read before it
        store, late = self.trades(), {**self.TRADES[0][1], "opened": 6}
        bot = SL.make_bot(store)
        with self.gated(m.TradeIndex, "__init__") as (gate, calls):
            task = asyncio.ensure_future(bot.start_trades())
            await until(lambda: calls)
            store.put("sim:late", late)
            gate.set()
            await task
        self.assertIsNone(bot.sim_cache)
        self.assertEqual((bot.sim_trades()["late"], len(bot.sim_trades())), (late, 5))
        # a stop that reads them for itself: its reading stays, whatever it has changed in it since
        bot = SL.make_bot(store)
        with self.gated(m.TradeIndex, "__init__") as (gate, calls):
            task = asyncio.ensure_future(bot.start_trades())
            await until(lambda: calls)
            mine = bot.sim_trades()["late"]
            mine["cancelling"] = True
            gate.set()
            await task
        self.assertEqual(calls, [False, True])
        self.assertIs(bot.sim_trades()["late"], mine)
        # a read that fails: at the first look then, as before
        bot = SL.make_bot(store)
        with mock.patch.object(m.StoreReader, "items", side_effect=sqlite3.OperationalError("disk I/O error")):
            await bot.start_trades()
        self.assertEqual((bot.sim_cache, bot.start_reads, len(self.warned)), (None, {}, 1))
        self.assertIn("启动时在后台读交易记录没成，改成用到时再读：disk I/O error", self.warned[0])
        self.assertEqual(len(bot.sim_trades()), 5)
        # nothing beside for a database in memory
        bot = SL.make_bot(m.Store(":memory:"))
        with mock.patch.object(m, "beside", side_effect=AssertionError("in a thread")):
            await bot.start_trades()
        self.assertEqual((bot.sim_cache, len(bot.sim_trades())), (None, 0))

    # --- the snapshots' factors
    async def test_the_snapshots_factors(self):
        days = CG.weekdays(dt.date(2026, 6, 1), 90)
        store, now = self.store(), CG.bj(2026, 10, 20, 10, 30)
        store.put_many(CG.clock_store("UNITREEUSDT", 2.0, 11, days).items(""))
        store.put_many(CG.index_rows(3, 1.6, CG.weekdays(dt.date(2026, 9, 1), 30)))
        store.flush()
        plain = CG.bot_at(now, store)
        self.assertFalse(plain.unmeasured)
        self.assertTrue(plain.clocks and plain.vols.calib, "both kinds of factor in the example")
        store.ahead = m.ReadAhead(":memory:")  # (the bot's own process: main)
        bot = CG.bot_at(now, store)
        self.assertEqual((bot.unmeasured, bot.clocks, bot.vols.calib), (True, {}, {}))
        with self.gated(m.Bot, "stock_measures") as (gate, calls):
            task = asyncio.ensure_future(bot.start_snapshots())
            await until(lambda: calls)
            self.assertEqual((bot.clocks, bot.vols.calib, bot.vols.store is store), ({}, {}, True))
            gate.set()
            await task
        self.assertEqual((calls, bot.unmeasured, bot.clocks, bot.vols.calib), ([False], False, plain.clocks, plain.vols.calib))
        self.assertIsInstance(bot.start_reads["校准快照"], float)
        with mock.patch.object(m.Bot, "measure_snapshots", side_effect=AssertionError("once more")):
            await bot.start_snapshots()
        # measured, but not handed over yet: a card priced at that moment goes by nothing of it
        bot, real, came, gate = CG.bot_at(now, store), m.Bot.measure_snapshots, threading.Event(), threading.Event()
        with mock.patch.object(m.Bot, "measure_snapshots", lambda twin: (real(twin), came.set(), gate.wait(30))):
            task = asyncio.ensure_future(bot.start_snapshots())
            await until(came.is_set)
            self.assertEqual((bot.clocks, bot.vols.calib), ({}, {}))
            gate.set()
            await task
        self.assertEqual((bot.clocks, bot.vols.calib), (plain.clocks, plain.vols.calib))
        # a read that fails: on the event loop, before a card is priced by them
        bot = CG.bot_at(now, store)
        with mock.patch.object(m.Store, "reader", side_effect=sqlite3.OperationalError("unable to open database file")):
            await bot.start_snapshots()
        self.assertEqual((bot.unmeasured, bot.clocks, bot.vols.calib, len(self.warned)), (False, plain.clocks, plain.vols.calib, 1))
        # a record that does not read: the estimates alone, and the log says so
        bot = CG.bot_at(now, store)
        self.warned.clear()
        with mock.patch.object(m.StoreReader, "items", side_effect=sqlite3.OperationalError("disk I/O error")):
            await bot.start_snapshots()
        self.assertEqual((bot.unmeasured, bot.clocks, bot.vols.calib), (False, {}, {}))
        self.assertEqual(self.warned, ["校准快照没读成，涨跌卡先只用估算的 σ，下次有收盘结果时再量：disk I/O error"])
        bot.measure_snapshots()  # (the next outcome's)
        self.assertEqual((bot.clocks, bot.vols.calib, len(self.warned)), (plain.clocks, plain.vols.calib, 1))
        # SIGMA_CALIB off: none, and nothing left to the start
        bot = CG.bot_at(now, store, SIGMA_CALIB="off")
        self.assertEqual((bot.unmeasured, bot.clocks, bot.vols.calib), (False, {}, {}))

    # --- the samples
    def samples(self, name="w") -> m.Store:
        store = self.store(str(self.folder / f"{name}.sqlite3"))
        SL.fill(store, old=True)
        store.flush()
        return store

    async def test_the_samples_factors(self):
        plain = SL.make_bot(self.samples("plain"))
        plain.sigma_measure()  # (on the event loop, as it was: the markets that ended while the bot was down settled on the way)
        store = self.samples()
        before = dict(store.items("wsample:"))
        bot = SL.make_bot(store)
        with self.gated(m.Bot, "sigma_moves_of") as (gate, calls):
            task = bot.samples_read()
            self.assertIs(bot.samples_read(), task, "one read, whoever asks")
            await until(lambda: calls)
            self.assertEqual((bot.sigma_moves, dict(store.items("wsample:"))), (None, before), "nothing written by the thread")
            gate.set()
            await task
        self.assertEqual((calls, SL.factors(bot), SL.kept(bot)), ([False], SL.factors(plain), SL.kept(plain)))
        self.assertNotEqual(dict(store.items("wsample:")), before)
        self.assertTrue(store.flush())
        with mock.patch.object(m.Bot, "sigma_measure", side_effect=AssertionError("measured again")):
            for key in plain.sigma_calib_cache:
                self.assertEqual(bot.sigma_calib(key), plain.sigma_calib(key))
        self.assertIs(bot.samples_read(), task)
        self.assertIsNone(SL.make_bot(m.Store(":memory:")).samples_read())
        self.assertIsNone(SL.make_bot(store, SIGMA_CALIB="off").samples_read())
        self.assertIsNone(plain.samples_read())

    async def test_the_samples_when_something_happens_meanwhile(self):
        def another(bot):
            slug, sample = next((k, v) for k, v in bot.store.items("wsample:u") if v.get("left") == 840)
            bot.store.put(slug, {**sample, "move": sample["move"] * 3})

        # a sample written while they are read: read once more, in the thread again, that one counted (the loops run by then: a look at a card
        # would measure them all on the event loop)
        plain = SL.make_bot(self.samples("plain"))
        another(plain)
        plain.sigma_measure()
        bot = SL.make_bot(self.samples())
        with self.gated(m.Bot, "sigma_moves_of") as (gate, calls):
            task = bot.samples_read()
            await until(lambda: calls)
            another(bot)
            gate.set()
            await task
        self.assertEqual((calls, SL.factors(bot), SL.kept(bot)), ([False, False], SL.factors(plain), SL.kept(plain)))
        # ...one written each time: three reads in all, then measured at the first look
        bot, reads = SL.make_bot(self.samples("e")), []
        real = bot.read_beside

        async def busy(what, read):
            reads.append(what)
            another(bot)
            return await real(what, read)
        bot.read_beside = busy
        await bot.samples_read()
        self.assertEqual((reads, bot.sigma_moves, bot.samples_due()), (["校准样本"] * 3, None, False))
        bot.sigma_calib("BTC-15M")
        self.assertTrue(bot.sigma_moves)
        # measured by somebody meanwhile: that stands
        bot = SL.make_bot(self.samples("m"))
        with self.gated(m.Bot, "sigma_moves_of") as (gate, calls):
            task = bot.samples_read()
            await until(lambda: calls)
            bot.sigma_measure()
            mine = bot.sigma_moves
            gate.set()
            await task
        self.assertTrue(mine is bot.sigma_moves and mine)
        # ...and where that one had nothing to settle, so wrote no sample
        store = self.store(str(self.folder / "n.sqlite3"))
        SL.fill(store, ends=False)
        store.flush()
        bot, written = SL.make_bot(store), store.touched["wsample"]
        with self.gated(m.Bot, "sigma_moves_of") as (gate, calls):
            task = bot.samples_read()
            await until(lambda: calls)
            bot.sigma_measure()
            mine = bot.sigma_moves
            gate.set()
            await task
        self.assertEqual((store.touched["wsample"], mine is bot.sigma_moves, bool(mine)), (written, True, True))
        # a read that fails
        bot = SL.make_bot(self.samples("f"))
        with mock.patch.object(m.Bot, "sigma_moves_of", side_effect=[ValueError("odd")]):
            await bot.samples_read()
        self.assertEqual((bot.sigma_moves, bot.samples_due()), (None, False))
        self.assertEqual(self.warned, ["启动时在后台读校准样本没成，改成用到时再读：odd"])
        with mock.patch.object(m.Bot, "sigma_measure", autospec=True, side_effect=m.Bot.sigma_measure) as measured:
            bot.sigma_calib("BTC-15M")
        self.assertEqual(measured.call_count, 1)


class LedgerTests(Folder):
    """The pre-open ledger read in a thread, for the controller a start is about to make."""

    def built(self, path=None) -> str:
        """A ledger with an archive, records that are history by two days on, some with fills, some resting."""
        led, _, moved = TS.build(path or self.ledger, windows=30)
        self.assertTrue(moved)
        led.close()
        return led.path

    @staticmethod
    def state(led) -> dict:
        kept = {name: value for name, value in vars(led).items() if name not in {"conn", "path"}}
        return {**kept, "order": list(led.rows), "working": list(led.working), "rows on file": led.conn.execute("SELECT slug, body FROM pairs ORDER BY slug").fetchall(),
                "archive": led.conn.execute("SELECT slug, body FROM archive ORDER BY slug").fetchall()}

    def test_read_and_tidied_as_on_the_event_loop(self):
        later = TS.NOW + 2 * TS.DAY  # (yesterday's finished quotes are history by then)
        other = str(self.folder / "o.sqlite3")
        shutil.copy(self.built(), other)
        here = P.Ledger(other)
        self.addCleanup(here.close)
        moved = here.archive_old(later)
        with mock.patch.object(P, "LOG") as log:
            led = in_thread(P.opened_ledger, self.ledger, later)
        self.addCleanup(led.close)
        self.assertGreater(moved, 100)
        self.assertEqual(self.state(led), self.state(here))
        self.assertEqual([call.args for call in log.info.call_args_list], [(P.MOVED_WORD, moved, len(led.rows))])
        # and from here on the event loop's, as any
        row = TS.pair(0, later + 300_000, 0, "open", "active", False)
        led.save(row)
        self.assertEqual((led.rows[row["slug"]], led.pending()[-1], led.conn.execute("SELECT COUNT(*) FROM pairs WHERE slug = ?", (row["slug"],)).fetchone()), (row, row, (1,)))

    def test_the_controller_takes_it(self):
        self.built()
        ctl, _, clock = TP.controller(PREOPEN_DB=self.ledger)
        owner = ctl.owner
        ctl.ledger.close()
        opened = owner.preopen_opened = in_thread(P.opened_ledger, self.ledger, clock.ms)
        with mock.patch.object(P.Ledger, "archive_old", side_effect=AssertionError("a second pass over it")):
            ctl = P.Controller(owner)
        self.assertIs(ctl.ledger, opened)
        self.assertEqual((owner.preopen_opened, ctl.archived_ms, ctl.error), (None, clock.ms, ""))
        ctl.ledger.close()
        # another file's than the settings name by now: closed, its own opened
        opened = owner.preopen_opened = in_thread(P.opened_ledger, str(self.folder / "o.sqlite3"), clock.ms)
        ctl = P.Controller(owner)
        self.addCleanup(ctl.ledger.close)
        self.assertEqual((ctl.ledger.path, owner.preopen_opened, ctl.archived_ms), (self.ledger, None, clock.ms))
        self.assertGreater(len(ctl.ledger.rows), 100)
        with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
            opened.conn.execute("SELECT 1")
        # none made to take it (switched off meanwhile, a start that failed): closed too
        opened = owner.preopen_opened = in_thread(P.opened_ledger, self.ledger, clock.ms)
        L.LiveBot.preopen_unopened(owner)
        self.assertEqual((owner.preopen_opened, owner.preopen_opening), (None, False))
        with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
            opened.conn.execute("SELECT 1")
        L.LiveBot.preopen_unopened(owner)  # (nothing left: nothing done)

    def test_a_pass_that_fails_in_the_thread_is_the_controllers(self):
        self.built()
        ctl, _, clock = TP.controller(PREOPEN_DB=self.ledger)
        owner, real, calls = ctl.owner, P.Ledger.archive_old, []
        ctl.ledger.close()

        def archive_old(led, now):
            calls.append(threading.current_thread() is threading.main_thread())
            if len(calls) == 1:
                raise sqlite3.OperationalError("disk I/O error")
            return real(led, now)
        with mock.patch.object(P.Ledger, "archive_old", archive_old), mock.patch.object(P, "LOG") as log:
            owner.preopen_opened = in_thread(P.opened_ledger, self.ledger, clock.ms)
            self.assertEqual((owner.preopen_opened.archived_at, len(log.warning.call_args_list)), (0, 1))
            ctl = P.Controller(owner)
        self.addCleanup(ctl.ledger.close)
        self.assertEqual((calls, ctl.archived_ms, ctl.ledger.archived_at), ([False, True], clock.ms, clock.ms))

    def test_the_log_is_folded_in_a_little_at_a_time(self):
        led = P.Ledger(self.ledger)
        self.addCleanup(led.close)
        with self.assertRaisesRegex(sqlite3.ProgrammingError, "thread"):  # (the event loop's alone, as ever: only one read for it beside is handed over)
            in_thread(led.conn.execute, "SELECT 1")
        most = 0
        for i in range(400):
            led.save(TS.pair(0, TS.NOW + i * 300_000, 0, "open", "active", False))
            most = max(most, os.path.getsize(self.ledger + "-wal"))
        self.assertGreater(most, 100 * 4096, "it was folded in more than once")
        self.assertLess(most, 130 * 4096, "a thousand pages wait for one save, at SQLite's own limit")
        with contextlib.closing(sqlite3.connect(self.ledger)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM pairs").fetchone()[0], 400)

    def test_a_record_that_comes_back_from_the_archive(self):
        """Moved by a pass, then saved again by a task that still had it: in both tables, counted as the working record it is — the archive's
        counts, which are asked of the file no more while they are current, are made again."""
        led, saved, _ = TS.build(self.ledger, windows=30)
        self.addCleanup(led.close)
        gone = sorted(led.moved[-1])
        self.assertEqual((len(gone), led.archived_at, set(gone) & led.rows.keys()), (led.archived_count, TS.NOW, set()))
        counted = P.Ledger.rewrites
        led.save(TS.pair(0, TS.NOW + 300_000, 0, "open", "active", False))
        self.assertEqual(P.Ledger.rewrites, counted, "a new record")
        led.save(next(row for row in saved if row["slug"] == gone[0]))
        self.assertEqual(P.Ledger.rewrites, counted + 1)
        led.save(led.rows[gone[0]])
        self.assertEqual(P.Ledger.rewrites, counted + 1, "there already")
        for _ in range(3):  # (three passes later nobody holds it any more: a key made anew by hand, say, is not looked for among them all)
            led.archive_old(TS.NOW)
        led.save(next(row for row in saved if row["slug"] == gone[1]))
        self.assertEqual((len(led.moved), P.Ledger.rewrites - counted <= 2), (3, True))


CARDS = {"PREOPEN_MARKETS": "btc,skhynix,unitree", "PREOPEN_SHARES": "50", "PREOPEN_AHEAD_MINUTES": "60", "PREOPEN_OPEN_QUIET_MINUTES": "0", "LIVE_MAX_OPEN_USD": "7000"}


class RunTests(Folder, unittest.IsolatedAsyncioTestCase):
    """LiveBot.run on its fakes, the pre-open ledger a real file with two windows an earlier run left resting."""

    def setUp(self):
        super().setUp()
        self.addCleanup(L.orders_shut, "")

    async def resting(self):
        windows = [TP.market(at=TP.NOW + minutes * 60_000, mid=mid) for minutes, mid in ((30, 123), (45, 124))]
        first, api, _ = TP.controller(windows, PREOPEN_DB=self.ledger)
        for window in windows:
            await first.place_pair(P.candidate(window, TP.NOW, first.owner.config, first.settings))
        await TP.PreopenTests.finish(self, first)
        self.assertEqual((len(api.sent), len(self.open(api))), (4, 4))
        api.sent.clear()
        return api

    @staticmethod
    def open(api) -> list:
        return [r["id"] for r in api.rows.values() if r["status"] == "OPEN"]

    @contextlib.asynccontextmanager
    async def running(self, api, held=True, store=None, by=None, **env):
        """A start whose read of the ledger stands still until the gate opens: (bot, port, the gate, its task, the threads that read a ledger).
        ``store``: the bot's own database, on file (else one in memory). ``by``: what runs it (the program's run_out), its own run else."""
        port, t0 = SP.free(), time.monotonic()
        bot = SP.live_bot(port, **{"PREOPEN_15M": "on", "PREOPEN_DB": self.ledger, **CARDS, **env})
        if store is not None:
            store.ahead, bot.store = bot.store.ahead, store
        bot.market.now_ms = lambda: TP.NOW + int((time.monotonic() - t0) * 1000)
        init, read, gate, came, opened = P.Controller.__init__, P.opened_ledger, threading.Event(), threading.Event(), []

        def made(ctl, owner):
            init(ctl, owner)
            ctl.api = ctl.cancel_api = api
            api.ctl = ctl

        def slow(path, now):
            opened.append(threading.current_thread() is threading.main_thread())
            came.set()
            assert gate.wait(30), "the gate never opened"
            return read(path, now)
        if not held:
            gate.set()
        with mock.patch.object(P.Controller, "__init__", made), mock.patch.object(P, "opened_ledger", slow):
            task = asyncio.ensure_future(by(bot) if by else bot.run())
            try:
                await until(lambda: (bot.web is not None and (came.is_set() or not held)) or task.done(), 20)
                yield types.SimpleNamespace(bot=bot, port=port, gate=gate, task=task, opened=opened)
            finally:
                gate.set()
                bot.stopping.set()
                await asyncio.wait({task}, timeout=30)
                self.assertTrue(task.done())
        self.assertEqual((bot.preopen_opened, bot.preopen_opening), (None, False))
        if not task.cancelled():
            self.assertEqual(task.result(), 0)

    async def press(self, run, action, **data) -> tuple[bool, str]:
        _, _, body = await SP.ask(run.port, "/control", "POST", {"key": SP.KEY, "action": action, **data})
        said = json.loads(body)
        return said["ok"], said["message"]

    async def test_read_beside_the_loop_and_taken(self):
        api = await self.resting()
        async with self.running(api) as run:
            began = time.monotonic()
            for _ in range(20):  # the loop's own meanwhile: a page answered, nothing of the mode begun
                self.assertEqual((await SP.ask(run.port, "/control"))[0], 200)
            self.assertLess(time.monotonic() - began, 5)
            self.assertEqual((run.bot.preopen, run.bot.preopen_opening, run.bot.start_read.is_set(), run.opened), (None, True, False, [False]))
            with mock.patch.object(P.Ledger, "__init__", autospec=True, side_effect=P.Ledger.__init__) as opened:
                run.gate.set()
                await until(lambda: not run.bot.starting, 20)
            self.assertEqual(opened.call_count, 1, "opened once: the controller's is the one read in the thread")
            ctl = run.bot.preopen
            self.assertEqual((len(ctl.ledger.rows), ctl.manual_pause, len(self.open(api)), api.sent, api.removed), (2, False, 4, [], []))
            self.assertEqual((run.bot.preopen_opened, run.bot.preopen_opening), (None, False))
            reads = run.bot.store.get(m.Bot.START_LOG)[-1]["reads"]
            self.assertEqual(list(reads), ["预挂记录"])  # (this bot's own database is in memory: nothing else to read beside)
            self.assertIn(f"，后台读旧记录：预挂记录 {reads['预挂记录']:g} 秒", run.bot.start_line())

    async def test_a_stop_while_it_is_read(self):
        """The control page's stop, the ledger not read within the seconds it waits: said, and everything withdrawn as soon as it is."""
        api = await self.resting()
        with mock.patch.object(m.WebServer, "START_STOP_WAIT_S", 0.05):
            async with self.running(api) as run:
                ok, said = await self.press(run, "stop")
                self.assertIn("机器人刚重启，预挂的记录还在读：已记下暂停，读完就把挂着的预挂单撤掉，不挂新的", said)
                self.assertEqual((ok, len(self.open(api)), run.bot.preopen_owed, run.bot.store.get("preopen:paused")), (True, 4, {"paused": True}, {"paused": True}))
                run.gate.set()
                await until(lambda: not self.open(api), 20)
                await until(lambda: not run.bot.starting, 20)
                ctl = run.bot.preopen
                self.assertEqual((ctl.manual_pause, ctl.ledger.pause(), api.sent, run.bot.preopen_owed), (True, True, [], {}))
                self.assertIsNone(run.bot.store.get("preopen:paused"), "the ledger has it")
        # kept through the next start
        with contextlib.closing(P.Ledger(self.ledger)) as led:
            self.assertTrue(led.pause())

    async def test_a_stop_that_waits_for_it(self):
        """...read within them: the stop itself withdraws, and says how many."""
        api = await self.resting()
        async with self.running(api) as run:
            pressed = asyncio.ensure_future(self.press(run, "stop"))
            await asyncio.sleep(0.1)
            self.assertFalse(pressed.done())
            run.gate.set()
            ok, said = await asyncio.wait_for(pressed, 20)
            self.assertTrue(ok, said)
            self.assertNotIn("还在读", said)
            self.assertIn("已请求撤销预挂单", said)
            self.assertEqual((self.open(api), api.sent, run.bot.preopen.manual_pause), ([], [], True))

    async def test_a_pause_and_a_withdrawal_while_it_is_read(self):
        for action, data, own in (("pause", {}, False), ("cancel", {"id": "all"}, True), ("cancel", {"id": "account"}, True)):
            with self.subTest(action=action, **data):
                pathlib.Path(self.ledger).unlink(missing_ok=True)
                api = await self.resting()
                with mock.patch.object(m.WebServer, "START_STOP_WAIT_S", 0.05):
                    async with self.running(api) as run:
                        _, said = await self.press(run, action, **data)
                        self.assertEqual("预挂的记录还在读：已记下暂停" in said, own, said)
                        run.gate.set()
                        await until(lambda: not self.open(api), 20)
                        self.assertEqual((run.bot.preopen.manual_pause, api.sent), (own, []))

    async def test_a_word_given_meanwhile_outlives_the_process(self):
        """The process gone before the ledger was read (killed, out of memory, a deploy on its heels), 已记下暂停 answered: the next one finds the word
        in the bot's own database — it quoted on; what rests comes off, nothing new is sent, and the word goes once the ledger has it."""
        store = self.store()
        for turn, (action, data) in enumerate((("stop", {}), ("cancel", {"id": "all"}))):
            with self.subTest(action=action):
                pathlib.Path(self.ledger).unlink(missing_ok=True)
                api = await self.resting()
                with mock.patch.object(m.WebServer, "START_STOP_WAIT_S", 0.05):
                    async with self.running(api, store=store) as run:
                        _, said = await self.press(run, action, **data)
                        self.assertIn("预挂的记录还在读：已记下暂停", said)
                        self.assertNotIn("⚠️", said.partition("预挂的记录还在读")[2])
                        with contextlib.closing(sqlite3.connect(self.path)) as conn:  # (on the disk by the time it is answered)
                            self.assertEqual(json.loads(conn.execute("SELECT v FROM records WHERE k='preopen:paused'").fetchone()[0]), {"paused": True})
                        run.task.cancel()
                        await asyncio.wait({run.task}, timeout=20)
                        self.assertEqual((run.bot.preopen, len(self.open(api))), (None, 4))
                        self.assertTrue(run.bot.start_made.is_set() and run.bot.start_read.is_set(), "who waits for either goes on: the run is over")
                with contextlib.closing(P.Ledger(self.ledger)) as led:
                    self.assertFalse(led.pause(), "nothing of it in the ledger")
                store.delete_keys(["live:paused", "sim:paused"])  # (LIVE itself is on again: the word is the pre-open mode's own)
                async with self.running(api, held=False, store=store, LIVE="on") as run:
                    await until(lambda: not run.bot.starting, 20)
                    await until(lambda: not self.open(api), 20)
                    self.assertEqual((run.bot.preopen.manual_pause, run.bot.preopen.ledger.pause(), api.sent, store.get("preopen:paused")), (True, True, [], None))
                    self.assertEqual(await run.bot.cmd_preopen(types.SimpleNamespace(args=["resume"])) != "", True)
                    self.assertEqual((run.bot.preopen.manual_pause, store.get("preopen:paused")), (False, None))

    async def test_a_resume_given_meanwhile_undoes_no_later_pause(self):
        """A resume while the ledger is read, a pause once the mode runs — in the ledger's file, the bot's own database held by another program just then —
        and the process killed: the next one is paused. (The resume was kept in that database, its deletion never on the disk: it won.)"""
        api, store = await self.resting(), self.store()
        say = lambda run, word: run.bot.cmd_preopen(types.SimpleNamespace(args=[word]))
        async with self.running(api, store=store, LIVE="on") as run:
            self.assertTrue((await say(run, "resume")).startswith("机器人刚重启，预挂的记录还在读：已记下恢复，读完就照常挂单"))
            store.flush()
            with held(self.path):
                run.gate.set()
                await until(lambda: run.bot.preopen is not None, 20)
                self.assertFalse(run.bot.preopen.manual_pause)
                await say(run, "pause")
                await until(lambda: not self.open(api), 20)
                for path in (self.path, self.ledger):  # (what is on the disk is all the next one has)
                    for end in ("", "-wal"):
                        with contextlib.suppress(FileNotFoundError):
                            shutil.copy(path + end, path + ".left" + end)
        api.sent.clear()
        self.ledger += ".left"
        async with self.running(api, held=False, store=self.store(self.path + ".left"), LIVE="on") as run:
            await until(lambda: not run.bot.starting, 20)
            self.assertEqual((run.bot.preopen.manual_pause, run.bot.preopen.ledger.pause(), api.sent), (True, True, []))

    async def test_a_pause_meanwhile_with_the_bots_database_held(self):
        """Another program in the middle of a write on the bot's own database, a pause to be kept there given while the ledger is read: the start goes on
        without it (the rule taker's waited for whatever the store had queued: the event loop stood still for ten seconds)."""
        api, store = await self.resting(), self.store()
        async with self.running(api, store=store, LIVE="on") as run:
            with held(self.path):
                run.bot.preopen_pause_now(None, True)
                began = time.monotonic()
                run.gate.set()
                await until(lambda: not run.bot.starting, 20)
                self.assertLess(time.monotonic() - began, 6)
                self.assertTrue(run.bot.preopen.manual_pause and run.bot.preopen.ledger.pause())
                await until(lambda: not self.open(api), 20)
                self.assertEqual(api.sent, [])

    async def test_a_second_start_of_the_mode_meanwhile(self):
        """Asked for while the file is read (Telegram refusing the token): it waits for that read — it read the file itself, on the event loop, and
        two connections wrote it."""
        api = await self.resting()
        async with self.running(api) as run:
            with mock.patch.object(P.Ledger, "__init__", autospec=True, side_effect=P.Ledger.__init__) as opened:
                second = asyncio.ensure_future(run.bot.preopen_apply())
                await asyncio.sleep(0.1)
                self.assertEqual((second.done(), opened.call_count, run.bot.preopen), (False, 0, None))
                run.gate.set()
                await asyncio.wait_for(second, 20)
                await until(lambda: not run.bot.starting, 20)
            self.assertEqual((opened.call_count, run.opened, run.bot.preopen_start_tries), (1, [False], 0))
            self.assertEqual((len(run.bot.preopen.ledger.rows), len(self.open(api)), api.sent), (2, 4, []))

    def rule_order(self, asked: list, next_ms: int, **order):
        """(The bot's database with an order the rule taker of the last process left on the book, the removals taken down in ``asked``)."""
        store = self.store()
        order = {"id": "R1", "hash": "0x" + "1" * 64, "state": "open", "shares": 100.0, "filled": 0.0, "price": 0.4, "cost": 40.0, "at": TP.NOW - 5_000,
                 "next_ms": next_ms, "expires": TP.NOW // 1000 + 600, "side": "up", "phase": "early", **order}
        store.put(R.PREFIX + R.rid("btc-updown-15m-1", "on"), {"slug": "btc-updown-15m-1", "mode": "on", "name": "BTC", "start_ms": TP.NOW + 300_000, "orders": [order]})
        store.flush()

        async def remove(taker, ids, predict=False):
            asked.append(list(ids))
            return {"removed": list(ids), "noop": []}
        return store, remove

    async def test_a_stop_before_the_rule_taker_is_there(self):
        """The ledger's read longer than a stop waits: the rule taker's order of before the restart is not withdrawn yet, and the answer says so (it was
        "没有真实挂单可撤。" alone) — its first look withdraws it once the start is through. With none out, or one that is over, not a word of it."""
        for state, named in (("open", True), ("final", False)):
            asked = []
            api, (store, remove) = await self.resting(), self.rule_order(asked, TP.NOW, state=state)
            with mock.patch.object(R.RuleTaker, "remove_ids", remove), mock.patch.object(m.WebServer, "START_STOP_WAIT_S", 0.05):
                async with self.running(api, store=store) as run:
                    ok, said = await self.press(run, "stop")
                    self.assertTrue(ok, said)
                    self.assertEqual("规则吃单：机器人刚重启，上次留下的单还没去撤；启动完它马上撤。" in said, named, said)
                    self.assertEqual(("原策略没有真实挂单可撤。" in said, "规则吃单" in said, asked), (named, named, []), said)
                    run.gate.set()
                    await until(lambda: not run.bot.starting, 20)
                    if named:
                        await until(lambda: asked == [["R1"]], 20)
                    # (the taker there: its own words again)
                    self.assertNotIn("机器人刚重启", (await self.press(run, "stop"))[1])
            self.tearDown()
            self.setUp()
        # its records cannot be read at that moment: the stop of the others goes on all the same, and says so
        api, (store, remove) = await self.resting(), self.rule_order(asked, TP.NOW)
        with mock.patch.object(R.RuleTaker, "remove_ids", remove), mock.patch.object(m.WebServer, "START_STOP_WAIT_S", 0.05):
            async with self.running(api, store=store) as run:
                with mock.patch.object(R, "records", mock.Mock(side_effect=sqlite3.OperationalError("disk I/O error"))):
                    ok, said = await self.press(run, "stop")
                self.assertIn("原策略没有真实挂单可撤。", said)
                self.assertIn("规则吃单：挂着的单没撤成（disk I/O error），启动完它会再撤。", said)
                run.gate.set()
                await until(lambda: not run.bot.starting, 20)

    async def test_a_stop_while_the_factors_are_measured(self):
        """The mode there, the snapshots' factors not yet: a stop has all it needs to withdraw, and goes ahead (it waited its ten seconds out). The
        rule taker's order the last process left as well: begun after them, the taker had no part in the stop, nor its answer a word of that order."""
        measured, asked = asyncio.Event(), []
        api, (store, remove) = await self.resting(), self.rule_order(asked, TP.NOW + 600_000)

        async def slow(bot):
            await measured.wait()
        with mock.patch.object(m.Bot, "start_snapshots", slow), mock.patch.object(R.RuleTaker, "remove_ids", remove):
            async with self.running(api, held=False, store=store) as run:
                await until(lambda: run.bot.preopen is not None, 20)
                await until(run.bot.start_made.is_set)
                self.assertFalse(run.bot.start_read.is_set())
                began = time.monotonic()
                ok, said = await self.press(run, "stop")
                self.assertTrue(ok, said)
                self.assertLess(time.monotonic() - began, 5)
                self.assertEqual((self.open(api), api.sent, run.bot.start_read.is_set()), ([], [], False))
                self.assertIn("规则吃单：1 张挂着的单已请求撤回，Predict 确认 1 张。", said)
                self.assertEqual(asked, [["R1"]])
                measured.set()
                await until(lambda: not run.bot.starting, 20)

    async def test_live_pause_names_the_mode_while_it_is_read(self):
        api = await self.resting()
        reading, there = "开盘前双边预挂的记录还在读，读完就撤掉挂着的单（恢复后重新报价）", "开盘前双边预挂撤掉挂着的单（恢复后重新报价）"
        async with self.running(api) as run:
            said = await run.bot.live_action("pause", [], run.bot.market.now_ms())
            self.assertTrue(reading in said and there not in said, said)
            run.gate.set()
            await until(lambda: not self.open(api), 20)
            await until(lambda: not run.bot.starting, 20)
            said = await run.bot.live_action("pause", [], run.bot.market.now_ms())
            self.assertTrue(there in said and reading not in said, said)

    async def test_a_run_cut_short_while_it_is_read(self):
        """It ends at once, whatever the thread is waiting for, and closes its pages; nothing sent or withdrawn, no error from the thread after."""
        api, ended = await self.resting(), []
        with mock.patch.object(threading, "excepthook", ended.append):
            async with self.running(api) as run:
                began = time.monotonic()
                run.task.cancel()
                await asyncio.wait({run.task}, timeout=20)
                self.assertTrue(run.task.cancelled())
                self.assertLess(time.monotonic() - began, 5)
                self.assertEqual((run.bot.preopen, (await SP.ask(run.port, "/control"))[0]), (None, 0))
                run.gate.set()
                await until(lambda: not [t for t in threading.enumerate() if t.name == "beside"], 20)
                await asyncio.sleep(0)
        self.assertEqual((ended, len(self.open(api)), api.sent, api.removed), ([], 4, [], []))

    async def test_a_deploy_while_it_starts(self):
        """SIGTERM, as Railway sends it once at a deploy: the run is over in a moment with exit 0, its pages closed, what rests left on the book for
        the next process — while the ledger is read, while the account is signed in to with the pre-open mode at work already, and in the loops
        (the ordinary stop). It was heard in the loops alone: a container's first process ignores one it has no handler for."""
        prepare = L.LiveBot.live_prepare
        for where in ("reading", "signing in", "running"):
            api, said, came = await self.resting(), [], []

            async def slow(bot, *a, **kw):
                came.append(bot.starting)
                try:
                    await (asyncio.Event().wait() if where == "signing in" else asyncio.sleep(0))
                except asyncio.CancelledError:
                    came.append(bot.stopping.is_set())
                    raise
                return await prepare(bot, *a, **kw)
            with mock.patch.object(m.LOG, "info", lambda text, *a: said.append(text % a if a else text)), mock.patch.object(L.LiveBot, "live_prepare", slow):
                async with self.running(api, held=where == "reading", by=lambda bot: m.run_out(bot, None)) as run:
                    bot = run.bot
                    if where == "signing in":
                        await until(lambda: came, 20)
                        ctl = bot.preopen
                        self.assertTrue(ctl.alive)
                    elif where == "running":
                        await until(lambda: not bot.starting, 20)
                    self.assertFalse(run.task.done())
                    began, sent = time.monotonic(), len(api.sent)
                    os.kill(os.getpid(), signal.SIGTERM)
                    await asyncio.wait({run.task}, timeout=20)
                    self.assertEqual((run.task.done() and run.task.result(), bot.stopping.is_set()), (0, True), where)
                    self.assertLess(time.monotonic() - began, 8, where)
                    self.assertEqual(((await SP.ask(run.port, "/health", page=False))[0], len(self.open(api)), len(api.sent), api.removed), (0, 4 + sent, sent, []), where)
                    if where == "signing in":
                        self.assertFalse(ctl.alive)
                        self.assertEqual(came[1:], [True], "the bot is stopping before anything of the start is undone: nothing new goes out meanwhile")
                    row = bot.store.get(m.Bot.START_LOG)[-1]
                    self.assertEqual((row["code"], row["end"] > 0), (0, True), where)
                    self.assertEqual([x.split(" (")[0] for x in said if x.startswith("Stopped safely")],
                                     ["Stopped safely" if where == "running" else "Stopped safely while starting"], where)
            await until(lambda: not [t for t in threading.enumerate() if t.name == "beside"], 20)
            for file in self.folder.glob("p.sqlite3*"):
                file.unlink()

    async def test_a_run_cancelled_by_nobodys_signal(self):
        """...is no stop: as before."""
        api = await self.resting()
        async with self.running(api, by=lambda bot: m.run_out(bot, None)) as run:
            run.task.cancel()
            await asyncio.wait({run.task}, timeout=20)
            self.assertTrue(run.task.cancelled())
            self.assertIsNone(run.bot.store.get(m.Bot.START_LOG)[-1].get("end"))
        await until(lambda: not [t for t in threading.enumerate() if t.name == "beside"], 20)

    async def test_one_no_controller_took(self):
        """A start that failed after the read: closed, the next try opens its own."""
        api = await self.resting()
        async with self.running(api) as run:
            with mock.patch.object(P.Controller, "__init__", side_effect=RuntimeError("no")):
                run.gate.set()
                await until(lambda: not run.bot.starting, 20)
            self.assertEqual((run.bot.preopen, run.bot.preopen_opened, run.bot.preopen_opening, run.bot.preopen_start_tries), (None, None, False, 1))
            await run.bot.preopen_apply()
            await until(lambda: run.bot.preopen is not None)
            self.assertEqual((len(run.bot.preopen.ledger.rows), len(self.open(api)), api.sent), (2, 4, []))

    async def test_settings_saved_on_the_control_page(self):
        """1.155.55: each starts the mode's controller afresh, on the records as they are: the file is read once, by the start; the orders
        rest on, and the process's end closes it."""
        api = await self.resting()
        async with self.running(api, held=False) as run:
            await until(lambda: not run.bot.starting, 20)
            first = run.bot.preopen
            rows = {slug: id(row) for slug, row in first.ledger.rows.items()}
            with mock.patch.object(P.Ledger, "__init__", side_effect=AssertionError("the file read again")):
                for seconds in ("15", "18"):
                    last = run.bot.preopen
                    ok, said = await self.press(run, "set", values={"PREOPEN_CANCEL_SECONDS": seconds})
                    self.assertTrue(ok, said)
                    await until(lambda: run.bot.preopen not in (None, last), 20)
            ctl = run.bot.preopen
            self.assertEqual((ctl.settings.cancel_seconds, ctl.ledger is first.ledger, {slug: id(row) for slug, row in ctl.ledger.rows.items()}), (18, True, rows))
            self.assertEqual((len(self.open(api)), api.sent, api.removed), (4, [], []))
        with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
            first.ledger.conn.execute("SELECT 1")

    async def test_a_file_that_does_not_open(self):
        """Damaged: the read in the thread fails, the mode's own start says so and tries again, as ever; the bot runs."""
        pathlib.Path(self.ledger).write_bytes(b"not a database " * 1000)
        async with self.running(None, held=False) as run:
            await until(lambda: not run.bot.starting, 20)
            self.assertEqual((run.bot.preopen, run.bot.preopen_start_tries, run.opened), (None, 1, [False]))
            self.assertIn("file is not a database", run.bot.preopen_start_why)
            _, said = await self.press(run, "stop")
            self.assertIn("开盘前预挂现在没在跑（还没启动成功）：已记下暂停，启动后先不挂单", said)

    async def test_nothing_read_where_there_is_nothing_to_read(self):
        for env in ({"PREOPEN_15M": "off"}, {"PREOPEN_DB": ":memory:"}):
            with self.subTest(**env):
                async with self.running(types.SimpleNamespace(), held=False, **env) as run:
                    await until(lambda: not run.bot.starting, 20)
                    self.assertEqual((run.opened, run.bot.start_reads, os.path.exists(self.ledger)), ([], {}, False))


class OrderTests(Folder, unittest.IsolatedAsyncioTestCase):
    """By when a start has read what: a whole run on a database on file, as main leaves it to the bot."""

    def setUp(self):
        super().setUp()
        self.addCleanup(L.orders_shut, "")
        self.addCleanup(m.GC_WATCH.stop)
        self.filled = self.store()
        self.filled.put_many((f"sim:{tid}", trade) for tid, trade in FactorTests.TRADES)
        SL.fill(self.filled)
        self.filled.flush()
        self.filled.ahead = m.ReadAhead(":memory:")
        self.config = m.Config.from_env({**SP.ENV, **SP.QUIET, "WEB_PORT": str(SP.free())})

    @staticmethod
    def read(bot) -> dict:
        return {"trades": bot.sim_cache is not None, "snapshots": not bot.unmeasured, "samples": bot.sigma_moves is not None}

    async def test_before_the_account_is_signed_in_to(self):
        bot, seen = SP.S.bot_of(self.config, self.filled, chat=SP.Chat()), {}
        bot.market = SP.Market(self.config)
        self.assertEqual(self.read(bot), {"trades": False, "snapshots": False, "samples": False})
        real, came, gate = m.Bot.sigma_moves_of, threading.Event(), threading.Event()

        def slow(*a, **kw):
            came.set()
            gate.wait(30)
            return real(*a, **kw)

        async def loops():
            seen.update(self.read(bot), pages=bot.start_read.is_set(), begun=bot.sample_task is not None)
            await until(came.is_set)
            return 0
        bot._run_live = loops
        with mock.patch.object(m.Bot, "sigma_moves_of", staticmethod(slow)):
            try:
                self.assertEqual(await asyncio.wait_for(bot.run(), 30), 0)
                self.assertEqual(seen, {"trades": True, "snapshots": True, "samples": False, "pages": True, "begun": True})
                await asyncio.sleep(0)
                self.assertTrue(bot.sample_task.cancelled(), "a run that is over waits for no read")
            finally:
                gate.set()
            await until(lambda: not [t for t in threading.enumerate() if t.name == "beside"], 20)

    @contextlib.asynccontextmanager
    async def loops(self):
        """Bot.run itself (it has no start of its own before it where no key is configured), its loops running, the samples' read standing still
        until the gate opens: (bot, its task, the gate, what was read as the loops began)."""
        config = dataclasses.replace(self.config, touch=True)  # (the cards that go by the samples)
        bot, seen = m.Bot(config, self.filled, SP.Market(config), SP.Chat()), []
        begin, real, gate, came = bot.start_reference_tasks, m.Bot.sigma_moves_of, threading.Event(), threading.Event()
        bot.start_reference_tasks = lambda: (seen.append(self.read(bot)), begin())

        def slow(*a, **kw):
            came.set()
            assert gate.wait(30), "the gate never opened"
            return real(*a, **kw)
        with mock.patch.object(m.Bot, "sigma_moves_of", staticmethod(slow)):
            task = asyncio.ensure_future(bot.run())
            try:
                await until(lambda: not bot.starting and bot.web is not None and came.is_set() or task.done(), 20)
                self.assertFalse(task.done(), task)
                yield types.SimpleNamespace(bot=bot, task=task, gate=gate, seen=seen)
            finally:
                gate.set()
                bot.stopping.set()
                await asyncio.wait({task}, timeout=30)
            await until(lambda: not [t for t in threading.enumerate() if t.name == "beside"], 20)
        self.assertEqual(task.result(), 0)

    async def test_the_loops_do_not_wait_for_the_samples(self):
        """The trades and the snapshots' factors before the loops, the samples beside them. They waited for all three: half a minute on the live
        disk without one stock's quote read, the pre-open mode quoting — the halt guard knows a stock by its quote alone."""
        async with self.loops() as run:
            bot, name = run.bot, "涨跌市场"
            self.assertEqual((run.seen, sorted(bot.start_reads)), ([{"trades": True, "snapshots": True, "samples": False}], sorted(["交易记录", "校准快照"])))
            state = lambda: {job: s["runs"] for job, s in bot.reference_state.items()}
            await until(lambda: any(runs for job, runs in state().items() if job != name), 20)
            # the cards priced by them wait alone: not refreshed, none sampled (it would have them read once more), /diag says why
            now = bot.market.now_ms()

            def sampled() -> int:  # a window fourteen minutes from its end: a sample due now
                card = types.SimpleNamespace(spec=types.SimpleNamespace(key="X-15M", slug="x-15m", end_ms=now + 13 * 60_000))
                with mock.patch.multiple(bot, updowns={"x": card}, window_kind=lambda mkt: "window", window_snapshot=lambda *a: {"left": a[2]}):
                    return bot.window_sample(now)
            self.assertEqual((bot.samples_due(), await bot.refresh_updown(now), sampled(), state().get(name, 0)), (True, False, 0, 0))
            other = next(job for job, _ in bot.reference_jobs() if job != name)
            with mock.patch.dict(bot.reference_state, {other: {**(bot.reference_state.get(other) or {}), "runs": 0, "running_since": 0}}):
                diag = "\n".join(bot.diag_state(now))
            self.assertIn(f"  ⏳ {name}：等校准样本在后台读完", diag)
            self.assertNotIn(f"{name}：尚未完成首轮", diag)
            self.assertIn(f"  ⏳ {other}：尚未完成首轮", diag)
            (row,) = bot.store.get(m.Bot.START_LOG)
            self.assertEqual(sorted(row["reads"]), sorted(["交易记录", "校准快照"]))
            run.gate.set()
            await until(lambda: not bot.samples_due(), 20)
            self.assertEqual(self.read(bot), {"trades": True, "snapshots": True, "samples": True})
            self.assertEqual(sampled(), 1)
            await until(lambda: state().get(name, 0) > 0, 20)  # (the job's own next turn: it looks again by itself)
            self.assertNotIn("等校准样本", "\n".join(bot.diag_state(bot.market.now_ms())))
            # the start's row, written before that read was over, has its time too; what else it says stays
            (after,) = bot.store.get(m.Bot.START_LOG)
            self.assertEqual((sorted(after["reads"]), {**after, "reads": 0}), (sorted(["交易记录", "校准快照", "校准样本"]), {**row, "reads": 0}))
            self.assertRegex(bot.start_line(), r"后台读旧记录：.*校准样本 [\d.]+ 秒")

    async def test_a_read_that_never_ends_holds_up_no_stop(self):
        async with self.loops() as run:
            began = time.monotonic()
            run.bot.stopping.set()
            await asyncio.wait({run.task}, timeout=20)
            self.assertTrue(run.task.done())
            self.assertLess(time.monotonic() - began, 10)
            self.assertTrue(run.bot.sample_task.cancelled())


class MainTests(Folder):
    def test_the_process_itself(self):
        """main: the read-ahead begun before the database is opened, waited for by nothing, stopped before the database is closed; the steps before
        there is a bot are the bot's."""
        self.store().put("a:1", 1)
        P.Ledger(self.ledger).close()
        seen, gate = [], threading.Event()
        opened, closed = m.Store.__init__, m.Store.close

        class Ahead(m.ReadAhead):
            def start(self):
                seen.append(("ahead", self.store, self.ledger))
                return super().start()

            def split(self, what, conn):
                gate.wait(30)
                return super().split(what, conn)

            def stop(self):
                seen.append("ahead stopped")
                super().stop()

        def store(self, *a, **kw):
            seen.append("database")
            opened(self, *a, **kw)

        def close(self):
            seen.append("database closed")
            closed(self)

        async def run(bot):
            seen.append(("bot", bot.store.ahead.done.is_set(), [name for name, _ in bot.start_steps], [at for _, at in bot.start_steps] == sorted(at for _, at in bot.start_steps), bot.unmeasured))
            return 0
        for key, ledger in ((SP.ENV["PREDICT_PRIVATE_KEY"], self.ledger), ("", "")):  # (no key: the pre-open mode is the real trader's)
            seen.clear()
            env = {**SP.ENV, **SP.QUIET, "WEB_PORT": str(SP.free()), "STATE_DB": self.path, "PREOPEN_DB": self.ledger, "PREDICT_PRIVATE_KEY": key}
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(m, "ReadAhead", Ahead), mock.patch.object(m.Store, "__init__", store), mock.patch.object(m.Store, "close", close), \
                    mock.patch.object(m.Bot, "run", run), mock.patch.object(L.LiveBot, "run", run), mock.patch.object(sys, "argv", ["main.py"]), mock.patch.object(os, "umask"):
                began = time.monotonic()
                try:
                    self.assertEqual(m.main(), 0)
                finally:
                    gate.set()
                self.assertLess(time.monotonic() - began, 8, "nothing waits for it")
            self.assertEqual(seen, [("ahead", self.path, ledger), "database", ("bot", False, ["载入程序", "打开数据库"], True, True), "ahead stopped", "database closed"])
            gate.clear()

    def test_a_deploy_before_there_is_a_run_to_hear_it(self):
        """SIGTERM while the database is opened: what is open is closed, exit 0, no bot made. (It was ignored, and never sent again.)"""
        self.store().put("a:1", 1)
        seen, said, before = [], [], signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, before)
        opened, closed = m.Store.__init__, m.Store.close

        def store(self, *a, **kw):
            opened(self, *a, **kw)
            seen.append("database")
            m.Store.last = self
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(1)
            seen.append("went on")
        port = SP.free()
        env = {**SP.ENV, **SP.QUIET, "WEB_PORT": str(port), "STATE_DB": self.path, "PREOPEN_DB": self.ledger}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(m.Store, "__init__", store), mock.patch.object(L.LiveBot, "__init__", side_effect=AssertionError("a bot")), \
                mock.patch.object(sys, "argv", ["main.py"]), mock.patch.object(os, "umask"), \
                mock.patch.object(m.LOG, "info", lambda text, *a: said.append(text % a if a else text)):
            try:
                self.assertEqual(m.main(), 0)
            finally:
                closed(m.Store.last)
                del m.Store.last
        self.assertEqual(seen, ["database"])
        self.assertEqual([l for l in said if "Stopped" in l], ["Stopped safely while starting (exit 0)"], said)
        self.assertIsNotNone(sock := m.early_port(port), "and the port is free again")
        sock.close()


class ShareTests(Folder, unittest.IsolatedAsyncioTestCase):
    """The archive's counts brought up to date in a thread, on a copy of those in use."""

    def setUp(self):
        super().setUp()
        self.led, self.saved, self.moved = TS.build(self.ledger, windows=60)
        self.addCleanup(self.led.close)
        self.bot = TS.bot_on(self.led, TS.Clock(TS.NOW))

    @staticmethod
    def figures(share) -> dict:
        names = {id(line): f"{kind} {key}" for kind, lines in share.lines.items() for key, line in lines.items()}
        return {**{name: getattr(share, name) for name in ("path", "count", "top", "last", "sent", "plain", "rewrites")}, "skip": sorted(share.skip),
                "lines": {f"{kind} {key}": (line.records, line.windows, line.latest) for kind, lines in share.lines.items() for key, line in lines.items()},
                "known": {window: sorted(names[id(line)] for line in lines) for window, lines in share.known.items()}}

    def whole(self):
        """The counts as one read on this thread makes them, of the ledger as it is now."""
        with contextlib.closing(sqlite3.connect(self.ledger)) as conn:
            work = P.ShareWork(conn, self.ledger, list(self.led.rows.values()), None)
            while work.step():
                pass
        return self.figures(work.share)

    def through(self, reader):
        """A reader's whole work, each part in a thread of its own."""
        work = in_thread(reader.begin)
        while not work.done:
            in_thread(reader.step)
        reader.close()
        return work

    def rows(self) -> list:
        return list(self.led.rows.values())

    def test_the_same_figures_as_on_the_event_loop(self):
        expect = self.whole()
        self.assertEqual(expect["count"], self.moved)
        work = self.through(P.ShareReader(self.ledger, self.rows(), None))
        self.assertEqual((work.fresh, self.figures(work.share)), (True, expect))
        by_file = self.through(P.ShareReader(self.ledger, None, None))  # (the mode off: the working records read off the file)
        self.assertEqual(self.figures(by_file.share), expect)
        # carried on from counts in hand: the rows a pass moved in since, the windows listed since — on a copy, those in hand as they were
        share = work.share
        before = self.figures(share)
        self.assertGreater(self.led.archive_old(TS.NOW + 2 * TS.DAY), 100)
        self.led.save(TS.pair(0, TS.NOW + 9 * 300_000, 0, "open", "active", False))
        on = self.through(P.ShareReader(self.ledger, self.rows(), share.twin()))
        self.assertEqual((on.fresh, self.figures(on.share)), (False, self.whole()))
        self.assertEqual(self.figures(share), before)
        with mock.patch.object(P.ArchiveShare, "learn", side_effect=AssertionError("looked up again")):  # (nothing new since: no window asked of the file)
            self.assertEqual(self.figures(self.through(P.ShareReader(self.ledger, self.rows(), on.share.twin())).share), self.whole())
        # ...and in one go, where it is little
        reader = P.ShareReader(self.ledger, self.rows(), share.twin())
        work = in_thread(reader.begin)
        self.assertFalse(work.heavy())
        in_thread(reader.rest)
        reader.close()
        self.assertEqual((work.done, self.figures(work.share)), (True, self.whole()))

    def test_a_little_at_a_time_and_nothing_held_between(self):
        reader = P.ShareReader(self.ledger, self.rows(), None)
        self.addCleanup(reader.close)
        self.assertTrue(reader.conn.in_transaction, "the archive as it is now")
        work = in_thread(reader.begin)
        self.assertFalse(reader.conn.in_transaction, "that look over: a read left open holds the ledger's log back from being folded in")
        with mock.patch.object(P, "SHARE_STEP_S", 0.0):  # (a disk that takes a step's time for one row)
            for n in (1, 2, 3):
                self.assertTrue(in_thread(reader.step))
                self.assertEqual(work.added, n)
        self.assertTrue(in_thread(reader.step))
        self.assertGreater(work.added, 3)

    def test_the_archive_as_it_was_when_the_reader_was_made(self):
        """A pass between the two — on the event loop, the thread not begun yet: the records it moved are among the working ones the reader has, and
        in the archive the thread would find: counted once."""
        expect = self.whole()
        rows = self.rows()
        reader = P.ShareReader(self.ledger, rows, None)
        self.assertGreater(self.led.archive_old(TS.NOW + 2 * TS.DAY), 100)
        work = in_thread(reader.begin)
        self.assertEqual((work.total, work.rows_left), (expect["count"], expect["count"]))
        while not work.done:
            in_thread(reader.step)
        reader.close()
        self.assertFalse(work.stale)
        self.assertEqual(set(work.share.known), {P.window_of(p) for p in rows})
        # the keeper's next look counts from there: exact again
        on = self.through(P.ShareReader(self.ledger, self.rows(), work.share.twin()))
        self.assertEqual(self.figures(on.share), self.whole())

    def test_a_record_come_back_before_the_thread_began(self):
        """...or a record of the archive saved again between the two: what the reader counts by is not the file's any more — begun again."""
        reader = P.ShareReader(self.ledger, self.rows(), None)
        gone = next(p for p in self.saved if p["slug"] in self.led.moved[-1])
        self.led.save(dict(gone))
        self.assertTrue(in_thread(reader.begin).stale)
        reader.close()
        self.assertFalse(self.through(P.ShareReader(self.ledger, self.rows(), None)).stale)

    async def test_a_ledger_nothing_was_archived_in(self):
        """A new one's first two days: it has no archive to ask about its windows — every second look at the review failed on that and was made again."""
        led = P.Ledger(str(self.folder / "new.sqlite3"))
        self.addCleanup(led.close)
        led.save_many([TS.pair(0, TS.NOW - 300_000 * (k + 2), 0, up=30.0, result="up") for k in range(4)])
        self.assertFalse(led.has_archive())
        bot = TS.bot_on(led, TS.Clock(TS.NOW))
        bot.preopen_share_task = types.SimpleNamespace(done=lambda: False, cancel=lambda: None)
        with mock.patch.object(L.LOG, "warning") as warned, mock.patch.object(P.ArchiveShare, "learn", autospec=True, side_effect=P.ArchiveShare.learn) as learned:
            for _ in range(4):
                self.assertEqual(L.LiveBot.preopen_review_build(bot, None, None, P.review)["total"]["records"], 4)
        self.assertEqual((warned.call_args_list, learned.call_count), ([], 4), "each window looked up once")

    async def test_records_deleted_while_a_round_reads(self):
        """The month-old details go (Ledger.purge_archive), their counts kept in the file: a round that read the archive whole meanwhile looks again."""
        bot, led = self.bot, self.led
        await bot.preopen_share_round()
        self.assertFalse(bot.preopen_share_due())
        led.purged_count += 5
        self.assertTrue(bot.preopen_share_due())
        await bot.preopen_share_round()
        self.assertFalse(bot.preopen_share_due())

    def test_let_go_in_the_middle_of_a_read(self):
        """A round cut short while its thread is in a statement: the connection is closed by that thread, never under it."""
        reader = P.ShareReader(self.ledger, self.rows(), None)
        in_thread(reader.begin)
        came, gate = threading.Event(), threading.Event()
        step = reader.work.step

        def slow(**kw):
            came.set()
            gate.wait(30)
            return step(**kw)  # (on the connection, let go of meanwhile)
        reader.work.step = slow
        out = []
        thread = threading.Thread(target=lambda: out.append(reader.step()))
        thread.start()
        self.assertTrue(came.wait(30))
        reader.close()
        reader.conn.execute("SELECT 1")  # (open still)
        gate.set()
        thread.join(30)
        self.assertEqual(out, [True], "the read under way ended as it would have")
        with self.assertRaisesRegex(sqlite3.ProgrammingError, "closed"):
            reader.conn.execute("SELECT 1")
        reader.close()  # (once more: nothing)

    async def test_nothing_asked_of_the_file_while_they_are_current(self):
        bot, led = self.bot, self.led
        await bot.preopen_share_round()
        kept, asked = bot.preopen_share, []
        self.assertEqual(self.figures(kept), self.whole())
        led.conn.set_trace_callback(asked.append)
        self.addCleanup(led.conn.set_trace_callback, None)
        for _ in range(3):
            self.assertIs(bot.preopen_share_now(self.rows()), kept)
        self.assertEqual(asked, [])
        # a window listed since: one look-up of its keys, and known from then on
        led.save(TS.pair(0, TS.NOW + 9 * 300_000, 0, "open", "active", False))
        asked.clear()
        self.assertIs(bot.preopen_share_now(self.rows()), kept)
        self.assertEqual((len(asked), "archive" in asked[0]), (1, True), asked)
        self.assertIs(bot.preopen_share_now(self.rows()), kept)
        self.assertEqual((len(asked), self.figures(kept)), (1, self.whole()))
        # one of an old window, archived records of it there: found by that look-up
        old = next(p for p in self.saved if p["slug"] in led.moved[-1] and P.window_of(p) not in led.windows)
        asked.clear()
        led.save({**old, "slug": old["slug"][:-1] + "9", "attempt": 9})
        asked.clear()
        bot.preopen_share_now(self.rows())
        self.assertEqual(len(asked), 1)
        self.assertEqual(self.figures(kept), self.whole())
        # a pass since, a record come back, records put in by hand: the file asked, the counts exact
        led.archive_old(TS.NOW + 2 * TS.DAY)
        asked.clear()
        self.assertEqual(self.figures(bot.preopen_share_now(self.rows())), self.whole())
        self.assertGreater(len(asked), 3)
        led.save(dict(old))
        asked.clear()
        bot.preopen_share_now(self.rows())
        self.assertGreater(len(asked), 3)
        self.assertEqual(self.figures(bot.preopen_share), self.whole())
        # ...put in by hand, past the ledger's own ways of saving
        by_hand = next(p for p in self.saved if p["slug"] in led.moved[0] and p["slug"] != old["slug"])
        led.rows[by_hand["slug"]] = by_hand
        self.assertEqual(self.figures(bot.preopen_share_now(self.rows())), self.whole())

    async def test_many_new_windows_at_once_are_the_keepers(self):
        """A few new windows are looked up on the event loop, a look-up each; hundreds at once are a round's, like any long piece of it."""
        bot, led = self.bot, self.led
        await bot.preopen_share_round()
        kept = bot.preopen_share
        led.save_many([TS.pair(0, TS.NOW + (9 + i) * 300_000, 0, "open", "active", False) for i in range(200)])
        with mock.patch.object(P, "SHARE_LOOP_WINDOWS", 50), mock.patch.object(L.LiveBot, "preopen_share_start") as start:
            self.assertIs(bot.preopen_share_now(self.rows()), kept)
            self.assertEqual((start.call_count, self.figures(kept)), (0, self.whole()))
            led.save_many([TS.pair(1, TS.NOW + 2 * TS.DAY + i * 900_000, 0, "open", "active", False) for i in range(201)])
            self.assertIsNone(bot.preopen_share_now(self.rows()))
        self.assertEqual((start.call_count, bot.preopen_share_away), (1, True))

    async def test_a_large_archive_after_a_start_is_not_looked_over_on_the_loop(self):
        """No counts in hand and more than a call may read: the keeper's at once — the look over the archive's keys that said so was the loop's."""
        asked = []
        self.led.conn.set_trace_callback(asked.append)
        self.addCleanup(self.led.conn.set_trace_callback, None)
        with mock.patch.object(P, "SHARE_LOOP_ROWS", 100), mock.patch.object(L.LiveBot, "preopen_share_start") as start:
            self.assertIsNone(self.bot.preopen_share_now(self.rows()))
        self.assertEqual((asked, start.call_count, self.bot.preopen_share_away), ([], 1, True))

    async def test_a_round_leaves_those_in_use_alone(self):
        """A light round: a caller has the counts in hand meanwhile, and what the caller brings up to date itself stays."""
        bot, led = self.bot, self.led
        await bot.preopen_share_round()
        kept = bot.preopen_share
        led.archive_old(TS.NOW + 2 * TS.DAY)
        gate, real = threading.Event(), P.ShareReader.rest
        came = threading.Event()

        def rest(reader):
            came.set()
            gate.wait(30)
            real(reader)
        with mock.patch.object(P.ShareReader, "rest", rest):
            task = asyncio.ensure_future(bot.preopen_share_round())
            await until(came.is_set)
            self.assertIs(bot.preopen_share, kept)
            self.assertFalse(bot.preopen_share_away)
            mine = bot.preopen_share_now(self.rows())
            self.assertEqual((mine is kept, self.figures(mine)), (True, self.whole()))
            gate.set()
            await task
        self.assertIs(bot.preopen_share, kept)
        self.assertEqual(self.figures(kept), self.whole())
        self.assertFalse(bot.preopen_share_due())

    async def test_no_part_of_a_round_is_the_event_loops(self):
        real, here = P.ShareReader.turn, []

        def turn(reader, what):
            here.append(threading.current_thread() is threading.main_thread())
            return real(reader, what)
        for rows in (100, P.SHARE_LOOP_ROWS):  # (a long round: begun, then step by step; a short one: begun, then the rest)
            self.bot.preopen_share = None
            here.clear()
            self.led.conn.execute("DELETE FROM settings")  # (no counts kept in the file)
            self.led.conn.commit()
            with mock.patch.object(P, "SHARE_LOOP_ROWS", rows), mock.patch.object(P.ShareReader, "turn", turn):
                await self.bot.preopen_share_round()
            self.assertEqual((set(here), len(here) > 2, self.figures(self.bot.preopen_share)), ({False}, rows == 100, self.whole()))

    async def test_another_files_ledger_meanwhile(self):
        """PREOPEN_DB changed while a round reads: the counts are those of the ledger there is now."""
        other, _, _ = TS.build(str(self.folder / "o.sqlite3"), windows=20)
        self.addCleanup(other.close)
        real, came, gate = P.ShareReader.begin, threading.Event(), threading.Event()

        def begin(reader):
            came.set()
            gate.wait(30)
            return real(reader)
        with mock.patch.object(P.ShareReader, "begin", begin):
            task = asyncio.ensure_future(self.bot.preopen_share_round())
            await until(came.is_set)
            self.bot.preopen = types.SimpleNamespace(ledger=other)
            gate.set()
            await task
        self.assertEqual((self.bot.preopen_share.path, self.bot.preopen_share.count), (other.path, other.archived_count))
        self.assertFalse(self.bot.preopen_share_due())

    async def test_a_round_cut_short(self):
        """The keeper cancelled in the middle of a thread's read (a stop): at once, nothing left behind once that read is over."""
        gate, came, ended = threading.Event(), threading.Event(), []
        real = P.ShareWork.step

        def step(work, *a, **kw):
            came.set()
            gate.wait(30)
            return real(work, *a, **kw)
        with mock.patch.object(P.ShareWork, "step", step), mock.patch.object(threading, "excepthook", ended.append):
            task = asyncio.ensure_future(self.bot.preopen_share_round())
            await until(came.is_set)
            task.cancel()
            began = time.monotonic()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertLess(time.monotonic() - began, 2)
            gate.set()
            await until(lambda: not [t for t in threading.enumerate() if t.name == "beside"])
        self.assertEqual(ended, [])
        self.led.save(TS.pair(0, TS.NOW + 9 * 300_000, 0, "open", "active", False))  # (the ledger as ever)


class LineTests(unittest.TestCase):
    def test_the_positions_records_found_in_one_pass(self):
        """/live positions and the control page: line for line what each position asked alone says."""
        bot = L.LiveBot.__new__(L.LiveBot)
        bot.store = m.Store(":memory:")  # (1.155.51: the notes of holdings the list no longer gives)
        info = types.SimpleNamespace(outcomes=[{"token": "501", "index_set": 1}, {"token": "502", "index_set": 2}])
        bot.live = types.SimpleNamespace(markets={"9": info})
        now = TP.NOW
        real = lambda token, oid="", **own: {"status": "filled", "shares": 10.0, "opened": now, "live": {"want": {"token": token}, **({"order_id": oid} if oid else {})}, **own}
        trades = {"t1": real("401", "11"), "t2": real("401", "12", shares=5.0), "t3": real("402", "13", status="expired", shares=0.0), "t4": real("402", status="cancelled", shares=0.0),
                  "t5": real("402", "15", status="expired", shares=0.0, opened=now - 3 * m.DAY_MS), "t6": real("501", "16", status="settled"), "t7": {"status": "filled", "shares": 3.0},
                  "t8": real("", "18"), "t9": {**real("401"), "live": {"want": None}}, "t10": {**real("401"), "live": "x"}, "t11": real(403, "19")}
        row = lambda token="", shares=10.0, **own: {"market": {"id": 9, "title": f"m{token}"}, "outcome": {"name": "涨", **({"onChainId": token} if token else {})},
                                                    "amount": str(int(shares * 10 ** 18)), **own}
        rows = [row("401", 15), row("401", 15), row("402"), row("403"), row("404"), row("401", 0.01), row(outcome={"name": "涨", "indexSet": 1}), row(outcome={"name": "涨", "indexSet": 7}),
                row("402", amount="x"), row("401", 12)]
        lines = bot.position_lines(rows, trades, now)
        self.assertEqual(lines, [line for r in rows for line in bot.position_lines([r], trades, now)])
        for line, word in zip(lines, ("记录 2 笔 15 份（#11、#12），一致", "一致", "⚠️ 无记录（这一边有 2 张没成交就结束的订单：#13、t4，", "记录 1 笔 10 份（#19），一致",
                                      "⚠️ 无记录（本机器人近两天没有这一边的订单", "零头", "记录 1 笔 10 份（#16），一致", "读不出结果代币", "无法对照", "比记录少 3 份")):
            self.assertIn(word, line)

        class Once(dict):
            walks = 0

            def items(self):
                Once.walks += 1
                return super().items()
        bot.position_lines(rows * 3, Once(trades), now)
        bot.position_lines([], Once(trades), now)
        self.assertEqual(Once.walks, 1)

    def test_the_start_line_with_its_reads(self):
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), m.Store(":memory:"), types.SimpleNamespace(now_ms=lambda: TP.NOW), None)
        bot.start_steps = [["载入程序", 1.2], ["打开数据库", 1.5]]  # (main: before there was a bot)
        bot.start_step("正在读记录")
        bot.start_reads["预挂记录"] = 3.0
        bot.start_step(bot.START_LAST)
        bot.store.ahead = types.SimpleNamespace(took=None)
        bot.start_step("")
        row = bot.store.get(bot.START_LOG)[-1]
        self.assertEqual(([name for name, _ in row["steps"]], row["reads"]), (["载入程序", "打开数据库", "读记录", "连 Telegram 和行情"], {"预挂记录": 3.0}))
        bot.store.ahead.took = 6.4
        bot.start_step("")
        self.assertRegex(bot.start_line(), r"秒全部就绪（每一步做完的时间：载入程序 1\.2 秒 → 打开数据库 1\.5 秒 → 读记录 \S+ 秒 → 连 Telegram 和行情 \S+ 秒），后台读旧记录：预挂记录 3 秒、提前读进内存 6\.4 秒$")
        bot.store.ahead, bot.start_reads = None, {}
        bot.store.put(bot.START_LOG, [])
        bot.start_step("")
        self.assertRegex(bot.start_line(), r"连 Telegram 和行情 \S+ 秒）$")


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromModule(sys.modules["__main__"]))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("START_BESIDE_OK")
