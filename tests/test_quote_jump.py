"""1.155.49 (audit P2-026): a live price that jumps is borne out before anything is bought or quoted on it.

Each feed took the first source that answered, whatever the figure: one wrong record of Sina's was the card's price that very second, and
the trader bought on it. Now a step over QUOTE_JUMP_PERCENT (an index 0.3%, a stock 1%) is asked of a second source (JumpGuard).

Checked: the setting; the guard's own rules (another source has it too: at once; another still at the old price: refused, however long;
nobody newer to ask: by itself after a while; back again; a doubt nobody repeats; with no current price in hand only a second source's
word against it holds a print back); each feed — the Hang Seng's cash index and futures, Shanghai's Composite and A50, KOSPI, an A-share, a
Korean stock; the same with nothing newer printed after the one in doubt (a halt, the lunch break, the close); the card held meanwhile, only the
one standing on that price; orders end to end: a print 3% off buys nothing and withdraws
what rests — which stays while a second source that answers quickly is being asked, and comes off by the look the doubt asks for, not the
step's next turn — and without the check it buys; the pre-open mode's halt guard still sees the print as read; the night's anchor taken
right at a print in doubt; what /diag and the private chat say, and for how long.

Run: python tests/test_quote_jump.py
"""
import asyncio
import dataclasses
import datetime as dt
import json
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import preopen

D = m.D
tz8, tz9 = m.BEIJING, dt.timezone(dt.timedelta(hours=9))


def bj(d, h, mi, s=0): return int(dt.datetime(2026, 9, d, h, mi, s, tzinfo=tz8).timestamp() * 1000)


NOW = bj(28, 10, 30)  # Monday 09-28, 10:30 in Beijing: Shanghai, Hong Kong and Seoul all trading
ENV = {"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT,SKHYNIXUSDT", "SOURCES_OFF": "eastmoney"}


class FakeMarket(m.Binance):
    def __init__(self, c): super().__init__(c); self.now = NOW
    def now_ms(self): return self.now


def make(cls=m.Bot, **env):
    cfg = m.Config.from_env({**ENV, **env})
    return cls(cfg, m.Store(":memory:"), FakeMarket(cfg), None)


# --- the sources' records, each with its own time -----------------------------------------------------------------------------------------
PAGE = """<div><h3>恒生指數期貨(09/2026)</h3><span>日市</span><div>&#9660;{last} -169 (-0.68%) 高水12</div>
<div>最高: 24,643 最低: 24,265 前收市: 24,691 開市: 24,630</div><img alt="chart"></div>
<div><h3>恒生指數期貨(09/2026)</h3><span>夜市</span><div>&#9660;24,650 -41 (-0.17%) 低水9</div>
<div>最高: 24,700 最低: 24,600 前收市: 24,691 開市: 24,680</div><img alt="chart"></div>
<div>未平倉 (到期日：29/09/2026)</div>
<div>恒生指數現貨 &#9660;{spot} -251.04 (-1.01%) 最高: 24,537.14 最低: 24,275.56 前收市: 24,761.13 開市: 24,523.50</div>"""
at8 = lambda ms: dt.datetime.fromtimestamp(ms / 1000, tz8)


def sina_hsi(price, ms):
    return (f'var hq_str_rt_hkHSI="HSI,恒生指数,24523.50,24761.13,24537.14,24275.56,{price},' + ",".join(["0"] * 10) + f',{at8(ms):%Y/%m/%d},{at8(ms):%H:%M:%S}";').encode("gbk")


def tencent_hsi(price, ms):
    return (f'v_r_hkHSI="100~恒生指数~HSI~{price}~24761.13~24523.50~' + "~".join(["0"] * 24) + f'~{at8(ms):%Y/%m/%d %H:%M:%S}~x";').encode("gbk")


def tencent_sh(price, ms, code="000001", name="上证指数", prev="3830.00"):
    return f'v_sh{code}="1~{name}~{code}~{price}~{prev}~{prev}~' .encode("gbk") + ("~".join(["0"] * 24) + f'~{at8(ms):%Y%m%d%H%M%S}~x";').encode("gbk")


def sina_sh(price, ms, code="000001", name="上证指数", prev="3830.00"):
    return (f'var hq_str_sh{code}="{name},{prev},{prev},{price},{price},{price},' + ",".join(["0"] * 24) + f',{at8(ms):%Y-%m-%d},{at8(ms):%H:%M:%S},00";').encode("gbk")


def naver(price, ms, name="코스피", code="KOSPI", prev="3357.66"):
    change = D(price.replace(",", "")) - D(prev)
    return json.dumps({"datas": [{"itemCode": code, "stockName": name, "closePrice": price, "compareToPreviousClosePrice": f"{change:,}",
                                  "compareToPreviousPrice": {"code": "2" if change > 0 else "5"}, "fluctuationsRatio": "0.37", "openPrice": price, "highPrice": price, "lowPrice": price,
                                  "marketStatus": "OPEN", "localTradedAt": dt.datetime.fromtimestamp(ms / 1000, tz9).isoformat()}]}).encode()


def sina_kospi(price, ms, prev="3359.55"):
    change = D(price) - D(prev)
    return (f'var hq_str_znb_KOSPI="首尔综合指数,{D(price):.4f},{change:.2f},{change / D(prev) * 100:.2f},2:27 AM,1759127220,{at8(ms):%Y-%m-%d},{at8(ms):%H:%M:%S},'
            f'{prev},{prev},{price},{price},0";').encode("gbk")


def sina_a50(price, ms):
    return f'var hq_str_hf_CHA50CFD="{price},,{price},{price},14250,14000,{at8(ms):%H:%M:%S},14190,14195,0,0,0,{at8(ms):%Y-%m-%d},富时中国A50指数,1";'.encode("gbk")


class Clock:
    """main's monotonic clock, in the test's hands; everything else the real module's."""
    def __init__(self): self.t = 50_000.0
    def monotonic(self): return self.t
    def __getattr__(self, name): return getattr(time, name)


class World:
    """The sources: what each says and when it says it was printed (a price None: it does not answer)."""
    ROUTES = (("etnet.com.hk", "页"), ("rt_hkHSI", "恒指新浪"), ("r_hkHSI", "恒指腾讯"), ("q=sh000001", "上证腾讯"), ("list=sh000001", "上证新浪"),
              ("index/KOSPI", "韩指Naver"), ("znb_KOSPI", "韩指新浪"), ("q=sh688836", "宇树腾讯"), ("list=sh688836", "宇树新浪"),
              ("domestic/stock/000660", "海力士Naver"), ("CHA50", "A50新浪"))

    def __init__(self, bot, clock):
        self.bot, self.clock, self.says, self.asked, self.slow, self.contract = bot, clock, {}, [], {}, "09/2026"
        m.http_get, m.SOURCE_HEALTH = self.get, m.SourceHealth()
        m.SOURCE_HEALTH.off = bot.config.sources_off

    @property
    def now(self): return self.bot.market.now

    def say(self, **prices):
        """Each source's price, printed now unless it comes with its own time (the futures page: the future's and the index's)."""
        for name, price in prices.items():
            self.says[name] = price if isinstance(price, tuple) and name != "页" else (price, self.now)

    def on(self, seconds: float):
        """So many seconds on, on both clocks."""
        self.bot.market.now += int(seconds * 1000)
        self.clock.t += seconds

    async def get(self, url, timeout=15, headers=None):
        name = next((n for part, n in self.ROUTES if part in url), "")
        price, ms = self.says.get(name, (None, 0))
        self.asked.append(name or url)
        await asyncio.sleep(self.slow.get(name, 0))
        if price is None:
            raise m.RemoteError("HTTP 502")
        if name == "页":
            page = PAGE if price[1] else PAGE.partition("\n<div>恒生指數現貨")[0]  # (no index block at all)
            return page.format(last=price[0], spot=price[1]).replace("09/2026", self.contract).encode("utf-8")
        return {"恒指新浪": sina_hsi, "恒指腾讯": tencent_hsi, "上证腾讯": tencent_sh, "上证新浪": sina_sh, "韩指Naver": naver, "韩指新浪": sina_kospi,
                "A50新浪": sina_a50, "海力士Naver": lambda p, at: naver(p, at, "SK하이닉스", "000660", "649000"),
                "宇树腾讯": lambda p, at: tencent_sh(p, at, "688836", "宇树科技", "75.20"),
                "宇树新浪": lambda p, at: sina_sh(p, at, "688836", "宇树科技", "75.20")}[name](price, ms)


# --- the setting -----------------------------------------------------------------------------------------------------------------------------
def settings() -> None:
    limits = lambda text: m.Config.from_env({**ENV, "QUOTE_JUMP_PERCENT": text}).quote_jump
    assert m.Config.from_env(ENV).quote_jump == m.Config.__dataclass_fields__["quote_jump"].default == (0.3, 1.0) == limits(""), "on without being asked for"
    assert [limits(x) for x in ("0.5,2", "0.5% ， 2％", "0.5 2", "0.4", "0,1", "0.3;0")] == [(0.5, 2.0), (0.5, 2.0), (0.5, 2.0), (0.4, 0.4), (0.0, 1.0), (0.3, 0.0)]
    assert [limits(x) for x in ("off", "none", "关", "0", "0,0", "OFF")] == [(0.0, 0.0)] * 6
    for bad in ("x", "0.3,1,2", "-1", "21", "nan", "0.3,inf", "off,1", ","):
        try:
            limits(bad)
        except ValueError as error:
            assert "QUOTE_JUMP_PERCENT" in str(error) and "0.3,1" in str(error), (bad, error)
        else:
            raise AssertionError(bad)
    for text in ("0.3,1", "0.5,2", "0,1", "off"):  # as the variable is written, and back
        assert m.quote_jump_text(limits(text)) == text and limits(m.quote_jump_text(limits(text))) == limits(text), text
    bot = make()
    label, hint = next((label, hint) for key, label, hint in m.CONTROL_KEYS if key == "QUOTE_JUMP_PERCENT")
    assert label == "行情一下跳多少就先核对（%）" and "默认 0.3,1" in hint and "off" in hint and "撤" in hint, hint
    form = m.CONTROL_FORMS["QUOTE_JUMP_PERCENT"]
    assert form["kind"] == "text" and form["group"] == "高级" and form["presets"] == ["0.3,1", "0.5,2", "off"] and set(form["captions"]) == set(form["presets"])
    assert bot.control_value("QUOTE_JUMP_PERCENT") == "0.3,1" and make(QUOTE_JUMP_PERCENT="0").control_value("QUOTE_JUMP_PERCENT") == "off"
    # saved on the page: in force at once, on every feed (they ask the bot's configuration each time)
    assert bot.jumps.limits("index") == 0.3 and bot.jumps.limits("stock") == 1.0
    assert all(feed.jumps is bot.jumps for feed in (bot.hsi, bot.kospi, bot.cn, bot.stocks))
    bot.apply_config(dataclasses.replace(bot.config, quote_jump=(0.0, 5.0)))
    assert bot.jumps.limits("index") == 0.0 and bot.jumps.limits("stock") == 5.0
    assert bot.hsi.jumps.far("index", D("200"), D("100")) is False and bot.stocks.jumps.far("stock", D("106"), D("100")) and not bot.stocks.jumps.far("stock", D("105"), D("100"))


# --- the guard on its own ----------------------------------------------------------------------------------------------------------------------
def quote(price, source="甲", ms=NOW):
    return m.IndexQuote("x", D(price), None, None, None, None, ms, source, fetched_ms=ms)


