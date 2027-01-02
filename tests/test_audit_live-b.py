"""Audit cluster live-b: regression tests for the verified findings fixed in this cluster (fakes only, offline)."""
import asyncio, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

# test_trading's fakes (FakeApi, make_bot, step, hsi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, step, hsi, NOW, HSI_SLUG = T["make_bot"], T["step"], T["hsi"], T["NOW"], T["HSI_SLUG"]


async def live_stop_ok():
    """LIVE-STOP-OK: the emergency stop's ok is its cancels' verdict — a stop whose cancels failed is not reported as a success
    (the page showed a green toast), and its message no longer says "已有挂单保留"."""
    async def no_remove(ids): raise m.RemoteError("HTTP 500: boom")
    for fail_list in (True, False):
        bot = make_bot(SIM_WAYS="maker")
        await bot.live_prepare(); await bot.live_prefetch(NOW)
        await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
        if fail_list:
            bot.live.api.fail_open = "HTTP 500: boom"
        bot.live.api.remove_orders = no_remove
        r = await bot.live_control("stop", {})
        assert not r["ok"], r
        assert bot.live_paused() == "紧急停止" and "已有挂单保留" not in r["message"] and "❌" in r["message"], r
    # still ok: a successful stop, and a stop with nothing to cancel
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare(); await bot.live_prefetch(NOW)
    await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    r = await bot.live_control("stop", {})
    assert r["ok"] and "Predict 确认撤掉 1 笔" in r["message"] and "已有挂单保留" not in r["message"], r
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare()
    r = await bot.live_control("stop", {})
    assert r["ok"] and "没有真实挂单可撤" in r["message"] and bot.live_paused() == "紧急停止", r


asyncio.run(live_stop_ok())


async def stop_takes_the_rule_orders():
    """1.154.26 (the audit of 11-18, 1): the emergency stop and /live cancel all | account ask the rule taker to withdraw its real
    orders too — first, before the model trader's sync and the pre-open mode's batches (RuleTaker.withdraw_all: tests/test_rules.py)
    — and say so; what it could not withdraw turns the stop's verdict red. A single order id is nobody's but the model trader's."""
    import types
    asked = []

    def taker(line="", fail=None):
        async def withdraw_all(why):
            asked.append(why)
            if fail is not None:
                raise fail
            return line
        return types.SimpleNamespace(withdraw_all=withdraw_all, recs={}, running=False)  # (its records: the sync asks which orders are its own)

    done = "规则吃单：1 张挂着的单已请求撤回，Predict 确认 1 张。"
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare()
    bot.rules = taker(done)
    r = await bot.live_control("stop", {})
    assert r["ok"] and asked == ["紧急停止或管理员撤单"] and done in r["message"], r
    # (the model trader has none of its own: said of its orders alone, beside a rule order withdrawn)
    assert "原策略没有真实挂单可撤。" in r["message"] and bot.live_paused() == "紧急停止", r
    # the rule order could not be withdrawn: the stop is not green
    for kept in (taker("规则吃单：1 张挂着的单已请求撤回，Predict 确认 0 张，1 张没撤成（HTTP 500: boom），规则吃单每秒再撤。"),
                 taker(fail=m.RemoteError("HTTP 500: boom"))):
        bot = make_bot(SIM_WAYS="maker")
        await bot.live_prepare()
        bot.rules = kept
        r = await bot.live_control("stop", {})
        assert not r["ok"] and "规则吃单" in r["message"] and "没撤成" in r["message"], r
    # one of its orders may exist and could not be found by its hash ("结果未知"): it may rest — no green toast, as an unknown order of
    # the model trader's makes the stop a ❌ (FR-STOP-OK-UNKNOWN)
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare()
    bot.rules = taker("规则吃单：1 张下单结果未知，按哈希现在查不到（可能没下成，也可能还挂着）：规则吃单接着核对，一查到就撤。")
    r = await bot.live_control("stop", {})
    assert not r["ok"] and "结果未知" in r["message"], r
    # its removals hanging (a client that does not answer): the stop waits RULES_WITHDRAW_S for them at the most, says so, and
    # the others' cancels are not behind it — the three go side by side
    import asyncio as _asyncio
    hung = _asyncio.Event()

    async def never(why):
        await hung.wait()
        return ""
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare(); await bot.live_prefetch(NOW)
    await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    bot.rules, bot.RULES_WITHDRAW_S = types.SimpleNamespace(withdraw_all=never, recs={}, running=False), 0.2
    began = _asyncio.get_running_loop().time()
    r = await bot.live_control("stop", {})
    assert _asyncio.get_running_loop().time() - began < 3.0, "bounded"
    assert not r["ok"] and "规则吃单：挂着的单没撤成（0.2 秒内没有答复）" in r["message"] and "Predict 确认撤掉 1 笔" in r["message"], r
    hung.set()
    # none of its orders out: nothing said, and the stop's reply is what it was
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare()
    bot.rules = taker("")
    r = await bot.live_control("stop", {})
    assert r["ok"] and "规则吃单" not in r["message"] and "\n没有真实挂单可撤。" in r["message"], r
    # with the model trader's own order: both in the reply; /live cancel all and account ask too, a single order id does not
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare(); await bot.live_prefetch(NOW)
    await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
    bot.rules = taker(done)
    del asked[:]
    text = await bot.live_cancel_command(["all"], NOW)
    assert "Predict 确认撤掉 1 笔" in text and text.rstrip().endswith(done) and asked == ["紧急停止或管理员撤单"], text
    text = await bot.live_cancel_command(["account"], NOW)
    assert len(asked) == 2 and done in text, text
    text = await bot.live_cancel_command(["12345"], NOW)
    assert len(asked) == 2 and "规则吃单" not in text, text


