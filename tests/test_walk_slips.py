"""1.155.51 (the third walk-through, 36-38): slips and rare moments. A close typed in that no price could be (1e400) was taken: the
probability page's data answered 500, /status and /prob an error, until the right one was typed. BNB sent, /live redeem right after it:
不足 for the rest of the minute the balance had been read in. Binance's time answer six seconds on its way: the clock three seconds off
for ten minutes, every withdrawal at its time with it."""
import asyncio
import datetime as dt
import json
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import live as L

D = m.D
_src = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]  # (its stand-ins, not its checks)
T: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_src, "test_trading_head", "exec"), T)
make_bot, market_json, NOW, WEI = (T[name] for name in ("make_bot", "market_json", "NOW", "WEI"))
MIN = 60_000


class Chat:
    def __init__(self):
        self.sent = []

    async def call(self, *a, **k):
        return True

    async def send(self, chat, thread, text, reply_markup=None, parse_mode=None):
        self.sent.append(text)


def refused(call, *words) -> str:
    try:
        call()
    except ValueError as error:
        text = str(error)
        assert all(w in text for w in words), (words, text)
        return text
    raise AssertionError("taken")


# --- 36: a typed close ------------------------------------------------------------------------------------------------------------
async def typed_close() -> None:
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "SYMBOLS": "UNITREEUSDT,CXMTUSDT"})
    store, tg = m.Store(":memory:"), Chat()
    bot = m.Bot(cfg, store, m.Binance(cfg), tg)
    today = m.beijing_day(bot.market.now_ms() / 1000)

    async def ask(text):
        tg.sent.clear()
        await bot.process_message({"text": text, "chat": {"id": 1}, "from": {"id": 42}, "date": time.time()})
        return tg.sent[-1]

    why = "不像真的价格（只收 0.00000001～100,000,000）；没有保存，核对后再发一次"
    for typed in ("1e400", "1e30", "100000001", "100000000.01", "0.000000009", "1e-30"):
        said = await ask(f"/setexchange UNITREE {typed} CNY")
        assert said.count(why) == 1 and f"UNITREE 价格 {typed} {why}" in said, said
        assert store.get(f"exchange:UNITREEUSDT:{today}") is None, typed
    long = await ask("/setexchange UNITREE " + "9" * 60)
    assert "UNITREE 价格 " + "9" * 23 + "… " + why in long, long
    said = await ask("/setclose UNITREE 1e400")
    assert why in said and store.get(f"manual:UNITREEUSDT:{today}") is None, said
    said = await ask("/setexchange UNITREE 720 CNY\nCXMT 1e400 CNY")  # one bad line: the whole message refused, as ever
    assert f"CXMT 价格 1e400 {why}" in said and store.get(f"exchange:UNITREEUSDT:{today}") is None, said
    for typed, kept in (("100,000,000", "100000000"), ("0.00000001", "1E-8"), ("258,000", "258000"), ("75.5", "75.5")):
        said = await ask(f"/setexchange UNITREE {typed} CNY")
        assert "✅ UNITREEUSDT" in said and store.get(f"exchange:UNITREEUSDT:{today}")["value"] == kept, (typed, said, store.get(f"exchange:UNITREEUSDT:{today}"))
    assert "必须是正的有限数字" in await ask("/setexchange UNITREE 0") and "必须是数字" in await ask("/setexchange UNITREE x")
    # one kept from before this version: not used — the exchange's own close stands, as with none typed
    now = bot.market.now_ms()
    store.put(f"exchange:UNITREEUSDT:{today}", {"value": "1E+400", "valid_date": today, "currency": "CNY"})
    assert bot.reference_for("exchange", "UNITREEUSDT", now) is None
    own = m.Baseline(D("720"), "k", "l", now + 3_600_000, currency="CNY", source="腾讯")
    bot.stocks.closes["UNITREEUSDT"] = own
    assert bot.reference_for("exchange", "UNITREEUSDT", now) is own
    said = refused(lambda: m.manual_baseline(store.get(f"exchange:UNITREEUSDT:{today}"), now, "exchange"), "证券交易所收盘价 1E+400 不像真的价格")
    assert said.endswith("；是以前存的，现在不用它：请用 /setexchange 重新设置"), said  # (it said "没有保存" of one that is)
    assert refused(lambda: m.manual_baseline({"value": "1E-30", "valid_date": today}, now), "手动参考价 1E-30").endswith("请用 /setclose 重新设置")
    store.put(f"exchange:UNITREEUSDT:{today}", {"value": "721", "valid_date": today, "currency": "CNY"})
    assert bot.reference_for("exchange", "UNITREEUSDT", now).value == 721


