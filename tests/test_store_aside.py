#!/usr/bin/env python3
"""1.155.47 (the read-only audit's P2-012): one record the database does not take holds back none of the others, and a database that takes
nothing is told.

The store's writer commits whatever is queued in one transaction, and tries a batch that failed again each second. One record in it that
can never be written — half an emoji in its key: a text cut in two by whoever sent it has no UTF-8 — failed the batch for good: nothing the
bot saved from then on reached the disk (the real orders waited for their records and were not sent), and a restart knew nothing of it.
/diag alone said so. Now:
- such a text in a record's value is written in JSON's own escapes: the same value once read;
- a record that still does not go in is set aside, read from memory as before, and everything else is written;
- who waits for its own record (an order's hash, a pause, a setting) is told of its own, not of another's;
- a disk that takes nothing keeps the whole batch waiting, as before — and the owner is told after half a minute, and when it writes again.

Run: python tests/test_store_aside.py
"""
import asyncio
import contextlib
import json
import logging
import pathlib
import random
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L

# test_trading's fakes (make_bot, FakeApi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
ADMIN = 4242
HALF = "\ud83d"            # half of 😀, as json.loads reads "\\ud83d" cut from its other half
BAD = f"notice:{HALF}:1"   # a key no database takes
m.LOG.setLevel(logging.CRITICAL)

# --- the machine's clocks: the real ones, moved on by hand (``gone`` seconds)
gone = [0.0]
_mono, _wall = time.monotonic, time.time
time.monotonic = lambda: _mono() + gone[0]
time.time = lambda: _wall() + gone[0]


class Quick:
    """main's ``time``, the writer's second between two tries a few milliseconds."""
    def __getattr__(self, name):
        return getattr(time, name)

    @staticmethod
    def sleep(seconds: float) -> None:
        time.sleep(min(seconds, 0.005))


def on_disk(path: str) -> dict:
    """What another process finds in the file: key -> value."""
    with contextlib.closing(sqlite3.connect(path)) as conn:
        return {k: json.loads(v) for k, v in conn.execute("SELECT k, v FROM records")}


