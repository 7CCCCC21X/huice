import asyncio, os, re, sys, math, time, datetime as dt
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import retired  # 1.95.0: the October ladders left main's table when their window ended; they stay this suite's examples
D = m.D
LIVE = retired.RANGE_2027  # the two "before 2027", listed through 1.155.60 (over on 12-31 and off main's table in 1.155.61: main.RANGE_SETTLED; November's four in 1.155.51: retired.RANGE_NOVEMBER)
retired.install()
BTC, ETH, SOL, HYPE, BTC27, ZEC27 = m.RANGE_MARKETS
H = 3_600_000
utc = lambda *a: int(dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp() * 1000)

# --- the table main runs with. 1.95.0: the October ladders ended 10-31 23:59 ET and were taken out, as every market whose
# window is over, November's taking their place (1.95.0 / 1.96.0) until they ended 11-30 23:59 ET (out in 1.155.51)
NOV = retired.RANGE_NOVEMBER
BTC11, ETH11, SOL11, HYPE11 = NOV
assert LIVE == (BTC27, ZEC27) and [s.key for s in LIVE] == ["BTC-HIT-2027", "ZEC-HIT-2027"] and [s.key for s in NOV] == ["BTC-HIT-11", "ETH-HIT-11", "SOL-HIT-11", "HYPE-HIT-11"]
assert [s.slug for s in NOV] == [f"what-price-will-{c}-hit-in-november-2026" for c in ("bitcoin", "ethereum", "solana", "hyperliquid")]
assert [(s.symbol, s.venue) for s in NOV] == [("BTCUSDT", "spot"), ("ETHUSDT", "spot"), ("SOLUSDT", "spot"), ("HYPEUSDT", "futures")]
assert [s.name for s in NOV] == ["BTC 11月价格", "ETH 11月价格", "SOL 11月价格", "HYPE 11月价格"]
assert [s.default_dir for s in NOV] == ["down", "up", "up", "up"]  # as each coin's October rules came (each level's own rules decide)
# "from 00:00 AM ET on the first day to 11:59 PM ET on the last": 11-01 00:00 is still daylight time (it ends at 02:00
# that Sunday), 11-30 23:59 is standard time; whole hours either way, so the hourly candles cover the window exactly
assert ETH11.start_ms == utc(2026, 11, 1, 4, 0) and ETH11.end_ms == utc(2026, 12, 1, 4, 59) and ETH11.start_ms % H == 0
assert all((s.start_ms, s.end_ms) == (ETH11.start_ms, ETH11.end_ms) for s in NOV)
assert ETH11.label(ETH11.start_ms) == "11-01 00:00 ET（北京 11-01 12:00）" and ETH11.label(ETH11.end_ms) == "11-30 23:59 ET（北京 12-01 12:59）"
assert all(s.end_ms > utc(2026, 12, 25) for s in LIVE)  # nothing listed had ended when the ended ones were taken out

# --- the four October markets as their rules state them -----------------------------------------------------------
assert BTC.start_ms == utc(2026, 10, 1, 4, 0) and BTC.end_ms == utc(2026, 11, 1, 3, 59)  # 10-01 00:00 → 10-31 23:59 EDT
assert all(s.start_ms == BTC.start_ms and s.end_ms == BTC.end_ms for s in m.RANGE_MARKETS[:4])
assert [s.slug for s in m.RANGE_MARKETS[:4]] == [f"what-price-will-{c}-hit-in-october-2026" for c in ("bitcoin", "ethereum", "solana", "hyperliquid")]
assert [(s.symbol, s.venue) for s in m.RANGE_MARKETS] == [("BTCUSDT", "spot"), ("ETHUSDT", "spot"), ("SOLUSDT", "spot"), ("HYPEUSDT", "futures"), ("BTCUSDT", "spot"), ("ZECUSDT", "spot")]
# the rules each category came with: BTC's "final Low ≤", the others' "final High ≥" (each market's own rules decide)
assert [s.default_dir for s in m.RANGE_MARKETS] == ["down", "up", "up", "up", "up", "up"]
assert [s.name for s in m.RANGE_MARKETS] == ["BTC 10月价格", "ETH 10月价格", "SOL 10月价格", "HYPE 10月价格", "BTC 2027前价格", "ZEC 2027前价格"]
# 1.84.0: the "before 2027" cards — BTC from 11-24-2025 14:00 EST to 12-31-2026 23:59 EST (a High at or over the level); ZEC
# to the same end from the market's creation, read from Predict (start_ms 0)
assert (BTC27.slug, ZEC27.slug) == ("what-price-will-bitcoin-hit-before-2027", "what-price-will-zcash-hit-before-2027")
assert BTC27.start_ms == m.et_ms(2025, 11, 24, 14, 0, -5) and BTC27.start_ms % H == 0 and BTC27.end_ms == ZEC27.end_ms == m.TOUCH_DEADLINE_MS and ZEC27.start_ms == 0
assert BTC27.label(BTC27.start_ms) == "11-24 14:00 ET（北京 11-25 03:00）" and BTC27.label(BTC27.end_ms) == "12-31 23:59 ET（北京 01-01 12:59）"
assert BTC.label(BTC.start_ms) == "10-01 00:00 ET（北京 10-01 12:00）" and BTC.label(BTC.end_ms) == "10-31 23:59 ET（北京 11-01 11:59）"

# --- a level from a market's title or question --------------------------------------------------------------------
levels = {"↑ 130,000": "130000", "↓ $100k": "100000", "$4.5K": "4500", "130K": "130000", "↑ 0.5": "0.5", "↓ 87.5": "87.5",
          "Will Solana reach $250 in October 2026?": "250", "Will Bitcoin dip to $95,000 in October?": "95000",
          "Will Ethereum hit $5,000 in October 2026?": "5000", "HYPE ↑ $60": "60", "Will Hyperliquid reach $62.5?": "62.5",
          "October 2026 ↑ 130k": "130000", "BTC above 130000 by Oct 31, 2026": "130000", "↑ $102,500": "102500"}
for title, want in levels.items():
    assert m.price_level(title) == D(want), (title, m.price_level(title))
for title in ("Yes", "October 2026", "Other", ""):
    assert m.price_level(title) is None, title
assert [m.level_label(v) for v in (130000, D("4500"), 250, 62.5, 102500, 0.85, 2800)] == \
    ["$130k", "$4.5k", "$250", "$62.5", "$102.5k", "$0.85", "$2.8k"]

# --- its direction: the market's own rules first, then its title or question; nothing guessed ---------------------
RULES = ('This market will resolve to "Yes" if any Binance 1 minute candle for {pair} during the month specified in the title '
         "(from 00:00 AM ET on the first day to 11:59 PM ET on the last) has a final {kind} price equal to or {cmp} than the "
         'price specified in the title. Otherwise, this market will resolve to "No".')
LOW, HIGH = RULES.format(pair="BTC/USDT", kind="Low", cmp="lower"), RULES.format(pair="ETH/USDT", kind="High", cmp="greater")
assert m.level_direction(LOW) == ("down", "规则") and m.level_direction(HIGH) == ("up", "规则")
assert m.level_direction(HIGH, "↓ 2,800") == ("down", "冲突")  # an arrow against the rules: shown as the arrow says, never suggested
assert m.level_direction(LOW, "↑ 130,000", "Will Bitcoin reach $130,000 in October 2026?") == ("up", "冲突")
assert m.level_direction(LOW, "$95,000", "Will Bitcoin reach $95,000 in October?") == ("down", "规则")  # a word is weaker than the rules
assert m.level_direction('has a final "High" price equal to or greater than') == ("up", "规则")  # quoted, as some rules spell it
assert m.level_direction("any 1 minute candle has a Low price equal to or less than the price") == ("down", "规则")
assert m.level_direction(LOW + " " + HIGH, "↓ $100k") == ("down", "标题")  # rules naming both say nothing about this market
assert m.level_direction("", "↑ 130,000") == ("up", "标题") and m.level_direction("", "$95k", "Will Bitcoin dip to $95,000?") == ("down", "标题")
assert m.level_direction("", "$250", "Will Solana reach $250 in October?") == ("up", "标题")
assert m.level_direction("", "$130k", "Will Bitcoin hit $130k in October?") == ("", "")  # "hit" says neither

# --- the touch model both ways: the textbook first-passage formula for a Brownian motion with drift μ = −σ²/2 ---------
def first_passage(barrier, mu, sigma, years):
    """P(the running max of μt + σW reaches barrier > 0 before T); a downward barrier by symmetry."""
    if barrier < 0:
        return first_passage(-barrier, -mu, sigma, years)
    s = sigma * math.sqrt(years)
    return m.norm_cdf((-barrier + mu * years) / s) + math.exp(2 * mu * barrier / sigma ** 2) * m.norm_cdf((-barrier - mu * years) / s)
for spot, level, sigma, years in ((112000, 100000, 0.45, 0.08), (3.1, 2.2, 1.1, 0.5), (60, 59.5, 0.9, 0.01)):
    want = first_passage(math.log(level / spot), -sigma ** 2 / 2, sigma, years)
    assert abs(m.low_probability(spot, level, sigma, years) - want) < 1e-12, (spot, level)
    up = first_passage(math.log(spot * spot / level / spot), -sigma ** 2 / 2, sigma, years)
    assert abs(m.hit_probability(spot, spot * spot / level, sigma, years) - up) < 1e-12
assert m.low_probability(100, 100, 0.5, 0.1) == 1.0 and m.low_probability(90, 100, 0.5, 0.1) == 1.0  # at or below already
assert m.low_probability(110, 100, 0.5, 0) == 0.0 and m.low_probability(110, 100, 0, 0.1) == 0.0
p = [m.low_probability(112000, level, 0.4, 0.08) for level in (110000, 105000, 100000, 90000)]
assert p == sorted(p, reverse=True) and 0.8 < p[0] < 1 and p[-1] < 0.1, p
assert m.low_probability(112000, 100000, 0.6, 0.08) > p[2] and m.low_probability(112000, 100000, 0.4, 0.04) < p[2]
assert abs(m.low_probability(100, 99.9999, 0.3, 1) - 1) < 1e-3  # a level next to the price is all but certain

# --- RangeMarket: a fake Binance (spot and futures answer alike) ------------------------------------------------------
START = BTC.start_ms
NOW = START + 50 * H + 10 * 60_000   # 10-03 02:10 EDT, the window's 51st hour running
PEAK, DIP, RUN = START + 10 * H, START + 30 * H, NOW - NOW % H


