"""1.155.9: the two index cards' second source while their markets trade.

KOSPI: Naver was the only price the card had in session (the deployment switches Eastmoney off) — Sina's znb_KOSPI is
now asked behind it: its own parser (a record that must agree with itself), in the regular session only (not in the
opening two minutes, never from 15:30 on: a Sina figure does not pass for the close), /speed and SOURCES_OFF as any
other source.
HSI cash index: Tencent asked by its realtime code (r_hkHSI) — plain hkHSI is 15 minutes delayed and was refused every
round, so with Sina down there was no timed feed at all.

Run: python tests/test_backup_feeds.py
"""
import asyncio
import datetime as dt
import json
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m

D = m.D
KST = dt.timezone(dt.timedelta(hours=9))


def kr(mo, d, h, mi, s=0): return int(dt.datetime(2026, mo, d, h, mi, s, tzinfo=KST).timestamp() * 1000)
def bj(mo, d, h, mi, s=0): return int(dt.datetime(2026, mo, d, h, mi, s, tzinfo=m.BEIJING).timestamp() * 1000)


# what hq.sinajs.cn answered on 12-04 (the two fields after the % never moved all morning)
REAL = ('var hq_str_znb_KOSPI="首尔综合指数,5350.6700,-167.60,-3.04,2:27 AM,1759127220,2026-12-04,12:08:30,5619.5100,5518.2700,'
        '5682.5500,5350.6700,0";\n').encode("gbk")


def znb(last, prev, at_ms, change=None):
    """A znb_KOSPI record: ``last`` against ``prev`` printed at ``at_ms`` (the feed's own date and time are Beijing's)."""
    when = dt.datetime.fromtimestamp(at_ms / 1000, m.BEIJING)
    change = D(last) - D(prev) if change is None else D(change)
    return (f'var hq_str_znb_KOSPI="首尔综合指数,{D(last):.4f},{change:.2f},{change / D(prev) * 100:.2f},2:27 AM,1759127220,'
            f'{when:%Y-%m-%d},{when:%H:%M:%S},{D(prev) + 10:.4f},{D(prev):.4f},{D(last) + 20:.4f},{D(last) - 20:.4f},0";\n').encode("gbk")


def naver(close, change, at_ms, status="OPEN"):
    when = dt.datetime.fromtimestamp(at_ms / 1000, KST)
    return json.dumps({"datas": [{"closePrice": close, "compareToPreviousClosePrice": change, "compareToPreviousPrice": {"code": "5"},
                                  "fluctuationsRatio": "-3.0", "marketStatus": status, "localTradedAt": when.isoformat()}]}).encode()