async def guard(clock) -> None:
    told = []
    g = m.JumpGuard(lambda kind: {"index": 0.3, "stock": 1.0}[kind], told.append)
    others: list = []
    asked = []

    async def ask():
        asked.append(clock.t)
        return list(others)
    take = lambda q, base=D("100"): g.take("s", "某指数", "index", q, base, ask)
    # an ordinary step — the limit itself included — is taken without a word, and nobody is asked
    for price in ("100", "100.3", "99.7"):
        q = quote(price)
        assert await take(q) is q
    assert not asked and not told and g.why("s") == "" and g.line() == "" and g.longest() == (0.0, "")
    assert await take(quote("150"), None) is not None and await take(quote("150"), D("0")) is not None and not asked, "nothing to measure by: taken"
    # another source has it too: at once — and no card is disturbed for it
    q, others[:] = quote("103"), [quote("102.9", "乙")]
    assert await take(q) is q and len(asked) == 1 and not told and g.why("s") == g.gone("s") == ""
    assert "乙 也是 102.9，已采用" in g.line() and "今天 1 次，其中 0 次没有采用" in g.line(), g.line()
    # ...nearer the new price than the old is enough (it is on its way there); as near the old one is not
    q, others[:] = quote("104"), [quote("102", "乙")]
    assert await take(q) is q
    others[:] = [quote("101.9", "乙")]
    assert await take(quote("104")) is None and "对不上" in g.why("s") and g.gone("s") == g.why("s")
    g.doubts.clear()
    # another source, printed since, still at the old price: refused — however long it goes on
    told.clear()
    others[:] = [quote("100.1", "乙")]
    got = await take(quote("97"))
    assert got is others[0], "...and that one's own quote stands in: the price goes on moving meanwhile"
    assert told == ["s"] and g.why("s") == "某指数 甲 报 97、乙 同时报 100.1，对不上，先不下单", g.why("s")
    for _ in range(40):
        clock.t += 2
        others[:] = [quote("100.1", "乙", NOW + 1000)]
        assert await take(quote("97", ms=NOW + 1000)) is others[0]
    assert g.longest()[0] == 80 and "对不上" in g.longest()[1] and told == ["s"], "one doubt, told once"
    # its source back at the old price: over, never taken; the card is looked at again
    q = quote("100.2")
    assert await take(q) is q and g.why("s") == "" and told == ["s", "s"] and g.longest() == (0.0, "")
    assert "又回到 100.2，没有采用那一笔" in g.line() and "其中 1 次没有采用" in g.line() and "停了 80.0 秒" in g.line(), g.line()
    # the one that contradicts it misses a read: no word for the print — twenty seconds without one are
    others[:] = [quote("100.1", "乙")]
    assert await take(quote("97")) is others[0]
    others.clear()
    for n in range(1, 20):
        clock.t += 1
        assert await take(quote("97", ms=NOW + n * 1000)) is None and "对不上" in g.why("s"), n
    others[:] = [quote("100.1", "乙", NOW + 19_000)]
    assert await take(quote("97", ms=NOW + 19_000)) is others[0], "...and there it is again"
    others.clear()
    clock.t += 19.5
    assert await take(quote("97", ms=NOW + 39_000)) is None
    clock.t += 0.5
    q = quote("97", ms=NOW + 39_000)
    assert await take(q) is q and "没有别的行情源能核对，它一直这样报，已采用（停了 39.0 秒）" in g.line(), g.line()
    # nobody else to ask: by itself, once it has printed there anew and three seconds are over
    assert await take(quote("97")) is None and g.why("s") == "某指数 甲 突然报 97（刚才 100，差 -3.00%），正在核对，先不下单", g.why("s")
    clock.t += 5
    assert await take(quote("97")) is None, "the same print again bears nothing out"
    q = quote("96.9", ms=NOW + 1000)
    assert await take(q) is q and "没有别的行情源能核对" in g.line()
    assert await take(quote("97")) is None
    clock.t += 2.9
    assert await take(quote("97", ms=NOW + 1000)) is None, "a new print, too soon"
    clock.t += 0.2
    assert await take(quote("97", ms=NOW + 2000)) is not None
    # an older word of another source settles nothing (its print is from before the move): it is waited for, twenty seconds at most
    others[:] = [quote("100", "乙", NOW - 2001)]
    assert await take(quote("97")) is None
    for _ in range(19):
        clock.t += 1
        assert await take(quote("97", ms=NOW + 5000)) is None
    clock.t += 1
    assert await take(quote("97", ms=NOW + 6000)) is not None and "已采用" in g.line()
    others[:] = [quote("100", "乙", NOW - 2000)]  # (two stamps of one moment: up to two seconds apart)
    assert await take(quote("97")) is others[0]
    g.doubts.clear()
    # ...and on the print's side of the price in hand it bears nothing out either: it shows where the price has been. Twenty seconds back, no more
    # — asked about the print, or read in the first one's stead while that does not answer
    others[:] = [quote("98", "乙", NOW - 20_001)]
    assert await take(quote("97")) is None and "正在核对" in g.why("s"), g.why("s")
    clock.t += 1
    assert await take(quote("97.5", "乙", NOW - 20_001)) is None and "s" in g.doubts, g.last
    others[:] = [quote("98", "乙", NOW - 20_000)]
    assert (await take(quote("97"))).last == D("97") and "乙 也是 98，已采用" in g.last, g.last
    others.clear()
    assert await take(quote("97")) is None
    clock.t += 1
    assert (await take(quote("97.5", "乙", NOW - 20_000))).last == D("97.5") and "乙 也是 97.5，已采用" in g.last, g.last
    # the second source slow to answer: not waited for beyond ASK_S; failing: as if there were none
    kept, ended = (m.JumpGuard.SOON_S, m.JumpGuard.ASK_S), []
    assert kept == (0.6, 2.5)
    m.JumpGuard.SOON_S, m.JumpGuard.ASK_S = 0.1, 0.3
    try:
        async def slow(seconds=5.0, says=()):
            try:
                await asyncio.sleep(seconds)
                return list(says)
            finally:
                ended.append(seconds)
        began = time.monotonic()
        told.clear()
        assert await g.take("s", "某指数", "index", quote("97"), D("100"), slow) is None and 0.25 < time.monotonic() - began < 2 and told == ["s"]
        await asyncio.sleep(0)
        assert ended == [5.0], "...and its request does not run on"
        # what rests stays while it is being asked, SOON_S at the most; nothing new is sent from the first moment
        g.doubts.clear()
        told.clear()
        asking = asyncio.ensure_future(g.take("s", "某指数", "index", quote("97"), D("100"), lambda: slow(0.2, [quote("97.1", "乙")])))
        await asyncio.sleep(0.03)
        assert "正在核对，先不下单" in g.why("s") and g.gone("s") == "" and not told, "asked a moment ago"
        await asyncio.sleep(0.12)
        assert g.gone("s") == g.why("s") != "" and told == ["s"], "not settled at once: the card is looked at, and what rests comes off"
        assert (await asking).last == D("97") and g.why("s") == g.gone("s") == "" and told == ["s"]
    finally:
        m.JumpGuard.SOON_S, m.JumpGuard.ASK_S = kept

    async def broken():
        raise RuntimeError("x")
    assert await g.take("s", "某指数", "index", quote("97"), D("100"), broken) is None and g.why("s")
    # its source silent after it, and nobody else heard: the last word there is says the price in hand is wrong — the card stands still until
    # one of them answers, an hour at the most. (No news of two prices that differ, though: longest is by how long its source went on)
    clock.t += 3600
    assert g.why("s") and g.gone("s") and g.longest()[0] == 0
    clock.t += 0.5
    assert g.why("s") == "" and g.longest() == (0.0, "")
    began = clock.t
    others.clear()
    assert await take(quote("97")) is None and g.doubts["s"].at == began, "...and the next one is a doubt of its own"
    g.doubts.clear()
    # another source at the old price: its quote is taken, and the first one's doubt is not over for it at once — only its own word is, or time
    assert await take(quote("97")) is None and g.why("s")
    clock.t += 1
    q = quote("100.1", "乙", NOW - 2001)
    assert await take(q) is q
    clock.t += 10
    assert "甲 突然报 97" in g.why("s"), "a print from before the one in doubt says nothing against it"
    q = quote("100.1", "乙", NOW - 2000)
    assert await take(q) is q and g.why("s") == "", "...this one does, and the first has not repeated its own for ten seconds"
    assert g.longest() == (0.0, "") and "正在核对" not in g.line(), "a doubt that holds no card any more is not told as open"
    g.doubts.clear()
    assert await take(quote("97")) is None
    clock.t += 1
    assert await take(quote("100.1", "乙")) is not None
    clock.t += 9
    assert "甲 突然报 97" in g.why("s"), (g.why("s"), "the two still disagree")
    assert await take(quote("97", ms=NOW + 9000)) is None, "...and the first is not believed for having the last word: the other's is nine seconds old"
    clock.t += 10.5
    assert g.why("s"), "said again since: the other's word is the older one now"
    clock.t += 0.5
    assert await take(quote("97", ms=NOW + 9000)) is not None, "twenty seconds since anyone said otherwise"
    # ...a contradiction at the same look is not the last word either
    async def soon():
        clock.t += 0.25  # (the second source takes its time)
        return [quote("100.1", "乙")]
    assert (await g.take("s", "某指数", "index", quote("97"), D("100"), soon)).source == "乙"
    clock.t += 60
    assert "对不上" in g.why("s"), "both silent since: nobody knows"
    g.doubts.clear()
    # ...and one that has it too while the first is silent: borne out, as if it had been asked
    assert await take(quote("97")) is None
    clock.t += 1
    q = quote("97.2", "乙")
    assert await take(q) is q and "s" not in g.doubts and "乙 也是 97.2，已采用" in g.line(), g.line()
    # a source read once in so many seconds (QUOTE_REFRESH_SECONDS; a time-out before it; once a minute between sessions): in doubt from the one
    # read to the next, taken with the first new print there — a doubt that ended before the next read began anew each time, for ever
    for every in (11, 15, 60, 300):
        g.doubts.clear()
        began = clock.t
        assert await take(quote("97")) is None
        clock.t += every - 0.1
        assert g.why("s"), every
        clock.t += 0.1
        assert await take(quote("97", ms=NOW + every * 1000)) is not None and g.why("s") == "" and g.last.endswith(f"（停了 {every}.0 秒）"), (every, g.last)
    # within the limit again, and still nearer the print than the price in hand (a limit's width from both): that is no taking back
    refused = g.refused
    for q, how in ((quote("99.72"), "甲 现在报 99.72，不用再核对，已采用"), (quote("99.72", "乙"), "乙 也是 99.72，已采用")):
        assert await take(quote("99.69")) is None and await take(q) is q and "s" not in g.doubts and how in g.last and g.refused == refused, g.last
    assert await take(quote("99.69")) is None and await take(quote("99.85")) is not None and "又回到 99.85，没有采用那一笔" in g.last and g.refused == refused + 1
    # the limit widened, the check switched off, or nothing current left to measure by, in the middle of one: taken, and not called refused
    refused = g.refused
    for after in (lambda q: g.take("s", "某指数", "off", q, D("100"), ask), lambda q: g.take("s", "某指数", "index", q, None, ask)):
        g.limits = lambda kind: {"index": 0.3, "stock": 1.0, "off": 0.0}[kind]
        assert await take(quote("97")) is None
        q = quote("97.1")
        assert await after(q) is q and "s" not in g.doubts and "已采用" in g.last and "又回到" not in g.last and g.refused == refused, g.last
    # a step on in the same direction is the same doubt; one the other way, or another source's that is, is a new one
    assert await take(quote("97")) is None
    clock.t += 1
    assert await take(quote("95")) is None and g.doubts["s"].at == clock.t - 1
    assert await take(quote("104")) is None and g.doubts["s"].at == clock.t
    clock.t += 1
    assert await take(quote("97", "丙")) is None and g.doubts["s"].at == clock.t and g.doubts["s"].source == "丙"
    # settled by a read beside this one while the second source was being asked: this one changes nothing
    g.doubts.clear()

    async def beside():
        g.over("s", "某指数", "已采用")
        return [quote("97", "乙")]
    assert await g.take("s", "某指数", "index", quote("97"), D("100"), beside) is None and "s" not in g.doubts
    # no current price in hand (a start, the day's first print, after an outage): nothing has jumped. By yesterday's close the second source
    # is asked — it has it too, or nobody answers: taken at once, and nothing is said of it; only its word against the print holds it back
    seen, before, said = g.seen, len(asked), g.line()
    told.clear()
    first = lambda q, close=D("100"): g.take("f", "某指数", "index", q, None, ask, close)
    for word in ([quote("102.8", "乙")], [], [quote("100", "乙", NOW - 60_000)]):  # borne out; nobody; a word from before the print
        q, others[:] = quote("103"), word
        assert await first(q) is q and "f" not in g.doubts and not told and (g.seen, g.line()) == (seen, said), (word, g.line())
    assert len(asked) == before + 3 and await first(quote("100.2")) is not None and await first(quote("200"), None) is not None and len(asked) == before + 3
    others[:] = [quote("100.1", "乙")]
    assert await first(quote("103")) is others[0] and told == ["f"] and g.seen == seen + 1, "...the other's own quote stands in: it is about where the close was"
    assert g.gone("f") == g.why("f") == "某指数 甲 报 103、乙 同时报 100.1，对不上，先不下单"
    others[:] = [quote("101", "乙")]
    assert await first(quote("103")) is None and g.seen == seen + 1, "two sources, two moves: neither is a price to trade on"
    # ...and once contradicted, a read the other one misses does not let it in — whether its own quote is the price in hand by now or not
    others.clear()
    clock.t += 5
    assert await g.take("f", "某指数", "index", quote("103", ms=NOW + 5000), D("100.1"), ask, D("100")) is None and await first(quote("103", ms=NOW + 5000)) is None
    clock.t += 15
    assert await first(quote("103", ms=NOW + 20_000)) is not None and "手里也没有价，已采用" in g.last, g.last
    others[:] = [quote("102.9", "乙")]
    assert (await first(quote("103"))).last == D("103") and "已采用" in g.line() and g.why("f") == ""
    others.clear()
    # spoken of (/diag, the private message) while its source goes on giving the print: a minute after the last time, or two reads of a source
    # read more seldom. Two sources apart as a session ends are not told as open all evening
    others[:] = [quote("100.1", "乙")]
    for gap, told_for in ((0, 60), (1, 60), (30, 60), (31, 62), (300, 600)):
        g.doubts.clear()
        assert await take(quote("97")) is others[0]
        for _ in range(9):
            clock.t += 10
            assert await take(quote("97", ms=NOW + 1000)) is others[0]
        clock.t += told_for
        assert g.longest(gap) == (90.0, g.why("s")) and f"；正在核对：{g.why('s')}" in g.line(gap), (gap, g.longest(gap), g.line(gap))
        clock.t += 0.1
        assert g.longest(gap) == (0.0, "") and "正在核对" not in g.line(gap), (gap, g.longest(gap), g.line(gap))
        assert g.why("s") and g.gone("s"), "(the card itself stands still as long as before)"
        assert f"；没对上、现在没有新报价：{g.why('s')}" in g.line(gap) and [d.text for d in g.asked(gap, heard=False)] == [g.why("s")], g.line(gap)
        clock.t += 3600
        assert g.line(gap) == g.line() and "没有新报价" not in g.line() and not g.asked(gap, heard=False), g.line(gap)
    g.doubts.clear()
    # the next word of the source whose print is in doubt: the print once more, or one after it — a feed's rule that nothing takes the place of
    # what was printed later passes over neither (no_newer_print). Another source's, one from before the print, a doubt that is over: not that
    others.clear()
    assert await take(quote("97")) is None
    said_by = lambda q, stream="s": g.hears(stream, q)
    assert said_by(quote("97")) and said_by(quote("100")) and said_by(quote("100", ms=NOW + 5000))
    assert not said_by(quote("97", "乙")) and not said_by(quote("100", ms=NOW - 1)) and not said_by(quote("97"), "t")
    clock.t += 3600.5
    assert not said_by(quote("97")) and not g.why("s")
    g.doubts.clear()
    # a stock's own limit; off: nothing is ever held back; alone(): the same rules with nobody to ask
    assert g.note("t", "某股", "stock", quote("100.9"), D("100")) is None and g.note("t", "某股", "stock", quote("101.1"), D("100")) is not None
    g.doubts.clear()
    off = m.JumpGuard(lambda kind: 0.0)
    q = quote("500")
    assert await off.take("s", "某指数", "index", q, D("100"), ask) is q and off.alone("s", "某指数", "index", q, D("100")) and off.line() == ""
    assert not g.alone("s", "A50", "index", quote("97"), D("100"))
    assert g.gone("s") == g.why("s") != "", "nobody to ask: what rests comes off at once"
    clock.t += 3
    assert g.alone("s", "A50", "index", quote("97", ms=NOW + 3000), D("100")) and g.why("s") == ""
    assert g.alone("s", "A50", "index", quote("97"), None) and not g.doubts, "nothing current in hand: taken"
    # counted by the Beijing day: the next one begins at none, and yesterday's are not told as today's
    real, today = m.beijing_day, m.beijing_day()
    m.beijing_day = lambda now=None: "2999-01-01"
    try:
        assert g.day == today and g.seen > 1 and g.refused and "行情突然跳很多先核对：今天没有；最近一次" in g.line(), (g.day, g.line())
        assert not g.alone("s", "A50", "index", quote("97"), D("100")) and (g.day, g.seen, g.refused) == ("2999-01-01", 1, 0)
        assert "今天 1 次，其中 0 次没有采用；正在核对" in g.line(), g.line()
    finally:
        m.beijing_day = real


