"""Outside audits of 1.155.7 (12-04), the live side: order book-keeping, balance and allowance gates, redeem and status
(fakes only, offline)."""
import asyncio, json, pathlib, sys, time
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import types
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import rules as R

# test_trading's fakes (FakeApi, make_bot, step, hsi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, step, hsi, NOW, HSI_SLUG, world, WEI = T["make_bot"], T["step"], T["hsi"], T["NOW"], T["HSI_SLUG"], T["world"], T["WEI"]
market_json = T["market_json"]
MIN = 60_000


# -- the chain side, as tests/test_audit_redeem.py stands it in: a JSON-RPC node in miniature under the REAL Chain --
def mk(mid, won=0):
    raw = {**market_json(str(mid), status="RESOLVED" if won else "REGISTERED"), "conditionId": "0x" + f"{int(mid):064x}"}
    if won:
        raw["outcomes"] = [{**o, "status": "WON" if o["indexSet"] == won else "LOST"} for o in raw["outcomes"]]
    return raw


def held(mid, index_set=1, shares=10):
    return {"id": f"p{mid}:{index_set}", "market": {"id": int(mid), "title": f"window {mid}"},
            "outcome": {"name": "Up" if index_set == 1 else "Down", "indexSet": index_set}, "amount": str(shares * WEI)}


class RpcNode:
    """Answers by method (a value, {"error": ...}, an exception raised, or a callable of the params); logs (url, method, params)."""
    def __init__(self, **answers):
        self.answers, self.log, self.plain = dict(answers), [], None

    def __call__(self, url, payload=None, timeout=15, headers=None):
        method, params = payload["method"], payload["params"]
        self.log.append((url, method, params))
        answer = self.answers[method]
        if callable(answer):
            answer = answer(params) if answer.__code__.co_argcount == 1 else answer(url, params)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, dict) and set(answer) == {"error"}:
            return json.dumps({"jsonrpc": "2.0", "id": 1, "error": answer["error"]}).encode()
        return json.dumps({"jsonrpc": "2.0", "id": 1, "result": answer}).encode()

    def __enter__(self):
        self.plain, m._http_get = m._http_get, self
        return self

    def __exit__(self, *exc):
        m._http_get = self.plain


def keccak_of(raw_hex: str) -> str:
    return "0x" + L._eth()[5].keccak(bytes.fromhex(raw_hex.removeprefix("0x"))).hex()


def node_for(**over):
    answers = dict(eth_getTransactionCount="0x1", eth_gasPrice="0x3b9aca00", eth_estimateGas="0x30d40", eth_getBalance=hex(10 ** 17),
                   eth_call="0x" + "0" * 64, eth_sendRawTransaction=lambda params: keccak_of(params[0]),
                   eth_getTransactionReceipt={"blockNumber": "0x10", "status": "0x1", "logs": []}, eth_getTransactionByHash=None)
    answers.update(over)
    return RpcNode(**answers)


def sends(node):
    return [p[0] for _, meth, p in node.log if meth == "eth_sendRawTransaction"]


class QuickChain(L.Chain):
    RECEIPT_POLL_SECONDS = 0.01

    def __init__(self, wallet, wait_s=0.05, url="https://rpc.invalid"):
        super().__init__(url, wallet)
        self.wait_s = wait_s

    async def wait(self, tx_hash, timeout=120.0):
        return await super().wait(tx_hash, timeout=self.wait_s)


async def ready_bot(**env):
    bot = make_bot(**env)
    await bot.live_prepare()
    assert bot.live.ready, bot.live.not_ready_why
    return bot


async def stale_hash_read():
    """B P1-04: the step's sync reads a "placing" record by its hash while the express lane's placement is in flight; the
    placement answers, the order is withdrawn and removed (done) — and only then does the hash read land, with the row Predict
    served before the removal (OPEN). It used to set the ended record back to "cancelling": $ reserved again and one more
    removal at the next sync (or "unknown" with a false ❓ when the removed order read None)."""
    tid = f"{HSI_SLUG}|up|挂"

    async def run(final_none: bool):
        bot = make_bot(SIM_WAYS="maker")
        await bot.live_prepare()
        api = bot.live.api
        mk = hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)
        world["markets"] = [mk]
        await bot.live_prefetch(NOW)
        async with bot.sim_lock:
            trades, changed = bot.sim_trades(), []
            bot.sim_quote(mk, trades, NOW, changed)
            bot.sim_save(changed)
        t = bot.sim_trades()[tid]
        assert t["live"]["state"] == "pending", t["live"]["state"]
        slot, in_slot, read_out, read_go = asyncio.Event(), asyncio.Event(), asyncio.Event(), asyncio.Event()
        real_create, real_order, stale = api.create_order, api.order, {}

        async def create(body):
            in_slot.set()
            await slot.wait()
            out = await real_create(body)
            stale["row"] = dict(api.open[out["order_id"]])  # what a read served now (before the removal) answers
            return out

        async def order(oid, hash_=""):
            if not oid and not read_out.is_set():  # the sync's read by the hash: served before the removal, answered after it
                read_out.set()
                await read_go.wait()
                return dict(stale["row"])
            if final_none and oid:
                return None
            return await real_order(oid, hash_)
        api.create_order, api.order = create, order
        place = asyncio.create_task(bot.live_place(tid, t, NOW))
        await asyncio.wait_for(in_slot.wait(), 5)
        sync = asyncio.create_task(bot.live_sync_orders({tid: t}, NOW + 500))
        await asyncio.wait_for(read_out.wait(), 5)
        slot.set()
        await place
        st = t["live"]
        oid = st["order_id"]
        assert st["state"] == "open" and oid, st
        async with bot.sim_lock:
            bot.sim_withdraw(t, "测试撤单", NOW + 1_000)
            t["withdrawn"].update(rule=True)
            bot.sim_save([(tid, t)])
        await bot.live_cancel_blind(bot.live_cancels_unsent(), NOW + 1_000)
        await bot.live_fills_wait()
        # (the variant: the removed order's final record unread — its $ stays reserved until that is known, as ever)
        held = bot.live_reserved(t)
        assert st["state"] == "done" and abs(held - (55 if final_none else 0)) < 1e-9, (st["state"], held)
        removes = len([c for c in api.calls if c[0] == "remove"])
        read_go.set()
        await sync
        assert st["state"] == "done" and st["order_id"] == oid and abs(bot.live_reserved(t) - held) < 1e-9, (st["state"], bot.live_reserved(t))
        assert not any("按哈希找回" in e["what"] for e in st["events"]), st["events"]
        world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 5_000)]
        await bot.live_sync_orders({tid: t}, NOW + 5_000)
        assert len([c for c in api.calls if c[0] == "remove"]) == removes, api.calls  # no second removal
        assert st["state"] == "done" and not st.get("unknown_why") and bot.live_reserved(t) <= held, st

    await run(False)
    await run(True)


async def rule_balance_gate():
    """B P1-05 / A R06 (a): the rule taker's gate skipped a balance never read and never looked at its age — rule orders went out
    on no balance, or an hour-old one, through an RPC outage. It now applies the model trader's live_balance_gate."""
    bot = make_bot()
    await bot.live_prepare()
    await bot.live.refresh_balance()
    me = types.SimpleNamespace(owner=bot, settings=types.SimpleNamespace(mode="on"), cooling=lambda: 0.0,
                               day_pnl_now=lambda: 0.0, pending_usd=lambda: 0.0)
    gate = lambda: R.RuleTaker.block(me, 10.0, net=True)
    assert gate() == "", gate()
    saved = bot.live.balance
    bot.live.balance = None
    assert gate() == "余额尚未读到，暂不开新仓", gate()
    bot.live.balance, bot.live.balance_error = (saved[0], saved[1], time.time() - 3600), "RPC timeout"
    assert gate().startswith("余额刷新失败（RPC timeout）"), gate()
    bot.live.balance_error = ""  # an old read whose refresh did not fail (the next one is on its way) is the model's rule too
    assert gate() == "", gate()


