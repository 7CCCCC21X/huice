"""1.155.43 — the pre-open mode on a file that cannot be written, and a mode that ended by itself (a whole-project audit, P2-010).

Every write of the ledger raised on to its caller, and from the cancellation loop that ended the mode: one write that failed, once (a
full disk, an I/O error, a lock), withdrew every order on the book, and nothing started the mode again before the next deploy or saved
setting. Now:
- what has happened already — an order answered, withdrawn, filled, settled — stands whatever the file does (Ledger.keep, drop, move;
  Controller.keep): the orders rest and are withdrawn at their time as ever, and the records go into the file with the next write that
  can (catch_up; the cancellation loop tries again on its own: write_again);
- nothing new goes out meanwhile (hold): no order without its record on disk (place_pair's first save raises as before);
- a mode that ended by itself is started again: 45 seconds on, twice as long for each end before it within the hour, ten minutes at
  the most (LiveBot.preopen_crash_wait);
- an operator's pause or resume the file did not take is written with the records owed, and goes with the mode to its next controller
  (Ledger.owed, LiveBot.preopen_owed): a mode started again by itself does not quote past it. A loss line's trip the same;
- a file another program holds locked stands the bot still once, not at every write (Ledger.patience).

1.155.46 (the tenth outside review):
- P1-001: the records the file did not take stayed behind with the controller a saved setting replaced: the next one read the file's
  older copies — a loss of $9.80 stood at −$4.90 for good, and with the day's line raised it quoted on. They go over now, deletes and
  new keys with them (Ledger.left, inherit; LiveBot.preopen_unsaved), count while no controller can be made (preopen_file_rows), and a
  mode switched off ends once they are written;
- P1-005: the first write refused for a lock waited sqlite3's 5 seconds out, a withdrawal at its cancel time behind it. 50 ms now, one
  write asked for between the file's tries (Controller.asks), a lock told once it has lasted those 5 seconds.
- two independent readers of that: a stop, a pause or a resume that met a lock of a moment answered 没写进数据库, the stop as one that
  failed (LiveBot.preopen_pause_kept looks again as the command ends); a text with half a character in it (JSON's \\ud83d alone) was refused by
  the file for good, and handed on to the next controller it left one attached that never ran (preopen.stored, LiveBot.preopen_start).

The file here refuses writes as a real one does (PRAGMA query_only: SQLite's own error at the statement, the reads go on).

Run: python tests/test_ledger_writes.py
"""
import asyncio
import copy
import inspect
import json
import pathlib
import re
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401
import live as L
import main as m
import preopen as P
import test_preopen as tp  # (its fakes: the controller, the API, a market)

NOW = tp.NOW  # 2026-11-06 09:00 Beijing, a Friday
MIN = 60_000
WHY = "attempt to write a readonly database"
ENV = {"PREOPEN_MARKETS": "btc", "PREOPEN_AHEAD_MINUTES": "1440", "PREOPEN_SHARES": "10"}


def refuse(ctl, on: bool = True) -> None:
    """The ledger's file refuses every write from now (or takes them again)."""
    ctl.ledger.conn.execute(f"PRAGMA query_only={'ON' if on else 'OFF'}")


def on_file(ctl) -> dict:
    return {slug: json.loads(body) for slug, body in ctl.ledger.conn.execute("SELECT slug, body FROM pairs")}


def gist(rows: dict) -> dict:
    """What a record is about: its phase, its orders' states, ids and fills, its accounting (a look's time is kept in memory alone)."""
    return {slug: (row["phase"], row.get("accounted"), row.get("pnl"), row.get("level"), row.get("attempt"),
                   {side: (o["state"], o.get("id"), o.get("filled")) for side, o in row["orders"].items()}) for slug, row in rows.items()}


def resting(api) -> int:
    return sum(1 for r in api.rows.values() if r["status"] == "OPEN")


async def until(cond, timeout: float = 5.0) -> None:
    for _ in range(int(timeout / 0.01)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"waited {timeout:g}s")


async def finish(ctl) -> None:
    for task in ctl.settling.values():
        task.cancel()
    await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
    ctl.ledger.close()


def windows(n: int) -> list[dict]:
    return [tp.market(at=NOW + k * 15 * MIN, mid=200 + k) for k in range(1, n + 1)]


async def book(folder: str, n: int = 3, **env):
    """``n`` BTC windows quoted, two orders each resting, the ledger a file of its own; one more window known, not listed yet (a running
    mode does not find it: a test places it itself)."""
    markets = windows(n + 1)
    ctl, api, clock = tp.controller(markets, **{**ENV, "PREOPEN_DB": str(pathlib.Path(folder) / "x.preopen.sqlite3"), **env})
    api.unlisted.add(markets[n]["categorySlug"])
    pairs = []
    for mk in markets[:n]:
        c = P.candidate(mk, NOW, ctl.owner.config, ctl.settings)
        assert await ctl.place_pair(c) == "", c["slug"]
        pairs.append(ctl.ledger.rows[c["slug"]])
    assert resting(api) == 2 * n and gist(on_file(ctl)) == gist(ctl.ledger.rows)
    return ctl, api, clock, pairs, P.candidate(markets[n], NOW, ctl.owner.config, ctl.settings)


def bot_with(ctl, factory=None) -> L.LiveBot:
    bot = L.LiveBot.__new__(L.LiveBot)
    bot.notes, bot.errors = [], []
    bot.config, bot.stopping, bot.market = ctl.owner.config, ctl.owner.stopping, ctl.owner.market
    bot.preopen, bot.preopen_task, bot.preopen_lock = None, None, asyncio.Lock()
    bot.preopen_factory = factory or (lambda owner: ctl)
    bot.live_notify = lambda text, key="": bot.notes.append((key, text))
    bot.live_note_error = bot.errors.append
    return bot


def again(ctl, api, clock, bot=None, **env):
    """The next controller on the same file, the same Predict: with ``bot``, in the same process, which has what the last one's file did
    not take (LiveBot.preopen_unsaved); without, after a restart of the whole bot."""
    new, _, _ = tp.controller(list(api.markets.values()), unsaved=bot.preopen_unsaved if bot else None,
                              **{**ENV, "PREOPEN_DB": ctl.owner.config.preopen.db, **env})
    new.api = new.cancel_api = api
    api.ctl = new
    new.owner.market.now_ms = lambda: clock.ms
    return new


class Running:
    """A clock that runs (a test's own stands still)."""
    def __init__(self):
        self.began = time.monotonic()

    @property
    def ms(self) -> int:
        return NOW + int((time.monotonic() - self.began) * 1000)


