"""1.155.47 — the read-only audit's P2-030: one row of the account's positions that does not say which outcome it is of (an indexSet
int() cannot read: 'YES', '1.0', a list), or how many shares it holds, is that row's problem alone (fakes only, offline — never
Predict, a BNB node or Telegram).

- It raised out of whatever read the positions: the minute's check of them (live_late_fills) every minute — no late fill booked, no fee
  trimmed, on any market; the look for an order that cannot be found (live_unexplained); /live fills; the review page's list.
- The row is left out and said (/live's errors once as it changes, /diag, /live fills, the review page); its market's records are not
  trimmed or re-priced on what the other rows say; every other market goes on as usual.
- An order that cannot be found on that very market is not ended "filled nothing": the row may be its fill; and the money kept for a
  cancelled order whose fills were never read back stays kept until its market's rows can be read.

Run: python tests/test_bad_position.py
"""
import asyncio
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import live as L
import main as m

_src = (ROOT / "tests" / "test_audit7_c.py").read_text(encoding="utf-8").split("\nasync def run() -> None:")[0]
A: dict = {"__file__": str(ROOT / "tests" / "test_audit7_c.py"), "__name__": "test_audit7_c_head"}
exec(compile(_src, "test_audit7_c_head", "exec"), A)  # its helpers (taker, positions, unknown_maker) and test_trading's fakes under them
T, taker, positions, unknown_maker, TNOW, TID, MID, WEI, hsi, tstep, tworld = (A[k] for k in (
    "T", "taker", "positions", "unknown_maker", "TNOW", "TID", "MID", "WEI", "hsi", "tstep", "tworld"))
MIN = 60_000
BAD = ("YES", "1.0", [1], {"a": 1}, -1, float("inf"))  # what an indexSet has been, or may come to be


def odd(index_set="YES", shares: float = 7.0, market: int = 555, name: str = "Yes", title: str = "甲市场") -> dict:
    """A position whose outcome cannot be told (``index_set`` as given; None: not stated)."""
    outcome = {"name": name, "onChainId": "55x"}
    if index_set is not None:
        outcome["indexSet"] = index_set
    return {"id": f"odd{market}", "market": {"id": market, "title": title}, "outcome": outcome, "amount": str(int(shares * WEI))}


def ended(bot, t, shares: float, price: float = 0.5, tid: str = TID) -> None:
    """The order over, ``shares`` of its 100 filled as its own record says it."""
    bot.live.api.open.pop(t["live"]["order_id"], None)
    bot.live_finish(tid, t, {"id": "x", "status": "CANCELLED", "amount": str(100 * WEI), "amountFilled": str(int(shares * WEI)),
                             "averagePrice": str(price)}, None, TNOW + 5_000)
    bot.live_save(tid, t)  # (where it lives now: an order over with nothing filled may have left its slot)


async def checks(bot, at: int, looks: int = 2) -> None:
    for k in range(looks):
        bot.live_late_checked = 0
        await bot.live_late_fills(at + k * 61_000)


def diag(bot) -> str:
    """/diag's line of the step, with the sync's detail (as a step leaves it)."""
    bot.reference_state = {"模拟交易": {"ok_at": time.time() - 2, "error": "", "error_at": 0, "ms": 900, "runs": 50}}
    bot.live_sync_detail = {"pages": 1, "bounded": True, "list_s": 0.3, "markets": 0, "filter": False, "reads": 6, "later": 0, "work_s": 0.5, "records": 16}
    bot.live_late_last = {"s": 0.1, "pages": 1}
    return "\n".join(x for x in bot.diag_state(bot.market.now_ms()) if "持仓核对" in x)


# --- the minute's check -----------------------------------------------------------------------------------------------------------
async def late_fill_beside() -> None:
    """A late fill on 恒生 is booked whatever a row of another market looks like — before it and after it in the list."""
    for bad in BAD:
        for first in (True, False):
            bot, t = await taker()
            ended(bot, t, 0)
            assert (t["status"], t["shares"]) == ("cancelled", 0.0), (t["status"], t["shares"])
            positions(bot, up=30)
            rows = bot.live.api.positions_rows
            bot.live.api.positions_rows = [odd(bad), *rows] if first else [*rows, odd(bad)]
            await checks(bot, TNOW + 11 * MIN)
            assert t["shares"] == 30.0 and t["live"]["adopted"]["shares"] == 30.0, (bad, first, t["shares"])
            assert list(bot.live_murky) == ["555"], bot.live_murky
            said = [x for x in bot.live_errors if "读不懂" in x]
            assert len(said) == 1 and "甲市场 / Yes" in said[0] and "恒生指数" not in said[0], bot.live_errors  # once, not every minute


