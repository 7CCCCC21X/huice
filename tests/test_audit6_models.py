"""1.155.10 — two outside audits (12-04) of the feeds, the cards' odds, local settlement, calendars and calibration; what holds:

- B P1-08 (HSI): while the HSI futures are shut a still etnet page does not pass for the close — a finished session's block is
  dated by when the bot saw its figures last change, and the quote must have been current when that session ended
  (futures_problem / futures_hold / futures_stale); hsi_odds refuses a quote from before the anchor's close;
- B P1-08 (stocks): a stock card after its close without a live trade from the close is refused (contract_odds), and
  edge_observe skips markets whose end has passed;
- B P1-09: a backup source never replaces a newer held quote that is still current; Binance's trade age is tracked apart from
  the stream row's (stale trades read REST once); the Hyperliquid push stream reconnects on data silence or a subscription error;
- A §4(b): the Tencent Composite keeps its seconds;
- A R07: a push stamped well before the last applied one is not applied; a lagging stream stops counting as live;
- A R11: touch / range local settlement with missing bars is ambiguous, never "no touch";
- A R12: a 15-minute round is pre-settled only when the end is on the same side of the start candle and the line used;
- A §4: a 15-minute title is checked on its end minute and date too;
- B P2-09 / A §4: crossed books are never quoted, marked or shown as opportunities; σ calibrations skip warn rows;
- B P2-10: the ambiguous fall-back 1am, et_wall_ms on switch days, "by February" in a leap year / 2027, US and CME calendar ends;
- A §4: one market's empty holiday table is warned about by name ("none" = no holidays);
- A §4 (b10 4a): taker_cap / book_edges / taker_quote net of the fee on held shares;
- A §4 (b10 5): calibration_report weights rows by their target day;
- B P3-03: strike_seen pruned; push_index checked on the spot-window path.

Run: python tests/test_audit6_models.py
"""
import asyncio
import contextlib
import dataclasses
import datetime as dt
import math
import pathlib
import sys
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import retired
retired.november()  # 1.155.51: the long-running cards over since are off main's tables; this suite's bots list them

D = m.D


# --- B P1-08 (HSI): the after-hours HSI card while the futures are shut -------------------------------------------------------

def bj(y, mo, d, h, mi, s=0):
    return int(dt.datetime(y, mo, d, h, mi, s, tzinfo=m.BEIJING).timestamp() * 1000)


HSI_FEED = {"page": b"", "cfd": None}

HSI_NIGHT = """<div><h3>恒生指數期貨(10/2026)</h3><span>日市</span><div>&#9650;24,610 +90 (+0.37%) 高水15</div>
<div>最高: 24,650 最低: 24,500 前收市: 24,520 開市: 24,530</div></div>
<div><h3>恒生指數期貨(10/2026)</h3><span>夜市</span><div>&#9650;{last:,} +{chg} (+0.96%) 高水20</div>
<div>最高: 24,900 最低: 24,600 前收市: 24,610 開市: 24,615</div></div>
<div>恒生指數現貨 &#9650;24,595.00 +84.91 (+0.35%) 前收市: 24,510.09 開市: 24,520</div>"""
HSI_DAY = """<div><h3>恒生指數期貨(10/2026)</h3><span>日市</span><div>&#9650;{last:,} +80 (+0.33%) 高水5</div>
<div>最高: 24,650 最低: 24,500 前收市: 24,520 開市: 24,530</div></div>
<div>恒生指數現貨 &#9650;24,595.00 +84.91 (+0.35%) 前收市: 24,510.09 開市: 24,520</div>"""


def hsi_night(last):
    return HSI_NIGHT.format(last=last, chg=last - 24610).encode()


def hsi_day(last):
    return HSI_DAY.format(last=last).encode()


def hsi_cfd(last, when, day):
    return f'var hq_str_hf_HSI="{last},,{last},{last},24900,24400,{when},24520,24530,0,0,0,{day},恒生指数期货,1";'.encode("gbk")


async def hsi_get(url, timeout=15, headers=None):
    if "etnet" in url:
        return HSI_FEED["page"]
    if "hf_HSI" in url and HSI_FEED.get("cfd"):
        return HSI_FEED["cfd"]
    raise m.RemoteError("HTTP 502")  # Eastmoney (off in production) and, unless set, the Sina CFD down


class Clock:
    now = 0

    def now_ms(self):
        return self.now


def hsi_bot(close_ms, close_day, anchor=True):
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "STATE_DB": ":memory:",
                             "QUOTE_JUMP_PERCENT": "off"})  # (its futures step 0.8% in two seconds: test_quote_jump has that)
    store = m.Store(":memory:")
    if anchor:  # the exact 16:10 prints, recorded that afternoon (HKEX contract 24,600; Sina CFD 24,603.5)
        store.put("anchor:HSI", [close_ms, "24600", "16:10 现货收市时", "10/2026", close_ms + 3_000, close_ms + 3_000])
        store.put("anchor:HSI:cfd", [close_ms, "24603.5", "16:10 现货收市时", "", close_ms + 3_000, close_ms + 3_000])
    bot = m.Bot(cfg, store, Clock(), None)
    bot.hsi_daily.daily = {close_day: D("24595.00")}

    async def details(mid):
        return {"outcomes": ["Up", "Down"], "status": "REGISTERED", "resolved": None}
    bot.predict.market_details = details
    return bot


async def hsi_look(bot, now, trade=False):
    """One refresh at ``now``: (odds, the market's hold, the trades made at this look — 涨 offered at 55¢ × 300)."""
    bot.market.now = now
    await bot.hsi.refresh(now, force=True)
    for q in {id(q): q for q in (bot.hsi.quote, *bot.hsi.families.values()) if q is not None}.values():
        bot.note_hsi_close_print(q)
    odds = bot.hsi_odds(now)
    if not isinstance(odds, m.CloseOdds):
        return odds, None, []
    slug = m.predict_slug(bot.config.predict_slugs["HSI"], odds.target)
    bot.predict.books["HSI"] = m.PredictBook("HSI", slug, "902", "t", ((D("0.50"), D("100")),), ((D("0.55"), D("300")),), now)
    (mk,) = [x for x in bot.sim_markets(now) if x.key == "HSI"]
    trades = []
    if trade:
        before = set(bot.sim_trades())
        bot.sim_ran = -1e9
        await bot.sim_step(now)
        trades = sorted((t["label"], t["status"], t["shares"]) for k, t in bot.sim_trades().items() if k not in before)
    return odds, mk.hold, trades


