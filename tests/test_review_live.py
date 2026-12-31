"""1.155.41 — a review of the newest code (1.155.37–1.155.40: Predict's new protocol), live.py's part:

- an open order of the NEW protocol that no record here explains is withdrawn where it lives (POST /v2/orders/remove), by the orphan
  sweep and by /live cancel account — its id went to the legacy /v1/orders/remove with the others, or /v2's list was never read;
- /live orders lists the new protocol's open orders too;
- a new-protocol order's hash is worked out directly and signed as it is (what a legacy order has had since 1.154.40): the answer of
  eth_account's own encoder to the byte, checked against it on the first order, the way back to it for good if they ever differ;
- /live approve is answered in the background (each missing approval is a transaction waited for on the chain);
- a tail Predict's /v2 removal leaves out of its answer ("pending") is no sign of a ceiling on the batch.

Offline. Run: python tests/test_review_live.py
"""
import asyncio
import pathlib
import random
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402
import preopen as P  # noqa: E402

# test_trading's fakes (make_bot, FakeApi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
NOW, WEI = T["NOW"], L.WEI

V2_ID, MARKET = "7310000000000000123", "5001"
# GET /v2/orders: one OrderState with the fields Predict's docs require — a resting bid, 45¢ × 100
STATE = {"id": V2_ID, "hash": "0x" + "ab" * 32, "marketId": int(MARKET), "positionId": str((7 << 16) | 1), "side": "BID", "timeInForce": "GTD",
         "isPostOnly": True, "price": str(45 * WEI // 100), "amount": str(100 * WEI), "amountFilled": "0", "amountRemaining": str(100 * WEI),
         "status": "OPEN", "statusReason": None, "createdAt": "2026-12-22T00:00:00Z", "updatedAt": "2026-12-22T00:00:00Z", "expiresAt": "2026-12-23T00:00:00Z"}
LEGACY = {"id": "778", "status": "OPEN", "amount": str(300 * WEI), "amountFilled": "0", "market": {"id": MARKET},
          "order": {"hash": "0xlost", "side": 0, "makerAmount": str(78 * WEI), "takerAmount": str(300 * WEI)}}
DOCS_ORDER = {"salt": "123456789", "maker": "0x1111111111111111111111111111111111111111", "positionId": "1000000000000000000",
              "makerAmount": "4000000000000000000", "takerAmount": "10000000000000000000", "side": 0, "expiration": 1800000000,
              "builder": L.ZERO_HASH}
KEY = "0x" + "11" * 32


async def stray_bot(legacy=True, v2=True, snapshot=True, following=(set(), set())):
    """A LiveBot ready to trade, the pre-open mode's account snapshot beside it: an open order of the new protocol no record explains
    (and a legacy one) on one of its markets. Predict a stand-in under the real client's remove_orders / remove_predict_orders: /v1's
    removal knows the legacy orders alone and refuses a request that names an id it does not know (a 401 for the whole request:
    Predict's migration page), /v2's the new ones. ``log``: the requests as they went."""
    bot = T["make_bot"]()
    await bot.live_prepare()
    fake, log = bot.live.api, []
    fake.v2_open = {V2_ID: dict(STATE)} if v2 else {}
    if legacy:
        fake.open["778"] = dict(LEGACY)
    real = L.PredictApi("https://api.predict.fun/v1", "k", None)

    async def authed(method, path, body=None, **kw):
        if path == "/orders/remove":
            ids = list(body["data"]["ids"])
            log.append(("/v1/orders/remove", ids))
            if any(i not in fake.open for i in ids):
                raise m.RemoteError("HTTP 401: unauthorized")
            for i in ids:
                fake.open.pop(i)
            return {"success": True, "removed": ids, "noop": []}
        if path == "/v2/orders/remove":
            ids = list(body["ids"])
            log.append(("/v2/orders/remove", ids))
            removed = [i for i in ids if fake.v2_open.pop(i, None)]
            return {"success": True, "removed": removed, "noop": [i for i in ids if i not in removed], "rejected": [], "pending": []}
        raise AssertionError(path)
    real.authed = authed
    fake.remove_orders, fake.remove_predict_orders = real.remove_orders, real.remove_predict_orders

    async def predict_orders(status="OPEN", max_pages=None):
        log.append(("/v2/orders", status, max_pages))
        return [dict(r) for r in fake.v2_open.values()]
    fake.predict_orders, fake.predict_orders_complete = predict_orders, True
    rows = ([P.v2_row(dict(STATE))] if v2 else []) + ([dict(LEGACY)] if legacy else [])
    ledger = types.SimpleNamespace(rows={"btc-15m": {"market_id": MARKET, "name": "BTC 15 分钟", "orders": {}}})
    bot.preopen = types.SimpleNamespace(account_rows=rows if snapshot else [], account_at=NOW if snapshot else 0, account_v2=v2, unmanaged_rows=lambda r: r,
                                        ledger=ledger, following=lambda: following)
    return bot, fake, log


def removals(log):
    return sorted(entry for entry in log if entry[0].endswith("/remove"))


class ReviewLive(unittest.IsolatedAsyncioTestCase):
    # --- an unrecorded order of the new protocol --------------------------------------------------------------------------------
    async def sweep(self, bot, fake):
        fake.orders_complete = False  # (its own read of /v1's list cut or bounded, as beside the pre-open mode's thousands: the snapshot is the account)
        notices = []
        bot.live_notify = lambda text, **k: notices.append(text)
        await bot.live_sync_orders({}, NOW)
        bot.preopen.account_at = NOW + 130_000
        await bot.live_sync_orders({}, NOW + 130_000)
        return notices

    async def test_a_stray_one_beside_a_whole_legacy_list(self):
        """1.155.57 (the outside audit of 12-30, P1-02): this strategy's own read of the account is /v1's. Whole — few enough legacy orders resting —
        it was taken for all there is: an order of the new protocol no record explains was never told of, nor taken off the bot's own market."""
        bot, fake, log = await stray_bot()
        notices, rows = [], bot.preopen.account_rows
        bot.live_notify = lambda text, **k: notices.append(text)
        fake.orders_complete = True
        await bot.live_sync_orders({}, NOW)
        self.assertEqual(sorted(u["id"] for u in bot.live_unknown_open), sorted(["778", V2_ID]), "each once, the legacy one off this read")
        self.assertIn("⚠️ Predict 账户上有 2 张本机器人没有记录的挂单", notices[0])
        self.assertEqual(removals(log), [])
        # the snapshot not to be had for a while (its read failed: account_at 0): as last seen, not told of again once it is back
        for at, seen in ((NOW + 5_000, 0), (NOW + 10_000, NOW + 9_000)):
            bot.preopen.account_at = seen
            await bot.live_sync_orders({}, at)
            self.assertEqual((sorted(u["id"] for u in bot.live_unknown_open), len(notices)), (sorted(["778", V2_ID]), 1))
        # two minutes on: each withdrawn where it lives, said in one notice
        bot.preopen.account_at = NOW + 130_000
        await bot.live_sync_orders({}, NOW + 130_000)
        self.assertEqual(removals(log), [("/v1/orders/remove", ["778"]), ("/v2/orders/remove", [V2_ID])])
        self.assertEqual((fake.open, fake.v2_open, bot.live_unknown_open), ({}, {}, []))
        self.assertTrue(notices[-1].startswith("🧹 撤掉 2 张"), notices[-1])
        # one the pre-open mode's records explain is none — its rows looked through once a snapshot; nor one with that protocol not read any more
        asked = []
        bot.preopen.account_rows, bot.preopen.unmanaged_rows = [*rows, P.v2_row({**STATE, "id": "9", "hash": "0x" + "cd" * 32})], (
            lambda listed: asked.append(len(listed)) or [r for r in listed if r["id"] == "9"])
        for at in (NOW + 131_000, NOW + 132_000):
            await bot.live_sync_orders({}, at)
        self.assertEqual(([u["id"] for u in bot.live_unknown_open], asked.count(2)), (["9"], 1), asked)
        bot.preopen.account_v2 = False
        await bot.live_sync_orders({}, NOW + 133_000)
        self.assertEqual((bot.live_unknown_open, bot.__dict__.get("live_v2_held")), ([], None))
        # ...and with no pre-open mode at all: this read's alone
        bot.preopen.account_v2 = True
        await bot.live_sync_orders({}, NOW + 134_000)
        self.assertEqual([u["id"] for u in bot.live_unknown_open], ["9"])
        bot.preopen = None
        await bot.live_sync_orders({}, NOW + 135_000)
        self.assertEqual((bot.live_unknown_open, bot.__dict__.get("live_v2_held")), ([], None))

    async def test_one_withdrawn_is_gone_while_no_snapshot_is_read(self):
        """The pre-open mode's snapshot not to be had for an hour (its balance read down: account_at 0): what was seen last stands, but for the order
        the sweep has withdrawn since — it was told of, and asked to be withdrawn, again every two minutes."""
        for how in ("sweep", "account"):
            bot, fake, log = await stray_bot(legacy=False)
            notices = []
            bot.live_notify = lambda text, notices=notices, **k: notices.append(text)
            fake.orders_complete = True
            await bot.live_sync_orders({}, NOW)
            self.assertEqual(([u["id"] for u in bot.live_unknown_open], len(notices)), ([V2_ID], 1))
            if how == "account":
                self.assertTrue((await bot._live_cancel_command(["account"], NOW + 1_000)).startswith("✅"))
            bot.preopen.account_at = 0
            for k in range(1, 56):
                await bot.live_sync_orders({}, NOW + k * 65_000)
                self.assertEqual([u["id"] for u in bot.live_unknown_open], [V2_ID] if how == "sweep" and k < 2 else [], k)
            self.assertEqual(removals(log), [("/v2/orders/remove", [V2_ID])])
            self.assertEqual(sum("没有记录的挂单" in text and text.startswith("⚠️") for text in notices), 1, notices)
            # a snapshot begun before it was withdrawn still names it: nothing seen; one begun since says for itself
            at = NOW + 60 * 65_000
            bot.live_v2_gone[V2_ID] = at - 100_000
            bot.preopen.account_at = at - 200_000
            await bot.live_sync_orders({}, at)
            self.assertEqual((bot.live_unknown_open, list(bot.live_v2_gone)), ([], [V2_ID]))
            bot.preopen.account_at = at - 50_000
            await bot.live_sync_orders({}, at + 1_000)
            self.assertEqual(([u["id"] for u in bot.live_unknown_open], bot.live_v2_gone), ([V2_ID], {}), "it rests after all")

    async def test_its_market_by_what_it_names(self):
        """...a row with no market id is known by the outcome it bids on: the records keep a new-protocol order's positionId as they keep a legacy one's token."""
        bot, fake, log = await stray_bot(legacy=False)
        row = {k: v for k, v in P.v2_row(dict(STATE)).items() if k != "marketId"}
        names = ({}, {STATE["positionId"]: "BTC 15 分钟", "77": "ETH 15 分钟"})
        self.assertEqual(bot.live_market_of(row, names), "BTC 15 分钟")
        self.assertEqual(bot.live_market_of({**row, "positionId": "78"}, names), "")
        self.assertEqual(bot.live_market_of({"id": "1", "order": {"tokenId": "77"}}, names), "ETH 15 分钟")
        self.assertEqual(bot.live_market_of({**row, "marketId": int(MARKET)}, ({MARKET: "BTC 15 分钟"}, {})), "BTC 15 分钟")

    async def test_the_orphan_sweep_withdraws_each_order_where_it_lives(self):
        """Two orders nobody here recorded on one of the bot's markets, one of each protocol, seen for two minutes: the legacy one
        asked of /v1, the new one of /v2 — both gone, said in one notice. Sent to /v1 together (as until 1.155.40), Predict refuses
        the whole request for the id it does not know there: neither went, at every sweep."""
        bot, fake, log = await stray_bot()
        notices = await self.sweep(bot, fake)
        self.assertEqual(removals(log), [("/v1/orders/remove", ["778"]), ("/v2/orders/remove", [V2_ID])])
        self.assertEqual((fake.open.get("778"), fake.v2_open), (None, {}))
        self.assertEqual(bot.live_unknown_open, [])
        self.assertTrue(any("撤掉 2 张" in text and f"#{V2_ID}" in text and "#778" in text for text in notices), notices)

    async def test_the_orphan_sweep_without_an_order_of_the_new_protocol_is_as_before(self):
        bot, fake, log = await stray_bot(v2=False)
        await self.sweep(bot, fake)
        self.assertEqual(removals(log), [("/v1/orders/remove", ["778"])], "one request, to /v1, nothing asked of /v2")
        self.assertNotIn("778", fake.open)

    async def test_a_client_that_cannot_withdraw_under_v2_never_sends_the_id_to_v1(self):
        bot, fake, log = await stray_bot()
        fake.remove_predict_orders = None
        notices = await self.sweep(bot, fake)
        self.assertEqual(removals(log), [("/v1/orders/remove", ["778"])])
        self.assertIn(V2_ID, fake.v2_open)
        self.assertEqual([u["id"] for u in bot.live_unknown_open], [V2_ID], "still named, asked again at the next sweep")
        self.assertTrue(any("撤掉 1 张" in text for text in notices), notices)

    async def test_cancel_account_reads_the_new_protocols_list(self):
        """/live cancel account, /v1's list read whole: /v2's open list is read beside it — the stray order there is withdrawn under
        /v2. It was on no list this command read: left resting, the reply 没有真实挂单可撤。"""
        bot, fake, log = await stray_bot(legacy=False, snapshot=False)
        text = await bot._live_cancel_command(["account"], NOW)
        self.assertEqual(log, [("/v2/orders", "OPEN", None), ("/v2/orders/remove", [V2_ID])])
        self.assertEqual(fake.v2_open, {})
        self.assertTrue(text.startswith("✅") and "账户上无记录的挂单 1 张：Predict 确认撤掉 1 张" in text, text)

    async def test_cancel_account_with_one_of_each(self):
        bot, fake, log = await stray_bot()
        fake.orders_complete = False  # (/v1's list cut: the snapshot fills it in)
        text = await bot._live_cancel_command(["account"], NOW)
        self.assertEqual(removals(log), [("/v1/orders/remove", ["778"]), ("/v2/orders/remove", [V2_ID])])
        self.assertEqual((fake.open.get("778"), fake.v2_open), (None, {}))
        self.assertTrue(text.startswith("✅") and "账户上无记录的挂单 2 张" in text and "Predict 确认撤掉 2 张" in text, text)

    async def test_cancel_account_says_so_when_the_new_list_is_not_read(self):
        """/v2's list not read (a timeout, a refusal): the legacy part is done all the same, and the reply is not a success — it says
        what was not looked at."""
        bot, fake, log = await stray_bot(snapshot=False)

        async def down(status="OPEN", max_pages=None):
            raise m.RemoteError("HTTP 503: unavailable")
        fake.predict_orders = down
        text = await bot._live_cancel_command(["account"], NOW)
        self.assertEqual(removals(log), [("/v1/orders/remove", ["778"])])
        self.assertTrue(text.startswith("❌"), text)
        self.assertIn("新协议（/v2）的挂单列表没读到（HTTP 503: unavailable）", text)
        self.assertIn("再发一次 /live cancel account", text)
        # ...nothing else to withdraw: still not "没有真实挂单可撤。"
        bot, fake, log = await stray_bot(legacy=False, snapshot=False)
        fake.predict_orders = down
        text = await bot._live_cancel_command(["account"], NOW)
        self.assertTrue(text.startswith("❌ 读到的挂单里没有要撤的，但新协议（/v2）的挂单列表没读到"), text)
        self.assertEqual(removals(log), [])

    async def test_cancel_account_with_the_new_list_cut(self):
        """/v2's list not read to its end: the pre-open mode's snapshot fills it in as it does /v1's (and the reply says how old that
        is); none young enough — said, not a success."""
        bot, fake, log = await stray_bot(legacy=False)

        async def cut(status="OPEN", max_pages=None):
            fake.predict_orders_complete = False
            return []
        fake.predict_orders = cut
        text = await bot._live_cancel_command(["account"], NOW + 5_000)
        self.assertEqual(removals(log), [("/v2/orders/remove", [V2_ID])])
        self.assertIn("其中 1 张是按预挂 5 秒前的账户快照补上的", text)
        bot, fake, log = await stray_bot(legacy=False, snapshot=False)
        fake.predict_orders = cut
        text = await bot._live_cancel_command(["account"], NOW)
        self.assertTrue(text.startswith("❌ 读到的挂单里没有要撤的，但新协议（/v2）的挂单列表没读完整"), text)  # (1.155.46: named — it was /v1's word, 账户挂单太多)
        self.assertEqual(removals(log), [])

    async def test_cancel_account_leaves_an_order_its_owner_withdraws(self):
        """An order of the new protocol the pre-open mode holds the id of: that mode's to withdraw (in its own batches), not sent
        from here a second time."""
        bot, fake, log = await stray_bot(legacy=False, snapshot=False, following=({V2_ID}, {STATE["hash"]}))
        text = await bot._live_cancel_command(["account"], NOW)
        self.assertEqual(log, [("/v2/orders", "OPEN", None)], "read, and left to the mode that holds it")
        self.assertIn(V2_ID, fake.v2_open)
        self.assertEqual(text, "没有真实挂单可撤。")

    async def test_live_orders_lists_the_new_protocols_too(self):
        bot, fake, log = await stray_bot(legacy=False, snapshot=False)
        text = await bot.live_action("orders", [], NOW)
        self.assertIn("Predict 上的开放订单：\n无", text)
        self.assertIn("新协议（/v2）的开放订单（读到 1 张）：\n", text)
        self.assertIn(V2_ID, text)
        self.assertEqual(log, [("/v2/orders", "OPEN", 1)], "one page: the list shows twenty")
        fake.v2_open.clear()
        self.assertTrue((await bot.live_action("orders", [], NOW)).endswith("新协议（/v2）的开放订单：\n无"))

        async def down(status="OPEN", max_pages=None):
            raise m.RemoteError("HTTP 503: unavailable")
        fake.predict_orders = down
        self.assertTrue((await bot.live_action("orders", [], NOW)).endswith("新协议（/v2）的开放订单没读到：HTTP 503: unavailable"))
        fake.predict_orders = None  # (a client without the /v2 list: the answer as it was)
        self.assertEqual(await bot.live_action("orders", [], NOW), "Predict 上的开放订单：\n无")

    # --- the new order's hash and signature, worked out directly -------------------------------------------------------------------
    def test_the_direct_hash_is_the_docs_own(self):
        wallet = L.Wallet(KEY, 56)
        self.assertEqual("0x" + wallet.predict_order_digest(DOCS_ORDER).hex(), "0x1b007f081b18b73acb67177f17af98991d8c94b9e816b1deb6e2bbf2d6732cb7")
        self.assertEqual(wallet.predict_order_hash(DOCS_ORDER), wallet.predict_order_hash_plain(DOCS_ORDER))
        self.assertEqual(L.order_word("bytes32", L.ZERO_HASH), bytes(32))
        self.assertEqual(L.order_word("bytes32", "0x" + "0a" * 32), bytes([10]) * 32)
        # (the last two: blanks, which bytes.fromhex passes over — thirty-two bytes in a longer text, and the right length holding fewer)
        for bad in ("0x" + "00" * 31, "0X" + "00" * 32, "00" * 33, "0x" + "zz" * 32, "0x" + "00 " * 21 + "0", bytes(32), None, 0,
                    "0x" + "00 " * 32, "0x" + "00 " * 21 + " "):
            with self.assertRaises(ValueError, msg=repr(bad)):
                L.order_word("bytes32", bad)
        self.assertEqual((len("0x" + "00 " * 21 + " "), len(bytes.fromhex("00 " * 32)), len(bytes.fromhex("00 " * 21 + " "))), (66, 32, 21))

    def test_random_orders_sign_as_eth_account_signs_them(self):
        """Random orders of every shape build_predict_order makes, both chains, a plain wallet and a Predict account: the direct hash
        is eth_account's own, and so is the signature (a tenth of them: a signature is slow without the native library)."""
        rnd = random.Random(115541)
        wallets = [L.Wallet(KEY, 56), L.Wallet(KEY, 56, "0x" + "22" * 20), L.Wallet("0x" + "ef" * 32, 97), L.Wallet("0x" + "cd" * 32, 97, "0x" + "22" * 20)]

        def order(wallet):
            amount = rnd.choice([WEI, 46 * WEI, 300 * WEI, rnd.randrange(10 ** 16, 10 ** 24)])
            return L.build_predict_order(wallet, str(rnd.randrange(1, 2 ** 256)), rnd.randrange(1, 100) * 10 ** 16 * amount // WEI, amount,
                                         rnd.randrange(1_800_000_000, 1_800_000_000 + 86_400), side=rnd.choice([0, 1]),
                                         salt=rnd.choice([0, 1, L.MAX_SALT - 1, rnd.randrange(0, L.MAX_SALT)]), now_s=1_799_990_000)
        for i in range(2400):
            wallet = wallets[i % 4]
            o = order(wallet)
            self.assertEqual("0x" + wallet.predict_order_digest(o).hex(), wallet.predict_order_hash_plain(o), (i, o))
            self.assertEqual(wallet.predict_order_hash(o), wallet.predict_order_hash_plain(o))
            if i < 240:
                self.assertEqual(wallet.sign_predict_order(o), wallet.sign_predict_order_plain(o), (i, o))
        for wallet in wallets:
            self.assertIsInstance(wallet.direct, dict)
            self.assertIn("PREDICT_EXCHANGE", wallet.direct["domains"])
            self.assertIn("PREDICT_EXCHANGE", wallet.direct_checked)
        # the legacy orders' kept pieces are their own: one wallet signs both kinds, each against its own exchange
        wallet = wallets[0]
        legacy = L.build_order(wallet, "12345", WEI, 2 * WEI, 200, 1_800_000_000, salt=7)
        self.assertEqual(wallet.sign_order(legacy, False, False), wallet.sign_order_plain(legacy, False, False))
        self.assertEqual(wallet.sign_predict_order(DOCS_ORDER), wallet.sign_predict_order_plain(DOCS_ORDER))
        self.assertNotEqual(wallet.direct["domains"]["PREDICT_EXCHANGE"], wallet.direct["domains"]["CTF_EXCHANGE"])

    def test_the_plain_way_is_taken_beside_it_once_and_whenever_it_is_not_sure(self):
        """Outside the suites (no audit) eth_account's own encoder runs beside the direct way for the first order alone; an order with
        a field the direct way does not read for certain goes the plain way, the direct one staying on."""
        audit, m.TRADE_AUDIT = m.TRADE_AUDIT, False
        self.addCleanup(setattr, m, "TRADE_AUDIT", audit)
        for account in ("", "0x" + "33" * 20):
            wallet, plain = L.Wallet("0x" + "12" * 32, 56, account), []
            wallet.sign_predict_order_plain = lambda order, wallet=wallet, plain=plain: plain.append(order) or type(wallet).sign_predict_order_plain(wallet, order)
            hashed = []
            wallet.predict_order_hash_plain = lambda order, wallet=wallet, hashed=hashed: hashed.append(order) or type(wallet).predict_order_hash_plain(wallet, order)
            o = {**DOCS_ORDER, "maker": wallet.maker}
            reference = type(wallet).sign_predict_order_plain(wallet, o)
            hashed.clear()
            self.assertEqual(wallet.predict_order_hash(o), reference[0])
            self.assertEqual(len(hashed), 1, "not checked yet: the hash beside the plain one")
            hashed.clear()
            first = wallet.sign_predict_order(o)
            self.assertEqual((first, len(plain)), (reference, 1))
            other = {**o, "salt": "5"}
            self.assertEqual(wallet.sign_predict_order(other), type(wallet).sign_predict_order_plain(wallet, other))
            self.assertEqual(wallet.sign_predict_order(o), first)
            self.assertEqual(len(plain), 1, "checked once")
            hashed.clear()
            self.assertEqual(wallet.predict_order_hash(o), first[0])
            self.assertEqual(hashed, [], "checked: the direct hash alone")
            odd = {**o, "expiration": hex(int(o["expiration"]))}  # (a uint written in hex: eth_account takes it too)
            self.assertIsNone(wallet.predict_order_digest(odd))
            self.assertEqual(wallet.sign_predict_order(odd), first)
            self.assertEqual(len(plain), 2)
            self.assertIsInstance(wallet.direct, dict)
            for bad in ({**o, "maker": "0x1234"}, {**o, "side": 256}, {**o, "salt": "-1"}, {**o, "builder": "0x" + "00" * 31},
                        {**o, "builder": None}, {k: v for k, v in o.items() if k != "positionId"}):
                self.assertIsNone(wallet.predict_order_digest(bad), bad)

    def test_a_direct_answer_that_differs_is_never_given_out(self):
        """A kept piece spoilt (never seen): the order is signed the plain way, the direct way is off for this wallet from then on —
        its legacy orders too — and the log says so once."""
        audit, m.TRADE_AUDIT = m.TRADE_AUDIT, False
        self.addCleanup(setattr, m, "TRADE_AUDIT", audit)
        for account, spoil in (("", "domain"), ("0x" + "33" * 20, "domain"), ("0x" + "33" * 20, "kernel"), ("", "key"), ("", "type")):
            wallet, notes = L.Wallet("0x" + "34" * 32, 56, account), []
            o = {**DOCS_ORDER, "maker": wallet.maker}
            good = wallet.sign_predict_order_plain(o)
            wallet.direct_parts()
            if spoil == "domain":
                wallet.direct["domains"]["PREDICT_EXCHANGE"] = bytes(32)
            elif spoil == "kernel":
                wallet.direct["kernel"] = (bytes(32), bytes(32))
            elif spoil == "type":
                wallet.direct["predict_order_type"] = bytes(32)
            else:
                from eth_keys import keys
                wallet.direct["key"] = keys.PrivateKey(bytes.fromhex("56" * 32))
            error, m.LOG.error = m.LOG.error, lambda *a, **kw: notes.append(a)
            try:
                self.assertEqual(wallet.sign_predict_order(o), good, (account, spoil))
                self.assertIs(wallet.direct, False, (account, spoil))
                self.assertEqual(wallet.sign_predict_order({**o, "salt": "9"}), wallet.sign_predict_order_plain({**o, "salt": "9"}))
                self.assertEqual(wallet.predict_order_hash(o), good[0])
                self.assertIsNone(wallet.predict_order_digest(o))
                self.assertEqual(len(notes), 1, notes)
                self.assertIn("订单签名", notes[0][0])
            finally:
                m.LOG.error = error
        # a hash that differs before any signature checked it: the plain one is given, the direct way off
        wallet = L.Wallet("0x" + "34" * 32, 56)
        wallet.direct_parts()
        wallet.direct["domains"]["PREDICT_EXCHANGE"] = bytes(32)
        error, m.LOG.error = m.LOG.error, lambda *a, **kw: None
        try:
            self.assertEqual(wallet.predict_order_hash(DOCS_ORDER), wallet.predict_order_hash_plain(DOCS_ORDER))
            self.assertIs(wallet.direct, False)
        finally:
            m.LOG.error = error

    def test_a_signature_the_direct_way_cannot_make_is_made_the_plain_way(self):
        audit, m.TRADE_AUDIT = m.TRADE_AUDIT, False
        self.addCleanup(setattr, m, "TRADE_AUDIT", audit)
        wallet = L.Wallet("0x" + "35" * 32, 56)
        o = {**DOCS_ORDER, "maker": wallet.maker}

        def broken(digest):
            raise RuntimeError("no signer")
        wallet.sign_digest = broken
        error, m.LOG.error = m.LOG.error, lambda *a, **kw: None
        try:
            self.assertEqual(wallet.sign_predict_order(o), type(wallet).sign_predict_order_plain(wallet, o))
            self.assertIs(wallet.direct, False)
        finally:
            m.LOG.error = error

    # --- /live approve in the background -----------------------------------------------------------------------------------------
    async def test_live_approve_is_answered_in_the_background(self):
        """Each missing approval is a transaction waited for on the chain: while the bot's loops run, /live approve answers at once and
        sends its result as a message of its own — /live pause behind it is not held. /live approve check (a read) and a one-off
        run answer inline as before."""
        bot = T["make_bot"]()
        await bot.live_prepare()
        gate, asked, told = asyncio.Event(), [], []

        async def action(what, words, now_ms):
            asked.append((what, list(words)))
            if what == "approve" and words[:1] != ["check"]:
                await gate.wait()
            return f"RESULT {what} {' '.join(words)}".strip()

        async def tell(chat, thread, text, **kw):
            told.append(text)
            return True

        async def background(kind, job):
            await job()
        bot.live_action, bot.tell, bot.background = action, tell, background
        request = lambda *words: m.Request("live", list(words), 1, 0, 1)
        gate.set()
        self.assertEqual(await bot.cmd_live(request("approve")), "RESULT approve", "no loops running (a one-off run): inline")
        asked.clear()
        gate.clear()
        idle = asyncio.create_task(asyncio.sleep(3600))
        self.addCleanup(idle.cancel)
        bot.reference_tasks = [idle]
        before = asyncio.all_tasks()
        answer = await asyncio.wait_for(bot.cmd_live(request("approve")), 1)
        self.assertEqual(answer, "授权发送中（缺的每笔发一笔交易、等它上链），结果随后发来")
        tasks = [t for t in asyncio.all_tasks() - before if t.get_name() == "live-approve"]
        self.assertEqual(len(tasks), 1)
        await asyncio.sleep(0)
        self.assertEqual((asked, told), ([("approve", [])], []), "the transactions still on their way: nothing held behind them")
        self.assertEqual(await asyncio.wait_for(bot.cmd_live(request("pause")), 1), "RESULT pause", "a command behind it: answered")
        gate.set()
        await asyncio.wait_for(tasks[0], 1)
        self.assertEqual(told, ["RESULT approve"])
        before = asyncio.all_tasks()
        self.assertEqual(await bot.cmd_live(request("approve", "check")), "RESULT approve check", "a read: inline")
        self.assertEqual([t for t in asyncio.all_tasks() - before if t.get_name().startswith("live-")], [])

    # --- the /v2 removal batch -----------------------------------------------------------------------------------------------------
    async def test_a_pending_tail_is_no_ceiling(self):
        """POST /v2/orders/remove answers the orders the book confirmed in time under "removed" and the rest under "pending" — a
        usual answer, and a clean tail of the request. Under /v1 a clean tail going through at the second asking proves a ceiling
        (RemoveLimit: the batch halved for an hour, for a day at the second withdrawal); /v2 states its own (100) and its limit
        takes no such tail for one."""
        ids = [str(i) for i in range(1, 41)]

        def book():
            asked: list = []

            async def remove_predict_orders(batch):
                asked.append(list(batch))
                again = any(set(batch) <= set(earlier) for earlier in asked[:-1])
                head = len(batch) if again else len(batch) // 2
                return {"removed": batch[:head], "noop": [], "rejected": [], "pending": batch[head:]}
            return types.SimpleNamespace(remove_predict_orders=remove_predict_orders), asked
        api, asked = book()
        limit = L.PredictRemoveLimit()
        result = await L.remove_in_batches(api, ids, limit, workers=1, remover=L.remove_predict_batch, now_ms=lambda: NOW)
        self.assertEqual((sorted(result["removed"], key=int), result["unanswered"], result["failed"]), (ids, [], []))
        self.assertEqual([len(batch) for batch in asked], [20, 10, 20, 10], "each tail asked again, and through")
        self.assertEqual((limit.soft, limit.cap, limit.size()), (0, 0, 20), "no ceiling taken from it: the next batch as big")
        api, asked = book()
        legacy = L.RemoveLimit()  # (the same answers under the legacy limit — the reading this one no longer makes: halved at every batch)
        await L.remove_in_batches(api, ids, legacy, workers=1, remover=L.remove_predict_batch, now_ms=lambda: NOW)
        self.assertEqual([len(batch) for batch in asked][:4], [20, 10, 10, 5])
        self.assertTrue(0 < legacy.soft < 20 and legacy.size() < 10, (legacy.soft, legacy.size()))
        # a request refused or timed out whole, its halves then through, still lowers it — twice makes the ceiling
        limit = L.PredictRemoveLimit()
        limit.note_cap(60, NOW, 1)
        self.assertEqual((limit.soft, limit.cap), (60, 0))
        limit.note_cap(60, NOW, 2)
        self.assertEqual(limit.cap, 60)
        self.assertLess(limit.size(), 60)
        limit = L.PredictRemoveLimit()
        limit.note_cap(60, NOW, 1, proven=True)
        limit.note_cap(60, NOW, 2, proven=True)
        self.assertEqual((limit.soft, limit.cap), (0, 0))
        limit.note_ok(100, NOW)
        self.assertEqual(limit.size(), 100, "never past what /v2 takes")


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=0).result
    if not result.wasSuccessful():
        sys.exit(1)
    print("REVIEW_LIVE_OK")