async def late_fill_own_row() -> None:
    """A row of the very outcome whose amount cannot be read says nothing of it: what the other row shows beyond the records is booked,
    whatever time the odd one bears (a holding changed after every order's end is no fill of theirs)."""
    bot, t = await taker()
    ended(bot, t, 0)
    positions(bot, up=30)
    bot.live.api.positions_rows.append({**odd(1, 1, 101, "Up", "恒生指数"), "amount": "一份", "updatedAt": TNOW + 9 * MIN})
    assert bot.position_time(bot.live.api.positions_rows[-1]) == TNOW + 9 * MIN, bot.live.api.positions_rows[-1]
    await checks(bot, TNOW + 11 * MIN)
    assert t["shares"] == 30.0 and list(bot.live_murky) == ["101"], (t["shares"], bot.live_murky)


async def trim_beside() -> None:
    """The fee taken in shares is trimmed off 恒生's record as usual beside another market's odd row; an odd row of 恒生 itself holds
    that trim — the shares it does not place may be the ones that seem to be missing — until it can be read."""
    bot, t = await taker()
    ended(bot, t, 50)
    positions(bot, up=49)
    bot.live.api.positions_rows.append(odd())
    await checks(bot, TNOW + 2 * MIN)
    assert (t["shares"], t["fee_shares"]) == (49.0, 1.0), (t["shares"], t.get("fee_shares"))
    for row in (odd("YES", 1.0, 101, "Up", "恒生指数"), odd(None, 1.0, 101, "Up", "恒生指数"), {**odd(1, 1.0, 101, "Up", "恒生指数"), "amount": "一份"}):
        bot, t = await taker()
        ended(bot, t, 50)
        positions(bot, up=49)
        good = list(bot.live.api.positions_rows)
        bot.live.api.positions_rows = [*good, row]
        await checks(bot, TNOW + 2 * MIN, 3)
        assert t["shares"] == 50.0 and not t.get("fee_shares") and not bot.live_trim_seen, (row, t["shares"], bot.live_trim_seen)
        assert list(bot.live_murky) == ["101"] and any("恒生指数 / Up" in x for x in bot.live_errors), (bot.live_murky, bot.live_errors)
        bot.live.api.positions_rows = good
        await checks(bot, TNOW + 10 * MIN)
        assert (t["shares"], t["fee_shares"]) == (49.0, 1.0) and not bot.live_murky, (t["shares"], bot.live_murky)


async def price_held() -> None:
    """A late fill's cost is not taken from the holding's average while a row of its market cannot be read (another market's: as usual)."""
    for market, after in ((101, 0.5), (555, 0.42)):
        bot, t = await taker()
        ended(bot, t, 0)
        positions(bot, up=30)
        await checks(bot, TNOW + 11 * MIN)
        assert t["shares"] == 30.0 and abs(t["price"] - 0.5) < 0.02, (t["shares"], t["price"])
        t["live"].pop("adopted_price_fixed", None)
        bot.live.api.positions_rows[0]["avgPrice"] = "0.42"  # (the row states its average from now on)
        bot.live.api.positions_rows.append(odd("YES", 3.0, market))
        was = t["price"]
        await checks(bot, TNOW + 14 * MIN, 1)
        if market == 101:
            assert t["price"] == was, t["price"]
        else:
            assert abs(t["price"] - after) < 0.02, t["price"]


async def said_once() -> None:
    """The row is said when it comes, not every minute; a second one is said as it comes; gone: nothing left of it."""
    bot, t = await taker()
    ended(bot, t, 50)
    positions(bot, up=50)
    said = lambda: [x for x in bot.live_errors if "读不懂" in x]
    good = list(bot.live.api.positions_rows)
    bot.live.api.positions_rows = [*good, odd()]
    await checks(bot, TNOW + 2 * MIN, 3)
    assert len(said()) == 1 and "'YES'" in said()[0], said()
    bot.live.api.positions_rows = [*good, odd(), odd("NO", 2, 556, "No", "再一个")]
    await checks(bot, TNOW + 10 * MIN, 3)
    assert len(said()) == 2 and "2 个市场" in said()[1] and "再一个 / No" in said()[1] and "甲市场" not in said()[1], said()
    assert "，跳过了 2 个市场里读不懂的持仓（/live fills 看是哪一行））" in diag(bot), diag(bot)
    bot.live.api.positions_rows = good
    await checks(bot, TNOW + 20 * MIN, 1)
    assert not bot.live_murky and len(said()) == 2 and "读不懂" not in diag(bot), (bot.live_murky, said())
    # an emptied row says nothing it should: no word about it
    bot.live.api.positions_rows = [*good, {**odd(), "amount": "0"}]
    await checks(bot, TNOW + 22 * MIN, 1)
    assert not bot.live_murky and len(said()) == 2, (bot.live_murky, said())


