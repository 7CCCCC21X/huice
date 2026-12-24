"""1.155.49 (audit P2-014, 015, 016, 019, 020, 023): six places where a card was priced on a figure that was not the newest, or not the
market's — each case worked twice: by the rule as it was, and as it is.

- P2-019 恒指 in session: the futures page's own index, some eight seconds old but "just seen", no longer takes the place of Sina's, a
  second or two behind the market — a session replayed, the price in hand measured against the market's at every second.
- P2-020 KOSPI after hours: a Hyperliquid quote neither read nor pushed for three minutes (ten, until now) holds the card and withdraws
  what rests on it; one contract that has stopped while the others went on is no part of the median.
- P2-014 上证: every order of our own the book shows is taken out of the market's price — a taker's unfilled rest, an order whose cancel
  is on its way, the one just cancelled beside the new one — not just one resting order a side.
- P2-016: a push that arrives five seconds or more after the server's stamp on it does not take the place of a book read since.
- P2-015: the bot's own key limited while a read waited for a borrowed one is no refusal of the borrowed one's.
- P2-023: a stock card quoted without an exchange quote to see a halt by is said so on /preopen; the templates list 智谱's.

Run: python tests/test_quotes_exact.py
"""
import asyncio
import dataclasses
import datetime as dt
import logging
import random
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen as P
import test_keys as K
import test_preopen as TP


def helpers(name: str, run: str) -> types.SimpleNamespace:
    """What the suite ``name`` defines, without its run: its text up to its own first call, ``run``."""
    source, found, _ = (ROOT / "tests" / f"{name}.py").read_text(encoding="utf-8").partition(f"\n{run}\n")
    assert found, (name, run)
    space: dict = {"__file__": str(ROOT / "tests" / f"{name}.py"), "__name__": name}
    exec(compile(source, name, "exec"), space)
    return types.SimpleNamespace(**space)


D = m.D
J = helpers("test_quote_jump", "main_()")            # the sources' records, World (what each says and when), bots
KP = helpers("test_kospi_parts", "asyncio.run(run())")  # a night after KOSPI's close
S4 = helpers("test_audit_sim4", "asyncio.run(run())")   # 上证's card, orders of our own on its book
ST = helpers("test_stream", "asyncio.run(run())")       # the orderbook feed with books, a stand-in connection
logging.disable(logging.CRITICAL)


