"""1.155.39 — the rule taker on Predict's new protocol (RULE_PREDICT_PROTOCOL, off by default), the third step of the owner's
"三套策略一起做": a round whose category states PREDICT is bought as any other — the same rules, prices, sizes and stops — with an
IOC bid (what the book offers at the rule's price at once, the rest cancelled by Predict there and then: nothing rests, nothing to
withdraw) signed for the protocol's one Exchange and sent to POST /v2/orders; read under /v2; its fills' prices and the fee it
paid read from its matches; the fee USDT on top of the spend — the account holds every share bought, the cost carries the fee,
and Predict holds the most it can be (about 2%) on top of the spend, which the balance and the allowance must cover. Withdrawals
of what it holds go to /v2/orders/remove. With the switch off: as 1.155.36 (passed over, told once a series). The fee helpers
reproduce Predict's documented figures exactly; /live ptest ioc sends the same IOC bid priced to match nothing.

Offline. Run: python tests/test_predict_rules.py
"""
import asyncio
import copy
import dataclasses
import json
import math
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
import preopen as p  # noqa: E402
import rules as R  # noqa: E402
import test_rules as TR  # noqa: E402  (its taker and fake Predict; its suite runs only as __main__)
import test_predict_v2 as TV2  # noqa: E402  (its make_bot and fake /v2 Predict for /live ptest)

KEY = "0x" + "11" * 32
COND = 0x5E1F  # a condition id: the outcomes' positionIds are it << 8 | their place (Up 0, Down 1)
SLUG = f"xau-updown-15m-{TR.GOLD_0600 // 1000}"
LIMIT = 0.58  # the gold rule's default price (RULE_GOLD_SHUT_CENTS)


def clear() -> None:
    m.PROTOCOLS.clear()
    m.PROTOCOL_TOKENS.clear()
    m.PROTOCOL_SKIPS.clear()


def fee(price: float, shares: float) -> float:
    return L.predict_fill_fee(200, 1, L.to_wei(price), L.to_wei(shares)) / L.WEI


def v2_gold(start=TR.GOLD_0600, mid=901, cond=COND, status="OPEN", **extra) -> dict:
    """test_rules' gold market on the new protocol: its outcomes' positionIds of the Predict layout, its fee terms."""
    mk = TR.gold_market(start, mid, status)
    mk.update({"conditionId": hex(cond), "feeRateBps": 200, "makerFeeBps": 0, "feeExponent": 1, "decimalPrecision": 2, **extra})
    for o in mk["outcomes"]:
        o["onChainId"] = o["positionId"] = str(cond << 8 | (int(o["indexSet"]) - 1))
    return mk


class Api(TR.Api):
    """test_rules' Predict, its categories stating their protocol (``v2_slugs``: PREDICT), and the /v2 order endpoints: an IOC bid
    takes what ``fill`` says and is closed at once — FILLED, or CANCELLED (NO_MARKET_MATCH) for the rest — unless ``ioc_open`` (its
    record still OPEN, a settlement under way, until a removal); its matches as ``legs`` gives them (n -> [(shares, price, fee)])."""

    def __init__(self, taker):
        super().__init__(taker)
        self.v2_slugs: set = set()
        self.legs: dict = {}
        self.order_n: dict = {}
        self.v2_removed: list = []
        self.v2_reads: list = []
        self.matched: list = []
        self.matches_fail = False
        self.ioc_open = False
        self.v1_used: list = []
        self.on_send = None     # called as a request comes in, before the taker's last check (before_send)
        self.on_answer = None   # called right before Predict's answer goes back

    async def call(self, method, path, **kwargs):
        answer = await super().call(method, path, **kwargs)
        if path.startswith("/categories/") and path.removeprefix("/categories/") in self.v2_slugs:
            answer["data"]["protocol"] = "PREDICT"
        return answer

    async def create_order(self, body):
        self.v1_used.append("create")
        return await super().create_order(body)

    async def order(self, oid, digest=""):
        self.v1_used.append("read")
        return await super().order(oid, digest)

    async def remove_orders(self, ids):
        self.v1_used.append("remove")
        return await super().remove_orders(ids)

    async def create_predict_order(self, body):
        signed = body["order"]
        digest = signed["hash"].lower()
        rec = self.taker.record(self.taker.sending[digest])
        self.seen_state.append(rec["orders"][-1]["state"])
        if self.on_send:
            self.on_send()
        if why := self.taker.before_send(body):
            raise p.NotSent(why)
        self.sent.append(copy.deepcopy(body))
        n = len(self.sent)
        oid = str(56787576552609414 + n)  # (Predict's ids: decimal strings too large for a JavaScript number)
        shares = L.from_wei(int(signed["takerAmount"]))
        got = self.fill.get(n, 0.0)
        status = "OPEN" if self.ioc_open else "FILLED" if got >= shares - 1e-9 else "CANCELLED"
        self.rows[digest] = {"id": oid, "hash": digest, "side": "BID", "timeInForce": body["timeInForce"], "price": body["price"],
                             "amount": signed["takerAmount"], "amountFilled": str(L.to_wei(got)), "amountRemaining": "0", "status": status,
                             "statusReason": "NO_MARKET_MATCH" if status == "CANCELLED" else None}
        self.order_n[digest] = n
        if self.timeout:
            self.timeout = False
            raise m.RemoteError("timeout: delivery unknown")
        if self.on_answer:
            self.on_answer()
        return {"order_id": oid, "hash": digest, "removal_locked_until": None}

    async def predict_order(self, digest):
        self.v2_reads.append(digest.lower())
        return copy.deepcopy(self.rows.get(digest.lower()))

    async def remove_predict_orders(self, ids):
        self.v2_removed.append(list(ids))
        for row in self.rows.values():
            if row["id"] in ids and row["status"] == "OPEN":
                row.update(status="CANCELLED", statusReason="USER")
        return {"removed": list(ids), "noop": [], "rejected": [], "pending": []}

    async def predict_matches(self, hashes):
        self.matched.append(list(hashes))
        if self.matches_fail:
            raise m.RemoteError("HTTP 500: matches")
        out = []
        for h in hashes:
            for shares, price, paid in self.legs.get(self.order_n.get(h.lower()), []):
                leg = {"signer": "0x" + "1" * 40, "positionId": str(COND << 8), "amount": str(L.to_wei(shares)), "price": str(L.to_wei(price))}
                out.append({"transactionHash": "0x" + "ab" * 32, "executedAt": "2026-11-16T21:59:00Z", "marketId": 901,
                            "amountFilled": str(L.to_wei(shares)), "priceExecuted": str(L.to_wei(price)),
                            "taker": {**leg, "hash": h.lower(), "side": "BID", "fee": str(L.to_wei(paid))},
                            "makers": [{**leg, "hash": "0x" + "cd" * 32, "signer": "0x" + "2" * 40, "side": "ASK", "fee": "0"}]})
        return out


def taker(mode="on", **env):
    t, _, clock, x = TR.taker(mode, **{"RULE_PREDICT_PROTOCOL": "on", **env})
    api = Api(t)
    t.api = api
    x.owner.live.wallet = L.Wallet(KEY, 56)
    return t, api, clock, x


