"""1.155.38 — the pre-open mode on Predict's new protocol (PREOPEN_PREDICT_PROTOCOL, off by default), the second step of the owner's
"三套策略一起做": a window whose category states PREDICT is quoted as any other — the same cards, levels, cancel time and stops — its
orders signed for the protocol's one Exchange (its own USDT allowance), sent, withdrawn and read under /v2, its record marked so
(pair_v2); the account snapshot reads /v2's open orders beside /v1's; the reconcile reads /v2's fills; a resolved position of the new
protocol is redeemed through its Gateway (Predict's authorization, then Gateway.redeem), told apart from a legacy one by its own
figures (positionId = conditionId << 8 | outcome); /live approve sends the allowances from Telegram. With the switch off: as 1.155.36.

Offline. Run: python tests/test_predict_preopen.py
"""
import asyncio
import copy
import dataclasses
import json
import pathlib
import sys
import time
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402
import preopen as p  # noqa: E402
import test_preopen as TP  # noqa: E402  (its helpers: controller, market, Api; its suite runs only as __main__)

# test_trading's fakes (make_bot, FakeApi, FakeChain …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)

KEY = "0x" + "11" * 32
COND = 0x5E1F  # a condition id: the outcomes' positionIds are it << 8 | their place


def clear() -> None:
    m.PROTOCOLS.clear()
    m.PROTOCOL_TOKENS.clear()
    m.PROTOCOL_SKIPS.clear()


def v2_market(at=TP.NOW + 3600_000, mid=123, cond=COND, decimals=2) -> dict:
    """test_preopen's market on the new protocol: its outcomes' positionIds of the Predict layout, its price steps."""
    mk = TP.market(at=at, mid=mid)
    mk["conditionId"] = hex(cond)
    mk["decimalPrecision"] = decimals
    mk["makerFeeBps"] = 0
    for o in mk["outcomes"]:
        o["onChainId"] = o["positionId"] = str(cond << 8 | (int(o["indexSet"]) - 1))
    return mk


def predict(slug: str) -> None:
    """The category of ``slug`` read as one of the new protocol."""
    m.note_protocol(slug, {"success": True, "data": {"slug": slug, "protocol": "PREDICT", "markets": []}})


class Chain(TP.Chain):
    def __init__(self):
        self.read = []

    async def allowance(self, key):
        self.read.append(key)
        return 10 ** 30


class V2Api(TP.Api):
    """test_preopen's Predict, with the new protocol's order endpoints: POST /v2/orders (its OrderState kept by hash), POST
    /v2/orders/remove (``pending``: ids a removal only accepts), GET /v2/orders/{hash}, GET /v2/orders."""

    def __init__(self, ctl, markets):
        super().__init__(ctl, markets)
        self.v2: dict[str, dict] = {}
        self.v2_sent: list = []
        self.v2_removed: list = []
        self.v2_reads: list = []
        self.v2_lists = 0
        self.pending: set = set()
        self.predict_orders_complete = True

    async def create_predict_order(self, body):
        if why := self.ctl.before_send(body):
            raise p.NotSent(why)
        self.v2_sent.append(copy.deepcopy(body))
        o = body["order"]
        oid = str(10 ** 16 + len(self.v2_sent))
        self.v2[o["hash"]] = {"id": oid, "hash": o["hash"], "side": "BID", "price": body["price"], "amount": o["takerAmount"],
                              "amountFilled": "0", "amountRemaining": o["takerAmount"], "status": "OPEN", "statusReason": None,
                              "positionId": o["positionId"]}
        return {"order_id": oid, "hash": o["hash"], "removal_locked_until": None}

    async def remove_predict_orders(self, ids):
        self.v2_removed.append(list(ids))
        removed, pending, noop = [], [], []
        for i in ids:
            row = next((r for r in self.v2.values() if r["id"] == i), None)
            if row is None or row["status"] != "OPEN":
                noop.append(i)
            elif i in self.pending:
                pending.append(i)
            else:
                row.update(status="CANCELLED", statusReason="USER", amountRemaining="0")
                removed.append(i)
        return {"removed": removed, "noop": noop, "rejected": [], "pending": pending}

    async def predict_order(self, digest):
        self.v2_reads.append(digest)
        row = self.v2.get(str(digest).lower())
        return copy.deepcopy(row) if row else None

    async def predict_orders(self, status="OPEN", max_pages=None):
        self.v2_lists += 1
        return [copy.deepcopy(r) for r in self.v2.values() if r["status"] == "OPEN"]


def controller(markets, **env):
    """test_preopen's controller on ``markets``, the new protocol's stand-in API and a real wallet (its orders really signed)."""
    ctl, _, clock = TP.controller(markets, **env)
    api = V2Api(ctl, markets)
    ctl.api = ctl.cancel_api = api
    ctl.owner.live.wallet = L.Wallet(KEY, 56)
    ctl.owner.live.chain = Chain()
    return ctl, api, clock


class PredictPreopenTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clear()

    def tearDown(self):
        clear()

    async def test_the_switch_and_the_candidate(self):
        """PREOPEN_PREDICT_PROTOCOL: off by default (a new-protocol window passed over in 1.155.36's words), on / yes / 1 on; on the
        control page with its two choices; a window of the new protocol a candidate with it on — not one whose price steps are coarser
        than a cent; a legacy window a candidate either way."""
        self.assertFalse(m.PreopenSettings.from_env({}).predict_protocol)
        for word in ("on", "yes", "1", "true"):
            self.assertTrue(m.PreopenSettings.from_env({"PREOPEN_PREDICT_PROTOCOL": word}).predict_protocol, word)
        self.assertFalse(m.PreopenSettings.from_env({"PREOPEN_PREDICT_PROTOCOL": "maybe"}).predict_protocol)
        self.assertIn("PREOPEN_PREDICT_PROTOCOL", m.CONTROL_FORMS)
        self.assertEqual([o[0] for o in m.CONTROL_FORMS["PREOPEN_PREDICT_PROTOCOL"]["options"]], ["off", "on"])
        self.assertIn("PREOPEN_PREDICT_PROTOCOL", {k for k, *_ in m.CONTROL_KEYS})
        mk = v2_market()
        slug = mk["categorySlug"]
        predict(slug)
        off, _, _ = controller([mk])
        on, _, _ = controller([mk], PREOPEN_PREDICT_PROTOCOL="on")
        cfg = on.owner.config
        self.assertEqual(p.candidate_problem(mk, TP.NOW, cfg, off.settings), m.PROTOCOL_WORDS, "off: passed over, as 1.155.36")
        self.assertEqual(p.candidate_problem(mk, TP.NOW, cfg, on.settings), "", "on: a candidate")
        self.assertIn("decimalPrecision", p.candidate_problem({**mk, "decimalPrecision": 1}, TP.NOW, cfg, on.settings))
        self.assertEqual(p.candidate_problem({**mk, "decimalPrecision": 3}, TP.NOW, cfg, on.settings), "", "a finer step takes whole cents")
        legacy = TP.market(mid=124, at=TP.NOW + 2700_000)
        self.assertEqual((p.candidate_problem(legacy, TP.NOW, cfg, off.settings), p.candidate_problem(legacy, TP.NOW, cfg, on.settings)), ("", ""))
        self.assertEqual([m.Bot.control_values(types.SimpleNamespace(config=c.owner.config)).get("PREOPEN_PREDICT_PROTOCOL") for c in (off, on)],
                         ["off", "on"], "the page shows the switch as it stands")
        self.assertIn("新协议：开（新协议的场次也挂，下单撤单走 /v2）：还没挂过新协议的场次", on.status())
        self.assertIn("控制台“新协议的场次也挂”关着", off.status())
        off.ledger.close()
        on.ledger.close()

    async def test_a_window_placed_on_the_new_protocol(self):
        """A pair on a new-protocol window: both orders POST /v2/orders (none under /v1), each body /v2's own — not wrapped in data,
        the price a wei string, GTD, post-only, CANCEL_TAKER, builder null, the hash this wallet works out for the order — signed for the
        window's positionIds and expiry, its amounts the price × size; the new Exchange's allowance asked; the record marked PREDICT, the
        taker rate kept on each order (the rebate estimate's: /v2 signs none), the signature not kept once sent. A legacy window beside it,
        the switch on: the legacy request as ever."""
        mk, legacy = v2_market(), TP.market(mid=124, at=TP.NOW + 2700_000)
        predict(mk["categorySlug"])
        ctl, api, _ = controller([mk, legacy], PREOPEN_PREDICT_PROTOCOL="on")
        wallet = ctl.owner.live.wallet
        c = p.candidate(mk, TP.NOW, ctl.owner.config, ctl.settings)
        self.assertIsNotNone(c)
        self.assertEqual(await ctl.place_pair(c), "")
        pair = ctl.ledger.rows[c["slug"]]
        self.assertEqual((pair["protocol"], p.pair_v2(pair)), ("PREDICT", True))
        self.assertEqual((api.sent, len(api.v2_sent)), ([], 2), "nothing under /v1")
        self.assertIn("PREDICT_EXCHANGE", ctl.owner.live.chain.read)
        price, shares = L.to_wei(c["price"] if c.get("price") else ctl.settings.price), L.to_wei(ctl.settings.shares)
        tokens = {o["positionId"] for o in mk["outcomes"]}
        for body in api.v2_sent:
            self.assertEqual(set(body), {"order", "price", "timeInForce", "isPostOnly", "selfTradePrevention"})
            self.assertEqual((body["timeInForce"], body["isPostOnly"], body["selfTradePrevention"]), ("GTD", True, "CANCEL_TAKER"))
            o = body["order"]
            self.assertEqual((o["builder"], o["side"], o["expiration"], o["maker"]), (None, 0, c["expires"], wallet.maker))
            self.assertIn(o["positionId"], tokens)
            self.assertEqual((int(body["price"]), int(o["makerAmount"]), int(o["takerAmount"])), (price, price * shares // L.WEI, shares))
            unsigned = {**{k: v for k, v in o.items() if k not in ("signature", "hash")}, "builder": L.ZERO_HASH}
            self.assertEqual(o["hash"], wallet.predict_order_hash(unsigned).lower())
        self.assertEqual({b["order"]["positionId"] for b in api.v2_sent}, tokens, "both sides")
        for order in pair["orders"].values():
            self.assertEqual((order["state"], order["fee_bps"]), ("open", 200))
            self.assertTrue(order["id"].startswith("1000000000000000"))
            self.assertNotIn("signature", order["body"]["order"], "not kept once sent")
        self.assertEqual(p.pair_quote(pair), (float(ctl.settings.price), float(ctl.settings.shares)))
        c2 = p.candidate(legacy, TP.NOW, ctl.owner.config, ctl.settings)
        self.assertEqual(await ctl.place_pair(c2), "")
        self.assertEqual((len(api.sent), len(api.v2_sent)), (2, 2), "the legacy window: two requests under /v1")
        self.assertIn("data", api.sent[0])
        self.assertFalse(p.pair_v2(ctl.ledger.rows[c2["slug"]]))
        self.assertIn("记录里 1 档，挂着 1 档", ctl.status())
        ctl.ledger.close()

    async def placed(self, n_pairs=1, **env):
        """A controller with the switch on and ``n_pairs`` new-protocol windows placed (a quarter hour apart)."""
        mks = [v2_market(at=TP.NOW + 3600_000 - 900_000 * i, mid=123 + i, cond=COND + i) for i in range(n_pairs)]
        for mk in mks:
            predict(mk["categorySlug"])
        ctl, api, clock = controller(mks, PREOPEN_PREDICT_PROTOCOL="on", **env)
        pairs = []
        for mk in mks:
            c = p.candidate(mk, TP.NOW, ctl.owner.config, ctl.settings)
            self.assertEqual(await ctl.place_pair(c), "")
            pairs.append(ctl.ledger.rows[c["slug"]])
        return ctl, api, clock, pairs

    async def test_the_snapshot_reads_v2(self):
        """The account snapshot with the switch on: /v2's open orders read beside /v1's, whole or not at all — their bids among the money
        reserved, their ids among those listed, a fill one states applied to its record by hash. The switch off with no record of the new
        protocol: /v2 not read; with one still in the ledger: read."""
        ctl, api, _, (pair,) = await self.placed()
        self.assertIs(ctl.account_v2, False, "no snapshot yet: it says nothing of the new protocol")
        await ctl.account()
        self.assertEqual(api.v2_lists, 1)
        self.assertIs(ctl.account_v2, True, "(1.155.46) the snapshot holds the new protocol's orders: /live cancel account fills a cut /v2 list in from it")
        price, shares = float(ctl.settings.price), float(ctl.settings.shares)
        self.assertAlmostEqual(ctl.open_reserved, 2 * price * shares, places=6)
        ids = {o["id"] for o in pair["orders"].values()}
        self.assertTrue(ids <= ctl.listed_ids)
        row = next(r for r in api.v2.values() if r["id"] == pair["orders"]["up"]["id"])
        row["amountFilled"] = str(L.to_wei(ctl.settings.shares) // 2)
        await ctl.account()
        self.assertAlmostEqual(pair["orders"]["up"]["filled"], shares / 2)
        self.assertAlmostEqual(ctl.open_reserved, 1.5 * price * shares, places=6, msg="the filled half no longer reserved")
        api.predict_orders_complete = False
        with self.assertRaises(m.RemoteError) as caught:
            await ctl.account()
        self.assertIn("新协议的挂单太多，一次读不完，先不挂新单：读了 2 张", str(caught.exception))
        api.predict_orders_complete = True
        ctl.ledger.close()
        legacy, lapi, _ = controller([TP.market()])
        await legacy.account()
        self.assertEqual(lapi.v2_lists, 0, "off, no record of the new protocol: /v2 not read")
        self.assertIs(legacy.account_v2, False, "...and the snapshot is known for /v1's alone")
        legacy.settings = dataclasses.replace(legacy.settings, predict_protocol=True)
        self.assertIs(legacy.account_v2, False, "the switch turned on since: the rows are the ones read before")
        await legacy.account()
        self.assertIs(legacy.account_v2, True)
        legacy.ledger.close()
        fresh, fapi, _ = controller([TP.market()], PREOPEN_PREDICT_PROTOCOL="on")
        await fresh.account()
        self.assertEqual(fapi.v2_lists, 1, "on, nothing placed yet: /v2 read (an order of the protocol resting there is seen)")
        fresh.ledger.close()
        ctl2, api2, _, _ = await self.placed()
        ctl2.settings = dataclasses.replace(ctl2.settings, predict_protocol=False)
        ctl2.__dict__.pop("_v2_seen", None)
        await ctl2.account()
        self.assertEqual(api2.v2_lists, 1, "off, a record of it in the ledger: still read")
        self.assertIs(ctl2.account_v2, True)
        ctl2.ledger.close()

    async def test_the_snapshots_pace_counts_both_lists(self):
        """1.155.57 (the outside audit of 12-30, P1-03): how often the account is read, and how old it may be, go by the pages of both lists. The legacy
        one's alone were counted: with the orders on the new protocol, 200 pages were read again a second after they had been, and the snapshot — dated
        from its read's start — was past its time for more than half of it: nothing new was placed (账户快照过期)."""
        ctl, api, clock = controller([v2_market()], PREOPEN_PREDICT_PROTOCOL="on")
        said, first = [], [True]

        async def pages(path, n):
            for k in range(n):
                clock.ms += 250
                api.paging = {**getattr(api, "paging", {}), path: k + 1}
                said.append(ctl.hold())
            api.paged_stats = {**getattr(api, "paged_stats", {}), path: (n, 100)}
            return []
        most = {"/orders": 3, "/v2/orders": 200}

        async def orders(status="OPEN", *a, **k):
            return await pages("/orders", most["/orders"])

        async def predict_orders(status="OPEN", max_pages=None):
            return await pages("/v2/orders", most["/v2/orders"])
        api.orders, api.predict_orders = orders, predict_orders
        ctl.account_at = 0
        began = clock.ms
        await ctl.account()
        self.assertTrue(any("读了 2 页挂单" in x for x in said) and any("读了 203 页挂单" in x for x in said), said[-1])  # (the first: how far both have come)
        self.assertEqual((ctl.account_pages, ctl.account_pages_v2, ctl.lent_pages()), (203, 200, 3))
        self.assertAlmostEqual(ctl.account_interval_s(), 203 * ctl.account_page_s())
        said.clear()
        for _ in range(4):
            wait = ctl.account_wait((clock.ms - began) / 1000, False)
            self.assertGreater(wait, 100.0)
            for _ in range(int(wait)):
                clock.ms += 1000
                said.append(ctl.hold())
            began = clock.ms
            await ctl.account()
        self.assertEqual([x for x in said if "过期" in x], [])
        self.assertIn("（203 页挂单", ctl.status())
        # ...the borrowed key's part of it: the legacy list, the new protocol's is read on the mode's own
        asked, whole = [], ctl.borrow_why
        ctl.borrow_why = lambda ms: asked.append(ms) or whole(ms)
        ctl.snapshot_lane()
        self.assertEqual(asked, [int(3 * p.LEND_PAGE_S * 1000) + 60_000])
        # ...and the new list gone empty again: as ever
        most.update({"/orders": 1, "/v2/orders": 0})
        await ctl.account()
        self.assertEqual((ctl.account_pages, ctl.account_pages_v2, ctl.account_interval_s()), (1, 0, float(ctl.settings.poll)))
        ctl.ledger.close()

    async def test_withdrawals_by_protocol(self):
        """A pair of the new protocol withdrawn alone (cancel_pair): each order by its id under /v2 — removed, off the book. A removal only
        accepted (pending: the book's word to come, it may still match): not taken for removed — read by hash under /v2, still open,
        withdrawn on the next try. A batch withdrawal of both protocols' pairs: each one's ids under its own endpoint, the answers merged."""
        ctl, api, clock, (a, b) = await self.placed(2)
        up = a["orders"]["up"]["id"]
        api.pending = {up}
        await ctl.cancel_pair(a, "test")
        self.assertEqual(sorted(i for batch in api.v2_removed for i in batch), sorted(o["id"] for o in a["orders"].values()))
        self.assertEqual((a["orders"]["up"]["state"], a["orders"]["down"]["state"]), ("open", "removed"), "pending: not removed")
        self.assertIn(a["orders"]["up"]["hash"], api.v2_reads, "read by hash under /v2")
        api.pending = set()
        await ctl.cancel_pair(a, "test")
        self.assertEqual(a["orders"]["up"]["state"], "removed")
        legacy_mk = TP.market(mid=200, at=TP.NOW + 1800_000)
        api.markets[str(legacy_mk["id"])] = legacy_mk
        c = p.candidate(legacy_mk, TP.NOW, ctl.owner.config, ctl.settings)
        self.assertEqual(await ctl.place_pair(c), "")
        legacy = ctl.ledger.rows[c["slug"]]
        api.v2_removed.clear()
        result = await ctl.remove_pairs([b, legacy], patient=False)
        self.assertEqual(sorted(api.removed), sorted(o["id"] for o in legacy["orders"].values()), "the legacy ids under /v1")
        self.assertEqual(sorted(i for batch in api.v2_removed for i in batch), sorted(o["id"] for o in b["orders"].values()), "the new ones under /v2")
        self.assertEqual(len(result["removed"]), 4)
        self.assertTrue(all(o["state"] == "removed" for pair in (b, legacy) for o in pair["orders"].values()))
        ctl.ledger.close()
        ctl3, api3, _, pairs3 = await self.placed(1)
        await ctl3.remove_unrecorded(time.monotonic() + 5)
        self.assertEqual(sorted(i for batch in api3.v2_removed for i in batch), sorted(o["id"] for o in pairs3[0]["orders"].values()),
                         "the way out's withdrawal: under /v2 too")
        self.assertEqual(api3.removed, [])
        ctl3.ledger.close()

    def test_the_bodies_and_the_helpers(self):
        """The signed order and its price read off either body; its signature dropped from either (in place, and in the copy the ledger
        writes); its outcome (the token index: the orphan sweep's) its positionId; the rebate's rate the record's own where /v2 signs none;
        an open /v2 order in the snapshot's shape; two removals' results merged."""
        legacy = {"data": {"order": {"tokenId": "7", "takerAmount": str(10 * L.WEI), "feeRateBps": 150, "signature": "0xs", "hash": "0xa"},
                           "pricePerShare": str(L.WEI * 47 // 100)}}
        new = {"order": {"positionId": "9", "takerAmount": str(10 * L.WEI), "signature": "0xs", "hash": "0xb"}, "price": str(L.WEI * 47 // 100)}
        self.assertEqual((p.signed_of(legacy)["hash"], p.signed_of(new)["hash"], p.signed_of({}), p.signed_of(None)), ("0xa", "0xb", {}, {}))
        self.assertEqual((p.body_price(legacy), p.body_price(new), p.body_price({"order": {}})), (str(L.WEI * 47 // 100),) * 2 + ("",))
        for body, token in ((legacy, "7"), (new, "9")):
            order = {"body": copy.deepcopy(body), "fee_bps": 180}
            self.assertEqual(p.order_token(order), token)
            clean = p.unsigned(order)
            self.assertNotIn("signature", p.signed_of(clean["body"]))
            self.assertIn("signature", p.signed_of(order["body"]), "the record in memory keeps it")
            self.assertEqual(p.signed_of(clean["body"])["hash"], p.signed_of(order["body"])["hash"])
            p.drop_signature(order)
            self.assertNotIn("signature", p.signed_of(order["body"]))
            self.assertIs(p.unsigned(order), order, "nothing to drop: itself")
        self.assertEqual(p.order_fee_bps({"body": legacy}), 150)
        self.assertEqual(p.order_fee_bps({"body": new, "fee_bps": 180}), 180)
        self.assertEqual(p.order_fee_bps({"body": new}), p.REBATE_FEE_BPS)
        self.assertEqual(p.pair_quote({"orders": {"up": {"body": new}}}), (0.47, 10.0))
        row = p.v2_row({"id": "1", "hash": "0xh", "side": "BID", "price": str(L.WEI * 47 // 100), "amount": str(10 * L.WEI), "amountFilled": "0"})
        self.assertEqual((row["order"]["side"], int(row["order"]["makerAmount"]), row["protocol"]), (0, 47 * L.WEI // 10, "PREDICT"))
        self.assertEqual(p.v2_row({"side": "ASK", "price": "5", "amount": "7"})["order"]["side"], 1)
        with self.assertRaises(m.RemoteError):
            p.v2_row({"side": "BID", "price": "x", "amount": "1"})
        merged = p.merge_removals([{"removed": ["1"], "noop": [], "unanswered": ["2"], "failed": [], "left": [], "errors": ["e1"], "requests": 1,
                                    "limited": 0, "seconds": 0.5, "biggest": 1, "halted": ""},
                                   {"removed": ["3"], "noop": ["4"], "unanswered": [], "failed": [], "left": ["5"], "errors": [], "requests": 2,
                                    "limited": 1, "seconds": 0.2, "biggest": 2, "halted": "limited"}])
        self.assertEqual((merged["removed"], merged["noop"], merged["left"], merged["requests"], merged["limited"], merged["seconds"], merged["halted"]),
                         (["1", "3"], ["4"], ["5"], 3, 1, 0.5, "limited"))
        one = {"removed": ["1"]}
        self.assertIs(p.merge_removals([one]), one)
        gone = v2_market()
        for o in gone["outcomes"]:
            o.pop("onChainId")
        self.assertEqual([o["token"] for o in L.parse_market(gone, 200).outcomes], [str(COND << 8), str(COND << 8 | 1)], "positionId where onChainId is gone")

    async def test_a_resting_pair_survives_a_restart(self):
        """A resting pair of the new protocol as the settings say: taken over at a start (differs: nothing), its body read as /v2's."""
        ctl, api, _, (pair,) = await self.placed()
        self.assertEqual(ctl.differs(pair), "")
        moved = copy.deepcopy(pair)
        p.signed_of(moved["orders"]["up"]["body"])["takerAmount"] = "1"
        self.assertIsNone(ctl.differs(moved), "not what its record says: withdrawn")
        ctl.ledger.close()

    async def test_the_reconcile_reads_v2_fills(self):
        """/v2's fills in the reconcile's shape — the account's legs alone, the window its market's records are of, the outcome from its
        positionId's last byte — and the hourly read takes them in beside /v1's while the snapshot reads /v2 (not with the switch off and
        no record of the protocol)."""
        acct = "0x" + "ab" * 20
        pos_up = str(COND << 8 | 0)
        events = [{"transactionHash": "0xT", "executedAt": "2026-12-18T00:00:00Z", "marketId": 123,
                   "taker": {"hash": "0xTAKER", "signer": "0x" + "cd" * 20, "side": "ASK", "positionId": pos_up, "amount": "5", "price": "1"},
                   "makers": [{"hash": "0xMINE", "signer": acct.upper().replace("0X", "0x"), "side": "BID", "positionId": str(COND << 8 | 1),
                               "amount": str(5 * L.WEI), "price": str(L.WEI * 47 // 100)}]}]
        fills = p.own_fills_v2(events, acct, {"123": "btc-updown-15m-1"})
        self.assertEqual(len(fills), 1)
        f = fills[0]
        self.assertEqual((f["hash"], f["window"], f["market"], f["index"], f["buy"], f["shares"], f["price"], f["tx"]),
                         ("0xmine", "btc-updown-15m-1", "123", 2, True, 5.0, 0.47, "0xt"))
        self.assertEqual(p.own_fills_v2(events, acct, {})[0]["window"], "", "a market of no record: another strategy's")
        sold = copy.deepcopy(events)
        sold[0]["makers"][0]["side"] = "ASK"
        self.assertFalse(p.own_fills_v2(sold, acct, {})[0]["buy"], "an ask of the account's: a sale")
        self.assertEqual(p.own_fills_v2(events, "", {}), [])
        ctl, api, _, (pair,) = await self.placed()
        ctl.owner.live.wallet = types.SimpleNamespace(maker=acct)
        rec = p.Reconcile(ctl)
        asked = []

        async def pages(path, query, size, signed=False):
            asked.append((path, size))
            return (events if path == "/v2/orders/matches" else []), True
        rec.pages = pages
        await rec.run(TP.NOW + 3 * 3600_000)
        self.assertIn(("/v2/orders/matches", 50), asked)
        self.assertEqual(rec.v2_windows(), {"123": p.window_of(pair)})
        self.assertTrue(any(k.startswith("v2|") for k in rec.seen), "taken in")
        ctl.ledger.close()
        legacy, _, _ = controller([TP.market()])
        legacy.owner.live.wallet = types.SimpleNamespace(maker=acct)
        rec2, asked[:] = p.Reconcile(legacy), []
        rec2.pages = pages
        await rec2.run(TP.NOW + 3 * 3600_000)
        self.assertNotIn("/v2/orders/matches", [a for a, _ in asked])
        legacy.ledger.close()

    async def test_the_gateway_redeem(self):
        """A resolved position of the new protocol — told by its own figures (positionId = conditionId << 8 | outcome; a legacy token, a
        hash, never) — redeemed through the Gateway: Predict's authorization asked for it (decimal strings, grouped as the call), then
        Gateway.redeem(positionIds[][], amounts[][], (validFrom, refBlock, nonce, signature)) — selector 0x38582fdd — for the shares the
        Position contract says the account holds; its payout the USDT the receipt shows sent to the account. A legacy winner beside it:
        the legacy redeem. An authorization refused: nothing sent. A sent note of the new protocol booked by the USDT its receipt paid."""
        self.assertTrue(L.predict_position(str(COND << 8 | 1), hex(COND)))
        self.assertTrue(L.predict_position(hex(COND << 8), hex(COND)))
        self.assertFalse(L.predict_position(str(COND << 8 | 1), hex(COND + 1)))
        self.assertFalse(L.predict_position("71164389571296316402917453016521315316458546217599584366227627138549349105823", "0x" + "ab" * 32))
        self.assertFalse(L.predict_position("", hex(COND)) or L.predict_position("x", "0x1") or L.predict_position("5", ""))
        # the chain: the call as encoded, the payout off the receipt
        _, _, _, _, eth_abi, eth_utils = L._eth()
        self.assertEqual(eth_utils.keccak(text=L.GATEWAY_REDEEM)[:4].hex(), "38582fdd")
        self.assertEqual(L.TRANSFER_TOPIC, "0x" + eth_utils.keccak(text="Transfer(address,address,uint256)").hex())
        chain = L.Chain.__new__(L.Chain)
        chain.addresses, chain.wallet, chain.redeem_max_gas = L.ADDRESSES[56], types.SimpleNamespace(maker="0x" + "12" * 20), 0
        sent = []
        maker_topic = "0x" + "0" * 24 + "12" * 20
        usdt = L.ADDRESSES[56]["USDT"]
        receipt = {"status": "0x1", "logs": [
            {"address": usdt, "topics": [L.TRANSFER_TOPIC, "0x" + "0" * 64, maker_topic], "data": hex(7 * L.WEI)},
            {"address": usdt.lower(), "topics": [L.TRANSFER_TOPIC, "0x" + "0" * 64, maker_topic], "data": hex(3 * L.WEI)},
            {"address": usdt, "topics": [L.TRANSFER_TOPIC, "0x" + "0" * 64, "0x" + "0" * 24 + "34" * 20], "data": hex(5 * L.WEI)},
            {"address": "0x" + "99" * 20, "topics": [L.TRANSFER_TOPIC, "0x" + "0" * 64, maker_topic], "data": hex(9 * L.WEI)}]}

        async def send(to, data, sent_=None, max_gas_price=0, cap="", **kw):
            sent.append((to, data, max_gas_price))
            return L.Sent("0xgw") if hasattr(L, "Sent") else "0xgw"

        async def wait(tx, timeout=120.0):
            return receipt
        chain.send, chain.wait = send, wait
        auth = {"validFrom": "1796900000", "refBlock": "51234567", "nonce": "3", "signature": "0x" + "ab" * 65}
        done = await chain.gateway_redeem([[COND << 8]], [[10 * L.WEI]], auth)
        self.assertEqual((str(done), done.payout), ("0xgw", 10 * L.WEI), "the USDT to the account, of USDT alone")
        to, data, cap = sent[0]
        self.assertEqual(to, L.ADDRESSES[56]["PREDICT_GATEWAY"])
        self.assertEqual(data[:4].hex(), "38582fdd")
        decoded = eth_abi.decode(["uint256[][]", "uint256[][]", "(uint256,uint256,uint256,bytes)"], data[4:])
        self.assertEqual(decoded, (((COND << 8,),), ((10 * L.WEI,),), (1796900000, 51234567, 3, bytes.fromhex("ab" * 65))))  # (eth_abi: arrays as tuples)
        self.assertIsNone(chain.usdt_received({"status": "0x1"}))
        with self.assertRaises(L.TxNotSent):
            await chain.gateway_redeem([[1]], [[1]], {"validFrom": "x"})
        with self.assertRaises(L.TxNotSent):
            await chain.gateway_redeem([[1, 2]], [[1]], auth)
        self.assertEqual(len(sent), 1, "nothing sent for either")
        # the bot's redeem pass: a winner of each protocol
        bot = T["make_bot"]()
        await bot.live_prepare()
        api, fake = bot.live.api, bot.live.chain
        for mid, cond, v2 in (("601", COND, True), ("602", 0x5A, False)):
            raw = {**T["market_json"](mid, status="RESOLVED"), "conditionId": hex(cond) if v2 else "0x" + f"{int(mid):064x}"}
            raw["outcomes"] = [{**o, "status": "WON" if o["indexSet"] == 1 else "LOST",
                                **({"positionId": str(cond << 8 | (o["indexSet"] - 1)), "onChainId": str(cond << 8 | (o["indexSet"] - 1))} if v2 else {})}
                               for o in raw["outcomes"]]
            api.markets[mid] = raw
        api.positions_rows = [{"id": "p601", "market": {"id": 601, "title": "new"}, "outcome": {"name": "Up", "indexSet": 1, "positionId": str(COND << 8)},
                               "amount": str(10 * L.WEI)},
                              {"id": "p602", "market": {"id": 602, "title": "old"}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(10 * L.WEI)}]
        asked, gw = [], []

        async def gateway_redeem_auth(positions, amounts):
            asked.append((positions, amounts))
            return auth

        async def gateway_redeem(positions, amounts, auth_, sent=None):
            gw.append((positions, amounts, auth_))
            return L.Redeemed("0xgw", 12 * L.WEI, None)

        async def position_balance(token, owner=None):
            return 12 * L.WEI
        api.gateway_redeem_auth, fake.gateway_redeem, fake.position_balance = gateway_redeem_auth, gateway_redeem, position_balance
        lines, seen = await bot.live_redeem_pass(T["NOW"])
        self.assertEqual(asked, [([[COND << 8]], [[12 * L.WEI]])], "the chain's balance asked for")
        self.assertEqual(gw, [([[COND << 8]], [[12 * L.WEI]], auth)])
        self.assertEqual([r[:3] for r in fake.redeemed], [("0x" + f"{602:064x}", 1, 10 * L.WEI)], "the legacy winner: the legacy redeem")
        self.assertEqual(sorted(s.get("kind") for s in seen if s.get("market_id") in ("601", "602")), ["redeemed", "redeemed"])
        # refused: nothing sent, tried again later
        bot2 = T["make_bot"]()
        await bot2.live_prepare()
        bot2.live.api.markets["601"] = api.markets["601"]
        bot2.live.api.positions_rows = [api.positions_rows[0]]

        async def refused(positions, amounts):
            raise m.RemoteError("HTTP 400: market has not resolved")
        bot2.live.api.gateway_redeem_auth = refused
        bot2.live.chain.gateway_redeem = gateway_redeem
        gw.clear()
        _, seen2 = await bot2.live_redeem_pass(T["NOW"])
        self.assertEqual(gw, [])
        row = next(s for s in seen2 if s.get("market_id") == "601")
        self.assertEqual(row["kind"], "failed")
        self.assertIn("领取授权没拿到", row.get("error", ""))
        # a sent note of the new protocol, booked by the receipt's USDT
        bot3 = T["make_bot"]()
        await bot3.live_prepare()
        chain3 = bot3.live.chain
        chain3.receipt = lambda tx: asyncio.sleep(0, result=receipt)
        chain3.usdt_received = lambda r: 10 * L.WEI
        chain3.redeem_payout = lambda *a: self.fail("a Predict-protocol redeem is not read for PayoutRedemption")
        bot3.store.put(bot3.REDEEM_SENT + "601:1", {"at": T["NOW"], "tx": "0xgw", "amount": str(10 * L.WEI), "title": "new", "predict": True})
        booked, out = await bot3.live_redeem_sent(T["NOW"], [], {}, {})
        self.assertIn("live:redeemed:601:1", booked)
        # Predict's authorization, as its docs show it (unwrapped) or in data; four fields or an error
        client = L.PredictApi("https://api.predict.fun/v1", "k", None)
        client.jwt, client.jwt_exp = "jwt", int(time.time()) + 3600
        answers, bodies = [auth, {"success": True, "data": auth}, {"success": False, "message": "market has not resolved"}, {"validFrom": "1"}], []

        async def post(method, path, payload=None, *a, **k):
            bodies.append((method, path, payload))
            return answers.pop(0)
        client.call = post
        self.assertEqual(await client.gateway_redeem_auth([[COND << 8]], [[10 * L.WEI]]), auth)
        self.assertEqual(bodies[0], ("POST", "/gateway/authorize/redeem", {"positionIds": [[str(COND << 8)]], "amounts": [[str(10 * L.WEI)]]}))
        self.assertEqual(await client.gateway_redeem_auth([[1]], [[1]]), auth, "in data")
        for _ in range(2):
            with self.assertRaises(m.RemoteError):
                await client.gateway_redeem_auth([[1]], [[1]])
        # the sent note of a Predict-protocol redeem says so (the receipt's payout is read by it): a real chain's send path
        bot4 = T["make_bot"]()
        await bot4.live_prepare()

        class GatewayChain(L.Chain):
            def __init__(self, fake):
                self.__dict__["fake"] = fake

            def __getattr__(self, name):
                return getattr(self.__dict__["fake"], name)

            async def gateway_redeem(self, positions, amounts, auth_, sent=None):
                await sent("0xgw4")
                return L.Redeemed("0xgw4", 12 * L.WEI, None)

            async def position_balance(self, token, owner=None):
                return 12 * L.WEI
        bot4.live.chain = GatewayChain(bot4.live.chain)
        bot4.live.api.markets["601"] = api.markets["601"]
        bot4.live.api.positions_rows = [api.positions_rows[0]]
        bot4.live.api.gateway_redeem_auth = gateway_redeem_auth
        notes = []
        real_put = bot4.store.put
        bot4.store.put = lambda key, value: (notes.append((key, value)), real_put(key, value))[1]
        await bot4.live_redeem_pass(T["NOW"])
        sent_notes = [v for k, v in notes if k.startswith(bot4.REDEEM_SENT)]
        self.assertTrue(sent_notes and sent_notes[0].get("predict") is True, sent_notes)

    async def test_live_approve(self):
        """/live approve: the approvals --approve sends, from Telegram — the legacy tracks, then the new Exchange's once they went through;
        none sent without BNB; one at a time; the /live line read again at once; check: read off the chain, nothing sent. A change logged
        and told (TELEGRAM_CHANGES); named in /live's help; the new Exchange's missing allowance points to it."""
        bot = T["make_bot"]()
        await bot.live_prepare()
        chain = bot.live.chain
        sent = []

        async def set_approvals(yb=False, log=None, predict=False):
            sent.append("predict" if predict else "yb" if yb else "std")
            return [("USDT 额度 → 新协议交易所" if predict else "x", "已完成 0xtx" if predict else "已授权")]

        async def check_approvals(yb=False, predict=False):
            return [("USDT 额度 → 新协议交易所", False)] if predict else [("x", True)]
        chain.set_approvals, chain.check_approvals = set_approvals, check_approvals
        refreshed = []
        real_refresh = bot.live.refresh_approvals

        async def refresh():
            refreshed.append(1)
            await real_refresh()
        bot.live.refresh_approvals = refresh
        text = await bot.live_action("approve", ["check"], T["NOW"])
        self.assertIn("没有发送任何交易", text)
        self.assertIn("✗ USDT 额度 → 新协议交易所（新协议）", text)
        self.assertEqual(sent, [], "check: nothing sent")
        text = await bot.live_action("approve", [], T["NOW"])
        self.assertEqual(sent, ["std", "yb", "predict"])
        self.assertIn("✅ 授权都已到位（这次发送了 1 笔）", text)
        self.assertIn("USDT 额度 → 新协议交易所（新协议）：已完成 0xtx", text)
        self.assertEqual(refreshed, [1], "the /live line read again at once")
        sent.clear()

        async def failing(yb=False, log=None, predict=False):
            sent.append("predict" if predict else "yb" if yb else "std")
            return [("x", "失败：no gas")] if not yb and not predict else [("x", "已授权")]
        chain.set_approvals = failing
        text = await bot.live_action("approve", [], T["NOW"])
        self.assertEqual(sent, ["std", "yb"], "a legacy step failed: the new one not sent after it")
        self.assertIn("❌ 授权没有全部完成", text)
        sent.clear()
        chain.bnb = 0
        self.assertIn("没有 BNB", await bot.live_action("approve", [], T["NOW"]))
        self.assertEqual(sent, [])
        chain.bnb = 10 ** 17
        bot.live_approving = True
        self.assertIn("上一次授权还在发送", await bot.live_action("approve", [], T["NOW"]))
        bot.live_approving = False
        self.assertIn("approve", m.Bot.TELEGRAM_CHANGES["/live"])
        self.assertIn("｜approve [check]（1.155.38", bot.live_text(bot.market.now_ms()))
        bot.live.approvals = {**bot.live.approvals, "PREDICT_EXCHANGE": False}
        self.assertIn("新协议交易所 ✗（/live approve）", "\n".join(bot.live.summary_lines()))

    async def test_batches_pages_and_refusals(self):
        """/v2's removal batch never past 100 (its own limit, apart from /v1's measured one); remove_in_batches sends a batch the way it is
        told (remove_predict_batch: /v2's pending and rejected taken as not answered); a /v2 list's page at most 150 whatever
        LIVE_ORDERS_PAGE asks; the mode's client says /v2's refusal code beside Predict's words."""
        self.assertEqual(L.PredictRemoveLimit(ok=400).size(), 100)
        self.assertEqual(L.PredictRemoveLimit().size(), L.REMOVE_START)
        self.assertEqual(L.RemoveLimit(ok=400).size(), 500, "/v1's own: as before")
        calls = []

        class Api:
            blocked_until = 0.0

            async def remove_predict_orders(self, ids):
                calls.append(list(ids))
                return {"removed": [i for i in ids if i != "2"], "noop": [], "rejected": [], "pending": [i for i in ids if i == "2"]}

            async def remove_orders(self, ids):
                raise AssertionError("not /v1")
        out = await L.remove_in_batches(Api(), ["1", "2", "3"], L.PredictRemoveLimit(), patient=False, remover=L.remove_predict_batch)
        self.assertEqual((out["removed"], out["unanswered"]), (["1", "3"], ["2"]), "pending: not taken for removed")
        self.assertEqual(calls, [["1", "2", "3"]])
        client = L.PredictApi("https://api.predict.fun/v1", "k", None)
        client.ORDERS_PAGE = 500
        asked = []

        async def call(method, path, *a, **k):
            asked.append(path)
            return {"success": True, "data": [], "cursor": None}
        client.call = call
        client.jwt, client.jwt_exp = "jwt", int(time.time()) + 3600
        await client.predict_orders()
        await client.paged("/orders", {"status": "OPEN"})
        self.assertIn("first=150", asked[0])
        self.assertIn("first=500", asked[1], "/v1's as asked")
        ctl, _, _ = TP.controller([TP.market()])
        made = p.safe_api("https://api.predict.fun/v1", "k", None)

        async def answer(self, method, path, *a, **k):
            return {"success": False, "error": "create_order_min_order_value_not_met", "message": "below 1 USDT"}
        real = L.PredictApi.call
        L.PredictApi.call = answer
        try:
            with self.assertRaises(L.OrderRejected) as caught:
                await made.call("POST", "/v2/orders", {})
            self.assertEqual(str(caught.exception), "下单被拒绝：create_order_min_order_value_not_met：below 1 USDT")
            with self.assertRaises(L.OrderRejected) as caught:
                await made.call("POST", "/orders", {})
            self.assertEqual(str(caught.exception), "下单被拒绝：below 1 USDT", "/v1's words as ever")
        finally:
            L.PredictApi.call = real
        ctl.ledger.close()


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(PredictPreopenTests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("PREDICT_PREOPEN_OK")
