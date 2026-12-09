import asyncio, os, sys, time, json, datetime as dt
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
import offline  # noqa: F401  (blocks real HTTP)
import main as m
m.CapMarket.GECKO_GAP = 0  # no real GeckoTerminal here
D = m.D

# config + slugs
c = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"})
assert c.predict and c.predict_poll == 10 and c.predict_api_key == "" and c.predict_ref == "B00EA" and c.sim_seconds == 5
assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SIM_SECONDS": "60", "PREDICT_POLL_SECONDS": "3"}).sim_seconds == 60
assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SIM_SECONDS": "60", "PREDICT_POLL_SECONDS": "3"}).predict_poll == 3
for bad in ({"SIM_SECONDS": "2"}, {"SIM_SECONDS": "61"}, {"PREDICT_POLL_SECONDS": "0"}):
    try: m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", **bad}); assert False, bad
    except ValueError as error: assert "必须在" in str(error), (bad, error)
assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREDICT_REF_CODE": ""}).predict_ref == ""
assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREDICT_REF_CODE": " AB12 "}).predict_ref == "AB12"
try: m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREDICT_REF_CODE": "a&b=c"}); assert False
except ValueError: pass
assert m.predict_url("cxmt-up-or-down-on-september-28-2026", "B00EA") == "https://predict.fun/zh-cn/market/cxmt-up-or-down-on-september-28-2026?ref=B00EA"
assert m.predict_url("cxmt-up-or-down-on-september-28-2026") == "https://predict.fun/zh-cn/market/cxmt-up-or-down-on-september-28-2026"
assert c.predict_slugs["HSI"] == "hang-seng-index" and c.predict_slugs["SKHYNIXUSDT"] == "sk-hynix-inc" and len(c.predict_slugs) == 7
assert not m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREDICT": "off"}).predict
assert m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREDICT_SLUGS": "hsi=Hang-Seng-Index"}).predict_slugs == {"HSI": "hang-seng-index"}
for bad in ["HSI", "HSI=bad slug", "HSI=-x"]:
    try: m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREDICT_SLUGS": bad}); assert False, bad
    except ValueError: pass
# the site's URL format (the user's links)
want = {"HSI": "hang-seng-index-up-or-down-on-september-28-2026", "KOSPI": "kospi-composite-index-up-or-down-on-september-28-2026",
        "SSE": "sse-composite-index-up-or-down-on-september-28-2026", "UNITREEUSDT": "unitree-up-or-down-on-september-28-2026",
        "HK0625USDT": "shein-up-or-down-on-september-28-2026", "CXMTUSDT": "cxmt-up-or-down-on-september-28-2026",
        "SKHYNIXUSDT": "sk-hynix-inc-up-or-down-on-september-28-2026"}
for key, slug in want.items():
    assert m.predict_slug(c.predict_slugs[key], dt.date(2026, 9, 28)) == slug
assert m.predict_slug("cxmt", dt.date(2026, 10, 8)) == "cxmt-up-or-down-on-october-8-2026"

# levels: REST [price, size] strings and WS-style objects, unsorted, zero sizes dropped
bids = m.predict_levels([["0.80", "400"], ["0.81", "110.5"], {"price": 0.79, "size": 100}, ["0.5", "0"], ["x", "1"], ["1.2", "3"]], True)
assert bids == ((D("0.81"), D("110.5")), (D("0.80"), D("400")), (D("0.79"), D("100"))), bids
asks = m.predict_levels([["0.99", "2000"], ["0.85", "12"], ["0.94", "157.4"]], False)
assert asks[0] == (D("0.85"), D("12"))
assert m.predict_markets({"data": {"markets": {"edges": [{"node": {"id": 7, "conditionId": "0xab", "title": "Up?", "question": "q"}}]}}}) \
    == [{"id": "7", "conditionId": "0xab", "title": "Up?", "question": "q"}]

# edges: the screenshot's HSI book (买1 81¢, 卖1 85¢) with the model at 涨 78¢
now = int(time.time() * 1000)
book = m.PredictBook("HSI", want["HSI"], "7", "HSI", bids, asks, now)
edges = {e.label: e for e in m.book_edges(0.78, book)}
assert abs(edges["挂涨"].edge - (0.78 - 0.81)) < 1e-9 and abs(edges["挂跌"].price - 0.15) < 1e-9 and abs(edges["挂跌"].edge - 0.07) < 1e-9
assert abs(edges["吃涨"].edge - (0.78 - 0.85)) < 1e-9 and abs(edges["吃跌"].price - 0.19) < 1e-9 and abs(edges["吃跌"].edge - 0.03) < 1e-9
assert m.best_edge(list(edges.values())).label == "挂跌"
assert m.best_edge(m.book_edges(0.9, book)).label == "挂涨" and m.best_edge([e for e in m.book_edges(0.9, book) if not e.maker]).label == "吃涨"
assert m.best_edge(m.book_edges(0.83, book)).label in {"挂涨", "挂跌"}  # both makers +2¢; never a negative side
assert m.best_edge([e for e in m.book_edges(0.83, book) if not e.maker]) is None
one_sided = m.PredictBook("HSI", "s", "7", "t", bids, (), now)
assert {e.label for e in m.book_edges(0.5, one_sided)} == {"挂涨", "吃跌"}