async def hsi_shut() -> None:
    real_get, real_health = m.http_get, m.SOURCE_HEALTH
    m.http_get, m.SOURCE_HEALTH = hsi_get, m.SourceHealth()
    try:
        # S1: the night block last changes at 02:35, then stands still: refused from 03:00 (before: bought at 03:00:01)
        HSI_FEED["cfd"] = None
        bot = hsi_bot(bj(2026, 9, 23, 16, 10), dt.date(2026, 9, 23))
        HSI_FEED["page"] = hsi_night(24840)
        await hsi_look(bot, bj(2026, 9, 24, 2, 34, 58))
        HSI_FEED["page"] = hsi_night(24846)
        await hsi_look(bot, bj(2026, 9, 24, 2, 35))
        for at in (bj(2026, 9, 24, 3, 0, 1), bj(2026, 9, 24, 8, 0)):
            odds, _, trades = await hsi_look(bot, at, trade=True)
            assert odds == "恒指期货报价停在 09-24 02:35，到 09-24 03:00 收市时已超 10 分钟未更新，暂不输出新概率", odds
        assert bot.hsi.quote.quoted_ms == bj(2026, 9, 24, 2, 35), m.stamp(bot.hsi.quote.quoted_ms)  # the bot's sighting
        # S2: Friday night frozen at Sat 02:35: refused through the weekend (before: bought Sat 10:00)
        bot = hsi_bot(bj(2026, 10, 9, 16, 10), dt.date(2026, 10, 9))
        HSI_FEED["page"] = hsi_night(24840)
        await hsi_look(bot, bj(2026, 10, 10, 2, 34, 58))
        HSI_FEED["page"] = hsi_night(24846)
        await hsi_look(bot, bj(2026, 10, 10, 2, 35))
        for at in (bj(2026, 10, 10, 10, 0), bj(2026, 10, 11, 20, 0)):
            odds, _, trades = await hsi_look(bot, at, trade=True)
            assert isinstance(odds, str) and "到 10-10 03:00 收市时已超 10 分钟未更新" in odds and trades == [], (odds, trades)
        # S3: the day block stands still from 16:22: held in the 16:30-17:00 break (before: bought at 16:30:01)
        bot = hsi_bot(bj(2026, 9, 23, 16, 10), dt.date(2026, 9, 23))
        HSI_FEED["page"] = hsi_day(24640)
        await hsi_look(bot, bj(2026, 9, 23, 16, 21, 58))
        HSI_FEED["page"] = hsi_day(24846)
        await hsi_look(bot, bj(2026, 9, 23, 16, 22))
        stuck = "恒指期货报价停在 09-23 16:22，到 09-23 16:30 收市时已超 3 分钟未更新"
        for at in (bj(2026, 9, 23, 16, 30, 1), bj(2026, 9, 23, 16, 59, 59)):
            odds, hold, trades = await hsi_look(bot, at, trade=True)
            assert isinstance(odds, m.CloseOdds) and odds.warn == odds.stale == hold == stuck and trades == [], (odds, hold, trades)
        # from 17:00 the night session trades (1.155.11: HKEX opens it at 17:00 since 2026-07-20, not 17:15): a 16:22 print is
        # refused outright, as in any session
        odds, hold, trades = await hsi_look(bot, bj(2026, 9, 23, 17, 0), trade=True)
        assert odds == "恒指期货报价停在 09-23 16:22，已超 10 分钟未更新，暂不输出新概率" and trades == [], (odds, hold, trades)
        # S4 (report B's literal case, no anchor recorded, one source frozen since 15:35): still nothing traded at 16:30:01 —
        # refused now (it was 55 minutes old when the session ended), held as approximate before
        bot = hsi_bot(bj(2026, 9, 23, 16, 10), dt.date(2026, 9, 23), anchor=False)
        HSI_FEED["page"] = hsi_day(24640)
        await hsi_look(bot, bj(2026, 9, 23, 15, 34, 58))
        HSI_FEED["page"] = hsi_day(24700)
        await hsi_look(bot, bj(2026, 9, 23, 15, 35))
        odds, _, _ = await hsi_look(bot, bj(2026, 9, 23, 16, 10, 3))
        assert isinstance(odds, str) and "已超 10 分钟未更新" in odds and bot.store.get("anchor:HSI") is None, odds
        odds, hold, trades = await hsi_look(bot, bj(2026, 9, 23, 16, 30, 1), trade=True)
        assert isinstance(odds, str) and "到 09-23 16:30 收市时已超 10 分钟未更新" in odds and trades == [], (odds, trades)
        # S5 (production sources): etnet freezes at 23:00, the Sina CFD stays live: at 03:00:01 the CFD prices the card, not
        # etnet's 4-hour-old figure (before: etnet's 24,846 took over, fair 0.778, 300 涨 bought at 55.9¢)
        bot = hsi_bot(bj(2026, 9, 23, 16, 10), dt.date(2026, 9, 23))
        HSI_FEED["page"], HSI_FEED["cfd"] = hsi_night(24840), hsi_cfd("24843.5", "22:59:58", "2026-09-23")
        await hsi_look(bot, bj(2026, 9, 23, 22, 59, 58))
        HSI_FEED["page"], HSI_FEED["cfd"] = hsi_night(24846), hsi_cfd("24849.5", "23:00:00", "2026-09-23")
        await hsi_look(bot, bj(2026, 9, 23, 23, 0))
        HSI_FEED["cfd"] = hsi_cfd("24650.5", "02:59:58", "2026-09-24")
        await hsi_look(bot, bj(2026, 9, 24, 2, 59, 59))
        odds, hold, trades = await hsi_look(bot, bj(2026, 9, 24, 3, 0, 1), trade=True)
        assert isinstance(odds, m.CloseOdds) and "新浪CFD 24,650.5" in odds.proxy_note and 0.54 < odds.fair_up < 0.57, odds
        assert trades == [] and bot.hsi.quote.source == "新浪CFD", (trades, bot.hsi.quote)
        # control: a page that kept moving until 02:59:58 prices normally at 03:00:01 (dated 02:59:58, current at 03:00)
        HSI_FEED["cfd"] = None
        bot = hsi_bot(bj(2026, 9, 23, 16, 10), dt.date(2026, 9, 23))
        HSI_FEED["page"] = hsi_night(24840)
        await hsi_look(bot, bj(2026, 9, 24, 2, 59, 56))
        HSI_FEED["page"] = hsi_night(24846)
        await hsi_look(bot, bj(2026, 9, 24, 2, 59, 58))
        odds, hold, trades = await hsi_look(bot, bj(2026, 9, 24, 3, 0, 1), trade=True)
        assert isinstance(odds, m.CloseOdds) and not odds.warn and not odds.stale and not hold, (odds, hold)
        assert 0.77 < odds.fair_up < 0.79 and trades == [("吃涨", "filled", 300.0)], (odds.fair_up, trades)
        assert bot.hsi.quote.quoted_ms == bj(2026, 9, 24, 2, 59, 58), m.stamp(bot.hsi.quote.quoted_ms)
        # a restart while shut: no sighting from the session, the calendar's end stands (as before)
        bot2 = hsi_bot(bj(2026, 9, 23, 16, 10), dt.date(2026, 9, 23))
        odds, hold, _ = await hsi_look(bot2, bj(2026, 9, 24, 8, 0))
        assert bot2.hsi.quote.quoted_ms == bj(2026, 9, 24, 3, 0) and isinstance(odds, m.CloseOdds) and not hold, (odds, hold)
        # hsi_odds: a quote from before the anchor's close is no move since it (a timed source standing, e.g. at 16:12)
        q = m.FuturesQuote("恒指期货(10/2026)日市", D("24700"), D("24520"), None, None, None, bj(2026, 9, 23, 16, 5), "东方财富",
                           D("24595"), "东方财富", D("24510.09"), session="日市", fetched_ms=bj(2026, 9, 23, 16, 12))
        bot3 = hsi_bot(bj(2026, 9, 23, 16, 10), dt.date(2026, 9, 23))
        bot3.hsi.quote, bot3.hsi.families = q, {}
        odds = bot3.hsi_odds(bj(2026, 9, 23, 16, 12))
        assert odds == "恒指期货报价停在 09-23 16:05，早于 09-23 16:10 现货收市（期货锚点），暂不输出概率", odds
        bot3.hsi.quote = dataclasses.replace(q, quoted_ms=bj(2026, 9, 23, 16, 9, 30))  # the anchor's own minute: stands
        assert isinstance(bot3.hsi_odds(bj(2026, 9, 23, 16, 12)), m.CloseOdds)
    finally:
        m.http_get, m.SOURCE_HEALTH = real_get, real_health


# --- B P1-08 (stocks): a stock card in the quarter hour after its close, its own feed down --------------------------------

def stock_after_close() -> None:
    tz8 = dt.timezone(dt.timedelta(hours=8))

    def at(h, mi, s=0):
        return int(dt.datetime(2026, 9, 28, h, mi, s, tzinfo=tz8).timestamp() * 1000)

    class Market(m.Binance):
        def __init__(self, c):
            super().__init__(c)
            self.now = at(15, 5)

        def now_ms(self):
            return self.now

    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "PROB_VOL": "UNITREEUSDT=3.5"})
    bot = m.Bot(cfg, m.Store(":memory:"), Market(cfg), None)
    sh = m.STOCK_MARKETS["sh"]
    # Friday 09-25's close 76.50 is the reference; Binance's contract was 10.60 at that close. Monday 09-28, Binance +1.9%
    bot.stocks.closes["UNITREEUSDT"] = m.StockMarket.baseline(m.StockTicker("sh", "688836"), sh, "腾讯", dt.date(2026, 9, 25), D("76.50"))
    bot.anchors["UNITREEUSDT"] = (int(dt.datetime(2026, 9, 25, 15, 0, tzinfo=tz8).timestamp() * 1000), D("10.60"))
    bot.stocks.live_errors["UNITREEUSDT"] = "腾讯: HTTP 502；新浪: HTTP 502"
    odds = bot.contract_odds("UNITREEUSDT", D("10.80"), at(14, 40))  # in session the proxy stands in, as before
    assert isinstance(odds, m.CloseOdds) and abs(odds.fair_up - 0.9678) < 0.001 and "暂用币安" in odds.proxy_note, odds
    for t in (at(15, 5), at(15, 14)):  # before: 100¢, no warning
        odds = bot.contract_odds("UNITREEUSDT", D("10.80"), t)
        assert odds == "09-28 已收盘，收盘价还没读到（现货行情未取得（腾讯: HTTP 502；新浪: HTTP 502））；暂不输出概率", odds
    assert "日 K 未出" in bot.contract_odds("UNITREEUSDT", D("10.80"), at(15, 16))  # the close is final: as before
    # a live trade from the closing auction (15:00) still prices the card, from the stock itself
    bot.stocks.live_errors.pop("UNITREEUSDT", None)
    rec = (f'v_sh688836="1~宇树科技~688836~77.10~76.50~75.20~' + "~".join(["0"] * 24) + '~20260928150000~x";').encode("gbk")
    q = m.parse_stock_live("腾讯", "sh", rec, 0)
    bot.stocks.live["UNITREEUSDT"] = dataclasses.replace(q, fetched_ms=at(15, 5))
    odds = bot.contract_odds("UNITREEUSDT", D("10.80"), at(15, 5))
    assert isinstance(odds, m.CloseOdds) and "盘中直接用现货" in odds.proxy_note and odds.fair_up > 0.9, odds
    # a trade from before the closing auction (14:52, still current by the feed's clock at 15:00:40): refused
    old = m.parse_stock_live("腾讯", "sh", rec.replace(b"20260928150000", b"20260928145200"), 0)
    bot.stocks.live["UNITREEUSDT"] = dataclasses.replace(old, fetched_ms=at(15, 0, 40))
    odds = bot.contract_odds("UNITREEUSDT", D("10.80"), at(15, 0, 40))
    assert odds == "09-28 已收盘，收盘价还没读到（最后一笔 09-28 14:52 早于收盘竞价）；暂不输出概率", odds


