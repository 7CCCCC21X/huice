"""1.155.18 — the target price (目标价) read again every PREDICT_STRIKE_SECONDS from its category's REST record, known or not
(the operator's call; the sixth outside audit's P2-03: a missing one asked without ``eager`` looked only at the record kept
from the market's lookup, which resolve() never reads again — a daily card whose start price came after its window's first
minutes went the day without its official line). Offline: PredictFeed with a fake fetch.

Run: python tests/test_audit8_strike.py
"""
import asyncio
import logging
import pathlib
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

D = m.D
SLUG = "hang-seng-index-up-or-down-on-december-9-2026"
CAT = f"{m.PREDICT_REST}/categories/{SLUG}"


def record(price):
    return {"data": {"id": 81, "slug": SLUG, "markets": [{"id": "810", "conditionId": "0xe", "title": "HSI up?",
                                                        "marketData": {"marketId": "810", "startPrice": price}}]}}


class Feed:
    """A feed whose category answers what ``shown`` holds (an exception: raised)."""

    def __init__(self, price):
        self.feed = m.PredictFeed(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}))
        self.shown, self.asked = [price], []
        self.feed.fetch = self.fetch

    async def fetch(self, url, payload=None):
        self.asked.append(url)
        if url != CAT:
            raise AssertionError(url)
        if isinstance(self.shown[0], Exception):
            raise self.shown[0]
        return record(self.shown[0])

    def age(self, seconds):
        """The cached figure and the kept record both ``seconds`` older."""
        for table in (self.feed.strikes, self.feed.category_raw):
            if SLUG in table:
                table[SLUG] = (table[SLUG][0], table[SLUG][1] - seconds)


class StrikeReread(unittest.TestCase):
    def test_known_figure_read_again(self):
        async def go():
            f = Feed(25432.1)
            assert (await f.feed.resolve(SLUG))["id"] == "810" and f.asked == [CAT]
            self.assertEqual(await f.feed.strike(SLUG, "810"), D("25432.1"))
            self.assertEqual(f.asked, [CAT], "the lookup's own record: nothing more asked")
            # within PREDICT_STRIKE_SECONDS: the cached figure, no request
            f.shown[0] = 25500
            f.age(m.PREDICT_STRIKE_SECONDS - 5)
            self.assertEqual(await f.feed.strike(SLUG, "810"), D("25432.1"))
            self.assertEqual(len(f.asked), 1)
            # past it: read afresh — the corrected figure is taken, and logged
            f.age(10)
            with self.assertLogs(m.LOG, logging.WARNING) as logged:
                self.assertEqual(await f.feed.strike(SLUG, "810"), D("25500"))
            self.assertEqual(f.asked, [CAT, CAT])
            self.assertIn("目标价变了", logged.output[0])
            self.assertEqual(f.feed.strikes[SLUG][0], D("25500"))
            # a read that fails keeps the figure known (and is tried again PREDICT_STRIKE_SECONDS on, not at every look)
            f.shown[0] = m.RemoteError("HTTP 500")
            f.age(m.PREDICT_STRIKE_SECONDS + 1)
            self.assertEqual(await f.feed.strike(SLUG, "810"), D("25500"))
            self.assertEqual(len(f.asked), 3)
            self.assertEqual(await f.feed.strike(SLUG, "810"), D("25500"))
            self.assertEqual(len(f.asked), 3, "the failed read's figure cached as a known one")
            # ...as does a record that carries none
            f.shown[0] = None
            f.age(m.PREDICT_STRIKE_SECONDS + 1)
            self.assertEqual(await f.feed.strike(SLUG, "810"), D("25500"))
            self.assertEqual(len(f.asked), 4)
            # the same figure again: no line in the log
            f.shown[0] = 25500
            f.age(m.PREDICT_STRIKE_SECONDS + 1)
            with self.assertNoLogs(m.LOG, logging.WARNING):
                self.assertEqual(await f.feed.strike(SLUG, "810"), D("25500"))
        asyncio.run(go())

    def test_missing_figure_read_again_without_eager(self):
        """P2-03: the figure Predict fills in later is taken by the plain looks (refresh_one's), not only the eager ones."""
        async def go():
            f = Feed(None)
            await f.feed.resolve(SLUG)
            self.assertIsNone(await f.feed.strike(SLUG, "810"))
            self.assertEqual(f.asked, [CAT])
            f.shown[0] = 25432.1
            # a minute on (the miss's cache over), the kept record still young: not read again yet — a kind whose figure
            # never comes costs one read per PREDICT_STRIKE_SECONDS, not one a minute
            f.age(m.PREDICT_MISS_SECONDS + 1)
            self.assertIsNone(await f.feed.strike(SLUG, "810"))
            self.assertEqual(len(f.asked), 1)
            # the record PREDICT_STRIKE_SECONDS old: read afresh, the figure found (before 1.155.18: never)
            f.age(m.PREDICT_STRIKE_SECONDS)
            self.assertEqual(await f.feed.strike(SLUG, "810"), D("25432.1"))
            self.assertEqual(f.asked, [CAT, CAT])
            self.assertTrue(f.feed.strike_possible(SLUG))
        asyncio.run(go())

    def test_a_record_read_by_market_is_used_as_it_is(self):
        """A record read moments ago (the lookup, /market) is taken without another request when the cached figure is due."""
        async def go():
            f = Feed(100)
            await f.feed.resolve(SLUG)
            self.assertEqual(await f.feed.strike(SLUG, "810"), D("100"))
            f.feed.strikes[SLUG] = (D("100"), time.monotonic() - m.PREDICT_STRIKE_SECONDS - 1)
            f.feed.category_raw[SLUG] = (record(101), time.monotonic())  # /market's fresh read
            with self.assertLogs(m.LOG, logging.WARNING):
                self.assertEqual(await f.feed.strike(SLUG, "810"), D("101"))
            self.assertEqual(f.asked, [CAT])
        asyncio.run(go())


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(StrikeReread))
    if not result.wasSuccessful(): raise SystemExit(1)
    print("AUDIT8_STRIKE_OK")
