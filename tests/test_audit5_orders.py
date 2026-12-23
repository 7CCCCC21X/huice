"""1.154.85 — an outside audit of 11-28 (real orders, cancels, balance reads, redeeming, the start): the findings that held, each
checked here against its fix (fakes only, offline — never Predict, a BNB node or Telegram).

- N01: /live cancel account left an order the pre-open mode (or the rule taker) knows by its hash alone to that owner, whose read
  by the hash may not know it yet: no removal sent, the bid resting, a ✅. Withdrawn by the id the account's list gives;
- X04: the balance was stamped once both of its reads had answered — a fill between the USDT read and the stamp counted nowhere;
- C-01: a read's 429 (Predict's General bucket) held every cancel of that client for the cooldown's twenty seconds;
- C-02: signed in after a start that was not ready, the first orders went out before the account's open orders were ever read;
- NEW-07: /live resume with the pre-open mode's pause write failing raised — an error for an answer, the model trader resumed;
- NEW-08: a redeem whose broadcast got no answer (it may be out, its nonce in doubt) was followed by the next one in the same round.

Run: python tests/test_audit5_orders.py
"""
import asyncio
import copy
import json
import sys
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L
import preopen as p
import rules as R
import test_preopen as tp  # (its controller, market and Api stand-ins: a suite of its own, run only as __main__)

# test_trading's fakes (FakeApi, FakeChain, make_bot …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, step, hsi, market_json, NOW, WEI = T["make_bot"], T["step"], T["hsi"], T["market_json"], T["NOW"], T["WEI"]
MIN = 60_000


class AccountApi:
    """The bot's own client for /live cancel account over the pre-open fake's book (``book``: hash -> row): the account's open
    list is that book's OPEN rows, and a removal takes the rows of the ids named off it."""
    def __init__(self, book: dict):
        self.book, self.removed, self.blocked_until, self.orders_complete = book, [], 0.0, True

    async def orders(self, status="OPEN"):
        return [copy.deepcopy(r) for r in self.book.values() if r["status"] == "OPEN"]

    async def remove_orders(self, ids):
        self.removed.extend(ids)
        hit = [r["id"] for r in self.book.values() if r["id"] in ids and r["status"] == "OPEN"]
        for row in self.book.values():
            if row["id"] in hit:
                row["status"] = "CANCELLED"
        return {"removed": hit, "noop": [i for i in ids if i not in hit]}


def bare_bot(ctl, api):
    """A LiveBot with what /live cancel account reads (as tests/test_preopen.py builds one): the controller, no records of its own."""
    bot = L.LiveBot.__new__(L.LiveBot)
    bot.preopen, bot.sim_trades, bot.stopping, bot.store = ctl, (lambda: {}), asyncio.Event(), m.Store(":memory:")
    bot.live, bot.live_unknown_open = types.SimpleNamespace(ready=True, signed_in=True, api=api), []
    return bot


