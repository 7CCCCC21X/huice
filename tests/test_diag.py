"""/diag and --diag: every source probed separately, failures say whether the request or the content broke."""
import asyncio, sys, time, json, datetime as dt
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
import retired  # the STRC stock card (over since 1.112.3): its Yahoo probe is still checked on the retired line
D = m.D


def bj(mo, d, h, mi): return int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)


NOW = bj(9, 26, 18, 30)
KL5 = json.dumps({"data": {"code": "CN00Y", "klines": ["2026-09-24 14:55,1,14170", "2026-09-24 15:00,14170,14180.0"]}}).encode()
TX_SSE = ('v_sh000001="1~上证指数~000001~3888.37~3936.52~3930~' + "~".join(["0"] * 24) + '~20260924161400~x";').encode("gbk")
DAILY = json.dumps({"data": {"sh000001": {"day": [["2026-09-23", "0", "3936.52"], ["2026-09-24", "0", "3888.37"]]}}}).encode()


async def fake_get(url, timeout=15, headers=None):
    if "fapi" in url: raise AssertionError("Binance goes through market.get")
    if "push2.eastmoney.com" in url and "104.CN00Y" in url:  # the A50 quote answers with an unexpected code
        return json.dumps({"data": {"f43": 14196.5, "f57": "XX00Y", "f58": "某合约", "f86": NOW // 1000 - 50000}}).encode()
    if "lmt=30" in url:
        return json.dumps({"data": {"code": "CN00Y", "klines": ["2026-09-26 05:15,14192,14196.5"]}}).encode()
    if "klt=1&" in url and "beg=" in url:
        return json.dumps({"data": {"code": "CN00Y", "klines": []}}).encode()  # 1-minute history gone
    if "klt=5&" in url: return KL5
    if "hf_CHA50CFD" in url: raise m.RemoteError("网络错误 (URLError: timed out)")
    if "qt.gtimg.cn/q=sh000001" in url: return TX_SSE
    if "hq.sinajs.cn/list=sh000001" in url: return b'<html><body>Forbidden by policy</body></html>'
    if "fqkline" in url and "sh000001" in url: return DAILY
    if "secid=1.000001" in url and "kline" in url: raise m.RemoteError("HTTP 403: 访问被拒绝")
    if "secid=1.000001" in url: await asyncio.sleep(60)  # hangs -> per-probe timeout
    raise m.RemoteError("offline")


class FM(m.Binance):
    def now_ms(self): return NOW
    async def get(self, path, **p):
        if path == "/fapi/v1/time": return {"serverTime": int(time.time() * 1000) + 1200}
        raise m.RemoteError("HTTP 451: 部署所在地或接口访问受限")
    async def prices(self):
        return {"UNITREEUSDT": {"symbol": "UNITREEUSDT", "price": "73.5", "time": NOW}}


class TG:
    def __init__(self): self.sent = []
    async def call(self, *a, **k): return True
    async def send(self, chat, thread, text, reply_markup=None, parse_mode=None): self.sent.append(text)


async def predict_probe(cfg):
    """1.155.15: /diag's probe of Predict reads a market that has a book — of the books the feed read or was pushed last, never
    one it holds absent (the owner's /diag, 12-09 00:27: "REST 订单簿：HTTP 404: Orderbook not found" on the first book ever
    stored, "🚨 整组全部失败：Predict" with every book being pushed) — and, with no book to read, the category of a market
    followed. The review of the release: books stamped together are asked the last stored first; a market that answers "no
    book" passes the probe on to the next, three at most, then to the category; every read goes ahead of the key's queue; a
    category's record with no market in it is Predict answering, an answer that is no record is not."""
    bot = m.Bot(cfg, m.Store(":memory:"), FM(cfg), TG())
    asked, gone = [], {"11", "33"}

    async def fetch(url, ahead=False):
        asked.append((url, ahead))
        assert "graphql" not in url, url
        if url.endswith("/orderbook") and url.rsplit("/", 2)[-2] in gone:
            raise m.RemoteError("HTTP 404: Orderbook not found")  # an ended market, one not matching yet
        if url.endswith("/markets/22/orderbook"):
            return {"data": {"bids": [["0.48", "120"]], "asks": [["0.52", "80"]]}}
        if url.endswith("/markets/44/orderbook"):
            raise m.RemoteError("HTTP 502: 接口请求失败")
        if url.endswith("/categories/later-slug"):
            raise m.RemoteError("HTTP 404: 接口请求失败")
        if url.endswith("/categories/live-slug"):
            return {"data": {"id": 9, "markets": [{"id": "22", "conditionId": "0x22", "title": "t", "question": "q"}]}}
        if url.endswith("/categories/down-slug"):
            raise m.RemoteError("HTTP 502: 接口请求失败")
        if url.endswith("/categories/bare-slug"):
            return {"success": True, "data": {"id": 9, "slug": "bare-slug", "markets": []}}
        if url.endswith("/categories/odd-slug"):
            return {"data": {"id": 9}}
        if url.endswith("/categories/junk-slug"):
            return {"success": False, "message": "boom"}
        raise AssertionError(url)

    bot.predict.fetch = fetch
    book = lambda key, mid, at: m.PredictBook(key, key + "-slug", mid, key, ((D("0.48"), D("120")),), ((D("0.52"), D("80")),), at, None)
    predict_of = lambda: [p for p in bot.diag_probes(NOW) if p[0] == "Predict"]

    async def probe():
        rows = predict_of()
        assert len(rows) == 1, rows
        return await m.run_probe(*rows[0])

    assert predict_of() == []  # nothing followed, no book: nothing to ask (the first seconds after a start)
    # the first book ever stored is an ended market's (still in the table); the last one read is live: that one is probed
    bot.predict.books = {"OLD": book("OLD", "11", NOW - 600_000), "LIVE": book("LIVE", "22", NOW - 2_000), "MID": book("MID", "33", NOW - 30_000)}
    bot.predict.slugs = {"OLD": "old-slug", "LIVE": "live-slug", "MID": "mid-slug"}
    got = await probe()
    assert got.ok and got.name == "REST 订单簿" and got.detail == "LIVE 市场 22：买1 48.0¢×120｜卖1 52.0¢×80", got
    assert asked == [(m.PREDICT_REST + "/markets/22/orderbook", True)], asked  # (ahead of the key's queue, 1.154.25)
    # the latest read is of a market the feed holds absent (404 answered: asked again PREDICT_ABSENT_SECONDS on): not that one
    bot.predict.books["MID"] = book("MID", "33", NOW - 1_000)
    bot.predict.absent_at["MID"] = time.monotonic()
    asked.clear()
    got = await probe()
    assert got.ok and "LIVE 市场 22" in got.detail and asked == [(m.PREDICT_REST + "/markets/22/orderbook", True)], (got, asked)
    bot.predict.absent_at.clear()
    order = lambda *mids: [(f"{m.PREDICT_REST}/markets/{mid}/orderbook", True) for mid in mids]
    # books stamped together (a heartbeat restarts every live book's age at once): the one stored last is asked — by max() it
    # was the first stored again, the ended market's
    bot.predict.books = {"OLD": book("OLD", "11", NOW), "LIVE": book("LIVE", "22", NOW)}
    asked.clear()
    got = await probe()
    assert got.ok and "LIVE 市场 22" in got.detail and asked == order("22"), (got, asked)
    # the freshest book's market answers "no book" (ended since the feed's last look, not held absent yet): an answer about
    # that market — the next one is asked, and Predict is not said to have failed
    bot.predict.books = {"LIVE": book("LIVE", "22", NOW - 5_000), "MID": book("MID", "33", NOW - 1_000)}
    asked.clear()
    got = await probe()
    assert got.ok and got.detail == "LIVE 市场 22：买1 48.0¢×120｜卖1 52.0¢×80" and asked == order("33", "22"), (got, asked)
    # ...any other failure is Predict's own: said at once, no other market asked
    bot.predict.books = {"LIVE": book("LIVE", "22", NOW - 5_000), "BAD": book("BAD", "44", NOW - 1_000)}
    asked.clear()
    got = await probe()
    assert not got.ok and got.detail == "请求失败：HTTP 502: 接口请求失败" and asked == order("44"), (got, asked)
    # none of the markets asked has a book — three at most (DIAG_PREDICT_BOOKS), the fourth is not asked: Predict answered each
    # time, and the category of a market followed is read behind them; the line says both
    gone |= {"66", "77"}
    bot.predict.books = {"A": book("A", "11", NOW - 4_000), "B": book("B", "33", NOW - 3_000), "C": book("C", "66", NOW - 2_000), "E": book("E", "77", NOW - 1_000)}
    bot.predict.slugs = {"LIVE": "live-slug"}
    asked.clear()
    row = predict_of()[0]
    got = await m.run_probe(*row)
    assert m.DIAG_PREDICT_BOOKS == 3 and asked == order("77", "66", "33") + [(m.PREDICT_REST + "/categories/live-slug", True)], asked
    assert got.ok and got.name == "REST 订单簿", got
    assert got.detail == "试的 3 个市场（E 77、C 66、B 33）Predict 都答没有盘口（HTTP 404，多半刚结束）；live-slug：1 个市场", got.detail
    assert (await m.run_probe(*row)).detail == got.detail  # (the same probe run again starts afresh: nothing is carried over)
    bot.predict.slugs = {"X": "down-slug"}  # ...and Predict not answering there is the failure it is
    got = await probe()
    assert not got.ok and got.detail == "请求失败：HTTP 502: 接口请求失败", got
    bot.predict.slugs = {"X": "junk-slug"}
    got = await probe()
    assert not got.ok and got.detail.startswith("内容异常：类别应答里没有类别记录"), got
    bot.predict.slugs = {}  # (no market followed to ask of: the three answers are all there is)
    got = await probe()
    assert not got.ok and got.detail == "请求失败：试的 3 个市场，Predict 都答没有盘口（HTTP 404）", got
    # no book to read at all: the category of a market followed — listed, not listed and listed with no market yet (answers:
    # Predict is up), refused, and an answer that is no category's record. Ahead of the key's queue as the book's read is
    # (queued as a feed's read, with the key at its pace it timed out unsent: the review of 1.155.15)
    bot.predict.books = {"MID": book("MID", "33", NOW - 1_000)}
    bot.predict.absent_at["MID"] = time.monotonic()  # (held absent)
    for slug, ok, said in (("live-slug", True, "live-slug：1 个市场"), ("later-slug", True, "later-slug：Predict 有应答（这个市场还没上线）"),
                           ("bare-slug", True, "bare-slug：Predict 有应答（类别里还没有市场）"), ("odd-slug", True, "odd-slug：Predict 有应答（类别里还没有市场）"),
                           ("down-slug", False, "请求失败：HTTP 502: 接口请求失败"), ("junk-slug", False, "内容异常：类别应答里没有类别记录｜返回：")):
        bot.predict.slugs = {"X": slug}
        asked.clear()
        got = await probe()
        assert got.name == "REST 类别" and got.ok is ok and got.detail.startswith(said), (slug, got)
        assert asked == [(m.PREDICT_REST + "/categories/" + slug, True)], asked
    bot.predict.books = {}
    bot.predict.slugs = {"X": "live-slug"}
    assert (await probe()).detail == "live-slug：1 个市场"
    # PREDICT=off: Predict is not probed at all
    off = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "SYMBOLS": "UNITREEUSDT", "PREDICT": "off"}),
                m.Store(":memory:"), FM(cfg), TG())
    off.predict.books, off.predict.slugs = {"LIVE": book("LIVE", "22", NOW)}, {"LIVE": "live-slug"}
    assert not [p for p in off.diag_probes(NOW) if p[0] == "Predict"]
    print("PREDICT_PROBE_OK")


