"""1.155.42 — 被拦下的机会 (the review page's fold, summary.csv): a refused taker buy and a refused resting bid apart.

The owner's summary of 12-23 read 被拦下的机会 +$2,507.74 over 34 settled rows, "按 300 份算": every refused buy booked as SIM_SHARES
bought at its price. 28 of the 34 were resting bids — a 2¢ bid on the side that then won, noted as the market closed, was 300
shares bought at 2¢ (+$294.00) — and the 6 takers' rows together +$159: the total said the caps were costing $2,500 a week.

- a refused taker buy: its quote was there, at its cost, for the shares it showed — the block keeps them from now on (sim_take:
  q["got"]), and its P&L is (payout − cost) × those; a block of before 1.155.42 has none and is figured on SIM_SHARES, counted
  ("unsized") and said;
- a refused resting bid: it buys only what someone sells into it, and nothing kept says how much — listed with its result, its
  P&L what SIM_SHARES filled in full would have made, summed apart and said to be a bound; never in the total;
- the page's fold, the head line of 复盘分析 and summary.csv's lines say which is which.

Run: python tests/test_blocked.py — the browser part needs Python Playwright and Chromium, skipped without.
"""
import asyncio
import csv
import datetime as dt
import io
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import offline  # noqa: F401,E402  (blocks real HTTP, except to 127.0.0.1)
import main as m  # noqa: E402
import test_audit6_pages as A6  # noqa: E402

D = m.D
TOKEN, KEY = A6.TOKEN, A6.KEY
NOW = A6.bj(12, 23, 10, 0)
END = A6.bj(12, 31, 12, 0)
near = lambda a, b: abs(a - b) < 1e-9

settled = lambda market, label, payout: {"market": market, "label": label, "status": "settled", "payout": payout}
TRADES = [settled("m-hsi", "吃涨", 1.0), settled("m-cxmt", "挂跌", 0.0), settled("m-kospi", "吃涨", 0.5), settled("m-hsi", "挂跌", 0.0),
          {"market": "m-open", "label": "吃涨", "status": "filled", "payout": None}]
BLOCKS = [  # (newest first, as Bot.sim_blocks gives them)
    {"at": 7, "market": "m-hsi", "item": "恒生指数", "label": "吃跌", "price": 0.092, "why": "组上限", "shares": 50.0},   # 涨 won: (0 − 0.092) × 50
    {"at": 6, "market": "m-hsi", "item": "恒生指数", "label": "吃涨", "price": 0.765, "why": "单边上限"},                 # no shares kept: (1 − 0.765) × 300
    {"at": 5, "market": "m-cxmt", "item": "长鑫 CXMT", "label": "挂涨", "price": 0.02, "why": "组上限", "shares": 12.0},  # a bid, 涨 won: 300 at 2¢ in full
    {"at": 4, "market": "m-cxmt", "item": "长鑫 CXMT", "label": "挂跌", "price": 0.01, "why": "组上限"},                  # a bid, lost
    {"at": 3, "market": "m-kospi", "item": "KOSPI", "label": "吃跌", "price": 0.40, "why": "组上限", "shares": 20.0},     # 50/50: (0.5 − 0.40) × 20
    {"at": 2, "market": "m-open", "item": "上证指数", "label": "吃涨", "price": 0.30, "why": "组上限", "shares": 9.0},    # no result yet
    {"at": 1, "market": "m-none", "item": "SHEIN 希音", "label": "挂涨", "price": 0.03, "why": "组上限"}]                 # no record on its market


