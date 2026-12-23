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

The file here refuses writes as a real one does (PRAGMA query_only: SQLite's own error at the statement, the reads go on).

Run: python tests/test_ledger_writes.py
"""
import asyncio
import inspect
import json
import pathlib
import re
import sys
import tempfile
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


def again(ctl, api, clock, **env):
    """The next controller on the same file, the same Predict (a restart)."""
    new, _, _ = tp.controller(list(api.markets.values()), **{**ENV, "PREOPEN_DB": ctl.owner.config.preopen.db, **env})
    new.api = new.cancel_api = api
    api.ctl = new
    new.owner.market.now_ms = lambda: clock.ms
    return new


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
                                 [] if back else [f"开盘前预挂停止：1 条记录的改动没写进数据库（{WHY}）；下次启动时按 Predict 核对"])
                new = again(ctl, api, clock)
                self.assertEqual(new.ledger.rows[pairs[1]["slug"]].get("reason"), "最后的改动" if back else None)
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
                    made.append(ctl if not made else again(ctl, api, clock, **lines))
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
                self.assertEqual(new.daily_pnl(), -2.0 if taken else 0.0, "(the settlements' records themselves: Predict's word again, once read)")
                self.assertTrue(new.withdrawing().startswith("预挂止损：今天"), new.withdrawing())
                new.account_at, sent = clock.ms, len(api.sent)
                await new.place_pair(fourth)
                self.assertEqual(len(api.sent), sent, "nothing goes out")
                refuse(new, False)
                clock.ms += P.WRITE_RETRY_MAX_MS
                await until(lambda: not new.unwritten_ms)
                self.assertEqual((new.ledger.kept(P.LOSS_STOP_KEY)["line"], list(new.ledger.kept(P.CARD_STOP_KEY)), new.ledger.owed), (5.0, ["BTC-15M"], {}))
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
        """Another program holds the file's write lock: the first write waits for it as long as ever (sqlite3's 5 seconds, a tenth of one
        here), every one after it 50 ms — each used to stand the bot still, its withdrawals with it — until one has gone through."""
        with tempfile.TemporaryDirectory() as folder:
            ctl, api, clock, pairs, _ = await book(folder)

            def waits(c=ctl) -> int:
                return c.ledger.conn.execute("PRAGMA busy_timeout").fetchone()[0]
            self.assertEqual((waits(), P.LOCK_WAIT_MS, P.WRITE_BUSY_MS), (5_000, 5_000, 50))
            ctl.ledger.patience(100)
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
            self.assertEqual((ctl.unwritten_ms, waits(), ctl.ledger.owes), (0, 5_000, False))
            await finish(new)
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
