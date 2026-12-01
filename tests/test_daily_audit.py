"""1.154.99 — an outside audit of the seven daily up/down cards, checked against this code: what it found to be so, fixed (the owner
chose "①②③ 都修" and "午休不吃单", 12-01).

① a trade on a wrong price: Predict's target 5% or more off our reference (held, withdrawn — not traded on our own line); the A50's
16:30–16:45 break (its last print judged as at 16:30); an HSI futures print or anchor of no known contract month (approximate:
held); one market's start price taken for another of the same category (never); the lunch break (no taker). ② the display: the
next day's fair against the finished day's book (that day's market only); KOSPI's finished day priced from a stuck quote (not
priced); a buy the book cannot fill as the best suggestion (never). ③ calibration: the stock cards' σ-factor check by target day
and by a margin (CALIB_WALK_MARGIN); the market price /calib scores against, from two-sided books only.

Run: python tests/test_daily_audit.py
"""
import asyncio
import datetime as dt
import json
import math
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

D = m.D
KST = dt.timezone(dt.timedelta(hours=9))


def bj(mo, d, h, mi, s=0):
    return int(dt.datetime(2026, mo, d, h, mi, s, tzinfo=m.BEIJING).timestamp() * 1000)


def kr(mo, d, h, mi, s=0):
    return int(dt.datetime(2026, mo, d, h, mi, s, tzinfo=KST).timestamp() * 1000)


class Clock:
    def __init__(self, now):
        self.now, self.config = now, None

    def now_ms(self):
        return self.now


def bot_at(now, **env):
    return m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", **env}), m.Store(":memory:"), Clock(now), None)


async def strike_far_off() -> None:
    """① Predict's target 5% or more off our reference: neither is taken for the line — held and withdrawn, nothing bought."""
    now, target = bj(11, 27, 10, 30), dt.date(2026, 11, 27)
    bot = bot_at(now, SYMBOLS="SKHYNIXUSDT", KOSPI_INDEX="off", SSE_INDEX="off")
    odds = m.close_odds("恒生指数", D("100"), D("102"), 0.02, 1.0, target, D("0.01"), "11-26 收盘", "恒指现货 102（盘中直接用现货）", "σ")
    bot.hsi_odds = lambda now_ms: odds
    slug = m.predict_slug(bot.config.predict_slugs["HSI"], target)
    bot.predict.strikes[slug] = (D("104.99"), time.monotonic())
    near = bot.settle_on_strike("恒生指数", odds)
    assert near.ref == D("104.99") and not near.warn and not near.stale and near.fair_up < 0.08, near  # within 5%: measured on Predict's
    bot.predict.strikes[slug] = (D("105.00"), time.monotonic())
    far = bot.settle_on_strike("恒生指数", odds)
    assert far.ref == D("100") and abs(far.fair_up - 0.8389) < 0.001, far  # (the figure is still ours, shown)
    assert "Predict 目标价 105 与本地参考 100 相差 5% 以上" in far.warn and far.stale == far.warn and "未采用" in far.ref_note, far
    asks = tuple((D(p), D("100")) for p in ("0.08", "0.10", "0.20", "0.40", "0.60"))
    bot.predict.books["HSI"] = m.PredictBook("HSI", slug, "999", "HSI", ((D("0.06"), D("100")),), asks, now)
    mk = next(x for x in bot.sim_markets(now) if x.key == "HSI")
    assert "相差 5% 以上" in mk.hold, mk.hold
    await (await bot.sim_decide(now))
    assert not bot.sim_trades(), bot.sim_trades()  # (before: 300 涨 bought at 12.9¢ on our 100)