def the_outcomes() -> dict:
    out = m.sim_blocked_outcomes(BLOCKS, TRADES, 300)
    assert (out["n"], out["settled"], out["shares"], out["wins"], out["losses"], out["ties"]) == (7, 5, 300, 2, 2, 1), out
    rows = [(r["label"], r["maker"], r["shares"], r["sized"], round(r["pnl"], 4), r["payout"]) for r in out["rows"]]
    assert rows == [("吃跌", False, 50.0, True, -4.6, 0.0), ("吃涨", False, 300, False, 70.5, 1.0), ("挂涨", True, 300, False, 294.0, 1.0),
                    ("挂跌", True, 300, False, -3.0, 0.0), ("吃跌", False, 20.0, True, 2.0, 0.5)], rows
    tk, bm = out["taker"], out["maker"]
    assert (tk["n"], tk["settled"], tk["wins"], tk["losses"], tk["ties"], tk["unsized"]) == (4, 3, 1, 1, 1, 1) and near(tk["pnl"], 67.9), tk
    assert (bm["n"], bm["settled"], bm["wins"], bm["losses"], bm["ties"]) == (3, 2, 1, 1, 0) and near(bm["pnl"], 291.0) and "unsized" not in bm, bm
    # the total is the takers' alone: the bids' +$291 is in none of it (every row at 300 shares, as before, read +$363.90)
    assert near(out["pnl"], tk["pnl"]) and not near(out["pnl"], 363.9), out["pnl"]
    # a bid's own "shares" is nothing a taker's quote showed: never its count
    assert m.sim_block_maker({"label": "挂涨"}) and not m.sim_block_maker({"label": "吃涨"}) and not m.sim_block_maker({})
    # nothing refused, nothing settled: the parts all the same
    none = m.sim_blocked_outcomes([], TRADES, 300)
    assert (none["n"], none["settled"], none["pnl"], none["taker"]["settled"], none["maker"]["n"], none["rows"]) == (0, 0, 0, 0, 0, []), none
    waiting = m.sim_blocked_outcomes(BLOCKS[5:], TRADES, 300)
    assert (waiting["n"], waiting["settled"], waiting["taker"]["n"], waiting["maker"]["n"], waiting["taker"]["unsized"]) == (2, 0, 1, 1, 0), waiting
    # shares that are no count (0, a negative, none) are SIM_SHARES, and counted unsized
    odd = m.sim_blocked_outcomes([{**BLOCKS[0], "shares": s} for s in (0, -5, None)], TRADES, 300)
    assert [r["shares"] for r in odd["rows"]] == [300, 300, 300] and odd["taker"]["unsized"] == 3, odd
    print("THE_OUTCOMES_OK")
    return out


def book(bids, asks, at, mid):
    return m.PredictBook("PONS", "what-fdv-will-pons-hit-before-nov-2026", mid, "t", tuple((D(p), D(q)) for p, q in bids),
                         tuple((D(p), D(q)) for p, q in asks), at, 200)


LEVELS = (("300000000", "$300M", "1", "500"), ("500000000", "$500M", "2", "500"), ("700000000", "$700M", "3", "500"), ("1000000000", "$1B", "4", "37"))


def ladder(at):
    """Four $PONS levels, each suggesting 吃No at 86¢ + fee against a fair No of 98¢ (tests/test_risk.py's) — the fourth's book
    shows 37 shares where the others show 500."""
    return [m.SimMarket(f"what-fdv-will-pons-hit-before-nov-2026#{mid}", f"$PONS FDV {label}", "ladder", "PONS", 0.02,
                        book([("0.14", size)], [("0.16", size)], at, mid), 0.02, "", ("Yes", "No"), {"target": target, "end": END},
                        {"basis": {"cap": 7e7, "target": float(target)}, "sources": [{"what": "价格", "source": "DexScreener"}]})
            for target, label, mid, size in LEVELS]