async def model_spent_since_read():
    """B P1-05 / A R06 (d): the model trader sized its next order on the balance as read, its own fill since not taken off:
    $30 read, $29 bought, the next order sized on $30 (and refused by Predict: 余额不足, the side backed off). Now sized on $1."""
    bot = make_bot(LIVE_MAX_OPEN_USD="100", LIVE_MAX_ORDER_USD="100")
    await bot.live_prepare()
    bot.live.chain.usdt = 30 * WEI
    await bot.live.refresh_balance()
    await bot.live.market("101")
    now = bot.market.now_ms()
    bot.live.balance = (bot.live.balance[0], bot.live.balance[1], time.time() - 5)  # read five seconds ago
    mk = hsi(0.70, [("0.47", "300")], [("0.55", "400")], now)
    filled = lambda at: {"market": "other-market", "side": "up", "maker": True, "status": "filled", "price": 0.5, "order": 58.0,
                         "shares": 58.0, "filled": at, "fills": [{"at": at, "shares": 58.0}],
                         "live": {"state": "done", "order_id": "77", "want": {"shares": 58.0}, "events": [{"at": at}]}}
    before = {"other|up|挂": filled(now - 60_000)}  # in the balance already
    assert abs(bot.live_fit_shares(before, 0.5) - 60.0) < 1e-9, bot.live_fit_shares(before, 0.5)
    assert bot.live_room(before, mk, "up", 0.5, 20) == "", bot.live_room(before, mk, "up", 0.5, 20)
    after = {"other|up|挂": filled(now - 1_000)}  # recorded after the read: $29 of the $30 spent
    assert abs(bot.live_fit_shares(after, 0.5) - 2.0) < 1e-9, bot.live_fit_shares(after, 0.5)  # $1 at 50¢
    why = bot.live_room(after, mk, "up", 0.5, 20)
    assert why == "USDT 余额 $30.00，读到之后本策略又成交了 $29.00，剩下的 $1.00 不足本单 $10.00", why
    pending = {"market": HSI_SLUG, "side": "up", "maker": True, "price": 0.5, "order": 20.0, "settle": None, "key": "HSI",
               "live": {"state": "pending", "want": {"shares": 20.0}, "events": [{"at": now}]}}
    assert bot.live_send_block(pending, after, now) == why, bot.live_send_block(pending, after, now)
    assert bot.live_send_block(pending, before, now) == "", bot.live_send_block(pending, before, now)
    bot.live.chain.usdt = 1 * WEI
    await bot.live.refresh_balance()  # the next read has it: the fill is in the figure, not taken off twice
    assert abs(bot.live_fit_shares(after, 0.5) - 2.0) < 1e-9, bot.live_fit_shares(after, 0.5)


async def redeem_unknown_known_unknown():
    """A §4: a sent redeem an hour old, unknown to the node (marked), then known again (still in its pool), then unknown once more
    five minutes on: the mark used to stay through the "known", the two "unknown" read as two in a row and the note was let go —
    a second redeem sent beside the first. A "known" now ends the run: the next "unknown" is the first again."""
    bot = await ready_bot()
    fake = bot.live.api
    fake.positions_rows, fake.markets["903"] = [held(903)], mk(903, won=1)
    bot.live.chain = QuickChain(bot.live.wallet)
    with node_for(eth_getTransactionReceipt=None) as node:
        await bot.live_redeem(NOW)
        old = keccak_of(sends(node)[0])
        bot.live_redeem_failed.clear()
        t0 = NOW + 61 * MIN
        await bot.live_redeem(t0)  # an hour on, unknown to the node: marked
        assert bot.store.get("live:redeem-sent:903:1")["unknown_at"] == t0
        node.answers["eth_getTransactionByHash"] = {"hash": old}
        await bot.live_redeem(t0 + 200_000)  # known again: the mark is gone
        assert "unknown_at" not in bot.store.get("live:redeem-sent:903:1"), bot.store.get("live:redeem-sent:903:1")
        node.answers["eth_getTransactionByHash"] = None
        node.answers["eth_getTransactionCount"] = "0x2"
        bot.live_redeem_failed.clear()
        await bot.live_redeem(t0 + 350_000)  # unknown: the first of a new run — nothing let go, nothing sent
        note = bot.store.get("live:redeem-sent:903:1")
        assert note["tx"] == old and note["unknown_at"] == t0 + 350_000 and len(sends(node)) == 1, (note, len(sends(node)))
        bot.live_redeem_failed.clear()
        await bot.live_redeem(t0 + 350_000 + bot.LIVE_REDEEM_UNKNOWN_GAP_MS)  # the second, the gap apart: let go, redeemed again
        assert len(sends(node)) == 2, len(sends(node))


def rules_cleanup_keeps_total():
    """A §4 cards (b10 3c): the rule taker's KEEP_DAYS cleanup deleted its finished windows and the review page's 累计 · 真实
    (tile_money over what is left) dropped their P&L with them: −$2 one day, −$50 the next, nothing traded. The real settled
    ones now go into a stored running total in the same store transaction, and tile_money adds it."""
    import hashlib
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "STATE_DB": ":memory:", "LIVE": "on", "PREDICT_PRIVATE_KEY": "a" * 64,
                             "RULE_TAKER": "on", "RULE_FAST_HOURS": "off"})
    clock = types.SimpleNamespace(ms=NOW)
    wallet = types.SimpleNamespace(maker="0x" + "1" * 40, sign_order=lambda order, *flags: ("0x" + hashlib.sha256(json.dumps(order, sort_keys=True).encode()).hexdigest(), "0xsig"))
    owner = types.SimpleNamespace(
        config=cfg, market=types.SimpleNamespace(now_ms=lambda: clock.ms), stopping=asyncio.Event(), store=m.Store(":memory:"),
        live=types.SimpleNamespace(wallet=wallet, chain=types.SimpleNamespace(), ready=True, not_ready_why="",
                                   api=types.SimpleNamespace(blocked_until=0.0), usd=lambda: 1000.0),
        live_paused=lambda: "", live_killed=lambda: "", sim_trades=lambda: {}, live_daily_pnl=lambda trades, now: 0.0,
        preopen_pnl=lambda: 0.0, live_loss_floor=lambda cap: -cap, live_notify=lambda text, key="": None, live_redeem_soon=lambda mid="": None)
    taker = R.RuleTaker(owner)

    def rec(slug, start, pnl, mode="on", shares=10.0, avg=0.6):
        out = {"slug": slug, "rule": R.RULES[0].key, "mode": mode, "name": f"黄金 {slug}", "side": "up", "start_ms": start,
               "orders": [{"filled": shares, "avg": avg, "state": "final"}], "result": "", "pnl": pnl}
        if pnl is not None:
            out.update(result="up" if pnl > 0 else "down", settled_ms=start + 900_000, settled_day=R.day_of(start + 900_000))
        return out
    old, recent = NOW - (R.KEEP_DAYS + 2) * m.DAY_MS, NOW - 3_600_000
    recs = {"a": rec("a", old, 4.0), "b": rec("b", old + 1, -6.0), "p": rec("paper:p", old, 9.0, mode="paper"), "z": rec("z", old, None, shares=0.0),
            "c": rec("c", recent, -2.0)}
    for key, r in recs.items():
        owner.store.put(R.PREFIX + key, r)
    taker.recs = {k: dict(v) for k, v in recs.items()}
    before = R.tile_money(taker.recs, NOW, owner.store.get(R.PRUNED_KEY))
    assert before["total"] == {"settled": 3, "wins": 1, "losses": 2, "ties": 0, "pnl": -4.0, "cost": 18.0}, before["total"]
    taker.plan(NOW)
    owner.store.flush()
    assert sorted(taker.recs) == ["c"] and sorted(R.records(owner.store)) == ["c"], sorted(taker.recs)  # the old ones deleted, as before
    kept = owner.store.get(R.PRUNED_KEY)
    assert kept == {"settled": 2, "wins": 1, "losses": 1, "ties": 0, "pnl": -2.0, "cost": 12.0}, kept  # (paper and unfilled not in it)
    after = R.tile_money(taker.recs, NOW, kept)
    assert after["total"] == before["total"] and after["today"] == before["today"] and after["week"] == before["week"], (before, after)
    # a later cleanup adds to it; with every record gone the tiles still say what was settled
    taker.recs["c"]["start_ms"] = old
    taker.plan(NOW)
    owner.store.flush()
    assert owner.store.get(R.PRUNED_KEY) == {"settled": 3, "wins": 1, "losses": 2, "ties": 0, "pnl": -4.0, "cost": 18.0}
    last = R.tile_money(taker.recs, NOW, owner.store.get(R.PRUNED_KEY))
    assert last is not None and last["total"] == before["total"] and last["open"] == 0, last
    assert R.tile_money({}, NOW, None) is None and R.tile_money({}, NOW, {"settled": 0}) is None
    taker.plan(NOW)  # nothing more to clean: the total stays as it is
    assert owner.store.get(R.PRUNED_KEY)["settled"] == 3


