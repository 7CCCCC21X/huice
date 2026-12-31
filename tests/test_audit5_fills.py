"""1.154.85 — an outside audit (11-28) of live fills, costs and the day's loss stop; what held:

- L05: a taker trimmed by the minute's positions check (the fee Predict takes in shares: fee_shares) that bought more after the trim,
  settled before the next check — paid out on the shares bought: their fee is taken at the settlement now (live_fee_more), and on a
  record settled already as the shares land;
- N02: a taker's first read stating an average stood for every share read after it with none: the new shares cost the order's limit
  now (the known ones keep theirs), and a read with nothing new changes no cost;
- NEW-02: a real taker whose cancel Predict confirmed, its fills still to be read (fills_pending) — moved to tid#n or not — is the side's
  one taker in flight: SIM_TAKER_MAX_SHARES (0: once a side) waits for that read (sim_taker_unread);
- B-03: such a record is not pruned (LiveBot.prunable); 1.155.14 (an outside audit, 12-07: C5): nor once that mark ran out unread,
  while the minute's positions check still looks back (fills_unread_at, LIVE_LATE_FILLS_WINDOW_MS) — what it filled lands on it;
- NEW-01: an order of unknown state is not ended "filled nothing" while the market's other side lacks shares its records hold beyond
  this side's and beyond a fee — a fill of it merged into USDT (live_merged_away): it waits for Predict's record or /live release;
  1.155.14 (C2): a local pre-settlement or a 0-share attempt lapsed no longer turns that look off — Predict's result or a redeem
  does, and the verdict seen before stands (merged_seen);
- X07: a minute missing from the minute data no longer reads as "no touch" / "no flip": a first-touch hour whose own bar reached a
  line is decided by that bar (a check by hand for both lines, or the opening hour); a gap before the deadline is a check by hand;
  a flip hour with a minute missing is not vouched for (no local No).

Run: python tests/test_audit5_fills.py
"""
import asyncio
import dataclasses
import datetime as dt
import pathlib
import sys
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import retired  # (1.155.51: the long-running cards main listed until 1.155.50 are this suite's examples)
retired.november()
import live as L

_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)  # its fakes (FakeApi, make_bot, step, hsi …) without its suites
make_bot, tstep, hsi, TNOW, HSI_SLUG, tworld, WEI = T["make_bot"], T["step"], T["hsi"], T["NOW"], T["HSI_SLUG"], T["world"], T["WEI"]
TID = f"{HSI_SLUG}|up|吃"
pnl = L.LiveBot.live_settled_pnl


def row(shares: float, status: str = "CANCELLED", price=None, order: float = 100.0) -> dict:
    """An order's own record as Predict states it: its count, the shares filled, an average price or none."""
    return {"id": "x", "status": status, "amount": str(int(order * WEI)), "amountFilled": str(int(shares * WEI)),
            **({"averagePrice": str(price)} if price is not None else {})}


async def taker(fair: float = 0.70, ask: str = "0.50", **env):
    """A 100-share taker on 恒生 涨 sent at NOW (limit 50¢; with fair 0.85 and asks at 65¢, 65¢): the bot, its record."""
    card = lambda at: hsi(fair, [("0.45", "300")], [(ask, "400")], at)
    bot = make_bot(SIM_WAYS="taker", **env)
    await bot.live_prepare()
    tworld["markets"] = [card(TNOW)]
    await bot.live_prefetch(TNOW)
    await tstep(bot, TNOW, card(TNOW))
    t = bot.sim_trades()[TID]
    assert t["live"]["state"] == "open" and t["order"] == 100.0, t["live"]
    return bot, t


def holding(bot, t, shares):
    want = t["live"]["want"]
    bot.live.api.positions_rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数"},
                                    "outcome": {"name": want["outcome"], "indexSet": want["index_set"], "onChainId": want["token"]},
                                    "amount": str(int(shares * WEI))}]


async def positions_checks(bot, at):
    for k in (0, 1):  # the same shortfall on two looks a minute apart
        bot.live_late_checked = 0
        await bot.live_late_fills(at + k * 61_000)


async def trimmed_partial():
    """50 of 100 bought at 50¢, the rest withdrawn; the positions trim takes the fee Predict kept in shares: 49 held."""
    bot, t = await taker()
    bot.live_finish(TID, t, row(50, price=0.5), None, TNOW + 5_000)
    bot.sim_save([(TID, t)])
    assert (t["status"], t["shares"], t["live"]["state"]) == ("filled", 50.0, "done"), (t["status"], t["shares"])
    holding(bot, t, 49.0)
    await positions_checks(bot, TNOW + 120_000)
    assert (t["shares"], t["fee_shares"]) == (49.0, 1.0) and abs(t["price"] * 49 - 25.0) < 1e-4, (t["shares"], t.get("fee_shares"), t["price"])
    return bot, t