# --- each feed ---------------------------------------------------------------------------------------------------------------------------------
def fresh(clock, cls=m.Bot, **env):
    bot = make(cls, **env)
    return bot, World(bot, clock)


async def feed_hsi(clock) -> None:
    """The cash index (Sina, Tencent, the futures page's own) and the futures."""
    bot, w = fresh(clock)
    hsi = bot.hsi
    w.say(页=("24650", "24750.09"), 恒指新浪="24740", 恒指腾讯="24739")  # yesterday: the futures 24,691, the index 24,761.13
    await hsi.refresh(w.now, True)
    await hsi.refresh_spot(w.now)
    assert (hsi.quote.spot, hsi.quote.spot_source, hsi.quote.last) == (D("24740"), "新浪", D("24650")) and bot.jumps.line() == ""

    async def spot(seconds=2, **prices):
        w.on(seconds)
        w.say(**prices)
        w.asked.clear()
        await hsi.refresh_spot(w.now)
        return hsi.quote.spot, hsi.quote.spot_source
    # an ordinary second: one request
    assert await spot(恒指新浪="24760", 恒指腾讯="24759") == (D("24760"), "新浪") and w.asked == ["恒指新浪"]
    # Sina's record 3% off: Tencent still has the old price → its own stands in, the card holds
    assert await spot(恒指新浪="25502.8", 恒指腾讯="24761") == (D("24761"), "腾讯") and w.asked == ["恒指新浪", "恒指腾讯"]
    assert bot.jumps.why("恒指现货") == f"恒指现货 新浪 报 {m.fmt(D('25502.8'))}、腾讯 同时报 {m.fmt(D('24761'))}，对不上，先不下单", bot.jumps.why("恒指现货")
    # ...for as long as it lasts: a whole minute; the price in hand goes on moving with Tencent's
    for n in range(30):
        assert await spot(恒指新浪="25502.8", 恒指腾讯=str(24761 + n)) == (D(24761 + n), "腾讯")
    assert bot.jumps.longest()[0] >= 60
    # Sina's back: over
    assert await spot(恒指新浪="24792", 恒指腾讯="24791") == (D("24792"), "新浪") and bot.jumps.why("恒指现货") == "" and "没有采用" in bot.jumps.line()
    # a real jump (+0.6%): both have it → taken the same round
    assert await spot(恒指新浪="24940", 恒指腾讯="24938") == (D("24940"), "新浪") and w.asked == ["恒指新浪", "恒指腾讯"] and bot.jumps.why("恒指现货") == ""
    # Tencent not answering, and the futures page last read a minute ago (its index says nothing of now): Sina's word alone, after three seconds
    assert await spot(恒指新浪="25090", 恒指腾讯=None) == (D("24940"), "新浪") and bot.jumps.why("恒指现货")
    assert await spot(恒指新浪="25091", 恒指腾讯=None) == (D("24940"), "新浪")
    assert await spot(恒指新浪="25092", 恒指腾讯=None) == (D("25092"), "新浪") and bot.jumps.why("恒指现货") == ""
    # both timed feeds gone: the page's own index takes over once the last timed print is older than the page runs behind (8 s) —
    # far from the one in hand, it waits its three seconds as well
    took = 0
    for n in range(20):
        w.on(2)
        w.say(恒指新浪=None, 恒指腾讯=None, 页=("24650", f"24300.{10 + n}"))
        await hsi.refresh(w.now, True)
        if hsi.quote.spot_source == "etnet":
            took = 2 * (n + 1)
            break
        assert hsi.quote.spot == D("25092")
    assert 12 <= took <= 16 and hsi.quote.spot == D(f"24300.{10 + took // 2 - 1}"), (took, hsi.quote.spot)
    # 1.155.57 (the outside audit of 12-30, P1-05): the page's round and the index's own side by side, the page's older figure looked at — it is far
    # from the one in hand — while the other brings a newer one: that one stands. The older was put over it, the card's price for a second
    for sina, tencent, future in (("24905", "24903", "24660"), (None, "24903", "24655"), ("24905", None, "24650")):
        bot, w = fresh(clock)
        hsi, told = bot.hsi, []
        w.say(页=("24650", "24750.09"), 恒指新浪=None, 恒指腾讯=None)
        await hsi.refresh(w.now, True)
        for n in range(2):
            w.on(30)
            w.say(页=("24650", f"24750.{19 + n}"), 恒指新浪=None, 恒指腾讯=None)
            await hsi.refresh(w.now, True)
        assert (hsi.quote.spot, hsi.quote.spot_source) == (D("24750.20"), "etnet") and hsi.spot_error == "", (hsi.quote, hsi.spot_error)
        w.on(30)
        hsi.refreshed = hsi.spot_refreshed = -1e9  # (both rounds due)
        hsi.on_quote = lambda: told.append((int(hsi.quote.spot), hsi.quote.spot_source))
        w.say(页=(future, "24900.10"), 恒指新浪=sina, 恒指腾讯=tencent)
        w.slow.update({"页": 0.01, "恒指新浪": 0.03, "恒指腾讯": 0.03})
        await hsi.refresh(w.now)
        newest = (24905, "新浪") if sina else (24903, "腾讯")
        assert told[-1] == (int(hsi.quote.spot), hsi.quote.spot_source) == newest and hsi.quote.spot_time == w.now, (told, hsi.quote)
        first = next(n for n, (price, _) in enumerate(told) if price > 24800)
        assert all(price > 24800 for price, _ in told[first:]), told
        assert hsi.quote.last == D(future) and hsi.quote.water is None and hsi.spot_error == "" and hsi.error == "", hsi.quote  # (the futures are the page's)
    # ...and the other way about: the page without an index asks the timed feed itself, a moment after the round beside it, and is told a newer one
    bot, w = fresh(clock)
    hsi = bot.hsi
    w.say(页=("24650", "24750.09"), 恒指新浪="24760", 恒指腾讯=None)
    await hsi.refresh(w.now, True)
    await hsi.refresh_spot(w.now)
    w.on(200)  # (the one in hand too old to stand)
    hsi.refreshed = hsi.spot_refreshed = -1e9
    w.say(页=("24655", ""), 恒指新浪=("24765", w.now - 10_000), 恒指腾讯=None)
    w.slow.update({"页": 0.01, "恒指新浪": 0.03})
    told, plain = [], w.get

    async def then_newer(url, *args, **kw):
        answer = asyncio.ensure_future(plain(url, *args, **kw))
        await asyncio.sleep(0)  # (asked: what it says now is taken)
        if "rt_hkHSI" in url:
            w.say(恒指新浪=("24768", w.now))
        return await answer
    m.http_get, hsi.on_quote = then_newer, lambda: told.append(int(hsi.quote.spot))
    await hsi.refresh(w.now)
    assert told == [24765, 24768] and (hsi.quote.spot_time, hsi.quote.last) == (w.now, D("24655")), (told, hsi.quote)
    # the timed feeds failing right after a far print (they are asked again half a minute later): the card stands still meanwhile, until the
    # page's own index, some seconds behind, bears it out — or is still at the old price, and Sina has not said it again for ten seconds
    for level, how in ((24938, "etnet 也是 24,938"), (24761, "")):
        bot, w = fresh(clock)
        hsi = bot.hsi
        w.say(页=("24650", "24750.09"), 恒指新浪="24760", 恒指腾讯="24759")
        await hsi.refresh(w.now, True)
        await hsi.refresh_spot(w.now)
        w.on(1)
        w.say(恒指新浪="24940", 恒指腾讯=None)
        await hsi.refresh(w.now)
        held = []  # (seconds since, the price in hand, on hold)
        for n in range(1, 16):
            w.on(1)
            w.say(恒指新浪=None, 恒指腾讯=None, 页=("24650", f"{level}.{10 + n}"))
            await hsi.refresh(w.now)
            held.append((n, hsi.quote.spot, bool(bot.jumps.gone("恒指现货"))))
        free = next(n for n, _, on_hold in held if not on_hold)
        assert 7 <= free <= 11 and not any(on_hold for n, _, on_hold in held if n > free), (level, held)
        assert all(price == D("24760") for n, price, _ in held if n < 6) and all(int(price) == level for n, price, _ in held if n >= free), (level, held)
        assert how in bot.jumps.line() and "正在核对" not in bot.jumps.line(), bot.jumps.line()
    # one timed feed down: the page's own index is the other word there is, some seconds behind the market. Still at the old price, it denies
    # the print for as long as that lasts (the feed's word alone was taken after three seconds, and nothing put it right again); once it shows
    # the new price too, it bears it out
    for jump, least, most in ((False, 60, 60), (True, 5, 10)):
        bot, w = fresh(clock)
        hsi = bot.hsi
        w.say(页=("24650", "24761.00"), 恒指新浪="24761", 恒指腾讯="24760")
        await hsi.refresh(w.now, True)
        await hsi.refresh_spot(w.now)
        held = 0
        for n in range(1, 61):
            w.on(1)
            w.say(恒指新浪=f"24662.{n}", 恒指腾讯=None, 页=("24650", f"{24662 if jump and n > 5 else 24761}.{n}"))  # (−0.4%)
            await hsi.refresh(w.now)
            on_hold = bool(bot.jumps.why("恒指现货"))
            held += on_hold
            assert on_hold and int(hsi.quote.spot) == 24761 or jump and n > 5 and int(hsi.quote.spot) == 24662, (jump, n, hsi.quote.spot, on_hold)
        assert least <= held <= most, (jump, held, bot.jumps.line())
        assert ("etnet 也是 24,662" in bot.jumps.line()) == jump and ("etnet 同时报 24,761" in bot.jumps.why("恒指现货")) != jump, bot.jumps.line()
        # ...a word only: the quote in hand is the page's own round's business (it knows how far behind its index runs)
        if not jump:
            await hsi.refresh(w.now, True)
            before = hsi.quote
            assert before.spot_source == "etnet"
            await hsi.refresh_spot(w.now)
            assert hsi.quote is before, (hsi.quote, before)
    # ...and as much of a word when the other timed feed does not even answer: it hung until the time to ask was over, and the page's word,
    # at hand all the while, was lost with it — the wrong print was in hand three seconds later
    kept = m.JumpGuard.SOON_S, m.JumpGuard.ASK_S
    m.JumpGuard.SOON_S, m.JumpGuard.ASK_S = 0.01, 0.02
    try:
        for level, how in ((24761, ""), (24662, "etnet 也是 24,662")):
            bot, w = fresh(clock)
            hsi = bot.hsi
            w.say(页=("24650", "24761.00"), 恒指新浪="24761", 恒指腾讯="24760")
            await hsi.refresh(w.now, True)
            await hsi.refresh_spot(w.now)
            w.slow["恒指腾讯"] = 30
            free = 0
            for n in range(1, 41):
                w.on(1)
                w.asked.clear()
                w.say(恒指新浪=f"24662.{n + 10}", 恒指腾讯="24760", 页=("24650", f"{level}.{n + 10}"))
                await hsi.refresh(w.now)
                free = free or n * (not bot.jumps.why("恒指现货"))
                assert int(hsi.quote.spot) == (24662 if free else 24761) and ("恒指腾讯" in w.asked) == (not free or n == free), (n, level, hsi.quote.spot, w.asked)
            # (the page is read every other second, and its index counts as one of eight seconds ago)
            assert how in bot.jumps.line() and (2 <= free <= 10 if how else not free and "etnet 同时报 24,761" in bot.jumps.why("恒指现货")), (free, bot.jumps.line())
    finally:
        m.JumpGuard.SOON_S, m.JumpGuard.ASK_S = kept
    # ...the page itself failing since: its last index has a word for half a minute, no longer
    for since, least, most in ((15, 6, 8), (25, 3, 4)):
        bot, w = fresh(clock)
        hsi = bot.hsi
        w.say(页=("24650", "24761.00"), 恒指新浪="24761", 恒指腾讯=None)
        await hsi.refresh(w.now, True)
        await hsi.refresh_spot(w.now)
        w.says["页"] = (None, 0)
        for n in range(since):
            w.on(1)
            w.say(恒指新浪="24761", 恒指腾讯=None)
            await hsi.refresh_spot(w.now)
        held = 0
        while int(hsi.quote.spot) != 24662:
            w.on(1)
            w.say(恒指新浪=f"24662.{held + 10}", 恒指腾讯=None)
            await hsi.refresh_spot(w.now)
            held += 1
            assert held < 30, bot.jumps.line()
        assert least <= held - 1 <= most, (since, held, bot.jumps.line())
    # the day's first figure, with nothing in hand: against yesterday's close — Sina has it too, or neither timed feed answers: taken
    for sina, tencent in (("24305", "24304"), (None, None)):
        bot, w = fresh(clock)
        w.say(页=("24650", "24300.01"), 恒指新浪=sina, 恒指腾讯=tencent)
        await bot.hsi.refresh(w.now, True)
        assert bot.hsi.quote.spot == D("24300.01") and bot.jumps.why("恒指现货") == bot.jumps.line() == "", (sina, bot.jumps.line())
    # ...and after an outage the figure in hand is no price any more: nothing has jumped from it
    w.on(45 * 60)
    w.say(页=("24650", "24299.50"), 恒指新浪="24110", 恒指腾讯="24111")
    await bot.hsi.refresh_spot(w.now)
    assert (bot.hsi.quote.spot, bot.hsi.quote.spot_source) == (D("24110"), "新浪") and bot.jumps.line() == "", (bot.hsi.quote, bot.jumps.line())
    bot, w = fresh(clock)
    w.say(页=("24650", "21300.01"), 恒指新浪="24760", 恒指腾讯="24759")
    await bot.hsi.refresh(w.now, True)
    assert (bot.hsi.quote.spot, bot.hsi.quote.spot_source) == (D("24760"), "新浪") and "对不上" in bot.jumps.why("恒指现货")
    # read beside the page's round: what that one brought while the second source was being asked is not overrun by this older print
    bot, w = fresh(clock)
    hsi = bot.hsi
    w.say(页=("24650", "24750.09"), 恒指新浪="24740", 恒指腾讯="24739")
    await hsi.refresh(w.now, True)
    await hsi.refresh_spot(w.now)
    w.on(2)
    w.say(恒指新浪="24900", 恒指腾讯="24899")
    w.slow["恒指腾讯"] = 0.1
    asking = asyncio.ensure_future(hsi.refresh_spot(w.now))
    await asyncio.sleep(0.03)
    assert "正在核对" in bot.jumps.why("恒指现货")
    later = hsi.with_spot(hsi.quote, m.IndexQuote("恒生指数", D("24905"), D("24761.13"), None, None, None, w.now + 3000, "腾讯"))
    hsi.quote = later
    await asking
    assert hsi.quote is later and bot.jumps.why("恒指现货") == "", hsi.quote
    # ...nor by one heard again though it is older than Tencent's stand-in in hand (no_newer_print), borne out now
    bot, w = fresh(clock)
    hsi = bot.hsi
    w.say(页=("24650", "24750.09"), 恒指新浪="24740", 恒指腾讯="24739")
    await hsi.refresh(w.now, True)
    await hsi.refresh_spot(w.now)
    w.on(2)
    printed = w.now - 1000
    w.say(恒指新浪=("24900", printed), 恒指腾讯="24739")
    await hsi.refresh_spot(w.now)
    assert (hsi.quote.spot, hsi.quote.spot_source) == (D("24739"), "腾讯") and "对不上" in bot.jumps.why("恒指现货")
    for beside in (True, False):
        w.on(1)
        w.say(恒指新浪=("24900", printed), 恒指腾讯=("24899", w.now) if not beside else ("24741", w.now))
        w.slow["恒指腾讯"] = 0.05
        asking = asyncio.ensure_future(hsi.refresh_spot(w.now))
        await asyncio.sleep(0.02)
        if beside:
            later = hsi.quote = hsi.with_spot(hsi.quote, m.IndexQuote("恒生指数", D("24742"), D("24761.13"), None, None, None, w.now + 500, "腾讯"))
        await asking
        assert (hsi.quote is later) == beside and hsi.quote.spot == D("24742" if beside else "24900"), (beside, hsi.quote)
    assert bot.jumps.why("恒指现货") == "" and "腾讯 也是 24,899，已采用" in bot.jumps.line(), bot.jumps.line()
    # a page whose own index cannot be used (the open's first minutes, still yesterday's close): the timed feeds are asked in its round,
    # and looked at the same way
    for sina, tencent, got in (("24520", None, "24520 新浪"), ("25000", "24999", "25000 新浪"), ("25000", "24521", "24521 腾讯"), ("25000", None, "24500.5 etnet")):
        bot, w = fresh(clock)
        bot.market.now = bj(28, 9, 30, 8)
        w.say(页=("24500", "24500.5"), 恒指新浪=None, 恒指腾讯=None)
        await bot.hsi.refresh(w.now, True)
        assert (bot.hsi.quote.spot, bot.hsi.quote.spot_source) == (D("24500.5"), "etnet") and bot.jumps.line() == "", (bot.hsi.quote, bot.jumps.line())
        w.on(20)
        w.say(页=("24510", "24761.13"), 恒指新浪=sina, 恒指腾讯=tencent)
        await bot.hsi.refresh(w.now, True)
        q = bot.hsi.quote
        assert f"{q.spot} {q.spot_source}" == got and q.last == D("24510"), (sina, tencent, q)
        assert bool(bot.jumps.why("恒指现货")) == (got.partition(" ")[0] != sina), (sina, tencent, bot.jumps.why("恒指现货"))
    # the session over (16:10): the index is the day's close, however far from yesterday's — nothing trades on it, nothing is asked
    bot, w = fresh(clock)
    bot.market.now = bj(28, 16, 10, 40)
    w.say(页=("24650", None), 恒指新浪="25120", 恒指腾讯="24740")
    await bot.hsi.refresh(w.now, True)
    assert (bot.hsi.quote.spot, bot.hsi.quote.spot_source) == (D("25120"), "新浪") and bot.jumps.line() == bot.jumps.why("恒指现货") == "", bot.hsi.quote
    # the futures' own print, from one source: a wild one is not remembered — neither as the family's nor on the quote in use
    bot, w = fresh(clock)
    hsi = bot.hsi
    w.say(页=("24650", "24750.09"), 恒指新浪="24740", 恒指腾讯="24739")
    await hsi.refresh(w.now, True)
    family, = hsi.families

    async def page(price, spot, seconds=2):
        w.on(seconds)
        w.say(页=(price, spot), 恒指新浪="24740", 恒指腾讯="24739")
        await hsi.refresh(w.now, True)
        return hsi.families[family].last, hsi.quote.last
    assert await page("21872", "24750.10") == (D("24650"), D("24650"))
    assert "恒指期货" in bot.jumps.why(f"恒指期货:{family}") and bot.jumps.why("恒指现货") == ""
    assert await page("24652", "24750.11") == (D("24652"), D("24652")) and not bot.jumps.doubts
    # ...one that stays and goes on moving there is the price, three seconds later
    got = [await page(price, f"24750.{20 + n}") for n, price in enumerate(("24550", "24551", "24552"))]
    assert got == [(D("24652"), D("24652"))] * 2 + [(D("24552"), D("24552"))] and not bot.jumps.doubts, got
    # ...the next month's contract is another instrument: its first print is measured by nothing (the old one's price is not its own)
    w.on(2)
    w.contract = "10/2026"
    w.say(页=("24350", "24750.30"), 恒指新浪="24740", 恒指腾讯="24739")
    await hsi.refresh(w.now, True)
    assert (hsi.families[family].last, hsi.families[family].contract) == (D("24350"), "10/2026") and not bot.jumps.doubts, hsi.families
    # ...and the first one since a start, or after an outage, is taken as it comes: one source, and nothing it could have jumped from
    bot, w = fresh(clock)
    w.say(页=("24350", "24750.09"), 恒指新浪="24740", 恒指腾讯="24739")  # yesterday 24,691
    await bot.hsi.refresh(w.now, True)
    assert bot.hsi.families[family].last == bot.hsi.quote.last == D("24350") and bot.jumps.line() == ""
    w.on(20 * 60)
    w.say(页=("24600", "24750.10"), 恒指新浪="24740", 恒指腾讯="24739")
    await bot.hsi.refresh(w.now, True)
    assert bot.hsi.families[family].last == D("24600") and bot.jumps.line() == "", (bot.hsi.families, bot.jumps.line())


