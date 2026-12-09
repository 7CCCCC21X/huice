"""An outside audit of 1.155.13 (12-07), its D items: the live order path's restart, redeem, order test, withdrawal, late answer
and reconciliation (fakes only, offline — never Predict, a BNB node or Telegram)."""
import asyncio, contextlib, pathlib, sys, time
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L

# test_trading's fakes (FakeApi, make_bot, step, hsi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, step, hsi, NOW, HSI_SLUG, world, WEI = T["make_bot"], T["step"], T["hsi"], T["NOW"], T["HSI_SLUG"], T["world"], T["WEI"]
market_json = T["market_json"]
MIN = 60_000
TID = f"{HSI_SLUG}|up|挂"


def card(at, fair=0.70):
    """The 恒生 card a maker at fair 70c bids under the 58c ask (as test_trading's)."""
    return hsi(fair, [("0.55", "300")], [("0.58", "400")], at)


def deep(at, fair=0.70):
    """A card whose ask (58c) a taker at fair 70c buys; no bid (as test_audit_xreview's taker fixtures)."""
    return m.SimMarket("deep", "deep", "close", "X", fair,
                       T["book"]([], [("0.58", "100"), ("0.70", "1000")], at, "deep", mid="103"), 0.03, "", ("涨", "跌"),
                       {"key": "X", "target": "2026-10-05", "line": 1.0, "close_ms": T["CLOSE"]})


async def maker_bot(**env):
    bot = make_bot(SIM_WAYS="maker", **env)
    bot.live_market_filter = False
    await bot.live_prepare()
    world["markets"] = [card(NOW)]
    await bot.live_prefetch(NOW)
    return bot


async def until(cond, seconds: float = 20.0) -> None:
    """Lets the loop run until ``cond()`` holds, bounded in real time (the order path's signing and the store's flush run on
    threads: a count of loop turns is no bound on a loaded machine)."""
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "timed out waiting"
        await asyncio.sleep(0.002)


def record_of(bot, oid: str) -> dict:
    """The record that holds order ``oid``, wherever it lives now (an attempt moved to tid#n included)."""
    return next(t for t in bot.sim_trades().values() if isinstance(t.get("live"), dict) and str(t["live"].get("order_id") or "") == oid)


# --- D1 --------------------------------------------------------------------------------------------------------------------------
async def restart_reads_back_first():
    """D1: a start's first step sent its new orders (live_place_pending, and every decision's live_room — the express lane alike)
    before its own sync read back what the orders an earlier run left had filled while the bot was down: the daily loss stop and
    the caps judged without those fills. live_prepare's read of the account's list (the never-synced hold) reads none of the
    records. New orders now wait until each record the start found has been looked at once (live_resynced), said in the status;
    a fresh start with nothing on its way is not held."""
    bot = await maker_bot()
    assert bot.live_resynced and bot.live_send_hold(NOW) == "", bot.live_send_hold(NOW)  # a fresh start: nothing to read back
    api, chain = bot.live.api, bot.live.chain
    await step(bot, NOW, card(NOW))
    oid = bot.sim_trades()[TID]["live"]["order_id"]
    assert oid and [c[0] for c in api.calls].count("create") == 1, api.calls  # (sent at the first step, as before)
    api.fill(oid, 100, done=True)  # filled in full while the bot was down (a deploy)
    at = NOW + MIN
    again = L.LiveBot(bot.config, bot.store, T["FM"](at), None)
    again.live.api, again.live.chain = api, chain
    again.sim_markets = lambda now: world["markets"]
    again.live_market_filter = False
    await again.live_prepare()
    assert again.live.ready and not again.live_resynced, again.live.not_ready_why
    hold = again.live_send_hold(at)
    assert hold == "重启后先核对停机期间的成交，暂不开新仓", hold
    assert again.live_status(at)["hold"] == hold, again.live_status(at)["hold"]
    seen: list = []
    real_create = api.create_order

    async def create(body):  # what the old order's record shows when a new order goes out
        seen.append(float(again.sim_trades()[TID]["shares"]))
        return await real_create(body)
    api.create_order = create
    world["markets"] = [card(at, fair=0.20)]  # the card now favours 跌: the first step quotes it
    await again.live_prefetch(at)
    await step(again, at, card(at, fair=0.20))
    assert seen == [], ("nothing sent before the old order's fills are read back", seen)
    assert again.live_resynced and again.live_send_hold(at) == "", again.live_send_hold(at)
    assert float(again.sim_trades()[TID]["shares"]) == 100 and again.sim_trades()[TID]["live"]["state"] == "done", again.sim_trades()[TID]
    await step(again, at + 10_000, card(at + 10_000, fair=0.20))
    assert seen == [100.0], ("the next step sends, the downtime's fill booked first", seen)
    # a start that finds an order with no read in reach (the sign-in failing) stays held, and says so, until a sync gets through
    third = L.LiveBot(bot.config, bot.store, T["FM"](at + 20_000), None)
    third.live.api, third.live.chain = api, chain
    third.sim_markets = lambda now: world["markets"]
    await third.live_prepare()
    assert not third.live_resynced and third.live_send_hold(at + 20_000).startswith("重启后先核对停机期间的成交"), third.live_send_hold(at + 20_000)
    api.fail_open = "HTTP 503: unavailable"  # the step's own list read fails: not looked at, still held
    await step(third, at + 20_000, card(at + 20_000, fair=0.20))
    assert not third.live_resynced and third.live_resync_left, third.live_resync_left
    api.fail_open = None
    await step(third, at + 30_000, card(at + 30_000, fair=0.20))
    assert third.live_resynced and third.live_resync_left == set(), third.live_resync_left
    print("D1_RESTART_READS_BACK_FIRST_OK")


# --- D2 --------------------------------------------------------------------------------------------------------------------------
def cond(mid) -> str:
    return "0x" + f"{int(mid):064x}"


def mk(mid, won=0):
    raw = {**market_json(str(mid), status="RESOLVED" if won else "REGISTERED"), "conditionId": cond(mid)}
    if won:
        raw["outcomes"] = [{**o, "status": "WON" if o["indexSet"] == won else "LOST"} for o in raw["outcomes"]]
    return raw


