"""1.155.51 (the third walk-through, 33): pre-open orders withdrawn on Predict's website are placed again by the settings within minutes, and
nothing said so. The owner is told once, with how many of them are placed again, why the others are not and what stops it; /preopen says it
for a day; over a saved setting and a restart. Not said: of what the bot withdrew itself (a crashed mode's withdrawal without the records
included), of Predict's refusals, while the mode is paused. And the status' times: a daily card's day beside the hour, each reason for a
round not placed once."""
import asyncio
import dataclasses
import datetime as dt
import itertools
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as p
import test_preopen as TP

MIN = 60_000


async def finish(ctl) -> None:
    for task in ctl.settling.values():
        task.cancel()
    await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
    ctl.ledger.close()


async def book(rounds: int = 3, **env):
    """A mode with ``rounds`` BTC rounds resting, every order on the account's list; what the owner is told in ``told``."""
    markets = [TP.market(at=TP.NOW + 45 * MIN + k * 15 * MIN, mid=200 + k) for k in range(rounds)]
    ctl, api, clock = TP.controller(markets, PREOPEN_MARKETS="btc", PREOPEN_AHEAD_MINUTES="600", **env)
    told: list = []
    ctl.owner.live_notify = lambda text, key="", **kw: told.append((key, text)) or True
    for x in markets:
        assert await ctl.place_pair(p.candidate(x, clock.ms, ctl.owner.config, ctl.settings)) == ""
    clock.ms += 20_000
    await ctl.account()
    assert len(ctl.listed_ids) == 2 * rounds, ctl.listed_ids
    return ctl, api, clock, told


def fresh(ctl) -> int:
    """How many of the orders others withdrew are still to be told of."""
    return sum(1 for at, _ in ctl.taken.values() if at > ctl.taken_off["upto_ms"])


HEAD = "ℹ️ 有 {} 张预挂单被撤掉了，不是机器人撤的，多半是你在 Predict 网站上撤的。"
TAIL = "\n不想让它再挂：发 /preopen pause（还挂着的也一起撤掉，恢复发 /preopen resume），或者在控制台关掉“开盘前预挂”"
LINE = "\n不是机器人撤的预挂单：近 24 小时 {} 张（最近一次 {}，多半是在 Predict 网站上撤的）"
AGAIN = "；预挂开着，撤掉的会按设置重新挂（有成交的、快开场的场次除外），不想再挂就发 /preopen pause"


def withdraw(api, ids, status="CANCELLED", **more) -> None:
    for row in api.rows.values():
        if row["id"] in ids:
            row.update(status=status, **more)


async def look(ctl, clock, step=10_000) -> None:
    """The next account snapshot and, for every round, the look at its orders."""
    clock.ms += step
    await ctl.account()
    for pair in list(ctl.ledger.rows.values()):
        await ctl.monitor_pair(pair)


async def by_hand() -> None:
    ctl, api, clock, told = await book()
    assert not ctl.taken and "不是机器人撤的" not in ctl.status()
    ids = [r["id"] for r in api.rows.values()]
    # the whole of two rounds, and one side of the third
    withdraw(api, ids[:5])
    await look(ctl, clock)
    at = clock.ms
    assert list(ctl.taken) == ids[:5] and fresh(ctl) == 5, ctl.taken
    assert api.removed == [ids[5]], "the other side of the third withdrawn by the bot: not counted"
    assert [o["id"] for x in ctl.ledger.rows.values() for o in x["orders"].values() if o.get("taken_off") == at] == ids[:5], "marked on their records"
    ctl.tell_taken_off(clock.ms)
    assert not told, "more may be on their way"
    ctl.tell_taken_off(at + p.TAKEN_OFF_QUIET_MS - 1)
    assert not told
    ctl.tell_taken_off(at + p.TAKEN_OFF_QUIET_MS)
    assert told == [("preopen:taken-off", HEAD.format(5) + "预挂还开着，几分钟内会按设置重新挂上。" + TAIL)], told
    ctl.tell_taken_off(at + 10 * p.TAKEN_OFF_AGAIN_MS)
    assert len(told) == 1 and fresh(ctl) == 0, "once"
    line = LINE.format(5, p.hms(at))
    assert line + AGAIN + "\n" in ctl.status() + "\n", ctl.status()
    # ...paused: nothing is placed again, and it says no such thing
    ctl.withdrawing = lambda: "暂停"
    assert line in ctl.status() and "会按设置重新挂" not in ctl.status(), ctl.status()
    del ctl.withdrawing
    ctl.winding = "关着"
    assert ctl.taken_off_line() == line
    ctl.winding = ""
    clock.ms = at + m.DAY_MS - 1
    assert ctl.taken_off_line() == LINE.format(5, p.day_hms(at, clock.ms)) + AGAIN and p.day_hms(at, clock.ms) != p.hms(at), "the day beside the hour"
    clock.ms += 1
    assert ctl.taken_off_line() == "", "a day on: said no more"
    await finish(ctl)