# --- L05: the fee of shares bought after the trim ------------------------------------------------------------------------------------
async def fee_after_trim() -> None:
    bot, t = await trimmed_partial()
    # 40 more read (the order's own record: 90 bought at 50¢), the market settled before the next positions check
    bot.live_apply(TID, t, row(90, price=0.5), None, TNOW + 300_000)
    assert abs(t["shares"] - 89.0) < 1e-9, t["shares"]  # (the shares bought less the trim's: their fee is still among the 40)
    bot.sim_settle(t, 1.0, "收盘 涨", TNOW + 310_000, "本地预结算")
    assert abs(t["shares"] - 88.2) < 1e-9 and abs(t["fee_shares"] - 1.8) < 1e-9 and "fee_untrimmed" not in t, (t["shares"], t.get("fee_shares"))  # was 89
    assert abs(pnl(t) - 43.2) < 1e-6 and abs(t["price"] * t["shares"] - 45.0) < 1e-6, (pnl(t), t["price"])  # +$44.00 before; the money spent stays $45
    assert any("份数校正之后又成交的 40 份" in e["what"] for e in t["live"]["events"]), t["live"]["events"]
    assert abs(bot.live_daily_pnl(bot.sim_trades(), TNOW + 320_000) - 43.2) < 1e-6
    # ...a loss is the money spent either way
    bot2, t2 = await trimmed_partial()
    bot2.live_apply(TID, t2, row(90, price=0.5), None, TNOW + 300_000)
    bot2.sim_settle(t2, 0.0, "收盘 跌", TNOW + 310_000, "本地预结算")
    assert abs(pnl(t2) + 45.0) < 1e-6 and abs(t2["shares"] - 88.2) < 1e-9, (pnl(t2), t2["shares"])
    # the positions check first (the account: 90 bought, 88.2 held): trimmed there, nothing more taken at the settlement
    bot3, t3 = await trimmed_partial()
    bot3.live_apply(TID, t3, row(90, price=0.5), None, TNOW + 300_000)
    holding(bot3, t3, 88.2)
    await positions_checks(bot3, TNOW + 400_000)
    assert abs(t3["shares"] - 88.2) < 1e-6 and "fee_untrimmed" not in t3, (t3["shares"], t3.get("fee_untrimmed"))
    bot3.sim_settle(t3, 1.0, "收盘 涨", TNOW + 600_000, "本地预结算")
    assert abs(t3["shares"] - 88.2) < 1e-6 and abs(pnl(t3) - 43.2) < 1e-3, (t3["shares"], pnl(t3))
    # settled first, the late shares read after: their fee taken as they land (no trim looks at a settled record)
    bot4, t4 = await trimmed_partial()
    bot4.sim_settle(t4, 1.0, "收盘 涨", TNOW + 200_000, "本地预结算")
    assert t4["shares"] == 49.0 and abs(pnl(t4) - 24.0) < 1e-4
    bot4.live_apply(TID, t4, row(90, price=0.5), None, TNOW + 300_000)
    assert abs(t4["shares"] - 88.2) < 1e-9 and abs(pnl(t4) - 43.2) < 1e-4 and "fee_untrimmed" not in t4, (t4["shares"], pnl(t4))
    # ...but shares booked from the account's holding (an adoption: net of the fee already) are not cut again
    bot5, t5 = await trimmed_partial()
    bot5.sim_settle(t5, 1.0, "收盘 涨", TNOW + 200_000, "本地预结算")
    bot5.live_apply(TID, t5, {**row(70), "held": True}, None, TNOW + 300_000)
    assert abs(t5["shares"] - 69.0) < 1e-9 and t5["fee_shares"] == 1.0, (t5["shares"], t5.get("fee_shares"))
    # an untrimmed taker settles as 1.154.82 had it (the whole fee at once)
    bot6, t6 = await taker()
    bot6.live_finish(TID, t6, row(100, status="FILLED", price=0.5), None, TNOW + 5_000)
    bot6.sim_settle(t6, 1.0, "收盘 涨", TNOW + 30_000, "本地预结算")
    assert (t6["shares"], t6["fee_shares"]) == (98.0, 2.0) and abs(pnl(t6) - 48.0) < 1e-6, (t6["shares"], t6.get("fee_shares"))