async def allowance_figure():
    """A §4 allowance: the allowance was a yes / no at $100 (refresh_approvals) — $80 refused a $10 order as "未授权", $100 let a
    $120 one through for Predict to refuse. live_room compares the figure with this order and the trader's orders on that
    exchange that may still fill."""
    bot = make_bot(LIVE_MAX_OPEN_USD="1000", LIVE_MAX_ORDER_USD="500")
    await bot.live_prepare()
    await bot.live.market("101")
    now = bot.market.now_ms()
    mk = hsi(0.70, [("0.47", "300")], [("0.55", "400")], now)
    bot.live.chain.allow = 100 * WEI
    await bot.live.refresh_approvals()
    assert bot.live.approvals["CTF_EXCHANGE"] is True  # (the page's ✓ as before: ≥ $100)
    why = bot.live_room({}, mk, "up", 0.6, 200)
    assert why == "交易所的 USDT 授权额度只有 $100.00，不够本单 $120.00（python main.py --approve 授权为不限额度）", why
    assert bot.live_room({}, mk, "up", 0.6, 150) == ""  # $90 fits
    resting = {"other|up|挂": {"market": "other-market", "side": "up", "maker": True, "status": "resting", "price": 0.5, "order": 120.0,
                               "shares": 0.0, "live": {"state": "open", "order_id": "77", "want": {"shares": 120.0, "neg_risk": False,
                                                                                                    "yield_bearing": False}, "events": [{"at": now}]}}}
    why = bot.live_room(resting, mk, "up", 0.6, 100)
    assert why == ("交易所的 USDT 授权额度只有 $100.00，不够本单 $60.00 和这个交易所上还可能成交的挂单 $60.00 合计 $120.00"
                   "（python main.py --approve 授权为不限额度）"), why
    resting["other|up|挂"]["live"]["want"]["neg_risk"] = True  # on the other exchange: its own allowance
    assert bot.live_room(resting, mk, "up", 0.6, 100) == ""
    bot.live.chain.allow = 80 * WEI
    await bot.live.refresh_approvals()
    assert bot.live.approvals["CTF_EXCHANGE"] is False and bot.live_room({}, mk, "up", 0.5, 20) == ""  # $80 covers a $10 order
    bot.live.chain.allow = 0
    await bot.live.refresh_approvals()
    assert bot.live_room({}, mk, "up", 0.5, 20) == "未授权交易所使用 USDT（python main.py --approve）"


