"""1.155.51 (the third walk-through, 33): pre-open orders withdrawn on Predict's website are placed again by the settings within minutes, and
nothing said so. The owner is told once, with how many and what stops it; /preopen says it for a day. Not said: of what the bot withdrew
itself (a crashed mode's withdrawal without the records included), of Predict's refusals, while the mode is paused. And the status' times:
a daily card's day beside the hour, each reason for a round not placed once."""
import asyncio
import datetime as dt
import re
import sys
import types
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
    assert ctl.taken_off["all"] == 0 and "不是机器人撤的" not in ctl.status()
    ids = [r["id"] for r in api.rows.values()]
    # the whole of two rounds, and one side of the third
    withdraw(api, ids[:5])
    await look(ctl, clock)
    at = clock.ms
    assert ctl.taken_off["new"] == ctl.taken_off["all"] == 5, ctl.taken_off
    assert api.removed == [ids[5]], "the other side of the third withdrawn by the bot: not counted"
    ctl.tell_taken_off(clock.ms)
    assert not told, "more may be on their way"
    ctl.tell_taken_off(at + p.TAKEN_OFF_QUIET_MS - 1)
    assert not told
    ctl.tell_taken_off(at + p.TAKEN_OFF_QUIET_MS)
    assert told == [("preopen:taken-off", "ℹ️ 有 5 张预挂单被撤掉了，不是机器人撤的，多半是你在 Predict 网站上撤的。预挂还开着，几分钟内会按设置重新挂上（快开场的场次不再挂）。\n"
                     "不想让它再挂：发 /preopen pause（还挂着的也一起撤掉，恢复发 /preopen resume），或者在控制台关掉“开盘前预挂”")], told
    ctl.tell_taken_off(at + 10 * p.TAKEN_OFF_AGAIN_MS)
    assert len(told) == 1 and ctl.taken_off["new"] == 0, "once"
    line = f"\n不是机器人撤的预挂单：5 张（最近一次 {p.hms(at)}，多半是在 Predict 网站上撤的）；会按设置重新挂，不想再挂就发 /preopen pause"
    assert line + "\n" in ctl.status() + "\n", ctl.status()
    # ...paused: nothing is placed again, and it says no such thing
    ctl.withdrawing = lambda: "暂停"
    assert line.split("；")[0] in ctl.status() and "会按设置重新挂，" not in ctl.status(), ctl.status()
    del ctl.withdrawing
    ctl.winding = "关着"
    assert "会按设置重新挂，" not in ctl.taken_off_line()
    ctl.winding = ""
    clock.ms = at + m.DAY_MS
    assert ctl.taken_off_line() and p.day_hms(at, clock.ms) in ctl.taken_off_line() and p.day_hms(at, clock.ms) != p.hms(at), "the day beside the hour"
    clock.ms += 1
    assert ctl.taken_off_line() == "", "a day on: said no more"
    await finish(ctl)