def bars(base=112000.0, peak=118500.0, dip=108000.0, running_high=119200.0):
    """Hourly klines from long before the window to the running hour: closes alternate ±0.4% (σ ≈ 37%); a spike to
    125k and a slump to 90k the hour before the window opens (never counted), the month's high ten hours in, its low
    thirty hours in, and a new high in the running hour."""
    out = []
    for t in range(START - 800 * H, NOW, H):
        close = base * (1.004 if t // H % 2 else 1.0)
        high, low = close * 1.001, close * 0.999
        if t == START - H: high, low = 125000.0, 90000.0
        if t == PEAK: high = peak
        if t == DIP: low = dip
        if t == RUN: high = running_high
        out.append([t, f"{close:.2f}", f"{high:.2f}", f"{low:.2f}", f"{close:.2f}", "1", t + H - 1, "0", 1, "0", "0", "0"])
    return out


def world(price="112050.4", rows=None):
    calls = []
    rows = bars() if rows is None else rows

    async def get(path, **params):
        calls.append((path, params))
        if path == "ticker/price":
            return {"symbol": params["symbol"], "price": price}
        assert path == "klines" and params["interval"] == "1h", (path, params)
        if "startTime" in params:  # Binance: bars opening inside [startTime, endTime], oldest first
            picked = [r for r in rows if params["startTime"] <= r[0] <= params["endTime"]]
            return picked[:params["limit"]]
        return rows[-params["limit"]:]
    return get, calls


async def run():
    store = m.Store(":memory:")
    rm = m.RangeMarket(store, BTC)
    rm.get, calls = world()
    await rm.refresh(NOW)
    assert rm.error == "" and rm.price == D("112050.4") and rm.priced_ms == NOW and rm.sigma_ms == NOW, rm.error
    assert 0.33 < rm.sigma < 0.42, rm.sigma
    # finished hours persisted; the running hour counts at once but is kept apart (it is read again until it is over)
    OPEN = float(next(r for r in bars() if r[0] == START)[1])  # the window's first price (not the 125k / 90k hour before it)
    assert rm.history == {"start": START, "through": RUN, "open": OPEN, "high": 118500.0, "high_at": PEAK, "low": 108000.0,
                          "low_at": DIP}, rm.history
    assert rm.reference() == OPEN
    assert rm.running == {"open": RUN, "high": 119200.0, "low": float(bars()[-1][3])} and rm.scanned_ms == NOW
    assert rm.extremes() == (119200.0, 108000.0) and rm.marks() == {"high": 119200.0, "high_at": RUN, "low": 108000.0, "low_at": DIP}
    assert rm.reached(D("119000"), "up") and not rm.reached(D("120000"), "up")
    assert rm.reached(D("108000"), "down") and not rm.reached(D("107999"), "down")
    # P(Yes): 1 once reached; else the touch model from the live price over what is left of the window
    years = (rm.window_end - NOW) / m.YEAR_MS
    assert rm.probability(D("118000"), "up", NOW) == 1.0 and rm.probability(D("108500"), "down", NOW) == 1.0
    assert rm.probability(D("125000"), "up", NOW) == m.hit_probability(112050.4, 125000.0, rm.sigma, years)
    assert rm.probability(D("100000"), "down", NOW) == m.low_probability(112050.4, 100000.0, rm.sigma, years)
    assert 0 < rm.probability(D("125000"), "up", NOW) < rm.probability(D("120000"), "up", NOW) < 1
    assert 0 < rm.probability(D("100000"), "down", NOW) < rm.probability(D("105000"), "down", NOW) < 1
    swing = rm.model_swing(D("125000"), "up", NOW, rm.probability(D("125000"), "up", NOW))
    assert 0.01 < swing < 0.2 and rm.model_swing(D("118000"), "up", NOW, 1.0) == 0.0, swing
    # the live price is part of the extremes while it is read inside the window
    rm.price = D("119500")
    assert rm.extremes()[0] == 119500.0 and rm.marks()["high_at"] == RUN and rm.probability(D("119400"), "up", NOW) == 1.0
    rm.price = D("112050.4")
    # a stale price prices nothing (levels reached stay reached)
    assert rm.probability(D("125000"), "up", NOW + rm.PRICE_STALE_MS + 1) is None and rm.probability(D("118000"), "up", NOW + rm.PRICE_STALE_MS + 1) == 1.0
    assert rm.advice_problem(NOW) == "" and not rm.complete()

    # the next scan reads only the new hours, and persists the hour that was running
    n = len(calls)
    await rm.scan(NOW + 2 * H)
    assert [c for c in calls[n:] if c[0] == "klines"] == [("klines", {"symbol": "BTCUSDT", "interval": "1h", "startTime": RUN,
                                                                   "endTime": NOW + 2 * H - 1, "limit": 1000})], calls[n:]
    assert rm.history["high"] == 119200.0 and rm.history["high_at"] == RUN and rm.history["through"] == NOW - NOW % H + H, rm.history
    assert rm.running == {}  # the fake has no newer bar: nothing running
    # the store survives a restart; a record from another window is ignored
    again = m.RangeMarket(store, BTC)
    assert again.history["high"] == 119200.0 and again.extremes() == (119200.0, 108000.0)
    saved = store.get(f"range:{BTC.slug}")
    store.put(f"range:{BTC.slug}", {"start": START - 31 * 24 * H, "through": START, "high": 1.0})
    assert again.history == {} and again.extremes() == (None, None)
    store.put(f"range:{BTC.slug}", saved)

    # why nothing may be suggested: extremes not read up to now, σ a day old, the window over
    rm.scanned_ms = NOW - rm.SCAN_STALE_MS - 1
    assert rm.advice_problem(NOW).startswith("本月最高/最低核验停在 10-03 ") and rm.advice_problem(NOW).endswith("；暂不给建议")
    rm.scanned_ms, rm.sigma_ms = NOW, NOW - m.DAY_MS - 1
    assert rm.advice_problem(NOW) == "波动率超过一天未更新；暂不给建议"
    rm.sigma_ms = NOW
    assert rm.advice_problem(rm.window_end) == "窗口已结束，等待结算"
    # once the window is over an open level is worth 0, but only when every hour of it has been read
    assert rm.probability(D("125000"), "up", rm.window_end) is None and rm.probability(D("118000"), "up", rm.window_end) == 1.0
    # nothing to read before the window opens
    early = m.RangeMarket(m.Store(":memory:"), BTC)
    early.get, ecalls = world()
    await early.scan(START - 60_000)
    early.sigma_ms = START - 60_000
    assert early.history == {} and ecalls == [] and early.advice_problem(START - 60_000) == ""  # no extremes to wait for yet

    # --- after the window: its last hour counts, later hours never do; the record is then complete ------------------
    ended = m.dataclasses.replace(BTC, slug="range-ended", end_ms=START + 20 * H - 60_000)  # "…23:59": the 20th hour's last minute
    done = m.RangeMarket(m.Store(":memory:"), ended)
    done.get, _ = world(rows=bars(peak=118500.0) + [])
    await done.scan(NOW)
    assert done.history["through"] == done.window_end == START + 20 * H and done.complete(), done.history
    # an error object instead of candles is not "no trades": the window stays unread
    broken = m.RangeMarket(m.Store(":memory:"), ended)
    async def error_object(path, **params):
        return {"code": -1003, "msg": "Too many requests"}
    broken.get = error_object
    try:
        await broken.scan(NOW); assert False
    except m.RemoteError as error:
        assert "格式异常" in str(error) and not broken.complete() and broken.history == {}
    assert done.history["high"] == 118500.0 and done.history["low"] > 108000.0 and done.running == {}, done.history  # the dip came later
    done.price, done.priced_ms, done.sigma, done.sigma_ms = D("100000"), NOW, 0.4, NOW  # read after the window: not part of it
    assert done.extremes()[1] > 100000.0 and done.probability(D("105000"), "down", NOW) == 0.0
    assert done.probability(D("118000"), "up", NOW) == 1.0  # reached inside the window
    done.priced_ms = ended.end_ms + 30_000  # read during the window's last minute: it counts
    assert done.extremes()[1] == 100000.0
    # the last hour itself counts
    last = m.RangeMarket(m.Store(":memory:"), m.dataclasses.replace(ended, slug="range-last", end_ms=PEAK + H - 60_000))
    last.get, _ = world()
    await last.scan(NOW)
    assert last.history["high"] == 118500.0 and last.history["high_at"] == PEAK and last.complete()

    # --- a failing source: the error is shown; the other parts still refresh ---------------------------------------
    flaky = m.RangeMarket(m.Store(":memory:"), BTC)
    good, _ = world()
    async def no_price(path, **params):
        if path == "ticker/price":
            raise m.RemoteError("HTTP 451: 部署所在地或接口访问受限")
        return await good(path, **params)
    flaky.get = no_price
    await flaky.refresh(NOW)
    assert flaky.price is None and flaky.sigma and flaky.history["high"] == 118500.0 and flaky.error.startswith("价格：HTTP 451"), flaky.error
    assert flaky.probability(D("125000"), "up", NOW) is None and flaky.probability(D("118000"), "up", NOW) == 1.0
    # σ that cannot be measured is asked for again a minute later (not on every 5-second tick); once known, 5 minutes
    novol = m.RangeMarket(m.Store(":memory:"), BTC)
    asked = []
    async def no_vol(path, **params):
        if path == "klines" and "startTime" not in params:
            asked.append(params)
            raise m.RemoteError("HTTP 451: 部署所在地或接口访问受限")
        return await good(path, **params)
    novol.get = no_vol
    await novol.refresh(NOW)
    await novol.refresh(NOW + 5_000)
    assert len(asked) == 1 and novol.sigma is None and "波动率：HTTP 451" in novol.error, novol.error
    assert abs(novol.times["vol"] - (time.monotonic() - m.RangeMarket.VOL_SECONDS + 60)) < 5
    novol.sigma = 0.4
    novol.times["vol"] = -1e9
    await novol.refresh(NOW + 10_000)
    assert len(asked) == 2 and abs(novol.times["vol"] - (time.monotonic() - m.RangeMarket.VOL_SECONDS + 300)) < 5
    assert "波动率：HTTP 451" in novol.error  # the reason stays on the card until σ is read again
    novol.get, novol.times["vol"] = good, -1e9
    await novol.refresh(NOW + 15_000)
    assert novol.error == "" and 0.33 < novol.sigma < 0.42

    # --- HYPE is a USDⓈ-M perpetual: its requests go to Binance futures, the others' to spot ----------------------
    urls = []
    async def fake_http(url, payload=None, timeout=15):
        urls.append(url)
        return {"code": -1121, "msg": "Invalid symbol."} if "BAD" in url else {"symbol": "HYPEUSDT", "price": "45.12"}
    async def fake_source(url, *a, **k):
        urls.append(url)
        return '{"symbol": "ETHUSDT", "price": "4100.5"}'
    real_http, real_source = m.http_json, m.fetch_source
    m.http_json, m.fetch_source = fake_http, fake_source
    try:
        assert (await m.RangeMarket(m.Store(":memory:"), HYPE).get("ticker/price", symbol="HYPEUSDT"))["price"] == "45.12"
        assert (await m.RangeMarket(m.Store(":memory:"), ETH).get("ticker/price", symbol="ETHUSDT"))["price"] == "4100.5"
        try:
            await m.binance_futures("ticker/price", symbol="BAD"); assert False
        except m.RemoteError as error:
            assert str(error) == "币安合约错误 -1121: Invalid symbol.", error
    finally:
        m.http_json, m.fetch_source = real_http, real_source
    assert urls[0] == "https://fapi.binance.com/fapi/v1/ticker/price?symbol=HYPEUSDT" and "/api/v3/ticker/price?symbol=ETHUSDT" in urls[1], urls

    # --- the bot: Predict levels, directions, the card --------------------------------------------------------------
    class FakeMarket:
        def __init__(self): self.config, self.paths = None, []
        def now_ms(self): return NOW
        async def get(self, path, **params):
            self.paths.append((path, params))
            return {"symbol": params.get("symbol"), "price": "45.12"}
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"})
    market = FakeMarket()
    bot = m.Bot(cfg, m.Store(":memory:"), market, None)
    targets = bot.predict_targets(NOW)
    assert all(targets[s.key] == s.slug and s.key in bot.predict.ladder_keys for s in m.RANGE_MARKETS)
    assert all(bot.predict.ladder_parse[s.key] is m.price_level for s in m.RANGE_MARKETS)
    zec = bot.range_payload(bot.ranges["ZEC-HIT-2027"], NOW)  # 1.84.0: a window from the market's creation, not learnt yet
    assert zec["ladder"]["window"] == "等待 Predict 的创建时间" and zec["ladder"]["window_word"] == "窗口内" and zec["missing"] == "等待币安行情", zec
    assert zec["ladder"]["hold"] == "等待 Predict 的创建时间；暂不给建议" and zec["close_ms"] == ZEC27.end_ms and zec["ladder"]["waiting"] == "等待 Predict 档位"
    btc27 = bot.range_payload(bot.ranges["BTC-HIT-2027"], NOW)
    assert btc27["ladder"]["window"] == "11-24 14:00 ET（北京 11-25 03:00）起" and btc27["ladder"]["window_word"] == "窗口内", btc27["ladder"]
    assert btc27["close_label"] == "12-31 23:59 ET（北京 01-01 12:59）这根 1 分钟 K 为止" and btc27["ladder"]["hold"].startswith("窗口内最高/最低核验停在 开始前")
    assert bot.range_payload(bot.ranges["ETH-HIT-10"], NOW)["ladder"]["window_word"] == "本月"
    # HYPE goes through the bot's own futures feed (BINANCE_BASE_URL, its rate-limit cooldown)
    assert (await bot.ranges["HYPE-HIT-10"].get("ticker/price", symbol="HYPEUSDT"))["price"] == "45.12"
    assert market.paths == [("/fapi/v1/ticker/price", {"symbol": "HYPEUSDT"})]
    q = lambda what: f"Will Bitcoin {what} in October 2026?"
    markets = [  # id, title, question, rules, outcome order
        ("21", "↑ 120,000", q("reach $120,000"), HIGH, "Yes"),
        ("22", "↓ 105,000", q("dip to $105,000"), LOW, "No"),        # lists "No" first: its book is No's
        ("23", "$118,000", "Bitcoin $118,000 in October 2026?", HIGH, "Yes"),  # only the rules say ↑
        ("24", "↓ 108,500", q("dip to $108,500"), LOW, "Yes"),
        ("25", "$100,000", "Bitcoin $100,000 in October 2026?", "", "Yes"),   # nothing says: below the month's first price, so ↓
        ("26", "Other", "Other", "", "Yes"),                                   # no level: left out
        ("29", "↑ 125,000", q("reach $125,000"), LOW, "Yes"),                 # a ↑ title under "Low ≤" rules: flagged, never suggested
        ("30", "↑ 160,000", q("reach $160,000"), HIGH, "Yes"),                # far out: a lone Yes ask at 99.8¢, no bids
        ("31", "↑ 110,000", q("reach $110,000"), HIGH, "Yes"),                # reached; its book is empty (no quotes at all)
    ]
    books = {"21": (["0.20", "500"], ["0.24", "500"]), "22": (["0.50", "500"], ["0.55", "500"]), "23": (["0.97", "500"], ["0.99", "500"]),
             "24": (["0.30", "500"], ["0.35", "500"]), "25": (["0.05", "500"], ["0.08", "500"]), "26": (["0.5", "1"], ["0.6", "1"]),
             "29": (["0.10", "500"], ["0.12", "500"]), "30": ([], ["0.998", "50"]), "31": ([], [])}

    async def fetch(url, payload=None):
        if url.endswith("/categories/" + BTC.slug):  # (REST alone, 1.155.15: the category's record holds its markets)
            return {"data": {"id": 77, "markets": [{"id": i, "conditionId": "0x" + i, "title": t, "question": qq} for i, t, qq, _, _ in markets]}}
        for i, t, qq, rules, first in markets:
            if url.endswith(f"/markets/{i}"):
                names = [first, "No" if first == "Yes" else "Yes"]
                return {"data": {"id": i, "status": "OPEN", "title": t, "question": qq, "description": rules,
                                 "outcomes": [{"name": names[0], "indexSet": 1}, {"name": names[1], "indexSet": 2}]}}
            if url.endswith(f"/markets/{i}/orderbook"):
                return {"data": {"bids": [books[i][0]] if books[i][0] else [], "asks": [books[i][1]] if books[i][1] else []}}
        if "/categories/" in url:
            raise m.RemoteError("HTTP 404: 接口请求失败")
        raise AssertionError(url)
    bot.predict.fetch = fetch
    await bot.predict.refresh({"BTC-HIT-10": BTC.slug}, force=True)
    rows = bot.predict.ladders["BTC-HIT-10"]
    assert [(r.target, r.market_id) for r in rows] == [(D("100000"), "25"), (D("105000"), "22"), (D("108500"), "24"),
                                                       (D("110000"), "31"), (D("118000"), "23"), (D("120000"), "21"),
                                                       (D("125000"), "29"), (D("160000"), "30")], rows
    assert rows[1].question == q("dip to $105,000") and "BTC-HIT-10" not in bot.predict.errors
    assert bot.predict.market_meta["21"][0]["rules"] == HIGH and bot.predict.market_meta["23"][0]["question"].startswith("Bitcoin $118,000")
    assert [bot.range_level(rm, r) for r in rows] == [("down", "推断"), ("down", "规则"), ("down", "规则"), ("up", "规则"), ("up", "规则"),
                                                      ("up", "规则"), ("up", "冲突"), ("up", "规则")]
    # a level nothing labels is guessed from the side of the month's first price it sits on (a ↓ level above that price
    # would have been reached at once); with no price at all, the category's default
    bare_row = m.LadderRow(D("130000"), "", "$130,000", None)
    assert bot.range_level(rm, bare_row) == ("up", "推断")
    assert bot.range_level(bot.ranges["BTC-HIT-10"], bare_row) == ("down", "默认")  # BTC's rules said "Low ≤"
    assert bot.range_level(bot.ranges["ETH-HIT-10"], bare_row) == ("up", "默认")
    bot.predict.ladders["BTC-HIT-10"] = [m.dataclasses.replace(r, book=m.dataclasses.replace(r.book, fetched_ms=NOW)) for r in rows]
    bot.ranges["BTC-HIT-10"] = rm

    item = bot.range_payload(rm, NOW)
    assert {k: item[k] for k in ("name", "symbol", "group", "kind", "close_ms", "quote_ms", "source")} == {
        "name": "BTC 10月价格", "symbol": "BTC-HIT-10", "group": "levels", "kind": "ladder", "close_ms": BTC.end_ms, "quote_ms": NOW,
        "source": "币安现货"} and "missing" not in item, item
    assert item["close_label"] == "10-31 23:59 ET（北京 11-01 11:59）这根 1 分钟 K 为止", item["close_label"]
    assert item["predict"]["url"].startswith("https://predict.fun/zh-cn/market/what-price-will-bitcoin-hit-in-october-2026")
    L = item["ladder"]
    assert {k: L[k] for k in ("kind", "price", "high", "low", "symbol", "venue", "window", "hold", "error")} == {
        "kind": "price", "price": "$112,050", "high": "$119,200", "low": "$108,000", "symbol": "BTCUSDT", "venue": "币安现货",
        "window": "10-01 00:00 ET（北京 10-01 12:00）起", "hold": "", "error": ""}, L
    assert L["high_at"] == m.stamp(RUN, seconds=False) and L["low_at"] == m.stamp(DIP, seconds=False) and L["through"] == m.stamp(NOW - NOW % H + H, seconds=False)
    assert abs(L["years"] - years) < 1e-12 and L["sigma"] == rm.sigma and "waiting" not in L
    r160, r125, r120, r118, r110, r1085, r105, r100 = L["rows"]  # high to low: the price sits between the ↑ and the ↓ levels
    assert [r["label"] for r in L["rows"]] == ["↑ $160k", "↑ $125k", "↑ $120k", "↑ $118k", "↑ $110k", "↓ $108.5k", "↓ $105k", "↓ $100k"]
    assert [(r["dir"], r["dir_source"]) for r in L["rows"]] == [("up", "规则"), ("up", "冲突"), ("up", "规则"), ("up", "规则"), ("up", "规则"),
                                                              ("down", "规则"), ("down", "规则"), ("down", "推断")]
    assert [r["dir_note"] == "" for r in L["rows"]] == [True, False, True, True, True, True, True, False]
    # only taker edges may be suggested on a price ladder: ↑ $120k's best is 吃Yes although 挂Yes is listed with a larger edge
    assert r120["makers"] is False and [e["label"] for e in r120["edges"] if e["best"]] == ["吃Yes"], r120["edges"]
    assert max(r120["edges"], key=lambda e: e["edge"])["label"] == "挂Yes"
    # the far level: a lone ask at 99.8¢ gives "挂No at 0.2¢ for +99.6¢" on paper; it is never best, framed or traded
    assert r160["fair"] < 0.01 and r160["bid"] is None and r160["ask"] == 0.998 and not any(e["best"] for e in r160["edges"]), r160
    assert {e["label"]: round(e["edge"], 3) for e in r160["edges"] if e["maker"]} == {"挂No": round(1 - r160["fair"] - 0.002, 3)}
    # reached, and the book has no quotes at all: nothing disputes it (the market is likely settled already)
    assert r110["fair"] == 1.0 and r110["touched"] is True and r110["error"] == "" and r110["bid"] is None and r110["ask"] is None, r110
    assert L["spot"] == 112050.4  # the page draws the price's own line between the ↑ and the ↓ levels
    # a title arrow against the rules text: priced as the title says, shown with the warning, never suggested
    assert r125["hold"] == r125["dir_note"] == m.RANGE_GUESS["冲突"] and r125["edges"] and not any(e["best"] for e in r125["edges"]), r125
    assert r125["fair"] == rm.probability(D("125000"), "up", NOW)
    # an open ↑ level: the touch model, the Yes book, the four directions, a suggestion
    assert r120["fair"] == rm.probability(D("120000"), "up", NOW) and abs(r120["dist"] - (120000 / 112050.4 - 1)) < 1e-12
    assert r120["bid"] == 0.20 and r120["ask"] == 0.24 and r120["hold"] == "" and r120["touched"] is False
    assert {e["label"] for e in r120["edges"]} == {"挂Yes", "挂No", "吃Yes", "吃No"} and any(e["best"] for e in r120["edges"]), r120
    assert r120["need"] >= r120["swing"] > 0 and r120["swing"] == rm.model_swing(D("120000"), "up", NOW, r120["fair"])
    # reached, and the book agrees: folded into the "已触及" line
    assert r118["fair"] == 1.0 and r118["touched"] is True and r118["error"] == ""
    # reached by our candles, but the book still trades at 30-35¢: flagged, never a +65¢ "edge"
    assert r1085["fair"] == 1.0 and "请核实" in r1085["error"] and "edges" not in r1085 and r1085["touched"] is False, r1085
    # an open ↓ level of a market listing "No" first: the book turned to Yes (Yes bid = 1 − No ask)
    assert r105["bid"] == 0.45 and r105["ask"] == 0.50 and r105["fair"] == rm.probability(D("105000"), "down", NOW) and r105["dist"] < 0
    # a level whose direction is only a guess: priced and shown, never suggested
    assert r100["hold"] == r100["dir_note"] == "这个市场的规则和标题都没写明上破还是下破，按档位在月初价格之上（↑）还是之下（↓）推断；只作参考"
    assert r100["edges"] and not any(e["best"] for e in r100["edges"])
    assert r100["fair"] == rm.probability(D("100000"), "down", NOW)

    # a market Predict settled before the window closed: its own result when readable, else reached (only a touch
    # settles one early); nothing is suggested on it any more
    row21 = next(r for r in bot.predict.ladders["BTC-HIT-10"] if r.market_id == "21")
    meta21 = bot.predict.market_meta["21"][0]
    bot.predict.market_meta["21"] = ({**meta21, "status": "RESOLVED"}, time.monotonic())
    assert bot.range_fair(rm, row21, "up", NOW) == 1.0
    assert bot.range_fair(rm, row21, "up", rm.window_end) is None  # after it: the data decides
    for name, want in (("Yes", 1.0), ("No", 0.0), ("50/50", 0.5)):
        resolved = {"index": None if name == "50/50" else 0, "name": name, "split": name == "50/50", "how": "outcomes.status"}
        bot.predict.market_meta["21"] = ({**meta21, "status": "RESOLVED", "resolved": resolved}, time.monotonic())
        assert bot.range_fair(rm, row21, "up", NOW) == want, name
    r = next(x for x in bot.range_payload(rm, NOW)["ladder"]["rows"] if x["label"] == "↑ $120k")
    assert r["hold"] == "Predict 已结算" and not any(e["best"] for e in r["edges"]) and r["fair"] == 0.5, r
    assert next(mk for mk in bot.sim_markets(NOW) if mk.market == f"{BTC.slug}#21").hold == "Predict 已结算"
    bot.predict.market_meta["21"] = (meta21, time.monotonic())
    # extremes not read up to now: every level waits, reached ones still show as reached
    rm.scanned_ms = NOW - rm.SCAN_STALE_MS - 1
    held = bot.range_payload(rm, NOW)["ladder"]
    assert held["hold"].startswith("本月最高/最低核验停在") and all(not any(e["best"] for e in r.get("edges", [])) for r in held["rows"])
    assert all(r["hold"] == held["hold"] for r in held["rows"] if "edges" in r)
    assert next(r for r in held["rows"] if r["label"] == "↑ $118k")["touched"] is True
    rm.scanned_ms = NOW
    # once the window is over nothing is suggested; open levels are unknown until its last hours are read, then 0
    after = bot.range_payload(rm, rm.window_end + 60_000)["ladder"]
    by = {r["label"]: r for r in after["rows"]}
    assert after["hold"] == "窗口已结束，等待结算" and by["↑ $120k"]["fair"] is None and by["↑ $118k"]["fair"] == 1.0
    assert "edges" not in by["↑ $120k"] and by["↑ $120k"]["bid"] == 0.20
    # a stale Binance price: the card says so; reached levels stay reached
    stale = bot.range_payload(rm, NOW + rm.PRICE_STALE_MS + 1)
    by = {r["label"]: r for r in stale["ladder"]["rows"]}
    assert stale["missing"].startswith("币安价格停在 ") and by["↑ $118k"]["fair"] == 1.0 and by["↑ $120k"]["fair"] is None
    # before any data: the card says what it waits for, and that Predict's levels are not in yet
    bare = bot.range_payload(bot.ranges["ETH-HIT-10"], NOW)
    assert bare["missing"] == "等待币安行情" and bare["ladder"]["rows"] == [] and bare["ladder"]["waiting"] == "等待 Predict 档位", bare
    assert bare["ladder"]["price"] == bare["ladder"]["high"] == "—" and bare["source"] == "币安现货"
    assert bot.range_payload(bot.ranges["HYPE-HIT-10"], NOW)["source"] == "币安合约"
    bot.predict.errors["SOL-HIT-10"] = f"Predict 上还没有这个市场（{SOL.slug}）"
    unlisted = bot.range_payload(bot.ranges["SOL-HIT-10"], NOW)  # the reason is on the card's Predict line, once
    assert unlisted["ladder"]["waiting"] == "等待 Predict 档位" and unlisted["predict"]["error"] == f"Predict 上还没有这个市场（{SOL.slug}）"
    del bot.predict.errors["SOL-HIT-10"]
    sol = m.RangeMarket(m.Store(":memory:"), SOL)
    sol.error = "价格：网络错误 (URLError)"
    assert bot.range_payload(sol, NOW)["missing"] == "等待币安行情（价格：网络错误 (URLError)）"

    # the page's list: the four cards (and the STRC stock market) in their own section, between 加密 and 市值阶梯
    payload = bot.odds_payload()
    groups = [i["group"] for i in payload["items"]]
    names = [i["name"] for i in payload["items"] if i["group"] == "levels"]
    assert names == ["BTC 10月价格", "ETH 10月价格", "SOL 10月价格", "HYPE 10月价格", "BTC 2027前价格", "ZEC 2027前价格", "STRC 触及 $100"] and groups.index("levels") > groups.index("crypto"), groups
    assert max(i for i, g in enumerate(groups) if g == "levels") < groups.index("ladder")
    m.json.dumps(payload)
    # BNB_TOUCH=off switches them off with the other crypto markets
    off = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
                                   "BNB_TOUCH": "off"}), m.Store(":memory:"), FakeMarket(), None)
    assert not any(i["group"] == "levels" for i in off.odds_payload()["items"])
    assert "BTC-HIT-10" not in off.predict_targets(NOW) and "BTC-HIT-10" not in off.predict.ladder_keys
    assert "价格阶梯" not in [name for name, _ in off.reference_jobs()] and "价格阶梯" in [name for name, _ in bot.reference_jobs()]

    # --- the paper trader sees every priced level exactly as the card does -----------------------------------------
    sims = {mk.market: mk for mk in bot.sim_markets(NOW) if mk.kind == "range"}
    assert set(sims) == {f"{BTC.slug}#{i}" for i in ("21", "22", "23", "24", "25", "29", "30", "31")}, sorted(sims)
    assert sims[f"{BTC.slug}#29"].hold == "标题与规则的方向相反"
    assert all(not mk.makers for mk in sims.values()) and sims[f"{BTC.slug}#30"].hold == ""
    # the paper trader buys the taker at ↑ $120k (+25¢) and never the far level's 挂No at 0.2¢; the alerts say the same
    await bot.sim_step(NOW)
    assert bot.sim_trades() == {}  # price ladders are outside the paper trader's default scope (SIM_MARKETS=close)
    bot.config = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
                                    "SIM_MARKETS": "range", "SIM_WAYS": "both", "SIM_TAKER_HOLD_RANGE_SECONDS": "0"})  # even with makers allowed: a ladder level takes none (1.94.0: bought at once here, not after the ladder's 30 s wait)
    bot.sim_ran = -1e9
    await bot.sim_step(NOW)
    trades = bot.sim_trades()
    assert set(trades) == {f"{BTC.slug}#21|up|吃"}, sorted(trades)
    assert trades[f"{BTC.slug}#21|up|吃"]["maker"] is False and trades[f"{BTC.slug}#21|up|吃"]["edge"] > 0.2
    await bot.edge_alerts(NOW)
    bot.edge_ran = -1e9
    await bot.edge_alerts(NOW + 61_000)  # the edge held for the confirmation time: announced
    alerts = bot.store.get("edgealerts", {})
    text = alerts[f"{BTC.slug}#21"]["alert"]["text"].replace(m.B0, "").replace(m.B1, "")  # without the bold markers
    assert text.startswith("🟢 新机会｜BTC 10月价格 ↑ $120k\n吃Yes @ 24.0¢｜净优势 +25.2¢") and "挂" not in text, text
    assert not any(st.get("alert") or st.get("pending") or st.get("told") for mkt, st in alerts.items() if mkt != f"{BTC.slug}#21"), alerts
    s120, s1085, s100 = sims[f"{BTC.slug}#21"], sims[f"{BTC.slug}#24"], sims[f"{BTC.slug}#25"]
    assert s120.item == "BTC 10月价格 ↑ $120k" and s120.key == "BTC-HIT-10" and s120.hold == "" and s120.sides == ("Yes", "No")
    assert s120.fair_up == r120["fair"] and s120.need == r120["need"] and s120.settle == {"target": "120000", "dir": "up", "end": BTC.end_ms}
    assert s1085.hold == "数据显示已触及，但盘口仍低于 90¢" and s100.hold == "方向是推断的" and sims[f"{BTC.slug}#23"].hold == ""
    ev = s120.evidence
    assert ev["basis"]["level"] == 120000.0 and ev["basis"]["dir"] == "up" and ev["basis"]["dir_source"] == "规则" and ev["proxy"] is None, ev
    assert ev["basis"]["window_high"] == 119200.0 and ev["basis"]["window_low"] == 108000.0 and ev["basis"]["close_ms"] == rm.window_end
    assert [(e["what"], e["source"], e["price"]) for e in ev["sources"]] == [("现价", "币安现货", 112050.4), ("本月最高", "币安小时 K", 119200.0),
                                                                           ("本月最低", "币安小时 K", 108000.0)], ev["sources"]
    # results from the bot's own candles: reached → Yes at once; not reached → No once the whole window is read
    trade = lambda target, direction, mid="21", end=BTC.end_ms: {"kind": "range", "key": "BTC-HIT-10", "market": f"{BTC.slug}#{mid}",
                                                                 "settle": {"target": target, "dir": direction, "end": end}}
    up, note, proof = bot.sim_result(trade("118000", "up", "23"), NOW)
    assert up == 1.0 and note == "↑ $118k 已触及（BTCUSDT 本月最高 119,200）" and proof["high"] == 119200.0 and proof["high_at"] == RUN, (note, proof)
    assert bot.sim_result(trade("108500", "down", "24"), NOW) is None  # reached by our candles, but the book trades it at 30-35¢: Predict decides
    assert bot.sim_result(trade("110000", "up", "31"), NOW)[0] == 1.0  # an empty book disputes nothing
    assert proof["rule"] == "窗口内任一 1 分钟 K 的最高价 ≥ $118k 即 Yes" and proof["source"].startswith("币安现货 BTCUSDT 小时 K")
    up, note, _ = bot.sim_result(trade("108500", "down", "no-such-market"), NOW)  # no book to dispute it
    assert up == 1.0 and note == "↓ $108.5k 已触及（BTCUSDT 本月最低 108,000）", note
    assert bot.sim_result(trade("120000", "up"), NOW) is None  # open
    assert bot.sim_result(trade("120000", "up"), rm.window_end + bot.SIM_SETTLE_MS + 1) is None  # the window not read to its end
    bot.ranges["BTC-HIT-10"] = done  # a window read to its end without 120k (the trade carries that window's own end)
    up, note, proof = bot.sim_result(trade("120000", "up", end=done.end_ms), done.window_end + bot.SIM_SETTLE_MS + 1)
    assert up == 0.0 and note == "整个窗口都没到 $120k" and proof["through"] == done.window_end, (note, proof)
    assert bot.sim_result(trade("120000", "up", end=done.end_ms), done.window_end + 1) is None  # settled an hour after the close
    # MOD-STOCKRANGE-CHOOSE: a trade whose own window ended elsewhere is not judged on this object's window
    assert bot.sim_result(trade("120000", "up"), done.window_end + bot.SIM_SETTLE_MS + 1) is None
    bot.ranges["BTC-HIT-10"] = rm
    assert bot.sim_result({**trade("1", "up"), "key": "GONE"}, NOW) is None
    assert m.SIM_KINDS["range"] == "价格阶梯"
    # Predict's own word on a level: "Yes" / "No"
    assert bot.resolution_up(trade("120000", "up"), {"name": "Yes"}) == 1.0 and bot.resolution_up(trade("120000", "up"), {"name": "No"}) == 0.0

    # --- the background job: every pair refreshed, failures named --------------------------------------------------
    for key, r in bot.ranges.items():
        r.get, _ = world(rows=bars())
    bot.ranges["SOL-HIT-10"].get = no_price
    result = await bot.refresh_ranges(NOW)
    assert result.status == "partial" and "SOL-HIT-10：价格：HTTP 451" in result.error, result
    return bot


