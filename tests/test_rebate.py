"""1.155.20 — the pre-open mode's maker rebate estimate (the owner, 12-10: "加上个返佣预估"). Predict pays the maker of a fill on an
up/down market 25% of the fee its taker paid, in the fill's own transaction (docs.predict.fun, Maker Rebates); a taker pays
rate × min(p, 1 − p) a share. The review counts it off its records (preopen.maker_rebate, at the rate the order was signed with,
200 bps where it says none): on every line beside the P&L, never in it — the review's lines over the settled fills, a window's and
a record's over every fill, /preopen's day line; and on the page: the section's line, the summary tables' column, 按价格档位's line
and column, the start hours' column. Offline; the page's part in Chromium when Playwright is there.

Run: python tests/test_rebate.py
"""
import asyncio
import datetime as dt
import os
import pathlib
import sys
import tempfile
from types import SimpleNamespace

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
DAY = "2026-12-08"
near = lambda a, b: abs(a - b) < 1e-9


def rec(key: str, start: int, up: float, down: float, result: str, price: float = 0.47, bps: int | None = None, accounted: bool = True) -> dict:
    """A pre-open record of ``key``'s window starting at ``start``: ``up`` / ``down`` shares filled at ``price``, its orders signed
    at ``bps`` (none said: None), the result ("" unsettled or withdrawn)."""
    rolling = CARDS[key]
    pay = P.RESULT_PAY[result] if result else None
    body = {"body": {"data": {"order": {"feeRateBps": str(bps)}}}} if bps is not None else {}
    orders = {side: {"state": "final", "filled": float(f), "index_set": 1 + (side == "up"), **body} for side, f in (("up", up), ("down", down))}
    return {"key": key, "slug": rolling.slug_of(start), "name": rolling.window_spec(start).name, "price": str(price), "shares": "30",
            "start_ms": start, "end_ms": rolling.end_of(start), "created_ms": start - 3_600_000, "phase": "closed", "accounted": accounted,
            "accounted_day": DAY if accounted else None, "result": result,
            "pnl": round((pay - price) * up + ((1 - pay) - price) * down, 6) if result and accounted else 0.0, "attempt": 0, "orders": orders}


ROWS = [rec("BTC-5M", BJ(12, 8, 10), 30, 0, "up", 0.49, 200),           # 30 × 0.25 × 2% × 49¢ = 0.0735
        rec("BTC-5M", BJ(12, 8, 10, 5), 30, 30, "down"),               # 60 at 47¢, no rate said (200): 0.141
        rec("NVDA-15M", BJ(12, 8, 11), 0, 100, "up", 0.43, 100),        # a 1% market: 100 × 0.25 × 1% × 43¢ = 0.1075
        rec("BTC-5M", BJ(12, 8, 10, 10), 30, 0, "", 0.48, 200, False),  # filled, not settled: 0.072 — a window's, not a line's
        rec("BTC-5M", BJ(12, 8, 10, 15), 0, 0, "")]                     # withdrawn: none
SETTLED = 0.0735 + 0.141 + 0.1075


def the_rule() -> None:
    assert P.MAKER_REBATE_SHARE == 0.25 and P.REBATE_FEE_BPS == 200
    assert near(P.maker_rebate(0.47, 100, 200), 0.235) and near(P.maker_rebate(0.49, 30, 200), 0.0735)
    assert near(P.maker_rebate(0.55, 100, 200), 0.225), "the smaller price of the two sides: the taker bought ours or the other at 45¢"
    assert near(P.maker_rebate(0.43, 100, 100), 0.1075) and P.maker_rebate(0.47, 0, 200) == 0.0 and P.maker_rebate(0.47, -5, 200) == 0.0
    say = lambda v: {"body": {"data": {"order": {"feeRateBps": v}}}}
    assert P.order_fee_bps(say("100")) == 100 and P.order_fee_bps(say(0)) == 0
    assert P.order_fee_bps({}) == P.order_fee_bps(None) == P.order_fee_bps(say("x")) == P.order_fee_bps(say(None)) == 200
    assert P.order_fee_bps(say("5000")) == 200 and P.order_fee_bps(say("-1")) == 200, "past what the exchange takes: not the market's"
    # a record's, both sides at its own rate, and without its whole quote (pair_rebate)
    q = P.quote_of(ROWS[1])
    assert near(q["rebate"], 0.141) and near(q["side_rebate"]["up"], 0.0705) and near(q["side_rebate"]["down"], 0.0705), q
    assert [round(P.pair_rebate(r), 6) for r in ROWS] == [round(P.quote_of(r)["rebate"], 6) for r in ROWS] == [0.0735, 0.141, 0.1075, 0.072, 0.0]
    print("THE_RULE_OK")