class CancelAccount(unittest.IsolatedAsyncioTestCase):
    async def finish(self, ctl):
        for task in ctl.settling.values():
            task.cancel()
        await asyncio.gather(*ctl.settling.values(), return_exceptions=True)
        ctl.ledger.close()

    async def test_n01_an_order_known_by_its_hash_alone_is_withdrawn_by_the_lists_id(self):
        ctl, api, clock = tp.controller()
        c = p.candidate(tp.market(), tp.NOW, ctl.owner.config, ctl.settings)
        self.assertEqual(await ctl.place_pair(c), "")
        pair = ctl.ledger.rows[c["slug"]]
        # the down side's answer went missing: no id kept, "unknown" — the order rests on Predict all the same (#2), and Predict's
        # read by the hash does not know it yet
        down = pair["orders"]["down"]
        down.pop("api_hash", None)
        lost = down.pop("id")
        down.update(state="unknown", error="timeout: delivery unknown")
        ctl.ledger.save(pair)

        async def lagging(oid, digest=""):
            return None
        api.order = lagging
        bot = bare_bot(ctl, AccountApi(api.rows))
        text = await bot.live_cancel_command(["account"], tp.NOW)
        # (before: 没有真实挂单可撤 and a green verdict — no removal of #2 from anybody, the bid resting)
        self.assertEqual(bot.live.api.removed, [lost], "withdrawn here, by the id the account's list gives")
        # (1.154.85, at the merge: the mode's order takes the list's id, so the mode's own withdrawal knows it — sent twice at worst,
        # Predict answering the second "nothing to remove" — and does not name it 结果未知, the verdict green)
        self.assertEqual(down.get("id"), lost, "the mode's order took the id the account's list gives")
        self.assertEqual(bot.live_held_by_hash(), set())
        self.assertEqual(api.removed[0], pair["orders"]["up"]["id"], "the side the mode held the id of: the mode's, as before")
        self.assertLessEqual(set(api.removed), {pair["orders"]["up"]["id"], lost})
        self.assertEqual({r["id"]: r["status"] for r in api.rows.values()}, {"1": "CANCELLED", "2": "CANCELLED"})
        self.assertTrue(text.startswith("✅ 预挂或规则吃单只记了哈希、没拿到订单号的挂单 1 张（按账户列表上的订单号撤）：Predict 确认撤掉 1 张"), text)
        self.assertFalse(bot.live_cancel_failed(text))
        await self.finish(ctl)

    async def test_n01_the_rule_takers_too_and_a_stray_said_apart(self):
        ctl, api, _ = tp.controller()
        api.rows.update({"0xrule": {"id": "9100", "order": {"hash": "0xrule"}, "status": "OPEN"},       # the rule taker's, its answer lost
                         "0xruleid": {"id": "9200", "order": {"hash": "0xruleid"}, "status": "OPEN"},   # the rule taker's, by its id
                         "0xstray": {"id": "9300", "order": {"hash": "0xstray"}, "status": "OPEN"}})    # nobody's here
        bot = bare_bot(ctl, AccountApi(api.rows))
        line = "规则吃单：1 张下单结果未知，按哈希现在查不到（可能没下成，也可能还挂着）：规则吃单接着核对，一查到就撤。"

        async def withdraw_all(why):
            return line
        bot.rules = types.SimpleNamespace(withdraw_all=withdraw_all, running=False, recs={
            "w|on": {"mode": "on", "slug": "w", "orders": [{"state": "unknown", "hash": "0xRULE", "shares": 10, "limit": 0.5},
                                                          {"state": "open", "id": "9200", "hash": "0xruleid", "shares": 10, "limit": 0.5}]}})
        bot.RULES_WITHDRAW_S = 2.0
        text = await bot.live_cancel_command(["account"], tp.NOW)
        self.assertEqual(sorted(bot.live.api.removed), ["9100", "9300"], "its order of no id from here; the one it has the id of is its own")
        self.assertIn("账户上无记录的挂单 1 张、预挂或规则吃单只记了哈希、没拿到订单号的挂单 1 张（按账户列表上的订单号撤）：Predict 确认撤掉 2 张", text)
        self.assertTrue(bot.live_cancel_failed(text), "the taker's own word (结果未知) still stands in the verdict")
        await self.finish(ctl)


class Balance(unittest.IsolatedAsyncioTestCase):
    async def test_x04_the_balance_is_stamped_when_its_reads_began(self):
        fill_at = []

        class Chain:
            async def usdt_balance(self, owner=None):
                return 30 * WEI

            async def bnb_balance(self, owner=None):
                await asyncio.sleep(0.05)
                fill_at.append(int(time.time() * 1000))  # a rule order fills $29 while the BNB read is out (the USDT read already answered)
                await asyncio.sleep(0.05)
                return 10 ** 17
        trader = L.LiveTrader(m.Config.from_env({**T["base"], "LIVE": "on", "PREDICT_PRIVATE_KEY": T["KEY"]}))
        trader.chain = Chain()
        began = time.time()
        await trader.refresh_balance()
        self.assertLessEqual(trader.balance[2], fill_at[0] / 1000, "stamped no later than the reads' start")
        self.assertGreaterEqual(trader.balance[2], began)
        # what the rule taker takes off that balance as spent since it was read (RuleTaker.pending_usd): the $29 — it was not
        # in the $30 read (before: stamped after both reads, the fill came "before" the read and counted nowhere)
        taker = types.SimpleNamespace(now=lambda: fill_at[0] + 1_000, owner=types.SimpleNamespace(live=trader), recs={
            "w|on": {"mode": "on", "orders": [{"state": "final", "shares": 29, "filled": 29, "avg": 1.0, "limit": 1.0, "fill_wall": fill_at[0]}]}})
        self.assertAlmostEqual(R.RuleTaker.pending_usd(taker), 29.0)


