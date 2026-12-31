"""1.155.57, the review page and the probability page: ten things of an outside audit (12-30) that were shown wrong, none of them touching an order.

- 模型 EV: 仅周末 and back to 全部日子 left 没有已结算的记录 where the chart had been (P1-09): the same answer counted as drawn already.
- 按市场 under a filter that finds nothing, or is not read yet: 按价格档位 and 按开始小时 kept every record's figures (P2-14); it said nothing itself.
- The jumps 价格档位 / 开始小时 did nothing with 按市场 folded (P2-13).
- 市场涨跌统计 stood at 读取失败 when the page was opened before the key was typed (P2-11).
- An export tapped three times: three files (P2-10). The days typed in and 今天 still lit (P3-03).
- The key dialog: a click on the grey part, and Escape did nothing (P3-04; both pages).
- The light theme's amber and red on their own tints: 3.7:1 and 3.9:1 (P3-05).
- The Hang Seng line on a half day's afternoon said 恒指, not 恒指收盘 (P3-06).
- (The probability page opened while the bot starts, P3-02: test_board.)

Offline. The pages' part runs in Chromium when Playwright is there.

Run: python tests/test_page_shows.py
"""
import asyncio
import json
import os
import pathlib
import re
import sys
import tempfile
import time
from decimal import Decimal as D

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import preopen as P  # noqa: E402
import test_level_pick as lp  # noqa: E402  (a live bot over a pre-open ledger, records of 12-08)

BJ, rec = lp.BJ, lp.rec
TOKEN, KEY = "t" * 24, "demo-key-123456"
NOW = BJ(12, 9, 12)  # a Wednesday
AT = time.monotonic()
ROWS = lp.ROWS + [rec("BTC-5M", BJ(12, 9, 10), 30, 0, "up"), rec("BTC-5M", BJ(12, 9, 10, 5), 0, 30, "up"), rec("NVDA-15M", BJ(12, 9, 9), 30, 0, "up")]