asyncio.run(stop_takes_the_rule_orders())

async def live_4xx_filled():
    """LIVE-4XX-FILLED: a bare "HTTP 409: Conflict" on the order POST is Predict holding that hash (a duplicate without the
    wording): the record stays "result unknown" with its hash and the sync adopts the order — a taker Predict took and filled
    at once used to be failed and freed (no order id, so never looked at again: 100 real shares outside exposure and P&L).
    Other 4xx answers are still definite refusals."""
    tid = f"{HSI_SLUG}|up|吃"
    mkt = lambda at: hsi(0.70, [("0.55", "300")], [("0.58", "400")], at)
    bot = make_bot(SIM_WAYS="taker")
    await bot.live_prepare(); await bot.live_prefetch(NOW)
    fake = bot.live.api
    real_create = fake.create_order
    async def taken_then_409(body):
        got = await real_create(body)
        fake.fill(got["order_id"], 100, done=True, price=0.58)
        raise m.RemoteError("HTTP 409: Conflict")
    fake.create_order = taken_then_409
    await step(bot, NOW, mkt(NOW))
    t = bot.sim_trades()[tid]
    # kept "result unknown" with its hash (never failed), and the same step's sync adopts it by that hash
    assert t["live"].get("final") != "failed" and t["live"]["hash"] and any("下单请求结果未知" in e["what"] for e in t["live"]["events"]), t["live"]
    fake.create_order = real_create
    for k in range(1, 8):
        await step(bot, NOW + k * 10_000, mkt(NOW + k * 10_000))
    rows = {k: v for k, v in bot.sim_trades().items() if k.startswith(tid)}
    filled = [v for v in rows.values() if v["status"] == "filled"]
    assert len(filled) == 1 and filled[0]["shares"] == 100 and filled[0]["live"].get("order_id"), {k: (v["status"], v.get("shares"), v["live"].get("final")) for k, v in rows.items()}
    assert bot.live_exposure(bot.sim_trades()) > 0
    assert len([c for c in fake.calls if c[0] == "create"]) == 1, "never sent again"
    # a 400 is still a definite refusal: failed and backed off
    bot = make_bot(SIM_WAYS="taker")
    await bot.live_prepare(); await bot.live_prefetch(NOW)
    bot.live.api.fail_create = "HTTP 400: insufficient balance"
    await step(bot, NOW, mkt(NOW))
    t = bot.sim_trades()[f"{tid}#1"]
    assert t["status"] == "cancelled" and t["live"]["final"] == "failed" and "下单失败：HTTP 400" in t["note"], t["live"]


asyncio.run(live_4xx_filled())

async def live_yield_allowance():
    """LIVE-YIELD-ALLOWANCE: the yield-bearing exchanges' USDT allowances are read, gate live_room, show on the page, and
    --approve sets them. Before: only the two standard keys were read, so an order signed for YIELD_BEARING_CTF_EXCHANGE
    passed the gate with no allowance, and the page showed every approval ✓."""
    import live as L
    class YieldlessChain(T["FakeChain"]):
        async def allowance(self, key, owner=None): return 0 if key.startswith("YIELD") else self.allow
    bot = make_bot(SIM_WAYS="taker")
    bot.live.chain = YieldlessChain()
    await bot.live_prepare()
    assert bot.live.approvals == {"CTF_EXCHANGE": True, "NEG_RISK_CTF_EXCHANGE": True,
                                  "YIELD_BEARING_CTF_EXCHANGE": False, "YIELD_BEARING_NEG_RISK_CTF_EXCHANGE": False,
                                  "PREDICT_EXCHANGE": True}, bot.live.approvals  # (1.155.37: the new protocol's Exchange read beside them)
    mk = hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)
    # a standard market still passes; the same market flagged yield-bearing is refused, naming the track
    await bot.live_prefetch(NOW)
    assert bot.live_room({}, mk, "up", 0.58, 100) == ""
    bot.live.markets["101"].yield_bearing = True
    r = bot.live_room({}, mk, "up", 0.58, 100)
    assert r.startswith("未授权收益型交易所使用 USDT"), r
    # the page: the standard track stays ok, the yield-bearing one shows ✗ with a warn tone (not bad: not every account trades it)
    row = [x for x in bot.live.summary_info() if x["k"] == "授权"][0]
    assert "收益型交易所 ✗" in row["v"] and "交易所 USDT 额度 ✓" in row["v"] and row["tone"] == "warn", row
    line = [x for x in bot.live.summary_lines() if x.startswith("授权")][0]
    assert "收益型 ✗" in line and "收益型市场不会真实下单" in line, line
    bot.live.chain = T["FakeChain"]()
    await bot.live.refresh_approvals()
    row = [x for x in bot.live.summary_info() if x["k"] == "授权"][0]
    assert row["tone"] == "ok" and "收益型交易所 ✓" in row["v"], row
    # --approve sets both tracks (and --live-check reads both)
    calls = []
    class ApproveChain:
        async def bnb_balance(self, owner=None): return 10 ** 17
        async def set_approvals(self, yb=False, log=None, predict=False):
            calls.append(("set", "predict" if predict else yb)); return [("x", "已授权")]
        async def check_approvals(self, yb=False):
            calls.append(("check", yb)); return [("x", True)]
    real_trader = L.LiveTrader
    class FakeTrader(real_trader):
        def __init__(self, config):
            super().__init__(config); self.chain = ApproveChain()
    L.LiveTrader = FakeTrader
    try:
        assert await L.live_approve(bot.config) == 0
        # (1.155.37: then the new protocol's Exchange, its own track)
        assert [c for c in calls if c[0] == "set"] == [("set", False), ("set", True), ("set", "predict")], calls
    finally:
        L.LiveTrader = real_trader


