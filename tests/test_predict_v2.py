"""1.155.37 — Predict's new protocol (its changelog of 12-17), the ground floor: the order it signs (one Exchange, eight fields, the
outcome's positionId, no fee) checked against the docs' own type hash and struct hash; a Predict account's signature wrapped as every
one of its signatures; the amounts and the expiry Predict accepts; the /v2 order endpoints on the API's root, counted among the orders
for the rate limits; the new Exchange's USDT allowance read, set by --approve and shown; and /live ptest — a post-only bid of a dollar
placed on a market of the new protocol, read back by its hash, removed and read once more. Nothing trades the new protocol yet:
1.155.36 still passes its rounds over.

Offline. Run: python tests/test_predict_v2.py
"""
import asyncio
import copy
import json
import pathlib
import sys
import time
import types
import unittest
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402

HTTP_GET = m._http_get  # the HTTP layer itself (test_trading's head, run below, puts its fake in main in its place)

# test_trading's fakes (make_bot, FakeApi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)

KEY = "0x" + "11" * 32
DOCS_ORDER = {"salt": "123456789", "maker": "0x1111111111111111111111111111111111111111", "positionId": "1000000000000000000",
              "makerAmount": "4000000000000000000", "takerAmount": "10000000000000000000", "side": 0, "expiration": 1800000000,
              "builder": L.ZERO_HASH}
SLUG = "bitcoin-above-44-500-on-december-18th-2026"
POSITION = "37134542154468446371519839651390498563547131063486009096386271516094117624521"


def clear() -> None:
    m.PROTOCOLS.clear()
    m.PROTOCOL_TOKENS.clear()
    m.PROTOCOL_SKIPS.clear()


class V2Api(T["FakeApi"]):
    """test_trading's Predict, plus a category and its book read with call() and the /v2 order endpoints."""

    def __init__(self, protocol="PREDICT", bids=((0.30, 100),), asks=((0.35, 100),), decimals=2):
        super().__init__()
        self.protocol, self.bids, self.asks, self.decimals = protocol, bids, asks, decimals
        self.v2: dict[str, dict] = {}  # hash -> the order's record
        self.v2_calls: list = []
        self.refuse = ""     # POST /v2/orders answers success=false with this code
        self.lose = False    # POST /v2/orders: the answer lost (the order taken)
        self.pending = False  # POST /v2/orders/remove: accepted, the book's confirmation to come

    async def call(self, method, path, payload=None, timeout=12, priority=False):
        self.v2_calls.append((method, path))
        if path == f"/categories/{SLUG}":
            return {"success": True, "data": {"slug": SLUG, "title": "Bitcoin above 44,500 on December 18th?", "protocol": self.protocol, "markets": [
                {"id": 5306149, "title": "Bitcoin above 44,500 on December 18th?", "conditionId": "0xc", "tradingStatus": "OPEN",
                 "decimalPrecision": self.decimals, "feeRateBps": 200, "makerFeeBps": 0, "feeExponent": 1,
                 "outcomes": [{"name": "Yes", "indexSet": 1, "onChainId": POSITION, "positionId": POSITION},
                              {"name": "No", "indexSet": 2, "onChainId": "7", "positionId": "7"}]}]}}
        if path == "/markets/5306149/orderbook":
            return {"success": True, "data": {"bids": [list(b) for b in self.bids], "asks": [list(a) for a in self.asks]}}
        raise m.RemoteError(f"HTTP 404: {path}")

    async def create_predict_order(self, body):
        self.v2_calls.append(("create", copy.deepcopy(body)))
        if self.refuse:
            raise L.OrderRejected(f"下单被拒绝：HTTP 400: {self.refuse}")
        digest = body["order"]["hash"]
        self.v2[digest] = {"id": "56787576552609415", "hash": digest, "status": "OPEN", "amount": body["order"]["takerAmount"],
                           "amountFilled": "0", "statusReason": None, "removalLockedUntil": None}
        if self.lose:
            raise m.RemoteError("timeout: delivery unknown")
        return {"order_id": "56787576552609415", "hash": digest, "removal_locked_until": None}

    async def remove_predict_orders(self, ids):
        self.v2_calls.append(("remove", list(ids)))
        removed = []
        for row in self.v2.values():
            if row["id"] in ids and row["status"] == "OPEN":
                if not self.pending:
                    row.update(status="CANCELLED", statusReason="USER")
                removed.append(row["id"])
        return {"removed": [] if self.pending else removed, "noop": [i for i in ids if i not in removed], "rejected": [],
                "pending": removed if self.pending else []}

    async def predict_order(self, hash_):
        self.v2_calls.append(("read", hash_))
        row = self.v2.get(hash_.lower())
        return dict(row) if row else None


