"""1.155.18 — the sixth outside audit (12-09), the model trader's real orders (live.py): P1-02 another unknown order on the outcome
that its own read can still bring a fill to holds an unknown order's release (no double booking); P1-03 fills read during a
release after the positions were read: the positions read again (no fill lost); P2-02 a start's hold kept till the downtime's
confirmed cancels have their fills read, and each sync pass's own unread set; P2-09 a cancel's run-out fill mark held till the
positions check has looked (and read once by a process that never read it); P3-03 a record moved while looked at leaves the
start's list under its new key too. Fakes only, offline (test_trading's).

Run: python tests/test_audit8_live.py
"""
import asyncio
import copy
import os
import pathlib
import sys
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L

_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)  # its fakes (FakeApi, make_bot, step, hsi …) without its suites
make_bot, tstep, hsi, TNOW, HSI_SLUG, tworld, WEI = T["make_bot"], T["step"], T["hsi"], T["NOW"], T["HSI_SLUG"], T["world"], T["WEI"]
TID = f"{HSI_SLUG}|up|吃"
MID = f"{HSI_SLUG}|up|挂"
MIN = 60_000


async def taker(**env):
    """A 100-share taker on 恒生 涨 sent at TNOW (limit 50¢), open: the bot, its record (as test_audit7_c's)."""
    card = lambda at: hsi(0.70, [("0.45", "300")], [("0.50", "400")], at)
    bot = make_bot(SIM_WAYS="taker", **env)
    await bot.live_prepare()
    tworld["markets"] = [card(TNOW)]
    await bot.live_prefetch(TNOW)
    await tstep(bot, TNOW, card(TNOW))
    t = bot.sim_trades()[TID]
    assert t["live"]["state"] == "open" and t["order"] == 100.0, t["live"]
    return bot, t


def positions(bot, up: float = 0.0):
    bot.live.api.positions_rows = ([{"id": "p1", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": "Up", "indexSet": 1, "onChainId": "1011"},
                                     "amount": str(int(up * WEI))}] if up > 0 else [])


