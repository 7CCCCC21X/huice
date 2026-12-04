"""1.155.10 — outside audits of 12-04, A R02 (the owner's choice, 12-04: 改; it reverses TESTING.md 1.154.33【9】):

the pre-open mode not running and its ledger file unreadable (damaged, a full or read-only volume) counted 0 in the day's loss
stop, so the model trader and the rule taker went on as if the mode had lost nothing today (−$35 against a $30 cap, and a $1
order passed). Now the day is unknown (LiveBot.preopen_unread): no new order of either goes out until it reads
(preopen_day_hold: live_room, live_send_block, RuleTaker.block), no stop is written and nothing withdrawn, the owner is told once
(⚠️) and again when it reads (✅); a stop the day's figure crosses once it reads trips as before; a file that is not there is
still nothing lost (0), and with no loss limit nothing is held.

Run: python tests/test_audit6_r02.py
"""
import asyncio
import dataclasses
import json
import pathlib
import sqlite3
import sys
import tempfile
import time
import types
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as p
import rules as R

# test_trading's fakes (FakeApi, make_bot, step, hsi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, step, hsi, NOW, world = T["make_bot"], T["step"], T["hsi"], T["NOW"], T["world"]

HELD = "预挂记录读不出来"
PROBE = {"live": {"want": {"shares": 2}, "events": [{"at": NOW}]}, "maker": True, "price": 0.5, "order": 2}  # a $1 order, decided now


def ledger(path: str, pnl: float) -> None:
    """The pre-open mode's ledger file with today's (Beijing) accounted P&L at ``pnl``."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE pairs (slug TEXT PRIMARY KEY, body TEXT NOT NULL)")
    conn.execute("INSERT INTO pairs VALUES (?,?)", ("btc-x", json.dumps({"slug": "btc-x", "accounted": True, "accounted_day": m.beijing_day(NOW / 1000),
                                                                        "pnl": pnl, "orders": {}})))
    conn.commit()
    conn.close()


def broken(path):
    raise sqlite3.OperationalError("disk I/O error")


def market():
    return hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)  # fair 70¢: a 55¢ maker and a 58¢ taker both go out when nothing holds them


async def bot_on(path: str, **env):
    bot = make_bot(**{"PREOPEN_DB": path, "LIVE_MAX_DAILY_LOSS_USD": "30", "RULE_TAKER": "on", **env})
    notes: list[tuple[str, str]] = []
    bot.live_notify = lambda text, key="": notes.append((key, text)) or True
    await bot.live_prepare()
    world["markets"] = [market()]
    await bot.live_prefetch(NOW)
    assert bot.live.ready and bot.preopen is None
    return bot, notes


def creates(bot) -> int:
    return sum(kind == "create" for kind, _ in bot.live.api.calls)


def a_minute_on(bot) -> None:
    """The failed read's minute over (preopen_file_day keeps a failure that long): the next look reads the file again."""
    with mock.patch("time.monotonic", return_value=time.monotonic() + 61):
        bot.preopen_pnl()


async def held_then_resumed() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = str(pathlib.Path(folder) / "bot.preopen.sqlite3")
        ledger(path, -20.0)  # within the $30 cap: once it reads, nothing stops
        bot, notes = await bot_on(path)
        assert bot.preopen_pnl() == -20.0 and bot.preopen_day_hold() == "", "control: the file reads"
        bot.preopen_day_read = None  # (as a start or a stop drops it: read afresh)
        taker = R.RuleTaker(bot)
        with mock.patch.object(p, "read_rows", broken):
            assert bot.preopen_pnl() == 0.0, "the sum still counts 0 (the figures and the page go on)"
            hold = bot.preopen_day_hold()
            assert HELD in hold and "disk I/O error" in hold and "自动恢复" in hold, hold
            assert HELD in bot.live_room({}, world["markets"][0], "up", 0.58, 100), "the model trader decides nothing new"
            assert HELD in bot.live_send_block(PROBE, bot.sim_trades(), NOW), "nor sends a decision made before"
            assert HELD in taker.block(5.0), "the rule taker places nothing"
            assert HELD in taker.block(5.0, net=True)
            await step(bot, NOW, market())
            assert creates(bot) == 0, bot.live.api.calls
            bot.live_check_kill(bot.sim_trades(), NOW)
            assert bot.live_kill_record() == {} and bot.live_killed() == "", "no stop written: the loss it cannot count is not a loss"
            assert any(line.startswith("⚠️ " + HELD) for line in bot.live_text(NOW).split("\n")), "/live says why nothing goes out"
            told = [text for key, text in notes if key == "preopen:unread"]
            assert len(told) == 1 and "先不开新单" in told[0] and "disk I/O error" in told[0], notes
            for _ in range(5):
                bot.preopen_day_hold(), bot.preopen_pnl()
            assert len([k for k, _ in notes if k == "preopen:unread"]) == 1, "told once, not at every look"
        # the file reads again — within the minute the failure is kept (no read at every gate) ...
        with mock.patch("time.monotonic", return_value=time.monotonic() + 30):
            assert HELD in bot.preopen_day_hold()
        # ... a minute on it is read: the hold ends by itself, said
        a_minute_on(bot)
        assert bot.preopen_day_hold() == "" and bot.preopen_pnl() == -20.0
        assert [k for k, _ in notes if k == "preopen:read"] == ["preopen:read"], notes
        assert taker.block(5.0) == "", taker.block(5.0)
        await step(bot, NOW, market())
        assert creates(bot) == 2, "both orders out once it reads"
        assert not any(line.startswith("⚠️ " + HELD) for line in bot.live_text(NOW).split("\n"))
    print("HELD_THEN_RESUMED_OK")