async def feed_sse(clock) -> None:
    bot, w = fresh(clock)
    cn = bot.cn
    w.say(上证腾讯="3840", 上证新浪="3840.1", A50新浪="14200")  # yesterday 3,830
    await cn.refresh(w.now, True)
    assert (cn.quote.last, cn.quote.source, cn.a50.last) == (D("3840"), "腾讯", D("14200")) and bot.jumps.line() == ""

    async def look(seconds=2, **prices):
        w.on(seconds)
        w.say(**prices)
        w.asked.clear()
        await cn.refresh(w.now, True)
        return cn.quote.last, cn.quote.source, cn.a50.last
    assert await look(上证腾讯="3955.2", 上证新浪="3840.6", A50新浪="14201") == (D("3840.6"), "新浪", D("14201")), "3% off: Sina's stands in, the A50 goes on"
    assert "上证指数 腾讯 报" in bot.jumps.why("上证") and bot.jumps.why("A50") == ""
    assert await look(上证腾讯="3841", 上证新浪="3840.9", A50新浪="14202") == (D("3841"), "腾讯", D("14202")) and bot.jumps.why("上证") == ""
    assert await look(上证腾讯="3860", 上证新浪="3859.5", A50新浪="14203") == (D("3860"), "腾讯", D("14203")), "+0.49%, both have it: at once"
    # nobody to ask: the one in hand stays, until it has printed there anew and three seconds are over
    got = [(await look(上证腾讯=p, 上证新浪=None, A50新浪="14203"))[:2] for p in ("3880", "3880.5", "3881")]
    assert got == [(D("3860"), "腾讯"), (D("3860"), "腾讯"), (D("3881"), "腾讯")] and bot.jumps.why("上证") == "", got
    assert await look(上证腾讯="3860", 上证新浪="3860", A50新浪="14203") == (D("3860"), "腾讯", D("14203"))
    # the A50 has one source: three seconds
    assert (await look(A50新浪="14600", 上证腾讯="3860.1", 上证新浪="3860"))[2] == D("14203") and "A50 新浪CFD 突然报" in bot.jumps.why("A50")
    assert (await look(A50新浪="14601", 上证腾讯="3860.2", 上证新浪="3860"))[2] == D("14203") and bot.jumps.why("上证") == ""
    assert (await look(A50新浪="14602", 上证腾讯="3860.3", 上证新浪="3860"))[2] == D("14602") and bot.jumps.why("A50") == ""
    # its first source timing out, every read of the second takes twelve seconds: a real fall gets in with the second one, and the card never
    # goes on at the old price between them
    bot, w = fresh(clock)
    cn = bot.cn
    w.say(上证腾讯=None, 上证新浪="3840", A50新浪="14200")
    await cn.refresh(w.now, True)
    free, got = [], []
    for price in ("3805", "3805.4"):
        w.on(1)
        w.say(上证新浪=price, A50新浪="14200")
        await cn.refresh(w.now, True)
        got.append(cn.quote.last)
        for _ in range(11):
            free.append(cn.quote.last == D("3840") and not bot.jumps.why("上证"))
            w.on(1)
    assert got == [D("3840"), D("3805.4")] and not any(free) and bot.jumps.why("上证") == "", (got, free)
    # ...and with the first source back, having it too: at once
    w.say(上证腾讯=None, 上证新浪="3850", A50新浪="14200")
    await cn.refresh(w.now, True)
    assert cn.quote.last == D("3805.4") and bot.jumps.why("上证")
    w.on(1)
    w.say(上证腾讯="3850.2", 上证新浪=None, A50新浪="14200")
    await cn.refresh(w.now, True)
    assert cn.quote.last == D("3850.2") and bot.jumps.why("上证") == "" and "腾讯 也是 3,850.2，已采用" in bot.jumps.line(), bot.jumps.line()
    # the open, far from yesterday's close with nothing in hand: Sina has it too, or does not answer — taken; the A50's first, whatever it is
    for sina in ("3751", None):
        bot, w = fresh(clock)
        w.say(上证腾讯="3750", 上证新浪=sina, A50新浪="13900")  # 昨收 3830; 14190
        await bot.cn.refresh(w.now, True)
        assert (bot.cn.quote.last, bot.cn.a50.last) == (D("3750"), D("13900")) and bot.jumps.line() == "", (sina, bot.jumps.line())
    # ...after an outage the figures in hand are no price any more (昨收 3830: +0.26% from it)
    bot, w = fresh(clock)
    w.say(上证腾讯="3750", 上证新浪="3750", A50新浪="13900")
    await bot.cn.refresh(w.now, True)
    w.on(65 * 60)
    w.say(上证腾讯="3840", 上证新浪="3840", A50新浪="14300")
    w.asked.clear()
    await bot.cn.refresh(w.now, True)
    assert (bot.cn.quote.last, bot.cn.a50.last) == (D("3840"), D("14300")) and bot.jumps.line() == "" and "上证新浪" not in w.asked, bot.jumps.line()
    bot, w = fresh(clock)
    w.say(上证腾讯="3750", 上证新浪="3831", A50新浪="14200")
    await bot.cn.refresh(w.now, True)
    assert bot.cn.quote.last == D("3831") and bot.jumps.why("上证")
    # outside the session (the close stands): nothing is held back
    bot, w = fresh(clock)
    bot.market.now = bj(28, 15, 30)
    w.say(上证腾讯=("3750", bj(28, 15, 0, 2)), 上证新浪=("3831", bj(28, 15, 0, 2)), A50新浪="14200")
    await bot.cn.refresh(w.now, True)
    assert bot.cn.quote.last == D("3750") and bot.jumps.why("上证") == ""