async def browser_check(bot):
    """The price ladder card: ↑ levels above the price, ↓ below, signed distances, reached levels as chips, the default
    direction and the 请核实 warning marked; no sideways scroll on a phone or a wide screen."""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"]
                   if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    bot.market.now_ms = lambda: NOW
    payload = bot.odds_payload()
    jia = {"name": "甲", "symbol": "JIA", "group": "index", "missing": "等待行情", "predict": {"url": "https://predict.fun/zh-cn/market/x", "error": ""}}
    book = m.PredictBook("JIA", "x", "1", "x", ((D("0.30"), D("500")),), ((D("0.95"), D("500")),), NOW, 200)
    bot.book_block(jia["predict"], book, 0.5, bot.edge_need(0.0), 0.0, "", ("涨", "跌"), NOW)  # 挂跌 @ 5¢ +45¢, 挂涨 @ 30¢ +20¢; no taker edge
    assert jia["predict"]["points_active"] is None and jia["predict"]["points_note"] == "积分状态暂缺"  # every block carries its points
    jia["predict"].update(points_active=True, points_ok=True, points_rate=120, points_note="积分已激活", points_spread=0.06, points_min_shares=100)
    payload["items"] = [jia, *(i for i in payload["items"] if i["group"] == "levels")]
    btc = next(i for i in payload["items"] if i["name"] == "BTC 10月价格")
    tk = next(e for e in next(r for r in btc["ladder"]["rows"] if r["label"] == "↑ $120k")["edges"] if e["best"])
    bot.odds_payload = lambda: payload
    web = m.WebServer(bot, 0, "t" * 20); web.CACHE_SECONDS = {}; port = await web.start()  # the tests change the payload and reload at once
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
        page = await browser.new_page(viewport={"width": 390, "height": 900})
        await page.add_init_script("if(!localStorage.getItem('levelsDefault')){localStorage.setItem('hideSec','[\"sim\"]');localStorage.setItem('levelsDefault','1')}")
        await page.goto(f"http://127.0.0.1:{port}/p/{'t' * 20}")
        await page.wait_for_selector("#g-levels .pg")  # (价格阶梯 is hidden by default: the init script above shows it)
        assert await page.inner_text("#h-levels .hn") == "价格阶梯"
        card = page.locator("#g-levels .card").first
        assert await card.locator(".name").inner_text() == "BTC 10月价格"
        assert re.sub(r"\s+", " ", await card.locator(".price-top").inner_text()).strip() == "现价 $112,050"
        assert re.sub(r"\s+", " ", await card.locator(".price-range").inner_text()).strip() == "本月最高 $119,200 最低 $108,000"
        assert await card.locator(".price-model summary").inner_text() == "规则与计算明细"
        assert not await card.locator(".price-model").evaluate("e => e.open")
        labels = await card.locator(".pg .lt").all_inner_texts()
        assert labels == ["↑ $160k", "↑ $125k", "↑ $120k", "↓ $108.5k", "↓ $105k", "↓ $100k"], labels  # ↑ $118k, ↑ $110k reached: chips
        # the price's own line sits between the ↑ levels and the ↓ levels
        assert await card.locator(".pg .lt, .pg .lspot").all_inner_texts() == ["↑ $160k", "↑ $125k", "↑ $120k", "现价 $112,050", "↓ $108.5k",
                                                                               "↓ $105k", "↓ $100k"]
        # Distances stay with each target, including on a phone; points unknown here (no rewards in the fixture): no pill
        dists = await card.locator(".pg .pdist").all_inner_texts()
        assert dists == ["+43%", "+12%", "+7.1%", "−3.2%", "−6.3%", "−11%"], dists
        assert await card.locator(".pg .ppoints").count() == 0
        assert await card.locator(".pg .lh").all_inner_texts() == ["目标", "模型", "挂单", "吃单"]
        # 甲 (an index card) carries its points on its Predict line: ● with the hourly rate
        pill = await page.locator("#g-index .quote .ppoints.active").inner_text()
        assert pill == "● 120 PP/h", repr(pill)
        assert "每小时发 120 PP" in await page.locator("#g-index .quote .ppoints.active").get_attribute("title")
        assert not await card.locator(".touched").evaluate("e => e.open")
        await card.locator(".touched summary").click()
        assert await card.locator(".touched .tchip").all_inner_texts() == ["↑ $118k", "↑ $110k"]
        assert await card.locator(".touched .tchip").first.get_attribute("title") == "本月最高价已到 $118k"
        await card.locator(".touched summary").click()
        assert await card.locator(".pg .ptarget:has(.lt:text-is('↓ $100k'))").get_attribute("title") == \
            "这个市场的规则和标题都没写明上破还是下破，按档位在月初价格之上（↑）还是之下（↓）推断；只作参考"
        cells = await card.locator(".pg .paction").evaluate_all("els => els.map(e => [e.className, e.title, e.innerText])")
        assert "pos" not in cells[11][0] and "hot" not in cells[11][0], cells
        assert "hot" in cells[5][0] and "pos" not in cells[3][0], cells  # ↑ $120k's taker at 24¢; ↑ $125k disputed
        # An unqualified maker does not fill the overview with a hypothetical 99¢ advantage.
        assert "disabled" in cells[0][0] and cells[0][2] == "—" and "积分状态暂缺" in cells[0][1], cells[0]
        assert "Yes" in cells[1][2] and "99.8¢" in cells[1][2] and "未过建议门槛" in cells[1][1] and "未过门槛" not in cells[1][2], cells[1]
        await card.locator(".pg .lt:text-is('↑ $160k')").click()
        chips = card.locator(".lrow .edge")
        assert await chips.count() == 2 and await card.locator(".lrow .edge.best, .lrow .edge.pos").count() == 0
        assert (await chips.nth(0).inner_text()).startswith("挂No 0.2\n+99.")
        await chips.nth(0).click()
        det = await card.locator(".lrow .edet").inner_text()
        far = next(r for r in btc["ladder"]["rows"] if r["label"] == "↑ $160k")
        assert (far.get("maker_note") or "这类档位的挂单不算建议") in det and "→ 不计入" in det, det
        await card.locator(".pg .lt:text-is('↑ $160k')").click()
        # tap the ⚠️ level: its note says why (a tooltip is no use on a phone); no directions are offered on it
        await card.locator(".pg .lt:text-is('↓ $108.5k')").click()
        note = await card.locator(".lrow .lnote").inner_text()
        assert note.startswith("↓ $108.5k：现价还要跌 3.2% 才碰到 · 模型 Yes 100.0¢ · Yes 盘口 30.0 / 35.0") and "⚠️ 数据显示已触及，但盘口仍低于 90¢" in note, note
        assert await card.locator(".lrow .edge").count() == 0
        await card.locator(".pg .lt:text-is('↓ $108.5k')").click()
        assert await card.locator(".lrow").count() == 0
        # the disputed level: its note, then its four directions, none of them suggested
        await card.locator(".pg .lt:text-is('↑ $125k')").click()
        note = await card.locator(".lrow .lnote").inner_text()
        assert "现价还要涨 11.6% 才碰到" in note and "标题的箭头和规则写的方向相反" in note, note
        assert await card.locator(".lrow .edge").count() == 4 and await card.locator(".lrow .edge.best").count() == 0
        await card.locator(".lrow .edge").nth(0).click()
        assert "暂不建议：标题的箭头和规则写的方向相反" in await card.locator(".lrow .edet").inner_text()
        await card.locator(".pg .lt:text-is('↑ $125k')").click()
        # 1.101.0: each level is a market of its own, with its own 为什么挂 / 不挂单 (why.json), closed until tapped
        await card.locator(".pg .lt:text-is('↑ $120k')").click()
        why = card.locator(".lrow .whyh")
        assert await why.inner_text() == "▸ 为什么挂 / 不挂单" and await card.locator(".lrow .whyb").count() == 0
        await why.click()
        await card.locator(".lrow .whyb").wait_for(timeout=10000)
        body = await card.locator(".lrow .whyb").inner_text()
        assert "挂单：不挂（价格阶梯只做吃单）" in body and "吃单：" in body and "数据 " in body, body
        assert await card.locator(".lrow .whyh").inner_text() == "▾ 为什么挂 / 不挂单" and await card.locator(".lrow").count() == 1
        await card.locator(".lrow .whyh").click()
        assert await card.locator(".lrow .whyb").count() == 0 and await card.locator(".lrow").count() == 1  # the level stays open
        await card.locator(".pg .lt:text-is('↑ $120k')").click()
        # the strip on top lists every red-framed suggestion; tapping one jumps to its card (hidden while customising)
        strip = await page.inner_text("#opps")
        # makers (挂单) and takers (吃单) are listed apart: 甲's maker under 挂单, then BTC's taker under 吃单
        assert strip.startswith("🔥 机会 2") and "挂单 1" in strip and "吃单 1" in strip, strip
        assert "甲挂跌 5.0+45.0¢" in strip.replace("\n", "") and f"↑ $120k {tk['label']} {tk['price'] * 100:.1f}" in strip, strip
        assert strip.index("挂单 1") < strip.index("甲") < strip.index("吃单 1") < strip.index("BTC 10月价格") and m.cents(tk["edge"], True) in strip
        # each side on a row of its own: the heading and 挂单 on the first, 吃单 on the second (one below the other on screen)
        rows = page.locator("#opps .orow")
        assert await rows.count() == 2 and (await rows.nth(0).inner_text()).startswith("🔥 机会 2\n挂单 1") and "吃单" not in await rows.nth(0).inner_text()
        assert (await rows.nth(1).inner_text()).startswith("吃单 1") and await page.locator("#opps > .ok, #opps > .og, #opps > .opp").count() == 0
        assert (await rows.nth(0).bounding_box())["y"] + (await rows.nth(0).bounding_box())["height"] <= (await rows.nth(1).bounding_box())["y"]
        # however many there are, every one is listed (no "还有 N 个"): nine makers and seven takers wrap onto more lines,
        # largest first, all inside the strip at phone width; the next render puts the page's own back
        await page.evaluate("""() => { hots = Array.from({length: 9}, (_, i) => ({key: "X" + i, name: "市场" + i, group: "index", url: "",
            maker: {text: "挂跌 50.0", edge: 0.3 - i / 100, points: 1}, taker: i < 7 ? {text: "吃跌 52.0", edge: 0.2 - i / 100} : null})); drawOpps() }""")
        strip = await page.inner_text("#opps")
        assert strip.startswith("🔥 机会 16\n挂单 9") and "吃单 7" in strip and "还有" not in strip, strip
        assert await rows.nth(0).locator(".opp b").all_inner_texts() == [f"市场{i}" for i in range(9)]
        assert await rows.nth(1).locator(".opp b").all_inner_texts() == [f"市场{i}" for i in range(7)]
        assert (await rows.nth(0).bounding_box())["height"] > 3 * (await rows.nth(0).locator(".opp").first.bounding_box())["height"]
        assert await page.evaluate("""[...document.querySelectorAll('#opps .opp')].every(b => { const s = document.getElementById('opps')
            .getBoundingClientRect(), r = b.getBoundingClientRect(); return r.left >= s.left - 0.5 && r.right <= s.right + 0.5 })""")
        assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        await page.evaluate("render(last)")
        assert (await page.inner_text("#opps")).startswith("🔥 机会 2\n挂单 1") and await page.locator("#opps .opp").count() == 2
        # each entry is a link to the market on Predict (a new tab); the tap also brings the card into view here
        opp = page.locator("#opps .opp").nth(1)
        assert (await opp.get_attribute("href") or "").startswith("https://predict.fun/") and await opp.get_attribute("target") == "_blank"
        await page.context.route("https://predict.fun/**", lambda route: route.fulfill(body="predict", content_type="text/html"))  # (never the real site)
        await opp.click(); await page.wait_for_timeout(300)
        assert await card.evaluate("c => c.classList.contains('flash') && c.style.scrollMarginTop !== ''")
        for extra in page.context.pages[1:]:  # the new tab the link opened: closed again
            await extra.close()
        # 自定义: leaving makers out drops 甲 (its edges are maker ones); a section can be left out; takers can go too; hidden while customising
        await page.click("#edit"); assert await page.is_hidden("#opps")
        await page.uncheck("#opp-maker"); await page.click("#done")
        strip = await page.inner_text("#opps")
        assert strip.startswith("🔥 机会 1") and "挂单" not in strip and "甲" not in strip and "吃单 1" in strip, strip
        assert await page.evaluate("localStorage.getItem('oppMakers')") == "false"
        await page.click("#edit"); await page.uncheck("#oppsrc input[data-opp=levels]"); await page.click("#done")
        assert await page.is_hidden("#opps") and await page.evaluate("localStorage.getItem('oppOff')") == '["levels"]'
        await page.click("#edit"); await page.check("#opp-maker"); await page.click("#done")
        assert (await page.inner_text("#opps")).startswith("🔥 机会 1") and "甲" in await page.inner_text("#opps")
        await page.click("#edit"); await page.uncheck("#opp-taker"); await page.check("#oppsrc input[data-opp=levels]"); await page.click("#done")
        strip = await page.inner_text("#opps")
        assert strip.startswith("🔥 机会 1") and "吃单" not in strip and "BTC 10月价格" not in strip, strip
        assert await page.evaluate("localStorage.getItem('oppTakers')") == "false"
        await page.click("#edit"); await page.click("#reset"); await page.click("#reset")
        await page.check("#secs input[data-sec=levels]"); await page.click("#done")  # the reset hides 价格阶梯 again (its default)
        assert (await page.inner_text("#opps")).startswith("🔥 机会 2")
        assert await page.evaluate("['oppOff', 'oppMakers', 'oppTakers', 'oppPoints'].map(k => localStorage.getItem(k))") == [None] * 4
        # a maker whose market does not earn points now stays out of the strip (the card keeps its red frame); 自定义 can list it anyway
        jia["predict"].update(points_ok=False, points_why="价差 34.0¢ 超过积分上限 6.0¢")
        await page.reload(); await page.wait_for_selector("#g-levels .pg")
        strip = await page.inner_text("#opps")
        assert strip.startswith("🔥 机会 1") and "挂单" not in strip and "甲" not in strip and await page.locator(".card.hot:has-text('甲')").count() == 1, strip
        await page.click("#edit"); await page.uncheck("#opp-points"); await page.click("#done")
        strip = await page.inner_text("#opps")
        assert strip.startswith("🔥 机会 2") and "挂单 1" in strip and "甲" in strip and await page.evaluate("localStorage.getItem('oppPoints')") == "false", strip
        await page.click("#edit"); await page.check("#opp-points"); await page.click("#done")
        jia["predict"].update(points_ok=True, points_why="")
        # the "只列吃单" switch of earlier builds carries over as "no makers", once
        await page.evaluate("localStorage.setItem('oppTaker', 'true'); localStorage.removeItem('oppMakers')")
        await page.reload(); await page.wait_for_selector("#g-levels .pg")
        assert "甲" not in await page.inner_text("#opps") and await page.evaluate("[localStorage.getItem('oppMakers'), localStorage.getItem('oppTaker')]") == ["false", None]
        await page.click("#edit"); await page.check("#opp-maker"); await page.click("#done")
        assert (await page.inner_text("#opps")).startswith("🔥 机会 2")
        # a folded section still counts its red-framed cards in its title; the strip unfolds it before jumping in
        await page.click("#h-levels .fold")
        assert not await page.is_visible("#g-levels") and await page.inner_text("#h-levels .fs") == "7 张 · 🔥 1"
        await page.locator("#opps .opp").nth(1).click(); await page.wait_for_timeout(300)
        assert await page.is_visible("#g-levels .card") and await card.evaluate("c => c.classList.contains('flash')")
        assert await page.evaluate("localStorage.getItem('folded')") == "[]"
        await card.locator(".price-model summary").click()
        text = await card.locator(".price-model dl").inner_text()
        assert "币安现货 BTCUSDT" in text and "最低价 ≤ 档位即 Yes" in text and "已核至" in text, text
        over = """[...document.querySelectorAll('#g-levels .card *')].filter(e => { const c = e.closest('.card').getBoundingClientRect(),
                  r = e.getBoundingClientRect(); return r.width && (r.right > c.right + 0.5 || r.left < c.left - 0.5) }).length"""
        for width in (390, 1300):
            await page.set_viewport_size({"width": width, "height": 900})
            assert await page.evaluate(over) == 0, width
            assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), width
        if os.environ.get("WEB_SCREENSHOT"):
            path = __import__("pathlib").Path(os.environ["WEB_SCREENSHOT"])
            for width, suffix in ((390, "markets-mobile"), (1300, "markets-desktop")):
                await page.set_viewport_size({"width": width, "height": 900})
                await page.locator("#g-levels").screenshot(path=str(path.with_name(path.stem + "-" + suffix + path.suffix)))
        # Active, inactive and unknown points states: only the eligible maker enters filters, highlights and the strip.
        # Many ordinary levels fold out, but every suggestion stays in the compact view.
        copy = __import__("copy").deepcopy
        stress = copy(btc)
        template = next(r for r in btc["ladder"]["rows"] if r["label"] == "↑ $120k")
        def uirow(label, level, **extra):
            r = copy(template)
            r.update(label=label, level=level, dir="up", dist=level / 112050 - 1, fair=.8, bid=.5, ask=.52,
                     bids=[[.5, 5000]], asks=[[.52, 5000]], need=.285, swing=.285, error="", hold="", dir_note="",
                     stale=False, touched=False, points_active=None, points_ok=None, points_note="积分状态暂缺", points_why="积分状态暂缺",
                     makers=False, maker_note="积分状态暂缺：不给挂单建议")
            r.update(extra)
            return r
        stress["ladder"]["rows"] = [uirow("↑ $200k", 200000, points_active=True, points_ok=True, points_note="积分已激活", points_rate=200, points_why="",
                                         makers=True, maker_note=""),
                                   uirow("↑ $190k", 190000, points_active=False, points_ok=False, points_note="积分未激活", points_why="积分未激活",
                                         maker_note="积分未激活：不给挂单建议"),
                                   uirow("↑ $185k", 185000, points_active=True, points_ok=False, points_note="积分已激活", points_rate=150,
                                         points_why="价差 34.0¢ 超过积分上限 6.0¢", maker_note="价差 34.0¢ 超过积分上限 6.0¢"),
                                   uirow("↑ $180k", 180000, fair=None),  # unknown points, a book without a model price
                                   uirow("↑ $175k", 175000, points_active=True, points_ok=True, points_note="积分已激活", points_rate=60, points_why="",
                                         makers=True, maker_note="", fair=.5, bid=.5, ask=.52, bids=[[.5, 5000]], asks=[[.52, 5000]]),  # earns, no edge
                                   *[uirow("↑ $" + str(n) + "k", n * 1000, points_active=True, points_ok=True, points_note="积分已激活", points_rate=40,
                                           points_why="", makers=True, maker_note="") for n in (170, 165, 160)],  # five earning levels: past the pad
                                   uirow("↑ $158k", 158000, stale=True, fair=None),  # a stale book and no model price
                                   *[uirow("↑ $" + str(n) + "k", n * 1000) for n in range(155, 115, -5)],
                                   uirow("↑ $114k", 114000, fair=.74, bid=.49, ask=.50, bids=[[.49, 5000]], asks=[[.50, 5000]], need=.02, swing=.02),
                                   uirow("↓ $100k", 100000, dir="down")]
        payload["items"] = [stress]
        await page.reload()
        await page.wait_for_selector("#g-levels .pg")
        card = page.locator("#g-levels .card").first
        assert await card.locator(".pg .ptarget").count() == 7
        visible = await card.locator(".pg .lt").all_inner_texts()
        # the compact view: the five levels that earn points now, ↑ $114k's taker suggestion, and ↓ $100k as the price's lower neighbour
        # (the earning levels alone fill the five, so nothing else is padded in); ↑ $185k pays but cannot earn now, so it stays out
        assert visible == ["↑ $200k", "↑ $175k", "↑ $170k", "↑ $165k", "↑ $160k", "↑ $114k", "↓ $100k"], visible
        assert (await card.locator(".pg .lspot").inner_text()).startswith("现价") and await card.locator(".pg .lspot").count() == 1
        # level / distance / points line up as three columns on a wide card; on a phone the pill sits under the level
        await page.set_viewport_size({"width": 900, "height": 900})
        for sel in (".pg .ptarget .ppoints", ".pg .ptarget .pdist"):
            lefts = await card.locator(sel).evaluate_all("els => els.map(e => Math.round(e.getBoundingClientRect().left))")
            assert len(lefts) >= 5 and len(set(lefts)) == 1, (sel, lefts)
        await page.set_viewport_size({"width": 390, "height": 900})
        rect = "e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.bottom] }"
        lt = await card.locator(".ptarget:has(.lt:text-is('↑ $200k')) .lt").evaluate(rect)
        pp = await card.locator(".ptarget:has(.lt:text-is('↑ $200k')) .ppoints").evaluate(rect)
        assert abs(lt[0] - pp[0]) < 1 and pp[1] >= lt[2] - 1, (lt, pp)
        await page.set_viewport_size({"width": 1300, "height": 900})
        assert "挂Yes 50.0" in await page.inner_text("#opps")
        active = card.locator(".ptarget:has(.lt:text-is('↑ $200k'))")
        assert await active.locator(".ppoints.active").inner_text() == "● 200 PP/h"  # colour says active, the number the rate
        await active.click()
        await card.locator(".lrow .edge.best").click()
        assert "→ 满足" in await card.locator(".lrow .edet").inner_text()
        assert "200 PP/小时" in await card.locator(".lrow .lnote").inner_text()
        await active.click()
        await card.locator(".price-tools button").click()
        assert await card.locator(".pg .ptarget").count() == len(stress["ladder"]["rows"])
        await card.locator(".ptarget:has(.lt:text-is('↑ $190k'))").click()
        assert "积分未激活" in await card.locator(".lrow .lnote").inner_text()
        assert await card.locator(".lrow .edge.best").count() == 0
        await card.locator(".lrow .edge").first.click()
        assert "积分未激活：不给挂单建议" in await card.locator(".lrow .edet").inner_text()
        await card.locator(".ptarget:has(.lt:text-is('↑ $190k'))").click()
        assert await card.locator(".ptarget:has(.lt:text-is('↑ $190k')) .ppoints.off").get_attribute("title") == "积分未激活"  # a faint ○, no text
        # a programme that pays, on a book too wide to earn: ○ keeps the rate, the tooltip says why (your BTC 70k/90k case)
        paid = card.locator(".ptarget:has(.lt:text-is('↑ $185k')) .ppoints.off")
        assert await paid.inner_text() == "○ 150 PP/h" and await paid.get_attribute("title") == "有积分（每小时 150 PP），但现在拿不到：价差 34.0¢ 超过积分上限 6.0¢"
        assert await card.locator(".ptarget:has(.lt:text-is('↑ $180k')) .ppoints").count() == 0  # unknown: nothing
        unknown = card.locator(".ptarget:has(.lt:text-is('↑ $180k')) + .pmodel + .paction")
        assert await unknown.inner_text() == "—" and "积分状态暂缺" in await unknown.get_attribute("title")
        nomodel = card.locator(".ptarget:has(.lt:text-is('↑ $180k')) + .pmodel + .paction + .paction")
        assert await nomodel.inner_text() == "模型暂缺" and await nomodel.get_attribute("title") == "模型价暂缺，等待行情或 σ"  # a book, no fair price
        assert await card.locator(".ptarget:has(.lt:text-is('↑ $180k')) + .pmodel").inner_text() == "—"
        stale = card.locator(".ptarget:has(.lt:text-is('↑ $158k')) + .pmodel + .paction + .paction")
        assert await stale.inner_text() == "盘口过期" and await stale.get_attribute("title") == "盘口过期，等待新盘口"  # the tooltip follows the text
        await page.click("#fchips button:text-is('仅挂单')")
        assert await page.locator("#g-flat .card.price-lad").count() == 1
        assert "↑ $200k" in await page.locator("#g-flat .pg").inner_text()
        await page.click("#fchips button:text-is('仅挂单')")
        await card.locator(".price-tools button").click()
        assert await card.locator(".pg .ptarget").count() == 7
        for width in (320, 390, 900, 1300):
            await page.set_viewport_size({"width": width, "height": 900})
            assert await page.evaluate(over) == 0, width
            assert await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), width
        if os.environ.get("WEB_SCREENSHOT"):
            await page.set_viewport_size({"width": 390, "height": 900})
            await page.screenshot(path=os.environ["WEB_SCREENSHOT"], full_page=True)
            await page.set_viewport_size({"width": 1300, "height": 900})
            path = __import__("pathlib").Path(os.environ["WEB_SCREENSHOT"])
            await page.screenshot(path=str(path.with_name(path.stem + "-desktop" + path.suffix)), full_page=True)
        await browser.close()
    await web.stop()


