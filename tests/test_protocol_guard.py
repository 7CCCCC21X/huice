"""1.155.36 — Predict's new protocol (its changelog of 12-17): new markets move to the "Predict protocol", with an exchange, an order
type and order endpoints of their own (POST /v2/orders); a category's ``protocol`` says LEGACY or PREDICT, a market's own record
does not. This bot signs legacy orders only, so a round on the new protocol is passed over by every real-order path — the pre-open
mode, the rule-taker, the model trader — its tokens refused by build_order whoever asks, the owner told once a series, and /preopen
and /diag name what was passed over (the owner's choice of 12-18: "先做提醒和跳过"). Rounds on the legacy protocol: as before.

Offline. Run: python tests/test_protocol_guard.py
"""
import asyncio
import copy
import dataclasses
import pathlib
import sys
import time
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import live as L  # noqa: E402
import preopen as p  # noqa: E402
import test_preopen as TP  # noqa: E402  (its helpers: controller, market, Api; its suite runs only as __main__)
import test_rules as TR  # noqa: E402  (taker, gold_market)
import rules as R  # noqa: E402

# test_trading's fakes (make_bot, hsi …) without running its suites: only the definitions before "async def run()"
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)

BTC = "btc-updown-15m-1797640200"  # (on the 15-minute grid: the BTC-15M card's)


def category(slug: str, protocol: str, market: dict | None = None) -> dict:
    """A REST answer to /categories/<slug> stating ``protocol``, with the market's id and its outcomes (their tokens)."""
    mk = market or {"id": 1, "outcomes": [{"name": "Up", "indexSet": 1, "onChainId": "71", "positionId": "71"},
                                          {"name": "Down", "indexSet": 2, "onChainId": "72", "positionId": "72"}]}
    return {"success": True, "data": {"slug": slug, "protocol": protocol, "markets": [
        {"id": mk["id"], "conditionId": mk.get("conditionId", "0xc"), "title": slug, "question": mk.get("question", ""),
         "outcomes": copy.deepcopy(mk.get("outcomes", []))}]}}


def clear() -> None:
    m.PROTOCOLS.clear()
    m.PROTOCOL_TOKENS.clear()
    m.PROTOCOL_SKIPS.clear()