async def pace() -> None:
    """Thousands withdrawn at once are read for minutes: told when the reading pauses, or three minutes after the first; the next ones
    half an hour after that notice at the soonest; not told while no chat takes it."""
    ctl, api, clock, told = await book(1)
    at, (base,) = clock.ms, ctl.ledger.rows.values()
    n = 0

    def one() -> None:
        nonlocal n
        n += 1
        ctl.listed_ids.add(f"a{n}")
        ctl.note_taken_off(base, {"id": f"a{n}", "state": "removed", "filled": 0.0})

    for k in range(180):
        clock.ms = at + 1000 * k
        one()
        ctl.tell_taken_off(clock.ms)
    assert not told and fresh(ctl) == 180
    clock.ms = at + p.TAKEN_OFF_MOST_MS
    asked = []
    ctl.owner.live_notify = lambda text, key="", **kw: asked.append(key)  # (False: no chat took it)
    ctl.tell_taken_off(clock.ms)
    ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS - 1)
    assert fresh(ctl) == 180 and ctl.taken_off["said_ms"] < 0 and len(asked) == 1, "no chat took it: not told — and not worked out again twice a second"
    ctl.owner.live_notify = lambda text, key="", **kw: told.append((key, text)) or True
    clock.ms += p.TAKEN_OFF_QUIET_MS
    ctl.tell_taken_off(clock.ms)
    assert len(told) == 1 and "有 180 张预挂单" in told[0][1] and fresh(ctl) == 0, told
    said = clock.ms
    clock.ms += 1000
    one()
    ctl.tell_taken_off(said + p.TAKEN_OFF_AGAIN_MS - 1)
    assert len(told) == 1
    ctl.tell_taken_off(said + p.TAKEN_OFF_AGAIN_MS)
    assert len(told) == 2 and "有 1 张预挂单" in told[1][1] and len(ctl.taken) == 181, told
    # paused between: nothing is placed again — nothing said, then or later
    clock.ms = said + 2 * p.TAKEN_OFF_AGAIN_MS
    one()
    ctl.withdrawing = lambda: "暂停"
    ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS)
    del ctl.withdrawing
    ctl.tell_taken_off(clock.ms + 2 * p.TAKEN_OFF_AGAIN_MS)
    assert len(told) == 2 and fresh(ctl) == 0
    # ...withdrawn while it is paused, or winding up: not counted
    ctl.withdrawing = lambda: "暂停"
    one()
    del ctl.withdrawing
    ctl.winding = "关着"
    one()
    ctl.winding = ""
    assert len(ctl.taken) == 182
    clock.ms += 5 * p.TAKEN_OFF_AGAIN_MS
    one()
    assert len(ctl.taken) == 183 and fresh(ctl) == 1
    # the account signed in again (seconds), or its orders not read yet: said after it, whatever was found meanwhile with it
    ctl.owner.live.ready = False
    assert ctl.blocked() == "账户未就绪" and not ctl.withdrawing()
    one()
    late = clock.ms + p.TAKEN_OFF_QUIET_MS
    ctl.tell_taken_off(late)
    ctl.owner.live.ready = True
    kept, ctl.account_at = ctl.account_at, 0
    ctl.tell_taken_off(late)
    ctl.account_at = kept
    assert len(told) == 2 and fresh(ctl) == 2
    ctl.tell_taken_off(late)
    assert len(told) == 3 and "有 2 张预挂单" in told[2][1], told
    # what is a day old goes when the next is told of
    clock.ms = late + m.DAY_MS
    one()
    ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS)
    assert len(told) == 4 and list(ctl.taken) == [f"a{n}"], ctl.taken
    await finish(ctl)


async def a_large_one() -> None:
    """Withdrawn faster than their records are read (two at a time: thousands take the better part of half an hour): one notice, with how many
    more are being looked at — those not told of again, half an hour on, as if withdrawn then. What leaves the list after it is."""
    ctl, api, clock, told = await book(6)
    pairs = list(ctl.ledger.rows.values())
    sides = lambda pair: [o["id"] for o in pair["orders"].values()]
    withdraw(api, [oid for pair in pairs[:5] for oid in sides(pair)])
    clock.ms += 10_000
    await ctl.account()
    assert ctl.taken_off_unread() == 10 and not ctl.taken, "nothing told of on this alone: filled ones leave the list too"
    ctl.tell_taken_off(clock.ms)
    first = clock.ms
    for pair in pairs[:2]:
        await ctl.monitor_pair(pair)
    assert (fresh(ctl), ctl.taken_off_unread()) == (4, 6), (ctl.taken_off, ctl.taken_off_unread())
    clock.ms = first + p.TAKEN_OFF_QUIET_MS
    ctl.tell_taken_off(clock.ms)
    assert told == [("preopen:taken-off", HEAD.format(4) + "另外 6 张也不在挂单列表里了，正在逐张核对。预挂还开着，核对完的会按设置陆续重新挂上（有成交的、快开场的场次不再挂）。" + TAIL)], told
    said = clock.ms
    for pair in pairs[2:]:
        await ctl.monitor_pair(pair)
    assert ctl.taken_off_unread() == 0 and (fresh(ctl), len(ctl.taken), ctl.taken_off["since_ms"]) == (0, 10, 0), ctl.taken_off
    assert LINE.format(10, p.hms(first)) in ctl.status()
    ctl.tell_taken_off(said + 10 * p.TAKEN_OFF_AGAIN_MS)
    assert len(told) == 1, "the six were in the notice"
    # ...gone from the list after the notice: told of, half an hour after it
    clock.ms = said + 20_000
    withdraw(api, sides(pairs[5]))
    await look(ctl, clock)
    assert (fresh(ctl), len(ctl.taken)) == (2, 12)
    ctl.tell_taken_off(said + p.TAKEN_OFF_AGAIN_MS)
    assert len(told) == 2 and told[1][1].startswith(HEAD.format(2) + "预挂还开着，"), told
    await finish(ctl)
    # what is not waiting to be looked at: on the list, withdrawn by the bot itself, read already, a round being withdrawn
    ctl, api, clock, told = await book(4)
    a, b, c, d = ctl.ledger.rows.values()
    clock.ms += 10_000
    ctl.left_list = {oid: clock.ms for pair in (a, b, c, d) for oid in sides(pair)}
    assert ctl.taken_off_unread() == 0, "all of them on the list again"
    ctl.listed_ids = set(sides(a))
    b["phase"] = "closing"
    c["orders"]["up"]["state"] = "removed"
    d["orders"]["down"]["id"] = ""
    assert ctl.taken_off_unread() == 2, ctl.taken_off_unread()
    del ctl.left_list[c["orders"]["down"]["id"]]
    assert ctl.taken_off_unread() == 1, "never seen on the list, or longer than LEFT_LIST_MS off it"
    await finish(ctl)
    # paused before it was told: nothing said — and the next ones, once it goes on, not half an hour late for a notice nobody had
    ctl, api, clock, told = await book(2)
    pairs = list(ctl.ledger.rows.values())
    withdraw(api, sides(pairs[0]))
    await look(ctl, clock)
    ctl.withdrawing = lambda: "暂停"
    ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS)
    del ctl.withdrawing
    assert not told and fresh(ctl) == ctl.taken_off["since_ms"] == 0 and ctl.taken_off["said_ms"] < 0, ctl.taken_off
    clock.ms += p.TAKEN_OFF_QUIET_MS
    withdraw(api, sides(pairs[1]))
    await look(ctl, clock)
    ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS)
    assert len(told) == 1 and "有 2 张预挂单" in told[0][1], told
    await finish(ctl)


