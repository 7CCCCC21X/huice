"""1.155.59 — an outside check of 1.155.58 (12-31), its six findings, each of them seen first in the page and in the files:

  * an export told to come back in a moment was asked for again by the filter picked meanwhile: 挂单 tapped, the file came with 吃单's records.
    Each file is the one tapped, its name says of what, and another filter's tapped meanwhile comes too;
  * a market only the older records hold (the page has the latest 300): its filter let itself go at the next draw, the chips and the list back
    at 全部 while the tables and both files stayed on it. The whole list is read, and until it is here the page says so;
  * an analysis asked for earlier, come later than a newer one of the same filter, put its own figures over it;
  * the pre-open mode's 场 were its records — a round has one a level: two levels filled, 已结算 2 场, and 平均每场 half of what a round made.
    Rounds are counted as rounds, won or lost by their levels together; records are said to be records;
  * 按日期 went by MM-DD: 12-30 of two years was one line, a loss of the one against a gain of the other — on the page and in the file, of the
    working records and of the archived ones;
  * 载入更早的 N 笔 tapped while another read was on its way: the list was taken for whole before it was, and the button was gone when the read of
    it failed (a link to an older trade: 没找到 while it had not been looked for).

(test_review_sums counts the rounds of random ledgers a second way.)
Offline; the page's part runs in Chromium when Playwright is there. Run: python tests/test_review_exports.py
"""
import asyncio
import csv
import datetime as dt
import io
import json
import os
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import offline  # noqa: F401,E402  (blocks real HTTP)
import main as m  # noqa: E402
import preopen as P  # noqa: E402
import test_level_pick as lp  # noqa: E402
from test_page_shows import candles, trade, until  # noqa: E402
from test_review_page import KEY, TOKEN, Phone  # noqa: E402