def held(mid, index_set=1, shares=10):
    return {"id": f"p{mid}:{index_set}", "market": {"id": int(mid), "title": f"window {mid}"},
            "outcome": {"name": "Up" if index_set == 1 else "Down", "indexSet": index_set}, "amount": str(shares * WEI)}


class Node(L.Chain):
    """The REAL Chain over a scripted JSON-RPC node that takes every transaction (as test_audit_redeem's); ``mines`` False: it
    mines none, and the receipt wait is given no time at all."""
    def __init__(self, wallet, mines=False):
        super().__init__("https://rpc.invalid", wallet)
        self.mines, self.sent = mines, []

    async def rpc(self, method, params):
        if method == "eth_sendRawTransaction":
            self.sent.append(params[0])
            return "0x" + f"{len(self.sent):064x}"
        if method == "eth_getTransactionReceipt":
            return {"blockNumber": "0x10", "status": "0x1"} if self.mines else None
        return {"eth_getTransactionCount": "0x1", "eth_gasPrice": "0x3b9aca00", "eth_estimateGas": "0x5208", "eth_getBalance": hex(10 ** 17),
                "eth_call": "0x" + "0" * 63 + "1"}[method]

    async def wait(self, tx_hash, timeout=120.0):
        return await super().wait(tx_hash, timeout=5 if self.mines else 0)


async def redeem_waits_for_the_one_out():
    """D2: after a redeem whose receipt did not come in time the round sent nothing more — that round alone. The next one (20 s
    after a close, /live redeem, a restart) signed on the node's pending nonce again, behind the stuck transaction or, from a node
    that never saw it, on the same nonce. Nothing is sent now while an earlier round's redeem is out under its hour."""
    bot = make_bot()
    await bot.live_prepare()
    assert bot.live.ready, bot.live.not_ready_why
    fake = bot.live.api
    fake.positions_rows = [held(mid) for mid in (501, 502, 503)]
    fake.markets.update({str(mid): mk(mid, won=1) for mid in (501, 502, 503)})
    node = bot.live.chain = Node(bot.live.wallet)
    bot.live_notify = lambda text, key="": None
    assert await bot.live_redeem(NOW) == [] and len(node.sent) == 1, node.sent  # one out, no receipt: the round's own hold, as before
    assert bot.live_redeem_last["counts"] == {"failed": 1, "claimable": 2} and not bot.live_redeem_last["held_out"], bot.live_redeem_last
    # the next round, a minute on: still no receipt — nothing more is sent (it sent 502 into the same queue)
    assert await bot.live_redeem(NOW + MIN) == []
    last = bot.live_redeem_last
    assert len(node.sent) == 1, ("nothing sent behind the one out", len(node.sent))
    assert last["held_out"] and last["counts"].get("claimable") == 2, last
    (note,) = [v for _, v in bot.store.items(bot.REDEEM_SENT)]  # (the one out, noted before its broadcast)
    assert f"已发出待确认 1；之前发出的领取交易 {note['tx']} 还没上链，等它上链（或节点确认已丢弃）再发新的" in bot.live_redeem_summary(last), bot.live_redeem_summary(last)
    # the node mining again: the first is booked by its receipt, then the rest are sent
    node.mines = True
    done = await bot.live_redeem(NOW + 2 * MIN)
    assert len(done) == 3 and len(node.sent) == 3 and bot.live_redeem_last["counts"] == {"redeemed": 3}, (done, bot.live_redeem_last)
    assert done[0].startswith("💵 已领取 window 501 Up 10 份：") and not bot.live_redeem_last["held_out"], done
    print("D2_REDEEM_WAITS_FOR_THE_ONE_OUT_OK")


# --- D3 --------------------------------------------------------------------------------------------------------------------------
async def order_test_one_at_a_time():
    """D3: two order tests side by side (Telegram beside the page, two tabs, the page asking again after its own timeout) shared
    "live:test", the verdict and LIVE_TEST_OPEN's read-modify-write: one's record, result or unresolved hash was lost. The second is
    refused now. The test order is post-only (the best-ask check reads a book seconds old), and its hash is among the tests not
    known off the book from before the request: a test cut off while its request was out left it in "live:test" alone."""
    bot = make_bot(LIVE="pause")
    await bot.live_prepare()
    fake = bot.live.api
    world["markets"] = [card(NOW)]
    gate, seen = asyncio.Event(), {}
    real_create = fake.create_order

    async def slow(body):
        seen["body"], seen["kept"] = body, dict(bot.store.get(bot.LIVE_TEST_OPEN) or {})  # (what a crash now would leave)
        await gate.wait()
        return await real_create(body)
    fake.create_order = slow
    first = asyncio.create_task(bot.live_control("test", {}))
    await until(lambda: "body" in seen)
    data = seen["body"]["data"]
    digest = data["order"]["hash"].lower()
    assert data["isPostOnly"] is True and data["strategy"] == "LIMIT", data
    assert list(seen["kept"]) == [digest], seen["kept"]  # kept by its hash before the request went out
    got = await bot.live_control("test", {})  # a second test meanwhile: refused, nothing signed or sent
    assert not got["ok"] and got["message"].startswith("❌ 上一次挂单测试还没做完"), got
    assert (await bot.live_action("test", [], NOW)).startswith("❌ 上一次挂单测试还没做完")
    gate.set()
    got = await first
    assert got["ok"] and "3/4 撤单：已撤" in got["message"] and [c[0] for c in fake.calls].count("create") == 1, got
    assert bot.store.get(bot.LIVE_TEST_OPEN) == {} and not bot.live_test_busy, bot.store.get(bot.LIVE_TEST_OPEN)  # withdrawn: not kept
    # a test cut off while its request is out (a cancelled request; a deploy alike): its hash stays for the next test to look for,
    # and the next test is not refused
    gate.clear()
    seen.clear()
    bot.market.now = NOW + MIN
    world["markets"] = [card(NOW + MIN)]
    cut = asyncio.create_task(bot.live_action("test", [], NOW + MIN))
    await until(lambda: "body" in seen)
    cut.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await cut
    cut_hash = seen["body"]["data"]["order"]["hash"].lower()
    assert list(bot.store.get(bot.LIVE_TEST_OPEN)) == [cut_hash] and not bot.live_test_busy, bot.store.get(bot.LIVE_TEST_OPEN)
    # a definite refusal: never placed — its own hash taken out again, the cut one kept
    fake.create_order, fake.fail_create = real_create, "HTTP 400: order value below minimum"
    bot.market.now = NOW + 2 * MIN
    world["markets"] = [card(NOW + 2 * MIN)]
    got = await bot.live_control("test", {})
    refused = bot.store.get("live:test")["hash"].lower()
    assert not got["ok"] and "1/4 下单失败" in got["message"] and refused != cut_hash, got
    assert list(bot.store.get(bot.LIVE_TEST_OPEN)) == [cut_hash], bot.store.get(bot.LIVE_TEST_OPEN)
    fake.fail_create = None
    print("D3_ORDER_TEST_ONE_AT_A_TIME_OK")