class ProtocolApi(TP.Api):
    """test_preopen's stand-in, its category answers stating the protocol ``protocols`` gives a slug (with the outcomes' tokens)."""

    def __init__(self, ctl, markets, protocols):
        super().__init__(ctl, markets)
        self.protocols = protocols

    async def call(self, method, path, **kwargs):
        answer = await super().call(method, path, **kwargs)
        slug = path.removeprefix("/categories/")
        if slug in self.protocols:
            answer["data"]["protocol"] = self.protocols[slug]
            for row in answer["data"]["markets"]:
                row["outcomes"] = copy.deepcopy(self.markets[str(row["id"])]["outcomes"])
        return answer


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clear()

    def tearDown(self):
        clear()
        while m.GC_WATCH.holders:  # (as test_rules: a taker's ticks may hold the collector)
            m.GC_WATCH.release()

    def test_the_registry(self):
        """The protocol a category's answer states, kept by slug; a PREDICT category's outcome tokens kept too; the latest read wins
        over a protocol carried on a market's record; nothing kept from an answer that states none; the oldest let go past the cap."""
        self.assertEqual(m.note_protocol("x-updown-15m-1", {"success": True, "data": {"slug": "x-updown-15m-1", "markets": []}}), "")
        self.assertEqual((m.PROTOCOLS, m.protocol_refusal("x-updown-15m-1")), ({}, ""), "a category stating no protocol: the legacy one, as before")
        self.assertEqual(m.note_protocol("eth-updown-5m-1", category("eth-updown-5m-1", "LEGACY")), "LEGACY")
        self.assertEqual((m.protocol_of("eth-updown-5m-1"), m.protocol_refusal("eth-updown-5m-1"), m.token_protocol_refusal("71")), ("LEGACY", "", ""))
        self.assertEqual(m.note_protocol(BTC, category(BTC, "predict")), "PREDICT", "the word in any case")
        self.assertEqual(m.protocol_refusal(BTC), m.PROTOCOL_WORDS)
        self.assertEqual(m.protocol_refusal({"categorySlug": BTC, "id": 1}), m.PROTOCOL_WORDS, "a market's record: by its category")
        self.assertEqual((m.token_protocol_refusal("71"), m.token_protocol_refusal(" 72 "), m.token_protocol_refusal("73")), (m.PROTOCOL_WORDS, m.PROTOCOL_WORDS, ""))
        self.assertEqual(m.protocol_of({"slug": BTC}), "PREDICT")
        self.assertEqual(m.protocol_of({"categorySlug": "never-read-1", "id": 2}), "", "a category never read: nothing known")
        self.assertEqual(m.note_protocol(BTC, category(BTC, "LEGACY")), "LEGACY")
        self.assertEqual(m.protocol_refusal(BTC), "", "read again: what the category says now")
        clear()
        with mock.patch.object(m, "PROTOCOL_KEEP", 4):
            for i in range(4):
                m.note_protocol(f"s-{i}", category(f"s-{i}", "LEGACY"))
            m.note_protocol("s-0", category("s-0", "LEGACY"))  # read again: the latest now
            m.note_protocol("s-4", category("s-4", "LEGACY"))
            self.assertEqual(list(m.PROTOCOLS), ["s-0", "s-4"], "past the cap: the oldest half let go — by their latest read")
            for i in range(5):
                m.note_protocol(f"p-{i}", category(f"p-{i}", "PREDICT", {"id": i, "outcomes": [{"onChainId": f"9{i}"}]}))
            self.assertEqual(list(m.PROTOCOL_TOKENS), ["93", "94"], "the new protocol's tokens as well")

    def test_no_legacy_order_is_built_for_a_new_protocol_token(self):
        """build_order — every real-order path's — refuses a token of a market on the new protocol, whoever asks; a legacy one as before."""
        wallet = types.SimpleNamespace(maker="0x" + "1" * 40)
        self.assertEqual(L.build_order(wallet, "71", 10, 20, 200, 2_000_000_000)["tokenId"], "71", "not known as the new protocol's: built")
        m.note_protocol(BTC, category(BTC, "PREDICT"))
        for token in ("71", "72"):
            with self.assertRaises(ValueError) as caught:
                L.build_order(wallet, token, 10, 20, 200, 2_000_000_000)
            self.assertEqual(str(caught.exception), m.PROTOCOL_WORDS)
        self.assertEqual(L.build_order(wallet, "81", 10, 20, 200, 2_000_000_000)["tokenId"], "81")

    def test_skips_are_counted_by_series_and_told_once(self):
        """A round passed over: counted by its series (a round once, whoever passed it over), the notice the first time a series is."""
        now = int(time.time() * 1000)
        text = m.protocol_skip(BTC, "预挂", now)
        self.assertTrue(text.startswith("⚠️ Predict 新协议：BTC-15M 有场次改走") and BTC in text and "旧协议的场次照常" in text, text)
        self.assertEqual(m.protocol_skip(BTC, "预挂", now + 1), "", "the same round again: not told")
        self.assertEqual(m.protocol_skip("btc-updown-15m-1797641100", "规则吃单", now + 2), "", "the same series' next round: not told")
        self.assertIn("ETH-5M", m.protocol_skip("eth-updown-5m-1797640200", "原策略", now + 3), "another series: told")
        self.assertEqual(m.protocol_skips(), [("ETH-5M", 1), ("BTC-15M", 2)], "the latest first, a round once")
        self.assertEqual((m.protocol_skips("预挂"), m.protocol_skips("规则吃单")), ([("BTC-15M", 1)], [("BTC-15M", 1)]))
        self.assertEqual(m.protocol_series("hsi-updown-1d-1797580800"), "hsi-updown-1d")
        self.assertEqual(m.protocol_series_name("hsi-updown-1d-1797580800"), "hsi-updown-1d", "no pre-open card: the slug's stem")
        with mock.patch.object(m, "PROTOCOL_ROUNDS_KEEP", 2):
            for i in range(3):
                m.protocol_skip(f"eth-updown-5m-{1797640500 + 300 * i}", "原策略", now + 4 + i)
            self.assertEqual(m.protocol_skips()[0], ("ETH-5M", 4), "rounds past the cap counted, not kept by name")

    def test_the_status_lines(self):
        """/diag's line: nothing before a category stated a protocol; the categories read while nothing was passed over; then the
        series, the rounds, who passed them over, since when. /diag carries it."""
        self.assertEqual(m.protocol_line(), "")
        m.note_protocol("eth-updown-5m-1", category("eth-updown-5m-1", "LEGACY"))
        self.assertEqual(m.protocol_line(), "读到的 1 个分类都还走旧协议；碰到要下单的场次走新协议时跳过并私聊提醒")
        m.note_protocol(BTC, category(BTC, "PREDICT"))
        self.assertEqual(m.protocol_line(), "读到的 2 个分类里 1 个走新协议（没有要在这些场次下的单）；碰到要下单的场次走新协议时跳过并私聊提醒")
        at = int(time.time() * 1000)
        m.protocol_skip(BTC, "预挂", at)
        m.protocol_skip(BTC, "原策略", at)
        line = m.protocol_line()
        self.assertTrue(line.startswith("BTC-15M 1 场 走新协议，没下单（") and "预挂 1 场" in line and "原策略 1 场" in line, line)
        self.assertIn(f"最早 {m.stamp(at, seconds=False)}", line)
        self.assertIn("原策略还不会在新协议上下单，预挂开了“新协议的场次也挂”才挂，规则吃单开了“新协议的场次也买”才买；旧协议的场次照常", line)  # (1.155.39)
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}),
                    m.Store(":memory:"), types.SimpleNamespace(now_ms=lambda: at, config=None), None)
        self.assertIn(f"⚠️ Predict 新协议：{line}", bot.diag_state(at))
        clear()
        m.note_protocol("eth-updown-5m-1", category("eth-updown-5m-1", "LEGACY"))
        self.assertIn("🆕 Predict 新协议：读到的 1 个分类都还走旧协议；碰到要下单的场次走新协议时跳过并私聊提醒", bot.diag_state(at))

    async def test_the_feed_notes_the_protocol_of_what_it_reads(self):
        """The model trader's feed: its category lookup (find) notes the protocol, and so does the category's re-read for the start
        price (strike) — a category that moved meanwhile is known from that read on."""
        feed = m.PredictFeed(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}))
        state = {"protocol": "LEGACY"}

        async def fetch(url, payload=None, **kwargs):
            return category(BTC, state["protocol"])
        feed.fetch = fetch
        self.assertEqual([x["id"] for x in await feed.find(BTC)], ["1"])
        self.assertEqual(m.PROTOCOLS, {BTC: "LEGACY"})
        state["protocol"] = "PREDICT"
        feed.category_raw[BTC] = (feed.category_raw[BTC][0], 0.0)  # old enough to be read afresh
        await feed.strike(BTC, "1")
        self.assertEqual(m.protocol_refusal(BTC), m.PROTOCOL_WORDS)

    async def test_the_pre_open_mode_passes_a_new_protocol_window_over(self):
        """A listed window on the new protocol: not queued, noted (没挂的已发布场次) with the reason, counted under 预挂, the owner told
        once — not again for the next look; /preopen's line says so. Back on the legacy protocol it is queued as ever."""
        ctl, _, clock = TP.controller()
        market = TP.market()
        slug = market["categorySlug"]
        api = ProtocolApi(ctl, [market], {slug: "PREDICT"})
        ctl.api = ctl.cancel_api = api
        notes = []
        ctl.owner.live_notify = lambda text, key="": notes.append((key, text))
        m.protocol_skip("eth-updown-5m-1797640200", "原策略")  # another trader's: not this mode's line
        self.assertIn("\n新协议：还没碰到走 Predict 新协议的场次（控制台“新协议的场次也挂”关着：碰到会跳过不挂，并私聊提醒一次）", ctl.status())  # (1.155.38)
        await ctl.discover()
        self.assertEqual(ctl.queue.qsize(), 0, "not queued")
        self.assertEqual(ctl.skipped.get(slug), m.PROTOCOL_WORDS)
        self.assertEqual([k for k, _ in notes], ["predict:protocol"])
        self.assertIn("BTC-15M", notes[0][1])
        self.assertEqual(m.protocol_skips("预挂"), [("BTC-15M", 1)])
        self.assertEqual((api.sent, m.token_protocol_refusal(market["outcomes"][0]["onChainId"])), ([], m.PROTOCOL_WORDS))
        self.assertIn("\n⚠️ 新协议：BTC-15M 1 场 走 Predict 的新协议，没挂（控制台“新协议的场次也挂”关着；旧协议的场次照常挂）", ctl.status())  # (1.155.38)
        clock.ms += p.SKIP_RETRY_MS
        await ctl.discover()
        self.assertEqual((ctl.queue.qsize(), len(notes)), (0, 1), "looked at again: still passed over, not told again")
        api.protocols[slug] = "LEGACY"
        clock.ms += p.SKIP_RETRY_MS
        await ctl.discover()
        self.assertEqual(ctl.queue.qsize(), 1, "on the legacy protocol: queued as ever")
        ctl.ledger.close()

    async def test_a_queued_window_that_moved_is_not_placed(self):
        """A window queued on the legacy protocol whose category moved to the new one before its turn: nothing signed or sent, noted."""
        ctl, api, _ = TP.controller()
        notes = []
        ctl.owner.live_notify = lambda text, key="": notes.append((key, text))
        c = p.candidate(TP.market(), TP.NOW, ctl.owner.config, ctl.settings)
        self.assertIsNotNone(c)
        m.note_protocol(c["slug"], {"success": True, "data": {"slug": c["slug"], "protocol": "PREDICT", "markets": []}})
        self.assertEqual(await ctl.place_pair(c), "")
        self.assertEqual((api.sent, ctl.skipped.get(c["slug"]), [k for k, _ in notes]), ([], m.PROTOCOL_WORDS, ["predict:protocol"]))
        ctl.ledger.close()

    async def test_the_rule_taker_passes_a_new_protocol_window_over(self):
        """The rule-taker: a window whose category states the new protocol is not taken up — the reason its word, looked at again in
        ten minutes (not every look), the owner told once."""
        t, api, clock, x = TR.taker("paper")
        slug = f"xau-updown-15m-{TR.GOLD_0600 // 1000}"
        api.markets["901"] = TR.gold_market(TR.GOLD_0600, status="MATCHING_NOT_ENABLED")
        api.books["901"] = {"bids": [[0.45, 30]], "asks": [[0.51, 30], [0.55, 40]]}
        stated = {"protocol": "PREDICT"}
        plain = api.call

        async def call(method, path, **kwargs):
            answer = await plain(method, path, **kwargs)
            if path == f"/categories/{slug}":
                answer["data"]["protocol"] = stated["protocol"]
            return answer
        api.call = call
        api.listed.add(slug)
        await t.tick()
        w = t.track[slug]
        self.assertEqual((w["word"], w["market"]), (m.PROTOCOL_WORDS, None))
        told = [n for n in x.notes if "Predict 新协议" in n]
        self.assertEqual(len(told), 1)
        self.assertIn("XAU-15M", told[0])
        reads = api.calls.count(f"/categories/{slug}")
        clock.ms += int(R.PROBE_SLOW_S * 1000) + 1_000  # (past the probe's own pace: a window with no market is looked for every PROBE_SLOW_S)
        await t.tick()
        self.assertEqual(api.calls.count(f"/categories/{slug}"), reads, "not read again at the probe's pace: ten minutes on")
        clock.ms += 10 * 60_000
        for _ in range(20):  # (the probe's own pace from then: PROBE_SLOW_S)
            await t.tick()
            if api.calls.count(f"/categories/{slug}") > reads:
                break
            clock.ms += 5_000
        self.assertEqual((api.calls.count(f"/categories/{slug}"), t.track[slug]["word"]), (reads + 1, m.PROTOCOL_WORDS), "ten minutes on: looked at again")
        self.assertEqual(len([n for n in x.notes if "Predict 新协议" in n]), 1, "told once a series")
        self.assertEqual(m.protocol_skips("规则吃单"), [("XAU-15M", 1)])
        stated["protocol"] = "LEGACY"
        clock.ms += 10 * 60_000
        for _ in range(20):
            await t.tick()
            if t.track[slug]["market"] is not None:
                break
            clock.ms += 5_000
        self.assertIsNotNone(t.track[slug]["market"], "on the legacy protocol: taken up as ever")

    async def test_the_rule_taker_sends_nothing_for_a_window_that_moved(self):
        """A window found on the legacy protocol whose category moved before the offer: no order; the same flow on the legacy one sends."""
        for moved in (False, True):
            clear()
            t, api, clock, _ = TR.taker("on", RULE_SHARES="40")
            slug = f"xau-updown-15m-{TR.GOLD_0600 // 1000}"
            api.markets["901"] = TR.gold_market(TR.GOLD_0600)
            api.listed.add(slug)
            api.books["901"] = {"bids": [], "asks": []}
            await t.tick()
            self.assertIsNotNone(t.track[slug]["market"])
            self.assertEqual(api.sent, [])
            if moved:
                m.note_protocol(slug, {"success": True, "data": {"slug": slug, "protocol": "PREDICT", "markets": []}})
            api.books["901"] = {"bids": [], "asks": [[0.51, 30], [0.57, 30]]}
            for _ in range(40):  # (an open market's book read every SLOW_S this far from the start)
                clock.ms += 2_000
                await t.tick()
                if api.sent or t.track[slug]["word"] == m.PROTOCOL_WORDS:
                    break
            if moved:
                self.assertEqual((api.sent, t.track[slug]["word"]), ([], m.PROTOCOL_WORDS))
            else:
                self.assertEqual(len(api.sent), 1, "the flow reaches the order on the legacy protocol")

    async def test_the_model_trader_sends_no_real_order_there(self):
        """The model trader's real orders: none decided (live_room) nor sent (live_send_block) on a market whose category is on the new
        protocol; the owner told once, as a must-notice; paper trading (LIVE=off) is not this check's; back on the legacy one as before."""
        bot = T["make_bot"]()
        await bot.live_prepare()
        self.assertTrue(bot.live.ready, bot.live.not_ready_why)
        await bot.live.market("101")  # (the market's tokens and fee read, as the trader has them before deciding)
        notes = []
        bot.live_notify = lambda text, key="": notes.append((key, text)) or True
        now = bot.market.now_ms()
        mk = T["hsi"](0.70, [("0.47", "300")], [("0.55", "400")], now)
        slug = T["HSI_SLUG"]
        self.assertEqual(mk.book.slug, slug)
        self.assertEqual(bot.live_room({}, mk, "up", 0.5, 20), "", "nothing stated: as before")
        m.note_protocol(slug, category(slug, "PREDICT"))
        self.assertEqual(bot.live_room({}, mk, "up", 0.5, 20), m.PROTOCOL_WORDS)
        self.assertEqual(bot.live_room({}, mk, "down", 0.5, 20), m.PROTOCOL_WORDS)
        self.assertEqual([k for k, _ in notes], ["predict:protocol"], "told once")
        self.assertEqual(m.protocol_skips("原策略"), [(slug.rpartition("-")[0] if slug.rpartition("-")[2].isdigit() else slug, 1)])
        pending = {"market": slug, "side": "up", "maker": True, "price": 0.5, "order": 20.0, "settle": None, "key": "HSI",
                   "live": {"state": "pending", "want": {"shares": 20.0}, "events": [{"at": now}]}}
        self.assertEqual(bot.live_send_block(pending, {}, now), m.PROTOCOL_WORDS)
        self.assertEqual(bot.live_send_block({**pending, "market": slug + "#101"}, {}, now), m.PROTOCOL_WORDS, "a ladder level's: its slug")
        self.assertIn("predict:protocol", L.LiveBot.LIVE_NOTE_MUST)
        self.assertEqual(L.LiveBot.LIVE_NOTE_EVERY["predict:protocol"], 0)
        paper = dataclasses.replace(bot.config, live_mode="off")
        bot.config, real = paper, bot.config
        self.assertEqual(bot.live_room({}, mk, "up", 0.5, 20), "", "paper trading: not this check's")
        bot.config = real
        m.note_protocol(slug, category(slug, "LEGACY"))
        self.assertEqual((bot.live_room({}, mk, "up", 0.5, 20), bot.live_send_block(pending, {}, now)), ("", ""), "back on the legacy protocol")


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(ProtocolTests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    print("PROTOCOL_GUARD_OK")