async def pace() -> None:
    """Thousands withdrawn at once are read for minutes: told when the reading pauses, or three minutes after the first; the next ones
    half an hour after that notice at the soonest; not told while no chat takes it."""
    ctl, api, clock, told = await book(1)
    oid = next(iter(ctl.listed_ids))
    at = clock.ms
    for k in range(180):
        clock.ms = at + 1000 * k
        ctl.note_taken_off(oid)
        ctl.tell_taken_off(clock.ms)
    assert not told and ctl.taken_off["new"] == 180
    clock.ms = at + p.TAKEN_OFF_MOST_MS
    ctl.owner.live_notify = lambda text, key="", **kw: False
    ctl.tell_taken_off(clock.ms)
    assert ctl.taken_off["new"] == 180 and ctl.taken_off["said_ms"] < 0, "no chat took it: not told"
    ctl.owner.live_notify = lambda text, key="", **kw: told.append((key, text)) or True
    ctl.tell_taken_off(clock.ms)
    assert len(told) == 1 and "有 180 张预挂单" in told[0][1], told
    said = clock.ms
    clock.ms += 1000
    ctl.note_taken_off(oid)
    ctl.tell_taken_off(said + p.TAKEN_OFF_AGAIN_MS - 1)
    assert len(told) == 1
    ctl.tell_taken_off(said + p.TAKEN_OFF_AGAIN_MS)
    assert len(told) == 2 and "有 1 张预挂单" in told[1][1] and ctl.taken_off["all"] == 181, told
    # paused between: nothing is placed again — nothing said, then or later
    clock.ms = said + 2 * p.TAKEN_OFF_AGAIN_MS
    ctl.note_taken_off(oid)
    ctl.withdrawing = lambda: "暂停"
    ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS)
    del ctl.withdrawing
    ctl.tell_taken_off(clock.ms + 2 * p.TAKEN_OFF_AGAIN_MS)
    assert len(told) == 2 and ctl.taken_off["new"] == 0
    # ...withdrawn while it is paused, or winding up: not counted
    n = ctl.taken_off["all"]
    ctl.withdrawing = lambda: "暂停"
    ctl.note_taken_off(oid)
    del ctl.withdrawing
    ctl.winding = "关着"
    ctl.note_taken_off(oid)
    ctl.winding = ""
    assert ctl.taken_off["all"] == n
    ctl.note_taken_off(oid)
    assert ctl.taken_off["all"] == n + 1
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
    assert ctl.taken_off_unread() == 10 and ctl.taken_off["new"] == 0, "nothing told of on this alone: filled ones leave the list too"
    ctl.tell_taken_off(clock.ms)
    first = clock.ms
    for pair in pairs[:2]:
        await ctl.monitor_pair(pair)
    assert (ctl.taken_off["new"], ctl.taken_off_unread()) == (4, 6), (ctl.taken_off, ctl.taken_off_unread())
    clock.ms = first + p.TAKEN_OFF_QUIET_MS
    ctl.tell_taken_off(clock.ms)
    assert len(told) == 1 and told[0][1].split("\n")[0] == (
        "ℹ️ 有 4 张预挂单被撤掉了，不是机器人撤的，多半是你在 Predict 网站上撤的。另外 6 张也不在挂单列表里了，正在逐张核对。"
        "预挂还开着，核对完的会按设置陆续重新挂上（快开场的场次不再挂）。"), told
    assert told[0][1].split("\n")[1].startswith("不想让它再挂：发 /preopen pause（")
    said = clock.ms
    for pair in pairs[2:]:
        await ctl.monitor_pair(pair)
    assert ctl.taken_off_unread() == 0 and (ctl.taken_off["new"], ctl.taken_off["all"], ctl.taken_off["since_ms"]) == (0, 10, 0), ctl.taken_off
    assert "不是机器人撤的预挂单：10 张" in ctl.status()
    ctl.tell_taken_off(said + 10 * p.TAKEN_OFF_AGAIN_MS)
    assert len(told) == 1, "the six were in the notice"
    # ...gone from the list after the notice: told of, half an hour after it
    clock.ms = said + 20_000
    withdraw(api, sides(pairs[5]))
    await look(ctl, clock)
    assert (ctl.taken_off["new"], ctl.taken_off["all"]) == (2, 12)
    ctl.tell_taken_off(said + p.TAKEN_OFF_AGAIN_MS)
    assert len(told) == 2 and "有 2 张预挂单" in told[1][1] and "另外" not in told[1][1] and "几分钟内会按设置重新挂上（快" in told[1][1], told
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
    assert not told and ctl.taken_off["new"] == ctl.taken_off["since_ms"] == 0 and ctl.taken_off["said_ms"] < 0, ctl.taken_off
    withdraw(api, sides(pairs[1]))
    await look(ctl, clock)
    ctl.tell_taken_off(clock.ms + p.TAKEN_OFF_QUIET_MS)
    assert len(told) == 1 and "有 2 张预挂单" in told[0][1], told
    await finish(ctl)


