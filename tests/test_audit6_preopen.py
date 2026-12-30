"""1.155.10 — two outside audits of 1.155.7 (12-04), the pre-open controller's items that held and were fixed.

- B P1-02: a pair one leg of which ended with a fill had its other leg withdrawn by every restart, deploy or setting saved
  (differs: "a leg not open") — the fill's hedge gone for good (a level with a fill is never quoted again). Taken over as it is.
- relevel swap: a ladder edit moving two kept records into each other's keys (#1 -> #2, #2 -> #1) lost one of them from memory
  (Ledger.rename_many moved them one at a time): its orders rested with nothing to withdraw them at their cancel time.
- B P1-03(1): "有成交的不再报" was asked of a level's own key alone; a level put in or taken out above a filled one moved its price
  and size to another key, and the window was bid there again beside the fill.
- A R09: a window on a holiday put into the calendar after it was quoted rested on to its cancel time (differs had no
  session check). Withdrawn at the start.
- A R10: a settings change's hand-over whose new controller could not be made (its constructor) left the old one's orders —
  stopped with them left resting for the new one — unwatched, with no notice and nothing tried again. Withdrawn without a
  ledger, said, and tried again (LiveBot.preopen_retry).
- A §4: the crash notice said the settings' expiry ("开场前 N 秒"), not the latest signed expiry of what may still rest.
- A R08: the stock cards' halt / limit hold judged the card's lead quote (none with LEAD_QUOTE off, none once the last trade
  was ten minutes old): a halt's hold lifted itself at its tenth minute. Judged on the exchange quote as fetched.
- A §4 (b): the account snapshot walked every record (a filled one never leaves them) under the placements' lock: by the rows.
- A §4 (c): the hourly archive step ran ahead of the turn's due cancels, and counted the archive whole twice a chunk.
- B P2-07: the archive kept every record whole for good (the owner: "以后修时归档明细保留 30 天"): those of windows over 30 days
  old deleted, their counts kept — the review's figures do not move.
- B P2-03(4): ev_pending keyed a window apart from the model trader's bets on the same market: one event counted twice.

Run: python tests/test_audit6_preopen.py
"""
import asyncio
import copy
import datetime as dt
import json
import pathlib
import sqlite3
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
import preopen as p
import test_preopen as tp  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)
import test_share as ts  # (its archived records' builder and the exact review of every record: likewise)

NOW = tp.NOW  # 2026-11-06 09:00 Beijing, a Friday
LIVE_ENV = {"TELEGRAM_BOT_TOKEN": "offline", "PREOPEN_15M": "on", "STATE_DB": ":memory:", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64,
            "LIVE_MAX_OPEN_USD": "7000", "PREOPEN_OPEN_QUIET_MINUTES": "0", "PREOPEN_SHARES": "50", "PREOPEN_AHEAD_MINUTES": "60",
            "PREOPEN_MARKETS": "btc"}
PRE = {k: v for k, v in LIVE_ENV.items() if k.startswith("PREOPEN_")}


async def finish(ctl) -> None:
    for task in ctl.settling.values():
        task.cancel()
    await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
    ctl.ledger.close()


async def until(cond, timeout: float = 3.0) -> None:
    for _ in range(int(timeout / 0.01)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"waited {timeout:g}s")


def taken_over(api, clock, env: dict, markets: list) -> p.Controller:
    """The next controller on the same file (a restart, a deploy, a settings save), the same Predict."""
    again, _, _ = tp.controller(markets, **env)
    again.api = again.cancel_api = api
    api.ctl = again
    again.owner.market.now_ms = lambda: clock.ms
    return again


async def handed_over(ctl) -> None:
    """The old controller's way out with its orders left on the book (keep_on_stop: a settings change, a deploy)."""
    ctl.keep_on_stop = True
    await ctl.on_stop()
    ctl.ledger.close()


async def placed_ladder(ctl, clock, window: str) -> list[tuple]:
    """A discovery pass's levels of the window, placed: (key suffix, price, shares)."""
    await ctl.discover()
    clock.ms += p.FRESH_DEEP_WAIT_MS
    ctl.unpark()
    ctl.account_at = clock.ms
    out = []
    for c in [ctl.queue.get_nowait()[2] for _ in range(ctl.queue.qsize())]:
        out.append((c["slug"][len(window):], c["price"], c["shares"]))
        assert await ctl.place_pair(c) == "", c["slug"]
    return out


def bot_for(env: dict, clock) -> L.LiveBot:
    bot = L.LiveBot.__new__(L.LiveBot)
    bot.config, bot.stopping, bot.store = m.Config.from_env(env), asyncio.Event(), m.Store(":memory:")
    bot.market = types.SimpleNamespace(now_ms=lambda: clock.ms)
    bot.preopen, bot.preopen_task, bot.preopen_lock = None, None, asyncio.Lock()
    bot.notes = []
    bot.live_notify = lambda text, key="": bot.notes.append(("notify", key, text))
    bot.live_note_error = lambda text: bot.notes.append(("error", "", text))
    return bot