async def trips_once_read() -> None:
    """The day's real figure past the line: the stop trips as soon as the file reads (the hold never wrote one)."""
    with tempfile.TemporaryDirectory() as folder:
        path = str(pathlib.Path(folder) / "bot.preopen.sqlite3")
        ledger(path, -35.0)
        bot, notes = await bot_on(path)
        with mock.patch.object(p, "read_rows", broken):
            bot.live_check_kill(bot.sim_trades(), NOW)
            assert bot.live_killed() == "" and HELD in bot.live_send_block(PROBE, bot.sim_trades(), NOW)
        a_minute_on(bot)
        bot.live_check_kill(bot.sim_trades(), NOW)
        assert "−$35.00" in bot.live_killed(), bot.live_killed()
        assert bot.live_send_block(PROBE, bot.sim_trades(), NOW).startswith("今日停止开新仓"), bot.live_send_block(PROBE, bot.sim_trades(), NOW)
        assert [k for k, _ in notes if k in ("preopen:unread", "preopen:read")] == ["preopen:unread", "preopen:read"], notes
    print("TRIPS_ONCE_READ_OK")


async def flag_and_edges() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = str(pathlib.Path(folder) / "bot.preopen.sqlite3")
        ledger(path, -35.0)
        # today's stop already written (the line crossed while the figure read): it stands as it was
        bot, notes = await bot_on(path)
        bot.store.put("live:killed", {"day": m.beijing_day(NOW / 1000), "why": "今日已结算亏损 −$35.00 达到 LIVE_MAX_DAILY_LOSS_USD $30", "at": NOW - 60_000})
        with mock.patch.object(p, "read_rows", broken):
            assert bot.live_send_block(PROBE, bot.sim_trades(), NOW).startswith("今日停止开新仓：今日已结算亏损 −$35.00")
            bot.live_check_kill(bot.sim_trades(), NOW)
            assert bot.live_kill_record()["at"] == NOW - 60_000, "the record untouched"

        # no loss limit set: nothing to judge, nothing held, nobody told
        bot, notes = await bot_on(path, LIVE_MAX_DAILY_LOSS_USD="0")
        with mock.patch.object(p, "read_rows", broken):
            assert bot.preopen_pnl() == 0.0 and bot.preopen_day_hold() == "" and notes == [], notes
            await step(bot, NOW, market())
            assert creates(bot) == 2

        # LIVE=pause: held all the same (no order goes out anyway), the owner not told — nothing of theirs waits on it
        bot, notes = await bot_on(path)
        bot.config = dataclasses.replace(bot.config, live_mode="pause")
        with mock.patch.object(p, "read_rows", broken):
            assert bot.preopen_pnl() == 0.0 and HELD in bot.preopen_day_hold() and notes == [], notes

        # a controller holds the ledger (running, its records in memory): the day reads, the hold ends
        bot, notes = await bot_on(path)
        with mock.patch.object(p, "read_rows", broken):
            assert HELD in (bot.preopen_pnl(), bot.preopen_day_hold())[1]
        bot.preopen = types.SimpleNamespace(alive=True, winding="", daily_pnl=lambda: -5.0)
        assert bot.preopen_pnl() == -5.0 and bot.preopen_day_hold() == "" and [k for k, _ in notes] == ["preopen:unread", "preopen:read"], notes
        # ...a stopped one whose records do not read either: held
        def fails():
            raise sqlite3.OperationalError("database disk image is malformed")
        bot.preopen = types.SimpleNamespace(alive=False, winding="", daily_pnl=fails)
        assert bot.preopen_pnl() == 0.0 and "malformed" in bot.preopen_day_hold(), bot.preopen_day_hold()
        bot.preopen = None

    # a mode that never ran has no file: nothing lost, nothing held (as since 1.154.82: looked at again a minute on)
    with tempfile.TemporaryDirectory() as folder:
        bot, notes = await bot_on(str(pathlib.Path(folder) / "none.sqlite3"))
        assert bot.preopen_pnl() == 0.0 and bot.preopen_day_hold() == "" and notes == []
        await step(bot, NOW, market())
        assert creates(bot) == 2
    print("FLAG_AND_EDGES_OK")