def at(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> int:
    return int(dt.datetime(year, month, day, hour, minute, tzinfo=m.BEIJING).timestamp() * 1000)


NOW = at(2027, 12, 31, 12)
AT = time.monotonic()
NEW, OLD = "上证指数 12-31", "恒生指数 12-20"  # the latest 300 records' market, and the 121 older ones'


def rec(start: int, up: float, down: float, result: str, price: float = 0.47, tag: str = "", key: str = "BTC-5M", **more) -> dict:
    r = lp.rec(key, start, up, down, result, price, 30.0)
    return {**r, "slug": r["slug"] + tag, **more}


NINE = at(2027, 12, 31, 9)
ROWS = [
    # 09:00: two levels, both won — one round, +15.30 and +15.90
    rec(NINE, 30, 0, "up", 0.49), rec(NINE, 30, 0, "up", 0.47, "#470x30"),
    # 09:05: the first level both sides (a pair: +0.60), the second lost (−14.10) — a round lost, though it has a level that made money
    rec(NINE + 300_000, 30, 30, "down", 0.49), rec(NINE + 300_000, 30, 0, "down", 0.47, "#470x30"),
    # 09:10: one level settled (+15.90), two others' result not in yet
    rec(NINE + 600_000, 30, 0, "up", 0.47), *({**rec(NINE + 600_000, 30, 0, "", price, tag), "accounted": False, "phase": "closing"} for price, tag in ((0.46, "#460x30"), (0.45, "#450x30"))),
    # 09:15: both sides at 50¢, quoted again and both filled again: nothing made
    rec(NINE + 900_000, 30, 30, "up", 0.50), rec(NINE + 900_000, 10, 10, "up", 0.50, "@1", attempt=1),
    # 15:00, not begun: two levels resting
    *({**rec(at(2027, 12, 31, 15), 0, 0, "", price, tag), "accounted": False, "phase": "active", "orders": {
        side: {"id": side + tag, "hash": f"0x{side}{tag}", "state": "open", "filled": 0.0} for side in ("up", "down")}} for price, tag in ((0.49, ""), (0.47, "#470x30"))),
    rec(at(2026, 12, 30, 9), 0, 30, "up", 0.46, "#460x30"),  # 12-30 of last year, two levels lost: −13.80
    rec(at(2027, 12, 30, 9), 30, 0, "up"),    # 12-30 of this year: +15.90
    rec(at(2026, 12, 30, 9), 0, 30, "up"),    # ...and of the last, the first level: −14.10
    rec(at(2027, 8, 2, 9), 0, 0, ""), rec(at(2026, 12, 30, 10), 0, 0, ""),  # withdrawn without a fill
]


# --- rounds and days: what the server sends ------------------------------------------------------------------------------------------
def the_rounds(bot) -> None:
    r = bot.preopen_review()
    t = r["total"]
    assert {k: t[k] for k in ("records", "windows", "resting", "filled_windows", "pending", "settled", "wins", "losses", "ties", "withdrawn")} == {
        "records": 16, "windows": 9, "resting": 2, "filled_windows": 12, "pending": 2, "settled": 10, "wins": 5, "losses": 3, "ties": 2, "withdrawn": 2}, t
    assert {k: t[k] for k in t if k.startswith("windows_")} == {"windows_filled": 6, "windows_resting": 1, "windows_pending": 1, "windows_settled": 6, "windows_won": 3,
                                                               "windows_lost": 2, "windows_tied": 1}, t
    assert t["pnl"] == 21.6, t
    # ...and however the records are added up: all at once, as quotes, by the kept sums
    qs = [P.quote_of(x) for x in ROWS]
    figures = lambda line: {k: v for k, v in P.summary_row("", line).items() if k != "name"}
    assert figures(P.line_terms(qs)) == figures(P.CardShift.of(qs).total) == {k: t[k] for k in figures(P.LineSum())}, (P.line_terms(qs), P.CardShift.of(qs).total)
    small = P.review_summary("", [P.quote_of(x) for x in (rec(NINE, 1, 0, "up", 0.9), rec(NINE + 300_000, 1, 0, "down", 0.1), rec(NINE + 600_000, 0, 1, "down", 0.9), rec(NINE + 900_000, 1, 0, "down", 0.2))])
    assert [small[k] for k in ("windows_settled", "windows_won", "windows_lost", "windows_tied")] == [4, 2, 2, 0], small  # (ten cents won or lost: not nothing)
    # a level's line: its own rounds; a card's, an hour's
    level = {x["name"]: x for x in r["levels"]}
    assert (level["50¢×30"]["windows_settled"], level["50¢×30"]["settled"], level["50¢×30"]["windows_tied"]) == (1, 2, 1), level
    assert [(level[k]["windows_settled"], level[k]["windows_won"], level[k]["windows_lost"], level[k]["windows_resting"]) for k in ("49¢×30", "47¢×30")] == [(2, 2, 0, 1), (5, 3, 2, 1)], level
    hour = {x["name"]: x for x in r["hours"]}
    assert (hour["09 时开始"]["windows_settled"], hour["09 时开始"]["settled"], hour["15 时开始"]["windows_resting"], hour["15 时开始"]["resting"]) == (6, 10, 1, 2), hour
    # the daily summary's lines are as they were (its own words say 笔)
    assert "windows_settled" not in r["daily"]["total"] and r["daily"]["total"]["settled"] == 10

    # the file: the records' columns where they were, the rounds' after them
    rows = list(csv.reader(io.StringIO(bot.preopen_summary_csv(r).decode("utf-8-sig"))))
    head, lines = rows[0], [dict(zip(rows[0], x)) for x in rows[1:]]
    assert head == list(bot.PREOPEN_SUMMARY_COLUMNS) and head[-7:] == ["还挂着场次", "有成交场次", "待结算场次", "已结算场次", "赢的场次", "输的场次", "平的场次"]
    total = next(x for x in lines if x["表"] == "合计")
    assert [total[k] for k in ("挂出记录", "场次", "已结算记录", "赢", "输", "平", *head[-7:])] == ["16", "9", "10", "5", "3", "2", "1", "6", "1", "6", "3", "2", "1"], total
    print("rounds ok")


def the_days(bot) -> None:
    r = bot.preopen_review()
    days = [(x["name"], x["date"], x["windows"], x["pnl"]) for x in r["days"]]
    assert days == [("12-31", "2027-12-31", 5, 33.6), ("12-30", "2027-12-30", 1, 15.9), ("08-02", "2027-08-02", 1, 0.0), ("2026-12-30", "2026-12-30", 2, -27.9)], days
    assert {k: v["pnl"] for k, v in r["daily"]["days"].items()} == {d: pnl for _, d, _, pnl in days}
    rows = list(csv.reader(io.StringIO(bot.preopen_summary_csv(r).decode("utf-8-sig"))))
    assert [(x[1], x[14]) for x in rows if x[0] == "按天"] == [(d, f"{pnl}") for _, d, _, pnl in days] and rows[0][14] == "盈亏", rows
    # within a year MM-DD says it, over the turn of the year too — a day more is a year
    name = lambda *dates, today="2027-01-02": [n for _, n in P.day_names(dates, today)]
    assert name("2026-12-31", "2027-01-02", "2027-01-01") == ["01-02", "01-01", "12-31"] and name() == [] and name("2026-05-05") == ["05-05"]
    assert name("2026-01-02", "2027-01-01") == ["01-01", "01-02"] and name("2026-01-01", "2027-01-01") == ["01-01", "2026-01-01"]
    assert name("2025-06-01", "2026-06-01", "2027-06-01", today="2026-06-01") == ["2027-06-01", "06-01", "2025-06-01"]
    print("days ok")


def the_archives_days() -> None:
    """The archive's records — kept in the file, counted by line — on the same two days, and on a third none of the working ones is of."""
    with tempfile.TemporaryDirectory() as tmp:
        ledger = P.Ledger(str(pathlib.Path(tmp) / "a.sqlite3"))
        old = [rec(at(2026, 12, 30, h), 0, 0, "") for h in (7, 8)] + [rec(at(2027, 8, 2, 7), 0, 0, ""), rec(at(2026, 12, 29, 7), 0, 0, "")]
        for r in (*old, *ROWS[-4:]):
            ledger.save(r)
        ledger.archive_old(NOW)
        rows = list(ledger.rows.values())
        assert ledger.archived_count == 6 and [r["pnl"] for r in rows] == [15.9, -14.1], (ledger.archived_count, rows)  # (the two with a fill stay)
        kept = P.review(ledger.sheet(), NOW, P.archive_share(ledger, rows, None, whole=True))
        both = P.review([*rows, *old, *ROWS[-2:]], NOW)
        got, want = ([(x["name"], x["date"], x["records"], x["windows"], x["pnl"]) for x in r["days"]] for r in (kept, both))
        assert got == want == [("12-30", "2027-12-30", 1, 1, 15.9), ("08-02", "2027-08-02", 2, 2, 0.0), ("2026-12-30", "2026-12-30", 4, 4, -14.1),
                               ("2026-12-29", "2026-12-29", 1, 1, 0.0)], (got, want)
        # what is kept of the archive's lines is what it was: another kind of them, and those of the records deleted since would be gone
        assert P.REVIEW_KINDS == ("all", "date", "day", "card", "level", "hour", "week", "cdate", "ldate") and P.SHARE_VERSION == 1
        ledger.close()
    print("the archive's days ok")


# --- the page ------------------------------------------------------------------------------------------------------------------------
PICK = "[...document.querySelectorAll('#filters button.chip')].find(b=>b.dataset.f==='%s').click()"
TAP = "(()=>{document.getElementById('%s').click();return document.getElementById('exports').open})()"
LINK = "document.getElementById('%s').getAttribute('href').replace(/^.*\\/p\\/[^/]*\\//,'')"
SOON = json.dumps({"message": "复盘数据正在分步重算，几秒后自动再读", "soon": True})


async def the_files(phone: Phone) -> None:
    """A file told to come back in a moment, another filter picked meanwhile — and that one's file tapped too."""
    await (await phone.new()).open()
    page, asked, late, files = phone.page, [], asyncio.Event(), []
    page.on("download", lambda d: files.append(d))

    async def first(route) -> None:
        q = route.request.url.rpartition("/")[2]
        asked.append(q)
        if asked.count(q) == 1 and "maker" in q:
            return await route.fulfill(status=503, content_type="application/json", body=SOON)
        if "maker" in q:
            await late.wait()  # (its second answer after the other filter's file)
        await route.continue_()
    await page.route(lambda u: "/journal.csv" in u or "/summary.csv" in u, lambda route: asyncio.create_task(first(route)))
    rows = lambda path: list(csv.DictReader(io.StringIO(pathlib.Path(path).read_text(encoding="utf-8-sig"))))
    for name, title in (("csv", "交易日记"), ("scsv", "复盘汇总")):
        files.clear(), asked.clear(), late.clear()
        file = {"csv": "journal.csv", "scsv": "summary.csv"}[name]
        await phone.js("wayF==='maker'||" + PICK % "maker")  # (tapped again it would let go)
        await phone.quiet()
        await phone.js("document.getElementById('exports').open=true")
        await until(lambda: phone.js("document.getElementById('csvwhat').textContent.includes('挂单')"), why="the menu's words")
        assert await phone.js(LINK % name) == file + "?way=maker", await phone.js(LINK % name)
        await phone.js(f"document.getElementById('{name}').click()")
        await until(lambda: asyncio.sleep(0, len(asked) == 1), why="asked for")
        await phone.js(PICK % "taker")
        await phone.js("document.getElementById('exports').open=true")
        await until(lambda: phone.js("document.getElementById('csvwhat').textContent.includes('吃单')"), why="the menu's words")
        assert not await phone.js(TAP % name), "asked for: the menu closed, the second time too"
        await until(lambda: asyncio.sleep(0, len(files) == 1 and len(asked) == 3), 8.0, "the second filter's file, and the first's asked for again")
        assert await page.text_content("#exports>summary") == "下载准备中…", "one is still on its way"
        # the one that has come may be asked for again
        await phone.js("document.getElementById('exports').open=true")
        assert not await phone.js(TAP % name)
        await phone.js("document.getElementById('exports').open=true")
        await until(lambda: asyncio.sleep(0, len(files) == 2), 8.0, "the second filter's once more")
        await asyncio.sleep(0.1)
        assert await phone.js("document.getElementById('exports').open"), "opened again for another file: the one that comes leaves it open"
        # tapped again, its file on its way: nothing more
        await phone.js(PICK % "maker")
        await phone.js("document.getElementById('exports').open=true")
        await phone.js(f"document.getElementById('{name}').click()")
        await asyncio.sleep(0.2)
        assert sorted(asked) == [file + "?way=maker"] * 2 + [file + "?way=taker"] * 2, asked
        # ...and it comes with another filter picked: named as it was asked for
        await phone.js(PICK % "taker")
        await phone.js("document.getElementById('exports').open=true")
        await until(lambda: phone.js(f"document.getElementById('{name}').download.includes('吃单')"), why="the link's name")
        late.set()
        await until(lambda: asyncio.sleep(0, len(files) == 3), 8.0, "the first filter's file")
        assert [f.suggested_filename for f in files] == [title + "_吃单.csv"] * 2 + [title + "_挂单.csv"], [f.suggested_filename for f in files]
        if name == "csv":
            took, _, gave = [rows(await f.path()) for f in files]
            assert {r["挂/吃"] for r in took} == {"吃单"} and {r["挂/吃"] for r in gave} == {"挂单"} and (len(took), len(gave)) == (361, 60), (len(took), len(gave))
        assert await page.text_content("#exports>summary") == "导出 ▾"
    # no filter: every record, the names as they were
    await phone.js("document.getElementById('fclear').click()")
    await phone.quiet()
    await phone.js("document.getElementById('exports').open=true")
    await until(lambda: phone.js("document.getElementById('csvwhat').textContent==='全部记录，一笔一行'"), why="the menu's words")
    assert [await phone.js(LINK % i) for i in ("csv", "scsv")] == ["journal.csv", "summary.csv"]
    assert await phone.js("['csv','scsv'].map(i=>document.getElementById(i).download)") == ["交易日记.csv", "复盘汇总.csv"]
    await phone.ctx.close()
    print("the files ok")


LOOK = ("({card:cardF,rows:document.querySelectorAll('#list .tr').length,list:document.getElementById('list').innerText.slice(0,40),on:[...document.querySelectorAll('#filters .chip.on')].map(b=>b.dataset.f),"
        "sum:document.getElementById('sumfilt').hidden?'':document.getElementById('sumfilt').innerText,more:document.getElementById('more').innerText,all:allLoaded})")


async def an_older_market(phone: Phone) -> None:
    """A market none of whose records is among the page's latest 300, picked from 按市场: the list, the tables, the chips and both files on it."""
    await (await phone.new()).open()
    page, gate, asked = phone.page, asyncio.Event(), []

    async def whole(route) -> None:
        asked.append(1)
        await gate.wait()
        await route.continue_()
    await page.route(lambda u: "journal.json?all=1" in u, lambda route: asyncio.create_task(whole(route)))
    assert await phone.js("[data.trades.length,data.more]") == [300, 121]
    await phone.js("document.querySelector(\"#cbar .tq[data-r='all']\").click()")
    await phone.quiet()
    await phone.js(f"[...document.querySelectorAll('#s-cards .rowbtn')].find(b=>b.innerText.includes('{OLD}')).click()")
    button = "[...document.querySelectorAll('#s-detail button')].find(b=>b.innerText.includes('筛选这个市场'))"
    await until(lambda: phone.js(f"!!({button})"), why="its records")
    await phone.js(f"({button}).click()")
    await until(lambda: asyncio.sleep(0, bool(asked)), why="the whole list asked for")
    # on its way: the filter stands, and the list says what it is waiting for
    await until(lambda: phone.js(f"!!ana&&!!ana.ok&&document.getElementById('sumfilt').innerText.includes('{OLD}')"), why="its tables")
    got = await phone.js(LOOK)
    assert got["card"] == OLD and "c:" + OLD in got["on"] and got["rows"] == 0 and got["list"].startswith("最近 300 笔里没有符合条件的，正在载入更早的 121 笔") and not got["all"], got
    await phone.js("loadMore()")
    gate.set()
    await until(lambda: phone.js("allLoaded&&document.querySelectorAll('#list .tr').length===50"), why="the whole list")
    await phone.quiet()
    await phone.js("loadMore()")
    assert len(asked) == 1 and not await phone.js("!!load.more||!!load.busy"), "once is enough, and none is read when there is no more"
    links = "[...['csv','scsv'].map(i=>decodeURIComponent(document.getElementById(i).href.split('?')[1]||''))]"
    for turn in ("drawn", "read again"):
        got = await phone.js(LOOK)
        assert got["card"] == OLD and "c:" + OLD in got["on"] and got["rows"] == 50 and OLD in got["sum"] and got["more"].startswith("再显示 50 笔"), (turn, got)
        await phone.js("document.getElementById('exports').open=true")
        await until(lambda: phone.js(f"document.getElementById('csvwhat').textContent==='按筛选：{OLD}，一笔一行'"), why="the menu's words")
        assert await phone.js(links) == ["card=" + OLD] * 2, await phone.js(links)
        assert await phone.js("['csv','scsv'].map(i=>document.getElementById(i).download)") == ["交易日记_恒生指数_12_20.csv", "复盘汇总_恒生指数_12_20.csv"]
        await phone.js("document.getElementById('exports').open=false")
        await phone.refresh()
    assert await phone.js("listAll().length") == 121
    # (a name's marks at its end leave none; a way, a kind, the market picked that the list's latest hold none of, or nothing else: each chip there, on)
    assert await phone.js("(()=>{const was=cardF;cardF='智谱（日）';exportNotes();const n=document.getElementById('csv').download;cardF=was;exportNotes();return n})()") == "交易日记_智谱_日.csv"
    got = await phone.js("(()=>{const was=[data.trades,data.more,cardF];data.trades=was[0].filter(t=>!t.maker&&t.card!==was[2]);data.more=9;allLoaded=false;wayF='maker';kindF='updown';cardF=data.trades[0].card;"
                         "const on=()=>{chipsLeft();filters();return [...document.querySelectorAll('#filters .chip.on')].map(b=>b.dataset.f+' '+b.querySelector('.n').textContent)},a=on();kindF='close';const b=on();"
                         "[data.trades,data.more,cardF]=was;allLoaded=true;wayF=kindF='all';render();return [a,b]})()")
    assert got == [["all 240", "maker 0", f"k:{k}", f"c:{NEW} 240"] for k in ("updown 0", "close 240")], got
    got = await phone.js(LOOK)
    assert got["card"] == OLD and got["rows"] == 50, got
    # let go: all of it together
    await phone.js("document.getElementById('fclear').click()")
    await phone.quiet()
    got = await phone.js(LOOK)
    assert (got["card"], got["sum"], got["rows"]) == ("all", "", 50) and "c:" + OLD not in got["on"], got
    assert await phone.js("['csv','scsv'].every(i=>!document.getElementById(i).href.includes('?'))"), "...the files' links too, the menu not opened"
    await phone.ctx.close()

    # the whole list cannot be read: the filter stands, the words say how to go on — and going on works
    await (await phone.new()).open()
    fail = [True]
    await phone.page.route(lambda u: "journal.json?all=1" in u, lambda route: route.fulfill(status=500, body="no") if fail[0] else route.continue_())
    await phone.js("document.querySelector(\"#cbar .tq[data-r='all']\").click()")
    await phone.quiet()
    await phone.js(f"[...document.querySelectorAll('#s-cards .rowbtn')].find(b=>b.innerText.includes('{OLD}')).click()")
    await until(lambda: phone.js(f"!!({button})"), why="its records")
    await phone.js(f"({button}).click()")
    await until(lambda: phone.js("document.getElementById('more').innerText.includes('载入失败')"), why="said")
    got = await phone.js(LOOK)
    assert got["card"] == OLD and "c:" + OLD in got["on"] and got["list"].startswith("最近 300 笔里没有符合条件的，更早的 121 笔还没载入") and OLD in got["sum"], got
    fail[0] = False
    await phone.page.tap("#more button")
    await until(lambda: phone.js("allLoaded&&document.querySelectorAll('#list .tr').length===50"), why="the whole list")
    await phone.ctx.close()
    print("an older market ok")


async def the_later_answer(phone: Phone, bot) -> None:
    """挂单 asked for twice — another filter between the two, a trade settled anew meanwhile — the first answer coming last, or not at all."""
    key = "sim:new-4|up|挂"
    was = bot.store.get(key)
    say = lambda: phone.js("document.getElementById('sumsum').innerText")
    for how in ("late", "failed"):
        await (await phone.new()).open()
        gate, held = asyncio.Event(), []

        async def first(route) -> None:
            if held:
                return await route.continue_()
            held.append(await route.fetch())  # (made now, brought later)
            await gate.wait()
            await (route.fulfill(response=held[0]) if how == "late" else route.fulfill(status=500, body="no"))
        await phone.page.route(lambda u: "analysis=1" in u and "way=maker" in u, lambda route: asyncio.create_task(first(route)))
        await phone.js(PICK % "maker")
        await until(lambda: asyncio.sleep(0, bool(held)), why="asked for")
        await phone.js(PICK % "taker")
        await until(lambda: phone.js("!!ana&&!!ana.ok&&ana.key.includes('taker')&&!loadAna.busy"), why="the other filter's")
        bot.store.put(key, {**was, "payout": 1.0 - float(was["payout"])})
        await phone.js(PICK % "maker")
        await until(lambda: phone.js("!!ana&&!!ana.ok&&ana.key.includes('maker')&&!loadAna.busy"), why="the later one's")
        await asyncio.sleep(0.2)
        shown = await say()
        drawn = await phone.js("ana.ok")
        gate.set()
        await asyncio.sleep(0.6)
        assert await say() == shown and await phone.js("ana.ok") == drawn and not await phone.js("ana.error||''"), (how, shown, await say())
        assert not await phone.js("document.getElementById('sumbody').innerText.includes('读取失败')"), how
        # one asked for after them is drawn as ever
        bot.store.put(key, was)
        await phone.refresh()
        await until(lambda: phone.js(f"ana.ok>{drawn}&&!loadAna.busy"), why="read again")
        await asyncio.sleep(0.2)
        assert await say() != shown, (how, shown)
        await phone.ctx.close()
    # the earlier one first, the later one after it: each shown as it comes
    await (await phone.new()).open()
    gates, n = [asyncio.Event(), asyncio.Event()], []

    async def in_turn(route) -> None:
        n.append(1)
        k = len(n) - 1
        answer = await route.fetch()
        if k < 2:
            await gates[k].wait()
        await route.fulfill(response=answer)
    await phone.page.route(lambda u: "analysis=1" in u and "way=maker" in u, lambda route: asyncio.create_task(in_turn(route)))
    await phone.js(PICK % "maker")
    await until(lambda: asyncio.sleep(0, len(n) == 1), why="asked for")
    await asyncio.sleep(0.5)  # (made)
    await phone.js(PICK % "taker")
    await until(lambda: phone.js("!!ana&&!!ana.ok&&ana.key.includes('taker')&&!loadAna.busy"), why="the other filter's")
    bot.store.put(key, {**was, "payout": 1.0 - float(was["payout"])})
    await phone.js(PICK % "maker")
    await until(lambda: asyncio.sleep(0, len(n) == 2), why="asked for again")
    seen = []
    for gate in gates:
        gate.set()
        await until(lambda: phone.js(f"!!ana&&!!ana.ok&&ana.key.includes('maker')&&ana.n>{len(seen)}"), why="an answer")
        await asyncio.sleep(0.3)
        seen.append(await say())
        if len(seen) == 1:  # (asked for once more while the later one is out: it is on its way already)
            await phone.js("!!loadAna()")
            await asyncio.sleep(0.3)
            assert len(n) == 2, n
    bot.store.put(key, was)
    assert seen[0] != seen[1] and all("挂单" in s for s in seen), seen
    await phone.ctx.close()
    # the only one out fails: said — beside the figures there were, or where there are none yet
    await (await phone.new()).open()
    fail = [False]
    await phone.page.route(lambda u: "analysis=1" in u, lambda route: route.fulfill(status=500, body="no") if fail[0] else route.continue_())
    await phone.js(PICK % "maker")
    await until(lambda: phone.js("!!ana&&!!ana.ok&&ana.key.includes('maker')&&!loadAna.busy"), why="its figures")
    await asyncio.sleep(0.2)
    shown, fail[0] = await say(), True
    assert "挂单" in shown and "盈亏" in shown, shown
    await phone.refresh()
    await until(lambda: phone.js("!!ana.error&&document.getElementById('sumfilt').innerText.includes('HTTP 500')"), why="said")
    assert await say() == shown and await phone.js("!!ana.ok"), (shown, await say())
    await phone.js(PICK % "taker")
    await until(lambda: phone.js("document.getElementById('sumbody').innerText.includes('HTTP 500')"), why="said")
    assert not await phone.js("ana.ok")
    await phone.ctx.close()
    print("the later answer ok")


async def the_older_again(phone: Phone) -> None:
    """载入更早的 N 笔 tapped while a plain read is on its way, the read of the whole list failing at first: the button stays, and works."""
    await (await phone.new()).open()
    page, gate, seen, fail = phone.page, asyncio.Event(), [], [True]

    async def answers(route) -> None:
        q = route.request.url.partition("/journal.json")[2]
        seen.append(q)
        if q == "":
            await gate.wait()
        elif q == "?all=1" and fail[0]:
            return await route.fulfill(status=500, body="no")
        await route.continue_()
    await page.route(lambda u: u.partition("?")[0].endswith("/journal.json"), lambda route: asyncio.create_task(answers(route)))
    await phone.js("(()=>{const q=document.getElementById('q');q.value='上证';q.dispatchEvent(new Event('input',{bubbles:true}))})()")
    await until(lambda: phone.js("document.getElementById('qn').textContent==='匹配 300 笔（更早的 121 笔还没载入，点下面“载入更早的”）'"), why="the search's words")
    await phone.js("(()=>{const q=document.getElementById('q');q.value='';q.dispatchEvent(new Event('input',{bubbles:true}))})()")
    await until(lambda: phone.js("!qF&&document.getElementById('qn').textContent===''"), why="the search let go")
    await phone.js("shown=9999;renderList()")
    more = lambda: phone.js("document.getElementById('more').innerText")
    assert await more() == "载入更早的 121 笔"
    await phone.js("!!load()")
    await until(lambda: asyncio.sleep(0, "" in seen), why="a plain read")
    await page.tap("#more button")
    assert (await more()).startswith("载入中") and await phone.js("[allLoaded,!!load.busy]") == [False, True], await more()
    await phone.js("renderList()")  # (drawn anew meanwhile: still on its way)
    assert await phone.js("[document.querySelector('#more button').disabled,document.querySelector('#more button').textContent]") == [True, "载入中…"], "one read of it is enough"
    gate.set()
    await until(lambda: asyncio.sleep(0, "?all=1" in seen), why="...then the whole list")
    await until(lambda: phone.js("!load.busy&&document.getElementById('more').innerText.includes('载入失败')"), why="said")
    assert await phone.js("[data.trades.length,data.more,allLoaded]") == [300, 121, False]
    # another plain read, and the button is still there; tapped, with the server well again: every record
    await phone.refresh()
    fail[0] = False
    assert "载入" in await more()
    await page.tap("#more button")
    await until(lambda: phone.js("allLoaded&&data.trades.length===421"), why="the whole list")
    await phone.quiet()
    assert await more() == "" and await phone.js("document.querySelectorAll('#list .tr').length") == 421
    await phone.ctx.close()

    # the plain read on its way fails: the whole list is read after it all the same
    await (await phone.new()).open()
    gate, seen, fail = asyncio.Event(), [], [False]

    async def fails(route) -> None:
        seen.append(route.request.url.partition("/journal.json")[2])
        if seen[-1] == "":
            await gate.wait()
            return await route.fulfill(status=500, body="no")
        await route.continue_()
    await phone.page.route(lambda u: u.partition("?")[0].endswith("/journal.json"), lambda route: asyncio.create_task(fails(route)))
    await phone.js("shown=9999;renderList()")
    await phone.js("!!load()")
    await until(lambda: asyncio.sleep(0, "" in seen), why="a plain read")
    await phone.page.tap("#more button")
    gate.set()
    await until(lambda: phone.js("allLoaded&&data.trades.length===421"), why="the whole list")
    await phone.ctx.close()

    # a link to an older trade, the page's plain read on its way: looked for in the whole list
    await (await phone.new()).open()
    gate, seen, fail = asyncio.Event(), [], [False]
    await phone.page.route(lambda u: u.partition("?")[0].endswith("/journal.json"), lambda route: asyncio.create_task(answers(route)))
    await phone.js("!!load()")
    await until(lambda: asyncio.sleep(0, "" in seen), why="a plain read")
    await phone.js("location.hash='old-100|up|吃'")
    await until(lambda: asyncio.sleep(0, any(q.startswith("?id=") for q in seen)), why="its record")
    await asyncio.sleep(0.3)
    gate.set()
    await until(lambda: phone.js("openId==='old-100|up|吃'&&!!document.querySelector('#list .tr.open .det')"), why="found")
    assert not await phone.js("document.body.innerText.includes('没找到链接里的这笔交易')")
    await phone.ctx.close()
    print("the older ones again ok")


async def what_it_says(phone: Phone) -> None:
    """The mode's part of 复盘分析: rounds as rounds, records as records, a line a date, the newest first."""
    await (await phone.new()).open()
    await phone.js("openAnaFold('preopen')")
    await until(lambda: phone.js("!!document.querySelector('#a-preopen dl')"), why="its part")
    say = (await phone.js("document.querySelector('#a-preopen dl').innerText")).replace("\n", "|").replace("\t", "|")
    for want in ("场次|9（记录 16 条，挂着 1 场、", "没成交撤掉 2 条）", "有成交|6 场 · 410 份", "待结算 1 场", "已结算|6 场（赢 3 输 2 平 1）盈亏 +$21.60 · 平均每场 +$3.60"):
        assert want in say, (want, say)
    text = await phone.js("document.getElementById('a-preopen').textContent")
    assert "有成交的记录（最近 12 条，一档一条，新的在前）" in text and "每一档的涨、跌各是一张单，这里按张数算" in text and "有成交的场次" not in text, text[:900]
    days = await phone.js("[...document.querySelectorAll('#a-preopen table')].map(t=>[...t.querySelectorAll('tr')].map(r=>[...r.children].map(c=>c.textContent.replace(/[▲▼↑↓\\s]+$/,'').trim()))).find(t=>t.some(r=>r[0]==='2026-12-30'))")
    assert days, "a table of days"
    head = {h: i for i, h in enumerate(days[0])}
    cell = lambda name, col: next(r for r in days if r[0] == name)[head[col]]
    assert [r[0] for r in days[1:]] == ["12-31", "12-30", "08-02", "2026-12-30"], days
    assert [cell(d, "盈亏") for d in ("12-31", "12-30", "2026-12-30")] == ["+$33.60", "+$15.90", "−$27.90"], days
    assert [cell("12-31", c) for c in ("记录", "场次", "挂着（场）", "有成交（场）", "待结算（场）", "已结算（场）")] == ["11", "5", "1", "4", "1", "4（赢 2 输 1 平 1）"], days
    assert [cell("2026-12-30", c) for c in ("记录", "已结算（场）")] == ["3", "1（赢 0 输 1）"], days
    # 按价格档 of 按市场, the card's line opened: rounds too — 50¢ quoted twice in one
    await phone.js("document.querySelector(\"#cbar .tq[data-r='all']\").click()")
    await phone.quiet()
    await phone.js("[...document.querySelectorAll('#s-cards .rowbtn')].find(b=>b.innerText.includes('开盘前预挂')).click()")
    grid = "[...document.querySelectorAll('#s-detail table')].map(t=>[...t.querySelectorAll('tr')].map(r=>[...r.children].map(c=>c.textContent.replace(/[▲▼↑↓\\s]+$/,'').trim()))).find(t=>t[0][0]==='档位')"
    await until(lambda: phone.js(f"!!({grid})"), why="its levels")
    levels = await phone.js(grid)
    lhead = {h: i for i, h in enumerate(levels[0])}
    got = {r[0]: (r[lhead["有成交 / 场次"]], r[lhead["已结算（场）"]]) for r in levels[1:]}
    assert got == {"50¢": ("1 / 1", "1"), "49¢": ("2 / 3", "2"), "47¢": ("4 / 6", "4"), "46¢": ("1 / 1", "—"), "45¢": ("1 / 1", "—")}, levels  # (全部: the last year)
    # sorted by a tap on the head: by the whole date
    await phone.js("(()=>{const t=[...document.querySelectorAll('#a-preopen table')].find(t=>[...t.querySelectorAll('tr')].some(r=>r.children[0]&&r.children[0].textContent==='2026-12-30'));window.dt=t;"
                   "const h=[...t.querySelectorAll('th')].find(h=>h.textContent.includes('分组'));(h.querySelector('button')||h).click()})()")
    order = "(()=>{const t=[...document.querySelectorAll('#a-preopen table')].find(t=>[...t.querySelectorAll('tr')].some(r=>r.children[0]&&r.children[0].textContent==='2026-12-30'));return [...t.querySelectorAll('tr')].slice(1).map(r=>r.children[0].textContent)})()"
    got = await phone.js(order)
    assert got in (["12-31", "12-30", "08-02", "2026-12-30"], ["2026-12-30", "08-02", "12-30", "12-31"]), got
    await phone.ctx.close()
    print("what it says ok")


async def the_pages(bot, now) -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        async_playwright = None
    chrome = next((p for p in [os.environ.get("CHROMIUM_PATH", ""), "/opt/pw-browsers/chromium-1194/chrome-linux/chrome"] if p and os.path.exists(p)), "")
    if async_playwright is None or not (chrome or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")):
        print("browser check skipped (no Playwright/Chromium)")
        return

    async def spot(what, **k):
        return candles(k["startTime"], k["limit"], now())
    real, m.binance_spot = m.binance_spot, spot
    web = m.WebServer(bot, 0, TOKEN)
    web.CACHE_SECONDS = {}  # (every read a new body)
    base = f"http://127.0.0.1:{await web.start()}/p/{TOKEN}"
    errors: list = []
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**({"executable_path": chrome} if chrome else {}))
            phone = lambda: Phone(browser, base, errors, int(now() - time.time() * 1000))
            only = os.environ.get("PARTS", "").split()
            for name, part in (("files", lambda: the_files(phone())), ("market", lambda: an_older_market(phone())), ("later", lambda: the_later_answer(phone(), bot)),
                               ("again", lambda: the_older_again(phone())), ("says", lambda: what_it_says(phone()))):
                if not only or name in only:
                    await part()
            await browser.close()
        assert not errors, errors
    finally:
        m.binance_spot = real
        await web.stop()


async def run() -> None:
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
        top = at(2027, 12, 31, 11)
        bot.store.put_many([trade(f"new-{i}", top - i * 600_000, float(i % 3 != 0), NEW, "SSE", "吃挂"[i % 5 == 4]) for i in range(300)]
                           + [trade(f"old-{i}", top - (300 + i) * 600_000, float(i % 2), OLD, "HSI", "吃") for i in range(121)])
        try:
            the_rounds(bot)
            the_days(bot)
            the_archives_days()
            await the_pages(bot, now)
        finally:
            bot.stopping.set()
            bot.store.close()
    print("REVIEW_EXPORTS_OK")


if __name__ == "__main__":
    asyncio.run(run())