# --- D4 --------------------------------------------------------------------------------------------------------------------------
async def unknown_withdrawn_sends_its_removal():
    """D4: a taker's timed cancel answered "noop" while the order still rested, then the list missed it and its read answered 404:
    "unknown", with the removal that made it so still counted (cancel_sent). Withdrawn by the emergency stop or the daily loss
    stop, it went "cancelling" with that count: no removal was sent (the retry waits 30 s), and the stop replied 撤单请求已发送.
    The withdrawal now sends one at once."""
    for path in ("stop", "kill"):
        bot = make_bot(SIM_WAYS="taker")
        await bot.live_prepare()
        bot.live.api.markets["103"] = market_json("103")
        world["markets"] = [deep(NOW)]
        await bot.live_prefetch(NOW)
        api = bot.live.api
        await step(bot, NOW, deep(NOW))
        key = next(k for k in bot.sim_trades() if k.startswith("deep|up|吃"))
        t = bot.sim_trades()[key]
        st = t["live"]
        assert st["state"] == "open", st["state"]
        oid = st["order_id"]
        real_remove, real_orders, real_order = api.remove_orders, api.orders, api.order
        f = {"noop": True, "hide": False, "none": False}

        async def remove(ids):  # Predict answers "noop" although the order is still OPEN
            if f["noop"]:
                api.calls.append(("remove-noop", list(ids)))
                return {"removed": [], "noop": list(ids)}
            return await real_remove(ids)

        async def orders(status="OPEN", **p):  # ...its list lags (the order missing)
            rows = await real_orders(status, **p)
            return [r for r in rows if not (f["hide"] and r["id"] == oid)]

        async def order(o, hash_=""):  # ...and its own record answers 404
            return None if f["none"] else await real_order(o, hash_)
        api.remove_orders, api.orders, api.order = remove, orders, order
        at = NOW + bot.config.live_taker_wait * 1000 + 1000
        await step(bot, at, deep(at))  # the timed cancel: "noop"
        f.update(hide=True, none=True)
        await step(bot, at + 2000, deep(at + 2000))  # the list misses it, its read 404s
        assert st["state"] == "unknown" and t["status"] == "resting" and st.get("cancel_sent"), (st["state"], t["status"], st.get("cancel_sent"))
        f.update(noop=False, hide=False, none=False)  # Predict consistent again: the order OPEN and listed
        at2 = at + 5000
        removes = lambda: [c for c in api.calls if c[0] == "remove"]
        if path == "stop":
            text = await bot.live_cancel_command(["all"], at2)
            assert removes() == [("remove", [oid])] and oid not in api.open, (removes(), text)
            assert "撤单请求已发送" not in text and "Predict 确认撤掉 1 笔" in text, text
        else:
            bot.live_daily_pnl = lambda trades, now_ms: -100.0  # the day's loss past LIVE_MAX_DAILY_LOSS_USD ($50)
            await step(bot, at2, deep(at2))
            assert bot.live_killed() and st.get("cancel_why") == "触发日亏损上限", (bot.live_killed(), st.get("cancel_why"))
            assert removes() == [("remove", [oid])] and oid not in api.open, removes()
    print("D4_UNKNOWN_WITHDRAWN_SENDS_ITS_REMOVAL_OK")


# --- D5 --------------------------------------------------------------------------------------------------------------------------
async def late_answer_after_release():
    """D5: a placement whose answer came after its record was released ("unknown", then /live release or the evidence) was tracked
    "open" with its status left "cancelled": its slot free for a fresh order beside it, and the withdrawals that take resting records
    (the loss stop, LIVE=off, the strategy's own) passed it by — the order rested to its signed expiry. It is cancelled now by the
    id just returned."""
    bot = await maker_bot()
    api = bot.live.api
    gate, entered = asyncio.Event(), asyncio.Event()
    real_create = api.create_order

    async def slow_create(body):  # the POST in flight for minutes; Predict takes it at the end
        entered.set()
        await gate.wait()
        return await real_create(body)
    api.create_order = slow_create
    first = asyncio.create_task(step(bot, NOW, card(NOW)))  # stands in for an express-lane send: steps go on meanwhile
    await asyncio.wait_for(entered.wait(), 20)
    t = bot.sim_trades()[TID]
    st = t["live"]
    assert st["state"] == "placing", st["state"]
    for s in (30, 60, 90, 130):
        await step(bot, NOW + s * 1000, card(NOW + s * 1000))
    assert st["state"] == "unknown", st["state"]
    bot.live_release_command([TID.lower()], NOW + 140_000)
    assert st["state"] == "done" and st.get("final") == "released" and t["status"] == "cancelled", (st["state"], st.get("final"), t["status"])
    snap: dict = {}
    real_sync = bot.live_sync

    async def sync(now_ms):  # the sync after the answer (this step's own here; the next step's after an express-lane send)
        if not snap:
            snap.update(state=st["state"], order_id=st.get("order_id"), cancel_sent=st.get("cancel_sent"), final=st.get("final"),
                        status=t["status"], open=sorted(api.open))
        return await real_sync(now_ms)
    bot.live_sync = sync
    api.create_order = real_create
    gate.set()
    await first
    del bot.live_sync
    assert snap == {"state": "cancelling", "order_id": "101", "cancel_sent": 0, "final": None, "status": "cancelled", "open": ["101"]}, snap
    assert any(e["what"].endswith("这笔记录已按状态未知释放：随即撤单") for e in st["events"]), st["events"][-3:]
    assert ("remove", ["101"]) in api.calls and "101" not in api.open, api.calls[-3:]  # withdrawn by that sync
    assert st["state"] == "done" and st.get("final") == "cancelled", (st["state"], st.get("final"))
    # one order on the side at a time from here on: the slot taken again only once that one is off the book
    bot.live_backoff.clear()  # (LIVE_RETRY_SECONDS passed)
    token = lambda row: row["order"]["tokenId"]
    for s in range(180, 1500, 60):
        await step(bot, NOW + s * 1000, card(NOW + s * 1000))
        tokens = [token(r) for r in api.open.values()]
        assert len(tokens) == len(set(tokens)), ("two orders on one side", sorted(api.open))
    print("D5_LATE_ANSWER_AFTER_RELEASE_OK")