async def wind_down_looked_at_again() -> None:
    """The mode off, its file holding two orders that may rest, the file unreadable: no wind-down could start, and nothing looked
    again until the next settings save or restart (preopen_left was (0, 0)). Now it is looked at again by itself — a minute on,
    then less often — and the wind-down starts once it reads."""
    with tempfile.TemporaryDirectory() as folder:
        path = str(pathlib.Path(folder) / "bot.preopen.sqlite3")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE pairs (slug TEXT PRIMARY KEY, body TEXT NOT NULL)")
        start = NOW + 3 * 3_600_000
        conn.execute("INSERT INTO pairs VALUES (?,?)", ("btc-later", json.dumps({
            "slug": "btc-later", "phase": "active", "start_ms": start, "expires": (start - 10_000) // 1000,
            "orders": {"up": {"id": "9001", "state": "open", "filled": 0}, "down": {"id": "9002", "state": "open", "filled": 0}}})))
        conn.commit()
        conn.close()
        bot, notes = await bot_on(path)
        assert not bot.config.preopen.enabled
        started = []

        class Winding:  # a stand-in controller that only records the wind-down it was started for
            def __init__(self, owner):
                self.settings, self.alive, self.stop, self.error, self.winding = owner.config.preopen, True, asyncio.Event(), "", ""
                self.ledger = types.SimpleNamespace(close=lambda: None, rows={})
                started.append(self)

            def wind_down(self, reason):
                self.winding = reason

            def daily_pnl(self):
                return 0.0

            async def run(self):
                try:
                    await self.stop.wait()
                finally:
                    self.alive = False
        bot.preopen_factory = Winding
        bot.PREOPEN_LEFT_RETRY_S = (0.05, 0.1)
        with mock.patch.object(p, "read_rows", broken):
            assert bot.preopen_left() is None and bot.preopen_leftovers() == 0
            await bot.preopen_apply()
            assert started == [] and bot.preopen is None
            assert bot.preopen_retry_task is not None and not bot.preopen_retry_task.done(), "looked at again by itself"
            for _ in range(40):  # still unreadable: looked at again, less often
                await asyncio.sleep(0.01)
            assert started == [] and bot.preopen_left_misses >= 2, bot.__dict__.get("preopen_left_misses")
        for _ in range(100):
            if started:
                break
            await asyncio.sleep(0.01)
        assert [s.winding for s in started] == ["预挂模式关着，但上次还有挂单没撤完"], started
        assert "preopen_left_misses" not in bot.__dict__
        await bot.preopen_stop("测试结束")
    print("WIND_DOWN_LOOKED_AT_AGAIN_OK")


async def stand_in_owner() -> None:
    """The rule taker's tests' stand-in owners have no preopen_day_hold: block() goes on without it."""
    owner = types.SimpleNamespace(config=m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64,
                                                            "RULE_TAKER": "on", "LIVE_MAX_DAILY_LOSS_USD": "100"}),
                                  market=types.SimpleNamespace(now_ms=lambda: NOW), store=m.Store(":memory:"), stopping=asyncio.Event(),
                                  live=types.SimpleNamespace(wallet=types.SimpleNamespace(maker="0x" + "1" * 40, sign_order=lambda *a: ("0x1", "0x2")),
                                                             ready=True, not_ready_why="", api=types.SimpleNamespace(blocked_until=0.0), usd=lambda: 1000.0),
                                  live_paused=lambda: "", live_killed=lambda: "", sim_trades=lambda: {}, live_daily_pnl=lambda trades, now: 0.0,
                                  preopen_pnl=lambda: 0.0, live_loss_floor=lambda cap: -cap, live_notify=lambda text, key="": None)
    assert R.RuleTaker(owner).block(5.0) == ""
    print("STAND_IN_OWNER_OK")


async def main() -> None:
    await held_then_resumed()
    await trips_once_read()
    await flag_and_edges()
    await wind_down_looked_at_again()
    await stand_in_owner()
    print("AUDIT6_R02_OK")


asyncio.run(main())