def a50_break() -> None:
    """① The A50's 16:30–16:45 break: the day session's last print stands only if it was fresh when that session ended."""
    bot = bot_at(bj(11, 26, 16, 29), SYMBOLS="UNITREEUSDT", HSI_FUTURES="off", KOSPI_INDEX="off", PROB_VOL="SSE=1.1",
                 A50_BETA_DYNAMIC="off", A50_BETA="0.8")
    day = dt.date(2026, 11, 26)
    bot.cn.close = m.DailyClose(day, D("3900"), D("3890"), "腾讯日K", bj(11, 26, 15, 16))
    bot.cn.quote = m.IndexQuote("上证指数", D("3900"), D("3890"), None, None, None, bj(11, 26, 15, 0, 3), "腾讯")
    bot.anchors["A50"] = (bj(11, 26, 15, 0), D("14000"))
    bot.a50_anchor_note, bot.a50_anchor_source = "15:00", "东方财富"
    bot.cn.a50 = m.IndexQuote("A50期货", D("14098"), D("13950"), None, None, None, bj(11, 26, 15, 31), "东方财富")  # its last print 15:31
    o = bot.sse_odds(bj(11, 26, 16, 29))
    assert isinstance(o, m.CloseOdds) and "分钟未更新" in o.warn, o  # 58 minutes old in the session: held (as before)
    for minute in (31, 40, 44):
        o = bot.sse_odds(bj(11, 26, 16, minute))
        assert isinstance(o, str) and "未更新" in o, (minute, o)  # the break: judged as at 16:30 — before, priced unflagged and traded
    assert m.a50_break_end(bj(11, 26, 16, 40)) == bj(11, 26, 16, 30)
    assert m.a50_break_end(bj(11, 26, 16, 30)) is None and m.a50_break_end(bj(11, 26, 16, 45)) is None and m.a50_break_end(bj(11, 26, 12, 0)) is None
    bot.cn.a50 = m.IndexQuote("A50期货", D("14098"), D("13950"), None, None, None, bj(11, 26, 16, 29), "东方财富")  # fresh at 16:30
    o = bot.sse_odds(bj(11, 26, 16, 40))
    assert isinstance(o, m.CloseOdds) and not o.warn, o  # it stands for the break, as it should


