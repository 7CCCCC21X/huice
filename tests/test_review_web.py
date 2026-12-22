"""1.155.41 — a review of the newest code at the size the bot runs at (16,000 records kept), the two web builds on the event loop:

- control.json: LiveBot.live_status counted the records with a real order in nine walks (the list of them, two filters, five
  sums, the unknown ones) and sorted every finished one to show thirty — live_tally does it in one, the newest few by
  heapq.nlargest: the same block to the last field;
- data.json with a real account behind the trader: Bot.odds_payload(private=True) no longer works out the taker gaps, the
  maker lines and the nearest markets that page_payload then drops — the body the page gets is the same to the byte.

Offline. Run: python tests/test_review_web.py
"""
import asyncio
import datetime as dt
import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402

D = m.D
TOKEN = "t" * 20
BJ = lambda h, mi=0: int(dt.datetime(2026, 10, 5, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(10)
SINCE = BJ(0)


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


class Walked(dict):
    """A record map that counts its walks."""
    walks = 0

    def items(self):
        self.walks += 1
        return super().items()


def record(n: int, state: str | None, status: str = "cancelled", opened: int = NOW - 3_600_000, **more) -> tuple[str, dict]:
    """A kept record, with a real order in ``state`` (None: a paper record)."""
    t = {"v": 2, "market": f"mk{n}", "slug": f"mk{n}", "market_id": str(n), "item": f"卡 {n}", "kind": "close", "key": "X", "side": "up",
         "label": "挂涨", "maker": True, "fair": 0.5, "opened": opened, "settle": {}, "order": 10.0, "fills": [], "revisions": [],
         "price": 0.4, "shares": 0.0, "status": status, "edge": 0.1}
    live = more.pop("live", {})
    t.update(more)
    if state is not None:
        t["live"] = {"state": state, "order_id": f"ORDER{n}", "events": [], **live}
    return f"mk{n}|up|挂", t


def book_of_every_state() -> dict:
    """Records in every state a real order can be in — and the paper ones between them, which count for nothing here."""
    day = 86_400_000
    rows = [
        record(1, "pending", "resting"), record(2, "placing", "resting"), record(3, "open", "resting"), record(4, "open", "resting", NOW - 2 * day),
        record(5, "cancelling", "resting", withdrawn={"at": NOW - 66_000, "why": "公平价变了"}),
        record(6, "cancelling", "resting", withdrawn={"at": NOW - 9_000, "why": "到点"}),
        record(7, "cancelling", "resting"),  # (no time kept of its withdrawal: 0 s old)
        record(8, "unknown", "resting", live={"unknown_why": "撤单请求未获确认", "unknown_since": NOW - 30_000}),
        record(9, None, "resting"),   # a paper order
        record(10, "unknown", "filled", live={"unknown_why": "读不到", "unknown_since": NOW - 5_000}, shares=4.0),
        record(11, "done", "filled", shares=10.0, live={"final": "filled"}),
        record(12, "done", "cancelled", live={"final": "failed", "error": "Predict 拒绝"}),               # failed today
        record(13, "done", "cancelled", NOW - 2 * day, live={"final": "failed", "error": "Predict 拒绝"}),  # failed the day before
        record(14, "done", "settled", NOW - 3 * day, shares=10.0, payout=10.0, pnl=6.0, settled=NOW - 2 * day, live={"final": "filled"}),
        record(15, None, "settled", shares=10.0, payout=0.0, pnl=-4.0, settled=NOW - day),  # a paper record
        record(16, "done", "expired", SINCE, live={"final": "cancelled"}),       # opened at the day's first millisecond: today's
        record(17, "done", "expired", SINCE - 1, live={"final": "failed"}),      # ...a millisecond before it: not today's
        record(18, "done", "resting", live={"final": "cancelled"}),              # its order ended, the record not yet closed: counted as resting, as ever
    ]
    return dict(rows)


def live_bot(trades: dict | None = None) -> L.LiveBot:
    env = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "LIVE": "pause",
           "PREDICT_PRIVATE_KEY": "0x" + "a" * 64, "PREDICT_API_KEY": "k", "WEB_CONTROL_KEY": "control-key-123456"}
    bot = L.LiveBot(m.Config.from_env(env), m.Store(":memory:"), FM(NOW), None)
    if trades:
        bot.sim_save(list(trades.items()))
    return bot


class audit_off:
    def __enter__(self):
        self.was, m.TRADE_AUDIT = m.TRADE_AUDIT, False

    def __exit__(self, *exc):
        m.TRADE_AUDIT = self.was


class ControlPage(unittest.TestCase):
    def test_the_figures_of_the_real_orders_come_from_one_walk(self):
        bot, trades = live_bot(), Walked(book_of_every_state())
        with audit_off():
            tally = bot.live_tally(trades, NOW, SINCE)
        self.assertEqual(trades.walks, 1, "one walk of the records (nine before)")
        ids = lambda rows: [int(tid.split("|")[0][2:]) for tid, _ in rows]
        self.assertEqual(ids(tally["active"]), [1, 2, 3, 4, 5, 6, 7, 8, 10], "in flight, resting or possibly so — in the records' order")
        self.assertEqual(ids(tally["finished"]), [11, 12, 13, 14, 16, 17, 18])
        self.assertEqual(ids(tally["unknown"]), [8, 10])
        self.assertEqual({k: v for k, v in tally.items() if not isinstance(v, list)},
                         {"resting": 9, "unconfirmed": 7, "oldest_cancel_s": 66, "placed_today": 12, "failed_today": 1})
        self.assertEqual(tally, bot.live_tally_plain(trades, NOW, SINCE), "the figures of the nine walks")
        self.assertEqual(bot.live_tally(Walked(), NOW, SINCE)["oldest_cancel_s"], None, "no cancel unanswered: none, not 0")
        with audit_off():
            only_paper = bot.live_tally(Walked([record(9, None, "resting"), record(15, None, "settled")]), NOW, SINCE)
        self.assertEqual(only_paper, {"active": [], "finished": [], "unknown": [], "resting": 0, "unconfirmed": 0,
                                      "oldest_cancel_s": None, "placed_today": 0, "failed_today": 0})

    def test_the_page_block_is_what_it_was(self):
        """live_status on a store with every state, and with more finished records than the page lists (some opened at the same
        millisecond: their order is the records'): each field the walks gave, the rows shown those the full sort chose."""
        trades = book_of_every_state()
        for n in range(20, 75):  # 55 more finished ones, three to a millisecond
            tid, t = record(n, "done", "cancelled", NOW - 7_200_000 + (n // 3) * 1000, live={"final": "cancelled"})
            trades[tid] = t
        bot = live_bot(trades)
        kept = bot.sim_trades()
        block = bot.live_status(NOW)
        self.assertEqual(m.TRADE_AUDIT_FAILS, [], "(the tests' cross-check of the one walk against the nine found nothing)")
        plain = bot.live_tally_plain(kept, NOW, SINCE)
        active, finished = plain["active"], plain["finished"]
        self.assertEqual((len(active), len(finished)), (9, 62))
        opened = lambda kv: kv[1].get("opened", 0)
        shown = sorted(active, key=opened, reverse=True) + sorted(finished, key=opened, reverse=True)[:max(10, 30 - len(active))]
        self.assertEqual([r["id"] for r in block["orders"]], [tid for tid, _ in shown])
        self.assertEqual(len(block["orders"]), 30)
        self.assertEqual((block["resting"], block["unconfirmed"], block["oldest_cancel_s"], block["placed_today"], block["failed_today"]),
                         (9, 7, 66, 12 + 55, 1))
        unknown = {"mk8|up|挂": ("撤单请求未获确认", 30), "mk10|up|挂": ("读不到", 5)}
        self.assertEqual([(u["id"], u["why"], u["age_s"]) for u in block["unknown"]],
                         [(tid, *unknown[tid]) for tid in kept if tid in unknown], "the unknown ones, in the kept records' own order")
        self.assertEqual(len(block["unknown"]), 2)
        # fewer finished than the page lists: all of them, newest first
        few = live_bot(book_of_every_state())
        self.assertEqual([r["id"] for r in few.live_status(NOW)["orders"]][9:],
                         [tid for tid, _ in sorted(few.live_tally_plain(few.sim_trades(), NOW, SINCE)["finished"], key=opened, reverse=True)])
        self.assertEqual(m.TRADE_AUDIT_FAILS, [])

    def test_the_one_walk_is_held_against_the_nine_in_the_tests(self):
        self.assertTrue(m.TRADE_AUDIT, "the tests run with the cross-checks on (tests/offline.py)")
        bot, trades = live_bot(), Walked(book_of_every_state())
        bot.live_tally(trades, NOW, SINCE)
        self.assertEqual((m.TRADE_AUDIT_FAILS, trades.walks), ([], 2), "the walk, and the reference's own")
        real = L.LiveBot.live_tally_plain
        L.LiveBot.live_tally_plain = staticmethod(lambda trades, now_ms, since: {**real(trades, now_ms, since), "resting": 99})
        try:
            bot.live_tally(trades, NOW, SINCE)
            self.assertEqual(len(m.TRADE_AUDIT_FAILS), 1)
            self.assertTrue(m.TRADE_AUDIT_FAILS[0].startswith("live_tally") and "resting" in m.TRADE_AUDIT_FAILS[0], m.TRADE_AUDIT_FAILS)
        finally:
            L.LiveBot.live_tally_plain = staticmethod(real)
            del m.TRADE_AUDIT_FAILS[:]
        bot.live_tally(trades, NOW, SINCE)
        self.assertEqual(m.TRADE_AUDIT_FAILS, [])


SLUG = "sk-hynix-inc-up-or-down-on-october-5-2026"
SETTLE = {"key": "SKHYNIXUSDT", "target": "2026-10-05", "line": 1398000.0, "close_ms": BJ(16, 10)}
STUB = {"state": "off", "text": "", "private": True}


def page_bot(live_key: bool = False, orders: str = "", market_id: str | int | None = "201") -> m.Bot:
    """A bot whose trader prices the SK 海力士 card's book (tests/test_audit_control.py's CTRL-DATAJSON-LEAK fixture): with
    ``orders`` it rests 挂跌 and 挂涨 and holds 300 跌 shares a taker bought ("real": as real orders)."""
    env = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "SKHYNIXUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SIM_WAYS": "both",
           "SIM_MARKETS": "all", "SIM_MAKER_POINTS": "off", "SIM_MAKER_FLOOR_SHARES": "0", "SIM_MAKER_FOLLOW_SETTLE_SECONDS": "0",
           "SIM_TAKER_MAX_SHARES": "300", "WEB_CONTROL_KEY": "control-key-123456", **({"PREDICT_PRIVATE_KEY": "0x" + "a" * 64} if live_key else {})}
    bot = m.Bot(m.Config.from_env(env), m.Store(":memory:"), FM(NOW), None)
    book = m.PredictBook("SKHYNIXUSDT", SLUG, market_id, "t", tuple((D(p), D(q)) for p, q in (("0.10", "212"), ("0.05", "312.1"), ("0.01", "1000"))),
                         tuple((D(p), D(q)) for p, q in (("0.35", "127.1"), ("0.43", "175"))), NOW, None)
    card = m.SimMarket(SLUG, "SK 海力士", "close", "SKHYNIXUSDT", 0.177, book, 0.04, "", ("涨", "跌"), SETTLE, {}, in_session=True)
    bot.sim_markets = lambda now_ms, only=None: [card]
    pk = bot.predict_key("SK 海力士｜SKHYNIXUSDT")
    bot.predict.slugs[pk], bot.predict.books[pk] = SLUG, book
    if orders:
        real, changed = orders == "real", []
        bot.sim_quote(card, m.TradeMap({}), NOW, changed)
        for n, (_, t) in enumerate(sorted(changed, key=lambda kv: kv[0])):
            if real:
                t["live"] = {"state": ("open", "pending")[n], "order_id": f"LIVEORDER{n + 1}", "hash": "0xabc"}
        driver = m.market_driver("close", "SKHYNIXUSDT", SETTLE, "SK 海力士")
        held = (f"{SLUG}|down|吃", {
            "v": 2, "market": SLUG, "slug": SLUG, "market_id": "201", "item": "SK 海力士", "kind": "close", "key": "SKHYNIXUSDT", "side": "down",
            "label": "吃跌", "maker": False, "fills": [], "revisions": [], "settle": SETTLE, "driver": driver[0], "driver_name": driver[1],
            "opened": NOW - 3_600_000, "status": "filled", "shares": 300.0, "order": 300.0, "price": 0.62, "edge": 0.12, "fair": 0.82,
            **({"live": {"state": "done", "order_id": "LIVEORDER3", "final": "filled"}} if real else {})})
        bot.sim_save([*changed, held])
    return bot


def body(bot: m.Bot, private_build: bool, private: bool = True) -> str:
    """data.json's body: the payload built for the page (``private_build``) or whole, then as the route trims it."""
    return json.dumps(m.finite_json(m.page_payload(bot.odds_payload(private=True) if private_build else bot.odds_payload(), private)),
                      ensure_ascii=False, sort_keys=False)


class counted:
    """The trader's own lines' builders, counted for a stretch."""

    def __init__(self, bot):
        self.bot, self.n = bot, {"gap": 0, "why": 0, "near": 0}

    def __enter__(self):
        bot, n = self.bot, self.n
        gap, why, near = bot.sim_taker_gap, bot.sim_why, m.Bot.sim_near

        def sim_taker_gap(*a, **k):
            n["gap"] += 1
            return gap(*a, **k)

        def sim_why(*a, **k):
            n["why"] += 1
            return why(*a, **k)

        def sim_near(gaps, limit=5):
            n["near"] += 1
            return near(gaps, limit)
        bot.sim_taker_gap, bot.sim_why, bot.sim_near = sim_taker_gap, sim_why, sim_near
        return n

    def __exit__(self, *exc):
        for name in ("sim_taker_gap", "sim_why", "sim_near"):
            self.bot.__dict__.pop(name, None)


class ProbabilityPage(unittest.IsolatedAsyncioTestCase):
    def card(self, text: str) -> dict:
        return next(i for i in json.loads(text)["items"] if i.get("symbol") == "SKHYNIXUSDT")["predict"]

    def test_the_private_page_is_the_same_to_the_byte(self):
        for name, bot in (("no record", page_bot(live_key=True)), ("real orders resting and a position", page_bot(live_key=True, orders="real")),
                          ("real orders kept, the key removed", page_bot(orders="real")), ("paper orders, a key configured", page_bot(live_key=True, orders="paper")),
                          ("a market id that came as a number", page_bot(live_key=True, orders="real", market_id=201))):
            with counted(bot) as whole:
                was = body(bot, private_build=False)
            with counted(bot) as light:
                now = body(bot, private_build=True)
            self.assertEqual(now, was, name)
            self.assertEqual(self.card(now)["taker"], STUB, name)
            self.assertNotIn("maker", self.card(now), name)
            self.assertEqual(next(i for i in json.loads(now)["items"] if i.get("kind") == "sim")["near"], [], name)
            self.assertEqual(light, {"gap": 0, "why": 0, "near": 0}, f"{name}: none of the trader's lines worked out for the page that drops them")
            self.assertEqual((whole["gap"], whole["near"]), (1, 1), f"{name}: (the whole build works them out, as ever)")
            self.assertGreaterEqual(whole["why"], 1, name)

    def test_a_book_the_trader_does_not_price_gets_no_stub_either_way(self):
        for market_id in (None, ""):
            bot = page_bot(live_key=True, orders="real", market_id=market_id)
            self.assertEqual(body(bot, True), body(bot, False))
        bot = page_bot(live_key=True, orders="real")
        bot.sim_markets = lambda now_ms, only=None: []  # the trader prices nothing: the card's book stands without a 距吃单 block
        now = body(bot, True)
        self.assertEqual(now, body(bot, False))
        self.assertNotIn("taker", self.card(now))

    def test_the_whole_payload_and_the_public_page_are_as_they_were(self):
        """odds_payload() by itself (the tests, and whoever reads the trader's lines) builds every line as before; a paper
        bot's page — not private — keeps them."""
        bot = page_bot(orders="paper")
        whole = bot.odds_payload()
        card = next(i for i in whole["items"] if i.get("symbol") == "SKHYNIXUSDT")["predict"]
        self.assertEqual(card["maker"], {"text": "挂涨 挂单中 5.0¢；挂跌 挂单中 65.0¢", "state": "resting"})
        self.assertEqual(card["taker"]["state"], "near")
        self.assertTrue(next(i for i in whole["items"] if i.get("kind") == "sim")["near"])
        public = json.loads(body(bot, private_build=False, private=False))
        shown = next(i for i in public["items"] if i.get("symbol") == "SKHYNIXUSDT")["predict"]
        self.assertEqual((shown["maker"], shown["taker"]["state"]), (card["maker"], "near"))
        self.assertEqual(m.PRIVATE_TAKER, STUB)
        m.page_payload({"items": [{"predict": {"taker": {"state": "ready"}}}]}, True)["items"][0]["predict"]["taker"]["text"] = "x"
        self.assertEqual(m.PRIVATE_TAKER, STUB, "each block its own stub: the constant is never handed out")
        private = bot.odds_payload(private=True)
        next(i for i in private["items"] if i.get("symbol") == "SKHYNIXUSDT")["predict"]["taker"]["text"] = "x"
        self.assertEqual(m.PRIVATE_TAKER, STUB)

    def test_a_pricing_pass_that_fails_leaves_the_cards_standing(self):
        bot = page_bot(live_key=True, orders="real")

        def broken(now_ms, only=None):
            raise RuntimeError("no prices")
        bot.sim_markets = broken
        now = body(bot, True)
        self.assertEqual(now, body(bot, False), "as the whole build: the card without a 距吃单 block, the page still served")
        self.assertNotIn("taker", self.card(now))

    async def test_the_route_builds_for_the_page_it_serves(self):
        async def fetch(bot, no_argument=False):
            asked, real = [], bot.odds_payload

            def odds_payload(private=False):
                asked.append(private)
                return real(private=private)

            def as_ever():  # (a stand-in that takes no argument, as five suites' pages have)
                asked.append("no argument")
                return real()
            bot.odds_payload = as_ever if no_argument else odds_payload
            web = m.WebServer(bot, 0, TOKEN)
            web.CACHE_SECONDS = {}
            port = await web.start()
            try:
                r, w = await asyncio.open_connection("127.0.0.1", port)
                w.write(f"GET /p/{TOKEN}/data.json HTTP/1.1\r\nHost: x\r\n\r\n".encode())
                await w.drain()
                data = await r.read()
                w.close()
            finally:
                await web.stop()
            head, _, text = data.partition(b"\r\n\r\n")
            return int(head.split(b" ")[1]), text.decode(), asked
        st, text, asked = await fetch(page_bot(live_key=True, orders="real"))
        self.assertEqual((st, asked), (200, [True]), "a real account behind the trader: the page's own build")
        self.assertEqual(self.card(text)["taker"], STUB)
        st, text, asked = await fetch(page_bot(orders="paper"))
        self.assertEqual((st, asked), (200, [False]), "a paper bot: the whole build, its lines shown")
        self.assertEqual(self.card(text)["taker"]["state"], "near")
        st, text, asked = await fetch(page_bot(orders="paper"), no_argument=True)
        self.assertEqual((st, asked), (200, ["no argument"]), "...asked for exactly as before: with no argument at all")
        self.assertEqual(self.card(text)["taker"]["state"], "near")
        st, text, asked = await fetch(page_bot(orders="real"))
        self.assertEqual((st, asked), (200, [True]), "real orders in the records, the key removed: private as well")


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=0).result
    if not result.wasSuccessful():
        sys.exit(1)
    print("REVIEW_WEB_OK")