# --- the parser -----------------------------------------------------------------------------------------------------------------
q = m.parse_sina_kospi(REAL, 77)
assert (q.last, q.prev_close, q.open, q.high, q.low) == (D("5350.67"), D("5518.27"), D("5619.51"), D("5682.55"), D("5350.67")), q
assert q.quoted_ms == bj(12, 4, 12, 8, 30) == kr(12, 4, 13, 8, 30), "the record's time is Beijing's: 12:08:30 is 13:08:30 in Seoul"
assert (q.source, q.status, q.fetched_ms, q.name) == ("新浪", "", 77, "首尔综合指数") and q.change == D("-167.60"), q
assert m.KospiIndex.parse("新浪", REAL, 77) == q, "the feed's own parse sends Sina's answer to it"
built = m.parse_sina_kospi(znb("5400.12", "5518.27", kr(12, 4, 10, 0, 20)), 0)
assert built.last == D("5400.12") and built.prev_close == D("5518.27") and built.quoted_ms == kr(12, 4, 10, 0, 20), built
for bad, why in ((b'var hq_str_znb_KOSPI="";\n', "为空"),                                     # a code Sina does not know: an empty record
                 (b"<html>403</html>", "为空"),
                 ('var hq_str_znb_KOSPI="首尔综合指数,5350.67,-167.60";'.encode("gbk"), "为空"),  # cut short
                 ('var hq_str_znb_KOSPI="首尔综合指数,,-167.60,-3.04,x,1,2026-12-04,12:08:30,5619.51,5518.27,5682.55,5350.67,0";'.encode("gbk"), "为空"),
                 ('var hq_str_znb_KOSPI="首尔综合指数,abc,-167.60,-3.04,x,1,2026-12-04,12:08:30,5619.51,5518.27,5682.55,5350.67,0";'.encode("gbk"), "数字"),
                 # a field put in before the previous close: [9] is now the open — last − [9] is not the change the record prints
                 ('var hq_str_znb_KOSPI="首尔综合指数,5350.67,-167.60,-3.04,x,1,2026-12-04,12:08:30,0,5619.51,5518.27,5682.55,5350.67,0";'.encode("gbk"), "对不上"),
                 (znb("5350.67", "5518.27", kr(12, 4, 13, 0), change="-16.76"), "对不上"),      # the change of another figure
                 ('var hq_str_znb_KOSPI="首尔综合指数,5350.67,n/a,-3.04,x,1,2026-12-04,12:08:30,5619.51,5518.27,5682.55,5350.67,0";'.encode("gbk"), "对不上"),
                 ('var hq_str_znb_KOSPI="首尔综合指数,5350.67,-167.60,-3.04,x,1,2026-12-04,12:08:30,5619.51,,5682.55,5350.67,0";'.encode("gbk"), "对不上")):
    try:
        m.parse_sina_kospi(bad, 0)
        raise AssertionError(f"accepted: {bad!r}")
    except ValueError as error:
        assert why in str(error), (bad, error)
# a record without its time is "unknown", never "now": in session it prices nothing
undated = m.parse_sina_kospi('var hq_str_znb_KOSPI="首尔综合指数,5350.67,-167.60,-3.04,x,1,,,5619.51,5518.27,5682.55,5350.67,0";'.encode("gbk"), 5)
assert undated.quoted_ms == 0 and m.KospiIndex(True).problem(undated, kr(12, 4, 13, 0)) == "报价时间未知"

# --- when Sina is asked: the regular session, past its first two minutes, to the close ------------------------------------------
k = m.KospiIndex(True, frozenset({dt.date(2026, 12, 25)}))
names = lambda now: [name for name, _, _ in k.sources(now)]
assert [name for name, _, _ in m.KospiIndex.SOURCES] == ["Naver", "新浪", "东方财富"], "Sina behind Naver, before Eastmoney"
assert m.KospiIndex.SOURCES[1][1] == "https://hq.sinajs.cn/list=znb_KOSPI" and m.KospiIndex.SESSION_ONLY == "新浪"
for now, sina in ((kr(12, 4, 8, 30), False), (kr(12, 4, 9, 0), False), (kr(12, 4, 9, 1, 59), False),   # before the open; its first two minutes
                  (kr(12, 4, 9, 2), True), (kr(12, 4, 12, 0), True), (kr(12, 4, 15, 20), True),         # trading; the closing auction
                  (kr(12, 4, 15, 29, 59), True), (kr(12, 4, 15, 30), False), (kr(12, 4, 15, 32), False),  # 15:30: the close is being fixed
                  (kr(12, 4, 16, 0), False), (kr(12, 4, 23, 0), False),
                  (kr(12, 5, 11, 0), False), (kr(12, 25, 11, 0), False)):                                # a Saturday; a holiday
    assert names(now) == (["Naver", "新浪", "东方财富"] if sina else ["Naver", "东方财富"]), (dt.datetime.fromtimestamp(now / 1000, KST), names(now))
# a late day (the CSAT morning: the session an hour later) moves the window with it
calendar = (m.CALENDAR.hk_half, m.CALENDAR.kr_late, m.CALENDAR.sg_holidays, m.CALENDAR.sg_half)
m.CALENDAR.configure(calendar[0], frozenset({dt.date(2026, 12, 4)}), calendar[2], calendar[3])
try:
    assert "新浪" not in names(kr(12, 4, 9, 30)) and "新浪" not in names(kr(12, 4, 10, 1)) and "新浪" in names(kr(12, 4, 10, 2))
    assert "新浪" in names(kr(12, 4, 16, 29)) and "新浪" not in names(kr(12, 4, 16, 30))