def rm_sigma(bot):
    return bot.ranges["BTC-HIT-10"].sigma


async def creation_window():
    """1.84.0: a ladder "from the creation of this market" (ZEC-HIT-2027, start_ms 0): the start is learnt from Predict's
    createdAt (the earliest of the category's markets, never moved later, kept in SQLite), the opening hour's minutes come
    from 1-minute candles — the creation minute included, nothing before it — up to the first hour boundary, where the
    hourly candles take over; "窗口内" is a window longer than a month."""
    M = 60_000
    C0 = BTC.start_ms + 100 * H            # an hour boundary: the creation hour's open
    CREATED = C0 + 47 * M + 12_000          # created 47 minutes and 12 seconds into it
    NOWZ = C0 + 5 * H + 10 * M              # five hours on, ten minutes into the running hour
    candle = lambda t, span, high, low, open_=300.0: [t, f"{open_}", f"{high}", f"{low}", "300.0", "1", t + span - 1, "0", 1, "0", "0", "0"]
    minutes = [candle(C0 + i * M, M, 330.0 if i == 50 else 301.0, 290.0 if i == 55 else 299.0) for i in range(60)]
    minutes[30] = candle(C0 + 30 * M, M, 400.0, 200.0)  # before the creation: never read, never counted
    hours = []
    for t in range(C0 - 800 * H, NOWZ, H):
        close = 300.0 * (1.004 if t // H % 2 else 1.0)  # alternating closes: σ ≈ 37%
        high, low = (335.0, 300.0) if t == C0 + 5 * H else (320.0, 295.0) if t > C0 else (500.0, 100.0)
        hours.append([t, f"{close:.2f}", f"{high}", f"{low}", f"{close:.2f}", "1", t + H - 1, "0", 1, "0", "0", "0"])
    calls = []

    async def get(path, **params):
        calls.append((path, params))
        if path == "ticker/price":
            return {"symbol": params["symbol"], "price": "312.5"}
        assert path == "klines" and params["symbol"] == "ZECUSDT", (path, params)
        rows = minutes if params["interval"] == "1m" else hours
        if "startTime" in params:
            return [r for r in rows if params["startTime"] <= r[0] <= params["endTime"]][:params["limit"]]
        return rows[-params["limit"]:]

    store = m.Store(":memory:")
    rm = m.RangeMarket(store, ZEC27)
    rm.get = get
    assert rm.start_ms == 0 and rm.range_word == "窗口内" and rm.window_label() == "等待 Predict 的创建时间"
    assert rm.advice_problem(NOWZ) == "等待 Predict 的创建时间；暂不给建议" and rm.card_extras(NOWZ) == {"window_word": "窗口内"}
    assert m.RangeMarket(m.Store(":memory:"), BTC27).range_word == "窗口内" and m.RangeMarket(m.Store(":memory:"), BTC).range_word == "本月"
    await rm.refresh(NOWZ)  # the start unknown: price and σ read, nothing scanned
    assert rm.price == D("312.5") and 0.33 < rm.sigma < 0.42 and rm.history == {} and rm.scanned_ms == 0 and rm.error == "", (rm.error, calls)
    assert not [c for c in calls if "startTime" in c[1]]
    rows = [m.LadderRow(D("1000"), "71", "↑ $1,000", None, "", "Will Zcash reach $1,000 before 2027?"),
            m.LadderRow(D("100"), "72", "↓ $100", None, "", "Will Zcash dip to $100 before 2027?")]
    rm.learn(rows, {"71": ({"created_ms": CREATED + 5 * M}, 0), "72": ({"created_ms": CREATED}, 0)})  # the earliest creation opens the window
    assert rm.start_ms == CREATED and store.get(f"range:{ZEC27.slug}:window") == {"start": CREATED}
    rm.learn(rows, {"71": ({"created_ms": CREATED + H}, 0)})  # a later listing (a level since delisted) never moves it later
    rm.learn(rows, {})
    assert rm.start_ms == CREATED and m.RangeMarket(store, ZEC27).start_ms == CREATED  # a restart knows it at once
    assert rm.window_label() == ZEC27.label(CREATED) + "起" and rm.advice_problem(NOWZ).startswith("窗口内最高/最低核验停在 开始前")
    rm.times["scan"] = -1e9
    calls.clear()
    await rm.refresh(NOWZ)
    assert rm.error == "" and [c for c in calls if "startTime" in c[1]] == [
        ("klines", {"symbol": "ZECUSDT", "interval": "1m", "startTime": C0 + 47 * M, "endTime": C0 + H - 1, "limit": 60}),
        ("klines", {"symbol": "ZECUSDT", "interval": "1h", "startTime": C0 + H, "endTime": NOWZ - 1, "limit": 1000})], calls
    assert rm.history == {"start": CREATED, "through": C0 + 5 * H, "open": 300.0, "high": 330.0, "high_at": C0 + 50 * M,
                          "low": 290.0, "low_at": C0 + 55 * M}, rm.history
    assert rm.running == {"open": C0 + 5 * H, "high": 335.0, "low": 300.0} and rm.scanned_ms == NOWZ
    assert rm.extremes() == (335.0, 290.0) and rm.reached(D("335"), "up") and not rm.reached(D("336"), "up") and rm.reached(D("290"), "down")
    assert rm.advice_problem(NOWZ) == "" and rm.probability(D("330"), "up", NOWZ) == 1.0 and 0 < rm.probability(D("400"), "up", NOWZ) < 1
    rm.times["scan"] = -1e9
    calls.clear()
    await rm.refresh(NOWZ + M)  # the next scan: the hourly candles from the running hour, the minutes never again
    assert [c for c in calls if "startTime" in c[1]] == [("klines", {"symbol": "ZECUSDT", "interval": "1h", "startTime": C0 + 5 * H, "endTime": NOWZ + M - 1, "limit": 1000})], calls
    assert m.RangeMarket(store, ZEC27).history["through"] == C0 + 5 * H
    # a first look inside the creation hour: the minutes so far, the running minute kept apart, no hourly candle asked for
    early = m.RangeMarket(m.Store(":memory:"), ZEC27)
    early.get = get
    early.learn(rows, {"72": ({"created_ms": CREATED}, 0)})
    calls.clear()
    await early.refresh(C0 + 52 * M + 30_000)
    assert early.history == {"start": CREATED, "through": C0 + 52 * M, "open": 300.0, "high": 330.0, "high_at": C0 + 50 * M,
                             "low": 299.0, "low_at": C0 + 47 * M} and early.running == {"open": C0 + 52 * M, "high": 301.0, "low": 299.0}, early.history
    assert [c[1]["interval"] for c in calls if "startTime" in c[1]] == ["1m"]
    early.times["scan"] = -1e9
    calls.clear()
    await early.refresh(NOWZ)  # resumed from the minute it stopped at, then the hours
    assert [c[1]["startTime"] for c in calls if "startTime" in c[1]] == [C0 + 52 * M, C0 + H] and early.history == rm.history, early.history
    print("CREATION_WINDOW_OK")


async def november():
    """1.95.0 / 1.96.0: the November ladders, as main listed them until 1.155.50. Their window opens in daylight time and closes in standard time
    (11-01 00:00 EDT = 04:00 UTC to the 1-minute candle of 11-30 23:59 EST = 12-01 04:59 UTC): the hourly candles are
    read from its first hour through its last, October's last hour and December's first never count, and once it is
    read to its end the levels it never reached are worth 0 (ETH's, read here). The bot built from main's tables of then
    shows the cards BTC / ETH / SOL / HYPE 11月价格 (HYPE through the bot's Binance futures feed), beside the three 先触
    cards, the three daily 涨跌 cards (1.97.0) and the two "before 2027" ladders: no 反超, 市值阶梯 or US stock card
    (STRC 触及 $100 is over, 1.112.3)."""
    S, E = ETH11.start_ms, ETH11.end_ms + 60_000  # E: 12-01 05:00 UTC, the end of the window's last hour
    hours = []
    for t in range(S - 800 * H, E + 3 * H, H):
        close = 3000.0 * (1.004 if t // H % 2 else 1.0)  # alternating closes: σ ≈ 37%
        high, low = close * 1.001, close * 0.999
        if t == S - H: high, low = 4000.0, 2000.0  # 10-31 23:00 EDT: October's last hour
        if t == S + 30 * H: high = 3300.0          # the month's high
        if t == E - H: low = 2700.0                # 11-30 23:00 EST: the window's last hour, which counts
        if t == E: high, low = 5000.0, 1000.0      # 12-01 00:00 EST: December's first hour
        hours.append([t, f"{close:.2f}", f"{high:.2f}", f"{low:.2f}", f"{close:.2f}", "1", t + H - 1, "0", 1, "0", "0", "0"])
    calls, clock = [], [0]

    async def get(path, **params):
        calls.append((path, params))
        if path == "ticker/price":
            return {"symbol": params["symbol"], "price": "3001.5"}
        assert path == "klines" and params["symbol"] == "ETHUSDT" and params["interval"] == "1h", (path, params)
        seen = [r for r in hours if r[0] <= clock[0]]  # Binance has no candle from after now
        if "startTime" in params:
            return [r for r in seen if params["startTime"] <= r[0] <= params["endTime"]][:params["limit"]]
        return seen[-params["limit"]:]

    rm = m.RangeMarket(m.Store(":memory:"), ETH11)
    rm.get = get
    assert rm.window_end == E and rm.range_word == "本月" and rm.window_label() == "11-01 00:00 ET（北京 11-01 12:00）起"
    MID = clock[0] = S + 100 * H + 10 * 60_000  # 11-05 03:10 EST
    await rm.refresh(MID)
    first = next(r for r in hours if r[0] == S)
    assert rm.error == "" and rm.price == D("3001.5") and rm.history["start"] == S and rm.history["through"] == S + 100 * H, (rm.error, rm.history)
    assert rm.history["open"] == float(first[1]) == rm.reference() and (rm.history["high"], rm.history["high_at"]) == (3300.0, S + 30 * H)
    assert rm.history["low"] > 2990.0 and rm.advice_problem(MID) == "", rm.history  # October's 2,000 is not November's low
    AFTER = clock[0] = E + 2 * H + 10 * 60_000
    rm.times["scan"] = -1e9
    await rm.refresh(AFTER)
    assert rm.complete() and rm.running == {} and rm.history["through"] == E, rm.history
    assert (rm.history["high"], rm.history["low"], rm.history["low_at"]) == (3300.0, 2700.0, E - H), rm.history  # not December's
    assert rm.probability(D("3300"), "up", AFTER) == 1.0 and rm.probability(D("3301"), "up", AFTER) == 0.0
    assert rm.probability(D("2700"), "down", AFTER) == 1.0 and rm.probability(D("2699"), "down", AFTER) == 0.0
    assert all(c[1]["startTime"] >= S and c[1]["endTime"] < E for c in calls if "startTime" in c[1]), calls
    assert rm.advice_problem(AFTER) == "窗口已结束，等待结算"

    class FakeMarket:
        def __init__(self): self.config, self.paths = None, []
        def now_ms(self): return MID
        async def get(self, path, **params):
            self.paths.append((path, params))
            return {"symbol": params.get("symbol"), "price": "45.12"}

    with retired.live(retired.NOVEMBER):
        cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"})
        market = FakeMarket()
        bot = m.Bot(cfg, m.Store(":memory:"), market, None)
        assert list(bot.ranges) == [s.key for s in (*NOV, *LIVE)] and list(bot.touches) == ["SOL", "ETH", "BTC-2027"]  # 1.154.10: BNB 600/800 and NVIDIA 160/210 taken off; 1.146.0: NVIDIA 160/210; 1.101.1: BNB 先触 decided, taken off; 1.112.3: STRC over; 1.132.0: BTC 70k/90k to May 2027; 1.132.2: BNB 600/800
        assert list(bot.updowns) == ["BTC-DAY", "ETH-DAY", "BNB-DAY", "UNITREE-15M", "SKHYNIX-15M", "BTC-15M", "ETH-15M", "BNB-15M", "XAU-15M", "CL-15M", "ZHIPU-15M", "MU-15M", "SNDK-15M", "AVGO-15M", "SPCX-15M", "NVDA-15M", "GOOGL-15M", "META-15M", "TSM-15M", "AMZN-15M", "QQQ-15M", "SPY-15M", "MSFT-15M", "BTC-5M", "ETH-5M", "BNB-5M"] and list(bot.flips) == ["HYPE-SOL-12"] and not bot.caps  # 1.97.0: the daily up/down cards; 1.102.0 / 1.103.0 / 1.109.0: the 15-minute ones; 1.132.0: HYPE 反超 SOL by December
        targets = bot.predict_targets(MID)
        assert all(targets[s.key] == s.slug and s.key in bot.predict.ladder_keys for s in NOV) and not any(k.endswith("-HIT-10") for k in targets)
        # BNB 先触 700/900 (BNB fell to $700 first; Predict's book was gone, the card showed its HTTP 400): no book asked for, no
        # market details; its lines are kept only to read Predict's result of a trade bought on it (TOUCH_SETTLED)
        assert "BNB" not in targets and "will-bnb-hit-700-or-900" not in targets.values() and "will-bnb-hit-700-or-900" not in bot.predict.want_info
        assert m.touch_spec("BNB") in m.TOUCH_SETTLED and m.touch_spec("SOL") in m.TOUCH_MARKETS and m.touch_spec("XRP") is None
        assert targets["BNB-DAY"].startswith("bnb-up-or-down-on-") and "BNB" not in {r["key"] for r in bot.sim_catalog(MID) if r["kind"] == "touch"}
        card = bot.range_payload(bot.ranges["ETH-HIT-11"], MID)
        assert (card["name"], card["group"], card["close_ms"]) == ("ETH 11月价格", "levels", ETH11.end_ms), card
        assert card["close_label"] == "11-30 23:59 ET（北京 12-01 12:59）这根 1 分钟 K 为止" and card["source"] == "币安现货", card
        assert card["predict"]["url"].startswith("https://predict.fun/zh-cn/market/what-price-will-ethereum-hit-in-november-2026")
        assert (card["ladder"]["window"], card["ladder"]["window_word"]) == ("11-01 00:00 ET（北京 11-01 12:00）起", "本月"), card["ladder"]
        hype = bot.range_payload(bot.ranges["HYPE-HIT-11"], MID)
        assert (hype["name"], hype["source"], hype["ladder"]["window_word"]) == ("HYPE 11月价格", "币安合约", "本月") and hype["close_ms"] == ETH11.end_ms
        assert (await bot.ranges["HYPE-HIT-11"].get("ticker/price", symbol="HYPEUSDT"))["price"] == "45.12"
        assert market.paths == [("/fapi/v1/ticker/price", {"symbol": "HYPEUSDT"})]  # the bot's own futures feed (BINANCE_BASE_URL)
        shown = lambda: [(i["group"], i["name"]) for i in bot.odds_payload()["items"] if i["group"] in {"crypto", "levels", "ladder"}]
        every = [("crypto", "SOL 先触 60/140"), ("crypto", "ETH 先触 1k/3k"), ("crypto", "BTC 先触 70k/90k"),  # 1.132.0: to May 2027 (1.154.10: BNB 600/800 taken off)
                 ("crypto", "BTC 11-05 涨跌"), ("crypto", "ETH 11-05 涨跌"), ("crypto", "BNB 11-05 涨跌"), ("crypto", "BTC 15分涨跌 16:00–16:15"),  # 1.109.0: in 加密
                 ("crypto", "ETH 15分涨跌 16:00–16:15"), ("crypto", "BNB 15分涨跌 16:00–16:15"),  # 1.129.1
                 ("crypto", "BTC 5分涨跌 16:05–16:10"), ("crypto", "ETH 5分涨跌 16:05–16:10"), ("crypto", "BNB 5分涨跌 16:05–16:10"),  # 1.137.0
                 ("crypto", "HYPE 反超 SOL"),  # 1.132.0: by December
                 ("levels", "BTC 11月价格"), ("levels", "ETH 11月价格"), ("levels", "SOL 11月价格"), ("levels", "HYPE 11月价格"),
                 ("levels", "BTC 2027前价格"), ("levels", "ZEC 2027前价格")]
        # 1.154.30: the 15- / 5-minute cards nobody uses are not on the page (PREDICT_FOLLOW_UNTRADED off, the default — this bot's
        # trader is on the daily cards alone: test_follow.py); with it on, the page of before
        assert shown() == [x for x in every if "分涨跌" not in x[1]], shown()
        plain = bot.config
        bot.config = m.dataclasses.replace(plain, predict_follow_untraded=True)
        assert shown() == every, shown()
        bot.config = plain
        # the price streams follow: HYPEUSDT on futures for its ladder; HYPE and SOL on Hyperliquid for the flip (1.132.0: by December)
        assert bot.binance_streams["spot"].symbols() == ["SOLUSDT", "ETHUSDT", "BTCUSDT", "BNBUSDT", "ZECUSDT"]  # BNBUSDT for BNB's daily card
        assert bot.binance_streams["futures"].symbols() == ["UNITREEUSDT", "SKHYNIXUSDT", "XAUUSDT", "CLUSDT", "ZHIPUUSDT", "MUUSDT", "SNDKUSDT", "AVGOUSDT", "SPCXUSDT", "NVDAUSDT", "GOOGLUSDT", "METAUSDT", "TSMUSDT", "AMZNUSDT", "QQQUSDT", "SPYUSDT", "MSFTUSDT", "HYPEUSDT"] and {"HYPE", "SOL"} <= set(bot.hl_stream.coins())
        assert [rm.spec.key for rm in bot.pair_markets[("futures", "HYPEUSDT")]] == ["HYPE-HIT-11"]
        assert [rm.spec.key for rm in bot.pair_markets[("spot", "BTCUSDT")]] == ["BTC-2027", "BTC-DAY", "BTC-15M", "BTC-5M", "BTC-HIT-11", "BTC-HIT-2027"]  # 1.109.0: the 15-minute card too; 1.132.0: BTC 先触; 1.137.0: the 5-minute card
    print("NOVEMBER_OK")


async def december():
    """1.155.51 (the owner, 12-25: the ended long-running cards off the page): the bot of main's tables from then through 1.155.60
    (retired.DECEMBER) — of the long-running cards the ETH first touch and the two "before 2027" ladders; nothing of the seven asked of
    Predict, Binance or Hyperliquid, shown, traded, or offered as a chip; HYPE's own Binance pair and the flip's Hyperliquid coins go
    with them."""
    now = utc(2026, 12, 25, 4)

    class FakeMarket:
        def __init__(self): self.config = None
        def now_ms(self): return now

    with retired.live(retired.DECEMBER):
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "PREDICT_FOLLOW_UNTRADED": "off"}),
                    m.Store(":memory:"), FakeMarket(), None)
        gone = {s.key for table in retired.NOVEMBER.values() for s in table} - {"ETH", "BTC-HIT-2027", "ZEC-HIT-2027"}
        assert len(gone) == 7 and not gone & {*bot.touches, *bot.flips, *bot.ranges, *bot.caps, *bot.card_names(), *bot.predict_targets(now), *bot.predict.ladder_keys}
        shown = [(i["group"], i["name"]) for i in bot.odds_payload()["items"] if i["group"] in {"crypto", "levels", "ladder"}]
        assert shown == [("crypto", "ETH 先触 1k/3k"), ("crypto", "BTC 12-25 涨跌"), ("crypto", "ETH 12-25 涨跌"), ("crypto", "BNB 12-25 涨跌"),
                         ("levels", "BTC 2027前价格"), ("levels", "ZEC 2027前价格")], shown
        assert {r["key"] for r in bot.sim_catalog(now) if r["kind"] in {"touch", "flip", "range", "ladder"}} == {"ETH", "BTC-HIT-2027", "ZEC-HIT-2027"}
        assert "SOLUSDT" not in bot.binance_streams["spot"].symbols() and "HYPEUSDT" not in bot.binance_streams["futures"].symbols()
        assert not {"HYPE", "SOL"} & set(bot.hl_stream.coins()) and ("futures", "HYPEUSDT") not in bot.pair_markets
        jobs = [name for name, _ in bot.reference_jobs()]
        assert {"先触市场", "涨跌市场", "价格阶梯"} <= set(jobs) and not {"反超市场", "市值阶梯"} & set(jobs), jobs
        await bot.refresh_flip(now)  # (nothing to do, nothing said)
        # a card left out by a saved choice that is off the page now: the choice reads on, nothing refused
        kept = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "SIM_SKIP": "SOL,BTC-HIT-11,HYPE-SOL-12,HSI"})
        assert kept.sim_skip == {"SOL", "BTC-HIT-11", "HYPE-SOL-12", "HSI"}
    print("DECEMBER_OK")