# --- the Hang Seng line: 恒指 while the cash market trades, 恒指收盘 after — by the day's own close ------------------------------------------
def the_line() -> None:
    fut = m.IndexFutures(True, m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT"}).holidays["hk"])

    def said(at: int) -> str:
        fut.quote = m.FuturesQuote("恒指主连", D("24500"), D("24400"), D("24450"), D("24600"), D("24300"), at, "东方财富", D("24510"), "", D("24480"))
        line = fut.line(at, "cn")
        assert ("恒指收盘 " in line) != ("恒指 " in line.replace("恒指期货 ", "")), line
        return "收盘" if "恒指收盘 " in line else "盘中"
    # 12-31: the morning alone, to 12:10
    assert [said(BJ(12, 31, h, mi)) for h, mi in ((9, 40), (12, 5), (12, 10), (12, 20), (14, 0), (16, 5), (17, 0))] == ["盘中"] * 2 + ["收盘"] * 5
    # a whole day as ever: to 16:10; a Saturday
    assert [said(BJ(12, 23, h, mi)) for h, mi in ((9, 0), (9, 30), (12, 20), (14, 0), (16, 9), (16, 11))] == ["收盘"] + ["盘中"] * 4 + ["收盘"]
    assert said(BJ(12, 26, 14)) == "收盘"
    print("line ok")


# --- the light theme: its amber and its red to be read, on the cards and on their own tints (AA: 4.5 to 1) --------------------------------
def light(colour: str) -> float:
    v = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((light(a), light(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def the_colours() -> None:
    assert round(contrast("#ffffff", "#000000"), 1) == 21.0
    for name in ("WEB_PAGE", "JOURNAL_PAGE", "CONTROL_PAGE"):
        theme = re.search(r"^:root\{color-scheme:light;([^}]*)\}", getattr(m, name), re.M).group(1)
        c = {k: v if len(v) == 7 else "#" + "".join(x * 2 for x in v[1:]) for k, v in re.findall(r"--([\w-]+):(#[0-9a-f]{3,6})\b", theme)}
        pairs = [("warn", "card"), ("warn", "bg"), ("warn", "warn-bg"), ("warn", "chip"), ("up", "card"), ("up", "bg"), ("down", "card"), ("down", "bg")]
        if "hot" in c:
            pairs += [("hot", "card"), ("hot", "bg"), ("hot", "hot-bg"), ("on-accent", "hot")]
        got = {p: round(contrast(c[p[0]], c[p[1]]), 2) for p in pairs}
        assert min(got.values()) >= 4.5, (name, got)
    print("colours ok")


# --- the pages ---------------------------------------------------------------------------------------------------------------------------
def candles(start: int, limit: int, now: int) -> list:
    """Binance's 1-minute candles from ``start`` (the open one included): up and down in turn, every five minutes."""
    out = []
    for i in range(limit):
        o = start + i * 60_000
        if o > now:
            break
        out.append([o, "0", "0", "0", str(100 + (o // 300_000) % 2 + (o % 300_000) / 3e6), "0", o + 59_999, "0", 0, "0", "0", "0"])
    return out


def trade(tid: str, at: int, payout: float, item: str, key: str, way: str = "吃") -> tuple[str, dict]:
    return f"sim:{tid}|up|{way}", {
        "market": tid, "slug": tid, "market_id": "", "item": item, "kind": "close", "key": key, "side": "up", "label": way + "涨", "maker": way == "挂", "fair": 0.55,
        "signal": 0.08, "opened": at, "settle": {}, "price": 0.47, "shares": 100.0, "order": 100.0, "edge": 0.08, "version": {"code": m.VERSION}, "status": "settled",
        "fills": [{"at": at + 1000, "shares": 100.0, "fair": 0.55}], "revisions": [], "filled": at + 1000, "fill_fair": 0.55, "payout": payout, "settled": at + 3_600_000}


async def until(what, seconds: float = 15.0, why: str = "") -> None:
    end = time.monotonic() + seconds
    while not await what():
        assert time.monotonic() < end, f"waited {seconds:g}s {why}"
        await asyncio.sleep(0.03)


async def the_pages() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"] if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    now = lambda: int(NOW + (time.monotonic() - AT) * 1000)
    with tempfile.TemporaryDirectory() as tmp:
        path = str(pathlib.Path(tmp) / "x.preopen.sqlite3")
        ledger = P.Ledger(path)
        for r in ROWS:
            ledger.save(r)
        ledger.close()
        bot = lp.TRADING["make_bot"](PREOPEN_DB=path, WEB_CONTROL_KEY=KEY)
        bot.market.now_ms = now
        bot.sim_markets = lambda at: []
        bot.store.put_many([trade("sse-12-08", BJ(12, 8, 9), 1.0, "上证指数 12-08", "SSE"), trade("sse-12-08", BJ(12, 8, 11), 1.0, "上证指数 12-08", "SSE", "挂"),
                            trade("hsi-12-08", BJ(12, 8, 10), 0.0, "恒生指数 12-08", "HSI")])

        async def spot(what, **k):
            return candles(k["startTime"], k["limit"], now())
        real, m.binance_spot = m.binance_spot, spot
        web = m.WebServer(bot, 0, TOKEN)
        base = f"http://127.0.0.1:{await web.start()}/p/{TOKEN}"
        errors: list = []
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))

                async def opened(path: str = "/journal", key: bool = True, extra: str = "", w: int = 1280, h: int = 800):
                    ctx = await browser.new_context(viewport={"width": w, "height": h}, accept_downloads=True)
                    page = await ctx.new_page()
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    await page.add_init_script((f"sessionStorage.setItem('ctlkey','{KEY}');" if key else "") + extra)
                    await page.goto(base + path)
                    if key and path:
                        await quiet(page)
                    return ctx, page

                async def quiet(page) -> None:
                    """The page's reads all answered, and drawn."""
                    await until(lambda: page.evaluate("!!okAt&&!load.busy&&!evBusy.size&&!cardsBusy.size&&!(ana&&ana.busy)"), why="quiet")
                    await asyncio.sleep(0.12)

                await the_ev(opened, quiet)
                await the_markets(opened, quiet, bot, web)
                await the_tally(opened, quiet)
                await the_exports(opened)
                await the_dialog(opened, bot, web)
                await browser.close()
            assert not errors, errors
        finally:
            m.binance_spot = real
            bot.stopping.set()
            await web.stop()
            bot.store.close()
    print("pages ok")


EV = "({days:document.getElementById('evrng').textContent,chart:!!document.querySelector('#a-ev svg'),none:document.getElementById('a-ev').textContent.includes('没有已结算的记录')})"


async def the_ev(opened, quiet) -> None:
    """模型 EV: the chart back with the days it was drawn for."""
    ctx, page = await opened()
    ev = lambda: page.evaluate(EV)
    assert await ev() == {"days": "今天", "chart": True, "none": False}, await ev()
    for _ in range(2):  # (the second time the weekend's answer is in hand: no 读取中 between)
        await page.click("#cweek .tq[data-w=weekend]")
        await quiet(page)
        got = await ev()
        assert not got["chart"] and got["none"], got
        await page.click("#cweek .tq[data-w='']")
        await quiet(page)
        assert await ev() == {"days": "今天", "chart": True, "none": False}, await ev()
    # back before the weekend's answer is there: the chart, not 读取中
    async def slow(route) -> None:
        await asyncio.sleep(0.6)
        try:
            await route.continue_()
        except Exception:
            pass  # (the page closed meanwhile)
    await page.route(lambda u: "ev=1" in u, lambda route: asyncio.create_task(slow(route)))
    await page.click("#cweek .tq[data-w=weekday]")
    held = "({says:document.getElementById('evrng').textContent,held:document.getElementById('evbody').classList.contains('hold'),chart:!!document.querySelector('#a-ev svg')})"
    assert await page.evaluate(held) == {"says": "读取中…", "held": True, "chart": True}, await page.evaluate(held)  # (1.155.58: the chart there stays, dimmed)
    await page.click("#cweek .tq[data-w='']")
    assert await ev() == {"days": "今天", "chart": True, "none": False} and not (await page.evaluate(held))["held"], await ev()
    await quiet(page)
    assert (await ev())["chart"], await ev()
    await page.unroute_all()
    # two spans whose answers are one and the same (every record is of these seven days): the read between them holds the first's
    await page.click("#cbar .tq[data-r='7d']")
    await quiet(page)
    assert (await ev())["chart"], await ev()
    await page.click("#cweek .tq[data-w=weekend]")
    await quiet(page)
    await page.click("#cweek .tq[data-w='']")
    await quiet(page)
    assert (await ev())["chart"], await ev()
    # ...and drawn once for one answer: a refresh that brings the same leaves the chart as it is
    await page.evaluate("document.querySelector('#a-ev svg').dataset.mine='1'")
    await page.evaluate("analysis()")
    assert await page.evaluate("document.querySelector('#a-ev svg').dataset.mine") == "1"
    await ctx.close()
    print("ev ok")


CARDS = ("({says:document.getElementById('s-cards').textContent,filter:!document.getElementById('mktfilt').hidden,levels:!document.getElementById('plbox').hidden,"
         "hours:!document.getElementById('phbox').hidden,sum:document.getElementById('summary').textContent})")


async def the_markets(opened, quiet, bot, web) -> None:
    """按市场 and the two tables under it, with a filter; the jumps to them; with no record at all."""
    ctx, page = await opened()
    cards = lambda: page.evaluate(CARDS)
    got = await cards()
    assert got["levels"] and got["hours"] and not got["filter"] and "BTC 5分涨跌" in got["says"], got
    held: list = []

    async def slow(route) -> None:
        held.append(1)
        await asyncio.sleep(0.8)
        try:
            await route.continue_()
        except Exception:
            pass  # (the page closed meanwhile)
    await page.route(lambda u: "analysis=1" in u, lambda route: asyncio.create_task(slow(route)))
    chip = lambda text: page.evaluate("t=>{[...document.querySelectorAll('#filters button')].find(b=>b.textContent.trim().startsWith(t)).click()}", text)
    # a filter on its way: said so, and nothing of every record's under it
    await chip("恒生指数")
    got = await cards()
    # (1.155.58: the tables there held, dimmed, the headings saying so — and gone with the answer, below)
    waits = await page.evaluate("['mktbody','sumbody','evbody'].map(i=>document.getElementById(i).classList.contains('hold')).concat(['scrng','sumsum','evrng'].map(i=>document.getElementById(i).textContent))")
    assert held and got["filter"] and waits[:3] == [True] * 3 and waits[3] == waits[5] == "按筛选读取中…" and waits[4].endswith("｜按筛选读取中…"), (got, waits)
    assert await page.evaluate("getComputedStyle(document.getElementById('s-cards')).transitionProperty") == "opacity"
    await until(lambda: page.evaluate("!!(ana&&ana.ok)"))
    await quiet(page)
    got = await cards()
    assert "恒生指数" in got["says"] or "今天还没有记录" in got["says"], got
    assert "BTC 5分涨跌" not in got["says"] and not await page.evaluate("document.querySelectorAll('.hold').length"), got
    assert got["filter"] and not got["levels"] and not got["hours"], got
    # ...one that finds nothing
    await chip("挂单")
    await until(lambda: page.evaluate("!!(ana&&ana.ok&&ana.key===filterKey())"))
    await quiet(page)
    got = await cards()
    assert got["says"] == got["sum"] == "这个筛选下没有交易" and got["filter"] and not got["levels"] and not got["hours"], got
    # ...one that cannot be read
    await page.unroute_all()
    await page.route(lambda u: "analysis=1" in u, lambda route: route.fulfill(status=500, body="down"))
    await chip("恒生指数")  # (off again: 挂单 alone)
    await until(lambda: page.evaluate("!!(ana&&ana.error&&ana.key===filterKey())"), why=await page.evaluate("[filterKey(),JSON.stringify(ana).slice(0,200)].join(' ')"))
    got = await cards()
    assert got["says"] == got["sum"] == "按筛选读取失败：HTTP 500" and not got["levels"] and not got["hours"], got
    # cleared: every record's again
    await page.unroute_all()
    await page.click("#mktfilt button")
    await quiet(page)
    got = await cards()
    assert got["levels"] and got["hours"] and not got["filter"] and "BTC 5分涨跌" in got["says"], got
    # the jumps, 按市场 folded and open
    top = lambda sel: page.evaluate("s=>Math.round(document.querySelector(s).getBoundingClientRect().top)", sel)
    for part in ("#plbox", "#phbox"):
        for fold in (True, False):
            if await page.is_visible("#mktbody") == fold:
                await page.click("#mkthd")
            await page.evaluate("scrollTo(0,document.body.scrollHeight)")
            await page.evaluate("s=>document.querySelector('#jnav a[href=\"'+s+'\"]').click()", part)

            async def there(part=part) -> bool:
                return await page.is_visible(part) and 0 <= await top(part) < 400
            await until(there, 5, f"{part} folded {fold}")
            assert await page.inner_text("#foldmkt") == "收起"
    await ctx.close()
    # not one record: 按市场 says so, as the daily summary does (it stood empty)
    whole = bot.journal_payload
    bot.journal_payload = lambda *a, **k: (lambda d: {**d, "summary": [], "analysis": {**d["analysis"], "cards_today": [], "preopen_levels_today": None, "preopen_hours_today": None}})(whole(*a, **k))
    web.cache.clear()
    ctx, page = await opened()
    got = await page.evaluate(CARDS)
    assert got == {"says": "今天还没有记录", "filter": False, "levels": False, "hours": False, "sum": "还没有交易"}, got
    await ctx.close()
    del bot.journal_payload
    web.cache.clear()
    print("markets ok")


async def the_tally(opened, quiet) -> None:
    """市场涨跌统计: read with the page once the key is there; the days typed in."""
    ctx, page = await opened(key=False, extra="localStorage.setItem('jrntally','1');")
    tally = lambda: page.evaluate("document.getElementById('tally').textContent")
    await page.wait_for_selector(".kdlg")
    await until(lambda: page.evaluate("document.getElementById('tally').textContent.startsWith('读取失败')"), why="the tally asked for without the key")
    await page.fill(".kdlg input.kin", KEY)
    await page.press(".kdlg input.kin", "Enter")
    await until(lambda: page.evaluate("!!document.querySelector('#tally .tdots')"), why="the tally read again, nothing tapped")
    lit = lambda: page.evaluate("[...document.querySelectorAll('#tallybody .tq.on')].map(b=>b.textContent)")
    assert await lit() == ["今天"], await lit()
    # (a good one is not read again with every refresh)
    asked: list = []
    page.on("request", lambda r: asked.append(r.url) if "tally=" in r.url else None)
    await page.evaluate("load()")
    await quiet(page)
    assert not asked, asked
    await page.click("#tcustd summary")
    await page.fill("#tfrom", "2026-12-07")
    await page.fill("#tto", "2026-12-07")
    await page.click("#tgo")
    assert await lit() == [], await lit()
    await until(lambda: page.evaluate("(tallyLast||{}).from==='2026-12-07'"), why=await tally())
    await page.click("#tallybody .tq[data-r=yesterday]")
    assert await lit() == ["昨天"], await lit()
    # one that failed is asked for again with the page's next read — in quiet: what stands stays till the answer is here (1.155.58: whatever it failed
    # of — one that failed for good stood till a tap, its heading at 读取中…; before that it was asked for again with 读取中… and 读取失败 in turns)
    answer = {"status": 403}
    await page.route(lambda u: "tally=" in u, lambda route: route.fulfill(status=answer["status"], content_type="application/json", body="{}"))
    await page.click("#tallybody .tq[data-r=today]")
    await until(lambda: page.evaluate("document.getElementById('tally').textContent.startsWith('读取失败')"))
    await page.evaluate("() => { const t = document.getElementById('tally'); window.words = []; new MutationObserver(() => words.push(t.textContent)).observe(t, {childList: true}) }")
    for status, n in ((403, 1), (500, 2), (500, 3)):
        answer["status"] = status
        if n == 1:
            asked.clear()
        await page.evaluate("load()")
        await quiet(page)
        await asyncio.sleep(0.2)
        assert len(asked) == n and await page.inner_text("#tallysum") == "没读到", (status, asked)
    words = await page.evaluate("words")
    assert words == ["读取失败：HTTP 403", "读取失败：HTTP 500", "读取失败：HTTP 500"], words
    await page.click("#tallybody .tq[data-r=today]")
    await until(lambda: page.evaluate("words.length===5"))
    assert (await page.evaluate("words"))[3:] == ["读取中…", "读取失败：HTTP 500"] and len(asked) == 4, await page.evaluate("words")
    # folded, a failed one is left alone till it is opened
    answer["status"] = 403
    await page.click("#tallybody .tq[data-r=today]")
    await until(lambda: page.evaluate("words.length===7"))
    await page.click("#tallyhd")
    asked.clear()
    await page.evaluate("load()")
    await quiet(page)
    assert not asked, asked
    await ctx.close()
    print("tally ok")


async def the_exports(opened) -> None:
    """An export tapped three times before its file comes: asked for once. A failed one may be asked for again at once."""
    ctx, page = await opened()
    asked, answer = [], {"status": 200}

    async def slow(route) -> None:
        asked.append(route.request.url)
        await asyncio.sleep(0.5)
        try:
            await route.fulfill(status=answer["status"], content_type="text/csv", body="a,b\n1,2\n")
        except Exception:
            pass
    await page.route(lambda u: "samples.csv" in u, lambda route: asyncio.create_task(slow(route)))

    async def tap() -> None:
        if not await page.evaluate("document.getElementById('exports').open"):
            await page.click("#exports summary")
        await page.click("#mcsv")
    files: list = []
    page.on("download", lambda d: files.append(d.suggested_filename))
    for _ in range(3):
        await tap()

    async def came() -> bool:
        return len(files) == 1
    await until(came, why="the file")
    await asyncio.sleep(0.3)
    assert len(asked) == len(files) == 1, (asked, files)
    # its file come: the button says 导出 again, and the next one (other filters picked meanwhile) is asked for at once
    word = lambda: page.text_content("#exports summary")
    assert await word() == "导出 ▾", await word()
    await tap()
    assert len(asked) == 2 and await word() == "下载准备中…", (asked, await word())
    # the eight seconds of 下载准备中 over before the file is there: still the one, and still said
    await page.evaluate("expDone(document.getElementById('mcsv'))")
    assert await word() == "下载准备中…", await word()
    await tap()
    await until(lambda: asyncio.sleep(0, len(files) == 2), why="the second file")
    await asyncio.sleep(0.3)
    assert len(asked) == 2 and len(files) == 2 and await word() == "导出 ▾", (asked, files, await word())
    # refused: the words say to tap again — it is asked for
    answer["status"] = 500
    await tap()
    await until(lambda: page.evaluate("!!document.getElementById('jtoast')&&document.getElementById('jtoast').textContent.includes('导出失败')"))
    answer["status"] = 200
    await tap()
    await asyncio.sleep(0.8)
    assert len(asked) == 4 and len(files) == 3, (asked, files)
    await ctx.close()
    print("exports ok")


async def the_dialog(opened, bot, web) -> None:
    """The key asked for, on both pages: Escape closes it wherever the focus is; Tab stays in it; nothing left listening after."""
    for path, ask in (("/journal", "askKey('需要控制口令')"), ("", "whyAsk('需要控制口令')")):
        ctx, page = await opened(path, extra="window.EventSource=undefined;")
        await page.wait_for_load_state()
        shown = lambda: page.evaluate("!!document.querySelector('.kdlg')")
        focus = lambda: page.evaluate("!!(document.activeElement&&document.activeElement.closest('.kdlg'))")
        for grey in (False, True):
            await page.evaluate(f"(()=>{{window.said='';{ask}.then(v=>{{window.said=String(v)}})}})()")
            await page.wait_for_selector(".kdlg input.kin:focus")
            if grey:
                await page.mouse.click(6, 6)
                assert await shown() and not await focus(), path
            else:
                for _ in range(5):
                    await page.keyboard.press("Tab")
                    assert await focus(), path
            await page.keyboard.press("Escape")
            await until(lambda: page.evaluate("!document.querySelector('.kdlg')"), 3, f"{path or 'the board'}, {'after a click on the grey part' if grey else 'at once'}")
            assert await page.evaluate("window.said") == "false", path  # (nothing typed: as 取消)
            assert not await page.evaluate("document.querySelector('.wrap').inert"), path
        # a click on the grey part, then Tab: back in the dialog, at its first control
        await page.evaluate(f"void({ask})")
        await page.wait_for_selector(".kdlg input.kin:focus")
        await page.mouse.click(6, 6)
        await page.keyboard.press("Tab")
        assert await focus() and await page.evaluate("document.activeElement.classList.contains('kin')"), path
        await page.click(".kdlg button:has-text('取消')")
        assert not await shown()
        # closed: the page's keys are its own again (Tab moves on, it is not held)
        held = await page.evaluate("(()=>{const e=new KeyboardEvent('keydown',{key:'Tab',bubbles:true,cancelable:true});document.body.dispatchEvent(e);return e.defaultPrevented})()")
        assert not held, path
        await ctx.close()
    print("dialog ok")


async def run() -> None:
    the_line()
    the_colours()
    await the_pages()


if __name__ == "__main__":
    asyncio.run(run())
    print("PAGE_SHOWS_OK")