def card_bot():
    """Two contracts' cards with a quote and odds each, and the Hang Seng's."""
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "SYMBOLS": "UNITREEUSDT,CXMTUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SSE_INDEX": "off"})
    bot = m.Bot(cfg, m.Store(":memory:"), m.Binance(cfg), Chat())
    now = int(dt.datetime(2026, 12, 25, 10, 0, tzinfo=m.BEIJING).timestamp() * 1000)
    bot.market.now_ms = lambda: now
    for symbol, price in (("UNITREEUSDT", "73.5"), ("CXMTUSDT", "8.1")):
        bot.snapshots[symbol] = {"quote": m.Quote(D(price), now - 1000), "baseline": m.Baseline(D(price), "k", "l", now + 3_600_000)}
    bot.contract_odds = lambda symbol, price, at, *a, **k: m.close_odds(symbol, D("100"), D("101"), 0.02, 0.8, dt.date(2026, 12, 25), D("0.01"), "12-24 收盘", "代理", "σ")
    return bot, now


async def one_card_fails() -> None:
    """A card whose figures cannot be written takes its own place in every answer, not the others'."""
    bot, now = card_bot()
    whole, live = bot.odds_payload(), bot.live_payload()
    names = [(x["name"], x["symbol"], x["group"]) for x in whole["items"][:2]]
    assert names == [("宇树 UNITREE", "UNITREEUSDT", "contract"), ("长鑫 CXMT", "CXMTUSDT", "contract")], names
    assert list(whole["items"][0])[:3] == ["name", "symbol", "group"] and whole["items"][0]["effective"] == "101" and "missing" not in whole["items"][0], whole["items"][0]
    status, prob = bot.status("1"), bot.cmd_prob(None).text
    assert status.count("├ 基准") == 2 and prob.count("📍") == 2 and "写不出来" not in status + prob
    good = bot.contract_odds
    bad = m.close_odds("x", D("100"), D("101"), 0.02, 0.8, dt.date(2026, 12, 25), D("0.01"), "12-24 收盘", "代理", "σ")
    object.__setattr__(bad, "effective", D("1e400"))  # (past what quantize can write)
    bot.contract_odds = lambda symbol, *a, **k: bad if symbol == "UNITREEUSDT" else good(symbol, *a, **k)
    payload = bot.odds_payload()
    broken, other = payload["items"][:2]
    assert {k: broken[k] for k in ("name", "symbol", "group")} == dict(name="宇树 UNITREE", symbol="UNITREEUSDT", group="contract") and broken["missing"].startswith("卡片构建失败："), broken
    assert other == whole["items"][1] and len(payload["items"]) == len(whole["items"]) and json.dumps(payload)
    stream = bot.live_payload()
    assert stream["items"][1] == live["items"][1] and list(stream["items"][0]) == ["name", "symbol", "market_id", "missing"], stream["items"][0]
    assert stream["items"][0]["missing"].startswith("卡片构建失败：") and stream["items"][0]["symbol"] == "UNITREEUSDT"
    told = bot.cmd_prob(None).text
    assert "这张卡写不出来（" in told and told.count("📍") == 2 and prob.split("📍")[2] in told, told
    # /status: the row of the card's odds too (here the baseline's own figure)
    bot.odds_row = lambda odds, *a: (_ for _ in ()).throw(ZeroDivisionError("boom")) if odds is bad else "odds"
    told = bot.status("1")
    assert "⚠️ 这张卡写不出来（ZeroDivisionError：boom）" in told and told.count("📍") == 2 and told.count("├ 基准") == 1 and "├ 基准" in told.split("📍")[2] and "仅价格提醒" in told, told
    assert {(row["part"], row["key"], row["name"]) for row in bot.card_faults()} == {
        ("状态", "UNITREEUSDT", "宇树 UNITREE"), ("概率详情", bot.predict_key("宇树 UNITREE｜UNITREEUSDT"), "宇树 UNITREE")}, bot.card_faults()
    # an index's card fails as one, beside a card with nothing to say yet
    bot.odds_items = lambda at: [("恒生指数", bad), ("宇树 UNITREE｜UNITREEUSDT", "等待首次采样")]
    broken, waiting = bot.odds_payload()["items"][:2]
    assert broken["group"] == "index" and broken["symbol"] == "" and broken["missing"].startswith("卡片构建失败：") and waiting["missing"] == "等待首次采样", (broken, waiting)
    assert "概率暂缺：等待首次采样" in bot.cmd_prob(None).text