async def january():
    """1.155.61 (the owner, 01-01: "拿掉"): the three over at 12-31 23:59 ET — ETH 先触 1k/3k and the two "before 2027" price ladders —
    off the page as well. The bot of main's own tables lists no first touch and no price ladder: nothing of theirs is asked of Predict
    or Binance, shown, traded or offered as a chip, neither kind has a reading job, and ZEC's pair (no other card's) is not streamed.
    Their lines are kept (TOUCH_SETTLED, RANGE_SETTLED) for what was bought on them: its coin's group, its card's name."""
    import live as L
    now = utc(2027, 1, 1, 13)

    class FakeMarket:
        def __init__(self): self.config, self.paths = None, []
        def now_ms(self): return now
        async def get(self, path, **params):
            self.paths.append((path, params))
            raise AssertionError((path, params))

    assert retired.LIVE["TOUCH_MARKETS"] == () and retired.LIVE["RANGE_MARKETS"] == () and m.RANGE_SETTLED == LIVE
    eth = m.touch_spec("ETH")
    assert eth in m.TOUCH_SETTLED and (eth.slug, eth.symbol, eth.low, eth.high, eth.deadline_ms) == (
        "will-ethereum-hit-1k-or-3k-first", "ETHUSDT", D("1000"), D("3000"), m.TOUCH_DEADLINE_MS)
    assert [(s.key, s.slug, s.symbol, s.venue, s.name, s.end_ms) for s in m.RANGE_SETTLED] == [
        ("BTC-HIT-2027", "what-price-will-bitcoin-hit-before-2027", "BTCUSDT", "spot", "BTC 2027前价格", utc(2027, 1, 1, 4, 59)),
        ("ZEC-HIT-2027", "what-price-will-zcash-hit-before-2027", "ZECUSDT", "spot", "ZEC 2027前价格", utc(2027, 1, 1, 4, 59))]
    assert m.TOUCH_DEADLINE_MS == utc(2027, 1, 1, 4, 59) and now > m.TOUCH_DEADLINE_MS  # all three were over when they were taken off
    with retired.live():
        market = FakeMarket()
        bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "PREDICT_FOLLOW_UNTRADED": "off"}),
                    m.Store(":memory:"), market, None)
        gone = {s.key for table in retired.NOVEMBER.values() for s in table}
        assert len(gone) == 10 and {"ETH", "BTC-HIT-2027", "ZEC-HIT-2027"} <= gone
        assert not (bot.touches or bot.flips or bot.ranges or bot.caps), (bot.touches, bot.ranges)
        assert not gone & {*bot.card_names(), *bot.predict_targets(now), *bot.predict.ladder_keys}
        slugs = {eth.slug, *(s.slug for s in m.RANGE_SETTLED)}
        assert not slugs & (set(bot.predict_targets(now).values()) | bot.predict.want_info)
        shown = [(i["group"], i["name"]) for i in bot.odds_payload()["items"] if i["group"] in {"crypto", "levels", "ladder"}]
        assert shown == [("crypto", "BTC 01-01 涨跌"), ("crypto", "ETH 01-01 涨跌"), ("crypto", "BNB 01-01 涨跌")], shown
        m.json.dumps(bot.odds_payload())
        assert not {r["key"] for r in bot.sim_catalog(now) if r["kind"] in {"touch", "flip", "range", "ladder"}}
        spot = bot.binance_streams["spot"].symbols()
        assert "ZECUSDT" not in spot and {"BTCUSDT", "ETHUSDT", "BNBUSDT"} <= set(spot) and ("spot", "ZECUSDT") not in bot.pair_markets  # (the daily cards' pairs stay)
        assert [rm.spec.key for rm in bot.pair_markets[("spot", "BTCUSDT")]] == ["BTC-DAY", "BTC-15M", "BTC-5M"]
        assert [rm.spec.key for rm in bot.pair_markets[("spot", "ETHUSDT")]] == ["ETH-DAY", "ETH-15M", "ETH-5M"]
        jobs = [name for name, _ in bot.reference_jobs()]
        assert "涨跌市场" in jobs and not {"先触市场", "价格阶梯", "反超市场", "市值阶梯"} & set(jobs), jobs
        for refresh in (bot.refresh_touch, bot.refresh_ranges, bot.refresh_flip):  # (nothing to do, nothing asked, nothing said)
            await refresh(now)
        assert market.paths == []
        # what was bought on them keeps its coin's group (the group limit counts it with the coin's other cards) and its card's name in the messages
        assert [m.market_driver(kind, key) for kind, key in (("touch", "ETH"), ("range", "BTC-HIT-2027"), ("range", "ZEC-HIT-2027"))] == [
            ("ETHUSDT", "ETH"), ("BTCUSDT", "BTC"), ("ZECUSDT", "ZEC")]
        btc, zec = m.RANGE_SETTLED
        assert L.market_said({"title": "↑ $150,000", "question": "Will BTC hit $150,000 before 2027?", "categorySlug": btc.slug}) == "BTC 2027前价格 ↑ $150,000"
        assert L.market_said({"title": "↓ $200", "question": "", "categorySlug": zec.slug}) == "ZEC 2027前价格 ↓ $200"
        # a card left out by a saved choice that is off the page now: the choice reads on, nothing refused
        kept = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "SIM_SKIP": "ETH,BTC-HIT-2027,ZEC-HIT-2027,HSI"})
        assert kept.sim_skip == {"ETH", "BTC-HIT-2027", "ZEC-HIT-2027", "HSI"}
        # the page of that bot: 加密 holds the three daily cards; 价格阶梯, with no card, is not drawn (as 市值阶梯 since its last card went) while 自定义
        # still offers it among the sections; nothing is thrown
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            async_playwright = None
        chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"] if p and os.path.exists(p)), "")
        if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
            print("browser check skipped (no Playwright/Chromium)")
        else:
            web = m.WebServer(bot, 0, "t" * 20); web.CACHE_SECONDS = {}; port = await web.start()
            thrown = []
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
                page = await browser.new_page(viewport={"width": 390, "height": 900})
                page.on("pageerror", lambda error: thrown.append(str(error)))
                await page.add_init_script("if(!localStorage.getItem('levelsDefault')){localStorage.setItem('hideSec','[]');localStorage.setItem('levelsDefault','1')}")  # (no section hidden by choice)
                await page.goto(f"http://127.0.0.1:{port}/p/{'t' * 20}")
                await page.wait_for_selector("#g-crypto .card")
                assert await page.locator("#g-crypto .card .name").all_inner_texts() == ["BTC 01-01 涨跌", "ETH 01-01 涨跌", "BNB 01-01 涨跌"]
                assert not await page.locator("#h-crypto").is_hidden() and await page.inner_text("#h-crypto .hn") == "加密"
                for section in ("levels", "ladder"):
                    assert await page.locator(f"#h-{section}").is_hidden() and await page.locator(f"#g-{section} .card").count() == 0, section
                await page.locator("button", has_text="自定义").first.click()
                await page.wait_for_selector("#secs input[data-sec=levels]", state="attached")
                assert await page.locator("#secs input[data-sec=levels]").is_checked() and "价格阶梯" in await page.inner_text("#secs")
                assert await page.locator("#h-levels").is_hidden(), "no card: not drawn while arranging either"
                assert thrown == [], thrown
                await browser.close()
            await web.stop()
    print("JANUARY_OK")


bot = asyncio.run(run())
asyncio.run(browser_check(bot))
asyncio.run(creation_window())
asyncio.run(november())
asyncio.run(december())
asyncio.run(january())
print("RANGE_OK")