async def feed_kospi(clock) -> None:
    bot, w = fresh(clock)
    w.say(韩指Naver="3370", 韩指新浪="3370.2")
    await bot.kospi.refresh(w.now, True)
    assert (bot.kospi.quote.last, bot.kospi.quote.source) == (D("3370"), "Naver")

    async def look(seconds=2, **prices):
        w.on(seconds)
        w.say(**prices)
        w.asked.clear()
        await bot.kospi.refresh(w.now, True)
        return bot.kospi.quote.last, bot.kospi.quote.source
    assert await look(韩指Naver="3269", 韩指新浪="3370.5") == (D("3370.5"), "新浪") and bot.jumps.why("KOSPI")
    assert await look(韩指Naver="3371", 韩指新浪="3370.5") == (D("3371"), "Naver") and not bot.jumps.why("KOSPI")
    # Sina's figure is up to sixteen seconds old: its old price settles nothing until it has printed since
    at = w.now
    for n in range(4):
        assert await look(韩指Naver="3390", 韩指新浪=("3370.5", at - 4000)) == (D("3371"), "Naver"), n
    assert await look(韩指Naver="3391", 韩指新浪="3389") == (D("3391"), "Naver") and not bot.jumps.why("KOSPI")
    # after an outage the figure in hand is no price any more: nothing has jumped from it (昨收 3357.66: +0.07%)
    before = bot.jumps.line()
    assert await look(20 * 60, 韩指Naver="3360", 韩指新浪="3360") == (D("3360"), "Naver") and bot.jumps.line() == before and "韩指新浪" not in w.asked, w.asked
    # the session over (15:33 in Seoul): the close stands, however far from the last print before it — nothing is held back
    bot, w = fresh(clock)
    for when, price, at in ((bj(28, 14, 29, 50), "3350", bj(28, 14, 29, 50)), (bj(28, 14, 34), "3300", bj(28, 14, 30, 30))):
        bot.market.now = when
        w.say(韩指Naver=(price, at), 韩指新浪=("3350", at))
        await bot.kospi.refresh(w.now, True)
        assert (bot.kospi.quote.last, bot.kospi.quote.source) == (D(price), "Naver") and bot.jumps.line() == bot.jumps.why("KOSPI") == "", bot.kospi.quote