async def jobs_with_cards() -> None:
    """A kind of long-running card with none listed has no reading job; one card, and it does."""
    bot, _ = card_bot()
    names = lambda: [name for name, _ in bot.reference_jobs()]
    kinds = {"先触市场": "touches", "反超市场": "flips", "市值阶梯": "caps", "价格阶梯": "ranges"}  # (1.155.61: the first touches and the price ladders too: none listed since)
    assert not kinds.keys() & set(names()) and "涨跌市场" in names(), names()
    for name, table in kinds.items():
        setattr(bot, table, {"one": object()})
        assert kinds.keys() & set(names()) == {name}, names()
        setattr(bot, table, {})


# --- 38: Binance's time ------------------------------------------------------------------------------------------------------------
async def slow_clock() -> None:
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"})
    clock = types.SimpleNamespace(mono=5000.0, wall=1_790_000_000.0)  # this machine's; Binance's runs `true` ms ahead of it
    real, m.time = m.time, types.SimpleNamespace(monotonic=lambda: clock.mono, time=lambda: clock.wall)
    trip = {"there": 0, "back": 0, "true": 0}
    asked = []

    def pass_ms(ms):
        clock.mono += ms / 1000
        clock.wall += ms / 1000

    async def get(path, **params):
        asked.append(clock.mono)
        pass_ms(trip["there"])
        stamp = int(clock.wall * 1000) + trip["true"]
        pass_ms(trip["back"])
        return {"serverTime": stamp}
    near = lambda got, want: abs(got - want) <= 2  # (the wall clock is a float of seconds)
    try:
        fresh = lambda: m.Binance(cfg)
        # as ever: the middle of a quick answer
        market = fresh(); market.get = get
        trip.update(there=100, back=300, true=5000)
        await market.sync_clock()
        assert near(market.offset_ms, 4900) and market.clock_checked == clock.mono, market.offset_ms
        clock.mono += 599.9
        await market.sync_clock()
        assert len(asked) == 1, "asked every ten minutes"
        # exactly a second on its way: still quick; its ten minutes over, asked again
        clock.mono += 0.2
        trip.update(there=500, back=500, true=5000)
        await market.sync_clock()
        assert len(asked) == 2 and near(market.offset_ms, 5000) and market.clock_checked == clock.mono
        used = market.offset_ms
        # six seconds on its way back (it set the clock 3 s behind): what was in use stands; asked again 30 s later, not every cycle
        clock.mono += 600
        trip.update(there=100, back=6000)
        await market.sync_clock()
        assert market.offset_ms == used and len(asked) == 3, market.offset_ms
        done = clock.mono
        clock.mono = done + 29.9
        await market.sync_clock()
        assert len(asked) == 3
        clock.mono = done + 30
        trip.update(there=100, back=100)
        await market.sync_clock()
        assert len(asked) == 4 and near(market.offset_ms, 5000) and market.clock_checked == clock.mono, "a quick one: every ten minutes again"
        used = market.offset_ms
        # on its way there: the same
        clock.mono += 600
        trip.update(there=6000, back=100)
        await market.sync_clock()
        assert market.offset_ms == used
        # the first answer of a start a slow one: the machine's own clock, as far as the answer does not say otherwise
        for true, there, back, want in ((0, 100, 6000, 0), (0, 6000, 100, 0), (3000, 100, 6000, 0), (300, 700, 700, 0),
                                        (9000, 100, 6000, 9000 - 6000), (9000, 6000, 100, 9000 - 100), (-9000, 100, 6000, -9000 + 100), (-9000, 6000, 100, -9000 + 6000)):
            market = fresh(); market.get = get
            trip.update(there=there, back=back, true=true)
            await market.sync_clock()
            assert near(market.offset_ms, want) and (want or not market.offset_ms), (true, there, back, market.offset_ms, want)
            assert abs(market.offset_ms - true) <= there + back + 2 and abs(clock.mono - market.clock_checked - 570) < 1e-6, "asked again in 30 s"
        # ...and one that is off is put right only as far as the answer proves it, never past the truth
        for start in range(-20_000, 20_001, 2500):
            market = fresh(); market.get = get
            market.offset_ms = start
            trip.update(there=1500, back=2500, true=1000)
            await market.sync_clock()
            low, high = 1000 - 2500, 1000 + 1500
            assert (market.offset_ms == start) if low <= start <= high else near(market.offset_ms, low if start < low else high), (start, market.offset_ms)
        # an answer that is none, or none at all: an error as ever, the clock as it was
        market = fresh(); market.offset_ms = 7

        async def odd(path, **params):
            pass_ms(3000)
            return {"serverTime": None}
        market.get = odd
        try:
            await market.sync_clock()
        except ValueError as error:
            assert "时间格式异常" in str(error)
        else:
            raise AssertionError("taken")
        assert market.offset_ms == 7 and market.clock_checked == float("-inf")
    finally:
        m.time = real