def hsi_month_unknown() -> None:
    """① An HSI futures print or anchor of no known contract month (Eastmoney's 恒指主连): approximate — nothing suggested."""
    now, day = bj(11, 25, 21, 0), dt.date(2026, 11, 25)
    bot = bot_at(now, SYMBOLS="UNITREEUSDT", SSE_INDEX="off", KOSPI_INDEX="off", PROB_VOL="HSI=1.3")
    close_ms = bj(11, 25, 16, 10)
    bot.hsi_daily.daily[day] = D("25000")
    bot.store.put("anchor:HSI", [close_ms, "25000", "16:10 现货收市时", "11/2026", close_ms + 2000, close_ms - 1000])
    raw = json.dumps({"data": {"f43": 25250.0, "f60": 25200.0, "f86": (now - 5000) // 1000, "f58": "恒指主连", "f57": "HSI_M"}}).encode()
    eastmoney = m.IndexFutures.parse_futures("东方财富", raw, now)
    anchor, note, approximate = bot.hsi_anchor(eastmoney, day, now)
    assert anchor == D("25000") and approximate and "合约月份未知" in note, (anchor, note, approximate)
    bot.hsi.quote = eastmoney
    o = bot.hsi_odds(now)
    assert isinstance(o, m.CloseOdds) and o.warn and "合约月份未知" in o.proxy_note, o  # (before: exact — a roll's spread read as a move)
    etnet = m.FuturesQuote("恒指期货(11/2026)夜市", D("25250"), D("25200"), None, None, None, now - 5000, "etnet", session="夜市", fetched_ms=now)
    anchor, note, approximate = bot.hsi_anchor(etnet, day, now)
    assert anchor == D("25000") and not approximate and "合约月份未知" not in note, note  # the same month named on both: exact
    bot.store.put("anchor:HSI", [close_ms, "25000", "16:10 现货收市时", "", close_ms + 2000, close_ms - 1000])  # an anchor without one
    assert bot.hsi_anchor(etnet, day, now)[2]


def start_price_of_another() -> None:
    """① A start price a record names another market for is never this market's."""
    category = {"id": "c", "markets": [{"id": "A", "title": "a"}, {"id": "B", "marketData": {"marketId": "B", "startPrice": 25500}}]}
    assert m.json_start_price(category, "A") is None and m.json_start_price(category, "B") == D("25500")  # (before: A got B's 25500)
    assert m.json_start_price({"id": "c", "markets": [{"id": "B", "startPrice": 25500}]}, "A") is None
    assert m.json_start_price({"id": "c7", "startPrice": 100, "markets": [{"id": "7"}]}, "7") == D("100")  # the category's own figure
    assert m.json_start_price({"a": {"priceToBeat": "3"}}, "9") == D("3")
    assert m.json_start_price({"marketData": [{"marketId": "5", "startPrice": 1}, {"marketId": "6", "startPrice": 2}]}, "6") == D("2")


async def lunch_break() -> None:
    """① The lunch break: no taker on a daily card, whatever SIM_TAKER_SESSION says (in session and after hours: as before)."""
    day = dt.date(2026, 11, 24)

    async def at(now):
        bot = bot_at(now)
        remaining = m.session_remaining("hk", now, None)[0]
        spot = D(str(round(25000 * math.exp(statistics.NormalDist().inv_cdf(0.80) * 0.012 * math.sqrt(remaining)), 2)))
        hsi = m.close_odds("恒生指数", D("25000"), spot, 0.012, remaining, day, D("0.01"), "昨收", f"现货 {spot}（盘中直接用现货）", "σ")
        bot.odds_items = lambda now_ms, only=None: [("恒生指数", hsi)]
        slug = m.predict_slug(bot.config.predict_slugs["HSI"], day)
        bot.predict.books["HSI"] = m.PredictBook("HSI", slug, "9HSI", "t", ((D("0.40"), D("500")),), ((D("0.55"), D("500")),), now, 200)
        mk = next(x for x in bot.sim_markets(now) if x.kind == "close")
        bot.sim_ran = -1e9
        await bot.sim_step(now)
        return bot, mk

    bot, mk = await at(bj(11, 24, 12, 15))
    assert not bot.config.sim_taker_session and mk.lunch and bot.sim_taker_closed(mk) == "标的午休，不吃单", bot.sim_taker_closed(mk)
    assert not bot.sim_trades(), bot.sim_trades()  # (before: 200 涨 bought at 55.9¢ on the 11:59 print)
    bot, mk = await at(bj(11, 24, 10, 30))
    assert not mk.lunch and bot.sim_taker_closed(mk) == "" and bot.sim_trades(), "in session: taken as ever"


def day_switch_display() -> None:
    """② After the close the card's target is the next session: the finished day's book is not set against it."""
    now, friday, monday = bj(11, 27, 16, 15), dt.date(2026, 11, 27), dt.date(2026, 11, 30)
    bot = bot_at(now, SYMBOLS="UNITREEUSDT")
    odds = m.close_odds("恒生指数", D("25000"), D("25000"), 0.012, 1.0, monday, D("0.01"), "11-27 收盘", "恒指期货 / 16:10 现货收市时 → 0%", "σ", mode="盘后")
    stem = bot.config.predict_slugs["HSI"]
    bot.predict.slugs["HSI"] = m.predict_slug(stem, friday)
    bot.predict.books["HSI"] = m.PredictBook("HSI", m.predict_slug(stem, friday), "1", "t", ((D("0.005"), D("500")),), ((D("0.01"), D("500")),), now)
    page = bot.predict_payload("恒生指数", odds, now)
    assert "盘口还是上一场的（11-30 的场次还没读到）" in page["error"] and "edges" not in page, page  # (before: 吃涨 +48.98¢, the best)
    assert bot.daily_book("HSI", "暂无报价")[0] is not None, "odds without a target: the book as it is (compared with nothing)"
    bot.predict.books["HSI"] = m.PredictBook("HSI", m.predict_slug(stem, monday), "2", "t", ((D("0.48"), D("500")),), ((D("0.52"), D("500")),), now)
    page = bot.predict_payload("恒生指数", odds, now)
    assert not page["error"] and page["edges"], page  # the new day's own book: compared as ever


def kospi_stuck() -> None:
    """② KOSPI's session over and the quote still the day before's: the finished day is not priced from it."""
    bot = bot_at(kr(11, 27, 15, 29), SYMBOLS="SKHYNIXUSDT", HSI_FUTURES="off", SSE_INDEX="off", PROB_VOL="KOSPI=2",
                 KOSPI_BETA_DYNAMIC="off", KOSPI_BETA="1")
    prev, today = dt.date(2026, 11, 26), dt.date(2026, 11, 27)
    bot.kospi.quote = m.IndexQuote("KOSPI", D("5000"), D("4990"), None, None, None, kr(11, 26, 15, 30, 20), "Naver", fetched_ms=kr(11, 26, 15, 40))
    bot.kospi.daily[prev] = D("5000")
    bot.anchors["KOSPI"] = (m.Bot.kospi_day_close_ms(prev), D("1000"))
    bot.kospi_anchor_note = "15:30 一分钟K"
    for hour, minute in ((15, 33), (15, 35), (15, 44)):
        now = kr(11, 27, hour, minute)
        bot.hl.quotes["KR200"] = m.HlQuote("xyz:KR200", D("1020"), None, D("1020"), None, None, now - 20_000)
        o = bot.kospi_odds(now)
        assert isinstance(o, str) and "11-27 已收盘，收盘价还没读到" in o, (hour, minute, o)  # (before: 涨 100.0¢, and a "新机会" alert)
    now = kr(11, 27, 7, 0)  # before today's session: today's close from the night's KR200 move, as ever
    bot.hl.quotes["KR200"] = m.HlQuote("xyz:KR200", D("1020"), None, D("1020"), None, None, now - 20_000)
    o = bot.kospi_odds(now)
    assert isinstance(o, m.CloseOdds) and o.target == today, o


def thin_depth() -> None:
    """② A buy the book cannot fill for the trade size is shown, marked 深度不足 — never the best suggestion."""
    costs = m.EdgeCosts(fee_bps=200, notional=100.0)
    thin = m.PredictBook("X", "s", "1", "t", (), ((D("0.49"), D("1")),), 0)
    edges = m.book_edges(0.85, thin, costs)
    taker = next(e for e in edges if not e.maker)
    assert taker.short and taker.edge > 0.3 and m.best_edge(edges, 0.02) is None, edges  # (before: 吃涨 +35.02¢, best, for $0.49)
    deep = m.PredictBook("X", "s", "1", "t", (), ((D("0.49"), D("1000")),), 0)
    edges = m.book_edges(0.85, deep, costs)
    assert m.best_edge(edges, 0.02) is next(e for e in edges if not e.maker)  # the book fills it: the best, as ever
    page = Path(m.__file__).read_text(encoding="utf-8")
    assert "bestOf(pool.filter(e=>e.maker||!e.short),need)" in page and "e.edge>=bar&&(e.maker||!e.short)" in page  # the page alike


def calib_by_day() -> None:
    """③ The stock cards' σ-factor check: each target day one unit of weight, and by CALIB_WALK_MARGIN."""
    sigma, ref = 0.03, 100.0

    def snap(day, k, close, t0):
        gap = 0.01
        eff = ref * math.exp(gap)
        return {"key": "HK0625USDT", "t": t0 + k, "target": day, "mode": "盘后", "ref": ref, "ref_raw": ref, "eff": eff, "move": gap,
                "beta": 1.0, "sigma": sigma, "sigma_raw": sigma, "R": 1.0, "close": close, "y": math.log(close / ref),
                "hit": 1.0 if close > ref else 0.5 if close == ref else 0.0}

    def rows(long_day_snapshots):
        out, start = [], dt.date(2026, 9, 1)
        for i in range(15):
            day = (start + dt.timedelta(days=i)).isoformat()
            if i < 10:  # training: σ too wide (residuals ±0.5 σ): a factor near 0.7
                close, n = ref * math.exp(0.01 + (0.5 if i % 2 else -0.5) * sigma), 10
            elif i < 14:  # four test days the sharper σ helps
                close, n = ref * math.exp(0.01 + 0.3 * sigma), 10
            else:  # one long day (a weekend's snapshots) it hurts
                close, n = ref * math.exp(0.01 - 0.6 * sigma), long_day_snapshots
            out += [snap(day, k, close, i * 10_000) for k in range(n)]
        return out

    for long_day in (10, 60):
        walk = m.calib_walk_scores(rows(long_day))
        assert m.calib_walk_passes(walk), (long_day, walk)  # the long day counts once (before: 60 snapshots turned it to "no")
    assert m.CALIB_WALK_MARGIN == 0.01
    assert not m.calib_walk_passes(((0.200, 0.6), (0.1985, 0.6), 10)) and m.calib_walk_passes(((0.200, 0.6), (0.1975, 0.6), 10))
    assert not m.calib_walk_passes(None)


def market_price_two_sided() -> None:
    """③ The market price a snapshot keeps (/calib's model against the market): both sides, not crossed."""
    now, day = bj(11, 26, 10, 0), dt.date(2026, 11, 26)
    bot = bot_at(now)
    slug = m.predict_slug(bot.config.predict_slugs["SSE"], day)
    for bids, asks, want in ((((D("0.02"), D("10")),), (), None), ((), ((D("0.97"), D("10")),), None),
                             (((D("0.60"), D("10")),), ((D("0.40"), D("10")),), None), (((D("0.40"), D("10")),), ((D("0.44"), D("10")),), 0.42)):
        bot.predict.books["SSE"] = m.PredictBook("SSE", slug, "1", "t", bids, asks, now)
        got = bot.predict_mid("SSE", slug, now)
        assert (got is None and want is None) or abs(got - want) < 1e-9, (bids, asks, got)


async def main() -> None:
    await strike_far_off()
    a50_break()
    hsi_month_unknown()
    start_price_of_another()
    await lunch_break()
    day_switch_display()
    kospi_stuck()
    thin_depth()
    calib_by_day()
    market_price_two_sided()


asyncio.run(main())
print("DAILY_AUDIT_OK")