async def the_note() -> None:
    """A taker the group cap refuses keeps the shares its quote showed (37 of the 100 it wanted: a thin book); a bid keeps none."""
    cfg = m.Config.from_env({"TELEGRAM_BOT_TOKEN": "1:x", "SYMBOLS": "UNITREEUSDT", "HSI_FUTURES": "off", "KOSPI_INDEX": "off", "SIM_TAKER_MAX_SHARES": "0",
                             "SIM_TAKER_SWEEP_SHARES": "0", "SIM_MAX_FAIR_CENTS": "100", "WEB_PORT": "8080", "SIM_MARKETS": "all", "SIM_GROUP_USD": "259"})
    bot = m.Bot(cfg, m.Store(":memory:"), A6.Clock(NOW), None)
    bot.sim_markets = lambda now: ladder(NOW)
    bot.sim_ran = -1e9
    await bot.sim_step(NOW)
    assert len(bot.sim_trades()) == 3, sorted(bot.sim_trades())
    (b,) = bot.sim_blocks()
    assert (b["item"], b["label"], b["shares"]) == ("$PONS FDV $1B", "吃No", 37.0) and "超过组上限 $259" in b["why"], b
    assert near(b["price"], 0.86 + m.held_fee(0.86, 200)), b["price"]
    mk = ladder(NOW)[3]
    tid = f"{mk.market}|up|挂"
    bot.sim_note_block(tid, mk, "挂Yes", 0.02, "收涨时这组仓位合计将亏 $350.00，超过组上限 $259", NOW)
    kept = {x["id"]: x for x in bot.sim_blocks()}
    assert "shares" not in kept[tid] and kept[b["id"]]["shares"] == 37.0, kept
    for none in (0, 0.0, None, -3):
        bot.sim_note_block(tid + "#x", mk, "吃Yes", 0.5, f"原因 {none!r}", NOW, shares=none)
        assert "shares" not in {x["id"]: x for x in bot.sim_blocks()}[tid + "#x"], none
    # the outcome: the market settled No — the 37 shares the quote showed, not SIM_SHARES (100 here)
    won = m.sim_blocked_outcomes([b], [settled(b["market"], "吃No", 1.0)], cfg.sim_shares)
    assert cfg.sim_shares == 100 and near(won["pnl"], (1 - b["price"]) * 37) and won["rows"][0]["sized"] and won["taker"]["unsized"] == 0, won
    bot.store.close()
    print("THE_NOTE_OK")


def journal_bot():
    """A paper bot with settled records on three markets, and refused buys on them: two takers (one with the shares its quote
    showed, one of before 1.155.42), two resting bids (one that then won, one that lost), a taker on a market still open."""
    bot = A6.paper_bot(NOW, WEB_CONTROL_KEY=KEY, SIM_SHARES="300")
    for i in range(3):  # t0000 恒生指数 m0 won (吃涨 1.0), t0001 KOSPI m1 lost (吃涨 0.0), t0002 上证指数 m2 won
        tid, t = A6.rec(i, NOW - (i + 1) * 3_000_000, payout=float(i % 2 == 0))
        bot.store.put(f"sim:{tid}", t)
    tid, t = A6.rec(3, NOW - 600_000, status="filled")  # m3: held, no result
    bot.store.put(f"sim:{tid}", t)

    def mk(i: int) -> m.SimMarket:
        item, key = A6.CARDS[i % 3]
        return m.SimMarket(f"m{i}", item, "close", key, 0.55, m.PredictBook(key, f"m{i}", str(500 + i), "t", (), (), NOW, 200), 0.03, "", ("涨", "跌"),
                           {"key": key, "target": "2026-12-23"}, {})
    why = "收涨时这组仓位合计将亏 $350.00，超过组上限 $300"
    bot.sim_note_block("m0|down|吃", mk(0), "吃跌", 0.092, why, NOW - 50_000, shares=50.0)   # 涨 won: −$4.60
    bot.sim_note_block("m0|up|吃", mk(0), "吃涨", 0.765, why, NOW - 40_000)                  # of before: 300 × 23.5¢ = +$70.50
    bot.sim_note_block("m1|down|挂", mk(1), "挂跌", 0.02, why, NOW - 30_000)                 # KOSPI closed down: the 2¢ bid "won"
    bot.sim_note_block("m2|down|挂", mk(2), "挂跌", 0.01, why, NOW - 20_000)                 # 上证 closed up: lost
    bot.sim_note_block("m3|up|吃", mk(3), "吃涨", 0.30, why, NOW - 10_000, shares=9.0)       # no result yet
    return bot