class LedgerWrites(unittest.IsolatedAsyncioTestCase):
    # --- the file refuses ------------------------------------------------------------------------------------------------------
    async def test_a_refused_write_withdraws_nothing_and_ends_nothing(self):
        """The audit's own case, the mode's loops running: the file refuses as the soonest window reaches its cancel time."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, fourth = await book(folder)
            bot = bot_with(ctl)
            bot.preopen_start()
            await asyncio.sleep(0.2)
            self.assertFalse(bot.preopen_task.done())
            refuse(ctl)
            first = pairs[0]
            clock.ms = first["cancel_ms"]
            await until(lambda: resting(api) == 4)
            self.assertEqual(sorted(api.removed), sorted(o["id"] for o in first["orders"].values()), "that window's two orders, on time — no other's")
            await asyncio.sleep(1.2)  # (two more turns of the loop)
            self.assertFalse(bot.preopen_task.done(), bot.preopen_task)
            self.assertEqual((resting(api), ctl.alive, [n for n in bot.notes if n[0] == "preopen:crash"]), (4, True, []))
            # what happened stands in memory, the file behind it
            self.assertNotEqual(first["phase"], "active")
            self.assertEqual(on_file(ctl)[first["slug"]]["phase"], "active")
            self.assertIn(first["slug"], ctl.ledger.unsaved)
            # nothing new goes out, and the status says why
            self.assertEqual(ctl.hold(), f"记录写不进数据库（{WHY}），写得进去就继续")
            sent = len(api.sent)
            self.assertEqual((await ctl.place_pair(fourth), len(api.sent)), ("held", sent))
            self.assertNotIn(fourth["slug"], ctl.ledger.rows)
            clock.ms += 7_000
            text = ctl.status()
            self.assertRegex(text, rf"⚠️ 记录写不进数据库：已 [7-9] 秒（{WHY}），\d 条记录的改动等着补记。挂着的单留着、到点照撤，先不挂新的（没有记录就不发单）；写得进去后自动补记、接着挂")
            self.assertIn(f"暂不新挂：记录写不进数据库（{WHY}），写得进去就继续", text)
            self.assertEqual(ctl.error, f"记录写不进数据库（{WHY}）：挂着的单留着、撤单照常，先不挂新的，写得进去时自动补记")
            self.assertEqual(ctl.blocked(), "", "not a stop: the listings and the account are read all the same")
            # it takes writes again: the loop writes what it owes by itself, and the next window is quoted
            refuse(ctl, False)
            clock.ms += P.WRITE_RETRY_MAX_MS
            await until(lambda: not ctl.unwritten_ms)
            ctl.account_at = clock.ms  # (the clock jumped: its next snapshot is due)
            self.assertEqual((ctl.ledger.unsaved, ctl.unwritten_why, ctl.hold(), ctl.unwritten_text(clock.ms)), ({}, "", "", ""))
            self.assertEqual(gist(on_file(ctl))[first["slug"]], gist(ctl.ledger.rows)[first["slug"]])
            self.assertNotIn("记录写不进数据库：已", ctl.status())
            self.assertEqual((await ctl.place_pair(fourth), len(api.sent)), ("", sent + 2))
            await bot.preopen_stop("end", keep=True)

    async def test_one_write_that_failed_once(self):
        """A single failure (a lock, an I/O error that passes): the loop's next turn writes it, nothing withdrawn."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            real, left = ctl.ledger.save_many, [1]

            def flaky(rows):
                if rows and left[0]:
                    left[0] -= 1
                    raise P.sqlite3.OperationalError("database is locked")
                real(rows)
            ctl.ledger.save_many = flaky
            self.assertFalse(ctl.keep([pairs[0]]))
            self.assertEqual((ctl.unwritten_ms, ctl.unwritten_why, list(ctl.ledger.unsaved)), (clock.ms, "database is locked", [pairs[0]["slug"]]))
            pairs[0]["reason"] = "改过的"  # (what memory holds when it is written, not what it held when it failed)
            ctl.write_again(clock.ms + P.WRITE_RETRY_MS - 1)
            self.assertTrue(ctl.unwritten_ms, "not before its time")
            ctl.write_again(clock.ms + P.WRITE_RETRY_MS)
            self.assertEqual((ctl.unwritten_ms, ctl.ledger.unsaved, on_file(ctl)[pairs[0]["slug"]]["reason"]), (0, {}, "改过的"))
            self.assertEqual(resting(api), 6)
            await finish(ctl)

    async def test_the_loop_writes_what_is_owed_by_itself(self):
        """No other write of the mode comes meanwhile: the cancellation loop's own turn puts the record down."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            bot = bot_with(ctl)
            bot.preopen_start()
            await asyncio.sleep(0.2)
            refuse(ctl)
            pairs[2]["reason"] = "改过的"
            self.assertFalse(ctl.keep(pairs[2]))
            ctl.keep = lambda rows=(): True  # (every other write goes through it)
            refuse(ctl, False)
            clock.ms += P.WRITE_RETRY_MS
            await until(lambda: not ctl.unwritten_ms)
            self.assertEqual((ctl.ledger.unsaved, on_file(ctl)[pairs[2]["slug"]]["reason"], resting(api)), ({}, "改过的", 6))
            await bot.preopen_stop("end", keep=True)

    async def test_a_write_that_gets_through_does_not_hide_what_is_still_owed(self):
        """One record's write failed, another record's change (a key, a delete) goes through before the next try: the first is still owed,
        so the mode still waits and still tries."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            refuse(ctl)
            pairs[0]["reason"] = "欠着的"
            self.assertFalse(ctl.keep(pairs[0]))
            refuse(ctl, False)
            slug = pairs[2]["slug"]
            ctl.wrote(ctl.ledger.move([(slug, slug + "@0")]))
            self.assertEqual((slug in on_file(ctl), slug + "@0" in on_file(ctl)), (False, True))
            ctl.wrote(ctl.ledger.drop(slug + "@0"))
            self.assertEqual((sorted(on_file(ctl)), on_file(ctl)[pairs[0]["slug"]].get("reason")), (sorted(x["slug"] for x in pairs[:2]), None))
            self.assertEqual((list(ctl.ledger.unsaved), ctl.unwritten_ms), ([pairs[0]["slug"]], clock.ms))
            self.assertEqual(ctl.hold(), f"记录写不进数据库（{WHY}），写得进去就继续")
            ctl.write_again(clock.ms + P.WRITE_RETRY_MS)
            self.assertEqual((ctl.unwritten_ms, ctl.ledger.unsaved, on_file(ctl)[pairs[0]["slug"]]["reason"]), (0, {}, "欠着的"))
            await finish(ctl)

    async def test_a_record_dropped_on_a_file_that_refuses(self):
        """Out of memory whole (its hash answers for nothing any more), and owed: the row leaves the file with the next write."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            slug, digest = pairs[2]["slug"], pairs[2]["orders"]["up"]["hash"]
            self.assertEqual(ctl.ledger.by_hash[digest], slug)
            refuse(ctl)
            error = ctl.ledger.drop(slug)
            self.assertIn(WHY, str(error))
            self.assertEqual((slug in ctl.ledger.rows, slug in ctl.ledger.seq, ctl.ledger.by_hash.get(digest), dict(ctl.ledger.unsaved)), (False, False, None, {slug: None}))
            self.assertIn(slug, on_file(ctl))
            self.assertIn(WHY, str(ctl.ledger.drop("nobody's")))  # (a key memory does not hold: owed all the same, the file may)
            refuse(ctl, False)
            self.assertTrue(ctl.keep())
            self.assertEqual((sorted(on_file(ctl)), ctl.ledger.unsaved), (sorted(x["slug"] for x in pairs[:2]), {}))
            # the mode's own, the first write the file refuses: known as any other's — nothing new meanwhile, and tried again
            refuse(ctl)
            self.assertEqual((ctl.unwritten_ms, ctl.hold()), (0, ""))
            ctl.drop(pairs[1]["slug"])
            self.assertEqual((ctl.unwritten_ms, ctl.hold()), (clock.ms, f"记录写不进数据库（{WHY}），写得进去就继续"))
            refuse(ctl, False)
            clock.ms += P.WRITE_RETRY_MS
            ctl.write_again(clock.ms)
            self.assertEqual((ctl.unwritten_ms, ctl.hold(), list(on_file(ctl))), (0, "", [pairs[0]["slug"]]))
            await finish(ctl)

    async def test_the_tries_grow_apart(self):
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            refuse(ctl)
            self.assertFalse(ctl.keep(pairs[0]))
            began, tries, plain = clock.ms, [], ctl.ledger.catch_up
            ctl.ledger.catch_up = lambda: (tries.append((clock.ms - began) / 1000), plain())[1]
            for _ in range(120):  # a minute of the loop's turns
                clock.ms += 500
                ctl.write_again(clock.ms)
            self.assertEqual(tries, [0.5, 1.5, 3.5, 7.5, 15.5, 25.5, 35.5, 45.5, 55.5])
            self.assertEqual(ctl.unwritten_ms, began, "since the first failure")
            # any other write that succeeds writes what is owed with it: no try of its own is waited for
            refuse(ctl, False)
            pairs[0]["reason"] = "一"
            pairs[1]["reason"] = "二"
            self.assertTrue(ctl.keep(pairs[1]))
            self.assertEqual((ctl.unwritten_ms, [on_file(ctl)[x["slug"]].get("reason") for x in pairs[:2]]), (0, ["一", "二"]))
            # ...and the next trouble starts from the short wait again
            refuse(ctl)
            ctl.keep(pairs[2])
            self.assertEqual(ctl.write_again_ms - clock.ms, P.WRITE_RETRY_MS)
            refuse(ctl, False)
            await finish(ctl)

    async def test_no_order_goes_out_without_its_record(self):
        """The one write that stays strict: a pair's first. Refused: nothing sent, the rest held till the file takes a value of the
        ledger's own; an empty write (a snapshot with nothing new) says nothing of the file."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, fourth = await book(folder)
            refuse(ctl)
            sent = len(api.sent)
            with self.assertRaises(P.sqlite3.OperationalError):
                await ctl.place_pair(fourth)
            self.assertEqual((len(api.sent), fourth["slug"] in ctl.ledger.rows, ctl.ledger.unsaved), (sent, False, {}))
            self.assertEqual(ctl.hold(), f"记录写不进数据库（{WHY}），写得进去就继续")
            self.assertRegex(ctl.unwritten_text(clock.ms), rf"^⚠️ 记录写不进数据库：已 0 秒（{WHY}）。挂着的单留着")
            self.assertTrue(ctl.keep([]) and ctl.keep())
            await ctl.account()  # (a snapshot with nothing new: its empty write)
            self.assertTrue(ctl.unwritten_ms and ctl.hold(), "nothing was written: nothing is known of the file")
            api.unlisted.clear()
            await ctl.discover()  # (the window listed: put in the queue, no record of it stepping aside — no write either)
            self.assertEqual((ctl.queue.qsize(), bool(ctl.unwritten_ms)), (1, True))
            ctl.queue.get_nowait(); ctl.queued.clear()
            clock.ms += 1_000
            ctl.write_again(clock.ms)
            self.assertTrue(ctl.unwritten_ms, "asked with a value of its own: refused as well")
            refuse(ctl, False)
            clock.ms += 10_000
            ctl.write_again(clock.ms)
            self.assertEqual((ctl.unwritten_ms, ctl.hold(), ctl.ledger.kept(P.WRITE_PROBE_KEY)), (0, "", clock.ms))
            ctl.account_at = clock.ms
            self.assertEqual((await ctl.place_pair(fourth), len(api.sent)), ("", sent + 2))
            await finish(ctl)

    async def test_an_answer_that_was_not_written_is_read_back_at_the_next_start(self):
        """The two orders are out, and their answers (the ids) could not be written; the process ends before the file takes them.
        The record written before they went out has their hashes: the next start finds the orders by them and withdraws them (a pair
        whose placement it cannot tell finished: withdrawn for free and quoted again, as after any such stop)."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, fourth = await book(folder)
            plain = api.create_order

            async def then_refuse(body):
                refuse(ctl)
                return await plain(body)
            api.create_order = then_refuse
            self.assertEqual(await ctl.place_pair(fourth), "")
            pair, kept = ctl.ledger.rows[fourth["slug"]], on_file(ctl)[fourth["slug"]]
            self.assertEqual(({o["state"] for o in pair["orders"].values()}, pair["phase"], list(ctl.ledger.unsaved)), ({"open"}, "active", [fourth["slug"]]))
            self.assertTrue(all(not o.get("id") and o["hash"] for o in kept["orders"].values()), kept)
            api.create_order = plain
            await finish(ctl)  # (gone with its memory)
            new = again(ctl, api, clock)
            new.adopt()
            await new.account()
            taken = new.ledger.rows[fourth["slug"]]
            self.assertEqual(({o.get("id") for o in taken["orders"].values()}, taken["phase"], taken.get("free")), ({"7", "8"}, "closing", True))
            await new.remove_pairs([taken], patient=True)
            self.assertEqual(({api.rows[o["hash"]]["status"] for o in taken["orders"].values()}, resting(api), len(api.sent)), ({"CANCELLED"}, 6, 8))
            await finish(new)

    async def test_a_pair_of_which_nothing_went_out_leaves_the_records(self):
        """Both requests refused by the rate limiter, and the file refuses to forget the record: out of memory at once (the window is
        quoted again), out of the file with the next write."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, fourth = await book(folder)
            plain = api.create_order

            async def limited(body):
                refuse(ctl)
                raise m.RemoteError("HTTP 429: Too Many Requests")
            api.create_order = limited
            with self.assertLogs(P.LOG, "WARNING") as log:
                self.assertEqual(await ctl.place_pair(fourth), "")
            self.assertTrue(any("没有发出：" in line and "429" in line for line in log.output), log.output)
            self.assertEqual((fourth["slug"] in ctl.ledger.rows, fourth["slug"] in on_file(ctl), list(ctl.ledger.unsaved)), (False, True, [fourth["slug"]]))
            self.assertEqual(ctl.ledger.holder(on_file(ctl)[fourth["slug"]]["orders"]["up"]["hash"]), None)
            self.assertTrue(ctl.hold().startswith("记录写不进数据库"))
            refuse(ctl, False)
            clock.ms += 1_000
            ctl.write_again(clock.ms)
            self.assertEqual((ctl.unwritten_ms, sorted(on_file(ctl))), (0, sorted(x["slug"] for x in pairs)))
            api.create_order = plain
            self.assertEqual(await ctl.place_pair(fourth), "")
            self.assertEqual(sorted(on_file(ctl)), sorted(ctl.ledger.rows))
            await finish(ctl)

    async def test_levels_change_places_on_a_file_that_refuses(self):
        """A start under a changed ladder (relevel, adopt), and a withdrawn window quoted again (enqueue): the records take their new
        keys in memory, the orders rest on, and the file follows."""
        start = NOW + 15 * MIN
        window = f"btc-updown-15m-{start // 1000}"
        env = {**ENV, "PREOPEN_DEEP_AHEAD_MINUTES": "0", "PREOPEN_AHEAD_MINUTES": "60"}
        with tempfile.TemporaryDirectory() as folder:
            db = {"PREOPEN_DB": str(pathlib.Path(folder) / "x.preopen.sqlite3")}
            ctl, api, clock = tp.controller([tp.market(at=start)], **{**env, "PREOPEN_LEVELS": "48x20,46x40"}, **db)

            async def quote(c) -> int:
                await c.discover()
                clock.ms += P.FRESH_DEEP_WAIT_MS
                c.unpark()
                c.account_at = clock.ms
                got = [c.queue.get_nowait()[2] for _ in range(c.queue.qsize())]
                for each in got:
                    self.assertEqual(await c.place_pair(each), "", each["slug"])
                return len(got)
            self.assertEqual(await quote(ctl), 3)
            before = gist(ctl.ledger.rows)
            await finish(ctl)
            new = again(ctl, api, clock, **{**env, "PREOPEN_LEVELS": "48x20,47x30,46x40"})
            refuse(new)
            new.adopt()
            self.assertEqual((sorted(new.ledger.rows), new.relevelled, new.resumed), ([window, window + "#1", window + "#3"], 1, 3))
            self.assertEqual((sorted(on_file(new)), resting(api)), ([window, window + "#1", window + "#2"], 6), "the file as it was, the orders resting")
            self.assertEqual(sorted(new.ledger.unsaved), [window + "#2", window + "#3"])
            moved = new.ledger.rows[window + "#3"]
            self.assertEqual((moved["slug"], moved["level"], gist({"x": moved})["x"][5]), (window + "#3", 3, before[window + "#2"][5]))
            refuse(new, False)
            clock.ms += 1_000
            new.write_again(clock.ms)
            self.assertEqual((new.unwritten_ms, gist(on_file(new))), (0, gist(new.ledger.rows)))
            # withdrawn for free and read to the end: quoted again under the next attempt, its old records stepping aside
            await new.cancel_many(list(new.ledger.rows.values()), "暂停", free=True)
            await asyncio.gather(*new.settling.values(), return_exceptions=True)
            clock.ms = max(int(x.get("retry_ms") or 0) for x in new.ledger.rows.values())
            for x in new.ledger.pending():
                new.bookkeep(x)
                new.launch_reconcile(x)
            await asyncio.gather(*new.settling.values(), return_exceptions=True)
            self.assertEqual({x["phase"] for x in new.ledger.rows.values()}, {"closed"})
            refuse(new)
            await new.discover()
            aside = [window + "#1@0", window + "#3@0", window + "@0"]
            self.assertEqual((sorted(new.ledger.rows), new.requoted, new.queue.qsize()), (aside, 3, 4))
            self.assertEqual(sorted(on_file(new)), [window, window + "#1", window + "#3"])
            refuse(new, False)
            clock.ms += 1_000
            new.write_again(clock.ms)
            self.assertEqual(gist(on_file(new)), gist(new.ledger.rows))
            await finish(new)

    async def test_fills_and_results_are_booked_and_written_later(self):
        """The account's snapshot shows a fill, and the window's result comes, while the file refuses: in the day's figures at once (the
        loss lines judge by them), the snapshot counted as read — and all of it in the file once it takes writes."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            first = pairs[0]
            for row in api.rows.values():
                row["order"].update(makerAmount=str(int(row["order"].get("makerAmount") or 0)), side=0)
            api.rows[first["orders"]["up"]["hash"]].update(amountFilled=api.rows[first["orders"]["up"]["hash"]]["amount"], status="OPEN")
            refuse(ctl)
            clock.ms += 20_000
            await ctl.account()
            self.assertEqual((first["orders"]["up"]["filled"] > 0, ctl.account_at), (True, clock.ms))
            self.assertEqual(on_file(ctl)[first["slug"]]["orders"]["up"]["filled"], 0.0)
            # the window over, Down: the ten shares lost
            for o in first["orders"].values():
                api.rows[o["hash"]]["status"] = "FILLED" if o is first["orders"]["up"] else "CANCELLED"
            clock.ms = first["cancel_ms"]
            await ctl.cancel_many([first], "到时撤单或真实交易暂停", free=True)
            await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
            clock.ms = P.settle_from(first) + 1
            api.markets[str(first["market_id"])].update(status="RESOLVED", resolution={"name": "Down"})
            await ctl.settle_pair(first)
            self.assertTrue(first.get("accounted"), first)
            self.assertLess(first["pnl"], 0)
            self.assertAlmostEqual(ctl.daily_pnl(), first["pnl"])
            self.assertFalse(on_file(ctl)[first["slug"]].get("accounted"))
            refuse(ctl, False)
            clock.ms += 10_000
            ctl.write_again(clock.ms)
            self.assertEqual(gist(on_file(ctl))[first["slug"]], gist(ctl.ledger.rows)[first["slug"]])
            await finish(ctl)

    async def test_the_last_write_before_the_file_is_closed(self):
        """A mode stopped (a setting saved, a deploy) with changes unwritten: written once more on its way out; a file that still
        refuses is said in the log, and the stop goes on."""
        for back in (True, False):
            with tempfile.TemporaryDirectory() as folder:
                ctl, api, clock, pairs, _ = await book(folder)
                bot = bot_with(ctl)
                bot.preopen_start()
                await asyncio.sleep(0.2)
                refuse(ctl)
                pairs[1]["reason"] = "最后的改动"
                self.assertFalse(ctl.keep(pairs[1]))
                if back:
                    refuse(ctl, False)
                ctl.write_again = lambda now: None  # (the loop's own try is not what is tested here)
                with patch.object(P.LOG, "error") as said:
                    await bot.preopen_stop("设置改变", keep=True)
                self.assertEqual((ctl.alive, resting(api), bot.notes), (False, 6, []), "left resting for the next one")
                self.assertEqual([call.args[0] % call.args[1:] for call in said.call_args_list],
                                 [] if back else [f"开盘前预挂停止：1 条记录的改动没写进数据库（{WHY}）；预挂再启动时接着补记，整个机器人重启的话按 Predict 核对"])
                self.assertEqual(list(bot.preopen_unsaved), [] if back else [pairs[1]["slug"]])
                for owner, has in ((bot, "最后的改动"), (None, "最后的改动" if back else None)):  # the same process; the whole bot restarted
                    new = again(ctl, api, clock, owner)
                    self.assertEqual(new.ledger.rows[pairs[1]["slug"]].get("reason"), has)
                    await finish(new)

    def test_every_write_of_the_mode_but_a_pairs_first_is_kept(self):
        """A write put in later that raises on would end the mode again: the controller writes its records through keep / drop / move,
        and the one save that raises is place_pair's."""
        source = inspect.getsource(P.Controller)
        self.assertEqual(re.findall(r"\bledger\.(save|save_many|delete|rename|rename_many)\b", source), ["save"])
        self.assertIn("self.ledger.save(pair)  # both hashes durable before either POST", inspect.getsource(P.Controller.place_pair))
        self.assertEqual(re.findall(r"preopen\.ledger\.(?:save|save_many|delete|rename|rename_many)\b", inspect.getsource(L)), [])

    async def test_what_is_not_the_files_error_goes_on_as_before(self):
        """A record that cannot be written because of itself (a bug) is no trouble of the file: raised, not noted, not tried for ever."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            pairs[0]["bad"] = object()
            with self.assertRaises(TypeError):
                ctl.keep(pairs[0])
            self.assertEqual((ctl.unwritten_ms, ctl.ledger.unsaved), (0, {}))
            await finish(ctl)

    # --- a mode that ended by itself -------------------------------------------------------------------------------------------
    # --- an operator's pause ---------------------------------------------------------------------------------------------------
    async def test_a_pause_the_file_did_not_take_is_written_with_what_is_owed(self):
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, fourth = await book(folder)
            bot = bot_with(ctl)
            self.assertEqual((bot.preopen_pause_now(ctl), ctl.ledger.pause(), ctl.ledger.owes), ("", True, False), "a file that takes it: as before")
            self.assertEqual((bot.preopen_pause_now(ctl, False), ctl.ledger.pause()), ("", False))
            refuse(ctl)
            self.assertEqual(bot.preopen_pause_now(ctl),
                             f"⚠️ 预挂的暂停没写进数据库（{WHY}）：这次运行里已暂停，写得进去后自动补记；在那之前机器人重启的话，会恢复挂单")
            self.assertEqual((ctl.manual_pause, ctl.ledger.pause(), ctl.ledger.owes, ctl.unwritten_ms), (True, False, True, clock.ms))
            self.assertIn(f"（{WHY}），手动暂停等着补记。", ctl.unwritten_text(clock.ms))
            self.assertFalse(ctl.keep([pairs[0]]))
            self.assertIn("，1 条记录的改动、手动暂停等着补记。", ctl.unwritten_text(clock.ms))
            ctl.write_again(ctl.write_again_ms)
            self.assertEqual((ctl.ledger.owes, ctl.unwritten_ms), (True, clock.ms), "still refused: still owed")
            refuse(ctl, False)
            ctl.write_again(ctl.write_again_ms)
            self.assertEqual((ctl.ledger.pause(), ctl.manual_pause, ctl.ledger.owes, ctl.unwritten_ms), (True, True, False, 0))
            # a resume the same; taken along by the next write of any record as well
            refuse(ctl)
            self.assertEqual(bot.preopen_pause_now(ctl, False),
                             f"⚠️ 预挂的恢复没写进数据库（{WHY}）：这次运行里已恢复，写得进去后自动补记；在那之前机器人重启的话，仍是暂停")
            self.assertEqual((ctl.manual_pause, ctl.ledger.pause()), (False, True))
            self.assertIn("，手动恢复等着补记。", ctl.unwritten_text(clock.ms))
            refuse(ctl, False)
            self.assertTrue(ctl.keep([pairs[1]]))
            self.assertEqual((ctl.ledger.pause(), ctl.ledger.owes, ctl.unwritten_ms), (False, False, 0))
            # paused and resumed while it refuses: the last word is what is written
            refuse(ctl)
            bot.preopen_pause_now(ctl)
            bot.preopen_pause_now(ctl, False)
            refuse(ctl, False)
            ctl.write_again(ctl.write_again_ms)
            self.assertEqual((ctl.ledger.pause(), ctl.ledger.owes), (False, False))
            await finish(ctl)

    async def test_a_pause_stands_when_the_mode_starts_again_by_itself(self):
        """Paused while the file refused, then one of the mode's loops fails: the next controller is paused too — the file has taken
        writes again in between, or refuses still."""
        for taken in (True, False):
            with self.subTest(taken=taken), tempfile.TemporaryDirectory() as folder:
                ctl, api, clock, pairs, fourth = await book(folder)
                made = []

                def factory(owner):
                    made.append(ctl if not made else again(ctl, api, clock))
                    if len(made) > 1 and not taken:
                        refuse(made[-1])
                    return made[-1]
                bot = bot_with(ctl, factory)
                bot.PREOPEN_RETRY_S = 0.05
                bot.preopen_start()
                await asyncio.sleep(0.1)
                refuse(ctl)
                self.assertIn("没写进数据库", bot.preopen_pause_now(ctl))
                await until(lambda: resting(api) == 0)
                if taken:
                    refuse(ctl, False)
                    clock.ms += P.WRITE_RETRY_MAX_MS
                    await until(lambda: not ctl.unwritten_ms)
                    self.assertTrue(ctl.ledger.pause())
                since = ctl.unwritten_ms

                def broken(now):
                    raise RuntimeError("a loop failed")
                ctl.check_loss_stop = broken
                await until(lambda: len(made) == 2 and made[1].alive and made[1].account_at)
                new = made[1]
                self.assertTrue(new.manual_pause)
                self.assertIn("手动暂停", new.blocked())
                self.assertEqual((new.ledger.pause(), new.ledger.owes, new.unwritten_ms), (taken, not taken, since))
                self.assertEqual(bot.preopen_owed, {}, "handed over")
                new.account_at, sent = clock.ms, len(api.sent)
                self.assertEqual((await new.place_pair(fourth), len(api.sent), resting(api)), ("held", sent, 0))
                refuse(new, False)
                clock.ms += P.WRITE_RETRY_MAX_MS
                await until(lambda: not new.unwritten_ms)
                self.assertTrue(new.ledger.pause(), "on file in the end")
                await bot.preopen_stop("end", keep=True)

    async def test_a_word_noted_without_a_controller_is_written_at_its_start(self):
        """/preopen pause while the mode had none (LiveBot.preopen_pause_now): no write had been refused before. In force and on file at
        once; a file that refuses this one is tried again from here on."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            ctl.take_over({"paused": True})
            self.assertEqual((ctl.manual_pause, ctl.ledger.pause(), ctl.ledger.owes, ctl.unwritten_ms), (True, True, False, 0))
            refuse(ctl)
            ctl.take_over({"paused": False})
            self.assertEqual((ctl.manual_pause, ctl.ledger.pause(), ctl.ledger.owes, ctl.unwritten_ms), (False, True, True, clock.ms))
            refuse(ctl, False)
            ctl.write_again(ctl.write_again_ms)
            self.assertEqual((ctl.ledger.pause(), ctl.ledger.owes, ctl.unwritten_ms), (False, False, 0))
            await finish(ctl)

    async def test_a_loss_lines_trip_stands_when_the_mode_starts_again_by_itself(self):
        """The mode's line and a card's trip while the file refuses; an earlier fill settles won and takes both days back over their
        lines (the stops hold: loss_stop, card_stopped). Neither trip was written again, "欠下的改动已补记" or not: the controller made
        after a loop's failure read none and quoted."""
        lines = {"PREOPEN_MAX_DAILY_LOSS_USD": "5", "PREOPEN_CARD_MAX_DAILY_LOSS_USD": "4", "PREOPEN_RECONCILE": "off"}
        for taken in (True, False):
            with self.subTest(taken=taken), tempfile.TemporaryDirectory() as folder:
                ctl, api, clock, pairs, fourth = await book(folder, **lines)
                made = []

                def factory(owner):
                    made.append(ctl if not made else again(ctl, api, clock, owner, **lines))
                    if len(made) > 1 and not taken:
                        refuse(made[-1])
                    return made[-1]

                def settle(pair, pnl):
                    for o in pair["orders"].values():
                        o.update(state="final", filled=0.0)
                    pair.update(phase="closed", accounted=True, accounted_day=ctl.beijing_day(), pnl=pnl, result="Up")
                    ctl.keep(pair)
                bot = bot_with(ctl, factory)
                bot.PREOPEN_RETRY_S = 0.05
                bot.preopen_start()
                await asyncio.sleep(0.1)
                refuse(ctl)
                settle(pairs[0], -6.0)
                await until(lambda: ctl.loss_rec.get("line") and ctl.card_stops)
                self.assertEqual((ctl.ledger.kept(P.LOSS_STOP_KEY), ctl.ledger.kept(P.CARD_STOP_KEY), set(ctl.ledger.owed)),
                                 (None, None, {P.LOSS_STOP_KEY, P.CARD_STOP_KEY}))
                self.assertIn("当日止损的状态、单张卡止损的状态等着补记。", ctl.unwritten_text(clock.ms))
                if taken:
                    refuse(ctl, False)
                    clock.ms += P.WRITE_RETRY_MAX_MS
                    await until(lambda: not ctl.unwritten_ms)
                    self.assertEqual((ctl.ledger.kept(P.LOSS_STOP_KEY)["line"], ctl.ledger.kept(P.CARD_STOP_KEY)["BTC-15M"]["line"], ctl.ledger.owed), (5.0, 4.0, {}))
                settle(pairs[1], 4.0)
                self.assertEqual(ctl.daily_pnl(), -2.0)
                self.assertTrue(ctl.loss_stop().startswith("预挂止损：今天"), ctl.loss_stop())

                def broken(now):
                    raise RuntimeError("a loop failed")
                ctl.check_loss_stop = broken
                await until(lambda: len(made) == 2 and made[1].alive and made[1].account_at)
                new = made[1]
                self.assertEqual((new.loss_rec, new.card_stops, bot.preopen_owed), (ctl.loss_rec, ctl.card_stops, {}))
                self.assertIsNot(new.card_stops, ctl.card_stops)
                self.assertTrue(new.card_stopped("BTC-15M", clock.ms) and new.cards_stopped() == ["BTC 15 分钟"])
                self.assertEqual((new.daily_pnl(), bot.preopen_unsaved), (-2.0, {}), "(1.155.46: the settlements' records with them; it was 0.00 where the file still refused)")
                self.assertTrue(new.withdrawing().startswith("预挂止损：今天"), new.withdrawing())
                new.account_at, sent = clock.ms, len(api.sent)
                await new.place_pair(fourth)
                self.assertEqual(len(api.sent), sent, "nothing goes out")
                refuse(new, False)
                clock.ms += P.WRITE_RETRY_MAX_MS
                await until(lambda: not new.unwritten_ms)
                self.assertEqual((new.ledger.kept(P.LOSS_STOP_KEY)["line"], list(new.ledger.kept(P.CARD_STOP_KEY)), new.ledger.owed), (5.0, ["BTC-15M"], {}))
                self.assertEqual(sorted(row["pnl"] for row in on_file(new).values() if row.get("accounted")), [-6.0, 4.0])
                await bot.preopen_stop("end", keep=True)

    async def test_a_trips_write_that_fails_alone_is_tried_again(self):
        """Nothing else refused before it: its own error starts the tries (wrote), in its own words."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            for trip, key, value, words in ((lambda: ctl.keep_loss({"day": "2026-11-06", "line": 5.0, "pnl": -6.0, "at": 1}), P.LOSS_STOP_KEY,
                                             {"day": "2026-11-06", "line": 5.0, "pnl": -6.0, "at": 1}, "预挂止损的记录没写进记录文件（这次运行照样按它停）："),
                                            (ctl.keep_card_stops, P.CARD_STOP_KEY, {"BTC-15M": {"day": "2026-11-06", "line": 4.0, "pnl": -6.0, "at": 1}},
                                             "单张卡止损的记录没写进记录文件（这次运行照样按它停）：")):
                ctl.card_stops = {"BTC-15M": {"day": "2026-11-06", "line": 4.0, "pnl": -6.0, "at": 1}}
                refuse(ctl)
                trip()
                self.assertEqual((ctl.ledger.kept(key), ctl.unwritten_ms, ctl.error), (None, clock.ms, words + WHY))
                refuse(ctl, False)
                ctl.write_again(ctl.write_again_ms)
                self.assertEqual((ctl.ledger.kept(key), ctl.unwritten_ms, ctl.ledger.owes), (value, 0, False))
            await finish(ctl)

    async def test_a_locked_file_stands_the_bot_still_once(self):
        """Another program holds the file's write lock: a write waits 50 ms for it — each used to stand the bot still for sqlite3's 5
        seconds, its withdrawals with it; since 1.155.46 the first one too."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)

            def waits(c=ctl) -> int:
                return c.ledger.conn.execute("PRAGMA busy_timeout").fetchone()[0]
            self.assertEqual((waits(), P.LOCK_WAIT_MS, P.WRITE_BUSY_MS), (50, 5_000, 50), "from the start")
            other = P.sqlite3.connect(ctl.owner.config.preopen.db, isolation_level=None)
            other.execute("BEGIN IMMEDIATE")
            self.assertFalse(ctl.keep([pairs[0]]))
            self.assertEqual((ctl.unwritten_why, waits()), ("database is locked", 50))
            ctl.write_again(ctl.write_again_ms)
            self.assertEqual((ctl.unwritten_ms, waits()), (clock.ms, 50))
            new = again(ctl, api, clock)
            new.take_over({}, ctl.unwritten_ms, ctl.unwritten_why)
            self.assertEqual((new.unwritten_ms, new.unwritten_why, waits(new)), (clock.ms, "database is locked", 50), "nor the next controller's first")
            other.execute("COMMIT")
            other.close()
            ctl.write_again(ctl.write_again_ms)
            self.assertEqual((ctl.unwritten_ms, waits(), ctl.ledger.owes), (0, 50, False))
            await finish(new)
            await finish(ctl)

    # --- 1.155.46: what the file never took goes to the next controller (P1-001) ------------------------------------------------------
    async def test_a_loss_the_file_never_took_counts_with_the_next_controller(self):
        """The review's own case: ten shares settled lost (−$4.90) and written; the other ten read later (−$9.80) while the file refuses; a
        setting saved. The day's line at $6, and raised to $8: the day stands over either with the next controller, nothing goes out."""
        for line in ("6", "8"):
            for refuses in (False, True):  # the file takes writes again with the next controller, or only later
                with self.subTest(line=line, refuses=refuses), tempfile.TemporaryDirectory() as folder:
                    env = {"PREOPEN_MAX_DAILY_LOSS_USD": "6", "PREOPEN_SHARES": "20", "PREOPEN_RECONCILE": "off", "PREOPEN_PRICE": "49"}
                    ctl, api, clock, pairs, fourth = await book(folder, **env)
                    made = []

                    def factory(owner):
                        made.append(ctl if not made else again(ctl, api, clock, owner, **{**env, "PREOPEN_MAX_DAILY_LOSS_USD": line}))
                        if len(made) > 1 and refuses:
                            refuse(made[-1])
                        return made[-1]
                    bot = bot_with(ctl, factory)
                    bot.preopen_start()
                    await asyncio.sleep(0.1)
                    first, up = pairs[0], pairs[0]["orders"]["up"]
                    up.update(state="final", filled=10.0)
                    first["orders"]["down"].update(state="final", filled=0.0)
                    first.update(phase="closed", accounted=True, accounted_day=ctl.beijing_day(), pnl=-4.9, result="down")
                    self.assertTrue(ctl.keep(first))
                    self.assertEqual((ctl.daily_pnl(), ctl.loss_stop()), (-4.9, ""))
                    refuse(ctl)
                    up["filled"] = 20.0
                    ctl.late_fill(first, up)
                    self.assertFalse(ctl.keep(first))
                    self.assertAlmostEqual(ctl.daily_pnl(), -9.8)
                    self.assertTrue(ctl.loss_stop().startswith("预挂止损："), ctl.loss_stop())
                    await bot.preopen_stop("设置改变", keep=True)
                    self.assertEqual(list(bot.preopen_unsaved), [first["slug"]])
                    self.assertEqual(json.loads(bot.preopen_unsaved[first["slug"]])["pnl"], first["pnl"])
                    bot.preopen_start()
                    new = made[1]
                    self.assertEqual((bot.preopen_unsaved, bot.preopen_owed), ({}, {}), "handed over")
                    self.assertAlmostEqual(new.daily_pnl(), -9.8, msg="it stood at −4.90, for good")
                    self.assertEqual(gist(new.ledger.rows)[first["slug"]], gist(ctl.ledger.rows)[first["slug"]])
                    self.assertEqual((new.ledger.in_step(), new.ledger.by_hash[up["hash"]]), (True, first["slug"]))
                    self.assertEqual((bool(new.unwritten_ms), list(new.ledger.unsaved)), (refuses, [first["slug"]] if refuses else []))
                    self.assertTrue(new.loss_stop().startswith("预挂止损："), "its line judged on the whole loss")
                    await asyncio.sleep(0.05)
                    new.account_at, sent = clock.ms, len(api.sent)
                    self.assertEqual((await new.place_pair(fourth), len(api.sent)), ("held", sent))
                    refuse(new, False)
                    clock.ms += P.WRITE_RETRY_MAX_MS
                    await until(lambda: not new.unwritten_ms)
                    new.account_at = clock.ms
                    self.assertAlmostEqual(on_file(new)[first["slug"]]["pnl"], -9.8, msg="on file in the end")
                    self.assertTrue(new.withdrawing().startswith("预挂止损："), "the file whole again: the loss stands, and the stop with it")
                    self.assertEqual((await new.place_pair(fourth), len(api.sent)), ("held", sent))
                    await bot.preopen_stop("end", keep=True)

    async def test_deletes_and_new_keys_go_over_with_the_records(self):
        """A record gone, one under a new key, two that changed places, one changed — all while the file refuses: the next controller has
        them so, every index with them, and the file follows."""
        def indexes(ledger) -> dict:
            return {name: copy.deepcopy(getattr(ledger, name)) for name in ("by_hash", "tries", "tries_key", "ids", "hashes", "windows", "markets", "tokens",
                                                                              "market_name", "token_name", "scored_day")} | {
                name: set(getattr(ledger, name)) for name in ("working", "struck", "unsure", "filled")}
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder, 6)
            bot, slugs = bot_with(ctl), [pair["slug"] for pair in pairs]
            bot.preopen = ctl
            refuse(ctl)
            ctl.drop(slugs[0])
            ctl.move([(slugs[1], slugs[1] + "@0")])
            ctl.move([(slugs[2], slugs[2] + "@x")])  # (2 and 3 change places)
            ctl.move([(slugs[3], slugs[2])])
            ctl.move([(slugs[2] + "@x", slugs[3])])
            pairs[4]["reason"] = "改过的"
            pairs[4]["orders"]["up"]["filled"] = 3.0
            self.assertFalse(ctl.keep(pairs[4]))
            want = [slugs[2], slugs[3], slugs[4], slugs[5], slugs[1] + "@0"]
            self.assertEqual(sorted(ctl.ledger.rows), sorted(want))
            await bot.preopen_stop("设置改变", keep=True)
            left = bot.preopen_unsaved
            self.assertEqual({k: v is None for k, v in left.items()}, {slugs[0]: True, slugs[1]: True, slugs[1] + "@0": False, slugs[2]: False,
                                                                      slugs[2] + "@x": True, slugs[3]: False, slugs[4]: False})
            self.assertEqual(gist({row["slug"]: row for row in P.with_left(P.read_rows(ctl.settings.db), left)}), gist(ctl.ledger.rows),
                             "read meanwhile, no controller made yet: the same")
            for order in (list(left), list(reversed(left))):  # (whichever key comes first)
                bot.preopen_unsaved = {k: left[k] for k in order}
                new = again(ctl, api, clock, bot)
                self.assertEqual(gist(new.ledger.rows), gist(ctl.ledger.rows))
                self.assertEqual((new.ledger.in_step(), indexes(new.ledger)), (True, indexes(ctl.ledger)))
                self.assertEqual({new.ledger.holder(o["hash"])["slug"] for pair in pairs[1:] for o in pair["orders"].values()}, set(want))
                self.assertIsNone(new.ledger.holder(pairs[0]["orders"]["up"]["hash"]))
                self.assertEqual(set(new.ledger.unsaved), set(left), "owed still")
                if order == list(left):
                    await finish(new)
            self.assertTrue(new.keep())
            self.assertEqual((gist(on_file(new)), new.ledger.unsaved), (gist(new.ledger.rows), {}))
            fresh = P.Ledger(ctl.settings.db)
            self.assertEqual(indexes(fresh), indexes(new.ledger), "as a start reads it")
            fresh.close()
            await finish(new)

    async def test_a_start_that_fails_leaves_them_for_the_next_and_counts_them_meanwhile(self):
        """No controller can be made for a while (preopen_start_failed): the day's P&L the loss line of all three strategies is judged by,
        and the fills nobody else has, are those the last one knew — not the file's older ones."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            made = []

            def factory(owner):
                made.append(1)
                if len(made) == 1:
                    return ctl
                if len(made) == 2:
                    raise P.sqlite3.OperationalError("unable to open database file")
                return again(ctl, api, clock, owner)
            bot = bot_with(ctl, factory)
            bot.preopen_start()
            await asyncio.sleep(0.1)
            refuse(ctl)
            first, gone = pairs[0], pairs[2]
            first["orders"]["up"].update(state="final", filled=10.0)
            first["orders"]["down"].update(state="final", filled=0.0)
            first.update(phase="closed", accounted=True, accounted_day=ctl.beijing_day(), pnl=-4.9, result="down")
            self.assertFalse(ctl.keep(first))
            ctl.drop(gone["slug"])
            await bot.preopen_stop("设置改变", keep=True)
            with self.assertRaises(P.sqlite3.OperationalError):
                bot.preopen_start()
            key = (str(first["market_id"]), int(first["orders"]["up"]["index_set"]))
            self.assertIsNone(bot.preopen)
            self.assertEqual((bot.preopen_file_day(), bot.preopen_filled().get(key)), (-4.9, 10.0))
            self.assertEqual({row["slug"] for row in bot.preopen_rows()}, {pair["slug"] for pair in pairs[:2]})
            total = bot.preopen_review()["total"]  # (the review page's two readers of the file: its analysis, its tables by day)
            self.assertEqual((total["records"], total["pnl"]), (2, -4.9))
            self.assertEqual([(card["records"], card["pnl"]) for card in bot.preopen_cards("2026-11-06", "2026-11-06")], [(2, -4.9)])
            self.assertEqual(sum(row.get("pnl") or 0 for row in P.read_rows(ctl.settings.db)), 0, "(the file itself: neither)")
            bot.preopen_start()
            self.assertEqual((bot.preopen.daily_pnl(), bot.preopen_unsaved, sorted(bot.preopen.ledger.rows)), (-4.9, {}, sorted(pair["slug"] for pair in pairs[:2])))
            await until(lambda: on_file(bot.preopen).get(first["slug"], {}).get("accounted"))
            self.assertNotIn(gone["slug"], on_file(bot.preopen))
            await bot.preopen_stop("end", keep=True)

    async def test_a_new_file_in_a_damaged_ones_place_is_told_from_it_whatever_is_handed_over(self):
        """The records handed over are the new controller's from its making, and over the file's own while the mode is off: the new file, empty,
        counted as the damaged one read again — and a fill only that one had on record (its write got through) as nobody's: free to be booked
        onto the original strategy's withdrawn order on that market (LiveBot.preopen_fills_unknown)."""
        for enabled in (True, False):
            with self.subTest(enabled=enabled), tempfile.TemporaryDirectory() as folder:
                ctl, api, clock, pairs, _ = await book(folder)
                path, made = pathlib.Path(ctl.owner.config.preopen.db), []

                def factory(owner):
                    made.append(again(ctl, api, clock, owner))
                    return made[-1]
                bot = bot_with(ctl, factory)
                bot.store = P.core.Store(":memory:")
                if not enabled:
                    bot.config = types.SimpleNamespace(preopen=types.SimpleNamespace(enabled=False, db=str(path)))
                pairs[0]["orders"]["up"].update(state="final", filled=10.0)
                self.assertTrue(ctl.keep(pairs[0]))
                refuse(ctl)
                pairs[1]["reason"] = "最后的改动"
                self.assertFalse(ctl.keep(pairs[1]))
                bot.preopen, bot.preopen_task, ctl.alive = ctl, None, False  # (ended by itself)
                stop = bot.preopen_stop

                async def stop_and_damage(why, keep=False, timeout=20.0):
                    await stop(why, keep, timeout)
                    for end in ("-wal", "-shm"):
                        pathlib.Path(f"{path}{end}").unlink(missing_ok=True)
                    path.write_bytes(b"not a database, " * 400)
                bot.preopen_stop = stop_and_damage
                await bot.preopen_apply()
                del bot.preopen_stop
                self.assertEqual((bot.preopen, list(bot.preopen_unsaved), set(bot.store.get(bot.PREOPEN_BLIND)), bot.preopen_fills_unknown()),
                                 (None, [pairs[1]["slug"]], {"down"}, "预挂的账本打不开"))
                path.rename(path.with_name("damaged.sqlite3"))  # (put away by hand: the next try makes a new one)
                await bot.preopen_apply()
                self.assertEqual((bot.preopen, set(bot.preopen.ledger.rows), bot.preopen.ledger.rows[pairs[1]["slug"]]["reason"]),
                                 (made[-1], {pairs[1]["slug"]}, "最后的改动"), "(the handed-over record: started for it, the mode off)")
                self.assertEqual((set(bot.store.get(bot.PREOPEN_BLIND)), bot.preopen_fills_unknown()),
                                 ({"until"}, "预挂的账本换过新文件，旧账本里的成交不在记录里"))
                bot.preopen_retry_task.cancel()
                await bot.preopen_stop("end", keep=True)

    async def test_switched_off_the_mode_ends_once_its_records_are_written(self):
        """Every order withdrawn and nothing waited for: it stopped there, and what the file had not taken went with it."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            bot = bot_with(ctl)
            ctl.owner.live_notify = lambda text, key="": bot.notes.append((key, text)) or True
            bot.preopen_start()
            await asyncio.sleep(0.1)
            refuse(ctl)
            ctl.wind_down("预挂模式已关闭")
            await until(lambda: resting(api) == 0)
            for _ in range(200):
                clock.ms += 5 * MIN
                await asyncio.sleep(0.02)
                if ctl.wound_told:
                    break
            told = [text for key, text in bot.notes if key == "preopen:wound"]
            self.assertEqual(len(told), 1)
            self.assertRegex(told[0], r"^✅ 开盘前预挂已关闭：本模式的挂单已全部撤完.*；3 条记录的改动还没写进数据库，写进去后本模式才停$")
            await asyncio.sleep(1.2)
            self.assertFalse(bot.preopen_task.done(), "nothing rests, and it stays: it was over here")
            bot.config = types.SimpleNamespace(preopen=types.SimpleNamespace(enabled=False, db=ctl.owner.config.preopen.db))
            refuse(ctl, False)
            clock.ms += P.WRITE_RETRY_MAX_MS
            await until(lambda: bot.preopen is None)
            self.assertEqual({(row["phase"], row.get("accounted")) for row in P.read_rows(bot.config.preopen.db)}, {("closed", True)})
            self.assertEqual((bot.preopen_unsaved, [text for key, text in bot.notes if key == "preopen:wound"]), ({}, told))

    async def test_off_with_records_owed_a_controller_is_started_to_write_them(self):
        """The mode off, its last controller ended by itself with nothing on the book and something unwritten: started once more for that
        alone, without a word, and over once it is written — the withdrawals themselves among it: the file's copies say the orders rest,
        memory is what counts. Nothing owed: none is started."""
        for owed in (True, False):
            with self.subTest(owed=owed), tempfile.TemporaryDirectory() as folder:
                ctl, api, clock, pairs, _ = await book(folder)
                refuse(ctl, owed)
                await ctl.cancel_many(pairs, "预挂模式已关闭", free=True)
                await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
                for pair in pairs:
                    for o in pair["orders"].values():
                        o.update(state="final", filled=0.0, verified_ms=clock.ms)
                    pair.update(phase="closed", accounted=True)
                self.assertEqual(ctl.keep(pairs), not owed)
                refuse(ctl)
                if owed:
                    pairs[1]["reason"] = "最后的改动"
                    self.assertFalse(ctl.keep(pairs[1]))
                made = []

                def factory(owner):
                    made.append(again(ctl, api, clock, owner))
                    if len(made) == 1:
                        refuse(made[0])
                    return made[-1]
                bot = bot_with(ctl, factory)
                bot.config = types.SimpleNamespace(preopen=types.SimpleNamespace(enabled=False, db=ctl.owner.config.preopen.db))
                bot.preopen, bot.preopen_task, ctl.alive = ctl, None, False
                await bot.preopen_apply()
                self.assertEqual(len(made), 1 if owed else 0)
                if owed:
                    self.assertEqual((made[0].winding, made[0].wound_told, made[0].ledger.rows[pairs[1]["slug"]]["reason"]),
                                     ("预挂模式关着，但还有记录没写进数据库", True, "最后的改动"))
                    await asyncio.sleep(0.8)
                    clock.ms += 5 * MIN
                    await asyncio.sleep(0.8)
                    self.assertIs(bot.preopen, made[0], "not over before it is written")
                    refuse(made[0], False)
                    clock.ms += P.WRITE_RETRY_MAX_MS
                    await until(lambda: bot.preopen is None)
                self.assertEqual({row["slug"]: row.get("reason") for row in P.read_rows(bot.config.preopen.db)}[pairs[1]["slug"]],
                                 "最后的改动" if owed else "预挂模式已关闭")
                self.assertEqual((bot.preopen_unsaved, len(made), bot.notes), ({}, 1 if owed else 0, []))

    async def test_off_with_records_owed_and_a_file_that_does_not_read(self):
        """Whether orders of it may rest is not known then: it is looked at again by itself (1.155.10), what is owed kept until it reads — no
        controller made on it, whose failure would start the crash notices."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            await finish(ctl)
            made = []
            bot = bot_with(ctl, lambda owner: made.append(owner) or ctl)
            bot.config = types.SimpleNamespace(preopen=types.SimpleNamespace(enabled=False, db=ctl.owner.config.preopen.db))
            bot.preopen_unsaved, later = {pairs[1]["slug"]: None}, []
            bot.preopen_retry = lambda wait, why: later.append(wait)
            with patch.object(P, "read_rows", side_effect=P.sqlite3.DatabaseError("database disk image is malformed")):
                await bot.preopen_apply()
            self.assertEqual((made, later, bot.preopen_unsaved, bot.notes), ([], [60.0], {pairs[1]["slug"]: None}, []))

    async def test_the_old_records_stay_in_the_file_while_some_are_owed(self):
        """The mode off and its start failing: the hour's move of the old records out of the file (preopen_tidy) would archive the older copy
        of one that is owed."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            await finish(ctl)
            bot, moved = bot_with(ctl), []
            with patch.object(P, "archive_file", lambda path, now: moved.append(path) or 0):
                bot.preopen_unsaved = {pairs[0]["slug"]: None}
                bot.preopen_tidy()
                self.assertEqual(moved, [])
                bot.preopen_unsaved = {}
                bot.preopen_tidy()
                self.assertEqual(moved, [ctl.owner.config.preopen.db], "(looked at again at once: the hour is not noted for a pass not made)")

    async def test_a_stop_cut_short_still_writes_and_hands_over(self):
        """The mode's way out over its time (preopen_stop's timeout): the last write its run() makes is not reached."""
        for back in (True, False):
            with self.subTest(back=back), tempfile.TemporaryDirectory() as folder:
                ctl, api, clock, pairs, _ = await book(folder)
                bot = bot_with(ctl)

                async def run():
                    await asyncio.Event().wait()
                ctl.run = run
                bot.preopen_start()
                refuse(ctl)
                pairs[1]["reason"] = "最后的改动"
                self.assertFalse(ctl.keep(pairs[1]))
                if back:
                    refuse(ctl, False)
                await bot.preopen_stop("设置改变", keep=True, timeout=0.05)
                self.assertEqual(list(bot.preopen_unsaved), [] if back else [pairs[1]["slug"]])
                rows = {row["slug"]: row for row in P.read_rows(ctl.settings.db)}
                self.assertEqual(rows[pairs[1]["slug"]].get("reason"), "最后的改动" if back else None)

    # --- 1.155.46: a lock on the file (P1-005) -----------------------------------------------------------------------------------------
    @staticmethod
    def locked(ctl):
        """Another program with the file's write lock."""
        other = P.sqlite3.connect(ctl.owner.config.preopen.db, isolation_level=None)
        other.execute("BEGIN IMMEDIATE")
        return other

    async def test_the_first_withdrawal_does_not_wait_for_a_lock(self):
        """The review's own measurement: the removal went out 5.0 s after its cancel time, the 5 seconds sqlite3 waits by itself."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            plain, went = api.remove_orders, []

            async def remove(ids):
                went.append(time.perf_counter())
                return await plain(ids)
            api.remove_orders = remove
            other = self.locked(ctl)
            clock.ms = pairs[0]["cancel_ms"]
            took = []
            for pair in pairs[:2]:
                at = time.perf_counter()
                await ctl.cancel_many([pair], "到时撤单或真实交易暂停", free=True)
                took.append(went[-1] - at)
            self.assertLess(took[0], 0.5, "(50 ms and what the machine adds)")
            self.assertLess(took[1], 0.5)
            self.assertEqual((resting(api), sorted(ctl.ledger.unsaved)), (2, sorted(pair["slug"] for pair in pairs[:2])))
            self.assertEqual(ctl.hold(), "记录写不进数据库（database is locked），写得进去就继续", "nothing new meanwhile")
            other.execute("COMMIT")
            other.close()
            clock.ms += P.WRITE_RETRY_MS
            ctl.write_again(clock.ms)
            self.assertEqual((ctl.unwritten_ms, gist(on_file(ctl))), (0, gist(ctl.ledger.rows)))
            await finish(ctl)

    async def test_a_locked_file_is_asked_once_between_its_tries(self):
        """Dozens of writes in one turn (a big withdrawal, a ladder moved): 50 ms each. One is put to the file, the rest noted — saves, a
        delete, a new key alike — until its next try; an error of another kind answers at once and is asked every time."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder, 8)
            asked = []
            for name in ("save", "save_many", "delete", "rename_many", "catch_up"):
                def wrapped(*args, name=name, plain=getattr(ctl.ledger, name)):
                    asked.append(name)
                    return plain(*args)
                setattr(ctl.ledger, name, wrapped)
            other = self.locked(ctl)
            for pair in pairs[:4]:
                pair["reason"] = "改过的"
                self.assertFalse(ctl.keep(pair))
                self.assertFalse(ctl.keep([pair]))
            slugs, digest = [pair["slug"] for pair in pairs], pairs[4]["orders"]["up"]["hash"]
            pairs[3].update(phase="closed", accounted=True, accounted_day=ctl.beijing_day(), pnl=-4.9)
            self.assertEqual((ctl.keep(pairs[3]), ctl.daily_pnl()), (False, -4.9), "a loss learned meanwhile counts at once")
            ctl.drop(slugs[4])
            ctl.move([(slugs[5], slugs[5] + "@0")])
            self.assertEqual(asked, ["save"])
            self.assertEqual((ctl.ledger.holder(digest), ctl.ledger.rows[slugs[5] + "@0"], ctl.ledger.in_step()), (None, pairs[5], True))
            self.assertEqual(set(ctl.ledger.unsaved), {*slugs[:6], slugs[5] + "@0"})
            self.assertTrue(ctl.keep([]) is False and ctl.keep() is False, "what is owed is still owed")
            clock.ms += P.WRITE_RETRY_MS
            self.assertFalse(ctl.keep(pairs[6]))
            self.assertEqual((asked, ctl.write_again_ms), (["save", "save"], clock.ms + P.WRITE_RETRY_MS), "asked again when its time has come")
            self.assertEqual(ctl.error, "", "half a second: not told")
            other.execute("COMMIT")
            other.close()
            clock.ms += P.WRITE_RETRY_MS
            self.assertTrue(ctl.keep(pairs[7]))
            self.assertEqual((ctl.unwritten_ms, gist(on_file(ctl)), ctl.ledger.unsaved), (0, gist(ctl.ledger.rows), {}))
            self.assertEqual({on_file(ctl)[slug].get("reason") for slug in slugs[:4]}, {"改过的"})
            del asked[:]
            refuse(ctl)
            for pair in pairs[:3]:
                self.assertFalse(ctl.keep(pair))
            self.assertEqual(asked, ["save"] * 3, "read-only: it answers at once, each write is asked for")
            with self.assertRaises(TypeError):  # (a record that cannot be written because of itself: never noted as owed)
                ctl.ledger.note({**pairs[0], "bad": object()})
            refuse(ctl, False)
            await finish(ctl)

    async def test_a_short_lock_is_not_told_a_long_one_once(self):
        """What a write waited out in silence is a refusal now: the operator hears of it once it has lasted those 5 seconds."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            told = []
            ctl.owner.live_notify = lambda text, key="": told.append(text) or True
            other = self.locked(ctl)
            self.assertFalse(ctl.keep(pairs[0]))
            ctl.keep_loss({"day": "2026-11-06", "line": 5.0, "pnl": -6.0, "at": 1})
            self.assertEqual((told, ctl.error, ctl.hold()), ([], "", "记录写不进数据库（database is locked），写得进去就继续"))
            self.assertIn("记录写不进数据库：已 0 秒（database is locked）", ctl.unwritten_text(clock.ms))
            began = clock.ms
            while not told and clock.ms - began < 60_000:
                clock.ms += 500
                ctl.write_again(clock.ms)
            self.assertEqual((clock.ms - began, told), (7_500, ["⚠️ 开盘前预挂：记录写不进数据库（database is locked）：挂着的单留着、撤单照常，先不挂新的，写得进去时自动补记"]))
            clock.ms += 20_000
            ctl.write_again(clock.ms)
            self.assertEqual(len(told), 1)
            other.execute("COMMIT")
            other.close()
            clock.ms += P.WRITE_RETRY_MAX_MS
            ctl.write_again(clock.ms)
            self.assertEqual((ctl.unwritten_ms, ctl.ledger.kept(P.LOSS_STOP_KEY)["line"]), (0, 5.0))
            await finish(ctl)

    # --- 1.155.46, found by two independent readers -------------------------------------------------------------------------------------
    async def commanded(self, folder, factory=None):
        """A running mode on a clock that runs, on a bot whose other two strategies have nothing to withdraw: the commands an operator
        pauses and resumes it with."""
        ctl, api, _, pairs, _ = await book(folder)
        clock = Running()
        ctl.owner.market.now_ms = lambda: clock.ms
        bot = bot_with(ctl, factory and factory(ctl, api, clock))
        bot.preopen_start()
        await until(lambda: ctl.alive)

        async def own(words, now_ms):
            return "没有真实挂单可撤。"

        async def rules(why):
            return ""
        bot.live_cancel_own, bot.rules_withdraw = own, rules
        bot.store = types.SimpleNamespace(delete_keys=lambda keys: None)
        bot.live_kill_record = dict
        bot.preopen_share_line = lambda: ""
        one = str(pairs[0]["orders"]["up"]["id"])
        return ctl, api, clock, bot, {
            "/live cancel all": (True, lambda: bot.live_cancel_command(["all"], clock.ms)),
            "/live cancel account": (True, lambda: bot.live_cancel_command(["account"], clock.ms)),
            "/live cancel <its id>": (True, lambda: bot.live_cancel_command([one], clock.ms)),
            "/preopen pause": (True, lambda: bot.cmd_preopen(m.Request("/preopen", ["pause"], 1, 0, 1))),
            "/preopen resume": (False, lambda: bot.cmd_preopen(m.Request("/preopen", ["resume"], 1, 0, 1))),
            "/live resume": (False, lambda: bot.live_action("resume", [], clock.ms))}

    def held(self, ctl, seconds: float):
        """Another program's lock on the file, let go after ``seconds``. What lets it go now."""
        other, loop = self.locked(ctl), asyncio.get_running_loop()

        def gone():
            if other.in_transaction:
                other.execute("COMMIT")
        loop.call_later(seconds, gone)
        return gone

    async def test_a_lock_of_a_moment_is_not_told_by_the_command_that_met_it(self):
        """Every command that pauses or resumes the mode, the file locked for a third of a second as it writes: answered once the file has it,
        in that time — it said 没写进数据库, and the stop's green toast was a red one, with the pause on file by the time it was read."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, bot, commands = await self.commanded(folder)
            for name, (pauses, command) in commands.items():
                with self.subTest(name):
                    ctl.manual_pause = ctl.ledger.pause(not pauses)
                    self.held(ctl, 0.3)
                    began = time.monotonic()
                    text = await command()
                    took = time.monotonic() - began
                    self.assertNotIn("没写进数据库", text)
                    self.assertEqual((ctl.manual_pause, ctl.ledger.pause(), ctl.ledger.owes), (pauses, pauses, False), "on file")
                    self.assertTrue(0.25 < took < 4.0, f"{took:.2f}")
                    if name in {"/live cancel all", "/live cancel account"}:
                        self.assertFalse(bot.live_cancel_failed(text), text)
                        self.assertEqual(bot.live_cancel_lines["pause"], "")
            await until(lambda: resting(api) == 0)
            await bot.preopen_stop("end", keep=True)

    async def test_a_lock_that_lasts_and_a_full_disk_are_told_as_before(self):
        """The lock's own five seconds over (P.LOCK_WAIT_MS, a third of a second here): said, and the stop is no success. A file that refuses for
        another reason: said at once, nothing waited for."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, bot, commands = await self.commanded(folder)
            for name, (pauses, command) in commands.items():
                for full in (False, True):
                    with self.subTest(name, full=full), patch.object(P, "LOCK_WAIT_MS", 20_000 if full else 350):
                        ctl.manual_pause = ctl.ledger.pause(not pauses)
                        let_go = refuse(ctl) if full else self.held(ctl, 30)
                        began = time.monotonic()
                        text = await command()
                        took = time.monotonic() - began
                        why = WHY if full else "database is locked"
                        self.assertIn(f"⚠️ 预挂的{'暂停' if pauses else '恢复'}没写进数据库（{why}）：这次运行里已{'暂停' if pauses else '恢复'}，写得进去后自动补记", text)
                        self.assertTrue(took < 10 if full else 0.3 < took < 4.0, f"{took:.2f}")
                        self.assertEqual((ctl.manual_pause, ctl.ledger.pause(), ctl.ledger.owes), (pauses, not pauses, True), "in force, and owed")
                        if name in {"/live cancel all", "/live cancel account"}:
                            self.assertTrue(bot.live_cancel_failed(text), text)
                        refuse(ctl, False) if full else let_go()
                        await until(lambda: not ctl.unwritten_ms, 15)
                        self.assertEqual(ctl.ledger.pause(), pauses, "written by its loop in the end")
            await bot.preopen_stop("end", keep=True)

    async def test_the_pause_is_looked_for_with_the_controller_there_is(self):
        """Settings saved while the command waits for the lock: the next controller has the pause to write. And one whose loop has ended, still
        attached: nobody else tries the file for it."""
        with tempfile.TemporaryDirectory() as folder:
            made = []

            def handed(ctl, api, clock):
                def factory(owner):
                    made.append(ctl if not made else again(ctl, api, clock, owner))
                    return made[-1]
                return factory
            ctl, api, clock, bot, commands = await self.commanded(folder, handed)
            let_go = self.held(ctl, 30)
            command = asyncio.create_task(commands["/preopen pause"][1]())
            await until(lambda: ctl.manual_pause and resting(api) == 0)
            await bot.preopen_stop("设置改变", keep=True)
            bot.preopen_start()
            self.assertEqual((len(made), bot.preopen is made[1], made[1].manual_pause, command.done()), (2, True, True, False))
            let_go()
            text = await asyncio.wait_for(command, 5)
            self.assertNotIn("没写进数据库", text)
            self.assertEqual((made[1].ledger.pause(), made[1].ledger.owes), (True, False))
            # its loop ended by itself (a crash), the controller still attached
            bot.preopen_retry = lambda wait, why: None

            def broken(now):
                raise RuntimeError("a loop failed")
            made[1].check_loss_stop = broken
            await until(lambda: bot.preopen_task.done())
            self.assertEqual((bot.preopen is made[1], made[1].alive), (True, False))
            for name in ("/preopen resume", "/preopen pause"):
                with self.subTest(name):
                    self.held(made[1], 0.3)
                    self.assertNotIn("没写进数据库", await commands[name][1]())
                    self.assertEqual(made[1].ledger.pause(), name == "/preopen pause")
            await bot.preopen_stop("end", keep=True)

    async def test_half_a_character_in_an_answers_text_is_written(self):
        """JSON's \\ud83d without its other half, in the text of an answer: json.loads takes it, SQLite does not. That record's write was refused for
        good; noted under a lock it raised from the loop that writes what is owed, and ended the mode."""
        half = json.loads('"HTTP 400: \\ud83d 余额不足"')
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            slugs = [pair["slug"] for pair in pairs]
            pairs[0]["orders"]["up"]["error"] = half
            self.assertTrue(ctl.keep(pairs[0]))
            self.assertEqual(on_file(ctl)[slugs[0]]["orders"]["up"]["error"], half, "the same when read back")
            self.assertEqual(P.stored({"reason": "余额不足", "orders": {}}), '{"reason": "余额不足", "orders": {}}', "any other text as it was")
            other = self.locked(ctl)
            pairs[1]["reason"] = half
            self.assertFalse(ctl.keep(pairs[1]))
            ctl.keep([pairs[0], pairs[2]])
            other.execute("COMMIT")
            other.close()
            clock.ms += P.WRITE_RETRY_MS
            ctl.write_again(clock.ms)
            self.assertEqual((ctl.unwritten_ms, on_file(ctl)[slugs[1]]["reason"], gist(on_file(ctl))), (0, half, gist(ctl.ledger.rows)))
            # ...and handed to the next controller while the file refuses it
            bot = bot_with(ctl, lambda owner: ctl)
            bot.preopen_start()
            await asyncio.sleep(0.05)
            refuse(ctl)
            pairs[2]["reason"] = half
            self.assertFalse(ctl.keep(pairs[2]))
            await bot.preopen_stop("设置改变", keep=True)
            new = again(ctl, api, clock, bot)
            self.assertEqual((new.ledger.rows[slugs[2]]["reason"], sorted(new.ledger.unsaved)), (half, [slugs[2]]))
            self.assertTrue(new.keep())
            self.assertEqual(on_file(new)[slugs[2]]["reason"], half)
            await finish(new)

    async def test_a_start_that_fails_half_way_leaves_no_controller_behind(self):
        """An error between the controller made and its task started — what the last one's file did not take being handed over, a wind-down told:
        it stayed attached with nothing running it, quoting and withdrawing nothing, and every later start took it for a running one."""
        for part, wind_down in (("take_over", ""), ("wind_down", "预挂模式已关闭")):
            with self.subTest(part), tempfile.TemporaryDirectory() as folder:
                ctl, api, clock, pairs, _ = await book(folder)
                made = []

                def factory(owner):
                    made.append(ctl if not made else again(ctl, api, clock, owner))
                    if len(made) == 2:
                        def broken(*a):
                            raise RuntimeError("boom")
                        setattr(made[-1], part, broken)
                    return made[-1]
                bot = bot_with(ctl, factory)
                bot.preopen_start()
                await asyncio.sleep(0.05)
                refuse(ctl)
                bot.preopen_pause_now(ctl)
                pairs[0]["reason"] = "没写进去的"
                self.assertFalse(ctl.keep(pairs[0]))
                await bot.preopen_stop("设置改变", keep=True)
                kept = lambda: (dict(bot.preopen_owed), dict(bot.preopen_unsaved), bot.preopen_unwritten)
                before = kept()
                self.assertTrue(before[0] == {"paused": True} and pairs[0]["slug"] in before[1] and before[2][0], before)
                with self.assertRaisesRegex(RuntimeError, "boom"):
                    bot.preopen_start(wind_down)
                self.assertEqual((bot.preopen, kept()), (None, before), "nobody there, and what it was to take is the next one's")
                with self.assertRaises(P.sqlite3.ProgrammingError):
                    made[1].ledger.conn.execute("SELECT 1")
                bot.preopen_start(wind_down)
                self.assertTrue(bot.preopen is made[2] and not bot.preopen_task.done())
                self.assertEqual((made[2].manual_pause, made[2].ledger.rows[pairs[0]["slug"]]["reason"], kept()), (True, "没写进去的", ({}, {}, (0, ""))))
                await bot.preopen_stop("end", keep=True)

    async def test_the_last_try_before_the_close_is_made_whatever_was_said_before(self):
        """A lock refused a write a moment ago and is gone: the mode's way out asks once more (the next try's time is not waited for)."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            bot = bot_with(ctl)
            bot.preopen_start()
            await asyncio.sleep(0.2)
            other = self.locked(ctl)
            pairs[1]["reason"] = "最后的改动"
            self.assertFalse(ctl.keep(pairs[1]))
            other.execute("COMMIT")
            other.close()
            self.assertFalse(ctl.asks(), "(its next try is still ahead: the clock stands)")
            asked = []
            ctl.ledger.keep = lambda rows=(), plain=ctl.ledger.keep: (asked.append(1), plain(rows))[1]
            ctl.keep_on_stop = True
            ctl.stop.set()
            await bot.preopen_task
            self.assertEqual((asked, on_file(ctl)[pairs[1]["slug"]].get("reason")), ([1], "最后的改动"), "by its run()")
            await bot.preopen_stop("设置改变", keep=True)
            self.assertEqual((asked, bot.preopen_unsaved), ([1], {}), "and not once more")
            self.assertEqual({row["slug"]: row.get("reason") for row in P.read_rows(ctl.settings.db)}[pairs[1]["slug"]], "最后的改动")

    async def test_a_window_held_back_by_the_file_goes_right_after_its_next_try(self):
        """A lock of a tenth of a second as a new window's record is written: refused where it was waited out before. The window waits for the
        file's next try and a moment, not the half minute of an error (or the 5 seconds of a hold) — it would be the last in the queue."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, fourth = await book(folder)
            other, sent = self.locked(ctl), len(api.sent)

            async def turn() -> int:
                """One turn of a placement worker: how long the candidate is put aside for."""
                ctl.queued.add(fourth["slug"])
                ctl.queue.put_nowait((P.queue_rank(fourth), fourth["slug"], fourth))
                task = asyncio.create_task(ctl.placement_worker())
                await until(lambda: fourth["slug"] in ctl.parked or len(api.sent) > sent)
                await asyncio.sleep(0.05)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                return ctl.parked.pop(fourth["slug"], (clock.ms, None))[0] - clock.ms
            self.assertEqual(await turn(), P.WRITE_RETRY_MS + 100, "its own first save refused")
            self.assertEqual((ctl.error, len(api.sent), fourth["slug"] in ctl.ledger.rows), ("", sent, False), "nothing sent, and nothing told")
            clock.ms += 200
            self.assertEqual(await turn(), P.WRITE_RETRY_MS - 200 + 100, "held: the same moment")
            clock.ms += 300
            ctl.write_again(clock.ms)
            self.assertEqual(await turn(), 2 * P.WRITE_RETRY_MS + 100, "refused again: with the file's own tries")
            ctl.write_again_ms = clock.ms + 60_000
            self.assertEqual(await turn(), P.HOLD_RETRY_MS, "never longer than any other hold")
            other.execute("COMMIT")
            other.close()
            ctl.write_again_ms = clock.ms
            ctl.write_again(clock.ms)
            self.assertEqual((await turn(), len(api.sent)), (0, sent + 2))
            # any other error of a placement: as before
            ctl.place_pair = None
            self.assertEqual(await turn() if not ctl.queued.clear() and api.sent.clear() is None else 0, P.ERROR_RETRY_MS)
            self.assertIn("NoneType", ctl.error)

            async def broken(c):  # ...also with the file refusing meanwhile: its next try has nothing to do with it
                ctl.wrote(P.sqlite3.OperationalError("database is locked"))
                raise RuntimeError("别的错")
            ctl.place_pair = broken
            self.assertEqual((await turn(), ctl.error, bool(ctl.unwritten_ms)), (P.ERROR_RETRY_MS, "别的错", True))
            await finish(ctl)

    async def test_a_pair_taken_back_on_a_locked_file_asks_it_once(self):
        """Both requests of a new pair refused by the rate limiter and the file locked just then: the first answer's write is refused, the
        second's and the record's delete are noted — one wait for the lock, not three."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, fourth = await book(folder)
            asked, held = [], []
            for name in ("save", "save_many", "delete"):
                def wrapped(*args, name=name, plain=getattr(ctl.ledger, name)):
                    asked.append(name)
                    return plain(*args)
                setattr(ctl.ledger, name, wrapped)

            async def limited(body):
                if not held:
                    held.append(self.locked(ctl))
                raise m.RemoteError("HTTP 429: Too Many Requests")
            api.create_order = limited
            self.assertEqual(await ctl.place_pair(fourth), "")
            self.assertEqual((asked, fourth["slug"] in ctl.ledger.rows, list(ctl.ledger.unsaved)), (["save", "save"], False, [fourth["slug"]]))
            held[0].execute("COMMIT")
            held[0].close()
            clock.ms += P.WRITE_RETRY_MS
            ctl.write_again(clock.ms)
            self.assertEqual((ctl.unwritten_ms, sorted(on_file(ctl))), (0, sorted(pair["slug"] for pair in pairs)))
            await finish(ctl)

    async def test_the_hours_archive_on_a_locked_file(self):
        """Nothing said, once more a minute on; a file that takes no write at all (a full disk) is said as before, an hour on."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            for pair in pairs:
                for o in pair["orders"].values():
                    o.update(state="final", filled=0.0)
                pair.update(phase="closed", accounted=True)
            self.assertTrue(ctl.keep(pairs))
            clock.ms += 5 * m.DAY_MS
            other = self.locked(ctl)
            ctl.archive(clock.ms)
            self.assertEqual((ctl.error, clock.ms - ctl.archived_ms, len(ctl.ledger.rows)), ("", P.ARCHIVE_EVERY_MS - 60_000, 3))
            other.execute("COMMIT")
            other.close()
            refuse(ctl)
            ctl.archive(clock.ms)
            self.assertEqual((ctl.error, ctl.archived_ms), (f"旧记录归档失败：{WHY}（记录原样保留，不影响挂单和撤单，60 分钟后再试）", clock.ms))
            refuse(ctl, False)
            ctl.archive(clock.ms)
            self.assertEqual((len(ctl.ledger.rows), ctl.ledger.archive_count()), (1, 2), "(a card's latest window stays)")
            await finish(ctl)

    async def test_a_file_that_refused_the_last_controller_holds_the_next(self):
        """A saved setting while the file refuses: the next controller sends nothing before a write has got through — asked for at its
        first turn, then further and further apart — and says since when."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, fourth = await book(folder)
            new = again(ctl, api, clock)
            turns = [ctl, new]
            bot = bot_with(ctl, lambda owner: turns.pop(0))
            bot.preopen_start()
            await asyncio.sleep(0.1)
            refuse(ctl)
            refuse(new)
            self.assertFalse(ctl.keep([pairs[0]]))
            since = ctl.unwritten_ms
            await bot.preopen_stop("设置改变", keep=True)
            clock.ms += 30_000
            bot.preopen_start()
            self.assertEqual((new.unwritten_ms, new.unwritten_why, bot.preopen_unwritten), (since, WHY, (0, "")))
            self.assertEqual(new.hold(), f"记录写不进数据库（{WHY}），写得进去就继续")
            await until(lambda: new.write_again_ms)
            self.assertEqual((new.unwritten_ms, new.write_again_ms, resting(api)), (since, clock.ms + 2 * P.WRITE_RETRY_MS, 6))
            self.assertIn("记录写不进数据库：已 30 秒", new.unwritten_text(clock.ms))
            refuse(new, False)
            clock.ms += P.WRITE_RETRY_MAX_MS
            await until(lambda: not new.unwritten_ms)
            new.account_at = clock.ms
            self.assertEqual((new.hold(), await new.place_pair(fourth)), ("", ""))
            await bot.preopen_stop("end", keep=True)
            self.assertEqual(bot.preopen_unwritten, (0, ""))

    async def test_a_closed_ledger_is_no_file_that_refuses(self):
        """A stopped controller's (what may still rest is looked up by it when no new one can be made): its error goes on as before."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            await finish(ctl)
            with self.assertRaises(P.sqlite3.ProgrammingError):
                ctl.keep([pairs[0]])
            self.assertEqual((ctl.unwritten_ms, ctl.error, ctl.ledger.unsaved), (0, "", {}))
            # an operator's pause on it (the mode ended by itself, its next start is a while on): in force and owed to the next controller,
            # and nothing is raised — the withdrawal of /live cancel all comes after it
            said = bot_with(ctl).preopen_pause_now(ctl)
            self.assertTrue(said.startswith("⚠️ 预挂的暂停没写进数据库（Cannot operate on a closed database"), said)
            self.assertEqual((ctl.manual_pause, ctl.ledger.owed), (True, {"paused": True}))

    # --- the mode's own end --------------------------------------------------------------------------------------------------------
    async def test_a_mode_that_ended_by_itself_starts_again(self):
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            made = []

            def factory(owner):
                made.append(ctl if not made else again(ctl, api, clock))
                return made[-1]
            bot = bot_with(ctl, factory)
            bot.PREOPEN_RETRY_S = 0.3
            bot.preopen_start()
            await asyncio.sleep(0.1)

            def broken(now):
                raise RuntimeError("a loop failed")
            ctl.check_loss_stop = broken
            await until(lambda: bot.notes)
            self.assertEqual(bot.notes, [("preopen:crash", "⚠️ 开盘前预挂模式异常停止：a loop failed（本模式的挂单已撤，0 秒后自动重新启动）")])
            self.assertEqual((resting(api), ctl.alive), (0, False), "its orders withdrawn on the way out, as before")
            await until(lambda: len(made) == 2)
            await until(lambda: bot.preopen is made[1] and made[1].alive and made[1].account_at)
            self.assertFalse(bot.preopen_task.done())
            self.assertEqual(getattr(bot, "preopen_handed", None), None)
            await bot.preopen_stop("end", keep=True)

    def test_each_end_within_the_hour_waits_twice_as_long(self):
        bot = L.LiveBot.__new__(L.LiveBot)
        self.assertEqual(bot.preopen_ends_lately(), 0)
        self.assertEqual([bot.preopen_crash_wait() for _ in range(7)], [45, 90, 180, 360, 600, 600, 600])
        self.assertEqual(bot.preopen_ends_lately(), 7)
        bot.preopen_ends[:] = [at - 3600 for at in bot.preopen_ends[:-1]] + bot.preopen_ends[-1:]
        self.assertEqual(bot.preopen_ends_lately(), 1)
        self.assertEqual(bot.preopen_crash_wait(), 90, "those over an hour ago are not counted")

    async def test_a_restart_that_fails_is_tried_again(self):
        """The file cannot be opened as the mode is to start again: told, what may still rest withdrawn, and another try after it."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            made = []

            def factory(owner):
                made.append(1)
                if len(made) == 1:
                    return ctl
                if len(made) < 4:
                    raise P.sqlite3.OperationalError("unable to open database file")
                return again(ctl, api, clock)
            bot = bot_with(ctl, factory)
            ctl.owner.live_notify = lambda text, key="": bot.notes.append((key, text)) or True  # (the controller's own notices: the same chat)
            bot.PREOPEN_RETRY_S = 0.05
            bot.preopen_start()
            await asyncio.sleep(0.1)
            next(iter(pairs[2]["orders"].values())).update(id="", state="unknown")  # (one known by its hash alone: its answer went missing)
            ctl.check_loss_stop = ctl.cancel_all = ctl.remove_unrecorded = ctl.stop_unknown = None  # (the way out withdraws nothing either: six orders rest on)
            with patch.object(P, "STOP_CANCEL_S", 0.5):
                await until(lambda: any(k == "preopen:crash" for k, _ in bot.notes))
                del ctl.remove_unrecorded, ctl.stop_unknown  # (Predict answers again)
                self.assertEqual(resting(api), 6)
                await until(lambda: len(made) == 4 and bot.preopen is not None and bot.preopen is not ctl)
            told = [text for key, text in bot.notes if key == "preopen:start"]
            self.assertEqual(told, ["⚠️ 开盘前预挂模式重新启动失败：unable to open database file（本模式的挂单已撤，0 秒后自动再试）"] * 2)
            self.assertEqual((resting(api), bot.preopen_handed), (0, None))
            self.assertEqual([text for _, text in bot.notes if "写不进" in text], [], "the stopped controller's file is closed, not refusing")
            await bot.preopen_stop("end", keep=True)

    async def test_an_apply_that_raised_is_not_the_last_try(self):
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            bot, tries = bot_with(ctl), []
            bot.PREOPEN_RETRY_S = 0.02

            async def apply():
                tries.append(1)
                if len(tries) < 3:
                    raise OSError("Input/output error")
            bot.preopen_apply = apply
            bot.preopen_retry(0.01, "异常停止")
            await until(lambda: len(tries) == 3)
            await asyncio.sleep(0.1)
            self.assertEqual((len(tries), bot.preopen_retry_task), (3, None))
            await finish(ctl)

    async def test_off_the_wind_down_goes_on_and_stopping_nothing_starts(self):
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            made = []

            def factory(owner):
                made.append(ctl if not made else again(ctl, api, clock))
                return made[-1]
            bot = bot_with(ctl, factory)
            bot.PREOPEN_RETRY_S = 0.1
            bot.config = types.SimpleNamespace(preopen=types.SimpleNamespace(enabled=False, db=ctl.owner.config.preopen.db))
            ctl.check_loss_stop = ctl.cancel_all = ctl.remove_unrecorded = None  # (ends at its first turn, nothing withdrawn on the way out)
            with patch.object(P, "STOP_CANCEL_S", 0.5):
                bot.preopen_start("预挂模式已关闭")
                await until(lambda: any(k == "preopen:crash" for k, _ in bot.notes))
            self.assertIn("还有 6 张预挂单可能还挂着", bot.notes[0][1])
            self.assertTrue(bot.notes[0][1].endswith("，0 秒后自动接着收尾）"), bot.notes)
            await until(lambda: len(made) == 2 and resting(api) == 0)
            self.assertTrue(made[1].winding)
            clock.ms += 5 * MIN  # (the withdrawn orders' final fills are read a while on: then it has wound up and is cleared)
            await until(lambda: bot.preopen is None, 10)
            self.assertIsNone(getattr(bot, "preopen_handed", None), "off: a stopped controller is not kept for a next start")
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)
            bot = bot_with(ctl)
            bot.preopen_start()
            await asyncio.sleep(0.1)
            task, bot.stopping = bot.preopen_task, asyncio.Event()  # (the process stops as the mode ends by itself)
            bot.stopping.set()
            ctl.check_loss_stop = None
            await asyncio.wait([task], timeout=5)
            await asyncio.sleep(0)
            self.assertEqual([k for k, _ in bot.notes], ["preopen:crash"])
            self.assertNotIn("自动", bot.notes[0][1])
            self.assertIsNone(getattr(bot, "preopen_retry_task", None))


if __name__ == "__main__":
    result = unittest.main(verbosity=1, exit=False).result
    if not result.wasSuccessful():
        sys.exit(1)
    print("LEDGER_WRITES_OK")