# --- N02: the new shares of a read that states no price -------------------------------------------------------------------------------
async def no_price_later() -> None:
    bot, t = await taker(fair=0.85, ask="0.65", LIVE_MAX_DAILY_LOSS_USD="30")
    limit = float(t["live"]["want"]["limit"])
    assert limit == 0.65, t["live"]["want"]
    bot.live_apply(TID, t, row(10, status="OPEN", price=0.20), None, TNOW + 2_000)  # 10 at 20¢, stated
    assert (t["shares"], t["avg"], t["cost_confirmed"]) == (10.0, 0.2, True), (t["shares"], t["avg"], t["cost_confirmed"])
    bot.live_finish(TID, t, row(90), None, TNOW + 60_000)  # the order's last word: 90 filled, no price
    avg = (10 * 0.20 + 80 * limit) / 90  # the 80 new ones at the limit: 60¢ on average
    fee = m.taker_fee(avg, 200)
    assert t["shares"] == 90.0 and abs(t["avg"] - avg) < 1e-9 and abs(t["price"] - (avg + fee)) < 1e-9, (t["shares"], t["avg"], t["price"])  # was 20.4¢
    assert t["cost_confirmed"] is False and any(r["id"] == TID and r["cost_pending"] for r in bot.control_records(bot.sim_trades()))
    # a read with nothing new changes no cost (it is not put back at the limit)
    price = t["price"]
    bot.live_apply(TID, t, row(90), None, TNOW + 70_000)
    assert (t["avg"], t["price"]) == (avg, price), (t["avg"], t["price"])
    # the loss stop sees the money: lost, the average × the 90 bought (the fee taken in shares at the settlement) — $54.00 against the
    # $30 limit, stopped. $18.00 before (10 at 20¢ and 80 more at 65¢ costed 20¢): no stop
    bot.sim_settle(t, 0.0, "收盘 跌", TNOW + 80_000, "本地预结算")
    bot.sim_save([(TID, t)])
    day = bot.live_daily_pnl(bot.sim_trades(), TNOW + 90_000)
    assert abs(day + 54.0) < 1e-6 and t["shares"] < 90.0, (day, t["shares"])
    bot.live_check_kill(bot.sim_trades(), TNOW + 90_000)
    assert "达到 LIVE_MAX_DAILY_LOSS_USD $30" in bot.live_killed(), bot.live_kill_record()
    # a price stated for every share later: that price, confirmed
    bot2, t2 = await taker(fair=0.85, ask="0.65")
    bot2.live_apply(TID, t2, row(10, status="OPEN", price=0.20), None, TNOW + 2_000)
    bot2.live_apply(TID, t2, row(90, status="OPEN"), None, TNOW + 30_000)
    assert abs(t2["avg"] - avg) < 1e-9 and t2["cost_confirmed"] is False
    bot2.live_finish(TID, t2, row(90, price=0.58), None, TNOW + 60_000)
    assert (t2["avg"], t2["cost_confirmed"]) == (0.58, True) and abs(t2["price"] - 0.58 - m.taker_fee(0.58, 200)) < 1e-9, (t2["avg"], t2["price"])
    # the first read with no price: the whole fill at the limit, as before
    bot3, t3 = await taker(fair=0.85, ask="0.65")
    bot3.live_finish(TID, t3, row(40), None, TNOW + 60_000)
    assert (t3["avg"], t3["cost_confirmed"]) == (0.65, False) and abs(t3["price"] - 0.65 - m.taker_fee(0.65, 200)) < 1e-9, (t3["avg"], t3["price"])


# --- NEW-02: one taker at a time, its fills read before the next ----------------------------------------------------------------------
async def taker_unread() -> None:
    for cap in ("0", "300"):
        bot, t = await taker(SIM_TAKER_MAX_SHARES=cap, LIVE_TAKER_RETRY_SECONDS="1")
        mk = hsi(0.70, [("0.45", "300")], [("0.50", "400")], TNOW + 5_000)
        tworld["markets"] = [mk]
        # the taker's wait over: Predict confirmed the cancel, its own record still lags — what it filled is read beside the step
        st = t["live"]
        st.update(state="done", final="cancelled", fills_pending=int(time.time() * 1000))
        t.update(status="cancelled", unfilled=100.0)
        moved = bot.live_rekey(TID, t)  # (as live_fail moves a taker read as filling nothing)
        trades = bot.sim_trades()
        assert moved == f"{TID}#1" and TID not in trades, list(trades)
        room, _ = bot.sim_taker_room(trades, mk, "up", 100.0)
        assert room == 0.0, (cap, room)  # was 100: a second taker on a side SIM_TAKER_MAX_SHARES=0 takes once, or past the 300
        side = next(s for s in bot.sim_taker_gap(mk, trades, TNOW + 5_000)["sides"] if s["side"] == "up")
        assert side["block"] == "上一张吃单 #101 已撤，撤单前的成交还在读，读到再吃" and not side["got"], side
        check = next(r for r in bot.sim_checks(TNOW + 5_000) if r["market"] == mk.market)
        assert "涨：上一张吃单 #101 已撤，撤单前的成交还在读，读到再吃" in check["taker"], check["taker"]
        # read: it filled nothing — no take, the side free again; it filled 90 — the side taken (0: once), or 90 of the 300 used
        st.pop("fills_pending")
        assert bot.sim_taker_room(bot.sim_trades(), mk, "up", 100.0) == (100.0, 0.0), cap
        t.update(shares=90.0, status="filled")
        assert bot.sim_taker_room(bot.sim_trades(), mk, "up", 100.0) == ((0.0, 90.0) if cap == "0" else (100.0, 90.0)), cap  # (0: was 100, at #1)
        if cap == "0":
            side = next(s for s in bot.sim_taker_gap(mk, bot.sim_trades(), TNOW + 5_000)["sides"] if s["side"] == "up")
            assert side["block"] == "这一边已吃过 90 份（每边只吃一次）", side
    # a record of the slot whose fills are pending (a partial fill, not moved): the same
    bot, t = await taker(SIM_TAKER_MAX_SHARES="300")
    mk = hsi(0.70, [("0.45", "300")], [("0.50", "400")], TNOW + 5_000)
    t["live"].update(state="done", final="cancelled", fills_pending=int(time.time() * 1000))
    t.update(status="filled", shares=40.0, unfilled=60.0)
    assert bot.sim_taker_room(bot.sim_trades(), mk, "up", 100.0) == (0.0, 40.0)  # was (100, 40): 300 − 40 left, the 60 unread aside
    t["live"]["fills_pending"] = int(time.time() * 1000) - m.FILLS_PENDING_MAX_MS - 1
    # (1.155.18, P2-09: its reads over, held still till it is closed and the positions check has looked — twice FILLS_PENDING_MAX_MS at most)
    assert bot.sim_taker_room(bot.sim_trades(), mk, "up", 100.0) == (0.0, 40.0)
    t["live"]["fills_pending"] = int(time.time() * 1000) - 2 * m.FILLS_PENDING_MAX_MS - 1  # (a read that keeps failing holds nothing for good)
    assert bot.sim_taker_room(bot.sim_trades(), mk, "up", 100.0) == (100.0, 40.0)