async def what_becomes_of_them() -> None:
    """The notice says how many are placed again and why the others are not — it promised all of them: a round with a side filled is never
    quoted again (that fill left as it is), nor one withdrawn five times, one the settings do not quote any more, one too near its start."""
    sides = lambda pair: [o["id"] for o in pair["orders"].values()]

    async def waves(rounds: int, change=None, all_of: bool = True, **env) -> tuple:
        """A book of ``rounds`` withdrawn on the website, ``change`` made between their finding and the notice; its first line."""
        ctl, api, clock, told = await book(rounds, **env)
        withdraw(api, [oid for pair in ctl.ledger.rows.values() for oid in sides(pair)])
        await look(ctl, clock)
        assert len(ctl.taken) == 2 * rounds, ctl.taken
        if change:
            change(ctl, clock, list(ctl.ledger.rows.values()))
        ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS)
        assert len(told) == 1, told
        text = told[0][1]
        await finish(ctl)
        assert text.startswith((HEAD.format(2 * rounds) if "：4 张不再挂（场次改走" not in text else
                                "ℹ️ 有 4 张预挂单被撤掉了，不是机器人撤的，多半是因为场次改走了 Predict 的新协议。") + "预挂还开着"), text
        said, _, tail = text.partition("\n")
        assert ("\n" + tail == TAIL) == ("挂上" in said), (said, tail)
        return said.partition("预挂还开着")[2]

    def filled(ctl, clock, pairs) -> None:
        pairs[0]["orders"]["down"]["filled"] = 50.0
    assert await waves(3, filled) == "：4 张几分钟内会按设置重新挂上；2 张不再挂（所在的场次已经有成交）。"

    def all_filled(ctl, clock, pairs) -> None:
        for pair in pairs:
            pair["orders"]["up"]["filled"] = 1.0
    assert await waves(2, all_filled) == "：4 张不再挂（所在的场次已经有成交）。", "nothing comes back: no word on how to stop it"
    # partly filled, the rest of it withdrawn: one of those taken off too (40 withdrawn, 35 of them told of), and the bot withdraws no other side for it
    for part in (0, 1):
        ctl, api, clock, told = await book(3)
        first, second, _ = ([o["id"] for o in pair["orders"].values()] for pair in ctl.ledger.rows.values())
        withdraw(api, [*first, *second])
        withdraw(api, [first[part]], amountFilled=str(int(next(r for r in api.rows.values() if r["id"] == first[part])["amount"]) // 5))
        await look(ctl, clock)
        assert list(ctl.taken) == [*first, *second] and not api.removed, (ctl.taken, api.removed)
        ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS)
        assert told[0][1] == HEAD.format(4) + "预挂还开着：2 张几分钟内会按设置重新挂上；2 张不再挂（所在的场次已经有成交）。" + TAIL, told
        await finish(ctl)

    # placed again already, by the time it is told of (the next ones, half an hour after the last notice at the soonest)
    def back(ctl, clock, pairs) -> None:
        for pair in pairs[:2]:
            ctl.ledger.rows[pair["slug"]] = {**pair, "phase": "active", "attempt": 1}
    assert await waves(3, back) == "：4 张已经按设置重新挂上了；2 张几分钟内会按设置重新挂上。"

    def again_and_gone(ctl, clock, pairs) -> None:  # (placed again and withdrawn once more: its own order is told of by itself)
        ctl.ledger.rows[pairs[0]["slug"]] = {**pairs[0], "phase": "closing", "attempt": 1}
    assert await waves(1, again_and_gone) == "，几分钟内会按设置重新挂上。"

    # its strikes: this withdrawal is one more, counted once the last reads are in
    def struck(n: int, accounted: bool):
        def change(ctl, clock, pairs) -> None:
            pairs[0]["accounted"] = accounted
            ctl.ledger.strikes = lambda: {p.record_key(pairs[0]): n}
        return change
    assert await waves(1, struck(p.MAX_ATTEMPTS - 1, False)) == await waves(1, struck(p.MAX_ATTEMPTS, True)) == "：2 张不再挂（同一档已经试满 5 次）。"
    assert await waves(1, struck(p.MAX_ATTEMPTS - 2, False)) == await waves(1, struck(p.MAX_ATTEMPTS - 1, True)) == "，几分钟内会按设置重新挂上。"

    # too near the start: by the time its last reads are in
    def near(more_ms: int, accounted: bool):
        def change(ctl, clock, pairs) -> None:
            for pair in pairs:
                pair["accounted"] = accounted
            clock.ms = pairs[0]["start_ms"] - ctl.settings.timing("BTC-15M").entry_cutoff * 1000 - more_ms
        return change
    assert await waves(2, near(p.LATE_FILL_MS - 1, False)) == await waves(2, near(-1, True)) == "：2 张几分钟内会按设置重新挂上；2 张不再挂（快开场了）。"
    assert await waves(2, near(p.LATE_FILL_MS, False)) == await waves(2, near(0, True)) == "，几分钟内会按设置重新挂上。"

    # by other settings since (saved in between: a new controller tells of them), a card stopped for the day, a round kept as placed
    def off(ctl, clock, pairs) -> None:
        ctl.settings = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "t", "PREOPEN_15M": "on", "PREOPEN_MARKETS": "eth", "PREOPEN_DB": ":memory:"}).preopen
    assert await waves(1, off) == "：2 张不再挂（按现在的设置不挂）。"

    def fewer(ctl, clock, pairs) -> None:
        pairs[1].update(level=len(ctl.settings.levels_for("BTC-15M")), price="0.31")
    assert await waves(2, fewer) == "：2 张几分钟内会按设置重新挂上；2 张不再挂（按现在的设置不挂）。"

    def moved_up(ctl, clock, pairs) -> None:  # (1.155.56: one above it taken out — its record's place is past the ladder's end, its price is not)
        pairs[1]["level"] = len(ctl.settings.levels_for("BTC-15M"))
    assert await waves(2, moved_up) == "，几分钟内会按设置重新挂上。"

    def there_already(ctl, clock, pairs) -> None:  # (...and quoted again already, where its level is now; another level resting on its old place is not it)
        first = pairs[0]
        ctl.ledger.rows[f"{first['slug']}#1"] = {**first, "slug": f"{first['slug']}#1", "phase": "active", "level": 1}
        ctl.ledger.rows[pairs[1]["slug"]] = {**pairs[1], "phase": "active", "price": "0.31"}
    assert await waves(2, there_already) == "：2 张已经按设置重新挂上了；2 张几分钟内会按设置重新挂上。"

    def stopped(ctl, clock, pairs) -> None:
        ctl.card_stop_until = {"BTC-15M": pairs[0]["start_ms"] + 1}
    assert await waves(2, stopped) == "：2 张几分钟内会按设置重新挂上；2 张不再挂（那张卡今天到了自己的止损线）。"

    def kept(ctl, clock, pairs) -> None:
        ctl.frozen = {p.window_of(pairs[0]): {"x"}}
        ctl.frozen_window = lambda slug: slug == p.window_of(pairs[0])
    assert await waves(2, kept) == "：2 张几分钟内会按设置重新挂上；2 张不再挂（所在的场次还留着按旧设置挂的单）。"

    # Predict's own doing: the rounds moved to its new protocol
    def moved(k: int, switch: bool = False):
        def change(ctl, clock, pairs) -> None:
            m.PROTOCOLS.update({p.window_of(pair): m.PREDICT_PROTOCOL for pair in pairs[:k]})
            ctl.settings = dataclasses.replace(ctl.settings, predict_protocol=switch)
        return change
    kept_known = dict(m.PROTOCOLS)
    try:
        assert await waves(2, moved(2)) == "：4 张不再挂（场次改走了 Predict 的新协议）。"
        m.PROTOCOLS.clear()
        assert await waves(2, moved(1)) == "：2 张几分钟内会按设置重新挂上；2 张不再挂（场次改走了 Predict 的新协议）。"
        m.PROTOCOLS.clear()
        assert await waves(2, moved(2, switch=True)) == "，几分钟内会按设置重新挂上。", "its switch on: placed again there"
    finally:
        m.PROTOCOLS.clear()
        m.PROTOCOLS.update(kept_known)

    # several reasons: how many of each
    def several(ctl, clock, pairs) -> None:
        filled(ctl, clock, pairs)
        ctl.ledger.strikes = lambda: {p.record_key(pairs[1]): 5, p.record_key(pairs[2]): 5}
    assert await waves(4, several) == "：2 张几分钟内会按设置重新挂上；6 张不再挂（所在的场次已经有成交 2 张、同一档已经试满 5 次 4 张）。"

    # nothing new can be placed now
    def short(ctl, clock, pairs) -> None:
        ctl.budget_problem = lambda *a: "可用USDT 0.00U 不够一场双边（49U）"
    assert await waves(1, short) == "，几分钟内会按设置重新挂上。不过现在还挂不了：可用USDT 0.00U 不够一场双边（49U），解决了才会挂。"

    def short_and_filled(ctl, clock, pairs) -> None:
        short(ctl, clock, pairs)
        filled(ctl, clock, pairs)
    assert await waves(1, short_and_filled) == "：2 张不再挂（所在的场次已经有成交）。", "none of them to be placed: nothing on the balance"

    # some more being looked at: what becomes of those is not known yet
    ctl, api, clock, told = await book(3)
    pairs = list(ctl.ledger.rows.values())
    withdraw(api, [oid for pair in pairs for oid in sides(pair)])
    clock.ms += 10_000
    await ctl.account()
    await ctl.monitor_pair(pairs[0])
    pairs[0]["orders"]["up"]["filled"] = 50.0
    ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS)
    assert told[0][1] == (HEAD.format(2) + "另外 4 张也不在挂单列表里了，正在逐张核对。预挂还开着：2 张不再挂（所在的场次已经有成交）；正在核对的，能挂的会陆续重新挂上。" + TAIL), told
    await finish(ctl)