# --- D6 --------------------------------------------------------------------------------------------------------------------------
async def reconcile_final_row_and_hash():
    """D6: (a) a placement whose answer was lost, found by its hash already final (cancelled, expired, filled whole), was adopted
    "open": its $ and its side held a step more, one more hash read and a false 找回 to finish it. It ends on that row now.
    (b) a 429's unsend clears the hash while the read by it is out; the order Predict did take was adopted with none, and
    Predict reads an order by its hash alone once it is off the book. It is adopted with the hash it was found by."""
    bot = await maker_bot()
    api = bot.live.api
    real_create = api.create_order

    async def lost(body):  # Predict took it and it ended at once (cancelled); the answer is lost (a bare 409: result unknown)
        out = await real_create(body)
        row = api.open.pop(out["order_id"])
        row["status"] = "CANCELLED"
        api.closed[out["order_id"]] = row
        raise m.RemoteError("HTTP 409: Conflict")
    api.create_order = lost
    await step(bot, NOW, card(NOW))
    api.create_order = real_create
    t = record_of(bot, "101")
    st = t["live"]
    assert st["state"] == "done" and st.get("final") == "cancelled" and t["status"] == "cancelled", (st["state"], st.get("final"), t["status"])
    assert bot.live_reserved(t) == 0 and any("已是终态" in e["what"] for e in st["events"]), st["events"][-3:]
    assert not [c for c in api.calls if c[0] == "remove"], api.calls  # nothing left to withdraw
    # (b) the hash read out while a 429 puts the record back to pending (live_unsend clears its hash)
    bot = await maker_bot()
    api = bot.live.api
    gate, read_gate, entered, reading_out = asyncio.Event(), asyncio.Event(), asyncio.Event(), asyncio.Event()
    real_create, real_order = api.create_order, api.order

    async def taken_then_429(body):  # Predict takes it; the answer that comes back is a 429 (a gateway's)
        entered.set()
        await gate.wait()
        await real_create(body)
        raise m.RemoteError("HTTP 429: Too Many Requests")

    async def slow_order(oid, hash_=""):
        reading_out.set()
        await read_gate.wait()
        return await real_order(oid, hash_)
    api.create_order = taken_then_429
    first = asyncio.create_task(step(bot, NOW, card(NOW)))
    await asyncio.wait_for(entered.wait(), 20)
    t = bot.sim_trades()[TID]
    st = t["live"]
    digest = st.get("hash")
    assert st["state"] == "placing" and digest, (st["state"], digest)
    api.order = slow_order
    reading = asyncio.create_task(bot.live_sync_orders({TID: t}, NOW + 1000))  # a sync beside it (live_reconcile): its read by the hash out
    await asyncio.wait_for(reading_out.wait(), 20)
    gate.set()
    await until(lambda: st["state"] == "pending")
    assert st["state"] == "pending" and st["hash"] == "", (st["state"], st["hash"])  # unsent: its hash void
    read_gate.set()
    await reading
    await first
    api.order = real_order
    assert st["state"] == "open" and st["order_id"] == "101" and st["hash"] == digest.lower(), (st["state"], st.get("order_id"), st["hash"])
    await step(bot, NOW + 10_000, card(NOW + 10_000))
    assert [c[0] for c in api.calls].count("create") == 1 and st["state"] == "open", api.calls  # adopted, never sent twice
    print("D6_RECONCILE_FINAL_ROW_AND_HASH_OK")


async def restart_hold_survives_a_failed_read():
    """The independent re-check of D1 (12-08): a read of an earlier run's order that failed (a 5xx, a timeout) counted as read back:
    the hold lifted with the downtime's fill unread, and the next step's order went out beside a record still showing none of it.
    The hold stays now till a read gets through; a read that keeps failing holds new orders LIVE_RESYNC_MAX_MS at the most —
    then lifted, and said."""
    bot = await maker_bot()
    api, chain = bot.live.api, bot.live.chain
    await step(bot, NOW, card(NOW))
    oid = bot.sim_trades()[TID]["live"]["order_id"]
    api.fill(oid, 100, done=True)  # filled in full while the bot was down

    def restarted(at):
        again = L.LiveBot(bot.config, bot.store, T["FM"](at), None)
        again.live.api, again.live.chain = api, chain
        again.sim_markets = lambda now: world["markets"]
        again.live_market_filter = False
        return again
    at = NOW + MIN
    again = restarted(at)
    await again.live_prepare()
    assert not again.live_resynced
    real_order, fails = api.order, {"n": 1}

    async def flaky(oid_, hash_=""):
        if fails["n"] > 0:
            fails["n"] -= 1
            raise m.RemoteError("HTTP 503: unavailable")
        return await real_order(oid_, hash_)
    api.order = flaky
    seen: list = []
    real_create = api.create_order

    async def create(body):
        seen.append(float(again.sim_trades()[TID]["shares"]))
        return await real_create(body)
    api.create_order = create
    world["markets"] = [card(at, fair=0.20)]
    await again.live_prefetch(at)
    await step(again, at, card(at, fair=0.20))
    assert fails["n"] == 0 and not again.live_resynced and again.live_resync_left == {TID}, (fails, again.live_resync_left)
    assert again.live_send_hold(at).startswith("重启后先核对停机期间的成交"), again.live_send_hold(at)
    t = at
    while not again.live_resynced:
        t += 10_000
        assert t - at <= 2 * MIN, "lifted once a read gets through"
        await step(again, t, card(t, fair=0.20))
    assert seen == [] and float(again.sim_trades()[TID]["shares"]) == 100, (seen, again.sim_trades()[TID])
    t += 10_000
    await step(again, t, card(t, fair=0.20))
    assert seen == [100.0], ("sent once the downtime's fill is booked", seen)
    # the order just sent, filled while the bot is down again — and every read of it failing after the restart
    new = next(tr for tr in again.sim_trades().values() if isinstance(tr.get("live"), dict) and tr["live"].get("state") == "open")
    api.fill(new["live"]["order_id"], 10, done=True)
    began = t + MIN
    third = restarted(began)
    await third.live_prepare()
    assert not third.live_resynced

    async def down(oid_, hash_=""):
        raise m.RemoteError("HTTP 503: unavailable")
    api.order = down
    t = began
    while not third.live_resynced:
        await step(third, t, card(t, fair=0.20))
        assert t - began <= L.LiveBot.LIVE_RESYNC_MAX_MS + MIN, "the hold is bounded"
        t += 10_000
    assert t - began >= L.LiveBot.LIVE_RESYNC_MAX_MS, (t - began)
    assert any("一直没读回" in e for e in third.live_errors), third.live_errors
    api.order = real_order
    print("D1_RESTART_HOLD_SURVIVES_A_FAILED_READ_OK")