class Stores(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = str(pathlib.Path(self.dir.name) / "bot.db")
        self.store = m.Store(self.path)
        self.addCleanup(lambda: self.store.close())

    def disk(self) -> dict:
        return on_disk(self.path)

    def written(self) -> None:
        """What was queued has been through the writer (a record set aside too)."""
        self.assertTrue(self.store.reached(self.store.mark(), 5.0, ()))

    # --- the value ---------------------------------------------------------------------------------------------------------------
    def test_half_an_emoji_in_a_value_is_written_as_it_is(self):
        value = {"title": f"谁会赢{HALF}", "why": ["好", HALF * 2], "n": 1.5, HALF: None}
        self.store.put_many([("a", 1), ("notice:1", value), ("b", {"w": "中文"})])
        self.assertTrue(self.store.flush(5.0), self.store.fault())
        self.assertEqual(self.disk(), {"a": 1, "notice:1": value, "b": {"w": "中文"}})
        self.assertEqual(self.store.get("notice:1"), value)
        self.assertEqual((self.store.aside_rows(), self.store.pending, self.store.fault(), self.store.line()), ({}, {}, "", "后台写入，无积压"))
        self.store.close()
        self.store = m.Store(self.path)
        self.assertEqual(self.store.items("notice:"), [("notice:1", value)], "the same after a restart")

    def test_everything_else_is_written_as_before(self):
        """Not one byte of an ordinary record changes: no escape where none is needed."""
        self.store.put_many([("a", {"w": "中文 😀"}), (BAD, 1)])
        self.written()
        with contextlib.closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute("SELECT v FROM records").fetchall(), [('{"w": "中文 😀"}',)])

    # --- a record that never goes in -----------------------------------------------------------------------------------------------
    def test_a_record_no_database_takes_holds_back_none_of_the_others(self):
        store = self.store
        store.put_many([("a", 1), (BAD, {"x": 1}), ("b", 2)])
        for i in range(20):
            store.put(f"later:{i}", i)
        self.written()
        self.assertEqual(self.disk(), {"a": 1, "b": 2, **{f"later:{i}": i for i in range(20)}})
        self.assertEqual(store.get(BAD), {"x": 1}, "it reads as before while the process runs")
        self.assertEqual([k for k, _ in store.items("notice:")], [BAD])
        self.assertEqual(list(store.pending), [BAD], "nothing else is kept in memory")
        self.assertEqual(list(store.aside_rows()), [BAD])
        self.assertEqual(store.fault(), "记录 notice:\\ud83d:1 本身写不进：名字里有存不下的字，比如半个表情符号")
        self.assertEqual(store.write_error, "", "the writer itself is not failing")
        self.assertEqual(store.behind_s(), 0.0)
        self.assertEqual(store.line(), "后台写入，无积压；⚠️ 有 1 条写不进，单独放着，重启后会没有（记录 notice:\\ud83d:1 本身写不进：名字里有存不下的字，比如半个表情符号）")
        store.line().encode("utf-8")  # (a message carries it)

    def test_too_long_for_the_database(self):
        """Not only a text without UTF-8: SQLite's own limit on a record's length."""
        self.store.flush(5.0)
        self.store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1000)
        self.store.put_many([("a", 1), ("long", "x" * 2000), ("b", 2)])
        self.written()
        self.assertEqual(self.disk(), {"a": 1, "b": 2})
        self.assertEqual(self.store.get("long"), "x" * 2000)
        self.assertEqual(self.store.fault(), "记录 long 本身写不进：太长，超过数据库的上限")

    def test_a_later_write_of_the_record_takes_its_place(self):
        store = self.store
        store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1000)
        store.put("long", "x" * 2000)
        self.written()
        self.assertEqual(list(store.aside_rows()), ["long"])
        store.put("long", "short")
        self.assertTrue(store.flush(5.0))
        self.assertEqual((self.disk(), store.aside_rows(), store.pending, store.fault()), ({"long": "short"}, {}, {}, ""))
        store.put("long", "y" * 3000)  # ...and one that does not go in stands over the one on disk: read as put
        self.written()
        self.assertEqual((self.disk(), store.get("long")), ({"long": "short"}, "y" * 3000))
        gone[0] += 40
        store.put("long", "z" * 3000)
        self.written()
        self.assertEqual((store.get("long"), len(store.aside)), ("z" * 3000, 1), "one place a record")
        self.assertGreaterEqual(store.aside_rows()["long"][1], 40.0, "since the first: one saved again and again is told as well")
        store.delete_keys(["long"])
        self.assertTrue(store.flush(5.0))
        self.assertEqual((self.disk(), store.aside_rows(), store.pending, store.get("long")), ({}, {}, {}, None))

    def test_deleting_it_is_the_end_of_it(self):
        store = self.store
        store.put_many([("a", 1), (BAD, 1)])
        self.written()
        store.delete_keys([BAD, "a"])
        self.assertTrue(store.flush(5.0), store.fault())
        self.assertEqual((self.disk(), store.aside_rows(), store.pending, store.get(BAD)), ({}, {}, {}, None))
        self.assertEqual(store.keys(""), [])

    def test_a_record_moved_goes_whole_or_not_at_all(self):
        """replace(): the old record is not deleted while its new copy is not on disk — a restart would find neither."""
        store = self.store
        store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1000)
        store.put_many([("sim:open:1", {"n": 1}), ("sim:open:2", {"n": 2})])
        self.assertTrue(store.flush(5.0))
        store.replace(["sim:open:1", "sim:open:2"], [("sim:done:1", "x" * 2000), ("sim:done:2", {"n": 2})])
        store.put("other", 1)
        self.written()
        self.assertEqual(self.disk(), {"sim:open:1": {"n": 1}, "sim:open:2": {"n": 2}, "other": 1})
        self.assertEqual(store.keys("sim:"), ["sim:done:1", "sim:done:2"], "this process reads it moved")
        self.assertEqual(sorted(store.aside_rows()), ["sim:done:1", "sim:done:2"], "the move whole: its other record waits with it")
        self.assertEqual(store.fault(["sim:open:2"]), "记录 sim:done:1 本身写不进：太长，超过数据库的上限")
        self.assertFalse(store.reached(store.mark(), 5.0, ("sim:open:1",)), "nor is the old one deleted yet")
        # its new copy written after all (a later save of it that goes in): the rest of the move goes with it
        store.put("sim:done:1", {"n": 1})
        self.assertTrue(store.flush(5.0))
        deadline = _mono() + 5
        while store.aside_rows() or store.pending:
            self.assertLess(_mono(), deadline)
            time.sleep(0.01)
        self.assertEqual(self.disk(), {"sim:done:1": {"n": 1}, "sim:done:2": {"n": 2}, "other": 1})

    def test_a_record_moved_whose_new_copy_is_refused_again(self):
        """...nor deleted when a later save of the new copy is refused as well: whatever is written of it meanwhile, the old one stays on disk
        until the new one is — and it has waited since the first."""
        store = self.store
        store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1000)
        store.put_many([("sim:open:1", {"n": 1}), ("sim:open:2", {"n": 2})])
        self.assertTrue(store.flush(5.0))
        store.replace(["sim:open:1", "sim:open:2"], [("sim:done:1", "x" * 2000), ("sim:done:2", {"n": 2})])
        self.written()
        gone[0] += 40
        for n in range(3):
            store.put("sim:done:1", f"{n}" * 2000)
            store.put("other", n)
            self.written()
            self.assertEqual(self.disk(), {"sim:open:1": {"n": 1}, "sim:open:2": {"n": 2}, "other": n})
            self.assertEqual((store.get("sim:done:1"), store.get("sim:open:1"), store.get("sim:done:2")), (f"{n}" * 2000, None, {"n": 2}))
            self.assertEqual(sorted(store.aside_rows()), ["sim:done:1", "sim:done:2"])
            self.assertGreaterEqual(store.aside_rows()["sim:done:1"][1], 40.0, "since the first")
            self.assertLessEqual(len(store.aside), 2, "two places at the most, whatever is written")
        store.put("sim:done:2", {"n": 22})  # the other record of the move saved again: with it or by itself, never without the first
        self.written()
        self.assertEqual({k for k in self.disk() if k.startswith("sim:open")}, {"sim:open:1", "sim:open:2"})
        store.put("sim:done:1", {"n": 11})
        self.settled()
        self.assertEqual(self.disk(), {"sim:done:1": {"n": 11}, "sim:done:2": {"n": 22}, "other": 2})

    def test_a_record_moved_and_saved_again_while_the_writer_is_at_work(self):
        """A later save of the new copy still queued says nothing yet: refused in its turn, the old record must be there, and it has waited
        since the first."""
        store, real, done = self.store, self.store._apply, []
        store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1000)
        store.put("sim:open:1", {"n": 1})
        store.replace(["sim:open:1"], [("sim:done:1", "x" * 2000)])
        store.put("long", "x" * 2000)
        self.written()
        gone[0] += 40

        def during(conn, rows):
            real(conn, rows)
            if not done:
                done.append(store.put_many([("sim:done:1", "y" * 2000), ("long", "y" * 2000)]))
        store._apply = during
        store.put("other", 1)
        self.written()
        self.assertTrue(done)
        self.assertEqual((self.disk(), store.get("sim:done:1")), ({"sim:open:1": {"n": 1}, "other": 1}, "y" * 2000))
        self.assertGreaterEqual(min(s for _, s in store.aside_rows().values()), 40.0)
        store.delete_keys(["long"])
        store.put("sim:done:1", {"n": 11})
        self.settled()
        self.assertEqual(self.disk(), {"sim:done:1": {"n": 11}, "other": 1})

    def quick(self) -> None:
        """The writer's tries follow each other at once, for the rest of the test."""
        patch = unittest.mock.patch.object(m, "time", Quick())
        patch.start()
        self.addCleanup(patch.stop)

    def breaks(self) -> None:
        """The whole database takes nothing from here on, until ``works``."""
        self.tried = 0

        def broken(conn, rows):
            self.tried += 1
            raise sqlite3.OperationalError("database is locked")
        self.store._apply = broken

    def refused(self) -> None:
        """The writer has tried what waits twice since, and left it as it does."""
        until, deadline = self.tried + 3, _mono() + 5  # (one may be under way; the last one's batch is as it left it once the next has begun)
        while self.tried < until:
            self.assertLess(_mono(), deadline)
            time.sleep(0.001)

    def works(self) -> None:
        del self.store._apply

    def settled(self) -> None:
        """Nothing queued, nothing set aside, within five seconds (what waited for a record is written after it)."""
        deadline = _mono() + 5
        while not self.store.flush(5.0) or self.store.pending:
            self.assertLess(_mono(), deadline, (self.store.aside, self.store.pending))
            time.sleep(0.005)

    def test_any_order_of_writes_moves_and_deletes(self):
        """Random ones, among them keys and values no database takes: after each look the process reads what was written last, the file has
        everything that waits for nothing, and once the bad ones are gone or written well, all of it."""
        good, bad = ["a:1", "a:2", "b:1", "b:2"], [f"a:{HALF}", f"b:{HALF}"]
        store = self.store
        store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 400)
        self.quick()
        for seed in range(24):
            rnd, want, down = random.Random(seed), {}, False
            value = lambda: {"n": rnd.random(), "t": "x" * (900 if rnd.random() < 0.25 else 3)}
            for step in range(30):
                if seed >= 12 and rnd.random() < 0.3:  # ...the second half with a database that takes nothing now and then
                    self.works() if down else self.breaks()
                    down = not down
                olds, news = rnd.sample(good + bad, rnd.randint(1, 2)), rnd.sample(good + bad, rnd.randint(1, 2))
                kind = rnd.random()
                pairs = [(k, value()) for k in news if kind < 0.45 or k not in olds]
                if kind < 0.45:
                    store.put_many(pairs)
                elif kind < 0.8:
                    store.replace(olds, pairs)
                else:
                    store.delete_keys(olds)
                    pairs = []
                for k in olds if kind >= 0.45 else ():
                    want.pop(k, None)
                want.update(pairs)
                if down:
                    self.assertEqual({k: store.get(k) for k in good + bad}, {k: want.get(k) for k in good + bad}, (seed, step))
                    self.assertFalse(store.reached(store.mark(), 0.001, ()), (seed, step))
                elif rnd.random() < 0.6:
                    self.written()
                    with store.lock:
                        waits = {*store.pending, *(k for _, rows, _, _ in store.aside for k in rows)}
                    disk = self.disk()
                    self.assertEqual({k: store.get(k) for k in good + bad}, {k: want.get(k) for k in good + bad}, (seed, step))
                    self.assertEqual({k: disk.get(k) for k in good + bad if k not in waits}, {k: want.get(k) for k in good + bad if k not in waits}, (seed, step))
            if down:
                self.works()
            store.delete_keys(bad)
            store.put_many([(k, {"n": k}) for k in good])
            self.settled()
            self.assertEqual((self.disk(), store.aside), ({k: {"n": k} for k in good}, []), seed)
            store.delete_keys(good)
            self.settled()

    def test_it_is_logged_once(self):
        with self.assertLogs(m.LOG, "ERROR") as logs:
            for n in range(3):
                self.store.put(BAD, n)
                self.written()
            self.store.put(f"seen:{HALF}", 1)
            self.written()
        self.assertEqual([r.getMessage() for r in logs.records], [f"数据库：记录 {k} 本身写不进（名字里有存不下的字，比如半个表情符号），单独放着，别的照常写入"
                                                                  for k in ("notice:\\ud83d:1", "seen:\\ud83d")])

    def test_a_record_moved_away_from_a_key_that_was_never_on_disk(self):
        self.store.put(BAD, 1)
        self.written()
        self.store.replace([BAD], [("notice:good", 1)])
        self.assertTrue(self.store.flush(5.0), self.store.fault())
        self.assertEqual((self.disk(), self.store.aside_rows(), self.store.pending), ({"notice:good": 1}, {}, {}))

    def test_a_key_of_any_length(self):
        """...nor one whose half an emoji stands far behind (a message shows a key's first sixty characters): its delete was tried for ever,
        nothing was on disk any more to whoever asked, and the close waited its time out."""
        key, longer = "wsample:" + "a-market-with-a-long-name-" * 4 + f"{HALF}:900", "y" * 2000
        store = self.store
        store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1000)
        store.put_many([("a", 1), (key, 1), (longer, 1)])
        self.written()
        self.assertEqual(list(store.aside_rows()), [key, longer])
        store.delete_keys([key, longer])
        store.put("b", 2)
        self.assertTrue(store.flush(5.0), store.fault())
        self.assertEqual((self.disk(), store.aside, store.pending, store.queue), ({"a": 1, "b": 2}, [], {}, []))
        store.replace([key, "a"], [("c", 3)])  # ...and among the old records of a move
        store.put(BAD, 1)
        self.written()
        self.assertEqual((self.disk(), list(store.aside_rows())), ({"b": 2, "c": 3}, [BAD]))
        began = _mono()
        store.close()
        self.assertLess(_mono() - began, 2.0)
        self.assertFalse(store.writer.is_alive())
        self.store = m.Store(self.path)

    # --- who waits for its own record -----------------------------------------------------------------------------------------------
    def test_who_waits_is_told_of_its_own_record(self):
        store = self.store
        store.put(BAD, 1)
        bad = store.mark()
        store.put("sim:1", {"hash": "0x1"})
        mine = store.mark()
        began = _mono()
        self.assertTrue(store.reached(mine, 5.0, ("sim:1",)))
        self.assertFalse(store.reached(bad, 5.0, (BAD,)), "its own is not on disk")
        self.assertFalse(store.reached(mine, 5.0, ("sim:1", BAD)))
        self.assertFalse(store.reached(mine, 5.0), "asked about everything: not everything is")
        self.assertFalse(store.flush(5.0))
        self.assertTrue(store.flush(5.0, ("sim:1",)))
        self.assertFalse(store.flush(5.0, (BAD,)))
        self.assertLess(_mono() - began, 2.0, "none of them waits its time out")
        self.assertEqual(store.fault(("sim:1",)), "")
        self.assertIn("notice:\\ud83d:1", store.fault((BAD,)))

    def test_who_waits_for_a_record_moved_to_a_key_that_fails(self):
        """Its old key written again by another record in the same batch: the new one tried once more by itself, and at no moment said to be on
        disk."""
        store, real, go = self.store, self.store._apply, threading.Event()

        def slow(conn, rows):
            go.wait(5)
            time.sleep(0.02)
            real(conn, rows)
        store.put("sim:1", {"n": 0})
        self.assertTrue(store.flush(5.0))
        store._apply = slow
        store.put("x", 1)
        new, told, done = f"sim:{HALF}#2", [], threading.Event()
        store.replace(["sim:1"], [(new, {"hash": "0xabc"})])
        mine = store.mark()
        store.put("sim:1", {"n": 2})

        def asks():
            while not done.is_set():
                told.append(store.reached(mine, 5.0, (new,)))
        asking = threading.Thread(target=asks)
        asking.start()
        go.set()
        time.sleep(0.3)
        done.set()
        asking.join(5)
        self.assertEqual(set(told), {False})
        self.assertEqual((self.disk(), list(store.aside_rows()), store.queue), ({"x": 1, "sim:1": {"n": 2}}, [new], []))
        self.assertEqual(store.get(new), {"hash": "0xabc"})

    # --- a disk that takes nothing ---------------------------------------------------------------------------------------------------
    def failing(self, error: Exception):
        """The writer's transactions raise ``error`` from here on."""
        def broken(conn, rows):
            raise error
        self.store._apply = broken

    def test_a_full_disk_sets_nothing_aside(self):
        store = self.store
        for error in (sqlite3.OperationalError("database or disk is full"), sqlite3.OperationalError("database is locked"), sqlite3.DatabaseError("database disk image is malformed")):
            self.failing(error)
            store.put_many([("a", 1), (BAD, 1), ("b", str(error))])
            deadline = _mono() + 5
            while not store.write_error:
                self.assertLess(_mono(), deadline)
                time.sleep(0.01)
            self.assertFalse(store.reached(store.mark(), 0.05, ("a",)))
            self.assertEqual(store.aside_rows(), {}, "the disk's trouble, not a record's")
            self.assertIn(str(error), store.fault())
            self.assertGreater(store.behind_s(), 0.0)
            del store._apply
            self.written()
            self.assertEqual(self.disk(), {"a": 1, "b": str(error)})
            self.assertEqual((store.write_error, store.behind_s(), list(store.aside_rows())), ("", 0.0, [BAD]))
            store.delete_keys([BAD])
            self.assertTrue(store.flush(5.0))

    def test_what_waits_while_the_database_takes_nothing_is_written_whatever_fails_by_itself(self):
        """What failed was merged into one write: with one delete among it (an old record pruned) and one record no database takes, all of it was
        set aside for that one as if it were a move — then forgotten: a pause and an order's record in this process's memory alone, who
        waited for them told that they were on disk."""
        store = self.store
        store.put_many([("old:1", 1), ("sim:0", {"n": 0}), ("sim:5", {"n": 5})])
        self.assertTrue(store.flush(5.0))
        self.quick()
        self.breaks()
        store.put("live:paused", {"why": "要停"})
        store.put("sim:1", {"n": 1})
        mine = store.mark()
        store.delete_keys(["old:1"])
        store.replace(["sim:5"], [("sim:5#1", {"n": 5})])
        store.put(BAD, 1)
        self.refused()
        store.put("sim:1", {"n": 2})
        self.refused()
        self.assertFalse(store.reached(mine, 0.01, ("live:paused",)))
        self.works()
        self.assertTrue(store.reached(mine, 5.0, ("live:paused", "sim:1")), store.fault())
        self.written()
        on_file = {"sim:0": {"n": 0}, "sim:1": {"n": 2}, "sim:5#1": {"n": 5}, "live:paused": {"why": "要停"}}
        self.assertEqual((self.disk(), list(store.aside_rows()), list(store.pending)), (on_file, [BAD], [BAD]))
        store.put("sim:1", {"n": 3})
        self.written()
        self.assertEqual(self.disk(), {**on_file, "sim:1": {"n": 3}})
        store.delete_keys([BAD])
        self.settled()

    def test_a_record_moved_while_the_database_takes_nothing(self):
        """The move goes whole or not at all here too, and what it follows with it: the old record as it was last saved, until the new one can be."""
        store = self.store
        store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1000)
        store.put_many([("sim:1", {"n": 1}), ("sim:2", {"n": 1}), ("sim:3", {"n": 1})])
        self.assertTrue(store.flush(5.0))
        self.quick()
        self.breaks()
        store.put("sim:1", {"n": 2})
        self.refused()
        store.replace(["sim:1"], [(BAD, {"n": 2})])
        store.put("sim:2", {"n": 2})
        store.replace(["sim:2"], [("sim:2#1", {"n": 2})])
        self.refused()
        store.replace(["sim:3"], [("sim:3#1", {"n": 2})])
        store.put("sim:2#1", {"n": 3})  # (saved again under its new key)
        store.put("sim:3#1", "x" * 2000)  # (...so that no database takes it: as it was moved, then)
        self.refused()
        self.works()
        self.written()
        self.assertEqual((self.disk(), sorted(store.aside_rows())), ({"sim:1": {"n": 2}, "sim:2#1": {"n": 3}, "sim:3#1": {"n": 2}}, [BAD, "sim:3#1"]))
        self.assertEqual((store.get("sim:1"), store.get("sim:2"), store.get(BAD), store.get("sim:3#1")), (None, None, {"n": 2}, "x" * 2000))
        store.replace([BAD], [("sim:1#1", {"n": 2})])
        store.put("sim:3#1", {"n": 3})
        self.settled()
        self.assertEqual((self.disk(), store.aside), ({"sim:1#1": {"n": 2}, "sim:2#1": {"n": 3}, "sim:3#1": {"n": 3}}, []))

    def test_what_waits_does_not_grow(self):
        """...a row a record however often it is saved meanwhile (1.154.33), a delete with it; a move as it is."""
        store = self.store
        self.quick()
        self.breaks()
        for n in range(40):
            store.put_many([(f"sim:{i}", {"n": n, "i": i}) for i in range(50)])
            store.delete_keys(["sim:7"])
        store.replace(["sim:8"], [("sim:8#1", {"n": 39, "i": 8})])
        self.refused()
        with store.lock:
            waits = [(len(rows), rows[0][1] is None) for _, rows in store.queue]
        self.assertEqual(waits, [(49, False), (1, True), (2, True)])
        self.works()
        self.settled()
        self.assertEqual(self.disk(), {("sim:8#1" if i == 8 else f"sim:{i}"): {"n": 39, "i": i} for i in range(50) if i != 7})

    def test_the_disk_failing_in_the_middle_of_the_records_one_by_one(self):
        """The batch taken apart for a record's sake, and the disk failing then, at whichever of them — a delete too, which is not lost for it:
        nothing of it written, nothing set aside, all of it tried again."""
        store, real, calls = self.store, m.Store._apply, []
        kinds = {"a put": [("a", 1)], "the bad one": [(BAD, 3)], "a delete": [("old", None)], "a move's delete": [("mv", None)], "a move's new record": [("mv#1", 1)]}
        for what, failing in kinds.items():
            with self.subTest(what):
                store.replace([BAD, "a", "mv#1"], [("old", 0), ("mv", 1)])
                self.settled()
                calls.clear()

                def once(conn, rows):
                    if [(key, text if text is None else json.loads(text)) for key, text in rows] == failing and not calls:
                        calls.append(what)
                        raise sqlite3.OperationalError("disk I/O error")
                    real(conn, rows)
                hold = threading.Event()
                store._apply = lambda conn, rows: (hold.wait(5), once(conn, rows))
                store.put("busy", 1)
                time.sleep(0.02)  # (the writer at it: what follows goes in one batch, behind)
                store.put_many([("a", 1), (BAD, 3)])
                store.delete_keys(["old"])
                store.replace(["mv"], [("mv#1", 1)])
                store._apply = once
                hold.set()
                deadline = _mono() + 5
                while not store.write_error:
                    self.assertLess(_mono(), deadline)
                    time.sleep(0.001)
                self.assertEqual((self.disk(), store.aside_rows()), ({"old": 0, "mv": 1, "busy": 1}, {}))
                self.assertTrue(store.reached(store.mark(), 5.0, ("a",)))
                self.assertEqual((self.disk(), list(store.aside_rows()), calls), ({"a": 1, "mv#1": 1, "busy": 1}, [BAD], [what]))
                self.assertFalse(store.writer_conn.in_transaction)
                del store._apply

    def test_how_long_a_write_has_waited(self):
        store = self.store
        self.assertEqual(store.behind_s(), 0.0)
        go = threading.Event()
        real = m.Store._apply

        def slow(conn, rows):
            go.wait(5)
            real(conn, rows)
        store._apply = slow
        store.put("a", 1)
        gone[0] += 40
        store.put("b", 1)
        self.assertGreaterEqual(store.behind_s(), 40.0, "a writer that hangs says no error: its time does")
        self.assertLess(store.behind_s(), 45.0)
        go.set()
        self.written()
        self.assertEqual(store.behind_s(), 0.0)
        # ...the batch before it written, the one queued meanwhile hanging: counted from when that one was queued at the earliest
        go.clear()
        store.put("a", 2)
        first = store.mark()
        time.sleep(0.05)
        store.put("b", 2)
        hang = threading.Event()

        def second(conn, rows):
            if ("b", "2") in rows:
                hang.wait(5)
            real(conn, rows)
        store._apply = second
        go.set()
        self.assertTrue(store.reached(first, 5.0))
        gone[0] += 40
        self.assertGreaterEqual(store.behind_s(), 40.0, "the one behind it is not on disk")
        hang.set()
        self.written()
        self.assertEqual(store.behind_s(), 0.0)

    def test_the_stop_with_a_record_aside(self):
        self.store.put_many([("a", 1), (BAD, 1)])
        self.written()
        began = _mono()
        self.store.close()
        self.assertLess(_mono() - began, 2.0)
        self.assertFalse(self.store.writer.is_alive())
        self.store = m.Store(self.path)
        self.assertEqual(self.store.keys(""), ["a"])