async def read_meanwhile() -> None:
    """The second independent read of 1.155.51: with a full book the account's list takes minutes to read. One begun before a notice and
    ended after it brings orders withdrawn in between — dated when it began, they stood as told of by that notice, and were never said."""
    with tempfile.TemporaryDirectory() as folder:
        ctl, api, clock, told = await book(6, PREOPEN_DB=str(Path(folder) / "pre.sqlite3"))
        sides = lambda pair: [o["id"] for o in pair["orders"].values()]
        pairs = list(ctl.ledger.rows.values())
        withdraw(api, sides(pairs[0]))
        await look(ctl, clock)
        clock.ms += p.TAKEN_OFF_QUIET_MS - 5_000
        plain = api.orders

        async def slow(status="OPEN", *a, **k):
            clock.ms += 5_000
            ctl.tell_taken_off(clock.ms)
            clock.ms += 5_000
            withdraw(api, sides(pairs[1]) + sides(pairs[2]))
            clock.ms += 10_000
            return await plain(status, *a, **k)
        api.orders = slow
        await ctl.account()
        api.orders = plain
        said = ctl.taken_off["said_ms"]
        assert len(told) == 1 and told[0][1].startswith(HEAD.format(2)) and "正在逐张核对" not in told[0][1] and ctl.account_started_ms < said, told
        assert ctl.taken_off_unread() == 4 and all(at > said for oid, at in ctl.left_list.items() if oid not in sides(pairs[0])), ctl.left_list
        for pair in pairs:
            await ctl.monitor_pair(pair)
        assert len(ctl.taken) == 6 and fresh(ctl) == 4, ctl.taken
        clock.ms = said + p.TAKEN_OFF_AGAIN_MS - 1
        ctl.tell_taken_off(clock.ms)
        assert len(told) == 1, "half an hour after the last one"
        clock.ms += 1
        ctl.tell_taken_off(clock.ms)
        assert len(told) == 2 and told[1][1].startswith(HEAD.format(4)) and fresh(ctl) == 0, told
        # ...found gone in the very moment of a notice: by its own record, its id still on the list; by the controller a saved setting begins then
        said = clock.ms
        assert ctl.taken_off["upto_ms"] == said and set(sides(pairs[3])) <= ctl.listed_ids
        withdraw(api, sides(pairs[3]))
        ctl.account_at = said - ctl.account_stale_ms() - 1  # (a list too old to go by: each order's own record read)
        await ctl.monitor_pair(pairs[3])
        assert fresh(ctl) == 2 and [ctl.taken[oid][0] for oid in sides(pairs[3])] == [said + 1] * 2, ctl.taken
        ctl.taken_off["since_ms"] = 0
        ctl.keep_times(p.TAKEN_OFF_KEY, {"said_ms": said, "upto_ms": said})
        ctl.keep_on_stop, last = True, ctl
        ctl.ledger.close()
        ctl.owner.preopen_handed = last
        ctl = p.Controller(ctl.owner)
        ctl.owner.preopen_handed = None
        assert set(sides(pairs[4])) <= last.listed_ids and {ctl.left_list[oid] for oid in sides(pairs[4])} == {said + 1} and ctl.taken_off["upto_ms"] == said, ctl.left_list
        await finish(ctl)


