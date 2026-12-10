"""1.155.19 — 预挂按价格档位 with a market picker beside its heading (the owner, 12-10, of the review page: "预挂按价格档位 / 旁边加一个
可以自定义市场选择的"). The table counts the cards picked alone (preopen.levels_between's pick); it lists the span's cards for the
picker (level_cards: the control page's chip names in its order, the quick picks' groups, the records and the settled ones — the
archive's records by card too); a record kept without a key is its card's by name (level_card); journal.json?levels=1 answers
for the cards picked, known keys alone (level_pick), kept by the span and the pick; and on the page the picker picks, says what
the table counts, keeps the pick in the browser and reads the picked cards' table. Offline; the page's part in Chromium when
Playwright is there.

Run: python tests/test_level_pick.py
"""
import asyncio
import datetime as dt
import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import preopen as P  # noqa: E402

BJ = lambda mo, d, h, mi=0: int(dt.datetime(2026, mo, d, h, mi, tzinfo=m.BEIJING).timestamp() * 1000)
NOW = BJ(12, 9, 12)
TOKEN = "t" * 24
CARDS = {r.key: r for r in m.preopen_cards()}
_head = (ROOT / "tests" / "test_trading.py").read_text(encoding="utf-8").split("\nasync def run():")[0]
TRADING: dict = {"__file__": str(ROOT / "tests" / "test_trading.py")}
exec(compile(_head, "test_trading_head", "exec"), TRADING)  # its fakes (make_bot …) without its suites — at import: its head runs a loop of its own


def rec(key: str, start: int, up: float, down: float, result: str, price: float = 0.47, size: float = 30, keyless: bool = False) -> dict:
    """A finished pre-open record of ``key``'s window starting at ``start``: ``up`` / ``down`` shares filled, the result (""
    with no fill: withdrawn)."""
    rolling = CARDS[key]
    pay = P.RESULT_PAY[result] if result else None
    orders = {side: {"state": "final", "filled": float(f), "index_set": 1 + (side == "up")} for side, f in (("up", up), ("down", down))}
    r = {"key": key, "slug": rolling.slug_of(start), "name": rolling.window_spec(start).name, "price": str(price), "shares": str(size),
         "start_ms": start, "end_ms": rolling.end_of(start), "created_ms": start - 3_600_000, "phase": "closed", "accounted": True,
         "result": result, "pnl": round((pay - price) * up + ((1 - pay) - price) * down, 6) if result else 0.0, "attempt": 0, "orders": orders}
    if keyless:
        del r["key"]
    return r


DAY = "2026-12-08"
ROWS = [rec("BTC-5M", BJ(12, 8, 10), 30, 0, "up"),           # BTC 5分: Up 30 at 47¢ won: +$15.90
        rec("BTC-5M", BJ(12, 8, 10, 5), 0, 0, ""),            # ...and a quote that filled nothing
        rec("NVDA-15M", BJ(12, 8, 11), 0, 30, "up"),          # 英伟达: Down 30 at 47¢ lost: −$14.10
        rec("XAU-15M", BJ(12, 8, 12), 30, 30, "down")]        # 黄金: both sides, a pair: +$1.80