async def run():
    class FakeTelegram:
        def __init__(self): self.sent = []
        async def call(self, *a, **k): return True
        async def send(self, chat, thread, text, reply_markup=None, parse_mode=None): self.sent.append(text)
    class FakeMarket:
        def now_ms(self): return int(dt.datetime(2026, 9, 28, 10, 5, tzinfo=m.BEIJING).timestamp() * 1000)
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "SYMBOLS": "UNITREEUSDT,CXMTUSDT",
                             "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "PREDICT_API_KEY": "k123"})
    tg = FakeTelegram(); bot = m.Bot(cfg, m.Store(":memory:"), FakeMarket(), tg)
    now_ms = bot.market.now_ms()
    # SSE trading on 09-28: model targets today's close
    bot.cn.quote = m.IndexQuote("上证指数", D("3860"), D("3850"), None, None, None, now_ms, "腾讯")
    bot.cn.close = m.DailyClose(dt.date(2026, 9, 25), D("3850"), D("3840"), "腾讯日K", 0)
    targets = bot.predict_targets(now_ms)
    assert targets["SSE"] == want["SSE"] and targets["HSI"] == want["HSI"] and targets["KOSPI"] == want["KOSPI"], targets
    assert targets["UNITREEUSDT"] == want["UNITREEUSDT"] and targets["CXMTUSDT"] == want["CXMTUSDT"] and "SKHYNIXUSDT" not in targets
    # fake Predict (REST alone, 1.155.15: the GraphQL lookup that came first is gone): SSE and CXMT are listed in /categories,
    # UNITREE is not listed, HSI network down
    calls = []
    async def fetch(url, payload=None):
        calls.append((url, payload))
        assert bot.predict.headers() == {"x-api-key": "k123"}
        assert payload is None and "graphql" not in url, f"no GraphQL request: {url}"
        if url.endswith("/categories/" + want["SSE"]):
            return {"success": True, "data": {"id": 55, "slug": want["SSE"], "markets": [{"id": 901, "conditionId": "0xc", "title": "SSE up?", "question": "q"}]}}
        if url.endswith("/categories/" + want["CXMTUSDT"]):
            return {"success": True, "data": {"id": 3, "slug": want["CXMTUSDT"], "markets": [{"id": 902, "conditionId": "0xd", "title": "CXMT up?"}]}}
        if url.endswith("/categories/" + want["HSI"]):
            raise m.RemoteError("网络错误 (TimeoutError)")
        if "/categories/" in url:
            raise m.RemoteError("HTTP 404: 接口请求失败")
        if url.endswith("/markets/901/orderbook"):
            return {"success": True, "data": {"marketId": 901, "bids": [["0.81", "400"], ["0.80", "110"]], "asks": [["0.85", "12"], ["0.94", "157.4"]]}}
        if url.endswith("/markets/902/orderbook"):
            return {"data": {"bids": [], "asks": [["0.4", "50"]]}}
        if url.endswith("/markets/0xd/orderbook"):  # 1.154.5: Predict's path takes the integer id (a conditionId: HTTP 400) — never asked
            raise AssertionError("a conditionId asked for: " + url)
        raise AssertionError(url)
    bot.predict.fetch = fetch
    outcome = await bot.predict.refresh(targets)
    # HSI's network failure makes the round partial; markets not listed yet are answers, not failures
    assert isinstance(outcome, m.Refreshed) and outcome.status == "partial" and outcome.error.startswith("HSI：网络错误"), outcome
    assert await bot.predict.refresh(targets) is False  # not due yet
    books, errors = bot.predict.books, bot.predict.errors
    assert books["SSE"].bid == (D("0.81"), D("400"))
    assert books["CXMTUSDT"].ask == (D("0.4"), D("50")) and bot.predict.book_keys["902"] == "902"  # 1.154.5: by its integer id (the conditionId fallback is gone: Predict answers it 400)
    assert "还没有这个市场" in errors["UNITREEUSDT"] and "还没有这个市场" in errors["KOSPI"]
    assert "网络错误" in errors["HSI"] and want["HSI"] not in bot.predict.markets  # unknown ≠ not listed: retried next tick
    assert bot.predict.markets[want["UNITREEUSDT"]][0] is None  # cached miss: not looked up again next tick
    n = len(calls); bot.predict.refreshed = -1e9
    await bot.predict.refresh(targets)
    assert not any(want["UNITREEUSDT"] in u for u, _ in calls[n:]) and any(u.endswith("/markets/902/orderbook") for u, _ in calls[n:])
    assert sum(u.endswith("/markets/902/orderbook") for u, _ in calls[n:]) == 1, "one request a market: by its id (1.154.5)"
    # 1.154.5: an id Predict does not answer (a 404): no second request with the conditionId (11-17: answered 400, which then stood in
    # /diag for the id's own answer) — the id's answer is the error
    asked_books = []

    async def refused(url, payload=None):
        asked_books.append(url)
        raise m.RemoteError("HTTP 404: 接口请求失败")
    fake_fetch, bot.predict.fetch = bot.predict.fetch, refused
    try:
        await bot.predict.orderbook({"id": "903", "conditionId": "0xe"})
        raise AssertionError("no book to be had")
    except m.RemoteError as error:
        assert "HTTP 404" in str(error), error
    finally:
        bot.predict.fetch = fake_fetch
    assert asked_books == [m.PREDICT_REST + "/markets/903/orderbook"], asked_books
    # tiered polling (1.61.0): the hot keys every round, a cold key only every PREDICT_COLD_POLL_SECONDS; a key with no book yet every round
    n = len(calls); bot.predict.refreshed = -1e9
    await bot.predict.refresh(targets, hot={"SSE"})
    assert any(u.endswith("/markets/901/orderbook") for u, _ in calls[n:]) and not any(u.endswith("/markets/902/orderbook") for u, _ in calls[n:]), calls[n:]
    assert any(want["HSI"] in u for u, _ in calls[n:]), "HSI (no book) is still asked every round"
    info = bot.predict.round_info  # the round's size and its slowest key, for /diag (1.67.0)
    assert info["keys"] >= 4 and info["rows"] == 0 and info["slowest"][0] in targets and info["ms"] >= 0, info
    bot.predict.key_refreshed["CXMTUSDT"] -= 61; n = len(calls); bot.predict.refreshed = -1e9
    await bot.predict.refresh(targets, hot={"SSE"})
    assert not any(u.endswith("/markets/902/orderbook") for u, _ in calls[n:]), "the cold round runs beside the hot one, not in it (1.63.0)"
    await bot.predict.cold_task
    assert any(u.endswith("/markets/902/orderbook") for u, _ in calls[n:]), "cold, and due again"
    assert m.time.monotonic() - bot.predict.key_refreshed["CXMTUSDT"] < 5
    # the feed tells the trader when a key's books are in (1.66.0: the express lane); a key without a book is not announced
    seen_keys = []
    async def hook(key): seen_keys.append(key)
    bot.predict.on_update = hook; bot.predict.refreshed = -1e9
    await bot.predict.refresh(targets); await asyncio.sleep(0.05)
    assert "SSE" in seen_keys and "CXMTUSDT" in seen_keys and "HSI" not in seen_keys, seen_keys
    bot.predict.on_update = None
    assert cfg.predict_cold_poll == 30 and m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREDICT_COLD_POLL_SECONDS": "80"}).predict_cold_poll == 80
    try:
        m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREDICT_COLD_POLL_SECONDS": "500"}); raise AssertionError("over PREDICT_STALE_MS")
    except ValueError as error:
        assert "3～80" in str(error)
    # target price (目标价): marketData.startPrice in the category's REST record (1.112.0) — kept from the lookup, no request of
    # its own (1.155.15: the GraphQL query by the category's type, which came first where it answered, is gone)
    feed = m.PredictFeed(cfg)
    ks = "kospi-composite-index-up-or-down-on-september-29-2026"
    asked = []
    async def rest(url, payload=None):
        asked.append(url)
        assert payload is None and "graphql" not in url, f"no GraphQL request: {url}"
        if url.endswith(f"/categories/{ks}"):
            return {"data": {"id": 77, "slug": ks, "markets": [{"id": "990", "conditionId": "0xe", "title": "KOSPI up?",
                                                              "marketData": {"marketId": "990", "startPrice": 6910.89}}]}}
        raise AssertionError(url)
    feed.fetch = rest
    market = await feed.resolve(ks)
    assert market["id"] == "990"
    assert await feed.strike(ks, "990") == D("6910.89") and await feed.strike(ks, "990") == D("6910.89")
    assert asked == [f"{m.PREDICT_REST}/categories/{ks}"], asked  # the lookup's own answer: nothing more asked, and cached for a while
    # 1.110.1: asked eagerly (a window just started), a missing figure is asked for again after 5 s, not a minute, and the
    # market's details are read afresh for it (the figure may sit there under another name)
    w = "btc-updown-15m-1793871000"
    shown = [None]; hits = []
    cat, det = f"{m.PREDICT_REST}/categories/{w}", f"{m.PREDICT_REST}/markets/5"
    async def late(url, payload=None):
        hits.append(url)
        assert payload is None and "graphql" not in url, f"no GraphQL request: {url}"
        if url == cat:
            return {"id": "c5", "slug": w, "markets": [{"id": "5", "conditionId": "0xa", "title": "BTC Up or Down", "marketData": {"marketId": "5", "startPrice": None}}]}
        return {"id": "5", "outcomes": [{"name": "Up", "indexSet": 1}, {"name": "Down", "indexSet": 2}], "status": "OPEN", "priceToBeat": shown[0]}  # REST details
    feed.fetch = late
    assert await feed.strike(w, "5") is None and await feed.strike(w, "5") is None and hits == [cat]  # a miss, cached a minute
    assert await feed.strike(w, "5", eager=True) is None and hits == [cat]  # within 5 s of the miss: not asked again
    feed.strikes[w] = (None, time.monotonic() - 6); feed.category_raw[w] = (feed.category_raw[w][0], time.monotonic() - 6)
    assert await feed.strike(w, "5", eager=True) is None and hits[1:] == [cat, det]  # asked again, the details read too
    shown[0] = "80300.5"; feed.strikes[w] = (None, time.monotonic() - 6); feed.market_meta.pop("5", None)
    assert await feed.strike(w, "5", eager=True) == D("80300.5") and feed.market_meta["5"][0]["price_fields"] == {"priceToBeat": "80300.5"}
    # 1.112.0: the markets and the start price come from the REST category alone (PREDICT_GRAPHQL=off then; since 1.155.15 the
    # only way — the variable, still set in a deployment, is read by nothing)
    rcfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "ADMIN_USER_ID": "42", "SYMBOLS": "UNITREEUSDT", "PREDICT_GRAPHQL": "on"})
    assert not hasattr(rcfg, "predict_graphql")
    rfeed = m.PredictFeed(rcfg)
    rslug, rhits, rprice = "btc-updown-15m-1793873700", [], [None]
    async def rest_only(url, payload=None):
        rhits.append(url if payload is None else "gql")
        assert payload is None, "GraphQL must not be asked"
        if url.endswith(f"/categories/{rslug}"):
            return {"id": "c7", "slug": rslug, "markets": [{"id": "7", "conditionId": "0xb", "title": "BTC Up or Down", "question": "Bitcoin Up or Down?",
                                                             "marketData": {"marketId": "7", "startPrice": rprice[0]}}]}
        if url.endswith("/markets/7"):
            return {"id": "7", "outcomes": [{"name": "Up", "indexSet": 1}, {"name": "Down", "indexSet": 2}], "status": "OPEN", "boostStartsAt": "2026-11-05T10:15:00.000Z"}
        raise AssertionError(url)
    rfeed.fetch = rest_only
    assert (await rfeed.resolve(rslug))["id"] == "7" and rhits == [f"{m.PREDICT_REST}/categories/{rslug}"]
    assert await rfeed.strike(rslug, "7") is None and not rfeed.strike_possible(rslug)  # no figure yet (the window has not started)
    rprice[0] = "80297.93"; rfeed.strikes[rslug] = (None, time.monotonic() - 6)
    rfeed.category_raw[rslug] = (rfeed.category_raw[rslug][0], time.monotonic() - 6)  # the copy from the lookup is old: read afresh when asked eagerly
    assert await rfeed.strike(rslug, "7", eager=True) == D("80297.93") and rfeed.strike_possible(rslug) and "btc-updown-15m" in rfeed.strike_seen
    assert m.json_start_price({"marketData": [{"marketId": "5", "startPrice": 1}, {"marketId": "6", "startPrice": 2}]}, "6") == D("2")
    assert m.json_start_price({"a": {"priceToBeat": "3"}}, "9") == D("3") and m.json_start_price({"a": {"priceToBeat": "3"}, "b": {"startPrice": 4}}, "9") is None
    assert m.json_price_fields({"id": "c", "markets": [{"id": "7", "marketData": {"startPrice": 1, "volume": 2}}]}) == ["markets[0].marketData.startPrice=1"]
    # the odds are measured against it; a proxy-mapped estimate moves with it, a live print does not
    kcfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "SKHYNIXUSDT"})
    kbot = m.Bot(kcfg, m.Store(":memory:"), FakeMarket(), tg)
    kbot.predict.strikes[ks] = (D("6910.89"), time.monotonic())
    after = m.close_odds("KOSPI", D("6889.74"), D("6899.514"), 0.012, 1.0, dt.date(2026, 9, 29), D("0.01"), "09-28 收盘",
                         "HL KR200 1,000 / 收盘时刻 999 → +0.14%（KOSPI200 代理）", "σ", mode="盘后")
    s = kbot.settle_on_strike("KOSPI", after)
    assert s.ref == D("6910.89") and abs(s.effective - D("6899.514") * D("6910.89") / D("6889.74")) < D("1e-9"), s
    assert abs(s.fair_up - after.fair_up) < 1e-6 and "Predict 目标价" in s.ref_note and "6,889.74" in s.ref_note, s
    live = m.close_odds("KOSPI", D("6889.74"), D("6899.514"), 0.012, 0.5, dt.date(2026, 9, 29), D("0.01"), "09-28 收盘",
                        "KOSPI 现货 6,899.514（盘中直接用现货）", "σ")
    s = kbot.settle_on_strike("KOSPI", live)
    assert s.ref == D("6910.89") and s.effective == D("6899.514") and s.fair_up < live.fair_up, s
    assert kbot.settle_on_strike("KOSPI", m.dataclasses.replace(after, target=dt.date(2026, 9, 30))) == m.dataclasses.replace(after, target=dt.date(2026, 9, 30))
    kbot.predict.strikes[ks] = (D("1.0"), time.monotonic())  # nonsense (other unit): shown, not used
    s = kbot.settle_on_strike("KOSPI", after)
    assert s.ref == after.ref and "未采用" in s.ref_note, s
    # /book: SSE shows the edges and the best side; missing items say why
    tg.sent.clear()
    await bot.process_message({"text": "/book", "chat": {"id": 1}, "from": {"id": 42}, "date": time.time()})
    text = tg.sent[-1]
    assert "Predict 盘口 vs 模型公平价" in text and "📍 上证指数" in text and "买1 81.0¢×400" in text and "卖1 85.0¢×12" in text, text
    assert "挂涨 81.0¢" in text and "挂跌 15.0¢" in text and "吃涨 85.0¢" in text and "吃跌 19.0¢" in text and "👉" in text, text
    assert "还没有这个市场" in text and m.PREDICT_SITE + want["UNITREEUSDT"] + "?ref=B00EA" in text and m.PREDICT_SITE + want["SSE"] + "?ref=B00EA" in text and "网络错误" in text
    assert "中间 83.0¢" in text and "<b>" in text
    sse = bot.sse_odds(now_ms)
    best = m.best_edge(m.book_edges(sse.fair_up, books["SSE"]))
    assert best and f"{best.label}</b> @ {m.cents(best.price)}" in text, text
    # /prob carries the book too (no link there)
    tg.sent.clear()
    await bot.process_message({"text": "/prob", "chat": {"id": 1}, "from": {"id": 42}, "date": time.time()})
    assert "📕 Predict 涨 买1 81.0¢" in tg.sent[-1] and m.PREDICT_SITE not in tg.sent[-1]
    # web payload
    payload = bot.odds_payload()
    item = next(i for i in payload["items"] if i["name"] == "上证指数")
    p = item["predict"]
    assert p["url"] == m.PREDICT_SITE + want["SSE"] + "?ref=B00EA" and p["bids"][0] == [0.81, 400.0] and not p["stale"] and p["error"] == ""
    assert [e["label"] for e in p["edges"]] == ["挂涨", "挂跌", "吃涨", "吃跌"] and sum(e["best"] for e in p["edges"]) == 1
    uni = next(i for i in payload["items"] if i["name"] == "宇树 UNITREE")
    assert uni["missing"] == "等待行情" and "还没有这个市场" in uni["predict"]["error"] and "edges" not in uni["predict"]
    json.dumps(payload)
    # a stale book is shown but never recommended
    sse_book = books["SSE"]
    bot.predict.books["SSE"] = m.dataclasses.replace(books["SSE"], fetched_ms=now_ms - 200_000)
    assert not any(e["best"] for e in bot.predict_payload("上证指数", sse, now_ms)["edges"])
    assert "盘口过期，不给建议" in "\n".join(m.book_lines(bot.predict.books["SSE"], "", sse, now_ms))
    # the target day moves on: yesterday's book is dropped at once
    bot.predict.refreshed = -1e9
    moved = {**targets, "SSE": "sse-composite-index-up-or-down-on-september-29-2026"}
    await bot.predict.refresh(moved)
    assert "SSE" not in bot.predict.books and bot.predict.slugs["SSE"].endswith("september-29-2026")
    # PREDICT=off: no job, no targets, command says so
    off = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "PREDICT": "off"}), m.Store(":memory:"), FakeMarket(), tg)
    assert off.predict_targets(now_ms) == {} and "Predict 盘口" not in [n for n, _ in off.reference_jobs()]
    assert "已关闭" in off.cmd_book(None).text
    # web page renders the block (optional browser check)
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"]
                   if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    bot.predict.books["SSE"] = m.dataclasses.replace(sse_book, fetched_ms=now_ms)
    bot.predict.slugs["SSE"] = want["SSE"]
    bot.predict.errors.pop("SSE", None)
    web = m.WebServer(bot, 0, "t" * 20); web.CACHE_SECONDS = {}; port = await web.start()  # the tests change the payload and reload at once
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
        page = await browser.new_page(viewport={"width": 390, "height": 900})
        await page.goto(f"http://127.0.0.1:{port}/p/{'t' * 20}")
        await page.wait_for_selector(".pb .edges")
        text = await page.inner_text("#g-index")
        assert "Predict ↗" in text and "买1 81.0¢×400" in text and "挂跌 15.0" in text, text
        # the 挂跌 edge as the card's own odds give it now (it was a fixed +24.9¢, from before the SSE model changes — 1.154.69's
        # SSE_SIGMA_EXTRA among them; an outside audit of 1.154.71 ran the check and found +26.6¢)
        lines = text.splitlines()
        shown = float(lines[lines.index("挂跌 15.0") + 1].removesuffix("¢"))
        assert abs(shown - (1 - bot.sse_odds(now_ms).fair_up - 0.15) * 100) < 0.051, (shown, bot.sse_odds(now_ms).fair_up)
        # a best edge of 10¢ or more puts a red frame round the card
        assert await page.locator("#g-index .card.hot .edge.best.hot").count() == 1
        assert await page.locator(".edge.best").count() == 1
        # the market opens from its own Predict ↗ button, in a new tab; the four chips are buttons that open their details
        href = m.PREDICT_SITE + want["SSE"] + "?ref=B00EA"
        link = page.locator("#g-index .pb a.open")
        assert await link.get_attribute("href") == href and await link.get_attribute("target") == "_blank"
        assert await page.locator("#g-index .pb .edges button.edge.best").count() == 1 and await page.locator("#g-index .pb .edges button.edge").count() == 4
        # framed = suggested, grey = not big enough: no threshold on the card itself, only in a tapped chip's details
        assert "门槛" not in await page.inner_text("#g-index .card")
        p = next(i for i in bot.odds_payload()["items"] if i["name"] == "上证指数")["predict"]
        best = next(e for e in p["edges"] if e["best"])
        await page.click("#g-index .edge.best")
        det = await page.inner_text("#g-index .edet")
        assert f"{best['label']} @ {m.cents(best['price'])}：挂单排队" in det and f"毛优势 {m.cents(best['gross'], True)}" in det, det
        assert f"净优势 {m.cents(best['edge'], True)} · 建议门槛 {m.cents(p['need'])}" in det and "→ 满足" in det and "高亮门槛 10¢ → 标红框" in det, det
        assert len(page.context.pages) == 1 and await page.get_attribute("#g-index .edge.best", "aria-expanded") == "true"
        grey = page.locator("#g-index .edge:not(.pos)")
        assert await grey.count() >= 1
        await grey.first.click()  # another chip swaps the details; a grey one says why it is not suggested
        det = await page.inner_text("#g-index .edet")
        assert "→ 不满足" in det and "高亮门槛" not in det and await page.locator("#g-index .edet").count() == 1, det
        await grey.first.click(); assert await page.locator("#g-index .edet").count() == 0  # tapped again: closed
        await page.context.route("https://predict.fun/**", lambda route: route.fulfill(body="predict", content_type="text/html"))
        async with page.context.expect_page() as popup:
            await link.click()
        tab = await popup.value; await tab.wait_for_load_state()
        assert tab.url == href, tab.url
        await tab.close()
        assert "还没有这个市场" in await page.inner_text("#g-contract")
        # the header toggle hides every Predict block, and the choice survives a reload
        await page.click("#showbook"); assert not await page.is_visible("#g-index .pb")
        await page.reload(); await page.wait_for_selector(".card .odds")
        assert not await page.is_checked("#showbook") and not await page.is_visible("#g-index .pb")
        await page.click("#showbook"); assert await page.is_visible("#g-index .pb")
        wide = await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert wide, "no horizontal scroll at phone width"
        # ✎ 自定义 moves the red-frame bar (default 10¢): 30¢ clears this +24.9¢ card, 20¢ brings it back
        assert "红框 = 净优势 ≥10¢" in await page.inner_text("#legend")
        await page.click("#edit"); assert await page.input_value("#hotin") == "10"
        await page.fill("#hotin", "30"); await page.press("#hotin", "Tab")
        assert await page.locator(".card.hot").count() == 0 and await page.locator(".edge.hot").count() == 0
        assert "红框 = 净优势 ≥30¢" in await page.inner_text("#legend") and await page.evaluate("localStorage.getItem('hot')") == "30"
        await page.reload(); await page.wait_for_selector(".pb .edges")
        assert await page.locator(".card.hot").count() == 0
        await page.click("#edit"); assert await page.input_value("#hotin") == "30"
        await page.fill("#hotin", ""); await page.press("#hotin", "Tab")  # an emptied box keeps the bar it had
        assert await page.input_value("#hotin") == "30"
        await page.fill("#hotin", "99"); await page.press("#hotin", "Tab")  # kept within 1–50¢
        assert await page.input_value("#hotin") == "50"
        await page.fill("#hotin", "20"); await page.press("#hotin", "Tab"); await page.click("#done")
        assert await page.locator("#g-index .card.hot .edge.best.hot").count() == 1
        assert (await page.get_attribute("#g-index .card.hot", "title")).startswith("净优势 ≥20¢：")
        if os.environ.get("WEB_SCREENSHOT"):
            await page.screenshot(path=os.environ["WEB_SCREENSHOT"], full_page=True)
        await browser.close()
    await web.stop()