async def the_next_controller() -> None:
    """Each saved setting and each start makes a new controller: it goes on from what the last one was told of and told — the day's line, the
    orders found and not told of yet, the half hour's pace; and a withdrawal long unsettled is not said again by each."""
    with tempfile.TemporaryDirectory() as folder:
        ctl, api, clock, told = await book(4, PREOPEN_DB=str(Path(folder) / "pre.sqlite3"))
        sides = lambda pair: [o["id"] for o in pair["orders"].values()]
        pairs = list(ctl.ledger.rows.values())
        first = p.Controller(ctl.owner)
        assert first.taken == {} and first.left_list == {} and first.taken_off == {"since_ms": 0, "last_ms": 0, "said_ms": -p.TAKEN_OFF_AGAIN_MS, "upto_ms": 0}
        assert (first.stuck_told, first.stuck_said_ms) == (set(), 0)
        first.ledger.close()

        def another(handed=None):
            """The next controller on the same file: after a restart, or ``handed`` over by the last one (a saved setting)."""
            nonlocal ctl
            ctl.ledger.close()
            ctl.owner.preopen_handed = handed
            ctl = p.Controller(ctl.owner)
            ctl.owner.preopen_handed = None
            ctl.api = ctl.cancel_api = api
            api.ctl, ctl.balance = ctl, 10_000.0
            return ctl
        withdraw(api, sides(pairs[0]))
        await look(ctl, clock)
        found = clock.ms
        clock.ms += 20_000
        ctl = another()
        assert ctl.taken_off_line() == LINE.format(2, p.hms(found)) + AGAIN, ctl.taken_off_line()
        ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS)
        assert not told, "its orders not read yet"
        await ctl.account()
        ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS - 1)
        assert not told
        ctl.tell_taken_off(said := clock.ms + p.TAKEN_OFF_QUIET_MS)
        assert len(told) == 1 and told[0][1] == HEAD.format(2) + "预挂还开着，几分钟内会按设置重新挂上。" + TAIL, told
        # told: not again by the next one, however many — the line still there
        clock.ms = said
        for _ in range(2):
            ctl = another()
            await ctl.account()
            assert ctl.taken_off == {"since_ms": 0, "last_ms": 0, "said_ms": said, "upto_ms": said} and len(ctl.taken) == 2
            ctl.tell_taken_off(clock.ms + 10 * p.TAKEN_OFF_AGAIN_MS)
        assert len(told) == 1 and ctl.taken_off_line()
        # withdrawn as a setting is saved: the new controller never saw them on the list, the last one did
        await ctl.account()
        assert set(sides(pairs[1])) <= ctl.listed_ids
        ctl.left_list = {"9999": clock.ms - 5}
        ctl.keep_on_stop, last = True, ctl
        withdraw(api, sides(pairs[1]))
        clock.ms += 30_000
        ctl = another(last)
        assert ctl.left_list == {"9999": last.left_list["9999"], **dict.fromkeys(last.listed_ids, clock.ms)} and ctl.listed_ids == set()
        clock.ms += 10_000
        await ctl.account()
        for pair in list(ctl.ledger.rows.values()):
            await ctl.monitor_pair(pair)
        assert len(ctl.taken) == 4 and fresh(ctl) == 2, ctl.taken
        ctl.tell_taken_off(said + p.TAKEN_OFF_AGAIN_MS - 1)
        assert len(told) == 1, "the half hour's pace goes on"
        ctl.tell_taken_off(said + p.TAKEN_OFF_AGAIN_MS)
        assert len(told) == 2 and "有 2 张预挂单" in told[1][1], told
        # ...one that did not leave its orders resting (it ended on a fault, or was switched off: it withdrew them): not its list
        ctl.keep_on_stop, last = False, ctl
        assert last.listed_ids and another(last).left_list == {}
        # a clock set back since: the pace holds from now, not from a time to come
        clock.ms = said - 5 * p.TAKEN_OFF_AGAIN_MS
        ctl = another()
        assert ctl.taken_off["said_ms"] == ctl.taken_off["upto_ms"] == clock.ms
        clock.ms = said + 3 * p.TAKEN_OFF_AGAIN_MS
        # a day on they are no more; what the file holds otherwise than keep_times writes it: as if nothing were kept
        clock.ms = found + m.DAY_MS
        ctl = another()
        assert len(ctl.taken) == 2, "the two withdrawn later"
        for odd in ([1, 2], {"said_ms": "x"}, {"said_ms": None}, "text", 5):
            ctl.ledger.kept(p.TAKEN_OFF_KEY, odd)
            ctl.ledger.kept(p.STUCK_KEY, odd)
            ctl = another()
            assert ctl.taken_off["said_ms"] == -p.TAKEN_OFF_AGAIN_MS and ctl.stuck_told == set() and ctl.stuck_said_ms == 0, (odd, ctl.taken_off)
        # the withdrawals long unsettled: said once, by whichever controller, and again when their hour is over
        ctl.ledger.kept(p.STUCK_KEY, {})
        ctl = another()
        told.clear()
        stuck = list(ctl.ledger.rows.values())[:2]
        for c in (stuck, stuck, stuck):
            ctl.stuck_pairs = lambda now, c=c: c
            ctl.check_stuck(clock.ms)
            ctl.check_stuck(clock.ms)
            ctl = another()
            clock.ms += 60_000
        assert [key for key, _ in told] == ["preopen:stuck"], told
        assert ctl.stuck_told == {x["slug"] for x in stuck} and ctl.stuck_said_ms == clock.ms - 180_000
        ctl.stuck_pairs = lambda now: stuck
        ctl.check_stuck(ctl.stuck_said_ms + p.STUCK_AGAIN_MS - 1)
        assert len(told) == 1
        ctl.check_stuck(ctl.stuck_said_ms + p.STUCK_AGAIN_MS)
        assert len(told) == 2
        # a file that takes no write: said all the same
        ctl.ledger.kept = lambda *a: (_ for _ in ()).throw(OSError("disk"))
        ctl.keep_times("x", {"a": 1})
        assert ctl.kept_times("x") == {}
        del ctl.ledger.kept
        await finish(ctl)