async def said_once_a_market() -> None:
    """The same market's rows in another order, or one's amount moving, is no news: a word about it was one a minute."""
    bot, t = await taker()
    ended(bot, t, 50)
    positions(bot, up=50)
    said = lambda: [x for x in bot.live_errors if "读不懂" in x]
    good = list(bot.live.api.positions_rows)
    for k in range(6):
        two = [odd("YES", 7 + k), odd("NO", 2, 555, "No")]
        bot.live.api.positions_rows = [*good, *(two if k % 2 else two[::-1])]
        await checks(bot, TNOW + (2 + 2 * k) * MIN, 1)
        assert bot.live_murky == {"555": "甲市场 / No：分不出是哪一边（写的是 'NO'）"}, (k, bot.live_murky)
    assert len(said()) == 1, said()
    for k in range(3):  # (nor an amount that cannot be read and moves from look to look)
        bot.live.api.positions_rows = [*good, {**odd(1, 1, 555, "Up"), "amount": f"{k}x"}]
        await checks(bot, TNOW + (20 + 2 * k) * MIN, 1)
        assert "555" in bot.live_murky and f"'{k}x'" in bot.live_murky["555"], (k, bot.live_murky)
    assert len(said()) == 1, said()


async def money_kept() -> None:
    """A cancelled order whose fills were never read back: the money kept for what it may have filled is let go of once a check has
    looked at its market — not by one that passed over a row there. Another market's odd row holds nothing."""
    for market, before in ((101, 50.0), (555, 0.0)):
        bot, t = await taker()
        fake, now, oid = bot.live.api, TNOW + 15 * MIN, t["live"]["order_id"]
        bot.market.now = now
        fake.fill(oid, 100, price=0.5)
        fake.open.pop(oid)["status"] = "CANCELLED"
        stale = int(time.time() * 1000) - m.FILLS_PENDING_MAX_MS - MIN
        t["live"].update(state="done", final="cancelled", fills_unread=stale, fills_unread_at=now)
        t.update(status="cancelled", shares=0.0, unfilled=100.0)
        bot.sim_save([(TID, t)])
        fake.order = lambda o, h="": asyncio.sleep(0, None)  # (Predict knows it no more)
        assert abs(bot.live_reserved(t) - 50.0) < 1e-9, bot.live_reserved(t)
        good = list(fake.positions_rows)
        fake.positions_rows = [*good, odd("YES", 100, market, "Up", "恒生指数" if market == 101 else "甲市场")]
        await checks(bot, now + 30_000, 1)
        assert abs(bot.live_reserved(t) - before) < 1e-9, (market, bot.live_reserved(t))
        assert bool(t["live"].get("fills_unread_checked")) == (not before), (market, t["live"])
        fake.positions_rows = good
        await checks(bot, now + 2 * MIN, 1)
        assert not bot.live_reserved(t) and bot.store.get(f"sim:{TID}")["live"].get("fills_unread_checked"), (market, bot.live_reserved(t))


async def whole_step() -> None:
    """Through the step's own sync: no failure noted, the late fill booked."""
    bot, t = await taker()
    ended(bot, t, 0)
    positions(bot, up=30)
    bot.live.api.positions_rows.insert(0, odd())
    for k in range(2):
        at = TNOW + 11 * MIN + k * 61_000
        bot.market.now = at
        await bot.live_sync(at)
    assert t["shares"] == 30.0 and not any("核对持仓失败" in x for x in bot.live_errors), (t["shares"], bot.live_errors)
    assert "，跳过了 1 个市场里读不懂的持仓（/live fills 看是哪一行））" in diag(bot), diag(bot)


# --- an order that cannot be found ------------------------------------------------------------------------------------------------
async def unknown_beside() -> None:
    """Released by the positions as usual beside another market's odd row: filled nothing, or what the account holds more."""
    for held, end in ((0, ("done", "cancelled", 0.0)), (40, ("done", "filled", 40.0))):
        bot, t = await taker()
        ended(bot, t, 0)
        now = TNOW + 15 * MIN
        bot.market.now = now
        u = unknown_maker(bot, t, now)
        positions(bot, up=held)
        bot.live.api.positions_rows.append(odd())
        await bot.live_recheck(MID, u, {}, {}, None, now)
        assert (u["live"]["state"], u["status"], u["shares"]) == end, (held, u["live"]["state"], u["status"], u["shares"], u["live"].get("last_error"))