asyncio.run(run())


async def market_lists():
    """1.83.0: a category of more than twenty markets is read whole (the REST category holds them all; a GraphQL page, asked
    first until 1.155.15, held twenty), and a category's list is read again every PREDICT_LIST_SECONDS — a level or a deadline
    added later shows up, the known markets kept beside the new ones; a failed re-read keeps the list."""
    feed = m.PredictFeed(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}))
    rows = lambda ids: [{"id": i, "conditionId": f"0x{i}", "title": f"${i}k", "question": f"q{i}"} for i in ids]
    world = {"rest": rows(range(1, 26)), "down": False}
    calls = []
    async def fetch(url, payload=None):
        calls.append(url)
        assert payload is None and "graphql" not in url, f"no GraphQL request: {url}"
        if world["down"]:
            raise m.RemoteError("网络错误 (TimeoutError)")
        if url.endswith("/categories/ladder"):
            return {"success": True, "data": {"id": 7, "markets": world["rest"]}}
        raise AssertionError(url)
    feed.fetch = fetch
    found = await feed.resolve_all("ladder")
    assert [x["id"] for x in found] == [str(i) for i in range(1, 26)] and found[0]["question"] == "q1", found[:2]
    assert calls == [m.PREDICT_REST + "/categories/ladder"], calls  # one request a lookup
    calls.clear()
    world["rest"] = rows(range(1, 6))
    feed.market_lists.clear()
    assert len(await feed.resolve_all("ladder")) == 5 and calls == [m.PREDICT_REST + "/categories/ladder"], calls
    world["rest"] = rows(range(1, 7))  # a level added: seen at the next read, not before
    assert len(await feed.resolve_all("ladder")) == 5  # within PREDICT_LIST_SECONDS: the list read last
    feed.market_lists["ladder"] = (feed.market_lists["ladder"][0], m.time.monotonic() - m.PREDICT_LIST_SECONDS - 1)
    assert [x["id"] for x in await feed.resolve_all("ladder")] == [str(i) for i in range(1, 7)]
    world["rest"] = rows(range(2, 7))  # one dropped from the answer: kept (its book says what became of it)
    feed.market_lists["ladder"] = (feed.market_lists["ladder"][0], m.time.monotonic() - m.PREDICT_LIST_SECONDS - 1)
    assert sorted(int(x["id"]) for x in await feed.resolve_all("ladder")) == [1, 2, 3, 4, 5, 6]
    world["down"] = True  # a failed re-read: the list stands, asked again in a minute
    feed.market_lists["ladder"] = (feed.market_lists["ladder"][0], m.time.monotonic() - m.PREDICT_LIST_SECONDS - 1)
    assert len(await feed.resolve_all("ladder")) == 6
    assert m.PREDICT_LIST_SECONDS - (m.time.monotonic() - feed.market_lists["ladder"][1]) <= m.PREDICT_MISS_SECONDS + 1
    try:
        await feed.resolve_all("other"); assert False  # nothing known yet: the failure is the answer
    except m.RemoteError:
        pass
    print("MARKET_LISTS_OK")