asyncio.run(live_yield_allowance())

async def live_double_rekey():
    """LIVE-DOUBLE-REKEY: sim_decide takes its copy of the records, then yields once (sleep(0)). An express placement whose
    store flush returns in that slice fails its gate (decision 91 s old) -> live_fail -> sim_rekey(slot -> slot#1); the step
    then found the record still under the slot in its stale copy, spent, and re-keyed it AGAIN (slot -> slot#2): one
    attempt stored twice. sim_rekey now returns the key the record already moved to."""
    import live as L, types
    bot = make_bot(SIM_WAYS="maker")
    await bot.live_prepare(); await bot.live_prefetch(NOW)
    release = asyncio.Event()
    async def slow_wait(fn, *a, **k):  # the wait for the placement's record to be written (a busy writer); 1.154.40: core.store_wait, was asyncio.to_thread
        await release.wait()
        return fn(*a, **k)
    real_wait, m.store_wait = m.store_wait, slow_wait
    try:
        bot.market.now = NOW
        T["world"]["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)]
        express = asyncio.create_task(bot.sim_express("HSI"))  # decides the maker, sends it: waits in the flush
        for _ in range(500):
            if bot.live_placing:
                break
            await asyncio.sleep(0.01)
        assert bot.live_placing, "the express placement never reached the flush"
        tid = next(iter(bot.live_placing))
        later = NOW + 91_000  # the decision is too old when the flush returns
        bot.market.now = later
        T["world"]["markets"] = [hsi(0.70, [("0.55", "300")], [("0.58", "400")], later)]
        release.set()  # the placement task resumes at the step's next yield: sim_decide's sleep(0)
        async with bot.sim_lock:
            confirm = await bot.sim_decide(later)
        await confirm
        await express
    finally:
        m.store_wait = real_wait
    keys = sorted(k for k in bot.store.keys("sim:") if k.startswith(f"sim:{tid}"))
    assert f"sim:{tid}#2" not in keys and f"sim:{tid}#2" not in [f"sim:{k}" for k in bot.sim_trades()], keys
    one = bot.store.get(f"sim:{tid}#1")
    assert one is not None and one["live"].get("final") == "failed" and one["live"].get("rekeyed") == f"{tid}#1", (keys, one and one["live"])
    assert any("决定已过时" in e["what"] for e in one["live"]["events"]), one["live"]["events"]


asyncio.run(live_double_rekey())


async def live_auth_singleflight():
    """LIVE-AUTH-SINGLEFLIGHT: the sign-in is single-flight — concurrent callers that find no fresh token sign in once, and
    concurrent requests refused with a 401 on a shared token sign in once again and all succeed (each used to blank the token,
    whoever had just obtained it, and sign in on its own)."""
    import live as L, base64, json as J

    def token(n):
        return "x." + base64.urlsafe_b64encode(J.dumps({"exp": 4102444800, "n": n}).encode()).decode().rstrip("=") + ".y"

    class StubWallet:
        maker = "0x8fd379246834eac74B8419FfdA202CF8051F7A03"
        def sign_text(self, message): return "sig:" + message

    def make(revoke_old: bool):
        api = L.PredictApi(m.PREDICT_REST, "key-1", StubWallet())
        st = {"signins": 0, "valid": set(), "no_auth": 0, "orders": 0}

        async def send(method, path, payload, timeout):
            auth = api.headers().get("Authorization", "")  # read as the request leaves, like PredictApi.send
            await asyncio.sleep(0.01)  # in flight long enough for the others to join
            if path == "/auth/message":
                return J.dumps({"success": True, "data": {"message": "Sign in\nNonce: 1"}}).encode()
            if path == "/auth":
                st["signins"] += 1
                new = token(st["signins"])
                st["valid"] = {new} if revoke_old else st["valid"] | {new}
                return J.dumps({"success": True, "data": {"token": new}}).encode()
            if not auth:
                st["no_auth"] += 1
            if auth.removeprefix("Bearer ") not in st["valid"]:
                raise m.RemoteError("HTTP 401: expired")
            st["orders"] += 1
            return J.dumps({"success": True, "data": {"ok": True}}).encode()
        api.send = send
        return api, st

    # cold start: five concurrent ensure_auth → one sign-in
    api, st = make(False)
    await asyncio.gather(*(api.ensure_auth() for _ in range(5)))
    assert st["signins"] == 1 and api.jwt == token(1), st
    # a token the server refuses, shared by five requests in flight → one re-sign-in, all five succeed
    for revoke_old in (False, True):
        api, st = make(revoke_old)
        api.jwt, api.jwt_exp = "stale", 4102444800
        out = await asyncio.gather(*(api.authed("POST", "/orders", {}, priority=True) for _ in range(5)), return_exceptions=True)
        assert all(isinstance(r, dict) and r.get("success") for r in out), (revoke_old, out, st)
        assert st["signins"] == 1 and st["orders"] == 5 and st["no_auth"] == 0, (revoke_old, st)
    # authenticate() (the background renewal) still signs in itself, queued behind a sign-in already running
    api, st = make(False)
    await asyncio.gather(api.ensure_auth(), api.authenticate())
    assert st["signins"] == 2 and api.jwt == token(2), st


asyncio.run(live_auth_singleflight())

async def live_notify_priority():
    """LIVE-NOTIFY-PRIORITY: the unkeyed per-order / per-fill notices (📤 ✅ 💵 ℹ️) were one Telegram message each, and
    Telegram paces a chat at about one message per 1.1 s: a burst of them queued every critical keyed alert (🛑 kill switch,
    ❓ unknown order …) behind all of them. Now they are coalesced per chat into one batch message at a time, so the kill alert
    goes out among the first messages and nothing is lost."""
    class SlowTelegram:  # one message at a time per chat, each takes a while (Telegram.paced's per-chat lock and gap)
        def __init__(self):
            self.sent, self.lock = [], asyncio.Lock()
        async def send(self, chat, thread, text, reply_markup=None, parse_mode=None):
            async with self.lock:
                await asyncio.sleep(0.01)
                self.sent.append((chat, thread, text))
    bot = make_bot()
    bot.telegram = tg = SlowTelegram()
    bot.store.put("subscriptions", {"7:0": {"chat": 7, "thread": 0, "active": True},
                                    "8:0": {"chat": 8, "thread": 0, "active": False}})
    assert bot.config.live_notify
    for k in range(50):
        bot.live_notify(f"📤 order {k}")
        await asyncio.sleep(0)
    bot.live_notify("🛑 KILL switch", key="kill")
    await bot.drain_deliveries()
    texts = [t for chat, _, t in tg.sent]
    assert all(chat == 7 for chat, _, _ in tg.sent), tg.sent  # an inactive subscription gets nothing
    kill_at = next(i for i, t in enumerate(texts) if "KILL" in t)
    assert kill_at < 3, (kill_at, len(texts))
    assert len(texts) <= 5, len(texts)  # far fewer than 51 messages
    joined = "\n\n".join(t for t in texts if "KILL" not in t)
    assert all(f"📤 order {k}" in joined for k in range(50)), joined  # every notice still delivered, in order
    assert joined.index("📤 order 3") < joined.index("📤 order 49")
    assert not bot.live_note_buffer, bot.live_note_buffer
    # a notice after the batch finished starts a new one
    bot.live_notify("✅ filled 9")
    await bot.drain_deliveries()
    assert tg.sent[-1][2] == "✅ filled 9", tg.sent[-1]
    # a flood beyond the buffer's cap keeps the newest and says how many were left out
    tg.sent.clear()
    bot.telegram = tg
    for k in range(bot.LIVE_NOTE_BUFFER + 30):
        bot.live_notify(f"📤 flood {k}")  # no yield: all of them land before the batch takes the buffer
    await bot.drain_deliveries()
    assert len(tg.sent) == 1 and "另有 30 条" in tg.sent[0][2] and "📤 flood 79" in tg.sent[0][2] and "📤 flood 29\n" not in tg.sent[0][2], tg.sent
    # a keyed notice is still deduplicated for LIVE_NOTE_SECONDS
    tg.sent.clear()
    bot.live_notify("🛑 KILL switch", key="kill")
    await bot.drain_deliveries()
    assert not tg.sent, tg.sent


asyncio.run(live_notify_priority())
async def live_send_after_pause():
    """LIVE-SEND-AFTER-PAUSE: the last check (live_send_gate) ran before create_order's wait for a request slot; an order held
    there (the client's five slots busy with three reads and two cancels) went out after /live pause, and after a withdrawal it
    went out too (cancelled only once its answer came — a taker may have filled). Now it is judged again inside the slot: no
    POST /orders reaches the transport, the record never gets an order id. The real PredictApi over a fake transport."""
    import json as _json, threading, time as _time
    L = T["L"]
    tid = f"{HSI_SLUG}|up|吃"
    real_get = m._http_get
    for how in ("pause", "withdraw", "none", "sync"):
        held = {"reads": threading.Event(), "writes": threading.Event()}
        posts = []

        def transport(url, payload=None, timeout=15, headers=None):
            path = url.replace(L.API_BASES[56], "")
            if path.startswith("/orders?"):
                held["reads"].wait(5)
                return _json.dumps({"success": True, "data": [], "cursor": None}).encode()
            if path == "/orders/remove":
                held["writes"].wait(5)
                return _json.dumps({"success": True, "removed": [], "noop": payload["data"]["ids"]}).encode()
            if path == "/orders":
                posts.append(payload["data"]["order"]["hash"])
                return _json.dumps({"success": True, "data": {"orderId": "555", "orderHash": payload["data"]["order"]["hash"]}}).encode()
            raise AssertionError(path)

        bot = make_bot(SIM_WAYS="taker")
        await bot.live_prepare()
        mk = hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW)
        T["world"]["markets"] = [mk]
        await bot.live_prefetch(NOW)
        async with bot.sim_lock:  # a decision (as the step / the express lane make it), not sent yet
            trades, changed = bot.sim_trades(), []
            bot.sim_take(mk, trades, NOW, changed)
            bot.sim_save(changed)
        assert bot.sim_trades()[tid]["live"]["state"] == "pending"
        api = L.PredictApi(L.API_BASES[56], "k", bot.live.wallet)
        api.jwt, api.jwt_exp = "jwt", int(_time.time()) + 3600
        bot.live.api = api
        m._http_get = transport
        try:
            busy = [asyncio.create_task(api.orders("OPEN")) for _ in range(3)] + [asyncio.create_task(api.remove_orders([str(i)])) for i in range(2)]
            await asyncio.sleep(0.05)
            place = asyncio.create_task(bot.live_place_pending(NOW))
            await asyncio.sleep(0.2)
            trade = bot.sim_trades()[tid]
            assert trade["live"]["state"] == "placing" and not posts, (trade["live"]["state"], posts)  # past every gate, waiting for a slot
            if how == "pause":
                await bot.live_action("pause", ["测试暂停"], NOW)
            elif how == "withdraw":
                async with bot.sim_lock:
                    bot.sim_withdraw(trade, "测试撤单", NOW)
                    bot.sim_save([(tid, trade)])
            elif how == "sync":  # 1.155.18 (the sixth outside audit, P2-10): the account's orders unread too long meanwhile, the last read failed
                bot.live_synced_at, bot.live_sync_failed_ms = NOW - bot.LIVE_SYNC_STALE_MS - 1_000, NOW
            held["reads"].set(); held["writes"].set()
            await asyncio.gather(place, *busy)
        finally:
            m._http_get = real_get
        rows = {k: v for k, v in bot.sim_trades().items() if k.startswith(tid)}
        if how == "none":  # nothing changed meanwhile: sent as before
            assert len(posts) == 1 and any(v["live"].get("order_id") == "555" and v["live"]["state"] == "open" for v in rows.values()), {k: v["live"]["state"] for k, v in rows.items()}
            continue
        if how == "sync":  # ...not sent: it waits, pending, as live_place_pending's own hold leaves it (not failed)
            assert not posts and rows[tid]["live"]["state"] == "pending" and not rows[tid]["live"].get("order_id"), {k: v["live"] for k, v in rows.items()}
            continue
        assert not posts, (how, posts)
        assert all(not v["live"].get("order_id") and v["live"]["state"] not in {"open", "placing", "cancelling", "unknown"} for v in rows.values()), \
            {k: (v["live"]["state"], v["live"].get("order_id")) for k, v in rows.items()}
        done = [v for v in rows.values() if v["live"]["state"] == "done"]
        assert len(done) == 1 and not done[0]["live"]["hash"], {k: v["live"] for k, v in rows.items()}
        if how == "pause":
            assert done[0]["live"]["final"] == "failed" and "真实交易已暂停" in done[0]["note"], done[0]["live"]
        else:
            assert done[0]["live"]["final"] == "cancelled" and "这张单没有发出" in done[0]["live"]["events"][-1]["what"], done[0]["live"]