# --- B-03: an attempt whose fills are still to be read is kept --------------------------------------------------------------------------
async def prune_unread() -> None:
    bot, t = await taker()
    st = t["live"]
    st.update(state="done", final="cancelled", fills_pending=int(time.time() * 1000))
    t.update(status="cancelled", unfilled=100.0, opened=TNOW - 10_000)
    bot.live_rekey(TID, t)
    bot.live_open_ids, bot.live_open_ids_at = set(), TNOW + 3_600_000  # a whole open list read after it ended, without it
    assert bot.prunable(t) is False  # was True
    st.pop("fills_pending")
    assert bot.prunable(t) is True
    st["fills_pending"] = int(time.time() * 1000)
    # twenty newer attempts of the slot that filled nothing: the one still to be read stays
    newer = []
    for n in range(2, 23):
        cap = round(0.50 - n * 0.005, 3)  # (re-takes at lower limits: the position's price names #1 below)
        rec = {**t, "opened": TNOW + n * 1_000, "live": {**st, "order_id": f"9{n}", "hash": f"0x9{n}", "fills_pending": None, "events": [],
                                                         "want": {**st["want"], "limit": cap, "cap": cap}}}
        newer.append((f"{TID}#{n}", rec))
    bot.sim_save(newer)
    gone = bot.sim_prune()
    trades = bot.sim_trades()
    assert f"{TID}#1" in trades and gone == 1 and f"{TID}#2" not in trades, (gone, sorted(trades))
    # 1.155.14 (an outside audit, 12-07: C5): its mark run out unread (FILLS_PENDING_MAX_MS: live_fills_reread) — still kept while the
    # minute's positions check looks back (LIVE_LATE_FILLS_WINDOW_MS), so what it filled lands on it, not on a sibling as a guess
    st["fills_pending"] = int(time.time() * 1000) - m.FILLS_PENDING_MAX_MS - 1
    at = TNOW + 11 * 60_000
    bot.market.now = at
    bot.live_fills_tried[str(st["order_id"])] = at  # (1.155.18, P2-09: this process asked for its fills once already — closed, not read again)
    bot.live_fills_reread(at)
    assert "fills_pending" not in st and st["fills_unread"] and st["fills_unread_at"] == at, st
    assert bot.prunable(t) is False  # was True: pruned with the attempts past the newest twenty
    assert bot.sim_prune() == 0 and f"{TID}#1" in bot.sim_trades()
    bot.market.now = at + bot.LIVE_LATE_FILLS_WINDOW_MS
    assert bot.prunable(t) is True  # (no longer looked at by that check: pruned as before)
    bot.market.now = at
    holding(bot, t, 100.0)  # the account holds the 100 it filled, at its 50¢ limit
    bot.live.api.positions_rows[0]["averagePrice"] = "0.5"
    await positions_checks(bot, at + 30 * 60_000)
    got = {tid: r["shares"] for tid, r in bot.sim_trades().items() if float(r.get("shares") or 0) > 0}
    assert got == {f"{TID}#1": 100.0} and t["status"] == "filled", (got, t["status"])


# --- NEW-01: a fill merged away is no "filled nothing" -----------------------------------------------------------------------------
def unknown_bot_records(bot, t):
    """t: the unknown 涨 order (nothing booked); a 跌 position of 100 recorded on the same market."""
    st = t["live"]
    st.update(state="unknown", unknown_since=TNOW, unknown_misses=5)
    down = {**t, "side": "down", "label": "吃跌", "status": "filled", "shares": 100.0, "order": 100.0, "price": 0.47,
            "live": {**st, "state": "done", "order_id": "777", "hash": "0x777", "events": [],
                     "want": {**st["want"], "index_set": 2, "outcome": "Down", "token": "1012", "side": "down"}}}
    bot.sim_save([(f"{HSI_SLUG}|down|吃", down)])
    return down