asyncio.run(market_lists())


async def book_order():
    """1.83.2: a book answer never replaces one asked for later. A key read by the cold round (a slow answer) that turns
    hot in the next round: the hot round's fresh book stands when the cold answer lands after it (it used to put the
    book back in time, under a newer read time) — a single market's book and a ladder's level alike; and a failure of
    the older read does not mark the fresh book as failing."""
    feed = m.PredictFeed(m.dataclasses.replace(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}), predict_cold_poll=0))
    plan = {"slow": set(), "fail": set(), "ask": {}}  # market id -> the ask its next book answers with
    seen = []
    async def fetch(url, payload=None):
        if "/categories/" in url:
            cid = url.rsplit("/", 1)[-1]
            ids = ["L1", "L2"] if cid == "ladder" else ["m-" + cid]
            return {"data": {"markets": [{"id": i, "conditionId": "0x" + i, "title": {"L1": "$200M", "L2": "$300M"}.get(i, cid), "question": ""} for i in ids]}}
        if url.endswith("/orderbook"):
            mid = url.rsplit("/", 2)[-2]
            ask, slow, fail = plan["ask"].get(mid, "0.58"), mid in plan["slow"], mid in plan["fail"]
            plan["slow"].discard(mid); plan["fail"].discard(mid)
            seen.append((mid, ask, slow))
            await asyncio.sleep(0.2 if slow else 0)
            if fail:
                raise m.RemoteError("网络错误 (TimeoutError)")
            return {"data": {"bids": [["0.50", "100"]], "asks": [[ask, "400"]]}}
        if "/markets/" in url:
            return {"data": {"id": url.rsplit("/", 1)[-1], "status": "OPEN", "feeRateBps": 200, "outcomes": [{"name": "Yes", "indexSet": 1}, {"name": "No", "indexSet": 2}]}}
        raise AssertionError(url)
    feed.fetch = fetch
    targets = {"A": "slug-a", "B": "slug-b"}
    await feed.refresh(targets, force=True, hot={"A"})       # both new: read
    plan["slow"].add("m-slug-b")
    await feed.refresh(targets, force=True, hot={"A"})       # B cold-due: the cold round reads it, slowly (asks 0.58)
    await asyncio.sleep(0.01)
    plan["ask"]["m-slug-b"] = "0.70"
    await feed.refresh(targets, force=True, hot={"A", "B"})  # B hot now: read at once, asks 0.70
    assert feed.books["B"].asks[0][0] == D("0.70")
    await feed.cold_task
    assert feed.books["B"].asks[0][0] == D("0.70"), feed.books["B"]  # the older answer landed last: dropped
    assert [x for x in seen if x[0] == "m-slug-b"] == [("m-slug-b", "0.58", False), ("m-slug-b", "0.58", True), ("m-slug-b", "0.70", False)], seen
    # the older read failing after the fresh one: no error for a book that is fresh
    plan["slow"].add("m-slug-b"); plan["fail"].add("m-slug-b")
    older = asyncio.create_task(feed.refresh_one("B", "slug-b"))
    await asyncio.sleep(0.01)
    plan["ask"]["m-slug-b"] = "0.72"
    assert await feed.refresh_one("B", "slug-b") == 1 and await older == 0
    assert feed.books["B"].asks[0][0] == D("0.72") and "B" not in feed.errors, feed.errors
    # a ladder's level: the cold round's slow read of L2 lands after the hot round's read of it
    feed.ladder_keys.add("LAD")
    assert await feed.refresh_ladder("LAD", "ladder") == 2
    plan["slow"].add("L2")
    aged = asyncio.create_task(feed.refresh_ladder("LAD", "ladder", set(), aged=True))  # every level old: L1 and L2, L2 slowly
    await asyncio.sleep(0.01)
    plan["ask"]["L2"] = "0.66"
    assert await feed.refresh_ladder("LAD", "ladder", {"L2"}) == 1  # L2 hot: read at once
    assert await aged == 2
    level = lambda mid: next(r for r in feed.ladders["LAD"] if r.market_id == mid)
    assert feed.ladder_rows["LAD"]["L2"].book.asks[0][0] == D("0.66") and level("L2").book.asks[0][0] == D("0.66"), feed.ladder_rows["LAD"]["L2"]
    assert level("L1").book is not None and set(feed.row_asked["LAD"]) == {"L1", "L2"}
    del targets["B"]
    await feed.refresh(targets, force=True, hot={"A"})
    assert "B" not in feed.book_asked and "LAD" not in feed.row_asked  # gone with their keys
    print("BOOK_ORDER_OK")