asyncio.run(live_send_after_pause())


async def live_unknown_open_block():
    """LIVE-UNKNOWN-OPEN-BLOCK: any unrecorded open order on the account held the 1.104.9 evidence release of every unknown
    record — a manual order on a market this bot never touched (never swept) kept a daily maker's side blocked until the close
    plus two hours. Now only an unrecorded order that could be this record's (same market, same token, or a row that says
    neither) holds it; one on another market and another token does not."""
    async def _none(*a, **k): return None
    async def _empty(*a, **k): return []
    async def _noop(ids): return {"removed": [], "noop": list(ids)}
    tid = f"{HSI_SLUG}|up|挂"
    mkt = lambda at: hsi(0.70, [("0.55", "300")], [("0.58", "400")], at)
    for ghost in ("other", "same-market", "same-token", "blind"):
        bot = make_bot(SIM_WAYS="maker")
        await bot.live_prepare(); fake = bot.live.api
        await bot.live_prefetch(NOW)
        await step(bot, NOW, mkt(NOW))
        fake.orders, fake.order, fake.remove_orders = _empty, _none, _noop
        for at in (NOW + 10_000, NOW + 20_000, NOW + 30_000, NOW + 65_000):
            await step(bot, at, mkt(at))
        t = bot.sim_trades()[tid]
        assert t["live"]["state"] == "unknown", (ghost, t["live"])
        want = t["live"]["want"]
        row = {"id": "777", "status": "OPEN", "amount": "1", "amountFilled": "0", "order": {"hash": "0xabc"}}
        if ghost == "other":
            row = {**row, "market": {"id": 999}, "order": {"hash": "0xabc", "tokenId": "99991"}}
        elif ghost == "same-market":
            row = {**row, "market": {"id": 101}, "order": {"hash": "0xabc", "tokenId": "99991"}}
        elif ghost == "same-token":
            row = {**row, "order": {"hash": "0xabc", "tokenId": str(want["token"])}}
        async def ghost_list(status="OPEN", **params): return [dict(row)]
        fake.orders = ghost_list
        for k in range(1, 8):  # well past LIVE_UNKNOWN_LOOKS complete lists and LIVE_UNKNOWN_SETTLE_MS, long before the expiry
            at = NOW + 65_000 + k * 60_000
            await step(bot, at, mkt(at))
        t = bot.sim_trades()[tid]
        assert [u["id"] for u in bot.live_unknown_open] == ["777"], (ghost, bot.live_unknown_open)
        if ghost == "other":  # cannot be this record's order: the evidence releases it, the side quotes again
            first = bot.sim_trades().get(f"{tid}#1") or t
            assert first["status"] == "cancelled" and first["live"]["state"] == "done", (ghost, first["live"], sorted(bot.sim_trades()))
            assert any("按未成交结束，这一边可以再挂" in e["what"] for e in first["live"]["events"]), first["live"]["events"]
        else:  # may be this very order: still held for an operator
            assert t["live"]["state"] == "unknown" and bot.live_reserved(t) > 0 and "没有记录的挂单（#777）" in t["live"]["last_error"], (ghost, t["live"])
            assert f"{tid}#1" not in bot.sim_trades(), (ghost, sorted(bot.sim_trades()))