async def slow_clock_in_a_cycle() -> None:
    """A start whose first time answer is a slow one goes on (it is an answer): the quotes are read, nobody is told of a fault."""
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT"})
    market = m.Binance(cfg)
    market.CLOCK_SLOW_MS = -1  # (every answer is a slow one)

    async def get(path, **params):
        return {"serverTime": int(time.time() * 1000)}
    market.get = get
    bot = m.Bot(cfg, m.Store(":memory:"), market, Chat())
    read = []

    async def prices():
        read.append(1)
        raise m.RemoteError("offline")
    market.prices = prices
    await bot.one_cycle()
    assert read and bot.snapshots["UNITREEUSDT"]["error"] == "offline" and abs(market.offset_ms) < 2000, (read, bot.snapshots)

    async def down(path, **params):
        raise m.RemoteError("HTTP 503")
    market.get, market.clock_checked = down, market.clock_checked - 40  # ...its 30 s over, and the next one fails: the slow one was a sync
    await bot.one_cycle()
    assert len(read) == 2, "within the hour of an answer: the cycle goes on"


# --- 37: BNB that came a moment ago ------------------------------------------------------------------------------------------------
async def topped_up() -> None:
    cond = lambda mid: "0x" + str(mid).rjust(64, "0")
    won = lambda mid: {**market_json(str(mid), status="RESOLVED"), "conditionId": cond(mid),
                       "outcomes": [{**o, "status": "WON" if o["indexSet"] == 1 else "LOST"} for o in market_json(str(mid))["outcomes"]]}
    held = lambda mid: {"id": f"p{mid}", "market": {"id": int(mid), "title": f"window {mid}"}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(10 * WEI)}
    bot = make_bot()
    await bot.live_prepare()
    assert bot.live.ready
    notes: list = []
    bot.live_notify = lambda text, key="", **kw: notes.append((key, text))
    fake, chain = bot.live.api, bot.live.chain
    reads = []
    bnb = chain.bnb_balance

    async def counted(owner=None):
        reads.append(1)
        return await bnb(owner)
    chain.bnb_balance = counted
    low, enough = L.LiveBot.LIVE_REDEEM_MIN_BNB_WEI - 1, L.LiveBot.LIVE_REDEEM_MIN_BNB_WEI
    fake.positions_rows, fake.markets["41"] = [held(41)], won(41)
    chain.bnb = low
    await bot.live.refresh_balance()
    reads.clear()
    assert await bot.live_redeem(NOW) == [] and bot.live_redeem_last["low_gas"] and len(reads) == 1, "low: read again before it counts"
    # the owner sends BNB, then /live redeem, all within the minute the balance was read in
    chain.bnb = enough
    said = await bot.live_redeem(NOW + MIN, manual=True)
    assert len(said) == 1 and "已领取 window 41" in said[0] and not bot.live_redeem_last["low_gas"] and len(reads) == 2, (said, reads)
    assert int(bot.live.balance[1]) == enough, "the page's figure too"
    # enough in a fresh reading: not read again; an old one is, as ever
    fake.positions_rows, fake.markets["42"] = [held(42)], won(42)
    assert len(await bot.live_redeem(NOW + 2 * MIN)) == 1 and len(reads) == 2
    bot.live.balance = (*bot.live.balance[:2], time.time() - bot.LIVE_BALANCE_SECONDS - 1)
    fake.positions_rows, fake.markets["43"] = [held(43)], won(43)
    assert len(await bot.live_redeem(NOW + 3 * MIN)) == 1 and len(reads) == 3
    # low, and the node does not answer: the last reading, a moment old, still counts (不足 — nothing sent)
    fake.positions_rows, fake.markets["44"] = [held(44)], won(44)
    bot.live.balance = (1000 * WEI, low, time.time())

    async def down(owner=None):
        raise m.RemoteError("HTTP 503")
    chain.bnb_balance = down
    assert await bot.live_redeem(NOW + 4 * MIN) == [] and bot.live_redeem_last["low_gas"], bot.live_redeem_last
    # /live redeem check reads its own, writes nothing: no read of the pair for it
    chain.bnb_balance = counted
    kept = bot.live.balance
    await bot.live_redeem_report(NOW + 5 * MIN)
    assert bot.live.balance is kept