class Client(L.PredictApi):
    """The real client, its sending replaced: what each request was, and a canned answer."""

    def __init__(self, base, answers=None):
        super().__init__(base, "k", None)
        self.sent, self.answers = [], answers or {}

    async def send(self, method, path, payload, timeout):
        self.sent.append((method, path, copy.deepcopy(payload), self.url(path)))
        answer = self.answers.get((method, path.split("?", 1)[0]))
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer if answer is not None else {"success": True, "data": {}})


class Answer:
    """An HTTP answer as http.client gives it (status, body, headers)."""

    def __init__(self, status, body):
        self.status, self.body, self.will_close = status, body, True

    def read(self, n=-1):
        chunk, self.body = (self.body, b"") if n is None or n < 0 else (self.body[:n], self.body[n:])
        return chunk

    def getheader(self, name, default=None):
        return {"Content-Type": "application/json"}.get(name, default)

    def isclosed(self):
        return not self.body


class Conn:
    """A kept-alive connection (the HTTP layer's own way, as on Railway: no proxy) answering from ``answers``; ``asked`` its requests."""
    answers: list = []
    asked: list = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.sock, self.closed = host, None, False

    def request(self, method, path, body=None, headers=None):
        Conn.asked.append((method, path))
        self.sock = self.sock or types.SimpleNamespace(settimeout=lambda t: None)

    def getresponse(self):
        return Conn.answers.pop(0)

    def close(self):
        self.closed = True


class Served(urllib.request.BaseHandler):
    """urllib's way (a proxy set): every https request answered with ``answer`` (status, body)."""
    handler_order = 100
    answer = (200, b"{}")

    def https_open(self, req):
        status, body = Served.answer
        headers = urllib.request.http.client.HTTPMessage()
        headers["Content-Type"] = "application/json"
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "refused", headers, __import__("io").BytesIO(body))
        return urllib.request.addinfourl(__import__("io").BytesIO(body), headers, req.full_url, status)


REFUSAL = json.dumps({"success": False, "code": 400, "error": "create_order_min_order_value_not_met",
                      "message": "Order value 0.5 is below the minimum of 1", "timestamp": "2026-12-18T00:00:00Z"}).encode()