def unknown_maker(bot, t, now: int, tid: str = MID, order_id: str = "", hash_: str = "0xdead"):
    """A maker of this trader on t's outcome (55¢), of unknown state and at its release (five complete lists without it, unknown ten
    minutes); with no id, Predict knowing no order by its hash."""
    u = copy.deepcopy(t)
    u.update(maker=True, label="挂涨", price=0.55, shares=0.0, fills=[], status="resting", filled=None)
    u["live"] = {**copy.deepcopy(t["live"]), "state": "unknown", "order_id": order_id, "hash": hash_, "events": [],
                 "unknown_since": now - 10 * MIN, "unknown_misses": 5, "unexplained_at": 0,
                 "want": {**t["live"]["want"], "maker": True, "price": 0.55, "cap": None, "limit": None, "expires": now // 1000 + 3600}}
    bot.sim_save([(tid, u)])
    return bot.sim_trades()[tid]


# --- P1-02 -------------------------------------------------------------------------------------------------------------------------
async def an_unknown_still_readable_holds_the_release() -> None:
    """The taker of unknown state (its answer lost) filled 100; Predict's read of it is slow this round. Beside it, a maker of unknown
    state Predict knows nothing of is released by the account's positions: 1.155.14 passed every other unknown record by, the maker
    booked the 100 at its 55¢ — and the taker's read booked them again: 200 recorded, 100 held."""
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 15 * MIN
    bot.market.now = now
    oid = t["live"]["order_id"]
    t["live"].update(state="unknown", unknown_since=now - 10 * MIN, unknown_misses=5, unexplained_at=0)
    u = unknown_maker(bot, t, now)
    fake.fill(oid, 100, done=True, price=0.5)
    positions(bot, up=100)
    real = fake.order

    async def slow(o, hash_=""):
        if o == oid:
            await asyncio.sleep(0.05)
        return await real(o, hash_)
    fake.order = slow
    await asyncio.gather(bot.live_recheck(MID, u, {}, {}, None, now), bot.live_recheck(TID, t, {}, {}, None, now))
    assert t["shares"] == 100.0 and t["live"]["state"] == "done", (t["shares"], t["live"]["state"])
    assert u["live"]["state"] == "unknown" and u["shares"] == 0.0 and "成交未定" in u["live"].get("last_error", ""), (u["live"]["state"], u["shares"], u["live"].get("last_error"))
    await bot.live_recheck(MID, u, {}, {}, None, now + 61_000)  # its next look: nothing beyond the records
    assert (u["live"]["state"], u["shares"]) == ("done", 0.0) and u["shares"] + t["shares"] == 100.0, (u["live"]["state"], u["shares"])
    # an unknown with an id whose own read Predict answers "no such order" (read_none) holds no release: two such do not wait for ever
    assert t["live"].get("read_none") is None, "found: no mark"
    print("P1_02_READABLE_UNKNOWN_HOLDS_OK")


# --- P1-03 -------------------------------------------------------------------------------------------------------------------------
async def a_fill_read_after_the_positions() -> None:
    """The maker of unknown state (no id, Predict knowing no order by its hash) filled 50, the account holding them; a resting order on
    the same outcome fills 50 while the release reads it (after the positions were read). 50 held then, less the 50 the read found,
    said "filled nothing" — the maker's 50 lost for good (no id: nothing reads it again). The positions are read again now."""
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 15 * MIN
    bot.market.now = now
    t["live"].update(state="done", final="cancelled")
    t.update(status="cancelled", shares=0.0, unfilled=100.0)
    fake.open.pop(t["live"]["order_id"], None)
    u = unknown_maker(bot, t, now)
    o = copy.deepcopy(u)
    o.update(status="resting", price=0.40, maker=True)
    o["live"] = {**copy.deepcopy(u["live"]), "state": "open", "order_id": "557", "hash": "0x557", "events": [],
                 "want": {**u["live"]["want"], "price": 0.40}}
    bot.sim_save([(f"{MID}#2", o)])
    o = bot.sim_trades()[f"{MID}#2"]
    fake.open["557"] = {"id": "557", "status": "OPEN", "amount": str(int(100 * WEI)), "amountFilled": str(int(50 * WEI)), "order": {"hash": "0x557"}}
    reads = {"n": 0}

    async def moving_positions():
        reads["n"] += 1
        up = 50 if reads["n"] == 1 else 100  # (the first read before the resting order's 50 matched; the next after)
        return [{"id": "p1", "market": {"id": 101}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(int(up * WEI))}]
    fake.positions = moving_positions
    await bot.live_recheck(MID, u, {}, {}, None, now)
    assert o["shares"] == 50.0, o["shares"]
    assert reads["n"] == 2, ("the positions read again after the fills the reads found", reads)
    assert u["live"]["state"] == "done" and u["shares"] == 50.0, (u["live"]["state"], u["shares"], u["live"].get("last_error"))
    assert u["shares"] + o["shares"] == 100.0
    # ...and one more change while that read was out: decided on the next look, reserved till then
    bot2, t2 = await taker()
    fake2 = bot2.live.api
    bot2.market.now = now
    t2["live"].update(state="done", final="cancelled")
    t2.update(status="cancelled", shares=0.0, unfilled=100.0)
    fake2.open.pop(t2["live"]["order_id"], None)
    u2 = unknown_maker(bot2, t2, now)
    o2 = copy.deepcopy(u2)
    o2.update(status="resting", price=0.40, maker=True)
    o2["live"] = {**copy.deepcopy(u2["live"]), "state": "open", "order_id": "557", "hash": "0x557", "events": [], "want": {**u2["live"]["want"], "price": 0.40}}
    bot2.sim_save([(f"{MID}#2", o2)])
    o2 = bot2.sim_trades()[f"{MID}#2"]
    fake2.open["557"] = {"id": "557", "status": "OPEN", "amount": str(int(100 * WEI)), "amountFilled": str(int(50 * WEI)), "order": {"hash": "0x557"}}
    second = {"n": 0}

    async def busy_positions():
        second["n"] += 1
        if second["n"] == 2:
            o2["shares"] = 60.0  # (another fill booked while the second read was out)
        return [{"id": "p1", "market": {"id": 101}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(int(100 * WEI))}]
    fake2.positions = busy_positions
    await bot2.live_recheck(MID, u2, {}, {}, None, now)
    assert u2["live"]["state"] == "unknown" and "持仓还在变" in u2["live"].get("last_error", ""), (u2["live"]["state"], u2["live"].get("last_error"))
    print("P1_03_FILL_READ_AFTER_THE_POSITIONS_OK")


# --- P2-07 c ----------------------------------------------------------------------------------------------------------------------
async def a_lost_outcomes_mark_counts() -> None:
    """The maker of unknown state filled 100 on 涨, which lost; the redeem pass marked the outcome lost with what it held then (100),
    and Predict no longer lists the worthless shares. Read as "the account holds none", its fill was booked 0 — its cost out of the
    P&L and the day's loss stop. The mark's amount is held, as a redeem's is."""
    bot, t = await taker()
    now = TNOW + 15 * MIN
    bot.market.now = now
    t["live"].update(state="done", final="cancelled")
    t.update(status="cancelled", shares=0.0, unfilled=100.0)
    bot.live.api.open.pop(t["live"]["order_id"], None)
    u = unknown_maker(bot, t, now)
    positions(bot, up=0)
    bot.store.put("live:redeemed:101:1", {"at": now, "lost": True, "amount": str(int(100 * WEI)), "title": "恒生指数", "status": "RESOLVED"})
    assert await bot.live_unexplained(u) == 100.0, bot.live_positions_busy
    print("P2_07_LOST_MARK_COUNTS_OK")


# --- P2-09 -------------------------------------------------------------------------------------------------------------------------
async def a_run_out_mark_holds_till_the_check() -> None:
    """The taker's cancel confirmed, its fills never read back (the read kept failing): ten minutes on its mark runs out. Its 100
    stay held till the mark is closed and the positions check has looked (that step's own); an unknown record's release on the
    outcome waits for that check rather than take the 100 at its own limit; and a mark this process never read is read once first."""
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 15 * MIN
    bot.market.now = now
    oid = t["live"]["order_id"]
    fake.fill(oid, 100, price=0.5)
    row = fake.open.pop(oid)
    row["status"] = "CANCELLED"
    stale = int(time.time() * 1000) - m.FILLS_PENDING_MAX_MS - 60_000  # (cancelled eleven minutes ago, on the wall clock)
    t["live"].update(state="done", final="cancelled", fills_pending=stale, fills_reread_at=now - 1)
    t.update(status="cancelled", shares=0.0, unfilled=100.0)
    bot.sim_save([(TID, t)])
    assert not m.fills_mark_live(t["live"]) and m.fills_pending(t["live"]) and abs(bot.live_reserved(t) - 50.0) < 1e-9, bot.live_reserved(t)
    # a process that never asked for its fills: read once (the read fails: Predict knows it no more), not closed unread at once
    fake.order = lambda o, h="": asyncio.sleep(0, None)
    bot.live_fills_reread(now)
    assert len(bot.live_fill_tasks) == 1 and t["live"].get("fills_pending") == stale, t["live"]
    await bot.live_fills_wait()
    assert t["live"].get("fills_pending") == stale and abs(bot.live_reserved(t) - 50.0) < 1e-9, "not read: held, its reads over"
    # the next look closes it unread — held still — and the positions check is due at once
    bot.live_fills_reread(now + 1_000)
    st = t["live"]
    assert "fills_pending" not in st and st["fills_unread"] == stale and not st.get("fills_unread_checked") and bot.live_late_checked < 0
    assert abs(bot.live_reserved(t) - 50.0) < 1e-9 and m.trade_open(t), "held till the check"
    # an unknown maker on the outcome, at its release meanwhile: the account's 100 may be the taker's — it waits
    u = unknown_maker(bot, t, now)
    positions(bot, up=100)
    await bot.live_recheck(MID, u, {}, {}, None, now + 1_000)
    assert u["live"]["state"] == "unknown" and u["shares"] == 0.0 and "撤单前的成交还没读回" in u["live"].get("last_error", ""), u["live"].get("last_error")
    # the positions check: the 100 booked onto the taker (its own order, the one that ended there), its hold let go
    await bot.live_late_fills(now + 30_000)
    assert st.get("fills_unread_checked") == now + 30_000 and not m.fills_pending(st), st
    await bot.live_recheck(MID, u, {}, {}, None, now + 92_000)
    assert u["shares"] == 0.0, u["shares"]
    # a closed mark no positions check could look at (the list unreadable): let go at twice FILLS_PENDING_MAX_MS, as a mark is
    st.pop("fills_unread_checked")
    st["fills_unread"] = int(time.time() * 1000) - 2 * m.FILLS_PENDING_MAX_MS - 1
    bot.sim_save([(TID, t)])
    assert not m.fills_pending(st) and m.trade_open(t)
    bot.live_fills_reread(now + 100_000)
    assert st.get("fills_unread_checked") == now + 100_000 and bot.store.get(f"sim:{TID}")["live"].get("fills_unread_checked") == now + 100_000, "closed, saved"
    print("P2_09_RUN_OUT_MARK_HOLDS_OK")


# --- P2-11 -------------------------------------------------------------------------------------------------------------------------
async def two_stops_side_by_side() -> None:
    """The page's emergency stop: the pre-open mode's withdrawal says some were not withdrawn ("没撤成"), then the stop waits for its
    pause to be written. A second cancel (Telegram's /live cancel all) beside it emptied the one record of what the parts said: the
    first stop answered ok — a green toast over orders still resting. Each request keeps its own now."""
    bot, t = await taker()
    now = TNOW + MIN
    t["live"].update(state="done", final="cancelled")  # (the model trader has nothing out: its part says nothing against the stop)
    t.update(status="cancelled")
    bot.sim_save([(TID, t)])
    bot.live.api.open.clear()
    said = {"n": 0}

    async def withdraw_all(why):
        said["n"] += 1
        return "预挂：有 3 张挂单没撤成，下一轮再撤" if said["n"] == 1 else ""
    bot.preopen = types.SimpleNamespace(ledger=types.SimpleNamespace(rows={}, pause=lambda value: value), withdraw_all=withdraw_all,
                                        status=lambda: "预挂状态", manual_pause=False, unmanaged_rows=lambda rows: rows,
                                        following=lambda: (set(), set()), account_rows=[])
    first_write = asyncio.Event()
    real = bot.control_durable

    async def durable(mark, *keys):
        if not first_write.is_set():
            first_write.set()
            await asyncio.sleep(0.05)  # (the disk slow for the first stop's pause)
        return await real(mark, *keys)
    bot.control_durable = durable

    async def second():
        await first_write.wait()
        return await bot.live_cancel_command(["all"], now)
    stop, other = await asyncio.gather(bot.live_control("stop", {}), second())
    assert "❌" not in stop["message"].split("\n")[1], stop["message"]  # (the model trader's part: nothing to withdraw)
    assert stop["ok"] is False and "没撤成" in stop["message"], stop
    assert "没撤成" not in other, other
    print("P2_11_TWO_STOPS_OK")


# --- P2-02 / P3-03 ---------------------------------------------------------------------------------------------------------------
async def the_pass_has_its_own_unread_set() -> None:
    """live_unread_now: the pass's own set (a ContextVar) — the blind cancels outside a pass leave nothing behind, and a pass's
    entries are not another pass's."""
    bot, t = await taker()
    assert bot.live_unread_now == set()
    bot.live_unread_now.add("x")  # outside a pass: a set thrown away
    assert bot.live_unread_now == set()
    seen = []

    async def pass_(tag, delay):
        token = L.LIVE_UNREAD.set(set())
        try:
            bot.live_unread_now.add(tag)
            await asyncio.sleep(delay)
            seen.append((tag, set(bot.live_unread_now)))
        finally:
            L.LIVE_UNREAD.reset(token)
    await asyncio.gather(pass_("a", 0.02), pass_("b", 0.01))
    assert sorted(seen) == [("a", {"a"}), ("b", {"b"})], seen
    print("P2_02_OWN_UNREAD_SET_OK")


async def a_start_waits_for_the_downtimes_cancel_fills() -> None:
    """A start that finds a confirmed cancel whose fills are not read (fills_pending: read beside the step) is held till they are —
    the first sync lifted the hold at once (the record not on its way), new orders out before the downtime's fill was booked."""
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 2 * MIN
    oid = t["live"]["order_id"]
    fake.fill(oid, 100, price=0.5)
    row = fake.open.pop(oid)
    row["status"] = "CANCELLED"
    fake.closed[oid] = row
    t["live"].update(state="done", final="cancelled", fills_pending=int(time.time() * 1000), fills_reread_at=now + 60_000)
    t.update(status="cancelled", shares=0.0, unfilled=100.0)
    bot.sim_save([(TID, t)])
    if hasattr(bot.store, "flush"):
        bot.store.flush()
    again = L.LiveBot(bot.config, bot.store, T["FM"](now), None)
    again.live.api, again.live.chain = fake, bot.live.chain
    again.sim_markets = lambda at: tworld["markets"]
    again.live_market_filter = False
    hangs = asyncio.Event()
    real = fake.order

    async def held(o, h=""):
        if o == oid and not hangs.is_set():
            return None  # (not read yet)
        return await real(o, h)
    fake.order = held
    await again.live_prepare()
    assert not again.live_resynced
    await again.live_sync(now)
    assert not again.live_resynced and TID in (again.live_resync_left or set()), again.live_resync_left
    assert again.live_send_hold(now).startswith("重启后先核对停机期间的成交"), again.live_send_hold(now)
    # the fills read lands (the record's mark off): the next sync lets new orders out
    hangs.set()
    rec = again.sim_trades()[TID]
    await again.live_cancel_fills_read(oid, rec["live"].get("hash", ""), None)
    assert not rec["live"].get("fills_pending") and rec["shares"] == 100.0, rec["live"]
    await again.live_sync(now + 10_000)
    assert again.live_resynced and not again.live_resync_left, again.live_resync_left
    print("P2_02_START_WAITS_FOR_CANCEL_FILLS_OK")


def restart(bot, now):
    if hasattr(bot.store, "flush"):
        bot.store.flush()
    again = L.LiveBot(bot.config, bot.store, T["FM"](now), None)
    again.live.api, again.live.chain = bot.live.api, bot.live.chain
    again.sim_markets = lambda at: tworld["markets"]
    again.live_market_filter = False
    return again


async def a_start_waits_for_the_other_kinds() -> None:
    """P2-02: a cancel the first sync confirms (its fills then read beside the step), a placement Predict does not know yet (within
    its grace), an open order neither on the list nor known to its read: each holds the start till it is read back."""
    # (a) withdrawn ("cancelling") when the bot went down: the first sync confirms the cancel, the fills read not back yet
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 2 * MIN
    oid = t["live"]["order_id"]
    fake.fill(oid, 100, price=0.5)
    t["live"].update(state="cancelling", cancel_sent=0)
    t.update(status="cancelled")
    bot.sim_save([(TID, t)])
    again = restart(bot, now)
    real = fake.order
    fake.order = lambda o, h="": asyncio.sleep(0, None)  # (Predict's read of it not caught up)
    await again.live_prepare()
    await again.live_sync(now)
    rec = again.sim_trades().get(TID) or next(v for v in again.sim_trades().values() if (v.get("live") or {}).get("order_id") == oid)
    assert rec["live"]["state"] == "done" and m.fills_pending(rec["live"]), rec["live"].get("state")
    await again.live_fills_wait()
    await again.live_sync(now + 5_000)
    assert not again.live_resynced, ("cancel confirmed, its fills unread: held", again.live_resync_left)
    fake.order = real
    # (b) a placement Predict does not know yet, within its grace
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 2 * MIN
    t["live"].update(state="placing", order_id="", placing_at=now - 1_000)
    bot.sim_save([(TID, t)])
    fake.open.clear()
    again = restart(bot, now)
    fake.order = lambda o, h="": asyncio.sleep(0, None)
    await again.live_prepare()
    await again.live_sync(now)
    assert not again.live_resynced and TID in again.live_resync_left, again.live_resync_left
    # (c) an open taker neither on the list nor known to its read
    bot, t = await taker()
    fake, now = bot.live.api, TNOW + 2 * MIN
    fake.open.clear()
    again = restart(bot, now)
    fake.order = lambda o, h="": asyncio.sleep(0, None)
    await again.live_prepare()
    await again.live_sync(now)
    assert not again.live_resynced and TID in again.live_resync_left, again.live_resync_left
    print("P2_02_START_WAITS_FOR_THE_OTHER_KINDS_OK")


async def a_record_moved_while_looked_at() -> None:
    """P3-03: the record the start's list names, moved to tid#n while the sync looked at it (live_rekey takes the key there): looked at,
    it leaves the list under the new key too — it stayed one more sync."""
    bot, t = await taker()
    now = TNOW + MIN
    bot.live_resynced, bot.live_resync_left = False, {TID}

    async def track(tid, trade, by_id, mk, at):
        bot.live_rekey(tid, trade)  # (as live_fail moves a taker read as filling nothing)
    bot.live_track = track
    active = {TID: t}
    await bot.live_sync_orders(active, now)
    assert bot.live_resync_left == set(), bot.live_resync_left
    print("P3_03_MOVED_RECORD_LEAVES_THE_LIST_OK")


# --- P2-10 -------------------------------------------------------------------------------------------------------------------------
async def the_wallet_is_one() -> None:
    """P2-10: the wallet is one, its balance read once a minute. The model trader's checks take the rule taker's and the pre-open mode's
    fills since the read off it (live_spent_besides), as they took its own; the rule taker's take the model trader's; a balance never
    read stops the send itself (live_send_block: live_balance_gate), not only the decision."""
    import rules as R
    bot = make_bot(LIVE_MAX_OPEN_USD="200", LIVE_MAX_ORDER_USD="200")
    await bot.live_prepare()
    bot.live.chain.usdt = 100 * WEI
    await bot.live.refresh_balance()
    await bot.live.market("101")
    now = bot.market.now_ms()
    read = time.time() - 5
    bot.live.balance = (bot.live.balance[0], bot.live.balance[1], read)  # $100, read five seconds ago
    mk = hsi(0.70, [("0.47", "300")], [("0.55", "400")], now)
    pending = {"market": HSI_SLUG, "side": "up", "maker": True, "price": 0.5, "order": 40.0, "settle": None, "key": "HSI",
               "live": {"state": "pending", "want": {"shares": 40.0}, "events": [{"at": now}]}}
    assert bot.live_room({}, mk, "up", 0.5, 40) == "" and bot.live_send_block(pending, {}, now) == ""
    spent = {"rules": 90.0, "preopen": 0.0}
    bot.rules = types.SimpleNamespace(recs={}, spent_since=lambda since: spent["rules"] if since <= read * 1000 else 0.0)
    why = "USDT 余额 $100.00，读到之后其他策略又成交了 $90.00，剩下的 $10.00 不足本单 $20.00"
    assert bot.live_room({}, mk, "up", 0.5, 40) == why, bot.live_room({}, mk, "up", 0.5, 40)
    assert bot.live_send_block(pending, {}, now) == why, bot.live_send_block(pending, {}, now)
    assert abs(bot.live_fit_shares({}, 0.5) - 20.0) < 1e-9, bot.live_fit_shares({}, 0.5)  # $10 at 50¢
    bot.preopen, spent["preopen"] = types.SimpleNamespace(spent_since=lambda since: 30.0 if since <= read * 1000 else 0.0), 30.0
    try:
        assert (bot.live_spent_besides("model"), bot.live_spent_besides("rules"), bot.live_spent_besides("preopen")) == (120.0, 30.0, 90.0)
    finally:
        bot.preopen = None
    bot.rules = types.SimpleNamespace(recs={}, spent_since=lambda since: (_ for _ in ()).throw(RuntimeError("x")))  # a part that cannot answer: nothing
    assert bot.live_spent_besides("model") == 0.0
    bot.rules = None
    # the rule taker's gate: the model trader's own fill since the read ($90) taken off — it was its own alone before
    filled = {"market": "other-market", "side": "up", "maker": True, "status": "filled", "price": 0.5, "order": 180.0, "shares": 180.0,
              "filled": now - 1_000, "fills": [{"at": now - 1_000, "shares": 180.0}], "item": "x", "label": "挂涨", "kind": "close", "key": "HSI",
              "live": {"state": "done", "order_id": "77", "want": {"shares": 180.0}, "events": [{"at": now - 1_000}]}}
    bot.sim_save([("other-market|up|挂", filled)])
    assert abs(bot.live_spent_besides("rules") - 90.0) < 1e-9, bot.live_spent_besides("rules")
    me = types.SimpleNamespace(owner=bot, settings=types.SimpleNamespace(mode="on"), cooling=lambda: 0.0, day_pnl_now=lambda: 0.0, pending_usd=lambda: 0.0)
    got = R.RuleTaker.block(me, 20.0, net=True)
    assert got == "USDT 余额 $100.00，读到之后其他策略又成交了 $90.00，剩下的不足本单 $20.00", got
    assert R.RuleTaker.block(me, 9.0, net=True) == ""
    # a balance never read: the send itself stops (before: the balance checks were skipped, the order sent)
    bot.live.balance = None
    assert bot.live_send_block(pending, {}, now) == "余额尚未读到，暂不开新仓", bot.live_send_block(pending, {}, now)
    print("P2_10_THE_WALLET_IS_ONE_OK")


# --- P2-12 -------------------------------------------------------------------------------------------------------------------------
async def the_stop_inside_its_budget() -> None:
    """P2-12: the process's stop inside Railway's drain — its steps by one budget (the orders' drain, the rule taker's and the
    pre-open mode's stop each within what is left), the store's writes committed before run() returns (test_refloop); the real
    trader's own tasks that ran on past the HTTP pools cancelled with the loops (loose_tasks)."""
    import json as _json
    railway = ROOT / "railway.json"  # (not in the image the Dockerfile builds — its build runs this suite: Railway's 45 s then)
    drain = _json.loads(railway.read_text(encoding="utf-8"))["deploy"]["drainingSeconds"] if railway.exists() else 45
    # (5 s kept for asyncio.run's own end and main()'s close of a store with nothing left to write)
    assert m.SHUTDOWN_BUDGET_SECONDS + m.SHUTDOWN_FLUSH_SECONDS + 5 <= drain, (m.SHUTDOWN_BUDGET_SECONDS, m.SHUTDOWN_FLUSH_SECONDS, drain)
    bot = make_bot()
    bot.live_placing.add("stuck")  # an order whose answer never comes
    started = time.monotonic()
    await bot.drain_orders(time.monotonic() + 0.3)
    assert 0.25 <= time.monotonic() - started < 2, time.monotonic() - started  # (LIVE_DRAIN_SECONDS, 15 s, before)
    bot.live_placing.discard("stuck")
    bot.preopen = types.SimpleNamespace(keep_on_stop=False, stop=asyncio.Event(), ledger=types.SimpleNamespace(close=lambda: None))
    bot.preopen_task = asyncio.create_task(asyncio.sleep(3600))  # a pre-open mode and a rule taker that do not end
    bot.rules, bot.rules_task = types.SimpleNamespace(stop=asyncio.Event(), recs={}), asyncio.create_task(asyncio.sleep(3600))
    started = time.monotonic()
    await bot.stop_beside(time.monotonic() + 0.6)
    assert time.monotonic() - started < 3 and bot.preopen is None and bot.rules_task is None, time.monotonic() - started  # (20 s / 10 s)
    names = ("live_account_task", "preopen_retry_task", "live_redeem_loop_task")
    for name in names:
        setattr(bot, name, asyncio.create_task(asyncio.sleep(3600)))
    loose = bot.loose_tasks()
    assert all(getattr(bot, name) in loose for name in names), loose
    for task in loose:
        task.cancel()
    await asyncio.gather(*loose, return_exceptions=True)
    print("P2_12_STOP_IN_BUDGET_OK")


# --- P2-14 -------------------------------------------------------------------------------------------------------------------------
async def the_account_stays_out_of_groups() -> None:
    """P2-14: what shows the real account — the real trading's commands, the journal's with a real account behind it, its notices
    (the signer's address with its gas among the must-notices), the daily report — goes to the administrator's private chat, never
    to a group the administrator subscribed for the price alerts; a stream's password-only address is refused, a relay's path kept
    out of /diag."""
    import dataclasses
    bot = make_bot()
    bot.config = dataclasses.replace(bot.config, admin_id=bot.config.admin_id or 4242)
    admin = bot.config.admin_id
    sent = []

    async def reply(req, text, markup=None, html_mode=False):
        sent.append((req.chat, text))
    bot.reply = reply
    for command in ("/live", "/preopen", "/rules", "/journal", "/summary", "/export", "/diag"):
        sent.clear()
        await bot.process_message({"text": command, "chat": {"id": -100555}, "from": {"id": admin}, "date": time.time()})
        assert sent == [(-100555, f"🔒 {command} 会显示真实账户的信息（订单、成交、盈亏、地址），不在群里回。请在和机器人的私聊里发。")], (command, sent)
    assert bot.group_refusal(m.Request("/live", [], admin, 0, admin)) == "" and bot.group_refusal(m.Request("/price", [], -100555, 0, admin)) == ""
    # the notices: the private chats alone — a must-notice too, LIVE_NOTIFY off or on
    bot.set_subscription(m.Request("/subscribe", [], -100555, 0, admin), True)
    bot.set_subscription(m.Request("/subscribe", [], admin, 0, admin), True)
    told = []
    bot.telegram = types.SimpleNamespace()
    bot.deliver = lambda key, job: told.append(key) or True
    assert bot.live_notify("⛽ 签名地址 0x" + "a" * 40 + " 的 BNB 不够付手续费", key="redeem:gas")
    assert len(told) == 1 and told[0].endswith(":" + m.subscription_key(admin, 0)) and not [k for k in told if "-100555" in k], told
    # the daily report: with a real account behind the records (a real-trading key here), the private chat alone
    import datetime as _dt
    now = bot.market.now_ms()
    local = _dt.datetime.fromtimestamp(now / 1000, m.BEIJING) - _dt.timedelta(minutes=1)
    bot.config = dataclasses.replace(bot.config, sim_daily_report=f"{local.hour:02d}:{local.minute:02d}")
    bot.daily_report_text = lambda now_ms, link=True, day=None: "今天的报告"
    told.clear()
    await bot.daily_report(now)
    assert len(told) == 1 and told[0].endswith(":" + m.subscription_key(admin, 0)), told
    # the price streams' addresses: a password with no user refused; a relay's path not in /diag
    for bad in ("wss://:secret@relay.example/ws", "wss://user:pw@relay.example/ws"):
        try:
            m.parse_ws_urls(bad, "BINANCE_WS_URL")
        except ValueError:
            continue
        raise AssertionError(bad)
    stream = m.PushStream(None)
    stream.url = "wss://relay.example:8443/v1/TOKEN123/ws"
    assert stream.address() == "wss://relay.example:8443/…/ws" and "TOKEN123" not in stream.address(), stream.address()
    stream.url = m.BINANCE_WS_FUTURES[0] + "/ws"
    assert stream.address() == "wss://fstream.binance.com/market/ws", stream.address()  # the bot's own default: as it is
    print("P2_14_ACCOUNT_OUT_OF_GROUPS_OK")


# --- P2-16 -------------------------------------------------------------------------------------------------------------------------
async def what_is_past_is_let_go() -> None:
    """P2-16: what the trader keeps of things past goes once it says nothing more (live_prune_memory, an hour apart): a redeem's failure
    past its retry hour and its error, a notice's pace past its own, a market's details not read for two days; the window samples' keys
    of windows the cards have left; the express lane's withdrawals past their cooldown; the rule taker's journal begun anew past its size
    once the store holds every line of it."""
    import rules as R
    import tempfile
    bot = make_bot()
    now = time.monotonic()
    bot.live_redeem_failed.update({"old": now - bot.LIVE_REDEEM_RETRY_SECONDS - 5, "new": now - 60})
    errors = bot.__dict__.setdefault("live_redeem_errors", {})
    errors.update({"old": "gas", "new": "gas", "gone": "x"})
    bot.live_noted.update({"kill": now - 7 * 3600, "redeem:out": now - 3600})
    bot.live.markets.update({"1": L.MarketInfo("1", [], None, False, False, "c", "OPEN", now - bot.LIVE_MARKET_KEEP_SECONDS - 1),
                             "2": L.MarketInfo("2", [], None, False, False, "c", "OPEN", now - 60)})
    assert bot.live_prune_memory() == 5
    assert (set(bot.live_redeem_failed), set(errors), set(bot.live_noted), set(bot.live.markets)) == ({"new"}, {"new"}, {"redeem:out"}, {"2"})
    assert bot.live_prune_memory() == 0, "an hour apart"
    # the window samples' keys: those of the windows the cards are on alone
    bot.wsample_done.update(f"wsample:old-window-{i}:120" for i in range(200))
    bot.window_sample(bot.market.now_ms())
    assert not [k for k in bot.wsample_done if "old-window" in k], len(bot.wsample_done)
    # the express lane's withdrawals past their cooldown
    bot.sim_express_withdrawn.update({f"t{i}": (now - 60, 0.5) for i in range(300)})
    bot.sim_express_note("fresh", 0.42)
    assert set(bot.sim_express_withdrawn) == {"fresh"}, len(bot.sim_express_withdrawn)
    # the rule taker's journal: begun anew past its size once the store has written all it was given — never while the store is behind
    with tempfile.TemporaryDirectory() as folder:
        store = m.Store(str(pathlib.Path(folder) / "x.sqlite3"))
        try:
            taker = types.SimpleNamespace(store=store, journal_cut=True)
            path = str(pathlib.Path(folder) / "x.sqlite3") + R.JOURNAL_SUFFIX
            taker.journal_fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            os.write(taker.journal_fd, b"x" * 100)
            assert not R.RuleTaker.rotate_journal(taker) and os.path.getsize(path) == 100, "under its size: kept"
            os.write(taker.journal_fd, b"x" * R.JOURNAL_ROTATE_BYTES)
            store.put("k", {"v": 1})
            behind = store.reached
            store.reached = lambda mark, timeout=0: False
            assert not R.RuleTaker.rotate_journal(taker), "the store behind: the journal kept"
            store.reached = behind
            store.flush()
            assert R.RuleTaker.rotate_journal(taker) and os.path.getsize(path) == 0 and taker.journal_cut is False
            os.write(taker.journal_fd, b"next\n")
            assert os.path.getsize(path) == 5, "appended from its start again"
            os.close(taker.journal_fd)
        finally:
            store.close()
    print("P2_16_PAST_LET_GO_OK")


async def run() -> None:
    await what_is_past_is_let_go()
    await the_account_stays_out_of_groups()
    await the_stop_inside_its_budget()
    await the_wallet_is_one()
    await an_unknown_still_readable_holds_the_release()
    await a_fill_read_after_the_positions()
    await a_lost_outcomes_mark_counts()
    await a_run_out_mark_holds_till_the_check()
    await the_pass_has_its_own_unread_set()
    await two_stops_side_by_side()
    await a_start_waits_for_the_downtimes_cancel_fills()
    await a_start_waits_for_the_other_kinds()
    await a_record_moved_while_looked_at()


asyncio.run(run())
print("AUDIT8_LIVE_OK")