def table_and_cards() -> None:
    whole = P.levels_between(ROWS, DAY, DAY)
    assert round(whole["pnl"], 2) == 3.6 and whole["settled"] == 3, whole
    assert "pick" not in whole and "archived" not in whole and "archive_left" not in whole
    # the picker's cards: the control page's chip names, in its order (BTC 5分, then 黄金, then 英伟达), with their groups and counts
    assert whole["cards"] == [{"key": "BTC-5M", "label": "BTC 5分", "group": "crypto", "records": 2, "settled": 1},
                              {"key": "XAU-15M", "label": "黄金", "group": "other", "records": 1, "settled": 1},
                              {"key": "NVDA-15M", "label": "英伟达", "group": "us", "records": 1, "settled": 1}], whole["cards"]
    # one card: its records alone, the card list as it was (every card of the span: the picker's)
    nvda = P.levels_between(ROWS, DAY, DAY, pick=("NVDA-15M",))
    assert round(nvda["pnl"], 2) == -14.1 and nvda["settled"] == 1 and nvda["cards"] == whole["cards"], nvda
    assert (nvda["pick"], nvda["archived"], nvda["archive_left"]) == (["NVDA-15M"], False, False), nvda
    assert [x["records"] for x in nvda["levels"]] == [1] and nvda["levels"][0]["pnl"] == -14.1, nvda["levels"]
    two = P.levels_between(ROWS, DAY, DAY, pick=("BTC-5M", "XAU-15M"))
    assert round(two["pnl"], 2) == 17.7 and two["levels"][0]["records"] == 3, two
    # a pick of a card with nothing in the span: an empty table, the cards still listed
    none = P.levels_between(ROWS, DAY, DAY, pick=("ETH-5M",))
    assert none["levels"] == [] and none["pnl"] == 0 and none["cards"] == whole["cards"], none
    # a record kept without a key is its card's by name (level_card), counted under the key and picked with it
    old = rec("NVDA-15M", BJ(12, 8, 11, 15), 30, 0, "up", keyless=True)
    with_old = P.levels_between(ROWS + [old], DAY, DAY, pick=("NVDA-15M",))
    assert with_old["settled"] == 2 and round(with_old["pnl"], 2) == 1.8, with_old
    assert [c for c in with_old["cards"] if c["key"] == "NVDA-15M"][0]["records"] == 2, with_old["cards"]
    assert P.level_card(P.quote_of(old)) == "NVDA-15M" and P.level_card({"key": "", "card": "退市的卡 15分涨跌"}) == "退市的卡 15分涨跌"
    print("TABLE_AND_CARDS_OK")


def archive_share() -> None:
    """The archive keeps a level's counts by date alone: under a pick they are left out (archive_left says so when the span has
    some), and the card list counts the archived records by card (their cdate lines) all the same."""
    older = [rec("XAU-15M", BJ(12, 1, h), 0, 0, "") for h in (10, 11, 12)]  # 12-01: three 黄金 quotes that filled nothing
    rows = ROWS + older
    wide = P.levels_between(rows, "2026-12-01", DAY)
    with tempfile.TemporaryDirectory() as folder:
        led = P.Ledger(str(pathlib.Path(folder) / "x.preopen.sqlite3"))
        for row in rows:
            led.save(row)
        later = BJ(12, 9, 12)
        assert led.archive_old(later) == 3
        working = list(led.rows.values())
        share = P.archive_share(led, working)
        assert share.fits(later)
        assert P.levels_between(working, "2026-12-01", DAY, share) == wide  # every card: as before, the card list too
        xau = [c for c in wide["cards"] if c["key"] == "XAU-15M"][0]
        assert (xau["records"], xau["settled"]) == (4, 1), xau
        picked = P.levels_between(working, "2026-12-01", DAY, share, pick=("XAU-15M",))
        assert picked["archive_left"] is True and picked["archived"] is False and picked["cards"] == wide["cards"], picked
        assert [x["records"] for x in picked["levels"]] == [1], "the archived three left out under a pick"
        assert P.levels_between(working, DAY, DAY, share, pick=("XAU-15M",))["archive_left"] is False, "no archived day in the span"
        led.close()
    print("ARCHIVE_SHARE_OK")