async def topped_up_among_many() -> None:
    """The walk-through of 1.155.51: more positions than a round reads. The winners the ⛽ note told of were read last, so read again last of
    all: BNB sent, /live redeem answered "没有可领取的", and they went out rounds later."""
    cond = lambda mid: "0x" + str(mid).rjust(64, "0")
    won = lambda mid: {**market_json(str(mid), status="RESOLVED"), "conditionId": cond(mid),
                       "outcomes": [{**o, "status": "WON" if o["indexSet"] == 1 else "LOST"} for o in market_json(str(mid))["outcomes"]]}
    held = lambda mid: {"id": f"p{mid}", "market": {"id": int(mid), "title": f"window {mid}"}, "outcome": {"name": "Up", "indexSet": 1}, "amount": str(10 * WEI)}
    for how in ("bnb", "gas price", "one out"):
        bot = make_bot()
        await bot.live_prepare()
        notes: list = []
        bot.live_notify = lambda text, key="", **kw: notes.append((key, text))
        fake, chain, most = bot.live.api, bot.live.chain, L.LiveBot.LIVE_REDEEM_READS
        ahead = [str(1000 + i) for i in range(3 * most)]
        fake.markets.update({mid: market_json(mid) for mid in ahead} | {"51": won(51), "52": won(52)})
        fake.positions_rows = [held(51), held(52), *(held(mid) for mid in ahead)]
        read, asked = fake.market, []

        async def market(mid, *a, **k):
            asked.append(str(mid))
            return await read(mid, *a, **k)
        fake.market = market
        low, enough = L.LiveBot.LIVE_REDEEM_MIN_BNB_WEI - 1, L.LiveBot.LIVE_REDEEM_MIN_BNB_WEI
        plain = chain.redeem
        if how == "bnb":
            chain.bnb = low
        elif how == "gas price":
            async def dear(*a, **k):
                raise L.GasPriceHigh("gas 9 gwei，高过上限")
            chain.redeem = dear
        else:  # an earlier redeem still out (its receipt not in yet)
            async def out(now_ms, done, errors, unsent):
                return {}, {"live:redeemed:9:1": {"tx": "0x99", "at": now_ms, "age_ms": 0}}
            sent, bot.live_redeem_sent = bot.live_redeem_sent, out
        await bot.live.refresh_balance()
        bot.live_redeem_soon("51")
        bot.live_redeem_soon("52")
        assert await bot.live_redeem(NOW) == [] and len(asked) == most and asked[:2] == ["51", "52"], (how, asked[:4])
        counts = bot.live_redeem_last["counts"]
        assert counts == {"claimable": 2, "open": most - 2, "unread": 2 * most + 2}, (how, counts)
        # a round more without it: still both of them, not read again, the others' turns as before — named again (their windows' close comes
        # to both strategies), they stand first and take no read of the forty from them
        asked.clear()
        bot.live_redeem_soon("51")
        bot.live_redeem_soon("52")
        assert await bot.live_redeem(NOW + 10 * MIN) == [] and len(asked) == most and not {"51", "52"} & set(asked), (how, asked[:4])
        assert bot.live_redeem_last["counts"] == counts | {"open": most, "unread": 2 * most}, (how, bot.live_redeem_last)
        assert [text for key, text in notes if key == "redeem:gas" and "，2 个已结算的持仓（约 $20.00）等着领取" in text] if how == "bnb" else True, notes
        report = await bot.live_redeem_report(NOW + 11 * MIN)  # (the check's reads go to the others as well)
        assert "可领取：\n  · window 51 / Up 10 份，约 $10.00\n  · window 52 / Up 10 份，约 $10.00\n" in report, (how, report)
        # it is there: collected at once, by /live redeem and by the next round alike
        chain.bnb, chain.redeem = enough, plain
        if how == "one out":
            bot.live_redeem_sent = sent
        asked.clear()
        said = await bot.live_redeem(NOW + 12 * MIN, manual=how == "bnb")
        assert len(said) == 2 and len(asked) == most and not {"51", "52"} & set(asked), (how, said, asked[:4])
        assert [bot.store.get(f"live:redeemed:{mid}:1") is not None for mid in (51, 52)] == [True, True] and bot.live_redeem_known == {}
        # ...and nothing kept of one that is not left for such a cause: a redeem that failed waits, its market read again in its turn
        fake.markets["53"], fake.positions_rows = won(53), [held(53)]

        async def refused(*a, **k):
            raise L.TxNotSent("execution reverted")
        chain.redeem = refused
        assert await bot.live_redeem(NOW + 20 * MIN) == [] and bot.live_redeem_last["counts"] == {"failed": 1} and bot.live_redeem_known == {}, (how, bot.live_redeem_last)