def edge_observe_gates() -> None:
    """A market whose end has passed, or a crossed book, raises no 新机会 however long its edge stands."""
    now = bj(2026, 9, 28, 15, 5)
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"})
    bot = m.Bot(cfg, m.Store(":memory:"), Clock(), None)

    def market(settle, bids=((D("0.40"), D("100")),), asks=((D("0.45"), D("300")),)):
        book = m.PredictBook("UNITREEUSDT", "unitree-up", "77", "t", bids, asks, now + 10 * 60_000)
        return m.SimMarket("unitree-up", "宇树科技", "close", "UNITREEUSDT", 0.99, book, 0.10, "", ("涨", "跌"), settle)

    def alerts(mk):
        state = {}
        for t in range(0, 5 * 60_000, 30_000):
            bot.edge_observe(state, mk.market, mk, bot.edge_costs(), 0.10, now + t)
        return (state.get(mk.market) or {}).get("alert")

    assert alerts(market({"close_ms": now + 3600_000})) is not None  # control: an open market's edge is announced
    assert alerts(market({"close_ms": now - 60_000})) is None        # its end passed: the result is pending, nothing to buy
    crossed = market({"close_ms": now + 3600_000}, bids=((D("0.47"), D("100")),), asks=((D("0.45"), D("300")),))
    assert alerts(crossed) is None
    # the review after the merge: a 新机会 announced, then nothing suggested — a crossed snapshot halfway through the confirm time
    # restarts nothing (it reset the wait: the 建议失效 a confirm time later still); and past the market's end the side announced
    # gets its 建议失效 (nothing moved there: it never did)
    confirm = bot.config.edge_alert_confirm * 1000
    for after_end in (False, True):
        state, t = {}, 0
        live = market({"close_ms": now + 10 * 60_000})
        while not (state.get(live.market) or {}).get("alert"):
            bot.edge_observe(state, live.market, live, bot.edge_costs(), 0.10, now + t)
            t += 30_000
        assert state[live.market]["alert"]["kind"] == "appear" and state[live.market]["told"] == "up", state[live.market]
        t0 = now + (10 * 60_000 if after_end else t)
        if after_end:  # the same book, the market over
            seq = [(live, t0), (live, t0 + confirm)]
        else:
            gone = market({"close_ms": now + 10 * 60_000}, bids=((D("0.94"), D("100")),), asks=((D("0.95"), D("300")),))  # nothing suggested any more
            torn = market({"close_ms": now + 10 * 60_000}, bids=((D("0.47"), D("100")),), asks=((D("0.45"), D("300")),))
            seq = [(gone, t0), (torn, t0 + confirm // 2), (gone, t0 + confirm)]
        for mk, at in seq:
            bot.edge_observe(state, mk.market, mk, bot.edge_costs(), 0.10, at)
        assert state[live.market]["alert"]["kind"] == "gone" and state[live.market]["told"] is None, (after_end, state[live.market])


# --- B P1-09: a backup source's older print, a Hyperliquid REST answer over a push, Binance's trades, the HL stream's pongs ----

KST = dt.timezone(dt.timedelta(hours=9))


def kr(mo, d, h, mi, s=0):
    return int(dt.datetime(2026, mo, d, h, mi, s, tzinfo=KST).timestamp() * 1000)


def naver(close, change, at_ms, status="OPEN"):
    import json
    when = dt.datetime.fromtimestamp(at_ms / 1000, KST)
    return json.dumps({"datas": [{"closePrice": close, "compareToPreviousClosePrice": change, "compareToPreviousPrice": {"code": "5"},
                                  "fluctuationsRatio": "-3.0", "marketStatus": status, "localTradedAt": when.isoformat()}]}).encode()


def znb(last, prev, at_ms):
    when = dt.datetime.fromtimestamp(at_ms / 1000, m.BEIJING)
    change = D(last) - D(prev)
    return (f'var hq_str_znb_KOSPI="首尔综合指数,{D(last):.4f},{change:.2f},{change / D(prev) * 100:.2f},2:27 AM,1759127220,'
            f'{when:%Y-%m-%d},{when:%H:%M:%S},{D(prev) + 10:.4f},{D(prev):.4f},{D(last) + 20:.4f},{D(last) - 20:.4f},0";\n').encode("gbk")


def tencent_sse(last, when):  # v_sh000001: [2] code, [3] last, [4] prev, [5] open, [30] yyyymmddHHMMSS
    return ('v_sh000001="1~上证指数~000001~' + last + '~3900.00~3901.00~' + "~".join(["0"] * 24) + f'~{when}~x";').encode("gbk")


def sina_sse(last, day, clock):
    return (f'var hq_str_sh000001="上证指数,3901.00,3900.00,{last},' + ",".join(["0"] * 26) + f',{day},{clock},00";').encode("gbk")


def tencent_stock(code, cur, prev, when):
    return (f'v_{code}="1~宇树科技~688836~{cur}~{prev}~75.20~' + "~".join(["0"] * 24) + f'~{when}~x";').encode("gbk")


def sina_stock(cur, prev, day, clock):
    return (f'var hq_str_sh688836="宇树科技,75.20,{prev},{cur},' + ",".join(["0"] * 26) + f',{day},{clock},00";').encode("gbk")


def eastmoney_a50(last, at_ms):
    import json
    return json.dumps({"data": {"f43": last, "f44": last, "f45": last, "f46": last, "f57": "CN00Y", "f58": "A50期货",
                                "f60": "13000", "f86": at_ms // 1000}}).encode()


def sina_a50(last, day, clock):
    return f'var hq_str_hf_CHA50CFD="{last},,{last},{last},13100,12900,{clock},13000,13010,0,0,0,{day},富时中国A50指数,1";'.encode("gbk")


ANSWERS: dict = {}


async def answers_get(url, timeout=15, headers=None):
    for part, answer in ANSWERS.items():
        if part in url:
            if isinstance(answer, Exception):
                raise answer
            return answer
    raise m.RemoteError("offline")


async def backups_keep_newer() -> None:
    real_get = m.http_get
    m.http_get = answers_get
    try:
        # KOSPI: Naver 13:08:39, then a round Naver misses: Sina's 13:08:31 is current but older — the card keeps 13:08:39
        m.SOURCE_HEALTH.hosts.clear()
        k = m.KospiIndex(True)
        told = []
        k.on_quote = lambda: told.append(k.quote.quoted_ms)
        now = kr(12, 4, 13, 8, 40)
        ANSWERS.clear()
        ANSWERS.update({"index/KOSPI": naver("5,351.20", "167.07", now - 1000), "index/KPI200": naver("790.00", "20.00", now - 1000),
                        "znb_KOSPI": znb("5340.00", "5518.27", now - 9_000)})
        await k.refresh(now, force=True)
        assert k.quote.source == "Naver" and k.quote.quoted_ms == now - 1000, k.quote
        ANSWERS["index/KOSPI"] = m.RemoteError("HTTP 503")
        await k.refresh(now + 1000, force=True)
        assert k.quote.source == "Naver" and k.quote.quoted_ms == now - 1000 and not k.error, (k.quote, k.error)  # before: Sina 13:08:31
        assert told == [now - 1000, now - 1000], told
        # ...and a newer current answer of the backup is taken, as before
        ANSWERS["znb_KOSPI"] = znb("5345.00", "5518.27", now + 60_000)
        await k.refresh(now + 62_000, force=True)
        assert k.quote.source == "新浪" and k.quote.quoted_ms == now + 60_000, k.quote
        # the Composite: Tencent 10:01:25, then a round it misses: Sina's 09:59:55 does not replace it
        m.SOURCE_HEALTH.hosts.clear()
        cn = m.CnIndex(True)
        now = bj(2026, 12, 4, 10, 1, 30)
        ANSWERS.clear()
        ANSWERS.update({"q=sh000001": tencent_sse("3950.00", "20261204100125"), "list=sh000001": sina_sse("3940.00", "2026-12-04", "09:59:55")})
        await cn.refresh(now, force=True)
        assert cn.quote.source == "腾讯" and cn.quote.quoted_ms == bj(2026, 12, 4, 10, 1, 25), m.stamp(cn.quote.quoted_ms)  # A §4(b): seconds
        ANSWERS["q=sh000001"] = m.RemoteError("HTTP 502")
        await cn.refresh(now + 1000, force=True)
        assert cn.quote.source == "腾讯" and cn.quote.last == D("3950.00") and not cn.error, (cn.quote, cn.error)  # before: Sina 09:59:55
        # its A50 twin: Eastmoney's 20:00:05, then a round it misses: its K line's 20:00 (same family, older) does not replace it
        now = bj(2026, 12, 3, 20, 0, 10)
        a50_at = bj(2026, 12, 3, 20, 0, 5)
        ANSWERS.clear()
        ANSWERS.update({"secid=104.CN00Y&klt=1": m.RemoteError("HTTP 502"), "104.CN00Y": eastmoney_a50("13050", a50_at),
                        "q=sh000001": tencent_sse("3950.00", "20261203150000"), "CHA50CFD": sina_a50("13020", "2026-12-03", "20:00:09")})
        m.SOURCE_HEALTH.hosts.clear()
        cn = m.CnIndex(True)
        await cn.refresh(now, force=True)
        assert cn.a50.source == "东方财富" and cn.a50.quoted_ms == a50_at, cn.a50
        import json
        ANSWERS["104.CN00Y"] = m.RemoteError("HTTP 502")
        ANSWERS["secid=104.CN00Y&klt=1"] = json.dumps({"data": {"code": "CN00Y", "klines": ["2026-12-03 20:00,13040,13040"]}}).encode()
        await cn.refresh(now + 1000, force=True)
        assert cn.a50.source == "东方财富" and cn.a50.quoted_ms == a50_at and not cn.a50_error, (cn.a50, cn.a50_error)
        # another family (the Sina CFD, newer by its clock) never stands in for the contract that answers again: as before
        ANSWERS["104.CN00Y"] = eastmoney_a50("13060", a50_at + 3000)
        cn.a50 = m.dataclasses.replace(cn.a50, source="新浪CFD", quoted_ms=a50_at + 4000)
        await cn.refresh(now + 2000, force=True)
        assert cn.a50.source == "东方财富" and cn.a50.last == D("13060"), cn.a50
        # a stock: Tencent 10:00:05, then a round it misses: Sina's 09:58:00 is not served as current
        m.SOURCE_HEALTH.hosts.clear()
        cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT"})
        sm = m.StockMarket(cfg)
        now = bj(2026, 9, 28, 10, 0, 6)
        ANSWERS.clear()
        ANSWERS.update({"gtimg": tencent_stock("sh688836", "78.00", "76.50", "20260928100005"),
                        "sinajs": sina_stock("77.10", "76.50", "2026-09-28", "09:58:00")})
        await sm.refresh_live(now, force=True)
        assert sm.live["UNITREEUSDT"].source == "腾讯"
        ANSWERS["gtimg"] = m.RemoteError("HTTP 502")
        await sm.refresh_live(now + 1000, force=True)
        q = sm.live["UNITREEUSDT"]
        assert q.source == "腾讯" and q.last == D("78.00") and sm.live_quote("UNITREEUSDT", now + 1000)[0] is q, q  # before: Sina 77.10
        await sm.refresh_live(now + 11 * 60_000, force=True)  # the held one too old by then: the answer stands, as before
        assert sm.live["UNITREEUSDT"].source == "新浪"
    finally:
        m.http_get = real_get
        m.SOURCE_HEALTH.hosts.clear()

    # A §4(b): Tencent's Composite keeps its seconds; a minutes-only stamp is still read
    assert m.parse_cn_index("腾讯", tencent_sse("3950.00", "20261204145959"), 0).quoted_ms == bj(2026, 12, 4, 14, 59, 59)
    assert m.parse_cn_index("腾讯", tencent_sse("3950.00", "202612041459"), 0).quoted_ms == bj(2026, 12, 4, 14, 59)

    # Hyperliquid: a REST answer landing after a newer push does not put the server's earlier state back
    hl = m.Hyperliquid({"KR200": ("xyz", "KR200")})
    pushed = {}

    async def slow_json(url, payload=None, timeout=15, headers=None):
        body = [{"universe": [{"name": "xyz:KR200"}]}, [{"markPx": "790.00"}]]  # the server's state as it answered
        await asyncio.sleep(0.02)
        pushed["q"] = m.HlQuote("xyz:KR200", D("790.50"), None, None, None, None, int(time.time() * 1000))
        hl.quotes["KR200"] = pushed["q"]  # meanwhile the stream pushed a newer mark (Bot.hl_pushed writes here)
        await asyncio.sleep(0.02)
        return body
    real_json, m.http_json = m.http_json, slow_json
    try:
        await hl.refresh(force=True)
        assert hl.quotes["KR200"] is pushed["q"], hl.quotes["KR200"]  # before: 790.00 written 100 ms after the push

        async def plain_json(url, payload=None, timeout=15, headers=None):
            return [{"universe": [{"name": "xyz:KR200"}]}, [{"markPx": "791.00"}]]
        m.http_json = plain_json
        await hl.refresh(force=True)  # a push from before the request: the answer is newer, taken
        assert hl.quotes["KR200"].mark == D("791.00"), hl.quotes["KR200"]
    finally:
        m.http_json = real_json


async def binance_trades_still() -> None:
    import json
    import types
    bot = types.SimpleNamespace(config=types.SimpleNamespace(symbols={"HK0625USDT"}), price_pushed=lambda *a: None, index_markets={})
    bs = m.BinanceStream(bot, "futures")
    bs.ws, bs.connected_at = object(), time.monotonic()
    t0 = int(time.time() * 1000)
    await bs.frame(None, json.dumps({"e": "aggTrade", "s": "HK0625USDT", "p": "10.00", "T": t0}))
    await bs.frame(None, json.dumps({"e": "markPriceUpdate", "s": "HK0625USDT", "p": "10.40", "i": "10.41", "E": t0 + 1000}))
    assert bs.rows(["HK0625USDT"]) is not None
    bs.trade_at["HK0625USDT"] -= 61  # the aggTrade subscription dead for a minute; mark frames keep the row fresh
    await bs.frame(None, json.dumps({"e": "markPriceUpdate", "s": "HK0625USDT", "p": "10.40", "i": "10.41", "E": t0 + 61_000}))
    assert bs.rows(["HK0625USDT"]) is None  # REST read once (before: the stream served the 61-second-old trade)
    rows = bs.rows(["HK0625USDT"])
    assert rows is not None and rows["HK0625USDT"]["price"] == "10.00"  # the same old trade: not asked again
    bs.seed({"HK0625USDT": {"symbol": "HK0625USDT", "price": "10.30", "time": t0 + 60_000}})  # REST had a newer one: taken
    rows = bs.rows(["HK0625USDT"])
    assert rows["HK0625USDT"]["price"] == "10.30" and rows["HK0625USDT"]["time"] == t0 + 60_000, rows
    bs.trade_at["HK0625USDT"] -= 61  # a minute on (the clock moved for both), still nothing pushed: asked once more
    bs.trade_asked["HK0625USDT"] -= 61
    assert bs.rows(["HK0625USDT"]) is None and bs.rows(["HK0625USDT"]) is not None
    # the review after the merge: the read asked for never answered (a timeout, a 429: no seed) — asked again once a minute has
    # passed (before: the old trade served for good, REST never asked again until a newer trade came)
    bs2 = m.BinanceStream(bot, "futures")
    bs2.ws, bs2.connected_at = object(), time.monotonic()
    await bs2.frame(None, json.dumps({"e": "aggTrade", "s": "HK0625USDT", "p": "10.00", "T": t0}))
    bs2.trade_at["HK0625USDT"] -= 61
    await bs2.frame(None, json.dumps({"e": "markPriceUpdate", "s": "HK0625USDT", "p": "10.40", "i": "10.41", "E": t0 + 61_000}))
    assert bs2.rows(["HK0625USDT"]) is None and bs2.rows(["HK0625USDT"]) is not None  # asked; within the minute, not again
    bs2.trade_asked["HK0625USDT"] -= 61  # a minute on, no answer came
    assert bs2.rows(["HK0625USDT"]) is None, "asked once more"
    bs2.seed({"HK0625USDT": {"symbol": "HK0625USDT", "price": "10.00", "time": t0}})  # it answers: the same old trade
    bs2.trade_asked["HK0625USDT"] -= 61
    assert bs2.rows(["HK0625USDT"]) is not None, "answered: not asked again until a newer trade"


async def hl_stream_data_silence() -> None:
    import json
    import types

    def stream():
        hs = m.HyperliquidStream(types.SimpleNamespace(config=types.SimpleNamespace(hl_ws=True), hl=types.SimpleNamespace(tickers={}),
                                                       flips={}, hl_pushed=lambda *a: None))
        hs.SILENT_SECONDS, hs.ERROR_GRACE_SECONDS = 0.6, 0.3  # (60 s and 10 s) scaled down
        hs.last_data = time.monotonic()  # as run() sets it at the connection's start
        return hs

    class Ws:
        def __init__(self, frames, every=0.1):
            self.frames, self.every, self.n = frames, every, 0

        async def recv(self):
            await asyncio.sleep(self.every)
            self.n += 1
            return self.frames(self.n)

    pong = json.dumps({"channel": "pong"})
    data = json.dumps({"channel": "activeAssetCtx", "data": {"coin": "HYPE", "ctx": {"markPx": "40.1", "midPx": "40.1"}}})
    error = json.dumps({"channel": "error", "data": "Invalid subscription"})
    hs = stream()  # pongs alone: given up after the silence limit (before: kept alive for ever by them)
    why = await asyncio.wait_for(hs.read(Ws(lambda n: pong)), 2.0)
    assert why == "1 秒没有收到行情（只有心跳或应答）" and hs.frames >= 4 and hs.pushed == 0, (why, hs.frames)
    hs = stream()  # a subscription error that no price follows: given up sooner
    started = time.monotonic()
    why = await asyncio.wait_for(hs.read(Ws(lambda n: error if n == 1 else pong)), 2.0)
    assert why.startswith("订阅出错（Invalid subscription）后") and time.monotonic() - started < 0.55, (why, time.monotonic() - started)
    hs = stream()  # an error on one coin while the others push: the connection stays
    task = asyncio.create_task(hs.read(Ws(lambda n: error if n == 1 else data)))
    await asyncio.sleep(1.2)
    assert not task.done() and hs.pushed >= 8, (task.done(), hs.pushed)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


# --- A R07: Predict's pushed books — order by the server's stamps, a lagging stream is not live ------------------------------

async def predict_push_order() -> None:
    feed = m.PredictFeed(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREDICT_API_KEY": "k1"}))
    now = int(time.time() * 1000)
    feed.books["HSI"] = m.PredictBook("HSI", "hsi-slug", "7", "HSI up?", ((D("0.80"), D("100")),), ((D("0.85"), D("100")),), now - 5000, 200)
    looked = []
    async def hook(key):
        looked.append(key)
    feed.on_update = hook
    stream = feed.stream
    stream.subscribed["7"] = ("HSI", False)
    stream.connected_at = time.monotonic()
    # a change stamped now: applied
    stream.book("7", {"version": 10, "bids": [["0.82", "50"]], "asks": [["0.86", "50"]], "updateTimestampMs": now})
    await asyncio.sleep(0.01)
    assert feed.books["HSI"].bids == ((D("0.82"), D("50")),) and looked == ["HSI"] and stream.stamps["7"] == now
    # the same version (the version does not count every change) with levels stamped 3 s before: older content arriving
    # late — dropped, the book and the express lane untouched (before: the book put back to 0.80 and woken on it)
    stream.book("7", {"version": 10, "bids": [["0.80", "100"]], "asks": [["0.85", "100"]], "updateTimestampMs": now - 3000})
    await asyncio.sleep(0.01)
    assert feed.books["HSI"].bids == ((D("0.82"), D("50")),) and looked == ["HSI"] and stream.dropped == 1, (feed.books["HSI"], stream.dropped)
    # within the slack (0.5 s before: two changes in the same second may come either way round): applied
    stream.book("7", {"version": 11, "bids": [["0.83", "50"]], "asks": [["0.86", "50"]], "updateTimestampMs": now - 500})
    await asyncio.sleep(0.01)
    assert feed.books["HSI"].bids == ((D("0.83"), D("50")),) and looked == ["HSI", "HSI"] and stream.stamps["7"] == now
    # a new connection starts afresh (like the versions)
    stream.stamps.clear(); stream.versions.clear()
    stream.book("7", {"version": 1, "bids": [["0.79", "50"]], "asks": [["0.86", "50"]], "updateTimestampMs": now - 3000})
    assert feed.books["HSI"].bids == ((D("0.79"), D("50")),)
    # the lag: pushes arriving 0.1 s after their stamps keep the stream live; arriving 6 s late (the median of the recent
    # pushes), the market counts as not pushed — the hot REST round reads it again
    read = []
    async def fake_timed(key, slug, rows=None):
        read.append(key)
        return 1
    feed.refresh_timed = fake_timed
    stream.live.add("7")
    for lag, want in ((100, []), (6_000, ["HSI"])):
        stream.lag[:], stream.lag_fresh = [lag] * 20, 20
        feed.books["HSI"] = dataclasses.replace(feed.books["HSI"], fetched_ms=int(time.time() * 1000))
        read.clear()
        feed.refreshed = -1e9
        feed.key_refreshed["HSI"] = time.monotonic()
        await feed.refresh({"HSI": "hsi-slug"}, hot={"HSI"})
        assert read == want and stream.lagging() == (lag > 1000), (lag, read)
        # a ladder's level likewise (pushed_rows: the levels the REST rounds leave to the stream)
        level = m.PredictBook("BTC-HIT-10", "btc-hit", "41", "BTC ↑ $90k", ((D("0.10"), D("50")),), ((D("0.20"), D("50")),), int(time.time() * 1000), 200)
        feed.ladder_rows["BTC-HIT-10"] = {"41": m.LadderRow(D("90000"), "41", "BTC ↑ $90k", level, "", "")}
        stream.live.add("41")
        assert feed.pushed_rows("BTC-HIT-10") == (set() if lag > 1000 else {"41"}), lag
    # the review after the merge: a new connection (lag_fresh reset as it opens) — the backlog the last one fell behind with, kept
    # for /diag's figures, no longer holds it lagging; its own pushes decide, from the fifth on
    stream.lag[:], stream.lag_fresh = [6_000] * 20, 0
    assert not stream.lagging() and "推送延迟中位 6000 ms" in stream.lag_text()
    for n in range(5):  # five fresh pushes 50 ms late: live
        stream.book("7", {"version": 100 + n, "bids": [[f"0.7{n}", "50"]], "asks": [["0.86", "50"]], "updateTimestampMs": int(time.time() * 1000) - 50})
        assert not stream.lagging(), n
    await asyncio.sleep(0.01)
    stream.lag[:] = stream.lag[:-5] + [6_000] * 5
    assert stream.lag_fresh == 5 and stream.lagging(), (stream.lag_fresh, stream.lag[-6:])  # ...five 6 s late: lagging
    if feed.cold_task is not None:
        await feed.cold_task
    for task in list(feed.express_tasks):
        await task


# --- A R11: touch / range local settlement with candles missing from Binance's answers ------------------------------------

H, MIN = m.HOUR_MS, 60_000


def kline_world(symbol, now, hours, minutes, gaps_min=(), gaps_hour=(), base=(80000.0, 79000.0)):
    """Binance klines: hourly and 1-minute bars (hi, lo) by open; the bars in ``gaps_*`` are left out of the answers."""
    async def get(path, **p):
        if path == "ticker/price":
            return {"symbol": symbol, "price": "80000"}
        step = H if p["interval"] == "1h" else MIN
        if p["interval"] == "1h" and p.get("limit") == 722:
            return [[now - (722 - i) * H, "0", "0", "0", str(100 * (1.01 if i % 2 else 1)), "0", now - (721 - i) * H - 1] for i in range(722)]
        out = []
        t0 = p["startTime"] - p["startTime"] % step
        for t in range(t0, min(p["endTime"], now) + 1, step):
            if t in (gaps_min if step == MIN else gaps_hour):
                continue
            hi, lo = (hours if step == H else minutes).get(t, base)
            if t + step - 1 >= now:
                break
            out.append([t, "80000", str(hi), str(lo), "80000", "0", t + step - 1])
            if len(out) >= int(p.get("limit") or 1000):
                break
        return out
    return get


async def touch_after(spec, now, hours, minutes, gaps_min=(), gaps_hour=(), start=None, scan_at=None):
    t = m.TouchMarket(m.Store(":memory:"), spec)
    t.get = kline_world(spec.symbol, now, hours, minutes, gaps_min, gaps_hour)
    t.start_ms = start
    await t.scan(scan_at or now)
    return t


def touch_result(t, at_ms):
    fake = types.SimpleNamespace(touches={t.spec.key: t}, SIM_SETTLE_MS=m.Bot.SIM_SETTLE_MS)
    res = m.Bot.sim_result(fake, {"kind": "touch", "key": t.spec.key, "settle": {"deadline": t.spec.deadline_ms}}, at_ms)
    return None if res is None else res[0]


async def touch_range_gaps() -> None:
    btc = next(s for s in m.TOUCH_MARKETS if s.key == "BTC-2027")  # $70k / $90k first
    now = int(dt.datetime(2026, 12, 4, 4, tzinfo=dt.timezone.utc).timestamp() * 1000)  # (on the hour)
    start = now - 5 * H
    spec = dataclasses.replace(btc, slug="r11-touch", created_ms=start, deadline_ms=now + 30 * 24 * H)
    h2, h3 = start + 2 * H, start + 3 * H
    # one hour reaching both lines: $70k in minute 3, $90k in minute 40 — minute 3 missing: a manual check (was "high", settled 1.0)
    both = {h2: (90500.0, 69500.0)}
    bm = {h2 + 3 * MIN: (80000.0, 69500.0), h2 + 40 * MIN: (90500.0, 80000.0)}
    t = await touch_after(spec, now, both, bm, start=start)
    assert t.history["kind"] == "low" and touch_result(t, now) == 0.0, t.history  # all minutes there: as before
    t = await touch_after(spec, now, both, bm, gaps_min={h2 + 3 * MIN}, start=start)
    assert t.history["kind"] == "ambiguous" and t.history["gap"] == 1 and t.history["time"] == h2, t.history  # (the hour's bar: both)
    assert touch_result(t, now) is None and "需人工核对" in t.advice_problem(now)
    # the hour's own bar reached one line only: a missing minute before the one shown can have reached no other — that line
    one = {h2: (90500.0, 79000.0)}
    t = await touch_after(spec, now, one, {h2 + 40 * MIN: (90500.0, 80000.0)}, gaps_min={h2 + 3 * MIN}, start=start)
    assert t.history["kind"] == "high" and t.history["gap"] == 1 and touch_result(t, now) == 1.0, t.history
    # the hourly bar of h2 (where $70k was reached) missing from the 1h answer, $90k in h3: h2 is read from its minutes (was "high")
    hours = {h2: (80000.0, 69500.0), h3: (90500.0, 80000.0)}
    mins = {h2 + 3 * MIN: (80000.0, 69500.0), h3 + 10 * MIN: (90500.0, 80000.0)}
    t = await touch_after(spec, now, hours, mins, gaps_hour={h2}, start=start)
    assert t.history["kind"] == "low" and t.history["time"] == h2 + 3 * MIN and touch_result(t, now) == 0.0, t.history
    # ...its minutes incomplete too: the record stops at the first one missing — h3's $90k is not taken as first
    t = await touch_after(spec, now, hours, mins, gaps_hour={h2}, gaps_min={h2 + 3 * MIN}, start=start)
    assert t.history == {"kind": "clear", "through": h2 + 3 * MIN, "start": start}, t.history
    assert touch_result(t, now) is None and not t.verified_clear()
    # the running hour's peek: a minute missing before the one shown to reach a line decides nothing (the hourly pass will)
    later = now + 45 * MIN
    run_mins = {now + 3 * MIN: (80000.0, 69500.0), now + 30 * MIN: (90500.0, 80000.0)}
    t = await touch_after(spec, later, {}, run_mins, gaps_min={now + 3 * MIN}, start=start, scan_at=later)
    assert t.history == {"kind": "clear", "through": now, "start": start}, t.history  # was "high"
    t = await touch_after(spec, later, {}, run_mins, start=start, scan_at=later)
    assert t.history["kind"] == "low", t.history
    # past the deadline, minute by minute: a minute missing before the first one shown to reach a line — a manual check
    tail = now - 3 * H
    tspec = dataclasses.replace(spec, slug="r11-tail", created_ms=tail - 6 * H, deadline_ms=tail + 59 * MIN)
    tm = {tail + 10 * MIN: (80000.0, 69500.0), tail + 40 * MIN: (90500.0, 80000.0)}
    t = await touch_after(tspec, now, {}, tm, gaps_min={tail + 10 * MIN}, start=tail - 6 * H, scan_at=tspec.deadline_ms + 120_000)
    assert t.history["kind"] == "ambiguous" and t.history["time"] == tail + 10 * MIN and t.history["gap"] == 1, t.history  # was "high"
    t = await touch_after(tspec, now, {}, tm, start=tail - 6 * H, scan_at=tspec.deadline_ms + 120_000)
    assert t.history["kind"] == "low", t.history
    # a price ladder: a level reached only in a middle hour whose candle is missing — not complete, not settled NO (was 0.0)
    r27 = next(s for s in m.RANGE_MARKETS if s.key == "BTC-HIT-2027")
    rspec = dataclasses.replace(r27, slug="r11-range", start_ms=now - 6 * H, end_ms=now - 2 * H - MIN)
    mid = rspec.start_ms + 2 * H
    trade = {"kind": "range", "key": rspec.key, "market": f"{rspec.slug}#1", "settle": {"target": "100000", "dir": "up", "end": rspec.end_ms}}
    for gaps, complete, reached, want in ((set(), True, True, 1.0), ({mid}, False, False, None)):
        rm = m.RangeMarket(m.Store(":memory:"), rspec)
        rm.get = kline_world(rspec.symbol, now, {mid: (100500.0, 92000.0)}, {}, (), gaps, base=(95000.0, 94000.0))
        await rm.scan(now)
        fake = types.SimpleNamespace(ranges={rspec.key: rm}, SIM_SETTLE_MS=m.Bot.SIM_SETTLE_MS,
                                     predict=types.SimpleNamespace(ladders={}, yes_book=lambda row: (None, "")))
        res = m.Bot.sim_result(fake, trade, now + 2 * H)
        assert rm.complete() == complete and rm.reached(m.D("100000"), "up") == reached and (None if res is None else res[0]) == want, (gaps, rm.history)
        if gaps:
            assert rm.history["through"] == mid and rm.probability(m.D("110000"), "up", now) is None, rm.history
            rm.get = kline_world(rspec.symbol, now, {mid: (100500.0, 92000.0)}, {}, (), set(), base=(95000.0, 94000.0))
            await rm.scan(now)  # the hour comes in: read on from the gap
            assert rm.complete() and rm.reached(m.D("100000"), "up"), rm.history
    # a later hour's extremes still count while the gap is open (a level reached there is reached)
    rm = m.RangeMarket(m.Store(":memory:"), rspec)
    rm.get = kline_world(rspec.symbol, now, {mid + H: (100500.0, 92000.0)}, {}, (), {mid}, base=(95000.0, 94000.0))
    await rm.scan(now)
    assert not rm.complete() and rm.reached(m.D("100000"), "up") and rm.history["through"] == mid, rm.history


# --- A R12: a 15-minute window priced on Predict's start price, pre-settled on the candle -----------------------------------

async def window_lines() -> None:
    btc = next(s for s in m.WINDOW_UPDOWN_MARKETS if s.key == "BTC-15M")
    t0 = 1793761200_000
    spec = btc.window_spec(t0)

    def window(store, end=None, strike=None):
        store.put(f"updown:{spec.slug}:start", {"open": spec.start_ms, "close": "80000", "read_ms": t0 + 1000})
        if end is not None:
            store.put(f"updown:{spec.slug}:end", {"open": spec.end_ms, "close": str(end), "read_ms": t0 + 905_000})
        mkt = m.SpotWindowMarket(store, spec)
        mkt.strike = None if strike is None else D(strike)
        return mkt

    def settled(mkt):
        fake = types.SimpleNamespace(updown_of=lambda trade: mkt)
        res = m.Bot.sim_result(fake, {"kind": "updown", "settle": {}}, t0 + 906_000)
        return None if res is None else res[0]

    # priced on Predict's start price 80,020 (within 0.1% of the 80,000 candle); the end 80,012 lies between: not pre-settled
    # here (was 涨 on the candle, while the line priced and the sample scored said 跌)
    store = m.Store(":memory:")
    running = window(store, strike="80020")
    running.price, running.priced_ms, running.index_ms, running.sigma, running.sigma_ms = D("80010"), t0 + 600_000, t0 + 600_000, 0.5, t0 + 600_000
    assert running.odds(t0 + 600_000).line == D("80020")
    # the samples say which line they were priced on, with the candle beside it
    fake = types.SimpleNamespace(updown_rolling={spec.key: btc}, updown_book=lambda s: (None, ""), edge_need=lambda swing: 0.02,
                                 updown_hold=lambda mkt, odds, now: ("",))
    row = m.Bot.window_snapshot(fake, running, "window", 300, t0 + 600_000)
    assert row["line"] == 80020.0 and row["line_src"] == "predict" and row["candle"] == 80000.0, row
    plain = window(m.Store(":memory:"))
    plain.price, plain.priced_ms, plain.index_ms, plain.sigma, plain.sigma_ms = D("80010"), t0 + 600_000, t0 + 600_000, 0.5, t0 + 600_000
    row2 = m.Bot.window_snapshot(fake, plain, "window", 300, t0 + 600_000)
    assert row2["line"] == 80000.0 and row2["line_src"] == "candle", row2
    feed = types.SimpleNamespace(predict=types.SimpleNamespace(strikes={spec.slug: (D("80020"), 0.0)}), config=types.SimpleNamespace(predict=False),
                                 STRIKE_EAGER_MS=m.Bot.STRIKE_EAGER_MS)
    await m.Bot.updown_strike(feed, running, t0 + 600_000)  # the figure in hand, kept with the window
    assert running.strike == D("80020") and store.get(f"updown:{spec.slug}:strike") == {"price": "80020"}
    mkt = window(store, end="80012", strike="80020")
    odds = mkt.odds(t0 + 906_000)
    assert isinstance(odds, str) and "在起点 K 线 80,000.0000 与 Predict 起点价 80,020.0000 之间" in odds and settled(mkt) is None, odds
    # the card has moved on (updown_of: another object, no figure in hand): the kept start price still counts
    later = window(store, end="80012")
    assert later.strike is None and later.kept_strike() == D("80020") and settled(later) is None
    # the review after the merge: the card rolls on (updown_roll: the same object, its spec moved on) to a window whose start
    # price is the last one's to the cent — kept for that window too (it was not: the figure alone was remembered, not its window)
    rolled = m.SpotWindowMarket(m.Store(":memory:"), spec)
    rolled.keep_strike(D("80020"))
    rolled.spec = dataclasses.replace(spec, slug=spec.slug + "-next")
    rolled.keep_strike(D("80020"))
    assert rolled.store.get(f"updown:{spec.slug}-next:strike") == {"price": "80020"} and rolled.store.get(f"updown:{spec.slug}:strike") == {"price": "80020"}
    # the end beyond both lines: settled as before; no start price shown: on the candle, as before
    assert settled(window(store, end="80030")) == 1.0 and settled(window(store, end="79990")) == 0.0
    assert settled(window(m.Store(":memory:"), end="80012")) == 1.0
    # Predict's result for a paper trade on the window replaces the samples' own score (sim_confirm: window_backfill)
    m.Bot.window_settle_row(row, 80010.0, float(m.SpotWindowMarket.TIE))
    assert row["result"] == 0.0, row  # 80,010 under the 80,020 line priced
    store.put(f"wsample:{spec.slug}:300", row)
    bot = types.SimpleNamespace(store=store)
    assert m.Bot.window_backfill(bot, {"kind": "updown", "market": f"{spec.slug}#9"}, 1.0) == 1
    got = store.get(f"wsample:{spec.slug}:300")
    assert got["result"] == 1.0 and got["result_src"] == "predict" and got["result_own"] == 0.0, got
    assert m.Bot.window_backfill(bot, {"kind": "updown", "market": f"{spec.slug}#9"}, 1.0) == 0  # once
    assert m.Bot.window_backfill(bot, {"kind": "touch", "market": f"{spec.slug}#9"}, 1.0) == 0
    # ...through sim_confirm itself
    class Clock:
        def __init__(self, now):
            self.now, self.config = now, None

        def now_ms(self):
            return self.now

    now = t0 + 3 * 3_600_000  # (past SIM_SETTLE_MS after the window)
    cbot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), m.Store(":memory:"), Clock(now), None)
    cbot.store.put(f"wsample:{spec.slug}:300", {**row, "result": 0.0, "result_src": None})
    tid = f"{spec.slug}|up|吃"
    cbot.sim_save([(tid, {"v": 2, "market": spec.slug, "market_id": "101", "item": "BTC 15分涨跌", "kind": "updown", "key": "BTC-15M",
                          "side": "up", "label": "吃涨", "maker": False, "fair": 0.45, "price": 0.40, "edge": 0.05, "shares": 100.0,
                          "order": 100.0, "status": "filled", "opened": t0 + 600_000, "settle": {"end": spec.end_ms, "start": spec.start_ms},
                          "fills": [{"at": t0 + 600_000, "shares": 100.0, "fair": 0.45}], "revisions": [], "confirm": "local"})])

    async def details(mid):
        market = {"id": 101, "status": "RESOLVED", "outcomes": [{"name": "Up", "indexSet": 1, "status": "WON"},
                                                                {"name": "Down", "indexSet": 2, "status": "LOST"}]}
        return {"outcomes": ["Up", "Down"], "status": "RESOLVED", "resolved": m.predict_resolution(market)}
    cbot.predict.market_details = details
    await cbot.sim_confirm(cbot.sim_trades(), now)
    assert cbot.sim_trades()[tid].get("final", {}).get("up") == 1.0, {k: v for k, v in cbot.sim_trades()[tid].items() if k in ("final", "final_check", "final_error", "status")}
    got = cbot.store.get(f"wsample:{spec.slug}:300")
    assert got["result"] == 1.0 and got["result_src"] == "predict" and got["result_own"] == 0.0, got


# --- A §4: a 15-minute market's title checked on its end and date too ----------------------------------------------------------

def window_titles() -> None:
    btc = next(s for s in m.WINDOW_UPDOWN_MARKETS if s.key == "BTC-15M")
    btc5 = next(s for s in m.WINDOW_UPDOWN_MARKETS if s.key == "BTC-5M")
    est = dt.timezone(dt.timedelta(hours=-5))
    ten_pm = int(dt.datetime(2026, 11, 3, 22, 0, tzinfo=est).timestamp() * 1000)
    assert btc.title_problem("BTC Up or Down - November 3, 10:00PM-10:15PM ET", ten_pm) == ""
    assert "22:00 ET 起" in btc.title_problem("BTC Up or Down - November 3, 10:15PM-10:30PM ET", ten_pm)  # (the start, as before)
    # the four that passed on their start alone
    for q in ("BTC Up or Down - November 3, 10:00PM-10:30PM ET", "BTC Up or Down - November 3, 10:00PM-11:00PM ET",
              "BTC Up or Down - November 3, 10:00-10:05PM ET"):
        assert "22:00–22:15 ET）对不上" in btc.title_problem(q, ten_pm), q
    assert btc.title_problem("BTC Up or Down - November 9, 10:00PM-10:15PM ET", ten_pm) == \
        "Predict 市场写的日期（November 9）和按链接推算的窗口（11-03 ET）对不上，请核实；暂不给建议"
    assert "22:00–22:05 ET）对不上" in btc5.title_problem("BTC Up or Down - November 3, 10:00-10:15PM ET", ten_pm)
    assert btc5.title_problem("BTC Up or Down - November 3, 10:00-10:05PM ET", ten_pm) == ""
    # the hour before noon and the one before midnight, the half of the day written once: they pass
    noon = int(dt.datetime(2026, 11, 3, 11, 45, tzinfo=est).timestamp() * 1000)
    assert btc.title_problem("BTC Up or Down - November 3, 11:45-12:00PM ET", noon) == ""
    assert btc.title_problem("BTC Up or Down - November 3, 11:45AM-12:00PM ET", noon) == ""
    late = int(dt.datetime(2026, 11, 3, 23, 45, tzinfo=est).timestamp() * 1000)
    assert btc.title_problem("BTC Up or Down - November 3, 11:45PM-12:00AM ET", late) == ""
    assert btc.title_problem("BTC Up or Down - November 3, 11:45-12:00AM ET", late) == ""
    assert "日期（November 4）" in btc.title_problem("BTC Up or Down - November 4, 11:45PM-12:00AM ET", late)


# --- B P2-09 / A §4: crossed books, short takers, warn rows in the σ calibrations ------------------------------------------

def book_quality() -> None:
    import json
    import os
    import shutil
    import subprocess
    import tempfile
    now = 1_796_000_000_000
    crossed = m.PredictBook("K", "some-market", "1", "t", ((D("0.65"), D("1000")),), ((D("0.40"), D("1000")),), now - 5_000, 200)
    fine = m.PredictBook("K", "some-market", "1", "t", ((D("0.45"), D("1000")),), ((D("0.47"), D("1000")),), now - 5_000, 200)
    costs = m.EdgeCosts(200, 100.0)
    # the card's book block: said crossed, no best chip (was 吃跌 +14¢)
    cfg = types.SimpleNamespace(predict_trade_usd=100.0, predict_fee_bps=200)
    fake = types.SimpleNamespace(config=cfg, edge_costs=lambda: costs, points_status=lambda *a: {"points_active": False})
    out = {}
    m.Bot.book_block(fake, out, crossed, 0.5, 0.02, 0.0, "", ("涨", "跌"), now)
    assert out["crossed"] is True and not any(e["best"] for e in out["edges"]), out["edges"]
    out = {}
    m.Bot.book_block(fake, out, fine, 0.6, 0.02, 0.0, "", ("涨", "跌"), now)
    assert out["crossed"] is False and any(e["best"] for e in out["edges"])
    # /book and /prob: the quote said crossed, no edges listed, nothing suggested
    odds = m.CloseOdds("X", dt.date(2026, 12, 4), D("100"), "", "直接用现货", D("100"), 0.01, "", 0.5, 0.5, 0.0, 0.5)
    lines = m.book_lines(crossed, "", odds, now, "u", costs, 0.02)
    assert "买1 ≥ 卖1（交叉）" in lines[0] and "中间" not in lines[0] and not any("👉" in x or " 净 " in x for x in lines), lines
    assert "盘口交叉（快照停在更新中途），不比较优势、不给建议" in lines and lines[-1] == "u"
    assert any("👉" in x for x in m.book_lines(fine, "", m.CloseOdds("X", dt.date(2026, 12, 4), D("100"), "", "", D("100"), 0.01, "", 0.8, 0.2, 0.0, 0.8),
                                                now, "", costs, 0.02))
    # the auction reminder: no quote, no pick from a crossed book
    bot = types.SimpleNamespace(daily_book=lambda key, odds: (crossed, ""), predict_key=lambda title: "K", edge_need=lambda swing: 0.02,
                                edge_costs=lambda: costs)
    text = m.Bot.auction_text(bot, "港股收盘竞价", [("恒生指数", odds)], now)
    assert "Predict 盘口交叉（买1 ≥ 卖1，快照停在更新中途），暂不比较" in text and "👉" not in text, text
    # the review page's mark: none from a crossed book (was the mid: +$2.50 on 100 bought at 50¢)
    assert m.book_mark(crossed, "up") is None and abs(m.book_mark(fine, "up") - 0.46) < 1e-12 and abs(m.book_mark(fine, "down") - 0.54) < 1e-12
    # the σ factors read no snapshot the card held back on (warn), as proxy_beta does
    store = m.Store(":memory:")
    for d in range(20):
        target = f"2026-10-{d + 1:02d}"
        store.put(f"outcome:SSE:{target}", 3000.0 * math.exp(0.01 * 0.5 ** 0.5))
        store.put(f"outcome:UNITREEUSDT:{target}", 100.0 * math.exp(0.01 * 0.5 ** 0.5))
        for i in range(30):
            z = 1.0 if i % 2 else -1.0
            warn = "A50 锚点来自另一家期货，暂不给建议" if d == 7 and i < 30 else ""
            move = -0.05 if warn else 0.0
            base = {"t": i, "target": target, "mode": "盘后", "up": 0.5, "move": move, "R": 0.5, "beta": 1.0, "sigma": 0.01,
                    "sigma_raw": 0.01, "warn": warn}
            store.put(f"pred:SSE:{1_790_000_000_000 + d * 100 + i}", {**base, "key": "SSE", "ref": 3000.0 * math.exp(-z * 0.01 * 0.5 ** 0.5 + 0.01 * 0.5 ** 0.5),
                                                                       "ref_raw": 3000.0 * math.exp(-z * 0.01 * 0.5 ** 0.5 + 0.01 * 0.5 ** 0.5)})
            store.put(f"pred:UNITREEUSDT:{1_790_000_000_000 + d * 100 + i}", {**base, "key": "UNITREEUSDT",
                                                                               "ref": 100.0 * math.exp(-z * 0.01 * 0.5 ** 0.5 + 0.01 * 0.5 ** 0.5),
                                                                               "ref_raw": 100.0 * math.exp(-z * 0.01 * 0.5 ** 0.5 + 0.01 * 0.5 ** 0.5)})
    calib = types.SimpleNamespace(store=store, PRED_FIELDS=m.Bot.PRED_FIELDS, config=types.SimpleNamespace(symbols=("UNITREEUSDT",)))
    gate, m.calib_walk_passes = m.calib_walk_passes, lambda walk: True  # (1.155.26: an index's factor waits on its walk-forward check — tests/test_calib_gates.py; here the factor itself)
    try:
        factor, days = m.Bot.index_sigma_calibs(calib)[("SSE", "盘后")]
    finally:
        m.calib_walk_passes = gate
    assert days == 19 and abs(factor - 1.0) < 0.02, (factor, days)  # the held-back day left out (with it: ×1.7 on a 5% wrong move)
    rows = []
    for _, p in store.items("pred:UNITREEUSDT:"):
        rows.append(p)
    seen = []
    orig = m.calib_walk_scores
    m.calib_walk_scores = lambda rows: seen.append(len(rows)) or orig(rows)
    try:
        m.Bot.stock_sigma_calibs(calib)
    finally:
        m.calib_walk_scores = orig
    assert seen == [570], seen  # 20 days × 30 snapshots, the 30 held back left out
    # the page's own bookView (WEB_PAGE's script, run in node): a crossed book suggests nothing; a buy the book cannot fill is in
    # neither best nor ok (the hot strip, the filters, a ladder's red cells read ok)
    node = shutil.which("node") or ("/opt/node22/bin/node" if os.path.exists("/opt/node22/bin/node") else "")
    if not node:
        print("book_quality: node not found, page-code run skipped")
        return
    page = m.WEB_PAGE
    start = page.index("const fin=")
    js = ("let amount=0;\n" + page[start:page.index("\n", start)] + "\n" + page[page.index("function takerFill("):page.index("\nfunction view(")]
          + "\nconst f=e=>e&&{label:e.label,maker:e.maker,short:e.short};const v=p=>{const x=bookView(p);return{best:f(x.best),ok:x.ok.map(f)}};\n"
          + "console.log(JSON.stringify([v(" + json.dumps({"bids": [[0.65, 1000]], "asks": [[0.40, 1000]], "fair": 0.5, "need": 0.02, "notional": 100,
                                                            "fee_bps": 200, "stale": False, "hold": "", "crossed": True}) + "),v("
          + json.dumps({"bids": [[0.60, 500]], "asks": [[0.49, 1]], "fair": 0.85, "need": 0.02, "notional": 100, "fee_bps": 200, "stale": False,
                        "hold": "", "crossed": False}) + ")]))")
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "bookview.js"
        path.write_text(js, encoding="utf-8")
        got = json.loads(subprocess.run([node, str(path)], capture_output=True, text=True, timeout=60).stdout)
    assert got[0] == {"best": None, "ok": []}, got[0]  # was 吃跌 best, 吃跌 / 挂涨 / 挂跌 in ok
    assert got[1]["best"] == {"label": "挂涨", "maker": True, "short": False} and got[1]["ok"] == [{"label": "挂涨", "maker": True, "short": False}], got[1]
    assert 'if(p.crossed)q.append($("span","warn","交叉"))' in page and "ctx.crossed" in page


# --- B P2-10 / A §4: daylight-time switches, a leap year, the US and CME tables, an empty or "none" holiday table --------------

def calendars() -> None:
    utc = lambda *a: int(dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp() * 1000)
    day = lambda s: dt.date.fromisoformat(s)
    # the hourly card on the fall-back night: 1am ET twice (05:00 and 06:00 UTC), one slug: neither hour is taken
    btc = next(c for c in m.HOURLY_UPDOWN_MARKETS if c.key == "BTC-1H")
    for h in (5, 6):
        assert btc.slug_of(utc(2026, 11, 1, h)) == "bitcoin-up-or-down-november-1-2026-1am-et"
    assert btc.start_of("bitcoin-up-or-down-november-1-2026-1am-et") is None  # (was 05:00 UTC, whichever hour the listing meant)
    for h in (4, 7):  # 12am and 2am that night, and 1am the next night: one hour each, as before
        assert btc.start_of(btc.slug_of(utc(2026, 11, 1, h))) == utc(2026, 11, 1, h)
    assert btc.start_of("bitcoin-up-or-down-november-2-2026-1am-et") == utc(2026, 11, 2, 6)
    assert btc.start_of("bitcoin-up-or-down-march-14-2027-1am-et") == utc(2027, 3, 14, 6)  # spring forward: 1am still EST
    # et_wall_ms: the offset in force at the wall time (it took the date's afternoon offset: ±1 h before 02:00 on a switch day)
    assert m.et_wall_ms(day("2026-11-01"), 0, 0) == utc(2026, 11, 1, 4)    # was 05:00 (01:00 EDT)
    assert m.et_wall_ms(day("2026-11-01"), 1, 30) == utc(2026, 11, 1, 5, 30)  # the first 01:30 (EDT)
    assert m.et_wall_ms(day("2026-11-01"), 9, 30) == utc(2026, 11, 1, 14, 30)
    assert m.et_wall_ms(day("2027-03-14"), 0, 0) == utc(2027, 3, 14, 5)    # was 04:00 (23:00 EST the day before)
    assert m.et_wall_ms(day("2027-03-14"), 1, 59) == utc(2027, 3, 14, 6, 59)
    assert m.et_wall_ms(day("2027-03-14"), 2, 30) == utc(2027, 3, 14, 7, 30)  # skipped by the clock: read on EST (03:30 EDT)
    assert m.et_wall_ms(day("2027-03-14"), 9, 30) == utc(2027, 3, 14, 13, 30)
    assert m.et_wall_ms(day("2026-07-01"), 0, 0) == utc(2026, 7, 1, 4) and m.et_wall_ms(day("2026-12-01"), 16, 0) == utc(2026, 12, 1, 21)
    # "by February": the year first, then its last day
    assert m.deadline_from_text(["by February"], utc(2027, 6, 1)) == m.et_wall_ms(day("2028-02-29"), 23, 59)  # was 02-28
    assert m.deadline_from_text(["by February"], utc(2028, 6, 1)) == m.et_wall_ms(day("2029-02-28"), 23, 59)  # was 0 (no date)
    assert m.deadline_from_text(["by February"], utc(2028, 1, 10)) == m.et_wall_ms(day("2028-02-29"), 23, 59)
    assert m.deadline_from_text(["by the end of December"], utc(2026, 12, 4)) == m.et_wall_ms(day("2026-12-31"), 23, 59)
    assert m.deadline_from_text(["by March 3"], utc(2027, 3, 4, 12)) == m.et_wall_ms(day("2028-03-03"), 23, 59)
    assert m.deadline_from_text(["by June 2027"], utc(2026, 12, 4)) == m.et_wall_ms(day("2027-06-30"), 23, 59)
    # the US and CME tables run out too: each named with its own end
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"})
    try:
        assert m.calendar_until(cfg.holidays) == day("2028-01-01") and m.calendar_warning(cfg.holidays, day("2026-12-04")) == ""
        early = m.calendar_warning(cfg.holidays, day("2027-10-30"))
        assert "CME_EARLY_DAYS 只配置到 2027-11-26" in early and "HOLIDAYS" not in early and "美股" not in early, early
        late = m.calendar_warning(cfg.holidays, day("2027-11-30"))
        assert "CME_EARLY_DAYS 只配置到 2027-11-26（已过期）；CME_CLOSED_DAYS、美股假期（内置） 只配置到 2027-12-24；" in late, late
        # (1.155.30: the half-day tables are named too as they run out, and KR_LATE_DAYS from September without the year's day)
        assert late.endswith("KR_LATE_DAYS 还没有 2027 年韩国高考（晚一小时开盘）的日子。请在 Railway 变量补充休市日（确实没有休市日的写 none），"
                             "内置的美股假期表要随新版本更新，否则假期会被当成交易日"), late
        assert "HOLIDAYS" not in late and "内置的美股假期表要随新版本更新" in late, late
        gone = m.calendar_warning(cfg.holidays, day("2027-12-26"))
        assert "CME_EARLY_DAYS 只配置到 2027-11-26（已过期）" in gone and "HOLIDAYS_CN/HK/KR/SG 只配置到 2028-01-01" in gone, gone
        # one table emptied is named; "none" is no holiday on purpose and not warned about
        hk = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "HOLIDAYS_HK": ""})
        assert m.calendar_warning(hk.holidays, day("2026-12-04")).startswith("⚠️ 假期表：HOLIDAYS_HK 为空"), m.calendar_warning(hk.holidays, day("2026-12-04"))
        assert m.calendar_until(hk.holidays) == day("2028-01-01")
        hk = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "HOLIDAYS_HK": "None"})
        assert not hk.holidays["hk"] and m.calendar_warning(hk.holidays, day("2026-12-04")) == ""
        assert m.hk_trading_day(day("2026-12-25"), hk.holidays["hk"])  # no holiday at all, as asked
        cn_kr = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "HOLIDAYS_CN": "", "HOLIDAYS_KR": ""})
        assert "HOLIDAYS_CN/KR 为空" in m.calendar_warning(cn_kr.holidays, day("2026-12-04"))
        every = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", **{f"HOLIDAYS_{x}": "none" for x in ("CN", "HK", "KR", "SG")}})
        assert m.calendar_warning(every.holidays, day("2026-12-04")) == ""
        blank = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", **{f"HOLIDAYS_{x}": "" for x in ("CN", "HK", "KR", "SG")}})
        assert "未配置任何交易所假期（HOLIDAYS_CN/HK/KR/SG）" in m.calendar_warning(blank.holidays, day("2026-12-04"))
        cme = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "CME_EARLY_DAYS": ""})
        assert "CME_EARLY_DAYS 为空" in m.calendar_warning(cme.holidays, day("2026-12-04"))
        cme = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "CME_EARLY_DAYS": "none", "CME_CLOSED_DAYS": "none"})
        assert m.calendar_warning(cme.holidays, day("2026-12-04")) == "" and not m.CALENDAR.cme_early
    finally:
        m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"})  # the defaults back for the rest