async def not_these() -> None:
    """Predict's refusals, an order that expired or filled, a removal of the bot's own that its records do not hold: not counted."""
    for status, more in (("INVALIDATED", {}), ("REJECTED", {}), ("FAILED", {}), ("EXPIRED", {}), ("FILLED", {"amountFilled": None}), ("CANCELLED", {"amountFilled": "part"})):
        ctl, api, clock, told = await book(1)
        row = next(iter(api.rows.values()))
        filled = {None: row["amount"], "part": str(int(row["amount"]) // 5)}.get(more.get("amountFilled", "0"), "0")
        withdraw(api, [row["id"]], status, amountFilled=filled)
        await look(ctl, clock)
        assert ctl.taken_off["all"] == 0, (status, ctl.taken_off)
        await finish(ctl)
    for status in ("CANCELLED", "CANCELED", "cancelled"):
        ctl, api, clock, told = await book(1)
        withdraw(api, [next(iter(api.rows.values()))["id"]], status)
        await look(ctl, clock)
        assert ctl.taken_off["all"] == 1, status
        await finish(ctl)
    # a mode that ended on a ledger it could not write withdrew by the ids, its records left as they were (remove_unrecorded): the next
    # controller finds them resting by the records and withdrawn on Predict — it never saw them on the account's list
    ctl, api, clock, told = await book(2)
    withdraw(api, [r["id"] for r in api.rows.values()])
    ctl.listed_ids, ctl.left_list = set(), {}
    await look(ctl, clock)
    assert ctl.taken_off["all"] == 0 and all(x["phase"] != "active" for x in ctl.ledger.rows.values())
    await finish(ctl)
    # one withdrawn between two snapshots, read before the next (the last one too old to answer for it): it was on the list
    ctl, api, clock, told = await book(1)
    withdraw(api, [r["id"] for r in api.rows.values()])
    clock.ms += ctl.account_stale_ms() + 1
    for pair in list(ctl.ledger.rows.values()):
        await ctl.monitor_pair(pair)
    assert ctl.taken_off["all"] == 2, ctl.taken_off
    await finish(ctl)
    # a new-protocol order: withdrawn by the account itself (USER, ONCHAIN), not one the book closed
    for why, n in (("USER", 1), ("ONCHAIN", 1), ("REJECTED_POST_ONLY", 0), ("EXPIRED", 0)):
        ctl, api, clock, told = await book(1)
        pair = next(iter(ctl.ledger.rows.values()))
        up = pair["orders"]["up"]
        row = {**api.rows[up["hash"]], "status": "CANCELLED", "statusReason": why}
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
        assert ctl.taken_off["all"] == n, (why, ctl.taken_off)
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


async def the_status() -> None:
    """The day beside a time that is not today's; each reason for a round not placed once, with the rounds it holds for."""
    ctl, api, clock, told = await book(1)
    now = clock.ms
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
    # 没挂的已发布场次
    assert ctl.skipped_line() == "" and "没挂的已发布场次" not in ctl.status()
    slug = lambda k: f"btc-updown-15m-{(TP.NOW + k * 15 * MIN) // 1000}"
    for k in range(5):
        ctl.note_skipped(slug(k), "理由甲")
    ctl.note_skipped("not-a-card-of-the-mode", "理由乙")
    ctl.note_skipped(slug(200), "理由丙")
    ctl.note_skipped(slug(5), "理由丁")
    ctl.note_skipped(slug(6), "理由甲")
    # (the three latest reasons, the latest first; every round of theirs counted, however long ago)
    assert ctl.skipped_line() == (f"\n没挂的已发布场次：BTC-15M {p.when(TP.NOW + 90 * MIN, now)}、BTC-15M {p.when(TP.NOW + 60 * MIN, now)}、BTC-15M {p.when(TP.NOW + 45 * MIN, now)} 等 6 场：理由甲；"
                                  f"BTC-15M {p.when(TP.NOW + 75 * MIN, now)}：理由丁；BTC-15M {p.when(TP.NOW + 3000 * MIN, now)}：理由丙"), ctl.skipped_line()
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
    for check in (by_hand, pace, a_large_one, not_these, the_list, in_the_loop, the_status, in_words):
        await check()
    print("TAKEN_OFF_OK")


if __name__ == "__main__":
    asyncio.run(main())