# --- P2-019 -----------------------------------------------------------------------------------------------------------------------------
class HangSengTests(unittest.IsolatedAsyncioTestCase):
    """The card in session stands on the cash index: Sina's (its own time on every figure), and the futures page's own (none)."""

    def setUp(self):
        self.clock, kept = J.Clock(), (m.time, m.http_get, m.SOURCE_HEALTH)
        m.time = self.clock
        self.addCleanup(lambda: [setattr(m, name, value) for name, value in zip(("time", "http_get", "SOURCE_HEALTH"), kept)])
        self.bot = J.make(QUOTE_JUMP_PERCENT="off")
        self.world, self.feed = J.World(self.bot, self.clock), self.bot.hsi

    async def page(self, last, spot):
        self.world.say(页=(last, spot))
        await self.feed.refresh(self.world.now, force=True)
        return self.feed.quote.spot, self.feed.quote.spot_source

    async def sina(self, price, behind_s=1.0):
        self.world.say(恒指新浪=(price, self.world.now - int(behind_s * 1000)))
        await self.feed.refresh_spot(self.world.now)
        return self.feed.quote.spot, self.feed.quote.spot_source

    async def test_the_pages_index_does_not_take_the_place_of_a_newer_one(self):
        self.assertEqual(await self.page("24,500", "24,480.00"), (D("24480.00"), "etnet"))
        self.world.on(1)
        self.assertEqual(await self.sina("24510.00"), (D("24510.00"), "新浪"), "nine seconds newer than what the page showed a second ago")
        self.world.on(1)
        # the page moves: what it shows now is of eight seconds ago — Sina's, two seconds old, stands
        self.assertEqual(await self.page("24,520", "24,490.00"), (D("24510.00"), "新浪"))
        self.assertEqual(self.feed.quote.last, D("24520"), "the future on the page is taken as ever")
        with mock.patch.object(m.IndexFutures, "PAGE_BEHIND_MS", 0):  # as it was: "just seen" was the newer
            self.world.on(1)
            self.assertEqual(await self.page("24,520", "24,491.00"), (D("24491.00"), "etnet"), "the price stepped back by those seconds")
            self.assertEqual(await self.sina("24511.00"), (D("24491.00"), "etnet"), "...and Sina's next read did not count")
        self.assertEqual(await self.sina("24511.00"), (D("24511.00"), "新浪"))
        # Sina silent: once its last figure is as old as the page runs behind, the page's own takes over
        self.world.say(恒指新浪=None, 恒指腾讯=None)
        self.world.on(6)
        self.assertEqual(await self.page("24,530", "24,500.00"), (D("24511.00"), "新浪"), "seven seconds old: still the newer")
        self.world.on(1)
        self.assertEqual(await self.page("24,530", "24,501.00"), (D("24501.00"), "etnet"), "eight")

    def test_when_the_market_showed_a_figure(self):
        feed, now = self.feed, self.world.now
        base = m.FuturesQuote("恒指期货(09/2026)日市", D("24500"), D("24691"), None, None, None, now, "etnet", D("24480"), "etnet", D("24761.13"), spot_ms=now)
        self.assertEqual(feed.spot_market_ms(base), now - 8_000)
        self.assertEqual(feed.spot_market_ms(dataclasses.replace(base, spot_source="新浪")), now, "a timed source's own stamp")
        self.assertEqual(feed.spot_market_ms(dataclasses.replace(base, spot=None)), 0)
        self.assertEqual(base.spot_time, now, "where its age is judged (spot_problem), the time it was first seen, as before")

    async def test_a_session_replayed(self):
        """Ten minutes of 10:30–10:40, the market moving every second: Sina read each second (what the market showed 1.1 s before, stamped so),
        the page every two (what it showed 3 to 11 s before, as measured on 12-24). How far the price in hand is from the market's."""
        async def replay():
            bot = J.make(QUOTE_JUMP_PERCENT="off")
            clock = m.time = J.Clock()
            world, feed, rnd = J.World(bot, clock), bot.hsi, random.Random(19)
            price, path = 24_500.0, []
            for _ in range(700):
                price += rnd.gauss(0, 2.0)
                path.append(price)
            at = lambda t: f"{path[max(int(t), 0)]:.2f}"
            errors, pages = [], 0
            for t in range(60, 660):
                if t % 2 == 0:
                    behind = min(max(rnd.gauss(5.2, 1.8), 3.0), 11.0)
                    world.say(页=("24,500", f"{path[int(t - behind)]:,.2f}"))
                    await feed.refresh(world.now, force=True)
                world.say(恒指新浪=(at(t - 1.1), world.now - 1_100))
                await feed.refresh_spot(world.now)
                errors.append(abs(float(feed.quote.spot) - path[t]))
                pages += feed.quote.spot_source == "etnet"
                world.on(1)
            return sum(errors) / len(errors), sorted(errors)[int(len(errors) * 0.99)], pages / len(errors)
        is_ = await replay()
        with mock.patch.object(m.IndexFutures, "PAGE_BEHIND_MS", 0):
            was = await replay()
        self.assertEqual(is_[2], 0, "the page's never stood in for Sina's")
        self.assertGreater(was[2], 0.5, "it did for more than half the time (12-24, 11:00–11:59 as recorded: 51%)")
        self.assertLess(is_[0], 0.75 * was[0], (is_, was))
        self.assertLess(is_[1], was[1], (is_, was))