async def redeem_hold_outlasts_its_hour_while_the_node_has_it():
    """The independent re-check of D2 (12-08): the hold covered a redeem out under its hour only — past it, one the node still has
    queued (not mined, not dropped) let the next round sign on the pending nonce behind it. Every note still out holds now."""
    bot = make_bot()
    await bot.live_prepare()
    fake = bot.live.api
    fake.positions_rows = [held(mid) for mid in (501, 502, 503)]
    fake.markets.update({str(mid): mk(mid, won=1) for mid in (501, 502, 503)})

    class Pool(Node):
        async def rpc(self, method, params):
            if method == "eth_getTransactionByHash":
                return {"hash": params[0], "blockNumber": None}  # in the node's pool, not mined
            return await super().rpc(method, params)
    node = bot.live.chain = Pool(bot.live.wallet)
    bot.live_notify = lambda text, key="": None
    await bot.live_redeem(NOW)
    assert len(node.sent) == 1, node.sent
    await bot.live_redeem(NOW + 61 * MIN)
    last = bot.live_redeem_last
    assert len(node.sent) == 1 and last["held_out"] and last["counts"].get("claimable") == 2, (len(node.sent), last)
    assert "等它上链（或节点确认已丢弃）再发新的" in bot.live_redeem_summary(last), bot.live_redeem_summary(last)
    print("D2_REDEEM_HOLD_OUTLASTS_ITS_HOUR_OK")


# --- the second re-check (12-08) ------------------------------------------------------------------------------------------------
OTHER = "other-index-up-or-down-on-october-5-2026"


def other(at, fair=0.70):
    """A second index card (market 102), for an order on another market while the hold stands."""
    return m.SimMarket(OTHER, "其他指数", "close", "HSI", fair, T["book"]([("0.55", "300")], [("0.58", "400")], at, slug=OTHER, mid="102"), 0.03, "",
                       ("涨", "跌"), T["SETTLE_HSI"], {"basis": {"fair_up": fair, "ref": 24600.0}, "sources": [{"what": "x", "source": "y"}], "proxy": None})


def restart_of(bot, at):
    """The same account started again at ``at``: its store, its Predict and node fakes."""
    again = L.LiveBot(bot.config, bot.store, T["FM"](at), None)
    again.live.api, again.live.chain = bot.live.api, bot.live.chain
    again.sim_markets = lambda now: world["markets"]
    again.live_market_filter = False
    return again


def reads_fail(api, times: int) -> dict:
    """Predict's order reads fail ``times`` times (HTTP 503), then answer again: {"n": the failures left, "real": the plain read}."""
    left = {"n": times, "real": api.order}

    async def flaky(oid_, hash_=""):
        if left["n"] > 0:
            left["n"] -= 1
            raise m.RemoteError("HTTP 503: unavailable")
        return await left["real"](oid_, hash_)
    api.order = flaky
    return left


def sends(api, bot) -> list:
    """Each order sent from now on, as the record TID stood when it went (its shares; None once it has moved)."""
    seen: list = []
    real = api.create_order

    async def create(body):
        trade = bot.sim_trades().get(TID)
        seen.append(None if trade is None else float(trade.get("shares") or 0))
        return await real(body)
    api.create_order = create
    return seen


async def restart_hold_keeps_an_unread_unknown_or_placing_record():
    """The second re-check of D1 (12-08): a record an earlier run left unknown (an answer lost) or placing (it died with the
    create's answer on its way), its order filled in full while the bot was down, and the first read of it at the restart
    failing — live_recheck and live_reconcile note such a failure and return: counted as looked at, the hold lifted with the
    fill unread. Held now till a read of it gets through (live_unread_now)."""
    for state in ("unknown", "placing"):
        bot = await maker_bot()
        api = bot.live.api
        await step(bot, NOW, card(NOW))
        trade = bot.sim_trades()[TID]
        oid = trade["live"]["order_id"]
        if state == "unknown":
            bot.live_unknown(TID, trade, "test: answer lost", NOW + 1000)
        else:
            trade["live"].update(state="placing", order_id="", placing_at=NOW)
        bot.sim_save([(TID, trade)])
        if hasattr(bot.store, "flush"):
            bot.store.flush()
        api.fill(oid, 100, done=True)  # filled in full while the bot was down
        at = NOW + 5 * MIN
        again = restart_of(bot, at)
        await again.live_prepare()
        left = reads_fail(api, 1)
        seen = sends(api, again)
        world["markets"] = [card(at, fair=0.20)]
        await again.live_prefetch(at)
        await step(again, at, card(at, fair=0.20))
        assert left["n"] == 0 and not again.live_resynced and again.live_resync_left == {TID}, (state, again.live_resync_left)
        assert again.live_send_hold(at).startswith("重启后先核对停机期间的成交"), (state, again.live_send_hold(at))
        t = at
        while not again.live_resynced:
            t += 10_000
            assert t - at <= 2 * MIN, (state, "lifted once a read gets through")
            await step(again, t, card(t, fair=0.20))
        assert float(again.sim_trades()[TID]["shares"]) == 100, (state, again.sim_trades()[TID])
        assert all(s == 100.0 for s in seen), (state, "nothing sent before the downtime's fill is booked", seen)
        api.order = left["real"]
    print("D1_UNREAD_UNKNOWN_OR_PLACING_HOLDS_OK")