# --- A §4 (b10 4a): a taker's fee is taken in shares — the cap, the card's edges, the quote, the paper booking ---------------

def taker_fees() -> None:
    # the cap: the dearest whole cent whose kept share (p² / (p − fee)) leaves the bar; 50¢ kept 4.98¢ at fair 56¢
    assert m.taker_cap(0.56, 0.05, 200) == 0.49
    assert m.taker_cap(0.56, 0.05, 0) == 0.51 and m.taker_cap(0.80, 0.05, 200) == 0.74 and m.taker_cap(0.04, 0.05, 200) == 0.0
    for fair in (0.2, 0.37, 0.56, 0.73, 0.91):
        cap = m.taker_cap(fair, 0.03, 200)
        assert cap + m.held_fee(cap, 200) <= fair - 0.03 + 1e-9 < cap + 0.01 + m.held_fee(cap + 0.01, 200), (fair, cap)
    # the card's edges and the quote: per share kept
    now = 1_796_000_000_000
    book = m.PredictBook("K", "k", "1", "t", ((D("0.45"), D("500")),), ((D("0.50"), D("100")), (D("0.52"), D("100"))), now, 200)
    take = next(e for e in m.book_edges(0.60, book, m.EdgeCosts(200, 0.0)) if not e.maker and e.side == "涨")
    assert abs(take.edge - (0.60 - 0.25 / 0.49)) < 1e-12 and abs(take.fee - 0.5 * 0.01 / 0.49) < 1e-12, take  # was 0.60 − 0.51
    assert abs(take.gross - take.slip - take.fee - take.edge) < 1e-12
    down, fee = next(e for e in m.book_edges(0.60, book, m.EdgeCosts(200, 0.0)) if not e.maker and e.side == "跌"), 0.02 * 0.45
    assert abs(down.edge - (0.40 - 0.55 - 0.55 * fee / (0.55 - fee))) < 1e-12, down  # 跌 bought at 1 − 45¢, the same way
    q = m.taker_quote(book, "up", 100, 200, cap=0.50)
    assert q["got"] == 100 and abs(q["fee"] - 0.01) < 1e-12 and abs(q["held"] - 98) < 1e-9 and abs(q["cost"] - 50 / 98) < 1e-12, q
    # the paper taker: booked as Predict holds it once settled — 98 kept of 100 bought for $50: +$48 / −$50 (was +$49 / −$51)
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}),
                m.Store(":memory:"), types.SimpleNamespace(now_ms=lambda: now), None)
    mk = m.SimMarket("k", "K", "close", "K", 0.60, book, 0.02, "", ("涨", "跌"), {})
    for up, pnl in ((1.0, 48.0), (0.0, -50.0)):
        trade = bot.sim_open(mk, "up", now, taker=q)
        assert trade["shares"] == 100 and abs(trade["price"] - 0.51) < 1e-12 and abs(trade["signal"] - (0.60 - 50 / 98)) < 1e-9, trade
        bot.sim_settle(trade, up, "测试", now + 1000, "本地")
        assert abs(trade["shares"] - 98) < 1e-9 and abs(trade["fee_shares"] - 2) < 1e-9, trade
        assert abs(m.sim_stats([trade])["pnl"] - pnl) < 1e-9 and abs(trade["price"] * trade["shares"] - 50) < 1e-9, (up, m.sim_stats([trade]))
        bot.sim_settle(trade, 1 - up, "改判", now + 2000, "Predict 最终结果")  # a re-settlement keeps the shares
        assert abs(trade["shares"] - 98) < 1e-9 and len(trade["revisions"]) == 1
    maker = m.BookEdge("涨", True, 0.45, 0.15, 500.0)
    rest = bot.sim_open(mk, "up", now, maker=maker)
    rest.update(shares=100.0, status="filled", avg=0.45, fee=0.009)  # (an average on it or not)
    bot.sim_settle(rest, 1.0, "测试", now + 1000, "本地")
    assert rest["shares"] == 100.0 and "fee_shares" not in rest  # a maker pays no fee
    real = bot.sim_open(mk, "up", now, taker=q)
    real["live"] = {"state": "filled"}
    bot.sim_settle(real, 1.0, "测试", now + 1000, "本地")
    assert real["shares"] == 100 and "fee_shares" not in real  # a real record is LiveBot's to trim (live_fee_trim)
    # the page counts a taker's edge the same way (edgesFor)
    page = m.WEB_PAGE
    assert "fee=x=>{const f=bps/1e4*Math.min(x,1-x);return x>f?x*f/(x-f):1}" in page