asyncio.run(live_unknown_open_block())
async def live_pnl_display():
    """LIVE-PNL-DISPLAY: /live's 今日已结算盈亏 and the page's 今日 (live_status day_pnl) show the sum the day's stop compares
    against LIVE_MAX_DAILY_LOSS_USD (the model trader's day plus the pre-open mode's, 1.125.0), not only the model trader's part;
    and the pre-open status in /live is escaped once (by Bot.tell's to_html), not twice."""
    import types
    bot = make_bot()
    await bot.live_prepare()
    bot.live_daily_pnl = lambda trades, now_ms: -15.0
    bot.preopen = types.SimpleNamespace(alive=True, risk=lambda: 0.0, daily_pnl=lambda: -40.0, status=lambda: "预挂 最近问题：HTTP 400 a & <b>",
                                        filled_by_outcome=lambda days=3: {}, ledger=types.SimpleNamespace(rows={}))
    text = bot.live_text(NOW)
    assert "今日已结算盈亏 −$55.00（原策略 −$15.00 + 预挂 −$40.00）（上限 −$50）" in text, [l for l in text.split("\n") if "今日已结算盈亏" in l]
    st = bot.live_status(NOW)
    assert st["day_pnl"] == -55.0 and st["daily_pnl"] == -15.0 and st["preopen_pnl"] == -40.0, (st["day_pnl"], st["daily_pnl"], st["preopen_pnl"])
    assert "HTTP 400 a & <b>" in text, [l for l in text.split("\n") if "HTTP 400" in l]
    out = m.to_html(text)  # what Bot.tell sends for the Reply(html=True)
    assert "HTTP 400 a &amp; &lt;b&gt;" in out and "&amp;amp;" not in out and "&amp;lt;" not in out, [l for l in out.split("\n") if "HTTP 400" in l]
    # a pre-open mode that is not running (crashed: alive False): its day's realised LOSS still counts against the stop (audit
    # PRE-PNL-DROP — it counted 0 before, which is what this test first pinned), so the line still shows the sum and the split...
    bot.preopen.alive = False
    text = bot.live_text(NOW)
    assert "今日已结算盈亏 −$55.00（原策略 −$15.00 + 预挂 −$40.00）（上限 −$50）" in text, [l for l in text.split("\n") if "今日已结算盈亏" in l]
    assert bot.live_status(NOW)["day_pnl"] == -55.0
    # ...while a stopped mode's GAIN counts 0 (it never loosens the stop): the line keeps its plain shape, no split
    bot.preopen.daily_pnl = lambda: 40.0
    text = bot.live_text(NOW)
    day = [l for l in text.split("\n") if "今日已结算盈亏" in l]
    assert len(day) == 1 and "今日已结算盈亏 −$15.00（上限 −$50）" in day[0] and "原策略" not in day[0], day
    assert bot.live_status(NOW)["day_pnl"] == -15.0
    # 1.155.62: ...and where the stop's figure of the model trader's day is not its records' own (here: the figure given, no record
    # settled today), a line says so with both — the review page's 今天 is the records'
    own = "原策略今天按记录是 +$0.00，止损线从严只认 −$15.00（推测认领的份数赚的不算，今天才更正的旧记录的亏损算在今天；复盘页的“今天”按记录）"
    assert own in text.split("\n") and own in bot.live_status(NOW)["day_note"], [l for l in text.split("\n") if "按记录" in l]
    bot.live_daily_pnl = lambda trades, now_ms: 0.0  # (the stop's figure the records' own: nothing said)
    assert not [l for l in bot.live_text(NOW).split("\n") if "按记录" in l] and "按记录" not in bot.live_status(NOW)["day_note"]