async def feed_stocks(clock) -> None:
    bot, w = fresh(clock)
    stocks = bot.stocks
    w.say(宇树腾讯="75.50", 宇树新浪="75.51", 海力士Naver="650,000")
    await stocks.refresh_live(w.now, True)
    price = lambda symbol: (stocks.live[symbol].last, stocks.live[symbol].source)
    assert price("UNITREEUSDT") == (D("75.50"), "腾讯") and price("SKHYNIXUSDT") == (D("650000"), "Naver") and bot.jumps.line() == ""

    async def look(seconds=2, **prices):
        w.on(seconds)
        w.say(**prices)
        w.asked.clear()
        await stocks.refresh_live(w.now, True)
        return price("UNITREEUSDT"), price("SKHYNIXUSDT")
    ok = D("650000"), "Naver"
    assert await look(宇树腾讯="76.20", 宇树新浪="76.21", 海力士Naver="650,000") == ((D("76.20"), "腾讯"), ok) and "宇树新浪" not in w.asked, "0.93%: a stock's ordinary second"
    assert await look(宇树腾讯="78.50", 宇树新浪="76.25", 海力士Naver="650,000") == ((D("76.25"), "新浪"), ok) and bot.jumps.why("个股:UNITREEUSDT")
    assert stocks.live["UNITREEUSDT"].fetched_ms == w.now and stocks.live_quote("UNITREEUSDT", w.now)[1] == "", "the stand-in is a quote like any other"
    assert not bot.jumps.why("个股:SKHYNIXUSDT")
    assert await look(宇树腾讯="76.30", 宇树新浪="76.31", 海力士Naver="650,000") == ((D("76.30"), "腾讯"), ok) and not bot.jumps.why("个股:UNITREEUSDT")
    assert await look(宇树腾讯="77.90", 宇树新浪="77.80", 海力士Naver="650,000") == ((D("77.90"), "腾讯"), ok) and not stocks.doubted, "+2.1%, both have it"
    # the second source's own print: one older than the price in hand does not take its place; one from ten minutes ago bears nothing out,
    # though it is where the new one is. The first source's own, older than the price in hand: it never takes its place (1.155.10), so there
    # is nothing to ask about — one answer of ten from a cache would have had the card's orders withdrawn, again and again
    back = lambda seconds: w.now + 1000 - int(seconds * 1000)  # (…so long before the look a second on)
    assert await look(1, 宇树腾讯="80.10", 宇树新浪=("77.70", back(1.5)), 海力士Naver="650,000") == ((D("77.90"), "腾讯"), ok) and "对不上" in bot.jumps.why("个股:UNITREEUSDT")
    assert await look(1, 宇树腾讯="77.91", 宇树新浪="77.90", 海力士Naver="650,000") == ((D("77.91"), "腾讯"), ok) and not stocks.doubted
    assert await look(1, 宇树腾讯="80.10", 宇树新浪=("80.05", back(11 * 60)), 海力士Naver="650,000") == ((D("77.91"), "腾讯"), ok) and "正在核对" in bot.jumps.why("个股:UNITREEUSDT")
    assert await look(1, 宇树腾讯="77.92", 宇树新浪="77.90", 海力士Naver="650,000") == ((D("77.92"), "腾讯"), ok)
    assert await look(1, 宇树腾讯=("80.10", back(2)), 宇树新浪="77.95", 海力士Naver="650,000") == ((D("77.92"), "腾讯"), ok)
    assert not bot.jumps.doubts and not stocks.doubted and "宇树新浪" not in w.asked, (bot.jumps.doubts, w.asked)
    assert await look(1, 宇树腾讯="77.90", 宇树新浪="77.90", 海力士Naver="650,000") == ((D("77.90"), "腾讯"), ok)
    # ...nor is a later source's, asked in the first one's stead while that does not answer: two minutes behind a price on its way up
    assert await look(1, 宇树腾讯=None, 宇树新浪=("76.20", back(120)), 海力士Naver="650,000") == ((D("77.90"), "腾讯"), ok) and not bot.jumps.doubts
    # two of one round in doubt: asked about side by side, not the one behind the other's second source
    real, running, most = stocks.second_word, set(), []

    async def second(symbol, *rest):
        running.add(symbol)
        most.append(len(running))
        await asyncio.sleep(0.05)
        running.discard(symbol)
        return await real(symbol, *rest)
    stocks.second_word = second
    assert await look(1, 宇树腾讯="80.10", 宇树新浪="77.95", 海力士Naver="665,000") == ((D("77.95"), "新浪"), ok) and max(most) == 2, most
    # ...and while one is asked about, another stock's print older than the price in hand is nobody's price either
    assert await look(1, 宇树腾讯="77.90", 宇树新浪="77.90", 海力士Naver="650,000") == ((D("77.90"), "腾讯"), ok) and not bot.jumps.doubts
    seen = []

    async def meanwhile(symbol, *rest):
        seen.append((symbol, price("UNITREEUSDT")))
        return await real(symbol, *rest)
    stocks.second_word = meanwhile
    assert await look(1, 宇树腾讯=("80.10", back(2)), 宇树新浪="77.95", 海力士Naver="665,000") == ((D("77.90"), "腾讯"), ok)
    assert seen == [("SKHYNIXUSDT", (D("77.90"), "腾讯"))], seen
    del stocks.second_word
    assert await look(1, 宇树腾讯="77.90", 宇树新浪="77.90", 海力士Naver="650,000") == ((D("77.90"), "腾讯"), ok) and not bot.jumps.doubts
    # nobody else answers: held, then by itself. A second source stuck ten minutes ago is none: three seconds are waited, not twenty
    got = [await look(宇树腾讯=p, 宇树新浪=None, 海力士Naver="650,000") for p in ("79.50", "79.51", "79.52")]
    assert [g[0][0] for g in got] == [D("77.90"), D("77.90"), D("79.52")], got
    got = [await look(宇树腾讯=p, 宇树新浪=("79.50", back(11 * 60)), 海力士Naver="650,000") for p in ("81.20", "81.21", "81.22")]
    assert [g[0][0] for g in got] == [D("79.52"), D("79.52"), D("81.22")], got
    # a Korean stock has Naver alone
    got = [await look(宇树腾讯="79.52", 宇树新浪="79.52", 海力士Naver=p) for p in ("630,000", "630,500", "631,000")]
    assert [g[1][0] for g in got] == [D("650000"), D("650000"), D("631000")] and "海力士" in bot.jumps.line(), got
    assert sorted(w.asked) == ["宇树腾讯", "海力士Naver"], (w.asked, "...and nobody else is asked about it")
    # ...read every fifteen seconds (QUOTE_REFRESH_SECONDS): with the second read; the card stands still all the while — also while Naver fails
    bot, w = fresh(clock)
    w.say(宇树腾讯="75.50", 宇树新浪="75.51", 海力士Naver="650,000")
    await bot.stocks.refresh_live(w.now, True)
    got = []
    for price in ("663,000", None, "663,500"):
        w.on(15)
        w.say(宇树腾讯="75.50", 海力士Naver=price)
        assert not got or bot.jumps.gone("个股:SKHYNIXUSDT"), got
        await bot.stocks.refresh_live(w.now, True)
        got.append(price_of(bot, "SKHYNIXUSDT"))
    assert got == [D("650000"), D("650000"), D("663500")] and not bot.jumps.why("个股:SKHYNIXUSDT") and "停了 30.0 秒" in bot.jumps.line(), (got, bot.jumps.line())
    # the very first print of the day, with nothing in hand: against yesterday's close (75.20) — a second source's word against it holds it
    # back; none, or a Korean stock's (649,000 → 720,000, Naver alone): taken, as ever
    bot, w = fresh(clock)
    w.say(宇树腾讯="90.24", 宇树新浪="75.30", 海力士Naver="720,000")
    await bot.stocks.refresh_live(w.now, True)
    assert price_of(bot, "UNITREEUSDT") == D("75.30") and bot.jumps.why("个股:UNITREEUSDT")
    assert price_of(bot, "SKHYNIXUSDT") == D("720000") and not bot.jumps.why("个股:SKHYNIXUSDT")
    for sina in ("90.20", None):
        bot, w = fresh(clock)
        w.say(宇树腾讯="90.24", 宇树新浪=sina, 海力士Naver="650,000")
        await bot.stocks.refresh_live(w.now, True)
        assert price_of(bot, "UNITREEUSDT") == D("90.24") and bot.jumps.line() == "", (sina, bot.jumps.line())
    # ...the second source still on the opening's placeholder (yesterday's close, stamped now) contradicts nothing
    bot, w = fresh(clock)
    bot.market.now = bj(28, 9, 30, 20)
    w.say(宇树腾讯="72.00", 宇树新浪="75.20", 海力士Naver="650,000")
    await bot.stocks.refresh_live(w.now, True)
    assert price_of(bot, "UNITREEUSDT") == D("72.00") and bot.jumps.line() == "", bot.jumps.line()
    # ...and the placeholder in hand, stamped after the other source's first print, does not stand in the way of what that is settled to be
    # (its own print, or the other one's quote in its stead)
    for again, want in ((None, D("72.00")), ("75.35", D("75.35")), (("75.35", bj(28, 9, 30, 19)), D("75.35"))):
        bot, w = fresh(clock)
        bot.market.now = bj(28, 9, 30, 20)
        w.say(宇树腾讯="75.20", 宇树新浪="75.20", 海力士Naver="650,000")
        await bot.stocks.refresh_live(w.now, True)
        assert "视为尚未成交" in bot.stocks.live_quote("UNITREEUSDT", w.now)[1]
        real = bot.stocks.second_word

        async def second_time(symbol, *rest, w=w, again=again, real=real):
            w.say(宇树腾讯=again)
            return await real(symbol, *rest)
        bot.stocks.second_word = second_time
        w.on(1)
        w.say(宇树腾讯=None, 宇树新浪=("72.00", bj(28, 9, 30, 19)))
        await bot.stocks.refresh_live(w.now, True)
        assert price_of(bot, "UNITREEUSDT") == want and bool(bot.jumps.why("个股:UNITREEUSDT")) == bool(again), (again, bot.stocks.live)
    bot, w = fresh(clock)
    w.say(宇树腾讯="90.24", 宇树新浪=None, 海力士Naver="650,000")
    await bot.stocks.refresh_live(w.now, True)
    # ...as the first after an outage is: the price in hand is one no card would use any more
    w.on(m.StockMarket.LIVE_STALE_MS / 1000 + 60)
    w.say(宇树腾讯="86.10", 宇树新浪="86.12", 海力士Naver="610,000")
    await bot.stocks.refresh_live(w.now, True)
    assert (price_of(bot, "UNITREEUSDT"), price_of(bot, "SKHYNIXUSDT")) == (D("86.10"), D("610000")) and bot.jumps.line() == "", bot.jumps.line()
    # the pre-open mode's halt and price-limit guard judges what the exchange's feed says, in doubt or not
    sees = lambda symbol: preopen.Controller.exchange_quote(types.SimpleNamespace(owner=bot), types.SimpleNamespace(symbol=symbol))
    w.on(2)
    w.say(宇树腾讯="90.24", 宇树新浪="86.10", 海力士Naver="650,000")
    await bot.stocks.refresh_live(w.now, True)
    assert (price_of(bot, "UNITREEUSDT"), price_of(bot, "SKHYNIXUSDT")) == (D("86.10"), D("610000")) and len(bot.jumps.doubts) == 2
    assert (sees("UNITREEUSDT").last, sees("SKHYNIXUSDT").last) == (D("90.24"), D("650000"))
    w.on(2)
    w.say(宇树腾讯="86.11", 宇树新浪="86.10", 海力士Naver="610,500")
    await bot.stocks.refresh_live(w.now, True)
    assert (sees("UNITREEUSDT").last, sees("SKHYNIXUSDT").last) == (D("86.11"), D("610500")) and not bot.stocks.doubted
    assert [m.StockMarket.called(s) for s in ("UNITREEUSDT", "SKHYNIXUSDT", "ZHIPUUSDT")] == ["宇树 UNITREE现货", "SK 海力士现货", "智谱现货"]
    # the closing auction's print in doubt: the one before it, minutes old, is not remembered as the day's close; borne out, it is
    bot, w = fresh(clock)
    ticker, saved = bot.config.tickers["UNITREEUSDT"], lambda: bot.store.get("live_close:UNITREEUSDT")
    bot.market.now = bj(28, 14, 57)
    w.say(宇树腾讯="75.50", 宇树新浪="75.51", 海力士Naver="650,000")
    await bot.stocks.refresh_live(w.now, True)
    bot.market.now = bj(28, 15, 1, 5)
    w.say(宇树腾讯=("78.50", bj(28, 15, 0, 2)), 宇树新浪=None)
    await bot.stocks.refresh_live(w.now, True)
    assert price_of(bot, "UNITREEUSDT") == D("75.50") and bot.jumps.why("个股:UNITREEUSDT")
    bot.note_live_close("UNITREEUSDT", ticker, w.now)
    assert saved() is None, saved()
    w.on(5 * 60)  # (...nor when nobody answers for a while)
    w.say(宇树腾讯=None, 宇树新浪=None)
    await bot.stocks.refresh_live(w.now, True)
    bot.note_live_close("UNITREEUSDT", ticker, w.now)
    assert saved() is None, saved()
    w.on(2)
    w.say(宇树腾讯=("78.50", bj(28, 15, 0, 2)), 宇树新浪=("78.50", bj(28, 15, 0, 3)))
    await bot.stocks.refresh_live(w.now, True)
    bot.note_live_close("UNITREEUSDT", ticker, w.now)
    assert saved() == [bj(28, 15, 0), "78.50", "腾讯"], saved()
    # the check off: the first source's figure, whatever it is, and nobody else is asked
    bot, w = fresh(clock, QUOTE_JUMP_PERCENT="off")
    w.say(宇树腾讯="75.50", 宇树新浪="75.51", 海力士Naver="650,000", 上证腾讯="3850", 上证新浪="3850", A50新浪="14200", 韩指Naver="3370", 韩指新浪="3370")
    for prices in ({}, {"宇树腾讯": "90", "上证腾讯": "3000", "韩指Naver": "3000", "A50新浪": "15000", "海力士Naver": "700,000"}):
        w.on(2)
        w.say(**{**{k: v[0] for k, v in w.says.items()}, **prices})
        w.asked.clear()
        await asyncio.gather(bot.stocks.refresh_live(w.now, True), bot.cn.refresh(w.now, True), bot.kospi.refresh(w.now, True))
    assert (price_of(bot, "UNITREEUSDT"), price_of(bot, "SKHYNIXUSDT"), bot.cn.quote.last, bot.cn.a50.last, bot.kospi.quote.last) == (D("90"), D("700000"), D("3000"), D("15000"), D("3000"))
    assert not {"宇树新浪", "上证新浪", "韩指新浪"} & set(w.asked) and bot.jumps.line() == ""