# --- P2-020 -----------------------------------------------------------------------------------------------------------------------------
class KospiTests(unittest.IsolatedAsyncioTestCase):
    WHY = "HL KR200 报价停在 {}，已超 3 分钟未更新"

    def test_three_minutes(self):
        now = KP.NOW
        for age, held in ((20, False), (180, False), (181, True), (599, True)):
            for env in ({}, {"KOSPI_PROXIES": "off"}):  # (all three read together, stopped together; KR200 alone)
                with self.subTest(age=age, **env):
                    bot = KP.night(**env)
                    KP.three(bot, "990", "148.5", "990")
                    for key, hl in list(bot.hl.quotes.items()):
                        bot.hl.quotes[key] = dataclasses.replace(hl, fetched_ms=now - age * 1000)
                    odds = bot.kospi_odds(now)
                    why = self.WHY.format(m.stamp(now - age * 1000, seconds=False)) if held else ""
                    self.assertIsInstance(odds, m.CloseOdds)
                    self.assertEqual((odds.warn, odds.stale), (why, why))
                    self.assertEqual(bool(odds.parts), not env, "the estimate stays on the card, the same figure")
                    with mock.patch.object(m.Bot, "HL_HOLD_MS", m.Bot.HL_STALE_MS):  # as it was
                        was = bot.kospi_odds(now)
                    self.assertEqual((was.warn, was.stale, was.fair_up), ("", "", odds.fair_up))
        bot = KP.night()  # over ten minutes: no price at all, as before
        KP.three(bot, "990", "148.5", "990")
        KP.quote(bot, "KR200", "990", age_s=601)
        self.assertIsInstance(bot.kospi_odds(now), str)

    def test_not_in_session(self):
        """The index's own feed prices the card then; how old KR200's quote is says nothing."""
        now = KP.kr(11, 27, 10, 30)
        bot = KP.night(now)
        bot.kospi.quote = m.IndexQuote("KOSPI", D("4980"), D("5000"), None, None, None, now - 3_000, "Naver", fetched_ms=now - 1_000)
        KP.quote(bot, "KR200", "990", age_s=500, now=now)
        odds = bot.kospi_odds(now)
        self.assertTrue(odds.direct)
        self.assertEqual((odds.warn, odds.stale), ("", ""))

    def test_one_contract_that_stopped(self):
        """KR200's own quote fresh, EWY's and SK Hynix's standing where they were at the close minutes ago: two of three, they were the median."""
        now, bot = KP.NOW, KP.night()
        KP.three(bot, "970", "150", "1000")
        for name in ("EWY", "SKHX"):
            KP.quote(bot, name, "150" if name == "EWY" else "1000", age_s=240)
        odds = bot.kospi_odds(now)
        self.assertEqual((odds.parts, round(float(odds.effective), 2)), ((), 4850.0))
        self.assertIn("EWY 报价停在", odds.proxy_note)
        self.assertIn("暂只按 KR200", odds.proxy_note)
        with mock.patch.object(m.Bot, "HL_HOLD_MS", m.Bot.HL_STALE_MS):
            was = bot.kospi_odds(now)
        self.assertEqual(round(float(was.effective), 2), 5000.0, "3% down, and the card said nothing had moved")

    async def test_what_rests_on_it(self):
        """An order resting on the card when Hyperliquid goes quiet: withdrawn after three minutes, nothing new sent; placed again with the next quote."""
        async def quiet_for(seconds, hold_ms=None):
            bot = KP.night(PREDICT="on", SIM_WAYS="maker", SIM_MAKER_SESSION="off", SIM_MAKER_POINTS="off")
            KP.three(bot, "990", "148.5", "990")

            def book(now):
                slug = m.predict_slug(bot.config.predict_slugs["KOSPI"], dt.date(2026, 11, 27))
                bot.market.now = now
                bot.predict.books["KOSPI"] = m.PredictBook("KOSPI", slug, "999", "KOSPI", ((D("0.08"), D("500")),),
                                                           tuple((D(p), D("500")) for p in ("0.30", "0.32", "0.40", "0.60")), now)
            with mock.patch.object(m.Bot, "HL_HOLD_MS", hold_ms or m.Bot.HL_HOLD_MS):
                book(KP.NOW)
                await (await bot.sim_decide(KP.NOW))
                self.assertTrue([t for t in bot.sim_trades().values() if t["status"] == "resting"])
                later = KP.NOW - 20_000 + seconds * 1000  # (the quotes in hand are twenty seconds old at NOW)
                book(later)
                await (await bot.sim_decide(later))
                rests = [t["status"] for t in bot.sim_trades().values()].count("resting")
                why = {t["withdrawn"]["why"] for t in bot.sim_trades().values() if t.get("withdrawn")}
                KP.three(bot, "990", "148.5", "990", now=later + 5_000)
                book(later + 5_000)
                await (await bot.sim_decide(later + 5_000))
                again = [t["status"] for t in bot.sim_trades().values()].count("resting")
            return rests > 0, why, again > 0
        self.assertEqual(await quiet_for(179), (True, set(), True))
        rests, why, again = await quiet_for(181)
        self.assertEqual((rests, len(why), again), (False, 1, True))
        self.assertIn("已超 3 分钟未更新", why.pop())
        self.assertEqual((await quiet_for(599, m.Bot.HL_STALE_MS))[:2], (True, set()), "as it was: ten minutes at the price of before")