# --- A §4 (b10 5): /calib's report weighs each target day as one ---------------------------------------------------------------

def calib_by_day() -> None:
    def snap(day, i, up=0.9, mkt=0.5, **kw):
        return {"key": "KOSPI", "t": i, "target": day, "mode": "盘后", "ref": 7000.0, "eff": 7000.0, "move": 0.0, "beta": 1.0, "sigma": 0.02,
                "R": 1.0, "up": up, "mkt": mkt, **kw}
    preds = [snap("2026-11-02", i) for i in range(9)] + [snap("2026-11-03", 9)]
    text = "\n".join(m.calibration_report(preds, {"KOSPI:2026-11-02": 7100.0, "KOSPI:2026-11-03": 6900.0}))
    assert "现行模型：Brier 0.410（抛硬币 0.250）" in text, text  # by snapshot 0.090
    assert "模型 Brier 0.410 / " in text and "市场 0.250 / " in text and "模型更接近结果的占 50%（模型没有赢过市场" in text, text
    assert "80–100%：预测 90% 实际 50%" in text, text  # by snapshot 90%
    flat = [snap("2026-11-02", i, up=0.5) for i in range(3)]
    assert "现行模型：Brier 0.000（抛硬币 0.000）" in "\n".join(m.calibration_report(flat, {"KOSPI:2026-11-02": 7000.0}))
    # the alternative σ and the blend: by day too
    alt = [snap("2026-11-02", i, up=0.9, up_alt=0.6) for i in range(9)] + [snap("2026-11-03", 9, up=0.9, up_alt=0.6)]
    text = "\n".join(m.calibration_report(alt, {"KOSPI:2026-11-02": 7100.0, "KOSPI:2026-11-03": 6900.0}))
    assert "Brier 0.260 / " in text and "同样本现行 0.410 / " in text and "改进 σ 更准" in text, text  # by snapshot 0.180 vs 0.090: 还没有更准
    rows = []
    for d in range(15):  # days 6–15 scored: five up (nine snapshots each), five down (one each)
        rows += [{"target": f"2026-10-{d + 1:02d}", "up": 0.9, "mkt": 0.5, "hit": 1.0 if d % 2 else 0.0} for _ in range(9 if d % 2 else 1)]
    per = {}
    for r in rows:
        per[r["target"]] = per.get(r["target"], 0) + 1
    line = m.blend_line(rows, weight=lambda r: 1 / per[r["target"]])
    assert "现行模型单独 0.410 / " in line and "盘口单独 0.250 / " in line and "按全部日子拟合的模型权重 0.0" in line, line
    assert m.blend_weight(rows, weight=lambda r: 1 / per[r["target"]]) == 0.0 and m.blend_weight(rows) == 1.0  # by snapshot: the model alone
    # ...and the report's own blend line is the by-day one
    preds = [snap(f"2026-10-{d + 1:02d}", 100 * d + i) for d in range(15) for i in range(9 if d % 2 else 1)]
    text = "\n".join(m.calibration_report(preds, {f"KOSPI:2026-10-{d + 1:02d}": 7100.0 if d % 2 else 6900.0 for d in range(15)}))
    assert "现行模型与盘口加权" in text and "现行模型单独 0.410 / " in text and "按全部日子拟合的模型权重 0.0" in text, text  # by snapshot 0.090, 1.0