async def pause_and_others_open():
    """A §4 4a / 4b: the pause reply said "已有挂单保留" for every path — the pre-open mode withdraws its pairs on a pause, and the
    rule taker sends nothing new; the status payload names the other paths' orders believed still resting (others_open)."""
    bot = make_bot()
    await bot.live_prepare()
    now = bot.market.now_ms()
    text = await bot.live_action("pause", ["x"], now)
    assert text == "⏸ 真实交易已暂停（x）：不再开新仓；原策略已有的挂单保留，/live cancel all 可撤。/live resume 恢复。", text
    # neither runs here: left out, nothing said of them (the review after the merge: None — "预挂的挂单数没读到" in every stop's answer)...
    assert bot.live_status(now)["others_open"] == {}, bot.live_status(now)["others_open"]
    bot.preopen_left_misses = 1  # ...but the pre-open mode off with its file unread: orders of an earlier run may rest — not known
    assert bot.live_others_open(now) == {"preopen": None}, bot.live_others_open(now)
    del bot.preopen_left_misses
    await bot.live_action("resume", [], now)
    pair = lambda states, exp: {"start_ms": now + 120_000, "expires": exp // 1000, "orders": {k: {"state": v} for k, v in states.items()}}
    pairs = [pair({"up": "open", "down": "placing"}, now + 60_000), pair({"up": "final", "down": "unknown"}, now + 60_000),
             pair({"up": "open", "down": "open"}, now - 1_000), {**pair({"up": "open"}, now + 60_000), "accounted": True}]
    rules_recs = {"w1": {"mode": "on", "orders": [{"state": "open"}, {"state": "final"}, {"state": "cancelling", "removed": now},
                                                  {"state": "closing"}, {"state": "open", "paper": True}]},
                  "paper:w1": {"mode": "paper", "orders": [{"state": "open"}]}, "w2": {"mode": "on", "orders": [{"state": "unknown"}]}}
    bot.preopen = types.SimpleNamespace(ledger=types.SimpleNamespace(pending=lambda: pairs))
    bot.rules = types.SimpleNamespace(recs=rules_recs, settings=types.SimpleNamespace(mode="on"))
    try:
        assert bot.live_others_open(now) == {"preopen": 3, "rules": 2}, bot.live_others_open(now)
        text = await bot.live_action("pause", ["x"], now)
        assert text == ("⏸ 真实交易已暂停（x）：不再开新仓；原策略已有的挂单保留，/live cancel all 可撤；开盘前双边预挂撤掉挂着的单（恢复后重新报价）；"
                        "规则吃单不再下单（它的单没成交的部分照常几秒内撤掉）。/live resume 恢复。"), text
        bot.rules.settings.mode = "paper"  # (a taker that sends no real order: nothing said of it)
        assert "规则吃单" not in await bot.live_action("pause", ["x"], now)
        bot.preopen.ledger.pending = lambda: 1 / 0  # a ledger that cannot be read: unknown, not 0
        assert bot.live_others_open(now)["preopen"] is None
    finally:
        bot.preopen, bot.rules = None, None


async def test_verdict_and_leftovers():
    """A §4 4c: the control page's verdict on /live test read the first line alone ("🧪 挂单测试 …"): a placement Predict refused,
    or a cancel that failed with the order still OPEN, came back ok. A §4 single recovery slot: the next test overwrote
    "live:test", and with it the only hash of an order not known off the book; such tests are now kept by hash and looked up
    (withdrawn when still open) before the next one."""
    bot = make_bot(LIVE="pause")
    await bot.live_prepare()
    fake = bot.live.api
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
    got = await bot.live_control("test", {})
    assert got["ok"] and "3/4 撤单：已撤" in got["message"] and "⚠️" not in got["message"], got
    assert not bot.store.get(bot.LIVE_TEST_OPEN)  # nothing left behind: nothing kept (1.155.14, D3: {} — the hash is written there before the request)
    # refused: "1/4 下单失败" on the second line — not ok
    fake.fail_create = "HTTP 400: order value below minimum"
    got = await bot.live_control("test", {})
    assert not got["ok"] and "1/4 下单失败" in got["message"], got
    fake.fail_create = None
    # the cancel fails and the order still reads OPEN: not ok, said, and kept by its hash
    real_remove = fake.remove_orders

    async def refuse(ids):
        raise m.RemoteError("HTTP 500: server error")
    fake.remove_orders = refuse
    got = await bot.live_control("test", {})
    first = bot.store.get("live:test")
    assert not got["ok"] and "3/4 撤单失败：HTTP 500" in got["message"] and "4/4 最终状态：OPEN" in got["message"], got
    assert f"⚠️ 没能确认测试单 #{first['order_id']} 已经撤掉" in got["message"] and first["order_id"] in fake.open, got
    assert list(bot.store.get(bot.LIVE_TEST_OPEN)) == [first["hash"].lower()], bot.store.get(bot.LIVE_TEST_OPEN)
    # the next test (Telegram's /live test alike): the first order is looked up by its hash and withdrawn before the new one goes out
    fake.remove_orders = real_remove
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 60_000)]
    text = await bot.live_action("test", [], NOW + 60_000)
    assert f"之前的测试单（" in text and f"#{first['order_id']}）还挂着：已撤掉" in text and first["order_id"] not in fake.open, text
    assert bot.store.get("live:test")["hash"] != first["hash"] and bot.store.get(bot.LIVE_TEST_OPEN) == {}, bot.store.get(bot.LIVE_TEST_OPEN)
    # one whose read keeps failing stays kept; past its signed expiry it is dropped unread
    fake.remove_orders = refuse
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 120_000)]
    assert "⚠️ 没能确认测试单" in await bot.live_action("test", [], NOW + 120_000)
    fake.remove_orders = real_remove
    kept = bot.store.get(bot.LIVE_TEST_OPEN)
    assert len(kept) == 1, kept
    real_order = fake.order

    async def broken(oid, hash_=""):
        raise m.RemoteError("HTTP 502: bad gateway")
    fake.order = broken
    lines = await bot.live_test_leftovers(NOW + 180_000)
    assert len(lines) == 1 and "查询失败（HTTP 502: bad gateway）" in lines[0] and bot.store.get(bot.LIVE_TEST_OPEN) == kept, lines
    # the review after the merge: a clean test beside that earlier one, whose lookup fails — its own steps decide (they did not:
    # the leftover's 查询失败 line failed it)
    (old_hash,) = kept

    async def flaky(oid, hash_=""):  # the earlier test's lookup alone fails
        if hash_ and hash_.lower() == old_hash:
            raise m.RemoteError("HTTP 502: bad gateway")
        return await real_order(oid, hash_)
    fake.order = flaky
    world["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 180_000)]
    got = await bot.live_control("test", {})
    assert got["ok"] and "查询失败（HTTP 502: bad gateway）" in got["message"] and "3/4 撤单：已撤" in got["message"], got
    assert not bot.live_test_failed and list(bot.store.get(bot.LIVE_TEST_OPEN)) == [old_hash], bot.store.get(bot.LIVE_TEST_OPEN)
    fake.order = broken
    assert await bot.live_test_leftovers(NOW + 120_000 + 600_000 + bot.LIVE_TEST_MARGIN_MS + 1_000) == [] and bot.store.get(bot.LIVE_TEST_OPEN) == {}
    fake.order = real_order


async def wallet_switch_warned():
    """A R15 / B: the same database under another key mixes the two wallets (today's P&L for the loss stop, the redeem marks — a
    known limitation). The account is remembered at the start; another one is warned of (start notice / reply lines, the
    page's errors), once; nothing else changes."""
    bot = make_bot()
    first = await bot.live_prepare()
    maker = bot.live.wallet.maker
    assert bot.store.get("live:wallet")["maker"] == maker and not any("换了钱包" in x for x in first), first
    assert not any("换了钱包" in x for x in await bot.live_prepare())  # the same one: nothing said
    other = "0x" + "9" * 40
    bot.store.put("live:wallet", {"maker": other, "at": NOW})  # as the database a different key traded on
    lines = await bot.live_prepare()
    warn = [x for x in lines if "换了钱包" in x]
    assert len(warn) == 1 and warn[0].startswith("⚠️ 换了钱包：这个数据库之前用的是 0x9999…9999，现在是 ") and "不分钱包" in warn[0], lines
    assert any("换了钱包" in e for e in bot.live_errors) and bot.store.get("live:wallet") == {"maker": maker, "at": NOW, "before": other}
    assert not any("换了钱包" in x for x in await bot.live_prepare())  # told once
    assert bot.live.ready


async def rpc_nodes_and_gas_cap():
    """B P1-06 (2) / (3): BSC_RPC_URL lists several nodes — a read whose request fails goes to the next node (the one that
    answered asked first from then on), a node's own error answer is no reason to; every call of one transaction goes to one
    node. And a redeem is not signed while the node's gas price is above LIVE_REDEEM_MAX_GWEI: the round leaves it 可领取 with
    a ⛽ note, the next round looks again."""
    assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "x", "BSC_RPC_URL": "https://a.example, https://b.example/"}).live_rpc
    try:
        m.Config.from_env({"TELEGRAM_BOT_TOKEN": "x", "BSC_RPC_URL": "https://a.example,ftp://b.example"})
        raise AssertionError("a node that is no http(s) address is refused")
    except ValueError as error:
        assert "BSC_RPC_URL" in str(error), error
    assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "x"}).live_redeem_max_gwei == 10.0
    bot = await ready_bot()
    a, b = "https://a.invalid", "https://b.invalid"
    chain = QuickChain(bot.live.wallet, url=f"{a}, {b}/")
    assert chain.nodes == [a, b] and chain.rpc_url == a
    down = lambda url, params: m.RemoteError("网络错误 (TimeoutError: timed out)") if url == a else hex(5 * 10 ** 18)
    with node_for(eth_getBalance=down) as node:
        assert await chain.bnb_balance() == 5 * 10 ** 18 and chain.good == b
        assert [u for u, meth, _ in node.log] == [a, b], node.log
        assert await chain.bnb_balance() == 5 * 10 ** 18 and [u for u, meth, _ in node.log][2:] == [b]  # the one that answered, first
    refused = lambda url, params: {"error": {"code": -32000, "message": "execution reverted"}}
    with node_for(eth_call=refused) as node:
        try:
            await chain.usdt_balance()
            raise AssertionError("an error answer is raised")
        except L.RpcRefused:
            pass
        assert [u for u, meth, _ in node.log] == [b], node.log  # an answer: not asked of another node
    # a transaction: nonce, gas price, estimate and broadcast on one node — a failure there is "not sent", never the other node
    usdt = L.ADDRESSES[56]["USDT"]
    with node_for() as node:
        await chain.send(usdt, b"\xaa\xbb")
        assert {u for u, meth, _ in node.log} == {b}, node.log
    broken = lambda url, params: m.RemoteError("HTTP 502: bad gateway") if url == b else "0x30d40"
    with node_for(eth_estimateGas=broken) as node:
        try:
            await chain.send(usdt, b"\xaa\xbb")
            raise AssertionError("not sent")
        except L.TxNotSent:
            pass
        assert {u for u, meth, _ in node.log} == {b} and not any(meth == "eth_sendRawTransaction" for _, meth, _ in node.log), node.log
    # the gas cap: a node at 20 gwei with the cap at 10 — nothing signed, nothing noted
    chain.redeem_max_gas = 10 * 10 ** 9
    notes = []

    async def note(tx):
        notes.append(tx)
    with node_for(eth_gasPrice=hex(20 * 10 ** 9)) as node:
        try:
            await chain.redeem("0x" + "0" * 63 + "1", 1, 10 * WEI, False, False, sent=note)
            raise AssertionError("not sent above the cap")
        except L.GasPriceHigh as error:
            assert "20 gwei 高于上限 LIVE_REDEEM_MAX_GWEI 10 gwei" in str(error), error
        assert not notes and not sends(node)
    # the redeem round: the winner 可领取 under the ⛽ note, no back-off; the next round at 1 gwei redeems it
    bot = await ready_bot(LIVE_REDEEM_MAX_GWEI="10")
    fake = bot.live.api
    fake.positions_rows, fake.markets["905"] = [held(905)], mk(905, won=1)
    bot.live.chain = QuickChain(bot.live.wallet)
    with node_for(eth_gasPrice=hex(20 * 10 ** 9)) as node:
        assert await bot.live_redeem(NOW) == [] and not sends(node)
    last = bot.live_redeem_last
    assert last["counts"] == {"claimable": 1} and "LIVE_REDEEM_MAX_GWEI" in last["gas_high"], last
    assert any("⛽ 节点报的 gas 价格 20 gwei" in e and "这一轮先不领，下一轮再看" in e for e in bot.live_errors), bot.live_errors
    assert "这一轮先不发" in bot.live_redeem_summary(last) and bot.store.get("live:redeem-sent:905:1") is None
    with node_for(eth_gasPrice=hex(10 ** 9)) as node:
        done = await bot.live_redeem(NOW + 10 * MIN)
    assert len(sends(node)) == 1 and len(done) == 1 and done[0].startswith("💵 已领取 window 905"), done