class Cooldown(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sent, self.refuse = [], set()
        self.plain = m._http_get

        def http(url, payload=None, timeout=15, headers=None):
            path = url.split("/v1", 1)[-1] if "/v1" in url else url
            self.sent.append(path)
            if path in self.refuse:
                raise m.RemoteError("HTTP 429: Too Many Requests")
            if path == "/orders/remove":
                return json.dumps({"success": True, "data": {"removed": payload["data"]["ids"], "noop": []}}).encode()
            return json.dumps({"success": True, "data": {"id": 1, "outcomes": []}}).encode()
        m._http_get = http

    def tearDown(self):
        m._http_get = self.plain

    def api(self):
        api = L.PredictApi("https://api.example/v1", "k", None)
        api.jwt, api.jwt_exp = "t", 0  # (signed in: no sign-in request on a cancel's way)
        return api

    async def test_c01_a_reads_429_does_not_hold_a_cancel(self):
        api = self.api()
        self.refuse.add("/markets/7")
        with self.assertRaises(m.RemoteError):
            await api.market("7")  # a General read answered 429: the client's twenty seconds
        self.assertGreater(api.blocked_until - time.monotonic(), 15)
        self.sent.clear()
        self.assertEqual(await api.remove_orders(["55"]), {"removed": ["55"], "noop": []})  # (before: 限流冷却中, nothing sent)
        self.assertEqual(self.sent, ["/orders/remove"])
        for blocked in (lambda: api.create_order({"data": {"order": {"hash": "0xh"}}}), lambda: api.orders("OPEN"), lambda: api.market("8")):
            with self.assertRaises(m.RemoteError) as caught:
                await blocked()
            self.assertIn("限流冷却中", str(caught.exception), "a new order and the reads wait it out, as ever")
        self.assertEqual(self.sent, ["/orders/remove"], "nothing else went out")
        # a cancel Predict refuses all the same (its Trading bucket full too): the next ones wait as before
        self.refuse.add("/orders/remove")
        with self.assertRaises(m.RemoteError):
            await api.remove_orders(["56"])
        self.sent.clear()
        with self.assertRaises(m.RemoteError) as caught:
            await api.remove_orders(["57"])
        self.assertIn("限流冷却中", str(caught.exception))
        self.assertEqual(self.sent, [])

    async def test_c01_a_trading_429_or_a_shared_cooldown_still_holds_it(self):
        api = self.api()
        self.refuse.add("/orders")
        with self.assertRaises(m.RemoteError):
            await api.create_order({"data": {"order": {"hash": "0xh"}}})  # an order: Predict's Trading bucket (下单撤单)
        self.sent.clear()
        with self.assertRaises(m.RemoteError) as caught:
            await api.remove_orders(["55"])
        self.assertIn("限流冷却中", str(caught.exception))
        self.assertEqual(self.sent, [])
        # 1.155.10 (outside audits, 12-04: B P1-01 e): an order read's 429 is its own group's (订单, said apart since 1.154.97) — it
        # held the cancels as an order's would (this test's case until then); now as a General one: the cancel goes, the rest waits
        reader = self.api()
        self.refuse.add("/orders/0xabc")
        with self.assertRaises(m.RemoteError):
            await reader.order("", "0xabc")
        self.sent.clear()
        self.assertEqual(await reader.remove_orders(["55"]), {"removed": ["55"], "noop": []})
        with self.assertRaises(m.RemoteError) as caught:
            await reader.orders("OPEN")
        self.assertIn("限流冷却中", str(caught.exception))
        self.assertEqual(self.sent, ["/orders/remove"])
        other = self.api()
        other.blocked_until = time.monotonic() + 30  # another client's cooldown on the key, shared (preopen.safe_api, KeyLending)
        with self.assertRaises(m.RemoteError):
            await other.remove_orders(["55"])
        # ...and one a General answer began, then lengthened by such a cooldown: held too
        third = self.api()
        self.refuse.add("/markets/9")
        with self.assertRaises(m.RemoteError):
            await third.market("9")
        self.sent.clear()
        third.blocked_until += 30
        with self.assertRaises(m.RemoteError):
            await third.remove_orders(["55"])
        self.assertEqual(self.sent, [])


class Start(unittest.IsolatedAsyncioTestCase):
    async def test_c02_no_order_before_the_accounts_orders_were_ever_read(self):
        bot = make_bot(SIM_WAYS="maker")
        fake = bot.live.api

        async def down():
            raise m.RemoteError("HTTP 503: down")
        fake.ensure_auth = down
        await bot.live_prepare()  # the start's sign-in fails: not ready, the open orders not read
        self.assertFalse(bot.live.ready)
        self.assertEqual((bot.live_synced_at, bot.live_sync_failed_ms), (0, 0))
        self.assertEqual(bot.live_send_hold(NOW), "账户订单尚未同步成功，暂不开新仓")  # (before: "" — 0 and 0 held nothing)
        del fake.ensure_auth
        bot.live_last_signin = -1e9  # a minute on: the step signs in again
        creates_at_read = []
        listed = fake.orders

        async def orders(status="OPEN", **kw):
            creates_at_read.append(sum(1 for c in fake.calls if c[0] == "create"))
            return await listed(status, **kw)
        fake.orders = orders
        await step(bot, NOW, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW))
        self.assertTrue(bot.live.ready)
        self.assertEqual(creates_at_read[:1], [0], "the account's open orders read before any order went out")
        self.assertEqual(sum(1 for c in fake.calls if c[0] == "create"), 0, "nothing sent in the step that signed in")
        self.assertEqual(bot.live_send_hold(NOW), "")
        await step(bot, NOW + 5_000, hsi(0.70, [("0.55", "300")], [("0.58", "400")], NOW + 5_000))
        self.assertEqual(sum(1 for c in fake.calls if c[0] == "create"), 1, "the next step sends it")