class Bots(unittest.IsolatedAsyncioTestCase):
    maxDiff = None

    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = str(pathlib.Path(self.dir.name) / "bot.db")
        made = T["make_bot"](ADMIN_USER_ID=str(ADMIN), LIVE_NOTIFY="off", PREOPEN_15M="off", RULE_TAKER="off", SIM_WAYS="maker")
        self.sent: list[str] = []
        self.down = False

        class Chat:
            async def send(_, chat, thread, text, reply_markup=None, parse_mode=None):
                if self.down:
                    raise m.RemoteError("Telegram: Bad Gateway")
                text.encode("utf-8")
                self.sent.append(text)
        self.store = m.Store(self.path)
        self.addCleanup(self.store.close)
        self.bot = bot = L.LiveBot(made.config, self.store, made.market, Chat())
        bot.live.api, bot.live.chain = made.live.api, made.live.chain
        bot.live.api.markets["101"] = T["market_json"]("101")
        bot.live_market_filter = False
        bot.sim_markets = lambda now: T["world"]["markets"]
        await bot.live_prepare()
        assert bot.live.ready, bot.live.not_ready_why
        self.addCleanup(L.orders_shut, "")

    def written(self) -> None:
        self.assertTrue(self.store.reached(self.store.mark(), 5.0, ()))

    async def look(self, seconds: float = 30.0) -> list[str]:
        """``seconds`` go by, then one look of the watchdog: what it told."""
        gone[0] += seconds
        self.bot.market.now += int(seconds * 1000)
        self.bot.live_synced_at = self.bot.market.now  # (the trader's own parts: in order)
        self.bot.reference_state["模拟交易"] = {"ok_at": time.time(), "error": ""}
        before = len(self.sent)
        self.bot.stall_watch(self.bot.market.now_ms())
        await self.bot.drain_deliveries()
        return [t for t in self.sent[before:] if t.startswith(("⚠️", "✅"))]

    async def failing(self) -> None:
        def broken(conn, rows):
            raise sqlite3.OperationalError("database or disk is full")
        self.store._apply = broken
        self.store.put("x", 1)
        for _ in range(500):
            if self.store.write_error:
                return
            await asyncio.sleep(0.01)
        self.fail("the writer did not fail")

    async def test_a_database_that_takes_nothing_is_told_within_a_minute(self):
        self.assertEqual(await self.look(), [])
        await self.failing()
        self.assertEqual(await self.look(20), [], "20 s: not yet")
        said = await self.look(15)
        self.assertEqual(len(said), 1, said)
        self.assertTrue(said[0].startswith("⚠️ 机器人的数据库已经 1 分钟写不进（OperationalError: database or disk is full）。"), said[0])
        self.assertIn("重启或重新部署会丢", said[0])
        for _ in range(10):
            self.assertEqual(await self.look(), [], "once, not at every look")
        self.assertEqual(len(await self.look(3600)), 1, "and again an hour on")
        del self.store._apply
        self.written()
        said = await self.look()
        self.assertEqual(len(said), 1, said)
        self.assertTrue(said[0].startswith("✅ 机器人的数据库又写得进了，之前没写进的都已补写（前后约 1 小时"), said[0])
        self.assertEqual(await self.look(), [])
        self.assertEqual(on_disk(self.path)["x"], 1)

    async def test_a_record_set_aside_is_told_once(self):
        self.assertEqual(await self.look(), [])
        self.store.put_many([("a", 1), (BAD, 1)])
        self.written()
        self.assertEqual(await self.look(20), [])
        said = await self.look(15)
        self.assertEqual(len(said), 1, said)
        self.assertTrue(said[0].startswith("⚠️ 有 1 条记录写不进数据库，已单独放着，别的照常写入：notice:\\ud83d:1（名字里有存不下的字"), said[0])
        for _ in range(4):
            self.assertEqual(await self.look(3700), [], "it stays so until the restart: not said again")
        for i in range(4):
            self.store.put(f"seen:{HALF}{i}", 1)  # ...another one is
        self.written()
        said = await self.look(35)
        self.assertEqual(len(said), 1, said)
        self.assertIn("⚠️ 有 5 条记录写不进数据库", said[0])
        self.assertIn(" 等（", said[0])
        self.store.delete_keys([BAD, *(f"seen:{HALF}{i}" for i in range(4))])
        self.written()
        said = await self.look()
        self.assertTrue(len(said) == 1 and said[0].startswith("✅ 之前写不进数据库的记录都写进去了（"), said)

    async def test_said_again_when_no_chat_took_it(self):
        await self.look()
        self.store.put(BAD, 1)
        self.written()
        await self.look(20)
        self.down = True
        self.assertEqual(await self.look(15), [])
        self.down = False
        self.assertEqual(len(await self.look()), 1)
        self.assertEqual(await self.look(3700), [])

    async def test_a_pause_and_a_setting_are_not_told_of_anothers_record(self):
        self.store.put(BAD, 1)
        self.written()
        self.assertNotIn("还没写进数据库", await self.bot.live_action("pause", ["要停"], self.bot.market.now_ms()))
        self.assertEqual(await self.bot.control_durable(), "")
        result = await self.bot.control_action({"action": "set", "values": {"LIVE_NOTIFY": "on"}})
        self.assertTrue(result["ok"], result)
        self.assertEqual(on_disk(self.path)["live:paused"]["why"], "要停")
        self.assertEqual(on_disk(self.path)["control:env"], {"LIVE_NOTIFY": "on"})
        # ...and of its own it is
        self.store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 400)
        self.assertIn("还没写进数据库（记录 live:paused 本身写不进：太长", await self.bot.live_action("pause", ["长" * 500], self.bot.market.now_ms()))
        self.assertTrue(self.bot.live_paused(), "in force all the same")
        stop = await self.bot.live_control("stop", {})
        self.assertNotIn("还没写进数据库", stop["message"], "the stop's own record is short")
        self.store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 30)
        stop = await self.bot.live_control("stop", {})
        self.assertTrue(not stop["ok"] and "还没写进数据库（记录 live:paused 本身写不进：太长" in stop["message"], stop)

    async def test_the_stop_says_what_is_not_on_disk(self):
        """The process's last words on the database name the record, not a writer that did not answer."""
        class Market(m.Binance):
            def now_ms(self): return int(time.time() * 1000)
            async def sync_clock(self): pass
            async def prices(self): return {"UNITREEUSDT": {"symbol": "UNITREEUSDT", "price": "73.13", "time": self.now_ms()}}
            async def get(self, path, **p): return []

        class Tg:
            async def call(self, method, payload=None, timeout=15):
                if method == "getUpdates":
                    await asyncio.sleep(0.2)
                return {"getWebhookInfo": {"url": ""}, "getMe": {"username": "Bot"}, "getUpdates": []}.get(method, True)

            async def send(self, *a, **k): pass
        cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": str(ADMIN), "SYMBOLS": "UNITREEUSDT", "BASELINE_MODE": "manual", "HSI_FUTURES": "off",
                                 "KOSPI_INDEX": "off", "SSE_INDEX": "off", "PREDICT": "off", "BNB_TOUCH": "off", "SIM": "off", "PROBABILITY": "off", "WEB": "off"})
        path = str(pathlib.Path(self.dir.name) / "stop.db")
        store = m.Store(path)
        self.addCleanup(store.close)
        bot = m.Bot(cfg, store, Market(cfg), Tg())
        with self.assertLogs(m.LOG, "WARNING") as logs:
            runner = asyncio.create_task(bot.run())
            await asyncio.sleep(0.3)
            store.put_many([(BAD, 1), ("last", 2)])
            bot.stopping.set()
            await asyncio.wait_for(runner, 20)
        said = [r.getMessage() for r in logs.records if r.getMessage().startswith("停止时还有内容没写进数据库")]
        self.assertEqual(said, [f"停止时还有内容没写进数据库（最多等 {m.SHUTDOWN_FLUSH_SECONDS:.0f} 秒）：记录 notice:\\ud83d:1 本身写不进：名字里有存不下的字，比如半个表情符号"])
        self.assertEqual(on_disk(path)["last"], 2)

    async def test_a_redemption_goes_out_beside_anothers_record_and_not_without_its_own_note(self):
        """The transaction's hash is on disk before it is sent (live_redeem_pass): another's record set aside does not hold it back."""
        bot, raw = self.bot, {**T["market_json"]("500", status="RESOLVED"), "conditionId": "0x" + f"{500:064x}"}
        raw["outcomes"] = [{**o, "status": "WON" if o["indexSet"] == 1 else "LOST"} for o in raw["outcomes"]]

        class Node(L.Chain):  # the real chain client over a node that takes every transaction and mines it at once
            def __init__(self, wallet):
                super().__init__("https://rpc.invalid", wallet)
                self.sent = []

            async def rpc(self, method, params):
                if method == "eth_sendRawTransaction":
                    self.sent.append(params[0])
                    return "0x" + f"{len(self.sent):064x}"
                return {"eth_getTransactionCount": "0x1", "eth_gasPrice": "0x3b9aca00", "eth_estimateGas": "0x5208", "eth_getBalance": hex(10 ** 17),
                        "eth_call": "0x" + "0" * 63 + "1", "eth_getTransactionReceipt": {"blockNumber": "0x10", "status": "0x1"}}[method]
        bot.live.api.markets["500"] = raw
        bot.live.api.positions_rows = [{"id": "p500:1", "market": {"id": 500, "title": "window 500"}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(10 ** 19)}]
        NOW = bot.market.now_ms()
        node = bot.live.chain = Node(bot.live.wallet)
        self.store.put(BAD, 1)
        self.written()
        self.store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 60)  # (its own note is longer)
        self.assertEqual((await bot.live_redeem(NOW), node.sent), ([], []))
        self.assertIn(f"领取记录没写进数据库（记录 {bot.REDEEM_SENT}500:1 本身写不进：太长", bot.live_redeem_errors["live:redeemed:500:1"])
        self.store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
        bot.live_redeem_failed.clear()
        await bot.live_redeem(NOW + 60_000)
        self.assertEqual(len(node.sent), 1)
        self.assertTrue(self.store.get("live:redeemed:500:1")["tx"])
        self.assertEqual(list(self.store.aside_rows()), [BAD])

    async def test_the_orders_go_out_beside_anothers_record_and_not_without_their_own(self):
        """A real order waits for its own record (its hash on disk before the request): one set aside elsewhere does not hold it back."""
        self.store.put(BAD, 1)
        self.written()
        hsi, NOW = T["hsi"], self.bot.market.now_ms()
        await T["step"](self.bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
        self.assertEqual([t["live"]["state"] for t in self.bot.sim_trades().values()], ["open"])
        self.assertEqual([c for c, _ in self.bot.live.api.calls].count("create"), 1)

    async def test_an_order_whose_own_record_does_not_go_in_is_not_sent(self):
        self.store.flush(5.0)
        self.store.writer_conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 700)  # (a trade's record is longer)
        hsi, NOW = T["hsi"], self.bot.market.now_ms()
        await T["step"](self.bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
        self.assertNotIn("create", [c for c, _ in self.bot.live.api.calls])
        trade = next(iter(self.bot.sim_trades().values()))
        self.assertIn("本身写不进：太长", json.dumps(trade, ensure_ascii=False))


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    if result.wasSuccessful():
        print("STORE_ASIDE_OK")
    sys.exit(not result.wasSuccessful())