# --- P2-014 -----------------------------------------------------------------------------------------------------------------------------
class OwnBidTests(unittest.TestCase):
    """上证's fair price is four fifths the market's: our own orders on the book are no part of that."""
    NOW = S4.BJ(11, 27, 10, 40)
    TID = f"{S4.SSE_SLUG}|up|"

    def bot(self, *trades, **env):
        bot = S4.make_bot(**env)
        bot.sim_save([(f"{self.TID}{name}", trade) for name, trade in trades])
        return bot

    def was(self, bot, mk):
        """sim_own_book as it was: each side's one order of sim_own_order's."""
        out = []
        for side in ("up", "down"):
            t = bot.sim_own_order(bot.sim_trades(), mk.market, side, mk.book)
            if t is not None and (shares := m.own_on_book(t, mk.book)) > 1e-9:
                out.append((side, float(t.get("price") or 0), shares))
        return out

    def view(self, mk, own):
        return round(m.market_view(mk.book, "up", own) * 100, 2)

    @staticmethod
    def taker(state="open", **extra):
        """A buy at up to 40¢ for 260: the asks up to there gave 60 at 39.5¢, the rest stands at 40¢ until it is withdrawn."""
        t = S4.own_order(0.395, state=state, **extra)
        return {**t, "maker": False, "status": "filled", "cap": 0.40, "order": 260.0, "shares": 60.0,
                "live": {**t["live"], "want": {"limit": 0.40, "price": 0.40}}}

    def test_what_a_taker_left(self):
        bot = self.bot(("吃", self.taker()))
        mk = S4.sse(0.60, [("0.40", "200"), ("0.35", "300")], [("0.45", "300")], self.NOW)
        self.assertEqual((bot.sim_blend(mk), self.was(bot, mk), bot.sim_own_book(mk)), (0.8, [], [("up", 0.40, 200.0)]))
        self.assertEqual((self.view(mk, []), self.view(mk, bot.sim_own_book(mk))), (42.5, 40.0))
        self.assertAlmostEqual(bot.sim_market_view(mk, "up"), 0.40)
        self.assertAlmostEqual(bot.sim_fair(mk, "up")[0], 0.60 + 0.8 * (0.40 - 0.60))  # 44¢; it was 46¢ on the strength of our own bid

    def test_an_order_whose_cancel_is_on_its_way(self):
        for state in ("open", "cancelling", "cancel"):
            with self.subTest(state=state):
                gone = S4.own_order(0.41, state=state, status="cancelled", withdrawn={"at": self.NOW - 1_000, "why": "x"})
                bot = self.bot(("挂", gone))
                mk = S4.sse(0.60, [("0.41", "100"), ("0.35", "300")], [("0.45", "300")], self.NOW)
                self.assertEqual((self.was(bot, mk), bot.sim_own_book(mk)), ([], [("up", 0.41, 100.0)]))
                self.assertEqual((self.view(mk, []), self.view(mk, bot.sim_own_book(mk))), (43.0, 40.0))

    def test_the_one_just_cancelled_beside_the_new_one(self):
        """The levels were taken before Predict's word on the cancel: they show the old one still — and the new one not yet, or already."""
        done = S4.own_order(0.41, state="done", status="cancelled")
        done["live"]["cancel_done_ms"] = self.NOW + 200
        new = S4.own_order(0.42, answered=self.NOW - 100)
        bot = self.bot(("挂#1", done), ("挂", new))
        mk = S4.sse(0.60, [("0.42", "100"), ("0.41", "100"), ("0.35", "300")], [("0.45", "300")], self.NOW)
        self.assertEqual((self.was(bot, mk), sorted(bot.sim_own_book(mk))), ([("up", 0.42, 100.0)], [("up", 0.41, 100.0), ("up", 0.42, 100.0)]))
        self.assertEqual((self.view(mk, self.was(bot, mk)), self.view(mk, bot.sim_own_book(mk))), (43.0, 40.0))
        # the levels taken since: neither is there any more, nor taken out of somebody else's bid at its price
        after = S4.sse(0.60, [("0.41", "100"), ("0.35", "300")], [("0.45", "300")], self.NOW + 300)
        self.assertEqual([row for row in bot.sim_own_book(after) if row[1] == 0.41], [])

    def test_an_order_at_its_end(self):
        """Filled whole, expired, settled, a record of paper or half a record: nothing on the book, nothing taken out of it."""
        whole = {**self.taker(state="done"), "shares": 260.0}
        ended = S4.own_order(0.41, state="done", status="expired")
        paper = {**S4.own_order(0.41), "live": None}
        odd = {**S4.own_order(0.41), "side": "x"}
        bot = self.bot(("吃", whole), ("挂#1", ended), ("挂#2", paper), ("挂#3", odd))
        mk = S4.sse(0.60, [("0.41", "100"), ("0.40", "200"), ("0.35", "300")], [("0.45", "300")], self.NOW)
        self.assertEqual(bot.sim_own_book(mk), [])
        # another market's order is not this one's
        bot = self.bot(("挂", {**S4.own_order(0.41), "market": "another", "slug": "another"}))
        self.assertEqual(bot.sim_own_book(mk), [])

    def test_where_an_order_stands(self):
        level = m.own_level
        self.assertEqual(level(S4.own_order(0.41)), 0.41)
        kept = S4.own_order(0.40)  # (the record's price is what it cost once it ends; the order stands where it was signed)
        kept["live"]["want"] = {"price": 0.41}
        self.assertEqual(level(kept), 0.41)
        self.assertEqual(level(self.taker()), 0.40)
        self.assertEqual(level({**self.taker(), "live": {"want": {"cap": 0.42}}}), 0.42)
        self.assertEqual(level({**self.taker(), "live": {}}), 0.40, "its record's own cap")
        self.assertEqual(level({"price": 0.3}), 0.3)
        self.assertEqual(level({"maker": True, "live": {"want": None}, "price": None}), 0.0)