def the_lines() -> None:
    """The review's lines: the settled fills' rebate beside their P&L (a fill waiting for its result is in a window's alone)."""
    total = P.review_summary("全部", [P.quote_of(r) for r in ROWS])
    assert near(total["rebate"], round(SETTLED, 4)) and total["pending"] == 1, total
    up, down = (P.review_side(n, s, [P.quote_of(r) for r in ROWS]) for n, s in (("涨", "up"), ("跌", "down")))
    assert near(up["rebate"], round(0.0735 + 0.0705, 4)) and near(down["rebate"], round(0.0705 + 0.1075, 4)), (up, down)
    review = P.review(ROWS, NOW)
    assert near(review["total"]["rebate"], total["rebate"])
    cards = {c["name"]: c["rebate"] for c in review["cards"]}
    assert near(cards["BTC 5分涨跌"], 0.2145) and near(cards["英伟达 15分涨跌"], 0.1075), cards
    levels = {(lv["price"], lv["size"]): lv["rebate"] for lv in review["levels"]}
    assert near(levels[(0.49, 30.0)], 0.0735) and near(levels[(0.47, 30.0)], 0.141) and near(levels[(0.48, 30.0)], 0.0), levels
    assert sum(d["rebate"] for d in review["days"]) == total["rebate"] and all("rebate" in h for h in review["hours"] + review["weekly"])
    # 预挂按价格档位 over the days, and its picked cards
    span = P.levels_between(ROWS, DAY, DAY)
    assert near(span["rebate"], total["rebate"]) and near(sum(lv["rebate"] for lv in span["levels"]), total["rebate"]), span
    assert near(P.levels_between(ROWS, DAY, DAY, pick=("NVDA-15M",))["rebate"], 0.1075)
    # a window's, over every fill (settled or not), and the export's detail lines
    wins = {w["window"]: w for w in P.window_lines([P.quote_of(r) for r in ROWS])}
    assert [round(w["rebate"], 4) for w in sorted(wins.values(), key=lambda w: w["start_ms"])] == [0.0735, 0.141, 0.072, 0.0, 0.1075], wins
    assert near(P.detail_line("x", [P.quote_of(r) for r in ROWS])["rebate"], total["rebate"])
    assert near(P.hours_between(ROWS, DAY, DAY)[0]["rebate"] + sum(h["rebate"] for h in P.hours_between(ROWS, DAY, DAY)[1:]), total["rebate"])
    # 周末数据: each line its weekend's — the weekend's own, its cards' and stretches' (their figures picked by name: brief)
    sat = [rec("BTC-5M", BJ(12, 5, 10), 30, 0, "up", 0.49, 200), rec("BTC-15M", BJ(12, 5, 22), 0, 30, "down", 0.47)]  # 12-05: a Saturday
    wk = P.weekend_review(ROWS + sat, "2026-12-01", DAY)
    week = wk["weekends"][0]
    assert near(week["rebate"], 0.0735 + 0.0705) and [round(c["rebate"], 4) for c in week["cards"]] == [0.0705, 0.0735], week["cards"]
    assert near(sum(s["rebate"] for s in week["slots"]), 0.144) and all("rebate" in s for s in wk["slots"] + wk["hours"] + wk["compare"]), week["slots"]
    assert near(wk["compare"][0]["rebate"], 0.144) and near(wk["compare"][1]["rebate"], 0.2145), wk["compare"]  # (crypto alone: not 英伟达's)
    print("THE_LINES_OK")


def the_archive() -> None:
    """Records moved to the archive (finished, nothing filled) take no rebate with them: every line as before."""
    older = [rec("BTC-5M", BJ(12, 1, h), 0, 0, "") for h in (10, 11, 12)]
    rows = ROWS[:3] + ROWS[4:] + older  # (the unsettled one left out: the archive takes finished records)
    with tempfile.TemporaryDirectory() as folder:
        led = P.Ledger(str(pathlib.Path(folder) / "x.preopen.sqlite3"))
        for row in rows:
            led.save(row)
        later = BJ(12, 9, 12)
        assert led.archive_old(later) >= 3
        working = list(led.rows.values())
        share = P.archive_share(led, working)
        whole, kept = P.review(rows, later), P.review(working, later, share)
        assert kept["total"]["rebate"] == whole["total"]["rebate"] and [d["rebate"] for d in kept["days"]] == [d["rebate"] for d in whole["days"]], (kept["total"], whole["total"])
        assert P.levels_between(working, "2026-12-01", DAY, share)["rebate"] == P.levels_between(rows, "2026-12-01", DAY)["rebate"]
        led.close()
    print("THE_ARCHIVE_OK")