def positions(bot, up: float, down: float):
    bot.live.api.positions_rows = [{"id": f"p{j}", "market": {"id": 101, "title": "恒生指数"},
                                    "outcome": {"name": name, "indexSet": j, "onChainId": f"101{j}"}, "amount": str(int(shares * WEI))}
                                   for j, name, shares in ((1, "Up", up), (2, "Down", down)) if shares > 0]


async def merged_away() -> None:
    bot, t = await taker()
    down = unknown_bot_records(bot, t)
    # the unknown 涨 order filled 100; Predict merged them with the 100 跌 into USDT: the account holds neither
    positions(bot, 0, 0)
    assert await bot.live_unexplained(t) is None and "合并" in bot.live_positions_busy, bot.live_positions_busy  # was 0.0: ended unfilled
    # ...through the record's own look: kept unknown, reserved, the reason said
    bot.live_misses.clear()
    st = t["live"]
    st["unexplained_at"] = 0
    bot.live.api.order = lambda oid, hash_="": asyncio.sleep(0, None)
    await bot.live_recheck(TID, t, {}, {}, None, TNOW + 600_000)
    assert st["state"] == "unknown" and "另一边的持仓比记录少 100 份" in st.get("last_error", ""), (st["state"], st.get("last_error"))
    assert bot.live_reserved(t) > 0
    # what is no merge of it: the other side short by a fee only, or nothing short; both sides short alike (a recorded pair merged)
    for up, dn, explained in ((0, 98.5, 0.0), (0, 100, 0.0)):
        positions(bot, up, dn)
        assert await bot.live_unexplained(t) == explained, (up, dn, bot.live_positions_busy)
    rec_up = {**t, "status": "filled", "shares": 60.0, "live": {**t["live"], "state": "done", "order_id": "778", "hash": "0x778", "events": []}}
    bot.sim_save([(f"{TID}#5", rec_up)])
    positions(bot, 0, 40)  # 60 涨 recorded and 60 跌 merged with them: both short by 60
    assert await bot.live_unexplained(t) == 0.0, bot.live_positions_busy
    # 1.155.14 (an outside audit, 12-07: C2): a record of the market settled by the bot's own pre-settlement (its close data:
    # nothing redeemed, Predict's result not in) no longer turns the look off — the 跌 side lacks 40 beyond the pair: held
    positions(bot, 0, 0)
    down["status"], down["payout"] = "settled", 1.0
    bot.sim_save([(f"{HSI_SLUG}|down|吃", down)])
    assert await bot.live_unexplained(t) is None and "另一边的持仓比记录少 40 份" in bot.live_positions_busy, bot.live_positions_busy  # was 0.0
    # ...nor a 0-share attempt that lapsed at its expiry
    down["status"] = "filled"
    bot.sim_save([(f"{HSI_SLUG}|down|吃", down), (f"{HSI_SLUG}|down|吃#3", {**down, "status": "expired", "shares": 0.0,
                                                                         "live": {**down["live"], "order_id": "779", "hash": "0x779"}})])
    assert await bot.live_unexplained(t) is None and "少 40 份" in bot.live_positions_busy, bot.live_positions_busy  # was 0.0
    # a surplus here is booked as before
    bot.sim_save([(f"{TID}#5", {**rec_up, "shares": 0.0, "status": "cancelled"})])
    positions(bot, 30, 100)
    assert await bot.live_unexplained(t) == 30.0