# --- P2-016 -----------------------------------------------------------------------------------------------------------------------------
class LatePushTests(unittest.IsolatedAsyncioTestCase):
    OLD, NEW = (((D("0.70"), D("10")),), ((D("0.75"), D("10")),)), (((D("0.80"), D("20")),), ((D("0.85"), D("20")),))

    def setUp(self):
        self.feed = ST.feed_with_books()
        self.stream = self.feed.stream
        self.stream.subscribed = {"7": ("HSI", False), "41": ("BTC-HIT-10", True)}
        self.told = []

        async def hook(key):
            self.told.append(key)
        self.feed.on_update = hook

    def frame(self, behind_ms, levels=None, **own):
        bids, asks = levels or self.OLD
        row = lambda side: [[str(p), str(q)] for p, q in side]
        return {"bids": row(bids), "asks": row(asks), "updateTimestampMs": int(time.time() * 1000) - behind_ms, **own}

    def read(self, seconds_ago, level=False):
        """The book in hand as a REST read asked for so many seconds ago put it there."""
        bids, asks = self.NEW
        at = time.monotonic() - seconds_ago
        if level:
            row = self.feed.ladder_rows["BTC-HIT-10"]["41"]
            book = dataclasses.replace(row.book, bids=bids, asks=asks, fetched_ms=int(time.time() * 1000))
            self.feed.ladder_rows["BTC-HIT-10"]["41"] = dataclasses.replace(row, book=book)
            self.feed.row_asked.setdefault("BTC-HIT-10", {})["41"] = at
        else:
            self.feed.books["HSI"] = dataclasses.replace(self.feed.books["HSI"], bids=bids, asks=asks, fetched_ms=int(time.time() * 1000))
            self.feed.book_asked["HSI"] = at

    def held(self, level=False):
        book = self.feed.ladder_rows["BTC-HIT-10"]["41"].book if level else self.feed.books["HSI"]
        return book.bids, book.asks

    async def test_a_late_push_does_not_undo_a_later_read(self):
        for level in (False, True):
            mid = "41" if level else "7"
            with self.subTest(level=level):
                self.read(2, level)
                self.stream.book(mid, self.frame(6_000))
                self.assertEqual((self.held(level), self.stream.late), (self.NEW, 1 + level))
                self.assertEqual((mid in self.stream.live, mid in self.stream.heard), (True, True), "its topic lives all the same")
                with mock.patch.object(m, "PREDICT_WS_LAG_LIVE_MS", 10 ** 9):  # as it was
                    self.stream.book(mid, self.frame(6_000))
                self.assertEqual(self.held(level), self.OLD, "levels of six seconds ago over those read two seconds ago, stamped fresh")
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.told), 2, "the express lane is told of the levels taken, not of those let go")
        self.assertIn("迟到 2 帧（晚了 5 秒以上，期间已读到更新的盘口，不用它）", self.stream.line().replace("；尚未连接", "") or self.stream.line())

    async def test_a_late_push_newer_than_the_read(self):
        """Read ten seconds ago, the push six seconds late: it is the newer — taken, as levels of six seconds ago."""
        self.read(10)
        now = int(time.time() * 1000)
        self.stream.book("7", self.frame(6_000))
        book = self.feed.books["HSI"]
        self.assertEqual((self.held(), self.stream.late, self.stream.books), (self.OLD, 0, 1))
        self.assertTrue(abs(book.content_ms - (now - 6_000)) < 500 and book.fetched_ms >= now, (book.content_ms - now, book.fetched_ms - now))
        # a read asked for three seconds ago, landing now, is later than the push: it replaces it (it was dropped as "asked for before the push")
        self.assertLess(self.feed.book_asked["HSI"], time.monotonic() - 3)
        self.assertGreater(self.feed.book_asked["HSI"], time.monotonic() - 7)
        self.assertLess(time.monotonic() - self.stream.heard["7"], 0.5, "its topic was heard now, however old what it said")

    async def test_a_push_on_time_is_as_ever(self):
        self.read(0.01)
        self.stream.book("7", self.frame(4_900))
        now = time.time() * 1000
        self.assertEqual((self.held(), self.stream.late), (self.OLD, 0))
        self.assertTrue(now - self.feed.books["HSI"].content_ms < 500 and time.monotonic() - self.feed.book_asked["HSI"] < 0.5)
        frame = self.frame(0, self.NEW)
        del frame["updateTimestampMs"]  # (no stamp: nothing to be late by)
        self.stream.book("7", frame)
        self.assertEqual((self.held(), self.stream.late), (self.NEW, 0))
        self.assertNotIn("迟到", self.stream.line())

    async def test_the_same_levels_again(self):
        """A quiet market is re-sent with the time of its last change, however long ago: its age restarts, as ever."""
        self.read(2)
        self.feed.books["HSI"] = dataclasses.replace(self.feed.books["HSI"], fetched_ms=1, content_ms=5)
        self.stream.book("7", self.frame(600_000, self.NEW))
        book = self.feed.books["HSI"]
        self.assertEqual((self.stream.repeated, self.stream.late, book.content_ms, time.time() * 1000 - book.fetched_ms < 1_000), (1, 0, 5, True))