def the_file(bot) -> None:
    a = bot.journal_payload()["analysis"]["blocked"]
    assert (a["n"], a["settled"], a["taker"]["n"], a["maker"]["n"], a["taker"]["unsized"]) == (5, 4, 3, 2, 1) and near(a["pnl"], 65.9) and near(a["maker"]["pnl"], 291.0), a
    rows = [r for r in csv.reader(io.StringIO(bot.journal_summary_csv().lstrip("\ufeff"))) if r and r[0] == "被拦下的机会"]
    head = next(csv.reader(io.StringIO(bot.journal_summary_csv().lstrip("\ufeff"))))
    col = {name: head.index(name) for name in ("行", "记录", "已结算", "赢", "输", "平", "盈亏")}
    line = lambda r: (r[col["行"]], r[col["记录"]], r[col["已结算"]], r[col["赢"]], r[col["输"]], r[col["平"]], r[col["盈亏"]])
    assert line(rows[0]) == ("最近一周 5 次，市场已出结果 4 次（盈亏只算吃单：挂单能成交多少无从知道）", "5", "4", "2", "2", "0", "65.9"), rows[0]
    assert line(rows[1]) == ("其中吃单：按当时盘口能买到的份数算（1 次是 1.155.42 之前记的，按 300 份）", "3", "2", "1", "1", "0", "65.9"), rows[1]
    assert line(rows[2]) == ("其中挂单：盈亏是每次 300 份全部成交才有的数（上限，不是预期）", "2", "2", "1", "1", "0", "291.0"), rows[2]
    labels = [r[col["行"]] for r in rows[3:]]
    assert labels == ["2026-12-23 09:59:40 上证指数 挂跌 @1.0¢（挂单，300 份全部成交才有）", "2026-12-23 09:59:30 KOSPI 挂跌 @2.0¢（挂单，300 份全部成交才有）",
                      "2026-12-23 09:59:20 恒生指数 吃涨 @76.5¢ × 300 份", "2026-12-23 09:59:10 恒生指数 吃跌 @9.2¢ × 50 份"], labels
    assert [r[col["盈亏"]] for r in rows[3:]] == ["-3.0", "294.0", "70.5", "-4.6"], rows[3:]
    assert "按 300 份算" not in bot.journal_summary_csv()
    # every refused buy with its own shares: nothing said of older ones
    bot.sim_note_block("m0|up|吃", m.SimMarket("m0", "恒生指数", "close", "HSI", 0.55, m.PredictBook("HSI", "m0", "500", "t", (), (), NOW, 200), 0.03, "", ("涨", "跌"),
                                              {"key": "HSI", "target": "2026-12-23"}, {}), "吃涨", 0.765, "另一个原因", NOW, shares=40.0)
    text = bot.journal_summary_csv()
    assert "其中吃单：按当时盘口能买到的份数算," in text and "之前记的" not in text and "恒生指数 吃涨 @76.5¢ × 40 份" in text, [x for x in text.split("\n") if "吃单" in x]
    print("THE_FILE_OK")


def the_code() -> None:
    page = m.JOURNAL_PAGE
    assert "若按 \"+num(bl.shares)+\" 份买入" not in page and "被拦下的若买入" not in page, "every refused buy as SIM_SHARES bought: gone"
    assert 'hd.append(" · 被拦下的吃单若买入 ",pn(bl.pnl))' in page and "if((bl.taker||{}).settled)hd.append" in page
    assert "挂单：要等别人来卖才成交，这些能成交多少无从知道，所以只列出来、不计入盈亏" in page and "是个上限，不是预期" in page
    assert "按每笔份数（SIM_SHARES）算若当时买入的盈亏——长期为正说明上限偏紧" not in page
    print("THE_CODE_OK")