asyncio.run(live_pnl_display())
async def live_orphan_known():
    """LIVE-ORPHAN-KNOWN: a market the bot only priced (live_prefetch / /live test read its details into the cache, no order,
    no record) is not one of its own markets: the operator's manual order resting there is only reported as an unrecorded
    order, never withdrawn by the orphan sweep (it was withdrawn after LIVE_ORPHAN_GRACE_MS)."""
    WEI = 10 ** 18
    bot = make_bot(SIM_WAYS="taker")
    await bot.live_prepare()
    fake = bot.live.api
    await bot.live.market("101")  # what live_prefetch does for a card near the bar: details cached, nothing placed
    assert "101" in bot.live.markets and not any(isinstance(t.get("live"), dict) for t in bot.sim_trades().values())
    fake.open["900"] = {"id": "900", "status": "OPEN", "amount": str(50 * WEI), "amountFilled": "0", "market": {"id": "101"},
                        "order": {"hash": "0xmanual", "side": 0, "tokenId": "1011", "makerAmount": str(20 * WEI), "takerAmount": str(50 * WEI)}}
    assert bot.live_market_of(fake.open["900"]) == "", bot.live_known_markets()
    for t in (NOW + 60_000, NOW + 130_000, NOW + 200_000, NOW + 330_000):  # well past the grace and the sweep interval
        await step(bot, t, hsi(0.70, [("0.50", "100")], [("0.95", "100")], t))
    assert not any(k == "remove" and "900" in ids for k, ids in fake.calls), fake.calls
    assert "900" in fake.open and not any(o.get("id") == "900" for o in bot.live_orphans), bot.live_orphans
    assert [u["id"] for u in bot.live_unknown_open] == ["900"], bot.live_unknown_open  # still reported