async def merged_final() -> None:
    """1.155.14 (an outside audit, 12-07: C2): the look is off only once a redeem may have emptied both sides — a redeem of the market
    booked or out (1.155.18, P2-07 b: no longer Predict's result named alone) — and the verdict seen before stands."""
    bot, t = await taker()
    down = unknown_bot_records(bot, t)
    st = t["live"]
    # before the result, nothing merged: 0, no verdict kept
    positions(bot, 0, 100)
    assert await bot.live_unexplained(t) == 0.0 and "merged_seen" not in st, bot.live_positions_busy
    # Predict's result and a redeem of 跌 (the account empty on both sides), nothing seen before: the positions decide, as before
    down.update(status="settled", payout=1.0, final={"up": 0.0, "name": "Down"})
    bot.sim_save([(f"{HSI_SLUG}|down|吃", down)])
    bot.store.put("live:redeemed:101:2", {"at": TNOW, "tx": "0x1", "amount": str(int(100 * WEI))})
    positions(bot, 0, 0)
    assert await bot.live_unexplained(t) == 0.0, bot.live_positions_busy
    # a merge seen before the result stands after it...
    down.update(status="filled")
    down.pop("final")
    bot.sim_save([(f"{HSI_SLUG}|down|吃", down)])
    bot.store.delete_keys(["live:redeemed:101:2"])
    assert await bot.live_unexplained(t) is None and st["merged_seen"] == 100.0, bot.live_positions_busy
    down.update(status="settled", payout=1.0, final={"up": 0.0, "name": "Down"})
    bot.sim_save([(f"{HSI_SLUG}|down|吃", down)])
    assert await bot.live_unexplained(t) is None and "这个市场另一边的持仓比记录少 100 份" in bot.live_positions_busy, bot.live_positions_busy
    st.pop("merged_seen")
    # 1.155.18 (the sixth outside audit, P2-07 b): Predict's result alone empties nothing — the look stays on (a redeem ends it, below);
    # it was "the positions decide": a 5- or 15-minute market's result in before the release's first look, a merged fill booked 0
    assert await bot.live_unexplained(t) is None and st["merged_seen"] == 100.0 and "少 100 份" in bot.live_positions_busy, bot.live_positions_busy
    # a redeem booked or out with no result in the records: the same — the verdict seen before stands; none seen, the positions decide
    down.update(status="filled")
    down.pop("final")
    bot.sim_save([(f"{HSI_SLUG}|down|吃", down)])
    assert await bot.live_unexplained(t) is None and st["merged_seen"] == 100.0, bot.live_positions_busy  # (the look on: seen again)
    for key in ("live:redeemed:101:2", L.LiveBot.REDEEM_SENT + "101:2"):
        bot.store.put(key, {"at": TNOW, "tx": "0x1", "amount": str(int(100 * WEI))})
        assert await bot.live_unexplained(t) is None and "少 100 份" in bot.live_positions_busy, (key, bot.live_positions_busy)
        st.pop("merged_seen")
        assert await bot.live_unexplained(t) == 0.0, (key, bot.live_positions_busy)
        bot.store.delete_keys([key])
        assert await bot.live_unexplained(t) is None and st["merged_seen"] == 100.0, key  # (no redeem: the look is on again)
    # a loser's mark is no redeem (nothing was emptied): the look stays on, its verdict follows the positions
    bot.store.put("live:redeemed:101:1", {"at": TNOW, "lost": True})
    positions(bot, 0, 100)
    assert await bot.live_unexplained(t) == 0.0 and "merged_seen" not in st, bot.live_positions_busy


# --- X07: a minute missing from the data -------------------------------------------------------------------------------------------
H = m.HOUR_MS


def touch_world(spec, now, hours, minutes, gaps):
    """Binance klines: hourly bars (hi, lo) by open, 1-minute bars (hi, lo) by open; ``gaps``: minutes the answer leaves out."""
    async def get(path, **p):
        if path == "ticker/price":
            return {"symbol": spec.symbol, "price": "100"}
        step = H if p["interval"] == "1h" else 60_000
        if p["interval"] == "1h" and p.get("limit") == 722:
            return [[now - (722 - i) * H, "0", "0", "0", str(100 * (1.01 if i % 2 else 1)), "0", now - (721 - i) * H - 1] for i in range(722)]
        out = []
        t0 = p["startTime"] - p["startTime"] % step
        for t in range(t0, min(p["endTime"], now) + 1, step):
            if step == 60_000 and t in gaps:
                continue
            hi, lo = (hours if step == H else minutes).get(t, (130.0, 100.0))
            if t + step - 1 >= now:
                break
            out.append([t, "0", str(hi), str(lo), "110", "0", t + step - 1])
            if len(out) >= int(p.get("limit") or 1000):
                break
        return out
    return get