class Resume(unittest.IsolatedAsyncioTestCase):
    async def test_new07_a_failing_preopen_write_is_said_not_raised(self):
        bot = make_bot(SIM_WAYS="maker")
        await bot.live_prepare()
        await bot.live_action("pause", ["测试"], NOW)
        bot.store.put("live:killed", {"day": m.beijing_day(NOW / 1000), "at": NOW, "why": "今日亏损 −$60.00 超过上限"})  # today's loss stop standing too

        def pause(value=None):
            if value is not None:
                raise OSError("database or disk is full")
            return True
        bot.preopen = types.SimpleNamespace(manual_pause=True, ledger=types.SimpleNamespace(pause=pause), daily_pnl=lambda *a: 0.0)
        bot.preopen_active = lambda: False
        text = await bot.live_action("resume", [], NOW)  # (before: raised OSError — and the model trader was resumed all the same)
        self.assertTrue(text.startswith("▶️ 真实交易已恢复"), text)
        self.assertIn("同时解除了今日亏损停机", text)
        self.assertIn("⚠️ 预挂的恢复没写进数据库（database or disk is full）：这次运行里已恢复，写得进去后自动补记；在那之前机器人重启的话，仍是暂停", text)
        self.assertEqual((bot.live_paused(), bot.preopen.manual_pause), ("", False))
        self.assertTrue(bot.store.get("live:killed").get("resumed"))


def won(mid):
    raw = {**market_json(str(mid), status="RESOLVED"), "conditionId": "0x" + f"{int(mid):064x}"}
    raw["outcomes"] = [{**o, "status": "WON" if o["indexSet"] == 1 else "LOST"} for o in raw["outcomes"]]
    return raw


def held(mid):
    return {"id": f"p{mid}:1", "market": {"id": int(mid), "title": f"window {mid}"}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(10 * WEI)}