asyncio.run(live_orphan_known())


async def live_orphan_by_the_ledgers_index():
    """1.154.39: the pre-open mode's markets and tokens come from its ledger's own index (preopen.Ledger.market_names), not
    from a walk of every record's orders at each sweep — 0.3 s of the event loop a minute for as long as a manual order
    rested on the account (11-24). The sweep judges as before: an unrecorded order on a window the mode quoted — named by
    its market id, or by its outcome token alone — is withdrawn after the grace; one on a market nobody here touched is a
    manual order, reported and left; and a window whose records are gone is none of the bot's any more."""
    import types
    import preopen as P
    bot = make_bot()
    await bot.live_prepare()
    fake = bot.live.api
    led = P.Ledger(":memory:")
    pair = {"slug": "btc-updown-15m-1795000000", "key": "BTC-15M", "name": "BTC 15分涨跌 10:00–10:15", "market_id": "7001", "start_ms": NOW + 3600_000,
            "phase": "active", "price": "0.49", "shares": "10",
            "orders": {side: {"state": "open", "filled": 0.0, "id": f"p{i}", "hash": f"0xpre{i}", "index_set": i + 1,
                              "body": {"data": {"order": {"tokenId": f"7001{i}", "makerAmount": "1", "takerAmount": "2"}}}} for i, side in enumerate(("up", "down"))}}
    led.save(pair)
    bot.preopen = types.SimpleNamespace(ledger=led, unmanaged_rows=lambda rows: rows)  # (none of the orders below is one of the mode's own)
    walks = []
    real = P.Ledger.market_names
    led.market_names = lambda: walks.append(1) or real(led)
    assert bot.live_known_markets() == ({"7001": "BTC 15分涨跌 10:00–10:15"}, {"70010": "BTC 15分涨跌 10:00–10:15", "70011": "BTC 15分涨跌 10:00–10:15"}) and walks == [1]
    order = lambda oid, **more: {"id": oid, "status": "OPEN", "amount": "10", "amountFilled": "0", **more}
    rows = [order("by-id", market={"id": "7001"}, order={"hash": "0xa", "tokenId": "other"}),   # on the window's market
            order("by-token", order={"hash": "0xb", "tokenId": "70011"}),                          # named by its outcome token alone
            order("manual", market={"id": "9999"}, order={"hash": "0xc", "tokenId": "99990"})]    # somebody's own order elsewhere
    fake.open.update({r["id"]: r for r in rows})
    notes = []
    bot.live_notify = lambda text, key="": notes.append(text)
    bot.live_note_unknown(rows, NOW - bot.LIVE_ORPHAN_GRACE_MS - 1)
    assert [bool(bot.live_market_of(r)) for r in rows] == [True, True, False]
    await bot.live_orphan_sweep(NOW)
    removed = sorted(i for k, ids in fake.calls if k == "remove" for i in ids)
    assert removed == ["by-id", "by-token"] and [u["id"] for u in bot.live_unknown_open] == ["manual"] and "manual" in fake.open, (fake.calls, bot.live_unknown_open)
    assert notes and "撤掉 2 张" in notes[-1] and "BTC 15分涨跌 10:00–10:15" in notes[-1], notes
    # the manual one is judged again at every sweep (by the index: nothing is walked), and left
    before = len(walks)
    await bot.live_orphan_sweep(NOW + bot.LIVE_ORPHAN_EVERY_MS)
    assert len(walks) == before + 1 and [u["id"] for u in bot.live_unknown_open] == ["manual"] and removed == sorted(i for k, ids in fake.calls if k == "remove" for i in ids)
    # the window's record gone (never sent: deleted): its market is none of the bot's — an order there is somebody's own
    led.delete(pair["slug"])
    assert bot.live_known_markets() == ({}, {}) and not bot.live_market_of(rows[0])
    led.close()
    print("LIVE_ORPHAN_LEDGER_INDEX_OK")


asyncio.run(live_orphan_by_the_ledgers_index())