async def restart_hold_follows_a_moved_record():
    """The second re-check of D1 (12-08): a record the hold waits on, moved to a key of its own as its bid is withdrawn
    (sim_rekey: tid → tid#1) while its reads still fail, dropped out of the hold — which lifted, and an order on another
    market went out beside a record still showing none of the downtime's fill. The hold follows the record to its new key."""
    bot = await maker_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on")
    api = bot.live.api
    api.markets["102"] = market_json("102")
    await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    oid = bot.sim_trades()[TID]["live"]["order_id"]
    api.fill(oid, 100, done=True)  # filled in full while the bot was down
    at = NOW + MIN
    again = restart_of(bot, at)
    await again.live_prepare()
    left = reads_fail(api, 3)
    seen = sends(api, again)
    world["markets"] = [hsi(0.70, [("0.55", "400")], [("0.58", "400")], at)]
    await again.live_prefetch(at)
    await step(again, at, hsi(0.70, [("0.55", "400")], [("0.58", "400")], at))
    assert not again.live_resynced and again.live_resync_left == {TID}, again.live_resync_left
    t2 = at + 10_000
    await step(again, t2, hsi(0.70, [("0.55", "100"), ("0.53", "200")], [("0.58", "400")], t2))  # its bid withdrawn: moved to #1
    assert TID not in again.sim_trades() and again.live_resync_left == {TID + "#1"}, (list(again.sim_trades()), again.live_resync_left)
    t3 = at + 20_000
    world["markets"] = [hsi(0.70, [("0.53", "200")], [("0.58", "400")], t3), other(t3)]
    await again.live_prefetch(t3)
    await step(again, t3, *world["markets"])
    assert left["n"] == 0 and not again.live_resynced and seen == [], ("nothing sent while the moved record's fill is unread", left, seen)
    api.order = left["real"]
    print("D1_HOLD_FOLLOWS_A_MOVED_RECORD_OK")


async def restart_hold_bound_counts_from_the_first_list_read():
    """The second re-check of D1 (12-08): the hold's bound (LIVE_RESYNC_MAX_MS) ran from the start — Predict's order list
    unreadable longer than that lifted it before a single record was looked at. It runs from the first step whose list read got
    through now, and a lift on the bound goes to Telegram too (live_notify), not to the status alone."""
    bot = await maker_bot()
    api = bot.live.api
    await step(bot, NOW, card(NOW))
    oid = bot.sim_trades()[TID]["live"]["order_id"]
    api.fill(oid, 100, done=True)  # filled in full while the bot was down
    at = NOW + MIN
    again = restart_of(bot, at)
    said: list = []
    again.live_notify = lambda text, key="": said.append((key, text)) or True
    real_orders = api.orders

    async def list_down(status="OPEN", **params):
        raise m.RemoteError("HTTP 503: unavailable")
    api.orders = list_down  # the open-order list unreadable from the start
    await again.live_prepare()
    seen = sends(api, again)
    world["markets"] = [card(at, fair=0.20)]
    await again.live_prefetch(at)
    t = at
    while t - at < L.LiveBot.LIVE_RESYNC_MAX_MS + MIN:  # past the bound, every list read failing
        with contextlib.suppress(Exception):
            await step(again, t, card(t, fair=0.20))
        t += 5_000
    assert not again.live_resynced and again.live_resync_left == {TID} and not again.live_resync_since and seen == [], (again.live_resync_since, seen)
    api.orders = real_orders  # the list back; the order's own read failing from here on
    left = reads_fail(api, 10 ** 6)
    back = t
    while not again.live_resynced:
        assert seen == [], ("nothing sent while held", seen)
        await step(again, t, card(t, fair=0.20))
        assert t - back <= L.LiveBot.LIVE_RESYNC_MAX_MS + MIN, "bounded"
        t += 10_000
    assert t - back >= L.LiveBot.LIVE_RESYNC_MAX_MS, ("counted from the list's first read that got through", t - back)
    assert any(key == "live:resync" and "一直没读回" in text for key, text in said), said
    assert any("一直没读回" in e for e in again.live_errors), again.live_errors
    api.order = left["real"]
    print("D1_HOLD_BOUND_FROM_THE_FIRST_LIST_READ_OK")