async def touch_gaps() -> None:
    spec0 = next(s for s in m.TOUCH_MARKETS if s.key == "SOL")  # 60 / 140 first
    now = int(dt.datetime(2026, 11, 28, 4, tzinfo=dt.timezone.utc).timestamp() * 1000)  # (on the hour)
    start = now - 5 * H
    spec = dataclasses.replace(spec0, slug="gap-test", deadline_ms=now + 30 * 24 * H)
    # $140 reached in minute 17 of the third hour — that minute missing from the answer; $60 an hour later (present)
    h2, h3 = start + 2 * H, start + 3 * H
    hours = {h2: (141.0, 100.0), h3: (130.0, 59.0)}
    minutes = {h2 + 17 * 60_000: (141.0, 100.0), h3 + 5 * 60_000: (130.0, 59.0)}
    t = m.TouchMarket(m.Store(":memory:"), spec)
    t.get = touch_world(spec, now, hours, minutes, {h2 + 17 * 60_000})
    t.start_ms = start
    await t.scan(now)
    h = t.history
    assert h["kind"] == "high" and h["time"] == h2 and h["gap"] == 1, h  # was "low" at h3: −$47 for a YES bought at 47¢ that made +$53
    assert "按 1 小时 K 判断" in t.status() and t.advice_problem(now) == "", t.status()
    fake = types.SimpleNamespace(touches={"SOL": t}, SIM_SETTLE_MS=m.Bot.SIM_SETTLE_MS)
    res = m.Bot.sim_result(fake, {"kind": "touch", "key": "SOL", "settle": {"deadline": spec.deadline_ms}}, now)
    assert res is not None and res[0] == 1.0, res
    # the same with the minute there: found in it, as before
    t2 = m.TouchMarket(m.Store(":memory:"), spec)
    t2.get = touch_world(spec, now, hours, minutes, set())
    t2.start_ms = start
    await t2.scan(now)
    assert t2.history["kind"] == "high" and t2.history["time"] == h2 + 17 * 60_000 and "gap" not in t2.history, t2.history
    # the hour reaching both lines, or the window's opening hour (its bar holds minutes before the start): a check by hand
    t3 = m.TouchMarket(m.Store(":memory:"), spec)
    t3.get = touch_world(spec, now, {h2: (141.0, 59.0)}, {}, {h2 + 17 * 60_000})
    t3.start_ms = start
    await t3.scan(now)
    assert t3.history["kind"] == "ambiguous" and t3.history["gap"] == 1 and "缺 1 根" in t3.status() and "需人工核对" in t3.advice_problem(now), t3.history
    t4 = m.TouchMarket(m.Store(":memory:"), spec)
    t4.get = touch_world(spec, now, {start - H: (141.0, 100.0)}, {}, {start - 20 * 60_000})  # (a minute after the start missing)
    t4.start_ms = start - 30 * 60_000
    await t4.scan(now)
    assert t4.history["kind"] == "ambiguous", t4.history
    # the hour reached a line before the window's start (its minutes after the start all there): clear, as before
    t5 = m.TouchMarket(m.Store(":memory:"), spec)
    t5.get = touch_world(spec, now, {start - H: (141.0, 100.0)}, {start - H + 5 * 60_000: (141.0, 100.0)}, set())
    t5.start_ms = start - 30 * 60_000
    await t5.scan(now)
    assert t5.history["kind"] == "clear", t5.history
    # past the deadline, a minute missing before the deadline's own: not "neither line" (50/50) — a check by hand
    tail_hour = now - 3 * H
    tspec = dataclasses.replace(spec0, slug="tail-gap", deadline_ms=tail_hour + 59 * 60_000)
    t6 = m.TouchMarket(m.Store(":memory:"), tspec)
    t6.get = touch_world(tspec, now, {}, {}, {tail_hour + 30 * 60_000})
    t6.start_ms = tspec.deadline_ms - 6 * H
    await t6.scan(tspec.deadline_ms + 120_000)
    assert not t6.verified_clear() and t6.history["kind"] == "ambiguous" and t6.history["time"] == tail_hour + 30 * 60_000, t6.history  # was verified clear
    assert "无法确认截止前有没有碰到线" in t6.status(), t6.status()
    fake = types.SimpleNamespace(touches={"SOL": t6}, SIM_SETTLE_MS=m.Bot.SIM_SETTLE_MS)
    assert m.Bot.sim_result(fake, {"kind": "touch", "key": "SOL", "settle": {"deadline": tspec.deadline_ms}}, now + 10 * H) is None
    t7 = m.TouchMarket(m.Store(":memory:"), tspec)
    t7.get = touch_world(tspec, now, {}, {}, set())
    t7.start_ms = tspec.deadline_ms - 6 * H
    await t7.scan(tspec.deadline_ms + 120_000)
    assert t7.verified_clear(), t7.history