async def live_recheck_error():
    """LIVE-RECHECK-ERROR: a hash read that keeps raising (success=false, a 4xx other than 404) no longer holds an unknown
    record past its signed expiry. Before expiry + margin an error is no evidence (still unknown, still reserved); after it
    the expiry backstop decides by the positions: empty → ended EXPIRED and freed; positions unreadable → still held."""
    async def _none(*a, **k): return None
    async def _empty(*a, **k): return []
    async def _noop(ids): return {"removed": [], "noop": list(ids)}
    async def _boom(*a, **k): raise m.RemoteError("Predict 接口返回 success=false：bad hash")
    async def _pos_fail(): raise m.RemoteError("HTTP 500: boom")
    tid = f"{HSI_SLUG}|up|挂"
    mkt = lambda at: hsi(0.70, [("0.55", "300")], [("0.58", "400")], at)
    for positions_fail in (False, True):
        bot = make_bot(SIM_WAYS="maker")
        await bot.live_prepare(); fake = bot.live.api
        await bot.live_prefetch(NOW)
        await step(bot, NOW, mkt(NOW))
        fake.orders, fake.order, fake.remove_orders = _empty, _none, _noop
        for at in (NOW + 10_000, NOW + 20_000, NOW + 30_000, NOW + 65_000):
            await step(bot, at, mkt(at))
        t = bot.sim_trades()[tid]
        assert t["live"]["state"] == "unknown" and bot.live_reserved(t) > 0, t["live"]["state"]
        fake.order = _boom
        fake.positions_rows = []
        if positions_fail:
            fake.positions = _pos_fail
        deadline = bot.live_order_deadline(t)
        assert deadline
        # before expiry + margin: the error is no evidence — held, reserved
        at = deadline + bot.LIVE_UNKNOWN_MARGIN_MS - 60_000
        bot.market.now = at
        await bot.live_recheck(tid, t, {}, {}, None, at)
        assert t["live"]["state"] == "unknown" and bot.live_reserved(t) > 0 and "success=false" in t["live"]["last_error"], t["live"]
        # past it: nothing can fill any more, the positions decide
        at = deadline + bot.LIVE_UNKNOWN_MARGIN_MS + 60_000
        bot.market.now = at
        await bot.live_recheck(tid, t, {}, {}, None, at)
        if positions_fail:
            assert t["live"]["state"] == "unknown" and bot.live_reserved(t) > 0 and "持仓读取失败" in t["live"]["last_error"], t["live"]
        else:
            assert t["live"]["state"] == "done" and t["live"].get("final") == "expired" and t["live"].get("api_status") == "EXPIRED" and bot.live_reserved(t) == 0, t["live"]


asyncio.run(live_recheck_error())

def live_pool_threads():
    """LIVE-POOL-THREADS: Predict's thread pool holds every request the gates above it let through at once (the feed's
    PREDICT_PARALLEL + PredictApi.PARALLEL for each of up to four clients: the bot's own and pre-open's api / cancel_api /
    bulk_api) — with 32 threads a bot order that had its client's priority slot waited in the pool queue behind reads."""
    import time as _time
    import live as _live
    assert m.PREDICT_POOL_WORKERS >= m.PREDICT_PARALLEL + 4 * _live.PredictApi.PARALLEL, m.PREDICT_POOL_WORKERS
    # 1.154.33 (an outside review, CR-07): the clients on it now — the feed, the trader's, the pre-open mode's seven (api, cancel,
    # bulk, snapshot, fresh listings, and two on the borrowed key); the rule taker's run on their own pool (first_pool)
    assert m.PREDICT_POOL_WORKERS >= m.PREDICT_PARALLEL + 8 * _live.PredictApi.PARALLEL, m.PREDICT_POOL_WORKERS
    # 1.155.44: at the most, at Predict's limits of 5,000 a minute (paced here at 3,560 reads and 3,880 orders) — the feed, the trader's
    # own, the mode's two fast clients (its reads, and two orders for each pair placed side by side), its cancel client, its four others
    import math
    import preopen as _pre
    fast = math.ceil(3560 / _pre.FAST_READS_PER) + 2 * math.ceil(3880 / _pre.FAST_WORKERS_PER)
    most = m.PREDICT_PARALLEL + _live.PredictApi.PARALLEL + 2 * fast + _pre.CANCEL_SLOTS + 4 * _live.PredictApi.PARALLEL
    assert m.PREDICT_POOL_WORKERS >= most, (m.PREDICT_POOL_WORKERS, most)

    def fake_get(url, payload=None, timeout=15, headers=None):
        _time.sleep(0.05 if url.endswith("/orders") else 0.8)
        return b"{}"

    async def run():
        bot = _live.PredictApi("https://x.invalid", "k", None)
        pre = [_live.PredictApi("https://x.invalid", "k", None) for _ in range(3)]
        tasks = [asyncio.create_task(m.predict_blocking(fake_get, "https://x.invalid/feed")) for _ in range(m.PREDICT_PARALLEL)]
        tasks += [asyncio.create_task(bot.call("GET", "/read")) for _ in range(_live.PredictApi.READ_PARALLEL)]
        for p in pre:  # pre-open orders / cancels / batch withdrawals fill each client's whole gate
            tasks += [asyncio.create_task(p.call("GET", "/read", priority=True)) for _ in range(_live.PredictApi.PARALLEL)]
        await asyncio.sleep(0.1)
        t0 = _time.monotonic()
        await bot.call("POST", "/orders", {"x": 1}, priority=True)
        took = _time.monotonic() - t0
        await asyncio.gather(*tasks)
        return took

    saved_get, saved_pool = m._http_get, m._PREDICT_POOL
    m._http_get, m._PREDICT_POOL = fake_get, None
    try:
        took = asyncio.run(run())
    finally:
        if m._PREDICT_POOL is not None:
            m._PREDICT_POOL.shutdown(wait=True)
        m._http_get, m._PREDICT_POOL = saved_get, saved_pool
    assert took < 0.3, f"the bot's order waited {took:.2f}s in the Predict pool queue behind reads"


live_pool_threads()
print("AUDIT_LIVE_B_OK")