# --- P2-015 -----------------------------------------------------------------------------------------------------------------------------
class LentKeyTests(unittest.IsolatedAsyncioTestCase):
    """The orderbook feed's reads go out on the rule taker's idle key when the bot's own has nothing left (PredictFeed.fetch)."""
    setUp, tearDown = K.KeyTests.setUp, K.KeyTests.tearDown
    URL = m.PREDICT_REST + "/markets/1/orderbook"

    def lending(self):
        """The feed with the real lender (KeyLending), the rule taker idle for hours."""
        self.taker = K.rule_taker([10 ** 9])
        feed = m.PredictFeed(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "offline", **K.KEYS}))
        feed.lend = P.KeyLending(types.SimpleNamespace(config=feed.config, rules=self.taker))
        self.assertEqual((feed.lend.key(), feed.lend.why()), ("rule-key", ""))
        K.bucket("main-key", 0.0), K.bucket("rule-key", 8.0)
        return feed

    async def test_the_bots_own_cooldown_is_no_refusal_of_the_lent_key(self):
        """The bot's own key is limited (another read's 429) while this one waits for its slot on the borrowed key: never sent, and nothing held
        against the borrowed one."""
        feed, sent = self.lending(), []
        await feed.gate.acquire()
        for _ in range(m.PREDICT_PARALLEL - 1):
            await feed.gate.acquire()
        with mock.patch.object(m, "_http_get", lambda *a, **k: sent.append(a) or b"{}"):
            read = asyncio.create_task(feed.fetch(self.URL))
            await asyncio.sleep(0.02)  # (its token on the lent key taken, it waits for one of the requests in flight to end)
            self.assertFalse(read.done())
            feed.blocked_until = time.monotonic() + 40
            for _ in range(m.PREDICT_PARALLEL):
                feed.gate.release()
            with self.assertRaises(m.FeedCooling) as raised:
                await read
        self.assertRegex(str(raised.exception), "Predict 接口限流冷却中（(40|41) 秒后重试）")
        self.assertEqual((sent, feed.lend.why(), self.taker.api.blocked_until), ([], "", 0.0))

    async def test_as_it_was(self):
        """The same words of a plain RemoteError were read as the lent key's refusal: no borrowing for ten minutes, the rule taker's client paused."""
        feed = self.lending()

        async def cooling(url, key, *a, **kw):
            raise m.RemoteError("Predict 接口限流冷却中（40 秒后重试）", 40)
        with mock.patch.object(feed, "fetch_with", cooling), self.assertRaises(m.RemoteError):
            await feed.fetch(self.URL)
        self.assertEqual(feed.lend.why(), "那把 Key 要求稍后再试，10 分钟内不借")
        self.assertGreater(self.taker.api.blocked_until, time.monotonic() + 30)

    async def test_the_lent_keys_own_limit_pauses_it_as_ever(self):
        feed = self.lending()

        def limited(url, payload=None, timeout=15, headers=None):
            if headers["x-api-key"] == "rule-key":
                raise m.RemoteError("HTTP 429: 请求过于频繁", 7)
            return b'{"success": true}'
        with mock.patch.object(m, "_http_get", limited):
            K.bucket("main-key", 0.0)
            read = asyncio.create_task(feed.fetch(self.URL))
            await asyncio.sleep(0.05)
            K.bucket("main-key", 8.0)  # (asked once more on the bot's own)
            self.assertEqual(await asyncio.wait_for(read, 15), {"success": True})
        self.assertEqual(feed.lend.why(), "那把 Key 被限流（429），10 分钟内不借")
        self.assertGreater(self.taker.api.blocked_until, time.monotonic())
        self.assertLess(feed.blocked_until, time.monotonic(), "the bot's own key is not held for it")