def the_request() -> None:
    assert m.level_pick("NVDA-15M, BTC-5M,bogus,BTC-5M,,黄金 15分涨跌") == ("BTC-5M", "NVDA-15M")  # known keys alone, once, sorted
    assert m.level_pick("") == () and m.level_pick("x" * 5000) == ()
    assert len(m.level_pick(",".join(CARDS))) == min(len(CARDS), m.LEVEL_PICK_MAX)
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}),
                m.Store(":memory:"), FM(NOW), None)
    bot.sim_markets = lambda now: []
    asked = []

    def levels(first, last, since_ms=0, week="", pick=()):
        asked.append((first, last, tuple(pick)))
        return P.levels_between(ROWS, first, last, pick=pick)
    bot.preopen_levels = levels
    web = m.WebServer(bot, 0, TOKEN)
    status, ctype, body = web.journal_json("levels=1&range=7d&cards=NVDA-15M,bogus")
    data = json.loads(body)
    assert status == 200 and ctype.startswith("application/json"), (status, ctype)
    assert data["pick"] == ["NVDA-15M"] and data["preopen_levels"]["pick"] == ["NVDA-15M"] and round(data["preopen_levels"]["pnl"], 2) == -14.1, data
    assert data["label"] and data["from"] == "2026-12-03" and data["to"] == "2026-12-09", data
    assert asked == [("2026-12-03", "2026-12-09", ("NVDA-15M",))], asked
    # kept by the span and the pick as read: other words for the same pick are no new build
    web.journal_json("levels=1&range=7d&cards=bogus,NVDA-15M,NVDA-15M")
    assert len(asked) == 1, asked
    web.journal_json("levels=1&range=7d&cards=BTC-5M")
    assert asked[-1] == ("2026-12-03", "2026-12-09", ("BTC-5M",)), asked
    # today, and a pick of none: every card's
    data = json.loads(web.journal_json("levels=1&range=today")[2])
    assert data["pick"] == [] and data["preopen_levels"]["settled"] == 0 and asked[-1] == ("2026-12-09", "2026-12-09", ()), data
    print("THE_REQUEST_OK")


def the_live_bot() -> None:
    """The real trader's own (LiveBot.preopen_levels): the pick passed to the table, the records read off the mode's file."""
    with tempfile.TemporaryDirectory() as folder:
        path = str(pathlib.Path(folder) / "x.preopen.sqlite3")
        led = P.Ledger(path)
        for row in ROWS:
            led.save(row)
        led.close()
        bot = TRADING["make_bot"](PREOPEN_DB=path)
        assert bot.preopen is None
        whole = bot.preopen_levels(DAY, DAY)
        nvda = bot.preopen_levels(DAY, DAY, 0, "", ("NVDA-15M",))
        assert round(whole["pnl"], 2) == 3.6 and round(nvda["pnl"], 2) == -14.1 and nvda["pick"] == ["NVDA-15M"], (whole, nvda)
        assert [c["key"] for c in nvda["cards"]] == ["BTC-5M", "XAU-15M", "NVDA-15M"], nvda["cards"]
    print("THE_LIVE_BOT_OK")


class FM:
    def __init__(self, now: int):
        self.now, self.config = now, None

    def now_ms(self) -> int:
        return self.now


