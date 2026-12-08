"""1.155.14 — an outside audit of 12-07 (the model trader's real orders), claims C1, C3 and C4: each checked here against its fix
(fakes only, offline — never Predict, a BNB node or Telegram). C2 and C5 are in test_audit5_fills.py (merged_away, merged_final,
prune_unread), beside the checks they change.

- C1: an order of unknown state released by the account's positions (live_recheck → live_unexplained) took the surplus of another
  order of this trader on the same outcome whose own read lagged its fill — booked at the unknown order's limit, then booked again
  by that order's own read: 200 recorded, 100 held, for good. The outcome's working orders are read first (live_late_unread, as the
  late-fill pass reads them); while one may still hold an unread fill the record waits, reserved, and the records are counted again
  after those reads. The outcome's other unknown records do not hold it (each release books in one go: one surplus, booked once).
- C3: an order of unknown state whose outcome was redeemed before its release read the outcome empty and ended "filled nothing" —
  a redeem booked (or out) counts its amount as held (the release books it, as the positions would have shown it); shares the
  records explain stay theirs.
- C4: a withdrawn order (sim_withdraw: "cancelled", nothing filled) whose cancel was not confirmed, read with shares, stayed
  "cancelled": no local pre-settlement, its loss out of the day's loss stop until the order's end was booked or Predict's result
  came. Read with shares, it is a position ("filled", the rest unfilled), as sim_withdraw keeps one.

Run: python tests/test_audit7_c.py
"""
import asyncio
import copy
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L

_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)  # its fakes (FakeApi, make_bot, step, hsi …) without its suites
make_bot, tstep, hsi, TNOW, HSI_SLUG, tworld, WEI, CLOSE, market_json = (T["make_bot"], T["step"], T["hsi"], T["NOW"], T["HSI_SLUG"],
                                                                         T["world"], T["WEI"], T["CLOSE"], T["market_json"])
TID = f"{HSI_SLUG}|up|吃"
MID = f"{HSI_SLUG}|up|挂"


async def taker(fair: float = 0.70, ask: str = "0.50"):
    """A 100-share taker on 恒生 涨 sent at NOW (limit 50¢), open: the bot, its record."""
    card = lambda at: hsi(fair, [("0.45", "300")], [(ask, "400")], at)
    bot = make_bot(SIM_WAYS="taker")
    await bot.live_prepare()
    tworld["markets"] = [card(TNOW)]
    await bot.live_prefetch(TNOW)
    await tstep(bot, TNOW, card(TNOW))
    t = bot.sim_trades()[TID]
    assert t["live"]["state"] == "open" and t["order"] == 100.0, t["live"]
    return bot, t


def positions(bot, up: float = 0.0, down: float = 0.0):
    bot.live.api.positions_rows = [{"id": f"p{j}", "market": {"id": 101, "title": "恒生指数"},
                                    "outcome": {"name": name, "indexSet": j, "onChainId": f"101{j}"}, "amount": str(int(shares * WEI))}
                                   for j, name, shares in ((1, "Up", up), (2, "Down", down)) if shares > 0]


def unknown_maker(bot, t, now: int, tid: str = MID, order_id: str = "", hash_: str = "0xdead"):
    """A maker of this trader on t's outcome (55¢), of unknown state and at its release: missed by five complete lists, unknown ten
    minutes, Predict knowing no order by its hash."""
    st = t["live"]
    u = copy.deepcopy(t)
    u.update(maker=True, label="挂涨", price=0.55, shares=0.0, fills=[], status="resting", filled=None)
    u["live"] = {**copy.deepcopy(st), "state": "unknown", "order_id": order_id, "hash": hash_, "events": [],
                 "unknown_since": now - 10 * 60_000, "unknown_misses": 5, "unexplained_at": 0,
                 "want": {**st["want"], "maker": True, "price": 0.55, "cap": None, "limit": None}}
    bot.sim_save([(tid, u)])
    return bot.sim_trades()[tid]


# --- C1: a release does not take another order's fill its read has not brought yet ------------------------------------------------------
async def unread_beside() -> None:
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 15 * 60_000
    bot.market.now = now
    oid = t["live"]["order_id"]
    u = unknown_maker(bot, t, now)
    fake.fill(oid, 100, done=True, price=0.5)  # T filled 100 on Predict; its record here has not read it yet
    positions(bot, up=100)                     # the account holds those 100
    await bot.live_recheck(MID, u, {}, {}, None, now)  # U's release looks first (the step's records side by side)
    assert u["live"]["state"] == "unknown" and u["shares"] == 0.0, (u["live"]["state"], u["shares"])  # was "filled 100" at 55¢
    assert "成交未定" in u["live"].get("last_error", "") and bot.live_reserved(u) > 0, u["live"].get("last_error")
    await bot.live_track(TID, t, {}, None, now)  # then T's own read: its 100
    assert t["shares"] == 100.0, t["shares"]
    await bot.live_recheck(MID, u, {}, {}, None, now + 61_000)  # U's next look (a minute on): nothing beyond the records
    assert (u["live"]["state"], u["status"], u["shares"]) == ("done", "cancelled", 0.0), (u["live"]["state"], u["status"], u["shares"])
    assert u["shares"] + t["shares"] == 100.0  # was 200 recorded, 100 held