# --- P2-023 -----------------------------------------------------------------------------------------------------------------------------
class UnguardedTests(unittest.IsolatedAsyncioTestCase):
    """A stock card is held through a halt (and at its day's limit) by its exchange quote; without one it is quoted on, and that is said."""
    TEN = TP.NOW + 3600_000  # 10:00 in Beijing: Hong Kong, Shanghai and (11:00) Seoul all in continuous trading
    WITHOUT = "UNITREEUSDT=sh:688836,HK0625USDT=hk:00625:same,CXMTUSDT=sh:688825,SKHYNIXUSDT=kr:000660"  # the templates' till now

    def mode(self, at=None, live=None, **env):
        ctl, _, clock = TP.controller(**{"PREOPEN_MARKETS": "btc,zhipu,unitree,nvda", **env})
        self.addCleanup(ctl.ledger.close)
        clock.ms = at or self.TEN
        quote = lambda age_s=1: types.SimpleNamespace(last=D("119"), prev_close=D("118"), quoted_ms=clock.ms - age_s * 1000, fetched_ms=clock.ms - age_s * 1000)
        ctl.owner.stocks = types.SimpleNamespace(live={k: quote(v) for k, v in (live if live is not None else {"ZHIPUUSDT": 1, "UNITREEUSDT": 1}).items()})
        return ctl

    async def test_a_stock_left_out_of_the_setting(self):
        self.assertEqual(self.mode().unguarded_text(), "", "each has its quote; BTC and the US cards have none by design")
        for at in (self.TEN, TP.NOW - 3 * 3600_000):  # (at 06:00 too: the setting is wrong at any hour)
            ctl = self.mode(at=at, live={"UNITREEUSDT": 1}, EXCHANGE_TICKERS=self.WITHOUT)
            text = ctl.unguarded_text()
            self.assertEqual(text, "⚠️ 没有临停保护的股票卡：智谱——环境变量 EXCHANGE_TICKERS 里没有它，读不到交易所行情，临停时照样挂、不会撤；"
                                   "在 Railway 的 EXCHANGE_TICKERS 末尾加上 ,ZHIPUUSDT=hk:02513（或删掉这个变量，用内置的）")
            self.assertIn("\n" + text, ctl.status())
            self.assertIn(text, ctl.check())
        ctl = self.mode(live={"ZHIPUUSDT": 1}, EXCHANGE_TICKERS="ZHIPUUSDT=hk:02513")
        self.assertIn("宇树——环境变量 EXCHANGE_TICKERS 里没有它，读不到交易所行情，涨跌停和临停时照样挂", ctl.unguarded_text())
        self.assertIn(",UNITREEUSDT=sh:688836（", ctl.unguarded_text())

    async def test_a_feed_gone_quiet(self):
        for live, said in (({"UNITREEUSDT": 1}, True), ({"UNITREEUSDT": 1, "ZHIPUUSDT": 61}, True), ({"UNITREEUSDT": 1, "ZHIPUUSDT": 60}, False)):
            with self.subTest(live=live):
                text = self.mode(live=live).unguarded_text()
                self.assertEqual(text, "⚠️ 没有临停保护的股票卡：智谱——交易时段里超过 1 分钟没读到交易所行情，读到之前判断不了临停" if said else "")
        self.assertEqual(self.mode(at=TP.NOW - 3 * 3600_000, live={}).unguarded_text(), "", "shut: nothing to read")
        ctl = self.mode(live={"UNITREEUSDT": 1})
        ctl.card_holds["ZHIPU-15M"] = "智谱 停住"
        self.assertEqual(ctl.unguarded_text(), "", "held already, on the quote read before: not quoted on")

    async def test_what_is_not_said(self):
        self.assertEqual(self.mode(live={}, EXCHANGE_TICKERS=self.WITHOUT, PREOPEN_MARKETS="btc,nvda").unguarded_text(), "", "no such card quoted")
        self.assertEqual(self.mode(live={}, EXCHANGE_TICKERS=self.WITHOUT, PREOPEN_LIMIT_GAP_PCT="0").unguarded_text(), "", "the guard switched off by its setting")

    async def test_said_only(self):
        """The card is quoted as before: no hold comes of it."""
        ctl = self.mode(live={}, EXCHANGE_TICKERS=self.WITHOUT)
        ctl.card_checked_ms = 0
        await ctl.check_cards(self.TEN)
        self.assertEqual(ctl.card_holds, {})

    def test_the_templates(self):
        """Each has every stock the built-in setting has (智谱 since 1.134.0: left out of all three until now)."""
        for name in (".env.example", "README.md", "railway-variables.example.txt"):
            if not (ROOT / name).exists():
                continue  # (the image's build has the code and the tests alone)
            with self.subTest(name=name):
                rows = [line.strip() for line in (ROOT / name).read_text(encoding="utf-8").splitlines() if line.strip().startswith("EXCHANGE_TICKERS=")]
                self.assertEqual(rows, [f"EXCHANGE_TICKERS={m.DEFAULT_TICKERS}"])


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromModule(sys.modules["__main__"]))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("QUOTES_EXACT_OK")