class Audit6PreopenTests(unittest.IsolatedAsyncioTestCase):
    # --- B P1-02 ---------------------------------------------------------------------------------------------------------------
    async def test_a_one_side_filled_pair_keeps_its_other_leg_through_a_restart_and_a_settings_save(self):
        """11-17: a fill on one side leaves the other resting until it fills too or the window's cancel time — and so through a
        restart (adopt), whatever the settings now say of its price, size or expiry; a pair with both legs open is judged as before."""
        start = NOW + 3600_000
        cases = [("restart, the same settings", {}, "filled"),
                 ("PREOPEN_KEEP_PLACED on, the ladder changed", {"PREOPEN_KEEP_PLACED": "on", "PREOPEN_SHARES": "20"}, "filled"),
                 ("PREOPEN_KEEP_PLACED off, the ladder changed", {"PREOPEN_SHARES": "20"}, "filled"),
                 ("another card's setting saved", {"PREOPEN_ETH5_CANCEL_SECONDS": "30"}, "filled"),
                 ("part filled, then cancelled; the expiry moved", {"PREOPEN_EXPIRY_SECONDS": "15"}, "part"),
                 ("control: both legs open, the ladder changed", {"PREOPEN_SHARES": "20"}, "none")]
        for name, after, fill in cases:
            with tempfile.TemporaryDirectory() as folder:
                db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3"), "PREOPEN_MARKETS": "btc"}
                ctl, api, clock = tp.controller([tp.market(at=start)], **db)
                c = p.candidate(tp.market(at=start), NOW, ctl.owner.config, ctl.settings)
                self.assertEqual(await ctl.place_pair(c), "")
                pair = ctl.ledger.rows[c["slug"]]
                up, down = pair["orders"]["up"], pair["orders"]["down"]
                row = api.rows[up["hash"]]
                if fill == "filled":
                    row.update(status="FILLED", amountFilled=row["amount"])
                elif fill == "part":
                    row.update(status="CANCELLED", amountFilled=str(int(row["amount"]) // 5))
                clock.ms += 10_000
                ctl.account_at, ctl.listed_ids = clock.ms, set()
                await ctl.monitor_pair(pair)
                if fill != "none":
                    self.assertEqual((pair["phase"], down["state"], api.removed), ("active", "open", []), name)
                await handed_over(ctl)
                again = taken_over(api, clock, {**db, **after}, [tp.market(at=start)])
                again.adopt()
                kept = again.ledger.rows[c["slug"]]
                if fill == "none":
                    self.assertEqual(kept["phase"], "closing", name)  # (as before: withdrawn to be quoted again as the settings say)
                    await finish(again)
                    continue
                placed = {c["slug"]: ("side", kept["created_ms"])} if "PREOPEN_KEEP_PLACED" in after else {}  # (1.155.56: its round as placed, while it rests)
                self.assertEqual((kept["phase"], kept.get("reason"), again.resumed, dict(again.kept)), ("active", None, 1, placed), name)
                self.assertEqual(again.due(clock.ms), [], name)
                self.assertEqual(api.removed, [], name)
                self.assertEqual(api.rows[kept["orders"]["down"]["hash"]]["status"], "OPEN", name)
                self.assertEqual(again.wanted_levels(p.window_of(kept), start, again.ledger.strikes(), {"pending": 0}, "BTC-15M"), [],
                                 f"{name}: the level is not quoted again beside its fill")
                self.assertIn(kept, again.due(kept["cancel_ms"]), f"{name}: withdrawn at its cancel time, as ever")
                await finish(again)

    # --- the relevel swap ------------------------------------------------------------------------------------------------------
    async def test_a_ladder_edit_swapping_two_kept_levels_loses_neither(self):
        """KEEP_PLACED's kept records break relevel's premise that the records stand in the ladder's order: a later edit moves #1
        to #2 and #2 to #1 at once. Both records keep their pairs, in memory as on disk."""
        start = NOW + 45 * 60_000
        window = f"btc-updown-15m-{start // 1000}"
        env = lambda levels, keep="on": {"PREOPEN_MARKETS": "btc", "PREOPEN_LEVELS": levels, "PREOPEN_DEEP_AHEAD_MINUTES": "0", "PREOPEN_KEEP_PLACED": keep}
        for last in ("on", "off"):
            with tempfile.TemporaryDirectory() as folder:
                db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
                ctl, api, clock = tp.controller([tp.market(at=start)], **env("48x20,47x30,45x40"), **db)
                await placed_ladder(ctl, clock, window)
                one = ctl.ledger.rows[window + "#1"]
                api.rows[one["orders"]["down"]["hash"]].update(status="CANCELLED", amountFilled="0")  # #1's Down ends with nothing filled
                clock.ms += 10_000
                ctl.account_at, ctl.listed_ids = clock.ms, set()
                await ctl.monitor_pair(one)
                await handed_over(ctl)
                ctl = taken_over(api, clock, {**env("45x40"), **db}, [tp.market(at=start)])
                ctl.adopt()  # 45¢ #3 -> #1 (#1 steps aside); 47¢ at #2 kept as placed (ladder)
                hashes = sorted(o["hash"] for o in ctl.ledger.rows[window + "#1"]["orders"].values())
                self.assertEqual(ctl.ledger.rows[window + "#1"]["price"], "0.45")
                await handed_over(ctl)
                ctl = taken_over(api, clock, {**env("47x30,45x40", last), **db}, [tp.market(at=start)])
                ctl.adopt()  # 45¢ #1 -> #2 and 47¢ #2 -> #1: a swap
                self.assertEqual(ctl.relevelled, 2, last)
                rows = ctl.ledger.rows
                self.assertEqual({k[len(window):]: (r["price"], r["phase"]) for k, r in rows.items() if r["phase"] == "active"},
                                 {"": ("0.49", "active"), "#1": ("0.47", "active"), "#2": ("0.45", "active")}, last)
                self.assertEqual(sorted(o["hash"] for o in rows[window + "#2"]["orders"].values()), hashes, last)
                on_disk = {slug: json.loads(body) for slug, body in ctl.ledger.conn.execute("SELECT slug, body FROM pairs")}
                self.assertEqual(sorted(on_disk), sorted(rows), f"{last}: memory and file hold the same records")
                self.assertEqual({k: [o["hash"] for o in r["orders"].values()] for k, r in on_disk.items()},
                                 {k: [o["hash"] for o in r["orders"].values()] for k, r in rows.items()}, last)
                self.assertTrue(all(h in ctl.ledger.known()[1] for h in hashes), last)
                self.assertEqual(ctl.unmanaged_rows(await api.orders("OPEN")), [], f"{last}: every open order is this mode's")
                clock.ms = start - ctl.settings.cancel_seconds * 1000
                self.assertIn(rows[window + "#2"], ctl.due(clock.ms), f"{last}: the 45¢ pair withdrawn at its cancel time")
                clock.ms = NOW + 20 * 60_000
                self.assertEqual(await placed_ladder(ctl, clock, window), [], f"{last}: nothing quoted twice")
                self.assertEqual(sum(1 for r in api.rows.values() if r["status"] == "OPEN"), 6, last)
                await finish(ctl)

    # --- B P1-03(1) ------------------------------------------------------------------------------------------------------------
    async def test_a_filled_level_is_not_bid_again_under_another_key(self):
        """A level with a fill — resting on, being withdrawn, or closed with its result to come — is not quoted again when a
        ladder edit puts its price and size at another key; a record that steps aside (withdrawn, nothing filled) still is."""
        start = NOW + 900_000
        window = f"btc-updown-15m-{start // 1000}"
        env = lambda levels, **more: {"PREOPEN_MARKETS": "btc", "PREOPEN_LEVELS": levels, "PREOPEN_DEEP_AHEAD_MINUTES": "0", **more}

        async def scenario(name, before, after, fill_at, how, **more):
            with tempfile.TemporaryDirectory() as folder:
                db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3")}
                ctl, api, clock = tp.controller([tp.market(at=start)], **env(before, **more), **db)
                await placed_ladder(ctl, clock, window)
                pair = ctl.ledger.rows[window + fill_at]
                if how != "unfilled":
                    row = api.rows[pair["orders"]["up"]["hash"]]
                    row.update(status="FILLED", amountFilled=row["amount"])  # the deep level's Up bid taken whole
                    clock.ms += 10_000
                    ctl.account_at, ctl.listed_ids = clock.ms, set()
                    await ctl.monitor_pair(pair)
                if how in {"closing", "closed", "unfilled"}:  # withdrawn before the edit (a pause, a market-status read, a crash)
                    await ctl.cancel_many([pair], "暂停", free=True)
                if how in {"closed", "unfilled"}:
                    clock.ms += p.LATE_FILL_MS + 1
                    await ctl.cancel_pair(pair, pair["reason"])
                quote = (pair["price"], pair["shares"])
                await handed_over(ctl)
                again = taken_over(api, clock, {**env(after, **more), **db}, [tp.market(at=start)])
                again.adopt()
                st = {"pending": 0}
                wanted = again.wanted_levels(window, start, again.ledger.strikes(), st, "BTC-15M")
                sent = await placed_ladder(again, clock, window)
                # the window's records that hold this price and size: resting, being withdrawn, or with a fill
                same = sorted(k[len(window):] for k, r in again.ledger.rows.items() if (r["price"], r["shares"]) == quote
                              and (r["phase"] != "closed" or any(float(o.get("filled") or 0) > 0 for o in r["orders"].values())))
                await finish(again)
                return wanted, st["pending"], sent, same, quote

        for keep in ("off", "on"):
            wanted, _, sent, same, quote = await scenario(f"insert above, active, KEEP {keep}", "48x20,46x40", "48x20,47x30,46x40", "#2", "active",
                                                          PREOPEN_KEEP_PLACED=keep)
            self.assertEqual((sent, same), ([("#2", "0.47", "30")], ["#3"]), keep)  # (moved to #3 by relevel, the hedge resting on)
        # (withdrawn a moment ago, its last reads to come: it holds #2 till they are in. 1.155.56: read to its end, it holds its price alone —
        # the level put in above it is quoted in this round as in the others, the filled record under a name of its own)
        for how, sends, name in (("closing", [], "#2"), ("closed", [("#2", "0.47", "30")], "#2@0")):
            wanted, pending, sent, same, quote = await scenario(f"insert above, {how}", "48x20,46x40", "48x20,47x30,46x40", "#2", how)
            self.assertEqual([w[0][len(window):] for w in wanted], [k for k, _, _ in sends], how)  # (#3 is its price)
            self.assertEqual((sent, same, pending), (sends, [name], 2 - len(sends)), how)
        for how in ("closing", "closed"):
            wanted, pending, sent, same, quote = await scenario(f"delete above, {how}", "48x20,47x30,46x40", "48x20,46x40", "#3", how)
            self.assertNotIn(("#2", "0.46", "40"), sent, how)
            self.assertEqual((sent, same), ([], ["#3"]), how)
            self.assertGreaterEqual(pending, 1, how)
        wanted, pending, sent, same, quote = await scenario("control: the same ladder", "48x20,46x40", "48x20,46x40", "#2", "closed")
        self.assertEqual((sent, same), ([], ["#2"]))
        # a record that steps aside — withdrawn with nothing filled, its window still ahead — is no hold on its price
        wanted, pending, sent, same, quote = await scenario("insert above, withdrawn unfilled", "48x20,46x40", "48x20,47x30,46x40", "#2", "unfilled")
        self.assertIn(("#3", "0.46", "40"), sent)

    # --- A R09 -----------------------------------------------------------------------------------------------------------------
    async def test_a_window_on_a_holiday_put_in_the_calendar_since_is_withdrawn_at_the_start(self):
        start = NOW + 3600_000  # 10:00 HKT: in HKEX's morning session (11-06, a Friday)
        day = "2026-11-06"
        for keep in ("off", "on"):
            with tempfile.TemporaryDirectory() as folder:
                db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3"), "PREOPEN_MARKETS": "zhipu"}
                ctl, api, clock = tp.controller([tp.market("zhipu", at=start)], **db)
                c = p.candidate(tp.market("zhipu", at=start), NOW, ctl.owner.config, ctl.settings)
                self.assertEqual(await ctl.place_pair(c), "")
                await handed_over(ctl)
                fixed = {"HOLIDAYS_HK": m.DEFAULT_HOLIDAYS["HK"] + "," + day, "PREOPEN_KEEP_PLACED": keep}
                again = taken_over(api, clock, {**db, **fixed}, [tp.market("zhipu", at=start)])
                self.assertEqual(p.candidate_problem(tp.market("zhipu", at=start), clock.ms, again.owner.config, again.settings), "不在交易时段内")
                pair = again.ledger.rows[c["slug"]]
                self.assertIsNone(again.differs(pair), keep)
                again.adopt()
                self.assertEqual((pair["phase"], again.resumed), ("closing", 0), keep)
                self.assertIn(pair, again.due(clock.ms), f"{keep}: withdrawn now, not at its cancel time")
                await again.cancel_pair(pair, pair["reason"])
                self.assertEqual(sorted(api.removed), sorted(o["id"] for o in pair["orders"].values()), keep)
                await finish(again)
        # the same window with the calendar as it was: taken over as before
        with tempfile.TemporaryDirectory() as folder:
            db = {"STATE_DB": str(pathlib.Path(folder) / "s.sqlite3"), "PREOPEN_MARKETS": "zhipu"}
            ctl, api, clock = tp.controller([tp.market("zhipu", at=start)], **db)
            c = p.candidate(tp.market("zhipu", at=start), NOW, ctl.owner.config, ctl.settings)
            await ctl.place_pair(c)
            await handed_over(ctl)
            again = taken_over(api, clock, db, [tp.market("zhipu", at=start)])
            again.adopt()
            self.assertEqual((again.ledger.rows[c["slug"]]["phase"], again.resumed), ("active", 1))
            await finish(again)

    # --- A R10 -----------------------------------------------------------------------------------------------------------------
    async def test_a_hand_over_whose_new_controller_cannot_be_made_withdraws_says_so_and_tries_again(self):
        start = NOW + 3600_000
        with tempfile.TemporaryDirectory() as folder:
            db = {"PREOPEN_DB": str(pathlib.Path(folder) / "x.preopen.sqlite3")}
            first, api, clock = tp.controller([tp.market(at=start)], **PRE, **db)
            c = p.candidate(tp.market(at=start), NOW, first.owner.config, first.settings)
            self.assertEqual(await first.place_pair(c), "")
            ids = sorted(o["id"] for o in first.ledger.rows[c["slug"]]["orders"].values())
            bot = bot_for({**LIVE_ENV, **db}, clock)
            first.owner.market = bot.market
            made, broken = [], {"on": True}

            def factory(owner):
                if not made:
                    made.append(first)
                    return first
                if broken["on"]:
                    made.append("raised")
                    raise sqlite3.OperationalError("disk I/O error")  # Ledger(path) failing at the new controller's start
                ctl, _, _ = tp.controller([tp.market(at=start)], **{**PRE, "PREOPEN_SHARES": "20"}, **db)
                ctl.api = ctl.cancel_api = api
                ctl.owner.market = bot.market
                made.append(ctl)
                return ctl
            bot.preopen_factory = factory
            await bot.preopen_apply()
            self.assertIs(bot.preopen, first)
            bot.PREOPEN_RETRY_S = 1.0
            # a control-page save changing PREOPEN_SHARES: LiveBot.apply_config's task, nobody awaits it
            bot.config = m.Config.from_env({**LIVE_ENV, **db, "PREOPEN_SHARES": "20"})
            task = asyncio.get_running_loop().create_task(bot.preopen_apply())
            await asyncio.wait([task])
            self.assertIsNone(task.exception())
            self.assertTrue(first.keep_on_stop and not first.alive)
            self.assertEqual(sorted(api.removed), ids, "what the stopped controller left for the next one: withdrawn")
            self.assertEqual([api.rows[o["hash"]]["status"] for o in first.ledger.rows[c["slug"]]["orders"].values()], ["CANCELLED", "CANCELLED"])
            self.assertEqual([n[0] for n in bot.notes], ["error", "notify"])
            self.assertEqual(bot.notes[1][1:], ("preopen:start", "⚠️ 开盘前预挂模式重新启动失败：disk I/O error（本模式的挂单已撤，1 秒后自动再试）"))
            self.assertIs(bot.preopen_handed, first)
            self.assertTrue(bot.preopen_retry_task is not None and not bot.preopen_retry_task.done())
            waiting = bot.preopen_retry_task
            bot.preopen_retry(600.0, "更晚的")
            self.assertIs(bot.preopen_retry_task, waiting, "a later one asked meanwhile: the one waiting stands")
            # the review after the merge: a sooner one stands instead (a failed start's 45 seconds behind the unread file's ten minutes)
            bot.preopen_retry(0.01, "又一次")
            self.assertIsNot(bot.preopen_retry_task, waiting)
            await asyncio.sleep(0)
            self.assertTrue(waiting.cancelled())
            self.assertEqual(len([t for t in asyncio.all_tasks() if t.get_name() == "preopen-retry"]), 1, "one retry waits at a time")
            # the retry fails again: tried once more, said again (keyed: its own pace), not the page's list of errors again
            await until(lambda: made.count("raised") == 2)
            await until(lambda: len(bot.notes) == 3)
            self.assertEqual(bot.notes[2][:2], ("notify", "preopen:start"))
            self.assertEqual(bot.preopen_start_tries, 2)
            # the file can be opened again: the next try starts the mode, which takes the records over from it
            broken["on"] = False
            await until(lambda: bot.preopen is not None)
            new = bot.preopen
            self.assertIs(new, made[-1])
            await until(lambda: new.ledger.rows[c["slug"]]["phase"] != "active")
            self.assertEqual((bot.preopen_handed, bot.preopen_start_tries), (None, 0))
            await asyncio.sleep(0.3)
            self.assertEqual(made.count("raised"), 2, "started: no more tries")
            await bot.preopen_stop("end")
            # 1.155.44: a first start (no hand-over) that fails is said and tried again too — it raised, and ended the bot (test_safe_mode)
            bot2 = bot_for({**LIVE_ENV, **db}, clock)

            def refuse(owner):
                raise sqlite3.OperationalError("disk I/O error")
            bot2.preopen_factory = refuse
            await bot2.preopen_apply()
            self.assertIsNone(bot2.preopen)
            self.assertEqual([n[:2] for n in bot2.notes], [("error", ""), ("notify", "preopen:start")])
            self.assertTrue(bot2.notes[1][2].startswith("⚠️ 开盘前预挂模式没有启动成功：disk I/O error（45 秒后自动再试"), bot2.notes[1][2])
            self.assertFalse(bot2.preopen_retry_task.done())
            bot2.preopen_retry_task.cancel()
            bot2.preopen_retry_task = None
            # the retry is skipped once the bot is stopping
            bot2.stopping.set()
            bot2.preopen_retry(0.01, "停止中")
            self.assertIsNone(getattr(bot2, "preopen_retry_task", None))

    async def test_a_failed_hand_over_says_what_may_still_rest(self):
        """Predict refusing every removal: the notice counts what may still rest and until when (the latest signed expiry)."""
        start = NOW + 3600_000
        with tempfile.TemporaryDirectory() as folder:
            db = {"PREOPEN_DB": str(pathlib.Path(folder) / "x.preopen.sqlite3")}
            first, api, clock = tp.controller([tp.market(at=start)], **PRE, **db)
            c = p.candidate(tp.market(at=start), NOW, first.owner.config, first.settings)
            await first.place_pair(c)

            async def refused(ids):
                raise m.RemoteError("HTTP 401: Unauthorized")
            api.remove_orders = refused
            bot = bot_for({**LIVE_ENV, **db}, clock)
            first.owner.market = bot.market
            calls = []

            def factory(owner):
                calls.append(1)
                if len(calls) == 1:
                    return first
                raise sqlite3.OperationalError("unable to open database file")
            bot.preopen_factory = factory
            await bot.preopen_apply()
            bot.config = m.Config.from_env({**LIVE_ENV, **db, "PREOPEN_SHARES": "20"})
            with patch.object(p, "STOP_CANCEL_S", 0.5):
                await bot.preopen_apply()
            expiry = first.ledger.rows[c["slug"]]["expires"]
            at = dt.datetime.fromtimestamp(expiry, m.BEIJING).strftime("%H:%M:%S")
            self.assertEqual(at, "09:59:50")
            self.assertIn(f"（还有 2 张预挂单可能还挂着，签名到期之前（最晚 {at}）仍可能成交，请到 Predict 核对，45 秒后自动再试）", bot.notes[-1][2])
            bot.preopen_retry_task.cancel()

    # --- A §4: the crash notice ------------------------------------------------------------------------------------------------
    async def test_the_crash_notice_says_the_latest_signed_expiry_of_what_may_rest(self):
        """BTC 15-minute's own expiry (5 s) and the hourly card's (every card's 30 s), and a later window: the notice names the
        latest of the orders' own expiries as a clock time — not the setting's seconds."""
        env = {"PREOPEN_MARKETS": "btc", "PREOPEN_CANCEL_SECONDS": "40", "PREOPEN_EXPIRY_SECONDS": "30", "PREOPEN_AHEAD_MINUTES": "180",
               "PREOPEN_BTC15_CANCEL_SECONDS": "20", "PREOPEN_BTC15_EXPIRY_SECONDS": "5"}
        early, late = NOW + 3600_000, NOW + 2 * 3600_000
        markets = [tp.market(at=early, mid=123), tp.market(at=late, mid=124)]
        with tempfile.TemporaryDirectory() as folder:
            db = {"PREOPEN_DB": str(pathlib.Path(folder) / "x.preopen.sqlite3")}
            ctl, api, clock = tp.controller(markets, **{**PRE, **env}, **db)
            for mk in markets:
                c = p.candidate(mk, NOW, ctl.owner.config, ctl.settings)
                self.assertEqual(await ctl.place_pair(c), "", c)
            expiries = sorted(int(r["expires"]) for r in ctl.ledger.rows.values())
            self.assertEqual([e - s // 1000 for e, s in zip(expiries, (early, late))], [-5, -5])

            async def refused(ids):
                raise m.RemoteError("HTTP 401: Unauthorized")
            api.remove_orders = refused

            async def crashing():
                await asyncio.sleep(0.05)
                raise RuntimeError("a loop failed")
            ctl.account_loop = crashing
            bot = bot_for({**LIVE_ENV, **env, **db}, clock)
            ctl.owner.market = bot.market
            bot.preopen_factory = lambda owner: ctl
            with patch.object(p, "STOP_CANCEL_S", 0.5):
                await bot.preopen_apply()
                await until(lambda: any(n[1] == "preopen:crash" for n in bot.notes), 5)
            text = next(n[2] for n in bot.notes if n[1] == "preopen:crash")
            self.assertEqual(text, "⚠️ 开盘前预挂模式异常停止：a loop failed（还有 4 张预挂单可能还挂着，签名到期之前（最晚 10:59:55）仍可能成交，请到 Predict 核对，45 秒后自动重新启动）")
            self.assertNotIn("30 秒", text)
            ctl.ledger.close()
        # a signed expiry on another day than now: with its date; nothing left: said so
        rows = {"a": {"slug": "a", "start_ms": NOW + 16 * 3600_000, "expires": (NOW + 16 * 3600_000) // 1000 - 10,
                      "orders": {"up": {"state": "open"}, "down": {"state": "final"}}}}
        fake = types.SimpleNamespace(now=lambda: NOW, ledger=types.SimpleNamespace(rows=rows))
        self.assertEqual(L.LiveBot.preopen_left_said(fake), "还有 1 张预挂单可能还挂着，签名到期之前（最晚 11-07 00:59:50）仍可能成交，请到 Predict 核对")
        rows["a"]["orders"]["up"]["state"] = "removed"
        self.assertEqual(L.LiveBot.preopen_left_said(fake), "本模式的挂单已撤")

    # --- A R08 -----------------------------------------------------------------------------------------------------------------
    async def test_the_stock_hold_judges_the_exchange_quote_as_fetched(self):
        """A halt lasting past ten minutes: held at its 4th, 11th and 45th minute, LEAD_QUOTE on or off; a newer trade lifts it;
        no fetch for over a minute judges nothing. A stock at its limit and not trading stays held for the limit the same way."""
        hk = dt.timezone(dt.timedelta(hours=8))
        at = lambda h, mi, s=0: int(dt.datetime(2026, 11, 6, h, mi, s, tzinfo=hk).timestamp() * 1000)
        trade = {"hk": "2026/11/06 10:00:00", "kr": "2026-11-06T11:00:00+09:00", "kr_price": "110,000", "kr_change": "10,000"}

        async def feeds(url, timeout=15, headers=None):
            if "domestic/stock/000660" in url:
                return json.dumps({"datas": [{"stockName": "SK하이닉스", "closePrice": trade["kr_price"], "compareToPreviousClosePrice": trade["kr_change"],
                                              "compareToPreviousPrice": {"code": "2"}, "fluctuationsRatio": "10.00",
                                              "localTradedAt": trade["kr"], "marketStatus": "OPEN"}]}).encode()
            if "gtimg" in url and "r_hk02513" in url:
                return ('v_r_hk02513="100~智谱~02513~110.00~100.00~101.00~' + "~".join(["0"] * 24) + f'~{trade["hk"]}~x";').encode("gbk")
            raise m.RemoteError("offline")

        async def nothing(*a, **k):
            return None

        class Clock:
            def __init__(self, now): self.now, self.config = now, None
            def now_ms(self): return self.now

        zh = next(r for r in m.WINDOW_UPDOWN_MARKETS if r.key == "ZHIPU-15M")
        sk = next(r for r in m.WINDOW_UPDOWN_MARKETS if r.key == "SKHYNIX-15M")
        quiet = {"TELEGRAM_BOT_TOKEN": "1:x", "STATE_DB": ":memory:", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SSE_INDEX": "off",
                 "HL_TICKERS": "off", "HL_INDEX": "off", "PREOPEN_15M": "on", "PREOPEN_MARKETS": "btc,zhipu,skhynix"}
        for lead in ("on", "off"):
            trade.update(hk="2026/11/06 10:00:00", kr="2026-11-06T11:00:00+09:00", kr_price="110,000", kr_change="10,000")
            fm = Clock(at(9, 59))
            bot = m.Bot(m.Config.from_env({**quiet, "LEAD_QUOTE": lead}), m.Store(":memory:"), fm, None)
            bot.updown_strike, bot.updown_roll = nothing, lambda now_ms: None
            for mkt in bot.updowns.values():
                mkt.refresh = nothing
            ctl, api, clock = tp.controller(PREOPEN_MARKETS="btc,zhipu,skhynix")
            ctl.owner.updowns, ctl.owner.stocks = bot.updowns, bot.stocks

            async def look(now, fetch=True):
                fm.now = clock.ms = now
                m.SOURCE_HEALTH.hosts.clear()
                if fetch:
                    await bot.stocks.refresh_live(now, force=True)
                await bot.refresh_updown(now)
                ctl.card_checked_ms = -10 ** 15
                await ctl.check_cards(now)
                return ctl.card_holds.get(zh.key, ""), ctl.card_holds.get(sk.key, "")

            real = m.http_get
            m.http_get = feeds
            try:
                self.assertEqual(await look(at(10, 2)), ("", ""), lead)
                for minute in (4, 11, 45):
                    held = await look(at(10, minute))
                    self.assertEqual(held, (f"智谱 交易时段里成交时间 {minute} 分钟没动（临停或 VI）", f"SK 海力士 交易时段里成交时间 {minute} 分钟没动（临停或 VI）"),
                                     (lead, minute))
                    if minute == 11:
                        self.assertIsNone(bot.updowns[zh.key].lead, "the card's own quote is gone at ten minutes: the hold is not")
                trade.update(hk="2026/11/06 10:45:30", kr="2026-11-06T11:45:30+09:00")  # trading again
                self.assertEqual(await look(at(10, 46)), ("", ""), lead)
                trade.update(kr="2026-11-06T11:46:00+09:00", kr_price="128,000", kr_change="28,000")  # SK at 128,000: within 2% of its limit up (130,000)...
                self.assertEqual((await look(at(10, 47)))[1], "SK 海力士 现价 128,000.00 距涨停 130,000.00 不足 2%", lead)
                before = await look(at(11, 0))
                self.assertEqual(before[1], "SK 海力士 现价 128,000.00 距涨停 130,000.00 不足 2%", f"{lead}: ...not trading, still held")
                # the fetches stop (the feed's own round fails): nothing judged anew a minute on — 1.155.30 (the eighth outside audit,
                # 12-17): a hold in force stays while the stocks trade (it lifted here, and the next hour's windows were bid again at
                # the limit), said so; a card not held is not held for it
                self.assertEqual(await look(at(11, 1, 30), fetch=False), tuple(h + p.STALE_HOLD if h else "" for h in before), lead)
                self.assertTrue(all(before), "both held before the feed went quiet: 智谱 by its still trade time, SK by its limit")
            finally:
                m.http_get = real
                m.SOURCE_HEALTH.hosts.clear()
            ctl.ledger.close()

    # --- A §4 (b) --------------------------------------------------------------------------------------------------------------
    async def test_the_account_snapshot_finds_by_its_rows_what_the_walk_of_every_record_found(self):
        """The same fills, ids and records saved as account's walk of every record — found by the rows; every record walked
        where the index cannot answer for certain (an order known by Predict's answer's hash, not its own)."""
        async def run(walk_all: bool, api_hash: bool):
            markets = [tp.market(at=NOW + k * 900_000, mid=100 + k) for k in range(1, 5)]
            ctl, api, clock = tp.controller(markets, PREOPEN_MARKETS="btc", PREOPEN_LEVELS="47x30", PREOPEN_DEEP_AHEAD_MINUTES="0",
                                            PREOPEN_AHEAD_MINUTES="120")
            await placed_ladder(ctl, clock, "")
            rows = list(ctl.ledger.rows.values())
            self.assertEqual(len(rows), 8)
            hashes = [o["hash"] for r in rows for o in r["orders"].values()]
            api.rows[hashes[0]]["amountFilled"] = str(int(api.rows[hashes[0]]["amount"]) // 2)  # part filled
            api.rows[hashes[3]]["amountFilled"] = str(int(api.rows[hashes[3]]["amount"]) // 4)
            api.rows[hashes[6]]["amountFilled"] = api.rows[hashes[6]]["amount"]  # filled whole, the list not caught up yet
            rows[4]["orders"]["up"].pop("id")  # an order whose answer went missing: its id from the list
            ctl.ledger.save(rows[4])
            if api_hash:  # Predict's answer named another hash: the list shows that one
                order = rows[5]["orders"]["down"]
                row = api.rows.pop(order["hash"])
                other = "0x" + "ab" * 32
                row["order"] = dict(row["order"], hash=other)
                api.rows[other] = row
                order["api_hash"] = other
                api.rows[other]["amountFilled"] = str(int(row["amount"]) // 5)
                ctl.ledger.save(rows[5])
            api.rows["0x" + "cd" * 32] = {"id": "999", "order": {"hash": "0x" + "cd" * 32, "makerAmount": str(L.to_wei(1)), "takerAmount": str(L.to_wei(2)),
                                                                 "side": 0}, "amount": str(L.to_wei(2)), "amountFilled": str(L.to_wei(1)), "status": "OPEN"}  # somebody else's
            seen = []
            real = ctl.snapshot_pairs
            ctl.snapshot_pairs = (lambda by_hash: list(ctl.ledger.rows.values())) if walk_all else (lambda by_hash: seen.append(real(by_hash)) or seen[-1])
            saved = []
            save_many = ctl.ledger.save_many
            ctl.ledger.save_many = lambda pairs: (saved.append(sorted(x["slug"] for x in pairs)), save_many(pairs))
            clock.ms += 5_000
            await ctl.account()
            out = copy.deepcopy({k: r["orders"] for k, r in ctl.ledger.rows.items()})
            on_disk = {slug: json.loads(body)["orders"] for slug, body in ctl.ledger.conn.execute("SELECT slug, body FROM pairs")}
            await finish(ctl)
            return out, on_disk, saved, seen, len(rows)

        for api_hash in (False, True):
            walked = await run(True, api_hash)
            found = await run(False, api_hash)
            self.assertEqual(found[0], walked[0], api_hash)
            self.assertEqual(found[1], walked[1], api_hash)
            self.assertEqual(found[2], walked[2], api_hash)
            self.assertTrue(any(o.get("filled") for r in found[0].values() for o in r.values()), "fills were read")
            self.assertTrue(all(o.get("id") for r in found[0].values() for o in r.values()), "the missing id was read off the list")
            self.assertEqual(len(found[3][0]), found[4] if api_hash else 4, "by the rows; every record where the index cannot say")

    # --- A §4 (c) --------------------------------------------------------------------------------------------------------------
    async def test_the_turns_due_cancels_go_out_before_the_hours_archive(self):
        ctl, api, clock = tp.controller()
        c = p.candidate(tp.market(), NOW, ctl.owner.config, ctl.settings)
        await ctl.place_pair(c)
        pair = ctl.ledger.rows[c["slug"]]
        clock.ms = pair["cancel_ms"]
        order = []
        cancel_many, archive, purge = ctl.cancel_many, ctl.archive, ctl.purge

        async def cancelling(pairs, why, **kw):
            order.append("cancel")
            return await cancel_many(pairs, why, **kw)
        ctl.cancel_many = cancelling
        ctl.archive = lambda now: (order.append("archive"), archive(now))[1]
        ctl.purge = lambda now: (order.append("purge"), purge(now))[1]
        ctl.archived_ms = ctl.purged_ms = clock.ms - 10 * p.ARCHIVE_EVERY_MS  # the hour's archive and the purge due this turn
        task = asyncio.create_task(ctl.cancellation_loop())
        try:
            await until(lambda: "purge" in order)
        finally:
            ctl.stop.set()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(order[:3], ["cancel", "archive", "purge"])
        self.assertEqual(sorted(api.removed), sorted(o["id"] for o in pair["orders"].values()))
        await finish(ctl)

    def test_the_archive_counts_what_it_takes_in_without_counting_itself(self):
        """archived_count goes up by the records the archive did not hold — a record moved twice (saved again after its move)
        is not counted twice — and is the archive's own count, without a COUNT(*) a chunk."""
        with tempfile.TemporaryDirectory() as folder:
            led, saved, moved = ts.build(pathlib.Path(folder) / "a.sqlite3", windows=20)
            self.assertEqual(led.archived_count, led.archive_count())
            again = json.loads(led.conn.execute("SELECT body FROM archive LIMIT 1").fetchone()[0])
            led.save(again)  # saved again after its move by a task that still had it
            statements = []
            led.conn.set_trace_callback(statements.append)
            self.assertEqual(led.archive_old(ts.NOW), 1)
            led.conn.set_trace_callback(None)
            self.assertFalse([s for s in statements if "COUNT(" in s.upper()], statements)
            self.assertEqual(led.archived_count, led.archive_count(), "the record the archive held already: not counted again")
            led.close()

    # --- B P2-07 ---------------------------------------------------------------------------------------------------------------
    def test_the_archives_records_over_30_days_old_go_their_counts_stay(self):
        """The records of windows 45 and 35 days old are deleted from the archive, those of 20 and 5 days ago stay; a window with
        a working record (a filled level) keeps its archived ones; the review — every count of it — is what it was, read from
        the file afresh, brought up to date from counts kept before, or after a restart; nothing of a fill is touched."""
        now = ts.NOW
        with tempfile.TemporaryDirectory() as name:
            folder = pathlib.Path(name)
            led = p.Ledger(str(folder / "purge.sqlite3"))
            saved = []
            for days in (45, 35, 20, 5):  # (made, and so moved into the archive, about in the order of their windows: as the hourly pass does)
                for card in range(len(ts.CARDS)):
                    span = ts.CARDS[card][2]
                    for k in range(50):
                        start = now - days * m.DAY_MS - k * span
                        for level in range(len(ts.LEVELS)):
                            filled = level == 0 and k % 10 == 0
                            saved.append(ts.pair(card, start, level, up=ts.LEVELS[0][1] if filled else 0.0, result="up" if filled else ""))
            for card in range(len(ts.CARDS)):
                for level in range(len(ts.LEVELS)):
                    saved.append(ts.pair(card, now + m.DAY_MS, level, "open", "active", False))  # tomorrow's: resting
            led.save_many(saved)
            self.assertEqual(led.archive_old(now), 3 * 4 * (50 * 4 - 5))
            total = led.archived_count
            self.assertEqual(total, 2340)
            filled_before = {k: copy.deepcopy(r) for k, r in led.rows.items() if r["orders"]["up"]["filled"]}
            rows = list(led.rows.values())
            kept = p.archive_share(led, rows)  # counts read before (kept in memory, as the live bot keeps them)
            before = ts.dumped(p.review(rows, now, kept))
            self.assertEqual(before, ts.exact(saved, now))
            p.share_save(led.conn, kept)
            cutoff = now - p.PURGE_AFTER_MS
            gone = led.purge_archive(now, budget_s=0.0)  # a pass's time used up at once: one page's windows
            self.assertTrue(0 < gone <= 4 * p.PURGE_PAGE, gone)
            for _ in range(100):
                if not led.purge_archive(now):
                    break
            archived = [json.loads(b) for (b,) in led.conn.execute("SELECT body FROM archive")]
            old = [r for r in archived if r["start_ms"] < cutoff]
            self.assertEqual(len(old), 3 * 2 * 5 * 3, "the old windows with a working record (a filled level) keep their archived levels")
            self.assertTrue(all(p.window_of(r) in led.windows for r in old))
            self.assertEqual(sum(1 for r in archived if r["start_ms"] >= cutoff), 3 * 2 * (50 * 4 - 5), "the young ones all stay")
            self.assertEqual(led.purged_count, 3 * 2 * 45 * 4)
            self.assertEqual((led.archived_count, p.archive_rows(led.path), led.archive_count() + led.purged_count), (total, total, total))
            self.assertEqual({k: r for k, r in led.rows.items() if r["orders"]["up"]["filled"]}, filled_before, "nothing of a fill touched")
            self.assertEqual(led.purge_archive(now), 0, "nothing more that old")
            rows = list(led.rows.values())
            self.assertEqual(ts.dumped(p.review(rows, now, p.archive_share(led, rows))), before, "read afresh: the counts kept stand for the deleted")
            self.assertEqual(ts.dumped(p.review(rows, now, p.ArchiveShare.read(led.conn, led.path, rows, kept))), before, "brought up to date: the same")
            work = p.ShareWork(led.conn, led.path, rows)
            self.assertEqual((work.fresh, work.rows_left, work.total), (True, led.archive_count(), led.archive_count()))
            while work.step(50):
                pass
            self.assertEqual(ts.dumped(p.review(rows, now, work.share)), before)
            led.close()
            # a restart: the counts of what was deleted are in the file, and so is the share kept before the purge
            led = p.Ledger(str(folder / "purge.sqlite3"))
            self.assertEqual((led.archived_count, led.purged_count), (total, 1080))
            rows = list(led.rows.values())
            self.assertEqual(ts.dumped(p.review(rows, now, p.archive_share(led, rows))), before)
            self.assertEqual(ts.dumped(p.review(rows, now, p.ArchiveShare.read(led.conn, led.path, rows, p.share_load(led.conn, led.path)))), before)
            # the mode off: the file's tidy deletes them as well (archive_file)
            led.close()
        with tempfile.TemporaryDirectory() as name:
            path = str(pathlib.Path(name) / "off.sqlite3")
            led = p.Ledger(path)
            led.save_many([ts.pair(card, now - 40 * m.DAY_MS - k * ts.CARDS[card][2], level) for card in range(3) for k in range(200) for level in range(4)]
                          + [ts.pair(card, now + m.DAY_MS, 0, "open", "active", False) for card in range(3)])
            led.close()
            self.assertEqual(p.archive_file(path, now), 2400)
            led = p.Ledger(path)
            self.assertEqual((led.archived_count, led.archive_count() < 2400, led.purged_count > 0), (2400, True, True))
            led.close()
        # an archive no larger than the review reads record by record (LiveBot.PREOPEN_ARCHIVE_WALK): nothing deleted
        with tempfile.TemporaryDirectory() as name:
            led = p.Ledger(str(pathlib.Path(name) / "small.sqlite3"))
            led.save_many([ts.pair(0, now - 40 * m.DAY_MS - k * 300_000, level) for k in range(100) for level in range(4)] + [ts.pair(0, now + m.DAY_MS, 0, "open", "active", False)])
            self.assertEqual(led.archive_old(now), 400)
            self.assertEqual((led.purge_archive(now), led.archive_count()), (0, 400))
            led.close()

    # --- B P2-03(4) ------------------------------------------------------------------------------------------------------------
    def test_a_market_both_strategies_hold_waits_as_one_event(self):
        now = NOW + 3 * 3600_000
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), m.Store(":memory:"), types.SimpleNamespace(now_ms=lambda: now, config=None), None)
        # the model trader's real order (a "live" block): with the pre-open fills, the real money's EV alone (B P2-03(1))
        trades = [{"status": "filled", "shares": 10, "payout": None, "opened": NOW + 3600_000, "market_id": "123", "market": "BTC-15M",
                   "live": {"order_id": "0xabc"}}]
        rows = [{"slug": "btc-updown-15m-1", "key": "BTC-15M", "market_id": 123, "start_ms": NOW + 3600_000, "name": "BTC 15 分钟",
                 "orders": {"up": {"state": "final", "filled": 20}, "down": {"state": "removed"}}}]
        self.assertEqual(p.ev_pending(rows)[0]["event"], m.ev_event(123))
        bot.preopen_rows = lambda: rows
        self.assertEqual(bot.sim_ev(trades)["pending"], 1, "one market, one result: one event")
        rows[0]["market_id"] = 124
        self.assertEqual(bot.sim_ev(trades)["pending"], 2)
        rows[0].pop("market_id")  # (an older record without its market: by its window)
        self.assertEqual(p.ev_pending(rows)[0]["event"], "key:preopen:btc-updown-15m-1")


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(Audit6PreopenTests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("AUDIT6_PREOPEN_OK")