async def not_these() -> None:
    """Predict's refusals, an order that expired or filled, a removal of the bot's own that its records do not hold: not counted."""
    for status, more in (("INVALIDATED", {}), ("REJECTED", {}), ("FAILED", {}), ("EXPIRED", {}), ("FILLED", {"amountFilled": None}), ("EXPIRED", {"amountFilled": "part"}), ("INVALIDATED", {"amountFilled": "part"})):
        ctl, api, clock, told = await book(1)
        row = next(iter(api.rows.values()))
        filled = {None: row["amount"], "part": str(int(row["amount"]) // 5)}.get(more.get("amountFilled", "0"), "0")
        withdraw(api, [row["id"]], status, amountFilled=filled)
        await look(ctl, clock)
        assert not ctl.taken, (status, ctl.taken)
        await finish(ctl)
    for status in ("CANCELLED", "CANCELED", "cancelled"):
        ctl, api, clock, told = await book(1)
        withdraw(api, [next(iter(api.rows.values()))["id"]], status)
        await look(ctl, clock)
        assert len(ctl.taken) == 1, status
        await finish(ctl)
    # a mode that ended on a ledger it could not write withdrew by the ids, its records left as they were (remove_unrecorded): the next
    # controller finds them resting by the records and withdrawn on Predict — it never saw them on the account's list
    ctl, api, clock, told = await book(2)
    withdraw(api, [r["id"] for r in api.rows.values()])
    ctl.listed_ids, ctl.left_list = set(), {}
    await look(ctl, clock)
    assert not ctl.taken and all(x["phase"] != "active" for x in ctl.ledger.rows.values())
    await finish(ctl)
    # one withdrawn between two snapshots, read before the next (the last one too old to answer for it): it was on the list
    ctl, api, clock, told = await book(1)
    withdraw(api, [r["id"] for r in api.rows.values()])
    clock.ms += ctl.account_stale_ms() + 1
    ctl.left_list = dict.fromkeys(ctl.listed_ids, 5)  # (...and off it before, as the last controller's: a while ago — it is now that they went)
    for pair in list(ctl.ledger.rows.values()):
        await ctl.monitor_pair(pair)
    assert [at for at, _ in ctl.taken.values()] == [clock.ms] * 2, ctl.taken
    await finish(ctl)
    # one side read, the other's read failing: looked at again later — one order is one, however often its record is read
    ctl, api, clock, told = await book(1)
    withdraw(api, [r["id"] for r in api.rows.values()])
    (pair,) = ctl.ledger.rows.values()
    real, reads = p.read_order, []

    async def second_fails(api_, order, pair_):
        reads.append(order["id"])
        if len(reads) == 2:
            raise m.RemoteError("HTTP 500: busy")
        return await real(api_, order, pair_)
    p.read_order = second_fails
    try:
        clock.ms += 10_000
        await ctl.account()
        try:
            await ctl.monitor_pair(pair)
            raise AssertionError("the read's error goes on")
        except m.RemoteError:
            pass
        assert len(ctl.taken) == 1 and pair["phase"] == "active", (ctl.taken, pair["phase"])
        clock.ms += p.LATE_FILL_MS + 10_000
        await ctl.account()
        await ctl.monitor_pair(pair)
    finally:
        p.read_order = real
    assert len(ctl.taken) == 2 and len(reads) == 4 and reads[2] == reads[0], (ctl.taken, reads)
    await finish(ctl)
    # the bot's own withdrawal, at its cancel time, while the order's record is being read
    ctl, api, clock, told = await book(1)
    (pair,) = ctl.ledger.rows.values()
    clock.ms += ctl.account_stale_ms() + 1  # (the snapshot too old to answer for them)

    async def meanwhile(api_, order, pair_):
        if pair["phase"] == "active":
            await ctl.cancel_many([pair], "到时撤单或真实交易暂停", free=True)
            withdraw(api, [o["id"] for o in pair["orders"].values()])
        return await real(api_, order, pair_)
    p.read_order = meanwhile
    try:
        await ctl.monitor_pair(pair)
    finally:
        p.read_order = real
    assert not ctl.taken and not any("taken_off" in o for o in pair["orders"].values()), ctl.taken
    await finish(ctl)
    # a new-protocol order: withdrawn by the account itself (USER, ONCHAIN), not one the book closed
    for (why, n), part in itertools.product((("USER", 1), ("ONCHAIN", 1), ("REJECTED_POST_ONLY", 0), ("EXPIRED", 0)), (0, 5)):
        ctl, api, clock, told = await book(1)
        pair = next(iter(ctl.ledger.rows.values()))
        up = pair["orders"]["up"]
        row = {**api.rows[up["hash"]], "status": "CANCELLED", "statusReason": why, "amountFilled": str(part * 10**18)}
        pair["protocol"] = m.PREDICT_PROTOCOL
        assert p.pair_v2(pair)
        ctl.listed_ids.discard(up["id"])
        ctl.left_list[up["id"]] = clock.ms

        async def read(api_, order, pair_, row=row):
            return dict(row)
        kept, p.read_order = p.read_order, read
        ctl.cancel_many = lambda *a, **kw: asyncio.sleep(0)
        clock.ms += 10_000
        try:
            await ctl.monitor_pair(pair)
        finally:
            p.read_order = kept
        assert len(ctl.taken) == n and up["filled"] == part, (why, part, ctl.taken, up)
        await finish(ctl)


async def the_list() -> None:
    """What left the account's list is known for LEFT_LIST_MS, the oldest let go first."""
    ctl, api, clock, told = await book(2)
    ids = sorted(ctl.listed_ids, key=int)
    withdraw(api, ids[:1])
    clock.ms += 1000
    await ctl.account()
    first = clock.ms
    assert ctl.left_list == {ids[0]: first} and ctl.listed_ids == set(ids[1:])
    withdraw(api, ids[1:2])
    clock.ms = first + p.LEFT_LIST_MS
    await ctl.account()
    assert ctl.left_list == {ids[0]: first, ids[1]: clock.ms}
    clock.ms += 1
    await ctl.account()
    assert list(ctl.left_list) == [ids[1]]
    clock.ms += 10 * p.LEFT_LIST_MS
    await ctl.account()
    assert ctl.left_list == {}
    await finish(ctl)


async def in_the_loop() -> None:
    """The cancellation loop asks (tell_taken_off), and the notice is a must one: about orders the owner wanted gone."""
    import live as L
    assert "preopen:taken-off" in L.LiveBot.LIVE_NOTE_MUST and L.LiveBot.LIVE_NOTE_EVERY["preopen:taken-off"] == 0
    ctl, api, clock, told = await book(1)
    asked = []
    ctl.tell_taken_off = lambda now: asked.append(now) or ctl.owner.stopping.set()
    await asyncio.wait_for(ctl.cancellation_turns(), 10)
    assert asked == [clock.ms], asked
    await finish(ctl)
    # a fault in the words of either notice: logged once, and the withdrawals behind it go out in that very turn
    ctl, api, clock, told = await book(1)
    turns, pair = [], next(iter(ctl.ledger.rows.values()))

    def broken(*_):
        raise KeyError("name")
    ctl.stuck_pairs = ctl.taken_off_text = broken
    ctl.account_at = clock.ms
    ctl.taken_off.update(since_ms=clock.ms - 1 - p.TAKEN_OFF_MOST_MS, last_ms=clock.ms - 1 - p.TAKEN_OFF_QUIET_MS, said_ms=-p.TAKEN_OFF_AGAIN_MS)
    due = ctl.due
    ctl.due = lambda now: (turns.append(now), len(turns) == 2 and ctl.owner.stopping.set(), due(now))[2]
    clock.ms = pair["start_ms"] - 1000
    ctl.stuck_checked_ms = clock.ms - 60_000
    with unittest.TestCase().assertLogs(p.LOG, "WARNING") as logs:
        await asyncio.wait_for(ctl.cancellation_turns(), 10)
    said = [x.split("：", 1)[1] for x in logs.output if "一条提醒没说成" in x]
    assert said == ["一条提醒没说成（check_stuck）：'name'", "一条提醒没说成（tell_taken_off）：'name'"], logs.output
    assert len(turns) == 2 and ctl.taken_off["since_ms"] == 0 and not told, (turns, ctl.taken_off, told)
    assert pair["phase"] != "active" and api.removed, (pair["phase"], api.removed)
    await finish(ctl)


async def the_status() -> None:
    """The day beside a time that is not today's; each reason for a round not placed once, with the rounds it holds for."""
    ctl, api, clock, told = await book(1)
    now = clock.ms
    ctl.listed_at.clear()
    assert "发布节奏" not in ctl.status(), "nothing listed yet: no line of it"
    later = now + 25 * 3_600_000
    assert p.day_hms(now, now) == p.hms(now) == "09:00:20" and p.day_hms(later, now) == "11-07 10:00:20" and p.day_hms(now, later) == "11-06 09:00:20", p.day_hms(later, now)
    ctl.listed_at = {"BTC-1D": now - 3_600_000, "BTC-15M": now - 60_000}
    line = next(x for x in ctl.status().split("\n") if x.startswith("发布节奏"))
    assert line.endswith("：BTC-15M 上次 08:59:20，下次预计 09:14:20；BTC-1D 上次 08:00:20，下次预计 11-07 08:00:20"), line
    pair = next(iter(ctl.ledger.rows.values()))
    ctl.listed_by_card["BTC-15M"] = ctl.listed_until_ms = pair["start_ms"]
    assert f"，挂到 {p.hms(pair['start_ms'])}" in ctl.status()
    pair["start_ms"] += m.DAY_MS
    assert f"，挂到 11-07 {p.hms(pair['start_ms'])}" in ctl.status(), ctl.status()
    many = types.SimpleNamespace(**{**ctl.settings.__dict__}) if hasattr(ctl.settings, "__dict__") else None
    assert many is None or many.markets == {"BTC-15M"} or many.markets == frozenset({"BTC-15M"}), many
    pair["start_ms"] -= m.DAY_MS
    # ...and every other time /preopen and /preopen check say that may be of another day
    old, line = now - 10 * 3_600_000, lambda head: next(x for x in ctl.status().split("\n") if x.startswith(head))
    assert p.other_day(now, now) == "" and p.other_day(old, now) == "11-05 " and p.day_hms(old, now) == "11-05 23:00:20"
    for at, said in ((now - 1000, "09:00:19"), (old, "11-05 23:00:20")):
        ctl.recon.last_ms, ctl.started_ms, ctl.fastest = at, now - 4 * m.DAY_MS, (412, at)
        assert f"：{said} 对过；" in ctl.recon.line() and f"本次启动后最快的一分钟 412 张（{said}）" in line("速度："), (ctl.recon.line(), line("速度："))
        ctl.limited_at.clear()
        ctl.limited_at.append(at)
        ctl.parked = {"btc-updown-15m-1": (at, {"name": "一场"})}
        assert f"24 小时内触发 1 次，最近 {said}" in ctl.check() and f"一场 等到 {said}" in ctl.check() and ctl.check().startswith("开盘前预挂体检 09:00:20："), ctl.check()
        clock.ms = at
        api.why = m.RemoteError("x")
        ctl.cooldown = lambda: "冷却中"
        await ctl.discover()
        clock.ms = now
        assert ctl.scan_note == f"{p.hms(at)} 没扫：冷却中" and line("扫描：").startswith(f"扫描：{said} 没扫：冷却中（"), line("扫描：")
        # (...and of a pass that ran)
        async def nothing(*_):
            return None
        ctl.cooldown, ctl.probe_listings, ctl.reread_known, ctl.scan_note_ms, clock.ms = (lambda: ""), nothing, nothing, 0, at
        await ctl.discover()
        clock.ms = now
        assert line("扫描：").startswith(f"扫描：{said} 探 0 卡、读 0 场，找到 0 档（"), line("扫描：")
        del ctl.probe_listings, ctl.reread_known
        ctl.sniff_stats.update(reads=1, error="x", error_at=at)
        assert f"；{said} 出错：x，" in ctl.sniff_note(), ctl.sniff_note()
        p.SPEED_LAST.update(at=at, line="够用")
        assert ctl.speed_stop() == f"现在没有在跑的测速。上次（{said}）：够用", ctl.speed_stop()
        assert ctl.speed_report({"began_ms": at, "took": 60, "steps": []})[0].startswith(f"🧪 预挂专用 Key 测速（{said} 开始，")
        ctl.speed_state = {"began_ms": at, "paces": [60]}
        assert ctl.speed_progress().startswith(f"{said} 开始，"), ctl.speed_progress()
        del ctl.cooldown
    p.SPEED_LAST.clear()
    ctl.limited_at.clear()
    ctl.parked, ctl.scan_note, ctl.speed_state = {}, "", {}
    assert line("扫描：").startswith("扫描：还没扫过（")
    # 没挂的已发布场次
    assert ctl.skipped_line() == "" and "没挂的已发布场次" not in ctl.status()
    slug = lambda k: f"btc-updown-15m-{(TP.NOW + k * 15 * MIN) // 1000}"
    for k in range(5):
        ctl.note_skipped(slug(k), "理由甲")
    ctl.note_skipped("not-a-card-of-the-mode", "理由乙")
    ctl.note_skipped(slug(200), "理由丙")
    ctl.note_skipped(slug(5), "理由丁")
    ctl.note_skipped(slug(6), "理由甲")
    # (the three latest reasons, the latest first; every round of theirs counted that is still to come and has no order resting: the first of
    # 甲's five has begun, the fourth is the one hung above)
    assert (pair["start_ms"], pair["phase"]) == (TP.NOW + 45 * MIN, "active") and slug(3) == p.window_of(pair), pair
    said = (f"\n没挂的已发布场次：BTC-15M {p.when(TP.NOW + 90 * MIN, now)}、BTC-15M {p.when(TP.NOW + 60 * MIN, now)}、BTC-15M {p.when(TP.NOW + 30 * MIN, now)} 等 4 场：理由甲；"
            f"BTC-15M {p.when(TP.NOW + 75 * MIN, now)}：理由丁；BTC-15M {p.when(TP.NOW + 3000 * MIN, now)}：理由丙")
    assert ctl.skipped_line() == said, ctl.skipped_line()
    # (one begun is let go for good; the one hung is said again once nothing of it rests)
    assert slug(0) not in ctl.skipped and slug(3) in ctl.skipped and ctl.skipped_line() == said
    pair["phase"] = "closed"
    assert ctl.skipped_line() == said.replace(f"BTC-15M {p.when(TP.NOW + 30 * MIN, now)} 等 4 场", f"BTC-15M {p.when(TP.NOW + 45 * MIN, now)} 等 5 场"), ctl.skipped_line()
    pair["phase"] = "active"
    assert "11-08 11:00" in ctl.skipped_line(), "the day of a round that is not today's"
    assert ctl.skipped_line() + "\n" in ctl.status() + "\n"
    clock.ms += 1000  # ...looked at again later: the latest now
    ctl.note_skipped("not-a-card-of-the-mode", "理由戊")
    assert ctl.skipped_line().startswith("\n没挂的已发布场次：not-a-card-of-the-mode：理由戊；BTC-15M 10:30、"), ctl.skipped_line()
    assert "理由丙" not in ctl.skipped_line() and "理由丁" in ctl.skipped_line(), ctl.skipped_line()
    await finish(ctl)


async def in_words() -> None:
    """The notice of withdrawals long unsettled says each side's state in words, none by the code's own; how soon such notices come."""
    ctl, _, clock, told = await book(1)
    (pair,) = ctl.ledger.rows.values()
    ctl.stuck_pairs = lambda now: [pair]
    states = set(re.findall(r'''(?:"state"\] = |"state": |state=)"([a-z_]+)"''', (ROOT / "preopen.py").read_text(encoding="utf-8")))
    assert states == set(p.ORDER_WORDS) and len(states) == 9, states ^ set(p.ORDER_WORDS)
    said = {}
    for state in states:
        ctl.stuck_told = set()
        pair["orders"]["up"]["state"], pair["orders"]["down"]["state"] = state, "removed"
        ctl.check_stuck(clock.ms)
        said[state] = re.search("仍未结清：涨：(.*?)；跌：已撤，成交还没核对", told[-1][1])[1]
    assert said == {"open": "还没确认撤掉", "placing": "下单结果还不知道", "unknown": "下单结果还不知道", "removed": "已撤，成交还没核对", "final": "已核对",
                    "prepared": "还没发出", "not_sent": "没发出", "rejected": "被拒绝", "not_found": "查不到"}, said
    assert (p.STUCK_AGAIN_MS, p.TAKEN_OFF_AGAIN_MS, p.LEFT_LIST_MS, p.TAKEN_OFF_QUIET_MS, p.TAKEN_OFF_MOST_MS) == (60 * MIN, 30 * MIN, 60 * MIN, 45_000, 3 * MIN)
    await finish(ctl)


def before_the_open() -> None:
    """The Shanghai index before 09:30: 未开盘, 集合竞价 from 09:15 — 已收盘 stood there all morning, its price moving beside it."""
    feed = m.CnIndex.__new__(m.CnIndex)
    bj = lambda d, h, mi: int(dt.datetime(2026, 12, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
    quote = lambda at: types.SimpleNamespace(quoted_ms=at)
    for d, h, mi, quoted, want in ((25, 0, 0, None, "未开盘"), (25, 9, 14, bj(24, 15, 0), "未开盘"), (25, 9, 15, bj(24, 15, 0), "集合竞价"), (25, 9, 29, bj(25, 9, 28), "集合竞价"),
                                   (25, 9, 30, bj(25, 9, 30), "交易中"), (25, 9, 30, bj(24, 15, 0), "已收盘"), (25, 14, 59, bj(25, 14, 59), "交易中"),
                                   (25, 15, 0, bj(25, 15, 0), "已收盘"), (26, 9, 20, bj(25, 15, 0), "休市"), (28, 9, 20, bj(25, 15, 0), "休市")):
        feed.quote = None if quoted is None else quote(quoted)
        assert feed.status(bj(d, h, mi), frozenset({dt.date(2026, 12, 28)})) == want, (d, h, mi, want, feed.status(bj(d, h, mi), frozenset()))


async def main() -> None:
    before_the_open()
    for check in (by_hand, pace, a_large_one, what_becomes_of_them, read_meanwhile, the_next_controller, not_these, the_list, in_the_loop, the_status, in_words):
        await check()
    print("TAKEN_OFF_OK")


if __name__ == "__main__":
    asyncio.run(main())