async def restart_hold_bound_counts_the_time_tried():
    """The third re-check of D1 (12-08): the bound ran on the wall clock from the first list read that got through. The list read
    once (the order's own read failing), then down for longer than the bound: the first step back lifted the hold on that
    order's second failed read — and the next order went out beside a record still showing none of the downtime's fill. The
    bound counts the time the reads could be tried in now: from one step whose list read got through to the next,
    LIVE_TRACK_READ_MS at the most."""
    bot = await maker_bot()
    api = bot.live.api
    await step(bot, NOW, card(NOW))
    oid = bot.sim_trades()[TID]["live"]["order_id"]
    api.fill(oid, 100, done=True)  # filled in full while the bot was down
    at = NOW + MIN
    again = restart_of(bot, at)
    left = reads_fail(api, 1)
    await again.live_prepare()
    seen = sends(api, again)
    world["markets"] = [card(at, fair=0.20)]
    await again.live_prefetch(at)
    await step(again, at, card(at, fair=0.20))  # the list read; the order's own read failed
    assert left["n"] == 0 and not again.live_resynced and again.live_resync_left == {TID} and again.live_resync_since == at, again.live_resync_left
    real_orders = api.orders

    async def list_down(status="OPEN", **params):
        raise m.RemoteError("HTTP 503: unavailable")
    api.orders = list_down
    t = at + 5_000
    while t - at < L.LiveBot.LIVE_RESYNC_MAX_MS + MIN:  # the list down for longer than the bound: nothing can be tried
        with contextlib.suppress(Exception):
            await step(again, t, card(t, fair=0.20))
        t += 5_000
    assert not again.live_resynced and again.live_resync_tried_ms == 0 and seen == [], (again.live_resync_tried_ms, seen)
    api.orders = real_orders
    left["n"] = 1  # the first step back: the order's own read fails once more — its second try in all
    await step(again, t, card(t, fair=0.20))
    assert left["n"] == 0, "the order's read was tried"
    assert not again.live_resynced and again.live_resync_left == {TID} and seen == [], ("held: two tries are not the bound", again.live_resynced, seen)
    assert again.live_resync_tried_ms == L.LiveBot.LIVE_TRACK_READ_MS, again.live_resync_tried_ms  # (the outage counted as one try's wait)
    assert again.live_send_hold(t).startswith("重启后先核对停机期间的成交"), again.live_send_hold(t)
    back = t
    while not again.live_resynced:
        t += 5_000
        assert t - back <= MIN, "lifted once a read gets through"
        await step(again, t, card(t, fair=0.20))
    assert seen == [] and float(again.sim_trades()[TID]["shares"]) == 100, ("the downtime's fill booked before anything is sent", seen)
    t += 5_000
    await step(again, t, card(t, fair=0.20))
    assert seen == [100.0], seen
    api.order = left["real"]
    print("D1_HOLD_BOUND_COUNTS_THE_TIME_TRIED_OK")


class Pool(Node):
    """A node with a pool: the account's confirmed nonce 7; a transaction it takes sits in the pool until ``mine()`` (or is lost:
    ``drop()``), the pending count includes the pool's; eth_getTransactionByHash knows the pool's and the mined ones."""
    def __init__(self, wallet):
        super().__init__(wallet)
        self.confirmed, self.pool, self.mined, self.nonces, self.asked = 7, {}, {}, [], 7

    def mine(self):
        self.mined.update(self.pool)
        self.confirmed += len(self.pool)
        self.pool = {}

    def drop(self):
        self.pool = {}

    async def rpc(self, method, params):
        if method == "eth_getTransactionCount":
            self.asked = self.confirmed + (len(self.pool) if params[1] == "pending" else 0)
            return hex(self.asked)
        if method == "eth_sendRawTransaction":
            tx = "0x" + L._eth()[5].keccak(bytes.fromhex(params[0][2:])).hex()
            self.sent.append(params[0])
            self.nonces.append(self.asked)
            self.pool[tx] = self.asked
            if self.mines:
                self.mine()
            return tx
        if method == "eth_getTransactionByHash":
            if params[0] in self.mined:
                return {"hash": params[0], "nonce": hex(self.mined[params[0]]), "blockNumber": "0x10"}
            return {"hash": params[0], "nonce": hex(self.pool[params[0]]), "blockNumber": None} if params[0] in self.pool else None
        if method == "eth_getTransactionReceipt":
            return {"blockNumber": "0x10", "status": "0x1"} if params[0] in self.mined else None
        return await super().rpc(method, params)


async def pool_bot():
    bot = make_bot()
    await bot.live_prepare()
    fake = bot.live.api
    fake.positions_rows = [held(mid) for mid in (501, 502, 503)]
    fake.markets.update({str(mid): mk(mid, won=1) for mid in (501, 502, 503)})
    node = bot.live.chain = Pool(bot.live.wallet)
    said: list = []
    bot.live_notify = lambda text, key="": said.append((key, text)) or True
    return bot, node, said