async def preopen_adoption_undo():
    """A R03: the account holds 20 on 恒生 涨 = 10 of the pre-open mode (read, in its ledger) + 10 of the model's maker #101,
    withdrawn, its own record lagging at 0. The positions check books the 10 onto #101; the undo check, ten minutes on, counted
    the pre-open's 10 — already taken out of what was booked — again and undid #101's own fill for good (its record, read once
    it caught up, was never read again). The undo now counts only pre-open fills read since the adoption, undoes a part when
    they reach no further, and an undone record's own record is still read. The re-price took the position's 52¢ average
    with the pre-open's 49¢ shares in it: #101 at 52¢, not its 55¢."""
    import preopen as P
    req = lambda *args: m.Request("/live", list(args), 1, 0, 1)
    card = lambda at: hsi(0.70, [("0.55", "300")], [("0.58", "400")], at)

    def rec_of(bot):
        return next((k, t) for k, t in bot.sim_trades().items() if t["live"].get("order_id") == "101")

    async def setup(po_filled):
        bot = make_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on", SIM_WAYS="maker")
        await bot.live_prepare()
        fake = bot.live.api
        await bot.live_prefetch(NOW)
        await step(bot, NOW, card(NOW))
        assert "Predict 确认撤掉 1 笔" in await bot.cmd_live(req("cancel", "all"))
        _, gone = rec_of(bot)
        want = gone["live"]["want"]
        k = ("101", int(want["index_set"]))
        pair = {"slug": "w1", "key": "HSI", "name": "恒生指数 10:00–10:15", "market_id": "101", "start_ms": NOW + 600_000, "price": "0.49",
                "shares": "10", "phase": "closed", "orders": {"up": {"state": "final", "filled": po_filled, "index_set": k[1], "hash": "0xp", "id": "p1"}}}
        bot.preopen = types.SimpleNamespace(alive=True, risk=lambda: 0.0, daily_pnl=lambda: 0.0, ledger=types.SimpleNamespace(rows={"w1": pair}),
                                            unmanaged_rows=lambda rows: [r for r in rows if str(r.get("id")) != "p1"],
                                            filled_by_outcome=lambda days=30: P.fills_by_outcome([pair], NOW, days),
                                            unverified_outcomes=lambda days=3: P.unverified_outcomes([pair], NOW, days))
        fake.positions_rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数"},
                                "outcome": {"name": want["outcome"], "indexSet": k[1], "onChainId": want["token"]},
                                "amount": str(20 * WEI), "avgPrice": "0.52", "lastTradeAt": NOW - 500}]
        at = NOW + 70_000
        await step(bot, at, card(at))
        _, t = rec_of(bot)
        return bot, fake, pair, t, int(t["live"]["adopted"]["at"])

    async def later(bot, fake, adopted_at, minutes, record=None):
        if record is not None:
            fake.closed["101"]["amountFilled"] = str(int(record * WEI))
        for n in minutes:
            at = adopted_at + n * 60_000
            await step(bot, at, card(at))
        return rec_of(bot)[1]

    try:
        # (a) the pre-open's 10 read before the adoption: #101 keeps its 10, at 55¢ (52¢ less the pre-open's 10 at 49¢)
        bot, fake, pair, t, adopted_at = await setup(10.0)
        assert t["shares"] == 10.0 and abs(t["price"] - 0.55) < 1e-9 and t["live"]["adopted"]["po"] == 10.0, (t["shares"], t["price"], t["live"]["adopted"])
        t = await later(bot, fake, adopted_at, (11, 12))
        assert t["shares"] == 10.0 and not t["live"].get("adopt_undone") and not t["live"]["adopted"].get("undone"), t["live"]
        t = await later(bot, fake, adopted_at, (13, 30), record=10.0)
        assert t["shares"] == 10.0 and bot.live_unrecorded_positions() == [] and t["shares"] + sum(bot.side_filled().values()) == 20.0
        # (b) the pre-open's 10 read only after the adoption (it booked all 20): 10 of them undone — the rest stands
        bot, fake, pair, t, adopted_at = await setup(0.0)
        assert t["shares"] == 20.0 and t["live"]["adopted"]["po"] == 0.0, t["shares"]
        pair["orders"]["up"]["filled"] = 10.0  # the ledger reads its fill
        t = await later(bot, fake, adopted_at, (11,))
        assert t["shares"] == 10.0 and t["live"]["adopted"]["undone"] == {"at": adopted_at + 11 * 60_000, "shares": 10.0, "part": True}, t["live"]["adopted"]
        assert t["live"].get("adopt_undone") and sum(float(f["shares"]) for f in t["fills"]) == 10.0 and t["status"] == "filled", t
        assert "补记部分撤销" in t["live"]["events"][-1]["what"] and bot.live_unrecorded_positions() == [], t["live"]["events"][-1]
        # (c) an adoption from before this fix (no "po"): undone whole as before — and once #101's own record shows its 10,
        #     read again (no longer never), booked back
        bot, fake, pair, t, adopted_at = await setup(10.0)
        del t["live"]["adopted"]["po"]
        epoch = bot.__dict__.get("live_pnl_epoch", 0)
        t = await later(bot, fake, adopted_at, (11,))
        assert t["shares"] == 0.0 and t["live"].get("adopt_undone"), t["shares"]
        # 1.155.18 (the sixth outside audit, P3-02): the day's figure moved — the rule taker's kept sum made afresh (live_pnl_epoch)
        assert bot.__dict__.get("live_pnl_epoch", 0) > epoch, epoch
        t = await later(bot, fake, adopted_at, (13,), record=10.0)
        assert t["shares"] == 10.0 and bot.live_unrecorded_positions() == [], (t["shares"], t["live"]["events"][-2:])
        assert any("结束后再读订单记录，读到成交 10 份" in e["what"] for e in t["live"]["events"]), t["live"]["events"][-3:]
    finally:
        bot.preopen = None