async def unknown_other_side() -> None:
    """What the account holds on the market's other side is not this order's."""
    bot, t = await taker()
    ended(bot, t, 0)
    now = TNOW + 15 * MIN
    bot.market.now = now
    u = unknown_maker(bot, t, now)
    bot.live.api.positions_rows = [odd(2, 40, 101, "Down", "恒生指数")]
    await bot.live_recheck(MID, u, {}, {}, None, now)
    assert (u["live"]["state"], u["status"], u["shares"]) == ("done", "cancelled", 0.0), (u["live"]["state"], u["status"], u["shares"], u["live"].get("last_error"))


async def unknown_here() -> None:
    """A row of its own market that does not say what it holds: the record waits, reserved, and says why — never "filled nothing"."""
    for row in (odd("YES", 40, 101, "Up", "恒生指数"), odd(None, 40, 101, "Up", "恒生指数"),
                *({**odd(1, 40, 101, "Up", "恒生指数"), "amount": amount} for amount in ("4e19", "", None))):
        bot, t = await taker()
        ended(bot, t, 0)
        now = TNOW + 15 * MIN
        bot.market.now = now
        u = unknown_maker(bot, t, now)
        bot.live.api.positions_rows = [row]
        await bot.live_recheck(MID, u, {}, {}, None, now)
        why = u["live"].get("last_error", "")
        assert u["live"]["state"] == "unknown" and bot.live_reserved(u) > 0, (u["live"]["state"], why)
        assert "持仓列表里这个市场有一行" in why and "/live release" in why and "额度照旧占用" in why, why
        # ...the row readable a minute on: the 40 it bought
        positions(bot, up=40)
        await bot.live_recheck(MID, u, {}, {}, None, now + 61_000)
        assert (u["live"]["state"], u["status"], u["shares"]) == ("done", "filled", 40.0), (u["live"]["state"], u["shares"], u["live"].get("last_error"))


async def unknown_second_read() -> None:
    """The positions read again after another order's fills (1.155.18): an odd row that came with that second read holds it as well."""
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 15 * MIN
    bot.market.now = now
    oid = t["live"]["order_id"]
    u = unknown_maker(bot, t, now)
    fake.fill(oid, 60, price=0.5)  # T, resting, filled 60 its record does not show yet
    positions(bot, up=100)
    good, asked = list(fake.positions_rows), []

    async def lists():
        asked.append(1)
        return good if len(asked) == 1 else [*good, odd("YES", 5, 101, "Down", "恒生指数")]
    fake.positions = lists
    await bot.live_recheck(MID, u, {}, {}, None, now)
    assert len(asked) == 2, asked
    assert u["live"]["state"] == "unknown" and "这个市场有一行分不出是哪一边" in u["live"].get("last_error", ""), (u["live"]["state"], u["live"].get("last_error"))


# --- the reports ------------------------------------------------------------------------------------------------------------------
async def fills_report() -> None:
    bot, t = await taker()
    ended(bot, t, 50)
    positions(bot, up=50)
    bot.live.api.positions_rows += [odd(), odd(None, 3, 556, "No", "再一个"), {**odd(1, 1, 557, "Up", "第三个"), "amount": "abc"},
                                    {"id": "g", "market": {"id": 777, "title": "多出来的"}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(36 * WEI)}]
    text = await bot.live_fills_report(TNOW + 20 * MIN)
    assert "读不懂的持仓 3 行" in text, text
    assert "甲市场 / Yes 7 份：分不出是哪一边（写的是 'YES'）" in text and "再一个 / No 3 份：没写是哪一边" in text, text
    assert "第三个 / Up：份数读不懂（'abc'）" in text, text
    assert "多出来的 / Up：账户 36 份，记录 0 份，差 +36 份" in text and "一致：恒生指数 / Up 50 份" in text, text  # the rest as usual
    assert "账户 2 个持仓" in text and "对不上的 1 个方向" in text, text  # (the odd ones in neither figure)
    # nothing but an odd row: not "nothing held"
    bot, t = await taker()
    ended(bot, t, 0)
    bot.live.api.positions_rows = [odd()]
    text = await bot.live_fills_report(TNOW + 20 * MIN)
    assert "读不懂的持仓 1 行" in text and "没有持仓" not in text, text
    bot.live.api.positions_rows = []
    text = await bot.live_fills_report(TNOW + 20 * MIN)
    assert "没有持仓，也没有在持的记录" in text and "读不懂" not in text, text