asyncio.run(book_order())


async def rest_lookup():
    """1.155.15 (the owner, 12-09, of /diag's "GraphQL：HTTP 403": "这个功能不能用了 可以删除"): the market list comes from the
    REST category alone, one request a lookup — no GraphQL request, refused or not (1.104.1 paused it half an hour after each
    403 and asked again). A category Predict does not have (404) is "not listed"; any other failure raises, so it is not
    cached as a miss (1.154.76). The target price is read from the market's details when they carry one."""
    feed = m.PredictFeed(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x"}))
    assert not hasattr(m, "PREDICT_GRAPHQL") and not hasattr(feed, "graphql") and not hasattr(feed, "graphql_note") and not hasattr(feed.config, "predict_graphql")
    calls = []
    answers = {"x-slug": {"data": {"markets": [{"id": "9", "conditionId": "0x9", "title": "X", "question": "X?"}]}},
               "bare": {"success": True, "data": {"id": 5, "slug": "bare", "title": "Bare", "markets": []}},
               "down": m.RemoteError("HTTP 500: 接口请求失败"), "slow": TimeoutError(), "cut": OSError("connection reset"),
               # under HTTP 200 and no category's record: an error in an envelope, null, a list, words, an empty record
               "refused": {"success": False, "message": "boom"}, "null": None, "list": [], "words": "maintenance",
               "hollow": {"success": True, "data": {}}, "nodata": {"success": True}, "denied": {"success": False, "data": {"message": "no"}}}

    async def fetch(url, ahead=False):
        calls.append(url)
        assert "graphql" not in url, f"no GraphQL request: {url}"
        answer = answers.get(url.rsplit("/", 1)[-1], m.RemoteError("HTTP 404: 接口请求失败"))
        if isinstance(answer, Exception):
            raise answer
        return answer
    feed.fetch = fetch
    found = await feed.find("x-slug")
    assert [mk["id"] for mk in found] == ["9"] and calls == [m.PREDICT_REST + "/categories/x-slug"], calls
    assert "x-slug" in feed.category_raw, "kept: the start price may sit in it"
    assert await feed.find("nope") == [] and "nope" not in feed.category_raw and calls[1:] == [m.PREDICT_REST + "/categories/nope"]  # 404: an answer
    assert await feed.resolve("nope") is None and feed.markets["nope"][0] is None  # ...cached as "not listed"
    # a category Predict answers with no market in it: "not listed" too, asked again in PREDICT_MISS_SECONDS — as the pre-open
    # mode's own lookup reads it (preopen.category_market) and as PREDICT_GRAPHQL=off did. (The one case the removal changes:
    # while GraphQL was asked and refused, its error stood beside this answer and the lookup raised — an error on the card,
    # asked again each round. Not seen from Predict: 12-08, 478 windows probed — 278 listed, each with its market; 200 answered 404.)
    assert await feed.find("bare") == [] and await feed.resolve("bare") is None and feed.markets["bare"][0] is None
    assert m.category_record(answers["bare"]) and m.category_record(answers["x-slug"]) and "bare" in feed.category_raw
    # ...and only that: an answer under HTTP 200 that is no category's record says nothing of the category — a read that
    # failed, as a 500 is (the review of 1.155.15: with the GraphQL lookup's failure no longer beside it, an error in an
    # envelope read as "not listed", cached a minute). A failure with no words of its own keeps its kind for the card
    record = "Predict 的类别应答里没有类别记录"
    for slug, words in (("down", "HTTP 500: 接口请求失败"), ("slow", "TimeoutError"), ("cut", "connection reset"), ("refused", record),
                        ("null", record), ("list", record), ("words", record), ("hollow", record), ("nodata", record), ("denied", record)):
        assert not m.category_record(answers[slug]), slug
        try:
            await feed.find(slug); assert False, slug
        except m.RemoteError as error:
            assert str(error) == words, (slug, error)
        try:
            await feed.resolve(slug); assert False, slug
        except m.RemoteError:
            assert slug not in feed.markets, "a failure is not cached as a miss: asked again at the next step"
        assert slug not in feed.category_raw, slug  # (nor kept for the start price)
    # a list held and due again: the answer that is no record keeps the list and is asked again in a minute, as any failed
    # read (resolve_all) — the category's record with no market in it keeps it for the list's whole time
    held = await feed.resolve_all("x-slug")
    assert [mk["id"] for mk in held] == ["9"]
    for answer, again in (({"success": False, "message": "boom"}, m.PREDICT_MISS_SECONDS), (answers["bare"], m.PREDICT_LIST_SECONDS)):
        feed.market_lists["x-slug"] = (held, time.monotonic() - m.PREDICT_LIST_SECONDS - 1)
        answers["x-slug"] = answer
        assert await feed.resolve_all("x-slug") == held
        left = feed.market_lists["x-slug"][1] + m.PREDICT_LIST_SECONDS - time.monotonic()
        assert abs(left - again) < 5, (answer, left)
    # the target price in the market's details, under whichever name
    assert m.market_start_price({"startPrice": "96.62"}) == D("96.62") and m.market_start_price({"marketData": {"startPrice": 96.62}}) == D("96.62")
    assert m.market_start_price({"priceToBeat": "0"}) is None and m.market_start_price({}) is None and m.market_start_price({"targetPrice": "x"}) is None
    assert m.market_start_price([1]) is None and m.market_start_price({"metadata": {"referencePrice": "1,234"}}) is None
    feed.market_meta["9"] = ({"start_price": D("96.62")}, time.monotonic())
    assert await feed.strike("x-slug", "9") == D("96.62") and feed.strikes["x-slug"][0] == D("96.62")
    print("REST_LOOKUP_OK")


asyncio.run(rest_lookup())
print("PREDICT_OK")
