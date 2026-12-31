"""1.155.53 — 急涨急跌时撤掉一边 (PREOPEN_BTC5_SURGE; the owner's go-ahead of 12-29): over the last PREOPEN_BTC5_SURGE_SECONDS before the next BTC
5-minute round, BTC up by PREOPEN_BTC5_SURGE_PCT on where it was five minutes before takes that round's bids on Up off the book, down by as
much those on Down. The other side rests to its cancel time, every other round is left alone, what was withdrawn is not placed again. Off
unless switched on; a change of the three settings holds at the next look, nothing resting is touched and the mode is not started again.

Run: python tests/test_preopen_surge.py
"""
import asyncio
import copy
import csv
import dataclasses
import datetime as dt
import io
import json
import re
import sys
import tempfile
import types
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as p
import test_preopen as TP

_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
TR = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), TR)  # (its make_bot; it runs a loop of its own as it is read)

S = 1000
START = int(dt.datetime(2026, 11, 9, 23, 30, tzinfo=m.BEIJING).timestamp() * 1000)  # a Monday night's round, the one looked at
BTC = 100_000.0
ON = {"PREOPEN_BTC5_SURGE": "on"}
BASE = {"PREOPEN_MARKETS": "btc5", "PREOPEN_LEVELS": "48x20,47x30", "PREOPEN_SHARES": "10", "PREOPEN_CANCEL_SECONDS": "3", "PREOPEN_EXPIRY_SECONDS": "1"}