def a_pnl_of_nothing() -> None:
    """1.155.46 (the tenth outside review, P3-001): two sides filled to a P&L of exactly nothing — 24 and 26 at 48¢, the 24's side won:
    $24.00 paid, $24.00 back — still earn their rebate. The day's figure left it out (it walked the records with a P&L), the review
    page had it. The loss stop's sums are what they were."""
    even = {**rec("BTC-5M", BJ(12, 8, 9), 24, 26, "up", 0.48, 200)}
    assert even["pnl"] == 0.0 and near(P.pair_rebate(even), 50 * 0.25 * 0.02 * 0.48)  # $0.12
    gone, unsettled = rec("BTC-5M", BJ(12, 8, 9, 5), 0, 0, ""), rec("BTC-5M", BJ(12, 8, 9, 10), 24, 26, "", 0.48, 200, False)
    other = {**rec("NVDA-15M", BJ(12, 8, 9, 15), 24, 26, "up", 0.48, 200), "accounted_day": "2026-12-07"}
    with tempfile.TemporaryDirectory() as folder:
        led = P.Ledger(str(pathlib.Path(folder) / "x.preopen.sqlite3"))
        for row in (even, gone, unsettled, other):
            led.save(row)
        assert near(led.day_rebate(DAY), 0.12) and near(led.day_rebate("2026-12-07"), 0.12) and led.day_rebate("2026-12-06") == 0.0
        assert near(P.review([even, gone, unsettled], NOW)["total"]["rebate"], 0.12), "the review page's figure"
        assert led.day_pnl(DAY) == 0 and led.day_pnl_by_card(DAY) == {} and not led.scored, "the stop's sums: no record of the day has a P&L"
        for row in ROWS:
            led.save(row)
        assert near(led.day_rebate(DAY), SETTLED + 0.12) and near(led.day_pnl(DAY), sum(float(r["pnl"]) for r in ROWS if r["accounted"]))
        # a fill written onto a record already settled counts from the moment it is known, its record saved or not (note_filled)
        led.save(late := rec("BTC-5M", BJ(12, 8, 9, 20), 0, 0, "up", 0.48, 200))
        before = led.day_rebate(DAY)
        late["orders"]["up"]["filled"] = 100.0
        led.note_filled(late)
        assert near(led.day_rebate(DAY) - before, 100 * 0.25 * 0.02 * 0.48)
        led.close()
        again = P.Ledger(str(pathlib.Path(folder) / "x.preopen.sqlite3"))  # a restart: the index is made from the file
        assert near(again.day_rebate(DAY), before)
        again.rows["by-hand"] = {**even, "slug": "by-hand"}  # (put in past the class: the indexes are made again)
        assert near(again.day_rebate(DAY), before + 0.12)
        again.close()
    print("A_PNL_OF_NOTHING_OK")


def the_day_line() -> None:
    """/preopen's stop line: today's settled P&L, the rebate on the same records beside it (the stop is the trades' own loss)."""
    with tempfile.TemporaryDirectory() as folder:
        led = P.Ledger(str(pathlib.Path(folder) / "x.preopen.sqlite3"))
        for row in ROWS:
            led.save(row)
        assert near(led.day_rebate(DAY), SETTLED) and led.day_rebate("2026-12-07") == 0.0
        assert near(led.day_pnl(DAY), sum(float(r["pnl"]) for r in ROWS if r["accounted"]))
        noon = BJ(12, 8, 12)
        fake = SimpleNamespace(loss_line=lambda: 50.0, owner=SimpleNamespace(config=SimpleNamespace(live_max_daily_loss_usd=0)),
                               daily_pnl=lambda: led.day_pnl(DAY), loss_stop=lambda pnl: "", ledger=led, now=lambda: noon)
        text = P.Controller.loss_text(fake)
        assert "预挂今日已结算" in text and "（另有挂单返佣预估 +$0.32）" in text and "预挂当日止损线 $50" in text, text
        fake.now = lambda: BJ(12, 9, 12)  # the next day: nothing settled yet, nothing said of a rebate
        assert "返佣" not in P.Controller.loss_text(fake)
        led.close()
    print("THE_DAY_LINE_OK")


class FM:
    def __init__(self, now: int):
        self.now, self.config = now, None

    def now_ms(self) -> int:
        return self.now