async def late_average_fee():
    """A R13 = B P3-01 (1): (ex 1) a taker's fills read with no average (costed at its limit), settled before the minute's
    positions trim — the fee taken in shares at the LIMIT — and the real average read after: the price alone was replaced
    (50 at 50¢ booked 49.89 held, $25.44, +$24.45 for 49 held, $25.00, +$24.00). (1a) the same average after the trim: the
    average plus the fee a share, $29.99 for $30.00. (ex 2) shares booked from the holding (net of the fee), then the order's
    own record (gross): the fee's shares booked as one more fill, the fee never taken (+$24.50 for +$24.00, +$49 for +$48)."""
    tid = f"{HSI_SLUG}|up|吃"
    pnl = L.LiveBot.live_settled_pnl

    def row(shares, status="CANCELLED", price=None, order=100.0):
        return {"id": "x", "status": status, "amount": str(int(order * WEI)), "amountFilled": str(int(shares * WEI)),
                **({"averagePrice": str(price)} if price is not None else {})}

    def holding(bot, t, shares):
        want = t["live"]["want"]
        bot.live.api.positions_rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数"},
                                        "outcome": {"name": want["outcome"], "indexSet": want["index_set"], "onChainId": want["token"]},
                                        "amount": str(int(shares * WEI))}]

    async def positions_checks(bot, at):
        for n in (0, 1):  # the same shortfall on two looks a minute apart
            bot.live_late_checked = 0
            await bot.live_late_fills(at + n * 61_000)

    async def taker(fair=0.70, ask="0.50", limit=None):
        card = hsi(fair, [("0.45", "300")], [(ask, "400")], NOW)
        bot = make_bot(SIM_WAYS="taker")
        await bot.live_prepare()
        world["markets"] = [card]
        await bot.live_prefetch(NOW)
        await step(bot, NOW, card)
        t = bot.sim_trades()[tid]
        assert t["live"]["state"] == "open" and t["order"] == 100.0, t["live"]
        if limit is not None:
            t["live"]["want"].update(limit=limit, cap=limit)
        return bot, t

    def close(a, b, eps=1e-6):
        return abs(a - b) < eps

    # (ex 1) read with no average, settled at the limit's fee, the average read after
    for limit, ask, fair, avg, held_true, win in ((0.90, "0.50", 0.70, 0.50, 49.0, 24.0), (None, "0.65", 0.85, 0.60, 50 - 50 * 0.008 / 0.6, 19.333333)):
        for up in (1.0, 0.0):
            bot, t = await taker(fair, ask, limit)
            bot.live_apply(tid, t, row(50, status="OPEN"), None, NOW + 2_000)
            bot.sim_settle(t, up, "收盘", NOW + 10_000, "本地预结算")
            assert float(t["fee_shares"]) > 0 and t["fee_calc"]["avg"] == t["live"]["want"]["limit"], t.get("fee_calc")
            bot.live_finish(tid, t, row(50, price=avg), None, NOW + 20_000)
            assert close(t["shares"], held_true) and close(t["price"] * t["shares"], avg * 50), (limit, t["shares"], t["price"] * t["shares"])
            assert close(pnl(t), win if up else -avg * 50), (limit, up, pnl(t))
            assert "结算时按" in t["live"]["events"][-1]["what"] or "结算时按" in t["live"]["events"][-2]["what"], t["live"]["events"][-2:]
    # (the average read with more shares: the settlement's cut at the limit and the new shares' fee, both at the average)
    bot, t = await taker(0.70, "0.50", 0.90)
    bot.live_apply(tid, t, row(50, status="OPEN"), None, NOW + 2_000)
    bot.sim_settle(t, 1.0, "收盘", NOW + 10_000, "本地预结算")
    bot.live_finish(tid, t, row(80, price=0.50), None, NOW + 20_000)
    assert close(t["shares"], 78.4) and close(t["price"] * t["shares"], 40.0) and close(pnl(t), 38.4), (t["shares"], pnl(t))
    # (limit == the average: as before)
    bot, t = await taker()
    bot.live_apply(tid, t, row(50, status="OPEN"), None, NOW + 2_000)
    bot.sim_settle(t, 1.0, "收盘", NOW + 10_000, "本地预结算")
    bot.live_finish(tid, t, row(50, price=0.50), None, NOW + 20_000)
    assert t["shares"] == 49.0 and close(pnl(t), 24.0), (t["shares"], pnl(t))
    # (1a) the positions trim first (the fee at the real 60¢), the average read after: $30.00 over the 49.33 held
    bot, t = await taker(0.85, "0.65")
    bot.live_finish(tid, t, row(50), None, NOW + 5_000)
    bot.sim_save([(tid, t)])
    holding(bot, t, 50 - 50 * m.taker_fee(0.60, 200) / 0.60)
    await positions_checks(bot, NOW + 120_000)
    assert close(t["shares"], 49.333333) and float(t["fee_shares"]) > 0, t["shares"]
    bot.live_apply(tid, t, row(50, price=0.60), None, NOW + 400_000)
    assert close(t["price"], 0.608108) and close(t["price"] * t["shares"], 30.0, 1e-4), (t["price"], t["price"] * t["shares"])

    # (ex 2) 49 adopted from the holding (50 bought at 50¢), then the order's own record read
    async def adopted(settle_first=False):
        bot, t = await taker()
        bot.live_finish(tid, t, row(0), None, NOW + 5_000)  # its record lagging: 0 filled
        bot.live_save(tid, t)
        holding(bot, t, 49.0)
        bot.live_late_checked = 0
        await bot.live_late_fills(NOW + 5_000 + 11 * MIN)
        key, t = next((k, x) for k, x in bot.sim_trades().items() if x["live"].get("order_id") == t["live"]["order_id"])
        assert t["shares"] == 49.0 and bot.live_from_holding(t) and t["live"]["adopted"]["guess"], t["live"].get("adopted")
        if settle_first:
            bot.sim_settle(t, 1.0, "收盘", NOW + 20 * MIN, "本地预结算")
            assert t["shares"] == 49.0 and "fee_calc" not in t, t  # (net of the fee already: not cut)
        return bot, key, t

    # (i) settled before any trim
    bot, key, t = await adopted()
    bot.live_apply(key, t, row(50, price=0.50), None, NOW + 30 * MIN)
    assert t["shares"] == 50.0 and not bot.live_from_holding(t) and t["live"]["own_read"] == NOW + 30 * MIN, t["shares"]
    assert t["live"]["adopted"]["guess"] is False and t["live"]["adopted_price_fixed"] and sum(f["shares"] for f in t["fills"]) == 50.0, t["live"]["adopted"]
    bot.sim_settle(t, 1.0, "收盘", NOW + 31 * MIN, "本地预结算")
    assert t["shares"] == 49.0 and close(t["price"] * t["shares"], 25.0) and close(pnl(t), 24.0), (t["shares"], pnl(t))
    # (ii) the positions trim first (the account: 49), then settled
    bot, key, t = await adopted()
    bot.live_apply(key, t, row(50, price=0.50), None, NOW + 30 * MIN)
    bot.live_save(key, t)
    holding(bot, t, 49.0)
    await positions_checks(bot, NOW + 32 * MIN)
    assert t["shares"] == 49.0 and close(t["price"] * t["shares"], 25.0, 1e-4), (t["shares"], t["price"] * t["shares"])
    bot.sim_settle(t, 1.0, "收盘", NOW + 40 * MIN, "本地预结算")
    assert close(pnl(t), 24.0, 1e-4), pnl(t)
    # (iii) settled while booked from the holding, the own record read after: the fee taken then (nothing trims a settled record)
    bot, key, t = await adopted(settle_first=True)
    bot.live_apply(key, t, row(50, price=0.50), None, NOW + 30 * MIN)
    assert t["shares"] == 49.0 and close(t["price"] * t["shares"], 25.0) and close(pnl(t), 24.0), (t["shares"], pnl(t))
    # (the auditor's shape) 49 adopted, the record then states 100 bought (the order went on filling): +$48, not +$49
    bot, key, t = await adopted()
    bot.live_apply(key, t, row(100, status="FILLED", price=0.50), None, NOW + 30 * MIN)
    bot.sim_settle(t, 1.0, "收盘", NOW + 31 * MIN, "本地预结算")
    assert t["shares"] == 98.0 and close(t["price"] * t["shares"], 50.0) and close(pnl(t), 48.0), (t["shares"], pnl(t))
    # a record booked from its own record is no rebase: the same read of an ordinary taker (no holding) as before
    bot, t = await taker()
    bot.live_apply(tid, t, row(50, price=0.50), None, NOW + 2_000)
    assert t["shares"] == 50.0 and "own_read" not in t["live"] and close(t["price"], 0.51), t["live"]