class FlipWorld:
    """Hyperliquid's candles: HYPE far under SOL but in one hour, where it closes above SOL in one minute only."""
    def __init__(self, now, flip_minute, gaps):
        self.now, self.flip, self.gaps = now, flip_minute, gaps

    async def info(self, payload):
        if payload["type"] == "allMids":
            return {"HYPE": "45", "SOL": "180"}
        req = payload["req"]
        step = H if req["interval"] == "1h" else 60_000
        rows = []
        for t in range(-(-req["startTime"] // step) * step, min(req["endTime"], self.now) + 1, step):
            if step == 60_000 and (req["coin"], t) in self.gaps:
                continue
            if req["coin"] == "HYPE":
                c = 181.0 if step == 60_000 and t == self.flip else 45.0
                h = 181.0 if step == H and t <= self.flip < t + H else c
            else:
                c = h = 180.0
            rows.append({"t": t, "T": t + step - 1, "s": req["coin"], "i": req["interval"], "o": str(c), "h": str(h), "l": str(c if req["coin"] == "HYPE" else 179.0), "c": str(c)})
        return rows


async def flip_gaps() -> None:
    (spec0,) = m.FLIP_MARKETS
    start = 1_795_000_000_000 - 1_795_000_000_000 % H
    spec = dataclasses.replace(spec0, slug="flip-gap", start_ms=start, end_ms=start + 3 * H - 60_000, from_creation=False)
    flip = start + H + 17 * 60_000
    now = spec.end_ms + 2 * H
    for gaps, kind in (({("SOL", flip)}, None), (set(), "flip")):
        fm = m.FlipMarket(m.Store(":memory:"), spec)
        world = FlipWorld(now, flip, gaps)
        fm.info = world.info
        fm.times.update(price=-1e9, vol=1e18, scan=-1e9)
        await fm.refresh(now)
        hist = fm.history
        if kind == "flip":
            assert hist["kind"] == "flip" and hist["time"] == flip, hist
            continue
        # SOL's minute of the flip missing: the hour is not vouched for — no "窗口内没有反超", no No settled here
        assert hist.get("kind") != "clear" or int(hist.get("through") or 0) <= start + H, hist  # was clear through the window's end
        assert "缺 1 根" in fm.error, fm.error
        fake = types.SimpleNamespace(flips={spec.key: fm}, SIM_SETTLE_MS=m.Bot.SIM_SETTLE_MS)
        assert m.Bot.sim_result(fake, {"kind": "flip", "key": spec.key, "settle": {"end": spec.end_ms}}, now + 2 * H) is None
        assert isinstance(fm.odds(now), str), fm.odds(now)  # the card: 等待核验, not a 0
    # the running hour's minutes are not held to it (the scan keeps no mark for an hour not over)
    fm = m.FlipMarket(m.Store(":memory:"), spec)
    mid = start + H + 40 * 60_000
    fm.info = FlipWorld(mid, flip + 10 * H, {("SOL", start + H + 20 * 60_000)}).info
    fm.times.update(price=-1e9, vol=1e18, scan=-1e9)
    await fm.refresh(mid)
    assert fm.history.get("kind") == "clear" and fm.history["through"] == start + H and "缺" not in fm.error, (fm.history, fm.error)


async def one_market_asked_for() -> None:
    """1.155.58: the look at an order that cannot be found asks the pre-open mode for its fills of that market alone (filled_in) — every
    record's fills were added up for each such order, 0.26 s of the event loop apiece with 57,000 records, and the review page waited —
    and decides as it did when it asked for them all: a mode that has no filled_in (a stand-in) gives the whole's entries of the market."""
    asked: list = []
    every: dict = {}
    whole = lambda days=30: asked.append(("all", days)) or dict(every)
    one = lambda markets, days=3: asked.append((*markets, days)) or {k: v for k, v in every.items() if k[0] in markets}
    said = []
    for own in ({"filled_in": one}, {}):
        bot, t = await taker()
        t["live"].update(state="unknown", unknown_since=TNOW, unknown_misses=5)
        every.clear()
        every.update({("101", 2): 60.0, ("555", 2): 900.0, ("1012", 1): 40.0})
        bot.preopen = types.SimpleNamespace(filled_by_outcome=whole, unverified_outcomes=lambda days=3: set(), **own)
        asked.clear()
        # nothing on the account: the mode's 60 跌 shares are gone — merged with 60 涨 of this order (the other markets' fills: not its business)
        positions(bot, 0, 0)
        first = (await bot.live_unexplained(t), t["live"].get("merged_seen"), bot.live_positions_busy)
        assert first[:2] == (None, 60.0) and "少 60 份" in first[2], first
        # they are all there: this order filled nothing
        positions(bot, 0, 60)
        second = (await bot.live_unexplained(t), t["live"].get("merged_seen"), bot.live_positions_busy)
        assert second == (0.0, None, ""), second
        # 30 涨 beyond the records: 20 of them are the mode's own fills there, 10 this order's — with fills of it on the other side
        # as well nobody can tell (Predict merges the two sides)
        every[("101", 1)] = 20.0
        positions(bot, 30, 60)
        third = (await bot.live_unexplained(t), bot.live_positions_busy)
        assert third[0] is None and "开盘前预挂在这一边成交了 20 份" in third[1], third
        del every[("101", 2)]
        positions(bot, 30, 0)
        bot.preopen_fills_why = "database is locked"  # the mode's file did not read once, while it was off: over, the mode is there
        fourth = (await bot.live_unexplained(t), bot.live_positions_busy)
        assert fourth == (10.0, ""), fourth
        said.append((first, second, third, fourth))
        assert asked and all(a == (("101", 30) if own else ("all", 30)) for a in asked), asked
        assert bot.side_filled({"101"}) == {("101", 1): 20.0} and bot.side_filled() == every and bot.side_filled({"777"}) == bot.side_filled(set()) == {}
        # the rule taker's fills count with them: this market's, not another's
        taken = lambda mid, n: {"mode": "on", "start_ms": TNOW, "market_id": mid, "index_set": 1, "orders": [{"state": "final", "filled": n, "limit": 0.5}]}
        bot.rules = types.SimpleNamespace(recs={"a": taken("101", 4.0), "b": taken("555", 7.0)})
        here, both = bot.side_filled({"101"}), bot.side_filled()
        assert list(here) == [("101", 1)] and here[("101", 1)] == both[("101", 1)] > 23 and both[("555", 1)] > 6.5, (here, both)
        bot.rules = None
    assert said[0] == said[1], said


async def run() -> None:
    await one_market_asked_for()
    await fee_after_trim()
    await no_price_later()
    await taker_unread()
    await prune_unread()
    await merged_away()
    await merged_final()
    await touch_gaps()
    await flip_gaps()


asyncio.run(run())
print("AUDIT5_FILLS_OK")