async def the_page(browser, url: str) -> None:
    ctx = await browser.new_context(bypass_csp=True, viewport={"width": 1280, "height": 900})
    page = await ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.goto(url)
    await page.wait_for_function("typeof data!=='undefined'&&data&&data.analysis&&document.getElementById('tiles').children.length>0")
    await page.evaluate("openAnaFold('blocked')")
    await page.wait_for_function("document.querySelectorAll('#a-blocked table tr').length>1")
    r = await page.evaluate("""() => { const b = document.getElementById('a-blocked'), ps = [...b.querySelectorAll('p')].map(p => [p.textContent, p.className]);
        const rows = [...b.querySelectorAll('table tr')].map(tr => [...tr.cells].map(c => c.textContent));
        return {ps, rows, head: document.getElementById('anahead') ? document.getElementById('anahead').textContent : '', keys: [...b.querySelectorAll('table tr')].slice(1).map(tr => tr.cells[6].dataset.k)} }""")
    ps = r["ps"]
    assert ps[0][0] == "最近一周被拦下 5 次（吃单 3、挂单 2），其中市场已出结果的 4 次", ps
    assert ps[1][0] == "吃单 2 次：赢 1 输 1，若当时买入 +$65.90（按当时盘口能买到的份数；其中 1 次是 1.155.42 之前记的、没有份数，按 300 份）", ps[1]
    assert ps[2][0] == ("挂单 2 次：赢 1 输 1。挂单要等别人来卖才成交，这些能成交多少无从知道，不计入盈亏；每次 300 份全部成交才有 +$291.00，"
                        "是上限不是预期——后来赢的那一边，很少有人肯按挂单的低价卖") and "mut" in ps[2][1], ps[2]
    rows = r["rows"]
    assert rows[0] == ["时间", "市场", "方向", "价格", "份数", "结果", "若买入的盈亏", "原因"], rows[0]
    assert [x[1:7] for x in rows[1:]] == [["上证指数", "挂跌", "1.0¢", "—", "输", "全部成交才 −$3.00"], ["KOSPI", "挂跌", "2.0¢", "—", "赢", "全部成交才 +$294.00"],
                                         ["恒生指数", "吃涨", "76.5¢", "300", "赢", "+$70.50"], ["恒生指数", "吃跌", "9.2¢", "50", "输", "−$4.60"]], rows[1:]
    assert r["keys"][:2] == ["", ""] and r["keys"][2:] == [None, None], ("a bid's cell sorts last: it is no P&L", r["keys"])
    head = await page.evaluate("document.getElementById('anabox').querySelector('summary,.hd,h2').parentElement.textContent")
    assert "被拦下的吃单若买入 +$65.90" in head and "被拦下的若买入" not in head, head[:400]
    # the takers' rows alone: no line for the bids; none settled: the count alone, nothing in the head
    r = await page.evaluate("""() => { const keep = data.analysis.blocked, tk = {n: 1, settled: 1, wins: 0, losses: 1, ties: 0, unsized: 0, pnl: -4.6};
        data.analysis.blocked = {n: 1, settled: 1, shares: 300, wins: 0, losses: 1, ties: 0, pnl: -4.6, taker: tk, maker: {n: 0, settled: 0, wins: 0, losses: 0, ties: 0, pnl: 0},
          rows: [{at: Date.now(), item: '恒生指数', label: '吃跌', price: 0.092, why: '组上限', payout: 0, maker: false, shares: 50, sized: true, pnl: -4.6}]};
        analysis(); const one = [...document.querySelectorAll('#a-blocked p')].map(p => p.textContent);
        data.analysis.blocked = {n: 2, settled: 0, shares: 300, wins: 0, losses: 0, ties: 0, pnl: 0, taker: {n: 1, settled: 0, wins: 0, losses: 0, ties: 0, unsized: 0, pnl: 0},
          maker: {n: 1, settled: 0, wins: 0, losses: 0, ties: 0, pnl: 0}, rows: []};
        analysis(); const none = [...document.querySelectorAll('#a-blocked p')].map(p => p.textContent), head = document.getElementById('anabox').textContent.includes('被拦下的吃单若买入');
        data.analysis.blocked = {n: 0, settled: 0, shares: 300, rows: []}; analysis(); const empty = document.getElementById('a-blocked').textContent;
        data.analysis.blocked = keep; analysis(); return {one, none, head, empty} }""")
    assert r["one"] == ["最近一周被拦下 1 次（吃单 1、挂单 0），其中市场已出结果的 1 次", "吃单 1 次：赢 0 输 1，若当时买入 −$4.60（按当时盘口能买到的份数）"], r["one"]
    assert r["none"] == ["最近一周被拦下 2 次（吃单 1、挂单 1），其中市场已出结果的 0 次"] and r["head"] is False, r
    assert r["empty"] == "最近一周没有被组上限拦下的买入", r["empty"]
    assert not errors, errors
    await ctx.close()


async def browser_part(bot) -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("browser checks skipped (no Playwright)")
        return
    chrome = A6.chrome_path()
    if not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser checks skipped (no Chromium)")
        return
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}
    port = await web.start()
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
            await the_page(browser, f"http://127.0.0.1:{port}/p/{TOKEN}/journal")
            await browser.close()
    finally:
        await web.stop()
    print("browser ok")


def main() -> None:
    the_outcomes()
    asyncio.run(the_note())
    the_code()
    bot = journal_bot()
    asyncio.run(browser_part(bot))
    the_file(bot)
    bot.store.close()
    print("BLOCKED_OK")


if __name__ == "__main__":
    main()