async def the_page() -> None:
    """The picker on the page (Chromium at a phone's width): the button beside the heading, the chips on a tap, a card picked —
    the table read for it and said so — the pick kept through a reload, 全部 back to every card."""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"]
                   if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return
    bot = m.Bot(m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off"}),
                m.Store(":memory:"), FM(NOW), None)
    bot.sim_markets = lambda now: []
    # one model-trader record on 12-08: the daily summary draws 按市场 (and this block under it) only over some record
    opened = BJ(12, 8, 9)
    trade = {"market": "sse-12-08", "slug": "sse-12-08", "market_id": "", "item": "上证指数 12-08", "kind": "close", "key": "SSE", "side": "up",
             "label": "吃涨", "maker": False, "fair": 0.55, "signal": 0.08, "opened": opened, "settle": {}, "price": 0.47, "shares": 100.0,
             "order": 100.0, "edge": 0.08, "version": {"code": m.VERSION}, "status": "settled", "fills": [{"at": opened + 1000, "shares": 100.0, "fair": 0.55}],
             "revisions": [], "filled": opened + 1000, "fill_fair": 0.55, "payout": 1.0, "settled": opened + 3_600_000}
    bot.store.put_many([("sim:sse-12-08|up|吃", trade)])
    reads = []
    rows = ROWS + [rec("QQQ-15M", BJ(12, 8, 14), 0, 0, "")]  # a second US card (a quote that filled nothing): 美股 is two cards

    def levels(first, last, since_ms=0, week="", pick=()):
        reads.append(tuple(pick))
        return P.levels_between(rows, first, last, pick=pick)
    bot.preopen_levels = levels
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    url = f"http://127.0.0.1:{port}/p/{TOKEN}/journal"
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
            page = await browser.new_page(viewport={"width": 390, "height": 900}, has_touch=True)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(url)
            await page.click("#cbar [data-r='7d']")
            await page.wait_for_selector("#plbox:not([hidden]) #p-levels .tbl")
            assert await page.inner_text("#plpk") == "市场：全部 ▾" and await page.is_hidden("#plchips")
            assert "+$3.60" in await page.inner_text("#plbox"), await page.inner_text("#plbox")
            # the button is beside the heading, in it
            assert await page.evaluate("document.getElementById('plpk').parentElement.tagName") == "H3"
            await page.click("#plpk")
            await page.wait_for_selector("#plchips:not([hidden]) .chip")
            chips = [c.strip() for c in await page.locator("#plchips .chip").all_inner_texts()]
            assert chips == ["全部", "加密", "美股", "其他", "BTC 5分1", "黄金1", "英伟达1", "纳指ETF0"], chips
            assert await page.inner_text("#plpk") == "市场：全部 ▴"
            assert await page.get_attribute("#plchips .chip:first-child", "aria-pressed") == "true"
            # a phone: the chips one row that scrolls sideways, never wider than the page
            assert await page.evaluate("getComputedStyle(document.getElementById('plchips')).flexWrap") == "nowrap"
            assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
            # 英伟达 alone: the table read for it, and said
            await page.locator("#plchips .chip", has_text="英伟达").click()
            await page.wait_for_selector("#p-levels p:has-text('只算选中的 1 张卡')")
            await page.wait_for_selector("#p-levels .tbl")
            txt = await page.inner_text("#plbox")
            assert await page.inner_text("#plpk") == "市场：英伟达 ▴" and "−$14.10" in txt and "+$3.60" not in txt, txt
            assert ("NVDA-15M",) in reads and await page.evaluate("localStorage.getItem('jrnplpick')") == '["NVDA-15M"]'
            assert await page.get_attribute("#plchips .chip:has-text('美股')", "aria-pressed") == "false"
            # 美股 at a tap: the span's US cards, named so on the button
            await page.locator("#plchips .chip", has_text="美股").click()
            await page.wait_for_selector("#p-levels p:has-text('只算选中的 2 张卡')")
            assert await page.inner_text("#plpk") == "市场：美股（2 张） ▴", await page.inner_text("#plpk")
            assert await page.get_attribute("#plchips .chip:has-text('美股')", "aria-pressed") == "true" and "−$14.10" in await page.inner_text("#plbox")
            # kept in this browser: the page opened again counts the US cards alone
            await page.reload()
            await page.click("#cbar [data-r='7d']")
            await page.wait_for_selector("#p-levels p:has-text('只算选中的 2 张卡')")
            assert await page.inner_text("#plpk") == "市场：美股（2 张） ▾" and await page.is_hidden("#plchips")
            # a third card, then 全部: every card again (no read of its own: the 按市场 answer's table)
            await page.click("#plpk")
            await page.locator("#plchips .chip", has_text="黄金").click()
            await page.wait_for_selector("#p-levels p:has-text('只算选中的 3 张卡')")
            assert await page.inner_text("#plpk") == "市场：黄金、英伟达 等 3 张 ▴", await page.inner_text("#plpk")
            n = len(reads)
            await page.locator("#plchips .chip", has_text="全部").click()
            await page.wait_for_selector("#p-levels:not(:has-text('只算选中的'))")
            assert "+$3.60" in await page.inner_text("#plbox") and await page.inner_text("#plpk") == "市场：全部 ▴"
            assert len(reads) == n and await page.evaluate("localStorage.getItem('jrnplpick')") == "[]"
            assert not errors, errors
            await browser.close()
    finally:
        await web.stop()
    print("THE_PAGE_OK")


async def run() -> None:
    table_and_cards()
    archive_share()
    the_request()
    the_live_bot()
    await the_page()


if __name__ == "__main__":
    asyncio.run(run())
    print("LEVEL_PICK_OK")