def book40() -> dict:
    """Forty shares on offer at the rule's price. 1.155.41: an order on the new protocol asks for what the book in hand shows there
    and no more — so the tests of an order partly filled show it forty and give it thirty (the ten at 57¢ gone before it came)."""
    return {"bids": [], "asks": [[0.49, 20], [0.51, 10], [0.57, 10], [0.60, 30]]}


def listed(api, book=None, market=None):
    api.markets["901"] = market or v2_gold()
    api.listed.add(SLUG)
    api.v2_slugs.add(SLUG)
    api.books["901"] = book or {"bids": [], "asks": [[0.49, 20], [0.51, 10], [0.60, 30]]}


class PredictRules(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clear()

    def tearDown(self):
        clear()

    def made(self, **env):
        t, api, clock, x = taker(**env)
        self.addCleanup(x.owner.store.close)
        return t, api, clock, x

    async def test_off_passes_the_round_over_and_on_finds_it_at_once(self):
        """Switched off (the default): a round of the new protocol passed over as 1.155.36 had it — no order, told once a series,
        looked for again ten minutes on. Switched on: looked for at the next tick, and bought."""
        self.assertFalse(m.RuleSettings.from_env({"RULE_TAKER": "on"}).predict_protocol, "off by default")
        t, api, clock, x = self.made(RULE_SHARES="40", RULE_PREDICT_PROTOCOL="off")
        listed(api)
        await t.tick()
        self.assertEqual(api.sent, [])
        w = t.track[SLUG]
        self.assertEqual((w["word"], w["market"]), (m.PROTOCOL_WORDS, None))
        self.assertIn("规则吃单要开“新协议的场次也买”才下单", m.PROTOCOL_WORDS)
        # (1.155.51: noted by its series; the owner is told by the watchdog, of all the new series in one notice — LiveBot.live_protocol_note)
        self.assertEqual([n for n in x.notes if "Predict 新协议" in n], [])
        self.assertEqual({stem: list(row["rounds"].items()) for stem, row in m.PROTOCOL_SKIPS.items()}, {"xau-updown-15m": [(SLUG, {"规则吃单"})]})
        self.assertIn("规则吃单要买它们，在控制台打开“新协议的场次也买”（默认关着", m.protocol_notice(m.PROTOCOL_SKIPS))
        self.assertIn("跳过（控制台“新协议的场次也买”关着", t.protocol_line())
        clock.ms += 5_000
        await t.tick()
        self.assertEqual(api.sent, [], "put off for ten minutes")
        t.configure(dataclasses.replace(t.settings, predict_protocol=True))
        self.assertEqual(w["probe_ms"], 0, "switched on: looked for at the next tick")
        await t.tick()
        self.assertEqual(len(api.sent), 1)
        self.assertEqual(api.sent[0]["timeInForce"], "IOC")
        # ...and switched off again: an order no more (the market already found)
        t.configure(dataclasses.replace(t.settings, predict_protocol=False))
        self.assertEqual(t.protocol_problem(api.markets["901"] | {"categorySlug": SLUG}), m.PROTOCOL_WORDS)
        self.assertEqual(t.protocol_problem({"categorySlug": "xau-updown-15m-1"}), "", "a legacy round: nothing to say")

    async def test_the_ioc_bid_its_fills_its_fee_and_its_result(self):
        """On: the order is an IOC bid under /v2 (not wrapped in data, its price the rule's limit in wei, CANCEL_TAKER, no post-only),
        signed for the one Exchange — the Up outcome's positionId, the spend exactly the limit times the shares, expiring before the
        start — its hash on the record before the request; Predict closes it at once with 30 of its 40 filled: no removal is sent;
        its matches give the prices (20 at 49¢, 10 at 51¢) and the fee; the account holds all 30 (the fee was USDT); the cost
        carries the fee; settled, the P&L is the 30 paid out less that cost."""
        t, api, clock, x = self.made(RULE_SHARES="40")
        listed(api, book=book40())
        api.fill[1] = 30.0
        api.legs[1] = [(20, 0.49, fee(0.49, 20)), (10, 0.51, fee(0.51, 10))]
        await t.tick()
        self.assertEqual(len(api.sent), 1)
        self.assertEqual(api.v1_used, [], "nothing under /v1")
        body = api.sent[0]
        self.assertEqual(set(body), {"order", "price", "timeInForce", "selfTradePrevention"})
        self.assertEqual((body["price"], body["timeInForce"], body["selfTradePrevention"]), (str(L.to_wei(LIMIT)), "IOC", "CANCEL_TAKER"))
        o = body["order"]
        self.assertEqual((o["positionId"], o["side"], o["builder"]), (str(COND << 8), 0, None))
        self.assertEqual((int(o["takerAmount"]), int(o["makerAmount"])), (40 * L.WEI, 40 * L.to_wei(LIMIT)))
        self.assertEqual(int(o["expiration"]), TR.GOLD_0600 // 1000 - R.EXPIRY_BEFORE_S)
        wallet = x.owner.live.wallet
        self.assertEqual(o["hash"], wallet.predict_order_hash({**{k: v for k, v in o.items() if k not in ("signature", "hash")}, "builder": L.ZERO_HASH}).lower())
        self.assertEqual(api.seen_state, ["placing"], "the hash saved before the request")
        rec = t.record(SLUG)
        order = rec["orders"][0]
        hold = L.predict_max_fee(int(o["makerAmount"]), int(o["takerAmount"]), 200, 0, 1, 2, "IOC") / L.WEI
        self.assertEqual((order["protocol"], order["tif"], order["fee_exp"]), ("PREDICT", "IOC", 1))
        self.assertAlmostEqual(order["fee_hold"], hold, 12)
        self.assertAlmostEqual(hold, 40 * LIMIT * 0.019802, 6, "about 2% held on top of the spend")
        self.assertAlmostEqual(t.pending_usd(), 40 * LIMIT + hold, 9, "in flight: the spend and the most the fee can be")
        clock.ms += R.FILL_READ_MS
        api.books["901"] = {"bids": [], "asks": [[0.60, 30]]}
        await t.tick()
        order = t.record(SLUG)["orders"][0]
        self.assertEqual(api.v2_removed, [], "an IOC order: nothing of it rests, nothing to withdraw")
        self.assertEqual(order["state"], "closing")
        self.assertEqual(api.matched, [[order["hash"]]])
        paid = fee(0.49, 20) + fee(0.51, 10)
        self.assertAlmostEqual(order["avg"], (20 * 0.49 + 10 * 0.51) / 30, 12)
        self.assertTrue(order["avg_stated"])
        self.assertAlmostEqual(order["fee_paid"], paid, 12)
        self.assertEqual(order["fills_read"], 30.0)
        filled_note = next(n for n in x.notes if "🎯 规则吃单成交" in n)
        self.assertIn("49.7¢ × 30 份", filled_note)
        self.assertIn(f"新协议：手续费 ${paid:,.4f} 另付", filled_note)
        self.assertNotIn("估算", filled_note)
        self.assertAlmostEqual(t.pending_usd(), 10 * LIMIT + hold / 4, 9, "closing: its unfilled part and its share of the hold")
        clock.ms = order["left_ms"] + R.LATE_FILL_MS
        await t.tick()
        order = t.record(SLUG)["orders"][0]
        self.assertEqual(order["state"], "final")
        self.assertEqual(len(api.matched), 1, "read once for its 30 shares")
        self.assertEqual(api.v1_used, [])
        self.assertAlmostEqual(R.filled_by_outcome(t.recs, clock.ms)[("901", 1)], 30.0, 9, "every share held: the fee was USDT")
        rec = t.record(SLUG)
        self.assertAlmostEqual(R.cost(rec), 20 * 0.49 + 10 * 0.51 + paid, 9)
        self.assertAlmostEqual(R.spent_on(t.recs, R.day_of(order["at"]), "on"), R.cost(rec), 9)
        self.assertIn("已下 1 张，1 张有成交，手续费 $", t.protocol_line())
        self.assertIn("也买（控制台“新协议的场次也买”开着）", t.protocol_line())
        self.assertIn("新协议（Predict 12-17 上线）的场次：也买", t.status())
        clock.ms = rec["end_ms"] + R.SETTLE_AFTER_MS
        api.markets["901"]["outcomes"][0]["status"] = "WON"
        api.markets["901"]["status"] = "RESOLVED"
        await t.tick()
        rec = t.record(SLUG)
        self.assertEqual(rec["result"], "up")
        self.assertAlmostEqual(rec["pnl"], 30 - (20 * 0.49 + 10 * 0.51 + paid), 6)
        self.assertEqual(x.redeemed, ["901"])

    async def test_fills_whose_prices_are_not_read_are_booked_at_the_limit_until_settlement(self):
        """The matches unreadable: the fills booked at the limit, the fee worked out at it (the most it can be up to 50¢ — here at
        58¢, Predict's formula all the same), said so in the notice; read again at the order's next read and at its settlement,
        which books Predict's own figures. Matches that do not add up to the record's fills yet are not taken."""
        t, api, clock, x = self.made(RULE_SHARES="40")
        listed(api, book=book40())
        api.fill[1] = 30.0
        api.legs[1] = [(20, 0.49, fee(0.49, 20)), (10, 0.51, fee(0.51, 10))]
        api.matches_fail = True
        await t.tick()
        clock.ms += R.FILL_READ_MS
        api.books["901"] = {"bids": [], "asks": []}
        await t.tick()
        order = t.record(SLUG)["orders"][0]
        self.assertIsNone(order.get("avg"))
        self.assertIn("HTTP 500", order["fills_error"])
        self.assertAlmostEqual(R.fee_usd(order), fee(LIMIT, 30), 12)
        self.assertAlmostEqual(R.cost(t.record(SLUG)), 30 * LIMIT + fee(LIMIT, 30), 9)
        note = next(n for n in x.notes if "🎯 规则吃单成交" in n)
        self.assertIn("（按费率估算）", note)
        self.assertIn("成交价还没读到，先按限价记", note)
        api.matches_fail = False
        api.legs[1] = [(20, 0.49, fee(0.49, 20))]  # (one of the two settlements listed so far: 20 of the 30)
        clock.ms = order["left_ms"] + R.LATE_FILL_MS
        await t.tick()
        order = t.record(SLUG)["orders"][0]
        self.assertEqual(order["state"], "final")
        self.assertIsNone(order.get("fee_paid"), "20 of 30 in the matches: not taken")
        self.assertIn("还没对上", order["fills_error"])
        api.legs[1] = [(20, 0.49, fee(0.49, 20)), (10, 0.51, fee(0.51, 10))]
        rec = t.record(SLUG)
        clock.ms = rec["end_ms"] + R.SETTLE_AFTER_MS
        api.markets["901"]["outcomes"][1]["status"] = "WON"
        api.markets["901"]["status"] = "RESOLVED"
        await t.tick()
        rec = t.record(SLUG)
        order = rec["orders"][0]
        paid = fee(0.49, 20) + fee(0.51, 10)
        self.assertEqual(rec["result"], "down")
        self.assertAlmostEqual(order["avg"], (20 * 0.49 + 10 * 0.51) / 30, 12)
        self.assertAlmostEqual(order["fee_paid"], paid, 12)
        self.assertNotIn("fills_error", order)
        self.assertAlmostEqual(rec["pnl"], -(20 * 0.49 + 10 * 0.51 + paid), 6, "Down won: the cost lost, the fee in it")

    async def test_a_fill_that_shows_after_the_read(self):
        """Two more shares settled after the matches were read (matched just before the order closed, shown late): booked at the limit,
        their fee worked out on top of Predict's figure for the 30 already read; read again, and Predict's figures taken once the
        matches add up — at the latest at the settlement."""
        t, api, clock, x = self.made(RULE_SHARES="40")
        listed(api, book=book40())
        api.fill[1] = 30.0
        api.legs[1] = [(20, 0.49, fee(0.49, 20)), (10, 0.51, fee(0.51, 10))]
        await t.tick()
        clock.ms += R.FILL_READ_MS
        api.books["901"] = {"bids": [], "asks": []}
        await t.tick()
        order = t.record(SLUG)["orders"][0]
        paid = fee(0.49, 20) + fee(0.51, 10)
        self.assertAlmostEqual(order["fee_paid"], paid, 12)
        api.rows[order["hash"]]["amountFilled"] = str(L.to_wei(32))
        clock.ms = order["left_ms"] + R.LATE_FILL_MS
        await t.tick()
        order = t.record(SLUG)["orders"][0]
        self.assertEqual((order["state"], order["filled"]), ("final", 32.0))
        self.assertEqual(len(api.matched), 2, "read again for its 32")
        self.assertAlmostEqual(R.fee_usd(order), paid + fee(LIMIT, 2), 12, "Predict's figure for the 30, the 2 worked out at the limit")
        self.assertAlmostEqual(order["avg"], (20 * 0.49 + 10 * 0.51 + 2 * LIMIT) / 32, 12)
        self.assertFalse(order["avg_stated"])
        api.legs[1].append((2, 0.55, fee(0.55, 2)))
        rec = t.record(SLUG)
        clock.ms = rec["end_ms"] + R.SETTLE_AFTER_MS
        api.markets["901"]["outcomes"][0]["status"] = "WON"
        api.markets["901"]["status"] = "RESOLVED"
        await t.tick()
        rec = t.record(SLUG)
        order = rec["orders"][0]
        self.assertAlmostEqual(R.fee_usd(order), paid + fee(0.55, 2), 12)
        self.assertAlmostEqual(order["avg"], (20 * 0.49 + 10 * 0.51 + 2 * 0.55) / 32, 12)
        self.assertTrue(order["avg_stated"])
        self.assertAlmostEqual(rec["pnl"], 32 - (20 * 0.49 + 10 * 0.51 + 2 * 0.55 + paid + fee(0.55, 2)), 6)

    async def test_the_balance_and_the_allowance_cover_the_fee_too(self):
        """Predict holds the most the fee can be on top of the spend. 1.155.41: a balance enough for the spend alone buys what it
        pays for with that hold on top — it bought nothing before, the whole order refused at every look where a legacy round buys
        what it can. An allowance enough for the spend alone is no ground for the order (said so); enough for both, it goes."""
        spend = 40 * LIMIT
        hold = L.predict_max_fee(L.to_wei(spend), 40 * L.WEI, 200, 0, 1, 2, "IOC") / L.WEI
        t0, api0, clock0, x0 = self.made(RULE_SHARES="40")
        listed(api0, book=book40())
        x0.state.usd = spend + hold / 2
        await t0.tick()
        self.assertEqual(len(api0.sent), 1, "sized to the balance, the hold counted")
        o = api0.sent[0]["order"]
        need = lambda n: n * LIMIT + L.predict_max_fee(L.to_wei(n * LIMIT), n * L.WEI, 200, 0, 1, 2, "IOC") / L.WEI
        self.assertEqual(int(o["takerAmount"]), 39 * L.WEI)
        self.assertLessEqual(need(39), x0.state.usd)
        self.assertGreater(need(40), x0.state.usd, "one share more and the balance would not cover it")
        self.assertAlmostEqual(t0.pending_usd(), need(39), 9)
        t, api, clock, x = self.made(RULE_SHARES="40")
        listed(api, book={"bids": [], "asks": []})
        x.state.usd = 1000.0
        await t.tick()  # (the round found, nothing on offer yet)
        api.books["901"] = book40()
        allowed = {"PREDICT_EXCHANGE": L.to_wei(spend) + L.to_wei(hold) // 2}

        async def allowance(key):
            return allowed.get(key, 10 ** 30)
        x.owner.live.chain = types.SimpleNamespace(allowance=allowance)
        t.allowance.clear()
        t.track[SLUG]["look_ms"] = 0
        clock.ms += 1_000
        await t.tick()
        self.assertEqual(api.sent, [])
        self.assertIn("交易所授权额度不足（新协议交易所", t.track[SLUG]["word"])
        allowed["PREDICT_EXCHANGE"] = L.to_wei(spend) + L.to_wei(hold) + 1
        t.allowance.clear()
        t.track[SLUG]["look_ms"] = 0
        clock.ms += 1_000
        await t.tick()
        self.assertEqual(len(api.sent), 1, "both covered: the order goes")

    async def test_an_order_still_open_is_withdrawn_under_v2(self):
        """An IOC order its read still finds open (a settlement under way): withdrawn by its id through /v2/orders/remove, never /v1."""
        t, api, clock, x = self.made(RULE_SHARES="40")
        listed(api, book=book40())
        api.fill[1] = 30.0
        api.ioc_open = True
        await t.tick()
        clock.ms += R.FILL_READ_MS
        api.books["901"] = {"bids": [], "asks": []}
        await t.tick()
        order = t.record(SLUG)["orders"][0]
        self.assertEqual(api.v2_removed, [[order["id"]]])
        self.assertEqual(api.v1_used, [])
        self.assertTrue(order.get("removed"))

    async def test_the_stop_withdraws_each_protocols_orders_at_its_own_end(self):
        """The emergency stop's pass: a legacy order and a new-protocol one resting, each withdrawn at its own endpoint, side by side;
        one of the new protocol whose answer went missing looked for by its hash under /v2; more than a hundred ids in batches of one
        hundred (POST /v2/orders/remove takes no more)."""
        t, api, clock, x = self.made()
        now = clock.ms
        base = {"mode": "on", "start_ms": TR.GOLD_0600, "end_ms": TR.GOLD_0600 + 900_000, "market_id": "901", "index_set": 1, "side": "up",
                "rule": "gold_shut", "name": "金"}
        legacy = {"id": "7", "hash": "0x" + "a1" * 32, "state": "open", "shares": 10.0, "filled": 0.0, "limit": 0.5, "at": now, "expires": now // 1000 + 600}
        v2 = {**legacy, "id": "56787576552609415", "hash": "0x" + "b2" * 32, "protocol": "PREDICT"}
        lost = {**legacy, "id": "", "hash": "0x" + "c3" * 32, "state": "unknown", "protocol": "PREDICT"}
        api.rows[v2["hash"]] = {"id": v2["id"], "status": "OPEN", "amount": str(10 * L.WEI), "amountFilled": "0"}
        api.rows[legacy["hash"]] = {"id": "7", "status": "OPEN", "amount": str(10 * L.WEI), "amountFilled": "0"}
        api.rows[lost["hash"]] = {"id": "56787576552609499", "status": "OPEN", "amount": str(10 * L.WEI), "amountFilled": "0"}
        t.recs["a"] = {**base, "slug": "a", "orders": [legacy]}
        t.recs["b"] = {**base, "slug": "b", "orders": [v2, lost]}
        line = await t.withdraw_all("测试")
        self.assertEqual(api.removed, ["7"], "the legacy order at /v1/orders/remove")
        self.assertEqual(sorted(api.v2_removed[0]), ["56787576552609415", "56787576552609499"], "the new protocol's at /v2/orders/remove")
        self.assertIn(lost["hash"], api.v2_reads, "the lost answer looked for under /v2")
        self.assertIn("3 张挂着的单已请求撤回，Predict 确认 3 张", line)
        api.v2_removed.clear()
        out = await t.remove_ids([str(i) for i in range(150)], predict=True)
        self.assertEqual([len(b) for b in api.v2_removed], [100, 50])
        self.assertEqual(len(out["removed"]), 150)

    async def test_a_round_whose_figures_do_not_agree_is_not_bought(self):
        """A category that states PREDICT with outcomes that are no Predict positions — or a legacy one whose outcomes are — no order:
        the wrong exchange's signature would be refused. Fee terms the code cannot read: no order either."""
        t, api, clock, x = self.made(RULE_SHARES="40")
        mk = v2_gold()
        for o in mk["outcomes"]:
            o["onChainId"] = o["positionId"] = str(123456789 + int(o["indexSet"]))
        listed(api, market=mk)
        await t.tick()
        self.assertEqual(api.sent, [])
        self.assertIn("新协议的市场，结果却不是新协议的编号", t.track[SLUG]["word"])
        clear()
        t2, api2, clock2, _ = self.made(RULE_SHARES="40")
        listed(api2)
        api2.v2_slugs.clear()  # the category states no protocol: a legacy round — whose outcomes are Predict positions
        await t2.tick()
        self.assertEqual(api2.sent, [])
        self.assertIn("旧协议的市场，结果却是新协议的编号", t2.track[SLUG]["word"])
        clear()
        t3, api3, clock3, _ = self.made(RULE_SHARES="40")
        listed(api3, market=v2_gold(feeExponent=0))
        await t3.tick()
        self.assertEqual(api3.sent, [])
        self.assertIn("新协议市场的手续费设置读不懂", t3.track[SLUG]["word"])

    async def test_paper_books_a_round_as_the_new_protocol_does(self):
        """只记录 on a new-protocol round: the record marked so — its fee USDT on top, every share held."""
        t, api, clock, x = self.made(mode="paper", RULE_SHARES="40")
        listed(api)
        await t.tick()
        rec = t.record(SLUG, "paper")
        o = rec["orders"][0]
        self.assertEqual((o["protocol"], o["fee_exp"], o["filled"]), ("PREDICT", 1, 30.0))
        self.assertAlmostEqual(R.net(rec), 30.0, 9)
        self.assertAlmostEqual(R.cost(rec), 20 * 0.49 + 10 * 0.51 + fee(o["avg"], 30), 9)
        self.assertEqual(api.sent, [])

    async def test_the_last_check_reads_a_v2_body(self):
        """before_send finds the order of a /v2 body (not wrapped in data) — and one it never prepared is no order of this moment."""
        t, api, clock, x = self.made(RULE_SHARES="40")
        self.assertEqual(t.before_send({"order": {"hash": "0x" + "9" * 64}}), "不是规则吃单这一刻要发的订单")
        listed(api)
        await t.tick()
        self.assertEqual(len(api.sent), 1, "its own last check passed")

    async def test_the_last_check_and_a_stop_while_the_request_is_out(self):
        """The last check before the bytes leave holds the fee too: a balance that fell under the spend and the fee's hold since the
        look — no order (said so). An order answered after real trading was paused meanwhile: withdrawn at once, under /v2."""
        t, api, clock, x = self.made(RULE_SHARES="40")
        listed(api, book=book40())
        spend = 40 * LIMIT
        hold = L.predict_max_fee(L.to_wei(spend), 40 * L.WEI, 200, 0, 1, 2, "IOC") / L.WEI
        api.on_send = lambda: setattr(x.state, "usd", spend + hold / 2)
        await t.tick()
        self.assertEqual(api.sent, [])
        order = t.record(SLUG)["orders"][0]
        self.assertEqual(order["state"], "not_sent")
        self.assertIn("不足本单", order["error"])
        t2, api2, clock2, x2 = self.made(RULE_SHARES="40")
        listed(api2)
        api2.ioc_open = True
        api2.on_answer = lambda: setattr(x2.state, "paused", "测试暂停")
        await t2.tick()
        order = t2.record(SLUG)["orders"][0]
        self.assertEqual(api2.v2_removed, [[order["id"]]], "withdrawn at once, under /v2")
        self.assertEqual(api2.v1_used, [])

    async def test_an_order_asks_for_no_more_than_stands_at_the_rules_price(self):
        """1.155.41. An IOC's price on the new protocol bounds the AVERAGE of its fills (Predict: "the worst average price you
        accept"; its Exchange checks the taker's whole spend), not each share: 46 on offer at 30¢, 200 at 62¢, the rule ≤58¢, the
        window 150 — the order for all 150 that a legacy round sends (its LIMIT order binds every share: 1.154.15's sweep) could
        take 104 of the 62¢ ones at an average of 52¢. It asks for the 46. What shows at the price after it is another order's,
        beyond what the first may still take."""
        book = {"bids": [], "asks": [[0.30, 46], [0.62, 200]]}
        t, api, clock, x = self.made(RULE_SHARES="150")
        listed(api, book=copy.deepcopy(book))
        await t.tick()
        self.assertEqual(len(api.sent), 1)
        o = api.sent[0]["order"]
        self.assertEqual((int(o["takerAmount"]), int(o["makerAmount"])), (46 * L.WEI, 46 * L.to_wei(LIMIT)))
        self.assertEqual(api.sent[0]["price"], str(L.to_wei(LIMIT)))
        self.assertEqual(t.record(SLUG)["orders"][0]["seen"], 46.0)
        api.books["901"] = {"bids": [], "asks": [[0.50, 100], [0.62, 200]]}  # a ladder's next steps, the first order's answer not read yet
        t.track[SLUG]["look_ms"] = 0
        clock.ms += 300
        await t.tick()
        self.assertEqual(len(api.sent), 2, "what stands beyond the first order's claim: a second order, at once")
        self.assertEqual(int(api.sent[1]["order"]["takerAmount"]), 54 * L.WEI, "100 on offer less the 46 the first may still take")
        # a legacy round, the same book: the order for all the window may buy, as ever
        clear()
        t2, api2, clock2, x2 = self.made(RULE_SHARES="150")
        api2.markets["901"] = TR.gold_market(TR.GOLD_0600)
        api2.listed.add(SLUG)
        api2.books["901"] = copy.deepcopy(book)
        await t2.tick()
        self.assertEqual(len(api2.sent), 1)
        legacy = api2.sent[0]["data"]["order"]
        self.assertEqual(int(legacy["takerAmount"]), 150 * L.WEI)
        self.assertEqual(api2.sent[0]["data"]["strategy"], "LIMIT")

    async def test_the_days_cap_holds_the_fee_too(self):
        """1.155.41: RULE_MAX_DAY_USD on a new-protocol round — the order sized so its spend and the most its fee can be stay
        within the cap (51 shares at 58¢ were $30.17 of a $30 cap); a legacy round's as before."""
        t, api, clock, x = self.made(RULE_SHARES="100", RULE_MAX_DAY_USD="30")
        listed(api, book={"bids": [], "asks": [[0.49, 300]]})
        await t.tick()
        o = api.sent[0]["order"]
        self.assertEqual(int(o["takerAmount"]), 50 * L.WEI)
        spent = R.spent_on(t.recs, R.day_of(clock.ms), "on")
        self.assertLessEqual(spent, 30.0)
        self.assertAlmostEqual(spent, 50 * LIMIT + L.predict_max_fee(L.to_wei(50 * LIMIT), 50 * L.WEI, 200, 0, 1, 2, "IOC") / L.WEI, 9)
        clear()
        t2, api2, clock2, x2 = self.made(RULE_SHARES="100", RULE_MAX_DAY_USD="30")
        api2.markets["901"] = TR.gold_market(TR.GOLD_0600)
        api2.listed.add(SLUG)
        api2.books["901"] = {"bids": [], "asks": [[0.49, 300]]}
        await t2.tick()
        self.assertEqual(int(api2.sent[0]["data"]["order"]["takerAmount"]), 51 * L.WEI, "a legacy round: its fee is taken in shares")

    def test_fit(self):
        """fit: a legacy round's size is usd / limit as it always was; a new-protocol round's is the most whole shares whose spend
        and reserve fit — place's own sum to the float, one share more over it."""
        t, api, clock, x = self.made()
        legacy = {"market": TR.gold_market(TR.GOLD_0600) | {"categorySlug": "xau-updown-15m-1"}}
        new = {"market": v2_gold() | {"categorySlug": SLUG}}
        m.PROTOCOLS[SLUG] = m.PREDICT_PROTOCOL
        terms = L.predict_fee_terms(new["market"], 200)
        need = lambda n, limit: float(n * limit) + L.predict_max_fee(L.to_wei(n * limit), L.to_wei(n), *terms, "IOC") / L.WEI
        for cents in (1, 7, 33, 49, 50, 58, 77, 99):
            limit = R.D(cents) / 100
            for usd in (0.0, 0.5, 1.0, 1.02, 29.58, 30.0, 30.17, 123.456, 999.99, 25_000.0):
                plain = R.D(str(usd)) / limit
                self.assertEqual(t.fit(legacy, limit, usd), plain.to_integral_value(rounding="ROUND_FLOOR"))
                self.assertEqual(t.fit(legacy, limit, usd, whole=False), plain)
                n = t.fit(new, limit, usd)
                self.assertEqual(n, n.to_integral_value())
                self.assertEqual(t.fit(new, limit, usd, whole=False), n)
                self.assertGreaterEqual(n, 0)
                self.assertGreater(need(n + 1, limit), usd, (cents, usd))
                if n >= 1:
                    self.assertLessEqual(need(n, limit), usd, (cents, usd))
                self.assertLessEqual(n, plain)
        # the edge — a balance of exactly what k shares take, and the float just under it: there the one estimate is a share over
        # (the float sum rounds) or a share under (the reserve is not quite a fixed part of the spend), and the step down / up
        # after it is what gives the answer
        for cents, usd, estimate, most in (("0.55", 41.5059414, 74, 73), ("0.67", 466.67159322, 683, 682),
                                           ("0.22", 325.09248155999995, 1448, 1449), ("0.11", 272.36871816, 2427, 2428)):
            limit = R.D(cents)
            first = R.D(str(usd)) / limit
            first = first.to_integral_value(rounding="ROUND_FLOOR")
            self.assertEqual((R.D(str(usd)) * first / R.D(str(need(first, limit)))).to_integral_value(rounding="ROUND_FLOOR"), estimate,
                             "(the estimate alone: a share off)")
            self.assertEqual(t.fit(new, limit, usd), most, (cents, usd))
        rnd = random.Random(41)
        for _ in range(1500):
            limit = R.D(rnd.randrange(1, 100)) / 100
            k = R.D(rnd.choice([rnd.randrange(1, 60), rnd.randrange(1, 3000), rnd.randrange(1, 200_000)]))
            at = need(k, limit)
            self.assertEqual(t.fit(new, limit, at), k, f"{limit} x {k}: exactly what they take")
            self.assertEqual(t.fit(new, limit, math.nextafter(at, 0.0)), k - 1, f"{limit} x {k}: the float under it")
        unreadable = {"market": v2_gold(feeExponent=0) | {"categorySlug": SLUG}}
        self.assertEqual(t.fit(unreadable, R.D("0.58"), 30.0), 51, "fee terms that do not read: place refuses that order itself")

    async def test_warm_reads_the_allowance_an_order_will_ask_for(self):
        """1.155.41: the preparation before an offer shows (warm) reads the new protocol's Exchange for a round there — it read the
        legacy exchange's, which no order of that round asks for, and the order then waited for the chain between its offer and its
        signature. With it in hand the order makes no chain read."""
        asked = []

        async def allowance(key):
            asked.append(key)
            return 2 ** 256 - 1
        t, api, clock, x = self.made(RULE_SHARES="40")
        listed(api, book={"bids": [], "asks": []})
        x.owner.live.chain = types.SimpleNamespace(allowance=allowance)
        t.allowance.clear()
        await t.tick()
        await t.warm()
        self.assertEqual(asked, ["PREDICT_EXCHANGE"])
        self.assertEqual(sorted(t.allowance), ["PREDICT_EXCHANGE"])
        asked.clear()
        api.books["901"] = {"bids": [], "asks": [[0.49, 300]]}
        t.track[SLUG]["look_ms"] = 0
        clock.ms += 1_000
        await t.tick()
        self.assertEqual(len(api.sent), 1)
        self.assertEqual(asked, [], "in hand: nothing asked of the chain between the offer and the order")
        clear()
        asked.clear()
        t2, api2, clock2, x2 = self.made(RULE_SHARES="40")
        api2.markets["901"] = TR.gold_market(TR.GOLD_0600)
        api2.listed.add(SLUG)
        api2.books["901"] = {"bids": [], "asks": []}
        x2.owner.live.chain = types.SimpleNamespace(allowance=allowance)
        t2.allowance.clear()
        await t2.tick()
        await t2.warm()
        self.assertEqual(asked, ["CTF_EXCHANGE"], "a legacy round: its own exchange, as before")

    async def test_an_ioc_of_the_last_two_minutes_gets_no_guard(self):
        """1.155.41: the guard of the start's last two minutes withdraws what may rest into the window — a LIMIT order's rest. An IOC
        rests nothing (Predict cancels what it did not fill there and then): no guard, no removal asked for an order already closed."""
        t, api, clock, x = self.made()
        t.running = True
        self.addCleanup(lambda: [task.cancel() for task in list(t.tail_tasks)])
        rec = {"slug": SLUG, "name": "金", "mode": "on", "orders": []}
        base = {"id": "56787576552609415", "state": "open", "tail": True, "shares": 10.0, "filled": 0.0, "limit": 0.5,
                "expires": clock.ms // 1000 + 150}
        ioc = {**base, "hash": "0x" + "b2" * 32, "protocol": "PREDICT", "tif": "IOC"}
        t.ensure_tail_guard(rec, ioc, clock.ms)
        self.assertEqual((len(t.tail_tasks), t.tail_guarded), (0, set()))
        legacy = {**base, "id": "7", "hash": "0x" + "a1" * 32}
        t.ensure_tail_guard(rec, legacy, clock.ms + 10_000)
        self.assertEqual((len(t.tail_tasks), t.tail_guarded), (1, {legacy["hash"]}), "a legacy order of those minutes: guarded as ever")

    async def test_the_records_are_walked_once_an_order(self):
        """1.155.41: what this taker's orders still out may take (pending_usd: every record kept, walked twice) is worked out once
        between an offer and its order — the look's figure handed to the gate. It was worked out again there, and a third time when
        another strategy had filled since the balance was read. Both protocols; the gate's verdicts as before."""
        for legacy in (False, True):
            clear()
            t, api, clock, x = self.made(RULE_SHARES="40")
            if legacy:
                api.markets["901"] = TR.gold_market(TR.GOLD_0600)
                api.listed.add(SLUG)
                api.books["901"] = book40()
            else:
                listed(api, book=book40())
            x.owner.live_spent_besides = lambda who: 5.0  # (another strategy filled $5 since the balance was read: the third walk's case)
            walks, plain = [], t.pending_usd
            t.pending_usd = lambda: walks.append(1) or plain()
            await t.tick()
            self.assertEqual(len(api.sent), 1, legacy)
            self.assertEqual(len(walks), 1, f"legacy={legacy}: once an order")
            # the gate by itself: the figure handed in is the one it goes by; none handed, it works it out
            walks.clear()
            x.state.usd = 30.0
            self.assertEqual(t.block(10.0, net=True, pending=0.0), "")
            self.assertIn("在途的规则单还要 $25.00，剩下的不足本单 $10.00", t.block(10.0, net=True, pending=25.0))
            self.assertIn("读到之后其他策略又成交了 $5.00、在途的规则单还要 $16.00，剩下的不足本单 $10.00", t.block(10.0, net=True, pending=16.0))
            self.assertIn("读到之后其他策略又成交了 $5.00，剩下的不足本单 $26.00", t.block(26.0, net=True, pending=0.0))
            self.assertEqual(walks, [], "handed in: not worked out again")
            own = plain()
            self.assertGreater(own, 20.0, "the order just sent is still out")
            self.assertIn(f"在途的规则单还要 ${own:,.2f}", t.block(10.0, net=True))
            self.assertEqual(len(walks), 1, "not handed in: worked out here, once")
            self.assertEqual(t.block(10.0), "", "not net (an order's bytes): the orders out are not counted, nor walked")
            self.assertEqual(len(walks), 1)

    async def test_what_was_spent_and_bought_in_a_windows_course(self):
        """The spend learned since the balance was read, and a course's part of a record, carry the new protocol's fee; its shares
        are all held."""
        t, api, clock, x = self.made()
        o = {"live": True, "filled": 10.0, "avg": 0.4, "limit": 0.45, "fee_bps": 200, "fill_wall": 2_000, "protocol": "PREDICT",
             "fee_exp": 1, "fee_paid": 0.05, "fills_read": 10.0, "state": "final"}
        t.recs["z"] = {"mode": "on", "orders": [o]}
        self.assertAlmostEqual(R.RuleTaker.spent_since(t, 1_000), 4.05, 12)
        self.assertEqual(R.RuleTaker.spent_since(t, 3_000), 0.0)
        shares, spent, pnl = R.course_part({"result": "up", "pnl": 1.0, "side": "up", "orders": [o]})
        self.assertEqual(shares, 10.0)
        self.assertAlmostEqual(spent, 4.05, 12)
        self.assertAlmostEqual(pnl, 10 - 4.05, 12, "every share paid out: the fee was USDT")
        legacy = {k: v for k, v in o.items() if k not in ("protocol", "fee_exp", "fee_paid", "fills_read")}
        self.assertAlmostEqual(R.course_part({"result": "up", "pnl": 1.0, "side": "up", "orders": [legacy]})[1], 4.0, 12, "legacy: the fee in shares")

    async def test_a_client_that_cannot_withdraw_a_v2_order_is_passed_over(self):
        t, api, clock, x = self.made()
        legacy_only = types.SimpleNamespace(remove_orders=lambda ids: None)
        with self.assertRaises(m.RemoteError):
            await t.remove_ids(["1"], [legacy_only], predict=True)
        out = await t.remove_ids(["1"], [legacy_only, api], predict=True)
        self.assertEqual((out["removed"], api.v2_removed), (["1"], [["1"]]))

    def test_settings_and_the_control_page(self):
        self.assertTrue(m.RuleSettings.from_env({"RULE_TAKER": "on", "RULE_PREDICT_PROTOCOL": "on"}).predict_protocol)
        self.assertFalse(m.RuleSettings.from_env({"RULE_TAKER": "on", "RULE_PREDICT_PROTOCOL": "off"}).predict_protocol)
        self.assertIn("RULE_PREDICT_PROTOCOL", m.CONTROL_KEY_SET)
        self.assertEqual(m.CONTROL_FORMS["RULE_PREDICT_PROTOCOL"]["options"], [["off", "off 新协议场次跳过"], ["on", "on 新协议场次也买"]])
        hint = next(h for k, _, h in m.CONTROL_KEYS if k == "RULE_PREDICT_PROTOCOL")
        self.assertIn("/live ptest ioc", hint)
        for flag in ("on", "off"):
            cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", "RULE_TAKER": "paper", "RULE_PREDICT_PROTOCOL": flag})
            self.assertEqual(m.Bot.control_values(types.SimpleNamespace(config=cfg))["RULE_PREDICT_PROTOCOL"], flag)


class Client(L.PredictApi):
    """The real client, its sending replaced: each request, and a canned answer."""

    def __init__(self, answer):
        super().__init__("https://api.predict.fun/v1", "k", None)
        self.sent, self.answer = [], answer

    async def send(self, method, path, payload, timeout):
        self.sent.append((method, path, self.url(path)))
        return json.dumps(self.answer)


class Fees(unittest.IsolatedAsyncioTestCase):
    def test_predicts_own_figures(self):
        """Predict's docs and its SDK's tests, to the wei: the fee one fill pays and the most a bid can be held for."""
        W = L.WEI
        self.assertEqual(L.predict_fill_fee(200, 1, W // 2, 100 * W), W // 2, "0.50 × 100 at 200 bps: 0.50 USDT")
        self.assertEqual(L.predict_fill_fee(200, 1, 9 * W // 10, 100 * W), 18 * W // 100, "0.90: 0.18")
        self.assertEqual(L.predict_fill_fee(0, 1, W // 2, 100 * W), 0)
        self.assertEqual(L.predict_fill_fee(200, 2, W // 2, 100 * W), W // 8, "exponent 2: 0.02 × 0.25² × 100 = 0.125")
        self.assertEqual(L.predict_max_fee(60 * W, 100 * W, 200, 300, 1, 2, "IOC"), mf_ioc := L.predict_max_fee(60 * W, 100 * W, 200, 0, 1, 2, "IOC"),
                         "an IOC bid only takes: the taker rate, whatever the maker rate")
        self.assertGreater(L.predict_max_fee(60 * W, 100 * W, 200, 300, 1, 2, "GTD"), mf_ioc, "a GTD bid that can rest: the higher rate")
        mf = L.predict_max_fee
        self.assertEqual(mf(50 * W, 100 * W, 200, 0, 1, 2, "GTD"), 990100000000000001, "the docs' fee-estimate maxFee")
        self.assertEqual(mf(50 * W, 100 * W, 200, 0, 1, 3, "GTD"), 999010000000000001, "three decimals")
        self.assertEqual(mf(60 * W, 100 * W, 200, 0, 1, 2, "IOC"), 1188120000000000001, "the SDK's IOC example")
        self.assertEqual(mf(60 * W, 100 * W, 200, 0, 1, 2, "FOK"), mf(60 * W, 100 * W, 200, 0, 1, 2, "GTD"), "a GTD bid that can take = FOK")
        self.assertEqual(mf(60 * W, 100 * W, 200, 0, 1, 2, "GTD", True), 0, "post-only, makers pay nothing")
        self.assertEqual(mf(60 * W, 100 * W, 200, 30, 1, 2, "GTD", True), L.predict_fill_fee(30, 1, 6 * W // 10, 100 * W),
                         "post-only: its own price at the maker rate (0.072, nothing to round)")
        self.assertEqual(mf(W, 3 * W, 200, 30, 1, 2, "GTD", True), L.predict_fill_fee(30, 1, W // 3, 3 * W) + 2,
                         "...rounded up where the SDK rounds up (a third: its price, its base and the fee each up)")
        self.assertEqual(mf(100 * W, 300 * W, 0, 200, 1, 2, "GTD", True), 1333333333333333340,
                         "a third at a 200 bps maker rate: p(1 − p) rounded up (down it would be …334)")
        self.assertAlmostEqual(mf(60 * W, 100 * W, 200, 0, 2, 2, "IOC") / W, 0.17777777777777778, 15)
        self.assertEqual(mf(20 * W, 100 * W, 200, 0, 2, 2, "IOC"), 512 * 10 ** 14, "exponent 2, a 20¢ bid: 0.0512")
        self.assertEqual(mf(W, 2 * W, 200, 0, 1, 2, "GTD"), 19802000000000001)
        self.assertEqual(L.predict_fee_terms({"feeRateBps": 200, "makerFeeBps": 0, "feeExponent": 2, "decimalPrecision": 3}), (200, 0, 2, 3))
        self.assertEqual(L.predict_fee_terms({}, 150), (150, 0, 1, 2), "unstated: the default taker rate, no maker rate, exponent 1, two decimals")
        for bad in ({"feeExponent": 0}, {"feeExponent": 11}, {"decimalPrecision": 4}, {"feeRateBps": "x"}, {"makerFeeBps": 10_001}):
            with self.assertRaises(ValueError):
                L.predict_fee_terms(bad)

    async def test_an_orders_fills_in_its_matches(self):
        """predict_fills sums the legs of the order's own hash — taker or maker — and nothing else; a leg it cannot read raises.
        predict_matches asks /v2/orders/matches for 1–25 hashes on the API's root, 150 a page."""
        W = L.WEI
        mine, other = "0x" + "aa" * 32, "0x" + "bb" * 32
        leg = lambda h, q, px, f: {"hash": h, "amount": str(q * W), "price": str(px), "fee": str(f)}
        matches = [{"taker": leg(mine.upper().replace("0X", "0x"), 20, 49 * 10 ** 16, 5), "makers": [leg(other, 20, 49 * 10 ** 16, 0)]},
                   {"taker": leg(other, 7, 50 * 10 ** 16, 9), "makers": [leg(mine, 10, 51 * 10 ** 16, 0)]}]
        self.assertEqual(L.predict_fills(matches, mine), (30 * W, 20 * 49 * 10 ** 16 + 10 * 51 * 10 ** 16, 5))
        self.assertEqual(L.predict_fills(matches, "0x" + "cc" * 32), (0, 0, 0))
        with self.assertRaises(m.RemoteError):
            L.predict_fills([{"taker": {"hash": mine, "amount": "x", "price": "1"}}], mine)
        with self.assertRaises(m.RemoteError):
            L.predict_fills([{"taker": {"hash": mine, "amount": "1", "price": str(2 * W)}}], mine)
        api = Client({"success": True, "cursor": None, "data": matches})
        self.assertEqual(await api.predict_matches([mine.upper().replace("0X", "0x"), other]), matches)
        method, path, url = api.sent[0]
        self.assertEqual(method, "GET")
        self.assertTrue(url.startswith("https://api.predict.fun/v2/orders/matches?"), url)
        self.assertIn(f"orderHashes={mine}%2C{other}", path)
        self.assertIn("first=150", path)
        with self.assertRaises(ValueError):
            await api.predict_matches([])
        with self.assertRaises(ValueError):
            await api.predict_matches([mine] * 26)
        with self.assertRaises(m.RemoteError):
            await Client({"success": False, "error": "bad_request", "message": "no"}).predict_matches([mine])

    def test_the_ioc_body(self):
        order = {"salt": "1", "maker": "0x" + "1" * 40, "positionId": "7", "makerAmount": "1", "takerAmount": "2", "side": 0,
                 "expiration": 1800000000, "builder": L.ZERO_HASH}
        body = L.predict_taker_ioc(order, "0xsig", "0xABC", 58 * 10 ** 16)
        self.assertEqual(body, {"order": {**{k: v for k, v in order.items() if k != "builder"}, "builder": None, "signature": "0xsig", "hash": "0xabc"},
                                "price": str(58 * 10 ** 16), "timeInForce": "IOC", "selfTradePrevention": "CANCEL_TAKER"})
        self.assertEqual(L.predict_post_only(order, "0xsig", "0xABC", 1)["order"], body["order"], "the same signed order as the post-only body's")


class IocApi(TV2.V2Api):
    """test_predict_v2's Predict, an IOC bid closed by its book: CANCELLED (NO_MARKET_MATCH) at once — or after ``open_reads`` reads
    that still find it open (Predict's speed bump)."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.open_reads = 0

    async def create_predict_order(self, body):
        out = await super().create_predict_order(body)
        if body.get("timeInForce") == "IOC" and not self.open_reads:
            self.v2[body["order"]["hash"]].update(status="CANCELLED", statusReason="NO_MARKET_MATCH")
        return out

    async def predict_order(self, hash_):
        row = await super().predict_order(hash_)
        if self.open_reads and row and row["status"] == "OPEN":
            self.open_reads -= 1
            if not self.open_reads:
                self.v2[hash_.lower()].update(status="CANCELLED", statusReason="NO_MARKET_MATCH")
        return row


class PtestIoc(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clear()

    def tearDown(self):
        clear()

    async def bot(self, api):
        bot = TV2.T["make_bot"]()
        await bot.live_prepare()
        bot.live.api = api
        bot.PTEST_IOC_SETTLE_S = 0.0
        bot.live_notify = lambda text, key="", **kw: True
        return bot

    async def test_the_ioc_test_matches_nothing_and_removes_nothing(self):
        """/live ptest ioc: the rule taker's IOC body (no post-only, CANCEL_TAKER) under the best bid — Predict closes it unfilled
        (NO_MARKET_MATCH): nothing to remove, the verdict ok. Read again a moment on when its first read still finds it open."""
        api = IocApi()
        bot = await self.bot(api)
        text = await bot.live_action("ptest", ["ioc", f"https://predict.fun/market/{TV2.SLUG}"], bot.market.now_ms())
        self.assertIn("🧪 新协议吃单测试（IOC", text)
        self.assertIn("1/4 下单成功：订单 #56787576552609415", text)
        self.assertIn("2/4 按哈希读回：status CANCELLED（NO_MARKET_MATCH）", text)
        self.assertIn("3/4 不用撤：IOC 单没成交的部分 Predict 已经当场作废", text)
        self.assertIn("4/4 最终状态：CANCELLED（NO_MARKET_MATCH），成交 0/50 份", text)
        self.assertFalse(bot.live_test_failed)
        self.assertNotIn("remove", [c[0] for c in api.v2_calls])
        body = next(b for kind, b in api.v2_calls if kind == "create")
        self.assertEqual(set(body), {"order", "price", "timeInForce", "selfTradePrevention"})
        self.assertEqual((body["price"], body["timeInForce"], body["selfTradePrevention"]), (str(L.to_wei("0.02")), "IOC", "CANCEL_TAKER"))
        hold = L.predict_max_fee(L.WEI, 50 * L.WEI, 200, 0, 1, 2, "IOC")
        self.assertIn(f"手续费最多预留 ${hold / L.WEI:,.4f}", text)
        self.assertEqual(bot.store.get(bot.LIVE_TEST_OPEN), {})
        api.v2_calls.clear()
        api.open_reads = 1
        text = await bot.live_action("ptest", ["ioc", TV2.SLUG], bot.market.now_ms())
        self.assertEqual([c[0] for c in api.v2_calls if c[0] in ("read", "remove")], ["read", "read", "read"], "read again, then the final read")
        self.assertIn("3/4 不用撤", text)
        # an allowance for the dollar alone: short for the IOC bid (its fee held on top), enough for the post-only one (none held)
        bot.live.chain.allow = L.WEI
        text = await bot.live_action("ptest", ["ioc", TV2.SLUG], bot.market.now_ms())
        self.assertIn("不够这张测试单（$1.00，另加最多 $0.0198 手续费）", text)
        text = await bot.live_action("ptest", [TV2.SLUG], bot.market.now_ms())
        self.assertIn("4/4 最终状态：CANCELLED", text)
        self.assertIn("ptest ioc <新协议市场链接>", bot.live_text(bot.market.now_ms()))


if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(case) for case in (PredictRules, Fees, PtestIoc))
    result = unittest.TextTestRunner().run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("PREDICT_RULES_OK")