# --- B P3-03: strike_seen kept within a day; a spot window's pushed trade wakes its card only when it moved it -----------------

async def feed_tables() -> None:
    feed = m.PredictFeed(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}))

    async def nothing(url, payload=None):
        raise m.RemoteError("HTTP 404: not found", 0)
    feed.fetch = nothing
    now = time.monotonic()
    # an hourly or daily card's "stem" is its hour or day (bitcoin-up-or-down-november-7-2026-2am): one entry an hour, for ever
    for h in range(48):
        feed.strike_seen[f"bitcoin-up-or-down-november-{1 + h // 24}-2026-{h % 12 or 12}{'am' if h % 24 < 12 else 'pm'}"] = now - 3600 * (48 - h)
    feed.strike_seen["btc-updown-15m"] = now - 60
    await feed.refresh({}, force=True)
    assert len(feed.strike_seen) == 24 and "btc-updown-15m" in feed.strike_seen, sorted(feed.strike_seen)  # the last day's, which strike_possible reads
    assert all(now - t < 86_400 for t in feed.strike_seen.values())

    class Card(m.SpotWindowMarket):
        def __init__(self) -> None:  # (only what push_index reads)
            self.spec, self.index_ms, self.price, self.priced_ms, self.times = types.SimpleNamespace(key="BTC-15M"), 0, None, 0, {}
    card, looked, t0 = Card(), [], 1_796_000_000_000
    fake = types.SimpleNamespace(market=types.SimpleNamespace(now_ms=lambda: t0 + 5_000), config=types.SimpleNamespace(symbols=()), snapshots={},
                                 index_markets={}, stock_touches=lambda symbol: (), pair_markets={("spot", "BTCUSDT"): (card,)}, pair_trades={},
                                 priced=lambda keys: looked.append(list(keys)))
    for price, at in (("80000", t0), ("80000", t0 + 1000), ("79990", t0 - 1000), ("80010", t0 + 2000)):
        m.Bot.price_pushed(fake, "spot", "BTCUSDT", {"price": price, "time": at})
    assert looked == [["BTC-15M"], ["BTC-15M"]] and card.price == D("80010"), looked  # the same price again, an older trade: no look (were four)


async def run() -> None:
    await hsi_shut()
    stock_after_close()
    edge_observe_gates()
    await backups_keep_newer()
    await binance_trades_still()
    await hl_stream_data_silence()
    await predict_push_order()
    await touch_range_gaps()
    await window_lines()
    window_titles()
    book_quality()
    calendars()
    taker_fees()
    calib_by_day()
    await feed_tables()


asyncio.run(run())
print("AUDIT6_MODELS_OK")