async def unread_by_the_sync() -> None:
    """The same through the step's sync: T's own read lags a step (Predict's order read not caught up), U's release beside it."""
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 15 * 60_000
    oid = t["live"]["order_id"]
    u = unknown_maker(bot, t, now)
    fake.fill(oid, 100, done=True, price=0.5)
    positions(bot, up=100)
    real, lag = fake.order, {"n": 0}

    async def lagging(o, hash_=""):
        if o == oid and lag["n"] == 0:
            lag["n"] += 1
            return None  # (a 404 on a fresh fill)
        return await real(o, hash_)
    fake.order = lagging
    for at in (now, now + 61_000, now + 122_000):
        bot.market.now = at
        active = {k: v for k, v in bot.sim_trades().items() if isinstance(v.get("live"), dict) and v["live"].get("state") in L.PLACING}
        await bot.live_sync_orders(active, at)
    t = next(r for r in bot.sim_trades().values() if r["live"].get("order_id") == oid)
    assert (u["live"]["state"], u["shares"], t["shares"]) == ("done", 0.0, 100.0), (u["live"]["state"], u["shares"], t["shares"])


async def unread_cancel_fills() -> None:
    """T's cancel confirmed, what it filled still read beside the step (fills_pending) while /positions already shows its 60."""
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 15 * 60_000
    bot.market.now = now
    oid = t["live"]["order_id"]
    u = unknown_maker(bot, t, now)
    t["live"].update(state="done", final="cancelled", fills_pending=int(time.time() * 1000))
    t.update(status="cancelled", unfilled=100.0)
    fake.fill(oid, 60, price=0.5)
    row = fake.open.pop(oid)
    row["status"] = "CANCELLED"
    fake.closed[oid] = row
    positions(bot, up=60)
    await bot.live_recheck(MID, u, {}, {}, None, now)
    assert u["live"]["state"] == "unknown" and "撤单已确认" in u["live"].get("last_error", ""), u["live"].get("last_error")  # was "filled 60"
    await bot.live_cancel_fills_read(oid, t["live"].get("hash", ""), None)  # T's own fills read lands
    assert (t["shares"], t["status"]) == (60.0, "filled") and "撤单确认后读到" in t["note"], (t["shares"], t["status"], t["note"])
    await bot.live_recheck(MID, u, {}, {}, None, now + 61_000)
    assert (u["live"]["state"], u["shares"]) == ("done", 0.0) and u["shares"] + t["shares"] == 60.0, (u["live"]["state"], u["shares"])


async def two_unknowns() -> None:
    """Two orders of unknown state on the outcome, released side by side while a resting order there is read (the reads yield):
    neither holds the other, the one surplus booked once — the records counted again after the reads."""
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 15 * 60_000
    bot.market.now = now
    u1 = unknown_maker(bot, t, now, order_id="556")  # (an id: Predict answered the placement — it would hold the outcome)
    st = t["live"]
    st.update(state="unknown", unknown_since=now - 10 * 60_000, unknown_misses=5, unexplained_at=0)
    fake.open.pop(st["order_id"], None)  # T's order gone from Predict's reads too
    o = {**copy.deepcopy(u1), "status": "resting", "price": 0.40,
         "live": {**copy.deepcopy(u1["live"]), "state": "open", "order_id": "557", "hash": "0x557",
                  "want": {**u1["live"]["want"], "price": 0.40}}}
    bot.sim_save([(f"{MID}#2", o)])
    fake.open["557"] = {"id": "557", "status": "OPEN", "amount": str(int(100 * WEI)), "amountFilled": "0", "order": {"hash": "0x557"}}
    positions(bot, up=100)
    rows, real = fake.positions_rows, fake.order

    async def slow_positions():
        await asyncio.sleep(0.01)
        return rows

    async def slow_order(oid, hash_=""):
        await asyncio.sleep(0.01)
        return await real(oid, hash_)
    fake.positions, fake.order = slow_positions, slow_order
    await asyncio.gather(bot.live_recheck(MID, u1, {}, {}, None, now), bot.live_recheck(TID, t, {}, {}, None, now))
    assert u1["live"]["state"] == "done" and st["state"] == "done", (u1["live"]["state"], st["state"], st.get("last_error"))
    assert sorted([u1["shares"], t["shares"]]) == [0.0, 100.0], (u1["shares"], t["shares"])  # one surplus, booked once


# --- C3: a redeem before the release ---------------------------------------------------------------------------------------------------
def resolved(bot):
    bot.live.api.markets["101"] = {**market_json("101", status="RESOLVED"),
                                   "outcomes": [{"name": "Up", "indexSet": 1, "onChainId": "1011", "status": "WON"},
                                                {"name": "Down", "indexSet": 2, "onChainId": "1012", "status": "LOST"}]}