class Node(L.Chain):
    """The REAL Chain (send, wait, redeem; the SDK's test key) over a scripted JSON-RPC node whose first eth_sendRawTransaction
    answer is lost on the way (its gateway's 502: the transaction may have been taken). It mines what it takes; its pending
    nonce stays where it was (it never saw that first one)."""
    def __init__(self, wallet):
        super().__init__("https://rpc.invalid", wallet)
        self.sent = []

    async def rpc(self, method, params):
        if method == "eth_sendRawTransaction":
            self.sent.append(params[0])
            if len(self.sent) == 1:
                raise m.RemoteError("HTTP 502: Bad Gateway")
            return "0x" + f"{len(self.sent):064x}"
        if method == "eth_getTransactionReceipt":
            return {"blockNumber": "0x10", "status": "0x1"}
        return {"eth_getTransactionCount": "0x1", "eth_gasPrice": "0x3b9aca00", "eth_estimateGas": "0x5208", "eth_getBalance": hex(10 ** 17),
                "eth_call": "0x" + "0" * 63 + "1"}[method]

    async def wait(self, tx_hash, timeout=120.0):
        return await super().wait(tx_hash, timeout=5)


class Redeem(unittest.IsolatedAsyncioTestCase):
    async def test_new08_nothing_more_sent_after_a_broadcast_that_got_no_answer(self):
        bot = make_bot()
        await bot.live_prepare()
        fake = bot.live.api
        fake.positions_rows = [held(mid) for mid in (501, 502, 503)]
        fake.markets.update({str(mid): won(mid) for mid in (501, 502, 503)})
        node = bot.live.chain = Node(bot.live.wallet)
        bot.live_notify = lambda text, key="": None
        self.assertEqual(await bot.live_redeem(NOW), [])
        self.assertEqual(len(node.sent), 1, "one transaction of a nonce in doubt, none beside it")  # (before: 3)
        self.assertEqual(bot.live_redeem_last["counts"], {"failed": 1, "claimable": 2})
        self.assertEqual([k for k, _ in bot.store.items(bot.REDEEM_SENT)], [bot.REDEEM_SENT + "501:1"], "its note kept: it may be out")
        self.assertIn("一笔领取交易发出时没收到节点的答复（可能已发出），这一轮其余的先不发", bot.live_redeem_summary(bot.live_redeem_last))
        # the next round: the first one looked up by its note (mined: booked with its own hash), the other two sent
        done = await bot.live_redeem(NOW + 10 * MIN)
        self.assertEqual(len(node.sent), 3)
        self.assertEqual(bot.live_redeem_last["counts"], {"redeemed": 3}, (done, bot.live_redeem_last))
        # a receipt that did not come in time holds the round as before (RDM-ROUND-LOCK-STALL), said as before
        self.assertIn("一笔领取交易没在时限内上链", bot.live_redeem_summary({"counts": {"claimable": 1}, "held": "x"}))



class StopVerdict(unittest.TestCase):
    """1.154.85 (N01, at the merge): the pre-open line naming an order of unknown answer (结果未知, withdraw_all) turns the
    emergency stop's verdict red, as its 没撤成 did; an empty line stays green."""
    def test_unknown_answer_is_not_withdrawn(self):
        import types
        import live as L
        verdict = lambda line: L.LiveBot.live_cancel_failed(types.SimpleNamespace(live_cancel_lines={"preopen": line}), "✅ 已撤")
        self.assertTrue(verdict("预挂单有 1 张下单结果未知（签名到期前可能还挂着）"))
        self.assertTrue(verdict("预挂：1 张没撤成"))
        self.assertFalse(verdict(""))
        self.assertFalse(verdict("预挂：撤掉 12 张"))

if __name__ == "__main__":
    suites = [unittest.defaultTestLoader.loadTestsFromTestCase(case) for case in (CancelAccount, Balance, Cooldown, Start, Resume, Redeem, StopVerdict)]
    result = unittest.TextTestRunner().run(unittest.TestSuite(suites))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("AUDIT5_ORDERS_OK")