finally:
    m.CALENDAR.configure(*calendar)
assert "新浪" in names(kr(12, 4, 15, 29)) and "新浪" not in names(kr(12, 4, 16, 29))


class FM:
    def __init__(self, now): self.now, self.config = now, None
    def now_ms(self): return self.now


def make_bot(now):
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "SKHYNIXUSDT", "PROB_VOL": "KOSPI=2,HSI=1"})
    return m.Bot(cfg, m.Store(":memory:"), FM(now), None)


async def run():
    calls, answers = [], {}

    async def fake_get(url, timeout=15, headers=None):
        calls.append(url)
        for key, body in answers.items():
            if key in url:
                if isinstance(body, Exception):
                    raise body
                return body
        raise m.RemoteError("offline")

    async def no_json(*a, **k):
        raise m.RemoteError("offline")
    m.http_get, m.http_json = fake_get, no_json
    asked = lambda part: [u for u in calls if part in u]
    NOW = kr(12, 4, 13, 8, 40)  # Friday 13:08:40 in Seoul: continuous trading

    def fresh():
        m.SOURCE_HEALTH.hosts.clear()
        calls.clear()
        return m.KospiIndex(True)

    # Naver answers: Sina is not asked at all
    k = fresh()
    answers.update({"index/KOSPI": naver("5,351.20", "167.07", NOW - 1000), "index/KPI200": naver("790.00", "20.00", NOW - 1000),
                    "znb_KOSPI": znb("5350.67", "5518.27", NOW - 10_000)})
    await k.refresh(NOW)
    assert k.quote.source == "Naver" and k.quote.last == D("5351.20") and not k.error and not asked("znb_KOSPI"), (k.quote, k.error, calls)

    # Naver down (the outage that used to stop the card): Sina's figure is the card's price, with no error
    k = fresh()
    answers["index/KOSPI"] = m.RemoteError("HTTP 503")
    await k.refresh(NOW)
    assert k.quote.source == "新浪" and k.quote.last == D("5350.67") and k.quote.prev_close == D("5518.27") and not k.error, (k.quote, k.error)
    assert k.quote.quoted_ms == NOW - 10_000 and k.quote.fetched_ms == NOW and not k.problem(k.quote, NOW)
    index_calls = [u.split("/")[2] for u in calls if any(part in u for part in ("index/KOSPI", "znb_KOSPI", "100.KS11"))]
    assert index_calls == ["polling.finance.naver.com", "hq.sinajs.cn"], calls  # Naver first, Eastmoney not needed
    assert "13:08 新浪" not in k.line(NOW, "cn") and "12:08 新浪" in k.line(NOW, "cn") and "交易中" in k.line(NOW, "cn"), k.line(NOW, "cn")
    # ...and the card is priced from it: the cash index itself, against the previous close the record carries
    bot = make_bot(NOW)
    bot.kospi = k
    o = bot.kospi_odds(NOW)
    assert isinstance(o, m.CloseOdds) and o.direct and o.effective == D("5350.67") and o.ref == D("5518.27") and o.fair_up < 0.02, o

    # Naver answers but its print is old (a frozen answer): passed over, Sina's current one taken
    k = fresh()
    answers["index/KOSPI"] = naver("5,400.00", "118.27", NOW - 5 * 60_000)
    await k.refresh(NOW)
    assert k.quote.source == "新浪" and not k.error, (k.quote, k.error)

    # Sina's own print old (more than three minutes in continuous trading): refused like any stale answer — nothing current, the
    # newest quote kept for display with the reasons
    k = fresh()
    answers["znb_KOSPI"] = znb("5350.67", "5518.27", NOW - 4 * 60_000)
    await k.refresh(NOW)
    assert "Naver: 报价停在 12-04 12:03" in k.error and "新浪: 报价停在 12-04 12:04，已超 3 分钟未更新" in k.error, k.error
    assert k.quote.source == "新浪" and k.problem(k.quote, NOW), "kept for the status line only"
    bot = make_bot(NOW)
    bot.kospi = k
    assert bot.kospi_odds(NOW) == "KOSPI 实时报价停在 12-04 12:04，已超 3 分钟未更新，暂不输出新概率", bot.kospi_odds(NOW)

    # a record that does not agree with itself is no quote; both down: the error names both
    k = fresh()
    answers.update({"index/KOSPI": m.RemoteError("HTTP 503"), "znb_KOSPI": znb("5350.67", "5518.27", NOW - 10_000, change="-16.76")})
    await k.refresh(NOW)
    assert k.quote is None and "Naver: HTTP 503" in k.error and "新浪: 新浪 KOSPI 格式异常" in k.error, (k.quote, k.error)

    # SOURCES_OFF=sina: never asked, in session or not
    k = fresh()
    answers["znb_KOSPI"] = znb("5350.67", "5518.27", NOW - 10_000)
    m.SOURCE_HEALTH.off = frozenset({"sina"})
    try:
        await k.refresh(NOW)
        assert k.quote is None and not asked("znb_KOSPI") and "新浪" not in k.error, (k.quote, k.error)
    finally:
        m.SOURCE_HEALTH.off = frozenset()

    # the opening two minutes: Naver down, Sina not asked — whatever its record shows then is not taken for a print
    k = fresh()
    await k.refresh(kr(12, 4, 9, 1, 30))
    assert k.quote is None and not asked("znb_KOSPI") and "Naver: HTTP 503" in k.error, (k.quote, k.error)

    # the closing auction: Sina still asked (the index stands still there: ten minutes allowed, as for Naver)
    k = fresh()
    answers["znb_KOSPI"] = znb("5361.00", "5518.27", kr(12, 4, 15, 20, 10))
    await k.refresh(kr(12, 4, 15, 29, 50))
    assert k.quote.source == "新浪" and not k.error and k.quote.quoted_ms == kr(12, 4, 15, 20, 10), (k.quote, k.error)
    # from 15:30 on Sina is asked no more: with Naver still down nothing current is found, and what stays in hand is the
    # figure read before the close — printed before 15:30, so never the close itself: the card waits for the dated bar
    calls.clear()
    answers["znb_KOSPI"] = znb("5377.77", "5518.27", kr(12, 4, 15, 30, 40))  # whatever Sina shows after the match: not read
    for now in (kr(12, 4, 15, 30, 5), kr(12, 4, 15, 34), kr(12, 4, 16, 10)):
        await k.refresh(now, force=True)
        assert not asked("znb_KOSPI") and k.quote.source == "新浪" and k.quote.last == D("5361.00") and "Naver: HTTP 503" in k.error, (k.quote, k.error)
    bot = make_bot(kr(12, 4, 15, 34))
    bot.kospi = k
    assert bot.kospi_odds(kr(12, 4, 15, 34)) == "KOSPI 收盘价待确认（实时报价停在 12-04 14:20，12-04 日 K 未出）；暂不输出概率", bot.kospi_odds(kr(12, 4, 15, 34))
    # ...and once Naver is back its CLOSE record takes over, as before
    answers["index/KOSPI"] = naver("5,368.40", "149.87", kr(12, 4, 15, 30, 31), "CLOSE")
    await k.refresh(kr(12, 4, 15, 35), force=True)
    assert k.quote.source == "Naver" and k.quote.last == D("5368.40") and k.quote.status == "已收盘" and not k.error, (k.quote, k.error)

    # /diag probes every source it lists, Sina's KOSPI among them (the list is the class's: whatever the hour)
    assert ("新浪", "https://hq.sinajs.cn/list=znb_KOSPI") in [(name, url) for name, url, _ in m.KospiIndex.SOURCES]

    # --- the HSI cash index: Tencent by its realtime code ---------------------------------------------------------------------------
    sources = {name: url for name, url, _ in m.IndexFutures.SPOT_SOURCES}
    assert sources["腾讯"] == "https://qt.gtimg.cn/q=r_hkHSI" and sources["新浪"] == "https://hq.sinajs.cn/list=rt_hkHSI", sources
    assert [name for name, _, _ in m.IndexFutures.SPOT_SOURCES] == ["东方财富", "新浪", "腾讯"], "Sina still first of the two"
    # the realtime code's record, as Tencent answered it on 12-04 at 11:34:37 — the same layout as the delayed one's, which
    # stood at 11:19:32 in the same answer
    real = ('v_r_hkHSI="100~恒生指数~HSI~22401.940~22536.620~22461.090~10449579.5480~0~0~22401.940~0~0~0~0~0~0~0~0~0~22401.940~0~0~0~0~0~0'
            '~0~0~0~0.0~2026/12/04 11:34:36~-134.680~-0.60~22590.360~22364.650~22401.940~10449579.5480~10449579.548~0~0~~0~0~1.00";\n').encode("gbk")
    spot = m.IndexFutures.parse_spot_quote("腾讯", real, 9)
    assert (spot.last, spot.prev_close, spot.quoted_ms, spot.source) == (D("22401.940"), D("22536.620"), bj(12, 4, 11, 34, 36), "腾讯"), spot

    PAGE = """<div><h3>恒生指數期貨(12/2026)</h3><span>日市</span><div>&#9660;22,410 -120 (-0.53%) 高水8</div>
    <div>最高: 22,600 最低: 22,360 前收市: 22,530 開市: 22,470</div></div>
    <div>恒生指數現貨 &#9660;22,398.00 -138.62 (-0.62%) 最高: 22,590 最低: 22,364 前收市: 22,536.62 開市: 22,461</div>"""
    hk_now = bj(12, 4, 11, 34, 37)

    def tencent(price, at_ms):
        when = dt.datetime.fromtimestamp(at_ms / 1000, m.BEIJING)
        return (f'v_r_hkHSI="100~恒生指数~HSI~{price}~22536.620~22461.090~' + "~".join(["0"] * 24) + f'~{when:%Y/%m/%d %H:%M:%S}~x";').encode("gbk")

    m.SOURCE_HEALTH.hosts.clear()
    calls.clear()
    answers.clear()
    answers.update({"etnet": PAGE.encode(), "rt_hkHSI": m.RemoteError("HTTP 503"), "q=r_hkHSI": tencent("22401.940", hk_now)})
    feed = m.IndexFutures(True, frozenset())
    assert isinstance(await feed.refresh(hk_now, force=True), m.Refreshed) and feed.quote.source == "etnet" and feed.quote.spot == D("22398.00")
    # the cash index's own round, a second later: Sina is down — Tencent's realtime figure is the card's price (the delayed
    # code's, 15 minutes old, was refused here every time: the page's own index, seconds older, was all that was left)
    calls.clear()
    feed.refreshed = m.time.monotonic()  # the page itself is not due
    outcome = await feed.refresh(hk_now + 1000)
    assert outcome.status == "ok" and feed.quote.spot == D("22401.940") and feed.quote.spot_source == "腾讯", (outcome, feed.quote)
    assert feed.quote.spot_time == hk_now and not feed.spot_problem(feed.quote, hk_now + 1000), feed.quote  # a second behind the clock
    assert [u for u in calls if "gtimg" in u] == ["https://qt.gtimg.cn/q=r_hkHSI"] and not [u for u in calls if u.endswith("q=hkHSI")], calls
    # had Tencent answered with the delayed feed's time, it would still be refused — the check that made the old code useless
    answers["q=r_hkHSI"] = tencent("22389.660", hk_now - 15 * 60_000)
    feed.spot_refreshed = -1e9
    feed.quote = m.dataclasses.replace(feed.quote, spot=D("22398.00"), spot_source="etnet", spot_ms=hk_now - 5 * 60_000)
    outcome = await feed.refresh(hk_now + 2000)
    assert feed.quote.spot_source == "etnet" and outcome.status == "partial" and "腾讯: 恒指现货停在 12-04 11:19，已超 3 分钟未更新" in outcome.error, outcome
    print("BACKUP_FEEDS_OK")


asyncio.run(run())