async def redeemed_first() -> None:
    bot, t = await taker()
    now = CLOSE + 70 * 60_000
    bot.market.now = now
    st = t["live"]
    bot.live.api.open.pop(st["order_id"], None)  # the taker filled 100 for real; its record lost track of it (unknown)
    st.update(state="unknown", unknown_since=now - 2 * 60_000, unknown_misses=1, unexplained_at=0)
    positions(bot, up=100)
    resolved(bot)  # 涨 won: the redeem round redeems the outcome's whole balance
    await bot.live_redeem(now)
    assert int(bot.store.get("live:redeemed:101:1")["amount"]) == 100 * WEI and bot.live.chain.redeemed
    positions(bot)  # the redeemed shares are gone from /positions
    st["unknown_misses"] = 5
    await bot.live_recheck(TID, t, {}, {}, None, now + 3 * 60_000)
    assert st["state"] == "done" and t["shares"] == 100.0, (st["state"], t["shares"], st.get("last_error"))  # was 0: "filled nothing"
    assert any("持仓比记录多 100 份" in e["what"] for e in st["events"]), st["events"][-2:]


async def redeemed_theirs() -> None:
    """The 100 redeemed are another record's (settled, booked): the unknown order still ends unfilled."""
    bot, t = await taker()
    now = CLOSE + 70 * 60_000
    bot.market.now = now
    st = t["live"]
    bot.live.api.open.pop(st["order_id"], None)
    st.update(state="unknown", unknown_since=now - 10 * 60_000, unknown_misses=5, unexplained_at=0)
    w = {**copy.deepcopy(t), "status": "settled", "shares": 100.0, "payout": 1.0,
         "live": {**copy.deepcopy(st), "state": "done", "order_id": "555", "hash": "0x555", "events": []}}
    bot.sim_save([(f"{TID}#7", w)])
    positions(bot, up=100)
    resolved(bot)
    await bot.live_redeem(now)
    positions(bot)
    await bot.live_recheck(TID, t, {}, {}, None, now + 60_000)
    assert (st["state"], t["shares"]) == ("done", 0.0), (st["state"], t["shares"], st.get("last_error"))


# --- C4: a fill read before the withdrawal's cancel is confirmed ------------------------------------------------------------------------
async def withdrawn_fill(fail: str) -> None:
    mkt = lambda at: hsi(0.70, [("0.55", "300")], [("0.58", "400")], at)
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare()
    tworld["markets"] = [mkt(TNOW)]
    await bot.live_prefetch(TNOW)
    await tstep(bot, TNOW, mkt(TNOW))
    t = bot.sim_trades()[MID]
    assert t["live"]["state"] == "open" and t["price"] == 0.55, (t["live"]["state"], t["price"])
    fake, oid = bot.live.api, t["live"]["order_id"]
    now = CLOSE - 60_000
    bot.market.now = now
    bot.sim_withdraw(t, "测试：收盘前撤单", now)  # nothing filled yet: "cancelled", the cancel goes out
    bot.sim_save([(MID, t)])
    fake.fill(oid, 40)  # the cancel races a fill: 40 of 100 matched, the order still listed
    if fail == "error":
        async def broken(ids):
            raise m.RemoteError("HTTP 503")
        fake.remove_orders = broken  # the removal fails (network, 429, 5xx)
    else:
        async def noop(ids):
            return {"removed": [], "noop": list(ids)}

        async def none_order(o, h=""):
            return None
        fake.remove_orders, fake.order = noop, none_order  # "noop", and the hash read 404s: the record goes unknown
    active = lambda: {k: v for k, v in bot.sim_trades().items() if isinstance(v.get("live"), dict) and v["live"].get("state") in L.PLACING}
    await bot.live_sync_orders(active(), now)
    if fail != "error":
        async def gone(status="OPEN", **p):
            return []
        fake.orders = gone
        await bot.live_sync_orders(active(), now + 5_000)
    t = next(v for v in bot.sim_trades().values() if v.get("live", {}).get("order_id") == oid)
    assert (t["status"], t["shares"], t["unfilled"]) == ("filled", 40.0, 60.0), (fail, t["status"], t["shares"], t.get("unfilled"))  # was "cancelled"
    assert "撤单确认前读到" in t["note"], t["note"]
    # the market's local result: 涨 lost — the bot's pre-settlement takes the 40 at 55¢ now, not at Predict's word
    bot.sim_result = lambda trade, at: (0.0, "收盘 跌（本地）", {}) if at >= CLOSE else None
    at = CLOSE + 60_000
    bot.market.now = at
    await (await bot.sim_decide(at))
    assert t["status"] == "settled" and abs(bot.live_daily_pnl(bot.sim_trades(), at) + 22.0) < 1e-6, (
        fail, t["status"], bot.live_daily_pnl(bot.sim_trades(), at))  # was 0.00 until the order's end or Predict's result


async def run() -> None:
    await unread_beside()
    await unread_by_the_sync()
    await unread_cancel_fills()
    await two_unknowns()
    await redeemed_first()
    await redeemed_theirs()
    await withdrawn_fill("error")
    await withdrawn_fill("unknown")


asyncio.run(run())
print("AUDIT7_C_OK")