async def no_newer_print(clock) -> None:
    """A print in doubt, the second source's old price a second younger in hand — and nothing printed after them: a halt, the lunch break, the
    close, a quiet minute. What the first source goes on saying was passed over then as older than the price in hand: nothing settled the doubt,
    the card stood still for an hour, the old price was good again after that, and a stock's close was not remembered."""
    feeds = {
        "恒指现货": ("恒指新浪", "恒指腾讯", "24500.00", "24650.00", "24501.00", lambda bot, now: bot.hsi.refresh_spot(now), lambda bot: (bot.hsi.quote.spot, bot.hsi.quote.spot_source)),
        "上证": ("上证腾讯", "上证新浪", "3850.00", "3870.00", "3851.00", lambda bot, now: bot.cn.refresh(now, True), lambda bot: (bot.cn.quote.last, bot.cn.quote.source)),
        "KOSPI": ("韩指Naver", "韩指新浪", "3370.00", "3390.00", "3371.00", lambda bot, now: bot.kospi.refresh(now, True), lambda bot: (bot.kospi.quote.last, bot.kospi.quote.source)),
        "个股:UNITREEUSDT": ("宇树腾讯", "宇树新浪", "77.90", "80.10", "77.95", lambda bot, now: bot.stocks.refresh_live(now, True),
                            lambda bot: (bot.stocks.live["UNITREEUSDT"].last, bot.stocks.live["UNITREEUSDT"].source))}
    for stream, (first, second, old, new, near, read, price) in feeds.items():
        async def scene(*rounds, at=NOW, seconds=1):
            """Each round's two records, (price, seconds after the jump) or a price of that first moment; → [(the price in hand, its source, on hold)]."""
            bot, w = fresh(clock)
            bot.market.now = at
            w.say(**{first: (old, at - 1000), second: (old, at - 1000)}, 页=("24520", "24500.00"), 海力士Naver="650,000", A50新浪="14200")
            if stream == "恒指现货":
                await bot.hsi.refresh_page(w.now)
            await read(bot, w.now)
            w.on(3)
            jumped, got = w.now, []
            for n, says in enumerate(rounds):
                if n:
                    w.on(seconds)
                of = lambda say, later: (None, 0) if say is None else (say[0], jumped + int(say[1] * 1000)) if isinstance(say, tuple) else (say, jumped + later)
                w.say(**{first: of(says[0], -1000), second: of(says[1], 0)}, 海力士Naver="650,000", A50新浪="14200")
                await read(bot, w.now)
                got.append((*price(bot), bool(bot.jumps.why(stream))))
            return got, bot, w
        name = {n: "新浪" if "新浪" in n else "Naver" if "Naver" in n else "腾讯" for n in (first, second)}
        stands, taken = (D(old), name[second], True), (D(new), name[first], False)
        # a real jump, the second source at the old price once: taken as soon as that one has it too
        got, bot, w = await scene((new, old), (new, new), (new, new))
        assert got == [stands, taken, taken] and "也是" in bot.jumps.last, (stream, got, bot.jumps.last)
        # one wrong record, put right at the next read: over at once
        got, bot, w = await scene((new, old), (old, old))
        assert got == [stands, (D(old), got[1][1], False)] and "没有采用那一笔" in bot.jumps.last, (stream, got, bot.jumps.last)  # (whose of the two: a stock keeps the later stamp)
        # ...an answer from before the print (a cache's) is no word on it: the doubt stays, and it takes nobody's place
        got, bot, w = await scene((new, old), ((old, -1.5), old), (new, new))
        assert got == [stands, stands, taken], (stream, got)
        # the second source gone after its one word: by the first one's alone, twenty seconds later
        got, bot, w = await scene((new, old), *[(new, None)] * 21)
        assert got == [stands] * 20 + [taken] * 2, (stream, got)
        # the two go on contradicting each other: held for as long, the price in hand the second one's latest
        got, bot, w = await scene((new, old), *[(new, (near if n % 2 else old, n)) for n in range(1, 30)])
        assert got == [(D(near if n % 2 else old), name[second], True) for n in range(30)], (stream, got)
        # ...and one that prints again itself goes on as ever
        got, bot, w = await scene((new, old), ((new, 1), (new, 1)))
        assert got == [stands, taken], (stream, got)
    # the last print before the lunch break: settled within it, and the afternoon begins with a price nobody doubts
    at = bj(28, 11, 29, 56)
    got, bot, w = await scene((new, old), *[(new, new)] * 3, at=at, seconds=60)
    assert got == [stands, taken, taken, taken], got
    # ...and the last one before the close: the day's close is that one. It was not remembered at all, and the next day's card began from the bar
    at = bj(28, 14, 59, 56)
    got, bot, w = await scene((new, old), *[(new, new)] * 3, at=at, seconds=60)
    assert got[-1] == taken, got
    symbol = "UNITREEUSDT"
    bot.note_live_close(symbol, bot.config.tickers[symbol], w.now)
    assert bot.store.get(f"live_close:{symbol}") == [bj(28, 15, 0), "80.10", "腾讯"], bot.store.get(f"live_close:{symbol}")


def price_of(bot, symbol):
    return bot.stocks.live[symbol].last


# --- the cards, and the orders ---------------------------------------------------------------------------------------------------------------------
FRIDAY = dt.date(2026, 9, 25)
SIM = {"SIM_WAYS": "both", "SIM_MARKETS": "all", "SIM_MAKER_MIN_BID": "0", "SIM_MAKER_EXIT_CENTS": "0", "SIM_MAKER_SESSION": "off", "SIM_MAKER_POINTS": "off",
       "SIM_MAKER_SPREAD_CENTS": "10", "SIM_TAKER_MAX_SHARES": "0", "SIM_TAKER_SWEEP_SHARES": "0", "SIM_MAKER_DEEPER": "off", "SIM_MAKER_FOLLOW_SETTLE_SECONDS": "0",
       "SIM_MAKER_SWEEP_SETTLE_SECONDS": "0", "SIM_MAKER_FLOOR_SHARES": "0", "SIM_MARKET_BLEND": "none", "SIM_MAX_FAIR_CENTS": "100"}  # (as test_late_edge's)
CARDS = ("HSI", "KOSPI", "SSE", "UNITREEUSDT", "SKHYNIXUSDT")
PLAIN = {"页": ("24650", "24750.09"), "恒指新浪": "24740", "恒指腾讯": "24739", "上证腾讯": "3830", "上证新浪": "3830.1", "A50新浪": "14200", "韩指Naver": "3360",
         "韩指新浪": "3360", "宇树腾讯": "75.30", "宇树新浪": "75.31", "海力士Naver": "650,000"}  # every market about where it closed on Friday


class Desk(World):
    """A bot with its five daily cards on real quotes and real odds, one book each; ``look``: every feed read, then the trader's step."""
    def __init__(self, bot, clock, bids=(("0.40", "300"),), asks=(("0.60", "400"),)):
        super().__init__(bot, clock)
        self.bids, self.asks, self.woken = bids, asks, []
        bot.hsi_daily.daily, bot.kospi.daily = {FRIDAY: D("24761.13")}, {FRIDAY: D("3357.66")}
        for symbol, close, hour, minute in (("UNITREEUSDT", "75.20", 15, 0), ("SKHYNIXUSDT", "649000", 14, 30)):
            bot.store.put(f"live_close:{symbol}", [int(dt.datetime(2026, 9, 25, hour, minute, tzinfo=tz8).timestamp() * 1000), close, "09-25 "])
        real = bot.priced
        bot.priced = lambda keys, now=False: (self.woken.append((sorted(keys), now)), real(keys, now=now))[1]

    async def read(self, **prices):
        bot, now = self.bot, self.now
        self.say(**prices)
        await bot.hsi.refresh(now, True)
        await bot.hsi.refresh_spot(now)
        await asyncio.gather(bot.cn.refresh(now, True), bot.kospi.refresh(now, True), bot.stocks.refresh_live(now, True))
        for symbol in self.bot.config.symbols:
            bot.snapshots[symbol] = {"quote": m.Quote(D("12"), now, "last")}
        for title, odds in bot.odds_items(now):
            key, target = bot.predict_key(title), getattr(odds, "target", dt.date(2026, 9, 28))
            level = lambda rows: tuple((D(p), D(q)) for p, q in rows)
            bot.predict.books[key] = m.PredictBook(key, m.predict_slug(bot.config.predict_slugs[key], target), f"9{CARDS.index(key)}", "t", level(self.bids), level(self.asks), now)

    async def look(self, seconds=2, **prices):
        """→ {card: why its price may not be traded on} after the reads; the orders are in orders()."""
        self.on(seconds)
        await self.read(**{**PLAIN, **prices})
        self.bot.sim_ran = -1e9
        markets = {mk.key: mk for mk in self.bot.sim_markets(self.now)}
        assert set(CARDS) <= set(markets), (set(markets), self.bot.odds_items(self.now))
        await self.bot.sim_step(self.now)
        return {key: markets[key].price_problem for key in CARDS if markets[key].price_problem}

    def orders(self, status=("open", "resting", "pending")) -> set:
        return {(tid.split("|")[0].partition(":")[2] or tid.split("|")[0], t["side"], "挂" if t["maker"] else "吃") for tid, t in self.bot.sim_trades().items() if t["status"] in status}


WILD = {"HSI": {"恒指新浪": "25482"}, "KOSPI": {"韩指Naver": "3460"}, "SSE": {"上证腾讯": "3945"}, "UNITREEUSDT": {"宇树腾讯": "77.60"}, "SKHYNIXUSDT": {"海力士Naver": "669,500"}}  # +3%


async def orders(clock) -> None:
    """The audit's own acceptance: a source gives a price 3% off, a second one does not → nothing is bought on it."""
    slug_key = lambda bot: {m.predict_slug(bot.config.predict_slugs[key], dt.date(2026, 9, 28)): key for key in CARDS}
    for key, wild in WILD.items():
        bot = make(**SIM)
        desk, name = Desk(bot, clock), slug_key(bot)
        assert await desk.look() == {} and not bot.sim_trades(), "every market about where it closed, 60¢ asked: nothing to buy"
        desk.woken.clear()
        held = await desk.look(**wild)
        assert set(held) == {key} and "先不下单" in held[key], (key, held)
        assert any(now and key in keys and not set(keys) & (set(CARDS) - {key}) for keys, now in desk.woken), (desk.woken, "looked at now: the price in hand did not move, nothing else would wake the card")
        odds = dict((bot.predict_key(title), odds) for title, odds in bot.odds_items(desk.now))
        assert odds[key].warn == odds[key].stale == held[key] and not any(odds[k].warn for k in CARDS if k != key), "said on its card, no other's"
        assert not bot.sim_trades(), (key, bot.sim_trades())
        assert await desk.look() == {} and not bot.sim_trades() and "没有采用" in bot.jumps.line(), "the source right again: on as before"
        # without the check (as before 1.155.49): bought that very second
        bot = make(**SIM, QUOTE_JUMP_PERCENT="off")
        desk = Desk(bot, clock)
        assert await desk.look() == {} and not bot.sim_trades() and await desk.look(**wild) == {}
        (tid, trade), = bot.sim_trades().items()
        assert name[tid.split("|")[0]] == key and trade["side"] == "up" and not trade["maker"], (key, bot.sim_trades())
        # the same move in every source: bought the same second as well — but the one a Korean stock's single source can only bear out itself
        both = {**wild, **{"HSI": {"恒指腾讯": "25480"}, "KOSPI": {"韩指新浪": "3459"}, "SSE": {"上证新浪": "3944"}, "UNITREEUSDT": {"宇树新浪": "77.58"}}.get(key, {})}
        bot = make(**SIM)
        desk = Desk(bot, clock)
        await desk.look()
        held, n = await desk.look(**both), 0
        while held:
            assert key == "SKHYNIXUSDT" and set(held) == {key} and not bot.sim_trades(), (key, held)
            n += 1
            held = await desk.look(seconds=1, 海力士Naver=f"669,{500 + n}")
        assert n == (3 if key == "SKHYNIXUSDT" else 0) and len(bot.sim_trades()) == 1, (key, n, bot.sim_trades())
    # what rests on that price comes off, alone; and goes back once the figures agree
    bot = make(**{**SIM, "SIM_WAYS": "maker", "SIM_MAKER_SPREAD_CENTS": "0"})
    desk, name = Desk(bot, clock, bids=(("0.30", "300"),), asks=(("0.72", "400"),)), slug_key(bot)
    await desk.look()
    resting = lambda: {name[tid.split("|")[0]] for tid, t in bot.sim_trades().items() if t["status"] == "resting"}
    assert resting() == set(CARDS), bot.sim_trades()
    assert set(await desk.look(恒指新浪="25482")) == {"HSI"}
    assert resting() == set(CARDS) - {"HSI"}, bot.sim_trades()
    assert set(await desk.look(恒指新浪="25482")) == {"HSI"} and resting() == set(CARDS) - {"HSI"}, "...and is not placed again meanwhile"
    assert await desk.look() == {}
    for _ in range(3):
        await desk.look(seconds=61)
    assert resting() == set(CARDS), bot.sim_trades()
    # a second source that answers quickly: what rests keeps its place, nothing new is sent while it is asked; one that does not: it comes off
    for wait, off in ((0.1, set()), (0.9, {"HSI"})):
        desk.on(2)
        desk.say(**{**PLAIN, "恒指新浪": "24900", "恒指腾讯": "24898"})  # (+0.65%, both have it)
        desk.slow["恒指腾讯"] = wait
        desk.woken.clear()
        asking = asyncio.ensure_future(bot.hsi.refresh_spot(desk.now))
        await asyncio.sleep(wait - 0.05)
        mk, = [x for x in bot.sim_markets(desk.now) if x.key == "HSI"]
        assert "正在核对，先不下单" in mk.hold and bool(mk.price_problem) == bool(off), (wait, mk.hold, mk.price_problem)
        assert [keys for keys, now in desk.woken if now] == ([["HSI"]] if off else []), (wait, desk.woken)
        # by the look the doubt itself asks for: the step may be five seconds off, and a move that is real is over by then
        await asyncio.gather(*bot.predict.express_tasks)
        assert resting() == set(CARDS) - off, (wait, "the look asked for", bot.sim_trades())
        await bot.sim_express("HSI")
        assert resting() == set(CARDS) - off and len(bot.sim_trades()) >= len(CARDS), (wait, "any other look meanwhile: the same, and nothing new", bot.sim_trades())
        bot.sim_ran = -1e9
        await bot.sim_step(desk.now)
        assert resting() == set(CARDS) - off, (wait, bot.sim_trades())
        await asking
        assert bot.hsi.quote.spot == D("24900") and bot.jumps.why("恒指现货") == ""
        desk.slow.clear()
        for _ in range(3):
            await desk.look(seconds=61)
        assert resting() == set(CARDS), (wait, bot.sim_trades())