class Candles:
    """Binance's 1-second candles (core.binance_spot): the price at a second by ``at``, every request kept; ``down``: what it raises."""

    def __init__(self, clock) -> None:
        self.clock, self.asked, self.down, self.at = clock, [], None, lambda second: BTC

    async def __call__(self, path, **params):
        self.asked.append((self.clock.ms, path, params))
        if self.down:
            raise self.down
        first = params["startTime"] // 1000
        return [[s * 1000, "0", "0", "0", str(self.at(s)), "0", s * 1000 + 999] for s in range(first, min(first + params["limit"], self.clock.ms // 1000 + 1))]


async def book(rounds: int = 2, db: str = "", before_s: int = 600, **env):
    """The mode with ``rounds`` BTC 5-minute rounds resting from START on, three levels a side each, the clock ``before_s`` before START."""
    ctl, api, clock = TP.controller([TP.market(at=START + k * 300 * S, mid=300 + k, minutes=5) for k in range(rounds)],
                                    **{**BASE, "STATE_DB": db or ":memory:", **env})
    clock.ms = START - before_s * S
    ctl.account_at = clock.ms
    ctl.told = []
    ctl.owner.live_notify = lambda text, key="", **kw: ctl.told.append((key, text)) or True
    if rounds:
        await place(ctl)
        assert len(ctl.ledger.rows) == 3 * rounds, list(ctl.ledger.rows)
    m.binance_spot = api.candles = Candles(clock)
    api.batches = []
    removing = api.remove_orders

    async def remove_orders(ids):  # (each request, and the moment it went out; one off the book already is nothing to remove: "noop", in Predict's own words)
        api.batches.append((clock.ms, list(ids)))
        gone = {r["id"] for r in api.rows.values() if r["status"] != "OPEN"}
        said = await removing([i for i in ids if i not in gone])
        return {"removed": said["removed"], "noop": [*said["noop"], *(i for i in ids if i in gone)]}
    api.remove_orders = remove_orders
    return ctl, api, clock


async def place(ctl) -> None:
    """One discovery pass, every level queued put on the book as the placement workers would."""
    await ctl.discover()
    for name, (_, c) in list(ctl.parked.items()):  # (a listing's deeper levels, their wait over)
        del ctl.parked[name]
        ctl.queue.put_nowait((p.queue_rank(c), name, c))
    while not ctl.queue.empty():
        c = ctl.queue.get_nowait()[2]
        c.pop("deep_wait", None)
        assert await ctl.place_pair(c) == "", c["slug"]
        ctl.queued.discard(c["slug"])


def price(ctl, value: float, age_ms: int = 0) -> None:
    """The last trade the spot stream pushed."""
    ctl.owner.binance_streams = {"spot": types.SimpleNamespace(latest={"BTCUSDT": {"price": str(value), "time": ctl.now() - age_ms}})}


async def drain(ctl) -> None:
    """The tasks the loop began, ended and pruned as at the end of its turn."""
    await asyncio.gather(*list(ctl.settling.values()), return_exceptions=True)
    for t in ctl.settling.values():
        assert t.cancelled() or t.exception() is None, t.exception()
    ctl.settling.clear()


async def look(ctl, clock, before_s: float, move: float | None = 0.0, base: float = BTC) -> None:
    """A look ``before_s`` seconds before START with BTC ``move`` percent off ``base`` (None: no push)."""
    clock.ms = int(START - before_s * S)
    if move is not None:
        price(ctl, base * (1 + move / 100))
    ctl.check_surge(clock.ms)
    await drain(ctl)


def flat(ctl, value: float = BTC, first_s: int = 420, last_s: int = 0) -> None:
    """Every second from ``first_s`` to ``last_s`` before START at ``value``, as the pushes left them."""
    for s in range(first_s, last_s, -1):
        ctl.trail.add(START - s * S, value)


def ids(ctl, side: str, k: int = 0) -> list[str]:
    """The orders of a side of the round ``k`` after START, every level."""
    return sorted((pair["orders"][side]["id"] for pair in ctl.ledger.window_rows(f"btc-updown-5m-{START // 1000 + 300 * k}")), key=int)


def pairs(ctl, k: int = 0) -> list[dict]:
    return sorted(ctl.ledger.window_rows(f"btc-updown-5m-{START // 1000 + 300 * k}"), key=lambda x: x["level"])


def saved(ctl, k: int = 0) -> list[dict]:
    """The same as the ledger's file has them."""
    rows = [json.loads(body) for (body,) in ctl.ledger.conn.execute("SELECT body FROM pairs")]
    return sorted((x for x in rows if x["start_ms"] == START + 300 * S * k), key=lambda x: x["level"])


async def finish(ctl) -> None:
    await TP.PreopenTests.finish(None, ctl)


# --- the settings -------------------------------------------------------------------------------------------------------------------
def the_settings() -> None:
    env = lambda **kw: m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:", "PREOPEN_15M": "on", **kw}).preopen
    s = env()
    assert (s.surge, s.surge_pct, s.surge_seconds) == (False, 0.25, 90), "off unless switched on"
    s = env(PREOPEN_BTC5_SURGE="on", PREOPEN_BTC5_SURGE_PCT="0.3%", PREOPEN_BTC5_SURGE_SECONDS="60")
    assert (s.surge, s.surge_pct, s.surge_seconds) == (True, 0.3, 60)
    assert env(PREOPEN_BTC5_SURGE="on", PREOPEN_BTC5_SURGE_PCT="", PREOPEN_BTC5_SURGE_SECONDS=" ").surge_pct == 0.25
    # nothing that rests goes by them: the same settings to the mode, which is not started again for them (LiveBot.preopen_apply)
    assert s == env() and hash(s) == hash(env()) and s != env(PREOPEN_BTC5_CANCEL_SECONDS="30")

    def refused(*words: str, **kw) -> None:
        try:
            env(**kw)
        except ValueError as error:
            assert all(w in str(error) for w in ("BTC 5 分钟“急涨急跌时撤掉一边”：", *words)), (kw, error)
        else:
            raise AssertionError(kw)
    for bad in ("0.04", "5.1", "-0.25", "abc", "nan", "inf"):
        refused("要填 0.05～5，现在是“" + bad, PREOPEN_BTC5_SURGE_PCT=bad)  # (switch off or on: a value that says nothing is said at once)
    for bad in ("4", "301", "-90", "abc", "60.5"):
        refused("要填 5～300 的整数，现在是“" + bad, PREOPEN_BTC5_SURGE_SECONDS=bad)
    ends = [env(PREOPEN_BTC5_SURGE_PCT=a, PREOPEN_BTC5_SURGE_SECONDS=b) for a, b in (("0.05", "5"), ("5", "300"))]
    assert [(s.surge_pct, s.surge_seconds) for s in ends] == [(0.05, 5), (5.0, 300)], "both ends of each are taken"
    # on, with no time between the card's own cancel time and its entry cut-off in force: it does nothing and says why; no value fails to read for it
    def clash(cancel: int, cutoff: int, seconds: int, **kw) -> None:
        kw["PREOPEN_BTC5_SURGE_SECONDS"] = str(seconds)
        assert env(**ON, **kw).surge_clash == (f"“只看开场前最后几秒”（{seconds} 秒）要比 BTC 5 分钟的撤单时间（{cancel} 秒）大、不超过它的新挂截止（{cutoff} 秒）"), (kw, env(**ON, **kw).surge_clash)
        assert env(**ON, **kw).surge and env(**kw).surge_clash == "", "off: neither is asked"
    clash(20, 180, 20)
    clash(20, 180, 181)
    clash(90, 180, 90, PREOPEN_BTC5_CANCEL_SECONDS="90")
    clash(3, 126, 127, PREOPEN_CANCEL_SECONDS="3", PREOPEN_EXPIRY_SECONDS="1", PREOPEN_BTC5_ENTRY_SECONDS="100")
    for good in ({"PREOPEN_BTC5_SURGE_SECONDS": "21"}, {"PREOPEN_BTC5_SURGE_SECONDS": "180"}, {"PREOPEN_BTC5_CANCEL_SECONDS": "89"},
                 {"PREOPEN_ENTRY_SECONDS": "400", "PREOPEN_BTC5_SURGE_SECONDS": "300"}, {"PREOPEN_BTC5_ENTRY_SECONDS": "300", "PREOPEN_BTC5_SURGE_SECONDS": "300"}):
        s = env(**ON, **good)
        assert s.surge and s.surge_clash == "", (good, s.surge_clash)
    # the switch among Railway's variables under a cancel time saved on the page: that stands, nothing saved is dropped at the start
    base = {"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:", "PREOPEN_15M": "on", **ON}
    for saved_, cancel in (({"PREOPEN_BTC5_CANCEL_SECONDS": "100"}, 100), ({"PREOPEN_CANCEL_SECONDS": "110"}, 110)):
        config, dropped = m.Bot.control_prune(base, saved_)
        assert not dropped and config.preopen.timing("BTC-5M").cancel_seconds == cancel and config.preopen.surge_clash, (saved_, dropped)
    # one of the card's own settings: unread while it is not picked (PREOPEN_OWN_MARKETS)
    s = env(PREOPEN_OWN_MARKETS="btc", PREOPEN_BTC5_SURGE_PCT="abc", **ON)
    assert (s.surge, s.surge_pct) == (False, 0.25)
    assert not m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:", "PREOPEN_BTC5_SURGE_PCT": "abc"}).preopen.enabled, "the mode off: read leniently"


class Mode(p.Controller):
    """The mode as LiveBot starts and stops it, doing nothing meanwhile."""
    made: list = []

    def __init__(self, owner) -> None:
        super().__init__(owner)
        Mode.made.append(self)

    async def run(self) -> None:
        await self.stop.wait()
        self.alive = False


async def applied() -> None:
    """What a save has the bot do about the mode, done (LiveBot.apply_config)."""
    while tasks := [t for t in asyncio.all_tasks() if t.get_name() == "preopen-apply"]:
        await asyncio.gather(*tasks)


async def the_page() -> None:
    """The control page: three settings of BTC 5-minute's own group, saved one at a time; the bot takes them over at once, the running mode
    left as it is (nothing withdrawn, nothing placed again) — where another of the card's own starts it afresh."""
    bot = TR["make_bot"](PREOPEN_15M="on")
    bot.preopen_factory = Mode
    await bot.preopen_apply()
    mode = bot.preopen
    assert isinstance(mode, Mode) and len(Mode.made) == 1
    get = lambda: {s["key"]: s for s in bot.control_payload()["settings"]}
    mine = ["PREOPEN_BTC5_SURGE", "PREOPEN_BTC5_SURGE_PCT", "PREOPEN_BTC5_SURGE_SECONDS"]
    rows = get()
    assert [rows[k]["value"] for k in mine] == ["off", "0.25", "90"] and {rows[k]["group"] for k in mine} == {"预挂5"}, [rows[k] for k in mine]
    listed = [k for k, _, _ in m.CONTROL_KEYS]
    assert [listed.index(k) - listed.index("PREOPEN_BTC5_AHEAD_MINUTES") for k in mine] == [2, 3, 4], "after the card's own seven (and its loss line, another group's)"
    for k in mine[1:]:
        for value in m.CONTROL_FORMS[k]["presets"]:
            assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:", "PREOPEN_15M": "on", **ON, k: value}).preopen.surge, (k, value)
    assert "改了马上生效" in dict((k, hint) for k, _, hint in m.CONTROL_KEYS)["PREOPEN_BTC5_SURGE"]
    before = bot.config.preopen
    got = bot.control_set({"PREOPEN_BTC5_SURGE": "on"})
    assert got["ok"] and bot.config.preopen.surge and bot.config.preopen == before, got
    got = bot.control_set({"PREOPEN_BTC5_SURGE_PCT": "0.4"})
    assert got["ok"] and bot.config.preopen.surge_pct == 0.4 and get()["PREOPEN_BTC5_SURGE_PCT"]["value"] == "0.4", got
    await applied()
    assert bot.preopen is mode and mode.alive and mode.owner.config.preopen.surge_pct == 0.4, "the same controller, the new figures"
    # a value that no longer stands with it: refused with the way out, nothing changed
    got = bot.control_set({"PREOPEN_BTC5_CANCEL_SECONDS": "100"})
    assert not got["ok"] and got["message"] == ("BTC 5 分钟“急涨急跌时撤掉一边”开着时，“只看开场前最后几秒”（90 秒）要比 BTC 5 分钟的撤单时间（100 秒）大、不超过它的新挂截止（180 秒）。"
                                                "先把“只看开场前最后几秒”改到这两个数之间并保存，或者先关掉这个开关，再改别的"), got
    assert bot.config.preopen.btc5_cancel_seconds == 0 and bot.config.preopen.surge
    # the card without settings of its own: its three are not shown and not in force; back with it
    assert bot.control_set({"PREOPEN_OWN_MARKETS": "btc"})["ok"] and not bot.config.preopen.surge and not set(mine) & set(get())
    assert bot.control_set({"PREOPEN_OWN_MARKETS": "btc,btc5"})["ok"] and (bot.config.preopen.surge, bot.config.preopen.surge_pct) == (True, 0.4)
    await applied()
    assert bot.preopen is mode
    assert bot.control_set({"PREOPEN_BTC5_CANCEL_SECONDS": "12"})["ok"]
    await applied()
    assert bot.preopen is not mode and not mode.alive and len(Mode.made) == 2
    await bot.preopen_stop("test")
    await applied()
    bot.store.close()
    # with the mode off too; and one there already (Railway's variables) keeps no other save back
    bot = TR["make_bot"](PREOPEN_15M="off", **ON)
    assert not bot.control_set({"PREOPEN_BTC5_CANCEL_SECONDS": "100"})["ok"] and bot.control_set({"PREOPEN_BTC5_CANCEL_SECONDS": "80"})["ok"]
    bot.store.close()
    bot = TR["make_bot"](PREOPEN_15M="on", PREOPEN_BTC5_CANCEL_SECONDS="100", **ON)
    bot.preopen_factory = Mode
    assert bot.config.preopen.surge_clash and bot.control_set({"PREOPEN_SHARES": "15"})["ok"] and bot.control_set({"PREOPEN_BTC5_SURGE_SECONDS": "110"})["ok"]
    assert bot.config.preopen.surge_clash == ""
    await applied()
    await bot.preopen_stop("test")
    await applied()
    bot.store.close()


# --- the price ----------------------------------------------------------------------------------------------------------------------
def the_trail() -> None:
    t, now = p.PriceTrail(), START
    assert t.move(now) is None and t.near(5) is None
    t.add(now - 300 * S, 100.0)
    assert t.move(now) is None, "the price now is not known"
    t.add(now, 101.0)
    assert round(t.move(now), 6) == 0.01 and round(t.move(now + 999), 6) == 0.01 and round(t.move(now + 5 * S), 6) == 0.01, "a second without a price goes by one up to five seconds older"
    assert t.move(now + 6 * S) is None
    t.add(now + 200, 102.0)
    assert round(t.move(now), 6) == 0.02, "the last trade of a second is its price"
    # the candles fill what is missing and take nothing's place; a row that is none is passed over
    t.fill([[now, 0, 0, 0, "50", 0], [now - 299 * S, 0, 0, 0, "101", 0], ["x"], None, [now + 7 * S, 0, 0, 0, "nan?"], [now + 8 * S, 0, 0, 0, "0"]])
    assert round(t.move(now), 6) == 0.02 and round(t.move(now + S), 6) == round(102 / 101 - 1, 6) and now // S + 7 not in t.at and now // S + 8 not in t.at
    t.fill({"code": -1}), t.fill(None)
    for s in range(2000):
        t.add(now + s * S, 100.0)
    assert len(t.at) <= 900 and min(t.at) > now // S + 1000, (len(t.at), min(t.at) - now // S)
    assert t.move(now + 1999 * S) == 0.0
    t, stale = p.PriceTrail(), START - 86_400 * S  # the push gone silent a day ago: its last second stays, the candles alone go on
    for k in range(40):
        t.add(stale, 90.0)
        t.fill([[now + (300 * k + s) * S, 0, 0, 0, "100", 0] for s in range(300)])
    assert len(t.at) <= 900 and t.move(now + (300 * 40 - 1) * S) == 0.0, len(t.at)


# --- the look -----------------------------------------------------------------------------------------------------------------------
async def off_and_quiet() -> None:
    """Switched off, or BTC short of the threshold, or before the look's time, or the round's cancel time come: nothing goes."""
    ctl, api, clock = await book()
    flat(ctl)
    await look(ctl, clock, 60, +3.0)
    assert not api.batches and not api.candles.asked and ctl.surge_line() == "" and "急涨急跌" not in ctl.status(), "off: not a request, not a word"
    await finish(ctl)
    ctl, api, clock = await book(**ON)
    flat(ctl)
    for before_s, move in ((90, 0.0), (60, +0.2499), (30, -0.2499), (91, +3.0), (3, +3.0), (1, -3.0)):
        await look(ctl, clock, before_s, move)
        assert not api.batches, (before_s, move)
    assert not any(o.get("pulled") for pair in ctl.ledger.rows.values() for o in pair["orders"].values())
    # its seconds past the card's entry cut-off (180), or the card not one of the mode's: not a look, though the switch is on
    card = ctl.settings.markets
    for env, markets in (({"PREOPEN_BTC5_SURGE_SECONDS": "200"}, card), ({"PREOPEN_BTC5_SURGE_SECONDS": "90"}, frozenset({"ETH-5M"}))):
        ctl.owner.config = m.Config.from_env({**ctl.owner.config.env, **env})
        ctl.settings = dataclasses.replace(ctl.settings, markets=markets)
        for before_s in (195, 170, 60):
            await look(ctl, clock, before_s, +3.0)
        assert not api.batches and not api.candles.asked and ctl.surge_start == 0, env
        assert ctl.surge_line() == ("" if markets != card else f"BTC 5 分钟急涨急跌撤一边：开着，但没起作用：⚠️ {ctl.owner.config.preopen.surge_clash}；近 24 小时还没撤过\n"), ctl.surge_line()
    ctl.settings = dataclasses.replace(ctl.settings, markets=card)
    await look(ctl, clock, 60, +3.0)
    assert len(api.batches) == 1, "...and as soon as both are right"
    await finish(ctl)


async def one_side_goes() -> None:
    ctl, api, clock = await book(**ON)
    flat(ctl)
    up, down = ids(ctl, "up"), ids(ctl, "down")
    assert len(up) == len(down) == 3 and len(ids(ctl, "up", 1)) == 3
    said, info = [], p.LOG.info
    p.LOG.info = lambda text, *a: said.append(text % a)
    try:
        await look(ctl, clock, 90, +0.25)
    finally:
        p.LOG.info = info
    assert api.batches == [(START - 90 * S, up)], "every level's bid on Up, in one request; no other"
    assert [x for x in said if "BTC 5 分钟里" in x] == [f"开盘前预挂 btc-updown-5m-{START // 1000}：BTC 5 分钟里 +0.25%，撤掉买涨单 3 张（开场前 90 秒）"], said
    marks = [pair["orders"]["up"] for pair in pairs(ctl)]
    assert all(o["state"] == "removed" and o["pulled"] == {"at": START - 90 * S, "move": 0.0025, "asked": START - 90 * S} and o["gone_ms"] == START - 90 * S for o in marks), marks
    assert all(pair["phase"] == "active" and pair["orders"]["down"]["state"] == "open" and "pulled" not in pair["orders"]["down"] for pair in pairs(ctl))
    assert all(pair["phase"] == "active" and all(o["state"] == "open" for o in pair["orders"].values()) for pair in pairs(ctl, 1)), "the next round is left alone"
    # whatever BTC does next, that side stays off and nothing is asked twice; nothing is placed that near the start either
    for before_s, move in ((88, +0.4), (80, 0.0), (70, -0.1), (60, +0.3)):
        await look(ctl, clock, before_s, move)
    assert len(api.batches) == 1 and ctl.before_send(api.sent[0]) != "", api.batches
    # ...a fall as large after it: the other side too
    await look(ctl, clock, 40, -0.26)
    assert api.batches[1:] == [(START - 40 * S, down)], api.batches
    assert {pair["orders"]["down"]["pulled"]["move"] for pair in pairs(ctl)} == {-0.0026}
    await finish(ctl)


async def the_other_side_rests_to_its_cancel_time() -> None:
    """The cancel time takes what is left, as every round's; the records end in the ordinary way: nothing filled, none of it a strike."""
    ctl, api, clock = await book(**ON)
    flat(ctl)
    down = ids(ctl, "down")
    await look(ctl, clock, 70, +0.5)
    clock.ms = START - 3 * S
    due = ctl.due(clock.ms)
    assert sorted(x["slug"] for x in due) == sorted(x["slug"] for x in pairs(ctl))
    await ctl.cancel_many(due, "到时撤单或真实交易暂停", free=True, patient=False)
    assert sorted(api.batches[-1][1], key=int) == sorted(ids(ctl, "up") + down, key=int) and len(api.batches) == 2, api.batches
    ctl.check_surge(clock.ms)
    assert len(api.batches) == 2, "past the cancel time: no look"
    clock.ms = START + 58 * S
    for pair in pairs(ctl):
        ctl.bookkeep(pair)
        ctl.launch_reconcile(pair)
    await drain(ctl)
    for pair in pairs(ctl):
        assert pair["accounted"] and pair["phase"] == "closed" and pair["pnl"] == 0 and not p.counts_against(pair), pair
        assert {o["state"] for o in pair["orders"].values()} == {"final"}
    await finish(ctl)


async def its_fills_are_booked() -> None:
    """A side partly filled as it goes keeps what it filled, dated no later than it left the book; one filled whole was not withdrawn."""
    ctl, api, clock = await book(**ON)
    flat(ctl)
    up = ids(ctl, "up")
    row = {r["id"]: r for r in api.rows.values()}
    wei = lambda n: str(L.to_wei(n))
    row[up[0]].update(amountFilled=wei(4))                      # 4 of 10, the rest withdrawn
    row[up[1]].update(amountFilled=wei(20), status="FILLED")    # whole before the request came
    api.stuck.add(up[1])                                        # ...so Predict answers noop
    await look(ctl, clock, 80, +0.3)
    first, second, third = (pair["orders"]["up"] for pair in pairs(ctl))
    assert (first["state"], first["filled"], first["gone_ms"]) == ("removed", 0.0, START - 80 * S)
    assert (second["state"], second["filled"]) == ("final", 20.0) and second["fill_ms"] == START - 80 * S
    assert third["state"] == "removed" and ctl.error == ""
    # a minute on, still before the start: the resting pair's look reads what was withdrawn (monitor_pair), and only that
    clock.ms = START - 19 * S
    ctl.account_at, ctl.listed_ids = clock.ms, set(up) | set(ids(ctl, "down"))  # (a snapshot read before the removal still lists them all)
    asked = []
    reading = api.order

    async def order(oid, digest=""):
        asked.append(oid)
        return await reading(oid, digest)
    api.order = order
    for pair in pairs(ctl):
        assert ctl.monitor_reads(pair, clock.ms, True) == (pair["level"] != 1), "a task for a look that would read"
        await ctl.monitor_pair(pair)
    assert asked == [up[0], up[2]], asked
    assert (first["state"], first["filled"], third["state"], third["filled"]) == ("final", 4.0, "final", 0.0)
    assert [x["orders"] for x in saved(ctl)] == [x["orders"] for x in pairs(ctl)], "what was read is written down"
    assert first["fill_ms"] == START - 80 * S and first["fills_seen"] == [[START - 80 * S, 4.0]], "not a minute after it left the book"
    assert not ctl.taken and not any(o.get("taken_off") or o.get("refused") for pair in pairs(ctl) for o in pair["orders"].values()), "nobody else's doing, no refusal"
    assert all(pair["phase"] == "active" for pair in pairs(ctl)) and len(api.batches) == 1, "the other side rests on"
    assert [p.pulled_words(pair) for pair in pairs(ctl)] == ["开场前 80 秒撤涨（+0.30%）", "开场前 80 秒要撤涨，没撤到（+0.30%）", "开场前 80 秒撤涨（+0.30%）"]
    assert p.pulled_words(pairs(ctl, 1)[0]) == "" == p.pulled_words({})
    # one withdrawn as any other is: a fill its record shows later is dated by when it was read, as ever
    other = pairs(ctl)[0]
    order = other["orders"]["down"]
    order.update(state="removed", gone_ms=START - 60 * S)
    ctl.apply_fill(order, {"amount": wei(10), "amountFilled": wei(3), "status": "CANCELLED"}, other)
    assert (order["filled"], order["fill_ms"], order["fills_seen"]) == (3.0, START - 19 * S, [[START - 19 * S, 3.0]]), order
    both = {"up": {"pulled": {"at": START - 39 * S, "move": 0.005}, "gone_ms": START - 39 * S}, "down": {"pulled": {"at": START - 90 * S, "move": -0.0062}, "gone_ms": START - 90 * S}}
    pair = {"start_ms": START, "cancel_ms": START - 3 * S, "price": 0.48, "shares": 10, "orders": both}
    assert p.pulled_words(pair) == "开场前 90 秒撤跌（-0.62%）；开场前 39 秒撤涨（+0.50%）", "in the order they went"
    both["up"]["gone_ms"] = START - 3 * S  # still there at the round's cancel time: that took it off
    assert p.pulled_words(pair) == "开场前 90 秒撤跌（-0.62%）；开场前 39 秒要撤涨，没撤到（+0.50%）"
    await finish(ctl)


async def asked_again_till_it_is_gone() -> None:
    """A request that fails, or an answer that leaves an order out: asked again every SPRINT_MS, whatever BTC does meanwhile."""
    ctl, api, clock = await book(**ON)
    flat(ctl)
    up = ids(ctl, "up")
    fine = api.remove_orders
    api.fails = 1

    async def fails(wanted):
        if api.fails:
            api.fails -= 1
            assert [x["orders"]["up"].get("pulled") for x in saved(ctl)] == [{"at": clock.ms, "move": 0.003, "asked": clock.ms}] * 3, "written down before it is asked for"
            api.batches.append((clock.ms, list(wanted)))
            raise m.RemoteError("timeout: no answer")
        return await fine(wanted)
    api.remove_orders = fails
    await look(ctl, clock, 60, +0.3)
    assert len(api.batches) == 1 and "timeout" in ctl.error and all(pair["orders"]["up"]["state"] == "open" for pair in pairs(ctl))
    assert ctl.surge_line().endswith("；近 24 小时有 3 张没撤到（先被吃完，或没确认撤掉）\n"), ctl.surge_line()
    # off the account's list meanwhile (its answer lost): not one of those the owner may have withdrawn on the website
    ctl.left_list, ctl.listed_ids = dict.fromkeys([*up, *ids(ctl, "down")[:1]], clock.ms), set()
    assert ctl.taken_off_unread() == 1, "the other side's alone"
    ctl.left_list = {}
    await look(ctl, clock, 58.5, 0.0)
    assert len(api.batches) == 1, "not at every turn"
    api.stuck = {up[2]}  # ...and one Predict will not take off: noop, its record OPEN
    await look(ctl, clock, 58, 0.0)
    assert api.batches[1:] == [(START - 58 * S, up)], "BTC back where it was: that side goes all the same"
    first = pairs(ctl)[0]["orders"]["up"]
    assert (first["pulled"], first["gone_ms"]) == ({"at": START - 60 * S, "move": 0.003, "asked": START - 58 * S}, START - 58 * S), first
    assert [pair["orders"]["up"]["state"] for pair in pairs(ctl)] == ["removed", "removed", "open"]
    await look(ctl, clock, 56, -0.1)
    await look(ctl, clock, 55, -0.1)
    api.stuck.clear()
    await look(ctl, clock, 54, -0.1)
    await look(ctl, clock, 52, -0.1)
    assert api.batches[2:] == [(START - 56 * S, [up[2]]), (START - 54 * S, [up[2]])], api.batches
    assert pairs(ctl)[2]["orders"]["up"]["gone_ms"] == START - 54 * S
    await finish(ctl)
    # its answer lost, the request itself carried out: the next one finds it gone — withdrawn, by its record
    ctl, api, clock = await book(**ON)
    flat(ctl)
    fine, reading, read = api.remove_orders, api.order, []
    api.fails = 1

    async def lost(wanted):
        got = await fine(wanted)
        if api.fails:
            api.fails -= 1
            raise m.RemoteError("timeout: no answer")
        pairs(ctl)[2]["orders"]["down"].update(state="final")  # (one the round's own look has read to its end while the request was out)
        return {"removed": ["999999"], "noop": [*wanted, "999998"]}  # (ids it was not asked for: passed over)

    async def order(oid, digest=""):
        read.append(oid)
        return await reading(oid, digest)
    api.remove_orders, api.order = lost, order
    await look(ctl, clock, 60, -0.3)
    await look(ctl, clock, 58, -0.3)
    down = [pair["orders"]["down"] for pair in pairs(ctl)]
    assert [(o["state"], o.get("gone_ms")) for o in down] == [("removed", START - 58 * S)] * 2 + [("final", None)] and read == ids(ctl, "down")[:2], (down, read)
    assert [x["orders"]["down"] for x in saved(ctl)[:2]] == down[:2], "written down"
    await look(ctl, clock, 50, -0.3)
    assert len(api.batches) == 2
    await finish(ctl)
    # nothing there to remove, and its record not to be read: left as it is, the fault noted, asked for again
    for fault, said in ((m.RemoteError("HTTP 502"), "HTTP 502"), (RuntimeError(), "RuntimeError")):
        ctl, api, clock = await book(**ON)
        flat(ctl)
        api.stuck = set(ids(ctl, "up"))
        reading = p.read_order

        async def broken(*a, **kw):
            raise fault
        p.read_order = broken
        try:
            await look(ctl, clock, 60, +0.3)
        finally:
            p.read_order = reading
        assert ctl.error == said and all(pair["orders"]["up"]["state"] == "open" for pair in pairs(ctl)), ctl.error
        await look(ctl, clock, 58, +0.3)
        assert api.batches[1:] == [(START - 58 * S, ids(ctl, "up"))], api.batches
        await finish(ctl)
    # Predict's word that it was removed, and its record still open a minute on: back on the book, asked again
    ctl, api, clock = await book(**ON)
    flat(ctl)
    await look(ctl, clock, 90, +0.3)
    order = pairs(ctl)[0]["orders"]["up"]
    api.rows[order["hash"]]["status"] = "OPEN"
    clock.ms = START - 30 * S
    ctl.account_at, ctl.listed_ids = clock.ms, {order["id"]}
    await ctl.monitor_pair(pairs(ctl)[0])
    assert order["state"] == "open" and "gone_ms" not in order
    await look(ctl, clock, 29, 0.0)
    assert api.batches[1:] == [(START - 29 * S, [order["id"]])] and order["state"] == "removed", api.batches
    await finish(ctl)


async def seen_gone_by_the_look() -> None:
    """The pair's own look (every five seconds) reads the record between a removal and its answer, or after an answer that was lost: withdrawn by this
    mode all the same — said so in the exports and counted."""
    for answer_lost in (False, True):
        ctl, api, clock = await book(**ON)
        flat(ctl)
        up, fine, arrived = ids(ctl, "up"), api.remove_orders, asyncio.Event()
        out = asyncio.Event()

        async def slow(wanted):
            got = await fine(wanted)
            out.set()
            await arrived.wait()
            if answer_lost:
                raise m.RemoteError("timeout: no answer")
            return got
        api.remove_orders = slow
        clock.ms = START - 60 * S
        price(ctl, BTC * 1.003)
        ctl.check_surge(clock.ms)
        await out.wait()
        clock.ms += 300
        ctl.account_at, ctl.listed_ids = clock.ms, set(up) | set(ids(ctl, "down"))  # (a snapshot from before the removal: it lists them all)
        first, *rest = pairs(ctl)
        for pair in pairs(ctl) if answer_lost else [first]:
            assert ctl.monitor_reads(pair, clock.ms, True)
            await ctl.monitor_pair(pair)
        clock.ms += 200
        arrived.set()
        await drain(ctl)
        assert [(x["orders"]["up"]["state"], x["orders"]["up"]["gone_ms"]) for x in pairs(ctl)] == [("removed", START - 60 * S + 300)] + [
            ("removed", START - 60 * S + (300 if answer_lost else 500))] * 2, pairs(ctl)
        assert [p.pulled_words(x) for x in pairs(ctl)] == ["开场前 60 秒撤涨（+0.30%）"] * 3, [p.pulled_words(x) for x in pairs(ctl)]
        assert "近 24 小时撤了 1 场（买涨 1 场、买跌 0 场，共 3 张），最近一次" in ctl.surge_line() and f"{0.3 if answer_lost else 0.5} 秒撤完" in ctl.surge_line(), ctl.surge_line()
        api.remove_orders = fine
        await look(ctl, clock, 57, +0.3)
        assert len(api.batches) == 1, "gone: not asked for again"
        await finish(ctl)


async def said_gone_and_still_there() -> None:
    """Predict's word that an order was removed, taken for false a minute on (read_final): what filled meanwhile is dated when it was seen, the order is
    asked for again, counted once it is gone. Withdrawn within the last minute, the word is not checked before the start: the round's cancel time asks once more."""
    ctl, api, clock = await book(**ON)
    flat(ctl)
    up, down = ids(ctl, "up"), ids(ctl, "down")
    await look(ctl, clock, 90, +0.3)
    order, pair = pairs(ctl)[0]["orders"]["up"], pairs(ctl)[0]
    api.rows[order["hash"]].update(status="OPEN", amountFilled=str(L.to_wei(4)))
    clock.ms = START - 30 * S
    ctl.account_at, ctl.listed_ids = clock.ms, set(up) | set(down)
    await ctl.monitor_pair(pair)
    assert (order["state"], order["filled"], order["fill_ms"]) == ("open", 4.0, START - 30 * S) and "gone_ms" not in order, order
    assert p.pulled_words(pair) == "开场前 90 秒要撤涨，没撤到（+0.30%）" and "共 2 张，另有 1 张没撤到（先被吃完，或没确认撤掉）），最近一次" in ctl.surge_line(), ctl.surge_line()
    await look(ctl, clock, 29, 0.0)
    assert api.batches[1:] == [(START - 29 * S, [order["id"]])] and p.pulled_words(pair) == "开场前 90 秒撤涨（+0.30%）" and "共 3 张）" in ctl.surge_line(), api.batches
    await finish(ctl)
    ctl, api, clock = await book(**ON)
    flat(ctl)
    up, down = ids(ctl, "up"), ids(ctl, "down")
    await look(ctl, clock, 50, +0.3)
    clock.ms = START - 3 * S
    await ctl.cancel_many(ctl.due(clock.ms), "到时撤单或真实交易暂停", free=True, patient=False)
    assert [(at, sorted(wanted, key=int)) for at, wanted in api.batches[1:]] == [(clock.ms, sorted(up + down, key=int))], api.batches
    assert all(x["orders"]["up"]["gone_ms"] == START - 50 * S for x in pairs(ctl)), "...which moves nothing that was known"
    assert [p.pulled_words(x) for x in pairs(ctl)] == ["开场前 50 秒撤涨（+0.30%）"] * 3
    # 1.155.57 (the outside audit of 12-30, P1-07): ...and Predict removes one of them only now ("removed", where one that is gone is a "noop"): it was on the
    # book until this moment, its last word due a minute from now. With the pair's other side filled whole it was read by the first word's
    # moment, at once: a match of its last seconds, shown a little later, was booked nowhere
    for x in pairs(ctl):
        x["orders"]["down"]["state"] = "open"
    first, other = pairs(ctl)[0], pairs(ctl)[1]
    order, down_side = first["orders"]["up"], first["orders"]["down"]
    api.rows[order["hash"]]["status"] = "OPEN"
    api.rows[down_side["hash"]].update(status="FILLED", amountFilled=api.rows[down_side["hash"]]["amount"])
    down_side.update(state="final", filled=p.pair_quote(first)[1])
    clock.ms = START - 2 * S
    await ctl.remove_pairs(pairs(ctl), patient=False)
    assert (order["state"], order["gone_ms"], other["orders"]["up"]["gone_ms"]) == ("removed", START - 2 * S, START - 50 * S), (order, other["orders"]["up"])
    assert [p.pulled_words(x) for x in pairs(ctl)] == ["开场前 50 秒要撤涨，没撤到（+0.30%）"] + ["开场前 50 秒撤涨（+0.30%）"] * 2
    assert ctl.finals_wait(first) == START + 58 * S
    clock.ms = START + 12 * S  # (a minute on from the first word)
    assert first not in ctl.due(clock.ms), "not read for the last time before the matching has had its minute"
    api.rows[order["hash"]]["amountFilled"] = str(L.to_wei(4))
    clock.ms = START + 59 * S
    assert first in ctl.due(clock.ms)
    await ctl.cancel_many([first], "到时撤单或真实交易暂停", free=True, patient=False)
    await drain(ctl)
    assert (order["state"], order["filled"]) == ("final", 4.0), order
    # their last word read: nothing left to ask for
    for x in pairs(ctl):
        x["orders"]["up"]["state"] = "final"
        x["orders"]["down"]["state"] = "open"
    n = len(api.batches)
    await ctl.remove_pairs(pairs(ctl), patient=False)
    assert [sorted(wanted, key=int) for _, wanted in api.batches[n:]] == [down], api.batches[n:]
    # ...and that is for one let go of alone: any other, confirmed by another withdrawal while this request was out, keeps the moment it was gone at
    pair, order = pairs(ctl)[2], pairs(ctl)[2]["orders"]["down"]
    order["state"], asked_of = "open", api.remove_orders

    async def confirmed_meanwhile(wanted):
        order.update(state="removed", gone_ms=START + 60 * S)
        clock.ms = START + 63 * S
        return {"removed": list(wanted), "noop": []}
    api.remove_orders = confirmed_meanwhile
    await ctl.remove_pairs([pair], patient=False)
    api.remove_orders = asked_of
    assert "pulled" not in order and order["gone_ms"] == START + 60 * S, order
    await finish(ctl)


async def refused_before_it() -> None:
    """A bid Predict had closed by then, the account's list not showing it yet: noted as the refusal it is, by whichever read finds it; not one this mode
    withdrew. The pair's other side rests on, as every level's."""
    for found_by_the_look in (False, True):
        ctl, api, clock = await book(**ON)
        flat(ctl)
        up, down = ids(ctl, "up"), ids(ctl, "down")
        row = {r["id"]: r for r in api.rows.values()}
        row[up[0]].update(status="INVALIDATED")
        api.stuck = {up[0]}  # (nothing to remove: noop)
        first, stood = pairs(ctl)[0], []

        async def behind() -> None:  # (the read of one long off the book lets what is being placed go first; of one that may rest: at once)
            stood.append(clock.ms)
        ctl.behind_placements = behind
        if found_by_the_look:
            async def lost(wanted):
                raise m.RemoteError("timeout: no answer")
            fine, api.remove_orders = api.remove_orders, lost
        await look(ctl, clock, 85, +0.3)
        if found_by_the_look:
            api.remove_orders = fine
            assert first["orders"]["up"]["state"] == "open"
            ctl.account_at, ctl.listed_ids = clock.ms, set(up[1:]) | set(down)
            await ctl.monitor_pair(first)
        order = first["orders"]["up"]
        assert (order["state"], order.get("refused"), order["refused_why"][:11]) == ("removed", True, "INVALIDATED") and len(ctl.refusals) == 1, order
        assert p.pulled_words(first) == "" and first["phase"] == "active" and first["orders"]["down"]["state"] == "open"
        await look(ctl, clock, 82, +0.3)
        assert "撤了 1 场（买涨 1 场、买跌 0 场，共 2 张）" in ctl.surge_line(), ctl.surge_line()
        # a minute on its record's last word is read: noted once
        clock.ms = START - 20 * S
        ctl.account_at, ctl.listed_ids = clock.ms, set(down)
        await ctl.monitor_pair(first)
        assert order["state"] == "final" and len(ctl.refusals) == 1 and first["phase"] == "active"
        assert stood == [START - 20 * S], stood
        await finish(ctl)
    # its record not to be had, or closed by Predict with some of it filled: no refusal, the first read again
    ctl, api, clock = await book(**ON)
    flat(ctl)
    up = ids(ctl, "up")
    row = {r["id"]: r for r in api.rows.values()}
    row[up[1]].update(status="INVALIDATED", amountFilled=str(2 * 10 ** 18))
    api.stuck = set(up[:2])
    reading = p.read_order

    async def none_of_the_first(client, order, pair, *a, **kw):
        return None if order["id"] == up[0] else await reading(client, order, pair, *a, **kw)
    p.read_order = none_of_the_first
    try:
        await look(ctl, clock, 60, +0.3)
    finally:
        p.read_order = reading
    first, second, third = (pair["orders"]["up"] for pair in pairs(ctl))
    assert (first["state"], second["filled"], third["state"]) == ("open", 2.0, "removed") and ctl.error in (None, "") and not ctl.refusals, (first, second, ctl.error)
    assert not any(o.get("refused") for o in (first, second, third))
    await look(ctl, clock, 58, +0.3)
    assert api.batches[1][1] == up[:1], api.batches
    await finish(ctl)
    # one of the new protocol that rested to its signed expiry: its reason is none of the account's own, and no refusal either
    ctl, api, clock = await book(**ON)
    flat(ctl)
    await look(ctl, clock, 60, +0.3)
    first = pairs(ctl)[0]
    kept, p.pair_v2 = p.pair_v2, lambda pair: True
    try:
        order = first["orders"]["up"]
        order["state"], first["phase"] = "open", "closing"
        api.rows[order["hash"]].update(status="EXPIRED", statusReason="EXPIRED")
        reading, api.order = api.order, None
        rows = {order["id"]: api.rows[order["hash"]]}

        async def read(client, asked, pair, digest=None):
            return rows[asked["id"]]
        real, p.read_order = p.read_order, read
        await ctl.read_pulled(order, first)
    finally:
        p.pair_v2, p.read_order, api.order = kept, real, reading
    assert order["state"] in ("removed", "final") and not order.get("refused") and not ctl.refusals
    await finish(ctl)


async def not_these() -> None:
    """An order without an id yet, a level still being placed: at a later look. Another card's round, a round with nothing out: none."""
    ctl, api, clock = await book(**ON)
    flat(ctl)
    up = ids(ctl, "up")
    a, b, c = pairs(ctl)
    a["orders"]["up"].update(state="unknown", id=None)
    ctl.placing.add(b["slug"])
    await look(ctl, clock, 60, +0.3)
    assert api.batches == [(START - 60 * S, [up[2]])]
    a["orders"]["up"].update(state="open", id=up[0])
    ctl.placing.clear()
    await look(ctl, clock, 59, 0.0)
    assert api.batches[1:] == [(START - 59 * S, up[:2])], "the round's side stays let go of: what turns up of it goes as well"
    assert a["orders"]["up"]["pulled"] == {"at": START - 59 * S, "move": 0.003, "asked": START - 59 * S} and a["orders"]["up"]["gone_ms"] == START - 59 * S
    await finish(ctl)
    ctl, api, clock = await book(0, **{**ON, "PREOPEN_MARKETS": "btc,btc5"})
    api.markets = {"77": TP.market(at=START, mid=77)}  # (BTC 15-minute's round of the same moment)
    await place(ctl)
    assert {(x["key"], x["start_ms"], x["phase"]) for x in ctl.ledger.rows.values()} == {("BTC-15M", START, "active")}
    flat(ctl)
    await look(ctl, clock, 60, +0.5)
    assert not api.batches and not api.candles.asked
    await finish(ctl)
    # paused, or withdrawing for another reason: the pairs are on their way out — nothing for the look to do
    ctl, api, clock = await book(**ON)
    flat(ctl)
    ctl.manual_pause = True
    clock.ms = START - 60 * S
    await ctl.cancel_many(ctl.due(clock.ms), "到时撤单或真实交易暂停", free=True, patient=False)
    n = len(api.batches)
    await look(ctl, clock, 58, +0.5)
    assert len(api.batches) == n and not any(o.get("pulled") for pair in pairs(ctl) for o in pair["orders"].values())
    await finish(ctl)
    ctl, api, clock = await book(**ON)  # (...one of them not confirmed off yet: that reason's to ask for again, not one BTC took off)
    flat(ctl)
    first, *rest = pairs(ctl)
    first.update(phase="closing", reason="设置不同，撤掉后重新报价")
    await look(ctl, clock, 60, +0.5)
    assert api.batches == [(START - 60 * S, [pair["orders"]["up"]["id"] for pair in rest])] and "pulled" not in first["orders"]["up"], api.batches
    await finish(ctl)
    # switched off in the middle of a round: nothing more is asked for; switched on, or its figures changed: from the next look on
    ctl, api, clock = await book()
    flat(ctl)
    save = lambda **kw: setattr(ctl.owner, "config", m.Config.from_env({**ctl.owner.config.env, **kw}))
    await look(ctl, clock, 60, +0.3)
    save(PREOPEN_BTC5_SURGE="on", PREOPEN_BTC5_SURGE_PCT="0.5", PREOPEN_BTC5_SURGE_SECONDS="50")
    await look(ctl, clock, 55, +0.9)
    await look(ctl, clock, 50, +0.45)
    assert not api.batches
    save(PREOPEN_BTC5_SURGE_PCT="0.4")
    await look(ctl, clock, 49.5, +0.45)
    assert len(api.batches) == 1 and ctl.settings.surge is False, "read at the look, the controller as it was made"
    await finish(ctl)


async def new_protocol() -> None:
    """A round of Predict's new protocol: its ids go to /v2's removal."""
    ctl, api, clock = await book(**ON)
    flat(ctl)
    kept, asked = p.pair_v2, []
    p.pair_v2 = lambda pair: pair["level"] == 1

    async def remove_ids(client, wanted, v2, **kw):
        asked.append((client, wanted, v2, kw["patient"], kw["answer_s"](wanted), kw["now_ms"]() == clock.ms))
        return {"removed": [], "noop": [], "errors": []}
    ctl.remove_ids = remove_ids
    try:
        await look(ctl, clock, 60, +0.3)
    finally:
        p.pair_v2 = kept
    up = ids(ctl, "up")
    assert asked == [(ctl.cancel_now(), up, {up[1]}, False, p.CANCEL_ANSWER_S, True)], asked
    await finish(ctl)


async def across_a_restart() -> None:
    """The next controller (a restart, a setting saved) takes the round over with the side that is left, goes on withdrawing what was not
    confirmed, and quotes none of it again."""
    with tempfile.TemporaryDirectory() as folder:
        db = str(Path(folder) / "state.sqlite3")
        ctl, api, clock = await book(db=db, **ON)
        flat(ctl)
        up, down = ids(ctl, "up"), ids(ctl, "down")
        api.stuck = {up[2]}
        await look(ctl, clock, 60, +0.3)
        assert [pair["orders"]["up"]["state"] for pair in pairs(ctl)] == ["removed", "removed", "open"]
        ctl.keep_on_stop = True
        await ctl.on_stop()
        ctl.ledger.close()
        again, _, clock2 = TP.controller(**{**BASE, "STATE_DB": db, **ON})
        clock2.ms, again.told = START - 55 * S, []
        again.owner.live_notify = lambda text, key="", **kw: again.told.append((key, text)) or True
        again.api = again.cancel_api = api
        api.ctl, api.candles.clock, api.stuck = again, clock2, set()
        again.account_at = clock2.ms
        sent, batches = len(api.sent), len(api.batches)
        again.adopt()
        assert all(pair["phase"] == "active" for pair in pairs(again)) and len(pairs(again)) == 3, [pair.get("reason") for pair in pairs(again)]
        assert again.resumed == 6 and len(api.batches) == batches
        clock.ms = clock2.ms  # (the request log's clock)
        # no price of its own yet: read once from the candles, and what was let go of is asked for without waiting for it
        again.check_surge(clock2.ms)
        await drain(again)
        assert api.batches[batches:] == [(clock2.ms, [up[2]])] and len(api.candles.asked) >= 1, api.batches
        await again.discover()
        assert again.queue.qsize() == 0 and len(api.sent) == sent, "not quoted again"
        # the cancel time: the other side, all of it
        clock2.ms = clock.ms = START - 3 * S
        await again.cancel_many(again.due(clock2.ms), "到时撤单或真实交易暂停", free=True, patient=False)
        assert sorted(api.batches[-1][1], key=int) == sorted(up + down, key=int), "...and what Predict said it had taken off, asked for once more"
        assert "近 24 小时撤了 1 场（买涨 1 场、买跌 0 场，共 3 张）" in again.surge_line(), again.surge_line()
        await finish(again)


async def what_a_start_makes_of_the_others() -> None:
    """A lone side is taken over because its other one filled, or was let go of by this mode; ended with nothing any other way, or partly filled
    and still resting, a pair is weighed against the settings as ever."""
    with tempfile.TemporaryDirectory() as folder:
        db = str(Path(folder) / "state.sqlite3")
        ctl, api, clock = await book(db=db, **ON)
        flat(ctl)
        await look(ctl, clock, 60, +0.3)
        gone, partly, whole = pairs(ctl, 1)
        gone["orders"]["up"].update(state="final", filled=0.0)
        partly["orders"]["up"].update(filled=2.0)
        ctl.keep([gone, partly])
        ctl.keep_on_stop = True
        await ctl.on_stop()
        ctl.ledger.close()
        again, _, clock2 = TP.controller(**{**BASE, "STATE_DB": db, **ON, "PREOPEN_LEVELS": "48x25,47x30"})  # (the second level's size changed)
        clock2.ms = START - 55 * S
        again.owner.live_notify = lambda text, key="", **kw: True
        again.api = again.cancel_api = api
        api.ctl, api.candles.clock = again, clock2
        again.account_at = clock2.ms
        again.adopt()
        assert [pair["phase"] for pair in pairs(again)] == ["active"] * 3, "Up let go of: the other side rests on, whatever the settings say now"
        assert [pair["phase"] for pair in pairs(again, 1)] == ["closing", "closing", "active"], [(pair["phase"], pair.get("reason")) for pair in pairs(again, 1)]
        await finish(again)


# --- where the price comes from -----------------------------------------------------------------------------------------------------
async def the_candles() -> None:
    """After a start, or with the push silent: read beside the loop, once for all that is missing; a push that comes is used at once."""
    ctl, api, clock = await book(**ON)
    api.candles.at = lambda second: BTC * (1.003 if second >= START // S - 70 else 1.0)
    clock.ms = START - 136 * S
    ctl.check_surge(clock.ms)
    assert not ctl.settling, "nothing is read long before the look"
    clock.ms = START - 135 * S
    ctl.check_surge(clock.ms)
    await drain(ctl)
    assert [(at, path, q["symbol"], q["interval"], q["startTime"]) for at, path, q in api.candles.asked] == [
        (START - 135 * S, "klines", "BTCUSDT", "1s", (START // S - 440) * S)], api.candles.asked
    # the look goes by the candles alone, a small read every two seconds; at -70 BTC jumps
    for half in range(2 * 134, 2 * 60, -1):
        clock.ms = START - half * 500
        ctl.check_surge(clock.ms)
        await drain(ctl)
        if api.batches:
            break
    assert len(api.batches) == 1 and START - 70 * S <= api.batches[0][0] <= START - 67 * S, api.batches
    gaps = [b[0] - a[0] for a, b in zip(api.candles.asked, api.candles.asked[1:])]
    assert min(gaps) >= 2 * S and all(q["startTime"] >= at - 10 * S for at, _, q in api.candles.asked[1:]), api.candles.asked[-3:]
    await finish(ctl)
    # with the push alive the candles are asked for once, for the minutes before it
    ctl, api, clock = await book(**ON)
    for half in range(2 * 140, 2 * 4, -1):
        clock.ms = START - half * 500
        price(ctl, BTC * (1 + (half % 7) / 10_000), age_ms=300)
        ctl.check_surge(clock.ms)
        await drain(ctl)
    assert len(api.candles.asked) == 1 and not api.batches, api.candles.asked
    await finish(ctl)
    # the last push two seconds old is the price now; three, and it is read
    ctl, api, clock = await book(**ON)
    flat(ctl, last_s=62)  # (the last second with one: 63 before the start)
    ctl.owner.binance_streams = None
    await look(ctl, clock, 61, None)
    assert not api.candles.asked, api.candles.asked
    await look(ctl, clock, 60, None)
    assert [q["startTime"] for _, _, q in api.candles.asked] == [START - 65 * S], api.candles.asked
    # one read at a time, however long its answer takes
    gate, answer = asyncio.Event(), m.binance_spot

    async def slow(path, **params):
        rows = await answer(path, **params)
        await gate.wait()
        return rows
    m.binance_spot = slow
    for before_s in (57, 54.5, 52, 40):
        clock.ms = int(START - before_s * S)
        ctl.check_surge(clock.ms)
        await asyncio.sleep(0)
    assert len(api.candles.asked) == 2, api.candles.asked
    gate.set()
    await asyncio.gather(*ctl.settling.values())  # (answered; the loop's sweep of what has ended is still to come)
    ctl.check_surge(clock.ms + 500)
    await drain(ctl)
    assert len(api.candles.asked) == 3
    await finish(ctl)


async def in_the_dark() -> None:
    """No price for most of a round's looks: both sides rest, read again ever later; told after two such rounds, and when one has had its price again."""
    ctl, api, clock = await book(8, **ON)
    api.candles.down = m.RemoteError("HTTP 451: restricted")
    async def a_round(k: int, lit: Any = lambda half: False) -> None:
        for half in range(2 * 135, 2 * 3, -1):
            clock.ms = START + k * 300 * S - half * 500
            if lit(half):
                price(ctl, BTC)
            else:
                ctl.owner.binance_streams = {}
            ctl.check_surge(clock.ms)
            await drain(ctl)
    seen = []
    for k in range(4):
        await a_round(k)
        seen.append((ctl.surge_dark, len(ctl.told)))
        assert not api.batches
        if k == 1:
            assert "；⚠️ 最近 1 场大半时间拿不到 BTC 现价，没法判断（HTTP 451: restricted）；近 24 小时" in ctl.surge_line(), ctl.surge_line()
    assert seen == [(0, 0), (1, 0), (2, 1), (3, 1)], (seen, "a round is counted as the next one's looks begin")
    assert ctl.told == [("preopen:surge:dark", "⚠️ BTC 5 分钟的“急涨急跌时撤掉一边”开着，但连着 2 场大半时间拿不到 BTC 现价，没法判断（HTTP 451: restricted）。"
                         "拿不到的时候两边都照挂到撤单时间；现价回来后自动接着判断。")], ctl.told
    waits = [b[0] - a[0] for a, b in zip(api.candles.asked, api.candles.asked[1:])]
    assert waits[:5] == [2 * S, 4 * S, 8 * S, 16 * S, 30 * S] and min(waits[4:]) == 30 * S, waits
    api.candles.down = TimeoutError()  # (one that says nothing of itself: by its name)
    # a price for a moment does not make it one with a price...
    for s in range(90, 78, -1):  # (what the pushes had left of five minutes before that moment)
        ctl.trail.add(START + (4 * 300 - 300 - s) * S, BTC)
    await a_round(4, lambda half: 2 * 80 < half <= 2 * 84)
    assert ctl.surge_dark == 4 and len(ctl.told) == 1 and ctl.surge_looks[1] < ctl.surge_looks[0], (ctl.surge_dark, ctl.surge_looks)
    assert ctl.surge_error == "TimeoutError", ctl.surge_error
    # ...most of a round's looks with one do: said as the next begins, once
    api.candles.down = None
    await a_round(5)
    assert ctl.surge_dark == 5 and ctl.surge_looks[1] * 2 < ctl.surge_looks[0] and ctl.surge_error == "", (ctl.surge_dark, ctl.surge_looks)
    await a_round(6)
    assert ctl.told[1:] == [("preopen:surge:back", "✅ BTC 现价回来了，BTC 5 分钟的“急涨急跌时撤掉一边”接着判断。")] and ctl.surge_dark == 0, ctl.told
    assert "拿不到" not in ctl.surge_line() and "；眼下 +0.00%" in ctl.surge_line()
    await a_round(7)
    assert len(ctl.told) == 2, "said once"
    await finish(ctl)
    # nothing to go by though every read is answered: said without a fault
    ctl, api, clock = await book(4, **ON)

    async def empty(path, **params):
        return []
    m.binance_spot = empty
    for k in range(3):
        await a_round(k)
    assert [text for _, text in ctl.told] == ["⚠️ BTC 5 分钟的“急涨急跌时撤掉一边”开着，但连着 2 场大半时间拿不到 BTC 现价，没法判断。拿不到的时候两边都照挂到撤单时间；现价回来后自动接着判断。"], ctl.told
    assert "；⚠️ 最近 2 场大半时间拿不到 BTC 现价，没法判断；近 24 小时还没撤过\n" in ctl.surge_line(), ctl.surge_line()
    await finish(ctl)
    # half of a round's looks without a price are not most of them
    ctl, api, clock = await book(**ON)
    ctl.surge_start, ctl.surge_looks = START - 300 * S, [174, 87]
    await look(ctl, clock, 90, 0.0)
    assert ctl.surge_dark == 0 and ctl.surge_start == START and ctl.surge_looks == [1, 1], ctl.surge_looks
    ctl.surge_start, ctl.surge_looks = START - 300 * S, [174, 88]
    await look(ctl, clock, 89, 0.0)
    assert ctl.surge_dark == 1 and ctl.surge_looks == [1, 0], "(the first look a moment before the first read's answer: no round in the dark by itself)"
    # switched off with the owner told: nothing more to say of it, and afresh once it is on again
    ctl.surge_dark, ctl.surge_told = 3, True
    for on in ("off", "on"):
        ctl.owner.config = m.Config.from_env({**ctl.owner.config.env, "PREOPEN_BTC5_SURGE": on})
        await look(ctl, clock, 60, 0.0)
        assert (ctl.surge_dark, ctl.surge_told, ctl.told) == (0, False, []), on
    await finish(ctl)


# --- in the loop, and what is said of it ---------------------------------------------------------------------------------------------
async def in_the_loop() -> None:
    """The cancellation loop looks at every turn, and a fault of the look stops none of its withdrawals."""
    ctl, api, clock = await book(**ON)
    flat(ctl)
    up, down = ids(ctl, "up"), ids(ctl, "down")
    clock.ms = START - 60 * S
    price(ctl, BTC * 1.004)

    async def run(cond) -> None:
        ctl.stop.clear()
        task = asyncio.create_task(ctl.cancellation_loop())
        try:
            for _ in range(300):
                if cond() or task.done():
                    break
                await asyncio.sleep(0.01)
            assert cond(), (api.batches, ctl.error, task.done() and task.exception())
        finally:
            ctl.stop.set()
            await asyncio.gather(task, return_exceptions=True)
    await run(lambda: all(pair["orders"]["up"]["state"] == "removed" for pair in pairs(ctl)))
    assert api.batches == [(START - 60 * S, up)]
    kept = ctl.check_surge
    ctl.check_surge = lambda now_ms: 1 / 0
    clock.ms = START - 3 * S
    await run(lambda: len(api.batches) >= 2)
    assert set(down) <= set(api.batches[1][1]) and ctl.error == "急涨急跌撤一边：division by zero", ctl.error
    ctl.check_surge = kept
    await finish(ctl)


async def the_line() -> None:
    """/preopen's line: how it is set, where BTC stands, what it withdrew over a day."""
    ctl, api, clock = await book(3, **ON)
    flat(ctl)
    head = "BTC 5 分钟急涨急跌撤一边：开着，开场前 90～3 秒里，BTC 比 5 分钟前涨满 0.25% 就撤买涨、跌满就撤买跌，没撤的照挂到撤单时间"
    clock.ms = START - 100 * S
    assert ctl.surge_line() == head + "；眼下 +0.00%；近 24 小时还没撤过\n", ctl.surge_line()
    assert "\n" + head in ctl.status(), ctl.status()
    await look(ctl, clock, 62, +0.31)
    said = "；近 24 小时撤了 1 场（买涨 1 场、买跌 0 场，共 3 张），最近一次 23:28:58：BTC +0.31%，开场前 62 秒撤买涨 3 张，0.0 秒撤完\n"
    assert ctl.surge_line() == head + "；眼下 +0.31%" + said, ctl.surge_line()
    for s in range(1, 260):  # (the next round: BTC falls, one level's removal confirmed 1.5 s after the others')
        ctl.trail.add(START + s * S, BTC * 1.0031)
    clock.ms = START + 300 * S - 20 * S
    price(ctl, BTC * 0.99)
    ctl.check_surge(clock.ms)
    await drain(ctl)
    pairs(ctl, 1)[1]["orders"]["down"]["gone_ms"] += 1500
    line = ctl.surge_line()
    assert "；近 24 小时撤了 2 场（买涨 1 场、买跌 1 场，共 6 张），最近一次 23:34:40：BTC -1.00%，开场前 20 秒撤买跌 3 张，1.5 秒撤完\n" in line or re.search(
        r"；近 24 小时撤了 2 场（买涨 1 场、买跌 1 场，共 6 张），最近一次 23:34:40：BTC -1\.\d\d%，开场前 20 秒撤买跌 3 张，1\.5 秒撤完\n$", line), line
    # two rounds of a side on the same move are two
    for a, b in zip(pairs(ctl, 1), pairs(ctl, 2)):
        b["orders"]["down"].update(copy.deepcopy({k: a["orders"]["down"][k] for k in ("state", "gone_ms", "pulled")}))
    assert "；近 24 小时撤了 3 场（买涨 1 场、买跌 2 场，共 9 张），最近一次 " in ctl.surge_line(), ctl.surge_line()
    for b in pairs(ctl, 2):
        del b["orders"]["down"]["pulled"]
    # switched off: said while there is something of the last day to say; a day on, nothing
    ctl.owner.config = m.Config.from_env({**ctl.owner.config.env, "PREOPEN_BTC5_SURGE": "off"})
    assert ctl.surge_line().startswith("BTC 5 分钟急涨急跌撤一边：关着；近 24 小时撤了 2 场"), ctl.surge_line()
    clock.ms = START + m.DAY_MS + 300 * S
    assert ctl.surge_line() == "", ctl.surge_line()
    await finish(ctl)


async def the_exports() -> None:
    """A column of both exports says which side was withdrawn, when and on what move."""
    ctl, api, clock = await book(**ON)
    flat(ctl)
    await look(ctl, clock, 62, -0.31)
    rows = copy.deepcopy([*pairs(ctl), *pairs(ctl, 1)])
    bot = types.SimpleNamespace(PREOPEN_RECORD_COLUMNS=m.Bot.PREOPEN_RECORD_COLUMNS, preopen_listing_cells=m.Bot.preopen_listing_cells, export_csv=m.Bot.export_csv,
                                EXPORT_SLICE=getattr(m.Bot, "EXPORT_SLICE", 500))
    data, n, filled = await m.Bot.preopen_records_csv(bot, rows, None, None, True)
    table = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    col = [dict(zip(table[0], r)) for r in table[1:]]
    assert (n, filled) == (6, 0) and [r["急涨急跌撤单"] for r in col] == ["开场前 62 秒撤跌（-0.31%）"] * 3 + [""] * 3, col
    assert m.Bot.PREOPEN_RECORD_COLUMNS[-1] == m.Bot.FILL_DETAIL_COLUMNS[-1] == "急涨急跌撤单", "the last of both: every other column where it was"
    assert [(r["挂出时距开场（分钟）"], r["撤单用时（秒）"]) for r in col] == [("10.0", "")] * 3 + [("15.0", "")] * 3, col[0]  # (...and the cells beside it)
    done = dict(copy.deepcopy(rows[0]), cancel_sent_ms=START - 3 * S, cancel_done_ms=START - 1750)
    data, _, _ = await m.Bot.preopen_records_csv(bot, [done], None, None, True)
    assert [r["撤单用时（秒）"] for r in csv.DictReader(io.StringIO(data.decode("utf-8-sig")))] == ["1.2"]
    # /export 预挂明细: at the end of a settled fill's row
    row = rows[0]
    row.update(phase="closed", accounted=True, result="down", pnl=4.9)
    row["orders"]["up"].update(state="final", filled=0.0)
    row["orders"]["down"].update(state="final", filled=5.0, fill_ms=row["orders"]["down"]["gone_ms"])
    whole = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), m.Store(":memory:"), types.SimpleNamespace(now_ms=lambda: START + 3_600 * S, config=None), None)
    whole.preopen_rows, whole.tally_fetch = (lambda: rows), (lambda *a: None)
    doc, _ = await whole.cmd_export(m.Request("export", ["预挂明细", "btc", "5分", "7d"], 1, 0, 1))
    table = list(csv.reader(io.StringIO(doc.data.decode("utf-8-sig"))))
    assert len(table) == 2 and tuple(table[0]) == m.Bot.FILL_DETAIL_COLUMNS and len(table[1]) == len(table[0]), table
    assert (table[1][-1], table[1][table[0].index("首次成交时刻")], table[1][table[0].index("首次成交距开场（秒）")]) == ("开场前 62 秒撤跌（-0.31%）", "撤单前", "62.0"), table[1]
    assert table[1][table[0].index("挂出时距开场（分钟）")] == "10.0"
    await finish(ctl)


async def main() -> None:
    real = m.binance_spot
    try:
        the_settings()
        await the_page()
        the_trail()
        for case in (off_and_quiet, one_side_goes, the_other_side_rests_to_its_cancel_time, its_fills_are_booked, asked_again_till_it_is_gone,
                     seen_gone_by_the_look, said_gone_and_still_there, refused_before_it, not_these,
                     new_protocol, across_a_restart, what_a_start_makes_of_the_others, the_candles, in_the_dark, in_the_loop, the_line, the_exports):
            await case()
    finally:
        m.binance_spot = real
    print("PREOPEN_SURGE_OK")


if __name__ == "__main__":
    asyncio.run(main())