async def redeem_forget_keeps_one_the_node_still_holds():
    """The third re-check of D2 (12-08): the two-hour notice said 查不到或一直在排队 → /live redeem forget. For a redeem the node
    still holds in its pool that does not help: the one sent anew is signed on the pending count — the nonce after the queued
    one's — and waits behind it; each forget one more in the queue, and the first's payout unbooked if it is mined after all
    (its note gone). The notice says so now; the command keeps a transaction the node still holds, or has mined; a first "not
    known" (the bot lets it go itself minutes later) is not told; and the notice's line leaves the check once nothing is out."""
    H = 60 * MIN
    # --- queued: told as such, kept by the command, nothing sent behind it; mined later: booked, the rest sent on the next nonces
    bot, node, said = await pool_bot()
    await bot.live_redeem(NOW)
    (note,) = [v for _, v in bot.store.items(bot.REDEEM_SENT)]
    tx = note["tx"]
    assert node.nonces == [7] and await node.lookup(tx) == "queued" and await node.lookup("0x" + "9" * 64) == "", node.nonces
    await bot.live_redeem(NOW + 2 * H + MIN)
    out = [text for key, text in said if key == "redeem:out"]
    assert len(out) == 1 and bot.live_redeem_last["held_out"], said
    for part in ("发出 2 小时了还没确认上链（节点里还在排队，没上链）", "其余 2 个可领取的持仓", "现在放掉它没用", "它上链了自动记账",
                 "到 Predict 网站上手动领取"):
        assert part in out[0], (part, out[0])
    assert "redeem forget" not in out[0] and "bscscan" not in out[0], out[0]  # (the command would not help: not offered)
    bot.market.now = NOW + 2 * H + 2 * MIN
    report = await bot.live_redeem_report(NOW + 2 * H + 2 * MIN)
    assert "节点说还在排队的放不掉（重新发的会排在它后面）" in report and "上一轮查到：节点里还在排队，没上链" in report, report
    answer = await bot.live_redeem_forget(["501"])
    assert f"市场 501 的领取交易 {tx} 还在节点里排队，没有放掉" in answer and "已放掉" not in answer, answer
    assert [v["tx"] for _, v in bot.store.items(bot.REDEEM_SENT)] == [tx], "the note stays"
    for k in list(bot.live_redeem_failed):
        bot.live_redeem_failed[k] = -1e9  # (the first round's hour over, as it is two hours on)
    await bot.live_redeem(NOW + 2 * H + 3 * MIN)
    assert node.nonces == [7] and bot.live_redeem_last["held_out"], ("nothing signed behind the queued one", node.nonces)
    assert any("还没确认上链" in line for line in bot.live_redeem_notes.values()), bot.live_redeem_notes  # (the notice's line, in the check)
    node.mine()  # mined after all
    assert await node.lookup(tx) == "mined"
    answer = await bot.live_redeem_forget(["501"])
    assert f"市场 501 的领取交易 {tx} 已经上链了，没有放掉" in answer and [v["tx"] for _, v in bot.store.items(bot.REDEEM_SENT)] == [tx], answer
    node.mines = True
    done = await bot.live_redeem(NOW + 2 * H + 4 * MIN)
    assert len(done) == 3 and done[0].startswith("💵 已领取 window 501 Up 10 份：") and done[0].endswith(tx), done  # booked by ITS hash
    assert node.nonces == [7, 8, 9] and bot.live_redeem_last["counts"] == {"redeemed": 3} and not bot.live_redeem_last["held_out"], (node.nonces, bot.live_redeem_last)
    assert not any("还没确认上链" in line for line in bot.live_redeem_notes.values()), ("the notice's line goes with its cause", bot.live_redeem_notes)
    # --- dropped by the node: the first "not known" is not told (two hours on or not); the second look lets it go, and the redeem
    # sent anew takes the dropped one's nonce
    bot, node, said = await pool_bot()
    await bot.live_redeem(NOW)
    node.drop()
    await bot.live_redeem(NOW + 2 * H + MIN)
    assert bot.live_redeem_last["held_out"] and node.nonces == [7] and not [k for k, _ in said if k == "redeem:out"], (said, node.nonces)
    for k in list(bot.live_redeem_failed):
        bot.live_redeem_failed[k] = -1e9
    await bot.live_redeem(NOW + 2 * H + MIN + bot.LIVE_REDEEM_UNKNOWN_GAP_MS)
    assert node.nonces == [7, 7] and not [k for k, _ in said if k == "redeem:out"], (node.nonces, said)
    # --- a node that cannot say (the read refused): let go on the owner's word, as before (redeem_out_is_said_and_can_be_let_go)
    bot, node, said = await pool_bot()
    await bot.live_redeem(NOW)

    async def refused(tx_hash):
        raise m.RemoteError("HTTP 403: method not allowed")
    node.lookup = refused
    answer = await bot.live_redeem_forget(["501"])
    assert "已放掉市场 501 发出后一直没确认的 1 笔领取交易" in answer and not list(bot.store.items(bot.REDEEM_SENT)), answer
    print("D2_FORGET_KEEPS_ONE_THE_NODE_STILL_HOLDS_OK")


async def redeem_out_is_said_and_can_be_let_go():
    """The second re-check of D2 (12-08): a redeem whose state the node never tells (a provider that refuses the method, a broken
    node) held every other claim for good, said in /live alone, and /live redeem forget let a market's skip marks go, not it.
    Two hours on a notice goes out (past LIVE_NOTIFY: LIVE_NOTE_MUST), naming the transaction, where to look and the command —
    /live redeem forget <市场号>, which lets such a transaction go now: the next round claims anew."""
    bot = make_bot()
    await bot.live_prepare()
    fake = bot.live.api
    fake.positions_rows = [held(mid) for mid in (501, 502, 503)]
    fake.markets.update({str(mid): mk(mid, won=1) for mid in (501, 502, 503)})

    class Blind(Node):
        async def rpc(self, method, params):
            if method == "eth_getTransactionByHash":
                raise m.RemoteError("HTTP 403: method not allowed")
            return await super().rpc(method, params)
    node = bot.live.chain = Blind(bot.live.wallet)
    said: list = []
    bot.live_notify = lambda text, key="": said.append((key, text)) or True
    await bot.live_redeem(NOW)
    assert len(node.sent) == 1, node.sent
    await bot.live_redeem(NOW + 90 * MIN)
    assert len(node.sent) == 1 and bot.live_redeem_last["held_out"] and not [k for k, _ in said if k == "redeem:out"], said
    await bot.live_redeem(NOW + 121 * MIN)
    out = [text for key, text in said if key == "redeem:out"]
    assert len(node.sent) == 1 and len(out) == 1, (len(node.sent), said)
    for part in ("发出 2 小时了还没确认上链", "HTTP 403", "其余 2 个可领取的持仓", "bscscan.com", "/live redeem forget 501"):
        assert part in out[0], (part, out[0])
    assert "redeem:out" in L.LiveBot.LIVE_NOTE_MUST
    bot.market.now = NOW + 122 * MIN
    report = await bot.live_redeem_report(NOW + 122 * MIN)
    assert "等下面那笔领取交易确认上链后再领" in report and "/live redeem forget <市场号>" in report, report
    answer = await bot.live_redeem_forget(["501"])
    assert "已放掉市场 501 发出后一直没确认的 1 笔领取交易" in answer and not list(bot.store.items(bot.REDEEM_SENT)), answer
    await bot.live_redeem(NOW + 123 * MIN)
    assert len(node.sent) == 2 and not bot.live_redeem_last.get("held_out"), (len(node.sent), bot.live_redeem_last)
    print("D2_REDEEM_OUT_IS_SAID_AND_CAN_BE_LET_GO_OK")


async def main():
    await restart_reads_back_first()
    await restart_hold_survives_a_failed_read()
    await restart_hold_keeps_an_unread_unknown_or_placing_record()
    await restart_hold_follows_a_moved_record()
    await restart_hold_bound_counts_from_the_first_list_read()
    await restart_hold_bound_counts_the_time_tried()
    await redeem_waits_for_the_one_out()
    await redeem_hold_outlasts_its_hour_while_the_node_has_it()
    await redeem_out_is_said_and_can_be_let_go()
    await redeem_forget_keeps_one_the_node_still_holds()
    await order_test_one_at_a_time()
    await unknown_withdrawn_sends_its_removal()
    await late_answer_after_release()
    await reconcile_final_row_and_hash()


asyncio.run(main())
print("AUDIT7_D_OK")