async def windows(clock) -> None:
    """宇树's 15-minute card, led by the exchange's price (LEAD_QUOTE): it holds with its stock's doubt, nothing else of it changes."""
    bot = make(**SIM)
    w = World(bot, clock)
    card = bot.updowns["UNITREE-15M"]
    spec = m.WINDOW_UPDOWN_MARKETS[0].current(NOW + 5 * 60_000)
    assert spec.start_ms == NOW - 60_000 and card.lead_code == "688836" and card.lead_mode == "on"
    bot.market.now = NOW + 5 * 60_000
    card.spec = spec
    bot.store.put(f"updown:{spec.slug}:start", {"open": spec.start_ms, "close": "90.0000", "read_ms": NOW + 1000})
    bot.store.put(f"updown:{spec.slug}:lead", {"price": "75.30", "at": NOW + 500, "read_ms": NOW + 1000, "source": "腾讯"})
    card.price, card.priced_ms, card.index_ms, card.sigma, card.sigma_ms = D("90.0400"), w.now, w.now, 0.5, w.now
    say = lambda price, other: w.say(宇树腾讯=price, 宇树新浪=other, 海力士Naver="650,000")

    async def read(price, other, seconds=2):
        w.on(seconds)
        say(price, other)
        await bot.stocks.refresh_live(w.now, True)
        card.priced_ms = card.index_ms = w.now
        card.note_lead(bot.stocks.live["UNITREEUSDT"], w.now)
        odds = card.odds(w.now)
        return card.effective(w.now), bot.doubted(bot.lead_stream(card, w.now)), bot.updown_hold(card, odds, w.now)[0] if isinstance(odds, m.UpDownOdds) else odds
    first = await read("75.33", "75.33")
    assert first[0][1].startswith("交易所现价先行") and first[1] == "", first
    def card_says():
        """→ (why nothing new is sent, why what rests comes off), as the trader has them."""
        level = lambda *rows: tuple((D(p), D(q)) for p, q in rows)
        bot.predict.books["UNITREE-15M"] = m.PredictBook("UNITREE-15M", spec.slug, "77", "t", level(("0.40", "300")), level(("0.60", "400")), w.now)
        bot.predict.info[spec.slug] = {"outcomes": ["Up", "Down"]}
        mk, = [x for x in bot.sim_markets(w.now) if x.key == "UNITREE-15M"]
        return mk.hold, mk.price_problem
    assert card_says()[1] == "", card_says()
    led = await read("77.60", "75.34")
    assert "先不下单" in led[1] and led[2] == led[1] and led[0][0] < D("90.1"), led
    assert card_says() == (led[1], led[1])
    bot.jumps.doubts["个股:UNITREEUSDT"].told = False  # (asked about a moment ago: what rests keeps its place)
    assert card_says() == (led[1], "")
    assert (await read("75.35", "75.35"))[1] == "" and card_says()[1] == ""
    # on the index alone (LEAD_QUOTE off): the stock's print is none of its business
    card.lead_mode = "off"
    assert (await read("77.60", "75.34"))[1] == "" and bot.jumps.why("个股:UNITREEUSDT")
    # its cards are woken with the stock's
    woken = []
    bot.priced = lambda keys, now=False: woken.append(sorted(keys))
    bot.quote_doubted("个股:UNITREEUSDT")
    bot.quote_doubted("A50")
    bot.quote_doubted("恒指期货:HSI")
    bot.quote_doubted("KOSPI")
    assert woken == [sorted({"UNITREEUSDT", "UNITREE-15M"}), ["SSE"], ["HSI"], ["KOSPI"]], woken


async def after_hours(clock) -> None:
    """After the close the Hang Seng's card stands on the futures and Shanghai's on the A50: each on its own doubt."""
    at = bj(28, 18, 0)
    bot = make(**SIM)
    w = World(bot, clock)
    bot.market.now = at
    bot.hsi_daily.daily = {FRIDAY: D("24761.13"), dt.date(2026, 9, 28): D("24740")}
    bot.store.put("anchor:HSI", [bj(28, 16, 10), "24650", "16:10 现货收市时", "09/2026", bj(28, 16, 10, 1), bj(28, 16, 10, 1)])
    quote = lambda last, ms: m.FuturesQuote("恒指期货(09/2026)夜市", D(last), D("24691"), None, None, None, ms, "etnet", D("24740"), "etnet", D("24761.13"), None,
                                            session="夜市", fetched_ms=ms)
    hsi = bot.hsi
    hsi.remember(quote("24660", at), at)
    hsi.quote = hsi.families["HSI"]
    odds = bot.hsi_odds(at)
    assert isinstance(odds, m.CloseOdds) and odds.mode == "盘后" and bot.doubted(bot.price_stream("HSI", odds)) == "", odds
    w.on(2)
    hsi.remember(quote("25400", w.now), w.now)
    assert hsi.families["HSI"].last == D("24660")
    items = dict((bot.predict_key(title), o) for title, o in bot.odds_items(w.now, only="HSI"))
    assert "恒指期货 etnet 突然报" in items["HSI"].stale and items["HSI"].warn, items["HSI"]
    bot.jumps.note("恒指现货", "恒指现货", "index", quote_("25000", w.now), D("24740"))
    bot.jumps.over("恒指期货:HSI", "恒指期货", "x")
    assert bot.doubted(bot.price_stream("HSI", bot.hsi_odds(w.now))) == "", "the cash index's doubt is not the futures' card's"
    direct, proxy = types.SimpleNamespace(direct=True), types.SimpleNamespace(direct=False)
    bot.jumps.doubts.clear()
    for stream in ("上证", "A50", "KOSPI", "个股:UNITREEUSDT", "恒指现货"):
        bot.jumps.note(stream, stream, "index", quote_("103", w.now), D("100"))
        got = {(key, kind) for key in CARDS for kind, o in (("盘中", direct), ("盘后", proxy)) if bot.doubted(bot.price_stream(key, o))}
        assert got == {{"上证": ("SSE", "盘中"), "A50": ("SSE", "盘后"), "KOSPI": ("KOSPI", "盘中"), "个股:UNITREEUSDT": ("UNITREEUSDT", "盘中"), "恒指现货": ("HSI", "盘中")}[stream]}, (stream, got)
        bot.jumps.doubts.clear()


async def closing(clock) -> None:
    """What is kept as the cash session ends, a price in doubt just then: the future's at 16:10 is the night's anchor (note_hsi_close_print)."""
    step, spike = (lambda s: 24650 if s < 59 else 24750), (lambda s: 25400 if 60 <= s < 62 else 24650)  # seconds since 16:09
    for what, level, down, wanted in (("a step up at 16:09:59 that stays", step, (), 24750), ("one print 3% off at 16:10:00", spike, (), 24650),
                                      ("the page not answering 16:09:20–16:10:02, a step up meanwhile", step, range(20, 63), 24750)):
        bot, w = fresh(clock)
        hsi = bot.hsi
        bot.market.now = bj(28, 16, 9)
        for s in range(0, 100, 2):
            w.say(页=(str(level(s) + s // 2 % 3), f"24761.{s + 10 if s < 90 else 99}"), 恒指新浪="24761", 恒指腾讯="24760")
            if s in down:
                w.says["页"] = (None, 0)
            await hsi.refresh(w.now, True)
            for q in (hsi.quote, *hsi.families.values()):  # (as Bot.refresh_reference: the quote in use and each family's)
                if q is not None:
                    bot.note_hsi_close_print(q)
            w.on(2)
        close_ms, price, note, *_ = bot.store.get("anchor:HSI")
        assert close_ms == bj(28, 16, 10) and wanted <= D(price) <= wanted + 2 and note == "16:10 现货收市时", (what, bot.store.get("anchor:HSI"))
    # Shanghai's two sources apart as the session ends (15:00), each repeating its last record all evening: held on, but told as open a
    # minute longer at the most — the private message says it is over (live.stall_trader goes by longest), and so does /diag
    bot, w = fresh(clock)
    bot.market.now = bj(28, 14, 57)
    w.say(上证腾讯="3840", 上证新浪="3840.1", A50新浪="14200")
    await bot.cn.refresh(w.now, True)
    end, heard = bj(28, 15, 0), []
    diag = lambda: next((x for part in bot.diag_state(w.now) for x in part.splitlines() if "行情突然跳很多先核对" in x), "")
    for _ in range(0, 20 * 60, 5):
        w.on(5)
        w.say(上证腾讯=("3870", min(w.now, end)), 上证新浪=("3840.3", min(w.now, end)), A50新浪="14200")
        await bot.cn.refresh(w.now, True)
        if bot.jumps.longest(bot.config.quote_refresh)[0] >= 60:
            heard.append(w.now - end)
        assert ("正在核对" in diag()) == bool(bot.jumps.longest(bot.config.quote_refresh)[1]), (w.now - end, diag())
        assert ("没对上、现在没有新报价" in diag()) == bool(bot.jumps.why("上证") and not bot.jumps.longest(bot.config.quote_refresh)[1]), (w.now - end, diag())
    assert heard[0] <= -110_000 and 0 <= heard[-1] <= 65_000, (heard[0], heard[-1], bot.jumps.line())


def quote_(price, ms):
    return m.IndexQuote("x", D(price), None, None, None, None, ms, "甲", fetched_ms=ms)


async def said(clock) -> None:
    """/diag's line: nothing until there was one; then today's count, what is being asked about now, how the last one ended."""
    bot = make(**SIM)
    desk = Desk(bot, clock)
    line = lambda: [x for part in bot.diag_state(desk.now) for x in part.splitlines() if "行情突然跳很多先核对" in x]
    await desk.look()
    before = line()
    # (stocks read every two minutes, QUOTE_REFRESH_SECONDS: a minute and a half after its read a doubt is as much of today as it can be)
    slow, w = fresh(clock, QUOTE_REFRESH_SECONDS="120")
    w.say(宇树腾讯="75.50", 宇树新浪="75.51", 海力士Naver="650,000")
    await slow.stocks.refresh_live(w.now, True)
    w.on(120)
    w.say(宇树腾讯="78.50", 宇树新浪="75.52", 海力士Naver="650,000")
    await slow.stocks.refresh_live(w.now, True)
    w.on(90)
    assert any("正在核对：宇树" in x for part in slow.diag_state(w.now) for x in part.splitlines()), slow.jumps.line(120)
    m.http_get = desk.get
    await desk.look(恒指新浪="25482")
    during, = line()
    assert "正在核对：恒指现货 新浪 报 25,482、腾讯 同时报 24,739，对不上，先不下单" in during, during
    await desk.look()
    after, = line()
    assert "正在核对" not in after and "最近一次" in after and "新浪 又回到 24,740，没有采用那一笔" in after, after
    assert before == [] or "正在核对" not in before[0]


def main_() -> None:
    clock = Clock()
    real = m.time, m.http_get, m.SOURCE_HEALTH
    m.time = clock
    try:
        settings()
        asyncio.run(guard(clock))
        for part in (feed_hsi, feed_sse, feed_kospi, feed_stocks, no_newer_print, orders, windows, after_hours, closing, said):
            asyncio.run(part(clock))
    finally:
        m.time, m.http_get, m.SOURCE_HEALTH = real
    print("QUOTE_JUMP_OK")


main_()