async def run():
    m.http_get = fake_get
    async def no_json(*a, **k): raise m.RemoteError("网络错误 (URLError: [Errno -2] Name or service not known)")
    m.http_json = no_json
    m.DIAG_TIMEOUT = 0.5
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "SYMBOLS": "UNITREEUSDT",
                             "EXCHANGE_TICKERS": "UNITREEUSDT=sh:688836", "HSI_FUTURES": "off", "KOSPI_INDEX": "off",
                             "HL_TICKERS": "UNITREEUSDT=xyz:UNITREE", "HL_INDEX": "off"})
    tg = TG(); bot = m.Bot(cfg, m.Store(":memory:"), FM(cfg), tg)
    bot.cn.close = m.DailyClose(dt.date(2026, 9, 24), D("3888.37"), D("3936.52"), "腾讯日K", NOW)
    results = await bot.diagnose()
    by = {(r.group, r.name.split(" ")[0]): r for r in results}
    groups = {r.group for r in results}
    # (1.112.3: no 美股触及 group; 1.146.0: NVIDIA 先触 160/210 read Yahoo (美股先触·NVDA) — taken off in 1.154.10. 1.155.15: no
    # Predict group here — the GraphQL probe is gone with the lookups, and with no market followed yet there is nothing to read)
    assert groups == {"币安", "币安推送", "交易所收盘·UNITREE", "上证实时", "上证日K", "A50实时", "A50锚点", "Hyperliquid", "汇率"}, groups
    # the stream probes (1.89.2): the futures server in use, spot's main host, spot's data host; offline no connection is made
    streams = [r for r in results if r.group == "币安推送"]
    assert [r.name for r in streams] == ["合约 fstream.binance.com/market", "现货主站 stream.binance.com", "现货数据站 data-stream.binance.vision"], [r.name for r in streams]
    assert all(not r.ok and r.detail.startswith("请求失败：") for r in streams), streams
    assert not [r for r in results if "GraphQL" in r.name]  # 1.155.15: the retired endpoint is not probed (nor asked: test_predict)
    await predict_probe(cfg)
    assert not [r for r in results if r.group.startswith("美股触及")], groups  # STRC 触及 $100 is over (1.112.3): nothing to probe

    assert by[("币安", "服务器时间")].ok and "+1.2 秒" in by[("币安", "服务器时间")].detail
    assert by[("币安", "合约最新价")].detail == "UNITREE 73.5"
    # A50 quote rejected: the exact fields are shown so the cause is obvious
    a50 = by[("A50实时", "东方财富")]
    assert not a50.ok and "不是 A50 合约" in a50.detail and "f57=XX00Y" in a50.detail and "f58=某合约" in a50.detail, a50
    kl = by[("A50实时", "东方财富K线")]
    assert kl.ok and kl.detail.startswith("14,196.5｜09-26 05:15（休市）"), kl
    assert by[("A50实时", "新浪CFD")].detail == "请求失败：网络错误 (URLError: timed out)"
    one, five = by[("A50锚点", "东方财富1分钟K")], by[("A50锚点", "东方财富5分钟K")]
    assert not one.ok and "没有 2026-09-24 15:00 这一根（返回 0 根：无数据）" in one.detail, one
    assert five.ok and five.detail == "09-24 15:00 收 14,180（返回 2 根：09-24 14:55～09-24 15:00）", five
    assert by[("上证实时", "腾讯")].ok and "3,888.37（昨收 3,936.52）｜09-24 16:14｜⚠️ 非今日数据" in by[("上证实时", "腾讯")].detail
    sina = by[("上证实时", "新浪")]
    assert not sina.ok and "内容异常" in sina.detail and "返回：Forbidden by policy" in sina.detail, sina  # the body is shown
    assert by[("上证实时", "东方财富")].detail == "请求超时（>0.5 秒）"
    assert by[("上证日K", "腾讯日K")].detail == "最新完结 09-24 收盘 3,888.37（共 2 根）"
    assert "HTTP 403" in by[("上证日K", "东方财富日K")].detail
    assert "Name or service not known" in by[("Hyperliquid", "dex")].detail and "Name or service" in by[("汇率", "Frankfurter")].detail

    # report: groups that lost every source are called out first
    text = m.Bot.diag_text(results, bot.diag_state(NOW), "T")
    assert "🚨 整组全部失败（该数据当前拿不到）：币安推送、交易所收盘·UNITREE、Hyperliquid、汇率" in text, text  # (offline here: Yahoo too)
    partial = [l for l in text.splitlines() if l.startswith("⚠️ 其余失败的源")][0]
    assert partial == ("⚠️ 其余失败的源（同组有别的源顶上）：上证实时·新浪、上证实时·东方财富、上证日K·东方财富日K、"
                       "上证日K·新浪日K、上证日K·Yahoo日K、"
                       "A50实时·东方财富、A50实时·新浪CFD、A50锚点·东方财富1分钟K 09-24 15:00、A50锚点·新浪5分钟K 09-24 15:00"), partial
    assert "【A50实时】\n❌ 东方财富（" in text and "🔄 后台刷新：未启动" in text and "📌 当前使用中的数据" in text

    # SOURCES_OFF (1.65.0): a source switched off is neither probed nor asked; the A50 anchor goes straight to Sina
    off_cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "SYMBOLS": "UNITREEUSDT", "EXCHANGE_TICKERS": "UNITREEUSDT=sh:688836",
                                 "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "HL_TICKERS": "UNITREEUSDT=xyz:UNITREE", "HL_INDEX": "off", "SOURCES_OFF": "eastmoney"})
    off_bot = m.Bot(off_cfg, m.Store(":memory:"), FM(off_cfg), TG())
    assert off_cfg.sources_off == {"eastmoney"} and m.SOURCE_HEALTH.off == {"eastmoney"} and m.SOURCE_HEALTH.disabled("https://push2his.eastmoney.com/x")
    assert not m.SOURCE_HEALTH.disabled("https://qt.gtimg.cn/q=sh000001")
    names = [p[1] for p in off_bot.diag_probes(NOW)]
    assert names and not any("东方财富" in n for n in names) and any("腾讯" in n for n in names), names
    ordered = m.SOURCE_HEALTH.order(m.CnIndex.A50_SOURCES)
    assert [n for n, *_ in ordered] == ["新浪CFD"] and [n for n, *_ in m.SOURCE_HEALTH.enabled(m.IndexFutures.FUTURES_SOURCES)] == ["etnet", "新浪CFD"]
    try:
        m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SOURCES_OFF": "eastmoney,foo"}); raise AssertionError("unknown token")
    except ValueError as error:
        assert "不认识：foo" in str(error)
    off_bot.apply_config(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}))
    assert m.SOURCE_HEALTH.off == frozenset() and [n for n, *_ in m.SOURCE_HEALTH.order(m.CnIndex.A50_SOURCES)][-1] == "新浪CFD"  # (Eastmoney back: last only while cooling)
    m.SOURCE_HEALTH.hosts.clear()

    # every source down -> points at the deployment's network, not at the feeds
    down = [m.ProbeResult("币安", "x", False, 1, "请求失败：网络错误 (URLError: Tunnel connection failed: 403 Forbidden)"),
            m.ProbeResult("汇率", "y", False, 1, "请求失败：网络错误 (URLError: Tunnel connection failed: 403 Forbidden)")]
    t2 = m.Bot.diag_text(down, [], "T")
    assert "🚨 所有数据源都失败：多半是部署环境本身连不上外网" in t2 and "Tunnel connection failed: 403 Forbidden" in t2 and "整组全部失败" not in t2

    # background refresh health shows up in the state part
    bot.reference_state = {"上证/A50": {"ok_at": time.time() - 12, "error": "", "error_at": 0, "ms": 1500, "runs": 40},
                           "交易所收盘": {"ok_at": 0, "error": "TimeoutError", "error_at": time.time(), "ms": 300000, "runs": 2}}
    st = "\n".join(bot.diag_state(NOW))
    assert "✅ 上证/A50：12 秒前成功｜上次用时 1.5s｜共 40 轮" in st and "❌ 交易所收盘：从未成功｜上次用时 300.0s｜共 2 轮｜最近错误：TimeoutError" in st, st
    assert "⏳ 汇率：尚未运行" in st and "上证收盘：09-24 3,888.37（腾讯日K）" in st, st
    # the book round's size and slowest key, the decision's size (1.67.0)
    bot.reference_state["Predict 盘口"] = {"ok_at": time.time() - 3, "error": "", "error_at": 0, "ms": 1800, "runs": 90}
    bot.reference_state["模拟交易"] = {"ok_at": time.time() - 2, "error": "", "error_at": 0, "ms": 900, "runs": 50}
    bot.predict.round_info = {"keys": 14, "rows": 5, "ms": 1800, "slowest": ("NIULAI", 1234)}
    bot.sim_step_ms, bot.sim_step_info = {"盘口": 100, "判断": 40, "结算": 5, "保存": 1}, {"markets": 172, "records": 3000}
    st = "\n".join(bot.diag_state(NOW))
    assert "✅ Predict 盘口：3 秒前成功｜上次用时 1.8s｜共 90 轮｜上轮 14 个市场（阶梯 5 档），最慢 NIULAI 1.2s" in st, st
    assert "✅ 模拟交易：2 秒前成功｜上次用时 0.9s｜共 50 轮（决策内：盘口 0.1s、判断 0.0s、结算 0.0s、保存 0.0s；172 个市场、3000 条记录" in st, st
    # 1.154.41: ...and how often a view of the records had to copy them (the views read the kept records in place: main.LazyTradeMap)
    assert __import__("re").search(r"3000 条记录；记录表取用 [\d,]+ 次、其中 [\d,]+ 次要整表复制）", st), st
    bot.predict.round_info = {"keys": 3, "rows": 0, "ms": 500, "slowest": None}
    # 1.86.0: the stream's state follows the round's. 1.154.29: ...and, after it, how many 15- / 5-minute cards nobody trades the
    # feed follows or (1.154.30, the default) leaves alone (Bot.follow_note; test_follow.py) — the line ends there
    line = next(row for row in bot.diag_state(NOW) if "Predict 盘口：" in row)
    assert "｜上轮 3 个市场｜推送：尚未连接" in line, line
    assert line.endswith("｜推送：尚未连接" + ("｜" + bot.follow_note(NOW) if bot.follow_note(NOW) else "")), line
    assert "张没跟（PREDICT_FOLLOW_UNTRADED=off：不订阅、不读起点价，概率页不显示）" in line or not bot.window_idle(NOW), line
    # 1.154.7: the sync's list — the pages as requested and the rows Predict really put on a full one, beside LIVE_ORDERS_PAGE's ask
    sync = {"pages": 1, "bounded": True, "list_s": 0.3, "markets": 0, "filter": False, "reads": 6, "later": 0, "work_s": 0.5, "records": 16}
    bot.live_sync_detail = {**sync, "page_rows": 50, "page_asked": 100}
    st = "\n".join(bot.diag_state(NOW))
    assert "挂单列表 1 页 0.3s，只读到自己的单，每页 50 张（LIVE_ORDERS_PAGE=100 没生效：Predict 每页最多给 50 张）（Predict 按市场过滤" in st, st
    bot.live_sync_detail = {**sync, "page_rows": 100, "page_asked": 100}
    assert "挂单列表 1 页 0.3s，只读到自己的单，每页 100 张（Predict 按市场过滤" in "\n".join(bot.diag_state(NOW))
    bot.live_sync_detail = {**sync, "page_rows": 0, "page_asked": 100}
    assert "挂单列表 1 页 0.3s，只读到自己的单（Predict 按市场过滤" in "\n".join(bot.diag_state(NOW)), "no full page seen: nothing said"
    # 1.154.9: the minute's positions check, inside the step's sync too — how long it held it, and how many pages it read
    bot.live_late_last = {"s": 20.1, "pages": 12}
    assert "核对 16 条记录 0.5s；每分钟一次的持仓核对上次 20.1s（12 页））" in "\n".join(bot.diag_state(NOW)), "\n".join(bot.diag_state(NOW))
    bot.live_sync_detail = bot.live_late_last = None

    # 1.155.55: how much memory the process holds, where the system says (memory_line: test_preopen_handover)
    st = bot.diag_state(NOW)
    held = [row for row in st if row.startswith("🧠")]
    assert len(held) == 1 and __import__("re").fullmatch(r"🧠 内存：占用 [\d,]+ MB（本次启动后最高 [\d,]+ MB）", held[0]), held
    saved, m.memory_line = m.memory_line, lambda: ""
    assert [row for row in st if row != held[0]] and not any(row.startswith("🧠") for row in bot.diag_state(NOW)), "not said there: no line"
    m.memory_line = saved

    # /diag from Telegram (admin only): a "working on it" note, then the report
    await bot.process_message({"text": "/diag", "chat": {"id": 1}, "from": {"id": 42}, "date": time.time()})
    assert tg.sent[0].startswith("🩺 正在逐个检测数据源") and tg.sent[-1].startswith(f"🩺 数据源检测 v{m.VERSION}"), tg.sent
    assert "【A50锚点】" in tg.sent[-1]
    n = len(tg.sent)
    await bot.process_message({"text": "/diag", "chat": {"id": 1}, "from": {"id": 7}, "date": time.time()})
    assert len(tg.sent) == n, "non-admins must not trigger probes"

    # the raw network reason survives into RemoteError (was just "URLError" before)
    import urllib.error, urllib.request
    saved, proxied = urllib.request.urlopen, m._proxied
    def refuse(*a, **k): raise urllib.error.URLError("Tunnel connection failed: 403 Forbidden")
    urllib.request.urlopen = refuse
    m._proxied = lambda host: True  # a proxy's refusal: the urllib path, whatever this machine's proxy settings (1.62.0 keeps connections alive otherwise)
    try: m._http_get("https://example.invalid/"); assert False
    except m.RemoteError as e: assert str(e) == "网络错误 (URLError: Tunnel connection failed: 403 Forbidden)", e
    urllib.request.urlopen, m._proxied = saved, proxied
    # GBK answers (Sina/Tencent) are shown readably, not as mojibake
    assert "富时中国A50期货" in m.raw_snippet('var hq_str_hf_CHA50CFD="1,,2026-09-26,富时中国A50期货";'.encode("gbk"))
    assert m.raw_snippet("上证指数".encode("utf-8")) == "上证指数"
    # a US stock card's feed is probed in its own group (none listed since 1.112.3; the retired STRC line stands in):
    # offline it fails like any other request
    m.STOCK_HIT_MARKETS = retired.STOCK_HIT_MARKETS
    stock = m.Bot(cfg, m.Store(":memory:"), FM(cfg), TG())
    probes = {(r.group, r.name): r for r in await stock.diagnose()}
    strc = probes[("美股触及·STRC", "Yahoo 1 分钟 K")]
    assert not strc.ok and strc.detail.startswith("请求失败："), strc
    print("DIAG_OK")


asyncio.run(run())