async def review_page() -> None:
    bot, t = await taker()
    ended(bot, t, 0)
    bot.live_positions = ([odd(), odd(None, 3, 556, "No", "再一个"), {**odd(1, 1, 557, "Up", "第三个"), "amount": "abc"},
                           {"id": "g", "market": {"id": 777, "title": "多出来的"}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(36 * WEI)}], time.time())
    rows = {r["market_id"]: r for r in bot.journal_payload()["live"]["unrecorded"]}
    assert set(rows) == {"555", "556", "777"}, rows
    assert rows["777"]["name"] == "多出来的 / Up" and rows["777"]["shares"] == 36, rows["777"]
    assert rows["555"]["name"] == "甲市场 / Yes（分不出是哪一边（写的是 'YES'），没法和记录对）" and rows["555"]["shares"] == 7, rows["555"]
    assert rows["556"]["name"] == "再一个 / No（没写是哪一边，没法和记录对）", rows["556"]


def the_row() -> None:
    side, unread, name = L.position_side, L.position_unread, L.position_name
    good = {"market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(5 * WEI)}
    assert side(good) == ("101", 1) and unread(good) == "" and name(good) == "恒生指数 / Up"
    assert side({**good, "outcome": {"indexSet": "2"}}) == ("101", 2) and name({**good, "outcome": {"indexSet": "2"}}) == "恒生指数 / 2"
    for bad in BAD:
        row = {**good, "outcome": {"name": "Up", "indexSet": bad}}
        assert side(row) == ("101", 0) and unread(row).startswith("分不出是哪一边"), (bad, side(row), unread(row))
    for none in ({}, {"indexSet": None}, {"indexSet": ""}, {"indexSet": 0}, None, "Up"):
        assert side({**good, "outcome": none})[1] == 0 and unread({**good, "outcome": none}) == "没写是哪一边", none
    assert side({"marketId": 7, "outcome": {"indexSet": 1}}) == ("7", 1) and side({}) == ("", 0)
    for amount in ("abc", "1.5", "4e19", "9" * 400, [1]):
        assert unread({**good, "amount": amount}).startswith("份数读不懂"), amount
        assert L.LiveBot.position_shares({**good, "amount": amount}) == 0.0, amount
    for amount in ("0", 0):  # emptied: nothing to say, whichever outcome it was
        assert unread({**good, "amount": amount, "outcome": {"indexSet": "YES"}}) == "", amount
    for row in ({}, {**good, "amount": None}, {**good, "amount": ""}, {k: v for k, v in good.items() if k != "amount"}):
        assert unread(row) == L.amount_unread(row) == "没写份数", row  # (Predict states one in every row: without it nothing is known of what is held)


async def the_list() -> None:
    """/live positions: an odd row that names no token either is listed as one that cannot be set against the records."""
    bot, t = await taker()
    ended(bot, t, 40)
    positions(bot, up=40)
    before = bot.positions_text(list(bot.live.api.positions_rows), TNOW)
    for bad in BAD:
        row = {**odd(bad), "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": "Up", "indexSet": bad}}
        text = bot.positions_text([*bot.live.api.positions_rows, row], TNOW)
        assert "记录？（读不出结果代币，无法对照）" in text and len(text.splitlines()) == len(before.splitlines()) + 1, (bad, text)
        assert "持仓 2 个：1 个与记录一致，0 个份数不符，0 个无记录，1 个无法核对\n" in text, text  # (counted among the matches before)
    for amount, why in (("abc", "份数读不懂（'abc'）"), (None, "没写份数")):  # (it was listed as dust: nothing held)
        text = bot.positions_text([*bot.live.api.positions_rows, {**odd(1, 1, 101, "Up", "恒生指数"), "amount": amount}], TNOW)
        assert f"｜记录？（{why}，无法对照）" in text.splitlines()[-1] and "零头" not in text and "：1 个与记录一致，0 个份数不符，0 个无记录，1 个无法核对\n" in text, text
    assert "无法核对" not in before, before


async def run() -> None:
    the_row()
    for part in (late_fill_beside, late_fill_own_row, trim_beside, price_held, said_once, said_once_a_market, money_kept, whole_step,
                 unknown_beside, unknown_other_side, unknown_here, unknown_second_read,
                 fills_report, review_page, the_list):
        try:
            await part()
        except Exception as error:
            raise AssertionError(f"{part.__name__}: {type(error).__name__}: {error}") from error
        print(f"{part.__name__.upper()}_OK")
    print("BAD_POSITION_OK")


if __name__ == "__main__":
    asyncio.run(run())