async def named_by_its_card() -> None:
    """The walk-through of 1.155.51: "💵 已领取 ↓ $66,000 No 109.065 份" — of which card? Predict titles a level of a price ladder so, and
    no more; the bot's own messages say "BTC 2027前价格 ↓ $66k"."""
    assert m.RANGE_MARKETS == () and [s.name for s in m.RANGE_SETTLED] == ["BTC 2027前价格", "ZEC 2027前价格"]
    card = m.RANGE_SETTLED[0]  # 1.155.61: over and off the page — what is still held on it keeps its card's name (as it did while it was listed)
    level = {"id": 71, "title": "↓ $66,000", "question": "Will BTC hit $66,000 before 2027?", "categorySlug": card.slug}
    other = {"id": 72, "title": "$20M", "question": "Will it raise $20M?", "categorySlug": "some-other-ladder"}
    for market, said in ((level, f"{card.name} ↓ $66,000"), (other, "Will it raise $20M?"), ({**other, "categorySlug": None}, "Will it raise $20M?"),
                         ({**level, "title": ""}, "Will BTC hit $66,000 before 2027?"), ({"title": "恒生指数 12-25", "question": "HSI up?"}, "恒生指数 12-25"),
                         ({"title": " BTC 5分涨跌 13:00–13:05 "}, "BTC 5分涨跌 13:00–13:05"), ({"question": "Up?"}, "Up?"), ({}, ""), ({"title": None, "question": None}, "")):
        assert L.market_said(market) == said, (market, L.market_said(market))
    named = f"{card.name} ↓ $66,000"
    bot = make_bot()
    await bot.live_prepare()
    notes: list = []
    bot.live_notify = lambda text, key="", **kw: notes.append(text)
    won = {**market_json("71", status="RESOLVED"), "conditionId": "0x" + "71".rjust(64, "0"),
           "outcomes": [{**o, "status": "WON" if o["indexSet"] == 1 else "LOST"} for o in market_json("71")["outcomes"]]}
    bot.live.api.markets.update({"71": won, "72": market_json("72")})
    up = lambda market, amount: {"id": f"p{market['id']}", "market": market, "outcome": {"name": "Yes", "indexSet": 1, "onChainId": str(9000 + market["id"])}, "amount": str(amount * WEI)}
    bot.live.api.positions_rows = rows = [up(level, 10), up(other, 5)]
    report = await bot.live_redeem_report(NOW)
    assert f"  · {named} / Yes 10 份，约 $10.00" in report and "  · Will it raise $20M? / Yes 5 份" in report, report
    text = bot.positions_text(rows, NOW)
    assert f"{named}｜Yes 10 份" in text and "Will it raise $20M?｜Yes 5 份" in text, text
    fills = await bot.live_fills_report(NOW)
    assert f"{named} / Yes" in fills and "Will it raise $20M? / Yes" in fills, fills
    bot.live.api.positions_rows = [*rows, {**up({**level, "id": 73}, 1), "amount": "some"}]  # (one whose shares no one can read)
    report = await bot.live_redeem_report(NOW)
    assert f"  · {named} / Yes 0 份：持仓的份数（amount）读不懂" in report, report
    bot.live.api.positions_rows = rows
    bot.live_positions = (rows, NOW)
    assert [h["name"] for h in bot.live_unrecorded_positions()] == [f"{named} / Yes", "Will it raise $20M? / Yes"], bot.live_unrecorded_positions()
    done = await bot.live_redeem(NOW, manual=True)
    assert len(done) == 1 and done[0].startswith(f"💵 已领取 {named} Yes 10 份") and done[0] in notes, (done, notes)
    assert bot.store.get("live:redeemed:71:1")["title"] == named, bot.store.get("live:redeemed:71:1")


async def main() -> None:
    for check in (typed_close, one_card_fails, jobs_with_cards, slow_clock, slow_clock_in_a_cycle, topped_up, topped_up_among_many, named_by_its_card):
        await check()
        print("ok", check.__name__)
    print("WALK_SLIPS_OK")


if __name__ == "__main__":
    asyncio.run(main())