async def maker_took_book():
    """A §4 (booking only; post-only stays out, TESTING.md 1.154.33 【6】): the model trader's 50¢ maker order whose record states
    its fill at 48¢ took the book as it arrived — a taker's fill, Predict's fee (2 of 100) taken in shares. Booked at 50¢ with
    no fee: settled before the positions trim, a loss −$50 for −$48; trimmed first, a win +$48 for +$50. At its own price a
    taker's fill cannot be told from a maker's: booked as before."""
    tid = f"{HSI_SLUG}|up|挂"
    pnl = L.LiveBot.live_settled_pnl

    def row(shares, status="FILLED", price=None):
        return {"id": "x", "status": status, "amount": str(100 * WEI), "amountFilled": str(int(shares * WEI)),
                **({"averagePrice": str(price)} if price is not None else {})}

    async def maker():
        bot = make_bot(SIM_WAYS="maker")
        await bot.live_prepare()
        card = hsi(0.70, [("0.50", "300")], [("0.58", "400")], NOW)
        world["markets"] = [card]
        await bot.live_prefetch(NOW)
        await step(bot, NOW, card)
        t = bot.sim_trades()[tid]
        assert t["maker"] and t["live"]["want"]["price"] == 0.5, t["live"]["want"]
        return bot, t

    def close(a, b, eps=1e-6):
        return abs(a - b) < eps

    for trimmed in (False, True):
        for up in (1.0, 0.0):
            bot, t = await maker()
            bot.live_apply(tid, t, row(100, price=0.48), None, NOW + 2_000)
            assert t["took"] == 100.0 and t["fee_untrimmed"] == 100.0 and close(t["price"] * t["shares"], 48.0), t
            assert "低于挂单价 50.0¢" in t["live"]["events"][-1]["what"], t["live"]["events"][-1]
            t["status"], t["live"]["state"] = "filled", "done"
            bot.sim_save([(tid, t)])
            if trimmed:
                want = t["live"]["want"]
                bot.live.api.positions_rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数"},
                                                "outcome": {"name": want["outcome"], "indexSet": want["index_set"], "onChainId": want["token"]},
                                                "amount": str(98 * WEI)}]
                for n in (0, 1):
                    bot.live_late_checked = 0
                    await bot.live_late_fills(NOW + 120_000 + n * 61_000)
                assert t["shares"] == 98.0 and close(t["price"] * t["shares"], 48.0, 1e-4) and "fee_untrimmed" not in t, t
            bot.sim_settle(t, up, "收盘", NOW + 400_000, "本地预结算")
            assert t["shares"] == 98.0 and close(t["price"] * t["shares"], 48.0, 1e-4) and close(pnl(t), 50.0 if up else -48.0, 1e-4), (trimmed, up, t["shares"], pnl(t))
    # a part took the book (30 at 48¢), the rest rested and filled at its price: the fee on those 30 alone
    bot, t = await maker()
    bot.live_apply(tid, t, row(30, status="OPEN", price=0.48), None, NOW + 2_000)
    # (the review after the merge: while the rest rests, the record's price is the order's — the re-quote rules and the
    # reservation read it there — the average waits beside it for the order's end: live_took_cost)
    assert t["status"] == "resting" and t["price"] == 0.5 and t["avg"] == 0.48 and t["took"] == 30.0, t
    assert L.LiveBot.live_unit_cap(t) == 0.5 and bot.sim_own_resting(bot.sim_trades(), t["market"], "up") == (70.0, 0.5)
    bot.live_apply(tid, t, row(100, price=0.494), None, NOW + 60_000)
    assert t["took"] == 30.0 and close(t["price"] * t["shares"], 49.4), t
    bot.sim_settle(t, 1.0, "收盘", NOW + 400_000, "本地预结算")
    assert close(t["shares"], 99.4) and close(t["price"] * t["shares"], 49.4) and close(pnl(t), 50.0), (t["shares"], pnl(t))
    # (the review after the merge) withdrawn after such a fill and saved, nothing read since: costed at the average then (sim_save)
    bot, t = await maker()
    bot.live_apply(tid, t, row(30, status="OPEN", price=0.48), None, NOW + 2_000)
    bot.sim_withdraw(t, "测试撤单", NOW + 3_000)
    bot.sim_save([(tid, t)])
    assert t["status"] == "filled" and close(t["price"] * t["shares"], 14.40) and L.LiveBot.live_unit_cap(t) == 0.5, (t["status"], t["price"])
    # ...or settled while it still rests: the fee taken in shares, the cost the average × the shares bought
    bot, t = await maker()
    bot.live_apply(tid, t, row(30, status="OPEN", price=0.48), None, NOW + 2_000)
    bot.sim_settle(t, 1.0, "收盘", NOW + 400_000, "本地预结算")
    assert close(t["shares"], 29.4) and close(t["price"] * t["shares"], 14.40) and close(pnl(t), 29.4 - 14.40), (t["shares"], t["price"], pnl(t))
    # ...the same once the minute's positions trim took the fee while it rested (as live_late_fills (b) leaves a maker: the shares
    # cut, the money at the order's price kept over fewer — nothing left for the settlement's fee to take): settled, costed at the
    # average at once, before any save (sim_settle; what is said of the settlement reads it)
    bot, t = await maker()
    bot.live_apply(tid, t, row(30, status="OPEN", price=0.48), None, NOW + 2_000)
    t.pop("fee_untrimmed", None)
    t.update(shares=29.4, fee_shares=0.6, price=0.5 * 30 / 29.4)
    bot.sim_settle(t, 1.0, "收盘", NOW + 400_000, "本地预结算")
    assert close(t["shares"], 29.4) and close(t["price"] * t["shares"], 14.40) and close(pnl(t), 29.4 - 14.40), (t["shares"], t["price"], pnl(t))
    # settled first, the record read after: the fee taken at once (nothing trims a settled record)
    bot, t = await maker()
    bot.live_apply(tid, t, row(40, status="OPEN", price=0.50), None, NOW + 2_000)
    bot.sim_settle(t, 1.0, "收盘", NOW + 10_000, "本地预结算")
    bot.live_finish(tid, t, row(100, status="CANCELLED", price=0.488), None, NOW + 20_000)
    assert t["took"] == 60.0 and close(t["shares"], 98.8) and close(t["price"] * t["shares"], 48.8), (t["shares"], t["price"] * t["shares"])
    # at its own price: a maker's fill as before (no fee, its price)
    bot, t = await maker()
    bot.live_apply(tid, t, row(100, price=0.50), None, NOW + 2_000)
    bot.sim_settle(t, 1.0, "收盘", NOW + 400_000, "本地预结算")
    assert "took" not in t and t["shares"] == 100.0 and t["price"] == 0.5, t