class PredictV2Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clear()

    def tearDown(self):
        clear()

    def test_the_order_and_its_signature(self):
        """The docs' own type hash and struct hash; the order hash on mainnet's Exchange; a plain wallet's signature recovers to it, a
        Predict account's is the Kernel-wrapped 86 bytes (0x01, the ECDSA validator, the signature) as for its legacy orders."""
        from eth_account import Account
        from eth_account.messages import encode_typed_data
        from eth_utils import keccak
        types_ = "Order(" + ",".join(f"{kind} {name}" for name, kind in L.PREDICT_ORDER_TYPES) + ")"
        self.assertEqual("0x" + keccak(text=types_).hex(), "0x9ab1ba8d65955fd76cf6c006a1e569783857baf3681420f06fe2b89358a7a531")
        wallet = L.Wallet(KEY, 56)
        typed = encode_typed_data(full_message=wallet.predict_typed_data(DOCS_ORDER))
        self.assertEqual("0x" + typed.body.hex(), "0x77e55d846aa0d0b7969e0e4cefa01c12ed49e77b421b5289c3c4326a15330473", "the docs' struct hash")
        self.assertEqual(wallet.predict_typed_data(DOCS_ORDER)["domain"],
                         {"name": "predict.fun Exchange", "version": "1", "chainId": 56, "verifyingContract": "0x00000000009b45227835cf7dFfe6385d4EE937CC"})
        self.assertEqual(wallet.predict_order_hash(DOCS_ORDER), "0x1b007f081b18b73acb67177f17af98991d8c94b9e816b1deb6e2bbf2d6732cb7")
        digest, signature = wallet.sign_predict_order(DOCS_ORDER)
        self.assertEqual(digest, wallet.predict_order_hash(DOCS_ORDER))
        self.assertEqual(Account.recover_message(typed, signature=signature), wallet.signer)
        testnet = L.Wallet(KEY, 97)
        self.assertEqual(testnet.predict_typed_data(DOCS_ORDER)["domain"]["verifyingContract"], "0x888888aE7C528E2Cff3118c9035AF526829Ddb5D")
        self.assertNotEqual(testnet.predict_order_hash(DOCS_ORDER), digest, "another chain, another Exchange: another hash")
        account = L.Wallet(KEY, 56, predict_account="0x" + "22" * 20)
        wrapped = account.sign_predict_order({**DOCS_ORDER, "maker": account.maker})
        self.assertEqual(len(bytes.fromhex(wrapped[1][2:])), 86)
        self.assertEqual(wrapped[1], account.kernel_sign_plain(wrapped[0]), "a Predict account signs the hash as it signs every hash of its")
        legacy = wallet.typed_data({**DOCS_ORDER, "signer": wallet.signer, "taker": L.ZERO_ADDRESS, "tokenId": "1", "nonce": "0",
                                    "feeRateBps": "200", "signatureType": 0}, False, False)
        self.assertNotEqual(legacy["domain"]["name"], "predict.fun Exchange", "the legacy orders keep their own domain")

    def test_amounts_and_the_order(self):
        """A bid gives price × shares exactly; the price on the market's tick (decimalPrecision), above 0 and under $1; the shares to
        the hundredth; the expiry two minutes to thirty days ahead; a positionId of digits."""
        a = L.predict_limit_amounts(True, L.to_wei("0.40"), L.to_wei(10), 2)
        self.assertEqual((a["maker"], a["taker"], a["price"]), (4 * L.WEI, 10 * L.WEI, L.to_wei("0.40")))
        ask = L.predict_limit_amounts(False, L.to_wei("0.40"), L.to_wei(10), 2)
        self.assertEqual((ask["maker"], ask["taker"]), (10 * L.WEI, 4 * L.WEI))
        self.assertEqual(L.predict_limit_amounts(True, L.to_wei("0.405"), L.to_wei(10), 3)["maker"], L.to_wei("4.05"))
        self.assertEqual(L.predict_limit_amounts(True, L.to_wei("0.40"), L.to_wei("10.019"), 2)["taker"], L.to_wei("10.01"), "the hundredth, rounded down")
        for bad in ((L.to_wei("0.405"), L.to_wei(10), 2), (0, L.to_wei(10), 2), (L.WEI, L.to_wei(10), 2), (L.to_wei("0.4"), L.to_wei("0.009"), 2)):
            with self.assertRaises(ValueError, msg=str(bad)):
                L.predict_limit_amounts(True, *bad)
        wallet = L.Wallet(KEY, 56)
        now = 1_800_000_000
        order = L.build_predict_order(wallet, "123", a["maker"], a["taker"], now + 600, salt=7, now_s=now)
        self.assertEqual(order, {"salt": "7", "maker": wallet.maker, "positionId": "123", "makerAmount": str(4 * L.WEI),
                                 "takerAmount": str(10 * L.WEI), "side": 0, "expiration": now + 600, "builder": L.ZERO_HASH})
        self.assertTrue(int(L.build_predict_order(wallet, "123", 1, 1, now + 600, now_s=now)["salt"]) < L.MAX_SALT)
        for expiry in (now + 119, now + 30 * 86_400 + 1):
            with self.assertRaises(ValueError):
                L.build_predict_order(wallet, "123", 1, 1, expiry, now_s=now)
        L.build_predict_order(wallet, "123", 1, 1, now + 120, now_s=now)
        L.build_predict_order(wallet, "123", 1, 1, now + 30 * 86_400, now_s=now)
        for position in ("", "0x1f", "12a", "0"):
            with self.assertRaises(ValueError, msg=position):
                L.build_predict_order(wallet, position, 1, 1, now + 600, now_s=now)
        with self.assertRaises(ValueError):
            L.build_predict_order(wallet, "123", 0, 1, now + 600, now_s=now)
        with self.assertRaises(ValueError):
            L.build_predict_order(wallet, "123", 1, 1, now + 600, side=2, now_s=now)

    async def test_the_v2_endpoints(self):
        """/v2 on the API's root (mainnet and testnet), the legacy paths under /v1 as ever; /v2's orders counted among the orders (the
        Trading bucket, its pace), a removal under /v2 let through a General cooldown as /v1's is; the bodies not wrapped in data;
        the answers read: the order id kept as the string it is, the four lists of a removal, one order by its hash (404: none)."""
        c = Client("https://api.predict.fun/v1")
        self.assertEqual(c.url("/v2/orders"), "https://api.predict.fun/v2/orders")
        self.assertEqual(c.url("/orders"), "https://api.predict.fun/v1/orders")
        self.assertEqual(Client("https://api-testnet.predict.fun/v1").url("/v2/orders/remove"), "https://api-testnet.predict.fun/v2/orders/remove")
        for method, path in (("POST", "/v2/orders"), ("POST", "/v2/orders/remove"), ("GET", "/v2/orders/0xabc"), ("GET", "/v2/orders?status=OPEN")):
            self.assertTrue(m.predict_trading(method, path), path)
            self.assertEqual(m.predict_group(method, path), "下单撤单" if method == "POST" else "订单")
        self.assertFalse(m.predict_trading("GET", "/v2/account/activity"))
        c.blocked_until = time.monotonic() + 20
        c.note_bucket("general_until", c.blocked_until)
        self.assertEqual((c.cooling("POST", "/v2/orders/remove"), c.cooling("POST", "/orders/remove")), (0.0, 0.0), "a read's cooldown holds no cancel")
        self.assertGreater(c.cooling("POST", "/v2/orders"), 0)
        c.blocked_until = 0.0
        refused = []
        token = L.ORDER_SEND_CHECK.set(lambda: refused.append(1) or "决定已过时")
        try:
            with self.assertRaises(L.SendRefused):
                await L.PredictApi.send(c, "POST", "/v2/orders", {}, 5)  # (the real send: judged before anything leaves)
        finally:
            L.ORDER_SEND_CHECK.reset(token)
        self.assertEqual(refused, [1], "the order judged again inside its slot, as /v1's")
        went = []

        async def blocking(fn, *args, pool=None):
            went.append((args[0], pool))
            return json.dumps({"success": True, "data": {}})

        real = m.predict_blocking
        m.predict_blocking = blocking
        try:  # (the real send, as an order or a read goes out: /v2 on the API's root, on the client's own threads where it has them)
            await L.PredictApi.send(c, "GET", "/v2/orders/0xabc", None, 5)
            c.pool = "the rule taker's"
            await L.PredictApi.send(c, "POST", "/v2/orders", {}, 5)
            await L.PredictApi.send(c, "GET", "/orders/1", None, 5)
        finally:
            m.predict_blocking = real
            c.__dict__.pop("pool", None)
        self.assertEqual(went, [("https://api.predict.fun/v2/orders/0xabc", None), ("https://api.predict.fun/v2/orders", "the rule taker's"),
                                ("https://api.predict.fun/v1/orders/1", "the rule taker's")])
        c = Client("https://api.predict.fun/v1", {
            ("POST", "/v2/orders"): {"success": True, "data": {"orderId": "56787576552609415", "orderHash": "0xABC", "removalLockedUntil": None}},
            ("POST", "/v2/orders/remove"): {"removed": ["1"], "noop": ["2"], "rejected": ["3"], "pending": ["4"]},
            ("GET", "/v2/orders/0xabc"): {"success": True, "data": {"id": "56787576552609415", "status": "OPEN", "amount": "10", "amountFilled": "0"}},
            ("GET", "/v2/orders/0xgone"): m.RemoteError("HTTP 404: not found"),
            ("GET", "/v2/orders"): {"success": True, "data": [{"id": "9", "hash": "0x9", "status": "OPEN"}], "cursor": None}})
        c.jwt, c.jwt_exp = "jwt", int(time.time()) + 3600
        placed = await c.create_predict_order({"order": {"hash": "0xabc"}, "price": "1", "timeInForce": "GTD"})
        self.assertEqual(placed, {"order_id": "56787576552609415", "hash": "0xabc", "removal_locked_until": None})
        self.assertEqual(c.sent[-1][:3], ("POST", "/v2/orders", {"order": {"hash": "0xabc"}, "price": "1", "timeInForce": "GTD"}))
        self.assertEqual(c.sent[-1][3], "https://api.predict.fun/v2/orders")
        self.assertEqual(await c.remove_predict_orders(["1", "2", "3", "4"]), {"removed": ["1"], "noop": ["2"], "rejected": ["3"], "pending": ["4"]})
        self.assertEqual(c.sent[-1][2], {"ids": ["1", "2", "3", "4"]}, "not wrapped in data")
        with self.assertRaises(ValueError):
            await c.remove_predict_orders([str(i) for i in range(101)])
        self.assertEqual((await c.predict_order("0xabc"))["status"], "OPEN")
        self.assertIsNone(await c.predict_order("0xgone"))
        self.assertEqual([r["id"] for r in await c.predict_orders()], ["9"])
        self.assertTrue(c.predict_orders_complete)
        self.assertIn("first=50", c.sent[-1][1], "a page size /v2 takes (1–150)")
        c.answers[("POST", "/v2/orders")] = {"success": False, "error": "create_order_hash_mismatch", "message": "hash differs"}
        with self.assertRaises(L.OrderRejected) as caught:
            await c.create_predict_order({"order": {}})
        self.assertIn("create_order_hash_mismatch", str(caught.exception))
        c.answers[("POST", "/v2/orders")] = {"success": True}
        with self.assertRaises(m.RemoteError) as caught:
            await c.create_predict_order({"order": {}})
        self.assertNotIsInstance(caught.exception, L.OrderRejected, "an answer that says nothing is no refusal: looked for by its hash")

    async def test_the_new_exchange_allowance(self):
        """The new Exchange's USDT allowance: one step of its own (no outcome-token operator: the Exchange moves positions itself), read
        beside the four, shown on its own; --approve sends it after the legacy tracks, the check lists it."""
        chain = types.SimpleNamespace(addresses=L.ADDRESSES[56])
        steps = L.Chain.approval_steps(chain, False, predict=True)
        self.assertEqual(steps, [("USDT 额度 → 新协议交易所", "20", "PREDICT_EXCHANGE")])
        self.assertEqual(len(L.Chain.approval_steps(chain, False)), 5, "the legacy track as before")
        bot = T["make_bot"]()
        await bot.live_prepare()
        read = []
        real = bot.live.chain.allowance

        async def allowance(key, owner=None):
            read.append(key)
            return 0 if key == "PREDICT_EXCHANGE" else await real(key, owner)
        bot.live.chain.allowance = allowance
        await bot.live.refresh_approvals()
        self.assertIn("PREDICT_EXCHANGE", read)
        self.assertEqual((bot.live.approvals["PREDICT_EXCHANGE"], bot.live.approvals["CTF_EXCHANGE"]), (False, True))
        self.assertEqual(bot.live.approvals_ok(), (True, True), "the legacy tracks' verdict untouched by the new one")
        self.assertIn("｜新协议交易所 ✗", "\n".join(bot.live.summary_lines()))
        sent = []

        class Chain:
            redeem_max_gas = 0

            async def bnb_balance(self):
                return 10 ** 17

            async def set_approvals(self, yb=False, log=None, predict=False):
                sent.append("predict" if predict else ("yb" if yb else "std"))
                return [("x", "已授权")]
        trader = types.SimpleNamespace(chain=Chain(), wallet=types.SimpleNamespace(maker="0x1", kind="普通钱包", signer="0x1"))
        real_trader = L.LiveTrader
        L.LiveTrader = lambda config: trader
        try:
            self.assertEqual(await L.live_approve(bot.config), 0)
            self.assertEqual(sent, ["std", "yb", "predict"])
            sent.clear()
            failing = Chain()

            async def set_approvals(yb=False, log=None, predict=False):
                sent.append("predict" if predict else ("yb" if yb else "std"))
                return [("x", "失败：no gas")] if not yb and not predict else [("x", "已授权")]
            failing.set_approvals = set_approvals
            trader.chain = failing
            self.assertEqual(await L.live_approve(bot.config), 1)
            self.assertEqual(sent, ["std", "yb"], "a legacy step that failed: the new one not sent after it (no gas, a wrong key: the same)")
            sent.clear()
            self.assertEqual(await L.live_approve(bot.config, yield_bearing=False), 1)
            self.assertEqual(sent, ["std"], "one track asked for: that one alone")
        finally:
            L.LiveTrader = real_trader

    async def test_the_check_the_help_and_the_change_log(self):
        """--live-check lists the new Exchange's allowance (MISSING: legacy markets unaffected); /live's help names ptest; a ptest sent
        on Telegram is one of the changes logged and told (1.155.34), as a test is."""
        import contextlib
        import io

        class Trader:
            wallet = types.SimpleNamespace(signer="0x1", maker="0x1", kind="普通钱包")
            ready = False

            def __init__(self):
                async def ok():
                    return None
                self.sign_in = self.verify_account = self.refresh_balance = self.refresh_approvals = ok
                self.chain = types.SimpleNamespace(check_approvals=self.check)

            def summary_lines(self):
                return []

            async def check(self, yb=False, predict=False):
                return [("USDT 额度 → 新协议交易所", False)] if predict else [("x", True)]
        real_trader = L.LiveTrader
        L.LiveTrader = lambda config: Trader()
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                await L.live_check(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}))
        finally:
            L.LiveTrader = real_trader
        self.assertIn("MISSING 授权 USDT 额度 → 新协议交易所（新协议，没有也不影响旧协议市场）", out.getvalue())
        bot = T["make_bot"]()
        await bot.live_prepare()
        self.assertIn("ptest <新协议市场链接>", bot.live_text(bot.market.now_ms()))
        self.assertIn("ptest", m.Bot.TELEGRAM_CHANGES["/live"])

    async def ptest_bot(self, api):
        bot = T["make_bot"]()
        await bot.live_prepare()
        bot.live.api = api
        notes = []
        bot.live_notify = lambda text, key="", **kw: notes.append(text) or True
        return bot, notes

    async def test_the_new_protocol_order_test(self):
        """/live ptest on a market of the new protocol: a post-only GTD bid under the best bid worth the 1 USDT minimum, its body as
        /v2 takes it (not wrapped, the price a wei string, CANCEL_TAKER, builder null, the hash this bot worked out), read back by that
        hash, removed, read again: CANCELLED — the verdict ok, nothing left to look for."""
        api = V2Api()
        bot, notes = await self.ptest_bot(api)
        text = await bot.live_action("ptest", [f"https://predict.fun/market/{SLUG}"], bot.market.now_ms())
        self.assertIn("1/4 下单成功：订单 #56787576552609415", text)
        self.assertIn("2/4 按哈希读回：status OPEN", text)
        self.assertIn("3/4 撤单：已撤", text)
        self.assertIn("4/4 最终状态：CANCELLED（USER），成交 0/50 份", text)
        self.assertFalse(bot.live_test_failed)
        body = next(b for kind, b in api.v2_calls if kind == "create")
        self.assertEqual(set(body), {"order", "price", "timeInForce", "isPostOnly", "selfTradePrevention"})
        self.assertEqual((body["price"], body["timeInForce"], body["isPostOnly"], body["selfTradePrevention"]), (str(L.to_wei("0.02")), "GTD", True, "CANCEL_TAKER"))
        o = body["order"]
        self.assertEqual((o["positionId"], o["makerAmount"], o["takerAmount"], o["side"], o["builder"]), (POSITION, str(L.WEI), str(50 * L.WEI), 0, None))
        self.assertEqual(o["hash"], bot.live.wallet.predict_order_hash({**{k: v for k, v in o.items() if k not in ("signature", "hash")}, "builder": L.ZERO_HASH}).lower())
        self.assertTrue(isinstance(o["expiration"], int) and 590 <= o["expiration"] - bot.market.now_ms() // 1000 <= 600)
        self.assertEqual(bot.store.get(bot.LIVE_TEST_OPEN), {}, "known off the book: nothing kept")
        self.assertEqual(m.PROTOCOLS.get(SLUG), "PREDICT")
        self.assertEqual(notes[-1], text)

    async def test_the_new_protocol_test_refuses_and_keeps(self):
        """Refused before anything is sent: a legacy market, a price at or above the best bid, under 1 USDT, the new Exchange's allowance
        short. Predict's refusal reported with the body (no signature); an answer lost, found by its hash and removed; a removal only
        accepted (pending) kept for the next test, which looks it up under /v2 and withdraws it."""
        bot, _ = await self.ptest_bot(V2Api(protocol="LEGACY"))
        self.assertIn("不是新协议的市场", await bot.live_action("ptest", [SLUG], bot.market.now_ms()))
        api = V2Api()
        bot, _ = await self.ptest_bot(api)
        self.assertIn("不低于盘口最高买价", await bot.live_action("ptest", [SLUG, "10", "30"], bot.market.now_ms()))
        self.assertIn("低于新协议的最低买单 1 USDT", await bot.live_action("ptest", [SLUG, "10", "2"], bot.market.now_ms()))
        self.assertIn("用法：/live ptest", await bot.live_action("ptest", [], bot.market.now_ms()))
        usual = bot.config
        bot.apply_config(m.dataclasses.replace(usual, live_max_order_usd=1_000_000.0))
        self.assertIn("超过 $1000000：减少份数或降低价格", await bot.live_action("ptest", [SLUG, "200000000", "1"], bot.market.now_ms()), "(it said $1e+06)")
        bot.apply_config(usual)
        bot.live.chain.allow = 0
        self.assertIn("发 /live approve 补发这一笔授权交易", await bot.live_action("ptest", [SLUG], bot.market.now_ms()))
        self.assertFalse(any(kind == "create" for kind, *_ in api.v2_calls), "nothing sent")
        bot.live.chain.allow = 10 ** 30
        api.refuse = "create_order_min_order_value_not_met"
        text = await bot.live_action("ptest", [SLUG], bot.market.now_ms())
        self.assertIn("1/4 下单失败：下单被拒绝：HTTP 400: create_order_min_order_value_not_met", text)
        self.assertIn('请求体（不含签名）：{"order": {', text)
        self.assertNotIn('"signature"', text)
        self.assertTrue(bot.live_test_failed)
        # 1.155.57 (the outside audit of 12-30, P3-07): held back by the bot's own gate — not sent, not 结果未知, nothing to look for
        api.refuse, create = "", api.create_predict_order

        async def shut(body):
            raise L.SendRefused("Telegram 不接受 TELEGRAM_BOT_TOKEN，正在再问，问清楚之前不下单")
        api.create_predict_order, before = shut, len(api.v2_calls)
        text = await bot.live_action("ptest", [SLUG], bot.market.now_ms())
        self.assertIn("1/4 下单失败：Telegram 不接受 TELEGRAM_BOT_TOKEN", text)
        self.assertNotIn("未知", text)
        self.assertEqual((bot.live_test_failed, [c[0] for c in api.v2_calls[before:] if c[0] == "read"], bot.store.get(bot.LIVE_TEST_OPEN) or {}), (True, [], {}))
        api.create_predict_order, api.lose = create, True
        text = await bot.live_action("ptest", [SLUG], bot.market.now_ms())
        self.assertIn("但按哈希找到了订单 #56787576552609415（OPEN）", text)
        self.assertIn("4/4 最终状态：CANCELLED", text)
        api.lose, api.pending = False, True
        api.v2.clear()
        text = await bot.live_action("ptest", [SLUG], bot.market.now_ms())
        self.assertIn("3/4 撤单：已受理、等撮合确认", text)
        self.assertIn("没能确认测试单", text)
        kept = bot.store.get(bot.LIVE_TEST_OPEN)
        self.assertEqual([r.get("protocol") for r in kept.values()], ["PREDICT"], "kept by its hash, marked as the new protocol's")
        api.pending = False
        api.v2_calls.clear()
        lines = await bot.live_test_leftovers(bot.market.now_ms())
        self.assertEqual(lines[0].split("）", 1)[1], "还挂着：已撤掉")
        self.assertEqual([c[0] for c in api.v2_calls], ["read", "remove"], "looked up and withdrawn under /v2")
        self.assertEqual(bot.store.get(bot.LIVE_TEST_OPEN), {})
        api.decimals = 3
        api.bids = ((0.011, 100),)
        api.v2.clear()
        text = await bot.live_action("ptest", [SLUG], bot.market.now_ms())
        body = [b for kind, b in api.v2_calls if kind == "create"][-1]
        self.assertEqual(body["price"], str(L.to_wei("0.01")), "a market of three decimals: its own tick under the best bid")
        self.assertIn("4/4 最终状态：CANCELLED", text)
        api.decimals, api.bids = 2, ((0.30, 100),)
        api.v2.clear()
        text = await bot.live_action("ptest", [SLUG, "100", "1.5"], bot.market.now_ms())
        body = [b for kind, b in api.v2_calls if kind == "create"][-1]
        self.assertEqual((body["price"], body["order"]["makerAmount"], body["order"]["takerAmount"]), (str(L.to_wei("0.01")), str(L.WEI), str(100 * L.WEI)),
                         "a price between two ticks (1.5¢ where the tick is 1¢): the lower one")
        self.assertIn("4/4 最终状态：CANCELLED", text)

    def test_the_v2_error_code(self):
        """A refusal of /v2 says the rule it applied (create_order_…) beside its words — on both ways the HTTP layer goes (kept alive, as
        on Railway; urllib, behind a proxy); legacy paths and other hosts keep their words alone, as ever."""
        self.assertEqual(str(m._remote_error("api.predict.fun", 400, None, REFUSAL, "", "/v2/orders")),
                         "HTTP 400: create_order_min_order_value_not_met：Order value 0.5 is below the minimum of 1")
        self.assertEqual(str(m._remote_error("api.predict.fun", 400, None, REFUSAL, "", "/v1/orders")), "HTTP 400: Order value 0.5 is below the minimum of 1")
        self.assertEqual(str(m._remote_error("api.predict.fun", 400, None, REFUSAL, "")), "HTTP 400: Order value 0.5 is below the minimum of 1")
        bare = json.dumps({"success": False, "error": "bad_request"}).encode()
        self.assertEqual(str(m._remote_error("api.predict.fun", 400, None, bare, "", "/v2/orders")), "HTTP 400: bad_request", "said once")
        self.assertEqual(str(m._remote_error("api.predict.fun", 400, None, b"<html>", "", "/v2/orders")), "HTTP 400: " + (m.HTTP_HINTS.get(400) or "接口请求失败"),
                         "nothing to read: as ever")
        real_conn, real_proxies, real_bypass, real_open = m.HTTPS_CONNECTION, urllib.request.getproxies, urllib.request.proxy_bypass, urllib.request.urlopen
        m.HTTPS_CONNECTION = Conn
        m._POOL.clear()
        try:
            urllib.request.getproxies = lambda: {}
            for path, said in (("/v2/orders", "HTTP 400: create_order_min_order_value_not_met：Order value 0.5 is below the minimum of 1"),
                               ("/v1/orders", "HTTP 400: Order value 0.5 is below the minimum of 1")):
                Conn.answers[:] = [Answer(400, REFUSAL)]
                with self.assertRaises(m.RemoteError) as caught:
                    HTTP_GET("https://api.predict.fun" + path, {"x": 1})
                self.assertEqual(str(caught.exception), said, "kept alive: " + path)
            self.assertEqual(Conn.asked[-2:], [("POST", "/v2/orders"), ("POST", "/v1/orders")])
            urllib.request.getproxies = lambda: {"https": "http://proxy.test:1"}
            urllib.request.proxy_bypass = lambda host: False
            opener = urllib.request.build_opener(Served(), m._SafeRedirect)
            urllib.request.urlopen = lambda req, *a, timeout=None, **k: opener.open(req, timeout=timeout)
            Served.answer = (400, REFUSAL)
            for path, said in (("/v2/orders", "HTTP 400: create_order_min_order_value_not_met：Order value 0.5 is below the minimum of 1"),
                               ("/v1/orders", "HTTP 400: Order value 0.5 is below the minimum of 1")):
                with self.assertRaises(m.RemoteError) as caught:
                    HTTP_GET("https://api.predict.fun" + path, {"x": 1})
                self.assertEqual(str(caught.exception), said, "urllib's way: " + path)
        finally:
            m.HTTPS_CONNECTION, urllib.request.getproxies, urllib.request.proxy_bypass, urllib.request.urlopen = real_conn, real_proxies, real_bypass, real_open
            m._POOL.clear()


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(PredictV2Tests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("PREDICT_V2_OK")