async def the_page() -> None:
    """The review page at a phone's width: the section's 返佣预估 line, the column in its tables, 按价格档位's line and column (with a
    share's worth), the start hours' column."""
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
    opened = BJ(12, 8, 9)  # one model-trader record: the daily summary draws 按市场 (and the blocks under it) only over some record
    trade = {"market": "sse-12-08", "slug": "sse-12-08", "market_id": "", "item": "上证指数 12-08", "kind": "close", "key": "SSE", "side": "up",
             "label": "吃涨", "maker": False, "fair": 0.55, "signal": 0.08, "opened": opened, "settle": {}, "price": 0.47, "shares": 100.0,
             "order": 100.0, "edge": 0.08, "version": {"code": m.VERSION}, "status": "settled", "fills": [{"at": opened + 1000, "shares": 100.0, "fair": 0.55}],
             "revisions": [], "filled": opened + 1000, "fill_fair": 0.55, "payout": 1.0, "settled": opened + 3_600_000}
    bot.store.put_many([("sim:sse-12-08|up|吃", trade)])
    bot.preopen_review = lambda: P.review(ROWS, NOW)
    bot.preopen_levels = lambda first, last, since_ms=0, week="", pick=(): P.levels_between(ROWS, first, last, pick=pick)
    bot.preopen_hours = lambda first, last, since_ms=0, week="": P.hours_between(ROWS, first, last)
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
            page = await browser.new_page(viewport={"width": 390, "height": 900}, has_touch=True)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            await page.goto(f"http://127.0.0.1:{port}/p/{TOKEN}/journal")
            # the section (in 复盘分析, folded: opened as the owner does — 展开, then 开盘前预挂): 返佣预估 under 已结算, with the two together
            await page.click("#foldana")
            await page.wait_for_selector("#h-preopen:not([hidden])")
            await page.click("#h-preopen > summary")
            await page.wait_for_selector("#a-preopen dt:has-text('返佣预估')")
            line = await page.inner_text("#a-preopen dt:has-text('返佣预估') + dd")
            pnl = sum(float(r["pnl"]) for r in ROWS if r["accounted"])
            assert line.startswith("+$0.32") and "盈亏 + 返佣 " + m_money(pnl + SETTLED) in line, (line, pnl)
            heads = await page.locator("#a-preopen table").first.locator("th").all_inner_texts()
            assert heads[:3] == ["分组", "盈亏", "返佣预估"], heads  # (right after the P&L on a phone: the table's first columns)
            sides = await page.evaluate("""() => {const h=[...document.querySelectorAll('#a-preopen .sub')].find(x=>x.textContent.startsWith('按方向'));
                const t=h&&h.nextElementSibling&&h.nextElementSibling.querySelector('table');if(!t)return null;
                const i=[...t.rows[0].cells].map(c=>c.textContent).indexOf('返佣预估');
                return [...t.rows].slice(1).map(r=>[r.cells[0].textContent,i<0?null:r.cells[i].textContent])}""")
            assert sides == [["涨", "+$0.14"], ["跌", "+$0.18"]], sides  # (each side's settled fills: 0.0735 + 0.0705, 0.0705 + 0.1075)
            # 按价格档位 over 7 days: its line and its column — the 49¢ level's 0.0735 on 30 shares, 0.245¢ a share
            await page.click("#cbar [data-r='7d']")
            await page.wait_for_selector("#plbox:not([hidden]) #p-levels .tbl")
            box = await page.inner_text("#plbox")
            assert "返佣预估" in box and "+$0.32 · 盈亏 + 返佣" in box, box
            lheads = await page.locator("#p-levels th").all_inner_texts()
            assert "返佣预估" in lheads, lheads
            col = lheads.index("返佣预估")
            cells = {(await r.locator("td").first.inner_text()): await r.locator("td").nth(col).inner_text() for r in await page.locator("#p-levels tr").all() if await r.locator("td").count()}
            assert cells["49¢×30"] == "+$0.07（每份 +0.2¢）" and cells["48¢×30"] == "—", cells  # (the 48¢ fill not settled yet)
            # the start hours' table
            await page.wait_for_selector("#phbox:not([hidden]) #p-hours .tbl")
            assert "返佣预估" in await page.locator("#p-hours th").all_inner_texts()
            assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), "the page no wider than the phone"
            assert not errors, errors
            await browser.close()
    finally:
        await web.stop()
    print("THE_PAGE_OK")


def m_money(x: float) -> str:
    """The page's money (main's JS money): +$1.23 / −$1.23."""
    c = round(x * 100) / 100
    return ("+$" if c >= 0 else "−$") + f"{abs(c):,.2f}"


async def run() -> None:
    the_rule()
    the_lines()
    the_archive()
    a_pnl_of_nothing()
    the_day_line()
    await the_page()


if __name__ == "__main__":
    asyncio.run(run())
    print("REBATE_OK")