async def maker_took_rests_at_its_price():
    """The review after the merge (A §4's booking, maker_took_book): the first fill of a 50¢ maker order read at a 48¢ average
    re-priced the record to that average while the rest of the order still rested at 50¢ — the re-quote rules judged the order
    at 48¢: the fair price down to 54¢ (4¢ left at 50¢, under a 5¢ exit line) read as 6¢ and the order stood. Its price stays the
    order's until the order is withdrawn; the cost goes to the average then (the fee in shares at the settlement, as before)."""
    tid = f"{HSI_SLUG}|up|挂"
    bot = make_bot(SIM_WAYS="maker", SIM_MAKER_EXIT_CENTS="5")
    await bot.live_prepare()
    card = hsi(0.70, [("0.50", "300")], [("0.58", "400")], NOW)
    world["markets"] = [card]
    await bot.live_prefetch(NOW)
    await step(bot, NOW, card)
    t = bot.sim_trades()[tid]
    oid, fake = t["live"]["order_id"], bot.live.api
    assert t["live"]["state"] == "open" and t["live"]["want"]["price"] == 0.5, t["live"]
    fake.fill(oid, 30, price=0.48)  # 30 of 100 matched as the order arrived, under its price; the rest rests at 50¢
    at = NOW + 3_000
    await step(bot, at, hsi(0.70, [("0.50", "300")], [("0.58", "400")], at))
    t = bot.sim_trades()[tid]
    assert t["status"] == "resting" and t["took"] == 30.0 and t["avg"] == 0.48 and t["price"] == 0.5, t
    removes = sum(1 for kind, _ in fake.calls if kind == "remove")
    at = NOW + 6_000
    await step(bot, at, hsi(0.54, [("0.50", "300")], [("0.58", "400")], at))
    t = next(x for x in bot.sim_trades().values() if x["live"].get("order_id") == oid)
    assert sum(1 for kind, _ in fake.calls if kind == "remove") == removes + 1 and oid not in fake.open, fake.calls[-3:]
    assert "退出线" in str(t["live"].get("cancel_why")) or "净优势" in str(t["live"].get("cancel_why")), t["live"].get("cancel_why")
    # withdrawn, saved: its cost is the money spent on the shares held — 30 at 48¢ (the fee's shares are taken at the settlement)
    assert t["status"] != "resting" and abs(t["price"] * t["shares"] - 14.40) < 1e-9 and t["shares"] == 30.0, (t["status"], t["price"], t["shares"])
    assert L.LiveBot.live_unit_cap(t) == 0.5  # (what its unfilled shares might still cost, as signed — not the cost of those held)


async def preopen_late_fill_recheck():
    """A R04: a pre-open order withdrawn, its record read LATE_FILL_MS (60 s) on — CANCELLED, 0 filled: final, the pair accounted
    at 0 — and showing 10 filled at 61 s. Nothing read it again; the model trader's positions check found the 10 on the account,
    none in the ledger, and booked them onto its withdrawn 49¢ maker on the same side (matched by price: never undone). The
    controller now reads such orders once more when asked (recheck_outcome), and the positions check asks before it books."""
    import tempfile
    import preopen as P
    import test_preopen as TP

    async def until(cond, timeout=5.0):
        for _ in range(int(timeout / 0.01)):
            if cond():
                return
            await asyncio.sleep(0.01)
        raise AssertionError("waited")

    # (a) the controller: the late record read again, the fill applied, the pair back among those to settle
    with tempfile.TemporaryDirectory() as folder:
        ctl, api, clock = TP.controller(PREOPEN_DB=str(pathlib.Path(folder) / "late.preopen.sqlite3"))
        c = P.candidate(TP.market(), TP.NOW, ctl.owner.config, ctl.settings)
        await ctl.place_pair(c)
        pair = ctl.ledger.rows[c["slug"]]
        up = pair["orders"]["up"]
        at = clock.ms = ctl.account_at = c["cancel_ms"]
        loop = asyncio.create_task(ctl.cancellation_loop())
        try:
            await until(lambda: pair["phase"] == "closed")
            clock.ms = at + P.LATE_FILL_MS
            await until(lambda: all(o["state"] == "final" for o in pair["orders"].values()) and pair.get("accounted"))
            api.rows[up["hash"]]["amountFilled"] = str(L.to_wei(10))  # Predict's record shows the fill a second later
            clock.ms = at + 61_000
            k = (str(pair["market_id"]), int(up["index_set"]))
            assert ctl.filled_by_outcome() == {} and await ctl.recheck_outcome((k[0], 3 - k[1]), m.DAY_MS) == 0.0
            assert await ctl.recheck_outcome(k, m.DAY_MS) == 10.0 and up["filled"] == 10.0 and not pair.get("accounted"), (up, pair.get("accounted"))
            assert ctl.filled_by_outcome() == {k: 10.0} and pair["slug"] in {p["slug"] for p in ctl.ledger.pending()}
            assert await ctl.recheck_outcome(k, m.DAY_MS) == 0.0  # (read again a minute on at the earliest, and nothing new)
            clock.ms = at + m.DAY_MS + 61_000
            api.rows[up["hash"]]["amountFilled"] = str(L.to_wei(20))
            assert await ctl.recheck_outcome(k, m.DAY_MS) == 0.0  # (ended over a day before: not read)
        finally:
            ctl.stop.set()
            await asyncio.gather(loop, return_exceptions=True)
            for task in ctl.settling.values():
                task.cancel()
            await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
            ctl.ledger.close()

    # (b) the model trader: asked before booking, the excess is the mode's — not booked onto #101
    req = lambda *args: m.Request("/live", list(args), 1, 0, 1)
    card = lambda at: hsi(0.70, [("0.49", "300")], [("0.58", "400")], at)
    bot = make_bot(SIM_MAKER_MIN_BID="100", SIM_MAKER_EXIT_CENTS="5", SIM_MAKER_SESSION="on", SIM_WAYS="maker")
    await bot.live_prepare()
    fake = bot.live.api
    await bot.live_prefetch(NOW)
    await step(bot, NOW, card(NOW))
    assert "Predict 确认撤掉 1 笔" in await bot.cmd_live(req("cancel", "all"))
    mt = next(t for t in bot.sim_trades().values() if t["live"].get("order_id") == "101")
    want = mt["live"]["want"]
    k = ("101", int(want["index_set"]))
    pair = {"slug": "w1", "key": "HSI", "name": "恒生指数 10:00–10:15", "market_id": "101", "start_ms": NOW + 600_000, "price": "0.49",
            "shares": "10", "phase": "closed", "accounted": True, "pnl": 0.0,
            "orders": {"up": {"state": "final", "filled": 0.0, "index_set": k[1], "hash": "0xp", "id": "p1"}}}
    asked = []

    async def recheck(key, within_ms):
        asked.append((key, within_ms))
        if key == k and not pair["orders"]["up"]["filled"]:
            pair["orders"]["up"]["filled"] = 10.0  # its record, read once more, shows the fill
            pair["accounted"] = False
            return 10.0
        return 0.0

    bot.preopen = types.SimpleNamespace(alive=True, risk=lambda: 0.0, daily_pnl=lambda: 0.0, ledger=types.SimpleNamespace(rows={"w1": pair}),
                                        unmanaged_rows=lambda rows: [r for r in rows if str(r.get("id")) != "p1"],
                                        filled_by_outcome=lambda days=30: P.fills_by_outcome([pair], NOW, days),
                                        unverified_outcomes=lambda days=3: P.unverified_outcomes([pair], NOW, days), recheck_outcome=recheck)
    fake.positions_rows = [{"id": "p1", "market": {"id": 101, "title": "恒生指数"}, "outcome": {"name": want["outcome"], "indexSet": k[1], "onChainId": want["token"]},
                            "amount": str(10 * WEI), "avgPrice": "0.49", "lastTradeAt": NOW + 10_000}]  # matched while #101 rested
    try:
        for at in (NOW + 100_000, NOW + 15 * MIN, NOW + 40 * MIN):
            await step(bot, at, card(at))
        t = next(t for t in bot.sim_trades().values() if t["live"].get("order_id") == "101")
        assert t["shares"] == 0.0 and not t["live"].get("adopted"), (t["shares"], t["live"].get("adopted"))
        assert asked and asked[0] == (k, L.LiveBot.LIVE_LATE_FILLS_WINDOW_MS) and bot.live_unrecorded_positions() == [], asked
    finally:
        bot.preopen = None


async def main():
    await stale_hash_read()
    await rule_balance_gate()
    await model_spent_since_read()
    await redeem_unknown_known_unknown()
    rules_cleanup_keeps_total()
    await allowance_figure()
    await pause_and_others_open()
    await test_verdict_and_leftovers()
    await wallet_switch_warned()
    await rpc_nodes_and_gas_cap()
    await preopen_adoption_undo()
    await late_average_fee()
    await maker_took_book()
    await maker_took_rests_at_its_price()
    await preopen_late_fill_recheck()


asyncio.run(main())
print("AUDIT6_LIVE_OK")
